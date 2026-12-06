"""A library as an instance that detached its Reader library holds it, for the tests of the Reader, Highlights,
share links, search and the briefing: loam's own `library`, its items under Reader's ids and with Reader's fields, as
the detach's change of kind left them. Nothing syncs it; it's how the owner's documents and highlights look,
read through the `library` kind alone.

`lib` (a fixture) makes it: three documents in the Inbox (one an `email`, the newsletter; one from Reader's Later,
moved to the Inbox by an earlier issue), one in Archive, every one with its text (the detach brought Archive's too), and a highlight
on the first and on the archived one. `bring_books` adds the books the one-off import brought (a one-off step, from
an earlier version): each a document of its highlights, known in `reading_origin` by the import's keys (WAY) and, with an ASIN, by
Kindle's, which is how Kindle's push finds them (loam.integrations.kindle)."""

from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from loam import db, reading
from loam.integrations import highlighted, library, store
from loam.integrations.highlighted import Book, Mark

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)  # tests/test_integrations.py's clock
R = "/ui/api/reading"
SLOW, NEWS, LATE, ARCH = (f"01k{p}{n:018d}" for p, n in (("slow", 1), ("news", 2), ("late", 3), ("arch", 4)))
HL, HL_ARCH = "01khigh000000000000000006", "01khigh000000000000000007"

ARTICLE = ('<h1>Slow reading</h1><p style="color:red" onclick="steal()">The first rule is to choose. You cannot read everything'
           ' slowly, and you should not try.</p><p>Most of what arrives deserves a glance and a <em>decision</em>: keep it,'
           ' or let it go. “Curly quotes” stay curly.</p><img src="https://track.example/o.gif" width="1" height="1"><script>alert(1)</script>'
           '<figure><img src="https://img.example/photo.png?w=600&amp;q=80" alt="A shelf of books" width="600" height="400" class="x"'
           ' style="width:600px"><figcaption>Books</figcaption></figure>'
           '<p>A sentence that appears twice. A sentence that appears twice.</p>')


def _iso(when: datetime) -> str:
    return when.isoformat().replace("+00:00", "Z")


def document(doc_id: str, title: str, location: str, created: datetime, *, html: str = "", category: str = "article", **extra) -> dict:
    """A document as Reader's API gave it, which the detach kept field for field (library.document)."""
    at = _iso(created)
    return {"id": doc_id, "url": f"https://reader.example/new/read/{doc_id}", "title": title, "author": extra.get("author"),
            "category": category, "location": location, "tags": {}, "site_name": extra.get("site_name"), "word_count": extra.get("word_count", 100),
            "updated_at": at, "published_date": None, "summary": f"About {title.lower()}",
            "source_url": extra.get("source_url", f"https://example.org/{doc_id}"), "reading_progress": 0, "first_opened_at": None,
            "saved_at": at, "html_content": html}


def highlight(hl_id: str, parent: str, content: str, created: datetime, *, notes: str = "", offset: int | None = None) -> dict:
    at = _iso(created)
    return {"id": hl_id, "url": f"https://reader.example/read/{hl_id}", "parent_id": parent, "content": content, "notes": notes, "tags": {},
            "highlight_offset": offset, "created_at": at, "updated_at": at}


OLD = NOW - timedelta(days=30)
DOCUMENTS = [document(SLOW, "Slow reading is a skill", "new", OLD + timedelta(days=3), html=ARTICLE, author="Ana Example", site_name="example.org",
                      word_count=476),
             document(NEWS, "Weekly letter", "new", OLD + timedelta(days=2), category="email", html="<p>Hello from the newsletter.</p>",
                      source_url="mailto:reader-forwarded-email/abc"),
             document(LATE, "Read me later", "new", OLD + timedelta(days=1), html="<p>Later text.</p>"),
             document(ARCH, "Done with this", "archive", OLD, html="<p>Archived text.</p>")]
HIGHLIGHTS = [highlight(HL, SLOW, "The first rule is to choose.", OLD + timedelta(days=4), notes="key idea", offset=13),
              highlight(HL_ARCH, ARCH, "Archived text.", OLD + timedelta(days=4))]


def seed(conn) -> int:
    """The library, as above; returns its integration's id. Its items keep Reader's ids, as the detach kept them."""
    with db.write(conn):
        source = reading.ensure_library(conn)
        for d in DOCUMENTS:
            for item in (library.document(d), library.text(d)):
                store.store_item(conn, source, library.Library, item, item.remote_key)
        for h in HIGHLIGHTS:
            item = library.highlight(h)
            store.store_item(conn, source, library.Library, item, item.remote_key)
    return source["integration_id"]


# The way the import recorded its keys under (`book:<id>`, `hl:<id>`): the owner's data has them. No code reads it by
# name: a book is found by any key it has, Kindle's ASIN among them (loam.integrations.highlighted.resolve).
WAY = "readwise-v2"


def _mark(n: int, content: str, location: int | None, at: str, location_type: str = "location", **more) -> Mark:
    return Mark(f"hl:{n}", content, location=location, location_type=location_type, created_at=at, updated_at=at, **more)


def book(n: int, title: str, origin: str, marks: tuple[Mark, ...], asin: str | None = None, tags: tuple[str, ...] = ()) -> Book:
    return Book(WAY, f"book:{n}", title, marks, author="Mara Example", origin=origin, asin=asin, cover_url=f"https://images.example/{n}.jpg",
                tags=tags, also=(("kindle", asin),) if asin else ())


BOOKS = (book(101, "A Field Guide to Attention", "kindle", (
             _mark(1003, "Attention is the rarest form of generosity.", 2210, "2026-03-04T21:10:00Z", favorite=True),
             _mark(1001, "Start where the noise is lowest.", 120, "2026-03-04T21:20:00Z", notes="try this", tags=("practice",)),
             _mark(1002, "A quiet hour is built, not found.", 845, "2026-03-04T21:30:00Z", discard=True)), asin="B0EXAMPLE1", tags=("craft",)),
         book(102, "Notes on Gardening", "google_play_books", (
             _mark(2001, "Water in the morning.", 12, "2026-04-01T08:00:00Z", "page"),
             _mark(2002, "Mulch keeps the soil cool.", 30, "2026-04-01T08:05:00Z", "page"))),
         book(103, "Words Worth Keeping", "manual", (_mark(3001, "Write it down before it goes.", None, "2026-05-02T10:00:00Z", "order"),)))


def bring_books(conn, books: tuple[Book, ...] = BOOKS) -> None:
    """The books as the import brought them: the shape's `bring`, one transaction each, into the library."""
    source = reading.ensure_library(conn)
    for b in books:
        highlighted.bring(conn, source, b, NOW, date(2026, 10, 20))


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def lib(app, conn):
    app.state.integrations.clock = lambda: NOW
    return seed(conn)


def keys(conn) -> list[str]:
    return sorted(r["remote_key"] for r in conn.execute("SELECT remote_key FROM item"))


def at(app, when: datetime) -> None:
    app.state.integrations.clock = lambda: when
