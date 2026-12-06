"""The agent inbox: what an agent should react to, without re-reading everything. Three kinds of item:

- `mention`: `@name` naming a live agent (any case) in a goal's title or notes, or in a comment. Found when the text
  is saved, in the fields that write set, and remembered in `mention` by agent id, once per agent, thread and place
  (title, notes, or that comment): an edit that keeps a mention adds nothing, a rename changes nothing already
  found, and a recurring goal's mention counts once for the whole series.
- `reply`: a new comment on a thread the agent follows: a goal it created, is assigned to, commented on or was
  mentioned in. Worked out when the comment is saved, so following stops while the goal is done or deleted and
  comes back once it's reopened or restored. A recurring goal's occurrences are one thread. An agent with goals
  `assigned` gets a reply only on a goal in its reach (loam.goals.reach), as it is when the comment is saved.
- `assigned`: the goal's assignee just became this agent, at the goal's own time, never before it: its
  date at its start time, or when its period starts without one (00:00 on its day, on the first day of its week,
  month, …), each occurrence of a recurring goal likewise; a checklist item at its nearest dated ancestor's; at once
  only what nothing dates. Until then the assignment waits as a pick-up (see release and due_at).

A `mention` may also come from a calendar event's title or description, with `event_id` and no goal. Event
text often comes from other people, so it counts only where loam knows who wrote it: written through loam (by
whoever wrote it, as above), or brought in by a sync from a calendar you marked as only yours to write (`owner_only`),
for an event that isn't an invite and that no agent last wrote (integrations.store.yours). A repeating event is one
thread, so its mention counts once.

A `mention` or a `message` may also come from a channel, with `message_id`: a message the gateway proved to be
from you that names the agent or arrives on its own account. loam.inbound decides which (message_arrived); everything
else a channel brings in is data and never makes an item.

Who may reach whom is agents.may_notify: your items always count; an agent's never reach itself, carry chain_depth
(the depth of the run that wrote them + 1; outside a run, 1) and stop at MAX_CHAIN, and an agent's reaching one
cleared below the level it acts at is 403 delegation (ADR 0066). The routes in loam.goals and loam.comments call this inside the
write's transaction, so a refusal undoes the write; an event's write checks first (check_mentions). Only writes
through the API make items: a calendar sync (but for your own events, above), a copy (Plan again) or a restore don't,
except that a restore re-arms a timed task (reopened). A new item makes its agent due (loam.runs).

An item an agent or run writes carries its level (agents.marked, ADR 0066; a pick-up keeps its assigner's mark until
it's handed out, and a mark is only ever raised). A run that lists one is at least at its level until it ends, however
its agent was narrowed since; and while such an item or pick-up leads to a goal in its reach, the agent acts at least
at its level (agents.led), its runs from their start. None above the agent's clearance is listed, and outside a run
none above the level it's at (agents.handable). Yours, a sync's and a channel's are never marked.

The inbox answers only for the calling agent (/api/v1, a token's own agent): GET /inbox lists its open items oldest
first, `since` only those after a cursor; POST /inbox/{id}/done takes one off the list. An agent with only the
`messages` scope (a grant on a channel account, no `read` or `assigned`) sees only its channel items: the others name
goals it may not read, so they aren't listed and `done` on one is 404.
"""

import logging
import re
import sqlite3
from datetime import UTC, date, datetime, time
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request

from loam import agents, db, levels, recurrence
from loam.errors import NotFound
from loam.http import budget, fill, get_db, get_principal, written
from loam.periods import period_start

# '@' then a letter, then letters, digits, '_' or '-', and not after a word character, so a@b.ch is an address: the
# rule capture uses for the assignee (web/src/lib/agents.ts).
MENTION = re.compile(r"(?<!\w)@([^\W\d_][\w-]*)")
EXCERPT = 200  # characters
log = logging.getLogger("loam")


def _clock() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _now() -> str:
    return _iso(_clock())


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT else text[: EXCERPT - 1] + "…"


def depth(request: Request) -> int:
    """The chain depth of the run whose token made this request (loam.tokens); 0 for any other token and your session."""
    return getattr(request.state, "chain_depth", 0)


def thread_of(goal_id: str) -> str:
    """The thread a goal id belongs to: the goal, or for an occurrence its series."""
    parsed = recurrence.parse_id(goal_id)
    return parsed[0] if parsed else goal_id


def mentioned(conn: sqlite3.Connection, text: str) -> dict[int, str]:
    """{agent id: the line of its first mention} for every live agent `text` mentions."""
    if "@" not in text:
        return {}
    ids = {r["name"].casefold(): r["id"] for r in conn.execute("SELECT id, name FROM agent WHERE deleted_at IS NULL")}
    found: dict[int, str] = {}
    for m in MENTION.finditer(text):
        agent_id = ids.get(m[1].casefold())
        if agent_id is not None and agent_id not in found:
            end = text.find("\n", m.end())
            found[agent_id] = _clip(text[text.rfind("\n", 0, m.start()) + 1 : end if end >= 0 else None])
    return found


def check_mentions(conn: sqlite3.Connection, principal: int, texts: list[str | None]) -> None:
    """Before text goes where loam can't take it back, an event in your calendar: text naming an agent
    cleared below the level its writer acts at (a run that has read restricted or private data) is refused at once, 403
    delegation (agents.check_delegation), new mention or not.
    Inside the write would be too late: the calendar already has it."""
    for text in filter(None, texts):
        for agent_id in mentioned(conn, text):
            agents.check_delegation(conn, principal, agent_id)


def _remember(conn: sqlite3.Connection, agent_id: int, thread: str, ref: str, now: str) -> bool:
    """Record a mention; False when it was already known."""
    return conn.execute("INSERT OR IGNORE INTO mention (agent_id, thread_id, ref, created_at) VALUES (?, ?, ?, ?)",
                        (agent_id, thread, ref, now)).rowcount == 1


def _depth(conn: sqlite3.Connection, principal: int, run_depth: int, agent_id: int) -> int | None:
    """The chain depth of an item this write puts in the agent's inbox, or None when it may not reach it."""
    item_depth = 0 if principal == agents.OWNER_ID else run_depth + 1
    return item_depth if agents.may_notify(conn, principal, agent_id, item_depth) else None


def _insert(conn: sqlite3.Connection, agent_id: int, kind: str, goal_id: str | None, comment_id: str | None, author_id: int,
            item_depth: int, excerpt: str, at: str, level: int, event_id: int | None = None) -> None:
    conn.execute("INSERT INTO inbox_item (agent_id, kind, goal_id, comment_id, event_id, author_id, chain_depth, excerpt, created_at, level)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (agent_id, kind, goal_id, comment_id, event_id, author_id, item_depth, excerpt, at, level))


def _notify(conn: sqlite3.Connection, principal: int, run_depth: int, agent_id: int, kind: str, goal_id: str | None,
            comment_id: str | None, excerpt: str, now: str, event_id: int | None = None) -> bool:
    item_depth = _depth(conn, principal, run_depth, agent_id)
    if item_depth is not None:
        _insert(conn, agent_id, kind, goal_id, comment_id, principal, item_depth, excerpt, now, agents.marked(conn, principal), event_id)
    return item_depth is not None


def _assign(conn: sqlite3.Connection, principal: int, run_depth: int, agent_id: int, goal: dict, now: str, tz: ZoneInfo) -> None:
    """The `assigned` item: at once for a goal whose time has come (due_at); for one still to come, one whose time
    can't be read, or a series, a pick-up that release hands out at its time. One assignee per goal, so assigning
    again replaces the goal's pick-up."""
    root = thread_of(goal["id"])
    if root == goal["id"] and (due := due_at(conn, goal, tz)) is not None and due <= now:
        conn.execute("DELETE FROM pickup WHERE goal_id = ?", (root,))  # left from when it had a time
        _notify(conn, principal, run_depth, agent_id, "assigned", goal["id"], None, _clip(goal["title"]), now)
        return
    item_depth = _depth(conn, principal, run_depth, agent_id)
    if item_depth is not None:
        conn.execute("INSERT INTO pickup (goal_id, agent_id, author_id, chain_depth, created_at, level) VALUES (?, ?, ?, ?, ?, ?)"
                     " ON CONFLICT (goal_id) DO UPDATE SET agent_id = excluded.agent_id, author_id = excluded.author_id,"
                     " chain_depth = excluded.chain_depth, created_at = excluded.created_at, next_date = NULL,"
                     " level = max(level, excluded.level)",  # a mark is only ever raised
                     (root, agent_id, principal, item_depth, now, agents.marked(conn, principal)))


def _followers(conn: sqlite3.Connection, thread: str, goal: dict) -> set[int]:
    """Live agents following the thread: who created the goal (a series: its first segment), its assignee (of a
    timed goal, once it has reached the agent), and who commented on it or was mentioned in it."""
    creator = conn.execute("SELECT created_by_id FROM goal WHERE id = ?", (thread,)).fetchone()
    rows = conn.execute("SELECT author_id FROM comment WHERE goal_id = ? OR goal_id LIKE ?"
                        " UNION SELECT agent_id FROM mention WHERE thread_id = ?", (thread, f"recurrence:{thread}:%", thread))
    waiting = thread == goal["id"] and conn.execute("SELECT 1 FROM pickup WHERE goal_id = ?", (thread,)).fetchone()
    ids = {r[0] for r in rows} | {None if waiting else goal["assignee_id"], creator and creator[0]}
    return ids & {r[0] for r in conn.execute("SELECT id FROM agent WHERE deleted_at IS NULL")}


def goal_written(conn: sqlite3.Connection, principal: int, run_depth: int, goal: dict, texts: dict[str, str],
                 assigned: int | None, tz: ZoneInfo, previous: dict[str, str] | None = None) -> None:
    """After a goal was created or changed through the API, inside that transaction. `texts`: what this write set,
    as {'title': …, 'notes': …}; `assigned`: the agent it was just assigned to, if the assignee changed to one. One
    item per agent per write: being assigned wins over being mentioned, also while the assignment waits for its time.

    `previous`: on an edit, those fields' text before it. Only an `@name` the edit adds to a field mentions: one that
    was there already stays text, whoever wrote it (a goal placed from your Inbox, or made from an event)."""
    now, thread, reached = _now(), thread_of(goal["id"]), set()
    if assigned is not None:
        _assign(conn, principal, run_depth, assigned, goal, now, tz)
        reached.add(assigned)
    for ref, text in texts.items():
        there = mentioned(conn, previous[ref]) if previous and ref in previous else {}
        for agent_id, excerpt in mentioned(conn, text).items():
            if agent_id not in there and _remember(conn, agent_id, thread, ref, now) and agent_id not in reached:
                _notify(conn, principal, run_depth, agent_id, "mention", goal["id"], None, excerpt, now)
                reached.add(agent_id)


def comment_written(conn: sqlite3.Connection, principal: int, run_depth: int, comment: sqlite3.Row, goal: dict | None) -> list[int]:
    """After a comment was posted (`goal`: the goal it's on) or edited (`goal` None: no replies), inside that
    transaction. An agent mentioned in a new comment gets the mention, not also a reply. Returns the agents it reached."""
    now, thread, reached, told = _now(), thread_of(comment["goal_id"]), {principal}, []
    for agent_id, excerpt in mentioned(conn, comment["body_md"]).items():
        if _remember(conn, agent_id, thread, comment["id"], now) and _notify(conn, principal, run_depth, agent_id, "mention",
                                                                              comment["goal_id"], comment["id"], excerpt, now):
            told.append(agent_id)
        reached.add(agent_id)
    if goal is None or goal["done_date"] or goal.get("_skipped"):
        return told  # an edit, or a thread nobody follows while its goal is done
    for agent_id in sorted(_followers(conn, thread, goal) - reached):
        if _reads(conn, agent_id, goal) and _notify(conn, principal, run_depth, agent_id, "reply", comment["goal_id"], comment["id"],
                                                    _clip(comment["body_md"]), now):
            told.append(agent_id)
    return told


def _reads(conn: sqlite3.Connection, agent_id: int, goal: dict) -> bool:
    """Whether a reply's excerpt may go to this follower: an agent with goals `assigned` only on a goal in its reach
    judged now, since reach changes (a hand-back, a delete). A follower from before writes were confined
    (a comment on a goal outside its reach) gets nothing there."""
    from loam import goals  # loam.goals imports this module; reach is its to say

    if thread_of(goal["id"]) in goals.hidden(conn, agent_id):  # #private, and it reads below private
        return False
    if not conn.execute("SELECT can_assigned FROM agent WHERE id = ?", (agent_id,)).fetchone()[0]:
        return True
    return goals.within(goals.reach(conn, agent_id), goal)


# --- Calendar events: mentions in the events that are yours ----------------------------------------------


def event_thread(source_id: int, uid: str) -> str:
    """An event's thread: its calendar and UID, so a repeating event's instances are one thread, as a series is."""
    return f"event:{source_id}:{uid}"


def _event_mentions(conn: sqlite3.Connection, principal: int, run_depth: int | None, thread: str, event_id: int,
                    texts: dict[str, str], now: str) -> None:
    """Remember every mention in `texts` ({'title': …, 'description': …}) once per agent, thread and place; one item
    per agent for what's new, from `principal` at `run_depth`'s depth. `run_depth` None remembers without notifying.
    Every item on the event, new or not, is then stored at `private` when the event is #private, so it stays
    hidden once the event is gone (loam.private_rules.mark_items)."""
    from loam import private_rules  # loam.private_rules imports loam.integrations, which imports this module

    reached: set[int] = set()
    for ref, text in texts.items():
        for agent_id, excerpt in mentioned(conn, text).items():
            if _remember(conn, agent_id, thread, ref, now) and agent_id not in reached and run_depth is not None:
                _notify(conn, principal, run_depth, agent_id, "mention", None, None, excerpt, now, event_id)
                reached.add(agent_id)
    private_rules.mark_items(conn, event_ids=[event_id])


def event_written(conn: sqlite3.Connection, principal: int, run_depth: int | None, source_id: int, uid: str, event_id: int,
                  texts: dict[str, str]) -> None:
    """After loam wrote an event's text (`texts`: what that write set), for whoever wrote it, by the rules: loam
    knows who wrote this text, wherever the event is. `run_depth` None when the text only mirrors a goal's, whose own
    mentions already counted: remembered, so a sync seeing it later adds nothing, but nobody is notified."""
    with db.write(conn):
        _event_mentions(conn, principal, run_depth, event_thread(source_id, uid), event_id, texts, _now())


def _upcoming_first(events: list[dict], now: str) -> list[dict]:
    """Instances still to come, soonest first, then past ones, latest first: an item names the next meeting."""
    def ahead(e: dict) -> bool:  # a timestamp against now, an all-day end date (exclusive) against today
        end = e["end"] or e["start"]
        return end > now[: len(end)]

    return sorted(filter(ahead, events), key=lambda e: e["start"]) + \
        sorted((e for e in events if not ahead(e)), key=lambda e: e["start"], reverse=True)


def events_synced(conn: sqlite3.Connection, source_id: int, events: list[dict], now: datetime) -> None:
    """After a sync stored new or changed events whose text is yours (store.yours: in a calendar only you write to,
    not invites, not an agent's), inside that transaction: their mentions count as written by you. Each event is
    {uid, event_id, start, end, texts}. Nothing else a sync brings in ever makes an item: it's someone else's text."""
    stamp = _iso(now)
    for event in _upcoming_first(events, stamp):
        _event_mentions(conn, agents.OWNER_ID, 0, event_thread(source_id, event["uid"]), event["event_id"], event["texts"], stamp)


# --- Channels: messages from you --------------------------------------------------------------------


def message_arrived(conn: sqlite3.Connection, agent_id: int, kind: str, message_id: int, excerpt: str, now: str) -> bool:
    """A message on a channel that the gateway proved to be from you (loam.inbound): `mention` when it names the agent,
    `message` when it arrived on the agent's own account. Yours, at depth 0, by may_notify's rules. Inside the sync's
    transaction. Returns whether it reached the agent."""
    if not agents.may_notify(conn, agents.OWNER_ID, agent_id, 0):
        return False
    conn.execute("INSERT INTO inbox_item (agent_id, kind, message_id, author_id, chain_depth, excerpt, created_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
                 (agent_id, kind, message_id, agents.OWNER_ID, _clip(excerpt), now))
    return True


# --- Pick-ups: assigned items handed out at their time -------------------------------------------------


def _at(day: str, hhmm: str | None, tz: ZoneInfo) -> str:
    """A wall time on a day in the server's timezone (00:00 without one), as a UTC timestamp."""
    return _iso(datetime.combine(date.fromisoformat(day), time.fromisoformat(hhmm or "00:00"), tz))


def _when(goal_id: str, day: str | None, hhmm: str | None, tz: ZoneInfo) -> str | None:
    """_at, or None when the date or time can't be read: such a goal is never handed out (fail closed), and it's logged."""
    try:
        return _at(day, hhmm, tz)  # type: ignore[arg-type]  # a None date is caught below
    except (TypeError, ValueError):
        log.warning("timed task %s: its date %r or time %r can't be read, so no agent gets it", goal_id, day, hhmm)
        return None


def due_at(conn: sqlite3.Connection, goal: dict | sqlite3.Row, tz: ZoneInfo) -> str | None:
    """When an agent may first pick the goal up, as a UTC timestamp, and never before: its date at its start time,
    or when its period starts without one, in the server's timezone `tz`; a checklist item (no date of its own) at its
    nearest dated ancestor's. "" when nothing dates it: at once ("" sorts before every timestamp). None when its date
    or time can't be read: never (fail closed, logged)."""
    seen: set[str] = set()
    while not goal["period_start"] and goal["parent_id"] and goal["parent_id"] not in seen:
        seen.add(goal["parent_id"])
        parent = conn.execute("SELECT * FROM goal WHERE id = ?", (goal["parent_id"],)).fetchone()
        if parent is None:
            break
        goal = parent
    return _when(goal["id"], goal["period_start"], goal["start_time"], tz) if goal["period_start"] else ""


def _delivered(conn: sqlite3.Connection, agent_id: int, *goal_ids: str) -> bool:
    """Whether the agent has had an `assigned` item for any of these ids (a goal, an occurrence)."""
    return conn.execute(f"SELECT 1 FROM inbox_item WHERE agent_id = ? AND kind = 'assigned' AND goal_id IN ({','.join('?' * len(goal_ids))})",
                        (agent_id, *goal_ids)).fetchone() is not None


def _hand_out(conn: sqlite3.Connection, pickup: sqlite3.Row, goal: dict, due: str) -> None:
    """The `assigned` item, by whoever assigned it, arriving at its time (or the assignment, when that was later)."""
    _insert(conn, pickup["agent_id"], "assigned", goal["id"], None, pickup["author_id"], pickup["chain_depth"],
            _clip(goal["title"]), max(due, pickup["created_at"]), pickup["level"])


def _release_series(conn: sqlite3.Connection, pickup: sqlite3.Row, today: date, stamp: str, tz: ZoneInfo) -> None:
    """One item per occurrence from the day it was assigned on, once its time has come: an occurrence with a time
    at that time, one without when its period starts. Skipped and done ones make none. `next_date` remembers how far
    it got, so each call expands only the periods since the last one (one, while called every minute), plus the
    occurrences moved from or into them; an item already handed out for an occurrence is never handed out again."""
    root = pickup["goal_id"]
    segs = recurrence.segments(conn, [root])[root]
    if not segs or segs[-1]["assignee_id"] != pickup["agent_id"]:  # the assignee is series-wide
        conn.execute("DELETE FROM pickup WHERE goal_id = ?", (root,))
        return
    start = date.fromisoformat(pickup["next_date"]) if pickup["next_date"] else datetime.fromisoformat(pickup["created_at"]).astimezone(tz).date()
    lo = period_start(segs[0]["horizon"], start).isoformat()  # a series never changes horizon
    hits = {d: seg for seg, d in recurrence.generate(segs, date.fromisoformat(lo), today + recurrence.DAY)}
    for (d,) in conn.execute("SELECT occurrence_date FROM goal_occurrence WHERE root_id = ? AND moved_to_period IS NOT NULL"
                             " AND (occurrence_date >= ? OR moved_to_period >= ?)", (root, lo, lo)).fetchall():
        d = date.fromisoformat(d)
        if d not in hits and (seg := recurrence.segment_for(segs, d)) is not None:
            hits[d] = seg
    excs = recurrence.exceptions(conn, [root], min(hits), max(hits) + recurrence.DAY) if hits else {}
    for d, seg in sorted(hits.items()):
        occ = recurrence.occurrence(seg, d, excs.get((root, d.isoformat())))
        if occ["_skipped"] or occ["done_date"]:
            continue
        due = _when(occ["id"], occ["period_start"], occ["start_time"], tz)
        if due is not None and due <= stamp and not _delivered(conn, pickup["agent_id"], occ["id"]):
            _hand_out(conn, pickup, occ, due)
    # never back: a pick-up set to start on a later day (briefing.set_task) waits for it
    conn.execute("UPDATE pickup SET next_date = max(coalesce(next_date, ''), ?) WHERE goal_id = ?", (today.isoformat(), root))


def release(conn: sqlite3.Connection, now: datetime, tz: ZoneInfo) -> None:
    """Hand out every pick-up whose time has come, each as an `assigned` item with a new id, so it is new for the
    inbox cursor and the inbox trigger. Runs before an inbox is read and before loam decides who is due, so an item
    arrives once, at the first of those after its time. A pick-up reads its time from the goal as it is then: moved
    or retimed, it follows (into the past: at once). Done or deleted, it waits, and arrives only if the goal is
    reopened or restored (see reopened); no longer assigned to its agent, it's dropped. Handed out, it's gone, so it
    never arrives twice. `now` is aware; `tz` the server's timezone, which the goal's date and time are in.

    First, what reached an agent before its time takes it back (recalled), so the item arrives again then."""
    stamp = _iso(now)
    with db.write(conn):
        conn.execute("DELETE FROM pickup WHERE agent_id IN (SELECT id FROM agent WHERE deleted_at IS NOT NULL)")
        recalled(conn, stamp, tz)
        for pickup in conn.execute("SELECT * FROM pickup").fetchall():
            row = conn.execute("SELECT * FROM goal WHERE id = ?", (pickup["goal_id"],)).fetchone()
            if row is not None and row["recur_freq"]:  # made recurring after it was assigned, too
                _release_series(conn, pickup, now.astimezone(tz).date(), stamp, tz)
            elif row is None or row["assignee_id"] != pickup["agent_id"]:  # purged, or someone else's now
                conn.execute("DELETE FROM pickup WHERE goal_id = ?", (pickup["goal_id"],))
            elif row["deleted_at"] or row["done_date"]:
                continue
            elif (due := due_at(conn, row, tz)) is not None and due <= stamp:
                _hand_out(conn, pickup, dict(row), due)
                conn.execute("DELETE FROM pickup WHERE goal_id = ?", (pickup["goal_id"],))


def recalled(conn: sqlite3.Connection, stamp: str, tz: ZoneInfo) -> None:
    """An open `assigned` item for a goal whose time is still to come (or can't be read), because it was assigned
    before it had that date or time, or was moved or retimed later since: the item is taken back and the goal waits
    as a pick-up again, by the same author, so it arrives with a new id at its time and makes its agent due then. In
    release's transaction, before anything reads an inbox or decides who is due, so an agent never starts on a goal
    before its time, however it got there. Only while the goal is open, live and still the item's agent's.

    staff-engineer: taken back means marked done (done_at), the one state that hides an item from the inbox, the
    due check and the run's tasks, without a new column; the item id is never reused. An occurrence of a series is
    left as it is: each is handed out once (_delivered), and it only reached its agent once its own time had come."""
    for item in conn.execute("SELECT i.* FROM inbox_item i JOIN goal g ON g.id = i.goal_id WHERE i.kind = 'assigned' AND i.done_at IS NULL"
                             " AND g.assignee_id = i.agent_id AND g.deleted_at IS NULL AND g.done_date IS NULL AND g.recur_freq IS NULL").fetchall():
        goal = conn.execute("SELECT * FROM goal WHERE id = ?", (item["goal_id"],)).fetchone()
        if (due := due_at(conn, goal, tz)) is None or due > stamp:
            log.info("timed task %s: taken back from agent %s until its time", goal["id"], item["agent_id"])
            conn.execute("UPDATE inbox_item SET done_at = ? WHERE id = ?", (stamp, item["id"]))
            conn.execute("INSERT INTO pickup (goal_id, agent_id, author_id, chain_depth, created_at, level) VALUES (?, ?, ?, ?, ?, ?)"
                         " ON CONFLICT (goal_id) DO NOTHING",
                         (goal["id"], item["agent_id"], item["author_id"], item["chain_depth"], item["created_at"], item["level"]))


def reopened(conn: sqlite3.Connection, principal: int, run_depth: int, goal: dict, tz: ZoneInfo) -> None:
    """After a goal or an occurrence was reopened (un-ticked) or restored through the API, inside that write. What
    hasn't reached its agent yet arrives at its time again; if that time has passed, at once, as if whoever reopened
    it had just assigned it. What has reached it doesn't arrive again. Before its time, release needs no help: a
    waiting goal's pick-up kept waiting, and an occurrence still to come is handed out when its day comes."""
    agent_id = goal["assignee_id"]
    if agent_id is None or goal["done_date"] or goal.get("_skipped") or goal.get("deleted_at"):
        return
    root, now = thread_of(goal["id"]), _now()
    waiting = conn.execute("SELECT 1 FROM pickup WHERE goal_id = ? AND agent_id = ?", (root, agent_id)).fetchone()
    if not waiting or (due := due_at(conn, goal, tz)) is None or due > now:
        return  # nothing timed is waiting for this agent (it had it at once, or already), or its time is still to come
    if root == goal["id"]:  # the goal's own pick-up, never handed out (that deletes it): re-assigned by the reopener
        if (item_depth := _depth(conn, principal, run_depth, agent_id)) is not None:
            conn.execute("UPDATE pickup SET author_id = ?, chain_depth = ?, created_at = ?, level = max(level, ?) WHERE goal_id = ?",
                         (principal, item_depth, now, agents.marked(conn, principal), root))
    elif not _delivered(conn, agent_id, goal["id"]):  # an occurrence release has passed, or not reached yet today
        _notify(conn, principal, run_depth, agent_id, "assigned", goal["id"], None, _clip(goal["title"]), now)


def detached(conn: sqlite3.Connection, principal: int, run_depth: int, occurrence_id: str, goal: dict, tz: ZoneInfo) -> None:
    """After an occurrence was moved to another horizon through the API and became `goal`, which keeps its assignee:
    handed out like any goal assigned by whoever moved it, unless the occurrence (or, on a retry, the goal) already
    was. The occurrence is skipped now, so its series never hands it out."""
    agent_id = goal["assignee_id"]
    if agent_id is None or goal["done_date"] or _delivered(conn, agent_id, occurrence_id, goal["id"]):
        return
    if conn.execute("SELECT 1 FROM pickup WHERE goal_id = ?", (goal["id"],)).fetchone() is None:
        _assign(conn, principal, run_depth, agent_id, goal, _now(), tz)


def run_since(conn: sqlite3.Connection, agent_id: int, run_id: int) -> int:
    """Where "new" starts for a run (loam.runs): the inbox cursor of the agent's run before it, chat runs aside; 0 for
    its first."""
    row = conn.execute("SELECT inbox_cursor FROM agent_run WHERE agent_id = ? AND id < ? AND trigger != 'chat' ORDER BY id DESC LIMIT 1",
                       (agent_id, run_id)).fetchone()
    return row[0] if row else 0


def run_assigned(conn: sqlite3.Connection, run_id: int) -> list[sqlite3.Row]:
    """The `assigned` items a run started with: its new ones, after `run_since` up to its own cursor, open then
    (one the agent marked done since still counts; one `recalled` as it started doesn't), oldest first. None for a chat
    run, which takes a turn, not items."""
    run = conn.execute("SELECT agent_id, inbox_cursor, started_at, trigger FROM agent_run WHERE id = ?", (run_id,)).fetchone()
    if run is None or run["trigger"] == "chat":
        return []
    return conn.execute("SELECT * FROM inbox_item WHERE agent_id = ? AND kind = 'assigned' AND goal_id IS NOT NULL AND id > ? AND id <= ?"
                        # staff-engineer: an item recalled as the run started has done_at equal to its started_at only because
                        # runs.start passes one `now` to inbox.release and to started_at; a second clock read there would let it in.
                        " AND (done_at IS NULL OR done_at > ?) ORDER BY id",
                        (run["agent_id"], run_since(conn, run["agent_id"], run_id), run["inbox_cursor"], run["started_at"])).fetchall()


# --- HTTP (/api/v1 only: the calling agent's own inbox) -----------------------------------------------------

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]


def to_json(row: sqlite3.Row, names: dict[int, str]) -> dict:
    """`provenance`: `owner` when you wrote it, `agent` when an agent did; a channel's message makes an item only when
    it's `owner`. `source`: where the text is, a `comment`, a `goal`, an `event` or a `message`. `level`: the
    level of the run that wrote it (ADR 0066); `restricted`: above `standard`."""
    source = "comment" if row["comment_id"] else "event" if row["event_id"] is not None else "message" if row["message_id"] is not None else "goal"
    return {"id": row["id"], "kind": row["kind"], "source": source, "goal_id": row["goal_id"], "event_id": row["event_id"],
            "message_id": row["message_id"], "comment_id": row["comment_id"], "author": names[row["author_id"]], "author_id": row["author_id"],
            "provenance": "owner" if row["author_id"] == agents.OWNER_ID else "agent", "chain_depth": row["chain_depth"],
            "at": row["created_at"], "excerpt": row["excerpt"], "done_at": row["done_at"], "restricted": bool(row["level"]),
            "level": levels.LEVELS[row["level"]]}


def listed(scopes: frozenset[str]) -> str | None:
    """The items an agent with these scopes (agents.api_scopes) sees in its inbox, as a condition on inbox_item:
    everything with `read` or `assigned`; with `messages` (a grant on a channel account, which opens the inbox:
    loam.tokens.INBOX) and neither, only its channel items, since it may not read goals. None with none of them: the
    gate refuses it the list."""
    if {"read", "assigned"} & scopes:
        return ""
    return " AND message_id IS NOT NULL" if "messages" in scopes else None


def _channel_only(request: Request) -> str:
    """`listed`, for the routes: an agent with neither scope reaches only `done` (with `write`), on any of its items."""
    return listed(request.state.scopes) or ""


@router.get("/inbox")
def get_inbox(conn: Conn, principal: Principal, request: Request, since: Annotated[int, Query(ge=0)] = 0,
              limit: Annotated[int, Query(ge=1, le=200)] = 100) -> dict:
    """The calling agent's open items after `since`, oldest first, at most `limit` and as many as fit the answer budget.
    `cursor` is the last one's id (`since` when there were none): send it as `since` next time to see only newer
    items; `more`, there are more after it. Pick-ups whose time has come arrive first. A marked item raises the run it's
    listed in to its level; none above what the agent is handed comes (agents.handable)."""
    release(conn, _clock(), ZoneInfo(request.app.state.settings.timezone))
    run_id = getattr(request.state, "in_run", None)
    cap = agents.handable(conn, principal, run_id)  # none above its clearance; outside a run, above its level
    rows = conn.execute(f"SELECT * FROM inbox_item WHERE agent_id = ? AND id > ? AND done_at IS NULL{_channel_only(request)} AND level <= ?"
                        " ORDER BY id LIMIT ?", (principal, since, cap, limit + 1)).fetchall()  # one more than asked: whether there are more
    read = {r["id"]: read_at(conn, principal, r) for r in rows}
    rows = [r for r in rows if read[r["id"]][0] <= cap]  # a message of an account, or a #private goal, above what it's handed: never shown
    names = agents.names(conn)
    items = [to_json(r, names) for r in rows]
    out = fill(items, 0, limit, lambda page, after: {"items": list(page), "cursor": page[-1]["id"] if page else since,
                                                     "more": after is not None}, budget(request))
    if (top := max((read[r["id"]] for r in rows[:len(out["items"])]), default=(0, "")))[0]:  # those listed
        agents.taint(conn, run_id, *top)
    return out


def read_at(conn: sqlite3.Connection, principal: int, row: sqlite3.Row) -> tuple[int, str]:
    """The level (a rank) reading an inbox item's excerpt is at, and why (ADR 0066, loam.tokens.READS: `marks`): its
    stored level (raised for good once its message or event is #private: loam.private_rules.mark_items), and a
    message's account (one purged since: the agent's clearance, failing closed). An event's mention is
    yours, as a goal's is: a mention is a decision to share, so its excerpt counts at its mark alone; the
    event itself is read at its calendar's level (loam.integrations.api). A #private message's or event's (by
    rule: loam.private_rules) is read at `private`, its excerpt being its subject or title."""
    from loam import goals, private_rules  # loam.goals imports this module

    found = [(row["level"], "an inbox item it read")]
    if row["goal_id"] is not None and goals.is_private(conn, row["goal_id"]):  # its excerpt is a #private goal's text
        found.append((levels.rank("private"), "a #private goal"))
    if row["message_id"] is not None and private_rules.messages(conn, [row["message_id"]]):
        found.append((private_rules.PRIVATE, "a #private message"))
    if row["event_id"] is not None and private_rules.events(conn, conn.execute("SELECT id, source_id, title FROM item WHERE id = ?", (row["event_id"],))):
        found.append((private_rules.PRIVATE, "a #private event"))
    if row["message_id"] is not None:
        account = conn.execute("SELECT g.name, a.level FROM item i JOIN integration_source s ON s.id = i.source_id"
                               " JOIN integration g ON g.id = s.integration_id JOIN account a ON a.integration_id = g.id WHERE i.id = ?",
                               (row["message_id"],)).fetchone()
        if account is None:
            found.append((levels.rank(agents.cleared(conn, principal)), "a message loam no longer has"))
        else:
            found.append((levels.rank(account["level"]), f"{account['name']}, a {account['level']} account"))
    return max(found, key=lambda f: f[0])


@router.post("/inbox/{item_id}/done")
def post_done(conn: Conn, principal: Principal, item_id: int, request: Request) -> dict:
    """Handled: it's no longer listed. Another agent's item is 404, like one that doesn't exist, and so is one on a
    `#private` goal hidden from it (never listed, so never named). Repeating is harmless.
    A status change: it answers the status alone, never the item's text, so a run at any level makes it and reads
    nothing by it (ADR 0066, loam.tokens.READS)."""
    from loam import goals  # loam.goals imports this module

    with db.write(conn):
        row = conn.execute(f"SELECT goal_id FROM inbox_item WHERE id = ? AND agent_id = ?{_channel_only(request)}", (item_id, principal)).fetchone()
        if row is None or (row["goal_id"] is not None and thread_of(row["goal_id"]) in goals.hidden(conn, principal)):
            raise NotFound("No such inbox item")
        conn.execute("UPDATE inbox_item SET done_at = coalesce(done_at, ?) WHERE id = ?", (_now(), item_id))
    done_at = conn.execute("SELECT done_at FROM inbox_item WHERE id = ?", (item_id,)).fetchone()[0]
    return written(request, {"id": item_id, "done_at": done_at}, modified_at=done_at)
