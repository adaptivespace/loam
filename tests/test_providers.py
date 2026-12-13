"""Settings → Agents → Providers (ADR 0071): each provider's state, read without a network call; ChatGPT signed in from
the browser (a start gated by the fresh 6-digit code, polls throttled to OpenAI's interval, the sign-in bound to the
session that started it, the login saved and audited, never a value answered or logged); Check now; signing out; and
Claude's token, which no route here takes."""

import base64
import dataclasses
import json
import logging
import secrets as random
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from conftest import BASE, PASSWORD, PUBLIC_URL, TIMEZONE, cleared
from fake_openai import Codex, OpenAI
from test_destination_gate import error
from test_mcp import bearer
from test_opencode import a_login
from test_secrets import FakeInfisical
from test_secrets_api import infisical
from loam import auth, chatgpt, cli, db, providers, secrets
from loam.config import Settings

UI = "/ui/api"
PROVIDERS = f"{UI}/providers"
SIGN_IN = f"{PROVIDERS}/chatgpt/sign-in"
POLL = f"{SIGN_IN}/poll"
CLAUDE = secrets.CLAUDE_TOKEN
FAKE_CLAUDE = "sk-ant-oat01-FAKE-test-only-not-a-real-token-P4"  # the shape claude setup-token prints; no real token is this


@pytest.fixture
def settings(tmp_path):
    """As conftest's, with an agent runner that has Claude Code and OpenCode (ADR 0045)."""
    return Settings(db_path=str(tmp_path / "loam.db"), totp_key=Fernet.generate_key().decode(), scheduler=False,
                    env_timezone=TIMEZONE, public_url=PUBLIC_URL, runner_runtimes=frozenset({"claude-code", "opencode"}))


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(CLAUDE, raising=False)  # whatever the shell running the tests has
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})
    monkeypatch.setattr(providers, "_pending", {})


class Clock:
    """The integrations' clock, which the sign-in's expiry and its polls' pace read."""

    def __init__(self):
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now

    def on(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(app):
    c = Clock()
    app.state.integrations.clock = c
    return c


@pytest.fixture
def openai(app):
    """auth.openai.com and chatgpt.com, as loam reaches them (the integrations' transport, as e2e's server sets it)."""
    fake = Codex()
    app.state.integrations.transport = fake.transport
    return fake


def card(owner, kind: str) -> dict:
    r = owner.get(PROVIDERS)
    assert r.status_code == 200, r.text
    return next(p for p in r.json()["providers"] if p["kind"] == kind)


def deviceauth(fake: OpenAI) -> int:
    """How many times loam asked OpenAI whether the code was entered."""
    return sum(path == "/api/accounts/deviceauth/token" for path, _ in fake.calls)


def audits(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT name, action, ip, length(session) FROM secret_log ORDER BY id")]


def second_session(app, owner) -> TestClient:
    """Another browser, logged in as the owner: a session of its own."""
    c = TestClient(app, base_url=BASE, headers={"Origin": BASE})
    r = c.post(f"{UI}/auth/login", json={"username": "owner", "password": PASSWORD, "code": owner.code()})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return c


def signed_in(owner, clock, openai) -> None:
    """A sign-in started with a fresh code, the code entered at OpenAI, and polled until loam has saved the login."""
    openai.pending = 0
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    clock.on(1)
    assert owner.post(POLL).json() == {"state": "connected"}


# --- the cards -------------------------------------------------------------------------------------------------------


def test_each_provider_has_a_card_saying_its_state_and_rules_with_no_network_call(owner, app, conn, openai, monkeypatch):
    got = owner.get(PROVIDERS).json()["providers"]
    assert [(p["kind"], p["label"], p["state"], p["runtimes"], p["egress"], p["add"]) for p in got] == [
        ("chatgpt", "ChatGPT", "not_connected", ["opencode", "codex"], "chatgpt.com", "device_code"),
        ("claude", "Claude", "not_connected", ["claude-code"], "api.anthropic.com", "host")]
    assert all(p["runnable"] is True and p["not_built"] is None and p["used_by"] == [] for p in got)
    assistant = owner.post(f"{UI}/agents", json=cleared(owner, {"name": "assistant", "scopes": ["read", "write"], "runtime": "opencode",
                                                                "model": "gpt-6-luna", "builtin_tools": ["bash"]}))
    assert assistant.status_code == 201, assistant.text
    assert card(owner, "chatgpt")["used_by"] == [{"id": assistant.json()["id"], "name": "assistant", "shell": True}]
    store = app.state.integrations.secrets  # a runner without OpenCode or Codex: said, with the command that adds one
    app.state.integrations.secrets = secrets.SecretStore(dataclasses.replace(store.settings, runner_runtimes=frozenset({"claude-code"})))
    chatgpt_card = card(owner, "chatgpt")
    assert chatgpt_card["runnable"] is False
    assert chatgpt_card["not_built"].endswith("scripts/runner-setup.sh --runtimes claude-code,opencode on loam's host")
    assert openai.calls == [] and openai.asked == []


def test_claudes_token_is_said_where_a_run_finds_it_with_about_when_it_expires_never_its_value(owner, app, conn, clock, monkeypatch):
    store = app.state.integrations.secrets
    with db.write(conn):  # kept by loam, as Settings → Secrets kept it before #73 (and as a backup brings it back)
        secrets.write(conn, store.stored, {CLAUDE: FAKE_CLAUDE}, [], None, None)
    saved_at = conn.execute("SELECT saved_at FROM stored_secret").fetchone()[0]
    r = owner.get(PROVIDERS)
    claude = next(p for p in r.json()["providers"] if p["kind"] == "claude")
    expires = datetime.fromisoformat(saved_at) + timedelta(days=365)
    assert (claude["state"], claude["where"], claude["saved_at"]) == ("connected", "loam", saved_at) and FAKE_CLAUDE not in r.text
    assert datetime.fromisoformat(claude["expires_around"]) == expires
    clock.now = expires - timedelta(days=29)  # a month before: the card says make a new one
    assert card(owner, "claude")["state"] == "expiring"
    clock.now = expires  # past it: likely expired, not "expiring" around a date gone by
    assert card(owner, "claude")["state"] == "expired"
    monkeypatch.setenv(CLAUDE, "sk-ant-oat01-FAKE-test-only-in-the-environment")  # .env wins over loam's store
    claude = card(owner, "claude")
    assert (claude["state"], claude["where"], claude["saved_at"], claude["expires_around"]) == ("elsewhere", "elsewhere", None, None)
    monkeypatch.delenv(CLAUDE)
    app.state.integrations.secrets = secrets.SecretStore(store.settings, stored=secrets.Stored(store.settings.db_path, Fernet.generate_key().decode()))
    assert card(owner, "claude")["state"] == "unreadable"  # LOAM_TOTP_KEY replaced since


def test_infisical_out_of_reach_leaves_every_other_card_and_isnt_asked_without_claude_code(owner, app, settings, clock, openai):
    """Revoking a ChatGPT login never waits on Infisical: only Claude's card says it can't be checked now."""
    signed_in(owner, clock, openai)
    down = FakeInfisical({CLAUDE: FAKE_CLAUDE}, down=True)
    infisical(app, settings, down)
    r = owner.get(PROVIDERS)
    assert r.status_code == 200, r.text
    cards = {c["kind"]: c for c in r.json()["providers"]}
    assert cards["chatgpt"]["state"] == "connected"
    assert (cards["claude"]["state"], cards["claude"]["message"]) == (
        "unavailable", "loam can’t reach Infisical to see whether it has your Claude token. Try again later.")
    assert owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": owner.code()}).status_code == 204
    without = FakeInfisical({CLAUDE: FAKE_CLAUDE}, down=True)  # a runner without Claude Code: Infisical isn't asked at all
    infisical(app, dataclasses.replace(settings, runner_runtimes=frozenset({"opencode"})), without)
    assert card(owner, "claude")["state"] == "not_connected" and without.logins == 0 and without.reads == []
    infisical(app, settings, FakeInfisical({CLAUDE: FAKE_CLAUDE}))
    assert card(owner, "claude")["state"] == "elsewhere"


def test_no_route_takes_claudes_token_and_check_now_asks_anthropic_nothing(owner):
    """Anthropic's terms (ADR 0062, 0071): the page guides the host's command; loam never takes or tries the token."""
    for method, path in (("POST", f"{PROVIDERS}/claude"), ("POST", f"{PROVIDERS}/claude/connect"), ("PUT", f"{PROVIDERS}/claude"),
                         ("POST", f"{PROVIDERS}/claude/sign-in")):
        assert owner.request(method, path, json={"token": FAKE_CLAUDE, "code": owner.code()}).status_code in (404, 405)
    assert error(owner.post(f"{PROVIDERS}/claude/test")) == (409, "not_testable")
    assert error(owner.post(f"{PROVIDERS}/openrouter/test")) == (404, "not_found")


def test_only_the_owners_session_reaches_them(app, owner, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    for method, path in (("GET", "/api/v1/providers"), ("POST", "/api/v1/providers/chatgpt/sign-in"), ("POST", "/api/v1/providers/chatgpt/test")):
        assert agent.request(method, path, json={}).status_code == 404
    assert owner.post(f"{UI}/auth/logout").status_code == 204
    assert owner.get(PROVIDERS).status_code == 401 and owner.post(POLL).status_code in (401, 403)


# --- ChatGPT, signed in from the browser -----------------------------------------------------------------------------


def test_a_sign_in_starts_with_the_code_waits_and_connects_audited(owner, app, conn, clock, openai, caplog):
    first = owner.post(SIGN_IN, json={})  # the page sends it without a code first: the server says why it needs one
    assert error(first) == (400, "code_required") and "whose account your agents’ work goes to" in first.json()["error"]["message"]
    assert openai.calls == []  # nothing asked of OpenAI before the code
    r = owner.post(SIGN_IN, json={"code": owner.code()})
    assert r.status_code == 201, r.text
    shown = r.json()
    assert (shown["user_code"], shown["verify_url"], shown["poll_after_s"]) == ("ABCD-1234", "https://auth.openai.com/codex/device", 1)
    assert abs(datetime.fromisoformat(shown["expires_at"]) - (clock.now + timedelta(minutes=15))) < timedelta(milliseconds=1)
    assert owner.get(SIGN_IN).json() == {"pending": shown}  # a reload resumes it
    assert owner.post(POLL).json() == {"state": "waiting", "poll_after_s": 1} and deviceauth(openai) == 0  # too soon: OpenAI isn't asked
    clock.on(1)
    assert owner.post(POLL).json() == {"state": "waiting", "poll_after_s": 1} and deviceauth(openai) == 1  # not entered yet
    assert card(owner, "chatgpt")["state"] == "not_connected" and audits(conn) == []
    clock.on(1)
    with caplog.at_level(logging.WARNING, logger="loam"):
        assert owner.post(POLL).json() == {"state": "connected"}
    assert audits(conn) == [("chatgpt_login", "saved", "testclient", 16)]
    assert "Secret chatgpt_login saved in loam's store (ip=testclient)" in caplog.text
    chatgpt_card = card(owner, "chatgpt")
    assert (chatgpt_card["state"], chatgpt_card["where"]) == ("connected", "loam") and chatgpt_card["saved_at"]
    assert error(owner.post(POLL)) == (404, "not_found") and owner.get(SIGN_IN).json() == {"pending": None}  # done with


def test_the_old_login_stays_until_the_new_one_is_saved_and_signing_in_again_replaces_it(owner, conn, clock, openai):
    signed_in(owner, clock, openai)
    before = conn.execute("SELECT value_enc FROM held_secret").fetchone()[0]
    openai.pending = 3
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    clock.on(1)
    assert owner.post(POLL).json()["state"] == "waiting"
    assert conn.execute("SELECT value_enc FROM held_secret").fetchone()[0] == before and card(owner, "chatgpt")["state"] == "connected"
    assert owner.delete(SIGN_IN).status_code == 204  # cancelled: nothing changed
    assert conn.execute("SELECT value_enc FROM held_secret").fetchone()[0] == before and error(owner.post(POLL)) == (404, "not_found")
    signed_in(owner, clock, openai)
    assert [a[1] for a in audits(conn)] == ["saved", "replaced"]


def test_polls_ask_openai_at_most_once_per_its_interval(owner, clock, openai):
    openai.pending = 100
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    for _ in range(5):
        assert owner.post(POLL).json()["state"] == "waiting"
    assert deviceauth(openai) == 0
    clock.on(1)
    for _ in range(5):
        assert owner.post(POLL).json()["state"] == "waiting"
    clock.on(0.5)
    assert owner.post(POLL).json() == {"state": "waiting", "poll_after_s": 1}
    assert deviceauth(openai) == 1
    clock.on(0.5)
    owner.post(POLL)
    assert deviceauth(openai) == 2


def test_a_code_not_entered_in_15_minutes_runs_out_and_nothing_changes(owner, conn, clock, openai):
    openai.pending = 10_000
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    clock.on(15 * 60)
    asked = deviceauth(openai)
    assert owner.get(SIGN_IN).json() == {"pending": None}
    assert owner.post(POLL).json() == {"state": "expired", "message": "The code ran out after 15 minutes. Nothing changed."}
    assert deviceauth(openai) == asked and error(owner.post(POLL)) == (404, "not_found")
    assert conn.execute("SELECT count(*) FROM held_secret").fetchone()[0] == 0 and audits(conn) == []


def test_openai_refusing_to_start_says_the_setting_to_turn_on_and_leaves_the_code(owner, conn, clock, openai):
    openai.refuse_start = True
    code = owner.code()
    r = owner.post(SIGN_IN, json={"code": code})
    assert error(r) == (502, "provider_refused")
    assert r.json()["error"]["message"] == ("OpenAI didn’t start the sign-in. In ChatGPT → Settings → Security, turn on device code"
                                            " sign-in for Codex, then try again. Nothing changed.")
    assert owner.get(SIGN_IN).json() == {"pending": None}
    openai.refuse_start = False
    assert owner.post(SIGN_IN, json={"code": code}).status_code == 201  # the code wasn't used up
    assert error(owner.post(SIGN_IN, json={"code": code})) == (400, "invalid_code")  # and now it is


def test_openai_ending_the_sign_in_says_so_and_saves_nothing(owner, app, conn, clock, openai):
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    clock.on(1)
    app.state.integrations.transport = httpx.MockTransport(lambda r: httpx.Response(400))  # declined at OpenAI
    assert owner.post(POLL).json() == {"state": "failed", "message": "OpenAI ended the sign-in without connecting loam. Nothing changed: start again."}
    assert conn.execute("SELECT count(*) FROM held_secret").fetchone()[0] == 0 and error(owner.post(POLL)) == (404, "not_found")


def test_two_polls_at_once_make_one_call_to_openai_and_the_other_waits(owner, app, clock, openai):
    """Two tabs of one session: while one poll asks OpenAI, the other answers `waiting` and asks nothing."""
    openai.pending = 0
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    clock.on(1)
    asking, release = threading.Event(), threading.Event()

    def slow(request):
        if request.url.path.endswith("/deviceauth/token"):
            asking.set()
            release.wait(10)
        return openai.handle(request)

    app.state.integrations.transport = httpx.MockTransport(slow)
    first = []
    tab = threading.Thread(target=lambda: first.append(owner.post(POLL).json()))
    tab.start()
    assert asking.wait(10)
    clock.on(5)  # past the interval: only the poll in flight holds the second back
    assert owner.post(POLL).json()["state"] == "waiting"
    release.set()
    tab.join(10)
    assert first == [{"state": "connected"}] and deviceauth(openai) == 1


def test_a_sign_in_is_its_sessions_alone(app, owner, clock, openai):
    """A sign-in waiting for its code redeems into loam's login: no other session can see, poll or cancel it."""
    other = second_session(app, owner)
    openai.pending = 0
    assert owner.post(SIGN_IN, json={"code": owner.code()}).status_code == 201
    clock.on(1)
    assert other.get(SIGN_IN).json() == {"pending": None}
    assert error(other.post(POLL)) == (404, "not_found") and deviceauth(openai) == 0
    assert other.delete(SIGN_IN).status_code == 204
    assert owner.post(POLL).json() == {"state": "connected"}


def test_openai_out_of_reach_or_unreadable_on_start_says_so_and_leaves_the_code(owner, app, conn, clock, openai):
    code = owner.code()

    def unreachable(request):
        raise httpx.ConnectError("no route to auth.openai.com")

    app.state.integrations.transport = httpx.MockTransport(unreachable)
    r = owner.post(SIGN_IN, json={"code": code})
    assert error(r) == (503, "provider_unavailable") and "couldn’t reach OpenAI" in r.json()["error"]["message"]
    app.state.integrations.transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"user_code": "<b>hi</b>"}))
    r = owner.post(SIGN_IN, json={"code": code})
    assert error(r) == (502, "provider_unreadable") and "device code sign-in" not in r.json()["error"]["message"]
    app.state.integrations.transport = openai.transport
    assert owner.post(SIGN_IN, json={"code": code}).status_code == 201  # neither used the code up


def test_the_gate_checks_the_body_then_the_lockout_then_the_code(owner, conn, clock, openai):
    assert owner.post(SIGN_IN, json={"code": "1" * 17}).status_code == 422
    code = owner.code()
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    assert error(owner.post(SIGN_IN, json={"code": wrong})) == (400, "invalid_code")
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 1  # counted, as at a login
    for _ in range(auth.IP_LOCK_AFTER):
        with conn:
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)", (auth._iso(auth._now()),))
    assert owner.post(SIGN_IN, json={"code": "1" * 17}).status_code == 422  # the body first, even locked
    assert error(owner.post(SIGN_IN, json={})) == (429, "locked")
    assert error(owner.post(SIGN_IN, json={"code": code})) == (429, "locked")
    assert openai.calls == []


def test_the_terminals_sign_in_is_audited_too(settings, conn, openai):
    openai.pending = 0
    chatgpt.login(conn, auth.fernet(settings), lambda line: None, openai.transport, sleep=lambda s: None)
    assert audits(conn) == [("chatgpt_login", "saved", None, None)]


# --- Check now, a refused refresh, signing out -----------------------------------------------------------------------


def test_check_now_asks_the_account_and_a_refused_refresh_reads_as_needs_sign_in(owner, settings, conn, clock, openai):
    assert error(owner.post(f"{PROVIDERS}/chatgpt/test")) == (409, "subscription_missing")
    signed_in(owner, clock, openai)
    assert owner.post(f"{PROVIDERS}/chatgpt/test").json() == {"ok": True, "detail": "Works: your account offers 3 models in Codex."}
    chatgpt._save(conn, auth.fernet(settings), a_login(expires_in=timedelta(0)) | {"refreshed_at": (clock.now - timedelta(days=1)).isoformat()})
    openai.valid = set()  # signed out at OpenAI, or the login used elsewhere: the refresh is refused
    r = owner.post(f"{PROVIDERS}/chatgpt/test")
    assert error(r) == (409, "subscription_expired") and r.json()["error"]["message"] == "OpenAI no longer accepts loam’s login: sign in again."
    asked = len(openai.calls)
    assert card(owner, "chatgpt")["state"] == "needs_sign_in" and len(openai.calls) == asked  # read without asking OpenAI
    signed_in(owner, clock, openai)
    assert card(owner, "chatgpt")["state"] == "connected"
    openai.answer = httpx.Response(401, json={"detail": "token revoked"})  # Codex refuses a fresh access token
    assert error(owner.post(f"{PROVIDERS}/chatgpt/test")) == (409, "subscription_expired")
    assert card(owner, "chatgpt")["state"] == "needs_sign_in"  # the card agrees with Check now


def test_a_login_loams_key_cant_read_is_said_so(owner, settings, conn):
    chatgpt._save(conn, Fernet(Fernet.generate_key()), a_login())  # LOAM_TOTP_KEY replaced since
    assert card(owner, "chatgpt")["state"] == "unreadable"


def test_signing_out_takes_the_code_is_audited_and_allowed_while_agents_run_on_it(owner, conn, clock, openai):
    assert error(owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={})) == (404, "not_found")
    signed_in(owner, clock, openai)
    made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": "assistant", "scopes": ["read", "write"], "runtime": "opencode", "model": "gpt-6-luna"}))
    assert made.status_code == 201, made.text
    r = owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={})
    assert error(r) == (400, "code_required") and "stops the agents that run on it" in r.json()["error"]["message"]
    code = owner.code()
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    assert error(owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": wrong})) == (400, "invalid_code")
    assert conn.execute("SELECT count(*) FROM held_secret").fetchone()[0] == 1
    assert owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": code}).status_code == 204
    assert conn.execute("SELECT count(*) FROM held_secret").fetchone()[0] == 0 and card(owner, "chatgpt")["state"] == "not_connected"
    assert [a[:2] for a in audits(conn)] == [("chatgpt_login", "saved"), ("chatgpt_login", "removed")]
    assert error(owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": owner.code()})) == (404, "not_found")


def test_a_removal_that_finds_the_login_gone_in_its_write_leaves_the_code(owner, settings, conn, clock, openai, monkeypatch):
    signed_in(owner, clock, openai)
    with conn:
        conn.execute("DELETE FROM held_secret")  # signed out meanwhile, after the route looked
    held = chatgpt.held
    monkeypatch.setattr(chatgpt, "held", lambda conn: "2026-12-13T09:00:00+00:00")
    code, last = owner.code(), conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    assert error(owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": code})) == (404, "not_found")
    assert conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0] == last  # the claim rolled back with it
    assert [a[1] for a in audits(conn)] == ["saved"]
    monkeypatch.setattr(chatgpt, "held", held)  # not undo(): that would take auth's clock back from owner.code() too
    chatgpt._save(conn, auth.fernet(settings), a_login())
    assert owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": code}).status_code == 204


# --- the no-leak sweep (ADR 0061), over these routes -----------------------------------------------------------------


def test_no_login_token_or_sign_in_id_is_ever_answered_logged_or_kept_in_clear(owner, app, settings, conn, clock, openai, monkeypatch, tmp_path):
    """OpenAI's device_auth_id, code and verifier, and every access and refresh token, through each route here (the
    sign-in, a reload, polls, Check now, a refused refresh, signing out and in again) and a traceback that carries
    them: in no answer, log line, database file, backup or export. And Claude's token, kept by loam, in no answer."""
    openai.prefix = f"canary{random.token_hex(8)}-"
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(handler.format(record))
    handler.setFormatter(logging.Formatter("%(name)s %(message)s"))
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [*root.handlers, handler])
    monkeypatch.setattr(root, "level", logging.DEBUG)
    secrets.install_redaction()
    answers = []

    def call(r):
        answers.append(r.text + json.dumps(dict(r.headers)))
        return r

    with db.write(conn):
        secrets.write(conn, app.state.integrations.secrets.stored, {CLAUDE: FAKE_CLAUDE}, [], None, None)
    openai.pending = 1
    call(owner.post(SIGN_IN, json={}))
    call(owner.post(SIGN_IN, json={"code": owner.code()}))
    call(owner.get(SIGN_IN))
    for _ in range(3):
        call(owner.post(POLL))
        clock.on(1)
    call(owner.get(PROVIDERS))
    call(owner.post(f"{PROVIDERS}/chatgpt/test"))
    held = chatgpt._stored(conn, auth.fernet(settings))
    chatgpt._save(conn, auth.fernet(settings), held | {"expires": 0, "refreshed_at": (clock.now - timedelta(days=1)).isoformat()})
    openai.valid = set()
    call(owner.post(f"{PROVIDERS}/chatgpt/test"))  # refused: needs sign-in
    call(owner.get(PROVIDERS))
    call(owner.request("DELETE", f"{PROVIDERS}/chatgpt", json={"code": owner.code()}))
    openai.pending = 0
    call(owner.post(SIGN_IN, json={"code": owner.code()}))
    clock.on(1)
    call(owner.post(POLL))
    try:
        raise RuntimeError(f"it held {openai.prefix}refresh-3 and {openai.prefix}dev-1")
    except RuntimeError:
        logging.getLogger("loam.somewhere").exception("Exception in ASGI application")

    assert card(owner, "chatgpt")["state"] == "connected" and openai.n >= 3
    backup = cli.backup(conn, str(tmp_path / "backup.db"))
    files = {path: Path(path).read_bytes() for path in (settings.db_path, settings.db_path + "-wal", str(backup)) if Path(path).exists()}
    places = {"answers": "\n".join(answers), "log": "\n".join(lines), "export": json.dumps(cli.export(conn))}
    assert "ABCD-1234" in places["answers"]  # the code you type at OpenAI is shown: it's what the page is for
    assert "Traceback" in places["log"] and "Secret chatgpt_login" in places["log"]
    found = [f"{openai.prefix}{what}" for what in ("dev-1", "code-1", "verifier-1", *(f"access-{n}" for n in range(1, openai.n + 1)),
                                                    *(f"refresh-{n}" for n in range(1, openai.n + 1)))]
    for value in [*found, FAKE_CLAUDE]:
        for form in (value, base64.b64encode(value.encode()).decode()):
            for where, text in places.items():
                assert form not in text, (value, where)
            for path, data in files.items():
                assert form.encode() not in data, (value, path)
