import dataclasses
import hashlib
import logging
import re
import socket
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from conftest import BASE, PASSWORD, PUBLIC_URL, setup_token
from loam import auth, cli, db
from loam.app import create_app
from loam.config import SOURCE_URL, Settings
from loam.http import BUSY_MESSAGE

START, FINISH = "/ui/api/auth/setup/start", "/ui/api/auth/setup/finish"
LOGIN, LOGOUT, ME, SESSIONS = "/ui/api/auth/login", "/ui/api/auth/logout", "/ui/api/me", "/ui/api/sessions"


class Clock:
    def __init__(self):
        self.now = datetime.now(UTC)

    def advance(self, **delta):
        self.now += timedelta(**delta)

    def code(self, secret: str) -> str:
        return pyotp.TOTP(secret).at(self.now)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(auth, "_now", lambda: c.now)
    return c


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def session(clock, owner, conn):
    """`owner`, with the clock moved to the start of the first TOTP step setup did not use."""
    last = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    clock.now = max(clock.now, datetime.fromtimestamp((last + 1) * 30, UTC))
    return owner


@pytest.fixture
def new_client(app):
    def make(ip: str = "testclient") -> TestClient:
        return TestClient(app, base_url=BASE, headers={"Origin": BASE}, client=(ip, 50000))
    return make


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def login(c: TestClient, clock: Clock, secret: str, **override):
    body = {"username": "owner", "password": PASSWORD, "code": clock.code(secret)} | override
    r = c.post(LOGIN, json=body)
    if r.status_code == 200:
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r


def logout(c: TestClient) -> None:
    assert c.post(LOGOUT).status_code == 204


def error(r) -> dict:
    return r.json()["error"]


# --- Only /health, auth state, setup and login are public --------------------------------------------------

def test_health_and_auth_state_are_public(client):
    assert client.get("/health").json() == {"version": None}  # a build that didn't say its version
    assert client.get("/ui/api/auth/state").json() == {"setup_required": True}


@pytest.mark.parametrize("method,path", [
    ("GET", ME), ("GET", SESSIONS), ("DELETE", f"{SESSIONS}/0123456789abcdef"), ("POST", LOGOUT),
    ("GET", "/ui/api/goals"), ("POST", "/ui/api/goals"), ("PATCH", "/ui/api/goals/x"),
    ("GET", "/ui/api/no/such/route"), ("POST", "/ui/api/nope"), ("DELETE", "/ui/api/nope"),
])
def test_everything_else_is_401_without_a_session(owner, new_client, method, path):
    r = new_client().request(method, path)
    assert r.status_code == 401 and error(r)["code"] == "unauthenticated"


def test_forged_cookie_is_401(owner, new_client):
    anon = new_client()
    anon.cookies.set(auth.COOKIE, "forged", domain="testserver")
    assert anon.get(ME).status_code == 401


MALFORMED = {"content": b"{not json", "headers": {"Content-Type": "application/json"}}


def test_a_malformed_body_is_401_without_a_session_on_every_route(owner, new_client, app):
    # FastAPI validates a body before router dependencies run; the session gate must answer first.
    writes = sorted({(method, re.sub(r"{[^}]+}", "1", r.path)) for r in iter_route_contexts(app.routes)
                     if isinstance(r.original_route, APIRoute) and r.path.startswith("/ui/api/")
                     for method in r.original_route.methods & {"POST", "PATCH", "PUT"}} - auth.PUBLIC)
    assert len(writes) > 20, writes
    anon = new_client()
    for method, path in writes:
        r = anon.request(method, path, **MALFORMED)
        assert r.status_code == 401 and error(r)["code"] == "unauthenticated", (method, path, r.status_code)
        assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Frame-Options"] == "DENY"


def test_public_routes_stay_public_and_a_session_still_gets_422(owner, new_client):
    anon = new_client()
    assert anon.get("/ui/api/auth/state").json() == {"setup_required": False}
    for path in (START, FINISH, LOGIN):
        assert anon.post(path, **MALFORMED).status_code == 422, path
    for method, path in [("POST", "/ui/api/goals"), ("PATCH", "/ui/api/goals/1"), ("POST", "/ui/api/agents")]:
        r = owner.request(method, path, **MALFORMED)
        assert r.status_code == 422 and error(r)["code"] == "invalid", (method, path)


def test_origin_and_csrf_are_checked_before_the_body(owner):
    owner.headers["X-CSRF-Token"] = "wrong"
    r = owner.post("/ui/api/goals", **MALFORMED)
    assert r.status_code == 403 and error(r)["code"] == "csrf"
    owner.headers["Origin"] = "https://evil.example"  # checked before the CSRF token, as before
    r = owner.patch("/ui/api/goals/1", **MALFORMED)
    assert r.status_code == 403 and error(r)["code"] == "origin"


def test_a_request_that_slips_past_the_session_gate_is_still_refused(owner, app):
    # Behind a root_path the scope path is /loam/ui/api/…: the gate passes it, the router matches /ui/api/….
    async def under_root_path(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "root_path": "/loam", "path": "/loam" + scope["path"]}
        await app(scope, receive, send)
    headers = {"Origin": BASE, "X-CSRF-Token": owner.headers["X-CSRF-Token"]}
    c, direct = TestClient(under_root_path, base_url=BASE, headers=headers), TestClient(app, base_url=BASE, headers=headers)
    for each in (c, direct):
        each.cookies.update(owner.cookies)
    for method, path in [("GET", ME), ("GET", "/ui/api/goals?q=x"), ("GET", "/ui/api/agents"), ("POST", "/ui/api/goals")]:
        r = c.request(method, path, json={})
        assert r.status_code == 401, (method, path, r.status_code)
    assert direct.get(ME).status_code == 200  # the same cookie works through the gate


# --- Startup ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", [None, "not-a-fernet-key"])
def test_startup_fails_loudly_without_a_valid_totp_key(tmp_path, key):
    with pytest.raises(RuntimeError, match="docs/INSTALL.md"):
        create_app(Settings(db_path=str(tmp_path / "t.db"), totp_key=key))


def logged_link(caplog) -> str:
    """The token of the setup link the start logged."""
    return re.search(r"Setup link: \S+/setup#(\S+) ", caplog.text)[1]


def test_setup_link_is_logged_once_at_warning_and_only_its_hash_is_stored(settings, caplog):
    """The log keeps the start's link as a fallback to install.sh's. The database holds its sha256 only."""
    caplog.set_level(logging.INFO)
    app = create_app(settings)
    lines = [r for r in caplog.records if "setup" in r.getMessage().lower()]
    assert len(lines) == 1
    assert lines[0].name == "loam" and lines[0].levelno == logging.WARNING
    token = logged_link(caplog)
    assert len(token) >= 43  # 256 bits, urlsafe base64
    assert lines[0].getMessage() == f"Setup link: {PUBLIC_URL}/setup#{token} (works once, for 60 minutes)"
    with closing(db.connect(settings.db_path)) as conn:
        stored = conn.execute("SELECT * FROM setup_token").fetchall()
    assert [r["token_hash"] for r in stored] == [hashlib.sha256(token.encode()).hexdigest()]
    assert token not in str([tuple(r) for r in stored])
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as c:  # the logged link sets loam up
        assert c.post(START, json={"token": token, "username": "owner", "password": PASSWORD}).status_code == 200


def test_a_link_works_for_an_hour_and_a_fresh_one_or_a_restart_replaces_it(clock, client, app, settings):
    """A setup link expires, and `loam setup-link` (install.sh, scripts/setup-link.sh) or the next start replaces
    it. Expired and replaced are told apart, each saying how to get a fresh link."""
    body = lambda token: {"token": token, "username": "owner", "password": PASSWORD}  # noqa: E731
    token = setup_token(app)
    clock.advance(minutes=59)
    assert client.post(START, json=body(token)).status_code == 200
    clock.advance(minutes=1)
    r = client.post(START, json=body(token))
    assert r.status_code == 403 and error(r)["code"] == "expired_token"
    assert "expired" in error(r)["message"] and "install.sh" in error(r)["message"]
    assert client.post(FINISH, json={"token": token, "code": "123456"}).status_code == 403  # finishing needs it too

    old, new = token, setup_token(app)
    r = client.post(START, json=body(old))
    assert r.status_code == 403 and error(r)["code"] == "invalid_token" and "install.sh" in error(r)["message"]
    assert client.post(START, json=body(new)).status_code == 200
    create_app(settings)  # a restart
    assert client.post(START, json=body(new)).status_code == 403


def test_loam_setup_link_prints_a_working_link_until_the_account_exists(client, app, settings, capsys, monkeypatch):
    """The command install.sh and scripts/setup-link.sh run: a link at LOAM_PUBLIC_URL with a QR code for a phone,
    none for localhost (a phone's localhost is the phone). Once the account exists, it says to log in, and succeeds."""
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_TOTP_KEY", settings.totp_key)
    monkeypatch.setenv("LOAM_PUBLIC_URL", PUBLIC_URL)
    assert cli.main(["setup-link"]) == 0
    out = capsys.readouterr().out
    token = re.search(rf"^  {re.escape(PUBLIC_URL)}/setup#([A-Za-z0-9_-]{{43}})$", out, re.M)[1]
    assert "works once, for 60 minutes" in out and "scan this with your phone" in out and "\u2588" in out  # the QR code
    monkeypatch.setenv("LOAM_PUBLIC_URL", "http://localhost:8484")
    assert cli.main(["setup-link"]) == 0
    out = capsys.readouterr().out
    assert "  http://localhost:8484/setup#" in out and "phone" not in out and "\u2588" not in out
    assert client.post(START, json={"token": token, "username": "owner", "password": PASSWORD}).status_code == 403  # replaced
    before = out

    # An address on plain http to another computer: setup there would be refused, so no dead link and no QR code
    for address in ("http://192.168.1.20:8484", "http://loam.local"):
        monkeypatch.setenv("LOAM_PUBLIC_URL", address)
        assert cli.main(["setup-link"]) == 1
        printed = capsys.readouterr()
        assert printed.out == "" and "/setup#" not in printed.err
        assert f"loam sets up over https only, or at http://localhost on the computer it runs on, and LOAM_PUBLIC_URL is {address}" in printed.err
    out = before  # and the link before still works: nothing was replaced
    monkeypatch.setenv("LOAM_PUBLIC_URL", "http://localhost:8484")

    token = re.search(r"/setup#(\S+)", out)[1]
    start = client.post(START, json={"token": token, "username": "owner", "password": PASSWORD})
    secret = pyotp.parse_uri(start.json()["totp_uri"]).secret
    assert client.post(FINISH, json={"token": token, "code": pyotp.TOTP(secret).now()}).status_code == 200
    assert cli.main(["setup-link"]) == 0
    assert "account exists already, so there's no setup link: log in at http://localhost:8484" in capsys.readouterr().out
    with closing(db.connect(settings.db_path)) as conn:
        with pytest.raises(LookupError, match="account exists already"):
            auth.new_setup_token(conn)
        assert conn.execute("SELECT count(*) FROM setup_token").fetchone()[0] == 0


@pytest.mark.parametrize("origin, ok", [
    ("https://loam.example.org", True), ("http://localhost:8484", True), ("http://127.0.0.1:8484", True),
    ("http://[::1]:8484", True), ("http://192.168.1.20:8484", False), ("http://loam.local", False),
    ("http://localhost.example.org", False), ("ftp://localhost", False),
])
def test_setup_refuses_a_page_on_plain_http_but_on_this_machine(app, origin, ok):
    """Setup sends the password and the authenticator's secret, so the page must be on https, or on http to this
    computer. Origin is the page's own address, as the browser sets it; Host matches it, as a browser's would."""
    with TestClient(app, base_url=origin.replace("ftp:", "http:"), headers={"Origin": origin}) as c:  # its host
        r = c.post(START, json={"token": setup_token(app), "username": "owner", "password": PASSWORD})
        if ok:
            assert r.status_code == 200, r.text
        else:
            assert r.status_code == 403 and error(r)["code"] == "insecure_origin", r.text
            assert "https" in error(r)["message"] and "localhost" in error(r)["message"]
            assert c.post(FINISH, json={"token": "x", "code": "123456"}).json()["error"]["code"] == "insecure_origin"


# --- Setup --------------------------------------------------------------------------------------------------

def test_setup_needs_the_token(client, app):
    body = {"token": "guess", "username": "owner", "password": PASSWORD}
    r = client.post(START, json=body)
    assert r.status_code == 403 and error(r)["code"] == "invalid_token"
    assert client.post(FINISH, json={"token": "guess", "code": "123456"}).status_code == 403


def test_setup_validates_input_and_order(client, app):
    token = setup_token(app)
    assert client.post(FINISH, json={"token": token, "code": "123456"}).status_code == 409
    r = client.post(START, json={"token": token, "username": "owner", "password": "too short"})
    assert r.status_code == 422 and "password" in error(r)["message"]
    assert client.post(START, json={"token": token, "username": " ", "password": PASSWORD}).status_code == 422


def test_setup_happens_once_and_the_token_dies(client, app, settings, conn, caplog):
    token = setup_token(app)
    start = client.post(START, json={"token": token, "username": "owner", "password": PASSWORD}).json()
    assert start["totp_uri"].startswith("otpauth://totp/loam:owner?")
    assert start["qr"].startswith("data:image/svg+xml")
    secret = pyotp.parse_uri(start["totp_uri"]).secret

    r = client.post(FINISH, json={"token": token, "code": wrong(pyotp.TOTP(secret).now())})
    assert r.status_code == 400 and error(r)["code"] == "invalid_code"  # pending setup survives a typo
    r = client.post(FINISH, json={"token": token, "code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200 and r.json()["csrf_token"]

    assert conn.execute("SELECT count(*) FROM setup_token").fetchone()[0] == 0  # used up
    assert client.get("/ui/api/auth/state").json() == {"setup_required": False}
    again = client.post(START, json={"token": token, "username": "mallory", "password": PASSWORD})
    assert again.status_code == 409 and error(again)["code"] == "setup_done"
    caplog.set_level(logging.INFO)
    with conn:  # a token row left over (a `loam setup-link` racing the account, a database restored from before it)
        conn.execute("INSERT INTO setup_token (id, token_hash, expires_at) VALUES (1, 'x', '2999-01-01T00:00:00.000Z')")
    create_app(settings)  # a restart doesn't reopen setup, and clears what's left
    assert "Setup link" not in caplog.text and conn.execute("SELECT count(*) FROM setup_token").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM owner").fetchone()[0] == 1
    stored = conn.execute("SELECT totp_secret_enc FROM owner").fetchone()[0]
    assert secret not in stored and auth.fernet(settings).decrypt(stored.encode()).decode() == secret


def test_setup_creates_the_pinned_default_tags(owner, conn):
    rows = conn.execute("SELECT key, display, pinned, sort FROM tag ORDER BY sort").fetchall()
    assert [tuple(r) for r in rows] == [("work", "work", 1, 1), ("personal", "personal", 1, 2)]


# --- Login, TOTP, cookie ------------------------------------------------------------------------------------

def test_login_sets_a_hardened_cookie_and_stores_only_its_hash(clock, session, conn):
    logout(session)
    r = login(session, clock, session.totp_secret)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"]
    attrs = {a.strip().split("=")[0].lower(): a for a in cookie.split(";")[1:]}
    assert cookie.startswith(f"{auth.COOKIE}=")
    assert {"httponly", "secure", "samesite", "path"} <= attrs.keys() and "domain" not in attrs
    assert attrs["samesite"].strip().lower() == "samesite=strict" and attrs["path"].strip() == "Path=/"

    value = session.cookies.get(auth.COOKIE)
    assert len(value) >= 43  # 256 bits, urlsafe base64
    hashes = [row[0] for row in conn.execute("SELECT id_hash FROM session")]
    assert hashlib.sha256(value.encode()).hexdigest() in hashes and value not in hashes
    assert session.get(ME).json() == {
        "principal": "me", "username": "owner", "csrf_token": r.json()["csrf_token"], "timezone": "Europe/Berlin",
        "source": SOURCE_URL, "revision": None,
    }


def test_whoever_is_logged_in_gets_the_source_of_the_version_running(owner, app, new_client, monkeypatch):
    """AGPL-3.0 §13: Settings → About links every logged-in user to the source of the code that runs. The repository is
    LOAM_SOURCE_URL's, loam's own by default; the version, the image's LOAM_REVISION (the Dockerfile's build argument)."""
    for name in ("LOAM_SOURCE_URL", "LOAM_REVISION"):
        monkeypatch.delenv(name, raising=False)
    plain = Settings.from_env()
    assert (plain.source_url, plain.revision, plain.source) == ("https://github.com/adaptivespace/loam", None, SOURCE_URL)
    commit = "4416c3b0a1e2d3c4b5a69788f9e0d1c2b3a4f5e6"
    monkeypatch.setenv("LOAM_REVISION", commit)
    assert Settings.from_env().source == f"{SOURCE_URL}/tree/{commit}"
    monkeypatch.setenv("LOAM_SOURCE_URL", "https://forge.example.org/someone/loam-fork/")  # a fork's own: one variable
    monkeypatch.setenv("LOAM_REVISION", "2026.11.0")  # a release's tag
    assert Settings.from_env().source == "https://forge.example.org/someone/loam-fork/tree/2026.11.0"
    for wrong in ("javascript:alert(1)", "forge.example.org/someone/loam", "https://user:pw@example.org/loam",
                  "https://example.org/loam?a=1", "https://example.org/loam#x", 'https://example.org/lo"am', "https://example.org/lo am"):
        monkeypatch.setenv("LOAM_SOURCE_URL", wrong)
        with pytest.raises(ValueError, match="LOAM_SOURCE_URL=.* isn't a repository's address"):
            Settings.from_env()
    monkeypatch.delenv("LOAM_SOURCE_URL")
    for wrong in ("main/../x", "v1 2", '"><b>', "-x", "a" * 65):
        monkeypatch.setenv("LOAM_REVISION", wrong)
        with pytest.raises(ValueError, match="isn't a commit or a tag"):
            Settings.from_env()

    assert owner.get(ME).json()["source"] == SOURCE_URL  # a build that didn't say its version: the repository
    app.state.settings = dataclasses.replace(app.state.settings, source_url="https://example.org/fork", revision=commit)
    me = owner.get(ME).json()
    assert (me["source"], me["revision"]) == (f"https://example.org/fork/tree/{commit}", commit)
    assert new_client().get("/health").json() == {"version": commit}  # the same version, for anyone
    app.state.settings = dataclasses.replace(app.state.settings, revision="2026.11.0")  # a release's image
    assert (owner.get(ME).json()["revision"], new_client().get("/health").json()) == ("2026.11.0", {"version": "2026.11.0"})
    assert new_client().get(ME).status_code == 401  # a visitor without a session gets nothing


@pytest.mark.parametrize("field", ["username", "password", "code"])
def test_any_wrong_part_gives_one_generic_error(clock, session, field):
    logout(session)
    override = {"username": "assistant", "password": "not the password", "code": wrong(clock.code(session.totp_secret))}
    r = login(session, clock, session.totp_secret, **{field: override[field]})
    assert r.status_code == 401 and error(r) == {"code": "invalid_credentials", "message": "Invalid credentials"}


def test_replayed_and_older_totp_codes_are_rejected(clock, session):
    logout(session)
    code = clock.code(session.totp_secret)
    assert login(session, clock, session.totp_secret, code=code).status_code == 200
    logout(session)
    assert login(session, clock, session.totp_secret, code=code).status_code == 401  # same step: replay
    previous = pyotp.TOTP(session.totp_secret).at(clock.now - timedelta(seconds=30))
    assert login(session, clock, session.totp_secret, code=previous).status_code == 401  # in window, but older
    clock.advance(seconds=30)
    assert login(session, clock, session.totp_secret).status_code == 200


def test_totp_step_claim_is_atomic(owner, conn):
    last = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    assert auth._claim_totp_step(conn, last + 1) is True
    assert auth._claim_totp_step(conn, last + 1) is False  # a concurrent login with the same code loses


# --- Session lifetime and revocation ------------------------------------------------------------------------

def test_idle_expiry(clock, session):
    clock.advance(days=6, hours=23)
    assert session.get(ME).status_code == 200  # activity moves last_seen_at
    clock.advance(days=7)
    assert session.get(ME).status_code == 401


def test_absolute_expiry_even_when_active(clock, session):
    for _ in range(4):
        clock.advance(days=6)
        assert session.get(ME).status_code == 200
    clock.advance(days=6)  # day 30
    assert session.get(ME).status_code == 401


def test_last_seen_writes_are_throttled(clock, session, conn):
    def last_seen():
        return conn.execute("SELECT last_seen_at FROM session").fetchone()[0]
    clock.advance(seconds=61)  # start from a fresh touch; the session fixture may have moved the clock
    session.get(ME)
    before = last_seen()
    clock.advance(seconds=30)
    session.get(ME)
    assert last_seen() == before
    clock.advance(seconds=31)
    session.get(ME)
    assert last_seen() > before


def test_a_busy_database_skips_the_last_seen_write_at_once_and_the_request_goes_on(clock, session, conn, settings):
    """The touch is bookkeeping, as a token's last use is (loam.tokens._touch). Another connection holding the
    write lock leaves last_seen_at as it was, without waiting the busy timeout for it (5 s, which with a busy route's
    own wait would pass the outbox's 10 s), and the request answers; the next one touches."""
    clock.advance(seconds=61)  # a touch is due
    before = conn.execute("SELECT last_seen_at FROM session").fetchone()[0]
    with closing(db.connect(settings.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        start = time.monotonic()
        assert session.get(ME).status_code == 200
        assert time.monotonic() - start < db.BUSY_TIMEOUT_MS / 2000
        other.rollback()
    assert conn.execute("SELECT last_seen_at FROM session").fetchone()[0] == before
    assert session.get(ME).status_code == 200
    assert conn.execute("SELECT last_seen_at FROM session").fetchone()[0] > before


def test_a_gate_that_meets_a_busy_database_answers_503_busy_and_any_other_database_error_stays_a_500(app, mint, settings, monkeypatch,
                                                                                                    caplog):
    """The gates run as middleware, before the app's exception handlers, so they map SQLite busy themselves:
    503 `busy` with Retry-After, as a route's does (loam.http.busy_answer), logged with the route. Another
    OperationalError isn't the client's to retry, and still fails the request."""
    from loam import tokens
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", 50)
    agent = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {mint()['token']}"}, raise_server_exceptions=False)
    monkeypatch.setattr(tokens, "authenticate", lambda conn, token: conn.execute("BEGIN IMMEDIATE"))  # a write in the gate
    with closing(db.connect(settings.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        got = agent.get("/api/v1/goals")
        other.rollback()
    assert got.status_code == 503 and got.headers["Retry-After"] == "5"
    assert got.json() == {"error": {"code": "busy", "message": BUSY_MESSAGE}}  # an agent's: with the warning about ids
    assert "may have landed in part" in BUSY_MESSAGE
    assert "SQLite busy on GET /api/v1/goals" in caplog.text
    monkeypatch.setattr(tokens, "authenticate", lambda conn, token: conn.execute("SELECT * FROM no_such_table"))
    assert agent.get("/api/v1/goals").status_code == 500


def test_logout_revokes_server_side(session, new_client):
    stolen = session.cookies.get(auth.COOKIE)
    logout(session)
    assert session.get(ME).status_code == 401
    replay = new_client()
    replay.cookies.set(auth.COOKIE, stolen)  # any domain: the jar files "testserver" as "testserver.local"
    r = replay.get(ME)
    assert r.status_code == 401 and error(r)["code"] == "session_revoked"


def test_sessions_list_and_revoke(clock, session, new_client):
    other = new_client("10.0.0.2")
    assert login(other, clock, session.totp_secret, code=clock.code(session.totp_secret)).status_code == 200

    listed = session.get(SESSIONS).json()
    assert len(listed) == 2 and [s["current"] for s in listed].count(True) == 1
    assert set(listed[0]) == {"id", "created_at", "last_seen_at", "expires_at", "user_agent", "ip", "current"}
    assert {s["ip"] for s in listed} == {"testclient", "10.0.0.2"}
    mine = next(s["id"] for s in listed if s["current"])
    theirs = next(s["id"] for s in listed if not s["current"])

    assert session.delete(f"{SESSIONS}/{theirs}").status_code == 204
    assert other.get(ME).status_code == 401
    assert session.delete(f"{SESSIONS}/{theirs}").status_code == 404
    assert session.delete(f"{SESSIONS}/not-an-id").status_code == 404
    assert [s["id"] for s in session.get(SESSIONS).json()] == [mine]

    assert session.delete(f"{SESSIONS}/{mine}").status_code == 204
    assert session.get(ME).status_code == 401


def test_a_session_ended_on_purpose_says_so_and_one_that_ran_out_doesnt(clock, session, new_client, conn):
    """A revoked session answers 401 session_revoked, so the browser that holds it (a lost phone, revoked from
    Settings → Sign-in and devices on the Mac) deletes what it keeps; an expired one, or none, stays unauthenticated, and its
    changes wait for the next login. Checked before the CSRF token, so a write hears it too, and before the expiry."""
    def code(r) -> str:
        return r.status_code == 401 and error(r)["code"]

    phone = new_client("10.0.0.2")
    assert login(phone, clock, session.totp_secret, code=clock.code(session.totp_secret)).status_code == 200
    theirs = next(s["id"] for s in session.get(SESSIONS).json() if not s["current"])
    assert session.delete(f"{SESSIONS}/{theirs}").status_code == 204
    assert code(phone.get(ME)) == "session_revoked"
    del phone.headers["X-CSRF-Token"]
    assert code(phone.post("/ui/api/goals", json={"title": "From the lost phone"})) == "session_revoked"
    clock.advance(days=31)
    assert code(phone.get(ME)) == "session_revoked"  # revoked, and expired since: still revoked

    assert code(session.get(ME)) == "unauthenticated"  # only ran out
    assert code(new_client().get(ME)) == "unauthenticated"  # none at all

    clock.advance(seconds=30)
    assert login(session, clock, session.totp_secret).status_code == 200
    cli.reset_password(conn, "a brand new passphrase")  # ends every session
    assert code(session.get(ME)) == "session_revoked"


# --- CSRF and Origin ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("token", [None, "wrong"])
def test_mutation_without_the_csrf_token_is_403(session, token):
    if token is None:
        del session.headers["X-CSRF-Token"]
    else:
        session.headers["X-CSRF-Token"] = token
    r = session.post(LOGOUT)
    assert r.status_code == 403 and error(r)["code"] == "csrf"
    assert session.get(ME).status_code == 200  # reads need no token; the session is still alive


@pytest.mark.parametrize("origin", [None, "null", "https://evil.example", "https://testserver.evil.example",
                                    "https://testserver:8443"])
def test_mutation_from_another_origin_is_403(session, origin):
    del session.headers["Origin"]
    if origin:
        session.headers["Origin"] = origin
    r = session.post(LOGOUT)
    assert r.status_code == 403 and error(r)["code"] == "origin"


def test_origin_scheme_is_ignored_for_tls_offload(session):
    session.headers["Origin"] = "http://testserver"  # Traefik terminates TLS in P3
    assert session.post(LOGOUT).status_code == 204


def test_public_posts_check_origin_too(clock, client, app):
    client.headers["Origin"] = "https://evil.example"
    token = setup_token(app)
    for path, body in [
        (START, {"token": token, "username": "owner", "password": PASSWORD}),
        (FINISH, {"token": token, "code": "123456"}),
        (LOGIN, {"username": "owner", "password": PASSWORD, "code": "123456"}),
    ]:
        r = client.post(path, json=body)
        assert r.status_code == 403 and error(r)["code"] == "origin", path


# --- Lockout ------------------------------------------------------------------------------------------------

def test_ip_delay_after_three_failures(clock, session, new_client, conn):
    c = new_client("10.0.0.9")
    for _ in range(3):
        assert login(c, clock, session.totp_secret, password="nope nope nope").status_code == 401
    r = login(c, clock, session.totp_secret)
    assert r.status_code == 429 and error(r) == {"code": "locked", "message": "Too many attempts, try again in 1 min"}
    clock.advance(seconds=7)
    assert login(c, clock, session.totp_secret).status_code == 429
    clock.advance(seconds=2)  # 2**3 s after the last failure
    assert login(c, clock, session.totp_secret).status_code == 200
    rows = conn.execute("SELECT success, locked FROM login_attempt WHERE ip = '10.0.0.9' ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(0, 0)] * 3 + [(0, 1)] * 2 + [(1, 0)]  # every attempt is logged


def test_ten_failures_in_fifteen_minutes_lock_the_ip(clock, session, new_client):
    attacker, bystander = new_client("10.0.0.66"), new_client("10.0.0.7")
    for _ in range(10):
        assert login(attacker, clock, session.totp_secret, password="nope nope nope").status_code == 401
        clock.advance(seconds=61)  # outlast the per-failure delay
    r = login(attacker, clock, session.totp_secret)
    assert r.status_code == 429 and error(r)["message"] == "Too many attempts, try again in 14 min"
    assert login(bystander, clock, session.totp_secret).status_code == 200  # other IPs are unaffected
    clock.advance(minutes=13)
    assert login(attacker, clock, session.totp_secret).status_code == 429
    clock.advance(minutes=1)
    assert login(attacker, clock, session.totp_secret).status_code == 200


def test_twenty_consecutive_failures_lock_the_account_until_unlock(clock, session, new_client, conn):
    for i in range(20):  # one failure per IP, so only the account rule can fire
        assert login(new_client(f"10.0.1.{i}"), clock, session.totp_secret, password="nope nope nope").status_code == 401
    fresh = new_client("10.0.2.1")
    assert login(fresh, clock, session.totp_secret).status_code == 429
    clock.advance(minutes=14)
    assert login(fresh, clock, session.totp_secret).status_code == 429

    cli.unlock(conn)
    assert login(fresh, clock, session.totp_secret).status_code == 200
    assert conn.execute("SELECT count(*) FROM login_attempt").fetchone()[0] == 23  # the log is kept



# --- Real client IP behind Traefik --------------------------------------------------------------------------

PROXY = "10.0.0.1"


@pytest.fixture
def behind_proxy(app):
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy=PROXY)  # an IP literal: no DNS


def last_attempt_ip(conn) -> str:
    return conn.execute("SELECT ip FROM login_attempt ORDER BY id DESC LIMIT 1").fetchone()[0]


@pytest.mark.parametrize("cloudflare, headers, expected", [
    (False, {"X-Forwarded-For": "203.0.113.5"}, "203.0.113.5"),
    (False, {"X-Forwarded-For": "6.6.6.6, 203.0.113.5"}, "203.0.113.5"),  # rightmost: the hop the proxy itself saw
    # Not behind Cloudflare: a CF-Connecting-IP is the client's own, passed on by the proxy, and never read (#36)
    (False, {"CF-Connecting-IP": "198.51.100.7", "X-Forwarded-For": "203.0.113.5"}, "203.0.113.5"),
    (False, {"CF-Connecting-IP": "198.51.100.7"}, PROXY),
    (True, {"CF-Connecting-IP": "198.51.100.7", "X-Forwarded-For": "192.168.148.13"}, "198.51.100.7"),
    (True, {"CF-Connecting-IP": "2001:db8::1"}, "2001:db8::1"),
    (True, {"CF-Connecting-IP": "not-an-ip", "X-Forwarded-For": "203.0.113.5"}, "203.0.113.5"),
    (True, {"X-Forwarded-For": "203.0.113.5"}, "203.0.113.5"),
    (False, {"X-Forwarded-For": "junk"}, PROXY),
    (False, {}, PROXY),
])
def test_forwarded_ip_is_used_when_the_peer_is_the_proxy(clock, session, new_client, conn, app, cloudflare, headers, expected):
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy=PROXY, cloudflare=cloudflare)
    c = new_client(PROXY)
    c.headers.update(headers)
    assert login(c, clock, session.totp_secret, password="nope nope nope").status_code == 401
    assert last_attempt_ip(conn) == expected


def test_spoofed_forwarded_headers_from_another_peer_are_ignored(clock, session, new_client, conn, behind_proxy):
    c = new_client("10.0.0.2")
    c.headers.update({"X-Forwarded-For": "203.0.113.5", "CF-Connecting-IP": "198.51.100.7"})
    assert login(c, clock, session.totp_secret, password="nope nope nope").status_code == 401
    assert last_attempt_ip(conn) == "10.0.0.2"


def test_forwarded_headers_are_ignored_without_a_trusted_proxy(clock, session, new_client, conn):
    c = new_client(PROXY)
    c.headers["X-Forwarded-For"] = "203.0.113.5"
    assert login(c, clock, session.totp_secret, password="nope nope nope").status_code == 401
    assert last_attempt_ip(conn) == PROXY


def test_an_unresolvable_proxy_name_trusts_nobody(clock, session, new_client, conn, app, monkeypatch):
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy="traefik.edge")
    def no_dns(*_, **__):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    c = new_client(PROXY)
    c.headers["X-Forwarded-For"] = "203.0.113.5"
    assert login(c, clock, session.totp_secret, password="nope nope nope").status_code == 401
    assert last_attempt_ip(conn) == PROXY


@pytest.mark.parametrize(("value", "proxy", "cloudflare"), [
    ("", None, False), ("traefik.edge", "traefik.edge", False), ("traefik.edge,cloudflare", "traefik.edge", True)])
def test_trusted_proxy_says_whether_cloudflare_sits_in_front(monkeypatch, value, proxy, cloudflare):
    monkeypatch.setenv("LOAM_TRUSTED_PROXY", value)
    settings = Settings.from_env()
    assert (settings.trusted_proxy, settings.cloudflare) == (proxy, cloudflare)


@pytest.mark.parametrize("value", [",cloudflare", "traefik.edge,", "traefik.edge,Cloudflare", "traefik.edge,caddy.edge",
                                   "cloudflare", "cloudflare,cloudflare"])  # Cloudflare isn't the proxy loam sees
def test_anything_else_after_the_comma_stops_the_start(monkeypatch, value):
    monkeypatch.setenv("LOAM_TRUSTED_PROXY", value)
    with pytest.raises(ValueError, match="isn't your proxy's address, with ,cloudflare after it"):
        Settings.from_env()


def test_a_cf_connecting_ip_without_cloudflare_is_logged_once(clock, session, new_client, conn, behind_proxy, caplog):
    """An install behind Cloudflare that hasn't added ,cloudflare since #36 is told so, once per process."""
    auth._cloudflare_ignored.cache_clear()
    c = new_client(PROXY)
    c.headers.update({"CF-Connecting-IP": "198.51.100.7", "X-Forwarded-For": "203.0.113.5"})
    with caplog.at_level(logging.WARNING, logger="loam"):
        for _ in range(2):
            assert login(c, clock, session.totp_secret, password="nope nope nope").status_code == 401
    assert last_attempt_ip(conn) == "203.0.113.5"
    assert caplog.text.count("carries CF-Connecting-IP, which loam ignores; with Cloudflare in front of your proxy, add ,cloudflare") == 1


def test_lockout_hits_the_visitor_behind_the_proxy_not_the_proxy(clock, session, new_client, app):
    """Behind Cloudflare (`,cloudflare`), as the owner's instance is: each visitor's own address counts."""
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy=PROXY, cloudflare=True)
    phone, laptop = new_client(PROXY), new_client(PROXY)
    phone.headers["CF-Connecting-IP"] = "198.51.100.7"
    laptop.headers["CF-Connecting-IP"] = "203.0.113.5"
    for _ in range(10):
        assert login(phone, clock, session.totp_secret, password="nope nope nope").status_code == 401
        clock.advance(seconds=61)
    assert login(phone, clock, session.totp_secret).status_code == 429
    assert login(laptop, clock, session.totp_secret).status_code == 200

# --- Logs and headers ---------------------------------------------------------------------------------------

def test_passwords_and_session_ids_never_reach_the_logs(clock, settings, caplog):
    caplog.set_level(logging.DEBUG)
    app = create_app(settings)
    c = TestClient(app, base_url=BASE, headers={"Origin": BASE})
    token = logged_link(caplog)  # the start's link, used: its token is in the log once, on the start's own line
    secret = pyotp.parse_uri(c.post(START, json={"token": token, "username": "owner", "password": PASSWORD})
                             .json()["totp_uri"]).secret
    csrf = c.post(FINISH, json={"token": token, "code": clock.code(secret)}).json()["csrf_token"]
    first_cookie = c.cookies.get(auth.COOKIE)
    c.post(LOGIN, json={"username": "owner", "password": "typo in my passphrase", "code": "000000"})
    clock.advance(seconds=30)
    second = c.post(LOGIN, json={"username": "owner", "password": PASSWORD, "code": clock.code(secret)})
    assert second.status_code == 200
    c.post(LOGOUT)  # no CSRF header: refused

    text = caplog.text
    assert "Login failed" in text and "Login succeeded" in text  # the logging path really ran
    for leaked in (PASSWORD, "typo in my passphrase", secret, csrf, first_cookie, c.cookies.get(auth.COOKIE)):
        assert leaked not in text
    assert text.count(token) == 1  # only the sanctioned startup line


def test_security_headers_on_every_response(tmp_path, settings):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><html><head><title>loam</title></head></html>")
    (static / "assets" / "app.js").write_text("")
    (static / "assets" / "page.html").write_text("<head></head>")
    c = TestClient(create_app(dataclasses.replace(settings, static_dir=static)), base_url=BASE)
    for path in ("/health", "/", "/board/week", "/assets/app.js", "/assets/page.html", "/ui/api/auth/state", "/ui/api/nope"):
        r = c.get(path)
        for name, value in auth.SECURITY_HEADERS.items():
            if name != "Content-Security-Policy" or path not in ("/", "/board/week"):
                assert r.headers[name] == value, (path, name)
        assert (r.headers.get("cache-control") == "no-store") == path.startswith("/ui/api/"), path
        assert auth.STYLE_NONCE not in r.headers


def test_the_service_worker_is_javascript_asked_again_each_time_under_the_default_csp(tmp_path, settings):
    """/sw.js (ADR 0053) is served from the build, as a script a browser registers at the root, and never kept
    in a cache unchecked: a deploy's new build must reach the browser. The CSP has no worker-src, so script-src 'self'
    allows it. Nothing else the build has is no-cache."""
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><html><head><title>loam</title></head></html>")
    (static / "sw.js").write_text("self.addEventListener('fetch', () => {});")
    (static / "theme.js").write_text("")
    c = TestClient(create_app(dataclasses.replace(settings, static_dir=static)), base_url=BASE)
    r = c.get("/sw.js")
    assert r.status_code == 200 and r.text.startswith("self.addEventListener")
    assert r.headers["content-type"].split(";")[0] in ("text/javascript", "application/javascript")
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["content-security-policy"] == auth.SECURITY_HEADERS["Content-Security-Policy"]
    assert "worker-src" not in r.headers["content-security-policy"] and "script-src 'self';" in r.headers["content-security-policy"]
    assert "cache-control" not in c.get("/theme.js").headers


def test_the_knowledge_page_knows_which_images_the_csp_loads():
    """A note's reading view draws an image the CSP would refuse as a link instead, and leaves out any other
    address it would refuse: web/src/lib/knowledge.ts keeps the CSP's img-src, and its sources for audio and
    video (no media-src: default-src's), as they're set here, word for word."""
    from pathlib import Path
    page = (Path(__file__).parents[1] / "web/src/lib/knowledge.ts").read_text()
    for nonce in (None, "n" * 22):
        csp = auth.content_security_policy(nonce)
        assert "media-src" not in csp
        for name, directive in (("IMG_SRC", "img-src"), ("MEDIA_SRC", "default-src")):
            sources = re.search(rf"const {name} = \"([^\"]*)\";", page)[1]
            assert re.search(rf"(?:^|; ){directive} ([^;]*)(?:;|$)", csp)[1] == sources, name


def test_the_spa_page_has_a_style_nonce_of_its_own_each_time_and_nothing_else_does(tmp_path, settings):
    import re
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><html><head><title>loam</title></head></html>")
    c = TestClient(create_app(dataclasses.replace(settings, static_dir=static)), base_url=BASE)
    seen = set()
    for path in ("/", "/knowledge", "/"):
        r = c.get(path)
        nonce = re.search(r'<meta name="csp-nonce" content="([A-Za-z0-9_-]+)">', r.text).group(1)
        assert r.headers["content-security-policy"] == auth.content_security_policy(nonce)
        assert f"style-src 'self' 'nonce-{nonce}';" in r.headers["content-security-policy"]
        assert "script-src 'self';" in r.headers["content-security-policy"] and "unsafe-inline" not in r.headers["content-security-policy"]
        seen.add(nonce)
    assert len(seen) == 3  # never the same twice
    assert c.get("/ui/api/auth/state").headers["content-security-policy"] == auth.SECURITY_HEADERS["Content-Security-Policy"]


# --- CLI ----------------------------------------------------------------------------------------------------

def test_cli_reset_password(clock, session, conn):
    with pytest.raises(ValueError):
        cli.reset_password(conn, "short")
    cli.reset_password(conn, "a brand new passphrase")
    assert session.get(ME).status_code == 401  # every session revoked
    assert login(session, clock, session.totp_secret).status_code == 401
    assert login(session, clock, session.totp_secret, password="a brand new passphrase").status_code == 200


def test_cli_reset_totp(clock, session, conn, settings):
    new = pyotp.random_base32()
    fernet = auth.fernet(settings)
    assert cli.reset_totp(conn, fernet, new, wrong(clock.code(new))) is False
    assert session.get(ME).status_code == 200  # nothing changed

    assert cli.reset_totp(conn, fernet, new, clock.code(new)) is True
    assert session.get(ME).status_code == 401
    clock.advance(seconds=30)  # the confirmation code's step is used up
    assert login(session, clock, session.totp_secret).status_code == 401  # the old authenticator is dead
    assert login(session, clock, new).status_code == 200


def test_cli_needs_an_owner(conn):
    with pytest.raises(LookupError):
        cli.reset_password(conn, "a brand new passphrase")


def test_cli_main_wiring(monkeypatch, settings, session, capsys):
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_TOTP_KEY", settings.totp_key)
    assert cli.main(["unlock"]) == 0

    answers = iter(["a brand new passphrase", "a different passphrase"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    assert cli.main(["reset-password"]) == 1
    assert "do not match" in capsys.readouterr().err

    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "a brand new passphrase")
    assert cli.main(["reset-password"]) == 0
    assert session.get(ME).status_code == 401


# --- Recovery codes (ADR 0052) -------------------------------------------------------------------

RECOVERY = "/ui/api/recovery-codes"


def by_code(c: TestClient, code: str, **override):
    """A login with a recovery code in place of the 6-digit one."""
    r = c.post(LOGIN, json={"username": "owner", "password": PASSWORD, "recovery_code": code} | override)
    if r.status_code == 200:
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r


def test_setup_shows_ten_codes_once_and_keeps_only_their_argon2_hashes(session, conn):
    codes = session.recovery_codes
    assert len(codes) == len(set(codes)) == 10
    assert all(re.fullmatch(r"[23456789abcdefghjkmnpqrstuvwxyz]{4}(-[23456789abcdefghjkmnpqrstuvwxyz]{4}){2}", c) for c in codes)
    rows = conn.execute("SELECT code_hash, used_at FROM recovery_code").fetchall()
    assert len(rows) == 10 and all(r["code_hash"].startswith("$argon2id$") and r["used_at"] is None for r in rows)
    stored = str([tuple(r) for r in conn.execute("SELECT * FROM recovery_code")])
    assert not any(c in stored or c.replace("-", "") in stored for c in codes)
    status = session.get(RECOVERY).json()
    assert status["total"] == status["left"] == 10 and status["last_used_at"] is None and status["made_at"]
    assert not any(c in session.get(RECOVERY).text for c in codes)  # never shown again


def test_a_code_with_the_password_logs_in_once_and_says_how_many_are_left(clock, session, conn, caplog):
    caplog.set_level(logging.INFO)
    code = session.recovery_codes[3]
    logout(session)
    assert by_code(session, code, password="typo in my passphrase").status_code == 401  # the password is still needed
    assert by_code(session, code, username="someone").status_code == 401
    typed = f"  {code.replace('-', ' ').upper()} "  # as typed from paper: spaces, capitals
    r = by_code(session, typed)
    assert r.status_code == 200 and r.json()["recovery_codes_left"] == 9
    assert session.get(ME).status_code == 200
    logout(session)
    again = by_code(session, code)  # used: never again
    assert again.status_code == 401 and error(again)["code"] == "invalid_credentials"
    assert by_code(session, session.recovery_codes[4]).status_code == 200  # another one still works
    status = session.get(RECOVERY).json()
    assert status["left"] == 8 and status["last_used_at"]

    rows = [tuple(r) for r in conn.execute("SELECT success, recovery FROM login_attempt ORDER BY id")]
    assert rows[-5:] == [(0, 1), (0, 1), (1, 1), (0, 1), (1, 1)]  # each attempt with a code is marked, as is its outcome
    assert "Login succeeded with a recovery code (ip=testclient); 9 left" in caplog.text
    assert not any(c in caplog.text or c.replace("-", "") in caplog.text for c in session.recovery_codes)
    assert login(session, clock, session.totp_secret).status_code == 200  # the authenticator works as before


def test_two_logins_racing_with_one_code_let_one_in(session, conn):
    code_id = auth._match_recovery(conn, session.recovery_codes[0])
    assert code_id is not None
    assert auth._claim_recovery(conn, code_id) and not auth._claim_recovery(conn, code_id)
    assert auth._match_recovery(conn, session.recovery_codes[0]) is None


def test_matching_does_the_same_work_whichever_code_and_however_many_are_left(session, conn, monkeypatch):
    """Every unused code is checked, and dummies make up a full set: the time says neither which code matched nor how
    many are left. argon2's verify compares in constant time."""
    calls = []
    real = auth._code_ok
    monkeypatch.setattr(auth, "_code_ok", lambda h, p: calls.append(h) or real(h, p))
    for code in (session.recovery_codes[0], session.recovery_codes[9], "wron-gcod-eeee"):
        calls.clear()
        auth._match_recovery(conn, code)
        assert len(calls) == 10
    with conn:
        conn.execute("UPDATE recovery_code SET used_at = 'x' WHERE id IN (SELECT id FROM recovery_code LIMIT 7)")
    calls.clear()
    assert auth._match_recovery(conn, session.recovery_codes[9]) is not None and len(calls) == 10
    # The dummies are the codes' own hasher's: the tests' cheap password hasher has the same parameters, so only this
    # tells a dummy of the password's cost (a missing code slower than a real one) from the right one
    used = []
    real_dummy = auth._dummy
    monkeypatch.setattr(auth, "_dummy", lambda h: used.append(h) or real_dummy(h))
    auth._match_recovery(conn, session.recovery_codes[9])
    assert used and all(h is auth.code_hasher for h in used)


def test_wrong_codes_count_against_the_lockouts_as_wrong_logins_do(clock, session, new_client, conn):
    attacker = new_client("10.0.0.66")
    for n in range(10):
        assert by_code(attacker, f"wron-gcod-{n:04d}").status_code == 401
        clock.advance(seconds=61)
    r = by_code(attacker, session.recovery_codes[0])
    assert r.status_code == 429 and error(r)["code"] == "locked"  # even the right one, while locked
    last = conn.execute("SELECT success, locked, recovery FROM login_attempt ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(last) == (0, 1, 1)  # refused by the lock, and marked as an attempt with a code


def test_wrong_codes_for_a_new_set_lock_the_address_out_of_the_login_too(clock, session, new_client):
    """Ten wrong 6-digit codes at a new set's form lock this address out, the right code too, and so does the login:
    one counter for both, so a session left open can't be used to guess the authenticator."""
    for _ in range(10):
        r = session.post(RECOVERY, json={"code": wrong(clock.code(session.totp_secret))})
        assert r.status_code == 400 and error(r)["code"] == "invalid_code"
        clock.advance(seconds=61)  # outlast the per-failure delay
    r = session.post(RECOVERY, json={"code": clock.code(session.totp_secret)})
    assert r.status_code == 429 and error(r)["code"] == "locked"
    assert session.get(RECOVERY).json()["left"] == 10  # no new set
    assert login(new_client(), clock, session.totp_secret).status_code == 429  # the same address (testclient)
    assert login(new_client("10.0.0.5"), clock, session.totp_secret).status_code == 200  # another isn't


def test_codes_are_hashed_at_a_light_cost_of_their_own_and_so_are_the_dummies(session, conn):
    """59 random bits each need no password's cost: a whole set checked costs about one password (ADR 0052). The dummies
    that make up a set are hashed alike, or a missing code would take another time than a real one."""
    light = "$argon2id$v=19$m=8192,t=1,p=1$"
    assert all(r[0].startswith(light) for r in conn.execute("SELECT code_hash FROM recovery_code"))
    assert auth._dummy(auth.code_hasher).startswith(light)
    assert auth._dummy(auth.code_hasher) is auth._dummy(auth.code_hasher)  # made once


def test_a_new_set_needs_a_fresh_six_digit_code_and_ends_the_old_one(clock, session, new_client):
    old = session.recovery_codes
    for code in ("", "123", wrong(clock.code(session.totp_secret))):
        r = session.post(RECOVERY, json={"code": code})
        assert r.status_code in (400, 422) and old[0] not in r.text
    assert session.get(RECOVERY).json()["left"] == 10  # refused: the old set stands
    assert new_client().post(RECOVERY, json={"code": clock.code(session.totp_secret)}).status_code == 401  # needs a session

    clock.advance(seconds=30)
    fresh = clock.code(session.totp_secret)
    r = session.post(RECOVERY, json={"code": fresh})
    assert r.status_code == 201
    new = r.json()["codes"]
    assert len(set(new)) == 10 and not set(new) & set(old)
    assert session.post(RECOVERY, json={"code": fresh}).status_code == 400  # that step is used: no replay
    status = session.get(RECOVERY).json()
    assert status["total"] == status["left"] == 10 and status["last_used_at"] is None

    other = new_client("10.0.0.8")
    assert by_code(other, old[1]).status_code == 401  # the old set is gone
    assert by_code(other, new[1]).status_code == 200


def test_an_instance_from_before_has_no_codes_and_logs_in_as_before(clock, session, conn, new_client):
    """The owner's instance: the migration leaves the set empty. Its login, with the authenticator, is unchanged; Settings
    shows none until a set is made."""
    with conn:
        conn.execute("DELETE FROM recovery_code")
    assert session.get(RECOVERY).json() == {"total": 0, "left": 0, "made_at": None, "last_used_at": None}
    c = new_client("10.0.0.11")
    assert by_code(c, session.recovery_codes[0]).status_code == 401
    clock.advance(seconds=30)
    r = login(c, clock, session.totp_secret)
    assert r.status_code == 200 and list(r.json()) == ["csrf_token"]  # the answer as before


def test_a_refused_code_is_never_echoed(session):
    long = "x" * 40  # over the limit: a 422 says which field, never what was sent
    r = session.post(LOGIN, json={"username": "owner", "password": PASSWORD, "recovery_code": long})
    assert r.status_code == 422 and long not in r.text
