"""loam/offline_restore.py, `loam restore --offline`: the one offline restore, install/update.sh's and
scripts/restore.sh's. Here with a stand-in for `loam restore`; tests/test_install.py and tests/test_scripts.py run the
scripts, and so the real one, through tests/fake_bin/docker."""

import ast
import io
import json
import os
import re
import shlex
import signal
import sqlite3
import stat
import time
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from loam import offline_restore

SOURCE = Path(offline_restore.__file__)
# `loam restore PATH` as far as the offline restore needs it: the backup into LOAM_DB, which loam keeps in WAL mode
STANDIN = (sys.executable, "-c", "import os, sqlite3, sys\n"
           "dst = sqlite3.connect(os.environ['LOAM_DB'])\ndst.execute('PRAGMA journal_mode=WAL')\n"
           "sqlite3.connect(sys.argv[2]).backup(dst)\ndst.close()")
REFUSING = (sys.executable, "-c", "import sys; print('loam: not a loam database', file=sys.stderr); sys.exit(3)")
FAILING = (sys.executable, "-c", "import sys; sys.exit('loam: [Errno 28] No space left on device')")  # exit 1
BEFORE, RESTORED = {"Before", "After"}, {"Before", "Restored"}  # loam.db before (After only in its WAL), the backup
DAMAGED, WAL = b"not a database", b"a WAL without its database"
# Run in a process of its own: run() with STANDIN, stopped (os._exit, as a KILL) when it reaches line CUT of
# offline_restore.py for the first time, that is after the line before it ran. CUT 0: never; it prints the lines it ran.
STOPPED = """import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from loam import offline_restore
cut, ran = int(sys.argv[2]), set()
def trace(frame, event, arg):
    if frame.f_code.co_filename != offline_restore.__file__:
        return None
    if event == "line":
        if frame.f_lineno == cut:
            os._exit(99)
        ran.add(frame.f_lineno)
    return trace
sys.settrace(trace)
with open(sys.argv[4], "rb") as backup:
    offline_restore.run(Path(sys.argv[3]), backup, tuple(json.loads(sys.argv[5])))
sys.settrace(None)
print(json.dumps(sorted(ran)))"""


def titles(path: Path) -> set[str]:
    """Read-only, after its integrity_check: a connection that writes would checkpoint a WAL on close."""
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok", path
        return {row[0] for row in c.execute("SELECT title FROM goal")}


def make(data: Path, live: str) -> Path:
    """The backup (Before and Restored, outside the volume), and the volume `data` as `live` says: a whole loam.db whose
    last commit (After) is only in its WAL, as a killed loam leaves it; a damaged one with a WAL; a WAL alone; or none."""
    data.mkdir()
    backup = data.parent / f"{data.name}-backup.db"
    with closing(sqlite3.connect(backup)) as c:
        c.execute("CREATE TABLE goal (title TEXT)")
        c.executemany("INSERT INTO goal VALUES (?)", [("Before",), ("Restored",)])
        c.commit()
    if live == "whole":
        with closing(sqlite3.connect(data / "loam.db")) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE goal (title TEXT)")
            c.execute("INSERT INTO goal VALUES ('Before')")
            c.commit()
        subprocess.run([sys.executable, "-c", "import os, sqlite3, sys\nc = sqlite3.connect(sys.argv[1])\n"
                        "c.execute('PRAGMA wal_autocheckpoint=0')\nc.execute(\"INSERT INTO goal VALUES ('After')\")\n"
                        "c.commit()\nos._exit(0)  # no checkpoint, no close", str(data / "loam.db")], check=True)
        assert (data / "loam.db-wal").stat().st_size > 0
    if live == "damaged":
        (data / "loam.db").write_bytes(DAMAGED)
    if live in ("damaged", "wal alone"):
        (data / "loam.db-wal").write_bytes(WAL)
    return backup


def kept(data: Path, kind: str, suffix: str = "") -> list[Path]:
    return sorted(data.glob(f"loam-{kind}-*.db{suffix}"))


def assert_nothing_lost(data: Path, live: str) -> bool:
    """loam.db is the one before (with all it held) or the one restored, and with the one restored in place the one before
    is kept beside it. Returns whether the one restored is in place."""
    db = data / "loam.db"
    restored = db.exists() and db.read_bytes()[:16] == b"SQLite format 3\x00" and titles(db) == RESTORED
    if live == "whole":
        assert restored or titles(db) == BEFORE
        if restored:  # one self-contained file: nothing of a WAL beside it
            assert BEFORE in [titles(p) for p in kept(data, "before-restore")] and not list(data.glob("loam-before-restore-*-*"))
    if live == "damaged":
        assert restored or db.read_bytes() == DAMAGED
        assert DAMAGED in [p.read_bytes() for p in (db, *kept(data, "damaged")) if p.exists()]
    if live in ("damaged", "wal alone"):
        wals = [p.read_bytes() for p in (Path(f"{db}-wal"), *kept(data, "damaged", "-wal")) if p.exists()]
        assert WAL in wals
        if restored:
            assert kept(data, "damaged", "-wal") and not Path(f"{db}-wal").exists()  # never replayed into the one restored
    if live == "none":
        assert restored or not db.exists()
    return restored


def stopped_at(data: Path, backup: Path, cut: int) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", STOPPED, str(SOURCE.parent.parent), str(cut), str(data / "loam.db"), str(backup),
                           json.dumps(STANDIN)], capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("live", ["whole", "damaged", "wal alone", "none"])
def test_stopped_after_any_line_nothing_is_lost_and_run_again_it_finishes(tmp_path, live):
    """A crash or a KILL can stop it anywhere (a power cut too, which the syncs cover): whatever line it stops after,
    loam.db is the whole database before (here with a commit only its WAL held) or the one restored, never the one before
    without its WAL, and with the one restored in place the one before is kept. Run again, it finishes, and leaves nothing
    of its own."""
    whole_run = tmp_path / "to-the-end"
    full = stopped_at(whole_run, make(whole_run, live), 0)
    assert full.returncode == 0, full.stderr
    assert assert_nothing_lost(whole_run, live) and not list(whole_run.glob("loam-restoring*"))
    ran = json.loads(full.stdout)  # the lines it ran: each one below, it's stopped before
    assert len(ran) > 20, ran
    lines = SOURCE.read_text().splitlines()
    for cut in ran:
        data = tmp_path / f"cut-{cut}"
        backup = make(data, live)
        run = stopped_at(data, backup, cut)
        assert run.returncode == 99, (lines[cut - 1], run.stderr)
        assert_nothing_lost(data, live)
        for path in data.glob("loam-*-*.db*"):  # what it kept, as a run again a second later finds it
            path.rename(data / re.sub(r"\d{8}T\d{6}Z", "20260101T000000Z", path.name))
        again = stopped_at(data, backup, 0)
        assert again.returncode == 0, (lines[cut - 1], again.stderr)
        assert assert_nothing_lost(data, live), lines[cut - 1]
        assert not list(data.glob("loam-restoring*")), lines[cut - 1]


@pytest.mark.parametrize("live, kind", [("whole", "before-restore"), ("damaged", "damaged"), ("wal alone", "damaged"), ("none", None)])
def test_it_says_where_it_kept_the_database_it_replaced(tmp_path, live, kind):
    data = tmp_path / "volume"
    backup = make(data, live)
    with open(backup, "rb") as stdin:
        found = offline_restore.run(data / "loam.db", stdin, STANDIN)
    assert titles(data / "loam.db") == RESTORED and not list(data.glob("loam-restoring*"))
    if kind is None:
        assert found is None and sorted(p.name for p in data.iterdir()) == ["loam.db"]
        return
    assert found.parent == data and re.fullmatch(rf"loam-{kind}-\d{{8}}T\d{{6}}Z\.db", found.name)
    assert sorted(p.name for p in data.glob(f"{found.name}*")) == {
        "whole": [found.name], "damaged": [found.name, f"{found.name}-wal"], "wal alone": [f"{found.name}-wal"]}[live]
    if live == "whole":
        assert titles(found) == BEFORE  # its WAL in it
    if live == "damaged":
        assert found.read_bytes() == DAMAGED


def test_a_refused_backup_or_a_locked_database_changes_nothing(tmp_path):
    data = tmp_path / "volume"
    backup = make(data, "whole")
    before = {p.name: p.read_bytes() for p in data.iterdir()}
    with pytest.raises(offline_restore.Refused), open(backup, "rb") as stdin:
        offline_restore.run(data / "loam.db", stdin, REFUSING)
    assert {p.name: p.read_bytes() for p in data.iterdir()} == before
    killed = (sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)")  # nothing said above
    for loam, status in ((FAILING, 1), (killed, -signal.SIGKILL)):  # no refusal, and the exit says what happened
        with pytest.raises(RuntimeError, match=rf"loam restore failed \(exit {status}, error above\)") as raised, \
                open(backup, "rb") as stdin:
            offline_restore.run(data / "loam.db", stdin, loam)
        assert not isinstance(raised.value, offline_restore.Refused)
        assert {p.name: p.read_bytes() for p in data.iterdir()} == before

    for writing in (True, False):  # loam still running: writing, or only holding it open
        with closing(sqlite3.connect(data / "loam.db", timeout=0)) as other:
            if writing:
                other.execute("BEGIN IMMEDIATE")
            else:
                other.execute("SELECT count(*) FROM goal").fetchone()
            with pytest.raises(sqlite3.OperationalError, match="locked"), open(backup, "rb") as stdin:
                offline_restore.run(data / "loam.db", stdin, STANDIN)
        assert not list(data.glob("loam-restoring*")) and not list(data.glob("loam-*-*.db*"))
        assert titles(data / "loam.db") == BEFORE


def test_a_loam_restore_that_made_no_database_puts_no_empty_one_in_place(tmp_path):
    data = tmp_path / "volume"
    backup = make(data, "whole")
    with pytest.raises(sqlite3.OperationalError, match="unable to open"), open(backup, "rb") as stdin:
        offline_restore.run(data / "loam.db", stdin, (sys.executable, "-c", "pass"))  # exit 0, and nothing written
    assert titles(data / "loam.db") == BEFORE
    assert not list(data.glob("loam-restoring*")) and not list(data.glob("loam-*-*.db*"))


def test_a_database_whose_quick_check_reports_damage_is_kept_as_damaged_unchanged(tmp_path):
    """quick_check answers rows for damage it can read past (pages neither used nor free here), rather than raising."""
    data = tmp_path / "volume"
    backup = make(data, "none")
    live = data / "loam.db"
    with closing(sqlite3.connect(live)) as c:
        c.execute("CREATE TABLE goal (title TEXT)")
        c.execute("CREATE TABLE filler (x TEXT)")
        c.executemany("INSERT INTO filler VALUES (?)", [("x" * 500,)] * 50)
        c.commit()
        c.execute("DROP TABLE filler")  # its pages go to the freelist
        c.commit()
    damaged = bytearray(live.read_bytes())
    damaged[32:40] = bytes(8)  # the freelist forgotten: its pages are now never used
    live.write_bytes(damaged)
    with closing(sqlite3.connect(f"file:{live}?mode=ro", uri=True)) as c:
        assert "never used" in c.execute("PRAGMA quick_check").fetchone()[0]  # rows, not an error

    with open(backup, "rb") as stdin:
        found = offline_restore.run(live, stdin, STANDIN)
    assert found.name.startswith("loam-damaged-") and found.read_bytes() == damaged
    assert titles(live) == RESTORED


def test_where_hard_links_fail_it_keeps_a_whole_copy(tmp_path, monkeypatch):
    data = tmp_path / "volume"
    backup = make(data, "whole")

    def no_links(src, dst):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(offline_restore.os, "link", no_links)
    with open(backup, "rb") as stdin:
        found = offline_restore.run(data / "loam.db", stdin, STANDIN)
    assert titles(found) == BEFORE and titles(data / "loam.db") == RESTORED
    assert not list(data.glob("loam-restoring*"))


def test_a_file_of_its_own_it_cant_remove_never_fails_a_finished_restore(tmp_path, monkeypatch, capsys):
    """The review: a clean-up that fails said "your data is unchanged" of a restore that was done."""
    data = tmp_path / "volume"
    backup = make(data, "whole")
    unlink = Path.unlink

    def stuck(self, missing_ok=False):
        if self.name == "loam-restoring-backup.db" and self.exists():
            raise PermissionError(13, "Permission denied")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", stuck)
    found = offline_restore.run(data / "loam.db", io.BytesIO(backup.read_bytes()), STANDIN)
    assert titles(data / "loam.db") == RESTORED and titles(found) == BEFORE
    err = capsys.readouterr().err
    assert "couldn't remove" in err and "loam-restoring-backup.db" in err


def test_a_folder_that_cant_be_synced_never_fails_a_finished_restore(tmp_path, monkeypatch, capsys):
    """Some FUSE or network filesystems answer EINVAL to a folder's fsync: the renames are done by then."""
    data = tmp_path / "volume"
    backup = make(data, "whole")
    fsync = os.fsync

    def no_folder_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(22, "Invalid argument")
        fsync(fd)

    monkeypatch.setattr(offline_restore.os, "fsync", no_folder_sync)
    with open(backup, "rb") as stdin:
        found = offline_restore.run(data / "loam.db", stdin, STANDIN)
    assert titles(data / "loam.db") == RESTORED and titles(found) == BEFORE
    assert "couldn't be synced" in capsys.readouterr().err


def test_ctrl_c_and_term_are_ignored_until_it_is_done(tmp_path):
    """Run as scripts/restore.sh runs it, in a process group of its own as a terminal's foreground job is: Ctrl-C and TERM
    to the whole group once `loam restore` has begun (which inherits their being ignored) change nothing."""
    data = tmp_path / "volume"
    backup = make(data, "whole")
    began = tmp_path / "began"
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "loam").write_text(f'#!/bin/sh\ntouch "{began}"\nsleep 1\nexec {shlex.join(STANDIN)} "$@"\n')
    (bin_ / "loam").chmod(0o755)
    env = {**os.environ, "LOAM_DB": str(data / "loam.db"), "PATH": f"{bin_}:{os.environ['PATH']}"}
    with open(backup, "rb") as stdin, subprocess.Popen([sys.executable, "-I", "-c", SOURCE.read_text(), "-"], stdin=stdin, env=env,
                                                       cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                                       start_new_session=True) as proc:
        deadline = time.monotonic() + 30
        while not began.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert began.exists(), "loam restore never began"
        os.killpg(proc.pid, signal.SIGTERM)
        os.killpg(proc.pid, signal.SIGINT)
        out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, err
    assert out == f"{kept(data, 'before-restore')[0]}\n" and titles(data / "loam.db") == RESTORED
    assert titles(kept(data, "before-restore")[0]) == BEFORE and not list(data.glob("loam-restoring*"))


def test_it_needs_the_standard_library_only():
    """scripts/restore.sh runs it with the python of an image that may be older than it (scripts/rollback.sh)."""
    tree = ast.parse(SOURCE.read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported <= sys.stdlib_module_names, imported - sys.stdlib_module_names


def test_run_as_a_script_it_reads_stdin_prints_the_kept_path_exits_3_on_a_refused_backup_and_1_on_a_failed_restore(tmp_path):
    """As scripts/restore.sh runs it: python -c with its source and -, LOAM_DB the image's; `loam` the image's own."""
    data = tmp_path / "volume"
    backup = make(data, "whole")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, standin in (("loam", STANDIN), ("refusing", REFUSING), ("failing", FAILING)):
        (bin_ / name).write_text(f"#!/bin/sh\nexec {shlex.join(standin)} \"$@\"\n")
        (bin_ / name).chmod(0o755)
    env = {**os.environ, "LOAM_DB": str(data / "loam.db"), "PATH": f"{bin_}:{os.environ['PATH']}"}
    with open(backup, "rb") as stdin:
        done = subprocess.run([sys.executable, "-I", "-c", SOURCE.read_text(), "-"], stdin=stdin, env=env, cwd=tmp_path,
                              capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{kept(data, 'before-restore')[0]}\n" and titles(data / "loam.db") == RESTORED

    (bin_ / "loam").unlink()
    (bin_ / "refusing").rename(bin_ / "loam")
    with open(backup, "rb") as stdin:
        done = subprocess.run([sys.executable, "-I", "-c", SOURCE.read_text(), "-"], stdin=stdin, env=env, cwd=tmp_path,
                              capture_output=True, text=True)
    assert done.returncode == offline_restore.REFUSED and "loam restore refused the backup" in done.stderr
    assert done.stdout == "" and titles(data / "loam.db") == RESTORED

    (bin_ / "loam").unlink()
    (bin_ / "failing").rename(bin_ / "loam")
    with open(backup, "rb") as stdin:  # a full disk is no refusal
        done = subprocess.run([sys.executable, "-I", "-c", SOURCE.read_text(), "-"], stdin=stdin, env=env, cwd=tmp_path,
                              capture_output=True, text=True)
    assert done.returncode == 1 and "No space left on device" in done.stderr and "loam restore failed (exit 1, error above)" in done.stderr
    assert "loam restore refused" not in done.stderr and done.stdout == "" and titles(data / "loam.db") == RESTORED
