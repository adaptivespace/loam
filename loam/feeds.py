"""Shared calendars: goals published as read-only ICS feeds.

A feed is a selection (tags, horizons) plus a level of detail, served at /feeds/<token>.ics to calendar apps.
The token is the only credential outside /ui/api and /api/v1: it resolves to one feed row and nothing else,
and the file is built from that row, never from request parameters. Owner routes manage feeds under /ui/api.
"""

import hashlib
import json
import logging
import re
import secrets
import sqlite3
import string
import unicodedata
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, Request, Response
from icalendar import Calendar, Event
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from loam import db, goals, instance, private_rules, tags
from loam.errors import Invalid, NotFound
from loam.http import get_db, get_today

log = logging.getLogger("loam")

ALPHABET = string.ascii_letters + string.digits
SECRET_LEN = 32  # ≈190 bits, as API tokens: no lockout needed
SHOWN = 4
_TOKEN = re.compile(rf"^tcal_[A-Za-z0-9]{{{SECRET_LEN}}}$")  # never the feed's name: subscribers see the URL
HORIZONS = ("day", "week", "month", "quarter", "year")  # life has no date
# staff-engineer: the feed's own window, narrower than the integrations' (−60/+400 d). A daily series is one
# VEVENT per day, and Google gives up on large, slow feeds; +180 d keeps a daily habit near 240 events.
BEFORE, AFTER = timedelta(days=60), timedelta(days=180)
DEFAULT_MINUTES = 30  # a timed goal without an end lasts this long, as in Day focus
UA_MAX = 200
FETCH_NOTE_EVERY = timedelta(minutes=5)  # a poll records itself at most this often: no write lock per request


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _mint() -> str:
    return "tcal_" + "".join(secrets.choice(ALPHABET) for _ in range(SECRET_LEN))


def _prefix(token: str) -> str:
    return token[: len("tcal_") + SHOWN]


# --- service ---------------------------------------------------------------------------------


def _get(conn: sqlite3.Connection, feed_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM feed WHERE id = ?", (feed_id,)).fetchone()
    if row is None:
        raise NotFound("No such shared calendar")
    return row


def list_feeds(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM feed ORDER BY created_at, id").fetchall()


def _check(fields: dict) -> dict:
    """Normalise a feed's selection. A feed shares only what was chosen: tags, or All goals said out loud."""
    if "tags" in fields:
        fields["tags"] = sorted({tags.key(tags.clean(t)) for t in fields["tags"]})
    if not fields.get("all_goals") and not fields.get("tags"):
        raise Invalid("Pick at least one tag, or turn on All goals")
    if "horizons" in fields:
        fields["horizons"] = [h for h in HORIZONS if h in set(fields["horizons"])]
        if not fields["horizons"]:
            raise Invalid("Pick at least one horizon")
    return fields


def _columns(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if k == "tags":
            out["tags_json"] = json.dumps(v)
        elif k == "horizons":
            out["horizons_json"] = json.dumps(v)
        elif k in ("all_goals", "include_done", "include_linked"):
            out[k] = int(v)
        else:
            out[k] = v
    return out


def create(conn: sqlite3.Connection, fernet, fields: dict) -> sqlite3.Row:
    fields = _check({"horizons": ["day"], **fields})
    token = _mint()
    # staff-engineer: the TOTP key's Fernet is reused on purpose: one bootstrap secret, and what it guards here
    # (a live URL to goals the database already holds) is no more sensitive than the TOTP secret.
    values = _columns(fields) | {"prefix": _prefix(token), "token_hash": _sha256(token),
                                 "token_enc": fernet.encrypt(token.encode()).decode(), "created_at": _iso(_now())}
    with db.write(conn):
        feed_id = conn.execute(f"INSERT INTO feed ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                               tuple(values.values())).lastrowid
    log.info("Shared calendar created (prefix=%s)", values["prefix"])
    return _get(conn, feed_id)


def update(conn: sqlite3.Connection, feed_id: int, changes: dict) -> sqlite3.Row:
    row = _get(conn, feed_id)
    current = {"tags": json.loads(row["tags_json"]), "all_goals": bool(row["all_goals"])}
    fields = _check({**current, **changes})
    values = _columns({k: v for k, v in fields.items() if k in changes or k == "tags"})
    with db.write(conn):
        conn.execute(f"UPDATE feed SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), feed_id))
    log.info("Shared calendar changed (prefix=%s): %s", row["prefix"], ", ".join(sorted(changes)))  # names, never values
    return _get(conn, feed_id)


def rotate(conn: sqlite3.Connection, fernet, feed_id: int) -> sqlite3.Row:
    """A new URL for a leaked one: the old URL stops working for every subscriber at once."""
    row = _get(conn, feed_id)
    token = _mint()
    with db.write(conn):
        conn.execute("UPDATE feed SET prefix = ?, token_hash = ?, token_enc = ?, last_fetched_at = NULL, last_fetched_ua = NULL WHERE id = ?",
                     (_prefix(token), _sha256(token), fernet.encrypt(token.encode()).decode(), feed_id))
    log.info("Shared calendar rotated (prefix=%s, was %s)", _prefix(token), row["prefix"])
    return _get(conn, feed_id)


def delete(conn: sqlite3.Connection, feed_id: int) -> None:
    row = _get(conn, feed_id)
    with db.write(conn):
        conn.execute("DELETE FROM feed WHERE id = ?", (feed_id,))
    log.info("Shared calendar deleted (prefix=%s)", row["prefix"])


def by_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    if not _TOKEN.match(token):
        return None
    return conn.execute("SELECT * FROM feed WHERE token_hash = ?", (_sha256(token),)).fetchone()


def _fetched(conn: sqlite3.Connection, row: sqlite3.Row, user_agent: str | None) -> None:
    """Best effort, and at most every few minutes per user agent: a busy database must not hold up a poll."""
    ua = (user_agent or "")[:UA_MAX] or None
    last = row["last_fetched_at"]
    if last and ua == row["last_fetched_ua"] and _now() - datetime.fromisoformat(last.replace("Z", "+00:00")) < FETCH_NOTE_EVERY:
        return
    try:
        with db.write(conn):
            conn.execute("UPDATE feed SET last_fetched_at = ?, last_fetched_ua = ? WHERE id = ?",
                         (_iso(_now()), ua, row["id"]))
    except sqlite3.OperationalError as exc:
        log.warning("Shared calendar fetch not recorded (prefix=%s): %s", row["prefix"], exc)


def _path(row: sqlite3.Row, fernet) -> str | None:
    """The link, for the owner. None if LOAM_TOTP_KEY changed since: the feed still works, rotate to see a link."""
    try:
        return f"/feeds/{fernet.decrypt(row['token_enc'].encode()).decode()}.ics"
    except InvalidToken:
        return None


def to_json(row: sqlite3.Row, fernet) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "prefix": row["prefix"],
        "path": _path(row, fernet),  # owner session only
        "tags": json.loads(row["tags_json"]),
        "all_goals": bool(row["all_goals"]),
        "horizons": json.loads(row["horizons_json"]),
        "detail": row["detail"],
        "include_done": bool(row["include_done"]),
        "include_linked": bool(row["include_linked"]),
        "created_at": row["created_at"],
        "last_fetched_at": row["last_fetched_at"],
        "last_fetched_ua": row["last_fetched_ua"],
    }


# --- the calendar file -----------------------------------------------------------------------


def uid(feed: sqlite3.Row, goal_id: str, domain: str) -> str:
    """Stable for the life of the goal and across rotation, different per feed, and opaque: at busy detail it
    mustn't reveal which blocks are one series or when a goal was created (both are in a ULID). `domain`: the instance's
    (loam.instance)."""
    return f"{hashlib.sha256(f'{feed["id"]}:{goal_id}'.encode()).hexdigest()[:32]}@{domain}"


def selected(conn: sqlite3.Connection, feed: sqlite3.Row, today: date) -> list[dict]:
    """The feed's goals in its window, through the API's own window and serialiser, so moves, skips, overrides
    and series-wide tags behave as on /goals."""
    rows = goals.list_window(conn, json.loads(feed["horizons_json"]), today - BEFORE, today + AFTER)
    wanted = set(json.loads(feed["tags_json"]))
    # An undone goal planned again is stood for by its live copy; one task doesn't show twice.
    copied = {r[0] for r in conn.execute("SELECT copied_from FROM goal WHERE copied_from IS NOT NULL AND deleted_at IS NULL")}
    linked = set() if feed["include_linked"] else {r[0] for r in conn.execute("SELECT goal_id FROM item_goal_link")}
    ruled = private_rules.linked_goals(conn)  # linked to a #private event: "Busy", as a #private goal is
    out = []
    for g in goals.serialize(conn, rows, today):
        g = g | {"private": True} if g["id"] in ruled else g
        if not feed["all_goals"] and not wanted & {tags.key(t) for t in g["tags"]}:
            continue
        if g["done_date"] and not feed["include_done"]:
            continue
        if not g["done_date"] and g["id"] in copied:
            continue
        if g["id"] in linked:
            continue
        if (feed["detail"] == "busy" or g["private"]) and not (g["horizon"] == "day" and g["start_time"]):
            continue  # an all-day "Busy" says nothing about availability; a #private goal is only ever "Busy"
        out.append(g)
    return out


def _stamp(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(UTC)


def _event(feed: sqlite3.Row, g: dict, tz: ZoneInfo, domain: str) -> Event:
    ev = Event()
    ev.add("uid", uid(feed, g["id"], domain))
    detail = "busy" if g.get("private", True) else feed["detail"]  # a #private goal: "Busy", whatever the feed shows
    if detail == "busy":  # one constant stamp: per-goal edit times would group a series' blocks and date your edits
        ev.add("dtstamp", _stamp(feed["created_at"]))
    else:  # no METHOD in the file, so DTSTAMP may be the last change
        ev.add("dtstamp", _stamp(g["modified_at"]))
        ev.add("last-modified", _stamp(g["modified_at"]))
    title = "Busy" if detail == "busy" else tags.pull(g["title"])[0]
    ev.add("summary", f"✓ {title}" if g["done_date"] and detail != "busy" else title)
    day = date.fromisoformat(g["period_start"])
    if g["horizon"] == "day" and g["start_time"]:
        # UTC: nothing repeats in the file, so no VTIMEZONE is needed, and every client reads Z the same way.
        # Lengths are added in UTC: wall-clock arithmetic across a DST change gives 90-minute half hours.
        start = datetime.combine(day, time.fromisoformat(g["start_time"]), tz).astimezone(UTC)
        end = datetime.combine(day, time.fromisoformat(g["end_time"]), tz).astimezone(UTC) if g["end_time"] else None
        if end is None or end <= start:  # no end, or a wall time in the spring-forward gap
            end = start + timedelta(minutes=DEFAULT_MINUTES)
        ev.add("dtstart", start)
        ev.add("dtend", end)
    else:  # all day: the day, or the whole period; DTEND is exclusive, and it doesn't block time
        ev.add("dtstart", day)
        ev.add("dtend", date.fromisoformat(g["period_end"]) + timedelta(days=1))
        ev.add("transp", "TRANSPARENT")
    if detail == "full":
        if g["tags"]:
            ev.add("categories", g["tags"])
        if g["notes_md"] and g["notes_md"].strip():
            ev.add("description", g["notes_md"])
    return ev


def build(conn: sqlite3.Connection, feed: sqlite3.Row, today: date, timezone: str) -> bytes:
    cal = Calendar()
    cal.add("version", "2.0")
    cal.add("prodid", "-//loam//loam//EN")
    cal.add("x-wr-calname", feed["name"])
    cal.add("refresh-interval", timedelta(hours=1), parameters={"VALUE": "DURATION"})
    cal.add("x-published-ttl", "PT1H")
    tz, domain = ZoneInfo(timezone), instance.uid_domain(conn)
    for g in selected(conn, feed, today):
        cal.add_component(_event(feed, g, tz, domain))
    return cal.to_ical()


def _etag(body: bytes) -> str:
    return f'"{hashlib.sha256(body).hexdigest()[:32]}"'


def _matches(header: str | None, etag: str) -> bool:
    """If-None-Match, compared weakly: Cloudflare turns a strong ETag weak when it compresses."""
    if not header:
        return False
    return header.strip() == "*" or etag in {t.strip().removeprefix("W/") for t in header.split(",")}


def filename(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "loam-" + (re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:40].strip("-") or "calendar") + ".ics"


# --- HTTP ------------------------------------------------------------------------------------

Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Today = Annotated[date, Depends(get_today)]

# Mounted before the SPA, which would otherwise answer any unknown GET/HEAD with index.html and 200.
public_router = APIRouter()
_FEED_PATH = re.compile(r"^(tcal_[A-Za-z0-9]+)\.ics$")
CALENDAR_HEADERS = {"Cache-Control": "private, max-age=300", "X-Robots-Tag": "noindex, nofollow"}


_METHODS = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "PROPFIND", "REPORT"]  # what calendar apps send


@public_router.api_route("/feeds", methods=_METHODS, include_in_schema=False)
@public_router.api_route("/feeds/{path:path}", methods=_METHODS, include_in_schema=False)
def serve(request: Request, conn: Conn, today: Today, path: str = "") -> Response:
    """The feed for a calendar app. Anything else under /feeds/ (an unknown, rotated or deleted token, a
    missing .ics, another method) is a bare 404: no SPA, no hint, and no 401 that makes Apple ask for a password."""
    m = _FEED_PATH.match(path)
    row = by_token(conn, m.group(1)) if m and request.method in ("GET", "HEAD") else None
    if row is None:
        return Response(status_code=404)
    body = build(conn, row, today, request.app.state.settings.timezone)
    etag = _etag(body)
    _fetched(conn, row, request.headers.get("user-agent"))
    headers = CALENDAR_HEADERS | {"ETag": etag}
    if _matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    if request.method == "HEAD":
        return Response(media_type="text/calendar; charset=utf-8", headers=headers | {"Content-Length": str(len(body))})
    return Response(body, media_type="text/calendar; charset=utf-8", headers=headers)


def _printable(name: str) -> str:
    if any(unicodedata.category(c)[0] == "C" for c in name):
        raise ValueError("must not contain control or invisible characters")
    return name


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60), AfterValidator(_printable)]
Detail = Literal["full", "titles", "busy"]
Horizon = Literal["day", "week", "month", "quarter", "year"]
TagNames = Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=50)]


class FeedCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    tags: TagNames = []
    all_goals: bool = False
    horizons: Annotated[list[Horizon], Field(min_length=1)] = ["day"]
    detail: Detail = "titles"
    include_done: bool = True
    include_linked: bool = True


class FeedPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    tags: TagNames | None = None
    all_goals: bool | None = None
    horizons: Annotated[list[Horizon], Field(min_length=1)] | None = None
    detail: Detail | None = None
    include_done: bool | None = None
    include_linked: bool | None = None


owner_router = APIRouter()  # /ui/api only, behind the owner session


@owner_router.get("/feeds")
def get_feeds(conn: Conn, request: Request) -> dict:
    return {"feeds": [to_json(r, request.app.state.fernet) for r in list_feeds(conn)]}


@owner_router.post("/feeds", status_code=201)
def post_feed(conn: Conn, request: Request, body: FeedCreate) -> dict:
    return to_json(create(conn, request.app.state.fernet, body.model_dump()), request.app.state.fernet)


@owner_router.patch("/feeds/{feed_id}")
def patch_feed(conn: Conn, request: Request, feed_id: int, body: FeedPatch) -> dict:
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    return to_json(update(conn, feed_id, changes), request.app.state.fernet)


@owner_router.post("/feeds/{feed_id}/rotate")
def rotate_feed(conn: Conn, request: Request, feed_id: int) -> dict:
    return to_json(rotate(conn, request.app.state.fernet, feed_id), request.app.state.fernet)


@owner_router.delete("/feeds/{feed_id}", status_code=204)
def delete_feed(conn: Conn, feed_id: int) -> Response:
    delete(conn, feed_id)
    return Response(status_code=204)


@owner_router.get("/feeds/{feed_id}/download")
def download(conn: Conn, request: Request, today: Today, feed_id: int) -> Response:
    """The same file as an attachment, to send or import once."""
    row = _get(conn, feed_id)
    body = build(conn, row, today, request.app.state.settings.timezone)
    name = filename(row["name"])
    return Response(body, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{name}"})
