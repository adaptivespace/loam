"""Settings → Password: the owner's session changes the password, for the current one and a fresh 6-digit code
(or a recovery code, as at the login). Wrong answers count against the login's lockouts; every other session ends."""

import logging

from conftest import BASE, PASSWORD
from loam import auth
from loam.auth import PASSWORD_WRONG
from test_auth import ME, by_code, clock, conn, error, login, new_client, session, wrong  # noqa: F401 (fixtures)

PASSWORD_URL = "/ui/api/auth/password"
NEW = "a brand new passphrase"


def change(c, clock, **override):
    body = {"current_password": PASSWORD, "new_password": NEW, "code": clock.code(c.totp_secret)} | override
    r = c.post(PASSWORD_URL, json=body)
    if r.status_code == 200:  # this session's fresh CSRF token, as the page adopts it
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r


def attempts(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT ip, success, locked, recovery FROM login_attempt ORDER BY id")]


def test_a_new_password_for_the_current_one_and_a_fresh_code_ends_every_other_session(clock, session, new_client, conn, caplog):
    caplog.set_level(logging.INFO)
    phone = new_client("10.0.0.2")
    assert login(phone, clock, session.totp_secret).status_code == 200
    clock.advance(seconds=30)

    r = change(session, clock)
    assert r.status_code == 200 and r.json() == {"sessions_ended": 1, "csrf_token": session.headers["X-CSRF-Token"]}
    assert session.get(ME).status_code == 200  # this one stays
    r = phone.get(ME)
    assert r.status_code == 401 and error(r)["code"] == "session_revoked"  # the phone's ended, and says so

    audit = conn.execute("SELECT integration_id, name, action, fields, ip, session FROM destination_log").fetchall()
    mine = conn.execute("SELECT substr(id_hash, 1, 16) FROM session WHERE revoked = 0").fetchone()[0]
    assert [tuple(a) for a in audit] == [(0, "loam", "changed", "owner.password", "testclient", mine)]
    assert "Password changed in Settings; 1 other session ended (ip=testclient)" in caplog.text
    assert PASSWORD not in caplog.text and NEW not in caplog.text
    stored = conn.execute("SELECT password_hash FROM owner").fetchone()[0]
    assert stored.startswith("$argon2id$") and NEW not in stored

    clock.advance(seconds=30)
    other = new_client("10.0.0.3")
    assert login(other, clock, session.totp_secret).status_code == 401  # the old password is gone
    assert login(other, clock, session.totp_secret, password=NEW).status_code == 200
    assert attempts(conn)[-2:] == [("10.0.0.3", 0, 0, 0), ("10.0.0.3", 1, 0, 0)]  # the change itself isn't a login


def test_this_session_goes_on_under_a_fresh_token_and_its_old_one_ends(clock, session, new_client, conn):
    """A copy of this browser's cookie taken before the change is worth nothing after it."""
    old, old_csrf = session.cookies.get(auth.COOKIE), session.headers["X-CSRF-Token"]
    assert change(session, clock).status_code == 200
    fresh, csrf = session.cookies.get(auth.COOKIE), session.headers["X-CSRF-Token"]
    assert fresh and fresh != old and csrf != old_csrf

    copy = new_client("10.0.0.9")
    copy.cookies.set(auth.COOKIE, old)
    copy.headers["X-CSRF-Token"] = old_csrf
    r = copy.get(ME)
    assert r.status_code == 401 and error(r)["code"] == "session_revoked"

    r = session.get(ME)
    assert r.status_code == 200 and r.json()["csrf_token"] == csrf
    rows = conn.execute("SELECT id_hash FROM session WHERE revoked = 0").fetchall()
    assert [r[0] for r in rows] == [auth._sha256(fresh)]  # the only one left, which the audit row names
    assert conn.execute("SELECT session FROM destination_log").fetchone()[0] == auth._sha256(fresh)[:16]
    session.headers["X-CSRF-Token"] = old_csrf
    r = session.post("/ui/api/auth/logout")
    assert r.status_code == 403 and error(r)["code"] == "csrf"  # the old CSRF token went with the old session
    session.headers["X-CSRF-Token"] = csrf
    assert session.post("/ui/api/auth/logout").status_code == 204


def test_a_session_ended_while_its_change_ran_gets_no_fresh_one(clock, session, conn, monkeypatch):
    """Revoked (Settings → Sign-in and devices on another device) after the gate let the request in: no new token comes of it."""
    checked = auth._password_ok

    def then_revoke(stored, given):
        ok = checked(stored, given)
        with conn:
            conn.execute("UPDATE session SET revoked = 1")
        return ok

    monkeypatch.setattr(auth, "_password_ok", then_revoke)
    hashed = conn.execute("SELECT password_hash FROM owner").fetchone()[0]
    r = change(session, clock)
    assert r.status_code == 401 and error(r)["code"] == "session_revoked" and "set-cookie" not in r.headers
    assert conn.execute("SELECT password_hash FROM owner").fetchone()[0] == hashed
    assert conn.execute("SELECT count(*) FROM session WHERE revoked = 0").fetchone()[0] == 0


def test_the_code_works_once(clock, session):
    code = clock.code(session.totp_secret)
    assert change(session, clock, code=code).status_code == 200
    r = change(session, clock, current_password=NEW, new_password="yet another passphrase", code=code)
    assert r.status_code == 400 and error(r)["code"] == "invalid_credentials"


def test_a_wrong_current_password_or_code_changes_nothing_says_one_thing_and_counts(clock, session, conn):
    code = clock.code(session.totp_secret)
    for override in ({"current_password": "not my passphrase"}, {"code": wrong(code)}, {"code": "12"}):
        r = change(session, clock, **override)
        assert r.status_code == 400 and error(r) == {"code": "invalid_credentials", "message": PASSWORD_WRONG}
        assert NEW not in r.text and PASSWORD not in r.text
    assert attempts(conn)[-3:] == [("testclient", 0, 0, 0)] * 3
    clock.advance(seconds=9)  # outlast the per-failure delay (2**3 s), the code's step still in its window
    assert change(session, clock, code=code).status_code == 200  # the right code was never used up by a refusal


def test_without_a_code_it_asks_for_one_and_counts_nothing(clock, session, conn):
    before = attempts(conn)
    r = change(session, clock, code="")
    assert r.status_code == 400 and error(r)["code"] == "code_required" and "really you" in error(r)["message"]
    assert attempts(conn) == before
    assert change(session, clock).status_code == 200


def test_a_new_password_under_twelve_characters_is_refused_in_plain_words(clock, session, conn):
    before, stored = attempts(conn), conn.execute("SELECT password_hash FROM owner").fetchone()[0]
    r = change(session, clock, new_password="short pass")
    assert r.status_code == 400 and error(r) == {"code": "weak_password", "message": "Use at least 12 characters for your new password."}
    assert attempts(conn) == before  # nothing guessed
    assert conn.execute("SELECT password_hash FROM owner").fetchone()[0] == stored
    assert change(session, clock).status_code == 200  # nor was the code used


def test_a_short_new_password_is_refused_before_the_answers_are_checked(clock, session, conn):
    """Else a refusal for a short one would confirm the current password and code, with no code used, nothing counted
    and nothing audited."""
    before = attempts(conn)
    for current in (PASSWORD, "not my passphrase"):
        r = change(session, clock, current_password=current, new_password="short pass")
        assert r.status_code == 400 and error(r)["code"] == "weak_password"
    assert attempts(conn) == before
    assert conn.execute("SELECT count(*) FROM destination_log").fetchone()[0] == 0


def test_a_code_used_to_log_in_is_refused_here_and_the_other_way_round(clock, session, new_client):
    code = clock.code(session.totp_secret)
    assert login(new_client("10.0.0.4"), clock, session.totp_secret, code=code).status_code == 200
    r = change(session, clock, code=code)
    assert r.status_code == 400 and error(r)["code"] == "invalid_credentials"
    clock.advance(seconds=30)
    code = clock.code(session.totp_secret)
    assert change(session, clock, code=code).status_code == 200
    assert login(new_client("10.0.0.5"), clock, session.totp_secret, password=NEW, code=code).status_code == 401


def test_a_password_changed_meanwhile_refuses_this_change_and_keeps_that_one(clock, session, new_client, conn, monkeypatch):
    """`reset-password.sh`, or another device, changed it between this request's check and its write: the new hash
    replaces only the one checked, so this change is refused, and its code, sessions and audit are left as they were."""
    phone = new_client("10.0.0.2")
    assert login(phone, clock, session.totp_secret).status_code == 200
    clock.advance(seconds=30)
    theirs, counter = auth.hash_password("reset on the host meanwhile"), conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    checked = auth._password_ok

    def then_reset(stored, given):  # the check passes on the hash it read; the host's reset lands right after
        ok = checked(stored, given)
        with conn:
            conn.execute("UPDATE owner SET password_hash = ?", (theirs,))
        return ok

    monkeypatch.setattr(auth, "_password_ok", then_reset)
    r = change(session, clock)
    assert r.status_code == 409 and error(r) == {"code": "password_changed", "message": auth.PASSWORD_RACED}
    assert tuple(conn.execute("SELECT password_hash, totp_last_counter FROM owner").fetchone()) == (theirs, counter)
    assert phone.get(ME).status_code == 200 and session.get(ME).status_code == 200
    assert conn.execute("SELECT count(*) FROM destination_log").fetchone()[0] == 0


def test_a_recovery_code_takes_the_six_digit_codes_place_once(clock, session, new_client):
    code = session.recovery_codes[2]
    r = change(session, clock, code="", recovery_code=code.upper())
    assert r.status_code == 200 and r.json() | {"csrf_token": "…"} == {"sessions_ended": 0, "csrf_token": "…", "recovery_codes_left": 9}
    r = change(session, clock, current_password=NEW, new_password="yet another passphrase", code="", recovery_code=code)
    assert r.status_code == 400 and error(r)["code"] == "invalid_credentials"  # used
    assert by_code(new_client("10.0.0.5"), session.recovery_codes[3], password=NEW).status_code == 200


def test_wrong_answers_lock_this_address_out_of_the_change_and_the_login(clock, session, new_client):
    """One counter with the login's: a browser left open can't be used to guess the password."""
    for _ in range(10):
        assert change(session, clock, current_password="guess guess guess").status_code == 400
        clock.advance(seconds=61)
    r = change(session, clock)  # even the right answers, while locked
    assert r.status_code == 429 and error(r)["code"] == "locked"
    assert login(new_client(), clock, session.totp_secret).status_code == 429  # the same address
    assert login(new_client("10.0.0.6"), clock, session.totp_secret, password=NEW).status_code == 401  # unchanged


def test_csrf_and_origin_are_checked_as_on_any_owner_write(clock, session):
    token = session.headers.pop("X-CSRF-Token")
    r = change(session, clock)
    assert r.status_code == 403 and error(r)["code"] == "csrf"
    session.headers["X-CSRF-Token"] = token
    session.headers["Origin"] = "https://evil.example"
    r = change(session, clock)
    assert r.status_code == 403 and error(r)["code"] == "origin"
    session.headers["Origin"] = BASE
    assert change(session, clock).status_code == 200  # neither used the code up


def test_no_agent_token_reaches_it(clock, session, new_client, mint):
    token = mint()["token"]
    agent = new_client("10.0.0.7")
    agent.headers["Authorization"] = f"Bearer {token}"
    agent.totp_secret = session.totp_secret  # even with the password and the code
    r = change(agent, clock)
    assert r.status_code == 401 and error(r)["code"] == "unauthenticated"
    r = agent.post(f"/api/v1{PASSWORD_URL.removeprefix('/ui/api')}", json={"current_password": PASSWORD, "new_password": NEW})
    assert r.status_code in (403, 404, 405)
    assert change(session, clock).status_code == 200  # the code wasn't used
