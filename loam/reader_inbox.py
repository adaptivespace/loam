"""The Reader's mailbox (ADR 0027): a mailbox of its own, used for nothing else, set in the Reader's settings. Each mail
in its folder becomes a document in loam's library (loam.reading.add_document), and is then deleted. It's an
integration of the `reader-inbox` kind (loam.integrations.reader_inbox: IMAP and reading a mail), never listed in
Settings → Sources and never a channel; the engine schedules it like any source and hands its run to `run` here.

A run, under the integration's run lock:
1. **The wrong mailbox is guarded against.** A mailbox (its user, host and folder: `reader_inbox.mailbox`) loam
   hasn't been told it may empty is only counted, read-only, and nothing is imported or deleted until you confirm in
   the Reader's settings that its N mails may be imported and deleted (`confirm`, only once it was counted). Changing the
   host, user or folder asks again: a confirmation is for one mailbox, and is dropped when it changes.
2. **Then each mail, oldest first**, as many as RUN_BUDGET allows: read (loam.integrations.reader_inbox
   .newsletter); its document committed, unless one of the same mail (`message_id`, a hash of it) is in the library
   already; then, the batch's documents committed, its mails are deleted. So a crash between the two leaves the mail,
   and the next run finds its document and only deletes it. A mail that can't become a document stays where it is and
   is listed with why (`reader_inbox_failed`, at most FAILED_KEEP), and is tried again a day later. A mail another
   client marked deleted is the folder's like any. Without UIDPLUS, one of those that can't become a document holds
   back the expunge; the Reader's settings names it (`held`), to be deleted in your mail client.

A Substack mail comes in as its post alone (loam.integrations.html.substack_post).

A run logs only when something happened: mails imported, deleted or failed, a mailbox to confirm, or an error. Everything a mail says is the sender's: data in the library like any document's,
read by agents only through `reading`. Nothing here makes an inbox item, a run or a mention, and nothing wakes anyone.
"""

import logging
import sqlite3
import threading
import time
from contextlib import closing
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StringConstraints, ValidationError

from loam import auth, db, reading, secrets_api
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db
from loam.integrations import api as integrations_api, core, engine, imap_smtp, mail_auth, store
from loam.integrations import reader_inbox as kind
from loam.secrets import SecretError, log_changes, scrub

log = logging.getLogger("loam")

KIND = kind.ReaderInbox.name
NAME = "Reader inbox"
RUN_BUDGET = 60.0  # seconds of fetching per run; the scheduler gives a run 120 s
FAILED_KEEP, FAILED_SHOWN = 200, 50
RETRY_FAILED = timedelta(days=1)
HEADERS = 16_384  # bytes of a mail fetched to name it


def _row(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM integration WHERE kind = ?", (KIND,)).fetchone()


def _state(conn: sqlite3.Connection, integration_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM reader_inbox WHERE integration_id = ?", (integration_id,)).fetchone()


def _config(integration: sqlite3.Row) -> dict:
    return store._loads(integration["config_json"], {})


def state_of(conn: sqlite3.Connection, integration: sqlite3.Row) -> tuple[str, sqlite3.Row | None]:
    """(where it is, its row): `new` (not counted yet), `confirm` (counted, waiting for you) or `importing`."""
    row = _state(conn, integration["id"])
    if row is None or row["mailbox"] != kind.mailbox_key(_config(integration)) or not row["counted_at"]:
        return "new", None
    if not row["confirmed_at"]:
        return "confirm", row
    return "importing", row


# --- a run --------------------------------------------------------------------------------------------------------------


class _Run:
    def __init__(self, conn: sqlite3.Connection, integration_id: int, ctx: core.Ctx, cancelled: threading.Event):
        self.conn, self.id, self.ctx, self.cancelled = conn, integration_id, ctx, cancelled
        self.counts = {"imported": 0, "deleted": 0, "failed": 0}
        self.said: list[str] = []  # what the log says, when anything
        self.behind = False
        self.held: str | None = None  # without UIDPLUS: the mails another client marked deleted, holding back the expunge

    def go(self) -> bool:
        """The run; False when it was cancelled (timed out) before it could finish."""
        key = kind.mailbox_key(self.ctx.config)
        row = _state(self.conn, self.id)
        if row is None or row["mailbox"] != key:  # a new mailbox: whatever was confirmed was for another
            with db.write(self.conn):
                self.conn.execute("DELETE FROM reader_inbox_failed WHERE integration_id = ?", (self.id,))
                self.conn.execute("INSERT INTO reader_inbox (integration_id, mailbox, at) VALUES (?, ?, ?) ON CONFLICT (integration_id) DO UPDATE"
                                  " SET mailbox = excluded.mailbox, counted = 0, counted_at = NULL, confirmed_at = NULL, held = NULL,"
                                  " at = excluded.at",
                                  (self.id, key, store.now_iso(self.ctx.now)))
            row = _state(self.conn, self.id)
            fresh = True
        else:
            fresh = False
        with kind.session(self.ctx) as box:
            raw = box.find(self.ctx.config.folder)
            if not row["confirmed_at"]:
                count = box.examine(raw).exists  # read-only: nothing changes
                self._counted(count, row, fresh)
                return True
            folder = box.examine(raw, select=True)
            self._remember(counted=folder.exists, counted_at=store.now_iso(self.ctx.now))
            return self._import(box, folder)

    def _remember(self, **sets) -> None:
        with db.write(self.conn):
            self.conn.execute(f"UPDATE reader_inbox SET {', '.join(f'{c} = ?' for c in sets)}, at = ? WHERE integration_id = ?",
                              (*sets.values(), store.now_iso(self.ctx.now), self.id))

    def _counted(self, count: int, row: sqlite3.Row, fresh: bool) -> None:
        folder = self.ctx.config.folder
        if fresh or not row["counted_at"] or row["counted"] != count:
            self.said.append(f"{count} mail{'' if count == 1 else 's'} in {folder}: confirm in the Reader's settings before loam imports and deletes them")
        self._remember(counted=count, counted_at=store.now_iso(self.ctx.now))

    def _import(self, box: kind.Mailbox, folder: imap_smtp.Folder) -> bool:
        uids = box.search("ALL")
        now = self.ctx.now
        keys = {f"{folder.uidvalidity}:{u}": u for u in uids}
        with db.write(self.conn):  # a failed mail that left the folder (you deleted or moved it) leaves the list
            for r in self.conn.execute("SELECT id, uid FROM reader_inbox_failed WHERE integration_id = ?", (self.id,)).fetchall():
                if r["uid"] not in keys:
                    self.conn.execute("DELETE FROM reader_inbox_failed WHERE id = ?", (r["id"],))
        recent = {r["uid"] for r in self.conn.execute("SELECT uid FROM reader_inbox_failed WHERE integration_id = ? AND at > ?",
                                                      (self.id, store.now_iso(now - RETRY_FAILED)))}
        todo = sorted(u for k, u in keys.items() if k not in recent)
        meta = box.sizes(todo) if todo else {}
        pending = [u for u in todo if u in meta]  # one expunged meanwhile is simply gone
        ours: set[int] = set()  # in the library: what may be expunged
        deadline, started = time.monotonic() + RUN_BUDGET, False
        while pending and not (started and time.monotonic() > deadline):  # at least a batch, so every run gets further
            started = True
            batch, size = [], 0
            while pending and len(batch) < imap_smtp.BATCH_COUNT and not (batch and size + min(meta[pending[0]][0], imap_smtp.MAX_MESSAGE) > imap_smtp.BATCH_BYTES):
                size += min(meta[pending[0]][0], imap_smtp.MAX_MESSAGE)
                batch.append(pending.pop(0))
            whole = [u for u in batch if meta[u][0] <= imap_smtp.MAX_MESSAGE]
            raws = box.bodies(whole) if whole else {}
            stored: list[int] = []
            for u in batch:
                uid = f"{folder.uidvalidity}:{u}"
                if u not in whole:
                    head = box.bodies([u], partial=imap_smtp.PARTIAL).get(u) or b""
                    self._failed(uid, head, f"it's larger than {imap_smtp.MAX_MESSAGE // (1024 * 1024)} MB")
                    continue
                if u not in raws:
                    continue
                try:
                    mail = kind.newsletter(raws[u], meta[u][1] or now, now)
                except kind.Unreadable as exc:
                    self._failed(uid, raws[u], str(exc))
                    continue
                except Exception as exc:  # a bug reading one mail fails that mail, never the ones after it
                    log.warning("Reader inbox %s: reading mail %s failed (%s)", self.id, uid, type(exc).__name__)
                    self._failed(uid, raws[u], "loam couldn't read this mail")
                    continue
                try:
                    with db.write(self.conn):
                        if not reading.has_message(self.conn, mail.key):
                            reading.add_document(self.conn, now, saved_at=mail.saved_at, title=mail.title, html=mail.html, author=mail.author,
                                                 site_name=mail.site_name, url=mail.url, category="email", message_id=mail.key,
                                                 sender=mail.sender, unsubscribe=mail.unsubscribe)
                            self.counts["imported"] += 1
                        self.conn.execute("DELETE FROM reader_inbox_failed WHERE integration_id = ? AND uid = ?", (self.id, uid))
                except Invalid as exc:  # the library refused this one: it stays, listed
                    self._failed(uid, raws[u], str(exc))
                    continue
                stored.append(u)
            ours.update(stored)
            if stored:  # their documents are committed: only now do the mails go
                if others := box.delete(stored, ours):
                    self.held = self._holding(box, others)
                else:
                    self.held = None  # expunged: what held them back earlier in the run is gone
                    self.counts["deleted"] += len(stored)
            if self.cancelled.is_set():
                return False
        self.behind = bool(pending)
        self._remember(held=self.held)
        if self.held:
            self.said.append(self.held)
        return True

    def _holding(self, box: kind.Mailbox, uids: set[int]) -> str:
        """What the Reader's settings says while mails another client marked deleted, and that can't come into the Reader,
        hold back the expunge: which they are, and what to do."""
        named = []
        for u in sorted(uids)[:3]:
            subject, _, date = kind.headers(box.bodies([u], partial=HEADERS).get(u) or b"")
            named.append(f"“{subject or '(no subject)'}”" + (f" of {date}" if date else ""))
        more = f" and {len(uids) - 3} more" if len(uids) > 3 else ""
        return (f"Mails loam stored stay marked deleted, not expunged: {', '.join(named)}{more} in {self.ctx.config.folder} is marked"
                " deleted by another mail client and can't come into the Reader, and without UIDPLUS the server would expunge it"
                " with them. Delete it in your mail client; the next look expunges the rest")

    def _failed(self, uid: str, raw: bytes, reason: str) -> None:
        subject, sender, _ = kind.headers(raw)
        at = store.now_iso(self.ctx.now)
        with db.write(self.conn):
            self.conn.execute("INSERT INTO reader_inbox_failed (integration_id, uid, subject, sender, reason, at) VALUES (?, ?, ?, ?, ?, ?)"
                              " ON CONFLICT (integration_id, uid) DO UPDATE SET reason = excluded.reason, at = excluded.at",
                              (self.id, uid, (subject or "")[:300] or None, (sender or "")[:320] or None, reason, at))
            self.conn.execute("DELETE FROM reader_inbox_failed WHERE integration_id = ? AND id NOT IN"
                              " (SELECT id FROM reader_inbox_failed WHERE integration_id = ? ORDER BY at DESC, id DESC LIMIT ?)",
                              (self.id, self.id, FAILED_KEEP))
        self.counts["failed"] += 1


def run(env: engine.Env, integration_id: int, trigger: str, cancelled: threading.Event | None = None) -> engine.RunResult | None:
    """One run of the inbox (engine.run_integration hands it here). None when it was cancelled (timed out) mid-way."""
    cancelled = cancelled or threading.Event()
    with closing(env.connect()) as conn:
        try:
            integration = store.get_integration(conn, integration_id)
        except NotFound:
            return None
        warnings: list[str] = []
        attention, error, work = False, None, None
        try:
            work = _Run(conn, integration_id, engine.make_ctx(env, integration, warnings), cancelled)
            if not work.go():
                return None
        except Exception as exc:
            error, attention = engine._classify(exc)
            if not isinstance(exc, (core.IntegrationError, SecretError)):
                log.exception("Reader inbox %s: %s", integration_id, error)
        counts = work.counts if work else {"imported": 0, "deleted": 0, "failed": 0}
        if error:
            outcome, message = "error", scrub(error)
        else:
            done = [f"{n} {what}" for what, n in counts.items() if n]
            outcome = "warning" if counts["failed"] or work.held else "ok"
            message = scrub("; ".join([", ".join(done)] * bool(done) + work.said)) or None
        if message:  # a run that found nothing to do says nothing: the log isn't filled while it waits
            store.add_log(conn, integration_id, trigger=trigger, action="sync", outcome=outcome, counts=counts, message=message,
                          at=store.now_iso(env.now()))
        store.record_run(conn, integration_id, outcome=outcome, error=message if error else None, attention=attention, now=env.now(),
                         soon=bool(work and work.behind), timezone=env.settings.timezone)
        return engine.RunResult(outcome, message, counts, {}, attention)


# --- HTTP: the Reader's settings (/ui/api only: yours alone) ---------------------------------------------------------------

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InboxIn(_Body):
    config: dict
    secret_refs: dict[str, str]
    code: auth.Code = ""  # a fresh 6-digit code, when it's set or changes where it signs in (ADR 0061)


class Confirm(_Body):
    mailbox: Annotated[str, StringConstraints(min_length=1, max_length=1000)]


def inbox_json(conn: sqlite3.Connection, request: Request, g: sqlite3.Row) -> dict:
    state, row = state_of(conn, g)
    counted = row["counted"] if row else None
    message = {"new": "loam hasn't looked in this mailbox yet.",
               "confirm": f"{counted} mail{'' if counted == 1 else 's'} will be imported and deleted.",
               "importing": "Each mail becomes a document in your Reader, then is deleted from the mailbox."}[state]
    failed = conn.execute("SELECT subject, sender, reason, at FROM reader_inbox_failed WHERE integration_id = ? ORDER BY at DESC, id DESC LIMIT ?",
                          (g["id"], FAILED_SHOWN)).fetchall()
    return {"id": g["id"], "config": _config(g), "secret_refs": store._loads(g["secret_refs_json"], {}),
            "mailbox": kind.mailbox_name(_config(g)), "state": state, "mails": counted, "counted_at": row["counted_at"] if row else None,
            "message": message, "held": row["held"] if row else None, "health": g["health"],
            "syncing": request.app.state.scheduler.is_running(g["id"]), "last_run_at": g["last_run_at"], "last_success_at": g["last_success_at"],
            "last_error": g["last_error"], "next_run_at": g["next_run_at"], "failed": [dict(r) for r in failed],
            "failed_total": conn.execute("SELECT COUNT(*) FROM reader_inbox_failed WHERE integration_id = ?", (g["id"],)).fetchone()[0]}


def _found(conn: sqlite3.Connection) -> sqlite3.Row:
    g = _row(conn)
    if g is None:
        raise NotFound("The Reader has no inbox")
    return g


def _start(request: Request, integration_id: int) -> bool:
    return request.app.state.scheduler.spawn_from_thread(request.app.state.loop, integration_id, "manual")


@owner_router.get("/reading/inbox")
def get_inbox(conn: Conn, request: Request) -> dict:
    g = _row(conn)
    return {"inbox": inbox_json(conn, request, g) if g else None}


@owner_router.put("/reading/inbox")
def put_inbox(conn: Conn, request: Request, session: auth.Session, body: InboxIn) -> dict:
    """Set the inbox, or change it. A change of host, user or folder is another mailbox: you're asked again. Setting it,
    or changing where it signs in, needs a fresh 6-digit code (secrets_api's gate)."""
    g = _row(conn)
    if g is None:
        g = secrets_api.gated_create(conn, request, session, body.code, KIND, body.config, body.secret_refs,
                                     lambda: _make(conn, body.config, body.secret_refs))
    else:
        iid, connection = g["id"], {"config": body.config, "secret_refs": body.secret_refs}
        g = secrets_api.gated_update(conn, request, session, body.code, iid, connection, lambda: _change(conn, iid, body))
    _start(request, g["id"])  # it's counted at once (busy: the next tick)
    return inbox_json(conn, request, store.get_integration(conn, g["id"]))


def _make(conn: sqlite3.Connection, config: dict, refs: dict) -> sqlite3.Row:
    """In the gate's write: the inbox made, and switched on."""
    g = store.create_integration(conn, kind=KIND, name=NAME, permission="read", default_tags=[], config=config, secret_refs=refs)
    return store.update_integration(conn, g["id"], {"enabled": True})


def _change(conn: sqlite3.Connection, integration_id: int, body: InboxIn) -> sqlite3.Row:
    """In the gate's write: the inbox changed and switched on; another mailbox's counts and failures forgotten."""
    g = store.update_integration(conn, integration_id, {"config": body.config, "secret_refs": body.secret_refs, "enabled": True})
    if conn.execute("DELETE FROM reader_inbox WHERE integration_id = ? AND mailbox != ?", (g["id"], kind.mailbox_key(_config(g)))).rowcount:
        conn.execute("DELETE FROM reader_inbox_failed WHERE integration_id = ?", (g["id"],))  # another mailbox's
    return g


# Settings → Setup's "The Reader's mailbox" (ADR 0062): a mailbox of its own that newsletters are sent to.
CONNECT = integrations_api.Connectable(
    name=NAME, secrets=("imap_password",), labels={"imap_password": "The password"},
    refused="The username or password was refused. If your provider has app passwords, make one for loam and use it here.",
    not_found="loam reached that server, but couldn't open the mailbox's inbox there. Check the server's address, or try again later.",
    bad_config={"address": "The address: that isn't one. It looks like reader@example.org",
                "imap_host": "The address of its mail server looks like imap.example.org, with nothing in front of it",
                "user": "The username: loam takes one without spaces, at most 320 characters"})


def _exists() -> ApiError:
    return ApiError(409, "exists", "The Reader has an inbox already. Change or remove it in the Reader's settings")


class InboxConnect(_Body):
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)]
    server: Annotated[str, StringConstraints(strip_whitespace=True, max_length=260)]  # imap.example.org, or with :port
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] = ""  # empty: the address
    password: SecretStr  # saved in loam's store under a name loam picks, never in the config
    code: auth.Code = ""  # a fresh 6-digit code: always, as it saves a secret


@owner_router.post("/reading/inbox/connect", status_code=201)
def connect_inbox(conn: Conn, request: Request, session: auth.Session, body: InboxConnect) -> dict:
    """Settings → Setup's "The Reader's mailbox" (ADR 0062): the mailbox and its password, for one fresh code,
    the login and its inbox tried first (secrets_api.gated_connect has the order). Over IMAP with TLS from the start, port
    993 unless the server's address says another; the login is the username, else the address, as typed (a server may
    tell Sam@ from sam@), and is config. Its INBOX, switched on, and looked at at once: counted only, as any inbox newly
    set is, until you confirm in the Reader's settings that its mails may be imported and deleted. One only: 409 while the
    Reader has one, before the lockout and the code, and again in the write for one made meanwhile."""
    if not mail_auth.ADDRESS.match(body.address.lower()):
        raise Invalid(CONNECT.bad_config["address"])
    host, colon, port = body.server.partition(":")
    try:
        config = kind.ReaderInboxConfig.model_validate({"imap_host": host, "imap_port": port if colon else 993, "imap_tls": "tls",
                                                         "user": body.username or body.address}).model_dump()
    except ValidationError as exc:
        where = str((exc.errors()[0].get("loc") or ("",))[0])
        raise Invalid(CONNECT.bad_config.get(where, CONNECT.bad_config["imap_host"])) from None  # a port: the server's
    if _row(conn) is not None:
        raise _exists()
    values = {"imap_password": body.password.get_secret_value()}

    def create(refs: dict[str, str], found: list) -> sqlite3.Row:
        if _row(conn) is not None:  # made meanwhile: refused in the write, which rolls back with the code's claim
            raise _exists()
        return _make(conn, config, refs)

    g = secrets_api.gated_connect(conn, request, session, body.code, KIND, config, values, CONNECT.labels,
                                  lambda: integrations_api.tried(conn, request, kind.ReaderInbox, CONNECT, config, values), create)
    _start(request, g["id"])  # it's counted at once (busy: the next tick)
    return inbox_json(conn, request, store.get_integration(conn, g["id"]))


@owner_router.delete("/reading/inbox", status_code=204)
def delete_inbox(conn: Conn, request: Request, session: auth.Session) -> Response:
    """The inbox goes; the documents it made stay in the library, and the mail left in the mailbox stays there. The secret
    loam named for it when Settings → Setup connected it goes too, in the same write, audited (ADR 0062)."""
    g, ip = _found(conn), auth.client_ip(request)
    with request.app.state.scheduler.holding(g["id"], place="Reader's mailbox"), db.write(conn):
        store.delete_integration(conn, g["id"])
        forgotten = secrets_api.forget_connected(conn, g, ip, session["id_hash"][:16])
    log_changes(forgotten, ip)
    return Response(status_code=204)


@owner_router.post("/reading/inbox/test")
def test_inbox(conn: Conn, request: Request) -> dict:
    """Logs in and counts the folder's mails; changes nothing."""
    return engine.test_secrets(request.app.state.integrations, conn, _found(conn)["id"])


@owner_router.post("/reading/inbox/confirm")
def confirm_inbox(conn: Conn, request: Request, body: Confirm) -> dict:
    """Yes, this mailbox's mail may be imported and deleted: the one you were shown, counted, and still the inbox."""
    g = _found(conn)
    with db.write(conn):
        row = _state(conn, g["id"])
        if row is None or row["mailbox"] != kind.mailbox_key(_config(g)) or not row["counted_at"]:
            raise ApiError(409, "not_counted", "loam hasn't counted this mailbox's mails yet; look at it first")
        if body.mailbox != kind.mailbox_name(_config(g)):
            raise ApiError(409, "changed", "The inbox isn't the mailbox you confirmed any more; look at it again")
        conn.execute("UPDATE reader_inbox SET confirmed_at = coalesce(confirmed_at, ?) WHERE integration_id = ?",
                     (store.now_iso(request.app.state.integrations.now()), g["id"]))
    _start(request, g["id"])
    return inbox_json(conn, request, store.get_integration(conn, g["id"]))


@owner_router.post("/reading/inbox/sync", status_code=202)
def sync_inbox(conn: Conn, request: Request) -> dict:
    """Look in the mailbox now (the Reader's Check mail). 409 while a run is busy."""
    if not _start(request, _found(conn)["id"]):
        raise ApiError(409, "busy", "The inbox is being looked at already")
    return {"status": "started"}
