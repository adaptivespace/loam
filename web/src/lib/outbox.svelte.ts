// The outbox (ADR 0057): every write that may wait for a connection (a tick or untick, a capture, a change to a
// goal whose capture the server hasn't confirmed) is kept in IndexedDB first, then sent, and taken off once the server
// has it. The same path online and offline, so a page closed mid-request loses nothing, and a reload offline shows
// what's waiting. Sent one at a time, in the order made, so a subgoal's capture always follows its parent's.
//
// Each queued request is safe to send twice (ADR 0057): a create carries its ULID, a PATCH sets values, a delete or a
// restore of what already is succeeds. So a request that may have reached the server (a timeout) is just sent again.
//
// What an answer means:
//   - none, a timeout, a gateway's 5xx (api.ts: status 0), or loam's own 5xx: it stays, and the outbox tries again,
//     sooner at first, then every 30 s while anything waits;
//   - 401: it waits for the login (api.ts shows the session-expired modal, then sends it again);
//   - 403 csrf: a fresh token from GET /ui/api/me, and once more (api.ts, as for any write);
//   - any other 4xx: it goes to "Couldn't sync" with what the server said, and the changes made after it to the same
//     goal wait behind it, until it's discarded or (a capture whose parent is gone) added as a top-level goal.

import { HttpError, request } from './api';
import { offline } from './offline';
import { periodEnd, type Horizon } from './periods';
import { loadMe } from './session.svelte';
import { toast } from './toasts.svelte';

export type Method = 'POST' | 'PATCH' | 'DELETE';
/** One write, as kept: what to send, and what the board and "Couldn't sync" show of it. */
export type Entry = {
  /** Its place in the order; the browser's key for it (negative: kept in this page only, IndexedDB refused it). */
  seq: number;
  /** The goal it writes: a later write to it waits while an earlier one is in "Couldn't sync". */
  goal: string;
  /** What you did ("Tick", "Capture", …) and the goal's title then, for "Couldn't sync". */
  label: string;
  title: string;
  method: Method;
  /** Under /ui/api. */
  path: string;
  body?: Record<string, unknown>;
  /** The goal as the board showed it after this write (null: gone), shown again after a reload until it's sent. */
  local: unknown;
  /** A subgoal's capture: where its parent was, for "Add as a top-level goal" when the parent is gone. */
  slot?: { horizon: string; date: string | null };
  /** When it was made (ms). */
  at: number;
  /** In "Couldn't sync": the server's status and message. */
  failed?: { status: number; message: string };
};
export type Draft = Omit<Entry, 'seq' | 'at' | 'failed'>;

/** What a write's promise gives when another tab, or the service worker, sent it: no answer to show, so read again. */
export const ELSEWHERE = Symbol('sent elsewhere');
/** A write's promise rejects with this once it's in "Couldn't sync", or discarded from there: the list says why. */
export class Unsynced extends Error {}

/** Where the outbox is kept: offline.ts's database (a fake one in the tests). */
export type Disk = Pick<typeof offline, 'queued' | 'queue' | 'holds' | 'unqueue'>;

const TIMEOUT = 10_000; // one bar of signal
const EVERY = 30_000;
type Waiter = { resolve: (reply: unknown) => void; reject: (err: Error) => void };

export class Outbox {
  /** Not confirmed yet, oldest first: waiting, or in "Couldn't sync" (failed). */
  entries = $state.raw<Entry[]>([]);
  /** Sending what was waiting, not only a change just made: the banner's "Syncing N…". */
  replaying = $state(false);
  /** Sending, or about to: from a write's hand-over to the end of the replay that sends it. Not, the banner says
   *  "N changes waiting" while anything does, online too. */
  active = $state(false);

  private waiters = new Map<number, Waiter>();
  private saving: Promise<unknown> = Promise.resolve();
  private running: Promise<void> | undefined;
  private again = false;
  /** Read a fresh CSRF token before the next send: at first, and after anything stopped a replay. */
  private stale = true;
  /** A 401 stopped it: it waits for a login (App), not the timer. */
  private paused = false;
  private tries = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private memory = 0;
  /** What a write waits for before it's sent, besides the writes before it: the board's own earlier requests for the
   *  same goal or series (GoalStore.queued). In this page only; after a reload there are none. */
  private after = new Map<Entry, Promise<unknown>>();

  constructor(private disk: Disk = offline, private token: () => Promise<unknown> = () => loadMe({ timeout: TIMEOUT })) {}

  get waiting(): Entry[] {
    return this.entries.filter((e) => !e.failed);
  }

  get failed(): Entry[] {
    return this.entries.filter((e) => e.failed);
  }

  /** Whether a write to this goal is waiting: its row shows "saving". */
  has(goal: string): boolean {
    return this.entries.some((e) => e.goal === goal && !e.failed);
  }

  /** Whether the goal's capture hasn't reached the server: changes to it may wait for a connection too. */
  unsynced(goal: string): boolean {
    return this.entries.some((e) => e.goal === goal && e.method === 'POST' && e.path === '/goals');
  }

  /** Keep `draft`, then send it with what's before it. Resolves with the server's answer (ELSEWHERE when another tab or
   *  the service worker sent it); rejects with Unsynced once it's in "Couldn't sync". Pending while offline. */
  add(draft: Draft, after?: Promise<unknown>): Promise<unknown> {
    // Listed at once, so the goal is known to be waiting (its row, unsynced) before it's on disk; sent once it is.
    const entry: Entry = { ...draft, seq: 0, at: Date.now() };
    this.entries = [...this.entries, entry];
    this.active = true;
    if (after) this.after.set(entry, after);
    const sent = new Promise<unknown>((resolve, reject) => {
      // One at a time, so the order kept is the order made.
      this.saving = this.saving.then(async () => {
        // The browser numbers it. A copy without the board's reactive proxies, which IndexedDB can't store.
        const { seq: _, ...row } = $state.snapshot(entry);
        const seq = await this.disk.queue(row);
        if (seq === undefined && !this.memory) toast('Kept in this tab only: keep loam open until it syncs', { tone: 'error' });
        entry.seq = seq ?? -++this.memory;
        this.waiters.set(entry.seq, { resolve, reject });
        void this.flush(false);
      });
    });
    sent.catch(() => {}); // its caller hears of it; nothing else must
    return sent;
  }

  /** What was kept before this page loaded (a reload, a launch offline), in order. Those that will be sent, with a
   *  promise of each one's answer as add's, for the board to show them as it did. */
  async restore(): Promise<{ entry: Entry; sent: Promise<unknown> }[]> {
    const rows = (await this.disk.queued<Entry>()) ?? [];
    const known = new Set(this.entries.map((e) => e.seq));
    this.entries = [...rows.filter((r) => !known.has(r.seq)), ...this.entries];
    const kept = this.sendable(rows).map((entry) => ({ entry, sent: this.wait(entry.seq) }));
    void this.flush(); // at once, "Syncing N…": offline, it backs off and tries again every 30 s
    return kept;
  }

  /** loam went to the background (App): with writes waiting, ask for Background Sync now, as a send on weak signal
   *  may take 10 s to stop, and loam may be closed before then. A sync while the page lives waits for its lock, and
   *  the page takes what the worker sent as sent elsewhere. */
  hidden() {
    if (this.waiting.length) syncLater();
  }

  /** A session was just read (App's boot): its CSRF token is fresh, so the next send needn't read it again. */
  fresh() {
    this.stale = false;
  }

  /** Send what's waiting, in order, until it's all sent, something stops it (no connection, a 401), or only what waits
   *  behind "Couldn't sync" is left. `replay`: what was waiting, so the banner says "Syncing N…". */
  flush(replay = true): Promise<void> {
    if (this.running) {
      this.again = true;
      return this.running;
    }
    this.active = true;
    this.running = (async () => {
      clearTimeout(this.timer);
      await this.saving;
      this.paused = false;
      let stopped = false;
      if (replay && this.next()) this.replaying = true;
      try {
        await lock(async () => {
          for (let e = this.next(); e; e = this.next()) {
            if (!(await this.deliver(e))) {
              stopped = true;
              break;
            }
          }
        });
      } finally {
        this.replaying = false;
        this.running = undefined;
        this.tries = stopped ? this.tries + 1 : 0;
        if (this.again && !stopped) {
          this.again = false;
          void this.flush(replay);
        } else {
          this.active = false;
          if (stopped && !this.paused) syncLater(); // no connection: the worker sends it when one comes, loam closed or not
          this.schedule(stopped);
        }
      }
    })();
    return this.running;
  }

  /** Take a write out of "Couldn't sync", with the later writes to its goal that waited behind it, captures of subgoals
   *  under it included: the board goes back to the server's copy. */
  async discard(seq: number) {
    const i = this.entries.findIndex((e) => e.seq === seq);
    if (i < 0) return;
    // Its goal, and every goal captured under one that goes, however deep: a grandchild's capture, a subgoal's tick.
    const goals = new Set([this.entries[i].goal]);
    const gone = this.entries.filter((e, j) => {
      if (j < i || !(goals.has(e.goal) || goals.has(e.body?.parent_id as string))) return false;
      goals.add(e.goal);
      return true;
    });
    await this.disk.unqueue(...gone.map((e) => e.seq).filter((s) => s > 0));
    this.entries = this.entries.filter((e) => !gone.includes(e));
    for (const e of gone) this.after.delete(e);
    for (const e of gone) this.settle(e.seq, new Unsynced('Discarded'));
    this.schedule(false);
  }

  /** A subgoal's capture whose parent is gone, sent again as a top-level goal where its parent was. */
  async asTopLevel(seq: number) {
    const e = this.entries.find((x) => x.seq === seq);
    if (!e?.failed || !e.slot) return;
    // A checklist item (only those have a slot) takes its parent's slot, on the board as on the server.
    const { horizon, date } = e.slot;
    const local = e.local && { ...e.local, parent_id: null, parent: null, horizon, period_start: date, period_end: date && periodEnd(horizon as Horizon, date) };
    const { failed: _, ...again } = { ...e, body: { ...e.body, parent_id: null, horizon, date }, local };
    if (again.seq > 0) await this.disk.queue($state.snapshot(again));
    this.entries = this.entries.map((x) => (x === e ? again : x));
    await this.flush();
  }

  /** After a logout: nothing waits any more (the database is gone with it, offline.wipe). */
  reset() {
    clearTimeout(this.timer);
    this.saving = Promise.resolve();
    for (const seq of this.waiters.keys()) this.settle(seq, new Unsynced('Logged out'));
    this.entries = [];
    this.after.clear();
    [this.stale, this.paused, this.tries, this.active] = [true, false, 0, false];
  }

  // --- internals ---------------------------------------------------------------------------------------------------

  /** Those that will be sent: neither in "Couldn't sync" nor waiting behind one there, to the same goal or, for a
   *  subgoal's capture, to its parent. */
  private sendable(list: Entry[]): Entry[] {
    const held = new Set<string>();
    return list.filter((e) => {
      if (e.failed || held.has(e.goal) || held.has(e.body?.parent_id as string)) return void held.add(e.goal);
      return true;
    });
  }

  /** The first that will be sent, once it's kept (seq): none before it is, so none goes out of order. */
  private next(): Entry | undefined {
    const first = this.sendable(this.entries)[0];
    return first?.seq ? first : undefined;
  }

  /** Send one. False when it has to wait: no connection, the server down, or no session. */
  private async deliver(e: Entry): Promise<boolean> {
    // Sent by another tab or the service worker meanwhile (Background Sync): it's done, without an answer here.
    if (e.seq > 0 && (await this.disk.holds(e.seq)) === false) return this.sent(e, ELSEWHERE);
    try {
      // The board's own request for it before it (a restore before a tick), settled either way, or 10 s, whichever comes
      // first: one still out by then is stuck (a series edit behind a held write), and waiting on would stall all that's
      // behind this one. Sent anyway, the worst is a refusal, which "Couldn't sync" shows.
      let timer: ReturnType<typeof setTimeout> | undefined;
      await Promise.race([this.after.get(e), new Promise((r) => (timer = setTimeout(r, TIMEOUT)))]);
      clearTimeout(timer);
      this.after.delete(e);
      if (!this.entries.includes(e)) return true; // logged out meanwhile (reset): never sent
      if (this.stale) await this.token(); // the session's CSRF token, fresh: a login meanwhile, or a launch offline
      this.stale = false;
      return this.sent(e, await this.send(e));
    } catch (err) {
      if (!(err instanceof HttpError) || err.status === 0 || err.status >= 500 || err.status === 401) {
        this.stale = true;
        this.paused = err instanceof HttpError && err.status === 401;
        return false;
      }
      const failed: Entry = { ...e, failed: { status: err.status, message: err.message } };
      if (e.seq > 0) await this.disk.queue($state.snapshot(failed));
      this.entries = this.entries.map((x) => (x === e ? failed : x));
      this.settle(e.seq, new Unsynced(err.message));
      return true;
    }
  }

  /** The request; a 403 csrf is read afresh and sent once more by api.ts. */
  private send(e: Entry): Promise<unknown> {
    return request(e.method, e.path, e.body, { timeout: TIMEOUT });
  }

  private async sent(e: Entry, reply: unknown): Promise<true> {
    if (e.seq > 0) await this.disk.unqueue(e.seq);
    this.entries = this.entries.filter((x) => x !== e);
    this.after.delete(e);
    this.settle(e.seq, reply);
    return true;
  }

  private settle(seq: number, outcome: unknown) {
    const w = this.waiters.get(seq);
    this.waiters.delete(seq);
    if (outcome instanceof Unsynced) w?.reject(outcome);
    else w?.resolve(outcome);
  }

  private wait(seq: number): Promise<unknown> {
    const sent = new Promise<unknown>((resolve, reject) => this.waiters.set(seq, { resolve, reject }));
    sent.catch(() => {});
    return sent;
  }

  /** Again in a while: sooner after the first failures (2, 4, 8, 16 s), then every 30 s while anything waits. */
  private schedule(stopped: boolean) {
    clearTimeout(this.timer);
    if (this.paused || !this.next()) return;
    this.timer = setTimeout(() => void this.flush(), stopped ? Math.min(EVERY, 1000 * 2 ** this.tries) : EVERY);
  }
}

/** Background Sync (Chromium, ADR 0057): the browser wakes the service worker (public/sw.js) once the connection
 *  returns, and it sends what waits, with loam closed too. Registering again while one waits changes nothing. */
function syncLater() {
  type Syncing = ServiceWorkerRegistration & { sync?: { register(tag: string): Promise<void> } };
  void navigator.serviceWorker?.ready.then((r) => (r as Syncing).sync?.register('loam-outbox')).catch(() => {});
}

/** One replay at a time across this browser's tabs and its service worker (Background Sync). */
function lock(fn: () => Promise<void>): Promise<void> {
  const locks = typeof navigator === 'undefined' ? undefined : navigator.locks;
  return locks ? locks.request('loam-outbox', fn).then(() => {}) : fn();
}

export const outbox = new Outbox();
