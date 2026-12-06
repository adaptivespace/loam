"""Writes refused because of a level (ADR 0066), for your Inbox's Problems: what an agent tried to send, post or
write and loam refused because of what it had read (`level`: the destination is below the run's level) or because the
place is above its clearance (`clearance`). The agent is told at once; this is how you are.

Nothing new is recorded here: each refusal is where loam logged it already. A message's and a GitHub write's are rows
of the gateway's audit (`gateway_log`, `refused`, their reason `<code>: <message>`); a note's is a warning in its
vault's log (`integration_log`, `details.code` `level`, once per run and vault with its repeats counted, loam.notes).
A write to loam's own data (goals, contacts, the Reader) refused for its level is answered and not logged, so it isn't
here. A deleted agent's are left out: there's nothing left to change about it. Yours alone, under /ui/api: no agent
reads this list.

Dismissing one (`dismiss`) is the one thing stored: its log and row (refusal_dismissal, migration 0134), so it's gone
from the list everywhere. A note's row counts the run's later tries (loam.notes `_logged`) only while it isn't
dismissed: one after a dismissal starts a row of its own, and is listed.
"""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from loam import agents, db, github_act
from loam.http import get_db
from loam.integrations import store

CODES = ("level", "clearance")  # the refusals that are a level's
LIMIT = 100  # the newest, of both logs together
LIVE = "SELECT id FROM agent WHERE deleted_at IS NULL"
WINDOW = 30  # the most days listed (`days`): a dismissal older than that hides nothing listed any more (purge)
LOGS = {"g": ("gateway", "SELECT id FROM gateway_log WHERE id = ? AND action = 'refused'"),  # a key's letter: its log, and its rows
        "v": ("vault", "SELECT id FROM integration_log WHERE id = ? AND outcome = 'warning' AND json_extract(details_json, '$.code') = 'level'")}
DISMISSED = "SELECT log_id FROM refusal_dismissal WHERE log = ?"

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def refusals(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """The level's refusals of the last `days`, newest first, at most LIMIT: each with a `key` unique across both logs
    (`g<id>` the gateway's, `v<id>` a vault's), what was tried (`what`, in words) and where (`where`; a note's vault, its `path`), and loam's
    `reason` as the agent was told it."""
    since, names = store.now_iso(datetime.now(UTC) - timedelta(days=days)), agents.names(conn)
    found = []
    likes = " OR ".join("reason LIKE ?" for _ in CODES)
    for r in conn.execute(f"SELECT * FROM gateway_log WHERE action = 'refused' AND at >= ? AND ({likes}) AND agent_id IN ({LIVE})"
                          f" AND id NOT IN ({DISMISSED}) ORDER BY id DESC LIMIT ?",
                          (since, *(f"{c}: %" for c in CODES), "gateway", LIMIT)):
        code, _, reason = r["reason"].partition(": ")
        to = json.loads(r["recipients_json"])
        github = r["channel"] == "github"
        found.append({"key": f"g{r['id']}", "kind": "github" if github else "message", "code": code, "at": r["at"],
                      "agent_id": r["agent_id"], "agent": names[r["agent_id"]], "run_id": r["run_id"],
                      "what": github_act.said(r["kind"]) if github and r["kind"] else "send a message",
                      "where": ", ".join(to), "path": None, "reason": reason, "repeats": 0})
    for r in conn.execute("SELECT l.*, i.name AS vault FROM integration_log l JOIN integration i ON i.id = l.integration_id"
                          " WHERE l.outcome = 'warning' AND json_extract(l.details_json, '$.code') = 'level' AND l.at >= ?"
                          f" AND l.principal_id IN ({LIVE}) AND l.id NOT IN ({DISMISSED}) ORDER BY l.id DESC LIMIT ?", (since, "vault", LIMIT)):
        details = json.loads(r["details_json"])
        agent, vault = r["principal_id"], r["vault"]
        found.append({"key": f"v{r['id']}", "kind": "note", "code": "level", "at": r["at"], "agent_id": agent,
                      "agent": names[agent], "run_id": details.get("run_id"), "what": "change a note",
                      "where": vault, "path": details.get("remote_key"),
                      "reason": f"{names[agent]} had read something more private than {vault}, so loam kept it from writing there."
                                " Nothing was written", "repeats": details.get("repeats", 0)})
    return sorted(found, key=lambda f: f["at"], reverse=True)[:LIMIT]


def dismiss(conn: sqlite3.Connection, keys: list[str]) -> None:
    """Each refusal of `keys` (as `refusals` lists them) gone from the list, for good. A key naming no refusal (its log
    forgot it meanwhile) is passed over, so it never hides one written later; one dismissed already stays as it was."""
    with db.write(conn):
        for key in keys:
            log, rows = LOGS[key[0]]
            if conn.execute(rows, (int(key[1:]),)).fetchone():
                conn.execute("INSERT OR IGNORE INTO refusal_dismissal (log, log_id, dismissed_at) VALUES (?, ?, ?)",
                             (log, int(key[1:]), store.now_iso()))


def purge(conn: sqlite3.Connection, now: datetime | None = None) -> None:
    """With the daily purge: a dismissal past WINDOW days, whose refusal (as old or older) is listed no more."""
    with db.write(conn):
        conn.execute("DELETE FROM refusal_dismissal WHERE dismissed_at < ?", (store.now_iso((now or datetime.now(UTC)) - timedelta(days=WINDOW)),))


class DismissIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keys: list[Annotated[str, Field(pattern=r"^[gv][1-9][0-9]{0,17}$")]] = Field(min_length=1, max_length=LIMIT)


@owner_router.get("/refusals")
def get_refusals(conn: Conn, days: Annotated[int, Query(ge=1, le=WINDOW)] = 7) -> dict:
    """Writes and sends refused for a level in the last `days` (7 by default), newest first (`refusals`), but those you dismissed."""
    return {"refusals": refusals(conn, days)}


@owner_router.post("/refusals/dismiss", status_code=204)
def post_dismiss(body: DismissIn, conn: Conn) -> Response:
    """Dismiss refusals (`keys`, as listed): gone from the list everywhere."""
    dismiss(conn, body.keys)
    return Response(status_code=204)
