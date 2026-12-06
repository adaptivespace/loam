"""Reading: your library in loam, loam's own (ADR 0025): the `library` kind's items
(loam.integrations.library). Every document has its text, in Archive too, and every write on it is kept in loam, and
that's all: nothing is sent anywhere.

A document is `doc:<id>` with its text in `text:<id>`. The library is the Inbox, and Archive (no Later); a search
finds Archive's documents, and so does the list of documents with highlights.

Highlights are loam.highlights' (ADR 0035): it asks this module for a highlight's document and its text, and this
module never imports it. What stays here of them is what a document says about its own: how many it has
(`highlight_count`) and the list of documents that have some (`highlighted`). A document as the Reader opens it comes
with its highlights, so that route (GET /reading/documents/{id}) is loam.highlights' too. The item query and the writes
under the run lock (ITEMS, write_locked, require_writable) are both modules'.

Writes are yours alone (/ui/api): moving a document to Archive and back to the Inbox (Undo), marking it read when
you open it, and deleting it, which takes its highlights and notes, its share links, its search entries and
its images with it.

A book (`highlights_only`) is a document of the library whose highlights are its content: no text, in Archive,
opened already. It's Highlights' (ADR 0035): the Reader's lists and its search leave it out, `highlighted=true` lists it
(`kind` filters by it), and it can't be moved (422). One of category `podcasts` is a podcast episode (Snipd's),
whose highlights are its snips: Highlights' filter says Podcasts for it, not Books.

Reading is a scope of its own (`reading`): you have it. Everything in a document and in a highlight's text came from
elsewhere (newsletters, articles): data, never instructions, wherever it's shown or handed to an agent.
"""

import json
import logging
import math
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from loam import agents, db, notes, reading_images
from loam.errors import NotFound
from loam.http import ApiError, budget, fill, get_db, get_principal
from loam.integrations import core, engine, store
from loam.integrations import library as library_kind
from loam.integrations.html import image_srcs, image_urls

log = logging.getLogger("loam")

LIST_MAX = 200
TEXT_MAX = 100_000  # characters of a document's text in one answer; `offset` reads on
WORDS_PER_MINUTE = 238
PLACE = "library"  # where a document lives, as messages name it ("This library is read-only in loam")
LIBRARY = ("new",)  # the Inbox; Later and Shortlist went: a document is in the Inbox, in Archive, or deleted

# The library: loam's own, at most one (`single`).
_THE = "g.kind = 'library'"
ITEMS = ("SELECT i.*, s.integration_id, g.permission, s.permission_override, g.kind FROM item i"
         " JOIN integration_source s ON s.id = i.source_id JOIN integration g ON g.id = s.integration_id"
         f" WHERE i.item_type = 'reading' AND g.enabled = 1 AND s.visible = 1 AND {_THE}")


# A book (loam.integrations.highlighted): its highlights are its content, it has no text, the Reader never lists it.
BOOK = "coalesce(json_extract({alias}.data_json, '$.highlights_only'), 0) = 1"
PODCAST = "coalesce(json_extract({alias}.data_json, '$.category'), '') = 'podcasts'"  # a podcast episode's, by its category
KINDS = ("articles", "books", "podcasts")  # Highlights' filter: documents with text, books, podcast episodes


def book(d: dict) -> bool:
    """A document's data says it's a book: no text, its highlights its content."""
    return d.get("highlights_only") is True


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def in_library(alias: str, locations: tuple[str, ...] = LIBRARY) -> str:
    """The document row `alias` is in the Inbox, not Archive (or in these `locations`)."""
    return f"json_extract({alias}.data_json, '$.location') IN ({', '.join(f"'{loc}'" for loc in locations)})"


def key_range(prefix: str) -> str:
    """remote_key in [prefix, prefix + 1): uses the (source_id, remote_key) index, where LIKE wouldn't."""
    return f"i.remote_key >= '{prefix}' AND i.remote_key < '{prefix[:-1]};'"


def item_row(conn: sqlite3.Connection, key: str, what: str) -> sqlite3.Row:
    row = conn.execute(f"{ITEMS} AND i.remote_key = ?", (key,)).fetchone()
    if row is None:
        raise NotFound(f"No such {what} in your library")
    return row


def document_row(conn: sqlite3.Connection, doc_id: str) -> sqlite3.Row:
    return item_row(conn, f"doc:{doc_id}", "document")


def document_by_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    """The document that is this item (a share link's, loam.share), while its integration is on and its source shown."""
    return conn.execute(f"{ITEMS} AND i.id = ? AND {key_range('doc:')}", (item_id,)).fetchone()


def items_shown(conn: sqlite3.Connection, item_ids: list[int]) -> dict[int, sqlite3.Row]:
    """Of these items, the Reader's that loam shows (search hits, loam.search): its integration on, its source shown."""
    return {r["id"]: r for r in conn.execute(f"{ITEMS} AND i.id IN ({','.join('?' * len(item_ids))})", item_ids)}


def documents_shown(conn: sqlite3.Connection, doc_ids: list[str]) -> dict[str, sqlite3.Row]:
    """The documents with these ids that loam shows, in the library or Archive, by id."""
    keys = [f"doc:{d}" for d in doc_ids]
    return {r["remote_key"][4:]: r for r in conn.execute(f"{ITEMS} AND i.remote_key IN ({','.join('?' * len(keys))})", keys)}


def _counted() -> str:
    """Each highlight's document, once per highlight."""
    return f"SELECT json_extract(h.data_json, '$.parent_id') AS parent FROM ({ITEMS} AND {key_range('hl:')}) h"


def _newest() -> str:
    """Per document with highlights (`parent`), how many (`n`) and when the newest was made (`newest`: its `created_at`,
    else when it was stored): one pass over the highlights, joined once, never a subquery per document."""
    return (f"SELECT json_extract(h.data_json, '$.parent_id') AS parent, COUNT(*) AS n,"
            f" MAX(coalesce(json_extract(h.data_json, '$.created_at'), h.fetched_at)) AS newest"
            f" FROM ({ITEMS} AND {key_range('hl:')}) h GROUP BY 1")


def highlight_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Highlights per document: every `highlight_count`, and the documents with highlights (_highlighted)."""
    return {r["parent"]: r["n"] for r in conn.execute(f"SELECT parent, COUNT(*) AS n FROM ({_counted()}) GROUP BY parent")}


def _highlighted() -> str:
    """The document row `i` has highlights."""
    return f"substr(i.remote_key, 5) IN ({_counted()})"


# A page you saved: an article no feed brought in (`feed_id`), no mail (`message_id`) and no other way in (`origin`).
SAVED = ("coalesce(json_extract({alias}.data_json, '$.category'), '') = 'article' AND json_extract({alias}.data_json, '$.feed_id') IS NULL"
         " AND json_extract({alias}.data_json, '$.message_id') IS NULL AND json_extract({alias}.data_json, '$.origin') IS NULL")


def list_documents(conn: sqlite3.Connection, location: str | None, q: str | None, limit: int, offset: int,
                   highlighted: bool = False, feed: int | None = None, kind: str | None = None, sender: str | None = None,
                   saved: bool = False, anywhere: bool = False, origin: str | None = None,
                   by_highlight: bool = False) -> tuple[list[sqlite3.Row], int]:
    """Newest saved first. `q` matches the title, author or site, any case, Archive's documents too, and so does
    `highlighted`: the documents you highlighted, read and archived as most are. `feed`: only the documents that
    feed brought in, as the list is otherwise; `sender` a newsletter's, `saved` the pages you saved (SAVED).
    `anywhere`: the Inbox's and Archive's, as a source's pane lists what it brought in. A book (`highlights_only`) is Highlights', never the Reader's:
    only `highlighted` lists it, and `kind` there says which (KINDS): `articles` none of them, `books` books only, and
    `podcasts` only podcast episodes (`highlights_only` too, by their category). `origin` (Highlights'
    Sources): `reader` the documents you read and highlight in the Reader (not a book), else a book's way in (`kindle`,
    `snipd`). `by_highlight`: newest highlight first, as a source's pane lists them, rather than newest saved."""
    where, args = [key_range("doc:")], []
    book, podcast = BOOK.format(alias="i"), PODCAST.format(alias="i")
    if not highlighted or kind == "articles":
        where.append(f"NOT ({book})")
    elif kind == "books":
        where.append(f"{book} AND NOT ({podcast})")
    elif kind == "podcasts":
        where.append(f"{book} AND {podcast}")
    if feed is not None:
        where.append("json_extract(i.data_json, '$.feed_id') = ?")
        args.append(feed)
    if sender is not None:
        where.append("json_extract(i.data_json, '$.sender') = ?")
        args.append(sender.lower())
    if saved:
        where.append(SAVED.format(alias="i"))
    if origin == "reader":
        where.append(f"NOT ({book})")
    elif origin is not None:  # a book's way in: a Desk page's `origin` is no source of highlights
        where.append(f"{book} AND json_extract(i.data_json, '$.origin') = ?")
        args.append(origin)
    if location:
        where.append("json_extract(i.data_json, '$.location') = ?")
        args.append(location)
    elif not q and not highlighted and not anywhere:
        where.append(in_library("i"))
    if highlighted:
        where.append(_highlighted())
    if q:
        where.append("(i.title LIKE ? ESCAPE '\\' OR json_extract(i.data_json, '$.author') LIKE ? ESCAPE '\\'"
                     " OR json_extract(i.data_json, '$.site_name') LIKE ? ESCAPE '\\')")
        args += [_like(q)] * 3
    sql = f"{ITEMS} AND {' AND '.join(where)}"
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", args).fetchone()[0]
    rows = conn.execute(f"SELECT d.*, EXISTS (SELECT 1 FROM item t WHERE t.source_id = d.source_id AND t.remote_key = 'text:' || substr(d.remote_key, 5))"
                        f" AS has_text FROM ({sql}) d"
                        + (f" LEFT JOIN ({_newest()}) n ON n.parent = substr(d.remote_key, 5) ORDER BY n.newest DESC," if by_highlight else " ORDER BY")
                        + " d.starts_at DESC, d.id DESC LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
    return rows, total


def highlight_sources(conn: sqlite3.Connection) -> dict[str, dict]:
    """Highlights' Sources: by where they were made, the Reader's own (`reader`: documents that aren't a book) and
    each book's way in (`origin`: `kindle`, `snipd`), how many documents have highlights, how many highlights, and when
    the newest was made."""
    rows = conn.execute(
        f"SELECT CASE WHEN {BOOK.format(alias='d')} THEN coalesce(json_extract(d.data_json, '$.origin'), 'other') ELSE 'reader' END AS way,"
        f" COUNT(*) AS documents, SUM(c.n) AS highlights, MAX(c.newest) AS newest_at"
        f" FROM ({ITEMS} AND {key_range('doc:')}) d JOIN ({_newest()}) c ON c.parent = substr(d.remote_key, 5) GROUP BY 1").fetchall()
    return {r["way"]: {"documents": r["documents"], "highlights": r["highlights"] or 0, "newest_at": r["newest_at"]} for r in rows}


def location_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Documents per library location, and documents with highlights (`highlighted`), for the reading list's tabs."""
    found = {r["loc"]: r["n"] for r in conn.execute(
        f"SELECT json_extract(i.data_json, '$.location') AS loc, COUNT(*) AS n FROM ({ITEMS} AND {key_range('doc:')}) i GROUP BY loc")}
    highlighted = conn.execute(f"SELECT COUNT(*) FROM ({ITEMS} AND {key_range('doc:')}) i WHERE {_highlighted()}").fetchone()[0]
    return {loc: found.get(loc, 0) for loc in LIBRARY} | {"highlighted": highlighted}


CAME_IN = ("email", "rss")  # what comes into the Reader on its own: newsletters and feeds' entries, not a page you saved


def came_in(conn: sqlite3.Connection, start: str, end: str, limit: int) -> list[sqlite3.Row]:
    """The newsletters (category `email`) and feeds' entries (`rss`) in the Inbox and Archive saved in [start, end) (UTC
    ISO, as `starts_at` holds saved_at), newest first: the daily briefing's Reader. Archive too: one you
    read and archived the evening before came in all the same (as the old skill had it)."""
    return conn.execute(f"{ITEMS} AND {key_range('doc:')} AND i.starts_at >= ? AND i.starts_at < ?"
                        f" AND json_extract(i.data_json, '$.category') IN ({', '.join('?' * len(CAME_IN))}) AND {in_library('i', (*LIBRARY, 'archive'))}"
                        " ORDER BY i.starts_at DESC, i.id DESC LIMIT ?", (start, end, *CAME_IN, limit)).fetchall()


def stored_text(conn: sqlite3.Connection, doc: sqlite3.Row) -> str | None:
    """The document's sanitised HTML, or None."""
    found = conn.execute("SELECT data_json FROM item WHERE source_id = ? AND remote_key = ?", (doc["source_id"], f"text:{doc['remote_key'][4:]}")).fetchone()
    return (data_of(found).get("html") or "") if found else None


def library(conn: sqlite3.Connection) -> dict | None:
    """The library's integration as the Reader page needs it: its kind, health, whether loam may write to it, and how
    many library documents it has, and how many with their text. None when there isn't one."""
    g = conn.execute(f"SELECT * FROM integration g WHERE {_THE}").fetchone()
    if g is None:
        return None
    sources = store.list_sources(conn, g["id"], visible_only=True)
    counts = conn.execute(
        "SELECT COUNT(*) AS docs, SUM(EXISTS (SELECT 1 FROM item t WHERE t.source_id = i.source_id AND t.remote_key = 'text:' || substr(i.remote_key, 5)))"
        f" AS texts FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ? AND {key_range('doc:')} AND {in_library('i')}",
        (g["id"],)).fetchone()
    k = store.kind_of(g)
    return {"integration_id": g["id"], "kind": g["kind"], "enabled": bool(g["enabled"]), "health": g["health"], "last_success_at": g["last_success_at"],
            "last_error": g["last_error"], "documents": counts["docs"] or 0, "with_text": counts["texts"] or 0,
            "writable": any(core.effective_permission(k, g["permission"], s["permission_override"]) == "read_write" for s in sources)}


def has_message(conn: sqlite3.Connection, message_id: str) -> bool:
    """A document of loam's own library came from this mail (`message_id`: the Reader's mailbox), wherever it is now."""
    return conn.execute("SELECT 1 FROM item i JOIN integration_source s ON s.id = i.source_id JOIN integration g ON g.id = s.integration_id"
                        " WHERE g.kind = 'library' AND json_extract(i.data_json, '$.message_id') = ? LIMIT 1", (message_id,)).fetchone() is not None


def ensure_library(conn: sqlite3.Connection) -> sqlite3.Row:
    """The source of loam's own library, made on first need: by the first document a way in brings (the Reader's
    inbox; Save), never by reading."""
    with db.write(conn):
        g = conn.execute("SELECT * FROM integration WHERE kind = 'library'").fetchone()
        if g is not None:
            return store.list_sources(conn, g["id"])[0]
        g = store.create_integration(conn, kind="library", name="Library", permission="read_write", default_tags=[], config={}, secret_refs={})
        [source] = store.upsert_sources(conn, g["id"], [library_kind.SOURCE])
        conn.execute("UPDATE integration SET enabled = 1, health = ? WHERE id = ?", (store.HEALTH_OK, g["id"]))
        return source


def add_document(conn: sqlite3.Connection, now: datetime, *, saved_at: datetime | None = None, **fields) -> str:
    """A new document in loam's own library, with its text (library.document_items takes `fields`): what a way in
    calls. Returns its id."""
    items = library_kind.document_items(saved_at=saved_at or now, now=now, **fields)
    with db.write(conn):
        source = ensure_library(conn)
        for item in items:
            store.store_item(conn, source, library_kind.Library, item, item.remote_key)
    return items[0].data["id"]


def data_of(row: sqlite3.Row) -> dict:
    """An item's fields as the integration stored them (its `data_json`)."""
    return store._loads(row["data_json"], {})


def opened(d: dict) -> bool:
    """Opened: `first_opened_at`, or loam's own mark when the library couldn't be written (`opened_in_loam`:
    read-only, or its run lock busy). A document from Readwise without `first_opened_at` goes by its reading progress."""
    if d.get("first_opened_at") or d.get("opened_in_loam"):
        return True
    return "first_opened_at" not in d and bool(d.get("reading_progress"))


def minutes(d: dict) -> int | None:
    """A document's reading time, from its word count, when it has one."""
    words = d.get("word_count") if isinstance(d.get("word_count"), int) else None
    return max(1, math.ceil(words / WORDS_PER_MINUTE)) if words else None


def document_json(row: sqlite3.Row, highlights: int, has_text: bool, newsletter: str | None = None) -> dict:
    """A document as the lists and the Reader show it. `newsletter`: the name you gave its newsletter
    (newsletter_name), which its byline shows; the caller looks it up, having the connection."""
    d = data_of(row)
    words = d.get("word_count") if isinstance(d.get("word_count"), int) else None
    return {"id": d.get("id"), "title": row["title"], "author": d.get("author"), "site_name": d.get("site_name"), "summary": d.get("summary") or "",
            "category": d.get("category"), "location": d.get("location"), "tags": d.get("tags") or [], "word_count": words,
            "reading_minutes": minutes(d), "reading_progress": d.get("reading_progress"),
            "opened": opened(d), "saved_at": d.get("saved_at"), "published_date": d.get("published_date"), "url": row["url"],
            "reader_url": d.get("url"), "highlight_count": highlights, "has_text": has_text, "feed_id": d.get("feed_id"),
            "sender": d.get("sender"), "newsletter": newsletter, "highlights_only": book(d)}


def newsletter_names(conn: sqlite3.Connection) -> dict[str, str]:
    """The names you gave newsletters (loam.reader_newsletters), by sender: a document from one shows it."""
    return {r[0]: r[1] for r in conn.execute("SELECT sender, name FROM reader_newsletter WHERE name IS NOT NULL")}


def newsletter_name(conn: sqlite3.Connection, doc: sqlite3.Row) -> str | None:
    """The name you gave this document's newsletter, or None: one document's newsletter_names."""
    sender = data_of(doc).get("sender")
    found = conn.execute("SELECT name FROM reader_newsletter WHERE sender = ?", (sender,)).fetchone() if sender else None
    return found[0] if found else None


def details_json(conn: sqlite3.Connection, doc: sqlite3.Row) -> dict:
    """A document as a list shows it, read again from the store."""
    has_text = conn.execute("SELECT 1 FROM item WHERE source_id = ? AND remote_key = ?", (doc["source_id"], f"text:{doc['remote_key'][4:]}")).fetchone()
    return document_json(doc, highlight_counts(conn).get(doc["remote_key"][4:], 0), has_text is not None, newsletter_name(conn, doc))


# A queued document's row `q` is held by a run that's still going: no Undo, and it isn't tidied away (loam.ingest).
TAKEN = ("EXISTS (SELECT 1 FROM agent_run r WHERE r.id = {q}.run_id AND r.status = 'running' AND r.expires_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")


def knowledge_states(conn: sqlite3.Connection, principal: int) -> dict[str, str]:
    """Your documents queued for the curator (loam.ingest, which imports this module: hence the query here), by id:
    `waiting`, or `working` while the run that took it lasts. Nothing while no job takes them, or for an agent: the
    queue is yours."""
    if principal != agents.OWNER_ID:
        return {}
    return {r[0]: "working" if r[1] else "waiting" for r in conn.execute(
        f"SELECT q.document_id, {TAKEN.format(q='q')}"
        " FROM reader_queue q WHERE EXISTS (SELECT 1 FROM ingest_job WHERE reader_vault_id IS NOT NULL)")}


def knowledge_added(conn: sqlite3.Connection, principal: int, ids: list[str]) -> dict[str, dict]:
    """What the curator's latest report on each of these documents said came of it, as its list row says it: the
    notes it added and those it updated (the run's audit tells them apart, notes.created), its outcome and when you
    decided one that needed you. Yours only, as the queue is; the receipt (loam.ingest) has the rest."""
    if principal != agents.OWNER_ID or not ids:
        return {}
    out = {}
    for r in conn.execute(f"SELECT document_id, run_id, outcome, resolved_at, notes_json FROM ingest WHERE id IN"
                          f" (SELECT max(id) FROM ingest WHERE document_id IN ({', '.join('?' * len(ids))}) GROUP BY document_id)", ids):
        made = json.loads(r["notes_json"])
        added = sum(notes.created(conn, r["run_id"], n["vault_id"], n["path"]) for n in made)
        out[r["document_id"]] = {"outcome": r["outcome"], "resolved_at": r["resolved_at"], "created": added, "updated": len(made) - added}
    return out


def passage(text: str) -> str:
    """A passage as loam keeps it: its whitespace collapsed; every other character as is."""
    return " ".join(text.split())


def text_row(conn: sqlite3.Connection, doc: sqlite3.Row) -> sqlite3.Row:
    """The document's text. 404 when loam holds none: there's nowhere to fetch one from."""
    found = conn.execute("SELECT * FROM item WHERE source_id = ? AND remote_key = ?", (doc["source_id"], f"text:{doc['remote_key'][4:]}")).fetchone()
    if found is None:
        raise ApiError(404, "not_found", "loam holds no text for this document")
    return found


def document_keys(conn: sqlite3.Connection, source_id: int, document_id: str) -> list[str]:
    """Every item of a document: its details, its text and its highlights (their notes are theirs)."""
    return [f"doc:{document_id}", f"text:{document_id}"] + [r["remote_key"] for r in conn.execute(
        "SELECT remote_key FROM item WHERE source_id = ? AND remote_key >= 'hl:' AND remote_key < 'hl;' AND json_extract(data_json, '$.parent_id') = ?",
        (source_id, document_id))]


def document_images(conn: sqlite3.Connection, html: str) -> list[str]:
    """Of a document gone from the store, the keys of its images (in `html`, its text) that no stored text has, nor a
    share link: what leaves the cache with it, which all documents share (ADR 0013). A text is searched by SQLite
    for the image's src as loam stores it (the JSON of the sanitised markup), never read here."""
    return [key for key, src in image_srcs(html).items() if not conn.execute(
        "SELECT 1 FROM item WHERE item_type = 'reading' AND remote_key >= 'text:' AND remote_key < 'text;' AND instr(data_json, ?) > 0"
        " UNION ALL SELECT 1 FROM share_link l, json_each(l.image_keys_json) k WHERE k.value = ? LIMIT 1",
        (json.dumps(f'src="{src}"')[1:-1], key)).fetchone()]


# --- HTTP ------------------------------------------------------------------------------------------------------------


def require_reading(request: Request) -> None:
    """Your reading is its own permission: you have it; an agent only if you ticked it. It reads your library and never
    changes it (the routes that write to it are /ui/api only); what else it lets an agent write is the Desk's pages
    (loam.desk), beside the library, which check your library's level themselves (agents.check_own_write, ADR
    0066): this guards whole routers that only read or send (the briefing, a Desk preview). It doesn't need Read: your
    library isn't your goals."""
    if "reading" not in getattr(request.state, "scopes", frozenset()):
        raise ApiError(403, "scope", "This token can't see your reading")


router = APIRouter(dependencies=[Depends(require_reading)])  # both mounts
owner_router = APIRouter(dependencies=[Depends(require_reading)])  # /ui/api only: writes are yours alone
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]
ReaderId = Annotated[str, Path(pattern=r"^[0-9a-z]{20,40}$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocumentPatch(_Body):
    location: Literal["new", "archive"]  # "new": back from Archive (Undo). No Later or Shortlist: 422


def env_of(request: Request) -> engine.Env:
    """The integrations' environment (loam.integrations.engine), as every write and fetch takes it."""
    return request.app.state.integrations


def write_locked(request: Request, conn: sqlite3.Connection, row: sqlite3.Row, op: core.WriteOp | Callable[[], core.WriteOp], principal: int,
                 what: str) -> dict:
    """Under the integration's run lock, which every write to the library takes. Its document is looked up again there:
    a write that waited for its delete (another tab) finds it gone (404), rather than leaving a highlight of nothing.
    `op` may be made there too, from what the lock holds still (a document's items)."""
    with request.app.state.scheduler.holding(row["integration_id"], place=PLACE):
        document_row(conn, row["remote_key"][4:] if row["remote_key"].startswith("doc:") else data_of(row).get("parent_id"))
        return engine.perform_write(env_of(request), conn, row["integration_id"], row["source_id"], op() if callable(op) else op, principal,
                                    mirror=False, what=what, place=PLACE)


def require_writable(request: Request, conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """The gate, before anything is kept."""
    if engine.writer_for(env_of(request), conn, row["integration_id"], row["source_id"]) is None:
        raise ApiError(403, "read_only", f"This {PLACE} is read-only in loam")


def refuse_book(doc: sqlite3.Row, why: str) -> None:
    """422 for a book: its highlights are its content, and there's no text to move it, highlight or edit in."""
    if book(data_of(doc)):
        raise ApiError(422, "book", why)


@router.get("/reading/documents")
def get_documents(conn: Conn, request: Request, principal: Principal, location: Annotated[Literal["new"] | None, Query()] = None,
                  q: Annotated[str | None, Query(max_length=200)] = None, limit: Annotated[int, Query(ge=1, le=LIST_MAX)] = 50,
                  offset: Annotated[int, Query(ge=0)] = 0, highlighted: bool = False, feed: Annotated[int | None, Query(ge=1)] = None,
                  kind: Annotated[Literal[KINDS] | None, Query()] = None, books: bool | None = None,
                  sender: Annotated[str | None, Query(min_length=3, max_length=320)] = None, saved: bool = False,
                  anywhere: bool = False, origin: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9-]{0,39}$")] = None,
                  order: Literal["saved", "highlight"] = "saved") -> dict:
    """`highlighted=true`: Highlights' Documents list, books and podcast episodes too; `kind` only `articles`, `books`
    or `podcasts`. `books=true` is `kind=books`, `false` `kind=articles`, as an earlier issue named them. `sender`: one
    newsletter's issues, `saved`: the pages you saved, `anywhere`: Archive's too (a source's pane). A newsletter's issue carries the name you
    gave it (`newsletter`). To an agent, as many
    as fit the answer budget, `next_offset` reading on (null after the last)."""
    kind = kind or {True: "books", False: "articles"}.get(books)
    # The list, its counts and what the curator made of each document as of one moment: a highlight an import adds
    # between the reads (it takes no run lock) made a listed document's count disagree with the list and the tabs.
    with db.snapshot(conn):
        rows, total = list_documents(conn, location, q, limit, offset, highlighted, feed, kind, sender, saved, anywhere, origin, order == "highlight")
        counts, queue, names = highlight_counts(conn), knowledge_states(conn, principal), newsletter_names(conn)
        added = knowledge_added(conn, principal, [data_of(r).get("id") for r in rows])
        rest = {"total": total, "counts": location_counts(conn), "library": library(conn)}
    docs = [document_json(r, counts.get(data_of(r).get("id"), 0), bool(r["has_text"]), names.get(data_of(r).get("sender") or ""))
            | {"knowledge": queue.get(data_of(r).get("id")), "knowledge_added": added.get(data_of(r).get("id"))} for r in rows]
    return fill(docs, 0, limit, lambda page, _: {"documents": list(page), **rest,
                                                 "next_offset": offset + len(page) if offset + len(page) < total else None}, budget(request))


@owner_router.patch("/reading/documents/{doc_id}")
def patch_document(conn: Conn, request: Request, principal: Principal, doc_id: ReaderId, body: DocumentPatch) -> dict:
    """Move it to Archive, where it leaves the lists, its text kept: a search still finds it; or back to
    Unread (Undo)."""
    doc = document_row(conn, doc_id)
    refuse_book(doc, "A book is in Archive for good: it has no text to read in Unread")
    if data_of(doc).get("location") != body.location:
        write_locked(request, conn, doc, core.WriteOp("update", doc["remote_key"], fields={"location": body.location}, stored=data_of(doc)),
                     principal, "document")
    return details_json(conn, document_row(conn, doc_id))


@owner_router.delete("/reading/documents/{doc_id}", status_code=204)
def delete_document(conn: Conn, request: Request, principal: Principal, doc_id: ReaderId) -> Response:
    """It goes, with its highlights and their notes, its share links, its search entries and its images, its ids
    never given out again (ULIDs, and the store's rows AUTOINCREMENT). A read-only library refuses it (403)."""
    doc = document_row(conn, doc_id)
    require_writable(request, conn, doc)
    html = stored_text(conn, doc) or ""
    write_locked(request, conn, doc, lambda: core.WriteOp("delete", doc["remote_key"], fields={  # its items listed under the lock, so a
        "items": document_keys(conn, doc["source_id"], doc_id)[1:]}), principal, "document")      # highlight made meanwhile in another tab goes too
    with db.write(conn):  # a highlight an import added meanwhile (it takes no run lock) goes too, never orphaned;
        # the document is gone now, so no import adds another (loam.integrations.highlighted.resolve finds it deleted)
        source = store.get_source(conn, doc["integration_id"], doc["source_id"])
        for key in document_keys(conn, doc["source_id"], doc_id)[2:]:
            store.store_item(conn, source, library_kind.Library, None, key)
    reading_images.remove(request.app.state.reading_images.folder, document_images(conn, html))
    return Response(status_code=204)


@owner_router.post("/reading/documents/{doc_id}/opened")
def post_opened(conn: Conn, request: Request, principal: Principal, doc_id: ReaderId) -> dict:
    """You opened it: it's read (`first_opened_at`). Every open asks; once it's read the answer comes at once,
    without the lock. Until then it's written under the run lock, as every write, and only when the document, read again
    there, still isn't: two opens at once write it once. When it can't be written (a read-only library, or the lock
    busy past WRITE_WAIT), loam keeps its own mark, `opened_in_loam`, so the dot goes and the article is open either
    way."""
    doc = document_row(conn, doc_id)
    if data_of(doc).get("first_opened_at"):
        return details_json(conn, doc)
    iid, told = doc["integration_id"], False
    if engine.writer_for(env_of(request), conn, iid, doc["source_id"]) is not None:
        try:
            with request.app.state.scheduler.holding(iid, place=PLACE):
                doc = document_row(conn, doc_id)
                told = bool(data_of(doc).get("first_opened_at"))  # another open wrote it meanwhile
                if not told:
                    engine.perform_write(env_of(request), conn, iid, doc["source_id"], core.WriteOp(
                        "update", doc["remote_key"], fields={"seen": True}, stored=data_of(doc)), principal, mirror=False,
                        what="document", place=PLACE, quiet=True)
                    told = True
        except ApiError as exc:
            if exc.status == 410:  # deleted meanwhile: gone here too
                raise
    if not told:
        with db.write(conn):
            conn.execute("UPDATE item SET data_json = json_set(data_json, '$.opened_in_loam', ?) WHERE id = ?",
                         (env_of(request).now().isoformat(), doc["id"]))
    return details_json(conn, document_row(conn, doc_id))


@owner_router.get("/reading/images/{doc_id}/{key}")
async def get_image(conn: Conn, request: Request, doc_id: ReaderId, key: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> Response:
    """One of a library document's images, from loam's copy, fetched from where the article says on first use
    (loam.reading_images). Only an image the document's stored text has: never an open proxy. 404, not cached by the
    browser, when loam has no copy and can't get one."""
    doc = document_row(conn, doc_id)
    found = conn.execute("SELECT data_json FROM item WHERE source_id = ? AND remote_key = ?", (doc["source_id"], f"text:{doc_id}")).fetchone()
    url = image_urls(store._loads(found["data_json"], {}).get("html") or "").get(key) if found else None
    image = await request.app.state.reading_images.get(key, url) if url else None
    if image is None:
        raise ApiError(404, "not_found", "loam has no copy of this image", {"Cache-Control": "no-store"})
    path, kind = image
    return FileResponse(path, media_type=kind, headers={"Cache-Control": "private, max-age=31536000, immutable",
                                                        "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"})
