"""Systemwide search: calendar events, kept current by the sync, against the published feed of
tests/fixtures/outlook_synthetic.ics (tests/test_integrations.py's IcsRemote)."""

from contextlib import closing
from datetime import date

import pytest

from conftest import rewind
from test_integrations import INT, NOW, IcsRemote, drive, sync, without
from loam import db, search

TODAY = date(2026, 10, 20)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def remote(monkeypatch, app):
    r = IcsRemote(monkeypatch)
    app.state.integrations.transport = r.transport
    app.state.integrations.clock = lambda: NOW
    return r


@pytest.fixture
def calendar(owner, remote, app):
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Work", "permission": "read"})
    iid = made.json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    return iid


def events(conn, q) -> list[dict]:
    return [h for g in search.find(conn, q, TODAY, reader=search.YOU) if g["kind"] == "event" for h in g["hits"]]


def test_a_word_only_in_a_description_or_a_location_is_found(calendar, conn):
    [hit] = events(conn, "blockers")  # the weekly standup's description: once, not once per week
    assert hit["snippet"] == ["…the wiki, bring your ", "blockers", "."]
    # Its next instance stands for it (the 20th is excluded): the one moved from the 27th to the 28th, as it now reads.
    assert (hit["title"], hit["event"]["start"][:10]) == ("Team standup (moved)", "2026-10-28")
    [hit] = events(conn, "basel")
    assert hit["title"] == "Conference" and hit["event"]["start"] == "2026-10-24"
    assert [g["kind"] for g in search.find(conn, "blockers", TODAY, reader=search.YOU)] == ["event"]


def test_an_event_the_sync_drops_leaves_and_a_hidden_calendar_or_a_disabled_integration_hides_them(owner, remote, calendar, conn, app):
    assert [h["title"] for h in events(conn, "port louis")] == ["Port Louis call"]
    remote.text = without(remote.text, "mauritius-call")  # gone from the feed: the sync deletes it
    sync(app, calendar)
    assert events(conn, "port louis") == []
    source = owner.get(f"{INT}/{calendar}").json()["sources"][0]
    assert owner.patch(f"{INT}/{calendar}/sources/{source['id']}", json={"visible": False}).status_code == 200
    assert events(conn, "basel") == []
    assert owner.patch(f"{INT}/{calendar}/sources/{source['id']}", json={"visible": True}).status_code == 200
    assert len(events(conn, "basel")) == 1
    assert owner.patch(f"{INT}/{calendar}", json={"enabled": False}).status_code == 200
    assert events(conn, "basel") == []


def test_an_edit_in_the_feed_changes_the_hits(remote, calendar, conn, app):
    remote.text = remote.text.replace("LOCATION:Basel", "LOCATION:Lugano")
    sync(app, calendar)
    assert events(conn, "basel") == [] and [h["title"] for h in events(conn, "lugano")] == ["Conference"]


def test_deleting_the_integration_takes_its_events_out(owner, calendar, conn):
    assert conn.execute("SELECT count(*) FROM search_doc WHERE kind = 'event'").fetchone()[0] > 0
    assert owner.delete(f"{INT}/{calendar}").status_code == 204
    assert conn.execute("SELECT count(*) FROM search_doc WHERE kind = 'event'").fetchone()[0] == 0


def test_rebuild_and_the_triggers_agree_on_events(calendar, conn):
    assert search.rebuild(conn) == 0
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'item'")}
    assert {f"search_event_{w}" for w in ("insert", "update", "delete")} <= names


def test_the_migration_indexes_the_events_already_synced(calendar, settings):
    with closing(db.connect(settings.db_path)) as conn:
        with db.write(conn):
            for kind, name in conn.execute("SELECT type, name FROM sqlite_master WHERE name LIKE 'search_event%'").fetchall():
                conn.execute(f"DROP {kind} {name}")
            conn.execute("DELETE FROM search_doc WHERE kind = 'event'")
        rewind(conn, 35)
        assert db.migrate(conn, upto=36) == 36
        assert len(events(conn, "blockers")) == 1
