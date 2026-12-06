"""Agents act on GitHub through loam, as you (ADR 0063): through the gateway's policy, its Approvals, its stop
and its audit, as messages do (loam.gateway). Agents never reach GitHub (ADR 0004): loam does, with the account's token.

**Writes follow the token:** any write the token may make (POST, PATCH, PUT, DELETE) under a repository the
agent's `act` grant reaches, through one general tool (`github_api_write`, `POST /github/repos/{repo_id}/api`), by
repository id, on part 1's path guard (github_read.relative) and host lock (github.allowed), never redirected. Five
convenience tools stay, each one kind of write with its own checks first: a comment on an issue or a pull request
(`comment_on_github`); an issue opened, with a title and a text only (`open_github_issue`); labels added (`add_github_labels`)
and one removed (`remove_github_label`); a pull request reviewed, with line comments (`review_github_pull_request`). The
general tool refuses those five kinds and names the tool: a convenience, not a control, since a sibling kind (`PUT
/issues/{number}/labels`) skips those checks, and is held as every write is. A label must exist already: GitHub makes
one it hasn't got when it's added (checked by hand), which changes the repository, so loam asks for each first
(`GET R/labels/{name}`) and never sends one it doesn't find, when it's asked and again on Post. A review is of the head
the agent read (`commit_id`): GitHub takes a review of a commit that isn't the head (checked by hand), so loam
asks for the pull request (`GET R/pulls/{n}`) when it's asked (`409 changed`) and again on Post, with the base it had
then (`409 stale`), and never sends one whose head or base moved; each line comment must be on a line of the diff then
(`GET R/pulls/{n}/files`, `422 not_in_diff`).

**Every write is held in Approvals** until you decide: Allow once (this write), Allow always (writes of its kind, on this
repository, by this agent, from then on: `github_allowance`, and only with your fresh 6-digit code, ADR 0061), or Refuse.
A write's kind is its method and GitHub's path template (`kind`, KINDS: "PUT /contents/{path}", commit a file); a path
loam has no template for is a kind of its own, its exact path, which no other write's allowance matches. Settings lists
the allowances per repository, and removing one needs no code.

**The policy, `decide`**, plain code with no model calls, run twice: on what loam knows (the last sync's class, the
counts) before GitHub is asked anything, so a refusal costs GitHub nothing; then, after GitHub's fresh answer (the
token's login, the repository by id, conditional: github.fresh), in the one write that decides, logs and holds it.
1. Stopped: the global stop (Approvals' switch stops GitHub actions too), the agent paused, no grant reaching the
   repository (`404`, as for reads: an agent can't learn a repository exists), the account switched off, a `read`
   grant (`403 no_grant`); then, on the fresh answer, the repository gone (`404 gone`) or archived (`409 archived`).
2. The level rule (ADR 0066): the agent's level acting (agents.level_of: its definition's reach, what its run was
   handed, what another agent passed it; for Post, at least the level its run wrote it at, `outbox.level`) above the
   repository's (github.level, then GitHub's answer now: public is `standard`) is `403 level`. Never held. Then, on
   GitHub's answer, a label to add that GitHub hasn't got by exactly that name (`422 no_such_label`); a review whose pull
   request has another head than its `commit_id` (`409 changed`; on Post, or another base too, `409 stale`); a line
   comment not on a line of the diff (`422 not_in_diff`).
3. A loop: the same action (its content hash) sent or held for the agent in the last hour is `409 duplicate`; the
   agent's actions sent or held in the last hour at its `max_sends_per_hour`, or the account's (every agent's) at
   ACCOUNT_PER_HOUR, `429 rate_limited`. Failed ones count toward the account's only, and so do refusals decided on
   GitHub's answer (gone, archived, above its level now, a missing label, a moved head, a line off the diff),
   so a loop on a refusal can't hammer GitHub; a refusal decided before GitHub is asked counts toward neither. Refused,
   not held: Approvals is no sink for a loop.
4. Held, with every reason that applies (`held_for`, each its own words): no allowance for its kind, on this repository,
   for this agent (`allowed`, the only reason an allowance lifts); and what a text GitHub renders in your voice holds for
   (`holds`: a command for a bot, a suggestion, a reference to another repository, a link or an image elsewhere, an
   @mention, a hidden character, a text longer than MAX_SIZE), an issue's title and text checked together, a review's
   text and every line comment's together, a label's names too, and every string of a general write's JSON but a
   file's `content` (`rendered`). An allowance lifts none of those: what was "plain comments post without asking" stays
   exactly that once it's an allowance, and the reason says "allowed always, but held because its text holds …".
5. Otherwise posted.

Held actions wait in Approvals among held messages, their text shown raw. Allow once and Allow always (`approve`) check 1
and 2 again as things are now, against the row's own `level`, a review's head and base too, then post it; Allow always
takes your code and records the allowance in the same write. Allow once takes your code too for an approval (the owner's
decision of 2026-11-27, kept), a merge, a branch moved or deleted, a review dismissed, the repository's settings or the
repository deleted, and a kind loam has no words for (`code_needed`, CODE_KINDS). Refuse drops it.

**Posting is exactly one request** (`github.Api.write`, on `github.allowed`'s list), never sent twice by loam: GitHub's
writes take no idempotency key. A definite refusal (a 4xx: the token's permission; a locked conversation, which refuses
only someone without write access) is `failed`, and the agent gets it; an outcome loam can't know (a timeout, a broken
connection, a 5xx, a rate limit) is held for you, since it may have posted, and while it waits the same action is a
duplicate however long ago it was asked. Every decision is a gateway_log row; a posted one keeps its URL (`result`) when
GitHub's answer points into the repository. Failed ones count toward the account's hourly limit, and so does a refusal
decided on GitHub's answer (`gateway_log.asked_github`: up to 33 GETs for a review), so a loop on a refusal can't
hammer GitHub; its next try is `429` before GitHub is asked anything.
"""

import base64
import hashlib
import html
import json
import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Path as RoutePath, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from loam import agents, auth, db, gateway, github_read, levels, secrets
from loam.errors import Invalid, NotFound
from loam.http import ApiError, answer_size, budget, clip, get_db, get_principal
from loam.integrations import core, engine, github, store
from loam.secrets import SecretError, scrub

ACCOUNT_PER_HOUR = 30  # GitHub actions sent, held, failed or refused on GitHub's answer an hour on one account, every agent's (2026-11-28)
MAX_SIZE = gateway.MAX_SIZE  # characters of an action's texts together: a longer one waits for you
TEXT_MAX = 65_536  # characters of a comment or an issue's text: GitHub's own limit
TITLE_MAX = 256  # characters of an issue's title: GitHub's own
LABEL_MAX, LABELS_MAX = 50, 20  # characters of a label's name (GitHub's own), and labels an action
MAY_HAVE_POSTED = "it may have posted it"  # in the audit's reason of every unknown outcome, the agent's own or a Post's
UNKNOWN = f"GitHub didn't answer for sure: {MAY_HAVE_POSTED}. Your owner decides"
# The permission GitHub documents for each action (said when a 403 has none); its one request is `request`'s.
_EITHER = "Issues: Read and write, or Pull requests: Read and write"
NEEDS = {"comment": _EITHER, "issue": "Issues: Read and write", "label_add": _EITHER, "label_remove": _EITHER,
         "review": "Pull requests: Read and write", "api": "the permission GitHub's documentation names for this write"}
LABELS = ("label_add", "label_remove")
COMMENTS_MAX = 100  # line comments a review (ADR 0063); a review's texts together are at most TEXT_MAX characters
FILES_PAGES = 30  # pages of 100 a pull request's files are read in, for those its line comments are on: GitHub lists 3,000 at most
JSON_MAX = 1_000_000  # bytes of a general write's JSON body (a file's content, in base64, is most of a commit's)
METHODS = ("POST", "PATCH", "PUT", "DELETE")  # every write GitHub's REST API has
ALWAYS_CODE = ("Allow always lets this agent make writes of this kind on this repository without asking you: it needs the 6-digit code"
               " your authenticator app shows now.")
api_router = APIRouter()  # /api/v1, the github scope (loam.tokens); each route checks the repository's own grant
owner_router = APIRouter()  # /ui/api, your session only: the allowances
log_ = logging.getLogger("loam")


# --- what a write is: its kind ---------------------------------------------------------------------------------

# A write's kind is its method and GitHub's path template under the repository (as GitHub's documentation writes it after
# /repos/{owner}/{repo}), its ids and names as placeholders, with what it does in plain words for Approvals and Settings.
# `{number}` is an issue's or a pull request's number and `{id}` any other id, both digits only; `{name}` is one
# segment (a label, a commit, a workflow's file); `{path}` one or more, last only (a file, a branch with a `/`). The
# first that matches is the kind, so a literal comes before a placeholder that would take it.
KINDS: tuple[tuple[str, str, str], ...] = (
    ("POST", "issues", "open an issue"),
    ("PATCH", "issues/{number}", "edit, close or reopen an issue or a pull request"),
    ("POST", "issues/{number}/comments", "comment on an issue or a pull request"),
    ("PATCH", "issues/comments/{id}", "edit a comment"),
    ("DELETE", "issues/comments/{id}", "delete a comment"),
    ("POST", "issues/comments/{id}/reactions", "react to a comment"),
    ("POST", "issues/{number}/reactions", "react to an issue or a pull request"),
    ("POST", "issues/{number}/labels", "add labels to an issue or a pull request"),
    ("PUT", "issues/{number}/labels", "replace every label of an issue or a pull request"),
    ("DELETE", "issues/{number}/labels", "remove every label from an issue or a pull request"),
    ("DELETE", "issues/{number}/labels/{name}", "remove a label from an issue or a pull request"),
    ("POST", "issues/{number}/assignees", "assign people to an issue or a pull request"),
    ("DELETE", "issues/{number}/assignees", "unassign people from an issue or a pull request"),
    ("PUT", "issues/{number}/lock", "lock a conversation"),
    ("DELETE", "issues/{number}/lock", "unlock a conversation"),
    ("POST", "labels", "create a label"),
    ("PATCH", "labels/{name}", "rename or recolour a label"),
    ("DELETE", "labels/{name}", "delete a label"),
    ("POST", "milestones", "create a milestone"),
    ("POST", "pulls", "open a pull request"),
    ("PATCH", "pulls/{number}", "edit, close or reopen a pull request, or change its base"),
    ("PUT", "pulls/{number}/merge", "merge a pull request"),
    ("PUT", "pulls/{number}/update-branch", "update a pull request's branch from its base"),
    ("POST", "pulls/{number}/reviews", "review a pull request (comment or request changes)"),
    ("POST", "pulls/{number}/reviews/{id}/events", "submit a pending review (comment or request changes)"),
    ("PUT", "pulls/{number}/reviews/{id}/dismissals", "dismiss a review"),
    ("DELETE", "pulls/{number}/reviews/{id}", "delete a pending review"),
    ("POST", "pulls/{number}/comments", "comment on a line of a pull request"),
    ("POST", "pulls/{number}/comments/{id}/replies", "reply to a line comment"),
    ("PATCH", "pulls/comments/{id}", "edit a line comment"),
    ("DELETE", "pulls/comments/{id}", "delete a line comment"),
    ("POST", "pulls/{number}/requested_reviewers", "ask people for a review"),
    ("DELETE", "pulls/{number}/requested_reviewers", "withdraw a request for a review"),
    ("PUT", "contents/{path}", "commit a file"),
    ("DELETE", "contents/{path}", "delete a file"),
    ("POST", "git/refs", "create a branch or a tag"),
    ("PATCH", "git/refs/heads/{path}", "move a branch, force-moving it too"),
    ("DELETE", "git/refs/heads/{path}", "delete a branch"),
    ("PATCH", "git/refs/tags/{path}", "move a tag"),
    ("DELETE", "git/refs/tags/{path}", "delete a tag"),
    ("POST", "git/blobs", "store a file's content (git)"),
    ("POST", "git/trees", "make a tree of files (git)"),
    ("POST", "git/commits", "make a commit (git)"),
    ("POST", "git/tags", "make an annotated tag (git)"),
    ("POST", "merges", "merge a branch into another"),
    ("POST", "branches/{name}/rename", "rename a branch"),
    ("POST", "commits/{name}/comments", "comment on a commit"),
    ("POST", "statuses/{name}", "set a commit's status"),
    ("POST", "releases", "publish a release"),
    ("PATCH", "releases/{id}", "edit a release"),
    ("DELETE", "releases/{id}", "delete a release"),
    ("POST", "actions/workflows/{name}/dispatches", "run a workflow"),
    ("POST", "actions/runs/{id}/rerun", "run a workflow run again"),
    ("POST", "actions/runs/{id}/rerun-failed-jobs", "run a workflow run's failed jobs again"),
    ("POST", "actions/runs/{id}/cancel", "cancel a workflow run"),
    ("POST", "dispatches", "start the repository's workflows with an event"),
    ("POST", "forks", "fork the repository"),
    ("PATCH", "", "change the repository's settings, its visibility, name or default branch too"),
    ("DELETE", "", "delete the repository"),
)
# An approval is its own kind, apart from the request it rides on (a review, or a pending review submitted): an Allow
# always for comments and requests for changes never lets an approval through, nor the other way round. Its key holds
# a space and a `{`, so no path loam sends is ever it.
APPROVE = "POST /pulls/{number}/reviews {event: APPROVE}"
APPROVE_PENDING = "POST /pulls/{number}/reviews/{id}/events {event: APPROVE}"
APPROVING = {"POST /pulls/{number}/reviews": APPROVE, "POST /pulls/{number}/reviews/{id}/events": APPROVE_PENDING}
WORDS = {f"{m} /{t}": words for m, t, words in KINDS} | {APPROVE: "approve a pull request",
                                                          APPROVE_PENDING: "approve a pull request by submitting a pending review"}
_ID = re.compile(r"[0-9]{1,20}")
# The convenience tools' kinds: the general write refuses them and names the tool, whose checks come first.
# staff-engineer: a convenience, not a control: a sibling kind (`PUT /issues/{number}/labels`, `POST /pulls/{number}/comments`)
# skips the tools' checks, and is held as every write is.
TOOLS = {"POST /issues/{number}/comments": "comment_on_github", "POST /issues": "open_github_issue",
         "POST /issues/{number}/labels": "add_github_labels", "DELETE /issues/{number}/labels/{name}": "remove_github_label",
         "POST /pulls/{number}/reviews": "review_github_pull_request", APPROVE: "review_github_pull_request"}
_CODE = "needs the 6-digit code your authenticator app shows now."
# The kinds whose every Allow takes your fresh 6-digit code, once too, each in its own words: an approval (the owner,
# 2026-11-27, part 4e, kept by an earlier issue: it can satisfy a branch rule and let its author merge), and the writes as weighty,
# which can't be taken back or change who may do what (the review, by default): a merge, a branch force-moved or
# deleted, a review dismissed, the repository's settings changed or the repository deleted. So is every kind loam has
# no words for (`code_needed`): transfers, collaborators, hooks, deploy keys, branch protection, rulesets, secrets.
# Routine writes (a commit, a comment, a label, an issue, a workflow run) take your session only.
CODE_KINDS = {APPROVE: f"Approving a pull request as you {_CODE}",
              APPROVE_PENDING: f"Approving a pull request as you {_CODE}",
              "PUT /pulls/{number}/merge": f"Merging a pull request as you {_CODE}",
              "POST /merges": f"Merging a branch into another as you {_CODE}",
              "PATCH /git/refs/heads/{path}": f"Moving a branch as you, which can force it past commits that are then lost, {_CODE}",
              "DELETE /git/refs/heads/{path}": f"Deleting a branch as you {_CODE}",
              "PUT /pulls/{number}/reviews/{id}/dismissals": f"Dismissing a review as you {_CODE}",
              "PATCH /": f"Changing the repository's settings as you, its visibility too, {_CODE}",
              "DELETE /": f"Deleting the repository as you {_CODE}"}
UNKNOWN_CODE = f"A write loam has no words for {_CODE}"
# What an Allow always lets through beyond its words, where that's more than they say.
COVERS = {"PUT /contents/{path}": "any file on any branch, workflow files included if the token has Workflows: Read and write"}
UNKNOWN_COVERS = "that method and path, with any request body"


def code_needed(kind_: str) -> str | None:
    """Why allowing a write of this kind once takes your code too, in its words, or None (your session suffices)."""
    return CODE_KINDS.get(kind_) or (None if kind_ in WORDS else UNKNOWN_CODE)


def covers(kind_: str) -> str | None:
    """What an Allow always of this kind lets through beyond its words, or None when they say it all."""
    return COVERS.get(kind_) or (None if kind_ in WORDS else UNKNOWN_COVERS)


def _fits(template: str, parts: list[str]) -> bool:
    want = template.split("/") if template else []
    for i, w in enumerate(want):
        if w == "{path}":
            return len(parts) > i
        if i >= len(parts) or (w in ("{number}", "{id}") and not _ID.fullmatch(parts[i])) or (w[0] != "{" and w != parts[i]):
            return False
    return len(parts) == len(want)


def kind(method: str, rest: str, body=None) -> str:
    """A write's kind: its method and the first template of KINDS its path under the repository fits (`rest`, as loam
    sends it: "" or "/issues/7/comments", each segment percent-encoded). One that fits none is a kind of its own, its
    method and exact path: never one another write's allowance matches, since loam's encoding leaves no `{` in a path.
    A review, or a pending review submitted, is an approval (APPROVING), its own kind, unless its JSON `body`'s `event`
    is a string that's COMMENT or REQUEST_CHANGES once stripped and upper-cased, or is absent from a review (GitHub
    leaves it pending): whatever else a server might read as APPROVE (`"APPROVE\\u0000"`, `["APPROVE"]`) is one.
    staff-engineer: fail closed by construction; a write GitHub adds later is its own kind until a row here names it."""
    parts = rest.split("/")[1:] if rest else []
    found = next((f"{m} /{t}" for m, t, _ in KINDS if m == method and _fits(t, parts)), f"{method} {rest or '/'}")
    if found not in APPROVING:
        return found
    event = body.get("event") if isinstance(body, dict) else None
    plain = event.strip().upper() in ("COMMENT", "REQUEST_CHANGES") if isinstance(event, str) else (
        found == "POST /pulls/{number}/reviews" and not (isinstance(body, dict) and "event" in body))
    return found if plain else APPROVING[found]


def said(kind_: str) -> str:
    """A kind in plain words ("commit a file"), or, for a path loam has no template for, the write itself."""
    return WORDS.get(kind_) or f"make this write, which loam has no words for ({kind_})"


# --- what a text holds for: pure, no GitHub -----------------------------------------------------------------------------

# A word a bot may act on: any /word, and bors, at the start or after any whitespace (Unicode's too: a no-break or
# ideographic space, \r, a line or paragraph separator) or a quote's or a list's mark, not only a line's first word: a
# workflow's `contains(body, '/deploy')` fires mid-line (a decided default, 2026-11-29).
COMMAND = re.compile(r"(?:^|(?<=[\s>*+-]))(/[^\s/]\S*|bors\b)", re.I)
# A fence that opens a suggestion, however GitHub renders one: indented, in a list item or a blockquote (nested too), of
# ``` or ~~~, three or more, whatever follows the word; on any line, a lone \r ending one as in CommonMark (`holds`
# makes each a \n first).
SUGGESTION = re.compile(r"^[ \t>*+\-0-9.)]*(?:`{3,}|~{3,})[ \t]*suggestion", re.I | re.M)
# GitHub's @mention and reference after anything but a letter or a digit: `_@alice_` (emphasis) mentions alice.
MENTION = re.compile(r"(?<![A-Za-z0-9])@[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:/[A-Za-z0-9_.-]+)?")
REFERENCE = re.compile(r"(?<![A-Za-z0-9/.-])([A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100})(#[0-9]+|@[0-9a-f]{7,40})", re.I)
FORK_COMMIT = re.compile(r"(?<![A-Za-z0-9/.-])[A-Za-z0-9-]{1,39}@[0-9a-f]{7,40}\b", re.I)  # user@sha: a commit of that user's fork
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")  # GitHub links it, as mailto:
URL = re.compile(r"(?:\b[a-z][a-z0-9+.-]*:)?//[^\s<>\"'`)\]]+|\bwww\.[^\s<>\"'`)\]]+", re.I)
# Where a markdown link or image, a reference definition or an HTML attribute points: a relative one GitHub resolves
# against the page, so loam can't place it.
TARGET = re.compile(r"\]\(\s*<?([^\s)>]*)|^[ \t>*+\-0-9.)]*\[[^\]\n]+\]:[ \t]*<?([^\s>]*)"
                    r"|\b(?:href|src|srcset|action|formaction|poster|background|cite|longdesc|data)\s*=\s*[\"']?([^\"'\s>]*)", re.I | re.M)
DOWNLOADS = (("releases", "download"), ("releases", "latest", "download"), ("raw",), ("archive",), ("zipball",),
             ("tarball",))  # a repository's own files, served from elsewhere; so is anything with ?raw=
# Unicode's default-ignorable code points (DerivedCoreProperties: shown as nothing), the Hangul fillers among them, and
# the blank braille pattern U+2800; most are format characters (Cf) already, these are the rest and the ranges whole.
IGNORABLE = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
             (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F),
             (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))


def hidden(c: str) -> bool:
    """An invisible or direction-changing character, what's read not being what's shown: format characters (zero-width
    ones, bidirectional controls, tags), controls but tab and line ends, private-use, unassigned and surrogate ones, and
    every default-ignorable one (IGNORABLE: variation selectors, the Hangul fillers, U+034F, U+17B4…) with the blank
    braille pattern. web/src/lib/gateway.svelte.ts mirrors it (`reveal`) for Approvals."""
    o = ord(c)
    return c not in "\t\n\r" and (unicodedata.category(c) in ("Cf", "Cc", "Co", "Cn", "Cs") or any(lo <= o <= hi for lo, hi in IGNORABLE))


def _shown(value: str, most: int = 80) -> str:
    return value if len(value) <= most else value[:most - 1] + "…"


def _place(link: str, repo: str) -> str | None:
    """Why a link or an image's address waits for you, or None when it's inside the repository on github.com. `\\` is a `/`
    to a browser, so it is here too; a userinfo, a port, a dot segment or an escape is never placed."""
    url = link.replace("\\", "/")
    url = "https:" + url if url.startswith("//") else "https://" + url if url[:4].lower() == "www." else url
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return f"a link loam can't place: {_shown(link)}"
    if parts.scheme.lower() not in ("http", "https"):  # javascript://github.com/… is no link to github.com
        return f"a link loam can't place: {_shown(link)}"
    if host != "github.com" or port is not None or parts.username is not None or parts.password is not None:
        return f"a link or an image to another host: {_shown(host or link)}"
    segments = parts.path.split("/")[1:]
    if "%" in parts.path or any(s in (".", "..") for s in segments):
        return f"a github.com link loam can't place: {_shown(link)}"
    owner, name = repo.casefold().split("/", 1)
    if [s.casefold() for s in segments[:2]] != [owner, name] or (len(segments) > 2 and segments[2] == ""):
        return f"a github.com link outside {repo}: {_shown(link)}"
    if any(tuple(s.casefold() for s in segments[2:2 + len(d)]) == d for d in DOWNLOADS) or "raw=" in parts.query.casefold():
        return f"a download from github.com: {_shown(link)}"
    return None


def holds(text: str, repo: str) -> list[str]:
    """Why a text waits for you whatever an allowance says (ADR 0063 step 5), each reason once, in its own words, or none.
    `repo` is the target's owner/name: references and links inside it are fine. Broad on purpose: an @ or a link in a
    code block, or a path after a space, holds it too."""
    out: list[str] = []

    def add(reason: str) -> None:
        if reason not in out:
            out.append(reason)

    forms = list(dict.fromkeys((text, html.unescape(text))))  # as written, and as GitHub renders its entities: &#64;alice
    for form in forms:
        if m := COMMAND.search(form):
            add(f"a command a bot may act on: {_shown(m[1])}")
        if SUGGESTION.search(form.replace("\r\n", "\n").replace("\r", "\n")):
            add("a suggestion block: one click on GitHub commits it")
        for m in REFERENCE.finditer(form):
            if m[1].casefold() != repo.casefold():
                add(f"a reference to another repository: {_shown(m[0])}")
        for m in FORK_COMMIT.finditer(form):
            add(f"a commit of another repository: {_shown(m[0])}")
        for m in URL.finditer(form):
            if why := _place(m[0], repo):
                add(why)
        for m in TARGET.finditer(form):
            target = next(g for g in m.groups() if g is not None)
            if target and not target.startswith("#") and not URL.match(target):
                add(f"a link loam can't place: {_shown(target)}")
        for m in EMAIL.finditer(form):
            add(f"an email address, which GitHub links: {_shown(m[0])}")
    if names := list(dict.fromkeys(n for form in forms for n in MENTION.findall(form))):
        add(f"an @mention: {', '.join(names[:3])}" + (f" and {len(names) - 3} more" if len(names) > 3 else ""))
    if codes := list(dict.fromkeys(f"U+{ord(c):04X}" for form in forms for c in form if hidden(c))):  # &#x202E; too
        add(f"an invisible or direction-changing character: {', '.join(codes[:5])}")
    if len(text) > MAX_SIZE:
        add(f"longer than {MAX_SIZE:,} characters")
    return out


def rendered(value) -> list[str]:
    """Every string of a general write's JSON body, its keys too, at any depth, but a file's `content` (base64, which
    hides nothing GitHub renders; a reaction's is one of GitHub's own words): GitHub renders text in your voice under
    many names (a milestone's `description`, a status's `target_url`, a release's `name`, a nested `comments[].body`),
    so loam doesn't guess which.
    staff-engineer: broad on purpose, as `holds` is: a commit's `message` with a link, or an author's email, holds it too."""
    out, todo = [], [value]
    while todo:  # a stack, not recursion: JSON nested as deep as the parser allows mustn't overflow this one
        x = todo.pop()
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, list):
            todo += reversed(x)
        elif isinstance(x, dict):
            todo += [y for k, v in reversed(x.items()) for y in ([] if k == "content" else [v]) + [k]]
    return out


def held_for(action: dict, body: str, repo: str) -> list[str]:
    """Why an action waits for you whatever an allowance says: what its texts hold for (`holds`), an issue's title and
    text together (so MAX_SIZE is theirs together), a review's text and every line comment's together, each from a line
    of its own, a label's names too (a hidden character in one, say, which Approvals shows as its code), and a general
    write's rendered texts (`rendered`)."""
    if action["kind"] in LABELS:
        return holds("\n".join(action["labels"]), repo)
    if action["kind"] == "issue":
        return holds(f"{action['title']}\n{body}", repo)
    if action["kind"] == "review":
        return holds("\n".join([body] + [c["body"] for c in action["comments"]]), repo)
    if action["kind"] == "api":
        return holds("\n".join(rendered(action["json"])), repo)
    return holds(body, repo)


# --- the policy: plain code, no model calls -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Facts:
    """Everything the policy looks at, gathered before it decides (`_facts`)."""

    agent: str
    stopped: bool
    paused: bool
    level: str | None  # the grant reaching the repository: read or act; None: none reaches it
    enabled: bool  # the account is switched on
    account: str
    repo: str  # owner/name
    repo_level: str  # the repository's (github.classify, ADR 0066): the last sync's, then on GitHub's answer now
    gone: bool = False  # GitHub's answer now: it doesn't show the repository to the token
    archived: bool = False
    acting: int = 0  # the agent's level acting, a rank (agents.level_of; for Post, at least the held row's)
    why: str = ""  # what put it there, in words
    duplicate: bool = False
    sent: int = 0  # the agent's GitHub actions sent or held in the last hour
    per_hour: int = agents.SENDS_PER_HOUR
    sent_frees: int = 0  # minutes until the oldest of those is an hour old
    account_sent: int = 0  # the account's, every agent's, and every one that asked GitHub and failed or was refused (`_count`)
    account_frees: int = 0
    allowed: bool = False  # you allowed this agent writes of this kind on this repository always (github_allowance)
    words: str = ""  # its kind, in words (`said`)
    holds: tuple[str, ...] = ()  # what the action holds for whatever an allowance says (`held_for`)
    fresh: bool = False  # `repo_level` is on GitHub's answer now, not the last sync's
    missing: tuple[str, ...] = ()  # labels to add GitHub hasn't got by that name now (`_missing`), each as said to the agent
    moved: str = ""  # a review's pull request has another head (or, on Post, base) than it was of: in words (`_moved`)
    off_diff: tuple[str, ...] = ()  # a review's line comments not on a line of the diff (`_off_diff`), each as `path:line`
    posting: bool = False  # it's your Post of a held action, not the agent asking


@dataclass(frozen=True)
class Decision:
    action: Literal["send", "hold", "refuse"]
    status: int = 200
    code: str | None = None  # a refusal's error code
    reason: str = ""


def _refuse(status: int, code: str, reason: str) -> Decision:
    return Decision("refuse", status, code, reason)


def decide(f: Facts) -> Decision:
    """ADR 0063's order: stopped, the grant, gone or archived, the level rule, a label GitHub hasn't got, a loop, then
    held with every reason that applies, or posted. A refusal is never held."""
    if f.stopped:
        return _refuse(403, "gateway_stopped", "All outgoing agent messages and GitHub actions are stopped (Settings → Approval rules)")
    if f.paused:
        return _refuse(403, "agent_paused", f"{f.agent} is paused")
    if f.level is None:
        return _refuse(404, "not_found", "No such repository: list_github_repos lists those you may read")
    if not f.enabled:
        return _refuse(403, "channel_disabled", f"{f.account} is switched off")
    if f.level != "act":
        return _refuse(403, "no_grant", f"{f.agent} may only read {f.repo}: acting there needs read and act (its owner's to give)")
    if f.gone:
        return _refuse(404, "gone", f"GitHub doesn't show {f.repo} to loam's token any more: it was deleted, or the token no longer has it")
    if f.archived:
        return _refuse(409, "archived", f"{f.repo} is archived on GitHub: nothing can be written there")
    if f.acting > levels.rank(f.repo_level):
        at, top = levels.LEVELS[f.acting], f.acting == len(levels.LEVELS) - 1
        said = "GitHub says it is now" if f.fresh else "as of loam's last sync"
        return _refuse(403, "level", f"{f.agent} read {f.why}, so it writes only to {at} repositories{'' if top else ' or above'},"
                                     f" and {f.repo} is {f.repo_level} ({said}). Nothing was written")
    if f.missing:  # GitHub would make it: a change to the repository, never loam's to make
        return _refuse(422, "no_such_label", f"{f.repo} has no label {', '.join(f.missing)} on GitHub, and loam never makes one: add only"
                                             " labels it has (its Labels page on GitHub lists them)")
    if f.moved:  # GitHub takes a review of a commit that isn't the head (the check by hand): this is what protects
        return (_refuse(409, "stale", f"{f.moved}: Refuse it and ask for a new review") if f.posting
                else _refuse(409, "changed", f"{f.moved}: read it again (get_github_pull_request) and review its head"))
    if f.off_diff:
        return _refuse(422, "not_in_diff", f"Not on a line of {f.repo}'s pull request diff: {_some(f.off_diff)}. Comment only on lines a"
                                           " patch of list_github_files shows: RIGHT by the new file's numbers (a line added or"
                                           " unchanged), LEFT by the old file's (removed or unchanged), a range on one side within"
                                           " one hunk, its start_line first")
    if f.duplicate:
        return _refuse(409, "duplicate", f"{f.agent} sent the same to {f.repo} in the last hour, or it waits in Approvals: don't repeat it")
    if f.sent >= f.per_hour:
        return _refuse(429, "rate_limited", f"{f.agent} acted on GitHub {f.sent} times in the last hour, its limit; the next one frees up in"
                                            f" {f.sent_frees} min")
    if f.account_sent >= ACCOUNT_PER_HOUR:
        return _refuse(429, "rate_limited", f"Agents' GitHub actions on {f.account} reached {f.account_sent} in the last hour (sent, held,"
                                            f" failed, or refused after loam asked GitHub), its limit; the next one frees up in"
                                            f" {f.account_frees} min")
    if f.allowed and f.holds:  # an allowance never lifts what a text holds for: said so, plainly
        return Decision("hold", 202, reason=f"{f.agent} is allowed always to {f.words} on {f.repo}, but this one is held because its text"
                                            f" holds {'; '.join(f.holds)}")
    held = ([] if f.allowed else [f"{f.agent} isn't allowed always to {f.words} on {f.repo}"]) + list(f.holds)
    if held:
        return Decision("hold", 202, reason="; ".join(held))
    return Decision("send")


def _some(items: tuple[str, ...], most: int = 5) -> str:
    return ", ".join(items[:most]) + (f" and {len(items) - most} more" if len(items) > most else "")


# --- facts, the audit and the outbox --------------------------------------------------------------------------------------


def content_hash(action: dict, body: str) -> str:
    """The sha256 of the canonical action, its text included (sorted keys, no spaces): the whole of what would be posted.
    A review's `base` is GitHub's answer, not the agent's, and isn't in it: the same review asked again is a duplicate
    before GitHub is asked anything."""
    asked = {k: v for k, v in action.items() if k != "base"}
    return hashlib.sha256(json.dumps(asked | {"body": body}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8", "surrogatepass")).hexdigest()


def _agent(conn: sqlite3.Connection, agent_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()


def _source(conn: sqlite3.Connection, source_id: int) -> sqlite3.Row | None:
    """A repository of a github account, with its account's name and whether it's switched on: what `_facts` reads."""
    return conn.execute("SELECT s.*, i.name AS account, i.enabled AS account_enabled FROM integration_source s"
                        " JOIN integration i ON i.id = s.integration_id WHERE s.id = ? AND i.kind = 'github'", (source_id,)).fetchone()


def _count(conn: sqlite3.Connection, column: str, value: int, now: datetime, asked: bool = False) -> tuple[int, int]:
    """GitHub actions sent or held in the last hour by an agent or on an account (`column`), with `asked` every other one
    that asked GitHub too, those that failed and those refused on its answer (`asked_github`: the account's, so a
    loop on a refusal mustn't hammer GitHub; a refusal decided before GitHub is asked stays free), and the minutes until
    the oldest of them is an hour old."""
    counted = "action IN ('sent', 'held', 'failed') OR (action = 'refused' AND asked_github = 1)" if asked else "action IN ('sent', 'held')"
    n, oldest = conn.execute(f"SELECT count(*), min(at) FROM gateway_log WHERE {column} = ? AND channel = 'github'"
                             f" AND ({counted}) AND at > ?", (value, gateway._iso(now - gateway.HOUR))).fetchone()
    frees = ceil((datetime.fromisoformat(oldest) + gateway.HOUR - now).total_seconds() / 60) if oldest else 0
    return n, max(frees, 1) if n else 0


def _facts(conn: sqlite3.Connection, agent: sqlite3.Row, source: sqlite3.Row, run_id: int | None, digest: str, action: dict, body: str, *,
           repo_level: str, repo: str, gone: bool = False, archived: bool = False, held: sqlite3.Row | None = None,
           fresh: bool = False, missing: tuple[str, ...] = (), moved: str = "", off_diff: tuple[str, ...] = ()) -> Facts:
    """What the policy looks at, as things are now. `held`: the outbox row Post decides on, whose `level` is the run's
    as it wrote it; approval lifts the loop's limits and every hold, so none is counted, but
    never a label GitHub hasn't got (`missing`)."""
    grant = next((g for g in agents.github_grants(agent) if g["account_id"] == source["integration_id"]), None)
    reached = any(s["id"] == source["id"] for s in agents.github_reach(conn, agent))
    acting, why = agents.level_of(conn, agent["id"], acting=held is None)
    if held is not None and held["level"] > acting:
        acting, why = held["level"], "data earlier in the run that wrote it"
    common = dict(agent=agent["name"], stopped=gateway.stopped(conn), paused=agent["state"] == "paused", level=grant["level"] if grant and reached else None,
                  enabled=bool(source["account_enabled"]), account=source["account"], repo=repo, repo_level=repo_level, gone=gone, archived=archived,
                  acting=acting, why=why, fresh=fresh, missing=missing, moved=moved, off_diff=off_diff, posting=held is not None)
    if held is not None:
        return Facts(**common)
    now = gateway._now()
    sent, sent_frees = _count(conn, "agent_id", agent["id"], now)
    account_sent, account_frees = _count(conn, "account_id", source["integration_id"], now, asked=True)
    # The same action sent or held in the last hour, or waiting in Approvals however long ago: one that may have posted
    # already (an unknown outcome) is never sent again by its retry.
    duplicate = conn.execute("SELECT 1 FROM gateway_log WHERE agent_id = ? AND channel = 'github' AND action IN ('sent', 'held')"
                             " AND content_hash = ? AND at > ? UNION ALL SELECT 1 FROM outbox WHERE agent_id = ? AND content_hash = ?"
                             " AND action_json IS NOT NULL AND status IN ('held', 'sending')",
                             (agent["id"], digest, gateway._iso(now - gateway.HOUR), agent["id"], digest)).fetchone()
    write = kind_of(action)
    allowed = conn.execute("SELECT 1 FROM github_allowance WHERE agent_id = ? AND source_id = ? AND kind = ?",
                           (agent["id"], source["id"], write)).fetchone()
    return Facts(**common, duplicate=duplicate is not None, sent=sent, per_hour=agent["max_sends_per_hour"], sent_frees=sent_frees,
                 account_sent=account_sent, account_frees=account_frees, allowed=allowed is not None, words=said(write),
                 holds=tuple(held_for(action, body, repo)))


def kind_of(action: dict) -> str:
    """An action's kind (`kind`), from the one request it makes: what an allowance is for, and what the audit calls it
    (gateway_log.kind). A convenience tool's is the general write's of the same request."""
    method, path, sent = request(action, "")
    return kind(method, path.removeprefix(f"/repositories/{action['remote_id']}"), sent)


def allow(conn: sqlite3.Connection, agent_id: int, source: sqlite3.Row, kind_: str, ip: str | None, session: str | None) -> None:
    """Allow always, in the caller's write, once its code's step is claimed: writes of `kind_` on this repository by this
    agent go through unheld from now on. It widens what runs may do without you, so it's audited as ADR 0061's changes
    are (destination_log), by the repository's and the agent's ids and the kind (`allowed_field`)."""
    conn.execute("INSERT OR IGNORE INTO github_allowance (agent_id, source_id, kind, created_at) VALUES (?, ?, ?, ?)",
                 (agent_id, source["id"], kind_, gateway._iso(gateway._now())))
    secrets.audit_destination(conn, source["integration_id"], source["account"], "changed", [allowed_field(source["id"], agent_id, kind_)],
                              ip, session)


def allowed_field(source_id: int, agent_id: int, kind_: str) -> str:
    """An allowance in destination_log, made or removed: which repository, which agent, which kind."""
    return f"sources.{source_id}.allowed_always.{agent_id}.{kind_}"


def log(conn: sqlite3.Connection, agent_id: int, source: sqlite3.Row | dict, action: str, target: str, digest: str, kind: str, *,
        reason: str | None = None, outbox_id: int | None = None, by: int | None = None, run_id: int | None = None, result: str | None = None,
        asked: bool = False) -> int:
    """A GitHub action's row in the gateway's audit (gateway_log, channel `github`): its repository by GitHub's id, its
    kind, its target as named then, its content hash, the URL GitHub gave it once posted (`result`), and for a refusal
    whether it was decided on GitHub's answer (`asked`, `asked_github`: it counts toward the account's hour, `_count`)."""
    return conn.execute(
        "INSERT INTO gateway_log (at, agent_id, account_id, channel, action, recipients_json, content_hash, reason, outbox_id, by_id, run_id,"
        " result, repo_id, kind, asked_github) VALUES (?, ?, ?, 'github', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (gateway._iso(gateway._now()), agent_id, source["integration_id"], action, json.dumps([target]), digest, reason, outbox_id,
         agent_id if by is None else by, run_id, result, source["remote_id"], kind, int(asked))).lastrowid


def log_held(conn: sqlite3.Connection, row: sqlite3.Row, action: str, *, reason: str | None = None, result: str | None = None) -> int:
    """A decision of yours on a held action (Allow once, Allow always, Refuse), in the audit as its hold was, with the run
    that asked for it."""
    act = json.loads(row["action_json"])
    run = conn.execute("SELECT run_id FROM gateway_log WHERE outbox_id = ? AND action = 'held' ORDER BY id LIMIT 1", (row["id"],)).fetchone()
    return log(conn, row["agent_id"], {"integration_id": row["account_id"], "remote_id": act["remote_id"]}, action,
               json.loads(row["recipients_json"])[0], row["content_hash"], kind_of(act), reason=reason, outbox_id=row["id"],
               by=agents.OWNER_ID, result=result, run_id=run and run[0])


def _content(body) -> str | None:
    """A general write's file content as text, for Approvals: `content` in base64 (a file committed, a blob with `encoding`
    base64) decoded, when it's UTF-8; else None (none, or not text)."""
    if not isinstance(body, dict) or not isinstance(body.get("content"), str) or body.get("encoding", "base64") != "base64":
        return None
    try:
        return base64.b64decode(body["content"], validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def draft_json(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """What Approvals shows of a held action besides a message's fields: its kind in words and as GitHub's path template
    (`words`, `template`, what Allow always is for), the repository and number as named when it was held, its address
    on github.com by that name, a review's event, commit, base and line comments (each raw, as it would be posted), a
    general write's method, path and JSON body (with a committed file's content as text, `content_text`), why allowing
    it once takes your code (`code`, its sentence, `code_needed`; null when your session suffices), what an Allow always
    lets through beyond its words (`covers`, or null), whether its kind is allowed always now for its agent and
    repository (`allowed_always`: then it waits only for what its text holds), and `may_have_posted`, which sticks once
    any try of it had an outcome loam couldn't know (its audit says so, kept a year), whatever a later Post's failure
    says. Asks GitHub nothing."""
    act = json.loads(row["action_json"])
    target = json.loads(row["recipients_json"])[0]
    repo = target.rsplit("#", 1)[0] if act["number"] is not None else target
    issues = f"https://github.com/{quote(repo, safe='/')}/issues"
    page = issues if act["number"] is None else f"{issues}/{int(act['number'])}"
    if act["kind"] == "review":
        page = f"https://github.com/{quote(repo, safe='/')}/pull/{int(act['number'])}"
    if act["kind"] == "api":
        page = f"https://github.com/{quote(repo, safe='/')}"
    write = kind_of(act)
    return {"kind": act["kind"], "template": write, "words": said(write), "repo": repo, "number": act["number"], "title": act.get("title"),
            "labels": act.get("labels"), "event": act.get("event"), "commit_id": act.get("commit_id"), "base": act.get("base"),
            "comments": act.get("comments"), "method": act.get("method"), "path": act.get("path"), "json": act.get("json"),
            "content_text": _content(act.get("json")) if act["kind"] == "api" else None, "url": page, "code": code_needed(write),
            "covers": covers(write),
            "allowed_always": conn.execute("SELECT 1 FROM github_allowance WHERE agent_id = ? AND source_id = ? AND kind = ?",
                                           (row["agent_id"], act["source_id"], write)).fetchone() is not None,
            "may_have_posted": conn.execute("SELECT 1 FROM gateway_log WHERE outbox_id = ? AND channel = 'github' AND instr(reason, ?) > 0",
                                            (row["id"], MAY_HAVE_POSTED)).fetchone() is not None}


# --- acting ---------------------------------------------------------------------------------------------------------------


def _fresh(env: engine.Env, conn: sqlite3.Connection, source: sqlite3.Row) -> tuple[github.Api, str, tuple[dict, str] | None]:
    """GitHub's answer for the repository now, outside any write: the token's login first (github.Api.login, as a sync:
    the login as GitHub spells it, for the words of a refusal), then the repository by id, conditional (github.fresh).
    Failures as answers (github_read.asking), never the token."""
    integration = store.get_integration(conn, source["integration_id"])
    with github_read.asking():
        api = github.Api(engine.make_ctx(env, integration, []))
        login = api.login()
        return api, login, github.fresh(api, source, login)


def _missing(api: github.Api, action: dict) -> tuple[str, ...]:
    """The first label to add that GitHub hasn't got by exactly that name now, or none, asked one by one (`GET
    R/labels/{name}`, its name percent-encoded as a removal's) and stopping there: a refusal costs GitHub no more.
    GitHub makes a label it hasn't got when it's added (checked by hand), so loam asks first and never sends one
    it doesn't find. A name GitHub knows another way (its case) is refused too, with GitHub's, so what's posted is what
    GitHub has; so is one GitHub answers elsewhere (a 3xx, never followed: a label renamed since). Removing asks
    nothing: GitHub makes nothing for a label an issue hasn't got, it answers 404. Outside any write; failures as
    answers (github_read.asking)."""
    if action["kind"] != "label_add":
        return ()
    with github_read.asking():
        for name in action["labels"]:
            try:
                res = api.get(f"/repositories/{action['remote_id']}/labels/{quote(name, safe='')}")
            except core.ConfigError:  # a 3xx, which loam never follows (its path was checked: nothing else raises it here)
                return (repr(name),)
            if res.status_code not in (200, 404):
                raise core.RetryableError(f"{github.HOST}: HTTP {res.status_code}")
            try:
                theirs = res.json().get("name") if res.status_code == 200 else None
            except (ValueError, AttributeError):
                theirs = None
            if theirs != name:
                return (f"{name!r} (GitHub's is {_shown(theirs, 60)!r})" if isinstance(theirs, str) else repr(name),)
    return ()


# A hunk's header in a file's patch: where it starts in the old file and in the new.
HUNK = re.compile(r"@@ -([0-9]+)(?:,[0-9]+)? \+([0-9]+)(?:,[0-9]+)? @@")


def _pull(api: github.Api, action: dict, repo: str) -> tuple[str, str, str]:
    """The pull request's head, base branch and state now (`open`, `closed` or `merged`; anything GitHub says but `open`
    counts as closed), from `GET R/pulls/{n}`, outside any write; failures as answers (github_read.asking), a pull
    request GitHub hasn't got `404 not_found`."""
    with github_read.asking("pull_requests"):
        res = api.get(f"/repositories/{action['remote_id']}/pulls/{int(action['number'])}")
        if res.status_code == 404:
            raise ApiError(404, "not_found", f"GitHub has no pull request #{action['number']} in {repo}")
        if res.status_code != 200:
            raise core.RetryableError(f"{github.HOST}: HTTP {res.status_code}")
    try:
        x = res.json()
        head, base = x["head"]["sha"], x["base"]["ref"]
        state = "merged" if x.get("merged") is True else "open" if x.get("state") == "open" else "closed"
    except (ValueError, TypeError, KeyError, AttributeError):
        head = base = None
    if not isinstance(head, str) or not isinstance(base, str):
        raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")
    return head, base, state


def _moved(api: github.Api, action: dict, repo: str, posting: bool = False) -> tuple[str, str]:
    """For a review: (why it's no longer of the pull request as it is, in words, or "" when it still is; its base branch
    now). The pull request must be open (a closed or merged one keeps its head, and a review held before would still
    post); when it's asked, its head must be the review's `commit_id`; on Post (`posting`), its base must be the `base`
    it had when held too, a held review without one refused: a pull request moved to another base moves every LEFT
    line. GitHub itself takes a review of a commit that isn't the head (checked by hand), so this is what keeps a
    review to the code it was of."""
    if action["kind"] != "review":
        return "", ""
    head, base, state = _pull(api, action, repo)
    short, at = action["commit_id"][:7], f"{repo}#{action['number']}"
    if state != "open":
        return f"{at} is {state}", base
    if head != action["commit_id"]:
        return f"{at} has new commits since the agent reviewed {short}", base
    if posting and base != action.get("base"):
        was = f"not {_shown(action['base'], 60)!r} as" if isinstance(action.get("base"), str) else "and loam kept no base from"
        return f"{at} is against {_shown(base, 60)!r} now, {was} when the agent reviewed {short}", base
    return "", base


def _where(c: dict) -> str:
    """A line comment as Approvals and a refusal say it: `path:line`, `path:start–line` for a range, (old) on the LEFT."""
    lines = f"{c['start_line']}–{c['line']}" if "start_line" in c else str(c["line"])
    return f"{_shown(c['path'])}:{lines}" + (" (old)" if c["side"] == "LEFT" else "")


def diff_lines(patch: str) -> dict[tuple[str, int], int]:
    """Which hunk each line a file's patch shows is in: (side, number) → the hunk's index. RIGHT by the new file's numbers
    (a line added or unchanged), LEFT by the old's (removed or unchanged); `\\ No newline at end of file` is no line.
    Split on \\n only: a line of the file may hold any other line separator."""
    out: dict[tuple[str, int], int] = {}
    rows = patch.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    hunk, old, new = -1, 0, 0
    for text in rows:
        if m := HUNK.match(text):
            hunk, old, new = hunk + 1, int(m[1]), int(m[2])
        elif hunk < 0 or text.startswith("\\"):
            continue
        elif text.startswith("+"):
            out[("RIGHT", new)], new = hunk, new + 1
        elif text.startswith("-"):
            out[("LEFT", old)], old = hunk, old + 1
        else:
            out[("LEFT", old)] = out[("RIGHT", new)] = hunk
            old, new = old + 1, new + 1
    return out


def _off_diff(api: github.Api, action: dict) -> tuple[str, ...]:
    """A review's line comments that aren't on a line of the pull request's diff now (`_where` each), read from its files'
    patches (`GET R/pulls/{n}/files`, 100 a page, until each file a comment names is found or the list ends). A file
    GitHub shows no patch of (binary, or too large) has no line loam can place. A range is on one side, within one hunk
    (its start before its end, as ReviewIn says: on one side, a hunk's numbers only go up). Asked after `_moved` found the head as reviewed; GitHub checks again as it posts."""
    if action["kind"] != "review" or not action["comments"]:
        return ()
    wanted, patches = {c["path"] for c in action["comments"]}, {}
    with github_read.asking("pull_requests"):
        for page in range(1, FILES_PAGES + 1):
            res = api.get(f"/repositories/{action['remote_id']}/pulls/{int(action['number'])}/files", {"per_page": 100, "page": page})
            if res.status_code != 200:
                raise core.RetryableError(f"{github.HOST}: HTTP {res.status_code}")
            try:
                files = res.json()
            except ValueError:
                files = None
            if not isinstance(files, list):
                raise ApiError(502, "github_unreadable", "api.github.com: an answer loam can't read")
            for f in files:
                if isinstance(f, dict) and f.get("filename") in wanted:
                    patches.setdefault(f["filename"], f.get("patch"))
            if len(files) < 100 or wanted <= patches.keys():
                break
    lines = {path: diff_lines(p) if isinstance(p, str) else {} for path, p in patches.items()}
    off = []
    for c in action["comments"]:
        at = lines.get(c["path"], {})
        end = at.get((c["side"], c["line"]))
        start = at.get((c["side"], c["start_line"])) if "start_line" in c else None
        if end is None or "start_line" in c and start != end:
            off.append(_where(c))
    return tuple(dict.fromkeys(off))


def _fresh_facts(conn: sqlite3.Connection, agent: sqlite3.Row, source: sqlite3.Row, run_id: int | None, digest: str, action: dict, body: str,
                 now: tuple[dict, str] | None, missing: tuple[str, ...], held: sqlite3.Row | None = None, moved: str = "",
                 off_diff: tuple[str, ...] = ()) -> Facts:
    status, repo = now if now is not None else ({}, source["name"])
    return _facts(conn, agent, source, run_id, digest, action, body, repo_level=github.classify(status, source["level"]), repo=repo,
                  gone=now is None, archived=status.get("archived") is True, held=held, fresh=True, missing=missing, moved=moved,
                  off_diff=off_diff)


@dataclass(frozen=True)
class Posted:
    """What became of one write: posted (`url`, None when GitHub's answer didn't point into the repository; a general
    write's `answer`, GitHub's JSON with no signed address, github_read.unsigned), failed for sure (with the answer's
    status, code and reason), or unknown (it may have posted)."""
    outcome: Literal["posted", "failed", "unknown"]
    url: str | None = None
    status: int = 200
    code: str | None = None
    reason: str = ""
    answer: object = None


def _said(res) -> str:
    try:
        said = res.json().get("message")
    except (ValueError, AttributeError):
        return ""
    return f". GitHub said: {clip(said[:301], 300)}" if isinstance(said, str) and said else ""


def request(action: dict, body: str) -> tuple[str, str, dict | None]:
    """The action's one request under /repositories/{id}: its method, path and JSON body. An issue opens with its title
    and text only (labels are their own action); a label's name is percent-encoded every byte but the unreserved ones, so
    `a/b` is one segment (`a%2Fb`) and `%2E%2E` stays a name (`%252E%252E`). A review sends its text only when it has
    one, and its line comments only when there are some, each as stored."""
    under, number = f"/repositories/{action['remote_id']}", action["number"]
    match action["kind"]:
        case "comment":
            return "POST", f"{under}/issues/{int(number)}/comments", {"body": body}
        case "issue":
            return "POST", f"{under}/issues", {"title": action["title"], "body": body}
        case "label_add":
            return "POST", f"{under}/issues/{int(number)}/labels", {"labels": action["labels"]}
        case "label_remove":
            return "DELETE", f"{under}/issues/{int(number)}/labels/{quote(action['labels'][0], safe='')}", None
        case "review":  # submitted with its event and line comments in one request: never a pending review
            sent = {"commit_id": action["commit_id"], "event": action["event"]}
            return "POST", f"{under}/pulls/{int(number)}/reviews", sent | ({"body": body} if body else {}) | (
                {"comments": action["comments"]} if action["comments"] else {})
        case "api":  # the general write: its path as github_read.relative encoded it, its JSON body as given
            return action["method"], f"{under}{action['path']}", action["json"]
    raise ValueError(f"no such GitHub action: {action['kind']}")


def _not_found(action: dict, repo: str) -> str:
    if action["kind"] == "api":
        return f"GitHub has nothing at {_shown(action['path'] or '/')} in {repo}, or the token may not write there: GitHub answers 404 for both"
    if action["kind"] == "issue":
        return f"GitHub doesn't show {repo} to loam's token"
    if action["kind"] == "review":
        return f"GitHub has no pull request #{action['number']} in {repo}"
    also = f", or no label {action['labels'][0]!r} on it" if action["kind"] == "label_remove" else ""
    return f"GitHub has no issue or pull request #{action['number']} in {repo}{also}"


def post(api: github.Api, repo: str, login: str, action: dict, body: str) -> Posted:
    """The action's one request (`request`), sent once, by repository id, and what became of it. Never raises: a failure
    is an outcome, named by the host only, never the token."""
    try:
        res = api.write(*request(action, body))
    except github.Unlisted:  # loam's bug, never sent: said loudly, and nothing is logged as sent
        log_.exception("GitHub write refused by the allowlist before it was sent")
        return Posted("failed", status=500, code="unlisted", reason="loam refused to send it: its request isn't one loam makes (a bug, logged)")
    except core.ConfigError as exc:  # it pointed elsewhere (a 3xx), which loam never follows: not posted
        return Posted("failed", status=502, code="github_refused", reason=scrub(str(exc)))
    except (core.IntegrationError, SecretError) as exc:  # no answer for sure: a timeout, a broken connection, a 5xx
        return Posted("unknown", reason=scrub(str(exc)))
    if 200 <= res.status_code < 300:  # 201 made, 200 changed, 204 deleted, 202 queued (a workflow run): each a write done
        try:
            found = res.json() if res.content else None
        except ValueError:
            found = None
        url = found.get("html_url") if isinstance(found, dict) else None
        kept = isinstance(url, str) and url.startswith("https://github.com/") and _place(url, repo) is None  # into the repository
        return Posted("posted", url=url if kept else None, answer=github_read.unsigned(found) if action["kind"] == "api" else None)
    if github.rate_limited(res):  # GitHub may have counted it: unknown, held
        return Posted("unknown", reason=f"{github.HOST}: GitHub's rate limit (HTTP {res.status_code})")
    if res.status_code == 401:
        return Posted("failed", status=502, code="github_refused", reason=f"{github.HOST}: GitHub refused the token (HTTP 401): it was revoked"
                                                                          " or has expired")
    if res.status_code == 403:
        return Posted("failed", status=403, code="github_permission",
                      reason=f"GitHub refused (HTTP 403): {login}'s token may not do this on {repo}. It needs {github.needs(res, NEEDS[action['kind']])}:"
                             " edit the token at github.com/settings/personal-access-tokens (an organization may have to approve it again)" + _said(res))
    if res.status_code == 404:
        return Posted("failed", status=404, code="not_found", reason=_not_found(action, repo) + _said(res))
    if 400 <= res.status_code < 500:
        return Posted("failed", status=422, code="github_refused_request", reason=f"GitHub refused it (HTTP {res.status_code})" + _said(res))
    return Posted("unknown", reason=f"{github.HOST}: HTTP {res.status_code}")


def act(env: engine.Env, conn: sqlite3.Connection, agent_id: int, source_id: int, action: dict, body: str,
        run_id: int | None = None) -> tuple[int, dict]:
    """An agent's GitHub action: decided on what loam knows, then on GitHub's answer now in the write that logs it, and
    refused, held or posted. Answered as /send is: (status, answer), a refusal or a failure raised with its code and
    reason. An outcome loam can't know is held for you (it may have posted), and the agent is told so."""
    agent = _agent(conn, agent_id)
    source = _source(conn, source_id)
    if agent is None or source is None:
        raise NotFound("No such repository: list_github_repos lists those you may read")
    action = {**action, "source_id": source["id"], "remote_id": source["remote_id"]}
    digest = content_hash(action, body)
    with db.write(conn):  # 1. what loam knows: a refusal costs GitHub nothing, and a run's words never reach a repository below its level
        first = decide(_facts(conn, agent, source, run_id, digest, action, body, repo_level=github.level(source), repo=source["name"]))
        if first.action == "refuse":
            log(conn, agent_id, source, "refused", _target(source["name"], action), digest, kind_of(action),
                reason=f"{first.code}: {first.reason}", run_id=run_id)
    if first.action == "refuse":
        raise ApiError(first.status, first.code or "refused", first.reason)
    try:  # 2. GitHub, outside the write: the login, the repository, each label to add, a review's pull request and lines
        api, login, now = _fresh(env, conn, source)
        if now is not None:  # what GitHub says from here (a label, a pull request's state, its error) may be in the answer: a read
            _read(conn, agent_id, run_id, github.classify(now[0], source["level"]), now[1])
        missing, moved, off_diff = (), "", ()
        if now is not None:
            missing = _missing(api, action)
            moved, base = _moved(api, action, now[1])
            off_diff = _off_diff(api, action) if not moved else ()
            if action["kind"] == "review":
                action = {**action, "base": base}  # kept with it: Post checks it's still the base (not in the hash)
    except _AboveClearance as exc:  # refused after GitHub was asked: it counts toward the account's hour
        with db.write(conn):
            log(conn, agent_id, source, "refused", _target(source["name"], action), digest, kind_of(action), reason=f"{exc.code}: {exc.message}",
                run_id=run_id, asked=True)
        raise
    except ApiError as exc:
        _read(conn, agent_id, run_id, github.level(source), source["name"])  # GitHub's error is in the answer: at the level loam last knew
        with db.write(conn):
            log(conn, agent_id, source, "failed", _target(source["name"], action), digest, kind_of(action), reason=exc.message, run_id=run_id)
        raise
    with db.write(conn):  # 3. the write that decides, on all of it, the agent and the repository as they are now
        agent, source = _agent(conn, agent_id), _source(conn, source_id)  # paused or narrowed during GitHub's answer: judged so
        if agent is None or source is None:
            raise NotFound("No such repository: list_github_repos lists those you may read")
        f = _fresh_facts(conn, agent, source, run_id, digest, action, body, now, missing, moved=moved, off_diff=off_diff)
        decision, target = decide(f), _target(f.repo, action)
        held = f.acting  # the run's level, as it writes it
        if decision.action == "refuse":  # GitHub was asked: it counts toward the account's hour
            log(conn, agent_id, source, "refused", target, digest, kind_of(action), reason=f"{decision.code}: {decision.reason}", run_id=run_id,
                asked=True)
        elif decision.action == "hold":
            draft = _hold(conn, agent_id, source, target, action, body, digest, decision.reason, held)
            log(conn, agent_id, source, "held", target, digest, kind_of(action), reason=decision.reason, outbox_id=draft, run_id=run_id)
        else:  # an allowance let it through: the audit says which
            entry = log(conn, agent_id, source, "sent", target, digest, kind_of(action), reason=f"allowed always: {f.words}", run_id=run_id)
    if decision.action == "refuse":
        raise ApiError(decision.status, decision.code or "refused", decision.reason)
    if decision.action == "hold":
        return 202, {"status": "held", "id": draft, "reason": decision.reason}
    done = post(api, f.repo, login, action, body)  # 4. after the write, as gateway.attempt sends after its
    with db.write(conn):
        if done.outcome == "posted":
            conn.execute("UPDATE gateway_log SET result = ? WHERE id = ?", (done.url, entry))
        elif done.outcome == "failed":
            conn.execute("UPDATE gateway_log SET action = 'failed', reason = ? WHERE id = ?", (f"{done.code}: {done.reason}", entry))
        else:  # it may have posted: held for you, never sent again by loam; its retry is a duplicate of this one
            draft = _hold(conn, agent_id, source, target, action, body, digest, UNKNOWN, held, error=done.reason)
            conn.execute("UPDATE gateway_log SET action = 'held', reason = ?, outbox_id = ? WHERE id = ?", (f"{UNKNOWN}: {done.reason}", draft, entry))
    if done.outcome == "failed":
        raise ApiError(done.status, done.code or "failed", done.reason)
    if done.outcome == "unknown":
        return 202, {"status": "held", "id": draft, "reason": UNKNOWN}
    return 200, {"status": "posted", "url": done.url} | ({"json": done.answer} if action["kind"] == "api" else {})


class _AboveClearance(ApiError):
    """`_read`'s refusal: GitHub says the repository is above what the agent is handed now."""


def _read(conn: sqlite3.Connection, agent_id: int, run_id: int | None, level: str, repo: str) -> None:
    """Once GitHub was asked, its words may reach the agent's answer (a label's name, a pull request's state, base and
    commit, GitHub's own error): a read of the repository, as github_read's, so on GitHub's answer of the moment. Above
    what the agent is handed (agents.handable: its clearance; outside a run, the level its grants keep it at) it's
    `403 clearance`, nothing done and the run not raised, so nothing reaches a run above its clearance; else a run is
    raised to its level (ADR 0066). Before its write rule is judged again: at the repository's level, it never refuses an
    act there itself."""
    if levels.rank(level) > (cap := agents.handable(conn, agent_id, run_id)):
        name, clearance = conn.execute("SELECT name, clearance FROM agent WHERE id = ?", (agent_id,)).fetchone()
        why = (f"{name}'s clearance is {clearance}" if levels.above(level, clearance) or run_id is not None
               else f"outside a run {name} acts only up to {levels.LEVELS[cap]}: act during a run")
        raise _AboveClearance(403, "clearance", f"GitHub says {repo} is {level} now, and {why}. Nothing was done")
    agents.taint(conn, run_id, levels.rank(level), f"{repo}, a {level} repository")


def _target(repo: str, action: dict) -> str:
    """Where an action goes, as named now: `octo-owner/site#12`, or the repository for a new issue."""
    return repo if action["number"] is None else f"{repo}#{action['number']}"


def _hold(conn: sqlite3.Connection, agent_id: int, source: sqlite3.Row, target: str, action: dict, body: str, digest: str, reason: str,
          level: int, error: str | None = None) -> int:
    """A held action's outbox row: its target as named now, its text, the action whole (its kind, the repository's ids,
    the number, an issue's title, the labels, a review's event, commit, line comments and base: what Post sends), and the
    run's level as it wrote it."""
    return conn.execute(
        "INSERT INTO outbox (agent_id, account_id, recipients_json, body, content_hash, reason, created_at, action_json, level,"
        " error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (agent_id, source["integration_id"], json.dumps([target]), body, digest, reason, gateway._iso(gateway._now()),
         json.dumps(action), level, error)).lastrowid


def approve(env: engine.Env, conn: sqlite3.Connection, row: sqlite3.Row, request: Request, code: str = "", always: bool = False,
            session: str | None = None) -> None:
    """Allow a held action (loam.gateway.approve hands it here) once, or `always`, and post it exactly as stored: the
    rules no approval lifts, as things are now, on GitHub's answer now, against the row's own `level`: stopped, paused,
    the grant still `act` and reaching the repository, switched off, gone, archived, the level rule (the row's level or
    the agent's now, whichever is higher, at or below the repository's; above the clearance on GitHub's answer, `403
    clearance`, as the agent's own try), each label to add still on GitHub by that name, and a review's pull request still
    at its `commit_id` and `base` (`409 stale`). A refusal is `409` with its code, and it stays held. Allow always, and
    Allow once of a kind `code_needed` names (an approval, a merge, a branch moved or deleted, a review dismissed, the
    repository's settings or the repository itself, a kind loam has no words for), need your fresh 6-digit code (`code`:
    `400 code_required` without one, in ALWAYS_CODE's or the kind's words, before GitHub is asked anything), its step claimed and the allowance recorded (`allow`) in the write that claims the row; `session`, for its
    audit. Then claimed `sending` in that write (a second click can't post it twice), posted, and `sent` with its URL in
    the `approved` row; or back to held with the error, which an unknown outcome words as "look on GitHub first". loam
    never posts it again by itself. Refused while it was being posted, it stays refused, its log saying it went."""
    agent = _agent(conn, row["agent_id"])
    if agent is None:
        raise ApiError(409, "agent_deleted", "Its agent was deleted: refuse it")
    act_ = json.loads(row["action_json"])
    source = _source(conn, act_["source_id"])
    if source is None:
        raise ApiError(409, "not_found", "Its repository is no longer in loam: refuse it")
    first = decide(_facts(conn, agent, source, None, row["content_hash"], act_, row["body"], repo_level=github.level(source),
                          repo=source["name"], held=row))
    if first.action == "refuse":
        raise ApiError(409, first.code or "refused", first.reason)
    write = kind_of(act_)
    once = code_needed(write)
    coded, words = always or once is not None, ALWAYS_CODE if always else once or ""
    step = auth.code_if_needed(conn, request, code, coded, f"Allowing {agent['name']}{' always' if always else ''} to {said(write)} on"
                                                            f" {source['name']}", words)
    api, login, now = _fresh(env, conn, source)
    if now is not None and levels.above(level := github.classify(now[0], source["level"]), agent["clearance"]):  # GitHub's answer now
        raise ApiError(403, "clearance", f"GitHub says {now[1]} is {level} now, above {agent['name']}'s clearance ({agent['clearance']})."
                                         " Nothing was posted")
    missing, moved = (), ""
    if now is not None:
        missing = _missing(api, act_)  # a label deleted since it was held: Post would make it again
        moved = _moved(api, act_, now[1], posting=True)[0]  # closed, pushed to or moved to another base since: never re-anchored, never posted
    with db.write(conn):  # the agent, the row and the repository as they are now, not as before GitHub answered
        row, agent = gateway._draft(conn, row["id"]), _agent(conn, row["agent_id"])
        if agent is None:
            raise ApiError(409, "agent_deleted", "Its agent was deleted: refuse it")
        source = _source(conn, act_["source_id"])
        if source is None:
            raise ApiError(409, "not_found", "Its repository is no longer in loam: refuse it")
        f = _fresh_facts(conn, agent, source, None, row["content_hash"], act_, row["body"], now, missing, held=row, moved=moved)
        decision = decide(f)
        if decision.action != "refuse":
            auth.claim_if_needed(conn, step, coded, words)
            if always:
                allow(conn, row["agent_id"], source, write, auth.client_ip(request), session)
            conn.execute("UPDATE outbox SET status = 'sending' WHERE id = ?", (row["id"],))
    if decision.action == "refuse":
        raise ApiError(409, decision.code or "refused", decision.reason)
    done = post(api, f.repo, login, act_, row["body"])
    with db.write(conn):
        if done.outcome == "posted":
            conn.execute("UPDATE outbox SET status = 'sent', error = NULL, decided_at = ? WHERE id = ? AND status = 'sending'",
                         (gateway._iso(gateway._now()), row["id"]))
            log_held(conn, row, "approved", result=done.url, reason=f"allowed always from now on: {said(write)}" if always else "allowed once")
        else:
            error = done.reason if done.outcome == "failed" else f"{done.reason}: {MAY_HAVE_POSTED}, look on GitHub before you allow it again"
            conn.execute("UPDATE outbox SET status = 'held', error = ? WHERE id = ? AND status = 'sending'", (error, row["id"]))
            log_held(conn, row, "failed", reason=error)
    if done.outcome == "failed":
        raise ApiError(done.status, done.code or "failed", done.reason)
    if done.outcome == "unknown":
        raise ApiError(503, "github_unavailable", error)


# --- HTTP: the agents' routes (/api/v1) --------------------------------------------------------------------------------

Conn = Annotated[sqlite3.Connection, Depends(get_db)]
RepoId = Annotated[int, RoutePath(ge=1)]


def _label(name: str) -> str:
    """A label's name, or a ValueError (422) before anything else when a part of it between `/` is empty or only dots,
    as MCP refuses it (loam.mcp._segment): a URL library, or a server that decodes before it normalizes, makes those
    into another address (`…/labels/.` and `…/labels/..%2Flabels` are every label, `…/labels/..` the issue). A lone
    surrogate, which no percent-encoding has, pydantic refuses already (as any string's)."""
    if any(p.strip(".") == "" for p in name.split("/")):
        raise ValueError("a label's name can't have a part between / that's empty or only dots")
    return name


Text = Annotated[str, StringConstraints(min_length=1, max_length=TEXT_MAX)]
Label = Annotated[str, StringConstraints(min_length=1, max_length=LABEL_MAX), AfterValidator(_label)]


class CommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Text


class IssueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(min_length=1, max_length=TITLE_MAX)]
    body: Text


class LabelsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: Annotated[list[Label], Field(min_length=1, max_length=LABELS_MAX)]


Side = Literal["LEFT", "RIGHT"]
Line = Annotated[int, Field(ge=1, le=9_999_999_999)]


class LineIn(BaseModel):
    """A line comment, by the file's line and its side (RIGHT the new file, LEFT the old), not the diff's position; a range
    with `start_line` before `line`, on the same side (`start_side`, when given, must be `side`)."""
    model_config = ConfigDict(extra="forbid")
    path: Annotated[str, StringConstraints(min_length=1, max_length=github_read.PATH_MAX)]
    line: Line
    side: Side
    start_line: Line | None = None
    start_side: Side | None = None
    body: Text

    @model_validator(mode="after")
    def _range(self):
        if self.start_side is not None and (self.start_line is None or self.start_side != self.side):
            raise ValueError("start_side goes with start_line, and is side's: a range is on one side")
        if self.start_line is not None and self.start_line >= self.line:
            raise ValueError("start_line comes before line")
        return self

    def sent(self) -> dict:
        """As GitHub takes it, and as Approvals shows it: a range with its start_side said."""
        rng = {} if self.start_line is None else {"start_line": self.start_line, "start_side": self.side}
        return {"path": self.path, "line": self.line, "side": self.side} | rng | {"body": self.body}


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commit_id: Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]  # the head read, as GitHub spells it
    event: Literal["COMMENT", "APPROVE", "REQUEST_CHANGES"]
    body: Annotated[str, StringConstraints(max_length=TEXT_MAX)] = ""
    comments: Annotated[list[LineIn], Field(max_length=COMMENTS_MAX)] = []

    @model_validator(mode="after")
    def _texts(self):
        if not self.body and self.event != "APPROVE":
            raise ValueError("a Comment or a Request changes needs its text (body), as GitHub does")
        if len(self.body) + sum(len(c.body) for c in self.comments) > TEXT_MAX:
            raise ValueError(f"a review's text and its line comments' are at most {TEXT_MAX:,} characters together")
        return self


@api_router.post("/github/repos/{repo_id}/issues/{number}/comments")
def post_comment(request: Request, conn: Conn, repo_id: RepoId, number: github_read.Number, body: CommentIn) -> JSONResponse:
    """Comment on an issue or a pull request of a repository the agent's `act` grant reaches, as its owner: 202 held for
    the owner's approval with the reason, or the refusal with its code (loam.github_act's policy)."""
    return _acted(request, conn, repo_id, {"kind": "comment", "number": number}, body.body)


@api_router.post("/github/repos/{repo_id}/issues")
def open_issue(request: Request, conn: Conn, repo_id: RepoId, body: IssueIn) -> JSONResponse:
    """Open an issue with a title and a text only, as the owner: held for their approval unless they allowed it always (loam.github_act's
    policy), or refused with its code."""
    return _acted(request, conn, repo_id, {"kind": "issue", "number": None, "title": body.title}, body.body)


@api_router.post("/github/repos/{repo_id}/issues/{number}/labels")
def add_labels(request: Request, conn: Conn, repo_id: RepoId, number: github_read.Number, body: LabelsIn) -> JSONResponse:
    """Add labels the repository has already to an issue or a pull request, as the owner: held for their approval unless allowed always,
    each asked of GitHub first, so none is made (`422 no_such_label`). Each name once, in the order given."""
    return _acted(request, conn, repo_id, {"kind": "label_add", "number": number, "labels": list(dict.fromkeys(body.labels))}, "")


@api_router.delete("/github/repos/{repo_id}/issues/{number}/labels/{name:path}")
def remove_label(request: Request, conn: Conn, repo_id: RepoId, number: github_read.Number,
                 name: Annotated[str, RoutePath(min_length=1, max_length=LABEL_MAX), AfterValidator(_label)]) -> JSONResponse:
    """Remove a label from an issue or a pull request, as the owner: held for their approval unless allowed always. `name` is the
    label's, percent-encoded (`a%2Fb` for `a/b`); loam encodes it again for GitHub."""
    return _acted(request, conn, repo_id, {"kind": "label_remove", "number": number, "labels": [name]}, "")


@api_router.post("/github/repos/{repo_id}/pulls/{number}/reviews")
def review(request: Request, conn: Conn, repo_id: RepoId, number: github_read.Number, body: ReviewIn) -> JSONResponse:
    """Review a pull request at the head the agent read (`commit_id`), as the owner, submitted with its event and line
    comments in one request: held for their approval unless they allowed reviews always, or refused with its
    code: `409 changed` when the head moved, `422 not_in_diff` for a line comment on no line of the diff."""
    action = {"kind": "review", "number": number, "event": body.event, "commit_id": body.commit_id, "comments": [c.sent() for c in body.comments]}
    return _acted(request, conn, repo_id, action, body.body)


class WriteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal[METHODS]
    path: Annotated[str, StringConstraints(max_length=2_000)] = ""
    body: dict | None = None


@api_router.post("/github/repos/{repo_id}/api")
def api_write(request: Request, conn: Conn, repo_id: RepoId, body: WriteIn) -> JSONResponse:
    """Any write the token may make under the repository: `method`, `path` relative to the repository as GitHub's
    documentation writes it after /repos/{owner}/{repo}/ (`contents/docs/a.md`, `pulls/7/merge`, `git/refs`), checked as
    a read's (github_read.relative: never `..`, an address or another repository), no query (its parameters go in
    `body`, GitHub's JSON). Held for the owner (202) unless they allowed this agent writes of its kind on this repository
    always, then posted (200, GitHub's `json`); refused with its code as every action is (loam.github_act's policy). The
    five kinds a convenience tool makes are `422 use_tool`, naming it: its checks come first.
    staff-engineer: `use_tool` is a convenience, not a control: a sibling kind (`PUT /issues/{n}/labels`, which can make
    a label; `POST /pulls/{n}/comments`) skips the tools' checks, and is still held as every write is."""
    if "?" in body.path:
        raise Invalid("path: a write takes no ?query: put its parameters in body")
    rest, _ = github_read.relative(body.path)
    if tool := TOOLS.get(kind(body.method, rest, body.body)):
        raise ApiError(422, "use_tool", f"Use {tool} for this: loam checks what it can first (a label exists, a review is of the head)")
    if body.body is not None and len(json.dumps(body.body, ensure_ascii=False).encode("utf-8", "surrogatepass")) > JSON_MAX:
        raise Invalid(f"body: at most {JSON_MAX:,} bytes of JSON")
    status, answer = act(request.app.state.integrations, conn, get_principal(request), repo_id,
                         {"kind": "api", "number": None, "method": body.method, "path": rest, "json": body.body}, "",
                         getattr(request.state, "in_run", None))
    if "json" in answer and (limit := budget(request)) is not None and answer_size(answer) > limit:  # posted: GitHub's answer is yours to read
        answer = answer | {"json": None, "note": "GitHub's answer was over what an answer may hold: read what you need with github_api_get"}
    return JSONResponse(answer, status_code=status)


def _acted(request: Request, conn: sqlite3.Connection, repo_id: int, action: dict, body: str) -> JSONResponse:
    status, answer = act(request.app.state.integrations, conn, get_principal(request), repo_id, action, body,
                         getattr(request.state, "in_run", None))
    return JSONResponse(answer, status_code=status)


# --- HTTP: your allowances (/ui/api) -----------------------------------------------------------------------------------


@owner_router.get("/github/allowances")
def get_allowances(conn: Conn) -> dict:
    """Every Allow always, by repository: the agent, the kind in words and as GitHub's path template, and since when. A
    deleted agent's are left out (they let nothing through: its token is gone)."""
    rows = conn.execute("SELECT g.*, a.name AS agent, s.name AS repo, s.integration_id FROM github_allowance g"
                        " JOIN agent a ON a.id = g.agent_id AND a.deleted_at IS NULL JOIN integration_source s ON s.id = g.source_id"
                        " ORDER BY s.name, a.name, g.id").fetchall()
    return {"allowances": [{"id": r["id"], "agent_id": r["agent_id"], "agent": r["agent"], "source_id": r["source_id"], "repo": r["repo"],
                            "account_id": r["integration_id"], "kind": r["kind"], "words": said(r["kind"]), "created_at": r["created_at"]}
                           for r in rows]}


@owner_router.delete("/github/allowances/{allowance_id}")
def delete_allowance(conn: Conn, request: Request, session: auth.Session, allowance_id: int) -> Response:
    """Remove an Allow always: no code, since it narrows what runs may do. Its next write of that kind waits for you again."""
    with db.write(conn):
        row = conn.execute("SELECT g.source_id, g.agent_id, g.kind, s.integration_id, i.name AS account FROM github_allowance g JOIN"
                           " integration_source s ON s.id = g.source_id JOIN integration i ON i.id = s.integration_id WHERE g.id = ?",
                           (allowance_id,)).fetchone()
        if row is None:
            raise NotFound("No such allowance")
        conn.execute("DELETE FROM github_allowance WHERE id = ?", (allowance_id,))
        secrets.audit_destination(conn, row["integration_id"], row["account"], "changed",
                                  [allowed_field(row["source_id"], row["agent_id"], row["kind"])], auth.client_ip(request), session["id_hash"][:16])
    return Response(status_code=204)
