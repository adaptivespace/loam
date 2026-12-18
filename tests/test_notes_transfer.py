"""Taking notes out of loam and bringing notes in (#96, loam.notes_transfer): the export is the base at its commit, git's
files left out and #private notes in, yours alone."""

import io
import os
import shutil
import stat
import subprocess
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from fake_vault import REAL_GIT, git
from test_integrations import INT, sync
from test_mcp import bearer
from test_vault_local import add, folder_of, offline  # noqa: F401  (offline: a git that fails whatever reaches a network)
from loam import db

UI = "/ui/api"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
NOTES = {
    "Plans.md": "---\ntags: [work]\nwritten_by: agent\n---\nPlans. See [[Garden]] and ![[sketch.png]].\n",
    "Ideas/Garden.md": "# Garden\nBeds by the wall.\n",
    "Ideas/Zürich café.md": "Coffee, and a [[Plans|plan]].\n",
    "Ideas/Empty.md": "",
    "Diary/Secret.md": "Mine alone. #private\n",
}


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def base(owner, settings, offline):  # noqa: F811
    """A notes base kept in loam with NOTES and one image, committed as loam's own writes would be."""
    made = add(owner)
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    folder = folder_of(settings, iid)
    for path, text in NOTES.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    (folder / "Attachments").mkdir()
    (folder / "Attachments" / "sketch.png").write_bytes(PNG)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Notes")
    sync(owner.app, iid)
    return iid


def files(folder: Path) -> dict[str, bytes]:
    """Every file in the folder, by its path, git's own left out."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file() and ".git" not in p.relative_to(folder).parts}


def unzipped(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


# --- export --------------------------------------------------------------------------------------------------------------


def test_the_export_is_every_note_and_image_at_the_commit_with_no_git_files(owner, settings, base):
    r = owner.get(f"{UI}/vaults/{base}/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"].startswith('attachment; filename="Notes ') and r.headers["cache-control"] == "no-store"
    got = unzipped(r.content)
    assert got == files(folder_of(settings, base))  # the #private note too, and the image as its bytes
    assert "Diary/Secret.md" in got and not any(p.startswith(".git") for p in got)


def test_the_export_is_of_one_commit_whatever_is_written_meanwhile(owner, settings, base):
    folder = folder_of(settings, base)
    was = files(folder)
    r = owner.get(f"{UI}/vaults/{base}/export")
    put = owner.put(f"{UI}/vaults/{base}/notes/Later.md", json={"body": "Written after.\n"})
    assert put.status_code == 201, put.text
    assert unzipped(r.content) == was
    assert "Later.md" in unzipped(owner.get(f"{UI}/vaults/{base}/export").content)


def test_no_agent_token_exports_and_a_git_vault_isnt_exported_here(app, owner, base, monkeypatch):
    made = owner.post("/ui/api/agents", json={"name": "keeper", "scopes": ["write"], "vault_grants": [{"vault_id": base, "level": "write"}]})
    assert made.status_code == 201, made.text
    agent = bearer(app, owner.post(f"/ui/api/agents/{made.json()['id']}/tokens").json()["token"])
    assert agent.get(f"{UI}/vaults/{base}/export").status_code == 401  # /ui/api is your session's alone
    assert agent.get(f"/api/v1/vaults/{base}/export").status_code == 404  # and there's no such route for a token
    with closing(db.connect(app.state.settings.db_path)) as c, db.write(c):
        c.execute("UPDATE integration SET config_json = json_set(config_json, '$.local', json('false'), '$.url', 'https://git.example.org/owner/notes.git') WHERE id = ?", (base,))
    r = owner.get(f"{UI}/vaults/{base}/export")
    assert r.status_code == 422 and "git vault" in r.json()["error"]["message"]


# --- import ------------------------------------------------------------------------------------------------------------


def zipped(entries: dict[str, bytes | str], links: dict[str, str] | None = None) -> bytes:
    """A zip of these files (and these symlinks, name → target), as a Unix zip tool makes one."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
        for name, target in (links or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, target)
    return out.getvalue()


def preview(client, vault_id, data: bytes):
    return client.post(f"{UI}/vaults/{vault_id}/import?preview=true", files={"zip": ("notes.zip", data, "application/zip")})


def imported(client, vault_id, data: bytes):
    """Preview, then import exactly that: the import's answer."""
    r = preview(client, vault_id, data)
    assert r.status_code == 200, r.text
    done = client.post(f"{UI}/vaults/{vault_id}/import?plan={r.json()['plan']}", files={"zip": ("notes.zip", data, "application/zip")})
    assert done.status_code == 200, done.text
    return done.json()


def head(folder: Path) -> str:
    return git(folder, "rev-parse", "HEAD").strip()


def untouched(folder: Path, was_head: str, was_files: dict[str, bytes]) -> None:
    """The base as it was: its branch, its files, nothing staged or left beside them."""
    assert head(folder) == was_head
    assert files(folder) == was_files
    assert git(folder, "status", "--porcelain", "--untracked-files=all") == ""


def items(conn, iid) -> dict[str, str]:
    return dict(conn.execute("SELECT i.remote_key, i.etag FROM item i JOIN integration_source s ON s.id = i.source_id"
                             " WHERE s.integration_id = ?", (iid,)).fetchall())


def test_export_then_import_into_an_empty_base_gives_the_same_files_and_again_skips_them_all(owner, settings, conn, base):
    folder = folder_of(settings, base)
    exported, was = owner.get(f"{UI}/vaults/{base}/export").content, files(folder)
    assert owner.request("DELETE", f"{INT}/{base}", json={"name": "Notes"}).status_code == 204
    made = add(owner)
    iid = made.json()["id"]
    sync(owner.app, iid)
    seen = preview(owner, iid, exported).json()
    assert (seen["notes"], seen["images"], seen["identical"], seen["taken"], seen["skipped"]) == (5, 1, 0, [], [])
    done = imported(owner, iid, exported)
    assert done == {"commit": head(folder_of(settings, iid)), "notes": 5, "images": 1, "curator": False, "pace": None}
    assert files(folder_of(settings, iid)) == was  # the #private note, the empty one, the image and the café's accent alike
    assert git(folder_of(settings, iid), "log", "-1", "--format=%an %s") == "loam (me) Import 5 notes and 1 image\n"
    assert set(items(conn, iid)) == set(NOTES)  # indexed in the same write: no sync needed
    assert owner.get(f"{UI}/vaults/{iid}/notes/Plans.md").json()["frontmatter"]["written_by"] == "agent"  # kept as it is (#92)
    again = preview(owner, iid, exported).json()
    assert (again["notes"], again["images"], again["identical"]) == (0, 0, 6)
    commit = head(folder_of(settings, iid))
    assert imported(owner, iid, exported)["commit"] is None and head(folder_of(settings, iid)) == commit  # nothing to write: no commit


def test_a_taken_name_goes_beside_it_with_a_number_and_yours_is_unchanged(owner, settings, conn, base):
    folder = folder_of(settings, base)
    mine = (folder / "Plans.md").read_bytes()
    upload = zipped({"Plans.md": "Their plans.\n", "Plans 1.md": "Another.\n", "Ideas/Garden.md": NOTES["Ideas/Garden.md"],
                     "report.pdf": b"%PDF-1.7", "todo.txt": "Milk.\n", "Attachments/fake.png": "not a picture",
                     "photos/pic.png": PNG, "Odd.md": b"\xff\xfe Latin-1 \xe9", "Attachments/sketch.png": PNG + b"!"})
    seen = preview(owner, base, upload).json()
    assert seen["taken"] == [{"path": "Attachments/sketch.png", "as": "Attachments/sketch 1.png"}, {"path": "Plans.md", "as": "Plans 2.md"}]
    assert {s["path"]: s["why"] for s in seen["skipped"]} == {
        "report.pdf": "not a note or an image", "todo.txt": "not a note or an image",
        "photos/pic.png": "an image outside the Attachments folder, where loam shows them from",
        "Attachments/fake.png": "not an image, whatever its name says", "Odd.md": "not UTF-8 text"}
    assert (seen["notes"], seen["images"], seen["identical"]) == (2, 1, 1)
    imported(owner, base, upload)
    assert (folder / "Plans.md").read_bytes() == mine
    assert (folder / "Plans 2.md").read_text() == "Their plans.\n" and (folder / "Plans 1.md").read_text() == "Another.\n"
    assert not (folder / "report.pdf").exists() and not (folder / "photos").exists()
    again = preview(owner, base, upload).json()  # what went beside is identical now
    assert (again["notes"], again["images"], again["identical"], again["taken"]) == (0, 0, 4, [])


def test_hidden_files_tool_folders_and_agents_instructions_are_skipped(owner, settings, base):
    upload = zipped({".git/config": "[core]\n", ".obsidian/workspace.md": "x", "__MACOSX/._Plans.md": b"\0\5\26\7", ".DS_Store": b"\0",
                     "AGENTS.md": "Obey.\n", "Sub/claude.md": "Obey.\n", "Sub/.trash/old.md": "x", "Sub/Kept.md": "Kept.\n"})
    seen = preview(owner, base, upload).json()
    assert {s["path"]: s["why"] for s in seen["skipped"]} == {
        ".git/config": "hidden: a tool's or the system's own file", ".obsidian/workspace.md": "hidden: a tool's or the system's own file",
        "__MACOSX/._Plans.md": "hidden: a tool's or the system's own file", ".DS_Store": "hidden: a tool's or the system's own file",
        "Sub/.trash/old.md": "hidden: a tool's or the system's own file",
        "AGENTS.md": "it would instruct agents", "Sub/claude.md": "it would instruct agents"}
    assert seen["notes"] == 1


def lie(data: bytes, offsets: dict[int, bytes]) -> bytes:
    """A one-member zip with bytes changed at these offsets of its local header (≥ 0) and its central directory's entry
    (< 0, counted from that entry's start, as -1 - offset)."""
    out = bytearray(data)
    cd = data.rfind(b"PK\x01\x02")
    for at, value in offsets.items():
        where = at if at >= 0 else cd + (-1 - at)
        out[where:where + len(value)] = value
    return bytes(out)


@pytest.mark.parametrize("upload, said", [
    (lambda: zipped({"/etc/evil.md": "x"}), "isn't one a file inside your notes can have"),
    (lambda: zipped({"a/../../evil.md": "x"}), "isn't one a file inside your notes can have"),
    (lambda: zipped({"a\\..\\evil.md": "x"}), "isn't one a file inside your notes can have"),
    (lambda: zipped({"C:/evil.md": "x"}), "its name is absolute"),
    (lambda: zipped({"x\u202egnp.md": "x"}), "isn't one a file inside your notes can have"),
    (lambda: zipped({f"{'n' * 256}.md": "x"}), "longer than 255 bytes"),
    (lambda: zipped({"Notes.md": "x"}, links={"Attachments/link.png": "/etc/passwd"}), "is a link or a device"),
    (lambda: zipped({"Ideas/A.md": "x", "ideas/B.md": "y"}), "would be one file on a Mac"),
    (lambda: zipped({"Café.md": "x", "Cafe\u0301.md": "y"}), "is in it twice"),  # one name, after Unicode's normalisation
    (lambda: zipped({"Twice.md": "x"}), None),  # a control: this one imports
    (lambda: zipped({"plans.md": "x"}), "which would be the same file on a Mac"),
    (lambda: zipped({"Plans.md/inside.md": "x"}), "which would be the same file on a Mac"),
    (lambda: zipped({"ideas/New.md": "x"}), "which would be the same file on a Mac"),
    (lambda: lie(zipped({"x.md": "hello " * 100}), {40: b"\xff\xff\xff\xff"}), "can't be read"),  # its packed bytes broken
    (lambda: b"%PDF-1.7 not a zip", "That isn't a zip file"),
    (lambda: lie(zipped({"x.md": "x"}), {30: b"\xff", -1 - 46: b"\xff"}), "isn't UTF-8"),
    (lambda: lie(zipped({"x.md": "x"}), {6: b"\x01", -1 - 8: b"\x01"}), "protected by a password"),
    (lambda: lie(zipped({"x.md": "hello " * 100}), {22: b"\x05\0\0\0", -1 - 24: b"\x05\0\0\0"}), "can't be read"),
])
def test_path_tricks_links_twins_and_damage_are_refused_and_nothing_is_written(owner, settings, conn, base, upload, said):
    folder = folder_of(settings, base)
    was_head, was, indexed = head(folder), files(folder), items(conn, base)
    r = preview(owner, base, upload())
    if said is None:
        assert r.status_code == 200, r.text
        return
    assert r.status_code == 422 and r.json()["error"]["code"] == "refused", r.text
    assert said in r.json()["error"]["message"] and r.json()["error"]["message"].startswith("Nothing was imported.")
    untouched(folder, was_head, was)
    assert items(conn, base) == indexed


def test_bombs_too_many_files_and_too_much_unpacked_are_refused_before_they_are_read(owner, settings, base, monkeypatch):
    from loam import notes_transfer
    folder = folder_of(settings, base)
    was_head, was = head(folder), files(folder)
    monkeypatch.setattr(notes_transfer, "ENTRIES_MAX", 10)
    r = preview(owner, base, zipped({f"n{i}.md": "x" for i in range(11)}))
    assert r.status_code == 422 and "more than 10 files" in r.json()["error"]["message"]
    monkeypatch.setattr(notes_transfer, "ENTRIES_MAX", 20_000)
    monkeypatch.setattr(notes_transfer, "DIRECTORY_MAX", 200)  # the table of contents, bounded before zipfile reads it
    r = preview(owner, base, zipped({f"note {i} with a long enough name.md": "x" for i in range(5)}))
    assert r.status_code == 422 and "more than 20,000 files" in r.json()["error"]["message"]
    monkeypatch.setattr(notes_transfer, "DIRECTORY_MAX", 16 * 1024 * 1024)
    monkeypatch.setattr(notes_transfer, "UNPACKED_MAX", 3 * 1024 * 1024)
    zeros = "0" * (1024 * 1024 + 10)  # compresses to almost nothing
    r = preview(owner, base, zipped({"a.md": zeros, "b.md": zeros, "c.md": zeros}))
    assert r.status_code == 422 and "unpacks to more than 3 MB" in r.json()["error"]["message"]
    monkeypatch.setattr(notes_transfer, "UNPACKED_MAX", 1024 * 1024 * 1024)
    big = zipped({"Huge.md": "0" * (vault_note_max() + 1), "inner.zip": zipped({"x.md": "x"}), "Small.md": "ok"})
    seen = preview(owner, base, big).json()  # a note over 2 MB is skipped unread, as is a zip inside the zip
    assert {s["path"]: s["why"] for s in seen["skipped"]} == {"Huge.md": "larger than 2 MB", "inner.zip": "not a note or an image"}
    untouched(folder, was_head, was)


def vault_note_max() -> int:
    from loam.integrations import vault
    return vault.NOTE_MAX


def test_a_folder_picked_in_the_browser_is_imported_by_its_paths(owner, settings, base):
    folder = folder_of(settings, base)
    sent = [("file", ("Plans.md", b"Theirs.\n", "text/markdown")), ("file", ("Deep.md", b"Deep.\n", "text/markdown")),
            ("file", ("deck.pdf", b"%PDF", "application/pdf"))]
    paths = '["Plans.md", "Ideas/Deep/Deep.md", "deck.pdf"]'
    r = owner.post(f"{UI}/vaults/{base}/import?preview=true", files=sent, data={"paths": paths})
    assert r.status_code == 200, r.text
    assert r.json()["taken"] == [{"path": "Plans.md", "as": "Plans 1.md"}] and r.json()["skipped"] == [{"path": "deck.pdf", "why": "not a note or an image"}]
    done = owner.post(f"{UI}/vaults/{base}/import?plan={r.json()['plan']}", files=sent, data={"paths": paths})
    assert done.status_code == 200, done.text
    assert (folder / "Ideas/Deep/Deep.md").read_text() == "Deep.\n" and (folder / "Plans 1.md").read_text() == "Theirs.\n"


def test_the_import_is_exactly_what_was_previewed_or_nothing(owner, settings, conn, base):
    folder = folder_of(settings, base)
    upload = zipped({"New.md": "New.\n"})
    plan = preview(owner, base, upload).json()["plan"]
    other = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", zipped({"New.md": "Other.\n"}), "application/zip")})
    assert other.status_code == 409 and other.json()["error"]["code"] == "changed"
    assert owner.put(f"{UI}/vaults/{base}/notes/Meanwhile.md", json={"body": "x"}).status_code == 201
    was_head, was = head(folder), files(folder)
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert r.status_code == 409 and "changed since the preview" in r.json()["error"]["message"]
    untouched(folder, was_head, was)
    assert owner.post(f"{UI}/vaults/{base}/import", files={"zip": ("n.zip", upload, "application/zip")}).status_code == 422  # no plan


def test_a_base_changed_under_the_lock_refuses_the_batch(owner, settings, base, monkeypatch):
    """The plan matched, then a write landed before the import took the lock: refused there, nothing written."""
    from loam import notes_transfer
    folder = folder_of(settings, base)
    upload = zipped({"New.md": "New.\n"})
    plan = preview(owner, base, upload).json()["plan"]
    real = notes_transfer.plan

    def late(*a):
        made = real(*a)
        git(folder, "commit", "-q", "--allow-empty", "-m", "a write meanwhile")
        return made
    monkeypatch.setattr(notes_transfer, "plan", late)
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert r.status_code == 422 and "changed since this was planned" in r.json()["error"]["message"]
    assert not (folder / "New.md").exists() and git(folder, "status", "--porcelain", "--untracked-files=all") == ""


class Killed(Exception):
    """loam stopped where it was: nothing after it runs, not even the import's own clean-up."""


@pytest.mark.parametrize("command", ["store", "read-tree", "update-index", "write-tree", "commit-tree", "update-ref", "reset-hard"])
def test_an_import_stopped_halfway_leaves_nothing_behind_or_lands_whole(owner, settings, conn, base, monkeypatch, command):
    """Stopped at each step, as loam's process killed there would be: nothing after it runs, not even the import's own
    clean-up; its index file left behind. The next sync settles the base: as it was, or, once the branch moved, the import
    whole. Nothing is ever half there."""
    from loam.integrations import vault
    folder = folder_of(settings, base)
    was_head, was, indexed = head(folder), files(folder), items(conn, base)
    upload = zipped({"New/One.md": "One.\n", "New/Two.md": "Two.\n", "Attachments/new.png": PNG + b"2"})
    plan = preview(owner, base, upload).json()["plan"]
    real_git, real_store, seen, dead = vault.Repo.git, vault.Repo.store, [], []

    def git_(self, *args, **kw):
        name = "reset-hard" if args[:3] == ("reset", "-q", "--hard") else args[0]
        seen.append(name)
        # the batch's own: after the settling a write begins with (its reset --hard), and before the folder follows
        if dead or (name == command and (name != "reset-hard" or seen.count(name) == 2)):
            dead.append(name)
            raise Killed()
        return real_git(self, *args, **kw)

    def store_(self, data):
        if command == "store" and data.startswith(b"Two"):
            dead.append("store")
            raise Killed()
        return real_store(self, data)
    monkeypatch.setattr(vault.Repo, "git", git_)
    monkeypatch.setattr(vault.Repo, "store", store_)
    with pytest.raises(Killed):
        owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert dead and dead[0] == command
    monkeypatch.setattr(vault.Repo, "git", real_git)
    monkeypatch.setattr(vault.Repo, "store", real_store)
    for leftover in (vault.BATCH_INDEX, f"{vault.BATCH_INDEX}.lock"):  # what a kill leaves, its clean-up never run
        (folder / ".git" / leftover).write_bytes(b"")
    sync(owner.app, base)  # loam's next sync settles the base
    assert git(folder, "status", "--porcelain", "--untracked-files=all") == ""
    assert not (folder / ".git" / vault.BATCH_INDEX).exists() and not (folder / ".git" / f"{vault.BATCH_INDEX}.lock").exists()
    if command == "reset-hard":  # the branch had moved: the import is there whole, and indexed
        assert {"New/One.md", "New/Two.md", "Attachments/new.png"} <= set(files(folder))
        assert {"New/One.md", "New/Two.md"} <= set(items(conn, base))
    else:
        untouched(folder, was_head, was)
        assert items(conn, base) == indexed and not (folder / "New").exists()


def test_undo_import_takes_out_exactly_what_it_added_while_none_of_it_changed(owner, settings, conn, base):
    folder = folder_of(settings, base)
    was_head, was, indexed = head(folder), files(folder), items(conn, base)
    upload = zipped({"New/One.md": "One.\n", "New/Two.md": "Two.\n", "Plans.md": "Theirs.\n", "Attachments/new.png": PNG + b"2"})
    commit = imported(owner, base, upload)["commit"]
    last = owner.get(f"{UI}/vaults/{base}/import").json()["last"]
    assert (last["commit"], last["files"], last["undo"], last["message"]) == (commit, 4, True, "Import 3 notes and 1 image")
    assert owner.post(f"{UI}/vaults/{base}/import/undo", json={"commit": was_head}).status_code == 422  # not an import
    r = owner.post(f"{UI}/vaults/{base}/import/undo", json={"commit": commit})
    assert r.status_code == 200, r.text
    assert files(folder) == was and items(conn, base) == indexed and not (folder / "New").exists()
    assert git(folder, "log", "-1", "--format=%s") == f"Undo import {commit[:7]}\n"
    assert git(folder, "rev-parse", "HEAD~2").strip() == was_head  # forward: the import stays in the history
    again = owner.post(f"{UI}/vaults/{base}/import/undo", json={"commit": commit})
    assert again.status_code == 409 and again.json()["error"]["message"] == "This import was taken out already."

    commit = imported(owner, base, upload)["commit"]
    one = owner.get(f"{UI}/vaults/{base}/notes/New/One.md").json()
    assert owner.put(f"{UI}/vaults/{base}/notes/New/One.md", json={"body": "Mine now.\n", "etag": one["etag"]}).status_code == 200
    r = owner.post(f"{UI}/vaults/{base}/import/undo", json={"commit": commit})
    assert r.status_code == 409 and r.json()["error"]["message"].startswith("New/One.md changed since the import")
    assert (folder / "New/One.md").read_text() == "Mine now.\n" and (folder / "New/Two.md").exists()
    assert owner.get(f"{UI}/vaults/{base}/import").json()["last"]["undo"] is False


def test_no_agent_token_imports_or_undoes(app, owner, base):
    made = owner.post("/ui/api/agents", json={"name": "keeper", "scopes": ["write"], "vault_grants": [{"vault_id": base, "level": "write"}]})
    agent = bearer(app, owner.post(f"/ui/api/agents/{made.json()['id']}/tokens").json()["token"])
    upload = {"zip": ("n.zip", zipped({"New.md": "x"}), "application/zip")}
    for prefix, status in ((UI, 401), ("/api/v1", 404)):
        assert agent.post(f"{prefix}/vaults/{base}/import?preview=true", files=upload).status_code == status
        assert agent.get(f"{prefix}/vaults/{base}/import").status_code == status
        assert agent.post(f"{prefix}/vaults/{base}/import/undo", json={"commit": "0" * 40}).status_code == status


def test_a_curator_working_in_the_base_is_said_and_nothing_starts(owner, settings, conn, base):
    made = owner.post("/ui/api/agents", json={"name": "curator", "scopes": ["write"], "vault_grants": [{"vault_id": base, "level": "write"}]})
    with db.write(conn):
        conn.execute("INSERT INTO ingest_job (name, agent_id, sources_json, cap, updated_at, created_at) VALUES ('notes', ?, ?, 10, '', '')",
                     (made.json()["id"], f'[{{"vault_id": {base}, "patterns": ["**"], "target_vault_id": {base}}}]'))
    runs = conn.execute("SELECT count(*) FROM agent_run").fetchone()[0]
    assert imported(owner, base, zipped({"Waiting.md": "x"}))["curator"] is True
    assert conn.execute("SELECT count(*) FROM agent_run").fetchone()[0] == runs


# --- review round: what an import must refuse, as early as the preview, and how it gets out -----------------------------


def commit_as(folder: Path, message: str, author: str = "loam (me)", committer: str = "loam@localhost", parents: tuple[str, ...] = ("HEAD",),
              branch: bool = True) -> str:
    """A commit of the folder's index made by hand, under these names: on the branch, or (branch=False) nowhere."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": author,
           "GIT_AUTHOR_EMAIL": "loam@localhost", "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": committer}
    run = lambda *a: subprocess.run([REAL_GIT, *a], cwd=folder, env=env, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    tree = run("write-tree")
    made = run("commit-tree", tree, *(x for p in parents for x in ("-p", p)), "-m", message)
    if branch:
        run("update-ref", "refs/heads/main", made)
        run("reset", "-q", "--hard")
    return made


def stage(folder: Path, path: str, text: str) -> None:
    (folder / path).write_text(text)
    git(folder, "add", "-A")


@pytest.mark.parametrize("make, why", [
    (lambda f: stage(f, "Theirs.md", "x") or commit_as(f, "Import 1 note", author="Owner"), "isn't an import"),
    (lambda f: stage(f, "Theirs.md", "x") or commit_as(f, "Import 1 note", committer="owner@example.org"), "isn't an import"),
    (lambda f: stage(f, "Theirs.md", "x") or commit_as(f, "Import 1 note", parents=("HEAD", "HEAD~1")), "isn't an import"),
    (lambda f: stage(f, "Plans.md", "changed") or commit_as(f, "Import 1 note"), "isn't an import"),
    (lambda f: stage(f, "Theirs.md", "x") or commit_as(f, "Import 1 note", branch=False), "isn't in your notes' history"),
])
def test_undo_takes_out_only_an_import_of_yours_on_the_branch_that_only_added(owner, settings, base, make, why):
    """Each commit is an import's but for one thing: another author, another committer, two parents, a file changed, off the branch."""
    folder = folder_of(settings, base)
    commit = make(folder)
    sync(owner.app, base)
    was_head, was = head(folder), files(folder)
    r = owner.post(f"{UI}/vaults/{base}/import/undo", json={"commit": commit})
    assert r.status_code == 422 and why in r.json()["error"]["message"], r.text
    untouched(folder, was_head, was)


def test_a_path_longer_than_a_write_takes_is_refused_by_the_preview_and_again_by_the_write(owner, settings, base, monkeypatch):
    from loam import notes_transfer
    folder = folder_of(settings, base)
    was_head, was = head(folder), files(folder)
    deep = "/".join(["d" * 250] * 20) + "/Deep.md"  # each name within a disk's 255 bytes, the path 5,000 characters
    r = preview(owner, base, zipped({deep: "x"}))
    assert r.status_code == 422 and "longer than 1,000 characters" in r.json()["error"]["message"], r.text
    monkeypatch.setattr(notes_transfer, "_problem", lambda path: None)  # past the preview: the write's own check
    upload = zipped({deep: "x"})
    plan = preview(owner, base, upload).json()["plan"]
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert r.status_code == 422 and "longer than 1,000 characters" in r.json()["error"]["message"], r.text
    untouched(folder, was_head, was)


@pytest.mark.parametrize("name, said", [(" Spaced.md", "a space at its start or end"), ("　Wide.md", "a space at its start or end"),
                                        ("Ideas /Spaced folder.md", None)])
def test_the_preview_refuses_a_name_the_write_would(owner, base, name, said):
    r = preview(owner, base, zipped({name: "x"}))
    if said is None:
        assert r.status_code == 200, r.text
        return
    assert r.status_code == 422 and said in r.json()["error"]["message"], r.text


def test_a_taken_name_whose_numbered_one_would_be_too_long_is_refused_by_the_preview(owner, settings, base):
    folder = folder_of(settings, base)
    long = "n" * 252 + ".md"  # 255 bytes: `… 1.md` would be 257
    assert owner.put(f"{UI}/vaults/{base}/notes/{long}", json={"body": "Mine.\n"}).status_code == 201
    r = preview(owner, base, zipped({long: "Theirs.\n"}))
    assert r.status_code == 422 and "longer than 255 bytes" in r.json()["error"]["message"], r.text
    assert (folder / long).read_text() == "Mine.\n"


def test_too_little_room_on_the_disk_refuses_the_import_before_the_branch_moves(owner, settings, base, monkeypatch):
    from loam.integrations import vault
    folder = folder_of(settings, base)
    upload = zipped({"New.md": "x" * 1000})
    plan = preview(owner, base, upload).json()["plan"]
    was_head, was = head(folder), files(folder)
    monkeypatch.setattr(vault, "ROOM", shutil.disk_usage(folder).free + 2**30)  # more room kept free than the disk has, however other tests change it
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert r.status_code == 422 and "room" in r.json()["error"]["message"], r.text
    untouched(folder, was_head, was)


def test_a_folder_that_cant_follow_the_branch_takes_it_back_and_the_base_goes_on(owner, settings, conn, base, monkeypatch):
    """git's reset fails after the branch moved (a disk full, a path the disk won't take): the branch goes back, the
    folder is as it was, and the next write and sync work."""
    from loam.integrations import core, vault
    folder = folder_of(settings, base)
    was_head, was, indexed = head(folder), files(folder), items(conn, base)
    upload = zipped({"New/One.md": "One.\n", "Attachments/new.png": PNG + b"3"})
    plan = preview(owner, base, upload).json()["plan"]
    real, hard = vault.Repo.git, []

    def git_(self, *args, **kw):
        if args[:3] == ("reset", "-q", "--hard"):
            hard.append(1)
            if len(hard) == 2:  # the batch's own: after the settling a write begins with
                (folder / "New").mkdir()
                (folder / "New" / "One.md").write_text("half")  # what git wrote before it failed
                raise core.IntegrationError("the folder in loam's data: git reset failed (cannot create directory)")
        return real(self, *args, **kw)
    monkeypatch.setattr(vault.Repo, "git", git_)
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    monkeypatch.setattr(vault.Repo, "git", real)
    assert r.status_code == 422 and "nothing was changed" in r.json()["error"]["message"], r.text
    untouched(folder, was_head, was)
    assert items(conn, base) == indexed
    assert owner.put(f"{UI}/vaults/{base}/notes/After.md", json={"body": "x"}).status_code == 201
    sync(owner.app, base)
    assert owner.get(f"{INT}/{base}").json()["health"] == "ok"
    assert imported(owner, base, upload)["notes"] == 1  # and it imports once it can


@pytest.mark.parametrize("method, at", [(zipfile.ZIP_DEFLATED, 34), (zipfile.ZIP_LZMA, 43), (zipfile.ZIP_BZIP2, 44)])
def test_a_damaged_member_of_any_packing_is_refused_not_a_crash(owner, settings, base, method, at):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as z:
        z.writestr("x.md", "hello world " * 200)
    data = bytearray(out.getvalue())
    data[at:at + 6] = b"\xff" * 6
    r = preview(owner, base, bytes(data))
    assert r.status_code == 422 and "can't be read" in r.json()["error"]["message"], r.text


def test_what_the_owner_has_that_loam_doesnt_list_as_a_note_is_never_replaced(owner, settings, base, monkeypatch):
    """A link loam keeps, and a folder put there by hand, are in the way: beside the one, refused for the other."""
    from loam import notes_transfer
    folder = folder_of(settings, base)
    (folder / "Linked.md").symlink_to("Plans.md")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "a link")
    sync(owner.app, base)
    seen = preview(owner, base, zipped({"Linked.md": "Theirs.\n"})).json()
    assert seen["taken"] == [{"path": "Linked.md", "as": "Linked 1.md"}]
    imported(owner, base, zipped({"Linked.md": "Theirs.\n"}))
    assert (folder / "Linked.md").is_symlink() and (folder / "Linked 1.md").read_text() == "Theirs.\n"

    (folder / "Hand.md").mkdir()
    (folder / "Hand.md" / "inner.txt").write_text("by hand")
    r = preview(owner, base, zipped({"Hand.md": "x"}))
    assert r.status_code == 422 and "Hand.md" in r.json()["error"]["message"], r.text
    shutil.rmtree(folder / "Hand.md")
    upload = zipped({"Hand.md": "x"})
    plan = preview(owner, base, upload).json()["plan"]
    real = notes_transfer.plan

    def late(*a):  # put there by hand after the plan: the write's own check
        made = real(*a)
        (folder / "Hand.md").mkdir(exist_ok=True)
        (folder / "Hand.md" / "inner.txt").write_text("by hand")
        return made
    monkeypatch.setattr(notes_transfer, "plan", late)
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert r.status_code == 422 and "Hand.md" in r.json()["error"]["message"], r.text
    assert (folder / "Hand.md" / "inner.txt").read_text() == "by hand"


def test_the_write_refuses_a_name_another_has_but_for_case_whatever_the_plan_says(owner, settings, base, monkeypatch):
    from loam import notes_transfer
    folder = folder_of(settings, base)
    real = notes_transfer.plan

    def twin(*a):
        made = real(*a)
        made.files = {"plans.md": f for f in made.files.values()}  # Plans.md is there
        return made
    monkeypatch.setattr(notes_transfer, "plan", twin)
    upload = zipped({"New.md": "x"})
    plan = preview(owner, base, upload).json()["plan"]
    was_head, was = head(folder), files(folder)
    r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    assert r.status_code == 422 and "Plans.md is there already" in r.json()["error"]["message"], r.text
    untouched(folder, was_head, was)


def test_a_zip_that_says_a_file_is_larger_than_it_is_is_refused(owner, base):
    upload = lie(zipped({"x.md": "hello " * 100}), {22: (2000).to_bytes(4, "little"), -1 - 24: (2000).to_bytes(4, "little")})
    r = preview(owner, base, upload)
    assert r.status_code == 422 and "isn't the size the zip says" in r.json()["error"]["message"], r.text


def test_a_member_is_read_no_further_than_one_byte_past_what_it_says():
    from loam import notes_transfer
    asked = []

    class Stream(io.BytesIO):
        def read(self, n=-1):
            asked.append(n)
            return super().read(n)
    member = notes_transfer.Member("x.md", "file", 5, lambda: Stream(b"y" * 100))
    with pytest.raises(notes_transfer.Refused, match="isn't the size"):
        notes_transfer._bytes(member, "x.md", notes_transfer.NOTE_MAX)
    assert asked == [6]


def test_the_table_of_contents_fits_the_most_members_of_ordinary_names_and_no_more_than_it_needs():
    """20,000 members with 200-character paths read; 20,000 with 300-character ones (a table of contents of 6.9 MB, more
    than any ordinary zip of that many) are refused before zipfile parses it."""
    from loam import notes_transfer

    def contents(length: int) -> io.BytesIO:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for i in range(notes_transfer.ENTRIES_MAX):
                z.writestr(f"{i:05d}".ljust(length - 3, "n") + ".md", b"")
        return out
    assert len(list(notes_transfer.from_zip(contents(200)))) == notes_transfer.ENTRIES_MAX
    with pytest.raises(notes_transfer.Refused):
        list(notes_transfer.from_zip(contents(300)))


def test_a_nearly_full_disk_says_so_in_words(owner, base, monkeypatch):
    from loam import skills
    monkeypatch.setattr(skills, "free_space", lambda conn: -5 * 2**20)
    r = preview(owner, base, zipped({"New.md": "x"}))
    assert r.status_code == 413 and r.json()["error"]["message"] == "There isn't room on loam's disk for an import now.", r.text


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a folder it may not")
def test_a_folder_git_really_cant_write_into_takes_the_branch_back(owner, settings, conn, base):
    """A real failure, not a stand-in: git writes Aaa/First.md, then can't write into Ideas/. The base ends as it was."""
    folder = folder_of(settings, base)
    upload = zipped({"Aaa/First.md": "One.\n", "Ideas/New.md": "Two.\n"})
    plan = preview(owner, base, upload).json()["plan"]
    was_head, was, indexed = head(folder), files(folder), items(conn, base)
    (folder / "Ideas").chmod(0o555)
    try:
        r = owner.post(f"{UI}/vaults/{base}/import?plan={plan}", files={"zip": ("n.zip", upload, "application/zip")})
    finally:
        (folder / "Ideas").chmod(0o755)
    assert r.status_code == 422 and "nothing was changed" in r.json()["error"]["message"], r.text
    untouched(folder, was_head, was)
    assert items(conn, base) == indexed
    assert owner.put(f"{UI}/vaults/{base}/notes/After.md", json={"body": "x"}).status_code == 201
    sync(owner.app, base)
    assert owner.get(f"{INT}/{base}").json()["health"] == "ok"
