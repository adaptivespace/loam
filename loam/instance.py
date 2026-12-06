"""What is set once per instance, in its database: the domain of the UIDs of the events loam creates, the
timezone Settings stores, and how far the owner got through the walkthrough after the account. And where
loam is reached, which Settings → Setup shows but can't change.

An event loam creates in a calendar gets the UID `<ULID>@<domain>`, and agents may change only events whose UID ends in
it. The domain is fixed at the first start and never changes after: a new one would orphan every event made
before it. An existing database keeps the domain its events already use, read from them (the public URL's host if it's
one of them, else the most common); a new one takes the host of LOAM_PUBLIC_URL, or `loam.local`.

The timezone (ADR 0059) is Settings → Appearance → Timezone's, stored here and held in the process (loam.config.StoredZone), so the
clock reads it with no restart. LOAM_TIMEZONE, when set, is the clock instead, and the zone can't be changed here.

The walkthrough is the web's: About you, then Done with a first goal. Each step is done or skipped
once the owner leaves it (`walkthrough_step`), and the web opens the walkthrough at the first step that's neither, after
any login on any device, so a reload or another device goes on where the owner stopped. What a step sets lives where it
always does (USER.md, the timezone, the goals): this keeps only the progress. Settings → Setup lists the same steps as
"Finish setting up loam": one skipped is left, and opens its screen again. A later walkthrough step joins STEPS before
first_goal, Done, which stays last; the migration that adds it gives an instance that has an owner already a row for
it, `skipped` to list it in Settings without opening the walkthrough, or `done` for neither.

The integrations (your calendar, then your mail, the Reader's mailbox, notes) are items of Settings' checklist only (ADR
0060): they come after Done, the walkthrough never opens them, and each is done while an integration of
its kinds works (CHECKLIST_ONLY), read at each answer and never stored. So an instance that has one already shows it done
with no migration, and one connected then removed is left again. Agents, the last item, are done once a
subscription is there and a chief of staff is picked, and `unavailable` (shown, never left) while the agent runner isn't
set up on this computer (loam.agent_setup). Backups, after them, are done while the last backup loam took worked,
and `unavailable` while no backup folder is mounted (loam.backups.state).

Where loam is reached, LOAM_PUBLIC_URL, and how it serves https, LOAM_HTTPS, stay the environment's: Caddy takes its
site and certificate from them as the container starts (loam.serve), and the scripts on the host check loam answers
there. A value stored here would part from both. Settings shows them, and says how they're changed.
"""

import re
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from typing import Annotated, Literal, get_args
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from loam import db
from loam.config import Settings, zone
from loam.http import ApiError, get_db
from loam.secrets import SecretStore

FALLBACK = "loam.local"
_LOAMS = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}@([A-Za-z0-9.-]+)$")  # caldav.new_uid's shape, and a create's own id


def settle(conn: sqlite3.Connection, public_url: str | None) -> str:
    """The UID domain, fixed now if it isn't yet. Runs after the migrations, at every start; only the first one writes."""
    with db.write(conn):
        if found := conn.execute("SELECT uid_domain FROM instance").fetchone():
            return found[0]
        used = Counter(m[1] for (uid,) in conn.execute("SELECT uid FROM event_writer UNION ALL SELECT remote_key FROM item WHERE remote_key LIKE '%@%'")
                       if (m := _LOAMS.match(uid)))
        host = urlsplit(public_url).hostname if public_url else None
        domain = (host if host in used or not used else used.most_common(1)[0][0]) or FALLBACK
        conn.execute("INSERT INTO instance (id, uid_domain) VALUES (1, ?)", (domain,))
        return domain


def uid_domain(conn: sqlite3.Connection) -> str:
    """What the UIDs of the events loam creates end in, after the @."""
    found = conn.execute("SELECT uid_domain FROM instance").fetchone()
    if found is None:
        raise RuntimeError("the instance isn't settled: loam.instance.settle runs after the migrations")
    return found[0]


def load_timezone(conn: sqlite3.Connection, settings: Settings) -> None:
    """The zone Settings stored (None for none) into the process's Settings, as a start does after `settle`. One this
    loam doesn't know (saved by a loam with newer zone data) stops the start, as such a LOAM_TIMEZONE does; while
    LOAM_TIMEZONE is set, it's the clock and the stored one isn't read, which is the way to start again."""
    name = conn.execute("SELECT timezone FROM instance").fetchone()[0]
    if name is not None and settings.env_timezone is None:
        try:
            zone(name)
        except ValueError:
            raise ValueError(f"The timezone saved in Settings, {name!r}, isn't one this loam knows; start it with LOAM_TIMEZONE "
                             "set to one like Europe/Berlin (scripts/timezone.sh)") from None
    settings.stored_timezone.name = name


owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class TimezoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def timezone_json(settings: Settings) -> dict:
    """Settings → Appearance → Timezone: the clock's zone, and whether the environment sets it (LOAM_TIMEZONE), which Settings can't change."""
    return {"timezone": settings.timezone, "from_environment": settings.env_timezone is not None}


@owner_router.get("/timezone")
def get_timezone(request: Request) -> dict:
    return timezone_json(request.app.state.settings)


@owner_router.put("/timezone")
def put_timezone(request: Request, conn: Conn, body: TimezoneIn) -> dict:
    """Store the zone and make it the clock's at once: the next "today", task time or nightly job reads it. A zone that
    isn't one is 422 in plain words; while LOAM_TIMEZONE sets the zone, 409 and nothing is stored."""
    settings = request.app.state.settings
    if settings.env_timezone is not None:
        raise ApiError(409, "set_by_environment", f"loam's timezone is {settings.env_timezone}, set by LOAM_TIMEZONE in "
                       "its environment, so it can't be changed here")
    try:
        name = zone(body.timezone)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from None
    with db.write(conn):
        conn.execute("UPDATE instance SET timezone = ? WHERE id = 1", (name,))
    load_timezone(conn, settings)  # read back after the commit, so the clock follows what the database holds
    return timezone_json(settings)


@owner_router.get("/address")
def get_address(request: Request) -> dict:
    """Settings → Setup: where loam is reached (LOAM_PUBLIC_URL, None when unset) and how it serves https (LOAM_HTTPS)."""
    settings = request.app.state.settings
    return {"public_url": settings.public_url, "https": settings.https}


# The walkthrough's steps, in order (migration 0108 marks them done on an older instance), then the checklist's own items.
# A name is never reused for another step: a step's row outlives the step, and a page open across an update leaves out
# names it doesn't know.
Step = Literal["about_you", "first_goal", "calendar", "mail", "reader_inbox", "notes", "agents", "backups"]
STEPS = get_args(Step)
# Settings' checklist only, never the walkthrough after a login: each done while an integration of these kinds is
# switched on and doesn't need attention (a refused password, a link that no longer works). Left once and not done: skipped.
CHECKLIST_ONLY: dict[str, tuple[str, ...]] = {"calendar": ("ics", "caldav"), "mail": ("imap-smtp",), "reader_inbox": ("reader-inbox",),
                                              "notes": ("vault",)}
# An item that is done only once this holds too; working until then, it's `waiting` for you. The Reader's mailbox: once you
# confirmed in the Reader's settings that its mails may be imported and deleted (the guard; the owner, 2026-11-27).
# staff-engineer: the row is the current mailbox's: changing the host, user or folder deletes it (reader_inbox._change),
# and a run makes it again, unconfirmed.
UNTIL = {"reader_inbox": "EXISTS (SELECT 1 FROM reader_inbox r WHERE r.integration_id = g.id AND r.confirmed_at IS NOT NULL)"}
# Agents are the checklist's only too, done by what's set up rather than an integration
# (loam.agent_setup.state), and `unavailable`, not left, while the agent runner isn't set up on this computer. So are
# backups: done by how loam's last backup went (loam.backups.state), `unavailable` with no folder to back up into.
CHECKLIST = (*CHECKLIST_ONLY, "agents", "backups")


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["done", "skipped"]


def _works(conn: sqlite3.Connection, kinds: tuple[str, ...], until: str = "") -> bool:
    return conn.execute(f"SELECT 1 FROM integration g WHERE kind IN ({','.join('?' * len(kinds))}) AND enabled = 1"
                        f" AND health <> 'needs_attention'{f' AND {until}' if until else ''} LIMIT 1", kinds).fetchone() is not None


def walkthrough_json(conn: sqlite3.Connection, store: SecretStore | None = None) -> dict:
    """Each step in order, with its state (done, skipped, or null while it's still to do; `waiting` for an item that
    works but waits for you, UNTIL; `unavailable` for agents while they aren't set up on this computer, which isn't
    left) and whether the walkthrough after a login shows it (`walkthrough`; false: Settings' checklist only). A first
    goal skipped is done once any goal exists (the owner's decision, 2026-11-26), and a checklist item is done while what
    it sets up works: each read here, never stored, so the checklist, its count and the walkthrough agree, and follow the
    goals and integrations both ways. `store`: loam's SecretStore, whose settings say whether agents are here and where
    loam backs up; without it (a check of the steps alone), agents and backups are `unavailable`."""
    from loam import agent_setup, backups  # they read the agents, the bundle, the secrets and the scheduler's store, which import this module
    states = dict(conn.execute("SELECT step, state FROM walkthrough_step").fetchall())
    if states.get("first_goal") == "skipped" and conn.execute("SELECT 1 FROM goal WHERE deleted_at IS NULL LIMIT 1").fetchone():
        states["first_goal"] = "done"
    for item, kinds in CHECKLIST_ONLY.items():
        works = _works(conn, kinds)
        if works and item in UNTIL and not _works(conn, kinds, UNTIL[item]):
            states[item] = "waiting"
        else:
            states[item] = "done" if works else "skipped" if item in states else None
    states["agents"] = agent_setup.state(conn, store, "agents" in states)
    states["backups"] = backups.state(conn, store.settings) if store is not None else "unavailable"
    return {"steps": [{"step": s, "state": states.get(s), "walkthrough": s not in CHECKLIST} for s in STEPS]}


@owner_router.get("/walkthrough")
def get_walkthrough(request: Request, conn: Conn) -> dict:
    return walkthrough_json(conn, request.app.state.integrations.secrets)


@owner_router.put("/walkthrough/{step}")
def put_walkthrough_step(request: Request, step: Step, body: StepIn, conn: Conn) -> dict:
    """A step left, done or skipped. Left again later, it takes the new state."""
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with db.write(conn):
        conn.execute("INSERT INTO walkthrough_step (step, state, updated_at) VALUES (?, ?, ?)"
                     " ON CONFLICT (step) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at",
                     (step, body.state, now))
    return walkthrough_json(conn, request.app.state.integrations.secrets)
