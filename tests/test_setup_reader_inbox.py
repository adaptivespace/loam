"""Settings → Setup's "The Reader's inbox" (ADR 0062): the mailbox of its own newsletters are sent to,
connected for one fresh 6-digit code through the Reader's own route, the login and its inbox tried before
anything is saved and a failure said in plain words. Its username is config and its password in loam's store. The
wrong-mailbox guard holds as for any inbox newly set: it's counted, and nothing is imported or deleted until you
confirm in the Reader's settings. The checklist's item is done once that's confirmed and while the inbox works, read at
each answer (`waiting` while it works unconfirmed: the owner, 2026-11-27); the
walkthrough after a login never opens it. The order and its races are gated_connect's, proven in
tests/test_setup_calendar.py; here each is checked once more through this route, against a real IMAP server over TLS
(tests/fake_imap.py)."""

import logging
import re
import socket
import sqlite3
from contextlib import closing

import pytest

from fake_imap import FakeImap, client_context
from test_destination_gate import error, wrong
from test_mcp import bearer
from test_reader_inbox import mail as newsletter
from test_secrets_api import accepted_then
from loam import auth, db, instance, reader_inbox, secrets
from loam.integrations import api, core, engine, imap_smtp, store
from loam.integrations import reader_inbox as kind

UI = "/ui/api"
CONNECT = f"{UI}/reading/inbox/connect"
INBOX = f"{UI}/reading/inbox"
ADDRESS = "reader@example.org"
CANARY = "e2e-only-not-a-real-password-R4dr8kWq"  # a password no other test or fixture has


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
    with FakeImap({ADDRESS: CANARY, "reader": CANARY}, uidplus=True) as server:
        yield server


def body(imap: FakeImap, **more) -> dict:
    return {"address": ADDRESS, "server": f"localhost:{imap.port}", "password": CANARY} | more


def state(conn) -> tuple:
    """Everything a connect could write: integrations, the inbox's own rows, secrets, both audits, and the code's step."""
    return tuple(conn.execute(sql).fetchall() for sql in (
        "SELECT * FROM integration", "SELECT * FROM reader_inbox", "SELECT * FROM stored_secret", "SELECT * FROM secret_log",
        "SELECT * FROM destination_log", "SELECT totp_last_counter FROM owner"))


def step(owner) -> dict:
    return next(s for s in owner.get(f"{UI}/walkthrough").json()["steps"] if s["step"] == "reader_inbox")


def failures(conn) -> int:
    return conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0]


# --- connecting -----------------------------------------------------------------------------------------------------


def test_the_readers_inbox_connects_for_one_code_with_its_login_in_the_config_and_its_password_in_loams_store(owner, app, conn, imap, syncs):
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code))
    assert r.status_code == 201, r.text
    made = r.json()
    iid = made["id"]
    assert made["config"] == {"imap_host": "localhost", "imap_port": imap.port, "imap_tls": "tls", "user": ADDRESS, "folder": "INBOX"}
    assert made["secret_refs"] == {"imap_password": f"READER_INBOX_{iid}_IMAP_PASSWORD"}
    assert (made["mailbox"], made["state"]) == (f"{ADDRESS}@localhost/INBOX", "new")  # not counted yet, nor confirmed
    row = store.get_integration(conn, iid)
    assert (row["kind"], row["name"], row["permission"], row["enabled"]) == ("reader-inbox", "Reader inbox", "read", 1)
    assert syncs == [iid]  # looked at at once
    assert CANARY in secrets._known and CANARY not in secrets._transient  # scrubbed for good by the accepted write
    assert app.state.integrations.secrets.resolve(f"READER_INBOX_{iid}_IMAP_PASSWORD") == CANARY and CANARY not in r.text
    assert [tuple(r) for r in conn.execute("SELECT name, action FROM secret_log")] == [(f"READER_INBOX_{iid}_IMAP_PASSWORD", "saved")]
    fields = conn.execute("SELECT integration_id, action, fields FROM destination_log").fetchone()
    assert tuple(fields)[:2] == (iid, "created") and {"config.imap_host", "config.user", "secret_refs.imap_password"} <= set(fields[2].split(", "))
    assert {u for u, _ in imap.commands if u} == {ADDRESS} and imap.writes() == []  # signed in, and only read
    assert any(" EXAMINE " in line.upper() for _, line in imap.commands)  # its inbox opened read-only, as the check
    assert step(owner) == {"step": "reader_inbox", "state": "waiting", "walkthrough": False}  # until you confirm it
    # one code for both writes: its step is taken, so the next change with it is refused
    assert owner.delete(INBOX).status_code == 204
    assert error(owner.post(CONNECT, json=body(imap, code=code))) == (400, "invalid_code")


def test_nothing_is_imported_or_deleted_until_you_confirm_the_mailbox_in_settings_reader(owner, app, conn, imap, syncs):
    """The guard against the wrong mailbox holds for one connected from Setup: its first look only counts."""
    imap.append("INBOX", newsletter())
    iid = owner.post(CONNECT, json=body(imap, code=owner.code())).json()["id"]
    engine.run_integration(app.state.integrations, iid, "manual")
    shown = owner.get(INBOX).json()["inbox"]
    assert (shown["state"], shown["mails"]) == ("confirm", 1)
    assert len(imap.folders["INBOX"].mails) == 1 and imap.writes() == []
    assert conn.execute("SELECT count(*) FROM item i JOIN integration_source s ON s.id = i.source_id JOIN integration g"
                        " ON g.id = s.integration_id WHERE g.kind = 'library'").fetchone()[0] == 0  # no document in the library


def test_the_login_is_the_username_else_the_address_as_typed(owner, syncs):
    """A server may tell Reader@ from reader@ (Dovecot's passwd-file, %u): loam signs in with what was typed."""
    with FakeImap({"Reader@Example.org": CANARY}) as strict:
        r = owner.post(CONNECT, json={"address": " Reader@Example.org ", "server": f"localhost:{strict.port}", "password": CANARY,
                                      "code": owner.code()})
        assert r.status_code == 201, r.text
        assert r.json()["config"]["user"] == "Reader@Example.org" and {u for u, _ in strict.commands if u} == {"Reader@Example.org"}


def test_a_username_given_is_the_login_and_changing_it_in_settings_reader_needs_a_code(owner, imap, syncs):
    r = owner.post(CONNECT, json=body(imap, username="  reader ", code=owner.code()))
    assert r.status_code == 201, r.text
    config, refs = r.json()["config"], r.json()["secret_refs"]
    assert config["user"] == "reader" and {u for u, _ in imap.commands if u} == {"reader"}
    # the gate on PUT /reading/inbox, intact: the same mailbox asks nothing, another login asks a code
    assert owner.put(INBOX, json={"config": config, "secret_refs": refs}).status_code == 200
    changed = {"config": config | {"user": "other"}, "secret_refs": refs}
    assert error(owner.put(INBOX, json=changed)) == (400, "code_required")
    assert owner.put(INBOX, json={**changed, "code": owner.code()}).status_code == 200


# --- the order of the checks, and what a refusal leaves -------------------------------------------------------------


@pytest.mark.parametrize("change, said", [
    ({"address": "reader at example.org"}, reader_inbox.CONNECT.bad_config["address"]),
    ({"server": "https://imap.example.org"}, reader_inbox.CONNECT.bad_config["imap_host"]),
    ({"server": "imap.example.org:imap"}, reader_inbox.CONNECT.bad_config["imap_host"]),
    ({"server": "imap.example.org:0"}, reader_inbox.CONNECT.bad_config["imap_host"]),
    ({"server": ""}, reader_inbox.CONNECT.bad_config["imap_host"]),
    ({"username": "reader example"}, reader_inbox.CONNECT.bad_config["user"]),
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
    ("folder", "Junk"), ("imap_tls", "starttls"), ("user", "other"), ("config", {"folder": "Junk"}),
    ("secret_refs", {"imap_password": "OTHER"}), ("permission", "read_write"), ("name", "Mine"), ("enabled", False),
])
def test_the_body_takes_nothing_but_what_the_screen_asks(owner, conn, imap, syncs, field, value):
    """Its folder, TLS and references are the Reader's settings': none can be slipped in here."""
    before = state(conn)
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code) | {field: value})
    assert error(r) == (422, "invalid") and state(conn) == before and syncs == [] and imap.commands == [] and failures(conn) == 0
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # the code still works


def test_the_reader_has_one_inbox_so_a_second_is_409_before_the_lockout_and_the_code(owner, conn, imap, syncs):
    assert owner.post(CONNECT, json=body(imap, code=owner.code())).status_code == 201
    before, said = state(conn), len(imap.commands)
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code))
    assert error(r) == (409, "exists") and "the Reader's settings" in r.json()["error"]["message"]
    assert state(conn) == before and len(imap.commands) == said and failures(conn) == 0 and syncs == [before[0][0]["id"]]
    assert owner.delete(INBOX).status_code == 204
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # unused all along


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
    name = f"READER_INBOX_{store.next_id(conn)}_IMAP_PASSWORD"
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


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]  # nothing listens once it's closed


@pytest.mark.parametrize("how, said", [
    ("refused", reader_inbox.CONNECT.refused),
    ("nothing there", api.UNREACHABLE),
    ("no TLS", reader_inbox.CONNECT.not_found),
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
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    monkeypatch.setattr(auth, "fresh_code", check)
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201


def test_a_second_inbox_made_meanwhile_is_409_exists_in_the_write_and_gives_the_code_back(owner, conn, settings, imap, syncs, monkeypatch):
    """Another request made the Reader's inbox between the first look and the write: the same 409 in words, not the
    store's refusal naming the kind."""
    check = auth.fresh_code
    accepted_then(monkeypatch, settings, lambda other, step: other.execute(
        "INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('reader-inbox', 'Reader inbox', 'read', 'x', 'x')"))
    code = owner.code()
    r = owner.post(CONNECT, json=body(imap, code=code))
    assert error(r) == (409, "exists") and r.json()["error"]["message"] == reader_inbox._exists().message
    assert syncs == [] and [k for (k,) in conn.execute("SELECT kind FROM integration")] == ["reader-inbox"]
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0 and conn.execute("SELECT count(*) FROM secret_log").fetchone()[0] == 0
    with conn:
        conn.execute("DELETE FROM integration")
    monkeypatch.setattr(auth, "fresh_code", check)
    assert owner.post(CONNECT, json=body(imap, code=code)).status_code == 201  # the code still works


def test_the_check_signs_in_with_the_connectors_read_only_clients_so_it_can_never_delete(imap, monkeypatch):
    """Test and Setup's check sign in before you confirmed anything: through clients that refuse STORE and EXPUNGE."""
    assert kind._Looking.clients == imap_smtp.Session.clients != kind.Mailbox.clients
    config = kind.ReaderInboxConfig.model_validate({"imap_host": "localhost", "imap_port": imap.port, "user": ADDRESS})
    ctx = core.Ctx(config=config, secrets=engine.Typed({"imap_password": CANARY}), http=None, now=None, timezone="UTC", warn=lambda m: None)
    box = kind._Looking(ctx)
    try:
        with pytest.raises(imap_smtp.WriteRefused):
            box.client.select("INBOX")  # the read-write open that deleting starts with
        for args in (("STORE", "1", "+FLAGS.SILENT", "(\\Deleted)"), ("EXPUNGE", "1")):
            with pytest.raises(imap_smtp.WriteRefused):
                box.client._command("UID", *args)  # the guard itself, whatever state imaplib thinks it's in
    finally:
        box.close()
    folder, _ = kind.looked_at(ctx)
    assert folder.exists == 0 and imap.writes() == [] and any(" EXAMINE " in line.upper() for _, line in imap.commands)
    # the inbox's own clients, which may delete, can't be what Test and the check sign in with: without them both still work
    monkeypatch.setattr(kind.Mailbox, "clients", (None, None))
    assert kind.looked_at(ctx)[0].exists == 0 and kind.ReaderInbox().discover(ctx) == []


def test_no_transaction_is_open_while_the_login_is_tried(owner, settings, imap, syncs, monkeypatch):
    """ADR 0061's rule: no network call inside a write. The database is free to write while the mailbox is opened."""
    took = []
    discover = kind.ReaderInbox.discover

    def probing(self, ctx):
        with closing(sqlite3.connect(settings.db_path, timeout=0, isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")  # raises "database is locked" while another connection holds a write
            other.execute("ROLLBACK")
        took.append(ctx.config.imap_host)
        return discover(self, ctx)
    monkeypatch.setattr(kind.ReaderInbox, "discover", probing)
    assert owner.post(CONNECT, json=body(imap, code=owner.code())).status_code == 201
    assert took == ["localhost"]


def test_no_value_in_any_answer_or_log_line(owner, conn, imap, syncs, caplog):
    with caplog.at_level(logging.DEBUG):
        answers = [owner.post(CONNECT, json=body(imap, code=wrong(owner.code()))),
                   owner.post(CONNECT, json=body(imap, password=CANARY + "x" * 9000, code=owner.code())),
                   owner.post(CONNECT, json=body(imap, username="nobody", code=owner.code())),
                   owner.post(CONNECT, json=body(imap, code=owner.code()))]
        iid = answers[-1].json()["id"]
        answers += [owner.get(INBOX), owner.get(f"{UI}/secrets"), owner.get(f"{UI}/walkthrough")]
    assert [a.status_code for a in answers] == [400, 422, 422, 201, 200, 200, 200]
    for a in answers:
        assert CANARY not in a.text and CANARY not in str(a.headers)
    assert CANARY not in caplog.text
    assert f"Secret READER_INBOX_{iid}_IMAP_PASSWORD saved in loam's store" in caplog.text  # by name


def test_only_the_owners_session_reaches_it(app, owner, imap, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.post("/api/v1/reading/inbox/connect", json=body(imap, code="000000")).status_code == 403  # the owner's only
    assert owner.post(f"{UI}/auth/logout").status_code == 204
    assert owner.post(CONNECT, json=body(imap, code="000000")).status_code == 401
    assert imap.commands == []


# --- deleting it ----------------------------------------------------------------------------------------------------


def test_deleting_it_removes_the_secret_loam_named_for_it_audited(owner, conn, imap, syncs, caplog):
    iid = owner.post(CONNECT, json=body(imap, code=owner.code())).json()["id"]
    with caplog.at_level(logging.WARNING, logger="loam"):
        assert owner.delete(INBOX).status_code == 204
    assert conn.execute("SELECT count(*) FROM stored_secret").fetchone()[0] == 0
    session = owner.get(f"{UI}/sessions").json()[0]["id"]
    removed = [tuple(r) for r in conn.execute("SELECT name, action, ip, session FROM secret_log WHERE action = 'removed'")]
    assert removed == [(f"READER_INBOX_{iid}_IMAP_PASSWORD", "removed", "testclient", session)]
    assert f"Secret READER_INBOX_{iid}_IMAP_PASSWORD removed in loam's store" in caplog.text
    assert step(owner)["state"] is None  # removed: left again


def test_deleting_one_set_in_settings_reader_leaves_the_secret_the_owner_named(owner, conn, imap, syncs):
    assert owner.post(f"{UI}/secrets", json={"code": owner.code(), "save": {"MY_READER_PASSWORD": CANARY}}).status_code == 200
    made = owner.put(INBOX, json={"code": owner.code(), "secret_refs": {"imap_password": "MY_READER_PASSWORD"},
                                  "config": {"imap_host": "localhost", "imap_port": imap.port, "imap_tls": "tls", "user": ADDRESS}})
    assert made.status_code == 200, made.text
    assert owner.delete(INBOX).status_code == 204
    assert [n for (n,) in conn.execute("SELECT name FROM stored_secret")] == ["MY_READER_PASSWORD"]


# --- the checklist's "The Reader's inbox" ---------------------------------------------------------------------------


def confirmed(owner, app, iid: int) -> None:
    """Its first look, then the Reader's settings, "Import and delete them" for the mailbox it counted."""
    engine.run_integration(app.state.integrations, iid, "manual")
    r = owner.post(f"{INBOX}/confirm", json={"mailbox": owner.get(INBOX).json()["inbox"]["mailbox"]})
    assert r.status_code == 200, r.text


def test_the_readers_inbox_is_on_the_checklist_only_and_done_once_confirmed_while_it_works(owner, app, conn, imap, syncs):
    steps = owner.get(f"{UI}/walkthrough").json()["steps"]
    assert [(s["step"], s["walkthrough"]) for s in steps][4] == ("reader_inbox", False) and step(owner)["state"] is None
    assert owner.put(f"{UI}/walkthrough/reader_inbox", json={"state": "skipped"}).status_code == 200
    assert step(owner)["state"] == "skipped"
    iid = owner.post(CONNECT, json=body(imap, code=owner.code())).json()["id"]
    assert step(owner)["state"] == "waiting"  # connected: nothing comes in until you confirm it in the Reader's settings
    assert owner.put(f"{UI}/walkthrough/reader_inbox", json={"state": "done"}).status_code == 200
    assert step(owner)["state"] == "waiting"  # the screen leaving it done doesn't make it so
    engine.run_integration(app.state.integrations, iid, "manual")
    assert owner.get(INBOX).json()["inbox"]["state"] == "confirm" and step(owner)["state"] == "waiting"  # counted: still yours to confirm
    confirmed(owner, app, iid)
    assert step(owner)["state"] == "done"
    with conn:  # its password refused, say: it needs you, so it's left again
        conn.execute("UPDATE integration SET health = 'needs_attention' WHERE id = ?", (iid,))
    assert step(owner)["state"] == "skipped"
    with conn:
        conn.execute("UPDATE integration SET health = 'failing' WHERE id = ?", (iid,))  # a hiccup it retries: still works
    assert step(owner)["state"] == "done"
    with conn:
        conn.execute("UPDATE integration SET enabled = 0 WHERE id = ?", (iid,))
    assert step(owner)["state"] == "skipped"  # switched off
    with conn:
        conn.execute("UPDATE integration SET enabled = 1 WHERE id = ?", (iid,))
    other = kind.ReaderInboxConfig.model_validate(owner.get(INBOX).json()["inbox"]["config"] | {"user": "reader"}).model_dump()
    refs = owner.get(INBOX).json()["inbox"]["secret_refs"]
    assert owner.put(INBOX, json={"config": other, "secret_refs": refs, "code": owner.code()}).status_code == 200
    assert step(owner)["state"] == "waiting"  # another mailbox: asked again, so waiting again


def test_confirming_it_makes_it_done_at_once_and_its_first_import_keeps_it_so(owner, app, imap, syncs):
    """As Setup's e2e goes: connected, counted, then "Import and delete them" in the Reader's settings. The confirmation
    itself makes the item done (the next GET /walkthrough), and the import run it starts doesn't undo it."""
    imap.append("INBOX", newsletter())
    iid = owner.post(CONNECT, json=body(imap, code=owner.code())).json()["id"]
    engine.run_integration(app.state.integrations, iid, "manual")
    assert (owner.get(INBOX).json()["inbox"]["state"], step(owner)["state"]) == ("confirm", "waiting")
    r = owner.post(f"{INBOX}/confirm", json={"mailbox": owner.get(INBOX).json()["inbox"]["mailbox"]})
    assert r.status_code == 200 and r.json()["state"] == "importing", r.text
    assert step(owner)["state"] == "done"  # before any import has run
    engine.run_integration(app.state.integrations, iid, "manual")
    assert imap.folders["INBOX"].mails == [] and step(owner)["state"] == "done"  # imported and deleted: still done


def test_an_instance_with_a_confirmed_readers_inbox_has_it_done_with_no_migration(tmp_path):
    with closing(db.connect(str(tmp_path / "old.db"))) as old:
        db.migrate(old)
        with old:
            old.execute("INSERT INTO integration (kind, name, permission, enabled, health, created_at, modified_at)"
                        " VALUES ('reader-inbox', 'Reader inbox', 'read', 1, 'ok', 'x', 'x')")
            old.execute("INSERT INTO reader_inbox (integration_id, mailbox, counted, counted_at, at) VALUES (1, '[]', 3, 'x', 'x')")
        assert instance.walkthrough_json(old)["steps"][4] == {"step": "reader_inbox", "state": "waiting", "walkthrough": False}
        with old:
            old.execute("UPDATE reader_inbox SET confirmed_at = 'x'")
        assert instance.walkthrough_json(old)["steps"][4] == {"step": "reader_inbox", "state": "done", "walkthrough": False}
        with old:
            old.execute("UPDATE integration SET kind = 'imap-smtp'")
        assert instance.walkthrough_json(old)["steps"][4]["state"] is None  # a mail account of yours is no Reader inbox
