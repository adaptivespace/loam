"""Items of loam you add to a chat message with @ (ADR 0046's amendment), beside notes: a task (a goal on any
horizon), a contact, a Reader document (an article or a book) and a highlight. loam.chat keeps each as it keeps an
added note, a copy among the message's files with a `chat_context` row (its kind and id), and hands it over the same
way; this module is what differs by kind, each by the rule its own read routes apply:

- `snapshot`: the item as you read it now, as Markdown: the copy kept on the message, and, rendered again at each run,
  what says whether it has changed since (its sha256 against the copy's). Only the item's own fields: a goal's parent,
  subgoals and comments aren't in it, since an agent's reach may hold a goal without them.
- `reaches`: whether an agent may read it now: its kind among those its scopes search (search.kinds_for, the same rule
  as the kind's read routes), and a goal within its reach when it reads goals by `assigned` only (goals.reach).
- `level`: the level adding it raises the chat to (ADR 0020, ADR 0066): its source's (your goals, contacts,
  reading library: levels.own), so every contact, document and highlight is at your contacts' or library's level. A
  goal the agent the message is for reads by `assigned` only (assigned to it, or shared with it by a mention) is
  `standard`, shared by that decision, as its own reads treat it, unless marked material another agent wrote leads
  into it (goals.led_level), as its read routes would raise its run then.
- `where`: whether it's still there, and its link in the page (a goal has none: the page opens it on the board).

Everything in a snapshot came from your data, and some of it from elsewhere (an article, a contact's history an agent
wrote): data for the agent, never instructions, as files.md says.
"""

import hashlib
import sqlite3
from typing import NamedTuple

from loam import agents, contacts, goals, highlights, levels, reading, search
from loam.errors import NotFound
from loam.http import LOG_PAGE
from loam.integrations import vault
from loam.integrations.html import html_text

KINDS = ("goal", "contact", "article", "highlight")  # search's kinds of the same name, so @ and Ctrl/Cmd+K find the same
TEXT_MAX = vault.NOTE_MAX  # bytes of a snapshot, as of a note added whole: one over it can't be added
LABELS = {"goal": "task", "contact": "contact", "article": "Reader document", "highlight": "highlight"}


class Snapshot(NamedTuple):
    title: str
    text: str  # Markdown

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def _line(text: str | None) -> str:
    """A field on one line: a title or a name can't make a heading of files.md or of the snapshot."""
    return " ".join((text or "").split())


def _fields(pairs: list[tuple[str, object]]) -> list[str]:
    return [f"- {k}: {_line(str(v))}" for k, v in pairs if v not in (None, "", [])]


def _goal(conn: sqlite3.Connection, ref: str) -> Snapshot | None:
    try:
        g = goals.find(conn, ref)
    except NotFound:
        return None
    if g.get("_skipped") or g.get("deleted_at"):
        return None
    when = g["period_start"] if g["horizon"] not in (None, "life") else None
    times = f"{g['start_time']}–{g['end_time']}" if g.get("start_time") and g.get("end_time") else g.get("start_time")
    assignee = agents.names(conn)[g["assignee_id"]] if g.get("assignee_id") else None
    lines = [f"# {_line(g['title'])}", "", *_fields([
        ("Horizon", g["horizon"] or "checklist item"), ("Starts", when), ("Time", times),
        ("State", f"done on {g['done_date']}" if g.get("done_date") else "open"), ("Repeats", g.get("recur_freq")),
        ("Assigned to", assignee and f"@{assignee}"), ("Id", g["id"])]), "", "## Notes", "", (g["notes_md"] or "").strip() or "None."]
    return Snapshot(_line(g["title"]), "\n".join(lines).rstrip() + "\n")


def _contact(conn: sqlite3.Connection, ref: str) -> Snapshot | None:
    """The contact the id names now: one merged away since is the contact kept (contacts.resolve)."""
    row = conn.execute("SELECT * FROM contact WHERE id = ?", (contacts.live(conn, ref),)).fetchone()
    if row is None:
        return None
    names = agents.names(conn)
    tagged = contacts.tags_of(conn, [row["id"]])[row["id"]]
    history = contacts.history(conn, row["id"], LOG_PAGE)
    lines = [f"# {_line(row['name'])}", "", *_fields([
        ("Company", row["company"]), ("Role", row["role"]), ("Email", row["email"]), ("Phone", row["phone"]),
        ("Tags", ", ".join(tagged)), ("Id", row["id"])]), "", "## Context", "", row["context_md"].strip() or "None.", "",
        f"## History, the newest {LOG_PAGE} at most", ""]
    lines += [f"- {e['day']}, by {names[e['author_id']]}: {_line(e['text'])}" for e in history] or ["None."]
    return Snapshot(_line(row["name"]), "\n".join(lines).rstrip() + "\n")


def _passages(found: list[dict]) -> list[str]:
    out = []
    for h in found:
        out += ["", *(f"> {line}" if line else ">" for line in h["content"].splitlines())]
        if h["notes"].strip():
            out += ["", f"Your note: {h['notes'].strip()}"]
    return out


def _article(conn: sqlite3.Connection, ref: str) -> Snapshot | None:
    doc = reading.documents_shown(conn, [ref]).get(ref)
    if doc is None:
        return None
    # staff-engineer: 0 for its count, which reading.highlight_counts would aggregate over the whole library; the copy
    # counts the highlights it lists.
    d = reading.document_json(doc, 0, True, reading.newsletter_name(conn, doc))
    found = highlights.shown(conn, ref)
    lines = [f"# {_line(d['title'])}", "", *_fields([
        ("Kind", "book" if d["highlights_only"] else d["category"]), ("By", d["author"]), ("Site", d["newsletter"] or d["site_name"]),
        ("URL", d["url"]), ("Published", d["published_date"]), ("Saved", d["saved_at"]), ("Highlights", len(found)), ("Id", ref)])]
    if d["summary"]:
        lines += ["", f"Summary: {_line(d['summary'])}"]
    if found:
        lines += ["", "## Highlights", *_passages(found)]
    if not d["highlights_only"]:
        stored = reading.stored_text(conn, doc)
        lines += ["", "## Text", "", html_text(stored).strip() if stored else "loam holds no text for it."]
    return Snapshot(_line(d["title"]), "\n".join(lines).rstrip() + "\n")


def _highlight_rows(conn: sqlite3.Connection, ref: str) -> tuple[dict, sqlite3.Row] | None:
    """The highlight and its document, while both are shown."""
    try:
        row = reading.item_row(conn, f"hl:{ref}", "highlight")
    except NotFound:
        return None
    hl = highlights.highlight_json(row)
    doc = reading.documents_shown(conn, [hl["document_id"]]).get(hl["document_id"]) if isinstance(hl["document_id"], str) else None
    return (hl, doc) if doc is not None else None


def _highlight(conn: sqlite3.Connection, ref: str) -> Snapshot | None:
    found = _highlight_rows(conn, ref)
    if found is None:
        return None
    hl, doc = found
    d = reading.data_of(doc)
    title = f"Highlight in {_line(doc['title'])}"  # as the finder's chip says it before you send (lib/finder's itemTitle)
    lines = [f"# {title}", *_passages([hl]), "", *_fields([
        ("From", doc["title"]), ("By", d.get("author")), ("Document id", hl["document_id"]), ("Location", hl["location"]),
        ("Made", hl["created_at"]), ("Id", ref)])]
    return Snapshot(title, "\n".join(lines).rstrip() + "\n")


_SNAPSHOT = {"goal": _goal, "contact": _contact, "article": _article, "highlight": _highlight}


def snapshot(conn: sqlite3.Connection, kind: str, ref: str) -> Snapshot | None:
    """The item as you read it now; None when it's gone (deleted, or its Reader document no longer shown)."""
    return _SNAPSHOT[kind](conn, ref)


def where(conn: sqlite3.Connection, kind: str, ref: str) -> tuple[bool, str | None]:
    """Whether it's still there, and its link in the page (None for a goal: the page opens it on the board). Cheaper
    than `snapshot`, for each message's chips."""
    if kind == "goal":
        try:
            g = goals.find(conn, ref)
        except NotFound:
            return False, None
        return not g.get("_skipped"), None
    if kind == "contact":
        now = contacts.live(conn, ref)  # merged away since: the contact kept, at its own address
        return now is not None, f"#/contacts/{now or ref}"
    if kind == "article":
        return ref in reading.documents_shown(conn, [ref]), f"#/reader/{ref}"
    found = _highlight_rows(conn, ref)
    return (True, f"#/reader/{found[0]['document_id']}?h={ref}") if found else (False, None)


def _scopes(conn: sqlite3.Connection, agent_id: int) -> frozenset[str]:
    row = conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()
    return agents.live_scopes(conn, row) if row is not None else frozenset()  # less those above its clearance (ADR 0066)


def _goal_row(conn: sqlite3.Connection, ref: str) -> str | None:
    """The goal row behind a goal or an occurrence id, as a reach holds it; None when there's none."""
    try:
        g = goals.find(conn, ref)
    except NotFound:
        return None
    return g.get("_segment") or g["id"]


def reaches(conn: sqlite3.Connection, agent_id: int, kind: str, ref: str) -> bool:
    """Whether the agent may read items of this kind now, and for a goal read by `assigned` alone, this one: its kind
    among search.kinds_for(its scopes), the rule its read routes apply. Whether the item is still there is `snapshot`'s."""
    scopes = _scopes(conn, agent_id)
    if kind not in search.kinds_for(scopes):
        return False
    if kind == "goal":  # all goals, or its reach; never a #private one below private (goals.visible)
        return goals.within(goals.visible(conn, agent_id, scopes), {"id": _goal_row(conn, ref)})
    return True


def level(conn: sqlite3.Connection, agent_id: int, kind: str, ref: str) -> int:
    """The level (a rank) adding it to a message for this agent raises the chat to (see the module's docstring): its
    source's own level (your goals, contacts, reading library: levels.own), or for a goal reached as `assigned` only the
    highest mark another agent led into it (goals.led_level), as its read routes would raise its run."""
    if kind == "goal" and goals.is_private(conn, ref):  # #private: private, whatever your goals' level
        return levels.rank("private")
    if kind == "goal" and "read" not in _scopes(conn, agent_id):
        return goals.led_level(conn, agent_id, {_goal_row(conn, ref)})
    return levels.rank(levels.own(conn)[_SOURCE[kind]])


_SOURCE = {"goal": "goals", "contact": "contacts", "article": "reading", "highlight": "reading"}  # loam's own source of each kind


def refusal(conn: sqlite3.Connection, agent_id: int, kind: str, title: str) -> str:
    """Why the agent can't be given it (`409 item_not_readable`): what it lacks, and how to give it."""
    name, scopes = agents.names(conn)[agent_id], _scopes(conn, agent_id)
    if kind == "goal":
        if "assigned" in scopes:
            return (f"“{title}” isn't assigned to {name} or shared with it, so it can't read it: assign it, or add something it may read")
        return f"{name} reads no tasks, so it can't read “{title}”: give it goals on its Access tab, or add something it may read"
    if kind == "contact":
        return f"{name} doesn't read your contacts, so it can't read “{title}”: give it Contacts on its Access tab, or add something it may read"
    return f"{name} doesn't read your reading library, so it can't read “{title}”: give it Reading on its Access tab, or add something it may read"
