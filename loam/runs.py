"""Runs: when an agent is due, a run with its short-lived run token, the run's bundle, its end, and the
run log. loam decides; the orchestrator (loam.orchestrator) starts runs with the orchestrator token
(loam.tokens):

1. GET /runs/due: the agents to start now.
2. POST /agents/{id}/runs: a run pinned to the agent's current version, and its run token, shown once. Only for
   an agent that is due (409 not_due otherwise), so a leaked orchestrator token can only start runs that were
   going to happen anyway.
3. The runner fetches GET /runs/{id}/bundle with the run token (loam.bundle) and runs the agent.
4. POST /runs/{id}/end, by the runner (run token) or the orchestrator: the run token stops working.

An agent is due when it's enabled, its runtime has a bundle template and is in the agent runner
(Settings.runner_runtimes: an agent on another stays out, so the orchestrator isn't refused its start every round, and
its inbox waits for the runtime), it has no active run and it's under its daily cap, and either Run now is pending or
its inbox (loam.inbox) has open items newer than its last run's start (a timed task from its time on: inbox.release
hands it out first, so a recurring task assigned to it starts a run at each of its occurrences). Nothing else wakes an
agent: its Schedule went, since a recurring task assigned to it does the same job, shows in the planner and can
be skipped or moved. A run is active while it's 'running' and unexpired, so a runner that dies without reporting blocks
its agent for RUN_TTL at most. Runs outlive their agent: a deleted agent's run log stays, under its tombstone's name.

The audit: a run's end reports the tools the runtime called, as the runner read them from its output, and
loam records each gateway send, hold and refusal (loam.gateway), and each remember and recall (loam.memory), with
the run it happened in. A transcript, the runtime's own JSON events, is stored only when the version the run is pinned
to keeps them (`keep_transcripts`, off by default: it holds whatever the agent read, private mail included), scrubbed
again here, and purged TRANSCRIPT_KEEP after the run, or at once when its agent is deleted. The tools are what the
runner says, so an agent allowed `bash` could garble its own; the gateway's and memory's records are loam's.

A chat turn (loam.chat) makes its agent due too: a run with the trigger 'chat' takes the oldest waiting turn,
first among the reasons, since you're waiting for it. A chat run stands apart from the others: it has its own daily cap
(`max_chats_per_day`), it doesn't use up Run now or the inbox (the runs the inbox looks back to skip it), its bundle has
the conversation instead of tasks, with the files of your messages in it, and its reply is the turn's, not a memory.

The daily cap (`max_runs_per_day`) counts every run started since midnight in the server's timezone, whatever
started it, but chat runs. A run records its inbox cursor (the agent's highest item id when it started), which is where "new"
starts for the next run, and its chain depth: the deepest of the new items it started with, which its writes pass
on (agents.may_notify). A run has a level (agent_run.level, ADR 0066), from its start to its end: what its bundle hands it (USER.md at your
profile's read level, a chat's conversation, its tasks' goal text), raised by everything it reads since (agents.taint,
loam.tokens' READS table: a vault, an account, a repository, a calendar, your goals, contacts or library, a marked
item, a memory). It writes and sends only to destinations at that level or above, never lowered until it ends. A run
of an agent cleared for your profile gets the newest USER.md.

Skills (ADR 0022): a run gets the latest version of each skill its agent is assigned, resolved once at its start
and recorded on it (agent_run.skills_json), chat runs too. Its bundle names their files, and only its own run token
fetches them, by sha256, and only those (GET /runs/{id}/skills/{sha256}). Which of them it used is in its tools, as the
runner reads them from the runtime's output: `Skill(<name>)` (Claude Code) or `skill(<name>)` (OpenCode).
"""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, time, timedelta
from time import monotonic
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from loam import agents, attachments, auth, bundle, chat, comments, db, desk, goals, inbox, levels, memory, passage, periods, providers, secrets, skills, targets, tokens, user_md, wake
from loam.config import Settings
from loam.errors import NotFound
from loam.http import LOG_PAGE, ApiError, get_db

RUN_TTL = timedelta(minutes=30)
RUN_PAGE_MAX = 200  # runs in one page of the run log at most; LOG_PAGE unless asked
MAX_TASKS = 50  # goals handed to one run, newest first
SUMMARY_MAX = 2000  # characters of a run's summary (runner/entrypoint.mjs SUMMARY_MAX)
TRANSCRIPT_MAX = 2_000_000  # characters of one run's transcript; the runner cuts it there (runner/entrypoint.mjs)
WAIT_MAX = 25  # seconds a long poll of GET /runs/due waits at most; a longer `wait` waits this long
TRANSCRIPT_KEEP = timedelta(days=30)  # as inbound messages are kept: a transcript can hold private mail


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def audit(conn: sqlite3.Connection, run_ids: list[int]) -> dict[int, dict]:
    """Per run: its gateway actions, counted ({"sent": 2, "held": 1, …}), its memory calls (loam.memory.audit), the
    notes it wrote (vault, path, what and the commit, oldest first), and whether a transcript is kept."""
    remembered = memory.audit(conn, run_ids)
    out = {i: {"gateway": {}, "memory": remembered[i], "notes": [], "transcript": False} for i in run_ids}
    marks = ",".join("?" * len(run_ids))
    for r in conn.execute(f"SELECT run_id, vault_id, path, action, commit_sha FROM note_log WHERE run_id IN ({marks}) ORDER BY id", run_ids):
        out[r[0]]["notes"].append({"vault_id": r[1], "path": r[2], "action": r[3], "commit": r[4]})
    for r in conn.execute(f"SELECT run_id, action, count(*) FROM gateway_log WHERE run_id IN ({marks}) GROUP BY run_id, action", run_ids):
        out[r[0]]["gateway"][r[1]] = r[2]
    for r in conn.execute(f"SELECT run_id FROM run_transcript WHERE run_id IN ({marks})", run_ids):
        out[r[0]]["transcript"] = True
    return out


def to_json(row: sqlite3.Row, names: dict[int, str], audited: dict | None = None) -> dict:
    """A run as the log shows it, with its agent's name today (agents.names: "<name> (deleted)" once deleted), the
    skills it got ([{id, name, version, version_id}]), the tools it called, its gateway actions and whether its transcript
    is kept (`audited`, from `audit`). A run still 'running' past its expiry shows as 'expired'."""
    expired = row["status"] == "running" and row["expires_at"] <= _iso(_now())
    audited = audited or {"gateway": {}, "memory": {}, "notes": [], "transcript": False}
    return {"id": row["id"], "agent_id": row["agent_id"], "agent": names[row["agent_id"]], "version": row["version"], "trigger": row["trigger"],
            "status": "expired" if expired else row["status"], "started_at": row["started_at"], "expires_at": row["expires_at"],
            "ended_at": row["ended_at"], "exit_code": row["exit_code"], "cost_usd": row["cost_usd"],
            "skills": json.loads(row["skills_json"]),
            "tools": json.loads(row["tools_json"]) if row["tools_json"] else None, **audited,
            "summary": row["summary"]}  # last: scripts/runner-check.sh reads it from `loam runs` up to the closing brace


def _get(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM agent_run WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFound("No such run")
    return row


def _active(conn: sqlite3.Connection, agent_id: int, now: str) -> bool:
    return conn.execute("SELECT 1 FROM agent_run WHERE agent_id = ? AND status = 'running' AND expires_at > ?",
                        (agent_id, now)).fetchone() is not None


def runs_today(conn: sqlite3.Connection, agent_id: int, now: datetime, tz: ZoneInfo) -> int:
    """Runs started since midnight in the server's timezone, whatever started them but chat: what the daily cap counts."""
    midnight = datetime.combine(now.astimezone(tz).date(), time(), tz)
    return conn.execute("SELECT count(*) FROM agent_run WHERE agent_id = ? AND trigger != 'chat' AND started_at >= ?",
                        (agent_id, _iso(midnight.astimezone(UTC)))).fetchone()[0]


def _capped(conn: sqlite3.Connection, agent: sqlite3.Row, now: datetime, tz: ZoneInfo, trigger: str = "") -> ApiError | None:
    if trigger == "chat":
        return chat.capped(conn, agent, now, tz)
    n = runs_today(conn, agent["id"], now, tz)
    if n >= agent["max_runs_per_day"]:
        return ApiError(409, "daily_cap", f"{agent['name']} has had its {n} runs today, its cap; it's due again tomorrow")
    return None


def _inbox(conn: sqlite3.Connection, agent_id: int, since: int) -> sqlite3.Row:
    """(new, depth, cursor): how many open items are above `since`, the deepest of their chain depths, and the
    agent's highest item id."""
    return conn.execute(
        "SELECT count(*) FILTER (WHERE id > ? AND done_at IS NULL) AS new,"
        " coalesce(max(chain_depth) FILTER (WHERE id > ? AND done_at IS NULL), 0) AS depth, coalesce(max(id), 0) AS cursor, ? AS since"
        " FROM inbox_item WHERE agent_id = ?", (since, since, since, agent_id)).fetchone()


def _ceiling(conn: sqlite3.Connection, agent_id: int, since: int, cursor: int) -> int | None:
    """The ceiling (a rank) of a run that starts with the agent's new inbox items (`since`, `cursor`]: the lowest among
    their tasks' (goal.ceiling, a series' on every row), None when none has one. The lowest, so a task's
    ceiling holds whatever else its run is handed: a task without one that comes in the same run runs under it too."""
    found = conn.execute("SELECT goal_id FROM inbox_item WHERE agent_id = ? AND id > ? AND id <= ? AND done_at IS NULL AND goal_id IS NOT NULL",
                         (agent_id, since, cursor)).fetchall()
    threads = json.dumps(sorted({inbox.thread_of(r[0]) for r in found}))
    return conn.execute("SELECT min(ceiling) FROM goal WHERE id IN (SELECT value FROM json_each(?))", (threads,)).fetchone()[0]


def _passed_over(conn: sqlite3.Connection, agent: sqlite3.Row) -> int | None:
    """The lowest ceiling (a rank) among the agent's open tasks its last run passed over, None when it
    passed none: a task that isn't recurring, open, assigned to it and not waiting for its time (a pick-up), whose ceiling
    is below what that run read (`tasks` hands no such task). Each gets a run of its own: the agent is due for one
    (`_trigger`, as `inbox`), which reads up to it (`start`). A recurring task's next occurrence brings it its own run. A
    #private task under a ceiling below `private` is hidden from its own run too, so it gets none.

    staff-engineer: no loop. A run that reads up to a ceiling passes over only tasks below it, so each run that passes
    one over brings at most two more (three levels), within the daily cap; one left open comes again after each run that
    reads more, as an open task came with every run before ceilings."""
    last = conn.execute("SELECT id FROM agent_run WHERE agent_id = ? AND trigger != 'chat' ORDER BY id DESC LIMIT 1", (agent["id"],)).fetchone()
    if last is None:
        return None
    return conn.execute(
        "SELECT min(ceiling) FROM goal WHERE assignee_id = ? AND ceiling < ? AND recur_freq IS NULL AND done_date IS NULL AND deleted_at IS NULL"
        " AND NOT (private = 1 AND ceiling < ?) AND id NOT IN (SELECT goal_id FROM pickup WHERE agent_id = ?)",
        (agent["id"], levels.rank(agents.cleared(conn, agent, last["id"])), levels.rank("private"), agent["id"])).fetchone()[0]


def _trigger(conn: sqlite3.Connection, agent: sqlite3.Row, now: datetime, tz: ZoneInfo) -> tuple[str | None, sqlite3.Row]:
    """Why the agent is due, 'chat' (a turn waits), 'manual' (Run now) or 'inbox' (new items, or a task its last run
    passed over: `_passed_over`), or None; and its inbox since its last run but chat runs."""
    last = conn.execute("SELECT inbox_cursor FROM agent_run WHERE agent_id = ? AND trigger != 'chat' ORDER BY id DESC LIMIT 1",
                        (agent["id"],)).fetchone()
    inbox = _inbox(conn, agent["id"], last["inbox_cursor"] if last else 0)
    if chat.waiting(conn, agent["id"]) and not chat.capped(conn, agent, now, tz):
        return "chat", inbox
    if agent["run_requested_at"]:
        return "manual", inbox
    return ("inbox" if inbox["new"] or _passed_over(conn, agent) is not None else None), inbox


def due(conn: sqlite3.Connection, tz: ZoneInfo, *, built: frozenset[str] | None) -> list[dict]:
    """The agents to start now; `built`: the runtimes the agent runner has (None: unknown, none left out)."""
    now = _now()
    inbox.release(conn, now, tz)  # timed tasks whose time has come are new items now
    out = []
    for agent in agents.list_agents(conn):
        if (agent["state"] != "enabled" or agent["runtime"] not in bundle.TEMPLATES or agents.not_built(agent["runtime"], built)
                or _active(conn, agent["id"], _iso(now))):
            continue
        trigger, _ = _trigger(conn, agent, now, tz)
        if trigger and not _capped(conn, agent, now, tz, trigger):
            out.append({"agent_id": agent["id"], "name": agent["name"], "trigger": trigger, "runtime": agent["runtime"],
                        "egress": providers.egress(agent)})
    return out


def start(conn: sqlite3.Connection, agent_id: int, tz: ZoneInfo, *, built: frozenset[str] | None) -> tuple[sqlite3.Row, str]:
    """A new run of the agent's current version, and its run token: returns (row, token). The token exists only
    in this return value. Only a due agent starts: a chat turn ('chat'), Run now ('manual') or new inbox items
    ('inbox'), and only under its daily cap (its chat cap for a chat turn). A chat run takes its turn,
    and is at least at its conversation's level from its start (ADR 0066); a change in place's run reads up to its note's
    vault's level (its ceiling, chat.ceiling). The latest version of each of its
    skills is recorded with it, and for an agent cleared for your profile the newest USER.md. Refused (409
    runtime_not_built) for an agent whose runtime the agent runner doesn't have (`built`)."""
    token, _ = tokens.mint(tokens.RUN_HEAD)
    now = _now()
    with db.write(conn):  # the active-run check and the insert can't interleave with another start
        inbox.release(conn, now, tz)  # as in due: the new items are this run's
        agent = agents.get(conn, agent_id)
        if agent["state"] != "enabled":
            raise ApiError(409, "agent_paused", f"{agent['name']} is paused")
        bundle.check_runtime(agent["runtime"], built)
        if _active(conn, agent_id, _iso(now)):
            raise ApiError(409, "run_active", f"{agent['name']} is already running")
        trigger, box = _trigger(conn, agent, now, tz)
        if trigger is None:
            raise ApiError(409, "not_due", f"{agent['name']} isn't due: no chat message waits, Run now isn't pending,"
                                           " and its inbox has nothing new")
        if capped := _capped(conn, agent, now, tz, trigger):
            raise capped
        given = skills.latest(conn, agents.skills(agent))  # the versions it gets, whatever is imported while it runs
        # a chat turn's: a change in place's note's vault (chat.ceiling, #87); else the lowest of its new tasks' and those
        # its last run passed over
        ceiling = chat.ceiling(conn, chat.next_turn(conn, agent_id)["conversation_id"]) if trigger == "chat" else min(
            (c for c in (_ceiling(conn, agent_id, box["since"], box["cursor"]), _passed_over(conn, agent)) if c is not None), default=None)
        profile = user_md.snapshot(conn, agent_id)  # USER.md as it is now, for an agent cleared for it (a change shows in its next run)
        if ceiling is not None and ceiling < levels.rank(levels.own(conn)["profile_read"]):
            profile = None  # above its ceiling: hidden, as everything above it is
        # Its level is what its bundle hands it (ADR 0066 section 4), raised at every read after: your profile, its chat
        # below, and its tasks' goal text when it fetches the bundle (loam.tokens' gate: agents.taint_reading).
        level, why = (levels.rank(levels.own(conn)["profile_read"]), "your profile") if user_md.handed(conn, profile) else (0, "")
        run_id = conn.execute(
            "INSERT INTO agent_run (agent_id, version, trigger, token_hash, started_at, expires_at, chain_depth, inbox_cursor, level, level_why,"
            " skills_json, user_md_id, ceiling) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (agent_id, agent["version"], trigger, tokens.sha256(token), _iso(now), _iso(now + RUN_TTL),
             0 if trigger == "chat" else box["depth"], box["cursor"], level, why or None, json.dumps(given), profile, ceiling),  # a chat turn is yours: depth 0
        ).lastrowid
        if trigger == "chat":
            level, why = chat.take(conn, agent_id, run_id)
            # A conversation above standard: at its level from its start. One above the run's ceiling (a change in place
            # whose vault was lowered since) isn't handed at all: its bundle fetch fails the turn (chat.refuse).
            if ceiling is None or level <= ceiling:
                agents.taint(conn, run_id, level, why)
        else:
            conn.execute("UPDATE agent SET run_requested_at = NULL WHERE id = ?", (agent_id,))
    return _get(conn, run_id), token


def end(conn: sqlite3.Connection, run_id: int, result: dict) -> sqlite3.Row:
    """Record how the run went, with the tools it called; its run token stops working. An expired run can still be
    ended (by the orchestrator). The runner scrubs its summary and transcript; loam scrubs them again of every secret
    value it handed out (the subscription token). The transcript is kept only when the run's pinned version keeps them. The summary
    is the run log's, never a memory: the episode the run handed over, if any, is settled for memory, written to
    Honcho later (loam.memory.end_episode): ending a run never waits for Honcho. A chat run's reply goes to its turn
    instead (loam.chat.ended), and it keeps no episode."""
    for text in ("summary", "reply", "transcript"):
        if result.get(text):
            result = result | {text: secrets.scrub(result[text])}
    now = _iso(_now())
    with db.write(conn):
        run = _get(conn, run_id)
        if run["status"] != "running":
            raise ApiError(409, "run_ended", "This run has already ended")
        if run["trigger"] == "chat":
            chat.ended(conn, run, result)
        else:  # its episode, if it handed one over, at the run's level: what it read (ADR 0066); the summary is no memory
            memory.end_episode(conn, run, now, run["level"])
        tools = json.dumps(result["tools"]) if result.get("tools") is not None else None
        summary = result.get("summary") or (result.get("reply", "")[:SUMMARY_MAX] if run["trigger"] == "chat" else "") or None
        conn.execute("UPDATE agent_run SET status = ?, exit_code = ?, cost_usd = ?, summary = ?, ended_at = ?, token_hash = NULL, tools_json = ?"
                     " WHERE id = ?", (result["status"], result.get("exit_code"), result.get("cost_usd"), summary, now, tools, run_id))
        targets.run_finished(conn, run_id, result["status"])  # your targets: its summary only where one ticked it
        pinned = conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = ?", (run["agent_id"], run["version"])).fetchone()
        if result.get("transcript") and pinned and json.loads(pinned[0]).get("keep_transcripts"):
            conn.execute("INSERT INTO run_transcript (run_id, content, created_at) VALUES (?, ?, ?)", (run_id, result["transcript"], now))
    return _get(conn, run_id)


def transcript(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM run_transcript WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFound("No transcript for this run: its agent doesn't keep them, or it was purged")
    return row


def purge(conn: sqlite3.Connection, now: datetime | None = None) -> None:
    """Transcripts TRANSCRIPT_KEEP after their run ended (the daily purge, loam.integrations.scheduler)."""
    with db.write(conn):
        conn.execute("DELETE FROM run_transcript WHERE run_id IN (SELECT id FROM agent_run WHERE coalesce(ended_at, expires_at) < ?)",
                     (_iso((now or _now()) - TRANSCRIPT_KEEP),))


def tasks(conn: sqlite3.Connection, run: sqlite3.Row, since: int, tz: ZoneInfo) -> list[dict]:
    """The run's tasks, newest first: the goals behind its new inbox items (newest by their newest item; an
    event's mention has none, and the agent reads the event through the API), then its
    other open assigned goals (by when they last changed), except those still waiting for their time: those
    arrive as inbox items when it comes. Goals deleted since are left out, and so is a goal assigned to it whose time is
    still to come or can't be read (inbox.due_at), however it got here: an agent never starts on its task before its
    time. A goal it was only mentioned on is no task of its own and comes when it's mentioned. Only for an agent that may read: the runner
    fetches the files with the run token, and a task is everything a read would show, so an agent with goals
    `assigned` gets only those in its reach (its own or mentioned on, goals.reach), as does one whose `read` is above its
    clearance (dormant, agents.live_scopes). A marked comment among them raises the run to its level
    (loam.comments.given); with all goals (`read`), tasks handed raise it to your goals' level (ADR 0066), your share at `standard` doesn't.
    Only the goals it sees (goals.visible: a `#private` one is hidden below `private`, its run's ceiling
    counting), a `#private` task raising it to `private`; and no task whose own ceiling is below what this run reads, which
    waits for a run of its own (its next occurrence's)."""
    agent = agents.get(conn, run["agent_id"])
    held = agents.live_scopes(conn, agent)
    if not ({"read", "assigned"} & held):
        return []
    scope = goals.visible(conn, run["agent_id"], held)  # your share, or all goals, less what's hidden from it
    reads = levels.rank(agents.cleared(conn, agent, run["id"]))
    at = {r["goal_id"]: r["at"] for r in conn.execute(
        "SELECT goal_id, max(created_at) AS at FROM inbox_item WHERE agent_id = ? AND id > ? AND id <= ? AND done_at IS NULL"
        " AND goal_id IS NOT NULL GROUP BY goal_id", (run["agent_id"], since, run["inbox_cursor"]))}
    waiting = {r[0] for r in conn.execute("SELECT goal_id FROM pickup WHERE agent_id = ?", (run["agent_id"],))}
    for g in goals.search(conn, None, True, [], periods.today(str(tz)), MAX_TASKS, run["agent_id"]):
        if inbox.thread_of(g["id"]) not in waiting:
            at.setdefault(g["id"], g["modified_at"])
    names, out, now = agents.names(conn), [], _iso(_now())
    for goal_id in sorted(at, key=lambda g: (at[g], g), reverse=True)[:MAX_TASKS]:
        try:
            goal = goals.readable(conn, scope, goal_id)
        except NotFound:
            continue
        if goal["assignee_id"] == run["agent_id"] and ((due := inbox.due_at(conn, goal, tz)) is None or due > now):
            continue
        if goal.get("ceiling") is not None and goal["ceiling"] < reads:  # its own run comes with its ceiling
            continue
        files = [dict(a) for a in conn.execute("SELECT * FROM attachment WHERE goal_id = ? ORDER BY created_at, id", (goal_id,))]
        out.append(bundle.task(goal, comments.given(conn, run["agent_id"], run["id"], comments.list_for(conn, goal_id)), files, names))
    if out and "read" in held and "assigned" not in held:  # all goals
        agents.taint(conn, run["id"], levels.rank(levels.own(conn)["goals"]), "all goals")
    if any(goals.is_private(conn, t["goal_id"]) for t in out):
        agents.taint(conn, run["id"], levels.rank("private"), "a #private goal")
    return out


def _skills(conn: sqlite3.Connection, run: sqlite3.Row) -> list[dict]:
    """The skills the run got, each with its files as that version holds them: what bundle.render hands the runner. A skill
    deleted since the run started has no files any more (a version always has its SKILL.md): it's left out, its allow
    rule with it, so the run goes ahead without it rather than failing on files loam no longer has."""
    given = [{"name": s["name"], "version": s["version"], "files": skills.files(conn, s["version_id"])} for s in json.loads(run["skills_json"])]
    return [s for s in given if s["files"]]


def render(conn: sqlite3.Connection, run_id: int, api_url: str, store: secrets.SecretStore, settings: Settings) -> dict:
    """The run's bundle, from the version it is pinned to, with the subscription token (from `store`, or the ChatGPT
    login loam holds), the skills and USER.md it got at its start and the run's tasks, or for a chat run its conversation (which
    makes its turn 'working'). A field that version predates gets its default, which for the built-in tools means none."""
    run = _get(conn, run_id)
    stored = conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = ?",
                          (run["agent_id"], run["version"])).fetchone()
    if stored is None:
        raise NotFound("No such run")
    definition = {"builtin_tools_json": "[]"} | json.loads(stored["snapshot_json"])
    definition["soul_md"] = agents.fill(conn, definition["soul_md"])  # your chief of staff as it is now (ADR 0039)
    definition["live_scopes"] = sorted(agents.live_scopes(conn, agents.get(conn, run["agent_id"])))  # the primer: what reads now
    profile = user_md.section(conn, run["user_md_id"], settings.user_md_chars)  # the version it got at its start
    if run["trigger"] == "chat":
        turn = chat.turn_of(conn, run_id)
        if turn is None:  # its conversation was deleted before the runner fetched this: the agent doesn't start
            raise ApiError(409, "conversation_deleted", "The conversation this run would answer was deleted")
        # The text first, then the check: a reply is done in the same write that marks its conversation, and the mark is
        # never taken back, so a check after the read sees every restricted reply the read did. The other way round, a
        # restricted run ending between the two would put its reply in a prompt judged clear. Its files are
        # content as the text is, read with it and judged by the same check.
        conversation, files = chat.context(conn, turn), chat.files(conn, turn)
        level, why = chat.level_handed(conn, turn["conversation_id"])
        if level:  # handed a conversation above standard, whatever the run was
            if chat.reads_up_to(conn, run["agent_id"], run_id) < level:  # or not at all, to an agent cleared below it
                chat.refuse(conn, run_id)
            agents.taint(conn, run_id, level, why)
        interview = desk.interview_prompt(conn, turn["conversation_id"])  # a Desk interview's instructions and draft
        if interview:  # its draft is the Desk's, beside your library (ADR 0066 section 4)
            agents.taint(conn, run_id, levels.rank(levels.own(conn)["reading"]), "your reading library")
        about = passage.prompt(conn, turn)  # the passage the chat is about, if this run's agent may read its note now
        # your date; a change in place is cited by nothing (#87): no source
        cited, cited_vault = (None, None) if chat.is_edit(conn, turn["conversation_id"]) else chat.source(
            conn, turn, periods.today(settings.timezone, datetime.fromisoformat(run["started_at"])))
        rendered = bundle.render(dict(run) | {"chat": conversation, "desk": interview, "passage": about, "source": cited, "source_vault": cited_vault,
                                  "files": chat.plain(conn, turn["conversation_id"])},
                                 definition, f"{api_url}{tokens.PREFIX}",
                                 bundle.Keys(store, conn, settings), skills=_skills(conn, run), user_md=profile, chat=bundle.chat_files(files, agents.names(conn), run["agent_id"]))
        chat.fetched(conn, run_id)
        return rendered
    since = inbox.run_since(conn, run["agent_id"], run_id)
    # only those it's handed (a count is a read too): none above its clearance, or its ceiling, nor a #private goal's below it
    cap = agents.handable(conn, run["agent_id"], run_id)
    new = sum(inbox.read_at(conn, run["agent_id"], r)[0] <= cap for r in conn.execute(
        "SELECT * FROM inbox_item WHERE agent_id = ? AND id > ? AND id <= ? AND done_at IS NULL", (run["agent_id"], since, run["inbox_cursor"])))
    return bundle.render(dict(run) | {"inbox_new": new, "inbox_since": since}, definition, f"{api_url}{tokens.PREFIX}",
                         bundle.Keys(store, conn, settings), tasks(conn, run, since, ZoneInfo(settings.timezone)), _skills(conn, run), profile)


def request_run(conn: sqlite3.Connection, agent_id: int, tz: ZoneInfo, *, built: frozenset[str] | None) -> sqlite3.Row:
    """Run now: the agent is due at once (the bell wakes the orchestrator's poll). Pressing it again before the run starts
    changes nothing. Refused once the agent has had its runs for today, and for an agent whose runtime the agent runner
    doesn't have (`built`), with the command that adds it."""
    with db.write(conn):
        agent = agents.get(conn, agent_id)
        if agent["state"] != "enabled":
            raise ApiError(409, "agent_paused", f"{agent['name']} is paused; resume it first")
        bundle.check_runtime(agent["runtime"], built)
        if capped := _capped(conn, agent, _now(), tz):
            raise capped
        conn.execute("UPDATE agent SET run_requested_at = coalesce(run_requested_at, ?) WHERE id = ?", (_iso(_now()), agent_id))
    return agents.get(conn, agent_id)


def list_runs(conn: sqlite3.Connection, agent_id: int, limit: int = LOG_PAGE, before: int | None = None) -> list[sqlite3.Row]:
    """The agent's runs, newest first, a deleted agent's included: the latest `limit`, or those older than run `before`."""
    if conn.execute("SELECT 1 FROM agent WHERE id = ?", (agent_id,)).fetchone() is None:
        raise NotFound("No such agent")  # 404 for an unknown agent, not an empty list
    older = "AND id < ?" if before is not None else ""
    return conn.execute(f"SELECT * FROM agent_run WHERE agent_id = ? {older} ORDER BY id DESC LIMIT ?",
                        (agent_id, *(() if before is None else (before,)), limit)).fetchall()


# --- HTTP ---------------------------------------------------------------------------------------------------


Conn = Annotated[sqlite3.Connection, Depends(get_db)]
api_router = APIRouter()  # mounted at tokens.PREFIX with tokens.require_run_access; the gate decides who gets in
owner_router = APIRouter()


def _tz(request: Request) -> ZoneInfo:
    return ZoneInfo(request.app.state.settings.timezone)


def _built(request: Request) -> frozenset[str] | None:
    """The runtimes the agent runner has (Settings.runner_runtimes); None: unknown."""
    return request.app.state.settings.runner_runtimes


class ToolCount(BaseModel):
    """A tool the runtime called, by its own name (`Read`, `mcp__loam__list_inbox`, `bash`, `loam_send`): how often,
    and how many of those failed or were refused."""
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    calls: Annotated[int, Field(ge=0)]
    errors: Annotated[int, Field(ge=0)] = 0


class RunEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "failed"]
    exit_code: int | None = None
    cost_usd: Annotated[float, Field(ge=0, le=100_000)] | None = None
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=SUMMARY_MAX)] | None = None
    reply: Annotated[str, StringConstraints(strip_whitespace=True, max_length=chat.REPLY_MAX)] | None = None  # a chat run's whole answer
    tools: Annotated[list[ToolCount], Field(max_length=200)] | None = None
    transcript: Annotated[str, StringConstraints(max_length=TRANSCRIPT_MAX + 200)] | None = None  # room for the runner's cut note


class RunProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    partial: Annotated[str, StringConstraints(max_length=chat.REPLY_MAX)] = ""  # what a chat run's agent has written so far


@api_router.get("/runs/due")
async def get_due(request: Request, wait: Annotated[int, Query(ge=0)] = 0) -> dict:
    """Orchestrator only: the agents to start now, with why (`chat`, `manual` or `inbox`), their runtime, and their
    `egress`, the one host their provider's runs reach, which picks the runner's network (loam.orchestrator). With `wait` (seconds, at most WAIT_MAX), a long poll: while
    nothing is due it waits, checking again whenever the bell rings (loam.wake), and answers what's due then, or
    nothing once the time is up. Async, so a waiting poll holds no worker thread; each check runs on one."""
    tz, path, bell, built = _tz(request), request.app.state.settings.db_path, request.app.state.bell, _built(request)

    def check() -> list[dict]:
        with closing(db.connect(path)) as conn:
            return due(conn, tz, built=built)
    deadline = monotonic() + min(wait, WAIT_MAX)
    while True:
        rings = bell.rings
        found = await run_in_threadpool(check)
        left = deadline - monotonic()
        if found or left <= 0:
            return {"due": found}
        await bell.wait(rings, left)


@api_router.post("/agents/{agent_id}/runs", status_code=201)
def post_run(request: Request, conn: Conn, agent_id: int) -> dict:
    """Orchestrator only: start a due agent's run (409 not_due otherwise). The run token is shown once; it acts as
    the agent until the run ends. Its `egress`, from the version it's pinned to, picks the runner's network, as in GET
    /runs/due: the network that run's credential works on."""
    row, token = start(conn, agent_id, _tz(request), built=_built(request))
    if row["trigger"] == "chat":
        wake.chat(request)  # its turn is starting
    pinned = conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = ?", (agent_id, row["version"])).fetchone()
    definition = json.loads(pinned[0])
    return {"run_id": row["id"], "run_token": token, "expires_at": row["expires_at"], "runtime": definition["runtime"],
            "egress": providers.egress(definition)}


@api_router.get("/runs/{run_id}/bundle")
def get_bundle(request: Request, conn: Conn, run_id: int) -> dict:
    """The run's own token only: what the runner needs to start the agent, its subscription token included. A chat run whose
    conversation its agent may not read is refused and ended (`409 conversation_restricted`): its turn fails, and the
    agent is free for the next one."""
    try:
        rendered = render(conn, run_id, auth.base_url(request), request.app.state.integrations.secrets, request.app.state.settings)
    except ApiError as refused:
        if refused.code == "conversation_restricted":  # committed already, so the bells can ring before the answer
            wake.chat(request)
            request.app.state.bell.ring()
        raise
    if rendered["trigger"] == "chat":
        wake.chat(request)  # its turn is working
    return rendered


@api_router.post("/runs/{run_id}/progress", status_code=204)
def post_progress(request: Request, conn: Conn, run_id: int, body: RunProgress) -> Response:
    """The run's own token only: what a chat run's agent has written so far, the whole text each time, or nothing,
    to ask whether the run goes on (loam.chat.progress). 409 `run_ended` once it has ended (Stop, Pause, delete, the
    orchestrator) or expired: the runner stops the agent. A token that no longer works answers 401, which it takes the same way."""
    if chat.progress(conn, run_id, body.partial):
        wake.chat(request)
    return Response(status_code=204)


@api_router.get("/runs/{run_id}/skills/{sha256}")
def get_skill_file(conn: Conn, run_id: int, sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]) -> Response:
    """The run's own token only (loam.tokens): one file of the skills it got, by its sha256, as bytes; 404 for a hash no
    version it got holds. The runner checks its size and hash before it writes it into the run's folder."""
    # staff-engineer: the whole file in one response, read into memory from SQLite, as loam.skills stores it (a blob up to
    # 1 GB); skills are text and small scripts. Streaming would need the blob API, for files that don't exist yet.
    run = _get(conn, run_id)
    return Response(skills.run_file(conn, [s["version_id"] for s in json.loads(run["skills_json"])], sha256),
                    media_type="application/octet-stream")


@api_router.get("/runs/{run_id}/files/{attachment_id}")
def get_chat_file(conn: Conn, run_id: int, attachment_id: str) -> FileResponse:
    """The run's own token only (loam.tokens): a file of its chat that its bundle handed it, while its turn is
    'working' (loam.chat.handed), as a goal's attachment is sent; 404 for any other. The runner checks its size and
    sha256 before it writes it into the run's folder."""
    return attachments.send(conn, chat.handed(conn, run_id, attachment_id))


@api_router.post("/runs/{run_id}/end")
def post_end(request: Request, conn: Conn, tasks: BackgroundTasks, run_id: int, body: RunEnd) -> dict:
    """The orchestrator, or the run's own token: how it went. The run token stops working. A chat turn that waited for
    this run (you wrote again while it answered) starts at once: the bell wakes the orchestrator's poll; so does the run
    that working through the notes you had asks for next (loam.notes_backlog.ended)."""
    row = end(conn, run_id, body.model_dump(exclude_none=True))
    if row["trigger"] == "chat":
        wake.chat(request)
    from loam import notes_backlog  # it reads this module: imported here, not at the top
    if notes_backlog.ended(conn, row, _tz(request)) or chat.waiting(conn, row["agent_id"]):  # the notes you had, at your pace: another run
        wake.later(request, tasks)
    return to_json(row, agents.names(conn), audit(conn, [run_id])[run_id])


@owner_router.post("/agents/{agent_id}/run-now")
def run_now(request: Request, conn: Conn, tasks: BackgroundTasks, agent_id: int) -> dict:
    row = request_run(conn, agent_id, _tz(request), built=_built(request))
    wake.later(request, tasks)
    return agents.to_json(row)


@owner_router.get("/agents/{agent_id}/runs")
def get_runs(request: Request, conn: Conn, agent_id: int, limit: Annotated[int, Query(ge=1, le=RUN_PAGE_MAX)] = LOG_PAGE,
             before: Annotated[int | None, Query(ge=1)] = None) -> dict:
    """The run log, newest first, also for a deleted agent (API only: a deleted agent has no page): `limit` runs, older
    than run `before` for the next page. `total`: all its runs; `today`: the runs the daily cap counts so far."""
    rows, names = list_runs(conn, agent_id, limit, before), agents.names(conn)
    audited = audit(conn, [r["id"] for r in rows])
    total = conn.execute("SELECT count(*) FROM agent_run WHERE agent_id = ?", (agent_id,)).fetchone()[0]
    return {"runs": [to_json(r, names, audited[r["id"]]) for r in rows], "total": total,
            "today": runs_today(conn, agent_id, _now(), _tz(request))}


@owner_router.get("/runs/{run_id}/transcript")
def get_transcript(conn: Conn, run_id: int) -> dict:
    """A run's transcript, for its agent's Runs tab: your session only, like everything about agents. 404 when none is kept."""
    row = transcript(conn, run_id)
    return {"run_id": row["run_id"], "content": row["content"], "created_at": row["created_at"]}
