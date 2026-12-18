"""Organise my notes (#94, ADR 0019's amendment 2026-12-18 "Organise my notes"): the notes you wrote in the base kept
in loam before it was intelligent get a place in its wiki, as its starting point. The curator proposes, you decide, loam
moves. Never rewritten: a note moves, and gets the properties the index needs that it lacks.

- **The ask** (`ask`): right after Make it intelligent's press (loam.knowledge_setup), and again from the Notes page
  while no proposal came, loam gives the base's curator (the agent of the job that files it) a one-off task, and offers
  it the notes there now, each by its path and blob (note_organise_place). Never offered (`offerable`): what's never new
  material there (ingest._material: AGENTS.md, the index, an agent's note, a meeting loam filed), a #private note, a note
  in a hidden or append-only path, an empty one, one too large to read whole, or with conflict markers.
- **The proposal** comes through two tools of the curator's (/api/v1, the notes scope, then its grant on the vault):
  `organise_inputs` (GET) gives the notes not placed yet, as it may read them, a page at a time: path, blob, title, the
  folder it's in, tags and the first lines loam keeps; `propose_places` (POST) answers a folder (FOLDERS) and a one-line
  summary for each, by the blob it read: one changed since isn't kept, and is said. Only the agent asked answers, and
  it moves nothing. The proposal is ready once every note still offered has a place (`_live`), and your Inbox says so
  (`_tell`).
- **The preview** (GET, yours) is the plan Organise would carry out (`plan`): each note into its folder inside the
  curator's folder (the base's first `lint_paths`), by its own name, with what agents added to it since (the curator
  working through your notes, #95). Left out, and listed: a note you changed, or gone, since the proposal, #private since, whose properties don't read, or whose name a note there has, or another proposed there
  before it by path (no two notes land on one path). It says how many #private notes were never offered, and how many
  notes have links that spell out a folder, which loam updates.
- **Organise my notes** (POST, yours): the plan, less the notes you unticked, as one commit through the vault's batch
  write (vault.Vault._batch: the vault's run lock, the head the plan was made on checked again under it, all or nothing).
  Each note keeps its name and gets only the properties the index needs that it lacks (`with_properties`: title, type,
  created, updated, summary); its text after them is as it was, but for links that spell out a folder (vault.relinked).
  The commit's message lists the moves (vault.Repo.moves), so each note keeps its own dates (vault.Repo.committed), and
  Put back reads them from git.
- **Put them back** (POST, yours): those moves reversed, as one commit the same way: each note back where it was, with
  what you changed since and the properties it got. One moved or deleted since, or whose old place is taken, stays, and
  is listed.
- **Neither makes a note new material** (#92): each note either moves or rewrites is a note_log row of yours from its
  old path and blob to its new (`path_before`), so loam.ingest `_dealt` takes it as the version it was; written before
  the commit, so loam stopping after it changes nothing, and the commit itself found then by its message (`_landed`).
"""

import json
import sqlite3
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from loam import agents, db, goals, inbox, ingest, notes, unplanned
from loam.errors import NotFound
from loam.http import ANSWER_MAX, ApiError, fill, get_db, get_principal
from loam.integrations import core, store, vault

# The wiki's folders (loam/defaults/curator/AGENTS.md), inside the curator's folder, and the type each note there has.
FOLDERS = {"Concepts": "concept", "People": "person", "Sources": "source", "Journal": "journal", "Notes": "note"}
PLACES_MAX = 200  # places in one propose_places
CHANGED_SHOWN = 20  # paths of notes changed since, in its answer: changed_total counts them all
TASK_TITLE = "Propose places for your owner's notes"
INBOX = ingest.FOLLOWUPS  # your Inbox's entry that the proposal is ready comes from your notes, as a follow-up does; by the ask (`_key`)
READY = "The places for your notes are ready: look at them on the Notes page"
TASK_NOTES = """Vault: {vault_id}

Your owner's notes from before the wiki get a place in it, as its starting point. You propose a place for each; your owner decides; loam moves them. You never move, rename or change a note for this.

1. `organise_inputs` with vault_id {vault_id}. It gives the notes still to place, as many as fit: each one's path, sha, title, the folder it's in now, its tags and its first lines. `pending` counts all that wait, these included.
2. For each, choose the folder it belongs in: Concepts (an idea, a mental model, an insight), People (a thinker or an author whose ideas it's about), Sources (an article, a book or a talk), Journal (a day or an event), or Notes for anything else. Write what it says in one line of your own words, without links.
3. `propose_places` with them, at most 200 a call, each with its path and sha as given. One that changed since you read it isn't kept: it comes again. Call `organise_inputs` again, until `pending` is 0.
4. Mark this task done (`update_goal` with `done_date` today), then `inbox_done` on its item. loam tells your owner the places are ready."""

router = APIRouter()  # /api/v1: the curator's
owner_router = APIRouter()  # /ui/api only: yours
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


# --- what's offered -----------------------------------------------------------------------------------------------------


def _current(conn: sqlite3.Connection, vault_id: int) -> sqlite3.Row | None:
    """The base's last ask: the one a proposal, Organise and Put back are about."""
    return conn.execute("SELECT * FROM note_organise WHERE vault_id = ? ORDER BY id DESC LIMIT 1", (vault_id,)).fetchone()


def _curator(conn: sqlite3.Connection, vault_id: int) -> sqlite3.Row | None:
    """The live agent whose job files the base's notes in it (Make it intelligent's), or None."""
    return conn.execute("SELECT a.* FROM ingest_job j JOIN agent a ON a.id = j.agent_id, json_each(j.sources_json) s"
                        " WHERE json_extract(s.value, '$.vault_id') = ? AND json_extract(s.value, '$.target_vault_id') = ?"
                        " AND a.deleted_at IS NULL ORDER BY j.id LIMIT 1", (vault_id, vault_id)).fetchone()


def _key(row: sqlite3.Row) -> str:
    """The ask's Inbox entry: its own, as an ask's id is never given twice, so a new ask's is never one you dismissed."""
    return f"organise:{row['vault_id']}/{row['id']}"  # a follow-up's starts with its vault's id: never one of these


def _items(conn: sqlite3.Connection, acc: notes.Access) -> dict[str, dict]:
    """What loam keeps of each note beyond its index entry: its first lines (`excerpt`), and whether it's too large to
    read whole."""
    return {r[0]: {"excerpt": r[1] or "", "too_large": bool(r[2])} for r in conn.execute(
        "SELECT remote_key, json_extract(data_json, '$.excerpt'), json_extract(data_json, '$.too_large') FROM item"
        " WHERE source_id = ? AND item_type = 'note'", (acc.source["id"],))}


def offerable(conn: sqlite3.Connection, acc: notes.Access) -> tuple[dict[str, dict], int]:
    """The notes of the base the curator is offered (the module's docstring), path → index entry, and how many #private
    notes are left out."""
    index, kept = notes.index(conn, acc), _items(conn, acc)
    filed = frozenset(r[0] for r in conn.execute("SELECT path FROM meeting_file WHERE vault_id = ?", (acc.id,)))
    out, private = {}, 0
    for path, entry in index.items():
        if entry.get("hidden") or not ingest._material(acc, path, entry, filed):
            continue
        if entry["private"]:
            private += 1
            continue
        item = kept.get(path, {})
        if item.get("too_large") or not item.get("excerpt") or entry["conflict"] or vault.under(path, tuple(acc.config.append_only_paths)):
            continue
        out[path] = entry
    return out, private


def ask(conn: sqlite3.Connection, vault_id: int, now: datetime) -> sqlite3.Row | None:
    """A new ask of the base's curator, in the caller's write: the notes offered, and its one-off task, today, which
    reaches it at once; None, and nothing made, when no note is to be offered. `409 no_curator` while no job files the
    base."""
    curator = _curator(conn, vault_id)
    if curator is None:
        raise ApiError(409, "no_curator", "No curator files these notes yet: make them intelligent first")
    acc = notes.access_for(conn, agents.OWNER_ID, vault_id)
    offered, _ = offerable(conn, acc)
    if not offered:
        return None
    if (before := _current(conn, vault_id)) is not None:  # a new ask: what the last one said goes
        unplanned.close(conn, INBOX, _key(before))
    title, text = TASK_TITLE, TASK_NOTES.format(vault_id=vault_id)
    goal, _ = goals.create(conn, {"title": title, "notes_md": text, "horizon": "day", "date": now.date(), "assignee_id": curator["id"]},
                           agents.OWNER_ID, now.date())
    inbox.goal_written(conn, agents.OWNER_ID, 0, goal, {"title": title, "notes": text}, curator["id"], now.tzinfo)
    oid = conn.execute("INSERT INTO note_organise (vault_id, agent_id, goal_id, asked_at) VALUES (?, ?, ?, ?)",
                       (vault_id, curator["id"], goal["id"], store.now_iso())).lastrowid
    conn.executemany("INSERT INTO note_organise_place (organise_id, path, blob) VALUES (?, ?, ?)",
                     [(oid, p, e["etag"]) for p, e in offered.items()])
    return conn.execute("SELECT * FROM note_organise WHERE id = ?", (oid,)).fetchone()


# --- the curator's two tools (/api/v1) ----------------------------------------------------------------------------------


def _asked(conn: sqlite3.Connection, request: Request, vault_id: int) -> tuple[notes.Access, sqlite3.Row]:
    """The caller's access to the base, and the ask it answers: only the agent asked, while you haven't organised. Any
    other: `404`, as for a job that isn't its own."""
    acc = notes.access(conn, request, vault_id)
    row = _row(conn, request, acc)
    if row is None or row["agent_id"] != get_principal(request) or row["commit_sha"] is not None or not acc.config.local:
        raise NotFound("No notes of this vault wait for a place from you")
    return acc, row


@router.get("/vaults/{vault_id}/organise/inputs")
def get_inputs(conn: Conn, request: Request, vault_id: int) -> dict:
    """The notes offered that have no place yet, as the caller may read them, a page to the answer budget: `{"pending",
    "folders", "notes": [{"path", "sha", "title", "folder", "tags", "text"}]}`."""
    acc, row = _asked(conn, request, vault_id)
    index, kept = notes.index(conn, acc), _items(conn, acc)
    waiting = [p for p, folder in _live(conn, acc, row) if folder is None and notes.listed(acc, p)]
    if not waiting:  # none left: the last one made #private, emptied or deleted since counts too
        _tell(conn, row)
    shown = [{"path": p, "sha": index[p]["etag"], "title": index[p]["title"], "folder": str(PurePosixPath(p).parent).removeprefix("."),
              "tags": index[p]["tags"], "text": kept.get(p, {}).get("excerpt", "")} for p in waiting]
    answer = fill(shown, 0, len(shown) or 1, lambda page, _: {"pending": len(shown), "folders": list(FOLDERS), "notes": list(page)}, ANSWER_MAX)
    notes.saw(conn, request, acc, [n["path"] for n in answer["notes"]])
    return answer


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Annotated[str, StringConstraints(min_length=1, max_length=vault.PATH_MAX)]
    sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    folder: Annotated[str, Field(json_schema_extra={"enum": list(FOLDERS)})]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=notes.SUMMARY_MAX)]

    @field_validator("folder")
    @classmethod
    def _folder(cls, value: str) -> str:
        if value not in FOLDERS:
            raise ValueError(f"a folder is one of {', '.join(FOLDERS)}")
        return value

    @field_validator("summary")
    @classmethod
    def _one_line(cls, value: str) -> str:
        """One line of text: whitespace as one space, and nothing that isn't printable, so it can't end a property or
        start another."""
        line = "".join(c for c in " ".join(value.split()) if c.isprintable())
        if not line:
            raise ValueError("a summary is one line of text")
        return line


class PlacesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    places: Annotated[list[Place], Field(min_length=1, max_length=PLACES_MAX)]


@router.post("/vaults/{vault_id}/organise/places")
def post_places(conn: Conn, request: Request, vault_id: int, body: PlacesIn) -> dict:
    """The caller's places for notes it was offered: each kept while the note is as it read it (`sha`) and has none yet
    (a place given is final); `{"placed", "changed", "changed_total", "pending"}`, `changed` the first CHANGED_SHOWN
    paths of those whose note changed. Moves nothing. A path not offered, or not one it may
    read, is `422`, nothing kept."""
    acc, row = _asked(conn, request, vault_id)
    with db.write(conn):
        offered = {r[0] for r in conn.execute("SELECT path FROM note_organise_place WHERE organise_id = ?", (row["id"],))}
        index = notes.index(conn, acc)
        if bad := [p.path for p in body.places if p.path not in offered or not notes.listed(acc, p.path)]:
            raise ApiError(422, "not_offered", f"{bad[0]} wasn't offered to you: place only the notes organise_inputs gives")
        changed = [p.path for p in body.places if index.get(p.path, {}).get("etag") != p.sha]
        placed = 0
        for p in body.places:  # a place given is final: what your preview shows never changes under it
            if p.path not in changed:
                placed += conn.execute("UPDATE note_organise_place SET blob = ?, folder = ?, summary = ? WHERE organise_id = ? AND path = ?"
                                       " AND folder IS NULL", (p.sha, p.folder, p.summary, row["id"], p.path)).rowcount
        pending = sum(1 for p, folder in _live(conn, acc, row) if folder is None and notes.listed(acc, p))
        if pending == 0:
            _tell(conn, row)
    return {"placed": placed, "changed": changed[:CHANGED_SHOWN], "changed_total": len(changed), "pending": pending}


# --- the plan -----------------------------------------------------------------------------------------------------------


def with_properties(text: str, props: dict[str, Any]) -> str | None:
    """`text` with each of `props` it lacks, in any case (key → value: a str is written quoted, a date as YYYY-MM-DD),
    added at the end of its frontmatter, line by line, or as a frontmatter of its own for a note with none; the rest
    byte for byte. None when its frontmatter doesn't read, or wouldn't with them (then nothing is added)."""
    fm, _, parsed = vault.frontmatter(text)
    have = {str(k).casefold() for k in fm}  # `Title:` is a title: none added beside it
    add = {k: v for k, v in props.items() if k.casefold() not in have}
    if not add:
        return text if parsed else None
    bom = "﻿" if text.startswith("﻿") else ""
    first, sep, rest = text.removeprefix(bom).partition("\n")
    crlf = first.endswith("\r") or (not sep or first.rstrip("\r") != "---") and "\r\n" in text
    eol = "\r\n" if crlf else "\n"
    lines = "".join(f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, str) else v}{eol}" for k, v in add.items())
    if first.rstrip("\r") != "---" or not sep:
        out = f"{bom}---{eol}{lines}---{eol}{text.removeprefix(bom)}"
    else:
        end = vault.FRONTMATTER_END.search(rest) if parsed else None
        if end is None:
            return None
        out = f"{bom}{first}\n{rest[:end.start()]}{lines}{rest[end.start():]}"
    now, _, read = vault.frontmatter(out)
    want = fm | {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in add.items()}
    return out if read and now == want else None


@dataclass
class Plan:
    head: str  # the commit it's planned on
    tree: dict[str, str] = field(default_factory=dict)  # its notes, path → blob
    moves: dict[str, str] = field(default_factory=dict)  # old path → new
    files: dict[str, bytes | None] = field(default_factory=dict)  # what the commit writes (None: out)
    over: set[str] = field(default_factory=set)  # notes there it writes over
    places: dict[str, tuple[str, str]] = field(default_factory=dict)  # each note organised: path → (its new path, folder)
    relinked: list[str] = field(default_factory=list)  # notes whose links spell out a folder a moved note was in
    left: list[dict] = field(default_factory=list)  # [{"path", "why"}], left out


def _dates(repo: vault.Repo, paths: set[str], tz: ZoneInfo) -> dict[str, tuple[str, str]]:
    """Each note's first and last change, by its history, as days in loam's timezone."""
    if not paths:
        return {}
    first, last = repo.committed(paths, None, oldest=True), repo.committed(paths, None)
    return {p: (first[p].astimezone(tz).date(), last[p].astimezone(tz).date()) for p in paths if p in first and p in last}


def plan(conn: sqlite3.Connection, acc: notes.Access, repo: vault.Repo, row: sqlite3.Row, tz: ZoneInfo, leave: frozenset[str] = frozenset()) -> Plan:
    """What Organise my notes writes for the ask `row`, from the base as it is (the module's docstring), but the notes in
    `leave`, which stay as they are."""
    out = Plan(repo.head())
    tree = repo.tree(at=out.head, every=True)
    out.tree = {p: s for p, s in tree.items() if p.endswith(".md")}
    offered, _ = offerable(conn, acc)
    index = notes.index(conn, acc)
    root = (acc.config.lint_paths or ["knowledge/"])[0].rstrip("/")
    names = vault.Names(tree)
    proposed = conn.execute("SELECT path, blob, folder, summary FROM note_organise_place WHERE organise_id = ? AND folder IS NOT NULL ORDER BY path",
                            (row["id"],)).fetchall()
    added = ingest._added(conn, acc.id)  # what agents added since, the curator working through your notes (#95), isn't a change of yours
    for r in proposed:
        path = r["path"]
        if path not in index or path not in tree:
            out.left.append({"path": path, "why": "It was moved or deleted after the curator proposed a place for it."})
        elif index[path]["etag"] != tree[path] or not ingest._dealt(lambda p, sha, path=path, r=r: (p, sha) == (path, r["blob"]), path, tree[path], added):
            out.left.append({"path": path, "why": "You changed it after the curator proposed a place for it."})
        elif path not in offered:
            out.left.append({"path": path, "why": "It's #private now, or no longer one of your notes to organise."})
        else:
            to = f"{root}/{r['folder']}/{PurePosixPath(path).name}"
            if to != path and (taken := names.clash(to)):
                out.left.append({"path": path, "why": f"A note is at {taken} already, so it stays where it is."})
                continue
            names.add(to)  # an unticked note keeps its place too: what the preview said stays, stays
            if path not in leave:
                out.places[path] = (to, r["folder"])
    texts = {p: repo.blob(tree[p]) for p in out.places}
    dates = _dates(repo, set(out.places), tz)
    summary = {r["path"]: r["summary"] for r in proposed}
    props: dict[str, dict] = {}
    for path, (_, folder) in list(out.places.items()):
        created, updated = dates.get(path, (None, None))
        want = {"title": PurePosixPath(path).stem, "type": FOLDERS[folder], **({"created": created, "updated": updated} if created else {}),
                "summary": summary[path]}
        text = texts[path].decode("utf-8", "surrogateescape")
        if (added := with_properties(text, want)) is None or notes.only_adds(text, added) is not None:
            out.left.append({"path": path, "why": "Its properties at the top don't read, so loam can't add to them."})
            del out.places[path]
        else:
            props[path] = want
    out.moves = {p: to for p, (to, _) in out.places.items() if to != p}
    changes = vault.relinked(repo, out.moves, out.tree) if out.moves else {}
    for path, (to, _) in out.places.items():
        text = (changes.get(to) or texts[path]).decode("utf-8", "surrogateescape")
        added = with_properties(text, props[path])
        if added is None or notes.only_adds(text, added) is not None:  # links rewritten can't make it so: never seen
            raise ApiError(409, "changed", f"loam couldn't add properties to {path}: nothing was moved")
        changes[to] = added.encode("utf-8", "surrogateescape")
    out.relinked = sorted(p for p in changes if p in tree and p not in out.places and changes[p] is not None)
    out.files = {p: c for p, c in changes.items() if c is None or tree.get(p) != vault.blob_sha(c)}
    out.over = {p for p, c in out.files.items() if c is not None and p in tree}
    out.left.sort(key=lambda x: x["path"])
    return out


def _back(repo: vault.Repo, commit: str) -> Plan:
    """What Put them back writes for Organise's commit `commit`: each note it moved back where it was, from where it is,
    whatever you changed in it since; one gone from there (moved or deleted), or whose old place a note has now, left."""
    out = Plan(repo.head())
    tree = repo.tree(at=out.head, every=True)
    out.tree = {p: s for p, s in tree.items() if p.endswith(".md")}
    names = vault.Names(tree)
    for new, old in sorted((repo.moves(commit) or {}).items()):
        if new not in tree:
            out.left.append({"path": old, "why": f"It isn't at {new} any more: you moved or deleted it since."})
        elif (taken := names.clash(old)) is not None:
            out.left.append({"path": old, "why": f"A note is at {taken} now, so it stays at {new}."})
        else:
            names.add(old)
            out.moves[new] = old
    changes = vault.relinked(repo, out.moves, out.tree) if out.moves else {}
    out.relinked = sorted(p for p in changes if p in tree and p not in out.moves and changes[p] is not None)
    out.files = {p: c for p, c in changes.items() if c is None or tree.get(p) != vault.blob_sha(c)}
    out.over = {p for p, c in out.files.items() if c is not None and p in tree}
    return out


# --- yours (/ui/api) ----------------------------------------------------------------------------------------------------


def _local(conn: sqlite3.Connection, request: Request, vault_id: int, need: str = "read") -> notes.Access:
    acc = notes.access(conn, request, vault_id, need)
    if not acc.config.local:
        raise ApiError(422, "refused", "Only the notes kept in loam are organised here")
    return acc


def _unstored(kind: str, row: sqlite3.Row) -> str:
    """What note_log's rows of Organise's (`kind` organise) or Put back's (back) commit for the ask say for it till loam
    stored it (`_write`)."""
    return f"{kind}:{row['id']}"


def _commit_of(repo: vault.Repo, kind: str, row: sqlite3.Row) -> tuple[str, datetime] | None:
    """Organise's (`kind` organise) or Put back's (back) commit for the ask on the branch, and when it was made, or
    None: by its moves' line, which names the ask, among the commits since the ask, loam's own (`Repo.moves`)."""
    since = datetime.fromisoformat(row["asked_at"]).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S +0000")  # git's own form, to the second
    listed = repo.out("log", "--first-parent", "--fixed-strings", f'--grep={{"{kind}": {row["id"]}, "moved": ', f"--since={since}",
                      "--format=%H %ct", "HEAD")
    found = [line.split() for line in listed.splitlines() if repo.moves(line.split()[0]) is not None]
    return (found[-1][0], datetime.fromtimestamp(int(found[-1][1]), UTC)) if found else None


def _landed(conn: sqlite3.Connection, repo: vault.Repo, row: sqlite3.Row) -> sqlite3.Row:
    """The ask as git has it: Organise's or Put back's commit that loam made and stopped before storing (an error, or
    loam stopping, between the branch moving and its database write) is found (`_commit_of`) and stored now, with its
    note_log rows' commit. A commit stored counts only while the branch has it: one a look stored before the batch took
    the branch back (the folder couldn't follow, `Vault._batch`) is taken out again, its rows waiting as before
    (`_unstored`), and the ask is where it was (your Inbox entry back, for Organise's)."""
    for kind, column, when in (("back", "back_sha", "back_at"), ("organise", "commit_sha", "organised_at")):
        # only git's "no" (exit 1): an error isn't one, and leaves the ask as it is
        if row[column] and repo.git("merge-base", "--is-ancestor", row[column], "HEAD", check=False).returncode == 1:
            with db.write(conn):
                conn.execute(f"UPDATE note_organise SET {column} = NULL, {when} = NULL WHERE id = ?", (row["id"],))
                # its rows wait as they did before it was stored: found again, it's theirs again; another attempt replaces them
                conn.execute("UPDATE note_log SET commit_sha = ? WHERE vault_id = ? AND commit_sha = ?", (_unstored(kind, row), row["vault_id"], row[column]))
                row = conn.execute("SELECT * FROM note_organise WHERE id = ?", (row["id"],)).fetchone()
                if kind == "organise":
                    _tell(conn, row)
    for kind, column, when in (("organise", "commit_sha", "organised_at"), ("back", "back_sha", "back_at")):
        if row[column]:
            continue
        if kind == "back" and not row["commit_sha"] or (found := _commit_of(repo, kind, row)) is None:
            break
        with db.write(conn):
            conn.execute(f"UPDATE note_organise SET {column} = ?, {when} = ? WHERE id = ?", (found[0], store.now_iso(found[1]), row["id"]))
            conn.execute("UPDATE note_log SET commit_sha = ? WHERE vault_id = ? AND commit_sha = ?", (found[0], row["vault_id"], _unstored(kind, row)))
            if kind == "organise":
                unplanned.close(conn, INBOX, _key(row))
        row = conn.execute("SELECT * FROM note_organise WHERE id = ?", (row["id"],)).fetchone()
    return row


def _row(conn: sqlite3.Connection, request: Request, acc: notes.Access) -> sqlite3.Row | None:
    """The base's last ask (`_current`), as git has it (`_landed`)."""
    row = _current(conn, acc.id)
    if row is None:
        return row
    with notes.reading():
        return _landed(conn, notes._repo(request, acc), row)


def _live(conn: sqlite3.Connection, acc: notes.Access, row: sqlite3.Row) -> list[tuple[str, str | None]]:
    """The notes of the ask still offered, as `acc` sees the base (`offerable`: not one made #private, emptied or
    deleted since), each with its place (None: none yet)."""
    offered, _ = offerable(conn, acc)
    return [(r[0], r[1]) for r in conn.execute("SELECT path, folder FROM note_organise_place WHERE organise_id = ? ORDER BY path", (row["id"],))
            if r[0] in offered]


def _tell(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """Your Inbox says the proposal is ready, once every note still offered has a place, as you see them; the entry
    goes once you organise or ask again."""
    offered, placed = _counts(conn, notes.access_for(conn, agents.OWNER_ID, row["vault_id"]), row)
    if offered and placed == offered:
        unplanned.add(conn, INBOX, _key(row), READY, horizon="day")


def _tz(request: Request) -> ZoneInfo:
    return ZoneInfo(request.app.state.settings.timezone)


def _counts(conn: sqlite3.Connection, acc: notes.Access, row: sqlite3.Row) -> tuple[int, int]:
    """How many notes offered in the ask are still offered (`_live`), and how many of them have a place."""
    live = _live(conn, acc, row)
    return len(live), sum(1 for _, folder in live if folder)


def _state(conn: sqlite3.Connection, request: Request, acc: notes.Access) -> dict:
    """Where the base's notes stand: `state` none (never asked: `curator` whether one would be), asking (the curator
    hasn't placed every note yet: `placed` of `offered`), ready (the preview: `folders`, each with its notes, `left`,
    `private`, `relinked`, `head`), organised (`organised`: when, how many, and Put back's `back`, what it would leave),
    or back (put back: `back_at`)."""
    row = _row(conn, request, acc)
    if row is None:
        return {"state": "none", "curator": _curator(conn, acc.id) is not None}
    base = {"id": row["id"], "asked_at": row["asked_at"], "curator": _curator(conn, acc.id) is not None}
    if row["back_sha"]:
        return base | {"state": "back", "back_at": row["back_at"]}
    with notes.reading():
        repo = notes._repo(request, acc)
        if row["commit_sha"]:
            back = _back(repo, row["commit_sha"])
            return base | {"state": "organised", "organised": {"at": row["organised_at"], "notes": len(repo.moves(row["commit_sha"]) or {}),
                                                              "commit": row["commit_sha"]}, "back": {"notes": len(back.moves), "left": back.left}}
        offered, placed = _counts(conn, acc, row)
        if placed < offered:
            return base | {"state": "asking", "placed": placed, "offered": offered}
        planned = plan(conn, acc, repo, row, _tz(request))
    index = notes.index(conn, acc)
    _, private = offerable(conn, acc)
    summary = {r[0]: r[1] for r in conn.execute("SELECT path, summary FROM note_organise_place WHERE organise_id = ?", (row["id"],))}
    folders = {f: [] for f in FOLDERS}
    for path, (to, folder) in planned.places.items():
        folders[folder].append({"path": path, "to": to, "title": index[path]["title"], "summary": summary[path]})
    return base | {"state": "ready", "head": planned.head, "private": private, "relinked": len(planned.relinked), "left": planned.left,
                   "folders": [{"folder": f, "notes": sorted(n, key=lambda x: x["title"].casefold())} for f, n in folders.items() if n]}


@owner_router.get("/vaults/{vault_id}/organise")
def get_organise(conn: Conn, request: Request, vault_id: int) -> dict:
    """Where organising the base's notes stands, and the preview once the proposal is ready (`_state`)."""
    return _state(conn, request, _local(conn, request, vault_id))


@owner_router.post("/vaults/{vault_id}/organise/ask")
def post_ask(conn: Conn, request: Request, vault_id: int) -> dict:
    """Ask the curator again (or for the first time, for a base made intelligent before this): a new ask, its task at
    once. `409` once you organised (put them back first) or while no curator files the base."""
    acc = _local(conn, request, vault_id, "write")
    _row(conn, request, acc)  # an Organise loam didn't store counts
    with db.write(conn):
        row = _current(conn, vault_id)
        if row is not None and row["commit_sha"] and not row["back_sha"]:
            raise ApiError(409, "organised", "Your notes are organised: put them back first")
        if ask(conn, vault_id, datetime.now(_tz(request))) is None:
            raise ApiError(409, "nothing", "You have no notes to organise: those there are in the wiki, #private, or empty")
    return _state(conn, request, acc)


class OrganiseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    head: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]  # the preview's: what you saw
    leave: Annotated[list[str], Field(max_length=100_000)] = []  # the notes you unticked: they stay where they are


def _write(conn: sqlite3.Connection, request: Request, acc: notes.Access, planned: Plan, message: str, kind: str, row: sqlite3.Row,
           done: Any) -> core.Written:
    """The plan as one commit through the vault's batch write, under its run lock: Organise's (`kind` organise) or Put
    back's (back) for the ask `row`, which its moves' line names (`_landed`). Each note it moves or rewrites is a
    note_log row of yours from its old path and blob to its new, written before the commit, in a write of its own, so
    loam stopping after the commit leaves none new material; its commit (`_unstored` till then) is set in the database
    write that stores the commit, with `done(written)`, the ask's own row."""
    tree = planned.tree
    back = {new: old for old, new in planned.moves.items()}
    body = json.dumps({kind: row["id"], "moved": sorted([old, new] for old, new in planned.moves.items())}, ensure_ascii=False)
    files = {p: (None if c is None else (lambda c=c: c)) for p, c in planned.files.items()}
    op = core.WriteOp("batch", fields={"files": files, "over": planned.over, "head": planned.head, "message": message, "details": body})
    unstored, at = _unstored(kind, row), store.now_iso()
    rows = [(at, agents.OWNER_ID, acc.id, p, unstored, tree[was], vault.blob_sha(c), was if was != p else None)
            for p, c in planned.files.items() if c is not None and (was := back.get(p, p)) in tree]

    def then(written: core.Written) -> None:
        conn.execute("UPDATE note_log SET commit_sha = ? WHERE vault_id = ? AND commit_sha = ?", (written.etag, acc.id, unstored))
        done(written)

    with request.app.state.scheduler.holding(acc.id, place="vault"):
        with db.write(conn):  # under the lock, no commit of the ask's yet (`_row`): any rows of its are from an attempt that stopped
            conn.execute("DELETE FROM note_log WHERE vault_id = ? AND commit_sha = ?", (acc.id, unstored))
            conn.executemany("INSERT INTO note_log (at, agent_id, run_id, vault_id, path, action, commit_sha, blob_before, blob, path_before)"
                             " VALUES (?, ?, NULL, ?, ?, 'update', ?, ?, ?, ?)", rows)
        try:
            return notes.land_locked(request.app.state.integrations, conn, acc, op, get_principal(request), then=then)
        except BaseException:
            with suppress(Exception):  # its own error is the one said
                if _commit_of(notes._repo(request, acc), kind, row) is None:  # nothing written: nor are they (else `_landed` sets theirs)
                    with db.write(conn):
                        conn.execute("DELETE FROM note_log WHERE vault_id = ? AND commit_sha = ?", (acc.id, unstored))
            raise


@owner_router.post("/vaults/{vault_id}/organise")
def post_organise(conn: Conn, request: Request, vault_id: int, body: OrganiseIn) -> dict:
    """Organise my notes: the proposal's plan, but the notes in `leave`, as one commit (the module's docstring). `409
    changed` when your notes changed since the preview (`head`), nothing moved; `409` unless the proposal is ready.
    `{"moved", "organised", "left"}`: the notes moved, those organised in all (moved, or given properties where they are),
    and those left out, with why."""
    acc = _local(conn, request, vault_id, "write")
    row = _row(conn, request, acc)
    if row is None or row["commit_sha"] or row["back_sha"] or (counts := _counts(conn, acc, row))[0] == 0 or counts[1] < counts[0]:
        raise ApiError(409, "not_ready", "There's no proposal ready to organise your notes by")
    with notes.reading():
        planned = plan(conn, acc, notes._repo(request, acc), row, _tz(request), frozenset(body.leave))
    if planned.head != body.head:
        raise ApiError(409, "changed", "Your notes changed since you looked: look at the places again")
    if not planned.places:
        raise ApiError(409, "nothing", "No note is left to organise: tick at least one")

    def done(written: core.Written) -> None:
        conn.execute("UPDATE note_organise SET commit_sha = ?, organised_at = ? WHERE id = ?", (written.etag, store.now_iso(), row["id"]))
        unplanned.close(conn, INBOX, _key(row))
    n = len(planned.places)
    _write(conn, request, acc, planned, f"Organise {n} note{'s' * (n != 1)}", "organise", row, done)
    return {"moved": len(planned.moves), "organised": n, "left": planned.left}


@owner_router.post("/vaults/{vault_id}/organise/back")
def post_back(conn: Conn, request: Request, vault_id: int) -> dict:
    """Put them back: Organise's moves reversed, as one commit; `{"moved", "left"}`. `409` unless your notes are organised."""
    acc = _local(conn, request, vault_id, "write")
    row = _row(conn, request, acc)
    if row is None or not row["commit_sha"] or row["back_sha"]:
        raise ApiError(409, "not_organised", "Your notes aren't organised, so there's nothing to put back")
    with notes.reading():
        planned = _back(notes._repo(request, acc), row["commit_sha"])

    def done(written: core.Written) -> None:
        conn.execute("UPDATE note_organise SET back_sha = ?, back_at = ? WHERE id = ?", (written.etag, store.now_iso(), row["id"]))
    n = len(planned.moves)
    if n:
        _write(conn, request, acc, planned, f"Put back {n} note{'s' * (n != 1)}", "back", row, done)
    else:  # none left to move back: put back all the same, at the commit it's at, so you can ask again
        with db.write(conn):
            done(core.Written("", planned.head, None))
    return {"moved": n, "left": planned.left}
