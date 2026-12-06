"""HTTP plumbing shared by every router: the per-request connection, the error shape and the auth gates."""

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from datetime import date

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AfterValidator
from pydantic_core import PydanticCustomError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from loam import db, periods
from loam.errors import Invalid, NotFound

log = logging.getLogger("loam")

LOG_PAGE = 20  # rows in one page of a log list, newest first, unless asked for more
# The answer budget (ADR 0007), in UTF-8 bytes of the text a tool answers, as sent. The pinned runtimes show the
# model a success whole up to their limits (tests/test_runtimes.py, `make runtime-check`): Claude Code saves one over
# 50,000 UTF-16 units to a file, OpenCode one over 51,200 bytes; Claude Code cuts an error over about 11,000 units to its
# ends. A character is never fewer bytes than UTF-16 units, so emoji can't push an answer past either. Here, not in
# loam.mcp (whose net, FALLBACK_MAX, is its own), so that every route can fill a page to it (`fill`) without importing
# the transport.
ANSWER_MAX = 40_000  # the design budget: what every tool's largest answer must fit (tests/test_budget.py)
ERROR_MAX = 8_000


class ApiError(Exception):
    """An answer in loam's error shape; `extra`, fields beside `error` (a `review_id`, say), never in its place."""
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None, extra: dict | None = None):
        self.status, self.code, self.message, self.headers, self.extra = status, code, message, headers, extra or {}


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def get_today(request: Request) -> date:
    """Today in the configured timezone (what "current period" and "upcoming" mean)."""
    return periods.today(request.app.state.settings.timezone)


def get_principal(request: Request) -> int:
    """Who is acting, as a principal id: agents.OWNER_ID for the owner session, or a token's agent's id (set by
    loam.tokens' bearer gate). Stored as the author; agents.names turns it into a name for responses."""
    principal = getattr(request.state, "principal", None)
    if principal is None:  # a router mounted without auth must fail closed
        raise ApiError(401, "unauthenticated", "Not logged in")
    return principal


def written(request: Request, payload: dict, modified_at: str | None = None) -> dict:
    """What a write answers: the object, or only {id, modified_at} to a token that can't read, so it can't
    read data through its writes. Every non-GET route under /api/v1 that returns a body uses this."""
    if "read" in getattr(request.state, "scopes", ()):
        return payload
    return {"id": payload["id"], "modified_at": modified_at or payload["modified_at"]}


def answer_size(answer) -> int:
    """The bytes of a route's JSON answer as it's sent (Starlette's JSONResponse.render)."""
    return len(json.dumps(answer, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())


def fill(items: Sequence, offset: int, limit: int, answer: Callable[[Sequence, int | None], dict], budget: int | None = ANSWER_MAX) -> dict:
    """The answer for one page of `items` from `offset`: as many of them, in order and at most `limit`, as keep
    `answer(page, next_offset)` within `budget` bytes (`answer_size`), and always at least one; `next_offset` is where
    the next page starts, None after the last. A str is a sequence of characters: a text is paged the same way. The
    whole answer is measured, not its items: what surrounds them, next_offset's digits included, counts too. `budget`
    None: `limit` alone (your session's answers, which have none)."""

    def page(k: int) -> dict:
        end = offset + k
        return answer(items[offset:end], end if end < len(items) else None)

    n = max(0, min(limit, len(items) - offset))
    if budget is None:
        return page(n)
    lo, hi = min(n, 1), min(n, budget)  # each item, or character, costs a byte at least: more than `budget` never fit
    # The answer grows with its page, nearly: on the last page next_offset turns null, which can be a few bytes shorter
    # than its digits were. The search may then stop short of the largest page that fits, never past the budget: it only
    # keeps a size it measured (or the one item it always takes). Don't lean on the answer growing strictly.
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if answer_size(page(mid)) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return page(lo)


def clip(text: str, most: int, mark: str = "…") -> str:
    """`text` within `most` bytes as sent (`answer_size`): whole when it fits, else its start and `mark`. Measured
    whole first: `fill` alone could stop short of a text that fits within the mark's bytes of `most`."""
    return text if answer_size(text) <= most else fill(text, 0, len(text), lambda page, after: page if after is None else page + mark, most)


def utf8_max(limit: int) -> AfterValidator:
    """A text field's cap in UTF-8 bytes, so that one item fits the answer budget in any script: over it, 422
    naming the cap. Checked on write only; what's stored already reads as it is."""

    def check(text: str) -> str:
        if (size := len(text.encode("utf-8", "surrogatepass"))) > limit:
            raise PydanticCustomError("too_long", f"at most {limit:,} bytes as UTF-8 (an emoji takes 4, an accented letter 2);"
                                                  f" this is {size:,}: shorten it")
        return text
    return AfterValidator(check)


def budget(request: Request) -> int | None:
    """The answer budget of the surface a request came on: ANSWER_MAX for an agent's (/api/v1), whose pages `fill`
    fits to it; None for your session's (/ui/api), whose answers stay as they were, `limit` alone."""
    return None if request.url.path.startswith("/ui/api/") else ANSWER_MAX


# What a 503 busy says. To your session (/ui/api) only the first sentence: the web app shows it to you as it is
# (a toast), and its outbox retries on its own. To an agent (/api/v1, MCP) the warning too: a route may write more than
# once, or outside the database first (a calendar's or a vault's remote, then loam's own rows), so the busy write may
# come after one that landed, and the retry must be safe.
BUSY_SHORT = "loam is busy, try again in a few seconds"
BUSY_MESSAGE = (f"{BUSY_SHORT}. The request may have landed in part: send it again with the same id where the route takes one;"
                " a create without an id may then be made twice")


def is_busy(exc: sqlite3.OperationalError) -> bool:
    """SQLite busy: the write lock stayed taken past db.BUSY_TIMEOUT_MS, or a snapshot was overtaken by another
    connection's write. By the primary code, so SQLITE_BUSY_SNAPSHOT and _TIMEOUT too; one raised by loam's own code
    has none, and isn't. Any other OperationalError stays a 500: a missing table or a full disk isn't the client's to retry."""
    return (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF == sqlite3.SQLITE_BUSY


def busy_answer(request: Request, exc: sqlite3.OperationalError) -> JSONResponse:
    """503 `busy` with Retry-After, which the web client's outbox and an agent retry, rather than a 500 that says loam
    broke. Logged with the route, so the next one says where it happened.

    staff-engineer: no retry here. A retry inside the server would hold a request's thread for another busy_timeout
    and hide how often it happens; the log line counts it. If the log shows it often, find what holds the lock."""
    log.warning("SQLite busy on %s %s, answered 503: %s (%s)", request.method, request.url.path, exc, exc.sqlite_errorname)
    message = BUSY_SHORT if request.url.path.startswith("/ui/api/") else BUSY_MESSAGE  # your session's, as `budget` tells it
    return _error(503, "busy", message, {"Retry-After": "5"})  # about as long as SQLite waited (db.BUSY_TIMEOUT_MS)


def error_response(exc: ApiError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message, exc.headers, exc.extra)


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None, extra: dict | None = None) -> JSONResponse:
    return JSONResponse((extra or {}) | {"error": {"code": code, "message": message}}, status_code=status, headers=headers)


def install_gate(app: FastAPI, prefix: str, authorize: Callable[[Request], None]) -> None:
    """Run `authorize` on every path under `prefix` before routing; an ApiError it raises is the answer.

    staff-engineer: middleware, not a router dependency, because FastAPI parses (and can reject) the JSON body
    before dependencies run; a dependency would let an anonymous caller tell real routes (422) from unknown ones
    (401). Each gate keeps a router dependency that checks request.state as the fail-closed backstop.
    """

    @app.middleware("http")
    async def gate(request: Request, call_next):
        if request.url.path.startswith(prefix):
            try:
                await run_in_threadpool(authorize, request)
            except ApiError as exc:
                return error_response(exc)
            except sqlite3.OperationalError as exc:  # the app's exception handlers sit inside this middleware: they never see it
                if not is_busy(exc):
                    raise
                return busy_answer(request, exc)
        return await call_next(request)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return error_response(exc)

    @app.exception_handler(sqlite3.OperationalError)
    async def _busy(request: Request, exc: sqlite3.OperationalError):
        if not is_busy(exc):
            raise exc
        return busy_answer(request, exc)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return _error(404, "not_found", str(exc) or "Not found")

    @app.exception_handler(Invalid)
    async def _invalid(_: Request, exc: Invalid):
        return _error(422, "invalid", str(exc))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        return _error(422, "invalid", f"{where}: {first.get('msg', 'invalid request')}".strip(": "))

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        return _error(exc.status_code, "http_error", str(exc.detail))
