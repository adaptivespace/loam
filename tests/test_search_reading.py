"""Systemwide search: Reader articles and highlights, kept current by the library's writes (tests/detached.py's
library)."""

from contextlib import closing
from datetime import date

import pytest

from conftest import rewind
from detached import ARCH, ARTICLE, HL, HL_ARCH, NEWS, SLOW, lib  # noqa: F401 (fixtures)
from loam import db, reading, search
from loam.integrations import library, store
from loam.integrations.html import article_text

TODAY = date(2026, 10, 20)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def kinds(conn, q) -> dict[str, list[tuple[str, str, str]]]:
    return {g["kind"]: [(h["id"], h["title"], h["link"]) for h in g["hits"]] for g in search.find(conn, q, TODAY, reader=search.YOU)}


def test_a_word_only_in_an_articles_text_a_highlights_note_or_an_archived_title_is_found(lib, conn):
    assert kinds(conn, "glance") == {"article": [(SLOW, "Slow reading is a skill", f"#/reader/{SLOW}")]}  # its text
    assert kinds(conn, "ana example") == {"article": [(SLOW, "Slow reading is a skill", f"#/reader/{SLOW}")]}  # its author
    # A highlight's note: under its article, which opens at the passage.
    assert kinds(conn, "key idea") == {"highlight": [(HL, "Slow reading is a skill", f"#/reader/{SLOW}?h={HL}")]}
    assert kinds(conn, "done with") == {"article": [(ARCH, "Done with this", f"#/reader/{ARCH}")]}  # archived: its details
    # And its text, and its highlight's passage, opened in the archived article.
    assert kinds(conn, "archived") == {"article": [(ARCH, "Done with this", f"#/reader/{ARCH}")],
                                       "highlight": [(HL_ARCH, "Done with this", f"#/reader/{ARCH}?h={HL_ARCH}")]}
    [hit] = search.find(conn, "glance", TODAY, reader=search.YOU)[0]["hits"]
    assert "".join(hit["snippet"]).count("glance") == 1 and hit["snippet"][1] == "glance"


def changed(conn, key: str, **fields) -> None:
    """The item at `key` with these fields changed, as the library's write stores it."""
    row = conn.execute("SELECT source_id, data_json FROM item WHERE remote_key = ?", (key,)).fetchone()
    stored = reading.data_of(row)
    item = library.document_with(stored, **fields) if key.startswith("doc:") else library.highlight({**stored, **fields})
    with db.write(conn):
        store.store_item(conn, conn.execute("SELECT * FROM integration_source WHERE id = ?", (row["source_id"],)).fetchone(), library.Library,
                         item, key)


def test_the_index_follows_your_writes_archive_and_a_delete(owner, lib, conn):
    assert owner.patch(f"/ui/api/reading/highlights/{HL}", json={"notes": "central thought"}).status_code == 200
    assert kinds(conn, "key idea") == {} and list(kinds(conn, "central thought")) == ["highlight"]
    # Archived: found still, by its details and its text, which loam keeps.
    assert owner.patch(f"/ui/api/reading/documents/{NEWS}", json={"location": "archive"}).status_code == 200
    assert list(kinds(conn, "newsletter")) == list(kinds(conn, "weekly letter")) == ["article"]
    # Deleted: it leaves the results, with its highlight.
    assert owner.delete(f"/ui/api/reading/documents/{SLOW}").status_code == 204
    assert kinds(conn, "glance") == kinds(conn, "central thought") == {}


def test_only_a_change_to_what_is_searched_makes_an_article_or_a_highlight_newer(owner, lib, conn):
    """Opening a document, its reading progress or a highlight's tags change its item, not its document: the ranking's
    "most recently changed" stays about its text (a rewritten document gets a new id)."""
    def ids():
        return dict(conn.execute("SELECT ref, id FROM search_doc WHERE kind IN ('article', 'highlight')").fetchall())

    before = ids()
    assert owner.post(f"/ui/api/reading/documents/{SLOW}/opened").status_code == 200
    changed(conn, f"doc:{SLOW}", reading_progress=0.5)
    changed(conn, f"hl:{HL}", tags=["later"])
    data = conn.execute("SELECT data_json FROM item WHERE remote_key = ?", (f"doc:{SLOW}",)).fetchone()[0]
    assert '"reading_progress": 0.5' in data and ids() == before  # the item changed, its document didn't
    changed(conn, f"doc:{SLOW}", author="Bea Example")
    changed(conn, f"hl:{HL}", notes="a new thought")
    after = ids()
    assert len([r for r in before if after[r] != before[r]]) == 2 and list(kinds(conn, "bea")) == ["article"]


def test_a_disabled_integration_or_a_hidden_source_hides_its_hits(owner, lib, conn):
    with db.write(conn):  # Settings can't switch the library off (the Reader would be empty); the query still asks
        conn.execute("UPDATE integration SET enabled = 0 WHERE id = ?", (lib,))
    assert kinds(conn, "glance") == kinds(conn, "key idea") == {}
    with db.write(conn):
        conn.execute("UPDATE integration SET enabled = 1 WHERE id = ?", (lib,))
    assert list(kinds(conn, "glance")) == ["article"]
    assert conn.execute("SELECT count(*) FROM search_doc WHERE kind IN ('article', 'highlight')").fetchone()[0] == 6  # kept all along


def test_deleting_the_integration_empties_its_part_of_the_index(owner, lib, conn):
    store.delete_integration(conn, lib)  # Settings can't: it holds the only copy
    assert conn.execute("SELECT count(*) FROM search_doc WHERE kind IN ('article', 'highlight')").fetchone()[0] == 0
    conn.execute("INSERT INTO search_fts (search_fts, rank) VALUES ('integrity-check', 1)")


def test_rebuild_and_the_triggers_agree_on_articles(lib, conn):
    assert search.rebuild(conn) == 0
    with db.write(conn):
        conn.execute("DELETE FROM search_doc WHERE kind = 'article'")
    assert search.rebuild(conn) == 4 and list(kinds(conn, "glance")) == ["article"]
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'item'")}
    assert {f"search_{k}_{w}" for k in ("article", "highlight") for w in ("insert", "update", "delete")} <= names


def test_search_text_is_the_articles_text_and_never_raises():
    assert db.search_text(ARTICLE) == article_text(ARTICLE) and "glance" in db.search_text(ARTICLE)
    assert db.search_text(None) == "" and db.search_text("<p>unclosed <b>bold") == "unclosed bold"


def test_the_migration_indexes_the_articles_already_synced(lib, settings):
    """Migration 35 over a database that has Reader items: as if they were synced before it."""
    with closing(db.connect(settings.db_path)) as conn:
        with db.write(conn):
            for kind, name in conn.execute("SELECT type, name FROM sqlite_master WHERE name LIKE 'search_article%'"
                                           " OR name LIKE 'search_highlight%'").fetchall():
                conn.execute(f"DROP {kind} {name}")
            conn.execute("DELETE FROM search_doc WHERE kind IN ('article', 'highlight')")
        rewind(conn, 34)
        assert kinds(conn, "glance") == {}
        assert db.migrate(conn, upto=35) == 35
        assert list(kinds(conn, "glance")) == ["article"] and list(kinds(conn, "key idea")) == ["highlight"]
