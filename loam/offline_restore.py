"""`loam restore --offline` (ADR 0056): a backup put in place of loam's database while loam is stopped, from a
throwaway container on its volume. install/update.sh runs it as the `loam` command of the release it came with;
scripts/restore.sh runs this file from its checkout with the python of the image loam runs, which may be older than this
file (after scripts/rollback.sh). So it needs the standard library only, and the restore itself is that image's own
`loam restore`, which checks the backup and migrates it to the version that starts next, no further.

Stopped after any line (tests/test_offline_restore.py stops it after each, as a KILL would), loam.db is the whole
database before or the one restored, and run again it starts afresh. What it writes is on disk before a rename relies on
it (SQLite syncs its databases, it syncs a copy), and the folder once it's done, so a power cut leaves the same, on a
filesystem that keeps renames in order (ext4's journal does). As a command it ignores Ctrl-C and TERM until it's done.
Its steps:
1. `loam restore` restores the backup (stdin, or a file) into a database of its own, loam-restoring.db, and checks it
   first: refused (exit 3), nothing else is touched, and this exits 3. Any other failure of it (a full disk, I/O,
   permissions; an image's `loam restore` from an earlier version, which exits 1 for a refusal too) touches nothing else
   either, and this exits 1: the restore failed, which says nothing about the backup. Its WAL goes into it, so that
   it's one file;
2. loam.db is checked. One that opens and passes its quick_check has its WAL checkpointed into it, one self-contained
   file as `loam restore` keeps one, and is kept as loam-before-restore-<time>.db. One that doesn't open as a database
   or fails its quick_check, or a WAL without its database (which SQLite would replay into the restored one), is kept as
   loam-damaged-<time>.db*. One it can't check (locked: another connection holds it, even an idle one) stops it
   before anything is touched;
3. it's kept by a hard link (a copy under another name, synced, then renamed, where the filesystem has no links), its
   -wal and -shm moved beside it;
4. one rename puts loam-restoring.db in place of loam.db.
It prints the kept copy's path, nothing when there was no database. Its own files go on the way out, whatever happened:
one it can't remove is said (the next restore removes it), never a failure of a restore that's done."""

import os
import shutil
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

REFUSED = 3  # `loam restore`'s exit status, and this one's, when it refused the backup: loam.db is as it was
USAGE = "usage: loam restore --offline PATH (- reads the backup from stdin)"


class Refused(Exception):
    """`loam restore` refused the backup (its error is above); nothing was touched."""


def _own_files(data: Path) -> list[Path]:
    """What a run leaves beside loam.db until it's done, all named loam-restoring*: the restored database (and what
    `loam restore` kept of the empty one it restored into), the backup it read from stdin, and a copy on its way to its
    kept name."""
    return sorted(data.glob("loam-restoring*"))


def _whole(path: Path) -> bool:
    """Whether the database at path opens and passes its quick_check. Checked read-only: a connection that may write
    would replay a damaged one's WAL into it, then delete the WAL. A whole one then has its WAL checkpointed into it
    (journal_mode=DELETE): one self-contained file. sqlite3.OperationalError (locked, unreadable) when it can't say."""
    shm = Path(f"{path}-shm")
    had_shm = shm.exists()
    try:
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as conn:
            whole = conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    except sqlite3.OperationalError:
        raise
    except sqlite3.DatabaseError:  # not a database, or damaged past opening
        whole = False
    if not whole:
        if not had_shm:  # the read made it: what's kept is what was there
            shm.unlink(missing_ok=True)
        return False
    with closing(sqlite3.connect(path)) as conn:
        mode = conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
    if mode != "delete":
        raise RuntimeError(f"{path}: its WAL could not be checkpointed (open elsewhere?)")
    return True


def run(live: Path, backup: BinaryIO | Path, loam: tuple[str, ...] = ("loam",)) -> Path | None:
    """Restore `backup` in place of `live` (loam stopped); return where the database it replaced is kept, None when there
    was none. `loam`: the command whose `restore` restores it (a test's stand-in)."""
    data = live.parent
    restoring = data / "loam-restoring.db"
    for path in _own_files(data):  # a stopped run's: loam.db never depends on them
        path.unlink(missing_ok=True)
    try:
        if isinstance(backup, Path):
            source = backup
        else:
            source = data / "loam-restoring-backup.db"
            with open(source, "wb") as out:
                shutil.copyfileobj(backup, out)
        done = subprocess.run([*loam, "restore", str(source)], env={**os.environ, "LOAM_DB": str(restoring)},
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        if done.returncode == REFUSED:
            raise Refused(f"loam restore refused the backup (error above); {live} is as it was")
        if done.returncode != 0:  # the disk, I/O, permissions: nothing to do with the backup
            raise RuntimeError(f"loam restore failed (exit {done.returncode}, error above); {live} is as it was")
        # mode=rw: a `loam restore` that made no database fails here, rather than an empty one made and put in place
        with closing(sqlite3.connect(f"{restoring.absolute().as_uri()}?mode=rw", uri=True)) as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
        if live.exists():
            kind = "before-restore" if _whole(live) else "damaged"
        else:
            kind = "damaged" if Path(f"{live}-wal").exists() or Path(f"{live}-shm").exists() else None
        kept = data / f"loam-{kind}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.db" if kind else None
        if kept:
            for x in ("", "-wal", "-shm"):
                if Path(f"{kept}{x}").exists():
                    raise FileExistsError(f"{kept}{x} is there already; run it again")
            if live.exists():
                try:
                    os.link(live, kept)
                except FileExistsError:
                    raise
                except OSError:  # no hard links here: a copy, whole and on disk before it takes the kept name
                    copy = data / "loam-restoring-keep.db"
                    with open(live, "rb") as src, open(copy, "wb") as out:
                        shutil.copyfileobj(src, out)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(copy, kept)
            for x in ("-wal", "-shm"):
                if Path(f"{live}{x}").exists():
                    os.replace(f"{live}{x}", f"{kept}{x}")
        os.replace(restoring, live)
        try:  # the renames, on disk. They're done: a folder that can't be synced (some FUSE or network ones) is only said
            folder = os.open(data, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        except OSError as exc:
            print(f"loam: restored, but {data} couldn't be synced ({exc}): a power cut now may undo it", file=sys.stderr)
        return kept
    finally:
        for path in _own_files(data):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                print(f"loam: couldn't remove {path} ({exc}); the next restore removes it", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """`loam restore --offline PATH`, and this file run as a script with PATH: - reads the backup from stdin. The
    database is LOAM_DB's, /data/loam.db by default (loam.config's)."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(USAGE, file=sys.stderr)
        return 2
    live = Path(os.environ.get("LOAM_DB") or "/data/loam.db")
    for stop in (signal.SIGINT, signal.SIGTERM):  # stopped half-way, its message would be wrong: let it finish
        signal.signal(stop, signal.SIG_IGN)
    try:
        kept = run(live, sys.stdin.buffer if args[0] == "-" else Path(args[0]).resolve())
    except Refused as exc:
        print(f"loam: {exc}", file=sys.stderr)
        return REFUSED
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"loam: {exc}", file=sys.stderr)
        return 1
    print(kept or "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
