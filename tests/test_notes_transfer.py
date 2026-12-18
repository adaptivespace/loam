"""Taking notes out of loam and bringing notes in (#96, loam.notes_transfer): the export is the base at its commit, git's
files left out and #private notes in, yours alone."""

import io
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from fake_vault import git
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
