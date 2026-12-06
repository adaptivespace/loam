// The offline view (ADR 0055): what the board last read from the server, kept in this browser's IndexedDB, so
// loam opens with no connection on today's goals and events. Online nothing changes: every read still goes to the
// server, and its answer is kept on the way through. Offline (a network error, as api.ts says it), a range the page
// hasn't read yet is filled from the newest kept answer that covers it, adding only what the page doesn't hold, so a
// fresher copy is never replaced by an older one; with none, its read fails as before ("Not available offline").
//
// What is kept: the window, read in one go at most every 5 minutes while loam is open (sync), and the last ranges
// you looked at, as the board read them. Written by the page, never by the service worker (ADR 0053), so one
// database holds everything of yours on the device: a logout or a revoked session wipes it, in every tab
// (session.svelte.ts), and it isn't shown once the window was last read 7 days ago (shown). The outbox (outbox.svelte.ts, ADR 0057) is its
// second version: the changes made here that the server hasn't confirmed yet. The worker's Background Sync sends those,
// taking rows off or marking them, and never creates the database (public/sw.js).

import { HttpError } from './api';
import { connection } from './connection.svelte';
import { addDays, periodStart, shift, type Horizon } from './periods';

const DB = 'loam-offline';
/** The schema, a step per version: step i takes the database from version i to i + 1. A step that has shipped never
 *  changes; a change is a new step. public/sw.js's SCHEMA follows it: the version whose outbox rows its Background
 *  Sync knows how to send. */
const STEPS: ((db: IDBDatabase) => void)[] = [
  (db) => {
    db.createObjectStore('slices', { keyPath: 'key' }); // a server answer for one range, by Range key
    db.createObjectStore('meta'); // 'me': the session without its CSRF token; 'synced': when the window was last read whole
  },
  (db) => {
    // the writes not confirmed yet, in the order they were made (the browser numbers them, across tabs too)
    db.createObjectStore('outbox', { keyPath: 'seq', autoIncrement: true });
  },
];

/** A range the board reads: goals of one horizon in [from, to) (life: null, null), or the calendar's events. */
export type Range = { kind: 'goals' | 'events'; horizon: Horizon | null; from: string | null; to: string | null };
/** A kept answer: the range it was for, when it came (ms), and the answer as the server gave it. */
export type Slice = Range & { key: string; at: number; data: unknown };
type GoalLike = { id: string; parent_id: string | null; horizon: Horizon | null; period_start: string | null };

// staff-engineer: the window is read again at most every 5 minutes (refresh in App, every minute while visible), on top
// of the board's own reads, which keep what's on screen fresher. A change made after the last read of its range isn't in
// the offline view until the next one; the outbox keeps your own changes on disk until the server has them.
const EVERY = 5 * 60_000;
/** Ranges outside the window kept from what you looked at, newest first: about three screens of the board. */
const LOOKED_AT = 24;
/** The cutoff: what's kept isn't shown once the window was last read whole this long ago. */
const CUTOFF = 7 * 86_400_000;
/** Nor kept older than this: the cutoff would hide them anyway. */
const MAX_AGE = CUTOFF;

const keyOf = (r: Range) => `${r.kind}|${r.horizon}|${r.from}|${r.to}`;

/** What a sync keeps for `today`: days, and their calendar events, from last week's Monday to the end of the third week
 *  ahead (decision 3); weeks over the same days, so Week focus is whole anywhere in them; month, quarter and year
 *  their current period ±1; life whole. */
export function windowOf(today: string): Range[] {
  const week = periodStart('week', today)!;
  const days = { from: addDays(week, -7), to: addDays(week, 28) };
  const around = (h: 'month' | 'quarter' | 'year'): Range => {
    const now = periodStart(h, today)!;
    return { kind: 'goals', horizon: h, from: shift(h, now, -1), to: shift(h, now, 2) };
  };
  return [
    { kind: 'goals', horizon: 'day', ...days },
    { kind: 'goals', horizon: 'week', ...days },
    around('month'), around('quarter'), around('year'),
    { kind: 'goals', horizon: 'life', from: null, to: null },
    { kind: 'events', horizon: null, ...days },
  ];
}

/** The newest kept answer whose range holds all of `want`'s. */
export function covering(slices: Slice[], want: Range): Slice | undefined {
  const holds = (s: Slice) => want.from === null || want.to === null
    ? s.from === want.from && s.to === want.to
    : s.from !== null && s.to !== null && s.from <= want.from && want.to <= s.to;
  return slices.filter((s) => s.kind === want.kind && s.horizon === want.horizon && holds(s)).sort((a, b) => b.at - a.at)[0];
}

/** A wider answer's goals as the server would list `want`: the goals in its range, and every goal below them
 *  (include=subtree, loam.goals.list_goals). A recurring child is the occurrence the wider answer chose for its parent,
 *  which depends on the parent alone, so it is the same one. */
export function within<G extends GoalLike>(goals: G[], want: Range): G[] {
  const ids = new Set(goals.filter((g) => g.horizon === want.horizon && (want.from === null || (g.period_start !== null && g.period_start >= want.from && g.period_start < want.to!))).map((g) => g.id));
  for (let grew = true; grew;) {
    grew = false;
    for (const g of goals) {
      if (g.parent_id && ids.has(g.parent_id) && !ids.has(g.id)) {
        ids.add(g.id);
        grew = true;
      }
    }
  }
  return goals.filter((g) => ids.has(g.id));
}

/** Whether what's kept may be shown at `now`: the window was read whole (synced) less than 7 days before. A device
 *  that hasn't reached the server for that long may be lost, and the server couldn't tell it its session was revoked:
 *  it asks for a login instead. Never read whole, nothing is shown either. */
export const shown = (synced: number | null | undefined, now: number) => !!synced && now - synced < CUTOFF;

/** The kept answers a sync drops: those not of the window, past the LOOKED_AT newest of them or older than MAX_AGE. */
export function dropped(slices: Slice[], window: Range[], now: number): string[] {
  const keep = new Set(window.map(keyOf));
  return slices.filter((s) => !keep.has(s.key)).sort((a, b) => b.at - a.at)
    .filter((s, i) => i >= LOOKED_AT || now - s.at > MAX_AGE).map((s) => s.key);
}

// --- IndexedDB -----------------------------------------------------------------------------------------------------
// Never throws: the offline view is a fallback, and a browser that refuses IndexedDB (a private window) just has none.

let opened: Promise<IDBDatabase | null> | undefined;
/** Set by wipe until a session is read again (resume): a read on its way as you logged out, in this tab or another
 *  (session.svelte.ts tells every tab), keeps nothing. */
let wiped = false;

function open(): Promise<IDBDatabase | null> {
  opened ??= new Promise((resolve) => {
    let settled = false;
    const give = (db: IDBDatabase | null) => {
      settled = true;
      resolve(db);
    };
    try {
      const req = indexedDB.open(DB, STEPS.length);
      req.onupgradeneeded = (e) => {
        for (let v = e.oldVersion; v < STEPS.length; v++) STEPS[v](req.result);
      };
      req.onsuccess = () => {
        const db = req.result;
        if (settled) return db.close(); // it came after it was given up on (blocked): let it go
        // A newer build's page upgrading the schema, or a wipe deleting it, waits for this page to let go.
        db.onversionchange = () => {
          db.close();
          opened = undefined;
        };
        give(db);
      };
      // Failed, or blocked by another tab: none this time, and the next call tries again.
      req.onerror = req.onblocked = () => {
        if (settled) return;
        opened = undefined;
        give(null);
      };
    } catch {
      resolve(null);
    }
  });
  return opened;
}

/** One transaction; resolves once it has committed, with what `fn`'s getter reads then, or undefined if it failed. */
async function tx<T>(stores: string[], mode: IDBTransactionMode, fn: (t: IDBTransaction) => () => T): Promise<T | undefined> {
  if (wiped) return undefined;
  const db = await open();
  if (!db || wiped) return undefined;
  return new Promise((resolve) => {
    try {
      const t = db.transaction(stores, mode);
      const read = fn(t);
      t.oncomplete = () => resolve(read());
      t.onabort = () => resolve(undefined); // a failed request (the quota) aborts its transaction
    } catch {
      resolve(undefined);
    }
  });
}

const slices = () => tx(['slices'], 'readonly', (t) => {
  const req = t.objectStore('slices').getAll();
  return () => req.result as Slice[];
});

function put(...answers: Slice[]) {
  return tx(['slices'], 'readwrite', (t) => {
    for (const s of answers) t.objectStore('slices').put(s);
    return () => undefined;
  });
}

const slice = (r: Range, data: unknown, at: number): Slice => ({ ...r, key: keyOf(r), at, data });

/** No connection, as api.ts says it (status 0): no answer, a timeout, or a gateway's 5xx. */
export const unreachable = (err: unknown) => err instanceof HttpError && err.status === 0;

let syncing = false;

export const offline = {
  /** `ask`'s answer for `range`, kept on the way through as `keep` has it; its error as it is. Dated when asked, so a
   *  later read of the same goal, as a column's after a tick, outranks it even when this one arrives last. */
  async read<T>(range: Range, ask: () => Promise<T>, keep: (data: T) => unknown = (d) => d): Promise<T> {
    const at = Date.now();
    const data = await ask();
    void put(slice(range, keep(data), at));
    return data;
  },

  /** The newest kept answer that covers `range`, if any: what the server said for it, or for wider days, back then. */
  async kept<T>(range: Range): Promise<T | undefined> {
    return covering((await slices()) ?? [], range)?.data as T | undefined;
  },

  /** Read the window whole and keep it, with the time, in one transaction, dropping what's no longer kept: all or
   *  nothing, so "last synced" is the time of a whole window. At most every EVERY unless `now`; one at a time. */
  async sync(today: string, read: (r: Range) => Promise<unknown>, now = false) {
    if (wiped || syncing || (!now && connection.synced && Date.now() - connection.synced < EVERY)) return;
    syncing = true;
    try {
      const window = windowOf(today);
      const at = Date.now(); // when asked, as read()
      const answers = await Promise.all(window.map(read));
      // Pruned first, in a transaction of its own: in the writes' one, a write over the quota would abort the pruning
      // too, and the database would never get its room back.
      await tx(['slices'], 'readwrite', (t) => {
        const store = t.objectStore('slices');
        const all = store.getAll();
        all.onsuccess = () => dropped(all.result, window, at).forEach((key) => store.delete(key));
        return () => undefined;
      });
      const done = await tx(['slices', 'meta'], 'readwrite', (t) => {
        window.forEach((r, i) => t.objectStore('slices').put(slice(r, answers[i], at)));
        t.objectStore('meta').put(at, 'synced');
        return () => true;
      });
      if (done) connection.synced = at;
    } catch {
      // offline, or a read refused: the last whole window stays
    } finally {
      syncing = false;
    }
  },

  get: <T>(key: string) => tx(['meta'], 'readonly', (t) => {
    const req = t.objectStore('meta').get(key);
    return () => req.result as T | undefined;
  }),

  put: (key: string, value: unknown) => tx(['meta'], 'readwrite', (t) => {
    t.objectStore('meta').put(value, key);
    return () => undefined;
  }),

  /** The outbox's rows (outbox.svelte.ts), oldest first; undefined when the database can't be read. */
  queued: <T>() => tx(['outbox'], 'readonly', (t) => {
    const req = t.objectStore('outbox').getAll();
    return () => req.result as T[];
  }),

  /** Keep an outbox row; its `seq`, the browser's number for a new one, or undefined when it couldn't be kept. */
  queue: (row: object) => tx(['outbox'], 'readwrite', (t) => {
    const req = t.objectStore('outbox').put(row);
    return () => req.result as number;
  }),

  /** Whether an outbox row is still there: false once another tab, or the service worker, sent it. */
  holds: (seq: number) => tx(['outbox'], 'readonly', (t) => {
    const req = t.objectStore('outbox').count(seq);
    return () => req.result > 0;
  }),

  unqueue: (...seqs: number[]) => tx(['outbox'], 'readwrite', (t) => {
    for (const seq of seqs) t.objectStore('outbox').delete(seq);
    return () => undefined;
  }),

  /** Delete everything kept here, and keep nothing until a session is read again: on logout, or a revoked session,
   *  in every tab (session.svelte.ts's wipe). A tab that deletes it again only finds it gone, or takes what a
   *  request of its own, on its way across the first, made again. */
  wipe: () => new Promise<void>((done) => {
    wiped = true;
    connection.synced = null;
    try {
      const req = indexedDB.deleteDatabase(DB); // this page's connection closes itself (onversionchange)
      req.onsuccess = req.onerror = req.onblocked = () => done();
    } catch {
      done();
    }
  }),

  /** Keep again after a wipe: a session was read from the server (session.loadMe), so this is its browser again. */
  resume: () => void (wiped = false),

  /** Ask the browser to keep this site's data under storage pressure: Chrome grants it to an installed app, or
   *  one used often, without asking. Denied, the cache is still kept until the device runs short of space. */
  persist: () => void navigator.storage?.persist?.().catch(() => false),
};
