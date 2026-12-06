"""Push (ADR 0034 §4 and §5): a way in for a kind that can't be pulled, its items sent to loam by something of
yours outside it (Kindle's browser extension; a hook's sender), with a push token that can do nothing else.

**The push token** `loampush_<32 base62>` (190 bits, as an agent's) is one integration's: several per integration
(a browser each), shown once, stored only as its sha256 (`push_token`), revocable in Settings, gone with its
integration. Making one takes a fresh 6-digit code: it outlives the session that made it, so a stolen session
alone can't make lasting write access. loam.tokens' gate lets it through to exactly one route, `POST
/api/v1/integrations/{its id}/push`, and only while that integration is enabled and its kind takes pushes; anything
else is 403. It's no agent and has no principal or scope; an agent's token can't reach `/api/v1/integrations` at all
(loam.tokens.OWNER_ONLY). There's no CORS: the extension's background worker has a host permission for loam, and a
web page has none.

**A push** is checked before it's read: its whole JSON body at most the kind's `push_limit` bytes (413 past it, read no
further), the kind's `Push` model (a hook's: its action's, core.push_model), which forbids what it doesn't name (422),
then the kind's own `push` reads it (Kindle's parses a
notebook page with html.parser: loam.integrations.kindle_notebook). What it brings is stored by its declared shape's
home, under the integration's run lock, so a push never races another:
- `document_with_highlights` (Kindle's): loam.integrations.highlighted's Shelf, a sync's `refresh`, into the library's
  source, document by document under the library's run lock too, so a push never races the Reader's edits (409 `busy`
  when one of them holds on). The answer is `{fetch: [...]}`: the addresses to read and push next, each https on a host
  the kind allows (`push_hosts`), and nothing else.
- `inbox_entry` (a hook's, `webhook`): one entry for your Inbox (loam.unplanned.add), source `webhook`, key
  `<hook id>:<the sender's key>` (a new one for a call without), so the same key again changes that entry. The answer
  is `201 {entry_id}` for a new entry, `200` for that one again, never `fetch`. Anything may call a hook, so its kind is
  `rate_limited`: 60 calls a minute per hook and per client address (429, share.Limiter), where a call the token gate
  refuses on the push route counts towards the address's too (`install`), and at most OPEN_MAX open entries per hook
  (429 `too_many_open`).
- `web_page` (a hook set to Save to the Reader): the page at its `url`, saved as Save does (loam.reader_save
  .save_url: the same fetch, one document per address), marked with the hook's id (`hook_id`). The answer is `201
  {document_id}` for a page saved now, `200` for one saved from that address before, by anyone; 422 for an address loam
  doesn't fetch, 502 for a page it couldn't fetch now, and 429 `too_many_open` while OPEN_MAX documents the hook saved
  are in your Reader's Inbox, each storing nothing. The fetch happens under the hook's run lock: one hook fetches one
  page at a time, and a call that finds the lock held answers 409 `busy` at once, never waiting in a worker thread.
- `hook_call` (a hook set to Hand to an agent): loam.hook_calls.received, a call waiting for you in your Inbox,
  or handed to the agent at once on a standing allowance, under the run caps. `202 {call_id}` either way, `200` for the
  call its `key` already is with the same content; 413 `too_large` past hook_calls.SHOWN_MAX as shown, 429
  `too_many_open` while OPEN_MAX calls wait.
- `goal` (a hook set to Make a task): an unassigned goal of yours, made as your Inbox places one (goals.create,
  which reads no `@name`: no mention, no assignment, no pickup, nothing rings), on the call's date or horizon, today
  when it gives neither. `201 {goal_id}` for a new one; `200` for the goal its `key` made, changed to what the call
  sends (`hook_goal` remembers which), while it's unassigned; 409 `gone` once you deleted that goal, assigned it or
  made it repeat (handed over: a call can't move an agent's task to now or rewrite it); 429 `too_many_open`
  while OPEN_MAX goals it made are open (not done, not deleted); 422 for what a goal refuses; each storing nothing.
A hook's call is stored by the shape of the payload it was read as (HOMES), so one that came just before its action
changed does the action it came for, and push knows no kind's models.

**The sync log and health are the integration's.** A push that changed something writes a line (trigger `push`); one
that changed nothing writes none, so a sync of a whole notebook leaves only what happened. A hook's call that added or
changed an entry, saved a page, or made or changed a goal, writes one, naming what it wrote, never the body. A refused call (401, 403, 413, 422, 429) writes none, so
a flood can't fill the log. A page loam can't read is 422 with why, a line, and the integration needs attention (a
layout it doesn't know: its parser must change), or a warning (signed out at the source, a page from elsewhere: only you
can fix that). The next push that reads is ok again. Everything pushed is data from outside, never instructions.
"""

import json
import logging
import sqlite3
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool

from loam import agents, auth, db, goals, hook_calls, periods, reader_save, reading, share, tags, tokens, unplanned
from loam.errors import Invalid, NotFound
from loam.http import ApiError, error_response, get_db
from loam.integrations import core, engine, highlighted, store

log = logging.getLogger("loam")

HEAD = tokens.PUSH_HEAD  # loampush_
WAIT = 20.0  # seconds a push waits for a run lock (the integration's, then the library's) before it answers 409
SHAPE = "document_with_highlights"
INBOX = "inbox_entry"  # a hook's: one entry for your Inbox a call
PAGE = "web_page"  # a hook's set to Save to the Reader: one page a call
GOAL = "goal"  # a hook's set to Make a task: one goal a call
CALL = "hook_call"  # a hook's set to Hand to an agent: one call for the agent, waiting for you or handed
INBOX_SOURCE = "webhook"  # its entries' source in your Inbox; their key is "<hook id>:<key>"
PER_MINUTE = 60  # calls a minute per hook and per client address, for a kind that's rate_limited
OPEN_MAX = 500  # per hook: open entries in your Inbox; documents in your Reader's Inbox, or open goals
CODE_NEEDED = "A new token needs the 6-digit code your authenticator app shows now."


# --- tokens -------------------------------------------------------------------------------------------------------------


def _pushes(conn: sqlite3.Connection, integration_id: int) -> sqlite3.Row:
    row = store.get_integration(conn, integration_id)
    if core.signin(store.kind_of(row)) != "push_token":
        raise Invalid(f"A {row['kind']} integration doesn't take pushes, so it has no push tokens")
    return row


def token_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "integration_id": row["integration_id"], "prefix": row["prefix"], "created_at": row["created_at"],
            "last_used_at": row["last_used_at"], "last_used_ip": row["last_used_ip"]}


def list_tokens(conn: sqlite3.Connection, integration_id: int) -> list[sqlite3.Row]:
    _pushes(conn, integration_id)
    return conn.execute("SELECT * FROM push_token WHERE integration_id = ? ORDER BY created_at, id", (integration_id,)).fetchall()


def issue(conn: sqlite3.Connection, integration_id: int, step: int | None = None) -> tuple[sqlite3.Row, str]:
    """A new push token for the integration: (row, token). The token exists only in this return value. `step`: the
    fresh code's (auth.fresh_code), claimed in the same write; None only on the computer loam runs on (the CLI)."""
    _pushes(conn, integration_id)
    token, prefix = tokens.mint(HEAD)
    with db.write(conn):
        if step is not None:
            auth.claim_step(conn, step)
        token_id = conn.execute("INSERT INTO push_token (integration_id, prefix, token_hash, created_at) VALUES (?, ?, ?, ?)",
                                (integration_id, prefix, tokens.sha256(token), store.now_iso())).lastrowid
    log.info("Push token created (prefix=%s, integration %s)", prefix, integration_id)
    return conn.execute("SELECT * FROM push_token WHERE id = ?", (token_id,)).fetchone(), token


def revoke(conn: sqlite3.Connection, integration_id: int, token_id: int) -> None:
    row = conn.execute("SELECT * FROM push_token WHERE id = ? AND integration_id = ?", (token_id, integration_id)).fetchone()
    if row is None:
        raise NotFound("No such push token")
    with db.write(conn):
        conn.execute("DELETE FROM push_token WHERE id = ?", (token_id,))
    log.info("Push token revoked (prefix=%s, integration %s)", row["prefix"], integration_id)


Conn = Annotated[sqlite3.Connection, Depends(get_db)]
owner_router = APIRouter()  # /ui/api: yours alone


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: auth.Code = ""  # a fresh 6-digit code: every new token takes one


@owner_router.get("/integrations/{integration_id}/push-tokens")
def get_push_tokens(conn: Conn, integration_id: int) -> dict:
    return {"tokens": [token_json(r) for r in list_tokens(conn, integration_id)]}


@owner_router.post("/integrations/{integration_id}/push-tokens", status_code=201)
def post_push_token(conn: Conn, request: Request, integration_id: int, body: TokenIn | None = None) -> dict:
    """A new token, for a fresh 6-digit code: without one `400 code_required` in plain words (CODE_NEEDED), a wrong one
    `400 invalid_code`, counted against the login's lockouts. Revoking one takes none."""
    _pushes(conn, integration_id)  # 422 for a kind without pushes, before a code is asked for
    step = auth.code_if_needed(conn, request, (body or TokenIn()).code, True, f"A push token for integration {integration_id}", CODE_NEEDED)
    row, token = issue(conn, integration_id, step)
    return token_json(row) | {"token": token}


@owner_router.delete("/integrations/{integration_id}/push-tokens/{token_id}", status_code=204)
def delete_push_token(conn: Conn, integration_id: int, token_id: int) -> Response:
    revoke(conn, integration_id, token_id)
    return Response(status_code=204)


# --- the limits of a push anything may make (a hook's) ------------------------------------------------------------------


class Limits:
    """One per process (app.state.push_limits): calls a minute per client address and per hook. share.Limiter's, so
    its note says what a fixed window in one process allows."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.address = share.Limiter(PER_MINUTE, clock=clock)
        self.hook = share.Limiter(PER_MINUTE, clock=clock)


def _busy() -> ApiError:
    return ApiError(429, "rate_limited", f"Too many calls: at most {PER_MINUTE} a minute. Try again in a minute", {"Retry-After": "60"})


def install(app: FastAPI) -> None:
    """Around the token gate on the push route (install after loam.tokens.install, so this runs first): an address past
    its limit is refused before any token is looked up, and a call the gate refuses (401, 403) counts towards it, so
    guessing tokens is slow as well as hopeless. A call the gate lets through counts only for a kind that's rate_limited
    (post_push): Kindle's extension walks up to 200 pages a sync."""
    app.state.push_limits = Limits()

    @app.middleware("http")
    async def limit(request: Request, call_next):
        if not tokens.PUSH_ROUTE.fullmatch(request.url.path):
            return await call_next(request)
        limits, who = request.app.state.push_limits, share.client(request)
        if limits.address.full(who):
            return error_response(_busy())
        response = await call_next(request)
        if response.status_code in (401, 403):
            limits.address.hit(who)
        return response


# --- a push -------------------------------------------------------------------------------------------------------------


def require_push(request: Request, integration_id: Annotated[int, Path()]) -> None:
    """The fail-closed backstop (loam.http.install_gate): the gate let a push token of this integration through."""
    if getattr(request.state, "push", None) != integration_id:
        raise ApiError(401, "unauthenticated", "Missing or invalid push token", {"WWW-Authenticate": "Bearer"})


api_router = APIRouter(dependencies=[Depends(require_push)])  # mounted at /api/v1


async def _body(request: Request, limit: int) -> bytes:
    """The request body, stopped with 413 as soon as it's longer than the kind's limit."""
    said = f"{limit // (1024 * 1024)} MB" if limit % (1024 * 1024) == 0 else f"{limit // 1024} KB"
    too_large = ApiError(413, "too_large", f"A push can be at most {said} in all, its JSON body")
    if int(request.headers.get("content-length") or 0) > limit:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise too_large
    return bytes(body)


@api_router.post("/integrations/{integration_id}/push", include_in_schema=False)
async def post_push(request: Request, response: Response, integration_id: int) -> dict:
    """One push: JSON, the kind's `Push` model, or a hook's action's. Answers `{fetch}` (what to read and push next), or a
    hook's `{entry_id}`, `{document_id}` or `{goal_id}`."""
    def kind_of() -> tuple[type, dict]:
        with closing(db.connect(request.app.state.settings.db_path)) as conn:
            row = store.get_integration(conn, integration_id)
            return store.kind_of(row), json.loads(row["config_json"])

    kind, config = await run_in_threadpool(kind_of)  # a hook's action, as it is now: what this call is read by
    if kind.rate_limited:  # every call counts, the refused ones too: before its body is read
        limits: Limits = request.app.state.push_limits
        if not (limits.address.hit(share.client(request)) and limits.hook.hit(str(integration_id))):
            raise _busy()
    body = await _body(request, kind.push_limit)
    try:
        payload = core.push_model(kind, config).model_validate_json(body)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        raise ApiError(422, "invalid", f"{'.'.join(str(p) for p in first.get('loc', ()))}: {first.get('msg', 'not a push')}".strip(": ")) from None
    answer, response.status_code = await run_in_threadpool(receive, request.app, integration_id, payload)
    return answer


def _allowed(kind: type, url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "") in kind.push_hosts and parts.port in (None, 443) and not parts.username


def _record(env: engine.Env, conn: sqlite3.Connection, integration_id: int, *, outcome: str, message: str | None = None,
            counts: dict | None = None, details: dict | None = None, attention: bool = False) -> None:
    if message:
        store.add_log(conn, integration_id, trigger="push", action="sync", outcome=outcome, counts=counts, message=message, details=details,
                      at=store.now_iso(env.now()))
    store.record_run(conn, integration_id, outcome=outcome, error=message if outcome == "error" else None, attention=attention,
                     timezone=env.settings.timezone, now=env.now())


def receive(app, integration_id: int, payload) -> tuple[dict, int]:
    """The push, read and stored by its kind's shape under the integration's run lock: (the answer, its status). 422
    when it can't be read (logged, with the integration's health), 409 while a lock is held on."""
    env: engine.Env = app.state.integrations
    scheduler = app.state.scheduler
    with closing(env.connect()) as conn:
        integration = store.get_integration(conn, integration_id)
        kind = store.kind_of(integration)
        # A hook's call, by its payload's shape (its action's when it came); a model with none is Kindle's page.
        home, wait = HOMES.get(getattr(payload, "shape", None), (None, WAIT))
        with scheduler.holding(integration_id, timeout=wait, place=integration["name"]):
            try:
                pushed = kind().push(engine.make_ctx(env, integration, []), payload)
            except core.Unreadable as exc:
                _record(env, conn, integration_id, outcome="error" if exc.attention else "warning", message=f"Not read: {exc}", attention=exc.attention)
                raise ApiError(422, exc.code, str(exc)) from None
            if home is not None:
                return home(env, conn, integration_id, pushed)
            return _to_library(env, conn, scheduler, integration_id, kind, pushed), 200


def _to_inbox(env: engine.Env, conn: sqlite3.Connection, integration_id: int, pushed: core.Pushed) -> tuple[dict, int]:
    """A hook's call: its one entry, into your Inbox. Under the hook's run lock, so two calls with one key make one
    entry, and the open count is the one the add sees. `201 {entry_id}` for a new one; `200` for the key's entry, changed
    to what came now; 429 `too_many_open` past OPEN_MAX and 422 for what the Inbox refuses, each storing nothing."""
    [entry] = pushed.documents
    key = f"{integration_id}:{entry.key or uuid.uuid4().hex}"
    held = conn.execute("SELECT id FROM unplanned WHERE source = ? AND key = ?", (INBOX_SOURCE, key)).fetchone()
    # This hook's keys run from "<id>:" up to "<id>;": ";" is the character after ":".
    if held is None and conn.execute("SELECT COUNT(*) FROM unplanned WHERE source = ? AND key >= ? AND key < ? AND state = 'open'",
                                     (INBOX_SOURCE, f"{integration_id}:", f"{integration_id};")).fetchone()[0] >= OPEN_MAX:
        raise ApiError(429, "too_many_open", f"{OPEN_MAX} entries from this hook already wait in your Inbox: place or dismiss some first")
    entry_id = unplanned.add(conn, INBOX_SOURCE, key, entry.title, entry.link, entry.tags, entry.horizon)
    _record(env, conn, integration_id, outcome="ok", message=f"Your Inbox: entry {entry_id}", counts={"updated" if held else "added": 1})
    return {"entry_id": entry_id}, 200 if held else 201


def _to_reader(env: engine.Env, conn: sqlite3.Connection, integration_id: int, pushed: core.Pushed) -> tuple[dict, int]:
    """A call to a hook set to Save to the Reader: the page at its `url`, as Save saves it, under the hook's run
    lock, so the count of its documents in your Reader's Inbox is the one the save sees. `201 {document_id}` for a page
    saved now, `200` for the document of that address; 429 `too_many_open` past OPEN_MAX, 422 and 502 from Save, each
    storing nothing. `key` is checked, never stored: a page is its address."""
    [page] = pushed.documents
    if reader_save.saved(conn, [reader_save.address(page.url)]) is None and conn.execute(
            f"SELECT COUNT(*) FROM item i JOIN integration_source s ON s.id = i.source_id JOIN integration g ON g.id = s.integration_id"
            f" WHERE g.kind = 'library' AND {reading.key_range('doc:')} AND json_extract(i.data_json, '$.hook_id') = ? AND {reading.in_library('i')}",
            (integration_id,)).fetchone()[0] >= OPEN_MAX:
        raise ApiError(429, "too_many_open", f"{OPEN_MAX} pages this hook saved wait in your Reader’s Inbox: read or archive some first")
    doc_id, saved_now = reader_save.save_url(conn, env, page.url, hook_id=integration_id)
    if saved_now:
        _record(env, conn, integration_id, outcome="ok", message=f"Your Reader: document {doc_id}", counts={"added": 1})
    return {"document_id": doc_id}, 201 if saved_now else 200


def _to_goals(env: engine.Env, conn: sqlite3.Connection, integration_id: int, pushed: core.Pushed) -> tuple[dict, int]:
    """A call to a hook set to Make a task: an unassigned goal of yours, under the hook's run lock, so two calls
    with one key make one goal and the open count is the one the write sees. Made as your Inbox places one
    (goals.create, as you): an `@name` in it is text, so no mention, assignment, pickup or ring comes of it, and nothing
    calls inbox.goal_written. The same key again changes its goal to what the call sends: the title, and the date or
    horizon, notes and tags when it sends them, so what you added since stays. Only while the goal is unassigned: once
    you assign it, it's handed over (409 gone, as deleted or repeating), since a call that moved an agent's task to
    today or rewrote its notes would have inbox.release hand it out now, a hook waking an agent you didn't decide on.
    One write holds the goal, its key and the log line: a refusal stores nothing."""
    [task] = pushed.documents
    held = task.key and conn.execute("SELECT goal_id FROM hook_goal WHERE integration_id = ? AND key = ?", (integration_id, task.key)).fetchone()
    if held and conn.execute("SELECT 1 FROM goal WHERE id = ? AND deleted_at IS NULL AND recur_freq IS NULL AND assignee_id IS NULL",
                             (held[0],)).fetchone() is None:
        raise ApiError(409, "gone", "You deleted the task this key made, assigned it, or made it repeat: a call changes it no more."
                                    " Send another key for a new task")
    if not held and conn.execute("SELECT COUNT(*) FROM hook_goal h JOIN goal g ON g.id = h.goal_id WHERE h.integration_id = ?"
                                 " AND g.done_date IS NULL AND g.deleted_at IS NULL", (integration_id,)).fetchone()[0] >= OPEN_MAX:
        raise ApiError(429, "too_many_open", f"{OPEN_MAX} tasks this hook made are open: mark some done or delete them first")
    today = periods.today(env.settings.timezone, env.now())
    place = {"horizon": task.horizon or "day", "date": task.date or today}  # a date is a day's; neither is today
    with db.write(conn):
        if held:
            changes = {"title": task.title} | (place if task.date or task.horizon else {})
            if task.notes is not None:
                changes["notes_md"] = task.notes
            if task.tags is not None:  # the whole list, the title's own #tags with them, as create adds them
                changes["tags"] = [*tags.parse(task.title), *task.tags]
            goal = goals.update(conn, held[0], changes, agents.OWNER_ID, today=today)
        else:
            goal, _ = goals.create(conn, {"title": task.title, **place, "notes_md": task.notes or "", "tags": task.tags or []},
                                   agents.OWNER_ID, today)
            conn.execute("INSERT INTO hook_goal (goal_id, integration_id, key) VALUES (?, ?, ?)", (goal["id"], integration_id, task.key))
        _record(env, conn, integration_id, outcome="ok", message=f"Your goals: goal {goal['id']}", counts={"updated" if held else "added": 1})
    return {"goal_id": goal["id"]}, 200 if held else 201


def _to_agent(env: engine.Env, conn: sqlite3.Connection, integration_id: int, pushed: core.Pushed) -> tuple[dict, int]:
    """A call to a hook set to Hand to an agent: loam.hook_calls.received, under the hook's run lock, in one write
    with its sync log line (which names the call, or the task it was handed as, never its content)."""
    [call] = pushed.documents
    with db.write(conn):
        answer, status, line = hook_calls.received(env, conn, integration_id, call)
        if line:
            _record(env, conn, integration_id, outcome="ok", message=line[0], counts={"added": 1}, details=line[1])
    return answer, status


# Where a hook's call is stored, by its payload's shape (webhook.PAYLOADS' `shape`), and how long it waits for the hook's
# run lock: a Reader call holds it through its fetch (up to 15 s), so one that finds it held answers 409 busy at once,
# never waiting in a worker thread the owner's requests share; a flood of slow pages ties up one thread a hook.
HOMES = {INBOX: (_to_inbox, WAIT), PAGE: (_to_reader, 0), GOAL: (_to_goals, WAIT), CALL: (_to_agent, WAIT)}


def _to_library(env: engine.Env, conn: sqlite3.Connection, scheduler, integration_id: int, kind: type, pushed: core.Pushed) -> dict:
    """Kindle's page: its books into the library's source, each under the library's run lock too. Answers `{fetch}`."""
    fetch = list(pushed.fetch)
    if any(not _allowed(kind, url) for url in fetch):  # the kind's bug, never an address from the page
        log.error("Integration %s: its push answered an address on a host it doesn't allow", integration_id)
        raise ApiError(500, "internal", "loam made an address it doesn't answer; nothing was stored")
    if not pushed.documents:
        _record(env, conn, integration_id, outcome="ok")
        return {"fetch": fetch}
    if SHAPE not in core.shapes(kind) or not all(isinstance(b, highlighted.Book) for b in pushed.documents):  # a kind's bug
        log.error("Integration %s: its push brought something that isn't its declared shape", integration_id)
        raise ApiError(500, "internal", "loam read the page as something it can't store; nothing was stored")
    source = reading.ensure_library(conn)
    now = env.now()
    shelf = highlighted.Shelf(conn, source, lambda: scheduler.holding(source["integration_id"], timeout=WAIT, place="library"),
                              now, periods.today(env.settings.timezone, now))
    for book in pushed.documents:
        done = shelf.bring(book)
        if done.state == "unknown":  # a later page of a book loam hasn't: its listing starts again
            fetch.append(book.listing.start)
        elif book.listing and book.listing.after and done.state != "deleted":  # a book you deleted isn't walked
            fetch.append(book.listing.after)
    if any(not _allowed(kind, url) for url in fetch):
        raise ApiError(500, "internal", "loam made an address it doesn't answer")
    _record(env, conn, integration_id, outcome="ok", message="; ".join(shelf.said) or None, counts=shelf.counts if shelf.said else None)
    return {"fetch": fetch}
