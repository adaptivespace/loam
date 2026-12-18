"""loam's own backups (loam.backups): into the folder mounted at /backups (here a folder of the test's), once a
night at their time, the database checked as `loam backup` checks it and the attachments by their sha256, the newest
kept and nothing else in the folder touched, the outcome on Settings → Backups and Setup's Backups item. Restoring one
with update.sh --restore is tests/test_install.py's."""

import asyncio
import dataclasses
import hashlib
import io
import os
import sqlite3
import stat
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from test_mcp import bearer
from loam import attachments, backups, cli, db, goals, notes_backup
from loam.agents import OWNER_ID as ME
from loam.integrations.scheduler import Scheduler

HOST = "/home/sam/loam backups"  # LOAM_BACKUP_DIR, as the computer loam runs on names it
NIGHT = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)  # 13:00 in Berlin (conftest's TIMEZONE): after 03:00
CHECKLIST = "/ui/api/walkthrough"


@pytest.fixture
def settings(settings, tmp_path):
    """conftest's, with a backup folder mounted, as compose.yml mounts LOAM_BACKUP_DIR at /backups."""
    (tmp_path / "backups").mkdir()
    return dataclasses.replace(settings, backup_dir=tmp_path / "backups", backup_host=HOST)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def row(conn) -> sqlite3.Row:
    return conn.execute("SELECT * FROM backup").fetchone()


def ours(settings) -> list[str]:
    return sorted(p.name for p in settings.backup_dir.iterdir() if backups.NAME.fullmatch(p.name))


def attach(conn, body: bytes = b"a PDF, say") -> str:
    goal, _ = goals.create(conn, {"title": "Read the contract", "horizon": "day", "date": date(2026, 12, 1)}, ME)
    saved, _ = attachments.save(conn, goal["id"], io.BytesIO(body), "contract.pdf", "application/pdf", ME)
    return saved["id"]


def backups_item(owner) -> str | None:
    return next(s for s in owner.get(CHECKLIST).json()["steps"] if s["step"] == "backups")["state"]


def test_a_backup_is_the_database_checked_and_the_attachments_it_refers_to(conn, settings, owner):
    assert backups_item(owner) is None  # a folder, and no backup yet: left
    assert owner.get("/ui/api/backups").json() == {"folder": HOST, "mounted": True, "at": "03:00", "keep": 14,
                                                   "timezone": "Europe/Berlin", "backups": [], "last": None}
    attachment = attach(conn)
    assert backups.due(conn, settings, NIGHT)  # none yet: at once, not at the next 03:00

    backups.run(conn, settings, NIGHT)
    name = "loam-2026-12-01-120000Z-scheduled.db"
    assert ours(settings) == [name]
    copy = settings.backup_dir / name
    with closing(sqlite3.connect(copy)) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("SELECT title FROM goal").fetchall() == [("Read the contract",)]
    copied = settings.backup_dir / "attachments" / attachment
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == hashlib.sha256(b"a PDF, say").hexdigest()
    assert sorted(p.name for p in settings.backup_dir.iterdir()) == ["attachments", name]  # nothing else left beside it
    assert dict(row(conn)) | {"ran_at": None} == {"id": 1, "at": "03:00", "keep": 14, "ran_at": None, "file": name, "error": None}
    assert row(conn)["ran_at"] == "2026-12-01T12:00:00.000Z"

    assert backups_item(owner) == "done"
    shown = owner.get("/ui/api/backups").json()
    assert shown["backups"] == [name] and shown["last"] == {"at": "2026-12-01T12:00:00.000Z", "file": name, "size": (settings.backup_dir / name).stat().st_size, "error": None}
    assert not backups.due(conn, settings, NIGHT + timedelta(hours=12))  # 01:00 in Berlin: tonight's 03:00 isn't here yet
    assert backups.due(conn, settings, NIGHT + timedelta(hours=14))  # 03:00 in Berlin

    # The next night copies only the attachments it hasn't got: files never change
    copied.write_bytes(b"0123456789")  # a stand-in of the same size, to show it isn't copied again
    backups.run(conn, settings, NIGHT + timedelta(days=1))
    assert copied.read_bytes() == b"0123456789" and len(ours(settings)) == 2
    copied.write_bytes(b"cut")  # one cut short (a full disk, someone's file of that name) is copied anew
    backups.run(conn, settings, NIGHT + timedelta(days=2))
    assert copied.read_bytes() == b"a PDF, say"


def test_it_keeps_the_newest_of_its_own_and_deletes_nothing_else(conn, settings, owner):
    folder = settings.backup_dir
    others = ["loam-2026-11-01.db", "loam-2026-11-01-120000-before-2026.11.1.db", "notes.txt", "loam-2026-11-01-000000Z-scheduled.db.bak"]
    for name in others:  # scripts/backup.sh's, update.sh's, yours, and one that only looks like loam's
        (folder / name).write_text("not loam's to delete")
    (folder / "loam-2026-01-01-000000Z-scheduled.db").mkdir()  # a folder by that name isn't a backup
    (folder / "loam-2026-11-30-000000Z-scheduled.db.partial").write_text("not loam's: its copies are made in a folder of its own")
    assert owner.put("/ui/api/backups", json={"at": "03:00", "keep": 2}).json()["keep"] == 2
    for day in range(3):
        backups.run(conn, settings, NIGHT + timedelta(days=day))
    assert ours(settings) == ["loam-2026-01-01-000000Z-scheduled.db", "loam-2026-12-02-120000Z-scheduled.db",
                              "loam-2026-12-03-120000Z-scheduled.db"]
    assert all((folder / name).read_text() == "not loam's to delete" for name in others)
    assert (folder / "loam-2026-11-30-000000Z-scheduled.db.partial").exists()



def test_its_copies_from_before_295_named_titan_count_as_its_own_by_their_time(conn, settings, owner):
    """titan-…-scheduled.db are loam's own copies from before it was renamed: listed and pruned among its own by
    their time, though their names sort after loam's."""
    folder = settings.backup_dir
    for name in ("titan-2026-11-01-030000Z-scheduled.db", "titan-2026-11-02-030000Z-scheduled.db"):
        (folder / name).write_text("a copy from before")
    owner.put("/ui/api/backups", json={"at": "03:00", "keep": 2})
    backups.run(conn, settings, NIGHT)
    assert owner.get("/ui/api/backups").json()["backups"] == ["loam-2026-12-01-120000Z-scheduled.db", "titan-2026-11-02-030000Z-scheduled.db"]
    backups.run(conn, settings, NIGHT + timedelta(days=1))
    assert not list(folder.glob("titan-*"))


def test_names_after_the_backup_just_made_never_push_real_backups_out(conn, settings, owner):
    """Names later than now (a clock that once ran ahead, or files someone else put in a folder others write to) count
    for nothing and aren't deleted: keep=3 keeps the three real backups, however many such names are there."""
    folder = settings.backup_dir
    planted = ["loam-2099-01-01-000000Z-scheduled.db", "loam-2099-01-02-000000Z-scheduled.db",
               "loam-٢٠٢٦-12-31-000000Z-scheduled.db"]  # and Unicode digits, which aren't loam's name
    for name in planted:
        (folder / name).write_text("not a backup of loam's")
    owner.put("/ui/api/backups", json={"at": "03:00", "keep": 3})
    for day in range(4):
        backups.run(conn, settings, NIGHT + timedelta(days=day))
    assert ours(settings) == ["loam-2026-12-02-120000Z-scheduled.db", "loam-2026-12-03-120000Z-scheduled.db",
                              "loam-2026-12-04-120000Z-scheduled.db", *planted[:2]]
    assert all((folder / name).exists() for name in planted)
    # Settings offers the copy loam recorded, never only the newest name there; links aren't listed
    (folder / "loam-2026-12-03-130000Z-scheduled.db").symlink_to(folder / planted[0])
    shown = owner.get("/ui/api/backups").json()
    assert shown["last"]["file"] == "loam-2026-12-04-120000Z-scheduled.db" and "loam-2026-12-03-130000Z-scheduled.db" not in shown["backups"]


def test_an_attachments_link_is_refused_and_nothing_is_written_through_it(conn, settings, owner, tmp_path):
    """Others write to the folder (1777 on Linux): an `attachments` someone made a link is never followed. The database
    is still backed up, and the error names the refusal."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (settings.backup_dir / "attachments").symlink_to(elsewhere)
    attach(conn)
    backups.run(conn, settings, NIGHT)
    outcome = row(conn)
    assert outcome["file"] == "loam-2026-12-01-120000Z-scheduled.db" and ours(settings) == [outcome["file"]]
    assert outcome["error"] == (f"The database is backed up, but its attachments couldn't be copied: {HOST}/attachments is a"
                                " link, not a folder: loam copies attachments into a folder of its own only")
    assert list(elsewhere.iterdir()) == [] and backups_item(owner) is None


def test_the_copy_is_written_in_a_private_folder_gone_afterwards_and_restores(conn, settings):
    """Nothing SQLite makes beside the copy as it's written (-journal, -wal, -shm) is in the folder others write to: it's
    written in a folder of loam's own (0700) there, which goes once the copy is in place, 0644 for update.sh --restore.
    It passes integrity_check, is one self-contained file, and restores."""
    attach(conn)
    while_copied = []

    class Source(sqlite3.Connection):  # the live database, saying where the copy is as it's written into
        def backup(self, target, **kwargs):
            where = Path(target.execute("PRAGMA database_list").fetchone()[2]).parent
            while_copied.append((where.parent, where.name.startswith(backups.PRIVATE), stat.S_IMODE(where.stat().st_mode)))
            return super().backup(target, **kwargs)

    with closing(sqlite3.connect(settings.db_path, factory=Source)) as source:
        target = backups.backup(source, str(settings.backup_dir / "copy.db"))
    assert while_copied == [(settings.backup_dir.resolve(), True, 0o700)]
    assert sorted(p.name for p in settings.backup_dir.iterdir()) == ["copy.db"] and stat.S_IMODE(target.stat().st_mode) == 0o644
    with closing(sqlite3.connect(target)) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    goals.create(conn, {"title": "After the copy", "horizon": "life"}, ME)
    cli.restore(conn, str(target))
    assert [r[0] for r in conn.execute("SELECT title FROM goal")] == ["Read the contract"]


def test_a_wal_or_shm_planted_beside_the_copys_name_has_no_effect_on_it(conn, settings, tmp_path):
    """A valid WAL of another database, put in the folder under every name SQLite could look for beside the copy: none
    of its frames reaches the copy or what loam reads of it (the attachments it lists), and the planted files are left
    as they are. Opened in place without immutable, SQLite would read that WAL, so loam never opens it so."""
    attach(conn)
    other = tmp_path / "other.db"
    with closing(sqlite3.connect(other)) as o:  # a WAL holding frames that aren't checkpointed
        o.execute("PRAGMA journal_mode=WAL")
        o.execute("PRAGMA wal_autocheckpoint=0")
        o.execute("CREATE TABLE goal (id TEXT, title TEXT)")
        o.execute("INSERT INTO goal VALUES ('x', 'Planted')")
        o.commit()
        wal, shm = (tmp_path / "other.db-wal").read_bytes(), (tmp_path / "other.db-shm").read_bytes()
    name = "loam-2026-12-01-120000Z-scheduled.db"
    planted = {f"{name}.partial-wal": wal, f"{name}.partial-shm": shm, f"{name}-wal": wal, f"{name}-shm": shm,
               f"{name}.partial-journal": b"not a journal"}
    for planted_name, body in planted.items():
        (settings.backup_dir / planted_name).write_bytes(body)
    backups.run(conn, settings, NIGHT)
    assert row(conn)["file"] == name and row(conn)["error"] is None
    assert len(list((settings.backup_dir / "attachments").iterdir())) == 1  # the copy's own list, not the WAL's tables
    for planted_name, body in planted.items():
        assert (settings.backup_dir / planted_name).read_bytes() == body
    copy = settings.backup_dir / name
    with closing(sqlite3.connect(":memory:")) as c:  # its bytes alone, as update.sh --restore hands them on
        c.deserialize(copy.read_bytes())
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("SELECT title FROM goal").fetchall() == [("Read the contract",)]


def test_a_crashed_runs_private_folder_is_removed_and_one_planted_is_left(conn, settings, tmp_path):
    folder = settings.backup_dir
    old = time.time() - 2 * backups.STALE
    crashed, young = folder / f"{backups.PRIVATE}crashed", folder / f"{backups.PRIVATE}young"
    for made in (crashed, young):
        made.mkdir(mode=0o700)
        (made / "loam.db").write_text("half a copy")
    os.utime(crashed, (old, old))  # young: perhaps a backup being made right now
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("someone's")
    (folder / f"{backups.PRIVATE}link").symlink_to(elsewhere)  # a link by that name, planted
    (folder / f"{backups.PRIVATE}file").write_text("a file by that name")
    os.utime(folder / f"{backups.PRIVATE}link", (old, old), follow_symlinks=False)
    real_lstat = Path.lstat
    monkey = pytest.MonkeyPatch()
    theirs = folder / f"{backups.PRIVATE}theirs"
    theirs.mkdir()
    os.utime(theirs, (old, old))

    def lstat(path):  # another user's folder of that name: its owner isn't loam's user
        st = real_lstat(path)
        if path == theirs:
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, os.getuid() + 1, *tuple(st)[5:]))
        return st

    monkey.setattr(Path, "lstat", lstat)
    try:
        gone = backups.prune(folder, 14, "loam-2026-12-01-120000Z-scheduled.db")
    finally:
        monkey.undo()
    assert gone == [crashed.name] and not crashed.exists()
    assert young.is_dir() and theirs.is_dir() and (folder / f"{backups.PRIVATE}file").is_file()
    assert (folder / f"{backups.PRIVATE}link").is_symlink() and (elsewhere / "keep").read_text() == "someone's"


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_an_attachments_folder_it_cant_write_to_is_named_and_the_database_is_backed_up(conn, settings, owner):
    folder = settings.backup_dir
    (folder / "attachments").mkdir(mode=0o555)  # made by scripts/backup.sh as the host's user, before loam
    attach(conn)
    owner.put("/ui/api/backups", json={"at": "03:00", "keep": 1})
    backups.run(conn, settings, NIGHT - timedelta(days=1))
    (folder / "loam-2026-11-01-000000Z-scheduled.db").write_text("an older one")
    try:
        backups.run(conn, settings, NIGHT)
    finally:
        (folder / "attachments").chmod(0o755)
    outcome = row(conn)
    assert outcome["file"] == "loam-2026-12-01-120000Z-scheduled.db" and ours(settings) == [outcome["file"]]  # pruned all the same
    assert outcome["error"].startswith("The database is backed up, but its attachments couldn't be copied: [Errno 13] Permission denied")
    assert f"'{HOST}/attachments/" in outcome["error"]
    assert "chmod" not in outcome["error"] and backups_item(owner) is None


def test_an_undeletable_old_backup_is_left_and_logged(conn, settings, owner, monkeypatch, caplog):
    """prune skips a file it can't delete (another user's, in the sticky folder) and deletes the rest."""
    folder = settings.backup_dir
    for name in ("loam-2026-11-01-000000Z-scheduled.db", "loam-2026-11-02-000000Z-scheduled.db"):
        (folder / name).write_text("older")
    real = type(folder).unlink

    def unlink(path, missing_ok=False):
        if path.name == "loam-2026-11-01-000000Z-scheduled.db":
            raise PermissionError(1, "Operation not permitted", str(path))
        return real(path, missing_ok=missing_ok)

    monkeypatch.setattr(type(folder), "unlink", unlink)
    assert backups.prune(folder, 1, "loam-2026-12-01-120000Z-scheduled.db") == ["loam-2026-11-02-000000Z-scheduled.db"]
    assert "loam-2026-11-01-000000Z-scheduled.db is left as it is" in caplog.text


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_a_folder_loam_cant_write_to_is_said_plainly_and_tried_again_an_hour_later(conn, settings, owner):
    settings.backup_dir.chmod(0o555)  # as Linux leaves a folder of yours to loam's container (user 10001)
    try:
        backups.run(conn, settings, NIGHT)
        assert row(conn)["file"] is None and ours(settings) == []
        assert row(conn)["error"] == (f"loam can't write to {HOST}. On Linux, its container's user (10001) needs to: on the"
                                      f" computer loam runs on, run chmod 1777 '{HOST}'")
        assert backups_item(owner) is None  # left, with Settings → Backups saying why
        assert owner.get("/ui/api/backups").json()["last"]["error"].startswith("loam can't write to")
        assert not backups.due(conn, settings, NIGHT + timedelta(minutes=59))
        assert backups.due(conn, settings, NIGHT + timedelta(hours=1))
    finally:
        settings.backup_dir.chmod(0o755)
    backups.run(conn, settings, NIGHT + timedelta(hours=1))
    assert row(conn)["error"] is None and backups_item(owner) == "done"


def test_an_attachment_damaged_in_loam_fails_the_backup_but_the_database_is_backed_up(conn, settings, owner):
    good, bad = attach(conn, b"good"), attach(conn, b"bad")
    (attachments.directory(conn) / bad).write_bytes(b"bitrot")
    backups.run(conn, settings, NIGHT)
    outcome = row(conn)
    assert outcome["file"] == "loam-2026-12-01-120000Z-scheduled.db" and ours(settings) == [outcome["file"]]
    assert outcome["error"] == (f"The database is backed up, but 1 attachment is missing or damaged in loam, so not in the"
                                f" backup: {bad}. A backup from before has good copies (docs/OPERATIONS.md B4)")
    assert sorted(p.name for p in (settings.backup_dir / "attachments").iterdir()) == [good]
    assert backups_item(owner) is None
    assert not backups.due(conn, settings, NIGHT + timedelta(hours=2))  # another copy would say the same: tomorrow night


def test_with_no_folder_mounted_loam_takes_no_backup_and_says_so(conn, settings, owner, tmp_path):
    for none in (dataclasses.replace(settings, backup_dir=tmp_path / "nothing", backup_host=None),
                 # compose.yml without LOAM_BACKUP_DIR mounts loam's own data volume there: no backup folder either
                 dataclasses.replace(settings, backup_dir=tmp_path, backup_host=None)):
        assert backups.folder(none) is None and backups.state(conn, none) == "unavailable"
        assert not backups.due(conn, none, NIGHT)
        backups.run(conn, none, NIGHT)
        assert row(conn)["ran_at"] is None and not list(tmp_path.glob("loam-*-scheduled.db"))


def test_with_no_folder_settings_and_setup_say_so(app, owner, monkeypatch, tmp_path):
    unmounted = dataclasses.replace(app.state.settings, backup_dir=tmp_path / "nothing", backup_host=None)
    app.state.settings = unmounted
    monkeypatch.setattr(app.state.integrations.secrets, "settings", unmounted)
    assert owner.get("/ui/api/backups").json() == {"folder": None, "mounted": False, "at": "03:00", "keep": 14,
                                                   "timezone": "Europe/Berlin", "backups": [], "last": None}
    assert backups_item(owner) == "unavailable"  # shown, with how one is set, and never counted as left


def test_the_time_and_how_many_are_yours_to_set_and_no_agents(app, owner, mint):
    assert owner.put("/ui/api/backups", json={"at": "22:30", "keep": 30}).json() | {"backups": []} == {
        "folder": HOST, "mounted": True, "at": "22:30", "keep": 30, "timezone": "Europe/Berlin", "backups": [], "last": None}
    for body in ({"at": "24:00", "keep": 14}, {"at": "3:00", "keep": 14}, {"at": "03:00", "keep": 0}, {"at": "03:00", "keep": 366},
                 {"at": "03:00"}, {"at": "03:00", "keep": 14, "folder": "/etc"}):
        assert owner.put("/ui/api/backups", json=body).status_code == 422, body
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.get("/api/v1/backups").status_code == 404 and agent.put("/api/v1/backups", json={"at": "03:00", "keep": 1}).status_code == 404
    assert owner.get("/ui/api/backups").json()["at"] == "22:30"


def test_the_scheduler_backs_up_when_its_due_once_at_a_time_and_never_holds_up_a_tick(app, conn, settings):
    sched = Scheduler(app.state.integrations)

    async def ticks():
        await sched.tick(NIGHT)
        await sched.tick(NIGHT)  # while the first runs, or after it: one backup
        await sched.wait_idle()
        await sched.tick(NIGHT + timedelta(minutes=1))  # done: not due again tonight
        await sched.wait_idle()

    asyncio.run(ticks())
    assert ours(settings) == ["loam-2026-12-01-120000Z-scheduled.db"] and row(conn)["error"] is None


def test_the_notes_kept_in_loam_are_tidied_right_after_a_nightly_backup_and_never_after_a_failed_one(app, conn, settings, monkeypatch):
    tidied = []
    monkeypatch.setattr(notes_backup, "tidy", lambda c, holding: tidied.append(holding))
    sched = Scheduler(app.state.integrations)

    async def tick(now):
        await sched.tick(now)
        await sched.wait_idle()

    asyncio.run(tick(NIGHT))
    assert ours(settings) == ["loam-2026-12-01-120000Z-scheduled.db"] and tidied == [sched.holding]  # its run lock
    asyncio.run(tick(NIGHT + timedelta(minutes=1)))
    settings.backup_dir.chmod(0o555)
    try:
        asyncio.run(tick(NIGHT + timedelta(days=1)))
    finally:
        settings.backup_dir.chmod(0o755)
    assert row(conn)["file"] is None and len(tidied) == 1


def test_without_a_backup_folder_the_notes_are_tidied_at_the_backups_time_all_the_same(app, conn, settings, monkeypatch, tmp_path):
    monkeypatch.setattr(app.state.integrations, "settings", dataclasses.replace(settings, backup_dir=tmp_path / "nothing", backup_host=None))
    tidied = []
    monkeypatch.setattr(notes_backup, "tidy", lambda c, holding: tidied.append(holding))
    sched = Scheduler(app.state.integrations)
    sched._tidied = NIGHT - timedelta(days=1)  # loam started yesterday afternoon

    async def tick(now):
        await sched.tick(now)
        await sched.wait_idle()

    asyncio.run(tick(NIGHT - timedelta(days=1) + timedelta(minutes=1)))
    assert tidied == []  # a start waits for the night
    asyncio.run(tick(NIGHT))  # 13:00 in Berlin: past tonight's 03:00
    asyncio.run(tick(NIGHT + timedelta(minutes=1)))
    assert tidied == [sched.holding] and row(conn)["ran_at"] is None  # once, and no backup


def test_a_backup_doesnt_wait_for_a_write_and_holds_no_lock_a_write_waits_for(conn, settings, app):
    """The online backup API reads: with WAL, a write in progress doesn't hold it up, and it holds up no write (an earlier issue's
    5 s busy_timeout answers 503 to a write that waits longer)."""
    attach(conn)
    with closing(db.connect(settings.db_path)) as writer:
        writer.execute("BEGIN IMMEDIATE")  # loam mid-request, holding the write lock
        writer.execute("UPDATE goal SET title = 'half-written'")
        backups.backup(conn, str(settings.backup_dir / "during.db"))
        writer.rollback()
    with closing(sqlite3.connect(settings.backup_dir / "during.db")) as c:
        assert c.execute("SELECT title FROM goal").fetchone()[0] == "Read the contract"
    with closing(db.connect(settings.db_path)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM goal").fetchone()  # a read open, as the backup's is while it copies
        with closing(db.connect(settings.db_path)) as writer:
            writer.execute("PRAGMA busy_timeout=0")  # a write that had to wait would fail at once
            with db.write(writer):
                writer.execute("UPDATE goal SET title = 'written while a backup reads'")  # WAL: a reader blocks no writer
        reader.rollback()
