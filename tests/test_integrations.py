"""Integration core (ADR 0003): the contract suite over every kind in KINDS, the permission matrix, the
engine (isolation, timeouts, locks, backoff, per-source transactions, the empty-snapshot guard), the owner
routes, /events and links. Fake remotes stand in for the real ones."""

import asyncio
import concurrent.futures
import re
import threading
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from fake_vault import VaultRemote
from loam import db, secrets
from loam.integrations import core, engine, store
from loam.integrations.scheduler import Scheduler
from loam.agents import OWNER_ID as ME

FIXTURE = (Path(__file__).parent / "fixtures" / "outlook_synthetic.ics").read_text()
INT = "/ui/api/integrations"
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
SECRET_URL = "https://outlook.office365.com/owa/calendar/abc123/calendar.ics?token=SUPERSECRET-value-42"


def drive(app, coro, timeout=15):
    """Run a coroutine on the app's own event loop (the one the scheduler uses) from the test thread."""
    return asyncio.run_coroutine_threadsafe(coro, app.state.loop).result(timeout=timeout)


def wait_until(check, timeout=10.0):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting")
        time.sleep(0.02)


async def until(check, timeout=10.0):
    """wait_until on the event loop: the loop goes on while it waits."""
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting")
        await asyncio.sleep(0.01)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture(autouse=True)
def fixed_clock(app):
    app.state.integrations.clock = lambda: NOW


# --- fake remotes: one per kind, so the same suite runs for every entry in KINDS -----------------------------------------


def without(text: str, uid: str) -> str:
    start = text.index(f"BEGIN:VEVENT\nUID:{uid}\n")
    return text[:start] + text[text.index("END:VEVENT\n", start) + len("END:VEVENT\n"):]


class IcsRemote:
    """A mutable published feed behind httpx.MockTransport. The URL is the secret; the host is ignored."""

    def __init__(self, monkeypatch):
        self.text = without(FIXTURE, "narnia")  # the unknown-timezone case is the ICS suite's; here every run is clean
        self.status = 200
        self.etag = None
        self.fail: Exception | None = None
        self.calls = 0
        monkeypatch.setenv("TEST_ICS_URL", SECRET_URL)
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.fail:
            raise self.fail
        if self.etag and request.headers.get("if-none-match") == self.etag:
            return httpx.Response(304)
        headers = {"ETag": self.etag} if self.etag else {}
        return httpx.Response(self.status, text=self.text if self.status == 200 else "", headers=headers)

    body = {"kind": "ics", "config": {}, "secret_refs": {"url": "TEST_ICS_URL"}}
    a_key = "mauritius-call"  # an item that exists in the initial pull

    def edit(self):
        self.text = self.text.replace("SUMMARY:Port Louis call", "SUMMARY:Port Louis call (renamed)")

    def delete(self):
        self.text = without(self.text, self.a_key)

    def empty(self):
        self.text = "BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n"

    def timeout(self):
        self.fail = httpx.ReadTimeout("slow")

    def server_error(self):
        self.status = 500

    def unauthorized(self):
        self.status = 401

    @property
    def secret_values(self):
        return [SECRET_URL, "SUPERSECRET-value-42", "/owa/calendar/abc123"]


CALDAV_USER, CALDAV_PASSWORD = "owner@example.org", "app-password-SECRET-77"


def caldav_event(uid: str, summary: str, start: str, end: str, extra: str = "") -> str:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\n"
            f"UID:{uid}\r\nDTSTAMP:20261001T000000Z\r\nDTSTART:{start}\r\nDTEND:{end}\r\nSUMMARY:{summary}\r\n{extra}"
            "END:VEVENT\r\nEND:VCALENDAR\r\n")


class CalDavRemote:
    """A real CalDAV server (Radicale, in-process through httpx.WSGITransport) with one calendar, plus switches
    that make it time out, fail or refuse the credentials. Edits go straight to the server, as another client would."""

    def __init__(self, monkeypatch):
        import tempfile
        import radicale
        from radicale import config
        conf = config.load()
        conf.update({"storage": {"filesystem_folder": tempfile.mkdtemp(prefix="radicale-")},
                     "auth": {"type": "none"}, "rights": {"type": "owner_only"}, "logging": {"level": "warning"}}, "test", privileged=True)
        self._wsgi = httpx.WSGITransport(app=radicale.Application(conf))
        self.fail: Exception | None = None
        self.status = 200
        self.calls = 0
        monkeypatch.setenv("TEST_CALDAV_USER", CALDAV_USER)
        monkeypatch.setenv("TEST_CALDAV_PASSWORD", CALDAV_PASSWORD)
        self.transport = httpx.MockTransport(self._handle)
        self.client = httpx.Client(transport=self._wsgi, base_url="https://dav.test", auth=(CALDAV_USER, CALDAV_PASSWORD))
        self.calendar = f"/{CALDAV_USER}/work/"
        made = self.client.request("MKCALENDAR", self.calendar, content=(
            '<?xml version="1.0"?><C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:I="http://apple.com/ns/ical/">'
            "<D:set><D:prop><D:displayname>Work</D:displayname><I:calendar-color>#138A8AFF</I:calendar-color></D:prop></D:set></C:mkcalendar>"))
        assert made.status_code == 201, made.text
        self.put("standup", caldav_event("standup", "Standup", "20261021T070000Z", "20261021T071500Z"))
        self.put("review", caldav_event("review", "Weekly review", "20261019T150000Z", "20261019T160000Z", "RRULE:FREQ=WEEKLY;COUNT=6\r\n"))
        self.put("offsite", caldav_event("offsite", "Offsite", "20261022", "20261023").replace("DTSTART:2026", "DTSTART;VALUE=DATE:2026").replace("DTEND:2026", "DTEND;VALUE=DATE:2026"))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.fail:
            raise self.fail
        if self.status != 200:
            return httpx.Response(self.status)
        return self._wsgi.handle_request(request)

    def put(self, uid: str, text: str) -> None:
        assert self.client.put(f"{self.calendar}{uid}.ics", content=text, headers={"Content-Type": "text/calendar"}).status_code in (201, 204)

    body = {"kind": "caldav", "config": {"url": "https://dav.test/"}, "secret_refs": {"username": "TEST_CALDAV_USER", "password": "TEST_CALDAV_PASSWORD"}}
    a_key = "standup"

    def edit(self):
        self.put("standup", caldav_event("standup", "Standup (moved)", "20261021T080000Z", "20261021T081500Z"))

    def delete(self):
        assert self.client.delete(f"{self.calendar}standup.ics").status_code in (200, 204)

    def empty(self):
        for uid in ("standup", "review", "offsite"):
            self.client.delete(f"{self.calendar}{uid}.ics")

    def timeout(self):
        self.fail = httpx.ReadTimeout("slow")

    def server_error(self):
        self.status = 500

    def unauthorized(self):
        self.status = 401

    @property
    def secret_values(self):
        return [CALDAV_PASSWORD]


REMOTES = {"ics": IcsRemote, "caldav": CalDavRemote, "vault": VaultRemote}


# Channels: test_gateway, test_inbound. The Reader's library has no remote: test_library. Its inbox runs as a whole
# and is set in the Reader's settings: test_reader_inbox.
SOURCES = sorted(name for name, kind in core.KINDS.items() if core.in_sources(kind))
# Memory brings no items (tests/test_memory.py), and neither does GitHub yet (tests/test_github.py: its sync is a health
# check until a later change). Granola never deletes a meeting, and its login is held, not a secret
# reference: tests/test_granola.py runs this suite's checks that apply to it against tests/fake_granola.py. A kind loam
# doesn't pull (Kindle's, pushed) is held to the kit's push contract instead (tests/kit.py, tests/test_kindle.py), and
# one that pulls into the document-with-highlights shape (Snipd's) to its pull contract (tests/test_snipd.py).
SYNCED = [name for name in SOURCES if name not in ("honcho", "granola", "github") and core.pulls(core.KINDS[name])
          and "document_with_highlights" not in core.shapes(core.KINDS[name])]


@pytest.fixture(params=SYNCED)
def remote(request, monkeypatch, app):
    assert request.param in REMOTES, f"add a fake remote for the {request.param} kind to tests/test_integrations.py"
    r = REMOTES[request.param](monkeypatch)
    app.state.integrations.transport = r.transport
    return r


@pytest.fixture
def integration(owner, remote, app):
    """A read integration of the kind under test, discovered, enabled and its first sync done."""
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Work", "permission": "read", "default_tags": ["work"]})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())  # enabling starts the first sync at once
    for _ in range(getattr(remote, "first_sync_runs", 1) - 1):  # the rest of a first sync too big for one run
        sync(app, iid)
    return iid


def sync(app, iid, trigger="manual"):
    drive(app, app.state.scheduler.wait_idle())
    assert drive(app, app.state.scheduler.run_now(iid, trigger))


def detail(owner, iid):
    return owner.get(f"{INT}/{iid}").json()


def last_log(owner, iid):
    return detail(owner, iid)["log"][0]


# --- the contract suite --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(core.KINDS))
def test_declarations_are_valid(kind):
    core.check_kind(core.KINDS[kind])
    assert core.KINDS[kind].name == kind


def test_discover_ids_are_stable(owner, remote, integration):
    first = [s["remote_id"] for s in detail(owner, integration)["sources"]]
    owner.post(f"{INT}/{integration}/discover")
    assert [s["remote_id"] for s in detail(owner, integration)["sources"]] == first and first


def test_pulling_twice_unchanged_gives_no_changes(app, owner, remote, integration):
    first = last_log(owner, integration)  # the sync that enabling started
    assert first["outcome"] == "ok" and first["counts"]["added"] > 0 and first["counts"]["deleted"] == 0
    sync(app, integration)
    second = last_log(owner, integration)
    assert second["counts"]["added"] == second["counts"]["updated"] == second["counts"]["deleted"] == 0
    if core.KINDS[remote.body["kind"]].sync_mode == "snapshot":  # a delta brings only what changed: here, nothing
        assert second["counts"]["unchanged"] == first["counts"]["added"]


def test_a_remote_edit_is_an_update_and_a_remote_delete_removes_the_item(app, owner, remote, integration, conn):
    before = conn.execute("SELECT title FROM item WHERE remote_key = ?", (remote.a_key,)).fetchone()["title"]
    remote.edit()
    sync(app, integration)
    assert last_log(owner, integration)["counts"]["updated"] == 1
    assert conn.execute("SELECT title FROM item WHERE remote_key = ?", (remote.a_key,)).fetchone()["title"] != before
    remote.delete()
    sync(app, integration)
    assert last_log(owner, integration)["counts"]["deleted"] == getattr(remote, "deleted_per_item", 1)
    assert conn.execute("SELECT 1 FROM item WHERE remote_key = ?", (remote.a_key,)).fetchone() is None


def test_an_empty_snapshot_keeps_the_stored_items_and_warns(app, owner, remote, integration, conn):
    if core.KINDS[remote.body["kind"]].sync_mode != "snapshot":
        pytest.skip("delta kinds carry explicit deletes")
    sync(app, integration)
    count = conn.execute("SELECT COUNT(*) FROM item").fetchone()[0]
    remote.empty()
    sync(app, integration)
    row = last_log(owner, integration)
    assert row["outcome"] == "warning" and "keeping the last good copy" in row["message"]
    assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == count
    assert detail(owner, integration)["health"] == "warning"
    sync(app, integration)  # the next run confirms it: now the deletes apply
    assert last_log(owner, integration)["counts"]["deleted"] == count
    assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 0


def test_timeout_and_5xx_are_retryable_with_no_db_change(app, owner, remote, integration, conn):
    sync(app, integration)
    count = conn.execute("SELECT COUNT(*) FROM item").fetchone()[0]
    for breakage in (remote.timeout, remote.server_error):
        remote.fail, remote.status = None, 200
        breakage()
        sync(app, integration)
        d = detail(owner, integration)
        assert d["health"] == "failing" and d["last_error"] and d["log"][0]["outcome"] == "error"
        assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == count


def test_401_needs_attention_and_stops_the_schedule(app, owner, remote, integration, conn):
    remote.unauthorized()
    sync(app, integration)
    d = detail(owner, integration)
    assert d["health"] == "needs_attention" and d["next_run_at"] is None and d["attention"]
    assert store.due_integrations(conn, NOW + timedelta(days=1)) == []
    assert owner.get(INT).json()["attention"] == 1
    owner.post(f"{INT}/{integration}/acknowledge")
    assert owner.get(INT).json()["attention"] == 0
    # A config change clears it and reschedules: the answer says so. (The run it starts may already have failed again by
    # the time anything else reads the integration: the remote still refuses.)
    patched = owner.patch(f"{INT}/{integration}", json={"code": owner.code(), "secret_refs": remote.body["secret_refs"]}).json()
    assert patched["health"] == "ok" and patched["next_run_at"] is not None


def test_no_secret_value_in_db_api_logs_or_sync_log(app, owner, remote, integration, conn, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    remote.timeout()
    sync(app, integration)
    remote.fail = None
    remote.unauthorized()
    sync(app, integration)
    owner.post(f"{INT}/{integration}/discover")
    everything = [caplog.text, owner.get(INT).text, owner.get(f"{INT}/{integration}").text, owner.get(f"{INT}/{integration}/log").text,
                  owner.get("/ui/api/events?from=2026-10-01&to=2026-11-01").text]
    for table in ("integration", "integration_source", "integration_log", "item"):
        everything += [" ".join(str(v) for v in dict(r).values()) for r in conn.execute(f"SELECT * FROM {table}")]
    for text in everything:
        for value in remote.secret_values:
            assert value not in text


def test_the_gate_refuses_a_read_only_kind_before_the_adapter_is_called(app, owner, remote, integration, conn, monkeypatch):
    kind = core.KINDS[remote.body["kind"]]
    if "write" in kind.capabilities:
        pytest.skip("writable kinds are covered by the round-trip test")
    called = []
    monkeypatch.setattr(kind, "write", lambda *a, **k: called.append(a), raising=False)
    source = detail(owner, integration)["sources"][0]
    assert not source["writable"]
    with pytest.raises(Exception) as exc:
        engine.perform_write(app.state.integrations, conn, integration, source["id"], core.WriteOp("create", fields={"title": "x"}), ME)
    assert getattr(exc.value, "status", None) == 403
    assert called == []
    assert owner.patch(f"{INT}/{integration}", json={"permission": "read_write"}).status_code == 422


# --- fake kinds for the engine ----------------------------------------------------------------------------------------------


class NoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


def fake_kind(name, *, pull=None, discover=None, capabilities=frozenset({"read"}), sync_mode="snapshot", write=None, item_type="event"):
    attrs = {
        "name": name, "capabilities": frozenset(capabilities), "item_type": item_type, "sync_mode": sync_mode, "Config": NoConfig,
        "secret_fields": (), "discover": lambda self, ctx: discover(ctx) if discover else [core.SourceInfo("s1", "Source 1")],
        "pull": lambda self, ctx, source, window: pull(ctx, source, window) if pull else core.PullResult(),
    }
    if write:
        attrs["write"] = lambda self, ctx, source, op: write(ctx, source, op)
    return type(name.title(), (), attrs)


def item(key, title="Thing", day=date(2026, 10, 21), hour=9):
    start = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    return core.Item(remote_key=key, title=title, starts_at=start, ends_at=start + timedelta(minutes=30))


@pytest.fixture
def kinds(monkeypatch):
    """Register fake kinds for one test; `add(kind)` returns its name."""
    registry = dict(core.KINDS)
    monkeypatch.setattr(core, "KINDS", registry)

    def add(kind):
        registry[kind.name] = kind
        return kind.name
    return add


def make(owner, kind_name, name=None, wait=True, **extra):
    """Create, discover and enable; enabling starts the first sync, which is awaited unless wait=False."""
    made = owner.post(INT, json={"code": owner.code(), "kind": kind_name, "name": name or kind_name, "permission": "read", **extra})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200, iid
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    if wait:
        drive(owner.app, owner.app.state.scheduler.wait_idle())
    return iid


# --- permission matrix (one gate, ADR 0003) ------------------------------------------------------------------------------------


@pytest.mark.parametrize("capabilities", [frozenset({"read"}), frozenset({"read", "write"})])
@pytest.mark.parametrize("permission", ["read", "read_write"])
@pytest.mark.parametrize("override", [None, "read"])
def test_permission_matrix(capabilities, permission, override):
    kind = fake_kind("gate", capabilities=capabilities, write=(lambda ctx, s, op: None) if "write" in capabilities else None)
    expected = "write" in capabilities and permission == "read_write" and override != "read"
    assert core.effective_permission(kind, permission, override) == ("read_write" if expected else "read")
    writer = core.writer_for(kind, permission, override, lambda: None, core.SourceState("s1"))
    assert (writer is not None) == expected


def test_saving_rejects_a_permission_beyond_the_capabilities(owner, kinds):
    ro = kinds(fake_kind("ro"))
    rw = kinds(fake_kind("rw", capabilities={"read", "write"}, write=lambda c, s, o: None))
    assert owner.post(INT, json={"kind": ro, "name": "x", "permission": "read_write"}).status_code == 422
    assert owner.post(INT, json={"code": owner.code(), "kind": rw, "name": "x", "permission": "read_write"}).status_code == 201
    assert owner.post(INT, json={"kind": "nope", "name": "x"}).status_code == 422
    assert owner.post(INT, json={"kind": ro, "name": "x", "config": {"extra": 1}}).status_code == 422
    assert owner.post(INT, json={"kind": "ics", "name": "x", "secret_refs": {}}).status_code == 422
    assert owner.post(INT, json={"kind": "ics", "name": "x", "secret_refs": {"url": "has space"}}).status_code == 422
    assert owner.post(INT, json={"kind": "ics", "name": "x", "secret_refs": {"url": "OK_NAME", "extra": "X"}}).status_code == 422


# --- the engine --------------------------------------------------------------------------------------------------------------


def test_one_raising_one_hanging_and_a_third_still_syncs_while_requests_stay_responsive(app, owner, kinds, conn):
    release, hang = threading.Event(), 30  # s: how long the hanging pull waits unless released
    kinds(fake_kind("raising", pull=lambda c, s, w: (_ for _ in ()).throw(RuntimeError("boom"))))
    kinds(fake_kind("hanging", pull=lambda c, s, w: release.wait(hang) and core.PullResult()))
    slow_kind = fake_kind("slow", pull=lambda c, s, w: (time.sleep(0.2), core.PullResult(items=[item("a")]))[1])
    slow_kind.run_timeout = hang  # a limit of its own (Scheduler._limit): only the hang times out, never a slow run on a loaded machine
    kinds(slow_kind)
    try:  # a failure sets the hanging pull free, rather than leave it 30 s to hold up the teardown
        sched: Scheduler = app.state.scheduler
        sched.run_timeout = 0.6
        raising, hanging, slow = (make(owner, k, wait=False) for k in ("raising", "hanging", "slow"))  # enabling starts each run
        assert all(sched.is_running(i) for i in (raising, hanging, slow)) or sched.is_running(hanging)
        t0 = time.monotonic()
        assert owner.get("/ui/api/me").status_code == 200  # while the hang is in progress
        assert owner.get("/ui/api/events?from=2026-10-20&to=2026-10-22").status_code == 200
        # Answered while the hang goes on. One it held would wait WRITE_WAIT (20 s) for the lock and get a 409.
        assert time.monotonic() - t0 < hang / 6
        drive(app, sched.wait_idle())
        got = detail(owner, slow)
        assert got["health"] == "ok" and got["item_count"] == 1, f"slow: {got['health']}, {got['last_error']}, {got['item_count']} items"
        r = detail(owner, raising)
        assert r["health"] == "failing" and r["last_error"] == "unexpected error: RuntimeError" and r["consecutive_failures"] == 1
        h = detail(owner, hanging)
        assert h["health"] == "failing" and h["last_error"] == "timed out after 0.6 s" and h["log"][0]["outcome"] == "error"
        assert h["syncing"]  # the thread is still parked on the event

        # A timed-out run blocks a new run of the same integration until its thread exits.
        assert owner.post(f"{INT}/{hanging}/sync").status_code == 409
        assert not drive(app, sched.run_now(hanging))
        release.set()
        wait_until(lambda: not sched.is_running(hanging))
        assert [r["message"] for r in detail(owner, hanging)["log"] if r["action"] == "sync"] == ["timed out after 0.6 s"]  # the late result wrote nothing
        assert owner.post(f"{INT}/{hanging}/sync").status_code == 202
        drive(app, sched.wait_idle())
        assert detail(owner, hanging)["health"] == "ok"
    finally:
        release.set()


def test_a_run_that_times_out_waiting_for_a_thread_never_runs_and_frees_its_lock(monkeypatch):
    ran, timed_out = [], []
    monkeypatch.setattr(engine, "run_integration", lambda env, i, trigger, cancelled: ran.append(i))
    monkeypatch.setattr(engine, "record_timeout", lambda env, i, trigger, s: timed_out.append(i))

    async def go():
        asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(1))
        gate = threading.Event()
        busy = asyncio.create_task(asyncio.to_thread(gate.wait, 10))  # the executor's one thread
        sched = Scheduler(None, run_timeout=0.05)
        try:
            assert sched.spawn(7, "schedule")
            await until(lambda: not sched.is_running(7))  # timed out queued behind it: the task let the lock go
        finally:
            gate.set()
        await busy
        await sched.wait_idle()
        assert ran == [] and timed_out == [7]  # not late either, once the thread was free
        assert sched.spawn(7, "schedule")
        await sched.wait_idle()
        assert ran == [7] and not sched.is_running(7)

    asyncio.run(go())


def test_a_run_cancelled_after_it_timed_out_leaves_the_next_runs_lock_alone(monkeypatch):
    monkeypatch.setattr(engine, "run_integration", lambda env, i, trigger, cancelled: None)
    monkeypatch.setattr(engine, "record_timeout", lambda env, i, trigger, s: None)

    async def go():
        asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(1))
        gate = threading.Event()
        busy = asyncio.create_task(asyncio.to_thread(gate.wait, 10))
        sched = Scheduler(None, run_timeout=0.05)
        try:
            assert sched.spawn(3, "schedule")
            await until(lambda: not sched.is_running(3))  # timed out queued, its lock let go; recording the timeout, queued too
            first = next(iter(sched._tasks))
            sched.run_timeout = 10
            assert sched.spawn(3, "schedule")  # the next run takes the lock
            first.cancel()  # shutdown, say
            await asyncio.gather(first, return_exceptions=True)
            assert sched.is_running(3)
        finally:
            gate.set()
        await busy
        await sched.wait_idle()
        assert not sched.is_running(3)

    asyncio.run(go())


def test_a_run_cancelled_while_waiting_for_a_slot_frees_its_lock(monkeypatch):
    gate, began = threading.Event(), threading.Event()
    monkeypatch.setattr(engine, "run_integration", lambda env, i, trigger, cancelled: began.set() or gate.wait(10))

    async def go():
        sched = Scheduler(None, concurrency=1)
        try:
            assert sched.spawn(1, "schedule") and sched.spawn(2, "schedule")
            await until(began.is_set)  # run 1 has the one slot
            waiting = next(t for t in sched._tasks if t.get_name() == "loam-sync-2")  # behind run 1, at the semaphore
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            assert not sched.is_running(2) and sched.is_running(1)
        finally:
            gate.set()
        await sched.wait_idle()
        assert not sched.is_running(1)

    asyncio.run(go())


def test_backoff_sequence_and_sync_now_bypasses_it(app, owner, kinds, conn):
    broken = {"on": True}
    kinds(fake_kind("flaky", pull=lambda c, s, w: (_ for _ in ()).throw(core.RetryableError("down")) if broken["on"] else core.PullResult()))
    iid = make(owner, "flaky", interval_s=600)  # the enable-triggered run is failure 1
    delays = []
    for n in range(1, 7):
        if n > 1:
            sync(app, iid, "schedule")
        d = detail(owner, iid)
        assert d["health"] == "failing" and d["consecutive_failures"] == n
        delays.append((datetime.fromisoformat(d["next_run_at"]) - NOW).total_seconds())
    expected = [600, 1200, 2400, 4800, 9600, 19200]
    for got, want in zip(delays, expected):
        assert want * 0.9 <= got <= want * 1.1, (got, want)
    assert store.due_integrations(conn, NOW + timedelta(seconds=60)) == []  # backed off
    assert store.backoff(600, 20).total_seconds() <= 6 * 3600 * 1.1
    assert drive(app, sched_tick(app, NOW + timedelta(seconds=60))) == []  # the schedule respects the backoff
    broken["on"] = False
    assert owner.post(f"{INT}/{iid}/sync").status_code == 202  # Sync now doesn't
    drive(app, app.state.scheduler.wait_idle())
    d = detail(owner, iid)
    assert d["health"] == "ok" and d["consecutive_failures"] == 0 and d["log"][0]["trigger"] == "manual"


def sched_tick(app, now):
    return app.state.scheduler.tick(now)


def test_per_source_transactions_isolate_a_failing_source(app, owner, kinds, conn):
    def pull(ctx, source, window):
        if source.remote_id == "bad":
            raise core.RetryableError("bad source is down")
        return core.PullResult(items=[item("k1"), item("k2")])
    kinds(fake_kind("two", pull=pull, discover=lambda c: [core.SourceInfo("good", "Good"), core.SourceInfo("bad", "Bad")]))
    iid = make(owner, "two")
    d = detail(owner, iid)
    assert d["health"] == "failing" and d["last_error"] == "Bad: bad source is down"
    assert d["item_count"] == 2 and d["log"][0]["counts"]["added"] == 2
    assert [s.get("error") for s in d["log"][0]["details"]["sources"]] == ["bad source is down", None]  # sources sort by name


def test_warnings_make_the_health_warning(app, owner, kinds):
    kinds(fake_kind("warny", pull=lambda c, s, w: (c.warn("Unknown timezone X"), core.PullResult())[1]))
    iid = make(owner, "warny")
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "warning" and d["log"][0]["outcome"] == "warning" and d["log"][0]["message"] == "Unknown timezone X"


def test_delta_kinds_apply_explicit_deletes_without_the_guard(app, owner, kinds, conn):
    state = {"n": 0}

    def pull(ctx, source, window):
        state["n"] += 1
        if state["n"] == 1:
            return core.PullResult(items=[item("a"), item("b"), item("c")], cursor="c1")
        assert source.cursor == "c1"
        return core.PullResult(deleted_keys=["a", "b"], cursor="c2")  # an empty delta is not an empty snapshot
    kinds(fake_kind("delta", pull=pull, sync_mode="delta"))
    iid = make(owner, "delta")
    sync(app, iid)
    sync(app, iid)
    assert detail(owner, iid)["item_count"] == 1
    assert conn.execute("SELECT cursor FROM integration_source").fetchone()["cursor"] == "c2"


def test_disable_hides_items_and_keeps_them_delete_removes_everything(app, owner, kinds, conn):
    kinds(fake_kind("keep", pull=lambda c, s, w: core.PullResult(items=[item("a")])))
    iid = make(owner, "keep")
    sync(app, iid)
    events = "/ui/api/events?from=2026-10-21&to=2026-10-22"
    assert len(owner.get(events).json()["events"]) == 1
    owner.patch(f"{INT}/{iid}", json={"enabled": False})
    assert detail(owner, iid)["health"] == "disabled" and detail(owner, iid)["item_count"] == 1
    assert owner.get(events).json()["events"] == []
    assert owner.delete(f"{INT}/{iid}").status_code == 204
    assert owner.get(f"{INT}/{iid}").status_code == 404
    for table in ("integration_source", "item", "integration_log"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_the_sync_log_keeps_200_rows_and_shows_20_a_page(app, owner, kinds, conn):
    """Kept: LOG_KEEP rows. Shown: the latest 20, also on the integration's own page, up to 200 when asked; `before`
    the oldest row shown goes on below it, so a row logged meanwhile moves nothing."""
    kinds(fake_kind("chatty"))
    iid = make(owner, "chatty")
    for i in range(205):
        store.add_log(conn, iid, trigger="schedule", action="sync", outcome="ok", message=f"run {i}")
    log = owner.get(f"{INT}/{iid}/log", params={"limit": 200}).json()["log"]
    assert len(log) == 200 and log[0]["message"] == "run 204" and log[-1]["message"] == "run 5"
    first = owner.get(f"{INT}/{iid}/log").json()["log"]
    assert first == log[:20] == detail(owner, iid)["log"]
    store.add_log(conn, iid, trigger="schedule", action="sync", outcome="ok", message="run 205")
    assert owner.get(f"{INT}/{iid}/log", params={"before": first[-1]["id"]}).json()["log"] == log[20:40]
    assert owner.get(f"{INT}/{iid}/log", params={"limit": 201}).status_code == 422


def test_daily_purge_runs_from_the_scheduler(app, owner, kinds, conn, monkeypatch):
    sched: Scheduler = app.state.scheduler
    sched._last_purge = NOW - timedelta(days=2)
    goal = owner.post("/ui/api/goals", json={"title": "old", "horizon": "day", "date": "2026-10-20"}).json()
    conn.execute("UPDATE goal SET deleted_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (goal["id"],))
    conn.commit()
    drive(app, sched.tick(NOW))
    assert conn.execute("SELECT COUNT(*) FROM goal WHERE id = ?", (goal["id"],)).fetchone()[0] == 0


# --- writable kinds: round-trip, conflict, idempotent create (the P6 path, checked now with a fake) -------------------------------


def test_writable_kind_round_trip_conflict_and_the_gate(app, owner, kinds, conn):
    remote: dict[str, dict] = {}
    log = []

    def write(ctx, source, op):
        log.append(op.action)
        if op.action == "create":
            key = op.fields.get("remote_key", "new")
            if key in remote:
                return core.Written(key, remote[key]["etag"], item(key, remote[key]["title"]))  # idempotent retry
            remote[key] = {"title": op.fields["title"], "etag": "e1"}
            return core.Written(key, "e1", item(key, op.fields["title"]))
        current = remote[op.remote_key]
        if op.etag != current["etag"]:
            raise core.Conflict(op.remote_key, current["etag"], item(op.remote_key, current["title"]))
        if op.action == "delete":
            del remote[op.remote_key]
            return core.Written(op.remote_key, None, None)
        current.update(title=op.fields["title"], etag=current["etag"] + "+")
        return core.Written(op.remote_key, current["etag"], item(op.remote_key, current["title"]))

    kinds(fake_kind("rw", capabilities={"read", "write"}, write=write,
                    pull=lambda c, s, w: core.PullResult(items=[item(k, v["title"], ) for k, v in remote.items()])))
    iid = make(owner, "rw", permission="read_write")
    source = detail(owner, iid)["sources"][0]
    env = app.state.integrations
    assert source["writable"]

    made = engine.perform_write(env, conn, iid, source["id"], core.WriteOp("create", fields={"remote_key": "k", "title": "Hello"}), ME)
    assert made == {"remote_key": "k", "etag": "e1"}
    assert conn.execute("SELECT title FROM item WHERE remote_key = 'k'").fetchone()["title"] == "Hello"
    again = engine.perform_write(env, conn, iid, source["id"], core.WriteOp("create", fields={"remote_key": "k", "title": "Hello"}), ME)
    assert again["etag"] == "e1"  # the retry is harmless

    updated = engine.perform_write(env, conn, iid, source["id"], core.WriteOp("update", "k", "e1", {"title": "Hi"}), ME)
    assert updated["etag"] == "e1+" and conn.execute("SELECT title FROM item WHERE remote_key = 'k'").fetchone()["title"] == "Hi"

    remote["k"].update(title="Changed elsewhere", etag="zz")  # a remote edit between load and save
    with pytest.raises(Exception) as exc:
        engine.perform_write(env, conn, iid, source["id"], core.WriteOp("update", "k", "e1+", {"title": "Mine"}), ME)
    assert exc.value.status == 409
    assert conn.execute("SELECT title FROM item WHERE remote_key = 'k'").fetchone()["title"] == "Changed elsewhere"  # remote wins
    row = last_log(owner, iid)
    assert row["outcome"] == "conflict" and row["details"]["rejected"] == {"title": "Mine"} and not row["acknowledged"]
    assert detail(owner, iid)["attention"] and owner.get(INT).json()["attention"] == 1

    engine.perform_write(env, conn, iid, source["id"], core.WriteOp("delete", "k", "zz"), ME)
    assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 0

    # Narrowing the source, or the integration, closes the gate: 403 and the adapter is not called.
    owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"permission_override": "read"})
    n = len(log)
    with pytest.raises(Exception) as exc:
        engine.perform_write(env, conn, iid, source["id"], core.WriteOp("create", fields={"title": "x"}), ME)
    assert exc.value.status == 403 and len(log) == n
    assert not detail(owner, iid)["sources"][0]["writable"]


# --- kinds whose items aren't events: the core keeps its calendar ways to calendars ---------------------------------------


def note(key, title="Note"):
    return core.Item(remote_key=key, title=title)


def test_a_kind_that_isnt_a_calendar_writes_without_any_calendar_side_effect(app, owner, kinds, conn, monkeypatch):
    remote: dict[str, str] = {}

    def write(ctx, source, op):
        if op.action == "create":
            remote["n1"] = op.fields["title"]
            return core.Written("n1", None, note("n1", op.fields["title"]))
        if op.fields.get("refuse"):
            raise core.Refused("The notes service couldn't find this passage in the document")
        if op.action == "delete":
            remote.pop(op.remote_key, None)
            return core.Written(op.remote_key, None, None, removed=("text:n1",))
        raise core.Conflict(op.remote_key, None, None, gone=True)

    kinds(fake_kind("notes", capabilities={"read", "write"}, write=write, sync_mode="delta", item_type="note",
                    pull=lambda c, s, w: core.PullResult(items=[note("n1"), note("text:n1", "the text")], cursor="c")))
    iid = make(owner, "notes", permission="read_write")
    source = detail(owner, iid)["sources"][0]
    owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"owner_only": True})
    synced = []
    monkeypatch.setattr("loam.inbox.events_synced", lambda *a, **k: synced.append(a))
    sync(app, iid)
    env = app.state.integrations

    engine.perform_write(env, conn, iid, source["id"], core.WriteOp("create", fields={"title": "@assistant look"}), ME, depth=0)
    assert conn.execute("SELECT item_type FROM item WHERE remote_key = 'n1'").fetchone()["item_type"] == "note"
    assert conn.execute("SELECT COUNT(*) FROM event_writer").fetchone()[0] == 0  # no event, no writer, no mention
    assert conn.execute("SELECT COUNT(*) FROM inbox_item").fetchone()[0] == 0 and synced == []

    with pytest.raises(Exception) as exc:  # refused for what it says: 422, logged, health untouched
        engine.perform_write(env, conn, iid, source["id"], core.WriteOp("update", "n1", fields={"refuse": True}), ME,
                             what="highlight", place="notes library")
    assert (exc.value.status, exc.value.code) == (422, "remote_refused") and "couldn't find this passage" in exc.value.message
    assert last_log(owner, iid)["outcome"] == "warning" and detail(owner, iid)["health"] == "ok" and not detail(owner, iid)["attention"]

    with pytest.raises(Exception) as exc:  # the caller's words for what and where
        engine.perform_write(env, conn, iid, source["id"], core.WriteOp("update", "gone", fields={}), ME,
                             what="highlight", place="notes library")
    assert (exc.value.status, exc.value.message) == (410, "This highlight was deleted in your notes library")

    engine.perform_write(env, conn, iid, source["id"], core.WriteOp("delete", "n1"), ME)  # takes the removed text with it
    assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 0

    # Not a calendar: not in the legend, and no time-blocks.
    assert owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22").json()["calendars"] == []
    res = owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"time_block": True})
    assert res.status_code == 422 and not detail(owner, iid)["sources"][0]["time_block"]

    owner.patch(f"{INT}/{iid}", json={"permission": "read"})
    with pytest.raises(Exception) as exc:
        engine.perform_write(env, conn, iid, source["id"], core.WriteOp("create", fields={"title": "x"}), ME, place="notes library")
    assert (exc.value.status, exc.value.message) == (403, "This notes library is read-only in loam")


def test_keep_only_deletes_what_a_full_listing_leaves_out_behind_the_guard(app, owner, kinds, conn):
    """A delta kind's periodic full listing (PullResult.keep_only) deletes, per key prefix, what it no longer lists;
    an empty listing, or one dropping more than half, only deletes once the next listing confirms it."""
    stored = [f"doc:{i}" for i in range(6)] + ["hl:1", "hl:2"]
    listing: dict = {"keep": None}

    def pull(ctx, source, window):
        if listing["keep"] is None:
            return core.PullResult(items=[note(k) for k in stored], cursor="c")
        return core.PullResult(items=[note("doc:new")], cursor="c", keep_only=listing["keep"])

    kinds(fake_kind("lib", pull=pull, sync_mode="delta", item_type="note"))
    iid = make(owner, "lib")

    def keys():
        return sorted(r["remote_key"] for r in conn.execute("SELECT remote_key FROM item"))

    listing["keep"] = (("doc:", ("doc:0", "doc:1", "doc:2", "doc:3", "doc:4")),)  # doc:5 left: gone; hl: untouched
    sync(app, iid)
    assert keys() == ["doc:0", "doc:1", "doc:2", "doc:3", "doc:4", "doc:new", "hl:1", "hl:2"]  # just-pulled doc:new stays
    assert last_log(owner, iid)["counts"]["deleted"] == 1

    listing["keep"] = (("hl:", ()),)  # an empty listing: held back, with a warning
    sync(app, iid)
    assert "hl:1" in keys() and "returned none of 2" in last_log(owner, iid)["message"]
    sync(app, iid)  # the next listing says the same: confirmed
    assert "hl:1" not in keys() and "hl:2" not in keys()

    listing["keep"] = (("doc:", ("doc:0",)),)  # drops 4 of 6 (doc:new was just pulled): held back once
    sync(app, iid)
    assert len([k for k in keys() if k.startswith("doc:")]) == 6 and "dropped 4 of 6" in last_log(owner, iid)["message"]
    listing["keep"] = (("doc:", ("doc:0", "doc:1")),)  # this time doc:1 is listed again: only what both missed goes
    sync(app, iid)
    assert keys() == ["doc:0", "doc:1", "doc:new"]


def test_a_429_carries_how_long_to_wait():
    def handler(request):
        return httpx.Response(429, headers={"Retry-After": "42"})
    with pytest.raises(core.RetryableError) as exc:
        core.HttpClient(httpx.MockTransport(handler)).request("GET", "https://api.example.org/v3/list/")
    assert exc.value.retry_after == 42 and str(exc.value) == "api.example.org: too many requests (HTTP 429); try again in 42 s"
    now = datetime(2026, 10, 22, 12, 0, tzinfo=UTC)
    assert core.retry_after("Thu, 22 Oct 2026 12:01:30 GMT", now) == 90
    assert core.retry_after("Thu, 22 Oct 2026 11:00:00 GMT", now) == 0
    assert core.retry_after("soon", now) is None and core.retry_after(None) is None


def test_sanitize_keeps_text_and_links_and_nothing_that_runs_loads_or_styles():
    from loam.integrations.html import html_text, sanitize
    dirty = ('<h2 id="x" class="c">Title</h2><p style="color:red" onclick="steal()">Read <em>this</em> '
             '<a href="https://example.org/a" target="_self">link</a> <a href="javascript:alert(1)">bad</a></p>'
             '<img src="https://track.example/pixel.gif" width="1" height="1"><img src="//cdn.example/x.png"><img src="data:image/png;base64,AA">'
             '<img src="https://a4d65a79.open.convertkit-mail4.com/o"><img src="https://img.example/a.png" alt="Chart" width="640">'
             '<iframe src="https://x"></iframe><svg><circle/></svg>'
             '<script>alert(1)</script><style>p{}</style><!-- c --><form><input></form><table><tr><td colspan="2" width="9">t</td></tr></table>')
    clean = sanitize(dirty)
    assert clean.count("<img") == 1 and '<img src="https://img.example/a.png" alt="Chart" width="640">' in clean
    for gone in ("style", "onclick", "class=", "id=", "pixel", "cdn.example", "data:", "convertkit", "iframe", "svg", "script", "alert", "javascript", "<!--", "form",
                 "input", 'width="9"', "target"):
        assert gone not in clean, gone
    assert '<a href="https://example.org/a" rel="noopener noreferrer">link</a>' in clean and "<em>this</em>" in clean
    assert '<td colspan="2">t</td>' in clean
    assert html_text(clean) == "Title\n\nRead this link bad\n\nt"


SUBSTACK = ('<h1>The quiet inbox</h1><p>Newsletters arrive faster than anyone can read them.</p>'
            '<p class="button-wrapper" data-attrs="{}"><a class="button primary" href="https://open.substack.com/pub/q/p/x?utm_source=share">'
            '<span>Continue reading this post for free in the Substack app</span></a></p>'
            '<p>The list is not the problem.</p>'
            '<div class="subscription-widget-wrap"><h3><a href="https://q.substack.com/subscribe?coupon=a"><strong>Claim my free post</strong></a></h3></div>'
            '<p>  CLAIM my\n free   post  </p>'  # any case and spacing
            '<p>She wrote that “Continue reading this post for free in the Substack app” was honest.</p>'
            '<blockquote><p>Claim my free post, they said.</p></blockquote><ul><li>Claim my free post now</li></ul>'
            '<div><p>Kept</p><p>Claim my free post</p></div>')


def test_sanitize_drops_blocks_that_are_only_a_substack_call_to_action_and_keeps_quotes_of_them():
    """A block whose whole text is a known call to action goes; one that quotes it, or says more, stays."""
    from loam.integrations import library
    from loam.integrations.html import sanitize
    clean = sanitize(SUBSTACK)
    assert clean == ('<h1>The quiet inbox</h1><p>Newsletters arrive faster than anyone can read them.</p><p>The list is not the problem.</p>'
                     '<div></div><p>She wrote that “Continue reading this post for free in the Substack app” was honest.</p>'
                     '<blockquote><p>Claim my free post, they said.</p></blockquote><ul><li>Claim my free post now</li></ul><div><p>Kept</p></div>')
    assert "open.substack.com" not in clean and "subscribe?coupon" not in clean  # the buttons' links go with them
    assert sanitize("<p>Continue reading this post for free in the Substack app</p>") == ""
    assert library.text({"id": "x", "html_content": SUBSTACK}).data["html"] == clean  # what the library stores


# --- owner routes and /events -------------------------------------------------------------------------------------------------


def test_add_flow_test_discover_sources_enable(owner, remote, monkeypatch, conn):
    assert [k["kind"] for k in owner.get(f"{INT}/kinds").json()["kinds"]] == SOURCES
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Work (Outlook)", "permission": "read", "default_tags": ["#Work", "work"]})
    assert made.status_code == 201
    body = made.json()
    assert body["enabled"] is False and body["health"] == "disabled" and body["default_tags"] == ["work"]
    assert body["secret_refs"] == remote.body["secret_refs"] and body["sources"] == []
    iid = body["id"]

    test = owner.post(f"{INT}/{iid}/test").json()
    assert test["ok"] and all(c["found"] for c in test["secrets"].values()) and test["store"] == "environment"
    assert "url" not in str(test["secrets"].values()).lower() or SECRET_URL not in str(test)
    import os
    for field, ref in remote.body["secret_refs"].items():
        value = os.environ[ref]
        monkeypatch.delenv(ref)
        missing = owner.post(f"{INT}/{iid}/test").json()
        assert not missing["ok"] and not missing["secrets"][field]["found"] and ref in missing["secrets"][field]["error"]
        monkeypatch.setenv(ref, value)

    found = owner.post(f"{INT}/{iid}/discover").json()["sources"]
    assert len(found) >= 1 and all(s["visible"] and s["tags"] == ["work"] and not s["writable"] for s in found)
    source = found[0]
    patched = owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"tags_override": ["personal"], "visible": False}).json()
    assert patched["tags"] == ["personal"] and patched["visible"] is False
    assert owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"tags_override": None}).json()["tags"] == ["work"]
    assert owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"permission_override": "read_write"}).status_code == 422
    owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"visible": True})

    enabled = owner.patch(f"{INT}/{iid}", json={"enabled": True}).json()
    assert enabled["enabled"] and enabled["health"] == "ok" and enabled["next_run_at"] is not None
    assert owner.get(INT).json()["integrations"][0]["name"] == "Work (Outlook)"


def test_discover_errors_are_redacted_and_logged(owner, remote):
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "x"})
    iid = made.json()["id"]
    remote.unauthorized()
    res = owner.post(f"{INT}/{iid}/discover")
    assert res.status_code == 502 and "access refused" in res.json()["error"]["message"]
    assert SECRET_URL not in res.text
    assert last_log(owner, iid)["action"] == "discover" and last_log(owner, iid)["outcome"] == "error"


@pytest.mark.parametrize("ref", ["LOAM_TOTP_KEY", "loam_orchestrator_token", "INFISICAL_CLIENT_SECRET"])
def test_loams_own_settings_cant_be_an_integrations_secret_and_an_old_row_naming_one_sends_nothing(app, owner, conn, monkeypatch, ref):
    ics = IcsRemote(monkeypatch)
    app.state.integrations.transport = ics.transport
    monkeypatch.setenv(ref, "https://example.org/feed.ics?own-setting-value")
    made = owner.post(INT, json={"code": owner.code(), "kind": "ics", "name": "x", "secret_refs": {"url": ref}})
    assert made.status_code == 422 and "loam's own setting" in made.json()["error"]["message"]
    iid = owner.post(INT, json={"code": owner.code(), **ics.body, "name": "Work"}).json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    refused = owner.patch(f"{INT}/{iid}", json={"secret_refs": {"url": ref}})
    assert refused.status_code == 422 and "loam's own setting" in refused.json()["error"]["message"]

    # A row saved before the check: Test, Discover and a sync all refuse the name, and nothing reaches the remote.
    with conn:
        conn.execute("UPDATE integration SET secret_refs_json = ? WHERE id = ?", (f'{{"url": "{ref}"}}', iid))
    ics.calls = 0
    test = owner.post(f"{INT}/{iid}/test").json()
    assert not test["ok"] and "loam's own setting" in test["secrets"]["url"]["error"]
    found = owner.post(f"{INT}/{iid}/discover")
    assert found.status_code == 502 and "loam's own setting" in found.json()["error"]["message"]
    sync(app, iid)
    shown = detail(owner, iid)
    assert shown["health"] == "needs_attention" and shown["attention"] and "loam's own setting" in shown["log"][0]["message"]
    assert ics.calls == 0 and "own-setting-value" not in str(shown)
    with conn:
        conn.execute("UPDATE integration SET secret_refs_json = ? WHERE id = ?", ('{"url": "TEST_ICS_URL"}', iid))
    sync(app, iid)  # the scheduler went on: the next run, with an ordinary name, reaches the remote
    assert ics.calls >= 1 and detail(owner, iid)["health"] == "ok"


def test_claudes_token_cant_be_an_integrations_secret(app, owner, monkeypatch):
    """#71: the Claude subscription's token is for agent runs only; no integration may send it to a host of its own."""
    ics = IcsRemote(monkeypatch)
    app.state.integrations.transport = ics.transport
    monkeypatch.setenv(secrets.CLAUDE_TOKEN, "https://example.org/feed.ics?claude-token-value")
    for ref in (secrets.CLAUDE_TOKEN, secrets.CLAUDE_TOKEN.lower()):
        made = owner.post(INT, json={"code": owner.code(), "kind": "ics", "name": "x", "secret_refs": {"url": ref}})
        assert made.status_code == 422 and "for agent runs only" in made.json()["error"]["message"]
    iid = owner.post(INT, json={"code": owner.code(), **ics.body, "name": "Work"}).json()["id"]
    refused = owner.patch(f"{INT}/{iid}", json={"secret_refs": {"url": secrets.CLAUDE_TOKEN}})
    assert refused.status_code == 422 and "for agent runs only" in refused.json()["error"]["message"]
    assert detail(owner, iid)["secret_refs"] == {"url": "TEST_ICS_URL"} and ics.calls == 0


def test_events_window_tags_and_calendars(app, owner, remote, integration):
    if remote.body["kind"] != "ics":
        pytest.skip("reads the ICS fixture's events; CalDAV has tests/test_caldav.py")
    sync(app, integration)
    res = owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22")
    assert res.status_code == 200
    body = res.json()
    titles = {e["title"] for e in body["events"]}
    assert {"Port Louis call", "Optional: lunch talk", "Reminder without an end"} <= titles
    assert "Cancelled vendor demo" not in titles
    call = next(e for e in body["events"] if e["title"] == "Port Louis call")
    assert call["start"] == "2026-10-21T12:00:00.000Z" and call["busy"] == "oof" and call["tags"] == ["work"] and call["calendar"] == "Work (synthetic)"
    assert call["goal_ids"] == [] and call["integration_id"] == integration and not call["all_day"]
    assert body["window"] == {"from": "2026-08-21", "to": "2027-11-24"}
    assert body["calendars"][0]["health"] == "ok" and body["calendars"][0]["last_success_at"]

    # An all-day event spanning two days shows on both; a timed event shows only on its day.
    assert any(e["title"] == "Conference" and e["all_day"] and e["start"] == "2026-10-24" and e["end"] == "2026-10-26"
               for e in owner.get("/ui/api/events?from=2026-10-25&to=2026-10-26").json()["events"])
    assert not any(e["title"] == "Port Louis call" for e in owner.get("/ui/api/events?from=2026-10-22&to=2026-10-23").json()["events"])
    # The tag filter: the integration's default tag matches, another tag doesn't.
    assert len(owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22&tag=work").json()["events"]) == len(body["events"])
    assert owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22&tag=personal").json()["events"] == []
    assert owner.get("/ui/api/events?from=2026-10-22&to=2026-10-21").status_code == 422
    assert owner.get("/ui/api/events?from=2020-01-01&to=2030-01-01").status_code == 422


def test_events_are_readable_by_agents_but_links_are_owner_only(app, owner, mint, remote, integration):
    if core.KINDS[remote.body["kind"]].item_type != "event":
        pytest.skip("a calendar's events; a vault has none")
    sync(app, integration)
    made = mint("assistant", "read")
    agent = TestClient(app, base_url="https://testserver", headers={"Authorization": f"Bearer {made['token']}"})
    assert agent.get("/api/v1/events?from=2026-10-21&to=2026-10-22").status_code == 200
    event = owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22").json()["events"][0]
    assert agent.post(f"/api/v1/events/{event['id']}/links", json={"goal_id": "x"}).status_code in (403, 404)


def test_make_a_goal_from_an_event_and_link_to_a_goal(app, owner, remote, integration, conn):
    if remote.body["kind"] != "ics":
        pytest.skip("reads the ICS fixture's events; CalDAV has tests/test_caldav.py")
    sync(app, integration)
    events = owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22").json()["events"]
    call = next(e for e in events if e["title"] == "Port Louis call")
    goal = owner.post(f"/ui/api/events/{call['id']}/goal").json()
    assert (goal["title"], goal["horizon"], goal["period_start"], goal["start_time"], goal["end_time"], goal["tags"]) == \
        ("Port Louis call", "day", "2026-10-21", "14:00", "15:00", ["work"])
    assert owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22").json()["events"]
    refreshed = next(e for e in owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22").json()["events"] if e["id"] == call["id"])
    assert refreshed["goal_ids"] == [goal["id"]]

    other = owner.post("/ui/api/goals", json={"title": "Prepare the call", "horizon": "day", "date": "2026-10-21"}).json()
    linked = owner.post(f"/ui/api/events/{call['id']}/links", json={"goal_id": other["id"]}).json()
    assert linked["goal_ids"] == [goal["id"], other["id"]]
    assert owner.post(f"/ui/api/events/{call['id']}/links", json={"goal_id": "01JNOPE000000000000000000"}).status_code == 404

    # Links survive a re-sync that changes the event, and go when the event is really gone.
    remote.edit()
    sync(app, integration)
    assert next(e for e in owner.get("/ui/api/events?from=2026-10-21&to=2026-10-22").json()["events"] if e["id"] == call["id"])["goal_ids"] == [goal["id"], other["id"]]
    assert owner.delete(f"/ui/api/events/{call['id']}/links/{other['id']}").status_code == 204
    assert owner.delete(f"/ui/api/events/{call['id']}/links/{other['id']}").status_code == 404
    remote.delete()
    sync(app, integration)
    assert conn.execute("SELECT COUNT(*) FROM item_goal_link").fetchone()[0] == 0

    allday = next(e for e in owner.get("/ui/api/events?from=2026-10-24&to=2026-10-25").json()["events"] if e["title"] == "Conference")
    g = owner.post(f"/ui/api/events/{allday['id']}/goal").json()
    assert (g["period_start"], g["start_time"]) == ("2026-10-24", None)


def test_integration_routes_need_a_session(client):
    assert client.get(INT).status_code == 401
    assert client.get("/ui/api/events?from=2026-10-21&to=2026-10-22").status_code == 401


# --- the CLI: loam integration check <id> ------------------------------------------------------------------------------------


def test_integration_check_prints_counts_only(owner, remote, integration, settings, conn):
    if remote.body["kind"] != "ics":
        pytest.skip("reads the ICS fixture's events; CalDAV has tests/test_caldav.py")
    from loam import cli
    lines = []
    assert cli.integration_check(conn, settings, integration, lines.append, transport=remote.transport, now=NOW) == 0
    text = "\n".join(lines)
    assert "events: 16" in text and "series: 5" in text and "exdates: 1" in text and "overrides: 5" in text
    assert "instances_in_window:" in text and "window: 2026-08-21 to 2027-11-24" in text
    assert "Port Louis" not in text and SECRET_URL not in text and "SUPERSECRET" not in text
    assert "secrets: url=TEST_ICS_URL via the environment or loam's store" in text


@pytest.mark.parametrize("asked", [10.0 ** 9, float("inf"), float("nan")])
def test_a_remote_asking_to_wait_forever_waits_six_hours_at_most(app, owner, kinds, conn, asked):
    """A 429 that asks for a year, forever or nonsense makes the next run wait the longest backoff, no
    more (and never crashes the run's bookkeeping); a remote that asks for a sane wait gets it (tests/test_mattermost.py)."""
    kinds(fake_kind("limited", pull=lambda c, s, w: (_ for _ in ()).throw(core.RetryableError("too many requests", asked))))
    iid = make(owner, "limited", interval_s=60)
    d = detail(owner, iid)
    assert d["health"] == "failing" and datetime.fromisoformat(d["next_run_at"]) - NOW == store.MAX_BACKOFF
    assert core.wait_s(asked) == 6 * 3600 and core.wait_s(30.0) == 30.0 and core.wait_s(-5.0) == 0.0 and core.wait_s(None) is None
