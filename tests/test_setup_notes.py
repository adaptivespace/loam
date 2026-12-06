"""Settings → Setup's "Your notes" (part d; ADR 0062): a vault, a git repository of Markdown notes, connected
for one fresh 6-digit code through its own route, the repository tried with the token (an authenticated ls-remote, the
kind's discover) before anything is saved and a failure said in plain words. Made as scripts/vault-add.sh makes one:
read and write, private, synced every 5 minutes, no agent grant, switched on, cloned by its first sync into loam's own
folder for it. The token is in loam's store and reaches only git's environment. The checklist's item is done while a
vault works, read at each answer; the walkthrough after a login never opens it. The order and its races are
gated_connect's, proven in tests/test_setup_calendar.py; here each is checked once more through this route, against a
bare repository on disk behind git as loam runs it (tests/fake_vault.py), never a real git host."""

import logging
import re
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from fake_vault import REAL_GIT, VaultRemote
from test_destination_gate import error, wrong
from test_mcp import bearer
from test_secrets_api import accepted_then
from loam import agents, auth, db, instance, secrets
from loam.integrations import api, core, engine, store, vault

UI = "/ui/api"
CONNECT = f"{UI}/vaults/connect"
URL = "https://github.test/owner/notes.git"
TOKEN = "test-only-not-a-real-vault-token-V4ult9xQ"  # a token no other test or fixture has
REFUSED = "test-only-not-the-right-vault-token"
READ_ONLY = "test-only-read-only-vault-token"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture(autouse=True)
def scrub_set(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})


@pytest.fixture
def syncs(app, monkeypatch) -> list[int]:
    started = []
    monkeypatch.setattr(app.state.scheduler, "spawn_from_thread", lambda loop, iid, trigger: started.append(iid) or True)
    return started


@pytest.fixture
def remote(monkeypatch) -> VaultRemote:
    made = VaultRemote(monkeypatch, url=URL, token=TOKEN, env="TEST_NOTES_VAULT_TOKEN")
    made.unauthorized(REFUSED)  # a token the git host refuses
    made.read_only(READ_ONLY)  # one it takes for reading only
    return made


def body(**more) -> dict:
    return {"url": URL, "token": TOKEN} | more


def state(conn) -> tuple:
    """Everything a connect could write: integrations, their sources, secrets, both audits, and the code's step."""
    return tuple(conn.execute(sql).fetchall() for sql in (
        "SELECT * FROM integration", "SELECT * FROM integration_source", "SELECT * FROM stored_secret", "SELECT * FROM secret_log",
        "SELECT * FROM destination_log", "SELECT totp_last_counter FROM owner"))


def step(owner) -> dict:
    return next(s for s in owner.get(f"{UI}/walkthrough").json()["steps"] if s["step"] == "notes")


def failures(conn) -> int:
    return conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0]


def git_refs(remote: VaultRemote) -> str:
    """The remote's branches and where each is: what a push that sends nothing leaves as it was."""
    return subprocess.run([REAL_GIT, "--git-dir", str(remote.bare), "for-each-ref"], capture_output=True, text=True, check=True).stdout


def clones(settings):
    return core.workdir(settings.db_path, vault.Vault, 0).parent  # /data/vaults


# --- connecting -----------------------------------------------------------------------------------------------------


def test_your_notes_connect_for_one_code_as_vault_add_makes_a_vault_with_the_token_in_loams_store(owner, app, settings, conn, remote, syncs):
    code = owner.code()
    refs = git_refs(remote)
    r = owner.post(CONNECT, json=body(code=code))
    assert r.status_code == 201, r.text
    assert git_refs(remote) == refs  # the dry-run push changed no branch
    made = r.json()
    iid = made["id"]
    assert made["secret_refs"] == {"token": f"VAULT_{iid}_TOKEN"} and TOKEN not in r.text
    assert (made["config"]["url"], made["config"]["branch"], made["config"]["level"]) == (URL, "", "restricted")
    assert made["config"] == vault.VaultConfig(url=URL).model_dump()  # nothing hidden, append-only or linted until you say
    assert [s["name"] for s in made["sources"]] == ["owner/notes (main)"]
    row = store.get_integration(conn, iid)
    assert (row["kind"], row["name"], row["permission"], row["enabled"], row["interval_s"], row["default_tags_json"]) == (
        "vault", "notes", "read_write", 1, 300, "[]")
    assert all(agents.vault_level(conn, a, iid) is None for (a,) in conn.execute("SELECT id FROM agent"))  # no agent reads it
    assert syncs == [iid]  # its first sync, now
    assert TOKEN in secrets._known and TOKEN not in secrets._transient  # scrubbed for good by the accepted write
    assert app.state.integrations.secrets.resolve(f"VAULT_{iid}_TOKEN") == TOKEN
    assert [tuple(r) for r in conn.execute("SELECT name, action FROM secret_log")] == [(f"VAULT_{iid}_TOKEN", "saved")]
    fields = conn.execute("SELECT integration_id, action, fields FROM destination_log").fetchone()
    assert tuple(fields)[:2] == (iid, "created") and {"config.url", "config.branch", "secret_refs.token"} <= set(fields[2].split(", "))
    assert remote.calls() == ["ls-remote token", "push token"]  # what's there, then whether it may write
    assert not clones(settings).exists()  # the check clones nothing
    assert step(owner) == {"step": "notes", "state": "done", "walkthrough": False}
    # one code for both writes: its step is taken, so the next change with it is refused
    assert owner.delete(f"{UI}/integrations/{iid}").status_code == 204
    assert error(owner.post(CONNECT, json=body(code=code))) == (400, "invalid_code")


def test_its_first_sync_clones_into_loams_own_folder_for_it_and_reads_the_notes(owner, app, settings, conn, remote, syncs):
    """Never a folder you chose: /data/vaults/<id>, as for every vault, which deleting it removes."""
    iid = owner.post(CONNECT, json=body(code=owner.code())).json()["id"]
    engine.run_integration(app.state.integrations, iid, "manual")
    folder = core.workdir(settings.db_path, vault.Vault, iid)
    assert (folder / ".git").is_dir() and [p.name for p in clones(settings).iterdir()] == [str(iid)]
    assert TOKEN not in (folder / ".git" / "config").read_text()
    assert conn.execute("SELECT count(*) FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ?",
                        (iid,)).fetchone()[0] > 0
    assert owner.delete(f"{UI}/integrations/{iid}").status_code == 204
    assert not folder.exists()


def test_a_branch_given_is_the_one_synced(owner, remote, syncs):
    r = owner.post(CONNECT, json=body(branch=" main ", code=owner.code()))
    assert r.status_code == 201, r.text
    assert r.json()["config"]["branch"] == "main"


def test_the_token_reaches_only_gits_environment_never_an_argument_or_the_address(owner, remote, syncs, monkeypatch):
    seen = []
    run = subprocess.run

    def watched(args, **kw):
        seen.append(([str(a) for a in args], dict(kw.get("env") or {})))
        return run(args, **kw)
    monkeypatch.setattr(vault.subprocess, "run", watched)
    for sent in (body(token=REFUSED, code=owner.code()), body(code=owner.code())):
        r = owner.post(CONNECT, json=sent)
        assert r.status_code in (201, 422) and sent["token"] not in r.text
    asked = [(args, env) for args, env in seen if "ls-remote" in args or "push" in args]
    assert [env.get("LOAM_VAULT_TOKEN") for _, env in asked] == [REFUSED, TOKEN, TOKEN]  # the refused one never got to push
    for args, env in seen:
        assert not any(t in a for a in args for t in (TOKEN, REFUSED))  # neither in argv nor in the address git is given
        assert not any(t in v for k, v in env.items() if k != "LOAM_VAULT_TOKEN" for t in (TOKEN, REFUSED))


# --- the order of the checks, and what a refusal leaves -------------------------------------------------------------


@pytest.mark.parametrize("change, said", [
    ({"url": "http://github.test/owner/notes.git"}, api.NOTES.bad_config["url"]),
    ({"url": "git@github.test:owner/notes.git"}, api.NOTES.bad_config["url"]),  # ssh: never
    ({"url": "ssh://git@github.test/owner/notes.git"}, api.NOTES.bad_config["url"]),
    ({"url": f"https://x-access-token:{TOKEN}@github.test/owner/notes.git"}, api.NOTES.bad_config["url"]),  # a token in it
    ({"url": f"https://github.test/owner/notes.git?token={TOKEN}"}, api.NOTES.bad_config["url"]),
    ({"url": "https://github.test/owner/no\ntes.git"}, api.NOTES.bad_config["url"]),
    ({"url": "https://github.test/"}, api.NOTES.bad_config["url"]),
    # the host is spelled into git's -c credential.<scheme>://<host>.helper=…, which git splits at its first `=`
    ({"url": "https://127.0.0.1.helper=!touch${IFS}pwned;/x.git"}, api.NOTES.bad_config["url"]),
    ({"url": "https://github.test%2F.helper/owner/notes.git"}, api.NOTES.bad_config["url"]),
    ({"url": "https://gīthub.test/owner/notes.git"}, api.NOTES.bad_config["url"]),  # a host that only looks like it
    ({"url": "https://github.test/owner/no\u200btes.git"}, api.NOTES.bad_config["url"]),  # a zero-width space
    ({"url": "https://github.test/owner/\u202eston.git"}, api.NOTES.bad_config["url"]),  # a right-to-left override
    ({"url": ""}, api.NOTES.bad_config["url"]),
    ({"branch": "-main"}, api.NOTES.bad_config["branch"]),
    ({"branch": "main..x"}, api.NOTES.bad_config["branch"]),
    ({"token": "short"}, "The access token: that's too short to be a secret. loam takes 6 characters or more"),
    ({"token": TOKEN + "\nusername=someone"}, "The access token: that isn't one. A token is one word, with no spaces"),
    ({"token": "two words for a token"}, "The access token: that isn't one. A token is one word, with no spaces"),
])
def test_a_mistake_in_the_request_is_named_before_the_lockout_and_the_code(owner, conn, remote, syncs, change, said):
    before = state(conn)
    code = owner.code()
    r = owner.post(CONNECT, json=body(code=code) | change)
    assert error(r) == (422, "invalid") and r.json()["error"]["message"] == said
    assert TOKEN not in r.text and state(conn) == before and syncs == [] and remote.calls() == [] and failures(conn) == 0
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201  # the code still works


def test_a_token_pasted_with_a_line_end_is_the_token(owner, app, remote, syncs):
    r = owner.post(CONNECT, json=body(token=f" {TOKEN}\n", code=owner.code()))
    assert r.status_code == 201, r.text
    assert app.state.integrations.secrets.resolve(r.json()["secret_refs"]["token"]) == TOKEN


@pytest.mark.parametrize("field, value", [
    ("level", "standard"), ("hidden_paths", []), ("append_only_paths", ["log.md"]), ("config", {"level": "standard"}),
    ("secret_refs", {"token": "OTHER"}), ("permission", "read"), ("name", "Mine"), ("enabled", False), ("interval_s", 60),
    ("kind", "vault"), ("default_tags", ["work"]),
])
def test_the_body_takes_nothing_but_what_the_screen_asks(owner, conn, remote, syncs, field, value):
    """Its level, paths, references and the rest are Settings → Sources': none can be slipped in here."""
    before = state(conn)
    code = owner.code()
    r = owner.post(CONNECT, json=body(code=code) | {field: value})
    assert error(r) == (422, "invalid") and state(conn) == before and syncs == [] and remote.calls() == [] and failures(conn) == 0
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201  # the code still works


@pytest.mark.parametrize("again", [URL, "https://GitHub.test/owner/notes", "https://github.test/owner/notes/",
                                   "https://github.test/Owner/Notes.git", "https://github.test:443/owner/notes.git"])
def test_a_repository_connected_already_is_409_before_the_lockout_and_the_code_however_it_is_spelled(owner, conn, remote, syncs, again):
    assert owner.post(CONNECT, json=body(code=owner.code())).status_code == 201
    before, asked = state(conn), len(remote.calls())
    code = owner.code()
    r = owner.post(CONNECT, json=body(url=again, code=code))
    assert error(r) == (409, "exists") and r.json()["error"]["message"] == (
        "That repository is connected already, as notes. Change it in Settings → Sources")
    assert state(conn) == before and len(remote.calls()) == asked and failures(conn) == 0 and syncs == [before[0][0]["id"]]
    assert owner.delete(f"{UI}/integrations/{before[0][0]['id']}").status_code == 204
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201  # unused all along


def test_the_lockout_comes_before_the_names_and_the_code(owner, conn, remote, syncs, monkeypatch):
    asked = []
    monkeypatch.setattr(secrets.SecretStore, "elsewhere", lambda self, name: asked.append(name))
    with conn:
        for _ in range(auth.IP_LOCK_AFTER):
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)", (auth._iso(auth._now()),))
    before = state(conn)
    assert error(owner.post(CONNECT, json=body(code=owner.code()))) == (429, "locked")
    assert asked == [] and remote.calls() == [] and state(conn) == before and syncs == [] and secrets._known == set()


def test_a_name_set_on_the_computer_loam_runs_on_is_409_before_the_code(owner, conn, remote, syncs, monkeypatch):
    code = owner.code()
    name = f"VAULT_{store.next_id(conn)}_TOKEN"
    monkeypatch.setenv(name, "test-only-not-a-real-vault-token")
    before = state(conn)
    r = owner.post(CONNECT, json=body(code=code))
    assert error(r) == (409, "secret_elsewhere") and name in r.json()["error"]["message"]
    assert state(conn) == before and remote.calls() == [] and secrets._known == set()
    monkeypatch.delenv(name)
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201  # unused all along


def test_no_code_asks_for_one_uncounted_and_a_wrong_one_is_counted_and_tries_nothing(owner, conn, remote, syncs):
    before = state(conn)
    assert error(owner.post(CONNECT, json=body())) == (400, "code_required")
    assert error(owner.post(CONNECT, json=body(code=wrong(owner.code())))) == (400, "invalid_code")
    assert failures(conn) == 1  # the wrong one only
    assert state(conn) == before and syncs == [] and remote.calls() == [] and secrets._known == set()


@pytest.mark.parametrize("how, said", [
    ("refused", api.NOTES.refused),
    ("read only", api.NOTES.read_only),
    ("no answer", api.UNREACHABLE),
    ("no such branch", api.NOTES.not_found),
    ("the host failed", api.NOTES.not_found),
])
def test_a_failed_check_says_why_in_plain_words_writes_nothing_and_leaves_the_code(owner, settings, conn, remote, syncs, caplog, how, said,
                                                                                  tmp_path, monkeypatch):
    # The push check's folder is made in a temp folder of this test's own: other workers' checks make theirs in the
    # shared one at the same time, so a look there could find one of theirs
    own = tmp_path / "tmp"
    own.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(own))
    sent = {"refused": body(token=REFUSED), "read only": body(token=READ_ONLY), "no such branch": body(branch="drafts")}.get(how, body())
    if how == "no answer":
        remote.timeout()
    if how == "the host failed":
        remote.server_error()
    before = state(conn)
    code = owner.code()
    with caplog.at_level(logging.DEBUG):
        refused = owner.post(CONNECT, json={**sent, "code": code})
    assert error(refused) == (422, "check_failed") and refused.json()["error"]["message"] == said
    assert not re.search(r"\b[1-5]\d\d\b|HTTP|ls-remote|\bgit\b", said)  # never a status, nor a command
    assert state(conn) == before and syncs == [] and failures(conn) == 1  # counted, as a wrong code
    assert not clones(settings).exists() and not list(own.glob("loam-vault-push-*"))  # its folder gone
    for value in (TOKEN, REFUSED, READ_ONLY):
        assert value not in refused.text and value not in caplog.text and value not in secrets._known  # scrubbed a while, not for good
    remote.fail = None
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201  # fixed and sent again: the same code


def test_another_integration_made_meanwhile_is_409_and_gives_the_code_back(owner, conn, settings, remote, syncs, monkeypatch):
    check = auth.fresh_code
    accepted_then(monkeypatch, settings, lambda other, step: other.execute(
        "INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'Other', 'read', 'x', 'x')"))
    code = owner.code()
    r = owner.post(CONNECT, json=body(code=code))
    assert error(r) == (409, "conflict") and syncs == []
    assert [row["name"] for row in conn.execute("SELECT name FROM integration")] == ["Other"]  # only the other one
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    monkeypatch.setattr(auth, "fresh_code", check)
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201


def test_the_same_repository_connected_meanwhile_is_409_exists_in_the_write_and_gives_the_code_back(owner, conn, settings, remote, syncs, monkeypatch):
    """Another request connected this repository between the first look and the write: the same 409 in words."""
    check = auth.fresh_code
    accepted_then(monkeypatch, settings, lambda other, step: other.execute(
        "INSERT INTO integration (kind, name, permission, config_json, created_at, modified_at)"
        " VALUES ('vault', 'Mine', 'read_write', ?, 'x', 'x')", ('{"url": "https://github.test/owner/notes"}',)))
    code = owner.code()
    r = owner.post(CONNECT, json=body(code=code))
    assert error(r) == (409, "exists") and "as Mine" in r.json()["error"]["message"]
    assert syncs == [] and [n for (n,) in conn.execute("SELECT name FROM integration")] == ["Mine"]
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0 and conn.execute("SELECT count(*) FROM secret_log").fetchone()[0] == 0
    with conn:
        conn.execute("DELETE FROM integration")
    monkeypatch.setattr(auth, "fresh_code", check)
    assert owner.post(CONNECT, json=body(code=code)).status_code == 201  # the code still works


def test_no_transaction_is_open_while_the_repository_is_tried(owner, settings, remote, syncs, monkeypatch):
    """ADR 0061's rule: no network call inside a write. The database is free to write while git asks the remote."""
    took = []
    discover = vault.Vault.discover

    def probing(self, ctx):
        with closing(sqlite3.connect(settings.db_path, timeout=0, isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")  # raises "database is locked" while another connection holds a write
            other.execute("ROLLBACK")
        took.append(ctx.config.url)
        return discover(self, ctx)
    monkeypatch.setattr(vault.Vault, "discover", probing)
    assert owner.post(CONNECT, json=body(code=owner.code())).status_code == 201
    assert took == [URL]


def test_no_value_in_any_answer_or_log_line(owner, conn, remote, syncs, caplog):
    with caplog.at_level(logging.DEBUG):
        answers = [owner.post(CONNECT, json=body(code=wrong(owner.code()))),
                   owner.post(CONNECT, json=body(token=TOKEN + "x" * 9000, code=owner.code())),
                   owner.post(CONNECT, json=body(url=f"https://{TOKEN}@github.test/owner/notes.git", code=owner.code())),
                   owner.post(CONNECT, json=body(branch="drafts", code=owner.code())),
                   owner.post(CONNECT, json=body(code=owner.code()))]
        iid = answers[-1].json()["id"]
        answers += [owner.get(f"{UI}/integrations/{iid}"), owner.get(f"{UI}/secrets"), owner.get(f"{UI}/walkthrough")]
    assert [a.status_code for a in answers] == [400, 422, 422, 422, 201, 200, 200, 200]
    for a in answers:
        assert TOKEN not in a.text and TOKEN not in str(a.headers)
    assert TOKEN not in caplog.text
    assert f"Secret VAULT_{iid}_TOKEN saved in loam's store" in caplog.text  # by name


def test_only_the_owners_session_reaches_it(app, owner, remote, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.post("/api/v1/vaults/connect", json=body(code="000000")).status_code == 403  # the owner's only
    assert agent.post(CONNECT, json=body(code="000000")).status_code == 401  # a token is no session
    assert owner.post(f"{UI}/auth/logout").status_code == 204
    assert owner.post(CONNECT, json=body(code="000000")).status_code == 401
    assert remote.calls() == []


def test_a_token_that_isnt_one_word_never_reaches_git_however_it_was_saved(remote):
    """A token saved in Settings → Secrets, or in the environment, isn't checked as Setup's is: git's environment
    refuses it, as the credential helper would print a line end in it as another line of git's protocol."""
    config = vault.VaultConfig(url=URL)
    for bad in (TOKEN + "\nusername=someone", f"{TOKEN} more", TOKEN + "\u200b"):
        ctx = core.Ctx(config=config, secrets=engine.Typed({"token": bad}), http=None, now=None, timezone="UTC", warn=lambda m: None)
        with pytest.raises(core.ConfigError, match="isn't one word"):
            vault.Repo(ctx, Path(tempfile.gettempdir()))._env(network=True)
    ctx = core.Ctx(config=config, secrets=engine.Typed({"token": TOKEN}), http=None, now=None, timezone="UTC", warn=lambda m: None)
    assert vault.Repo(ctx)._env(network=True)["LOAM_VAULT_TOKEN"] == TOKEN
    assert "LOAM_VAULT_TOKEN" not in vault.Repo(ctx)._env(network=False)
    assert remote.calls() == []


# --- deleting it ----------------------------------------------------------------------------------------------------


def test_deleting_it_removes_the_token_loam_named_for_it_audited(owner, conn, remote, syncs, caplog):
    iid = owner.post(CONNECT, json=body(code=owner.code())).json()["id"]
    with caplog.at_level(logging.WARNING, logger="loam"):
        assert owner.delete(f"{UI}/integrations/{iid}").status_code == 204
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    session = owner.get(f"{UI}/sessions").json()[0]["id"]
    removed = [tuple(r) for r in conn.execute("SELECT name, action, ip, session FROM secret_log WHERE action = 'removed'")]
    assert removed == [(f"VAULT_{iid}_TOKEN", "removed", "testclient", session)]
    assert f"Secret VAULT_{iid}_TOKEN removed in loam's store" in caplog.text
    assert step(owner)["state"] is None  # removed: left again


# --- the checklist's "Your notes" -----------------------------------------------------------------------------------


def test_your_notes_are_on_the_checklist_only_and_done_while_a_vault_works(owner, conn, remote, syncs):
    steps = owner.get(f"{UI}/walkthrough").json()["steps"]
    assert [(s["step"], s["walkthrough"]) for s in steps][5] == ("notes", False) and step(owner)["state"] is None
    assert owner.put(f"{UI}/walkthrough/notes", json={"state": "skipped"}).status_code == 200
    assert step(owner)["state"] == "skipped"
    iid = owner.post(CONNECT, json=body(code=owner.code())).json()["id"]
    assert step(owner)["state"] == "done"
    with conn:  # its token revoked, say: it needs you, so it's left again
        conn.execute("UPDATE integration SET health = 'needs_attention' WHERE id = ?", (iid,))
    assert step(owner)["state"] == "skipped"
    with conn:
        conn.execute("UPDATE integration SET health = 'failing' WHERE id = ?", (iid,))  # a hiccup it retries: still works
    assert step(owner)["state"] == "done"
    with conn:
        conn.execute("UPDATE integration SET enabled = 0 WHERE id = ?", (iid,))
    assert step(owner)["state"] == "skipped"  # switched off


def test_an_instance_with_a_vault_has_it_done_with_no_migration(tmp_path):
    with closing(db.connect(str(tmp_path / "old.db"))) as old:
        db.migrate(old)
        with old:
            old.execute("INSERT INTO integration (kind, name, permission, enabled, health, created_at, modified_at)"
                        " VALUES ('vault', 'Personal', 'read_write', 1, 'ok', 'x', 'x')")
        assert instance.walkthrough_json(old)["steps"][5] == {"step": "notes", "state": "done", "walkthrough": False}
        with old:
            old.execute("UPDATE integration SET kind = 'github'")
        assert instance.walkthrough_json(old)["steps"][5]["state"] is None  # a repository's issues are no notes
