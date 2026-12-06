"""Your Inbox (ADR 0030): work that isn't on a day, week or month yet waits here until you place it on a horizon,
which creates the goal, or dismiss it. Internally `unplanned`, so it never mixes with the agents' inbox (loam.inbox,
`inbox_item`), which is how agents receive mentions and assignments.

An entry comes from a source, by `add` (none exists yet: each source is its own issue); no route adds one. A source
names its item by a key, and the same (source, key) is always the same entry: adding it again changes its title, link,
tags and suggested horizon, whatever its state, and never makes a second one. A dismissed entry comes back only when
its source calls `reopen`; `close` removes an open one and marks the goal placed from another done.

Your Inbox never triggers agents. Nothing here calls loam.inbox, loam.inbound or the wake bell, and placing makes the
goal with goals.create, which parses no `@name`: the title is taken literally, unassigned, with no mention. Mentions
and assignments come only from the goal routes (inbox.goal_written), so the goal reaches an agent once you assign it
or write `@name` in an edit, as with any goal. The routes are yours alone, under /ui/api and never /api/v1: no token,
MCP tool, search or bundle reads an entry.
"""

import json
import sqlite3
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from loam import agents, db, goals, tags
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db, get_today

# Where an entry can be placed: Today and Pick a date (a day), This week, This month, Later (this year).
PLACES = ("day", "week", "month", "year")
TITLE_MAX = 1000  # a goal's (goals.Title)
LINK_MAX = 2000
KEY_MAX = 200  # a source kind and its item's key, e.g. ("github", "owner/project#298")


def _source(source: str, key: str) -> None:
    """Which item it is: a source and a key, each 1 to KEY_MAX characters, or nothing is looked up or stored."""
    if not (0 < len(source) <= KEY_MAX and 0 < len(key) <= KEY_MAX):
        raise Invalid(f"an entry needs a source and a key of 1 to {KEY_MAX} characters")


def _checked(title: str, link: str | None, names, horizon: str | None) -> tuple[str, str | None, list[str]]:
    """What a source gives, validated before anything is stored: a title on one line, an http(s) link, tags as loam
    spells them (tags.clean), once per tag, and a horizon an entry can be placed on."""
    title = " ".join(title.split())
    if not title or len(title) > TITLE_MAX:
        raise Invalid(f"an entry needs a title of 1 to {TITLE_MAX} characters")
    if link is not None:
        parts = urlsplit(link)
        if parts.scheme not in ("http", "https") or not parts.hostname or len(link) > LINK_MAX:
            raise Invalid("an entry's link must be an http(s) address")
    if horizon is not None and horizon not in PLACES:
        raise Invalid(f"an entry's horizon is one of {', '.join(PLACES)}")
    spellings: dict[str, str] = {}
    for name in names:
        spelling = tags.clean(name)
        spellings.setdefault(tags.key(spelling), spelling)
    return title, link, list(spellings.values())


def add(conn: sqlite3.Connection, source: str, key: str, title: str, link: str | None = None, tags=(), horizon: str | None = None) -> int:
    """An entry for the source's item, or the one it already has, changed to what's given now. Returns its id."""
    _source(source, key)
    title, link, names = _checked(title, link, tags, horizon)
    with db.write(conn):
        return conn.execute(
            "INSERT INTO unplanned (source, key, title, link, tags_json, horizon, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (source, key) DO UPDATE SET title = excluded.title, link = excluded.link, tags_json = excluded.tags_json,"
            " horizon = excluded.horizon RETURNING id",
            (source, key, title, link, json.dumps(names), horizon, goals.now_iso())).fetchone()[0]


def reopen(conn: sqlite3.Connection, source: str, key: str) -> None:
    """Offer a dismissed entry again; any other is left as it is."""
    with db.write(conn):
        conn.execute("UPDATE unplanned SET state = 'open' WHERE source = ? AND key = ? AND state = 'dismissed'", (source, key))


def close(conn: sqlite3.Connection, source: str, key: str, today: date | None = None) -> None:
    """The source's item is done: an open entry is removed, and the goal placed from a planned one is marked done (as
    you, `today`), with whatever you made of it since. A dismissed entry stays dismissed, so it isn't offered again.

    staff-engineer: a goal already done or deleted, or one you made repeat since, is left as it is: ending a series is
    a decision about the occurrences to come, which a source's item can't make."""
    with db.write(conn):
        row = conn.execute("SELECT * FROM unplanned WHERE source = ? AND key = ?", (source, key)).fetchone()
        if row is None or row["state"] == "dismissed":
            return
        if row["state"] == "open":
            conn.execute("DELETE FROM unplanned WHERE id = ?", (row["id"],))
            return
        goal = conn.execute("SELECT * FROM goal WHERE id = ?", (row["goal_id"],)).fetchone()
        if goal is not None and not (goal["done_date"] or goal["deleted_at"] or goal["recur_freq"]):
            goals.update(conn, goal["id"], {"done_date": today or date.today()}, agents.OWNER_ID, today=today)


def _open(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM unplanned WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise NotFound(f"no entry {entry_id}")
    if row["state"] != "open":
        raise ApiError(409, "not_open", "This entry was placed or dismissed already")
    return row


def plan(conn: sqlite3.Connection, entry_id: int, horizon: str, d: date) -> dict:
    """Place an open entry in the `horizon` period containing `d`: a goal of yours with its title, tags and link (as
    its notes), and nothing else. Returns the goal."""
    with db.write(conn):  # one goal per entry: a second placing finds it planned
        row = _open(conn, entry_id)
        goal, _ = goals.create(conn, {"title": row["title"], "horizon": horizon, "date": d, "tags": json.loads(row["tags_json"]),
                                      "notes_md": row["link"] or ""}, agents.OWNER_ID)
        conn.execute("UPDATE unplanned SET state = 'planned', goal_id = ? WHERE id = ?", (goal["id"], entry_id))
    return goal


def dismiss(conn: sqlite3.Connection, entry_id: int) -> None:
    with db.write(conn):
        _open(conn, entry_id)
        conn.execute("UPDATE unplanned SET state = 'dismissed' WHERE id = ?", (entry_id,))


def to_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "source": row["source"], "key": row["key"], "title": row["title"], "link": row["link"],
            "tags": json.loads(row["tags_json"]), "horizon": row["horizon"], "created_at": row["created_at"],
            "state": row["state"], "goal_id": row["goal_id"]}


def _entry(conn: sqlite3.Connection, entry_id: int) -> dict:
    return to_json(conn.execute("SELECT * FROM unplanned WHERE id = ?", (entry_id,)).fetchone())


# --- HTTP: yours alone (/ui/api) ---------------------------------------------------------------------------------------

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Today = Annotated[date, Depends(get_today)]
Date = date  # the request field is called "date", which would shadow the type inside the model


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    horizon: Literal[PLACES]
    date: Date | None = None  # a day in the period; left out: today's


@owner_router.get("/unplanned")
def list_entries(conn: Conn, state: Literal["open", "planned", "dismissed"] = "open") -> dict:
    """Entries in one state, newest first.

    staff-engineer: the whole list, unpaged: an entry waits for you to place it, so the open ones stay few, and no
    source exists yet whose volume would say otherwise."""
    return {"entries": [to_json(r) for r in conn.execute("SELECT * FROM unplanned WHERE state = ? ORDER BY id DESC", (state,))]}


@owner_router.post("/unplanned/{entry_id}/plan", status_code=201)
def plan_entry(conn: Conn, today: Today, entry_id: int, body: PlanIn) -> dict:
    """Place an open entry: 201 with the entry and its goal; 409 when it was placed or dismissed already."""
    goal = plan(conn, entry_id, body.horizon, body.date or today)
    return {"entry": _entry(conn, entry_id), "goal": goals.to_json(conn, goal, today)}


@owner_router.post("/unplanned/{entry_id}/dismiss")
def dismiss_entry(conn: Conn, entry_id: int) -> dict:
    """Dismiss an open entry: nothing is created; 409 when it was placed or dismissed already."""
    dismiss(conn, entry_id)
    return {"entry": _entry(conn, entry_id)}
