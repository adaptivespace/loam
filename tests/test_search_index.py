"""Systemwide search: the index, its upkeep, and the owner's route."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from loam import cli, comments, contacts, db, goals, search
from loam.agents import OWNER_ID as ME

TODAY = date(2026, 10, 20)
UI = "/ui/api"


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def add(conn, title, horizon="day", d=TODAY, **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d if horizon not in (None, "life") else None, **extra}, ME)[0]


def found(conn, q, kind=None) -> list[str]:
    """The titles found, of one kind or all, in the order shown."""
    return [h["title"] for g in search.find(conn, q, TODAY, reader=search.YOU) if kind in (None, g["kind"]) for h in g["hits"]]


def kinds(conn, q) -> dict[str, list[str]]:
    return {g["kind"]: [h["id"] for h in g["hits"]] for g in search.find(conn, q, TODAY, reader=search.YOU)}


# --- what's found ----------------------------------------------------------------------------------------------------------


def test_a_word_only_in_a_notes_a_comment_or_a_contacts_history_is_found(conn):
    trip = add(conn, "Trip", notes_md="Pack the snorkel and the passports")
    talk = add(conn, "Talk")
    note, _ = comments.add(conn, talk["id"], "She mentioned the marmalade recipe", ME)
    ana, _ = contacts.create(conn, {"name": "Ana Lima", "context_md": "", "tags": []}, ME)
    contacts.add_entry(conn, ana["id"], TODAY, "Coffee; she is moving to Lisbon", ME)
    assert kinds(conn, "snorkel") == {"goal": [trip["id"]]}
    assert kinds(conn, "marmalade") == {"comment": [note["id"]]}
    assert kinds(conn, "lisbon") == {"contact": [ana["id"]]}
    [group] = search.find(conn, "marmalade", TODAY, reader=search.YOU)
    assert group["hits"][0]["title"] == "Talk" and group["hits"][0]["goal"]["id"] == talk["id"]  # under its goal
    assert search.find(conn, "lisbon", TODAY, reader=search.YOU)[0]["hits"][0]["link"] == f"#/contacts/{ana['id']}"


def test_words_are_prefixes_all_required_any_case_and_accent(conn):
    add(conn, "Call mum about München")
    add(conn, "Call the plumber")
    assert found(conn, "CAL mu") == ["Call mum about München"]
    assert found(conn, "munchen") == found(conn, "MÜNCHEN") == ["Call mum about München"]
    assert sorted(found(conn, "call")) == ["Call mum about München", "Call the plumber"]
    assert found(conn, "plumbers") == []


@pytest.mark.parametrize("q", ['"', 'call"', "NOT call", "call OR", "-call", "call*", "title:call", "(call", "a AND", "^call", "NEAR(call)"])
def test_whatever_is_typed_is_words_never_syntax(conn, q):
    add(conn, "Call mum")
    assert found(conn, q) in ([], ["Call mum"])


def test_nothing_to_search_finds_nothing(conn):
    add(conn, "Call mum")
    assert search.find(conn, " -- ", TODAY, reader=search.YOU) == [] and search.match_expression("¿?") is None


def test_a_snippet_marks_the_words_found(conn):
    add(conn, "Trip", notes_md="Pack the snorkel and the passports")
    [hit] = search.find(conn, "snork", TODAY, reader=search.YOU)[0]["hits"]
    assert hit["snippet"] == ["Pack the ", "snorkel", " and the passports"]
    [hit] = search.find(conn, "trip", TODAY, reader=search.YOU)[0]["hits"]  # found by its title: its notes' start, nothing marked
    assert hit["snippet"] == ["Pack the snorkel and the passports"]


def test_a_snippet_is_the_first_passage_with_a_word_of_the_query():
    words = " ".join(f"w{i}" for i in range(40))
    assert search.snippet(f"{words} Zebra crossing {words}", "zeb") == ["…w36 w37 w38 w39 ", "Zebra", " crossing w0 w1 w2 w3 w4 w5 w6 w7 w8 w9…"]
    assert search.snippet("München\n\nis  nice; MUNCHEN too", "munchen") == ["", "München", " is nice; ", "MUNCHEN", " too"]  # any accent
    assert search.snippet("ab, cd", "ab cd") == ["", "ab", ", ", "cd", ""]
    assert search.snippet("Bring your blockers.\n", "blockers") == ["Bring your ", "blockers", "."]  # the end, as it is
    assert search.snippet(words, "nowhere") == [" ".join(f"w{i}" for i in range(16)) + "…"]  # no match: the start
    assert search.snippet("a b", "a") == ["", "a", " b"]  # one letter: the word itself, not a prefix
    assert search.snippet("", "x") == search.snippet("  \n", "x") == []


def test_a_snippet_looks_only_so_far(monkeypatch):
    monkeypatch.setattr(search, "SNIPPET_SCAN", 10)
    assert search.snippet(" ".join(["w"] * 20 + ["zebra"]), "zebra") == [" ".join(["w"] * 16) + "…"]


def test_a_title_counts_more_and_then_the_newest_first(conn):
    body = add(conn, "Errands", notes_md="Buy a kettle")
    title = add(conn, "Kettle")
    older, newer = add(conn, "Lamp one"), add(conn, "Lamp two")
    assert kinds(conn, "kettle")["goal"] == [title["id"], body["id"]]
    assert kinds(conn, "lamp")["goal"] == [newer["id"], older["id"]]
    goals.update(conn, older["id"], {"title": "Lamp uno"}, ME)  # as long as before: as good a match, newer now
    assert kinds(conn, "lamp")["goal"] == [older["id"], newer["id"]]


def test_at_most_eight_of_each_kind_and_hidden_ones_make_way(conn, monkeypatch):
    monkeypatch.setattr(search, "_BATCH", 3)  # so the hidden ones fill whole batches
    for i in range(12):
        add(conn, f"Report {i}")
    live = add(conn, "Report wanted")
    gone = [add(conn, f"Report gone {i}") for i in range(7)]  # the newest, so the first candidates
    for c in [add(conn, f"Comment host {i}") for i in range(5)]:
        comments.add(conn, c["id"], "report attached", ME)
    for g in gone:
        goals.update(conn, g["id"], {"notes_md": "report"}, ME)  # the best candidates, then deleted
        goals.delete(conn, g["id"], ME)
    hits = kinds(conn, "report")
    assert len(hits["goal"]) == 8 and live["id"] in hits["goal"] and not {g["id"] for g in gone} & set(hits["goal"])
    assert len(hits["comment"]) == 5
    assert len(search.find(conn, "report", TODAY, limit=2, reader=search.YOU)[0]["hits"]) == 2


def test_a_recurring_goal_is_found_once_as_its_current_occurrence(conn):
    standup = add(conn, "Standup notes", d=date(2026, 9, 1), recur={"freq": "daily"})
    goals.update(conn, f"recurrence:{standup['_series']}:2026-10-25", {"title": "Standup notes, changed"}, ME, apply="following")
    [hit] = search.find(conn, "standup", TODAY, reader=search.YOU)[0]["hits"]  # two segments match: one hit
    assert hit["id"] == f"recurrence:{standup['_series']}:2026-10-20" and hit["goal"]["recurring"]


def test_a_series_is_found_once_even_across_batches(conn, monkeypatch):
    standup = add(conn, "Standup notes", d=date(2026, 9, 1), recur={"freq": "daily"})
    goals.update(conn, f"recurrence:{standup['_series']}:2026-10-25", {"title": "Standup notes, changed"}, ME, apply="following")
    monkeypatch.setattr(search, "_BATCH", 1)  # each segment in a batch of its own
    assert len(search.find(conn, "standup", TODAY, reader=search.YOU)[0]["hits"]) == 1


# --- kept current ----------------------------------------------------------------------------------------------------------


def test_an_edit_changes_the_hits_at_once_and_a_deleted_goal_goes(conn):
    g = add(conn, "Trip", notes_md="snorkel")
    goals.update(conn, g["id"], {"notes_md": "flippers"}, ME)
    assert found(conn, "snorkel") == [] and found(conn, "flippers") == ["Trip"]
    note, _ = comments.add(conn, g["id"], "marmalade", ME)
    goals.delete(conn, g["id"], ME)
    assert found(conn, "flippers") == found(conn, "marmalade") == []  # its thread goes with it
    goals.restore(conn, g["id"], ME)
    assert found(conn, "flippers") == found(conn, "marmalade") == ["Trip"]
    comments.edit(conn, note["id"], "jam", ME)
    assert found(conn, "marmalade") == [] and found(conn, "jam") == ["Trip"]
    comments.remove(conn, note["id"], ME)
    assert found(conn, "jam") == []
    goals.delete(conn, g["id"], ME)
    goals.purge_deleted(conn, older_than=goals.timedelta(0))
    assert conn.execute("SELECT count(*) FROM search_doc").fetchone()[0] == 0


def test_a_contacts_details_and_history_keep_its_document_current(conn):
    ana, _ = contacts.create(conn, {"name": "Ana", "company": "Acme", "context_md": "", "tags": []}, ME)
    entry, _ = contacts.add_entry(conn, ana["id"], TODAY, "Lisbon", ME)
    contacts.update(conn, ana["id"], {"company": "Initech"}, ME)
    assert found(conn, "acme") == [] and found(conn, "initech lisbon") == ["Ana"]
    contacts.edit_entry(conn, entry["id"], {"text": "Porto"}, ME)
    assert found(conn, "lisbon") == [] and found(conn, "porto") == ["Ana"]
    contacts.remove_entry(conn, entry["id"], ME)
    assert found(conn, "porto") == []
    contacts.add_entry(conn, ana["id"], TODAY, "Madrid", ME)
    contacts.delete(conn, ana["id"])  # its history goes by ON DELETE CASCADE
    assert conn.execute("SELECT count(*) FROM search_doc").fetchone()[0] == 0


def test_every_source_table_has_its_triggers(conn):
    """A migration that rebuilds a table drops its triggers: it must create them again. Every kind search finds has its
    three on its source table (article, highlight, event and message all on `item`), and so do a contact's history and
    search_doc itself. The set is exact, from search.KINDS: a kind added without its triggers fails here, and so does a
    search trigger this test doesn't know of, so none goes unchecked (the fast gate runs this)."""
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'search%'")}
    sources = (*search.KINDS, "contact_entry", "doc")
    assert names == {f"search_{source}_{w}" for source in sources for w in ("insert", "update", "delete")}


def test_a_source_table_rebuilds_with_the_search_objects_set_aside(conn):
    """The procedure migration 34's note and ADR 0017 give for rebuilding a source table: the usual rebuild fails while a
    view reads the table; with every search_% view and trigger kept, dropped and created again, it works."""
    ana, _ = contacts.create(conn, {"name": "Ana", "context_md": "", "tags": []}, ME)
    contacts.add_entry(conn, ana["id"], TODAY, "Lisbon", ME)
    conn.commit()
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'contact_entry'").fetchone()[0]
    rebuild = (f"{sql.replace('CREATE TABLE contact_entry', 'CREATE TABLE contact_entry_new', 1)};"
               " INSERT INTO contact_entry_new SELECT * FROM contact_entry; DROP TABLE contact_entry;"
               " ALTER TABLE contact_entry_new RENAME TO contact_entry;")
    with pytest.raises(sqlite3.OperationalError, match="error in view search_contact"):
        conn.executescript(f"BEGIN; {rebuild} COMMIT;")
    conn.rollback()
    kept = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE type IN ('view', 'trigger') AND name LIKE 'search\\_%' ESCAPE '\\'"
                        " ORDER BY type = 'trigger'").fetchall()  # views first
    drops = "".join(f"DROP {kind} {name}; " for kind, name, _ in kept)
    conn.executescript(f"BEGIN; {drops}{rebuild} {''.join(f'{s}; ' for _, _, s in kept)}COMMIT;")
    test_every_source_table_has_its_triggers(conn)
    contacts.add_entry(conn, ana["id"], TODAY, "Porto", ME)
    assert found(conn, "lisbon porto") == ["Ana"] and search.rebuild(conn) == 0


def test_moving_a_history_entry_to_another_day_keeps_the_document_current(conn):
    """An entry's day orders the contact's history in its document: changing only the day rewrites it, so the daily
    rebuild finds nothing to fix (and logs nothing)."""
    ana, _ = contacts.create(conn, {"name": "Ana", "context_md": "", "tags": []}, ME)
    first, _ = contacts.add_entry(conn, ana["id"], date(2026, 10, 1), "Lisbon", ME)
    contacts.add_entry(conn, ana["id"], date(2026, 10, 2), "Porto", ME)
    contacts.edit_entry(conn, first["id"], {"day": date(2026, 10, 3)}, ME)
    assert search.rebuild(conn) == 0


def test_the_daily_purge_says_when_the_rebuild_fixed_anything(app, settings, caplog):
    with closing(db.connect(settings.db_path)) as c:
        add(c, "Alpha", notes_md="one")
        with db.write(c):
            c.execute("DELETE FROM search_doc")
    with caplog.at_level("WARNING", logger="loam"):
        app.state.scheduler._purge()
        app.state.scheduler._purge()  # the second finds nothing to fix: no warning
    assert [r.getMessage() for r in caplog.records if "search index" in r.getMessage()] == ["search index: rebuild fixed 1 documents"]


def test_the_index_matches_its_data(conn):
    """FTS5's own check of the index against search_doc, after every kind of write."""
    g = add(conn, "Trip", notes_md="snorkel")
    comments.add(conn, g["id"], "jam", ME)
    ana, _ = contacts.create(conn, {"name": "Ana", "context_md": "x", "tags": []}, ME)
    contacts.add_entry(conn, ana["id"], TODAY, "Porto", ME)
    goals.update(conn, g["id"], {"title": "Trip 2"}, ME)
    goals.delete(conn, g["id"], ME)
    conn.execute("INSERT INTO search_fts (search_fts, rank) VALUES ('integrity-check', 1)")


def test_rebuild_fixes_what_differs_and_only_that(conn):
    a, b = add(conn, "Alpha", notes_md="one"), add(conn, "Beta")
    ana, _ = contacts.create(conn, {"name": "Ana", "context_md": "", "tags": []}, ME)
    assert search.rebuild(conn) == 0
    with db.write(conn):
        conn.execute("DELETE FROM search_doc WHERE ref = ?", (a["id"],))  # missing
        conn.execute("UPDATE search_doc SET body = 'stale' WHERE ref = ?", (b["id"],))  # changed
        conn.execute("INSERT INTO search_doc (kind, ref, title, body) VALUES ('goal', 'gone', 'Gamma', '')")  # left over
        conn.execute("INSERT INTO search_doc (kind, ref, title, body) VALUES ('retired', 'x', 'Delta', '')")  # a kind no more
    assert search.rebuild(conn) == 4
    assert found(conn, "alpha") == ["Alpha"] and found(conn, "stale") == found(conn, "gamma") == found(conn, "delta") == []
    assert found(conn, "ana") == ["Ana"] and search.rebuild(conn) == 0


def test_the_migration_indexes_an_existing_database(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as conn:
        assert db.migrate(conn, upto=33) == 33
        g = add(conn, "Old goal", notes_md="heirloom")
        with db.write(conn):  # as a comment, a contact and its history were stored then: loam's code writes and reads today's columns
            conn.execute("INSERT INTO comment (id, goal_id, author_id, body_md, created_at) VALUES ('C', ?, ?, 'vintage', 'x')", (g["id"], ME))
            conn.execute("INSERT INTO contact (id, name, created_at, modified_at, created_by_id, modified_by_id) VALUES ('A', 'Ana', 'x', 'x', ?, ?)", (ME, ME))
            conn.execute("INSERT INTO contact_entry (id, contact_id, day, text, author_id, created_at) VALUES ('E', 'A', ?, 'antique', ?, 'x')",
                         (TODAY.isoformat(), ME))
        db.migrate(conn)
        assert kinds(conn, "heirloom") == {"goal": [g["id"]]}
        assert found(conn, "vintage") == ["Old goal"] and found(conn, "antique") == ["Ana"]


def test_a_restore_rebuilds_the_index(conn, tmp_path):
    add(conn, "Kept", notes_md="heirloom")
    backup = cli.backup(conn, str(tmp_path / "b.db"))
    with closing(db.connect(str(backup))) as b, db.write(b):
        b.execute("DELETE FROM search_doc")  # an index that disagrees with its data
    add(conn, "Replaced")
    cli.restore(conn, str(backup))
    assert found(conn, "heirloom") == ["Kept"] and found(conn, "replaced") == []


# --- the route -------------------------------------------------------------------------------------------------------------


def test_the_route_groups_the_hits_with_their_snippets(owner):
    g = owner.post(f"{UI}/goals", json={"title": "Trip", "horizon": "day", "date": "2026-10-20", "notes_md": "snorkel"}).json()
    owner.post(f"{UI}/goals/{g['id']}/comments", json={"body_md": "the snorkel is packed"})
    owner.post(f"{UI}/contacts", json={"name": "Snorkel shop"})
    r = owner.get(f"{UI}/search", params={"q": "snorkel"})
    assert r.status_code == 200
    groups = r.json()["groups"]
    assert [x["kind"] for x in groups] == ["goal", "comment", "contact"]
    assert groups[0]["hits"][0]["goal"]["id"] == g["id"] and groups[0]["hits"][0]["snippet"] == ["", "snorkel", ""]
    assert groups[1]["hits"][0]["snippet"] == ["the ", "snorkel", " is packed"]
    assert owner.get(f"{UI}/search", params={"q": ""}).status_code == 422
    assert owner.get(f"{UI}/search", params={"q": "x" * 201}).status_code == 422


def test_the_route_is_yours_alone(app, mint):
    """Agents search through their own route, narrowed to what they may read (tests/test_search_agents.py)."""
    token = mint("assistant", "read", "write", "contacts")["token"]
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as stranger:
        assert stranger.get(f"{UI}/search", params={"q": "x"}).status_code == 401
        bearer = {"Authorization": f"Bearer {token}"}
        assert stranger.get(f"{UI}/search", params={"q": "x"}, headers=bearer).status_code == 401
