"""Settings → Secrets (ADR 0061): loam's own secret store, write-only, each change for a fresh 6-digit code."""

import base64
import dataclasses
import json
import logging
import secrets as random
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pyotp
import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from test_integrations import CALDAV_USER, INT, CalDavRemote, drive, sync
from test_runs import AGENTS, API, bearer, orchestrator, start  # noqa: F401  (fixtures)
from test_secrets import FakeInfisical
from loam import auth, bundle, cli, db, secrets

SECRETS = "/ui/api/secrets"
CLAUDE = bundle.CLAUDE_TOKEN


class Clock:
    def __init__(self):
        self.now = datetime.now(UTC)

    def code(self, secret: str) -> str:
        return pyotp.TOTP(secret).at(self.now)

    def next_step(self):
        self.now += timedelta(seconds=30)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def clock(monkeypatch, owner, conn):
    """auth's clock, at the start of the first TOTP step setup did not use."""
    c = Clock()
    last = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    c.now = max(c.now, datetime.fromtimestamp((last + 1) * 30, UTC))
    monkeypatch.setattr(auth, "_now", lambda: c.now)
    return c


@pytest.fixture(autouse=True)
def scrub_set(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})


def change(owner, clock, code: str | None = None, **body):
    body = {"code": code or clock.code(owner.totp_secret), **body}  # as JSON escapes it: a lone surrogate too, as \ud800
    return owner.post(SECRETS, content=json.dumps(body), headers={"Content-Type": "application/json"})


def names(owner) -> list[str]:
    return [s["name"] for s in owner.get(SECRETS).json()["secrets"]]


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def infisical(app, settings, fake: FakeInfisical) -> None:
    """The process's secret store, as on an instance whose secrets are in Infisical."""
    linked = dataclasses.replace(settings, infisical_url="http://infisical:8080", infisical_client_id="cid",
                                 infisical_client_secret="csecret", infisical_project_id="proj")
    app.state.integrations.secrets = secrets.SecretStore(linked, fake.transport)


def test_only_the_owners_session_with_csrf_reaches_it(app, owner, clock, mint):
    anonymous = TestClient(app, base_url=BASE, headers={"Origin": BASE})
    assert anonymous.get(SECRETS).status_code == 401
    assert anonymous.post(SECRETS, json={"code": "123456", "save": {"CAL_URL": "x" * 10}}).status_code == 401
    no_csrf = TestClient(app, base_url=BASE, headers={"Origin": BASE}, cookies=owner.cookies)
    assert no_csrf.post(SECRETS, json={"code": "123456", "save": {"CAL_URL": "x" * 10}}).status_code == 403
    foreign = owner.post(SECRETS, json={"code": "123456", "save": {"CAL_URL": "x" * 10}}, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403
    agent = bearer(app, mint()["token"])
    assert agent.get(f"{API}/secrets").status_code == 404 and agent.post(f"{API}/secrets", json={}).status_code == 404
    assert names(owner) == []


@pytest.mark.parametrize("body, says", [
    ({"save": {"cal_url": "a-value-pasted-here"}}, "capital letters"),
    ({"save": {"https://cal.example/feed?token=abc123": "x" * 10}}, "capital letters"),
    ({"save": {"LOAM_TOTP_KEY": "x" * 10}}, "loam's own setting"),
    ({"save": {"CAL_URL": "abc12"}}, "too short"),
    ({"save": {"CAL_URL": "abc\ud800defgh"}}, "isn't text loam can keep"),  # a lone surrogate: JSON, but no text
    ({"save": {"CAL_URL": "y" * 8193}}, "longer than loam takes"),
    ({}, "Nothing to save"),
    ({"save": {f"N{i}": "x" * 10 for i in range(21)}}, "At most 20"),
    ({"save": {"CAL_URL": "x" * 10}, "remove": ["CAL_URL"]}, "saved and removed"),
])
def test_a_request_loam_wont_take_is_refused_in_plain_words_and_leaves_the_code(owner, clock, body, says):
    code = clock.code(owner.totp_secret)
    r = change(owner, clock, code, **body)
    assert r.status_code == 422 and says in r.json()["error"]["message"]
    assert "a-value-pasted-here" not in r.text and "token=abc123" not in r.text and "abc12" not in r.text
    assert secrets._known == set()  # a refused request never grows the scrub set
    assert change(owner, clock, code, save={"CAL_URL": "https://cal.example/feed?token=abc123"}).status_code == 200  # still usable


def test_a_wrong_or_used_code_is_refused_and_counted_and_the_lockout_asks_nothing_of_infisical(app, settings, owner, clock, conn):
    fake = FakeInfisical({})
    infisical(app, settings, fake)
    code = clock.code(owner.totp_secret)
    r = change(owner, clock, wrong(code), save={"CAL_URL": "https://cal.example/feed?token=abc123"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_code" and secrets._known == set()
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 1
    assert change(owner, clock, code, save={"CAL_URL": "https://cal.example/feed?token=abc123"}).status_code == 200
    replay = change(owner, clock, code, save={"CAL_URL": "https://cal.example/feed?token=def456"})
    assert replay.status_code == 400 and "https://cal.example/feed?token=def456" not in secrets._known  # no replay
    for _ in range(auth.IP_LOCK_AFTER):
        with conn:
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)",
                         (auth._iso(clock.now),))
    reads = len(fake.reads)
    clock.next_step()
    locked = change(owner, clock, save={"OTHER_URL": "https://cal.example/feed?token=ghi789"})
    assert locked.status_code == 429 and len(fake.reads) == reads and names(owner) == ["CAL_URL"]


def test_a_name_set_on_the_computer_loam_runs_on_is_refused_and_infisical_down_saves_nothing(app, settings, owner, clock, conn, monkeypatch):
    monkeypatch.setenv("IN_ENV", "a-value-in-the-env")
    code = clock.code(owner.totp_secret)
    r = change(owner, clock, code, save={"IN_ENV": "a-value-from-the-browser"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "secret_elsewhere" and "the environment" in r.text
    infisical(app, settings, FakeInfisical({"IN_INF": "a-value-in-infisical"}))
    r = change(owner, clock, code, save={"IN_INF": "a-value-from-the-browser"})
    assert r.status_code == 409 and "Infisical" in r.text
    infisical(app, settings, FakeInfisical({}, down=True))
    assert change(owner, clock, code, save={"MINE": "a-value-from-the-browser"}).status_code == 503
    assert change(owner, clock, code, remove=["NEVER_SAVED"]).status_code == 404
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM secret_log").fetchone()[0] == 0 and secrets._known == set()
    infisical(app, settings, FakeInfisical({}))
    assert change(owner, clock, code, save={"MINE": "a-value-from-the-browser"}).status_code == 200  # the code was left


def test_one_code_saves_replaces_and_removes_each_audited_by_name(owner, clock, conn, caplog):
    with caplog.at_level(logging.WARNING, logger="loam"):
        r = change(owner, clock, save={"DAV_USER": "owner@example.org", "DAV_PASSWORD": "first-password-1"})
    assert r.status_code == 200 and [s["name"] for s in r.json()["secrets"]] == ["DAV_PASSWORD", "DAV_USER"]
    shown = r.json()["secrets"][0]
    assert set(shown) == {"name", "saved_at", "readable", "overridden", "used_by"} and shown["readable"] and not shown["overridden"]
    assert "first-password-1" not in r.text and "first-password-1" not in owner.get(SECRETS).text
    first = conn.execute("SELECT id FROM stored_secret WHERE name = 'DAV_PASSWORD'").fetchone()[0]

    clock.next_step()
    assert change(owner, clock, save={"DAV_PASSWORD": "second-password-2"}).status_code == 200
    assert conn.execute("SELECT id FROM stored_secret WHERE name = 'DAV_PASSWORD'").fetchone()[0] == first  # replaced in place
    clock.next_step()
    assert change(owner, clock, remove=["DAV_PASSWORD"]).status_code == 200
    clock.next_step()
    assert change(owner, clock, save={"DAV_PASSWORD": "third-password-3"}).status_code == 200
    assert conn.execute("SELECT id FROM stored_secret WHERE name = 'DAV_PASSWORD'").fetchone()[0] > first  # never reused

    session = owner.get("/ui/api/sessions").json()[0]["id"]
    log = [tuple(r) for r in conn.execute("SELECT name, action, ip, session FROM secret_log ORDER BY id")]
    assert log == [("DAV_USER", "saved", "testclient", session), ("DAV_PASSWORD", "saved", "testclient", session),
                   ("DAV_PASSWORD", "replaced", "testclient", session), ("DAV_PASSWORD", "removed", "testclient", session),
                   ("DAV_PASSWORD", "saved", "testclient", session)]
    assert "Secret DAV_USER saved in loam's store (ip=testclient)" in caplog.text and "password-" not in caplog.text


def test_claudes_token_is_never_saved_here_but_one_saved_before_still_runs_and_can_be_removed(app, owner, clock, conn, monkeypatch):
    """#71: no field in loam takes the Claude subscription's token; the owner adds it on the host."""
    monkeypatch.delenv(CLAUDE, raising=False)
    token = "sk-ant-oat01-FAKE-test-only-not-a-real-token-Q7"
    code = clock.code(owner.totp_secret)
    for body in ({CLAUDE: token}, {"CAL_URL": "https://cal.example/feed?token=abc123", CLAUDE: token}):
        r = change(owner, clock, code, save=body)
        assert r.status_code == 422 and token not in r.text
        assert all(w in r.json()["error"]["message"] for w in ("Settings → Agents → Providers → Claude", "install.sh --agents", "scripts/claude-token.sh"))
    assert names(owner) == [] and secrets._known == set()

    store = app.state.integrations.secrets
    secrets.write(conn, store.stored, {CLAUDE: token}, [], None, None)  # saved here before #71
    keys = bundle.Keys(store, conn, app.state.settings)
    assert bundle.subscription("claude-code", keys, datetime.now(UTC)) == {CLAUDE: token}  # a run still gets it
    assert change(owner, clock, code, save={CLAUDE: token + "-new"}).status_code == 422  # nor replaced
    assert change(owner, clock, code, remove=[CLAUDE]).status_code == 200 and names(owner) == []
    assert [tuple(r) for r in conn.execute("SELECT name, action FROM secret_log")] == [(CLAUDE, "saved"), (CLAUDE, "removed")]


@pytest.mark.parametrize("module", ["loam.tokens", "loam.integrations.api", "loam.secrets_api", "loam.bundle"])
def test_each_module_on_the_secrets_path_imports_first_in_a_fresh_interpreter(module):
    """No import cycle through secrets_api: conftest imports loam.app first, which would hide one from every other test."""
    done = subprocess.run([sys.executable, "-c", f"import {module}"], cwd=Path(__file__).parent.parent, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_list_says_what_uses_a_name_and_what_the_environment_overrides(owner, clock, monkeypatch):
    made = owner.post(INT, json={"code": owner.code(), "kind": "ics", "name": "Work calendar", "secret_refs": {"url": "CAL_URL"}})
    assert made.status_code == 201, made.text
    clock.next_step()  # the code above used this one
    assert change(owner, clock, save={"CAL_URL": "https://cal.example/feed?token=abc123"}).status_code == 200
    monkeypatch.setenv("CAL_URL", "https://cal.example/feed?token=from-env")
    [shown] = owner.get(SECRETS).json()["secrets"]
    assert shown["used_by"] == [{"id": made.json()["id"], "name": "Work calendar"}] and shown["overridden"] is True


def accepted_then(monkeypatch, settings, meanwhile):
    """`fresh_code` as it is, then `meanwhile(step)` on another connection: what a concurrent request does between the
    code's check and the write."""
    check = auth.fresh_code

    def racing(conn, request, code, what):
        step = check(conn, request, code, what)
        with closing(db.connect(settings.db_path)) as other, other:
            meanwhile(other, step)
        return step
    monkeypatch.setattr(auth, "fresh_code", racing)


def test_a_code_another_request_claimed_meanwhile_changes_nothing(owner, clock, conn, settings, monkeypatch):
    accepted_then(monkeypatch, settings, lambda other, step: other.execute("UPDATE owner SET totp_last_counter = ?", (step,)))
    r = change(owner, clock, save={"CAL_URL": "https://cal.example/feed?token=abc123"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_code"
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM secret_log").fetchone()[0] == 0 and secrets._known == set()


def test_a_secret_removed_meanwhile_is_404_and_leaves_the_code(owner, clock, conn, settings, monkeypatch):
    assert change(owner, clock, save={"CAL_URL": "https://cal.example/feed?token=abc123"}).status_code == 200
    clock.next_step()
    last = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    accepted_then(monkeypatch, settings, lambda other, step: other.execute("DELETE FROM stored_secret WHERE name = 'CAL_URL'"))
    r = change(owner, clock, remove=["CAL_URL"])
    assert r.status_code == 404 and "CAL_URL isn't saved in loam" in r.text
    assert conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0] == last
    assert [r[0] for r in conn.execute("SELECT action FROM secret_log")] == ["saved"]


def test_a_write_that_fails_after_the_code_was_accepted_leaves_the_code_usable(owner, clock, conn, monkeypatch):
    code = clock.code(owner.totp_secret)
    last = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]

    def broken(*args):
        raise RuntimeError("the disk is full")
    monkeypatch.setattr(secrets, "_audit", broken)
    with pytest.raises(RuntimeError):
        change(owner, clock, code, save={"CAL_URL": "https://cal.example/feed?token=abc123"})
    assert conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0] == last
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    monkeypatch.undo()
    assert change(owner, clock, code, save={"CAL_URL": "https://cal.example/feed?token=abc123"}).status_code == 200


def test_no_value_is_ever_shown_logged_kept_in_clear_or_handed_out(app, settings, owner, clock, conn, orchestrator, monkeypatch, tmp_path):  # noqa: F811
    """The sweep (ADR 0061): a random value, saved, replaced, refused every way, used by a CalDAV account's Test, Discover
    and sync, and carried by a traceback, is nowhere it shouldn't be: not in an answer, a log line, the sync log, the
    database's files, a backup, an export or an agent's bundle."""
    canary = random.token_urlsafe(30)
    forms = [canary, quote(canary, safe=""), base64.b64encode(f"{CALDAV_USER}:{canary}".encode()).decode(),
             base64.b64encode(canary.encode()).decode()]
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(handler.format(record))
    handler.setFormatter(logging.Formatter("%(name)s %(message)s"))
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [*root.handlers, handler])
    monkeypatch.setattr(root, "level", logging.DEBUG)
    secrets.install_redaction()  # as at a start: on the handlers there are
    answers = []

    def call(r):
        answers.append(r.text + json.dumps(dict(r.headers)))
        return r

    monkeypatch.setenv("IN_ENV", "a-value-in-the-env")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    code = clock.code(owner.totp_secret)
    for body, status in (({"save": {"DAV_PASSWORD": canary * 300}}, 422), ({"save": {"DAV_PASSWORD": canary}, "remove": ["NOPE"]}, 404),
                         ({"save": {"IN_ENV": canary}}, 409), ({"save": {"CLAUDE_CODE_OAUTH_TOKEN": canary}}, 422)):
        assert call(change(owner, clock, code, **body)).status_code == status
    assert call(change(owner, clock, wrong(code), save={"DAV_PASSWORD": canary})).status_code == 400
    assert call(change(owner, clock, code, save={"DAV_USER": CALDAV_USER, "DAV_PASSWORD": "a-first-value-1"})).status_code == 200
    clock.next_step()
    subscription = "sk-ant-oat01-" + "s" * 40
    saved = change(owner, clock, save={"DAV_PASSWORD": canary})
    assert call(saved).status_code == 200 and secrets.scrub(f"x {canary} y") == "x [redacted] y"
    secrets.write(conn, app.state.integrations.secrets.stored, {"CLAUDE_CODE_OAUTH_TOKEN": subscription}, [], None, None)  # saved before #71
    call(owner.get(SECRETS))

    remote = CalDavRemote(monkeypatch)
    app.state.integrations.transport = remote.transport
    made = call(owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Work", "secret_refs": {"username": "DAV_USER", "password": "DAV_PASSWORD"}}))
    iid = made.json()["id"]
    assert call(owner.post(f"{INT}/{iid}/test")).json()["ok"] is True
    assert call(owner.post(f"{INT}/{iid}/discover")).status_code == 200
    assert call(owner.patch(f"{INT}/{iid}", json={"enabled": True})).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    sync(app, iid)
    call(owner.get(f"{INT}/{iid}"))
    assert remote.calls > 0

    for name in ("loam.somewhere", "uvicorn.error"):
        try:
            raise RuntimeError(f"it held {canary}")
        except RuntimeError:
            logging.getLogger(name).exception("Exception in ASGI application")

    assistant = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read", "write"]}).json()
    run = start(orchestrator, assistant["id"])
    got = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert got.status_code == 200 and got.json()["secrets"] == {"CLAUDE_CODE_OAUTH_TOKEN": subscription}  # loam's store, as today's
    answers.append(got.text)

    backup = cli.backup(conn, str(tmp_path / "backup.db"))
    files = {path: Path(path).read_bytes() for path in (settings.db_path, settings.db_path + "-wal", str(backup)) if Path(path).exists()}
    places = {"answers": "\n".join(answers), "log": "\n".join(lines),
              "sync log": str([tuple(r) for r in conn.execute("SELECT * FROM integration_log")]),
              "export": json.dumps(cli.export(conn))}
    assert "Traceback" in places["log"] and "Exception in ASGI application" in places["log"]
    for form in forms:
        for where, text in places.items():
            assert form not in text, where
        for path, data in files.items():
            assert form.encode() not in data, path
