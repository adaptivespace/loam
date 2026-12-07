"""Goals: CRUD, ordering inside a period and a parent, subgoals, recurring series, move, soft delete. Plain
functions over a connection, plus the router.

A goal id is a ULID, or `recurrence:{rootId}:{date}` for one occurrence of a recurring goal (see
loam/recurrence.py for how a series is stored). Every function that takes an id from the API accepts both;
the series rows themselves are internal and never addressed directly.

`#private` (ADR 0066's amendment): a goal you mark is `private` whatever your goals' level, and so is every
subgoal. The marker is stored on each row (`private`): set on the whole subtree when it's marked (`mark`), and on a goal
made or moved under a marked one (`_inherit`), so moving it never unmarks it, and a copy or a series' new segment keeps
it. Only you unmark; an agent's write that would is `403 level`. Every agent-facing read of goals asks `visible`, the one
choke point: a `#private` goal is hidden from an agent that reads below `private` (agents.cleared: its clearance, in a
run under its ceiling), wherever it would show: lists, by id, search, its comments and files, its run's tasks, its inbox,
the briefing, links and tags. A run that may see one is raised to `private` by an answer that holds one, and only by
that (`answered`, where each goals route builds its answer). A task's ceiling (`ceiling`) is yours to set: lowering is
free, raising or removing takes a fresh code (ADR 0061).
"""

import hashlib
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from loam import agents, db, inbox, levels, recurrence, run_changes, tags
from loam.errors import Invalid, NotFound
from loam.http import ApiError, budget, fill, get_db, get_principal, get_today, utf8_max, written
from loam.periods import HORIZONS, period_end, period_start, shift

STEP = 1024.0
MAX_DEPTH = 3  # levels below a top-level goal: a goal at level 3 can't have children
KEEP = object()  # "leave as it is" for arguments where None is a meaningful value
PURGE_AFTER = timedelta(days=30)
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
# Fields an occurrence can override "this one", and the exception columns that hold them.
_OVERRIDES = {"title": ("title_override",), "notes_md": ("notes_override",),
              "start_time": ("start_time", "end_time"), "end_time": ("start_time", "end_time")}

Horizon = Literal["day", "week", "month", "quarter", "year", "life"]
Color = Literal["#ecce32", "#df496d", "#92ce14", "#278dea", "#955be0", "#f2713a"]
Freq = Literal["daily", "weekdays", "weekly", "monthly", "yearly"]
Apply = Literal["this", "following"]
Time = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Title = Annotated[str, Field(min_length=1, max_length=1000)]
TagList = Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=50)]
NOTES_BYTES = 30_000  # a goal's notes at most, as UTF-8: with its title and tags, one goal fits an agent's answer
Notes = Annotated[str, utf8_max(NOTES_BYTES)]
AgentName = Annotated[str, Field(min_length=1, max_length=40)]


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _encode(value: int) -> str:
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def new_ulid() -> str:
    return _encode((int(time.time() * 1000) << 80) | secrets.randbits(80))


def ulid_after(last: str | None) -> str:
    """A new ULID above `last`: ordered after it even within one millisecond, or with the clock set back."""
    new = new_ulid()
    if last is None or new > last:
        return new
    value = 0
    for c in last:
        value = value * 32 + _CROCKFORD.index(c)
    return _encode(value + 1)


# --- JSON ------------------------------------------------------------------------------------


def serialize(conn: sqlite3.Connection, rows: list, today: date | None = None, scope: set[str] | None = None,
              withheld: int = 2) -> list[dict]:
    """Goal JSON for a batch of goals and occurrences; related data is fetched once per batch, not per row. `scope`:
    the reader's reach (Scope), so a parent outside it is left out: `parent` and `in_parent` are null, `parent_id`
    stays (its own goal's structure, an id it can't read), as for a goal whose parent is gone. `withheld`: the highest
    mark (a rank) the reader is handed (agents.handable), so `comment_count` leaves out the comments above it."""
    rows = [dict(r) for r in rows]
    today = today or date.today()
    tag_map = tags.for_goals(conn, [r.get("_segment") or r["id"] for r in rows])
    parents = {k: v for k, v in _by_id(conn, "SELECT * FROM goal WHERE id IN ({})", {r["parent_id"] for r in rows} - {None}).items()
               if scope is None or k in scope}
    progress = _progress(conn, [r for r in rows if not r.get("_series")], today)
    comment_counts = _counts(conn, "comment", [r["id"] for r in rows], f" AND level <= {int(withheld)}")
    attachment_counts = _counts(conn, "attachment", [r["id"] for r in rows])
    series = recurrence.segments(conn, {r["_series"] for r in rows if r.get("_series")})
    shares = {
        (r["_series"], r["parent_id"]): recurrence.share(conn, r["_series"], parents[r["parent_id"]], today)
        for r in rows if r.get("_series") and r["parent_id"] in parents
    }
    names = agents.names(conn)
    return [
        _json(r, tag_map[r.get("_segment") or r["id"]], parents.get(r["parent_id"]), progress.get(r["id"], (0, 0)),
              series.get(r.get("_series")), shares.get((r.get("_series"), r["parent_id"])), comment_counts.get(r["id"], 0),
              attachment_counts.get(r["id"], 0), names)
        for r in rows
    ]


def to_json(conn: sqlite3.Connection, row, today: date | None = None, scope: set[str] | None = None, withheld: int = 2) -> dict:
    return serialize(conn, [row], today, scope, withheld)[0]


def _json(row: dict, tag_names: list[str], parent, progress: tuple[int, int], segs: list | None, share, comment_count: int,
          attachment_count: int, names: dict[int, str]) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "notes_md": row["notes_md"],
        "horizon": row["horizon"],
        "period_start": row["period_start"],
        "period_end": _end(row["horizon"], row["period_start"]),
        "start_time": row["start_time"],
        "end_time": row["end_time"],
        "color": row["color"],
        "done_date": row["done_date"],
        "done_auto": bool(row["done_auto"]),  # marked done because its last open child was ticked
        "copied_from": row["copied_from"],  # the goal it was planned again from, if any
        "tags": tag_names,
        "parent_id": row["parent_id"],
        "parent": parent and {"id": parent["id"], "title": parent["title"], "horizon": parent["horizon"],
                              "period_start": parent["period_start"], "period_end": _end(parent["horizon"], parent["period_start"])},
        "progress": {"done": progress[0], "total": progress[1]},
        "recurring": bool(row["recur_freq"]),
        "series_id": row.get("_series"),
        "occurrence_date": row.get("_date"),
        # anchor: the date the rule counts from, e.g. the 31st of a monthly series that shows Feb 28
        # days: a weekly rule's chosen days, else null
        "recur": {"freq": row["recur_freq"], "until": recurrence.series_end(segs), "anchor": row["recur_anchor"],
                  "days": recurrence.days_of(row)} if row["recur_freq"] else None,
        "skipped": row.get("_skipped", False),
        "in_parent": share and {"done": share[0], "total": share[1]},  # this series' part of its parent's progress
        "comment_count": comment_count,
        "attachment_count": attachment_count,
        "assignee": None if row["assignee_id"] is None else names[row["assignee_id"]],  # its name today
        "assignee_id": row["assignee_id"],
        "private": bool(row.get("private", 1)),  # marked #private (a row loam can't place is, failing closed)
        "ceiling": None if row.get("ceiling") is None else levels.LEVELS[row["ceiling"]],  # a task's
        "sort_period": row["sort_period"],
        "sort_parent": row["sort_parent"],
        "created_at": row["created_at"],
        "modified_at": row["modified_at"],
        "created_by": names[row["created_by_id"]],
        "modified_by": names[row["modified_by_id"]],
        "created_by_id": row["created_by_id"],
        "modified_by_id": row["modified_by_id"],
    }


def _end(horizon: str | None, start: str | None) -> str | None:
    return period_end(horizon, date.fromisoformat(start)).isoformat() if start else None


def _by_id(conn: sqlite3.Connection, sql: str, ids) -> dict[str, sqlite3.Row]:
    ids = list(ids)
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        out |= {r["id"]: r for r in conn.execute(sql.format(",".join("?" * len(chunk))), chunk)}
    return out


def _counts(conn: sqlite3.Connection, table: str, ids: list[str], where: str = "") -> dict[str, int]:
    """{goal id: its rows in `table`}: comments or attachments, both keyed by the goal's API id; `where` narrows them."""
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        for r in conn.execute(
            f"SELECT goal_id, COUNT(*) AS n FROM {table} WHERE goal_id IN ({','.join('?' * len(chunk))}){where} GROUP BY goal_id", chunk
        ):
            out[r["goal_id"]] = r["n"]
    return out


def _progress(conn: sqlite3.Connection, rows: list[dict], today: date) -> dict[str, tuple[int, int]]:
    """(done, total) children per goal. A recurring child counts its occurrences in the parent's period."""
    by_id = {r["id"]: r for r in rows}
    out: dict[str, tuple[int, int]] = {}
    series: dict[str, set[str]] = {}
    ids = list(by_id)
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        for c in conn.execute(
            "SELECT id, parent_id, done_date, recur_freq, series_root_id FROM goal"
            f" WHERE parent_id IN ({','.join('?' * len(chunk))}) AND deleted_at IS NULL",
            chunk,
        ):
            if c["recur_freq"]:
                series.setdefault(c["parent_id"], set()).add(recurrence.root_of(c))
            else:
                done, total = out.get(c["parent_id"], (0, 0))
                out[c["parent_id"]] = (done + (c["done_date"] is not None), total + 1)
    for parent_id, roots in series.items():
        for root in roots:
            done, total = out.get(parent_id, (0, 0))
            d, t = recurrence.share(conn, root, by_id[parent_id], today)
            out[parent_id] = (done + d, total + t)
    return out


# --- reads -----------------------------------------------------------------------------------


def get(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row:
    """A live, non-recurring goal row."""
    row = conn.execute("SELECT * FROM goal WHERE id = ? AND deleted_at IS NULL AND recur_freq IS NULL", (goal_id,)).fetchone()
    if row is None:
        raise NotFound(f"Goal {goal_id} not found")
    return row


def find(conn: sqlite3.Connection, goal_id: str) -> dict:
    """Any goal by its API id: a goal row, or an occurrence (skipped ones too, flagged)."""
    if recurrence.parse_id(goal_id):
        _, d, _, seg, exc = _resolve(conn, goal_id)
        return recurrence.occurrence(seg, d, exc)
    return dict(get(conn, goal_id))


def _resolve(conn: sqlite3.Connection, goal_id: str):
    """(root id, original date, live segments, the segment generating it, its exception) for an occurrence id."""
    parsed = recurrence.parse_id(goal_id)
    if parsed is None:
        raise NotFound(f"Goal {goal_id} not found")
    root, d = parsed
    segs = recurrence.segments(conn, [root])[root]
    seg = recurrence.segment_for(segs, d)
    if seg is None:
        raise NotFound(f"Goal {goal_id} not found")
    return root, d, segs, seg, recurrence.exception(conn, root, d)


def list_window(conn: sqlite3.Connection, horizons: list[str], start: date | None, end: date | None, *, skipped: bool = False) -> list[dict]:
    """Goals and occurrences whose period overlaps [start, end). Periods tile the timeline, so a period
    overlaps the window exactly when it starts at or after the period containing `start` and before `end`;
    that keeps the query on the stored period_start index. Series are expanded separately."""
    clauses, params = [], []
    for h in horizons or HORIZONS:
        if h == "life":
            clauses.append("(horizon = 'life')")
        elif start is None or end is None:
            raise Invalid("from and to are required for every horizon except life")
        else:
            clauses.append("(horizon = ? AND period_start >= ? AND period_start < ?)")
            params += [h, period_start(h, start).isoformat(), end.isoformat()]
    if start and end and end <= start:
        raise Invalid("to must be after from")
    sql = f"SELECT * FROM goal WHERE deleted_at IS NULL AND recur_freq IS NULL AND ({' OR '.join(clauses)})"
    rows = [dict(r) for r in conn.execute(sql, params)]
    for h in horizons or HORIZONS:
        if h in recurrence.ALLOWED:
            rows += recurrence.expand(conn, h, period_start(h, start), end, skipped=skipped)
    return sorted(rows, key=lambda r: (r["period_start"] or "", r["sort_period"], r["id"]))


def children(conn: sqlite3.Connection, parent_id: str, today: date | None = None) -> list[dict]:
    get(conn, parent_id)
    rows = conn.execute("SELECT * FROM goal WHERE parent_id = ? AND deleted_at IS NULL ORDER BY sort_parent, id", (parent_id,))
    return representatives(conn, rows.fetchall(), today or date.today())


def subtree(conn: sqlite3.Connection, ids: list[str], today: date | None = None) -> list[dict]:
    """Every live descendant of the given goals (not the goals themselves)."""
    if not ids:
        return []
    rows = conn.execute(
        "WITH RECURSIVE down(id, n) AS ("
        f"  SELECT id, 0 FROM goal WHERE parent_id IN ({','.join('?' * len(ids))}) AND deleted_at IS NULL"
        "  UNION SELECT g.id, n + 1 FROM goal g JOIN down ON g.parent_id = down.id WHERE g.deleted_at IS NULL AND n < ?)"
        " SELECT goal.* FROM goal JOIN down USING (id) ORDER BY down.n, goal.sort_parent, goal.id",
        (*ids, MAX_DEPTH),
    )
    return representatives(conn, rows.fetchall(), today or date.today())


def representatives(conn: sqlite3.Connection, rows: list, today: date) -> list[dict]:
    """Replace a recurring child's series rows with one occurrence: the next one in its parent's period."""
    out, seen = [], set()
    for r in rows:
        if not r["recur_freq"]:
            out.append(dict(r))
        elif recurrence.root_of(r) not in seen:
            seen.add(recurrence.root_of(r))
            occ = _representative(conn, recurrence.root_of(r), r["parent_id"], today)
            if occ:
                out.append(occ)
    return out


def _representative(conn: sqlite3.Connection, root: str, parent_id: str | None, today: date) -> dict | None:
    """One occurrence standing for a series: the current or next one in the parent's period, or, without a
    dated parent, the current or next one overall (the last one, once the series has ended)."""
    segs = recurrence.segments(conn, [root])[root]
    if not segs:
        return None
    parent = parent_id and conn.execute("SELECT * FROM goal WHERE id = ?", (parent_id,)).fetchone()
    now = period_start(segs[0]["horizon"], today)
    if parent and parent["period_start"]:
        lo = date.fromisoformat(parent["period_start"])
        windows = [(lo, shift(parent["horizon"], lo, 1))]
    else:
        windows = [(now, now + timedelta(days=800)), (date.fromisoformat(segs[0]["period_start"]), now)]
    for lo, hi in windows:
        excs = recurrence.exceptions(conn, [root], lo, hi)
        occs = [recurrence.occurrence(seg, d, excs.get((root, d.isoformat()))) for seg, d in recurrence.generate(segs, lo, hi)]
        occs = [o for o in occs if not o["_skipped"]]
        if occs:
            return next((o for o in occs if o["_date"] >= now.isoformat()), occs[-1])
    return None


def search(conn: sqlite3.Connection, q: str | None, open_only: bool, tag_keys: list[str], today: date, limit: int = 50,
           assignee: int | None = None, scope: set[str] | None = None) -> list[dict]:
    """Goals in every period whose title contains q (any case), that are assigned to `assignee` if given, and in
    `scope` (an agent's reach) if given: open ones first, then the nearest to today. A recurring goal appears once,
    as its current or next occurrence."""
    needle = (q or "").casefold()
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM goal WHERE deleted_at IS NULL")}
    tagged = tags.goals_with_any(conn, tag_keys) if tag_keys else None
    hits, roots = [], set()
    for r in rows.values():
        if needle not in r["title"].casefold() or (tagged is not None and r["id"] not in tagged):
            continue
        if (assignee is not None and r["assignee_id"] != assignee) or (scope is not None and r["id"] not in scope):
            continue
        if r["recur_freq"]:
            roots.add(recurrence.root_of(r))
        elif not (open_only and r["done_date"]):
            hits.append(dict(r))
    for root in roots:
        occ = _representative(conn, root, None, today)
        if occ and not (open_only and occ["done_date"]):
            hits.append(occ)

    def distance(r: dict) -> int:
        while r["horizon"] is None and r["parent_id"] in rows:  # a checklist item is as near as its dated ancestor
            r = rows[r["parent_id"]]
        if not r["period_start"]:
            return 10**6
        start = date.fromisoformat(r["period_start"])
        end = period_end(r["horizon"], start)
        return 0 if start <= today <= end else min(abs((start - today).days), abs((end - today).days))

    # Among equals (copies of a ritual share a title), the newest copy first, as loam made them: not by id, whose ULID
    # has a client's clock when the client named it. It decides which tasks an agent's run gets (runs.MAX_TASKS).
    # staff-engineer: two made in one millisecond still tie on the id's random part; rowid would order them, but an
    # occurrence here is built, not a row. Add it if copies ever come that fast from more than a script.
    hits.sort(key=lambda r: (r["created_at"], r["id"]), reverse=True)
    return sorted(hits, key=lambda r: (r["done_date"] is not None, distance(r), r["title"].casefold()))[:limit]


def reach(conn: sqlite3.Connection, agent_id: int) -> set[str]:
    """The goal rows an agent with goals `assigned` reads (docs/API.md, Data flow and delegation), with their comments and files: its
    own and their subgoals (own_reach), and those it was mentioned on (mentioned_on). A reply, or a goal it commented
    on, shares nothing. Deleted goals are out."""
    return own_reach(conn, agent_id) | mentioned_on(conn, agent_id)


def own_reach(conn: sqlite3.Connection, agent_id: int, *, deleted: bool = False) -> set[str]:
    """The goal rows an agent with goals `assigned` reads and writes in full: those assigned to it (each segment of a
    series, whose assignee is series-wide) or that it created, and their subgoals at any depth. A goal it created is
    its own text, and refusing it new goals would leave it no way to file one for you. `deleted` keeps
    deleted rows in, for a delete's retry or a restore."""
    live, live_g = ("", "") if deleted else (" AND deleted_at IS NULL", " AND g.deleted_at IS NULL")
    return {r[0] for r in conn.execute(
        f"WITH RECURSIVE mine(id) AS (SELECT id FROM goal WHERE (assignee_id = ? OR created_by_id = ?){live}"
        f" UNION SELECT g.id FROM goal g JOIN mine ON g.parent_id = mine.id{live_g}) SELECT id FROM mine",
        (agent_id, agent_id))}


def mentioned_on(conn: sqlite3.Connection, agent_id: int, *, restricted_only: bool = False) -> set[str]:
    """The goal rows the agent was mentioned on, to read and comment on: derived from its `mention` inbox items, so
    it's shared exactly where a mention reached it (loam.inbox: in a goal's title or notes or a comment, or an
    event's text for the goals linked to that event when it was mentioned). No item, no share: a mention refused with
    403 delegation (the write is undone), past the chain cap, an agent's of itself, or someone else's text a sync
    brought in. The whole thread is shared (a series: every segment), not its subgoals. It lasts while the goal lives:
    marking the item done doesn't end it, nor does editing the mention away.

    `restricted_only`: only those a marked mention shares (led_level).

    staff-engineer: an event's mention shares a goal only if it was linked by then (fail closed: a later link isn't a
    decision to share), and only while that instance is still stored. Un-sharing would need a record of its own."""
    found = [g for _, g, _ in _mentions(conn, "agent_id = ?" + (" AND level > 0" if restricted_only else ""), (agent_id,))]
    if not found:
        return set()
    threads = json.dumps(sorted({inbox.thread_of(g) for g in found}))
    return {r[0] for r in conn.execute(
        "SELECT id FROM goal WHERE deleted_at IS NULL"
        " AND (id IN (SELECT value FROM json_each(?)) OR series_root_id IN (SELECT value FROM json_each(?)))", (threads, threads))}


def _mentions(conn: sqlite3.Connection, where: str, args: tuple) -> list[sqlite3.Row]:
    """(agent_id, goal_id, level) for each mention that shares a goal (mentioned_on): an item on the goal, or on an event
    the goal was linked to by then; `where` narrows them by agent_id, goal_id or level."""
    return conn.execute(
        "SELECT agent_id, goal_id, level FROM (SELECT agent_id, goal_id, level FROM inbox_item WHERE kind = 'mention' AND goal_id IS NOT NULL"
        " UNION ALL SELECT n.agent_id, l.goal_id, n.level FROM inbox_item n JOIN item i ON i.id = n.event_id"
        " JOIN item_goal_link l ON l.source_id = i.source_id AND l.remote_key = i.remote_key AND l.created_at <= n.created_at"
        f" WHERE n.kind = 'mention') WHERE {where}", args).fetchall()


def readers(conn: sqlite3.Connection, goal_id: str) -> set[int]:
    """The live agents whose reach holds the goal (an occurrence: any row of its series), for agents.check_goal_write:
    `reach` turned round, so a write asks once rather than computing every agent's reach. own_reach walked up (the
    assignee or creator of the goal or of a live ancestor), and mentioned_on's mentions of its thread.

    staff-engineer: tests/test_goal_writes.py checks this agrees with `reach` for every agent and goal. At 10k goals and
    10k mention items it takes about 1 ms, mostly the scan of the mention items (inbox_item has no goal_id index)."""
    thread = inbox.thread_of(goal_id)
    live = conn.execute("SELECT id, series_root_id FROM goal WHERE (id = ? OR series_root_id = ?) AND deleted_at IS NULL",
                        (thread, thread)).fetchall()
    rows = {r["id"] for r in live}
    if not rows:
        return set()
    keys = sorted(rows | {r["series_root_id"] for r in live if r["series_root_id"]})  # mentioned_on shares a row by its id or its series'
    found = {p for r in conn.execute(
        "WITH RECURSIVE up(id, parent_id, assignee_id, created_by_id) AS (SELECT id, parent_id, assignee_id, created_by_id FROM goal"
        " WHERE id IN (SELECT value FROM json_each(?)) UNION SELECT g.id, g.parent_id, g.assignee_id, g.created_by_id FROM goal g"
        " JOIN up ON g.id = up.parent_id AND g.deleted_at IS NULL) SELECT assignee_id, created_by_id FROM up",
        (json.dumps(sorted(rows)),)) for p in r}
    found |= {a for a, g, _ in _mentions(conn, "goal_id IN (SELECT value FROM json_each(?))" + " OR goal_id GLOB ?" * len(keys),
                                      (json.dumps(keys), *(recurrence.occurrence_id(k, "*") for k in keys))) if inbox.thread_of(g) in keys}
    return {a for (a,) in conn.execute("SELECT id FROM agent WHERE deleted_at IS NULL") if a in found}


def led_level(conn: sqlite3.Connection, agent_id: int, scope: set[str] | None) -> int:
    """The highest mark (a rank, ADR 0066) among what another agent wrote that leads into the agent's reach: a
    goal in `scope` (its reach; None: every goal) that a marked mention shares (a goal's title or notes, a comment, an event
    the goal was linked to by then), that a marked `assigned` item or waiting pick-up names, or that any other marked item
    still open names; done or not. That goal's title and notes aren't marked, so the agent acts at least at that level
    while it's in reach (agents.led); once it's out (unassigned, deleted), it carries nothing in. 0: nothing.

    A `#private` goal carries nothing in either (the owner, 2026-12-07): its own mark covers its text, since every read
    that answers it raises the run to `private` (`answered`), and a `private` run writes goal text only into `#private`
    goals (agents.check_goal_write, while your goals are below `private`)."""
    return led_by(conn, agent_id, scope)[0]


def led_by(conn: sqlite3.Connection, agent_id: int, scope: set[str] | None, run_id: int | None = None) -> tuple[int, str]:
    """`led_level`, and the first item at it (by level, then goal), in words, for the run it raises (`run_id`,
    agents.taint_reading): "an assigned task on “Plan the review”, marked restricted when assistant wrote it", "a
    pick-up of …", "a mention on …". A reason holds nothing above the level it raises the run to, since the run may
    write it there and a chat hands it on (loam.chat): never the item's text, a goal's title only at or below the item's
    level (`_led_goal`), and an item above what the run reads, withheld from it, not at all (LED_ABOVE). (0, "") for
    nothing."""
    scope = _unmarked_live(conn) if scope is None else scope - private_rows(conn)  # led_level's rows: never a #private or deleted goal
    cap = levels.rank(agents.cleared(conn, agent_id, run_id))
    out, why = 0, ""
    for g, level, kind, author in conn.execute(
            "SELECT goal_id, level, kind, author_id FROM inbox_item WHERE agent_id = ? AND level > 0 AND goal_id IS NOT NULL"
            " AND (kind = 'assigned' OR done_at IS NULL)"
            " UNION SELECT goal_id, level, 'pickup', author_id FROM pickup WHERE agent_id = ? AND level > 0 ORDER BY 2 DESC, 1, 3",
            (agent_id, agent_id)):
        if level > out and inbox.thread_of(g) in scope:
            what = {"assigned": "an assigned task on", "pickup": "a pick-up of", "mention": "a mention on"}.get(kind, "a reply on")
            out, why = level, LED_ABOVE if level > cap else (
                f"{what} {_led_goal(conn, agent_id, g, run_id, level)}, marked {levels.LEVELS[level]} when {agents.names(conn)[author]} wrote it")
    marked = sorted(((g, level) for _, g, level in _mentions(conn, "agent_id = ? AND level > 0", (agent_id,)) if level > out),
                    key=lambda m: (-m[1], m[0]))
    shared = mentioned_on(conn, agent_id, restricted_only=True) if marked else set()
    for g, level in marked:
        if level > out and shared & scope & _thread_rows(conn, g):
            out, why = level, LED_ABOVE if level > cap else f"a mention on {_led_goal(conn, agent_id, g, run_id, level)}, marked {levels.LEVELS[level]}"
    return out, why


LED_ABOVE = "something another agent marked on a goal it reads"  # led_by's reason for an item above what the run reads: unnamed


def _led_goal(conn: sqlite3.Connection, agent_id: int, goal_id: str, run_id: int | None, level: int) -> str:
    """The goal an item at `level` (a rank) that led a run names, in its reason: by its title only where your goals'
    level is at or below the item's, the level the reason raises the run to: "“…”"; otherwise "a goal". `led_by` leaves
    a #private goal out, so none is named; one that got here anyway, or is hidden from the run (`hidden`, its ceiling
    counted), is "a #private goal", failing closed."""
    thread = inbox.thread_of(goal_id)
    row = conn.execute("SELECT title, private FROM goal WHERE id = ?", (thread,)).fetchone()
    if row is None:
        return "a goal"
    if row["private"] or thread in hidden(conn, agent_id, run_id):
        return "a #private goal"
    return "a goal" if levels.rank(levels.own(conn)["goals"]) > level else f"“{row['title']}”"


def _unmarked_live(conn: sqlite3.Connection) -> set[str]:
    """Every goal row that isn't deleted or `#private`: led_level's scope for an agent that reads every goal.

    staff-engineer: a scan of `goal` per call (about 2 ms at 10k rows, as `visible` hiding is), for an agent with `read`.
    A query of the named goals alone is the upgrade, if it ever matters."""
    return {r[0] for r in conn.execute("SELECT id FROM goal WHERE deleted_at IS NULL AND private = 0")}


def _thread_rows(conn: sqlite3.Connection, goal_id: str) -> set[str]:
    """The live rows of the goal's thread (a series: every segment), as mentioned_on shares them."""
    thread = inbox.thread_of(goal_id)
    return {r[0] for r in conn.execute("SELECT id FROM goal WHERE deleted_at IS NULL AND (id = ? OR series_root_id = ?)", (thread, thread))}


def check_write(request: Request, conn: sqlite3.Connection, goal_id: str | None, *, comment: bool = False) -> None:
    """Where an agent with goals `assigned` may write, before anything is written, the calendar
    included: anything into its own goals (own_reach); only comments (`comment`) on a goal it was mentioned on, else
    403 mention_only; nothing into any other goal: 404, as a read answers, so a write can't probe which goals exist.
    An occurrence is judged by its series. You and other agents are unaffected (the routes' own rules apply)."""
    if goal_id is None or getattr(request.state, "scopes", None) is None:
        return
    row, agent_id = inbox.thread_of(goal_id), request.state.principal  # an occurrence: its series' first row
    if row in hidden(conn, agent_id):  # #private, below what it reads: not there
        raise NotFound(f"Goal {goal_id} not found")
    mine = "assigned" not in request.state.scopes or row in own_reach(conn, agent_id, deleted=True)
    if not mine and row not in mentioned_on(conn, agent_id):
        raise NotFound(f"Goal {goal_id} not found")
    request.state.checked = {*getattr(request.state, "checked", ()), goal_id}  # there for the caller: a refusal from here on says so (_refusals)
    if not mine and not comment:
        raise ApiError(403, "mention_only", "You were mentioned on this goal: that lets you read it and comment on it, not change it")


# --- #private goals and what an agent sees ---------------------------------------------------------------


def private_rows(conn: sqlite3.Connection) -> set[str]:
    """Every goal row marked `#private` (each subgoal of a marked goal is marked too), deleted ones included."""
    return {r[0] for r in conn.execute("SELECT id FROM goal WHERE private = 1")}


def hidden(conn: sqlite3.Connection, principal: int, run_id: int | None = None) -> set[str]:
    """The goal rows hidden from `principal` now: every `#private` one from an agent that reads below `private`
    (agents.cleared: its clearance, in a run under its ceiling: `run_id`, else the request's); none from you or a sync."""
    if principal <= agents.OWNER_ID or not levels.above("private", agents.cleared(conn, principal, run_id)):
        return set()
    return private_rows(conn)


def visible(conn: sqlite3.Connection, principal: int, scopes: frozenset[str] | set[str]) -> set[str] | None:
    """The goal rows `principal` reads, by its scopes (its live ones, agents.live_scopes): the one choke point every
    agent-facing read of goals goes through (the goal routes' `Scope`, search, a run's tasks, memory, a chat's items,
    the briefing). None: every goal (you, a sync, an agent with `read` that nothing is hidden from); with `assigned`, its
    reach; with neither, none. Less every `#private` goal for an agent that reads below `private` (`hidden`).

    staff-engineer: hiding from an agent with `read` lists every goal row id (a scan of `goal`, about 2 ms at 10k rows)
    only while a `#private` goal exists and it reads below `private`; a set keeps every reader's `within` as it is."""
    if principal <= agents.OWNER_ID:
        return None
    seen = reach(conn, principal) if "assigned" in scopes else None if "read" in scopes else set()
    if not (gone := hidden(conn, principal)):
        return seen
    return (seen if seen is not None else {r[0] for r in conn.execute("SELECT id FROM goal")}) - gone


def is_private(conn: sqlite3.Connection, goal_id: str | None, *, unknown: bool = True) -> bool:
    """Whether the goal (an occurrence: its series) is `#private`. One loam can't find is `unknown`: `private` for what
    is read (failing closed), not for a write check, which mustn't let a write through on it (agents.check_goal_write)."""
    if goal_id is None:
        return False
    row = conn.execute("SELECT private FROM goal WHERE id = ?", (inbox.thread_of(goal_id),)).fetchone()
    return unknown if row is None else bool(row["private"])


def answered(request: Request, conn: sqlite3.Connection, goal_ids: Iterable[str | None]) -> None:
    """A run's answer that holds a `#private` goal or what belongs to it (a subgoal, a child's parent, a comment, a
    file, a linked event: each given here by its goal's id) raises the run to `private` (agents.taint), and only that
    answer: every goals route calls this where it builds its answer, before it leaves (ADR 0066's amendment of
    2026-12-07). One loam can't find counts as `#private` (`is_private`, failing closed). Outside a run, nothing."""
    run_id = getattr(request.state, "in_run", None)
    if run_id is not None and any(is_private(conn, t) for t in {inbox.thread_of(g) for g in goal_ids if g}):
        agents.taint(conn, run_id, levels.rank("private"), "a #private goal")


def answered_goals(request: Request, conn: sqlite3.Connection, found: list[dict]) -> list[dict]:
    """`answered` for goals as serialize gives them: each, and its parent where it's shown."""
    answered(request, conn, [i for g in found for i in (g["id"], g["parent"] and g["parent"]["id"])])
    return found


def _written(request: Request, conn: sqlite3.Connection, goal: dict) -> dict:
    """What a goal write answers (http.written), `answered` when that's the goal in full (a token with `read`)."""
    out = written(request, goal)
    if out is goal:
        answered_goals(request, conn, [goal])
    return out


def _subtree(thread: str) -> tuple[str, tuple]:
    """The SQL for a goal's thread rows (a series: every segment) and every subgoal below them, as a CTE `t`."""
    return ("WITH RECURSIVE t(id) AS (SELECT id FROM goal WHERE id = ? OR series_root_id = ?"
            " UNION SELECT g.id FROM goal g JOIN t ON g.parent_id = t.id)", (thread, thread))


def mark(conn: sqlite3.Connection, goal_id: str, on: bool, principal: int) -> None:
    """Mark the goal `#private` (`on`): its thread and every subgoal below; or unmark it: its thread alone, so each subgoal
    stays `#private` until it's unmarked itself (you may have marked it on its own). Inside the caller's write."""
    thread = inbox.thread_of(goal_id)
    cte, args = _subtree(thread) if on else ("WITH t(id) AS (SELECT id FROM goal WHERE id = ? OR series_root_id = ?)", (thread, thread))
    conn.execute(f"{cte} UPDATE goal SET private = ?, modified_at = ?, modified_by_id = ? WHERE id IN t AND private != ?",
                 (*args, int(on), now_iso(), principal, int(on)))


def _inherit(conn: sqlite3.Connection, goal_id: str, principal: int) -> None:
    """A goal made or moved under a `#private` goal is `#private` too, with its subtree."""
    thread = inbox.thread_of(goal_id)
    if conn.execute("SELECT 1 FROM goal g JOIN goal p ON p.id = g.parent_id WHERE (g.id = ? OR g.series_root_id = ?) AND p.private = 1"
                    " AND g.private = 0", (thread, thread)).fetchone():
        mark(conn, thread, True, principal)


def _check_marking(conn: sqlite3.Connection, goal_id: str) -> None:
    """Marking the goal (its thread and every subgoal: `mark`, `_inherit`) leaves no assignee below `private` in it
    (`_check_assignee_clearance`: 422 naming one), checked before anything is written."""
    cte, args = _subtree(inbox.thread_of(goal_id))
    for (agent_id,) in conn.execute(f"{cte} SELECT DISTINCT assignee_id FROM goal WHERE id IN t AND assignee_id IS NOT NULL", args).fetchall():
        _check_assignee_clearance(conn, None, agent_id, True)


def _check_retry(request: Request, conn: sqlite3.Connection, goal_id: str | None) -> None:
    """A client's id that a goal has already makes a retry, which answers that goal (`create`, `plan_again`, `_detach`):
    404, as any goal it can't read is, before anything is written, when the goal is hidden from the caller (`hidden`:
    `#private`, and the caller reads below `private`, a run's ceiling counted). A `#private` goal's id sent as a
    new one's would hand back its text. Any other goal's retry answers as before: `written` hands its whole object only
    to a token with `read`, which reads every goal not hidden, and `{id, modified_at}` to the rest, so a write-only
    token's retry of its own create stays the idempotent 200 it was. Judged by the row: a series' first row and a deleted
    one count as the write answers them."""
    row = conn.execute("SELECT deleted_at FROM goal WHERE id = ?", (goal_id,)).fetchone() if goal_id else None
    if row is None or getattr(request.state, "scopes", None) is None:
        return
    if goal_id in hidden(conn, request.state.principal):
        raise NotFound(f"Goal {goal_id} not found")


def _check_assignee_clearance(conn: sqlite3.Connection, goal_id: str | None, agent_id: int | None, marked: bool | None = None) -> None:
    """A `#private` goal (`marked`, else as stored) is assigned only to an agent cleared for `private`: one below would
    never see it. Its own clearance, not a run's ceiling: a task's ceiling hides it from that task's runs."""
    if agent_id is None or not (is_private(conn, goal_id) if marked is None else marked):
        return
    row = conn.execute("SELECT name, clearance FROM agent WHERE id = ?", (agent_id,)).fetchone()
    if row is not None and levels.above("private", row["clearance"]):
        raise Invalid(f"This goal is #private, and {row['name']}'s clearance is {row['clearance']}, so it would never see it:"
                      " raise its clearance to private first, or unmark the goal")


def within(scope: set[str] | None, goal: dict) -> bool:
    """Whether a goal or occurrence (by the row behind it) is in `scope`; None is everything."""
    return scope is None or (goal.get("_segment") or goal["id"]) in scope


def readable(conn: sqlite3.Connection, scope: set[str] | None, goal_id: str) -> dict:
    """The goal, if the caller may read it: outside its reach it's 404, as if it didn't exist."""
    goal = find(conn, goal_id)
    if not within(scope, goal):
        raise NotFound(f"Goal {goal_id} not found")
    return goal


def history(conn: sqlite3.Connection, goal_id: str) -> list[dict]:
    """Every live goal in a goal's family: the goal, what it was planned again from (and so on up), and
    every copy planned from any of them. Newest first, as loam made them: not by id, whose ULID orders two copies made
    in one millisecond at random and a client's by the client's clock; rowid breaks a tie in created_at."""
    row = find(conn, goal_id)
    root, cur, seen = row["id"], row.get("copied_from"), {row["id"]}
    while cur and cur not in seen:
        seen.add(cur)
        source = conn.execute("SELECT id, copied_from FROM goal WHERE id = ?", (cur,)).fetchone()
        if source is None:  # planned from an occurrence, or from something purged since: the chain ends here
            break
        root, cur = source["id"], source["copied_from"]
    rows = conn.execute(
        "WITH RECURSIVE family(id) AS (SELECT ? UNION SELECT g.id FROM goal g JOIN family ON g.copied_from = family.id)"
        " SELECT goal.* FROM goal JOIN family USING (id) WHERE deleted_at IS NULL AND recur_freq IS NULL"
        " ORDER BY created_at DESC, goal.rowid DESC",
        (root,),
    )
    return [dict(r) for r in rows]


def _ancestors(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    """Parent first, then its parent, up to the top-level goal."""
    out, cur = [], conn.execute("SELECT * FROM goal WHERE id = ?", (goal_id,)).fetchone()
    while cur is not None and cur["parent_id"] and len(out) <= MAX_DEPTH + 1:
        cur = conn.execute("SELECT * FROM goal WHERE id = ?", (cur["parent_id"],)).fetchone()
        if cur is not None:
            out.append(cur)
    return out


def _height(conn: sqlite3.Connection, goal_id: str) -> int:
    """Levels of live descendants below a goal: 0 without children."""
    return conn.execute(
        "WITH RECURSIVE down(id, n) AS (SELECT ?, 0 UNION SELECT g.id, n + 1 FROM goal g JOIN down ON g.parent_id = down.id"
        " WHERE g.deleted_at IS NULL AND n <= ?) SELECT MAX(n) FROM down",
        (goal_id, MAX_DEPTH + 1),
    ).fetchone()[0]


def _check_parent(conn: sqlite3.Connection, goal_id: str | None, parent_id: str) -> sqlite3.Row:
    """A parent must exist and not repeat, must not be the goal or below it, and the subtree must fit."""
    parent = conn.execute("SELECT * FROM goal WHERE id = ? AND deleted_at IS NULL", (parent_id,)).fetchone()
    if recurrence.parse_id(parent_id) or (parent is not None and parent["recur_freq"]):
        raise Invalid("a repeating goal can't have subgoals")
    if parent is None:
        raise NotFound(f"Goal {parent_id} not found")
    ancestors = _ancestors(conn, parent_id)
    if goal_id and (parent_id == goal_id or goal_id in {a["id"] for a in ancestors}):
        raise Invalid("a goal can't be nested under itself")
    if len(ancestors) + 1 + (_height(conn, goal_id) if goal_id else 0) > MAX_DEPTH:
        raise Invalid(f"subgoals go at most {MAX_DEPTH} levels deep")
    return parent


def _effective_slot(conn: sqlite3.Connection, row) -> tuple[str, str | None]:
    """A checklist subgoal has no horizon of its own; it lives in its nearest dated ancestor's slot."""
    for r in [row, *_ancestors(conn, row["id"])]:
        if r["horizon"]:
            return r["horizon"], r["period_start"]
    return "life", None


def _slot(horizon: str | None, d: date | None) -> str | None:
    if horizon is None or horizon == "life":
        return None
    if d is None:
        raise Invalid(f"date is required for horizon {horizon}")
    return period_start(horizon, d).isoformat()


def _first(slot: str, freq: str, days=None) -> str:
    """Where a series or segment from `slot` starts: its first occurrence, the slot itself except for weekdays from a
    Saturday or Sunday (the next Monday), or weekly on chosen days from another day (the next of them). Ids and
    "this and following" take a segment's start to be an occurrence."""
    return recurrence.step(date.fromisoformat(slot), freq, 0, days).isoformat()


def _off_day(freq: str, start: str) -> str:
    """Where a rule whose first date is after the goal's own day would move it, in words."""
    return ("a weekend day: it can't start repeating on weekdays, which would move it to Monday" if freq == "weekdays" else
            f"a day it wouldn't repeat on: it can't start repeating on those days, which would move it to {start}")


# --- ordering --------------------------------------------------------------------------------


def _between(keys: list[float], index: int) -> float | None:
    lo = keys[index - 1] if index > 0 else None
    hi = keys[index] if index < len(keys) else None
    if lo is None and hi is None:
        return STEP
    if lo is None:
        return hi - STEP
    if hi is None:
        return lo + STEP
    mid = (lo + hi) / 2
    return mid if lo < mid < hi else None  # None: floats exhausted between neighbours


def _sibling_key(item_id: str | None, scope: tuple) -> str | None:
    """Among a parent's children a recurring child is one sibling, its series; anchors may name any occurrence."""
    parsed = item_id and scope[0] == "parent" and recurrence.parse_id(item_id)
    return parsed[0] if parsed else item_id


def _siblings(conn, scope: tuple, goal_id: str) -> tuple[list[str], list[float], dict]:
    """(ids, keys, occurrences by id) of the goal's siblings, ordered, without the goal itself."""
    me = _sibling_key(goal_id, scope)
    if scope[0] == "parent":
        entries: dict[str, float] = {}
        for r in conn.execute("SELECT * FROM goal WHERE parent_id = ? AND deleted_at IS NULL", (scope[1],)):
            k = recurrence.root_of(r) if r["recur_freq"] else r["id"]
            entries[k] = min(entries.get(k, r["sort_parent"]), r["sort_parent"])
        items, occs = [(k, v) for k, v in entries.items() if k != me], {}
    else:
        _, horizon, slot = scope
        items = [(r["id"], r["sort_period"]) for r in conn.execute(
            "SELECT id, sort_period FROM goal WHERE horizon = ? AND period_start IS ? AND deleted_at IS NULL"
            " AND recur_freq IS NULL AND id != ?", (horizon, slot, goal_id))]
        occs = {}
        if slot and horizon in recurrence.ALLOWED:
            lo = date.fromisoformat(slot)
            occs = {o["id"]: o for o in recurrence.expand(conn, horizon, lo, shift(horizon, lo, 1)) if o["id"] != goal_id}
            items += [(o["id"], o["sort_period"]) for o in occs.values()]
    items.sort(key=lambda kv: (kv[1], kv[0]))
    return [k for k, _ in items], [v for _, v in items], occs


def _sort_key(conn, scope: tuple, goal_id: str, after_id=None, before_id=None) -> float:
    """Sort key placing goal_id after/before an anchor among its siblings, or at the end. Siblings are a
    period ("period", horizon, slot), occurrences included, or a parent's children ("parent", parent_id).
    Renormalises the siblings' keys when two neighbours are too close to split."""
    ids, keys, occs = _siblings(conn, scope, goal_id)
    after_id, before_id = _sibling_key(after_id, scope), _sibling_key(before_id, scope)
    anchor = after_id or before_id
    if anchor and anchor not in ids:
        raise Invalid(f"{anchor} is not in {'that period' if scope[0] == 'period' else 'that parent'}")
    index = ids.index(after_id) + 1 if after_id else ids.index(before_id) if before_id else len(ids)
    key = _between(keys, index)
    if key is None:
        keys = [(i + 1) * STEP for i in range(len(ids))]
        for item_id, k in zip(ids, keys):
            if scope[0] == "parent":
                conn.execute("UPDATE goal SET sort_parent = ? WHERE id = ? OR series_root_id = ?", (k, item_id, item_id))
            elif item_id in occs:
                o = occs[item_id]
                conn.execute(
                    "INSERT INTO goal_occurrence (root_id, occurrence_date, sort_period, modified_at, modified_by_id)"
                    " VALUES (?, ?, ?, ?, ?) ON CONFLICT (root_id, occurrence_date) DO UPDATE SET sort_period = excluded.sort_period",
                    (o["_series"], o["_date"], k, o["modified_at"], o["modified_by_id"]),
                )
            else:
                conn.execute("UPDATE goal SET sort_period = ? WHERE id = ?", (k, item_id))
        key = _between(keys, index)
    return key


def _check_times(horizon: str | None, start_time: str | None, end_time: str | None) -> None:
    if (start_time or end_time) and horizon != "day":
        raise Invalid("times are only allowed on day goals")
    if end_time and not start_time:
        raise Invalid("end_time needs a start_time")
    if start_time and end_time and end_time <= start_time:
        raise Invalid("end_time must be after start_time")


# --- writes: goals ---------------------------------------------------------------------------


def create(conn: sqlite3.Connection, data: dict, principal: int, today: date | None = None) -> tuple[dict, bool]:
    """Insert a goal. A client-supplied id makes retries idempotent: returns (goal, created). Without a
    horizon it's a checklist subgoal, which needs a parent. With `recur` it's a series, and what comes back
    is its first occurrence."""
    goal_id = data.get("id") or new_ulid()
    existing = conn.execute("SELECT * FROM goal WHERE id = ?", (goal_id,)).fetchone()
    if existing:
        if existing["deleted_at"]:
            raise Invalid(f"id {goal_id} belongs to a deleted goal")
        return (find(conn, recurrence.occurrence_id(goal_id, existing["period_start"])) if existing["recur_freq"] else dict(existing)), False
    horizon, parent_id, recur = data.get("horizon"), data.get("parent_id"), data.get("recur")
    if horizon is None and parent_id is None:
        raise Invalid("horizon is required, except for a subgoal (which is then a checklist item)")
    marked = bool(data.get("private"))
    if parent_id:
        parent = _check_parent(conn, None, parent_id)
        # a subgoal of a #private goal is one; a schema from before migration 132 (a migration's test) has no marker
        marked = marked or ("private" in parent.keys() and bool(parent["private"]))
    slot = _slot(horizon, data.get("date"))
    _check_times(horizon, data.get("start_time"), data.get("end_time"))
    if recur:
        recurrence.check(horizon, recur["freq"], recur.get("days"))
        start = _first(slot, recur["freq"], recur.get("days"))
        if start != slot and data.get("done_date"):  # as _make_recurring: Monday isn't done
            raise Invalid(f"this goal is done on {_off_day(recur['freq'], start)}")
        slot = start
        if recur.get("until") and recur["until"].isoformat() < slot:
            raise Invalid("the series would end before it starts")
    explicit = [tags.clean(t) for t in data.get("tags") or []]
    now = now_iso()
    with db.write(conn):
        _insert(conn, {
            "id": goal_id, "title": data["title"], "notes_md": data.get("notes_md") or "", "horizon": horizon,
            "period_start": slot, "start_time": data.get("start_time"), "end_time": data.get("end_time"),
            "color": data.get("color"), "done_date": None if recur else _iso(data.get("done_date")), "parent_id": parent_id,
            "sort_period": _sort_key(conn, ("period", horizon, slot), goal_id) if horizon else 0,
            "sort_parent": _sort_key(conn, ("parent", parent_id), goal_id) if parent_id else 0,
            "recur_freq": recur and recur["freq"], "recur_until": recur and _iso(recur.get("until")),
            "recur_anchor": slot if recur else None, "assignee_id": data.get("assignee_id"),
            "created_at": now, "modified_at": now, "created_by_id": principal, "modified_by_id": principal,
            **({"private": 1} if marked else {}),  # as recur_days: an unmarked row is as it was before migration 132
            # only a rule with days writes them (NULL otherwise): a plain goal's row is as it was before migration 93
            **({"recur_days": recurrence.stored(recur["days"])} if recur and recur.get("days") else {}),
        })
        # On create, `tags` adds to the title's own #tags; it never edits the title.
        tags.set_tags(conn, goal_id, data["title"], [*tags.parse(data["title"]), *explicit])
        if parent_id:
            tags.copy_pinned(conn, parent_id, goal_id)
        if recur and data.get("done_date"):
            _set_exception(conn, goal_id, date.fromisoformat(slot), {"done_date": _iso(data["done_date"])}, principal)
        if data.get("done_date"):  # made done
            _done(conn, recurrence.occurrence_id(goal_id, slot) if recur else goal_id)
        if parent_id:
            _settle(conn, parent_id, principal, today)
    return find(conn, recurrence.occurrence_id(goal_id, slot) if recur else goal_id), True


def plan_again(conn: sqlite3.Connection, goal_id: str, horizon: str, d: date | None, principal: int, *,
               new_id: str | None = None, today: date | None = None) -> tuple[dict, bool]:
    """Plan a goal again: a fresh top-level copy in the period containing `d`, with the same
    title, notes, tags and color and every step of its subtree unticked. Nothing is shared with the source:
    the copy and its steps are new rows, so editing one copy changes no other. Checklist steps stay
    checklist; a dated descendant is planned at the start of the new period in its own horizon; a repeating
    one becomes a plain goal there. Comments, done dates, the assignee and the period are not copied. `new_id`
    makes a retry idempotent: returns (goal, created)."""
    src = find(conn, goal_id)
    gid = new_id or new_ulid()
    existing = conn.execute("SELECT * FROM goal WHERE id = ?", (gid,)).fetchone()
    if existing:
        if existing["deleted_at"]:
            raise Invalid(f"id {gid} belongs to a deleted goal")
        return dict(existing), False
    slot = _slot(horizon, d)
    now = now_iso()
    with db.write(conn):
        _copy(conn, src, gid, horizon, slot, None, 0, principal, now)
        anchor = date.fromisoformat(slot) if slot else (today or date.today())
        _copy_children(conn, src["id"], gid, anchor, principal, now)
    return find(conn, gid), True


def _copy(conn, src: dict, gid: str, horizon: str | None, slot: str | None, parent_id: str | None, sort_parent: float,
          principal: int, now: str) -> None:
    day = horizon == "day"
    _insert(conn, {
        "id": gid, "title": src["title"], "notes_md": src["notes_md"], "horizon": horizon, "period_start": slot,
        "start_time": src["start_time"] if day else None, "end_time": src["end_time"] if day else None,
        "color": src["color"], "done_date": None, "parent_id": parent_id,
        "sort_period": _sort_key(conn, ("period", horizon, slot), gid) if horizon else 0, "sort_parent": sort_parent,
        "copied_from": src["id"], "created_at": now, "modified_at": now, "created_by_id": principal, "modified_by_id": principal,
        **({"private": 1} if src.get("private", 1) else {}),  # a copy of a #private goal is one
    })
    tags.copy_all(conn, src.get("_segment") or src["id"], gid)


def _copy_children(conn, from_id: str, to_id: str, anchor: date, principal: int, now: str, depth: int = 1) -> None:
    if depth > MAX_DEPTH:
        return
    roots = set()
    for kid in conn.execute("SELECT * FROM goal WHERE parent_id = ? AND deleted_at IS NULL ORDER BY sort_parent, id", (from_id,)).fetchall():
        if kid["recur_freq"]:  # a series is one step; its segments share the root
            if recurrence.root_of(kid) in roots:
                continue
            roots.add(recurrence.root_of(kid))
        kid_id = new_ulid()
        horizon = kid["horizon"]
        _copy(conn, dict(kid), kid_id, horizon, _slot(horizon, anchor) if horizon else None, to_id, kid["sort_parent"], principal, now)
        _copy_children(conn, kid["id"], kid_id, anchor, principal, now, depth + 1)


def _children_state(conn: sqlite3.Connection, row, today: date) -> tuple[int, int, str | None]:
    """(done, total, latest done date) over a goal's children, counting a recurring child's occurrences in the
    goal's period like progress does."""
    done = total = 0
    latest = None
    roots = set()
    for c in conn.execute("SELECT * FROM goal WHERE parent_id = ? AND deleted_at IS NULL", (row["id"],)):
        if c["recur_freq"]:
            roots.add(recurrence.root_of(c))
            continue
        total += 1
        if c["done_date"]:
            done += 1
            latest = max(latest or "", c["done_date"])
    for root in roots:
        d, t = recurrence.share(conn, root, row, today)
        done, total = done + d, total + t
    return done, total, latest


def _settle(conn: sqlite3.Connection, goal_id: str | None, principal: int, today: date | None) -> None:
    """Auto-done: a goal whose last open child was just ticked is marked done, dated like that
    child; one marked done this way reopens when a child is open again (one done by hand never does). It
    cascades up, so ticking a sub-step can complete its step and then the goal. Called with the parent of
    whatever changed."""
    today = today or date.today()
    for _ in range(MAX_DEPTH + 1):
        if not goal_id:
            return
        row = conn.execute("SELECT * FROM goal WHERE id = ? AND deleted_at IS NULL AND recur_freq IS NULL", (goal_id,)).fetchone()
        if row is None:
            return
        if not agents.assignees(principal, row["assignee_id"]):
            return  # auto-done is closing too: an assigned goal settles only for its assignee or you
        done, total, latest = _children_state(conn, row, today)
        if total and done == total and row["done_date"] is None:
            _set(conn, goal_id, {"done_date": latest or today.isoformat(), "done_auto": 1}, principal)
            _done(conn, goal_id)
        elif done < total and row["done_date"] and row["done_auto"]:
            _set(conn, goal_id, {"done_date": None, "done_auto": 0}, principal)
        else:
            return  # nothing changed here, so nothing above can change either
        goal_id = row["parent_id"]


def update(conn: sqlite3.Connection, goal_id: str, changes: dict, principal: int, apply: str = "this", today: date | None = None) -> dict:
    """Apply a partial update atomically. Changing horizon or date appends the goal to the end of its new
    period; a new parent_id appends it to that parent's children; `recur` makes it a series (returning its
    first occurrence). Everything is validated before anything is committed."""
    if recurrence.parse_id(goal_id):
        return update_occurrence(conn, goal_id, changes, principal, apply, today)
    row = get(conn, goal_id)
    changes = dict(changes)
    recur = changes.pop("recur", None)
    with db.write(conn):  # one transaction: a move, field edits and a new rule land together or not at all
        if "parent_id" in changes:
            target = {"parent_id": changes.pop("parent_id")} | {k: changes.pop(k) for k in ("horizon", "date") if k in changes}
            _move(conn, row, target, principal, today)
            row = get(conn, goal_id)
        _update_fields(conn, row, changes, principal, today)
        if recur:
            return _make_recurring(conn, goal_id, recur, principal)
    return find(conn, goal_id)


def _update_fields(conn: sqlite3.Connection, row, changes: dict, principal: int, today: date | None = None) -> None:
    goal_id = row["id"]
    relocate = "horizon" in changes or "date" in changes
    horizon = changes.get("horizon", row["horizon"])
    fields = {k: changes[k] for k in ("title", "notes_md", "color", "start_time", "end_time", "done_date", "assignee_id") if k in changes}
    if "notes_md" in fields:
        fields["notes_md"] = fields["notes_md"] or ""
    if "done_date" in fields:  # done (or reopened) by hand: never undone on its own again
        fields["done_date"] = _iso(fields["done_date"])
        fields["done_auto"] = 0
    if "start_time" in fields and fields["start_time"] is None:
        fields["end_time"] = None
    if relocate and horizon != "day":  # leaving the day horizon clears times, unless they're being set
        fields.setdefault("start_time", None)
        fields.setdefault("end_time", None)
    merged = {**dict(row), **fields}
    _check_times(horizon, merged["start_time"], merged["end_time"])
    if changes.get("tags") is not None:
        [tags.clean(t) for t in changes["tags"]]  # validate before writing anything
    if relocate:
        target = changes.get("date") or (date.fromisoformat(row["period_start"]) if row["period_start"] else None)
        slot = _slot(horizon, target)
        fields |= {"horizon": horizon, "period_start": slot, "sort_period": _sort_key(conn, ("period", horizon, slot), goal_id)}
    if changes.get("tags") is not None:  # the full list; a name tag left out leaves the title too
        title = tags.set_tags(conn, goal_id, merged["title"], changes["tags"])
        if title != row["title"] or "title" in fields:
            fields["title"] = title
    elif "title" in fields:
        tags.sync_names(conn, goal_id, fields["title"])
    if fields or "tags" in changes:
        _set(conn, goal_id, fields, principal)
    if fields.get("done_date") and not row["done_date"]:
        _done(conn, goal_id)
    if "done_date" in fields and row["parent_id"]:
        _settle(conn, row["parent_id"], principal, today)


def move(conn, goal_id, horizon=KEEP, d=None, after_id=None, before_id=None, *, parent_id=KEEP,
         apply: str = "this", new_id: str | None = None, principal, today: date | None = None) -> dict:
    """Move to (horizon, the period containing d) and/or under a parent, at a position; one call per drop.

    Anchors (after_id/before_id) are siblings under `parent_id` when one is given, otherwise neighbours in
    the period. horizon=None makes a checklist subgoal (it needs a parent); leaving the day horizon clears
    times. Arguments left at KEEP don't change. For an occurrence see move_occurrence."""
    if recurrence.parse_id(goal_id):
        return move_occurrence(conn, goal_id, horizon, d, after_id, before_id, parent_id=parent_id, apply=apply,
                               new_id=new_id, principal=principal, today=today)
    row = get(conn, goal_id)
    target = {"after_id": after_id, "before_id": before_id}
    if horizon is not KEEP:
        target |= {"horizon": horizon, "date": d}
    elif d is not None:
        target["date"] = d
    if parent_id is not KEEP:
        target["parent_id"] = parent_id
    with db.write(conn):
        _move(conn, row, target, principal, today)
    return find(conn, goal_id)


def _move(conn: sqlite3.Connection, row, target: dict, principal: int, today: date | None = None) -> None:
    goal_id = row["id"]
    after_id, before_id = target.get("after_id"), target.get("before_id")
    if after_id and before_id:
        raise Invalid("give after_id or before_id, not both")
    reparent = "parent_id" in target
    parent_id = target["parent_id"] if reparent else row["parent_id"]
    if "horizon" in target:
        horizon, d = target["horizon"], target.get("date")
    else:
        horizon = row["horizon"]
        d = target.get("date") or (date.fromisoformat(row["period_start"]) if row["period_start"] else None)
    if horizon is None and parent_id is None:
        raise Invalid("a goal without a horizon needs a parent; give a horizon to make it top-level")
    if reparent and parent_id and parent_id != row["parent_id"]:
        _check_parent(conn, goal_id, parent_id)
    slot = _slot(horizon, d)
    keep_times = horizon == "day"
    fields = {
        "horizon": horizon, "period_start": slot, "parent_id": parent_id,
        "start_time": row["start_time"] if keep_times else None, "end_time": row["end_time"] if keep_times else None,
    }
    in_parent = reparent and parent_id is not None
    if in_parent:
        fields["sort_parent"] = _sort_key(conn, ("parent", parent_id), goal_id, after_id, before_id)
    if horizon and (not in_parent or (horizon, slot) != (row["horizon"], row["period_start"])):
        anchors = {} if in_parent else {"after_id": after_id, "before_id": before_id}
        fields["sort_period"] = _sort_key(conn, ("period", horizon, slot), goal_id, **anchors)
    _set(conn, goal_id, fields, principal)
    if parent_id != row["parent_id"]:  # a child left one parent and joined another: both may complete or reopen
        _settle(conn, row["parent_id"], principal, today)
        _settle(conn, parent_id, principal, today)


def delete(conn: sqlite3.Connection, goal_id: str, principal: int, apply: str = "this", today: date | None = None) -> None:
    """Soft delete. Children are orphaned, the safer default: they lose their parent, and checklist children take the
    parent's slot so they stay visible. What changed is kept in restore_json for undo. Deleting an
    already-deleted goal succeeds, so a retried request is harmless. For an occurrence see delete_occurrence."""
    if recurrence.parse_id(goal_id):
        return delete_occurrence(conn, goal_id, principal, apply)
    row = conn.execute("SELECT * FROM goal WHERE id = ? AND recur_freq IS NULL", (goal_id,)).fetchone()
    if row is None:
        raise NotFound(f"Goal {goal_id} not found")
    if row["deleted_at"]:
        return
    now = now_iso()
    with db.write(conn):
        kids = conn.execute(
            "SELECT id, horizon, period_start, sort_period, sort_parent FROM goal"
            " WHERE parent_id = ? AND deleted_at IS NULL ORDER BY sort_parent, id",
            (goal_id,),
        ).fetchall()
        horizon, slot = _effective_slot(conn, row)
        for kid in kids:
            fields = {"parent_id": None}
            if kid["horizon"] is None:
                fields |= {"horizon": horizon, "period_start": slot, "sort_period": _sort_key(conn, ("period", horizon, slot), kid["id"])}
            _set(conn, kid["id"], fields, principal, now)
        conn.execute(
            "UPDATE goal SET deleted_at = ?, modified_at = ?, modified_by_id = ?, restore_json = ? WHERE id = ?",
            (now, now, principal, json.dumps({"orphaned": [dict(k) for k in kids]}) if kids else None, goal_id),
        )
        _settle(conn, row["parent_id"], principal, today)


def restore(conn: sqlite3.Connection, goal_id: str, principal: int, today: date | None = None) -> dict:
    """Undo a delete, re-adopting the children it orphaned unless they've been re-parented, deleted or changed since
    (_untouched): an orphan is outside the goal's reach, so a run that has read restricted or private data may have written into it, and
    re-adopting it would carry that into the reach of whoever reads the goal. A changed one stays top-level."""
    if recurrence.parse_id(goal_id):
        return restore_occurrence(conn, goal_id, principal)
    row = conn.execute("SELECT * FROM goal WHERE id = ? AND recur_freq IS NULL", (goal_id,)).fetchone()
    if row is None:
        raise NotFound(f"Goal {goal_id} not found")
    if not row["deleted_at"]:
        return dict(row)
    now = now_iso()
    with db.write(conn):
        conn.execute(
            "UPDATE goal SET deleted_at = NULL, restore_json = NULL, modified_at = ?, modified_by_id = ? WHERE id = ?",
            (now, principal, goal_id),
        )
        parent = row["parent_id"] and conn.execute("SELECT * FROM goal WHERE id = ?", (row["parent_id"],)).fetchone()
        if row["parent_id"] and (parent is None or parent["deleted_at"]):  # the parent went while this was deleted
            horizon, slot = (row["horizon"], row["period_start"]) if row["horizon"] else _effective_slot(conn, parent) if parent else ("life", None)
            conn.execute(
                "UPDATE goal SET parent_id = NULL, horizon = ?, period_start = ?, sort_period = ? WHERE id = ?",
                (horizon, slot, _sort_key(conn, ("period", horizon, slot), goal_id) if not row["horizon"] else row["sort_period"], goal_id),
            )
        depth = len(_ancestors(conn, goal_id))
        for kid in json.loads(row["restore_json"] or "{}").get("orphaned", []):
            live = conn.execute("SELECT 1 FROM goal WHERE id = ? AND parent_id IS NULL AND deleted_at IS NULL", (kid["id"],)).fetchone()
            if (not live or not _untouched(conn, kid["id"], row["deleted_at"])  # changed since: it stays top-level
                    or depth + 1 + _height(conn, kid["id"]) > MAX_DEPTH or not _may_inherit(conn, goal_id, kid["id"])):
                continue
            conn.execute(
                "UPDATE goal SET parent_id = ?, horizon = ?, period_start = ?, sort_period = ?, sort_parent = ?,"
                " modified_at = ?, modified_by_id = ? WHERE id = ?",
                (goal_id, kid["horizon"], kid["period_start"], kid["sort_period"], kid["sort_parent"], now, principal, kid["id"]),
            )
            _inherit(conn, kid["id"], principal)  # a subgoal of a #private goal is one
        _settle(conn, get(conn, goal_id)["parent_id"], principal, today)
    return find(conn, goal_id)


def _may_inherit(conn: sqlite3.Connection, parent_id: str, goal_id: str) -> bool:
    """Whether the goal may go under the parent as far as `#private` goes: not when the parent is `#private` and an
    assignee in the goal's subtree is below `private` (`_check_marking`): a re-adopted one would vanish from it."""
    if not is_private(conn, parent_id, unknown=False):
        return True
    try:
        _check_marking(conn, goal_id)
    except Invalid:
        return False
    return True


def _untouched(conn: sqlite3.Connection, goal_id: str, since: str) -> bool:
    """Whether nothing in the goal's subtree changed after `since`: no row, exception or file, the last two keyed by a
    series' root, which a later segment isn't. The delete stamps each orphan's modified_at with its own deleted_at, so
    an orphan nobody touched since passes. Comments needn't count: each carries its writer's level.

    staff-engineer: it compares wall-clock times, so a write in the delete's own millisecond, or after the clock stepped
    back, isn't seen."""
    return conn.execute(
        "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT g.id FROM goal g JOIN sub ON g.parent_id = sub.id),"
        " roots(id) AS (SELECT coalesce(series_root_id, id) FROM goal WHERE id IN sub)"
        " SELECT 1 FROM goal WHERE id IN sub AND modified_at > ?"
        " UNION ALL SELECT 1 FROM goal_occurrence WHERE root_id IN roots AND modified_at > ?"
        " UNION ALL SELECT 1 FROM attachment WHERE created_at > ?"
        " AND (CASE WHEN goal_id LIKE 'recurrence:%' THEN substr(goal_id, 12, 26) ELSE goal_id END)"
        " IN (SELECT id FROM sub UNION SELECT id FROM roots) LIMIT 1",
        (goal_id, since, since, since)).fetchone() is None


def refresh_notes(conn: sqlite3.Connection, title: str, notes: str, old: frozenset[str]) -> None:
    """At start, inside the caller's write: the notes of each live goal titled `title` that are still an earlier text of
    loam's (`old`, by their sha256) become `notes`, so a task loam keeps the text of says what loam does today
    (briefing.TASK, memory.REVIEW_TASK). Notes you changed are yours and stay."""
    for row in conn.execute("SELECT id, notes_md FROM goal WHERE title = ? AND notes_md IS NOT NULL AND deleted_at IS NULL", (title,)).fetchall():
        if hashlib.sha256(row["notes_md"].encode()).hexdigest() in old:
            conn.execute("UPDATE goal SET notes_md = ? WHERE id = ?", (notes, row["id"]))


def purge_deleted(conn: sqlite3.Connection, older_than: timedelta = PURGE_AFTER) -> int:
    """Hard-delete goals soft-deleted before the cutoff. A series root stays while any segment refers to it,
    since its id keys the series' exceptions."""
    cutoff = (datetime.now(UTC) - older_than).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with db.write(conn):
        n = conn.execute(
            "DELETE FROM goal WHERE deleted_at < ? AND NOT EXISTS (SELECT 1 FROM goal s WHERE s.series_root_id = goal.id"
            " AND (s.deleted_at IS NULL OR s.deleted_at >= ?))",
            (cutoff, cutoff),
        ).rowcount
        conn.execute("DELETE FROM goal_tag WHERE goal_id NOT IN (SELECT id FROM goal)")
        conn.execute("DELETE FROM goal_occurrence WHERE root_id NOT IN (SELECT id FROM goal)")
        conn.execute(
            "DELETE FROM comment WHERE (CASE WHEN goal_id LIKE 'recurrence:%' THEN substr(goal_id, 12, 26) ELSE goal_id END)"
            " NOT IN (SELECT id FROM goal)"
        )
        tags.drop_unused(conn)  # contacts' tags stay
    return n


def _iso(d) -> str | None:
    return d.isoformat() if isinstance(d, date) else d


def _set(conn: sqlite3.Connection, goal_id: str, fields: dict, principal: int, now: str | None = None) -> None:
    conn.execute(
        f"UPDATE goal SET {''.join(f'{k} = ?, ' for k in fields)}modified_at = ?, modified_by_id = ? WHERE id = ?",
        (*fields.values(), now or now_iso(), principal, goal_id),
    )


def _done(conn: sqlite3.Connection, goal_id: str) -> None:
    """`goal.done` for your targets (loam.targets.goal_done), in the write that marked the goal or
    occurrence done."""
    from loam import targets  # here: targets reach outside loam, which goals knows nothing of

    targets.goal_done(conn, goal_id)


def _insert(conn: sqlite3.Connection, values: dict) -> None:
    conn.execute(f"INSERT INTO goal ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))


# --- writes: recurring goals -----------------------------------------------------------------


def _set_exception(conn: sqlite3.Connection, root: str, d: date, fields: dict, principal: int) -> None:
    cols = list(fields)
    conn.execute(
        f"INSERT INTO goal_occurrence (root_id, occurrence_date, {''.join(f'{c}, ' for c in cols)}modified_at, modified_by_id)"
        f" VALUES (?, ?, {'?, ' * len(cols)}?, ?) ON CONFLICT (root_id, occurrence_date) DO UPDATE SET"
        f" {''.join(f'{c} = excluded.{c}, ' for c in cols)}modified_at = excluded.modified_at, modified_by_id = excluded.modified_by_id",
        (root, d.isoformat(), *fields.values(), now_iso(), principal),
    )


def _make_recurring(conn: sqlite3.Connection, goal_id: str, recur: dict, principal: int) -> dict:
    """Turn a goal into a series in place: its id becomes the root, its period the first occurrence."""
    row = get(conn, goal_id)
    recurrence.check(row["horizon"], recur["freq"], recur.get("days"))
    if _height(conn, goal_id):
        raise Invalid("a goal with subgoals can't repeat")
    start = _first(row["period_start"], recur["freq"], recur.get("days"))
    if start != row["period_start"]:  # weekdays from a Saturday or Sunday: the goal would move to Monday
        if row["done_date"]:
            raise Invalid(f"this goal is done on {_off_day(recur['freq'], start)}")
        if conn.execute("SELECT 1 FROM item_goal_link WHERE goal_id = ?", (goal_id,)).fetchone():
            raise Invalid(f"this goal is linked to a calendar event on {_off_day(recur['freq'], start)}")
    if recur.get("until") and recur["until"].isoformat() < start:
        raise Invalid("the series would end before it starts")
    _set(conn, goal_id, {"recur_freq": recur["freq"], "recur_until": _iso(recur.get("until")), "recur_days": recurrence.stored(recur.get("days")),
                         "period_start": start, "recur_anchor": start, "done_date": None}, principal)
    first = date.fromisoformat(start)
    if row["done_date"]:
        _set_exception(conn, goal_id, first, {"done_date": row["done_date"]}, principal)
    _rekey_thread(conn, goal_id, recurrence.occurrence_id(goal_id, first))
    return find(conn, recurrence.occurrence_id(goal_id, first))


def _rekey_thread(conn: sqlite3.Connection, from_id: str, to_id: str) -> None:
    """A thread and the attachments follow their goal when it changes identity (made recurring, or an occurrence detached)."""
    conn.execute("UPDATE comment SET goal_id = ? WHERE goal_id = ?", (to_id, from_id))
    conn.execute("UPDATE attachment SET goal_id = ? WHERE goal_id = ?", (to_id, from_id))


def update_occurrence(conn: sqlite3.Connection, goal_id: str, changes: dict, principal: int, apply: str = "this",
                      today: date | None = None) -> dict:
    """Edit one occurrence ("this") or it and every later one ("following"). Done is always this one only;
    color, tags, the assignee and the parent belong to the whole series; a new rule always applies from here onward."""
    root, d, segs, seg, exc = _resolve(conn, goal_id)
    changes = dict(changes)
    series_wide = {k: changes.pop(k) for k in ("color", "tags", "assignee_id", "parent_id") if k in changes}
    done = changes.pop("done_date", KEEP)
    recur = changes.pop("recur", KEEP)
    moving = {k: changes.pop(k) for k in ("horizon", "date") if k in changes}
    result = goal_id
    with db.write(conn):
        if series_wide:
            _update_series(conn, segs, series_wide, principal, today=today)
        if done is not KEEP:
            _set_exception(conn, root, d, {"done_date": _iso(done)}, principal)
            if done and not (exc and exc["done_date"]):
                _done(conn, goal_id)
            _settle(conn, series_wide.get("parent_id", seg["parent_id"]), principal, today)
        if changes:
            (_split if apply == "following" else _override)(conn, goal_id, changes, principal)
        if moving:
            result = move_occurrence(conn, goal_id, moving.get("horizon", KEEP), moving.get("date"), apply=apply, principal=principal, today=today)["id"]
        if recur is not KEEP:
            _change_rule(conn, goal_id, recur, principal)
            if recur and result == goal_id:  # weekdays from a Saturday or Sunday: that one's gone, Monday's is next
                result = recurrence.occurrence_id(root, _first(d.isoformat(), recur["freq"], recur.get("days")))
    return find(conn, result)


def _update_series(conn: sqlite3.Connection, segs: list, changes: dict, principal: int, after_id=None, before_id=None,
                   today: date | None = None) -> None:
    root = recurrence.root_of(segs[0])
    fields = {k: changes[k] for k in ("color", "assignee_id") if k in changes}
    if "parent_id" in changes:
        parent_id = changes["parent_id"]
        if parent_id:
            _check_parent(conn, None, parent_id)
            fields["sort_parent"] = _sort_key(conn, ("parent", parent_id), root, after_id, before_id)
        fields["parent_id"] = parent_id
    if changes.get("tags") is not None:
        [tags.clean(t) for t in changes["tags"]]
    for seg in segs:
        own = dict(fields)
        if changes.get("tags") is not None:
            title = tags.set_tags(conn, seg["id"], seg["title"], changes["tags"])
            if title != seg["title"]:
                own["title"] = title
        _set(conn, seg["id"], own, principal)
    if "parent_id" in changes and changes["parent_id"] != segs[0]["parent_id"]:
        _settle(conn, segs[0]["parent_id"], principal, today)
        _settle(conn, changes["parent_id"], principal, today)


def _override(conn: sqlite3.Connection, goal_id: str, changes: dict, principal: int) -> None:
    """"This one": store the differences from the series on the occurrence's exception."""
    root, d, _, seg, exc = _resolve(conn, goal_id)
    occ = recurrence.occurrence(seg, d, exc)
    fields = {}
    if "title" in changes:
        fields["title_override"] = None if changes["title"] == seg["title"] else changes["title"]
    if "notes_md" in changes:
        notes = changes["notes_md"] or ""
        fields["notes_override"] = None if notes == seg["notes_md"] else notes
    if "start_time" in changes or "end_time" in changes:
        start, end = changes.get("start_time", occ["start_time"]), changes.get("end_time", occ["end_time"])
        end = end if start else None
        _check_times(seg["horizon"], start, end)
        same = (start, end) == (seg["start_time"], seg["end_time"])
        fields["start_time"], fields["end_time"] = (None, None) if same else (start or "", end or "")
    _set_exception(conn, root, d, fields, principal)


def _split(conn: sqlite3.Connection, goal_id: str, changes: dict, principal: int, *, start: date | None = None,
           anchor: date | None = None) -> None:
    """"This and following" at the occurrence's date D: the series from D (or from `start`, when the
    occurrence moves) gets the changes as a new segment sharing the root, or the current segment in place
    when D is its first occurrence. Later segments are superseded and earlier ones end before it, so the
    segments' dates stay disjoint and no occurrence id changes. Overrides of the changed fields on later
    occurrences are cleared: "following" means all of them."""
    root, d, segs, seg, _ = _resolve(conn, goal_id)
    cutoff = min(d, start or d).isoformat()
    changes = dict(changes)
    if "notes_md" in changes:
        changes["notes_md"] = changes["notes_md"] or ""
    if changes.get("start_time", KEEP) is None:
        changes["end_time"] = None
    merged = {**dict(seg), **changes}
    days = recurrence.days_of(merged)
    begin = date.fromisoformat(_first((start or d).isoformat(), merged["recur_freq"], days))
    _check_times(merged["horizon"], merged["start_time"], merged["end_time"])
    until = changes["recur_until"] if "recur_until" in changes else recurrence.series_end(segs)
    if until is not None and until < begin.isoformat():
        raise Invalid("the series would end before it starts")
    if anchor is None:
        anchor = begin if (merged["recur_freq"], merged["recur_days"]) != (seg["recur_freq"], seg["recur_days"]) else date.fromisoformat(seg["recur_anchor"])
    values = {k: merged[k] for k in ("title", "notes_md", "start_time", "end_time", "recur_freq", "recur_days")} | {
        "period_start": begin.isoformat(), "recur_anchor": _first(anchor.isoformat(), merged["recur_freq"], days), "recur_until": until,
    }
    now = now_iso()
    if seg["period_start"] == d.isoformat():
        new_id = seg["id"]
        _set(conn, new_id, values, principal, now)
    else:
        new_id = new_ulid()
        _insert(conn, dict(seg) | values | {"id": new_id, "series_root_id": root, "deleted_at": None, "restore_json": None,
                                            "modified_at": now, "modified_by_id": principal})
        tags.copy_all(conn, seg["id"], new_id)
    if "title" in changes:
        tags.sync_names(conn, new_id, merged["title"])
    for s in segs:
        if s["id"] == new_id:
            continue
        if s["period_start"] >= cutoff:
            conn.execute("UPDATE goal SET deleted_at = ? WHERE id = ?", (now, s["id"]))
        elif s["recur_until"] is None or s["recur_until"] >= cutoff:
            conn.execute("UPDATE goal SET recur_until = ? WHERE id = ?", ((date.fromisoformat(cutoff) - recurrence.DAY).isoformat(), s["id"]))
    cleared = sorted({c for k in changes for c in _OVERRIDES.get(k, ())})
    if cleared:
        conn.execute(
            f"UPDATE goal_occurrence SET {', '.join(f'{c} = NULL' for c in cleared)} WHERE root_id = ? AND occurrence_date >= ?",
            (root, cutoff),
        )


def _change_rule(conn: sqlite3.Connection, goal_id: str, recur: dict | None, principal: int) -> None:
    """A new rule applies from this occurrence onward. No rule: the series ends with this occurrence. Only a
    new end date: no split, the series just ends there."""
    _, d, segs, seg, _ = _resolve(conn, goal_id)
    if recur is None:
        return _set_end(conn, segs, d.isoformat(), principal)
    recurrence.check(seg["horizon"], recur["freq"], recur.get("days"))
    until, days = _iso(recur.get("until")), recurrence.stored(recur.get("days"))
    if until and until < d.isoformat():
        raise Invalid("the series can't end before this occurrence; skip it or end the series here instead")
    if (recur["freq"], days) == (seg["recur_freq"], seg["recur_days"]):
        return _set_end(conn, segs, until, principal)
    _split(conn, goal_id, {"recur_freq": recur["freq"], "recur_days": days, "recur_until": until}, principal, anchor=d)


def rule_from(conn: sqlite3.Connection, goal_id: str, start: date, recur: dict, principal: int, **fields) -> dict:
    """A new rule for a series, with `fields` (start_time), from `start` on: a day on or before the occurrence `goal_id`,
    the series' first on or after it, which the rule before may skip (the Daily briefing's settings sets the task's
    days from the first day still to come). "This and following" re-anchored there, as a move "following" re-anchors a
    series: the dates before keep theirs, and their ids. Returns the first occurrence of the new rule."""
    root, d, _, seg, _ = _resolve(conn, goal_id)
    if start > d:
        raise Invalid("a rule from a day after the occurrence it's set on")
    recurrence.check(seg["horizon"], recur["freq"], recur.get("days"))
    with db.write(conn):
        _split(conn, goal_id, fields | {"recur_freq": recur["freq"], "recur_days": recurrence.stored(recur.get("days")),
                                        "recur_until": _iso(recur.get("until"))}, principal, start=start, anchor=start)
    return find(conn, recurrence.occurrence_id(root, _first(start.isoformat(), recur["freq"], recur.get("days"))))


def _set_end(conn: sqlite3.Connection, segs: list, until: str | None, principal: int) -> None:
    keep = [s for s in segs if until is None or s["period_start"] <= until]
    now = now_iso()
    for s in segs[len(keep):]:
        conn.execute("UPDATE goal SET deleted_at = ? WHERE id = ?", (now, s["id"]))
    if keep:
        _set(conn, keep[-1]["id"], {"recur_until": until}, principal, now)


def move_occurrence(conn: sqlite3.Connection, goal_id: str, horizon=KEEP, d: date | None = None, after_id=None, before_id=None, *,
                    parent_id=KEEP, apply: str = "this", new_id: str | None = None, principal: int, today: date | None = None) -> dict:
    """Within its horizon, "this" moves one occurrence (its id stays) and "following" re-anchors the series
    from here. To another horizon an occurrence is detached: it becomes a standalone goal (`new_id` makes
    that idempotent) and the occurrence is skipped. A series never changes horizon."""
    root, original, segs, seg, exc = _resolve(conn, goal_id)
    occ = recurrence.occurrence(seg, original, exc)
    with db.write(conn):
        if parent_id is not KEEP:
            _update_series(conn, segs, {"parent_id": parent_id}, principal, after_id, before_id, today=today)
            if horizon is KEEP and d is None:
                return find(conn, goal_id)
            after_id = before_id = None
        target_horizon = seg["horizon"] if horizon is KEEP else horizon
        if target_horizon != seg["horizon"]:
            if apply == "following":
                raise Invalid("a repeating goal stays in its horizon; move one occurrence to take it elsewhere")
            return _detach(conn, goal_id, target_horizon, d, after_id, before_id, new_id, principal)
        slot = _slot(target_horizon, d or date.fromisoformat(occ["period_start"]))
        if apply == "following" and slot != occ["period_start"]:
            begin = date.fromisoformat(slot)
            _split(conn, goal_id, {}, principal, start=begin, anchor=begin)
            return find(conn, recurrence.occurrence_id(root, _first(slot, seg["recur_freq"], recurrence.days_of(seg))))
        fields = {"moved_to_period": None if slot == original.isoformat() else slot}
        if after_id or before_id or slot != occ["period_start"]:
            fields["sort_period"] = _sort_key(conn, ("period", target_horizon, slot), goal_id, after_id, before_id)
        _set_exception(conn, root, original, fields, principal)
    return find(conn, goal_id)


def _detach(conn, goal_id, horizon, d, after_id, before_id, new_id, principal) -> dict:
    root, original, _, seg, exc = _resolve(conn, goal_id)
    occ = recurrence.occurrence(seg, original, exc)
    gid = new_id or new_ulid()
    existing = conn.execute("SELECT * FROM goal WHERE id = ?", (gid,)).fetchone()
    if existing:  # a retried detach
        if existing["deleted_at"]:
            raise Invalid(f"id {gid} belongs to a deleted goal")
        return dict(existing)
    if horizon is None:
        raise Invalid("an occurrence can't become a checklist item")
    slot = _slot(horizon, d or (date.fromisoformat(occ["period_start"]) if horizon != "life" else None))
    day = horizon == "day"
    now = now_iso()
    _insert(conn, {
        "id": gid, "title": occ["title"], "notes_md": occ["notes_md"], "horizon": horizon, "period_start": slot,
        "start_time": occ["start_time"] if day else None, "end_time": occ["end_time"] if day else None,
        "color": seg["color"], "done_date": occ["done_date"], "parent_id": seg["parent_id"], "assignee_id": seg["assignee_id"],
        **{k: seg[k] for k in ("private", "ceiling") if seg[k]},  # the task it was
        "sort_period": _sort_key(conn, ("period", horizon, slot), gid, after_id, before_id), "sort_parent": seg["sort_parent"],
        "created_at": now, "modified_at": now, "created_by_id": principal, "modified_by_id": principal,
    })
    tags.copy_all(conn, seg["id"], gid)
    tags.sync_names(conn, gid, occ["title"])
    _set_exception(conn, root, original, {"skipped": 1, "detached_id": gid}, principal)
    _rekey_thread(conn, goal_id, gid)
    return dict(get(conn, gid))


def delete_occurrence(conn: sqlite3.Connection, goal_id: str, principal: int, apply: str = "this") -> None:
    """"This": skip the occurrence. "Following": end the series before it (undo restores it). Retries succeed."""
    root, d = recurrence.parse_id(goal_id)
    segs = recurrence.segments(conn, [root])[root]
    if recurrence.segment_for(segs, d) is None:
        if _restore_info(conn, root).get("ended", {}).get("at") == d.isoformat():
            return
        raise NotFound(f"Goal {goal_id} not found")
    with db.write(conn):
        if apply != "following":
            return _set_exception(conn, root, d, {"skipped": 1}, principal)
        now, at = now_iso(), d.isoformat()
        gone = [s["id"] for s in segs if s["period_start"] >= at]
        clamped = {s["id"]: s["recur_until"] for s in segs if s["period_start"] < at and (s["recur_until"] is None or s["recur_until"] >= at)}
        for gid in gone:
            conn.execute("UPDATE goal SET deleted_at = ? WHERE id = ?", (now, gid))
        for gid in clamped:
            _set(conn, gid, {"recur_until": (d - recurrence.DAY).isoformat()}, principal, now)
        info = _restore_info(conn, root) | {"ended": {"at": at, "deleted": gone, "until": clamped}}
        conn.execute("UPDATE goal SET restore_json = ? WHERE id = ?", (json.dumps(info), root))


def restore_occurrence(conn: sqlite3.Connection, goal_id: str, principal: int) -> dict:
    """Undo a skip (or a detach), or an "end series here" made at this occurrence."""
    root, d = recurrence.parse_id(goal_id)
    with db.write(conn):
        info = _restore_info(conn, root)
        ended = info.get("ended")
        if ended and ended["at"] == d.isoformat():
            for gid in ended["deleted"]:
                conn.execute("UPDATE goal SET deleted_at = NULL WHERE id = ?", (gid,))
            for gid, until in ended["until"].items():
                conn.execute("UPDATE goal SET recur_until = ? WHERE id = ?", (until, gid))
            info.pop("ended")
            conn.execute("UPDATE goal SET restore_json = ? WHERE id = ?", (json.dumps(info) if info else None, root))
        exc = recurrence.exception(conn, root, d)
        if exc and exc["skipped"]:
            _set_exception(conn, root, d, {"skipped": 0, "detached_id": None}, principal)
            if exc["detached_id"]:
                _rekey_thread(conn, exc["detached_id"], goal_id)
    return find(conn, goal_id)


def _restore_info(conn: sqlite3.Connection, root: str) -> dict:
    row = conn.execute("SELECT restore_json FROM goal WHERE id = ?", (root,)).fetchone()
    return json.loads(row["restore_json"] or "{}") if row else {}


# --- HTTP ------------------------------------------------------------------------------------

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]
Today = Annotated[date, Depends(get_today)]
Depth = Annotated[int, Depends(inbox.depth)]
GoalId = Annotated[str, Field(pattern=_ULID.pattern)]
Date = date  # the request field is called "date", which would shadow the type inside the models


def scope_of(request: Request, conn: Conn) -> set[str] | None:
    """The goals the caller reads: None for all (you, an agent with read), or an agent's reach when it has goals
    `assigned`, less every goal hidden from it (`visible`). The bearer gate lets such an agent only into the routes
    that take this (tokens.ASSIGNED_READS)."""
    if getattr(request.state, "scopes", None) is None:
        return None
    return visible(conn, request.state.principal, request.state.scopes)


Scope = Annotated[set[str] | None, Depends(scope_of)]


def withheld_of(request: Request, conn: Conn, principal: Principal) -> int:
    """The highest mark (a rank) the caller is handed (agents.handable): comments above it are kept from it."""
    return agents.handable(conn, principal, getattr(request.state, "in_run", None))


Withheld = Annotated[int, Depends(withheld_of)]


def _refusals(request: Request, conn: Conn) -> Iterator[None]:
    """Around a write on a goal (its own, its comment's or file's, or a parent its body names): a refusal past the
    goal's `404` says it's there, and may say what it holds (the day it would move to, a linked event, its assignee, that
    it can't take subgoals), so on a `#private` goal it raises the run as an answer would (`answered`). Past the `404` is
    where `check_write` let the goal through (`request.state.checked`): every route this wraps asks it before any refusal
    that depends on the goal, and one before it (a blank title, a file too big) answers an unknown id the same. It runs
    once the route's write has rolled back and before the refusal leaves (scope "function"). A goal hidden from the caller
    (a run's ceiling counted) never got past its `404`; the check here is the belt to that."""
    try:
        yield
    except (ApiError, Invalid) as refused:
        if getattr(refused, "status", 422) != 404:
            gone = hidden(conn, getattr(request.state, "principal", agents.OWNER_ID), getattr(request.state, "in_run", None))
            if found := [g for g in getattr(request.state, "checked", ()) if inbox.thread_of(g) not in gone and is_private(conn, g, unknown=False)]:
                if conn.in_transaction:  # taint commits in a write of its own, never a stray one's
                    conn.rollback()
                answered(request, conn, found)
        raise


REFUSALS = Depends(_refusals, scope="function")  # every goal, comment and file write that names one


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Recur(_Body):
    freq: Freq
    until: Date | None = None  # inclusive; none: repeats forever
    # weekly on these days of the week, a day goal's only; none: weekly on its own day
    days: Annotated[list[Literal[recurrence.DAYS]], Field(min_length=1, max_length=7)] | None = None


class GoalCreate(_Body):
    id: GoalId | None = None
    title: Title
    horizon: Horizon | None = None  # None: a checklist subgoal (needs parent_id)
    date: Date | None = None
    parent_id: GoalId | None = None
    notes_md: Notes = ""
    color: Color | None = None
    start_time: Time | None = None
    end_time: Time | None = None
    done_date: Date | None = None
    tags: TagList | None = None  # added to the title's own #tags
    recur: Recur | None = None
    assignee: AgentName | None = None  # an agent's name, any case; or its id as assignee_id (one of the two)
    assignee_id: int | None = None
    event_id: int | None = None  # linked to this calendar event, at its date and time
    private: bool = False  # #private: a private run's goals are, whatever this says


class GoalPatch(_Body):
    title: Title | None = None
    horizon: Horizon | None = None
    date: Date | None = None
    parent_id: GoalId | None = None  # null: make it top-level
    notes_md: Notes | None = None
    color: Color | None = None
    start_time: Time | None = None
    end_time: Time | None = None
    done_date: Date | None = None
    tags: TagList | None = None  # the full list: a #tag in the title that's left out is removed from it
    recur: Recur | None = None  # on an occurrence: from it onward; null there ends the series with it
    assignee: AgentName | None = None  # as on create; null unassigns (a hand-back)
    assignee_id: int | None = None
    apply: Apply = "this"  # occurrences only
    private: bool | None = None  # #private: anyone may mark; only you unmark
    ceiling: levels.Level | None = None  # a task's: yours alone; null removes it. Raising it takes `code`
    code: str = ""  # the fresh code (ADR 0061) a ceiling raised or removed takes


class PlanAgain(_Body):
    horizon: Horizon
    date: Date | None = None
    id: GoalId | None = None  # the copy's id, so a retry is harmless


class GoalMove(_Body):
    horizon: Horizon | None = None  # null: a checklist subgoal; left out: keep the current horizon and period
    date: Date | None = None
    parent_id: GoalId | None = None  # null: top-level; left out: keep the parent. When given, anchors are its children
    after_id: str | None = None
    before_id: str | None = None
    apply: Apply = "this"  # occurrences only
    new_id: GoalId | None = None  # an occurrence moved to another horizon becomes a goal with this id


def _assigned_to(conn: sqlite3.Connection, name: str | None, agent_id: int | None) -> int | None:
    """The agent `?assignee=` (a name) or `?assignee_id=` filters by; a deleted agent's goals are found by id."""
    if name is not None and agent_id is not None:
        raise Invalid("give assignee or assignee_id, not both")
    if agent_id is not None:
        return agents.assignee(conn, agent_id, deleted=True)
    return None if name is None else agents.assignee(conn, name)


@router.get("/goals")
def list_goals(
    conn: Conn,
    request: Request,
    today: Today,
    scope: Scope,
    withheld: Withheld,
    horizon: Annotated[list[Horizon], Query()] = [],
    from_: Annotated[Date | None, Query(alias="from")] = None,
    to: Date | None = None,
    tag: Annotated[list[str], Query()] = [],
    parent_id: str | None = None,
    include: Literal["subtree"] | None = None,
    skipped: bool = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
    open_: Annotated[bool, Query(alias="open")] = False,
    assignee: Annotated[str | None, Query(max_length=40)] = None,
    assignee_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """A window (horizon/from/to), a parent's children (parent_id), or a search across every period
    (q, open, tag, assignee or assignee_id). Filters also narrow a window; at least one of these is required. `include=subtree`
    adds the subgoals of a window or a search. An agent with goals `assigned` gets only those in its reach. To an agent,
    as many as fit the answer budget from `offset`, `next_offset` reading on."""

    def page(rows: list) -> dict:
        found = answered_goals(request, conn, serialize(conn, rows, today, scope, withheld))
        return fill(found, offset, len(found), lambda goals, after: {"goals": list(goals), "total": len(found), "next_offset": after},
                    budget(request))

    if parent_id is not None:
        if inbox.thread_of(parent_id) in hidden(conn, getattr(request.state, "principal", agents.OWNER_ID)):
            raise NotFound(f"Goal {parent_id} not found")  # #private, below what it reads: as an unknown one
        kids = [r for r in children(conn, parent_id, today) if within(scope, r)]
        answered(request, conn, [parent_id])  # found: even with no children, it says the goal is there
        return page(kids)
    who = _assigned_to(conn, assignee, assignee_id)
    if not (horizon or from_ or to):
        if not (q or open_ or tag or who is not None):
            raise Invalid("give a window (from, to), parent_id, or a filter (q, open, tag, assignee)")
        rows = search(conn, q, open_, tag, today, limit, who, scope)
    else:
        rows = [r for r in list_window(conn, horizon, from_, to, skipped=skipped) if within(scope, r)]
        if tag:
            tagged = tags.goals_with_any(conn, tag)
            rows = [r for r in rows if (r.get("_segment") or r["id"]) in tagged]
        if who is not None:
            rows = [r for r in rows if r["assignee_id"] == who]
        if open_:
            rows = [r for r in rows if not r["done_date"]]
        if q:
            rows = [r for r in rows if q.casefold() in r["title"].casefold()]
    if include == "subtree":
        seen = {r["id"] for r in rows}
        rows += [r for r in subtree(conn, [r["id"] for r in rows if not r.get("_series")], today) if r["id"] not in seen and within(scope, r)]
    return page(rows)


@router.get("/goals/{goal_id}")
def get_goal(conn: Conn, request: Request, today: Today, scope: Scope, withheld: Withheld, goal_id: str):
    return answered_goals(request, conn, [to_json(conn, readable(conn, scope, goal_id), today, scope, withheld)])[0]


def _assignment(conn: sqlite3.Connection, principal: int, given: dict) -> dict:
    """The `assignee` (a name) or `assignee_id` a body sent, popped from `given`, as the {"assignee_id": …} to
    store; {} when it sent neither. Checked before anything is written, so a refusal changes nothing."""
    sent = [k for k in ("assignee", "assignee_id") if k in given]
    if len(sent) > 1:
        raise Invalid("give assignee or assignee_id, not both")
    if not sent:
        return {}
    ref = given.pop(sent[0])
    if ref is None:  # unassigned: a hand-back, which anyone who may write may do
        return {"assignee_id": None}
    agent_id = agents.assignee(conn, ref)
    agents.check_assign(conn, principal, agent_id)
    return {"assignee_id": agent_id}


# Set by loam.integrations: `event_id` on POST /goals. Called with (request, conn, event_id, the body's id) before
# anything is written; returns the goal's slot and tags from the event, and a function that links the new goal to it
# (goal id, principal) inside the goal's write. Goals itself knows nothing about events.
FROM_EVENT: Callable[[Request, sqlite3.Connection, int, str | None], tuple[dict, Callable[[str, int], None]]] | None = None
_EVENT_SETS = ("horizon", "date", "start_time", "end_time", "recur")


def _from_event(request: Request, conn: sqlite3.Connection, body: GoalCreate) -> tuple[dict, Callable[[str, int], None] | None]:
    """The fields `event_id` sets, and the link to make once the goal exists; ({}, None) without one."""
    if body.event_id is None:
        return {}, None
    if sent := [k for k in _EVENT_SETS if k in body.model_fields_set]:
        raise Invalid(f"event_id gives the goal the event's date and time; leave out {', '.join(sent)}")
    if FROM_EVENT is None:
        raise Invalid("event_id needs the calendar integrations, which aren't loaded")
    slot, link = FROM_EVENT(request, conn, body.event_id, body.id)
    return slot | {"tags": [*slot["tags"], *(body.tags or [])]}, link


@router.post("/goals", status_code=201, dependencies=[REFUSALS])
def create_goal(conn: Conn, principal: Principal, depth: Depth, today: Today, body: GoalCreate, request: Request, response: Response):
    if not body.title.strip():
        raise Invalid("title must not be blank")
    check_write(request, conn, body.parent_id)
    _check_retry(request, conn, body.id)
    # #private when asked, under a #private goal, or written by a `private` run: what a run writes into loam's own data
    # carries its level, and a `private` one writes goals only as #private ones
    marked = body.private or is_private(conn, body.parent_id) or agents.marked(conn, principal) == levels.rank("private")
    agents.check_goal_write(conn, principal, body.parent_id, getattr(request.state, "in_run", None), marked=marked)
    if body.event_id is not None and "assigned" in getattr(request.state, "scopes", ()):
        raise ApiError(403, "scope", "This token can't read events, so it can't take a goal's time from one: it reads only its own goals")
    assigned = _assignment(conn, principal, body.model_dump(include={"assignee", "assignee_id"}, exclude_unset=True))
    _check_assignee_clearance(conn, None, assigned.get("assignee_id"), marked)
    slot, link = _from_event(request, conn, body)
    with db.write(conn):  # the goal, its event link and the inbox items it makes land together
        goal, created = create(conn, body.model_dump(exclude={"assignee", "assignee_id", "event_id"}) | assigned | slot | {"private": marked},
                               principal, today)
        if created and link:
            link(goal["id"], principal)
        if created:
            inbox.goal_written(conn, principal, depth, goal, {"title": goal["title"], "notes": goal["notes_md"]}, goal["assignee_id"], _server_tz(request))
            run_changes.record(conn, request, "goal", inbox.thread_of(goal["id"]), "created")
    response.status_code = 201 if created else 200
    return _written(request, conn, to_json(conn, goal, today))


@router.post("/goals/{goal_id}/plan-again", status_code=201, dependencies=[REFUSALS])
def plan_again_goal(conn: Conn, principal: Principal, today: Today, goal_id: str, body: PlanAgain, request: Request, response: Response):
    """A fresh copy of the goal and its steps, all unticked, in the period containing `date`. The copy and
    its steps are the caller's: an agent with goals `assigned` copies only its own goals, since a copy of one it was
    mentioned on would hand it that goal's steps (check_write: mention_only)."""
    check_write(request, conn, goal_id)
    _check_retry(request, conn, body.id)
    agents.check_goal_write(conn, principal, None, getattr(request.state, "in_run", None), marked=is_private(conn, goal_id))  # a copy is goal content (ADR 0066)
    with db.write(conn):
        goal, created = plan_again(conn, goal_id, body.horizon, body.date, principal, new_id=body.id, today=today)
        if created:
            run_changes.record(conn, request, "goal", inbox.thread_of(goal["id"]), "created")
    response.status_code = 201 if created else 200
    return _written(request, conn, to_json(conn, goal, today))


@router.get("/goals/{goal_id}/history")
def goal_history(conn: Conn, request: Request, today: Today, scope: Scope, goal_id: str):
    """The goal's family: what it was planned again from and every copy planned from any of them, newest first; only
    those the caller reads (a `#private` copy is hidden as the goal is)."""
    readable(conn, scope, goal_id)
    answered(request, conn, [goal_id])  # found: even with no live copies (a series has none), it says the goal is there
    return {"goals": answered_goals(request, conn, serialize(conn, [g for g in history(conn, goal_id) if within(scope, g)], today, scope))}


# A status change: the fields a PATCH may hold alone to mark a goal done or not done (ADR 0066). It carries no content,
# so a run at any level may make it (agents.check_goal_write isn't asked); a title, notes, any other field, an assignee
# or a new goal is content, and follows the level rule. `apply` (which occurrences) says where, not what.
STATUS = frozenset({"done_date"})

# Called before a goal is changed through the API, with (request, conn, principal, goal_id, changes). Integrations
# register here so a linked goal's event is written first; goals itself knows nothing about them.
BEFORE_CHANGE: list = []


CEILING_CHANGED = "A raised or removed ceiling on a task"


def _marker_and_ceiling(request: Request, conn: sqlite3.Connection, principal: int, goal_id: str, marker: bool | None, ceiling,
                        code: str) -> Callable[[], None]:
    """A PATCH's `private` and `ceiling`, checked before anything is written; returns their write, for
    inside the PATCH's own. `private`: anyone may mark, as it only narrows who reads the goal, but never onto an assignee
    below `private` (here or in its subtree); only you unmark (an agent: `403 level`), one goal at a time (`mark`), and not
    under a #private parent.
    `ceiling` (`KEEP`: not sent): yours alone (`403 owner_only`); lowering it is free, raising or removing it takes a fresh
    code (ADR 0061), worked out again in the write and audited in destination_log under loam's own id as
    `goals.<id>.ceiling`. Series-wide, on the task's thread."""
    from loam import auth, secrets  # both import this module's neighbours

    thread, current = inbox.thread_of(goal_id), find(conn, goal_id)
    if marker is False and current.get("private", 1):
        if principal != agents.OWNER_ID:
            raise ApiError(403, "level", "This goal is #private: only your owner removes that. Nothing was written")
        parent = current["parent_id"] and conn.execute("SELECT private FROM goal WHERE id = ?", (current["parent_id"],)).fetchone()
        if parent and parent["private"]:
            raise Invalid("Its parent is #private, and a subgoal is what its parent is: unmark the parent, or move it out first")
    if marker:
        _check_marking(conn, thread)
    step, raising = None, lambda: False
    if ceiling is not KEEP:
        if principal != agents.OWNER_ID:
            raise ApiError(403, "owner_only", "Only your owner sets a task's ceiling")
        new = None if ceiling is None else levels.rank(ceiling)

        def raising() -> bool:
            old = conn.execute("SELECT ceiling FROM goal WHERE id = ?", (thread,)).fetchone()["ceiling"]
            return old is not None and (new is None or new > old)
        step = auth.code_if_needed(conn, request, code, raising(), CEILING_CHANGED, levels.CODE_NEEDED)

    def write() -> None:
        if marker is not None:
            mark(conn, thread, marker, principal)
        if ceiling is not KEEP:
            raised = raising()
            auth.claim_if_needed(conn, step, raised, levels.CODE_NEEDED)
            conn.execute("UPDATE goal SET ceiling = ?, modified_at = ?, modified_by_id = ? WHERE id = ? OR series_root_id = ?",
                         (new, now_iso(), principal, thread, thread))
            if raised:
                secrets.audit_destination(conn, levels.OWN_ID, levels.OWN_NAME, "changed", [f"goals.{thread}.ceiling"],
                                          auth.client_ip(request), request.state.session["id_hash"][:16])
    return write


@router.patch("/goals/{goal_id}", dependencies=[REFUSALS])
def patch_goal(conn: Conn, principal: Principal, depth: Depth, today: Today, goal_id: str, body: GoalPatch, request: Request):
    changes = body.model_dump(exclude_unset=True)
    apply = changes.pop("apply", "this")
    marker, ceiling, code = changes.pop("private", None), changes.pop("ceiling", KEEP), changes.pop("code", "")
    for required in ("title", "horizon", "date", "tags"):
        if required in changes and changes[required] is None:
            raise Invalid(f"{required} cannot be null")
    if "title" in changes and not changes["title"].strip():
        raise Invalid("title must not be blank")
    if not recurrence.parse_id(goal_id) and changes.get("recur", KEEP) is None:
        changes.pop("recur")  # "not repeating" is already true of a plain goal
    check_write(request, conn, goal_id)
    check_write(request, conn, changes.get("parent_id"))
    if under := bool(changes.get("parent_id")) and is_private(conn, changes["parent_id"], unknown=False):
        _check_marking(conn, goal_id)  # it becomes #private with its subtree (_inherit)
    marking = _marker_and_ceiling(request, conn, principal, goal_id, marker, ceiling, code)  # before anything is written
    if not changes:  # the marker or the ceiling alone: no content
        with db.write(conn):
            marking()
            run_changes.record(conn, request, "goal", inbox.thread_of(goal_id))
        return _written(request, conn, to_json(conn, find(conn, goal_id), today))
    content = not set(changes) <= STATUS  # a status change alone carries none
    if content:
        agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))
        if changes.get("parent_id"):  # the goal's own check covers your goals' level; this one its new parent
            agents.check_goal_write(conn, principal, changes["parent_id"], getattr(request.state, "in_run", None))
    current = find(conn, goal_id)  # the assignee before this write decides who may close or reassign it
    if "done_date" in changes and _iso(changes["done_date"]) != current["done_date"]:
        agents.check_assignee(conn, principal, current["assignee_id"], "mark it done or reopen it")
    changes |= _assignment(conn, principal, changes)  # takes out assignee / assignee_id
    if changes.get("assignee_id", current["assignee_id"]) != current["assignee_id"]:
        agents.check_assignee(conn, principal, current["assignee_id"], "hand it back or reassign it")
        _check_assignee_clearance(conn, goal_id, changes["assignee_id"], marker or under or None)
    for hook in BEFORE_CHANGE:
        hook(request, conn, principal, goal_id, changes)
    with db.write(conn):  # the change and the inbox items it makes land together
        if content:
            agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))  # again: a hook wrote the calendar since
            if changes.get("parent_id"):
                agents.check_goal_write(conn, principal, changes["parent_id"], getattr(request.state, "in_run", None))
        before = find(conn, goal_id)
        marking()
        goal = update(conn, goal_id, changes, principal, apply, today)
        if "parent_id" in changes:
            _inherit(conn, goal["id"], principal)
        fields = [(ref, field) for ref, field in (("title", "title"), ("notes", "notes_md")) if field in changes]
        texts, previous = {ref: goal[field] for ref, field in fields}, {ref: before[field] or "" for ref, field in fields}
        assigned = goal["assignee_id"] if "assignee_id" in changes and goal["assignee_id"] != before["assignee_id"] else None
        inbox.goal_written(conn, principal, depth, goal, texts, assigned, _server_tz(request), previous)
        _picked_up(request, conn, principal, depth, goal_id, goal, reopened=bool(before["done_date"]) and not goal["done_date"])
        run_changes.record(conn, request, "goal", inbox.thread_of(goal["id"]))
    return _written(request, conn, to_json(conn, goal, today))


def _picked_up(request: Request, conn: sqlite3.Connection, principal: int, depth: int, goal_id: str, goal: dict, *,
               reopened: bool) -> None:
    """Timed tasks, inside the write: an occurrence that became a goal of its own, or a goal reopened or
    restored, may have an `assigned` item to hand out (loam.inbox.detached, .reopened)."""
    if recurrence.parse_id(goal_id) and not recurrence.parse_id(goal["id"]):
        inbox.detached(conn, principal, depth, goal_id, goal, _server_tz(request))
    elif reopened:
        inbox.reopened(conn, principal, depth, goal, _server_tz(request))


def _server_tz(request: Request) -> ZoneInfo:
    """The server's timezone, which a goal's date and time are in (loam.inbox.due_at)."""
    return ZoneInfo(request.app.state.settings.timezone)


@router.delete("/goals/{goal_id}", status_code=204, dependencies=[REFUSALS])
def delete_goal(conn: Conn, principal: Principal, today: Today, goal_id: str, request: Request, apply: Apply = "this"):
    check_write(request, conn, goal_id)
    agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))
    delete(conn, goal_id, principal, apply, today)


@router.post("/goals/{goal_id}/restore", dependencies=[REFUSALS])
def restore_goal(conn: Conn, principal: Principal, depth: Depth, today: Today, goal_id: str, request: Request):
    check_write(request, conn, goal_id)
    with db.write(conn):
        goal = restore(conn, goal_id, principal, today)
        agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))  # back in reach now
        _picked_up(request, conn, principal, depth, goal_id, goal, reopened=True)
        run_changes.record(conn, request, "goal", inbox.thread_of(goal["id"]))
    return _written(request, conn, to_json(conn, goal, today))


@router.post("/goals/{goal_id}/move", dependencies=[REFUSALS])
def move_goal(conn: Conn, principal: Principal, depth: Depth, today: Today, goal_id: str, body: GoalMove, request: Request):
    sent = body.model_fields_set
    check_write(request, conn, goal_id)
    check_write(request, conn, body.parent_id)
    _check_retry(request, conn, body.new_id)
    if body.parent_id and is_private(conn, body.parent_id, unknown=False):  # it becomes #private with its subtree (_inherit)
        _check_marking(conn, goal_id)
    agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))
    if body.parent_id:  # the goal's own check covers your goals' level; this one its new parent
        agents.check_goal_write(conn, principal, body.parent_id, getattr(request.state, "in_run", None))
    for hook in BEFORE_CHANGE:
        hook(request, conn, principal, goal_id, {k: getattr(body, k) for k in ("horizon", "date") if k in sent and (k != "date" or body.date)})
    with db.write(conn):
        agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))  # again: a hook wrote the calendar since
        if body.parent_id:
            agents.check_goal_write(conn, principal, body.parent_id, getattr(request.state, "in_run", None))
        goal = move(
            conn, goal_id, body.horizon if "horizon" in sent else KEEP, body.date, body.after_id, body.before_id,
            parent_id=body.parent_id if "parent_id" in sent else KEEP, apply=body.apply, new_id=body.new_id, principal=principal, today=today,
        )
        if "parent_id" in sent:
            _inherit(conn, goal["id"], principal)
        _picked_up(request, conn, principal, depth, goal_id, goal, reopened=False)
        run_changes.record(conn, request, "goal", inbox.thread_of(goal["id"]))
    return _written(request, conn, to_json(conn, goal, today))
