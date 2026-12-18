"""Backups: `backup`, the copy of the database `loam backup` makes (docs/OPERATIONS.md B4), and the backups loam takes
itself on a schedule (ADR 0005's amendment), with the same `backup` for the database.

- **The folder** is LOAM_BACKUP_DIR on the computer loam runs on, which compose.yml mounts at /backups
  (Settings.backup_dir); install.sh asks for it. Compose can't leave a mount out, so without LOAM_BACKUP_DIR it mounts
  loam's own data volume there instead, and `folder` takes that for none: a backup beside the data it backs up is no
  backup. No folder, no backup, and Settings and Setup say so.
- **When:** once a day at `at` (HH:MM in loam's timezone, 03:00 by default), as the nightly dream: due while none ran
  since the latest `at` at or before now. So a new install, which has none yet, backs up at the scheduler's first tick.
  One that made no copy of the database (the folder not writable, say) is tried again RETRY later; one that made it but
  found attachments missing or damaged waits for the next night, as another copy would say the same.
- **What:** the database through `backup` (SQLite's online backup API: it reads, so it never holds the write lock, and
  writes the copy in a folder of its own beside its name, renamed into place only once `PRAGMA integrity_check` passes) as `NAME`'s
  `loam-<UTC time>Z-scheduled.db`; then each attachment the copy refers to that the folder doesn't have yet, into
  `attachments/<id>`, checked against its sha256 as it's copied; then every attachment in loam checked, as
  scripts/backup.sh does. The same layout as scripts/backup.sh's, so scripts/restore.sh and update.sh --restore read both.
  The notes kept in loam are in the database's copy (loam.notes_backup); git vaults aren't in it (ADR 0019).
- **Kept:** the newest `keep` (14 by default) of its own copies, by `NAME` alone, after a copy is in place. Nothing else
  in the folder is ever deleted: scripts/backup.sh's `loam-<date>.db`, update.sh's `…-before-<version>.db`, anything of
  yours, and attachments (copies of deleted ones stay, as scripts/backup.sh's do).
- **Then** the notes kept in loam are tidied (loam.notes_backup.tidy), once the copy with them in it is made; an attachment
  missing doesn't hold that up, as it would night after night. Without a folder there's no backup, and they're tidied at
  `at` all the same (`night`), or loose objects would pile up for good (loam.integrations.scheduler).
- **The outcome** is one row (`backup`, migration 127): when the last one ran, the copy it made, and what went wrong in
  plain words. Settings → Backups shows it, and Setup's Backups item is done while the last one worked.

LOAM_TOTP_KEY is in .env, never in the database, so no backup holds it: Settings says to keep .env safe beside them.
"""

import hashlib
import logging
import os
import re
import shlex
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from loam import attachments, db, notes_backup
from loam.config import Settings
from loam.http import get_db
from loam.integrations import store

log = logging.getLogger("loam")

# loam's own copies, the only ones it ever deletes; ASCII digits only. titan-…: the same, made before the rename.
# They sort by time by `when`, never by name: titan's would sort after loam's.
NAME = re.compile(r"(?:loam|titan)-\d{4}-\d{2}-\d{2}-\d{6}Z-scheduled\.db", re.ASCII)


def when(name: str) -> str:
    """A copy's time, as its name has it (after loam- or titan-): what copies sort by."""
    return name.partition("-")[2]
# Where a copy is written before it's renamed into place: a folder of loam's own (0700) in the folder it goes to, so
# nothing SQLite makes beside it (-journal, -wal, -shm) is in a folder others write to (1777 on Linux).
PRIVATE = ".loam-backup-"
STALE = 3600  # seconds: a private folder older is a crashed run's; a younger one may be a backup being made
_ULID = r"[0-9A-HJKMNP-TV-Z]{26}"  # an attachment's id (loam.attachments): its file's name
RETRY = timedelta(hours=1)
LISTED = 5  # attachments named in an outcome; the rest are counted


def database_file(conn: sqlite3.Connection) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve()


def backup(conn: sqlite3.Connection, path: str, *, check: bool = True) -> Path:
    """Copy the database to `path` with SQLite's online backup API: one consistent snapshot, while loam keeps
    reading and writing. The copy is written beside `path` and renamed into place only once `PRAGMA
    integrity_check` passes, so a failed run never replaces the last good backup with a broken one. It's written in a
    folder of loam's own made beside `path` (PRIVATE, 0700), so nothing anyone else put beside it is read into it. It
    uses a rollback journal, not WAL: one self-contained file, nothing beside it to forget when copying it off the box.

    The notes kept in loam go in it too (loam.notes_backup): one they can't go into fails, so it's never taken for whole, nor
    an older whole one pruned for it. `check` off (the data a restore replaces, damaged or not): it's kept without them then,
    said, and their repository keeps that version itself."""
    target = Path(path).resolve()
    if target == database_file(conn):
        raise ValueError("That is the live database; back up to another path")
    target.parent.mkdir(parents=True, exist_ok=True)
    private = Path(tempfile.mkdtemp(prefix=PRIVATE, dir=target.parent))
    try:
        copy = private / target.name
        with closing(sqlite3.connect(copy)) as dest:
            conn.backup(dest)
            dest.execute("PRAGMA journal_mode=DELETE")
            try:
                notes_backup.pack(dest, database_file(conn), private)
            except Exception as exc:
                if check:
                    raise
                log.warning("The data being replaced is kept without its notes (%s); they stay in loam's data", exc)
            result = dest.execute("PRAGMA integrity_check").fetchone()[0] if check else "ok"
        if result != "ok":
            raise RuntimeError(f"The copy failed its integrity check: {result}")
        copy.chmod(0o644)  # update.sh --restore reads it as the host's user, who isn't loam's on Linux
        os.replace(copy, target)
    finally:
        shutil.rmtree(private, ignore_errors=True)
    return target


# --- loam's own, on a schedule ---------------------------------------------------------------------------------------


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def folder(settings: Settings) -> Path | None:
    """Where loam backs up, or None when no folder is mounted there: nothing at Settings.backup_dir, or loam's own data
    volume, compose.yml's stand-in without LOAM_BACKUP_DIR."""
    path = settings.backup_dir
    try:
        if not path.is_dir() or path.samefile(Path(settings.db_path).resolve().parent):
            return None
    except OSError:
        return None
    return path


def _where(settings: Settings) -> str:
    """The folder as you'd find it: LOAM_BACKUP_DIR on the computer loam runs on, when loam's environment says it."""
    return settings.backup_host or f"the folder mounted at {settings.backup_dir}"


def _said(exc: Exception, settings: Settings) -> str:
    """An error in words, its path as the computer loam runs on names it (LOAM_BACKUP_DIR for /backups)."""
    said = str(exc)
    return said.replace(str(settings.backup_dir), settings.backup_host) if settings.backup_host else said


def _row(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT at, keep, ran_at, file, error FROM backup WHERE id = 1").fetchone()


def night(conn: sqlite3.Connection, settings: Settings, now: datetime) -> datetime:
    """The latest `at` at or before `now`: the night's backup's time."""
    return store.last_daily(now, settings.timezone, _row(conn)["at"])


def due(conn: sqlite3.Connection, settings: Settings, now: datetime) -> bool:
    if folder(settings) is None:
        return False
    row = _row(conn)
    if row["ran_at"] is None:
        return True
    ran = datetime.fromisoformat(row["ran_at"])
    return ran < night(conn, settings, now) or (row["file"] is None and now - ran >= RETRY)


def _named(ids: list[str]) -> str:
    more = f" and {len(ids) - LISTED} more" if len(ids) > LISTED else ""
    return ", ".join(ids[:LISTED]) + more


def _attachments(conn: sqlite3.Connection, copy: Path, into: Path) -> list[str]:
    """Copy each attachment `copy` (the database just backed up) refers to that `into` hasn't yet, checked against its
    sha256 (files never change, so one copy is enough); then check every attachment in loam. Returns the ids that are
    missing or damaged in loam, or weren't copied as their file doesn't match. A copy there counts only at its size: one
    cut short, or another of that name, is copied anew. `into` that's a link is refused: the folder is others' to write.
    Each is written in a folder of loam's own (PRIVATE, beside `into`) and renamed into place."""
    if into.is_symlink():
        raise OSError(f"{into} is a link, not a folder: loam copies attachments into a folder of its own only")
    into.mkdir(exist_ok=True)
    # immutable: the copy as it is, never a -wal someone put beside its name in a folder others write to (mode=ro would
    # replay that one's frames into what it reads)
    with closing(sqlite3.connect(f"{copy.as_uri()}?immutable=1", uri=True)) as c:
        rows = c.execute("SELECT id, sha256, size FROM attachment ORDER BY id").fetchall()
    source, wrong = attachments.directory(conn), set()
    private = Path(tempfile.mkdtemp(prefix=PRIVATE, dir=into.parent))
    try:
        for attachment_id, sha256, size in rows:
            have = into / attachment_id
            if not re.fullmatch(_ULID, attachment_id) or (have.is_file() and not have.is_symlink() and have.stat().st_size == size):
                continue
            part = private / attachment_id
            try:
                digest = hashlib.sha256()
                with open(source / attachment_id, "rb") as src, open(part, "wb") as out:
                    while chunk := src.read(attachments.CHUNK):
                        digest.update(chunk)
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if digest.hexdigest() == sha256:
                    os.replace(part, have)
                else:
                    wrong.add(attachment_id)
            except FileNotFoundError:  # loam's file is gone; a folder that went is the backup's own failure
                if not source.is_dir():
                    raise
                wrong.add(attachment_id)
            finally:
                part.unlink(missing_ok=True)
    finally:
        shutil.rmtree(private, ignore_errors=True)
    return sorted(wrong | {attachment_id for attachment_id, _ in attachments.check(conn)})


def prune(into: Path, keep: int, made: str) -> list[str]:
    """Delete loam's own copies older than `made` (the one just made) but the newest `keep` with it, and a crashed run's
    private folders (PRIVATE: real folders of loam's own user, untouched for STALE). A name after `made` counts for
    nothing and is never deleted: a clock that ran ahead left it, or someone else did, and it mustn't push real backups
    out. One it can't delete (another user's, in a folder others write to) is left, and logged. Returns the names
    deleted. Nothing not named so is touched."""
    entries = list(into.iterdir())
    older = sorted((n for p in entries if NAME.fullmatch(n := p.name) and when(n) < when(made) and p.is_file() and not p.is_symlink()),
                   key=when)
    gone = []
    for name in older[: max(len(older) - (keep - 1), 0)]:
        try:
            (into / name).unlink(missing_ok=True)
            gone.append(name)
        except OSError as exc:
            log.warning("backup: %s is left as it is: %s", into / name, exc)
    for p in entries:
        if not p.name.startswith(PRIVATE) or p.is_symlink() or not p.is_dir():
            continue
        st = p.lstat()
        if st.st_uid == os.getuid() and st.st_mtime < time.time() - STALE:
            shutil.rmtree(p, ignore_errors=True)
            gone.append(p.name)
    return gone


def run(conn: sqlite3.Connection, settings: Settings, now: datetime) -> bool:
    """One scheduled backup into the folder, and its outcome kept. Never raises: what went wrong is kept, in plain words.
    Returns whether the copy of the database, and so of the notes kept in loam, is in place."""
    into = folder(settings)
    if into is None:
        return False
    keep = _row(conn)["keep"]
    name = f"loam-{now.astimezone(UTC):%Y-%m-%d-%H%M%S}Z-scheduled.db"
    file = error = None
    if not os.access(into, os.W_OK | os.X_OK):  # the folder itself: the one failure with a fix to name
        fix = f"chmod 1777 {shlex.quote(settings.backup_host)}" if settings.backup_host else "chmod 1777 on that folder"
        error = (f"loam can't write to {_where(settings)}. On Linux, its container's user (10001) needs to: on the computer"
                 f" loam runs on, run {fix}")
    else:
        try:
            backup(conn, str(into / name))
            file = name
        except Exception as exc:  # noqa: BLE001: kept and shown, and tried again
            log.exception("Backup")
            error = f"The backup failed: {_said(exc, settings)}"
    if file:  # each step on its own: one that fails stops neither the other nor the record
        try:
            if wrong := _attachments(conn, into / name, into / "attachments"):
                error = (f"The database is backed up, but {len(wrong)} attachment{'s are' if len(wrong) != 1 else ' is'} missing"
                         f" or damaged in loam, so not in the backup: {_named(wrong)}. A backup from before has good copies"
                         " (docs/OPERATIONS.md B4)")
        except Exception as exc:  # noqa: BLE001
            log.exception("Backup's attachments")
            error = f"The database is backed up, but its attachments couldn't be copied: {_said(exc, settings)}"
        try:
            prune(into, keep, name)
        except OSError as exc:
            log.warning("backup: older backups weren't deleted: %s", exc)
    with db.write(conn):
        conn.execute("UPDATE backup SET ran_at = ?, file = ?, error = ? WHERE id = 1", (_iso(now), file, error))
    if error:
        log.warning("backup: %s", error)
    return file is not None


def state(conn: sqlite3.Connection, settings: Settings) -> str | None:
    """Setup's Backups item: `unavailable` (shown, never left) with no folder mounted, `done` while the last one worked,
    else None (none yet, or the last failed)."""
    if folder(settings) is None:
        return "unavailable"
    row = _row(conn)
    return "done" if row["ran_at"] is not None and row["error"] is None else None


# --- Settings → Backups ------------------------------------------------------------------------------------

owner_router = APIRouter()


class BackupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at: Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
    keep: Annotated[int, Field(ge=1, le=365)]


def _size(into: Path | None, name: str | None) -> int | None:
    """A copy's bytes, None when it isn't there any more."""
    try:
        return (into / name).lstat().st_size if into and name else None
    except OSError:
        return None


def backup_json(conn: sqlite3.Connection, settings: Settings) -> dict:
    """Where loam backs up (`folder`: LOAM_BACKUP_DIR, None when its environment doesn't say; `mounted`: false with no
    folder), when (`at`, in `timezone`) and how many it keeps, the last one (`last`: when it ran, the copy it made and its
    `size` in bytes, what went wrong; None before the first), and its copies there now, newest first (`backups`)."""
    row, into = _row(conn), folder(settings)
    kept = sorted((p.name for p in into.iterdir() if NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()), key=when,
                  reverse=True) if into else []
    return {"folder": settings.backup_host, "mounted": into is not None, "at": row["at"], "keep": row["keep"],
            "timezone": settings.timezone, "backups": kept,
            "last": None if row["ran_at"] is None else {"at": row["ran_at"], "file": row["file"], "size": _size(into, row["file"]),
                                                           "error": row["error"]}}


@owner_router.get("/backups")
def get_backups(request: Request, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict:
    return backup_json(conn, request.app.state.settings)


@owner_router.put("/backups")
def put_backups(request: Request, body: BackupIn, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict:
    """The time and how many to keep. A time earlier than now with none since makes one due at the next tick; fewer to
    keep deletes the older ones at the next backup."""
    with db.write(conn):
        conn.execute("UPDATE backup SET at = ?, keep = ? WHERE id = 1", (body.at, body.keep))
    return backup_json(conn, request.app.state.settings)
