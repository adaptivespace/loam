"""Settings → Setup's "Agents (optional)" (decision 5): the last item of "Finish setting up loam". The
installer and the scripts on the host do the Docker part (the runner, its networks, the orchestrator); loam never
gets the Docker socket, and nothing here starts a container. This item shows whether a subscription is there and picks
your chief of staff (ADR 0039).

**Agents are here** when the agent runner is built on this computer and the orchestrator answers (`here`): loam knows
the runner's runtimes from its environment (LOAM_RUNNER_RUNTIMES, which the scripts read from the runner image's label,
ADR 0045), and the orchestrator is the only holder of an orchestrator token, whose use loam records at most once a
minute while it long-polls GET /runs/due (loam.tokens._touch). Not here, the item is `unavailable`: Setup says what
agents add and where they're switched on, and doesn't count it as left, so an install without agents isn't nagged.

**Your subscriptions are the host's scripts' for now** (the owner, 2026-11-28, ADR 0062): Claude's token goes in with
scripts/claude-token.sh, the ChatGPT login with scripts/openai-login.sh. The item says whether each is there, where
`bundle._claude_token` would find Claude's (Infisical, the environment, loam's store) and loam's held login, and which
script adds one. It takes no token: Anthropic's terms bar third parties from collecting or storing Claude.ai
credentials, which a field here would make a feature of loam's.

**Done** (read at each answer of GET /walkthrough, never stored) once a chief of staff is picked and a subscription of a
runtime the runner has is there (`subscribed`): a ChatGPT login held, or Claude's token in the environment or loam's
store, or Infisical linked. None of it reads the network, as GET /walkthrough is asked at every login.
"""

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from loam import agents, chatgpt, secrets
from loam.bundle import CLAUDE_TOKEN
from loam.config import Settings
from loam.http import ApiError, get_db

# staff-engineer: the orchestrator's last use is touched at most once a minute (tokens.TOUCH_EVERY); it asks again within
# a long poll (orchestrator.WAIT), a call's timeout (TIMEOUT) and its longest backoff (BACKOFF_MAX) while loam is down.
# Five minutes is more than all of them together (tests/test_setup_agents.py holds it), so a working orchestrator never
# reads as gone. One stopped (orchestrator-switch.sh --stop) reads as agents not here once it's passed.
ORCHESTRATOR_SEEN = timedelta(minutes=5)
CHATGPT = frozenset({"opencode", "codex"})  # the runtimes that run on your ChatGPT login (loam.chatgpt)

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def here(conn: sqlite3.Connection, settings: Settings) -> bool:
    """The agent runner is built on this computer, and the orchestrator asked loam for due runs within ORCHESTRATOR_SEEN."""
    if not settings.runner_runtimes:
        return False
    since = (datetime.now(UTC) - ORCHESTRATOR_SEEN).isoformat(timespec="milliseconds").replace("+00:00", "Z")  # tokens._iso's form
    return conn.execute("SELECT 1 FROM orchestrator_token WHERE last_used_at >= ? LIMIT 1", (since,)).fetchone() is not None


def _in_loam(conn: sqlite3.Connection, store: secrets.SecretStore) -> bool:
    """Claude's token is saved in loam's store and can be read with this key."""
    row = conn.execute("SELECT value_enc FROM stored_secret WHERE name = ?", (CLAUDE_TOKEN,)).fetchone()
    return row is not None and isinstance(store.stored, secrets.Stored) and store.stored.readable(CLAUDE_TOKEN, row["value_enc"])


def subscribed(conn: sqlite3.Connection, store: secrets.SecretStore) -> bool:
    """A subscription of a runtime the runner has is there, read without a network call: a ChatGPT login loam holds, or
    Claude's token in the environment or loam's store, or Infisical linked."""
    built = store.settings.runner_runtimes or frozenset()
    if built & CHATGPT and chatgpt.held(conn):
        return True
    if "claude-code" not in built:
        return False
    # staff-engineer: with Infisical linked, it isn't asked here: GET /walkthrough is read at every login, and an outage
    # would hold each one up to its timeouts. The token counts as there, where claude-token.sh stores it, even when it
    # isn't (a known limit, ADR 0062); the screen asks Infisical when it's opened, and a run without one fails, saying so.
    # The upgrade: remember the screen's last answer from Infisical, and read that here.
    return bool(os.environ.get(CLAUDE_TOKEN)) or store.configured or _in_loam(conn, store)


def state(conn: sqlite3.Connection, store: secrets.SecretStore | None, left_once: bool) -> str | None:
    """The checklist item's state: `unavailable` while agents aren't here (or the caller can't say: no store), `done` once
    a subscription is there and a chief of staff is picked, else `skipped` if it was left once, or None."""
    if store is None or not here(conn, store.settings):
        return "unavailable"
    if subscribed(conn, store) and agents.chief_of_staff(conn) is not None:
        return "done"
    return "skipped" if left_once else None


def _claude(conn: sqlite3.Connection, store: secrets.SecretStore) -> str | None:
    """Where Claude's token is, as a run's bundle would find it: `elsewhere` (Infisical or the environment, first), `loam`
    (its store), or None."""
    try:
        if store.elsewhere(CLAUDE_TOKEN):
            return "elsewhere"
    except secrets.Unavailable:
        raise ApiError(503, "secrets_unavailable", "loam can't reach Infisical to see whether it has your Claude token. "
                       "Try again later") from None
    return "loam" if _in_loam(conn, store) else None


def status(conn: sqlite3.Connection, request: Request) -> dict:
    """What the item's screen shows: whether agents are here, the runtimes the runner has, where Claude's token is (null:
    nowhere, the runner has no Claude Code, or agents aren't here, when Infisical isn't asked), and whether loam holds a
    ChatGPT login (null: no runtime of the runner uses one). Never a value."""
    store = request.app.state.integrations.secrets  # its settings are the process's, as GET /walkthrough reads them
    built = store.settings.runner_runtimes or frozenset()
    is_here = here(conn, store.settings)
    return {"here": is_here, "runtimes": sorted(built),
            "claude": _claude(conn, store) if is_here and "claude-code" in built else None,
            "chatgpt": chatgpt.held(conn) is not None if built & CHATGPT else None}


@owner_router.get("/agent-setup")
def get_agent_setup(conn: Conn, request: Request) -> dict:
    return status(conn, request)
