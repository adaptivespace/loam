"""The notes base kept in loam (ADR 0072): a vault with no git host, whose repository is the only copy of its notes. The
vaults' own tests of writes, renames, conflicts, history and search run on it, imported below, with a git that fails
whatever reaches for a network; then what's its own: it's made once, never again, emptied, replaced or switched, and the
index follows its commits through a crash."""

import json
import os
import shutil
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, cleared
from fake_vault import APPEND_ONLY, HIDDEN, NOTES, REAL_GIT, VaultRemote, git
from test_integrations import INT, detail, drive, sync
from test_mcp import bearer
from test_notes import (  # noqa: F401  (run here on a base kept in loam: `remote` and `base` below are this file's)
    make, setup, test_a_changes_file_shows_its_diff_and_nothing_hidden_or_off_the_branch,
    test_a_note_has_its_text_resolved_links_backlinks_and_provenance,
    test_a_rename_never_writes_into_a_nested_tool_folder, test_a_rename_onto_another_notes_name_keeps_that_notes_links,
    test_a_stale_etag_is_412_with_the_note_and_a_fresh_one_lands_as_one_commit,
    test_an_append_only_note_takes_appends_and_refuses_a_put, test_an_edit_racing_a_write_has_one_winner_and_the_loser_changes_nothing,
    test_an_image_pasted_into_a_note_lands_in_attachments_under_a_name_no_file_has,
    test_changes_page_oldest_first_from_a_cursor_and_never_skip_a_commit, test_creating_a_note_that_is_there_is_409_and_a_new_one_is_201,
    test_deleting_is_yours_alone, test_hidden_notes_are_yours_alone, test_renaming_is_yours_and_rewrites_every_link_in_one_commit,
    test_the_index_filters_by_folder_words_type_tag_and_since,
    test_the_palette_finds_notes_by_title_path_and_first_lines_in_the_vaults_one_may_read, test_your_hidden_notes_never_become_items)
from test_vault import (  # noqa: F401
    RESULTING, connect, etag, items, test_a_file_is_added_only_for_you_only_as_bytes_and_never_over_one_there,
    test_a_write_is_one_commit_on_the_remote_by_loam_and_only_with_the_blob_it_replaces,
    test_a_write_through_a_symlinked_folder_is_refused, test_an_append_only_note_over_the_index_limit_still_only_grows,
    test_an_obsidian_edit_add_and_delete_arrive_as_a_delta, test_append_only_hidden_and_outside_paths_are_refused,
    test_writing_what_a_note_already_says_changes_nothing, write)
from loam import agents, db, notes
from loam.http import ApiError
from loam.integrations import core, engine, store, vault

UI = "/ui/api"
NAME = "Notes"
CONFIG = {"local": True, "hidden_paths": HIDDEN, "append_only_paths": APPEND_ONLY, "owner_emails": ["owner@example.org"]}
# git with no network: a command that would reach a remote is written down and fails.
OFFLINE = """#!/bin/sh
for a in "$@"; do case $a in clone|fetch|push|pull|ls-remote) echo "$a" >>"$(dirname "$0")/reached"; exit 128 ;; esac; done
exec {git} "$@"
"""


class Kept(VaultRemote):
    """Stands where the vault tests have a remote: the base's own repository. A `write` here is a commit loam didn't
    index, as one it died right after."""

    def __init__(self, folder: Path, iid: int):
        self.root = self.mac = folder
        self.bare, self.iid = folder / ".git", iid
        self.body = {"config": CONFIG}

    def commit(self, message: str = "a commit") -> None:
        git(self.mac, "add", "-A")
        git(self.mac, "commit", "-q", "-m", message)

    def pull(self) -> None:
        pass


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def offline(monkeypatch, tmp_path):
    folder = tmp_path / "offline"
    folder.mkdir()
    wrapper = folder / "git"
    wrapper.write_text(OFFLINE.format(git=REAL_GIT))
    wrapper.chmod(0o755)
    monkeypatch.setattr(vault, "GIT", str(wrapper))
    yield folder / "reached"
    assert not (folder / "reached").exists(), (folder / "reached").read_text()


def add(owner, config=None, name=NAME, **more):
    made = owner.post(INT, json={"kind": "vault", "name": name, "permission": "read_write", "config": config or {"local": True}, **more})
    drive(owner.app, owner.app.state.scheduler.wait_idle())
    return made


def folder_of(settings, iid) -> Path:
    return Path(settings.db_path).parent / "vaults" / str(iid)


@pytest.fixture
def remote(owner, settings, offline):
    made = add(owner, CONFIG, default_tags=["personal"])
    assert made.status_code == 201, made.text
    kept = Kept(folder_of(settings, made.json()["id"]), made.json()["id"])
    for path, text in NOTES.items():
        (kept.mac / path).parent.mkdir(parents=True, exist_ok=True)
        (kept.mac / path).write_text(text)
    git(kept.mac, "add", "-A")  # its notes are its first commit's, as in a repository connected with notes in it
    git(kept.mac, "commit", "-q", "--amend", "--reset-author", "-m", "Personal as it is")
    with closing(db.connect(settings.db_path)) as c, db.write(c):  # its first sync's commit is gone, rewritten: listed anew
        c.execute("UPDATE integration_source SET cursor = NULL")
    return kept


@pytest.fixture
def base(app, remote):
    sync(app, remote.iid)
    return remote.iid


def cursor(conn, iid) -> vault.Cursor:
    return vault.Cursor.load(store.list_sources(conn, iid)[0]["cursor"])


def head(folder: Path) -> str:
    return git(folder, "rev-parse", "HEAD").strip()


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def worktree(folder: Path) -> dict[str, bytes]:
    return {k: v for k, v in files(folder).items() if not k.startswith(".git/")}


def put(owner, iid, path, body, etag=None):
    return owner.put(f"{UI}/vaults/{iid}/notes/{path}", json={"body": body} | ({"etag": etag} if etag else {}))


# --- adding it -----------------------------------------------------------------------------------------------------------


def test_adding_it_asks_for_no_address_token_or_code_and_its_ready_at_once(owner, settings, conn, offline):
    made = add(owner)
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    d = detail(owner, iid)
    assert d["enabled"] and d["health"] == "ok" and d["config"]["level"] == "restricted" and d["secret_refs"] == {} and d["interval_s"] == 300
    assert [s["name"] for s in d["sources"]] == ["kept in loam"] and d["sources"][0]["writable"]
    assert owner.post(f"{INT}/{iid}/test").json() | {"store": None} == {"ok": True, "secrets": {}, "store": None,
                                                                       "checks": [{"ok": True, "message": "kept in loam, 0 notes"}]}
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert put(owner, iid, "First.md", "See [[Second]].\n").status_code == 201
    assert put(owner, iid, "Second.md", "Hello.\n").status_code == 201
    second = owner.get(f"{UI}/vaults/{iid}/notes/Second.md").json()
    assert [b["path"] for b in second["backlinks"]] == ["First.md"]
    assert owner.get(f"{UI}/vaults").json()["vaults"][0]["note_count"] == 2
    assert git(folder_of(settings, iid), "remote") == ""


def test_theres_one_at_most(owner, conn, offline):
    assert add(owner).status_code == 201
    again = add(owner, name="More")
    assert again.status_code == 422 and "you have it already: Notes" in again.text
    assert len(store.list_integrations(conn)) == 1


def test_start_writing_makes_it_once_and_answers_the_same_one_again(app, owner, conn, offline):
    with ThreadPoolExecutor(3) as pool:  # three presses at once, as from three tabs
        answers = list(pool.map(lambda _: owner.post(f"{UI}/vaults/start"), range(3)))
    drive(app, app.state.scheduler.wait_idle())
    assert sorted(a.status_code for a in answers) == [200, 200, 201], [a.text for a in answers]
    assert len({a.json()["id"] for a in answers}) == 1
    [row] = store.list_integrations(conn)
    d = detail(owner, row["id"])
    assert (d["name"], d["enabled"], d["health"], d["config"]["local"], d["config"]["level"], d["secret_refs"]) == ("Notes", True, "ok", True, "restricted", {})
    assert put(owner, row["id"], "Untitled.md", "").status_code == 201
    again = owner.post(f"{UI}/vaults/start")
    assert again.status_code == 200 and again.json()["id"] == row["id"] and len(store.list_integrations(conn)) == 1


def test_a_note_written_straight_after_start_writing_waits_for_the_first_sync(app, owner, conn, offline):
    iid = owner.post(f"{UI}/vaults/start").json()["id"]  # no wait: the page writes its first note at once
    assert put(owner, iid, "Untitled.md", "").status_code == 201
    drive(app, app.state.scheduler.wait_idle())
    assert [n["path"] for n in owner.get(f"{UI}/vaults/{iid}/notes").json()["notes"]] == ["Untitled.md"]


def test_start_writing_on_a_base_whose_first_sync_never_started_starts_it(app, owner, conn, offline, monkeypatch):
    with monkeypatch.context() as m:  # made, its first sync not yet started (the press that made it hasn't got there)
        m.setattr(app.state.scheduler, "spawn_from_thread", lambda *a: False)
        iid = add(owner).json()["id"]
    assert owner.post(f"{UI}/vaults/start").status_code == 200
    assert put(owner, iid, "Untitled.md", "").status_code == 201  # it waited for the sync this press started


def test_a_name_longer_than_the_disk_takes_is_refused_in_words(app, owner, conn, offline):
    iid = owner.post(f"{UI}/vaults/start").json()["id"]
    drive(app, app.state.scheduler.wait_idle())
    for path in (f"{'é' * 128}/Note.md", f"{'x' * 253}.md"):
        refused = put(owner, iid, path, "x")
        assert refused.status_code == 422 and "at most 255 bytes" in refused.text, refused.text
    assert put(owner, iid, f"{'x' * 252}.md", "x").status_code == 201


def test_the_page_learns_whether_an_agent_may_read_it_now(app, owner, conn, offline, mint):
    iid = owner.post(f"{UI}/vaults/start").json()["id"]
    drive(app, app.state.scheduler.wait_idle())

    def reads() -> bool:
        [v] = owner.get(f"{UI}/vaults").json()["vaults"]
        return v["local"] and v["agent_reads"]

    assert reads() is False
    agent = owner.post(f"{UI}/agents", json=cleared(owner, {"name": "assistant", "scopes": ["write"], "vault_grants": [{"vault_id": iid, "level": "read"}]}))
    assert agent.status_code == 201, agent.text
    a = agent.json()["id"]
    assert reads() is True
    assert owner.patch(f"{UI}/agents/{a}", json={"state": "paused"}).status_code == 200
    assert reads() is False  # the panel asks enabled agents only
    assert owner.patch(f"{UI}/agents/{a}", json={"state": "enabled"}).status_code == 200
    assert reads() is True
    assert owner.patch(f"{INT}/{iid}", json={"enabled": False}).status_code == 200
    assert reads() is False  # switched off: no agent reads it
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    assert reads() is True
    with db.write(conn):  # a grant that reads nothing: the base above the agent's clearance (ADR 0066)
        conn.execute("UPDATE agent SET clearance = 'standard' WHERE id = ?", (a,))
    assert reads() is False
    with db.write(conn):
        conn.execute("UPDATE agent SET clearance = 'restricted' WHERE id = ?", (a,))
    issued = owner.post(f"{UI}/agents/{a}/tokens").json()["token"]
    assert "agent_reads" not in bearer(app, issued).get("/api/v1/vaults").json()["vaults"][0]  # yours alone: no agent learns of another's grants
    assert owner.patch(f"{UI}/agents/{a}", json={"vault_grants": []}).status_code == 200
    assert reads() is False


def test_a_git_vaults_config_is_checked_as_before_and_a_kept_one_has_no_address():
    for bad in ({}, {"url": ""}, {"local": False}, {"local": True, "url": "https://git.example.org/a/b.git"}, {"local": True, "branch": "main"}):
        with pytest.raises(ValueError):
            vault.VaultConfig.model_validate(bad)
    assert vault.Vault.secrets_for({"url": "https://git.example.org/a/b.git"}) == (("token",), ())
    assert vault.Vault.secrets_for({"local": True}) == ((), ())


def test_it_cant_be_switched_to_git_or_a_git_vault_to_it(owner, monkeypatch, conn, settings, offline):
    iid = add(owner).json()["id"]
    put(owner, iid, "First.md", "Only here.\n")
    url = "https://github.test/owner/personal.git"
    refused = owner.patch(f"{INT}/{iid}", json={"code": owner.code(), "config": {"url": url}, "secret_refs": {"token": "TEST_VAULT_TOKEN"}})
    assert refused.status_code == 422 and "can't be switched" in refused.text
    saved = owner.patch(f"{INT}/{iid}", json={"config": {"local": True, "hidden_paths": ["Diary/"]}})  # its other settings are yours as ever
    assert saved.status_code == 200 and saved.json()["config"]["local"] is True
    drive(owner.app, owner.app.state.scheduler.wait_idle())
    other = VaultRemote(monkeypatch)
    git_vault = connect(owner, other)
    refused = owner.patch(f"{INT}/{git_vault}", json={"code": owner.code(), "config": {"local": True}, "secret_refs": {}})
    assert refused.status_code == 422 and "can't be switched" in refused.text
    assert (folder_of(settings, iid) / "First.md").read_text() == "Only here.\n"


# --- the only copy: whatever is wrong with it, nothing is deleted ------------------------------------------------------------


def gone(folder):
    folder.rename(folder.parent / "moved")


def no_git(folder):
    shutil.rmtree(folder / ".git")


def empty_branch(folder):  # a power cut's: `reset --hard` takes it for a repository with no commit, and empties the tree
    (folder / ".git" / "refs" / "heads" / "main").write_text("")


def no_branch(folder):
    (folder / ".git" / "refs" / "heads" / "main").unlink()


def bad_head(folder):
    (folder / ".git" / "HEAD").write_text("garbage\n")


def bad_config(folder):
    (folder / ".git" / "config").write_text("[broken\n")


def no_head_commit(folder):
    sha = head(folder)
    (folder / ".git" / "objects" / sha[:2] / sha[2:]).unlink()


def bad_index(folder):
    (folder / ".git" / "index").write_bytes(b"not an index")


@pytest.mark.parametrize("break_it", [gone, no_git, empty_branch, no_branch, bad_head, bad_config, no_head_commit, bad_index])
def test_a_missing_or_damaged_one_needs_attention_and_nothing_is_deleted(app, owner, settings, conn, remote, base, break_it):
    folder = folder_of(settings, base)
    break_it(folder)
    before, listed = files(folder.parent), sorted(items(conn))
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "needs_attention" and f"vaults/{base}" in d["last_error"], d["last_error"]
    with pytest.raises(ApiError) as failed:
        write(app, conn, base, core.WriteOp("create", fields={"path": "New.md", "body": "x"}))
    assert failed.value.status == 502
    assert put(owner, base, "Newer.md", "x").status_code in (502, 503)
    if break_it is not bad_index:  # its notes read without the index, which a sync says is damaged
        assert not owner.post(f"{INT}/{base}/test").json()["ok"]
    owner.post(f"{INT}/{base}/discover")
    sync(app, base)
    assert files(folder.parent) == before and sorted(items(conn)) == listed
    assert folder.exists() is (break_it is not gone)


def test_a_merge_begun_by_hand_and_left_is_ended_without_losing_a_commit(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    git(folder, "checkout", "-q", "-b", "other")
    (folder / RESULTING).write_text("Theirs.\n")
    remote.commit("theirs")
    git(folder, "checkout", "-q", "main")
    (folder / RESULTING).write_text("Mine.\n")
    remote.commit("mine")
    was = head(folder)
    assert subprocess.run([REAL_GIT, "merge", "-q", "other"], cwd=folder, capture_output=True).returncode != 0  # a conflict, left
    sync(app, base)
    assert detail(owner, base)["health"] == "ok" and head(folder) == was and remote.read(RESULTING) == "Mine.\n"
    assert git(folder, "status", "--porcelain") == "" and json.loads(items(conn)[RESULTING]["data_json"])["conflict"] is False


def test_put_back_it_goes_on(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    gone(folder)
    sync(app, base)
    assert "put it back" in detail(owner, base)["last_error"]
    assert "can't find these notes' folder" in owner.get(f"{UI}/vaults/{base}/notes").text
    (folder.parent / "moved").rename(folder)
    sync(app, base)
    assert detail(owner, base)["health"] == "ok" and RESULTING in items(conn)


def test_what_a_dead_write_left_is_cleared_without_losing_a_commit(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    for lock in ("index.lock", "HEAD.lock", "refs/heads/main.lock"):
        (folder / ".git" / lock).write_text("")
    (folder / RESULTING).write_text("Half a wri")
    was = head(folder)
    write(app, conn, base, core.WriteOp("create", fields={"path": "New.md", "body": "New.\n"}))
    assert git(folder, "rev-parse", "HEAD~1").strip() == was and remote.read(RESULTING) == NOTES[RESULTING]


def test_a_vault_that_gets_its_folder_after_a_restore_never_clones_over_it(app, owner, monkeypatch, settings, conn, remote, base):
    """A database from before the base was made doesn't know it, and gives its id to the next vault."""
    folder, before = folder_of(settings, base), files(folder_of(settings, base))
    with db.write(conn):
        conn.execute("DELETE FROM integration")
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'integration'")
    other = VaultRemote(monkeypatch)
    assert connect(owner, other) == base  # the same id, so the same folder
    d = detail(owner, base)
    assert d["health"] == "needs_attention" and "kept only in loam" in d["last_error"] and files(folder) == before
    (folder / ".git" / "config").write_text("")  # not what its config says: the mark beside it
    sync(app, base)
    assert files(folder) == before | {".git/config": b""}
    assert owner.delete(f"{INT}/{base}").status_code == 204  # the vault goes, the folder it never had stays
    assert files(folder) == before | {".git/config": b""}


def test_a_base_made_again_after_such_a_restore_has_its_notes(owner, settings, conn, remote, base):
    with db.write(conn):
        conn.execute("DELETE FROM integration")
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'integration'")
    assert add(owner).json()["id"] == base
    assert RESULTING in items(conn) and detail(owner, base)["health"] == "ok"


def test_deleting_it_takes_its_name_typed(owner, settings, remote, base):
    folder = folder_of(settings, base)
    for body in ({}, {"json": {}}, {"json": {"name": "notes"}}):
        refused = owner.request("DELETE", f"{INT}/{base}", **body)
        assert refused.status_code == 422 and "type the base's name" in refused.text
    assert folder.exists() and detail(owner, base)["enabled"]
    assert owner.request("DELETE", f"{INT}/{base}", json={"name": NAME}).status_code == 204
    assert not folder.exists()


# --- the cursor and a crash ---------------------------------------------------------------------------------------------------


def crash(monkeypatch, app, conn, iid, op):
    """The write's commit is made, and loam dies before its database write."""
    def die(*args, **kwargs):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(store, "store_item", die)
        with pytest.raises(KeyboardInterrupt):
            write(app, conn, iid, op)


def test_each_write_records_its_commit_and_the_next_pull_changes_nothing(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    png = b"\x89PNG\r\n\x1a\n"
    for op in (lambda: core.WriteOp("create", fields={"path": "New.md", "body": "New [[Resulting]].\n"}),
               lambda: core.WriteOp("update", "New.md", etag(conn, "New.md"), {"body": "Newer.\n"}),
               lambda: core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"rename": "📘 Knowledge/Concepts/Outcome.md", "owner": True}),
               lambda: core.WriteOp("create", fields={"path": "Attachments/a.png", "data": png, "owner": True}),
               lambda: core.WriteOp("create", fields={"path": f"{HIDDEN[0]}hidden.md", "body": "x", "owner": True}),
               lambda: core.WriteOp("delete", "New.md", etag(conn, "New.md"))):
        before = head(folder)
        write(app, conn, base, op())
        assert cursor(conn, base).head == head(folder) != before
    was, at = {k: (r["etag"], r["data_json"]) for k, r in items(conn).items()}, store.list_sources(conn, base)[0]["cursor"]
    sync(app, base)
    log = detail(owner, base)["log"][0]
    assert log["outcome"] == "ok" and not any(log["counts"].values())
    assert {k: (r["etag"], r["data_json"]) for k, r in items(conn).items()} == was and store.list_sources(conn, base)[0]["cursor"] == at
    with db.write(conn):  # and they're what a listing of every note finds
        conn.execute("UPDATE integration_source SET cursor = ?", (json.dumps(json.loads(at) | {"rules": 0}),))
    sync(app, base)
    assert {k: (r["etag"], r["data_json"]) for k, r in items(conn).items()} == was and store.list_sources(conn, base)[0]["cursor"] == at


def test_the_editors_writes_record_their_commits_too(owner, settings, conn, offline):
    """As the page writes (loam.notes.land_locked): a note made, changed, renamed and deleted, and an image."""
    iid = add(owner).json()["id"]
    folder, notes = folder_of(settings, iid), f"{UI}/vaults/{iid}/notes"
    made = put(owner, iid, "A.md", "One.\n")
    for act in (lambda: put(owner, iid, "A.md", "Two.\n", made.json()["etag"]),
                lambda: owner.patch(f"{notes}/A.md", json={"rename": "B.md"}),
                lambda: owner.post(f"{UI}/vaults/{iid}/files", files={"file": ("x.png", b"\x89PNG\r\n\x1a\n" + b"\0" * 8, "image/png")}),
                lambda: owner.delete(f"{notes}/B.md")):
        assert cursor(conn, iid).head == head(folder)
        before = head(folder)
        assert act().status_code in (200, 201, 204) and head(folder) != before
    assert cursor(conn, iid).head == head(folder)


def test_a_crash_between_the_commit_and_the_database_is_repaired_by_the_next_pull(app, monkeypatch, settings, conn, remote, base):
    crash(monkeypatch, app, conn, base, core.WriteOp("create", fields={"path": "Lost.md", "body": "Not lost.\n"}))
    assert "Lost.md" not in items(conn) and remote.read("Lost.md") == "Not lost.\n"
    sync(app, base)
    assert "Lost.md" in items(conn) and cursor(conn, base).head == head(folder_of(settings, base))


def test_a_write_after_a_crash_doesnt_carry_the_cursor_past_what_the_crash_lost(app, monkeypatch, settings, conn, remote, base):
    was = cursor(conn, base).head
    crash(monkeypatch, app, conn, base, core.WriteOp("create", fields={"path": "Lost.md", "body": "Not lost.\n"}))
    crash(monkeypatch, app, conn, base, core.WriteOp("delete", "People/Ana Novak.md", etag(conn, "People/Ana Novak.md")))
    write(app, conn, base, core.WriteOp("create", fields={"path": "After.md", "body": "After.\n"}))
    assert cursor(conn, base).head == was and "After.md" in items(conn)  # the pull starts where the index is whole
    sync(app, base)
    assert {"Lost.md", "After.md"} <= set(items(conn)) and "People/Ana Novak.md" not in items(conn)
    assert cursor(conn, base).head == head(folder_of(settings, base))
    write(app, conn, base, core.WriteOp("delete", "After.md", etag(conn, "After.md")))
    assert cursor(conn, base).head == head(folder_of(settings, base))  # and from there each write moves it again


def test_a_write_before_hidden_paths_are_listed_again_leaves_that_listing_due(app, owner, conn, remote, base):
    row = store.get_integration(conn, base)
    with db.write(conn):  # saved, its sync not run yet
        conn.execute("UPDATE integration SET config_json = ? WHERE id = ?",
                     (json.dumps(json.loads(row["config_json"]) | {"hidden_paths": ["People/"]}), base))
    write(app, conn, base, core.WriteOp("create", fields={"path": "New.md", "body": "x\n"}))
    sync(app, base)
    assert not any(k.startswith("People/") for k in items(conn)) and "New.md" in items(conn)


def test_conflict_markers_come_and_go_with_the_write_that_has_them(app, owner, conn, remote, base):
    write(app, conn, base, core.WriteOp("create", fields={"path": "Clash.md", "body": "<<<<<<< a\nx\n=======\ny\n>>>>>>> b\n"}))
    assert cursor(conn, base).conflicts == ["Clash.md"]
    write(app, conn, base, core.WriteOp("update", "Clash.md", etag(conn, "Clash.md"), {"body": "x and y\n"}))
    assert cursor(conn, base).conflicts == []
    sync(app, base)
    assert detail(owner, base)["health"] == "ok"


def test_a_write_waits_for_the_first_sync_and_a_write_is_on_disk_when_its_answered(app, monkeypatch, settings, conn, remote, base, tmp_path):
    with db.write(conn):
        conn.execute("UPDATE integration_source SET cursor = NULL")
    with pytest.raises(ApiError) as early:
        write(app, conn, base, core.WriteOp("create", fields={"path": "Early.md", "body": "x"}))
    assert early.value.status == 502 and "still being set up" in early.value.message
    sync(app, base)
    trace = tmp_path / "trace"  # git's own count of the fsyncs of each of its commands
    wrapper = tmp_path / "traced"
    wrapper.write_text(f'#!/bin/sh\nexport GIT_TRACE2_EVENT="{trace}"\nexec {REAL_GIT} "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(vault, "GIT", str(wrapper))
    write(app, conn, base, core.WriteOp("create", fields={"path": "Synced.md", "body": "On disk.\n"}))
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    started = [e["argv"] for e in events if e.get("event") == "start" and "/" not in e["sid"]]  # loam's (a child of one has its config)
    assert started and all("core.fsync=added" in argv for argv in started), started  # each of its commands, on any git
    assert not [e for e in events if e.get("event") == "child_start" and "maintenance" in e["argv"]]  # nothing left running in it
    # git's count: a data event per command up to 2.41, a counter from 2.42 (the image's Debian 13 has 2.47)
    flushed = [int(e["value"]) for e in events if e.get("key") == "fsync/hardware-flush"]
    flushed += [e["count"] for e in events if e.get("event") == "counter" and (e.get("category"), e.get("name")) == ("fsync", "hardware-flush")]
    assert sum(flushed) >= 4, flushed  # the note, its tree, the commit and the branch: git's default syncs none of them


def test_a_git_vaults_cursor_still_moves_only_with_a_pull(app, owner, monkeypatch, conn):
    other = VaultRemote(monkeypatch)
    iid = connect(owner, other)
    was = cursor(conn, iid).head
    write(app, conn, iid, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "Pushed.\n"}))
    assert cursor(conn, iid).head == was and other.read(RESULTING) == "Pushed.\n"


# --- git's copy of a note damaged: made again from its file, or nothing is touched ----------------------------------------------


def blob_file(folder: Path, path: str) -> Path:
    sha = git(folder, "rev-parse", f"HEAD:{path}").strip()
    found = folder / ".git" / "objects" / sha[:2] / sha[2:]
    found.chmod(0o644)
    return found


def lost(found):
    found.unlink()


def emptied(found):  # a power cut's: the file is there, with nothing in it
    found.write_bytes(b"")


def corrupt(found):  # its header still reads, its text doesn't
    data = bytearray(found.read_bytes())
    data[-3] ^= 0xFF
    found.write_bytes(bytes(data))


@pytest.mark.parametrize("damage", [lost, emptied, corrupt])
def test_a_damaged_note_whose_file_has_its_text_is_made_again_and_never_removed(app, owner, settings, conn, remote, base, damage):
    """A folder copied back (new times on every file): git takes each file for changed and, without loam, would remove the
    note it can't write again."""
    folder = folder_of(settings, base)
    damage(blob_file(folder, RESULTING))
    later = (folder / RESULTING).stat().st_mtime + 60
    os.utime(folder / RESULTING, (later, later))
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "warning" and remote.read(RESULTING) == NOTES[RESULTING]  # you're told: the disk may be failing
    assert RESULTING in d["log"][0]["message"] and "made it again" in d["log"][0]["message"], d["log"][0]
    assert git(folder, "cat-file", "blob", f"HEAD:{RESULTING}") == NOTES[RESULTING] and git(folder, "status", "--porcelain") == ""


def test_a_corrupt_image_with_new_times_on_its_file_keeps_its_file(app, owner, settings, conn, remote, base):
    """Only a note is read whole at each sync; any other file git would write is read whole first, so this one is found."""
    folder, image = folder_of(settings, base), "Attachments/chart.png"
    corrupt(blob_file(folder, image))
    later = (folder / image).stat().st_mtime + 60
    os.utime(folder / image, (later, later))
    sync(app, base)
    assert remote.read(image) == NOTES[image] and image in detail(owner, base)["log"][0]["message"]


@pytest.mark.parametrize("damage", [lost, emptied, corrupt])
def test_a_damaged_note_whose_file_changed_too_needs_attention_and_nothing_is_touched_until_you_keep_it(app, owner, settings, conn, remote, base, damage):
    folder = folder_of(settings, base)
    damage(blob_file(folder, RESULTING))
    (folder / RESULTING).write_text("Half of it.\n")
    before, listed = files(folder.parent), sorted(items(conn))
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "needs_attention" and RESULTING in d["last_error"] and "changed nothing" in d["last_error"], d["last_error"]
    assert files(folder.parent) == before and sorted(items(conn)) == listed
    opened = owner.get(f"{UI}/vaults/{base}/notes/{RESULTING}")
    assert opened.status_code == 503 and opened.json()["error"]["code"] == "damaged", opened.text
    kept(owner, app, conn, base, folder, worktree(folder))
    assert owner.get(f"{UI}/vaults/{base}/notes/{RESULTING}").json()["body"] == "Half of it.\n"


@pytest.mark.parametrize("damage", [lost, emptied, corrupt])
def test_one_damaged_note_is_named_and_blocks_no_other(app, owner, settings, conn, remote, base, damage):
    """Its file as it was (git's times on it unchanged): git takes it for whole."""
    folder = folder_of(settings, base)
    damage(blob_file(folder, RESULTING))
    checks = owner.post(f"{INT}/{base}/test").json()["checks"]
    assert not all(c["ok"] for c in checks) and any(RESULTING in c["message"] for c in checks), checks
    opened = owner.get(f"{UI}/vaults/{base}/notes/{RESULTING}")
    assert opened.status_code == 503 and opened.json()["error"]["code"] == "damaged" and "damaged" in opened.json()["error"]["message"], opened.text
    other = "People/Ana Novak.md"
    renamed = owner.patch(f"{UI}/vaults/{base}/notes/{other}", json={"rename": "People/Ana.md"})
    assert renamed.status_code == 200, renamed.text
    assert "[[People/Ana|Ana]]" in owner.get(f"{UI}/vaults/{base}/notes/{RESULTING}").json()["body"]  # made again, its link rewritten
    assert owner.post(f"{INT}/{base}/test").json()["ok"]
    assert cursor(conn, base).head == head(folder) and "People/Ana.md" in items(conn)


# --- its branch gone back ------------------------------------------------------------------------------------------------------


def saved_then_branch_lost(app, conn, folder, base) -> dict[str, bytes]:
    """The branch packed, five notes saved, then the branch's own file lost: it falls back to the packed one, from before them."""
    git(folder, "gc", "-q")
    for n in range(5):
        write(app, conn, base, core.WriteOp("create", fields={"path": f"Saved {n}.md", "body": f"Saved {n}.\n"}))
    (folder / ".git" / "refs" / "heads" / "main").unlink()
    return worktree(folder)


def kept(owner, app, conn, base, folder, before: dict[str, bytes]) -> None:  # `before`: its worktree
    """Kept as it is from the page's offer: every file stays, and it syncs and takes writes again."""
    assert detail(owner, base)["keep"] is True
    done = owner.post(f"{INT}/{base}/keep")
    assert done.status_code == 200, done.text
    drive(app, app.state.scheduler.wait_idle())
    d = detail(owner, base)
    assert d["health"] == "ok" and d["keep"] is False, d["last_error"]
    assert worktree(folder) == before
    assert git(folder, "status", "--porcelain") == "" and cursor(conn, base).head == head(folder)
    write(app, conn, base, core.WriteOp("create", fields={"path": "After.md", "body": "After.\n"}))
    assert "After.md" in items(conn) and cursor(conn, base).head == head(folder)


def test_a_branch_that_went_back_over_saved_notes_is_moved_on_again_when_nothing_is_lost(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    before = saved_then_branch_lost(app, conn, folder, base)
    at = cursor(conn, base).head
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "warning" and "moved it on" in d["log"][0]["message"] and not d["keep"], d["log"][0]
    assert head(folder) == at and worktree(folder) == before
    assert {f"Saved {n}.md" for n in range(5)} <= set(items(conn))
    write(app, conn, base, core.WriteOp("create", fields={"path": "After.md", "body": "After.\n"}))
    assert git(folder, "rev-parse", "HEAD~1").strip() == at


def test_a_branch_that_went_back_and_went_on_elsewhere_needs_attention_until_you_keep_it(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    saved_then_branch_lost(app, conn, folder, base)
    (folder / "Elsewhere.md").write_text("Made on the old branch.\n")  # someone's commit there: the saved ones aren't its past now
    remote.commit("elsewhere")
    before, listed = files(folder.parent), sorted(items(conn))
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "needs_attention" and "older" in d["last_error"] and "Keep the notes as they are now" in d["last_error"], d["last_error"]
    with pytest.raises(ApiError) as failed:
        write(app, conn, base, core.WriteOp("create", fields={"path": "New.md", "body": "x"}))
    assert failed.value.status == 502 and "older" in failed.value.message
    assert files(folder.parent) == before and sorted(items(conn)) == listed and "Saved 4.md" in listed
    was = cursor(conn, base).head
    kept(owner, app, conn, base, folder, worktree(folder))
    assert {f"Saved {n}.md" for n in range(5)} | {"Elsewhere.md"} <= set(items(conn))
    assert git(folder, "rev-parse", f"refs/loam/kept/{was}").strip() == was  # what it went back from stays in its history


def test_a_branch_that_went_back_with_a_saved_note_damaged_needs_attention_until_you_keep_it(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    saved_then_branch_lost(app, conn, folder, base)
    sha = subprocess.run([REAL_GIT, "rev-parse", f"{cursor(conn, base).head}:Saved 2.md"], cwd=folder, capture_output=True, text=True).stdout.strip()
    (folder / ".git" / "objects" / sha[:2] / sha[2:]).unlink()
    (folder / "Saved 2.md").write_text("Saved 2, and more.\n")
    before = worktree(folder)
    sync(app, base)
    assert detail(owner, base)["health"] == "needs_attention"
    kept(owner, app, conn, base, folder, before)
    assert remote.read("Saved 2.md") == "Saved 2, and more.\n"


def test_keeping_a_note_whose_copy_in_git_is_gone_and_file_unchanged_commits_its_text(app, owner, settings, conn, remote, base):
    """Its file as it was: git takes the index's entry for it as it is, and would commit the copy that's gone."""
    folder = folder_of(settings, base)
    saved_then_branch_lost(app, conn, folder, base)
    sha = subprocess.run([REAL_GIT, "rev-parse", f"{cursor(conn, base).head}:Saved 2.md"], cwd=folder, capture_output=True, text=True).stdout.strip()
    (folder / ".git" / "objects" / sha[:2] / sha[2:]).unlink()
    sync(app, base)
    assert detail(owner, base)["health"] == "needs_attention"
    vault.Vault().keep(engine.make_ctx(app.state.integrations, store.get_integration(conn, base), []), store.list_sources(conn, base)[0]["cursor"])
    assert git(folder, "cat-file", "blob", "HEAD:Saved 2.md") == "Saved 2.\n"  # before any sync could make it again


def test_three_keeps_at_once_keep_once(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    saved_then_branch_lost(app, conn, folder, base)
    (folder / "Elsewhere.md").write_text("Made on the old branch.\n")
    remote.commit("elsewhere")
    sync(app, base)
    with ThreadPoolExecutor(3) as pool:
        answers = sorted(pool.map(lambda _: owner.post(f"{INT}/{base}/keep").status_code, range(3)))
    drive(app, app.state.scheduler.wait_idle())
    assert answers == [200, 422, 422] and detail(owner, base)["health"] == "ok"


def test_a_branch_that_went_back_with_its_later_commits_lost_and_their_files_there_needs_attention_until_you_keep_it(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    was = head(folder)
    for n in range(2):
        write(app, conn, base, core.WriteOp("create", fields={"path": f"Saved {n}.md", "body": f"Saved {n}.\n"}))
    git(folder, "update-ref", "refs/heads/main", was)  # the branch back, and the commits after it gone
    git(folder, "reflog", "expire", "--expire=now", "--all")
    git(folder, "gc", "-q", "--prune=now")
    assert subprocess.run([REAL_GIT, "cat-file", "-e", cursor(conn, base).head], cwd=folder, capture_output=True).returncode != 0
    before = files(folder.parent)
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "needs_attention" and "older" in d["last_error"], d["last_error"]
    assert files(folder.parent) == before and (folder / "Saved 1.md").read_text() == "Saved 1.\n"
    kept(owner, app, conn, base, folder, worktree(folder))
    assert {"Saved 0.md", "Saved 1.md"} <= set(items(conn))


def test_an_older_copy_put_back_whole_is_listed_as_it_is(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    shutil.copytree(folder, folder.parent / "older", symlinks=True)
    write(app, conn, base, core.WriteOp("create", fields={"path": "Newer.md", "body": "Newer.\n"}))
    shutil.rmtree(folder)
    (folder.parent / "older").rename(folder)
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "warning" and "older copy" in d["log"][0]["message"] and "Newer.md" not in items(conn) and RESULTING in items(conn)
    write(app, conn, base, core.WriteOp("create", fields={"path": "After.md", "body": "After.\n"}))
    assert cursor(conn, base).head == head(folder)


def test_keeping_is_offered_only_to_a_base_that_needs_it_and_only_to_you(app, owner, monkeypatch, settings, conn, mint, remote, base):
    folder = folder_of(settings, base)
    assert detail(owner, base)["keep"] is False
    refused = owner.post(f"{INT}/{base}/keep")
    assert refused.status_code == 422 and "need nothing kept" in refused.text
    damage = blob_file(folder, RESULTING)
    lost(damage)
    (folder / RESULTING).write_text("Half of it.\n")
    sync(app, base)
    before = files(folder)
    agent = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {mint()['token']}"})
    for path in (f"{INT}/{base}/keep", f"/api/v1/integrations/{base}/keep"):
        assert agent.post(path).status_code in (401, 403, 404), path
    assert files(folder) == before and detail(owner, base)["keep"] is True
    other = connect(owner, VaultRemote(monkeypatch), name="Work")
    assert detail(owner, other)["keep"] is False and owner.post(f"{INT}/{other}/keep").status_code == 422


# --- a save that waited behind a sync -----------------------------------------------------------------------------------------


def test_a_save_that_waited_for_the_sync_that_unhid_its_folder_is_indexed(app, owner, settings, conn, remote, base):
    def hide(paths):
        row = store.get_integration(conn, base)
        with db.write(conn):
            conn.execute("UPDATE integration SET config_json = ? WHERE id = ?", (json.dumps(json.loads(row["config_json"]) | {"hidden_paths": paths}), base))
        sync(app, base)

    hide([*HIDDEN, "People/"])
    acc = notes.access_for(conn, agents.OWNER_ID, base, "write")  # the save's, read before it waits for the vault's lock
    hide(HIDDEN)
    notes.land_locked(app.state.integrations, conn, acc, core.WriteOp("create", fields={"path": "People/New.md", "body": "New.\n"}), agents.OWNER_ID)
    assert "People/New.md" in items(conn)
    sync(app, base)
    assert "People/New.md" in items(conn)


# --- what keeps it to itself -----------------------------------------------------------------------------------------------------


def test_a_damaged_one_inside_another_repository_never_reaches_that_one(app, owner, settings, conn, remote, base):
    folder = folder_of(settings, base)
    outer = folder.parent  # a checkout loam's data is in: its git must never take the base's folder for its own
    git(outer, "init", "-q", "-b", "main")
    (outer / "tracked.txt").write_text("Kept.\n")
    git(outer, "add", "tracked.txt")
    git(outer, "commit", "-q", "-m", "outer")
    (outer / "tracked.txt").write_text("Changed, not committed.\n")
    bad_head(folder)
    with db.write(conn):  # no cursor to compare its branch with either
        conn.execute("UPDATE integration_source SET cursor = NULL")
    before = files(folder)
    sync(app, base)
    assert detail(owner, base)["health"] == "needs_attention"
    assert (outer / "tracked.txt").read_text() == "Changed, not committed.\n" and files(folder) == before


def test_a_write_while_a_listing_of_every_note_is_due_leaves_it_due(app, owner, settings, conn, remote, base):
    with db.write(conn):
        conn.execute("UPDATE integration_source SET cursor = ?", (json.dumps(json.loads(store.list_sources(conn, base)[0]["cursor"]) | {"rules": 0}),))
    write(app, conn, base, core.WriteOp("create", fields={"path": "New.md", "body": "New.\n"}))
    assert cursor(conn, base).rules == 0
    sync(app, base)
    assert cursor(conn, base).rules == vault.RULES and cursor(conn, base).head == head(folder_of(settings, base))
