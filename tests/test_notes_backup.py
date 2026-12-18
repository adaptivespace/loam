"""The notes kept in loam in its backup (loam.notes_backup, ADR 0072): in the copy of the database, never in the live one;
back with a restore, in place or offline, and the version before with its undo; and whatever stops it, wherever it stops,
no version of them is lost."""

import gc
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing, suppress
from pathlib import Path
from types import SimpleNamespace

import pytest

from fake_vault import NOTES, REAL_GIT, VaultRemote, git
from test_integrations import detail, drive, sync
from test_offline_restore import SOURCE
from test_vault import connect, items, write
from test_vault_local import add, conn, cursor, files, folder_of, head, put  # noqa: F401  (conn: a fixture)
from loam import backups, cli, db, notes_backup, offline_restore
from loam.app import start_database
from loam.integrations import core, store, vault

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


@pytest.fixture
def base(app, owner, settings):
    """A notes base with a folder of notes, one of them changed since, and an image."""
    iid = add(owner).json()["id"]
    for path, text in list(NOTES.items())[:4]:
        assert put(owner, iid, path, text).status_code == 201, path
    first = put(owner, iid, "Today.md", "One.\n")
    assert put(owner, iid, "Today.md", "Two.\n", first.json()["etag"]).status_code == 200
    folder = folder_of(settings, iid)
    (folder / "Attachments").mkdir(exist_ok=True)
    (folder / "Attachments" / "a.png").write_bytes(PNG)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "An image")
    sync(app, iid)
    return iid


def tree(folder: Path) -> str:
    """Every file's blob id, at HEAD."""
    return git(folder, "ls-tree", "-r", "HEAD")


def on_disk(folder: Path) -> dict[str, bytes]:
    return {p: b for p, b in files(folder).items() if not p.startswith(".git/")}


def has_bundle(path) -> bool:
    with closing(sqlite3.connect(path)) as c:
        return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name = 'notes_bundle'").fetchone()
                    and c.execute("SELECT count(*) FROM notes_bundle").fetchone()[0])


def start(settings) -> None:
    """loam's start; a notes base and the database's cursor agree after it, before anything syncs or writes."""
    with closing(db.connect(settings.db_path)) as c:
        start_database(c, None)
        for row in store.list_integrations(c):
            folder, cur = folder_of(settings, row["id"]), cursor(c, row["id"])
            if vault.only_copy(folder) and cur and subprocess.run([REAL_GIT, "cat-file", "-e", cur.head], cwd=folder, capture_output=True).returncode == 0:
                git(folder, "merge-base", "--is-ancestor", cur.head, "HEAD")  # raises when it isn't


def kept(folder: Path) -> set[str]:
    return set(git(folder, "for-each-ref", "--format=%(objectname)", vault.KEPT).split())


def change(app, conn, iid) -> None:
    """After the backup: a note changed, one deleted, one added."""
    etag = items(conn)["Today.md"]["etag"]
    write(app, conn, iid, core.WriteOp("update", "Today.md", etag, {"body": "Three.\n"}))
    gone = next(iter(NOTES))
    write(app, conn, iid, core.WriteOp("delete", gone, items(conn)[gone]["etag"]))
    write(app, conn, iid, core.WriteOp("create", fields={"path": "Since.md", "body": "Since.\n"}))


def writes_first(owner, conn, iid, folder) -> None:
    """A write before any sync is taken, and moves the cursor with it."""
    name = f"First {head(folder)[:7]}.md"
    assert put(owner, iid, name, "Before any sync.\n").status_code == 201
    assert cursor(conn, iid).head == head(folder) and name in on_disk(folder)


def assert_synced(app, owner, conn, iid, folder) -> None:
    """The next pull finds nothing to change, and the index is the repository's."""
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "ok" and not any(v for k, v in d["log"][0]["counts"].items()), d["log"][0]
    blobs = {line.split("\t")[1]: line.split()[2] for line in git(folder, "-c", "core.quotePath=false", "ls-tree", "-r", "HEAD").splitlines()}
    assert {k: r["etag"] for k, r in items(conn).items()} == {p: b for p, b in blobs.items() if p.endswith(".md")}
    assert cursor(conn, iid).head == head(folder)


# --- a backup and a restore ------------------------------------------------------------------------------------------------


def test_a_lost_folder_comes_back_with_every_note_its_history_and_images(app, owner, settings, conn, base, tmp_path):
    folder = folder_of(settings, base)
    was, log = tree(folder), git(folder, "log", "--format=%H %an %s")
    size = Path(settings.db_path).stat().st_size
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    assert has_bundle(copy) and not has_bundle(settings.db_path) and Path(settings.db_path).stat().st_size == size
    shutil.rmtree(folder)
    cli.restore(conn, str(copy))
    start(settings)
    assert tree(folder) == was and git(folder, "log", "--format=%H %an %s") == log
    assert on_disk(folder)["Attachments/a.png"] == PNG and vault.only_copy(folder) and git(folder, "remote") == ""
    assert_synced(app, owner, conn, base, folder)
    assert put(owner, base, "After.md", "Written after.\n").status_code == 201
    assert sorted(p.name for p in folder.parent.iterdir()) == [str(base)]


def test_a_restore_takes_the_notes_back_and_the_undo_brings_the_newer_ones(app, owner, settings, conn, base, tmp_path):
    folder = folder_of(settings, base)
    then, then_at = tree(folder), head(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    newer, newer_at = tree(folder), head(folder)
    saved = cli.restore(conn, str(copy))
    start(settings)
    assert (tree(folder), head(folder)) == (then, then_at) and kept(folder) == {newer_at}
    assert on_disk(folder)["Today.md"] == b"Two.\n" and "Since.md" not in on_disk(folder)
    writes_first(owner, conn, base, folder)
    assert_synced(app, owner, conn, base, folder)
    write(app, conn, base, core.WriteOp("create", fields={"path": "Between.md", "body": "x\n"}))
    between = head(folder)
    cli.restore(conn, str(saved))  # --undo
    start(settings)
    assert (tree(folder), head(folder)) == (newer, newer_at) and kept(folder) == {newer_at, between}
    writes_first(owner, conn, base, folder)
    assert_synced(app, owner, conn, base, folder)


def test_the_live_database_gives_the_bundles_room_back(settings, conn, base, tmp_path):
    (folder_of(settings, base) / "big.bin").write_bytes(os.urandom(9 * 1024 * 1024))  # three chunks
    git(folder_of(settings, base), "add", "-A")
    git(folder_of(settings, base), "commit", "-q", "-m", "Big")
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    cli.restore(conn, str(copy))
    start(settings)
    with closing(sqlite3.connect(settings.db_path)) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'notes_bundle'").fetchone()
        pages, size = c.execute("PRAGMA page_count").fetchone()[0], c.execute("PRAGMA page_size").fetchone()[0]
    assert pages * size < copy.stat().st_size - 8 * 1024 * 1024


def test_a_write_during_a_backup_leaves_a_consistent_copy(app, owner, settings, conn, base, tmp_path, monkeypatch):
    """Commits landing while it copies and bundles: the copy's notes are one of those commits, at or after its index's."""
    stop, pack, copied = threading.Event(), notes_backup.pack, threading.Event()

    def writing():
        with closing(db.connect(settings.db_path)) as c:
            for i in range(200):
                if stop.is_set():
                    break
                write(app, c, base, core.WriteOp("create", fields={"path": f"Racing {i}.md", "body": f"{i}\n"}))
                if i == 2:
                    copied.set()

    def late(copy, live, scratch):  # the database is copied; notes land before the bundle
        thread.start()
        assert copied.wait(60)
        pack(copy, live, scratch)

    thread = threading.Thread(target=writing)
    monkeypatch.setattr(notes_backup, "pack", late)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    stop.set()
    thread.join()
    monkeypatch.undo()
    folder = folder_of(settings, base)
    commits = git(folder, "rev-list", "HEAD").split()
    cli.restore(conn, str(copy))
    indexed = cursor(conn, base).head
    start(settings)
    assert head(folder) in commits and commits.index(head(folder)) < commits.index(indexed)
    sync(app, base)
    assert_synced(app, owner, conn, base, folder)
    assert "Racing 2.md" in items(conn)


def test_a_backup_without_the_notes_fails_and_replaces_nothing(settings, conn, base, tmp_path):
    folder, target = folder_of(settings, base), tmp_path / "copy.db"
    backups.backup(conn, str(target))
    before = target.read_bytes()
    blob = git(folder, "rev-parse", "HEAD:Today.md").strip()
    lost = folder / ".git" / "objects" / blob[:2] / blob[2:]
    content = lost.read_bytes()
    lost.chmod(0o644)
    for damage in (lost.unlink, lambda: lost.write_bytes(content[:-4]), lambda: folder.rename(folder.parent / "moved")):
        damage()
        with pytest.raises(RuntimeError, match="the notes kept in loam can't be backed up"):
            backups.backup(conn, str(target))
        assert target.read_bytes() == before and [p.name for p in tmp_path.glob(".loam-backup-*")] == []


def test_a_damaged_pack_that_git_bundle_copies_fails_the_backup(settings, conn, base, tmp_path):
    """git bundle create copies a pack's bytes as they are: only unpacking the bundle, as a restore will, finds the damage."""
    folder = folder_of(settings, base)
    git(folder, "repack", "-q", "-a", "-d")
    [pack] = (folder / ".git" / "objects" / "pack").glob("*.pack")
    data = bytearray(pack.read_bytes())
    data[len(data) // 2] ^= 0xFF
    pack.chmod(0o644)
    pack.write_bytes(bytes(data))
    with pytest.raises(RuntimeError, match="the notes kept in loam can't be backed up"):
        backups.backup(conn, str(tmp_path / "copy.db"))
    assert not (tmp_path / "copy.db").exists()


def test_the_nightly_backup_says_so_and_prunes_nothing(app, owner, settings, conn, base, tmp_path):
    import dataclasses
    from datetime import UTC, datetime
    (tmp_path / "backups").mkdir()
    s = dataclasses.replace(settings, backup_dir=tmp_path / "backups")
    old = tmp_path / "backups" / "loam-2026-01-01-000000Z-scheduled.db"
    old.write_bytes(b"a good one")
    with db.write(conn):
        conn.execute("UPDATE backup SET keep = 1")
    folder_of(settings, base).rename(folder_of(settings, base).parent / "moved")
    backups.run(conn, s, datetime(2026, 12, 1, 12, 0, tzinfo=UTC))
    row = conn.execute("SELECT file, error FROM backup").fetchone()
    assert row["file"] is None and "the notes kept in loam can't be backed up" in row["error"] and "is missing" in row["error"]
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [old.name]


def test_a_base_not_made_yet_and_a_git_vault_are_no_part_of_it(app, owner, settings, conn, monkeypatch, tmp_path):
    connect(owner, VaultRemote(monkeypatch))
    assert not has_bundle(backups.backup(conn, str(tmp_path / "git.db")))
    iid = add(owner).json()["id"]
    with db.write(conn):  # as before its first sync
        conn.execute("UPDATE integration_source SET cursor = NULL WHERE integration_id = ?", (iid,))
    shutil.rmtree(folder_of(settings, iid))
    assert not has_bundle(backups.backup(conn, str(tmp_path / "new.db")))


# --- what's there already -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("damage", ["a missing blob", "a corrupt blob", "a missing older blob", "a missing blob, its file changed", "an empty branch", "no .git", "a git vault's clone"])
def test_a_damaged_base_is_moved_aside_whole_and_the_backups_takes_its_place(app, owner, settings, conn, base, tmp_path, damage):
    """A restore is the way out of a damaged base: it isn't stopped by one, and deletes none of it. git's copy of a note
    whose file has its text is made again from it (ADR 0072), and the base stays where it is."""
    folder = folder_of(settings, base)
    then = tree(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    name = "Since.md" if damage != "a missing older blob" else "Attachments/a.png"  # only the version being left has Since.md
    blob = git(folder, "rev-parse", f"HEAD:{name}").strip()
    lost = folder / ".git" / "objects" / blob[:2] / blob[2:]
    if damage in ("a missing blob", "a missing older blob", "a missing blob, its file changed"):
        lost.unlink()
        if damage.endswith("changed"):
            (folder / name).write_text("Edited where git can't see it.\n")
    elif damage == "a corrupt blob":
        lost.chmod(0o644)
        lost.write_bytes(b"x" * 20)
    elif damage == "an empty branch":
        (folder / ".git" / "refs" / "heads" / "main").write_text("")
    elif damage == "no .git":
        shutil.rmtree(folder / ".git")
    else:
        (folder / ".git" / vault.ONLY_COPY).unlink()
    before = files(folder)
    cli.restore(conn, str(copy))
    with db.write(conn):  # as a sync may have recorded it, which stops its syncs
        conn.execute("UPDATE integration SET health = 'needs_attention', last_error = 'damaged'")
    start(settings)
    assert detail(owner, base)["health"] == "ok"
    assert tree(folder) == then and on_disk(folder)["Attachments/a.png"] == PNG
    git(folder, "fsck", "--full")  # raises on any object missing or damaged
    aside = [p for p in folder.parent.iterdir() if p != folder]
    if damage in ("a missing blob", "a corrupt blob", "a missing older blob"):  # made again from its file, or the backup has it
        assert aside == [] and git(folder, "show", f"{kept(folder).pop()}:Since.md") == "Since.\n"
        return
    assert len(aside) == 1 and aside[0].name.startswith(f"{base}-before-restore-")
    left = files(aside[0])
    assert {k: left.get(k) for k in before if "/objects/" in k or not k.startswith(".git/")} \
        == {k: v for k, v in before.items() if "/objects/" in k or not k.startswith(".git/")}
    assert_synced(app, owner, conn, base, folder)


def test_a_backup_from_before_this_and_one_with_no_notes_leave_them_alone(app, owner, settings, conn, base, tmp_path):
    folder, plain = folder_of(settings, base), tmp_path / "plain.db"
    with closing(sqlite3.connect(plain)) as dest:  # as scripts/deploy.sh copies it, and an earlier loam
        conn.backup(dest)
    change(app, conn, base)
    at, was = head(folder), files(folder)
    cli.restore(conn, str(plain))
    start(settings)
    assert head(folder) == at and kept(folder) == set() and files(folder) == was
    sync(app, base)
    assert_synced(app, owner, conn, base, folder)  # the index follows the notes
    with closing(sqlite3.connect(plain)) as dest:  # and one from before there was a base
        dest.execute("DELETE FROM integration")
        dest.commit()
    cli.restore(conn, str(plain))
    start(settings)
    assert head(folder) == at and kept(folder) == set()


def test_notes_for_a_base_the_backup_doesnt_know_touch_nothing(settings, conn, base, tmp_path):
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    with closing(sqlite3.connect(copy)) as c:
        c.execute("DELETE FROM integration")
        c.commit()
    was = files(folder_of(settings, base))
    cli.restore(conn, str(copy))
    start(settings)
    assert files(folder_of(settings, base)) == was and sorted(p.name for p in folder_of(settings, base).parent.iterdir()) == [str(base)]
    assert not has_bundle(settings.db_path)


def test_a_start_on_a_copy_works_and_leaves_the_live_base_alone(settings, conn, base, tmp_path, monkeypatch):
    """scripts/lib.sh's start_on_copy, with LOAM_DB naming the live one as the image's environment does."""
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    (folder_of(settings, base) / "Not committed.md").write_text("x")
    was, elsewhere = files(Path(settings.db_path).parent / "vaults"), tmp_path / "elsewhere"
    elsewhere.mkdir()
    shutil.copy(copy, elsewhere / "loam.db")
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    with closing(db.connect(str(elsewhere / "loam.db"))) as c:
        start_database(c, None)
    assert files(Path(settings.db_path).parent / "vaults") == was
    assert tree(elsewhere / "vaults" / str(base)) == tree(folder_of(settings, base))


# --- a damaged or hostile bundle --------------------------------------------------------------------------------------------


def rebundle(copy: Path, data: bytes | None = None, change=None) -> None:
    with closing(sqlite3.connect(copy)) as c:
        if data is None:
            data = change(b"".join(r[0] for r in c.execute("SELECT data FROM notes_bundle ORDER BY id")))
        c.execute("DELETE FROM notes_bundle")
        c.execute("INSERT INTO notes_bundle (data) VALUES (?)", (data,))
        c.commit()


def flipped(data: bytes) -> bytes:
    at = len(data) // 2
    return data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1:]


@pytest.mark.parametrize("damage", [lambda d: d[:-100], flipped, lambda d: b"", lambda d: b"garbage" * 99,
                                    lambda d: d.replace(b"# v2 git bundle\n", b"# v3 git bundle\n@filter=blob:none\n", 1)])
def test_a_damaged_bundle_is_refused_before_anything_changes(settings, conn, base, tmp_path, damage, capsys, monkeypatch):
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    rebundle(copy, change=damage)
    data = Path(settings.db_path).parent
    was = files(data / "vaults")
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_TOTP_KEY", settings.totp_key)
    assert cli.main(["restore", str(copy)]) == offline_restore.REFUSED
    assert "its notes don't unpack" in capsys.readouterr().err
    assert files(data / "vaults") == was and not has_bundle(settings.db_path) and not list(data.glob("loam-before-restore-*"))
    with closing(db.connect(str(copy))) as c:  # put in place by hand: the start stops, the base beside it as it was
        c.execute("PRAGMA journal_mode=DELETE")
    here = tmp_path / "by-hand"
    shutil.copytree(data / "vaults", here / "vaults")
    shutil.copy(copy, here / "loam.db")
    write_over = git(here / "vaults" / str(base), "commit", "-q", "--allow-empty", "-m", "Since")
    assert write_over == ""
    was = files(here / "vaults")
    with closing(db.connect(str(here / "loam.db"))) as c, pytest.raises(RuntimeError, match="so loam doesn't start"):
        start_database(c, None)
    assert files(here / "vaults") == was
    assert sorted(p.name for p in (here / "vaults").iterdir()) == [str(base)] and has_bundle(here / "loam.db")


def hostile(tmp_path: Path, entry: bytes) -> bytes:
    """A bundle whose commit's tree has this entry, as git itself would never make one."""
    repo = tmp_path / "hostile"
    repo.mkdir()
    run = lambda *a, stdin=b"": subprocess.run([REAL_GIT, *a], cwd=repo, input=stdin, capture_output=True, check=True).stdout.strip().decode()  # noqa: E731
    run("init", "-q", "-b", "main")
    blob = run("hash-object", "-w", "--stdin", stdin=b"#!/bin/sh\ntouch ran\n")
    inner = run("hash-object", "-t", "tree", "-w", "--literally", "--stdin", stdin=b"100755 post-checkout\0" + bytes.fromhex(blob))
    top = run("hash-object", "-t", "tree", "-w", "--literally", "--stdin", stdin=b"40000 " + entry + b"\0" + bytes.fromhex(inner))
    commit = run("-c", "user.name=a", "-c", "user.email=a@example.com", "commit-tree", top, "-m", "x")
    run("update-ref", "refs/heads/main", commit)
    run("bundle", "create", "-q", "out.bundle", "HEAD")
    return (repo / "out.bundle").read_bytes()


@pytest.mark.parametrize("entry", [b"..", b".git", b".GIT", b"a/../../b", b"a/.git"])
def test_a_bundle_that_would_write_outside_the_notes_is_refused(settings, conn, base, tmp_path, entry):
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    rebundle(copy, hostile(tmp_path, entry))
    with pytest.raises(cli.Refused, match="don't unpack"):
        cli.restore(conn, str(copy))


def test_a_bundles_refs_and_links_reach_nothing(settings, conn, base, tmp_path):
    """Its other refs, whatever their names, aren't read; a link in its notes is a link in the folder, never followed."""
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    other, folder = tmp_path / "other", folder_of(settings, base)
    git(tmp_path, "clone", "-q", str(folder), str(other))
    outside = tmp_path / "outside"
    outside.mkdir()
    (other / "Linked").symlink_to(outside)
    (other / ".gitattributes").write_text("* filter=evil\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "A link")
    git(other, "update-ref", f"{vault.KEPT}evil", "HEAD")
    git(other, "bundle", "create", "-q", str(tmp_path / "b"), "HEAD", f"{vault.KEPT}evil", "refs/heads/main")
    rebundle(copy, (tmp_path / "b").read_bytes())
    was = head(folder)
    cli.restore(conn, str(copy))
    start(settings)
    assert head(folder) == head(other) and (folder / "Linked").is_symlink() and list(outside.iterdir()) == []
    assert git(folder, "for-each-ref", "--format=%(refname)").split() == ["refs/heads/main", f"{vault.KEPT}{was}"]


# --- offline, and its undo ----------------------------------------------------------------------------------------------------


def restore_offline(settings, backup: Path) -> Path:
    gc.collect()  # the app's connections
    with open(backup, "rb") as f:
        return offline_restore.run(Path(settings.db_path), f, (sys.executable, "-m", "loam.cli"))


@pytest.fixture
def stopped(app, settings, monkeypatch):
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_TOTP_KEY", settings.totp_key)


@pytest.mark.parametrize("synced", [False, True])
def test_an_offline_restore_then_an_undo(app, owner, settings, conn, base, tmp_path, stopped, synced):
    """The database an offline restore keeps has no notes in it: its commit finds them. Also once a sync ran between the
    undo and loam's restart."""
    folder = folder_of(settings, base)
    then = head(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    newer = head(folder)
    conn.close()
    saved = restore_offline(settings, copy)
    assert head(folder) == newer and not has_bundle(saved)  # a restore while loam is stopped touches no note
    start(settings)
    assert head(folder) == then and kept(folder) == {newer}
    with closing(db.connect(settings.db_path)) as c:
        writes_first(owner, c, base, folder)
        assert_synced(app, owner, c, base, folder)
        at_undo = head(folder)
        cli.restore(c, str(saved))  # --undo
    if synced:  # the sync takes it there (Vault._kept), not a needs attention
        sync(app, base)
        assert head(folder) == newer and detail(owner, base)["health"] == "ok"
    else:  # the start does, also when an earlier one's VACUUM failed and left the table, empty
        with closing(sqlite3.connect(settings.db_path)) as c:
            c.execute("CREATE TABLE notes_bundle (id INTEGER PRIMARY KEY, data BLOB NOT NULL)")
    start(settings)
    assert head(folder) == newer and kept(folder) == {newer, at_undo}
    with closing(sqlite3.connect(settings.db_path)) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'notes_bundle'").fetchone()
    with closing(db.connect(settings.db_path)) as c:
        writes_first(owner, c, base, folder)
        assert_synced(app, owner, c, base, folder)
    last = head(folder)
    start(settings)  # and a start later changes nothing
    assert head(folder) == last


@pytest.mark.parametrize("failing", ["unbundle", "update-ref", "a pack folder loam can't write to"])
def test_a_failure_of_the_disk_or_git_stops_the_start_and_moves_nothing(app, owner, settings, conn, base, tmp_path, monkeypatch, failing):
    """Not a damaged base: the start stops with the folder as it was, and once the cause is gone it finishes, the newer
    version kept."""
    folder = folder_of(settings, base)
    then_at = head(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    newer, newer_at = tree(folder), head(folder)
    cli.restore(conn, str(copy))
    pack = folder / ".git" / "objects" / "pack"
    if failing in ("unbundle", "update-ref"):
        real = vault.Repo.git

        def full(self, *args, **kwargs):
            if failing in args:
                raise core.IntegrationError(f"{self.place}: git {args[0]} failed (No space left on device)")
            return real(self, *args, **kwargs)
        monkeypatch.setattr(vault.Repo, "git", full)
    else:
        pack.chmod(0o555)
    with pytest.raises(RuntimeError, match="so loam doesn't start. None of yours were removed"):
        start(settings)
    assert (tree(folder), head(folder), kept(folder)) == (newer, newer_at, set()) and [p.name for p in folder.parent.iterdir()] == [folder.name]
    monkeypatch.undo()
    pack.chmod(0o755)
    start(settings)
    assert head(folder) == then_at and kept(folder) == {newer_at} and [p.name for p in folder.parent.iterdir()] == [folder.name]
    assert_synced(app, owner, conn, base, folder)
    writes_first(owner, conn, base, folder)


def test_an_undo_after_keep_brings_back_the_version_the_restore_replaced(app, owner, settings, conn, base, tmp_path):
    """Keep's versions and a restore's share refs/loam/kept/, each named by its commit: neither takes the other's place."""
    folder = folder_of(settings, base)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    newer, newer_at = tree(folder), head(folder)
    saved = cli.restore(conn, str(copy))
    start(settings)
    writes_first(owner, conn, base, folder)
    written = head(folder)
    aside = git(folder, "commit-tree", f"{written}^{{tree}}", "-p", f"{written}^", "-m", "Elsewhere").strip()
    git(folder, "update-ref", "refs/heads/main", aside)  # gone back, and not the written one's past: Keep's to settle
    sync(app, base)
    assert detail(owner, base)["keep"] is True
    assert owner.post(f"/ui/api/integrations/{base}/keep").status_code == 200
    kept_now = head(folder)
    assert {newer_at, written} <= kept(folder)
    cli.restore(conn, str(saved))  # --undo
    start(settings)
    assert (tree(folder), head(folder)) == (newer, newer_at) and {newer_at, written, kept_now} <= kept(folder)
    assert_synced(app, owner, conn, base, folder)
    writes_first(owner, conn, base, folder)
    assert detail(owner, base)["keep"] is False


def test_a_copy_of_the_folder_from_before_a_restore_put_back_by_hand_is_listed_as_it_is(app, owner, settings, conn, base, tmp_path):
    """Not the way back (that's --undo), and no version goes: what's in it is indexed, with a warning (ADR 0072)."""
    folder = folder_of(settings, base)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    shutil.copytree(folder, tmp_path / "by hand", symlinks=True)
    cli.restore(conn, str(copy))
    start(settings)
    write(app, conn, base, core.WriteOp("create", fields={"path": "After.md", "body": "After.\n"}))
    shutil.rmtree(folder)
    (tmp_path / "by hand").rename(folder)
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "warning" and "older copy" in d["log"][0]["message"], d
    assert "Since.md" in items(conn) and "After.md" not in items(conn) and cursor(conn, base).head == head(folder)
    writes_first(owner, conn, base, folder)


def test_a_start_after_a_restore_never_takes_a_sync_in_between_for_an_undo(app, owner, settings, conn, base, tmp_path):
    """A sync that ran between a restore and the restart recorded the newer version in the restored database."""
    folder = folder_of(settings, base)
    then = head(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    write(app, conn, base, core.WriteOp("create", fields={"path": "Since.md", "body": "Since.\n"}))
    newer = head(folder)
    cli.restore(conn, str(copy))
    sync(app, base)
    assert cursor(conn, base).head == newer
    for _ in range(2):
        start(settings)
        assert head(folder) == then and kept(folder) == {newer}
    sync(app, base)
    assert "Since.md" not in items(conn)
    assert_synced(app, owner, conn, base, folder)


def test_a_waiting_restore_is_no_state_to_back_up(app, settings, conn, base, tmp_path):
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    cli.restore(conn, str(copy))
    with pytest.raises(RuntimeError, match="restart loam, then back up"):
        backups.backup(conn, str(tmp_path / "second.db"))
    saved = cli.restore(conn, str(copy))  # but a second restore keeps it, with its notes
    assert has_bundle(saved)
    start(settings)
    assert has_bundle(backups.backup(conn, str(tmp_path / "second.db")))


# --- stopped anywhere -----------------------------------------------------------------------------------------------------------

# Run in a process of its own: the start's finish(), stopped (os._exit, as a KILL) as it reaches line CUT of FILE (notes_backup.py
# or vault.py) within finish(), that is after the line before it ran. CUT 0: never; it prints the lines it ran.
STOPPED = """import json, os, sys
sys.path.insert(0, sys.argv[1])
from loam import db, notes_backup
from loam.integrations import vault
which, cut, ran = sys.argv[3], int(sys.argv[4]), set()
watched = {notes_backup.__file__: "notes_backup", vault.__file__: "vault"}
def trace(frame, event, arg):
    name = watched.get(frame.f_code.co_filename)
    if frame.f_code.co_name not in ("finish", "_unpack", "_fresh", "turn", "init", "settle"):  # those that change something
        return None
    if event == "line":
        if name == which and frame.f_lineno == cut:
            os._exit(99)
        ran.add((name, frame.f_lineno))
    return trace
conn = db.connect(sys.argv[2])
sys.settrace(trace)
notes_backup.finish(conn)
sys.settrace(None)
conn.close()
print(json.dumps(sorted(ran)))"""


def stopped_at(data: Path, which: str, cut: int) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", STOPPED, str(SOURCE.parent.parent), str(data / "loam.db"), which, str(cut)],
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("live", ["newer", "gone", "damaged", "undo"])
def test_stopped_after_any_line_no_version_is_lost_and_the_next_start_finishes(app, settings, conn, base, tmp_path, live, stopped):
    """Whatever line the start's unpacking stops after, the version before the restore is in the repository or where it was
    moved to, the backup's is there or still in the database, and the next start ends as if it had never stopped."""
    folder = folder_of(settings, base)
    then = head(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    newer = head(folder)
    if live == "undo":
        conn.close()
        saved = restore_offline(settings, copy)
        start(settings)
        with closing(sqlite3.connect(saved)) as src, closing(db.connect(settings.db_path)) as dest:
            src.backup(dest)
        then, newer = newer, then  # it goes back to the newer, and keeps the backup's
    else:
        cli.restore(conn, str(copy))
        conn.close()
        if live == "gone":
            shutil.rmtree(folder)
        if live == "damaged":
            (folder / ".git" / "refs" / "heads" / "main").write_text("")
    ready = tmp_path / "ready"
    ready.mkdir()
    with closing(sqlite3.connect(settings.db_path)) as src, closing(sqlite3.connect(ready / "loam.db")) as dest:
        src.backup(dest)
    shutil.copytree(folder.parent, ready / "vaults")

    def finished(data: Path) -> None:
        at = data / "vaults" / str(base)
        assert head(at) == then and git(at, "status", "--porcelain") == "" and vault.only_copy(at)
        assert not has_bundle(data / "loam.db")
        others = [p for p in (data / "vaults").iterdir() if p != at]
        if live in ("newer", "undo"):
            assert newer in kept(at) and others == []
        if live == "damaged":
            assert len(others) == 1 and git(others[0], "cat-file", "-t", newer).strip() == "commit"

    whole = tmp_path / "whole"
    shutil.copytree(ready, whole)
    full = stopped_at(whole, "", 0)
    assert full.returncode == 0, full.stderr
    finished(whole)
    ran = json.loads(full.stdout)
    assert len(ran) > 10, ran
    for which, cut in ran:
        data = tmp_path / f"{which}-{cut}"
        shutil.copytree(ready, data)
        run = stopped_at(data, which, cut)
        assert run.returncode == 99, (which, cut, run.stderr)
        found = [p for p in (data / "vaults").glob("[0-9]*") if subprocess.run(
            [REAL_GIT, "cat-file", "-e", newer], cwd=p, capture_output=True, env={**os.environ, "GIT_CEILING_DIRECTORIES": str(p.parent)}).returncode == 0]
        assert found or live == "gone", (which, cut)
        at = data / "vaults" / str(base)
        assert has_bundle(data / "loam.db") or live == "undo" or head(at) == then, (which, cut)
        with closing(db.connect(str(data / "loam.db"))) as c:
            notes_backup.finish(c)
        finished(data)
        shutil.rmtree(data)


def test_git_killed_while_it_moves_the_base_is_finished_by_the_next_start(settings, conn, base, tmp_path, monkeypatch, app):
    """Each git command that changes the base, killed as it begins and once it's done; a ref's lock left behind."""
    folder = folder_of(settings, base)
    then = head(folder)
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    change(app, conn, base)
    newer = head(folder)
    real = vault.GIT
    for command in ("fetch", "unbundle", "update-ref", "reset"):
        for after in (False, True):
            cli.restore(conn, str(copy))
            wrapper = tmp_path / "killed"
            lock = folder / ".git" / "refs" / "loam" / "kept" / f"{newer}.lock"
            ran = f'"{real}" "$@"\n' if after else ""
            wrapper.write_text(f'#!/bin/bash\nif [[ " $* " == *" {command} "* ]]; then\n{ran}mkdir -p "{lock.parent}"; touch "{lock}"\n'
                               f'kill -9 $PPID; exit 1\nfi\nexec "{real}" "$@"\n')
            wrapper.chmod(0o755)
            died = subprocess.run([sys.executable, "-c", "import sys; from loam import db, notes_backup; from loam.integrations import vault\n"
                                   "vault.GIT = sys.argv[2]; notes_backup.finish(db.connect(sys.argv[1]))", settings.db_path, str(wrapper)],
                                  capture_output=True, text=True, timeout=60)
            assert died.returncode == -9, died.stderr
            assert has_bundle(settings.db_path) and git(folder, "cat-file", "-t", newer).strip() == "commit"
            start(settings)
            assert head(folder) == then and newer in kept(folder)
            with closing(db.connect(settings.db_path)) as c:
                assert vault.only_copy(folder) and not has_bundle(settings.db_path)
            git(folder, "reset", "-q", "--hard", newer)


# --- the drill ----------------------------------------------------------------------------------------------------------------


def test_the_drill_loses_the_folder_and_ends_with_the_notes_as_they_were(app, owner, settings, conn, base, tmp_path):
    folder = folder_of(settings, base)
    was, history = tree(folder), git(folder, "rev-list", "HEAD").split()
    git(folder, "update-ref", f"{vault.KEPT}{history[2]}", history[2])  # a version an earlier restore kept
    assert notes_backup.drill(conn, "add") == notes_backup.DRILL
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    notes_backup.drill(conn, "lose")
    assert not folder.exists()
    cli.restore(conn, str(copy))
    with pytest.raises(RuntimeError, match="is missing"):
        notes_backup.drill(conn, "check")  # not before loam started again
    start(settings)
    assert "test note with them" in notes_backup.drill(conn, "check")
    notes_backup.drill(conn, "end")
    assert tree(folder) == was and set(history) < set(git(folder, "rev-list", "HEAD").split())
    assert history[2] in kept(folder) and [p.name for p in folder.parent.iterdir()] == [str(base)]
    sync(app, base)
    assert_synced(app, owner, conn, base, folder)


def test_a_drill_that_died_is_put_back_first(settings, conn, base):
    folder = folder_of(settings, base)
    was = tree(folder)
    notes_backup.drill(conn, "add")
    notes_backup.drill(conn, "lose")
    notes_backup.drill(conn, "add")
    assert notes_backup.DRILL in tree(folder)
    notes_backup.drill(conn, "end")
    assert tree(folder) == was


def test_without_notes_kept_in_loam_the_drill_has_nothing_to_do(conn):
    assert [notes_backup.drill(conn, step) for step in ("add", "lose", "check", "end")] == ["", "", "", ""]


# --- git's tidying after the nightly backup ---------------------------------------------------------------------------


def loose(folder: Path, n: int = 40) -> list[str]:
    """`n` notes whose blobs git keeps in objects/17/, the one folder `gc --auto` counts to judge all its loose objects:
    past 27 there, it takes the base for one of 6,700 or more (gc.auto) and acts. Returns their blobs."""
    blobs, i = [], 0
    while len(blobs) < n:
        data = f"Loose {i}.\n".encode()
        if (sha := hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()).startswith("17"):
            (folder / f"Loose {i}.md").write_bytes(data)
            blobs.append(sha)
        i += 1
    return blobs


def aged(folder: Path, *shas: str) -> None:
    """Loose objects as a month old: past the two weeks git keeps what nothing reaches."""
    old = time.time() - 30 * 86400
    for sha in shas:
        os.utime(folder / ".git" / "objects" / sha[:2] / sha[2:], (old, old))


def there(folder: Path, sha: str) -> bool:
    return subprocess.run([REAL_GIT, "cat-file", "-e", sha], cwd=folder, capture_output=True).returncode == 0


def git_in(folder: Path) -> list[str]:
    """The processes working in the folder: none once git's tidying returns, so none goes on outside the run lock."""
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        with suppress(OSError):
            if os.readlink(f"/proc/{pid}/cwd").startswith(str(folder)):
                found.append(Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode())
    return found


def test_the_tidying_packs_the_loose_objects_prunes_what_nothing_reaches_and_keeps_a_kept_version(app, owner, settings, conn, base, tmp_path):
    folder = folder_of(settings, base)
    blobs = loose(folder)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Many notes")
    sync(app, base)
    lost = tmp_path / "lost.md"
    lost.write_text("What a stopped import left.\n")
    lost = git(folder, "hash-object", "-w", str(lost)).strip()
    (folder / "Kept.md").write_text("Only in a version a restore kept.\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Kept")
    kept_at = head(folder)
    git(folder, "update-ref", f"{vault.KEPT}{kept_at}", kept_at)
    git(folder, "reset", "-q", "--hard", "HEAD~1")
    git(folder, "reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all")  # the kept ref alone reaches it
    kept_objects = [kept_at, git(folder, "rev-parse", f"{kept_at}^{{tree}}").strip(), git(folder, "rev-parse", f"{kept_at}:Kept.md").strip()]
    aged(folder, lost, *kept_objects)
    assert all(there(folder, b) for b in [*blobs, lost]) and (folder / ".git" / "objects" / "17").is_dir()

    notes_backup.tidy(conn, app.state.scheduler.holding)

    assert not list((folder / ".git" / "objects" / "17").glob("*")), "the loose objects are packed"
    assert all(there(folder, b) for b in blobs) and all(there(folder, o) for o in kept_objects)
    assert not there(folder, lost), "what nothing reaches, two weeks old, is pruned"
    assert git_in(folder) == [] and not (folder / ".git" / "gc.pid").exists() and not (folder / ".git" / "gc.log").exists()
    assert_synced(app, owner, conn, base, folder)


def test_a_write_waits_for_the_tidying_and_a_failure_is_logged_not_raised(app, owner, settings, conn, base, monkeypatch, caplog):
    started, done = threading.Event(), threading.Event()

    def slow(self, timeout=vault.CLONE_TIMEOUT):
        started.set()
        assert done.wait(10)
        raise core.IntegrationError("the notes kept in loam: git gc failed (No space left on device)")

    monkeypatch.setattr(vault.Repo, "gc", slow)
    tidying = threading.Thread(target=notes_backup.tidy, args=(conn, app.state.scheduler.holding))
    tidying.start()
    assert started.wait(10) and app.state.scheduler.is_running(base)
    wrote = []
    writer = threading.Thread(target=lambda: wrote.append(put(owner, base, "During.md", "Written after it.\n").status_code))
    writer.start()
    writer.join(0.5)
    assert wrote == [], "the write waits for the lock"
    done.set()
    tidying.join(10)
    writer.join(10)
    assert wrote == [201] and not tidying.is_alive()
    assert "git's tidying didn't run tonight" in caplog.text and "No space left on device" in caplog.text


def test_a_tidying_past_its_time_is_stopped_whole_and_leaves_none_of_its_own_files(settings, conn, base, tmp_path, monkeypatch):
    """git gc's repack and prune are processes of their own: each is stopped, and what it left that would stop the next
    night's goes; a lock of anyone else's (`loam` drill's, a write's: the settle's to clear) stays."""
    folder, pid = folder_of(settings, base), tmp_path / "pid"
    meta = folder / ".git"
    others = [meta / "index.lock", meta / "refs" / "heads" / f"{git(folder, 'branch', '--show-current').strip()}.lock"]
    its = [meta / "gc.pid", meta / "packed-refs.lock", meta / "objects" / "info" / "commit-graph.lock", meta / "objects" / "pack" / "tmp_pack_x"]
    for f in others:
        f.touch()
    slow = tmp_path / "git"
    slow.write_text(f"#!/bin/sh\ncase \"$*\" in *count-objects*) echo 'prune-packable: 0'; exit 0;; esac\n"
                    + "".join(f": > '{f}'\n" for f in its)
                    + f"sleep 60 >/dev/null 2>&1 &\necho $! > {pid}\nwait\n")  # its output not git's: a stop of git alone returns
    slow.chmod(0o755)
    monkeypatch.setattr(vault, "GIT", str(slow))
    with pytest.raises(core.RetryableError, match="timed out"):
        notes_backup._repo(folder).gc(timeout=1)
    child = Path(f"/proc/{pid.read_text().strip()}/stat")

    def gone() -> bool:
        try:
            return child.read_text().split(") ")[1][0] in "ZX"
        except (FileNotFoundError, ProcessLookupError):
            return True
    deadline = time.monotonic() + 5  # a killed process runs on for a moment before it's gone: its sleep of 60 s would not end in 5
    while not gone() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert gone(), "its child process was stopped too"
    assert [f for f in its if f.exists()] == [] and [f for f in others if f.exists()] == others
    for f in others:
        f.unlink()


def test_a_mended_copy_of_a_damaged_old_version_outlives_the_tidying(settings, conn, base):
    """loam mends a note whose packed copy is damaged with a loose one beside it (vault.Repo.store); `gc --auto`'s
    incremental repack would delete that as packed already, and the version with it."""
    folder = folder_of(settings, base)
    git(folder, "gc", "-q")
    old = git(folder, "rev-parse", "HEAD:Today.md").strip()
    pack = next((folder / ".git" / "objects" / "pack").glob("*.idx"))
    line = next(x.split() for x in git(folder, "verify-pack", "-v", str(pack)).splitlines() if x.startswith(old))
    data = bytearray(pack.with_suffix(".pack").read_bytes())
    data[int(line[4]) + int(line[3]) - 3] ^= 0xFF  # its text, not its header
    pack.with_suffix(".pack").chmod(0o644)
    pack.with_suffix(".pack").write_bytes(bytes(data))
    assert subprocess.run([REAL_GIT, "cat-file", "blob", old], cwd=folder, capture_output=True).returncode != 0
    repo = notes_backup._repo(folder)
    assert repo.store((folder / "Today.md").read_bytes()) == old
    (folder / "Today.md").write_text("Three.\n")
    loose(folder)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Later")

    repo.gc()

    assert git(folder, "cat-file", "blob", old) == "Two.\n" and not list((folder / ".git" / "objects" / "17").glob("*"))


def test_the_repositorys_own_settings_never_change_what_the_tidying_prunes(settings, conn, base, tmp_path):
    folder = folder_of(settings, base)
    git(folder, "config", "gc.pruneExpire", "now")
    fresh = tmp_path / "fresh.md"
    fresh.write_text("Written a moment ago, reached by nothing yet.\n")
    fresh = git(folder, "hash-object", "-w", str(fresh)).strip()
    loose(folder)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Many notes")
    notes_backup._repo(folder).gc()
    assert there(folder, fresh) and not list((folder / ".git" / "objects" / "17").glob("*"))


@pytest.mark.parametrize("state", ["switched off", "needs attention", "a restore waiting"])
def test_a_base_switched_off_needing_attention_or_waiting_for_a_restore_is_never_tidied(app, settings, conn, base, monkeypatch, state):
    tidied = []
    monkeypatch.setattr(vault.Repo, "gc", lambda self, timeout=0: tidied.append(self.dir))
    with db.write(conn):
        if state == "switched off":
            conn.execute("UPDATE integration SET enabled = 0 WHERE id = ?", (base,))
        elif state == "needs attention":
            conn.execute("UPDATE integration SET health = ? WHERE id = ?", (store.HEALTH_ATTENTION, base))
        else:
            conn.execute(f"CREATE TABLE {notes_backup.TABLE} (id INTEGER PRIMARY KEY, data BLOB NOT NULL)")
            conn.execute(f"INSERT INTO {notes_backup.TABLE} (data) VALUES (x'00')")
    notes_backup.tidy(conn, app.state.scheduler.holding)
    assert tidied == []


def test_a_git_vault_and_a_base_that_needs_attention_are_never_tidied(app, owner, settings, conn, base, monkeypatch, caplog, tmp_path):
    with pytest.raises(core.ConfigError, match="only a base kept in loam"):
        vault.Repo(SimpleNamespace(config=vault.VaultConfig(url="https://github.com/owner/notes"), workdir=tmp_path)).gc()
    tidied = []
    monkeypatch.setattr(vault.Repo, "gc", lambda self, timeout=0: tidied.append(self.dir))
    connect(owner, VaultRemote(monkeypatch))
    notes_backup.tidy(conn, app.state.scheduler.holding)
    assert tidied == [folder_of(settings, base)]
    git(folder_of(settings, base), "reset", "-q", "--hard", "HEAD~1")  # its branch went back over notes loam saved
    notes_backup.tidy(conn, app.state.scheduler.holding)
    assert tidied == [folder_of(settings, base)] and "at an older version than loam saved last" in caplog.text
