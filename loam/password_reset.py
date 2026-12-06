"""Forgot your password: the login page's "Forgot your password?" emails a single-use link to set a new one, and
two-factor still applies. The host's `reset-password.sh` stays the way back when loam can't send mail.

**The request** (POST /ui/api/auth/reset/request, public as the login is): an email address, and always the same answer,
whether it's one of yours or not and whether loam can send mail or not, so it says nothing. Only when it's one of your
own email addresses (Settings → You → Addresses, any case) does a link go out, and then only to your main one. The mail
goes the way your daily briefing does: from your chief of staff's one email account with a send grant (loam.briefing's
`_route`). It's loam's own mail, not the agent's, so the gateway's policy for agents' messages (the stop, the hourly
limit, approvals) doesn't apply to it, and it's sent after the answer, so the time taken says nothing either. At most
PER_IP requests an hour from an address, and OVERALL from all: each is a row of password_reset, refused ones aside.

**The link** is `<LOAM_PUBLIC_URL>/reset#<token>`, as the setup link is (loam.auth.setup_link): the token is the
fragment, which no browser sends, so no server's or proxy's log sees it; the page takes it out of the address bar and
sends it in the body. 32 random bytes, only their sha256 stored, compared in constant time; it works once, for
RESET_MINUTES, and a newer link ends the older ones, as do WRONG_CODES wrong codes. Only an https LOAM_PUBLIC_URL sends
one: unlike the setup link, which the installer shows on the computer loam runs on, a mail is read anywhere, and a
link to http://localhost there would hand its token to whatever answers on that port.

**The reset** (POST /ui/api/auth/reset, from https or localhost only, as setup): the token, a new password under setup's
rule, and the 6-digit code your authenticator shows now or a recovery code: a mailbox alone can't take loam. Wrong codes
count against the login's lockouts. In one write: the code and the link used, the new hash in place of the one checked
(a change that landed meanwhile refuses this one), every session ended, every other open link ended, and an audit row in
destination_log (`owner.password by email link`). Then a mail to every one of your email addresses, not the main one
alone, says it was changed.

GET /ui/api/auth/reset/status says whether a reset by email works, and what it needs when it doesn't. Settings → Password
showed it until a later change; no screen shows it now, and the endpoint is kept as it is.
"""

import logging
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import BaseModel, Field, StringConstraints

from loam import agents, auth, briefing, db, gateway, levels
from loam.auth import Code, Conn, Session, client_ip
from loam.http import ApiError
from loam.integrations import core, engine, store
from loam.secrets import audit_destination

log = logging.getLogger("loam")

RESET_MINUTES = 30
RESET_TTL = timedelta(minutes=RESET_MINUTES)
# staff-engineer: the overall limit counts every request, whatever the address, so a 429 says nothing of whose it is; the
# price is that anyone asking OVERALL times an hour, from PER_IP-limited addresses, keeps the link from you (and sends you
# at most OVERALL mails an hour) until it lapses: reset-password.sh is the way back then. Ceiling: one owner, few requests.
PER_IP = 3  # requests an hour from one address
OVERALL = 10  # and from all of them
RATE_WINDOW = timedelta(hours=1)
WRONG_CODES = 5  # codes a link takes: each try is claimed before it's checked, a wrong one counts toward the login's lockouts too
CHANNEL = "email"
NO_ADDRESS = "Set LOAM_PUBLIC_URL to loam’s https address: the link starts with it, and loam sends none without it."

SENT = f"If that’s your address, a link is on its way. It works for {RESET_MINUTES} minutes."
INVALID = ("This link doesn’t work: it was used, it expired (each works for 30 minutes), a newer one replaced it, or "
           f"{WRONG_CODES} codes were wrong. Ask for a new one on the login page.")
WRONG = "That code doesn’t match. Enter the code your authenticator shows now, or a recovery code."
CODE_NEEDED = "Enter the 6-digit code your authenticator app shows now, or a recovery code."
ENDED = (f"That code doesn’t match either. After {WRONG_CODES} wrong codes this link doesn’t work any more: ask for a new one "
         "on the login page.")
RACED = "Your password was just changed another way, so this change wasn’t made. Log in with that one, or ask for a new link."


# --- where the mail goes, and from which account ------------------------------------------------------------------


@dataclass(frozen=True)
class Route:
    """The account a reset mail goes from and your main address it goes to; `why` says what's missing when it can't go."""

    account_id: int | None = None
    sender: str | None = None  # the account's name
    to: str | None = None
    why: str | None = None


def route(conn: sqlite3.Connection, public_url: str | None) -> Route:
    """How a reset mail would go now, or why it can't: in words a person can read (GET /auth/reset/status)."""
    chief = agents.chief_of_staff(conn)
    if chief is None:
        return Route(why="Pick your chief of staff in Settings → Agents: the email goes from its email account, as your daily briefing does.")
    account_id, _, why = briefing._route(conn, chief["id"])
    if account_id is None:
        return Route(why=f"{why}. The email goes from your chief of staff’s email account, as your daily briefing does.")
    acct = agents.account(conn, account_id)
    kind = core.KINDS.get(acct["kind"])
    config = store._loads(store.get_integration(conn, account_id)["config_json"], {})
    if not acct["enabled"]:
        return Route(why=f"{acct['name']} is switched off: switch it on in Settings → Channels.")
    if "smtp_host" in getattr(getattr(kind, "Config", None), "model_fields", {}) and not config.get("smtp_host"):
        return Route(why=f"{acct['name']} has no outgoing (SMTP) server: add one in Settings → Channels.")
    main = conn.execute("SELECT address FROM recipient WHERE agent_id = ? AND channel = ? AND main = 1",
                        (agents.OWNER_ID, CHANNEL)).fetchone()
    if main is None:
        return Route(why="Make one of your email addresses your main one in Settings → Addresses: the link goes there only.")
    if not https(public_url):
        return Route(why=NO_ADDRESS)
    return Route(account_id, acct["name"], main[0])


def https(public_url: str | None) -> bool:
    """Whether a link may start with `public_url`: LOAM_PUBLIC_URL, set, on https, and not this machine (localhost
    in a mail opens whatever runs on the computer it's read on)."""
    try:
        parts = urlsplit(public_url or "")
        return parts.scheme == "https" and bool(parts.hostname) and parts.hostname not in auth.LOCAL_HOSTS
    except ValueError:
        return False


def link(public_url: str, token: str) -> str:
    """Where the browser sets the new password: the token is the fragment, as the setup link's (loam.auth.setup_link)."""
    return f"{public_url.rstrip('/')}/reset#{token}"


def _mail(env: engine.Env, way: Route, to: tuple[str, ...], subject: str, body: str, what: str) -> None:
    """A mail to each of `to`, your own addresses, main first, from the account `way` names: after the answer, on a
    connection of its own. One each, so an address that's refused doesn't stop the others, and no provider sees your
    other addresses. A failure is logged, never raised: the answer has gone. `what` names the mail in the log, which
    never holds its text."""
    with closing(env.connect()) as conn:
        acct = agents.account(conn, way.account_id)
        if acct is None:
            log.warning("%s not sent from %s: its account was deleted", what, way.sender)
            return
        for address in to:
            which = "your main address" if address == way.to else "another of your addresses"
            try:
                gateway._deliver(env, conn, acct, gateway._connector(acct), core.Message((address,), body, subject))
            except ApiError as exc:
                log.warning("%s not sent from %s to %s: %s", what, way.sender, which, exc.message)
                continue
            log.warning("%s sent from %s to %s", what, way.sender, which)


def _request_text(url: str) -> str:
    return (f"Someone asked to reset your loam password. To set a new one, open this link within {RESET_MINUTES} minutes:\n\n"
            f"{url}\n\n"
            "You’ll need the 6-digit code your authenticator app shows, or one of your recovery codes. The link works once.\n\n"
            "If you didn’t ask for this, ignore this email: your password stays as it is.\n")


def _changed_text(at: str) -> str:
    return (f"Your loam password was changed at {at} with a link from the login page. Every device was signed out.\n\n"
            "If this wasn’t you, someone has your email and your authenticator or a recovery code. On the computer loam "
            "runs on, run reset-password.sh to set a new password, then make new recovery codes in Settings → Sign-in and "
            "devices, and change your email password.\n")


# --- the request -----------------------------------------------------------------------------------------------


def _limited(conn: sqlite3.Connection, ip: str | None) -> timedelta | None:
    """How long until another request may be made, or None: PER_IP an hour from `ip`, OVERALL from all."""
    since = auth._iso(auth._now() - RATE_WINDOW)
    waits = []
    for most, where, args in ((OVERALL, "", ()), (PER_IP, " AND ip IS ?", (ip,))):
        rows = [r[0] for r in conn.execute(f"SELECT requested_at FROM password_reset WHERE requested_at > ?{where} ORDER BY id DESC",
                                           (since, *args))]
        if len(rows) >= most:
            waits.append(auth._parse(rows[most - 1]) + RATE_WINDOW - auth._now())
    return max(waits) if waits else None


def _owner_address(conn: sqlite3.Connection, given: str) -> bool:
    """Whether `given` is one of your own email addresses, in any case (as the gateway keeps them: gateway.address)."""
    return gateway.address(given) in gateway.your_addresses(conn, CHANNEL)


def request_link(conn: sqlite3.Connection, public_url: str | None, ip: str | None, email: str) -> tuple[Route, str] | None:
    """The request, recorded; the way and the link to mail, when `email` is yours and loam can send. Raises 429 over the
    rate limits, before anything is recorded."""
    token = secrets.token_urlsafe(32)
    with db.write(conn):
        wait = _limited(conn, ip)
        if wait:
            raise ApiError(429, "rate_limited", f"Too many requests for a link. Try again in {max(1, -(-int(wait.total_seconds()) // 60))} min.")
        now = auth._now()
        way = route(conn, public_url)  # whatever the address, so the time taken doesn't depend on it
        if way.why or auth.get_owner(conn) is None or not _owner_address(conn, email):
            conn.execute("INSERT INTO password_reset (requested_at, ip) VALUES (?, ?)", (auth._iso(now), ip))
            return None
        conn.execute("UPDATE password_reset SET revoked_at = ? WHERE token_hash IS NOT NULL AND used_at IS NULL AND revoked_at IS NULL",
                     (auth._iso(now),))  # a newer link ends the older ones
        conn.execute("INSERT INTO password_reset (requested_at, ip, token_hash, expires_at) VALUES (?, ?, ?, ?)",
                     (auth._iso(now), ip, auth._sha256(token), auth._iso(now + RESET_TTL)))
    return way, link(public_url, token)


# --- the reset -------------------------------------------------------------------------------------------------


def _open_link(conn: sqlite3.Connection, token: str) -> int | None:
    """The id of the open, unexpired link `token` is, or None. Every open one is compared, in constant time."""
    given, found = auth._sha256(token), None
    for row in conn.execute("SELECT id, token_hash, expires_at FROM password_reset"
                            " WHERE token_hash IS NOT NULL AND used_at IS NULL AND revoked_at IS NULL"):
        if auth._same(given, row["token_hash"]) and auth._now() < auth._parse(row["expires_at"]):
            found = row["id"]
    return found


def _reset_origin(request: Request) -> None:
    """A new password only from a page on https, or on plain http to this machine (as setup: loam.auth._secure_origin)."""
    try:
        ok = auth.secure_address(request.headers.get("origin", ""))
    except ValueError:
        ok = False
    if not ok:
        raise ApiError(403, "insecure_origin", "loam takes a new password over https only, or at http://localhost on the computer "
                                               "it runs on, so it never crosses the network unencrypted")


# --- HTTP ------------------------------------------------------------------------------------------------------

router = APIRouter()


class ResetRequest(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)]


class Reset(BaseModel):
    token: auth.Token
    new_password: Annotated[str, Field(max_length=1024)]  # hash_password's rule, in the route's own words
    code: Code = ""  # the authenticator's 6-digit code; or, in its place, as at the login,
    recovery_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] = ""  # one of the set (ADR 0052)


@router.post("/auth/reset/request", status_code=202, dependencies=[Depends(auth._same_origin)])
def post_request(body: ResetRequest, request: Request, conn: Conn, tasks: BackgroundTasks) -> dict:
    """Always SENT, whatever the address and whether loam can send mail; the mail goes after the answer."""
    ip = client_ip(request)
    out = request_link(conn, request.app.state.settings.public_url, ip, body.email)
    if out is None:
        log.info("Password reset asked for; no link sent (ip=%s)", ip)
    else:
        way, url = out
        log.warning("Password reset link made (ip=%s)", ip)
        tasks.add_task(_mail, request.app.state.integrations, way, (way.to,), "Reset your loam password", _request_text(url), "Password reset link")
    return {"message": SENT}


@router.post("/auth/reset", dependencies=[Depends(auth._same_origin), Depends(_reset_origin)])
def post_reset(body: Reset, request: Request, conn: Conn, tasks: BackgroundTasks) -> dict:
    """The new password, for the link and a fresh code or a recovery code. Every session ends: you log in again."""
    owner, ip = auth.get_owner(conn), client_ip(request)
    if owner is None:
        raise ApiError(400, "invalid_link", INVALID)
    recovery = bool(body.recovery_code)  # the page says which, as the login's does
    if not recovery and not body.code:
        raise ApiError(400, "code_required", CODE_NEEDED)  # nothing guessed: not counted
    if len(body.new_password) < auth.MIN_PASSWORD:  # before anything is checked, so this refusal says nothing of it
        raise ApiError(400, "weak_password", f"Use at least {auth.MIN_PASSWORD} characters for your new password.")
    link_id = _open_link(conn, body.token)
    if link_id is None:
        raise ApiError(400, "invalid_link", INVALID)
    # Only with a link: without one, a 429 would tell anyone that your account is locked, i.e. that someone's guessing
    auth.refuse_if_locked(conn, request)
    # The try claimed, committed, before the code is looked at: concurrent guesses each take one, so no more than
    # WRONG_CODES are ever checked against a link. None: the link was used, ended, or has had its tries.
    with conn:
        tried = conn.execute("UPDATE password_reset SET codes_tried = codes_tried + 1 WHERE id = ? AND used_at IS NULL"
                             " AND revoked_at IS NULL AND codes_tried < ? RETURNING codes_tried", (link_id, WRONG_CODES)).fetchone()
    if tried is None:
        raise ApiError(400, "invalid_link", INVALID)
    if recovery:
        found = auth._match_recovery(conn, body.recovery_code)
    else:
        secret = auth._totp_secret(request, owner)
        found = auth.match_totp(secret, body.code, owner["totp_last_counter"]) if secret else None
    if found is None:
        auth._record_attempt(conn, ip, owner["username"], success=False, recovery=recovery)
        ended = tried[0] >= WRONG_CODES
        if ended:  # its last try, wrong: the link ends (a claim would refuse it anyway; this says so in its row)
            with conn:
                conn.execute("UPDATE password_reset SET revoked_at = coalesce(revoked_at, ?) WHERE id = ?", (auth._iso(auth._now()), link_id))
        log.info("Password reset refused: wrong code (ip=%s%s)%s", ip, ", with a recovery code" if recovery else "",
                 "; the link ended" if ended else "")
        raise ApiError(400, "invalid_code", ENDED if ended else WRONG)
    new_hash = auth.hash_password(body.new_password)  # only once the answers are right, so a guess costs no hash
    now = auth._iso(auth._now())
    with db.write(conn):
        if not (auth._use_recovery(conn, found) if recovery else auth._advance(conn, found)):  # a concurrent request used it first
            raise ApiError(400, "invalid_code", WRONG)
        if conn.execute("UPDATE password_reset SET used_at = ? WHERE id = ? AND used_at IS NULL AND revoked_at IS NULL AND expires_at > ?",
                        (now, link_id, now)).rowcount != 1:
            raise ApiError(400, "invalid_link", INVALID)
        if conn.execute("UPDATE owner SET password_hash = ? WHERE id = 1 AND password_hash = ?",
                        (new_hash, owner["password_hash"])).rowcount != 1:
            raise ApiError(409, "password_changed", RACED)
        ended = conn.execute("UPDATE session SET revoked = 1 WHERE revoked = 0").rowcount
        conn.execute("UPDATE password_reset SET revoked_at = ? WHERE token_hash IS NOT NULL AND used_at IS NULL AND revoked_at IS NULL", (now,))
        audit_destination(conn, levels.OWN_ID, levels.OWN_NAME, "changed", ["owner.password by email link"], ip, None)
        way = route(conn, request.app.state.settings.public_url)
        # It holds no secret: to every one of yours, main first, so a main address changed to someone else's (which takes
        # a fresh code) doesn't keep the change from the ones you had
        everyone = (way.to, *(a for a in gateway.your_addresses(conn, CHANNEL) if a != way.to)) if way.why is None else ()
    log.warning("Password reset with an email link%s; %d session%s ended (ip=%s)", " and a recovery code" if recovery else "",
                ended, "" if ended == 1 else "s", ip)
    if way.why is None:
        settings = request.app.state.settings
        local = auth._now().astimezone(ZoneInfo(settings.timezone))
        at = f"{local.day} {local:%B %Y, %H:%M} ({settings.timezone})"
        tasks.add_task(_mail, request.app.state.integrations, way, everyone, "Your loam password was changed", _changed_text(at),
                       "Password changed mail")
    answer = {"sessions_ended": ended}
    if recovery:
        answer["recovery_codes_left"] = auth.recovery_status(conn)["left"]
    return answer


@router.get("/auth/reset/status")
def get_status(session: Session, request: Request, conn: Conn) -> dict:
    """Whether a reset by email works now, where it goes and from which account, or what it needs (no screen)."""
    way = route(conn, request.app.state.settings.public_url)
    return {"ready": way.why is None, "to": way.to, "sender": way.sender, "why": way.why}
