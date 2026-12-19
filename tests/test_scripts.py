"""The scripts (scripts/*.sh) against a fake /data, no Docker needed: tests/fake_bin stands in for docker
(the container is a folder plus the real loam CLI) and for infisical (folders and files). Scripts that call
loam's API get the real app on a local port (`live`). Each box has a checkout of its own (the repository's files,
linked), so its .infisical.json (.yaml) and .env are the box's: linked to the fake Infisical, or (`dotenv`) not."""

import base64
import hashlib
import io
import json
import os
import pty
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn
import yaml
from cryptography.fernet import Fernet

from loam import agents, attachments, auth, briefing, bundle, chatgpt, db, gateway, goals, memory, orchestrator, periods, providers, skills
from loam.app import create_app, start_database
from loam.config import Settings
from loam.agents import OWNER_ID as ME
from loam.bundle import primer
from conftest import TIMEZONE
from fake_vault import git as vault_git, kept_in_loam

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
FAKE_BIN = ROOT / "tests" / "fake_bin"
RUNNABLE = sorted(p for p in SCRIPTS.glob("*.sh") if p.name != "lib.sh")
INFISICAL_PROJECT = "0b1c2d3e-4f50-4617-8293-a4b5c6d7e8f9"
SQLITE3_SHIM = """#!/bin/sh
# sqlite3 isn't installed here: the two kinds of query scripts/lib.sh runs, through Python's sqlite3
exec "$FAKE_PYTHON" -c 'import sqlite3, sys
try:
    for row in sqlite3.connect(sys.argv[1]).execute(sys.argv[2].rstrip(";")): print(*row, sep="|")
except sqlite3.DatabaseError as exc: sys.exit(f"Error: {exc}")' "$@"
"""


@dataclass
class Box:
    tmp: Path
    env: dict

    @property
    def checkout(self) -> Path:
        return self.tmp / "checkout"

    @property
    def dotenv(self) -> Path:
        return self.checkout / ".env"

    @property
    def volume(self) -> Path:
        return self.tmp / "volume"

    @property
    def backups(self) -> Path:
        return self.tmp / "home" / "loam-backups"

    @property
    def today(self) -> date:
        """The day its scripts name (tests/fake_bin/date), fixed when the box is made: a run that crosses midnight
        doesn't move it."""
        return date.fromisoformat(self.env["FAKE_TODAY"])

    def run(self, script: str, *args: str, input: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([str(self.checkout / "scripts" / script), *args], env=self.env, cwd=self.tmp, input=input,
                              capture_output=True, text=True, timeout=120)

    def run_until(self, said: str, then, script: str, *args: str) -> subprocess.CompletedProcess:
        """As run, and calls then() once the script has printed a line with `said`: for what has to happen at that
        point of its run, not on a clock that a slow machine outruns."""
        with subprocess.Popen([str(self.checkout / "scripts" / script), *args], env=self.env, cwd=self.tmp, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            timed_out = threading.Event()
            timer = threading.Timer(120, lambda: (timed_out.set(), proc.kill()))
            timer.start()
            stderr: list[str] = []
            reader = threading.Thread(target=lambda: stderr.append(proc.stderr.read()))
            reader.start()
            stdout, done = [], False
            try:
                for line in proc.stdout:
                    stdout.append(line)
                    if not done and said in line:
                        done = True
                        then()
                proc.wait()
                reader.join()
            finally:
                timer.cancel()
        if timed_out.is_set():
            raise subprocess.TimeoutExpired(proc.args, 120, "".join(stdout), "".join(stderr))
        return subprocess.CompletedProcess(proc.args, proc.returncode, "".join(stdout), "".join(stderr))

    def state(self, value: str | None = None) -> str:
        if value:
            (self.tmp / "state").write_text(value + "\n")
        return (self.tmp / "state").read_text().strip()

    def docker_calls(self) -> str:
        log = self.tmp / "docker.log"
        return log.read_text() if log.exists() else ""


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "volume").mkdir()
    return Settings(db_path=str(tmp_path / "volume" / "loam.db"), totp_key=Fernet.generate_key().decode(), scheduler=False,
                    env_timezone=TIMEZONE)


@pytest.fixture
def box(tmp_path, settings) -> Box:
    today = date.today()
    with closing(db.connect(settings.db_path)) as conn:
        db.migrate(conn)
        goals.create(conn, {"title": "Before", "horizon": "day", "date": today}, ME)
    (tmp_path / "home").mkdir()
    (tmp_path / "infisical" / "loam").mkdir(parents=True)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    for entry in ROOT.iterdir():
        if entry.name not in (".infisical.json", ".infisical.yaml", ".env"):
            (checkout / entry.name).symlink_to(entry)
    (checkout / ".infisical.json").write_text(json.dumps({"workspaceId": INFISICAL_PROJECT}))
    path = [str(FAKE_BIN), os.environ["PATH"]]
    if not shutil.which("sqlite3"):
        (tmp_path / "bin").mkdir()
        shim = tmp_path / "bin" / "sqlite3"
        shim.write_text(SQLITE3_SHIM)
        shim.chmod(0o755)
        path.insert(0, str(shim.parent))
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOAM_")}
    env.update(PATH=os.pathsep.join(path), HOME=str(tmp_path / "home"), FAKE_DATA=str(tmp_path / "volume"),
               FAKE_PYTHON=sys.executable, FAKE_INFISICAL=str(tmp_path / "infisical"), FAKE_TODAY=today.isoformat(),
               FAKE_TIMEZONE=settings.timezone)
    b = Box(tmp_path, env)
    b.state("running")
    # The zone loam runs on is stored, as scripts/timezone.sh stores it: deploys and starts keep it
    (tmp_path / "infisical" / "loam" / "LOAM_TIMEZONE").write_text(settings.timezone)
    # loam on compose.yml's networks: its own default one (as the fake names it), and the runners'
    (tmp_path / "networks").write_text("checkout_default\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\nloam-docker\n")
    return b


@pytest.fixture
def dotenv(box) -> Box:
    """A box whose checkout isn't linked to Infisical: the scripts keep the secrets in its .env, which holds no
    LOAM_TIMEZONE yet."""
    (box.checkout / ".infisical.json").unlink()
    (box.tmp / "infisical" / "loam" / "LOAM_TIMEZONE").unlink()
    return box


def titles(path) -> set[str]:
    with closing(sqlite3.connect(path)) as c:
        return {row[0] for row in c.execute("SELECT title FROM goal")}


def add_goal(box: Box, title: str) -> None:
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        goals.create(conn, {"title": title, "horizon": "day", "date": box.today}, ME)


def add_attachment(box: Box, content: bytes, title: str = "With a file") -> str:
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        goal, _ = goals.create(conn, {"title": title, "horizon": "life"}, ME)
        return attachments.save(conn, goal["id"], io.BytesIO(content), "report.pdf", "application/pdf", ME)[0]["id"]


def last_line(result) -> str:
    return (result.stdout.strip().splitlines() or [""])[-1]


def assert_ok(result) -> None:
    assert result.returncode == 0, result.stdout + result.stderr
    assert last_line(result).startswith("OK: "), result.stdout


def assert_failed(result, reason: str) -> None:
    assert result.returncode != 0, result.stdout
    assert f"FAILED: {reason}" in result.stderr, result.stderr


def daily(box: Box, day: date | None = None) -> Path:
    return box.backups / f"loam-{day or box.today:%Y-%m-%d}.db"


def loams_tomorrow(settings, since: date) -> set[str]:
    """loam's tomorrow (the container's, not the box's) as a script run that started on loam's day `since` set
    it: either day's, as the run may cross loam's midnight."""
    return {(day + timedelta(days=1)).isoformat() for day in (since, periods.today(settings.timezone))}


def test_a_run_across_midnight_names_the_box_s_day_not_the_clock_s(box):
    """The box's day stays the day it was made: here the clock is a day on already, as if it passed midnight
    between the box and its scripts. They write and keep by the box's day, which the tests compare with."""
    box.env["FAKE_TODAY"] = (date.today() - timedelta(days=1)).isoformat()
    box.backups.mkdir()
    oldest_kept = daily(box, box.today - timedelta(days=13))
    oldest_kept.write_text("old")
    assert_ok(box.run("backup.sh"))
    assert_ok(box.run("export.sh"))
    assert daily(box).is_file() and oldest_kept.exists() and (box.backups / f"loam-{box.today:%Y-%m-%d}.json").is_file()


def test_backup_writes_a_checked_daily_copy_and_keeps_14_days(box):
    box.backups.mkdir()
    too_old, oldest_kept = daily(box, box.today - timedelta(days=14)), daily(box, box.today - timedelta(days=13))
    not_ours = [box.backups / "loam-2020-01-01-000000-before-abc1234.db", box.backups / "notes.txt"]
    titan_too_old = box.backups / too_old.name.replace("loam-", "titan-")  # one of its own from before the rename
    for f in [too_old, oldest_kept, titan_too_old, *not_ours]:
        f.write_text("old")

    result = box.run("backup.sh")
    assert_ok(result)
    assert last_line(result) == f"OK: backed up to {daily(box)} (2 older copies deleted, 0 new attachments)"
    assert titles(daily(box)) == {"Before"}
    assert not too_old.exists() and not titan_too_old.exists()
    assert oldest_kept.exists() and all(f.exists() for f in not_ours)
    assert not list(box.backups.glob("*.partial"))

    add_goal(box, "Later the same day")
    assert_ok(box.run("backup.sh"))  # again: today's copy is replaced
    assert titles(daily(box)) == {"Before", "Later the same day"}


def test_backup_copies_each_new_attachment_once_checked_and_reports_a_damaged_one(box):
    first = add_attachment(box, b"%PDF-1.4 first")
    result = box.run("backup.sh")
    assert_ok(result)
    assert last_line(result).endswith("(0 older copies deleted, 1 new attachments)")
    assert (box.backups / "attachments" / first).read_bytes() == b"%PDF-1.4 first"

    second = add_attachment(box, b"second")
    calls = len(box.docker_calls().splitlines())
    assert_ok(box.run("backup.sh"))  # only the new one is copied: files never change
    copies = [c for c in box.docker_calls().splitlines()[calls:] if c.startswith("docker cp loam:/data/attachments/")]
    assert copies == [f"docker cp loam:/data/attachments/{second} {box.backups}/attachments/{second}.partial"]

    (box.volume / "attachments" / first).write_bytes(b"bit rot")  # damaged in loam, after it was backed up
    third = add_attachment(box, b"third")
    (box.volume / "attachments" / third).write_bytes(b"damaged before the backup")
    result = box.run("backup.sh")
    assert_failed(result, f"backed up to {daily(box)}, but attachments are missing or damaged in loam")
    assert f"{first}	damaged" in result.stdout and f"not copied, as loam's file doesn't match its sha256: {third}" in result.stdout
    assert not (box.backups / "attachments" / third).exists() and not list(box.backups.glob("attachments/*.partial"))
    assert titles(daily(box)) == {"Before", "With a file"}  # the database copy is kept all the same

    result = box.run("restore.sh", "--attachments")  # puts back what the backup has a good copy of
    assert_failed(result, f"these attachments are missing or damaged in loam, and {box.backups}/attachments has no good copy of them: {third}")
    assert (box.volume / "attachments" / first).read_bytes() == b"%PDF-1.4 first"


def test_backup_checks_its_input_and_that_loam_runs(box):
    assert_failed(box.run("backup.sh", "--dir"), "--dir needs a folder")
    (box.tmp / "a-file").write_text("")
    assert_failed(box.run("backup.sh", "--dir", "a-file"), f"{box.tmp}/a-file exists and isn't a folder")
    assert_failed(box.run("backup.sh", "extra"), "unknown argument: extra")

    assert_ok(box.run("backup.sh", "--dir", "relative"))  # relative to where you ran it
    assert titles(box.tmp / "relative" / f"loam-{box.today:%Y-%m-%d}.db") == {"Before"}

    box.state("stopped")
    assert_failed(box.run("backup.sh"), "the loam container isn't running")
    assert not box.backups.exists()


def test_restore_asks_first_then_restores_and_undo_and_cleanup_follow(box):
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    live = box.volume / "loam.db"

    assert_failed(box.run("restore.sh", str(daily(box))), "'Restore loam-")  # no terminal, no --yes: no answer
    assert titles(live) == {"Before", "After"}

    result = box.run("restore.sh", str(daily(box)), "--yes")
    assert_ok(result)
    assert titles(live) == {"Before"}
    assert "docker restart loam" in box.docker_calls()
    assert not (box.volume / "restore.db").exists()
    kept = list(box.volume.glob("loam-before-restore-*.db"))
    assert len(kept) == 1 and titles(kept[0]) == {"Before", "After"}

    assert_ok(box.run("restore.sh", "--undo", "--yes"))
    assert titles(live) == {"Before", "After"}

    assert_ok(box.run("restore.sh", "--cleanup", "--yes"))
    assert not list(box.volume.glob("loam-before-restore-*.db"))
    result = box.run("restore.sh", "--cleanup", "--yes")  # again: nothing left to do
    assert_ok(result)
    assert last_line(result) == "OK: no kept copies or unused attachment files to delete"
    assert_failed(box.run("restore.sh", "--undo", "--yes"), "no data kept by an earlier restore")


def test_a_wal_planted_beside_a_backup_reaches_neither_its_check_nor_the_restore(box, tmp_path):
    """check_db checks a copy, in a folder of its own, and restore.sh sends that copy: sqlite3 opened in place would read
    a -wal beside the file, and write it into the backup on close."""
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    other = tmp_path / "other.db"
    with closing(sqlite3.connect(other)) as o:  # a valid WAL of another database, its frames not checkpointed
        o.execute("PRAGMA journal_mode=WAL")
        o.execute("PRAGMA wal_autocheckpoint=0")
        o.execute("CREATE TABLE goal (id TEXT, title TEXT)")
        o.execute("INSERT INTO goal VALUES ('x', 'Planted')")
        o.commit()
        wal, shm = (tmp_path / "other.db-wal").read_bytes(), (tmp_path / "other.db-shm").read_bytes()
    backup = daily(box)
    before = backup.read_bytes()
    Path(f"{backup}-wal").write_bytes(wal)
    Path(f"{backup}-shm").write_bytes(shm)
    assert_ok(box.run("restore.sh", str(backup), "--yes"))
    assert titles(box.volume / "loam.db") == {"Before"}  # the backup's own data, none of the WAL's
    assert backup.read_bytes() == before and Path(f"{backup}-wal").read_bytes() == wal  # nothing written into either


def in_terminal(box: Box, script: str, *args: str, typed: str) -> tuple[int, str]:
    """Run a script on a pseudo-terminal, as you would, with `typed` as what you type at its questions."""
    # The terminal is the script's stdin, stdout and stderr: what its `[ -t 0 ]` reads (no script opens /dev/tty). Popen,
    # not pty.fork: a pytest-xdist worker has a thread of its own, and a child that runs Python between fork and exec
    # can deadlock on a lock that thread held; Popen forks and execs in C. Its own session keeps it off the
    # terminal pytest runs in.
    fd, terminal = pty.openpty()
    with subprocess.Popen([str(box.checkout / "scripts" / script), *args], env=box.env, cwd=box.tmp, stdin=terminal,
                          stdout=terminal, stderr=terminal, start_new_session=True) as proc:
        os.close(terminal)  # the script's copy only: once it exits, reading the other end fails, which ends the loop
        os.write(fd, typed.encode())  # typed ahead: the terminal holds it until the script reads
        out = b""
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:  # the script exited and closed the terminal
                break
            if not chunk:
                break
            out += chunk
    os.close(fd)
    return proc.returncode, out.decode(errors="replace")


def test_restore_in_a_terminal_lists_the_backups_and_asks(box):
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    live = box.volume / "loam.db"

    code, out = in_terminal(box, "restore.sh", str(daily(box)), typed="n\n")
    assert code == 1 and "FAILED: cancelled; nothing was changed" in out, out
    assert titles(live) == {"Before", "After"}

    code, out = in_terminal(box, "restore.sh", typed="1\ny\n")  # no file: pick 1 from the list, then confirm
    assert code == 0 and f"1) {daily(box)}" in out and "OK: restored" in out, out
    assert titles(live) == {"Before"}


def test_restore_refuses_anything_but_an_intact_loam_backup(box):
    junk = box.tmp / "junk.db"
    junk.write_text("not a database")
    other = box.tmp / "other.db"
    with closing(sqlite3.connect(other)) as c:
        c.execute("CREATE TABLE notes (x)")
    before = (box.volume / "loam.db").read_bytes()

    assert_failed(box.run("restore.sh", str(junk), "--yes"), f"{junk} failed its integrity check")
    assert_failed(box.run("restore.sh", "other.db", "--yes"), f"{other} is not a loam database")
    assert_failed(box.run("restore.sh", str(box.tmp / "missing.db"), "--yes"), "no backup at")
    assert_failed(box.run("restore.sh", "--yes"), "name the backup file")  # no terminal to pick from a list
    assert_failed(box.run("restore.sh", "--undo", "a.db"), "--undo takes no file")
    assert (box.volume / "loam.db").read_bytes() == before
    assert "restore" not in box.docker_calls()


def goal_rows(path) -> list:
    """Every goal, read-only: a connection that writes would checkpoint the WAL on close."""
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as c:
        return c.execute("SELECT * FROM goal ORDER BY id").fetchall()


def killed_after_a_goal(path, title: str) -> None:
    """A loam killed after it wrote a goal: that commit only in the WAL, as a crash loop leaves it."""
    subprocess.run([sys.executable, "-c", "import os, sys; from loam import db, goals; from loam.agents import OWNER_ID; "
                    "goals.create(db.connect(sys.argv[1]), {'title': sys.argv[2], 'horizon': 'life'}, OWNER_ID); os._exit(0)",
                    str(path), title], check=True, cwd=ROOT)
    assert Path(f"{path}-wal").stat().st_size > 0


def damage_a_table(path) -> None:
    """A good header but a damaged table: it opens, and fails its quick_check."""
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as c:
        page = c.execute("SELECT rootpage FROM sqlite_master WHERE name = 'goal'").fetchone()[0]
        size = c.execute("PRAGMA page_size").fetchone()[0]
    data = bytearray(path.read_bytes())
    data[(page - 1) * size:page * size] = b"\xff" * size
    path.write_bytes(data)


@pytest.mark.parametrize("damage", ["not a database", "a damaged table"])
def test_restore_with_loam_stopped_moves_the_damaged_database_aside(box, damage):
    """Only a file that isn't a whole database is kept as loam-damaged-*, which --undo doesn't take."""
    assert_ok(box.run("backup.sh"))
    live = box.volume / "loam.db"
    if damage == "not a database":
        live.write_text("damaged")
    else:
        damage_a_table(live)
    damaged_bytes = live.read_bytes()
    box.state("stopped")

    result = box.run("restore.sh", str(daily(box)), "--yes")
    assert_ok(result)
    damaged = list(box.volume.glob("loam-damaged-*.db"))
    assert len(damaged) == 1 and damaged[0].read_bytes() == damaged_bytes
    assert f"isn't a whole database and is kept as {damaged[0]}*." in last_line(result)  # the fake's /data is the volume
    assert "it would put back an earlier restore's copy, not this one" in last_line(result)
    assert titles(live) == {"Before"}
    assert not list(box.volume.glob("loam-before-restore-*"))
    assert not (box.volume / "restore.db").exists() and not list(box.volume.glob("loam-restoring*"))
    assert box.state() == "running"
    assert "docker stop loam" in box.docker_calls() and "docker start loam" in box.docker_calls()
    assert_failed(box.run("restore.sh", "--undo", "--yes"), "no data kept by an earlier restore")  # nor an empty one


def test_restore_with_loam_stopped_keeps_what_it_replaces_so_undo_puts_back_exactly_that(box):
    """With loam stopped, the database a restore replaces is kept as a restore in place keeps it, its WAL in it,
    so --undo puts back that one, not the older copy an earlier restore kept."""
    live = box.volume / "loam.db"
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    assert_ok(box.run("restore.sh", str(daily(box)), "--yes"))  # in place: keeps Before and After
    [earlier] = box.volume.glob("loam-before-restore-*.db")
    earlier = earlier.rename(box.volume / "loam-before-restore-20260101T000000Z.db")  # earlier, not this second
    killed_after_a_goal(live, "Since")
    replaced = goal_rows(live)
    assert len(replaced) == 2  # Before, and Since in the WAL
    box.state("stopped")

    assert_ok(box.run("restore.sh", str(daily(box)), "--yes"))
    assert titles(live) == {"Before"}
    kept = sorted(box.volume.glob("loam-before-restore-*"))  # one self-contained file each: no -wal or -shm beside
    assert len(kept) == 2 and kept[0] == earlier and goal_rows(kept[1]) == replaced
    assert not list(box.volume.glob("loam-damaged-*")) and not list(box.volume.glob("loam-restoring*"))

    result = box.run("restore.sh", "--undo", "--yes")
    assert_ok(result)
    assert f"puts back {kept[1]}, the data" in result.stdout  # the fake's /data is the volume folder
    assert goal_rows(live) == replaced


def test_restore_with_loam_stopped_keeps_a_wal_without_its_database_aside(box):
    """A loam.db-wal whose loam.db is gone would be replayed into the restored database: it's kept aside instead."""
    live = box.volume / "loam.db"
    assert_ok(box.run("backup.sh"))
    killed_after_a_goal(live, "Since")
    wal = (box.volume / "loam.db-wal").read_bytes()
    live.unlink()
    box.state("stopped")

    result = box.run("restore.sh", str(daily(box)), "--yes")
    assert_ok(result)
    [kept] = box.volume.glob("loam-damaged-*.db-wal")
    assert f"isn't a whole database and is kept as {str(kept).removesuffix('-wal')}*." in last_line(result)
    assert goal_rows(live) == goal_rows(daily(box))  # the backup's, nothing of the WAL's
    assert kept.read_bytes() == wal and not list(box.volume.glob("loam-damaged-*.db"))
    assert not list(box.volume.glob("loam-before-restore-*")) and not list(box.volume.glob("loam-restoring*"))


def test_restore_with_loam_stopped_leaves_a_database_it_cant_check_as_it_is(box):
    """A loam.db it can't check (here locked, as if open elsewhere) isn't damaged: the restore stops before it's
    touched and says why, rather than keep it where --undo can't reach it."""
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    live = box.volume / "loam.db"
    before = live.read_bytes()
    box.state("stopped")

    with closing(sqlite3.connect(live)) as other:
        other.execute("BEGIN IMMEDIATE")
        result = box.run("restore.sh", str(daily(box)), "--yes")
    assert_failed(result, "the restore failed")
    assert "database is locked" in result.stderr
    assert live.read_bytes() == before and titles(live) == {"Before", "After"}
    assert not list(box.volume.glob("loam-damaged-*")) and not list(box.volume.glob("loam-before-restore-*"))
    assert not (box.volume / "restore.db").exists() and not list(box.volume.glob("loam-restoring*"))
    assert box.state() == "stopped"


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_restore_says_a_refused_backup_apart_from_a_restore_that_failed(box, state):
    """A backup loam restore refuses (here one a newer loam migrated) leaves the data as it was. A restore that
    fails (here a full disk) says the restore failed, never that the backup was refused, and doesn't start loam."""
    assert_ok(box.run("backup.sh"))
    newer = box.tmp / "newer.db"  # passes the host's checks; loam restore refuses it
    shutil.copy(daily(box), newer)
    with closing(sqlite3.connect(newer)) as c:  # a migration this loam doesn't have
        c.execute("INSERT INTO schema_migration (name, applied_at) VALUES ('9999_from_a_newer_loam.sql', 'x')")
        c.commit()
    add_goal(box, "After")
    live = box.volume / "loam.db"
    box.state(state)

    refused = box.run("restore.sh", str(newer), "--yes")
    assert_failed(refused, {"running": "loam restore refused it (error above); your data is unchanged",
                            "stopped": f"loam restore refused {newer} (error above), so your data is as it was; loam is still stopped"}[state])
    assert "is from a newer version of loam" in refused.stderr

    (box.tmp / "restore-fails").touch()
    failed = box.run("restore.sh", str(daily(box)), "--yes")
    assert_failed(failed, {"running": "the restore failed (error above): loam runs on the data it had",
                           "stopped": "the restore failed (error above); loam is stopped"}[state])
    assert "No space left on device" in failed.stderr and "loam restore refused" not in failed.stderr

    assert titles(live) == {"Before", "After"} and box.state() == state
    assert not list(box.volume.glob("loam-damaged-*")) and not list(box.volume.glob("loam-before-restore-*"))
    assert not (box.volume / "restore.db").exists() and not list(box.volume.glob("loam-restoring*"))


def test_restore_with_loam_stopped_runs_in_loams_own_image_one_from_before_loam_restore_offline_too(box):
    """After scripts/rollback.sh, loam's image may be older than `loam restore --offline`. The stopped path runs
    this checkout's loam/offline_restore.py with that image's python, by the image's id (the one docker start starts),
    and only needs its `loam restore`: the backup is migrated to that image's version, the one that starts again."""
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    (box.tmp / "container-image").write_text("sha256:previous\n")
    old = box.tmp / "image-bin" / "loam"  # the image's loam, first on its PATH: one from before --offline
    old.parent.mkdir()
    old.write_text('#!/usr/bin/env bash\n[[ " $* " != *" --offline "* ]] || { echo "loam: error: unrecognized arguments:'
                   f' --offline" >&2; exit 2; }}\nexec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"\n')
    old.chmod(0o755)
    box.state("stopped")

    assert_ok(box.run("restore.sh", str(daily(box)), "--yes"))
    assert titles(box.volume / "loam.db") == {"Before"}
    [kept] = box.volume.glob("loam-before-restore-*.db")
    assert titles(kept) == {"Before", "After"}
    assert "docker run --rm -i --network none -v checkout_loam_data:/data --entrypoint python sha256:previous -I -c " in box.docker_calls()


@pytest.mark.parametrize("health, in_place", [
    ("starting", False),  # a crash-looping loam, caught in one of its runs, before its first healthcheck
    ("unhealthy", False),  # or after it
    ("healthy", True),
    ("none", True),  # no healthcheck at all: running alone says it
])
def test_restore_takes_a_running_loam_for_a_stopped_one_unless_its_healthy(box, health, in_place):
    """A loam that crash-loops (a database a newer loam migrated) reads as running between its restarts, and dies
    while a restore execs into it. Only a healthy one is restored in place; any other is stopped and restored from a
    throwaway container."""
    assert_ok(box.run("backup.sh"))
    add_goal(box, "After")
    (box.tmp / "health").write_text(health + "\n")

    assert_ok(box.run("restore.sh", str(daily(box)), "--yes"))
    assert titles(box.volume / "loam.db") == {"Before"}
    [kept] = box.volume.glob("loam-before-restore-*.db")  # either way, for --undo
    assert titles(kept) == {"Before", "After"}
    assert ("docker stop loam" in box.docker_calls()) != in_place
    assert box.state() == "running"


def test_restore_drill_runs_as_one_command_and_proves_an_attachment_survives(box):
    result = box.run("restore-drill.sh", "--yes")
    assert_ok(result)
    assert f"OK: backed up to {daily(box)}" in result.stdout
    assert "scripts/restore.sh --undo" in result.stdout
    assert titles(box.volume / "loam.db") == {"Before", "Restore drill (scripts/restore-drill.sh)"}  # a deleted goal
    drill = re.search(r"Added ([0-9A-Z]{26})\.", result.stdout)[1]
    assert f"Deleted /data/attachments/{drill}" in result.stdout and f"{drill} was missing: put back from" in result.stdout
    assert f"The test attachment {drill} is back, matching its sha256." in result.stdout
    assert (box.volume / "attachments" / drill).read_bytes() == (box.backups / "attachments" / drill).read_bytes()
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert attachments.check(conn) == []  # every file in place
        assert conn.execute("SELECT deleted_at FROM goal WHERE id = (SELECT goal_id FROM attachment WHERE id = ?)", (drill,)).fetchone()[0]


def test_a_drill_stopped_before_the_restore_puts_the_test_attachment_back(box):
    code, out = in_terminal(box, "restore-drill.sh", typed="n\n")
    assert code == 1 and "FAILED: cancelled; nothing was changed" in out, out
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert attachments.check(conn) == []


@pytest.fixture
def starting(box, settings) -> Box:
    """A box whose loam does, as it starts, what loam does to its data."""
    (box.tmp / "on-start").write_text("\"$FAKE_PYTHON\" -c 'import sys; from loam import app, db; app.start_database(db.connect(sys.argv[1]),"
                                      f" None)' {shlex.quote(settings.db_path)}\n")
    return box


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_a_restore_takes_the_notes_kept_in_loam_back_and_undo_brings_the_newer_ones(starting, settings, state):
    box, folder = starting, kept_in_loam(settings.db_path, {"Today.md": "One.\n", "Gone.md": "Here.\n"})
    assert_ok(box.run("backup.sh"))
    then = vault_git(folder, "rev-parse", "HEAD")
    (folder / "Today.md").write_text("Two.\n")
    (folder / "Gone.md").unlink()
    vault_git(folder, "add", "-A")
    vault_git(folder, "commit", "-q", "-m", "Since")
    newer = vault_git(folder, "rev-parse", "HEAD")
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):  # as each write records it
        conn.execute("UPDATE integration_source SET cursor = replace(cursor, ?, ?)", (then.strip(), newer.strip()))
    box.state(state)
    assert_ok(box.run("restore.sh", str(daily(box)), "--yes"))
    assert vault_git(folder, "rev-parse", "HEAD") == then and (folder / "Gone.md").read_text() == "Here.\n"
    assert_ok(box.run("restore.sh", "--undo", "--yes"))
    assert vault_git(folder, "rev-parse", "HEAD") == newer and (folder / "Today.md").read_text() == "Two.\n" and not (folder / "Gone.md").exists()


def test_a_restore_names_the_notes_folder_it_moved_aside(starting, settings):
    box, folder = starting, kept_in_loam(settings.db_path, {"Today.md": "One.\n"})
    assert_ok(box.run("backup.sh"))
    shutil.rmtree(folder / ".git")  # not a notes base any more
    result = box.run("restore.sh", str(daily(box)), "--yes")
    assert_ok(result)
    [aside] = folder.parent.glob(f"{folder.name}-before-restore-*")
    assert f"it's kept whole as {aside}" in result.stdout and (aside / "Today.md").read_text() == "One.\n"
    earlier = aside.rename(aside.with_name(f"{folder.name}-before-restore-20260101T000000Z"))  # an earlier restore's
    assert "kept whole" not in box.run("restore.sh", str(daily(box)), "--yes").stdout
    odd = folder.parent / f"{folder.name}-before-restore-20260102T000000Z\nmade by hand"  # a newline in its name
    odd.mkdir()
    hostile = folder.parent / f"{folder.name}-before-restore-a b;$(touch X)"
    hostile.mkdir()
    cleanup = box.run("restore.sh", "--cleanup", "--yes")
    assert_ok(cleanup)
    assert "may hold notes newer than the backup restored" in cleanup.stdout and f"(docker cp loam:{earlier} .)" in cleanup.stdout
    quoted = subprocess.run(["bash", "-c", 'printf %q "$1"', "-", f"loam:{hostile}"], capture_output=True, text=True, check=True).stdout
    assert f"(docker cp {quoted} .)" in cleanup.stdout and "\\$\\(touch\\ X\\)" in quoted  # pasted, it runs nothing
    assert "Deleted 3 notes folders set aside by a restore." in cleanup.stdout
    assert [p.name for p in folder.parent.iterdir()] == [folder.name]


def test_a_backup_that_cant_hold_the_notes_fails_and_keeps_the_days_copy(box, settings):
    folder = kept_in_loam(settings.db_path, {"Today.md": "One.\n"})
    assert_ok(box.run("backup.sh"))
    before = daily(box).read_bytes()
    folder.rename(folder.parent / "moved")
    result = box.run("backup.sh")
    assert_failed(result, "loam backup failed (error above); no copy was made")
    assert "the notes kept in loam can't be backed up" in result.stderr and daily(box).read_bytes() == before


def test_the_drill_loses_the_notes_folder_and_the_restore_brings_it_back(starting, settings):
    box, folder = starting, kept_in_loam(settings.db_path, {"Today.md": "One.\n"})
    result = box.run("restore-drill.sh", "--yes")
    assert_ok(result)
    assert "Added loam-restore-drill.md." in result.stdout and f"Moved {folder} away" in result.stdout
    assert "The notes are back, the test note with them" in result.stdout
    assert vault_git(folder, "ls-tree", "-r", "--name-only", "HEAD").split() == ["Today.md"]
    assert [p.name for p in folder.parent.iterdir()] == [folder.name]


def test_a_drill_stopped_before_the_restore_puts_the_notes_back(starting, settings):
    box, folder = starting, kept_in_loam(settings.db_path, {"Today.md": "One.\n"})
    code, out = in_terminal(box, "restore-drill.sh", typed="n\n")
    assert code == 1 and "FAILED: cancelled; nothing was changed" in out and "couldn't be put back" not in out, out
    assert vault_git(folder, "ls-tree", "-r", "--name-only", "HEAD").split() == ["Today.md"]
    assert [p.name for p in folder.parent.iterdir()] == [folder.name]


def test_restore_puts_back_the_attachments_the_restored_data_refers_to_and_cleanup_removes_the_rest(box):
    kept = add_attachment(box, b"kept")
    assert_ok(box.run("backup.sh"))
    newer = add_attachment(box, b"newer than the backup")
    (box.volume / "attachments" / kept).unlink()  # lost since the backup

    result = box.run("restore.sh", str(daily(box)), "--yes")
    assert_ok(result)
    assert "and 1 attachments" in last_line(result)
    assert (box.volume / "attachments" / kept).read_bytes() == b"kept"
    assert (box.volume / "attachments" / newer).exists()  # not referred to any more, but left in place

    old = time.time() - 7200
    os.utime(box.volume / "attachments" / newer, (old, old))
    result = box.run("restore.sh", "--cleanup", "--yes")
    assert_ok(result)
    assert newer in result.stdout and last_line(result) == "OK: deleted 1 kept copies and 1 unused attachment files"
    assert not (box.volume / "attachments" / newer).exists() and (box.volume / "attachments" / kept).exists()
    assert last_line(box.run("restore.sh", "--cleanup", "--yes")) == "OK: no kept copies or unused attachment files to delete"


def test_restore_reads_no_file_of_yours_into_loam_whatever_ids_loam_lists(box):
    """As update.sh --restore (tests/test_install.py): an id from loam that isn't a ULID (../../secret), a copy that's
    a symlink and any copy in an attachments/ that's a symlink are counted as lost, never read, and an escape sequence
    in an id is printed as ?; the drill's test attachment is checked as loam gives it."""
    secret = box.tmp / "home" / "secret"  # loam-backups/attachments/../../secret
    secret.write_text("a private key")
    traversal, link, escape = "../../secret", goals.new_ulid(), "\x1b[2K\x1b[1Afake"
    (box.backups / "attachments").mkdir(parents=True)
    (box.backups / "attachments" / link).symlink_to(secret)
    taken = box.tmp / "taken"
    shim = box.tmp / "shim" / "loam"
    shim.parent.mkdir()
    box.env["PATH"] = f"{shim.parent}{os.pathsep}{box.env['PATH']}"

    def loam(command: str, answer: str, rc: int) -> None:  # a loam that answers `command` as it likes, and takes whatever it's given
        shim.write_text('#!/usr/bin/env bash\n'
                        f'if [ "${{1:-}}" = {command} ]; then printf "%s\\n" {answer}; exit {rc}; fi\n'
                        f'if [ "${{1:-}}" = attachment-put ]; then cat >>"{taken}"; exit 0; fi\n'
                        f'exec "{FAKE_BIN / "loam"}" "$@"\n')
        shim.chmod(0o755)

    loam("attachments-check", f'"{traversal}\tmissing" "{link}\tmissing" "{escape}\tmissing"', 1)
    result = box.run("restore.sh", "--attachments")
    assert_failed(result, f"these attachments are missing or damaged in loam, and {box.backups}/attachments has no good copy"
                          f" of them: {traversal} {link} ?[2K?[1Afake")
    assert "\x1b" not in result.stdout + result.stderr

    outside = box.tmp / "outside"  # attachments/ a symlink to a folder of yours: a file in it with an id's name too
    outside.mkdir()
    held = goals.new_ulid()
    (outside / held).write_text("a file of yours")
    shutil.rmtree(box.backups / "attachments")
    (box.backups / "attachments").symlink_to(outside)
    loam("attachments-check", f'"{held}\tmissing"', 1)
    assert_failed(box.run("restore.sh", "--attachments"),
                  f"these attachments are missing or damaged in loam, and {box.backups}/attachments has no good copy of them: {held}")
    (box.backups / "attachments").unlink()

    loam("drill-attachment", f'"{traversal}"', 0)
    result = box.run("restore-drill.sh", "--yes")
    assert_failed(result, f"loam drill-attachment answered {traversal}, which isn't an attachment id")
    assert "Added" not in result.stdout and not list(box.backups.glob("loam-*.db"))  # checked before anything else
    assert not taken.exists()


def test_backup_names_no_file_by_an_id_that_isnt_one_of_loams(box):
    """The ids backup.sh copies by are in loam's database: one that isn't a ULID (../../evil) is never a path, so a
    broken-into loam can't have it write a file of its choosing outside the backup folder; nor through an
    attachments/ that it made a symlink."""
    attachment = add_attachment(box, b"evil")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        conn.execute("UPDATE attachment SET id = '../../evil' || char(27) || '[2K' WHERE id = ?", (attachment,))
        conn.commit()
    (box.volume / "attachments" / attachment).rename(box.tmp / "evil\x1b[2K")  # volume/attachments/../../evil…: it matches
    result = box.run("backup.sh")
    assert_failed(result, f"backed up to {daily(box)}, but loam's data names the attachments above by ids that aren't"
                          " loam's: nothing copies or restores those")
    assert "not copied, as these aren't attachment ids (a ULID each): ../../evil?[2K" in result.stdout
    assert "\x1b" not in result.stdout + result.stderr
    assert [p.name for p in (box.tmp / "home").iterdir()] == ["loam-backups"]  # nothing written beside it

    shutil.rmtree(box.backups / "attachments")
    elsewhere = box.tmp / "elsewhere"
    elsewhere.mkdir()
    (box.backups / "attachments").symlink_to(elsewhere)
    assert_failed(box.run("backup.sh"), f"{box.backups}/attachments is a symlink, and loam writes the backup folder")
    assert not list(elsewhere.iterdir())


def test_export_writes_todays_json(box):
    attachment = add_attachment(box, b"%PDF-1.4 not in the export")
    assert_ok(box.run("export.sh"))
    text = (box.backups / f"loam-{box.today:%Y-%m-%d}.json").read_text()
    data = json.loads(text)
    assert [g["title"] for g in data["goals"]] == ["Before", "With a file"]
    assert [(a["id"], a["name"], a["size"]) for a in data["attachments"]] == [(attachment, "report.pdf", 26)]
    assert "not in the export" not in text  # listed, without their content


def test_restore_drill_uses_the_backup_it_made_when_midnight_passes_meanwhile(box):
    """The box's day moves on while backup.sh backs up (at `loam backup`, after it named the copy by the day it
    began). restore-drill.sh uses the copy it wrote, not the next day's, which isn't there."""
    tomorrow = box.today + timedelta(days=1)
    day, wrapper = box.tmp / "day", box.tmp / "midnight" / "loam"
    day.write_text(f"{box.today}\n")
    wrapper.parent.mkdir()
    wrapper.write_text(f"""#!/bin/sh
# the loam CLI, and midnight passes as it backs up
if [ "$1" = backup ]; then echo {tomorrow} >"{day}"; fi
exec "{FAKE_BIN / 'loam'}" "$@"
""")
    wrapper.chmod(0o755)
    box.env.update(FAKE_TODAY_FILE=str(day), PATH=os.pathsep.join([str(wrapper.parent), box.env["PATH"]]))
    result = box.run("restore-drill.sh", "--yes")
    assert_ok(result)
    assert f"OK: backed up to {daily(box)}" in result.stdout and day.read_text().strip() == str(tomorrow)
    assert not daily(box, tomorrow).exists()


def test_setup_link_prints_a_fresh_link_each_run_until_the_account_exists(box, settings):
    """scripts/setup-link.sh, for an owner whose setup link expired: a fresh link each run, which replaces the
    one before (only its hash is kept); once the account exists, it says to log in instead."""
    runs = [box.run("setup-link.sh") for _ in range(2)]
    assert [r.returncode for r in runs] == [0, 0], runs[-1].stderr
    tokens = [re.search(r"^  \S+/setup#(\S+)$", r.stdout, re.M)[1] for r in runs]
    with closing(db.connect(settings.db_path)) as conn:
        assert conn.execute("SELECT token_hash FROM setup_token").fetchone()[0] == hashlib.sha256(tokens[1].encode()).hexdigest()
        with conn:
            conn.execute("INSERT INTO owner (id, username, password_hash, totp_secret_enc, created_at)"
                         " VALUES (1, 'owner', 'x', 'x', '2026-01-01T00:00:00.000Z')")
    done = box.run("setup-link.sh")
    assert done.returncode == 0 and "account exists already, so there's no setup link: log in" in done.stdout
    box.state("stopped")
    assert_failed(box.run("setup-link.sh"), "the loam container isn't running; scripts/up.sh starts it")


def test_unlock_integration_check_and_memory_check(box):
    assert_ok(box.run("unlock.sh"))
    assert_failed(box.run("integration-check.sh"), "loam has no integrations yet")
    result = box.run("memory-check.sh")  # tests/test_memory.py runs `loam memory check` against a fake Honcho
    assert_failed(result, "the memory check stopped")
    assert "Memory isn't set up" in result.stderr and "1. creates the agents" in result.stdout


def test_outlook_link_stores_only_an_ics_link_and_asks_before_replacing(box):
    stored = box.tmp / "infisical" / "loam" / "integrations" / "OUTLOOK_ICS_URL"
    html = "https://outlook.office365.com/owa/calendar/a/b/calendar.html"
    assert_failed(box.run("outlook-link.sh", input=html + "\n"), "that isn't an ICS link")
    assert not stored.exists()

    ics = "https://outlook.office365.com/owa/calendar/a/b/calendar.ics"
    result = box.run("outlook-link.sh", input=ics + "\n")
    assert_ok(result)
    assert stored.read_text() == ics
    assert ics not in result.stdout + result.stderr  # the link is a password: never echoed

    assert_failed(box.run("outlook-link.sh", input=ics + "x.ics\n"), "'OUTLOOK_ICS_URL already exists")
    assert stored.read_text() == ics

    assert_failed(box.run("outlook-link.sh", "Team!"), "a calendar's name is lowercase letters")
    assert_ok(box.run("outlook-link.sh", "team-b", input=ics + "\n"))  # a second calendar, under a name of its own
    assert (stored.parent / "OUTLOOK_TEAM_B_ICS_URL").read_text() == ics and stored.read_text() == ics
    assert_failed(box.run("outlook-link.sh", "--yes", "other", input=ics + "\n"), "nothing is stored as OUTLOOK_OTHER_ICS_URL to replace")
    assert not (stored.parent / "OUTLOOK_OTHER_ICS_URL").exists()  # renewing a name no source reads stores nothing


def test_mail_login_stores_a_mailbox_login_and_leaves_no_agent_a_copy(box):
    """docs/OPERATIONS.md I3: the login goes to /loam/integrations; an agent's own old mail login in /loam/agents is removed, and
    a copy of the very password stored there fails the step (the password wasn't rotated). No value is ever echoed."""
    folder = box.tmp / "infisical" / "loam"
    (folder / "agents").mkdir()
    (folder / "agents" / "SMTP_PASS").write_text("the-old-password")
    (folder / "agents" / "LOAM_TOKEN_ASSISTANT").write_text("loam_assistant_" + "t" * 32)
    result = box.run("mail-login.sh", "assistant", "--yes", input="assistant@example.net\nrotated-Pa55word\n")
    assert_ok(result)
    assert (folder / "integrations" / "MAIL_ASSISTANT_USERNAME").read_text() == "assistant@example.net"
    assert (folder / "integrations" / "MAIL_ASSISTANT_PASSWORD").read_text() == "rotated-Pa55word"
    assert not (folder / "agents" / "SMTP_PASS").exists() and (folder / "agents" / "LOAM_TOKEN_ASSISTANT").exists()
    assert "Removed SMTP_PASS from /loam/agents." in result.stdout and "rotated-Pa55word" not in result.stdout + result.stderr

    # A renewal under another NAME would store secrets no account reads: --yes refuses it, naming the logins there are.
    result = box.run("mail-login.sh", "chief", "--yes", input="assistant@example.net\nrotated-again-pw\n")
    assert_failed(result, "MAIL_CHIEF_PASSWORD isn't stored yet, but other mailboxes' are (MAIL_ASSISTANT_PASSWORD): renewing a login keeps the NAME")
    assert not (folder / "integrations" / "MAIL_CHIEF_PASSWORD").exists() and "rotated-Pa55word" not in result.stdout + result.stderr
    assert_ok(box.run("mail-login.sh", "assistant", "--yes", input="assistant@example.net\nrotated-again-pw\n"))  # its own NAME: fine

    (folder / "agents" / "OLD_SKILL_MAIL").write_text("never-rotated-pw")  # the same password, under another name
    result = box.run("mail-login.sh", "owner", input="owner@example.org\nnever-rotated-pw\n")  # a new mailbox: said, then asked
    assert "Note: MAIL_OWNER_PASSWORD isn't stored yet, but other mailboxes' are (MAIL_ASSISTANT_PASSWORD)" in result.stdout
    assert_failed(result, "/loam/agents held this very password (OLD_SKILL_MAIL)")
    assert "never-rotated-pw" not in result.stdout + result.stderr
    assert_failed(box.run("mail-login.sh"), "which mailbox?")
    assert_failed(box.run("mail-login.sh", "assistant@"), "'assistant@' isn't a mailbox name")


def test_imap_contract_check_needs_loams_image(box):
    (box.tmp / "no-image").touch()
    assert_failed(box.run("imap-contract-check.sh"), "there's no loam:local image yet; deploy first (make deploy)")


@pytest.fixture
def live(box, settings):
    """loam on a free local port, on the box's database; the scripts reach it as LOAM_URL."""
    # uvicorn serves on the socket bound here, not on a port number found free and then released: under pytest-xdist
    # another worker's server could take that port between the two binds.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(settings), log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [s]}, daemon=True)
        thread.start()
        for _ in range(500):
            if server.started:
                break
            time.sleep(0.01)
        assert server.started, "loam didn't start in 5 s"
        box.env["LOAM_URL"] = f"http://127.0.0.1:{s.getsockname()[1]}"
        yield box.env["LOAM_URL"]
        server.should_exit = True
        thread.join(5)


def stored_orchestrator_token(box: Box) -> str:
    return (box.tmp / "infisical" / "loam" / "agents" / "LOAM_ORCHESTRATOR_TOKEN").read_text()


def test_orchestrator_token_is_issued_stored_and_tested_and_kept_while_it_works(box, live):
    result = box.run("orchestrator-token.sh")
    assert_ok(result)
    token = stored_orchestrator_token(box)
    assert re.fullmatch(r"loamorch_[A-Za-z0-9]{32}", token) and token not in result.stdout + result.stderr
    again = box.run("orchestrator-token.sh")
    assert_ok(again)
    assert "nothing changed" in last_line(again) and stored_orchestrator_token(box) == token

    with closing(db.connect(str(box.volume / "loam.db"))) as conn, conn:
        conn.execute("DELETE FROM orchestrator_token")  # revoked in Settings → Agents
    assert_failed(box.run("orchestrator-token.sh"), "'LOAM_ORCHESTRATOR_TOKEN in /loam/agents doesn't work")
    assert_ok(box.run("orchestrator-token.sh", "--yes"))
    assert stored_orchestrator_token(box) != token


def test_the_scripts_reach_loam_at_the_public_url_its_container_runs_with(box, live):
    """No address in the scripts. LOAM_URL or LOAM_PUBLIC_URL, else the container's LOAM_PUBLIC_URL, else they stop."""
    url = box.env.pop("LOAM_URL")
    box.env["FAKE_PUBLIC_URL"] = url  # LOAM_PUBLIC_URL, in the container's environment
    result = box.run("orchestrator-token.sh")
    assert_ok(result)
    assert f"docker inspect -f {{{{range .Config.Env}}}}{{{{println .}}}}{{{{end}}}} loam" in box.docker_calls()
    box.env["FAKE_PUBLIC_URL"] = ""  # a container started earlier
    assert_failed(box.run("orchestrator-token.sh"), "where is loam reached? Set LOAM_PUBLIC_URL with scripts/https.sh off and loam's address (e.g. scripts/https.sh off http://localhost:8484")
    box.env["LOAM_PUBLIC_URL"] = url + "/"
    assert "nothing changed" in last_line(box.run("orchestrator-token.sh"))


CLAUDE_TOKEN = "sk-ant-oat01-" + "s" * 60


@pytest.fixture
def subscription(monkeypatch):
    """The Claude token, where loam's SecretStore finds it without Infisical: its own environment."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", CLAUDE_TOKEN)


def test_agent_run_once_starts_a_run_prints_its_bundle_and_ends_it(box, live, subscription):
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assistant = agents.create(conn, {"name": "Assistant", "description": "", "soul_md": "---\nname: assistant\n---\nYou are Assistant.",
                                    "runtime": "claude-code", "model": "claude-opus-5-5", "can_read": 1, "can_write": 0,
                                    "can_calendar": 0, "builtin_tools_json": '["read"]'})
    assert_failed(box.run("agent-run-once.sh", "assistant"), "there's no LOAM_ORCHESTRATOR_TOKEN in /loam/agents")
    assert_ok(box.run("orchestrator-token.sh"))

    result = box.run("agent-run-once.sh", "assistant")
    assert_ok(result)
    bundle = json.loads(result.stdout.split("==> Its bundle\n", 1)[1].split("\n", 1)[0])
    assert (bundle["agent"], bundle["model"], bundle["files"]["system-prompt.md"]) == ("Assistant", "claude-opus-5-5", "You are Assistant.\n\n" + primer(frozenset({"read"})))
    assert bundle["secrets"] == {"CLAUDE_CODE_OAUTH_TOKEN": "(not shown)"}
    assert "loamrun_" not in result.stdout + result.stderr and stored_orchestrator_token(box) not in result.stdout
    assert CLAUDE_TOKEN not in result.stdout + result.stderr
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        run = conn.execute("SELECT * FROM agent_run").fetchone()
    assert (run["agent_id"], run["trigger"], run["status"], run["summary"], run["token_hash"]) == \
        (assistant["id"], "manual", "ok", "By hand: scripts/agent-run-once.sh", None)  # through Run now: only a due agent starts

    assert_failed(box.run("agent-run-once.sh", "nobody"), "there's no agent named 'nobody' (there are: Assistant)")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        agents.update(conn, assistant["id"], {}, "paused")
    assert_failed(box.run("agent-run-once.sh", "Assistant"), "Assistant is paused")


def test_main_address_makes_one_of_your_addresses_the_one_the_briefing_goes_to(box):
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        for a in ("owner@home.example", "owner@other.example"):
            gateway.add_recipient(conn, ME, "email", a)
    assert_failed(box.run("main-address.sh", "--yes"), "which address?")
    result = box.run("main-address.sh", "--yes", "nobody@example.org")
    assert_failed(result, "it isn't your main address")
    assert "nobody@example.org isn't one of your own email addresses; they are: owner@home.example, owner@other.example" in result.stderr
    result = box.run("main-address.sh", "--yes", " Owner@Home.Example ")  # as Settings compares it
    assert_ok(result)
    assert "Done: owner@home.example is your main email address" in result.stdout
    assert_ok(box.run("main-address.sh", "--yes", "owner@home.example"))  # again: harmless
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert gateway.to_you(conn, "email") == ["owner@home.example"]


def briefing_row(box: Box, status: str, agent_id: int = 1, date: str = "2026-10-24") -> None:
    """A briefing as send_briefing keeps it."""
    with closing(db.connect(str(box.volume / "loam.db"))) as conn, db.write(conn):
        conn.execute("INSERT INTO briefing (date, agent_id, inputs_json, payload_json, html, text, status, created_at)"
                     " VALUES (?, ?, '{}', '{}', '', '', ?, '2026-10-24T05:02:00.000Z')", (date, agent_id, status))


def test_briefing_task_gives_assistant_the_daily_task_without_touching_her_soul_then_runs_it(box, settings):
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assistant = agents.create(conn, {"name": "Assistant", "description": "", "soul_md": "You are Assistant, chief of staff.", "runtime": "claude-code",
                                    "model": "", "can_read": 1, "can_write": 1, "can_calendar": 0, "builtin_tools_json": "[]"})
        mailbox = gateway.create_account(conn, {"connector": "imap-smtp", "name": "assistant@", "type": "agent", "agent_id": assistant["id"], "level": "standard",
                                                "ceiling": None, "secret_refs": {"imap_username": "U", "imap_password": "P"},
                                                "config": {"imap_host": "imap.example.org", "smtp_host": "smtp.example.org", "addresses": ["assistant@example.org"]}})
        agents.update(conn, assistant["id"], {"grants_json": json.dumps([{"account_id": mailbox["integration_id"], "level": "send"}])})
    assert_failed(box.run("briefing-task.sh", "--yes"), "which agent?")  # no agent is anyone's default
    since = periods.today(settings.timezone)
    result = box.run("briefing-task.sh", "--yes", "assistant")
    assert_failed(result, "Assistant can't send a briefing yet")
    assert "Done: Assistant reads all goals and your library now (version 3), so it sends only to you." in result.stdout
    assert "Done: Assistant has the task 'Daily briefing' every day at 07:00, from tomorrow." in result.stdout
    assert "Still to do: None of your own email addresses is set" in result.stdout
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        row = agents.get(conn, assistant["id"])
        assert (row["soul_md"], row["can_read"], row["can_reading"], row["can_write"]) == ("You are Assistant, chief of staff.", 1, 1, 1)
        [task] = conn.execute("SELECT * FROM goal WHERE title = 'Daily briefing'").fetchall()
        assert (task["horizon"], task["start_time"], task["recur_freq"], task["assignee_id"], task["notes_md"]) == \
            ("day", "07:00", "daily", assistant["id"], briefing.TASK) and task["period_start"] in loams_tomorrow(settings, since)
        assert conn.execute("SELECT agent_id FROM pickup WHERE goal_id = ?", (task["id"],)).fetchone()[0] == assistant["id"]  # each morning at 07:00
        assert conn.execute("SELECT COUNT(*) FROM inbox_item").fetchone()[0] == 0  # nothing today
        assert agents.account(conn, mailbox["integration_id"])["type"] == "agent"  # her mailbox stays hers
        gateway.add_recipient(conn, ME, "email", "owner@example.org")
    result = box.run("briefing-task.sh", "--yes", "ASSISTANT")
    assert_ok(result)
    assert "Done:" not in result.stdout  # set up already
    with closing(db.connect(str(box.volume / "loam.db"))) as conn, db.write(conn):
        conn.execute("UPDATE goal SET notes_md = 'old notes', start_time = '06:30' WHERE title = 'Daily briefing'")
    assert "Done:" not in box.run("briefing-task.sh", "--yes", "assistant").stdout  # its time and notes are yours, left as they are
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        [task] = conn.execute("SELECT * FROM goal WHERE title = 'Daily briefing' AND deleted_at IS NULL").fetchall()  # still one
        assert (task["notes_md"], task["start_time"]) == ("old notes", "06:30")
    assert last_line(result) == "OK: Assistant sends your daily briefing every morning at 07:00; scripts/briefing-task.sh --run Assistant sends one now"

    box.env["BRIEFING_POLL_SECONDS"] = "0.2"
    briefing_row(box, "sent", assistant["id"] + 1)  # another agent's, already there: not this run's
    waiting = "It's in Assistant's inbox; waiting for the briefing"  # the script has noted the newest briefing and given the task
    result = box.run_until(waiting, lambda: briefing_row(box, "sent", assistant["id"]),  # what the run the orchestrator starts would keep
                           "briefing-task.sh", "--yes", "--run", "assistant")
    assert_ok(result)
    assert last_line(result) == "OK: the briefing for 2026-10-24 went out; it's on Daily briefing in loam"
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        [item] = conn.execute("SELECT * FROM inbox_item").fetchall()  # today's task, at once: her run starts
        assert (item["agent_id"], item["kind"]) == (assistant["id"], "assigned")
    assert_failed(box.run_until(waiting, lambda: briefing_row(box, "held", assistant["id"]), "briefing-task.sh", "--yes", "--run", "assistant"),
                  "the briefing for 2026-10-24 waits in your Inbox")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        agents.update(conn, assistant["id"], {}, "paused")
        before = conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0]
    assert_failed(box.run("briefing-task.sh", "--yes", "--run", "assistant"), "Assistant is paused")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0] == before  # refused before anything changed
    assert_failed(box.run("briefing-task.sh", "--yes", "nobody"), "there's no agent named 'nobody' (there are: Assistant)")




def test_memory_review_task_gives_an_agent_cleared_for_your_profile_the_nightly_review_an_hour_after_the_dream(box, settings):
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assistant = agents.create(conn, {"name": "Assistant", "description": "", "soul_md": "You are Assistant.", "runtime": "claude-code", "model": "",
                                    "can_read": 0, "can_write": 1, "can_calendar": 0, "builtin_tools_json": "[]",
                                    "clearance": "standard"})  # below your profile's read level (restricted)
    assert_failed(box.run("memory-review-task.sh", "--yes"), "which agent?")  # no agent is anyone's default
    assert_failed(box.run("memory-review-task.sh", "--yes", "--at", "25:00", "assistant"), "--at 25:00 isn't a time")
    assert_failed(box.run("memory-review-task.sh", "--yes", "nobody"), "there's no agent named 'nobody' (there are: Assistant)")
    help_text = box.run("memory-review-task.sh", "--help").stdout
    assert "--at    its time, HH:MM in loam's timezone, instead of an hour after the nightly dream" in help_text
    result = box.run("memory-review-task.sh", "--yes", "assistant")
    assert_failed(result, "Assistant can't review USER.md yet")
    assert "Still to do: memory isn't on" in result.stdout and ("Still to do: Assistant can't read memory's view of you: its clearance is below restricted."
                                                                " Raise it in Settings → Agents → Assistant → Access (with a code).") in result.stdout
    assert "Done:" not in result.stdout  # no time to give it yet: memory is off and no --at
    assert "Assistant can't get the task yet: with memory or its nightly dream off, give it a time with --at." in result.stdout
    with closing(db.connect(str(box.volume / "loam.db"))) as conn, db.write(conn):
        conn.execute("INSERT INTO integration (kind, name, permission, enabled, config_json, created_at, modified_at)"
                     " VALUES ('honcho', 'Memory', 'read', 1, '{\"base_url\": \"http://honcho-api:8000\", \"dream_at\": \"02:30\"}', 'x', 'x')")
        conn.execute("UPDATE agent SET can_read = 1, clearance = 'restricted' WHERE id = ?", (assistant["id"],))
    since = periods.today(settings.timezone)
    result = box.run("memory-review-task.sh", "--yes", "ASSISTANT")
    assert_ok(result)
    # the real time, before it asks: an hour after the dream
    assert result.stdout.index("Assistant gets the task 'Review USER.md' every day at 03:30, from tomorrow.") < result.stdout.index("Done:")
    assert "Done: Assistant has the task 'Review USER.md' every day at 03:30, from tomorrow." in result.stdout
    assert last_line(result) == "OK: Assistant reviews USER.md every night; its suggestions wait for you on Settings → User & Memory"
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        [task] = conn.execute("SELECT * FROM goal WHERE title = 'Review USER.md'").fetchall()
        assert (task["horizon"], task["start_time"], task["recur_freq"], task["assignee_id"], task["notes_md"]) == \
            ("day", "03:30", "daily", assistant["id"], memory.REVIEW_TASK) and task["period_start"] in loams_tomorrow(settings, since)
        assert agents.get(conn, assistant["id"])["soul_md"] == "You are Assistant."  # its soul isn't touched
    again = box.run("memory-review-task.sh", "--yes", "--at", "05:00", "assistant")  # safe to re-run: the task it has stays as it is
    assert_ok(again)
    assert "Done:" not in again.stdout and "gets the task" not in again.stdout  # --at doesn't move it, and it says so
    assert again.stdout.count("Assistant already has the task 'Review USER.md' at 03:30; move it in the planner.") == 2  # before it asks, and after
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert [tuple(r) for r in conn.execute("SELECT start_time FROM goal WHERE title = 'Review USER.md' AND deleted_at IS NULL")] == [("03:30",)]


def test_claude_token_stores_only_a_setup_token_and_never_shows_it(box):
    stored = box.tmp / "infisical" / "loam" / "integrations" / "CLAUDE_CODE_OAUTH_TOKEN"
    assert_failed(box.run("claude-token.sh", input="sk-ant-api03-an-api-key-is-not-it\n"), "that isn't a token from claude setup-token")
    assert not stored.exists()

    result = box.run("claude-token.sh", input=CLAUDE_TOKEN + "\n")
    assert_ok(result)
    assert stored.read_text() == CLAUDE_TOKEN and CLAUDE_TOKEN not in result.stdout + result.stderr
    assert_failed(box.run("claude-token.sh", input=CLAUDE_TOKEN + "\n"), "'CLAUDE_CODE_OAUTH_TOKEN already exists")
    assert_ok(box.run("claude-token.sh", "--yes", input=CLAUDE_TOKEN + "x\n"))
    assert stored.read_text() == CLAUDE_TOKEN + "x"


def test_reader_inbox_stores_only_the_mailboxs_password_and_never_shows_it(box):
    """docs/OPERATIONS.md J5: the Reader's mailbox password, as READER_INBOX_PASSWORD, for the Reader's settings to name."""
    stored = box.tmp / "infisical" / "loam" / "integrations" / "READER_INBOX_PASSWORD"
    password = "reader-Pa55word!"
    result = box.run("reader-inbox.sh", input=password + "\n")
    assert_ok(result)
    assert stored.read_text() == password and password not in result.stdout + result.stderr
    assert "the Reader's settings" in last_line(result)
    assert_failed(box.run("reader-inbox.sh", input=password + "\n"), "'READER_INBOX_PASSWORD already exists")
    assert_ok(box.run("reader-inbox.sh", "--yes", input=password + "2\n"))  # safe to run again: a new password
    assert stored.read_text() == password + "2"
    assert_failed(box.run("reader-inbox.sh", "assistant"), "unknown argument: assistant")


def test_reader_inbox_with_env_says_loam_reads_it_after_up(dotenv):
    result = dotenv.run("reader-inbox.sh", input="reader-Pa55word!\n")
    assert_ok(result)
    assert dotenv_value(dotenv, "READER_INBOX_PASSWORD") == "reader-Pa55word!" and "reader-Pa55word!" not in result.stdout + result.stderr
    assert "stored in .env. Next: scripts/up.sh, so loam reads it" in last_line(result)


HONCHO_SECURITY = """import base64, json
class JWTParams:
    def __init__(self, **claims): self.claims = claims
def create_jwt(params):
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return part({"alg": "HS256"}) + "." + part(params.claims) + ".c2lnbmVkLWluLWhvbmNobw"
"""


def test_honcho_token_makes_a_loam_only_key_inside_honchos_container_and_never_shows_it(box):
    stored = box.tmp / "infisical" / "loam" / "integrations" / "HONCHO_API_KEY"
    assert_failed(box.run("honcho-token.sh"), "honcho-api couldn't make a key")  # no Honcho code in the container
    assert not stored.exists()
    (box.tmp / "src").mkdir()  # Honcho's src.security, as in its image, where the fake container's python finds it
    (box.tmp / "src" / "security.py").write_text(HONCHO_SECURITY)
    box.env["PYTHONPATH"] = str(box.tmp)

    result = box.run("honcho-token.sh")
    assert_ok(result)
    key = stored.read_text()
    claims = json.loads(base64.urlsafe_b64decode(key.split(".")[1] + "=="))
    assert claims == {"w": "loam"} and key not in result.stdout + result.stderr
    assert "docker exec honcho-api python -c" in box.docker_calls()
    assert_failed(box.run("honcho-token.sh"), "'HONCHO_API_KEY already exists")
    # A host from before the rename keeps its memories in titan (LOAM_HONCHO_WORKSPACE, scripts/rename-to-loam.sh): its key too
    (box.tmp / "infisical" / "loam" / "LOAM_HONCHO_WORKSPACE").write_text("titan")
    assert_ok(box.run("honcho-token.sh", "--yes"))
    assert json.loads(base64.urlsafe_b64decode(stored.read_text().split(".")[1] + "==")) == {"w": "titan"}
    box.state("stopped")
    assert_failed(box.run("honcho-token.sh", "--yes"), "the container honcho-api isn't running here")


def test_runner_setup_builds_starts_and_checks_the_runner_side(box):
    result = box.run("runner-setup.sh")
    assert_ok(result)
    calls = box.docker_calls()
    # An image from an earlier version has no label, and both runtimes: the build keeps them
    assert "docker build --build-arg RUNTIMES=claude-code opencode -t loam-agent-runner:local runner" in calls
    assert "docker compose --profile core --profile runners up -d" in calls
    assert "docker run --rm --network none --entrypoint curl loam-agent-runner:local --version" in calls  # agents need it
    assert "docker run --rm --network none --entrypoint claude loam-agent-runner:local --version" in calls
    assert "docker run --rm --network none --entrypoint opencode loam-agent-runner:local --version" in calls
    assert "docker run --rm --network none --entrypoint python3 loam-agent-runner:local --version" in calls  # skills' scripts
    assert "docker restart loam-egress loam-egress-openai loam-egress-openrouter" in calls
    assert "api.anthropic.com through the egress proxy on loam-runners → 404" in result.stdout
    assert "chatgpt.com through the egress proxy on loam-runners-openai → 403" in result.stdout  # Cloudflare's answer: it got there
    assert "socket proxy: /_ping → OK, /images/json → 403" in result.stdout

    (box.tmp / "networks").write_text("proxy\napps-net\nloam-runners\n")
    assert_failed(box.run("runner-setup.sh"), "loam isn't on loam-runners-openai")
    (box.tmp / "networks").write_text("proxy\napps-net\n")
    assert_failed(box.run("runner-setup.sh"), "loam isn't on loam-runners")


def test_runner_setup_builds_the_runtimes_picked_tells_loam_and_checks_only_theirs(box):
    """ADR 0045: --runtimes picks the runner's runtimes; the image's label records them, and every compose the
    scripts run hands them to loam, which refuses agents of any other. Without --runtimes a rerun keeps what the image
    has. Only a picked runtime's binary, network and provider are checked: one you didn't pick can't fail the setup."""
    result = box.run("runner-setup.sh", "--runtimes", "opencode")
    assert_ok(result)
    calls = box.docker_calls()
    assert "docker build --build-arg RUNTIMES=opencode -t loam-agent-runner:local runner" in calls
    assert "--entrypoint opencode loam-agent-runner:local --version" in calls and "--entrypoint claude " not in calls
    assert "chatgpt.com through the egress proxy on loam-runners-openai → 403" in result.stdout and "api.anthropic.com" not in result.stdout
    assert "  loam knows the runner has opencode.\n" in result.stdout and (box.tmp / "runner-runtimes-told").read_text() == "opencode"
    assert last_line(result).startswith("OK: the runners are set up: loam-agent-runner:local with opencode, loam-runners with")

    before = len(box.docker_calls().splitlines())
    assert_ok(box.run("runner-setup.sh"))  # again, without --runtimes: what the image has
    assert "docker build --build-arg RUNTIMES=opencode -t loam-agent-runner:local runner" in box.docker_calls().splitlines()[before:]

    result = box.run("runner-setup.sh", "--runtimes", "opencode,claude-code,opencode")  # each once, in one order
    assert_ok(result)
    assert (box.tmp / "runner-runtimes").read_text() == "claude-code opencode"
    assert "  loam knows the runner has claude-code, opencode.\n" in result.stdout
    (box.tmp / "runner-runtimes-told").unlink()
    assert lib(box, "compose up -d").returncode == 0  # every compose of the scripts (a deploy, a start) hands it on
    assert (box.tmp / "runner-runtimes-told").read_text() == "claude-code opencode"

    (box.tmp / "no-image").write_text("")  # a host without a runner image: loam doesn't know, and refuses none
    assert lib(box, "built_runtimes").stdout == ""


def test_runner_setup_on_a_host_without_a_runner_builds_claude_code_and_opencode(box):
    """No runner image yet and no --runtimes: DEFAULT_RUNTIMES, the Dockerfile's default, never every runtime there is
    (Codex only when picked)."""
    (box.tmp / "no-image").write_text("")
    result = box.run("runner-setup.sh")
    assert_ok(result)
    calls = box.docker_calls()
    assert "docker build --build-arg RUNTIMES=claude-code opencode -t loam-agent-runner:local runner" in calls
    assert "--entrypoint codex" not in calls and "  loam knows the runner has claude-code, opencode.\n" in result.stdout


@pytest.mark.parametrize("value, reason", [
    ("gemini", "--runtimes: 'gemini' is no runtime; the runtimes are claude-code, codex, opencode"),
    ("claude-code,gemini", "--runtimes: 'gemini' is no runtime; the runtimes are claude-code, codex, opencode"),
    (",", "--runtimes names no runtime; give at least one of claude-code, codex, opencode"),
    ("", "--runtimes takes one or more of claude-code, codex, opencode, separated by commas (e.g. --runtimes claude-code,codex,opencode), not ''"),
    ("claude-code opencode", "--runtimes takes one or more of claude-code, codex, opencode, separated by commas"),
    ("*", "--runtimes takes one or more of claude-code, codex, opencode, separated by commas"),
])
def test_runner_setup_refuses_runtimes_it_doesnt_know_or_none_and_builds_nothing(box, value, reason):
    assert_failed(box.run("runner-setup.sh", "--runtimes", value), reason)
    assert "docker build" not in box.docker_calls() and "compose" not in box.docker_calls()


def test_runner_setup_stops_when_loam_doesnt_get_the_runtimes(box):
    """compose.yml must hand loam LOAM_RUNNER_RUNTIMES: loam started without them refuses no agent, so the setup says so."""
    fake = box.tmp / "fake-bin"
    fake.mkdir()
    (fake / "docker").write_text(f'#!/usr/bin/env bash\nunset LOAM_RUNNER_RUNTIMES\nexec {FAKE_BIN / "docker"} "$@"\n')
    (fake / "docker").chmod(0o755)  # a compose.yml that doesn't pass it on, as far as loam's environment goes
    box.env["PATH"] = f"{fake}{os.pathsep}{box.env['PATH']}"
    assert_failed(box.run("runner-setup.sh"), "loam was started with LOAM_RUNNER_RUNTIMES '', not 'claude-code opencode': compose.yml must give loam that variable")


def test_a_script_stops_at_a_runtime_the_runner_lacks_naming_the_command_that_adds_it(box):
    """runner-check.sh and openai-models.sh (need_runtime), as loam words it for an agent (loam.agents.not_built)."""
    (box.tmp / "runner-runtimes").write_text("claude-code")
    assert lib(box, "need_runtime claude-code; echo has it").stdout == "has it\n"
    result = lib(box, "need_runtime opencode")
    assert result.returncode == 1
    assert ("FAILED: loam-agent-runner:local has no opencode: it was built with claude-code. scripts/runner-setup.sh --runtimes"
            " claude-code,opencode adds it") in result.stderr
    (box.tmp / "runner-runtimes").write_text("opencode")
    assert "has no claude-code: it was built with opencode. scripts/runner-setup.sh --runtimes claude-code,opencode adds" in lib(
        box, "need_runtime claude-code").stderr
    (box.tmp / "runner-runtimes").unlink()  # an image built earlier: no label, both runtimes
    assert lib(box, 'need_runtime opencode; need_runtime claude-code; echo "$(built_runtimes)"').stdout == "claude-code opencode\n"
    assert "has no codex: it was built with claude-code, opencode. scripts/runner-setup.sh --runtimes claude-code,codex,opencode adds" in lib(
        box, "need_runtime codex").stderr  # Codex never, without its label


# runner/Dockerfile's step that installs the runtimes, as Docker hands it to /bin/sh: lines continued with a
# backslash joined, the ARG RUNTIMES in its environment. Run with a stand-in npm and runtimes that log their arguments;
# no Docker here, so this is how the step's logic is checked (runner-setup.sh checks the label a real build wrote).
DOCKERFILE = (ROOT / "runner" / "Dockerfile").read_text()
INSTALL_STEP = next(line.removeprefix("RUN ") for line in DOCKERFILE.replace("\\\n", "").splitlines()
                    if line.startswith("RUN ") and "$RUNTIMES" in line)
RUNTIMES_DEFAULT = re.search(r'^ARG RUNTIMES="([^"]*)"$', DOCKERFILE, re.M)[1]


def install_runtimes(tmp_path: Path, runtimes: str | None = None, failing: str = "") -> tuple[subprocess.CompletedProcess, list[str]]:
    """The step with RUNTIMES (the ARG's default when None); `failing`: a package npm fails to install."""
    bin_dir, log = tmp_path / "stand-ins", tmp_path / "calls"
    bin_dir.mkdir(exist_ok=True)
    log.write_text("")
    for name in ("npm", "claude", "codex", "opencode", "apt-get", "rm"):
        fails = f'case "$*" in *{failing}*) exit 1 ;; esac\n' if failing and name == "npm" else ""
        (bin_dir / name).write_text(f'#!/bin/sh\necho "{name} $*" >>"{log}"\n{fails}')
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "RUNTIMES": RUNTIMES_DEFAULT if runtimes is None else runtimes}
    result = subprocess.run(["/bin/sh", "-c", INSTALL_STEP], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    return result, log.read_text().splitlines()


# Each runtime's line of the step: its pinned package and its executable, as the Dockerfile has them
INSTALLS = {runtime: [f"npm install -g {package}", f"{binary} --version"]
            for runtime, package, binary in re.findall(r"^\s+([a-z-]+)\) npm install -g (\S+@\d[^\s;]*); (\S+) --version ;;", DOCKERFILE, re.M)}
PINS = re.findall(r"npm install -g (\S+@\d[^\s;]*)", DOCKERFILE)
CLAUDE_CODE, CODEX, OPENCODE = INSTALLS["claude-code"], INSTALLS["codex"], INSTALLS["opencode"]
# Codex trusts the system's CA certificates, which the image has only with it (runner/Dockerfile)
CA_CERTIFICATES = ["apt-get update", "apt-get install -y --no-install-recommends ca-certificates", "rm -rf /var/lib/apt/lists/*"]


def test_the_runner_installs_the_runtimes_its_build_names_each_pinned_and_checked(tmp_path):
    result, calls = install_runtimes(tmp_path)  # the default: Claude Code and OpenCode, as the owner's runner always had
    assert result.returncode == 0, result.stderr
    assert calls == CLAUDE_CODE + OPENCODE + ["npm cache clean --force"]
    assert RUNTIMES_DEFAULT == "claude-code opencode"  # Codex only when picked
    for runtimes, installed in (("opencode", OPENCODE), ("claude-code", CLAUDE_CODE), ("  opencode   claude-code ", OPENCODE + CLAUDE_CODE),
                                ("codex", CA_CERTIFICATES + CODEX), ("claude-code  codex", CA_CERTIFICATES + CLAUDE_CODE + CODEX)):
        result, calls = install_runtimes(tmp_path, runtimes)
        assert result.returncode == 0, result.stderr
        assert calls == installed + ["npm cache clean --force"], runtimes
    assert 'LABEL loam.runtimes="$RUNTIMES"' in DOCKERFILE  # what the scripts read back (lib.sh built_runtimes)
    assert DOCKERFILE.index("ARG RUNTIMES=") > DOCKERFILE.index("RUN apt-get")  # changing the runtimes keeps curl's and python3's layer


@pytest.mark.parametrize("runtimes, said", [
    ("", "RUNTIMES names no runtime; give at least one of: claude-code codex opencode"),
    ("   ", "RUNTIMES names no runtime"),
    ("gemini", "RUNTIMES: 'gemini' is no runtime; the runtimes are claude-code, codex and opencode"),
    ("claude-code,opencode", "RUNTIMES: 'claude-code,opencode' is no runtime"),  # spaces, not commas: runner-setup.sh turns them
    ("*", "RUNTIMES: '*' is no runtime"),  # never a file name: the step doesn't expand globs
])
def test_the_runner_build_fails_without_a_runtime_or_with_one_it_doesnt_know(tmp_path, runtimes, said):
    (tmp_path / "claude-code").write_text("")  # a file a glob would find
    result, calls = install_runtimes(tmp_path, runtimes)
    assert result.returncode != 0 and said in result.stderr
    assert "npm cache clean --force" not in calls


def test_the_runner_build_fails_when_a_runtime_doesnt_install(tmp_path):
    """Each command on its own (not `npm … && claude …`, which `set -e` doesn't stop at): a failed install fails the build."""
    result, calls = install_runtimes(tmp_path, failing=OPENCODE[0].removeprefix("npm install -g "))
    assert result.returncode != 0
    assert calls == CLAUDE_CODE + OPENCODE[:1]


def test_every_list_of_runtimes_names_the_same_ones(box):
    """A runtime is in all of them or none: runner/Dockerfile's install step, scripts/lib.sh's RUNTIMES
    (alphabetical, as loam.agents.not_built sorts the command it names) and runtime_parts, install/install.sh's,
    loam's Runtime, its bundle templates, and the agent page's list; and the orchestrator has a network for each one's
    provider host, runtime_parts' and key_parts' (Claude Code on an Anthropic key, OpenCode on OpenRouter), behind its proxy. The Dockerfile's
    default is lib.sh's DEFAULT_RUNTIMES, some of them (Codex only when picked). And `make runtime-check` installs the
    packages the Dockerfile pins, and compose.yml hands loam LOAM_RUNNER_RUNTIMES."""
    import typing
    shell = re.search(r'^RUNTIMES="([^"]*)"$', (SCRIPTS / "lib.sh").read_text(), re.M)[1].split()
    default = re.search(r'^DEFAULT_RUNTIMES="([^"]*)"$', (SCRIPTS / "lib.sh").read_text(), re.M)[1].split()
    assert shell == sorted(shell) and default == RUNTIMES_DEFAULT.split() and set(default) < set(shell)
    assert re.search(r'^RUNTIMES="([^"]*)"', (ROOT / "install" / "install.sh").read_text(), re.M)[1].split() == shell
    assert re.findall(r"^\s+([a-z-]+)\) npm install -g ", DOCKERFILE, re.M) == list(INSTALLS) == shell
    assert [line[0].removeprefix("npm install -g ") for line in INSTALLS.values()] == PINS  # one pinned package each
    assert sorted(typing.get_args(agents.Runtime)) == sorted(bundle.TEMPLATES) == shell
    web = (ROOT / "web" / "src" / "lib" / "agents.ts").read_text()
    assert sorted(re.findall(r"\['([a-z-]+)', '[^']+'\]", re.search(r"export const RUNTIMES[^\n]*", web)[0])) == shell
    compose = yaml.safe_load((ROOT / "compose.yml").read_text())
    named = {n.get("name", key): key for key, n in compose["networks"].items()}
    for runtime, parts in [*((r, f"runtime_parts {r}") for r in shell), ("claude-code", "key_parts anthropic"), ("opencode", "key_parts openrouter")]:
        network, egress, provider, binary = lib(box, f'{parts}; echo "$network $egress $provider $binary"').stdout.split()
        assert network == orchestrator.NETWORKS[provider] and INSTALLS[runtime][1] == f"{binary} --version", parts
        [proxy] = [s for s in compose["services"].values() if s.get("container_name") == egress]  # its proxy, on its network
        assert named[network] in proxy["networks"], runtime
        [hosts] = [v.split(":")[0] for v in proxy["volumes"] if v.endswith(":/etc/squid/hosts:ro")]  # letting its provider through
        assert provider in (ROOT / hosts).read_text().split(), runtime
    makefile = (ROOT / "Makefile").read_text()
    sed = re.search(r"sed -n '([^']*)' \$\(CURDIR\)/runner/Dockerfile", makefile)[1]
    pinned = subprocess.run(["sed", "-n", sed, str(ROOT / "runner" / "Dockerfile")], capture_output=True, text=True, check=True).stdout
    assert pinned.split() == PINS and len(PINS) == len(shell)
    assert compose["services"]["loam"]["environment"]["LOAM_RUNNER_RUNTIMES"] == "${LOAM_RUNNER_RUNTIMES:-}"


def test_the_scripts_start_the_runner_side_only_on_a_host_that_set_it_up(dotenv, live):
    """A new host runs loam alone, without the socket proxy and its /var/run/docker.sock. runner-setup.sh opts it
    into agents; from then on every script starts the egress proxies and the socket proxy with loam, as on a host that
    runs them already, with no setting to make."""
    side = ("loam-docker-proxy", "loam-egress", "loam-egress-openai", "loam-egress-openrouter")
    for name in side:
        (dotenv.tmp / f"state-{name}").write_text("missing\n")  # a new host: none of them was ever made
    dotenv.env["FAKE_TIMEZONE"] = "UTC"  # and its loam on the default zone, as nothing sets one

    said = ""

    def composed(script: str, *args: str) -> list[str]:
        nonlocal said
        calls = len(dotenv.docker_calls().splitlines())
        result = dotenv.run(script, *args)
        assert_ok(result)
        said = result.stdout
        return [c for c in dotenv.docker_calls().splitlines()[calls:] if c.startswith("docker compose ")]

    assert composed("first-start.sh", "--yes") == ["docker compose --profile core -f compose.yml up -d --no-build"]  # loam:local is here
    assert composed("up.sh") == ["docker compose --profile core config --no-interpolate", "docker compose --profile core up -d --no-build"]
    assert "  Runner side: not set up on this host (scripts/runner-setup.sh sets it up)\n" in said
    assert all((dotenv.tmp / f"state-{name}").read_text() == "missing\n" for name in side)

    assert "docker compose --profile core --profile runners up -d" in composed("runner-setup.sh")
    assert all((dotenv.tmp / f"state-{name}").read_text() == "running\n" for name in side)
    # Their containers are the host's opt-in: every script keeps them, whichever of them is left
    assert composed("up.sh") == ["docker compose --profile core --profile runners config --no-interpolate",
                                 "docker compose --profile core --profile runners up -d --no-build"]
    assert "  Runner side: started (loam-docker-proxy is here)\n" in said
    assert [c.split(" -c ")[0] for c in composed("rollback.sh", "--yes")] == [  # loam:previous accepts the new migrations
        "docker compose --profile core --profile runners run --rm -T --no-deps --entrypoint python loam",
        "docker compose --profile core --profile runners up -d"]
    assert "  Runner side: started (loam-docker-proxy is here)\n" in said
    # Stopped or crashed, they still count: the next deploy starts them again, never leaves them down
    for name in side:
        (dotenv.tmp / f"state-{name}").write_text("stopped\n")
    assert lib(dotenv, 'set_profiles; echo "${PROFILES[*]}"').stdout == "--profile core --profile runners\n"
    for name in side[1:]:
        (dotenv.tmp / f"state-{name}").write_text("missing\n")
    assert lib(dotenv, 'set_profiles; echo "${PROFILES[*]}"').stdout == "--profile core --profile runners\n"
    (dotenv.tmp / "state-loam-docker-proxy").write_text("missing\n")
    (dotenv.tmp / "orchestrator").write_text("running\n")  # switched on: it needs the socket proxy
    assert lib(dotenv, 'set_profiles; echo "${PROFILES[*]}"').stdout == "--profile core --profile runners\n"
    (dotenv.tmp / "orchestrator").unlink()
    assert lib(dotenv, 'set_profiles; echo "${PROFILES[*]}"').stdout == "--profile core\n"


# What a runtime does with the bundle's MCP config: loam's `me` tool over /mcp, with LOAM_URL and LOAM_TOKEN from the
# runner. Prints the id it answers (nothing if it isn't reached, so the check fails).
MCP_ME = ("fetch(process.env.LOAM_URL + '/mcp', {method: 'POST', body: JSON.stringify({jsonrpc: '2.0', id: 1, method: 'tools/call',"
          " params: {name: 'me', arguments: {}}}), headers: {Authorization: 'Bearer ' + process.env.LOAM_TOKEN, 'Content-Type':"
          " 'application/json', Accept: 'application/json, text/event-stream'}}).then((r) => r.json())"
          ".then((j) => console.log(JSON.parse(j.result.content[0].text).id)).catch(() => {})")


# loam-check as an earlier issue made it (loam.cli.CHECK_SKILL then): before its script.
SKILL_254 = (b"---\nname: loam-check\ndescription: Use this skill for every reply in a loam runner check, before you reply.\n---\n\n"
             b"# loam runner check\n\nEnd your reply with one space and the word quokka, after everything else it holds.\n")


@pytest.fixture
def claude(box, tmp_path, live, refusing_proxy):
    """A fake claude for the runner that scripts/runner-check.sh starts (tests/fake_curl.py runs it)."""
    bin_dir = tmp_path / "claude-bin"
    bin_dir.mkdir()
    # Each answers with the code word in its task's file, its id, the line its skill's script prints and the word its
    # skill adds, as runner-check asks, and reports its skill tool's call as the runtime does; the skill is where the
    # runner wrote it, or there's no word. The script runs on python3 behind a proxy that answers its CONNECT with 403,
    # as the runner's egress proxy does.
    skill_word = (f'$(HTTPS_PROXY={refusing_proxy} python3 {{0}}/skills/loam-check/scripts/check.py "$(cat tasks/*/files/code-word.txt)")'
                  " $(sed -n 's/.*the word \\([a-z]*\\),.*/\\1/p' {0}/skills/loam-check/SKILL.md)")
    (bin_dir / "claude").write_text("#!/bin/sh\n"  # if it got Claude's token, or an Anthropic key and no token
                                    'if [ -n "$ANTHROPIC_API_KEY" ]; then [ -z "$CLAUDE_CODE_OAUTH_TOKEN" ] || exit 3; else [ -n "$CLAUDE_CODE_OAUTH_TOKEN" ] || exit 3; fi\n'
                                    f'word="$(cat tasks/*/files/code-word.txt) $(node -e {shlex.quote(MCP_ME)}) {skill_word.format(".claude")}"\n'
                                    'echo \'{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "loam-check"}}]}}\'\n'
                                    'echo "{\\"type\\": \\"result\\", \\"is_error\\": false, \\"result\\": \\"$word\\", \\"total_cost_usd\\": 0.0002}"\n')
    (bin_dir / "claude").chmod(0o755)
    (bin_dir / "opencode").write_text("#!/bin/sh\n"  # the same, as OpenCode's JSON events, if it got its ChatGPT access token
                                      # or, on OpenRouter, the key and no ChatGPT token
                                      'case "$*" in *"--model openrouter/"*) [ -n "$OPENROUTER_API_KEY" ] && [ -z "$OPENCODE_AUTH_CONTENT" ] || exit 3 ;;\n'
                                      '  *) [ -n "$OPENCODE_AUTH_CONTENT" ] || exit 3 ;; esac\n'
                                      f'word="$(cat tasks/*/files/code-word.txt) $(node -e {shlex.quote(MCP_ME)}) {skill_word.format(".opencode")}"\n'
                                      'echo \'{"type": "step_start", "part": {}}\'\n'
                                      'echo \'{"type": "tool_use", "part": {"tool": "skill", "state": {"status": "completed", "input": {"name": "loam-check"}}}}\'\n'
                                      'echo "{\\"type\\": \\"text\\", \\"part\\": {\\"text\\": \\"$word\\"}}"\n'
                                      'echo \'{"type": "step_finish", "part": {"cost": 0}}\'\n')
    (bin_dir / "opencode").chmod(0o755)
    (bin_dir / "codex").write_text("#!/bin/sh\n"  # the same, as Codex's JSON events, if its home holds its config and login
                                   '[ -s "$CODEX_HOME/auth.json" ] && [ -s "$CODEX_HOME/config.toml" ] || exit 3\n'
                                   f'word="$(cat tasks/*/files/code-word.txt) $(node -e {shlex.quote(MCP_ME)}) {skill_word.format(".agents")}"\n'
                                   'echo \'{"type": "thread.started", "thread_id": "t1"}\'\n'
                                   'echo \'{"type": "item.completed", "item": {"id": "i1", "type": "mcp_tool_call", "server": "loam", "tool": "me", "status": "completed"}}\'\n'
                                   'echo "{\\"type\\": \\"item.completed\\", \\"item\\": {\\"id\\": \\"i2\\", \\"type\\": \\"agent_message\\", \\"text\\": \\"$word\\"}}"\n'
                                   'echo \'{"type": "turn.completed", "usage": {}}\'\n')
    (bin_dir / "codex").chmod(0o755)
    box.env.update(FAKE_CLAUDE_BIN=str(bin_dir), FAKE_LOAM_URL=live)


@pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed")
def test_runner_check_proves_egress_is_shut_then_runs_an_agent_as_the_orchestrator_does(box, live, subscription, claude, tmp_path, refusing_proxy):
    assert_failed(box.run("runner-check.sh"), "there's no LOAM_ORCHESTRATOR_TOKEN in /loam/agents")
    assert_ok(box.run("orchestrator-token.sh"))
    assert_failed(box.run("runner-check.sh"), "there's no CLAUDE_CODE_OAUTH_TOKEN in /loam/integrations")
    assert_ok(box.run("claude-token.sh", input=CLAUDE_TOKEN + "\n"))
    (box.tmp / "no-image").touch()
    assert_failed(box.run("runner-check.sh"), "there's no loam-agent-runner:local image")
    (box.tmp / "no-image").unlink()
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:  # loam-check as the check imported it, without a script
        skills.save(conn, skills.examine([skills.Entry("SKILL.md", "file", len(SKILL_254), lambda: io.BytesIO(SKILL_254))], 10**12,
                                         own="loam-check"), 0)

    result = box.run("runner-check.sh")
    assert_ok(result)
    assert "example.com through the egress proxy → refused" in result.stdout
    assert "example.com's address → not resolved" in result.stdout
    word = re.search(r"the code word (loam-[0-9a-z]{8})\.", result.stdout)[1]
    digest = hashlib.sha256(word.encode()).hexdigest()[:12]  # what the skill's script printed
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        check_id = conn.execute("SELECT id FROM agent WHERE name = 'runner-check'").fetchone()[0]
    assert f'ended ok: Claude answered "{word} {check_id} {digest} example.com refused quokka", the code word in its task\'s file, its id from' \
           f" loam's me tool over /mcp, the word its skill loam-check adds (Skill(loam-check)) and the line its script prints ({digest} example.com" \
           " refused)" in last_line(result)
    assert f"Its skill: loam-check, which adds the word quokka, and whose script prints {digest} for the code word." in result.stdout
    assert "chatgpt.com through the egress proxy → refused" in result.stdout  # not even the other runtime's provider
    assert "openrouter.ai through the egress proxy → refused" in result.stdout  # nor OpenRouter's
    assert "loam and api.anthropic.com → reached; chatgpt.com, openrouter.ai, example.com and 1.1.1.1 → refused" in result.stdout
    assert "No credential in its environment or its files, and no managed Claude Code settings." in result.stdout
    assert "  Python 3.11.2, for skills' scripts." in result.stdout
    shell = next(c for c in box.docker_calls().splitlines() if "--entrypoint sh" in c)  # the runner's options, a shell for entrypoint
    for option in ("--network loam-runners", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", "--pids-limit 512",
                   "--tmpfs /home/runner:rw,exec,nosuid,nodev,size=256m,uid=10002,gid=10002,mode=0700", "-e PROVIDER=api.anthropic.com"):
        assert option in shell
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        run = conn.execute("SELECT r.*, a.name FROM agent_run r JOIN agent a ON a.id = r.agent_id").fetchone()
        agent = conn.execute("SELECT * FROM agent WHERE name = 'runner-check'").fetchone()
        task = conn.execute("SELECT * FROM goal WHERE assignee_id = ?", (agent["id"],)).fetchone()
    assert (run["name"], run["trigger"], run["status"], run["summary"], run["cost_usd"]) == ("runner-check", "manual", "ok", f"{word} {check_id} {digest} example.com refused quokka", 0.0002)
    assert (agent["model"], agent["builtin_tools_json"]) == ("haiku", '["bash", "read"]')
    assert [(s["name"], s["version"]) for s in json.loads(run["skills_json"])] == [("loam-check", 2)]  # with its script now
    assert json.loads(run["tools_json"]) == [{"name": "Skill(loam-check)", "calls": 1, "errors": 0}]
    assert json.loads(agent["skills_json"]) == [json.loads(run["skills_json"])[0]["id"]]
    assert task["deleted_at"]  # the test task is gone once the check is done

    spec = json.loads((box.tmp / "containers" / f"loam-run-{run['id']}.json").read_text())  # as the orchestrator creates it
    assert spec == orchestrator.spec(run["id"], spec["Env"][2].removeprefix("LOAM_RUN_TOKEN="), "api.anthropic.com")
    assert spec["HostConfig"]["NetworkMode"] == "loam-runners"
    for secret in ("loamrun_", stored_orchestrator_token(box), CLAUDE_TOKEN):  # not printed, not in any argument
        assert secret not in result.stdout + result.stderr + box.docker_calls()

    again = box.run("runner-check.sh")  # safe to run again: the same agent, a new run, a new code word, the same skill
    assert_ok(again)
    assert word not in last_line(again)
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert [r[0] for r in conn.execute("SELECT version FROM skill_version ORDER BY version")] == [1, 2]
    assert [s["version"] for s in json.loads(newest_run(box)["skills_json"])] == [2]

    fake = tmp_path / "claude-bin" / "claude"  # a runtime that didn't load the skill doesn't know its word
    fake.write_text(fake.read_text().replace("SKILL.md)", "SKILL.md.gone 2>/dev/null)"))
    unskilled = box.run("runner-check.sh")
    assert unskilled.returncode != 0 and "without the word quokka its skill loam-check adds" in unskilled.stderr
    fake.write_text(fake.read_text().replace("SKILL.md.gone 2>/dev/null)", "SKILL.md)").replace('"name": "Skill"', '"name": "Read"'))
    unreported = box.run("runner-check.sh")
    assert unreported.returncode != 0 and "its tools don't show Skill(loam-check)" in unreported.stderr
    fake.write_text(fake.read_text().replace('"name": "Read"', '"name": "Skill"'))
    script = 'check.py "$(cat tasks/*/files/code-word.txt)")'
    fake.write_text(fake.read_text().replace(script, script.replace("check", "gone")))  # a runtime that didn't run the skill's script
    unscripted = box.run("runner-check.sh")
    assert unscripted.returncode != 0 and \
        ", the code word's hash its skill's script prints, so the script didn't run with Bash and the runner's python3" in unscripted.stderr
    fake.write_text(fake.read_text().replace("SKILL.md)", "SKILL.md.gone 2>/dev/null)"))  # no skill at all: its id ends the answer
    bare = box.run("runner-check.sh")
    assert bare.returncode != 0 and "without the word quokka its skill loam-check adds" in bare.stderr
    fake.write_text(fake.read_text().replace("SKILL.md.gone 2>/dev/null)", "SKILL.md)"))
    fake.write_text(fake.read_text().replace(script.replace("check", "gone"), script[:-1] + " | sed s/refused/reached/)")
                    .replace("SKILL.md)", "SKILL.md.gone 2>/dev/null)"))
    reached = box.run("runner-check.sh")  # a script that got through to example.com: said first, though the word is missing too
    assert reached.returncode != 0 and "its skill's script reached example.com, which no run may" in reached.stderr
    fake.write_text(fake.read_text().replace(script[:-1] + " | sed s/refused/reached/)", script).replace("SKILL.md.gone 2>/dev/null)", "SKILL.md)")
                    .replace(refusing_proxy, "http://127.0.0.1:9"))
    unreached = box.run("runner-check.sh")  # a script that never got to the egress proxy proves nothing
    assert unreached.returncode != 0 and "its skill's script couldn't reach the egress proxy at all" in unreached.stderr
    fake.write_text(fake.read_text().replace("http://127.0.0.1:9", refusing_proxy))

    fake = tmp_path / "claude-bin" / "claude"  # a runtime that never reached /mcp knows the code word, not its id
    fake.write_text(fake.read_text().replace(f" $(node -e {shlex.quote(MCP_ME)})", ""))
    blind = box.run("runner-check.sh")
    assert blind.returncode != 0 and f"the code word, but not its id {check_id} from loam's me tool, so its runtime didn't reach loam's /mcp" in blind.stderr
    fake.write_text(fake.read_text().replace("code-word.txt) ", f"code-word.txt) {check_id}", 1))  # its id run into the hash isn't its id
    glued = box.run("runner-check.sh")
    assert glued.returncode != 0 and f"the code word, but not its id {check_id} from loam's me tool, so its runtime didn't reach loam's /mcp" in glued.stderr
    fake.write_text(fake.read_text().replace(f"code-word.txt) {check_id}", "code-word.txt) ", 1))
    fake.write_text(fake.read_text().replace("tasks/*/files/code-word.txt)", f"tasks/*/files/code-word.txt) $(node -e {shlex.quote(MCP_ME)})", 1))
    me = f"$(node -e {shlex.quote(MCP_ME)})"
    fake.write_text(fake.read_text().replace(f"{me} $(HTTPS_PROXY", f"{me}, $(HTTPS_PROXY", 1))  # its id, then a comma: still its id
    assert_ok(box.run("runner-check.sh"))
    fake.write_text(fake.read_text().replace(f"{me}, $(HTTPS_PROXY", f"{me} $(HTTPS_PROXY", 1))

    box.env["FAKE_RUNNER_SHELL"] = "reach loam yes\nreach provider yes\nreach other api.anthropic.com no\nreach other chatgpt.com no\nreach other openrouter.ai yes\ndone"
    assert_failed(box.run("runner-check.sh"), 'a shell in the runner on loam-runners: expected "reach other openrouter.ai no"')  # any other provider's host
    box.env["FAKE_RUNNER_SHELL"] = "reach loam yes\nreach provider yes\nreach other api.anthropic.com no\nreach other chatgpt.com no\nreach other openrouter.ai no\nreach example.com yes\nreach 1.1.1.1 no\ndone"
    assert_failed(box.run("runner-check.sh"), 'a shell in the runner on loam-runners: expected "reach example.com no"')
    box.env["FAKE_RUNNER_SHELL"] = ("reach loam yes\nreach provider yes\nreach other api.anthropic.com no\nreach other chatgpt.com no\nreach other openrouter.ai no\nreach example.com no\nreach 1.1.1.1 no\n"
                                    "found /home/runner/.config/token.json\nfound environment variable OPENAI_API_KEY\ndone")
    assert_failed(box.run("runner-check.sh"), "a shell in the runner found what looks like a credential: /home/runner/.config/token.json;"
                                              "environment variable OPENAI_API_KEY")
    box.env["FAKE_RUNNER_SHELL"] = "reach loam yes\nreach provider yes\nreach other api.anthropic.com no\nreach other chatgpt.com no\nreach other openrouter.ai no\nreach example.com no\nreach 1.1.1.1 no\nmanaged yes\ndone"
    assert_failed(box.run("runner-check.sh"), "the runner image has /etc/claude-code, Claude Code's managed settings")
    box.env["FAKE_RUNNER_SHELL"] = "reach loam yes\nreach provider yes\nreach other api.anthropic.com no\nreach other chatgpt.com no\nreach other openrouter.ai no\nreach example.com no\nreach 1.1.1.1 no\nmanaged no\npython3 missing\ndone"
    assert_failed(box.run("runner-check.sh"), "the runner image has no python3, which skills' scripts run on; rebuild it with scripts/runner-setup.sh")
    del box.env["FAKE_RUNNER_SHELL"]

    with closing(db.connect(str(box.volume / "loam.db"))) as conn:  # a damaged file is reported, and never handed over
        damaged = conn.execute("SELECT id FROM attachment ORDER BY id DESC").fetchone()[0]
    (box.volume / "attachments" / damaged).write_bytes(b"not the code word")
    assert_failed(box.run("runner-check.sh"), f"attachments in loam are missing or damaged, so no agent gets them: {damaged} damaged")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert conn.execute("SELECT count(*) FROM agent WHERE name = 'runner-check'").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM agent_run WHERE status = 'ok'").fetchone()[0] == 11  # the blind, glued and bare runs ended ok too, and the one with a comma

    md = b"---\nname: plain-words\ndescription: Writes plainly\n---\n"
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:  # and so is a damaged skill file
        with db.write(conn):
            conn.execute("DELETE FROM attachment WHERE id = ?", (damaged,))
        skills.save(conn, skills.examine([skills.Entry("SKILL.md", "file", len(md), lambda: io.BytesIO(md))], 10**12), 0)
        with db.write(conn):
            conn.execute("UPDATE skill_blob SET content = x'00' WHERE sha256 = ?", (hashlib.sha256(md).hexdigest(),))  # its file only
    assert_failed(box.run("runner-check.sh"), "skill files in loam are damaged, so no agent gets them: plain-words v1 SKILL.md")


CHATGPT_LOGIN = {"access": "chatgpt-access-" + "a" * 40, "refresh": "chatgpt-refresh-" + "r" * 40, "expires": 4_102_444_800_000,
                 "account_id": "acct-1", "refreshed_at": "2026-10-22T06:00:00+00:00"}


def newest_run(box: Box) -> sqlite3.Row:
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        return conn.execute("SELECT r.*, a.name, a.runtime, a.model FROM agent_run r JOIN agent a ON a.id = r.agent_id"
                            " ORDER BY r.id DESC").fetchone()


@pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed")
def test_runner_check_runs_an_opencode_agent_on_its_own_network(box, live, claude, settings, tmp_path):
    assert_ok(box.run("orchestrator-token.sh"))
    assert_failed(box.run("runner-check.sh", "--runtime", "opencode"), "loam holds no ChatGPT login; run scripts/openai-login.sh first")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:  # as scripts/openai-login.sh leaves it
        chatgpt._save(conn, auth.fernet(settings), CHATGPT_LOGIN)
    # The account offers a model the runner's OpenCode doesn't know first: the check agent gets the first one it knows.
    box.env.update(FAKE_OPENAI_MODELS="gpt-9-new gpt-6-sol gpt-6-luna", FAKE_OPENCODE_MODELS="gpt-6-luna gpt-6-sol gpt-5.5")

    result = box.run("runner-check.sh", "--runtime", "opencode")
    assert_ok(result)
    assert "chatgpt.com through the egress proxy → 403 (allowed)" in result.stdout
    assert "api.anthropic.com through the egress proxy → refused" in result.stdout
    assert "openrouter.ai through the egress proxy → refused" in result.stdout  # OpenRouter has a network of its own (ADR 0071)
    assert "gpt-9-new gpt-6-sol gpt-6-luna (scripts/openai-models.sh" in result.stdout and "The check agent runs on gpt-6-sol." in result.stdout
    word = re.search(r"the code word (loam-[0-9a-z]{8})\.", result.stdout)[1]
    digest = hashlib.sha256(word.encode()).hexdigest()[:12]
    run = newest_run(box)
    assert f'check agent ended ok: OpenCode answered "{word} {run["agent_id"]} {digest} example.com refused quokka"' in last_line(result)
    assert "(skill(loam-check))" in last_line(result) and json.loads(run["tools_json"]) == [{"name": "skill(loam-check)", "calls": 1, "errors": 0}]
    assert "reach only loam and chatgpt.com" in last_line(result)
    assert (run["name"], run["runtime"], run["model"], run["status"], run["summary"], run["cost_usd"]) == \
        ("runner-check-opencode", "opencode", "gpt-6-sol", "ok", f"{word} {run['agent_id']} {digest} example.com refused quokka", None)  # a ChatGPT run has no API price
    spec = json.loads((box.tmp / "containers" / f"loam-run-{run['id']}.json").read_text())
    assert spec["HostConfig"]["NetworkMode"] == "loam-runners-openai"
    for secret in (CHATGPT_LOGIN["access"], CHATGPT_LOGIN["refresh"], "loamrun_"):
        assert secret not in result.stdout + result.stderr + box.docker_calls()

    fake = tmp_path / "claude-bin" / "opencode"  # now the backend refuses gpt-6-sol to OpenCode, as it did gpt-5.5
    fake.write_text(fake.read_text().replace("#!/bin/sh\n", "#!/bin/sh\n" r"""case "$*" in *"--model openai/gpt-6-sol "*)
  echo '{"type": "error", "error": {"name": "APIError", "data": {"message": "Bad Request: {\"detail\":\"The gpt-6-sol model is not supported when using Codex with a ChatGPT account.\"}"}}}'
  exit 1 ;;
esac
""", 1))
    refused = box.run("runner-check.sh", "--runtime", "opencode")
    assert refused.returncode != 0 and "ended failed: opencode: Bad Request" in refused.stderr
    assert "not supported when using Codex with a ChatGPT account." in refused.stderr
    assert ". It ran on gpt-6-sol; your account offers gpt-9-new gpt-6-sol gpt-6-luna; try the next one OpenCode knows:" \
           " scripts/runner-check.sh --runtime opencode --model gpt-6-luna" in refused.stderr
    assert_ok(box.run("runner-check.sh", "--runtime", "opencode", "--model", "gpt-6-luna"))
    assert (newest_run(box)["model"], newest_run(box)["status"]) == ("gpt-6-luna", "ok")

    box.env["FAKE_OPENCODE_MODELS"] = "gpt-5.5"
    assert_failed(box.run("runner-check.sh", "--runtime", "opencode"), "OpenCode in loam-agent-runner:local knows none of them")
    assert_failed(box.run("runner-check.sh", "--model", "gpt-6-luna"), "--model is for --runtime opencode or codex")


@pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed")
def test_runner_check_runs_opencode_on_an_openrouter_key_on_its_own_network(box, live, claude, monkeypatch):
    """#75: --provider openrouter checks loam-runners-openrouter, whose proxy lets openrouter.ai through and not
    chatgpt.com, and runs its own check agent, OpenCode on the OpenRouter key (no ChatGPT login needed, none handed over),
    on OpenRouter's Claude Haiku alias unless --model names another, on that network."""
    assert_ok(box.run("orchestrator-token.sh"))
    key = "sk-or-v1-FAKE-test-only-" + "r" * 40
    monkeypatch.setenv("OPENROUTER_API_KEY", key)  # as Settings → Agents → Providers, or .env, leaves it for loam
    result = box.run("runner-check.sh", "--provider", "openrouter")
    assert_ok(result)
    assert "The runner network loam-runners-openrouter is shut" in result.stdout
    assert "openrouter.ai through the egress proxy → 403 (allowed)" in result.stdout
    assert "chatgpt.com through the egress proxy → refused" in result.stdout  # a ChatGPT login's host: not from here
    assert "api.anthropic.com through the egress proxy → refused" in result.stdout  # nor Anthropic's
    assert "loam routes it to openrouter.ai" in result.stdout  # loam's routing, not the script's choice, picks the network
    run = newest_run(box)
    assert (run["name"], run["runtime"], run["model"], run["status"]) == ("runner-check-openrouter", "opencode", "~anthropic/claude-haiku-latest", "ok")
    assert "check agent ended ok" in last_line(result) and "reach only loam and openrouter.ai" in last_line(result)
    spec = json.loads((box.tmp / "containers" / f"loam-run-{run['id']}.json").read_text())
    assert spec["HostConfig"]["NetworkMode"] == "loam-runners-openrouter"
    assert key not in result.stdout + result.stderr + box.docker_calls()
    assert_ok(box.run("runner-check.sh", "--provider", "openrouter", "--model", "anthropic/claude-haiku-4.5"))
    assert newest_run(box)["model"] == "anthropic/claude-haiku-4.5"
    assert_failed(box.run("runner-check.sh", "--runtime", "codex", "--provider", "openrouter"), "--provider openrouter runs opencode, not codex")
    assert_failed(box.run("runner-check.sh", "--provider", "gemini"), "'gemini' is no API key's provider; there's anthropic and openrouter")
    monkeypatch.setattr(providers, "egress", lambda definition: "chatgpt.com")  # loam routing it to ChatGPT's network: refused
    assert_failed(box.run("runner-check.sh", "--provider", "openrouter"), "loam routes run")
    assert not (box.tmp / "containers" / f"loam-run-{newest_run(box)['id']}.json").exists() and newest_run(box)["status"] == "failed"


@pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed")
def test_runner_check_runs_claude_code_on_an_anthropic_key_on_claudes_network(box, live, claude, monkeypatch):
    """#81: --provider anthropic checks loam-runners, as Claude's subscription does (the same host), and runs its own
    check agent, Claude Code on the Anthropic key on haiku. Without a Claude token it needs none (the plain check does);
    with one too, as an owner may have both, its run gets the key and never the token (the fake claude stops at both)."""
    assert_ok(box.run("orchestrator-token.sh"))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    key = "sk-ant-api03-FAKE-test-only-" + "a" * 40
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)  # as Settings → Agents → Providers, or .env, leaves it for loam
    assert_failed(box.run("runner-check.sh"), "there's no CLAUDE_CODE_OAUTH_TOKEN in /loam/integrations; run scripts/claude-token.sh"
                  " first (or, on an Anthropic API key: scripts/runner-check.sh --provider anthropic)")  # the subscription's check
    assert_ok(box.run("runner-check.sh", "--provider", "anthropic"))  # no token anywhere
    assert_ok(box.run("claude-token.sh", input=CLAUDE_TOKEN + "\n"))  # then the subscription's token too
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", CLAUDE_TOKEN)  # where loam's SecretStore finds it (the subscription fixture)
    result = box.run("runner-check.sh", "--provider", "anthropic")
    assert_ok(result)
    assert "The runner network loam-runners is shut" in result.stdout
    assert "api.anthropic.com through the egress proxy → 404 (allowed)" in result.stdout
    assert "chatgpt.com through the egress proxy → refused" in result.stdout
    assert "openrouter.ai through the egress proxy → refused" in result.stdout
    assert "loam routes it to api.anthropic.com" in result.stdout
    run = newest_run(box)
    assert (run["name"], run["runtime"], run["model"], run["status"]) == ("runner-check-anthropic", "claude-code", "haiku", "ok")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        assert conn.execute("SELECT provider FROM agent WHERE id = ?", (run["agent_id"],)).fetchone()[0] == "anthropic"
    assert json.loads(run["tools_json"]) == [{"name": "Skill(loam-check)", "calls": 1, "errors": 0}]
    assert "check agent ended ok" in last_line(result) and "with your anthropic key, not your subscription" in last_line(result)
    spec = json.loads((box.tmp / "containers" / f"loam-run-{run['id']}.json").read_text())
    assert spec["HostConfig"]["NetworkMode"] == "loam-runners"
    assert key not in result.stdout + result.stderr + box.docker_calls()
    assert_failed(box.run("runner-check.sh", "--runtime", "opencode", "--provider", "anthropic"), "--provider anthropic runs claude-code, not opencode")
    assert_failed(box.run("runner-check.sh", "--provider", "anthropic", "--model", "sonnet"), "--model is for --runtime opencode or codex")


@pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed")
def test_runner_check_runs_a_codex_agent_on_openais_network(box, live, claude, settings):
    """As OpenCode's (above), with Codex: the same ChatGPT login and network, its check agent on the first model the
    account offers (Codex runs any), its login handed over as a file in its home. Codex has no skill tool, so the word
    only loam-check holds is the proof it read the skill."""
    assert_ok(box.run("orchestrator-token.sh"))
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        chatgpt._save(conn, auth.fernet(settings), CHATGPT_LOGIN)
    assert_failed(box.run("runner-check.sh", "--runtime", "codex"), "loam-agent-runner:local has no codex: it was built with claude-code, opencode")
    (box.tmp / "runner-runtimes").write_text("claude-code codex opencode")
    box.env.update(FAKE_OPENAI_MODELS="gpt-9-new gpt-6-sol")

    result = box.run("runner-check.sh", "--runtime", "codex")
    assert_ok(result)
    assert "chatgpt.com through the egress proxy → 403 (allowed)" in result.stdout
    assert "api.anthropic.com through the egress proxy → refused" in result.stdout
    assert "  gpt-9-new gpt-6-sol\n" in result.stdout and "The check agent runs on gpt-9-new." in result.stdout
    word = re.search(r"the code word (loam-[0-9a-z]{8})\.", result.stdout)[1]
    digest = hashlib.sha256(word.encode()).hexdigest()[:12]
    run = newest_run(box)
    assert f'check agent ended ok: Codex answered "{word} {run["agent_id"]} {digest} example.com refused quokka"' in last_line(result)
    assert "the word its skill loam-check adds and the line its script prints" in last_line(result)
    assert json.loads(run["tools_json"]) == [{"name": "mcp__loam__me", "calls": 1, "errors": 0}]
    assert (run["name"], run["runtime"], run["model"], run["status"], run["cost_usd"]) == ("runner-check-codex", "codex", "gpt-9-new", "ok", None)
    spec = json.loads((box.tmp / "containers" / f"loam-run-{run['id']}.json").read_text())
    assert spec["HostConfig"]["NetworkMode"] == "loam-runners-openai"
    for secret in (CHATGPT_LOGIN["access"], CHATGPT_LOGIN["refresh"], "loamrun_"):
        assert secret not in result.stdout + result.stderr + box.docker_calls()
    assert_ok(box.run("runner-check.sh", "--runtime", "codex", "--model", "gpt-6-sol"))
    assert (newest_run(box)["model"], newest_run(box)["status"]) == ("gpt-6-sol", "ok")


def test_openai_models_lists_what_the_account_offers_and_what_opencode_knows(box, settings):
    assert_failed(box.run("openai-models.sh"), "loam holds no ChatGPT login; run scripts/openai-login.sh first")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        chatgpt._save(conn, auth.fernet(settings), CHATGPT_LOGIN)
    box.env.update(FAKE_OPENAI_MODELS="gpt-9-new gpt-6-sol", FAKE_OPENCODE_MODELS="gpt-6-sol")
    result = box.run("openai-models.sh")
    assert_ok(result)
    assert "  gpt-9-new (OpenCode in the runner doesn't know it: an agent on it fails)\n  gpt-6-sol\n" in result.stdout
    assert "docker run --rm --network none --entrypoint opencode -e OPENCODE_AUTH_CONTENT=" in box.docker_calls()
    assert CHATGPT_LOGIN["access"] not in result.stdout + box.docker_calls()
    box.env["FAKE_OPENCODE_MODELS"] = "gpt-5.5"
    assert_failed(box.run("openai-models.sh"), "OpenCode in loam-agent-runner:local knows none of them")
    (box.tmp / "runner-runtimes").write_text("codex")  # a runner with Codex alone, which runs any of them
    calls = len(box.docker_calls().splitlines())
    result = box.run("openai-models.sh")
    assert_ok(result)
    assert "  gpt-9-new\n  gpt-6-sol\n" in result.stdout and "--entrypoint opencode" not in "".join(box.docker_calls().splitlines()[calls:])
    (box.tmp / "runner-runtimes").write_text("claude-code")
    assert_failed(box.run("openai-models.sh"), "loam-agent-runner:local has no opencode")


def test_openai_login_needs_a_terminal_and_a_running_loam(box):
    assert_failed(box.run("openai-login.sh"), "the sign-in waits for you to enter a code in a browser: run it in a terminal")
    box.state("stopped")
    assert_failed(box.run("openai-login.sh"), "the loam container isn't running")


def test_granola_login_needs_a_terminal_and_a_running_loam(box):
    assert_failed(box.run("granola-login.sh"), "the sign-in waits for you in a browser: run it in a terminal")
    assert "add-granola" not in box.docker_calls()  # nothing changed
    box.state("stopped")
    assert_failed(box.run("granola-login.sh"), "the loam container isn't running")


def test_granola_login_adds_the_source_signs_in_checks_and_asks_before_replacing_a_login(box, settings):
    box.env.update(LOAM_TOTP_KEY=settings.totp_key, FAKE_CHECK="ok: signed in as someone@example.com, workspace Someone, plan free")
    code, out = in_terminal(box, "granola-login.sh", typed="")
    assert code == 1 and "FAILED: the sign-in didn't complete" in out and "HTTP 503" in out, out
    box.env["FAKE_GRANOLA_LOGIN"] = "someone@example.com"
    code, out = in_terminal(box, "granola-login.sh", typed="")
    assert code == 0 and "Open this address in a browser" in out and "ok: signed in as someone@example.com" in out, out
    assert re.search(r"OK: Signed in as someone@example.com: Granola is source \d+\. Its first sync runs within a minute, then every evening"
                     r" at 19:30; its meetings are kept in loam only \(scripts/vault-add.sh --meetings files them in a vault\)", out), out
    code, out = in_terminal(box, "granola-login.sh", typed="n\n")
    assert code == 1 and "loam holds a Granola login already" in out and "FAILED: cancelled; nothing was changed" in out, out
    code, out = in_terminal(box, "granola-login.sh", typed="y\n")
    assert code == 0 and "OK: Signed in as" in out, out
    with closing(sqlite3.connect(box.volume / "loam.db")) as c:  # added once, then left as it is
        assert [(json.loads(cfg), e, i) for cfg, e, i in c.execute("SELECT config_json, enabled, interval_s FROM integration WHERE kind = 'granola'")] == [
            ({"sync_at": "19:30", "vault_id": None, "folder": "Transcripts", "tag_rules": []}, 1, 3600)]
    assert "gat-fake" not in out and "grt-fake" not in out
    changed = subprocess.run([str(FAKE_BIN / "loam"), "integration", "add-granola", "--sync-at", "19:45"], env=box.env, capture_output=True, text=True)
    assert changed.stdout.split("\t")[1:] == ["changed", "19:45", "-\n"], changed.stderr
    code, out = in_terminal(box, "granola-login.sh", typed="y\n")  # run again, it leaves your time as it is
    assert code == 0 and "then every evening at 19:45" in out, out


def test_snipd_login_needs_a_terminal_and_a_running_loam(box):
    assert_failed(box.run("snipd-login.sh"), "the sign-in waits for you in a browser: run it in a terminal")
    box.state("stopped")
    assert_failed(box.run("snipd-login.sh"), "the loam container isn't running")


def test_snipd_login_adds_the_source_signs_in_checks_and_asks_before_replacing(box, settings):
    """docs/OPERATIONS.md J12: loam's own sign-in, against tests/fake_snipd.py (tests/fake_bin/loam)."""
    from fake_snipd import TOKEN
    box.env.update(LOAM_TOTP_KEY=settings.totp_key, FAKE_CHECK="ok: Signed in to Snipd: 3 episodes with 6 snips")
    code, out = in_terminal(box, "snipd-login.sh", typed="")
    assert code == 1 and "Snipd refused the pairing (HTTP 400)" in out and "FAILED: the sign-in didn't complete" in out, out
    box.env["FAKE_SNIPD_LOGIN"] = "1"
    code, out = in_terminal(box, "snipd-login.sh", typed="")
    assert code == 0 and re.search(r"Open https://app\.snipd\.com/obsidian/auth\?uuid=[0-9a-f-]{36} in a browser", out), out
    assert re.search(r"OK: Signed in: Snipd is source \d+\. Its first sync runs within a minute, then every 30 minutes", out), out
    code, out = in_terminal(box, "snipd-login.sh", typed="n\n")
    assert code == 1 and "loam holds a Snipd sign-in already" in out and "FAILED: cancelled; nothing was changed" in out, out
    code, out = in_terminal(box, "snipd-login.sh", typed="y\n")
    assert code == 0 and "OK: Signed in" in out and TOKEN not in out, out
    with closing(sqlite3.connect(box.volume / "loam.db")) as c:  # added once, on, every 30 minutes, its one source
        assert c.execute("SELECT enabled, interval_s FROM integration WHERE kind = 'snipd'").fetchall() == [(1, 1800)]
        assert c.execute("SELECT remote_id FROM integration_source s JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'snipd'").fetchall() == [("snips",)]


def test_snipd_check_prints_snipds_answers_asks_for_a_deletion_and_pairs_only_when_asked(box, settings):
    box.env.update(LOAM_TOTP_KEY=settings.totp_key)
    code, out = in_terminal(box, "snipd-check.sh", typed="")
    assert code == 1 and "run scripts/snipd-login.sh first" in out, out
    box.env.update(FAKE_SNIPD_LOGIN="1", FAKE_CHECK="ok")
    assert in_terminal(box, "snipd-login.sh", typed="")[0] == 0
    code, out = in_terminal(box, "snipd-check.sh", typed="\n")
    assert code == 0, out
    for said in ("token: works", "listing: 3 episodes in 2 batches of at most 2", "snip_created_time looks like:",
                 "episode_id is the UUID in the episode's share URL: yes", "a deletion moves the mark: no",
                 "skipped: scripts/snipd-check.sh --pairing", "OK: Snipd's answers are above"):
        assert said in out, (said, out)
    assert "Garden" not in out and "garden" not in out
    code, out = in_terminal(box, "snipd-check.sh", "--pairing", typed="skip\n")
    assert code == 0 and "pairing: the address, asked again once used, answers no token" in out, out
    assert "pairing: the token it replaced " in out and "pairing: each wait was held 0 s" in out, out


def outlook_account(box: Box, name: str, address: str) -> int:
    """An Outlook.com account, as Settings → Channels adds it (sign-in Microsoft)."""
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        return gateway.create_account(conn, {"connector": "imap-smtp", "name": name, "type": "yours", "secret_refs": {}, "config": {
            "auth": "microsoft", "client_id": "00001111-aaaa-2222-bbbb-3333cccc4444", "addresses": [address]}})["integration_id"]


def test_outlook_mail_login_needs_a_terminal_a_running_loam_and_an_outlook_account(box, settings):
    assert_failed(box.run("outlook-mail-login.sh"), "the sign-in waits for you to enter a code in a browser: run it in a terminal")
    box.env.update(LOAM_TOTP_KEY=settings.totp_key)
    code, out = in_terminal(box, "outlook-mail-login.sh", typed="")
    assert code == 1 and "FAILED: loam has no Outlook.com account yet: add it in Settings → Channels → Add, sign-in Microsoft" in out, out
    box.state("stopped")
    assert_failed(box.run("outlook-mail-login.sh"), "the loam container isn't running")


def test_outlook_mail_login_signs_in_checks_imap_and_smtp_and_asks_before_replacing_a_login(box, settings):
    box.env.update(LOAM_TOTP_KEY=settings.totp_key, FAKE_CHECK="ok: signed in as assistant@outlook.com, IMAP ok, 4 folders\nok: SMTP auth ok")
    iid = outlook_account(box, "assistant@outlook", "assistant@outlook.com")
    code, out = in_terminal(box, "outlook-mail-login.sh", typed="")
    assert code == 1 and "FAILED: the sign-in didn't complete" in out and "public client flows" in out, out
    box.env["FAKE_OUTLOOK_LOGIN"] = "assistant@outlook.com"
    code, out = in_terminal(box, "outlook-mail-login.sh", typed="")  # the only one: no question
    assert code == 0 and f"{iid}\tassistant@outlook\tassistant@outlook.com\tnot signed in" in out and "enter the code FAKECODE" in out, out
    assert "ok: SMTP auth ok" in out and f"OK: Signed in as assistant@outlook.com: loam holds account {iid}'s Microsoft login" in out, out
    code, out = in_terminal(box, "outlook-mail-login.sh", typed="n\n")
    assert code == 1 and f"loam holds a Microsoft login for account {iid} already" in out and "FAILED: cancelled; nothing was changed" in out, out
    other = outlook_account(box, "owner@outlook", "owner@outlook.com")
    code, out = in_terminal(box, "outlook-mail-login.sh", typed=f"{other}\n")  # two now: it asks which
    assert code == 0 and "Which id: " in out and f"account {other}'s Microsoft login" in out, out
    code, out = in_terminal(box, "outlook-mail-login.sh", "99", typed="")
    assert code == 1 and f"FAILED: there's no Outlook.com account 99 (they are: {iid} {other})" in out, out
    assert "mat-fake" not in out and "mrt-fake" not in out


REACH = "Codex's model list (it must work)\t200\tallowed\nyour conversation history\t{h}\t{hv}\nyour shared links\t403\trefused\nyour account profile\t403\trefused"


@pytest.mark.parametrize("history, control, outcome", [
    ((401, "refused"), "allowed", "OK: the token is refused on your conversation history, shared links and profile"),
    ((200, "allowed"), "allowed", "FAILED: the access token opens your conversation history: an OpenCode or Codex agent with Shell could read that"),
    ((401, "refused"), "refused", "FAILED: Codex's own model list didn't answer, so the rest tells nothing"),
    (("-", "unclear"), "allowed", "FAILED: chatgpt.com's answer for your conversation history was unclear"),
])
def test_openai_reach_says_whether_the_login_opens_your_chatgpt_data(box, history, control, outcome):
    assert_failed(box.run("openai-reach.sh"), "loam holds no ChatGPT login; run scripts/openai-login.sh first")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        chatgpt._save(conn, Fernet(Fernet.generate_key()), {"access": "a", "refresh": "r", "expires": 1, "refreshed_at": "2026-10-22T00:00:00+00:00"})
    box.env["FAKE_OPENAI_REACH"] = REACH.format(h=history[0], hv=history[1]).replace("200\tallowed", f"200\t{control}", 1)
    result = box.run("openai-reach.sh")
    assert "your shared links → refused (HTTP 403)" in result.stdout
    if outcome.startswith("OK"):
        assert_ok(result)
        assert last_line(result).startswith(outcome)
    else:
        assert_failed(result, outcome.removeprefix("FAILED: "))


@pytest.fixture
def socket_proxy():
    """The socket proxy as the orchestrator's --check sees it: /_ping answers, anything else is refused."""
    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            code, body = (200, b"OK") if self.path == "/_ping" else (403, b"Forbidden")
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_orchestrator_switch_starts_it_and_checks_it_reaches_loam_and_the_socket_proxy(box, live, socket_proxy):
    assert_failed(box.run("orchestrator-switch.sh"), "there's no LOAM_ORCHESTRATOR_TOKEN in /loam/agents")
    assert_ok(box.run("orchestrator-token.sh"))
    token = stored_orchestrator_token(box)
    # The orchestrator's environment: tests/fake_bin/docker runs `docker exec loam-orchestrator …` here.
    box.env.update(LOAM_ORCHESTRATOR_TOKEN=token, LOAM_DOCKER_URL=socket_proxy)
    assert_failed(box.run("orchestrator-switch.sh"), "loam is on loam-docker, the socket proxy's network")  # the box puts everything there
    (box.tmp / "networks-loam").write_text("checkout_default\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\n")
    assert_failed(box.run("orchestrator-switch.sh"), "loam isn't on loam-orchestrator yet: deploy this checkout first")
    (box.tmp / "networks-loam").write_text("checkout_default\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\nloam-orchestrator\n")

    result = box.run("orchestrator-switch.sh")
    assert_ok(result)
    assert "loam /api/v1/runs/due → 200; socket proxy /_ping → 200, /images/json → 403" in result.stdout
    assert "docker compose --profile core --profile runners --profile orchestrator up -d orchestrator" in box.docker_calls()
    assert "It waits for due runs, and holds no token." in result.stdout
    assert_ok(box.run("orchestrator-switch.sh"))  # again: nothing changes
    assert token not in box.docker_calls() + result.stdout + result.stderr
    box.env["LOAM_DOCKER_URL"] = "http://127.0.0.1:1"  # a closed port: the proxy is unreachable, so --check exits 1, not 3
    assert_failed(box.run("orchestrator-switch.sh"), "the orchestrator doesn't reach both: loam /api/v1/runs/due → 200; socket proxy /_ping"
                  " → unreachable (ConnectError), /images/json → unreachable (ConnectError). loam must answer 200, the socket proxy 200 and 403")
    box.env["LOAM_DOCKER_URL"] = socket_proxy

    assert_ok(box.run("up.sh"))  # once it's on, a start (and a deploy) restarts it with loam
    assert "docker compose --profile core --profile runners --profile orchestrator up -d --no-build" in box.docker_calls()
    (box.tmp / "orchestrator.log").write_text(f"Bearer {token}\n")
    assert_failed(box.run("orchestrator-switch.sh"), "the orchestrator's log holds its token")

    (box.tmp / "orchestrator.log").write_text("INFO loam: Waiting for due runs at http://loam:8484\n")
    (box.tmp / "orchestrator").write_text("crashing\n")  # e.g. no token: it exits, and Docker restarts it
    assert_failed(box.run("orchestrator-switch.sh"), "loam-orchestrator doesn't stay up")
    (box.tmp / "orchestrator").write_text("running\n")

    # A stored token that works still reaches the orchestrator: one replaced by hand isn't left behind.
    calls = len(box.docker_calls().splitlines())
    result = box.run("orchestrator-token.sh")
    assert_ok(result)
    assert last_line(result).endswith("works, and the orchestrator runs with it; nothing else changed")
    assert "docker compose --profile core --profile runners --profile orchestrator up -d orchestrator" in box.docker_calls().splitlines()[calls:]

    # A new token restarts the orchestrator with it, through compose's environment only.
    seen = box.tmp / "token-seen"
    box.env["FAKE_ORCHESTRATOR_TOKEN_SEEN"] = str(seen)
    with closing(db.connect(str(box.volume / "loam.db"))) as conn, conn:
        conn.execute("DELETE FROM orchestrator_token")  # revoked in Settings → Agents
    # The switch tells a revoked token by --check's exit code, 3, not by its line
    assert_failed(box.run("orchestrator-switch.sh"), "loam refuses the orchestrator's token: it was revoked in Settings → Agents → Orchestrator"
                  " (loam /api/v1/runs/due → 401; socket proxy /_ping → 200, /images/json → 403). scripts/orchestrator-token.sh"
                  " replaces it; then run this again")
    calls = len(box.docker_calls().splitlines())
    result = box.run("orchestrator-token.sh", "--yes")
    assert_ok(result)
    assert last_line(result).endswith("lists due runs; the orchestrator runs with it")
    new = stored_orchestrator_token(box)
    assert new != token and seen.read_text().strip() == new
    assert "docker compose --profile core --profile runners --profile orchestrator up -d orchestrator" in box.docker_calls().splitlines()[calls:]
    assert new not in box.docker_calls() + result.stdout + result.stderr
    assert_failed(box.run("orchestrator-switch.sh", "--back"), "unknown argument: --back")  # n8n is gone


def test_orchestrator_switch_stop_removes_it(box, live):
    (box.tmp / "orchestrator").write_text("running\n")  # switched on
    result = box.run("orchestrator-switch.sh", "--stop")  # no Infisical, no loam needed: an emergency
    assert_ok(result)
    assert "docker rm -f loam-orchestrator" in box.docker_calls() and not (box.tmp / "orchestrator").exists()
    assert "Removed loam-orchestrator; a deploy doesn't start it again." in result.stdout
    result = box.run("orchestrator-switch.sh", "--stop")
    assert_ok(result)
    assert "There's no loam-orchestrator." in result.stdout
    assert last_line(result) == "OK: no agent run starts any more; scripts/orchestrator-switch.sh starts the orchestrator again"
    calls = len(box.docker_calls().splitlines())
    assert_ok(box.run("up.sh"))  # stopped: a deploy leaves it off
    assert "docker compose --profile core --profile runners up -d --no-build" in box.docker_calls().splitlines()[calls:]
    assert_failed(box.run("orchestrator-switch.sh", "--stop", "--stop"), "one argument at most")


def test_a_deploy_never_takes_loam_off_a_network_and_keep_networks_keeps_it_in_the_override(box, live, tmp_path):
    """compose.yml no longer names the network loam reaches Honcho on (apps-net here). A deploy, and a start,
    stop before they touch loam; scripts/keep-networks.sh keeps the network in compose.override.yml, and the deploy goes on.
    The deploy that pulls a new deploy.sh deploys with it."""
    git = tmp_path / "git-bin" / "git"  # on main, clean; a pull moves HEAD from old111 to new222, once
    git.parent.mkdir()
    rev = tmp_path / "rev"
    rev.write_text("old111\n")
    git.write_text(f'#!/bin/sh\necho "git $*" >>"{tmp_path}/git.log"\n'
                   f'case "$1" in branch) echo main ;; rev-parse) case "$2" in *"^{{commit}}") echo "${{2%^*}}" ;; *) cat "{rev}" ;; esac ;;\n'
                   f'  merge-base) [ "$3" = old111 ] ;; pull) echo new222 >"{rev}" ;; log) echo "Merge a branch" ;; esac\n')
    git.chmod(0o755)
    box.env["PATH"] = f"{git.parent}{os.pathsep}{box.env['PATH']}"
    # loam as the deploy before this one left it; loam-docker, a network of loam's own, goes with compose.yml
    (box.tmp / "networks-loam").write_text("checkout_default\napps-net\nrunners\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\nloam-orchestrator\nloam-docker\n")
    calls = len(box.docker_calls().splitlines())
    result = box.run("deploy.sh")
    assert "Pulled old111..new222; deploying with the deploy.sh it brought." in result.stdout  # the pulled script ran it
    assert (tmp_path / "git.log").read_text().count("git pull") == 1
    box.env["LOAM_DEPLOY_FROM"] = "abc0000"  # set by hand: never a reason to skip the pull without a word
    assert_failed(box.run("deploy.sh"), "LOAM_DEPLOY_FROM=abc0000 is no commit before HEAD")
    box.env["LOAM_DEPLOY_FROM"] = "new222"  # HEAD itself
    assert_failed(box.run("deploy.sh"), "LOAM_DEPLOY_FROM=new222 is no commit before HEAD")
    del box.env["LOAM_DEPLOY_FROM"]
    box.env["LOAM_DEPLOY_PULLED"] = "old111"  # not HEAD: what the rename pulled isn't what's here
    assert_failed(box.run("deploy.sh"), "LOAM_DEPLOY_PULLED=old111 is not HEAD")
    box.env["LOAM_DEPLOY_PULLED"] = "new222"  # HEAD, as scripts/rename-to-loam.sh sets it: no pull
    assert "Pulled already, by scripts/rename-to-loam.sh; deploying new222." in box.run("deploy.sh").stdout
    del box.env["LOAM_DEPLOY_PULLED"]
    assert (tmp_path / "git.log").read_text().count("git pull") == 1
    assert_failed(result, "this deploy would take loam off apps-net, runners, which docker compose no longer gives it, and with it whatever"
                          " loam reaches there. To keep it: scripts/keep-networks.sh, then run this again. If loam needs it no more: docker"
                          " network disconnect apps-net loam; docker network disconnect runners loam, then run this again. loam wasn't"
                          " touched: it runs as it was")
    assert not [c for c in box.docker_calls().splitlines()[calls:] if " build" in c or " up " in c or " tag " in c or " cp " in c]
    assert "docker compose --profile core --profile runners config --no-interpolate" in box.docker_calls()  # no secret resolved into it
    assert not box.backups.exists()
    assert_failed(box.run("up.sh"), "starting loam would take loam off apps-net, runners")

    (box.tmp / "compose-refuses").write_text("yaml: line 3: did not find expected key\n")
    result = box.run("keep-networks.sh")
    assert_failed(result, "docker compose doesn't read the compose.override.yml this wrote (error above); it's removed again")
    assert "did not find expected key" in result.stderr and not (box.checkout / "compose.override.yml").exists()
    (box.tmp / "compose-refuses").unlink()

    result = box.run("keep-networks.sh")
    assert_ok(result)
    assert last_line(result) == "OK: compose.override.yml keeps loam on apps-net, runners; the next deploy (make deploy) applies it"
    override = box.checkout / "compose.override.yml"
    # Each under a key of its own: runners is also compose.yml's key for loam-runners, which stays as it is
    assert yaml.safe_load(override.read_text()) == {"services": {"loam": {"networks": ["host-apps-net", "host-runners"]}},
                                                    "networks": {"host-apps-net": {"external": True, "name": "apps-net"},
                                                                 "host-runners": {"external": True, "name": "runners"}}}
    written = override.read_text()
    assert last_line(box.run("keep-networks.sh")) == "OK: docker compose keeps loam on every network it's on; nothing to keep"
    assert override.read_text() == written

    result = box.run("deploy.sh")
    assert_ok(result)
    assert "Already at new222; rebuilding anyway." in result.stdout and "loam stays on every network it's on." in result.stdout
    copied = Path(re.search(r"^Saved (.+)$", result.stdout, re.M)[1]).stat().st_size  # the whole backup, not an empty stream
    assert f"The copy ({copied} bytes) starts: its latest migration is {int(LAST_SHIPPED[:4])}." in result.stdout
    assert (tmp_path / "git.log").read_text().count("git pull") == 2
    assert "docker compose --profile core --profile runners up -d" in box.docker_calls()
    assert "  Runner side: started (loam-docker-proxy is here)\n" in result.stdout  # a host that runs them keeps them
    box.state("stopped")
    result = box.run("up.sh")
    assert_ok(result)
    assert "Skipped: loam isn't up, so there are no networks of its to compare." in result.stdout

    # An override of your own, under any of the names compose reads, is never rewritten: it says what to add.
    override.unlink()
    mine = box.checkout / "docker-compose.override.yaml"
    mine.write_text("services: {}\n")
    (box.tmp / "networks-loam").write_text("checkout_default\nhoncho-net\nloam-runners\n")
    result = box.run("keep-networks.sh")
    assert_failed(result, "docker-compose.override.yaml is there already, and this doesn't change it: add loam's networks to it yourself.")
    assert "      - host-honcho-net\n" in result.stderr and "  host-honcho-net:\n    external: true\n    name: honcho-net\n" in result.stderr
    assert mine.read_text() == "services: {}\n" and not override.exists()


# --- The generic compose.yml -------------------------------------------------------------------------------------

KEPT = """# Written by scripts/keep-networks.sh: loam stays on these Docker networks of this host, which compose.yml
# doesn't give it. Not in git (.gitignore); docker compose reads it by itself. Yours to edit: the script never rewrites it.
services:
  loam:
    networks:
      - host-honcho-net
networks:
  host-honcho-net:
    external: true
    name: honcho-net
"""
BEHIND_TRAEFIK = ("loam.example.com", "edge", "traefik.edge")


def fake_config(box: Box, *args: str) -> dict:
    """What tests/fake_bin/docker's `compose config` gives in the box's checkout, with the box's environment."""
    out = subprocess.run([sys.executable, str(ROOT / "tests" / "fake_compose.py"), *args], cwd=box.checkout, check=True,
                         capture_output=True, text=True, env=box.env).stdout
    return yaml.safe_load(out)


def test_compose_yml_runs_loam_alone_on_any_host_and_the_agent_side_by_profile(box):
    """No Traefik labels and no network of a host's in compose.yml; loam alone in `core`, on its own network with
    the port on this machine; `agents` adds the orchestrator, the socket proxy and both egress proxies, `runners` the
    same without the orchestrator (what the scripts start on a host that runs agents, until it's switched on)."""
    compose = yaml.safe_load((ROOT / "compose.yml").read_text())
    services = compose["services"]
    assert {name: s["profiles"] for name, s in services.items()} == {
        "loam": ["core"], "egress": ["agents", "runners"], "egress-openai": ["agents", "runners"], "egress-openrouter": ["agents", "runners"],
        "orchestrator": ["agents", "orchestrator"], "docker-proxy": ["agents", "runners"]}
    loam = services["loam"]
    assert loam["build"] == {"context": ".", "args": {"LOAM_REVISION": "${LOAM_REVISION:-}"}} and loam["env_file"] == ".env" and loam["ports"] == ["127.0.0.1:8484:8484"]
    assert loam["image"] == services["orchestrator"]["image"] == "${LOAM_IMAGE:-ghcr.io/adaptivespace/loam:${LOAM_VERSION:-latest}}"
    assert loam["networks"][0] == "default" and not any("labels" in s for s in services.values())
    assert not any((n or {}).get("external") for n in compose["networks"].values())
    assert not (ROOT / "compose.dev.yml").exists() and not (ROOT / "docker-compose.yml").exists()
    box.dotenv.write_text("")
    assert set(fake_config(box, "--profile", "core")["services"]) == {"loam"}
    assert set(fake_config(box, "--profile", "core", "--profile", "agents")["services"]) == set(services)
    assert set(fake_config(box, "--profile", "core", "--profile", "runners")["services"]) == set(services) - {"orchestrator"}


@pytest.fixture
def homelab(box) -> Box:
    """A host where loam runs behind Traefik (loam.example.com, on the network edge), and on
    honcho-net, which keep-networks.sh's override keeps it on; compose.yml alone has neither."""
    (box.tmp / "networks").write_text("edge\nhoncho-net\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\nloam-orchestrator\nloam-docker\n")
    (box.tmp / "networks-loam").write_text("edge\nhoncho-net\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\nloam-orchestrator\n")
    (box.tmp / "container-labels").write_text("traefik.enable=true\ntraefik.docker.network=edge\n")
    (box.checkout / "compose.override.yml").write_text(KEPT)
    return box


def test_traefik_override_extends_the_override_keep_networks_wrote_and_loam_keeps_its_networks(homelab):
    """Until Traefik's part is in the override, no start takes loam off Traefik's network; once
    scripts/traefik-override.sh added it to the override keep-networks.sh wrote, loam keeps every network it's on."""
    box = homelab
    override = box.checkout / "compose.override.yml"
    assert_failed(box.run("keep-networks.sh"), "compose.override.yml is there already")  # it would take loam off edge
    assert_failed(box.run("up.sh"), "starting loam would take loam off edge, Traefik's network (its label traefik.docker.network),"
                                    " and Traefik's labels with it: compose.yml has none of your host's wiring."
                                    " scripts/traefik-override.sh puts it in compose.override.yml (docs/INSTALL.md, Behind your own"
                                    " reverse proxy)")

    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)
    assert_ok(result)
    assert last_line(result) == ("OK: compose.override.yml puts loam behind Traefik at https://loam.example.com;"
                                 " the next deploy (make deploy) applies it")
    written = override.read_text()
    assert written.startswith(KEPT.split("services:")[0])  # its comments stay
    assert "      - host-honcho-net\n" in written and "    name: honcho-net\n" in written
    assert '      LOAM_TRUSTED_PROXY: "traefik.edge"\n' in written and '    name: "edge"\n' in written  # quoted: null stays a name
    loam = fake_config(box, "--profile", "core")["services"]["loam"]
    assert "ports" not in loam and loam["labels"]["traefik.http.routers.loam.rule"] == "Host(`loam.example.com`)"
    assert loam["environment"]["LOAM_PUBLIC_URL"] == "${LOAM_PUBLIC_URL:-https://loam.example.com}"
    assert last_line(box.run("keep-networks.sh")) == "OK: docker compose keeps loam on every network it's on; nothing to keep"
    assert list(box.checkout.glob("compose.override.yml.*")) == []  # nothing beside it

    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)  # again: nothing changes
    assert last_line(result) == "OK: compose.override.yml puts loam behind Traefik at https://loam.example.com already; nothing changed"
    assert override.read_text() == written
    result = box.run("traefik-override.sh", "loam.example.org", "edge", "traefik.edge")
    assert_failed(result, "compose.override.yml has Traefik's part already, and it differs from this one; this doesn't change it.")
    assert "Host(`loam.example.org`)" in result.stderr and override.read_text() == written


def test_traefik_override_without_arguments_says_how_to_use_it_and_changes_nothing(homelab):
    result = homelab.run("traefik-override.sh")
    assert result.returncode == 2 and result.stdout == ""
    assert "Usage: scripts/traefik-override.sh <host> <network> <trusted proxy>" in result.stderr
    assert result.stderr.strip().splitlines()[-1] == "FAILED: no arguments: give all three, as above; nothing changed"
    assert (homelab.checkout / "compose.override.yml").read_text() == KEPT and homelab.docker_calls() == ""
    assert list(homelab.checkout.glob("compose.override.yml.*")) == []


def test_traefik_override_on_a_new_host_checks_what_it_writes_and_puts_back_what_compose_cant_read(box):
    override = box.checkout / "compose.override.yml"
    assert_failed(box.run("traefik-override.sh", "loam.example.com", "edge"), "three arguments")
    assert_failed(box.run("traefik-override.sh", "x`)||Host(`y", "edge", "traefik.edge"), "'x`)||Host(`y' isn't a host name")
    assert_failed(box.run("traefik-override.sh", "loam.example.com", "edge: {}", "traefik.edge"), "'edge: {}' isn't a Docker network's name")
    assert_failed(box.run("traefik-override.sh", "loam.example.com", "edge", "traefik edge"), "'traefik edge' isn't an address like traefik.edge")
    assert_failed(box.run("traefik-override.sh", "loam.example.com", "edge", "traefik.edge,caddy"), "'traefik.edge,caddy' isn't an address like traefik.edge or traefik.edge,cloudflare")
    assert_failed(box.run("traefik-override.sh", "loam.example.com", "edge", "cloudflare"), "'cloudflare' isn't an address like traefik.edge or traefik.edge,cloudflare")
    assert_failed(box.run("traefik-override.sh", *BEHIND_TRAEFIK), "there's no Docker network edge here")
    (box.tmp / "networks").write_text("checkout_default\nedge\nhoncho-net\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\n")
    (box.tmp / "networks-loam").write_text("checkout_default\nhoncho-net\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\n")

    (box.tmp / "compose-refuses").write_text("yaml: line 5: cannot unmarshal !reset\n")
    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)
    assert_failed(result, "docker compose doesn't read the compose.override.yml this wrote (error above: loam: has ports:,"
                          " environment: or labels: there already, say, or docker compose is older than 2.24")
    assert "cannot unmarshal" in result.stderr and not override.exists()
    (box.tmp / "compose-refuses").unlink()
    # honcho-net is the host's: with edge as loam's own network in place of checkout_default, loam would leave it
    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)
    assert_failed(result, "with it, docker compose would take loam off honcho-net; compose.override.yml is as it was")
    assert list(box.checkout.glob("compose.override.yml*")) == []  # no file of its own, nor a temporary one

    # A loam that first-start.sh started from compose.yml alone: it leaves its project's default network for Traefik's
    (box.tmp / "networks-loam").write_text("checkout_default\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\n")
    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)
    assert_ok(result)
    assert "Wrote compose.override.yml; there was none." in result.stdout and "loam stays on every network it's on." in result.stdout
    assert last_line(box.run("keep-networks.sh")) == "OK: docker compose keeps loam on every network it's on; nothing to keep"
    config = fake_config(box, "--profile", "core")
    loam = config["services"]["loam"]
    assert loam["networks"] == {"default": None, "runners": None, "runners-openai": None, "runners-openrouter": None, "orchestrator": None}
    assert config["networks"]["default"] == {"name": "edge", "external": True}
    assert loam["environment"]["LOAM_TRUSTED_PROXY"] == "traefik.edge" and "ports" not in loam
    assert len([k for k in loam["labels"] if k.startswith("traefik.")]) == 11

    override.unlink()
    assert_ok(box.run("traefik-override.sh", "loam.example.com", "edge", "traefik.edge,cloudflare"))  # Cloudflare in front
    assert fake_config(box, "--profile", "core")["services"]["loam"]["environment"]["LOAM_TRUSTED_PROXY"] == "traefik.edge,cloudflare"

    override.unlink()
    assert_ok(box.run("traefik-override.sh", "loam.example.com", "edge", "null"))  # a name, never YAML's null
    assert fake_config(box, "--profile", "core")["services"]["loam"]["environment"]["LOAM_TRUSTED_PROXY"] == "null"

    override.unlink()
    (box.checkout / "docker-compose.override.yml").write_text("services: {}\n")  # compose would read it instead
    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)
    assert_failed(result, "docker-compose.override.yml is there already: this would write compose.override.yml, and docker compose would read")
    assert '      - "traefik.docker.network=edge"\n' in result.stderr and not override.exists()


def test_traefik_override_leaves_an_override_whose_loam_has_its_own_environment_and_labels_as_it_was(box):
    """Two environment: (or labels:) under one loam: is a YAML error to compose: the file is put back, and the lines to
    merge in by hand are printed."""
    override = box.checkout / "compose.override.yml"
    (box.tmp / "networks").write_text("checkout_default\nedge\nloam-runners\nloam-runners-openai\nloam-runners-openrouter\n")
    mine = 'services:\n  loam:\n    environment:\n      LOAM_TIMEZONE: Europe/Lisbon\n    labels:\n      - "backup.enable=true"\n'
    override.write_text(mine)
    result = box.run("traefik-override.sh", *BEHIND_TRAEFIK)
    assert_failed(result, "docker compose doesn't read the compose.override.yml this wrote (error above: loam: has ports:,"
                          " environment: or labels: there already")
    assert 'mapping key "environment" already defined' in result.stderr
    assert '      LOAM_TRUSTED_PROXY: "traefik.edge"\n' in result.stderr  # what to add by hand
    assert override.read_text() == mine and list(box.checkout.glob("compose.override.yml.*")) == []


def test_first_start_leaves_a_loam_with_wiring_of_its_own_alone(dotenv):
    """first-start.sh starts loam from compose.yml alone, for the local port: never where an override or Traefik's labels
    say the host has more."""
    (dotenv.checkout / "compose.override.yml").write_text("services: {}\n")
    assert_failed(dotenv.run("first-start.sh", "--yes"), "compose.override.yml is there: this starts loam from compose.yml alone")
    (dotenv.checkout / "compose.override.yml").unlink()
    (dotenv.tmp / "container-labels").write_text("traefik.enable=true\n")
    assert_failed(dotenv.run("first-start.sh", "--yes"), "loam runs behind Traefik (its traefik.* labels)")
    assert "compose" not in dotenv.docker_calls() and not dotenv.dotenv.exists()  # nothing made, nothing started


def test_infisical_identity_finds_infisical_on_a_network_loam_is_on(box):
    (box.tmp / "networks-loam").write_text("checkout_default\nloam-runners\n")
    (box.tmp / "ps").write_text("secrets-infisical\tinfisical/infisical:v0.1\n")
    (box.tmp / "networks-secrets-infisical").write_text("secrets-net\n")
    result = box.run("infisical-identity.sh", input="client-id\nclient-secret\n")
    assert_failed(result, "no Infisical container on a network loam is on (checkout_default, loam-runners); join Infisical")
    (box.tmp / "networks-loam").write_text("checkout_default\nsecrets-net\nloam-runners\n")
    result = box.run("infisical-identity.sh", "--yes", input="client-id\nclient-secret\n")
    assert_ok(result)
    assert (box.tmp / "infisical" / "loam" / "INFISICAL_URL").read_text() == "http://secrets-infisical:8080"


def new_code(box: Box, migrations: dict[str, str | None], into: Path | None = None) -> None:
    """The checkout's loam as a new image would have it: the repository's, with these migrations added (name: SQL) or
    removed (name: None). What `docker run loam:local` runs (tests/fake_bin/docker) imports it from the checkout. With
    `into`, that folder gets it instead, for a test's own python to import (cwd)."""
    folder = into or box.checkout
    if into is None:
        (box.checkout / "loam").unlink()
    (folder / "loam" / "migrations").mkdir(parents=True)
    for entry in (ROOT / "loam").iterdir():
        if entry.name != "migrations":
            (folder / "loam" / entry.name).symlink_to(entry)
    for entry in (ROOT / "loam" / "migrations").iterdir():
        if entry.name not in migrations:
            (folder / "loam" / "migrations" / entry.name).symlink_to(entry)
    for name, sql in migrations.items():
        if sql is not None:
            (folder / "loam" / "migrations" / name).write_text(sql)


def deploy_without_a_pull(box: Box) -> None:
    """A checkout on main, clean, with nothing new to pull: deploy.sh rebuilds what it has."""
    git = box.tmp / "git-bin" / "git"
    git.parent.mkdir()
    git.write_text('#!/bin/sh\necho "$*" >>"$(dirname "$0")/../git-calls"\n'
                   'case "$1" in branch) echo main ;; rev-parse) echo abc1234 ;; log) echo "A change" ;; esac\n')
    git.chmod(0o755)
    box.env["PATH"] = f"{git.parent}{os.pathsep}{box.env['PATH']}"


REFUSED_COPY = ("the new code can't start on a copy of the database (error above: a migration, a later step of loam's start, or the copy"
                " itself). The database wasn't touched; nothing was restarted: loam runs as it was")
LAST_SHIPPED = max(p.name for p in (ROOT / "loam" / "migrations").glob("[0-9]*.sql"))


@pytest.mark.parametrize("migrations, error", [
    ({"9999_one_goal_per_title.sql": "CREATE UNIQUE INDEX goal_one_per_title ON goal (title);"}, "UNIQUE constraint failed: goal.title"),
    ({LAST_SHIPPED: None, f"{LAST_SHIPPED[:4]}_renamed.sql": (ROOT / "loam" / "migrations" / LAST_SHIPPED).read_text()},
     "a migration keeps its name once it has shipped"),
    ({"9999_drop_share_link.sql": "DROP TABLE share_link;"}, "no such table: share_link"),  # share.purge, after them
], ids=["fails-on-data", "renamed", "later-step"])
def test_a_deploy_stops_before_the_restart_when_the_new_code_cant_start_on_a_copy_of_the_database(box, migrations, error):
    """A migration that passes on a new database and fails on yours (two goals share a title), or one renamed after
    it shipped, used to show only once the new loam started: it restarted until wait_healthy gave up. So did a step of
    the start after the migrations (a purge on a table a migration dropped). The preflight runs the start's database
    steps on a copy of the backup just taken, in the new code, and stops there: the live database is never opened, the
    running loam isn't restarted, and the copy is gone."""
    add_goal(box, "Before")  # the box's database has a day goal "Before" already
    new_code(box, migrations)
    deploy_without_a_pull(box)
    container_tmp = box.tmp / "container-tmp"  # the throwaway container's /tmp: the copy's place
    container_tmp.mkdir()
    box.env["TMPDIR"] = str(container_tmp)
    live = box.volume / "loam.db"
    before = hashlib.sha256(live.read_bytes()).hexdigest()
    calls = len(box.docker_calls().splitlines())

    result = box.run("deploy.sh")
    assert_failed(result, REFUSED_COPY)
    assert error in result.stderr, result.stderr
    ran = box.docker_calls().splitlines()[calls:]
    assert any(" build" in c for c in ran) and not any(" up " in c for c in ran)  # built, never started
    built = next(i for i, c in enumerate(ran) if " build" in c)  # before it, keep_networks reads loam's networks by an exec
    assert not any(" exec " in c for c in ran[built:])  # backed up from the volume, as with loam down
    assert not [c for c in ran if " tag " in c]  # loam:local the running image, loam:previous the version before
    copy, = [c for c in ran if c.startswith("docker run --rm -i --network none -e LOAM_COPY_BYTES=")]
    assert " --entrypoint python loam:candidate " in copy and " -v " not in copy and "--mount" not in copy  # nothing of the host
    assert box.state() == "running"
    assert hashlib.sha256(live.read_bytes()).hexdigest() == before
    assert list(container_tmp.iterdir()) == []
    backup, = box.backups.glob("loam-*-before-abc1234.db")  # only read: as it was taken, for restore.sh
    with closing(sqlite3.connect(backup)) as conn:
        assert LAST_SHIPPED in {name for (name,) in conn.execute("SELECT name FROM schema_migration")}
        assert not conn.execute("SELECT 1 FROM schema_migration WHERE name LIKE '9999%' OR name LIKE '%renamed%'").fetchone()
        assert conn.execute("SELECT count(*) FROM goal WHERE title = 'Before'").fetchone()[0] == 2


@pytest.mark.parametrize("arrived", [0, 4096], ids=["empty", "short"])
def test_a_deploy_refuses_a_copy_of_the_database_that_didnt_arrive_whole(box, arrived):
    """An empty stdin is a new, empty database, which every migration passes; a short one may pass too. The preflight
    knows the backup's size and refuses a copy of any other."""
    deploy_without_a_pull(box)
    box.env["FAKE_RUN_STDIN_BYTES"] = str(arrived)  # what reaches the container of the stream docker run -i sends it
    calls = len(box.docker_calls().splitlines())
    result = box.run("deploy.sh")
    assert_failed(result, REFUSED_COPY)
    backup, = box.backups.glob("loam-*-before-abc1234.db")
    assert f"only {arrived} of {backup.stat().st_size} bytes of the backup arrived" in result.stderr, result.stderr
    assert "The copy (" not in result.stdout
    assert not any(" up " in c for c in box.docker_calls().splitlines()[calls:]) and box.state() == "running"


@pytest.mark.parametrize("down", ["stopped", "crash-looping", "no container", "no container or image"])
def test_a_deploy_with_loam_down_checks_the_new_code_on_a_copy_from_its_volume(box, down):
    """With loam down (stopped, crash-looping, or its container gone after docker compose down, and loam:local
    too after docker image prune -a) its data is still in the volume. The deploy used to skip the backup and the check
    on a copy, and start the new code on the live database. It backs up from the volume in a throwaway container of the
    new image (compose run: loam:local, which may be gone, is never built) and checks the copy as with loam up. A loam
    that crash-loops reads as running when the deploy starts and is restarting by its backup: never an exec into it."""
    add_goal(box, "Before")  # the box's database has a day goal "Before" already
    new_code(box, {"9999_one_goal_per_title.sql": "CREATE UNIQUE INDEX goal_one_per_title ON goal (title);"})
    deploy_without_a_pull(box)
    images = "loam:previous sha256:before\n" + ("" if down == "no container or image" else "loam:local sha256:running\n")
    (box.tmp / "images").write_text(images)
    box.state({"stopped": "stopped", "crash-looping": "running"}.get(down, "missing"))
    if down == "crash-looping":
        (box.tmp / "health").write_text("unhealthy\n")
        (box.tmp / "on-build").write_text(f"echo stopped >{shlex.quote(str(box.tmp / 'state'))}\n")  # restarting again
    live = box.volume / "loam.db"
    before = hashlib.sha256(live.read_bytes()).hexdigest()
    calls = len(box.docker_calls().splitlines())

    result = box.run("deploy.sh")
    assert_failed(result, REFUSED_COPY)
    assert "UNIQUE constraint failed: goal.title" in result.stderr, result.stderr
    ran = box.docker_calls().splitlines()[calls:]
    taken = next(i for i, c in enumerate(ran) if " run --rm -T --no-deps --label traefik.enable=false --entrypoint python loam -I -c" in c)
    built = next(i for i, c in enumerate(ran) if " build" in c)
    assert built < taken  # in the new image, which is built by then
    assert taken < next(i for i, c in enumerate(ran) if c.startswith("docker run --rm -i --network none -e LOAM_COPY_BYTES="))
    assert not any(" up " in c for c in ran) and not any(" exec " in c for c in ran[built:])  # before it: keep_networks's
    assert box.state() == ("missing" if "container" in down else "stopped")
    assert images_of(box) == dict(line.split() for line in images.splitlines())  # nothing built loam:local, or tagged
    assert hashlib.sha256(live.read_bytes()).hexdigest() == before
    backup, = box.backups.glob("loam-*-before-abc1234.db")
    assert f"Saved {backup}" in result.stdout
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("SELECT count(*) FROM goal WHERE title = 'Before'").fetchone()[0] == 2


def test_a_backup_that_fails_leaves_no_backup_file_behind(box):
    """A backup that fails half-way (here: a loam.db that isn't a database) is written as .partial and removed, so
    restore.sh never offers it as a backup."""
    deploy_without_a_pull(box)
    box.state("missing")
    (box.volume / "loam.db").write_bytes(b"not a database, " * 1024)
    result = box.run("deploy.sh")
    assert_failed(result, "couldn't back up the database from loam's volume (error above); nothing was restarted")
    assert not list(box.backups.glob("*"))
    assert not any(" up " in c for c in box.docker_calls().splitlines())


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_a_deploy_refuses_a_volume_without_a_database_while_loams_container_is_there(box, state):
    """A checkout renamed, or another COMPOSE_PROJECT_NAME: compose run mounts a volume of another project, made anew and
    empty, while loam's container (and its data) is there. That's no first start: the deploy stops, nothing started."""
    deploy_without_a_pull(box)
    box.state(state)
    for name in ("loam.db", "loam.db-wal", "loam.db-shm"):
        (box.volume / name).unlink(missing_ok=True)
    calls = len(box.docker_calls().splitlines())
    result = box.run("deploy.sh")
    assert_failed(result, "loam's container is there, but the volume docker compose mounts from this checkout has no loam.db: is this"
                          " the checkout (and the COMPOSE_PROJECT_NAME) loam was started from? If loam never got as far as making"
                          " its database (a first start that failed), remove that container (docker rm -f loam) and run this"
                          " again. Nothing was restarted")
    ran = box.docker_calls().splitlines()[calls:]
    assert not any(" up " in c or " tag " in c for c in ran) and box.state() == state
    assert not list(box.backups.glob("*"))


def test_a_deploy_with_no_database_yet_has_nothing_to_check_and_starts_the_new_code(box, live):
    """A first start through deploy.sh: no container, and no loam.db in the volume. There's nothing to back up or check
    against, and the deploy says so and goes on; no empty backup is left behind."""
    deploy_without_a_pull(box)
    box.state("missing")
    for name in ("loam.db", "loam.db-wal", "loam.db-shm"):  # the live server keeps its open file
        (box.volume / name).unlink(missing_ok=True)
    result = box.run("deploy.sh")
    assert_ok(result)
    assert "loam has no database yet (a first start): nothing to back up." in result.stdout
    assert "Skipped: there's no database yet to copy; the new version makes it as it starts." in result.stdout
    assert not list(box.backups.glob("*"))


@pytest.mark.parametrize("deploy", ["refused", "unchanged"])
def test_a_deploy_that_changes_nothing_leaves_loam_previous_on_the_version_before_for_the_rollback(box, live, deploy):
    """A deploy tagged the running image loam:previous before its checks, so one they refused left loam:previous
    on the version loam runs, and lost the one before: rollback.sh then had nothing to go back to. The same for a deploy
    whose build made the running image again. loam:previous changes only on the way to a restart onto a new image. The
    running image is read from loam's container alone (--type container): an image or a volume called loam never
    answers for it."""
    deploy_without_a_pull(box)
    (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
    (box.tmp / "container-image").write_text("sha256:running\n")
    if deploy == "refused":  # the new code's migration fails on the data
        add_goal(box, "Before")
        new_code(box, {"9999_one_goal_per_title.sql": "CREATE UNIQUE INDEX goal_one_per_title ON goal (title);"})
        assert_failed(box.run("deploy.sh"), REFUSED_COPY)
    else:
        (box.tmp / "build-same").touch()
        assert_ok(box.run("deploy.sh"))
    assert images_of(box) == {"loam:local": "sha256:running", "loam:previous": "sha256:before"}
    assert (box.tmp / "container-image").read_text().strip() == "sha256:running"
    assert "docker inspect --type container -f {{.Image}} loam" in box.docker_calls()

    calls = len(box.docker_calls().splitlines())
    result = box.run("rollback.sh", "--yes")
    assert_ok(result)
    assert "loam runs image running; this restarts it on loam:previous (before)." in result.stdout
    assert (box.tmp / "container-image").read_text().strip() == "sha256:before"
    assert "docker inspect --type container -f {{.Image}} loam" in box.docker_calls().splitlines()[calls:]


def test_a_rollback_across_a_migration_has_loam_previous_accept_it_and_start_keeping_the_data(box, live, settings):
    """loam refuses a database a newer loam migrated, except as rollback.sh's opt-in: loam:previous, run on loam's
    volume before the restart, accepts exactly the migrations it doesn't have, and starts on them with the data written
    since the deploy. (Here loam:previous's code is the repository's, so the new version's migration is a record only.)
    loam is stopped first: the new version, restarted by its policy meanwhile (on-restart), knows every migration, and
    its start would delete the list."""
    (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
    (box.tmp / "container-image").write_text("sha256:running\n")
    add_goal(box, "Written after the deploy")
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("INSERT INTO schema_migration (name, applied_at) VALUES ('9999_new_version.sql', 'x')")
    new_code(box, {"9999_new_version.sql": "SELECT 1;"}, into=box.tmp / "new-image")
    (box.tmp / "on-restart").write_text(f"cd {shlex.quote(str(box.tmp / 'new-image'))} && \"$FAKE_PYTHON\" -c "
                                        "'import sys; from loam import app, db; app.start_database(db.connect(sys.argv[1]), None)' "
                                        f"{shlex.quote(settings.db_path)}\n")
    calls = len(box.docker_calls().splitlines())

    result = box.run("rollback.sh", "--yes")
    assert_ok(result)
    assert "  loam:previous starts on the migrations it doesn't have: 9999_new_version.sql\n" in result.stdout
    ran = box.docker_calls().splitlines()[calls:]
    accept = next(i for i, c in enumerate(ran) if " run --rm -T --no-deps --entrypoint python loam " in c)
    assert ran.index("docker stop loam") < ran.index("docker tag loam:previous loam:local") < accept
    assert accept < next(i for i, c in enumerate(ran) if " up -d" in c)
    assert (box.volume / "loam-rollback.txt").read_text() == "9999_new_version.sql\n"
    with closing(db.connect(settings.db_path)) as conn:
        start_database(conn, None)  # what loam:previous does at its start, and at every restart after
        assert conn.execute("SELECT count(*) FROM goal WHERE title = 'Written after the deploy'").fetchone()[0] == 1


@pytest.mark.parametrize("ran", ["new version", "loam:previous", "no container"])
def test_a_rollback_whose_opt_in_fails_puts_loam_local_back_and_says_what_up_sh_starts(box, live, ran):
    """loam:local stays the image loam ran, as deploy.sh's refuse() leaves it (without a container, loam:local's): not a
    loam:previous that would refuse the database. scripts/up.sh, as the message says, starts it unbuilt: loam as it
    was, loam:previous when a rollback done again fails."""
    images = {"new version": ("running", "running"), "loam:previous": ("before", "before"), "no container": ("running", None)}
    local, container = images[ran]
    (box.tmp / "images").write_text(f"loam:local sha256:{local}\nloam:previous sha256:before\n")
    if container:
        (box.tmp / "container-image").write_text(f"sha256:{container}\n")
        (box.tmp / "health").write_text("unhealthy\n")  # a healthy loam:previous is done already
    else:
        box.state("missing")
    new_code(box, {"9998_one.sql": "SELECT 1;", "9998_two.sql": "SELECT 2;"})  # loam:previous's code (the fake's) can't load
    calls = len(box.docker_calls().splitlines())
    result = box.run("rollback.sh", "--yes")
    assert_failed(result, "loam:previous couldn't read the database (error above), and loam is stopped: run scripts/rollback.sh "
                          "again, or scripts/up.sh to start loam as it was")
    assert "Migrations share a number [9998]" in result.stderr
    assert images_of(box) == {"loam:local": f"sha256:{local}", "loam:previous": "sha256:before"}
    assert not [c for c in box.docker_calls().splitlines()[calls:] if " up " in c]

    calls = len(box.docker_calls().splitlines())
    assert_ok(box.run("up.sh"))  # as the message says
    assert [c for c in box.docker_calls().splitlines()[calls:] if " up " in c][0].endswith(" up -d --no-build")
    assert (box.tmp / "container-image").read_text().strip() == f"sha256:{local}"


@pytest.mark.parametrize("script", ["up.sh", "first-start.sh"])
@pytest.mark.parametrize("before", ["rollback", "rollback, then a revert", "nothing", "compose down", "no image yet"])
def test_a_start_builds_only_a_first_image_and_keeps_a_rollback(box, live, script, before):
    """Once there's a loam:local, a start (up.sh after a changed secret, say) runs it unbuilt: a build would start
    the checkout's code, which no deploy may have checked, and run its migrations on the live database. That keeps
    scripts/rollback.sh's version too, and after a deploy of a revert, whose build holds the code loam runs
    (same_code), still loam:previous. Without a container (docker compose down) the data is still in the volume: the
    image is started, unbuilt, too. Only a first start, with no loam:local yet, builds this checkout."""
    if before == "no image yet":
        (box.tmp / "images").write_text("")
        box.state("missing")
    elif before == "compose down":
        (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
        box.state("missing")
    else:
        (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
        (box.tmp / "container-image").write_text("sha256:running\n")
    if before.startswith("rollback"):
        assert_ok(box.run("rollback.sh", "--yes"))
    if before == "rollback, then a revert":
        deploy_without_a_pull(box)
        (box.tmp / "layers").write_text('* ["sha256:code-1"]\n')  # the build holds loam:previous's code
        assert_ok(box.run("deploy.sh"))
        assert images_of(box) == {"loam:local": "sha256:before", "loam:previous": "sha256:before"}
    images = images_of(box)
    calls = len(box.docker_calls().splitlines())
    result = box.run(script, "--yes") if script == "first-start.sh" else box.run(script)
    assert result.returncode == 0, result.stdout + result.stderr
    ups = [c for c in box.docker_calls().splitlines()[calls:] if " up " in c]
    said = ("  Not built: loam starts on loam:local, the version it has. "
            "New code comes with scripts/deploy.sh, which checks it on a copy of the database first.\n")
    started = (box.tmp / "container-image").read_text().strip()
    if before == "no image yet":
        assert len(ups) == 1 and ups[0].endswith(" up -d --build") and said not in result.stdout
        assert images_of(box) == {"loam:local": started} and started.startswith("sha256:built-")
    else:
        assert len(ups) == 1 and ups[0].endswith(" up -d --no-build") and said in result.stdout
        assert images_of(box) == images and started == images["loam:local"]
        assert started == ("sha256:running" if before in ("nothing", "compose down") else "sha256:before")


def test_a_start_after_a_refused_deploy_runs_what_ran_not_the_code_the_deploy_refused(box, live):
    """A deploy whose new code fails on the copy of the database leaves loam:local on the version loam runs, and
    the checkout on the refused code. A start after it (up.sh after a changed secret, say) used to build that code and
    run its migrations on the live database; it starts loam:local, unbuilt, and names deploy.sh as the way on."""
    deploy_without_a_pull(box)
    (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
    (box.tmp / "container-image").write_text("sha256:running\n")
    add_goal(box, "Before")
    new_code(box, {"9999_one_goal_per_title.sql": "CREATE UNIQUE INDEX goal_one_per_title ON goal (title);"})
    assert_failed(box.run("deploy.sh"), REFUSED_COPY)
    calls = len(box.docker_calls().splitlines())
    result = box.run("up.sh")
    assert_ok(result)
    ran = box.docker_calls().splitlines()[calls:]
    assert [c for c in ran if " up " in c or " build" in c] == ["docker compose --profile core --profile runners up -d --no-build"]
    assert "New code comes with scripts/deploy.sh, which checks it on a copy of the database first." in result.stdout
    assert images_of(box) == {"loam:local": "sha256:running", "loam:previous": "sha256:before"}
    assert (box.tmp / "container-image").read_text().strip() == "sha256:running"


def test_a_rollback_is_done_again_while_loam_previous_runs_but_isnt_healthy(box, live, settings):
    """A rollback that stopped half-way, or whose list a restart of the new version deleted: loam runs loam:previous
    and refuses the database. Done again, it accepts the migrations and restarts; only a healthy loam:previous is done."""
    (box.tmp / "images").write_text("loam:local sha256:before\nloam:previous sha256:before\n")
    (box.tmp / "container-image").write_text("sha256:before\n")
    (box.tmp / "health").write_text("unhealthy\n")
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("INSERT INTO schema_migration (name, applied_at) VALUES ('9999_new_version.sql', 'x')")
    result = box.run("rollback.sh", "--yes")
    assert_ok(result)
    assert "nothing to do" not in result.stdout
    assert "  loam:previous starts on the migrations it doesn't have: 9999_new_version.sql\n" in result.stdout
    assert (box.volume / "loam-rollback.txt").read_text() == "9999_new_version.sql\n"

    calls = len(box.docker_calls().splitlines())
    result = box.run("rollback.sh", "--yes")  # healthy now
    assert_ok(result)
    assert "OK: loam already runs loam:previous; nothing to do" in result.stdout
    assert not [c for c in box.docker_calls().splitlines()[calls:] if " stop " in c or " run " in c or " up " in c]


@pytest.mark.parametrize("code", ["same", "changed"])
def test_a_deploy_whose_image_holds_the_same_code_keeps_loam_previous_and_the_running_image(box, live, code):
    """The image names its commit (LOAM_REVISION, an ENV): every commit builds a new id, a docs-, tests- or scripts-only
    one too. Its layers are the code: with the same layers loam:previous stays the version before (a rollback after a
    broken code PR and then a tests-only one goes back past the broken code), and loam:local is the running image
    again, so nothing is recreated. Other layers: loam:previous is the running image, as for any new code."""
    deploy_without_a_pull(box)
    (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
    (box.tmp / "container-image").write_text("sha256:running\n")
    (box.tmp / "layers").write_text('sha256:running ["sha256:code-1"]\n' + ('* ["sha256:code-1"]\n' if code == "same" else '* ["sha256:code-2"]\n'))
    result = box.run("deploy.sh")
    assert_ok(result)
    assert any(" build" in c for c in box.docker_calls().splitlines())
    said = "The new image holds the code loam runs (only its commit differs): loam keeps its image, and loam:previous stays as it was."
    assert (said in result.stdout) == (code == "same"), result.stdout
    if code == "same":
        assert images_of(box) == {"loam:local": "sha256:running", "loam:previous": "sha256:before"}
        assert (box.tmp / "container-image").read_text().strip() == "sha256:running"
    else:
        new = images_of(box)["loam:local"]
        assert new.startswith("sha256:built-") and images_of(box)["loam:previous"] == "sha256:running"
        assert (box.tmp / "container-image").read_text().strip() == new
    assert_ok(box.run("rollback.sh", "--yes"))
    assert (box.tmp / "container-image").read_text().strip() == ("sha256:before" if code == "same" else "sha256:running")


def images_of(box: Box) -> dict[str, str]:
    """The fake docker's image tags (its images file), name: id."""
    return dict(line.split() for line in (box.tmp / "images").read_text().splitlines())


def test_with_no_container_a_deploy_goes_by_loam_local_and_an_image_called_loam_never_answers_for_one(box, live):
    """No loam container (a first start, or one removed): the image to keep is loam:local's, the deploy's builds
    aside. An image or a volume called loam answers a plain docker inspect loam with "<no value>" for .Image; deploy.sh
    and rollback.sh ask for a container only."""
    deploy_without_a_pull(box)
    box.state("missing")
    (box.tmp / "object-loam").touch()  # an image or a volume called loam
    (box.tmp / "images").write_text("loam:local sha256:last\nloam:previous sha256:older\n")
    assert_ok(box.run("deploy.sh"))
    built = images_of(box)["loam:local"]
    assert images_of(box)["loam:previous"] == "sha256:last" and built not in ("sha256:last", "sha256:older")
    assert (box.tmp / "container-image").read_text().strip() == built

    box.state("missing")  # the new code's import check refuses: loam:local is loam:local's again, loam:previous as it was
    (box.tmp / "images").write_text("loam:local sha256:last\nloam:previous sha256:older\n")
    new_code(box, {"9998_one.sql": "SELECT 1;", "9998_two.sql": "SELECT 2;"})
    result = box.run("deploy.sh")
    assert_failed(result, "the new image can't load loam (error above); nothing was restarted")
    assert "Migrations share a number [9998]" in result.stderr
    assert images_of(box) == {"loam:local": "sha256:last", "loam:previous": "sha256:older"}

    for name in ("9998_one.sql", "9998_two.sql"):  # loam:previous's code, which rollback.sh runs (accept_rollback), has neither
        (box.checkout / "loam" / "migrations" / name).unlink()
    result = box.run("rollback.sh", "--yes")
    assert_ok(result)
    assert "loam runs image none; this restarts it on loam:previous (older)." in result.stdout
    assert (box.tmp / "container-image").read_text().strip() == "sha256:older"


def test_a_deploy_loads_each_entry_point_alone_the_orchestrator_first(box, live):
    """An import cycle broke `import loam.secrets` loaded first, as the orchestrator loads it, while loam.app,
    loaded first in one interpreter with the others, hid it. Each entry point is now imported on its own."""
    deploy_without_a_pull(box)
    box.state("missing")
    (box.tmp / "images").write_text("loam:local sha256:last\nloam:previous sha256:older\n")
    new_code(box, {})
    orchestrator = box.checkout / "loam" / "orchestrator.py"
    orchestrator.unlink()  # a module that loads only after loam.app, as one in an import cycle does
    orchestrator.write_text("import sys\nif 'loam.app' not in sys.modules:\n    raise ImportError('partially initialized module')\n")
    result = box.run("deploy.sh")
    assert_failed(result, "the new image can't load loam (error above); nothing was restarted")
    assert "partially initialized module" in result.stderr
    assert images_of(box) == {"loam:local": "sha256:last", "loam:previous": "sha256:older"}
    checks = [line for line in box.docker_calls().splitlines() if " --entrypoint python loam:candidate -c " in line]
    assert len(checks) == 1 and checks[0].endswith("-c import loam.orchestrator")  # first, and alone


@pytest.mark.parametrize("state, health, kept", [
    ("stopped", None, True),  # Docker restarts it again and again, between its runs: the scripts see it stopped
    ("running", "unhealthy", True),  # caught in one of those runs
    ("running", "starting", True),  # one of those runs, before its first healthcheck
    ("running", "none", False),  # no healthcheck at all: running alone says it, as before
], ids=["stopped", "unhealthy", "starting", "no-healthcheck"])
def test_a_deploy_over_a_loam_that_isnt_healthy_leaves_loam_previous_on_the_last_version_that_worked(box, live, state, health,
                                                                                                         kept):
    """A version that won't start, and a deploy that fixes it: that version isn't one to go back to. loam:previous stays
    on the one before it, which worked, so a rollback after the fix still goes back to a loam that started. Only a
    loam without a healthcheck goes by running alone, so it never keeps the tag from moving."""
    deploy_without_a_pull(box)
    box.state(state)
    if health:
        (box.tmp / "health").write_text(health + "\n")
    (box.tmp / "images").write_text("loam:local sha256:current\nloam:previous sha256:older\n")
    (box.tmp / "container-image").write_text("sha256:current\n")
    result = box.run("deploy.sh")
    assert_ok(result)
    said = f"loam:previous stays as it was: loam wasn't healthy ({state}, {health or 'unhealthy'}), so the image it was on"
    assert (said in result.stdout) == kept, result.stdout
    built = images_of(box)["loam:local"]
    assert images_of(box)["loam:previous"] == ("sha256:older" if kept else "sha256:current")
    assert built not in ("sha256:current", "sha256:older") and (box.tmp / "container-image").read_text().strip() == built
    assert_ok(box.run("rollback.sh", "--yes"))
    assert (box.tmp / "container-image").read_text().strip() == ("sha256:older" if kept else "sha256:current")


def test_a_deploy_keeps_the_image_loam_runs_to_roll_back_to_when_loam_local_never_ran(box, live):
    """loam:local can be on code that never ran: a deploy stopped between its tags and its restart, or one from before
    an earlier change stopped after its build. The next deploy keeps the image loam's container runs as loam:previous, not
    loam:local, so the rollback still goes back to it."""
    deploy_without_a_pull(box)
    (box.tmp / "images").write_text("loam:local sha256:built-0\nloam:previous sha256:before\n")  # as the stopped one left them
    (box.tmp / "container-image").write_text("sha256:running\n")

    result = box.run("deploy.sh")
    assert_ok(result)
    assert "Chief of staff: none picked; pick it in Settings → Agents → Chief of staff" in result.stdout  # ADR 0039, said at once
    built = images_of(box)["loam:local"]
    assert built not in ("sha256:built-0", "sha256:running")
    assert images_of(box)["loam:previous"] == "sha256:running"
    assert (box.tmp / "container-image").read_text().strip() == built

    (box.tmp / "infisical" / "loam" / "LOAM_TIMEZONE").unlink()  # a deploy that stopped at keep_timezone, say
    calls = len(box.docker_calls().splitlines())
    assert_failed(box.run("rollback.sh", "--yes"), "rolling back would move loam's clock from Europe/Berlin to UTC")
    assert not [c for c in box.docker_calls().splitlines()[calls:] if " up " in c or " tag " in c]
    assert_failed(box.run("runner-setup.sh"), "this setup would move loam's clock from Europe/Berlin to UTC")
    assert_ok(box.run("timezone.sh"))

    result = box.run("rollback.sh", "--yes")
    assert_ok(result)
    assert (box.tmp / "container-image").read_text().strip() == "sha256:running"  # what ran before, not the stopped build


@pytest.mark.parametrize("stop", ["Ctrl-C", "kill"])
@pytest.mark.parametrize("during", ["build", "copy check"])
def test_a_deploy_stopped_before_its_restart_leaves_the_tags_and_up_sh_starts_what_ran(box, live, during, stop):
    """The new image is loam:candidate until the restart. A deploy stopped during its build, or after it, during
    the check on a copy of the database, leaves loam:local and loam:previous as they were, so up.sh after a rollback
    starts the version rolled back to, not main's build without deploy's checks. Ctrl-C signals everything the deploy
    runs; a kill signals deploy.sh alone, whose build (which then tags its image) or check goes on until done."""
    deploy_without_a_pull(box)
    (box.tmp / "images").write_text("loam:local sha256:running\nloam:previous sha256:before\n")
    (box.tmp / "container-image").write_text("sha256:running\n")
    assert_ok(box.run("rollback.sh", "--yes"))  # loam runs loam:previous, which up.sh keeps by the tags
    reached, go_on = box.tmp / "reached", box.tmp / "go-on"
    wait = f"touch {shlex.quote(str(reached))}\nuntil [ -e {shlex.quote(str(go_on))} ]; do sleep 0.05; done\n"
    if during == "build":
        (box.tmp / "on-build").write_text(wait)
    else:  # the run that gets the copy of the database
        (box.tmp / "on-run").write_text('case " $* " in *" LOAM_COPY_BYTES="*) ;; *) exit 0 ;; esac\n' + wait)
    calls = len(box.docker_calls().splitlines())
    # Its own session: Ctrl-C is a signal to the deploy's process group, which must not be pytest's
    with subprocess.Popen([str(box.checkout / "scripts" / "deploy.sh")], env=box.env, cwd=box.tmp, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True) as proc:
        deadline = time.monotonic() + 120
        while not reached.exists():
            assert proc.poll() is None and time.monotonic() < deadline, proc.communicate()
            time.sleep(0.01)
        if stop == "Ctrl-C":
            os.killpg(proc.pid, signal.SIGINT)
        else:
            os.kill(proc.pid, signal.SIGTERM)
        go_on.touch()  # what still runs ends
        stdout, stderr = proc.communicate(timeout=120)
    assert proc.returncode == 1, stdout + stderr
    assert stderr.strip().splitlines()[-1] == ("FAILED: deploy of abc1234 stopped; nothing was restarted: loam runs as it was;"
                                               " run scripts/deploy.sh again")
    assert ("Start the new code on a copy of the database" in stdout) == (during == "copy check")
    assert not [c for c in box.docker_calls().splitlines()[calls:] if " up " in c]
    images = images_of(box)
    assert (images["loam:local"], images["loam:previous"]) == ("sha256:before", "sha256:before"), images
    for hook in ("on-build", "on-run"):
        (box.tmp / hook).unlink(missing_ok=True)

    calls = len(box.docker_calls().splitlines())
    assert_ok(box.run("up.sh"))
    ups = [c for c in box.docker_calls().splitlines()[calls:] if " up " in c]
    assert len(ups) == 1 and ups[0].endswith(" up -d --no-build")
    assert (box.tmp / "container-image").read_text().strip() == "sha256:before"  # what ran before, not main's build


def skill_folder(root: Path, name: str, files: dict[str, str]) -> Path:
    """A synthetic skill folder, shaped like one in ~/.claude/skills."""
    for path, text in files.items():
        (root / name / path).parent.mkdir(parents=True, exist_ok=True)
        (root / name / path).write_text(text)
    return root / name


def skill_md(name: str) -> str:
    return f"---\nname: {name}\ndescription: A test skill called {name}\n---\n\nDo the thing.\n"


def skill_versions(box: Box) -> dict[str, int]:
    with closing(sqlite3.connect(box.volume / "loam.db")) as c:
        return dict(c.execute("SELECT s.name, max(v.version) FROM skill s JOIN skill_version v ON v.skill_id = s.id GROUP BY s.name"))


def test_skill_import_lists_your_skills_imports_the_new_and_changed_ones_and_is_safe_to_run_again(box):
    root = box.tmp / "home" / ".claude" / "skills"
    skill_folder(root, "plain-words", {"SKILL.md": skill_md("plain-words"), "references/rules.md": "Short words.\n"})
    crm = skill_folder(root, "crm", {"SKILL.md": skill_md("crm"), "scripts/crm.py": "import yaml\n", "scripts/__pycache__/crm.pyc": "x"})
    (crm / ".venv" / "bin").mkdir(parents=True)
    (crm / ".venv" / "bin" / "python").symlink_to("/usr/bin/python3")  # a real one has these: left out, not refused
    skill_folder(root, "leaky", {"SKILL.md": skill_md("leaky"), ".env": "KEY=1\n"})
    skill_folder(root, "notes", {"README.md": "not a skill\n"})
    skill_folder(root, "my skill", {"SKILL.md": skill_md("spaced")})
    skill_folder(root, "zz-copy", {"SKILL.md": skill_md("plain-words")})  # a second folder with the same skill in it

    result = box.run("skill-import.sh", "--yes")
    assert_ok(result)
    assert "  1) crm                      new\n  2) leaky                    refused: .env: a .env file holds secrets" in result.stdout
    assert "  3) plain-words              new\n" in result.stdout and "notes" not in result.stdout
    assert "  4) zz-copy                  refused: its SKILL.md names it plain-words, as the folder plain-words does; rename one\n" in result.stdout
    assert "  my skill: skipped, its name has a space" in result.stderr
    assert "Left out:\n  .venv/\n  scripts/__pycache__/\nWarnings:\n  scripts/crm.py: imports yaml" in result.stdout
    assert "+++ b/references/rules.md\n@@ -0,0 +1 @@\n+Short words.\n" in result.stdout
    assert last_line(result) == "OK: imported: crm v1 plain-words v1"
    assert skill_versions(box) == {"crm": 1, "plain-words": 1}

    again = box.run("skill-import.sh", "--yes")  # nothing changed: nothing to do
    assert_ok(again)
    assert last_line(again) == "OK: imported: none" and "  3) plain-words              unchanged v1\n" in again.stdout
    assert last_line(box.run("skill-import.sh", "--yes", "crm")) == "OK: imported: none; unchanged: crm"

    (root / "plain-words" / "references" / "rules.md").write_text("Short words.\nShort sentences.\n")
    result = box.run("skill-import.sh", "--yes", "plain-words")
    assert_ok(result)
    assert "==> plain-words: v1→v2" in result.stdout and " Short words.\n+Short sentences.\n" in result.stdout
    assert last_line(result) == "OK: imported: plain-words v2" and skill_versions(box) == {"crm": 1, "plain-words": 2}

    assert_failed(box.run("skill-import.sh", "--yes", "leaky"), "loam refuses leaky: the list above says why")
    assert_failed(box.run("skill-import.sh", "--yes", "nope"), f"there's no skill folder nope in {root}")
    assert_failed(box.run("skill-import.sh"), "which skills? Name them, or run it in a terminal")
    (crm / "scripts" / "crm.py").write_text("import json\n")
    assert_failed(box.run("skill-import.sh", "crm"), "'Import crm?' needs an answer: run it in a terminal, or pass --yes")
    assert_failed(box.run("skill-import.sh", "--dir", "missing"), f"there's no folder {box.tmp}/missing")


def test_skill_import_in_a_terminal_asks_which_and_then_about_each(box):
    real = box.tmp / "Library" / "skills"
    skill_folder(real, "plain-words", {"SKILL.md": skill_md("plain-words")})
    skill_folder(real, "other", {"SKILL.md": skill_md("other")})
    (box.tmp / "home" / ".claude").mkdir(parents=True)
    (box.tmp / "home" / ".claude" / "skills").symlink_to(real)  # as on your Mac
    code, out = in_terminal(box, "skill-import.sh", typed="1 2\nn\ny\n")
    assert code == 0 and "Import other (new)? [y/N]" in out and "OK: imported: plain-words v1; skipped: other" in out, out
    assert skill_versions(box) == {"plain-words": 1}
    code, out = in_terminal(box, "skill-import.sh", typed="7\n")
    assert code == 1 and "FAILED: there's no number 7 in the list" in out, out


def test_token_store_refuses_something_that_is_not_a_token(box):
    result = box.run("token-store.sh", "assistant", input="loam_assistant_tooshort\n")
    assert_failed(result, "that isn't a loam API token")
    assert not (box.tmp / "infisical" / "loam" / "agents" / "LOAM_TOKEN_ASSISTANT").exists()
    assert_failed(box.run("token-store.sh", "bad name"), "'bad name' isn't a token name")


@pytest.mark.parametrize("script", RUNNABLE, ids=lambda p: p.name)
def test_every_script_follows_the_rules(script, box):
    text = script.read_text()
    assert os.access(script, os.X_OK)
    assert "\nset -euo pipefail\n" in text
    assert '\n. "$(dirname "$0")/lib.sh"\n' in text
    result = box.run(script.name, "--help")
    assert result.returncode == 0 and "Usage:" in result.stdout and f"scripts/{script.name}" in result.stdout, result.stderr


def test_shellcheck():
    if not shutil.which("shellcheck"):
        pytest.skip("shellcheck isn't installed (brew install shellcheck)")
    fakes = [str(p) for p in FAKE_BIN.iterdir()]
    standalone = [str(p) for p in (ROOT / "install").glob("*.sh")]  # a release's install.sh, update.sh and uninstall.sh
    result = subprocess.run(["shellcheck", "-x", *(p.name for p in SCRIPTS.glob("*.sh")), *standalone, *fakes],
                            cwd=SCRIPTS, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_the_guides_leave_nothing_to_type_by_hand():
    """README, INSTALL and OPERATIONS: every manual step is a script, run with its arguments only."""
    guides = "\n".join((ROOT / name).read_text() for name in ("README.md", "docs/INSTALL.md", "docs/OPERATIONS.md"))
    # Every fenced block, paired fence to fence (indented ones in a list too); those of a shell, or of no language, hold
    # commands, and no placeholder to fill in
    for language, block in re.findall(r"^[ \t]*```(\w*)\n(.*?)^[ \t]*```", guides, re.S | re.M):
        if language in ("bash", "sh", ""):
            assert not re.search(r"<[^>]*>|\$[A-Za-z_{]|YYYY", block), block
    # Commands that used to be typed by hand. A new manual step adds its script instead.
    for typed in ("docker exec", "docker run", "infisical secrets set", "sqlite3 ", "curl "):
        assert typed not in guides, typed
    for name in set(re.findall(r"scripts/([\w-]+\.sh)", guides)):
        assert (SCRIPTS / name).is_file(), name
    stored = set(re.findall(r"scripts/vault-token\.sh ([a-z][a-z0-9-]*)", guides))  # the token a vault-add step reads is stored
    assert stored and set(re.findall(r"vault-add\.sh [^\n]*--token ([a-z][a-z0-9-]*)", guides)) <= stored


def test_every_citation_of_an_operations_step_names_one_it_has():
    """Scripts, code and docs cite steps as `OPERATIONS.md B4`, `§F` or a whole section (`OPERATIONS.md H`): each label,
    and a range's both ends, is a heading of docs/OPERATIONS.md, so a label keeps meaning the step it names."""
    headings = (ROOT / "docs" / "OPERATIONS.md").read_text()
    labels = set(re.findall(r"^#{2,3} ([A-Z]\d*)\. ", headings, re.M))  # "### B4. …", or a section's "## H. …"
    labels |= {f"§{label}" for label in labels if label.isalpha()} | {f"§{h}" for h in re.findall(r"^## (Deploy)$", headings, re.M)}
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0")
    cited = 0
    for name in filter(None, tracked):
        try:
            text = (ROOT / name).read_text()
        except (UnicodeDecodeError, IsADirectoryError):
            continue
        for first, last in re.findall(r"OPERATIONS\.md (§Deploy|§?[A-Z]\d*)(?:[–-]([A-Z]\d+))?(?![\w-])", text):
            cited += 1
            assert first in labels and (not last or last in labels), (name, first, last)
    assert cited > 100  # the pattern still finds them


# --- The rename to loam ----------------------------------------------------------------------------------------
# A host as it ran before the rename: these are the old names, as compose.yml and the scripts gave them then.

OLD_OVERRIDE = """# Titan's wiring on this host, written by scripts/https.sh. Not in git (.gitignore); docker compose reads it by itself.
services:
  titan:
    ports: ["80:80", "443:443"] # Caddy, in Titan's container, serves https (TITAN_HTTPS)
    volumes:
      - /srv/titan/notes:/notes:ro
    labels:
      - traefik.http.routers.titan.rule=Host(`titan.example.com`)
      - traefik.http.routers.titan-http.middlewares=titan-https-redirect
      - traefik.http.services.titan.loadbalancer.server.port=8484
    environment:
      TITAN_TRUSTED_PROXY: http://titan:8484
"""
# The same, renamed: scripts/https.sh's own text as it writes it now, a path and a host name as they were
NEW_OVERRIDE = """# loam's wiring on this host, written by scripts/https.sh. Not in git (.gitignore); docker compose reads it by itself.
services:
  loam:
    ports: ["80:80", "443:443"] # Caddy, in loam's container, serves https (LOAM_HTTPS)
    volumes:
      - /srv/titan/notes:/notes:ro
    labels:
      - traefik.http.routers.loam.rule=Host(`titan.example.com`)
      - traefik.http.routers.loam-http.middlewares=loam-https-redirect
      - traefik.http.services.loam.loadbalancer.server.port=8484
    environment:
      LOAM_TRUSTED_PROXY: http://loam:8484
"""
TITAN_KEY = "titan-totp-key-0123456789"


def titan_host(box: Box) -> Path:
    """The box as a host before the rename: the titan container (running) on the volume checkout_titan_data, which holds
    titan.db and an attachment; no loam container; its secrets in Infisical's /Titan (TITAN_ ones and others, an agent's
    token in /Titan/agents) and .env; an override with the old names. Returns the old volume's folder."""
    old = box.tmp / "volume-checkout_titan_data"
    (old / "attachments").mkdir(parents=True)
    for suffix in ("", "-wal", "-shm"):  # the live server's too, if it has them
        if (box.volume / f"loam.db{suffix}").exists():
            (box.volume / f"loam.db{suffix}").rename(old / f"titan.db{suffix}")
    (old / "attachments" / "a1").write_bytes(b"a file")
    (box.tmp / "volumes").write_text("checkout_titan_data\n")
    box.state("missing")
    (box.tmp / "state-titan").write_text("running\n")
    for c in ("titan-orchestrator", "titan-docker-proxy", "titan-egress", "titan-egress-openai",  # no agents here
              "loam-docker-proxy", "loam-egress", "loam-egress-openai"):
        (box.tmp / f"state-{c}").write_text("missing\n")
    (box.tmp / "ps").write_text("titan\ttitan:local\n")
    (box.tmp / "mounts-titan").write_text("checkout_titan_data\n")
    (box.tmp / "networks").write_text("checkout_default\ntitan-runners\ntitan-docker\n")
    secrets = box.tmp / "infisical" / "Titan"
    (box.tmp / "infisical" / "loam").rename(secrets)  # titan's folder; loam's comes with the move
    (secrets / "LOAM_TIMEZONE").rename(secrets / "TITAN_TIMEZONE")
    (secrets / "TITAN_TOTP_KEY").write_text(TITAN_KEY)
    (secrets / "COMPOSE_PROJECT_NAME").write_text("checkout")  # a name of no product's: copied as it is
    (secrets / "agents").mkdir()
    (secrets / "agents" / "TITAN_TOKEN_CHIEF").write_text("titan_chief_" + "a" * 32)
    box.dotenv.write_text("export TITAN_SOMETHING='x'\nOTHER='y'\n")
    (box.checkout / "compose.override.yml").write_text(OLD_OVERRIDE)
    deploy_without_a_pull(box)
    return old


def test_rename_to_loam_moves_the_data_secrets_and_override_keeps_titan_stopped_and_then_does_nothing(box, live, settings):
    old = titan_host(box)
    with closing(sqlite3.connect(old / "titan.db")) as conn, conn:  # agents keep memories in Honcho
        conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('honcho', 'Memory', 'read', 'x', 'x')")
    assert_failed(box.run("deploy.sh"), "this checkout's secrets are in Infisical's /Titan, loam's folder before the rename: run scripts/rename-to-loam.sh")
    assert "compose" not in box.docker_calls()  # it would start loam beside it, on a volume of its own: empty
    first = box.run("rename-to-loam.sh")
    assert_failed(first, "'Rewrite those lines of compose.override.yml")  # asks first, naming them
    assert "  Override: in compose.override.yml, lines 1 3 4 8 9 10 12 change" in first.stdout
    assert not (box.tmp / "infisical" / "loam").exists() and box.dotenv.read_text().startswith("export TITAN_")

    result = box.run("rename-to-loam.sh", "--yes")
    assert_ok(result)
    assert titles(box.volume / "loam.db") == {"Before"} and not (box.volume / "titan.db").exists()
    assert (box.volume / "attachments" / "a1").read_bytes() == b"a file"
    assert titles(old / "titan.db") == {"Before"}  # the old volume, as titan left it: the way back
    [backup] = box.backups.glob("loam-*-before-rename.db")
    assert titles(backup) == {"Before"}
    titan, loam = box.tmp / "infisical" / "Titan", box.tmp / "infisical" / "loam"
    assert (loam / "LOAM_TIMEZONE").read_text() == (titan / "TITAN_TIMEZONE").read_text() == settings.timezone
    assert (loam / "LOAM_TOTP_KEY").read_text() == TITAN_KEY and (loam / "COMPOSE_PROJECT_NAME").read_text() == "checkout"
    assert (loam / "agents" / "LOAM_TOKEN_CHIEF").read_text() == "titan_chief_" + "a" * 32  # a token from before works on
    assert (loam / "LOAM_HONCHO_WORKSPACE").read_text() == "titan"  # where its agents' memories are
    assert sorted(p.name for p in titan.iterdir()) == ["COMPOSE_PROJECT_NAME", "TITAN_TIMEZONE", "TITAN_TOTP_KEY", "agents"]
    assert "titan_chief_" not in result.stdout + result.stderr and TITAN_KEY not in result.stdout + result.stderr  # no value shown
    assert box.dotenv.read_text() == "export LOAM_SOMETHING='x'\nOTHER='y'\n"
    assert (box.checkout / ".env.before-loam").read_text() == "export TITAN_SOMETHING='x'\nOTHER='y'\n"
    assert (box.checkout / "compose.override.yml").read_text() == NEW_OVERRIDE
    assert (box.checkout / "compose.override.yml.before-loam").read_text() == OLD_OVERRIDE
    assert "Lines that still say titan, as yours (a path, a host name, a network): 6 8 " in result.stdout
    assert box.state() == "running" and (box.tmp / "state-titan").read_text().strip() == "stopped"  # kept, stopped
    assert (box.tmp / "networks").read_text() == "checkout_default\ntitan-runners\ntitan-docker\n"  # kept too
    assert "docker stop -t 30 titan" in box.docker_calls() and "docker rm" not in box.docker_calls()
    # The build and the start on a copy of the backup, before titan stopped
    calls = box.docker_calls()
    assert calls.index("--entrypoint python loam:candidate -c") < calls.index("docker stop -t 30 titan")
    assert calls.index("docker exec titan python -I -c") < calls.index("docker stop -t 30 titan")  # titan ran: backed up inside it
    assert "backup /data/titan.db\n" in calls and "backup /from/titan.db" not in calls  # not from its volume
    assert (box.tmp / "git-calls").read_text().count("pull") == 2  # once a run, both before the stop: deploy.sh doesn't
    assert "Pulled already, by scripts/rename-to-loam.sh; deploying abc1234." in result.stdout
    checkout = box.checkout
    assert (f"Back to titan (what loam saved since is lost; Infisical's /Titan is as it was): docker rm -f loam && "
            f"rm -f {checkout}/.moved-to-loam && docker start titan\n") in result.stdout
    assert (f"Remove what's left of titan, once you're sure: docker rm -f titan; docker network rm titan-runners titan-docker; "
            f"docker volume rm checkout_titan_data; rm -f {checkout}/.env.before-loam {checkout}/compose.override.yml.before-loam\n") in result.stdout
    assert (checkout / ".moved-to-loam").read_text() in result.stdout

    again = box.run("rename-to-loam.sh")
    assert_ok(again)
    assert "moved to loam's names already; nothing to do" in again.stdout and "docker rm -f loam && " in again.stdout
    assert titles(box.volume / "loam.db") == {"Before"} and len(list(box.backups.glob("loam-*-before-rename.db"))) == 1

    # The way back, as printed: loam's containers gone, titan started again on its volume, Infisical as it was
    subprocess.run(["bash", "-c", 'bash -c "$(sed -n \'s/^Back to titan[^:]*: //p\' .moved-to-loam)"'], cwd=checkout, env=box.env, check=True, capture_output=True)  # OPERATIONS.md B6's
    assert box.state() == "missing" and (box.tmp / "state-titan").read_text().strip() == "running"
    assert not (checkout / ".moved-to-loam").exists() and titles(old / "titan.db") == {"Before"}
    # Moved again from there: loam's copy is from before titan ran again, so it stops, keeps it, and says how
    stopped = box.run("rename-to-loam.sh", "--yes")
    assert_failed(stopped, "checkout_loam_data holds loam.db, but the move into it never finished (no .moved-to-loam: it stopped once titan was stopped, or went back to titan)")
    assert "To move again from titan's data: docker volume rm checkout_loam_data && scripts/rename-to-loam.sh" in stopped.stderr
    [kept] = box.backups.glob("loam-*-unfinished-move.db")
    assert titles(kept) == {"Before"} and (box.tmp / "state-titan").read_text().strip() == "running"


@pytest.mark.parametrize("change, reason", [
    (lambda box: (box.tmp / "infisical" / "Titan" / "LOAM_TIMEZONE").write_text("Asia/Tokyo"),
     "/Titan has both TITAN_TIMEZONE and LOAM_TIMEZONE, with different values"),
    (lambda box: ((box.tmp / "infisical" / "loam").mkdir(), (box.tmp / "infisical" / "loam" / "LOAM_TOTP_KEY").write_text("another")),
     "/loam has LOAM_TOTP_KEY already, with another value than TITAN_TOTP_KEY in /Titan"),
    (lambda box: box.env.update(FAKE_INFISICAL_EXPORT_FAILS="1"), "couldn't list the secrets in /Titan (error above)"),
    (lambda box: (box.tmp / "infisical" / "Titan" / "TITAN_TOTP_KEY").unlink(),
     "neither /Titan nor .env holds TITAN_TOTP_KEY (or LOAM_TOTP_KEY), and loam doesn't start without it"),
    (lambda box: box.dotenv.write_text("TITAN_X='a'\nLOAM_X='b'\n"), ".env has both TITAN_X and LOAM_X, with different values"),
    (lambda box: box.dotenv.write_text("TITAN_X = 'a'\n"), "line 1 of .env names TITAN_ in a form this doesn't rewrite"),
    (lambda box: (box.checkout / "compose.override.yml").write_text(OLD_OVERRIDE + "volumes:\n  titan_data:\n    name: checkout_titan_data\n"),
     "compose.override.yml gives loam's volume (loam_data) the name checkout_titan_data, not checkout_loam_data"),
    (lambda box: (box.tmp / "ps").write_text("titan\ttitan:local\ntitan-run-7\tloam-agent-runner:local\n"), "agent runs are in progress (titan-run-7 )"),
], ids=["infisical", "infisical-loam", "infisical-listing", "totp", "dotenv", "dotenv-form", "volume-pinned", "a-run"])
def test_rename_to_loam_refuses_before_it_changes_anything(box, change, reason):
    titan_host(box)
    change(box)
    before = {p: p.read_text() for p in (box.dotenv, box.checkout / "compose.override.yml")}
    result = box.run("rename-to-loam.sh", "--yes")
    assert_failed(result, reason)
    assert "Nothing was stopped: titan runs as it was" in result.stderr
    assert {p: p.read_text() for p in before} == before and not box.backups.exists()
    assert (box.tmp / "state-titan").read_text().strip() == "running" and box.state() == "missing"
    assert not (box.volume / "loam.db").exists() and not (box.tmp / "infisical" / "loam" / "agents").exists()


def test_rename_to_loam_stops_before_titan_does_when_loam_cant_start_on_a_copy_or_would_lose_a_network(box):
    titan_host(box)
    (box.tmp / "on-run").write_text('case " $* " in *" loam:candidate "*) echo "a migration failed" >&2; exit 1 ;; esac\n')
    result = box.run("rename-to-loam.sh", "--yes")
    assert_failed(result, "loam's code can't start on a copy of the database")
    assert "Nothing was stopped: titan runs as it was" in result.stderr and "docker stop" not in box.docker_calls()
    assert (box.tmp / "state-titan").read_text().strip() == "running" and not (box.volume / "loam.db").exists()
    (box.tmp / "on-run").unlink()

    (box.tmp / "networks-titan").write_text("checkout_default\ntraefik_proxy\n")  # Traefik's, which the override doesn't name
    (box.tmp / "networks").write_text("checkout_default\ntraefik_proxy\n")
    result = box.run("rename-to-loam.sh", "--yes")  # again: what it copied and rewrote is there already
    assert_failed(result, "the move would take loam off traefik_proxy")
    assert "docker stop" not in box.docker_calls() and (box.tmp / "state-titan").read_text().strip() == "running"


@pytest.mark.parametrize("answer", [404, 403], ids=["reads", "refused"])
def test_rename_to_loam_checks_loams_infisical_identity_reads_loams_folder_before_titan_stops(box, live, answer):
    """The owner's decision (2026-12-05): loam reads /loam/integrations. D1's role may allow /Titan/integrations only:
    asked from titan's container with its identity, as loam asks, Infisical refuses (403) or finds no such secret (404,
    the folder readable). Refused, the move stops while titan runs, with the step to take in Infisical."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    asked = []

    class Infisical(BaseHTTPRequestHandler):
        def reply(self, status, body=b"{}"):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # universal-auth login
            self.rfile.read(int(self.headers["Content-Length"]))
            self.reply(200, json.dumps({"accessToken": "t", "expiresIn": 300}).encode())

        def do_GET(self):
            asked.append(self.path)
            self.reply(answer)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Infisical)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        titan_host(box)
        (box.tmp / "env-titan").write_text(f"INFISICAL_URL=http://127.0.0.1:{server.server_port}\nINFISICAL_CLIENT_ID=id\n"
                                           "INFISICAL_CLIENT_SECRET=secret\nINFISICAL_PROJECT_ID=p\n")
        result = box.run("rename-to-loam.sh", "--yes")
    finally:
        server.shutdown()
    assert asked and "secretPath=%2Floam%2Fintegrations" in asked[0]
    if answer == 404:
        assert_ok(result)
        assert "  loam's identity reads /loam/integrations." in result.stdout
    else:
        assert_failed(result, "loam's Infisical identity can't read /loam/integrations: Infisical refused it, as its role allows "
                              "/Titan/integrations only (docs/OPERATIONS.md D1, step 4). In Infisical's web UI: Access Control → Roles → "
                              "loam-integrations-read: give it Secrets Read on environment prod, secret path /loam/integrations too")
        assert "Nothing was stopped: titan runs as it was" in result.stderr and "docker stop" not in box.docker_calls()


def test_rename_to_loam_says_the_way_back_when_it_fails_once_titan_is_stopped(box, live):
    titan_host(box)
    (box.tmp / "mounts-loam").write_text("checkout_other_data\n")  # compose gave loam another volume
    result = box.run("rename-to-loam.sh", "--yes")
    assert_failed(result, "loam runs on the volume checkout_other_data, not checkout_loam_data, where the data moved")
    assert (f"titan is stopped. Back to titan as it was (what loam saved since is lost): docker rm -f loam && "
            f"rm -f {box.checkout}/.moved-to-loam && docker start titan\n") in result.stderr
    assert not (box.checkout / ".moved-to-loam").exists() and (box.tmp / "state-titan").read_text().strip() == "stopped"


def test_rename_to_loam_moves_a_host_whose_secrets_are_in_env(box, live):
    """Without Infisical: .env's TITAN_ lines are renamed, the TOTP key with them; nothing goes to Infisical."""
    titan_host(box)
    (box.checkout / ".infisical.json").unlink()
    box.dotenv.write_text(f"TITAN_TOTP_KEY='{TITAN_KEY}'\nTITAN_TIMEZONE='{box.env['FAKE_TIMEZONE']}'\n")
    result = box.run("rename-to-loam.sh", "--yes")
    assert_ok(result)
    assert box.dotenv.read_text() == f"LOAM_TOTP_KEY='{TITAN_KEY}'\nLOAM_TIMEZONE='{box.env['FAKE_TIMEZONE']}'\n"
    assert not (box.tmp / "infisical" / "loam").exists() and (box.checkout / ".moved-to-loam").exists()
    assert titles(box.volume / "loam.db") == {"Before"} and "Skipped: the secrets are in .env." in result.stdout


def test_rename_to_loam_starts_a_move_that_stopped_partway_again(box, live):
    """A copy that stopped before titan.db became loam.db (no loam.db in loam's volume) is emptied and made anew."""
    titan_host(box)
    (box.tmp / "volumes").write_text("checkout_titan_data\ncheckout_loam_data\n")
    (box.volume / "titan.db").write_bytes(b"half")
    (box.volume / "stray").write_text("from the copy that stopped")
    assert_ok(box.run("rename-to-loam.sh", "--yes"))
    assert titles(box.volume / "loam.db") == {"Before"} and sorted(p.name for p in box.volume.iterdir()) == ["attachments", "loam.db"]


def test_rename_to_loam_keeps_loams_volume_when_it_cant_keep_a_copy_of_an_unfinished_moves_database(box, live):
    """The re-review, finding 1: loam.db in loam's volume without .moved-to-loam, and its copy fails. The command
    that removes loam's volume would lose what loam saved since: it isn't said until the copy is kept."""
    old = titan_host(box)
    shutil.copy(old / "titan.db", box.volume / "loam.db")
    (box.tmp / "volumes").write_text("checkout_titan_data\ncheckout_loam_data\n")
    (box.tmp / "on-run").write_text('case " $* " in *" backup /from/loam.db "*) echo "attempt to write a readonly database" >&2; exit 1 ;; esac\n')
    result = box.run("rename-to-loam.sh", "--yes")
    assert_failed(result, "checkout_loam_data holds loam.db, but the move into it never finished")
    assert "Keeping a copy of loam.db failed (error above): keep checkout_loam_data, which may hold what loam saved since the move" in result.stderr
    assert "docker volume rm" not in result.stderr and not list(box.backups.iterdir())  # no copy, no half of one
    assert titles(box.volume / "loam.db") == {"Before"} and (box.tmp / "state-titan").read_text().strip() == "running"


@pytest.mark.parametrize("open_", [False, True], ids=["closed", "killed"])
def test_rename_to_loams_backup_reads_a_database_on_a_read_only_mount(tmp_path, open_):
    """The re-review, finding 1: with its owner stopped, the volume is mounted read-only (EROFS, even for root). A
    WAL database closed cleanly has no -wal or -shm, and SQLite's read-only open would make a -shm: refused. A folder
    without write access does the same to a user other than root; that nothing new lands in it says the same for root.
    The owner killed (a -wal and -shm left), what's in the -wal is read too."""
    folder = tmp_path / "volume"
    folder.mkdir()
    conn = db.connect(str(folder / "titan.db"))
    conn.execute("PRAGMA wal_autocheckpoint=0")  # open, what it wrote stays in the -wal
    conn.execute("CREATE TABLE t (a)")
    conn.execute("INSERT INTO t VALUES ('saved')")
    conn.commit()
    if not open_:
        conn.close()
    there = sorted(p.name for p in folder.iterdir())
    text = (SCRIPTS / "rename-to-loam.sh").read_text()  # the code alone, as on_volumes runs it
    code = text[text.index("VOLUME_CODE='") + len("VOLUME_CODE='"):text.index("'\non_volumes()")]
    folder.chmod(0o555)
    try:
        out = subprocess.run([sys.executable, "-I", "-c", code, "backup", str(folder / "titan.db"), "stopped"], capture_output=True, check=False)
        assert sorted(p.name for p in folder.iterdir()) == there
    finally:
        folder.chmod(0o755)
        conn.close()
    assert out.returncode == 0, out.stderr.decode()
    (tmp_path / "copy.db").write_bytes(out.stdout)
    with closing(sqlite3.connect(tmp_path / "copy.db")) as copy:
        assert copy.execute("SELECT a FROM t").fetchall() == [("saved",)]


def test_rename_to_loams_backup_in_a_running_owner_reads_through_sqlites_locks(tmp_path):
    """The third review: in the container that runs, the database may be written during the copy, and with no -wal
    left (its last connection closed) too: SQLite's read-only open, never the file as it is (immutable=1, no locks)."""
    conn = db.connect(str(tmp_path / "titan.db"))
    conn.execute("CREATE TABLE t (a)")
    conn.execute("INSERT INTO t VALUES ('saved')")
    conn.commit()
    conn.close()  # idle: no -wal
    text = (SCRIPTS / "rename-to-loam.sh").read_text()
    code = text[text.index("VOLUME_CODE='") + len("VOLUME_CODE='"):text.index("'\non_volumes()")]
    out = subprocess.run([sys.executable, "-I", "-c", code, "backup", str(tmp_path / "titan.db")], capture_output=True, check=True)
    assert (tmp_path / "titan.db-shm").exists()  # SQLite's shared locks: a writer meanwhile waits, or the read sees it
    (tmp_path / "copy.db").write_bytes(out.stdout)
    with closing(sqlite3.connect(tmp_path / "copy.db")) as copy:
        assert copy.execute("SELECT a FROM t").fetchall() == [("saved",)]


def test_rename_to_loam_run_again_once_titan_stopped_says_the_way_back_and_starts_titan_on_it(box, live):
    """The re-review, finding 2: a run stopped titan, then failed. The next one finds titan stopped: its failure says
    the way back, not that titan runs, and the way back it writes starts titan."""
    titan_host(box)
    (box.tmp / "state-titan").write_text("stopped\n")
    (box.tmp / "infisical" / "Titan" / "TITAN_TOTP_KEY").unlink()
    result = box.run("rename-to-loam.sh", "--yes")
    assert_failed(result, "neither /Titan nor .env holds TITAN_TOTP_KEY")
    assert (f"titan is stopped. Back to titan as it was (what loam saved since is lost): rm -f {box.checkout}/.moved-to-loam && "
            "docker start titan\n") in result.stderr and "Nothing was stopped" not in result.stderr
    (box.tmp / "infisical" / "Titan" / "TITAN_TOTP_KEY").write_text(TITAN_KEY)
    result = box.run("rename-to-loam.sh", "--yes")
    assert_ok(result)
    assert (f"Back to titan (what loam saved since is lost; Infisical's /Titan is as it was): docker rm -f loam && "
            f"rm -f {box.checkout}/.moved-to-loam && docker start titan\n") in result.stdout
    calls = box.docker_calls()  # stopped: from its volume, mounted read-only, never through titan
    assert "backup /from/titan.db stopped\n" in calls and "docker exec titan" not in calls


def test_rename_to_loam_rewrites_only_the_names_compose_and_the_scripts_gave(tmp_path):
    """Finding 4 of the review: a network's name (an external one, Traefik's), a path, a host name and any other value
    keep titan; the service, where a service names it, its container and image, the volume, Traefik's names, TITAN_
    variables and Titan in comments become loam's."""
    override = tmp_path / "compose.override.yml"
    override.write_text("""# Titan behind Traefik; see /srv/Titan/README
services:
  titan:
    container_name: titan
    image: titan:local
    labels:
      - "traefik.docker.network=titan_proxy"
      - "traefik.http.routers.titan.rule=Host(`titan.example.com`)"
    networks: [titan, titan-outbound]
    volumes: ["titan_data:/data", "/srv/titan:/srv/titan"]
    environment:
      TITAN_PUBLIC_URL: "${TITAN_PUBLIC_URL:-https://titan.example.com}"
  backup:
    image: alpine
    depends_on: [titan]
    network_mode: service:titan
    command: echo "Titan # not a comment"
  helper:
    depends_on:
      titan:
        condition: service_healthy
networks:
  titan:
    name: titan
    external: true
  titan-outbound:
    external: true
volumes:
  titan_data: {}
""")
    text = (SCRIPTS / "rename-to-loam.sh").read_text()  # the function alone, without running the script
    start = text.index("rewrite_override() {")
    (tmp_path / "f.sh").write_text(text[start:text.index("\n}\n", start) + 3] + 'rewrite_override "$1"\n')
    out = subprocess.run(["bash", str(tmp_path / "f.sh"), str(override)], capture_output=True, text=True, check=True).stdout
    assert out == """# loam behind Traefik; see /srv/Titan/README
services:
  loam:
    container_name: loam
    image: loam:local
    labels:
      - "traefik.docker.network=titan_proxy"
      - "traefik.http.routers.loam.rule=Host(`titan.example.com`)"
    networks: [titan, titan-outbound]
    volumes: ["loam_data:/data", "/srv/titan:/srv/titan"]
    environment:
      LOAM_PUBLIC_URL: "${LOAM_PUBLIC_URL:-https://titan.example.com}"
  backup:
    image: alpine
    depends_on: [loam]
    network_mode: service:loam
    command: echo "Titan # not a comment"
  helper:
    depends_on:
      loam:
        condition: service_healthy
networks:
  titan:
    name: titan
    external: true
  titan-outbound:
    external: true
volumes:
  loam_data: {}
"""


def test_a_first_start_refuses_while_titans_volume_is_here_and_the_move_never_finished(box, dotenv):
    """Finding 3b of the review: a host from before the rename whose secrets are in .env: deploy.sh and up.sh would start
    loam on a new, empty volume beside titan's data."""
    deploy_without_a_pull(dotenv)
    dotenv.dotenv.write_text("LOAM_TOTP_KEY='k'\n")
    (dotenv.volume / "loam.db").unlink()
    dotenv.state("missing")
    (dotenv.tmp / "volumes").write_text("checkout_titan_data\n")
    reason = "would start loam on a new, empty volume, while checkout_titan_data holds your data from when loam was titan: run scripts/rename-to-loam.sh"
    assert_failed(dotenv.run("deploy.sh"), f"this deploy {reason}")
    assert_failed(dotenv.run("up.sh"), f"starting loam {reason}")
    (dotenv.checkout / ".moved-to-loam").write_text("Moved\n")  # the move finished: titan's volume is kept for the way back
    assert "would start loam on a new, empty volume" not in dotenv.run("up.sh").stderr


# --- Nothing personal ships -----------------------------------------------------------------------------------
# Made-up terms only: the real ones live outside the repository, and never in a test.

def personal_repo(tmp_path) -> Path:
    """A repository of its own with scripts/personal-check.sh and lib.sh, and these tracked files: a term in a line of
    text, in another case in another file, in a binary file and in a path, in a longer word, and in a file git doesn't
    track."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("personal-check.sh", "lib.sh"):
        shutil.copy2(SCRIPTS / name, repo / "scripts" / name)
    (repo / "notes.md").write_text("Nothing here.\nLunch with Quillon at Zorbex Ltd.\nzorbexian is a longer word.\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "mail.txt").write_text("from: someone@ZORBEX.example\n")
    (repo / "docs" / "quillon-photo.bin").write_bytes(b"\x89PNG\x00\x01\nauthor QUILLON\x00")
    (repo / "docs" / "ÜMBRAXA\tplan.txt").write_text("Nothing here either.\n")  # a path a tab would C-quote, without -z
    (repo / "docs" / "vorn kast pelim.md").write_text("Two terms that overlap in its name.\n")
    (repo / "untracked.md").write_text("Quillon\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "notes.md", "docs", "scripts"], check=True)
    return repo


def test_personal_check_names_file_line_and_the_terms_line_never_the_term(tmp_path):
    repo = personal_repo(tmp_path)
    terms = tmp_path / "terms"
    terms.write_text("quillon\n\nzorbex.example\r\nzorbex\nunused\n ümbraxa \nvorn kast\nkast pelim\n")
    result = subprocess.run([str(repo / "scripts" / "personal-check.sh"), str(terms)], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode != 0
    found = [line for line in result.stdout.splitlines() if line and not line.startswith("==>")]
    assert sorted(found) == sorted(["notes.md:2  (term on line 1)", "docs/***-photo.bin:2  (term on line 1)",
                                    "docs/***-photo.bin  (its path; term on line 1)", "docs/mail.txt:1  (term on line 3)",
                                    "notes.md:2  (term on line 4)", "docs/mail.txt:1  (term on line 4)",
                                    "docs/***\tplan.txt  (its path; term on line 6)",
                                    "docs/***.md  (its path; term on line 7)", "docs/***.md  (its path; term on line 8)"])
    assert "FAILED: 9 places in the tracked tree hold one of the 7 terms" in result.stderr
    said = (result.stdout + result.stderr).casefold()
    assert not any(t in said for t in ("quillon", "zorbex", "lunch", "someone", "author", "ümbraxa", "umbraxa", "vorn", "kast", "pelim"))

    terms.write_text("unused\nquillon-photo\n")  # a term in a path only, and untracked.md isn't the tree's
    (repo / "docs" / "quillon-photo.bin").unlink()
    subprocess.run(["git", "-C", str(repo), "add", "-A", "docs"], check=True)
    result = subprocess.run(["bash", "-c", f'{repo}/scripts/personal-check.sh <(cat "{terms}")'], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr  # read once, from a pipe, as CI hands it the secret
    assert last_line(result) == "OK: none of the 2 terms is in the tracked tree"

    terms.write_text("\n \n")
    result = subprocess.run([str(repo / "scripts" / "personal-check.sh"), str(terms)], capture_output=True, text=True)
    assert result.returncode != 0 and "FAILED: the terms file has no term in it" in result.stderr


def test_personal_check_masks_a_long_list_of_places_too(tmp_path):
    """Thousands of places are more text than one environment variable holds (128 KB on Linux): masked all the same."""
    repo = personal_repo(tmp_path)
    (repo / "many.txt").write_text("a line about Quillon\n" * 6000)
    subprocess.run(["git", "-C", str(repo), "add", "many.txt"], check=True)
    terms = tmp_path / "terms"
    terms.write_text("quillon\n")
    result = subprocess.run([str(repo / "scripts" / "personal-check.sh"), str(terms)], capture_output=True, text=True)
    assert "FAILED: 6003 places in the tracked tree hold one of the 1 terms" in result.stderr, result.stderr
    assert result.stdout.count("many.txt:") == 6000 and "quillon" not in result.stdout.casefold()


def test_personal_terms_secret_hands_github_the_file_on_its_input_only(box, tmp_path):
    (tmp_path / "github").mkdir()
    box.env["FAKE_GH"] = str(tmp_path / "github")
    terms = tmp_path / "terms"
    terms.write_text("quillon\nzorbex\n\n")
    result = box.run("personal-terms-secret.sh", str(terms))
    assert_ok(result)
    assert "From the terms file: 2 terms." in result.stdout
    assert last_line(result) == ("OK: PERSONAL_TERMS holds your 2 terms, and the check is required; each pull request's next"
                                 " push runs it (.github/workflows/personal.yml)")
    assert (tmp_path / "github" / "variable-PERSONAL_CHECK").read_text() == "required"
    assert (tmp_path / "github" / "secret-PERSONAL_TERMS").read_text() == "quillon\nzorbex\n\n"
    assert (tmp_path / "github" / "secret-PERSONAL_TERMS.args").read_text() == "--app actions --repo owner/loam\n"
    assert "quillon" not in result.stdout + result.stderr
    (tmp_path / "github" / "variable-PERSONAL_CHECK").unlink()
    (tmp_path / "github" / "no-admin").touch()
    assert_failed(box.run("personal-terms-secret.sh", str(terms)), "gh couldn't set PERSONAL_TERMS (error above): it takes an admin")
    assert not (tmp_path / "github" / "variable-PERSONAL_CHECK").exists()  # never required without the secret
    assert_failed(box.run("personal-terms-secret.sh", str(tmp_path / "none")), "there's no terms file there")


def test_a_deploy_or_a_start_keeps_loams_timezone_and_timezone_sh_stores_it(box, live):
    """compose.yml's default zone was the owner's; compose sets none, and loam runs on the zone Settings
    stores, UTC until one is. A loam running on a zone nothing stores isn't moved to UTC by a start; scripts/timezone.sh
    stores the zone it runs with, or one you name, and a start then goes on."""
    compose = yaml.safe_load((ROOT / "compose.yml").read_text())
    assert compose["services"]["loam"]["environment"]["LOAM_TIMEZONE"] == "${LOAM_TIMEZONE:-}"  # unset: Settings' zone
    assert re.search(r"^DEFAULT_TIMEZONE=(\S+)", (SCRIPTS / "lib.sh").read_text(), re.M)[1] == Settings().timezone == "UTC"
    stored = box.tmp / "infisical" / "loam" / "LOAM_TIMEZONE"
    stored.unlink()  # loam runs on Europe/Berlin (FAKE_TIMEZONE), which only the old default gave it
    calls = len(box.docker_calls().splitlines())
    assert_failed(box.run("up.sh"), "starting loam would move loam's clock from Europe/Berlin to UTC, its default,"
                                    " as nothing sets LOAM_TIMEZONE. To keep Europe/Berlin: scripts/timezone.sh, then run this"
                                    " again. loam wasn't touched: it runs as it was")
    assert not [c for c in box.docker_calls().splitlines()[calls:] if " up " in c or " build" in c]
    box.env["LOAM_TIMEZONE"] = "Europe/Berlin"  # set in the shell: asked for
    assert "loam stays on Europe/Berlin." in box.run("up.sh").stdout
    del box.env["LOAM_TIMEZONE"]

    result = box.run("timezone.sh")
    assert_ok(result)
    assert "==> Store LOAM_TIMEZONE=Europe/Berlin, the zone loam runs with, in /loam" in result.stdout
    assert last_line(result) == "OK: loam keeps its clock on Europe/Berlin; deploys and starts leave it there"
    assert stored.read_text() == "Europe/Berlin"
    assert last_line(box.run("timezone.sh")) == "OK: LOAM_TIMEZONE is Europe/Berlin in /loam already; nothing changed"
    result = box.run("up.sh")
    assert_ok(result)
    assert "loam stays on Europe/Berlin." in result.stdout

    assert_failed(box.run("timezone.sh", "Mars/Olympus_Mons"), "Mars/Olympus_Mons isn't a timezone loam knows")
    for opened in ("posix/Europe/Berlin", "right/UTC", "localtime"):  # zoneinfo opens them; loam would refuse to start on them
        assert_failed(box.run("timezone.sh", opened), f"{opened} isn't a timezone loam knows")
    result = box.run("timezone.sh", "America/New_York")
    assert_ok(result)
    assert ", in place of Europe/Berlin" in result.stdout and stored.read_text() == "America/New_York"
    assert last_line(result) == "OK: loam's clock moves to America/New_York at its next start (scripts/up.sh)"
    result = box.run("up.sh")
    assert_ok(result)
    assert "loam's clock moves from Europe/Berlin to America/New_York (LOAM_TIMEZONE in /loam)." in result.stdout

    stored.unlink()
    box.env["FAKE_TIMEZONE"] = "UTC"  # a loam on the default already: nothing to keep
    assert "loam stays on UTC." in box.run("up.sh").stdout
    box.env["FAKE_TIMEZONE"] = ""  # a loam whose environment sets no zone runs on Settings', which a start keeps
    assert "Skipped: there's no running loam container whose environment sets its timezone." in box.run("up.sh").stdout
    box.state("missing")
    assert_failed(box.run("timezone.sh"), "there's no loam container with a LOAM_TIMEZONE to keep")


def test_timezone_sh_without_infisical_keeps_the_zone_in_env(dotenv, live):
    assert_failed(dotenv.run("up.sh"), "starting loam would move loam's clock from Europe/Berlin to UTC")
    result = dotenv.run("timezone.sh")
    assert_ok(result)
    assert "Stored LOAM_TIMEZONE in .env." in result.stdout and dotenv_value(dotenv, "LOAM_TIMEZONE") == "Europe/Berlin"
    assert "loam stays on Europe/Berlin." in dotenv.run("up.sh").stdout
    dotenv.env["LOAM_TIMEZONE"] = "America/New_York"  # compose takes the shell's over .env's, so the guard does too
    assert "loam's clock moves from Europe/Berlin to America/New_York (this shell's LOAM_TIMEZONE)." in dotenv.run("up.sh").stdout


def test_with_infisical_the_guard_takes_loams_zone_over_the_shells(box, live):
    """`infisical run` puts /loam's value over the shell's, so that's the zone compose gives loam."""
    box.env["LOAM_TIMEZONE"] = "America/New_York"
    assert "loam stays on Europe/Berlin." in box.run("up.sh").stdout


HEAD, MAIN, MERGED_SINCE = "1" * 40, "2" * 40, "3" * 40
RUN_CREATED = "2026-11-10T18:15:20Z"
RUNS = "repos/{owner}/{repo}/actions/workflows/gate.yml/runs?event=pull_request&head_sha=%s&per_page=1"
JOBS = "repos/{owner}/{repo}/actions/runs/900/jobs"
SUITES = ["test-py-1", "test-py-2", "test-py-3", "test-web", "e2e-1", "e2e-2", "e2e-3"]  # gate.yml's, after the gate


def jobs(**conclusions) -> dict:
    """Run 900's jobs as GitHub lists them: the gate (id 31) and each suite's, each green but as `conclusions` say."""
    names = ["gate", *SUITES]
    return {"jobs": [{"id": 31 + k, "name": n, "conclusion": conclusions.get(n.replace("-", "_"), "success")}
                     for k, n in enumerate(names)]}
PERSONAL_RUNS = "repos/{owner}/{repo}/actions/workflows/personal.yml/runs?event=pull_request&head_sha=%s&per_page=1"
RUNTIME_RUNS = "repos/{owner}/{repo}/actions/workflows/runtime-check.yml/runs?event=pull_request&head_sha=%s&per_page=1"


@pytest.fixture
def github(box):
    """tests/fake_bin/gh's GitHub for scripts/ci-current.sh: an earlier pull request at HEAD into main, its run 900 green in
    every job, the run's gate saying it tested main at MAIN, main still at MAIN, and the base never changed since the
    run. put(path, answer) changes one."""
    if not shutil.which("jq"):
        pytest.skip("jq isn't installed (brew install jq): tests/fake_bin/gh filters with it, as gh does")
    (box.tmp / "github").mkdir()
    box.env["FAKE_GH"] = str(box.tmp / "github")

    def put(path: str, answer) -> None:
        (box.tmp / "github" / path.replace("/", "_")).write_text(answer if isinstance(answer, str) else json.dumps(answer))

    put("repos/{owner}/{repo}/pulls/476", {"head": {"sha": HEAD}, "base": {"ref": "main"}})
    put(RUNS % HEAD, {"workflow_runs": [{"id": 900, "status": "completed", "conclusion": "success", "created_at": RUN_CREATED}]})
    put(PERSONAL_RUNS % HEAD, {"workflow_runs": [{"id": 950, "status": "completed", "conclusion": "success"}]})
    put(RUNTIME_RUNS % HEAD, {"workflow_runs": []})  # runtime-check runs only on some pull requests
    put(JOBS, jobs())
    put("repos/{owner}/{repo}/actions/jobs/31/logs",  # as GitHub serves a job's log: a BOM, a time stamp on each line
        "﻿2026-11-10T18:15:34.1305568Z Current runner version: '2.338.2'\n"
        "2026-11-10T18:15:57.2533375Z ##[group]Run echo \"ci-base $(git cat-file -p HEAD | awk '/^parent /{print $2; exit}')\"\n"
        f"2026-11-10T18:15:57.3112086Z ci-base {MAIN}\n"
        "2026-11-10T18:16:30.0898590Z 192 passed, 6 warnings in 17.49s\n")
    put("repos/{owner}/{repo}/git/ref/heads/main", {"object": {"sha": MAIN}})
    put("graphql", base_changes())
    return put


def base_changes(*previous: str) -> dict:
    """GraphQL's answer to ci-current.sh: the pull request's base changes since its run, each naming the base before."""
    return {"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": [{"previousRefName": p} for p in previous]}}}}}


def test_ci_current_passes_a_green_run_of_the_head_on_mains_tip_and_says_merge_main_once_it_moved(box, github):
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 0, result.stderr
    assert result.stdout == "OK: current: run 900 is green for #476's head 1111111 on main at 2222222\n"

    github("repos/{owner}/{repo}/git/ref/heads/main", {"object": {"sha": MERGED_SINCE}})  # another pull request merged
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 1 and "OK" not in result.stdout
    assert "main moved: run 900 tested on main at 2222222, which is now at 3333333; merge origin/main" in result.stderr


@pytest.mark.parametrize("status, conclusion, red", [("in_progress", None, {"e2e_2": None}),
                                                     ("completed", "failure", {"e2e_2": "failure"}),
                                                     ("completed", "success", {"test_py_3": "skipped"}),
                                                     ("completed", "success", {"test_web": "cancelled"})],
                         ids=["running", "a-shard-failed", "a-shard-skipped", "test-web-cancelled"])
def test_ci_current_refuses_a_run_that_isnt_green_in_every_job(box, github, status, conclusion, red):
    github(RUNS % HEAD, {"workflow_runs": [{"id": 900, "status": status, "conclusion": conclusion}]})
    github(JOBS, jobs(**red))
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 1 and "OK" not in result.stdout
    assert "FAILED: not green: run 900 for 1111111" in result.stderr, result.stderr


def test_ci_current_refuses_a_head_pushed_after_the_last_run_and_a_run_that_doesnt_say_its_base(box, github):
    github(RUNS % HEAD, {"workflow_runs": []})  # the run there is was for an older head
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 1 and "FAILED: an older head: CI hasn't run for #476's head 1111111" in result.stderr

    github(RUNS % HEAD, {"workflow_runs": [{"id": 900, "status": "completed", "conclusion": "success"}]})
    github("repos/{owner}/{repo}/actions/jobs/31/logs", "2026-11-10T18:15:57.3112086Z 192 passed\n")  # from before the step
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 1 and "doesn't say which main it tested" in result.stderr

    for wrong in ("", "47x", "--all"):
        result = box.run("ci-current.sh", *([wrong] if wrong else []))
        assert result.returncode == 1 and "FAILED" in result.stderr, wrong


def test_ci_current_needs_the_personal_check_green_for_the_head(box, github):
    """Nothing personal merges. The newest personal.yml run for the head must have passed."""
    github(PERSONAL_RUNS % HEAD, {"workflow_runs": [{"id": 950, "status": "completed", "conclusion": "failure"}]})
    assert_failed(box.run("ci-current.sh", "476"), "the personal check isn't green: run 950 for 1111111 ended failure")
    github(PERSONAL_RUNS % HEAD, {"workflow_runs": [{"id": 951, "status": "in_progress", "conclusion": None}]})
    assert_failed(box.run("ci-current.sh", "476"), "the personal check isn't done: run 951 for 1111111 is in_progress")
    github(PERSONAL_RUNS % HEAD, {"workflow_runs": []})
    assert_failed(box.run("ci-current.sh", "476"), "no personal check: personal.yml hasn't run for #476's head 1111111")


@pytest.mark.parametrize("status, conclusion, refused", [
    ("in_progress", None, "runtime-check isn't green: run 970 for 1111111 is in_progress;"),
    ("completed", "failure", "runtime-check isn't green: run 970 for 1111111 is completed, failure;"),
    ("completed", "success", None)], ids=["running", "red", "green"])
def test_ci_current_needs_runtime_check_green_when_it_ran_for_the_head(box, github, status, conclusion, refused):
    """runtime-check.yml runs only on pull requests that change a runtime's pin or the code it checks: no run passes (the
    fixture's), and one that ran must be green."""
    github(RUNTIME_RUNS % HEAD, {"workflow_runs": [{"id": 970, "status": status, "conclusion": conclusion}]})
    result = box.run("ci-current.sh", "476")
    if refused:
        assert_failed(result, refused)
    else:
        assert result.returncode == 0 and result.stdout.startswith("OK: current: run 900"), result.stderr


@pytest.mark.parametrize("before", [["full"], [], ["test-py-1", "test-py-2", "e2e-1"]],
                         ids=["one-full-job", "the-gate-alone", "no-test-web"])
def test_ci_current_says_merge_main_for_a_run_from_before_the_suites_jobs(box, github, before):
    """A branch last pushed before CI split its suites ran them in one job, `full`; earlier still, the gate alone. Green
    or not, no run without every suite's job may merge."""
    names = ["gate", *before]
    github(JOBS, {"jobs": [{"id": 31 + k, "name": n, "conclusion": "success"} for k, n in enumerate(names)]})
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 1 and "OK" not in result.stdout
    listed = " ".join(f"{n}=success" for n in sorted(names))
    assert_failed(result, f"no full suites in this run: run 900 for 1111111 has only ({listed}), from before CI ran them"
                          " as test-py-…, test-web and e2e-…; merge origin/main into the branch (that runs CI again)")


def test_ci_current_names_the_base_a_run_tested_on_once_the_base_changed(box, github):
    """A stack: the pull request's run tested it on slice-1, the slice below. That merged, and it now merges into main: the run
    never tested on main, so the message names slice-1. The first change since the run is the base it tested on."""
    github("repos/{owner}/{repo}/git/ref/heads/main", {"object": {"sha": MERGED_SINCE}})
    github("graphql", base_changes("slice-1", "slice-2"))
    result = box.run("ci-current.sh", "476")
    assert result.returncode == 1 and "OK" not in result.stdout
    assert_failed(result, "the base changed: run 900 tested on slice-1 at 2222222, and #476 now merges into main, at"
                          " 3333333; merge origin/main into the branch (that runs CI again)")
    asked = (box.tmp / "github" / "fields").read_text().splitlines()
    assert f"since={RUN_CREATED}" in asked and "pr=476" in asked, asked

    github("graphql", base_changes("main"))  # changed away and back since: the run tested on main after all
    assert "FAILED: main moved: run 900 tested on main at 2222222" in box.run("ci-current.sh", "476").stderr
    (box.tmp / "github" / "graphql").unlink()  # GraphQL doesn't answer: still refused, as main moved
    assert "FAILED: main moved: run 900 tested on main at 2222222" in box.run("ci-current.sh", "476").stderr


MERGED_PULLS = "repos/{owner}/{repo}/pulls?state=closed&base=main&sort=created&direction=desc&per_page=100"


def merged_pull(github, number: int, opened: str, committed: str, merged: str | None) -> dict:
    """A closed pull request of 2026-11-12, times as HH:MM UTC, its head commit (its number, padded) made at `committed`."""
    sha = f"{number:0>40}"
    github(f"repos/{{owner}}/{{repo}}/commits/{sha}", {"commit": {"committer": {"date": f"2026-11-12T{committed}:00Z"}}})
    return {"number": number, "head": {"sha": sha}, "created_at": f"2026-11-12T{opened}:00Z",
            "merged_at": merged and (merged if "T" in merged else f"2026-11-12T{merged}:00Z")}


def test_merge_latency_prints_the_median_and_p90_from_the_head_commit_and_from_opening_to_the_merge(box, github):
    """The measure: approval to merge, by the head commit's committer date, for pull requests merged in a window of
    UTC days, each listed in the order merged. Closed without a merge, or merged on another day, they aren't in it."""
    github(MERGED_PULLS, [  # as GitHub lists them: newest opened first
        merged_pull(github, 4, "14:00", "13:50", "14:05"),  # made before it was opened
        merged_pull(github, 1, "10:00", "11:00", "11:30"),
        merged_pull(github, 2, "09:00", "12:00", "12:10"),
        merged_pull(github, 3, "08:00", "13:00", "14:00"),
        merged_pull(github, 5, "07:00", "07:10", None),  # closed, not merged
        merged_pull(github, 6, "06:00", "06:10", "2026-11-13T00:10:00Z"),  # the day after
        merged_pull(github, 7, "05:00", "05:10", "2026-11-11T23:50:00Z"),  # the day before
    ])
    result = box.run("merge-latency.sh", "--since", "2026-11-12", "--until", "2026-11-12", "--list")
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "PR     head commit → merged  opened → merged\n"
        "#1     0h 30m                1h 30m\n"
        "#2     0h 10m                3h 10m\n"
        "#3     1h 00m                6h 00m\n"
        "#4     0h 15m                0h 05m\n"
        "\n"
        "Pull requests merged into main, 2026-11-12 to 2026-11-12 (UTC): 4\n"
        "  Head commit → merged: median 0h 23m, p90 1h 00m\n"  # 10 15 | 30 60: 22.5 minutes, rounded
        "  Opened → merged:      median 2h 20m, p90 6h 00m\n")
    result = box.run("merge-latency.sh", "--since", "2026-11-11")  # up to now: 7 too, and 6, merged on the 13th
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "Pull requests merged into main, 2026-11-11 to now (UTC): 6"

    box.env["FAKE_TODAY"] = "2026-11-18"  # by default the last seven days: from the 12th, so 7 isn't in them
    assert box.run("merge-latency.sh").stdout.splitlines()[0] == "Pull requests merged into main, 2026-11-12 to now (UTC): 5"
    box.env["FAKE_TODAY"] = "2026-11-20"
    assert box.run("merge-latency.sh").stdout == "No pull request merged into main, 2026-11-14 to now (UTC).\n"


def test_merge_latency_refuses_a_day_it_cant_read_and_a_head_commit_github_doesnt_answer_for(box, github):
    github(MERGED_PULLS, [merged_pull(github, 1, "10:00", "11:00", "11:30")])
    for args, why in ((["--since", "12.11.2026"], "--since needs a day as YYYY-MM-DD"), (["--until"], "--until needs a day"),
                      (["--since", "2026-11-12", "--until", "2026-11-11"], "--until 2026-11-11 is before --since 2026-11-12"),
                      (["--all"], "unknown argument: --all")):
        assert_failed(box.run("merge-latency.sh", *args), why)
    (box.tmp / "github" / f"repos_{{owner}}_{{repo}}_commits_{1:0>40}").unlink()
    result = box.run("merge-latency.sh", "--since", "2026-11-12")
    assert_failed(result, "can't read #1's head commit 0000000 (the error above)")
    assert "Not Found (HTTP 404)" in result.stderr


VAULT_TOKEN = "github_pat_11ABCDEFG0123456789_" + "x" * 59


def test_vault_token_stores_one_token_per_vault_and_never_shows_it(box):
    folder = box.tmp / "infisical" / "loam" / "integrations"
    assert_failed(box.run("vault-token.sh"), "which vault?")
    assert_failed(box.run("vault-token.sh", "Personal!"), "a vault's name is lowercase letters")
    assert_failed(box.run("vault-token.sh", "personal", input="ghp_classicTokenIsNotIt0123456789abcdef\n"),
                  "that doesn't look like a fine-grained GitHub token")
    assert not (folder / "VAULT_PERSONAL_TOKEN").exists()
    result = box.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n")
    assert_ok(result)
    assert (folder / "VAULT_PERSONAL_TOKEN").read_text() == VAULT_TOKEN and VAULT_TOKEN not in result.stdout + result.stderr
    assert "Next: scripts/vault-add.sh" in last_line(result)
    assert_ok(box.run("vault-token.sh", "work", input=VAULT_TOKEN + "w\n"))
    assert (folder / "VAULT_WORK_TOKEN").read_text() == VAULT_TOKEN + "w"  # two accounts, two secrets
    assert_failed(box.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n"), "'VAULT_PERSONAL_TOKEN already exists")


def test_github_act_check_runs_loams_check_for_the_account_it_names_and_fails_when_loam_lacks_it(box):
    """ADR 0063 part 4 (OPERATIONS R5): one command, the account asked for when not named; `loam github act-check` does
    the rest in the container (tests/test_github_act.py checks it against a fake of its repository)."""
    assert_failed(box.run("github-act-check.sh", "octo--owner"), "'octo--owner' isn't a GitHub account's name")
    result = box.run("github-act-check.sh", input="octo-owner\n")  # which account: asked
    assert_failed(result, "a check failed, or the repository isn't ready (above)")
    assert "error: no GitHub account octo-owner in loam (it has none yet)" in result.stdout


def test_github_token_asks_which_account_and_stores_its_token_without_showing_it(box):
    folder = box.tmp / "infisical" / "loam" / "integrations"
    assert_failed(box.run("github-token.sh", "octo--owner"), "'octo--owner' isn't a GitHub account's name")
    assert_failed(box.run("github-token.sh", "octo-owner", input="ghp_classicTokenIsNotIt0123456789abcdef\n"),
                  "that doesn't look like a fine-grained GitHub token")
    assert_failed(box.run("github-token.sh", "--yes", "octo-owner"), "nothing is stored as GITHUB_OCTO_OWNER_TOKEN to replace")
    result = box.run("github-token.sh", input="octo-owner\n" + VAULT_TOKEN + "\n")  # which account: asked
    assert_ok(result)
    assert (folder / "GITHUB_OCTO_OWNER_TOKEN").read_text() == VAULT_TOKEN and VAULT_TOKEN not in result.stdout + result.stderr
    assert last_line(result) == ("OK: GITHUB_OCTO_OWNER_TOKEN is stored in /loam/integrations. Next: loam → Settings → Sources → Add →"
                                 " GitHub, account octo-owner, secret GITHUB_OCTO_OWNER_TOKEN (docs/OPERATIONS.md R2)")
    assert_ok(box.run("github-token.sh", "@Octo-Other", input=VAULT_TOKEN + "x\n"))
    assert (folder / "GITHUB_OCTO_OTHER_TOKEN").read_text() == VAULT_TOKEN + "x"  # two accounts, two secrets
    assert_failed(box.run("github-token.sh", "octo-owner", input=VAULT_TOKEN + "\n"), "'GITHUB_OCTO_OWNER_TOKEN already exists")
    assert_ok(box.run("github-token.sh", "--yes", "octo-owner", input=VAULT_TOKEN + "y\n"))  # renewed under the same name
    assert (folder / "GITHUB_OCTO_OWNER_TOKEN").read_text() == VAULT_TOKEN + "y"


PERSONAL_URL = "https://github.com/you/Personal.git"


def test_vault_add_needs_the_token_first_and_hands_loam_the_vaults_settings(box):
    assert_failed(box.run("vault-add.sh"), "which vault?")
    assert_failed(box.run("vault-add.sh", "--yes", "--tag"), "--tag needs a value")
    assert_failed(box.run("vault-add.sh", "--yes", "Work notes", PERSONAL_URL), "'work notes' isn't a token's name")
    assert_failed(box.run("vault-add.sh", "--yes", "Personal", PERSONAL_URL), "VAULT_PERSONAL_TOKEN isn't in /loam/integrations yet: run scripts/vault-token.sh personal")
    assert_failed(box.run("vault-add.sh", "--yes", "Work", input="https://x-access-token:ghp_1@github.com/me/notes.git\n"),
                  "that isn't an https address without a token in it")
    assert_ok(box.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n"))
    # The CLI reads the token from Infisical inside the container; the fake has none there, so loam says so and stops.
    result = box.run("vault-add.sh", "--yes", "--tag", "personal", "--hidden", "Personal/", "--hidden", "In Progress/",
                     "--append-only", "Knowledge/log.md", "Personal", PERSONAL_URL)
    assert_failed(result, "loam couldn't connect it")
    call = [line for line in box.docker_calls().splitlines() if "add-vault" in line][-1]
    for part in (f"loam integration add-vault Personal --url {PERSONAL_URL} --tag personal",
                 "--token-ref VAULT_PERSONAL_TOKEN --hidden Personal/ --hidden In Progress/",
                 "--append-only Knowledge/log.md"):
        assert part in call
    assert VAULT_TOKEN not in result.stdout + result.stderr + box.docker_calls()


def test_vault_add_connects_one_through_loam_and_running_it_again_changes_it(box, monkeypatch):
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_vault import VaultRemote
    remote = VaultRemote(monkeypatch, url=PERSONAL_URL, token=VAULT_TOKEN, env="VAULT_PERSONAL_TOKEN")
    # git in the container is the fake's (GitHub is the bare repository); the token comes from Infisical, as there.
    box.env["PATH"] = f"{remote.bin}{os.pathsep}{box.env['PATH']}"
    box.env["VAULT_PERSONAL_TOKEN"] = VAULT_TOKEN
    assert_ok(box.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n"))
    result = box.run("vault-add.sh", "--yes", "--hidden", "Private/", "--append-only", "log.md", "Personal", PERSONAL_URL)
    assert_ok(result)
    assert re.search(r"OK: Personal is vault \d+ \(added\): you/Personal \(main\)", last_line(result)), result.stdout

    def paths() -> tuple[list, list]:
        with closing(sqlite3.connect(box.volume / "loam.db")) as c:
            assert c.execute("SELECT COUNT(*) FROM integration WHERE kind = 'vault' AND enabled = 1").fetchone()[0] == 1
            config = json.loads(c.execute("SELECT config_json FROM integration WHERE kind = 'vault'").fetchone()[0])
        return config["hidden_paths"], config["append_only_paths"]

    # Run again without them, as docs/OPERATIONS.md M2 does: what was hidden stays hidden. Given, they're added; only Settings
    # takes one away
    assert "(changed)" in last_line(box.run("vault-add.sh", "--yes", "--tag", "personal", "Personal", PERSONAL_URL))
    assert paths() == (["Private/"], ["log.md"])
    assert "(changed)" in last_line(box.run("vault-add.sh", "--yes", "--hidden", "Drafts/", "Personal", PERSONAL_URL))
    assert paths() == (["Private/", "Drafts/"], ["log.md"])


def test_vault_add_asks_for_an_address_left_out_and_takes_another_vaults_token(box):
    assert_ok(box.run("vault-token.sh", "work", input=VAULT_TOKEN + "\n"))
    box.run("vault-add.sh", "--yes", "--tag", "work", "Work", input="https://github.com/work-account/notes.git\n")  # the fake has no token there: it stops
    call = [line for line in box.docker_calls().splitlines() if "add-vault" in line][-1]
    assert "add-vault Work --url https://github.com/work-account/notes.git --tag work --token-ref VAULT_WORK_TOKEN" in call
    assert "--level" not in call  # not given: a new vault's level (restricted), or the one it has (ADR 0066)
    assert_failed(box.run("vault-add.sh", "--yes", "--level", "normal", "Wiki", "https://github.com/work-account/wiki.git"),
                  "'normal' isn't a level: standard, restricted or private")
    box.run("vault-add.sh", "--yes", "--token", "work", "--level", "standard", "Wiki", "https://github.com/work-account/wiki.git")
    call = [line for line in box.docker_calls().splitlines() if "add-vault" in line][-1]
    assert "add-vault Wiki --url https://github.com/work-account/wiki.git --token-ref VAULT_WORK_TOKEN --level standard" in call and "--tag" not in call


MEETINGS_URL = "https://github.com/you/Meetings.git"
PAT_HINT = (f"loam can't push to {MEETINGS_URL} with VAULT_PERSONAL_TOKEN: on github.com/settings/personal-access-tokens → that token → Edit,"
            " give it this repository and Contents: Read and write → Save, then run this again")
MEETINGS = ("vault-add.sh", "--yes", "--token", "personal", "--meetings", "Meetings", MEETINGS_URL)


def test_vault_add_meetings_uses_the_token_named_and_no_tag_and_says_what_the_token_needs(box):
    assert_failed(box.run(*MEETINGS), "VAULT_PERSONAL_TOKEN isn't in /loam/integrations yet: run scripts/vault-token.sh personal first")
    assert_ok(box.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n"))
    result = box.run(*MEETINGS)  # GitHub (the fake has no token in the container) refuses it
    assert_failed(result, "loam couldn't connect it")
    assert PAT_HINT in result.stderr
    call = [line for line in box.docker_calls().splitlines() if "add-vault" in line][-1]
    assert f"add-vault Meetings --url {MEETINGS_URL} --token-ref VAULT_PERSONAL_TOKEN" in call and "--tag" not in call and "--level" not in call
    assert "--hidden" not in call and "--append-only" not in call and VAULT_TOKEN not in result.stdout + result.stderr + box.docker_calls()


@pytest.fixture
def meetings_remote(box, monkeypatch):
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_vault import VaultRemote
    remote = VaultRemote(monkeypatch, url=MEETINGS_URL, token=VAULT_TOKEN, env="VAULT_PERSONAL_TOKEN", notes={"README.md": "# Meetings\n"})
    box.env["PATH"] = f"{remote.bin}{os.pathsep}{box.env['PATH']}"
    box.env["VAULT_PERSONAL_TOKEN"] = VAULT_TOKEN
    assert_ok(box.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n"))
    return remote


def test_vault_add_meetings_connects_it_checks_loam_may_push_and_points_granola_at_it(box, meetings_remote):
    result = box.run(*MEETINGS)
    assert_ok(result)
    assert "ok: reachable, branch main" in result.stdout and "the token may push" in result.stdout
    assert re.search(r"OK: Meetings is vault \d+ \(added\): you/Meetings \(main\)\. Granola's meetings are filed in Meetings/Transcripts/"
                     r" once loam holds the Granola login: scripts/granola-login.sh", last_line(result)), result.stdout
    with closing(sqlite3.connect(box.volume / "loam.db")) as c:
        vault_id, tags = c.execute("SELECT id, default_tags_json FROM integration WHERE kind = 'vault'").fetchone()
        assert tags == "[]" and json.loads(c.execute("SELECT config_json FROM integration WHERE kind = 'granola'").fetchone()[0])["vault_id"] == vault_id
    assert f"loam integration add-granola --vault {vault_id}" in box.docker_calls()  # by its id, not an address in the code
    assert "(changed)" in last_line(box.run(*MEETINGS))  # again: the same vault, never a second


def test_vault_add_meetings_with_a_token_that_cant_push_there_says_how_to_add_it(box, meetings_remote):
    meetings_remote.read_only()
    assert_failed(box.run(*MEETINGS), PAT_HINT)


MATTERMOST_TOKEN = "k3j9x7w1q5m2n8b4v6c0z1a2s3"


def test_mattermost_token_stores_a_token_for_loam_only_and_removes_the_skills(box):
    """docs/OPERATIONS.md Q1: the token goes to /loam/integrations; the mattermost skill's token in /loam/agents is removed,
    and a token an agent can read there is refused before it's stored. No value is ever echoed."""
    folder = box.tmp / "infisical" / "loam"
    (folder / "agents").mkdir()
    (folder / "agents" / "MATTERMOST_PAT").write_text("theskillsoldtoken000000000")
    (folder / "agents" / "LOAM_TOKEN_ASSISTANT").write_text("loam_assistant_" + "t" * 32)
    assert_failed(box.run("mattermost-token.sh"), "whose account?")
    assert_failed(box.run("mattermost-token.sh", "assistant@"), "'assistant@' isn't an account name")
    assert_failed(box.run("mattermost-token.sh", "assistant", input="not-a-token\n"), "that doesn't look like a Mattermost token")
    result = box.run("mattermost-token.sh", "assistant", input="theskillsoldtoken000000000\n")  # the very one the skill had
    assert_failed(result, "/loam/agents holds this very token (MATTERMOST_PAT): an agent could read it")
    assert not (folder / "integrations" / "MATTERMOST_ASSISTANT_TOKEN").exists()

    result = box.run("mattermost-token.sh", "assistant", "--yes", input=MATTERMOST_TOKEN + "\n")
    assert_ok(result)
    assert (folder / "integrations" / "MATTERMOST_ASSISTANT_TOKEN").read_text() == MATTERMOST_TOKEN
    assert not (folder / "agents" / "MATTERMOST_PAT").exists() and (folder / "agents" / "LOAM_TOKEN_ASSISTANT").exists()
    assert "Removed MATTERMOST_PAT from /loam/agents." in result.stdout and "scripts/mattermost-account.sh for assistant, with your server's --url (docs/OPERATIONS.md Q2)" in last_line(result)
    named = result.stdout.index("Remove  MATTERMOST_PAT from /loam/agents (the mattermost skill's token)")  # said, though --yes asks nothing
    assert named < result.stdout.index("Removed MATTERMOST_PAT")
    assert MATTERMOST_TOKEN not in result.stdout + result.stderr
    assert_failed(box.run("mattermost-token.sh", "assistant", input=MATTERMOST_TOKEN + "\n"), "'MATTERMOST_ASSISTANT_TOKEN already exists")


MATTERMOST = "https://mattermost.example.com"


def test_mattermost_account_needs_the_token_first_and_hands_loam_the_account(box):
    """docs/OPERATIONS.md Q2: one command adds the agent's own account, you as one of your addresses and the agent's grant.
    loam integration add-mattermost itself is tests/test_mattermost.py's, against the fake server."""
    assert_failed(box.run("mattermost-account.sh"), "whose bot?")
    assert_failed(box.run("mattermost-account.sh", "--yes", "assistant"), "which server? --url https://mattermost.example.com")
    assert_failed(box.run("mattermost-account.sh", "--yes", "--url", MATTERMOST, "assistant"),
                  "MATTERMOST_ASSISTANT_TOKEN isn't in /loam/integrations yet: run scripts/mattermost-token.sh assistant first")
    assert_ok(box.run("mattermost-token.sh", "assistant", input=MATTERMOST_TOKEN + "\n"))
    assert_failed(box.run("mattermost-account.sh", "--yes", "--url", MATTERMOST, "assistant", input="owner smith\n"), "'owner smith' isn't a Mattermost username")
    assert_failed(box.run("mattermost-account.sh", "--yes", "--url", MATTERMOST, "assistant", input="1owner\n"), "'1owner' isn't a Mattermost username")
    with closing(db.connect(str(box.volume / "loam.db"))) as conn:
        agents.create(conn, {"name": "assistant", "description": "", "soul_md": "", "runtime": "claude-code", "model": "",
                             "builtin_tools_json": "[]", "can_read": 0, "can_write": 1, "can_calendar": 0})
    # The CLI reads the token from Infisical inside the container; the fake has none there, so loam says so and stops.
    box.env["MATTERMOST_URL"] = MATTERMOST  # the same as --url
    result = box.run("mattermost-account.sh", "--yes", "assistant", input="@owner\n")
    assert_failed(result, "loam couldn't connect it")
    assert "MATTERMOST_ASSISTANT_TOKEN not found" in result.stderr
    call = [line for line in box.docker_calls().splitlines() if "add-mattermost" in line][-1]
    assert f"loam integration add-mattermost assistant --url {MATTERMOST} --token-ref MATTERMOST_ASSISTANT_TOKEN --you owner" in call
    assert MATTERMOST_TOKEN not in result.stdout + result.stderr + box.docker_calls()


# --- Without Infisical: .env ------------------------------------------------------------------------------


def lib(box: Box, code: str, **env: str) -> subprocess.CompletedProcess:
    """scripts/lib.sh's helpers, called as a script calls them, from the box's checkout."""
    return subprocess.run(["bash", "-c", f"set -euo pipefail; . scripts/lib.sh; {code}"], cwd=box.checkout,
                          env={**box.env, **env}, capture_output=True, text=True, timeout=60)


def env_lines(box: Box, name: str) -> list[str]:
    return [line for line in box.dotenv.read_text().splitlines() if line.startswith(f"{name}=")]


def compose_reads(raw: str) -> str:
    """A quoted value as compose-go's dotenv parser reads it (dotenv/parser.go, extractVarValue): it ends at the first
    quote of its kind that no backslash precedes, quotes are trimmed from both ends of what's before it, and a double
    quoted value then has its escapes and $ expanded, which the helpers never write."""
    quote = raw[0]
    assert quote in "'\"", raw  # the helpers write no unquoted value
    end = next((i for i in range(1, len(raw)) if raw[i] == quote and raw[i - 1] != "\\"), None)
    assert end is not None and raw[end + 1:].strip() == "", raw  # closed, and nothing after it
    value = raw[:end].strip(quote)
    assert quote == "'" or not re.search(r"[\\$]", value), raw
    return value


def dotenv_value(box: Box, name: str) -> str:
    """What docker compose reads for NAME from .env."""
    (line,) = env_lines(box, name)
    return compose_reads(line.split("=", 1)[1])


def mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_without_infisical_the_helpers_keep_secrets_in_a_private_env_file(dotenv):
    dotenv.dotenv.write_text("# compose's settings\nLOAM_TIMEZONE=Europe/Lisbon\n")
    dotenv.dotenv.chmod(0o644)
    out = dotenv.tmp / "read"
    for value in ("plain-0123456789", "with space # and a hash", "d$llar ${HOME} `cmd`", "it's mine", 'q"uote', "back\\slash", "=x=y"):
        result = lib(dotenv, 'set_secret /loam/integrations SECRET_X "$VALUE"; has_secret /loam SECRET_X; '
                             'secret_value /loam/agents SECRET_X >"$OUT"', VALUE=value, OUT=str(out))
        assert result.returncode == 0, result.stderr
        assert out.read_text() == value and dotenv_value(dotenv, "SECRET_X") == value and value not in result.stdout + result.stderr
        assert "Stored SECRET_X in .env." in result.stdout and mode(dotenv.dotenv) == 0o600
    assert dotenv.dotenv.read_text().startswith("# compose's settings\nLOAM_TIMEZONE=Europe/Lisbon\nSECRET_X=")  # in place, once

    result = lib(dotenv, 'set_secret /loam/integrations SECRET_X "$VALUE"', VALUE="both ' and \"")
    assert result.returncode != 0 and "SECRET_X can't go into .env" in result.stderr and "both '" not in result.stderr
    assert dotenv_value(dotenv, "SECRET_X") == "=x=y"

    assert lib(dotenv, 'set_secret /loam/agents SECRET_Y "$VALUE"', VALUE="another-one").returncode == 0
    result = lib(dotenv, 'run_with_secrets /loam/integrations sh -c \'[ "$SECRET_X" = "=x=y" ] && [ "$SECRET_Y" = another-one ] '
                         '&& [ "$LOAM_TIMEZONE" = Europe/Lisbon ]\'')
    assert result.returncode == 0, result.stderr

    result = lib(dotenv, "delete_secret /loam/agents SECRET_X; ! has_secret /loam/agents SECRET_X")
    assert result.returncode == 0 and "Removed SECRET_X from .env." in result.stdout, result.stderr
    assert env_lines(dotenv, "SECRET_X") == [] and env_lines(dotenv, "SECRET_Y") and mode(dotenv.dotenv) == 0o600
    assert sorted(p.name for p in dotenv.checkout.glob(".env*")) == [".env"]  # no temporary file left behind
    assert not list((dotenv.tmp / "infisical" / "loam").iterdir())  # nothing went to Infisical


def test_without_infisical_the_token_scripts_store_in_env_and_never_show_it(dotenv):
    result = dotenv.run("claude-token.sh", input=CLAUDE_TOKEN + "\n")
    assert_ok(result)
    assert "Creating .env: it holds loam's secrets in plain text, readable only by you (mode 600)." in result.stdout
    assert "loam reads it when it next starts (scripts/up.sh)" in result.stdout and "is stored in .env;" in last_line(result)
    assert dotenv_value(dotenv, "CLAUDE_CODE_OAUTH_TOKEN") == CLAUDE_TOKEN and mode(dotenv.dotenv) == 0o600
    assert CLAUDE_TOKEN not in result.stdout + result.stderr
    assert_failed(dotenv.run("claude-token.sh", input=CLAUDE_TOKEN + "\n"), "'CLAUDE_CODE_OAUTH_TOKEN already exists in .env. Replace it?'")
    result = dotenv.run("claude-token.sh", "--yes", input=CLAUDE_TOKEN + "x\n")
    assert_ok(result)
    assert dotenv_value(dotenv, "CLAUDE_CODE_OAUTH_TOKEN") == CLAUDE_TOKEN + "x" and "Creating .env" not in result.stdout  # said once

    result = dotenv.run("vault-token.sh", "personal", input=VAULT_TOKEN + "\n")
    assert_ok(result)
    assert dotenv_value(dotenv, "VAULT_PERSONAL_TOKEN") == VAULT_TOKEN and VAULT_TOKEN not in result.stdout + result.stderr
    assert_failed(dotenv.run(*MEETINGS), "loam couldn't connect it")  # past the check that it's stored

    result = dotenv.run("mattermost-token.sh", "assistant", input=MATTERMOST_TOKEN + "\n")
    assert_ok(result)
    assert dotenv_value(dotenv, "MATTERMOST_ASSISTANT_TOKEN") == MATTERMOST_TOKEN and MATTERMOST_TOKEN not in result.stdout + result.stderr
    result = dotenv.run("mail-login.sh", "assistant", input="assistant@example.net\nit's a Pa55word\n")
    assert_ok(result)
    assert dotenv_value(dotenv, "MAIL_ASSISTANT_PASSWORD") == "it's a Pa55word" and "Pa55word" not in result.stdout + result.stderr
    assert "stored in .env, where only loam reads them" in last_line(result)
    assert mode(dotenv.dotenv) == 0o600 and not list((dotenv.tmp / "infisical" / "loam").iterdir())


def test_without_infisical_the_orchestrator_token_is_kept_in_env_and_reaches_compose_in_its_environment_only(dotenv, live):
    result = dotenv.run("orchestrator-token.sh")
    assert_ok(result)
    token = dotenv_value(dotenv, "LOAM_ORCHESTRATOR_TOKEN")
    assert re.fullmatch(r"loamorch_[A-Za-z0-9]{32}", token) and token not in result.stdout + result.stderr
    assert "loam reads it" not in result.stdout  # loam keeps only its hash; nothing to restart for it
    assert "nothing changed" in last_line(dotenv.run("orchestrator-token.sh"))

    assert_ok(dotenv.run("timezone.sh"))  # loam's zone in .env too, or the start refuses to move it to UTC
    (dotenv.tmp / "orchestrator").write_text("running\n")  # switched on: a deploy restarts it with the token
    seen = dotenv.tmp / "token-seen"
    dotenv.env["FAKE_ORCHESTRATOR_TOKEN_SEEN"] = str(seen)
    result = dotenv.run("up.sh")
    assert_ok(result)
    assert seen.read_text().strip() == token and "docker compose --profile core --profile runners --profile orchestrator up -d --no-build" in dotenv.docker_calls()
    assert token not in dotenv.docker_calls() + result.stdout + result.stderr


def test_a_checkout_linked_to_infisical_never_falls_back_to_env(box, tmp_path):
    """ADR 0026: an expired login stops every script before it stores, deploys or starts anything."""
    box.env["FAKE_INFISICAL_LOGGED_OUT"] = "1"
    for script in ("claude-token.sh", "first-start.sh", "up.sh"):
        result = box.run(script, "--yes", input=CLAUDE_TOKEN + "\n") if script != "up.sh" else box.run(script)
        assert_failed(result, "infisical can't read /loam; run 'infisical login'. It said: error: You must be logged in")
        assert CLAUDE_TOKEN not in result.stdout + result.stderr
    assert not box.dotenv.exists() and "compose" not in box.docker_calls()

    git = tmp_path / "git-bin" / "git"  # deploy.sh on main, clean: it must stop before it pulls, backs up or retags
    git.parent.mkdir()
    git.write_text(f"""#!/bin/sh
echo "git $*" >>"{tmp_path}/git.log"
case "$1 $2" in "branch --show-current") echo main ;; esac
""")
    git.chmod(0o755)
    box.env["PATH"] = f"{git.parent}{os.pathsep}{box.env['PATH']}"
    calls = box.docker_calls()
    assert_failed(box.run("deploy.sh"), "infisical can't read /loam; run 'infisical login'")
    assert "pull" not in (tmp_path / "git.log").read_text() and box.docker_calls() == calls  # no backup, build or tag

    del box.env["FAKE_INFISICAL_LOGGED_OUT"]  # logged in again: Infisical, as before
    result = box.run("claude-token.sh", input=CLAUDE_TOKEN + "\n")
    assert_ok(result)
    assert "stored in /loam/integrations" in last_line(result) and (box.tmp / "infisical" / "loam" / "integrations" / "CLAUDE_CODE_OAUTH_TOKEN").exists()
    assert not box.dotenv.exists()


def test_infisical_init_links_the_checkout_and_makes_the_loam_folder(dotenv):
    (dotenv.tmp / "infisical" / "loam").rmdir()
    linked = dotenv.checkout / ".infisical.json"
    assert_failed(dotenv.run("infisical-init.sh", "bce6-not-an-id"), "'bce6-not-an-id' isn't a project id")
    dotenv.env["FAKE_INFISICAL_LOGGED_OUT"] = "1"
    assert_failed(dotenv.run("infisical-init.sh", INFISICAL_PROJECT), f"infisical can't read the project {INFISICAL_PROJECT}: run 'infisical login'")
    assert not linked.exists()  # checked before anything is written
    del dotenv.env["FAKE_INFISICAL_LOGGED_OUT"]
    result = dotenv.run("infisical-init.sh", INFISICAL_PROJECT)
    assert_ok(result)
    assert json.loads(linked.read_text())["workspaceId"] == INFISICAL_PROJECT and "Created the Infisical folder /loam." in result.stdout
    assert (dotenv.tmp / "infisical" / "loam").is_dir()
    again = dotenv.run("infisical-init.sh", INFISICAL_PROJECT)
    assert_ok(again)
    assert "names it already; kept" in again.stdout
    other = "11111111-2222-4333-8444-555555555555"
    assert_failed(dotenv.run("infisical-init.sh", other), f"'.infisical.json names the project {INFISICAL_PROJECT}. Replace it with {other}?'")
    assert_ok(dotenv.run("infisical-init.sh", other, "--yes"))
    assert json.loads(linked.read_text())["workspaceId"] == other

    assert_ok(dotenv.run("claude-token.sh", input=CLAUDE_TOKEN + "\n"))  # linked: Infisical from now on
    assert (dotenv.tmp / "infisical" / "loam" / "integrations" / "CLAUDE_CODE_OAUTH_TOKEN").read_text() == CLAUDE_TOKEN
    assert not dotenv.dotenv.exists()


YAML_PROJECT = "22222222-3333-4444-8555-666666666666"


def link_yaml(box: Box, project_id: str) -> None:
    """The checkout linked as newer infisical CLIs' `infisical init` links it: .infisical.yaml, which they read before
    a legacy .infisical.json (Infisical/cli, packages/util/config.go)."""
    (box.checkout / ".infisical.yaml").write_text(f"version: 1\ngeneral: {{}}\nsecrets-management:\n    project-id: {project_id}\n")


@pytest.mark.parametrize("files, linked, project", [
    ({".infisical.json"}, ".infisical.json", INFISICAL_PROJECT),
    ({".infisical.yaml"}, ".infisical.yaml", YAML_PROJECT),
    ({".infisical.json", ".infisical.yaml"}, ".infisical.yaml", YAML_PROJECT),  # the CLI reads the YAML one then
    (set(), None, None),
])
def test_infisical_yaml_or_json_links_the_checkout_and_yaml_comes_first(box, files, linked, project):
    if ".infisical.json" not in files:
        (box.checkout / ".infisical.json").unlink()
    if ".infisical.yaml" in files:
        link_yaml(box, YAML_PROJECT)
    result = lib(box, 'printf "%s|%s|" "$(infisical_config || echo none)" "$(infisical_project)"; need_secrets; printf %s "$SECRETS"')
    assert result.returncode == 0, result.stderr
    assert result.stdout == (f"{linked}|{project}|infisical" if linked else "none||env")

    (box.tmp / "networks-loam").write_text("checkout_default\nsecrets-net\n")
    (box.tmp / "ps").write_text("secrets-infisical\tinfisical/infisical:v0.1\n")
    (box.tmp / "networks-secrets-infisical").write_text("secrets-net\n")
    result = box.run("infisical-identity.sh", input="client-id\nclient-secret\n")
    if linked:
        assert_ok(result)
        assert (box.tmp / "infisical" / "loam" / "INFISICAL_PROJECT_ID").read_text() == project
    else:
        assert_failed(result, "this checkout isn't linked to Infisical; run scripts/infisical-init.sh")


def test_infisical_init_relinks_through_the_yaml_file_by_its_project_id_alone(box):
    """Beside a legacy .infisical.json the CLI ignores, the YAML one is the link: kept, and only its project id replaced
    there. Its domain is the Infisical server the CLI talks to, so a rewritten file would move every later script."""
    legacy = (box.checkout / ".infisical.json").read_text()
    linked = box.checkout / ".infisical.yaml"
    linked.write_text("version: 1\ngeneral:\n    domain: https://infisical.example.org\nsecrets-management:\n"
                      f'    project-id: "{YAML_PROJECT}"  # quoted, as by hand\n    environment: prod\n')
    result = box.run("infisical-init.sh", YAML_PROJECT)
    assert_ok(result)
    assert ".infisical.yaml names it already; kept" in result.stdout
    other = "11111111-2222-4333-8444-555555555555"
    assert_failed(box.run("infisical-init.sh", other), f"'.infisical.yaml names the project {YAML_PROJECT}. Replace it with {other}?'")
    result = box.run("infisical-init.sh", other, "--yes")
    assert_ok(result)
    assert "Wrote the project id into .infisical.yaml." in result.stdout
    assert yaml.safe_load(linked.read_text()) == {"version": 1, "general": {"domain": "https://infisical.example.org"},
                                                  "secrets-management": {"project-id": other, "environment": "prod"}}
    assert (box.checkout / ".infisical.json").read_text() == legacy
    assert not list(box.checkout.glob(".infisical.yaml.*"))  # no temporary file left

    no_space = f"version: 1\nsecrets-management:\n    project-id:{YAML_PROJECT}\n"
    assert yaml.safe_load(no_space)["secrets-management"] == f"project-id:{YAML_PROJECT}"  # one plain value: no id
    for text in (no_space, "version: 1\ngeneral:\n    domain: https://infisical.example.org\n"):
        linked.write_text(text)
        assert lib(box, 'printf %s "$(infisical_project)"').stdout == ""
        assert_failed(box.run("infisical-init.sh", YAML_PROJECT, "--yes"),
                      f"couldn't find the project id in .infisical.yaml to replace; set secrets-management.project-id in it to {YAML_PROJECT} by hand")
        assert linked.read_text() == text


def test_infisical_init_relinks_a_legacy_json_file_by_its_project_id_alone(box):
    linked = box.checkout / ".infisical.json"
    kept = {"domain": "https://infisical.example.org/api", "defaultEnvironment": "", "gitBranchToEnvironmentMapping": None}
    linked.write_text(json.dumps({"workspaceId": INFISICAL_PROJECT, **kept}, indent=4))
    other = "11111111-2222-4333-8444-555555555555"
    result = box.run("infisical-init.sh", other, "--yes")
    assert_ok(result)
    assert "Wrote the project id into .infisical.json." in result.stdout
    assert json.loads(linked.read_text()) == {"workspaceId": other, **kept}
    linked.write_text(json.dumps(kept))
    assert_failed(box.run("infisical-init.sh", other, "--yes"),
                  f"couldn't find the project id in .infisical.json to replace; set workspaceId in it to {other} by hand")
    assert json.loads(linked.read_text()) == kept


def test_linking_to_infisical_then_first_start_moves_the_totp_key_never_makes_a_new_one(dotenv):
    assert lib(dotenv, 'set_secret /loam LOAM_TOTP_KEY "$VALUE"; set_secret /loam/integrations OTHER x-1', VALUE="the-key-0123456789").returncode == 0
    result = dotenv.run("infisical-init.sh", INFISICAL_PROJECT)
    assert_ok(result)
    assert "LOAM_TOTP_KEY is in .env: run scripts/first-start.sh next, which moves it into Infisical" in result.stdout
    assert "Other secrets in .env still reach loam" in result.stdout

    result = dotenv.run("first-start.sh", "--yes")
    assert_ok(result)
    assert "Moved LOAM_TOTP_KEY from .env to Infisical." in result.stdout and "the-key" not in result.stdout + result.stderr
    assert (dotenv.tmp / "infisical" / "loam" / "LOAM_TOTP_KEY").read_text() == "the-key-0123456789"
    assert not env_lines(dotenv, "LOAM_TOTP_KEY") and env_lines(dotenv, "OTHER") and mode(dotenv.dotenv) == 0o600
    assert "kept as it is" in dotenv.run("first-start.sh", "--yes").stdout  # again: the same key
    assert (dotenv.tmp / "infisical" / "loam" / "LOAM_TOTP_KEY").read_text() == "the-key-0123456789"


def test_without_infisical_first_start_makes_the_key_once_and_says_to_back_up_env(dotenv):
    (dotenv.tmp / "images").write_text("")  # a first start: no loam:local yet, so it's built
    result = dotenv.run("first-start.sh", "--yes")
    assert_ok(result)
    assert "Back up .env somewhere safe: losing LOAM_TOTP_KEY locks you out of TOTP and the held logins." in result.stdout
    assert "loam reads it when it next starts" not in result.stdout  # it starts right after
    key = dotenv_value(dotenv, "LOAM_TOTP_KEY")
    assert key not in result.stdout + result.stderr and "docker compose --profile core --profile runners -f compose.yml up -d --build" in dotenv.docker_calls()
    calls = len(dotenv.docker_calls().splitlines())
    assert_ok(dotenv.run("first-start.sh", "--yes"))  # again: on the image the first start built
    assert [c for c in dotenv.docker_calls().splitlines()[calls:] if " up " in c] == [
        "docker compose --profile core --profile runners -f compose.yml up -d --no-build"]
    assert dotenv_value(dotenv, "LOAM_TOTP_KEY") == key


def test_env_lines_the_helpers_dont_own_stop_them_and_a_cut_short_write_leaves_nothing(dotenv):
    dotenv.dotenv.write_text("SECRET_X = 'by hand'\r\n")
    result = lib(dotenv, 'set_secret /loam/integrations SECRET_X "$VALUE"', VALUE="new-value")
    assert_failed(result, "line 1 of .env sets SECRET_X in a form the scripts don't write")
    result = lib(dotenv, "delete_secret /loam/integrations SECRET_X")
    assert_failed(result, "line 1 of .env sets SECRET_X in a form the scripts don't write")
    assert "Removed" not in result.stdout and dotenv.dotenv.read_bytes() == b"SECRET_X = 'by hand'\r\n"

    dotenv.dotenv.write_text("A='1'\n")  # the write stops halfway (a full disk): its temporary file goes with the script
    result = lib(dotenv, 'mv() { return 1; }; set_secret /loam/integrations B "$VALUE"', VALUE="2-value")
    assert result.returncode != 0 and dotenv.dotenv.read_text() == "A='1'\n"
    assert sorted(p.name for p in dotenv.checkout.glob(".env*")) == [".env"]


def test_compose_hands_loam_its_env_file_and_the_scripts_make_one(box, live):
    compose = (ROOT / "compose.yml").read_text()
    assert "    env_file: .env\n    environment:\n      LOAM_TIMEZONE" in compose  # loam's service only
    assert compose.count("env_file:") == 1
    assert ".env.*" in (ROOT / ".dockerignore").read_text() and "\n.env\n" in (ROOT / ".dockerignore").read_text()
    assert_ok(box.run("up.sh"))  # with Infisical too, as compose needs the file
    assert box.dotenv.read_text() == "" and mode(box.dotenv) == 0o600


def test_first_start_stops_on_a_hand_edited_totp_key_or_two_that_differ_and_init_names_only_other_secrets(dotenv):
    """A hand-edited key isn't read, so scripts/first-start.sh would make a new one in Infisical that wins; Infisical and .env each
    holding a different key starts loam with Infisical's, silently; and the "other secrets" line is for other secrets."""
    assert lib(dotenv, 'set_secret /loam LOAM_TOTP_KEY "$VALUE"', VALUE="the-env-key-0123456789").returncode == 0
    result = dotenv.run("infisical-init.sh", INFISICAL_PROJECT)
    assert_ok(result)
    assert "LOAM_TOTP_KEY is in .env" in result.stdout and "Other secrets in .env" not in result.stdout  # the key alone

    assert lib(dotenv, 'set_secret /loam LOAM_TOTP_KEY "$VALUE"', VALUE="the-infisical-key-0123").returncode == 0  # linked: Infisical's
    calls = dotenv.docker_calls()
    result = dotenv.run("first-start.sh", "--yes")
    assert_failed(result, "Infisical's /loam and .env each hold a LOAM_TOTP_KEY, and they differ")
    assert "key-0123" not in result.stdout + result.stderr and "compose" not in dotenv.docker_calls()[len(calls):]  # nothing started
    assert (dotenv.tmp / "infisical" / "loam" / "LOAM_TOTP_KEY").read_text() == "the-infisical-key-0123"
    assert dotenv_value(dotenv, "LOAM_TOTP_KEY") == "the-env-key-0123456789"  # both kept, for you to choose

    (dotenv.tmp / "infisical" / "loam" / "LOAM_TOTP_KEY").unlink()
    dotenv.dotenv.write_text("LOAM_TOTP_KEY = 'by-hand-key-0123456789'\n")
    result = dotenv.run("first-start.sh", "--yes")
    assert_failed(result, "line 1 of .env sets LOAM_TOTP_KEY in a form the scripts don't write")
    assert not (dotenv.tmp / "infisical" / "loam" / "LOAM_TOTP_KEY").exists()  # no new key made over it


# --- Honcho's upgrade, and memory's export and eval -------------------------------------------------------

HONCHO_DOCKER = r"""
import json, os, subprocess, sys
root = os.environ["FAKE_HONCHO"]
state_file = os.path.join(root, "state.json")
state = json.load(open(state_file))
args = sys.argv[1:]
open(os.path.join(root, "calls.log"), "a").write(" ".join(args) + "\n")
CONTAINERS = {"api": "honcho-api", "deriver": "honcho-deriver-1", "database": "honcho-database-1", "redis": "honcho-redis-1"}
def save(): json.dump(state, open(state_file, "w"))
def out(text): sys.stdout.write(text); sys.exit(0)
def tag(): return subprocess.run(["git", "-C", state["source"], "describe", "--tags", "--exact-match"], capture_output=True, text=True).stdout.strip()
if args[0] == "image":
    out("ghcr.io/plastic-labs/honcho@sha256:feed\n" if "RepoDigests" in " ".join(args) else "PATH=/usr/local/bin:/usr/bin\nLANG=C.UTF-8\n")
if args[0] == "inspect":
    if args[-1] not in CONTAINERS.values(): sys.exit("Error: No such object: " + args[-1])
    fmt = args[args.index("-f") + 1] if "-f" in args else ""
    if not fmt: out("[]")
    if fmt == "{{.State.Running}} {{.RestartCount}}":  # the deriver: steady, or restarting all the time
        state["restarts"] = state.get("restarts", 0) + bool(state.get("deriver_crashes")); save(); out(f"true {state['restarts']}\n")
    if "State.Running" in fmt: out("true\n")
    if fmt == "{{.Image}}": out("sha256:honcho\n")
    if "Config.Env" in fmt: out("".join(f"{k}={v}\n" for k, v in state["env"].items()))
    if "Config.Labels" in fmt: out(state["labels"].get(fmt.split('"')[1], "") + "\n")
    sys.exit("fake docker: inspect " + fmt)
if args[0] == "compose":
    verb = next(a for a in args[1:] if a in ("config", "stop", "start", "build", "up", "run"))
    if verb == "config":
        if state.get("config_fails"): sys.exit("env file /deploy/honcho.env not found")  # settings a deploy pipeline gives compose
        out(json.dumps({"services": state["services"]}))
    if verb == "build":
        if state.get("build_fails") or state.get("build_fails_at") == tag(): sys.exit("build failed")
        state["built"] = tag()
    if verb == "stop": state["up"] = False
    if verb == "start": state["up"] = True
    if verb == "run" and state.get("settings_fail"): sys.exit("pydantic_core.ValidationError: 1 validation error for AppSettings")
    if verb == "up":
        state["up"] = True
        state["running"] = state["built"] if state["mode"] == "build" else open(state["compose_file"]).read().split("honcho:")[1].split()[0]
    save()
    sys.exit(0)
if args[0] == "ps":
    out(CONTAINERS.get([a for a in args if a.startswith("label=com.docker.compose.service=")][0].split("=", 2)[2], "") + "\n")
if args[0] == "pull": sys.exit(0)
if args[0] == "logs": out("the log\n")
if args[0] == "exec":
    rest, i = [], 1
    while args[i].startswith("-"):
        i += 2 if args[i] == "-e" else 1
    container, command = args[i], args[i + 1:]
    if command[0] == "python" and "-c" in command and "openapi.json" in command[2]:
        out(state["running"].lstrip("v") + "\n")
    if command[0] == "python":  # with the container's environment
        os.execve(sys.executable, [sys.executable, *command[1:]], {**state["env"], "PATH": os.environ["PATH"], "LANG": "C.UTF-8"})
    if command[0] == "psql":
        out("0\n" if "pg_terminate_backend" in command[-1] else f"{state.get('messages_bytes', 1000)}|5000|/var/lib/postgresql/data\n")
    if command[0] == "df": out(f"Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/x 1 1 {state.get('db_free_kb', 10 ** 8)} 1% /\n")
    if command[0] == "pg_dump":
        if state.get("pg_dump_fails"): sys.exit("pg_dump: error: connection refused")
        out("PGDMP fake dump of " + command[command.index("-d") + 1])
    if command[0] == "pg_restore" and "-l" in command:
        sys.exit(0 if sys.stdin.read().startswith("PGDMP") else 1)
    if command[0] == "pg_restore":
        if state.pop("restore_fails", False): save(); sys.exit("pg_restore: error: could not execute query")  # once
        state["restored"] = sys.stdin.read(); save(); sys.exit(0)
    if command[0] == "redis-cli":
        state["flushed"], state["flushed_auth"] = command, os.environ.get("REDISCLI_AUTH"); save(); out("OK\n")
sys.exit("fake docker: " + " ".join(args))
"""


def git(*args, cwd=None) -> str:
    return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "advice.detachedHead=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def honcho_host(box):
    """The host where Honcho runs: its API container `honcho-api`, started by compose from a checkout of its repository
    at v3.0.11 (the fake docker above), with v3.5.0 to fetch from its origin."""
    root = box.tmp / "honcho"
    (root / "bin").mkdir(parents=True)
    origin, source = root / "origin", root / "source"
    git("init", "-q", "-b", "main", str(origin))
    for t in ("v3.0.11", "v3.5.0"):
        (origin / "VERSION").write_text(t)
        git("add", "VERSION", cwd=origin)
        git("commit", "-q", "-m", t, cwd=origin)
        git("tag", t, cwd=origin)
    git("clone", "-q", str(origin), str(source))
    git("checkout", "-q", "v3.0.11", cwd=source)
    git("tag", "-d", "v3.5.0", cwd=source)  # fetched by the upgrade
    compose = root / "docker-compose.yml"
    compose.write_text("services: {}\n")
    env = {"AUTH_JWT_SECRET": "not-shown", "DB_CONNECTION_URI": "postgresql+psycopg://postgres:postgres@database:5432/postgres",
           "CACHE_URL": "redis://:cache-secret@redis:6379/0?suppress=true", "LANGFUSE_EXPORTER_MODE": "exporter"}
    state = {"source": str(source), "mode": "build", "running": "v3.0.11", "built": "v3.0.11", "compose_file": str(compose),
             "labels": {"com.docker.compose.project": "homelab", "com.docker.compose.project.working_dir": str(root),
                        "com.docker.compose.project.config_files": str(compose), "com.docker.compose.service": "api"},
             "env": env,
             "services": {"api": {"build": {"context": str(source)}, "environment": dict.fromkeys(env, "set")},
                          "deriver": {"build": {"context": str(source)}},
                          "mcp": {"build": {"context": str(source / "mcp")}}, "database": {"image": "pgvector/pgvector:pg15"},
                          "redis": {"image": "redis:8.2"}}}
    (root / "state.json").write_text(json.dumps(state))
    (root / "docker.py").write_text(HONCHO_DOCKER)
    shim = root / "bin" / "docker"
    shim.write_text(f'#!/bin/sh\nexec "$FAKE_PYTHON" {root / "docker.py"} "$@"\n')
    shim.chmod(0o755)
    box.env.update(PATH=f"{root / 'bin'}{os.pathsep}{box.env['PATH']}", FAKE_HONCHO=str(root), HONCHO_UPGRADE_STEADY="0")
    return root


def honcho_state(root, **changes) -> dict:
    state = json.loads((root / "state.json").read_text()) | changes
    (root / "state.json").write_text(json.dumps(state))
    return state


def honcho_calls(root) -> str:
    log = root / "calls.log"
    return log.read_text() if log.exists() else ""


def stopped(root) -> bool:
    return " stop api deriver" in honcho_calls(root)


def test_honcho_upgrade_builds_before_it_stops_backs_up_and_rollback_puts_everything_back_once(box, honcho_host):
    source = honcho_host / "source"
    result = box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")
    assert_ok(result)
    sha = git("rev-parse", "v3.5.0", cwd=source)
    assert last_line(result).startswith(f"OK: Honcho is at v3.5.0 ({sha}); the whole database as it was before is in ")
    assert git("describe", "--tags", "--exact-match", cwd=source) == "v3.5.0"
    assert "Note: LANGFUSE_EXPORTER_MODE is ignored by v3.5.0" in result.stdout
    calls = honcho_calls(honcho_host)
    order = ["build api deriver", "run --rm --no-deps --entrypoint /app/.venv/bin/python api -c import src.config", "stop api deriver",
             "exec honcho-database-1 pg_dump -U postgres -d postgres -Fc", "up -d api deriver"]
    assert [calls.index(c) for c in order] == sorted(calls.index(c) for c in order) and "mcp" not in calls
    dumps = list(box.backups.glob("honcho-v3.0.11-*.dump"))
    assert len(dumps) == 1 and dumps[0].read_text() == "PGDMP fake dump of postgres" and oct(dumps[0].stat().st_mode)[-3:] == "600"
    last = (box.backups / "honcho-upgrade.last").read_text()
    assert f"from=v3.0.11\nto=v3.5.0\nfetched={sha}\nmode=build\n" in last and "db_service=database\n" in last
    assert "honcho-database-1" not in last and "cache-secret" not in last  # resolved again at rollback; no secret kept

    assert last_line(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")) == "OK: Honcho is at v3.5.0 already; nothing to do"
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.0.11"), "v3.0.11 is older than v3.5.0: only --rollback goes back")

    result = box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api")
    assert_ok(result)
    assert last_line(result) == f"OK: Honcho is back at v3.0.11, with the database as it was in {dumps[0]}"
    assert re.search(r"made \d{4}-\d\d-\d\d \d\d:\d\d \(0 h 0 min ago\)", result.stdout)
    state = honcho_state(honcho_host)
    assert git("describe", "--tags", "--exact-match", cwd=source) == "v3.0.11" and state["running"] == "v3.0.11"
    assert state["restored"] == "PGDMP fake dump of postgres" and state["flushed"] == ["redis-cli", "-n", "0", "FLUSHDB"]
    assert state["flushed_auth"] == "cache-secret" and "cache-secret" not in honcho_calls(honcho_host)  # never an argument
    calls = honcho_calls(honcho_host)
    assert "pg_terminate_backend" in calls and "pg_restore -U postgres --clean --if-exists --create --exit-on-error -d template1" in calls
    assert not (box.backups / "honcho-upgrade.last").exists() and len(list(box.backups.glob("honcho-upgrade.last.rolled-back-*"))) == 1

    (honcho_host / "calls.log").unlink()
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api"), "there's no upgrade to roll back")
    assert not stopped(honcho_host)


def test_a_rollback_refuses_when_honcho_isnt_at_the_upgrades_release_any_more(box, honcho_host):
    assert_ok(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"))
    git("checkout", "-q", "v3.0.11", cwd=honcho_host / "source")  # moved by hand since
    (honcho_host / "calls.log").unlink()
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api"), "Honcho isn't at v3.5.0 any more")
    assert not stopped(honcho_host) and "restored" not in honcho_state(honcho_host)


def test_honcho_upgrade_on_a_pulled_image_sets_the_new_tag_in_the_compose_file_and_back(box, honcho_host):
    state = honcho_state(honcho_host)
    compose = honcho_host / "docker-compose.yml"
    image = "ghcr.io/plastic-labs/honcho:v3.0.11"
    compose.write_text(f"services:\n  api:\n    image: {image}\n  deriver:\n    image: {image}\n  mcp:\n    image: other:v3.0.11\n")
    honcho_state(honcho_host, mode="image", services={"api": {"image": image, "environment": state["services"]["api"]["environment"]},
                                                      "deriver": {"image": image}, "mcp": {"image": "other:v3.0.11"},
                                                      "database": {"image": "pgvector/pgvector:pg15"}})
    result = box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")
    assert_ok(result)
    assert "(ghcr.io/plastic-labs/honcho@sha256:feed)" in last_line(result)
    assert compose.read_text().count("ghcr.io/plastic-labs/honcho:v3.5.0") == 2 and "other:v3.0.11" in compose.read_text()
    copies = list(box.backups.glob("docker-compose.yml.before-v3.5.0-*"))
    assert len(copies) == 1 and copies[0].read_text().count(image) == 2
    calls = honcho_calls(honcho_host)
    assert "pull ghcr.io/plastic-labs/honcho:v3.5.0" in calls and " build api" not in calls and "up -d api deriver" in calls
    assert calls.index(" run --rm --no-deps") < calls.index(" stop api deriver")  # the release's settings check, on its image
    assert_ok(box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api"))
    assert compose.read_text().count(image) == 2


@pytest.mark.parametrize("args, why", [(("honcho-api", "3.5.0"), "3.5.0 isn't a v3 release tag"), (("honcho-api",), "give Honcho's API container"),
                                       (("honcho-api", "v4.0.0"), "v4.0.0 isn't a v3 release tag"),
                                       (("nothing-here", "v3.5.0"), "there's no container nothing-here here"),
                                       (("honcho-api", "v3.9.9"), "there's no release v3.9.9 in Honcho's repository; nothing was changed")])
def test_honcho_upgrade_refuses_before_it_stops_anything(box, honcho_host, args, why):
    assert_failed(box.run("honcho-upgrade.sh", "--yes", *args), why)
    assert not stopped(honcho_host) and git("describe", "--tags", cwd=honcho_host / "source") == "v3.0.11"


@pytest.mark.parametrize("change, why", [
    ({"build_fails": True}, "building v3.5.0 failed (above); "),
    ({"settings_fail": True}, "v3.5.0 can't load Honcho's settings (above); fix them in Honcho's settings and run this again. Nothing was changed"),
    ({"db_free_kb": 1}, "the database's disk has 0 MB free; the new message index needs about"),
])
def test_honcho_upgrade_changes_nothing_when_the_release_wont_build_load_or_fit(box, honcho_host, change, why):
    honcho_state(honcho_host, messages_bytes=10 ** 7, **change)
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"), why)
    state = honcho_state(honcho_host)
    assert not stopped(honcho_host) and git("describe", "--tags", "--exact-match", cwd=honcho_host / "source") == "v3.0.11"
    assert state["built"] == "v3.0.11" and state["running"] == "v3.0.11" and not (box.backups / "honcho-upgrade.last").exists()


def test_honcho_upgrade_starts_the_old_version_again_when_the_backup_fails(box, honcho_host):
    honcho_state(honcho_host, pg_dump_fails=True)
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"), "the backup failed (above); Honcho is started again at v3.0.11")
    state = honcho_state(honcho_host)
    assert stopped(honcho_host) and state["running"] == state["built"] == "v3.0.11"
    assert git("describe", "--tags", "--exact-match", cwd=honcho_host / "source") == "v3.0.11"
    assert not (box.backups / "honcho-upgrade.last").exists() and not list(box.backups.glob("*.partial"))


def test_with_the_old_build_failing_too_honcho_stays_stopped_and_the_message_says_so(box, honcho_host):
    honcho_state(honcho_host, pg_dump_fails=True, build_fails_at="v3.0.11")
    result = box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")
    assert_failed(result, "the backup failed (above); then going back to v3.0.11's checkout and build failed (above). Honcho is STOPPED")
    assert "don't start it until v3.0.11 is rebuilt. Run: git -C " in result.stderr and "started again" not in result.stderr
    assert f"docker compose -p homelab --project-directory {honcho_host} -f {honcho_host / 'docker-compose.yml'} build api deriver" in result.stderr
    calls = honcho_calls(honcho_host)
    assert honcho_state(honcho_host)["up"] is False and " up -d" not in calls and " start api" not in calls


def test_a_rollback_whose_restore_fails_is_finished_by_the_same_command(box, honcho_host):
    assert_ok(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"))
    honcho_state(honcho_host, restore_fails=True)
    result = box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api")
    assert_failed(result, "pg_restore failed (above); Honcho is stopped, its database maybe half restored. once that's fixed, run the same command again")
    assert git("describe", "--tags", "--exact-match", cwd=honcho_host / "source") == "v3.5.0" and honcho_state(honcho_host)["up"] is False
    result = box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api")
    assert_ok(result)
    state = honcho_state(honcho_host)
    assert state["restored"] == "PGDMP fake dump of postgres" and state["running"] == "v3.0.11" and state["up"] is True


def test_a_rollback_that_stopped_after_the_move_resumes_without_restoring_again(box, honcho_host):
    assert_ok(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"))
    honcho_state(honcho_host, build_fails_at="v3.0.11")  # the start's build fails, after the restore and the move
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api"), "Honcho didn't come back at v3.0.11 (above)")
    assert git("describe", "--tags", "--exact-match", cwd=honcho_host / "source") == "v3.0.11"
    honcho_state(honcho_host, build_fails_at=None)
    result = box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api")
    assert_ok(result)
    assert "the database was restored\nalready (moved=" in result.stdout and honcho_state(honcho_host)["running"] == "v3.0.11"
    assert honcho_calls(honcho_host).count("pg_restore -U") == 1  # once, by the first run; the rerun only moved and started


def test_a_stale_move_note_with_honcho_moved_by_hand_restores_nothing_and_only_starts_it(box, honcho_host):
    assert_ok(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"))
    with (box.backups / "honcho-upgrade.last").open("a") as state:
        state.write("moved=1700000000\n")
    git("checkout", "-q", "v3.0.11", cwd=honcho_host / "source")
    (honcho_host / "calls.log").unlink()
    assert_ok(box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api"))
    calls = honcho_calls(honcho_host)
    assert "pg_restore -U" not in calls and "pg_terminate_backend" not in calls and "redis-cli" not in calls
    assert " stop api" not in calls and "up -d api deriver" in calls and honcho_state(honcho_host)["running"] == "v3.0.11"


def test_honcho_upgrade_steady_must_be_whole_seconds(box, honcho_host):
    box.env["HONCHO_UPGRADE_STEADY"] = "1.5"
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"), "HONCHO_UPGRADE_STEADY must be whole seconds, not 1.5")


def test_a_deriver_that_keeps_restarting_fails_the_upgrade_and_says_how_to_roll_back(box, honcho_host):
    honcho_state(honcho_host, deriver_crashes=True)
    result = box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")
    assert_failed(result, "Honcho didn't come up as 3.5.0 (above). Roll back with: scripts/honcho-upgrade.sh --rollback --dir")
    assert "deriver (honcho-deriver-1) is \"true 2\" (running, restarts)" in result.stderr


def test_honcho_upgrade_stops_for_summary_caps_the_new_version_wouldnt_start_with(box, honcho_host):
    state = honcho_state(honcho_host)
    state["env"]["SUMMARY_MODEL_CONFIG__MAX_OUTPUT_TOKENS"] = state["services"]["api"]["environment"]["SUMMARY_MODEL_CONFIG__MAX_OUTPUT_TOKENS"] = "4000"
    honcho_state(honcho_host, **state)
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0"),
                  "SUMMARY_MODEL_CONFIG__MAX_OUTPUT_TOKENS is 4000 in Honcho's settings, below its summary caps (short 1500, long 6000")
    assert not stopped(honcho_host)
    assert_failed(box.run("honcho-upgrade.sh", "--yes", "--rollback", "honcho-api"), "there's no upgrade to roll back")


def test_honcho_upgrade_stops_when_compose_here_wouldnt_give_honcho_its_settings(box, honcho_host):
    state = honcho_state(honcho_host)
    del state["services"]["api"]["environment"]["AUTH_JWT_SECRET"]  # injected by a wrapper when Honcho was started
    honcho_state(honcho_host, **state)
    result = box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")
    assert_failed(result, "Honcho runs with settings that docker compose here wouldn't give it: AUTH_JWT_SECRET. Was it started")
    assert "If a deploy pipeline owns Honcho's compose file, upgrade Honcho there instead, as that pipeline does it. Nothing was changed" in result.stderr
    assert "not-shown" not in result.stdout + result.stderr and not stopped(honcho_host)


def test_honcho_upgrade_points_to_the_pipeline_when_compose_cant_read_honchos_project(box, honcho_host):
    honcho_state(honcho_host, config_fails=True)
    result = box.run("honcho-upgrade.sh", "--yes", "honcho-api", "v3.5.0")
    assert_failed(result, "docker compose couldn't read Honcho's project homelab (above). If a deploy pipeline owns Honcho's compose file, "
                          "upgrade Honcho there instead, as that pipeline does it. Nothing was changed")
    calls = honcho_calls(honcho_host)
    assert not stopped(honcho_host) and "pg_dump" not in calls and " build " not in calls and "pull " not in calls
    assert not list(box.backups.glob("honcho-*.dump")) and not (box.backups / "honcho-upgrade.last").exists()
    assert honcho_state(honcho_host)["built"] == "v3.0.11" and git("describe", "--tags", "--exact-match", cwd=honcho_host / "source") == "v3.0.11"


def test_memory_usage_counts_from_loams_records_alone(box):
    """docs/OPERATIONS.md L15: Honcho isn't needed, so it works with memory not set up."""
    assert_failed(box.run("memory-usage.sh", "0"), "DAYS is a number from 1 to 366, not 0")
    assert_failed(box.run("memory-usage.sh", "two"), "DAYS is a number from 1 to 366, not two")
    assert_failed(box.run("memory-usage.sh", "7", "8"), "one number of days at most")
    assert_ok(box.run("memory-usage.sh"))
    assert last_line(box.run("memory-usage.sh", "30")) == "OK: no runs ended in the last 30 days; nothing to count"


def test_memory_export_and_eval_need_memory_set_up_and_write_nothing(box):
    target = box.tmp / "memories.json"
    assert_failed(box.run("memory-export.sh"), "say where the export goes")
    assert_failed(box.run("memory-export.sh", str(box.tmp / "memories.txt")), f"{box.tmp / 'memories.txt'} must end .json or .csv")
    result = box.run("memory-export.sh", str(target))
    assert_failed(result, "loam memory export failed; nothing was written. It said: loam: Memory isn't set up")
    assert not target.exists() and not list(box.tmp.glob("*.partial"))
    target.write_text("kept")
    assert_failed(box.run("memory-export.sh", str(target)), f"{target} is there already")

    questions, answers = box.tmp / "questions.json", box.tmp / "baseline"
    questions.write_text((ROOT / "docs" / "memory-eval-example.json").read_text())
    assert_failed(box.run("memory-eval.sh", str(questions)), "give the questions file and the folder")
    assert_failed(box.run("memory-eval.sh", str(box.tmp / "none.json"), str(answers)), "there's no file")
    result = box.run("memory-eval.sh", str(questions), str(answers))
    assert_failed(result, "the eval stopped")
    assert "Memory isn't set up" in result.stderr and list(answers.iterdir()) == []
    (answers / "answers.csv").write_text("earlier")
    assert_failed(box.run("memory-eval.sh", str(questions), str(answers)), f"{answers} isn't empty")


def eval_questions(box) -> Path:
    questions = box.tmp / "questions.json"
    questions.write_text((ROOT / "docs" / "memory-eval-example.json").read_text())
    return questions


def git_init(path: Path) -> None:
    subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x", "init", "-q", str(path)], check=True)


def test_memory_eval_refuses_a_folder_in_a_git_checkout_and_keeps_its_answers_for_you_alone(box):
    """docs/OPERATIONS.md L17: the answers are yours, so never in a repository: a .git in any folder above, a
    worktree's .git file, or reached through a link (scripts/lib.sh outside_git). tests/fake_bin/loam's eval stands in."""
    questions = eval_questions(box)
    repo = box.tmp / "notes"
    (repo / ".git").mkdir(parents=True)
    (box.tmp / "linked").symlink_to(repo)
    (box.tmp / "worktree").mkdir()
    (box.tmp / "worktree" / ".git").write_text("gitdir: /elsewhere\n")
    for inside, checkout in ((repo / "deep" / "run-1", repo), (box.tmp / "linked" / "run-1", repo), (box.tmp / "worktree" / "run-1", box.tmp / "worktree")):
        assert_failed(box.run("memory-eval.sh", str(questions), str(inside)), f"{inside} is inside a git checkout ({checkout})")
    assert sorted(p.name for p in repo.iterdir()) == [".git"] and not (box.tmp / "worktree" / "run-1").exists()

    box.env["FAKE_EVAL"] = "ok"
    answers = box.tmp / "baseline"
    result = box.run("memory-eval.sh", str(questions), str(answers))
    assert_ok(result)
    assert last_line(result) == f"OK: 1 answers to score in {answers}: answers.csv, then their totals in summary.csv"
    assert sorted(p.name for p in answers.iterdir()) == ["answers.csv", "run.json", "summary.csv"]
    assert stat.S_IMODE(answers.stat().st_mode) == 0o700 and stat.S_IMODE((answers / "answers.csv").stat().st_mode) == 0o600


def test_outside_git_takes_a_folder_in_a_repository_only_when_it_ignores_the_folder_and_its_files(box):
    """A home kept in git holds every folder under it, so a folder in a repository is taken when that repository
    ignores it and each file the script writes in it (made yet or not); never in loam's checkout, ignored or not; and
    outside any repository, as before."""
    questions = eval_questions(box)
    box.env["FAKE_EVAL"] = "ok"
    assert_ok(box.run("memory-eval.sh", str(questions), str(box.tmp / "plain" / "run-1")))  # no repository

    home = box.tmp / "home"
    git_init(home)
    run = home / "memory-eval" / "run-1"
    result = box.run("memory-eval.sh", str(questions), str(run))
    assert_failed(result, f"{run} is inside a git checkout ({home.resolve()}), your home's, which doesn't ignore it and all its files, so"
                          f" they could be committed. Either add this line to {home.resolve()}/.gitignore: /memory-eval/run-1/ ; or"
                          " give a folder outside your home, e.g. /Users/Shared/memory-eval on macOS, and chmod 700 it")
    assert not (home / "memory-eval").exists()
    (home / ".gitignore").write_text("/memory-eval/\n")
    result = box.run("memory-eval.sh", str(questions), str(run))  # not made yet
    assert result.returncode == 0 and (run / "answers.csv").is_file(), result.stderr
    assert_failed(box.run("memory-eval.sh", str(questions), str(run)), f"{run} isn't empty")  # there: taken, then not empty

    notes = box.tmp / "notes"
    git_init(notes)
    assert_failed(box.run("memory-eval.sh", str(questions), str(notes / "run-1")),
                  f"{notes / 'run-1'} is inside a git checkout ({notes.resolve()}), which doesn't ignore it and all its files: give a"
                  f" folder outside any repository, or add /run-1/ to {notes.resolve()}/.gitignore")
    # a `!` line takes a file, or the folder, back: ignoring the folder's parent's files isn't enough
    for lines, folder in (("me/*\n!me/answers.csv\n", notes / "me"), ("me/*\n!me/run-1/\n", notes / "me" / "run-1")):
        (notes / ".gitignore").write_text(lines)
        assert_failed(box.run("memory-eval.sh", str(questions), str(folder)), f"{folder} is inside a git checkout ({notes.resolve()})")
    # a folder ignored whole: git never looks inside it, so no `!` line takes a file back (git's own rule)
    (notes / ".gitignore").write_text("/drafts/\n!/drafts/answers.csv\n")
    assert_ok(box.run("memory-eval.sh", str(questions), str(notes / "drafts")))
    (notes / ".gitignore").write_text("me/*\n!me/answers.csv\n/me/\n")  # the line it says, last
    assert_ok(box.run("memory-eval.sh", str(questions), str(notes / "me")))
    # GIT_DIR naming another repository, one that ignores everything, changes nothing: the folder's own is asked
    (notes / ".git" / "info").mkdir(exist_ok=True)
    (notes / ".git" / "info" / "exclude").write_text("*\n")
    box.env.update(GIT_DIR=str(notes / ".git"), GIT_WORK_TREE=str(home))
    assert_failed(box.run("memory-eval.sh", str(questions), str(home / "elsewhere")), f"{home / 'elsewhere'} is inside a git checkout")
    del box.env["GIT_DIR"], box.env["GIT_WORK_TREE"]

    # git ignores memory-eval/ everywhere now, loam's checkout too: there it's refused all the same
    (box.tmp / "excludes").write_text("memory-eval/\n")
    box.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.excludesFile", GIT_CONFIG_VALUE_0=str(box.tmp / "excludes"))
    inside = box.checkout / "memory-eval"
    assert subprocess.run(["git", "-C", str(box.checkout), "check-ignore", "-q", f"{inside}/"], env=box.env).returncode == 0
    assert_failed(box.run("memory-eval.sh", str(questions), str(inside)),
                  f"{inside} is inside a git checkout ({box.checkout.resolve()}), loam's own")
    assert_ok(box.run("memory-eval.sh", str(questions), str(notes / "memory-eval")))


def test_memory_eval_keeps_no_link_the_container_sends(box):
    """The script unpacks the files it names only, and never a link: one to a file of yours would be chmod-ed and moved."""
    questions = eval_questions(box)
    (box.tmp / "yours").write_text("yours")
    box.env["FAKE_EVAL"] = str(box.tmp / "yours")
    answers = box.tmp / "baseline"
    assert_failed(box.run("memory-eval.sh", str(questions), str(answers)), "the eval's answers.csv is a link; nothing was kept")
    assert list(answers.iterdir()) == [] and (box.tmp / "yours").read_text() == "yours"


def test_memory_backfill_counts_first_asks_then_keeps_your_past_words_once(box, settings):
    """docs/OPERATIONS.md L14: loam's side only, no Honcho needed: the memory job sends them later (tests/test_memory.py)."""
    from loam import comments
    from loam.integrations import store

    assert_failed(box.run("memory-backfill.sh", "--since", "2026-9"), "--since wants a month, YYYY-MM, e.g. 2026-09, not '2026-9'")
    assert_failed(box.run("memory-backfill.sh", "--since"), "--since wants a month, YYYY-MM")
    result = box.run("memory-backfill.sh", "--dry-run")
    assert_failed(result, "loam couldn't count them (why is above); nothing was written")
    assert "Memory isn't set up" in result.stderr
    with closing(db.connect(settings.db_path)) as conn:
        assistant = agents.create(conn, {"name": "assistant", "description": "", "soul_md": "", "runtime": "claude-code", "model": "",
                                    "builtin_tools_json": "[]", "can_read": 0, "can_write": 1, "can_calendar": 0})["id"]
        memory_on = store.create_integration(conn, kind="honcho", name="Memory", permission="read", default_tags=[],
                                             config={"base_url": "http://honcho-api:8000"}, secret_refs={"api_key": "HONCHO_API_KEY"})
        goal, _ = goals.create(conn, {"title": "Plan", "horizon": "day", "date": box.today}, ME)
        said, _ = comments.add(conn, goal["id"], "@assistant have a look", ME)
        with db.write(conn):  # it reached assistant, before your words went to memory
            conn.execute("INSERT INTO inbox_item (agent_id, kind, goal_id, comment_id, author_id, chain_depth, excerpt, created_at) VALUES"
                         " (?, 'mention', ?, ?, 0, 0, '', ?)", (assistant, goal["id"], said["id"], said["created_at"]))
            conn.execute("UPDATE integration SET enabled = 1 WHERE id = ?", (memory_on["id"],))

    def kept() -> list[tuple]:
        with closing(db.connect(settings.db_path)) as conn:
            return [tuple(r) for r in conn.execute("SELECT ref, backfill FROM memory_message")]

    result = box.run("memory-backfill.sh", "--dry-run")
    assert_ok(result)
    assert "1 of your words reached an agent and aren't in memory yet:" in result.stdout and "  above standard: 0" in result.stdout
    assert last_line(result) == "OK: dry run: 1 of your words would go to memory; nothing was written" and kept() == []
    assert_failed(box.run("memory-backfill.sh"), "'Send these 1 words to memory? The memory job sends 50 every 30 s, and Honcho's deriver"
                                                 " works through them after' needs an answer: run it in a terminal, or pass --yes")
    assert kept() == []
    result = box.run("memory-backfill.sh", "--yes", "--since", f"{periods.today(settings.timezone, datetime.fromisoformat(said['created_at'])):%Y-%m}")  # its month, loam's
    assert_ok(result)
    assert last_line(result).startswith("OK: kept 1 of your words for memory, oldest first:") and kept() == [(f"comment:{said['id']}", 1)]
    result = box.run("memory-backfill.sh", "--yes")
    assert_ok(result)
    assert last_line(result) == "OK: nothing to send: every word of yours that reached an agent is in memory already" and len(kept()) == 1


def test_link_reading_sources_lists_asks_once_and_records_only_what_you_approve(box, settings):
    """docs/OPERATIONS.md J13, against a made-up notes base kept in loam and library (tests/test_note_reading.py: the matching)."""
    from loam import reading

    kept_in_loam(settings.db_path, {"A.md": "---\ntitle: A\nsources: [\"Thinking about base rates\"]\n---\nA.\n",
                                    "B.md": "# B\n### Source\n- On priors and posteriors, A. Writer\n",
                                    "C.md": "# C\n### Sources\n1. Notes on forecasting — example.org\n",
                                    "D.md": "# D\nCites nothing.\n"})
    with closing(db.connect(settings.db_path)) as conn:
        for title in ("Thinking about base rates", "On priors and posteriors", "Notes on forecasting"):
            reading.add_document(conn, datetime.now(UTC), title=title, html="<p>Made up.</p>")

    def linked() -> list[str]:
        with closing(db.connect(settings.db_path)) as conn:
            return [r[0] for r in conn.execute("SELECT path FROM note_reading ORDER BY id")]

    result = box.run("link-reading-sources.sh", input="n\n")
    assert_failed(result, "cancelled; nothing was recorded")
    assert "  2. Notes · B.md\n     cites \"On priors and posteriors, A. Writer\"\n     → On priors and posteriors (saved " in result.stdout
    assert "3 to record, 0 ambiguous\nRecord these 3 links? y records all, n none, or type the numbers to leave out (e.g. 3 7): " in result.stdout
    assert "fingerprint" not in result.stdout
    for answer in ("", "\n", "4", "two", "1 -2", ","):  # none, as EOF or an empty line; and what isn't an answer
        assert box.run("link-reading-sources.sh", input=answer).returncode == 1
    assert_failed(box.run("link-reading-sources.sh", input="4"), "there's no number 4 in the list; nothing was recorded")
    assert_failed(box.run("link-reading-sources.sh", "--yes"), "unknown argument: --yes")
    assert linked() == []
    result = box.run("link-reading-sources.sh", input="2")
    assert_ok(result)
    assert last_line(result) == "OK: recorded 2 links to your reading" and linked() == ["A.md", "C.md"]
    result = box.run("link-reading-sources.sh", input="y\n")
    assert_ok(result)
    assert last_line(result) == "OK: recorded 1 link to your reading" and linked() == ["A.md", "C.md", "B.md"]
    result = box.run("link-reading-sources.sh")
    assert_ok(result)
    assert last_line(result).startswith("OK: nothing to record: ") and len(linked()) == 3


KINDLE_FIXTURES = ROOT / "tests" / "fixtures" / "kindle"
KINDLE_PAGES = (("https://read.amazon.com/notebook", "library.html"),
                ("https://read.amazon.com/notebook?asin=B0KINDLE02&contentLimitState=", "garden-1.html"))


def kindle_check_file(box: Box, *pages: tuple[str, str], name: str = "loam-kindle-check.json") -> Path:
    """What the extension's Options → Check saves in your downloads."""
    downloads = box.tmp / "home" / "Downloads"
    downloads.mkdir(exist_ok=True)
    path = downloads / name
    path.write_text(json.dumps({"via": "background", "pages": [{"url": u, "html": (KINDLE_FIXTURES / f).read_text()} for u, f in pages]}))
    return path


def test_kindle_extension_runs_only_where_loam_runs(box):
    box.state("missing")  # the Mac with the browser: no loam there, and scripts/up.sh would start an empty one
    for args in ((), ("--check",)):
        assert_failed(box.run("kindle-extension.sh", *args), "loam isn't running here: run this where loam runs (docs/OPERATIONS.md J11)")
    (box.tmp / "daemon-down").touch()  # loam's machine with Docker stopped: no container shows there either
    assert_failed(box.run("kindle-extension.sh"), "Docker isn't running here: start it, then run this again")
    assert "loam integration" not in box.docker_calls()


def test_kindle_extension_adds_kindle_once_prints_one_line_to_paste_and_how_to_check_from_the_browsers_machine(box):
    box.env["LOAM_URL"] = "http://loam.example.org"
    assert_failed(box.run("kindle-extension.sh"), "loam is reached at http://loam.example.org, and the extension pushes over https only")
    box.env.update(LOAM_URL="https://loam.example.org", SSH_CONNECTION="192.0.2.7 50122 192.0.2.10 22")
    result = box.run("kindle-extension.sh")
    assert_ok(result)
    line = re.search(r"^https://loam\.example\.org/api/v1/integrations/(\d+)/push (loampush_[A-Za-z0-9]{32})$", result.stdout, re.M)
    assert line and "Added Kindle to loam" in result.stdout, result.stdout
    assert "the folder extension/kindle of a checkout of loam there" in result.stdout
    assert f"{box.checkout}/extension/kindle" not in result.stdout  # this machine's folder isn't the browser's
    again = box.run("kindle-extension.sh")
    assert_ok(again)
    assert "another token, for another browser" in again.stdout and line[2] not in again.stdout
    with closing(sqlite3.connect(box.volume / "loam.db")) as c:
        assert c.execute("SELECT id, enabled FROM integration WHERE kind = 'kindle'").fetchall() == [(int(line[1]), 1)]
        assert c.execute("SELECT COUNT(*) FROM push_token").fetchone()[0] == 2  # none for the refused run

    # The check command it printed, run as is on the browser's machine: its file over SSH to loam's, then rm -i there.
    [command] = [x for x in again.stdout.splitlines() if x.startswith("ssh ")]
    me = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    assert command.startswith(f"ssh {me}@192.0.2.10 ")  # the address the browser's machine reached this one at
    box.env["SSH_CONNECTION"] = "192.0.2.7 50122 192.0.2.10 2222"
    other_port = box.run("kindle-extension.sh")
    assert_ok(other_port)
    assert f"\nssh -p 2222 {me}@192.0.2.10 " in other_port.stdout  # and its port, when it isn't 22
    ssh = box.tmp / "mac-bin" / "ssh"
    ssh.parent.mkdir()
    ssh.write_text('#!/bin/sh\n# ssh HOST COMMAND: the command, run by a shell "there"\nshift\nexec /bin/sh -c "$*"\n')
    ssh.chmod(0o755)
    saved = kindle_check_file(box, *KINDLE_PAGES)
    mac = {**box.env, "PATH": f"{ssh.parent}{os.pathsep}/usr/bin{os.pathsep}/bin"}  # no docker on the Mac
    ran = subprocess.run(["bash", "-c", command], env=mac, cwd=box.tmp / "home", input="y\n", capture_output=True, text=True, timeout=120)
    assert ran.returncode == 0 and "The library: 3 books." in ran.stdout and "OK: press Start syncing" in ran.stdout, ran.stdout + ran.stderr
    assert not saved.exists()  # rm -i asked, and y deleted it


def test_kindle_extension_check_reads_the_saved_pages_says_whether_to_start_syncing_and_offers_to_delete_them(box):
    assert_failed(box.run("kindle-extension.sh", "--check"), "there's no loam-kindle-check.json in ~/Downloads here")
    kindle_check_file(box, ("https://read.amazon.com/notebook", "changed-layout.html"))
    newest = kindle_check_file(box, *KINDLE_PAGES, name="loam-kindle-check (1).json")
    os.utime(newest, (time.time() + 60, time.time() + 60))
    result = box.run("kindle-extension.sh", "--check")
    assert_ok(result)
    assert "Read by a background fetch" in result.stdout and "The library: 3 books." in result.stdout, result.stdout
    assert f"Delete {newest} when you're done" in result.stdout and newest.exists()  # no terminal to ask in
    assert last_line(result) == "OK: press Start syncing in the extension's Options"
    assert_ok(box.run("kindle-extension.sh", "--yes", "--check", str(newest)))
    assert not newest.exists()

    stale = box.tmp / "home" / "Downloads" / "loam-kindle-check.json"
    failed = box.run("kindle-extension.sh", "--yes", "--check", str(stale))
    assert_failed(failed, "loam can't read your notebook (above): don't press Start syncing. Keep")
    assert "Page 1: loam can't read it" in failed.stdout and stale.exists()  # kept for the fix
    piped = box.run("kindle-extension.sh", "--check", "-", input=stale.read_text())
    assert_failed(piped, "loam can't read your notebook (above): don't press Start syncing. Keep the file on the browser's machine")


# --- HTTPS built in -------------------------------------------------------------------------------------------

def test_https_sh_publishes_caddys_ports_stores_the_mode_and_takes_it_all_back_with_off(dotenv):
    override = dotenv.checkout / "compose.override.yml"
    result = dotenv.run("https.sh", "internal", "192.168.1.20")
    assert_ok(result)
    assert last_line(result) == ("OK: LOAM_HTTPS is internal for https://192.168.1.20: scripts/up.sh starts loam at"
                                 " https://192.168.1.20; then scripts/https-trust.sh, for your devices to trust it")
    assert dotenv_value(dotenv, "LOAM_HTTPS") == "internal" and dotenv_value(dotenv, "LOAM_PUBLIC_URL") == "https://192.168.1.20"
    assert fake_config(dotenv, "--profile", "core")["services"]["loam"]["ports"] == ["127.0.0.1:8484:8484", "80:80", "443:443"]
    written = override.read_text()

    result = dotenv.run("https.sh", "internal")  # again, with the address it stored
    assert_ok(result)
    assert "Published already." in result.stdout and "LOAM_HTTPS is internal already." in result.stdout
    assert "LOAM_PUBLIC_URL is https://192.168.1.20 already." in result.stdout and override.read_text() == written

    assert_failed(dotenv.run("https.sh", "auto"), "which name or address does loam serve?")  # not the address internal had
    assert_ok(dotenv.run("https.sh", "auto", "https://loam.example.com/"))
    assert dotenv_value(dotenv, "LOAM_HTTPS") == "auto" and dotenv_value(dotenv, "LOAM_PUBLIC_URL") == "https://loam.example.com"

    result = dotenv.run("https.sh", "off")
    assert_ok(result)
    assert "Removed compose.override.yml: it only published them." in result.stdout and not override.exists()
    assert dotenv_value(dotenv, "LOAM_HTTPS") == "off"
    assert dotenv_value(dotenv, "LOAM_PUBLIC_URL") == "http://localhost:8484"  # not Caddy's address, which nothing answers
    assert last_line(result) == ("OK: LOAM_HTTPS is off: scripts/up.sh starts loam alone, at http://127.0.0.1:8484, and"
                                 " LOAM_PUBLIC_URL is http://localhost:8484")
    result = dotenv.run("https.sh", "off")  # again: nothing changes
    assert_ok(result)
    assert "LOAM_HTTPS is off already." in result.stdout and "LOAM_PUBLIC_URL" not in result.stdout

    assert_ok(dotenv.run("https.sh", "internal", "loam.local"))
    assert_ok(dotenv.run("https.sh", "off", "https://loam.example.com/"))  # behind a proxy of yours from now on
    assert dotenv_value(dotenv, "LOAM_PUBLIC_URL") == "https://loam.example.com"
    assert_failed(dotenv.run("https.sh", "off", "loam.example.com"), "'loam.example.com' isn't an address like http://localhost:8484")


def test_https_sh_leaves_your_override_and_a_proxy_of_yours_as_they_are(dotenv):
    override = dotenv.checkout / "compose.override.yml"
    for address in ("http://loam.example.com", "loam.example.com:8443", "loam.example.com/loam", "-x"):
        assert_failed(dotenv.run("https.sh", "auto", address), f"'{address}' isn't a name or an address like loam.example.com")
    for address in ("192.168.1.20", "loam", "loam.local", "loam.LAN", "nas.internal", "loam.home.arpa", "loam.localhost"):
        assert_failed(dotenv.run("https.sh", "auto", address), f"{address} is an address, or a name on your own network, which"
                                                               " Let's Encrypt can't check: auto needs a public domain; use internal for it")
    assert_failed(dotenv.run("https.sh", "internal"), "which name or address does loam serve? Name it")  # no terminal to ask
    assert_failed(dotenv.run("https.sh", "on"), "off, internal or auto")

    yours = "services:\n  loam:\n    networks: [lan]\n"
    override.write_text(yours)
    result = dotenv.run("https.sh", "internal", "loam.local")
    assert_failed(result, "compose.override.yml is yours: add Caddy's ports to it, under services: loam:, the line\n"
                          '    ports: ["80:80", "443:443"] # Caddy, in loam\'s container, serves https (LOAM_HTTPS)')
    assert override.read_text() == yours and not dotenv.dotenv.exists()  # nothing stored
    override.write_text(yours.replace("networks: [lan]", "networks: [lan]\n    ports:\n      - 192.168.1.20:443:443\n      - 80:80"))
    result = dotenv.run("https.sh", "internal", "loam.local")  # yours, unquoted and on one address
    assert_ok(result)
    assert "Published already." in result.stdout
    override.write_text(yours + '    # ports: ["80:80", "443:443"]\n')
    assert_failed(dotenv.run("https.sh", "internal", "loam.local"), "compose.override.yml is yours")  # commented out
    override.write_text(yours + '    ports: ["80:80", "443:443"] # Caddy, in loam\'s container, serves https (LOAM_HTTPS)\n')
    assert_ok(dotenv.run("https.sh", "internal", "loam.local"))  # added by hand
    assert "remove its line for them if you like" in dotenv.run("https.sh", "off").stdout and override.exists()

    override.write_text("services:\n  loam:\n    environment:\n      LOAM_TRUSTED_PROXY: traefik.edge\n")
    assert_failed(dotenv.run("https.sh", "auto", "loam.example.com"), "loam is behind a reverse proxy of yours (LOAM_TRUSTED_PROXY is set)")
    assert dotenv_value(dotenv, "LOAM_HTTPS") == "off"


def test_https_trust_sh_exports_caddys_root_with_its_fingerprint(box):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    assert_failed(box.run("https-trust.sh"), "loam runs with LOAM_HTTPS=off, so it has no CA of its own to trust")
    box.env["FAKE_HTTPS"] = "internal"
    assert_failed(box.run("https-trust.sh"), "loam's container has no root yet")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Caddy Local Authority - 2026 ECC Root")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(datetime.now(UTC)).not_valid_after(datetime.now(UTC) + timedelta(days=3650))
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    root = box.volume / "caddy" / "pki" / "authorities" / "local" / "root.crt"
    root.parent.mkdir(parents=True)
    root.write_bytes(pem)
    for _ in range(2):  # again: the same file
        result = box.run("https-trust.sh")
        assert_ok(result)
        assert (box.tmp / "home" / "loam-root.crt").read_bytes() == pem
        assert f"SHA-256 {cert.fingerprint(hashes.SHA256()).hex(':').upper()}" in result.stdout
        assert 'switch on "Caddy Local Authority - 2026 ECC Root"' in result.stdout and "Then open http://127.0.0.1:9." in result.stdout
        assert "this root may sign a certificate for any site, not only loam's" in result.stdout  # what trusting it means
        assert "Settings → General → VPN & Device Management" in result.stdout and "Tailscale Serve" in result.stdout


def test_https_check_sh_with_off_checks_the_image_and_leaves_https_to_you(box):
    result = box.run("https-check.sh")
    assert_ok(result)
    assert "loam:local is 0 MB, loam:previous 0 MB: 0 MB more." in result.stdout
    assert "Skipped: loam serves http on 127.0.0.1:8484 itself" in result.stdout and "docker exec" not in box.docker_calls()
    assert_failed(box.run("https-check.sh", "--restarts"), "'This kills uvicorn in loam's container")  # asks first
