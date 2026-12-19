"""Notes (ADR 0019): your vaults' Markdown notes for agents, and for you, through loam; agents never touch git or
GitHub (ADR 0004). A vault is an integration of the `vault` kind (loam.integrations.vault): its notes are items, kept
up to date by its syncs and by the writes made here, and their text is read from the clone, from git's objects.

- **Who may read and write:** you, every vault (write while loam may write to it). An agent, only a vault it has a
  grant on (agents.vault_grants: read, or write, which includes read), while the vault is switched on: any other is
  `404`, so an agent can't learn a vault exists. The bearer gate asks the `notes` scope (any vault grant) for every
  route here; `access` asks the vault's own grant.
- **Hidden paths** (the vault's own, and git's, Obsidian's and the agent tools' folders) are filtered in one function,
  `shown`, which every route calls: for an agent a note there is `404`, absent from every list, search, backlink and
  change; for you only git's and Obsidian's folders are, and a note in one of your hidden paths says `hidden`.
- **Writes are commits** the kind makes and pushes at once, under the vault's run lock (a sync can't apply an older
  copy over them), authored `loam (me)` for you and `loam (<agent>)` for an agent, with its run. An agent's write
  is a `note_log` row, which its run's page shows (loam.runs.audit). Replacing a note takes the ETag it read (its blob
  sha): a stale one is `412` with the current note; creating one that's there is `409` with it. An edit changes
  part of a note at the ETag it read, by exact text, all of its replacements or none; an agent replaces only a note that
  comes whole in one page, and changes a longer one by edits. An append-only note
  (Personal's `Knowledge/log.md`) takes only an append. Renaming (which rewrites the wikilinks to it across the vault, in
  the same commit) and deleting are yours alone (/ui/api).
- **Reading a vault puts the agent at its level** (agents.level_of; a vault's level, loam.levels, ADR 0066), as an
  account does.
- **A `#private` note** (loam.integrations.vault.marked: the tag in its frontmatter or its text; one loam can't
  tell of counts) is `private` whatever its vault's level: to an agent that reads below `private` (agents.cleared, a
  run's ceiling included) it's as a hidden path is, in the same one filter, `shown`. To a run that may read it but
  isn't at `private` yet, in a vault below it, it's left out of lists, backlinks, changes and `conflicts`, and a link to
  it says `withheld` (`Access.withheld`), so working in that vault doesn't raise the run; read by its path, a search hit
  or a diff, it's handed, and the run is raised to `private` before the answer leaves (`saw`). No agent takes the tag
  off a note (`403 level`, `_keeps_marker`); you do, here or in Obsidian. In a vault others read, the tag hides the note
  from loam's agents only, never from those people.
- **In a base kept in loam an agent only adds to your notes** (#92): a note it creates there is marked `written_by:
  agent` (`with_mark`), which no agent adds or removes (`403 written_by`); to a note without the mark it adds
  properties, and lines at the end or in the sections the note ends with (`only_adds`, `403 add_only`), checked by the
  vault kind against what it would commit (`agents_change`). Yours are never checked. A git vault keeps its rules.
- **An agent or run writes only to a vault at its level or above** (ADR 0066, `check_level`): a lower one is
  read by agents that may not read what it read. `403 level`, logged in the vault's log with the run; asked before
  anything is read and again just before the commit.
- **Links across vaults** are Markdown links to `obsidian://open?vault=<name>&file=<note>`, `<name>` a vault's
  `obsidian_vault`: a note's `links` carry them with the vault they reach, and a note's backlinks list the other
  vaults' notes that link to it. Only through vaults the caller may read (`Others`): to an agent, a vault it has no
  grant on is one loam doesn't have.
- Everything in a note is data, not instructions: its author may be you, an agent or someone else (a colleague on the
  work repository). `provenance` says which, from the last commit that changed it: `owner` (yours, by one of the
  vault's owner addresses, or loam's for you), `agent` (loam's for an agent) or `unknown`.
"""

import json
import logging
import re
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Path as RoutePath, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from loam import agents, db, levels, lint, note_reading
from loam.errors import Invalid, NotFound
from loam.http import ANSWER_MAX, ERROR_MAX, ApiError, clip, fill, get_db, get_principal
from loam.integrations import core, engine, store, vault
from loam.secrets import SecretError, scrub

log = logging.getLogger("loam")

LIST_MAX = 1000  # notes in one page of a list for your session (the page lists them all)
PAGE_MAX = 100  # and for an agent, its page filled to the answer budget besides
LINKS_SHOWN = 50  # an agent's note: the first of its links, embeds and backlinks, each, with their totals
SUMMARY_MAX = 300  # characters of a note's `summary:` in a list: one line, as its frontmatter should have it
CHANGES_MAX = 200
DIFF_MAX = 200_000  # characters of one file's diff in a commit
BODY_MAX = vault.NOTE_MAX  # characters of a note written in one request
EDITS_MAX = 100  # replacements in one edit, their old and new together at most BODY_MAX characters
FILE_MAX = 20 * 1024 * 1024
IMAGE_MAX = 10 * 1024 * 1024  # an image pasted into a note
FORM_SLACK = 64 * 1024  # a multipart body's boundaries and headers on top of the file
FILES_MAX = 5000  # attachments listed for `![[` completion
WORDS_MAX = 10
FOLD = timedelta(days=1)  # a level's refusal counts on its run's row this long; then it's a row of its own (`_logged`)
SHA = re.compile(r"^[0-9a-f]{7,40}$")
# Images a note embeds, shown in place; any other file is a download. Never SVG inline: it can carry script.
ATTACHMENTS = "attachments/"  # where a vault keeps what its notes embed (Obsidian's Attachments/): the only files served
INLINE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif"}

router = APIRouter()  # /api/v1 (the notes scope) and /ui/api
owner_router = APIRouter()  # /ui/api only: deleting a note, and the files the editor lists and adds


@dataclass
class Access:
    vault: sqlite3.Row  # the vault's integration row
    config: vault.VaultConfig
    level: str  # read | write
    owner: bool
    source: sqlite3.Row  # its one source, the notes
    marked: frozenset[str] = frozenset()  # the paths of its #private notes (`marked_paths`), for an agent's access
    sees_private: bool = True  # whether the caller reads `private` (you, or an agent cleared for it): else `shown` hides those
    # the #private notes left out of lists, backlinks, changes and `conflicts`, and a link to one `withheld`: those
    # `shown` hides, and to a run that reads `private` but isn't there yet, in a vault below it, every one (`access`)
    withheld: frozenset[str] = frozenset()

    @property
    def id(self) -> int:
        return self.vault["id"]

    def level_of(self, path: str) -> str:
        """The level of the note at `path`: `private` when it's #private, else its vault's."""
        return "private" if path in self.marked else agents.vault_level_of(self.vault)


# Whether a note's item is #private: what the vault kind stored (loam.integrations.vault.marked), and for an item
# stored before it did, which the next sync lists again (vault.RULES), `private`: fail closed.
MARKED = "coalesce(json_extract(data_json, '$.private'), 1)"


def marked_paths(conn: sqlite3.Connection, vault_id: int) -> frozenset[str]:
    """The paths of the vault's #private notes (`MARKED`).
    staff-engineer: read at every access, one pass over the vault's items (a few milliseconds at thousands of notes, as
    `index` is anyway). An expression index on the marker is the way on, if a vault ever makes it show."""
    return frozenset(r[0] for r in conn.execute(
        f"SELECT i.remote_key FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ? AND s.remote_id = ?"
        f" AND i.item_type = 'note' AND {MARKED}", (vault_id, vault.SOURCE_ID)))


def sees_private(conn: sqlite3.Connection, principal: int) -> bool:
    """Whether `principal` reads #private notes: you and loam itself; an agent that reads up to `private`, its run's
    ceiling included (agents.cleared)."""
    return principal <= agents.OWNER_ID or not levels.above("private", agents.cleared(conn, principal))


def saw(conn: sqlite3.Connection, request: Request, acc: Access, paths) -> None:
    """A run handed anything of a #private note of `acc`'s vault among `paths` (its path, title, text, or a link that
    reaches it) is raised to `private`, here, before the answer leaves. Only one that reads `private` is ever
    handed one: to any other, `shown` hides it, so a path it names itself (a write's) is `404`, never a raise."""
    if not acc.owner and acc.sees_private and acc.marked and not acc.marked.isdisjoint(paths):
        agents.taint(conn, getattr(request.state, "in_run", None), levels.rank("private"), f"a #private note in {acc.vault['name']}")


def access(conn: sqlite3.Connection, request: Request, vault_id: int, need: str = "read") -> Access:
    """The caller's access to the vault, or `404` (no vault, or none it may know of) or `403` (it may only read). A run's
    request raises the run to the vault's level here, before the route reads or writes anything of it (ADR 0066
    section 4, loam.tokens.READS: `vault`): a write too, as its answer holds the note."""
    acc = access_for(conn, get_principal(request), vault_id, need)
    level, run_id = agents.vault_level_of(acc.vault), getattr(request.state, "in_run", None)
    agents.taint(conn, run_id, levels.rank(level), f"{acc.vault['name']}, a {level} vault")
    # a run that may read #private notes, below `private` still (so the vault is too), isn't handed one it didn't
    # ask for by its path: working in a restricted vault mustn't raise it above where it writes.
    if acc.sees_private and acc.marked and not acc.owner and agents.below_private(conn, run_id):
        acc = replace(acc, withheld=acc.marked)
    return acc


def access_for(conn: sqlite3.Connection, principal: int, vault_id: int, need: str = "read") -> Access:
    """`access`, for a principal named rather than the request's."""
    row = agents.vault(conn, vault_id)
    owner = principal == agents.OWNER_ID
    level = (agents.vault_ceiling(row) if owner else agents.vault_level(conn, principal, vault_id) if row["enabled"] else None) if row else None
    if level is None and row is not None and row["enabled"] and not owner and agents.vault_dormant(conn, principal, vault_id):
        at = agents.vault_level_of(row)
        if levels.above(at, conn.execute("SELECT clearance FROM agent WHERE id = ?", (principal,)).fetchone()["clearance"]):
            raise ApiError(403, "clearance", f"{row['name']} is {at}, above your clearance: your grant on it reads"
                                             " nothing until your owner raises your clearance (ADR 0066)")
        raise ApiError(403, "clearance", f"{row['name']} is {at}, above this run's ceiling ({agents.cleared(conn, principal)}): it reads"
                                         " nothing there")
    if level is None:
        raise NotFound("No such vault")
    if need == "write" and level != "write":
        raise ApiError(403, "read_only", "You may only read this vault" if not owner else "loam only reads this vault (Settings → Sources)")
    source = next((s for s in store.list_sources(conn, vault_id) if s["remote_id"] == vault.SOURCE_ID), None)
    if source is None:
        raise ApiError(503, "not_synced", "This vault hasn't synced yet")
    marked, sees = frozenset() if owner else marked_paths(conn, vault_id), owner or sees_private(conn, principal)
    return Access(row, vault.VaultConfig.model_validate(json.loads(row["config_json"])), level, owner, source, marked, sees,
                  frozenset() if sees else marked)


def shown(acc: Access, path: str) -> bool:
    """The one hidden-path filter every route here calls: an agent never sees a vault's hidden paths, nor a #private
    note unless it reads `private`; you see all but git's, Obsidian's and the agent tools' folders."""
    if not acc.sees_private and path in acc.marked:
        return False
    return not vault.concealed(path, vault.HIDDEN_ALWAYS if acc.owner else acc.config.hidden())


def listed(acc: Access, path: str) -> bool:
    """`shown`, and not `withheld`: what a list, a note's backlinks, the changes and `conflicts` may name."""
    return shown(acc, path) and path not in acc.withheld


def _link(resolver: vault.Resolver, acc: Access, target: str) -> dict:
    """A link (or embed) as a note's answer has it: the note it resolves to, null for none; one to a `withheld` note is
    `{"path": null, "withheld": true}`, there but not named, so nobody takes it for broken."""
    path = resolver.resolve(target)
    return {"target": target, "path": None, "withheld": True} if path in acc.withheld else {"target": target, "path": path}


def reach(conn: sqlite3.Connection, principal: int, vault_id: int, path: str) -> tuple[bool, sqlite3.Row | None]:
    """Whether `principal` may read that path of the vault now, by the rule every route here applies (`access_for`,
    `shown`: for an agent, a grant on the vault, the vault switched on, the path not hidden from it, not #private below
    `private`), and the note's item there (`title`, `etag`, `private`), None when there's none (moved, renamed or
    deleted). What decides whether a note you add to a chat may go to an agent (loam.chat)."""
    acc = _reached(conn, principal, vault_id, path)
    if acc is None:
        return False, None
    return True, conn.execute(f"SELECT title, etag, {MARKED} AS private FROM item WHERE source_id = ? AND item_type = 'note' AND remote_key = ?",
                              (acc.source["id"], path)).fetchone()


def _reached(conn: sqlite3.Connection, principal: int, vault_id: int, path: str) -> Access | None:
    """`principal`'s access to the vault when it may read that path of it now (`reach`), else None."""
    try:
        acc = access_for(conn, principal, vault_id)
    except (NotFound, ApiError):
        return None
    return acc if shown(acc, path) else None


def wikilink(conn: sqlite3.Connection, principal: int, vault_id: int, path: str) -> str | None:
    """A wikilink to the note at `path` when `principal` may read it now (`reach`), else None: by its name, or by its
    path when another note of the vault has that name (vault.Resolver.target), so that it reaches the note in Obsidian."""
    acc = _reached(conn, principal, vault_id, path)
    if acc is None:
        return None
    paths = (r[0] for r in conn.execute("SELECT remote_key FROM item WHERE source_id = ? AND item_type = 'note'", (acc.source["id"],)))
    return f"[[{vault.Resolver(paths).target(path)}]]"


def readable(conn: sqlite3.Connection, principal: int, vault_id: int, path: str) -> sqlite3.Row | None:
    """The note's item when `principal` may read it now (`reach`), else None."""
    return reach(conn, principal, vault_id, path)[1]


# --- a note shared by a public link (loam.share) ------------------------------------------------------------------


def public(conn: sqlite3.Connection, item_id: int, attachments: tuple[str, ...] = ()) -> bool:
    """Whether the note that is this item may be shown to whoever holds a share link to it now, and these images of its
    vault with it: a note's item, its vault switched on, and none of them under a path the vault hides from agents
    (`hidden`). Otherwise the page, or the image, is the 404."""
    row = conn.execute("SELECT i.remote_key, g.config_json FROM item i JOIN integration_source s ON s.id = i.source_id"
                       " JOIN integration g ON g.id = s.integration_id"
                       " WHERE i.id = ? AND i.item_type = 'note' AND g.kind = 'vault' AND g.enabled = 1", (item_id,)).fetchone()
    if row is None:
        return False
    hides = vault.VaultConfig.model_validate(json.loads(row["config_json"])).hidden()
    return not any(vault.concealed(p, hides) for p in (row["remote_key"], *attachments))


def readable_whole(request: Request, acc: Access, etag: str) -> bool:
    """Whether the note at this blob is one loam reads whole (at most vault.NOTE_MAX) and whose frontmatter, if it has
    one, reads: a frontmatter that doesn't is its text, and would be shared as such."""
    with reading():
        repo = _repo(request, acc)
        size = repo.sizes([etag]).get(etag)
        if size is None or size > vault.NOTE_MAX:
            return False
        return vault.frontmatter(repo.blob(etag).decode("utf-8", "replace"))[2]


def embedded(request: Request, acc: Access, src: str) -> tuple[str, str, bytes] | None:
    """An image the note's page shows from the vault, by the address the app gives it (`fileUrl`: this vault's /files/
    route): its path, its blob's sha and its bytes, when it's an attachment of this vault an agent could see (`hidden`),
    a PNG, JPEG, GIF, WebP or AVIF by its bytes, and at most IMAGE_MAX. None for anything else: another vault's, a note, a
    file, a path that climbs out of Attachments/."""
    prefix = f"/ui/api/vaults/{acc.id}/files/"
    if not src.startswith(prefix):
        return None
    path = unquote(src[len(prefix):])
    try:
        vault.clean_path(path, normalize=False)  # as get_file's NotePath: a path inside the vault, as git spells it
    except ValueError:
        return None
    if not _attachment(path) or hidden(acc, path):
        return None
    with reading():
        repo = _repo(request, acc)
        sha = repo.tree([path]).get(path)
        if sha is None or repo.sizes([sha])[sha] > IMAGE_MAX:
            return None
        data = repo.blob(sha)
    return (path, sha, data) if image_type(data) else None


@contextmanager
def reading():
    """A read from the clone while a sync re-clones it or moves it on can fail: that's a moment's `503`, not a crash."""
    try:
        yield
    except vault.Damaged as exc:  # a base kept in loam's, until a sync makes it again: not a moment's
        raise ApiError(503, "damaged", str(exc)) from None
    except core.IntegrationError:
        log.exception("Vault read failed")  # logged: a bug must not pass for a sync
        raise ApiError(503, "vault_busy", "The vault is syncing; try again in a moment") from None


def _repo(request: Request, acc: Access) -> vault.Repo:
    repo = vault.Repo(engine.make_ctx(request.app.state.integrations, acc.vault, []))
    if not repo.cloned:
        if acc.config.local and acc.source["cursor"]:  # it was there
            raise ApiError(503, "not_synced", "loam can't find these notes' folder; Settings → Sources says more")
        raise ApiError(503, "not_synced", "This vault hasn't synced yet")
    return repo


def _tags(value) -> list[str]:
    items = value if isinstance(value, list) else re.split(r"[\s,]+", value) if isinstance(value, str) else []
    return [str(t).strip().lstrip("#") for t in items if str(t).strip().lstrip("#")]


def _aliases(value) -> list[str]:
    """A note's other names (Obsidian's `aliases`), which `[[` completes too."""
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return [s for s in (str(a).strip() for a in items if isinstance(a, (str, int, float))) if s][:20]


def _summary(value) -> str | None:
    """A note's `summary:` as one line of at most SUMMARY_MAX characters; None for none, or one that isn't text."""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return (text if len(text) <= SUMMARY_MAX else text[:SUMMARY_MAX - 1] + "…") or None


def _entry(path: str, title: str, fm: dict, updated: str | None, etag: str | None, conflict: bool, hidden: bool,
           size: int | None = None, private: bool | None = None) -> dict:
    kind = fm.get("type")
    return {"path": path, "title": title, "type": kind if isinstance(kind, str) else None, "summary": _summary(fm.get("summary")),
            "tags": _tags(fm.get("tags")), "private": private,  # null: your hidden note's, never an agent's
            "aliases": _aliases(fm.get("aliases")),  # `size`: the file's bytes, as its item has them (null: your hidden note's)
            "updated": updated, "etag": etag, "conflict": conflict, "size": size, "_frontmatter": fm} | ({"hidden": True} if hidden else {})


def index(conn: sqlite3.Connection, acc: Access, repo: vault.Repo | None = None) -> dict[str, dict]:
    """Path → entry of every note the caller may see: the vault's items, and for you the notes in your hidden paths,
    from the clone (they're never items)."""
    out = {}
    for r in conn.execute("SELECT remote_key, title, starts_at, etag, data_json FROM item WHERE source_id = ? AND item_type = 'note'",
                          (acc.source["id"],)):
        data = json.loads(r["data_json"])
        out[r["remote_key"]] = _entry(r["remote_key"], r["title"], data.get("frontmatter") or {}, r["starts_at"], r["etag"],
                                      bool(data.get("conflict")), False, data.get("size"),
                                      data.get("private", True) is not False) | {"_links": data.get("links") or [], "_embeds": data.get("embeds") or [],
                                                                            "_across": data.get("vault_links") or [], "_excerpt": data.get("excerpt") or ""}
    if acc.owner and repo is not None and acc.config.hidden_paths:
        for path, sha in repo.tree().items():
            if path.endswith(".md") and vault.under(path, tuple(acc.config.hidden_paths)) and path not in out:
                out[path] = _entry(path, vault.PurePosixPath(path).stem, {}, None, sha, False, True) | {"_links": [], "_embeds": [], "_across": []}
    return {p: e for p, e in out.items() if shown(acc, p)}


def linted(conn: sqlite3.Connection, acc: Access, path: str, text: str) -> list[dict]:
    """loam.lint.problems of a note's text at `path`, against the vault as the caller is handed it: the `withheld`
    #private notes left out, so no message names one or its type, and its links resolved among them all, as Obsidian
    resolves them, so a link to one counts as one to a note."""
    notes = index(conn, acc)
    kept = {p: e for p, e in notes.items() if p not in acc.withheld}
    return lint.problems(path, text, kept, acc.config.lint_paths, {"resolver": vault.Resolver(notes.keys() | acc.withheld)},
                         acc.config.summary_paths, closing=not yours(acc, notes.get(path)))


def _public(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if not k.startswith("_")}


# Your commits, by the name loam writes them under. Git history keeps the name a commit was made with, so the one from
# before the rename counts forever: never drop it.
OWNER_NAMES = frozenset({"loam (me)", "Titan (me)"})


def provenance(acc: Access, author: tuple[str, str, datetime] | None) -> str:
    """Whose words a note is, from the last commit that changed it."""
    if author is None:
        return "unknown"
    name, email, _ = author
    if email in (vault.AUTHOR_EMAIL, vault.OLD_EMAIL):
        return "owner" if name in OWNER_NAMES else "agent"
    return "owner" if email.casefold() in {e.casefold() for e in acc.config.owner_emails} else "unknown"


def note_json(conn: sqlite3.Connection, request: Request, acc: Access, repo: vault.Repo, path: str) -> dict:
    """One note: its entry, frontmatter, text, links (each resolved, or not; into another vault too), embeds,
    backlinks (from the other vaults the caller may read too) and provenance."""
    notes = index(conn, acc, repo)
    entry = notes.get(path) if shown(acc, path) else None
    if entry is None:
        raise NotFound("No such note")
    if path in acc.withheld:  # read by its path: handed, so raised first, and what it links to is read at `private`
        saw(conn, request, acc, [path])
        acc = replace(acc, withheld=frozenset())
    size = repo.sizes([entry["etag"]]).get(entry["etag"], 0)
    text = repo.blob(entry["etag"]).decode("utf-8", "replace") if size <= vault.NOTE_MAX else ""  # a larger one: never read whole
    fm, body, parsed = vault.frontmatter(text)
    links, embeds, across = vault.outgoing(body)  # the text after the frontmatter, by the server's one rule: what the page renders
    resolver = vault.Resolver(notes.keys() | acc.withheld)  # as Obsidian resolves: among every note, withheld ones too
    author = repo.author(path, "HEAD")
    backlinks = [{"path": p, "title": e["title"], "vault_id": acc.id} for p, e in notes.items()
                 if p != path and p not in acc.withheld and any(resolver.resolve(t) == path for t in e["_links"])]
    far: list[dict] = []
    vaults = [acc]
    if across or acc.config.obsidian_vault:
        others = Others(conn, request, acc, notes)
        far, vaults = [others.link(a["vault"], a["target"]) for a in across], others.vaults
        seen = {(b["vault_id"], b["path"]) for b in backlinks} | {(acc.id, path)}  # a note linking both ways is listed once
        backlinks += [b for b in others.backlinks(path, resolver) if (b["vault_id"], b["path"]) not in seen]
    backlinks.sort(key=lambda b: (b["vault_id"] != acc.id, b["vault_id"], b["path"]))  # this vault's first
    linked = [_link(resolver, acc, t) for t in links] + far
    embedded = [_link(resolver, acc, t) for t in embeds]  # a note's, or null: a file
    named = [(acc.id, path)] + [(x.get("vault_id", acc.id), x["path"]) for x in (*linked, *embedded, *backlinks) if x["path"]]
    for other in vaults:  # the note, and each it links to or that links to it, in whichever vault
        saw(conn, request, other, (p for v, p in named if v == other.id))
    return _public(entry) | {"vault_id": acc.id, "size": size, "frontmatter": fm, "frontmatter_invalid": not parsed and size <= vault.NOTE_MAX, "body": text, "text": body,
                             "truncated": size > vault.NOTE_MAX, "links": linked, "embeds": embedded,
                             "backlinks": backlinks, "provenance": provenance(acc, author),
                             "last_commit": {"author": author[0], "at": store.now_iso(author[2])} if author else None}


def _ui(request: Request) -> bool:
    """Your session's surface (/ui/api), whose notes stay whole: the page reads a note's `text`, and the editor merges a
    refused save with the whole note. An agent's (/api/v1) answers within the budget, as loam.highlights'
    get_document answers per surface."""
    return request.url.path.startswith("/ui/api/")


def paged(note: dict, offset: int, max_chars: int = BODY_MAX) -> dict:
    """A note as an agent reads it: `body` once (no `text`), from `offset` as many characters as fit the answer
    budget (and at most `max_chars`, which only loam asks for: ingest's measure of a page's head), `next_offset` reading on (null after the last page), `length` its characters, and
    the first LINKS_SHOWN of its links, embeds and backlinks, with their totals. Characters as Python counts them, one
    per code point (an emoji is one; one drawn with a joiner or a variation selector is several, and a page may end
    between them): the pages joined are the body exactly.
    staff-engineer: only the body is paged. What every page repeats is fixed: the frontmatter (up to
    vault.FRONTMATTER_MAX, 64 KB) and up to 3 × LINKS_SHOWN links, embeds and backlinks, each with a path (and title or
    target) that may be up to 1,000 characters. A large frontmatter, or 150 entries with very long paths, can by itself
    fill the budget: then no page has room for the body, and the answer is mcp's too_large. Page
    those too (or cap them by bytes) only if a vault ever has such a note."""
    body = note["body"]
    head = {k: v for k, v in note.items() if k not in ("body", "text", "links", "embeds", "backlinks")} | {"length": len(body)}
    for key in ("links", "embeds", "backlinks"):
        head |= {key: note[key][:LINKS_SHOWN], f"{key}_total": len(note[key])}
    return fill(body, offset, max_chars, lambda page, after: head | {"body": page, "next_offset": after}, ANSWER_MAX)


def receipt(request: Request, conn: sqlite3.Connection, acc: Access, written: core.Written) -> dict:
    """What an agent's write answers: the note as this write left it, never its text: its path, etag, size (bytes)
    and when it changed. From what the write landed (`written`), never read back: once the vault's lock is released a
    sync may store a newer version, whose etag must never pass for the agent's own. A write that changed nothing (the
    note already read so) committed nothing: the blob that's there, its size from git, and when it changed while the
    item is still of that blob (else null)."""
    if (item := written.item) is not None:
        return {"path": written.remote_key, "etag": written.etag, "size": item.data.get("size"),
                "updated": store.now_iso(item.starts_at) if item.starts_at else None}
    entry = index(conn, acc).get(written.remote_key)
    with reading():
        size = _repo(request, acc).sizes([written.etag]).get(written.etag) if written.etag else None
    return {"path": written.remote_key, "etag": written.etag, "size": size,
            "updated": entry["updated"] if entry and entry["etag"] == written.etag else None}


def as_now(conn: sqlite3.Connection, acc: Access, path: str) -> dict:
    """What an agent's refused write carries as `note`: the note's path, size (bytes) and when it last changed,
    never its text, and never its etag: the only way to an etag that replaces it is reading it again, so a stale body
    can't be written back over a change made meanwhile."""
    entry = index(conn, acc).get(path) if shown(acc, path) else None
    if entry is None:
        raise NotFound("No such note")
    return {"path": path, "size": entry["size"], "updated": entry["updated"]}


class Others:
    """The vaults a note's links across vaults may reach: those the caller may read (`access`: for an agent, a
    grant on it, the vault switched on), by the name Obsidian knows each by. Any other is, to this caller, a vault loam
    doesn't have: a link into it resolves to nothing and none of its notes is a backlink, so an agent learns nothing of
    a vault it has no grant on, not even that a link resolves. Each vault's notes are what `index` serves the caller:
    the hidden ones never reach an agent."""

    def __init__(self, conn: sqlite3.Connection, request: Request, acc: Access, notes: dict[str, dict]):
        self.conn, self.request, self.acc = conn, request, acc
        self.vaults: list[Access] = []
        for (vault_id,) in conn.execute("SELECT id FROM integration WHERE kind = 'vault' ORDER BY id"):
            try:
                self.vaults.append(acc if vault_id == acc.id else access(conn, request, vault_id))
            except (NotFound, ApiError):  # none it may read, or not synced yet: not there
                pass
        self.notes: dict[int, dict[str, dict]] = {acc.id: notes}
        self.resolvers: dict[int, vault.Resolver] = {}

    def named(self, name: str) -> Access | None:
        """The one vault Obsidian knows by this name (any case), or None: none, or two of that name (neither, as with two
        notes of one name)."""
        key = vault.nfc(name).casefold()
        found = [a for a in self.vaults if a.config.obsidian_vault and a.config.obsidian_vault.casefold() == key]
        return found[0] if len(found) == 1 else None

    def _notes(self, other: Access) -> dict[str, dict]:
        """The vault's notes as `index` serves the caller, read once for this request."""
        if other.id not in self.notes:
            repo = None
            if other.owner:  # your hidden notes are yours to link to, as within a vault
                try:
                    repo = _repo(self.request, other)
                except ApiError:
                    pass
            try:
                self.notes[other.id] = index(self.conn, other, repo)
            except core.IntegrationError:  # the clone is busy: its items still say what's there
                self.notes[other.id] = index(self.conn, other)
        return self.notes[other.id]

    def link(self, name: str, target: str) -> dict:
        """A link into the vault of this name: `vault_id` and `path` null for one the caller may not read, or none."""
        other = self.named(name)
        if other is None:
            return {"target": target, "vault": name, "vault_id": None, "path": None}
        if other.id not in self.resolvers:
            self.resolvers[other.id] = vault.Resolver(self._notes(other).keys() | other.withheld)
        return {"vault": name, "vault_id": other.id} | _link(self.resolvers[other.id], other, target)

    def backlinks(self, path: str, resolver: vault.Resolver) -> list[dict]:
        """The notes, in every vault the caller may read, whose links by name reach this note: the vault must be the only
        one of its Obsidian name the caller may read."""
        name = self.acc.config.obsidian_vault
        if not name or (found := self.named(name)) is None or found.id != self.acc.id:
            return []
        # Cost: every vault the caller may read is indexed once per request (`_notes` keeps it for `link` too), its items
        # read from the database and each link by name checked: two vaults of about a thousand notes each, a few
        # milliseconds. Past that, a reverse index (obsidian name and target → linking notes), kept by the syncs, would
        # answer it without the scan.
        key = name.casefold()
        out = []
        for other in self.vaults:
            for p, e in self._notes(other).items():
                if p not in other.withheld and any(vault.nfc(a["vault"]).casefold() == key and resolver.resolve(a["target"]) == path
                                                   for a in e["_across"]):
                    out.append({"path": p, "title": e["title"], "vault_id": other.id})
        return out


# --- writing ---------------------------------------------------------------------------------------------------------


class _Refusal(Exception):
    """A write that didn't land because the note isn't as the caller saw it: answered with the note as it is now."""

    def __init__(self, status: int, code: str, message: str, path: str | None):
        super().__init__(message)
        self.status, self.code, self.path = status, code, path


def _land(request: Request, conn: sqlite3.Connection, acc: Access, op: core.WriteOp, action: str | None,
          then: Callable[[core.Written], None] | None = None) -> core.Written:
    """The write through the kind, under the vault's run lock (loam.integrations.scheduler.holding): land_locked."""
    with request.app.state.scheduler.holding(acc.id, place="vault"):
        return land_locked(request.app.state.integrations, conn, acc, op, get_principal(request), action, getattr(request.state, "in_run", None),
                           then=then)


def land_locked(env: engine.Env, conn: sqlite3.Connection, acc: Access, op: core.WriteOp, principal: int | None, action: str | None = None,
                run_id: int | None = None, author: str | None = None, then: Callable[[core.Written], None] | None = None) -> core.Written:
    """The write through the kind, by a caller holding the vault's run lock (a route through _land, or a job the
    scheduler runs under it: loam.meetings); what it changed stored, logged in the sync log and, for an agent, in its
    run's audit (`action`). `author`: who the commit is for, when it isn't the principal (Granola, for no principal).
    `then`: the caller's own rows, written in the same database write that stores what the write changed, also when it
    changed nothing (loam.passage: an applied change and the anchor it moves); a write that committed has its commit
    in `written.commit`. `_Refusal` when the note isn't as the caller saw it."""
    check_level(conn, acc, op.remote_key or op.fields.get("path"), principal, run_id)  # again at the commit: what changed meanwhile counts
    who = author or ("me" if acc.owner else agents.names(conn)[principal])
    op = core.WriteOp(op.action, op.remote_key, op.etag, op.fields | {"author": who, "owner": acc.owner, "run_id": run_id})
    kind = store.kind_of(acc.vault)
    writer = engine.writer_for(env, conn, acc.id, acc.source["id"])
    if writer is None:
        raise ApiError(403, "read_only", "loam only reads this vault (Settings → Sources)")
    acc = replace(acc, config=writer.ctx.config)  # as the vault is now: a sync it waited for may have changed its hidden paths
    over: list[str] = []  # the blob an agent's change to a note kept in loam was made over, as the kind read it

    def check(blob: str, old: bytes, new: bytes) -> None:  # by the kind, under the lock, before it commits
        over.append(blob)
        agents_change(old, new)

    if principal is not None and principal > agents.OWNER_ID and acc.config.local and op.action == "update":
        op = core.WriteOp(op.action, op.remote_key, op.etag, op.fields | {"check": check})
    try:
        written = writer(op)
    except core.Conflict as exc:
        if not hidden(acc, exc.remote_key) and "data" not in op.fields:  # a file is never an item
            store.store_item(conn, acc.source, kind, exc.remote, exc.remote_key)
        if exc.gone:
            raise NotFound("No such note") from None
        if op.action == "create":
            raise _Refusal(409, "exists", "There's a note at this path already; read it, then write with its etag", exc.remote_key) from None
        raise _Refusal(412, "stale", STALE, exc.remote_key) from None
    except core.Refused as exc:
        raise ApiError(422, "refused", scrub(str(exc))) from None
    except (core.IntegrationError, SecretError) as exc:
        message = scrub(engine._classify(exc)[0])
        store.add_log(conn, acc.id, trigger="write", action="write", outcome="error", message=f"{acc.source['name']}: {message}", by=principal)
        raise ApiError(502, "remote", message) from None
    if written.existed:  # it already read so: no commit, nothing to store, log or audit
        if then is not None:
            with db.write(conn):
                then(written)
        return written
    head = vault.Repo(writer.ctx).head()
    written = replace(written, commit=head)
    with db.write(conn):  # a note in a hidden path is never an item, whoever wrote it (ADR 0019); a file never is
        if acc.config.local and written.also and op.action != "batch":  # links a rename rewrote: the ingest's chain, as an agent's addition is
            _relinked(conn, acc, written.also, principal, run_id, head)
        if "data" not in op.fields and op.action != "batch":  # a batch's notes are all `also`
            store.store_item(conn, acc.source, kind, None if hidden(acc, written.remote_key) else written.item, written.remote_key)
        for key in written.removed:
            store.store_item(conn, acc.source, kind, None, key)
        for item in written.also:
            if not hidden(acc, item.remote_key):
                store.store_item(conn, acc.source, kind, item, item.remote_key)
        store.store_cursor(conn, acc.source["id"], written)
        if action and not acc.owner:
            conn.execute("INSERT INTO note_log (at, agent_id, run_id, vault_id, path, action, commit_sha, blob_before, blob)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (store.now_iso(), principal, run_id, acc.id, written.remote_key, action, head, over[-1] if over else None, written.etag))
        if then is not None:
            then(written)
    what = written.remote_key if op.action == "batch" else f"{op.action} {written.remote_key}"  # a batch's: its commit message
    store.add_log(conn, acc.id, trigger="write", action="write", outcome="ok", message=f"{acc.source['name']}: {what}",
                  details={"remote_key": written.remote_key, "commit": head}, by=principal)
    return written


def _relinked(conn: sqlite3.Connection, acc: Access, items, principal: int | None, run_id: int | None, head: str) -> None:
    """In a base kept in loam, each note whose links a rename rewrote, from the blob loam held to the one it made, in
    note_log as an agent's addition is (`blob_before`, `blob`), so loam.ingest `_dealt` takes it as the version it was:
    rewriting a link isn't new material, nor a reason to ask a settled lint question again (#93). Before the items are
    stored. By the writer (you, for a rename), never a run's report: `change_json` names only agents. A batch never
    writes over a note (`occupied`), so it has none."""
    held = {r["remote_key"]: r["etag"] for r in conn.execute(
        f"SELECT remote_key, etag FROM item WHERE source_id = ? AND remote_key IN ({','.join('?' * len(items))})",
        (acc.source["id"], *(i.remote_key for i in items)))}
    rows = [(store.now_iso(), principal if principal is not None else agents.OWNER_ID, run_id, acc.id, i.remote_key, head, held[i.remote_key], i.etag)
            for i in items if held.get(i.remote_key) not in (None, i.etag)]
    conn.executemany("INSERT INTO note_log (at, agent_id, run_id, vault_id, path, action, commit_sha, blob_before, blob)"
                     " VALUES (?, ?, ?, ?, ?, 'update', ?, ?, ?)", rows)


def check_level(conn: sqlite3.Connection, acc: Access, path: str | None, principal: int | None, run_id: int | None) -> None:
    """ADR 0066: an agent or run writes only to a vault at its level or above (agents.level_refused: its level
    acting, its definition's reach, what its run was handed, what another agent passed it), as it sends only to you
    above `standard`. Anything else is `403 level`, logged in the vault's log with the run (`details.run_id`):
    once per run and vault, its repeats counted on that row (`details.repeats`), so a run retrying can't push the vault's
    200 rows of history out (`_logged`). The vault is read again here, so one deleted since the request began is `404`,
    and one lowered since is refused: `put_note` and `patch_note` ask it before anything is read, and `land_locked`
    again, under the vault's lock, just before the commit. You, a sync and loam's own writes (no principal: the index,
    meetings) are never refused."""
    if principal is None or principal <= agents.OWNER_ID:
        return
    row = agents.vault(conn, acc.id)
    if row is None:  # deleted while the write waited: nothing to write to
        raise NotFound("No such vault")
    if (refused := agents.level_refused(conn, principal, acc.vault["name"], agents.vault_level_of(row))) is None:
        return
    _logged(conn, acc, path, principal, run_id)
    raise refused


def _logged(conn: sqlite3.Connection, acc: Access, path: str | None, principal: int, run_id: int | None) -> None:
    """A write refused by its level in the vault's log (`check_level`): the first of this run (or, outside a run, of
    this agent's own token) on this vault is a row; each after it, while that row is among the vault's kept ones, from
    the last day (FOLD) and not dismissed in your Inbox (loam.refusals), counts on it (`details.repeats`), the row
    keeping the first path: a later one is a row of its own, so the Inbox's Problems list it. One write, so two
    refusals at once make one row."""
    with db.write(conn):
        found = conn.execute("SELECT id FROM integration_log WHERE integration_id = ? AND principal_id = ? AND outcome = 'warning'"
                             " AND json_extract(details_json, '$.code') = 'level' AND json_extract(details_json, '$.run_id') IS ?"
                             " AND at >= ? AND id NOT IN (SELECT log_id FROM refusal_dismissal WHERE log = 'vault')"
                             " ORDER BY id DESC LIMIT 1", (acc.id, principal, run_id, store.now_iso(datetime.now(UTC) - FOLD))).fetchone()
        if found is not None:
            conn.execute("UPDATE integration_log SET details_json = json_set(details_json, '$.repeats',"
                         " coalesce(json_extract(details_json, '$.repeats'), 0) + 1) WHERE id = ?", (found[0],))
        else:  # add_log joins this write
            store.add_log(conn, acc.id, trigger="write", action="write", outcome="warning",
                          message=f"{acc.source['name']}: refused a write to {path} (the vault is below the run's level)",
                          details={"remote_key": path, "run_id": run_id, "code": "level"}, by=principal)


def hidden(acc: Access, path: str) -> bool:
    """Under one of the vault's own hidden paths, or a tool's folder anywhere: never an item (only yours, from the clone)."""
    return vault.concealed(path, acc.config.hidden())


STALE = "The note changed since you read it: here it is as it is now; write again with its etag"  # your session's
APPEND_ONLY = "This note only takes additions at its end: PATCH it with append"
# A refusal's message to an agent, whose `note` has no etag: it reads the note again before it writes.
REREAD = {"exists": "There's a note at this path already: `note` says its size and when it changed, not its text or etag."
                    " Read it, every page (offset = next_offset until it's null), then change it with edit_note (or write_note,"
                    " for a note that comes in one page) with the etag you read",
          "stale": "The note changed since you read it: `note` says its size and when it changed, not its text or etag."
                   " Read it again, every page (offset = next_offset until it's null), then change it with edit_note (or"
                   " write_note, for a note that comes in one page) with the etag you read"}


def _refused(conn: sqlite3.Connection, request: Request, acc: Access, exc: _Refusal) -> JSONResponse:
    current, ui = None, _ui(request)
    try:
        if exc.path:
            current = note_json(conn, request, acc, _repo(request, acc), exc.path) if ui else as_now(conn, acc, exc.path)
    except (NotFound, ApiError):
        pass
    message = str(exc) if ui else REREAD.get(exc.code, str(exc))
    return JSONResponse({"error": {"code": exc.code, "message": message}, "note": current}, status_code=exc.status)


# --- HTTP ------------------------------------------------------------------------------------------------------------

Conn = Annotated[sqlite3.Connection, Depends(get_db)]
def _path(value: str) -> str:
    vault.clean_path(value, normalize=False)  # a path inside the vault, as git spells it: else 422
    return value


NotePath = Annotated[str, RoutePath(min_length=1, max_length=1000), AfterValidator(_path)]


READER_ID = r"^[0-9a-z]{20,40}$"  # a Reader document's or highlight's id, as loam.reading.ReaderId


class FromReading(BaseModel):
    """A Reader document a write comes from (loam.note_reading, ADR 0073): its id, and the ids of its highlights it came from."""
    model_config = ConfigDict(extra="forbid")
    document_id: Annotated[str, StringConstraints(pattern=READER_ID)]
    highlights: Annotated[list[Annotated[str, StringConstraints(pattern=READER_ID)]], Field(max_length=100)] = []


FromReadings = Annotated[list[FromReading], Field(max_length=10)]


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Annotated[str, Field(max_length=BODY_MAX)]
    etag: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")] | None = None  # the blob you read: needed to replace; left out: a new note
    from_reading: FromReadings | None = None  # the Reader documents it comes from: recorded once it commits


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    old: Annotated[str, Field(min_length=1, max_length=BODY_MAX)]  # text the note has exactly once
    new: Annotated[str, Field(max_length=BODY_MAX)]  # what takes its place; "" deletes it


class NotePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    append: Annotated[str, Field(min_length=1, max_length=BODY_MAX)] | None = None
    rename: Annotated[str, Field(min_length=4, max_length=1000)] | None = None  # yours alone: the new path, links rewritten
    edits: Annotated[list[Edit], Field(min_length=1, max_length=EDITS_MAX)] | None = None  # parts replaced, at `etag`
    etag: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")] | None = None  # the blob the edits are of: edits' alone
    from_reading: FromReadings | None = None  # with append or edits: as NoteIn's

    @model_validator(mode="after")
    def _within(self):
        if self.edits and sum(len(e.old) + len(e.new) for e in self.edits) > BODY_MAX:
            raise ValueError(f"edits: at most {BODY_MAX:,} characters of old and new in all: make the change in several calls")
        if self.rename is not None and self.from_reading is not None:
            raise ValueError("from_reading: a rename brings nothing from your reading; name documents with append or edits")
        return self


def _vault_json(conn: sqlite3.Connection, row: sqlite3.Row, level: str, owner: bool, withheld: frozenset[str] = frozenset()) -> dict:
    """`withheld`: the #private notes the caller doesn't read, neither counted nor named."""
    config = json.loads(row["config_json"])
    source = next((s for s in store.list_sources(conn, row["id"]) if s["remote_id"] == vault.SOURCE_ID), None)
    status = vault.Vault.status(source["cursor"]) if source else {}
    count = conn.execute("SELECT count(*) FROM item WHERE source_id = ? AND item_type = 'note'", (source["id"],)).fetchone()[0] if source else 0
    tags = json.loads(row["default_tags_json"] or "[]")
    hidden = vault.HIDDEN_ALWAYS if owner else vault.VaultConfig.model_validate(config).hidden()
    conflicts = [p for p in status.get("conflicts", []) if not vault.concealed(p, hidden) and p not in withheld]
    if conflicts and source:  # one resolved since that sync (written back without its markers) is off the list
        clear = {r[0] for r in conn.execute(
            f"SELECT remote_key FROM item WHERE source_id = ? AND item_type = 'note' AND remote_key IN ({','.join('?' * len(conflicts))})"
            " AND NOT coalesce(json_extract(data_json, '$.conflict'), 0)", (source["id"], *conflicts))}
        conflicts = [p for p in conflicts if p not in clear]
    return {"id": row["id"], "name": row["name"], "tag": tags[0] if tags else None, "branch": status.get("branch"), "head": status.get("head"),
            "note_count": count - len(withheld), "health": row["health"], "level": level,
            "source_level": agents.vault_level_of(row),  # the vault's own level (ADR 0066); `level` is what the caller may do
            "local": bool(config.get("local")),  # notes kept in loam (ADR 0072), with no git host
            # yours alone: whether an agent may read it now, so the page offers Ask an agent (ADR 0046), and whether your
            # chief of staff may (null: you have none), so it offers Change… (#87)
            **({"agent_reads": agents.vault_read(conn, row), "chief_reads": agents.chief_reads(conn, row)} if owner else {}),
            "obsidian_vault": config.get("obsidian_vault") or None,  # the name links from other vaults reach it by
            # notes that only take additions at their end (log.md), filtered as `conflicts`: an agent never learns a hidden name,
            # nor a withheld #private one
            "append_only": [p for p in config.get("append_only_paths", []) if not vault.concealed(p, hidden) and p not in withheld],
            # the index notes loam generates from frontmatter: never written by an agent (`403 generated`)
            "generated_indexes": [p for p in config.get("generated_index_paths", []) if not vault.concealed(p, hidden) and p not in withheld],
            # where agents' notes go, each linted on a write, and where a note there must carry a one-line `summary:`:
            # the vault's own settings, so a soul names no folder; filtered as `append_only`
            "lint_paths": [p for p in config.get("lint_paths", []) if not vault.concealed(p, hidden) and p not in withheld],
            "summary_paths": [p for p in config.get("summary_paths", []) if not vault.concealed(p, hidden) and p not in withheld],
            # notes with conflict markers, as of the last sync: filtered as every route filters, hidden paths changing since
            "conflicts": conflicts}


@router.get("/vaults")
def get_vaults(conn: Conn, request: Request) -> dict:
    """The vaults the caller may read, with what it may do on each. Names, levels, settings and counts; the one thing of
    a vault's notes it names is `conflicts`, their paths, so a run is raised to each vault whose list it's handed (ADR
    0066, loam.tokens.READS: `vault`)."""
    principal = get_principal(request)
    owner, run_id = principal == agents.OWNER_ID, getattr(request.state, "in_run", None)
    sees = sees_private(conn, principal)
    out = []
    for row in conn.execute("SELECT * FROM integration WHERE kind = 'vault' ORDER BY name, id").fetchall():
        level = agents.vault_ceiling(row) if owner else agents.vault_level(conn, principal, row["id"]) if row["enabled"] else None
        if level:
            marked = frozenset() if owner else marked_paths(conn, row["id"])
            quiet = levels.above("private", agents.vault_level_of(row)) and agents.below_private(conn, run_id)  # as `access` withholds
            out.append(_vault_json(conn, row, level, owner, marked if not sees or quiet else frozenset()))
            if out[-1]["conflicts"]:
                at = agents.vault_level_of(row)
                agents.taint(conn, run_id, levels.rank(at), f"{row['name']}, a {at} vault")
            if not marked.isdisjoint(out[-1]["conflicts"]):  # a #private note's path
                agents.taint(conn, run_id, levels.rank("private"), f"a #private note in {row['name']}")
    return {"vaults": out}


@router.get("/vaults/{vault_id}/notes")
def get_notes(conn: Conn, request: Request, vault_id: int, path: Annotated[str | None, Query(max_length=1000)] = None,
              q: Annotated[str | None, Query(max_length=200)] = None, type: Annotated[str | None, Query(max_length=100)] = None,
              tag: Annotated[list[str], Query()] = [], since: Annotated[str | None, Query(max_length=40)] = None,
              limit: Annotated[int | None, Query(ge=1, le=LIST_MAX)] = None, offset: Annotated[int, Query(ge=0)] = 0,
              needs_summary: bool = False) -> dict:
    """The vault's notes, last changed first: `path` a folder (or note) prefix, `q` words in the title or the text (all of
    them, any case), `type` the frontmatter's, `tag` any of these, `since` a commit (what changed after it) or an ISO time,
    `needs_summary` only the notes the vault lint asks for a `summary:` (`lint.needs_summary`).
    `offset` reads on from `next_offset` (null after the last page). `limit`: for an agent at most 100 (the default),
    and a page holds as many as fit the answer budget; in your session at most 1,000 (default 200)."""
    ui = _ui(request)
    if not ui and limit is not None and limit > PAGE_MAX:
        raise Invalid(f"limit: at most {PAGE_MAX}; read on with offset")
    acc = access(conn, request, vault_id)
    with reading():
        return _notes(conn, request, acc, path, q, type, tag, since, limit or (200 if ui else PAGE_MAX), offset, None if ui else ANSWER_MAX,
                      needs_summary)


def _notes(conn, request, acc, path, q, type, tag, since, limit, offset, budget, needs_summary=False) -> dict:
    repo = _repo(request, acc)
    notes = {p: e for p, e in index(conn, acc, repo).items() if p not in acc.withheld}  # as the run sees the vault
    # The commit the items are of (the last sync's): a `since` from it never skips a change, where the clone's HEAD
    # may already be ahead (a write that caught up with GitHub); and `q` reads the text the items are of.
    head = vault.Vault.status(acc.source["cursor"]).get("head") or repo.head()
    if path:
        prefix = path.strip("/")
        notes = {p: e for p, e in notes.items() if p == prefix or p.startswith(prefix + "/")}
    if needs_summary:  # the vault lint's own rule, from each note's frontmatter as its item holds it
        notes = {p: e for p, e in notes.items() if lint.needs_summary(p, e["_frontmatter"], acc.config)}
    if q:
        words = q.split()[:WORDS_MAX]
        found = repo.grep(words, head if repo.has(head) else "HEAD")  # a history rewritten since: the clone's
        notes = {p: e for p, e in notes.items() if p in found or all(w.casefold() in e["title"].casefold() for w in words)}
    if type:
        notes = {p: e for p, e in notes.items() if (e["type"] or "").casefold() == type.casefold()}
    if tag:
        wanted = {t.lstrip("#").casefold() for t in tag}
        notes = {p: e for p, e in notes.items() if wanted & {t.casefold() for t in e["tags"]}}
    if since:
        if SHA.match(since):
            if not repo.has(since):
                raise Invalid("since: no such commit in this vault")
            changed = {p for _, p in repo.changes(since, "HEAD")}
            notes = {p: e for p, e in notes.items() if p in changed}
        else:
            try:
                when = datetime.fromisoformat(since.replace("Z", "+00:00"))
            except ValueError:
                when = None
            if when is None or when.tzinfo is None:
                raise Invalid("since: a commit sha or an ISO time with its offset")
            after = store.now_iso(when.astimezone(UTC))
            notes = {p: e for p, e in notes.items() if (e["updated"] or "") > after}
    ordered = sorted(notes.values(), key=lambda e: (e["updated"] or "", e["path"]), reverse=True)
    found = fill(ordered, offset, limit, lambda page, after: {"notes": [_public(e) for e in page], "total": len(ordered), "head": head,
                                                              "next_offset": after}, budget)
    saw(conn, request, acc, (n["path"] for n in found["notes"]))
    return found


def read_note(conn: sqlite3.Connection, request: Request, vault_id: int, path: str) -> dict:
    """One note whole (note_json), as the caller may read it, for another module (loam.desk's quotes): `404` for
    a vault or note it may not reach, `503` while the vault syncs."""
    acc = access(conn, request, vault_id)
    with reading():
        return note_json(conn, request, acc, _repo(request, acc), path)


@router.get("/vaults/{vault_id}/notes/{path:path}")
def get_note(conn: Conn, request: Request, vault_id: int, path: NotePath, offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    """One note. In your session whole, with `text`; to an agent within the answer budget, a page at a time from
    `offset` (`paged`), each page as full as fits, and a note that comes whole in one page only from offset 0: `422`.
    staff-engineer: no `max_chars`, and no offset into a note of one page. Either gives an agent a page
    that isn't the note, of a note `_whole_page` lets write_note replace, so a write from it would cut the note. A reader
    reaches an offset only from a `next_offset`, which a note of one page never gives; a REST caller that still sends
    `max_chars` gets full pages, which is safe."""
    acc = access(conn, request, vault_id)
    with reading():
        note = note_json(conn, request, acc, _repo(request, acc), path)
    if _ui(request):
        return note
    if offset and paged(note, 0)["next_offset"] is None:
        raise ApiError(422, "one_page", "This note comes whole in one page: read it at offset 0")
    return paged(note, offset)


@router.put("/vaults/{vault_id}/notes/{path:path}")
def put_note(conn: Conn, request: Request, vault_id: int, path: NotePath, body: NoteIn, response: Response):
    """Create a note (no `etag`) or replace one (the `etag` you read). One commit, pushed at once."""
    acc = access(conn, request, vault_id, "write")
    # its answers (a refusal, a receipt, `exists`, a case-twin's refusal naming it) are of the note: read first
    saw(conn, request, acc, [path, *_twins(acc, path)])
    check_level(conn, acc, path, get_principal(request), getattr(request.state, "in_run", None))
    _not_generated(acc, path)
    if not shown(acc, path) or _withheld_twin(acc, path):
        raise NotFound("No such note")
    then = note_reading.recording(conn, request, acc.id, body.from_reading)  # checked before anything is written
    if body.etag and vault.under(path, tuple(acc.config.append_only_paths)):
        raise ApiError(403, "append_only", APPEND_ONLY)
    if body.etag:
        _keeps_marker(request, acc, path, body.etag, body.body)
    if body.etag and not _ui(request):
        _whole_page(conn, request, acc, path, body.etag)
    found, refusal = _lint(conn, acc, path, body.body)
    if refusal is not None:
        return refusal
    text = with_mark(body.body) if not body.etag and not acc.owner and acc.config.local else body.body  # after its lint, as sent
    op = core.WriteOp("update", path, body.etag, {"body": text}) if body.etag else core.WriteOp("create", fields={"path": path, "body": text})
    try:
        written = _land(request, conn, acc, op, "update" if body.etag else "create", then)
    except _Refusal as exc:
        return _refused(conn, request, acc, exc)
    response.status_code = 200 if body.etag else 201
    return _written(conn, request, acc, written, found)


GENERATED = ("loam generates this index from its notes' frontmatter and rewrites it after every change, so nothing written"
             " here would last. Change the notes instead: a note's row comes from its frontmatter (e.g. title, type,"
             " summary:; edit_note on the note), and a new note joins the index by itself")


def unchangeable(conn: sqlite3.Connection, vault_id: int, path: str) -> tuple[str, str] | None:
    """Why no write of yours replaces part of this note by its text (a passage's proposed change): `(code,
    message)`, or None. A vault loam only reads takes no write; an append-only note takes additions at its end only; an
    index loam generates is written again from its notes' frontmatter after every change, so nothing written there lasts."""
    row = agents.vault(conn, vault_id)
    if row is None or agents.vault_ceiling(row) != "write":
        return "read_only", "loam only reads this vault (Settings → Sources), so a change can't be applied; copy the text instead"
    config = vault.VaultConfig.model_validate(json.loads(row["config_json"]))
    if vault.under(path, tuple(config.append_only_paths)):
        return "append_only", "This note only takes additions at its end, so a change to part of it can't be applied; copy the text instead"
    try:
        named = lint.named_index(vault.clean_path(path), config.generated_index_paths)
    except ValueError:
        named = False
    if named:
        return "generated", "loam generates this index from its notes' frontmatter, so a change here wouldn't last; change the notes instead"
    return None


def lint_refusal(conn: sqlite3.Connection, acc: Access, path: str, before: str, after: str) -> str | None:
    """What the vault lint refuses of `after`, the note's text once a passage's change is in it, or None: what
    edit_note refuses of any note (a frontmatter that read, broken: `lint.header`), and what an agent's write refuses of a
    note where the vault lints (`_lint`: a frontmatter missing or that doesn't read), and taking `#private` off it
    (`_keeps_marker`). The change is an agent's text, so it meets the agents' rule, though your save keeps it."""
    if lint.header(before) is None and (problem := lint.header(after)) is not None:
        return f"It would break the note's frontmatter ({problem})"
    if _is_marked(before) and not _is_marked(after):
        return "It would take #private off the note, which only you do: edit the note itself"
    if lint.typed(path, acc.config.lint_paths, acc.config.index_paths):
        found = linted(conn, acc, path, after)
        if refused := next((p for p in found if p["rule"] == "frontmatter"), None):
            return refused["message"]
    return None


def _twins(acc: Access, path: str) -> set[str]:
    """The #private notes a write to `path` would land on or under, as the vault kind spells it (trimmed, NFC:
    vault.clean_path) and in any case: the note itself, or one that is a folder on its way (`Clinic/Zebra.md/x.md`), as
    vault.case_twin and vault.in_the_way compare every folder of it. Its `409 exists`, or the kind's refusal naming it,
    would say it's there."""
    if not acc.marked:
        return set()
    try:
        parts = vault.nfc(vault.clean_path(path)).casefold().split("/")
    except ValueError:  # no path the kind writes: it refuses it (422), naming nothing of the vault's
        return set()
    prefixes = {"/".join(parts[:i]) for i in range(1, len(parts) + 1)}
    return {p for p in acc.marked if vault.nfc(p).casefold() in prefixes}


def _withheld_twin(acc: Access, path: str) -> bool:
    """Whether a write to `path` would land on or under a #private note the caller doesn't read (`_twins`): `404`."""
    return not acc.sees_private and bool(_twins(acc, path))


def _is_marked(text: str) -> bool:
    """Whether a note's whole text is #private, by the vault kind's one rule (vault.marked)."""
    fm, _, parsed = vault.frontmatter(text)
    return vault.marked(text, fm, parsed)


def _blob_marked(repo: vault.Repo, sha: str, size: int) -> bool:
    """Whether the note at this blob is #private, as the vault kind tells it of one that size (vault.note)."""
    if size > vault.MARK_MAX:  # never read for it: #private (vault.MARK_MAX)
        return True
    raw = repo.blob(sha)
    return vault.marked_large(raw) if size > vault.NOTE_MAX else _is_marked(raw.decode("utf-8", "replace"))


UNMARK = ("Only your owner takes #private off a note: keep the tag where it is, in the frontmatter's tags or the"
          " text. Nothing was written.")


def _keeps_marker(request: Request, acc: Access, path: str, etag: str, after: str) -> None:
    """No agent takes `#private` off a note: its write that replaces a note marked at the version it was
    made against (`etag`: as the item has it, or as that blob reads) with text that isn't is `403 level`. You may, here or
    in Obsidian. An append can't take it off (the text before it stays as it is, and the vault kind starts it on a line
    of its own), and only you rename or delete a note."""
    if acc.owner:
        return
    had = path in acc.marked
    if not had:
        with reading():
            repo = _repo(request, acc)
            size = repo.sizes([etag]).get(etag)
            had = size is not None and _blob_marked(repo, etag, size)  # an unknown etag is the write's to refuse (412)
    if had and not _is_marked(after):
        raise ApiError(403, "level", UNMARK)


# --- your notes and agents' in a base kept in loam (#92) ------------------------------------------------------------------

WRITTEN_BY = "written_by"  # `written_by: agent`: a note an agent wrote, in a base kept in loam. Without it, a note is yours
CLOSING = frozenset({"related to", "tags", "source", "sources"})  # the `###` sections a note ends with, as loam.lint names them
ADD_ONLY = ("This note is your owner's, so you only add to it: properties at its top, and lines at its end or under the"
            " ### Related to, ### Tags or ### Source sections it ends with, a blank line between their text and yours. Nothing was"
            " written: {why}. Read it again, then add only that way; what would change their words, send to review")
MARK = ("loam marks the notes agents write with written_by: agent, and only your owner adds or removes it: keep it as it is."
        " Nothing was written")


def by_agent(fm: dict) -> bool:
    """Whether a note's frontmatter marks it an agent's: `written_by: agent`, exactly. Anything else is yours, so a mistake
    protects too much, never too little."""
    return fm.get(WRITTEN_BY) == "agent"


def yours(acc: Access, entry: dict | None) -> bool:
    """Whether agents only add to this note: one that's there, in a base kept in loam, without the mark. A git vault
    keeps its rules (ADR 0019)."""
    return acc.config.local and entry is not None and not by_agent(entry["_frontmatter"])


def _lines(text: str) -> list[str]:
    """`text`'s lines, each with its end as it is (`\\n`, `\\r\\n`, or none for a last line without one)."""
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def _parts(text: str) -> tuple[dict | None, list[str], list[str]]:
    """A note's properties (None: no frontmatter that reads, whose lines are text like the rest), the lines between its
    `---` lines, and its lines after them (`_lines`)."""
    text = text.removeprefix("﻿")
    fm, _, parsed = vault.frontmatter(text)
    first, sep, rest = text.partition("\n")
    end = vault.FRONTMATTER_END.search(rest) if parsed and sep and first.rstrip("\r") == "---" else None
    if end is None:
        return None, [], _lines(text)
    return fm, _lines(rest[:end.start()]), _lines(rest[end.end():].removeprefix("\n"))


def _closing(lines: list[str]) -> int:
    """Where the sections an agent adds to begin: the first `### Related to`, `### Tags` or `### Source(s)` heading
    that only such headings follow to the note's end; `len(lines)` when it doesn't end with them. Fenced code holds no
    heading; a setext heading (text over a line of = or -) is never one of them."""
    start, fence, prev = len(lines), None, ""
    for i, line in enumerate(lines):
        line = line.rstrip("\r\n")
        stripped = line.lstrip()
        if fence:
            fence = None if stripped.startswith(fence) else fence
        elif stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
        elif m := lint.HEADING.match(line):
            start = min(start, i) if len(m[1]) == 3 and m[2].strip().casefold() in CLOSING else len(lines)
        elif lint.SETEXT.match(line) and prev.strip():
            start = len(lines)
        prev = line
    return start


def _said(line: str) -> str:
    """A line in a refusal: without its end, cut short, and as UTF-8 text, whatever bytes a note has."""
    text = line.rstrip("\r\n").encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return json.dumps(clip(text, QUOTED), ensure_ascii=False)


def _same(old: str, new: str, last: bool) -> bool:
    """Whether `new` is the line `old` was: the same characters and the same end. A last line without one may get one,
    as an addition after it needs."""
    return new == old or (last and not old.endswith("\n") and new in (old + "\n", old + "\r\n"))


KEY = re.compile(r"^([^\s#:][^:]*):")  # a top-level property's line, its key
# A line that starts a block of its own after a paragraph, never joining it: a heading, a bullet, a list from 1, a quote, a
# fence. Anything else after a line of text is that text's paragraph (or its list item's) going on.
OWN_BLOCK = re.compile(r"^ {0,3}(?:#{1,6}(?:[ \t]|$)|[-*+][ \t]|1[.)][ \t]|>|```|~~~)")


def _blank(value) -> bool:
    return value in (None, "", [], {})


def _value(value) -> str:
    """A property's value as compared: its type too, so `true` isn't `1`, nor `1` `1.0`."""
    return json.dumps(value, sort_keys=True, default=str)


def _properties(had: dict, old: list[str], has: dict, new: list[str]) -> str | None:
    """Why the frontmatter `new` (its lines; `has` as it reads) isn't `old` (`had`) with only properties added, or None.
    Each line of `old` is still there, byte for byte and in order, its comments too, but the `updated:` line, and the line
    of a property with no value, which may get one. New lines may go anywhere, so long as every property keeps its value."""
    at = 0
    for line in old:
        key = m[1].strip() if (m := KEY.match(line)) else None
        free = key == "updated" or (key is not None and _blank(had.get(key)) and not line[m.end():].strip())
        while at < len(new) and new[at] != line and not (free and (n := KEY.match(new[at])) and n[1].strip() == key):
            at += 1
        if at == len(new):
            return f"its frontmatter's line {_said(line)} would change or go: keep each as it is (updated may change, a property with no value may get one, and new ones may be added)"
        at += 1
    for key, value in had.items():
        if key not in has:
            return f"its property {key} would go: keep it"
        if key != "updated" and not _blank(value) and _value(has[key]) != _value(value):
            return f"its property {key} would change: keep its value as it is, and add a new property instead"
    return None


def _renders(new: list[str], mine: list[bool], k: int) -> str | None:
    """Why the lines added to your note (`new` where `mine` is False) would change how your text reads, or None. The
    first line added after your text (the lines before the sections it ends with, `k`) is blank, or starts a block of
    its own (`OWN_BLOCK`: a log's heading, an index's bullet; a quote not after a quote or callout of yours), so nothing
    added joins your last paragraph; no line of = or - goes right under a line of yours, which would make it a heading; and a block
    added above a line of yours closes every fence and HTML comment it opens, which would hide what follows."""
    quoted = new[k - 1].lstrip().startswith(">") and new[k].lstrip().startswith(">") if 0 < k < len(new) else False  # his quote goes on
    if 0 < k < len(new) and not mine[k] and new[k - 1].strip() and new[k].strip() and (quoted or not OWN_BLOCK.match(new[k])):  # new[:k] is yours
        return "what you add after their text would join its last paragraph: leave a blank line between their text and yours"
    run: list[str] = []
    for j, line in enumerate(new):
        if mine[j]:
            text = "".join(run)
            if run and (sum(r.lstrip().startswith(("```", "~~~")) for r in run) % 2 or text.rfind("<!--") > text.rfind("-->")):
                return f"what you add above their line {_said(line)} opens a fence or an HTML comment it doesn't close, which would hide their text"
            run = []
        else:
            if j and mine[j - 1] and new[j - 1].strip() and lint.SETEXT.match(line.rstrip("\r\n")):
                return f"a line of = or - right under their line {_said(new[j - 1])} would make it a heading: leave a blank line first"
            run.append(line)
    return None


def only_adds(before: str, after: str) -> str | None:
    """Why `after` isn't `before` with only what an agent may add to your note, or None. Its frontmatter keeps every line
    and value (`_properties`). Every line after it is still there, as it was, its end too, and in order. New lines come
    only at its end, or in the closing sections it ends with (`_closing`), or right above them: the lines before those
    are `after`'s first lines, as they were, and those are in what follows them, in order. What's added leaves your text
    reading as it did (`_renders`). A note may get properties when it has none; a frontmatter that doesn't read is
    text like the rest."""
    had, head, old = _parts(before)
    has, top, new = _parts(after)
    if had is not None and has is None:
        return "its frontmatter would no longer read as YAML: keep its --- lines and its properties as they are"
    if had is not None and (why := _properties(had, head, has, top)) is not None:
        return why
    k, last = _closing(old), len(old) - 1

    def wrong(line: str, there: str | None, moved: str) -> str:
        if there is not None and there.rstrip("\r\n") == line.rstrip("\r\n"):
            crlf = " (its lines end with \\r\\n, so each line break you send must too)" if line.endswith("\r\n") else ""
            return f"their line {_said(line)} would end otherwise: keep each line's end as it is{crlf}"
        return f"their line {_said(line)} would {moved}"

    for i in range(k):
        if i >= len(new) or not _same(old[i], new[i], i == last):
            if any(_same(old[i], n, i == last) for n in new[i + 1:]):
                return f"a line would come before {_said(old[i])}, inside their text: add it at the end"
            return wrong(old[i], new[i] if i < len(new) else None, "change or go")
    mine, at = [True] * k + [False] * (len(new) - k), k
    for i in range(k, len(old)):
        was = at
        while at < len(new) and not _same(old[i], new[at], i == last):
            at += 1
        if at == len(new):
            return wrong(old[i], next((n for n in new[was:] if n.rstrip("\r\n") == old[i].rstrip("\r\n")), None), "change, go or move")
        mine[at] = True
        at += 1
    return _renders(new, mine, k)


def agents_change(old: bytes, new: bytes) -> None:
    """An agent's replace or append of a note in a base kept in loam, checked by the vault kind under the vault's lock
    against the bytes it would commit (`land_locked`): the mark stays as it was (`403 written_by`), and to a note without
    it, only additions (`only_adds`, `403 add_only`). Its text as bytes, so a note that isn't UTF-8 is checked too."""
    before, after = old.decode("utf-8", "surrogateescape"), new.decode("utf-8", "surrogateescape")
    was = by_agent(vault.frontmatter(before)[0])
    if was != by_agent(vault.frontmatter(after)[0]):
        raise ApiError(403, "written_by", MARK)
    if not was and (why := only_adds(before, after)) is not None:
        raise ApiError(403, "add_only", ADD_ONLY.format(why=why))


def with_mark(text: str) -> str:
    """An agent's new note in a base kept in loam with `written_by: agent` among its properties: a line at the end of
    its frontmatter, or a frontmatter of its own for a note with none. `422 written_by` when it names another writer, or
    its frontmatter doesn't read, with the line or without: a block of `key: value` lines always takes it."""
    fm, _, parsed = vault.frontmatter(text)
    if by_agent(fm):
        return text
    if WRITTEN_BY in fm:
        raise ApiError(422, "written_by", "loam sets written_by on the notes agents write: leave it out. Nothing was written")
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    first, sep, rest = text.removeprefix(bom).partition("\n")
    if first.rstrip("\r") != "---" or not sep:
        return f"{bom}---\n{WRITTEN_BY}: agent\n---\n{text.removeprefix(bom)}"
    end = vault.FRONTMATTER_END.search(rest) if parsed else None
    out = None if end is None else f"{bom}{first}\n{rest[:end.start()]}{WRITTEN_BY}: agent{'\r' if first.endswith('\r') else ''}\n{rest[end.start():]}"
    now, _, read = vault.frontmatter(out or "")
    if out is None or not read or not by_agent(now) or {k: v for k, v in now.items() if k != WRITTEN_BY} != fm:
        raise ApiError(422, "written_by", "This note's frontmatter doesn't read as YAML, so loam can't mark it as an agent's: write it as"
                                          " --- lines around key: value lines. Nothing was written")
    return out


def _not_generated(acc: Access, path: str) -> None:
    """The one check of an agent's write (write_note, append_note, edit_note) to an index the vault generates:
    `403 generated`, before anything else is read. Yours lands, and the next render puts the index back as its notes say;
    loam's own render writes through land_locked, never a route, so this never stops it. The path as the kind writes it
    (trimmed, NFC: vault.clean_path), so a trailing space can't make a second index."""
    try:
        path = vault.clean_path(path)
    except ValueError:  # no path the kind writes ("", " /x.md"): it refuses it (422), as it always has
        return
    if not acc.owner and lint.named_index(path, acc.config.generated_index_paths):
        raise ApiError(403, "generated", GENERATED)


# What an agent's write_note of a longer note answers: what a page left out is never replaced.
PAGED_WRITE = ("This note is longer than one page of get_note, so write_note won't replace it: a note written from one page"
               " would lose the rest. Change it with edit_note, sending only the parts that change (append_note adds at its end)")


def _whole_page(conn: sqlite3.Connection, request: Request, acc: Access, path: str, etag: str) -> None:
    """An agent replaces a note only when get_note gives it whole in one page, the first page as the agent reads
    it, and changes a longer one with edits: a note written back from one page loses the others, and nothing else tells
    a body built from a page from one built from them all. `422 paged` otherwise. Not for a stale etag, which the write
    answers `412` (the version the agent read may have been one page); not for your session, whose editor has the note
    whole.
    staff-engineer: refused outright, with no argument to say "I read every page": a model sets such a flag as readily
    as it forgets a page, and edit_note can make any change write_note can, its `old` the proof of what it read."""
    entry = index(conn, acc).get(path)
    if entry is None or entry["etag"] != etag:  # gone, or stale: the write answers that
        return
    with reading():
        now = note_json(conn, request, acc, _repo(request, acc), path)
    if paged(now, 0)["next_offset"] is not None:
        raise ApiError(422, "paged", PAGED_WRITE)


def _lint(conn: sqlite3.Connection, acc: Access, path: str, text: str) -> tuple[list[dict] | None, JSONResponse | None]:
    """(the problems, the refusal): an agent's note where the vault lints, and one of its named indexes is a hub,
    never a typed note: its problems, and `422 lint` for a note whose frontmatter is missing or doesn't read.
    (None, None) for any other note, and for yours."""
    if acc.owner or not lint.typed(path, acc.config.lint_paths, acc.config.index_paths):
        return None, None
    found = linted(conn, acc, path, text)
    if any(p["rule"] == "frontmatter" for p in found):
        return found, JSONResponse({"error": {"code": "lint", "message": found[0]["message"]}, "lint": found}, status_code=422)
    return found, None


def _written(conn: sqlite3.Connection, request: Request, acc: Access, written: core.Written, found: list[dict] | None) -> dict:
    """A write's answer: to an agent a receipt, to your session the note; with `lint` where it was linted."""
    linted = {"lint": found} if found is not None else {}
    if not _ui(request):
        return receipt(request, conn, acc, written) | linted
    with reading():
        return note_json(conn, request, acc, _repo(request, acc), written.remote_key) | linted


class LintIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Annotated[str, Field(min_length=1, max_length=1000), AfterValidator(_path)]
    body: Annotated[str, Field(max_length=BODY_MAX)]


@router.post("/vaults/{vault_id}/lint")
def post_lint(conn: Conn, request: Request, vault_id: int, body: LintIn) -> dict:
    """What's wrong with a note's text, were it at `path` (loam.lint): `{"problems": [{"rule", "message"}]}`, checked
    against the vault's notes as the caller sees them. Writes nothing."""
    acc = access(conn, request, vault_id)
    return {"problems": linted(conn, acc, body.path, body.body)}


@router.patch("/vaults/{vault_id}/notes/{path:path}")
def patch_note(conn: Conn, request: Request, vault_id: int, path: NotePath, body: NotePatch):
    """`append`: add text at the note's end (the one write an append-only note takes). `edits` with `etag`: parts of
    the note replaced (`_edit`). `rename`: yours alone, a new path, every wikilink to it rewritten across the vault in the
    same commit."""
    if sum(x is not None for x in (body.append, body.rename, body.edits)) != 1:
        raise Invalid("Give append, edits or rename, one of them")
    if (body.etag is None) != (body.edits is None):
        raise Invalid("etag: edits take the etag you read, and only edits take one")
    acc = access(conn, request, vault_id, "write")
    check_level(conn, acc, path, get_principal(request), getattr(request.state, "in_run", None))
    _not_generated(acc, path)
    if body.rename is not None and not acc.owner:
        raise ApiError(403, "owner_only", "Only your owner renames notes")
    saw(conn, request, acc, [path])  # an edit's refusals say what the note has: read first
    repo = _repo(request, acc)
    entry = index(conn, acc, repo).get(path) if shown(acc, path) else None
    if entry is None:
        raise NotFound("No such note")
    then = note_reading.recording(conn, request, acc.id, body.from_reading)  # checked before anything is written
    if body.edits is not None:
        return _edit(conn, request, acc, path, entry, [(e.old, e.new) for e in body.edits], body.etag, then)
    if body.rename is not None:
        if not shown(acc, body.rename):
            raise Invalid("That path is hidden from everyone: git's, Obsidian's and the agents' folders")
        op, action = core.WriteOp("update", path, entry["etag"], {"rename": body.rename}), None
    else:  # added by the kind to what the note has then, so it never goes stale
        op, action = core.WriteOp("update", path, None, {"append": body.append}), "append"
    try:
        written = _land(request, conn, acc, op, action, then)
    except _Refusal as exc:
        return _refused(conn, request, acc, exc)
    return _written(conn, request, acc, written, None)


def _edit(conn: sqlite3.Connection, request: Request, acc: Access, path: str, entry: dict, edits: list[tuple[str, str]], etag: str,
          then: Callable[[core.Written], None] | None = None):
    """edit_note: the edits applied to the note as it is at `etag` (`applied`), then written as `put_note` replaces
    a note, with the same rules, lint and answer: one commit, `Update <path>`, at that etag, which the kind checks under
    the vault's lock, so an edit racing another write either lands on the version it was made against or is `412`, never
    applied to the other's text. Its audit is an `update`: what it commits is one.
    The frontmatter is text like the rest, so `updated` and `sources` change by an edit too; an edit mustn't break one
    that read (`lint.header`): 422 `frontmatter`, for any note, linted or not, since a frontmatter edited blind (only the
    part sent) is the likeliest to lose a `---` or an indent."""
    if vault.under(path, tuple(acc.config.append_only_paths)):
        raise ApiError(403, "append_only", APPEND_ONLY)
    if entry["etag"] != etag:  # stale: and never read at an etag this note doesn't have, the blob of a note the caller can't see
        return _refused(conn, request, acc, _Refusal(412, "stale", STALE, path))
    with reading():
        repo = _repo(request, acc)
        if repo.sizes([etag]).get(etag, 0) > vault.NOTE_MAX:
            raise ApiError(422, "refused", f"{path} is larger than loam reads whole ({vault.NOTE_MAX // (1024 * 1024)} MB): change it in Obsidian")
        raw = repo.blob(etag)
    try:
        before = raw.decode("utf-8")
    except UnicodeDecodeError:  # its text as get_note shows it isn't its bytes: an edit by that text would change others
        raise ApiError(422, "not_utf8", "This note isn't UTF-8 text, so it can't be edited by its text; append_note still adds to it") from None
    after = applied(before, edits)
    if len(after) > BODY_MAX:
        raise Invalid(f"edits: the note would be over {BODY_MAX:,} characters")
    _keeps_marker(request, acc, path, etag, after)
    if lint.header(before) is None and (problem := lint.header(after)) is not None:
        raise ApiError(422, "frontmatter", f"Nothing was changed: the edits would break the note's frontmatter ({problem}). Keep its --- lines"
                                           " as they are, and the YAML between them valid")
    found, refusal = _lint(conn, acc, path, after)
    if refusal is not None:
        return refusal
    try:
        written = _land(request, conn, acc, core.WriteOp("update", path, etag, {"body": after}), "update", then)
    except _Refusal as exc:
        return _refused(conn, request, acc, exc)
    return _written(conn, request, acc, written, found)


QUOTED = 80  # bytes of an edit's old a refusal quotes, as JSON


# A range of a note's text as the page counts it (a passage's), in UTF-16 code units: CodeMirror's and a browser
# string's. Python's own indices count code points, which differ past the Basic Multilingual Plane (an emoji is two code
# units and one code point), so a range is only ever applied through UTF-16.


def len16(text: str) -> int:
    """`text`'s length in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def slice16(text: str, start: int, end: int) -> str | None:
    """`text`'s [start, end) in UTF-16 code units; None for a range past its end, or one that cuts a character in two."""
    units = text.encode("utf-16-le")
    if not 0 <= start <= end <= len(units) // 2:
        return None
    try:
        return units[2 * start:2 * end].decode("utf-16-le")
    except UnicodeDecodeError:  # half of a surrogate pair
        return None


def splice16(text: str, start: int, end: int, new: str) -> str:
    """`text` with its [start, end) in UTF-16 code units replaced by `new`: only a range `slice16` reads, else ValueError
    (past the end, or cutting a character in two)."""
    if slice16(text, start, end) is None:
        raise ValueError(f"[{start}, {end}) isn't a range of this text in UTF-16 code units")
    units = text.encode("utf-16-le")
    return (units[:2 * start] + new.encode("utf-16-le") + units[2 * end:]).decode("utf-16-le")


def applied(text: str, edits: list[tuple[str, str]]) -> str:
    """The text with each edit's old replaced by its new: each old where it is in `text`, which must have it
    exactly once, and no two of them overlapping, so their order doesn't matter and none applies to another's new. Any
    that doesn't apply: `422 edit`, naming each by its place in the list, why and what to do, with the start of its old,
    and nothing applied. The message fits an error (ERROR_MAX) however many fail and however long their old: a list
    too long for it is cut, its count first."""
    spans, wrong, bad, crlf_note = [], [], set(), "\r\n" in text
    for i, (old, new) in enumerate(edits):
        at, said = text.find(old), json.dumps(clip(old, QUOTED), ensure_ascii=False)
        if at < 0:
            bad.add(i)
            crlf = (" (the note's lines end with \\r\\n, so each line break in old must too)"
                    if crlf_note and re.search(r"(?<!\r)\n", old) else "")
            wrong.append(f"edits[{i}]: its old, {said}, isn't in the note{crlf}: copy it exactly from the note as you read it at this etag,"
                         " spaces, line breaks and markup included")
        elif text.find(old, at + 1) >= 0:
            bad.add(i)
            wrong.append(f"edits[{i}]: its old, {said}, is in the note {max(2, text.count(old))} times: add the text before or after it,"
                         " as the note has it, until it's there once")
        else:
            spans.append((at, at + len(old), i, new))
    spans.sort()
    reach = None  # (end, index) of the edit reaching furthest so far: each overlaps it, if it overlaps any before it
    for start, end, j, _ in spans:
        if reach is not None and start < reach[0]:
            i = reach[1]
            bad |= {i, j}
            wrong.append(f"edits[{min(i, j)}] and edits[{max(i, j)}] change overlapping text: make them one edit")
        if reach is None or end > reach[0]:
            reach = (end, j)
    if wrong:
        message = f"Nothing was changed: {len(bad)} of the {len(edits)} edits can't apply. " + "; ".join(wrong) + "."
        raise ApiError(422, "edit", clip(message, ERROR_MAX - 200))
    out, end = [], 0
    for start, stop, _, new in spans:
        out += [text[end:start], new]
        end = stop
    return "".join(out) + text[end:]


@owner_router.delete("/vaults/{vault_id}/notes/{path:path}", status_code=204)
def delete_note(conn: Conn, request: Request, vault_id: int, path: NotePath, etag: Annotated[str | None, Query(pattern=r"^[0-9a-f]{40}$")] = None):
    """Yours alone: the note goes in one commit. `etag`: only if it's still the one you saw."""
    acc = access(conn, request, vault_id, "write")
    entry = index(conn, acc, _repo(request, acc)).get(path) if shown(acc, path) else None
    if entry is None:
        raise NotFound("No such note")
    try:
        _land(request, conn, acc, core.WriteOp("delete", path, etag or entry["etag"]), None)
    except _Refusal as exc:
        return _refused(conn, request, acc, exc)
    return Response(status_code=204)


@router.get("/vaults/{vault_id}/files/{path:path}")
def get_file(conn: Conn, request: Request, vault_id: int, path: NotePath) -> Response:
    """A file a note embeds (an image under Attachments/), read-only: images shown in place, anything else a download."""
    acc = access(conn, request, vault_id)
    with reading():
        return _file(request, acc, path)


def _attachment(path: str) -> bool:
    return vault.nfc(path).casefold().startswith(ATTACHMENTS) and not path.endswith(".md")


def _file(request: Request, acc: Access, path: str) -> Response:
    repo = _repo(request, acc)
    sha = repo.tree([path]).get(path) if shown(acc, path) and _attachment(path) else None
    if sha is None:
        raise NotFound("No such file")
    if repo.sizes([sha])[sha] > FILE_MAX:
        raise ApiError(413, "too_large", "This file is larger than loam serves from a vault")
    suffix = vault.PurePosixPath(path).suffix.lower()
    headers = {"X-Content-Type-Options": "nosniff"}  # and loam's CSP (loam.auth): no script runs, even from a file opened directly
    if suffix in INLINE:
        return Response(repo.blob(sha), media_type=INLINE[suffix], headers=headers)
    return Response(repo.blob(sha), media_type="application/octet-stream", headers=headers | download(vault.PurePosixPath(path).name))


def download(name: str) -> dict[str, str]:
    """The header that makes a response a download named `name`."""
    plain = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name)  # headers are Latin-1: the name itself goes as UTF-8
    return {"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"}


@owner_router.get("/vaults/{vault_id}/files")
def get_files(conn: Conn, request: Request, vault_id: int) -> dict:
    """The files the vault's notes may embed (under Attachments/), by path: what `![[` completes in the editor."""
    acc = access(conn, request, vault_id)
    with reading():
        files = sorted(p for p in _repo(request, acc).tree() if _attachment(p) and shown(acc, p))
    return {"files": files[:FILES_MAX], "total": len(files)}


def image_type(data: bytes) -> str | None:
    """The suffix an image's bytes say it is, of those shown in place; None for anything else, whatever it's called."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return ".avif"
    return None


async def _capped(request: Request) -> AsyncIterator[bytes]:
    """The request body, stopped with 413 as soon as it's longer than an image may be."""
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > IMAGE_MAX + FORM_SLACK:
            raise ApiError(413, "too_large", f"An image can be at most {IMAGE_MAX // (1024 * 1024)} MB")
        yield chunk


UPLOAD = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["file"], "properties": {"file": {"type": "string", "format": "binary"}}}}}}}


@owner_router.post("/vaults/{vault_id}/files", status_code=201, openapi_extra=UPLOAD)
async def post_file(conn: Conn, request: Request, vault_id: int) -> dict:
    """An image pasted into a note, multipart/form-data in `file`: committed to the vault's Attachments/ as
    `Pasted image <UTC time>.<its type>` (Obsidian's name for one), a name no file there has, and pushed at once.
    Returns its path, for the note's `![[…]]`."""
    if int(request.headers.get("content-length") or 0) > IMAGE_MAX + FORM_SLACK:
        raise ApiError(413, "too_large", f"An image can be at most {IMAGE_MAX // (1024 * 1024)} MB")
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise Invalid("send the image as multipart/form-data, in a field named file")
    acc = await run_in_threadpool(access, conn, request, vault_id, "write")
    try:
        form = await MultiPartParser(request.headers, _capped(request), max_files=1, max_fields=1).parse()
    except MultiPartException as exc:
        raise Invalid(f"file: {exc.message}") from None
    try:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise Invalid("file: send the image in a field named file")
        data = await upload.read()
    finally:
        await form.close()
    suffix = image_type(data)
    if suffix is None:
        raise Invalid("file: only a PNG, JPEG, GIF, WebP or AVIF image")
    return await run_in_threadpool(_paste, request, conn, acc, data, suffix)


def _paste(request: Request, conn: sqlite3.Connection, acc: Access, data: bytes, suffix: str) -> dict:
    with reading():
        tree = _repo(request, acc).tree()
    folder = next((p.split("/", 1)[0] for p in tree if "/" in p and p.split("/", 1)[0].casefold() == ATTACHMENTS.rstrip("/")), "Attachments")
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    for n in range(20):
        path = f"{folder}/Pasted image {stamp}{f' {n}' if n else ''}{suffix}"
        if path in tree or vault.case_twin(path, tree):
            continue
        try:
            written = _land(request, conn, acc, core.WriteOp("create", fields={"path": path, "data": data}), None)
        except _Refusal:  # a file of that name came meanwhile: the next name
            continue
        return {"path": written.remote_key}
    raise ApiError(409, "exists", "Couldn't find a free name for the image; try again")


@router.get("/vaults/{vault_id}/changes/{sha}/diff")
def get_diff(conn: Conn, request: Request, vault_id: int, sha: Annotated[str, RoutePath(pattern=r"^[0-9a-f]{40}$")],
             path: Annotated[str, Query(min_length=1, max_length=1000), AfterValidator(_path)]) -> dict:
    """What one commit on the vault's branch changed in one file the caller may see: a unified diff against the commit
    before it, at most 200,000 characters (`truncated`)."""
    acc = access(conn, request, vault_id)
    servable = path.endswith(".md") or vault.nfc(path).casefold().startswith(ATTACHMENTS)  # notes and what they embed, as /notes and /files
    with reading():
        repo = _repo(request, acc)
        if not shown(acc, path) or not servable or not repo.has(sha) or not repo.ancestor(sha, "HEAD"):
            raise NotFound("No such change")
        # Only a file this commit changed, by its exact name: git would read a folder as all that's in it, hidden or not.
        parent = repo.git("rev-parse", "-q", "--verify", f"{sha}^1^{{commit}}", check=False).stdout.decode().strip() or None
        if path not in repo.changed([(sha, parent)])[sha]:
            raise NotFound("No such change")
        sides = []
        for at in filter(None, (sha, parent)):  # a file at that name on both sides, never a folder of that name (a.md/ …)
            found = repo.tree([path], at=at)
            if set(found) - {path}:
                raise NotFound("No such change")
            sides += [found[path]] if path in found else []
        # either side #private (a note marked then, or one the last sync hasn't listed yet) is as a #private note
        # is now: not there below `private`, else read at it.
        if path.endswith(".md") and any(_blob_marked(repo, s, size) for s, size in repo.sizes(sides).items()):
            if not acc.sees_private:
                raise NotFound("No such change")
            acc = replace(acc, marked=acc.marked | {path})
        saw(conn, request, acc, [path])
        text, cut = repo.diff(sha, path, DIFF_MAX)
    return {"sha": sha, "path": path, "diff": text, "truncated": cut}


@router.get("/vaults/{vault_id}/changes")
def get_changes(conn: Conn, request: Request, vault_id: int, since: Annotated[str | None, Query(pattern=r"^[0-9a-f]{7,40}$")] = None,
                limit: Annotated[int, Query(ge=1, le=CHANGES_MAX)] = 50) -> dict:
    """The vault's commits, each with when, by whom (you, an agent with its run, or someone else) and the notes and
    files it changed that the caller may see. After `since`: the oldest `limit` first, `more` when there are others, and
    `cursor` the `since` of the next page (a commit of only what the caller can't see is passed over, never ends a page
    early). Without: the newest, newest first, `cursor` the head. To an agent, a page holds as many commits as fit
    the answer budget, each with its first LINKS_SHOWN paths and `paths_total`."""
    acc = access(conn, request, vault_id)
    with reading():
        return _changes(conn, request, acc, since, limit)


def _changes(conn: sqlite3.Connection, request: Request, acc: Access, since: str | None, limit: int) -> dict:
    repo = _repo(request, acc)
    at = repo.head()  # once: a commit landing meanwhile is on the next page, never between this page and its cursor
    if since and not (repo.has(since) and repo.ancestor(since, at)):
        raise Invalid("since: no such commit in this vault's history (rewritten? start again without since)")
    names, ui = agents.names(conn), _ui(request)
    commits, more = repo.history(since, at, limit)
    shown = [(c["sha"], j if ui else j | {"paths": j["paths"][:LINKS_SHOWN], "paths_total": len(j["paths"])})
             for c in commits if (j := change_json(conn, acc, c, names)) is not None]
    # A page ends at a commit of its own, or after the last one this page read: a commit passed over never ends it early.
    found = fill(shown, 0, len(shown), lambda page, after: {
        "changes": [j for _, j in page], "head": at, "more": more or after is not None,
        "cursor": (page[-1][0] if after is not None else commits[-1]["sha"] if commits else since) if since else at}, None if ui else ANSWER_MAX)
    saw(conn, request, acc, (p for j in found["changes"] for p in j["paths"]))
    return found


def change_json(conn: sqlite3.Connection, acc: Access, c: dict, names: dict[int, str]) -> dict | None:
    """A commit as the caller may see it: when, by whom (you, an agent with its run, or someone else) and what it changed
    that the caller may see; None for a commit of only what it may not. The vault's changes, and Knowledge's changelog."""
    paths = [p for p in c["paths"] if listed(acc, p)]
    if c["paths"] and not paths:
        return None
    made = conn.execute(f"SELECT agent_id, run_id FROM note_log WHERE vault_id = ? AND commit_sha = ? AND agent_id > {agents.OWNER_ID} ORDER BY id LIMIT 1",
                        (acc.id, c["sha"])).fetchone()
    return {"sha": c["sha"], "at": store.now_iso(c["at"]), "author": c["author"], "provenance": provenance(acc, (c["author"], c["email"], c["at"])),
            "agent": names[made["agent_id"]] if made else None, "run_id": made["run_id"] if made else None,
            # a message names its paths ("Rename <hidden> → …"): kept from a caller that doesn't see them all
            "message": c["message"] if len(paths) == len(c["paths"]) else None, "paths": paths}


def created(conn: sqlite3.Connection, run_id: int, vault_id: int, path: str) -> bool:
    """Whether a run made this note (its audit's `create`) rather than changing one that was there: what the ingest's
    receipt and changelog call added or updated, for a ledger row from before they had sentences too."""
    return conn.execute("SELECT 1 FROM note_log WHERE run_id = ? AND vault_id = ? AND path = ? AND action = 'create' LIMIT 1",
                        (run_id, vault_id, path)).fetchone() is not None



def changed(conn: sqlite3.Connection, principal: int, vault_ids: list[int], start: str, end: str) -> list[dict]:
    """The notes whose last commit is in [start, end) (UTC ISO), added or changed, in these vaults, newest first: the
    daily briefing's note updates. Only what the caller may read, as on every route here: for an agent a vault it
    has a grant on, switched on; a vault it may not read is passed over, never named. Never a note under one of the
    vault's hidden paths, yours too (`hidden`): it's never an agent's, and these are what an agent briefs you from. Each
    with its vault, path, title, `summary:` (else the start of its body, as its item keeps it) and when it changed."""
    out = []
    owner = principal == agents.OWNER_ID
    sees = sees_private(conn, principal)
    for vault_id in dict.fromkeys(vault_ids):
        row = agents.vault(conn, vault_id)
        level = (agents.vault_ceiling(row) if owner else agents.vault_level(conn, principal, vault_id)) if row and row["enabled"] else None
        source = next((s for s in store.list_sources(conn, vault_id) if s["remote_id"] == vault.SOURCE_ID), None) if level else None
        if source is None:
            continue
        acc = Access(row, vault.VaultConfig.model_validate(json.loads(row["config_json"])), level, owner, source)
        withheld = frozenset() if sees else marked_paths(conn, vault_id)  # a #private note only to who reads private
        for r in conn.execute("SELECT remote_key, title, starts_at, data_json FROM item WHERE source_id = ? AND item_type = 'note'"
                              " AND starts_at >= ? AND starts_at < ?", (source["id"], start, end)):
            if not hidden(acc, r["remote_key"]) and r["remote_key"] not in withheld:
                data = json.loads(r["data_json"])
                out.append({"vault_id": vault_id, "vault": row["name"], "path": r["remote_key"], "title": r["title"],
                            "summary": _summary((data.get("frontmatter") or {}).get("summary")) or data.get("excerpt") or None,
                            "changed_at": r["starts_at"]})
    return sorted(out, key=lambda n: (n["changed_at"], n["vault_id"], n["path"]), reverse=True)
