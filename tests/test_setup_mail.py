"""Settings → Setup's "Your mail" (ADR 0062): one of your own mailboxes, connected for one fresh 6-digit
code through the gateway's own route, the login tried against the server before anything is saved and a failure said
in plain words. It's `yours` (read only, nothing ever sent from it) and private, its username config and its password
in loam's store. The checklist's "Your mail" is done while a mail account works, read at each answer; the walkthrough
after a login never opens it. The order and its races are gated_connect's, proven in tests/test_setup_calendar.py; here
each is checked once more through this route, against a real IMAP server over TLS (tests/fake_imap.py)."""

import imaplib
import logging
import re
import socket
import sqlite3
import ssl
from contextlib import closing

import pytest

from fake_imap import FakeImap, client_context
from test_destination_gate import error, wrong
from test_mcp import bearer
from test_secrets_api import accepted_then
from loam import auth, db, gateway, instance, secrets
from loam.integrations import api, core, imap_smtp, store

UI = "/ui/api"
CONNECT = f"{UI}/accounts/connect"
ADDRESS = "sam@example.org"
CANARY = "e2e-only-not-a-real-password-q7Zr2xVb"  # a password no other test or fixture has


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture(autouse=True)
def scrub_set(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})
    monkeypatch.setattr(imap_smtp, "tls_context", client_context)  # trusts the run's CA, and nothing else


@pytest.fixture
def syncs(app, monkeypatch) -> list[int]:
    started = []
    monkeypatch.setattr(app.state.scheduler, "spawn_from_thread", lambda loop, iid, trigger: started.append(iid) or True)
    return started


@pytest.fixture
def imap():
    with FakeImap({ADDRESS: CANARY, "sam": CANARY}) as server:
        yield server


def body(imap: FakeImap, **more) -> dict:
    return {"address": ADDRESS, "server": f"localhost:{imap.port}", "password": CANARY} | more


def state(conn) -> tuple:
    """Everything a connect could write: integrations, accounts, folders, secrets, both audits, and the code's step."""
    return tuple(conn.execute(sql).fetchall() for sql in (
        "SELECT * FROM integration", "SELECT * FROM account", "SELECT * FROM integration_source", "SELECT * FROM stored_secret",
        "SELECT * FROM secret_log", "SELECT * FROM destination_log", "SELECT totp_last_counter FROM owner"))


def mail(owner) -> dict:
    return next(s for s in owner.get(f"{UI}/walkthrough").json()["steps"] if s["step"] == "mail")


def failures(conn) -> int:
    return conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0]


# --- connecting -----------------------------------------------------------------------------------------------------


def test_your_mail_connects_for_one_code_as_one_of_yours_read_only_and_private(owner, app, conn, imap, syncs):
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code))
    assert r.status_code == 201, r.text
    made = r.json()
    iid = made["id"]
    # one of yours: agents may only read it, nothing is ever sent from it, and an agent reading it can send only to you
    assert (made["connector"], made["name"], made["type"], made["ceiling"], made["level"]) == ("imap-smtp", ADDRESS, "yours", "read", "restricted")
    assert made["enabled"] is True and made["grants"] == [] and made["read_only_by"] == "loam only"  # no agent reads it until you say
    shown = ("imap_host", "imap_port", "imap_tls", "imap_username", "smtp_host", "addresses")
    assert {k: made["config"][k] for k in shown} == {
        "imap_host": "localhost", "imap_port": imap.port, "imap_tls": "tls", "imap_username": ADDRESS, "smtp_host": None, "addresses": []}
    assert made["secret_refs"] == {"imap_password": f"IMAP_SMTP_{iid}_IMAP_PASSWORD"}
    assert [(f["name"], f["synced"]) for f in made["resources"] if f["synced"]] == [("INBOX", True)]  # only the inbox, until you pick more
    assert syncs == [iid]  # its first sync, at once
    assert CANARY in secrets._known and CANARY not in secrets._transient  # scrubbed for good by the accepted write
    assert app.state.integrations.secrets.resolve(f"IMAP_SMTP_{iid}_IMAP_PASSWORD") == CANARY and CANARY not in r.text
    assert [tuple(r) for r in conn.execute("SELECT name, action FROM secret_log")] == [(f"IMAP_SMTP_{iid}_IMAP_PASSWORD", "saved")]
    fields = conn.execute("SELECT integration_id, action, fields FROM destination_log").fetchone()
    assert tuple(fields)[:2] == (iid, "created") and {"config.imap_host", "config.imap_username", "secret_refs.imap_password"} <= set(fields[2].split(", "))
    assert imap.writes() == []  # the check only read
    assert mail(owner) == {"step": "mail", "state": "done", "walkthrough": False}
    # one code for both writes: its step is taken, so a second change with it is refused
    assert error(owner.post(CONNECT, json=body(imap, code=code))) == (400, "invalid_code")


def test_a_username_given_is_the_login_and_changing_it_needs_a_code_but_how_far_back_it_reads_doesnt(owner, imap, syncs):
    r = owner.post(CONNECT, json=body(imap, username="  sam ", code=owner.code()))
    assert r.status_code == 201, r.text
    iid, config = r.json()["id"], r.json()["config"]
    assert config["imap_username"] == "sam" and {u for u, _ in imap.commands if u} == {"sam"}  # signed in as it
    # Settings → Channels saves the whole config and the references, as they are: an everyday change asks nothing
    refs = r.json()["secret_refs"]
    assert owner.patch(f"{UI}/accounts/{iid}", json={"config": config | {"sync_days": 7}, "secret_refs": refs}).status_code == 200
    # who it signs in as is where its password goes: a code, as for the server
    changed = {"config": config | {"imap_username": "other"}, "secret_refs": refs}
    assert error(owner.patch(f"{UI}/accounts/{iid}", json=changed)) == (400, "code_required")
    assert owner.patch(f"{UI}/accounts/{iid}", json={**changed, "code": owner.code()}).status_code == 200


def test_the_login_is_the_address_as_typed_and_only_the_name_is_lowercased(owner, syncs):
    """A server may tell Sam@ from sam@ (Dovecot's passwd-file, %u): loam signs in with what was typed."""
    with FakeImap({"Sam@Example.org": CANARY}) as strict:
        r = owner.post(CONNECT, json={"address": " Sam@Example.org ", "server": f"localhost:{strict.port}", "password": CANARY,
                                      "code": owner.code()})
        assert r.status_code == 201, r.text
        assert (r.json()["name"], r.json()["config"]["imap_username"]) == ("sam@example.org", "Sam@Example.org")
        assert {u for u, _ in strict.commands if u} == {"Sam@Example.org"}


def test_an_account_made_before_with_its_login_as_a_secret_still_works_and_outlook_takes_no_username():
    assert imap_smtp.ImapSmtp.secrets_for({"imap_host": "imap.example.org"}) == (("imap_username", "imap_password"), ("smtp_username", "smtp_password"))
    assert imap_smtp.ImapSmtp.secrets_for({"imap_host": "imap.example.org", "imap_username": "sam"})[0] == ("imap_password",)
    with pytest.raises(ValueError, match="takes no imap_username"):
        imap_smtp.ImapSmtpConfig.model_validate({"auth": "microsoft", "client_id": "00001111-aaaa-2222-bbbb-3333cccc4444",
                                                  "addresses": ["sam@outlook.com"], "imap_username": "sam"})


# --- the order of the checks, and what a refusal leaves -------------------------------------------------------------


@pytest.mark.parametrize("change, said", [
    ({"address": "sam at example.org"}, gateway.YOUR_MAIL.bad_config["address"]),
    ({"server": "https://imap.example.org"}, gateway.YOUR_MAIL.bad_config["imap_host"]),
    ({"server": "imap.example.org:imap"}, gateway.YOUR_MAIL.bad_config["imap_host"]),
    ({"server": "imap.example.org:0"}, gateway.YOUR_MAIL.bad_config["imap_host"]),
    ({"server": ""}, gateway.YOUR_MAIL.bad_config["imap_host"]),
    ({"username": "sam example"}, gateway.YOUR_MAIL.bad_config["imap_username"]),
    ({"password": "short"}, "The password: that's too short to be a secret. loam takes 6 characters or more"),
])
def test_a_mistake_in_the_request_is_named_before_the_lockout_and_the_code(owner, conn, imap, syncs, change, said):
    before = state(conn)
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code) | change)
    assert error(r) == (422, "invalid") and r.json()["error"]["message"] == said
    assert CANARY not in r.text and state(conn) == before and syncs == [] and imap.commands == [] and failures(conn) == 0
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # the code still works


@pytest.mark.parametrize("field, value", [
    ("type", "shared"), ("ceiling", "send"), ("level", "standard"), ("smtp_host", "smtp.example.org"), ("grants", [{"agent_id": 1}]),
    ("config", {"smtp_host": "smtp.example.org"}), ("secret_refs", {"imap_password": "OTHER"}), ("imap_tls", "starttls"), ("agent_id", 1),
])
def test_the_body_takes_nothing_but_what_the_screen_asks(owner, conn, imap, syncs, field, value):
    """Its defaults can't be raised from here: a type, ceiling, level, SMTP, grant or reference is Settings → Channels'."""
    before = state(conn)
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code) | {field: value})
    assert error(r) == (422, "invalid") and state(conn) == before and syncs == [] and imap.commands == [] and failures(conn) == 0
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # the code still works


def test_the_lockout_comes_before_the_names_and_the_code(owner, conn, imap, syncs, monkeypatch):
    asked = []
    monkeypatch.setattr(secrets.SecretStore, "elsewhere", lambda self, name: asked.append(name))
    with conn:
        for _ in range(auth.IP_LOCK_AFTER):
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)", (auth._iso(auth._now()),))
    before = state(conn)
    assert error(owner.post(CONNECT, json=body(imap, code=owner.code()))) == (429, "locked")
    assert asked == [] and imap.commands == [] and state(conn) == before and syncs == [] and secrets._known == set()


def test_a_name_set_on_the_computer_loam_runs_on_is_409_before_the_code(owner, conn, imap, syncs, monkeypatch):
    code = owner.code()
    name = f"IMAP_SMTP_{store.next_id(conn)}_IMAP_PASSWORD"
    monkeypatch.setenv(name, "e2e-only-not-a-real-password")
    before = state(conn)
    r = owner.post(CONNECT, json=body(imap, code=code))
    assert error(r) == (409, "secret_elsewhere") and name in r.json()["error"]["message"]
    assert state(conn) == before and imap.commands == [] and secrets._known == set()
    monkeypatch.delenv(name)
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # unused all along


def test_no_code_asks_for_one_uncounted_and_a_wrong_one_is_counted_and_tries_nothing(owner, conn, imap, syncs):
    before = state(conn)
    assert error(owner.post(CONNECT, json=body(imap))) == (400, "code_required")
    assert error(owner.post(CONNECT, json=body(imap, code=wrong(owner.code())))) == (400, "invalid_code")
    assert failures(conn) == 1  # the wrong one only
    assert state(conn) == before and syncs == [] and imap.commands == [] and secrets._known == set()


@pytest.mark.parametrize("exc, unreachable", [
    (socket.gaierror("no such host"), True), (ConnectionRefusedError(), True), (TimeoutError(), True),
    (ConnectionResetError(), False), (ConnectionAbortedError(), False), (BrokenPipeError(), False),
    (ssl.SSLError("handshake"), False), (imaplib.IMAP4.error("BAD"), False),
])
def test_only_a_host_that_never_answered_is_unreachable(exc, unreachable):
    """Something listening that hung up answered: "couldn't open your mailbox", not "couldn't reach that address"."""
    made = imap_smtp._unanswered(exc)
    assert (made is core.Unreachable) == unreachable and issubclass(made, core.RetryableError)  # syncs retry both


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]  # nothing listens once it's closed


@pytest.mark.parametrize("how, said", [
    ("refused", gateway.YOUR_MAIL.refused),
    ("nothing there", api.UNREACHABLE),
    ("no TLS", gateway.YOUR_MAIL.not_found),
])
def test_a_failed_check_says_why_in_plain_words_writes_nothing_and_leaves_the_code(owner, conn, imap, syncs, caplog, how, said):
    sent = {"refused": body(imap, password="e2e-only-not-the-right-password"),
            "nothing there": body(imap, server=f"localhost:{_closed_port()}")}
    before = state(conn)
    code = owner.code()
    with FakeImap({ADDRESS: CANARY}, tls="starttls") as plain, caplog.at_level(logging.DEBUG):
        refused = owner.post(CONNECT, json={**sent.get(how, body(imap, server=f"localhost:{plain.port}")), "code": code})
    assert error(refused) == (422, "check_failed") and refused.json()["error"]["message"] == said
    assert not re.search(r"\b[1-5]\d\d\b|IMAP|TLS", said)  # never a status, nor a protocol's name
    assert state(conn) == before and syncs == [] and failures(conn) == 1  # counted, as a wrong code
    for value in (CANARY, "e2e-only-not-the-right-password"):
        assert value not in refused.text and value not in caplog.text and value not in secrets._known  # scrubbed a while, not for good
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # fixed and sent again: the same code


def test_another_integration_made_meanwhile_is_409_and_gives_the_code_back(owner, conn, settings, imap, syncs, monkeypatch):
    check = auth.fresh_code
    accepted_then(monkeypatch, settings, lambda other, step: other.execute(
        "INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'Other', 'read', 'x', 'x')"))
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code))
    assert error(r) == (409, "conflict") and syncs == []
    assert [row["name"] for row in conn.execute("SELECT name FROM integration")] == ["Other"]  # only the other one
    assert conn.execute("SELECT count(*) FROM account").fetchone()[0] == 0 and conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    monkeypatch.setattr(auth, "fresh_code", check)
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201


def test_no_transaction_is_open_while_the_login_is_tried(owner, settings, imap, syncs, monkeypatch):
    """ADR 0061's rule: no network call inside a write. The database is free to write while the mailbox is opened."""
    took = []
    discover = imap_smtp.ImapSmtp.discover

    def probing(self, ctx):
        with closing(sqlite3.connect(settings.db_path, timeout=0, isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")  # raises "database is locked" while another connection holds a write
            other.execute("ROLLBACK")
        took.append(ctx.config.imap_host)
        return discover(self, ctx)
    monkeypatch.setattr(imap_smtp.ImapSmtp, "discover", probing)
    assert owner.post(CONNECT, json=body(imap, code=owner.code())).status_code == 201
    assert took == ["localhost"]


def test_no_value_in_any_answer_or_log_line(owner, conn, imap, syncs, caplog):
    with caplog.at_level(logging.DEBUG):
        answers = [owner.post(CONNECT, json=body(imap, code=wrong(owner.code()))),
                   owner.post(CONNECT, json=body(imap, password=CANARY + "x" * 9000, code=owner.code())),
                   owner.post(CONNECT, json=body(imap, username="nobody", code=owner.code())),
                   owner.post(CONNECT, json=body(imap, code=owner.code()))]
        iid = answers[-1].json()["id"]
        answers += [owner.get(f"{UI}/accounts/{iid}"), owner.get(f"{UI}/accounts"), owner.get(f"{UI}/secrets"), owner.get(f"{UI}/walkthrough")]
    assert [a.status_code for a in answers] == [400, 422, 422, 201, 200, 200, 200, 200]
    for a in answers:
        assert CANARY not in a.text and CANARY not in str(a.headers)
    assert CANARY not in caplog.text
    assert f"Secret IMAP_SMTP_{iid}_IMAP_PASSWORD saved in loam's store" in caplog.text  # by name


def test_only_the_owners_session_reaches_it(app, owner, imap, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.post("/api/v1/accounts/connect", json=body(imap, code="000000")).status_code == 403  # the owner's only
    assert owner.post(f"{UI}/auth/logout").status_code == 204
    assert owner.post(CONNECT, json=body(imap, code="000000")).status_code == 401
    assert imap.commands == []


# --- deleting it ----------------------------------------------------------------------------------------------------


def test_deleting_it_removes_the_secret_loam_named_for_it_audited(owner, conn, imap, syncs, caplog):
    iid = owner.post(CONNECT, json=body(imap, code=owner.code())).json()["id"]
    with caplog.at_level(logging.WARNING, logger="loam"):
        assert owner.delete(f"{UI}/accounts/{iid}").status_code == 204
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    session = owner.get(f"{UI}/sessions").json()[0]["id"]
    removed = [tuple(r) for r in conn.execute("SELECT name, action, ip, session FROM secret_log WHERE action = 'removed'")]
    assert removed == [(f"IMAP_SMTP_{iid}_IMAP_PASSWORD", "removed", "testclient", session)]
    assert f"Secret IMAP_SMTP_{iid}_IMAP_PASSWORD removed in loam's store" in caplog.text
    assert mail(owner)["state"] is None  # removed: left again


def test_deleting_one_made_in_channels_leaves_the_secrets_the_owner_named(owner, conn, imap, syncs):
    assert owner.post(f"{UI}/secrets", json={"code": owner.code(), "save": {"MY_MAIL_PASSWORD": CANARY}}).status_code == 200
    made = owner.post(f"{UI}/accounts", json={"connector": "imap-smtp", "name": "Mine", "type": "yours", "code": owner.code(),
                                              "config": {"imap_host": "localhost", "imap_port": imap.port, "imap_username": ADDRESS},
                                              "secret_refs": {"imap_password": "MY_MAIL_PASSWORD"}})
    assert made.status_code == 201, made.text
    assert owner.delete(f"{UI}/accounts/{made.json()['id']}").status_code == 204
    assert [n for (n,) in conn.execute("SELECT name FROM stored_secret")] == ["MY_MAIL_PASSWORD"]


# --- the checklist's "Your mail" ------------------------------------------------------------------------------------


def test_your_mail_is_on_the_checklist_only_and_done_while_a_mail_account_works(owner, conn, imap, syncs):
    steps = owner.get(f"{UI}/walkthrough").json()["steps"]
    assert [(s["step"], s["walkthrough"]) for s in steps][3] == ("mail", False) and mail(owner)["state"] is None
    assert owner.put(f"{UI}/walkthrough/mail", json={"state": "skipped"}).status_code == 200
    assert mail(owner)["state"] == "skipped"
    iid = owner.post(CONNECT, json=body(imap, code=owner.code())).json()["id"]
    assert mail(owner)["state"] == "done"
    with conn:  # its password refused, say: it needs you, so it's left again
        conn.execute("UPDATE integration SET health = 'needs_attention' WHERE id = ?", (iid,))
    assert mail(owner)["state"] == "skipped"
    with conn:
        conn.execute("UPDATE integration SET health = 'failing' WHERE id = ?", (iid,))  # a hiccup it retries: still works
    assert mail(owner)["state"] == "done"
    assert owner.patch(f"{UI}/accounts/{iid}", json={"enabled": False}).status_code == 200
    assert mail(owner)["state"] == "skipped"  # switched off


def test_an_instance_with_a_mail_account_has_it_done_with_no_migration(tmp_path):
    with closing(db.connect(str(tmp_path / "old.db"))) as old:
        db.migrate(old)
        with old:
            old.execute("INSERT INTO integration (kind, name, permission, enabled, health, created_at, modified_at)"
                        " VALUES ('imap-smtp', 'assistant@', 'read', 1, 'ok', 'x', 'x')")
        assert instance.walkthrough_json(old)["steps"][3] == {"step": "mail", "state": "done", "walkthrough": False}
        with old:
            old.execute("UPDATE integration SET kind = 'reader-inbox'")
        assert instance.walkthrough_json(old)["steps"][3]["state"] is None  # the Reader's inbox is no mail of yours
