"""Favorite highlights: loam's own, as the daily review is (ADR 0031). Starred and unstarred by you alone, at once
and idempotently; `favorite` in every highlight's JSON, under /api/v1 and in the MCP tools too; the favorites across
the library and Archive, newest starred first; gone with their highlight or document; kept through a passage edit; read
with their highlights as of one moment; and migration 0066."""

import logging
import re
from contextlib import closing
from datetime import timedelta

import pytest

from detached import NOW
from test_mcp import bearer
from loam import db, highlights, reading
from loam.http import BUSY_SHORT

R, API = "/ui/api/reading", "/api/v1/reading"
TEXT = "<p>The first rule is to choose. You cannot read everything slowly.</p><p>Most of what arrives deserves a glance.</p>"
FIRST, SLOWLY, GLANCE = "The first rule is to choose.", "You cannot read everything slowly.", "Most of what arrives deserves a glance."


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def clock(app):
    """clock(minutes) sets loam's now that many minutes after NOW."""
    def at_(minutes: float = 0) -> None:
        app.state.integrations.clock = lambda: NOW + timedelta(minutes=minutes)
    at_()
    return at_


def doc(conn, title: str = "On choosing") -> str:
    return reading.add_document(conn, NOW - timedelta(days=3), title=title, html=TEXT)


def highlight(owner, doc_id: str, content: str) -> str:
    made = owner.post(f"{R}/documents/{doc_id}/highlights", json={"content": content})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def star(owner, hl_id: str, on: bool = True) -> dict:
    got = owner.put(f"{R}/highlights/{hl_id}/favorite") if on else owner.delete(f"{R}/highlights/{hl_id}/favorite")
    assert got.status_code == 200, got.text
    return got.json()


def stars(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM highlight_favorite").fetchone()[0]


def favorites(client, prefix: str = R, **params) -> dict:
    got = client.get(f"{prefix}/highlights", params={"favorite": "true", **params})
    assert got.status_code == 200, got.text
    return got.json()


def test_an_agent_reads_every_highlights_list_on_by_offset_a_full_page_never_taken_for_the_last(app, owner, conn, mint):
    """`limit` is a page's most, and `next_offset` is null only after the last highlight: the feed (last changed
    first, the newest first among ties), one document's, and the favorites."""
    d = doc(conn)
    made = [highlight(owner, d, text) for text in (FIRST, SLOWLY, GLANCE)]
    star(owner, made[0]), star(owner, made[2])
    assistant = bearer(app, mint("assistant", "read", "reading")["token"])
    for params, want in (({}, 3), ({"document_id": d}, 3), ({"favorite": "true"}, 2)):
        got, offset = [], 0
        while offset is not None:
            page = assistant.get(f"{API}/highlights", params=params | {"limit": 1, "offset": offset}).json()
            assert len(page["highlights"]) == 1, (params, page)
            got, offset = got + [h["id"] for h in page["highlights"]], page["next_offset"]
        assert len(got) == len(set(got)) == want and set(got) <= set(made), params


# --- starring ---------------------------------------------------------------------------------------------------------------


def test_a_star_is_kept_at_once_again_changes_nothing_and_unstarring_twice_is_fine(owner, conn, clock):
    d = doc(conn)
    one = highlight(owner, d, FIRST)
    assert owner.get(f"{R}/highlights", params={"document_id": d}).json()["highlights"][0]["favorite"] is False
    starred = star(owner, one)
    assert (starred["id"], starred["favorite"], starred["content"]) == (one, True, FIRST)
    when = conn.execute("SELECT created_at FROM highlight_favorite").fetchone()[0]
    clock(5)
    assert star(owner, one)["favorite"] is True  # idempotent: when you first starred it stays
    assert conn.execute("SELECT created_at FROM highlight_favorite").fetchone()[0] == when and stars(conn) == 1
    assert star(owner, one, False)["favorite"] is False
    assert star(owner, one, False)["favorite"] is False and stars(conn) == 0
    assert owner.put(f"{R}/highlights/01knone000000000000000000/favorite").status_code == 404


def test_a_star_that_meets_a_held_write_lock_answers_503_busy_and_stars_nothing(owner, conn, settings, monkeypatch):
    """Another connection holding the write lock past the timeout made the star a 500, a server bug to the
    client. It's 503 `busy` with Retry-After; a star is one write, so this one stars nothing (a route that writes more
    than once may have landed in part: loam.http.BUSY_MESSAGE), and the same request once the lock is free stars it.
    The web app shows the message to you as it is: the short one, without the agents' warning about ids."""
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", 50)
    hl = highlight(owner, doc(conn), FIRST)
    with closing(db.connect(settings.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        got = owner.put(f"{R}/highlights/{hl}/favorite")
        other.rollback()
    assert got.status_code == 503 and got.headers["Retry-After"] == "5"
    assert got.json() == {"error": {"code": "busy", "message": BUSY_SHORT}} and BUSY_SHORT == "loam is busy, try again in a few seconds"
    assert stars(conn) == 0
    assert star(owner, hl)["favorite"] is True and stars(conn) == 1


def test_a_slow_star_logs_its_route_as_the_holder_of_the_write_lock(owner, conn, monkeypatch, caplog):
    """The next time a write answers 503 busy, the line beside it names what held the lock, here the star's route
    function behind the web server's threads."""
    hl = highlight(owner, doc(conn), FIRST)
    monkeypatch.setattr(db, "SLOW_WRITE_S", 0)  # every write logs its holder
    with caplog.at_level(logging.WARNING, logger="loam"):
        assert star(owner, hl)["favorite"] is True
    assert any(re.match(r"SQLite write lock held \d+\.\d\d s by loam/highlights\.py:\d+ _set_favorite < loam/highlights\.py:\d+ "
                        r"put_favorite", r.getMessage()) for r in caplog.records), caplog.text


def test_favorite_is_in_every_highlights_json_for_you_and_for_an_agent(app, owner, conn, mint):
    d = doc(conn)
    one, two = highlight(owner, d, FIRST), highlight(owner, d, SLOWLY)
    star(owner, two)
    assistant = bearer(app, mint("assistant", "read", "reading")["token"])
    for client, prefix in ((owner, R), (assistant, API)):
        assert {h["id"]: h["favorite"] for h in client.get(f"{prefix}/documents/{d}").json().get("highlights", [])} == (
            {one: False, two: True} if client is owner else {})  # an agent's: list_highlights pages them
        assert {h["id"]: h["favorite"] for h in client.get(f"{prefix}/highlights", params={"document_id": d}).json()["highlights"]} == {one: False, two: True}
        assert {h["id"]: h["favorite"] for h in client.get(f"{prefix}/highlights").json()["highlights"]} == {one: False, two: True}
    failed, listed = assistant.tool("list_highlights", document_id=d)
    assert not failed and {h["id"]: h["favorite"] for h in listed["highlights"]} == {one: False, two: True}
    failed, got = assistant.tool("get_document", document_id=d, format="text")
    assert not failed and "highlights" not in got and got["highlight_count"] == 2  # list_highlights pages them
    failed, only = assistant.tool("list_highlights", favorite=True)
    assert not failed and [h["id"] for h in only["highlights"]] == [two] and "outbox_id" not in only["highlights"][0]


def test_an_agent_can_read_a_favorite_but_never_write_one(app, owner, conn, mint):
    d = doc(conn)
    one = highlight(owner, d, FIRST)
    assistant = bearer(app, mint("assistant", "read", "write", "reading")["token"])
    assert assistant.put(f"{API}/highlights/{one}/favorite").status_code in (404, 405)  # no such route for an agent
    assert assistant.delete(f"{API}/highlights/{one}/favorite").status_code in (404, 405)
    assert assistant.put(f"{R}/highlights/{one}/favorite").status_code == 401  # yours only: your session's routes
    assert assistant.delete(f"{R}/highlights/{one}/favorite").status_code == 401
    tools = {t["name"] for t in assistant.rpc("tools/list").json()["result"]["tools"]}
    assert not {t for t in tools if "favorite" in t or "star" in t}
    assert stars(conn) == 0


# --- the favorites --------------------------------------------------------------------------------------------------------------


def test_the_favorites_list_every_one_across_the_library_and_archive_newest_starred_first(owner, conn, clock):
    a, b, gone = doc(conn, "On choosing"), doc(conn, "On slowness"), doc(conn, "Deleted")
    first, glance, slowly, lost = highlight(owner, a, FIRST), highlight(owner, a, GLANCE), highlight(owner, b, SLOWLY), highlight(owner, gone, FIRST)
    highlight(owner, b, FIRST)  # not starred
    for minutes, h in enumerate((glance, slowly, first, lost)):
        clock(minutes)
        star(owner, h)
    assert owner.patch(f"{R}/documents/{b}", json={"location": "archive"}).status_code == 200
    assert owner.delete(f"{R}/documents/{gone}").status_code == 204  # its favorite goes with it
    owner.patch(f"{R}/highlights/{glance}", json={"notes": "a thought"})

    listed = favorites(owner)
    assert listed["total"] == 3
    assert [(h["id"], h["document"]["title"], h["favorite"]) for h in listed["highlights"]] == \
        [(first, "On choosing", True), (slowly, "On slowness", True), (glance, "On choosing", True)]
    assert listed["highlights"][2]["notes"] == "a thought" and listed["highlights"][0]["document"].keys() == {"id", "title", "author", "site_name", "highlights_only", "category"}
    page = favorites(owner, limit=2, offset=1)
    assert ([h["id"] for h in page["highlights"]], page["total"]) == ([slowly, glance], 3)
    one_doc = favorites(owner, document_id=a)
    assert [h["id"] for h in one_doc["highlights"]] == [first, glance] and one_doc["document"]["id"] == a  # in reading order
    assert one_doc["total"] == 2 and [h["id"] for h in favorites(owner, document_id=a, limit=1, offset=1)["highlights"]] == [glance]
    assert "total" not in owner.get(f"{R}/highlights", params={"document_id": a}).json()  # without favorite, as it was

    star(owner, slowly, False)
    assert [h["id"] for h in favorites(owner)["highlights"]] == [first, glance]


def test_a_favorite_goes_with_its_highlight_or_its_document(owner, conn):
    a, b = doc(conn, "A"), doc(conn, "B")
    one, two, three = highlight(owner, a, FIRST), highlight(owner, a, SLOWLY), highlight(owner, b, FIRST)
    for h in (one, two, three):
        star(owner, h)
    assert owner.delete(f"{R}/highlights/{one}").status_code == 204
    assert stars(conn) == 2 and owner.put(f"{R}/highlights/{one}/favorite").status_code == 404
    assert owner.delete(f"{R}/documents/{b}").status_code == 204
    assert stars(conn) == 1 and [h["id"] for h in favorites(owner)["highlights"]] == [two]


def test_an_edited_passage_keeps_its_favorite_in_loams_own_library(owner, conn):
    d = doc(conn)
    one = highlight(owner, d, FIRST)
    star(owner, one)
    edited = owner.patch(f"{R}/highlights/{one}", json={"content": SLOWLY})
    assert edited.status_code == 200, edited.text
    assert (edited.json()["id"], edited.json()["content"], edited.json()["favorite"]) == (one, SLOWLY, True)  # the same id
    assert [h["content"] for h in favorites(owner)["highlights"]] == [SLOWLY]


def test_a_documents_highlights_and_their_stars_read_as_of_one_moment(owner, conn, settings, monkeypatch):
    """`shown` reads a document's highlights, then the stars. A highlight deleted between the two (another tab, its
    star going with it) showed without the star it had: half of one change. In one snapshot it shows as it was, star and
    all, and the next read finds it gone. The share page and the review read highlights through `shown` too."""
    d = doc(conn)
    one = highlight(owner, d, FIRST)
    star(owner, one)
    real = highlights.starred

    def starred(c):  # between the two reads, another connection deletes the highlight, and its star with it
        monkeypatch.setattr(highlights, "starred", real)
        with closing(db.connect(settings.db_path)) as other, db.write(other):
            other.execute("DELETE FROM item WHERE remote_key = ?", (f"hl:{one}",))
        return real(c)

    monkeypatch.setattr(highlights, "starred", starred)
    assert [(h["id"], h["favorite"]) for h in highlights.shown(conn, d)] == [(one, True)]
    assert highlights.shown(conn, d) == [] and stars(conn) == 0


def test_the_favorites_list_reads_its_stars_and_when_each_was_given_as_of_one_moment(owner, conn, settings, clock, monkeypatch):
    """`favorites` reads the stars, then when each was given. A star taken back between the two was listed without
    its time, out of its place (last); in one snapshot the list is as it was, newest first, and the next read hasn't it."""
    d = doc(conn)
    one, two = highlight(owner, d, FIRST), highlight(owner, d, GLANCE)
    star(owner, one)
    clock(5)
    star(owner, two)
    real = highlights.starred

    def starred(c):
        found = real(c)
        monkeypatch.setattr(highlights, "starred", real)
        with closing(db.connect(settings.db_path)) as other, db.write(other):  # taken back in another tab
            other.execute("DELETE FROM highlight_favorite WHERE item_id = (SELECT id FROM item WHERE remote_key = ?)", (f"hl:{two}",))
        return found

    monkeypatch.setattr(highlights, "starred", starred)
    assert [h["id"] for h in highlights.favorites(conn)] == [two, one]
    assert [h["id"] for h in highlights.favorites(conn)] == [one]


# --- migration 0066 -----------------------------------------------------------------------------------------------------


def test_migration_66_is_safe_on_a_database_with_no_highlights_and_stars_nothing(tmp_path):
    with closing(db.connect(str(tmp_path / "empty.db"))) as c:  # no highlights at all
        assert db.migrate(c, upto=65) == 65
        assert db.migrate(c, upto=66) == 66  # 92 drops the outbox
        assert c.execute("SELECT COUNT(*) FROM highlight_favorite").fetchone()[0] == 0
        assert "favorited_at" in {r["name"] for r in c.execute("PRAGMA table_info(reading_outbox)")}
    with closing(db.connect(str(tmp_path / "t.db"))) as c:  # a highlight and a change waiting: neither starred
        db.migrate(c, upto=65)
        at_ = "2026-11-01T08:00:00.000Z"
        c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (1, 'library', 'r', 'read_write', ?, ?)", (at_, at_))
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (1, 1, 'x', 'x')")
        c.execute("INSERT INTO item (id, source_id, remote_key, item_type, title, content_hash, data_json, fetched_at)"
                  " VALUES (5, 1, 'hl:h1', 'reading', 'Kept', 'h', '{\"id\": \"h1\", \"parent_id\": \"d1\"}', ?)", (at_,))
        c.execute("INSERT INTO reading_outbox (source_id, document_id, highlight_id, action, notes, created_at) VALUES (1, 'd1', 'h1', 'update', 'n', ?)", (at_,))
        c.commit()
        assert db.migrate(c, upto=66) == 66
        assert c.execute("SELECT COUNT(*) FROM highlight_favorite").fetchone()[0] == 0
        assert [tuple(r) for r in c.execute("SELECT favorited_at FROM reading_outbox")] == [(None,)]
        c.execute("INSERT INTO highlight_favorite (item_id, created_at) VALUES (5, ?)", (at_,))
        c.execute("DELETE FROM item WHERE id = 5")  # goes with its highlight
        assert c.execute("SELECT COUNT(*) FROM highlight_favorite").fetchone()[0] == 0
