"""The notes you had, at your pace (#95, ADR 0019's amendment 2026-12-18 "The notes you had, at your pace"): Make it
intelligent leaves the notes there before dealt with (loam.ingest.BEFORE); this is your choice to have the curator work
through them after all, and how fast. Yours alone: these routes are /ui/api only.

- **The backlog is the notes from before** (loam.ingest.pending's `Backlog`), counted without an agent, as the curator's
  job would be served them: #private, empty and too large ones stay out, and those a run reported are done. Nothing is
  stored per note: a note you edit is new, so it leaves the backlog by itself; one deleted is gone from both counts.
- **The pace** (`ingest_job.backlog_pace`): only new and changed notes (none: the backlog is empty, which is also Stop),
  all of them now (offered up to NOW_MAX), or 5, 10 or 20 a day. Above NOW_MAX, 10 a day is suggested. The ingest serves
  new notes and articles first, then notes from before in the places left, up to the day's pace (loam.ingest.inputs).
- **Now, and a pace above a run's cap,** ask for runs: a one-off filing task for the curator, as Make it intelligent's
  filing task reads ("Curate today's notes", its job named), which reaches it at once (`ask`); once a run ends well
  having reported a note from before, with notes from before still waiting and the day's pace not used up, another
  (`ended`), under the curator's daily run limit. A run that failed is said, with Try again; one that stops early reports
  nothing for the note it was on, so it comes again.
- **No old to-dos:** a note from before proposes no follow-ups and logs no contacts, whatever the curator reports
  (loam.ingest.from_before, at the report and at contact_moment).
"""

import math
import sqlite3
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from loam import agents, db, goals, inbox, ingest, knowledge_setup, notes_organise, runs
from loam.errors import NotFound
from loam.http import ApiError, get_db

# staff-engineer: provisional. "All of them now" is offered for up to this many notes, a number to be confirmed by
# timing 20 ordinary notes on a real install (ADR 0019's amendment); no duration is shown for it until then.
NOW_MAX = 20
PACES = (5, 10, 20)  # notes a day
SUGGESTED = 10  # above NOW_MAX

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def _job(conn: sqlite3.Connection, vault_id: int) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    """The job that files the base in itself (Make it intelligent's), and its live agent; None without one."""
    curator = notes_organise._curator(conn, vault_id)
    if curator is None:
        return None
    job = conn.execute("SELECT j.* FROM ingest_job j, json_each(j.sources_json) s WHERE j.agent_id = ? AND json_extract(s.value, '$.vault_id') = ?"
                       " AND json_extract(s.value, '$.target_vault_id') = ? ORDER BY j.id LIMIT 1", (curator["id"], vault_id, vault_id)).fetchone()
    return job, curator


def _run(conn: sqlite3.Connection, job: sqlite3.Row, agent: sqlite3.Row, tz: ZoneInfo) -> str | None:
    """Where the curator's runs stand for the backlog, read from them: paused, running, failed (its last run since you
    chose, but a chat, failed or expired), capped (its runs for today are had), asked (a run will start), or None."""
    now = runs._now()
    if agent["state"] != "enabled":
        return "paused"
    if runs._active(conn, agent["id"], runs._iso(now)):
        return "running"
    last = conn.execute("SELECT status, expires_at FROM agent_run WHERE agent_id = ? AND trigger != 'chat' AND started_at >= ? ORDER BY id DESC LIMIT 1",
                        (agent["id"], job["backlog_at"] or "")).fetchone()
    if last is not None and (last["status"] == "failed" or last["status"] == "running"):  # running and not active: expired
        return "failed"
    if runs._capped(conn, agent, now, tz):
        return "capped"
    return "asked" if runs._trigger(conn, agent, now, tz)[0] else None


def state(conn: sqlite3.Connection, vault_id: int, tz: ZoneInfo) -> dict:
    """The backlog as the Notes page shows it (the module's docstring): `available` while a curator files the base."""
    found = _job(conn, vault_id)
    if found is None:
        return {"available": False}
    job, agent = found
    b = ingest.pending(conn, agent, job)[2]
    pace = job["backlog_pace"]
    return {"available": True, "curator": agent["name"], "pace": None if pace is None else "now" if pace == 0 else pace, "chosen": job["backlog_at"] is not None,
            "notes": b.notes, "private": b.private, "empty": b.empty, "too_large": b.too_large, "done": b.done, "left": b.left,
            "now_max": NOW_MAX, "suggested": "now" if b.left <= NOW_MAX else SUGGESTED, "evenings": {str(p): math.ceil(b.left / p) for p in PACES},
            "run": _run(conn, job, agent, tz) if pace is not None and b.left else None}


def ask(conn: sqlite3.Connection, job: sqlite3.Row, agent: sqlite3.Row, now: datetime) -> None:
    """A run for the curator, in the caller's write: a one-off filing task naming the job, today, which reaches it at
    once; or, while one is still open, Run now, which hands it that task. It has the repeating filing task's ceiling
    (the lowest, if there are several), so working through now reads no more than the evening's run would."""
    title, line = knowledge_setup.FILING_TITLE, knowledge_setup.FILING_NOTES.format(job=job["name"])
    if conn.execute("SELECT 1 FROM goal WHERE assignee_id = ? AND created_by_id = ? AND title = ? AND notes_md = ? AND recur_freq IS NULL"
                    " AND done_date IS NULL AND deleted_at IS NULL", (agent["id"], agents.OWNER_ID, title, line)).fetchone():
        conn.execute("UPDATE agent SET run_requested_at = coalesce(run_requested_at, ?) WHERE id = ?", (runs._iso(runs._now()), agent["id"]))
        return
    goal, _ = goals.create(conn, {"title": title, "notes_md": line, "horizon": "day", "date": now.date(), "assignee_id": agent["id"]},
                           agents.OWNER_ID, now.date())
    ceiling = min((c for c in knowledge_setup.ceilings(conn, agent["id"], title, line, now.date()) if c is not None), default=None)
    conn.execute("UPDATE goal SET ceiling = ? WHERE id = ?", (ceiling, goal["id"]))
    inbox.goal_written(conn, agents.OWNER_ID, 0, goal, {"title": title, "notes": line}, agent["id"], now.tzinfo)


def _runnable(conn: sqlite3.Connection, agent: sqlite3.Row, tz: ZoneInfo) -> bool:
    return agent["state"] == "enabled" and runs._capped(conn, agent, runs._now(), tz) is None


def ended(conn: sqlite3.Connection, run: sqlite3.Row, tz: ZoneInfo) -> bool:
    """After a run ended: for each of its agent's jobs with a pace, another run when this one ended well having
    reported a note from before (so a run that files none never asks again), notes from before still wait, the day's
    pace isn't used up, and the agent is under its daily run limit. Whether it asked."""
    if run["trigger"] == "chat" or run["status"] != "ok":
        return False
    agent = conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (run["agent_id"],)).fetchone()
    if agent is None or not _runnable(conn, agent, tz):
        return False
    asked = False
    for job in conn.execute("SELECT * FROM ingest_job WHERE agent_id = ? AND backlog_pace IS NOT NULL", (agent["id"],)).fetchall():
        old = ingest.from_before(conn, [job["id"]])
        if not any(old(r[0], r[1]) for r in conn.execute("SELECT vault_id, sha FROM ingest WHERE job_id = ? AND run_id = ? AND document_id IS NULL",
                                                          (job["id"], run["id"]))):
            continue
        try:
            left = ingest.pending(conn, agent, job)[2].left
        except (ApiError, NotFound):  # a grant gone: its next run says so
            continue
        if left and ingest.allowance(conn, job, tz) > 0:
            with db.write(conn):
                ask(conn, job, agent, datetime.now(tz))
            asked = True
    return asked


# --- yours (/ui/api) ----------------------------------------------------------------------------------------------------


class PaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pace: Literal["new", "now", 5, 10, 20]  # only new and changed notes (Stop), all of them now, or that many a day


def _tz(request: Request) -> ZoneInfo:
    return ZoneInfo(request.app.state.settings.timezone)


@owner_router.get("/vaults/{vault_id}/backlog")
def get_backlog(conn: Conn, request: Request, vault_id: int) -> dict:
    """The notes you had: how many, those that stay out, done and left, the pace and how many evenings each would take,
    and where the curator's runs stand (`state`)."""
    notes_organise._local(conn, request, vault_id)
    return state(conn, vault_id, _tz(request))


@owner_router.put("/vaults/{vault_id}/backlog")
def put_backlog(conn: Conn, request: Request, vault_id: int, body: PaceIn) -> dict:
    """Choose the pace, change it, or Stop ("new"). "now" asks for a run at once (again: Try again), unless the curator
    is paused or has had its runs for today, which the answer says; `409 too_many` above NOW_MAX notes left. `409
    no_curator` while no curator files the base."""
    notes_organise._local(conn, request, vault_id, "write")
    tz = _tz(request)
    found = _job(conn, vault_id)
    if found is None:
        raise ApiError(409, "no_curator", "No curator files these notes yet: make them intelligent first")
    job, agent = found
    pace = None if body.pace == "new" else 0 if body.pace == "now" else body.pace
    left = ingest.pending(conn, agent, job)[2].left if pace == 0 else 0
    if left > NOW_MAX:
        raise ApiError(409, "too_many", f"All of them now is for up to {NOW_MAX} notes: you have {left} left, so choose a number each evening")
    with db.write(conn):
        conn.execute("UPDATE ingest_job SET backlog_pace = ?, backlog_at = ? WHERE id = ?", (pace, goals.now_iso(), job["id"]))
        if pace == 0 and left and _runnable(conn, agent, tz):
            ask(conn, job, agent, datetime.now(tz))
    return state(conn, vault_id, tz)
