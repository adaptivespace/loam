"""Comments: a Markdown thread per goal (or occurrence), each with its author. Plain functions plus the router.

Bodies are stored verbatim; agent-written ones are untrusted, so the SPA sanitises them before rendering.

A comment an agent or run writes carries its level (agents.marked, ADR 0066; `level`, a rank), and an edit raises it
too; yours never are. Handed to a run, through any route that returns its text (the thread, search, a run's tasks), a
marked comment raises that run to its level until it ends (as a marked memory does); none above the
agent's clearance is handed over, and outside a run none above the level it's at (agents.handable). A comment keeps the
run that wrote it (`run_id`; an agent's edit, its own: yours leaves it).
"""

import re
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from loam import agents, db, goals, inbox, levels, memory, run_changes
from loam.errors import Invalid, NotFound
from loam.http import ApiError, budget, fill, get_db, get_principal, utf8_max, written


def to_json(row: sqlite3.Row, names: dict[int, str]) -> dict:
    """`author` is the author's name today (agents.names), `author_id` who wrote it."""
    return {k: row[k] for k in ("id", "goal_id", "author_id", "body_md", "created_at", "edited_at")} | {
        "author": names[row["author_id"]], "restricted": bool(row["level"]), "level": levels.LEVELS[row["level"]]}


def list_for(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    goals.find(conn, goal_id)
    return conn.execute("SELECT * FROM comment WHERE goal_id = ? ORDER BY created_at, id", (goal_id,)).fetchall()


def add(conn: sqlite3.Connection, goal_id: str, body: str, principal: int, comment_id: str | None = None,
        run_id: int | None = None) -> tuple[sqlite3.Row, bool]:
    """A client-supplied id makes a retried post harmless: returns (comment, created), the goal's comment of that id. An
    id another goal's comment has is 409 `id_taken`, as a file's is (loam.attachments.save): handing that one back
    would read a comment on a goal the caller may not read. `run_id`: the run writing it."""
    goals.find(conn, goal_id)
    comment_id = comment_id or goals.new_ulid()
    existing = conn.execute("SELECT * FROM comment WHERE id = ?", (comment_id,)).fetchone()
    if existing and existing["goal_id"] == goal_id:
        return existing, False
    if existing:
        raise ApiError(409, "id_taken", "Another comment has that id; send a new ULID, or none")
    with db.write(conn):
        conn.execute(
            "INSERT INTO comment (id, goal_id, author_id, body_md, created_at, level, run_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (comment_id, goal_id, principal, body, goals.now_iso(), agents.marked(conn, principal), run_id),
        )
    return _get(conn, comment_id), True


def edit(conn: sqlite3.Connection, comment_id: str, body: str, principal: int, run_id: int | None = None) -> sqlite3.Row:
    """`run_id`: the run editing it, which an agent's edit makes the comment's; yours keeps the one it has."""
    row = _get(conn, comment_id)
    _mine(row, principal)
    with db.write(conn):
        conn.execute("UPDATE comment SET body_md = ?, edited_at = ?, level = max(level, ?), run_id = ? WHERE id = ?",
                     (body, goals.now_iso(), agents.marked(conn, principal), row["run_id"] if principal == agents.OWNER_ID else run_id,
                      comment_id))
    return _get(conn, comment_id)


def remove(conn: sqlite3.Connection, comment_id: str, principal: int) -> None:
    row = conn.execute("SELECT * FROM comment WHERE id = ?", (comment_id,)).fetchone()
    if row is None:
        return  # already gone: a retried delete succeeds
    _mine(row, principal)
    with db.write(conn):
        conn.execute("DELETE FROM comment WHERE id = ?", (comment_id,))


def _get(conn: sqlite3.Connection, comment_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM comment WHERE id = ?", (comment_id,)).fetchone()
    if row is None:
        raise NotFound(f"Comment {comment_id} not found")
    return row


def _mine(row: sqlite3.Row, principal: int) -> None:
    """You can edit or delete any comment; an agent only its own, by id: a rename keeps them, and a new agent
    with a deleted one's name doesn't get them."""
    if principal != agents.OWNER_ID and row["author_id"] != principal:
        raise ApiError(403, "forbidden", "Only the comment's author can change it")


# --- HTTP ------------------------------------------------------------------------------------

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]
Depth = Annotated[int, Depends(inbox.depth)]
BODY_BYTES = 30_000  # a comment's most as UTF-8, so that one fits an agent's answer in any script
Body = Annotated[str, Field(min_length=1, max_length=20_000), utf8_max(BODY_BYTES)]


class CommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body_md: Body
    id: goals.GoalId | None = None


class CommentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body_md: Body


def _written(request: Request, conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """What a comment write answers (http.written); the comment in full is its goal's (goals.answered)."""
    out = written(request, full := to_json(row, agents.names(conn)), modified_at=row["edited_at"] or row["created_at"])
    if out is full:
        goals.answered(request, conn, [row["goal_id"]])
    return out


def _text(body: str) -> str:
    if not body.strip():
        raise Invalid("a comment can't be blank")
    return body


# CommonMark, as far as own_words needs it: a quote's line (up to 3 spaces in; a list item that opens with one is one
# too), a fence's opening or closing line, and a line that starts a block of its own, which ends a quote's lazy
# continuation: a list item, a heading, a fence, HTML.
_QUOTE = re.compile(r" {0,3}(?:(?:[-+*]|\d{1,9}[.)])[ \t]+)?>")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_BLOCK = re.compile(r" {0,3}(?:(?:[-+*]|\d{1,9}[.)])(?:[ \t]|$)|#{1,6}(?:[ \t]|$)|`{3,}|~{3,}|<)")


def own_words(body: str) -> str:
    """Your comment without what it quotes: its blockquotes (a `>` line, a list item that opens with one, and
    the lines a quote's paragraph runs on to, up to a blank line or a line that starts a block of its own), but never a
    fenced block's lines, whatever they start with. "" when it's all quote.
    staff-engineer: a line parser, not CommonMark's: loam has no Markdown parser in Python, and this isn't worth one.
    Its ceiling is a quote nested in a list item's later paragraph, or in an indented code block, kept as yours."""
    kept, quoting, fence = [], False, None
    for line in body.splitlines():
        if fence:  # inside a fence: all of it is yours, to the closing fence
            kept.append(line)
            if (m := _FENCE.match(line)) and m[1][0] == fence[0] and len(m[1]) >= len(fence) and not line[m.end():].strip():
                fence = None
        elif _QUOTE.match(line):
            quoting = True
        elif not line.strip():
            quoting = False
            kept.append(line)
        elif not quoting or _BLOCK.match(line):
            quoting = False
            kept.append(line)
            if m := _FENCE.match(line):
                fence = m[1]
    return "\n".join(kept).strip()


def restricted_thread(conn: sqlite3.Connection, goal_id: str) -> int:
    """The highest mark (a rank) on the goal's thread, by its series as goals.led_level judges it: a marked comment
    on any of its occurrences, or a marked inbox item or pick-up that names one; 0: none. Your comment there may answer
    it, so your words from it carry that level. A `#private` goal's thread is `private` whatever its marks, so
    what memory keeps of your words there is withheld from every agent below it."""
    if goals.is_private(conn, goal_id):
        return levels.rank("private")
    thread = inbox.thread_of(goal_id)
    one = "(goal_id = ? OR goal_id LIKE ?)"
    return conn.execute(f"SELECT coalesce(max(level), 0) FROM (SELECT level FROM comment WHERE {one} UNION ALL SELECT level FROM inbox_item"
                        f" WHERE {one} UNION ALL SELECT level FROM pickup WHERE {one})", (thread, f"recurrence:{thread}:%") * 3).fetchone()[0]


def words(conn: sqlite3.Connection, row: sqlite3.Row, restricted: int | None = None) -> dict:
    """Your comment as memory keeps your words, for memory.yours: your own words only, in its goal's
    session, dated when you wrote it, restricted by its thread (`restricted`: the thread's mark, when the caller knows
    it already). The same for a new comment and a past one."""
    goal_id = row["goal_id"]
    restricted = restricted_thread(conn, goal_id) if restricted is None else restricted
    return {"source": "comment", "text": own_words(row["body_md"]), "restricted": restricted, "ref": f"comment:{row['id']}",
            "session": memory.session("goal", goal_id), "said": f"Your owner commented on goal {goal_id}: ", "at": row["created_at"],
            "comment_id": row["id"], "goal_id": goal_id}


def given(conn: sqlite3.Connection, principal: int, run_id: int | None, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """The comments handed to `principal`: none above what it's handed (agents.handable: its clearance, or outside a run
    its level), and a marked one raises its run to its level (agents.taint)."""
    cap = agents.handable(conn, principal, run_id)
    rows = [r for r in rows if r["level"] <= cap]
    if top := max((r["level"] for r in rows), default=0):
        agents.taint(conn, run_id, top, "a comment it read")
    return rows


@router.get("/goals/{goal_id}/comments")
def get_comments(request: Request, conn: Conn, principal: Principal, scope: goals.Scope, goal_id: str,
                 offset: Annotated[int, Query(ge=0)] = 0):
    """Oldest first: to an agent, as many as fit the answer budget from `offset`, `next_offset` reading on."""
    if scope is not None:  # an agent with goals `assigned`: only on a goal in its reach
        goals.readable(conn, scope, goal_id)
    names = agents.names(conn)
    rows = given(conn, principal, getattr(request.state, "in_run", None), list_for(conn, goal_id))
    goals.answered(request, conn, [goal_id])  # its comments, and how many: a #private goal's
    return fill(rows, offset, len(rows), lambda page, after: {"comments": [to_json(r, names) for r in page], "total": len(rows),
                                                              "next_offset": after}, budget(request))


@router.post("/goals/{goal_id}/comments", status_code=201, dependencies=[goals.REFUSALS])
def post_comment(conn: Conn, principal: Principal, depth: Depth, goal_id: str, body: CommentIn, request: Request, response: Response):
    goals.check_write(request, conn, goal_id, comment=True)  # an agent with goals `assigned`: only in its reach
    with db.write(conn):  # the comment, the inbox items it makes and the memories of yours land together
        row, created = add(conn, goal_id, _text(body.body_md), principal, body.id, getattr(request.state, "in_run", None))
        if created:
            reached = inbox.comment_written(conn, principal, depth, row, goals.find(conn, goal_id))
            if principal == agents.OWNER_ID and reached and memory.on(conn):  # your words only
                memory.yours(conn, reached, **words(conn, row))
            run_changes.record(conn, request, "comment", row["id"], "created")
    response.status_code = 201 if created else 200
    return _written(request, conn, row)


@router.patch("/comments/{comment_id}", dependencies=[goals.REFUSALS])
def patch_comment(conn: Conn, principal: Principal, depth: Depth, comment_id: str, body: CommentPatch, request: Request):
    _in_reach(request, conn, comment_id)
    with db.write(conn):
        row = edit(conn, comment_id, _text(body.body_md), principal, getattr(request.state, "in_run", None))
        inbox.comment_written(conn, principal, depth, row, None)  # a new mention in it counts; an edit is no reply
        run_changes.record(conn, request, "comment", row["id"])
    return _written(request, conn, row)


@router.delete("/comments/{comment_id}", status_code=204, dependencies=[goals.REFUSALS])
def delete_comment(conn: Conn, principal: Principal, comment_id: str, request: Request):
    _in_reach(request, conn, comment_id)
    remove(conn, comment_id, principal)


def _in_reach(request: Request, conn: sqlite3.Connection, comment_id: str) -> None:
    """An agent with goals `assigned` changes its comments only on goals in its reach; elsewhere the comment
    is 404, as if it didn't exist. Gone already: the route answers as it always has."""
    row = conn.execute("SELECT goal_id FROM comment WHERE id = ?", (comment_id,)).fetchone()
    try:
        goals.check_write(request, conn, row and row["goal_id"], comment=True)
    except NotFound:
        raise NotFound(f"Comment {comment_id} not found") from None
