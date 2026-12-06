"""Highlights' Sources: by where they were made, the Reader's own and each book's way in (Kindle, Snipd), how many
documents and highlights each has and when the newest came; a source's documents newest highlight first."""

from contextlib import closing
from datetime import UTC, date, datetime

import pytest

from test_mcp import bearer
from loam import db, reading
from loam.integrations import highlighted

UI, API = "/ui/api", "/api/v1"
SOURCES = f"{UI}/reading/highlights/sources"
NOW = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
TODAY = date(2026, 11, 17)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def book(conn, title: str, way: str, *marks: tuple[str, str], category: str = "books") -> str:
    """A book (or, `podcasts`, an episode) as Kindle or Snipd brings one, its highlights made at the times given."""
    made = highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
        way, f"{way}:{title}", title, tuple(highlighted.Mark(f"{title}:{i}", text, location=i, location_type="location", created_at=at)
                                          for i, (text, at) in enumerate(marks)), origin=way, category=category), NOW, TODAY)
    return made.document


def article(conn, owner, title: str, *passages: str) -> str:
    doc = reading.add_document(conn, NOW, title=title, html="<p>" + " ".join(passages) + "</p>", url=f"https://a.example/{title}")
    for p in passages:
        assert owner.post(f"{UI}/reading/documents/{doc}/highlights", json={"content": p}).status_code == 201
    return doc


def test_sources_count_documents_and_highlights_by_where_they_were_made(owner, conn):
    article(conn, owner, "On soil", "Loam holds water.", "Roots need air.")
    reading.add_document(conn, NOW, title="Not highlighted", html="<p>Nothing.</p>", url="https://a.example/none")
    book(conn, "Garden Birds", "kindle", ("Robins stay.", "2026-11-01T08:00:00Z"), ("Wrens sing.", "2026-11-10T08:00:00Z"))
    book(conn, "Hedgerows", "kindle", ("Old hedges.", "2026-10-01T08:00:00Z"))
    book(conn, "Episode 9", "snipd", ("A snip.", "2026-11-12T08:00:00Z"), category="podcasts")
    got = owner.get(SOURCES).json()["sources"]
    assert {k: (v["documents"], v["highlights"]) for k, v in got.items()} == {"reader": (1, 2), "kindle": (2, 3), "snipd": (1, 1)}
    assert got["kindle"]["newest_at"] == "2026-11-10T08:00:00Z" and got["reader"]["newest_at"]


def listed(owner, **params) -> list[str]:
    r = owner.get(f"{UI}/reading/documents", params={"highlighted": True, **params})
    assert r.status_code == 200, r.text
    return [d["id"] for d in r.json()["documents"]]


def test_a_sources_documents_are_listed_newest_highlight_first(owner, conn):
    """Saved first, but highlighted last: a book is saved as of its newest highlight when it first comes, and Garden
    Birds gets a newer one later, so saved order and highlight order disagree, and only the sort can pass."""
    late = book(conn, "Garden Birds", "kindle", ("Robins stay.", "2026-11-01T08:00:00Z"))
    early = book(conn, "Hedgerows", "kindle", ("Old hedges.", "2026-11-05T08:00:00Z"))
    assert book(conn, "Garden Birds", "kindle", ("Robins stay.", "2026-11-01T08:00:00Z"), ("Wrens sing.", "2026-11-09T08:00:00Z")) == late
    episode = book(conn, "Episode 9", "snipd", ("A snip.", "2026-11-12T08:00:00Z"), category="podcasts")
    mine = article(conn, owner, "On soil", "Loam holds water.")
    assert listed(owner, origin="kindle", order="highlight") == [late, early]
    assert listed(owner, origin="kindle", order="saved") == [early, late]  # newest saved first: the other way
    assert listed(owner, origin="kindle") == [early, late]
    assert listed(owner, origin="snipd", order="highlight") == [episode]
    assert listed(owner, origin="reader", order="highlight") == [mine]  # not a book: made in the Reader
    assert owner.get(f"{UI}/reading/documents", params={"origin": "Kindle!"}).status_code == 422
    assert owner.get(f"{UI}/reading/documents", params={"order": "random"}).status_code == 422


def test_an_origin_is_a_books_way_in_never_another_documents(owner, conn):
    """A Desk page has an `origin` too: it's no source of highlights, so `origin=desk` lists nothing; it's the
    Reader's own, as an article is."""
    page = reading.add_document(conn, NOW, title="A Desk page", html="<p>Seeds keep for years.</p>", url="https://a.example/desk", origin="desk")
    assert owner.post(f"{UI}/reading/documents/{page}/highlights", json={"content": "Seeds keep for years."}).status_code == 201
    assert listed(owner, origin="desk") == []
    assert listed(owner, origin="reader") == [page]
    assert set(owner.get(SOURCES).json()["sources"]) == {"reader"}


def test_each_kind_that_brings_highlights_has_one_integration():
    """An earlier change maps a book's way in (its `origin`, the kind) to that kind's one integration. A kind that allowed several
    would need its books to carry their integration's id first, or Highlights' Sources would count them together."""
    from loam.integrations import core
    for kind in ("kindle", "snipd"):
        assert getattr(core.KINDS[kind], "single", None), kind


def test_an_empty_library_has_no_sources_and_they_are_yours_alone(app, owner, mint):
    assert owner.get(SOURCES).json() == {"sources": {}}
    agent = bearer(app, mint("assistant", "read", "reading")["token"])
    assert agent.get(f"{API}/reading/highlights/sources").status_code == 404  # no such route on /api/v1 (writes to highlights aren't there either)
