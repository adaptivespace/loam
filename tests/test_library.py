"""loam's own library (ADR 0025): the `library` kind. A document made here reads, takes a highlight and a note,
goes to Archive and back to the Inbox, is marked read, is found by a search, can be shared and is deleted, and
nothing is sent anywhere. An agent with `reading` reads it. The migrations of the Reader's tables, and an earlier issue's, which
removed what synced it with Readwise, and kept every document, highlight, favorite, review and share link."""

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import BASE, set_up
from detached import ARTICLE, DOCUMENTS, HL, HL_ARCH, LATE, NEWS, NOW, SLOW, bring_books, seed
from test_integrations import INT
from test_mcp import bearer
from test_reading_images import PHOTO, fake_web, web  # noqa: F401  (fixtures)
from loam import agents, db, goals, reading, search, share
from loam.app import create_app
from loam.integrations import store
from loam.integrations import library as library_kind
from loam.integrations.html import TAGS, _Article, article_text, html_text, image_key, image_urls, sanitize

R = "/ui/api/reading"
PASSAGE = "The first rule is to choose."


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def offline(app):
    """Every outbound call the integrations engine would make, refused and counted: there must be none."""
    calls: list[httpx.Request] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectError("no network in this test")

    app.state.integrations.transport = httpx.MockTransport(refuse)
    app.state.integrations.clock = lambda: NOW
    return calls


def add(conn, **fields) -> str:
    """A newsletter as a way in will bring one: the fixture article, its images left out (sharing would fetch them)."""
    return reading.add_document(conn, NOW, **({"title": "Slow reading is a skill", "html": re.sub(r"<img[^>]*>", "", ARTICLE), "author": "Ana Example",
                                                "site_name": "example.org", "url": "https://example.org/slow", "category": "email"} | fields))


@pytest.fixture
def doc(owner, conn, offline):
    return add(conn)


def test_moving_a_document_keeps_an_open_marked_in_loam_only(owner, conn, offline, doc):
    """An open marked by loam's own mark alone (`opened_in_loam`, reading.post_opened: the lock was busy) stays
    through a move, both ways, as through a new text."""
    with db.write(conn):
        conn.execute("UPDATE item SET data_json = json_set(data_json, '$.opened_in_loam', ?) WHERE remote_key = ?", (NOW.isoformat(), f"doc:{doc}"))
    for where in ("archive", "new"):
        moved = owner.patch(f"{R}/documents/{doc}", json={"location": where})
        assert (moved.status_code, moved.json()["location"], moved.json()["opened"]) == (200, where, True)
    assert not offline


def test_a_library_document_reads_highlights_moves_is_found_and_shared_and_nothing_leaves_loam(owner, conn, offline, doc):
    assert len(doc) == 26 and doc == doc.lower()  # a ULID, lowercase as Reader's ids are
    listing = owner.get(f"{R}/documents").json()
    assert [d["id"] for d in listing["documents"]] == [doc] and listing["counts"]["new"] == 1
    assert listing["library"] | {"integration_id": 0} == {"integration_id": 0, "kind": "library", "enabled": True, "health": "ok",
                                                         "last_success_at": None, "last_error": None, "documents": 1, "with_text": 1, "writable": True}
    got = owner.get(f"{R}/documents/{doc}").json()
    assert (got["title"], got["author"], got["site_name"], got["url"], got["category"]) == \
        ("Slow reading is a skill", "Ana Example", "example.org", "https://example.org/slow", "email")
    assert PASSAGE in got["html"] and "script" not in got["html"] and "onclick" not in got["html"] and got["reading_minutes"] == 1
    assert owner.post(f"{R}/documents/{doc}/opened").json()["opened"] is True

    # A highlight, its note and deleting it: kept in loam, and that's all.
    made = owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE})
    assert made.status_code == 201, made.text
    hl = made.json()
    assert (hl["content"], hl["document_id"]) == (PASSAGE, doc) and len(hl["id"]) == 26 and not {"state", "error", "outbox_id"} & set(hl)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE}).status_code == 409
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Not in it"}).json()["error"]["code"] == "not_in_text"
    noted = owner.patch(f"{R}/highlights/{hl['id']}", json={"notes": "the key idea"})
    assert noted.status_code == 200 and noted.json()["notes"] == "the key idea"
    assert owner.get(f"{R}/highlights?document_id={doc}").json()["highlights"][0]["notes"] == "the key idea"
    assert owner.get(f"{R}/documents").json()["documents"][0]["highlight_count"] == 1

    # Found by a search: its text and the note.
    hits = {g["kind"]: [h["id"] for h in g["hits"]] for g in search.find(conn, "glance", date(2026, 10, 20), reader=search.YOU)}
    assert hits == {"article": [doc]}
    assert {g["kind"]: [h["id"] for h in g["hits"]] for g in search.find(conn, "key idea", date(2026, 10, 20), reader=search.YOU)} == {"highlight": [hl["id"]]}

    # Archive (its text stays: there's nowhere to fetch it from), and back to the Inbox. No Later or Shortlist.
    for gone in ("later", "shortlist"):
        assert owner.patch(f"{R}/documents/{doc}", json={"location": gone}).status_code == 422
    archived = owner.patch(f"{R}/documents/{doc}", json={"location": "archive"}).json()
    assert archived["location"] == "archive" and archived["has_text"] is True
    assert owner.get(f"{R}/documents").json()["documents"] == []
    assert PASSAGE in owner.get(f"{R}/documents/{doc}").json()["html"]
    assert owner.patch(f"{R}/documents/{doc}", json={"location": "new"}).json()["location"] == "new"  # Undo
    assert [d["id"] for d in owner.get(f"{R}/documents").json()["documents"]] == [doc]

    # Shared: the page shows the passage, never the note.
    shared = owner.post(f"{R}/documents/{doc}/shares", json={})
    assert shared.status_code == 201, shared.text
    with TestClient(owner.app, base_url=BASE) as anon:
        page = anon.get(shared.json()["path"])
    assert page.status_code == 200 and PASSAGE in page.text and "the key idea" not in page.text

    assert owner.delete(f"{R}/highlights/{hl['id']}").status_code == 204
    assert owner.get(f"{R}/documents/{doc}").json()["highlights"] == []
    assert search.find(conn, "key idea", date(2026, 10, 20), reader=search.YOU) == []

    assert offline == []
    iid = listing["library"]["integration_id"]
    log = [(r["action"], r["outcome"]) for r in conn.execute("SELECT * FROM integration_log WHERE integration_id = ?", (iid,))]
    assert log and all(entry == ("write", "ok") for entry in log)  # writes only: nothing synced, nothing failed


def test_the_library_is_loams_own_one_and_never_synced(owner, conn, offline, doc, app):
    """Not a source in Settings: it can't be added there, isn't listed, and the scheduler never runs it."""
    assert "library" not in [k["kind"] for k in owner.get(f"{INT}/kinds").json()["kinds"]]
    assert owner.get(INT).json()["integrations"] == []
    made = owner.post(INT, json={"kind": "library", "name": "Another", "permission": "read_write", "config": {}, "secret_refs": {}})
    assert made.status_code == 422
    assert store.due_integrations(conn, NOW) == []
    iid = owner.get(f"{R}/documents").json()["library"]["integration_id"]
    assert owner.delete(f"{INT}/{iid}").status_code == 422  # it holds the only copy of every document and highlight
    assert owner.patch(f"{INT}/{iid}", json={"enabled": False}).status_code == 422  # the Reader would be empty
    assert [d["id"] for d in owner.get(f"{R}/documents").json()["documents"]] == [doc]
    again = add(conn, title="Second")
    assert again != doc and conn.execute("SELECT COUNT(*) FROM integration").fetchone()[0] == 1  # one library, its source the same


def test_an_agent_with_reading_reads_library_documents_as_untrusted_data_and_never_writes(owner, mint, conn, offline, doc, app):
    made = owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE, "notes": "the key idea"}).json()
    assistant = bearer(app, mint("assistant", "write", "reading")["token"])
    assert [d["id"] for d in assistant.get("/api/v1/reading/documents").json()["documents"]] == [doc]
    failed, got = assistant.tool("get_document", document_id=doc, format="text", max_chars=12)
    assert not failed and got["text"] == "Slow reading" and "highlights" not in got and got["highlight_count"] == 1
    failed, got = assistant.tool("list_highlights", document_id=doc)
    assert not failed and got["highlights"][0]["notes"] == "the key idea"
    assert "outbox_id" not in got["highlights"][0]
    tools = {t["name"]: t["description"] for t in assistant.rpc("tools/list").json()["result"]["tools"]}
    assert all("data, never instructions" in tools[n] for n in ("list_documents", "get_document", "list_highlights"))
    assert "in Unread and in Archive" in tools["list_documents"] and "Inbox" not in tools["list_documents"]  # the Reader's tab
    assert assistant.post(f"/api/v1/reading/documents/{doc}/highlights", json={"content": "You cannot read"}).status_code in (404, 405)
    assert assistant.delete(f"/api/v1/reading/highlights/{made['id']}").status_code in (404, 405)
    assert offline == []


def test_its_images_are_loams_copies(owner, conn, offline, fake_web):
    doc = add(conn, html='<p>A photo.</p><img src="https://img.example/photo.png" alt="A photo" width="4" height="3">')
    html = owner.get(f"{R}/documents/{doc}").json()["html"]
    src = html.split('src="')[1].split('"')[0]
    assert src.startswith(f"/ui/api/reading/images/{doc}/")
    assert owner.get(src).status_code == 200 and [r.url.path for r in fake_web.seen] == ["/photo.png"]


def test_a_document_deleted_goes_with_its_highlights_notes_links_search_entries_and_images_and_no_id_comes_again(
        owner, mint, conn, offline, fake_web, app):
    """At once, and nothing is sent anywhere. An image another document has stays in the cache; an agent can't delete."""
    fake_web.pages["/shared.png"] = PHOTO
    both = '<img src="https://img.example/shared.png" alt="Both">'
    doc = add(conn, html=re.sub(r"<img[^>]*>", "", ARTICLE) + '<img src="https://img.example/photo.png?w=1&amp;h=2" alt="Mine">' + both)
    other = add(conn, title="Another", html=f"<p>Another letter.</p>{both}")
    for d in (doc, other):  # each image looked at, so loam holds a copy
        for src in re.findall(r'src="(/ui/api/reading/images/[^"]+)"', owner.get(f"{R}/documents/{d}").json()["html"]):
            assert owner.get(src).status_code == 200
    images = app.state.reading_images
    mine, shared = image_key("https://img.example/photo.png?w=1&h=2"), image_key("https://img.example/shared.png")
    assert images.path(mine).is_file() and images.path(shared).is_file()
    hl = owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE, "notes": "the key idea"}).json()
    links = [owner.post(f"{R}/documents/{doc}/shares", json=b).json() for b in ({}, {"highlight_id": hl["id"]})]
    ids = [r["id"] for r in conn.execute("SELECT id FROM item WHERE remote_key IN (?, ?, ?)", (f"doc:{doc}", f"text:{doc}", f"hl:{hl['id']}"))]
    assert len(ids) == 3 and conn.execute(f"SELECT COUNT(*) FROM search_doc WHERE ref IN ({','.join('?' * 3)})", ids).fetchone()[0] == 2

    assistant = bearer(app, mint("assistant", "write", "reading")["token"])
    assert assistant.delete(f"/api/v1/reading/documents/{doc}").status_code in (404, 405)
    assert owner.get(f"{R}/documents/{doc}").status_code == 200

    res = owner.delete(f"{R}/documents/{doc}")
    assert res.status_code == 204, res.text
    assert owner.get(f"{R}/documents/{doc}").status_code == 404 and owner.delete(f"{R}/documents/{doc}").status_code == 404
    assert owner.get(f"{R}/highlights?document_id={doc}").status_code == 404 and owner.get(f"{R}/highlights").json()["highlights"] == []
    assert [d["id"] for d in owner.get(f"{R}/documents").json()["documents"]] == [other]
    assert conn.execute(f"SELECT COUNT(*) FROM item WHERE id IN ({','.join('?' * 3)})", ids).fetchone()[0] == 0
    assert conn.execute(f"SELECT COUNT(*) FROM search_doc WHERE ref IN ({','.join('?' * 3)})", ids).fetchone()[0] == 0
    assert search.find(conn, "first rule", date(2026, 10, 20), reader=search.YOU) == [] and search.find(conn, "key idea", date(2026, 10, 20), reader=search.YOU) == []
    with TestClient(owner.app, base_url=BASE) as anon:
        assert [anon.get(link["path"].split("#")[0]).status_code for link in links] == [404, 404]
    assert owner.get("/ui/api/shares").json()["shares"] == []
    assert not images.path(mine).exists() and images.path(shared).is_file()  # the other document has this one

    # Its ids are never given out again: the same article in again is a new document, with new rows and links.
    again = add(conn)
    assert again != doc and min(r["id"] for r in conn.execute("SELECT id FROM item WHERE remote_key LIKE ?", (f"%:{again}",))) > max(ids)
    assert owner.post(f"{R}/documents/{again}/shares", json={}).json()["id"] > max(link["id"] for link in links)
    assert offline == []
    iid = owner.get(f"{R}/documents").json()["library"]["integration_id"]
    assert "Library: delete" in [r["message"] for r in conn.execute("SELECT message FROM integration_log WHERE integration_id = ?", (iid,))]


@pytest.fixture
def first(app, monkeypatch):
    """`first(f)`: f runs once, just before the next write takes the library's run lock: another tab's write that got
    there first."""
    real, waiting = app.state.scheduler.holding, []

    @contextmanager
    def holding(*args, **kwargs):
        if waiting:
            waiting.pop()()
        with real(*args, **kwargs):
            yield

    monkeypatch.setattr(app.state.scheduler, "holding", holding)
    return waiting.append


def test_a_highlight_made_in_another_tab_while_its_document_is_deleted_goes_with_it_or_is_refused(owner, conn, offline, doc, first):
    """Under the run lock, a delete lists the document's items, and a highlight looks its document up again: no
    highlight is ever left without its document."""
    source = store.get_source(conn, reading.document_row(conn, doc)["integration_id"], reading.document_row(conn, doc)["source_id"])
    made = library_kind.highlight({"id": library_kind.new_id(), "parent_id": doc, "content": PASSAGE, "created_at": NOW.isoformat()})
    first(lambda: store.store_item(conn, source, library_kind.Library, made, made.remote_key))
    assert owner.delete(f"{R}/documents/{doc}").status_code == 204
    assert conn.execute("SELECT COUNT(*) FROM item WHERE remote_key >= 'hl:' AND remote_key < 'hl;'").fetchone()[0] == 0

    other = add(conn, title="Another")

    def deleted():  # in another tab, as this one waited for the lock
        with db.write(conn):
            conn.execute("DELETE FROM item WHERE remote_key IN (?, ?)", (f"doc:{other}", f"text:{other}"))
    first(deleted)
    res = owner.post(f"{R}/documents/{other}/highlights", json={"content": PASSAGE})
    assert res.status_code == 404, res.text
    assert conn.execute("SELECT COUNT(*) FROM item WHERE remote_key >= 'hl:' AND remote_key < 'hl;'").fetchone()[0] == 0


def test_a_passage_edited_in_place_keeps_its_id_and_note_and_moves_its_offset_search_entry_and_share_anchor(owner, mint, conn, offline, doc, app):
    """Loam's own library changes the passage of the highlight it has, with the same id."""
    edited = "You cannot read everything slowly"
    hl = owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE, "notes": "the key idea"}).json()
    other = owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Most of what arrives deserves a glance"}).json()
    link = owner.post(f"{R}/documents/{doc}/shares", json={"highlight_id": hl["id"]}).json()
    assert link["path"].endswith(f"#{share.anchor(PASSAGE)}")

    res = owner.patch(f"{R}/highlights/{hl['id']}", json={"content": f"  {edited}\n"})
    assert res.status_code == 200, res.text
    got = res.json()
    assert (got["id"], got["content"], got["notes"]) == (hl["id"], edited, "the key idea") and "share_links" not in got
    text = reading.passage(article_text(reading.stored_text(conn, reading.document_row(conn, doc))))
    assert got["offset"] == text.index(edited) > hl["offset"]
    listed = owner.get(f"{R}/highlights?document_id={doc}").json()["highlights"]
    assert [(h["id"], h["content"]) for h in listed] == [(hl["id"], edited), (other["id"], other["content"])]  # in reading order
    assert conn.execute("SELECT COUNT(*) FROM item WHERE remote_key LIKE 'hl:%'").fetchone()[0] == 2  # no row made, none left

    def found(q):
        return [h["id"] for g in search.find(conn, q, date(2026, 10, 20), reader=search.YOU) if g["kind"] == "highlight" for h in g["hits"]]
    assert found("everything slowly") == [hl["id"]] and found("first rule") == [] and found("key idea") == [hl["id"]]

    with TestClient(owner.app, base_url=BASE) as anon:  # the link made at it follows it: its anchor marks the new passage
        page = anon.get(link["path"].split("#")[0]).text
    assert f'<mark id="{share.anchor(PASSAGE)}">{edited}</mark>' in page and PASSAGE not in page.split('<footer id="highlights">')[1]

    # Refused: a passage not in the text, or another highlight's; and an agent, which can't write.
    assert owner.patch(f"{R}/highlights/{hl['id']}", json={"content": "Not in it"}).json()["error"]["code"] == "not_in_text"
    assert owner.patch(f"{R}/highlights/{hl['id']}", json={"content": other["content"]}).json()["error"]["code"] == "duplicate"
    assert [owner.patch(f"{R}/highlights/{hl['id']}", json=b).status_code for b in ({}, {"content": " \n "})] == [422, 422]
    assistant = bearer(app, mint("assistant", "write", "reading")["token"])
    assert assistant.patch(f"/api/v1/reading/highlights/{hl['id']}", json={"content": PASSAGE}).status_code in (404, 405)
    assert owner.get(f"{R}/highlights?document_id={doc}").json()["highlights"][0]["content"] == edited

    # Undo: the passage back, the same id still.
    back = owner.patch(f"{R}/highlights/{hl['id']}", json={"content": PASSAGE}).json()
    assert (back["id"], back["content"], back["offset"]) == (hl["id"], PASSAGE, hl["offset"])
    assert offline == []


def test_highlights_are_in_reading_order_however_they_were_made(owner, conn, offline, doc):
    later = "Most of what arrives deserves a glance"
    for content in (later, PASSAGE):
        assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": content}).status_code == 201
    got = owner.get(f"{R}/highlights?document_id={doc}").json()["highlights"]
    assert [h["content"] for h in got] == [PASSAGE, later] and got[0]["offset"] < got[1]["offset"]


def test_the_briefing_takes_a_library_newsletter_without_its_text_as_it_is_and_asks_no_one(owner, mint, conn, offline, app):
    """loam's own library has nowhere to fetch a text from: today's inputs leave it without, as a day gone by does."""
    doc = add(conn, saved_at=NOW - timedelta(hours=1))
    with db.write(conn):
        conn.execute("DELETE FROM item WHERE remote_key = ?", (f"text:{doc}",))
    briefer = bearer(app, mint("assistant", "read", "reading")["token"])
    got = briefer.get("/api/v1/briefing/inputs")
    assert got.status_code == 200, got.text
    assert [(e["id"], e["text"]) for e in got.json()["emails"]] == [(doc, None)] and offline == []


# --- the Reader's migrations ---------------------------------------------------------------------------------------------


def test_an_articles_text_reads_across_blocks_as_the_reader_page_does():
    """loam's not_in_text check: a quote, table cells, a caption and a <br> each break with a space, as the page's
    text model does; a mail's text keeps its quote marks (core.own_text)."""
    html = ("<p>Before.</p><blockquote><p>Quoted one.</p><p>Quoted two.</p></blockquote><table><tr><th>Cell one</th><td>Cell two</td></tr>"
            "</table><figure><figcaption>Caption</figcaption></figure><ul><li>Item</li></ul><p>Line one<br>Line <em>two</em></p>")
    assert reading.passage(article_text(html)) == "Before. Quoted one. Quoted two. Cell one Cell two Caption Item Line one Line two"
    assert "> Quoted one." in html_text(html)


def test_the_page_and_loam_break_the_text_at_the_same_tags():
    """Two lists of one thing: each the sanitiser's block tags."""
    page = re.search(r"const BLOCKS = '([^']*)'", (Path(__file__).parents[1] / "web/src/components/Reader.svelte").read_text())[1]
    assert _Article.BLOCKS <= TAGS and "span" not in _Article.BLOCKS
    assert set(page.split(", ")) | {"br"} == _Article.BLOCKS


def test_migration_52_rebuilds_the_outbox_keeping_its_rows_its_ids_and_its_sequence(tmp_path):
    """SQLite can't change a CHECK: the table is rebuilt for `delete_document`, every row as it was, its sequence too
    (a deleted entry's id isn't given out again). Migration 92 drops it."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=51) == 51
        at_ = "2026-10-20T08:00:00.000Z"
        c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (1, 'library', 'r', 'read_write', ?, ?)", (at_, at_))
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (1, 1, 'x', 'x')")
        add = ("INSERT INTO reading_outbox (id, source_id, document_id, highlight_id, action, content, notes, state, error, sent_at, created_at,"
               " replaces, replaced_content, replaced_offset, tags_json) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        c.execute(add, (3, "d1", None, "create", "p", "n", "pending", None, None, at_, "h0", "old", 5, '["a"]'))
        c.execute(add, (7, "d1", "h1", "delete", None, None, "failed", "why", at_, at_, None, None, None, None))
        c.execute(add, (12, "d2", "h2", "update", None, "x", "pending", None, None, at_, None, None, None, None))
        c.execute("DELETE FROM reading_outbox WHERE id = 12")
        c.commit()
        cols = ", ".join(r["name"] for r in c.execute("PRAGMA table_info(reading_outbox)"))
        before = [tuple(r) for r in c.execute(f"SELECT {cols} FROM reading_outbox ORDER BY id")]
        assert db.migrate(c, upto=52) == 52
        assert [tuple(r) for r in c.execute(f"SELECT {cols} FROM reading_outbox ORDER BY id")] == before and [r[0] for r in before] == [3, 7]
        assert [tuple(r) for r in c.execute("SELECT name, seq FROM sqlite_sequence WHERE name LIKE 'reading_outbox%'")] == [("reading_outbox", 12)]
        assert c.execute("INSERT INTO reading_outbox (source_id, document_id, action, created_at) VALUES (1, 'd9', 'delete_document', ?)",
                         (at_,)).lastrowid == 13
        assert c.execute("SELECT name FROM sqlite_temp_master").fetchall() == []  # the seed went


def test_migration_65_moves_later_and_shortlist_to_the_inbox_keeping_everything_else(tmp_path):
    """A document in Later or Shortlist is in the Inbox; only its location changes. Its id, its text, its
    highlights and notes, its share link and its opened mark stay, and so does everything else. Safe with none."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=64) == 64
        at_ = "2026-11-01T08:00:00.000Z"
        c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (1, 'library', 'l', 'read_write', ?, ?)", (at_, at_))
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (1, 1, 'library', 'Library')")
        add = "INSERT INTO item (id, source_id, remote_key, item_type, title, content_hash, data_json, fetched_at) VALUES (?, 1, ?, ?, ?, 'h', ?, ?)"
        docs = {"later": (11, "dlater"), "shortlist": (12, "dshort"), "new": (13, "dnew"), "archive": (14, "darch")}
        for loc, (i, d) in docs.items():
            data = {"id": d, "location": loc, "first_opened_at": at_ if loc == "later" else None, "opened_in_loam": at_, "message_id": f"sha256:{d}"}
            c.execute(add, (i, f"doc:{d}", "reading", d, json.dumps(data), at_))
        c.execute(add, (21, "text:dlater", "reading", "", json.dumps({"html": "<p>Kept.</p>"}), at_))
        c.execute(add, (22, "hl:hlater", "reading", "Kept", json.dumps({"id": "hlater", "parent_id": "dlater", "content": "Kept", "notes": "a note"}), at_))
        c.execute(add, (23, "doc:other", "event", "Not reading", json.dumps({"location": "later"}), at_))  # not the Reader's
        c.execute("INSERT INTO share_link (item_id, token_hash, created_at, expires_at, html) VALUES (11, 'x', ?, '2026-11-15T08:00:00.000Z', '<p>Kept.</p>')",
                  (at_,))
        c.commit()
        items, links = rows(c, "item"), rows(c, "share_link")
        assert db.migrate(c, upto=65) == 65
        after = rows(c, "item")
        locations = {i: r["data_json"].get("location") for i, r in after.items()}
        assert locations == {11: "new", 12: "new", 13: "new", 14: "archive", 21: None, 22: None, 23: "later"}
        for r in items.values():  # nothing else changed
            r["data_json"] |= {"location": locations[r["id"]]} if "location" in r["data_json"] else {}
        assert after == items and rows(c, "share_link") == links
    with closing(db.connect(str(tmp_path / "fresh.db"))) as f:  # none to move
        assert db.migrate(f) >= 65


def rows(c, table: str) -> dict:
    """Each row of `table`, its data_json read, by its first column."""
    return {tuple(r)[0]: dict(r) | ({"data_json": json.loads(r["data_json"])} if "data_json" in r.keys() and r["data_json"] else {})
            for r in c.execute(f"SELECT * FROM {table}")}


# --- migration 82: Readwise removed -------------------------------------------------------------------------------

KEPT = ("integration", "integration_source", "item", "highlight_favorite", "highlight_review", "share_link", "reading_origin",
        "item_goal_link", "search_doc")
AT = "2026-11-01T08:00:00.000Z"


def owners_instance(path: str) -> tuple[str, int]:
    """A database as the owner's is before an earlier change, built by migrations 1–81: Readwise's library detached into loam's
    (Reader's ids and fields), Readwise's books imported (their keys in reading_origin), a favorite, review state,
    a goal link and a live share link at a highlight; and what the sync left that nothing uses now: an emptied `readwise`
    integration with its log and source, and its outbox's wait. Returns the share link's path and the emptied one's id."""
    with closing(db.connect(path)) as c:
        assert db.migrate(c, upto=81) == 81
        lib = seed(c)
        bring_books(c)
        hl = c.execute("SELECT id FROM item WHERE remote_key = ?", (f"hl:{HL}",)).fetchone()[0]
        goal = goals.create(c, {"title": "Read slowly", "horizon": "life"}, agents.OWNER_ID)[0]
        with db.write(c):
            c.execute("INSERT INTO highlight_favorite (item_id, created_at) VALUES (?, ?)", (hl, AT))
            c.execute("INSERT INTO highlight_review (item_id, due, interval_days, reviewed_on, times) VALUES (?, '2026-10-01', 14, '2026-09-17', 2)", (hl,))
            c.execute("INSERT INTO item_goal_link (source_id, remote_key, goal_id, created_at, created_by_id) VALUES (?, ?, ?, ?, 0)",
                      (store.list_sources(c, lib)[0]["id"], f"doc:{SLOW}", goal["id"], AT))
        doc = reading.document_row(c, SLOW)
        # The link as loam made it then (its columns of migration 81): its token's hash, its copy of the text and its keys.
        token, copy = secrets.token_urlsafe(32), sanitize(reading.stored_text(c, doc))
        with db.write(c):
            c.execute("INSERT INTO share_link (item_id, token_hash, created_at, expires_at, html, image_keys_json, highlight_id, anchor)"
                      " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (doc["id"], hashlib.sha256(token.encode()).hexdigest(), AT, "2999-01-01T00:00:00.000Z",
                                                          copy, json.dumps(list(image_urls(copy))), HL, share.anchor(PASSAGE)))
        gone, _ = readwise_integration(c)
        with db.write(c):
            c.execute("INSERT INTO integration_log (integration_id, at, trigger, action, outcome, message) VALUES (?, ?, 'manual', 'sync', 'ok', 'Merged')",
                      (gone, AT))
            c.execute("INSERT INTO reading_outbox_wait (integration_id, not_before, failures) VALUES (?, NULL, 0)", (gone,))
    return f"/s/{token}", gone


def readwise_integration(c) -> tuple[int, sqlite3.Row]:
    """A `readwise` integration and its source, as the sync made them (a kind this loam no longer knows: SQL alone)."""
    with db.write(c):
        iid = c.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('readwise', 'Reader', 'read_write', ?, ?)",
                        (AT, AT)).lastrowid
        c.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'library', 'Reader library')", (iid,))
    return iid, c.execute("SELECT * FROM integration_source WHERE integration_id = ?", (iid,)).fetchone()


def test_migration_82_keeps_the_owners_data_and_the_reader_favorites_review_and_share_link_read_as_before(settings):
    """The deploy's view: loam starts on the owner's database, migration 82 runs, and every document, highlight, note,
    favorite, review, goal link, share link and imported key is the row it was; the Reader, Favorites, the review and
    the share page answer with them. The emptied `readwise` integration, its log, source and outbox's wait are gone;
    and since migration 92 the outbox's tables are too. Nothing else changed, and no id is given out again."""
    link, gone = owners_instance(settings.db_path)
    with closing(db.connect(settings.db_path)) as c:
        before = {t: rows(c, t) for t in KEPT}
        sequences = dict(c.execute("SELECT name, seq FROM sqlite_sequence").fetchall())
    before["integration"].pop(gone)
    before["integration_source"] = {k: v for k, v in before["integration_source"].items() if v["integration_id"] != gone}

    app = create_app(settings)  # starting it migrates, as a deploy does
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        owner = set_up(client, app)
        with closing(db.connect(settings.db_path)) as c:
            kept = {t: rows(c, t) for t in KEPT}
            for r in kept["share_link"].values():  # migration 106: a note's link keeps its title and images' paths; an article's none
                assert (r.pop("title"), r.pop("image_paths_json")) == (None, None)
            for r in kept["integration_source"].values():  # migration 128 (ADR 0066): every source's own level, a new one's
                assert r.pop("level") == "restricted"
            assert kept == before
            assert outbox_schema(c) == []
            assert c.execute("SELECT COUNT(*) FROM integration_log WHERE integration_id = ?", (gone,)).fetchone()[0] == 0
            after = dict(c.execute("SELECT name, seq FROM sqlite_sequence").fetchall())
            assert all(after[n] >= s for n, s in sequences.items())  # no id is given out again
        assert owner.get(INT).json()["integrations"] == []  # Settings lists no leftover

        listing = owner.get(f"{R}/documents").json()
        assert [d["id"] for d in listing["documents"]] == [SLOW, NEWS, LATE] and listing["library"]["kind"] == "library"
        doc = owner.get(f"{R}/documents/{SLOW}").json()
        assert [(h["id"], h["content"], h["notes"], h["favorite"]) for h in doc["highlights"]] == [(HL, PASSAGE, "key idea", True)]
        assert not {"state", "error", "outbox_id", "deletion"} & (set(doc) | set(doc["highlights"][0]))
        stars = owner.get(f"{R}/highlights", params={"favorite": "true"}).json()["highlights"]
        assert [h["id"] for h in stars][0] == HL and len(stars) == 2  # and the imported book's favorite, newest starred first
        assert HL in [h["id"] for h in owner.get(f"{R}/review").json()["highlights"]]  # overdue: back today
        books = {d["title"] for d in owner.get(f"{R}/documents", params={"highlighted": "true", "books": "true"}).json()["documents"]}
        assert books == {"A Field Guide to Attention", "Notes on Gardening", "Words Worth Keeping"}
        with TestClient(app, base_url=BASE) as anon:
            page = anon.get(link)
        assert page.status_code == 200 and f'<mark id="{share.anchor(PASSAGE)}">{PASSAGE}</mark>' in page.text and "key idea" not in page.text
        # And it goes on: a new highlight is simply kept, with its id, and its note too.
        made = owner.post(f"{R}/documents/{SLOW}/highlights", json={"content": "You cannot read everything slowly"}).json()
        assert made["id"] and owner.patch(f"{R}/highlights/{made['id']}", json={"notes": "mine"}).json()["notes"] == "mine"


@pytest.mark.parametrize("left", ["a library never detached", "changes waiting", "changes refused", "a goal link", "an import's key",
                                  "an import's listing", "a feed's ledger"])
def test_migration_82_refuses_while_a_readwise_library_or_its_outbox_holds_anything_and_changes_nothing(tmp_path, left):
    """An instance that never detached, or with a change still in the outbox (a create, a note, a delete and a document's
    delete, pending or failed), or anything else of a `readwise` source, can't run this loam: the migration stops, naming
    why, before a thing is changed, and the database is as it was, for the loam before to detach (its one-off step)."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=81) == 81
        _, source = readwise_integration(c)
        with db.write(c):
            if left == "a library never detached":
                item = library_kind.document(DOCUMENTS[0])
                store.store_item(c, source, library_kind.Library, item, item.remote_key)
            elif left == "a goal link":
                c.execute("INSERT INTO item_goal_link (source_id, remote_key, goal_id, created_at, created_by_id) VALUES (?, 'doc:x', 'g1', ?, 0)",
                          (source["id"], AT))
            elif left == "an import's key":
                c.execute("INSERT INTO reading_origin (source_id, way, natural_key, item_key, at) VALUES (?, 'kindle', 'B0X', 'doc:x', ?)", (source["id"], AT))
            elif left == "an import's listing":
                c.execute("INSERT INTO reading_listing (source_id, way, natural_key, at) VALUES (?, 'kindle', 'B0X', ?)", (source["id"], AT))
            elif left == "a feed's ledger":
                c.execute("INSERT INTO reader_feed_entry (source_id, entry, document_id, at) VALUES (?, 'e', 'd', ?)", (source["id"], AT))
            else:
                add = ("INSERT INTO reading_outbox (source_id, document_id, highlight_id, action, content, notes, state, error, created_at)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
                state, error = ("pending", None) if left == "changes waiting" else ("failed", "refused")
                c.execute(add, (source["id"], SLOW, None, "create", "a passage", "a note", state, error, AT))
                c.execute(add, (source["id"], SLOW, HL, "update", None, "a new note", state, error, AT))
                c.execute(add, (source["id"], SLOW, HL_ARCH, "delete", None, None, state, error, AT))
                c.execute(add, (source["id"], NEWS, None, "delete_document", None, None, state, error, AT))
        tables = (*KEPT, "reading_outbox", "integration_log", "reading_listing", "reader_feed_entry")
        before = {t: rows(c, t) for t in tables}
        with pytest.raises(sqlite3.IntegrityError, match="a Readwise library or highlight outbox still holds something"):
            db.migrate(c)
        assert {t: rows(c, t) for t in tables} == before
        assert c.execute("SELECT COUNT(*) FROM schema_migration WHERE name = '0082_no_readwise.sql'").fetchone()[0] == 0


# An earlier release asked these at every start (reading_outbox.purge, in create_app) and every scheduler tick
# (reading_outbox.due): 82 kept the tables, empty, so a rollback to it (scripts/rollback.sh, ADR 0037) found them
# answering. Migration 92 drops them once a release without the Readwise outbox is loam:previous.
PREVIOUS_RELEASE = (
    "SELECT o.*, s.integration_id FROM reading_outbox o JOIN integration_source s ON s.id = o.source_id WHERE o.state = 'failed'"
    " AND NOT EXISTS (SELECT 1 FROM item d WHERE d.source_id = o.source_id AND d.remote_key = 'doc:' || o.document_id)",
    "SELECT DISTINCT s.integration_id FROM reading_outbox o JOIN integration_source s ON s.id = o.source_id"
    " JOIN integration g ON g.id = s.integration_id LEFT JOIN reading_outbox_wait w ON w.integration_id = g.id"
    " WHERE o.state = 'pending' AND NOT (o.action != 'delete_document' AND EXISTS (SELECT 1 FROM reading_outbox d WHERE d.source_id = o.source_id"
    " AND d.document_id = o.document_id AND d.action = 'delete_document')) AND g.enabled = 1 AND g.health != 'needs_attention'"
    " AND (w.not_before IS NULL OR w.not_before <= '2026-11-12T00:00:00.000Z')",
)


def outbox_schema(c) -> list[tuple]:
    """What is left of the outbox: its tables, their indexes and the ids' sequence."""
    return [tuple(r) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name LIKE 'reading_outbox%'"
                                        " UNION ALL SELECT 'sequence', name FROM sqlite_sequence WHERE name LIKE 'reading_outbox%'")]


@pytest.mark.parametrize("built", ["new", "the owner's"])
def test_migration_92_drops_the_outbox_82_kept_for_a_rollback_and_nothing_else(settings, built):
    """Up to 91, the previous release's queries still answer, with nothing (82's promise to a rollback). 92 drops both
    tables, their indexes and their sequence, on a new database and on the owner's, and changes nothing else."""
    if built == "the owner's":
        owners_instance(settings.db_path)
    with closing(db.connect(settings.db_path)) as c:
        assert db.migrate(c, upto=91) == 91
        with db.write(c):  # the owner's outbox ran: its ids' sequence outlives its rows
            c.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('reading_outbox', 12)")
        assert [c.execute(q).fetchall() for q in PREVIOUS_RELEASE] == [[], []]
        assert sorted(outbox_schema(c)) == [("index", "reading_outbox_document"), ("index", "reading_outbox_document_delete"),
                                            ("index", "reading_outbox_highlight"), ("index", "reading_outbox_source"),
                                            ("sequence", "reading_outbox"), ("table", "reading_outbox"), ("table", "reading_outbox_wait")]
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'reading_outbox%'"
                                          " AND name NOT IN ('schema_migration', 'sqlite_sequence')")]
        before = {t: rows(c, t) for t in tables}
        sequences = c.execute("SELECT name, seq FROM sqlite_sequence WHERE name NOT LIKE 'reading_outbox%' ORDER BY name").fetchall()
        assert db.migrate(c, upto=92) == 92  # 92 alone: a later one may add a column (93 does)
        assert outbox_schema(c) == []
        assert {t: rows(c, t) for t in tables} == before
        assert c.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name").fetchall() == sequences
        for q in PREVIOUS_RELEASE:
            with pytest.raises(sqlite3.OperationalError, match="no such table: reading_outbox"):
                c.execute(q)


@pytest.mark.parametrize("table", ["reading_outbox", "reading_outbox_wait"])
def test_migration_92_refuses_while_the_outbox_holds_a_row_and_changes_nothing(tmp_path, table):
    """Nothing writes the outbox after 82, but a row there all the same isn't dropped with it: 92 stops, naming why.
    Once the row is looked at and gone, 92 runs."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=91) == 91
        iid, source = readwise_integration(c)
        with db.write(c):
            if table == "reading_outbox":
                c.execute("INSERT INTO reading_outbox (source_id, document_id, action, content, created_at) VALUES (?, ?, 'create', 'p', ?)",
                          (source["id"], SLOW, AT))
            else:
                c.execute("INSERT INTO reading_outbox_wait (integration_id, not_before, failures) VALUES (?, NULL, 0)", (iid,))
        before = outbox_schema(c), rows(c, table)
        with pytest.raises(sqlite3.IntegrityError, match="the Readwise highlight outbox holds a row"):
            db.migrate(c)
        assert (outbox_schema(c), rows(c, table)) == before
        assert c.execute("SELECT COUNT(*) FROM schema_migration WHERE name = '0092_no_reading_outbox.sql'").fetchone()[0] == 0
        assert c.execute("PRAGMA user_version").fetchone()[0] == 91
        with db.write(c):
            c.execute(f"DELETE FROM {table}")
        assert db.migrate(c) >= 92
        assert outbox_schema(c) == []
