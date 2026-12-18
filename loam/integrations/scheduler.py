"""The background scheduler: one asyncio task ticking every 30 s.

Due runs execute through asyncio.to_thread under a semaphore of 2, each with a 120 s wait. A timed-out run
is logged as an error, but its lock stays held until the worker thread really exits: a Python thread can't
be killed, and its late result must not race the next run's snapshot deletes. The scheduler never waits on
one integration to start another, and "Sync now" bypasses backoff. Locks live in memory, so a restart
leaves nothing "running".

The memories loam makes for agents (loam.memory) run as a job of its own under the same lock, between syncs:
Honcho's integration's job (`MEMORY`), at each tick, its nightly dream (`DREAM`), at the first tick it's due, ahead of the memory job, and the filing of Granola's meetings into their
vault (loam.meetings), a job of the vault's (`MEETINGS`), at each tick: under the vault's lock, so never at once
with its sync or an editor save. So is writing a vault's generated indexes (loam.vault_index, `INDEX`), at a tick
when one's rendering isn't the note.

loam's own backup (loam.backups) is a job of no integration's: at a tick it's due, one at a time, in a thread of
its own, so a large first copy of the attachments holds up no tick. Right after it, in the same thread, git tidies the
notes kept in loam (loam.notes_backup.tidy) under their vault's run lock; without a backup folder, at the backup's time
all the same (`_tidied`, in memory: a start waits for the next night). So is the daily check for a newer release (loam.releases):
at each tick, in a thread, while none runs; it asks GitHub only when it's due.
"""

import asyncio
import concurrent.futures
import logging
import threading
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta

from loam import attachments, backups, briefing_trial, chat, contact_merge, gateway, goals, meetings, memory, notes_backup, refusals, releases, runs, search, secrets, share, targets, vault_index
from loam.http import ApiError
from loam.integrations import core, engine, store

log = logging.getLogger("loam")

TICK = 30.0
RUN_TIMEOUT = 120.0
CONCURRENCY = 2
WRITE_WAIT = 20.0  # a write waits this long for a running sync before answering 409
PURGE_EVERY = timedelta(days=1)
MEMORY = memory.TRIGGER  # a trigger of its own, not a sync: writing what waits for Honcho
DREAM = memory.DREAM  # asking Honcho for the night's dream
MEETINGS = meetings.TRIGGER  # and filing Granola's meetings into their vault
INDEX = vault_index.TRIGGER  # and writing a vault's generated indexes
JOBS = (MEMORY, DREAM, MEETINGS, INDEX)  # triggers that aren't syncs: no sync is logged for them


class Scheduler:
    def __init__(self, env: engine.Env, *, tick: float = TICK, run_timeout: float = RUN_TIMEOUT, concurrency: int = CONCURRENCY):
        self.env = env
        self.tick_s, self.run_timeout = tick, run_timeout
        self._sem = asyncio.Semaphore(concurrency)
        self._locks: dict[int, threading.Lock] = defaultdict(threading.Lock)
        self._tasks: set[asyncio.Task] = set()
        self._loop_task: asyncio.Task | None = None
        self._last_purge = datetime.now(UTC)
        self._backup: asyncio.Task | None = None  # the backup running, if one is
        self._tidied = datetime.now(UTC)  # without a backup folder: when the notes kept in loam were last tidied
        self._deliveries: asyncio.Task | None = None  # your targets' deliveries being sent, if they are
        self._release: asyncio.Task | None = None  # the check for a newer release, if one runs
        if env is not None:
            env.holding = self.holding  # a run that writes into the library takes its lock too (a pull's Shelf)

    # --- lifecycle -------------------------------------------------------------------------------------

    def start(self) -> None:
        self._loop_task = asyncio.create_task(self._loop(), name="loam-scheduler")

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Scheduler tick failed")
            await asyncio.sleep(self.tick_s)

    # --- what a tick does --------------------------------------------------------------------------------

    async def tick(self, now: datetime | None = None) -> list[int]:
        """Start every due integration (without waiting for any), then every due job, and purge soft-deleted goals
        once a day. Returns the syncs started."""
        now = now or self.env.now()
        if now - self._last_purge >= PURGE_EVERY:
            self._last_purge = now
            await asyncio.to_thread(self._purge)
        due = await asyncio.to_thread(self._due, now)
        started = [i for i in due if self.spawn(i, "schedule")]
        for i in await asyncio.to_thread(self._dream_due, now):  # before the memory job, which may be due at every tick (a
            self.spawn(i, DREAM)  # backlog, a sweep Honcho won't finish) and would hold the lock: the dream is once a night
        for i in await asyncio.to_thread(self._memory_due):
            self.spawn(i, MEMORY)  # held by the dream: the next tick
        for i in await asyncio.to_thread(self._meetings_due):
            self.spawn(i, MEETINGS)
        for i in await asyncio.to_thread(self._index_due):  # held by the meetings' job or a sync: the next tick
            self.spawn(i, INDEX)
        if (self._backup is None or self._backup.done()) and await asyncio.to_thread(self._backup_due, now):
            self._backup = asyncio.create_task(asyncio.to_thread(self._take_backup, now), name="loam-backup")
            self._tasks.add(self._backup)
            self._backup.add_done_callback(self._tasks.discard)
        if self._deliveries is None or self._deliveries.done():
            self._deliveries = asyncio.create_task(self._deliver(), name="loam-targets")
            self._tasks.add(self._deliveries)
            self._deliveries.add_done_callback(self._tasks.discard)
        if (self._release is None or self._release.done()) and releases.checks(self.env.settings):  # a checkout: no thread
            self._release = asyncio.create_task(asyncio.to_thread(self._check_release, now), name="loam-release")
            self._tasks.add(self._release)
            self._release.add_done_callback(self._tasks.discard)
        return started

    def _due(self, now: datetime) -> list[int]:
        with self.env.connect() as conn:
            return store.due_integrations(conn, now)

    def _memory_due(self) -> list[int]:
        with self.env.connect() as conn:
            return memory.due(conn)

    def _dream_due(self, now: datetime) -> list[int]:
        with self.env.connect() as conn:
            return memory.dream_due(conn, now, self.env.settings.timezone)

    def _meetings_due(self) -> list[int]:
        with self.env.connect() as conn:
            return meetings.due(conn, self.env.now())

    def _index_due(self) -> list[int]:
        with self.env.connect() as conn:
            return vault_index.due(conn, self.env.now())

    def _backup_due(self, now: datetime) -> bool:
        with closing(self.env.connect()) as conn:
            if backups.folder(self.env.settings) is None:  # no backup, but the notes are tidied at its time all the same
                return self._tidied < backups.night(conn, self.env.settings, now)
            return backups.due(conn, self.env.settings, now)

    def _take_backup(self, now: datetime) -> None:
        try:
            with closing(self.env.connect()) as conn:
                if backups.run(conn, self.env.settings, now) or backups.folder(self.env.settings) is None:
                    self._tidied = now
                    notes_backup.tidy(conn, self.holding)
        except Exception:
            log.exception("Backup job")  # its outcome couldn't be kept: tried again at the next tick

    def _check_release(self, now: datetime) -> None:
        try:
            with closing(self.env.connect()) as conn:
                if releases.due(conn, self.env.settings, now):
                    releases.check(conn, self.env.settings, now, core.HttpClient(self.env.transport))
        except Exception:
            log.exception("Release check")  # its outcome couldn't be kept: tried again at the next tick

    async def _deliver(self) -> None:
        try:
            await targets.deliver(self.env)
        except Exception:
            log.exception("Targets' deliveries")  # what's due stays pending: tried again at the next tick

    def _purge(self) -> None:
        with self.env.connect() as conn:
            goals.purge_deleted(conn)
            attachments.purge(conn)
            store.purge_links(conn)
            gateway.purge(conn)
            secrets.purge(conn)  # the secret store's audit after a year (ADR 0061)
            memory.purge(conn)  # memories Honcho didn't take within a week
            runs.purge(conn)  # transcripts after 30 days
            chat.purge(conn)  # changes in place's requests after 30 days (#87)
            share.purge(conn)  # share links past their 14 days
            briefing_trial.purge(conn)  # Try it's results past a day, and trials past their time
            contact_merge.purge(conn)  # merges' snapshots past their 30 days, for an undo (ADR 0065)
            refusals.purge(conn)  # dismissed refusals past the 30 days the Inbox lists
            targets.purge(conn, self.env.now())  # your targets' deliveries past their 30 days
            if fixed := search.rebuild(conn):  # the search index's safety net: with the triggers working, nothing
                log.warning("search index: rebuild fixed %d documents", fixed)

    def is_running(self, integration_id: int) -> bool:
        return self._locks[integration_id].locked()

    @contextmanager
    def holding(self, integration_id: int, timeout: float = WRITE_WAIT, place: str = "calendar", busy: Exception | None = None):
        """A write takes the integration's run lock: a sync that pulled before the write can't apply
        its older copy over it afterwards, and the next sync starts from the written version. Held past `timeout`:
        409 busy, or `busy` (a run's, which isn't a request: core.RetryableError)."""
        lock = self._locks[integration_id]
        if not lock.acquire(timeout=timeout):
            raise busy or ApiError(409, "busy", f"The {place} is syncing; try again in a moment")
        try:
            yield
        finally:
            lock.release()

    def spawn(self, integration_id: int, trigger: str) -> bool:
        """Start a run unless one is in progress (or its timed-out thread hasn't exited yet). Call on the loop."""
        lock = self._locks[integration_id]
        if not lock.acquire(blocking=False):
            return False
        task = asyncio.create_task(self._run(integration_id, trigger, lock), name=f"loam-sync-{integration_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    def spawn_from_thread(self, loop: asyncio.AbstractEventLoop, integration_id: int, trigger: str) -> bool:
        """spawn() for request handlers, which run in the threadpool: the task is created on the loop."""
        done: concurrent.futures.Future[bool] = concurrent.futures.Future()
        loop.call_soon_threadsafe(lambda: done.set_result(self.spawn(integration_id, trigger)))
        return done.result(timeout=5)

    async def run_now(self, integration_id: int, trigger: str = "manual") -> bool:
        """Spawn and wait for the run to finish (or time out). For tests and the CLI; the API doesn't wait."""
        if not self.spawn(integration_id, trigger):
            return False
        await self.wait_idle()
        return True

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)  # gather of tasks already done doesn't yield, so their discard (a callback) runs now

    async def _run(self, integration_id: int, trigger: str, lock: threading.Lock) -> None:
        cancelled = threading.Event()
        started = threading.Event()
        claim = threading.Lock()  # who releases the run lock: the thread once it starts, or this task if it never will

        def give_up() -> None:
            if cancelled.is_set():
                return  # once: a cancel while recording a timeout comes after it
            cancelled.set()  # a thread that started keeps the lock until it exits; it will not write anything more
            with claim:
                if not started.is_set():
                    lock.release()  # the thread never began (and now won't), so nobody else will release it

        try:
            async with self._sem:
                limit = self._limit(integration_id)
                try:
                    await asyncio.wait_for(asyncio.to_thread(self._worker, integration_id, trigger, lock, cancelled, started, claim), limit)
                except TimeoutError:
                    give_up()
                    if trigger not in JOBS:
                        await asyncio.to_thread(engine.record_timeout, self.env, integration_id, trigger, limit)
        except asyncio.CancelledError:  # waiting for a slot (shutdown), or for the thread
            give_up()
            raise

    def _limit(self, integration_id: int) -> float:
        """How long a run may take: the scheduler's limit, or longer for a kind that says it needs it (a vault's first
        clone, `run_timeout`). One row by its key, read on the loop: it doesn't wait for a free thread."""
        if self.env is None:  # tests that drive the scheduler without one
            return self.run_timeout
        with self.env.connect() as conn:
            row = conn.execute("SELECT kind FROM integration WHERE id = ?", (integration_id,)).fetchone()
        return max(self.run_timeout, getattr(core.KINDS.get(row["kind"]) if row else None, "run_timeout", 0))

    def _worker(self, integration_id: int, trigger: str, lock: threading.Lock, cancelled: threading.Event, started: threading.Event,
                claim: threading.Lock) -> None:
        """A sync run, a memory job, a dream job, a meetings job or an index job. One whose task gave up before it began
        doesn't run: the task released the lock already."""
        with claim:
            if cancelled.is_set():
                return
            started.set()
        try:
            if trigger == MEMORY:
                memory.work(self.env, integration_id, cancelled)
                return
            if trigger == DREAM:
                memory.dream(self.env, integration_id, cancelled)
                return
            if trigger == MEETINGS:
                meetings.work(self.env, integration_id, cancelled)
                return
            if trigger == INDEX:
                vault_index.work(self.env, integration_id, cancelled)
                return
            engine.run_integration(self.env, integration_id, trigger, cancelled)
        except Exception:
            log.exception("Integration %s %s crashed", integration_id, trigger if trigger in JOBS else "run")
        finally:
            lock.release()
        return None
