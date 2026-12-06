"""loam holds the Microsoft login of each Outlook.com account (ADR 0023), as it holds Granola's (ADR 0021).

Outlook.com takes no passwords over IMAP and SMTP, only OAuth2 tokens (SASL XOAUTH2, loam.integrations.imap_smtp).
loam signs in with Microsoft's device code flow on the `consumers` endpoint (personal accounts): it prints an address
and a code, you sign in there in any browser, and loam polls the token endpoint until you did. No callback, no client
secret, ever: the client is your app registration (its application id in the account's config, not a secret), set up
as a public client for personal Microsoft accounts (docs/OPERATIONS.md I8). Scopes: `offline_access` (a refresh token), `openid
profile` (whom you signed in as), IMAP.AccessAsUser.All, and SMTP.Send only for an account that sends.

The login is one row per account, `login:<integration id>` (logins.name), refreshed as loam.logins refreshes every
login loam holds: under a lock per account across processes, stored by compare and swap before its token is used, each
refresh token taken as single use (Microsoft hands a new one with each refresh; its docs say the old one isn't revoked,
loam doesn't rely on that). It goes when the account is deleted. Microsoft's own words never reach a message: only its
error codes (AADSTS…), which say what to fix.
"""

import base64
import json
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from cryptography.fernet import Fernet

from loam import auth, db, logins
from loam.integrations import core, store
from loam.integrations.imap_smtp import EXPIRED, ImapSmtpConfig
from loam.secrets import remember_for

AUTHORITY = "https://login.microsoftonline.com/consumers/oauth2/v2.0"  # personal accounts only: Outlook.com, Hotmail, Live
DEVICECODE, TOKEN = f"{AUTHORITY}/devicecode", f"{AUTHORITY}/token"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
IMAP, SMTP = "https://outlook.office.com/IMAP.AccessAsUser.All", "https://outlook.office.com/SMTP.Send"
MISSING = "loam holds no Microsoft sign-in for this account; scripts/outlook-mail-login.sh signs in"
GUIDE = "docs/OPERATIONS.md I8"
# What Microsoft's error codes mean for you (learn.microsoft.com/entra/identity-platform/reference-error-codes).
WHY = {
    700016: f"Microsoft doesn't know the application (client) id on the account page: copy it again from the app's Overview ({GUIDE})",
    7000218: f"the app registration doesn't allow public client flows: Authentication → Allow public client flows → Yes ({GUIDE})",
    9002332: f"the app registration is for work or school accounts only: it must allow personal Microsoft accounts ({GUIDE})",
    70011: "Microsoft refused the permissions loam asks for (IMAP, SMTP)",
    65004: "you declined loam's request at Microsoft",
}


class LoginError(Exception):
    """The sign-in didn't complete; the message says why and is safe to show."""


def config(row: sqlite3.Row) -> ImapSmtpConfig:
    """An Outlook.com account's settings, or LoginError for any other integration."""
    cfg = row["kind"] == "imap-smtp" and ImapSmtpConfig.model_validate(json.loads(row["config_json"] or "{}"))
    if not cfg or cfg.auth != "microsoft":
        raise LoginError(f"{row['name']} isn't an Outlook.com account (its sign-in isn't Microsoft)")
    return cfg


def scope(cfg: ImapSmtpConfig) -> str:
    """What the sign-in asks for: SMTP.Send only when the account sends (a `yours` account never does)."""
    return " ".join(["offline_access", "openid", "profile", IMAP] + ([SMTP] if cfg.smtp_host else []))


def _same(conn: sqlite3.Connection, integration_id: int, cfg: ImapSmtpConfig) -> bool:
    """Whether the account is still there, signing in with the same app as the same address."""
    row = conn.execute("SELECT * FROM integration WHERE id = ?", (integration_id,)).fetchone()
    try:
        now = row and config(row)
    except (LoginError, ValueError):
        return False
    return bool(now) and (now.client_id, now.addresses[0]) == (cfg.client_id, cfg.addresses[0])


def _seconds(value, default: int, cap: int) -> int:
    """A number of seconds in Microsoft's answer, as loam takes it: whole, between 1 and `cap`, else `default`."""
    try:
        return min(max(int(value), 1), cap)
    except (TypeError, ValueError):
        return default


def _why(body: dict, status: int) -> str:
    """Microsoft's refusal in loam's words: its error codes only, never its text."""
    codes = [c for c in body.get("error_codes") or [] if isinstance(c, int)]
    for code in codes:
        if code in WHY:
            return WHY[code]
    if body.get("error") == "invalid_client":
        return WHY[7000218]
    return f"Microsoft refused the sign-in (HTTP {status}{''.join(f', AADSTS{c}' for c in codes[:3])})"


def _user(id_token: str | None) -> str | None:
    """Whom you signed in as, from the id token's claims (shown, never trusted: it came from Microsoft over TLS)."""
    try:
        payload = id_token.split(".")[1]
        name = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("preferred_username")
        return name if isinstance(name, str) else None
    except (AttributeError, IndexError, ValueError):
        return None


def _from_tokens(tokens: dict, previous: dict, now: datetime) -> dict:
    """A login from a token answer. A refresh that answers no new refresh token leaves the old one in use."""
    refresh = tokens.get("refresh_token") or previous.get("refresh")
    if not isinstance(tokens.get("access_token"), str) or not isinstance(refresh, str):
        raise LoginError("Microsoft's answer had no refresh token (offline_access), so loam couldn't keep the login")
    value = previous | {"access": tokens["access_token"], "refresh": refresh,
                        "expires_at": (now + timedelta(seconds=_seconds(tokens.get("expires_in"), 3600, 86400))).isoformat(),
                        "user": _user(tokens.get("id_token")) or previous.get("user")}
    logins.remember_all(value)
    return value


def access(env, integration_id: int, refused: str | None = None) -> str:
    """An access token for Outlook.com's IMAP and SMTP (logins.access). AuthError when there's no login or it stopped
    working (needs_attention); RetryableError when Microsoft can't refresh it now. `env`: engine.Env."""

    def refresh(current: dict, now: datetime) -> dict:
        status, tokens = logins.post(TOKEN, env.transport, data={"grant_type": "refresh_token", "refresh_token": current["refresh"],
                                                                 "client_id": current["client_id"], "scope": current["scope"]})
        if status != 200:  # invalid_grant (spent, expired, revoked), invalid_client (public flows off): sign in again
            raise logins.Refused()
        try:
            return _from_tokens(tokens, current, now)
        except LoginError:
            raise core.RetryableError("login.microsoftonline.com: the refresh answered no usable tokens") from None

    return logins.access(env, logins.name(integration_id), integration_id, refused, refresh, lock=logins.lock(integration_id),
                         label="Microsoft", missing=MISSING, expired=EXPIRED)


def sign_in(env, conn: sqlite3.Connection, integration_id: int, say: Callable[[str], None] = print,
            sleep: Callable[[float], None] = time.sleep) -> dict:
    """The device code flow for this Outlook.com account: show the address and the code, wait for you (15 minutes, as
    Microsoft says), keep the login, replacing any before it, and put the account back on its schedule. The login
    (nothing secret is shown of it). `env`: engine.Env."""
    row = store.get_integration(conn, integration_id)
    cfg = config(row)
    asked = scope(cfg)
    status, start = logins.post(DEVICECODE, env.transport, data={"client_id": cfg.client_id, "scope": asked})
    if status != 200 or not all(isinstance(start.get(k), str) for k in ("device_code", "user_code", "verification_uri")):
        raise LoginError(_why(start, status))
    remember_for(start["device_code"])  # 15 minutes at most: transient
    interval, left = _seconds(start.get("interval"), 5, 60), _seconds(start.get("expires_in"), 900, 900)
    if not start["verification_uri"].startswith("https://") or len(start["verification_uri"].split()) != 1:
        raise LoginError("Microsoft's answer had no address to sign in at")
    say(f"Open {start['verification_uri']} in a browser, sign in to Microsoft as {cfg.addresses[0]} and enter the code"
        f" {start['user_code']} within {left // 60} minutes")
    waited = 0
    while True:
        sleep(interval)
        waited += interval
        status, tokens = logins.post(TOKEN, env.transport, data={"grant_type": DEVICE_GRANT, "client_id": cfg.client_id,
                                                                 "device_code": start["device_code"]})
        error = tokens.get("error")
        if status == 200:
            break
        if error == "slow_down":  # RFC 8628 §3.5: five seconds more between polls, from now on
            interval += 5
        if error in ("authorization_pending", "slow_down") and waited < left:
            continue
        if error in ("authorization_pending", "slow_down", "expired_token") or 70019 in (tokens.get("error_codes") or []):
            raise LoginError(f"the code wasn't entered within {left // 60} minutes; run it again")
        if error == "authorization_declined":
            raise LoginError(WHY[65004])
        raise LoginError(_why(tokens, status))
    login = _from_tokens(tokens, {"integration_id": integration_id, "client_id": cfg.client_id, "scope": asked}, env.now())
    # Microsoft may name them with or without the resource (`https://outlook.office.com/IMAP.AccessAsUser.All`, or
    # `IMAP.AccessAsUser.All`): what counts is the last part, in any case.
    granted = {s.rsplit("/", 1)[-1].lower() for s in (tokens.get("scope") or asked).split()}
    missing = [s.rsplit("/", 1)[1] for s in asked.split() if s.startswith("https://") and s.rsplit("/", 1)[1].lower() not in granted]
    if missing:
        raise LoginError(f"Microsoft signed you in without {' and '.join(missing)}, which loam needs; nothing was kept")
    with logins.holding(env.settings.db_path, logins.lock(integration_id)), db.write(conn):
        if not _same(conn, integration_id, cfg):  # deleted or changed meanwhile: its login would be no one's, for good
            raise LoginError("the account was deleted or changed while you signed in; nothing was kept")
        logins.put(conn, auth.fernet(env.settings), logins.name(integration_id), login, env.now())
        conn.execute("UPDATE integration SET health = ?, consecutive_failures = 0, last_error = NULL, next_run_at = ? WHERE id = ? AND enabled = 1",
                     (store.HEALTH_OK, store.now_iso(env.now()), integration_id))
    return login


def held(conn: sqlite3.Connection, fernet: Fernet, integration_id: int) -> dict | None:
    """The login loam holds for this account, as `{user, at}` (nothing secret), or None."""
    found = logins.login(conn, fernet, logins.name(integration_id), integration_id)
    if not found:
        return None
    at = conn.execute("SELECT modified_at FROM held_secret WHERE name = ?", (logins.name(integration_id),)).fetchone()["modified_at"]
    return {"user": found[0].get("user"), "at": at}


def accounts(conn: sqlite3.Connection) -> list[tuple[sqlite3.Row, ImapSmtpConfig]]:
    """Every Outlook.com account, oldest first."""
    out = []
    for row in store.list_integrations(conn):
        try:
            out.append((row, config(row)))
        except (LoginError, ValueError):
            continue
    return out
