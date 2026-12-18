"""The notes kept in loam (ADR 0072) in loam's backup: a git bundle of their repository, history and images included, in a table
of the backup's copy of the database (`TABLE`), never of the live one for longer than a restore takes.

- **A backup** (`pack`, from loam.backups.backup) bundles the base after the database is copied, so the notes are never
  older than the database's index of them, unpacks the bundle in a folder of its own to check it, and only then puts it in
  the copy. It only reads the base, so it needs no lock: what it bundles is one commit, whatever is written meanwhile.
- **A restore** (loam.cli.restore) checks the bundle the same way (`check`) and refuses a damaged one before anything is
  replaced. The bundle goes into the live database with the rest, in the same transaction.
- **loam's next start** (`finish`) takes the base to the bundle's commit, with nothing else running yet, then clears the
  table. The version before stays in the repository, under vault.KEPT. A base that's missing is made from the bundle; what's
  in its place and doesn't read as one is moved aside, never deleted. Stopped anywhere, the table still has the bundle and the
  next start does it again. One it can't finish (a full disk) stops the start: loam never runs on half a restore.
- **A database without a bundle** leaves the base as it is, but for one an offline restore kept (ADR 0056), a link to the live
  database as it was: its commit is in a version kept, and the base goes back to that (vault.Repo.back).
- **After the nightly backup** (`tidy`, loam.integrations.scheduler) git tidies the base (vault.Repo.gc) under its run lock.

The base is the one beside the database the connection is on, so a start on a copy elsewhere (scripts/lib.sh's start_on_copy)
unpacks there. A bundle comes from a file someone gave: only its HEAD is read, into a ref loam names, git checks every object
as it comes in, and no configuration, hook or other ref is in a bundle to begin with."""

import logging
import os
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from loam import db
from loam.integrations import core, store, vault

log = logging.getLogger("loam")

TABLE = "notes_bundle"
CHUNK = 4 * 1024 * 1024
SIGNATURE = b"# v2 git bundle\n"  # what loam makes; a later version's header can ask for more (a partial one, say)
SCRATCH = ".restoring"  # in vaults/: where a restore unpacks; never `.<id>.*`, which a clone clears
DRILL = "loam-restore-drill.md"  # scripts/restore-drill.sh's test note
DRILL_TEXT = b"loam restore drill: this note must survive a backup and a restore.\n"


class Damaged(RuntimeError):
    """The notes in a backup don't unpack."""


class Base(NamedTuple):
    """The base kept in loam that a database knows."""
    id: int
    folder: Path
    source_id: int | None
    cursor: str | None


def _base(conn: sqlite3.Connection, live: Path) -> Base | None:
    """The database's base, its folder beside `live`."""
    row = conn.execute("SELECT i.id, s.id, s.cursor FROM integration i LEFT JOIN integration_source s ON s.integration_id = i.id"
                       " WHERE i.kind = 'vault' AND json_extract(i.config_json, '$.local') ORDER BY i.id").fetchone()
    return Base(row[0], core.workdir(str(live), vault.Vault, row[0]), row[1], row[2]) if row else None


def _file(conn: sqlite3.Connection) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()[2])


def _repo(folder: Path) -> vault.Repo:
    """Git on a base, under the vaults' own rules (a local one's: no secret, no network); what it warns of is logged."""
    return vault.Repo(SimpleNamespace(config=vault.VaultConfig(local=True), workdir=folder,
                                      warn=lambda text: log.warning("The notes kept in loam: %s", text)))  # a source's warning


def _table(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone() is not None


def holds(conn: sqlite3.Connection) -> bool:
    return _table(conn) and conn.execute(f"SELECT 1 FROM {TABLE}").fetchone() is not None


def _take(repo: vault.Repo, source: Path, *refs: str) -> None:
    """These refs from a bundle or a repository beside this one, every object checked. `file` is the transport a path takes,
    off for everything else (vault.SAFE). staff-engineer: fsckObjects is a second guard: the checkout after it already
    refuses a path such as `..` or `.git`, and it costs one read of what's fetched."""
    repo.git("fetch", "-q", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", "--no-recurse-submodules", "--", str(source),
             *refs, config=("protocol.file.allow=always", "fetch.fsckObjects=true"), timeout=vault.CLONE_TIMEOUT)


def _fresh(bundle: Path, scratch: Path) -> tuple[vault.Repo, str]:
    """A new base in `scratch` with the bundle's HEAD and its history, every object there and checked, nothing checked out
    yet; and that commit."""
    with open(bundle, "rb") as f:
        if f.read(len(SIGNATURE)) != SIGNATURE:
            raise Damaged("its notes don't unpack: they aren't a git bundle loam made")
    repo = _repo(scratch / "base")
    repo.init()
    _take(repo, bundle, "+HEAD:refs/loam/restored")
    return repo, repo.out("rev-parse", "--verify", "refs/loam/restored^{commit}")


def _written(conn: sqlite3.Connection, scratch: Path) -> Path:
    """The database's bundle as a file in `scratch`."""
    bundle = scratch / "notes.bundle"
    with open(bundle, "wb") as out:
        for (data,) in conn.execute(f"SELECT data FROM {TABLE} ORDER BY id"):
            if not isinstance(data, bytes):
                raise Damaged("its notes don't unpack: they aren't a git bundle loam made")
            out.write(data)
    return bundle


# --- into a backup, and checked before a restore ------------------------------------------------------------------------


def pack(copy: sqlite3.Connection, live: Path, scratch: Path) -> None:
    """The notes of the database at `live` into `copy`, the backup just made of it; `scratch` is a folder of the backup's
    own. Raises when they can't be in it, and `copy` is then as it was."""
    if holds(copy):
        raise RuntimeError("a restore is waiting for loam to start again: restart loam, then back up")
    base = _base(copy, live)
    if base is None or (base.cursor is None and not base.folder.exists()):  # none, or one its first sync hasn't made yet
        return
    bundle = scratch / "notes.bundle"
    try:
        repo = _repo(base.folder)
        repo.whole()
        repo.git("bundle", "create", "-q", "--version=2", str(bundle), "HEAD", timeout=vault.CLONE_TIMEOUT)
        _fresh(bundle, scratch)
    except core.IntegrationError as exc:
        raise RuntimeError(f"the notes kept in loam can't be backed up: {exc}") from None
    with db.write(copy), open(bundle, "rb") as data:
        copy.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (id INTEGER PRIMARY KEY, data BLOB NOT NULL)")
        while chunk := data.read(CHUNK):
            copy.execute(f"INSERT INTO {TABLE} (data) VALUES (?)", (chunk,))


def check(backup: sqlite3.Connection, scratch: Path) -> None:
    """Raises Damaged for a backup whose notes don't unpack: done here as the next start will. Nothing for one without."""
    if not holds(backup):
        return
    try:
        repo, commit = _fresh(_written(backup, scratch), scratch)
        repo.git("reset", "-q", "--hard", commit)
    except core.RetryableError as exc:
        raise RuntimeError(f"its notes couldn't be checked: {exc}") from None
    except core.IntegrationError as exc:
        raise Damaged(f"its notes don't unpack: they're damaged, or there's no room here to check them ({exc})") from None


def tidy(conn: sqlite3.Connection, holding: Callable[..., AbstractContextManager]) -> None:
    """git's tidying of the base (vault.Repo.gc), after the night's backup, under its run lock (`holding`, the scheduler's:
    a sync waits for its next tick, a write WRITE_WAIT, as for a sync). Never raises: what stopped it is logged, and the base is
    as it was. Not for a base switched off, one that needs your attention, or one a restore is waiting to put back (`holds`);
    nor while its branch is behind the commit the index is of (vault.Vault._kept), whose notes saved since may be in the
    branch's reflog alone, which git's tidying expires after 30 days."""
    base = _base(conn, _file(conn))
    if base is None or not base.folder.exists():  # none, or one its first sync hasn't made yet
        return
    try:
        with holding(base.id, vault.RUN_TIMEOUT, "notes", core.RetryableError("a sync or a write held the notes all along")):
            base = _base(conn, _file(conn))  # as it is now, under the lock
            enabled, health = conn.execute("SELECT enabled, health FROM integration WHERE id = ?", (base.id,)).fetchone()
            if not enabled or health == store.HEALTH_ATTENTION or holds(conn):
                return
            repo = _repo(base.folder)
            repo.whole()
            if (cursor := vault.Cursor.load(base.cursor)) and not repo.ancestor(cursor.head, "HEAD"):
                log.warning("Notes: git's tidying didn't run tonight: the notes kept in loam are at an older version than loam saved last")
                return
            repo.gc()
    except Exception as exc:  # noqa: BLE001: the next night's tries again
        log.warning("Notes: git's tidying didn't run tonight (%s); the notes kept in loam are as they were", exc)


# --- loam's next start ------------------------------------------------------------------------------------------------


def finish(conn: sqlite3.Connection) -> None:
    """What a restore left for loam's start, before anything else uses the base: the notes as the backup has them. The table
    is cleared once they're on disk, and the file shrinks back; each step can be done again."""
    base = _base(conn, _file(conn))
    if not holds(conn):  # also an empty table, which a failed VACUUM left
        if base and (cursor := vault.Cursor.load(base.cursor)):
            with suppress(core.IntegrationError):  # what's wrong with it, its next sync says, and does this again (Vault._kept)
                repo = _repo(base.folder)
                repo.whole()
                if repo.back(cursor.head):
                    _sync_next(conn, base)
                    log.warning("Notes: back at the version this database is of; the one before is kept in %s", repo.place)
    else:
        commit = None
        if base is None:  # no backup of loam's
            log.warning("Notes: the backup restored holds notes, but no notes base kept in loam; they're left out")
        else:
            try:
                commit = _unpack(conn, base.folder)
            except (core.IntegrationError, Damaged, OSError) as exc:
                raise RuntimeError(f"The notes in the backup restored couldn't be put back ({exc}), so loam doesn't start. None of"
                                   " yours were removed. Once its cause is gone (no room on the disk, or no access), start it again;"
                                   " or restore another backup"
                                   " (docs/OPERATIONS.md §F)") from exc
        with db.write(conn):
            conn.execute(f"DELETE FROM {TABLE}")
            cursor = vault.Cursor.load(base.cursor) if commit else None
            if cursor and not _repo(base.folder).ancestor(cursor.head, commit):
                # a sync between the restore and this start moved it to a version the base left again: list every note
                conn.execute("UPDATE integration_source SET cursor = ? WHERE id = ?",
                             (replace(cursor, head=commit, rules=0).dump(), base.source_id))
            if commit:
                _sync_next(conn, base)
    if not _table(conn):
        return
    try:  # the table goes last: while it's there, empty, the next start still gives its room back
        conn.execute("VACUUM")
        conn.execute(f"DROP TABLE {TABLE}")
    except sqlite3.Error as exc:
        log.warning("Notes: restored, but the database keeps the size it had with them until a start with more room (%s)", exc)


def _sync_next(conn: sqlite3.Connection, base: Base) -> None:
    """Its next sync at once: what was wrong with it, which may have stopped its syncs, was the folder's before."""
    with db.write(conn):
        conn.execute("UPDATE integration SET health = 'ok', consecutive_failures = 0, last_error = NULL, next_run_at = ? WHERE id = ?"
                     " AND enabled = 1", (store.now_iso(), base.id))


def _unpack(conn: sqlite3.Connection, folder: Path) -> str:
    """The base at the bundle's commit, on disk; that commit. staff-engineer: inside the start, which the scripts wait two
    minutes for: a base of gigabytes may take longer and be called unhealthy while it finishes. Unpacking aside while loam
    serves is the upgrade."""
    scratch = folder.parent / SCRATCH
    shutil.rmtree(scratch, ignore_errors=True)  # a start's that died
    scratch.mkdir(parents=True)
    try:
        bundle = _written(conn, scratch)
        fresh, commit = _fresh(bundle, scratch)  # before the base is touched: a bundle that doesn't unpack never reaches it
        repo = _repo(folder)
        if why := _unsound(repo, bundle, commit):  # the new one takes its place
            fresh.git("reset", "-q", "--hard", commit)
            if folder.exists():
                aside = folder.with_name(f"{folder.name}-before-restore-{datetime.now(UTC):%Y%m%dT%H%M%SZ}")
                folder.rename(aside)
                log.warning("Notes: %s (%s); it's kept as %s", repo.place, why, aside)
            fresh.dir.rename(folder)
        os.sync()  # the renames and the mark too, which git doesn't sync, before the database lets go of the bundle
        return commit
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _unsound(repo: vault.Repo, bundle: Path, commit: str) -> str | None:
    """The base at `commit`, its version before kept (`Repo.turn`); or why it can't be, when it positively isn't a whole base
    of loam's: missing, not one of loam's, its branch or a note damaged (`whole`, `settle`), or an object of its version
    unreadable. Any other failure (no room, no access) raises: the start stops, with nothing moved."""
    try:
        repo.whole()
        repo.settle()
    except core.RetryableError:
        raise
    except core.ConfigError as exc:
        return str(exc)
    try:
        # every object again, beside what's there: a fetch would take one that's missing or damaged here for had
        repo.git("bundle", "unbundle", str(bundle), timeout=vault.CLONE_TIMEOUT)
        repo.turn(commit)
    except core.RetryableError:
        raise
    except core.IntegrationError:
        # staff-engineer: fsck that can't run at all reads as damaged; then the folder is moved aside whole, nothing lost
        if repo.ok("fsck", "--no-dangling", "--no-progress", "HEAD"):
            raise  # a whole base: the disk or git failed, not it
        return "an object of its version is missing or damaged"
    return None


# --- the restore drill --------------------------------------------------------------------------------------------------


def drill(conn: sqlite3.Connection, step: str) -> str:
    """scripts/restore-drill.sh's steps, on the live base; what to say (nothing: there's no base to drill).
    - `add`: a test note. A commit made beside the index and the working tree, as loam may be using both: its next sync or
      write settles them.
    - `lose`: the folder moved aside, so that only a restore brings the notes back.
    - `check`: the restored base has the test note.
    - `end`: the folder back where it was, or, once a restore made another, the versions it keeps put into that and then
      removed; and the test note gone. Also first in `add`, after a drill that died."""
    base = _base(conn, _file(conn))
    if base is None or base.cursor is None:
        return ""
    folder = base.folder
    lost, repo = folder.with_name(f"{folder.name}-drill"), _repo(folder)
    try:
        if step == "lose":
            folder.rename(lost)
            return f"Moved {folder} away"
        if step == "check":
            repo.whole()
            if repo.tree([DRILL]).get(DRILL) is None:
                raise RuntimeError(f"the restore didn't bring the test note back into {folder}")
            return "The notes are back, the test note with them"
        if step not in ("add", "end"):
            raise ValueError(f"{step}: add, lose, check or end")
        if lost.exists():
            if folder.exists():
                repo.whole()
                old = _repo(lost).head()
                _take(repo, lost, f"+HEAD:{vault.KEPT}{old}", f"+{vault.KEPT}*:{vault.KEPT}*")
                os.sync()
                shutil.rmtree(lost)
            else:
                lost.rename(folder)
        repo.whole()
        _drill_note(repo, step == "add")
        return DRILL if step == "add" else "Removed the test note"
    except core.IntegrationError as exc:
        raise RuntimeError(str(exc)) from None


def _drill_note(repo: vault.Repo, there: bool) -> None:
    head = repo.head()
    entries = [e for e in repo.git("ls-tree", "-z", head).stdout.split(b"\0") if e and not e.endswith(b"\t" + DRILL.encode())]
    if there:
        blob = repo.git("hash-object", "-w", "--stdin", stdin=DRILL_TEXT).stdout.strip()
        entries.append(b"100644 blob " + blob + b"\t" + DRILL.encode())
    tree = repo.git("mktree", "-z", stdin=b"".join(e + b"\0" for e in entries)).stdout.decode().strip()
    if tree != repo.out("rev-parse", f"{head}^{{tree}}"):
        commit = repo.git("commit-tree", tree, "-p", head, "-m", f"{'Create' if there else 'Delete'} {DRILL}").stdout.decode().strip()
        repo.git("update-ref", "HEAD", commit, head)  # only from `head`: never over a write that landed meanwhile
