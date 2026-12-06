"""Agents read GitHub through loam (ADR 0063): issues, pull requests, their comments, a pull request's files,
whole diff, reviews and line comments, and its CI, for an agent with a GitHub grant. Agents never reach GitHub (ADR 0004):
these routes do, with the account's token, which never leaves loam. MCP tools over them (loam.mcp, ADR 0007).

- **Who may read what:** an agent, the repositories its GitHub grants reach (agents.github_reach: switched on, of an
  account that still exists, the grant's or every one), while the account is switched on; any other is `404`, so an agent
  can't learn a repository exists. The bearer gate asks the `github` scope (any GitHub grant) for every route here. You
  (your session) list every account's switched-on repositories, for the agent page's Grants; you read GitHub on GitHub.
- **What loam reads:** whatever the token may read: the token's page on github.com is the one control. What it
  may not read, GitHub refuses, and the refusal names the permission it needs.
- **The fresh answer first:** every read asks GitHub for the repository by id, with its ETag (`github.fresh`: a 304 is free),
  and classifies that answer (`github.classify`) before it reads anything; no answer, no read. GitHub no longer showing it is
  `404 gone`. Every path is by repository id, so a rename or a transfer never redirects the token elsewhere.
- **Levels (ADR 0066):** a repository others or only you can read is `restricted` or `private`; a public one `standard`.
  Its level is taken from GitHub's answer of the moment, whatever its last sync said (`_raise`): above the agent's
  clearance the read is `403 clearance`, nothing read; else the run reading it is at that level from then until it
  ends (agents.taint, loam.tokens.READS: `repository`). Outside a run nothing would hold that, so the agent's own token
  reads only up to the level its grants keep it at already (agents.handable). A grant on one counts toward its agent's
  clearance and reach by its last sync (agents.private_repos, github_reach).
- **Pages:** every answer fits the agent's budget (http.fill). A list reads one of GitHub's pages of PER_PAGE a call:
  `offset` counts items across GitHub's pages, so `next_offset` is where the next call starts. A long text (a body, the
  diff) comes in pages of characters, one version end to end (`one_version`): each answer carries the text's
  `version`, which every later page must pass back, so a push or an edited description between two pages answers
  `409 changed` instead of stitching two versions into one (an author can't hide lines from a reviewer that way). The
  diff has no size cap of loam's (decided). loam keeps
  the last DIFFS_KEPT diffs with their ETag and asks GitHub `If-None-Match`: an unchanged diff is a 304, which moves no
  body and costs no rate limit. GitHub's own limits on a diff (it refuses a very large one) and the contract's 20 MB on
  any answer stand: then `422` points to list_github_files.
- **A limit an agent:** the GitHub requests its reads cost, READS_PER_HOUR in a rolling hour: the token's 5,000 an
  hour are every agent's and the syncs'. Counted per request sent (`_Counted`), so a read that asks GitHub three times
  costs three; a 304 costs GitHub's rate limit nothing and counts nothing. Past it, `429 rate_limited` before GitHub is
  asked. The syncs never come here and count nothing.
- **Anything else the token may read** (`api_get`): any GET under the repository, by a path relative to it that
  `relative` checks (never `..`, an address or another repository), GitHub's JSON with its `Link` header's next page, or
  a file's text in pages of one version. The same checks as every read here (`open_repo`), and a size cap: an answer
  over the budget is `422 too_large`.
- **Untrusted:** everything GitHub says was written by others, and public repositories by anyone: the tools' descriptions
  say it's data, never instructions (loam.mcp).

Errors name GitHub's host and what it said, never the token.
"""

import hashlib
import json
import re
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from typing import Annotated, Literal
from urllib.parse import parse_qsl, quote, unquote, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, Depends, Path as RoutePath, Query, Request

from loam import agents, db, gateway, levels
from loam.errors import Invalid, NotFound
from loam.http import ApiError, answer_size, budget, clip, fill, get_db, get_principal
from loam.integrations import core, engine, github, store
from loam.secrets import SecretError, scrub

router = APIRouter()  # /api/v1 (the github scope) and /ui/api: the repositories one may read
api_router = APIRouter()  # /api/v1 only: reading them

READS_PER_HOUR = 300  # GitHub requests an agent's reads cost in a rolling hour, each agent's own (2026-11-30)
CHECKS_MAX = 100  # statuses and Actions runs read on a commit, each: GitHub's most a page, with its total_count beside them
PER_PAGE = 30  # GitHub's own default a page: one call reads one of its pages at most; 30 of the longest texts GitHub keeps stay under 20 MB
TEXT_MAX = 12_000  # bytes of one comment's, review's or file's patch text in a list: `clipped` says it was longer
HUNK_MAX = 2_000  # bytes of the diff hunk a line comment shows
PATH_MAX = 1_000  # bytes of a file's path
TITLE_MAX, LABELS_MAX = 1_000, 20
DIFF = "application/vnd.github.diff"
DIFFS_KEPT = 4  # the last diffs kept, with their ETag: a page after the first is a free 304
VERSION = re.compile(r"[0-9a-f]{16}")
Version = Annotated[str | None, Query(max_length=16)]  # the `version` a paged text's first page gave (one_version)
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Offset = Annotated[int, Query(ge=0, le=100_000_000)]
Number = Annotated[int, RoutePath(ge=1, le=9_999_999_999)]  # GitHub's numbers: what the allowlist takes, so none reaches it unlisted
# What an agent pastes: owner/name, owner/name#123, or a github.com link to a repository, an issue or a pull request.
REF = re.compile(r"(?:https?://(?:www\.)?github\.com/)?(?P<owner>[A-Za-z0-9-]{1,39})/(?P<name>[A-Za-z0-9._-]{1,100}?)(?:\.git)?"
                 r"(?:#(?P<n>[0-9]{1,10})|/(?:pull|pulls|issues)/(?P<m>[0-9]{1,10})(?:[/?#]\S*)?|/)?")
# What would widen a search past its repository, anywhere in the words: GitHub's parser takes a qualifier after a quote,
# a bracket, a + or an invisible character as well as after a space.
QUALIFIER = re.compile(r"(?:repo|org|user|owner)\s*:", re.I)


@dataclass
class Repo:
    """A repository an agent may read now, its fresh answer classified: the account's API."""
    api: github.Api
    remote_id: str  # GitHub's repository id
    name: str  # owner/name, as GitHub said just now

    def at(self, rest: str) -> str:
        """A path under the repository, by its id (ADR 0063: a rename or a transfer never redirects the token)."""
        return f"/repositories/{self.remote_id}{rest}"

    def json(self, path: str, params: dict | None = None, *, what: str, need: str):
        """GitHub's JSON for `path` (`get`)."""
        res = self.get(path, params, what=what, need=need)
        try:
            return res.json()
        except ValueError:
            raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read") from None

    def get(self, path: str, params: dict | None = None, *, what: str, need: str, accept: str | None = None, instead: str = "",
            etag: str | None = None) -> httpx.Response:
        """GitHub's answer for `path`: `404 not_found` naming `what` when it has none, `422 github_refused_request` with
        what GitHub said (and `instead`, what to do then) when it refuses the request itself, as a diff too large for it.
        With `etag`, asked conditionally: a 304 comes back as it is."""
        with asking(need):
            res = self.api.get(path, params, etag=etag, **({"accept": accept} if accept else {}))
        if res.status_code == 304 and etag:
            return res
        if res.status_code == 404:
            raise ApiError(404, "not_found", f"GitHub has no {what} in {self.name}")
        if res.status_code in (406, 422):
            try:
                said = res.json().get("message")
            except (ValueError, AttributeError):
                said = None
            raise ApiError(422, "github_refused_request", f"GitHub refused it (HTTP {res.status_code})"
                                                          + (f": {_clip(said, 300)}" if isinstance(said, str) else "") + instead)
        if res.status_code != 200:
            raise ApiError(502, "github_unreadable", f"api.github.com: HTTP {res.status_code}")
        return res


@contextmanager
def asking(need: str | None = None) -> Iterator[None]:
    """GitHub's failures as answers an agent can act on, naming the host only, never the token. A path outside the
    allowlist (github.Unlisted) isn't one: it's loam's bug, a 500, never sent."""
    try:
        yield
    except core.TooLarge as exc:
        raise ApiError(422, "too_large", f"{scrub(str(exc))}: list_github_files has each file's patch") from None
    except core.RetryableError as exc:
        wait = {"Retry-After": str(ceil(exc.retry_after))} if exc.retry_after else None
        raise ApiError(503, "github_unavailable", f"{scrub(str(exc))}. Try again later", wait) from None
    except (core.IntegrationError, SecretError) as exc:
        why = f" (this needs {github.READS_SAID[need]}: Read-only on the token)" if need else ""
        raise ApiError(502, "github_refused", f"{scrub(str(exc))}{why}") from None


def _agent(conn: sqlite3.Connection, principal: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (principal,)).fetchone()


def _within(conn: sqlite3.Connection, agent_id: int) -> None:
    """`429 rate_limited` once the agent's reads cost GitHub READS_PER_HOUR requests in the last hour, with when the
    oldest of them is an hour old (as github_act's `_count`); before GitHub is asked.

    staff-engineer: checked once a read, not a request, and outside any write, so reads in flight together, or one read's
    few requests (get_ci's three or four), may pass the limit by a few. The server's thread pool bounds that (accepted);
    a check per request inside `_spend`'s write is the upgrade, if it ever matters."""
    now = gateway._now()
    n, oldest = conn.execute("SELECT count(*), min(at) FROM github_read WHERE agent_id = ? AND at > ?",
                             (agent_id, gateway._iso(now - gateway.HOUR))).fetchone()
    if n >= READS_PER_HOUR:
        frees = max(ceil((datetime.fromisoformat(oldest) + gateway.HOUR - now).total_seconds() / 60), 1)
        raise ApiError(429, "rate_limited", f"Your reads asked GitHub {n} times in the last hour, an agent's limit; the next one frees up"
                                            f" in {frees} min", {"Retry-After": str(frees * 60)})


def _spend(conn: sqlite3.Connection, agent_id: int) -> None:
    """One GitHub request of the agent's reads, in its own write; the rows an hour old go with it."""
    now = gateway._now()
    with db.write(conn):
        conn.execute("DELETE FROM github_read WHERE at <= ?", (gateway._iso(now - gateway.HOUR),))
        conn.execute("INSERT INTO github_read (agent_id, at) VALUES (?, ?)", (agent_id, gateway._iso(now)))


class _Counted(github.Api):
    """The account's API for an agent's read: each request sent counts toward its hour (`_within`), but a 304, which
    costs GitHub's rate limit nothing. Counted once answered, or once it failed: one without an answer may have cost."""

    def __init__(self, ctx: core.Ctx, conn: sqlite3.Connection, agent_id: int):
        super().__init__(ctx)
        self._conn, self._agent_id = conn, agent_id

    def get(self, *args, **kwargs) -> httpx.Response:
        try:
            res = super().get(*args, **kwargs)
        except BaseException:
            with suppress(sqlite3.Error):  # a count that fails (the database busy) never replaces GitHub's error
                _spend(self._conn, self._agent_id)
            raise
        if res.status_code != 304:
            _spend(self._conn, self._agent_id)
        return res


def _config(integration: sqlite3.Row) -> github.GitHubConfig:
    return github.GitHubConfig.model_validate(json.loads(integration["config_json"]))


def open_repo(request: Request, conn: sqlite3.Connection, repo_id: int) -> Repo:
    """The repository `repo_id` (its source id) for the agent asking, once each check holds, in this order: its grant
    reaches it and the account is switched on (else 404); its reads cost GitHub fewer than READS_PER_HOUR requests in
    the last hour (else 429, `_within`); GitHub's answer for it now (github.fresh, by id, conditional, its requests
    counted: `_Counted`), classified: none is 404 gone, and above `standard` raises the run (`_raise`). Only then may the
    caller read; what, the token decides."""
    principal = get_principal(request)
    row = _agent(conn, principal)
    source = next((s for s in agents.github_reach(conn, row) if s["id"] == repo_id and s["account_enabled"]), None) if row else None
    if source is None:
        raise NotFound("No such repository: list_github_repos lists those you may read")
    integration = store.get_integration(conn, source["integration_id"])
    config = _config(integration)
    _within(conn, principal)
    ctx = engine.make_ctx(request.app.state.integrations, integration, [])
    with asking():
        api = _Counted(ctx, conn, principal)
        now = github.fresh(api, source, config.login)
    if now is None:
        raise ApiError(404, "gone", f"GitHub doesn't show {source['name']} to loam's token any more: it was deleted, or the token"
                                    " no longer has it")
    status, name = now
    if (level := github.classify(status, source["level"])) != "standard":
        _raise(conn, request, principal, name, level)
    return Repo(api, source["remote_id"], name)


def _raise(conn: sqlite3.Connection, request: Request, principal: int, name: str, level: str) -> None:
    """GitHub says the repository isn't public now, at `level`, its answer of the moment and not loam's last sync (ADR
    0066): above what the agent is handed (agents.handable: its clearance; outside a run, the level its grants keep it
    at already, since nothing would hold more) it's `403 clearance`, nothing read; else a run is raised to it from here
    until it ends, whatever its agent's grants or the repository say by then."""
    run = request.state.in_run
    if levels.rank(level) > (cap := agents.handable(conn, principal, run)):
        clearance = conn.execute("SELECT clearance FROM agent WHERE id = ?", (principal,)).fetchone()["clearance"]
        ceiling = agents.cleared(conn, principal, run)  # a run's, under its ceiling
        why = (f"this run's ceiling is {ceiling}" if run is not None and ceiling != clearance and not levels.above(level, clearance)
               else f"{request.state.principal_name}'s clearance is {clearance}" if levels.above(level, clearance) or run is not None
               else f"outside a run {request.state.principal_name} reads only up to {levels.LEVELS[cap]}: read it during a run")
        raise ApiError(403, "clearance", f"GitHub says {name} is {level} now, and {why}. Nothing was read")
    agents.taint(conn, run, levels.rank(level), f"{name}, a {level} repository")


# --- shapes: what an answer keeps of GitHub's -------------------------------------------------------------------------


def _who(x: dict) -> str | None:
    user = x.get("user")
    return user.get("login") if isinstance(user, dict) and isinstance(user.get("login"), str) else None


def _clip(value, most: int) -> str | None:
    """A text from GitHub within `most` bytes as sent (http.clip), None when it's none. Cut to `most` characters first: no
    more could fit, and measuring all of a long one would cost seconds a page."""
    return clip(value[:most + 1], most) if isinstance(value, str) else None


def _text(value, most: int = TEXT_MAX) -> dict:
    """A text from GitHub within `most` bytes: {"body", "clipped"}."""
    text = value if isinstance(value, str) else ""
    kept = _clip(text, most)
    return {"body": kept, "clipped": kept != text}


def _issue(x: dict) -> dict:
    """An issue or a pull request as a search hit or an issue's head: everything but its body."""
    labels = [label["name"] for label in x.get("labels") or [] if isinstance(label, dict) and isinstance(label.get("name"), str)]
    return {"number": x["number"], "kind": "pull_request" if x.get("pull_request") else "issue",
            "title": _clip(str(x.get("title") or ""), TITLE_MAX), "state": x.get("state"), "author": _who(x),
            "labels": [_clip(n, 200) for n in labels[:LABELS_MAX]], "comments": x.get("comments"),
            "created_at": x.get("created_at"), "updated_at": x.get("updated_at"), "closed_at": x.get("closed_at"), "url": x.get("html_url")}


def _ref(x) -> dict | None:
    return {"ref": _clip(x.get("ref"), 300), "sha": x.get("sha"), "label": _clip(x.get("label"), 400)} if isinstance(x, dict) else None


def _comment(x: dict) -> dict:
    return {"id": x["id"], "author": _who(x), "created_at": x.get("created_at"), "updated_at": x.get("updated_at"),
            "url": x.get("html_url")} | _text(x.get("body"))


def _file(x: dict) -> dict:
    patch = x.get("patch")
    kept = _text(patch) if isinstance(patch, str) else {"body": None, "clipped": False}
    return {"filename": _clip(x.get("filename"), PATH_MAX), "status": x.get("status"), "additions": x.get("additions"), "deletions": x.get("deletions"),
            "previous_filename": _clip(x.get("previous_filename"), PATH_MAX), "patch": kept["body"], "patch_clipped": kept["clipped"]}


def _review(x: dict) -> dict:
    return {"id": x["id"], "author": _who(x), "state": x.get("state"), "submitted_at": x.get("submitted_at"),
            "commit_id": x.get("commit_id"), "url": x.get("html_url")} | _text(x.get("body"))


def _line_comment(x: dict) -> dict:
    """A review's line comment: `thread` is the id of the comment that opened its thread (itself when it did)."""
    return {"id": x["id"], "thread": x.get("in_reply_to_id") or x["id"], "review_id": x.get("pull_request_review_id"),
            "author": _who(x), "path": _clip(x.get("path"), PATH_MAX), "line": x.get("line"), "start_line": x.get("start_line"), "side": x.get("side"),
            "original_line": x.get("original_line"), "outdated": x.get("line") is None, "commit_id": x.get("commit_id"),
            "diff_hunk": _clip(x.get("diff_hunk"), HUNK_MAX), "created_at": x.get("created_at"),
            "updated_at": x.get("updated_at"), "url": x.get("html_url")} | _text(x.get("body"))


def _shaped(shape: Callable[[dict], dict | None], x) -> dict | None:
    try:
        return shape(x) if isinstance(x, dict) else None
    except (KeyError, TypeError) as exc:
        raise ApiError(502, "github_unreadable", f"api.github.com: an answer loam can't read ({type(exc).__name__})") from None


def _page(request: Request, items: list, offset: int, key: str, shape: Callable[[dict], dict | None], full: bool) -> dict:
    """One answer of a GitHub list from `offset`, `items` being GitHub's page of PER_PAGE that holds it: from there as many
    as fit the budget (http.fill). `next_offset` is the next item's, on this page or the next one (`full`: GitHub's page
    was full, so there may be one); null after the last. `shape` None drops an item (another repository's search hit)."""
    base = offset - offset % PER_PAGE
    shaped = [_shaped(shape, x) for x in items]  # once: fill measures many pages

    def answer(page, after: int | None) -> dict:
        nxt = base + after if after is not None else base + len(items) if full else None
        return {key: [y for y in page if y is not None], "next_offset": nxt}

    return fill(shaped, offset - base, PER_PAGE, answer, budget(request))


def _listed(repo: Repo, rest: str, offset: int, what: str, need: str, params: dict | None = None) -> tuple[list, bool]:
    """GitHub's page of PER_PAGE that holds item `offset` of /repositories/{id}{rest}, and whether it was full."""
    got = repo.json(repo.at(rest), (params or {}) | {"per_page": PER_PAGE, "page": offset // PER_PAGE + 1}, what=what, need=need)
    if not isinstance(got, list):
        raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")
    return got, len(got) == PER_PAGE


def fingerprint(text: str) -> str:
    """A text's `version`: the first 16 hex of its sha256."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def asked_version(offset: int, version: str | None, what: str) -> None:
    """A text read in pages names the version it's reading past its first page (`422` without it), before GitHub is
    asked: a text its author can change (a diff, a description) is one version end to end (`one_version`)."""
    if offset and version is None:
        raise Invalid(f"version: pass the version your first page of {what} gave (offset 0 gives it)")
    if version is not None and not VERSION.fullmatch(version):
        raise Invalid(f"version: the 16 characters your first page of {what} gave")


def one_version(request: Request, text: str, offset: int, version: str | None, now: str, what: str,
                answer: Callable[[str, int | None], dict]) -> dict:
    """`text` from character `offset`, in pages (http.fill), each answer with its `version` (`now`, the text's
    fingerprint). A page asked for at another version is `409 changed`: what its author changed between two pages
    (a push, an edited description) never reaches the reader stitched into the rest, hiding part of either."""
    if version is not None and version != now:
        raise ApiError(409, "changed", f"{what} changed since your first page: read it again from offset 0")
    return fill(text, offset, len(text), lambda page, after: answer(page, after) | {"version": now}, budget(request))


def _body(request: Request, head: dict, body, offset: int, version: str | None, what: str) -> dict:
    """An issue's or a pull request's head, and its body from character `offset`, in pages of one version."""
    text = body if isinstance(body, str) else ""
    return one_version(request, text, offset, version, fingerprint(text), what,
                       lambda page, after: head | {"body": page, "body_size": len(text), "next_offset": after})


# --- routes ------------------------------------------------------------------------------------------------------------


@router.get("/github/repos")
def list_repos(request: Request, conn: Conn, ref: Annotated[str | None, Query(max_length=300)] = None, offset: Offset = 0) -> dict:
    """The repositories one may read: an agent, those its grants reach on accounts switched on; you, every account's
    switched-on ones. `ref` (owner/name, owner/name#123, or a github.com link to one, an issue or a pull request) keeps
    the repository it names, and `number` is the issue's or pull request's, or null. By the name loam knows it by: a
    repository renamed on GitHub is found by its new name once Discover has run."""
    principal = get_principal(request)
    if principal == agents.OWNER_ID:
        accounts = conn.execute("SELECT * FROM integration WHERE kind = 'github' ORDER BY name COLLATE NOCASE").fetchall()
        rows = conn.execute("SELECT s.* FROM integration_source s JOIN integration i ON i.id = s.integration_id WHERE i.kind = 'github'"
                            " AND s.visible = 1 ORDER BY s.name COLLATE NOCASE").fetchall()
    else:
        row = _agent(conn, principal)
        rows = [s for s in agents.github_reach(conn, row) if s["account_enabled"]] if row else []
        ids = sorted({s["integration_id"] for s in rows})
        accounts = conn.execute(f"SELECT * FROM integration WHERE id IN ({', '.join('?' * len(ids))}) ORDER BY name COLLATE NOCASE", ids).fetchall()
    number = None
    if ref is not None:
        named = REF.fullmatch(ref.strip())
        if named is None:
            raise Invalid("ref: owner/name, owner/name#123, or a github.com link to a repository, an issue or a pull request")
        rows = [s for s in rows if s["name"].casefold() == f"{named['owner']}/{named['name']}".casefold()]
        number = int(named["n"] or named["m"]) if named["n"] or named["m"] else None
    shown = [{"id": a["id"], "name": a["name"], "login": _config(a).login, "enabled": bool(a["enabled"])}
             for a in accounts]
    repos = [{"id": s["id"], "name": s["name"], "account_id": s["integration_id"], "level": github.level(s),
              "archived": github.GitHub.status(s["cursor"]).get("archived", False)} for s in rows]
    return fill(repos, offset, len(repos), lambda page, after: {"accounts": shown, "repos": list(page), "number": number, "next_offset": after},
                budget(request))


@api_router.get("/github/repos/{repo_id}/search")
def search(request: Request, conn: Conn, repo_id: int, kind: Literal["issue", "pull_request"], q: Annotated[str, Query(max_length=256)] = "",
           state: Literal["open", "closed"] | None = None, offset: Offset = 0) -> dict:
    """Issues, or pull requests, of the repository: GitHub's search, most recently updated first, `q` its words and
    qualifiers (label:, author:, is:merged…), never another repository's (repo:, org:, user: and owner: are refused, and
    every hit is checked to be this repository's and of `kind`). One kind a search, so each needs only its own read, and
    GitHub's search is asked for one, as it wants."""
    if QUALIFIER.search(q):
        raise Invalid("q searches this repository only: leave out repo:, org:, user: and owner:")
    need = "issues" if kind == "issue" else "pull_requests"
    repo = open_repo(request, conn, repo_id)
    if offset >= 1000:  # GitHub's search answers its first 1,000 hits only
        return {"items": [], "next_offset": None}
    words = [f"repo:{repo.name}", "is:issue" if kind == "issue" else "is:pr", f"is:{state}" if state else "", q]
    got = repo.json("/search/issues", {"q": " ".join(w for w in words if w), "sort": "updated", "order": "desc", "per_page": PER_PAGE,
                                       "page": offset // PER_PAGE + 1}, what="such search", need=need)
    items = got.get("items") if isinstance(got, dict) else None
    if not isinstance(items, list):
        raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")
    here = f"{github.API}/repos/{repo.name}".casefold()

    def hit(x: dict) -> dict | None:  # another repository's, or another kind: never shown
        found = _issue(x)
        return found if str(x.get("repository_url", "")).casefold() == here and found["kind"] == kind else None

    full = len(items) == PER_PAGE and offset - offset % PER_PAGE + PER_PAGE < 1000
    return _page(request, items, offset, "items", hit, full)


@api_router.get("/github/repos/{repo_id}/issues/{number}")
def get_issue(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0, version: Version = None) -> dict:
    """An issue: its title, state, labels, author and dates, and its body in pages of one version (`one_version`). A pull
    request's number answers 422: get_github_pull_request reads it."""
    asked_version(offset, version, "this issue")
    repo = open_repo(request, conn, repo_id)
    x = repo.json(repo.at(f"/issues/{number}"), what=f"issue #{number}", need="issues")
    if not isinstance(x, dict):
        raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")
    if x.get("pull_request"):
        raise Invalid(f"#{number} is a pull request: get_github_pull_request reads it")
    head = _shaped(lambda y: _issue(y) | {"assignees": [a.get("login") for a in y.get("assignees") or [] if isinstance(a, dict)][:LABELS_MAX]}, x)
    return _body(request, head, x.get("body"), offset, version, "the issue")


@api_router.get("/github/repos/{repo_id}/pulls/{number}")
def get_pull(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0, version: Version = None) -> dict:
    """A pull request: its title, state, whether it's a draft or merged, its base and head (their sha), its size, the
    reviews it asks for, and its body in pages of one version (`one_version`)."""
    asked_version(offset, version, "this pull request")
    repo = open_repo(request, conn, repo_id)
    x = repo.json(repo.at(f"/pulls/{number}"), what=f"pull request #{number}", need="pull_requests")
    if not isinstance(x, dict):
        raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")

    def head(y: dict) -> dict:
        return _issue(y | {"pull_request": True}) | {
            "draft": y.get("draft") is True, "merged": y.get("merged") is True, "merged_at": y.get("merged_at"),
            "base": _ref(y.get("base")), "head": _ref(y.get("head")), "commits": y.get("commits"), "changed_files": y.get("changed_files"),
            "additions": y.get("additions"), "deletions": y.get("deletions"), "review_comments": y.get("review_comments"),
            "requested_reviewers": [r.get("login") for r in y.get("requested_reviewers") or [] if isinstance(r, dict)][:LABELS_MAX]}

    return _body(request, _shaped(head, x), x.get("body"), offset, version, "the pull request's description")


@api_router.get("/github/repos/{repo_id}/issues/{number}/comments")
def list_comments(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0) -> dict:
    """The conversation of an issue or a pull request, oldest first: each comment's author, dates and text (`clipped`
    past TEXT_MAX bytes). A pull request's line comments are list_github_review_comments'."""
    repo = open_repo(request, conn, repo_id)
    items, full = _listed(repo, f"/issues/{number}/comments", offset, f"issue or pull request #{number}", "issues")
    return _page(request, items, offset, "comments", _comment, full)


@api_router.get("/github/repos/{repo_id}/pulls/{number}/files")
def list_files(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0) -> dict:
    """A pull request's changed files, as GitHub lists them (at most 3,000): name, status, lines added and deleted, and
    its patch (`patch_clipped` past TEXT_MAX bytes; null for a binary file, or one too large for GitHub to show)."""
    repo = open_repo(request, conn, repo_id)
    items, full = _listed(repo, f"/pulls/{number}/files", offset, f"pull request #{number}", "pull_requests")
    return _page(request, items, offset, "files", _file, full)


class Diffs:
    """The last DIFFS_KEPT diffs read, by (database, repository source id, number), each with GitHub's ETag for it and
    its `version`: what lets a later page be a 304, which moves no body and costs no rate limit. Only bodies: every read
    still checks the grant and the repository's fresh answer first (open_repo), and asks GitHub, conditionally.

    staff-engineer: in memory, a process's own, at most DIFFS_KEPT diffs of up to the contract's 20 MB each; a restart
    empties it, which costs one whole download a diff."""

    def __init__(self):
        self._kept: OrderedDict[tuple, tuple[str, str, str]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple) -> tuple[str, str, str] | None:
        with self._lock:
            if key in self._kept:
                self._kept.move_to_end(key)
            return self._kept.get(key)

    def keep(self, key: tuple, etag: str, text: str) -> tuple[str, str, str]:
        kept = (etag, text, fingerprint(text))
        with self._lock:
            self._kept[key] = kept
            self._kept.move_to_end(key)
            while len(self._kept) > DIFFS_KEPT:
                self._kept.popitem(last=False)
        return kept


diffs = Diffs()


@api_router.get("/github/repos/{repo_id}/pulls/{number}/diff")
def get_diff(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0, version: Version = None) -> dict:
    """A pull request's whole diff, unified, from character `offset`, in pages: no size cap of loam's. One
    version end to end: each answer says its `version`, and a page after the first must pass it back (`422` without it);
    the diff changed since (a push) is `409 changed`, so no answer stitches two versions together. Asked with the kept
    diff's ETag: an unchanged one is a 304, free."""
    asked_version(offset, version, "this diff")
    repo = open_repo(request, conn, repo_id)
    key = (request.app.state.settings.db_path, repo_id, number)
    kept = diffs.get(key)
    res = repo.get(repo.at(f"/pulls/{number}"), what=f"pull request #{number}", need="pull_requests", accept=DIFF,
                   instead=". list_github_files has each file's patch", etag=kept[0] if kept else None)
    if res.status_code != 304:  # a 304 only answers the kept diff's own ETag
        kept = diffs.keep(key, res.headers.get("etag") or "", res.text)  # none: the next page downloads it again
    _, text, now = kept
    return one_version(request, text, offset, version, now, "the pull request",
                       lambda page, after: {"diff": page, "size": len(text), "next_offset": after})


@api_router.get("/github/repos/{repo_id}/pulls/{number}/reviews")
def list_reviews(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0) -> dict:
    """A pull request's reviews, oldest first: who, Approved, Changes requested or Commented, when, and its text."""
    repo = open_repo(request, conn, repo_id)
    items, full = _listed(repo, f"/pulls/{number}/reviews", offset, f"pull request #{number}", "pull_requests")
    return _page(request, items, offset, "reviews", _review, full)


@api_router.get("/github/repos/{repo_id}/pulls/{number}/comments")
def list_review_comments(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0) -> dict:
    """A pull request's line comments, oldest first: each with its `thread` (the id of the comment that opened it), its
    file, line and diff hunk, whether it's on an outdated line, and its text."""
    repo = open_repo(request, conn, repo_id)
    items, full = _listed(repo, f"/pulls/{number}/comments", offset, f"pull request #{number}", "pull_requests")
    return _page(request, items, offset, "comments", _line_comment, full)


@api_router.get("/github/repos/{repo_id}/pulls/{number}/ci")
def get_ci(request: Request, conn: Conn, repo_id: int, number: Number, offset: Offset = 0) -> dict:
    """CI on a pull request's head commit: its commit statuses (with Commit statuses read) and its GitHub Actions runs
    (with Actions read), each one `check`. Another app's check runs aren't read (ADR 0063: a fine-grained token's reach
    there is unknown). `state` is GitHub's combined status of the statuses. What the token may not read of the two
    (GitHub refuses it) is left out, and `read` says which were read."""
    repo = open_repo(request, conn, repo_id)
    pull = repo.json(repo.at(f"/pulls/{number}"), what=f"pull request #{number}", need="pull_requests")
    sha = pull.get("head", {}).get("sha") if isinstance(pull, dict) and isinstance(pull.get("head"), dict) else None
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")
    checks, state, totals, read = [], None, {}, []

    def asked(path: str, params: dict, what: str, need: str):
        """GitHub's JSON, or None when the token may not read it (a 403 that names no rate limit, or a 404)."""
        try:
            found = repo.json(repo.at(path), params, what=what, need=need)
        except ApiError as exc:
            if exc.code in ("github_refused", "not_found"):
                return None
            raise
        read.append(need)
        return found

    if (combined := asked(f"/commits/{sha}/status", {"per_page": CHECKS_MAX}, f"commit {sha}", "statuses")) is not None:
        state = combined.get("state") if isinstance(combined, dict) else None
        totals["statuses_total"] = combined.get("total_count") if isinstance(combined, dict) else None
        checks += [{"type": "status", "name": _clip(str(s.get("context") or ""), 300), "state": s.get("state"),
                    "description": _clip(str(s.get("description") or ""), 500), "url": _clip(s.get("target_url"), 1_000), "updated_at": s.get("updated_at")}
                   for s in (combined.get("statuses") or [] if isinstance(combined, dict) else []) if isinstance(s, dict)]
    if (runs := asked("/actions/runs", {"head_sha": sha, "per_page": CHECKS_MAX}, "Actions", "actions")) is not None:
        totals["runs_total"] = runs.get("total_count") if isinstance(runs, dict) else None
        checks += [{"type": "actions_run", "name": _clip(str(r.get("name") or ""), 300), "status": r.get("status"), "conclusion": r.get("conclusion"),
                    "event": _clip(r.get("event"), 100), "attempt": r.get("run_attempt"), "url": _clip(r.get("html_url"), 1_000), "updated_at": r.get("updated_at")}
                   for r in (runs.get("workflow_runs") or [] if isinstance(runs, dict) else []) if isinstance(r, dict)]
    head = {"sha": sha, "state": state, "read": read} | totals
    if not checks:  # nothing found is no passing CI: the agent mustn't report it as green
        said = " or ".join({"statuses": "commit statuses", "actions": "Actions runs"}[r] for r in read) or "checks"
        head["note"] = (f"No {said} on this commit. CI that reports only through other apps' check runs isn't read"
                        + ("" if len(read) == 2 else ", nor what the token may not read") + ": this is no passing CI, and none failing either.")
    return fill(checks, offset, len(checks), lambda page, after: head | {"checks": list(page), "next_offset": after}, budget(request))


# --- anything else the token may read ----------------------------------------------------------------------------

JSON, RAW = "application/vnd.github+json", "application/vnd.github.raw+json"
RAW_MAX = 1_000_000  # bytes of a file's text read raw: past it, `too_large` (each page downloads it again)
FIELDS_MAX = 50  # query parameters of one path
_UNSAFE = re.compile(r"[\x00-\x1f\x7f\\]")  # in a path: a control character, or a backslash some servers take for a /
_ADDRESS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//")  # a scheme, or a host without one


def relative(asked: str) -> tuple[str, list[tuple[str, str]]]:
    """A path an agent asks for under a repository (`contents/README.md`, `commits?sha=main&per_page=10`), as loam sends
    it: (the part after /repositories/{id}, each segment percent-encoded by loam; the query's pairs). Decoded once and
    checked as decoded, then encoded whole (quote, safe=""), so an escape can't hide `..`, a `/` or a `\\` from the
    check. `422` for an address, a #fragment, a `.`, `..` or empty segment, a control character or a backslash, or a
    path that names a repository itself."""
    where, _, query = asked.partition("?")
    plain = unquote(where)
    if "#" in asked:
        raise Invalid("path: without a #fragment")
    if _ADDRESS.match(plain) or "://" in plain:
        raise Invalid("path: a path within the repository, as contents/README.md, never an address")
    inner = plain.removeprefix("/").removesuffix("/")
    parts = inner.split("/") if inner else []
    if any(p in ("", ".", "..") or _UNSAFE.search(p) for p in parts):
        raise Invalid("path: no part between / empty, . or .., and no backslash or control character")
    if parts and parts[0].casefold() in ("repos", "repositories"):
        raise Invalid("path: relative to this repository, as contents/README.md: never another repository's")
    try:
        pairs = parse_qsl(query, keep_blank_values=True, max_num_fields=FIELDS_MAX)
    except ValueError:
        raise Invalid(f"path: at most {FIELDS_MAX} query parameters") from None
    return "".join("/" + quote(p, safe="") for p in parts), pairs


def _next_page(res: httpx.Response, repo: Repo) -> str | None:
    """GitHub's next page (its `Link` header), as the path to ask for next, relative to the repository and escaped as
    GitHub escaped it; None after the last. One that points anywhere but this repository on api.github.com is never followed."""
    link = res.links.get("next", {}).get("url")
    if not link:
        return None
    url, base = httpx.URL(link), repo.at("")
    path, _, query = url.raw_path.decode("ascii", "replace").partition("?")
    if url.scheme != "https" or url.host != github.HOST or url.port is not None or url.userinfo or not (path == base or path.startswith(base + "/")):
        raise ApiError(502, "github_unreadable", "api.github.com: its next page is outside this repository, which loam doesn't follow")
    return path.removeprefix(base).removeprefix("/") + (f"?{query}" if query else "")  # as sent: `relative` decodes it once


SIGNED = ("token", "jwt")  # what GitHub signs a githubusercontent.com address with: a private file's, a private image's


def unsigned(value):
    """GitHub's JSON with the signature (SIGNED) taken out of every githubusercontent.com address in it (a private file's
    `download_url`, a private image's link): an agent fetching it would reach GitHub with a credential, outside loam.
    Only a string that is an address and nothing else (no whitespace at all): text that holds one, a commit message or
    a body, stays as GitHub wrote it. Only the signing pairs go, the rest of the query byte for byte; an address with
    none comes back unchanged."""
    if isinstance(value, dict):
        return {k: unsigned(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unsigned(v) for v in value]
    if not isinstance(value, str) or "githubusercontent.com" not in value.casefold() or any(c.isspace() for c in value):
        return value
    try:
        url = urlsplit(value)
        host = url.hostname or ""
    except ValueError:
        return value
    if host != "githubusercontent.com" and not host.endswith(".githubusercontent.com"):
        return value
    pairs = url.query.split("&")
    kept = [p for p in pairs if unquote(p.partition("=")[0]).casefold() not in SIGNED]
    return value if len(kept) == len(pairs) else urlunsplit(url._replace(query="&".join(kept)))


@api_router.get("/github/repos/{repo_id}/api")
def api_get(request: Request, conn: Conn, repo_id: int, path: Annotated[str, Query(max_length=2_000)] = "", raw: bool = False,
            offset: Offset = 0, version: Version = None) -> dict:
    """Any GET under the repository that the token may make: `path` relative to it, with its query
    (`commits?per_page=10`, `contents/README.md?ref=main`, `releases/latest`), checked by `relative`. GitHub's JSON as
    `json` with its `status`, and `next`, the path of GitHub's next page (its `Link` header), or null; an answer over the
    budget is `422 too_large`. With `raw`, a file's text (GitHub's raw media type) in pages of one version (`one_version`),
    at most RAW_MAX bytes. The token's refusal names the permission GitHub says the read needs. The repository's checks
    are every read's (`open_repo`): the token decides what it may read."""
    rest, pairs = relative(path)
    if not raw and (offset or version is not None):
        raise Invalid("offset and version page a file's text: ask with raw true")
    asked_version(offset, version, "this file")
    repo = open_repo(request, conn, repo_id)
    shown = _clip(path, 300)
    with asking():
        try:  # a file's text over RAW_MAX is refused on its Content-Length, before it's downloaded
            res = repo.api.get(repo.at(rest), pairs, accept=RAW if raw else JSON, **({"limit": RAW_MAX} if raw else {}))
        except core.TooLarge:
            raise ApiError(422, "too_large", f"{shown} is over the {RAW_MAX:,} bytes loam reads of a file" if raw else
                           f"GitHub's answer for {shown} is over {core.MAX_BODY // 2**20} MB: ask for less") from None
    if res.status_code == 404:  # GitHub names a permission on an ordinary 404 too: what reading it needs, never that the token lacks it
        want = github.needs(res, "")
        raise ApiError(404, "not_found", f"GitHub has nothing at {shown} in {repo.name}, or the token may not read it: GitHub answers 404"
                                         " for both" + (f" (reading it needs {want})" if want else ""))
    if res.status_code >= 300:  # a request GitHub won't answer, and says why (an empty repository's 409, a 422)
        try:
            said = res.json().get("message")
        except (ValueError, AttributeError):
            said = None
        raise ApiError(422, "github_refused_request",
                       f"GitHub refused it (HTTP {res.status_code})" + (f": {_clip(said, 300)}" if isinstance(said, str) else ""))
    if raw:
        try:
            text = res.content.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(422, "not_text", f"{shown} isn't text (UTF-8): loam reads a file's text only") from None
        return one_version(request, text, offset, version, fingerprint(text), "the file",
                           lambda page, after: {"text": page, "size": len(text), "next_offset": after})
    try:
        found = unsigned(res.json()) if res.content else None
    except ValueError:
        raise ApiError(502, "github_unreadable", "api.github.com: an answer that isn't JSON: ask with raw true for a file's text") from None
    answer = {"status": res.status_code, "json": found, "next": _next_page(res, repo)}
    if (limit := budget(request)) is not None and (size := answer_size(answer)) > limit:
        raise ApiError(422, "too_large", f"GitHub's answer is {size:,} bytes, over the {limit:,} an answer may hold: ask for less"
                                         " (per_page=5, a narrower path, or raw true for a file's text)")
    return answer
