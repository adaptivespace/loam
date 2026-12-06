"""Vaults: the `vault` kind's sync from git (items, the delta, hidden paths, a restore's re-clone), writes as
commits (ETags, append-only and hidden paths, a push that isn't a fast-forward), conflicts left with markers for you, and
the token, which reaches only git's environment. A bare repository stands in for GitHub and a second clone for Obsidian
(tests/fake_vault.py); the contract suite runs the kind too (tests/test_integrations.py)."""

import logging
import os
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from pydantic import ValidationError

from fake_vault import NOTES, TOKEN, URL, VaultRemote, git
from test_integrations import INT, drive, sync
from loam import db
from loam.agents import OWNER_ID as ME
from loam.http import ApiError
from loam.integrations import core, engine, store, vault

RESULTING = "📘 Knowledge/Concepts/Resulting.md"
LOG = "📘 Knowledge/log.md"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def remote(monkeypatch):
    return VaultRemote(monkeypatch)


def connect(owner, remote, name="Personal", tags=("personal",)):
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": name, "permission": "read_write", "default_tags": list(tags), "interval_s": 300})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(owner.app, owner.app.state.scheduler.wait_idle())
    return iid


@pytest.fixture
def base(owner, remote):
    return connect(owner, remote)


def detail(owner, iid):
    return owner.get(f"{INT}/{iid}").json()


def items(conn) -> dict:
    return {r["remote_key"]: r for r in conn.execute("SELECT * FROM item WHERE item_type = 'note'")}


def data(conn, key) -> dict:
    return store._loads(items(conn)[key]["data_json"], {})


def clone(settings, iid) -> Path:
    return Path(settings.db_path).parent / "vaults" / str(iid)


def unpushed(here: Path) -> None:
    """What a write whose push never landed leaves: loam's commit, only in its clone."""
    subprocess.run(["git", "commit", "-qam", "Update (not pushed)"], cwd=here, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "loam (me)", "GIT_AUTHOR_EMAIL": vault.AUTHOR_EMAIL,
                        "GIT_COMMITTER_NAME": "loam (me)", "GIT_COMMITTER_EMAIL": vault.AUTHOR_EMAIL})


def write(app, conn, iid, op):
    source = store.list_sources(conn, iid)[0]
    return engine.perform_write(app.state.integrations, conn, iid, source["id"], op, ME)


def etag(conn, key):
    return items(conn)[key]["etag"]


# --- reading ------------------------------------------------------------------------------------------------------------


def test_the_first_sync_indexes_every_note_outside_the_hidden_paths(owner, base, conn):
    found = items(conn)
    assert sorted(found) == sorted(p for p in NOTES if p.endswith(".md") and not p.startswith(("🏃🏽‍♀️", ".obsidian")))
    note = found[RESULTING]
    assert note["title"] == "Resulting" and note["starts_at"] and len(note["etag"]) == 40
    d = data(conn, RESULTING)
    assert d["frontmatter"] == {"title": "Resulting", "type": "concept", "tags": ["decisions", "poker"], "created": "2026-09-01",
                                "updated": "2026-10-20", "sources": ["Thinking in Bets"]}
    assert d["links"] == ["Decision log", "People/Ana Novak"] and d["embeds"] == ["chart.png"]  # fenced code isn't linked
    assert d["excerpt"].startswith("Judging a decision") and d["conflict"] is False
    assert found["People/Ana Novak.md"]["title"] == "Ana Novak"  # no frontmatter: the file's name
    assert "text" not in d and "body" not in d  # the body stays in the clone
    source = detail(owner, base)["sources"][0]
    assert source["name"] == "owner/personal (main)" and source["writable"]
    assert source["status"]["branch"] == "main" and source["status"]["conflicts"] == []


def test_an_obsidian_edit_add_and_delete_arrive_as_a_delta(app, owner, remote, base, conn):
    remote.write("📘 Knowledge/Concepts/Second-order thinking.md", "---\ntitle: Second-order thinking\n---\nAnd then what? [[Resulting]]\n")
    remote.write("People/Ana Novak.md", "Ana works on pricing and on [[Resulting]].\n")
    remote.delete()
    sync(app, base)
    log = detail(owner, base)["log"][0]
    assert log["outcome"] == "ok" and log["counts"] == {"added": 1, "updated": 1, "deleted": 1, "unchanged": 0}
    found = items(conn)
    assert RESULTING not in found and data(conn, "People/Ana Novak.md")["links"] == ["Resulting"]
    assert found["📘 Knowledge/Concepts/Second-order thinking.md"]["title"] == "Second-order thinking"


def test_a_note_moved_into_a_hidden_path_leaves_and_hiding_a_folder_takes_its_notes_out(app, owner, remote, base, conn):
    remote.pull()
    git(remote.mac, "mv", "People/Ana Novak.md", "🏃🏽‍♀️ Personal/Ana.md")
    remote.commit("move")
    sync(app, base)
    assert "People/Ana Novak.md" not in items(conn) and not any(k.startswith("🏃") for k in items(conn))
    config = {**remote.body["config"], "hidden_paths": [*remote.body["config"]["hidden_paths"], "📘 Knowledge/Mental Models"]}
    assert owner.patch(f"{INT}/{base}", json={"code": owner.code(), "config": config}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    sync(app, base)
    assert not any(k.startswith("📘 Knowledge/Mental Models/") for k in items(conn)) and RESULTING in items(conn)


def test_a_restore_without_the_clone_clones_again_and_changes_nothing(app, owner, settings, base, conn):
    before = {k: r["content_hash"] for k, r in items(conn).items()}
    import shutil
    shutil.rmtree(clone(settings, base))
    sync(app, base)
    assert detail(owner, base)["log"][0]["counts"]["added"] == 0 and (clone(settings, base) / ".git").is_dir()
    assert {k: r["content_hash"] for k, r in items(conn).items()} == before


def test_frontmatter_is_safe_yaml_and_bad_frontmatter_is_flagged_not_fatal():
    fm, body, ok = vault.frontmatter("---\ntitle: A\nwhen: 2026-10-20 09:30:00\n---\nText")
    assert ok and fm == {"title": "A", "when": "2026-10-20T09:30:00"} and body == "Text"
    bomb = "---\na: &a [x, x, x]\nb: &b [*a, *a, *a]\nc: [*b, *b, *b]\n---\nBody"
    assert vault.frontmatter(bomb)[2] is False  # aliases: refused, not expanded
    assert vault.frontmatter("---\n: : :\n---\nBody") == ({}, "Body", False)
    assert vault.frontmatter("---\n- a list\n---\nBody")[2] is False
    assert vault.frontmatter("No frontmatter\n---\n") == ({}, "No frontmatter\n---\n", True)
    item = vault.note("Bad.md", "0" * 40, b"---\ntitle: [unclosed\n---\nx", None, 27)
    assert item.data["frontmatter_invalid"] and item.title == "Bad"


def test_the_config_takes_https_only_and_no_token_in_the_address():
    for url in ("http://github.com/a/b.git", "https://x-access-token:ghp_abc@github.com/a/b.git", "file:///tmp/repo",
                "https://github.com/a/b.git?token=1", "https://github.com", "ext::sh -c touch% /tmp/pwned"):
        with pytest.raises(ValidationError):
            vault.VaultConfig(url=url)
    for path in ("../outside", "/etc", "a/../../b", ""):
        if path:
            with pytest.raises(ValidationError):
                vault.VaultConfig(url=URL, hidden_paths=[path])
    with pytest.raises(ValidationError):
        vault.VaultConfig(url=URL, branch="--upload-pack=touch")
    assert vault.VaultConfig(url=URL).level == "restricted"  # a new one starts restricted (ADR 0066): reading it restricts an agent
    assert vault.VaultConfig(url=URL).obsidian_vault == ""  # no name: no link across vaults reaches it


def test_links_into_a_vault_by_name_are_obsidians_uris_in_markdown_links(app, remote, base, conn):
    body = ("[a](obsidian://open?vault=Work&file=%F0%9F%93%98%20Knowledge%2FDecision%20log) and [a again](obsidian://open?vault=Work&file=%F0%9F%93%98%20Knowledge%2FDecision%20log)"
            " [b](<obsidian://open?vault=My%20Work&file=Note (draft)>) [c](obsidian://open?vault=Work&file=Note%20(draft) \"title\")"
            " <obsidian://open?file=One&vault=Work&vault=Other> [d](obsidian://open?vault=Work) [e](obsidian://new?vault=Work&file=X)"
            " [f](https://example.org/?vault=Work&file=Y) `[g](obsidian://open?vault=Work&file=Inline)`\n"
            "```\n[h](obsidian://open?vault=Work&file=Fenced)\n```\n")
    assert vault.outgoing(body)[2] == [
        {"vault": "Work", "target": "📘 Knowledge/Decision log"},  # once, decoded
        {"vault": "My Work", "target": "Note (draft)"},  # <…>: to its `>`
        {"vault": "Work", "target": "Note (draft)"},  # its own brackets kept, a title after it not
        {"vault": "Work", "target": "One"},  # an autolink; a parameter given twice counts the first time
        {"vault": "Work", "target": "Inline"},  # inline code counts, as for wikilinks; fenced code doesn't
    ]  # no file, another action, another scheme: none
    # Written by hand, read as marked reads it (lib/knowledge.test.ts has the same cases): a `+` is a plus, a backslash
    # escapes punctuation in a Markdown link (not in an autolink), spaces may come first, an empty first vault is none.
    for md, found in (("[a](obsidian://open?vault=Work&file=C%2B%2B+notes)", ("Work", "C+++notes")),
                      ("[a](obsidian://open?vault=Work&file=Q3\\_plan)", ("Work", "Q3_plan")),
                      ("[a](<obsidian://open?vault=Work&file=A\\>B>)", ("Work", "A>B")),
                      ("[a](obsidian://open?vault=Work&file=Note\\)x)", ("Work", "Note)x")),
                      ("[a](  obsidian://open?vault=Work&file=Spaced)", ("Work", "Spaced")),
                      ("<obsidian://open?vault=Work&file=Auto\\_link>", ("Work", "Auto\\_link")),
                      ("[a](obsidian://open?vault=&vault=Work&file=X)", None),
                      ("[a](obsidian://open?vault=Work&file=Open(unclosed)", None),
                      ("<obsidian://open?vault=Work&file=A B>", None)):
        assert vault.outgoing(md)[2] == ([{"vault": found[0], "target": found[1]}] if found else []), md
    assert vault.vault_link("obsidian://open?vault=Work&file=%E2%82&x=1") == ("Work", "�")  # a broken sequence, as in the browser
    remote.write("Across.md", "[x](obsidian://open?vault=Work&file=Meetings%2FPricing)\n")
    sync(app, base)
    assert data(conn, "Across.md")["vault_links"] == [{"vault": "Work", "target": "Meetings/Pricing"}]


def test_test_and_the_cli_check_report_structure_only(owner, remote, base, settings):
    result = owner.post(f"{INT}/{base}/test").json()
    assert result["ok"] and result["checks"] == [{"ok": True, "message": "reachable, branch main, 5 notes"},
                                                 {"ok": True, "message": "the token may push"}]
    remote.read_only()
    result = owner.post(f"{INT}/{base}/test").json()
    assert not result["ok"] and result["checks"][1] == {"ok": False, "message": "the token can read but not push: give it Contents: Read and write"}
    remote.unauthorized()
    result = owner.post(f"{INT}/{base}/test").json()
    assert not result["ok"] and "access refused" in result["checks"][0]["message"]


# --- writing ------------------------------------------------------------------------------------------------------------


def test_a_write_is_one_commit_on_the_remote_by_loam_and_only_with_the_blob_it_replaces(app, remote, base, conn):
    text = NOTES[RESULTING].replace("Judging a decision", "Judging a choice")
    out = write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": text, "author": "me"}))
    assert remote.read(RESULTING) == text and out["etag"] == etag(conn, RESULTING)
    assert remote.log("-1", "--format=%an|%s") == f"loam (me)|Update {RESULTING}\n"
    with pytest.raises(ApiError) as stale:  # the old blob again: the remote's version comes back, nothing is written
        write(app, conn, base, core.WriteOp("update", RESULTING, "0" * 40, {"body": "Lost?"}))
    assert stale.value.status == 409 and remote.read(RESULTING) == text
    made = write(app, conn, base, core.WriteOp("create", fields={"path": "📘 Knowledge/Concepts/New.md", "body": "New\n", "author": "assistant",
                                                                 "run_id": 42}))
    assert remote.read("📘 Knowledge/Concepts/New.md") == "New\n" and made["remote_key"] == "📘 Knowledge/Concepts/New.md"
    assert remote.log("-1", "--format=%an|%s") == "loam (assistant)|Create 📘 Knowledge/Concepts/New.md (run 42)\n"
    with pytest.raises(ApiError) as exists:
        write(app, conn, base, core.WriteOp("create", fields={"path": "📘 Knowledge/Concepts/New.md", "body": "Again\n"}))
    assert exists.value.status == 409
    write(app, conn, base, core.WriteOp("delete", "📘 Knowledge/Concepts/New.md", etag(conn, "📘 Knowledge/Concepts/New.md")))
    assert "📘 Knowledge/Concepts/New.md" not in items(conn)
    assert "New.md" not in git(remote.root, "--git-dir", str(remote.bare), "ls-tree", "-r", "--name-only", "main")


def test_append_only_hidden_and_outside_paths_are_refused(app, settings, remote, base, conn):
    old = NOTES[LOG]
    write(app, conn, base, core.WriteOp("update", LOG, etag(conn, LOG), {"body": old + "## [2026-10-26] ingest | Ana\n"}))
    assert remote.read(LOG).endswith("ingest | Ana\n")
    for op in (core.WriteOp("update", LOG, etag(conn, LOG), {"body": "# Log\n"}),
               core.WriteOp("delete", LOG, etag(conn, LOG)),
               core.WriteOp("create", fields={"path": "🏃🏽‍♀️ Personal/new.md", "body": "x"}),
               core.WriteOp("create", fields={"path": ".obsidian/x.md", "body": "x"}),
               core.WriteOp("create", fields={"path": "../outside.md", "body": "x"}),
               core.WriteOp("create", fields={"path": "Attachments/x.png", "body": "x"})):
        with pytest.raises(ApiError) as refused:
            write(app, conn, base, op)
        assert refused.value.status == 422, op
    assert not (clone(settings, base).parent / "outside.md").exists()


def test_a_write_through_a_symlinked_folder_is_refused(app, settings, remote, base, conn, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    remote.pull()
    os.symlink(str(outside), remote.mac / "Linked")
    remote.commit("a link")
    sync(app, base)
    with pytest.raises(ApiError) as refused:
        write(app, conn, base, core.WriteOp("create", fields={"path": "Linked/escape.md", "body": "x"}))
    assert refused.value.status == 422 and list(outside.iterdir()) == []


def test_a_push_that_isnt_a_fast_forward_is_rebased_and_both_changes_land(app, remote, base, conn):
    remote.write("People/Ana Novak.md", "Ana leads pricing now.\n")  # Obsidian pushed; loam hasn't synced yet
    write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "Rewritten.\n"}))
    assert remote.read(RESULTING) == "Rewritten.\n" and remote.read("People/Ana Novak.md") == "Ana leads pricing now.\n"
    assert remote.log("--merges", "--format=%s") == ""  # rebased: a straight line


def test_the_same_note_changed_on_both_sides_is_a_conflict_and_nothing_is_lost(app, owner, remote, base, conn):
    remote.write(RESULTING, "Obsidian's version.\n")
    with pytest.raises(ApiError) as conflict:
        write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "loam's version.\n"}))
    assert conflict.value.status == 409
    assert remote.read(RESULTING) == "Obsidian's version.\n"
    assert items(conn)[RESULTING]["etag"] == git(remote.root, "--git-dir", str(remote.bare), "rev-parse", f"main:{RESULTING}").strip()
    write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "loam's version.\n"}))  # on theirs: lands
    assert remote.read(RESULTING) == "loam's version.\n"


def test_a_sync_that_cant_merge_commits_the_markers_flags_the_note_and_clears_once_resolved(app, owner, settings, remote, base, conn):
    here = clone(settings, base)  # a write whose push never landed: loam's commit, still only in its clone
    (here / RESULTING).write_text("loam's line.\n")
    unpushed(here)
    remote.write(RESULTING, "Obsidian's line.\n")
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "warning" and d["attention"] and d["conflicts"] == 1 and d["next_run_at"]
    assert d["sources"][0]["status"]["conflicts"] == [RESULTING]
    assert any(r["outcome"] == "conflict" and RESULTING in r["message"] for r in d["log"])
    on_github = remote.read(RESULTING)
    assert "loam's line." in on_github and "Obsidian's line." in on_github and "<<<<<<<" in on_github  # both sides, for you
    assert data(conn, RESULTING)["conflict"] is True
    owner.post(f"{INT}/{base}/acknowledge")
    sync(app, base)  # still unresolved: a warning each sync, no new conflict row
    d = detail(owner, base)
    assert d["health"] == "warning" and not d["attention"] and d["log"][0]["outcome"] == "warning"
    remote.write(RESULTING, "Both lines, merged by hand.\n")
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "ok" and d["sources"][0]["status"]["conflicts"] == [] and data(conn, RESULTING)["conflict"] is False


# --- the token ------------------------------------------------------------------------------------------------------------


def test_the_token_reaches_only_gits_environment(app, owner, settings, remote, base, conn, caplog):
    caplog.set_level(logging.DEBUG)
    write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "x\n"}))
    remote.timeout()
    sync(app, base)
    remote.fail = None
    remote.unauthorized()
    sync(app, base)
    calls = remote.calls()
    assert {c.split()[0] for c in calls} >= {"clone", "fetch", "push", "ls-remote"}
    assert all(c.endswith(" token") for c in calls)  # every one of them had it
    here = clone(settings, base)
    texts = [caplog.text, owner.get(f"{INT}/{base}").text, owner.get(f"{INT}/{base}/log").text, git(here, "remote", "-v"),
             (here / ".git" / "config").read_text()]
    for table in ("integration", "integration_source", "integration_log", "item"):
        texts += [" ".join(str(v) for v in dict(r).values()) for r in conn.execute(f"SELECT * FROM {table}")]
    for path in Path(settings.db_path).parent.rglob("*"):
        if path.is_file() and path.stat().st_size < 5_000_000 and not path.name.startswith("loam.db"):
            texts.append(path.read_bytes().decode("utf-8", "replace"))
    assert not [t for t in texts if TOKEN in t or "SECRETvalue42" in t]


def test_the_credential_helper_answers_get_with_the_token_and_nothing_else(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "LOAM_VAULT_TOKEN": TOKEN, "GIT_TERMINAL_PROMPT": "0"}
    def fill(host):
        return subprocess.run(["git", *vault.SAFE, *vault.helper(URL), "credential", "fill"], input=f"protocol=https\nhost={host}\n\n",
                              env=env, capture_output=True, text=True, cwd=tmp_path).stdout
    assert f"password={TOKEN}" in fill("github.test") and "username=x-access-token" in fill("github.test")
    assert TOKEN not in fill("elsewhere.example")  # a redirect to another host gets nothing


def test_revoking_one_vaults_token_fails_only_that_vault(app, owner, monkeypatch, conn):
    base_remote = VaultRemote(monkeypatch)
    base = connect(owner, base_remote)
    work_remote = VaultRemote(monkeypatch, url="https://github.test/work-account/notes.git", token="github_pat_11WORK0000",
                              env="TEST_WORK_TOKEN", alongside=base_remote)
    work = connect(owner, work_remote, name="Work", tags=("work",))
    work_remote.unauthorized()
    sync(app, base)
    sync(app, work)
    assert detail(owner, base)["health"] == "ok"
    assert detail(owner, work)["health"] == "needs_attention" and "access refused" in detail(owner, work)["last_error"]


def test_deleting_the_vault_deletes_its_clone(owner, settings, base):
    assert (clone(settings, base) / ".git").is_dir()
    assert owner.delete(f"{INT}/{base}").status_code == 204
    assert not clone(settings, base).exists()


def test_the_cli_adds_the_vault_and_running_it_again_changes_that_one(settings, remote, conn, capsys):
    from loam import cli
    lines = []
    args = cli.argparse.Namespace(name="Personal", url=URL, tag="personal", token_ref="TEST_VAULT_TOKEN", branch="",
                                  hidden=["🏃🏽‍♀️ Personal/"], append_only=[LOG], level="restricted")
    assert cli.vault_add(conn, settings, args, out=lines.append) == 0
    iid, what, name = lines[0].split("\t")
    row = store.get_integration(conn, int(iid))
    assert what == "added" and name == "owner/personal (main)" and row["enabled"] and row["permission"] == "read_write"
    assert store._loads(row["config_json"], {})["hidden_paths"] == ["🏃🏽‍♀️ Personal/"] and row["interval_s"] == 300
    store.update_integration(conn, int(iid), {"config": store._loads(row["config_json"], {}) | {"obsidian_vault": "Personal", "owner_emails": ["owner@example.org"]}})
    args.hidden = ["In Progress/"]  # added to the one it has, never in its place
    assert cli.vault_add(conn, settings, args, out=lines.append) == 0
    assert lines[1].startswith(f"{iid}\tchanged") and len(store.list_integrations(conn)) == 1
    config = store._loads(store.get_integration(conn, int(iid))["config_json"], {})
    assert config["hidden_paths"] == ["🏃🏽‍♀️ Personal/", "In Progress/"]
    assert config["obsidian_vault"] == "Personal" and config["owner_emails"] == ["owner@example.org"]  # set in Settings: kept
    assert config["level"] == "restricted"  # as given
    store.update_integration(conn, int(iid), {"config": config | {"level": "private"}})  # raised in Settings, with a code
    args.level, args.hidden = None, []  # not given: the level it has stays (ADR 0066), never a new one's
    assert cli.vault_add(conn, settings, args, out=[].append) == 0
    config = store._loads(store.get_integration(conn, int(iid))["config_json"], {})
    assert config["level"] == "private"
    args.level = "standard"  # given: no code from the host's command line (ADR 0066 §8), audited as Settings' change is
    assert cli.vault_add(conn, settings, args, out=[].append) == 0
    config = store._loads(store.get_integration(conn, int(iid))["config_json"], {})
    assert config["level"] == "standard"
    assert [tuple(r) for r in conn.execute("SELECT integration_id, action, fields, ip, session FROM destination_log")][-1] == (
        int(iid), "changed", "config.level", None, "cli")
    args.level = None

    # The same repository typed another way changes that vault, and keeps the address it was added with
    store.update_integration(conn, int(iid), {"config": config | {"hidden_paths": ["In Progress/"]}})  # Settings removed one
    args.url, args.hidden = "https://GitHub.TEST/owner/personal/", []
    assert cli.vault_add(conn, settings, args, out=lines.append) == 0
    assert lines[2].startswith(f"{iid}\tchanged") and len(store.list_integrations(conn)) == 1
    config = store._loads(store.get_integration(conn, int(iid))["config_json"], {})
    assert config["url"] == URL and config["hidden_paths"] == ["In Progress/"]  # what Settings took away stays away

    # An address that isn't one is refused, even where it names that repository
    capsys.readouterr()
    args.url = URL + "?token=x"
    assert cli.vault_add(conn, settings, args, out=lines.append) == 1 and len(lines) == 3
    assert "use the repository's https:// address" in capsys.readouterr().err
    assert store._loads(store.get_integration(conn, int(iid))["config_json"], {}) == config


def test_a_repository_is_the_same_however_its_address_is_typed():
    from loam.integrations.vault import repository_key
    same = {repository_key(u) for u in ("https://github.com/you/notes.git", "https://GitHub.com/you/notes", "https://github.com/you/notes/",
                                         "https://github.com/you/notes.git/", " https://github.com/you/notes.git ")}
    assert same == {"https://github.com/you/notes"}
    # the path's case too, as GitHub, GitLab and Gitea ignore it, and https's own port
    assert repository_key("https://github.com/you/Notes.git") == repository_key("https://github.com/you/notes.git")
    assert repository_key("https://github.com:443/you/notes.git") == repository_key("https://github.com/you/notes.git")
    assert repository_key("https://github.com:8443/you/notes.git") != repository_key("https://github.com/you/notes.git")
    assert repository_key("https://github.com/you/notes-git") == "https://github.com/you/notes-git"


# --- what a hostile or odd repository can't do --------------------------------------------------------------------------


def test_no_note_takes_long_to_index_however_its_lines_are_laid_out():
    import time
    hostile = [
        "<<<<<<< x\n=======\n" * 100_000,  # markers that never close
        "<<<<<<< x\n" + "line\n" * 300_000,
        "```\n" * 400_000,  # fences that never close
        "[[a#" * 400_000, "[[" + "a" * 1_900_000, "---\n" + "a: b\n" * 300_000,
    ]
    for text in hostile:
        start = time.monotonic()
        vault.note("Hostile.md", "0" * 40, text.encode(), None, len(text))
        assert time.monotonic() - start < 1, text[:20]
    assert vault.has_markers("a\n<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> main\n")
    assert not vault.has_markers("<<<<<<< HEAD\nmine\n=======\nno end\n")


def test_frontmatter_that_makes_the_parser_raise_anything_is_flagged_and_infinity_is_text():
    for raw in ("x: " + "[" * 5000 + "]" * 5000, "x: " + "9" * 5000):
        fm, _, ok = vault.frontmatter(f"---\n{raw}\n---\nBody")
        assert (fm, ok) == ({}, False)
    fm, _, ok = vault.frontmatter("---\na: .inf\nb: .nan\n---\n")
    assert ok and fm == {"a": "inf", "b": "nan"}
    import json
    json.loads(json.dumps(fm), parse_constant=lambda c: pytest.fail(f"non-standard JSON {c}"))


def test_a_note_over_the_limit_is_indexed_by_its_name_only(app, monkeypatch, remote, base, conn):
    monkeypatch.setattr(vault, "NOTE_MAX", 1000)
    monkeypatch.setattr(vault, "MARK_MAX", 6000)
    remote.write("Big.md", "---\ntitle: Big\n---\n" + "x" * 5000)
    sync(app, base)
    big = items(conn)["Big.md"]
    assert big["title"] == "Big" and data(conn, "Big.md") | {} == {"frontmatter": {}, "links": [], "embeds": [], "vault_links": [], "excerpt": "",
                                                                   "conflict": False, "size": 5019, "too_large": True, "private": False}
    remote.write("Big.md", "---\ntitle: Big\n---\n" + "x" * 5000 + "\n#private\n")  # read alone, only for its tag
    remote.write("Bigger.md", "---\ntitle: Bigger\ntags: [Private/health]\n---\n" + "x" * 5000)
    remote.write("Huge.md", "---\ntitle: Huge\n---\n" + "x" * 7000)  # over MARK_MAX: never read, #private
    sync(app, base)
    assert data(conn, "Big.md")["private"] is True and data(conn, "Bigger.md")["private"] is True and data(conn, "Huge.md")["private"] is True


@pytest.mark.parametrize("text, private", [
    ("---\ntags: [work, private]\n---\nBody.", True),
    ("---\ntags: \"#Private\"\n---\nBody.", True),
    ("---\ntag: private/health\n---\nBody.", True),
    ("---\nTags: [Private]\n---\nBody.", True),  # the key in any case, as Obsidian reads it
    ("---\nTAGS: private\n---\nBody.", True),
    ("---\nTag: private/x\n---\nBody.", True),
    ("---\ntags:\n  - privately\n---\nBody.", False),
    ("Lunch with Bea. #private", True),
    ("Lunch with Bea.\n\n#PRIVATE/health and more", True),
    ("(#private)", True),
    ("```\n#private\n```", True),  # fenced code too: never narrower than Obsidian
    ("Was it #privately held?", False),
    ("A #private-ish thing", False),
    ("See [[Note#private]] and https://example.org/#private", False),
    ("A private vault, no tag.", False),
    ("---\ntitle: [unclosed\nprivate: yes\n---\nBody.", True),  # a frontmatter that doesn't read, with the word: fail closed
    ("---\ntitle: [unclosed\n---\nBody.", False),
])
def test_a_note_is_private_by_its_tag_in_the_frontmatter_or_the_text(text, private):
    """The tag `#private`, as Obsidian has it, or wider; never narrower."""
    fm, _, parsed = vault.frontmatter(text)
    assert vault.marked(text, fm, parsed) is private
    assert vault.marked_large(text.encode()) is private


def test_hiding_more_than_half_the_vault_takes_those_notes_out_at_once(app, owner, remote, base, conn):
    config = {**remote.body["config"], "hidden_paths": [*remote.body["config"]["hidden_paths"], "📘 Knowledge/"]}
    assert owner.patch(f"{INT}/{base}", json={"code": owner.code(), "config": config}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    assert sorted(items(conn)) == ["People/Ana Novak.md"]


def test_a_rewound_remote_is_taken_as_it_is_and_nothing_purged_goes_back(app, owner, remote, base, conn):
    remote.write("Secret.md", "password: hunter2\n")
    sync(app, base)
    assert "Secret.md" in items(conn)
    git(remote.mac, "reset", "-q", "--hard", "HEAD~1")
    git(remote.mac, "push", "-q", "--force", "origin", "HEAD:main")
    sync(app, base)
    assert "hunter2" not in remote.log("-p") and "Secret.md" not in items(conn)
    assert "rewritten" in detail(owner, base)["log"][0]["message"]


def test_an_amended_remote_keeps_loams_unpushed_change_and_never_the_purged_commit(app, owner, settings, remote, base, conn):
    remote.write("People/Ana Novak.md", "Ana, with her phone number 079 000 00 00.\n")
    sync(app, base)
    here = clone(settings, base)  # a write whose push never landed: loam's commit, only in its clone
    (here / RESULTING).write_text("loam's change.\n")
    unpushed(here)
    (remote.mac / "People/Ana Novak.md").write_text("Ana works on pricing, no number.\n")
    git(remote.mac, "commit", "-q", "--amend", "-am", "vault backup")
    git(remote.mac, "push", "-q", "--force", "origin", "HEAD:main")
    sync(app, base)
    assert "079 000" not in remote.log("-p")
    assert remote.read(RESULTING) == "loam's change.\n" and remote.read("People/Ana Novak.md") == "Ana works on pricing, no number.\n"


def test_a_run_that_died_after_fetching_a_rewritten_remote_still_pushes_nothing_purged(app, owner, settings, remote, base, conn):
    remote.write("Secret.md", "password: hunter2\n")
    sync(app, base)
    git(remote.mac, "reset", "-q", "--hard", "HEAD~1")
    git(remote.mac, "push", "-q", "--force", "origin", "HEAD:main")
    here = clone(settings, base)  # the dead run's fetch: the rewritten branch in loam's own ref, nothing else moved
    git(here, "fetch", "-q", str(remote.bare), "+main:refs/loam/fetched")
    sync(app, base)
    assert "hunter2" not in remote.log("-p") and "Secret.md" not in items(conn)


@pytest.mark.parametrize("branch", ["", "main"])  # with a branch set, HEAD is compared only once it's settled
def test_what_a_dead_run_left_behind_is_undone_before_the_next_sync(app, owner, settings, remote, base, conn, branch):
    if branch:
        assert owner.patch(f"{INT}/{base}", json={"code": owner.code(), "config": {**remote.body["config"], "branch": branch}}).status_code == 200
        drive(app, app.state.scheduler.wait_idle())
    here = clone(settings, base)
    remote.write(RESULTING, "Obsidian's line.\n")
    (here / RESULTING).write_text("loam's line.\n")
    unpushed(here)
    git(here, "fetch", "-q", str(remote.bare), "+main:refs/remotes/origin/main")
    assert subprocess.run(["git", "rebase", "origin/main"], cwd=here, capture_output=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).returncode != 0  # stopped mid-rebase, HEAD detached
    (here / ".git" / "index.lock").write_text("")
    sync(app, base)
    d = detail(owner, base)
    assert d["health"] == "warning" and d["sources"][0]["status"]["conflicts"] == [RESULTING]  # merged with markers, not stuck
    assert not (here / ".git" / "rebase-merge").exists() and git(here, "symbolic-ref", "--short", "HEAD").strip() == "main"


def test_a_new_address_is_cloned_anew(app, owner, monkeypatch, settings, remote, base, conn):
    other = VaultRemote(monkeypatch, url="https://github.test/owner/other.git", alongside=remote)
    other.write("Only here.md", "Other repository.\n")
    config = {**remote.body["config"], "url": other.url}
    assert owner.patch(f"{INT}/{base}", json={"code": owner.code(), "config": config}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    assert "Only here.md" in items(conn) and "cloned it again" in detail(owner, base)["log"][0]["message"]
    assert git(clone(settings, base), "config", "--get", "remote.origin.url").strip() == other.url


def test_a_write_github_doesnt_take_is_dropped_so_the_answer_is_what_github_has(app, remote, settings, base, conn):
    remote.push_error()
    with pytest.raises(ApiError) as failed:
        write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "Lost.\n"}))
    assert failed.value.status == 502
    remote.fail = None
    sync(app, base)
    assert remote.read(RESULTING) == NOTES[RESULTING] and data(conn, RESULTING)["excerpt"].startswith("Judging")


def test_writing_what_a_note_already_says_changes_nothing(app, remote, base, conn):
    before = remote.log("--format=%H")
    out = write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": NOTES[RESULTING]}))
    assert out["etag"] == etag(conn, RESULTING) and remote.log("--format=%H") == before


def test_an_append_only_note_over_the_index_limit_still_only_grows(app, monkeypatch, remote, base, conn):
    monkeypatch.setattr(vault, "NOTE_MAX", 100)
    long = NOTES[LOG] + "".join(f"## [2026-10-{d:02}] ingest | note {d}\n" for d in range(1, 20))
    write(app, conn, base, core.WriteOp("update", LOG, etag(conn, LOG), {"body": long}))
    with pytest.raises(ApiError) as refused:  # the first 100 bytes kept, the rest rewritten
        write(app, conn, base, core.WriteOp("update", LOG, etag(conn, LOG), {"body": long[:100] + "rewritten\n" + long}))
    assert refused.value.status == 422 and remote.read(LOG) == long


def test_a_key_git_spells_in_nfd_is_written_as_spelled_and_a_case_twin_is_refused(app, remote, base, conn):
    import unicodedata
    nfd = unicodedata.normalize("NFD", "People/Zoë.md")
    remote.write(nfd, "Zoë.\n")
    sync(app, base)
    write(app, conn, base, core.WriteOp("update", nfd, etag(conn, nfd), {"body": "Zoë, updated.\n"}))
    assert remote.read(nfd) == "Zoë, updated.\n"
    with pytest.raises(ApiError) as twin:
        write(app, conn, base, core.WriteOp("create", fields={"path": "people/ana novak.md", "body": "x"}))
    assert twin.value.status == 422


def test_git_as_loam_runs_it_refuses_anything_but_https(tmp_path, remote):
    bare = remote.bare
    for url in (f"file://{bare}", str(bare), f"ext::sh -c touch% {tmp_path}/pwned"):
        res = subprocess.run(["git", *vault.SAFE, "ls-remote", url],
                             capture_output=True, text=True, cwd=tmp_path, env={"PATH": os.environ["PATH"], "HOME": str(tmp_path),
                                                                               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        assert res.returncode != 0 and "not allowed" in res.stderr, (url, res.stderr)
    assert not (tmp_path / "pwned").exists()


def test_a_vault_gets_a_longer_run_than_a_calendar(app, base):
    assert app.state.scheduler._limit(base) == vault.RUN_TIMEOUT > app.state.scheduler.run_timeout


def test_deleting_a_vault_takes_a_clone_a_run_cut_short_with_it(owner, settings, base):
    leftover = clone(settings, base).parent / f".{base}.0123abcd"
    leftover.mkdir()
    assert owner.delete(f"{INT}/{base}").status_code == 204
    assert not leftover.exists() and not clone(settings, base).exists()


def test_a_rewritten_remote_that_clashes_with_loams_change_keeps_both_with_markers_and_not_the_purged_commit(app, owner, settings,
                                                                                                              remote, base, conn):
    remote.write(RESULTING, "Resulting, and my PIN 4471.\n")
    sync(app, base)
    here = clone(settings, base)
    (here / RESULTING).write_text("loam's version.\n")
    unpushed(here)
    (remote.mac / RESULTING).write_text("Resulting, without the PIN.\n")
    git(remote.mac, "commit", "-q", "--amend", "-am", "vault backup")
    git(remote.mac, "push", "-q", "--force", "origin", "HEAD:main")
    sync(app, base)
    assert "PIN 4471" not in remote.log("-p")  # the PIN, not a commit id that happens to hold 4471 (bec4471… on CI)
    on_github = remote.read(RESULTING)
    assert "loam's version." in on_github and "without the PIN" in on_github and data(conn, RESULTING)["conflict"]


def test_a_write_the_secret_store_stops_at_the_push_never_lands_later(app, monkeypatch, remote, base, conn):
    from loam import secrets
    def down(self, field):
        raise secrets.Unavailable("infisical unreachable")
    with monkeypatch.context() as m:
        m.setattr(secrets.SecretAccessor, "get", down)
        with pytest.raises(ApiError) as failed:
            write(app, conn, base, core.WriteOp("update", RESULTING, etag(conn, RESULTING), {"body": "Written while Infisical was down.\n"}))
    assert failed.value.status == 502
    sync(app, base)
    assert remote.read(RESULTING) == NOTES[RESULTING]


def test_only_loams_own_commits_are_ever_put_back_on_the_remote(app, settings, remote, base, conn):
    remote.write("People/Ana Novak.md", "Ana, number 079 000 00 00.\n")
    sync(app, base)
    here = clone(settings, base)  # as if a run died after catching up but before moving its tracking ref
    git(here, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    git(remote.mac, "reset", "-q", "--hard", "HEAD~1")
    git(remote.mac, "push", "-q", "--force", "origin", "HEAD:main")
    sync(app, base)
    assert "079 000" not in remote.log("-p")


def test_a_file_is_added_only_for_you_only_as_bytes_and_never_over_one_there(app, conn, remote, base):
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 8
    for fields in ({"path": "Attachments/a.png", "data": png},  # an agent's: no
                   {"path": "Attachments/a.png", "data": "text", "owner": True},  # text isn't a file's bytes
                   {"path": "Attachments/a.md", "data": png, "owner": True},  # a note is written as one
                   {"path": "Notes/a.png", "data": png, "owner": True}):  # files only where notes' embeds are
        with pytest.raises(ApiError) as refused:
            write(app, conn, base, core.WriteOp("create", fields=fields))
        assert refused.value.status == 422
    with pytest.raises(ApiError) as refused:
        write(app, conn, base, core.WriteOp("update", "Attachments/chart.png", "0" * 40, {"data": png, "owner": True}))
    assert refused.value.status == 422
    with pytest.raises(ApiError) as exists:
        write(app, conn, base, core.WriteOp("create", fields={"path": "Attachments/chart.png", "data": png, "owner": True}))
    assert exists.value.status == 409
    made = write(app, conn, base, core.WriteOp("create", fields={"path": "Attachments/a.png", "data": png, "owner": True}))
    assert made["remote_key"] == "Attachments/a.png" and "Attachments/a.png" not in items(conn)
    assert git(Path(remote.root), "--git-dir", str(remote.bare), "cat-file", "-s", "main:Attachments/a.png") == "16\n"
