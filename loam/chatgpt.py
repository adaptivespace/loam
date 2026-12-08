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

`login` is the one-time sign-in (`loam openai-login`, scripts/openai-login.sh): OpenAI's device code flow, so it
works from a terminal on the server, and the session is loam's own, apart from any OpenCode on your Mac (two holders
of one login would invalidate each other's refresh tokens).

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


def login(conn: sqlite3.Connection, fernet: Fernet, say: Callable[[str], None] = print, transport: httpx.BaseTransport | None = None,
          sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
    """Sign in with the device code flow and keep the login, replacing any before it. `say` shows the address and the code."""
    with _client(transport) as client:
        res = client.post("/api/accounts/deviceauth/usercode", json={"client_id": CLIENT_ID})
        if res.status_code != 200:
            raise LoginError(f"OpenAI refused to start a device sign-in (HTTP {res.status_code}); turn on device code sign-in"
                             " for Codex in ChatGPT's security settings, then try again")
        start = res.json()
        interval = max(int(start.get("interval") or 5), 1)
        say(f"Open {ISSUER}/codex/device in a browser, sign in to ChatGPT and enter the code {start['user_code']}")
        waited = 0
        while True:
            res = client.post("/api/accounts/deviceauth/token", json={"device_auth_id": start["device_auth_id"], "user_code": start["user_code"]})
            if res.status_code == 200:
                break
            if res.status_code not in (403, 404) or waited >= LOGIN_TIMEOUT:
                raise LoginError("the code wasn't entered in time" if waited >= LOGIN_TIMEOUT else f"OpenAI answered HTTP {res.status_code}")
            sleep(interval + 3)
            waited += interval + 3
        code = res.json()
        res = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code["authorization_code"],
                                                "redirect_uri": f"{ISSUER}/deviceauth/callback", "client_id": CLIENT_ID,
                                                "code_verifier": code["code_verifier"]})
        if res.status_code != 200:
            raise LoginError(f"OpenAI didn't exchange the code (HTTP {res.status_code})")
    with _lock:
        _save(conn, fernet, _from_tokens(res.json(), None, clock()))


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


# What signs loam in, for the messages that say so: a quick install's command first, then a checkout's script
SIGN_IN = "install.sh --agents, from a release, or scripts/openai-login.sh, in a checkout, signs in"


def _stored(conn: sqlite3.Connection, fernet: Fernet) -> dict | None:
    row = conn.execute("SELECT value_enc FROM held_secret WHERE name = ?", (LOGIN,)).fetchone()
    if row is None:
        return None
    try:
        value = json.loads(fernet.decrypt(row["value_enc"].encode()))
    except (InvalidToken, ValueError):  # LOAM_TOTP_KEY was replaced since, or the row was damaged
        raise ApiError(409, "subscription_missing", f"loam can't read the ChatGPT login it holds; {SIGN_IN} again") from None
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
            current = _refresh(current, transport, clock())
            _save(conn, fernet, current)  # at once: the refresh token it replaced works no more
            if current["expires"] < needed:  # OpenAI's tokens got shorter than a run: OpenCode would fail half-way
                raise _too_short()
    return current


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
        raise ApiError(409, "subscription_missing", f"The ChatGPT login loam holds names no account, which Codex needs; {SIGN_IN} again")
    tokens = {"id_token": current["access"], "access_token": current["access"], "refresh_token": "", "account_id": current["account_id"]}
    return {CODEX_AUTH: json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens,
                                    "last_refresh": current["refreshed_at"]})}


def _expired() -> ApiError:
    return ApiError(409, "subscription_expired", f"The ChatGPT login stopped working (signed out, or used elsewhere); {SIGN_IN} again")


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
    if res.status_code == 401:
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
