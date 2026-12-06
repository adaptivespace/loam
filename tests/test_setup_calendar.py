"""Settings → Setup's calendar (ADR 0062): a link to your calendar or a calendar account, connected for one
fresh 6-digit code. The connection is checked with what was typed before anything is saved, and a failure is said in
plain words; then the secrets, the integration and both audits are one write. The checklist's "Your calendar" is done
while a calendar works, read at each answer, and the walkthrough after a login never opens it."""

import logging
import re
import sqlite3
import threading
from contextlib import closing

import httpx
import pytest

from test_destination_gate import error, wrong
from test_integrations import SECRET_URL, CalDavRemote, IcsRemote
from test_mcp import bearer
from test_secrets import FakeInfisical
from test_secrets_api import accepted_then, infisical
from loam import auth, db, instance, secrets, secrets_api
from loam.integrations import api, store

UI = "/ui/api"
CONNECT = f"{UI}/integrations/connect"
CANARY = "app-password-CANARY-q7Zr2xVb9LmT4wPs"  # a password no other test or fixture has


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
def feed(monkeypatch, app) -> IcsRemote:
    r = IcsRemote(monkeypatch)
    app.state.integrations.transport = r.transport
    return r


@pytest.fixture
def dav(monkeypatch, app) -> CalDavRemote:
    r = CalDavRemote(monkeypatch)
    app.state.integrations.transport = r.transport
    return r


LINK = {"kind": "ics", "values": {"url": SECRET_URL}}
ACCOUNT = {"kind": "caldav", "config": {"url": "https://dav.test/", "username": "owner@example.org"}, "values": {"password": CANARY}}


@pytest.fixture
def both(app, dav, feed):
    """The calendar account's server and the link's, side by side: dav.test is the account's."""
    app.state.integrations.transport = httpx.MockTransport(
        lambda request: (dav if request.url.host == "dav.test" else feed).transport.handle_request(request))


def state(conn) -> tuple:
    """Everything a connect could write: integrations, their sources, secrets, both audits, and the code's step."""
    return tuple(conn.execute(sql).fetchall() for sql in (
        "SELECT * FROM integration", "SELECT * FROM integration_source", "SELECT * FROM stored_secret", "SELECT * FROM secret_log",
        "SELECT * FROM destination_log", "SELECT totp_last_counter FROM owner"))


def calendar(owner) -> dict:
    return next(s for s in owner.get(f"{UI}/walkthrough").json()["steps"] if s["step"] == "calendar")


# --- connecting -----------------------------------------------------------------------------------------------------


def test_a_link_to_your_calendar_connects_for_one_code_and_syncs(owner, app, conn, feed, syncs):
    code = owner.code()
    r = owner.post(CONNECT, json={**LINK, "code": code})
    assert r.status_code == 201, r.text
    made = r.json()
    iid = made["id"]
    assert (made["kind"], made["name"], made["permission"], made["enabled"]) == ("ics", "Work (synthetic)", "read", True)
    assert made["secret_refs"] == {"url": f"ICS_{iid}_URL"} and [s["name"] for s in made["sources"]] == ["Work (synthetic)"]
    assert syncs == [iid]  # its first sync, at once
    assert app.state.integrations.secrets.resolve(f"ICS_{iid}_URL") == SECRET_URL  # in loam's store, as typed
    assert [tuple(r) for r in conn.execute("SELECT name, action FROM secret_log")] == [(f"ICS_{iid}_URL", "saved")]
    assert [tuple(r) for r in conn.execute("SELECT integration_id, action, fields FROM destination_log")] == [(iid, "created", "secret_refs.url")]
    assert SECRET_URL not in r.text and "SUPERSECRET" not in r.text
    assert calendar(owner)["state"] == "done"
    # one code for both writes: its step is taken, so a second change with it is refused
    assert error(owner.post(CONNECT, json={**LINK, "code": code})) == (400, "invalid_code")


def test_a_calendar_account_keeps_its_username_in_the_config_and_its_password_in_the_store(owner, app, conn, dav, syncs):
    """The owner, 2026-11-27: a username isn't a secret. It's config, where the gate still asks a code to change it."""
    r = owner.post(CONNECT, json={**ACCOUNT, "code": owner.code()})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    # scrubbed for good by the accepted write itself (before resolve below, which would remember it too)
    assert CANARY in secrets._known and CANARY not in secrets._transient
    assert r.json()["secret_refs"] == {"password": f"CALDAV_{iid}_PASSWORD"} and r.json()["permission"] == "read"
    assert (r.json()["name"], r.json()["config"]) == ("Work", {"url": "https://dav.test/", "username": "owner@example.org"})
    assert [n for (n,) in conn.execute("SELECT name FROM secret_log")] == [f"CALDAV_{iid}_PASSWORD"]
    assert conn.execute("SELECT fields FROM destination_log").fetchone()[0] == "config.url, config.username, secret_refs.password"
    assert app.state.integrations.secrets.resolve(f"CALDAV_{iid}_PASSWORD") == CANARY and CANARY not in r.text
    assert syncs == [iid]
    # the username is where it connects as: changing it needs a code, as the server does
    changed = {"config": {"url": "https://dav.test/", "username": "other@example.org"}}
    assert error(owner.patch(f"{UI}/integrations/{iid}", json=changed)) == (400, "code_required")
    assert owner.patch(f"{UI}/integrations/{iid}", json={**changed, "code": owner.code()}).status_code == 200


def test_let_loam_add_events_too_makes_it_writable_and_a_link_can_only_read(owner, conn, both, syncs):
    r = owner.post(CONNECT, json={**ACCOUNT, "permission": "read_write", "code": owner.code()})
    assert r.status_code == 201, r.text
    assert r.json()["permission"] == "read_write" and r.json()["sources"][0]["writable"] is True
    before = state(conn)
    refused = owner.post(CONNECT, json={**LINK, "permission": "read_write", "code": owner.code()})
    assert error(refused) == (422, "invalid") and refused.json()["error"]["message"] == "the ics kind can only read"
    assert state(conn)[:-1] == before[:-1]


def test_a_calendar_account_made_before_with_its_username_as_a_secret_still_works(owner, app, dav, syncs):
    """Settings → Sources' way, and every CalDAV integration made before 2026-11-27: both as references."""
    made = owner.post(f"{UI}/integrations", json={**CalDavRemote.body, "name": "Personal", "code": owner.code()})
    assert made.status_code == 201, made.text
    assert made.json()["secret_refs"] == {"username": "TEST_CALDAV_USER", "password": "TEST_CALDAV_PASSWORD"}
    found = owner.post(f"{UI}/integrations/{made.json()['id']}/discover")
    assert found.status_code == 200 and [s["name"] for s in found.json()["sources"]] == ["Work"]
    assert owner.post(f"{UI}/integrations", json={**CalDavRemote.body, "name": "No user", "secret_refs": {"password": "TEST_CALDAV_PASSWORD"},
                                                  "code": owner.code()}).status_code == 422  # without a username anywhere


def test_the_names_follow_the_integrations_id_which_is_never_reused(owner, conn, feed, syncs):
    first = owner.post(CONNECT, json={**LINK, "code": owner.code()}).json()["id"]
    assert owner.delete(f"{UI}/integrations/{first}").status_code == 204
    second = owner.post(CONNECT, json={**LINK, "code": owner.code()})
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first + 1 and second.json()["secret_refs"] == {"url": f"ICS_{first + 1}_URL"}
    assert secrets_api.secret_name("reader-inbox", 7, "imap_password") == "READER_INBOX_7_IMAP_PASSWORD"


def test_a_calendar_apps_webcal_link_is_its_https_one(owner, app, feed, syncs):
    r = owner.post(CONNECT, json={"kind": "ics", "values": {"url": " webcal" + SECRET_URL.removeprefix("https") + " "}, "code": owner.code()})
    assert r.status_code == 201, r.text
    assert app.state.integrations.secrets.resolve(r.json()["secret_refs"]["url"]) == SECRET_URL


# --- the order of the checks, and what a refusal leaves -------------------------------------------------------------


@pytest.mark.parametrize("body, said", [
    ({"kind": "vault", "values": {"token": "x" * 20}}, "loam connects only caldav or ics here"),
    ({"kind": "ics", "values": {}}, "The ics kind takes url here"),
    ({"kind": "caldav", "config": {"url": "https://dav.test/"}, "values": {"password": CANARY}}, "The username: loam needs it, at most 256 characters"),
    ({**ACCOUNT, "config": {"url": "https://dav.test/", "username": "  "}}, "The username: loam needs it, at most 256 characters"),
    ({**ACCOUNT, "values": {"username": "owner@example.org", "password": CANARY}}, "The caldav kind takes password here"),
    ({"kind": "ics", "values": {"url": "my calendar"}}, "The link: that isn't a link. A calendar's starts with https:// or webcal://"),
    ({"kind": "ics", "values": {"url": "http://calendar.example.org/private-abc123/basic.ics"}},
     "The link: it has to start with https:// (plain http only for a calendar on this machine or your own network)"),
    ({**ACCOUNT, "config": {"url": "http://dav.example.org/", "username": "owner@example.org"}}, api.CONNECTABLE["caldav"].bad_config["url"]),
    ({**ACCOUNT, "values": {"password": "short"}}, "The password: that's too short to be a secret. loam takes 6 characters or more"),
])
def test_a_mistake_in_the_request_is_named_before_the_lockout_and_the_code(owner, conn, dav, syncs, body, said):
    before = state(conn)
    code = owner.code()
    r = owner.post(CONNECT, json={**body, "code": code})
    assert error(r) == (422, "invalid") and r.json()["error"]["message"] == said
    assert CANARY not in r.text and state(conn) == before and syncs == [] and dav.calls == 0
    assert owner.post(CONNECT, json={**ACCOUNT, "code": code}).status_code == 201  # the code still works


def test_the_lockout_comes_before_the_names_and_the_code(owner, conn, feed, syncs, monkeypatch):
    asked = []
    monkeypatch.setattr(secrets.SecretStore, "elsewhere", lambda self, name: asked.append(name))
    for _ in range(auth.IP_LOCK_AFTER):
        with conn:
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)", (auth._iso(auth._now()),))
    before = state(conn)
    assert error(owner.post(CONNECT, json={**LINK, "code": owner.code()})) == (429, "locked")
    assert error(owner.post(CONNECT, json=LINK)) == (429, "locked")  # without a code too
    assert asked == [] and feed.calls == 0 and state(conn) == before and syncs == [] and secrets._known == set()


def test_a_name_set_on_the_computer_loam_runs_on_is_409_and_an_outage_503_before_the_code(owner, app, settings, conn, feed, syncs, monkeypatch):
    before = state(conn)
    code = owner.code()
    monkeypatch.setenv(f"ICS_{store.next_id(conn)}_URL", "https://cal.example.org/other.ics")
    r = owner.post(CONNECT, json={**LINK, "code": code})
    assert error(r) == (409, "secret_elsewhere") and "the environment" in r.json()["error"]["message"]
    monkeypatch.delenv(f"ICS_{store.next_id(conn)}_URL")
    infisical(app, settings, FakeInfisical({}, down=True))
    assert error(owner.post(CONNECT, json={**LINK, "code": code})) == (503, "secrets_unavailable")
    assert state(conn) == before and syncs == [] and feed.calls == 0 and secrets._known == set()
    infisical(app, settings, FakeInfisical({}))
    assert owner.post(CONNECT, json={**LINK, "code": code}).status_code == 201  # unused all along


def test_a_name_saved_in_loam_already_is_409_before_the_code(owner, conn, feed, syncs):
    name = f"ICS_{store.next_id(conn)}_URL"
    assert owner.post(f"{UI}/secrets", json={"code": owner.code(), "save": {name: "https://cal.example.org/mine.ics"}}).status_code == 200
    before = state(conn)
    r = owner.post(CONNECT, json={**LINK, "code": owner.code()})
    assert error(r) == (409, "secret_taken") and name in r.json()["error"]["message"]
    assert state(conn) == before and feed.calls == 0


def test_no_code_asks_for_one_uncounted_and_a_wrong_one_is_counted_and_tries_nothing(owner, conn, feed, syncs):
    before = state(conn)
    assert error(owner.post(CONNECT, json=LINK)) == (400, "code_required")
    assert error(owner.post(CONNECT, json={**LINK, "code": wrong(owner.code())})) == (400, "invalid_code")
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 1  # the wrong one only
    assert state(conn) == before and syncs == [] and feed.calls == 0  # the connection never tried
    assert secrets._known == set()  # a refused code never grows the scrub set


@pytest.mark.parametrize("remote, fail, said", [
    ("dav", lambda r: r.unauthorized(), api.CONNECTABLE["caldav"].refused),
    ("dav", lambda r: r.timeout(), api.UNREACHABLE),
    ("dav", lambda r: setattr(r, "fail", httpx.ConnectError("refused")), api.UNREACHABLE),
    ("dav", lambda r: r.server_error(), api.CONNECTABLE["caldav"].not_found),
    ("feed", lambda r: r.unauthorized(), api.CONNECTABLE["ics"].refused),
    ("feed", lambda r: setattr(r, "status", 404), api.CONNECTABLE["ics"].not_found),
    ("feed", lambda r: setattr(r, "text", "<html>Sign in</html>"), api.CONNECTABLE["ics"].not_found),
])
def test_a_failed_check_says_why_in_plain_words_writes_nothing_and_leaves_the_code(request, owner, conn, syncs, remote, fail, said, caplog):
    r = request.getfixturevalue(remote)
    body, text = (ACCOUNT, None) if remote == "dav" else (LINK, r.text)
    fail(r)
    before = state(conn)
    code = owner.code()
    with caplog.at_level(logging.DEBUG):
        refused = owner.post(CONNECT, json={**body, "code": code})
    assert error(refused) == (422, "check_failed") and refused.json()["error"]["message"] == said
    assert not re.search(r"\b[1-5]\d\d\b|HTTP", said)  # never a status
    assert state(conn) == before and syncs == []
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 1  # counted, as a wrong code
    secret = CANARY if remote == "dav" else SECRET_URL
    assert secret not in secrets._known and secret in secrets._transient  # scrubbed while it was checked, not for good
    for value in (CANARY, SECRET_URL, "SUPERSECRET"):
        assert value not in refused.text and value not in caplog.text
    r.fail, r.status = None, 200
    if text is not None:
        r.text = text
    assert owner.post(CONNECT, json={**body, "code": code}).status_code == 201  # fixed and sent again: the same code


def test_a_code_another_request_claimed_meanwhile_writes_nothing(owner, conn, settings, feed, syncs, monkeypatch):
    before = state(conn)
    accepted_then(monkeypatch, settings, lambda other, step: other.execute("UPDATE owner SET totp_last_counter = ?", (step,)))
    assert error(owner.post(CONNECT, json={**LINK, "code": owner.code()})) == (400, "invalid_code")
    assert state(conn)[:-1] == before[:-1] and syncs == []


def test_another_integration_made_meanwhile_is_409_and_gives_the_code_back(owner, conn, settings, feed, syncs, monkeypatch):
    check = auth.fresh_code
    accepted_then(monkeypatch, settings, lambda other, step: other.execute(
        "INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'Other', 'read', 'x', 'x')"))
    code = owner.code()
    before = state(conn)
    r = owner.post(CONNECT, json={**LINK, "code": code})
    assert error(r) == (409, "conflict") and r.json()["error"]["message"].endswith("Connect again")
    after = state(conn)
    assert [row["name"] for row in after[0]] == ["Other"] and after[1:] == before[1:] and syncs == []  # only the other one
    monkeypatch.setattr(auth, "fresh_code", check)
    assert owner.post(CONNECT, json={**LINK, "code": code}).status_code == 201


def test_a_write_that_fails_after_the_code_leaves_it_usable(owner, conn, feed, syncs, monkeypatch):
    upsert = store.upsert_sources

    def broken(*args, **kwargs):
        raise store.Invalid("the write broke")
    monkeypatch.setattr(store, "upsert_sources", broken)
    code = owner.code()
    before = state(conn)
    assert error(owner.post(CONNECT, json={**LINK, "code": code})) == (422, "invalid")
    assert state(conn) == before and syncs == []
    monkeypatch.setattr(store, "upsert_sources", upsert)
    assert owner.post(CONNECT, json={**LINK, "code": code}).status_code == 201


def test_no_value_in_any_answer_or_log_line(owner, conn, dav, syncs, caplog):
    with caplog.at_level(logging.DEBUG):
        answers = [owner.post(CONNECT, json={**ACCOUNT, "code": wrong(owner.code())}),
                   owner.post(CONNECT, json={**ACCOUNT, "values": {"password": CANARY + "x" * 9000}, "code": owner.code()})]
        dav.unauthorized()
        answers.append(owner.post(CONNECT, json={**ACCOUNT, "code": owner.code()}))
        dav.status = 200
        answers.append(owner.post(CONNECT, json={**ACCOUNT, "code": owner.code()}))
        iid = answers[-1].json()["id"]
        answers += [owner.get(f"{UI}/integrations/{iid}"), owner.get(f"{UI}/secrets"), owner.get(f"{UI}/walkthrough")]
    assert [a.status_code for a in answers] == [400, 422, 422, 201, 200, 200, 200]
    for a in answers:
        assert CANARY not in a.text and CANARY not in str(a.headers)
    assert CANARY not in caplog.text
    assert f"Secret CALDAV_{iid}_PASSWORD saved in loam's store" in caplog.text  # by name
    assert secrets.scrub(f"x {CANARY} y") == f"x {secrets.REDACTED} y"  # remembered once the code was accepted


def test_only_the_owners_session_reaches_it(app, owner, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.post("/api/v1/integrations/connect", json={**LINK, "code": "000000"}).status_code == 403  # the owner's only
    assert owner.post(f"{UI}/auth/logout").status_code == 204
    assert owner.post(CONNECT, json={**LINK, "code": "000000"}).status_code == 401


# --- the checklist's "Your calendar" --------------------------------------------------------------------------------


def test_your_calendar_is_on_the_checklist_only_and_done_while_a_calendar_works(owner, conn, syncs):
    steps = owner.get(f"{UI}/walkthrough").json()["steps"]
    assert [(s["step"], s["state"], s["walkthrough"]) for s in steps] == [
        ("about_you", None, True), ("first_goal", None, True), ("calendar", None, False), ("mail", None, False), ("reader_inbox", None, False),
        ("notes", None, False), ("agents", "unavailable", False), ("backups", "unavailable", False)]
    assert owner.put(f"{UI}/walkthrough/calendar", json={"state": "skipped"}).json()["steps"][2]["state"] == "skipped"

    # The owner's way, from Settings → Sources, with the link in the environment: switched off, it doesn't count yet
    made = owner.post(f"{UI}/integrations", json={**IcsRemote.body, "name": "Work", "code": owner.code()})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    assert calendar(owner)["state"] == "skipped"
    owner.patch(f"{UI}/integrations/{iid}", json={"enabled": True})
    assert calendar(owner)["state"] == "done"
    with conn:  # its password refused, say: it needs you, so it's left again
        conn.execute("UPDATE integration SET health = 'needs_attention' WHERE id = ?", (iid,))
    assert calendar(owner)["state"] == "skipped"
    with conn:
        conn.execute("UPDATE integration SET health = 'failing' WHERE id = ?", (iid,))  # a hiccup it retries: still works
    assert calendar(owner)["state"] == "done"
    owner.put(f"{UI}/walkthrough/calendar", json={"state": "skipped"})  # skipped again while it works: still done
    assert calendar(owner)["state"] == "done"
    assert owner.delete(f"{UI}/integrations/{iid}").status_code == 204
    assert calendar(owner)["state"] == "skipped"  # removed: left again, with no row of its own to clear


def test_an_instance_with_calendars_has_it_done_with_no_migration(tmp_path):
    with closing(db.connect(str(tmp_path / "old.db"))) as old:
        db.migrate(old)
        with old:
            old.execute("INSERT INTO integration (kind, name, permission, enabled, health, created_at, modified_at)"
                        " VALUES ('caldav', 'Home', 'read_write', 1, 'ok', 'x', 'x')")
        assert old.execute("SELECT count(*) FROM walkthrough_step WHERE step = 'calendar'").fetchone()[0] == 0
        assert instance.walkthrough_json(old)["steps"][2] == {"step": "calendar", "state": "done", "walkthrough": False}
        with old:
            old.execute("INSERT INTO integration (kind, name, permission, enabled, health, created_at, modified_at)"
                        " VALUES ('vault', 'Notes', 'read', 1, 'ok', 'x', 'x')")
            old.execute("DELETE FROM integration WHERE kind = 'caldav'")
        assert instance.walkthrough_json(old)["steps"][2]["state"] is None  # a vault is no calendar


def test_each_failed_check_counts_against_the_lockouts(owner, conn, dav, syncs):
    """One code mustn't buy unlimited tries at a password elsewhere: each failed check counts as a wrong code would, so
    the login's lockouts stop the next (its growing delay after IP_DELAY_AFTER failures, its 15 minutes after
    IP_LOCK_AFTER), before any check, with the code still unused."""
    dav.unauthorized()
    code = owner.code()
    for _ in range(auth.IP_DELAY_AFTER):
        assert error(owner.post(CONNECT, json={**ACCOUNT, "code": code})) == (422, "check_failed")
    calls = dav.calls
    assert error(owner.post(CONNECT, json={**ACCOUNT, "code": code})) == (429, "locked")
    assert dav.calls == calls and conn.execute("SELECT count(*) FROM integration").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0 AND locked = 0").fetchone()[0] == auth.IP_DELAY_AFTER
    with conn:  # the failures up to the 15-minute lock, as a burst of them would leave
        for _ in range(auth.IP_LOCK_AFTER - auth.IP_DELAY_AFTER):
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)", (auth._iso(auth._now()),))
    wait = owner.post(CONNECT, json={**ACCOUNT, "code": code})
    assert error(wait) == (429, "locked") and "15 min" in wait.json()["error"]["message"] and dav.calls == calls


def test_no_transaction_is_open_while_the_connection_is_checked(owner, settings, app, feed, syncs):
    """ADR 0061's rule: no network call inside a write. Each request the check makes finds the database free to write."""
    took = []

    def handler(request: httpx.Request) -> httpx.Response:
        with closing(sqlite3.connect(settings.db_path, timeout=0, isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")  # raises "database is locked" while another connection holds a write
            other.execute("ROLLBACK")
        took.append(request.url.host)
        return feed._handle(request)
    app.state.integrations.transport = httpx.MockTransport(handler)
    assert owner.post(CONNECT, json={**LINK, "code": owner.code()}).status_code == 201
    assert took


def test_two_checks_at_once_at_most_the_third_is_busy_and_keeps_the_code(owner, conn, feed, syncs, monkeypatch):
    full = threading.BoundedSemaphore(2)
    full.acquire(), full.acquire()  # two checks running elsewhere
    monkeypatch.setattr(secrets_api, "_CHECKS", full)
    code = owner.code()
    before = state(conn)
    assert error(owner.post(CONNECT, json={**LINK, "code": code})) == (429, "busy")
    assert state(conn) == before and feed.calls == 0
    full.release()
    assert owner.post(CONNECT, json={**LINK, "code": code}).status_code == 201


def test_deleting_it_removes_the_secrets_loam_named_for_it_audited(owner, conn, both, syncs, caplog):
    account = owner.post(CONNECT, json={**ACCOUNT, "code": owner.code()}).json()
    link = owner.post(CONNECT, json={**LINK, "code": owner.code()}).json()
    shared = link["secret_refs"]["url"]  # named by another integration too, by hand: it stays while that one does
    other = owner.post(f"{UI}/integrations", json={"kind": "ics", "name": "Same feed", "secret_refs": {"url": shared}, "code": owner.code()})
    assert other.status_code == 201, other.text
    with caplog.at_level(logging.WARNING, logger="loam"):
        assert owner.delete(f"{UI}/integrations/{account['id']}").status_code == 204
        assert owner.delete(f"{UI}/integrations/{link['id']}").status_code == 204
    assert [n for (n,) in conn.execute("SELECT name FROM stored_secret")] == [shared]
    session = owner.get(f"{UI}/sessions").json()[0]["id"]
    removed = [tuple(r) for r in conn.execute("SELECT name, action, ip, session FROM secret_log WHERE action = 'removed'")]
    assert removed == [(f"CALDAV_{account['id']}_PASSWORD", "removed", "testclient", session)]
    assert f"Secret CALDAV_{account['id']}_PASSWORD removed in loam's store" in caplog.text
    # staff-engineer: loam forgets only what it named for the integration deleted. One the owner pointed another at by
    # hand stays when that one goes too, listed in Settings → Secrets as used by nothing, to remove there.
    assert owner.delete(f"{UI}/integrations/{other.json()['id']}").status_code == 204
    assert [n for (n,) in conn.execute("SELECT name FROM stored_secret")] == [shared]


def test_deleting_one_made_in_sources_leaves_the_secrets_the_owner_named(owner, conn, syncs):
    assert owner.post(f"{UI}/secrets", json={"code": owner.code(), "save": {"MY_FEED": "https://cal.example.org/mine.ics"}}).status_code == 200
    made = owner.post(f"{UI}/integrations", json={"kind": "ics", "name": "Mine", "secret_refs": {"url": "MY_FEED"}, "code": owner.code()})
    assert owner.delete(f"{UI}/integrations/{made.json()['id']}").status_code == 204
    assert [n for (n,) in conn.execute("SELECT name FROM stored_secret")] == ["MY_FEED"]
