"""API tokens: bearer credentials. Four kinds, told apart by their shape:

- An **agent token** `loam_<name-slug>_<32 base62>` (190 bits) is issued for an agent. It's a credential, not an
  identity: its agent's id is the principal (created_by / modified_by, a comment's author), and its agent's name,
  scopes and state (loam.agents) are read on every request, so a renamed agent's tokens answer to the new name
  and a paused or deleted agent's tokens stop at once.
- A **run token** `loamrun_<32>` acts as its agent the same way, but only while its run is running (loam.runs):
  it stops when the run ends or expires, and when the agent is paused or deleted.
- A **push token** `loampush_<32>` is one integration's (loam.integrations.push): it may push to that
  integration while it's enabled and its kind takes pushes, nothing else (403 push_only). It isn't an agent and has no principal.
- The **orchestrator token** `loamorch_<32>` is the orchestrator's (loam.orchestrator): it may list due runs, start runs and end them, nothing
  else (403 orchestrator_only). It isn't an agent and has no principal.

Each is shown once and stored only as its sha256. One issued before the rename starts `titan` where a new one starts `loam`
(OLD): it keeps working, as before, until it's rotated. Owner routes that manage tokens live under /ui/api only.
Everything under /api/, and loam's MCP endpoint /mcp (loam.mcp), is guarded by `install`'s middleware.
"""

import hashlib
import logging
import re
import secrets
import sqlite3
import string
from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute, iter_route_contexts

from loam import agents, auth, db, gateway, inbound, levels
from loam.errors import NotFound
from loam.http import ApiError, get_db, install_gate
from loam.integrations import core

log = logging.getLogger("loam")

PREFIX = "/api/v1"
ALPHABET = string.ascii_letters + string.digits
SECRET_LEN = 32  # 32 × log2(62) ≈ 190 bits: guessing is hopeless, so there's no lockout
SHOWN = 4  # random characters kept in the prefix, enough to tell two tokens of one name apart
TOUCH_EVERY = timedelta(minutes=1)  # last_used write throttle; also keeps the proxy DNS lookup off most requests
MCP = "/mcp"  # loam.mcp: any agent's token connects (a read-only agent POSTs too); each tool's route checks its scope
# Any valid token may ask who it is and what exists, and search: loam.search narrows each hit to the scope its own
# read route asks for, so an agent finds only what it could open. And every agent has its own memory (loam.memory). USER.md,
# its suggestions and memory's card of your owner are for an agent cleared for your profile, whatever
# its scopes: their routes check that (loam.user_md, loam.memory).
ANY_SCOPE = frozenset({f"{PREFIX}/me", f"{PREFIX}/openapi.json", MCP, f"{PREFIX}/search", f"{PREFIX}/memory", f"{PREFIX}/memory/episode", f"{PREFIX}/memory/ask", f"{PREFIX}/memory/episodes",
                       f"{PREFIX}/memory/card", f"{PREFIX}/user-md/suggestions",
                       f"{PREFIX}/user-md",
                       f"{PREFIX}/chat/proposal",  # a chat run's proposed change to its passage: the route takes its own run's only
                       f"{PREFIX}/chat/files"})  # a chat run's files for its reply: the route takes its own working turn only
# No agent or run token may read or change an agent, its own included, nor the gateway's accounts, allowlists,
# approvals or log, nor a skill (a run gets only its own skills, with its bundle): only your browser
# session, under /ui/api.
# memories: every agent's, on User & Memory; an agent's own are /memory, any token's
# integrations: a source's push is a push token's, never an agent's.
OWNER_NAMES = {"agents": "Agents", "accounts": "Channel accounts", "recipients": "Allowed recipients", "outbox": "The gateway's approvals",
               "gateway": "The gateway", "skills": "Skills", "memories": "Agents' memories", "integrations": "Sources and their pushes"}
OWNER_ONLY = tuple(f"{PREFIX}/{p}" for p in OWNER_NAMES)
SEND = f"{PREFIX}/send"  # loam.gateway: needs a draft or send grant (the `send` scope), not loam's write
BRIEFING = f"{PREFIX}/briefing"  # loam.briefing: sending one is a send too; its route asks read and reading on top
# loam.inbound: an agent's messages need a grant on an account (any level: the `messages` scope), not `read`, which is
# all goals and would restrict it. Reads only: these paths have no other method.
MESSAGES = (f"{PREFIX}/conversations", f"{PREFIX}/messages")
# loam.reading: your reading library needs `reading`, not `read` (all goals); reads only, so any method needs it.
READING = f"{PREFIX}/reading"
DESK = f"{PREFIX}/desk"  # loam.desk: a spark's inputs and pages are your library's, so `reading`, whatever the method
# loam.notes: a vault's notes need a grant on that vault (the `notes` scope); each route then checks the vault's own
# grant, read or write, and answers 404 for a vault the agent has none on.
VAULTS = f"{PREFIX}/vaults"
INGEST = f"{PREFIX}/ingest"  # loam.ingest: the same, for each vault of the job
LINT = f"{PREFIX}/lint"  # loam.vault_lint's report: the same, for the job's vault
# loam.github_read: GitHub needs a GitHub grant (the `github` scope); each route then checks that
# repository's own grant, and answers 404 for one the agent has none on. Reads only.
GITHUB = f"{PREFIX}/github"
# An agent's own inbox, which `messages` opens too, narrowed by the routes to its channel items (loam.inbox: those with a
# message_id) unless it has `read` or `assigned`: it has no right to goal titles and text.
INBOX = re.compile(rf"{PREFIX}/inbox(/[^/]+/done)?")
RUNS = f"{PREFIX}/runs/"  # only the orchestrator, and a run's own token for its bundle, its skills' and chat's files, progress and end
# The reads an agent with goals `assigned` may make instead of `read`: each of these routes narrows its answer to
# the goals in its reach (loam.goals.reach). Any other read answers it 403 scope, so a new route is closed until narrowed.
ASSIGNED_READS = re.compile(rf"{PREFIX}/(inbox|goals|goals/[^/]+|goals/[^/]+/(comments|attachments)|attachments/[^/]+)")
ORCHESTRATOR_HEAD, RUN_HEAD, PUSH_HEAD = "loamorch_", "loamrun_", "loampush_"
OLD = "titan"  # loam's name before the rename (ADR 0068): a token issued then starts with it, and keeps working
HEAD = f"(?:loam|{OLD})"  # how a token of any kind starts, new or OLD
Kind = Literal["agent", "orchestrator", "run", "push"]
SHAPES: dict[Kind, re.Pattern] = {
    "agent": re.compile(rf"^{HEAD}_[a-z0-9-]{{1,20}}_[A-Za-z0-9]{{{SECRET_LEN}}}$"),
    "orchestrator": re.compile(rf"^{HEAD}orch_[A-Za-z0-9]{{{SECRET_LEN}}}$"),
    "run": re.compile(rf"^{HEAD}run_[A-Za-z0-9]{{{SECRET_LEN}}}$"),
    "push": re.compile(rf"^{HEAD}push_[A-Za-z0-9]{{{SECRET_LEN}}}$"),
}
# A push token's one route (loam.integrations.push): its own integration's push, nothing else.
PUSH_ROUTE = re.compile(rf"{PREFIX}/integrations/(\d+)/push")
ORCHESTRATOR_ROUTES = (("GET", re.compile(rf"{PREFIX}/runs/due")), ("POST", re.compile(rf"{PREFIX}/agents/\d+/runs")),
                       ("POST", re.compile(rf"{PREFIX}/runs/\d+/end")))


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def slug(name: str) -> str:
    """The name as it appears inside the token: lowercase ASCII letters, digits and '-'."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20].strip("-") or "agent"


def mint(head: str) -> tuple[str, str]:
    """A new token starting with `head`, and its display prefix."""
    token = head + "".join(secrets.choice(ALPHABET) for _ in range(SECRET_LEN))
    return token, token[: len(head) + SHOWN]


def _mint(name: str) -> tuple[str, str]:
    return mint(f"loam_{slug(name)}_")


def _kind(token: str) -> Kind | None:
    return next((kind for kind, shape in SHAPES.items() if shape.match(token)), None)


def to_json(row: sqlite3.Row) -> dict:
    owner = {"agent_id": row["agent_id"]} if "agent_id" in row.keys() else {}
    return {"id": row["id"], **owner, "prefix": row["prefix"], "created_at": row["created_at"],
            "last_used_at": row["last_used_at"], "last_used_ip": row["last_used_ip"]}


# How each kind is read, with what it may do, fresh on every request. Agent and orchestrator tokens share issue,
# rotate and revoke; run tokens are issued and ended with their run (loam.runs).
_ROWS = {
    "agent": ("api_token", "SELECT t.*, a.name, a.state, a.can_read, a.can_assigned, a.can_write, a.can_calendar, a.can_contacts,"
                           " a.can_reading, a.grants_json, a.vault_grants_json, a.github_grants_json, a.clearance FROM api_token t"
                           " JOIN agent a ON a.id = t.agent_id AND a.deleted_at IS NULL"),
    "orchestrator": ("orchestrator_token", "SELECT t.* FROM orchestrator_token t"),
    "push": ("push_token", "SELECT t.*, g.kind, g.enabled FROM push_token t JOIN integration g ON g.id = t.integration_id"),
}
_RUN = ("SELECT r.id AS run_id, r.agent_id, r.chain_depth, r.ceiling, a.name, a.state, a.can_read, a.can_assigned, a.can_write, a.can_calendar, a.can_contacts,"
        " a.can_reading, a.grants_json, a.vault_grants_json, a.github_grants_json, a.clearance FROM agent_run r"
        " JOIN agent a ON a.id = r.agent_id AND a.deleted_at IS NULL"
        " WHERE r.token_hash = ? AND r.status = 'running' AND r.expires_at > ?")


def _get(conn: sqlite3.Connection, token_id: int, kind: Kind = "agent") -> sqlite3.Row:
    row = conn.execute(f"{_ROWS[kind][1]} WHERE t.id = ?", (token_id,)).fetchone()
    if row is None:
        raise NotFound("No such token")
    return row


def list_tokens(conn: sqlite3.Connection, agent_id: int | None = None) -> list[sqlite3.Row]:
    """An agent's tokens, or with no agent the orchestrator tokens."""
    if agent_id is None:
        return conn.execute("SELECT * FROM orchestrator_token ORDER BY created_at, id").fetchall()
    return conn.execute("SELECT * FROM api_token WHERE agent_id = ? ORDER BY created_at, id", (agent_id,)).fetchall()


def issue(conn: sqlite3.Connection, agent_id: int | None = None) -> tuple[sqlite3.Row, str]:
    """A new token for the agent, or with no agent an orchestrator token: returns (row, token). The token exists
    only in this return value."""
    if agent_id is None:
        token, prefix = mint(ORCHESTRATOR_HEAD)
        insert, args, kind = "INSERT INTO orchestrator_token (prefix, token_hash, created_at) VALUES (?, ?, ?)", (), "orchestrator"
    else:
        token, prefix = _mint(agents.get(conn, agent_id)["name"])
        insert, args, kind = "INSERT INTO api_token (agent_id, prefix, token_hash, created_at) VALUES (?, ?, ?, ?)", (agent_id,), "agent"
    with db.write(conn):
        token_id = conn.execute(insert, (*args, prefix, sha256(token), _iso(_now()))).lastrowid
    log.info("API token created (prefix=%s)", prefix)
    return _get(conn, token_id, kind), token


def rotate(conn: sqlite3.Connection, token_id: int, kind: Kind = "agent") -> tuple[sqlite3.Row, str]:
    """Replace the token's secret, keeping its agent. The old token stops working at once."""
    row = _get(conn, token_id, kind)
    token, prefix = mint(ORCHESTRATOR_HEAD) if kind == "orchestrator" else _mint(row["name"])
    with db.write(conn):
        conn.execute(
            f"UPDATE {_ROWS[kind][0]} SET token_hash = ?, prefix = ?, last_used_at = NULL, last_used_ip = NULL WHERE id = ?",
            (sha256(token), prefix, token_id),
        )
    log.info("API token rotated (prefix=%s, was %s)", prefix, row["prefix"])
    return _get(conn, token_id, kind), token


def revoke(conn: sqlite3.Connection, token_id: int, kind: Kind = "agent") -> None:
    row = _get(conn, token_id, kind)
    with db.write(conn):
        conn.execute(f"DELETE FROM {_ROWS[kind][0]} WHERE id = ?", (token_id,))
    log.info("API token revoked (prefix=%s)", row["prefix"])


def authenticate(conn: sqlite3.Connection, token: str) -> tuple[Kind, sqlite3.Row] | None:
    kind = _kind(token)
    if kind is None:
        return None
    if kind == "run":
        row = conn.execute(_RUN, (sha256(token), _iso(_now()))).fetchone()
    else:
        row = conn.execute(f"{_ROWS[kind][1]} WHERE t.token_hash = ?", (sha256(token),)).fetchone()
    return (kind, row) if row else None


# --- what each agent route reads: a run's level (ADR 0066 section 4) -----------------------------------------------------
#
# Every route a run's token reaches is here, by method and path (under PREFIX; MCP's own endpoint apart), with what it
# reads. tests/test_levels_reads.py walks the app and fails on a route missing here, or one here the app hasn't.
# - OWN_READS: the answer is one of loam's own sources, so the gate raises the run to it before the route runs
#   (`_level_the_read`): `goals` (all goals with `read`, else your share at standard; either way the highest mark another
#   agent led into its reach, agents.taint_reading), `contacts`, `reading` (your library and its Desk), `profile`. A
#   #private goal is no source of its own: each goals route raises the run to `private` where its answer holds one
#   (loam.goals.answered), as search and the bundle do.
# - `clearance`: it reads across sources: the run goes to its agent's clearance, as a route missing here does.
# - ITEM_READS: the route raises the run where it resolves what it reads, to that item's level, before it answers.
# - `nothing`: it reads nothing levelled (who it is, its own run's progress and end, a send or a GitHub action, whose
#   answer is a status, a list of names and levels).
Read = Literal["nothing", "goals", "contacts", "reading", "profile", "clearance", "vault", "account", "repository", "calendar", "marks",
               "memory", "search", "bundle", "moment"]
OWN_READS = frozenset({"goals", "contacts", "reading", "profile"})
ITEM_READS = {"vault": "loam.notes.access: the vault's level", "account": "loam.inbound: each account read",
              "repository": "loam.github_read._raise: GitHub's answer now", "calendar": "loam.integrations.api: each event's calendar",
              "marks": "loam.inbox, loam.comments.given: each item's mark, and a message's account",
              "memory": "loam.memory._given, _hand_over: each memory's mark, the profile's for the shared view",
              "search": "loam.search: each hit's source, a #private goal's, and goals as the gate does",
              "bundle": "loam.runs.render: its tasks' goal text (the gate), a #private task, its chat",
              "moment": "loam.contacts.post_moment: only the 409 that hands the agent the candidates to pick from"}
READS: dict[tuple[str, str], Read] = {
    ("GET", "/me"): "nothing", ("GET", "/openapi.json"): "nothing", ("GET", "/tags"): "goals",
    # goals, their comments, files and history
    ("GET", "/goals"): "goals", ("POST", "/goals"): "goals", ("GET", "/goals/{goal_id}"): "goals", ("PATCH", "/goals/{goal_id}"): "goals",
    ("DELETE", "/goals/{goal_id}"): "goals", ("GET", "/goals/{goal_id}/history"): "goals", ("POST", "/goals/{goal_id}/move"): "goals",
    ("POST", "/goals/{goal_id}/plan-again"): "goals", ("POST", "/goals/{goal_id}/restore"): "goals", ("POST", "/goals/{goal_id}/block"): "goals",
    ("GET", "/goals/{goal_id}/attachments"): "goals", ("POST", "/goals/{goal_id}/attachments"): "goals",
    ("GET", "/attachments/{attachment_id}"): "goals", ("DELETE", "/attachments/{attachment_id}"): "goals",
    ("GET", "/goals/{goal_id}/comments"): "goals", ("POST", "/goals/{goal_id}/comments"): "goals",
    ("PATCH", "/comments/{comment_id}"): "goals", ("DELETE", "/comments/{comment_id}"): "goals",
    # its inbox: marks, and a message's account
    ("GET", "/inbox"): "marks", ("POST", "/inbox/{item_id}/done"): "nothing",
    # your calendar's events
    ("GET", "/events"): "calendar", ("POST", "/events"): "calendar", ("GET", "/events/{item_id}"): "calendar",
    ("PATCH", "/events/{item_id}"): "calendar", ("DELETE", "/events/{item_id}"): "calendar",
    # contacts
    ("GET", "/contacts"): "contacts", ("POST", "/contacts"): "contacts", ("POST", "/contacts/moments"): "moment",
    ("GET", "/contacts/{contact_id}"): "contacts", ("PATCH", "/contacts/{contact_id}"): "contacts",
    ("GET", "/contacts/{contact_id}/history"): "contacts", ("POST", "/contacts/{contact_id}/history"): "contacts",
    ("POST", "/contacts/{contact_id}/merge-suggestions"): "contacts", ("PATCH", "/history/{entry_id}"): "contacts",
    ("DELETE", "/history/{entry_id}"): "contacts",
    # your reading library, and the Desk's pages beside it
    ("GET", "/reading/documents"): "reading", ("GET", "/reading/documents/{doc_id}"): "reading", ("GET", "/reading/highlights"): "reading",
    ("GET", "/desk/inputs"): "reading", ("PUT", "/desk/draft"): "reading", ("POST", "/desk/editions"): "reading", ("POST", "/desk/fetch"): "reading",
    # your profile
    ("POST", "/user-md"): "profile", ("GET", "/user-md/suggestions"): "profile", ("POST", "/user-md/suggestions"): "profile",
    # memory
    ("GET", "/memory"): "memory", ("POST", "/memory"): "memory", ("POST", "/memory/ask"): "memory", ("GET", "/memory/card"): "memory",
    ("GET", "/memory/episodes"): "memory", ("PUT", "/memory/episode"): "nothing",
    # channel messages
    ("GET", "/conversations"): "account", ("GET", "/messages"): "account", ("GET", "/messages/{message_id}"): "account",
    ("POST", "/send"): "nothing",
    # the briefing reads across your goals, calendar, inbox, library and contacts, and memory about people
    ("POST", "/briefing"): "nothing", ("GET", "/briefing/inputs"): "clearance", ("GET", "/briefing/trials/{trial_id}"): "clearance",
    ("POST", "/briefing/trials/{trial_id}"): "clearance",
    # vaults: the list raises a run to each vault whose conflicted notes it names; everything else resolves its vault (notes.access)
    ("GET", "/vaults"): "vault", ("GET", "/vaults/{vault_id}/notes"): "vault", ("GET", "/vaults/{vault_id}/notes/{path:path}"): "vault",
    ("PUT", "/vaults/{vault_id}/notes/{path:path}"): "vault", ("PATCH", "/vaults/{vault_id}/notes/{path:path}"): "vault",
    ("GET", "/vaults/{vault_id}/files/{path:path}"): "vault", ("GET", "/vaults/{vault_id}/changes"): "vault",
    ("GET", "/vaults/{vault_id}/changes/{sha}/diff"): "vault", ("POST", "/vaults/{vault_id}/lint"): "vault",
    ("GET", "/vaults/{vault_id}/lint/inputs"): "vault", ("POST", "/lint/{job_id}"): "vault",
    ("GET", "/ingest/inputs"): "vault", ("POST", "/ingest/{job_id}"): "vault",
    ("GET", "/vaults/{vault_id}/organise/inputs"): "vault", ("POST", "/vaults/{vault_id}/organise/places"): "vault",
    # GitHub: the list is names and levels; a read asks GitHub first; an action's answer is a status
    ("GET", "/github/repos"): "nothing", ("GET", "/github/repos/{repo_id}/issues/{number}"): "repository",
    ("GET", "/github/repos/{repo_id}/issues/{number}/comments"): "repository", ("GET", "/github/repos/{repo_id}/pulls/{number}"): "repository",
    ("GET", "/github/repos/{repo_id}/pulls/{number}/ci"): "repository", ("GET", "/github/repos/{repo_id}/pulls/{number}/comments"): "repository",
    ("GET", "/github/repos/{repo_id}/pulls/{number}/diff"): "repository", ("GET", "/github/repos/{repo_id}/pulls/{number}/files"): "repository",
    ("GET", "/github/repos/{repo_id}/pulls/{number}/reviews"): "repository", ("GET", "/github/repos/{repo_id}/search"): "repository",
    ("GET", "/github/repos/{repo_id}/api"): "repository",  # the general read, levelled like every GitHub read
    ("POST", "/github/repos/{repo_id}/issues"): "nothing", ("POST", "/github/repos/{repo_id}/issues/{number}/comments"): "nothing",
    ("POST", "/github/repos/{repo_id}/issues/{number}/labels"): "nothing",
    ("DELETE", "/github/repos/{repo_id}/issues/{number}/labels/{name:path}"): "nothing",
    ("POST", "/github/repos/{repo_id}/pulls/{number}/reviews"): "nothing",
    ("POST", "/github/repos/{repo_id}/api"): "nothing",  # the general write, which raises its run as every act does
    ("GET", "/search"): "search",
    # a chat run's proposal for its own conversation's passage, handed with its bundle
    ("POST", "/chat/proposal"): "nothing",
    # a chat run's file for its own reply: what it writes, not a read
    ("POST", "/chat/files"): "nothing",
    # its own run: the bundle (and the chat's and tasks' files handed with it), its skills, progress and end
    ("GET", "/runs/{run_id}/bundle"): "bundle", ("GET", "/runs/{run_id}/files/{attachment_id}"): "bundle",
    ("GET", "/runs/{run_id}/skills/{sha256}"): "nothing", ("POST", "/runs/{run_id}/progress"): "nothing", ("POST", "/runs/{run_id}/end"): "nothing",
}
# Never a run's: the orchestrator's (ORCHESTRATOR_ROUTES) and a push token's (PUSH_ROUTE). MCP's own endpoint reads nothing:
# each tool calls its route (ADR 0007), which this table levels.
NOT_A_RUNS = frozenset({("GET", "/runs/due"), ("POST", "/agents/{agent_id}/runs"), ("POST", "/integrations/{integration_id}/push")})


def _template(path: str) -> re.Pattern:
    """A route's path as FastAPI writes it, as a pattern: `{name}` one segment, `{name:path}` the rest."""
    out = re.sub(r"\\{[a-z0-9_]+:path\\}", ".+", re.escape(path))
    return re.compile(re.sub(r"\\{[a-z0-9_]+\\}", "[^/]+", out))


_PATTERNS = [(method, _template(f"{PREFIX}{path}"), read) for (method, path), read in READS.items()]


def read_of(method: str, path: str) -> Read | None:
    """What the route at `path` reads (READS); None for one that isn't classified. MCP's endpoint reads nothing."""
    if path == MCP or path.startswith(f"{MCP}/"):
        return "nothing"
    method = "GET" if method == "HEAD" else method
    return next((read for m, pattern, read in _PATTERNS if m == method and pattern.fullmatch(path)), None)


def _level_the_read(request: Request, row: sqlite3.Row, path: str) -> None:
    """A run's request, let through: raised to what the route reads, before it runs (READS), in its own write. Its own
    sources are raised here; an item the route raises itself; a route not classified, or one that reads across sources,
    goes to the agent's clearance (fail closed), logged."""
    read = read_of(request.method, path)
    if read in ITEM_READS and read not in ("search", "bundle") or read == "nothing":
        return
    run_id, agent_id, scopes = row["run_id"], row["agent_id"], request.state.scopes
    with closing(db.connect(request.app.state.settings.db_path)) as conn:
        if read is None or read == "clearance":
            if read is None:
                log.warning("A run read a route loam doesn't classify: %s %s (raised to its clearance)", request.method, path)
            agents.taint(conn, run_id, levels.rank(row["clearance"]), "a route that reads across your sources" if read else "a route loam doesn't classify")
            return
        if read in ("goals", "search", "bundle"):
            agents.taint_reading(conn, agent_id, run_id)  # the highest mark led into its reach
        own = request.state.own_levels
        if read == "goals" and "read" in scopes:
            agents.taint(conn, run_id, levels.rank(own["goals"]), "all goals")
        elif read == "contacts" and "contacts" in scopes:
            agents.taint(conn, run_id, levels.rank(own["contacts"]), "your contacts")
        elif read == "reading" and "reading" in scopes:
            agents.taint(conn, run_id, levels.rank(own["reading"]), "your reading library")
        elif read == "profile" and agents.reads_profile(conn, agent_id):
            agents.taint(conn, run_id, levels.rank(own["profile_read"]), "your profile")


async def bind_run(request: Request) -> None:
    """On every /api/v1 router, before `require_token`: the run this request is (agents.ACTING_RUN), for every check
    that asks the level it acts at. Async, so it's set in the request's own context, which its handler's thread copies."""
    agents.ACTING_RUN.set(getattr(request.state, "in_run", None))


# --- HTTP: the bearer gate for /api/ -------------------------------------------------------------------------


def _authorize(request: Request) -> None:
    """Bearer token, then: the orchestrator only to its routes; otherwise its agent paused, then owner-only
    paths, then /runs (a run's own token, for its bundle, its skills' files, its chat's files, its progress and end), then scope (GET needs read, or assigned on
    ASSIGNED_READS; anything else write). Sets the principal and scopes.

    Runs as middleware (install_gate), so nothing under /api/ answers without a token, not even a malformed
    body. A session cookie is never looked at, so it can't stand in for a token.
    """
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    well_formed = scheme.lower() == "bearer" and _kind(token)
    shown = token[: token.rfind("_") + 1 + SHOWN] if well_formed else "malformed"
    with closing(db.connect(request.app.state.settings.db_path)) if well_formed else nullcontext() as conn:
        found = conn and authenticate(conn, token)  # junk never opens the database
        if not found:
            log.info("API token rejected (prefix=%s, ip=%s)", shown, auth.client_ip(request))
            raise ApiError(401, "unauthenticated", "Missing or invalid API token", {"WWW-Authenticate": "Bearer"})
        kind, row = found
        ceiling = None
        if kind == "run":  # what it reads up to: its clearance under the run's ceiling, for every check below
            if (under := levels.under(row["clearance"], row["ceiling"])) != row["clearance"]:
                ceiling = under  # what a refusal names
            row = dict(row) | {"clearance": under}
        if kind != "run":  # a run is short-lived and logged with its start and end
            _touch(conn, request, row, _ROWS[kind][0])  # before the pause check: a paused agent that keeps trying shows in Last used
        path, method = request.url.path, request.method
        own = levels.own(conn) if kind in ("agent", "run") else {}  # loam's own levels, against its clearance (ADR 0066)
    if kind == "push":  # its own integration's push, while it's on and its kind takes pushes; nothing else
        route = PUSH_ROUTE.fullmatch(path)
        k = core.KINDS.get(row["kind"])
        if not (method == "POST" and route and int(route[1]) == row["integration_id"] and row["enabled"] and k and "push" in core.ways_in(k)):
            raise ApiError(403, "push_only", "A push token can only push to its own integration, while it's enabled")
        request.state.push = row["integration_id"]
        return
    if kind == "orchestrator":
        if not any(method == m and route.fullmatch(path) for m, route in ORCHESTRATOR_ROUTES):
            raise ApiError(403, "orchestrator_only", "The orchestrator token can only list due runs, start runs and end them")
        request.state.orchestrator = True
        return
    if row["state"] == "paused":
        log.info("API token refused, agent paused (prefix=%s)", shown)
        raise ApiError(403, "agent_paused", f"{row['name']} is paused")
    if refused := next((p for p in OWNER_ONLY if path == p or path.startswith(f"{p}/")), None):  # named as what it is
        raise ApiError(403, "owner_only", f"{OWNER_NAMES[refused.removeprefix(f'{PREFIX}/')]}: only from the owner's browser session, never with a token")
    request.state.principal = row["agent_id"]
    request.state.principal_name = row["name"]
    # Its scopes less those that read one of loam's own above its clearance (ADR 0066): every reader downstream (search,
    # `written`, memory, the ingest, the briefing) sees only what it may read now.
    request.state.dormant_scopes = agents.dormant_scopes(row, own)
    request.state.scopes = agents.api_scopes(row) - request.state.dormant_scopes
    request.state.chain_depth = row["chain_depth"] if kind == "run" else 0  # passed on to the inbox items it writes
    request.state.in_run = row["run_id"] if kind == "run" else None  # what its gateway actions are logged against
    request.state.clearance, request.state.own_levels = row["clearance"], own  # what loam.contacts asks too (ADR 0066)
    request.state.ceiling = ceiling
    if path.startswith(RUNS):
        own = row["run_id"] if kind == "run" else None
        if own is None or ((method, path) not in {("GET", f"{RUNS}{own}/bundle"), ("POST", f"{RUNS}{own}/progress"), ("POST", f"{RUNS}{own}/end")}
                           and not (method == "GET" and re.fullmatch(rf"{RUNS}{own}/(skills/[0-9a-f]{{64}}|files/[0-9A-HJKMNP-TV-Z]{{26}})", path))):
            raise ApiError(403, "run_access", "Only the orchestrator, or the run's own token, can do that")
        request.state.run_id = own
        _level_the_read(request, row, path)  # its bundle: what it hands the run
        return  # no scope needed: a write-only agent's run still fetches its bundle and reports its end
    needed = "send" if path in (SEND, BRIEFING) else "messages" if any(path == p or path.startswith(f"{p}/") for p in MESSAGES) \
        else "reading" if any(path == p or path.startswith(f"{p}/") for p in (READING, DESK)) \
        else "notes" if any(path == p or path.startswith(f"{p}/") for p in (VAULTS, INGEST, LINT)) \
        else "github" if path == GITHUB or path.startswith(f"{GITHUB}/") \
        else "read" if request.method in auth.SAFE_METHODS else "write"
    if not ("messages" in request.state.scopes and INBOX.fullmatch(path)
            or needed == "read" and "assigned" in request.state.scopes and ASSIGNED_READS.fullmatch(path)):  # its own goals: your share
        if needed in request.state.dormant_scopes and path not in ANY_SCOPE:
            check_clearance(request, levels.SCOPE_SOURCES[needed])  # held, but above its clearance: 403 clearance, not scope
        if needed not in request.state.scopes and path not in ANY_SCOPE:
            raise ApiError(403, "scope", f"This token can't {needed}" + (" this: it reads only the goals assigned to it, that it created or was mentioned on"
                                                                         if "assigned" in request.state.scopes and needed == "read" else ""))
    if kind == "run":
        _level_the_read(request, row, path)  # let through: raised to what it reads, before it answers


def check_clearance(request: Request, source: str) -> None:
    """`403 clearance` when one of loam's own sources (levels.OWN: goals, contacts, reading) is above the agent's
    clearance (ADR 0066): raised there after its scope was granted, the scope reads nothing. You are never refused."""
    level, clearance = request.state.own_levels.get(source), getattr(request.state, "clearance", None)
    if clearance is not None and level is not None and levels.above(level, clearance):
        if getattr(request.state, "ceiling", None):  # only the run's ceiling hides it
            raise ApiError(403, "clearance", f"This run's ceiling is {clearance}, and your owner's {source} are {level}: it reads nothing there")
        raise ApiError(403, "clearance", f"{request.state.principal_name}'s clearance is {clearance}, and your owner's {source} are {level}:"
                                         " it reads nothing there until its clearance is raised")


def _touch(conn: sqlite3.Connection, request: Request, row: sqlite3.Row, table: str) -> None:
    """Record last use, at most once a minute. Best effort: a busy database must not fail the request."""
    now = _now()
    if row["last_used_at"] and now - datetime.fromisoformat(row["last_used_at"]) < TOUCH_EVERY:
        return
    try:
        with db.write(conn):
            conn.execute(f"UPDATE {table} SET last_used_at = ?, last_used_ip = ? WHERE id = ?",
                         (_iso(now), auth.client_ip(request), row["id"]))
    except sqlite3.OperationalError as exc:
        log.warning("API token last-used not recorded (prefix=%s): %s", row["prefix"], exc)


def require_token(request: Request) -> None:
    """On every /api/v1 router: if a request ever reached a route without passing the gate (a path the two
    read differently, e.g. under a root_path), refuse it rather than serve it anonymously."""
    if getattr(request.state, "scopes", None) is None or getattr(request.state, "principal", None) is None:
        raise ApiError(401, "unauthenticated", "Missing or invalid API token", {"WWW-Authenticate": "Bearer"})


def require_run_access(request: Request) -> None:
    """The same backstop for the runs routes: the orchestrator, or a run token the gate let through."""
    if not getattr(request.state, "orchestrator", False) and getattr(request.state, "run_id", None) is None:
        raise ApiError(401, "unauthenticated", "Missing or invalid API token", {"WWW-Authenticate": "Bearer"})


def install(app: FastAPI) -> None:
    """Guard every /api/ path and /mcp. Install before auth.init, so the security headers wrap these responses too."""
    install_gate(app, "/api/", _authorize)
    install_gate(app, MCP, _authorize)


api_router = APIRouter()  # mounted at PREFIX, like the shared routers, with require_token


@api_router.get("/me")
def me(request: Request, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict:
    """Who this token is and what it may do: a smoke test for agents. `id` is the agent's stable id
    (`GET /goals?assignee_id=` keeps working across a rename). `accounts`: the channel accounts its grants reach,
    with what it may do on each and which resources it reads. `owner_addresses`: on each channel it may send on, where a
    message to you goes: your main address, or with none marked all yours, or none set (your decision: there, unless you
    ask for another; ADR 0009)."""
    accounts = inbound.accounts_json(conn, request.state.principal)
    sending = sorted({a["channel"] for a in accounts if a["level"] in ("draft", "send") and a["channel"]})
    vaults = [{"id": v["id"], "name": v["name"], "level": level} for v in conn.execute("SELECT id, name, enabled FROM integration WHERE kind = 'vault'")
              if v["enabled"] and (level := agents.vault_level(conn, request.state.principal, v["id"]))]
    return {"id": request.state.principal, "principal": request.state.principal_name, "scopes": sorted(request.state.scopes),
            "accounts": accounts, "vaults": vaults, "owner_addresses": {c: gateway.to_you(conn, c) for c in sending}}


def api_routes(app: FastAPI) -> list:
    """Every endpoint under PREFIX (FastAPI keeps included routers nested, so app.routes alone won't do)."""
    return [r for r in iter_route_contexts(app.routes)
            if isinstance(r.original_route, APIRoute) and (r.path or "").startswith(f"{PREFIX}/")]


@api_router.get("/openapi.json", include_in_schema=False)
def openapi(request: Request) -> dict:
    app = request.app
    if getattr(app.state, "api_schema", None) is None:
        routes = [r for r in api_routes(app) if r.include_in_schema]
        schema = get_openapi(title="loam API", version="1", routes=routes,
                             description="Goals, comments and tags for agents. See docs/API.md.")
        schema.setdefault("components", {})["securitySchemes"] = {"token": {"type": "http", "scheme": "bearer"}}
        schema["security"] = [{"token": []}]
        app.state.api_schema = schema
    return app.state.api_schema


# --- HTTP: owner routes (/ui/api) ---------------------------------------------------------------------------


Conn = Annotated[sqlite3.Connection, Depends(get_db)]
owner_router = APIRouter()


def _shown_once(row: sqlite3.Row, token: str) -> dict:
    return to_json(row) | {"token": token}


@owner_router.get("/agents/{agent_id}/tokens")
def get_tokens(conn: Conn, agent_id: int) -> dict:
    agents.get(conn, agent_id)  # 404 for an unknown agent, not an empty list
    return {"tokens": [to_json(r) for r in list_tokens(conn, agent_id)]}


@owner_router.post("/agents/{agent_id}/tokens", status_code=201)
def post_token(conn: Conn, agent_id: int) -> dict:
    return _shown_once(*issue(conn, agent_id))


@owner_router.post("/tokens/{token_id}/rotate")
def rotate_token(conn: Conn, token_id: int) -> dict:
    return _shown_once(*rotate(conn, token_id))


@owner_router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(conn: Conn, token_id: int) -> Response:
    revoke(conn, token_id)
    return Response(status_code=204)


@owner_router.get("/orchestrator/tokens")
def get_orchestrator_tokens(conn: Conn) -> dict:
    return {"tokens": [to_json(r) for r in list_tokens(conn)]}


@owner_router.post("/orchestrator/tokens", status_code=201)
def post_orchestrator_token(conn: Conn) -> dict:
    return _shown_once(*issue(conn))


@owner_router.post("/orchestrator/tokens/{token_id}/rotate")
def rotate_orchestrator_token(conn: Conn, token_id: int) -> dict:
    return _shown_once(*rotate(conn, token_id, "orchestrator"))


@owner_router.delete("/orchestrator/tokens/{token_id}", status_code=204)
def revoke_orchestrator_token(conn: Conn, token_id: int) -> Response:
    revoke(conn, token_id, "orchestrator")
    return Response(status_code=204)
