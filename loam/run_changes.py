"""What a run created or changed: the record a chat reply's links come from. The run's tool list says only which
tools it called and how often, so each route an agent writes goals, comments, events or contacts through records here
what it wrote. Only a run token's writes are recorded: an agent's own token is in no run, and you are in none.

One row per thing per run; the first action stands, so something a run made and then edited stays `created`.
"""

import sqlite3
from datetime import UTC, datetime

from fastapi import Request

from loam import db


def record(conn: sqlite3.Connection, request: Request, kind: str, ref: str | int | None, action: str = "changed") -> None:
    """Joins the route's transaction, when it has one. `ref` None: nothing to link to (an event written outside the sync
    window has no item yet)."""
    run_id = getattr(request.state, "in_run", None)
    if run_id is None or ref is None:
        return
    with db.write(conn):
        conn.execute("INSERT OR IGNORE INTO run_change (run_id, kind, ref, action, created_at) VALUES (?, ?, ?, ?, ?)",
                     (run_id, kind, str(ref), action, datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")))
