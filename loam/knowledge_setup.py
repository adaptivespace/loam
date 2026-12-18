"""Add to knowledge's setup (ADR 0019 "A Reader document as a source", amendment 2026-12-10): what's in place for an
article you add to be filed, and one call that sets up what isn't. Yours alone: these routes are /ui/api only.

- **The status** (`status`) reads what a run would meet: the job that takes the Reader's articles and its vault;
  its agent there, not paused, with Reading and the vault grants its sources need (write on each vault it files
  in, read on each it reads); the vault's folder for the curator's notes (`lint_paths`), and nothing holding an article
  there (loam.ingest.holds, as a run judges it); a vault lint job on that vault whose agent's grant reads it; an open
  repeating task for each job; and a chief of staff picked, whom the curator's soul reports to (agents.CHIEF_OF_STAFF).
  A vault lint another agent runs there is left as it is: its task is that agent's business. Each thing missing is one
  item in plain words, and whether Set it up can fix it from what the setup asks (`fixable`). `available`: a run
  would take an article now; the vault lint and the chief of staff don't decide that.
- **A task counts for a job** when you made it (an agent's task never counts: it could pass for yours and keep the
  setup from making it), it's open (not deleted, its series not ended), repeats, is assigned to the job's agent, has
  the title the setup gives it and a line in its notes naming the job (FILING_*, LINT_*), and its ceiling, if it has
  one, lets its run read what the job reads (else every article is held: an item of its own). That's how the
  curator's soul finds its work, so a task it wouldn't recognise isn't counted. staff-engineer: loam doesn't link a
  task to a job; this reads the task's words, so a task you wrote yourself counts only if it says them, and loam can't
  tell whether a run then does what it says. A link from a task to its job (a column) is the upgrade.
- **The setup** (`setup`) makes, in one write, only what the status finds missing; what's there is kept, so a retry
  changes nothing. It changes an agent you have only when the body names it (`agent_id`): the job's agent with
  another named, or a change to it unnamed, is `409 setup_changed` with the status now (Settings may have changed the
  job since the page read it). It ends complete or changes nothing: what it couldn't fix is `409 setup_incomplete`,
  everything rolled back, as is a vault setting that would take the code (store.moves). The chief of staff alone is
  set only when the body names one: it's yours to pick, the curator files without one, and the answer's `missing`
  still says so. A clearance other than a new agent's, or a change of an existing one's, takes a fresh code
  (agents._gated). The article you added from is queued after the write (loam.ingest.put_knowledge), so its text
  isn't read under the write lock.
- **The defaults** loam ships (loam/defaults/curator): the curator's soul, which the screens offer a new curator, and its
  skill `curate-knowledge`. When the setup names that skill and none by that name is there, it's imported from the
  package through the skill import's checks (loam.skills.examine, save) inside the setup's one write, so a refusal
  leaves nothing made; one you have by that name is kept as it is, never replaced.
- **Make it intelligent** (#93, ADR 0019's amendment 2026-12-18): with `base_id`, the notes base kept in loam too. The
  status adds agents here and what they run on (`_runnable`), and the base's own pieces (`_base_status`): its notes as a
  source of the job, filed in it; its folder, lint and the curator's task for it; the index loam generates; AGENTS.md.
  The setup checks agents and their provider before the write (`_intelligent`), makes your assistant in the same write
  (agent_setup.assistant), a new curator on what the assistant runs on, the base's settings (`_configure`), and puts
  every note there now in the job's ledger as dealt with (ingest.dealt_before), and asks the curator where those notes
  go in the wiki (loam.notes_organise.ask, #94: nothing moves until you organise them). AGENTS.md is written after it,
  only when there's none (`_agents_md`): the status says it's missing until then, and pressing again finishes it.
"""

import io
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from importlib import resources
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from loam import agent_setup, agents, goals, inbox, ingest, levels, notes, notes_organise, reading, recurrence, skills, vault_lint
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db, get_today
from loam.integrations import core, store, vault

# The tasks the setup makes, as the curator's soul looks for them: its title, and a line of its notes naming the job.
FILING_TITLE, FILING_NOTES = "Curate today's notes", "Job: {job}"
LINT_TITLE, LINT_NOTES = "Lint the knowledge vaults", "Lint: vault {vault_id}"
JOB_NAME = "knowledge-intake"  # a new ingest job's name
FOLDER = "knowledge/"  # the curator's notes' folder (lint_paths) in a vault without one
CURATOR_SCOPES = {"assigned", "write", "reading"}  # a new curator's: its own tasks, its reports back, your Reader library
# Missing, and a run still takes an article: the vault lint, the chief of staff, a source vault whose notes alone wait.
ADVISORY = frozenset({"lint_job", "lint_task", "lint_ceiling", "chief_of_staff", "source_clearance"})
DEFAULTS = resources.files("loam") / "defaults" / "curator"  # the soul and the skill loam ships (the module's docstring)
SKILL = "curate-knowledge"  # the shipped skill's name, as the soul names it
# Make it intelligent (#93): the notes base's own pieces.
WHOLE = "**"  # its notes, all of them, are the job's source (loam.ingest._material leaves out what isn't yours)
INDEX = "index.md"  # the index loam generates, in the curator's folder
AGENTS_MD = "AGENTS.md"  # the note that says how the base is laid out (loam/defaults/curator/AGENTS.md), yours to change
NEXT_DAYS = 8  # how far ahead the next run is looked for: a weekly task's next one is within it

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Today = Annotated[date, Depends(get_today)]


def _item(key: str, text: str, fixable: bool = True, **more) -> dict:
    return {"item": key, "text": text, "fixable": fixable, **more}


def _source_clearance(conn: sqlite3.Connection, sources: list[dict], reader_vault_id: int | None, name: str, clearance: str,
                      new: bool = False) -> list[dict]:
    """Each source vault above the curator's clearance (`clearance`: agents.cleared, what a run reads up to), whose notes
    would wait (ingest.pending holds them, as a run would), with its id and the level it needs, so a screen can offer the
    raise. The vault your reading goes to isn't asked here: a hold there is `held`, articles and all. The other way out
    is leaving it out of a `new` job's sources; a job there keeps its sources, so that's Settings → Agents'."""
    out, seen = [], {reader_vault_id}
    for v in (s["vault_id"] for s in sources):
        if v in seen or (row := agents.vault(conn, v)) is None:
            continue
        seen.add(v)
        if levels.above(level := agents.vault_level_of(row), clearance):
            out.append(_item("source_clearance", f"Notes from {row['name']} are {level} and {name} is cleared to {clearance}, so they'd wait:"
                                                 f" raise its clearance to {level} (your code is asked), or "
                                                 + (f"leave {row['name']} out." if new else f"take {row['name']} out of the job's sources in Settings → Agents."),
                             vault_id=v, level=level))
    return out


def _job(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The job that takes the Reader's articles, whether or not its vault is still there."""
    return ingest._reader_job(conn, there=False)


def _live(conn: sqlite3.Connection, agent_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()


def _needed(sources: list[dict], vault_id: int | None) -> dict[int, str]:
    """The vault grants the job's agent needs: write on the vault your reading goes to and on each its notes are filed
    in, read on each it reads notes from. staff-engineer: a meeting filed by its own tags (ingest._target) may go to
    another vault; that one's grant isn't asked here, and its run's 404 says so."""
    need = {s["vault_id"]: "read" for s in sources}
    for v in [*([vault_id] if vault_id is not None else []), *(s["target_vault_id"] for s in sources)]:
        need[v] = "write"
    return need


def _grant(agent: sqlite3.Row, vault_id: int) -> str | None:
    """The agent's grant on the vault as given, whatever its clearance reads (a dormant one is a hold: ingest.holds)."""
    return next((g["level"] for g in agents.vault_grants(agent) if g["vault_id"] == vault_id), None)


def _widened(grants: list[dict], need: dict[int, str]) -> list[dict]:
    """The agent's vault grants with what the job needs added: never lowered, raised only to what's needed."""
    have = {g["vault_id"]: g["level"] for g in grants}
    for v, level in need.items():
        have[v] = max(have.get(v, level), level, key=agents.VAULT_LEVELS.index)
    return [{"vault_id": v, "level": level} for v, level in sorted(have.items())]


def ceilings(conn: sqlite3.Connection, agent_id: int, title: str, line: str, today: date) -> list[int | None]:
    """The ceilings (ranks, None for none) of the open repeating tasks you gave the agent with this title and this line
    in its notes (any segment of a series: each has its own title and notes)."""
    named = re.compile(rf"^\s*{re.escape(line)}\s*$", re.MULTILINE | re.IGNORECASE)
    return [r["ceiling"] for r in conn.execute(
        "SELECT title, notes_md, ceiling FROM goal WHERE assignee_id = ? AND created_by_id = ? AND recur_freq IS NOT NULL"
        " AND deleted_at IS NULL AND (recur_until IS NULL OR recur_until >= ?)", (agent_id, agents.OWNER_ID, today.isoformat()))
        if r["title"].strip() == title and named.search(r["notes_md"] or "")]


def _tasked(conn: sqlite3.Connection, agent_id: int, title: str, line: str, level: str, today: date) -> bool | None:
    """Whether you gave the agent such a task (`ceilings`) whose run may read `level` (no ceiling, or one at it or
    above): True; None when such tasks are there but each one's ceiling is below it; False when there's none."""
    found = ceilings(conn, agent_id, title, line, today)
    return True if any(c is None or c >= levels.rank(level) for c in found) else None if found else False


def _task_items(key: str, tasked: bool | None, name: str, title: str, level: str, missing: str) -> list[dict]:
    """The item for a job's task as `_tasked` found it: none when it's there, its ceiling when that holds it."""
    if tasked is None:
        return [_item("ceiling" if key == "filing_task" else "lint_ceiling",
                      f"{name}'s task “{title}” has a ceiling below {level}, so its runs can't read what it's for: raise or"
                      " remove the ceiling on the task (it takes the 6-digit code).", False)]
    return [] if tasked else [_item(key, missing)]


def status(conn: sqlite3.Connection, today: date, base_id: int | None = None, request: Request | None = None) -> dict:
    """What's in place for Add to knowledge to be filed, and what's missing (the module's docstring); with `base_id`, for
    the notes base kept in loam to be intelligent too (`_base_status`), which takes the `request` (loam's settings)."""
    out = {"agents_exist": conn.execute("SELECT 1 FROM agent WHERE deleted_at IS NULL LIMIT 1").fetchone() is not None,
           "job": None, "agent": None, "vault": None, "lint_job": None}
    missing: list[dict] = []
    base = _local(conn, base_id) if base_id is not None else None
    if base is not None:
        missing += _runnable(conn, request)
    job, agent, found = _job(conn), None, None
    if job is None:
        missing.append(_item("job", "Nothing is set up yet to file your Reader articles."))
    else:
        out["job"] = ingest.job_json(job)
        found = agents.vault(conn, job["reader_vault_id"])
        agent = _live(conn, job["agent_id"])
        if found is None:
            missing.append(_item("vault", f"The vault your reading was filed in is gone: choose another for the job {job['name']}."))
        else:
            out["vault"] = {"id": found["id"], "name": found["name"], "lint_paths": json.loads(found["config_json"]).get("lint_paths", [])}
        if agent is None:
            missing.append(_item("agent", "The agent that filed your reading was deleted: choose your curator."))
        else:
            out["agent"] = {"id": agent["id"], "name": agent["name"]}
            missing += _agent_missing(conn, job, agent, found, today, base)
        if found is not None:
            lint, _ = _linter(conn, found["id"])
            out["lint_job"] = vault_lint.job_json(lint) if lint is not None else None
            missing += _lint_missing(conn, found, agent, today)
    if base is not None:
        out["base"], more = _base_status(conn, base, job, agent, found, today)
        missing += more
        out["reading_to"] = {"id": found["id"], "name": found["name"]} if found is not None else None  # where your articles go now
        out["runs"] = _runs(conn, agent, request) if agent is not None else None
    if agents.chief_of_staff(conn) is None:
        missing.append(_item("chief_of_staff", "No chief of staff is picked, so the curator's reports reach no one."))
    out["missing"] = missing
    out["complete"] = not missing
    out["available"] = job is not None and all(i["item"] in ADVISORY for i in missing)
    return out


def _agent_missing(conn: sqlite3.Connection, job: sqlite3.Row, agent: sqlite3.Row, found: sqlite3.Row | None, today: date,
                   base: sqlite3.Row | None = None) -> list[dict]:
    """What the job's live agent lacks for a run to take an article (`found`: the job's Reader vault, None when gone;
    `base`: the notes base made intelligent, whose notes the filing reads too, so its task's ceiling must let it)."""
    name, missing = agent["name"], []
    if agent["state"] == "paused":
        missing.append(_item("paused", f"{name} is paused, so it never runs: resume it in Settings → Agents.", False))
    if "reading" not in agents.scopes(agent):
        missing.append(_item("reading", f"{name} can't read your Reader library."))
    for v, want in _needed(json.loads(job["sources_json"]), found["id"] if found else None).items():
        row = agents.vault(conn, v)
        if row is None:
            missing.append(_item("source_gone", f"A vault the job {job['name']} reads notes from is gone: change its sources in Settings → Agents.", False))
        elif not row["enabled"]:
            missing.append(_item("vault_off", f"{row['name']} is switched off, so {name} can't reach it: switch it on in Settings → Sources.", False))
        elif want == "write" and agents.vault_ceiling(row) == "read":
            missing.append(_item("read_only", f"loam only reads {row['name']}, so nothing can be filed in it: let loam write to it in Settings → Sources.", False))
        elif (have := _grant(agent, v)) is None or agents.VAULT_LEVELS.index(have) < agents.VAULT_LEVELS.index(want):
            missing.append(_item("grant", f"{name} can't {'write in' if want == 'write' else 'read'} {row['name']}."))
    missing += _source_clearance(conn, json.loads(job["sources_json"]), found["id"] if found else None, name, agents.cleared(conn, agent))
    if found is not None:
        config = json.loads(found["config_json"])
        hold = ingest.holds(conn, agent)(ingest.READING, levels.own(conn)["reading"], found["id"])
        if not config.get("lint_paths"):
            missing.append(_item("lint_paths", f"{found['name']} has no folder for the curator's notes, so nothing is filed in it."))
        elif hold is not None and hold.why == ingest.LINT_PATHS:  # each one hidden from agents
            missing.append(_item("lint_paths", f"Agents can't see {found['name']}'s folder for the curator's notes: change it in Settings → Sources.", False))
        if hold is not None and hold.why != ingest.LINT_PATHS:  # a level, or a clearance: only the clearance is the setup's
            missing.append(_item("held", hold.reason(name), hold.why == ingest.CLEARANCE))
    # What a filing run reads: your reading library, and the vault's notes it's handed as link candidates.
    level = max([levels.own(conn)["reading"], *(agents.vault_level_of(v) for v in (found, base) if v is not None)], key=levels.rank)
    return missing + _task_items("filing_task", _tasked(conn, agent["id"], FILING_TITLE, FILING_NOTES.format(job=job["name"]), level, today),
                                 name, FILING_TITLE, level, f"No repeating task asks {name} to file your reading, so it never runs.")


def _linter(conn: sqlite3.Connection, vault_id: int) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    """The vault's lint job, and its agent while it's live and its grant reads the vault (else None: the setup gives
    the job to the curator)."""
    job = conn.execute("SELECT * FROM lint_job WHERE vault_id = ?", (vault_id,)).fetchone()
    agent = _live(conn, job["agent_id"]) if job is not None else None
    return job, agent if agent is not None and agents.vault_level(conn, agent["id"], vault_id) is not None else None


def _lint_missing(conn: sqlite3.Connection, found: sqlite3.Row, curator: sqlite3.Row | None, today: date) -> list[dict]:
    """The vault lint of the Reader's vault: a job whose agent's grant reads it, and the curator's open repeating task
    for it. One another agent runs is left as it is (your decision): its task isn't asked here. Without a working one,
    the setup gives it to the curator, so its task is asked of the curator."""
    job, agent = _linter(conn, found["id"])
    if agent is not None and (curator is None or agent["id"] != curator["id"]):
        return []
    level, name = agents.vault_level_of(found), curator["name"] if curator is not None else "the curator"
    tasked = _tasked(conn, curator["id"], LINT_TITLE, LINT_NOTES.format(vault_id=found["id"]), level, today) if curator is not None else False
    why = "has no vault lint" if job is None else "has a vault lint whose agent was deleted, or can't read it"
    return ([] if agent is not None else [_item("lint_job", f"Nothing checks {found['name']}'s notes: it {why}.")]) \
        + _task_items("lint_task", tasked, name, LINT_TITLE, level, f"No repeating task asks {name} to run {found['name']}'s vault lint.")


# --- Make it intelligent: the notes base kept in loam (#93) ----------------------------------------------------------


def _local(conn: sqlite3.Connection, base_id: int) -> sqlite3.Row:
    """The notes base kept in loam the setup is for: there (else `404`), and kept in loam (a git vault keeps Settings'
    way). Switched off is asked by the setup (agent_setup._base: `409 notes_off`), and said by the status."""
    row = agents.vault(conn, base_id)
    if row is None:
        raise NotFound("No such notes")
    if not json.loads(row["config_json"]).get("local"):
        raise Invalid("Make it intelligent is for the notes kept in loam: set a git vault up in Settings → Agents")
    return row


def _runnable(conn: sqlite3.Connection, request: Request) -> list[dict]:
    """Agents on this computer, and something they run on (agent_setup `here`, `subscribed`: no network call, as this is
    read at every article): the steps before Make it intelligent's summary, so neither is the setup's to fix."""
    if not agent_setup.here(conn, request.app.state.settings):
        return [_item("runner", "Agents aren't running on this computer yet.", False)]
    if not agent_setup.subscribed(conn, request.app.state.integrations.secrets):
        return [_item("provider", "Nothing your agents could run on is connected yet.", False)]
    return []


def _index_path(config: dict, folder: str = FOLDER) -> str:
    """Where loam keeps the base's index: the one it generates already, else in the curator's folder."""
    return (config.get("generated_index_paths") or [f"{(config.get('lint_paths') or [folder])[0].rstrip('/')}/{INDEX}"])[0]


def _at(index: dict[str, dict], path: str) -> str | None:
    """The note at this path, in any case and Unicode form, as the base spells it; None when there's none."""
    key = vault.nfc(path).casefold()
    return next((p for p in index if vault.nfc(p).casefold() == key), None)


def _base_status(conn: sqlite3.Connection, base: sqlite3.Row, job: sqlite3.Row | None, agent: sqlite3.Row | None,
                 found: sqlite3.Row | None, today: date) -> tuple[dict, list[dict]]:
    """What the base lacks to be intelligent, beyond the job's own (`found`: where your articles go, None without a job):
    the job filing its notes in it, its folder for the curator's notes, its lint and the curator's task for it (asked
    already when it's where your articles go), the index loam generates, and AGENTS.md."""
    name, config, missing = base["name"], json.loads(base["config_json"]), []
    if not base["enabled"]:
        missing.append(_item("notes_off", f"{name} is switched off, so no agent can read it: switch it on in Settings → Sources.", False))
    if job is not None:
        source = next((s for s in json.loads(job["sources_json"]) if s["vault_id"] == base["id"]), None)
        if source is None:
            missing.append(_item("base_source", f"The curator doesn't file the notes you write in {name} yet."))
        elif source["target_vault_id"] != base["id"]:
            missing.append(_item("base_source", f"The job {job['name']} files {name}'s notes in another vault: change its sources in Settings → Agents.", False))
    if found is None or found["id"] != base["id"]:
        if not config.get("lint_paths"):
            missing.append(_item("lint_paths", f"{name} has no folder for the curator's notes, so nothing is filed in it.", vault_id=base["id"]))
        missing += _lint_missing(conn, base, agent, today)
    index = notes.index(conn, notes.access_for(conn, agents.OWNER_ID, base["id"])) if base["enabled"] else {}
    path = _index_path(config)
    if not config.get("generated_index_paths"):
        taken = _at(index, path)
        missing.append(_item("index", f"You have a note at {taken}, where loam would keep the index of your knowledge base: rename or move it.", False)
                       if taken else _item("index", f"{name} has no index of its knowledge base yet."))
    agents_md = _at(index, AGENTS_MD) is not None
    if not agents_md and base["enabled"]:
        missing.append(_item("agents_md", f"{name} has no {AGENTS_MD} yet, the note that says how your knowledge base is laid out."))
    return {"id": base["id"], "name": name, "folder": (config.get("lint_paths") or [FOLDER])[0], "index": path, "agents_md": agents_md}, missing


def _runs(conn: sqlite3.Connection, agent: sqlite3.Row, request: Request) -> dict:
    """When the curator last ran (any run but a chat) and when its next filing or check is due: the soonest coming
    occurrence of the tasks you gave it (`_tasked`'s), within NEXT_DAYS. Both UTC timestamps, or None."""
    tz = ZoneInfo(request.app.state.settings.timezone)
    now = datetime.now(tz)
    last = conn.execute("SELECT max(started_at) FROM agent_run WHERE agent_id = ? AND trigger != 'chat'", (agent["id"],)).fetchone()[0]
    roots = {recurrence.root_of(r) for r in conn.execute(
        "SELECT id, series_root_id FROM goal WHERE assignee_id = ? AND created_by_id = ? AND recur_freq IS NOT NULL AND deleted_at IS NULL"
        " AND title IN (?, ?)", (agent["id"], agents.OWNER_ID, FILING_TITLE, LINT_TITLE))}
    lo, hi, stamp = now.date(), now.date() + timedelta(days=NEXT_DAYS), inbox._iso(now)
    excs = recurrence.exceptions(conn, roots, lo, hi)
    due = [at for root, segs in recurrence.segments(conn, roots).items() for seg, d in recurrence.generate(segs, lo, hi)
           if not (occ := recurrence.occurrence(seg, d, excs.get((root, d.isoformat()))))["_skipped"] and not occ["done_date"]
           and (at := inbox.due_at(conn, occ, tz)) and at > stamp]
    return {"last_at": last, "next_at": min(due, default=None)}


def _agents_md(conn: sqlite3.Connection, request: Request, base_id: int, config: dict) -> None:
    """AGENTS.md, as loam ships it (loam/defaults/curator/AGENTS.md), written as yours when the base has none: a create,
    so one there already, in any case, or made meanwhile, is never replaced. After the setup's write, never inside it."""
    acc = notes.access(conn, request, base_id, "write")
    if _at(notes.index(conn, acc), AGENTS_MD) is not None:
        return
    text = (DEFAULTS / AGENTS_MD).read_text(encoding="utf-8").replace("{{folder}}", (config.get("lint_paths") or [FOLDER])[0]) \
        .replace("{{index}}", _index_path(config))
    try:
        notes._land(request, conn, acc, core.WriteOp("create", fields={"path": AGENTS_MD, "body": text}), "create")
    except notes._Refusal as exc:
        if exc.code != "exists":  # made meanwhile: it's there, and stays as it is
            raise


# --- the setup -------------------------------------------------------------------------------------------------------


class NewCurator(BaseModel):
    """A new agent to be the curator: who it is. What it may do is the setup's (CURATOR_SCOPES, `_needed`)."""
    model_config = ConfigDict(extra="forbid")
    name: agents.Name
    description: agents.Description = ""
    soul_md: agents.Soul = ""
    runtime: agents.Runtime = "claude-code"
    model: agents.Model = ""


class SetupSource(BaseModel):
    """A vault whose notes the new job files too, into the vault your reading goes to."""
    model_config = ConfigDict(extra="forbid")
    vault_id: int
    patterns: Annotated[list[ingest.Pattern], Field(min_length=1, max_length=20)]


class SetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int | None = None  # where your reading is filed: needed when no job takes it, or its vault went
    folder: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] = FOLDER  # its lint_paths, when it has none
    sources: Annotated[list[SetupSource], Field(max_length=10)] = []  # a new job's vault notes: at least one then
    agent_id: int | None = None  # the curator: one you have (the job's own, to change it) …
    agent: NewCurator | None = None  # … or a new one
    clearance: levels.Level | None = None  # None: a new curator's is levels.NEW_AGENT, one you have keeps its own. Else `code`
    code: agents.Code = ""
    skills: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=64)]], Field(max_length=20)] = []  # by name, given to the curator
    chief_of_staff_id: int | None = None  # set when none is picked, as PUT /agents/chief-of-staff
    filing_at: goals.Time = "21:00"  # daily, in loam's timezone
    lint_day: Literal[recurrence.DAYS] = "sun"
    lint_at: goals.Time = "20:00"  # weekly on lint_day
    document_id: Annotated[str, StringConstraints(pattern=ingest.READER_ID)] | None = None  # queued once it's set up
    reason: Annotated[str, StringConstraints(max_length=ingest.REASON_MAX, strip_whitespace=True)] = ""
    # Make it intelligent (#93): the notes base kept in loam, whose notes the job files in it from now on, with its index,
    # its lint and AGENTS.md; your articles go there too when none went anywhere yet, or `move_reading`.
    base_id: int | None = None
    move_reading: bool = False
    assistant: agent_setup.AssistantIn | None = None  # your assistant, as POST /agent-setup/assistant makes it, in the same write


def _changed(conn: sqlite3.Connection, today: date) -> ApiError:
    """The job's agent isn't the one the body names: the page read the setup before it changed (Settings, another tab)."""
    return ApiError(409, "setup_changed", "Your knowledge setup changed meanwhile: look at it again before you set it up",
                    extra={"status": status(conn, today)})


def _curator(conn: sqlite3.Connection, body: SetupIn, today: date) -> sqlite3.Row | None:
    """The curator: the job's agent while it's live (`409 setup_changed` when the body names another), else the one
    the body names; None for a new one. A new one named as the job's agent is (names are unique, any case): the same
    setup sent again, whose first answer was lost."""
    job = _job(conn)
    if job is not None and (row := _live(conn, job["agent_id"])) is not None:
        if (body.agent is not None and body.agent.name.casefold() != row["name"].casefold()) or body.agent_id not in (None, row["id"]):
            raise _changed(conn, today)
        return row
    if body.agent_id is None:
        return None
    if (row := _live(conn, body.agent_id)) is None:
        raise Invalid("That agent was deleted, or never was: choose your curator")
    return row


def soul() -> str:
    """The curator's soul loam ships: what the screens offer a new curator."""
    return (DEFAULTS / "soul.md").read_text(encoding="utf-8")


def _shipped_skill(conn: sqlite3.Connection) -> int:
    """The skill loam ships, imported as any skill is (all the import's checks; a refusal is 422 skill_refused) as a new
    skill, base version 0, so it never replaces one: its id. Inside the setup's write, which rolls it back with the rest."""
    data = (DEFAULTS / SKILL / "SKILL.md").read_bytes()
    entries = [skills.Entry("SKILL.md", "file", len(data), lambda: io.BytesIO(data))]
    return skills.save(conn, skills.examine(entries, skills.free_space(conn)), 0)[0]["id"]


def _skill_ids(conn: sqlite3.Connection, names: list[str]) -> list[int]:
    out = []
    for name in names:
        if (row := skills._named(conn, name)) is not None:
            out.append(row["skill_id"])
        elif name == SKILL:
            out.append(_shipped_skill(conn))
        else:
            raise Invalid(f"No skill named {name}: import it in Settings → Skills first")
    return out


def _task(conn: sqlite3.Connection, agent_id: int, title: str, notes: str, at: str, recur: dict, now: datetime) -> None:
    """A repeating day task assigned to the agent at `at`, from today if that time is still to come, else from the
    next day (a weekly one from its next day), so it never starts a run the moment it's made. As POST /goals makes
    one: the goal, then its assignment (a pick-up that arrives at each occurrence's time)."""
    start = now.date() if now.strftime("%H:%M") < at else now.date() + timedelta(days=1)
    goal, _ = goals.create(conn, {"title": title, "notes_md": notes, "horizon": "day", "date": start, "start_time": at, "recur": recur,
                                  "assignee_id": agent_id}, agents.OWNER_ID, now.date())
    inbox.goal_written(conn, agents.OWNER_ID, 0, goal, {"title": title, "notes": notes}, agent_id, now.tzinfo)


def _intelligent(conn: sqlite3.Connection, request: Request, body: SetupIn) -> dict:
    """Make it intelligent's checks, before anything is written: the base kept in loam and switched on, the assistant's
    for it, agents here (`409 no_runner`) and what a new agent would run on (agent_setup._definition, the network: `409
    no_provider` when nothing works), which both the assistant and a new curator run on. Without them nothing is made."""
    _local(conn, body.base_id)
    agent_setup._base(conn, body.base_id)
    if body.vault_id not in (None, body.base_id) or body.sources:
        raise Invalid("Make it intelligent files your notes in the base, and your articles there or where they go now: send no vault_id or sources")
    if body.assistant is not None and body.assistant.vault_id != body.base_id:
        raise Invalid("Your assistant reads the notes you make intelligent: give it the same vault")
    if not agent_setup.here(conn, request.app.state.settings):
        raise ApiError(409, "no_runner", "Agents aren't running on this computer yet: start them first")
    return agent_setup._definition(conn, request)


def _configure(conn: sqlite3.Connection, row: sqlite3.Row, folder: str, base: bool) -> None:
    """A vault the curator files in: its folder for the curator's notes (`lint_paths`) when it has none; and in the base,
    its index, generated by loam from the notes there (`index_paths`, `generated_index_paths`) with a `summary:` asked of
    each (`summary_paths`), unless a note of yours is where it would go (the status says so, and the setup is refused).
    What's set is kept."""
    config = json.loads(row["config_json"])
    new = config | ({"lint_paths": [folder]} if not config.get("lint_paths") else {})
    if base and not config.get("generated_index_paths"):
        path = _index_path(new)
        if _at(notes.index(conn, notes.access_for(conn, agents.OWNER_ID, row["id"])), path) is None:
            new |= {"index_paths": [*config.get("index_paths", []), path], "generated_index_paths": [path],
                    "summary_paths": config.get("summary_paths") or new["lint_paths"][:1]}
    if new == config:
        return
    if store.moves(row, {"config": new}):  # a setting the code guards would change with it (a level it lacks): Settings' to make
        why = f"Set {row['name']}'s folder for the curator's notes in Settings → Sources: saving it there asks for the 6-digit code."
        raise ApiError(409, "setup_incomplete", why, extra={"missing": [_item("lint_paths", why, False)]})
    store.update_integration(conn, row["id"], {"config": new})


def setup(conn: sqlite3.Connection, request: Request, body: SetupIn) -> dict:
    """Make what's missing, in one write (the module's docstring). Answers the status after it."""
    if body.agent_id is not None and body.agent is not None:
        raise Invalid("Choose one curator: an agent you have (agent_id) or a new one (agent)")
    if body.base_id is None and (body.move_reading or body.assistant is not None):
        raise Invalid("move_reading and assistant are Make it intelligent's: send them with base_id")
    if body.document_id is not None:  # refused before anything is written
        reading.refuse_book(reading.document_row(conn, body.document_id), "Only an article goes to the curator: a book's highlights are its content")
    now = datetime.now(ZoneInfo(request.app.state.settings.timezone))
    plan = _intelligent(conn, request, body) if body.base_id is not None else None

    def moves() -> bool:
        curator = _curator(conn, body, now.date())
        if curator is None:
            return (body.clearance or levels.NEW_AGENT) != levels.NEW_AGENT
        if body.clearance not in (None, curator["clearance"]) and body.agent_id != curator["id"]:  # before the code is asked
            raise _changed(conn, now.date())
        return body.clearance not in (None, curator["clearance"])

    def change() -> sqlite3.Row:
        if body.assistant is not None:  # first: the curator reports to it
            agent_setup.assistant(conn, body.assistant, plan)
        job = _job(conn)
        there = job is not None and agents.vault(conn, job["reader_vault_id"]) is not None
        vault_id = body.base_id if body.base_id is not None and (not there or body.move_reading) else job["reader_vault_id"] if there else body.vault_id
        if vault_id is None:
            raise Invalid("Choose the vault your reading is filed in")
        if (found := agents.vault(conn, vault_id)) is None:
            raise Invalid(f"no vault {vault_id}")
        sources = json.loads(job["sources_json"]) if job is not None else [s.model_dump() | {"target_vault_id": vault_id} for s in body.sources]
        # The base's notes, all of them, filed in it; those there now are dealt with once the job is saved (`fresh`).
        if fresh := body.base_id is not None and not any(s["vault_id"] == body.base_id for s in sources):
            sources = [*sources, {"vault_id": body.base_id, "patterns": [WHOLE], "target_vault_id": body.base_id}]
        if not sources:
            raise Invalid("Choose the notes the curator files too: a job takes at least one vault's notes")
        need, skilled = _needed(sources, vault_id), _skill_ids(conn, body.skills)
        curator = _curator(conn, body, now.date())
        if curator is None and body.agent is None:
            raise Invalid("Choose your curator: a new agent, or one you have")
        # Never raised on its own: a source above the clearance the curator will have refuses it, before anything is
        # written, unless the body raises it (the code) or leaves that source out.
        clearance = body.clearance or (curator["clearance"] if curator is not None else levels.NEW_AGENT)
        if held := _source_clearance(conn, sources, vault_id, curator["name"] if curator is not None else body.agent.name, clearance, job is None):
            raise ApiError(409, "setup_incomplete", " ".join(i["text"] for i in held), extra={"missing": held})
        if curator is None:  # made intelligent: it runs on what your assistant runs on (agent_setup._definition), with its cap
            runs = {k: plan[k] for k in ("runtime", "provider", "model")} if plan is not None else {}
            made = agents.AgentCreate(**(body.agent.model_dump() | runs), scopes=CURATOR_SCOPES, vault_grants=_widened([], need), skills=skilled,
                                      clearance=body.clearance or levels.NEW_AGENT, max_cost_usd=agent_setup.ASSISTANT_COST if plan is not None else 0)
            curator = agents.create(conn, agents._fields(made.model_dump(exclude={"code"})))
        else:
            grants, held = _widened(agents.vault_grants(curator), need), set(agents.skills(curator))
            changes = ({"can_reading": 1} if not curator["can_reading"] else {}) \
                | ({"vault_grants_json": json.dumps(grants)} if grants != agents.vault_grants(curator) else {}) \
                | ({"skills_json": json.dumps(sorted(held | set(skilled)))} if set(skilled) - held else {}) \
                | ({"clearance": body.clearance} if body.clearance not in (None, curator["clearance"]) else {})
            if changes and body.agent_id != curator["id"]:  # an agent you have is changed only when you named it
                raise _changed(conn, now.date())
            if changes:
                curator = agents.update(conn, curator["id"], changes)
        # Where your articles go, and the base: each with its folder for the curator's notes, its lint and its task.
        tended = [found, *([] if body.base_id in (None, vault_id) else [agents.vault(conn, body.base_id)])]
        for row in tended:
            _configure(conn, row, body.folder, row["id"] == body.base_id)
        if job is None:
            job = ingest._save(conn, ingest.JobIn(name=JOB_NAME, agent_id=curator["id"], sources=sources, reader_vault_id=vault_id))
        elif (job["agent_id"], job["reader_vault_id"], json.loads(job["sources_json"])) != (curator["id"], vault_id, sources):
            job = ingest._save(conn, ingest.JobIn(name=job["name"], agent_id=curator["id"], sources=sources, cap=job["cap"], since=job["since"],
                                                  reader_vault_id=vault_id), job["id"])
        if fresh:  # and the curator is asked where they go in the wiki (#94): nothing moves until you say so
            ingest.dealt_before(conn, job["id"], curator["id"], body.base_id)
            notes_organise.ask(conn, body.base_id, now)
        today = now.date()
        reads = max(levels.own(conn)["reading"], *(agents.vault_level_of(v) for v in tended), key=levels.rank)
        if _tasked(conn, curator["id"], FILING_TITLE, line := FILING_NOTES.format(job=job["name"]), reads, today) is False:
            _task(conn, curator["id"], FILING_TITLE, line, body.filing_at, {"freq": "daily"}, now)
        for row in tended:
            lint, linter = _linter(conn, row["id"])
            if linter is None:
                lint = vault_lint._save(conn, vault_lint.JobIn(vault_id=row["id"], agent_id=curator["id"], **({"cap": lint["cap"]} if lint else {})),
                                        lint["id"] if lint else None)
            # Another agent's vault lint is left as it is (your decision): its task is that agent's business.
            at = agents.vault_level_of(row)
            if lint["agent_id"] == curator["id"] and _tasked(conn, curator["id"], LINT_TITLE, line := LINT_NOTES.format(vault_id=row["id"]), at, today) is False:
                _task(conn, curator["id"], LINT_TITLE, line, body.lint_at, {"freq": "weekly", "days": [body.lint_day]}, now)
        if body.chief_of_staff_id is not None and agents.chief_of_staff(conn) is None:
            agents.put_chief_of_staff(conn, agents.ChiefOfStaff(agent_id=body.chief_of_staff_id))
        # All or nothing: what's left is rolled back with the rest. The chief of staff is yours to pick; AGENTS.md comes
        # after this write; agents and their provider were asked before it (`_intelligent`).
        later = {"chief_of_staff", "agents_md", "runner", "provider"}
        if left := [i for i in status(conn, today, body.base_id, request)["missing"] if i["item"] not in later]:
            raise ApiError(409, "setup_incomplete", " ".join(i["text"] for i in left), extra={"missing": left})
        return curator

    before = _curator(conn, body, now.date())
    agents._gated(conn, request, body.code, before["id"] if before is not None else None, moves, change)
    if body.base_id is not None:
        _agents_md(conn, request, body.base_id, json.loads(agents.vault(conn, body.base_id)["config_json"]))
    out = status(conn, now.date(), body.base_id, request)
    if body.document_id is not None:
        out["knowledge"] = ingest.put_knowledge(conn, request, body.document_id, ingest.KnowledgeIn(reason=body.reason), now.date())
    return out


@owner_router.get("/reading/knowledge/setup")
def get_setup(conn: Conn, request: Request, today: Today, base_id: Annotated[int | None, Query()] = None) -> dict:
    """What's in place for Add to knowledge to be filed, and each thing missing in plain words (`status`); with
    `base_id`, for the notes base kept in loam to be intelligent too; and `soul`, the curator's soul loam ships, which
    the screens offer a new curator."""
    return status(conn, today, base_id, request) | {"soul": soul()}


@owner_router.post("/reading/knowledge/setup")
def post_setup(conn: Conn, request: Request, body: SetupIn) -> dict:
    """Set up what's missing in one write, or nothing (`setup`); then queue `document_id`, if given."""
    return setup(conn, request, body)
