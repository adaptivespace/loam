"""Your ChatGPT subscription for OpenCode and Codex agents: loam holds the login and hands each run an
access token.

OpenCode signs in to ChatGPT with OAuth, and the refresh tokens are single use: each refresh answers a new one and
the old one stops working. A login stored once and copied into every run would die at the second refresh, and two runs
refreshing at once would break each other. So loam keeps the login itself, in its database (`held_secret`, encrypted
with LOAM_TOTP_KEY like the TOTP secret; Infisical can't be written to one secret at a time on its plan here), and is
the only one that refreshes it: under a lock, when a bundle needs an access token valid past its run's expiry, storing
the new login in the same step. The run gets OPENCODE_AUTH_CONTENT with that access token and an empty refresh token.
OpenCode refreshes only a token that has expired, so it never tries, the runner needs no way to auth.openai.com, and
the agent never sees a credential that outlives the access token.

Codex CLI (ADR 0051) gets that same access token, and nothing more, as the auth.json in its home (`codex_auth`).
loam's login is Codex's own: the client id is Codex's public one. `last_refresh` is required: Codex 0.170.0
(codex-rs/login/src/auth/manager.rs, `CodexAuth::get_token_data`) uses the tokens only when it's present, in any mode,
and without it sent no token at all, so every run failed with a 401 (#29). It's when loam got the token, so it must be
present and truthful. `auth_mode` is `chatgpt`: Codex's normal, stable sign-in, the only one checked on a real account
(#29); `chatgptAuthTokens` is marked for OpenAI's internal use. In `chatgpt` mode Codex refreshes on a 401, or when the
access token's `exp` is within 5 minutes (only when `exp` can't be read, when `last_refresh` is over 8 days old); a
proactive refresh that fails is logged and the token it has is used. MARGIN keeps that window shut for a run's length,
and no refresh can work or leak: the refresh token is empty and the runner's proxy refuses auth.openai.com before TLS.
The id token is the access token (the plan and account come from its claims), so no other token leaves loam.

The sign-in is OpenAI's device code flow, so the session is loam's own, apart from any OpenCode on your Mac (two
holders of one login would invalidate each other's refresh tokens): `start` asks for a code, `poll` asks once whether it
was entered and exchanges it when it was, `finish` keeps the login and audits it (`secret_log`, by name: `saved` or
`replaced`; `sign_out` writes `removed`). Settings → Agents → Providers runs them one request at a time
(loam.providers, ADR 0071); `login`, the terminal's (`loam openai-login`, scripts/openai-login.sh), runs them in a loop.
The login loam held stays until `finish` saves the new one. A refresh OpenAI refuses (the login was signed out or used
elsewhere) is recorded in the login as `refused_at`, so the Providers page says it needs signing in without asking.

Checked against OpenCode 1.19.3's built-in OpenAI plugin (2026-10-22): the client id, the device flow
(`/api/accounts/deviceauth/usercode`, `/api/accounts/deviceauth/token`, then `/oauth/token` with the code, its verifier
and `/deviceauth/callback` as redirect), the refresh (`/oauth/token`, grant `refresh_token`), the account id from the
id token's claims (else the access token's), and that it refreshes only when `expires` (ms) has passed.

`models` asks the account which models it offers (`loam openai-models`): which ones a ChatGPT login may use in Codex
depends on the plan, OpenAI's rollout and retirements (gpt-5.4 and gpt-5.4-mini left Codex for ChatGPT sign-in on
2026-08-31, gpt-5.5 on 2026-10-14: learn.chatgpt.com/docs/models), so no name in loam's code stays right. It asks as
Codex CLI does for its model picker (github.com/openai/codex, codex-rs/codex-api/src/endpoint/models.rs): GET
/backend-api/codex/models?client_version=… with the access token and ChatGPT-Account-ID. The answer is for that client
version (Codex caches it per version and doesn't filter it by version itself). Codex's picker shows the models with
`visibility` "list", by `priority`, the first as its default. Codex runs every one of them; OpenCode only those in the
model list it ships with (OPENCODE_MODELS): `runnable` says which, for the agent page's Model list.
"""

import base64
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from cryptography.fernet import Fernet, InvalidToken

from loam import db
from loam.http import ApiError
from loam import secrets as redaction
from loam.secrets import remember_for

ISSUER = "https://auth.openai.com"
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"  # the public client OpenCode (and Codex) sign in with
LOGIN = "chatgpt_login"  # its name in held_secret
VARIABLE = "OPENCODE_AUTH_CONTENT"  # what OpenCode reads its credentials from, instead of auth.json
MARGIN = timedelta(minutes=10)  # an access token must outlive the run by this much
SHORT_RETRY = timedelta(hours=1)  # a fresh token too short for a run: no new refresh for this long
LOGIN_TIMEOUT = 15 * 60  # seconds to enter the device code
VERIFY_URL = f"{ISSUER}/codex/device"  # where the device code is entered
# What a refused start needs, in words: OpenAI starts a device sign-in only for an account that allows one
PREREQUISITE = "in ChatGPT → Settings → Security, turn on device code sign-in for Codex"
USER_CODE = re.compile(r"[A-Za-z0-9-]{4,32}")  # the code shown to the owner: OpenAI's answer is not trusted
HTTP_TIMEOUT = 20.0
CODEX = "https://chatgpt.com/backend-api/codex"  # where OpenCode sends a ChatGPT login's requests, as Codex does
# staff-engineer: the Codex CLI release loam's list was checked against (2026-10-15, the latest on 2026-10-22). The
# backend lists only models a client this new may use; OpenCode sends no Codex version at all, so a model listed here can
# still be refused to it. scripts/runner-check.sh --runtime opencode is what proves one works.
CODEX_VERSION = "0.163.0"
SLUG = re.compile(r"[A-Za-z0-9._-]{1,80}")  # a model id as an agent's Model takes it; the backend's answer is not trusted
# The models OpenCode 1.19.3, the runner's (runner/Dockerfile), runs on a ChatGPT login: `opencode models openai`, from
# the list it ships with (the runner turns off its fetch of a newer one). A run on any other model the account offers fails
# at once (ProviderModelNotFoundError): the account gets new models before the pinned OpenCode knows them.
# staff-engineer: loam's copy, not the image's own answer (ADR 0045's amendment). tests/test_runtimes.py checks it
# against the pinned binary (`make runtime-check`), so bumping OpenCode means updating it.
OPENCODE_MODELS = frozenset({
    "gpt-5.3-codex-spark", "gpt-5.4", "gpt-5.4-fast", "gpt-5.4-mini", "gpt-5.4-mini-fast", "gpt-5.4-mini-flex", "gpt-5.5",
    "gpt-5.5-fast", "gpt-5.6-luna", "gpt-5.6-luna-fast", "gpt-5.6-sol", "gpt-5.6-sol-fast", "gpt-5.6-terra",
    "gpt-5.6-terra-fast", "gpt-6-astra", "gpt-6-astra-fast", "gpt-6-astra-ultrafast", "gpt-6-luna", "gpt-6-luna-fast",
    "gpt-6-sol", "gpt-6-sol-fast", "gpt-6.1-sol", "gpt-6.1-sol-fast", "gpt-6.1-sol-ultrafast",
})

_lock = threading.Lock()  # one refresh at a time: a refresh token works once


class LoginError(Exception):
    """The sign-in didn't complete; the message says why."""


class Refused(LoginError):
    """OpenAI refused to start a device sign-in: device code sign-in is off for the account (PREREQUISITE)."""


def _claims(jwt: str | None) -> dict:
    try:
        payload = jwt.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (AttributeError, IndexError, ValueError):
        return {}


def _account(tokens: dict) -> str | None:
    """The ChatGPT account id OpenCode sends with every request, as it finds it."""
    for jwt in (tokens.get("id_token"), tokens.get("access_token")):
        c = _claims(jwt)
        found = c.get("chatgpt_account_id") or (c.get("https://api.openai.com/auth") or {}).get("chatgpt_account_id") \
            or ((c.get("organizations") or [{}])[0] or {}).get("id")
        if found:
            return found
    return None


def _from_tokens(tokens: dict, previous: dict | None, now: datetime) -> dict:
    """A login from OpenAI's token answer. A refresh that answers no new refresh token leaves the old one in use."""
    refresh = tokens.get("refresh_token") or (previous or {}).get("refresh")
    if not tokens.get("access_token") or not refresh:
        raise LoginError("OpenAI's answer had no access or refresh token")
    return {"access": tokens["access_token"], "refresh": refresh,
            "expires": int((now + timedelta(seconds=int(tokens.get("expires_in") or 3600))).timestamp() * 1000),
            "account_id": _account(tokens) or (previous or {}).get("account_id"), "refreshed_at": now.isoformat()}


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(base_url=ISSUER, timeout=HTTP_TIMEOUT, transport=transport, headers={"User-Agent": "loam/1 (+agents)"})


def start(transport: httpx.BaseTransport | None = None) -> dict:
    """A device sign-in started: {device_auth_id, user_code, interval}. `device_auth_id` redeems the code once it's
    entered, so it never leaves loam; `user_code` is what the owner types at OpenAI. LoginError when OpenAI won't start
    one (device code sign-in is off for the account), or answers something else."""
    with _client(transport) as client:
        res = client.post("/api/accounts/deviceauth/usercode", json={"client_id": CLIENT_ID})
    if res.status_code != 200:
        raise Refused(f"OpenAI refused to start a device sign-in (HTTP {res.status_code}); {PREREQUISITE}, then try again")
    try:
        body = res.json()
        found = {"device_auth_id": body["device_auth_id"], "user_code": body["user_code"],
                 "interval": min(max(int(body.get("interval") or 5), 1), 60)}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LoginError("OpenAI's answer to a device sign-in wasn't one loam can read") from None
    if not (isinstance(found["device_auth_id"], str) and isinstance(found["user_code"], str) and USER_CODE.fullmatch(found["user_code"])):
        raise LoginError("OpenAI's answer to a device sign-in wasn't one loam can read")
    remember_for(found["device_auth_id"], LOGIN_TIMEOUT)  # with the code, it redeems the sign-in: scrubbed from any log
    return found


def poll(pending: dict, transport: httpx.BaseTransport | None = None) -> dict | None:
    """One ask whether the code was entered: None while it wasn't (OpenAI answers 403 or 404), else OpenAI's token
    answer for the code. LoginError when OpenAI ends the sign-in (declined, expired) or won't exchange the code."""
    with _client(transport) as client:
        res = client.post("/api/accounts/deviceauth/token", json={"device_auth_id": pending["device_auth_id"], "user_code": pending["user_code"]})
        if res.status_code in (403, 404):
            return None
        if res.status_code != 200:
            raise LoginError(f"OpenAI answered HTTP {res.status_code}")
        try:
            code = res.json()
            remember_for(code["code_verifier"], LOGIN_TIMEOUT)
            remember_for(code["authorization_code"], LOGIN_TIMEOUT)
            res = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code["authorization_code"],
                                                    "redirect_uri": f"{ISSUER}/deviceauth/callback", "client_id": CLIENT_ID,
                                                    "code_verifier": code["code_verifier"]})
        except (ValueError, KeyError, TypeError, AttributeError):
            raise LoginError("OpenAI's answer to the entered code wasn't one loam can read") from None
    if res.status_code != 200:
        raise LoginError(f"OpenAI didn't exchange the code (HTTP {res.status_code})")
    try:
        return res.json()
    except ValueError:
        raise LoginError("OpenAI's answer had no access or refresh token") from None


def finish(conn: sqlite3.Connection, fernet: Fernet, tokens: dict, now: datetime, ip: str | None = None, session: str | None = None) -> str:
    """Keep the login from OpenAI's token answer, in place of any before it, audited by name in the same write; then a
    WARNING by name. Answers what it did: `saved` or `replaced`."""
    value = _from_tokens(tokens, None, now)
    with _lock, db.write(conn):
        action = "replaced" if held(conn) else "saved"
        _save(conn, fernet, value)
        # staff-engineer: held_secret has no id (its key is the name), and secret_log.secret_id has no foreign key
        # (migration 109): 0 says "not stored_secret's". A table of its own for one audited login isn't worth it.
        redaction._audit(conn, 0, LOGIN, action, ip, session)
    redaction.log_changes([(LOGIN, action)], ip)
    return action


def sign_out(conn: sqlite3.Connection, ip: str | None = None, session: str | None = None, claim: Callable[[], None] = lambda: None) -> None:
    """Forget the login loam holds, audited (`removed`) in the write that `claim`s the caller's 6-digit code; then a
    WARNING by name. LookupError when it holds none, the write and the claim rolled back. OpenAI isn't told: the session
    there ends when it's signed out of in ChatGPT's security settings."""
    with _lock, db.write(conn):  # the refresh's lock first, as _valid takes them: never the other way round
        claim()
        if conn.execute("DELETE FROM held_secret WHERE name = ?", (LOGIN,)).rowcount == 0:
            raise LookupError(LOGIN)
        redaction._audit(conn, 0, LOGIN, "removed", ip, session)
    redaction.log_changes([(LOGIN, "removed")], ip)


def login(conn: sqlite3.Connection, fernet: Fernet, say: Callable[[str], None] = print, transport: httpx.BaseTransport | None = None,
          sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
    """Sign in with the device code flow and keep the login, replacing any before it: the terminal's `start`, then
    `poll` until the code is entered (or LOGIN_TIMEOUT), then `finish`. `say` shows the address and the code."""
    pending = start(transport)
    say(f"Open {VERIFY_URL} in a browser, sign in to ChatGPT and enter the code {pending['user_code']}")
    waited = 0
    while (tokens := poll(pending, transport)) is None:
        if waited >= LOGIN_TIMEOUT:
            raise LoginError("the code wasn't entered in time")
        sleep(pending["interval"] + 3)
        waited += pending["interval"] + 3
    finish(conn, fernet, tokens, clock())


def _remember(value: dict) -> None:
    """Scrubbed from anything logged or reported, like every other secret, for as long as each can work: the
    access token a day past its expiry, the refresh token a day after it was last seen; each use remembers them again."""
    remember_for(value["refresh"])
    remember_for(value["access"], max(value.get("expires", 0) / 1000 - redaction._now(), 0) + redaction.TRANSIENT_S)


def _save(conn: sqlite3.Connection, fernet: Fernet, value: dict) -> None:
    _remember(value)
    with db.write(conn):
        conn.execute("INSERT INTO held_secret (name, value_enc, modified_at) VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE"
                     " SET value_enc = excluded.value_enc, modified_at = excluded.modified_at",
                     (LOGIN, fernet.encrypt(json.dumps(value).encode()).decode(), value["refreshed_at"]))


def held(conn: sqlite3.Connection) -> str | None:
    """When the login loam holds was signed in or last refreshed, or None without one. Reads nothing secret."""
    row = conn.execute("SELECT modified_at FROM held_secret WHERE name = ?", (LOGIN,)).fetchone()
    return row["modified_at"] if row else None


def state(conn: sqlite3.Connection, fernet: Fernet) -> str | None:
    """The login loam holds, read with no network call: None without one, `unreadable` when this key can't read it
    (LOAM_TOTP_KEY replaced since), `refused` once OpenAI refused to refresh it (`refused_at`), else `held`."""
    try:
        current = _stored(conn, fernet)
    except ApiError:
        return "unreadable"
    return None if current is None else "refused" if current.get("refused_at") else "held"


# Where loam is signed in, for the messages that say so: the browser first, then the host's (a quick install's command, a
# checkout's script)
SIGN_IN = "Settings → Agents → Providers signs in, as do install.sh --agents, from a release, and scripts/openai-login.sh, in a checkout"
SIGN_IN_AGAIN = ("sign in again on Settings → Agents → Providers, or with install.sh --agents, from a release, or"
                 " scripts/openai-login.sh, in a checkout")


def _stored(conn: sqlite3.Connection, fernet: Fernet) -> dict | None:
    row = conn.execute("SELECT value_enc FROM held_secret WHERE name = ?", (LOGIN,)).fetchone()
    if row is None:
        return None
    try:
        value = json.loads(fernet.decrypt(row["value_enc"].encode()))
    except (InvalidToken, ValueError):  # LOAM_TOTP_KEY was replaced since, or the row was damaged
        raise ApiError(409, "subscription_missing", f"loam can't read the ChatGPT login it holds; {SIGN_IN_AGAIN}") from None
    return value


def _valid(conn: sqlite3.Connection, fernet: Fernet, until: datetime, transport: httpx.BaseTransport | None,
           clock: Callable[[], datetime]) -> dict:
    """The login, its access token valid until at least `until` + MARGIN: refreshed and stored first if needed. 409 when
    there's no login or it stopped working, 503 when OpenAI can't refresh it now."""
    needed = (until + MARGIN).timestamp() * 1000
    with _lock:
        current = _stored(conn, fernet)
        if current is None:
            raise ApiError(409, "subscription_missing", f"loam holds no ChatGPT login; {SIGN_IN}")
        _remember(current)  # before it's used or refreshed, as logins.access does: scrubbed from whatever follows
        if current["expires"] < needed:
            if clock() - datetime.fromisoformat(current["refreshed_at"]) < SHORT_RETRY:
                raise _too_short()  # refreshed moments ago and still too short: don't spend a refresh per bundle
            try:
                current = _refresh(current, transport, clock())
            except ApiError as exc:
                if exc.code == "subscription_expired":  # refused: kept, so GET /providers says so without asking OpenAI
                    _save(conn, fernet, current | {"refused_at": clock().isoformat()})
                raise
            _save(conn, fernet, current)  # at once: the refresh token it replaced works no more
            if current["expires"] < needed:  # OpenAI's tokens got shorter than a run: OpenCode would fail half-way
                raise _too_short()
    return current


def _refused(conn: sqlite3.Connection, fernet: Fernet, refused: dict, now: datetime) -> None:
    """OpenAI refused the login `refused`: kept as `refused_at`, so GET /providers says it needs a sign-in, unless another
    login (a refresh, a new sign-in) replaced it meanwhile. A refresh that works, or a new sign-in, clears it."""
    with _lock:
        if (current := _stored(conn, fernet)) is not None and current["access"] == refused["access"]:
            _save(conn, fernet, current | {"refused_at": now.isoformat()})


def access(conn: sqlite3.Connection, fernet: Fernet, until: datetime, transport: httpx.BaseTransport | None = None,
           clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict[str, str]:
    """{OPENCODE_AUTH_CONTENT: …} for one run: an access token valid until at least `until` + MARGIN (_valid)."""
    current = _valid(conn, fernet, until, transport, clock)
    auth = {"type": "oauth", "refresh": "", "access": current["access"], "expires": current["expires"]}
    if current.get("account_id"):
        auth["accountId"] = current["account_id"]
    return {VARIABLE: json.dumps({"openai": auth})}


CODEX_AUTH = "auth.json"  # the file in Codex's home (CODEX_HOME) it reads its login from


def codex_auth(conn: sqlite3.Connection, fernet: Fernet, until: datetime, transport: httpx.BaseTransport | None = None,
               clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict[str, str]:
    """{auth.json: …} for one Codex run: the access token `access` hands OpenCode, valid until at least `until` + MARGIN
    (_valid), as Codex reads its own sign-in (above). 409 when the login names no ChatGPT account, which Codex needs to
    route its requests."""
    current = _valid(conn, fernet, until, transport, clock)
    if not current.get("account_id"):
        raise ApiError(409, "subscription_missing", f"The ChatGPT login loam holds names no account, which Codex needs; {SIGN_IN_AGAIN}")
    tokens = {"id_token": current["access"], "access_token": current["access"], "refresh_token": "", "account_id": current["account_id"]}
    return {CODEX_AUTH: json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens,
                                    "last_refresh": current["refreshed_at"]})}


def _expired() -> ApiError:
    return ApiError(409, "subscription_expired", f"The ChatGPT login stopped working (signed out, or used elsewhere); {SIGN_IN_AGAIN}")


def _too_short() -> ApiError:
    return ApiError(503, "subscription_unavailable", "OpenAI's access tokens now expire before a run would end;"
                                                     " loam's run length needs a look (ADR 0006)")


def _refresh(current: dict, transport: httpx.BaseTransport | None, now: datetime) -> dict:
    try:
        with _client(transport) as client:
            res = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": current["refresh"], "client_id": CLIENT_ID})
    except httpx.HTTPError as exc:
        raise ApiError(503, "subscription_unavailable", f"loam couldn't reach {ISSUER} to refresh the ChatGPT login: {type(exc).__name__}") from None
    if res.status_code in (400, 401, 403):
        raise _expired()
    if res.status_code != 200:
        raise ApiError(503, "subscription_unavailable", f"{ISSUER} answered HTTP {res.status_code} refreshing the ChatGPT login")
    try:
        return _from_tokens(res.json(), current, now)
    except (LoginError, ValueError):
        raise ApiError(503, "subscription_unavailable", "OpenAI's refresh answer had no usable tokens") from None


def models(conn: sqlite3.Connection, fernet: Fernet, transport: httpx.BaseTransport | None = None,
           clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> list[str]:
    """The models the ChatGPT account offers in Codex, as Codex's picker lists them: Codex's default first. Codex runs
    each; OpenCode only some (`runnable`). 409 when there's no login or it stopped working, 503 when Codex can't answer."""
    current = _valid(conn, fernet, clock(), transport, clock)
    headers = {"Authorization": f"Bearer {current['access']}", "originator": "opencode"}  # as OpenCode's runs present themselves
    if current.get("account_id"):
        headers["ChatGPT-Account-ID"] = current["account_id"]
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT, transport=transport, headers={"User-Agent": "loam/1 (+agents)"}) as client:
            res = client.get(f"{CODEX}/models", params={"client_version": CODEX_VERSION}, headers=headers)
    except httpx.HTTPError as exc:
        raise ApiError(503, "subscription_unavailable", f"loam couldn't reach {CODEX} to list the models: {type(exc).__name__}") from None
    if res.status_code == 401:  # its access token refused: kept as a refusal, as _valid keeps a refused refresh
        _refused(conn, fernet, current, clock())
        raise _expired()
    if res.status_code != 200:
        raise ApiError(503, "subscription_unavailable", f"{CODEX} answered HTTP {res.status_code} listing the models")
    try:
        listed = sorted((m for m in res.json()["models"] if m["visibility"] == "list"), key=lambda m: m["priority"])
        found = [m["slug"] for m in listed if isinstance(m["slug"], str) and SLUG.fullmatch(m["slug"])]
    except (ValueError, KeyError, TypeError):
        raise ApiError(503, "subscription_unavailable", f"{CODEX}'s model list wasn't in the shape Codex reads") from None
    if not found:
        raise ApiError(409, "subscription_no_models", "Your ChatGPT account offers no models in Codex; check your plan")
    return found


def runnable(offered: list[str], runtime: str) -> list[str]:
    """Of the models the account offers (`models`), those an agent on `runtime` can run, in the account's order: every
    one on Codex, the client the account offers them to; on OpenCode, those it knows (OPENCODE_MODELS). The first is
    what scripts/runner-check.sh runs its check agent on. 409 when OpenCode knows none of them."""
    found = offered if runtime == "codex" else [m for m in offered if m in OPENCODE_MODELS]
    if not found:
        raise ApiError(409, "runtime_no_models", "OpenCode in loam's agent runner can't run any of the models your ChatGPT"
                                                 " account offers; it needs a newer OpenCode")
    return found


# What a stolen access token could open besides Codex (ADR 0006): your private ChatGPT data, asked for the way the
# ChatGPT web app does, GET only. Codex's model list goes first as the control: it must work, or nothing is shown.
REACH = (("Codex's model list (it must work)", f"{CODEX}/models?client_version={CODEX_VERSION}"),
         ("your conversation history", "https://chatgpt.com/backend-api/conversations?offset=0&limit=1"),
         ("your shared links", "https://chatgpt.com/backend-api/shared_conversations?order=created"),
         ("your account profile", "https://chatgpt.com/backend-api/me"))


def reach(conn: sqlite3.Connection, fernet: Fernet, transport: httpx.BaseTransport | None = None,
          clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> list[tuple[str, int | None]]:
    """(what, HTTP status, or None when unreachable) for each of REACH, with the access token a run gets, as a run
    presents itself. Only the status is looked at: nothing that comes back is read, kept or shown."""
    current = _valid(conn, fernet, clock(), transport, clock)
    headers = {"Authorization": f"Bearer {current['access']}", "originator": "opencode"}
    if current.get("account_id"):
        headers["ChatGPT-Account-ID"] = current["account_id"]
    out = []
    with httpx.Client(timeout=HTTP_TIMEOUT, transport=transport, headers={"User-Agent": "loam/1 (+agents)"}) as client:
        for what, url in REACH:
            try:
                with client.stream("GET", url, headers=headers) as res:  # the body is never read
                    out.append((what, res.status_code))
            except httpx.HTTPError:
                out.append((what, None))
    return out
