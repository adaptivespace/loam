"""Forgot your password: the login page asks for a link by email, which goes to your main address only when the
address given is one of yours and loam can send mail; the answer is always the same. The link, with the 6-digit code or
a recovery code, sets a new password once, ends every session, and a mail says so."""

import dataclasses
import logging
import re
import threading
import time
from datetime import timedelta

import pytest

from conftest import BASE, cleared
from fake_channel import SECRET
from test_auth import ME, clock, conn, error, login, new_client, session, wrong  # noqa: F401 (fixtures)
from test_briefing import FakeMail, mail  # noqa: F401 (fixtures)
from loam import agents, auth, password_reset
from loam.integrations import core

REQUEST, RESET, STATUS = "/ui/api/auth/reset/request", "/ui/api/auth/reset", "/ui/api/auth/reset/status"
YOU, OTHER = "owner@example.org", "owner.at.work@example.org"  # your main address, and another of yours
NEW = "a brand new passphrase"


def sender(owner, *, main: bool = True) -> int:
    """Your chief of staff with a send grant on its own email account, your two addresses (the first your main one)."""
    r = owner.post("/ui/api/agents", json=cleared(owner, {"name": "Assistant", "scopes": ["write"]}))
    assert r.status_code == 201, r.text
    agent = r.json()["id"]
    r = owner.post("/ui/api/accounts", json={"code": owner.code(), "connector": "fakemail", "name": "assistant@", "type": "agent",
                                             "agent_id": agent, "secret_refs": {"token": "FAKE_TOKEN"}, "level": "standard"})
    assert r.status_code == 201, r.text
    account = r.json()["id"]
    assert owner.patch(f"/ui/api/accounts/{account}", json={"enabled": True}).status_code == 200
    assert owner.patch(f"/ui/api/agents/{agent}", json={"grants": [{"account_id": account, "level": "send"}]}).status_code == 200
    assert owner.put("/ui/api/agents/chief-of-staff", json={"agent_id": agent}).status_code == 200
    for address in (YOU, OTHER):
        r = owner.post("/ui/api/recipients", json={"agent_id": agents.OWNER_ID, "channel": "email", "address": address})
        assert r.status_code == 201, r.text
        if address == YOU and main:
            assert owner.patch(f"/ui/api/recipients/{r.json()['id']}", json={"main": True, "code": owner.code()}).status_code == 200
    return account


@pytest.fixture
def ready(session, mail, monkeypatch):
    """A logged-in owner whose loam can mail a link."""
    monkeypatch.setenv("FAKE_TOKEN", SECRET)
    sender(session)
    assert session.get(STATUS).json() == {"ready": True, "to": YOU, "sender": "assistant@", "why": None}
    return session


def ask(c, email: str = YOU):
    return c.post(REQUEST, json={"email": email})


def token_in(message) -> str:
    [found] = re.findall(r"https://loam\.example\.com/reset#([A-Za-z0-9_-]+)", message.body)
    return found


def link(c, mail, email: str = YOU) -> str:
    """A link asked for and mailed: its token."""
    assert ask(c, email).status_code == 202
    return token_in(mail[-1])


def reset(c, token: str, code: str = "", **override):
    return c.post(RESET, json={"token": token, "new_password": NEW, "code": code} | override)


def rows(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM password_reset ORDER BY id")]


# --- the request ---------------------------------------------------------------------------------------------------


def test_the_answer_is_the_same_for_any_address_and_only_yours_gets_a_link_at_your_main_one(ready, new_client, mail, conn):
    anon = new_client("10.0.0.2")
    answers = []
    for email in ("nobody@example.org", OTHER.upper(), "  Owner@Example.org "):
        r = ask(anon, email)
        answers.append((r.status_code, r.json(), {k: v for k, v in r.headers.items() if k not in ("date", "content-length")}))
    assert answers[0] == answers[1] == answers[2]
    assert answers[0][:2] == (202, {"message": password_reset.SENT})
    assert [m.to for m in mail] == [(YOU,), (YOU,)]  # yours, in any case: to your main address alone
    assert mail[0].subject == "Reset your loam password" and "works once" in mail[0].body
    assert [r["token_hash"] is not None for r in rows(conn)] == [False, True, True]


def test_the_answer_is_the_same_when_loam_cant_send_mail(session, new_client, mail, monkeypatch, conn):
    """No main address (or no account to send from): the same answer, no mail; Settings → Password says what's missing."""
    monkeypatch.setenv("FAKE_TOKEN", SECRET)
    anon = new_client("10.0.0.2")
    before = ask(anon)
    assert (before.status_code, before.json()) == (202, {"message": password_reset.SENT})  # nothing set up at all
    sender(session, main=False)
    r = ask(anon)
    assert (r.status_code, r.json()) == (before.status_code, before.json()) and mail == []
    assert [row["token_hash"] for row in rows(conn)] == [None, None]
    status = session.get(STATUS).json()
    assert status["ready"] is False and "main one in Settings → Addresses" in status["why"]


def test_what_a_reset_by_email_needs_is_said_in_settings(session, mail, monkeypatch, settings, app):
    monkeypatch.setenv("FAKE_TOKEN", SECRET)
    assert "chief of staff in Settings → Agents" in session.get(STATUS).json()["why"]
    account = sender(session)
    assert session.patch(f"/ui/api/accounts/{account}", json={"enabled": False}).status_code == 200
    assert session.get(STATUS).json()["why"] == "assistant@ is switched off: switch it on in Settings → Channels."
    assert session.patch(f"/ui/api/accounts/{account}", json={"enabled": True}).status_code == 200
    for public_url in ("http://loam.example.org", "http://localhost:8484", None):  # only an https address sends a link
        app.state.settings = dataclasses.replace(settings, public_url=public_url)  # this test's own app: nothing to restore
        assert session.get(STATUS).json() == {"ready": False, "to": None, "sender": None, "why": password_reset.NO_ADDRESS}
        assert "Set LOAM_PUBLIC_URL to loam’s https address" in password_reset.NO_ADDRESS


def test_without_an_https_public_address_no_link_goes_and_the_answer_is_the_same(ready, new_client, mail, settings, app, conn):
    """No LOAM_PUBLIC_URL, or one on plain http (localhost too): a link mailed would open wherever the mail is read."""
    anon = new_client("10.0.0.2")
    for public_url in (None, "http://localhost:8484"):
        app.state.settings = dataclasses.replace(settings, public_url=public_url)  # this test's own app: nothing to restore
        r = ask(anon)
        assert (r.status_code, r.json()) == (202, {"message": password_reset.SENT})
    assert mail == [] and [row["token_hash"] for row in rows(conn)] == [None, None]


def test_the_status_is_yours_alone(ready, new_client):
    r = new_client("10.0.0.2").get(STATUS)
    assert r.status_code == 401 and error(r)["code"] == "unauthenticated"


def test_only_the_tokens_hash_is_stored_and_a_newer_link_ends_the_older_one(ready, new_client, mail, conn, clock):
    anon = new_client("10.0.0.2")
    first = link(anon, mail)
    second = link(anon, mail)
    assert len(first) >= 43 and first != second  # 32 random bytes
    [a, b] = rows(conn)
    assert (a["token_hash"], b["token_hash"]) == (auth._sha256(first), auth._sha256(second))
    assert a["revoked_at"] is not None and b["revoked_at"] is None
    assert first not in str(rows(conn)) and second not in str(rows(conn))
    r = reset(anon, first, ready.code())
    assert r.status_code == 400 and error(r) == {"code": "invalid_link", "message": password_reset.INVALID}
    assert reset(anon, second, ready.code()).status_code == 200


def test_requests_are_limited_per_address_and_overall(ready, new_client, mail, clock):
    """3 an hour from one address, 10 from all: one address can't keep the link from you, ten can (the host's script then)."""
    assert (password_reset.PER_IP, password_reset.OVERALL) == (3, 10)
    one = new_client("10.0.0.2")
    for _ in range(3):
        assert ask(one).status_code == 202
    r = ask(one)
    assert r.status_code == 429 and error(r)["code"] == "rate_limited" and "60 min" in error(r)["message"]
    for ip, email in (("10.0.0.3", YOU), ("10.0.0.4", YOU), ("10.0.0.5", "nobody@example.org")):
        c = new_client(ip)
        for _ in range(3 if email == YOU else 1):
            assert ask(c, email).status_code == 202  # another address isn't held up by the first one's
    r = ask(new_client("10.0.0.6"), "nobody@example.org")
    assert r.status_code == 429 and error(r)["code"] == "rate_limited"  # all of them: ten in the hour, whatever the address
    assert len(mail) == 9
    clock.advance(minutes=61)
    assert ask(one).status_code == 202 and len(mail) == 10  # a refusal didn't count


# --- the reset -----------------------------------------------------------------------------------------------------


def test_the_link_and_a_fresh_code_set_a_new_password_end_every_session_and_a_mail_says_so(ready, new_client, mail, conn, clock, caplog):
    caplog.set_level(logging.DEBUG)
    phone = new_client("10.0.0.5")
    assert login(phone, clock, ready.totp_secret, code=ready.code()).status_code == 200
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    r = reset(anon, token, ready.code())
    assert r.status_code == 200 and r.json() == {"sessions_ended": 2} and "set-cookie" not in r.headers  # no session: you log in
    for c in (ready, phone):
        r = c.get(ME)
        assert r.status_code == 401 and error(r)["code"] == "session_revoked"
    stored = conn.execute("SELECT password_hash FROM owner").fetchone()[0]
    assert stored.startswith("$argon2id$") and NEW not in stored
    [row] = rows(conn)
    assert row["used_at"] is not None and row["revoked_at"] is None
    audit = [tuple(a) for a in conn.execute("SELECT integration_id, name, action, fields, ip, session FROM destination_log WHERE fields LIKE 'owner.password%'")]
    assert audit == [(0, "loam", "changed", "owner.password by email link", "10.0.0.2", None)]
    *_, confirmation, other = mail
    assert [confirmation.to, other.to] == [(YOU,), (OTHER,)]  # one mail to each of yours, the main one first
    assert confirmation.subject == other.subject == "Your loam password was changed" and confirmation.body == other.body
    assert confirmation.body.startswith("Your loam password was changed at ") and "(Europe/Berlin)" in confirmation.body
    assert "If this wasn’t you" in confirmation.body and "reset-password.sh" in confirmation.body

    # The token is in no log line, nor the password; the request's and the reset's are logged without them
    assert token not in caplog.text and NEW not in caplog.text
    assert "Password reset with an email link; 2 sessions ended (ip=10.0.0.2)" in caplog.text
    assert "Password reset link sent from assistant@ to your main address" in caplog.text

    clock.advance(seconds=30)
    assert login(new_client("10.0.0.6"), clock, ready.totp_secret, code=ready.code()).status_code == 401  # the old one's gone
    assert login(new_client("10.0.0.6"), clock, ready.totp_secret, password=NEW, code=ready.code()).status_code == 200


def test_the_confirmation_goes_to_every_one_of_your_addresses_even_when_the_main_one_was_changed(ready, new_client, mail):
    """Making another address your main one, and so where the link goes, takes a fresh code; should someone
    have one, the mail that says the password changed goes to every address of yours, so the ones you had still hear of it."""
    r = ready.post("/ui/api/recipients", json={"agent_id": agents.OWNER_ID, "channel": "email", "address": "thief@example.net"})
    path = f"/ui/api/recipients/{r.json()['id']}"
    assert r.status_code == 201 and ready.patch(path, json={"main": True}).status_code == 400  # a session alone: no
    assert ready.patch(path, json={"main": True, "code": ready.code()}).status_code == 200
    anon = new_client("10.0.0.2")
    assert ask(anon).status_code == 202 and mail[-1].to == ("thief@example.net",)  # the link: the main address alone
    assert reset(anon, token_in(mail[-1]), ready.code()).status_code == 200
    assert [(m.subject, m.to) for m in mail[-3:]] == [("Your loam password was changed", (a,)) for a in ("thief@example.net", OTHER, YOU)]


def test_an_address_that_cant_be_sent_to_doesnt_keep_the_confirmation_from_the_others(ready, new_client, mail, monkeypatch, caplog):
    """One mail each, so a refused address (as imap_smtp refuses one that isn't an address) is logged and skipped."""
    sent = FakeMail.send

    def refusing(self, ctx, message):
        if OTHER in message.to:  # the whole message, as imap_smtp refuses one with any recipient that isn't an address
            raise core.ConfigError(f"{OTHER!r} isn't an email address")
        return sent(self, ctx, message)

    monkeypatch.setattr(FakeMail, "send", refusing)
    anon = new_client("10.0.0.2")
    assert reset(anon, link(anon, mail), ready.code()).status_code == 200
    assert [m.to for m in mail] == [(YOU,), (YOU,)]  # the link, then the confirmation to your main address
    assert "Password changed mail not sent from assistant@ to another of your addresses" in caplog.text
    assert "Password changed mail sent from assistant@ to your main address" in caplog.text


def test_a_link_works_once(ready, new_client, mail):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    assert reset(anon, token, ready.code()).status_code == 200
    r = reset(anon, token, ready.code(), new_password="yet another passphrase")
    assert r.status_code == 400 and error(r)["code"] == "invalid_link"


def test_a_link_expires_after_thirty_minutes(ready, new_client, mail, clock, conn):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    [row] = rows(conn)
    expires = auth._parse(row["expires_at"])
    assert expires - auth._parse(row["requested_at"]) == timedelta(minutes=30)
    clock.now = expires - timedelta(seconds=1)
    assert password_reset._open_link(conn, token) == row["id"]
    r = reset(anon, token, ready.code(), new_password="short")
    assert error(r)["code"] == "weak_password"  # the rule, as setup's, before anything is checked
    clock.now = expires
    r = reset(anon, token, ready.code())
    assert r.status_code == 400 and error(r) == {"code": "invalid_link", "message": password_reset.INVALID}
    assert login(new_client("10.0.0.6"), clock, ready.totp_secret, code=ready.code()).status_code == 200  # unchanged


def test_two_factor_is_required_and_a_recovery_code_takes_the_codes_place(ready, new_client, mail, conn):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    r = reset(anon, token)  # the link alone: no
    assert r.status_code == 400 and error(r)["code"] == "code_required"
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 0  # nothing guessed
    r = reset(anon, token, recovery_code=ready.recovery_codes[4].upper())
    assert r.status_code == 200 and r.json() == {"sessions_ended": 1, "recovery_codes_left": 9}
    token = link(anon, mail)
    r = reset(anon, token, recovery_code=ready.recovery_codes[4], new_password="yet another passphrase")
    assert r.status_code == 400 and error(r)["code"] == "invalid_code"  # used


def test_wrong_codes_count_against_the_logins_lockouts_and_leave_the_link_usable(ready, new_client, mail, conn, clock):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    code = ready.code()
    for given in ({"code": wrong(code)}, {"recovery_code": "aaaa-bbbb-cccc"}):
        r = reset(anon, token, **given)
        assert r.status_code == 400 and error(r) == {"code": "invalid_code", "message": password_reset.WRONG}
    assert [tuple(r) for r in conn.execute("SELECT ip, success, recovery FROM login_attempt WHERE success = 0")] == [
        ("10.0.0.2", 0, 0), ("10.0.0.2", 0, 1)]
    clock.advance(seconds=3)  # outlast the per-failure delay (2**2 s): its code's step still in its window
    assert reset(anon, token, code).status_code == 200  # neither used the link or the code


def test_five_wrong_codes_end_the_link_and_each_counts_against_the_lockouts(ready, new_client, mail, conn, clock):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    for i in range(password_reset.WRONG_CODES):
        given = {"recovery_code": "aaaa-bbbb-cccc"} if i == 0 else {"code": wrong(ready.code())}
        r = reset(anon, token, **given)
        assert r.status_code == 400 and error(r)["code"] == "invalid_code"
        assert error(r)["message"] == (password_reset.ENDED if i == password_reset.WRONG_CODES - 1 else password_reset.WRONG)
        clock.advance(seconds=61)  # past the per-failure delay
    [row] = rows(conn)
    assert row["codes_tried"] == 5 and row["revoked_at"] is not None and row["used_at"] is None
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0 AND locked = 0").fetchone()[0] == 5
    r = reset(anon, token, ready.code())  # the right code is too late: the link has ended, and that's not counted
    assert r.status_code == 400 and error(r) == {"code": "invalid_link", "message": password_reset.INVALID}
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 5
    assert reset(anon, link(anon, mail), ready.code()).status_code == 200  # a new link works


def test_the_right_code_on_the_fifth_try_works(ready, new_client, mail, conn, clock):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    for _ in range(password_reset.WRONG_CODES - 1):
        assert error(reset(anon, token, wrong(ready.code())))["code"] == "invalid_code"
        clock.advance(seconds=61)
    assert reset(anon, token, ready.code()).status_code == 200
    [row] = rows(conn)
    assert row["codes_tried"] == 5 and row["used_at"] is not None and row["revoked_at"] is None


def test_concurrent_guesses_get_no_more_than_five_codes_checked(ready, new_client, mail, conn, monkeypatch):
    """Each try is claimed before its code is checked: twelve at once still check five, and the link ends."""
    token = link(new_client("10.0.0.2"), mail)
    clients = [new_client(f"10.0.1.{i}") for i in range(12)]  # an address each: the per-address lockout doesn't step in
    checked, guard, start = [], threading.Lock(), threading.Barrier(len(clients))
    match = auth.match_totp

    def slow(*args):
        with guard:
            checked.append(1)
        time.sleep(0.3)  # long enough that every request is past its link check while the first ones are here
        return match(*args)

    monkeypatch.setattr(auth, "match_totp", slow)
    answers, guessed = [], wrong(ready.code())

    def guess(c):
        start.wait()
        r = reset(c, token, guessed)
        with guard:
            answers.append(error(r)["code"])

    threads = [threading.Thread(target=guess, args=(c,)) for c in clients]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=60)
    assert len(answers) == 12 and len(checked) <= password_reset.WRONG_CODES
    assert answers.count("invalid_code") == len(checked) and answers.count("invalid_link") == 12 - len(checked)
    [row] = rows(conn)
    assert row["codes_tried"] == 5 and row["revoked_at"] is not None


def test_ten_wrong_codes_lock_this_address_out_of_the_reset_and_the_login(ready, new_client, mail, clock, monkeypatch):
    monkeypatch.setattr(password_reset, "PER_IP", 100)
    monkeypatch.setattr(password_reset, "OVERALL", 100)
    anon = new_client("10.0.0.2")
    for _ in range(2):  # a link ends after five: a fresh one for the next five
        token = link(anon, mail)
        for _ in range(password_reset.WRONG_CODES):
            assert reset(anon, token, wrong(ready.code())).status_code == 400
            clock.advance(seconds=61)
    r = reset(anon, link(anon, mail), ready.code())  # even the right code, with a fresh link, while locked
    assert r.status_code == 429 and error(r)["code"] == "locked"
    assert login(anon, clock, ready.totp_secret, code=ready.code()).status_code == 429


def test_without_a_link_the_reset_says_nothing_of_a_lockout(ready, new_client, mail, conn, clock):
    """Only someone with a link learns the account is locked; anyone else gets invalid_link, and adds no attempt."""
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    username = auth.get_owner(conn)["username"]
    with conn:  # someone elsewhere guessed enough to lock the account
        conn.executemany("INSERT INTO login_attempt (at, ip, username, success, locked, recovery) VALUES (?, '10.0.0.9', ?, 0, 0, 0)",
                         [(auth._iso(auth._now()), username)] * auth.ACCOUNT_LOCK_AFTER)
    r = reset(new_client("10.0.0.3"), "x" * 43, "123456")
    assert r.status_code == 400 and error(r)["code"] == "invalid_link"
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE locked = 1").fetchone()[0] == 0
    r = reset(anon, token, ready.code())  # the link's holder: locked, as at the login
    assert r.status_code == 429 and error(r)["code"] == "locked"


def test_a_password_changed_meanwhile_refuses_the_reset(ready, new_client, mail, conn, monkeypatch):
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    theirs = auth.hash_password("reset on the host meanwhile")
    hashed = auth.hash_password

    def then_reset(password):  # the answers checked on the hash read; the host's reset lands right after
        with conn:
            conn.execute("UPDATE owner SET password_hash = ?", (theirs,))
        return hashed(password)

    monkeypatch.setattr(auth, "hash_password", then_reset)
    r = reset(anon, token, ready.code())
    assert r.status_code == 409 and error(r) == {"code": "password_changed", "message": password_reset.RACED}
    assert conn.execute("SELECT password_hash FROM owner").fetchone()[0] == theirs
    assert ready.get(ME).status_code == 200  # nothing else happened either
    assert rows(conn)[0]["used_at"] is None
    assert conn.execute("SELECT count(*) FROM destination_log WHERE fields LIKE 'owner.password%'").fetchone()[0] == 0


def test_a_link_ended_meanwhile_refuses_the_reset_and_leaves_the_code_unused(ready, new_client, mail, conn, monkeypatch):
    """The code, the link and the hash in one write: a newer link landing between the checks and the write ends this
    one, and the code it claimed first is put back with the rest."""
    anon = new_client("10.0.0.2")
    token = link(anon, mail)
    hashed, code = auth.hash_password, ready.code()

    def then_newer(password):
        with conn:
            conn.execute("UPDATE password_reset SET revoked_at = 'x'")
        return hashed(password)

    monkeypatch.setattr(auth, "hash_password", then_newer)
    before = conn.execute("SELECT password_hash, totp_last_counter FROM owner").fetchone()
    r = reset(anon, token, code)
    assert r.status_code == 400 and error(r) == {"code": "invalid_link", "message": password_reset.INVALID}
    assert tuple(conn.execute("SELECT password_hash, totp_last_counter FROM owner").fetchone()) == tuple(before)
    assert ready.get(ME).status_code == 200
    monkeypatch.setattr(auth, "hash_password", hashed)
    assert reset(anon, link(anon, mail), code).status_code == 200  # the same code: it wasn't used


# --- who may ask, and from where -------------------------------------------------------------------------------------


def test_origin_is_checked_and_no_csrf_token_is_needed_as_at_the_login(ready, new_client, mail):
    anon = new_client("10.0.0.2")
    anon.headers["Origin"] = "https://evil.example"
    for r in (ask(anon), reset(anon, "x" * 43, "123456")):
        assert r.status_code == 403 and error(r)["code"] == "origin"
    assert mail == []
    anon.headers["Origin"] = BASE
    token = link(anon, mail)
    anon.headers["Origin"] = "http://testserver"  # the same host, over plain http to another computer: no password crosses it
    r = reset(anon, token, ready.code())
    assert r.status_code == 403 and error(r)["code"] == "insecure_origin"
    anon.headers["Origin"] = BASE
    assert "X-CSRF-Token" not in anon.headers and reset(anon, token, ready.code()).status_code == 200


def test_no_agent_token_reaches_it(ready, new_client, mail, mint):
    token = mint("helper")["token"]
    agent = new_client("10.0.0.7")
    agent.headers["Authorization"] = f"Bearer {token}"
    for path in ("/api/v1/auth/reset/request", "/api/v1/auth/reset"):
        assert agent.post(path, json={"email": YOU}).status_code in (403, 404, 405)
    r = agent.get(STATUS)
    assert r.status_code == 401
    r = reset(agent, token, ready.code())  # an agent's token is no link
    assert r.status_code == 400 and error(r)["code"] == "invalid_link"


def test_without_an_account_nothing_is_sent_and_no_link_works(client, mail):
    r = ask(client)
    assert (r.status_code, r.json()) == (202, {"message": password_reset.SENT}) and mail == []
    r = reset(client, "x" * 43, "123456")
    assert r.status_code == 400 and error(r)["code"] == "invalid_link"


def test_the_link_carries_the_token_as_its_fragment_never_in_a_path():
    assert password_reset.link("https://loam.example.org/", "tok") == "https://loam.example.org/reset#tok"
    assert not any(password_reset.https(u) for u in (None, "", "http://localhost:8484", "http://loam.example.org", "https://",
                                                     "https://localhost", "https://127.0.0.1:8443", "https://[::1]"))
    assert password_reset.https("https://loam.example.org")
    assert {("POST", RESET), ("POST", REQUEST)} <= auth.PUBLIC and ("GET", STATUS) not in auth.PUBLIC
    assert password_reset.RESET_TTL == timedelta(minutes=30)
