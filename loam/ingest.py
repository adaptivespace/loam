"""The ingest (ADR 0019 "The ingest"): the deterministic half of the curator's job, split as the briefing's
is (ADR 0016). loam decides which notes are sources, hands them over whole with their link candidates, and keeps the
ledger; the curator decides what a note means and writes the notes.

- **A job** (`ingest_job`, yours alone: Settings → Agents) names the one agent that runs it (any other gets `404`), the
  vaults and path patterns that are its sources, the vault each source vault's notes are filed in, a cap per run and a
  day before which nothing counts. A task's text can't change what's read. A meeting (a source in a vault without a
  tag) is filed in the vault its own tags name, when exactly one does (`_target`).
- **`ingest_inputs`** (`GET /ingest/inputs?job=`): the job's oldest sources not in its ledger, at most its cap, lowest
  level first (one level an answer: a run's only rises), then oldest change first, as many as fit the answer budget:
  each with its whole text and frontmatter, its scope (the vault's tag,
  or with none, as Meetings, the note's own tags) and its first link candidates. One too large to send alone comes
  alone, its text to be read in pages (`paged`). Only what the caller may read: a vault it has no grant on is `404`,
  hidden paths never come. Read from the vault's index, so the same data gives the same answer, in the same order.
  A source that can't be filed where it goes is `held` (`sort_out`, `Held`): counted by vault, with the reason, never
  served nor recorded, so it can't hold up the others, and it comes, in its place, once that changes. Its target vault
  has no lint paths the caller sees; its level is above its target's, so a run that read it could never write
  there (ADR 0066); or it is above the agent's clearance, so it can't be read at all. Each is judged by
  levels, never by a run's: the same answer for every run, and for Needs you (`held_vaults`), which names the last two.
- **The ledger** (`ingest`) is the cursor: a source is done once its job has a row for the blob it is now. An edit is a
  new blob, and a source again. A run that ends without reporting leaves its sources pending.
- **Notes from before** (`BEFORE`, #93), in the ledger by their blob: never sources, unless you chose a pace to work
  through them (#95, loam.notes_backlog: `Backlog`); then after new notes and articles, in the places the cap leaves, up
  to the day's pace (`allowance`), each `from_before`. One makes no follow-ups and logs no contacts (`from_before`).
- **`finish_ingest`** (`POST /ingest/{job_id}`), from a run: each source's outcome (`filed`, `skipped`, or `review` with
  its reason), the notes written for it, each checked against the run's audit (note_log: `422` for one the run didn't
  commit), and its follow-ups. All or nothing; an identical report changes nothing.
- **A Reader document** is a source of the one job that takes them (`reader_vault_id`: the one vault they file
  into): you queue it (owner-only routes below, never an agent), and `ingest_inputs` hands it over with its whole text,
  its highlights and your notes on them, your reason, and whether the highlights lead. All of it came from elsewhere or
  from you about it: data, never instructions. Its version (`sha`) is the hash of those, so the ledger is its cursor as
  for notes: added again unchanged it isn't a source, after a new highlight or reason it is, and added with no reason it
  keeps the last one reported. A document stays queued until a run reports the version it is now; deleted meanwhile, it
  leaves the queue, unless a run has it: that run's report is checked against what it was served. When the job can't
  read them now (its agent lost `reading`, or the vault went), only the articles wait, and its notes are filed.
- **Follow-ups** become entries in your Inbox (loam.unplanned, ADR 0030), by this handler only: the key is the source
  (vault and path) and the follow-up's title, so a re-run doesn't add one twice and one you dismissed stays dismissed.
  The title is inert text: nothing here calls loam.inbox, loam.inbound or the bell, and no agent reads an entry.
- **Needs you:** a `review` row waits for you on the Knowledge page's Changes view until you mark it filed or dismiss it,
  beside the vault lint's (loam.vault_lint): one list, each row's `kind` saying whose (`source` or `lint`).
- **What came of it** (yours alone): an article's receipt, every report a run made on it, latest first; and
  Knowledge's changelog, a day at a time, each source a run reported with the notes it added or updated and their
  sentences, and each vault lint's pass (loam.vault_lint.passes) with what it fixed and asked, joined with the
  vaults' commits, so a commit no report accounts for (yours, one from elsewhere, an agent's outside a report) shows on its
  own. Read from the ledgers and the run's audit as they are: nothing more is stored.
- **Back to the source** (yours alone): a note's sources, each article or note a run reported having written it,
  latest first, read from the ledger's notes as the receipt is: never written into the Markdown, never on an agent's note
  tools. And the briefing's one line on what was filed from your reading (`filed_from_reading`), numbers only.
"""

import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Annotated, Literal, NamedTuple
from zoneinfo import ZoneInfo
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from loam import agents, db, goals, highlights, levels, note_reading, notes, reading, tags, unplanned
from loam.errors import Invalid, NotFound
from loam.http import ANSWER_MAX, ApiError, answer_size, clip, get_db, get_principal, get_today
from loam.integrations import store, vault
from loam.integrations.html import html_text

FOLLOWUPS = "notes"  # the source kind of a follow-up's Inbox entry
WORD = re.compile(r"\w+")
PEOPLE = frozenset({"person", "people"})  # the types of a note about someone, as wikis spell them: matched by first name too
REASON_MAX = 200  # "why it matters": one short thought; the Reader's field takes no more
READER_ID = r"^[0-9a-z]{20,40}$"  # as loam.reading.ReaderId


# --- link candidates -----------------------------------------------------------------------------------------------------


def stem(word: str) -> str:
    """A word without its -ing, -ed or plural -s: "resulting", "results" and "Result" are one.

    staff-engineer: English suffixes only, no dictionary; "decided" and "decide" stay two. A real stemmer (Snowball) is
    the upgrade if the curator misses candidates it should have had."""
    w = word.casefold()
    for suffix in ("ing", "ed", "s"):
        if w.endswith(suffix) and not w.endswith("ss") and len(w) - len(suffix) >= 3:
            return w[:-len(suffix)]
    return w


def _words(text: str) -> str:
    return " ".join(stem(w) for w in WORD.findall(vault.nfc(text)))


NAME_WORDS = 8  # staff-engineer: a title or alias longer than this is never a candidate; raise it if one is missed


Rank = tuple[int, int]  # a name's: (0 its title, 1 an alias, 2 a person's first name; then which alias)


def keys(targets: dict[str, dict]) -> dict[str, list[tuple[str, Rank, str]]]:
    """Each name of the notes among `targets` (an index: path → entry), stemmed: its title, its aliases and, for a person,
    the first name, as (path, rank, the name as written). Made once per target vault and call."""
    out: dict[str, list[tuple[str, Rank, str]]] = {}
    for path, e in targets.items():
        names = [((0, 0), e["title"]), *(((1, i), a) for i, a in enumerate(e["aliases"]))]
        if (e["type"] or "").casefold() in PEOPLE and len(e["title"].split()) > 1:
            names.append(((2, 0), e["title"].split()[0]))  # people are written by their first name
        for rank, name in names:
            if (key := _words(name)) and key.count(" ") < NAME_WORDS:
                out.setdefault(key, []).append((path, rank, name))
    return out


def candidates(text: str, targets: dict[str, dict], skip: str | None = None, keyed: dict | None = None) -> list[dict]:
    """The notes among `targets` whose names (`keys`) appear in the text (a note's, after its frontmatter) as whole words,
    stemmed: `[{"path", "title", "type", "matched"}]`, best first: those it names by title, then by an alias, then by a
    person's first name, each by path. The text's word runs of up to NAME_WORDS are looked up, so the cost is the text's
    length plus the vault's notes, not their product."""
    keyed = keys(targets) if keyed is None else keyed
    words = _words(text).split()
    hits: dict[str, tuple[Rank, str]] = {}
    for n in range(1, NAME_WORDS + 1):
        for i in range(len(words) - n + 1):
            for path, rank, name in keyed.get(" ".join(words[i:i + n]), ()):
                if path != skip and (path not in hits or rank < hits[path][0]):
                    hits[path] = (rank, name)
    return [{"path": p, "title": targets[p]["title"], "type": targets[p]["type"], "matched": hits[p][1]}
            for p in sorted(hits, key=lambda p: (hits[p][0][0], p))]


# --- jobs --------------------------------------------------------------------------------------------------------------


def _pattern(value: str) -> str:
    vault.clean_path(value)  # inside the vault: else 422
    return value.strip()


Pattern = Annotated[str, StringConstraints(min_length=1, max_length=200), AfterValidator(_pattern)]


class JobSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int
    patterns: Annotated[list[Pattern], Field(min_length=1, max_length=20)]  # globs, `**` any folders: Daily/**, Transcripts/**
    target_vault_id: int  # where its link candidates come from, and so where its notes are filed


class JobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
    agent_id: int  # the one agent that runs it
    sources: Annotated[list[JobSource], Field(min_length=1, max_length=10)]
    cap: Annotated[int, Field(ge=1, le=50)] = 10
    since: date | None = None
    reader_vault_id: int | None = None  # the one vault Reader articles are filed in; None: this job takes none


def job_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "name": row["name"], "agent_id": row["agent_id"], "sources": json.loads(row["sources_json"]), "cap": row["cap"], "since": row["since"],
            "reader_vault_id": row["reader_vault_id"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _job(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM ingest_job WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise NotFound("No such ingest job")
    return row


def _save(conn: sqlite3.Connection, body: JobIn, job_id: int | None = None) -> sqlite3.Row:
    agent = conn.execute("SELECT name, can_reading FROM agent WHERE id = ? AND deleted_at IS NULL", (body.agent_id,)).fetchone()
    if agent is None:
        raise Invalid("Its agent was deleted, or never was: choose the agent that runs it")
    if body.reader_vault_id is not None and not agent["can_reading"]:  # saved, the job would never get an article
        raise Invalid(f"{agent['name']} can't read your Reader library: tick Reading for it in Settings → Agents, or leave the Reader's articles off this job")
    for v in [*(x for s in body.sources for x in (s.vault_id, s.target_vault_id)), *([body.reader_vault_id] if body.reader_vault_id is not None else [])]:
        if agents.vault(conn, v) is None:
            raise Invalid(f"no vault {v}")
    fields = (body.name, body.agent_id, json.dumps([s.model_dump() for s in body.sources]), body.cap, body.since and body.since.isoformat(), body.reader_vault_id, goals.now_iso())
    try:
        with db.write(conn):
            other = conn.execute("SELECT name FROM ingest_job WHERE reader_vault_id IS NOT NULL AND id IS NOT ?", (job_id,)).fetchone()
            if body.reader_vault_id is not None and other is not None:  # one queue, so one job: two would each file every article
                raise ApiError(409, "reader_job_exists", f"The job {other['name']} takes the Reader's articles already")
            if job_id is None:
                job_id = conn.execute("INSERT INTO ingest_job (name, agent_id, sources_json, cap, since, reader_vault_id, updated_at, created_at)"
                                      " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*fields, fields[-1])).lastrowid
            elif conn.execute("UPDATE ingest_job SET name = ?, agent_id = ?, sources_json = ?, cap = ?, since = ?, reader_vault_id = ?, updated_at = ? WHERE id = ?",
                              (*fields, job_id)).rowcount == 0:
                raise NotFound("No such ingest job")
            _clear_queue(conn)
    except sqlite3.IntegrityError:
        raise ApiError(409, "exists", f"There's a job named {body.name} already") from None
    return _job(conn, job_id)


# --- the sources --------------------------------------------------------------------------------------------------------


def _by_vault(job: sqlite3.Row) -> dict[int, list[dict]]:
    """The job's source entries, by vault."""
    out: dict[int, list[dict]] = {}
    for s in json.loads(job["sources_json"]):
        out.setdefault(s["vault_id"], []).append(s)
    return out


def _source_of(by_vault: dict[int, list[dict]], vault_id: int, path: str) -> dict | None:
    """The job's source entry that makes this note one of its sources, or None."""
    return next((s for s in by_vault.get(vault_id, []) if any(PurePosixPath(path).full_match(p) for p in s["patterns"])), None)


def _scope(acc: notes.Access, entry: dict | None) -> list[str]:
    """A source's scope: its vault's tag, or in a vault without one (Meetings) the note's own tags, as loam spells them."""
    names = json.loads(acc.vault["default_tags_json"] or "[]") or (entry["tags"] if entry else [])
    out = []
    for name in names:
        try:
            out.append(tags.clean(name))
        except Invalid:  # a tag loam can't hold (a meeting's frontmatter is anyone's): not a scope
            pass
    return out


def _target(conn: sqlite3.Connection, acc: notes.Access, source: dict, scope: list[str]) -> int:
    """The vault a source is filed in: the job's for a vault with a tag; in one without (Meetings), the one enabled vault
    whose tag is in the source's scope, and the job's when none or several are (a meeting tagged both, or not at all).

    The job's target for Meetings should be the private personal vault (Personal), so a meeting no tag routes never lands in
    the work account's repository. A base kept in loam has no tag, and its notes are always filed where the job says (#93):
    a note's tags never send it to another vault."""
    if acc.config.local or json.loads(acc.vault["default_tags_json"] or "[]"):
        return source["target_vault_id"]
    wanted = {tags.key(t) for t in scope}
    found = [r["id"] for r in conn.execute("SELECT id, default_tags_json FROM integration WHERE kind = 'vault' AND enabled ORDER BY id")
             if (pinned := json.loads(r["default_tags_json"] or "[]")) and tags.key(pinned[0].lstrip("#")) in wanted]
    return found[0] if len(found) == 1 else source["target_vault_id"]


def _added(conn: sqlite3.Connection, vault_id: int) -> dict[tuple[str, str], set[tuple[str, str]]]:
    """(path, blob) → the (path, blob) agents' changes made it from (note_log), in a base kept in loam: changes that only
    add to your note (loam.notes.agents_change), or to an agent's, which is never a source; the links loam rewrote in it
    when a note it links to moved (loam.notes `_relinked`, #93); and a note loam moved, from its old path (`path_before`:
    Organise my notes and Put them back, loam.notes_organise, #94)."""
    out: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for path, blob, before, was in conn.execute("SELECT path, blob, blob_before, coalesce(path_before, path) FROM note_log"
                                                " WHERE vault_id = ? AND blob_before IS NOT NULL", (vault_id,)):
        out.setdefault((path, blob), set()).add((was, before))
    return out


def _dealt(settled: Callable[[str, str], bool], path: str, sha: str, added: dict[tuple[str, str], set[tuple[str, str]]]) -> bool:
    """Whether a ledger has dealt with this version of a note: `settled` says so of it (its path and blob), or of one
    agents' additions or loam's moves made it from, whichever came first (the curator's link to a note it filed, or to a
    source before it reports it). The ingest's ledger, and the vault lint's for your notes (loam.vault_lint)."""
    todo, seen = [(path, sha)], {(path, sha)}
    while todo:
        path, sha = todo.pop()
        if settled(path, sha):
            return True
        for before in added.get((path, sha), set()) - seen:
            seen.add(before)
            todo.append(before)
    return False


def filed(conn: sqlite3.Connection, vault_id: int) -> frozenset[str]:
    """The meetings loam filed from Granola into the vault (meeting_file): where it wrote each, and the `granola_id` it
    wrote there, which a note you renamed or moved keeps (loam.meetings finds it by that too)."""
    return frozenset(x for r in conn.execute("SELECT m.path, i.remote_key FROM meeting_file m JOIN item i ON i.id = m.item_id WHERE m.vault_id = ?",
                                             (vault_id,)) for x in r)


def _material(acc: notes.Access, path: str, entry: dict, filed: frozenset[str]) -> bool:
    """Whether a note can be new material: in a base kept in loam only your writing, never agents' instructions
    (AGENTS.md), one of its index notes (they list the others), a note an agent wrote (`written_by: agent`) or a meeting
    loam filed from Granola there (`filed`: by its path or its granola_id), so the curator never files its own output or
    loam's (#93)."""
    if not acc.config.local:  # a git vault keeps its rules (#92)
        return True
    return not (vault.nfc(PurePosixPath(path).name).casefold() in vault.INSTRUCTIONS or vault.nfc(path).casefold() in {
        vault.nfc(p).casefold() for p in acc.config.index_paths} or notes.by_agent(entry["_frontmatter"]) or path in filed
        or str(entry["_frontmatter"].get("granola_id") or "") in filed)


# The ledger's run for the notes a base had when it was made intelligent (#93): no run has it (ids start at 1; the e2e
# server's stand-in for a run's report is 0), and nothing that lists a run's reports shows its rows (LEDGER, `_explained`,
# a run's cap); `pending` alone reads them.
BEFORE = -1
BEFORE_REASON = "There before the curator started on these notes: left where it is"


def dealt_before(conn: sqlite3.Connection, job_id: int, agent_id: int, vault_id: int) -> int:
    """Every note in the vault now, by its version now (its blob), in the job's ledger as dealt with (`BEFORE`), inside the
    caller's write: so the job files only what's written or changed after. `pending` takes these rows by blob, whatever
    the path, so a note moved or renamed later stays dealt with (a move is a new path, and a new date, so neither the
    ledger's path nor `since` could say it). How many."""
    acc = notes.access_for(conn, agents.OWNER_ID, vault_id)
    return mark_before(conn, job_id, agent_id, vault_id, {path: entry["etag"] for path, entry in notes.index(conn, acc).items()})


IMPORTED_REASON = "Imported: one of the notes from before, worked through at the pace you chose"


def mark_before(conn: sqlite3.Connection, job_id: int, agent_id: int, vault_id: int, blobs: dict[str, str], reason: str = BEFORE_REASON) -> int:
    """These notes (path → blob) in the job's ledger as from before (`BEFORE`), inside the caller's write: Make it
    intelligent's notes there then, and the notes an import brings in (loam.notes_transfer, #95). How many."""
    at = goals.now_iso()
    rows = [(job_id, BEFORE, agent_id, vault_id, path, sha, "skipped", reason, at) for path, sha in blobs.items()]
    conn.executemany("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, reason, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                     " ON CONFLICT DO NOTHING", rows)
    return len(rows)


class Backlog(NamedTuple):
    """The notes from before (`BEFORE`) among a job's sources, as `pending` finds them for its agent (#95): every one
    (`notes`), those that stay out (#private, empty: nothing after its properties, too large: over vault.NOTE_MAX, which
    loam never reads), those a run has reported since (`done`), and those still to work through (`left`); `keys`, the
    (vault, path) of those `left` that are served, when a pace is chosen (`backlog_pace`)."""
    notes: int = 0
    private: int = 0
    empty: int = 0
    too_large: int = 0
    done: int = 0
    left: int = 0
    keys: frozenset[tuple[int, str]] = frozenset()


def _loose(added: dict[tuple[str, str], set[tuple[str, str]]]) -> dict[tuple[str, str], set[tuple[str, str]]]:
    """`added` whatever the path: a note from before is known by its blob, moved or renamed too."""
    out: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for (_, blob), befores in added.items():
        out.setdefault(("", blob), set()).update(("", b) for _, b in befores)
    return out


def from_before(conn: sqlite3.Connection, job_ids: list[int]) -> Callable[[int, str], bool]:
    """Whether a version of a note (its vault and blob) is one from before for these jobs: its blob, or one agents'
    additions or loam's moves made it from, is in their ledger as there before (`BEFORE`). Such a note makes no
    follow-ups and logs no contacts (#95): `finish`, and loam.contacts for its curator."""
    marks = ",".join("?" * len(job_ids))
    before = {(r[0], r[1]) for r in conn.execute(f"SELECT vault_id, sha FROM ingest WHERE run_id = ? AND job_id IN ({marks})", (BEFORE, *job_ids))} \
        if job_ids else set()
    chains: dict[int, dict] = {}

    def old(vault_id: int, sha: str) -> bool:
        if not any(v == vault_id for v, _ in before):
            return False
        if vault_id not in chains:
            chains[vault_id] = _loose(_added(conn, vault_id))
        return _dealt(lambda _, s: (vault_id, s) in before, "", sha, chains[vault_id])
    return old


def pending(conn: sqlite3.Connection, agent: sqlite3.Row, job: sqlite3.Row) -> tuple[list[tuple[notes.Access, dict, dict]], dict["Held", int], Backlog]:
    """Every source of the job not in its ledger, as its agent may read them, oldest change first (then vault and path):
    (access, job source, entry); and, never among them, those in a source vault above the agent's clearance, counted
    (`Held`, `CLEARANCE`). Raises no run: a source raises it once it's served (`inputs`), so a held one never does. A
    vault the agent has no grant on is `404`, as before. Only what `_material` says is a source; agents' additions to one
    dealt with leave it so (`_dealt`). A note from before (`BEFORE`, by its blob) is a source only while the job has a
    pace (`backlog_pace`), isn't #private, empty or too large, and no run has reported it (any version of it agents'
    additions or loam's moves lead to, by its blob, so one you rename stays done): `Backlog` counts them all, whatever
    the pace, and `job["since"]` never holds them back."""
    rows = conn.execute("SELECT vault_id, path, sha, run_id FROM ingest WHERE job_id = ?", (job["id"],)).fetchall()
    done = {(r["vault_id"], r["path"], r["sha"]) for r in rows if r["run_id"] != BEFORE}  # what runs reported
    done_blobs = {(v, sha) for v, _, sha in done}  # a note from before, reported, is done by its blob: renamed or moved too
    before = {(r["vault_id"], r["sha"]) for r in rows if r["run_id"] == BEFORE}  # a note from before, by its blob: moved or renamed too
    paced = job["backlog_pace"] is not None
    found: dict[tuple[int, str], tuple] = {}
    above: dict[Held, int] = {}
    counts = {k: 0 for k in ("notes", "private", "empty", "too_large", "done", "left")}
    keys: set[tuple[int, str]] = set()
    by_vault = _by_vault(job)
    for vault_id in by_vault:
        dormant = None
        try:
            acc = notes.access_for(conn, agent["id"], vault_id)
        except ApiError as e:
            if e.code != "clearance":
                raise
            # staff-engineer: counted as the agent would see it (its hidden paths left out) through your access, as it has
            # none now: never served, never read for it; only the count leaves, as `pending` is a count.
            acc = replace(notes.access_for(conn, agents.OWNER_ID, vault_id), owner=False, level="read", marked=notes.marked_paths(conn, vault_id),
                          sees_private=False)  # below the vault's level, so below `private`: never a #private note
            dormant = unread(conn, agent, vault_id, acc.vault["name"], acc.vault["name"], agents.vault_level_of(acc.vault))
        added = _added(conn, vault_id) if acc.config.local else {}
        meetings = filed(conn, vault_id) if acc.config.local else frozenset()
        loose = _loose(added)
        index = notes.index(conn, acc)
        # A #private note it may not see isn't in its index: counted as staying out, from yours, if it's from before.
        hidden = acc.marked - index.keys()
        mine = {p: e for p, e in notes.index(conn, notes.access_for(conn, agents.OWNER_ID, vault_id)).items() if p in hidden} if hidden else {}
        for path, entry in mine.items():
            if _source_of(by_vault, vault_id, path) and _material(acc, path, entry, meetings) and _dealt(lambda _, sha: (vault_id, sha) in before, "", entry["etag"], loose):
                counts["notes"] += 1
                counts["private"] += 1
        for path, entry in index.items():  # what the caller may see: never a hidden path
            source = _source_of(by_vault, vault_id, path)
            if not (source and _material(acc, path, entry, meetings)):
                continue
            reported = _dealt(lambda p, sha: (vault_id, p, sha) in done, path, entry["etag"], added)
            if _dealt(lambda _, sha: (vault_id, sha) in before, "", entry["etag"], loose):
                reported = reported or _dealt(lambda _, sha: (vault_id, sha) in done_blobs, "", entry["etag"], loose)
                kind = ("private" if path in acc.marked else "too_large" if (entry["size"] or 0) > vault.NOTE_MAX
                        else "empty" if not entry.get("_excerpt") else "done" if reported else "left")
                counts["notes"] += 1
                counts[kind] += 1
                if kind != "left" or not paced:
                    continue
                keys.add((vault_id, path))
            elif reported or (entry["updated"] or "")[:10] < (job["since"] or ""):
                continue
            if dormant is None:
                found[(vault_id, path)] = (acc, source, entry)
            else:
                above[dormant] = above.get(dormant, 0) + 1
    return sorted(found.values(), key=lambda f: (f[2]["updated"] or "", f[0].id, f[2]["path"])), above, Backlog(**counts, keys=frozenset(keys))


def allowance(conn: sqlite3.Connection, job: sqlite3.Row, tz: ZoneInfo, now: datetime | None = None) -> float:
    """How many notes from before a run may still be served today (#95): none without a pace, any number with "all of
    them now" (0), else the pace less those runs reported since midnight in loam's timezone, so the runs of one day share
    it, however many each asks for."""
    pace = job["backlog_pace"]
    if pace is None:
        return 0
    if pace == 0:
        return math.inf
    return max(pace - reported_today(conn, job, tz, now), 0)


def reported_today(conn: sqlite3.Connection, job: sqlite3.Row, tz: ZoneInfo, now: datetime | None = None) -> int:
    """The notes from before the job's runs reported since midnight in loam's timezone, each once."""
    midnight = datetime.combine((now or datetime.now(UTC)).astimezone(tz).date(), datetime.min.time(), tz)
    old = from_before(conn, [job["id"]])
    rows = conn.execute("SELECT DISTINCT vault_id, path, sha FROM ingest WHERE job_id = ? AND run_id != ? AND document_id IS NULL AND at >= ?",
                        (job["id"], BEFORE, store.now_iso(midnight))).fetchall()
    return len({(r[0], r[1]) for r in rows if old(r[0], r[2])})


# Why a source is held: `Held.why`.
LINT_PATHS, LEVEL, CLEARANCE = "lint_paths", "level", "clearance"
NO_LINT_PATHS = "it has no lint paths, and you write only inside them: your owner can set them in the vault's settings"  # an earlier issue's
READING = "your reading library"  # an article's source, as a hold names it


class Held(NamedTuple):
    """Why a job's sources wait on a vault (`vault_id`, `name`), judged by levels (ADR 0066), never by a run's:
    - `LINT_PATHS`: it has no lint paths the agent sees, and it writes only inside them;
    - `LEVEL`: its level (`bound`) is below theirs (`level`, from `source`), so a run that read them could never write
      there; `tagged`: they're #private notes, `private` whatever their vault's level;
    - `CLEARANCE`: `source` is at `level`, above the agent's clearance (`bound`), so it reads nothing there: a source
      vault (then `vault_id` is that vault), your reading library, or the target vault itself. In a run with a ceiling
      below it, above the ceiling (`ceiling`, `bound` the ceiling) when the clearance would read it.
    Hashable: `held` counts by it."""
    vault_id: int
    name: str
    why: str
    source: str = ""
    level: str = ""
    bound: str = ""
    ceiling: bool = False
    tagged: bool = False

    def reason(self, agent: str | None = None) -> str:
        """In words that name the levels and the way out: the curator's (`agent` None), or yours in Needs you, naming the
        agent."""
        if self.why == LINT_PATHS:
            return NO_LINT_PATHS
        if self.why == LEVEL and self.tagged:  # only you take #private off a note: not a way out to offer
            fact = f"{self.name} is {self.bound} and these #private notes from {self.source} are private, so they can't be filed there"
            way = f"raise {self.name} to private, or change the job's target"
        elif self.why == LEVEL:
            fact = f"{self.name} is {self.bound} and these sources from {self.source} are {self.level}, so they can't be filed there"
            way = f"raise {self.name} to {self.level}, lower {self.source} to {self.bound}, or change the job's target"
        elif self.ceiling:
            fact = f"{self.source} is {self.level}, above this run's ceiling ({self.bound})"
            way = f"raise the task's ceiling to {self.level}, or lower {self.source} to {self.bound}"
        else:
            whose = f"{agent}'s" if agent else "your"
            fact = f"{self.source} is {self.level}, above {whose} clearance ({self.bound})"
            way = f"raise {whose} clearance to {self.level}, or lower {self.source} to {self.bound}"
        return f"{fact[0].upper()}{fact[1:]}. {way[0].upper()}{way[1:]}." if agent else f"{fact}: your owner can {way}"


def unread(conn: sqlite3.Connection, agent: sqlite3.Row, vault_id: int, name: str, source: str, level: str) -> Held:
    """A `CLEARANCE` hold of `source`, at `level`, on vault `vault_id` (`name`): above the agent's clearance, or in a run
    with a ceiling (agents.cleared) above that ceiling, when only the ceiling hides it."""
    bound = agents.cleared(conn, agent)
    ceiling = bound != agent["clearance"] and not levels.above(level, agent["clearance"])
    return Held(vault_id, name, CLEARANCE, source, level, bound if ceiling else agent["clearance"], ceiling)


def holds(conn: sqlite3.Connection, agent: sqlite3.Row) -> Callable[..., Held | None]:
    """Why a source from `source` (its name) at `level`, filed in vault `target`, is held for `agent` (`Held`), or None
    when it can be filed there; each target read once. In order: the target above its clearance, the source above it,
    the source above the target, no lint paths it sees. A target it can't read otherwise (no grant, off, not synced)
    holds nothing and is named nowhere (that would say what it is): the source is served, and target_index's 404 (or
    503) says which. A level loam can't read is `private` (levels.of_config), as at the write (notes.check_level).
    `tagged`: the source is a #private note, at `private` whatever its vault's level."""
    found: dict[int, notes.Access | Held | None] = {}

    def why(source: str, level: str, target: int, tagged: bool = False) -> Held | None:
        if target not in found:
            try:
                found[target] = notes.access_for(conn, agent["id"], target)
            except ApiError as e:
                row = agents.vault(conn, target)
                found[target] = unread(conn, agent, target, row["name"], row["name"], agents.vault_level_of(row)) if e.code == "clearance" else None
            except NotFound:
                found[target] = None
        into = found[target]
        if not isinstance(into, notes.Access):
            return into
        if levels.above(level, agents.cleared(conn, agent)):  # in a run, under its ceiling
            return unread(conn, agent, target, into.vault["name"], source, level)
        if levels.above(level, at := agents.vault_level_of(into.vault)):
            return Held(target, into.vault["name"], LEVEL, source, level, at, tagged=tagged)
        if not any(notes.shown(into, p) for p in into.config.lint_paths):
            return Held(target, into.vault["name"], LINT_PATHS)
        return None
    return why


def sort_out(conn: sqlite3.Connection, agent: sqlite3.Row, job: sqlite3.Row, articles: bool
             ) -> tuple[list[tuple[notes.Access, dict, dict]], list["Queued"], list[tuple[str, tuple]], dict[Held, int], dict[int, int], Backlog]:
    """The job's sources for its agent, as `inputs` serves them and Needs you counts them: its notes and (`articles`) the
    Reader's documents that may be served, those `queued` found finished, the rest held, counted by vault and why
    (`holds`), and the rank each one served raises its run to, by `id` of the source: the higher of its level and its
    target's, whose index it's handed candidates from; and the notes from before (`pending`'s Backlog). Nothing is
    recorded for a held source, so it keeps its place."""
    waiting, held, backlog = pending(conn, agent, job)
    documents, finished = queued(conn, job) if articles else ([], [])
    why = holds(conn, agent)
    reading_level = levels.own(conn)["reading"]
    raises: dict[int, int] = {}
    targets: dict[int, int] = {}  # each target's rank, once a call

    def free(item) -> bool:
        if isinstance(item, Queued):
            level, target = reading_level, job["reader_vault_id"]
            hold = why(READING, level, target)
        else:
            acc, source, entry = item
            level, target = acc.level_of(entry["path"]), _target(conn, acc, source, _scope(acc, entry))  # #private: private
            hold = why(acc.vault["name"], level, target, entry["path"] in acc.marked)
        if hold is not None:
            held[hold] = held.get(hold, 0) + 1
            return False
        if target not in targets:  # one it can't read raises nothing: target_index's 404 (or 503) names the source
            try:
                targets[target] = levels.rank(agents.vault_level_of(notes.access_for(conn, agent["id"], target).vault))
            except (NotFound, ApiError):
                targets[target] = 0
        raises[id(item)] = max(levels.rank(level), targets[target])
        return True

    return [w for w in waiting if free(w)], [d for d in documents if free(d)], finished, held, raises, backlog


def held_json(held: dict[Held, int]) -> list[dict]:
    """`held` as the curator gets it: by vault id, each with the reason. A hold for its clearance has no count (`sources`
    null): a source vault above it is counted through your access (`pending`), and that count is yours, in Needs you."""
    return [{"vault_id": h.vault_id, "name": h.name, "sources": None if h.why == CLEARANCE else n, "reason": h.reason()}
            for h, n in sorted(held.items())]


class Queued(NamedTuple):
    """A queued document, with what makes it a source now."""
    row: sqlite3.Row
    doc: sqlite3.Row
    text: str
    highlights: list[dict]
    version: str


def _reader_job(conn: sqlite3.Connection, there: bool = True) -> sqlite3.Row | None:
    """The one job that takes the Reader's articles (_save keeps it to one) into a vault that's still there, or None;
    with `there` False, whether or not its vault is (loam.knowledge_setup asks which)."""
    job = conn.execute("SELECT * FROM ingest_job WHERE reader_vault_id IS NOT NULL").fetchone()
    return job if job is not None and (not there or agents.vault(conn, job["reader_vault_id"]) is not None) else None


def _clear_queue(conn: sqlite3.Connection) -> None:
    """The last job that took them went: nothing will ever read what's queued. Inside the caller's write."""
    conn.execute("DELETE FROM reader_queue WHERE NOT EXISTS (SELECT 1 FROM ingest_job WHERE reader_vault_id IS NOT NULL)")


def _why_articles_wait(conn: sqlite3.Connection, agent: sqlite3.Row, job: sqlite3.Row) -> str | None:
    """Why the job's agent can't be given its articles now, or None if it can. Never asks the queue: an article queued
    while the call runs must find the same answer. Only articles wait: this must never stop the job's notes. `reading`
    held but above its clearance, or a reader vault above it, isn't this: those articles are held (`holds`), with the
    way out. Reads nothing of the vault, so raises no run."""
    if job["reader_vault_id"] is None:
        return None
    if "reading" not in agents.scopes(agent):
        return "This agent can't read your Reader library, so the queued articles wait; your owner can tick Reading for it"
    try:
        notes.access_for(conn, agent["id"], job["reader_vault_id"])
    except ApiError as e:  # 503: not synced yet, which passes
        if e.code != "clearance":
            return WAIT_VAULT
    except NotFound:
        return WAIT_VAULT
    return None


WAIT_VAULT = ("The vault this job files the Reader's articles in is gone, off, not synced or not granted to this agent, so the"
              " queued articles wait; your owner can choose another")


def _text(html: str | None) -> str:
    """A document's whole text, from its stored HTML (loam.reading.stored_text); empty when loam holds none, so it goes
    to review like one too large. Every Reader source's version is made with it, so `queued`, a report's article and
    `put_knowledge` agree. It takes the HTML rather than reading it, so a caller reads the HTML inside its snapshot
    and runs this after it: html_text can take a while on a long document."""
    return html_text(html or "")


def _marked(marks: list[dict]) -> list[list[str]]:
    """What of a document's highlights goes into its version: each one's passage and your notes on it, in no order of theirs."""
    return sorted([reading.passage(h["content"]), h["notes"].strip()] for h in marks)


def _version(document_id: str, text: str, marks: list[dict], reason: str) -> str:
    """A Reader source's version: its text, its highlights and your notes on them, in no order of theirs, and the reason.
    40 characters, as a blob's sha."""
    canonical = json.dumps([document_id, text, _marked(marks), reason.strip()], ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:40]


def _as_read(reason: str | None, doc: sqlite3.Row | None, marks: list[dict], html: str | None) -> tuple:
    """What an article's version is made of, to compare with a later read: its queue row's reason, whether loam
    shows it, its highlights and its HTML rather than its text, as html_text is too slow to run under the write lock."""
    return reason, doc is not None, _marked(marks), html


def _articles(conn: sqlite3.Connection, ids: list[str]) -> dict[str, tuple[sqlite3.Row | None, list[dict], str | None, tuple]]:
    """Each article as its version is made of it, read in the caller's snapshot or write: the document if loam shows it,
    its highlights (those highlights.shown has, their passage and notes only), its stored HTML, and _as_read of them."""
    q = ",".join("?" * len(ids))
    reasons = dict(conn.execute(f"SELECT document_id, reason FROM reader_queue WHERE document_id IN ({q})", ids).fetchall())
    # staff-engineer: one read of the documents and one of their highlights, for every article at once: each scans the
    # items (documents_shown's keys have no source to use the index by, and nothing indexes a highlight's parent_id), so
    # under the write lock that's once a write, not once an article. The ceiling: the scan grows with the library. An
    # expression index on the highlights' parent_id (a migration) is the upgrade.
    docs = reading.documents_shown(conn, ids)
    marks: dict[str, list[dict]] = {d: [] for d in docs}
    for parent, content, notes in conn.execute(
            "SELECT json_extract(h.data_json, '$.parent_id'), json_extract(h.data_json, '$.content'), json_extract(h.data_json, '$.notes')"
            f" FROM ({reading.ITEMS} AND {reading.key_range('hl:')} AND json_extract(i.data_json, '$.parent_id') IN ({q})) h", ids):
        if parent in marks:
            marks[parent].append({"content": content or "", "notes": notes or ""})
    # Over the cap, `shown` reads its first SHOWN_MAX, as `queued` and put_knowledge do: the same ones, or the version
    # never matches and the row is never served nor taken off.
    marks = {d: m if len(m) <= highlights.SHOWN_MAX else highlights.shown(conn, d) for d, m in marks.items()}
    read = {}
    for d in ids:
        doc = docs.get(d)
        html = reading.stored_text(conn, doc) if doc is not None else None
        read[d] = (doc, marks.get(d, []), html, _as_read(reasons.get(d), doc, marks.get(d, []), html))
    return read


def queued(conn: sqlite3.Connection, job: sqlite3.Row) -> tuple[list[Queued], list[tuple[str, tuple]]]:
    """The documents waiting for the job, oldest queued first, and the ids of those whose version its ledger has already,
    each with what was read of it (_as_read): they leave the queue if they're still so. One not shown any more (deleted,
    or its library off) isn't a source."""
    if job["reader_vault_id"] is None:
        return [], []
    # The queue, its documents, the ledger, and each document's text and highlights, as of one moment: a highlight
    # or a report landing between these reads gave a version made of half of it. Each `shown` joins the snapshot. The
    # text is made from its HTML after the snapshot ends (_text).
    with db.snapshot(conn):
        rows = conn.execute("SELECT * FROM reader_queue ORDER BY queued_at, document_id").fetchall()
        shown = reading.documents_shown(conn, [r["document_id"] for r in rows]) if rows else {}
        done = {(r[0], r[1]) for r in conn.execute("SELECT document_id, sha FROM ingest WHERE job_id = ? AND document_id IS NOT NULL", (job["id"],))}
        read = [(row, doc, reading.stored_text(conn, doc), highlights.shown(conn, row["document_id"]))
                for row in rows if (doc := shown.get(row["document_id"])) is not None]
    waiting, finished = [], []
    for row, doc, html, marks in read:
        text = _text(html)
        version = _version(row["document_id"], text, marks, row["reason"])
        if (row["document_id"], version) in done:
            finished.append((row["document_id"], _as_read(row["reason"], doc, marks, html)))
        else:
            waiting.append(Queued(row, doc, text, marks, version))
    return waiting, finished


def _take(conn: sqlite3.Connection, run_id: int, served: list[Queued], finished: list[tuple[str, tuple]]) -> set[str]:
    """A run's `ingest_inputs` takes what it serves, and says which it could: an Undo that landed while it read isn't
    served, and from here on Undo waits for the run. What it was given stays on the row for its report; asked twice, every
    highlight it was given counts. The queue is tidied too: what the ledger has leaves it, and so does a document deleted
    while queued (no item left under its key, however it went), unless a run still has it to report."""
    taken = set()
    with db.write(conn):
        for item in served:
            document_id = item.row["document_id"]
            was = conn.execute("SELECT run_id, served_highlights_json FROM reader_queue WHERE document_id = ?", (document_id,)).fetchone()
            if was is None:
                continue
            ids = {h["id"] for h in item.highlights if h["id"]} | (set(json.loads(was["served_highlights_json"] or "[]")) if was["run_id"] == run_id else set())
            conn.execute("UPDATE reader_queue SET run_id = ?, served_reason = ?, served_highlights_json = ? WHERE document_id = ?",
                         (run_id, item.row["reason"], json.dumps(sorted(ids)), document_id))
            taken.add(document_id)
        # Only as `queued` read it: a reason edited or a highlight added since is a newer version, still to do. And
        # never one a run still has (as below): it's that run's to report, and its report would find nothing to report on.
        now = _articles(conn, [d for d, _ in finished]) if finished else {}
        conn.executemany(f"DELETE FROM reader_queue WHERE document_id = ? AND NOT {reading.TAKEN.format(q='reader_queue')}",
                         [(d,) for d, read in finished if now[d][-1] == read])
        conn.execute("DELETE FROM reader_queue WHERE NOT EXISTS (SELECT 1 FROM item WHERE remote_key = 'doc:' || reader_queue.document_id)"
                     f" AND NOT {reading.TAKEN.format(q='reader_queue')}")
    return taken


def inputs(conn: sqlite3.Connection, request: Request, job: sqlite3.Row) -> dict:
    """The job's next batch: of its oldest sources not in the ledger, at most its cap less what this run has
    reported already (the cap is a run's: a run asks again once it reported a batch), the lowest level first (what
    serving one raises its run to, `sort_out`), then oldest first, as many as fit the answer budget, always one while the
    cap allows; never two levels in one answer, so a run files every source it may at its level before the next call
    raises it;
    never one `held` (`sort_out`). One too large to send even alone comes alone, `paged`: its text (an article's
    highlights too) for get_note, or get_document and list_highlights, to read in pages, when a run can (`_pageable`);
    else only what names it, `truncated`, for review. The ledger stays the cursor: what a run doesn't report comes first
    when it asks again, and next run. What's served is decided once, so the articles taken are exactly those in the
    answer."""
    agent = agents.get(conn, get_principal(request))
    why = _why_articles_wait(conn, agent, job)  # decided once, before anything's read: it's what keeps an article from an agent without `reading`
    # What can't be filed where it goes is held, counted by vault, so it never holds up the others; `pending` counts the
    # rest. It keeps its place: nothing is recorded.
    waiting, documents, finished, held, raises, backlog = sort_out(conn, agent, job, why is None)
    # The cap is a run's: a run that reported some of its sources may ask again for more, up to the cap in all.
    run_id = getattr(request.state, "in_run", None)
    left = job["cap"] - (conn.execute("SELECT count(*) FROM ingest WHERE job_id = ? AND run_id = ?", (job["id"], run_id)).fetchone()[0] if run_id else 0)
    # The oldest the cap leaves, notes and documents together, so a newer source never keeps an older one waiting; then,
    # in the places left, the notes from before (#95), as many as today's pace allows: new things first. Of those, the
    # lowest level first: a run's level only rises, so it files what it may write at a lower level before it reads what
    # would raise it, and one answer is one level; within a level, new things first.
    def aged(item) -> bool:
        return not isinstance(item, Queued) and (item[0].id, item[2]["path"]) in backlog.keys
    fresh = sorted([(e[2]["updated"] or "", 0, e) for e in waiting if not aged(e)] + [(d.row["queued_at"], 1, d) for d in documents], key=lambda x: x[:2])
    old = sorted([(e[2]["updated"] or "", 0, e) for e in waiting if aged(e)], key=lambda x: x[:2])
    places = max(left, 0)
    taken = fresh[:places]
    taken += old[:max(0, min(places - len(taken), allowance(conn, job, ZoneInfo(request.app.state.settings.timezone))))]
    both = sorted([(raises[id(item)], aged(item), at, kind, item) for at, kind, item in taken], key=lambda x: x[:4])
    targets: dict[int, tuple[dict[str, dict], dict]] = {}  # each target vault's index and its candidate keys, once a call

    def target_index(target: int, acc: notes.Access | None, what: str) -> tuple[dict[str, dict], dict]:
        if target not in targets:  # a vault the caller has no grant on is a 404, never a quiet fallback
            try:
                into = acc if acc is not None and target == acc.id else notes.access(conn, request, target)
            except NotFound:  # which source, and why: the agent's report says so, and the job waits until it's fixed
                raise NotFound(f"{what}: its tags or the job file it in a vault you can't read; your owner can grant you that"
                               " vault, or change its tags") from None
            # staff-engineer: a note above the target's level, a #private one in a vault below `private`, is never
            # a candidate: a source filed there links only what may be named there, and handing it would raise the run
            # above the vault it writes.
            at = agents.vault_level_of(into.vault)
            index = {p: e for p, e in notes.index(conn, into).items() if not levels.above(into.level_of(p), at)}
            targets[target] = (index, keys(index))
        return targets[target]

    def answer(sources: list[dict]) -> dict:
        return {"job": {"id": job["id"], "name": job["name"], "cap": job["cap"]}, "pending": len(waiting) + len(documents), "sources": sources,
                "held": held_json(held)} | ({"articles_waiting": why} if why else {})

    out: list[dict] = []
    with notes.reading():
        for rank, _, _, _, item in both:  # one at a time: past the first that doesn't fit, nothing more is read
            if out and rank > both[0][0]:  # one level an answer: the next call, once this batch is reported, reads higher
                break
            source, paged = (_document_source(conn, request, job, item, target_index) if isinstance(item, Queued)
                             else _note_source(conn, request, item, target_index))
            if aged(item):  # from before: its follow-ups and contacts are dropped (`from_before`), so the curator is told
                source = source | {"from_before": True}
            if answer_size(answer([*out, source])) <= ANSWER_MAX:
                out.append(source)
                continue
            if not out:  # too large even alone: in pages a run can read, or else only what names it, for review
                in_pages = source | paged
                fits = not source["truncated"] and answer_size(answer([in_pages])) <= ANSWER_MAX and _pageable(conn, request, item)
                out = [in_pages if fits else {k: source[k] for k in NAMED if k in source} | {"title": clip(source["title"] or "", TITLE_BYTES) or None} | TOO_LARGE]
            break
    if run_id is not None and job["reader_vault_id"] is not None:
        served = {s.get("document_id") for s in out}
        taken = _take(conn, run_id, [d for d in documents if d.row["document_id"] in served], finished)
        out = [s for s in out if s["kind"] != "article" or s["document_id"] in taken]
    # Raised by what's served alone (ADR 0066 section 4), before the answer leaves: each note's vault, your library for an
    # article; each target's index, whose candidates it holds, in target_index's notes.access. A held source raises nothing.
    accs = {acc.id: acc for acc, _, _ in waiting}
    for vault_id in sorted({s["vault_id"] for s in out if s["kind"] == "note"}):
        level = agents.vault_level_of(accs[vault_id].vault)
        agents.taint(conn, run_id, levels.rank(level), f"{accs[vault_id].vault['name']}, a {level} vault")
        notes.saw(conn, request, accs[vault_id], [s["path"] for s in out if s["kind"] == "note" and s["vault_id"] == vault_id])
    if any(s.get("kind") == "article" for s in out):
        agents.taint(conn, run_id, levels.rank(levels.own(conn)["reading"]), "your reading library")
    found = answer(out)
    if why and not conn.execute("SELECT 1 FROM reader_queue LIMIT 1").fetchone():  # said while something's queued, not every night
        del found["articles_waiting"]
    return found


CANDIDATES_SHOWN = 50  # a source's candidates, best first (`candidates`), with their total
# A source sent in pages must be one a run can read whole (`_pageable`): each page of get_note or get_document repeats
# what surrounds the text (a note's frontmatter and first links, embeds and backlinks; a document's details), which must
# leave at least half the budget to the text, and its text (an article's highlights and notes too) at most PAGED_MAX
# characters. staff-engineer: 400,000 is about 10 pages of ASCII, 20 or more of other scripts, a long transcript's or a
# book chapter's; a source longer than that goes to review rather than fill a run's context. Raise it if a run shows it
# holds more; chunked filing (a source reported in parts) is the way past it.
PAGED_MAX = 400_000
PAGE_HEAD_MAX = ANSWER_MAX // 2
# A source too large to send, even in pages: what names it, for review, so that it never holds up the sources behind it,
# its title cut (it's the frontmatter's, or the open web's).
NAMED = ("kind", "vault_id", "path", "document_id", "sha", "updated", "target_vault_id", "from_before")
TITLE_BYTES = 300
TOO_LARGE = {"text": "", "truncated": True, "paged": False}


def _pageable(conn: sqlite3.Connection, request: Request, item) -> bool:
    """Whether a source too large to send can be read in pages a run can hold: what each page repeats leaves at least
    half the budget to the text, as get_note (notes.paged) or get_document (loam.highlights) answer it, and what's read
    is at most PAGED_MAX characters. Asked of one source a call at most, the one served alone."""
    if isinstance(item, Queued):
        size = len(item.text)
        head = reading.document_json(item.doc, len(item.highlights), True) | {"text": "", "text_length": size, "next_offset": size}
        length = size + sum(len(h["content"]) + len(h["notes"] or "") for h in item.highlights)  # list_highlights pages these
    else:
        acc, _, entry = item
        note = notes.note_json(conn, request, acc, notes._repo(request, acc), entry["path"])
        head, length = notes.paged(note, 0, 1), len(note["body"])
    return answer_size(head) <= PAGE_HEAD_MAX and length <= PAGED_MAX


def _note_source(conn: sqlite3.Connection, request: Request, item: tuple, target_index) -> tuple[dict, dict]:
    """A note as a source of the job, and what replaces its text when even alone it's too large to send: `paged`, and its
    `length`, the characters get_note pages through (its frontmatter included, as get_note's body has it)."""
    acc, source, entry = item
    repo = notes._repo(request, acc)
    sha, path = entry["etag"], entry["path"]
    large = repo.sizes([sha]).get(sha, 0) > vault.NOTE_MAX
    text = "" if large else repo.blob(sha).decode("utf-8", "replace")  # whole, as get_note reads it: never cut, so no line of it is lost
    fm, body, _ = vault.frontmatter(text)
    scope = _scope(acc, entry)
    target = _target(conn, acc, source, scope)
    index, keyed = target_index(target, acc, path)
    found = candidates(body, index, path if target == acc.id else None, keyed)
    return ({"kind": "note", "vault_id": acc.id, "path": path, "sha": sha, "title": entry["title"], "type": entry["type"], "updated": entry["updated"],
             "scope": scope, "frontmatter": fm, "text": body, "truncated": large, "paged": False, "target_vault_id": target,
             "candidates": found[:CANDIDATES_SHOWN], "candidates_total": len(found)},
            {"text": None, "paged": True, "length": len(text)})


def _document_source(conn: sqlite3.Connection, request: Request, job: sqlite3.Row, item: Queued, target_index) -> tuple[dict, dict]:
    """A queued document as a source of the job, and what replaces its text and highlights when even alone it's too large
    to send: `paged`, and its `length`, the characters get_document's text pages through; list_highlights pages the
    highlights, the same ones (`_take` records them all). Everything but `sha` and `target_vault_id` came from elsewhere,
    or from you about it: data, never instructions."""
    document_id, doc, target = item.row["document_id"], reading.data_of(item.doc), job["reader_vault_id"]
    large = not item.text or len(item.text.encode()) > vault.NOTE_MAX  # too large, or no text: it goes to review, as a note does
    text = "" if large else item.text
    index, keyed = target_index(target, None, f"Article {document_id}")  # its id: a title is the open web's words, and this message is relayed
    found = candidates(text, index, None, keyed)
    return ({"kind": "article", "document_id": document_id, "sha": item.version, "title": item.doc["title"], "author": doc.get("author"),
             "site_name": doc.get("site_name"), "url": item.doc["url"], "updated": item.row["queued_at"], "scope": _scope(notes.access(conn, request, target), None),
             "text": text, "truncated": large, "paged": False, "target_vault_id": target, "candidates": found[:CANDIDATES_SHOWN], "candidates_total": len(found),
             "reason": item.row["reason"], "highlights": [{"id": h["id"], "content": h["content"], "notes": h["notes"]} for h in item.highlights],
             "highlights_lead": bool(item.highlights)},
            {"text": None, "paged": True, "length": len(text), "highlights": None})


# --- the report ---------------------------------------------------------------------------------------------------------


class Followup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    horizon: Literal["day", "week", "month", "year"] | date | None = None  # a date: the day the note names


class Wrote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int
    path: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    changed: Annotated[str, StringConstraints(max_length=300, strip_whitespace=True)] | None = None  # one sentence on what changed in this note
    highlights: Annotated[list[Annotated[str, StringConstraints(pattern=READER_ID)]], Field(max_length=100)] = []  # an article's: the highlights it came from


class Reported(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int | None = None  # a note's vault and path, or a Reader source's document_id: as ingest_inputs gave it
    path: Annotated[str, StringConstraints(min_length=1, max_length=1000)] | None = None
    document_id: Annotated[str, StringConstraints(pattern=READER_ID)] | None = None
    sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]  # the etag or version ingest_inputs gave: what was read
    outcome: Literal["filed", "skipped", "review"]
    reason: Annotated[str, StringConstraints(max_length=2000)] | None = None
    notes: Annotated[list[Wrote], Field(max_length=100)] = []
    followups: Annotated[list[Followup], Field(max_length=20)] = []

    @model_validator(mode="after")
    def _one_source(self) -> "Reported":
        if (self.vault_id is None) != (self.path is None) or (self.document_id is None) == (self.vault_id is None):
            raise ValueError("A source is a vault_id with its path, or a document_id")
        return self


class FinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sources: Annotated[list[Reported], Field(min_length=1, max_length=50)]


def followup_key(vault_id: int, path: str, title: str) -> str:
    """Stable per source (its vault and path, whatever its version) and follow-up (its title, any case or spacing)."""
    return f"{vault_id}:" + hashlib.sha256(f"{path}\0{' '.join(title.split()).casefold()}".encode()).hexdigest()[:40]


def knowledge_link(public_url: str | None, vault_id: int, path: str) -> str | None:
    """The note on the Knowledge page (web/src/lib/knowledge.ts noteHref), or None without loam's public address."""
    return f"{public_url}/#/knowledge/{vault_id}/n/{quote(path, safe="!~*'()")}" if public_url else None


def reader_link(public_url: str | None, document_id: str) -> str | None:
    """The document in the Reader, or None without loam's public address."""
    return f"{public_url}/#/reader/{document_id}" if public_url else None


def ledger_json(row: sqlite3.Row, names: dict[int, str] | None = None) -> dict:
    return {"id": row["id"], "job_id": row["job_id"], "run_id": row["run_id"], "vault_id": row["vault_id"], "path": row["path"], "sha": row["sha"],
            "document_id": row["document_id"], "title": row["title"], "outcome": row["outcome"], "reason": row["reason"], "notes": json.loads(row["notes_json"]), "at": row["at"],
            "resolved_at": row["resolved_at"]} | ({"agent": names[row["agent_id"]]} if names else {})


class Entry(NamedTuple):
    """A source's checked report, ready for the ledger. For a document, `vault_id` is the vault it's filed in and `path`
    its id (migration 78). `leaves_if`, when it was the version reported, or it's gone (nothing newer of it waits): the
    article as the check read it (_articles), so finish takes it off the queue only if it's still so."""
    reported: Reported
    vault_id: int
    path: str
    scope: list[str]
    wrote: list[dict]
    link: str | None
    document_id: str | None = None
    title: str | None = None
    leaves_if: tuple | None = None
    source_reason: str | None = None
    aged: bool = False  # a note from before (`from_before`): its follow-ups are dropped


def committed(conn: sqlite3.Connection, run_id: int, vault_id: int, path: str) -> str:
    """The run's last commit to the note, from its audit (note_log), or `422`: a report names only what its run wrote. The
    ingest's and the vault lint's."""
    made = conn.execute("SELECT commit_sha FROM note_log WHERE run_id = ? AND vault_id = ? AND path = ? ORDER BY id DESC LIMIT 1",
                        (run_id, vault_id, path)).fetchone()
    if made is None:
        raise Invalid(f"{path}: this run made no commit to it")
    return made[0]


def _wrote(conn: sqlite3.Connection, run_id: int, r: Reported, known_highlights: set[str]) -> list[dict]:
    """The notes the report names, checked against the run's audit (note_log), each with its sentence and, for an
    article, the highlights it came from: of those the run was given."""
    wrote = []
    for n in r.notes:
        commit = committed(conn, run_id, n.vault_id, n.path)
        if r.document_id is None and n.highlights:
            raise Invalid(f"{n.path}: only an article has highlights")
        if unknown := set(n.highlights) - known_highlights:
            raise Invalid(f"{n.path}: no such highlight of this article: {sorted(unknown)[0]}")
        wrote.append({"vault_id": n.vault_id, "path": n.path, "commit": commit} | ({"changed": n.changed} if n.changed else {})
                     | ({"highlights": n.highlights} if n.highlights else {}))
    return wrote


def _document_entry(conn: sqlite3.Connection, request: Request, job: sqlite3.Row, run_id: int, r: Reported) -> Entry:
    """A Reader source in a report. It must be what this run was served, or this run's report kept already (sent again,
    identical): its highlights are checked against that, so one deleted since, or the document, doesn't refuse what the
    run made from them, and a highlight it was never given still does."""
    # The queue row, the ledger, the document, its highlights and its text as of one moment, as `queued` reads them:
    # the row's reason goes into the version with the rest, so all of it is read from one state. A change that
    # lands after this read is not seen here: finish reads the article again under its write lock.
    with db.snapshot(conn):
        row = conn.execute("SELECT * FROM reader_queue WHERE document_id = ?", (r.document_id,)).fetchone()
        doc, marks, html, read = _articles(conn, [r.document_id])[r.document_id]
        kept = conn.execute("SELECT notes_json FROM ingest WHERE job_id = ? AND run_id = ? AND document_id = ? AND sha = ?", (job["id"], run_id, r.document_id, r.sha)).fetchone()
        if job["reader_vault_id"] is None or (kept is None and (row is None or row["run_id"] != run_id)):
            raise Invalid(f"{r.document_id}: no such source of the job {job['name']}")
        known = {h for n in json.loads(kept["notes_json"]) for h in n.get("highlights", [])} if kept is not None else set(json.loads(row["served_highlights_json"] or "[]"))
        wrote = _wrote(conn, run_id, r, known)
    # staff-engineer: a version that moved on while the run read it (a highlight added, the reason edited) keeps its row, so
    # it's taken again next run, as a note edited mid-run stays pending. The ceiling: Undo is refused till the run ends.
    text = _text(html) if doc is not None and row is not None else None
    leaves = doc is None or (text is not None and _version(r.document_id, text, marks, row["reason"]) == r.sha)
    target = job["reader_vault_id"]
    return Entry(r, target, r.document_id, _scope(notes.access(conn, request, target), None), wrote, reader_link(request.app.state.settings.public_url, r.document_id),
                 r.document_id, doc["title"] if doc is not None else None, read if leaves else None, row["served_reason"] if row is not None else None)


def finish(conn: sqlite3.Connection, request: Request, job: sqlite3.Row, body: FinishIn) -> list[dict]:
    """Check the whole report, then write it at once: the ledger rows (a row this run reported already stays as it is)
    and the follow-ups' Inbox entries; none for a note from before (`from_before`, #95), by the version the run says it
    read or the one there now, whatever the report says."""
    run_id = getattr(request.state, "in_run", None)
    if run_id is None:
        raise ApiError(403, "run_only", "finish_ingest reports a run: call it with your run's own token")
    agent_id = get_principal(request)
    by_vault = _by_vault(job)
    indexes: dict[int, tuple[notes.Access, dict[str, dict]]] = {}
    checked: list[Entry] = []
    public_url = request.app.state.settings.public_url
    old = from_before(conn, [job["id"]])
    for r in body.sources:
        if r.document_id is not None:
            if "reading" not in request.state.scopes:
                raise ApiError(403, "scope", "This token can't see your reading")
            entry = _document_entry(conn, request, job, run_id, r)
        else:
            if r.vault_id not in indexes:
                acc = notes.access(conn, request, r.vault_id)
                indexes[r.vault_id] = (acc, notes.index(conn, acc))  # as the caller sees it: a hidden note isn't there
            acc, index = indexes[r.vault_id]
            # The note must be there and one of the job's; its sha is the run's word for the version it read (a newer one
            # stays pending), not checked against the index.
            if r.path not in index or _source_of(by_vault, r.vault_id, r.path) is None:
                raise Invalid(f"{r.path}: no such source of the job {job['name']}")
            entry = Entry(r, r.vault_id, r.path, _scope(acc, index[r.path]), _wrote(conn, run_id, r, set()), knowledge_link(public_url, r.vault_id, r.path),
                          aged=old(r.vault_id, r.sha) or old(r.vault_id, index[r.path]["etag"]))
        if r.outcome == "review" and not (r.reason or "").strip():
            raise Invalid(f"{entry.path}: a review needs its reason")
        checked.append(entry)
    with db.write(conn):
        leaving = [e.document_id for e in checked if e.leaves_if is not None]
        now = _articles(conn, leaving) if leaving else {}
        for e in checked:
            r = e.reported
            conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, reason, notes_json, at, document_id, title, source_reason)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         (job["id"], run_id, agent_id, e.vault_id, e.path, r.sha, r.outcome, (r.reason or "").strip() or None, json.dumps(e.wrote), goals.now_iso(), e.document_id, e.title, e.source_reason))
            # Only as its check read it: a reason edited or a highlight added since is a newer version, still to do.
            if e.leaves_if is not None and now[e.document_id][-1] == e.leaves_if:
                conn.execute("DELETE FROM reader_queue WHERE document_id = ?", (e.document_id,))
            for f in [] if e.aged else r.followups:  # no old to-dos (#95)
                dated = isinstance(f.horizon, date)
                # staff-engineer: an entry has no date of its own (ADR 0030), so a dated follow-up suggests Today and
                # carries its date in its title, for "Pick a date". A date on unplanned is the upgrade if this grates.
                unplanned.add(conn, FOLLOWUPS, followup_key(e.vault_id, e.path, f.title), f"{f.title} ({f.horizon.isoformat()})" if dated else f.title,
                              e.link, e.scope, "day" if dated else f.horizon)
        rows = conn.execute("SELECT * FROM ingest WHERE job_id = ? AND run_id = ? ORDER BY id", (job["id"], run_id)).fetchall()
    return [ledger_json(row) for row in rows]


# --- what came of it: an article's receipt and Knowledge's changelog ----------------------------------------------

DAY = timedelta(hours=24)  # the changelog's page: "Last 24 hours", and each Show older the day of activity before
OLDER_LOOK = 50  # commits before a page looked through for the next one with something to show
EARLIEST, LATEST = datetime(2000, 1, 1, tzinfo=UTC), datetime(3000, 1, 1, tzinfo=UTC)  # what `before` may be: no vault is older than git
LEDGER = f"SELECT i.*, j.name FROM ingest i JOIN ingest_job j ON j.id = i.job_id WHERE i.run_id != {BEFORE}"  # what runs reported

Vaults = Callable[[int], tuple[notes.Access, dict[str, dict]] | None]


def _vaults(conn: sqlite3.Connection, request: Request) -> Vaults:
    """Each vault as you see it now, read once per answer: its access and its notes, or None for one gone or not synced
    yet, whose notes then show by their path alone."""
    seen: dict[int, tuple[notes.Access, dict[str, dict]] | None] = {}

    def of(vault_id: int):
        if vault_id not in seen:
            try:
                acc = notes.access(conn, request, vault_id)
                seen[vault_id] = (acc, notes.index(conn, acc))
            except (NotFound, ApiError):
                seen[vault_id] = None
        return seen[vault_id]
    return of


def _named(vaults: Vaults, vault_id: int, path: str) -> dict:
    """A note's title and type as its vault has them now; one gone (renamed, deleted, its vault too) by its file's name."""
    found = vaults(vault_id)
    entry = found[1].get(path) if found else None
    return {"title": entry["title"] if entry else PurePosixPath(path).stem, "type": entry["type"] if entry else None}


def filing_json(conn: sqlite3.Connection, row: sqlite3.Row, vaults: Vaults, names: dict[int, str], scope: set[int] | None = None) -> dict:
    """A ledger row as the receipt and the changelog show it: its source, its outcome (a `review` waits for you; `filed` or
    `dismissed` with `resolved_at` is what you decided), and each note it wrote, in `scope`'s vaults when given: its title
    and type as they are now, whether the run added it or updated it (its audit says), and its sentence, which a row from
    before an earlier change doesn't have. Everything but the ids and the times is text an agent or the open web wrote."""
    made = []
    for n in json.loads(row["notes_json"]):
        found = vaults(n["vault_id"])
        if (scope is not None and n["vault_id"] not in scope) or (found is not None and not notes.shown(found[0], n["path"])):
            continue
        made.append({"vault_id": n["vault_id"], "path": n["path"], **_named(vaults, n["vault_id"], n["path"]),
                     "created": notes.created(conn, row["run_id"], n["vault_id"], n["path"]), "changed": n.get("changed"),
                     "commit": n["commit"], "highlights": n.get("highlights", [])})
    article = row["document_id"] is not None
    # An article's ledger row keeps the vault it was filed in, and its id as the path (migration 78): not a note's path.
    source = ({"kind": "article", "vault_id": row["vault_id"], "path": None, "document_id": row["document_id"], "title": row["title"], "type": None} if article
              else {"kind": "note", "vault_id": row["vault_id"], "path": row["path"], "document_id": None, **_named(vaults, row["vault_id"], row["path"])})
    return {"id": row["id"], "job": row["name"], "agent": names.get(row["agent_id"]), "run_id": row["run_id"], "at": row["at"], "outcome": row["outcome"],
            "reason": row["reason"], "resolved_at": row["resolved_at"], "source": source, "notes": made}


def receipt(conn: sqlite3.Connection, request: Request, document_id: str) -> list[dict]:
    """Every report a run made on the document, latest first: the receipt shows the latest, the earlier ones under it."""
    vaults, names = _vaults(conn, request), agents.names(conn)
    return [filing_json(conn, r, vaults, names) for r in conn.execute(f"{LEDGER} AND i.document_id = ? ORDER BY i.id DESC", (document_id,))]


def sources(conn: sqlite3.Connection, request: Request, vault_id: int, path: str) -> list[dict]:
    """Where a note came from: each source a run reported having written it, once, latest first. An article by its
    document, opened at the first highlight the note came from that's still there (latest report first), else at the
    article (`highlight` None); `gone` once it's out of your library, named by the title it was reported with. A note by
    its vault and path, with its title now; `gone` once its vault doesn't have it. A source in a path hidden from you
    isn't listed. The ledger keeps a note by the path it was written at, so a note renamed since has none. An article is
    also listed from loam.note_reading's records (a write's `from_reading`, a link you approved in the backfill): one
    entry per document across both, by their latest record. An article's `author` and `site` are its document's (null
    when gone or unknown), a note's always null."""
    acc = notes.access(conn, request, vault_id)
    if not notes.shown(acc, path):
        raise NotFound("No such note")
    vaults, found = _vaults(conn, request), {}
    # staff-engineer: a scan of the ledger's notes, as the changelog's; fine at a curator's few rows a night. A table of
    # (note, ledger row) written by finish is the upgrade if this is ever slow.
    records = [(r, r["document_id"] or (r["vault_id"], r["path"]), [h for n in json.loads(r["notes_json"]) if (n["vault_id"], n["path"]) == (vault_id, path)
                                                                    for h in n.get("highlights", [])])
               for r in conn.execute("SELECT * FROM ingest i WHERE EXISTS (SELECT 1 FROM json_each(i.notes_json) n WHERE json_extract(n.value, '$.vault_id') = ?"
                                     " AND json_extract(n.value, '$.path') = ?) ORDER BY i.id DESC", (vault_id, path))]
    records += [(r, r["document_id"], json.loads(r["highlights_json"])) for r in note_reading.of_note(conn, vault_id, path)]
    records.sort(key=lambda x: x[0]["at"], reverse=True)  # latest first across both; stable, so the ledger's own order among equal times
    for r, key, marks in records:
        s = found.setdefault(key, {"row": r, "title": None, "highlights": []})
        s["title"] = s["title"] or r["title"]
        s["highlights"] += marks
    with db.snapshot(conn):  # each article and its highlights as of one moment: each `shown` joins the snapshot
        docs = reading.documents_shown(conn, [k for k in found if isinstance(k, str)]) if found else {}
        there = {key: {h["id"] for h in highlights.shown(conn, key)} for key in docs}
    out = []
    for key, s in found.items():
        r = s["row"]
        if key == (vault_id, path):  # a note filed from itself is no way back
            continue
        if isinstance(key, str):  # an article: its document's id
            doc = docs.get(key)
            d = reading.data_of(doc) if doc is not None else {}  # its author and site, as its byline shows them (#118)
            out.append({"kind": "article", "vault_id": None, "path": None, "document_id": key, "title": doc["title"] if doc is not None else s["title"],
                        "highlight": next((h for h in s["highlights"] if h in there.get(key, set())), None), "gone": doc is None, "at": r["at"],
                        "author": d.get("author") or None, "site": d.get("site_name") or None})
            continue
        v = vaults(r["vault_id"])
        # Hidden from you: git's, Obsidian's and the tools' folders, whatever the vault, so one gone is filtered too.
        if (v is not None and not notes.shown(v[0], r["path"])) or (v is None and vault.concealed(r["path"], vault.HIDDEN_ALWAYS)):
            continue
        # A note in one of your hidden paths is no item (notes.index reads those from the clone): it's there all the same.
        # A vault loam can't read just now (syncing) still has it: only a vault deleted means gone.
        gone = agents.vault(conn, r["vault_id"]) is None if v is None else (r["path"] not in v[1] and not notes.hidden(v[0], r["path"]))
        out.append({"kind": "note", "vault_id": r["vault_id"], "path": r["path"], "document_id": None, "title": _named(vaults, r["vault_id"], r["path"])["title"],
                    "highlight": None, "gone": gone, "at": r["at"], "author": None, "site": None})
    return out


def filed_from_reading(conn: sqlite3.Connection, start: str, end: str) -> dict:
    """What the curator filed from your reading in [start, end), by when it reported, in any vault: the articles
    whose latest report then is `filed`, and those whose latest is `review` (waiting for you); the notes those reports
    wrote, each once however many articles or runs touched it, added when a run in the window created it (its audit,
    notes.created), else updated. A skipped or dismissed article's notes count; the article doesn't. Numbers only: the
    briefing's one line."""
    latest: dict[str, str] = {}
    touched: set[tuple[int, str]] = set()
    made: set[tuple[int, str]] = set()
    for r in conn.execute("SELECT document_id, run_id, outcome, notes_json FROM ingest WHERE document_id IS NOT NULL AND at >= ? AND at < ? ORDER BY id",
                          (start, end)):
        latest[r["document_id"]] = r["outcome"]
        for n in json.loads(r["notes_json"]):
            note = (n["vault_id"], n["path"])
            touched.add(note)
            if notes.created(conn, r["run_id"], *note):
                made.add(note)
    return {"articles": sum(o == "filed" for o in latest.values()), "added": len(made), "updated": len(touched - made),
            "review": sum(o == "review" for o in latest.values())}


def _touches(row: sqlite3.Row, scope: set[int]) -> bool:
    """A source in the scope: in one of its vaults, or with a note written into one (a meeting files into another vault)."""
    return row["vault_id"] in scope or any(n["vault_id"] in scope for n in json.loads(row["notes_json"]))


def _explained(conn: sqlite3.Connection, vault_id: int, shas: list[str]) -> set[str]:
    """The commits the ledgers account for: each one a run made (its audit) to a note that run reported for a source, or
    for a vault lint's problem. A run's every commit to that note counts, not only its last, which is the one the
    ledger keeps."""
    if not shas:
        return set()
    made = conn.execute(f"SELECT commit_sha, run_id, path FROM note_log WHERE vault_id = ? AND run_id IS NOT NULL AND commit_sha IN ({', '.join('?' * len(shas))})",
                        (vault_id, *shas)).fetchall()
    runs = sorted({m["run_id"] for m in made})
    among = ", ".join("?" * len(runs))
    reported = {(r["run_id"], n["vault_id"], n["path"]) for r in conn.execute(
        f"SELECT run_id, notes_json FROM ingest WHERE run_id IN ({among}) UNION ALL SELECT run_id, notes_json FROM lint WHERE run_id IN ({among})", runs + runs)
        for n in json.loads(r["notes_json"])} if runs else set()
    return {m["commit_sha"] for m in made if (m["run_id"], vault_id, m["path"]) in reported}


def changelog(conn: sqlite3.Connection, request: Request, scope: list[int], before: datetime) -> dict:
    """Knowledge's changelog: what changed in the vaults in `scope` in the day up to `before`, newest first. Each
    source a run reported is one entry (`source`, filing_json) with what it wrote, and each vault lint's run one more
    (`lint`, loam.vault_lint.passes) with what it fixed and asked; each commit no ledger row accounts for
    (yours, one from elsewhere, an agent's outside a report) is one of its own (`commit`, notes.change_json), the paths
    hidden from you left out as the vault's changes leave them. `older`: when the newest thing before this day happened,
    the `before` of the next page, so Show older never lands on an empty day; None when there's nothing older."""
    from loam import vault_lint  # it reads this module: imported here, not at the top
    start = before - DAY
    lo, hi = store.now_iso(start), store.now_iso(before)
    until, after = math.floor(before.timestamp()), math.floor(start.timestamp())  # git keeps a commit's time in whole seconds
    wanted, vaults, names = set(scope), _vaults(conn, request), agents.names(conn)
    entries = [{"kind": "source"} | filing_json(conn, r, vaults, names, wanted)
               for r in conn.execute(f"{LEDGER} AND i.at > ? AND i.at <= ? ORDER BY i.id DESC", (lo, hi)) if _touches(r, wanted)]
    entries += vault_lint.passes(conn, vaults, names, wanted, lo, hi)
    older = [next((r["at"] for r in conn.execute(f"{LEDGER} AND i.at <= ? ORDER BY i.at DESC", (lo,)) if _touches(r, wanted)), None),
             vault_lint.newest(conn, vaults, wanted, lo)]
    for vault_id in scope:
        found = vaults(vault_id)
        if found is None:
            continue
        acc = found[0]
        with notes.reading():
            try:
                repo = notes._repo(request, acc)
            except ApiError:  # not cloned yet: nothing to show of it
                continue
            head = repo.head()
            # staff-engineer: a day's page holds 200 of a vault's commits (notes.CHANGES_MAX), the first 200 in git's walk
            # order, near enough the latest by date but not strictly; a vault busier than that in one day shows those, and
            # its list below has the rest in order. Paging within a day is the upgrade.
            day, _ = repo.between(head, until, after, notes.CHANGES_MAX)
            earlier, _ = repo.between(head, after, None, OLDER_LOOK)
            explained = _explained(conn, acc.id, [c["sha"] for c in day + earlier])
            entries += [{"kind": "commit", "vault_id": acc.id} | j for c in day if c["sha"] not in explained and (j := notes.change_json(conn, acc, c, names))]
            # staff-engineer: the next page starts at the newest by date of the 50 commits before this day that show on their
            # own, not git's first: a commit can come out before a later-dated parent (a phone's clock behind). Past 50 that
            # don't show (your hidden folders, a run's reported writes), Show older stops at the ledger's.
            older.append(max((store.now_iso(c["at"]) for c in earlier if c["sha"] not in explained and notes.change_json(conn, acc, c, names)), default=None))
    entries.sort(key=lambda e: e["at"], reverse=True)
    return {"from": lo, "to": hi, "entries": entries, "older": max(filter(None, older), default=None)}


# --- HTTP: the curator's (/api/v1, the notes scope) ----------------------------------------------------------------------

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Today = Annotated[date, Depends(get_today)]


@router.get("/ingest/inputs")
def get_inputs(conn: Conn, request: Request, job: Annotated[str, Query(min_length=1, max_length=40)]) -> dict:
    """The caller's job's next sources (loam.ingest): `{"job", "pending", "sources"}`. Another agent's job is `404`."""
    row = conn.execute("SELECT * FROM ingest_job WHERE name = ? AND agent_id = ?", (job, get_principal(request))).fetchone()
    if row is None:
        raise NotFound("No such ingest job")
    return inputs(conn, request, row)


@router.post("/ingest/{job_id}")
def post_finish(conn: Conn, request: Request, job_id: int, body: FinishIn) -> dict:
    """A run's report on its agent's job's sources: `{"ledger": [...]}`, every row this run has for the job. Another
    agent's job is `404`."""
    job = conn.execute("SELECT * FROM ingest_job WHERE id = ? AND agent_id = ?", (job_id, get_principal(request))).fetchone()
    if job is None:
        raise NotFound("No such ingest job")
    return {"ledger": finish(conn, request, job, body)}


# --- HTTP: yours (/ui/api) -----------------------------------------------------------------------------------------------

owner_router = APIRouter()


class KnowledgeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(max_length=REASON_MAX, strip_whitespace=True)] = ""


def _knowledge_json(conn: sqlite3.Connection, doc_id: str, today: date, state: str | None = None) -> dict:
    """Where a document stands with the curator: `none`, `waiting`, `working` (a run has it: no Undo now) or, answering an
    add of something the job has had unchanged, `done`. What the Reader decides Add or Set up by (loam.knowledge_setup):
    `available`, a run would take it; `agents_exist`; `setup_complete`, nothing is missing."""
    from loam import knowledge_setup  # it reads this module: imported here, not at the top
    row = conn.execute("SELECT reason, queued_at FROM reader_queue WHERE document_id = ?", (doc_id,)).fetchone()
    setup = knowledge_setup.status(conn, today)
    return {"document_id": doc_id, "state": state or reading.knowledge_states(conn, agents.OWNER_ID).get(doc_id, "none"), "reason": row["reason"] if row else "",
            "queued_at": row["queued_at"] if row else None, "available": setup["available"], "agents_exist": setup["agents_exist"],
            "setup_complete": setup["complete"]}


@owner_router.get("/reading/documents/{doc_id}/knowledge")
def get_knowledge(conn: Conn, doc_id: reading.ReaderId, today: Today) -> dict:
    """Whether a document is queued for the curator, and whether Add to knowledge would be filed or needs setting up."""
    reading.document_row(conn, doc_id)
    return _knowledge_json(conn, doc_id, today)


@owner_router.put("/reading/documents/{doc_id}/knowledge")
def put_knowledge(conn: Conn, request: Request, doc_id: reading.ReaderId, body: KnowledgeIn, today: Today) -> dict:
    """Queue it for the curator's evening run, with your reason (queued already: your new reason). No reason means no new
    one: it keeps the one queued, or the last the curator reported. Yours alone: this router is /ui/api only. A version the
    job has had, unchanged (no new highlight, note or reason), isn't queued: `done`.
    `409 no_job` without a job that takes the Reader's articles; `422` for a book, or a reason over the limit."""
    doc = reading.document_row(conn, doc_id)
    reading.refuse_book(doc, "Only an article goes to the curator: a book's highlights are its content")
    job = _reader_job(conn)
    if job is None:
        raise ApiError(409, "no_job", "No ingest job takes the Reader's articles yet: choose one in Settings → Agents")
    # The queue row, the last report and the article as of one moment, as `queued` reads them; the version is made
    # after it, outside the write lock (_text).
    with db.snapshot(conn):
        row = conn.execute("SELECT reason FROM reader_queue WHERE document_id = ?", (doc_id,)).fetchone()
        last = conn.execute("SELECT source_reason FROM ingest WHERE job_id = ? AND document_id = ? ORDER BY id DESC LIMIT 1", (job["id"], doc_id)).fetchone()
        _, marks, html, read = _articles(conn, [doc_id])[doc_id]
    reason = body.reason or (row["reason"] if row is not None else (last["source_reason"] or "") if last is not None else "")
    version = _version(doc_id, _text(html), marks, reason)
    with db.write(conn):
        queued_now = conn.execute("SELECT 1 FROM reader_queue WHERE document_id = ?", (doc_id,)).fetchone() is not None
        # Done only if the article is still as read: a highlight added or a reason queued since is a newer version.
        if (not queued_now and conn.execute("SELECT 1 FROM ingest WHERE job_id = ? AND document_id = ? AND sha = ?", (job["id"], doc_id, version)).fetchone()
                and _articles(conn, [doc_id])[doc_id][-1] == read):
            return _knowledge_json(conn, doc_id, today, "done")
        # No reason given keeps the stored one: the reason read above, before the lock, is only for a fresh row;
        # writing it over an existing row would undo a reason set meanwhile in another tab.
        conn.execute("INSERT INTO reader_queue (document_id, reason, queued_at) VALUES (?, ?, ?)"
                     " ON CONFLICT (document_id) DO UPDATE SET reason = CASE WHEN ? THEN excluded.reason ELSE reader_queue.reason END",
                     (doc_id, reason, goals.now_iso(), bool(body.reason)))
    return _knowledge_json(conn, doc_id, today)


@owner_router.delete("/reading/documents/{doc_id}/knowledge")
def delete_knowledge(conn: Conn, doc_id: reading.ReaderId, today: Today) -> dict:
    """Undo, while it still waits. `409 taken` once a run has it: the curator is working from it now."""
    with db.write(conn):
        if reading.knowledge_states(conn, agents.OWNER_ID).get(doc_id) == "working":
            raise ApiError(409, "taken", "The curator has this one now; it can't be undone")
        conn.execute("DELETE FROM reader_queue WHERE document_id = ?", (doc_id,))
    return _knowledge_json(conn, doc_id, today)


@owner_router.get("/reading/documents/{doc_id}/receipt")
def get_receipt(conn: Conn, request: Request, doc_id: reading.ReaderId) -> dict:
    """What this article added: `{"filings": [...]}`, each report a run made on it, latest first (filing_json)."""
    reading.document_row(conn, doc_id)
    return {"filings": receipt(conn, request, doc_id)}


@owner_router.get("/ingest/sources")
def get_sources(conn: Conn, request: Request, vault_id: int, path: Annotated[str, Query(min_length=1, max_length=1000), AfterValidator(notes._path)]) -> dict:
    """Back to the source: `{"sources": [...]}`, where this note came from, latest first. Yours alone: an agent's
    note tools (get_note, MCP) say nothing of it, so none names a Reader article to an agent that can't read your reading."""
    return {"sources": sources(conn, request, vault_id, path)}


@owner_router.get("/ingest/changelog")
def get_changelog(conn: Conn, request: Request, vault_id: int | None = None, before: Annotated[AwareDatetime | None, Query()] = None) -> dict:
    """Knowledge → Changes' changelog: the day up to `before` (now, left out), in one vault or in all of them."""
    if vault_id is not None and agents.vault(conn, vault_id) is None:
        raise NotFound("No such vault")
    if before is not None and not EARLIEST <= before < LATEST:  # a day before year 1 isn't a date
        raise Invalid(f"before: a time from {EARLIEST.year} to {LATEST.year - 1}")
    scope = [vault_id] if vault_id is not None else [r[0] for r in conn.execute("SELECT id FROM integration WHERE kind = 'vault' ORDER BY name, id")]
    return changelog(conn, request, scope, (before or datetime.now(UTC)).astimezone(UTC))


@owner_router.get("/ingest/jobs")
def get_jobs(conn: Conn) -> dict:
    return {"jobs": [job_json(r) for r in conn.execute("SELECT * FROM ingest_job ORDER BY name")]}


@owner_router.post("/ingest/jobs", status_code=201)
def post_job(conn: Conn, body: JobIn) -> dict:
    return job_json(_save(conn, body))


@owner_router.put("/ingest/jobs/{job_id}")
def put_job(conn: Conn, job_id: int, body: JobIn) -> dict:
    return job_json(_save(conn, body, job_id))


@owner_router.delete("/ingest/jobs/{job_id}", status_code=204)
def delete_job(conn: Conn, job_id: int) -> Response:
    """The job and its ledger, and the Reader's queue if it was the job that took them."""
    with db.write(conn):
        if conn.execute("DELETE FROM ingest_job WHERE id = ?", (job_id,)).rowcount == 0:
            raise NotFound("No such ingest job")
        _clear_queue(conn)
    return Response(status_code=204)


@owner_router.get("/ingest/review")
def get_review(conn: Conn) -> dict:
    """Needs you: the sources a run couldn't place and the vault lint's problems a run sent you, oldest first,
    each with its reason and its `kind`, `source` or `lint` (ids are each ledger's own); and `held`, the vaults a job's
    sources wait on for their levels (`held_vaults`)."""
    from loam import vault_lint  # it reads this module: imported here, not at the top
    names = agents.names(conn)
    sources = [ledger_json(r, names) | {"kind": "source", "job": r["name"]} for r in conn.execute(
        "SELECT i.*, j.name FROM ingest i JOIN ingest_job j ON j.id = i.job_id WHERE i.outcome = 'review' ORDER BY i.id")]
    return {"review": sorted(sources + vault_lint.needs_you(conn, names), key=lambda r: (r["at"], r["kind"], r["id"])),
            "held": held_vaults(conn) + vault_lint.held_vaults(conn)}


def held_vaults(conn: sqlite3.Connection) -> list[dict]:
    """Needs you: for each job, each vault its sources wait on for their levels (`LEVEL`, `CLEARANCE`), with
    how many and the way out in your words, worked out as its agent's own `ingest_inputs` would (`sort_out`): the same
    for every run, as levels decide it. Nothing is stored: change a level, a clearance or the job's target, and it's
    gone. A vault without lint paths is left to the curator's report, as before; a job whose agent was deleted,
    or can't read a source vault (a grant taken away), is its run's 404.

    staff-engineer: each job's pending sources are read each time Needs you loads, as `ingest_inputs` reads them for
    each call: one index read per source vault, and the Reader's queue only when its articles are held. Fine at a few
    jobs; the upgrade, if it shows, is a count kept by the last `ingest_inputs` call."""
    out: list[dict] = []
    reading_level = levels.own(conn)["reading"]
    for job in conn.execute("SELECT * FROM ingest_job ORDER BY id").fetchall():
        agent = conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (job["agent_id"],)).fetchone()
        if agent is None:
            continue
        # The articles only when they're held for their levels: counting them reads the queue's text.
        articles = False
        if job["reader_vault_id"] is not None and _why_articles_wait(conn, agent, job) is None:
            hold = holds(conn, agent)(READING, reading_level, job["reader_vault_id"])
            articles = hold is not None and hold.why != LINT_PATHS
        try:
            held = sort_out(conn, agent, job, articles)[3]
        except (NotFound, ApiError):
            continue
        out += [held_row("source", job["name"], agent, h, n) for h, n in sorted(held.items()) if h.why != LINT_PATHS]
    return out


def held_row(kind: str, job: str, agent: sqlite3.Row, hold: Held, sources: int | None) -> dict:
    """A Needs you row of a hold (`held_vaults`, loam.vault_lint.held_vaults): its vault, how many wait, the reason in your
    words, and what the page links for the way out: `why` (`clearance`: the agent's Access) and `reading` (its source is
    your reading library, whose level is set among loam's own)."""
    return {"kind": kind, "job": job, "agent": agent["name"], "agent_id": agent["id"], "vault_id": hold.vault_id, "name": hold.name,
            "sources": sources, "why": hold.why, "reading": hold.source == READING, "reason": hold.reason(agent["name"])}


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["filed", "dismissed"]
    # Whose ledger the row is in: Needs you lists both, and each numbers its own rows. Required, so a page from before the
    # lint's rows (which sent none) can't file the ingest's row of a lint row's id.
    kind: Literal["source", "lint"]


@owner_router.post("/ingest/review/{entry_id}")
def post_review(conn: Conn, entry_id: int, body: ResolveIn) -> dict:
    """You filed it yourself, or dismiss it: it leaves Needs you. `409 not_review` when it isn't waiting."""
    from loam import vault_lint  # it reads this module: imported here, not at the top
    table, as_json = ("lint", vault_lint.ledger_json) if body.kind == "lint" else ("ingest", ledger_json)
    with db.write(conn):
        row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise NotFound("No such ledger row")
        if row["outcome"] != "review":
            raise ApiError(409, "not_review", "This isn't waiting for you")
        conn.execute(f"UPDATE {table} SET outcome = ?, resolved_at = ? WHERE id = ?", (body.outcome, goals.now_iso(), entry_id))
        return as_json(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entry_id,)).fetchone())
