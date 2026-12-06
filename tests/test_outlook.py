"""Outlook.com accounts over OAuth2 (ADR 0023): the email connector signs in with SASL XOAUTH2 and the Microsoft
login loam holds (loam.microsoft, loam.logins), against a fake Microsoft (`Microsoft`, below: the device code flow
and a token endpoint whose refresh tokens work once) and the fake IMAP and SMTP servers of tests/fake_imap.py speaking
XOAUTH2, echoing a failed sign-in back as some servers do. Password accounts are tests/test_email.py's, unchanged."""

import base64
import json
import logging
import secrets as random
import threading
from argparse import Namespace
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from fake_imap import FakeImap, FakeSmtp
from test_email import allow, mailhost, seed, sync  # noqa: F401  (mailhost: autouse, the run's CA and DNS)
from test_gateway import grant
from test_inbound import make  # noqa: F401  (a fixture)
from loam import cli, db, logins, microsoft
from loam.integrations import core, engine, imap_smtp, store

UI, API = "/ui/api", "/api/v1"
CLIENT = "00001111-aaaa-2222-bbbb-3333cccc4444"
ADDRESS = "assistant@outlook.com"
ME = "owner@example.org"
NOW = datetime.now(UTC).replace(microsecond=0)
EXPIRED = "the Microsoft sign-in stopped working; scripts/outlook-mail-login.sh signs in again"
IMAP_EXPIRED = ("the Microsoft sign-in stopped working; is IMAP on in Outlook.com (Settings → Mail → Forwarding and IMAP)?"
                " Else scripts/outlook-mail-login.sh signs in again")


class Microsoft:
    """login.microsoftonline.com/consumers behind httpx.MockTransport. The device code flow answers `polls` in turn
    (authorization_pending, slow_down, authorization_declined, expired_token), then tokens; refresh tokens rotate and
    work once (a spent one is invalid_grant: loam must not count on Microsoft keeping it); `valid(user, token)` is what
    the fake mail servers ask. Switches: another client id registered, public client flows off, an app for work or
    school accounts only, tokens the servers refuse (`revoked`, or all of them)."""

    def __init__(self):
        self.now, self.user, self.client = NOW, ADDRESS, CLIENT
        self.public, self.work_only = True, False
        self.polls: list[str] = []
        self.expires_in = 900
        self.granted: str | None = None  # the scope a sign-in answers; None: what was asked
        self.devices: dict[str, str] = {}  # device code → scope
        self.refresh: dict[str, str] = {}  # refresh token → scope
        self.access: dict[str, datetime] = {}
        self.revoked: set[str] = set()
        self.refuse_all = False
        self.refreshed = 0
        self.issued: list[str] = []  # every code and token handed out: none may show up anywhere
        self.forms: list[dict] = []
        self.on_token = None  # called while a refresh is answered (a race)
        self.transport = httpx.MockTransport(self._handle)

    def valid(self, user: str, token: str) -> bool:
        return not self.refuse_all and user == self.user and token not in self.revoked and self.access.get(token, self.now) > self.now

    def _error(self, error: str, *codes: int, status: int = 400) -> httpx.Response:
        return httpx.Response(status, json={"error": error, "error_description": f"AADSTS{codes[0] if codes else 0}: words loam never shows",
                                            "error_codes": list(codes), "trace_id": "t", "correlation_id": "c"})

    def _handle(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.forms.append(form)
        assert not {"client_secret", "client_assertion"} & set(form), form  # a public client: never a secret
        if request.url.host != "login.microsoftonline.com" or not request.url.path.startswith("/consumers/oauth2/v2.0/"):
            return httpx.Response(404)
        if form.get("client_id") != self.client:
            return self._error("unauthorized_client", 700016)
        if self.work_only:
            return self._error("unauthorized_client", 9002332)
        if request.url.path.endswith("/devicecode"):
            code = "dc-" + random.token_urlsafe(24)
            self.devices[code] = form["scope"]
            self.issued.append(code)
            return httpx.Response(200, json={"device_code": code, "user_code": "ABCD-EFGH", "verification_uri": "https://microsoft.com/devicelogin",
                                             "expires_in": self.expires_in, "interval": 5, "message": "To sign in, use a web browser"})
        if form.get("grant_type") == microsoft.DEVICE_GRANT:
            if not self.public:
                return self._error("invalid_client", 7000218, status=401)
            if form.get("device_code") not in self.devices:
                return self._error("bad_verification_code", 70000)
            if self.polls:
                return self._error(self.polls.pop(0), 70016)
            return self._tokens(self.devices.pop(form["device_code"]), self.granted)
        if form.get("grant_type") == "refresh_token":
            if form.get("refresh_token") not in self.refresh:
                return self._error("invalid_grant", 70000)
            asked = self.refresh.pop(form["refresh_token"])  # spent
            assert form.get("scope") == asked
            self.refreshed += 1
            if self.on_token:
                self.on_token()
            return self._tokens(asked)
        return self._error("unsupported_grant_type")

    def _tokens(self, scope: str, granted: str | None = None) -> httpx.Response:
        access, refresh = "mat-" + random.token_urlsafe(24), "mrt-" + random.token_urlsafe(24)
        self.access[access] = self.now + timedelta(hours=1)
        self.refresh[refresh] = scope
        self.issued += [access, refresh]
        claims = base64.urlsafe_b64encode(json.dumps({"preferred_username": self.user}).encode()).decode().rstrip("=")
        given = granted or " ".join(s for s in scope.split() if s.startswith("https://"))
        return httpx.Response(200, json={"token_type": "Bearer", "scope": given, "expires_in": 3600, "ext_expires_in": 3600,
                                         "access_token": access, "refresh_token": refresh, "id_token": f"e30.{claims}.sig"})


@pytest.fixture
def ms(app):
    m = Microsoft()
    app.state.integrations.transport = m.transport
    app.state.integrations.clock = lambda: m.now
    app.state.microsoft = m
    return m


@pytest.fixture
def mail(ms, monkeypatch, request):
    """Outlook.com's servers, here: IMAP over TLS and SMTP with STARTTLS, taking only XOAUTH2, echoing a failure back.
    Refusing as Microsoft documents it, or (parametrized True) with an error challenge first, as Gmail does."""
    challenge = getattr(request, "param", False)
    with FakeImap({}, oauth=ms.valid, echo=True, challenge=challenge) as imap, \
            FakeSmtp({}, tls="starttls", oauth=ms.valid, echo=True, challenge=challenge) as smtp:
        monkeypatch.setattr(imap_smtp, "OUTLOOK_IMAP", ("localhost", imap.port, "tls"))
        monkeypatch.setattr(imap_smtp, "OUTLOOK_SMTP", ("localhost", smtp.port, "starttls"))
        yield imap, smtp


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def outlook(owner, type: str = "shared", sends: bool = True, **policy) -> int:
    policy = {"level": "restricted" if type == "yours" else "standard"} | policy  # as private and normal were before levels (ADR 0066)
    cfg = {"auth": "microsoft", "client_id": CLIENT, "addresses": [ADDRESS]} | ({"smtp_host": "localhost"} if sends else {})
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "imap-smtp", "name": "assistant@outlook", "type": type, "config": cfg, **policy}
                   | ({"ceiling": "send"} if type == "shared" else {}))
    assert r.status_code == 201, r.text
    assert owner.patch(f"{UI}/accounts/{r.json()['id']}", json={"enabled": True}).status_code == 200
    return r.json()["id"]


def sign_in(app, conn, iid: int, *polls: str, meanwhile=None) -> tuple[dict, list[str], list[float]]:
    """(the login, what loam said, how long it waited before each poll). `meanwhile()` runs at the first wait."""
    app.state.microsoft.polls = list(polls)
    said, slept = [], []

    def sleep(seconds: float) -> None:
        if meanwhile and not slept:
            meanwhile()
        slept.append(seconds)
    return microsoft.sign_in(app.state.integrations, conn, iid, said.append, sleep), said, slept


def stored(app, conn, iid: int) -> dict | None:
    found = logins.login(conn, app.state.fernet, logins.name(iid), iid)
    return found and found[0]


def held_rows(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM held_secret").fetchone()[0]


# --- the account ----------------------------------------------------------------------------------------------------


def test_an_outlook_account_has_microsofts_servers_no_secret_references_and_a_client_id(owner, mail):
    imap, smtp = mail
    iid = outlook(owner)
    page = owner.get(f"{UI}/accounts/{iid}").json()
    assert page["config"] | {"imap_port": 0, "smtp_port": 0} == {
        "auth": "microsoft", "client_id": CLIENT, "imap_host": "localhost", "imap_port": 0, "imap_tls": "tls", "imap_username": None,
        "smtp_host": "localhost", "smtp_port": 0, "smtp_tls": "starttls", "addresses": [ADDRESS], "sync_days": 30, "authserv_id": None,
        "received_by": []}
    assert page["secret_refs"] == {}
    assert owner.post(f"{UI}/integrations/{iid}/test").json() == {  # no secrets to find, and no login yet: Test says so
        "ok": False, "secrets": {}, "store": "environment", "checks": [
            {"ok": False, "message": f"IMAP: {microsoft.MISSING}"}, {"ok": False, "message": f"SMTP: {microsoft.MISSING}"}]}
    assert imap_smtp.ImapSmtpConfig.model_validate({"imap_host": "imap.example.net"}).auth == "password"  # what every account had


@pytest.mark.parametrize("cfg, refs, message", [
    ({}, {"imap_username": "ASSISTANT_IMAP_USER"}, "takes no secret reference for imap_username: loam holds its login"),
    ({"imap_host": "imap.example.net"}, {}, "uses Microsoft's servers: outlook.office365.com:993 (TLS) and smtp-mail.outlook.com:587"),
    ({"smtp_host": "localhost", "smtp_tls": "tls"}, {}, "uses Microsoft's servers"),
    ({"client_id": None}, {}, "needs your app registration's application (client) id"),
    ({"client_id": "my-app"}, {}, "config.client_id"),
    ({"addresses": []}, {}, "needs its address: loam signs in as it"),
    ({"auth": "password", "imap_host": "imap.example.net"}, {"imap_username": "U", "imap_password": "P"}, "client_id is for an Outlook.com account"),
    ({"auth": "oauth"}, {}, "config.auth"),
])
def test_an_outlook_config_that_cant_work_is_refused_when_saved(owner, mail, cfg, refs, message):
    body = {"auth": "microsoft", "client_id": CLIENT, "addresses": [ADDRESS]} | cfg
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "imap-smtp", "name": "x", "type": "yours", "config": body, "secret_refs": refs})
    assert r.status_code == 422 and message in r.json()["error"]["message"], r.text


def test_switching_an_account_to_microsoft_takes_its_password_references_away(owner, mail):
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "imap-smtp", "name": "x", "type": "yours", "config": {"imap_host": "imap.example.net"},
                                           "secret_refs": {"imap_username": "U", "imap_password": "P"}})
    microsoft_cfg = {"auth": "microsoft", "client_id": CLIENT, "addresses": [ADDRESS]}
    kept = owner.patch(f"{UI}/accounts/{r.json()['id']}", json={"code": owner.code(), "config": microsoft_cfg})
    assert kept.status_code == 422 and "takes no secret reference for imap_password" in kept.text  # checked against each other
    assert owner.patch(f"{UI}/accounts/{r.json()['id']}", json={"code": owner.code(), "config": microsoft_cfg, "secret_refs": {}}).status_code == 200


def test_the_guard_lets_plain_and_xoauth2_sign_ins_through_and_no_other():
    for mechanism in ("PLAIN", "XOAUTH2", "xoauth2"):
        imap_smtp.allowed("AUTHENTICATE", (mechanism,))
    for mechanism in ("CRAM-MD5", "XOAUTH2 extra"):
        with pytest.raises(imap_smtp.WriteRefused, match="PLAIN and XOAUTH2 only"):
            imap_smtp.allowed("AUTHENTICATE", (mechanism,))


# --- the device code sign-in ------------------------------------------------------------------------------------------


def test_signing_in_waits_through_pending_and_slow_down_keeps_the_login_and_test_says_who(app, owner, conn, ms, mail):
    """An Outlook.com account is added, signed in once, and Test reports signed in as …, IMAP ok, SMTP ok."""
    iid = outlook(owner)
    login, said, slept = sign_in(app, conn, iid, "authorization_pending", "slow_down", "authorization_pending")
    assert said == [f"Open https://microsoft.com/devicelogin in a browser, sign in to Microsoft as {ADDRESS} and enter the code ABCD-EFGH within 15 minutes"]
    assert slept == [5, 5, 10, 10]  # slow_down: five seconds more from then on (RFC 8628 §3.5)
    assert login["user"] == ADDRESS and stored(app, conn, iid)["refresh"] == login["refresh"]
    [asked] = [f["scope"] for f in ms.forms if "scope" in f and "grant_type" not in f]
    assert asked == f"offline_access openid profile {microsoft.IMAP} {microsoft.SMTP}"
    assert owner.post(f"{UI}/integrations/{iid}/test").json()["checks"] == [
        {"ok": True, "message": f"signed in as {ADDRESS}, IMAP ok, 4 folders, CONDSTORE"}, {"ok": True, "message": "SMTP auth ok"}]
    assert mail[1].received == [] and mail[1].logins == [ADDRESS]

    mine = outlook(owner, "yours", sends=False)  # one of yours never sends: loam doesn't ask to
    sign_in(app, conn, mine)
    assert ms.forms[-2]["scope"] == f"offline_access openid profile {microsoft.IMAP}"
    assert owner.post(f"{UI}/integrations/{mine}/test").json()["checks"][1] == {"ok": True, "message": "no SMTP: this account can only be read"}


@pytest.mark.parametrize("polls, expires_in, message", [
    (["authorization_declined"], 900, "you declined loam's request at Microsoft"),
    (["expired_token"], 900, "the code wasn't entered within 15 minutes; run it again"),
    (["authorization_pending"] * 30, 120, "the code wasn't entered within 2 minutes; run it again"),
])
def test_a_code_declined_or_not_entered_in_time_keeps_nothing(app, owner, conn, ms, mail, polls, expires_in, message):
    iid = outlook(owner)
    ms.expires_in = expires_in
    with pytest.raises(microsoft.LoginError, match=message):
        sign_in(app, conn, iid, *polls)
    assert held_rows(conn) == 0


@pytest.mark.parametrize("change, message", [
    ({"client": "99990000-aaaa-2222-bbbb-3333cccc4444"}, "Microsoft doesn't know the application (client) id on the account page"),
    ({"public": False}, "the app registration doesn't allow public client flows: Authentication → Allow public client flows → Yes"),
    ({"work_only": True}, "the app registration is for work or school accounts only: it must allow personal Microsoft accounts"),
    ({"granted": microsoft.IMAP}, "Microsoft signed you in without SMTP.Send, which loam needs; nothing was kept"),
    ({"granted": "IMAP.AccessAsUser.All"}, "Microsoft signed you in without SMTP.Send, which loam needs; nothing was kept"),
])
def test_a_wrong_client_id_public_flows_off_or_a_work_only_app_says_what_to_fix(app, owner, conn, ms, mail, change, message):
    iid = outlook(owner)
    vars(ms).update(change)
    with pytest.raises(microsoft.LoginError) as exc:
        sign_in(app, conn, iid)
    assert message in str(exc.value) and "never shows" not in str(exc.value) and held_rows(conn) == 0


def test_signing_in_an_account_that_isnt_outlooks_is_refused(app, owner, conn, ms, mail):
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "imap-smtp", "name": "x", "type": "yours", "config": {"imap_host": "imap.example.net"},
                                           "secret_refs": {"imap_username": "U", "imap_password": "P"}})
    with pytest.raises(microsoft.LoginError, match="isn't an Outlook.com account"):
        sign_in(app, conn, r.json()["id"])
    assert ms.forms == []


def test_the_cli_lists_the_outlook_accounts_and_says_whom_it_is_signed_in_as(app, owner, conn, ms, mail, capsys):
    iid = outlook(owner)
    settings = app.state.integrations.settings
    run = lambda **a: cli._cmd_outlook_mail_login(conn, settings, Namespace(**({"list": False, "id": iid, "check": False} | a)))  # noqa: E731
    assert run(list=True) == 0 and capsys.readouterr().out == f"{iid}\tassistant@outlook\t{ADDRESS}\tnot signed in\n"
    assert run(check=True) == 1 and "holds no Microsoft login" in capsys.readouterr().err
    sign_in(app, conn, iid)
    assert run(list=True) == 0 and capsys.readouterr().out.endswith("\tsigned in\n")
    assert run(check=True) == 0 and capsys.readouterr().out.startswith(f"{ADDRESS}\t")


# --- the login loam holds ---------------------------------------------------------------------------------------------


def test_a_refresh_rotates_the_refresh_token_and_the_spent_one_is_invalid_grant(app, owner, conn, ms, mail):
    iid = outlook(owner)
    first, _, _ = sign_in(app, conn, iid)
    env = app.state.integrations
    assert microsoft.access(env, iid) == first["access"] and ms.refreshed == 0  # still valid: no refresh spent
    ms.now += timedelta(hours=2)
    second = microsoft.access(env, iid)
    now = stored(app, conn, iid)
    assert second != first["access"] and now["refresh"] != first["refresh"] and ms.refreshed == 1
    assert ms.forms[-1] == {"grant_type": "refresh_token", "refresh_token": first["refresh"], "client_id": CLIENT, "scope": first["scope"]}
    logins.put(conn, app.state.fernet, logins.name(iid), first, NOW)  # an older copy, as a backup would bring back
    with pytest.raises(core.AuthError, match=EXPIRED):
        microsoft.access(env, iid)


def test_two_threads_due_a_refresh_refresh_once(app, owner, conn, ms, mail):
    iid = outlook(owner)
    sign_in(app, conn, iid)
    ms.now += timedelta(hours=2)
    got, start = [], threading.Barrier(2)

    def take():
        start.wait()
        got.append(microsoft.access(app.state.integrations, iid))
    threads = [threading.Thread(target=take) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(got) == 2 and got[0] == got[1] and ms.refreshed == 1


def test_a_login_that_lands_during_a_refresh_wins_and_the_refreshed_one_is_dropped(app, owner, conn, ms, mail):
    iid = outlook(owner)
    login, _, _ = sign_in(app, conn, iid)
    landed = login | {"access": "mat-landed-meanwhile", "expires_at": (ms.now + timedelta(hours=1)).isoformat()}

    def sign_in_meanwhile():  # another process stores a new login while this refresh is on its way: the compare and swap
        ms.on_token = None
        with closing(db.connect(app.state.settings.db_path)) as other:
            logins.put(other, app.state.fernet, logins.name(iid), landed, NOW)
    ms.on_token = sign_in_meanwhile
    assert microsoft.access(app.state.integrations, iid, login["access"]) == "mat-landed-meanwhile"
    assert ms.refreshed == 1 and stored(app, conn, iid)["access"] == "mat-landed-meanwhile"


@pytest.mark.parametrize("granted", [f"{microsoft.IMAP} {microsoft.SMTP}", "imap.accessasuser.all SMTP.Send"])
def test_microsofts_scopes_count_with_or_without_their_resource_in_any_case(app, owner, conn, ms, mail, granted):
    iid = outlook(owner)
    ms.granted = granted
    assert sign_in(app, conn, iid)[0]["user"] == ADDRESS and held_rows(conn) == 1


@pytest.mark.parametrize("change", [
    lambda conn, iid: store.delete_integration(conn, iid),
    lambda conn, iid: store.update_integration(conn, iid, {"config": json.loads(store.get_integration(conn, iid)["config_json"])
                                                           | {"client_id": "99990000-aaaa-2222-bbbb-3333cccc4444"}}),
    lambda conn, iid: store.update_integration(conn, iid, {"config": json.loads(store.get_integration(conn, iid)["config_json"])
                                                           | {"addresses": ["other@outlook.com"]}}),
])
def test_a_sign_in_whose_account_went_or_changed_meanwhile_keeps_nothing(app, owner, conn, ms, mail, change):
    iid = outlook(owner)

    def meanwhile():  # in Settings, on a connection of its own, while you enter the code
        with closing(db.connect(app.state.settings.db_path)) as other:
            change(other, iid)
    with pytest.raises(microsoft.LoginError, match="the account was deleted or changed while you signed in; nothing was kept"):
        sign_in(app, conn, iid, "authorization_pending", meanwhile=meanwhile)
    assert held_rows(conn) == 0


def test_another_app_or_mailbox_drops_the_login_and_other_changes_keep_it(app, owner, conn, ms, mail):
    iid = outlook(owner)
    sign_in(app, conn, iid)
    cfg = owner.get(f"{UI}/accounts/{iid}").json()["config"]
    assert owner.patch(f"{UI}/accounts/{iid}", json={"code": owner.code(), "config": cfg | {"sync_days": 7}}).status_code == 200
    assert held_rows(conn) == 1
    assert owner.patch(f"{UI}/accounts/{iid}", json={"code": owner.code(), "config": cfg | {"addresses": ["other@outlook.com"]}}).status_code == 200
    assert held_rows(conn) == 0


def test_a_temporary_smtp_refusal_is_retried_later_and_spends_no_refresh(app, owner, conn, ms, mail):
    imap, smtp = mail
    iid = outlook(owner)
    sign_in(app, conn, iid)
    smtp.temporary = True
    checks = owner.post(f"{UI}/integrations/{iid}/test").json()["checks"]
    assert checks[1] == {"ok": False, "message": "SMTP: localhost: login failed for now (454)"} and ms.refreshed == 0


def test_a_334_that_isnt_base64_is_retried_later_not_an_unexpected_error(app, owner, conn, ms, mail):
    imap, smtp = mail
    iid = outlook(owner)
    sign_in(app, conn, iid)
    smtp.garbled = True
    checks = owner.post(f"{UI}/integrations/{iid}/test").json()["checks"]
    assert checks[1] == {"ok": False, "message": "SMTP: localhost: login failed (its answer couldn't be read)"} and ms.refreshed == 0
    with pytest.raises(core.RetryableError, match="its answer couldn't be read"):
        with imap_smtp.smtp(engine.make_ctx(app.state.integrations, store.get_integration(conn, iid), [])):
            pass


@pytest.mark.parametrize("mail", [False, True], indirect=True, ids=["as-microsoft", "with-a-challenge"])
def test_a_token_the_server_refuses_is_refreshed_once_and_refused_again_needs_you(app, owner, conn, ms, mail, make):
    """A 401-like failure forces one refresh and retries once; a second failure is needs_attention."""
    imap, smtp = mail
    iid = outlook(owner)
    sign_in(app, conn, iid)
    assert owner.post(f"{UI}/integrations/{iid}/discover").status_code == 200
    ms.revoked.add(stored(app, conn, iid)["access"])  # Microsoft ended it before it expired
    sync(app, iid)
    assert ms.refreshed == 1
    ms.refuse_all = True
    result = engine.run_integration(app.state.integrations, iid, "manual")
    assert (result.outcome, result.message, result.attention) == ("error", IMAP_EXPIRED, True) and ms.refreshed == 2  # one refresh, no more
    assert store.get_integration(conn, iid)["health"] == store.HEALTH_ATTENTION
    assistant = make("assistant")
    grant(owner, assistant, {"account_id": iid, "level": "send"})
    allow(owner, assistant.id, "ana@example.com")
    r = assistant.post(f"{API}/send", json={"account_id": iid, "to": ["ana@example.com"], "body": "Hi"})
    assert r.status_code == 502 and r.json()["error"]["message"] == EXPIRED and smtp.received == [] and ms.refreshed == 3
    # Signing in again puts it back on its schedule.
    ms.refuse_all = False
    sign_in(app, conn, iid)
    assert store.get_integration(conn, iid)["health"] == store.HEALTH_OK


def test_held_mail_is_sent_on_approval_over_xoauth2_and_the_inbox_is_read(app, owner, conn, ms, mail, make):
    """An agent's held mail to that account's grant is sent on approval over SMTP with XOAUTH2; reading
    works too."""
    imap, smtp = mail
    assistant = make("assistant")
    allow(owner, 0, ME)
    seed(imap, "01-owner.eml", "02-ana.eml")
    iid = outlook(owner, "agent", agent_id=assistant.id)
    sign_in(app, conn, iid)
    assert owner.post(f"{UI}/integrations/{iid}/discover").status_code == 200
    sync(app, iid)
    grant(owner, assistant, {"account_id": iid, "level": "send"})
    assert len(assistant.get(f"{API}/messages").json()["messages"]) == 2
    held = assistant.post(f"{API}/send", json={"account_id": iid, "to": ["ana@example.com"], "body": "Hi Ana"})
    assert held.status_code == 202 and smtp.received == []  # not on her allowlist: it waits for you
    assert owner.post(f"{UI}/outbox/{held.json()['id']}/send").json()["status"] == "sent"
    [(mail_from, rcpts, _)] = smtp.received
    assert (mail_from, rcpts, smtp.logins) == (ADDRESS, ["ana@example.com"], [ADDRESS])
    assert any("AUTHENTICATE XOAUTH2" in line for _, line in imap.commands) and imap.writes() == []


def test_no_token_or_code_shows_up_in_logs_the_sync_log_answers_or_export(app, owner, conn, ms, mail, make, caplog):
    caplog.set_level(logging.DEBUG)
    imap, smtp = mail
    assistant = make("assistant")
    iid = outlook(owner)
    login, said, _ = sign_in(app, conn, iid, "authorization_pending")
    grant(owner, assistant, {"account_id": iid, "level": "send"})
    allow(owner, assistant.id, "ana@example.com")
    owner.post(f"{UI}/integrations/{iid}/discover")
    ms.now += timedelta(hours=2)
    sync(app, iid)  # a refresh
    ms.refuse_all = True  # and the servers echo what was sent, the XOAUTH2 answer with it
    answers = [owner.post(f"{UI}/integrations/{iid}/test"), assistant.post(f"{API}/send", json={"account_id": iid, "to": ["ana@example.com"], "body": "Hi"})]
    engine.run_integration(app.state.integrations, iid, "manual")
    out: list[str] = []
    cli.integration_check(conn, app.state.integrations.settings, iid, out.append)
    forms = set(ms.issued) | {base64.b64encode(imap_smtp.xoauth2(ADDRESS, t)).decode() for t in ms.issued}
    assert any(line in forms for _, line in imap.commands) and any(line in forms for line in smtp.commands)  # it was there to leak
    everything = said + out + [a.text for a in answers] + [caplog.text, json.dumps(cli.export(conn), default=str)]
    everything += [owner.get(f"{UI}/{p}").text for p in ("accounts", f"accounts/{iid}", f"integrations/{iid}", f"integrations/{iid}/log", "gateway/log")]
    for table in ("integration", "integration_source", "integration_log", "gateway_log", "outbox", "held_secret"):
        everything += [" ".join(str(v) for v in dict(r).values()) for r in conn.execute(f"SELECT * FROM {table}")]
    assert len(ms.issued) >= 5
    for text in everything:
        for value in forms:
            assert value not in text


def test_deleting_the_account_forgets_its_login(app, owner, conn, ms, mail):
    iid = outlook(owner)
    sign_in(app, conn, iid)
    assert held_rows(conn) == 1
    assert owner.delete(f"{UI}/accounts/{iid}").status_code == 204
    assert held_rows(conn) == 0
