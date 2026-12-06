"""Systemwide search: what loam keeps of email and chat messages (sender, subject, snippet; 30 days), kept
current by the sync and the purge, against the in-memory connector (tests/fake_channel.py)."""

from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from conftest import rewind
from test_inbound import fake, message, ready, sync  # noqa: F401 (fake: a fixture)
from loam import db, gateway, search

TODAY = date(2026, 10, 22)
UI = "/ui/api"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def mailbox(app, owner):
    acct = ready(app, owner, "owner@", "yours")
    message("1", "eve@example.org", "Quarterly numbers", "The spreadsheet with the kumquat figures is attached.")
    message("2", "ana@example.org", "Lunch?", "Thursday works for me.")
    sync(app, acct)
    return acct


def hits(conn, q) -> list[dict]:
    return [h for g in search.find(conn, q, TODAY, reader=search.YOU) if g["kind"] == "message" for h in g["hits"]]


def test_a_word_only_in_a_snippet_a_subject_or_a_sender_is_found(owner, mailbox, conn):
    [hit] = hits(conn, "kumquat")
    assert hit["title"] == "Quarterly numbers" and hit["snippet"][1] == "kumquat"
    assert hit["link"] == f"#/messages/{hit['id']}" and hit["message"]["account_id"] == mailbox  # in the message view
    assert [h["title"] for h in hits(conn, "quarterly")] == ["Quarterly numbers"]
    assert [h["title"] for h in hits(conn, "ana example")] == ["Lunch?"]
    # The page shows it even when it's older than the latest it lists: the owner's route for one message.
    one = owner.get(f"{UI}/accounts/{mailbox}/messages/{hit['id']}")
    assert one.status_code == 200 and one.json()["content"]["snippet"].startswith("The spreadsheet")
    assert owner.get(f"{UI}/accounts/{mailbox}/messages/999999").status_code == 404


def test_a_message_past_30_days_goes_with_the_purge(mailbox, conn):
    gateway.purge(conn, datetime.now(UTC) + timedelta(days=29))
    assert len(hits(conn, "kumquat")) == 1
    gateway.purge(conn, datetime.now(UTC) + timedelta(days=31))
    assert hits(conn, "kumquat") == []
    assert conn.execute("SELECT count(*) FROM search_doc WHERE kind = 'message'").fetchone()[0] == 0


def test_another_accounts_message_isnt_on_this_ones_page(app, owner, mailbox, conn):
    other = ready(app, owner, "team@", "shared")  # the fake's mailbox is every account's: it has its own copy
    [mine] = [h for h in hits(conn, "kumquat") if h["message"]["account_id"] == mailbox]
    assert owner.get(f"{UI}/accounts/{other}/messages/{mine['id']}").status_code == 404
    assert owner.get(f"{UI}/accounts/{mailbox}/messages/{mine['id']}").status_code == 200


def test_deleting_the_account_takes_its_messages_out(owner, mailbox, conn):
    assert owner.delete(f"{UI}/accounts/{mailbox}").status_code == 204
    assert hits(conn, "kumquat") == [] and search.rebuild(conn) == 0
    conn.execute("INSERT INTO search_fts (search_fts, rank) VALUES ('integrity-check', 1)")


def test_the_migration_indexes_the_messages_already_kept(mailbox, settings):
    with closing(db.connect(settings.db_path)) as conn:
        with db.write(conn):
            for kind, name in conn.execute("SELECT type, name FROM sqlite_master WHERE name LIKE 'search_message%'").fetchall():
                conn.execute(f"DROP {kind} {name}")
            conn.execute("DELETE FROM search_doc WHERE kind = 'message'")
        rewind(conn, 36)
        assert db.migrate(conn, upto=37) == 37
        assert len(hits(conn, "kumquat")) == 1
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'item'")}
        assert {f"search_message_{w}" for w in ("insert", "update", "delete")} <= names
