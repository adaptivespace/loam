"""Settings → Setup's "Agents (optional)" (decision 5): the last item of "Finish setting up loam". The
installer and the scripts on the host do the Docker part (the runner, its networks, the orchestrator); loam never
gets the Docker socket, and nothing here starts a container. This item shows whether a subscription is there and picks
your chief of staff (ADR 0039).

**Agents are here** when the agent runner is built on this computer and the orchestrator answers (`here`): loam knows
the runner's runtimes from its environment (LOAM_RUNNER_RUNTIMES, which the scripts read from the runner image's label,
ADR 0045), and the orchestrator is the only holder of an orchestrator token, whose use loam records at most once a
minute while it long-polls GET /runs/due (loam.tokens._touch). Not here, the item is `unavailable`: Setup says what
agents add and where they're switched on, and doesn't count it as left, so an install without agents isn't nagged.

**Your subscriptions are Settings → Agents → Providers'** (loam.providers, ADR 0071, amending ADR 0062): the item
shows the same cards. Its status reads from there: where `bundle._claude_token` would find Claude's token (Infisical,
the environment, loam's store), and whether loam holds a ChatGPT login. Claude's token goes in on the host
(scripts/claude-token.sh): Anthropic's terms bar third parties from collecting or storing Claude.ai credentials, which
a field here would make a feature of loam's.

**Done** (read at each answer of GET /walkthrough, never stored) once a chief of staff is picked and a subscription of a
runtime the runner has is there (`subscribed`): a ChatGPT login held, an API key (Anthropic's, OpenRouter's) or Claude's
token in the environment or loam's store, or Infisical linked. None of it reads the network, as GET /walkthrough is asked at every login.

**Your assistant** (#91, the Notes page's Make it intelligent; ADR 0039's amendment): `POST /agent-setup/assistant` makes
your chief of staff able to answer about your notes, in one write. With none picked, it makes one, called Assistant, from
the soul loam ships (loam/defaults/chief-of-staff), with a new agent's narrowest scopes (agents.NEW_SCOPES: the goals
given to it, which it reports back on), Read on the notes base you name and nothing else, picks it as your chief of
staff, and runs it on the first provider in Providers' order that works and whose runtime the runner has (`runs_on`).
With one picked, it gives it Read on that base, only when the body names it (`agent_id`): an agent you have is never
changed unless the page said so. Pressed twice, the second finds a chief of staff that reads the base and changes nothing.
A new one costs at most ASSISTANT_COST a run where that's enforced; `GET /agent-setup/assistant` says what it would run on,
its model too, before you press. Notes switched off are refused (`409 notes_off`): no agent reads them.
"""

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from importlib import resources
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from loam import agents, chatgpt, db, levels, providers, secrets
from loam.config import Settings
from loam.errors import NotFound
from loam.http import ApiError, get_db
from loam.secrets import CLAUDE_TOKEN

# staff-engineer: the orchestrator's last use is touched at most once a minute (tokens.TOUCH_EVERY); it asks again within
# a long poll (orchestrator.WAIT), a call's timeout (TIMEOUT) and its longest backoff (BACKOFF_MAX) while loam is down.
# Five minutes is more than all of them together (tests/test_setup_agents.py holds it), so a working orchestrator never
# reads as gone. One stopped (orchestrator-switch.sh --stop) reads as agents not here once it's passed.
ORCHESTRATOR_SEEN = timedelta(minutes=5)
CHATGPT = frozenset(providers.CHATGPT.runtimes)  # the runtimes that run on your ChatGPT login (loam.chatgpt)
WORKS = frozenset({"connected", "expiring", "elsewhere"})  # a provider's card whose agents run now (lib/providers `works`)
ASSISTANT = "Assistant"  # the chief of staff made for you
# staff-engineer: a new agent's cost per run is 0, no limit (agents.AgentCreate); the assistant's answers and changes cost
# cents, so $2 a run (API.md's own example) stops a runaway, on Claude Code (--max-budget-usd, loam.bundle). OpenCode doesn't enforce it
# (ADR 0071): there an OpenRouter key's credit limit is the cap, which its card warns about when it has none.
ASSISTANT_COST = 2.0
SOUL = resources.files("loam") / "defaults" / "chief-of-staff" / "soul.md"  # its soul, generic: nothing of anyone's

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def here(conn: sqlite3.Connection, settings: Settings) -> bool:
    """The agent runner is built on this computer, and the orchestrator asked loam for due runs within ORCHESTRATOR_SEEN."""
    if not settings.runner_runtimes:
        return False
    since = (datetime.now(UTC) - ORCHESTRATOR_SEEN).isoformat(timespec="milliseconds").replace("+00:00", "Z")  # tokens._iso's form
    return conn.execute("SELECT 1 FROM orchestrator_token WHERE last_used_at >= ? LIMIT 1", (since,)).fetchone() is not None


def subscribed(conn: sqlite3.Connection, store: secrets.SecretStore) -> bool:
    """A subscription of a runtime the runner has is there, read without a network call: a ChatGPT login loam holds, an
    API key (Anthropic's, OpenRouter's) for a runtime the runner has in the environment or loam's store, or Claude's token
    there, or Infisical linked."""
    built = store.settings.runner_runtimes or frozenset()
    if built & CHATGPT and chatgpt.held(conn):
        return True
    if any(built & set(p.runtimes) and (os.environ.get(p.credential) or providers.in_loam(conn, store, p.credential))
           for p in providers.KEYED.values()):
        return True
    if "claude-code" not in built:
        return False
    # staff-engineer: with Infisical linked, it isn't asked here: GET /walkthrough is read at every login, and an outage
    # would hold each one up to its timeouts. The token counts as there, where claude-token.sh stores it, even when it
    # isn't (a known limit, ADR 0062); the screen asks Infisical when it's opened, and a run without one fails, saying so.
    # The upgrade: remember the screen's last answer from Infisical, and read that here.
    return bool(os.environ.get(CLAUDE_TOKEN)) or store.configured or providers.in_loam(conn, store)


def state(conn: sqlite3.Connection, store: secrets.SecretStore | None, left_once: bool) -> str | None:
    """The checklist item's state: `unavailable` while agents aren't here (or the caller can't say: no store), `done` once
    a subscription is there and a chief of staff is picked, else `skipped` if it was left once, or None."""
    if store is None or not here(conn, store.settings):
        return "unavailable"
    if subscribed(conn, store) and agents.chief_of_staff(conn) is not None:
        return "done"
    return "skipped" if left_once else None


def status(conn: sqlite3.Connection, request: Request) -> dict:
    """What the item's screen shows: whether agents are here, the runtimes the runner has, where Claude's token is (null:
    nowhere, the runner has no Claude Code, or agents aren't here, when Infisical isn't asked), and whether loam holds a
    ChatGPT login (null: no runtime of the runner uses one). Never a value."""
    store = request.app.state.integrations.secrets  # its settings are the process's, as GET /walkthrough reads them
    built = store.settings.runner_runtimes or frozenset()
    is_here = here(conn, store.settings)
    return {"here": is_here, "runtimes": sorted(built),
            "claude": providers.claude_where(conn, store) if is_here and "claude-code" in built else None,
            "chatgpt": chatgpt.held(conn) is not None if built & CHATGPT else None}


@owner_router.get("/agent-setup")
def get_agent_setup(conn: Conn, request: Request) -> dict:
    return status(conn, request)


# --- Your assistant (#91) --------------------------------------------------------------------------------------------


def runs_on(cards: list[dict], built: frozenset[str] | None) -> tuple[str, list[str]] | None:
    """What a new assistant runs on: the first provider in Providers' order (`providers.listing`'s cards) that works now
    and whose runtimes the runner has, with those runtimes in the provider's order; None when none does. Connected to
    ChatGPT alone, it's OpenCode or Codex, never Claude Code."""
    for card in cards:
        have = [r for r in providers.PROVIDERS[card["kind"]].runtimes if built and r in built]
        if card["state"] in WORKS and have:
            return card["kind"], have
    return None


def _definition(conn: sqlite3.Connection, request: Request) -> dict:
    """The new assistant's provider (`kind`, its card's), runtime, `provider` and model, asked before the write (`listing` asks Infisical; ChatGPT's and
    OpenRouter's models are asked of them, as the agent page asks): `409 no_provider` when nothing it could run on works.
    Its model is the provider's default, the first of its list (an agent page's preselection); empty for Claude's, which
    is Claude Code's own."""
    built = request.app.state.settings.runner_runtimes
    found = runs_on(providers.listing(conn, request), built)
    if found is None:
        raise ApiError(409, "no_provider", "Nothing your assistant could run on works yet: connect what it runs on first")
    kind, runtimes = found
    provider = kind if kind in providers.KEYED else ""
    if kind in ("claude", "anthropic"):
        return {"kind": kind, "runtime": runtimes[0], "provider": provider, "model": ""}
    refused = None
    for runtime in runtimes:  # OpenCode first, as the agent page picks it; Codex when OpenCode can run none of the models
        try:
            models = providers.provider_models(kind, request, conn, runtime if kind == "chatgpt" else None)["models"]
        except ApiError as exc:
            refused = exc
            continue
        if models:
            return {"kind": kind, "runtime": runtime, "provider": provider, "model": models[0]}
    raise refused or ApiError(409, "no_provider", "Your provider offers no model your assistant could run")


class AssistantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int  # the notes it reads: the base kept in loam, as the Notes page names it
    agent_id: int | None = None  # your chief of staff, to give it Read on them; None: make the assistant, unless it reads them


def _changed(chief: sqlite3.Row | None) -> ApiError:
    """Your chief of staff isn't the one the page showed: picked, replaced or deleted since (another tab, Settings)."""
    return ApiError(409, "setup_changed", "Your chief of staff changed meanwhile: look again", extra={"chief_of_staff_id": chief and chief["id"]})


def _clear(found: sqlite3.Row, chief: sqlite3.Row | None) -> None:
    """Read on the notes, for your chief of staff, or a new agent (None): refused in words when they're above its
    clearance. The clearance is never raised here: that takes the 6-digit code, on the agent's Access tab."""
    level, clearance = agents.vault_level_of(found), chief["clearance"] if chief is not None else levels.NEW_AGENT
    if not levels.above(level, clearance):
        return
    if chief is None:
        raise ApiError(409, "clearance", f"Your notes are {level.capitalize()}, and a new agent may read only up to {clearance.capitalize()}:"
                                         " make the assistant in Settings → Agents and raise what it may read there (it asks for your 6-digit code),"
                                         " or lower your notes' level in Settings → Sources")
    raise ApiError(409, "clearance", f"Your notes are {level.capitalize()} and {chief['name']} may read only up to {clearance.capitalize()}:"
                                     f" raise what {chief['name']} may read on its Access tab in Settings → Agents (it asks for your 6-digit code)")


def _base(conn: sqlite3.Connection, vault_id: int) -> sqlite3.Row:
    """The notes the assistant is to read: there, and switched on (a switched-off vault reads nothing, so it never would)."""
    if (found := agents.vault(conn, vault_id)) is None:
        raise NotFound("No such notes")
    if not found["enabled"]:
        raise ApiError(409, "notes_off", f"{found['name']} is switched off, so no agent can read it: switch it on in Settings → Sources first")
    return found


@owner_router.get("/agent-setup/assistant")
def get_assistant(conn: Conn, request: Request) -> dict:
    """What a new assistant would run on, for the page to say before you press (`_definition`, the network included):
    `kind` (the provider's card), `runtime`, `provider`, `model` and `max_cost_usd`. `409 no_provider` when nothing works."""
    return _definition(conn, request) | {"max_cost_usd": ASSISTANT_COST}


def assistant(conn: sqlite3.Connection, body: AssistantIn, made: dict | None) -> tuple[sqlite3.Row, bool]:
    """Your assistant, inside the caller's write (this route's, or Make it intelligent's: loam.knowledge_setup): your chief
    of staff as it reads the notes, and whether it was made now. `made`: `_definition`'s, asked before the write (the
    network), or None when the page named your chief of staff."""
    found = _base(conn, body.vault_id)  # switched off meanwhile: refused all the same
    chief = agents.chief_of_staff(conn)
    if chief is not None and agents.vault_level(conn, chief["id"], body.vault_id) and body.agent_id in (None, chief["id"]):
        return chief, False  # it reads them already: pressed twice, or in another tab
    if (chief["id"] if chief else None) != body.agent_id or (chief is None and made is None):
        raise _changed(chief)
    if chief is not None:  # no grant on them, or one above its clearance, which _clear says
        _clear(found, chief)
        grants = [g for g in agents.vault_grants(chief) if g["vault_id"] != body.vault_id] + [{"vault_id": body.vault_id, "level": "read"}]
        return agents.update(conn, chief["id"], {"vault_grants_json": json.dumps(grants)}), False
    _clear(found, None)
    if conn.execute("SELECT 1 FROM agent WHERE name = ? AND deleted_at IS NULL", (ASSISTANT,)).fetchone():
        raise ApiError(409, "name_taken", f"You have an agent called {ASSISTANT} already, who isn't your chief of staff: pick it as"
                                          f" your chief of staff in Settings → Agents, or rename it, then try again")
    fields = agents.AgentCreate(name=ASSISTANT, description="Answers about your notes, and tells you what needs you",
                                soul_md=SOUL.read_text(encoding="utf-8"), vault_grants=[{"vault_id": body.vault_id, "level": "read"}],
                                max_cost_usd=ASSISTANT_COST, **{k: v for k, v in made.items() if k != "kind"}).model_dump(exclude={"code"})
    chief = agents.create(conn, agents._fields(fields))
    agents.put_chief_of_staff(conn, agents.ChiefOfStaff(agent_id=chief["id"]))
    return chief, True


@owner_router.post("/agent-setup/assistant")
def post_assistant(conn: Conn, request: Request, body: AssistantIn, response: Response) -> dict:
    """Your assistant (the module's docstring): made, picked and given Read on the notes in one write (`201`); or your
    chief of staff given Read on them, when the body names it (`200`); or nothing changed, when it reads them (`200`)."""
    _base(conn, body.vault_id)
    made = _definition(conn, request) if body.agent_id is None and agents.chief_of_staff(conn) is None else None  # before the write lock
    with db.write(conn):
        chief, new = assistant(conn, body, made)
    if new:
        response.status_code = 201
    return {"agent": agents.to_json(chief), "made": new}
