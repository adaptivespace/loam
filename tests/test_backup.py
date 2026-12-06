import errno
import io
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import date
from importlib.resources import files

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from loam import cli, comments, db, goals, recurrence, skills
from loam.app import accept_rollback, create_app, rollback_marker, start_database
from loam.agents import OWNER_ID as ME

OCT20 = date(2026, 10, 20)
WINDOW = "/ui/api/goals?horizon=day&from=2026-10-20&to=2026-10-23"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def data(owner, conn):
    """A goal with a tag, a soft-deleted one, a daily series with a done occurrence, and comments on both kinds."""
    plan = goals.create(conn, {"title": "Plan Q4 #work", "horizon": "day", "date": OCT20}, ME)[0]
    gone = goals.create(conn, {"title": "Dropped", "horizon": "day", "date": OCT20}, ME)[0]
    goals.delete(conn, gone["id"], ME)
    standup = goals.create(conn, {"title": "Standup", "horizon": "day", "date": OCT20, "recur": {"freq": "daily"}}, ME)[0]
    oct21 = recurrence.occurrence_id(standup["_series"], "2026-10-21")
    goals.update(conn, oct21, {"done_date": date(2026, 10, 21)}, ME)
    comments.add(conn, plan["id"], "Booked the room — ünïcode", ME)
    comments.add(conn, oct21, "ran long", ME)
    return {"plan": plan["id"], "gone": gone["id"], "series": standup["_series"], "oct21": oct21}


def dump(path) -> list[str]:
    with closing(sqlite3.connect(path)) as c:
        return list(c.iterdump())


def check(path) -> str:
    with closing(sqlite3.connect(path)) as c:
        return c.execute("PRAGMA integrity_check").fetchone()[0]


def titles(client) -> set[str]:
    return {g["title"] for g in client.get(WINDOW).json()["goals"]}


def test_a_backup_passes_integrity_check_and_holds_every_row(data, conn, settings, tmp_path):
    target = tmp_path / "backup" / "loam.db"  # the folder doesn't exist yet
    assert cli.backup(conn, str(target)) == target
    assert check(target) == "ok"
    assert dump(target) == dump(settings.db_path)
    with closing(sqlite3.connect(target)) as c:  # one self-contained file: nothing beside it to copy
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert sorted(p.name for p in target.parent.iterdir()) == ["loam.db"]


def test_backup_is_safe_while_loam_writes(data, conn, settings, tmp_path):
    with closing(db.connect(settings.db_path)) as writer:
        writer.execute("BEGIN IMMEDIATE")  # loam holds the write lock mid-request
        writer.execute("UPDATE goal SET title = 'half-written' WHERE id = ?", (data["plan"],))
        target = cli.backup(conn, str(tmp_path / "b.db"))  # WAL: the reader doesn't wait for the writer
        writer.rollback()
    assert check(target) == "ok"
    with closing(sqlite3.connect(target)) as c:
        assert c.execute("SELECT title FROM goal WHERE id = ?", (data["plan"],)).fetchone()[0] == "Plan Q4 #work"


def test_backup_replaces_the_last_one_and_never_the_live_database(data, conn, settings, tmp_path):
    target = tmp_path / "b.db"
    cli.backup(conn, str(target))
    goals.create(conn, {"title": "Next day", "horizon": "day", "date": date(2026, 10, 21)}, ME)
    cli.backup(conn, str(target))
    assert dump(target) == dump(settings.db_path)
    with pytest.raises(ValueError, match="live database"):
        cli.backup(conn, settings.db_path)


def test_a_restored_backup_opens_with_all_data(data, owner, conn, settings, tmp_path):
    before = titles(owner)
    assert before == {"Plan Q4 #work", "Standup"}
    exported = cli.export(conn)
    target = cli.backup(conn, str(tmp_path / "b.db"))
    rows = dump(settings.db_path)

    # Life goes on after the backup, then the backup is restored while loam runs.
    goals.create(conn, {"title": "After the backup", "horizon": "day", "date": OCT20}, ME)
    goals.delete(conn, data["plan"], ME)
    assert titles(owner) == {"After the backup", "Standup"}
    saved = cli.restore(conn, str(target))

    assert check(settings.db_path) == "ok"
    assert dump(settings.db_path) == rows
    assert {k: v for k, v in cli.export(conn).items() if k != "exported_at"} == {k: v for k, v in exported.items() if k != "exported_at"}
    assert titles(owner) == before  # the running app's next request already sees it
    with closing(sqlite3.connect(saved)) as c:  # and what it replaced is kept
        assert c.execute("SELECT 1 FROM goal WHERE title = 'After the backup'").fetchone()

    # After the restart: the same session, a new process.
    with TestClient(create_app(settings), base_url=BASE, headers=owner.headers, cookies=owner.cookies) as restarted:
        assert titles(restarted) == before
        assert restarted.get(f"/ui/api/goals/{data['oct21']}").json()["done_date"] == "2026-10-21"
        assert [c["body_md"] for c in restarted.get(f"/ui/api/goals/{data['plan']}/comments").json()["comments"]] == ["Booked the room — ünïcode"]


def test_a_skill_survives_a_backup_and_a_restore(conn, settings, tmp_path, monkeypatch):
    """Its files are in the database (ADR 0022): `loam backup` carries them, as the restore drill does, with no
    script of their own."""
    files = {"SKILL.md": b"---\nname: plain-words\ndescription: Writes plainly\n---\n\nUse short words.\n", "scripts/a.py": b"print(1)\n"}
    checked = skills.examine(iter(skills.Entry(p, "file", len(b), lambda b=b: io.BytesIO(b)) for p, b in files.items()), 10**12)
    saved, _ = skills.save(conn, checked, 0)
    target = cli.backup(conn, str(tmp_path / "b.db"))
    skills.delete(conn, saved["id"])
    cli.restore(conn, str(target))
    assert [r["name"] for r in skills.list_skills(conn)] == ["plain-words"]
    assert skills.file_text(conn, saved["id"], 1, "scripts/a.py")["text"] == "print(1)\n"
    assert skills.verify(conn) == (2, [])
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    assert cli.main(["skills-check"]) == 0


def test_restore_migrates_an_older_backup(conn, tmp_path):
    old = tmp_path / "old.db"
    with closing(sqlite3.connect(old)) as c:
        c.executescript((files("loam.migrations") / "0001_goals.sql").read_text() + "PRAGMA user_version=1;")
        c.execute("INSERT INTO goal (id, title, horizon, created_at, modified_at, created_by, modified_by) "
                  "VALUES ('g1', 'Old life goal', 'life', 'x', 'x', 'me', 'me')")
        c.commit()
    cli.restore(conn, str(old))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.migrate(conn)
    assert goals.find(conn, "g1")["title"] == "Old life goal"


def test_two_migrations_with_one_number_stop_loam_before_it_migrates(tmp_path, monkeypatch):
    """Two branches each adding the next number, both merged: one would be skipped for good, so nothing runs."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    for name, sql in (("0001_a.sql", "CREATE TABLE a (x);"), ("0002_b.sql", "CREATE TABLE b (x);"), ("0002_c.sql", "CREATE TABLE c (x);")):
        (scripts / name).write_text(sql)
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        with pytest.raises(RuntimeError, match=r"share a number \[2\]"):
            db.migrate(c)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 0
    with pytest.raises(RuntimeError, match=r"share a number \[2\]"):
        db.migrations()  # what scripts/deploy.sh's preflight calls, before anything restarts


def test_the_migrations_shipped_are_named_in_order_with_one_number_each():
    """Gaps are fine: a branch keeps the number it took, whatever the merge order. db.migrations refuses a name
    out of form and a number taken twice, here and in scripts/deploy.sh's preflight."""
    shipped = db.migrations()
    assert [n for n, _ in shipped] == sorted({n for n, _ in shipped})
    assert [f.name for _, f in shipped] == sorted(f.name for _, f in shipped)


@pytest.mark.parametrize("name", ["2_b.sql", "0002-b.sql", "0002_B.sql", "00002_b.sql", "0002_.sql", "0002_b c.sql", "0002b.sql"])
def test_a_migration_named_out_of_form_stops_loam_before_it_migrates(tmp_path, monkeypatch, name):
    """The order is by name, so NNNN_snake_case.sql: `2_b.sql` would sort after `0010_x.sql`."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    (scripts / "0001_a.sql").write_text("CREATE TABLE a (x);")
    (scripts / name).write_text("CREATE TABLE b (x);")
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        with pytest.raises(RuntimeError, match="not named NNNN_snake_case.sql"):
            db.migrate(c)
        assert c.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


@pytest.mark.parametrize("sql", ["COMMIT;", "end transaction;", "BEGIN IMMEDIATE;", "ROLLBACK;", "SAVEPOINT s;", "RELEASE s;",
                                 "PRAGMA foreign_keys=ON;", "pragma user_version = 9;", "VACUUM;", "ATTACH 'x.db' AS x;", "DETACH x;",
                                 "-- a note; with a ;\n/* and; another */ COMMIT", "CREATE TABLE b (x);\nCOMMIT;\nCREATE TABLE c (x);"])
def test_a_migration_that_controls_its_transaction_stops_loam_before_it_migrates(tmp_path, monkeypatch, sql):
    """Its SQL commits with its record and user_version, as one transaction: a COMMIT inside would split them."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    (scripts / "0001_a.sql").write_text("CREATE TABLE a (x);")
    (scripts / "0002_b.sql").write_text(sql)
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        with pytest.raises(RuntimeError, match=r"control their own transaction or connection \['0002_b.sql: "):
            db.migrate(c)
        assert c.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


def test_a_trigger_a_string_or_a_comment_saying_begin_or_commit_is_no_control(tmp_path, monkeypatch):
    scripts = tmp_path / "m"
    scripts.mkdir()
    (scripts / "0001_a.sql").write_text(
        "-- COMMIT; here is a comment\nCREATE TABLE a (x TEXT DEFAULT 'BEGIN; COMMIT;');\n/* PRAGMA x; */\n"
        "CREATE TABLE log (x);\nCREATE TRIGGER a_log AFTER INSERT ON a BEGIN\n    INSERT INTO log VALUES ('end;');\nEND;\n"
        "INSERT INTO a DEFAULT VALUES;\n-- the end")
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c) == 1
        assert [tuple(r) for r in c.execute("SELECT x FROM a UNION ALL SELECT x FROM log")] == [("BEGIN; COMMIT;",), ("end;",)]


def schema(c: sqlite3.Connection) -> dict:
    """What a database's schema is, for comparing two: each table's columns as a set (with their type, NOT NULL,
    default and key) and its foreign keys, and every index, trigger and view as written.
    staff-engineer: columns as a set, since two branches each adding a column to one table add them in merge order;
    nothing may rely on column order (name the columns). A CHECK changed differently in the two orders isn't seen."""
    out = {}
    for kind, name, sql in c.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"):
        out[kind, name] = sql if kind != "table" else (
            sorted(tuple(r) for r in c.execute("SELECT name, type, \"notnull\", dflt_value, pk, hidden FROM pragma_table_xinfo(?)", (name,))),
            sorted(tuple(r)[2:] for r in c.execute("SELECT * FROM pragma_foreign_key_list(?)", (name,))))
    return out


def legacy(path, scripts) -> None:
    """A database as loam left it before an earlier change: these scripts applied, user_version their highest, no record."""
    with closing(sqlite3.connect(path)) as c:
        for f in scripts:
            c.executescript(f"BEGIN;\n{f.read_text()}\nPRAGMA user_version={int(f.name[:4])};\nCOMMIT;")


def test_an_existing_database_is_recorded_on_its_first_start_without_a_migration_run_again(tmp_path, monkeypatch):
    """A database from before has only its user_version; every migration up to it is recorded as applied, none
    runs again, and the rest run. The record is one transaction: a crash halfway leaves the database as it was."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    for n in (1, 2, 3):
        (scripts / f"000{n}_step.sql").write_text(("CREATE TABLE ran (n INTEGER);\n" if n == 1 else "") + f"INSERT INTO ran VALUES ({n});")
    path = str(tmp_path / "t.db")
    legacy(path, [scripts / "0001_step.sql", scripts / "0002_step.sql"])
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(path)) as c:
        deny = lambda action, table, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_INSERT and table == "schema_migration" else sqlite3.SQLITE_OK  # noqa: E731
        c.set_authorizer(deny)  # the start dies after the table is made, before its rows are in
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            db.migrate(c)
        c.set_authorizer(None)
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name = 'schema_migration'").fetchone() is None
        assert c.execute("PRAGMA user_version").fetchone()[0] == 2

        assert db.migrate(c) == 3
        assert [n for (n,) in c.execute("SELECT n FROM ran ORDER BY rowid")] == [1, 2, 3]  # 1 and 2 once, 3 now
        assert [n for (n,) in c.execute("SELECT name FROM schema_migration ORDER BY name")] == ["0001_step.sql", "0002_step.sql", "0003_step.sql"]
        assert db.migrate(c) == 3 and c.execute("SELECT count(*) FROM ran").fetchone()[0] == 3


def test_two_branches_migrations_apply_in_either_merge_order(tmp_path, monkeypatch):
    """Two branches took 2 and 3 from a database at 1, and 3 merged and was deployed first. By
    count, 2 was never applied there; by name it is, and the schema is a new database's, which applies them in order."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    monkeypatch.setattr(db, "files", lambda _: scripts)
    first = "CREATE TABLE goal (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL);"
    branch_a = "ALTER TABLE goal ADD COLUMN note TEXT NOT NULL DEFAULT '';\nCREATE INDEX goal_note ON goal (note);"
    branch_b = "CREATE TABLE tag (id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id INTEGER NOT NULL REFERENCES goal (id) ON DELETE CASCADE);"
    (scripts / "0001_goal.sql").write_text(first)
    with closing(db.connect(str(tmp_path / "deployed.db"))) as deployed:
        assert db.migrate(deployed) == 1
        deployed.execute("INSERT INTO goal (title) VALUES ('kept')")
        deployed.commit()
        (scripts / "0003_tag.sql").write_text(branch_b)  # merged and deployed first
        assert db.migrate(deployed) == 3
        (scripts / "0002_note.sql").write_text(branch_a)  # merged after
        assert db.migrate(deployed) == 3  # the highest stays the highest
        assert [n for (n,) in deployed.execute("SELECT name FROM schema_migration ORDER BY rowid")] == ["0001_goal.sql", "0003_tag.sql", "0002_note.sql"]
        assert [tuple(r) for r in deployed.execute("SELECT title, note FROM goal")] == [("kept", "")]
        with closing(db.connect(str(tmp_path / "new.db"))) as new:
            assert db.migrate(new) == 3
            assert schema(deployed) == schema(new)


# The order check (db.py's hazard). Every migration below FIRST ran in number order on every database (applied by count
# until a later change), so only pairs from FIRST on can have run the other way round.
FIRST = 82
WITHIN = 5  # staff-engineer: branches in flight together take numbers this close; a branch open longer is the ceiling
# (lower, higher): the higher was written on a main that already had the lower, so it never ran first anywhere. A builder
# adds the pair when the check below names it and that is so; two parallel migrations are made independent instead.
SEQUENTIAL: set[tuple[int, int]] = {(87, 89),  # 89 adds columns to 87's desk_draft
                                   (87, 91), (88, 91), (90, 91),  # 91 renames what 87, 88 and 90 made or changed
                                   (94, 95),  # 95 adds a column to 94's briefing_trial
                                   (95, 96),  # 96 reads 95's briefing_template
                                   (99, 101),  # 101 rebuilds 99's chat_note as chat_context
                                   (100, 102),  # 102 rebuilds 100's chat_anchor
                                   (124, 125),  # 125 reads 124's agent.eval_copy, to stop while a use-eval copy is live
                                   (128, 129),  # 129 reads 128's levels to give each agent its clearance (ADR 0066)
                                   (136, 137),  # 137 makes 136's webhook_target one event with filters
                                   (137, 139)}  # 139 gives each of 137's targets the fields of its event


def misordered(first: int, sequential: set[tuple[int, int]]) -> list[str]:
    """Each two shipped migrations within WITHIN numbers, from `first` on, as two branches in flight together may land:
    the higher deployed first, then the lower with whatever was written knowing it (`sequential`, followed through),
    must end in a new database's schema, which applies them all in order. A pair in `sequential`, directly or through
    that chain, is skipped. Returns what doesn't hold, said: a schema that differs, or a migration that fails."""
    real = db.migrations()
    numbers = [n for n, _ in real]
    wrong = []
    with closing(db.connect(":memory:")) as base:
        for low in (n for n in numbers if n >= first):
            db.migrate(base, upto=low - 1)
            for high in (n for n in numbers if low < n <= low + WITHIN):
                later = {low}  # the lower and what was written knowing it: on the deployed database all of it comes after high
                for n in numbers:
                    if low < n < high and any((m, n) in sequential for m in later):
                        later.add(n)
                if any((m, high) in sequential for m in later):
                    continue
                with closing(db.connect(":memory:")) as new, closing(db.connect(":memory:")) as deployed:
                    base.backup(new)
                    base.backup(deployed)
                    try:
                        db.migrate(new, upto=high)
                        with pytest.MonkeyPatch.context() as without:
                            without.setattr(db, "migrations", lambda: [m for m in real if m[0] not in later])
                            db.migrate(deployed, upto=high)
                        db.migrate(deployed, upto=high)
                    except (sqlite3.Error, RuntimeError) as exc:
                        wrong.append(f"{high} before {low}: {exc}")
                        continue
                    one, two = schema(new), schema(deployed)
                    if one != two:
                        wrong.append(f"{high} before {low}: {sorted(k for k in one.keys() | two.keys() if one.get(k) != two.get(k))} differ")
    return wrong


def test_migrations_in_flight_together_give_one_schema_in_either_order():
    wrong = misordered(FIRST, SEQUENTIAL)
    assert not wrong, (f"On a deployed database these run the other way round from a new one's: {'; '.join(wrong)}. If the "
                       "higher was written on a main that already had the lower, add (lower, higher) to SEQUENTIAL in "
                       "tests/test_backup.py (a pair also fails when one between them needs the lower: list that one); if they were "
                       "parallel, make them independent (db.py's docstring says how).")


def test_the_order_check_fails_parallel_migrations_that_dont_commute_and_passes_sequential_ones(tmp_path, monkeypatch):
    """Three branches in flight take 83, 84 and 85: 83 adds z.b, 85 rebuilds z without it. A database that got 85 first
    keeps b, a new one doesn't. 86 adds a column to 84's table, written knowing it."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    for name, sql in (("0081_z.sql", "CREATE TABLE z (a TEXT);"),
                      ("0083_b.sql", "ALTER TABLE z ADD COLUMN b TEXT;"),
                      ("0084_w.sql", "CREATE TABLE w (x TEXT);"),
                      ("0085_rebuild.sql", "CREATE TABLE z_new (a TEXT, c TEXT); INSERT INTO z_new (a) SELECT a FROM z; DROP TABLE z;"
                                           " ALTER TABLE z_new RENAME TO z;"),
                      ("0086_y.sql", "ALTER TABLE w ADD COLUMN y TEXT;")):
        (scripts / name).write_text(sql)
    monkeypatch.setattr(db, "files", lambda _: scripts)
    found = misordered(FIRST, set())
    assert [w.split(":")[0] for w in found] == ["85 before 83", "86 before 83", "86 before 84"], found
    assert "no such table: w" in found[2]
    # Listed, both are skipped, and 86 before 83 brings 85, written knowing 83, after 83 too.
    assert misordered(FIRST, {(83, 85), (84, 86)}) == []


def test_a_migration_renamed_after_it_shipped_stops_loam_before_it_runs_again(tmp_path, monkeypatch):
    """Under its new name it would run a second time on every database that has it (ids are never reused, docs/DESIGN.md)."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    (scripts / "0001_a.sql").write_text("CREATE TABLE a (x);")
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c) == 1
        (scripts / "0001_a.sql").rename(scripts / "0001_renamed.sql")
        (scripts / "0002_b.sql").write_text("CREATE TABLE b (x);")
        with pytest.raises(RuntimeError, match=r"numbered as one already applied \['0001_renamed.sql \(0001_a.sql applied\)'\]"):
            db.migrate(c)
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name = 'b'").fetchone() is None


def test_a_snapshot_reads_as_of_its_first_select_joins_a_transaction_and_ends_as_a_write_does(tmp_path):
    """db.snapshot: reads that agree, whatever another connection commits meanwhile. Inside a transaction it's that
    one's; an error rolls it back; a write made in it anyway lands rather than going silently."""
    path = str(tmp_path / "snapshot.db")

    def count(c):
        return c.execute("SELECT COUNT(*) FROM t").fetchone()[0]

    with closing(db.connect(path)) as mine, closing(db.connect(path)) as other:
        mine.execute("CREATE TABLE t (n INTEGER)")
        with db.snapshot(mine):
            with db.write(other):
                other.execute("INSERT INTO t VALUES (1)")  # before its first read: seen
            assert count(mine) == 1
            with db.write(other):
                other.execute("INSERT INTO t VALUES (2)")  # after it: not seen
            assert count(mine) == 1
        assert not mine.in_transaction and count(mine) == 2

        with db.write(mine):
            mine.execute("INSERT INTO t VALUES (3)")
            with db.snapshot(mine):
                assert count(mine) == 3
            assert mine.in_transaction  # the write's still, to commit
            assert count(other) == 2
        assert count(other) == 3

        with pytest.raises(ValueError), db.snapshot(mine):
            mine.execute("INSERT INTO t VALUES (4)")
            raise ValueError
        with db.snapshot(mine):
            mine.execute("INSERT INTO t VALUES (5)")
        assert [r[0] for r in other.execute("SELECT n FROM t ORDER BY n")] == [1, 2, 3, 5]


def test_a_write_that_held_the_lock_past_the_threshold_logs_who_held_it_and_a_short_one_logs_nothing(tmp_path, monkeypatch, caplog):
    """When a write answers 503 busy, the log already names what held the lock: the call site and its callers,
    innermost first, also for a write that rolled back. A write over at once says nothing."""
    def star(c, wait=0.0, fail=False):
        with db.write(c):
            c.execute("INSERT INTO t VALUES (1)")
            time.sleep(wait)
            if fail:
                raise ValueError

    with closing(db.connect(str(tmp_path / "held.db"))) as c, caplog.at_level(logging.WARNING, logger="loam"):
        c.execute("CREATE TABLE t (n INTEGER)")
        assert db.SLOW_WRITE_S == 1.0
        monkeypatch.setattr(db, "SLOW_WRITE_S", 3600)  # a short write, without depending on how busy the machine is
        star(c)
        assert "write lock" not in caplog.text
        monkeypatch.setattr(db, "SLOW_WRITE_S", 0.05)
        star(c, wait=0.1)
        with pytest.raises(ValueError):
            star(c, wait=0.1, fail=True)
    held = [r.getMessage() for r in caplog.records if "write lock" in r.getMessage()]
    assert len(held) == 2, held
    for line in held:
        assert re.fullmatch(r"SQLite write lock held \d+\.\d\d s by tests/test_backup\.py:\d+ star < "
                            r"tests/test_backup\.py:\d+ test_a_write_that_held_the_lock_\w+", line), line


def test_restore_refuses_what_is_not_a_good_loam_backup(data, conn, settings, tmp_path):
    rows = dump(settings.db_path)
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database at all" * 100)
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    newer = cli.backup(conn, str(tmp_path / "newer.db"))
    with closing(sqlite3.connect(newer)) as c:  # a migration this loam doesn't have, whatever its number
        c.execute("INSERT INTO schema_migration (name, applied_at) VALUES ('0002_from_a_newer_loam.sql', 'x')")
        c.commit()
    older_newer = cli.backup(conn, str(tmp_path / "older-newer.db"))
    with closing(sqlite3.connect(older_newer)) as c:  # from an earlier version, numbered above this loam's highest
        c.execute("DROP TABLE schema_migration")
        c.execute(f"PRAGMA user_version={db.migrations()[-1][0] + 1}")

    with pytest.raises(LookupError):
        cli.restore(conn, str(tmp_path / "missing.db"))
    for path, message in [(junk, "not a SQLite database"), (empty, "not a loam database"), (newer, r"newer version of loam \(migrations this one doesn't have: 0002_from_a_newer_loam.sql\)"),
                          (older_newer, "newer version of loam")]:
        with pytest.raises(cli.Refused, match=message):
            cli.restore(conn, str(path))
    with pytest.raises(ValueError, match="live database") as raised:
        cli.restore(conn, settings.db_path)
    assert not isinstance(raised.value, cli.Refused)  # a mistake in the command, not this backup's fault
    assert dump(settings.db_path) == rows
    assert not list(tmp_path.glob("*before-restore*"))  # refused before anything was touched


@pytest.mark.parametrize("where, name, failure", [
    ("cli", "backup", OSError(errno.ENOSPC, "No space left on device")),  # keeping the data it replaces
    ("cli", "backup", PermissionError(errno.EACCES, "Permission denied")),
    ("db", "unknown", sqlite3.OperationalError("disk I/O error")),  # reading the backup
])
def test_loam_restore_exits_3_for_a_refused_backup_and_1_for_a_restore_that_failed(data, conn, settings, tmp_path, monkeypatch,
                                                                                    capsys, where, name, failure):
    """Only the backup itself is refused, exit 3, which the scripts take for "start loam on the data it had": also
    one SQLite answers with its generic error (SQLITE_ERROR, an OperationalError). A full disk, an I/O or a permission
    error is a restore that failed, exit 1."""
    rows = dump(settings.db_path)
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    good = cli.backup(conn, str(tmp_path / "good.db"))
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database at all" * 100)
    header = tmp_path / "header.db"  # schema format 9 in its header: "unsupported file format"
    header.write_bytes(good.read_bytes()[:44] + (9).to_bytes(4, "big") + good.read_bytes()[48:])
    columns = tmp_path / "columns.db"  # loam's tables, but a schema_migration without its name: "no such column: name"
    with closing(sqlite3.connect(columns)) as c:
        c.execute("CREATE TABLE goal (id)")
        c.execute("CREATE TABLE schema_migration (id)")
    for refused, said in [(junk, "file is not a database"), (header, "unsupported file format"), (columns, "no such column: name")]:
        assert cli.main(["restore", str(refused)]) == 3, refused
        assert f"loam: {refused} is not a SQLite database loam can restore ({said})" in capsys.readouterr().err

    if isinstance(failure, sqlite3.Error):  # as SQLite raises it, with its result code
        failure.sqlite_errorcode = sqlite3.SQLITE_IOERR_READ

    def fails(*args, **kwargs):
        raise failure
    monkeypatch.setattr(cli if where == "cli" else db, name, fails)
    assert cli.main(["restore", str(good)]) == 1
    expected = f"{good} couldn't be read ({failure})" if isinstance(failure, sqlite3.Error) else str(failure)
    assert capsys.readouterr().err == f"loam: {expected}\n"
    assert dump(settings.db_path) == rows and not list(tmp_path.glob("*before-restore*"))


NEWER = r"^This database was migrated by a newer loam \(migrations this one doesn't have: {}\); start that version, or restore a backup made before the update \(docs/OPERATIONS\.md §F\)$"


def applied(conn, name: str) -> None:
    """A migration this code doesn't have, recorded as applied: what a newer loam left."""
    with db.write(conn):
        conn.execute("INSERT INTO schema_migration (name, applied_at) VALUES (?, 'x')", (name,))


def test_loam_refuses_to_start_on_a_database_a_newer_one_migrated_and_restore_still_works(data, conn, settings, tmp_path, monkeypatch):
    """An older loam started on what a newer one migrated (a start by hand after a failed update, say) stops before it
    migrates, and so before it settles or purges anything. `loam restore` of a backup made before the update
    still works, and loam starts again."""
    before = cli.backup(conn, str(tmp_path / "before-update.db"))
    applied(conn, "9999_from_a_newer_loam.sql")
    with monkeypatch.context() as m:
        m.setattr(db, "migrate", lambda *_: pytest.fail("migrated a database a newer loam migrated"))
        with pytest.raises(RuntimeError, match=NEWER.format(r"9999_from_a_newer_loam\.sql")):
            create_app(settings)

    monkeypatch.setenv("LOAM_DB", settings.db_path)
    assert cli.main(["restore", str(before)]) == 0
    create_app(settings)  # starts as before
    assert db.unknown(conn) == []


def test_a_rollback_starts_on_the_migrations_rollback_sh_accepted_and_no_others_until_a_loam_that_knows_them(conn, settings, caplog):
    """scripts/rollback.sh's opt-in (ADR 0037): loam:previous accepts the migrations it doesn't have, and keeps the
    data written since the deploy. Scoped to those names: one more still refuses. A loam that knows them all spends it."""
    applied(conn, "9998_from_a_newer_loam.sql")
    assert accept_rollback(settings.db_path) == ["9998_from_a_newer_loam.sql"]
    marker = rollback_marker(settings.db_path)
    assert marker.read_text() == "9998_from_a_newer_loam.sql\n"

    with caplog.at_level(logging.WARNING, logger="loam"):
        create_app(settings)  # restarts too (restart policy, scripts/up.sh): the marker stays
        create_app(settings)
    said = "This database was migrated by a newer loam (9998_from_a_newer_loam.sql); starting anyway, as scripts/rollback.sh accepted them"
    assert [r.getMessage() for r in caplog.records].count(f"{said} (docs/OPERATIONS.md §F)") == 2

    applied(conn, "9999_from_a_newer_one_still.sql")
    with pytest.raises(RuntimeError, match=NEWER.format(r"9999_from_a_newer_one_still\.sql")):
        create_app(settings)

    with db.write(conn):  # as if a loam that has them started: it knows them all
        conn.execute("DELETE FROM schema_migration WHERE name LIKE '999%'")
    create_app(settings)
    assert not marker.exists()
    applied(conn, "9998_from_a_newer_loam.sql")
    with pytest.raises(RuntimeError, match=NEWER.format(r"9998_from_a_newer_loam\.sql")):
        create_app(settings)  # the opt-in was spent


def test_a_migration_renamed_after_it_shipped_is_reported_as_renamed_at_a_start_not_as_a_newer_loams(tmp_path, monkeypatch):
    """Its old name is unknown to this code, but its number isn't: db.migrate says what happened (ADR 0037)."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    (scripts / "0001_a.sql").write_text("CREATE TABLE a (x);")
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        (scripts / "0001_a.sql").rename(scripts / "0001_renamed.sql")
        with pytest.raises(RuntimeError, match=r"numbered as one already applied \['0001_renamed.sql \(0001_a.sql applied\)'\]"):
            start_database(c, None)


def test_a_branchs_migration_with_a_number_this_code_ships_and_has_applied_is_a_newer_loams(tmp_path, monkeypatch):
    """Not a rename: this code's 0001_a.sql is applied too, so db.migrate has no clash and would start on 0001_b.sql's
    schema without a word. A start refuses it as a newer loam's."""
    scripts = tmp_path / "m"
    scripts.mkdir()
    (scripts / "0001_a.sql").write_text("CREATE TABLE a (x);")
    monkeypatch.setattr(db, "files", lambda _: scripts)
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        applied(c, "0001_b.sql")
        with pytest.raises(RuntimeError, match=NEWER.format(r"0001_b\.sql")):
            start_database(c, None)


def test_export_shape(data, conn):
    out = json.loads(json.dumps(cli.export(conn)))  # all of it is plain JSON
    assert list(out) == ["schema_version", "exported_at", "goals", "occurrences", "tags", "goal_tags", "comments", "attachments",
                         "contacts", "contact_history", "contact_tags", "contact_aliases", "chat_groups", "conversations", "chat_messages", "chat_context", "chat_anchors", "desk_sparks",
                         "desk_codes", "desk_editions", "desk_stories", "desk_events", "desk_drafts", "principals"]
    assert out["schema_version"] == db.migrate(conn)
    assert out["exported_at"].endswith("Z")

    by_title = {g["title"]: g for g in out["goals"]}
    assert set(by_title) == {"Plan Q4 #work", "Dropped", "Standup"}
    assert by_title["Dropped"]["deleted_at"] is not None  # soft-deleted goals are part of the record
    assert by_title["Standup"]["recur_freq"] == "daily"
    assert {"id", "title", "notes_md", "horizon", "period_start", "done_date", "parent_id", "created_by_id"} <= set(by_title["Plan Q4 #work"])
    assert by_title["Plan Q4 #work"]["created_by_id"] == ME and {"id": ME, "name": "me"} in out["principals"]

    assert [(o["root_id"], o["occurrence_date"], o["done_date"]) for o in out["occurrences"]] == [(data["series"], "2026-10-21", "2026-10-21")]
    work = next(t for t in out["tags"] if t["key"] == "work")
    assert {"goal_id": data["plan"], "tag_id": work["id"], "source": "name", "spelling": "work"} in out["goal_tags"]
    assert {(c["goal_id"], c["body_md"]) for c in out["comments"]} == {(data["plan"], "Booked the room — ünïcode"), (data["oct21"], "ran long")}


def test_the_commands_from_the_shell(data, settings, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    target = tmp_path / "backup" / "loam.db"
    assert cli.main(["backup", str(target)]) == 0
    assert "integrity_check: ok" in capsys.readouterr().out

    assert cli.main(["export"]) == 0
    out = capsys.readouterr().out
    assert "\\u00fc" in out  # ASCII on the wire, so no terminal or pipe can mangle it
    assert {g["title"] for g in json.loads(out)["goals"]} == {"Plan Q4 #work", "Dropped", "Standup"}

    assert cli.main(["restore", str(target)]) == 0
    assert "docker restart loam" in capsys.readouterr().out
    assert cli.main(["restore", str(tmp_path / "missing.db")]) == 1
    assert capsys.readouterr().err.startswith("loam: No backup at")

    # The volume is gone: restoring onto a database that doesn't exist yet gives back everything.
    monkeypatch.setenv("LOAM_DB", str(tmp_path / "fresh" / "loam.db"))
    (tmp_path / "fresh").mkdir()
    assert cli.main(["restore", str(target)]) == 0
    assert dump(tmp_path / "fresh" / "loam.db") == dump(target)


def test_export_has_contacts_with_their_history_and_tags(data, conn):
    from loam import contacts
    ana, _ = contacts.create(conn, {"name": "Ana Novak", "email": "ana@example.org", "tags": ["work"]}, ME)
    contacts.add_entry(conn, ana["id"], date(2026, 10, 22), "Coffee", ME)
    out = cli.export(conn)
    assert [c["name"] for c in out["contacts"]] == ["Ana Novak"]
    assert [(e["contact_id"], e["text"]) for e in out["contact_history"]] == [(ana["id"], "Coffee")]
    assert [t["contact_id"] for t in out["contact_tags"]] == [ana["id"]]
