"""The daily review (ADR 0031): each day a handful of your highlights comes back, at intervals that grow as you
keep them. Yours alone: owner routes under /ui/api, never /api/v1, no MCP tool, nothing in search, nothing sent
anywhere. Agents read highlights through loam.highlights' routes as before, never their review.

**Today's set** is picked by `pick` on the day's first look (in loam's timezone), kept as the `review_day` row and
shown the same until the next day: the most overdue first, then highlights never reviewed and at least a week old,
newest first, at most two of one document, as many as the Reader's settings says (`owner.review_daily`, 5 at first). Every
highlight `highlights.reviewable` lists may come: of a document in the library or Archive, not a feed's. One that leaves
loam meanwhile (deleted, or its document) leaves the set, which shows only those still reviewable. How far you got is
each one's last answer: answered today, it's done. One more adds MORE to the day's set, picked the same way.

**An answer** sets when it comes back: Keep doubles its interval (a new one's is a week, the time it waited), More often
halves it, Less often quadruples it, within 1 to 180 days; Not again takes it out of review until you Put it back (its
document's highlights view). Its row is the highlight's item's, which keeps its id through the detach (a change of
kind), and goes with the item (ON DELETE CASCADE), as its share links and search entries do. The day's last answer can be
undone: the day keeps the row as it was before it.

staff-engineer: deliberately not a full spaced-repetition algorithm (SM-2 and the like). Its ceiling: no per-highlight
ease, so a passage you keep asking for more often never learns that it's hard. The upgrade is a column, not a rewrite.
"""

import json
import sqlite3
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from loam import db, highlights, reading
from loam.http import ApiError, get_db
from loam.integrations.library import when

WEEK = timedelta(days=7)  # a new highlight's wait before it may come, and so its first interval
LONGEST = 180  # days
PER_DOCUMENT = 2
MORE = 5  # One more
_LONG_AGO = datetime(1970, 1, 1, tzinfo=UTC)  # a highlight that doesn't say when it was made


@dataclass(frozen=True)
class Candidate:
    item_id: int
    doc: str
    made: datetime  # in loam's timezone
    due: date | None = None  # None: never reviewed
    excluded: bool = False


def pick(candidates: Iterable[Candidate], day: date, n: int, taken: Collection[int] = ()) -> list[int]:
    """The day's set, or `n` more besides `taken` (One more), as item ids: the most overdue first, then the never
    reviewed a week old or more, newest first; at most PER_DOCUMENT of one document. Ties go by item id, so the same
    library gives the same set."""
    due = sorted((c for c in candidates if c.due and not c.excluded and c.due <= day), key=lambda c: (c.due, c.item_id))
    new = sorted((c for c in candidates if c.due is None and c.made.date() + WEEK <= day), key=lambda c: (c.made, c.item_id), reverse=True)
    out: list[int] = []
    per: Counter[str] = Counter()
    for c in (*due, *new):
        if len(out) == n:
            break
        if c.item_id not in taken and per[c.doc] < PER_DOCUMENT:
            per[c.doc] += 1
            out.append(c.item_id)
    return out


def candidates(conn: sqlite3.Connection, tz: ZoneInfo) -> list[Candidate]:
    reviews = {r["item_id"]: r for r in conn.execute("SELECT item_id, due, excluded FROM highlight_review")}
    out = []
    for h in highlights.reviewable(conn):
        r = reviews.get(h["id"])
        out.append(Candidate(h["id"], h["doc"], (when(h["created"]) or _LONG_AGO).astimezone(tz),
                             date.fromisoformat(r["due"]) if r else None, bool(r and r["excluded"])))
    return out


def daily(conn: sqlite3.Connection) -> int:
    found = conn.execute("SELECT review_daily FROM owner WHERE id = 1").fetchone()
    return found[0] if found else 5


def _day(conn: sqlite3.Connection, day: date, tz: ZoneInfo) -> list[int]:
    """Today's set, as item ids: picked now on the day's first look, when the days before go. Asked again under the
    write lock, so two first looks at once pick it once."""
    found = conn.execute("SELECT items_json FROM review_day WHERE day = ?", (day.isoformat(),)).fetchone()
    if found:
        return json.loads(found[0])
    with db.write(conn):
        found = conn.execute("SELECT items_json FROM review_day WHERE day = ?", (day.isoformat(),)).fetchone()
        if found:
            return json.loads(found[0])
        items = pick(candidates(conn, tz), day, daily(conn))
        conn.execute("DELETE FROM review_day")
        conn.execute("INSERT INTO review_day (day, items_json) VALUES (?, ?)", (day.isoformat(), json.dumps(items)))
        return items


def state(conn: sqlite3.Connection, day: date, tz: ZoneInfo) -> dict:
    """Today's set as the Review tab shows it: each highlight as a document's highlights list shows it, with its
    document and whether you've answered it today; what's left, what you reviewed, and how
    many tomorrow's set would hold now."""
    picked = _day(conn, day, tz)  # before the snapshot: the day's first look writes the set, and a snapshot is for reads
    # The rest as of one moment: what's still reviewable, what you answered, the highlights, their stars and their
    # documents' lists, each `shown` joining it. A highlight deleted or starred between the reads showed half of it.
    with db.snapshot(conn):
        found = candidates(conn, tz)
        still = {c.item_id for c in found}
        ids = [i for i in picked if i in still]
        done = {r[0] for r in conn.execute("SELECT item_id FROM highlight_review WHERE reviewed_on = ?", (day.isoformat(),))}
        rows = reading.items_shown(conn, ids) if ids else {}
        stars = highlights.starred(conn)
        stored = {i: highlights.highlight_json(rows[i], i in stars) for i in ids}
        docs = reading.documents_shown(conn, list({h["document_id"] for h in stored.values()})) if ids else {}
        lists = {d: {h["id"]: h for h in highlights.shown(conn, d)} for d in docs}

    def card(item_id: int, h: dict) -> dict:
        d = reading.document_json(docs[h["document_id"]], 0, False)
        return lists[h["document_id"]].get(h["id"], h) | {"document": {k: d[k] for k in ("id", "title", "author", "site_name", "highlights_only", "category")}, "done": item_id in done}

    cards = [card(i, h) for i, h in stored.items()]
    left = sum(not c["done"] for c in cards)
    return {"date": day.isoformat(), "highlights": cards, "left": left, "reviewed": len(cards) - left,
            "tomorrow": len(pick(found, day + timedelta(days=1), daily(conn)))}


def answer(conn: sqlite3.Connection, item_id: int, how: str, day: date) -> None:
    """Keep, more, less or never: when it comes back, and the row as it was, to undo it."""
    with db.write(conn):
        was = conn.execute("SELECT due, interval_days, reviewed_on, times, excluded FROM highlight_review WHERE item_id = ?", (item_id,)).fetchone()
        if was and was["reviewed_on"] == day.isoformat():
            raise ApiError(409, "answered", "You answered this one today")
        interval = was["interval_days"] if was else WEEK.days
        interval = {"keep": min(LONGEST, interval * 2), "more": max(1, interval // 2), "less": min(LONGEST, interval * 4)}.get(how, interval)
        conn.execute("INSERT INTO highlight_review (item_id, due, interval_days, reviewed_on, excluded) VALUES (?, ?, ?, ?, ?)"
                     " ON CONFLICT (item_id) DO UPDATE SET due = excluded.due, interval_days = excluded.interval_days,"
                     " reviewed_on = excluded.reviewed_on, times = times + 1, excluded = excluded.excluded",
                     (item_id, (day + timedelta(days=interval)).isoformat(), interval, day.isoformat(), int(how == "never")))
        conn.execute("UPDATE review_day SET undo_json = ? WHERE day = ?", (json.dumps({"item": item_id, "was": dict(was) if was else None}), day.isoformat()))


def undo(conn: sqlite3.Connection, item_id: int, day: date) -> None:
    """The day's last answer, if it was this highlight's: its row as it was before, or none."""
    with db.write(conn):
        found = conn.execute("SELECT undo_json FROM review_day WHERE day = ?", (day.isoformat(),)).fetchone()
        last = json.loads(found[0]) if found and found[0] else None
        if not last or last["item"] != item_id:
            raise ApiError(409, "not_last", "Only your last answer can be undone")
        if (was := last["was"]) is None:
            conn.execute("DELETE FROM highlight_review WHERE item_id = ?", (item_id,))
        else:
            conn.execute("UPDATE highlight_review SET due = ?, interval_days = ?, reviewed_on = ?, times = ?, excluded = ? WHERE item_id = ?",
                         (was["due"], was["interval_days"], was["reviewed_on"], was["times"], was["excluded"], item_id))
        conn.execute("UPDATE review_day SET undo_json = NULL WHERE day = ?", (day.isoformat(),))


def excluded_of(conn: sqlite3.Connection, doc_id: str) -> list[str]:
    """The highlights of this document you took out of review (Not again), by id."""
    out = {r[0] for r in conn.execute("SELECT item_id FROM highlight_review WHERE excluded = 1")}
    return [highlights.highlight_json(h)["id"] for h in highlights.highlights_of(conn, doc_id, limit=10_000) if h["id"] in out]


# --- HTTP: /ui/api only (app.py) ---------------------------------------------------------------------------------------

owner_router = APIRouter(dependencies=[Depends(reading.require_reading)])
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnswerIn(_Body):
    answer: Literal["keep", "more", "less", "never"]


class PutBack(_Body):
    excluded: Literal[False]


class ReviewSettings(_Body):
    daily: Annotated[int, Field(ge=1, le=20)]


def _today(request: Request) -> tuple[date, ZoneInfo]:
    tz = ZoneInfo(request.app.state.settings.timezone)
    return request.app.state.integrations.now().astimezone(tz).date(), tz


def _in_today(conn: sqlite3.Connection, request: Request, hl_id: str) -> tuple[int, date, ZoneInfo]:
    """The highlight's item id, when it's in today's set (404 when it isn't in your library, 409 when not today's)."""
    item_id = highlights.highlight_row(conn, hl_id)["id"]
    day, tz = _today(request)
    if item_id not in _day(conn, day, tz):
        raise ApiError(409, "not_today", "This highlight isn't in today's review")
    return item_id, day, tz


@owner_router.get("/reading/review")
def get_review(conn: Conn, request: Request) -> dict:
    """Today's set, picked now if this is the day's first look."""
    return state(conn, *_today(request))


@owner_router.post("/reading/review/more")
def post_more(conn: Conn, request: Request) -> dict:
    """One more: MORE highlights added to today's set, picked as it was; none when nothing else is due or new."""
    day, tz = _today(request)
    with db.write(conn):
        items = _day(conn, day, tz)
        items += pick(candidates(conn, tz), day, MORE, taken=set(items))
        conn.execute("UPDATE review_day SET items_json = ? WHERE day = ?", (json.dumps(items), day.isoformat()))
    return state(conn, day, tz)


@owner_router.get("/reading/review/excluded")
def get_excluded(conn: Conn, document_id: Annotated[str, Query(pattern=r"^[0-9a-z]{20,40}$")]) -> dict:
    reading.document_row(conn, document_id)
    return {"highlight_ids": excluded_of(conn, document_id)}


@owner_router.get("/reading/review/settings")
def get_settings(conn: Conn) -> dict:
    return {"daily": daily(conn)}


@owner_router.put("/reading/review/settings")
def put_settings(conn: Conn, body: ReviewSettings) -> dict:
    """How many highlights a day, from the next day's set: today's stays as it was picked."""
    with db.write(conn):
        conn.execute("UPDATE owner SET review_daily = ? WHERE id = 1", (body.daily,))
    return {"daily": daily(conn)}


@owner_router.post("/reading/review/{hl_id}")
def post_answer(conn: Conn, request: Request, hl_id: reading.ReaderId, body: AnswerIn) -> dict:
    """Your answer to one of today's highlights (409 when you answered it today already: undo it first). Answers today's
    set as it is now."""
    item_id, day, tz = _in_today(conn, request, hl_id)
    answer(conn, item_id, body.answer, day)
    return state(conn, day, tz)


@owner_router.delete("/reading/review/{hl_id}")
def delete_answer(conn: Conn, request: Request, hl_id: reading.ReaderId) -> dict:
    """Undo: the day's last answer, when it was this highlight's (409 otherwise). It's where it was in the set again,
    not answered, and comes back as it would have."""
    item_id, day, tz = _in_today(conn, request, hl_id)
    undo(conn, item_id, day)
    return state(conn, day, tz)


@owner_router.patch("/reading/review/{hl_id}")
def patch_review(conn: Conn, hl_id: reading.ReaderId, body: PutBack) -> dict:
    """Put back: a highlight you took out of review may come again, when its interval says. Answers its document's
    highlights still out of review."""
    row = highlights.highlight_row(conn, hl_id)
    with db.write(conn):
        conn.execute("UPDATE highlight_review SET excluded = 0 WHERE item_id = ?", (row["id"],))
    return {"highlight_ids": excluded_of(conn, highlights.highlight_json(row)["document_id"])}
