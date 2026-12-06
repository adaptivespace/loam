"""What your contact decisions teach memory (ADR 0065 §5): a fixed-template conclusion of yours, written straight
into your shared view (the `contact-decisions` session, never through Honcho's deriver, so it has one id loam can
delete), read by the agents that read your profile, with or without the contacts scope.

So a template takes only what any reader of the shared view may know: names, a company, the source's kind and day, and
your note. Never an email, a phone, a role, tags or a context, never the moment's text, a path, or an agent's reason.
Names and companies are cut to VALUE_MAX characters, your note to NOTE_MAX, the whole to TEXT_MAX. Nothing is written for an applied change (its values
are the contact's, behind the contacts scope), an ignore, a dismissal or a "not the same" without a note, or a decision
gone stale. Decisions settled before this teach nothing.

`keep` records one (`memory_conclusion`) inside the settling write, while memory is on and Send my words is on; the
memory job posts it (loam.memory.work) while Send my words still is, and the purge drops one still waiting after a
week. `remove` (an undone merge) and `forget` (a deleted contact, by its id and its aliases') mark them: one waiting is
never posted, and a posted one the job deletes.
"""

import json
import sqlite3

from loam import goals
from loam.contacts import NOTE_MAX

SESSION = "contact-decisions"  # Honcho's session of these conclusions: never memory.session's names, nor `memory-check-…`
VALUE_MAX = 100  # characters of one name or company in a conclusion; your note keeps its NOTE_MAX (300)
TEXT_MAX = 1000  # characters of a conclusion
KINDS = {"note": "note", "meeting": "meeting", "message": "message", "goal": "task"}  # a moment's source, as a conclusion says it
SHOWN = 3  # candidates a "contact of their own" names, at most


def _cut(value: str, most: int = VALUE_MAX) -> str:
    """One line, at most `most` characters, … where it was cut."""
    line = " ".join(str(value).split())
    return line if len(line) <= most else line[:most - 1] + "…"


def _at(company: str | None) -> str:
    return f" at {_cut(company)}" if company and company.strip() else ""


def _named(contact) -> str:
    return f"{_cut(contact['name'])}{_at(contact['company'])}"


def _moment(moment: dict) -> str:
    """“Ana N.” in a meeting on 2026-11-12: the name as the agent gave it, the source's kind and the day."""
    kind = KINDS.get(json.loads(moment["source"]).get("kind"), "note")
    name = moment["name"].translate({ord(q): None for q in '“”"'})  # the agent's: never a quote of its own to close ours
    return f"“{_cut(name)}” in a {kind} on {moment['day']}"


def _whole(text: str) -> str:
    return _cut(text, TEXT_MAX)


def added(moment: dict, contact) -> str:
    """A match added to a candidate."""
    return _whole(f"{_moment(moment)} is the contact {_named(contact)}.")


def created(moment: dict, candidates: list) -> str:
    """A match made a contact of its own: who it isn't, the candidates still there."""
    if not candidates:
        return _whole(f"{_moment(moment)} is a contact of their own.")
    shown = " or ".join(_named(c) for c in candidates[:SHOWN])
    more = len(candidates) - SHOWN
    return _whole(f"{_moment(moment)} is not {shown}{f' or {more} others' if more > 0 else ''}: a contact of their own.")


def merged(removed_name: str, kept_name: str, kept_company: str | None) -> str:
    """Two contacts merged: the names as they were before, the kept contact's company after."""
    return _whole(f"{_cut(removed_name)} is the same person as {_cut(kept_name)}{_at(kept_company)}.")


def ignored(moment: dict, note: str) -> str:
    """A match you ignored, with your note."""
    return _whole(f"About {_moment(moment)}: {_cut(note, NOTE_MAX)}")


def dismissed(name: str, fields: list[str], note: str) -> str:
    """A held change you dismissed, with your note: the fields' names, never their values."""
    said = fields[0] if len(fields) == 1 else f"{', '.join(fields[:-1])} and {fields[-1]}"
    return _whole(f"About a change to {_cut(name)}'s {said}: {_cut(note, NOTE_MAX)}")


def not_same(name: str, other: str, note: str) -> str:
    """A suggested pair you said isn't one person, with your note."""
    return _whole(f"About {_cut(name)} and {_cut(other)}: {_cut(note, NOTE_MAX)}")


def keep(conn: sqlite3.Connection, ref: str, contact_ids: list[str], text: str) -> None:
    """Inside the settling write: the conclusion, while memory is on and Send my words is on, judged now; once per
    decision (`ref`). Off, nothing: a decision settled then teaches nothing, then or later."""
    from loam import memory  # it reads the integration; imported here, as contacts imports this
    if not memory.words_go(conn):
        return
    conn.execute("INSERT OR IGNORE INTO memory_conclusion (ref, contact_ids, text, made_at) VALUES (?, ?, ?, ?)",
                 (ref, json.dumps(list(dict.fromkeys(i for i in contact_ids if i))), text, goals.now_iso()))


def _mark(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> None:
    """Inside a write: these removed. One still waiting is never posted (its text goes now); a posted one the job
    deletes from Honcho."""
    now = goals.now_iso()
    for row in rows:
        if row["honcho_id"] is None:
            conn.execute("UPDATE memory_conclusion SET remove = 1, removed_at = ?, text = NULL WHERE id = ?", (now, row["id"]))
        else:
            conn.execute("UPDATE memory_conclusion SET remove = 1 WHERE id = ?", (row["id"],))


def remove(conn: sqlite3.Connection, ref: str) -> None:
    """Inside a write: the conclusion of this decision removed (an undone merge's)."""
    _mark(conn, conn.execute("SELECT * FROM memory_conclusion WHERE ref = ? AND remove = 0", (ref,)).fetchall())


def forget(conn: sqlite3.Connection, contact_ids: list[str]) -> None:
    """Inside a write: every conclusion naming any of these contacts (a deleted contact, by its own id and its aliases'),
    landed or candidate, a change's contact, a merge's kept or removed."""
    _mark(conn, conn.execute("SELECT * FROM memory_conclusion WHERE remove = 0 AND EXISTS (SELECT 1 FROM json_each(contact_ids)"
                             " WHERE value IN (SELECT value FROM json_each(?)))", (json.dumps(contact_ids),)).fetchall())
