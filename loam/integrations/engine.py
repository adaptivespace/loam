"""One run of an integration, discovery, the secret test, and the write path.

Everything here runs in a worker thread with its own connection. A run resolves secrets, pulls each visible
source and applies the result in its own transaction, writes one sync-log row, and updates health. The
scheduler decides when runs happen; this module decides what one run does.
"""

import logging
import sqlite3
import threading
import traceback
from contextlib import closing
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx

from loam import agents, db, inbox
from loam.config import Settings
from loam.errors import NotFound
from loam.http import ApiError
from loam.integrations import core, highlighted, store
from loam.secrets import SecretAccessor, SecretError, SecretStore, Unavailable, scrub

log = logging.getLogger("loam")


@dataclass
class Env:
    """What the engine needs from the process: settings, the secret store, and (in tests) a fake transport. `web_transport`
    and `web_resolve` are the tests' fakes for the public web loam reads (Save, feeds: loam.reading_images.fetch_public)."""

    settings: Settings
    secrets: SecretStore
    transport: httpx.BaseTransport | None = None
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    web_transport: httpx.AsyncBaseTransport | None = None
    web_resolve: Callable | None = None
    # The scheduler's run locks (Scheduler.holding, set by the scheduler): a pull that writes into the library takes the
    # library's (`shelf`). None outside loam's server (the CLI): such a pull doesn't run there.
    holding: Callable | None = None

    def now(self) -> datetime:
        return self.clock()

    def connect(self) -> sqlite3.Connection:
        return db.connect(self.settings.db_path)


def window(now: datetime) -> core.Window:
    return core.Window(now - timedelta(days=core.WINDOW_BACK_DAYS), now + timedelta(days=core.WINDOW_AHEAD_DAYS))


def make_ctx(env: Env, integration: sqlite3.Row, warnings: list[str]) -> core.Ctx:
    kind = store.kind_of(integration)
    return core.Ctx(
        config=kind.Config.model_validate(store._loads(integration["config_json"], {})),
        secrets=SecretAccessor(env.secrets, store._loads(integration["secret_refs_json"], {})),
        http=core.HttpClient(env.transport),
        now=env.now(),
        timezone=env.settings.timezone,
        warn=lambda message: warnings.append(scrub(message)),
        workdir=core.workdir(env.settings.db_path, kind, integration["id"]),
        login=(lambda refused: kind.access(env, integration["id"], refused)) if callable(getattr(kind, "access", None)) else None,
    )


LIBRARY_WAIT = 20.0  # seconds a pull waits for the library's run lock, per document, before it stops till the next run
SHAPE = "document_with_highlights"


def shelf(env: Env, conn: sqlite3.Connection, cancelled: threading.Event | None = None) -> highlighted.Shelf:
    """Where a pull of the document-with-highlights shape puts what it brings (ADR 0036): the library's source,
    each document under the library's run lock."""
    from loam import periods, reading  # reading imports this module

    if env.holding is None:
        raise core.ConfigError("it brings documents into your library, so only loam's server runs it (it holds the library's lock)")
    source = reading.ensure_library(conn)
    now = env.now()
    busy = core.RetryableError("the library stayed busy with another write; the rest comes next run")
    return highlighted.Shelf(conn, source, lambda: env.holding(source["integration_id"], timeout=LIBRARY_WAIT, place="library", busy=busy),
                             now, periods.today(env.settings.timezone, now), cancelled)


def _classify(exc: BaseException) -> tuple[str, bool]:
    """(message, needs_attention) for anything an adapter or the secret store raised. A reply loam can't read
    (core.Unreadable: the remote changed what it answers) needs attention when loam's parser must change."""
    if isinstance(exc, (core.AuthError, core.ConfigError)):
        return str(exc), True
    if isinstance(exc, core.Unreadable):
        return str(exc), exc.attention
    if isinstance(exc, Unavailable):
        return f"secret store: {exc}", False
    if isinstance(exc, SecretError):
        return f"secret: {exc}", True
    if isinstance(exc, core.IntegrationError):
        return str(exc), False
    return f"unexpected error: {type(exc).__name__}", False


@dataclass
class RunResult:
    outcome: str  # ok | warning | error
    message: str | None
    counts: dict
    details: dict
    attention: bool = False


def run_integration(env: Env, integration_id: int, trigger: str, cancelled: threading.Event | None = None) -> RunResult | None:
    """Sync every visible source. Returns None when the run was cancelled (timed out) before it could
    record anything: a cancelled run never writes, so it can't race the next one."""
    cancelled = cancelled or threading.Event()
    warnings: list[str] = []
    counts = {"added": 0, "updated": 0, "deleted": 0, "unchanged": 0}
    behind = False
    per_source: list[dict] = []
    errors: list[tuple[str, bool]] = []
    wait: float | None = None  # the longest a remote asked us to wait (a 429's): the next run isn't sooner
    with closing(env.connect()) as conn:
        try:
            integration = store.get_integration(conn, integration_id)
        except NotFound:
            return None
        kind_cls = store.kind_of(integration)
        if not core.pulls(kind_cls):  # its items come pushed: there's nothing to run
            return None
        if getattr(kind_cls, "own_run", False) is True:  # a kind whose run is its own (core.check_kind): the Reader's mailbox writes into the library
            return kind_cls.run(env, integration_id, trigger, cancelled)
        kind = kind_cls()
        sources = store.list_sources(conn, integration_id, visible_only=True)
        ctx = None
        try:
            ctx = make_ctx(env, integration, warnings)  # secrets resolve lazily, inside the adapter's calls
            if SHAPE in core.shapes(kind_cls):  # its documents go into the library (ADR 0036): the shelf, under its lock
                ctx.shelf = shelf(env, conn, cancelled)
        except Exception as exc:  # a bad config can't even build a context
            errors.append(_classify(exc))
            ctx = None
        if ctx is not None:
            win = window(ctx.now)
            for source in sources:
                state = core.SourceState(source["remote_id"], source["cursor"], source["http_validator"])
                entry: dict = {"source": source["name"]}
                try:
                    result = kind.pull(ctx, state, win)
                    if cancelled.is_set():
                        return None
                    applied = store.apply_pull(conn, source, kind_cls, result, store.now_iso(env.now()))
                    behind = behind or result.behind
                    mirrored = 0 if result.not_modified or kind_cls.item_type != "event" else \
                        store.mirror_links(conn, source["id"], env.settings.timezone, agents.integration_principal(integration["id"]))
                    if mirrored:
                        entry["goals_retimed"] = mirrored  # linked goals took their event's new time
                    guarded = applied.pop("guarded", None)
                    for k in counts:
                        counts[k] += applied.get(k, 0)
                    entry.update(applied, not_modified=result.not_modified)
                    if guarded:
                        warnings.append(f"{source['name']}: {guarded}")
                        entry["guarded"] = guarded
                    if result.conflicts:  # shown as needing you until acknowledged; the sync itself goes on
                        shown = ", ".join(result.conflicts[:5]) + (f" and {len(result.conflicts) - 5} more" if len(result.conflicts) > 5 else "")
                        store.add_log(conn, integration_id, trigger=trigger, action="sync", outcome="conflict",
                                      message=f"{source['name']}: conflict markers in {shown}", details={"remote_keys": list(result.conflicts)})
                except Exception as exc:  # one source failing must not stop the others (per-source transactions)
                    message, attention = _classify(exc)
                    if not isinstance(exc, (core.IntegrationError, SecretError)):
                        log.error("Integration %s (%s): %s\n%s", integration_id, source["name"], message,
                                  scrub(traceback.format_exc(limit=5)))
                    entry["error"] = scrub(message)
                    errors.append((f"{source['name']}: {message}" if len(sources) > 1 else message, attention))
                    if getattr(exc, "retry_after", None) is not None:  # rate limited: the remote isn't asked again in this run
                        wait = max(wait or 0.0, core.wait_s(exc.retry_after) or 0.0)
                        per_source.append(entry)
                        break
                per_source.append(entry)
            if not sources:
                warnings.append("No visible sources; run Discover and pick one")
        if cancelled.is_set():
            return None
        if ctx is not None and ctx.shelf is not None:  # what it brought into the library, even when a later request failed
            for k in counts:
                counts[k] += ctx.shelf.counts.get(k, 0)
            if ctx.shelf.said:
                per_source.append({"library": ctx.shelf.said[:100]})
        attention = any(a for _, a in errors)
        if errors:
            outcome, message = "error", scrub("; ".join(m for m, _ in errors))
        elif warnings:
            outcome, message = "warning", scrub(warnings[0] if len(warnings) == 1 else f"{len(warnings)} warnings")
        else:
            outcome, message = "ok", None
        details = {"sources": per_source, "warnings": warnings}
        at = store.now_iso(env.now())
        store.add_log(conn, integration_id, trigger=trigger, action="sync", outcome=outcome, counts=counts, message=message, details=details, at=at)
        store.record_run(conn, integration_id, outcome=outcome, error=message, attention=attention, now=env.now(), soon=behind,
                         timezone=env.settings.timezone, wait=wait)
        log.info("Integration %s sync %s (%s): %s", integration_id, outcome, trigger, message or counts)
        return RunResult(outcome, message, counts, details, attention)


def record_timeout(env: Env, integration_id: int, trigger: str, seconds: float) -> None:
    """The scheduler gave up waiting: the run is logged as an error and retried with backoff."""
    message = f"timed out after {seconds:g} s"
    with closing(env.connect()) as conn:
        try:
            store.get_integration(conn, integration_id)
        except NotFound:
            return
        store.add_log(conn, integration_id, trigger=trigger, action="sync", outcome="error", message=message)
        store.record_run(conn, integration_id, outcome="error", error=message, attention=False, now=env.now(),
                         timezone=env.settings.timezone)
    log.warning("Integration %s sync %s", integration_id, message)


def discover(env: Env, conn: sqlite3.Connection, integration_id: int) -> list[sqlite3.Row]:
    """List the remote's sources and upsert them. Errors become 502 with a redacted message and a log row."""
    integration = store.get_integration(conn, integration_id)
    warnings: list[str] = []
    try:
        ctx = make_ctx(env, integration, warnings)
        found = store.kind_of(integration)().discover(ctx)
    except (core.IntegrationError, SecretError) as exc:
        message, _ = _classify(exc)
        store.add_log(conn, integration_id, trigger="manual", action="discover", outcome="error", message=message)
        raise ApiError(502, "remote", scrub(message)) from None
    sources = store.upsert_sources(conn, integration_id, found)
    store.add_log(conn, integration_id, trigger="manual", action="discover", outcome="warning" if warnings else "ok",
                  message=f"{len(found)} source{'s' if len(found) != 1 else ''} found" + (f"; {warnings[0]}" if warnings else ""),
                  details={"warnings": warnings} if warnings else None)
    return sources


def test_secrets(env: Env, conn: sqlite3.Connection, integration_id: int) -> dict:
    """Test: which secret references resolve, and for a kind that can check its connection (`check(ctx)`, e.g. email:
    "IMAP ok, 4 folders"), what it found, structural only. Values stay on the server, and every message is scrubbed."""
    integration = store.get_integration(conn, integration_id)
    accessor = SecretAccessor(env.secrets, store._loads(integration["secret_refs_json"], {}))
    checks = accessor.check()
    out = {"ok": all(c["found"] for c in checks.values()), "secrets": checks, "store": "infisical" if env.secrets.configured else "environment"}
    kind = store.kind_of(integration)
    if out["ok"] and callable(getattr(kind, "check", None)):
        found = kind().check(make_ctx(env, integration, []))
        out["checks"] = [{"ok": ok, "message": scrub(message)} for ok, message in found]
        out["ok"] = all(ok for ok, _ in found)
    return out


class Typed:
    """The secrets typed in with a connect (ADR 0062), for its check before anything is saved: what an adapter's
    `ctx.secrets.get(field)` answers, from them rather than from a reference."""

    def __init__(self, values: dict[str, str]):
        self._values = dict(values)

    def get(self, field: str) -> str:
        if field not in self._values:
            raise SecretError(f"no value for {field!r}")
        return self._values[field]


def try_connection(env: Env, kind: type, config: dict, values: dict[str, str]) -> list[core.SourceInfo]:
    """What the kind finds with this config and these values, before an integration or a secret exists: its discover, as
    Discover runs it, with the values typed in. Raises what discover raises; its messages name hosts, never values."""
    ctx = core.Ctx(config=kind.Config.model_validate(config), secrets=Typed(values), http=core.HttpClient(env.transport),
                   now=env.now(), timezone=env.settings.timezone, warn=lambda message: None)
    return kind().discover(ctx)


def writer_for(env: Env, conn: sqlite3.Connection, integration_id: int, source_id: int) -> core.Writer | None:
    """The gate applied to stored rows. None means 403, and the adapter is never built."""
    integration = store.get_integration(conn, integration_id)
    source = store.get_source(conn, integration_id, source_id)
    kind = store.kind_of(integration)
    state = core.SourceState(source["remote_id"], source["cursor"], source["http_validator"])
    return core.writer_for(kind, integration["permission"], source["permission_override"], lambda: make_ctx(env, integration, []), state)


def _short(fields: dict, keep: int = 2000) -> dict:
    """A write's fields as the sync log keeps them: long text (a note's body) cut to its start."""
    return {k: v[:keep] + "…" if isinstance(v, str) and len(v) > keep else v for k, v in fields.items()}


def perform_write(env: Env, conn: sqlite3.Connection, integration_id: int, source_id: int, op: core.WriteOp, principal: int,
                  *, mirror: bool = True, depth: int | None = None, what: str = "event", place: str = "calendar",
                  quiet: bool = False) -> dict:
    """Synchronous write-through (ADR 0003): gate → adapter → store the remote's version → log. On a conflict
    the remote wins: its version is stored and the rejected fields are logged for Re-apply. An item deleted at
    the remote is dropped here too (with its links) and answers 410; one the remote refuses for what it says answers
    422 (core.Refused). `mirror=False` when a goal's own change caused the write: the goal's transaction lands the
    same slot, so mirroring would only run ahead of it. `what` and `place` name the item and where it lives in the
    messages: an event in your calendar, a highlight in your library. `quiet` logs only a failure: a write made on
    every open of a document (the Reader's read mark) would push the sync history out of the log.

    A write to a calendar records `principal` as the event's last writer, and the title and description it wrote
    go to the inbox as `principal`'s mentions at the run depth `depth`; None when the text mirrors a goal's
    (time-blocks, a linked goal's rename), which is remembered without notifying anyone: the goal's own save did."""
    writer = writer_for(env, conn, integration_id, source_id)
    if writer is None:
        raise ApiError(403, "read_only", f"This {place} is read-only in loam")
    integration = store.get_integration(conn, integration_id)
    source = store.get_source(conn, integration_id, source_id)
    kind = store.kind_of(integration)
    events = kind.item_type == "event"
    try:
        written = writer(op)
    except core.Conflict as exc:
        if exc.gone:
            store.store_item(conn, source, kind, None, exc.remote_key)
            store.add_log(conn, integration_id, trigger="write", action="write", outcome="warning",
                          message=f"{source['name']}: the {what} was deleted in your {place}; your {op.action} wasn't applied")
            raise ApiError(410, "gone", f"This {what} was deleted in your {place}") from None
        if exc.remote is not None:
            store.store_item(conn, source, kind, exc.remote, exc.remote_key)
        store.add_log(conn, integration_id, trigger="write", action="write", outcome="conflict",
                      message=f"{source['name']}: the {what} changed in your {place}; your {op.action} wasn't applied",
                      details={"op": op.action, "remote_key": exc.remote_key, "rejected": _short(op.fields), "etag": exc.etag})
        raise ApiError(409, "conflict", f"This {what} changed in your {place}; your edit wasn't applied") from None
    except core.Refused as exc:  # the input's fault, not the integration's: logged, health untouched
        store.add_log(conn, integration_id, trigger="write", action="write", outcome="warning", message=f"{source['name']}: {exc}")
        raise ApiError(422, "remote_refused", scrub(str(exc))) from None
    except (core.IntegrationError, SecretError) as exc:
        message, _ = _classify(exc)
        store.add_log(conn, integration_id, trigger="write", action="write", outcome="error", message=f"{source['name']}: {message}")
        raise ApiError(502, "remote", scrub(message)) from None
    with db.write(conn):  # the remote's version, its writer and the mentions in it land together
        if written.item is not None or not written.existed:  # nothing written and nothing to show: the stored item stands
            store.store_item(conn, source, kind, written.item, written.remote_key)
        for key in written.removed:
            store.store_item(conn, source, kind, None, key)
        for item in written.also:
            store.store_item(conn, source, kind, item, item.remote_key)
        store.store_cursor(conn, source_id, written)
        uid = written.item and (written.item.data.get("uid") or written.remote_key)
        # A create that found the event there wrote nothing, unless it's this writer's own retry (its first answer was lost).
        if events and written.item is not None and (not written.existed or store.writer(conn, source_id, uid) == principal):
            store.wrote(conn, source_id, uid, principal)
            texts = {ref: op.fields[field] or "" for ref, field in (("title", "title"), ("description", "description")) if field in op.fields}
            row = conn.execute("SELECT id FROM item WHERE source_id = ? AND remote_key = ?", (source_id, written.remote_key)).fetchone()
            if texts and row is not None:
                inbox.event_written(conn, principal, depth, source_id, uid, row["id"], texts)
    if mirror and events:
        store.mirror_links(conn, source_id, env.settings.timezone, principal)
    if not quiet:
        store.add_log(conn, integration_id, trigger="write", action="write", outcome="ok",
                      message=f"{source['name']}: {op.action}", details={"remote_key": written.remote_key}, by=principal)
    return {"remote_key": written.remote_key, "etag": written.etag}
