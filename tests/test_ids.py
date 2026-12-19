"""Identifiers are never reused (docs/DESIGN.md): ULIDs, or INTEGER PRIMARY KEY AUTOINCREMENT."""

import re
import sqlite3
from contextlib import closing

import pytest

from loam import db

# A row each table takes, given a parent id (:p, and :q for a second parent) where it needs one and a counter (:n) for
# unique columns.
ROWS = {
    "integration": "INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'x', 'read', 'x', 'x')",
    "integration_source": "INSERT INTO integration_source (integration_id, remote_id, name) VALUES (:p, 'r' || :n, 'x')",
    "item": "INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (:p, 'k' || :n, 'event', 'x', 'h', 'x')",
    "integration_log": "INSERT INTO integration_log (integration_id, at, trigger, action, outcome) VALUES (:p, 'x', 'schedule', 'sync', 'ok')",
    "tag": "INSERT INTO tag (key, display) VALUES ('t' || :n, 't')",
    "login_attempt": "INSERT INTO login_attempt (at, success) VALUES ('x', 0)",
    "recovery_code": "INSERT INTO recovery_code (code_hash, created_at) VALUES ('x', 'x')",
    "stored_secret": "INSERT INTO stored_secret (name, value_enc, saved_at) VALUES ('N' || :n, 'x', 'x')",
    # A year back and more: the audits' delete triggers let only the purge's rows go (migrations 109, 110)
    "secret_log": "INSERT INTO secret_log (at, secret_id, name, action) VALUES ('2000-01-01T00:00:00.000Z', 1, 'N', 'saved')",
    "destination_log": "INSERT INTO destination_log (at, integration_id, name, action, fields) VALUES ('2000-01-01T00:00:00.000Z', 1, 'N', 'changed', 'config.url')",
    "agent": "INSERT INTO agent (name, can_read, can_write, created_at, modified_at) VALUES ('a' || :n, 1, 0, 'x', 'x')",
    "api_token": "INSERT INTO api_token (agent_id, prefix, token_hash, created_at) VALUES (:p, 'x', 'h' || :n, 'x')",
    "feed": "INSERT INTO feed (name, prefix, token_hash, token_enc, created_at) VALUES ('x', 'x', 'h' || :n, 'x', 'x')",
    "agent_run": "INSERT INTO agent_run (agent_id, version, trigger, started_at, expires_at) VALUES (:p, 1, 'manual', 'x', 'x')",
    "orchestrator_token": "INSERT INTO orchestrator_token (prefix, token_hash, created_at) VALUES ('x', 'h' || :n, 'x')",
    "mention": "INSERT INTO mention (agent_id, thread_id, ref, created_at) VALUES (:p, 'g', 'r' || :n, 'x')",
    "inbox_item": "INSERT INTO inbox_item (agent_id, kind, goal_id, author_id, chain_depth, created_at) VALUES (:p, 'mention', 'g', 0, 0, 'x')",
    "recipient": "INSERT INTO recipient (agent_id, channel, address, created_at) VALUES (0, 'email', 'a' || :n, 'x')",
    "outbox": "INSERT INTO outbox (agent_id, account_id, recipients_json, body, content_hash, reason, created_at)"
              " VALUES (:p, :q, '[]', 'b', 'h', 'r', 'x')",
    "gateway_log": "INSERT INTO gateway_log (at, agent_id, account_id, channel, action, recipients_json, content_hash, by_id)"
                   " VALUES ('x', 1, 1, 'email', 'sent', '[]', 'h', 1)",
    "gateway_stop": "INSERT INTO gateway_stop (at, stopped, by_id) VALUES ('x', 1, 0)",
    "share_link": "INSERT INTO share_link (item_id, token_hash, created_at, expires_at, html) VALUES (:p, 'h' || :n, 'x', 'x', '')",
    "briefing": "INSERT INTO briefing (date, agent_id, inputs_json, payload_json, html, text, status, created_at)"
                " VALUES ('d', 1, '{}', '{}', 'h', 't', 'sent', 'x')",
    "search_doc": "INSERT INTO search_doc (kind, ref, title, body) VALUES ('goal', 'r' || :n, 't', 'b')",
    "memory_log": "INSERT INTO memory_log (at, agent_id, action, outcome) VALUES ('x', 1, 'recall', 'ok')",
    "note_log": "INSERT INTO note_log (at, agent_id, vault_id, path, action, commit_sha) VALUES ('x', 1, 1, 'p', 'create', 's')",
    "run_change": "INSERT INTO run_change (run_id, kind, ref, action, created_at) VALUES (1, 'goal', :n, 'created', 'x')",
    "memory": "INSERT INTO memory (agent_id, source, level, created_at, text) VALUES (1, 'comment', 0, 'x', 't')",
    "meeting_file": "INSERT INTO meeting_file (item_id, vault_id, path, content_hash, region_sha, state, at) VALUES (:p, :q, 'p', 'h', 's', 'written', 'x')",
    "briefing_config": "INSERT INTO briefing_config (config_json, created_at, created_by) VALUES ('{}', 'x', 0)",
    "briefing_template": "INSERT INTO briefing_template (name, created_at, archived_at) VALUES ('t' || :n, 'x', 'x')",
    "briefing_trial": "INSERT INTO briefing_trial (agent_id, date, config_json, status, created_at, expires_at) VALUES (1, 'd', '{}', 'done', 'x', 'x')",
    "reader_inbox_failed": "INSERT INTO reader_inbox_failed (integration_id, uid, reason, at) VALUES (:p, 'u' || :n, 'r', 'x')",
    "contact_review": "INSERT INTO contact_review (moment_json, candidates_json, author_id, created_at) VALUES ('{}', '[]', 1, 'x')",
    "memory_conclusion": "INSERT INTO memory_conclusion (ref, contact_ids, made_at) VALUES ('r' || :n, '[]', 'x')",
    "contact_merge": "INSERT INTO contact_merge (kept_id, removed_id, merged_at, fields_json, moved_json) VALUES ('k', 'r' || :n, 'x', '{}', '{}')",
    "skill": "INSERT INTO skill (name, created_at) VALUES ('s' || :n, 'x')",
    "skill_version": "INSERT INTO skill_version (skill_id, version, description, size, file_count, has_scripts, created_at)"
                     " VALUES (:p, :n, 'd', 0, 0, 0, 'x')",
    "unplanned": "INSERT INTO unplanned (source, key, title, created_at) VALUES ('s', 'k' || :n, 't', 'x')",
    "highlight_review": "INSERT INTO highlight_review (item_id, due, interval_days, reviewed_on) VALUES (:p, 'd', 7, 'd')",
    "review_day": "INSERT INTO review_day (day, items_json) VALUES ('d' || :n, '[]')",
    "highlight_favorite": "INSERT INTO highlight_favorite (item_id, created_at) VALUES (:p, 'x')",
    "user_md": "INSERT INTO user_md (body, author_id, created_at) VALUES ('b', 0, 'x')",
    "user_md_suggestion": "INSERT INTO user_md_suggestion (operations_json, reason, facts_json, agent_id, created_at) VALUES ('[]', 'r', '[]', 1, 'x')",
    "memory_episode": "INSERT INTO memory_episode (run_id, agent_id, kept_at) VALUES (:n, 1, 'x')",
    "memory_message": "INSERT INTO memory_message (ref, session, source, level, created_at, kept_at) VALUES ('r' || :n, 's', 'comment', 0, 'x', 'x')",
    "memory_dream": "INSERT INTO memory_dream (at, outcome) VALUES ('x', 'scheduled')",
    "push_token": "INSERT INTO push_token (integration_id, prefix, token_hash, created_at) VALUES (:p, 'x', 'h' || :n, 'x')",
    "ingest_job": "INSERT INTO ingest_job (name, agent_id, sources_json, created_at, updated_at) VALUES ('j' || :n, :p, '[]', 'x', 'x')",
    "ingest": "INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, at) VALUES (:p, :n, 1, 1, 'p', 's', 'filed', 'x')",
    "note_reading": "INSERT INTO note_reading (vault_id, path, document_id, at) VALUES (1, 'p', 'd', 'x')",
    "lint_job": "INSERT INTO lint_job (vault_id, agent_id, created_at, updated_at) VALUES (:p, :q, 'x', 'x')",
    "note_organise": "INSERT INTO note_organise (vault_id, agent_id, asked_at) VALUES (1, 1, 'x')",
    "desk_spark": "INSERT INTO desk_spark (code, name, brief_json, created_at) VALUES ('C' || :n, 'x', '{}', 'x')",
    "desk_edition": "INSERT INTO desk_edition (spark_id, date, is_first, quiet, items_read, left_out, agent_id, created_at)"
                    " VALUES (:p, 'd' || :n, 1, 1, 0, 0, 1, 'x')",
    "desk_story": "INSERT INTO desk_story (edition_id, slot, position, document_id, headline, title) VALUES (:p, 'left_out', :n, 'd', 'h', 't')",
    "desk_event": "INSERT INTO desk_event (spark_id, kind, created_at) VALUES (:p, 'wanted', 'x')",
    "chat_group": "INSERT INTO chat_group (name, created_at) VALUES ('g' || :n, 'x')",
    "desk_draft": "INSERT INTO desk_draft (conversation_id, created_at, updated_at) VALUES ('c' || :n, 'x', 'x')",
    "desk_fetch": "INSERT INTO desk_fetch (spark_id, day, url, created_at) VALUES (:p, 'd', 'u', 'x')",
    "lint": "INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, outcome, at) VALUES (:p, :n, 1, 1, 'p', 's', 'orphan', 'fixed', 'x')",
    "github_allowance": "INSERT INTO github_allowance (agent_id, source_id, kind, created_at) VALUES (:p, :q, 'POST /k' || :n, 'x')",
    "private_rule": "INSERT INTO private_rule (kind, keyword, created_at) VALUES ('event', 'k' || :n, 'x')",
    "refusal_dismissal": "INSERT INTO refusal_dismissal (log, log_id, dismissed_at) VALUES ('gateway', :n, 'x')",
    "password_reset": "INSERT INTO password_reset (requested_at, ip) VALUES ('x', 'x')",
    "webhook_target": "INSERT INTO webhook_target (name, host, url_enc, secret_enc, event, created_at, modified_at) VALUES ('t', 'h', 'u', 's', 'goal.done', 'x', 'x')",
    "webhook_delivery": "INSERT INTO webhook_delivery (target_id, msg_id, event, body, created_at, next_at) VALUES (:p, 'm' || :n, 'ping', '{}', 'x', 'x')",
    "hook_call": "INSERT INTO hook_call (integration_id, content, content_hash, created_at) VALUES (:p, '{}', 'h', 'x')",
}
PARENT = {"hook_call": "integration", "integration_source": "integration", "item": "integration_source", "integration_log": "integration", "api_token": "agent",
          "agent_run": "agent", "mention": "agent", "inbox_item": "agent", "outbox": ("agent", "integration"), "share_link": "item",
          "meeting_file": ("item", "integration"), "reader_inbox_failed": "integration",
          "skill_version": "skill", "highlight_review": "item", "highlight_favorite": "item", "push_token": "integration",
          "ingest_job": "agent", "ingest": "ingest_job", "lint_job": ("integration", "agent"), "lint": "lint_job",
          "desk_edition": "desk_spark", "desk_story": "desk_edition", "desk_event": "desk_spark",
          "desk_fetch": "desk_spark", "github_allowance": ("agent", "integration_source"), "webhook_delivery": "webhook_target"}


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def test_every_integer_key_is_autoincrement(conn):
    """A new table with a reusable INTEGER PRIMARY KEY fails here, and so does one the test below doesn't cover.
    The single-row tables (id = 1: the owner, the instance's settings, the setup link's token, the backups' settings, the release check, the update it asked for) are the exception, as are the Reader's inbox
    and a hook's standing allowance, each keyed by its integration's id (one row per integration, never an id of its own), and a kept message, keyed
    by its message's item id (AUTOINCREMENT there: never another's); and so are the shadow tables
    of a virtual table (FTS5's): its own bookkeeping, no loam id."""
    tables = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall()
    shadow = {r[0] for r in conn.execute("SELECT name FROM pragma_table_list WHERE type = 'shadow'")}
    tables = [(name, sql) for name, sql in tables if name not in shadow]
    reusable = [name for name, sql in tables if re.search(r"\bINTEGER PRIMARY KEY\b(?! AUTOINCREMENT)", sql) and name not in ("owner", "instance", "setup_token", "backup", "release_check", "release_update", "reader_inbox", "hook_allowance", "kept_message")]
    assert reusable == []
    assert {name for name, sql in tables if "AUTOINCREMENT" in sql} == set(ROWS)


@pytest.mark.parametrize("table", sorted(ROWS))
def test_a_deleted_rows_id_is_never_handed_out_again(conn, table):
    counter = iter(range(100))

    def add(t: str) -> int:
        parents = PARENT.get(t, ())
        p, q = ([add(x) for x in ([parents] if isinstance(parents, str) else parents)] + [None, None])[:2]
        return conn.execute(ROWS[t], {"p": p, "q": q, "n": next(counter)}).lastrowid

    first = add(table)
    newest = add(table)
    conn.execute(f"DELETE FROM {table} WHERE id = ?", (newest,))
    assert add(table) > newest > first


def test_an_outside_key_keeps_its_item_after_the_item_is_deleted_and_never_names_another(conn):
    """reading_origin: a way in's key for a document or highlight of the library, kept after the item goes (a
    tombstone, as reader_feed_entry), so the key is never brought again and never made to name another id."""
    add = lambda sql, *args: conn.execute(sql, args).lastrowid  # noqa: E731
    g = add("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('library', 'x', 'read_write', 'x', 'x')")
    s = add("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'library', 'x')", g)
    add("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, 'doc:01a', 'reading', 'x', 'h', 'x')", s)
    conn.execute("INSERT INTO reading_origin (source_id, way, natural_key, item_key, at) VALUES (?, 'kindle', 'B0EXAMPLE1', 'doc:01a', 'x')", (s,))
    conn.execute("DELETE FROM item WHERE remote_key = 'doc:01a'")
    assert conn.execute("SELECT item_key FROM reading_origin WHERE way = 'kindle' AND natural_key = 'B0EXAMPLE1'").fetchone()[0] == "doc:01a"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO reading_origin (source_id, way, natural_key, item_key, at) VALUES (?, 'kindle', 'B0EXAMPLE1', 'doc:01b', 'x')", (s,))


def test_migrations_rebuild_a_table_without_losing_the_rows_that_point_at_it(tmp_path, monkeypatch):
    """Foreign keys are off while a migration runs (a rebuild drops the old table, which would otherwise cascade)
    and checked before it commits: one that leaves a row pointing at nothing is rolled back."""
    scripts = tmp_path / "migrations"
    scripts.mkdir()
    (scripts / "0001_tables.sql").write_text(
        "CREATE TABLE parent (id INTEGER PRIMARY KEY);"
        "CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER NOT NULL REFERENCES parent (id) ON DELETE CASCADE);"
        "INSERT INTO parent VALUES (1); INSERT INTO child VALUES (1, 1);")
    (scripts / "0002_rebuild.sql").write_text(
        "CREATE TABLE parent_new (id INTEGER PRIMARY KEY AUTOINCREMENT); INSERT INTO parent_new SELECT id FROM parent;"
        "DROP TABLE parent; ALTER TABLE parent_new RENAME TO parent;")
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "m.db"))) as c:
        assert db.migrate(c) == 2
        assert c.execute("SELECT count(*) FROM child").fetchone()[0] == 1  # not cascaded away by the DROP
        (scripts / "0003_orphan.sql").write_text("DELETE FROM parent;")
        with pytest.raises(RuntimeError, match="Migration 3 left rows pointing at nothing"):
            db.migrate(c)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 2
        assert c.execute("SELECT count(*) FROM parent").fetchone()[0] == 1  # rolled back
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO child VALUES (2, 99)")
        # A row already pointing at nothing isn't the doing of a migration that adds a foreign key column to its table,
        # though that renumbers the table's foreign keys.
        (scripts / "0003_orphan.sql").unlink()
        c.rollback()  # the refused insert's transaction: a pragma inside one does nothing
        c.execute("PRAGMA foreign_keys=OFF")
        with db.write(c):
            c.execute("INSERT INTO child VALUES (3, 42)")
        (scripts / "0004_other.sql").write_text("ALTER TABLE child ADD COLUMN other_id INTEGER REFERENCES parent (id) ON DELETE SET NULL;")
        assert db.migrate(c) == 4
        # That row broken through a second column to the same parent is this migration's doing, and refused.
        (scripts / "0005_other_orphan.sql").write_text("UPDATE child SET other_id = 77 WHERE id = 3;")
        with pytest.raises(RuntimeError, match="Migration 5 left rows pointing at nothing"):
            db.migrate(c)
        assert c.execute("SELECT other_id FROM child WHERE id = 3").fetchone()[0] is None  # rolled back


def test_a_contacts_id_merged_or_deleted_is_never_a_contacts_again(conn):
    """Contacts' ids are ULIDs, some sent by the client (ADR 0065): a deleted contact's id stays as a tombstone, a
    merged-away one's as an alias, and the store refuses a contact under either, whichever path writes it."""
    from loam import contacts
    new = "INSERT INTO contact (id, name, created_at, modified_at, created_by_id, modified_by_id) VALUES (?, 'x', 'x', 'x', 0, 0)"
    deleted, merged, kept = "01JQZ0V3K6Y8J2M4N5P6Q7R8S1", "01JQZ0V3K6Y8J2M4N5P6Q7R8S2", "01JQZ0V3K6Y8J2M4N5P6Q7R8S3"
    for contact_id in (deleted, merged, kept):
        conn.execute(new, (contact_id,))
    contacts.delete(conn, deleted)
    conn.execute("DELETE FROM contact WHERE id = ?", (merged,))
    conn.execute("INSERT INTO contact_alias (id, contact_id, merge_id) VALUES (?, ?, 1)", (merged, kept))
    for contact_id in (deleted, merged):
        with pytest.raises(sqlite3.IntegrityError, match="never a contact's again"):
            conn.execute(new, (contact_id,))
    with pytest.raises(sqlite3.IntegrityError):  # a tombstone keeps nothing but the id
        conn.execute("INSERT INTO contact_alias (id, name) VALUES ('01JQZ0V3K6Y8J2M4N5P6Q7R8S4', 'x')")
