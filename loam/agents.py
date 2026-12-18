"""Agents: who an agent is and what it may do in loam. A token is only a credential issued for an agent
(loam.tokens): the agent's id is the principal, and its scopes are what every one of its tokens may do, read
on every request.

Authorship (created_by, modified_by, a comment's author, a calendar write in the log) is stored as a principal
id: OWNER_ID for you, otherwise an agent's id. `names` turns ids into names when a response is built, so a
rename shows everywhere at once. Deleting an agent keeps its row as a tombstone (id and last name, shown as
"<name> (deleted)"); ids are never reused, so a new agent with that name starts with nothing.

Only the owner changes agents, from a browser session: these routes live under /ui/api only, and the bearer
gate refuses /api/v1/agents to every token (403 owner_only), its own agent's included. Every change to what an
agent is, its name included, stores a new version, a full snapshot; restoring an older one stores it again as
the newest. Pause is not a version: it's the kill switch, and restoring an old version must never undo it. An agent is
enabled or paused, nothing else (Disabled was dropped: Pause is the off switch, Delete removes it).

What it runs on is part of the definition: its runtime, and `provider`, an API key's provider from loam.providers'
registry (`anthropic`, `openrouter`) or '' for the runtime's subscription (ADR 0071). The allowed built-in tools, the daily run cap
and the cost limit per run are too, so they are versioned; so is whether it keeps memories (`keep_memories`, ADR 0063's 4a′: loam.memory reads it at each write). When an agent is due, and its runs, live in loam.runs; its inbox in loam.inbox.

Data flow (ADR 0066): every source has a level (loam.levels: `standard`, `restricted`, `private`). An agent is
at the highest level its definition reads (`reach`, `level_of`): its scopes at loam's own levels, its grants' accounts,
vaults and repositories, and your profile once there is one. Goals `assigned` (only the goals assigned to it or that it
created, their subgoals and comments, and the goals it was mentioned on, loam.goals.reach) are your share, at
`standard`: assigning a goal, or mentioning an agent on it, is a decision to share it. A run is at what it actually read
(ADR 0066 section 4; agent_run.level): what its bundle hands it, raised before every answer by what each request reads
(loam.tokens.READS, `taint`), never lowered until it ends; in a run, a check reads that run's level alone (`ACTING_RUN`).
An agent's own token, outside a run, acts at its definition's level. A run writes and sends only to destinations at its
level or above (`level_refused`, `403 level`): notes (loam.notes), GitHub (loam.github_act), goal content
(check_goal_write), calendars (loam.integrations.api), loam's own; messages go to you only above `standard`
(loam.gateway). It reaches only agents cleared for its level (check_delegation), and what it writes into loam's own data
that another agent reads later carries its level (`marked`: inbox items, comments, pick-ups, memories, conversations,
drafts), so it raises the run it's handed to.
Only its assignee, or you, closes, reopens or reassigns an assigned goal (check_assignee).

Grants are part of the definition too: agent × gateway account (loam.gateway) × level (read, draft,
send), optionally narrowed to some of the account's resources. What a grant allows is the lower of it and the
account's ceiling (grant_level), and nothing on another agent's own account; a grant that would be more is refused
when you save it, with the reason. A `read` grant on an account above `standard` needs a clearance at its level, as all goals do.
Vault grants (loam.notes) are a list of their own: agent × vault × read or write, the ceiling the vault's own
permission; a grant on a vault above `standard` needs a clearance at its level too, and any vault grant opens the `notes` scope. GitHub
grants (ADR 0063, loam.github_read) are one more: agent × GitHub account × read or act (part 4; act includes
read and writes nothing yet) × some of its repositories or every one switched on; a grant that reaches a repository others
or only you can read (`restricted`, `private`: github.level) needs a clearance at its level, and any opens the `github` scope.

Each agent has a clearance (versioned; `levels.NEW_AGENT` for a new one) and reads nothing above it: a scope or a grant
that would is refused at save and restore (`check_clearance`, `needs`), and one a source was raised above since reads
nothing (dormant: `vault_level`, `granted`, `github_reach`, `live_scopes` leave it out). Your profile goes to an agent
cleared for its read level (`reads_profile`), and puts it at that level once there is one (`profile_held`).

Isolation (ADR 0063 part 4b) is gone (ADR 0066): a run writes and sends only to destinations at its level or above
(`level_refused`), so an agent at `restricted` acts on a repository others read whatever else restricted it read, and
one that read anything `private` doesn't.
Skills (loam.skills, ADR 0022) are a list too: the skill ids its runs get, each at its latest version when a run
starts (loam.runs). A skill widens nothing: it's instructions, and the runtime gets no tool for it it didn't have.

Your chief of staff (ADR 0039) is the agent you pick in Settings → Agents, kept on the owner's row, not in any
agent's versions. A soul names it as CHIEF_OF_STAFF, which `fill` turns into its name when a run's bundle or an export
is rendered; the stored soul keeps the placeholder, so a rename or another pick needs no soul edited.
"""

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from loam import chatgpt, db, levels, wake
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db, get_principal

RESERVED = "me"  # the owner's name: comments let it change anything
OWNER_ID = 0  # the owner's principal id; agents count from 1
SCOPES = ("read", "assigned", "write", "calendar", "contacts", "reading")  # read: all goals; assigned: only its own
# A new agent's scopes when none are given: only the goals you give it, which it reports back on. The narrowest an
# agent can be (it must read or write), at `standard`, as assigning a goal is your share; anything more is asked for.
NEW_SCOPES = frozenset({"assigned", "write"})
VERSIONED = ("name", "description", "soul_md", "runtime", "provider", "model", "can_read", "can_assigned", "can_write", "can_calendar", "can_contacts", "can_reading",
             "builtin_tools_json", "max_runs_per_day", "grants_json", "max_sends_per_hour", "max_cost_usd",
             "keep_transcripts", "vault_grants_json", "max_chats_per_day", "skills_json", "github_grants_json", "keep_memories", "clearance")
RUNS_PER_DAY = 20  # the default daily cap: every run counts, whatever started it, except chat turns
CHATS_PER_DAY = 100  # the default daily cap on chat turns, which have their own
SENDS_PER_HOUR = 10  # the default: more an hour, per channel, wait for your approval
MAX_COST = 1000  # the highest cost limit per run, in US dollars at API prices; 0 is no limit (loam.bundle)
LEVELS = ("read", "draft", "send")  # access levels on a gateway account, each including the ones before it
VAULT_LEVELS = ("read", "write")  # on a vault: write includes read
GITHUB_LEVELS = ("read", "act")  # on a GitHub account: act includes read, and acts through loam.github_act
DELETED_RUN = "Deleted while running"  # the summary of a run that ended because its agent was deleted
MAX_CHAIN = 3  # an inbox item an agent's write would put at this chain depth isn't created
# Built-in runtime tools an agent may be allowed, by runtime-neutral name (loam.bundle maps them per runtime).
# Any other tool, and any of these not allowed, is denied: runs are headless, so nothing can stop to ask.
BUILTIN_TOOLS = ("bash", "edit", "glob", "grep", "read", "webfetch", "websearch", "write")
OPENAI_MODEL = re.compile(r"^(openai/)?(gpt|o\d|codex)[\w.-]*$")  # what OpenCode and Codex run on a ChatGPT subscription
# An OpenRouter model's id as its list names it: vendor/model, `~vendor/…-latest` for its aliases, `:free` and the like
# for a variant. OpenCode runs it as openrouter/<id> (loam.bundle); its list's answer is not trusted (loam.providers).
OPENROUTER_MODEL = re.compile(r"~?[a-z0-9][a-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*(:[a-z0-9._-]+)?")


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def scopes(row: sqlite3.Row | dict) -> list[str]:
    """The agent's loam access as API scopes. Takes any row with its can_* columns (an agent, or a token joined to it);
    a version saved before a scope existed lacks its column, and so doesn't have it."""
    return [s for s in SCOPES if f"can_{s}" in row.keys() and row[f"can_{s}"]]


def _columns(chosen: set[str]) -> dict[str, int]:
    return {f"can_{s}": int(s in chosen) for s in SCOPES}


SCOPE_WORDS = {"read": "all goals", "contacts": "contacts", "reading": "your reading library"}


def calendars(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Every visible calendar of an enabled integration, as (name, level): what `read` reads events from (loam.integrations
    .api, store.list_events), whatever each one's level (ADR 0066: a calendar's level is `integration_source.level`)."""
    from loam.integrations import core  # loam.integrations imports this module

    rows = conn.execute("SELECT s.name, s.level, g.kind FROM integration_source s JOIN integration g ON g.id = s.integration_id"
                        " WHERE s.visible = 1 AND g.enabled = 1 ORDER BY s.id").fetchall()
    return [(r["name"], r["level"]) for r in rows if (k := core.KINDS.get(r["kind"])) is not None and k.item_type == "event"]


def reach(conn: sqlite3.Connection, row: sqlite3.Row) -> list[tuple[str, int]]:
    """What the agent's definition reads above `standard`, each as (what, rank) in `restricted`'s words: the scopes that
    read one of loam's own (levels.SCOPE_SOURCES), each calendar above `standard` while it reads all goals (`read`, which
    reads every visible calendar's events), each account, vault and repository its grants reach, and your profile when
    it's handed one (`reads_profile`, `profile_held`, at its read level). Never a dormant one: a scope, calendar, account,
    vault or repository above its clearance reads nothing (ADR 0066 section 3), so it never counts here, and what this
    answers is never above the clearance."""
    own = levels.own(conn)
    clearance = row["clearance"] if "clearance" in row.keys() else levels.NEW_AGENT
    live = live_scopes(conn, row, own)
    out = [(SCOPE_WORDS[scope], levels.rank(own[source])) for scope, source in levels.SCOPE_SOURCES.items()
           if scope in live and levels.sensitive(own[source])]
    if "read" in live:
        out += [(f"{name}, a {level} calendar", levels.rank(level)) for name, level in calendars(conn) if levels.sensitive(level)]
    out += [(f"{name}, a {level} account", levels.rank(level)) for name, level in private_accounts(conn, row)]
    out += [(f"{name}, a {level} vault", levels.rank(level)) for name, level in private_vaults(conn, row)]
    out += [(f"{name}, a {level} repository", levels.rank(level)) for name, level in private_repos(conn, row)]
    out = [(what, rank) for what, rank in out if rank <= levels.rank(clearance)]
    if reads_profile(conn, row["id"]) and profile_held(conn) and levels.sensitive(own["profile_read"]):
        out.append(("your profile", levels.rank(own["profile_read"])))
    return out


# The run the current request is (loam.tokens.bind_run, set for a run token's request and every call it makes through
# MCP): `level_of`, acting, answers that run's level alone. None for your session, an agent's own token, a sync, a job.
ACTING_RUN: ContextVar[int | None] = ContextVar("acting_run", default=None)


def cleared(conn: sqlite3.Connection, agent: int | sqlite3.Row | dict, run_id: int | None = None) -> str:
    """What the agent reads up to now (ADR 0066's part 3 amendment): its clearance, or in a run with a
    ceiling (agent_run.ceiling, from the task it was started for, loam.runs.start) the lower of the two
    (levels.under). The run is `run_id`, else the one this request is (`ACTING_RUN`); one of another agent's counts for
    nothing. Every check that hides what's above what the agent reads asks this, never `agent.clearance` itself: a
    scope, an account, a vault or a repository above it reads nothing (`live_scopes`, `granted`, `vault_level`,
    `github_reach`), a mark above it is never handed (`handable`), your profile goes only where it reaches
    (`reads_profile`), and a `#private` goal is hidden below `private` (loam.goals.visible). `agent`: its id, or a row with
    its `clearance` (and `id`); a row without one is a new agent's, and an agent loam no longer has reads `standard`."""
    if isinstance(agent, int):
        agent = conn.execute("SELECT id, clearance FROM agent WHERE id = ?", (agent,)).fetchone() or {"clearance": levels.LEVELS[0]}
    clearance = agent["clearance"] if "clearance" in agent.keys() else levels.NEW_AGENT
    run_id = ACTING_RUN.get() if run_id is None else run_id
    if run_id is None or "id" not in agent.keys():
        return clearance
    run = conn.execute("SELECT ceiling FROM agent_run WHERE id = ? AND agent_id = ?", (run_id, agent["id"])).fetchone()
    return levels.under(clearance, run["ceiling"] if run is not None else None)


def below_private(conn: sqlite3.Connection, run_id: int | None) -> bool:
    """Whether this is a run not yet at `private` (agent_run.level): one a list naming a #private item would raise, so
    the list leaves it out (notes, loam.notes; mail and events, loam.private_rules). Outside a run, False."""
    if run_id is None:
        return False
    row = conn.execute("SELECT level FROM agent_run WHERE id = ?", (run_id,)).fetchone()
    return row is not None and row["level"] < levels.rank("private")


def ceiling_of(conn: sqlite3.Connection, run_id: int | None) -> int | None:
    """The run's ceiling (a rank), None without one or outside a run."""
    row = conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (run_id,)).fetchone() if run_id is not None else None
    return row["ceiling"] if row is not None else None


def level_of(conn: sqlite3.Connection, agent_id: int, *, acting: bool = False) -> tuple[int, str]:
    """The rank (levels.LEVELS) the agent is at, and what puts it there, in words. Not acting: what its definition reads
    (`reach`). `acting`, the agent sending, reaching, writing or remembering now: in its run (`ACTING_RUN`), that run's
    level alone (agent_run.level: what its bundle handed it and what it read since, ADR 0066 section 4); with its
    own token, what its definition reads, its run in progress's level, and the highest mark among what another agent
    passed into its reach (`led`), since nothing holds what that token read. (0, "") for you, a sync, or an agent
    that reads nothing above `standard`."""
    row = conn.execute("SELECT * FROM agent WHERE id = ?", (agent_id,)).fetchone()
    if row is None or agent_id <= OWNER_ID:
        return 0, ""
    if acting and (run_id := ACTING_RUN.get()) is not None:
        run = conn.execute("SELECT level, level_why FROM agent_run WHERE id = ? AND agent_id = ?", (run_id, agent_id)).fetchone()
        if run is not None:
            return run["level"], run["level_why"] or ""
    found = reach(conn, row)
    if acting:
        run = conn.execute("SELECT level, level_why FROM agent_run WHERE agent_id = ? AND status = 'running' AND expires_at > ?",
                           (agent_id, _iso(datetime.now(UTC)))).fetchone()
        if run is not None and run["level"]:
            found.append((run["level_why"] or "data earlier in this run", run["level"]))
        if (by := led(conn, row)):
            found.append(("data an agent passed it", by))
    return max(found, key=lambda f: f[1], default=("", 0))[::-1]


def restricted(conn: sqlite3.Connection, agent_id: int, *, acting: bool = False) -> list[str]:
    """Why the agent is above `standard` now (`level_of`), each thing in words; empty: it isn't. The yes/no that messages
    still go by (loam.gateway: above `standard`, to you only, ADR 0066), export, and the words of a refusal. You
    (OWNER_ID) have no level: the rules are about what agents pass on."""
    row = conn.execute("SELECT * FROM agent WHERE id = ?", (agent_id,)).fetchone()
    if row is None or agent_id <= OWNER_ID:
        return []
    why = [what for what, _ in reach(conn, row)]
    # staff-engineer: `led` costs a reach (goals.reach) per acting check of an `assigned` agent: about 1.7 ms at 10k
    # goals, and a write that notifies k agents checks its author k times (may_notify, marked). Fine at loam's size; the
    # upgrade, if it ever matters, is a memo per request (request.state), cleared by any write that changes an
    # assignment, a mention or a mark.
    if acting and not why:
        rank, what = level_of(conn, agent_id, acting=True)
        if rank:
            why.append(what)
    return why


def led(conn: sqlite3.Connection, row: sqlite3.Row) -> int:
    """The highest mark among what another agent wrote that leads into the agent's reach (goals.led_level): a goal
    whose text isn't marked, which it reads with `assigned` (its reach) or `read` (every goal); with neither, no goal.
    Its own token acts at least at that level (`level_of`, acting); a run is raised to it when it reads goal text
    (`taint_reading`, loam.tokens' gate: a goal read, search, its bundle's tasks). Goal text has no level of its own
    until part 3, so this may put a run above its agent's clearance (ADR 0066)."""
    return led_by(conn, row)[0]


def led_by(conn: sqlite3.Connection, row: sqlite3.Row, run_id: int | None = None) -> tuple[int, str]:
    """`led`, and the item that leads it there, in words (goals.led_by): what the run it raises (`run_id`) says, told
    only what that run may read."""
    if not (row["can_assigned"] or row["can_read"]) or row["deleted_at"]:
        return 0, ""
    from loam import goals  # loam.goals imports this module

    return goals.led_by(conn, row["id"], None if row["can_read"] else goals.reach(conn, row["id"]), run_id)


def passed(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Whether marked material another agent wrote leads into the agent's reach (`led` above `standard`)."""
    return led(conn, row) > 0


def marked(conn: sqlite3.Connection, principal: int) -> int:
    """The level (a rank) what `principal` writes now carries (an inbox item, a pick-up, a comment, a memory, a draft:
    ADR 0066): its level acting now (`level_of`). 0 for you and a sync."""
    return level_of(conn, principal, acting=True)[0]


def handable(conn: sqlite3.Connection, principal: int, run_id: int | None) -> int:
    """The highest mark (a rank) loam hands `principal` now (a memory, an inbox item, a comment): never above
    its clearance (ADR 0066); in a run, up to it, the run then raised to what it was handed (`taint`); outside a run, only
    up to the level its definition keeps it at (`level_of`, and `led`), since nothing would hold more there (its own
    token): never its run's, which ends. You get all."""
    if principal <= OWNER_ID:
        return len(levels.LEVELS) - 1
    row = conn.execute("SELECT * FROM agent WHERE id = ?", (principal,)).fetchone()
    if row is None:
        return 0
    cap = levels.rank(cleared(conn, row, run_id))  # in a run, under its ceiling
    return cap if run_id is not None else min(cap, max(level_of(conn, principal)[0], led(conn, row)))


def taint_reading(conn: sqlite3.Connection, agent_id: int, run_id: int) -> None:
    """A run is about to read goal data (loam.tokens' gate: the reads `assigned` opens, search, its bundle): raised to
    the highest mark that leads into its agent's reach (`led`), so narrowing the agent or unassigning the goal later
    can't free what it read. A run that reads nothing stays as it is."""
    row = conn.execute("SELECT * FROM agent WHERE id = ?", (agent_id,)).fetchone()
    by, why = led_by(conn, row, run_id) if row is not None else (0, "")
    if by:
        # staff-engineer: a run with a ceiling counts what's led only up to it. What leads a goal in above the ceiling is a
        # marked item (a mention, an assignment, a comment), and every one of those is withheld from that run (`handable`);
        # the goal's own text is at most your goals' level, or `private` when it's marked, which hides it
        # (a run writes goal text only at or below its level, and a `private` one only into #private goals).
        ceiling = ceiling_of(conn, run_id)
        taint(conn, run_id, by if ceiling is None else min(by, ceiling), why)


def taint(conn: sqlite3.Connection, run_id: int | None, level: int, why: str) -> None:
    """The run was handed material marked `level` (a rank): it's at least there until it ends, whatever its agent's
    access by then (agent_run.level, `level_why` the first thing that put it there). Outside a run (None), nothing.

    staff-engineer: in its own write, committed before the caller answers; inside another write it joins that one
    (db.write), so a rollback takes the raise back with it. Only a run's start does that (loam.runs.start: the run is
    rolled back with it); every read raises outside a write, before its answer. A reader that raises inside a write must
    never answer content after that write rolled back. Another connection isn't the way out: the outer write holds the
    database's write lock, so its own write would wait on it."""
    if run_id is not None and level:
        if (ceiling := ceiling_of(conn, run_id)) is not None and level > ceiling:  # fail closed: a read that forgot to hide
            raise ApiError(403, "clearance", f"This run's ceiling is {levels.LEVELS[ceiling]}, and this is {levels.LEVELS[level]} ({why}):"
                                             " it reads nothing above its ceiling. Nothing was read")
        with db.write(conn):
            conn.execute("UPDATE agent_run SET level = ?, level_why = ? WHERE id = ? AND level < ?", (level, why, run_id, level))


def private_accounts(conn: sqlite3.Connection, row: sqlite3.Row) -> list[tuple[str, str]]:
    """The gateway accounts above `standard` (loam.levels) the agent's grants let it read, as (name, level) (every
    grant level includes read): one of the reasons `restricted` gives."""
    accounts = [(account(conn, g["account_id"]), g) for g in grants(row)]
    return [(a["name"], a["level"]) for a, g in accounts if a is not None and levels.sensitive(a["level"]) and grant_level(a, row["id"], g["level"])]


# --- Grants on gateway accounts ------------------------------------------------------------------


def grants(fields: sqlite3.Row | dict) -> list[dict]:
    """[{account_id, level, resources}] (resources: source ids, or None for the whole account). A version saved
    before grants existed has none."""
    return json.loads(fields["grants_json"]) if "grants_json" in fields.keys() else []


def sends(fields: sqlite3.Row | dict) -> bool:
    """Whether any grant may put a message on its way (draft or send): the gate's `send` scope."""
    return any(g["level"] != "read" for g in grants(fields))


def api_scopes(row: sqlite3.Row | dict) -> frozenset[str]:
    """What the agent's tokens may do (loam.tokens' gate): its scopes, `send` with a draft or send grant, `messages`
    with any grant (a channel account to read), `notes` with any vault grant, and `github` with any GitHub grant.
    """
    return frozenset(scopes(row) + (["send"] if sends(row) else []) + (["messages"] if grants(row) else [])
                     + (["notes"] if vault_grants(row) else []) + (["github"] if github_grants(row) else []))


def dormant_scopes(row: sqlite3.Row | dict, own: dict[str, str], clearance: str | None = None) -> frozenset[str]:
    """The scopes the agent holds that read one of loam's own sources (levels.SCOPE_SOURCES) above its clearance (ADR
    0066), or above `clearance` when given (`cleared`: a run's, under its ceiling): held, but they read nothing. `own`:
    levels.own. A row with no clearance is a new agent's (fail closed)."""
    clearance = clearance or (row["clearance"] if "clearance" in row.keys() else levels.NEW_AGENT)
    held = scopes(row)
    return frozenset(s for s, source in levels.SCOPE_SOURCES.items() if s in held and levels.above(own[source], clearance))


def live_scopes(conn: sqlite3.Connection, row: sqlite3.Row | dict, own: dict[str, str] | None = None) -> frozenset[str]:
    """What the agent's tokens may do now (`api_scopes`), less its dormant scopes (`dormant_scopes`): the one answer to
    "may it read this?" for every reader of scopes, the bearer gate's (loam.tokens: `request.state.scopes`) and those that
    judge an agent by its definition (loam.chat_items, loam.memory, loam.briefing, loam.desk), and the run's primer
    (loam.bundle.system_prompt), which leaves out a tool that reads nothing."""
    return api_scopes(row) - dormant_scopes(row, own if own is not None else levels.own(conn), cleared(conn, row))


def account(conn: sqlite3.Connection, account_id: int) -> sqlite3.Row | None:
    """A gateway account with its integration's name, connector (kind) and enabled flag."""
    return conn.execute("SELECT a.*, i.name, i.kind, i.enabled FROM account a JOIN integration i ON i.id = a.integration_id"
                        " WHERE a.integration_id = ?", (account_id,)).fetchone()


def grant_level(acct: sqlite3.Row | dict, agent_id: int | None, level: str) -> str | None:
    """What a grant of `level` lets the agent do on the account: the lower of the grant and the account's ceiling,
    so no grant gets around a ceiling; nothing at all on an account that belongs to another agent."""
    if acct["type"] == "agent" and acct["agent_id"] != agent_id:
        return None
    return min(level, acct["ceiling"], key=LEVELS.index)


def granted(conn: sqlite3.Connection, agent_id: int) -> list[tuple[sqlite3.Row, dict, str]]:
    """(account, grant, what it allows now) for each grant of the live agent on an account that exists and allows it
    anything: what it reaches through the gateway. Every level includes read, so each of these it may read."""
    row = conn.execute("SELECT id, grants_json, clearance FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()
    clearance = cleared(conn, row) if row is not None else None
    out = []
    for g in grants(row) if row is not None else []:
        acct = account(conn, g["account_id"])
        if acct is not None and (level := grant_level(acct, agent_id, g["level"])) and not levels.above(acct["level"], clearance):
            out.append((acct, g, level))  # one its clearance is below reads nothing: dormant (ADR 0066)
    return out


def _clean_grants(conn: sqlite3.Connection, agent_id: int | None, given: list[dict]) -> str:
    """The grants as stored (sorted, resources sorted), each checked against its account now: one per account, none
    above the ceiling or on another agent's own account, resources only the account's. A grant on an account that
    no longer exists grants nothing and is dropped (ids are never reused, so it can't come back to life)."""
    out, seen = [], set()
    for g in sorted(given, key=lambda g: g["account_id"]):
        acct = account(conn, g["account_id"])
        if acct is None:
            continue
        if g["account_id"] in seen:
            raise Invalid(f"One grant per account: {acct['name']} has two")
        seen.add(g["account_id"])
        if acct["type"] == "agent" and acct["agent_id"] != agent_id:
            raise Invalid(f"{acct['name']} belongs to {names(conn)[acct['agent_id']]}: no other agent can be granted it")
        if LEVELS.index(g["level"]) > LEVELS.index(acct["ceiling"]):
            why = "it's yours, and nothing is ever sent from your own accounts" if acct["type"] == "yours" else f"its ceiling is {acct['ceiling']}"
            raise Invalid(f"{g['level'].capitalize()} on {acct['name']} is more than it allows: {why}")
        resources = g.get("resources")
        if resources is not None:
            known = {r[0] for r in conn.execute("SELECT id FROM integration_source WHERE integration_id = ?", (g["account_id"],))}
            if not resources or not set(resources) <= known:
                raise Invalid(f"Resources on {acct['name']}: pick some of its own (discovered) folders or channels, or none for all")
            resources = sorted(set(resources))
        out.append({"account_id": g["account_id"], "level": g["level"], "resources": resources})
    return json.dumps(out)


# --- Vault grants ------------------------------------------------------------------------------------------


def vault_grants(fields: sqlite3.Row | dict) -> list[dict]:
    """[{vault_id, level}]. A version saved before vault grants existed has none."""
    return json.loads(fields["vault_grants_json"]) if "vault_grants_json" in fields.keys() else []


def vault(conn: sqlite3.Connection, vault_id: int) -> sqlite3.Row | None:
    """A vault: an integration of the vault kind, with its configuration."""
    return conn.execute("SELECT * FROM integration WHERE id = ? AND kind = 'vault'", (vault_id,)).fetchone()


def vault_ceiling(row: sqlite3.Row) -> str:
    """The most any grant on this vault allows: write only while loam may write to it."""
    return "write" if row["permission"] == "read_write" else "read"


def vault_level(conn: sqlite3.Connection, agent_id: int, vault_id: int) -> str | None:
    """What the live agent may do on the vault: the lower of its grant and the vault's ceiling; None without a grant
    (or a vault)."""
    row = conn.execute("SELECT id, vault_grants_json, clearance FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()
    grant = next((g for g in vault_grants(row) if g["vault_id"] == vault_id), None) if row is not None else None
    found = vault(conn, vault_id) if grant else None
    if found is None or levels.above(vault_level_of(found), cleared(conn, row)):  # above what it reads: dormant (ADR 0066)
        return None
    return min(grant["level"], vault_ceiling(found), key=VAULT_LEVELS.index)


def vault_read(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Whether an agent you can ask (live, not paused) may read the vault now: switched on, and the agent's grant
    reading something there (`vault_level`). What the Notes page asks before it offers Ask an agent (ADR 0046)."""
    return bool(row["enabled"]) and any(vault_level(conn, a["id"], row["id"]) for a in conn.execute(
        "SELECT id FROM agent WHERE deleted_at IS NULL AND state = 'enabled'"))


def chief_reads(conn: sqlite3.Connection, row: sqlite3.Row) -> bool | None:
    """Whether your chief of staff may read the vault now (`vault_level`, the vault switched on); None when you have
    none. What the Notes page asks before it offers Change… (#87), which your chief of staff makes."""
    chief = chief_of_staff(conn)
    return None if chief is None else bool(row["enabled"]) and bool(vault_level(conn, chief["id"], row["id"]))


def vault_dormant(conn: sqlite3.Connection, agent_id: int, vault_id: int) -> bool:
    """Whether the live agent has a grant on the vault that reads nothing, the vault being above its clearance (ADR
    0066): loam.notes answers `403 clearance` for it, where no grant at all is `404`."""
    row = conn.execute("SELECT id, vault_grants_json, clearance FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()
    found = vault(conn, vault_id) if row is not None and any(g["vault_id"] == vault_id for g in vault_grants(row)) else None
    return found is not None and levels.above(vault_level_of(found), cleared(conn, row))


def vault_level_of(row: sqlite3.Row) -> str:
    """A vault's level (loam.levels, ADR 0066): its config's, `private` when it has none (levels.of_config, failing
    closed: the migration gave every vault one)."""
    return levels.of_config(json.loads(row["config_json"]))


def vault_sensitive(row: sqlite3.Row) -> bool:
    """Whether a vault is above `standard`: reading it puts an agent at its level, and a run writes notes only
    to a vault at its level or above (loam.notes.check_level)."""
    return levels.sensitive(vault_level_of(row))


def private_vaults(conn: sqlite3.Connection, row: sqlite3.Row | dict) -> list[tuple[str, str]]:
    """The vaults above `standard` the agent's grants let it read, as (name, level) (write includes read): one of
    `restricted`'s reasons."""
    out = []
    for g in vault_grants(row):
        found = vault(conn, g["vault_id"])
        if found is not None and vault_sensitive(found):
            out.append((found["name"], vault_level_of(found)))
    return out


def _clean_vault_grants(conn: sqlite3.Connection, given: list[dict]) -> str:
    """The vault grants as stored (by vault id), each checked against its vault now: one per vault, none above what the
    vault allows. A grant on a vault that no longer exists is dropped (ids are never reused)."""
    out, seen = [], set()
    for g in sorted(given, key=lambda g: g["vault_id"]):
        found = vault(conn, g["vault_id"])
        if found is None:
            continue
        if g["vault_id"] in seen:
            raise Invalid(f"One grant per vault: {found['name']} has two")
        seen.add(g["vault_id"])
        if VAULT_LEVELS.index(g["level"]) > VAULT_LEVELS.index(vault_ceiling(found)):
            raise Invalid(f"Write on {found['name']} is more than it allows: loam only reads it (Settings → Sources)")
        out.append({"vault_id": g["vault_id"], "level": g["level"]})
    return json.dumps(out)


# --- GitHub grants (ADR 0063) -----------------------------------------------------------------------------


def github_grants(fields: sqlite3.Row | dict) -> list[dict]:
    """[{account_id, level, repos}] (level read or act; repos: source ids, or None for every repository switched on). A
    version saved before GitHub grants existed has none. A version saved with `direct` (ADR 0063's Posts without asking,
    now an Allow always, github_allowance) has it left out, so restoring one widens nothing."""
    found = json.loads(fields["github_grants_json"]) if "github_grants_json" in fields.keys() else []
    return [{k: v for k, v in g.items() if k != "direct"} for g in found]


def github_reach(conn: sqlite3.Connection, row: sqlite3.Row | dict, *, dormant: bool = False) -> list[sqlite3.Row]:
    """The repositories the agent's GitHub grants reach (integration_source rows, with `account`, the account's name, and
    `account_enabled`): each switched on (`visible`), of an account that still exists, and one the grant names, or any
    when it names none; not one above the agent's clearance (dormant: it reads nothing there, ADR 0066), unless
    `dormant` asks for those too (`needs`). Whether the account is switched on is the tools' to check (loam.github_read): the level
    rules count a repository either way."""
    out, clearance = [], cleared(conn, row)  # in a run, under its ceiling
    for g in github_grants(row):
        for source in conn.execute("SELECT s.*, i.name AS account, i.enabled AS account_enabled FROM integration_source s"
                                   " JOIN integration i ON i.id = s.integration_id WHERE i.id = ? AND i.kind = 'github' AND s.visible = 1"
                                   " ORDER BY s.name COLLATE NOCASE", (g["account_id"],)):
            if (g["repos"] is None or source["id"] in g["repos"]) and (dormant or not _dormant_repo(clearance, source)):
                out.append(source)
    return out


def _dormant_repo(clearance: str, source: sqlite3.Row) -> bool:
    """Whether the repository is above what the agent reads (`cleared`)."""
    from loam.integrations import github  # loam.integrations imports this module

    return levels.above(github.level(source), clearance)


def private_repos(conn: sqlite3.Connection, row: sqlite3.Row | dict) -> list[tuple[str, str]]:
    """The repositories the agent's GitHub grants reach that aren't public (github.level above `standard`, as their last
    sync said; one not checked yet counts), as (owner/name, level): one of `restricted`'s reasons. A tool's read checks
    GitHub's answer of the moment too, and raises the run to it when it differs (loam.github_read)."""
    from loam.integrations import github  # loam.integrations imports this module

    return [(s["name"], level) for s in github_reach(conn, row) if levels.sensitive(level := github.level(s))]


def reads_profile(conn: sqlite3.Connection, agent_id: int) -> bool:
    """Whether loam hands the agent what it knows of you, USER.md and memory's shared view of you (loam.user_md,
    loam.memory): while its clearance is at least your profile's read level (levels.own `profile_read`, `restricted`
    after the migration; ADR 0066, the owner's answer of 2026-12-01). Once there is one (`profile_held`) it puts the agent
    at that level (`reach`): it sends only to you, and writes only to destinations at that level or above. Keeping
    memory about you is writing to your profile at its write level (`private`), which any run may."""
    row = conn.execute("SELECT id, clearance FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone() if agent_id > OWNER_ID else None
    return row is not None and not levels.above(levels.own(conn)["profile_read"], cleared(conn, row))  # a run's: under its ceiling


def profile_held(conn: sqlite3.Connection) -> bool:
    """Whether loam has a profile of you to hand an agent: a USER.md with text in it, or memory (a Honcho integration
    switched on), whose shared view of you it may hold, your words sent or not.

    staff-engineer: your profile puts an agent cleared for it at its read level only once there is one (`reach`), as there
    is nothing to read before: so an agent at `restricted` clearance, the new default, isn't held to send only to you
    on a loam with no USER.md and no memory. `restricted` is asked live, so it is from the moment either appears, its run
    in progress too."""
    from loam import memory, user_md  # both import this module

    row = user_md.current(conn)
    integration = memory._integration(conn)
    return bool(row and row["body"].strip()) or (integration is not None and bool(integration["enabled"]))


def needs(conn: sqlite3.Connection, fields: sqlite3.Row | dict, agent_id: int | None) -> list[tuple[str, str]]:
    """What the agent's definition reads, with each one's level, as (what, level): its scopes that read one of loam's own
    (levels.SCOPE_SOURCES) and, with `read`, each visible calendar (`calendars`), then each account, vault and repository
    its grants reach, dormant ones too. Its clearance
    must be at least each (`check_clearance`); the Access tab shows them (web/src/lib/agents.ts `clearanceNeeds`)."""
    from loam.integrations import github  # loam.integrations imports this module

    own, held = levels.own(conn), scopes(fields)
    out = [(SCOPE_WORDS[scope].capitalize(), own[source]) for scope, source in levels.SCOPE_SOURCES.items() if scope in held]
    if "read" in held:  # all goals reads every visible calendar's events
        out += [(f"{name}, a calendar", level) for name, level in calendars(conn)]
    for g in grants(fields):
        acct = account(conn, g["account_id"])
        if acct is not None and grant_level(acct, agent_id, g["level"]):
            out.append((f"{acct['name']}, an account", acct["level"]))
    for g in vault_grants(fields):
        if (found := vault(conn, g["vault_id"])) is not None:
            out.append((f"{found['name']}, a vault", vault_level_of(found)))
    out += [(f"{s['name']}, a repository", github.level(s)) for s in github_reach(conn, fields, dormant=True)]
    return out


def update_from_host(conn: sqlite3.Connection, agent_id: int, changes: dict) -> sqlite3.Row:
    """`update`, from the host's command line (loam.cli, its scripts): the clearance raised, when the change needs
    more, to what it needs, as the one exception to the code (ADR 0066 §8: a shell on loam's host is yours already), and
    audited all the same in the same write (`agents.<id>.clearance`, session `cli`). Never lowered here."""
    from loam import secrets  # loam.secrets is loam's audit; it imports nothing of this module

    with db.write(conn):
        row = get(conn, agent_id)
        fields = _snapshot(row) | changes
        need = max([level for _, level in needs(conn, fields, agent_id)] + [row["clearance"]], key=levels.rank)
        row = update(conn, agent_id, changes | {"clearance": need})
        raised = need != fields["clearance"]
        if raised:
            secrets.audit_destination(conn, levels.OWN_ID, row["name"], "changed", [f"agents.{agent_id}.clearance"], None, "cli")
    if raised:
        secrets.log_destination(levels.OWN_ID, row["name"], "changed", [f"agents.{agent_id}.clearance"], None)
    return row


def check_clearance(conn: sqlite3.Connection, fields: sqlite3.Row | dict, agent_id: int | None) -> None:
    """A definition reads nothing above its clearance (ADR 0066): a scope or a grant that would is refused, `422`, when
    the agent is saved or restored, with what and why."""
    for what, level in needs(conn, fields, agent_id):
        if levels.above(level, fields["clearance"]):
            raise Invalid(f"{what} is {level}, above {fields['name']}'s clearance ({fields['clearance']}): raise its clearance"
                          " first (it takes the 6-digit code), or leave it out")


def _clean_github_grants(conn: sqlite3.Connection, given: list[dict]) -> str:
    """The GitHub grants as stored (by account id, repos sorted), each checked against its account now: one per account,
    repositories only the account's own (discovered). A grant on an account that no longer exists is dropped (ids are
    never reused)."""
    out, seen = [], set()
    for g in sorted(given, key=lambda g: g["account_id"]):
        found = conn.execute("SELECT name FROM integration WHERE id = ? AND kind = 'github'", (g["account_id"],)).fetchone()
        if found is None:
            continue
        if g["account_id"] in seen:
            raise Invalid(f"One grant per GitHub account: {found['name']} has two")
        seen.add(g["account_id"])
        repos = g.get("repos")
        if repos is not None:
            known = {r[0] for r in conn.execute("SELECT id FROM integration_source WHERE integration_id = ?", (g["account_id"],))}
            if not repos or not set(repos) <= known:
                raise Invalid(f"Repositories on {found['name']}: pick some of its own (Settings → Sources → {found['name']}), or none for every one switched on")
            repos = sorted(set(repos))
        out.append({"account_id": g["account_id"], "level": g["level"], "repos": repos})
    return json.dumps(out)


# --- Skills ---------------------------------------------------------------------------------------------------


def skills(fields: sqlite3.Row | dict) -> list[int]:
    """The assigned skills' ids. A version saved before skills existed has none."""
    return json.loads(fields["skills_json"]) if "skills_json" in fields.keys() else []


def _clean_skills(conn: sqlite3.Connection, given: list[int]) -> str:
    """The skills as stored: sorted, each once. A skill that no longer exists is dropped (ids are never reused)."""
    known = {r[0] for r in conn.execute("SELECT id FROM skill")}
    return json.dumps(sorted(set(given) & known))


def _snapshot(row: sqlite3.Row | dict) -> dict:
    return {k: row[k] for k in VERSIONED}


def builtin_tools(fields: sqlite3.Row | dict) -> list[str]:
    return json.loads(fields["builtin_tools_json"])


def _public(fields: dict) -> dict:
    """Columns as the API shows them. A version saved before a field existed simply lacks it."""
    shown = {k: v for k, v in fields.items() if not k.startswith("can_") and k not in ("builtin_tools_json", "grants_json", "vault_grants_json", "skills_json",
                                                                                     "github_grants_json")} \
        | {"scopes": scopes(fields)}
    return shown | ({"builtin_tools": builtin_tools(fields)} if "builtin_tools_json" in fields else {}) | (
        {"grants": grants(fields)} if "grants_json" in fields else {}) | (
        {"vault_grants": vault_grants(fields)} if "vault_grants_json" in fields else {}) | (
        {"github_grants": github_grants(fields)} if "github_grants_json" in fields else {}) | (
        {"skills": skills(fields)} if "skills_json" in fields else {}) | (
        {"keep_transcripts": bool(fields["keep_transcripts"])} if "keep_transcripts" in fields else {}) | (
        {"keep_memories": bool(fields["keep_memories"])} if "keep_memories" in fields else {})


def codex_refused(tools: set[str], skilled: bool) -> str | None:
    """Why Codex can't run an agent with these built-in tools (and skills, when `skilled`), or None (ADR 0051).
    Codex has no tool of its own that reads, finds or searches files, nor one that fetches a page: it does all of that
    with its shell, which can do anything else too, and it opens a skill's SKILL.md with that shell. So a grant Codex
    could only give by widening it is refused, never widened: those tools need Shell, Web fetch isn't possible, and nor
    are skills without Shell. Edit and Write are one tool in Codex (apply_patch): one without the other is refused too,
    rather than saved as no write at all (loam.bundle)."""
    if "webfetch" in tools:
        return "Codex has no web fetch tool: untick Web fetch for a Codex agent"
    if len(tools & {"edit", "write"}) == 1:
        return "Codex edits and writes files with one tool: tick both Edit and Write files, or neither"
    if tools & {"read", "glob", "grep"} and "bash" not in tools:
        return "Codex reads, finds and searches files only with its shell: tick Shell too, or untick Read, Find and Search files"
    if skilled and "bash" not in tools:
        return "Codex opens a skill's SKILL.md with its shell: tick Shell too, or take its skills away"
    return None


def not_built(runtime: str, built: frozenset[str] | None) -> str | None:
    """Why an agent on `runtime` doesn't run, when the agent runner wasn't built with it: the runtime and the exact command
    that adds it, which keeps what the runner has (scripts/runner-setup.sh). None when it was, or nobody knows."""
    if built is None or runtime in built:
        return None
    return (f"loam's agent runner has no {runtime}: it was built with {', '.join(sorted(built))}. To add it, run"
            f" scripts/runner-setup.sh --runtimes {','.join(sorted(built | {runtime}))} on loam's host")


def to_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], **_public(_snapshot(row)), "state": row["state"], "run_requested_at": row["run_requested_at"],
            "version": row["version"], "created_at": row["created_at"], "modified_at": row["modified_at"]}


# --- Principals: who wrote something ----------------------------------------------------------------------


class _Names(dict):
    def __missing__(self, principal: int) -> str:
        return "integration (deleted)" if principal < 0 else "(unknown)"


def integration_principal(integration_id: int) -> int:
    """What a sync writes as: minus the integration's id, so it can't collide with you (0) or an agent (> 0).
    Integration ids are AUTOINCREMENT (docs/DESIGN.md), so a deleted integration's edits never pass to a new one."""
    return -integration_id


def names(conn: sqlite3.Connection) -> dict[int, str]:
    """Every principal id's name as shown today: 'me', an agent's current name or "<name> (deleted)", or
    "integration:<name>". Built once per response; there are only a handful."""
    rows = conn.execute("SELECT id, name, deleted_at FROM agent").fetchall()
    integrations = conn.execute("SELECT id, name FROM integration").fetchall()
    return _Names({OWNER_ID: RESERVED}
                  | {r["id"]: f"{r['name']} (deleted)" if r["deleted_at"] else r["name"] for r in rows}
                  | {integration_principal(r["id"]): f"integration:{r['name']}" for r in integrations})


# --- Agents -------------------------------------------------------------------------------------------------


def get(conn: sqlite3.Connection, agent_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()
    if row is None:
        raise NotFound("No such agent")
    return row


def list_agents(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM agent WHERE deleted_at IS NULL ORDER BY name COLLATE NOCASE").fetchall()


def _check(fields: dict) -> None:
    if fields["name"].casefold() == RESERVED:
        raise Invalid(f"“{RESERVED}” is you; give the agent its own name")
    if "{{" in fields["name"] or "}}" in fields["name"]:  # a soul's placeholder (CHIEF_OF_STAFF) is never a name it could reach
        raise Invalid("An agent's name can't hold {{ or }}: a soul's placeholders are written that way")
    if fields["can_calendar"] and not fields["can_write"]:
        raise Invalid("Writing calendar events needs Write too")
    if fields["can_read"] and fields["can_assigned"]:
        raise Invalid("Read all goals or only those assigned to it, not both")
    if fields["can_contacts"] and not fields["can_read"]:
        raise Invalid("Contacts needs Read (all goals) too")
    if fields["can_assigned"] and not fields["can_write"]:
        raise Invalid("Reading only its assigned goals needs Write too, to report back on them")
    if not fields["can_read"] and not fields["can_write"]:  # the table's CHECK; said here, not as a clash of names
        raise Invalid("Give it Read or Write: an agent that can do neither has no way to report back")
    if not 1 <= fields["max_runs_per_day"] <= 1000:
        raise Invalid("Runs per day: 1 to 1000")
    if not 1 <= fields["max_chats_per_day"] <= 1000:
        raise Invalid("Chat turns per day: 1 to 1000")
    if not 0 <= fields["max_cost_usd"] <= MAX_COST:
        raise Invalid(f"Cost per run: 0 (no limit) to {MAX_COST} US dollars")
    _check_provider(fields)
    _check_model(fields)
    if fields["runtime"] == "codex" and (why := codex_refused(set(builtin_tools(fields)), bool(skills(fields)))):
        raise Invalid(why)


def _check_model(fields: dict) -> None:
    """A model its provider runs: on OpenRouter (OpenCode, as _check_provider said), one of OpenRouter's ids, not ChatGPT's;
    else, for OpenCode and Codex, one your ChatGPT account may offer (OpenCode: one its pinned list knows), and for Claude
    Code no OpenAI model."""
    if fields.get("provider") == "openrouter":
        if not OPENROUTER_MODEL.fullmatch(fields["model"]):
            raise Invalid("An agent on OpenRouter runs a model from OpenRouter's list, such as anthropic/claude-haiku-4.5: pick one from"
                          " the Model list")
        return
    openai = OPENAI_MODEL.match(fields["model"]) is not None
    named = {"codex": "Codex", "opencode": "OpenCode"}.get(fields["runtime"])
    if named and not openai:  # no default: what a ChatGPT plan offers changes (loam.chatgpt.models)
        raise Invalid(f"{named} agents run on your ChatGPT subscription: give a model your account offers"
                      " (scripts/openai-models.sh lists them)")
    if fields["runtime"] == "opencode" and fields["model"].removeprefix("openai/") not in chatgpt.OPENCODE_MODELS:
        raise Invalid(f"OpenCode in loam's agent runner can't run {fields['model']}: pick one from the Model list")
    if fields["runtime"] == "claude-code" and openai:
        raise Invalid("Claude Code runs Claude models; for an OpenAI model pick the OpenCode or Codex runtime")


def _check_provider(fields: dict) -> None:
    """`provider`: '' (the runtime's subscription) or an API key's provider in loam.providers' registry, one that runs the
    agent's runtime. staff-engineer: checked here, not by a CHECK, which migration 0104 had to rebuild the table to widen."""
    from loam import providers  # here: providers imports this module

    given = fields.get("provider", "")  # none in a database before migration 146
    keyed = providers.KEYED.get(given)
    if given and keyed is None:
        raise Invalid(f"Runs on: an API key's provider ({', '.join(providers.KEYED)}), or nothing for the runtime's subscription")
    if keyed and fields["runtime"] not in keyed.runtimes:
        raise Invalid(f"The {providers.KEY_NAME[given]} runs {' or '.join(providers.RUNTIME_NAMES[r] for r in keyed.runtimes)} agents:"
                      " pick that runtime")


def _name_taken(name: str) -> ApiError:
    return ApiError(409, "name_taken", f"An agent named “{name}” already exists")


def _store_version(conn: sqlite3.Connection, agent_id: int, version: int, fields: dict, now: str, restored_from: int | None = None) -> None:
    conn.execute("INSERT INTO agent_version (agent_id, version, snapshot_json, restored_from, created_at) VALUES (?, ?, ?, ?, ?)",
                 (agent_id, version, json.dumps(fields), restored_from, now))


def create(conn: sqlite3.Connection, fields: dict) -> sqlite3.Row:
    """A new agent, enabled, as version 1, with a new id. `fields` holds every VERSIONED column; the daily cap may
    be left out for its default."""
    fields = {"max_runs_per_day": RUNS_PER_DAY, "can_contacts": 0, "can_reading": 0, "can_assigned": 0, "grants_json": "[]",
              "max_sends_per_hour": SENDS_PER_HOUR, "max_cost_usd": 0, "keep_transcripts": 0, "vault_grants_json": "[]",
              "max_chats_per_day": CHATS_PER_DAY, "skills_json": "[]", "github_grants_json": "[]", "keep_memories": 1,
              "clearance": levels.NEW_AGENT, "provider": ""} | fields
    _check(fields)
    fields["grants_json"] = _clean_grants(conn, None, json.loads(fields["grants_json"]))
    fields["vault_grants_json"] = _clean_vault_grants(conn, json.loads(fields["vault_grants_json"]))
    fields["github_grants_json"] = _clean_github_grants(conn, json.loads(fields["github_grants_json"]))
    fields["skills_json"] = _clean_skills(conn, json.loads(fields["skills_json"]))
    check_clearance(conn, fields, None)
    now = _iso(datetime.now(UTC))
    try:
        with db.write(conn):
            agent_id = conn.execute(
                f"INSERT INTO agent ({', '.join(VERSIONED)}, created_at, modified_at) VALUES ({', '.join('?' * len(VERSIONED))}, ?, ?)",
                (*(fields[k] for k in VERSIONED), now, now),
            ).lastrowid
            _store_version(conn, agent_id, 1, _snapshot(fields), now)
    except sqlite3.IntegrityError:  # the unique name (CHECK failures can't reach here: _check runs first)
        raise _name_taken(fields["name"]) from None
    return get(conn, agent_id)


def _apply(conn: sqlite3.Connection, row: sqlite3.Row, fields: dict, now: str, restored_from: int | None = None) -> None:
    """Make `fields` the agent's definition, as the next version. Inside a write transaction."""
    _check(fields)
    fields = fields | {"grants_json": _clean_grants(conn, row["id"], json.loads(fields["grants_json"])),
                       "vault_grants_json": _clean_vault_grants(conn, json.loads(fields["vault_grants_json"])),
                       "github_grants_json": _clean_github_grants(conn, json.loads(fields.get("github_grants_json", "[]"))),  # none before an earlier change
                       "skills_json": _clean_skills(conn, json.loads(fields["skills_json"]))}
    check_clearance(conn, fields, row["id"])
    version = row["version"] + 1
    try:
        conn.execute(f"UPDATE agent SET {', '.join(f'{k} = ?' for k in VERSIONED)}, version = ?, modified_at = ? WHERE id = ?",
                     (*(fields[k] for k in VERSIONED), version, now, row["id"]))
    except sqlite3.IntegrityError:  # renamed (or restored) to a name another agent has
        raise _name_taken(fields["name"]) from None
    _store_version(conn, row["id"], version, fields, now, restored_from)


def update(conn: sqlite3.Connection, agent_id: int, changes: dict, state: str | None = None) -> sqlite3.Row:
    """Change VERSIONED fields (a new version, only if anything changed) and/or the state (no version).

    Pausing also ends its running run as failed, so the run token stays dead after a resume, and drops a pending
    Run now: the kill switch must not leave work queued for when you resume."""
    now = _iso(datetime.now(UTC))
    with db.write(conn):
        row = get(conn, agent_id)  # inside the transaction, so two edits can't claim the same version
        if "grants_json" in changes:  # as stored, so the same grants in another order aren't a change
            changes = changes | {"grants_json": _clean_grants(conn, agent_id, json.loads(changes["grants_json"]))}
        if "vault_grants_json" in changes:
            changes = changes | {"vault_grants_json": _clean_vault_grants(conn, json.loads(changes["vault_grants_json"]))}
        if "github_grants_json" in changes:
            changes = changes | {"github_grants_json": _clean_github_grants(conn, json.loads(changes["github_grants_json"]))}
        if "skills_json" in changes:
            changes = changes | {"skills_json": _clean_skills(conn, json.loads(changes["skills_json"]))}
        fields = _snapshot(row) | changes
        if fields != _snapshot(row):
            _apply(conn, row, fields, now)
        if state and state != row["state"]:
            conn.execute("UPDATE agent SET state = ?, modified_at = ? WHERE id = ?", (state, now, agent_id))
        if state == "paused" and row["state"] != "paused":
            conn.execute("UPDATE agent SET run_requested_at = NULL WHERE id = ?", (agent_id,))
            _end_runs(conn, agent_id, now, "Paused while running")
    return get(conn, agent_id)


def _end_runs(conn: sqlite3.Connection, agent_id: int, now: str, why: str) -> None:
    """End the agent's run in progress as failed: its run token stops for good. Inside a write transaction. An episode
    it kept is dropped: an interrupted run's isn't settled, so it would only wait for the purge. Your targets hear
    it stopped."""
    from loam import targets  # here: targets imports goals, which imports this

    ended = [r[0] for r in conn.execute("SELECT id FROM agent_run WHERE agent_id = ? AND status = 'running' AND expires_at > ?", (agent_id, now))]
    conn.execute("DELETE FROM memory_episode WHERE session IS NULL AND run_id IN (SELECT id FROM agent_run WHERE agent_id = ?"
                 " AND status = 'running' AND expires_at > ?)", (agent_id, now))
    conn.execute("UPDATE agent_run SET status = 'failed', ended_at = ?, token_hash = NULL, summary = ?"
                 " WHERE agent_id = ? AND status = 'running' AND expires_at > ?", (now, why, agent_id, now))
    for run_id in ended:
        targets.run_finished(conn, run_id, "stopped")


def versions(conn: sqlite3.Connection, agent_id: int) -> list[dict]:
    current = get(conn, agent_id)["version"]
    rows = conn.execute("SELECT * FROM agent_version WHERE agent_id = ? ORDER BY version DESC", (agent_id,)).fetchall()
    return [{"version": r["version"], **_public(json.loads(r["snapshot_json"])),
             "restored_from": r["restored_from"],
             "current": r["version"] == current, "created_at": r["created_at"]} for r in rows]


def restore(conn: sqlite3.Connection, agent_id: int, version: int) -> sqlite3.Row:
    """Store an older version again as the newest, its name included. The state is left alone: a restore never
    resumes an agent."""
    now = _iso(datetime.now(UTC))
    with db.write(conn):
        row = get(conn, agent_id)
        old = conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = ?", (agent_id, version)).fetchone()
        if old is None:
            raise NotFound("No such version")
        snapshot = json.loads(old["snapshot_json"])
        # staff-engineer: a field added after that version keeps its current value rather than failing the restore, but
        # a scope or grants it lacks are off, as `scopes` shows that version: restoring never widens access (nor mixes read and
        # assigned). Nor does it start keeping transcripts. Its grants are checked against the accounts as they are now
        # (_apply): one above a ceiling refuses it. A version from before `provider` ran on its runtime's subscription, so
        # it does again. Its skills are those it had (none before skills existed), less any
        # deleted since. A restore never switches memory back on (ADR 0063, 4a′): the lower of the switch as it is now and
        # the version's, which one from before the switch existed (migration 112) lacks: then it stays as it is now.
        _apply(conn, row, _snapshot(row) | _columns(set()) | {"grants_json": "[]", "vault_grants_json": "[]", "keep_transcripts": 0, "skills_json": "[]",
                                                              "github_grants_json": "[]", "provider": ""}
               | {k: snapshot[k] for k in VERSIONED if k in snapshot}
               | {"keep_memories": min(row["keep_memories"], snapshot.get("keep_memories", row["keep_memories"]))}, now, restored_from=version)
    return get(conn, agent_id)


def delete(conn: sqlite3.Connection, agent_id: int) -> None:
    """For good: its tokens, versions, run transcripts and memories go, a run in progress ends (its run token stops at
    once), and the row stays as a tombstone (id and name) so what it wrote, and its run log, still have an author. The
    name is free again; a new agent with it gets a new id, and a new peer in Honcho."""
    now = _iso(datetime.now(UTC))
    with db.write(conn):
        get(conn, agent_id)
        conn.execute("DELETE FROM api_token WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM agent_version WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM recipient WHERE agent_id = ?", (agent_id,))  # its allowlist; held drafts wait for you
        # Its memories: loam's records now, Honcho's conclusions by the memory job (forget_memory,
        # loam.memory.work), so deleting never waits for Honcho or fails with it.
        conn.execute("DELETE FROM memory WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM memory_episode WHERE agent_id = ? AND honcho_id IS NULL", (agent_id,))  # posted ones: by their session
        # Its runs' transcripts: private data kept only while the agent is; the run log itself stays.
        conn.execute("DELETE FROM run_transcript WHERE run_id IN (SELECT id FROM agent_run WHERE agent_id = ?)", (agent_id,))
        _end_runs(conn, agent_id, now, DELETED_RUN)
        conn.execute("UPDATE agent SET description = '', soul_md = '', model = '', run_requested_at = NULL,"
                     " deleted_at = ?, modified_at = ?, forget_memory = forget_memory + 1 WHERE id = ?",
                     (now, now, agent_id))


# --- Your chief of staff (ADR 0039): the agent a soul names by a placeholder ----------------------------------


CHIEF_OF_STAFF = "{{chief_of_staff}}"


def chief_of_staff(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The agent you picked as your chief of staff; None when you picked none, or it's been deleted since."""
    return conn.execute("SELECT a.* FROM owner o JOIN agent a ON a.id = o.chief_of_staff_id AND a.deleted_at IS NULL"
                        " WHERE o.id = 1").fetchone()


def fill(conn: sqlite3.Connection, soul_md: str) -> str:
    """The soul as a run reads it: CHIEF_OF_STAFF becomes your chief of staff's name, which is also what a goal is
    assigned to it by. With none picked it stays as written: a goal assigned to it is refused (422, no such agent), so
    nothing goes to a wrong agent; the run says so in its summary, and Settings → Agents says none is picked."""
    chief = chief_of_staff(conn)
    return soul_md if chief is None else soul_md.replace(CHIEF_OF_STAFF, chief["name"])


# --- Assignment: a goal's assignee is an agent's id --------------------------------------------------


def assignee(conn: sqlite3.Connection, ref: str | int, *, deleted: bool = False) -> int:
    """The id of the agent a goal is assigned to: a name (str, any case) is always a name, an id (int) an id.
    Only live agents, unless `deleted` (ids only: a deleted agent's goals can still be found, not assigned).
    `me` never is one: an unassigned goal is already yours."""
    ref = ref.strip() if isinstance(ref, str) else ref
    if ref == OWNER_ID or (isinstance(ref, str) and ref.casefold() == RESERVED):
        raise Invalid("`me` isn't an agent: an unassigned goal is already yours")
    if isinstance(ref, int):
        row = conn.execute(f"SELECT id FROM agent WHERE id = ?{'' if deleted else ' AND deleted_at IS NULL'}", (ref,)).fetchone()
    else:
        row = conn.execute("SELECT id FROM agent WHERE name = ? AND deleted_at IS NULL", (ref,)).fetchone()
    if row is None:
        raise Invalid(f"no agent {ref!r}")
    return row["id"]


def check_delegation(conn: sqlite3.Connection, principal: int, agent_id: int) -> None:
    """ADR 0066: an agent reaches (assigns, mentions, replies to) only agents cleared for the level it acts at
    (`level_of`, acting), so what it carries can't move to one that may not read it; anything else is 403 delegation.
    What it writes is marked with that level, and raises the run that reads it. Your writes (and a sync's, which reach
    nobody) are never refused."""
    if principal <= OWNER_ID:
        return
    rank, why = level_of(conn, principal, acting=True)
    target = conn.execute("SELECT clearance FROM agent WHERE id = ?", (agent_id,)).fetchone()
    if not rank or target is None or not levels.above(levels.LEVELS[rank], target["clearance"]):
        return
    who = names(conn)
    raise ApiError(403, "delegation", f"{who[principal]} read {why}, so it can assign, mention or reply to only"
                                      f" agents cleared for {levels.LEVELS[rank]}, and {who[agent_id]} is cleared for {target['clearance']}")


def level_refused(conn: sqlite3.Connection, principal: int, destination: str, level: str) -> ApiError | None:
    """The refusal of a write or a send by `principal` to `destination`, a source at `level`, when it acts above it (ADR
    0066: a run writes only to destinations at its level or above), as `403 level`; None when it may. You and a sync
    never are."""
    if principal <= OWNER_ID:
        return None
    rank, why = level_of(conn, principal, acting=True)
    if rank <= levels.rank(level):
        return None
    name = names(conn)[principal]
    return ApiError(403, "level", f"{name} read {why}, so it writes only to {levels.LEVELS[rank]} destinations"
                                  f"{' or above' if rank < len(levels.LEVELS) - 1 else ''}, and {destination} is {level}. Nothing was written")


def check_level(conn: sqlite3.Connection, principal: int, destination: str, level: str) -> None:
    """`level_refused`, raised."""
    if (refused := level_refused(conn, principal, destination, level)) is not None:
        raise refused


def check_own_write(conn: sqlite3.Connection, request: Request, source: str) -> None:
    """A write by an agent into one of loam's own sources besides goals (`contacts`, `reading`: the Desk's pages) goes
    only where that source is at its level or above (ADR 0066, `check_level`: `403 level`). Asked by those sources'
    route dependencies for every method that writes; you are never refused."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):  # auth.SAFE_METHODS; loam.auth imports this module
        check_level(conn, get_principal(request), f"your {source}", levels.own(conn)[source])


def check_goal_write(conn: sqlite3.Connection, principal: int, goal_id: str | None, run_id: int | None, *, marked: bool | None = None) -> None:
    """ADR 0066: an agent changes goal content (a goal's title, notes, fields, subgoals or files, an event a goal
    links to) only at or below your goals' level (`check_level`: `403 level`), and only where every other agent whose
    reach holds the goal (loam.goals.readers) is at its level or above by its own access (`level_of`), since goal text
    carries no mark and that one would read the change as its own (`403 delegation`, as check_delegation refuses
    reaching it). Called where goals.check_write is, before anything is written, a linked goal's event included
    (goals.BEFORE_CHANGE), and again inside the write's transaction where that event is written in between; a restore
    inside its transaction, once the goal is back in reach. Your writes and a sync's are never refused, nor is a status change
    (goals.STATUS: done or not done carries no content), which isn't asked. A marked comment
    still reaches the goal.

    A `#private` goal (`marked`, the goal written, else `goal_id` as stored) is a `private` destination in
    loam's own data, which only you read: any run may write it, a `private` one too. Every agent that sees it reads it
    at `private` (loam.goals.visible hides it from the others), so no reader is asked."""
    if principal <= OWNER_ID:
        return
    from loam import goals  # loam.goals imports this module

    if goals.is_private(conn, goal_id, unknown=False) if marked is None else marked:
        return
    check_level(conn, principal, "your goals", levels.own(conn)["goals"])
    if goal_id is None:
        return

    rank, why = level_of(conn, principal, acting=True)
    below = [a for a in sorted(goals.readers(conn, goal_id)) if a != principal and level_of(conn, a)[0] < rank]
    if not rank or not below:
        return
    who = names(conn)
    raise ApiError(403, "delegation", f"{who[principal]} read {why}, so it can change a goal only if every agent"
                                      f" that reads it reads {levels.LEVELS[rank]} data too, and {who[below[0]]} reads this goal but doesn't:"
                                      " ask your owner to make this change")


def check_assign(conn: sqlite3.Connection, principal: int, agent_id: int) -> None:
    """Whether `principal` may assign a goal to agent `agent_id`: the one place that decides. Reaching a write
    already took the owner's session or an agent with `write`. An agent never assigns to itself, since that
    would let it trigger its own runs; one acting above `standard` assigns only to agents cleared for that level (check_delegation). Chain
    depth and the daily cap apply to the item and the run it makes (may_notify, loam.runs), not to the assignment."""
    if principal == agent_id:
        raise ApiError(403, "delegation", "An agent can't assign a goal to itself")
    check_delegation(conn, principal, agent_id)


def assignees(principal: int, assignee_id: int | None) -> bool:
    """Whether `principal` may close, reopen or reassign a goal assigned to `assignee_id` (docs/API.md, Assigned goals): its assignee
    and you may; another agent may not. An unassigned goal is anyone's who may write (assigning it: check_assign). A
    sync (principal < 0) isn't an agent finishing or taking someone's work, so it's never refused."""
    return assignee_id is None or principal <= OWNER_ID or principal == assignee_id


def check_assignee(conn: sqlite3.Connection, principal: int, assignee_id: int | None, doing: str) -> None:
    """`assignees`, as the 403 not_assignee a write answers, judged by the assignee before that write; `doing` says
    what was refused ("mark it done or reopen it", "hand it back or reassign it"). Called before anything is written.
    Together the two refusals close the two-step way round: hand it back, then close it."""
    if not assignees(principal, assignee_id):
        who = names(conn)[assignee_id]
        raise ApiError(403, "not_assignee", f"This goal is assigned to {who}: only {who} or the owner can {doing}")


def may_notify(conn: sqlite3.Connection, principal: int, agent_id: int, depth: int) -> bool:
    """Whether a write by `principal` puts an item at chain depth `depth` into agent `agent_id`'s inbox, and
    so can make it due: the one place that decides, beside check_assign. Your writes always count. An agent's
    count for other agents until the chain reaches MAX_CHAIN; its own never, so it can't trigger itself. A sync
    (principal < 0) is text from outside, which never counts.

    An agent acting above `standard` (a run that has read restricted or private data) reaching one cleared below that
    level (a mention, a reply on a thread it follows, an assignment) raises 403 delegation, whatever the depth: the item
    would carry its text there. Callers run this inside the
    write's transaction, so the refusal undoes the write too.
    """
    if principal == agent_id or principal < OWNER_ID:
        return False
    check_delegation(conn, principal, agent_id)
    return principal == OWNER_ID or depth < MAX_CHAIN


# --- HTTP: owner routes (/ui/api) ---------------------------------------------------------------------------


def _printable(name: str) -> str:
    # Control and format characters (category C*, e.g. the bidi override U+202E) could disguise an author name.
    if any(unicodedata.category(c)[0] == "C" for c in name):
        raise ValueError("must not contain control or invisible characters")
    return name


Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40), AfterValidator(_printable)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200), AfterValidator(_printable)]
Soul = Annotated[str, StringConstraints(max_length=100_000)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)]  # loam.auth.Code, which imports this module
MODEL_MAX = 80  # characters of an agent's model
Model = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MODEL_MAX, pattern=r"^[A-Za-z0-9._:/@~-]*$")]
Scopes = Annotated[set[Literal[SCOPES]], Field(min_length=1)]
Runtime = Literal["claude-code", "codex", "opencode"]
ProviderKind = Annotated[str, StringConstraints(max_length=40)]  # '' or an API key's provider: checked against loam.providers
BuiltinTools = list[Literal[BUILTIN_TOOLS]]
RunsPerDay = Annotated[int, Field(ge=1, le=1000)]
SendsPerHour = Annotated[int, Field(ge=1, le=1000)]
CostPerRun = Annotated[float, Field(ge=0, le=MAX_COST)]  # 0: no limit
owner_router = APIRouter()


class Grant(BaseModel):
    """One grant: an account, a level, and optionally some of its resources (source ids; null: all)."""
    model_config = ConfigDict(extra="forbid")
    account_id: int
    level: Literal[LEVELS]
    resources: Annotated[list[int], Field(max_length=200)] | None = None


Grants = Annotated[list[Grant], Field(max_length=100)]


class VaultGrant(BaseModel):
    """One vault grant: a vault and what the agent may do there."""
    model_config = ConfigDict(extra="forbid")
    vault_id: int
    level: Literal[VAULT_LEVELS]


VaultGrants = Annotated[list[VaultGrant], Field(max_length=50)]


class GitHubGrant(BaseModel):
    """One GitHub grant: an account (a github integration's id), read or act (act includes read: loam.github_act,
    every write held in Approvals unless you allowed its kind always), optionally some of its repositories (source ids;
    null: every one switched on)."""
    model_config = ConfigDict(extra="forbid")
    account_id: int
    level: Literal[GITHUB_LEVELS]
    repos: Annotated[list[int], Field(min_length=1, max_length=1000)] | None = None


GitHubGrants = Annotated[list[GitHubGrant], Field(max_length=20)]
Skills = Annotated[list[int], Field(max_length=100)]  # skill ids (loam.skills)


class AgentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    description: Description | None = None
    soul_md: Soul | None = None
    runtime: Runtime | None = None
    provider: ProviderKind | None = None
    model: Model | None = None
    scopes: Scopes | None = None
    builtin_tools: BuiltinTools | None = None
    max_runs_per_day: RunsPerDay | None = None
    max_chats_per_day: RunsPerDay | None = None
    grants: Grants | None = None
    vault_grants: VaultGrants | None = None
    github_grants: GitHubGrants | None = None
    skills: Skills | None = None
    max_sends_per_hour: SendsPerHour | None = None
    max_cost_usd: CostPerRun | None = None
    keep_transcripts: bool | None = None
    keep_memories: bool | None = None
    clearance: levels.Level | None = None  # any change of it takes a fresh code, either way (ADR 0066)
    state: Literal["enabled", "paused"] | None = None
    code: Code = ""  # a fresh 6-digit code, when it changes the clearance


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    description: Description = ""
    soul_md: Soul = ""
    runtime: Runtime = "claude-code"
    provider: ProviderKind = ""
    model: Model = ""
    scopes: Scopes = Field(default_factory=lambda: set(NEW_SCOPES))
    builtin_tools: BuiltinTools = []
    max_runs_per_day: RunsPerDay = RUNS_PER_DAY
    max_chats_per_day: RunsPerDay = CHATS_PER_DAY
    grants: Grants = []
    vault_grants: VaultGrants = []
    github_grants: GitHubGrants = []
    skills: Skills = []
    max_sends_per_hour: SendsPerHour = SENDS_PER_HOUR
    max_cost_usd: CostPerRun = 0
    keep_transcripts: bool = False
    keep_memories: bool = True
    clearance: levels.Level = levels.NEW_AGENT  # any other takes a fresh code (ADR 0066)
    code: Code = ""


class RestoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Code = ""  # a fresh 6-digit code, when the version's clearance isn't the agent's


def _fields(given: dict) -> dict:
    """A body's VERSIONED fields as columns: `scopes` becomes the can_* columns (can_read … can_reading), and
    `builtin_tools` a sorted JSON list, so the same set in another order isn't a change, and `grants`, `vault_grants`,
    `github_grants` and `skills` JSON (put in order when they're checked)."""
    if "scopes" in given:
        given |= _columns(given.pop("scopes"))
    if "builtin_tools" in given:
        given["builtin_tools_json"] = json.dumps(sorted(set(given.pop("builtin_tools"))))
    if "grants" in given:
        given["grants_json"] = json.dumps(given.pop("grants"))
    if "vault_grants" in given:
        given["vault_grants_json"] = json.dumps(given.pop("vault_grants"))
    if "github_grants" in given:
        given["github_grants_json"] = json.dumps(given.pop("github_grants"))
    if "skills" in given:
        given["skills_json"] = json.dumps(given.pop("skills"))
    for switch in ("keep_transcripts", "keep_memories"):
        if switch in given:
            given[switch] = int(given[switch])
    return given


class ChiefOfStaff(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: int | None  # null: none


def _chief_id(conn: sqlite3.Connection) -> int | None:
    return None if (chief := chief_of_staff(conn)) is None else chief["id"]


@owner_router.get("/agents")
def get_agents(request: Request, conn: Conn) -> dict:
    """Every agent, your chief of staff, `not_built`: for each agent whose runtime the agent runner doesn't have,
    by its id, why its runs are refused, with the command that adds the runtime (Settings → Agents shows it), and
    `runtimes`: the ones the runner has, sorted, or null when loam doesn't know (the agent page offers Codex only when
    it's there)."""
    rows, built = list_agents(conn), request.app.state.settings.runner_runtimes
    refused = {str(r["id"]): why for r in rows if (why := not_built(r["runtime"], built))}
    return {"agents": [to_json(r) for r in rows], "chief_of_staff_id": _chief_id(conn), "not_built": refused,
            "runtimes": None if built is None else sorted(built)}


@owner_router.put("/agents/chief-of-staff")
def put_chief_of_staff(conn: Conn, body: ChiefOfStaff) -> dict:
    """Pick your chief of staff, or none (null): the souls' CHIEF_OF_STAFF names it from each run's start."""
    with db.write(conn):
        if body.agent_id is not None:
            get(conn, body.agent_id)  # a live agent, or 404
        conn.execute("UPDATE owner SET chief_of_staff_id = ? WHERE id = 1", (body.agent_id,))
    return {"chief_of_staff_id": _chief_id(conn)}


def _gated(conn: sqlite3.Connection, request: Request, code: str, agent_id: int | None, moves: Callable[[], bool], change: Callable[[], sqlite3.Row]) -> sqlite3.Row:
    """`change`, behind ADR 0061's gate when `moves` says it changes a clearance (ADR 0066): a fresh code, asked before
    the write, `moves` worked out again in it, which claims the code's step, makes the change and audits it in
    destination_log, under loam's own id (levels.OWN_ID) as `agents.<id>.clearance`, by the agent's name."""
    from loam import auth, secrets  # loam.auth imports this module

    step = auth.code_if_needed(conn, request, code, moves(), "A change of an agent's clearance", levels.CODE_NEEDED)
    ip, session = auth.client_ip(request), request.state.session["id_hash"][:16]
    with db.write(conn):
        moved = moves()
        auth.claim_if_needed(conn, step, moved, levels.CODE_NEEDED)
        row = change()
        if moved:
            secrets.audit_destination(conn, levels.OWN_ID, row["name"], "changed" if agent_id else "created", [f"agents.{row['id']}.clearance"], ip, session)
    if moved:
        secrets.log_destination(levels.OWN_ID, row["name"], "changed" if agent_id else "created", [f"agents.{row['id']}.clearance"], ip)
    return row


@owner_router.post("/agents", status_code=201)
def post_agent(request: Request, conn: Conn, body: AgentCreate) -> dict:
    """A new agent; at any clearance but `levels.NEW_AGENT` it takes a fresh code (ADR 0066)."""
    return to_json(_gated(conn, request, body.code, None, lambda: body.clearance != levels.NEW_AGENT,
                          lambda: create(conn, _fields(body.model_dump(exclude={"code"})))))


@owner_router.get("/agents/{agent_id}")
def get_agent(conn: Conn, agent_id: int) -> dict:
    """The agent."""
    return to_json(get(conn, agent_id))


@owner_router.patch("/agents/{agent_id}")
def patch_agent(request: Request, conn: Conn, agent_id: int, body: AgentPatch) -> dict:
    """A change; one of its clearance takes a fresh code, either way (ADR 0066)."""
    changes = _fields(body.model_dump(exclude_unset=True, exclude_none=True, exclude={"state", "code"}))
    row = _gated(conn, request, body.code, agent_id, lambda: changes.get("clearance", get(conn, agent_id)["clearance"]) != get(conn, agent_id)["clearance"],
                 lambda: update(conn, agent_id, changes, body.state))
    if body.state:
        wake.chat(request)  # a chat turn of its waits for another reason now, or its run ended
    return to_json(row)


@owner_router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(request: Request, conn: Conn, agent_id: int) -> Response:
    delete(conn, agent_id)
    wake.chat(request)  # its run ended; its waiting turns say so
    return Response(status_code=204)


@owner_router.get("/agents/{agent_id}/versions")
def get_versions(conn: Conn, agent_id: int) -> dict:
    return {"versions": versions(conn, agent_id)}


@owner_router.post("/agents/{agent_id}/versions/{version}/restore")
def restore_version(request: Request, conn: Conn, agent_id: int, version: int, body: RestoreIn | None = None) -> dict:
    """The version again, as the newest; one whose clearance isn't the agent's takes a fresh code (ADR 0066)."""
    def moves() -> bool:
        old = conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = ?", (agent_id, version)).fetchone()
        now = get(conn, agent_id)["clearance"]
        return old is not None and json.loads(old["snapshot_json"]).get("clearance", now) != now

    return to_json(_gated(conn, request, body.code if body else "", agent_id, moves, lambda: restore(conn, agent_id, version)))
