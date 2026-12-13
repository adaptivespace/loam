"""Settings → Agents → Providers (ADR 0071): what your agents run on, a card each. A provider is a credential plus the
rules for using it: the runtimes it powers, the one host its runs reach, how it's added. A registry in code, not a
table: each is one credential under a well-known name, kept where it already was (the ChatGPT login in `held_secret`,
loam.chatgpt; Claude's token wherever SecretStore.resolve finds CLAUDE_CODE_OAUTH_TOKEN, ADR 0061).

`GET /providers` answers each one's state, read with no network call but the one Setup's Agents screen makes too
(Infisical asked whether it has Claude's token, only while the runner may have Claude Code): never a value. Infisical
out of reach leaves the other cards as they are, and Claude's says it can't be checked now. Until an agent picks its provider (#74), an agent runs
on its runtime's, so "used by" is the agents on its runtimes.

**ChatGPT signs in from the browser:** a start, gated by a fresh 6-digit code (it decides whose account your agents'
work goes to: a browser left logged in could otherwise point every OpenCode and Codex run at an account of its own),
then polls, each at most one call to OpenAI per the interval OpenAI asked for, then the login saved and audited
(loam.chatgpt.finish). The sign-in waiting for its code is kept in this process's memory, bound to the session that
started it (any other session's poll is 404), for 15 minutes; its device_auth_id never leaves the server. loam runs as
one process (loam.serve), so memory is enough: a restart forgets it, and the page says start again. Removing the login
takes the code too; Check now asks OpenAI for the account's models.

**Claude: no route here takes its token, ever** (Anthropic's terms, ADR 0062): the page guides the command on the
computer loam runs on, and checks again. Nor does loam call Anthropic with it, so Check now has nothing to ask (409).
"""

import json
import logging
import math
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from loam import agents, auth, chatgpt, db, secrets
from loam.http import ApiError, get_db
from loam.secrets import CLAUDE_TOKEN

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
    add: str  # `device_code`: signed in from the browser; `host`: a step on the computer loam runs on


CHATGPT = Provider("chatgpt", "ChatGPT", f"held:{chatgpt.LOGIN}", ("opencode", "codex"), "chatgpt.com", "device_code")
CLAUDE = Provider("claude", "Claude", CLAUDE_TOKEN, ("claude-code",), "api.anthropic.com", "host")
PROVIDERS = {p.kind: p for p in (CHATGPT, CLAUDE)}
TOKEN_LIFE = timedelta(days=365)  # claude setup-token's token lasts a year (code.claude.com/docs/en/authentication)
EXPIRING = timedelta(days=30)  # before then, the card says to make a new one

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# --- where Claude's token is (Setup's Agents screen asks the same, loam.agent_setup) -----------------------------------


def _kept(conn: sqlite3.Connection, store: secrets.SecretStore) -> tuple[str, bool] | None:
    """Claude's token in loam's store: (when it was saved, whether this key reads it), or None."""
    row = conn.execute("SELECT value_enc, saved_at FROM stored_secret WHERE name = ?", (CLAUDE_TOKEN,)).fetchone()
    if row is None:
        return None
    return row["saved_at"], isinstance(store.stored, secrets.Stored) and store.stored.readable(CLAUDE_TOKEN, row["value_enc"])


def in_loam(conn: sqlite3.Connection, store: secrets.SecretStore) -> bool:
    """Claude's token is saved in loam's store and can be read with this key."""
    kept = _kept(conn, store)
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


def _claude(conn: sqlite3.Connection, store: secrets.SecretStore, now: datetime, built: frozenset[str] | None) -> dict:
    """Claude's card. Infisical is asked only while the runner may have Claude Code (as Setup's screen asks); while it
    can't be reached, the card says so (`unavailable`) and no other card waits on it: revoking ChatGPT never does."""
    try:
        if os.environ.get(CLAUDE_TOKEN) or ((built is None or CLAUDE.runtimes[0] in built) and store.elsewhere(CLAUDE_TOKEN)):
            return {"state": "elsewhere", "where": "elsewhere"}
    except secrets.Unavailable:
        return {"state": "unavailable", "message": "loam can’t reach Infisical to see whether it has your Claude token. Try again later."}
    kept = _kept(conn, store)
    if kept is None:
        return {"state": "not_connected"}
    saved_at, readable = kept
    expires = datetime.fromisoformat(saved_at) + TOKEN_LIFE
    state = ("unreadable" if not readable else "expired" if now >= expires else "expiring" if now >= expires - EXPIRING
             else "connected")
    return {"state": state, "where": "loam", "saved_at": saved_at, "expires_around": _iso(expires)}


def _chatgpt(conn: sqlite3.Connection, request: Request) -> dict:
    held = chatgpt.state(conn, auth.fernet(request.app.state.settings))
    if held is None:
        return {"state": "not_connected"}
    state = {"unreadable": "unreadable", "refused": "needs_sign_in"}.get(held, "connected")
    return {"state": state, "where": "loam", "saved_at": chatgpt.held(conn)}


def listing(conn: sqlite3.Connection, request: Request) -> list[dict]:
    """Each provider's card, never a value: its state (`connected`, `expiring`, `expired`, `needs_sign_in`, `unreadable`,
    `elsewhere`, `unavailable` or `not_connected`), where it's kept, when it was saved, about when it expires (Claude's in loam's store), its
    runtimes and host, whether the runner has a runtime of it (and else the command that adds one), and the agents on it
    (with whether each has Shell: on ChatGPT that reads your ChatGPT history, ADR 0006)."""
    store = request.app.state.integrations.secrets
    built = store.settings.runner_runtimes
    now = request.app.state.integrations.now()
    # staff-engineer: until an agent picks its provider (agent.provider, #74), an agent runs on its runtime's
    # subscription, so "used by" is the agents on that provider's runtimes.
    live = conn.execute("SELECT id, name, runtime, builtin_tools_json FROM agent WHERE deleted_at IS NULL ORDER BY name COLLATE NOCASE, id").fetchall()
    out = []
    for p in PROVIDERS.values():
        found = _chatgpt(conn, request) if p is CHATGPT else _claude(conn, store, now, built)
        runnable = None if built is None else bool(built & set(p.runtimes))
        out.append({"kind": p.kind, "label": p.label, "where": None, "saved_at": None, "expires_around": None, "message": None, **found,
                    "runtimes": list(p.runtimes), "egress": p.egress, "add": p.add, "runnable": runnable,
                    "not_built": agents.not_built(p.runtimes[0], built) if runnable is False else None,
                    "used_by": [{"id": a["id"], "name": a["name"], "shell": "bash" in json.loads(a["builtin_tools_json"])}
                                for a in live if a["runtime"] in p.runtimes]})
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
    """Check now. ChatGPT: the account asked for its models, which refreshes the login first when it needs it. Not gated
    (ADR 0061: it reaches only what you chose). Claude: 409, loam asks Anthropic nothing with your token (ADR 0062)."""
    if kind == CLAUDE.kind:
        raise ApiError(409, "not_testable", "loam doesn’t check your Claude token with Anthropic itself: an agent’s next run shows it works.")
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
