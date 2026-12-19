"""A note's Reader sources outside the ingest's ledger (ADR 0073, #119): "this note came from that article", one row in
`note_reading` per record, which loam.ingest `sources()` merges with the ledger's, so the note leads back to it.

- **Going forward:** a note write (write_note, edit_note, append_note) names the Reader documents it comes from in
  `from_reading`, by the id the agent was given with its input, with the highlights it came from. `recording` checks them
  before anything is written (the caller reads the Reader, each document is in the library, each highlight is one of its
  own) and records them in the database write that stores the commit, only when the write committed. The server can't tell
  an article's words from the agent's own: a write that names no document makes no record.
- **Once, for what came before:** `loam link-reading` (scripts/link-reading-sources.sh, docs/OPERATIONS.md J13) lists the
  notes whose citations (frontmatter `sources`, the items of `### Source` / `### Sources`) are a document's title, or start
  with it at a boundary, and records the ones you approve. It never writes the ingest's ledger and never records a
  (note, document) pair that has a record already.
"""

import hashlib
import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request

from loam import agents, db, goals, levels, lint, notes, reading, secrets
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_principal
from loam.integrations import core, engine, vault

INSERT = ("INSERT INTO note_reading (vault_id, path, document_id, title, highlights_json, agent_id, run_id, commit_sha, at)"
          " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")


# --- a write names its documents ---------------------------------------------------------------------------------------


def recording(conn: sqlite3.Connection, request: Request, vault_id: int, named: list | None) -> Callable[[core.Written], None] | None:
    """The write's `then` (loam.notes.land_locked) recording the documents `named` (notes.FromReading), or None for none.
    Checked here, before anything is written: `403 scope` for a caller that can't read the Reader (as finish_ingest asks;
    above its clearance or the run's ceiling, it can't), then a run raised to your reading's level, as the reading tools
    raise it, then `422` for a document not in the library or a highlight not one of its own. A document named twice is
    one record. The record names the document's title now, kept for once it's gone. Books and highlights-only documents
    are documents too: this is only a link."""
    from loam import highlights  # here: it reads loam.reading as it loads, which loads loam.notes, which loads this

    if not named:
        return None
    if "reading" not in request.state.scopes:
        raise ApiError(403, "scope", "This token can't see your owner's reading, so it can't name a document in from_reading")
    # before it reads the library, as the reading tools' gate raises a run before it answers (loam.tokens): what it names,
    # and the 422s, are of your reading. Its scope is gone above its clearance or the run's ceiling (403 scope above).
    agents.taint(conn, getattr(request.state, "in_run", None), levels.rank(levels.own(conn)["reading"]), "your reading library")
    merged: dict[str, list[str]] = {}
    for n in named:
        merged.setdefault(n.document_id, [])
        merged[n.document_id] += [h for h in n.highlights if h not in merged[n.document_id]]
    with db.snapshot(conn):  # the documents and their highlights as of one moment
        docs = reading.documents_shown(conn, list(merged))
        for doc_id, marks in merged.items():
            if doc_id not in docs:
                raise Invalid(f"from_reading: no such document in your owner's library: {doc_id}")
            if marks and (unknown := set(marks) - {h["id"] for h in highlights.shown(conn, doc_id)}):
                raise Invalid(f"from_reading: no such highlight of {doc_id}: {sorted(unknown)[0]}")
    titles = {doc_id: docs[doc_id]["title"] for doc_id in merged}
    agent_id, run_id = get_principal(request), getattr(request.state, "in_run", None)

    def then(written: core.Written) -> None:
        if written.existed:  # nothing committed, nothing came of it: no record, as finish_ingest names only commits
            return
        at = goals.now_iso()  # the ledger's clock, so sources() compares the two by `at`
        conn.executemany(INSERT, [(vault_id, written.remote_key, doc_id, titles[doc_id], json.dumps(marks), agent_id, run_id, written.commit, at)
                                  for doc_id, marks in merged.items()])
    return then


def of_note(conn: sqlite3.Connection, vault_id: int, path: str) -> list[sqlite3.Row]:
    """The note's records, latest first: what loam.ingest `sources()` merges with the ledger's."""
    return conn.execute("SELECT * FROM note_reading WHERE vault_id = ? AND path = ? ORDER BY at DESC, id DESC", (vault_id, path)).fetchall()


# --- matching a citation to a title (the backfill) ---------------------------------------------------------------------

LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")  # a Markdown link: its text
# staff-engineer: the straight ' too, beside the curly ones the issue lists, so "Don't" and "Don’t" are one title.
UNQUOTED = str.maketrans("", "", "*_\"'“”‘’«»")
ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")  # a list item's marker
SHORT = 12  # a title shorter than this, normalised, matches only a citation that is just it: too common a prefix otherwise
AFTER = ",.;:)"  # what may follow a title straight after it
SPACED = "(—–-|"  # what may follow it after a space


def normalised(text: str) -> str:
    """A citation or a title as they're compared: a Markdown link's text, without * _ and quotes, NFC, any case, its
    whitespace one space."""
    text = unicodedata.normalize("NFC", LINK.sub(r"\1", text)).translate(UNQUOTED)
    return " ".join(text.casefold().split())


def matched(citation: str, titles: dict[str, list]) -> list | None:
    """The documents (`titles`: normalised title → its documents) whose title the citation is, or starts with at a
    boundary: the end, one of AFTER straight after it, or a space and one of SPACED. The longest such title wins, and a
    title shorter than SHORT only as the whole citation. None when none does: a title later in the line, or with other
    words after it, is no match. More than one document: that title is ambiguous."""
    c = normalised(citation)
    if c in titles:
        return titles[c]
    for i in range(len(c) - 1, SHORT - 1, -1):  # the longest first
        if (c[i] in AFTER or (c[i] == " " and c[i + 1:i + 2] in tuple(SPACED))) and c[:i] in titles:
            return titles[c[:i]]
    return None


def citations(frontmatter: dict, text: str) -> list[str]:
    """What a note cites: its frontmatter's `sources` (a list, or one string), and each non-blank line of its `### Source`
    and `### Sources` sections without its list marker. Fenced code isn't read."""
    fm = frontmatter.get("sources")
    out = [fm] if isinstance(fm, str) else [s for s in fm if isinstance(s, str)] if isinstance(fm, list) else []
    sections = lint._sections(text)
    for name in ("source", "sources"):
        out += [ITEM.sub("", line, count=1).strip() for line in sections.get(name, "").split("\n") if line.strip()]
    return [c for c in out if c.strip()]


# --- the backfill: a list you approve, then recorded ------------------------------------------------------------------


@dataclass(frozen=True)
class Proposal:
    vault_id: int
    vault: str  # its name
    path: str
    citation: str
    doc: sqlite3.Row  # the document, as the library has it
    others: tuple[str, ...] = ()  # an ambiguous one's: every document with that title

    @property
    def document_id(self) -> str:
        return self.doc["remote_key"][4:]


@dataclass(frozen=True)
class Listing:
    proposals: list[Proposal]  # in their numbered order
    ambiguous: list[Proposal]
    skipped: list[str]  # a line for each vault that couldn't be read

    @property
    def fingerprint(self) -> str:
        """The list as numbered: any change to what a number means (a link more or less, another order) changes it."""
        return hashlib.sha256(json.dumps([[p.vault_id, p.path, p.document_id] for p in self.proposals]).encode()).hexdigest()


def _linked(conn: sqlite3.Connection) -> set[tuple[int, str, str]]:
    """Every (vault, note, document) with a record: a note_reading row, or a ledger row of the document naming the note."""
    return {tuple(r) for r in conn.execute(
        "SELECT vault_id, path, document_id FROM note_reading UNION SELECT json_extract(n.value, '$.vault_id'), json_extract(n.value, '$.path'),"
        " i.document_id FROM ingest i, json_each(i.notes_json) n WHERE i.document_id IS NOT NULL")}


def _notes_of(conn: sqlite3.Connection, env: engine.Env, row: sqlite3.Row) -> dict[str, tuple[dict, str]] | str:
    """Path → (frontmatter, text) of the vault's notes as you see them (your hidden paths left out), or why it can't be read."""
    try:
        acc = notes.access_for(conn, agents.OWNER_ID, row["id"])
        repo = vault.Repo(engine.make_ctx(env, row, []))
        if not repo.cloned:
            return "This vault hasn't synced yet"
        index = notes.index(conn, acc)
        shas = [e["etag"] for e in index.values() if e["etag"]]
        sizes = repo.sizes(shas)
        texts: dict[str, bytes] = {}
        for batch in repo.blobs([s for s in shas if s in sizes], sizes):
            texts |= batch
    except ApiError as exc:  # not synced yet: 503 not_synced
        return exc.message
    except (NotFound, core.IntegrationError) as exc:  # gone meanwhile, or git can't read it
        return secrets.scrub(str(exc))
    return {p: (e["_frontmatter"], texts.get(e["etag"], b"").decode("utf-8", "replace")) for p, e in index.items()}


def listing(conn: sqlite3.Connection, settings) -> Listing:
    """What the backfill would record: per note, each document a citation of it names alone (`matched`), once, unless the
    pair has a record already; the ambiguous apart. Every vault, every document in the library and Archive."""
    titles: dict[str, list] = {}
    for d in conn.execute(f"{reading.ITEMS} AND {reading.key_range('doc:')} ORDER BY i.remote_key"):
        if t := normalised(d["title"] or ""):
            titles.setdefault(t, []).append(d)
    linked, env = _linked(conn), engine.Env(settings, None)  # git reads its own clone: no secret needed
    found: dict[tuple[int, str, str], Proposal] = {}
    ambiguous: dict[tuple[int, str, str], Proposal] = {}
    skipped = []
    for row in conn.execute("SELECT * FROM integration WHERE kind = 'vault' ORDER BY name, id").fetchall():
        read = _notes_of(conn, env, row)
        if isinstance(read, str):
            skipped.append(f"{_clean(row['name'])}: skipped. {_clean(read, 300)}")
            continue
        for path, (fm, text) in read.items():
            for c in citations(fm, text):
                docs = matched(c, titles)
                if docs is None:
                    continue
                p = Proposal(row["id"], row["name"], path, c, docs[0], tuple(d["remote_key"][4:] for d in docs) if len(docs) > 1 else ())
                if p.others:
                    ambiguous.setdefault((row["id"], path, normalised(docs[0]["title"])), p)
                elif (row["id"], path, p.document_id) not in linked:
                    found.setdefault((row["id"], path, p.document_id), p)
    def order(p: Proposal):
        return (p.vault, p.vault_id, p.path, p.doc["title"], p.document_id)
    return Listing(sorted(found.values(), key=order), sorted(ambiguous.values(), key=order), skipped)


def _clean(text: str, most: int = 120) -> str:
    """Text from a note or the web, for a terminal: no control characters, one line, cut."""
    text = " ".join("".join(" " if unicodedata.category(ch)[0] == "C" else ch for ch in text).split())
    return text if len(text) <= most else text[:most - 1] + "…"


def _document(doc: sqlite3.Row) -> str:
    d = reading.data_of(doc)
    where = {"archive": "in Archive", "new": "in the Inbox"}.get(d.get("location"))
    said = ", ".join(x for x in ((f"saved {_clean(d['saved_at'][:10])}" if isinstance(d.get("saved_at"), str) else None), where) if x)
    return _clean(doc["title"] + "".join(f" {sep} {d[k]}" for sep, k in (("—", "author"), ("·", "site_name")) if isinstance(d.get(k), str) and d[k])) \
        + (f" ({said})" if said else "")


def show(found: Listing, out=print) -> None:
    """The list `loam link-reading` prints, which the script shows before it asks: numbered, then the ambiguous, then a
    count line and the fingerprint (`--record` takes it)."""
    for line in found.skipped:
        out(line)
    if found.proposals:
        out("Notes that cite a document in your library by its title:")
    for i, p in enumerate(found.proposals, 1):
        out(f"  {i}. {_clean(p.vault)} · {_clean(p.path, 200)}\n     cites \"{_clean(p.citation)}\"\n     → {_document(p.doc)}")
    if found.ambiguous:
        out("Ambiguous, never recorded: more than one document in your library has the title. Delete the duplicate in the Reader"
            " and run it again.")
    for p in found.ambiguous:
        out(f"  {_clean(p.vault)} · {_clean(p.path, 200)}\n     cites \"{_clean(p.citation)}\"\n     → {_clean(p.doc['title'])}: {len(p.others)}"
            f" documents, {', '.join(p.others)}")
    out(f"{len(found.proposals)} to record, {len(found.ambiguous)} ambiguous")
    out(f"fingerprint {found.fingerprint}")


def record(conn: sqlite3.Connection, settings, fingerprint: str, leave_out: set[int], out=print) -> int:
    """The list worked out again and, if it's the one you were shown (`fingerprint`), its links but the numbers in
    `leave_out` recorded in one write: no agent, run or commit, no highlights, the document's title now. A pair that got a
    record meanwhile is passed over, so nothing is ever recorded twice. Nothing is written to the ingest's ledger."""
    found = listing(conn, settings)
    if found.fingerprint != fingerprint:
        raise ValueError("your notes or your library changed since the list: run it again; nothing was recorded")
    if unknown := sorted(leave_out - set(range(1, len(found.proposals) + 1))):
        raise ValueError(f"there's no number {unknown[0]} in the list; nothing was recorded")
    n, at = 0, goals.now_iso()
    with db.write(conn):
        linked = _linked(conn)  # in the write: one recorded since the list is passed over
        for i, p in enumerate(found.proposals, 1):
            if i not in leave_out and (p.vault_id, p.path, p.document_id) not in linked:
                conn.execute(INSERT, (p.vault_id, p.path, p.document_id, p.doc["title"], "[]", None, None, None, at))
                n += 1
    out(f"recorded {n} link{'' if n == 1 else 's'} to your reading")
    return 0
