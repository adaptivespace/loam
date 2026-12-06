"""loam holds the Granola login (ADR 0021, as ADR 0006 holds ChatGPT's): the `granola` kind's access token.

Granola's MCP server signs clients in with OAuth only (no API key): its authorization server registers a client
dynamically (DCR), takes the authorization code flow with PKCE (S256), and answers refresh tokens with
`offline_access`. Its endpoints are pinned here, never read from discovery or config (they get the code and tokens).
loam registers once (`client_name` loam, public: no secret) and keeps the client id with the login, with the redirect
it registered (loam's public address); it registers again when Granola no longer knows it (`invalid_client`, which also
ends the login), and before a sign-in when loam's public address moved, since Granola takes only the redirect a client
registered.

The login is kept and refreshed as loam.logins keeps every login loam holds (single-use refresh tokens, a lock per
integration across processes, compare and swap). Two rows: `granola_login` (client id, tokens, expiry, your email, the
integration it is for) and `granola_signin` (a sign-in waiting: its state, PKCE verifier and client id, 10 minutes). A
row for another integration than today's Granola one counts as none (ids are never reused).

The sign-in (`loam granola-login`, scripts/granola-login.sh) prints the address to open; Granola sends your browser
back to the public route `GET /ui/api/granola/callback`, which can't rely on your session (its cookie is SameSite=Strict,
and this is a cross-site redirect): the 256-bit state, made by the CLI in the container and kept on the server,
single use (deleted in the transaction that saves the login), compared in constant time, binds it, and PKCE ties the
code to the verifier. The page it answers is static: nothing of the query is shown.
"""

import base64
import hashlib
import hmac
import html
import json
import logging
import secrets
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from loam import auth, db, logins
from loam.errors import Invalid
from loam.integrations import core, store
from loam.integrations.granola import EXPIRED, MCP_URL, MISSING
from loam.secrets import remember_for

log = logging.getLogger("loam")

ISSUER = "https://mcp-auth.granola.ai"  # as https://mcp.granola.ai/.well-known/oauth-protected-resource names it
AUTHORIZE, TOKEN, REGISTER = f"{ISSUER}/oauth2/authorize", f"{ISSUER}/oauth2/token", f"{ISSUER}/oauth2/register"
CALLBACK = "/ui/api/granola/callback"  # after LOAM_PUBLIC_URL: where Granola sends your browser back
SCOPE = "openid email offline_access"  # offline_access: a refresh token
LOGIN, SIGNIN = "granola_login", "granola_signin"  # their names in held_secret
SIGNIN_TTL = timedelta(minutes=10)
POLL = 2.0  # seconds between the CLI's looks at whether the sign-in landed


def _lock(integration_id: int) -> str:
    """The login's lock (logins.holding), older than logins.lock's names."""
    return f"granola-{integration_id}"


class LoginError(Exception):
    """The sign-in didn't complete; the message says why and is safe to show."""


# --- the rows ---------------------------------------------------------------------------------------------------------


def forget(conn: sqlite3.Connection) -> None:
    """Both rows: the login and a sign-in waiting (disconnecting, or a client Granola no longer knows)."""
    with db.write(conn):
        conn.execute("DELETE FROM held_secret WHERE name IN (?, ?)", (LOGIN, SIGNIN))


def integration(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM integration WHERE kind = 'granola'").fetchone()


def _login(conn: sqlite3.Connection, fernet: Fernet, integration_id: int) -> tuple[dict, str] | None:
    return logins.login(conn, fernet, LOGIN, integration_id)


def held(conn: sqlite3.Connection, fernet: Fernet) -> dict | None:
    """The login for today's Granola integration, as `{email, at}` (nothing secret), or None."""
    row = integration(conn)
    found = row and _login(conn, fernet, row["id"])
    if not found:
        return None
    at = conn.execute("SELECT modified_at FROM held_secret WHERE name = ?", (LOGIN,)).fetchone()["modified_at"]
    return {"email": found[0].get("email"), "at": at}


# --- Granola's authorization server ------------------------------------------------------------------------------------


def _email(id_token: str | None) -> str | None:
    """The email in the id token's claims (shown, never trusted for anything: the token came from Granola over TLS)."""
    try:
        payload = id_token.split(".")[1]
        email = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email")
        return email if isinstance(email, str) else None
    except (AttributeError, IndexError, ValueError):
        return None


def _from_tokens(tokens: dict, previous: dict, now: datetime) -> dict:
    """A login from a token answer. A refresh that answers no new refresh token leaves the old one in use."""
    refresh = tokens.get("refresh_token") or previous.get("refresh")
    if not isinstance(tokens.get("access_token"), str) or not isinstance(refresh, str):
        raise LoginError("Granola's answer had no refresh token (offline_access), so loam couldn't keep the login")
    value = previous | {"access": tokens["access_token"], "refresh": refresh,
                        "expires_at": (now + timedelta(seconds=int(tokens.get("expires_in") or 3600))).isoformat(),
                        "email": _email(tokens.get("id_token")) or previous.get("email")}
    logins.remember_all(value)
    return value


def access(env, integration_id: int, refused: str | None = None) -> str:
    """An access token for Granola's MCP server (logins.access). AuthError when there's no login or it stopped working
    (needs_attention); RetryableError when Granola can't refresh it now. `env`: loam.integrations.engine.Env."""

    def refresh(current: dict, now: datetime) -> dict:
        status, tokens = logins.post(TOKEN, env.transport, data={"grant_type": "refresh_token", "refresh_token": current["refresh"],
                                                                 "client_id": current["client_id"], "resource": MCP_URL})
        if status not in (200, 400, 401):  # not an answer about the login: try again later
            raise core.RetryableError(f"mcp-auth.granola.ai: the refresh answered HTTP {status}")
        if status != 200:  # invalid_client: Granola forgot loam's registration, a new one at sign-in
            raise logins.Refused(forget=tokens.get("error") == "invalid_client")
        try:
            return _from_tokens(tokens, current, now)
        except LoginError:
            raise core.RetryableError("mcp-auth.granola.ai: the refresh answered no usable tokens") from None

    return logins.access(env, LOGIN, integration_id, refused, refresh, lock=_lock(integration_id), label="Granola",
                         missing=MISSING, expired=EXPIRED, forget=forget)


# --- signing in --------------------------------------------------------------------------------------------------------


def redirect_uri(public_url: str | None) -> str:
    if not public_url:
        raise LoginError("Granola sends your browser back to loam's public address, and LOAM_PUBLIC_URL isn't set")
    return public_url + CALLBACK


def start(conn: sqlite3.Connection, fernet: Fernet, integration_id: int, transport: httpx.BaseTransport | None, now: datetime,
          public_url: str | None) -> str:
    """A sign-in for this integration, replacing one waiting: the address to open in a browser."""
    redirect = redirect_uri(public_url)
    found = _login(conn, fernet, integration_id) or logins.read(conn, fernet, SIGNIN)
    # The client is kept only for this integration and the redirect it registered: one from before loam kept that,
    # or for an address loam has moved from, is registered anew.
    client = found and found[0].get("integration_id") == integration_id and found[0].get("redirect") == redirect and found[0].get("client_id")
    if not client:
        status, made = logins.post(REGISTER, transport, json={"client_name": "loam", "redirect_uris": [redirect], "token_endpoint_auth_method": "none",
                                                              "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
        client = made.get("client_id")
        if status not in (200, 201) or not isinstance(client, str):
            raise LoginError(f"Granola didn't register loam as a client (HTTP {status})")
    waiting = {"state": secrets.token_urlsafe(32), "verifier": secrets.token_urlsafe(64), "client_id": client, "redirect": redirect,
               "integration_id": integration_id, "expires_at": (now + SIGNIN_TTL).isoformat()}
    logins.remember_all(waiting)
    logins.put(conn, fernet, SIGNIN, waiting, now)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(waiting["verifier"].encode()).digest()).rstrip(b"=").decode()
    return f"{AUTHORIZE}?" + urlencode({"response_type": "code", "client_id": client, "redirect_uri": redirect, "scope": SCOPE,
                                        "state": waiting["state"], "code_challenge": challenge, "code_challenge_method": "S256",
                                        "resource": MCP_URL})


def finish(env, conn: sqlite3.Connection, fernet: Fernet, state: str, code: str) -> dict:
    """The callback: exchange the code of the sign-in waiting with this state, keep the login, and put the integration
    back on its schedule at once. LoginError says why not; a state that doesn't match leaves the sign-in waiting.
    `env`: loam.integrations.engine.Env."""
    transport, now = env.transport, env.now()
    found = logins.read(conn, fernet, SIGNIN)
    if found is None:
        raise LoginError("no sign-in is waiting (it was used already, or never started)")
    waiting, enc = found
    if not hmac.compare_digest(state.encode(), waiting["state"].encode()):
        raise LoginError("this isn't the sign-in loam started")
    if now >= datetime.fromisoformat(waiting["expires_at"]):
        with db.write(conn):
            conn.execute("DELETE FROM held_secret WHERE name = ? AND value_enc = ?", (SIGNIN, enc))
        raise LoginError("the sign-in expired: it has to be finished within 10 minutes")
    remember_for(code)  # single use, minutes: transient
    redirect = waiting.get("redirect") or redirect_uri(env.settings.public_url)  # the one the sign-in was started with
    status, tokens = logins.post(TOKEN, transport, data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
                                                         "client_id": waiting["client_id"], "code_verifier": waiting["verifier"], "resource": MCP_URL})
    if status != 200:
        if tokens.get("error") == "invalid_client":
            forget(conn)
            raise LoginError("Granola no longer knows loam as a client; signing in again registers it anew")
        raise LoginError(f"Granola didn't exchange the code (HTTP {status})")
    iid = waiting["integration_id"]
    login = _from_tokens(tokens, {"client_id": waiting["client_id"], "redirect": redirect, "integration_id": iid}, now)
    with logins.holding(env.settings.db_path, _lock(iid)), db.write(conn):
        if conn.execute("DELETE FROM held_secret WHERE name = ? AND value_enc = ?", (SIGNIN, enc)).rowcount != 1:
            raise LoginError("this sign-in was used already")  # two callbacks at once: the first one's login stands
        logins.put(conn, fernet, LOGIN, login, now)
        conn.execute("UPDATE integration SET health = ?, consecutive_failures = 0, last_error = NULL, next_run_at = ? WHERE id = ? AND enabled = 1",
                     (store.HEALTH_OK, store.now_iso(now), iid))
    return login


router = APIRouter()
PAGE = '<!doctype html><html lang="en"><meta charset="utf-8"><title>Granola sign-in</title><p>{}</p></html>'


@router.get("/granola/callback", include_in_schema=False)
def callback(request: Request) -> HTMLResponse:
    """Where Granola sends your browser after you signed in. Public (auth.PUBLIC): the state is the credential. The
    query is read by hand, so not even a validation error repeats it."""
    q, env = request.query_params, request.app.state.integrations
    try:
        if q.get("error") or not q.get("code") or not q.get("state"):
            raise LoginError("Granola didn't sign you in")
        with closing(env.connect()) as conn:
            finish(env, conn, request.app.state.fernet, q["state"][:200], q["code"][:4000])
    except (LoginError, core.IntegrationError) as exc:
        log.warning("Granola sign-in: %s", exc)
        return HTMLResponse(PAGE.format(html.escape(f"The sign-in didn't complete: {exc}. Run scripts/granola-login.sh again.")), 400)
    return HTMLResponse(PAGE.format("loam is signed in to Granola. You can close this page."))


# --- the CLI (loam integration add-granola, loam granola-login) --------------------------------------------------------


def add(conn: sqlite3.Connection, sync_at: str | None = None, vault_id: int | None = None) -> tuple[sqlite3.Row, str]:
    """The Granola integration, made or brought up to date: read only, synced each evening at `sync_at` (None: 19:30 for
    a new one, an existing one's time left as it is), 1 h the base of its backoff, its meetings filed into the vault
    `vault_id`'s `Transcripts/` (scripts/vault-add.sh --meetings; None: where they went, or nowhere for a new one).
    (row, "added" | "changed" | "unchanged"). Switched on once signed in (sign_in)."""
    if vault_id is not None and store.get_integration(conn, vault_id)["kind"] != "vault":
        raise Invalid(f"integration {vault_id} isn't a vault")
    row = integration(conn)
    config = store._loads(row["config_json"], {}) if row else {"sync_at": "19:30"}
    wanted = config | ({"sync_at": sync_at} if sync_at else {}) | ({"vault_id": vault_id} if vault_id is not None else {})
    if row is None:
        return store.create_integration(conn, kind="granola", name="Granola", permission="read", default_tags=[], config=wanted,
                                        secret_refs={}, interval_s=3600), "added"
    if wanted == config:
        return row, "unchanged"
    return store.update_integration(conn, row["id"], {"config": wanted}), "changed"


def sign_in(env, conn: sqlite3.Connection, say: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Start a sign-in, show its address, and wait up to 10 minutes for the callback to keep the login; then discover the
    one source and switch the integration on. The login (nothing secret is shown of it)."""
    from loam.integrations import engine  # engine imports this module

    row = integration(conn)
    if row is None:
        raise LoginError("there's no Granola integration yet; loam integration add-granola adds it")
    fernet = auth.fernet(env.settings)
    before = logins.read(conn, fernet, LOGIN)
    say(f"Open this address in a browser and sign in to Granola within 10 minutes:\n{start(conn, fernet, row['id'], env.transport, env.now(), env.settings.public_url)}")
    waiting = logins.read(conn, fernet, SIGNIN)
    waited = 0.0
    while True:  # the callback deletes the sign-in in the transaction that stores the login: a refresh meanwhile isn't one
        still = logins.read(conn, fernet, SIGNIN)
        if still is None or still[1] != waiting[1]:
            login = _login(conn, fernet, row["id"])
            if still is None and login and login[1] != (before and before[1]):
                break
            raise LoginError("the sign-in didn't complete; the browser page said why")
        if waited >= SIGNIN_TTL.total_seconds():
            with db.write(conn):
                conn.execute("DELETE FROM held_secret WHERE name = ? AND value_enc = ?", (SIGNIN, waiting[1]))
            raise LoginError("not signed in within 10 minutes")
        sleep(POLL)
        waited += POLL
    try:
        engine.discover(env, conn, row["id"])
    except Exception as exc:  # an ApiError(502) naming the host: the login is kept, the source found next time
        raise LoginError(f"signed in, but Granola didn't answer for the login: {getattr(exc, 'message', exc)}") from None
    if not row["enabled"]:
        store.update_integration(conn, row["id"], {"enabled": True})
    return {"email": login[0].get("email")}
