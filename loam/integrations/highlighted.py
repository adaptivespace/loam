"""The document-with-highlights shape (ADR 0034 §3): a document whose content is its highlights, and those
highlights, as a way in hands them over, made the library's items. Its home is the Reader's data: `doc:` and `hl:` items
of the library's source (loam.reading's `_THE`, the only source the Reader and Highlights read), marked by the way in's
keys. Ways in: Kindle's notebook, pushed by the browser extension (loam.integrations.kindle, a sync: `refresh`), and
Snipd's export (loam.integrations.snipd). Books an import brought before an earlier change removed it are the shape's too, their
keys in `reading_origin` as any way's.

- **Ids are loam's:** the book is `doc:<ULID>`, each highlight `hl:<ULID>` (library.new_id), never an outside id. The
  outside keys go in `reading_origin` (way, natural key → item key), which keeps them after the item is deleted (a
  tombstone, as reader_feed_entry): a key seen before is never brought again, whether its item is still there or you
  deleted it, and no id is made twice for it. A book may be known by more than one way (a Kindle book an import
  brought: its `book:<id>` there and `kindle` `<ASIN>`); any of them known, it's that book.
- **A book has no `text:` item:** it's in Archive, `highlights_only`, read on its highlights view and in Highlights,
  never in the Reader's lists; opened already (`first_opened_at`: no unread dot). Its highlights are in the order of
  their `location` (loam.highlights.highlights_of), which they keep, with `location_type`.
- **One book, one transaction** (`bring`): its items through store.apply_pull, as a sync stores them (the search index
  takes them by its triggers), their origins, the favorites and what the review's Not again holds.
- **Never twice:** a book known by another way already (two editions of one ASIN, a Kindle book an import brought) is
  that book. A highlight new to its way that the book has, or had, is that one (`same`): the same passage
  at the same location, or the same passage where exactly one of the two has a location (a second edition's
  highlight without one would otherwise show its passage twice), one to one: a highlight matched across that gap is
  matched by no other key of the way, in this run or a later one, and two without a location are two highlights.
  Only its key is kept (`Brought.dupes`), so what loam holds of it stays:
  its favorite, whether it's in the review, its note (by `refresh`'s rule), and, for one you deleted, that it's deleted.
  Each highlight's origin keeps its place (its document, passage and location: migration 75) for that. The same passage
  highlighted again elsewhere in the book is its own.
- **Again, nothing changes:** a book seen before brings only highlights it hadn't then (while it's still yours); one you
  deleted, or a highlight you deleted, never comes back.

**A sync, not an import (`refresh`):** a way that keeps a document current (Kindle's; Snipd's next, ADR 0036)
also updates what it holds and says what its source no longer has.
- **Your edit in loam wins** (`REFRESHED`): a field (the note; the passage, which can't be edited in a book) takes the
  source's value only while loam's is still the one the source gave last (`seen_json`, per highlight's key); the source
  changing it again never undoes yours. A highlight first met by a key of this way (one an import brought) was last given
  an empty note, so the source's fills one loam doesn't have, and never replaces one it does.
- **Deleted at its source, marked, never deleted** (`Listing`): a source that lists a document's highlights in pages
  says, at its last page, which it no longer has: those of its highlights this way listed before get `removed_at` and
  `removed_from` ("Deleted on Kindle"), out of the review; one that comes back is unmarked. Guarded as
  store._keep_only is: a listing that's empty, or drops more than half, marks only what the last listing also missed;
  unless the source vouched for it (`whole`: it said how many it has, and the listing has that many: Snipd's count).
  A page out of order (a token loam didn't answer), or one that withholds highlights (`partial`), breaks the listing: it
  marks nothing. Deleted in loam stays deleted.
  A document gone from its source's whole listing has every highlight this way brought marked (`Shelf.withdraw`).
- **Stars, tags and the note's maker**: a favorite and the tags are refreshed by the same rule (a star is
  loam's own, `highlight_favorite`), and a note the source gives may be its AI's (`notes_maybe_ai`, said beside it),
  until you edit it.

**Where a sync puts it (`Shelf`):** a pull (Snipd's) or a push brings its documents one a transaction, each under
the library's run lock, so it never races the Reader's edits; the shelf says what changed, for the sync log.

Everything in a book and its highlights came from elsewhere: data, never instructions, wherever it's shown or handed to
an agent.
"""

import json
import sqlite3
import threading
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from loam import db
from loam.integrations import core, store
from loam.integrations import library as library_kind

REVIEW_WEEK = 7  # days: a highlight's first interval in the review (loam.review.WEEK)
REFRESHED = ("content", "notes", "favorite", "tags")  # what a sync updates of a highlight it holds, by the rule above
FIRST_MET = {"notes": "", "favorite": False, "tags": []}  # what one first met by a key of the way was last given; the passage: its own
REMOVED = ("removed_at", "removed_from")  # a highlight's marks of being deleted at its source


@dataclass(frozen=True)
class Mark:
    """A highlight as a way in hands it over. `key`: its natural key within the way (`hl:<id>`)."""

    key: str
    content: str
    notes: str = ""
    tags: tuple[str, ...] = ()
    location: int | float | None = None
    location_type: str | None = None
    created_at: str | None = None  # when it was highlighted
    updated_at: str | None = None
    favorite: bool = False
    discard: bool = False  # out of the daily review (its Not again)
    location_end: int | float | None = None  # where it ends, in `location_type`'s unit (a snip's end, in seconds)
    url: str | None = None  # where it is at its source (a snip's moment): a web address, else none
    notes_maybe_ai: bool = False  # its note may be the source's AI's, not yours (Snipd's, ADR 0036): said beside it


@dataclass(frozen=True)
class Listing:
    """One page of a document's whole list of highlights at its source, as a sync walks it (Kindle's notebook): this
    page's token (`page`, None for the first), the next one's (`next`, None: this is the last), where the listing
    starts (`start`: answered again for a later page of a document loam doesn't have), the source's name, as a
    highlight it no longer lists says ("Deleted on Kindle"), and the next page's address (`after`): answered unless the
    document is one you deleted, whose pages aren't walked."""

    page: str | None
    next: str | None
    start: str
    name: str
    after: str | None = None
    whole: bool = False  # the source said how many it has, and this listing has that many (Snipd's count): no guard
    # staff-engineer: a page that withholds some of its highlights (Kindle's export limit) breaks its listing, so the
    # book marks nothing deleted: one Amazon hides isn't one you deleted. The ceiling: a book past its export limit
    # never gets "Deleted on Kindle". The upgrade path: exempt only the stored highlights at the withheld rows' places.
    partial: bool = False


@dataclass(frozen=True)
class Book:
    """A document whose content is its highlights. `way` and `key` name it (`kindle`, its ASIN); `also`, the other
    (way, key) it's known by. `origin`: where its highlights were made (its source's name for that).
    `listing`: the page of its source's listing these highlights are (a sync's)."""

    way: str
    key: str
    title: str
    marks: tuple[Mark, ...]
    author: str | None = None
    category: str = "books"
    origin: str | None = None
    asin: str | None = None
    cover_url: str | None = None
    source_url: str | None = None
    tags: tuple[str, ...] = ()
    also: tuple[tuple[str, str], ...] = ()
    listing: Listing | None = None
    published: str | None = None  # when it came out (an episode's publish date, ISO)

    @property
    def keys(self) -> tuple[tuple[str, str], ...]:
        return ((self.way, self.key), *self.also)


@dataclass(frozen=True)
class Held:
    """A highlight a document has, or had (you deleted it), as matching sees it: its passage (`passage`) and location,
    and its item's key; '' for one brought in this same run, `mark` its key in the way."""

    passage: str
    location: int | float | None
    key: str
    mark: str | None = None
    claimed: bool = False  # matched across a gap by a key of the incoming way already (`held`)


@dataclass
class Brought:
    """What became of one book: `new` (brought), `more` (here already; highlights it hadn't brought), `here` (here,
    nothing new), `deleted` (you deleted it: never again), `empty` (no highlights to bring) or `unknown` (a later page of
    its listing, and loam hasn't the book: its listing starts again, at `Listing.start`)."""

    state: str
    document: str | None = None  # its id
    highlights: int = 0  # brought now
    favorites: int = 0
    discarded: int = 0
    marks: list[Mark] = field(default_factory=list)  # the highlights to bring (`resolve`)
    # Highlights new to their way that the book has, or had, already (`same`): never a second copy; each key learns the
    # highlight that is it, so it isn't asked about again.
    dupes: list[tuple[Mark, Held]] = field(default_factory=list)
    updated: int = 0  # a sync's (`refresh`): highlights it held that took the source's change
    removed: int = 0  # marked deleted at the source now
    restored: int = 0  # unmarked: listed again


def passage(text: str) -> str:
    """A passage as two are compared: its whitespace collapsed."""
    return " ".join(text.split())


def known(conn: sqlite3.Connection, keys: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Of these (way, natural key), those seen before, each with its item's key, whether the item is still there or not."""
    out = {}
    for way, key in keys:
        row = conn.execute("SELECT item_key FROM reading_origin WHERE way = ? AND natural_key = ?", (way, key)).fetchone()
        if row:
            out[(way, key)] = row[0]
    return out


def _exists(conn: sqlite3.Connection, source: sqlite3.Row, item_key: str) -> bool:
    return conn.execute("SELECT 1 FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], item_key)).fetchone() is not None


def same(a: Held, content: str, location: int | float | None) -> str | None:
    """How `a` is this highlight: `place`, the same passage at the same location; `gap`, the same passage where exactly
    one of the two has a location (a second edition's, an import's without one), while `a` isn't matched across a gap by
    this way already (`claimed`); else None. Two without a location are never the same: a passage highlighted twice."""
    if a.passage != passage(content):
        return None
    if a.location is not None and location is not None:
        return "place" if a.location == location else None
    if a.location is None and location is None:
        return None
    return None if a.claimed else "gap"


def held(conn: sqlite3.Connection, source: sqlite3.Row, doc_id: str, way: str | None = None) -> list[Held]:
    """A document's highlights as matching sees them: those it has, in the order they were stored, then those you
    deleted, by the place their first origin keeps (migration 75). `claimed`: one a key of `way` was matched to across a
    gap already (its location there, or not, where the highlight's is the other way), so no other key of that way can
    be: a match across a gap is one to one, across pages and pushes too."""
    live = [(r[0], passage(r[1] or ""), r[2]) for r in conn.execute(
        "SELECT remote_key, json_extract(data_json, '$.content'), json_extract(data_json, '$.location') FROM item"
        " WHERE source_id = ? AND remote_key >= 'hl:' AND remote_key < 'hl;' AND json_extract(data_json, '$.parent_id') = ? ORDER BY id",
        (source["id"], doc_id))]
    origins = conn.execute("SELECT item_key, way, passage, location FROM reading_origin WHERE source_id = ? AND document = ?"
                           " AND item_key >= 'hl:' AND item_key < 'hl;' ORDER BY at, natural_key", (source["id"], f"doc:{doc_id}")).fetchall()
    here = {k for k, _, _ in live}
    first: dict[str, tuple[str, int | float | None]] = {}  # a deleted one's place: the origin that brought it
    for r in origins:
        if r["item_key"] not in here and r["passage"] is not None:
            first.setdefault(r["item_key"], (passage(r["passage"]), r["location"]))
    places = [*live, *((k, p, at) for k, (p, at) in first.items())]
    where = {k: at for k, _, at in places}
    claimed = {r["item_key"] for r in origins if way is not None and r["way"] == way and r["item_key"] in where
               and (r["location"] is None) != (where[r["item_key"]] is None)}
    return [Held(p, at, k, claimed=k in claimed) for k, p, at in places]


def copies(marks: list[Mark], have: list[Held]) -> tuple[list[Mark], list[tuple[Mark, Held]]]:
    """Of these highlights, (those to bring, those the book has or had already, each with the one that is it). One
    brought here is matched by those after it, as a `Held` with its `mark`. A match across a gap takes its `Held` out
    of the running: one to one."""
    out, dupes, have = [], [], list(have)
    for m in marks:
        match, how = next(((h, how) for h in have if (how := same(h, m.content, m.location))), (None, None))
        if match is not None:
            dupes.append((m, match))
            if how == "gap":
                have.remove(match)
        else:
            out.append(m)
            have.append(Held(passage(m.content), m.location, "", m.key))
    return out, dupes


def resolve(conn: sqlite3.Connection, source: sqlite3.Row | None, book: Book) -> Brought:
    """What bringing the book would do, changing nothing: its state, its id when it's here, the highlights to bring and
    those it has, or had, already. `source` None: there's no library yet, so nothing is known."""
    found = known(conn, book.keys) if source is not None else {}
    fresh = list({m.key: m for m in book.marks if source is None or not known(conn, [(book.way, m.key)])}.values())  # a key twice: once
    if not found:
        if book.listing is not None and book.listing.page is not None:
            return Brought("unknown")
        marks, dupes = copies(fresh, [])
        # A listing's first page with a next one is brought even without a highlight loam keeps (only notes there), so
        # its next page finds the book: otherwise each would answer the other, forever.
        walked = book.listing is not None and book.listing.next is not None
        return Brought("new" if marks or walked else "empty", marks=marks, dupes=dupes)
    doc_key = found.get((book.way, book.key)) or next(iter(found.values()))
    if not _exists(conn, source, doc_key):
        return Brought("deleted", doc_key[4:])
    marks, dupes = copies(fresh, held(conn, source, doc_key[4:], book.way))
    return Brought("more" if marks else "here", doc_key[4:], marks=marks, dupes=dupes)


def _document(book: Book, doc_id: str, now: datetime) -> core.Item:
    saved = max((m.created_at for m in book.marks if m.created_at), default=None) or now.isoformat()
    return library_kind.document(
        {"id": doc_id, "title": book.title or "Untitled", "author": book.author, "category": book.category, "location": "archive",
         "tags": list(book.tags), "first_opened_at": now.isoformat(), "saved_at": saved, "source_url": library_kind.web(book.source_url),
         "published_date": book.published, "updated_at": now.isoformat()},
        highlights_only=True, origin=book.origin, asin=book.asin, cover_url=library_kind.web(book.cover_url))


def _highlight(m: Mark, hl_id: str, doc_id: str, now: datetime) -> core.Item:
    return library_kind.highlight({"id": hl_id, "parent_id": doc_id, "content": m.content, "notes": m.notes, "tags": list(m.tags),
                                   "location": m.location, "location_type": m.location_type, "location_end": m.location_end,
                                   "url": library_kind.web(m.url), "notes_maybe_ai": _maybe_ai(m),
                                   "created_at": m.created_at or now.isoformat(), "updated_at": m.updated_at or m.created_at or now.isoformat()})


def _maybe_ai(m: Mark) -> bool | None:
    return True if m.notes_maybe_ai and m.notes else None


def _value(f: str, v):
    """A field of REFRESHED as two are compared: a passage or a note by its words, a star as yes or no, tags as a set."""
    if f == "favorite":
        return bool(v)
    if f == "tags":
        return library_kind._tags(list(v or ()))
    return passage(v or "")


def _seen(m: Mark) -> str:
    return json.dumps({f: _value(f, getattr(m, f)) if f == "tags" else getattr(m, f) for f in REFRESHED}, sort_keys=True)


def bring(conn: sqlite3.Connection, source: sqlite3.Row, book: Book, now: datetime, today: date, refresh: bool = False) -> Brought:
    """The book into the library's source (`source`), in one transaction: what `resolve` says is new, each with a new
    ULID; its outside keys kept, one the book has or had already only as its key; a favorite starred (at `now`), a
    discarded one out of review (Not again, from `today`, a date in loam's timezone). `refresh`: a sync's, which also
    updates what the book holds and marks what its listing no longer has (the module's doc); an import's never does.

    staff-engineer: an import takes no run lock (it may run in another process); a push holds the
    library's (loam.integrations.push). A document deleted meanwhile is safe: its delete sweeps the highlights by their
    document after its own transaction (loam.reading.delete_document), and once it's gone `resolve` finds it deleted."""
    at = store.now_iso(now)
    with db.write(conn):
        out = resolve(conn, source, book)
        if out.state in ("deleted", "empty", "unknown"):
            return out
        items: list[core.Item] = []
        origins: list[tuple[str, str, str, str | None, Mark | None]] = []  # way, key, item key, document, the highlight
        if out.state == "new":
            out.document = library_kind.new_id()
            items.append(_document(book, out.document, now))
        doc_key = f"doc:{out.document}"
        # Its keys not seen yet: all of a new book's; one here already by another way (its ASIN) learns this one's
        origins += [(way, key, doc_key, None, None) for way, key in book.keys if not known(conn, [(way, key)])]
        made: dict[str, str] = {}  # a highlight's key in the way: its new item's
        for m in out.marks:
            item = _highlight(m, library_kind.new_id(), out.document, now)
            items.append(item)
            made[m.key] = item.remote_key
            origins.append((book.way, m.key, item.remote_key, doc_key, m))
        origins += [(book.way, m.key, h.key or made[h.mark], doc_key, m) for m, h in out.dupes]
        if items:
            store.apply_pull(conn, source, library_kind.Library, core.PullResult(items=items), at)
        conn.executemany("INSERT INTO reading_origin (source_id, way, natural_key, item_key, at, document, passage, location, seen_json)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         [(source["id"], way, key, item_key, at, document, m.content if m else None, m.location if m else None,
                           _seen(m) if m and refresh and item_key in made.values() else None)
                          for way, key, item_key, document, m in origins])
        ids = {r["remote_key"]: r["id"] for r in conn.execute(
            f"SELECT id, remote_key FROM item WHERE source_id = ? AND remote_key IN ({','.join('?' * len(made))})",
            (source["id"], *made.values()))} if made else {}
        for m in out.marks:
            if m.favorite:
                conn.execute("INSERT OR IGNORE INTO highlight_favorite (item_id, created_at) VALUES (?, ?)", (ids[made[m.key]], at))
                out.favorites += 1
            if m.discard:
                conn.execute("INSERT OR IGNORE INTO highlight_review (item_id, due, interval_days, reviewed_on, times, excluded)"
                             " VALUES (?, ?, ?, ?, 0, 1)", (ids[made[m.key]], (today + timedelta(days=REVIEW_WEEK)).isoformat(), REVIEW_WEEK, today.isoformat()))
                out.discarded += 1
        out.highlights = len(made)
        if refresh:
            out.updated, out.restored = _refresh(conn, source, book, set(made), at)
            if book.listing is not None:
                out.removed = _listed(conn, source, book, doc_key, at)
    return out


def _data(conn: sqlite3.Connection, source: sqlite3.Row, item_key: str) -> dict | None:
    row = conn.execute("SELECT data_json FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], item_key)).fetchone()
    return json.loads(row[0]) if row else None


def _store(conn: sqlite3.Connection, source: sqlite3.Row, data: dict, at: str) -> None:
    """A highlight it holds, changed: rebuilt as the library keeps one (library.highlight), last changed now."""
    store.apply_pull(conn, source, library_kind.Library, core.PullResult(items=[library_kind.highlight(data | {"updated_at": at})]), at)


def _refresh(conn: sqlite3.Connection, source: sqlite3.Row, book: Book, made: set[str], at: str) -> tuple[int, int]:
    """The book's highlights it held already, as its source has them now: each field of REFRESHED by the rule (your
    edit wins), one marked deleted at its source unmarked, and what the source gave remembered. (updated, restored).
    A star is loam's own (`highlight_favorite`); a note the source changes says again whether it may be its AI's."""
    updated = restored = 0
    for m in {m.key: m for m in book.marks}.values():
        if m.key in made:
            continue
        row = conn.execute("SELECT item_key, seen_json FROM reading_origin WHERE way = ? AND natural_key = ?", (book.way, m.key)).fetchone()
        item = row and conn.execute("SELECT id, data_json FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], row["item_key"])).fetchone()
        if not item:  # you deleted it: it stays deleted
            continue
        data = json.loads(item["data_json"])
        ours = {"content": data.get("content"), "notes": data.get("notes"), "tags": data.get("tags"),
                "favorite": conn.execute("SELECT 1 FROM highlight_favorite WHERE item_id = ?", (item["id"],)).fetchone() is not None}
        seen = json.loads(row["seen_json"]) if row["seen_json"] else {}
        changes = {}
        for f in REFRESHED:
            theirs, mine = _value(f, getattr(m, f)), _value(f, ours[f])
            last = _value(f, seen[f] if f in seen else FIRST_MET.get(f, ours[f]))  # first met: FIRST_MET, and the passage it has
            if theirs != last and mine == last:
                changes[f] = getattr(m, f)
        if "favorite" in changes:  # loam's own table, as the star in Highlights keeps it
            if changes.pop("favorite"):
                conn.execute("INSERT OR IGNORE INTO highlight_favorite (item_id, created_at) VALUES (?, ?)", (item["id"], at))
            else:
                conn.execute("DELETE FROM highlight_favorite WHERE item_id = ?", (item["id"],))
            updated += not changes
        if "tags" in changes:
            changes["tags"] = list(changes["tags"])
        if "notes" in changes:
            changes["notes_maybe_ai"] = _maybe_ai(m)
        back = any(data.get(k) for k in REMOVED)
        if changes or back:
            _store(conn, source, {k: v for k, v in data.items() if k not in REMOVED} | changes, at)
            updated += bool(changes)
            restored += back
        if row["seen_json"] != _seen(m):
            conn.execute("UPDATE reading_origin SET seen_json = ? WHERE way = ? AND natural_key = ?", (_seen(m), book.way, m.key))
    return updated, restored


def _listed(conn: sqlite3.Connection, source: sqlite3.Row, book: Book, doc_key: str, at: str) -> int:
    """This page of the book's listing (`Book.listing`) taken in; at its last page, its highlights this way listed
    before and not now are marked deleted at the source, behind the guard (the module's doc). Returns how many."""
    listing = book.listing
    row = conn.execute("SELECT * FROM reading_listing WHERE way = ? AND natural_key = ?", (book.way, book.key)).fetchone()
    keys = [m.key for m in book.marks]
    if listing.page is None:
        listed, broken = keys, listing.partial
    else:
        broken = listing.partial or row is None or row["expect"] != listing.page or bool(row["broken"])
        listed = ([] if broken else json.loads(row["listed_json"])) + keys
    missed = set(json.loads(row["missed_json"])) if row and row["missed_json"] else set()
    marked = 0
    if listing.next is None and not broken:
        items = set(known(conn, [(book.way, k) for k in listed]).values())
        stored = {r[0] for r in conn.execute(
            "SELECT DISTINCT o.item_key FROM reading_origin o JOIN item i ON i.source_id = o.source_id AND i.remote_key = o.item_key"
            " WHERE o.source_id = ? AND o.way = ? AND o.document = ? AND o.item_key >= 'hl:' AND o.item_key < 'hl;'"
            " AND json_extract(i.data_json, '$.removed_at') IS NULL", (source["id"], book.way, doc_key))}
        missing = stored - items
        if not listing.whole and stored and (not listed or len(missing) > len(stored) / 2) and not missing <= missed:
            gone, missed = missing & missed, missing  # only what the last listing also missed; the rest waits for the next
        else:
            gone, missed = missing, set()
        for item_key in sorted(gone):
            _store(conn, source, _data(conn, source, item_key) | {"removed_at": at, "removed_from": listing.name}, at)
        marked = len(gone)
    state = (None, 0, "[]") if listing.next is None else (listing.next, int(broken), json.dumps(listed))
    state += (json.dumps(sorted(missed)) if missed else None,)
    if row is None or (row["expect"], row["broken"], row["listed_json"], row["missed_json"]) != state:
        conn.execute("INSERT INTO reading_listing (source_id, way, natural_key, expect, broken, listed_json, missed_json, at)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (way, natural_key) DO UPDATE SET source_id = excluded.source_id,"
                     " expect = excluded.expect, broken = excluded.broken, listed_json = excluded.listed_json, missed_json = excluded.missed_json,"
                     " at = excluded.at", (source["id"], book.way, book.key, *state, at))
    return marked


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


@dataclass
class Shelf:
    """Where a sync that keeps documents current puts them: a pull's (Snipd's, through `Ctx.shelf`) and a push's
    (loam.integrations.push). The library's source, one document a transaction (`bring`, a sync's `refresh`), each
    under the library's run lock (`hold`), so it never races the Reader's edits. What it did is the sync log's: its
    `counts`, and a line for each document that changed (`said`). A run cut short (`cancelled`) brings nothing more."""

    conn: sqlite3.Connection
    source: sqlite3.Row  # the library's
    hold: Callable[[], AbstractContextManager]
    now: datetime
    today: date  # in loam's timezone
    cancelled: threading.Event | None = None
    counts: dict = field(default_factory=lambda: {"added": 0, "updated": 0, "deleted": 0, "unchanged": 0})
    said: list[str] = field(default_factory=list)

    def _go(self) -> None:
        if self.cancelled is not None and self.cancelled.is_set():
            raise core.RetryableError("the run was cut short; the rest comes next run")

    def bring(self, book: Book) -> Brought:
        self._go()
        with self.hold():
            done = bring(self.conn, self.source, book, self.now, self.today, refresh=True)
        where = f" on {book.listing.name}" if book.listing else ""
        news = [_plural(done.highlights, "highlight") + " added"] * bool(done.highlights) + [f"{done.updated:,} updated"] * bool(done.updated) \
            + [f"{done.removed:,} marked deleted{where}"] * bool(done.removed) + [f"{done.restored:,} back"] * bool(done.restored)
        if done.state == "new" or news:
            self.said.append(f"“{book.title or self._title(done.document)}”" + (" (new)" if done.state == "new" else "")
                             + (f": {', '.join(news)}" if news else ""))
        self.counts["added"] += done.highlights + (done.state == "new")
        self.counts["updated"] += done.updated + done.restored
        self.counts["deleted"] += done.removed
        return done

    def withdraw(self, way: str, key: str, name: str) -> int:
        """The document known by (way, key) is gone from its source's whole listing: every highlight this way brought to
        it is marked deleted there (`name`), never deleted. Nothing for one loam hasn't, or one you deleted. How many."""
        self._go()
        at = store.now_iso(self.now)
        with self.hold(), db.write(self.conn):
            doc_key = known(self.conn, [(way, key)]).get((way, key))
            if doc_key is None or not _exists(self.conn, self.source, doc_key):
                return 0
            keys = [r[0] for r in self.conn.execute(
                "SELECT DISTINCT o.item_key FROM reading_origin o JOIN item i ON i.source_id = o.source_id AND i.remote_key = o.item_key"
                " WHERE o.source_id = ? AND o.way = ? AND o.document = ? AND o.item_key >= 'hl:' AND o.item_key < 'hl;'"
                " AND json_extract(i.data_json, '$.removed_at') IS NULL ORDER BY o.item_key", (self.source["id"], way, doc_key))]
            for item_key in keys:
                _store(self.conn, self.source, _data(self.conn, self.source, item_key) | {"removed_at": at, "removed_from": name}, at)
        if keys:
            self.said.append(f"“{self._title(doc_key[4:])}”: gone from {name}, {_plural(len(keys), 'highlight')} marked deleted there")
            self.counts["deleted"] += len(keys)
        return len(keys)

    def _title(self, doc_id: str | None) -> str:
        row = self.conn.execute("SELECT title FROM item WHERE source_id = ? AND remote_key = ?", (self.source["id"], f"doc:{doc_id}")).fetchone()
        return row[0] if row else "Untitled"
