"""Settings → Agents → Providers (ADR 0071): what your agents run on, a card each. A provider is a credential plus the
rules for using it: the runtimes it powers, the one host its runs reach, how it's added. A registry in code, not a
table: each is one credential under a well-known name, kept where it already was (the ChatGPT login in `held_secret`,
loam.chatgpt; Claude's token wherever SecretStore.resolve finds CLAUDE_CODE_OAUTH_TOKEN, ADR 0061).

`GET /providers` answers each one's state, read with no network call but the one Setup's Agents screen makes too
(Infisical asked whether it has Claude's token, or the API key, only while the runner may have a runtime of it): never a
value. Infisical out of reach leaves the other cards as they are, and those it holds back say they can't be checked
now. An agent runs on its `provider` (agent.provider, an API key's) or, without one, on its runtime's subscription
(`runs_on`), and so does "used by".

**ChatGPT signs in from the browser:** a start, gated by a fresh 6-digit code (it decides whose account your agents'
work goes to: a browser left logged in could otherwise point every OpenCode and Codex run at an account of its own),
then polls, each at most one call to OpenAI per the interval OpenAI asked for, then the login saved and audited
(loam.chatgpt.finish). The sign-in waiting for its code is kept in this process's memory, bound to the session that
started it (any other session's poll is 404), for 15 minutes; its device_auth_id never leaves the server. loam runs as
one process (loam.serve), so memory is enough: a restart forgets it, and the page says start again. Removing the login
takes the code too; Check now asks OpenAI for the account's models.

**Claude: no route here takes its token, ever** (Anthropic's terms, ADR 0062): the page guides the command on the
computer loam runs on, and checks again. Nor does loam call Anthropic with it, so Check now has nothing to ask (409).

**An Anthropic API key is pasted here** (#74), kept in ADR 0061's store as ANTHROPIC_API_KEY, where Infisical and `.env`
win over it. Connect checks, cheapest first so a mistake doesn't use up the code: the body (422: its length, and a
prefix that's clearly another credential's, such as a Claude subscription token or an Admin API key), the lockout
(429), the name set elsewhere (409, or 503 while Infisical can't say), then the key tried from loam's server against
api.anthropic.com (the host fixed in code, never typed, so the check can't be pointed anywhere new; only the answer's
status and its models' ids are read, its body never answered or logged; two checks at most at once; a key refused
counts against the lockouts, so a browser left logged in can't test keys for free, but not a 400, Anthropic asking for
a key scoped to one workspace), then the fresh 6-digit code, and one write that claims the code's step, saves and
audits. Check now and the agent page's model list ask Anthropic the same with the key a run would get; a refusal there
makes the card Failing until a check works, another key is saved or loam restarts, remembered in this process only (a
key set in Infisical or .env: until a check works or loam restarts). Remove takes the code too. Anthropic caps spending per workspace, not per key: the page says to keep loam's key in a workspace of its own
and to set that workspace's monthly spend limit.

**An OpenRouter key is pasted here too** (#75), as OPENROUTER_API_KEY, the same way. Its runs are OpenCode's, on a
runner network and egress proxy of their own that reach openrouter.ai only (loam.orchestrator.NETWORKS by the
provider's host): not ChatGPT's, whose runs can read your ChatGPT history (ADR 0006). Its check is OpenRouter's GET
/api/v1/key, from loam's server too, which also says the key's credit limit and what's left of it: three numbers are
read (never its label), and a management key, which can't run models, is refused in words. The key's credit limit is
the cap on what its agents spend (no cost per run is required, ADR 0071): the card says what's left as the last check
said, remembered in this process only like Failing, and warns when the key has none. Its model list is OpenRouter's
public one, asked without the key: the models that can call tools, as an agent needs them to reach loam.
"""

import json
import logging
import math
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, SecretStr

from loam import agents, auth, chatgpt, db, secrets, secrets_api
from loam.http import ApiError, get_db
from loam.secrets import ANTHROPIC_KEY, CLAUDE_TOKEN, OPENROUTER_KEY

log = logging.getLogger("loam")


@dataclass(frozen=True)
class Provider:
    # staff-engineer: a registry in code, not a table. Each provider is one fixed credential under a well-known name, so
    # there is nothing per row to store. Ceiling: a second key of one kind, or an address the owner types, needs a
    # `provider` table (ADR 0071); add it then, with agent.provider becoming its id.
    kind: str
    label: str
    credential: str  # where it's kept: `held:<name>` (loam.chatgpt), else the name SecretStore.resolve finds
    runtimes: tuple[str, ...]  # what it powers; the first is the one runner-setup.sh is told to add
    egress: str  # the one host its runs reach (runner/egress-*.hosts)
    add: str  # `device_code`: signed in from the browser; `host`: a step on the computer loam runs on; `api_key`: pasted here


CHATGPT = Provider("chatgpt", "ChatGPT", f"held:{chatgpt.LOGIN}", ("opencode", "codex"), "chatgpt.com", "device_code")
CLAUDE = Provider("claude", "Claude", CLAUDE_TOKEN, ("claude-code",), "api.anthropic.com", "host")
ANTHROPIC = Provider("anthropic", "Anthropic API key", ANTHROPIC_KEY, ("claude-code",), "api.anthropic.com", "api_key")
OPENROUTER = Provider("openrouter", "OpenRouter", OPENROUTER_KEY, ("opencode",), "openrouter.ai", "api_key")
PROVIDERS = {p.kind: p for p in (CHATGPT, CLAUDE, ANTHROPIC, OPENROUTER)}
SUBSCRIPTIONS = [p for p in PROVIDERS.values() if p.add != "api_key"]  # what an agent without a `provider` runs on
KEYED = {p.kind: p for p in PROVIDERS.values() if p.add == "api_key"}  # what an agent's `provider` may name (loam.agents)
RUNTIME_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode"}
TOKEN_LIFE = timedelta(days=365)  # claude setup-token's token lasts a year (code.claude.com/docs/en/authentication)
EXPIRING = timedelta(days=30)  # before then, the card says to make a new one

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def runs_on(agent: sqlite3.Row | dict) -> str:
    """The kind of provider an agent runs on: its `provider`, or its runtime's subscription."""
    return agent["provider"] or next(p.kind for p in SUBSCRIPTIONS if agent["runtime"] in p.runtimes)


def egress(definition: sqlite3.Row | dict) -> str:
    """The one host an agent's runs reach, its provider's: what picks a run's network (loam.orchestrator.NETWORKS). A
    version from before agent.provider ran on its runtime's subscription."""
    return PROVIDERS[runs_on({"provider": "", **dict(definition)})].egress


# --- where Claude's token is (Setup's Agents screen asks the same, loam.agent_setup) -----------------------------------


def _kept(conn: sqlite3.Connection, store: secrets.SecretStore, name: str = CLAUDE_TOKEN) -> tuple[str, bool] | None:
    """`name` (Claude's token, or an API key) in loam's store: (when it was saved, whether this key reads it), or None."""
    row = conn.execute("SELECT value_enc, saved_at FROM stored_secret WHERE name = ?", (name,)).fetchone()
    if row is None:
        return None
    return row["saved_at"], isinstance(store.stored, secrets.Stored) and store.stored.readable(name, row["value_enc"])


def in_loam(conn: sqlite3.Connection, store: secrets.SecretStore, name: str = CLAUDE_TOKEN) -> bool:
    """`name` (Claude's token unless said) is saved in loam's store and can be read with this key."""
    kept = _kept(conn, store, name)
    return bool(kept and kept[1])


def claude_where(conn: sqlite3.Connection, store: secrets.SecretStore) -> str | None:
    """Where Claude's token is, as a run's bundle would find it: `elsewhere` (Infisical or the environment, first), `loam`
    (its store), or None. 503 while Infisical can't say."""
    try:
        if store.elsewhere(CLAUDE_TOKEN):
            return "elsewhere"
    except secrets.Unavailable:
        raise ApiError(503, "secrets_unavailable", "loam can't reach Infisical to see whether it has your Claude token. "
                       "Try again later") from None
    return "loam" if in_loam(conn, store) else None


# --- GET /providers -------------------------------------------------------------------------------------------------


def _elsewhere(store: secrets.SecretStore, p: Provider, built: frozenset[str] | None, down: set[str]) -> dict | None:
    """The card of `p`'s credential set in the environment or Infisical, which a run finds first; None when it isn't.
    Infisical is asked only while the runner may have a runtime of it (as Setup's screen asks); while it can't be reached,
    the card says so (`unavailable`) and no other card waits on it: revoking ChatGPT never does. `down`, the request's
    own: once Infisical didn't answer, the next card doesn't wait for it again."""
    if os.environ.get(p.credential):
        return {"state": "elsewhere", "where": "elsewhere"}
    if built is not None and not built & set(p.runtimes):
        return None
    try:
        if not down and store.elsewhere(p.credential):
            return {"state": "elsewhere", "where": "elsewhere"}
    except secrets.Unavailable:
        down.add("infisical")
    if down:
        what = "your Claude token" if p is CLAUDE else f"your {KEY_NAME[p.kind]}"
        return {"state": "unavailable", "message": f"loam can’t reach Infisical to see whether it has {what}. Try again later."}
    return None


def _claude(conn: sqlite3.Connection, store: secrets.SecretStore, now: datetime, built: frozenset[str] | None, down: set[str]) -> dict:
    if found := _elsewhere(store, CLAUDE, built, down):
        return found
    kept = _kept(conn, store)
    if kept is None:
        return {"state": "not_connected"}
    saved_at, readable = kept
    expires = datetime.fromisoformat(saved_at) + TOKEN_LIFE
    state = ("unreadable" if not readable else "expired" if now >= expires else "expiring" if now >= expires - EXPIRING
             else "connected")
    return {"state": state, "where": "loam", "saved_at": saved_at, "expires_around": _iso(expires)}


# An API key's kind whose provider refused it at the last check, with when loam's copy then was saved: Failing until a
# check works, or another key is saved, however (here, Settings → Secrets). A key set on the computer loam runs on (None
# here when loam keeps no copy) is Failing until a check works or loam restarts: loam can't see it change there.
_refused: dict[str, str | None] = {}
# OpenRouter's credit as the last check said (_credit_of), with when, and when loam's copy of the key then was saved (as
# _refused): shown only while that copy is the one it was seen on, so a key saved since (Settings → Secrets too) shows
# none, and the page asks for a check. In this process only; GET /providers asks OpenRouter nothing.
_credit: dict[str, tuple[str | None, dict]] = {}


def _saved(conn: sqlite3.Connection, store: secrets.SecretStore, p: Provider) -> str | None:
    """When loam's copy of `p`'s key was saved, or None: what _refused and _credit follow the key by."""
    kept = _kept(conn, store, p.credential)
    return kept[0] if kept else None


def _credit_now(conn: sqlite3.Connection, store: secrets.SecretStore, p: Provider) -> dict | None:
    seen = _credit.get(p.kind)
    return seen[1] if seen and seen[0] == _saved(conn, store, p) else None


def _keyed(conn: sqlite3.Connection, store: secrets.SecretStore, p: Provider, built: frozenset[str] | None, down: set[str]) -> dict:
    """The card of an API key: Failing once its service refused it at a check, until a check works or loam restarts.
    loam's copy: until another is saved too, as _refused follows it. A key set on the computer loam runs on (#81): where
    it is stays `elsewhere`; Infisical out of reach still reads `unavailable`."""
    if found := _elsewhere(store, p, built, down):
        return (found | {"state": "failing"}) if found["state"] == "elsewhere" and p.kind in _refused else found
    kept = _kept(conn, store, p.credential)
    if kept is None:
        return {"state": "not_connected"}
    state = "unreadable" if not kept[1] else "failing" if p.kind in _refused and _refused[p.kind] == kept[0] else "connected"
    return {"state": state, "where": "loam", "saved_at": kept[0]}


def _chatgpt(conn: sqlite3.Connection, request: Request) -> dict:
    held = chatgpt.state(conn, auth.fernet(request.app.state.settings))
    if held is None:
        return {"state": "not_connected"}
    state = {"unreadable": "unreadable", "refused": "needs_sign_in"}.get(held, "connected")
    return {"state": state, "where": "loam", "saved_at": chatgpt.held(conn)}


def listing(conn: sqlite3.Connection, request: Request) -> list[dict]:
    """Each provider's card, never a value: its state (`connected`, `expiring`, `expired`, `needs_sign_in`, `failing`,
    `unreadable`, `elsewhere`, `unavailable` or `not_connected`), where it's kept, when it was saved, about when it expires
    (Claude's in loam's store), its runtimes and host, whether the runner has a runtime of it (and else the command that
    adds one), the agents on it (with whether each has Shell: on ChatGPT that reads your ChatGPT history, ADR 0006), and
    for OpenRouter its `credit` as the last check said (null: none since loam started)."""
    store = request.app.state.integrations.secrets
    built = store.settings.runner_runtimes
    now = request.app.state.integrations.now()
    live = conn.execute("SELECT id, name, runtime, provider, builtin_tools_json FROM agent WHERE deleted_at IS NULL"
                        " ORDER BY name COLLATE NOCASE, id").fetchall()
    out, down = [], set()
    for p in PROVIDERS.values():
        found = (_chatgpt(conn, request) if p is CHATGPT else _claude(conn, store, now, built, down) if p is CLAUDE
                 else _keyed(conn, store, p, built, down))
        runnable = None if built is None else bool(built & set(p.runtimes))
        out.append({"kind": p.kind, "label": p.label, "where": None, "saved_at": None, "expires_around": None, "message": None, **found,
                    "runtimes": list(p.runtimes), "egress": p.egress, "add": p.add, "runnable": runnable,
                    "not_built": agents.not_built(p.runtimes[0], built) if runnable is False else None,
                    "used_by": [{"id": a["id"], "name": a["name"], "shell": "bash" in json.loads(a["builtin_tools_json"])}
                                for a in live if runs_on(a) == p.kind],
                    "credit": _credit_now(conn, store, p) if p.kind in _credit and found["state"] != "not_connected" else None})
    return out


@owner_router.get("/providers")
def get_providers(conn: Conn, request: Request) -> dict:
    """The cards, and the runtimes the runner has (sorted; null when loam doesn't know), for the command that adds one."""
    built = request.app.state.integrations.secrets.settings.runner_runtimes
    return {"providers": listing(conn, request), "runtimes": None if built is None else sorted(built)}


# --- ChatGPT, signed in from the browser ----------------------------------------------------------------------------

WHOSE = ("Signing loam in to ChatGPT decides whose account your agents’ work goes to, so it needs the 6-digit code your "
         "authenticator app shows now.")
REMOVING = "Signing loam out of ChatGPT stops the agents that run on it, so it needs the 6-digit code your authenticator app shows now."
REFUSED = f"OpenAI didn’t start the sign-in. {chatgpt.PREREQUISITE[0].upper()}{chatgpt.PREREQUISITE[1:]}, then try again. Nothing changed."
UNREADABLE = "OpenAI answered in a way loam can’t read, so the sign-in didn’t start. Nothing changed: try again later."
UNREACHABLE = "loam couldn’t reach OpenAI. Check the computer loam runs on is online, then try again. Nothing changed."
EXPIRED = "The code ran out after 15 minutes. Nothing changed."
ENDED = "OpenAI ended the sign-in without connecting loam. Nothing changed: start again."


@dataclass
class _Pending:
    device_auth_id: str  # with the code, it redeems the sign-in: never answered
    user_code: str
    interval: int  # seconds OpenAI asks between polls
    expires_at: datetime
    next_poll: datetime
    polling: bool = False  # a poll is asking OpenAI now: another (a second tab) answers `waiting` meanwhile


_pending: dict[str, _Pending] = {}  # by the session's id_hash: one sign-in each, a new start replacing it
_pending_lock = threading.Lock()


class Code(BaseModel):
    code: auth.Code = ""  # the 6-digit code; without it, 400 code_required says why it's needed


def _shown(p: _Pending, now: datetime) -> dict:
    return {"user_code": p.user_code, "verify_url": chatgpt.VERIFY_URL, "expires_at": _iso(p.expires_at),
            "poll_after_s": max(math.ceil((p.next_poll - now).total_seconds()), 1)}


def _mine(session: sqlite3.Row, now: datetime) -> _Pending | None:
    """This session's sign-in waiting for its code, if it hasn't run out; under the lock."""
    p = _pending.get(session["id_hash"])
    return p if p is not None and now < p.expires_at else None


def _drop(session: sqlite3.Row, p: _Pending) -> None:
    """Forget `p`, unless a new start replaced it meanwhile."""
    with _pending_lock:
        if _pending.get(session["id_hash"]) is p:
            del _pending[session["id_hash"]]


@owner_router.post("/providers/chatgpt/sign-in", status_code=201)
def start_sign_in(body: Code, session: auth.Session, request: Request, conn: Conn) -> dict:
    """The body (422), the lockout (429), the code (400), then OpenAI asked for a device code, and only then the code's
    step claimed: a start OpenAI refuses leaves the code usable."""
    step = auth.code_if_needed(conn, request, body.code, True, "Signing loam in to ChatGPT", WHOSE)
    try:
        started = chatgpt.start(request.app.state.integrations.transport)
    except chatgpt.Refused as exc:
        log.info("ChatGPT sign-in not started: %s", exc)
        raise ApiError(502, "provider_refused", REFUSED) from None
    except chatgpt.LoginError as exc:
        log.info("ChatGPT sign-in not started: %s", exc)
        raise ApiError(502, "provider_unreadable", UNREADABLE) from None
    except httpx.HTTPError as exc:
        log.info("ChatGPT sign-in not started: %s", type(exc).__name__)
        raise ApiError(503, "provider_unavailable", UNREACHABLE) from None
    with db.write(conn):
        auth.claim_step(conn, step)
    now = request.app.state.integrations.now()
    p = _Pending(started["device_auth_id"], started["user_code"], started["interval"],
                 now + timedelta(seconds=chatgpt.LOGIN_TIMEOUT), now + timedelta(seconds=started["interval"]))
    with _pending_lock:
        for key in [k for k, old in _pending.items() if old.expires_at <= now]:  # what ran out, so the dict stays small
            del _pending[key]
        _pending[session["id_hash"]] = p
    return _shown(p, now)


@owner_router.get("/providers/chatgpt/sign-in")
def get_sign_in(session: auth.Session, request: Request) -> dict:
    """This session's sign-in waiting for its code, for a page reloaded meanwhile, or null."""
    now = request.app.state.integrations.now()
    with _pending_lock:
        p = _mine(session, now)
        return {"pending": _shown(p, now) if p else None}


@owner_router.post("/providers/chatgpt/sign-in/poll")
def poll_sign_in(session: auth.Session, request: Request, conn: Conn) -> dict:
    """`waiting` (asked OpenAI, or too soon to ask again), `connected` (saved and audited), `expired` or `failed`, each
    with words when there's anything to say. 404 without a sign-in this session started."""
    now = request.app.state.integrations.now()
    with _pending_lock:
        p = _pending.get(session["id_hash"])
        if p is None:
            raise ApiError(404, "not_found", "No ChatGPT sign-in is waiting here. Start one again.")
        if now >= p.expires_at:
            del _pending[session["id_hash"]]
            return {"state": "expired", "message": EXPIRED}
        if p.polling or now < p.next_poll:  # one call to OpenAI at a time, at most one per its interval, however often asked
            return {"state": "waiting", "poll_after_s": _shown(p, now)["poll_after_s"]}
        p.next_poll, p.polling = now + timedelta(seconds=p.interval), True
    try:
        tokens = chatgpt.poll({"device_auth_id": p.device_auth_id, "user_code": p.user_code}, request.app.state.integrations.transport)
        if tokens is None:
            return {"state": "waiting", "poll_after_s": p.interval}
        chatgpt.finish(conn, auth.fernet(request.app.state.settings), tokens, now, auth.client_ip(request), session["id_hash"][:16])
    except chatgpt.LoginError as exc:
        log.info("ChatGPT sign-in ended: %s", exc)
        _drop(session, p)
        return {"state": "failed", "message": ENDED}
    except httpx.HTTPError:
        return {"state": "waiting", "poll_after_s": p.interval, "message": "loam couldn’t reach OpenAI just now. It asks again."}
    finally:
        with _pending_lock:
            p.polling = False
    _drop(session, p)
    return {"state": "connected"}


@owner_router.delete("/providers/chatgpt/sign-in", status_code=204)
def cancel_sign_in(session: auth.Session) -> Response:
    """Forget this session's sign-in. Not gated: it only drops what loam waits for."""
    with _pending_lock:
        _pending.pop(session["id_hash"], None)
    return Response(status_code=204)


@owner_router.delete("/providers/chatgpt", status_code=204)
def remove_chatgpt(body: Code, session: auth.Session, request: Request, conn: Conn) -> Response:
    """Sign loam out of ChatGPT: the body (422), the lockout (429), a login to remove (404), the code (400), then the
    login deleted and audited (`removed`) in the write that claims the code's step. Allowed while agents run on it."""
    auth.refuse_if_locked(conn, request)
    if chatgpt.held(conn) is None:
        raise ApiError(404, "not_found", "loam holds no ChatGPT login")
    step = auth.code_if_needed(conn, request, body.code, True, "Signing loam out of ChatGPT", REMOVING)
    try:
        chatgpt.sign_out(conn, auth.client_ip(request), session["id_hash"][:16], claim=lambda: auth.claim_step(conn, step))
    except LookupError:  # removed meanwhile: rolled back, the code with it
        raise ApiError(404, "not_found", "loam holds no ChatGPT login") from None
    return Response(status_code=204)


@owner_router.post("/providers/{kind}/test")
def check_provider(kind: str, request: Request, conn: Conn) -> dict:
    """Check now. ChatGPT: the account asked for its models, which refreshes the login first when it needs it. An API key:
    its service asked about it with the key a run would get (Anthropic for its models, OpenRouter for the key's credit).
    Not gated (ADR 0061: it reaches only what you chose). Claude: 409, loam asks Anthropic nothing with your token (ADR
    0062)."""
    if kind == CLAUDE.kind:
        raise ApiError(409, "not_testable", "loam doesn’t check your Claude token with Anthropic itself: an agent’s next run shows it works.")
    if kind in KEYED:
        said = _key_facts(KEYED[kind], request, conn)
        if "credit" in said:
            return {"ok": True, "detail": f"Works: {credit_words(said['credit'])}."}
        return {"ok": True, "detail": f"Works: Anthropic lists {len(said['models'])} Claude model{'s' * (len(said['models']) != 1)} for the key."}
    if kind != CHATGPT.kind:
        raise ApiError(404, "not_found", f"No provider {kind!r}")
    env = request.app.state.integrations
    try:
        offered = chatgpt.models(conn, auth.fernet(request.app.state.settings), env.transport, env.now)
    except ApiError as exc:
        words = {"subscription_expired": "OpenAI no longer accepts loam’s login: sign in again.",
                 "subscription_missing": "loam has no ChatGPT login it can read: sign in."}.get(exc.code)
        if words is None:
            raise
        raise ApiError(409, exc.code, words) from None
    return {"ok": True, "detail": f"Works: your account offers {len(offered)} model{'s' * (len(offered) != 1)} in Codex."}


@owner_router.get("/providers/{kind}/models")
def provider_models(kind: str, request: Request, conn: Conn, runtime: Literal["codex", "opencode"] | None = None) -> dict:
    """For the agent page's Model list, your session only: what the provider offers that the agent can run, its default
    first. ChatGPT (`?runtime=codex` or `opencode`): the models your account offers in Codex that the runtime can run
    (loam.chatgpt.runnable); 409 without a working login or a model the runtime can run, 503 when Codex can't answer now.
    The Anthropic API key: the Claude models Anthropic lists for it, newest first; 409 without a key or when Anthropic
    refuses it, 503 when it can't answer now. OpenRouter: its public list's models that can call tools, newest first, asked
    without the key (none is needed); 503 when it can't answer now. Claude's subscription: 409, as loam asks Anthropic
    nothing with its token."""
    if kind == CHATGPT.kind:
        if runtime is None:
            raise ApiError(422, "invalid", "Say which runtime the models are for: ?runtime=codex or ?runtime=opencode")
        env = request.app.state.integrations
        return {"models": chatgpt.runnable(chatgpt.models(conn, auth.fernet(request.app.state.settings), env.transport, env.now), runtime)}
    if kind == CLAUDE.kind:
        raise ApiError(409, "not_listable", "loam doesn’t ask Anthropic with your Claude token: type the model’s name, or leave it"
                       " empty for Claude Code’s default.")
    if kind == OPENROUTER.kind:
        return {"models": _openrouter_models(request.app.state.integrations.transport)}
    if kind not in KEYED:
        raise ApiError(404, "not_found", f"No provider {kind!r}")
    return {"models": _key_facts(KEYED[kind], request, conn)["models"]}


# --- An API key: Anthropic's (#74) or OpenRouter's (#75), pasted here --------------------------------------------------

ANTHROPIC_API = "https://api.anthropic.com"  # fixed in code, never typed: a key is only ever sent here
OPENROUTER_API = "https://openrouter.ai/api/v1"  # the same for an OpenRouter key
ANTHROPIC_VERSION = "2023-06-01"  # the Messages API's version header, which every request to it carries
BRAND = {"anthropic": "Anthropic", "openrouter": "OpenRouter"}  # who checks the key, in words
CONSOLE = {"anthropic": "console.anthropic.com", "openrouter": "openrouter.ai/keys"}  # where it's made and deleted
KEY_NAME = {"anthropic": "Anthropic API key", "openrouter": "OpenRouter key"}  # the key, in words
SUBSCRIPTION_TOKEN = ("sk-ant-oat", "That’s a Claude subscription token, from claude setup-token, not an API key. loam doesn’t take"
                                    " it here: see Claude, on this page. Nothing was saved.")
# A clearly wrong credential, refused before anything else, in words, never echoed.
WRONG = {"anthropic": (SUBSCRIPTION_TOKEN,
                       ("sk-ant-admin", "That’s an Admin API key, which manages your Anthropic organization: never one for agents. "
                                        "Make an API key scoped to one workspace, the one you keep for loam. Nothing was saved."),
                       ("sk-or-", "That’s an OpenRouter key, not an Anthropic one: connect it under OpenRouter, on this page. Nothing was saved.")),
         "openrouter": (SUBSCRIPTION_TOKEN,
                        ("sk-ant-", "That’s an Anthropic key, not an OpenRouter one: connect it as the Anthropic API key, on this page."
                                    " Nothing was saved."))}
WORKSPACE = ("Anthropic didn’t take that key as it is (400): a key scoped to the organization needs a workspace named, which "
             "loam doesn’t do. Make a key scoped to one workspace, the one you keep for loam, and use that.")
# staff-engineer: OpenRouter's management keys look like any other (sk-or-v1-), so only its GET /key tells one.
MANAGEMENT = ("That’s an OpenRouter management key, which manages your account and can’t run models. Make an ordinary API key "
              "at openrouter.ai/keys, with a credit limit, and use that.")
SAVING = "Saving a key your agents run on needs the 6-digit code your authenticator app shows now."
REMOVING_KEY = "Removing a key your agents run on stops them, so it needs the 6-digit code your authenticator app shows now."


def _key_refused(p: Provider) -> str:
    return (f"{BRAND[p.kind]} didn’t accept that key. Check you copied all of it, and that it hasn’t been deleted at "
            f"{CONSOLE[p.kind]}. Nothing was saved.")


def _key_dead(p: Provider, there: bool) -> str:
    """`there`: the key is set on the computer loam runs on, so it's replaced there, as the card says."""
    if there:
        return (f"{BRAND[p.kind]} doesn’t accept the key set on the computer loam runs on any more: make a new one at "
                f"{CONSOLE[p.kind]} and replace it there: in Infisical, then press Check now; in .env, then restart loam.")
    return f"{BRAND[p.kind]} doesn’t accept the key loam has any more: replace it, or check it wasn’t deleted at {CONSOLE[p.kind]}."


def _set_there(store: secrets.SecretStore, p: Provider, saved: str | None) -> bool:
    """Whether the key a run gets is set on the computer loam runs on: surely when loam keeps no copy (else: as the card
    says, Infisical asked; out of reach, loam's copy is assumed)."""
    if saved is None:
        return True
    try:
        return bool(store.elsewhere(p.credential))
    except secrets.Unavailable:
        return False


class KeyIn(BaseModel):
    key: SecretStr = SecretStr("")  # SecretStr: no repr, traceback or log of the model shows it. Checked in the route, after its kind
    code: auth.Code = ""


def _key_kind(kind: str) -> Provider:
    if kind not in KEYED:
        raise ApiError(404, "not_found", f"No API key provider {kind!r}")
    return KEYED[kind]


class _Refused(Exception):
    """The service refused the key. `said`: why, when it's a key of the wrong sort rather than one it doesn't take at all
    (401, 403): Anthropic answering 400, as it does a key scoped to the organization without a workspace named (loam names
    none: WORKSPACE), or an OpenRouter management key (MANAGEMENT)."""

    def __init__(self, said: str | None = None):
        self.said = said


def _ask(p: Provider, url: str, transport: httpx.BaseTransport | None, headers: dict | None = None,
         params: dict | None = None) -> httpx.Response:
    """GET `url`, a constant here, from loam's server, 10 s at most. 429 busy while two checks run already (connections'
    own bound, secrets_api._CHECKS: each may wait out its timeout); 503 provider_unavailable when it can't be reached."""
    if not secrets_api._CHECKS.acquire(blocking=False):
        raise ApiError(429, "busy", "loam is checking other connections right now. Try again in a minute")
    try:
        with httpx.Client(timeout=secrets.HTTP_TIMEOUT, transport=transport, headers={"User-Agent": "loam/1 (+agents)"}) as client:
            return client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        log.info("%s not reached: %s", BRAND[p.kind], type(exc).__name__)
        raise ApiError(503, "provider_unavailable", f"loam couldn’t reach {BRAND[p.kind]} just now. Check the computer loam runs on is"
                                                    " online, then try again.") from None
    finally:
        secrets_api._CHECKS.release()


def _read(p: Provider, r: httpx.Response, read):
    """`read` of a 200's JSON. Only what `read` takes is read: the body is never answered or logged. 503
    provider_unavailable for anything else, or a body `read` can't take."""
    try:
        if r.status_code == 200:
            return read(r.json())
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    log.info("%s answered %s", BRAND[p.kind], r.status_code)
    raise ApiError(503, "provider_unavailable", f"{BRAND[p.kind]} didn’t answer as expected ({r.status_code}). Try again in a minute.")


def _credit_of(body: dict) -> dict:
    """OpenRouter's GET /key, its numbers only (never its label): the key's credit limit (None: it has none), what's left
    of it and what it has used, in US dollars, and whether it's a management key."""
    data = body["data"]
    limit, left, used = data["limit"], data.get("limit_remaining"), data.get("usage") or 0
    for v in (limit, left, used):
        if v is not None and (isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v)):
            raise TypeError("not a number")
    return {"limit": limit, "left": None if limit is None else left, "used": used, "management": data.get("is_management_key") is True}


def _tried(p: Provider, key: str, transport: httpx.BaseTransport | None) -> dict:
    """What the key's service says of it, asked from loam's server: Anthropic `{"models": [its Claude models' ids, newest
    first]}`, OpenRouter `{"credit": {limit, left, used}}`; _Refused when it refuses the key."""
    if p is ANTHROPIC:  # staff-engineer: one page of 1,000 models, Anthropic's most; it lists a few dozen.
        r = _ask(p, f"{ANTHROPIC_API}/v1/models", transport, {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}, {"limit": 1000})
        if r.status_code in (400, 401, 403):
            raise _Refused(WORKSPACE if r.status_code == 400 else None)
        return {"models": _read(p, r, lambda body: [m["id"] for m in body["data"] if isinstance(m["id"], str) and m["id"].startswith("claude-")])}
    r = _ask(p, f"{OPENROUTER_API}/key", transport, {"Authorization": f"Bearer {key}"})
    if r.status_code in (401, 403):
        raise _Refused()
    credit = _read(p, r, _credit_of)
    if credit.pop("management"):
        raise _Refused(MANAGEMENT)
    return {"credit": credit}


def _key_facts(p: Provider, request: Request, conn: sqlite3.Connection) -> dict:
    """`_tried` with the key a run would get (Infisical, the environment, then loam's store): the card is Failing while the
    service refuses it (409 provider_refused), as it was again once it doesn't (Connected, or Set on the computer loam
    runs on), another key is saved or loam restarts."""
    try:
        key = request.app.state.integrations.secrets.resolve(p.credential)
    except secrets.SecretError as exc:
        raise ApiError(503, "secrets_unavailable", f"loam can't read {p.credential} now: {exc}") from None
    if not key:
        raise ApiError(409, "subscription_missing", f"loam has no {KEY_NAME[p.kind]}: connect one in Settings → Agents → Providers.")
    try:
        said = _tried(p, key, request.app.state.integrations.transport)
    except _Refused as refused:
        store = request.app.state.integrations.secrets
        _refused[p.kind] = saved = _saved(conn, store, p)
        _credit.pop(p.kind, None)
        raise ApiError(409, "provider_refused", refused.said or _key_dead(p, _set_there(store, p, saved))) from None
    _seen(p, said, request, conn)
    return said


def _seen(p: Provider, said: dict, request: Request, conn: sqlite3.Connection) -> None:
    """A check the key passed: not Failing; OpenRouter's credit kept, with when, for the copy of the key loam has now."""
    _refused.pop(p.kind, None)
    if "credit" in said:
        _credit[p.kind] = (_saved(conn, request.app.state.integrations.secrets, p),
                           said["credit"] | {"checked_at": _iso(request.app.state.integrations.now())})


def _money(usd: float) -> str:
    return f"${usd:,.2f}"


def credit_words(credit: dict) -> str:
    """"$6.90 credit left of a $10.00 limit", or that the key has none, with what it used."""
    if credit["limit"] is None:
        return f"the key has no credit limit, so nothing caps what agents spend ({_money(credit['used'])} used)"
    if credit["left"] is None:  # OpenRouter didn't say: never shown as $0.00
        return f"a {_money(credit['limit'])} credit limit, what's left of it unknown"
    return f"{_money(credit['left'])} credit left of a {_money(credit['limit'])} limit"


def _openrouter_models(transport: httpx.BaseTransport | None) -> list[str]:
    """OpenRouter's public model list (no key sent), in its order, newest first: only the models that can call tools (its
    `supported_parameters` has `tools`), as an agent needs them to reach loam, and only ids an agent's Model takes."""
    r = _ask(OPENROUTER, f"{OPENROUTER_API}/models", transport)
    listed = _read(OPENROUTER, r, lambda body: [m for m in body["data"] if isinstance(m, dict)])
    return [m["id"] for m in listed if isinstance(m.get("id"), str) and agents.OPENROUTER_MODEL.fullmatch(m["id"])
            and len(m["id"]) <= agents.MODEL_MAX and "tools" in (m.get("supported_parameters") or [])]


@owner_router.post("/providers/{kind}/connect")
def connect_key(kind: str, body: KeyIn, session: auth.Session, request: Request, conn: Conn) -> dict:
    """Connect or replace an API key, as the module says: the body (422), the lockout (429), the name set elsewhere (409,
    503), the key tried with its service (400 provider_refused, counted against the lockouts unless it's a key of the
    wrong sort: Anthropic asking for a workspace, an OpenRouter management key; 429 busy; 503 provider_unavailable), the
    code (400), then one write. Answers the card, with OpenRouter's credit."""
    p = _key_kind(kind)
    key = body.key.get_secret_value().strip()
    if why := secrets_api._unkept(key):
        raise ApiError(422, "invalid", f"The key: {why}. Nothing was saved.")
    if said := next((words for prefix, words in WRONG.get(kind, ()) if key.startswith(prefix)), None):
        raise ApiError(422, "invalid", said)
    store = secrets_api._store(request)
    auth.refuse_if_locked(conn, request)
    secrets_api._refuse_elsewhere(store, [p.credential])
    secrets.remember_for(key, secrets_api.CHECKING_S)  # while it's checked: whatever that logs is scrubbed of it
    try:
        tried = _tried(p, key, request.app.state.integrations.transport)
    except _Refused as refused:
        if not refused.said:  # a key the service doesn't take: a browser left logged in can't try keys for free
            auth.count_failure(conn, request)
        raise ApiError(400, "provider_refused", f"{refused.said} Nothing was saved." if refused.said else _key_refused(p)) from None
    step = auth.code_if_needed(conn, request, body.code, True, f"Connecting the {KEY_NAME[p.kind]}", SAVING)
    ip = auth.client_ip(request)
    with db.write(conn):
        auth.claim_step(conn, step)
        secrets.remember(key)  # the change accepted: scrubbed for good, as POST /secrets does
        done = secrets.write(conn, store.stored, {p.credential: key}, [], ip, session["id_hash"][:16])
    secrets.log_changes(done, ip)  # committed: only now does the log say it happened
    _seen(p, tried, request, conn)
    return next(c for c in listing(conn, request) if c["kind"] == kind)


@owner_router.delete("/providers/{kind}", status_code=204)
def remove_key(kind: str, body: Code, session: auth.Session, request: Request, conn: Conn) -> Response:
    """Remove loam's copy of an API key: the body (422), the lockout (429), a key loam keeps (404), the code (400), then
    removed and audited in the write that claims the code's step. Allowed while agents run on it; the provider isn't
    told, so the key works there until it's deleted there."""
    p = _key_kind(kind)
    auth.refuse_if_locked(conn, request)
    gone = ApiError(404, "not_found", f"loam keeps no {KEY_NAME[p.kind]}")
    if not conn.execute("SELECT 1 FROM stored_secret WHERE name = ?", (p.credential,)).fetchone():
        raise gone
    step = auth.code_if_needed(conn, request, body.code, True, f"Removing the {KEY_NAME[p.kind]}", REMOVING_KEY)
    ip = auth.client_ip(request)
    try:
        with db.write(conn):
            auth.claim_step(conn, step)
            done = secrets.write(conn, None, {}, [p.credential], ip, session["id_hash"][:16])
    except LookupError:  # removed meanwhile: rolled back, the code with it
        raise gone from None
    secrets.log_changes(done, ip)
    _refused.pop(kind, None)
    _credit.pop(kind, None)
    return Response(status_code=204)
