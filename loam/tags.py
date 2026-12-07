"""Tags: #tags parsed from titles, explicit tags, pinned tags with badges. Plain functions plus the routers.

The title is the source of truth for name-sourced tags: they are recomputed on every title change, and
removing one removes its token from the title. Explicit tags live only in goal_tag. The SPA has a twin of
the parser in web/src/lib/tags.ts; both are tested against tests/tags_vectors.json.
"""

import re
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from loam import db
from loam.errors import Invalid, NotFound
from loam.http import get_db

# '#' then a letter, then letters, digits, '_' or '-'. Not after a word character, so 'C#', 'page#anchor'
# and '##' stay text; '#15' and 'step #3' are not tags because they don't start with a letter.
TOKEN = re.compile(r"(?<![\w#/&])#([^\W\d_][\w-]*)")
NAME = re.compile(r"^#?([^\W\d_][\w-]*)$")
BADGES = ("slate", "teal", "sand", "rose", "indigo", "olive")
Badge = Literal["slate", "teal", "sand", "rose", "indigo", "olive"]


def key(spelling: str) -> str:
    return spelling.lower()


def parse(title: str) -> list[str]:
    """Tag spellings in a title, first spelling per key, in order of appearance."""
    seen, out = set(), []
    for m in TOKEN.finditer(title):
        if key(m.group(1)) not in seen:
            seen.add(key(m.group(1)))
            out.append(m.group(1))
    return out


def strip_token(title: str, tag_key: str) -> str:
    """Remove every #token for `tag_key` from a title, with one adjacent space; nothing else changes."""
    out, last = [], 0
    for m in TOKEN.finditer(title):
        if key(m.group(1)) != tag_key:
            continue
        start, end = m.start(), m.end()
        if start > last and title[start - 1] in " \t":
            start -= 1
        elif end < len(title) and title[end] in " \t":
            end += 1
        out.append(title[last:start])
        last = end
    return "".join(out) + title[last:]


def pull(text: str) -> tuple[str, list[str]]:
    """Text with its #tags pulled out: the title without the tokens (spaces tidied), and the tags, one per key.
    Repeats until none is left, since removing '#a' from '#a#b' makes '#b' a token. Text that is nothing but
    tags, or has none, comes back as given. Twin of pullTags in web/src/lib/tags.ts (a row shows this title)."""
    found, title = [], text
    while names := parse(title):
        for name in names:
            if key(name) not in {key(f) for f in found}:
                found.append(name)
            title = strip_token(title, key(name))
    title = re.sub(r"[ \t]{2,}", " ", title).strip()
    return (title, found) if found and title else (text, [])


def clean(name: str) -> str:
    """Validate a tag name from the API ('work' or '#work'); returns the spelling without '#'."""
    m = NAME.match(name.strip())
    if not m:
        raise Invalid(f"invalid tag {name!r}: a tag starts with a letter, then letters, digits, _ or -")
    return m.group(1)


# --- service ---------------------------------------------------------------------------------


def ensure(conn: sqlite3.Connection, spelling: str) -> int:
    conn.execute("INSERT OR IGNORE INTO tag (key, display) VALUES (?, ?)", (key(spelling), spelling))
    return conn.execute("SELECT id FROM tag WHERE key = ?", (key(spelling),)).fetchone()["id"]


def sync_names(conn: sqlite3.Connection, goal_id: str, title: str) -> None:
    """Recompute a goal's name-sourced tags from its title. A tag that was explicit and now appears in
    the title becomes name-sourced; one that leaves the title is gone (the title is the source of truth)."""
    wanted = {key(s): s for s in parse(title)}
    rows = conn.execute(
        "SELECT gt.tag_id, gt.source, gt.spelling, t.key FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id WHERE gt.goal_id = ?",
        (goal_id,),
    ).fetchall()
    touched = set()
    for r in rows:
        if r["source"] == "name" and r["key"] not in wanted:
            conn.execute("DELETE FROM goal_tag WHERE goal_id = ? AND tag_id = ?", (goal_id, r["tag_id"]))
            touched.add(r["tag_id"])
    for spelling in wanted.values():
        tag_id = ensure(conn, spelling)
        conn.execute(
            "INSERT INTO goal_tag (goal_id, tag_id, source, spelling) VALUES (?, ?, 'name', ?)"
            " ON CONFLICT (goal_id, tag_id) DO UPDATE SET source = 'name', spelling = excluded.spelling",
            (goal_id, tag_id, spelling),
        )
        touched.add(tag_id)
    _refresh_display(conn, touched)
    drop_unused(conn)


def set_tags(conn: sqlite3.Connection, goal_id: str, title: str, names: list[str]) -> str:
    """Make a goal's tags exactly `names`. Tags in the title stay name-sourced; name tags left out are
    removed from the title (returned, possibly changed); the rest become explicit."""
    wanted = {key(s): s for s in map(clean, names)}
    for k in {key(s) for s in parse(title)} - wanted.keys():
        title = strip_token(title, k)
    in_title = {key(s) for s in parse(title)}
    for r in conn.execute(
        "SELECT gt.tag_id, t.key FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id WHERE gt.goal_id = ? AND gt.source = 'explicit'",
        (goal_id,),
    ).fetchall():
        if r["key"] not in wanted:
            conn.execute("DELETE FROM goal_tag WHERE goal_id = ? AND tag_id = ?", (goal_id, r["tag_id"]))
    for k, spelling in wanted.items():
        if k not in in_title:
            conn.execute(
                "INSERT OR IGNORE INTO goal_tag (goal_id, tag_id, source, spelling) VALUES (?, ?, 'explicit', ?)",
                (goal_id, ensure(conn, spelling), spelling),
            )
    sync_names(conn, goal_id, title)
    return title


def copy_pinned(conn: sqlite3.Connection, from_id: str, to_id: str) -> None:
    """A new subgoal takes its parent's pinned tags, as explicit tags (it can drop them later)."""
    conn.execute(
        "INSERT OR IGNORE INTO goal_tag (goal_id, tag_id, source, spelling)"
        " SELECT ?, gt.tag_id, 'explicit', t.display FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id"
        " WHERE gt.goal_id = ? AND t.pinned = 1",
        (to_id, from_id),
    )


def copy_all(conn: sqlite3.Connection, from_id: str, to_id: str) -> None:
    """Give `to_id` the same tags as `from_id` (a series segment, or an occurrence detached from one)."""
    conn.execute(
        "INSERT OR IGNORE INTO goal_tag (goal_id, tag_id, source, spelling)"
        " SELECT ?, tag_id, source, spelling FROM goal_tag WHERE goal_id = ?",
        (to_id, from_id),
    )


def for_goals(conn: sqlite3.Connection, goal_ids: list[str]) -> dict[str, list[str]]:
    """Display names per goal in one query: pinned tags first in pinned order, then the rest A–Z."""
    out: dict[str, list[str]] = {g: [] for g in goal_ids}
    for chunk in _chunks(list(out)):
        for r in conn.execute(
            "SELECT gt.goal_id, t.display FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id"
            f" WHERE gt.goal_id IN ({','.join('?' * len(chunk))})"
            " ORDER BY t.pinned DESC, CASE WHEN t.pinned THEN t.sort END, t.key",
            chunk,
        ):
            out[r["goal_id"]].append(r["display"])
    return out


def goals_with_any(conn: sqlite3.Connection, keys: list[str]) -> set[str]:
    """Ids of goals carrying any of the tag keys (the API's repeatable `tag=` filter is an OR)."""
    keys = [key(clean(k)) for k in keys]
    rows = conn.execute(
        f"SELECT gt.goal_id FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id WHERE t.key IN ({','.join('?' * len(keys))})",
        keys,
    )
    return {r["goal_id"] for r in rows}


def backfill(conn: sqlite3.Connection) -> int:
    """Index name tags for goals whose title has a #token but no name tags yet (goals written before tags
    existed). Idempotent and cheap, so it runs at every startup. Returns how many goals it touched."""
    rows = conn.execute(
        "SELECT id, title FROM goal WHERE title LIKE '%#%'"
        " AND NOT EXISTS (SELECT 1 FROM goal_tag WHERE goal_id = goal.id AND source = 'name')"
    ).fetchall()
    todo = [r for r in rows if parse(r["title"])]
    if todo:
        with db.write(conn):
            for r in todo:
                sync_names(conn, r["id"], r["title"])
    return len(todo)


def _refresh_display(conn: sqlite3.Connection, tag_ids: set[int]) -> None:
    """Display = the most common spelling across goals; a tie keeps the current display."""
    for tag_id in tag_ids:
        best = conn.execute(
            "SELECT gt.spelling FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id WHERE gt.tag_id = ?"
            " GROUP BY gt.spelling ORDER BY COUNT(*) DESC, gt.spelling = t.display DESC, gt.spelling LIMIT 1",
            (tag_id,),
        ).fetchone()
        if best:
            conn.execute("UPDATE tag SET display = ? WHERE id = ?", (best["spelling"], tag_id))


def drop_unused(conn: sqlite3.Connection) -> None:
    """Tags nothing carries any more go, unless pinned: a tag stays while a goal or a contact has it."""
    conn.execute("DELETE FROM tag WHERE pinned = 0 AND NOT EXISTS (SELECT 1 FROM goal_tag WHERE tag_id = tag.id)"
                 " AND NOT EXISTS (SELECT 1 FROM contact_tag WHERE tag_id = tag.id)")


def _chunks(items: list, size: int = 500):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def list_tags(conn: sqlite3.Connection, hide_private: bool = False) -> list[dict]:
    """Every tag, with the live goals and the contacts that carry it. `hide_private` (an agent that reads below
    `private`): a `#private` goal's tags aren't counted, and a tag only `#private` goals carry isn't listed."""
    mine = " AND g.private = 0" if hide_private else ""
    rows = conn.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM goal_tag gt JOIN goal g ON g.id = gt.goal_id"
        f"             WHERE gt.tag_id = t.id AND g.deleted_at IS NULL{mine}) AS count,"
        " (SELECT COUNT(*) FROM contact_tag ct WHERE ct.tag_id = t.id) AS contact_count FROM tag t"
        + (" WHERE t.pinned OR NOT EXISTS (SELECT 1 FROM goal_tag gt JOIN goal g ON g.id = gt.goal_id WHERE gt.tag_id = t.id AND g.private = 1)"
           " OR EXISTS (SELECT 1 FROM goal_tag gt JOIN goal g ON g.id = gt.goal_id WHERE gt.tag_id = t.id AND g.private = 0 AND g.deleted_at IS NULL)"
           " OR EXISTS (SELECT 1 FROM contact_tag ct WHERE ct.tag_id = t.id)" if hide_private else "")
        + " ORDER BY t.pinned DESC, CASE WHEN t.pinned THEN t.sort END, count DESC, t.key"
    ).fetchall()
    return [_tag_json(r) for r in rows]


def _tag_json(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "key": r["key"], "display": r["display"], "pinned": bool(r["pinned"]),
            "badge": r["badge"], "sort": r["sort"], "count": r["count"] if "count" in r.keys() else 0,
            "contact_count": r["contact_count"] if "contact_count" in r.keys() else 0}  # contacts carrying it


def _get(conn: sqlite3.Connection, tag_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM goal_tag gt JOIN goal g ON g.id = gt.goal_id"
        "             WHERE gt.tag_id = t.id AND g.deleted_at IS NULL) AS count,"
        " (SELECT COUNT(*) FROM contact_tag ct WHERE ct.tag_id = t.id) AS contact_count FROM tag t WHERE t.id = ?",
        (tag_id,),
    ).fetchone()
    if row is None:
        raise NotFound(f"Tag {tag_id} not found")
    return row


def update_tag(conn: sqlite3.Connection, tag_id: int, changes: dict) -> sqlite3.Row:
    """Pin/unpin, badge, order. Pinning appends to the end of the pinned list with the first free badge."""
    row = _get(conn, tag_id)
    fields = {k: changes[k] for k in ("badge", "sort") if k in changes}
    with db.write(conn):
        if "pinned" in changes:
            fields["pinned"] = int(changes["pinned"])
            if changes["pinned"] and not row["pinned"]:
                fields.setdefault("sort", conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM tag WHERE pinned = 1").fetchone()[0])
                used = {r["badge"] for r in conn.execute("SELECT badge FROM tag WHERE pinned = 1")}
                fields.setdefault("badge", row["badge"] or next((b for b in BADGES if b not in used), BADGES[0]))
        if fields:
            conn.execute(f"UPDATE tag SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), tag_id))
        drop_unused(conn)
    return _get(conn, tag_id) if conn.execute("SELECT 1 FROM tag WHERE id = ?", (tag_id,)).fetchone() else row


def create_tag(conn: sqlite3.Connection, name: str, pinned: bool) -> sqlite3.Row:
    """Create (or find) a tag by name, e.g. to pin #health before any goal uses it."""
    spelling = clean(name)
    with db.write(conn):
        tag_id = ensure(conn, spelling)
    return update_tag(conn, tag_id, {"pinned": True}) if pinned else _get(conn, tag_id)


# --- HTTP ------------------------------------------------------------------------------------

router = APIRouter()        # mounted wherever goals are (session now, bearer tokens in P4)
owner_router = APIRouter()  # owner-only: mounted under /ui/api, never under /api/v1
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class TagPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pinned: bool | None = None
    badge: Badge | None = None
    sort: float | None = None


class TagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=100)]
    pinned: bool = False


@router.get("/tags")
def get_tags(conn: Conn, request: Request):
    from loam import goals  # loam.goals imports this module

    hide = bool(goals.hidden(conn, getattr(request.state, "principal", 0)))
    if not hide:  # a #private goal's tags, counted and named, only where one carries any
        goals.answered(request, conn, [r[0] for r in conn.execute(
            "SELECT gt.goal_id FROM goal_tag gt JOIN goal g ON g.id = gt.goal_id WHERE g.private = 1 LIMIT 1")])
    return {"tags": list_tags(conn, hide)}


@owner_router.patch("/tags/{tag_id}")
def patch_tag(conn: Conn, tag_id: int, body: TagPatch):
    changes = body.model_dump(exclude_unset=True)
    if changes.get("pinned") is None:
        changes.pop("pinned", None)
    if "sort" in changes and changes["sort"] is None:
        raise Invalid("sort cannot be null")
    return _tag_json(update_tag(conn, tag_id, changes))


@owner_router.post("/tags", status_code=201)
def post_tag(conn: Conn, body: TagCreate):
    return _tag_json(create_tag(conn, body.name, body.pinned))
