"""Highlights apart from the Reader's documents (ADR 0035): loam.highlights asks loam.reading for a highlight's
document and its text, never the other way round. The routes and their answers are the ones the Reader's tests check.
A book is Highlights' alone: listed by Documents (all, articles or books), never by the Reader's lists or its
search, though your search finds it; opened without text, its highlights in location order; no new highlight, passage
edit, move or share (422); in the review and Favorites; never taken for a saved page; its delete takes a highlight an
import added meanwhile."""

import ast
import itertools
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from loam import db, highlights, reader_save, reading
from loam.integrations import highlighted


def _imports(module) -> set[str]:
    """Every module a source file imports, by its dotted name, `from loam import x` as `loam.x`."""
    tree = ast.parse(Path(module.__file__).read_text())
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
    return found


def test_reading_never_imports_highlights():
    assert not {m for m in _imports(reading) if m == "loam.highlights" or m.startswith("loam.highlights.")}
    assert "loam.reading" in _imports(highlights)  # the direction it goes


def test_the_highlight_routes_are_highlights():
    """The highlight routes, and the document with its highlights, live in loam.highlights; the paths are
    the Reader's as they were (/reading/…)."""
    paths = {(m, r.path) for r in highlights.router.routes + highlights.owner_router.routes for m in r.methods}
    assert paths == {("GET", "/reading/documents/{doc_id}"), ("GET", "/reading/highlights"), ("POST", "/reading/documents/{doc_id}/highlights"),
                     ("PATCH", "/reading/highlights/{hl_id}"), ("DELETE", "/reading/highlights/{hl_id}"),
                     ("PUT", "/reading/highlights/{hl_id}/favorite"), ("DELETE", "/reading/highlights/{hl_id}/favorite"),
                     ("GET", "/reading/highlights/sources")}  # Highlights' Sources
    assert not {(m, r.path) for r in reading.router.routes + reading.owner_router.routes for m in r.methods} & paths


# --- a book: a document whose highlights are its content ---------------------------------------------------------

R = "/ui/api/reading"
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
TODAY = date(2026, 10, 20)
PLACED = (("Third, by its location.", 300), ("First, by its location.", 10), ("No location at all.", None), ("Second, by its location.", 25))


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def a_book(conn, title: str = "A Book of Examples", marks=PLACED, source_url: str | None = None) -> str:
    """A book as a way in brings one (loam.integrations.highlighted), its highlights stored out of their order, the
    first starred."""
    made = highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
        "test", f"book:{title}", title, tuple(highlighted.Mark(f"hl:{i}", text, location=at, location_type="location", favorite=i == 0,
                                                               created_at=f"2026-01-0{i + 1}T00:00:00Z")
                                              for i, (text, at) in enumerate(marks)),
        author="Mara Example", origin="kindle", source_url=source_url), NOW, TODAY)
    return made.document


@pytest.fixture
def article(conn, owner) -> str:
    doc = reading.add_document(conn, NOW, title="An article", html="<p>The first rule is to choose. Then read slowly.</p>")
    for passage in ("Then read slowly.", "The first rule is to choose."):
        assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": passage}).status_code == 201
    return doc


def test_by_document_lists_books_apart_and_the_readers_lists_and_search_never(owner, conn, article):
    book = a_book(conn)

    def ids(query: str) -> list[str]:
        return [d["id"] for d in owner.get(f"{R}/documents?{query}").json()["documents"]]

    assert set(ids("highlighted=true")) == {book, article}
    assert ids("highlighted=true&books=true") == [book] and ids("highlighted=true&books=false") == [article]
    assert ids("") == [article] and ids("q=Examples") == [] and ids("q=Examples&highlighted=true") == [book]
    assert owner.get(f"{R}/documents").json()["counts"] == {"new": 1, "highlighted": 2}
    found = owner.get("/ui/api/search", params={"q": "examples"}).json()["groups"]  # your search finds it
    assert book in str(found)


def test_a_book_opens_without_text_its_highlights_in_location_order_opened_and_without_reading_time(owner, conn):
    book = a_book(conn)
    d = owner.get(f"{R}/documents/{book}").json()
    assert "text_error" not in d and d["html"] is None and d["has_text"] is False
    assert (d["highlights_only"], d["location"], d["opened"], d["reading_minutes"], d["highlight_count"]) == (True, "archive", True, None, 4)
    assert [(h["content"], h["location"]) for h in d["highlights"]] == \
        [("First, by its location.", 10), ("Second, by its location.", 25), ("Third, by its location.", 300), ("No location at all.", None)]
    assert owner.get(f"{R}/documents/{book}?format=text").json()["text"] is None
    assert [h["location"] for h in owner.get(f"{R}/highlights?document_id={book}").json()["highlights"]] == [10, 25, 300, None]
    assert owner.post(f"{R}/documents/{book}/opened").json()["opened"] is True


def test_an_articles_highlights_keep_their_order_by_where_they_are_in_its_text(owner, conn, article):
    hls = owner.get(f"{R}/documents/{article}").json()["highlights"]
    assert [(h["content"], h["location"]) for h in hls] == [("The first rule is to choose.", None), ("Then read slowly.", None)]


def test_a_book_takes_no_new_highlight_passage_edit_or_move_but_a_note_star_and_delete(owner, conn):
    book = a_book(conn)
    first = owner.get(f"{R}/documents/{book}").json()["highlights"][0]
    for res in (owner.post(f"{R}/documents/{book}/highlights", json={"content": "First, by its location."}),
                owner.patch(f"{R}/highlights/{first['id']}", json={"content": "First, by"}),
                owner.patch(f"{R}/documents/{book}", json={"location": "new"}),
                owner.patch(f"{R}/documents/{book}", json={"location": "archive"}),
                owner.post(f"{R}/documents/{book}/shares", json={})):
        assert res.status_code == 422 and "book" in res.text, res.text
    assert "no text to read in Unread" in owner.patch(f"{R}/documents/{book}", json={"location": "new"}).text  # the Reader's tab
    noted = owner.patch(f"{R}/highlights/{first['id']}", json={"notes": "mine"})
    assert noted.status_code == 200 and noted.json()["notes"] == "mine"
    assert owner.put(f"{R}/highlights/{first['id']}/favorite").json()["favorite"] is True
    assert owner.delete(f"{R}/highlights/{first['id']}").status_code == 204
    assert len(owner.get(f"{R}/documents/{book}").json()["highlights"]) == 3


def test_a_saved_page_or_a_feeds_entry_is_never_taken_for_a_book_at_the_same_address(owner, conn):
    """reader_save.saved: a book's address is where it's sold, not a page you saved (a Save, a feed's link)."""
    url = "https://books.example/a-book"
    a_book(conn, source_url=url)
    assert reader_save.saved(conn, [url]) is None
    page = reading.add_document(conn, NOW, title="A page", html="<p>Text.</p>", url=url)
    assert reader_save.saved(conn, [url]) == page


def test_a_book_deleted_while_an_import_adds_to_it_takes_that_highlight_too(owner, conn, monkeypatch):
    """A delete lists the document's items under the run lock, which an import doesn't take: a highlight the import adds
    between that listing and the delete goes with the document all the same, out of the search index too."""
    book = a_book(conn)
    listing = reading.document_keys

    def meanwhile(c, source_id, doc_id):
        keys = listing(c, source_id, doc_id)
        if doc_id == book and not meanwhile.done:
            meanwhile.done = True
            highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
                "test", "book:A Book of Examples", "A Book of Examples", (highlighted.Mark("hl:late", "Added by the import meanwhile.", location=999),)),
                NOW, TODAY)
        return keys

    meanwhile.done = False
    monkeypatch.setattr(reading, "document_keys", meanwhile)
    assert owner.delete(f"{R}/documents/{book}").status_code == 204
    assert meanwhile.done
    assert conn.execute("SELECT COUNT(*) FROM item WHERE json_extract(data_json, '$.parent_id') = ?", (book,)).fetchone()[0] == 0
    assert "Added by the import meanwhile." not in str(owner.get("/ui/api/search", params={"q": "meanwhile"}).json()["groups"])


_MEANWHILE = itertools.count()


def an_import_meanwhile(conn, monkeypatch, module, name: str, title: str = "A Book of Examples") -> list[int]:
    """Right after each call of `module.name` an import brings one more highlight to the book `title` (a new book, the
    first time, if loam hasn't one by that title), committed on the test's own connection: an import takes no run lock,
    so it lands between two reads a route makes. Returns a list that counts the highlights it brought."""
    real, brought = getattr(module, name), []

    def meanwhile(*args, **kwargs):
        out = real(*args, **kwargs)
        n = next(_MEANWHILE)  # a key no import brought before: else it's known, and nothing is added
        highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
            "test", f"book:{title}", title, (highlighted.Mark(f"hl:meanwhile-{n}", f"Added by an import meanwhile, {n}.", location=1000 + n),)),
            NOW, TODAY)
        brought.append(n)
        return out

    monkeypatch.setattr(module, name, meanwhile)
    return brought


def test_a_documents_highlight_count_agrees_with_its_highlights_whatever_an_import_adds_meanwhile(owner, conn, monkeypatch):
    """The document (and a document's highlights with its details) read its count and its list in separate
    statements, so a highlight an import added between them was in one and not the other. One snapshot now: as of the
    first read, the import's highlight shows on the next look."""
    book = a_book(conn)
    brought = an_import_meanwhile(conn, monkeypatch, reading, "highlight_counts")  # between the count and the list
    d = owner.get(f"{R}/documents/{book}").json()
    assert brought and (d["highlight_count"], len(d["highlights"])) == (4, 4)

    monkeypatch.undo()
    brought = an_import_meanwhile(conn, monkeypatch, highlights, "shown")  # between the list and the details
    found = owner.get(f"{R}/highlights?document_id={book}").json()
    assert brought and (len(found["highlights"]), found["document"]["highlight_count"]) == (5, 5)

    monkeypatch.undo()
    d = owner.get(f"{R}/documents/{book}").json()
    assert (d["highlight_count"], len(d["highlights"])) == (6, 6)  # both imports landed


def test_the_document_list_and_its_counts_agree_whatever_an_import_adds_meanwhile(owner, conn, monkeypatch):
    """The document list, each document's `highlight_count` and the tabs' counts were separate reads. An import
    between them (a highlight to a listed book, and a new book) showed a count the list didn't have, and a Highlights
    tab counting a document the list hadn't. One snapshot now, as of the list."""
    book = a_book(conn)
    brought = an_import_meanwhile(conn, monkeypatch, reading, "list_documents")
    also = an_import_meanwhile(conn, monkeypatch, reading, "list_documents", title="Another Book")  # wraps the first
    found = owner.get(f"{R}/documents?highlighted=true").json()
    assert brought and also
    assert [(d["id"], d["highlight_count"]) for d in found["documents"]] == [(book, 4)]
    assert (found["total"], found["counts"]["highlighted"]) == (1, 1)

    monkeypatch.undo()
    found = owner.get(f"{R}/documents?highlighted=true").json()  # both landed
    assert found["total"] == found["counts"]["highlighted"] == 2 and dict((d["id"], d["highlight_count"]) for d in found["documents"])[book] == 5


def test_the_review_and_favorites_take_a_books_highlights(owner, conn):
    book = a_book(conn)
    favs = owner.get(f"{R}/highlights?favorite=true").json()
    assert favs["total"] == 1 and favs["highlights"][0]["document"]["id"] == book
    assert {r["doc"] for r in highlights.reviewable(conn)} == {book} and len(highlights.reviewable(conn)) == 4
