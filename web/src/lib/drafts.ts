// A note's local draft: what you've typed, kept in this browser (IndexedDB) as you type, until a commit lands, so
// a reload, a crash or a lost connection never loses it. One per note, by vault and path. Where IndexedDB can't be
// opened (a private window that refuses it), kept in memory for the page's life instead. A goal's note keeps its draft
// here too, by `goal:<id>`, until its save has landed (components/GoalDetails). A logout or a revoked session
// deletes them with the rest of what this browser keeps of yours (session.svelte.ts).

export type Draft = {
  key: string; // `<vault>:<path>`
  text: string; // the whole file as you have it
  etag: string; // the blob it was made from
  base: string; // that blob's text: what a three-way merge starts from
  pending?: string[]; // the texts sent against `etag` whose answer hadn't come: each may have landed
  at: string; // when last typed in (ISO)
};

// staff-engineer: its name from before the rename (ADR 0068), kept: a draft not yet saved lives in it, and IndexedDB renames
// no database. A new name would need a copy from the old one, in every browser that has one.
const DB = 'titan-drafts';
const STORE = 'drafts';
const memory = new Map<string, Draft>();
let opened: Promise<IDBDatabase | null> | null = null;
/** Set by wipe until a session is read again (resume), as offline.ts's: an editor that leaves as the wipe sends its page
 *  to the login commits its draft to memory only, never back to disk. */
let wiped = false;

export const draftKey = (vault: number, path: string) => `${vault}:${path}`;

function open(): Promise<IDBDatabase | null> {
  opened ??= new Promise((resolve) => {
    try {
      const req = indexedDB.open(DB, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: 'key' });
      req.onsuccess = () => {
        // A wipe deleting it waits for this page to let go; the next draft opens it again.
        req.result.onversionchange = () => {
          req.result.close();
          opened = null;
        };
        resolve(req.result);
      };
      req.onerror = () => resolve(null);
      req.onblocked = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  return opened;
}

function run<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>, fallback: () => T): Promise<T> {
  if (wiped) return Promise.resolve(fallback());
  return open().then((db) => new Promise<T>((resolve) => {
    if (!db || wiped) return resolve(fallback());
    try {
      const tx = db.transaction(STORE, mode);
      const req = fn(tx.objectStore(STORE));
      // Committed now, with its request: left to auto-commit, Chromium commits only once the request's result is back
      // in the page, so a reload or a closed tab in between aborts the write and the draft is lost.
      tx.commit?.();
      // Settled with the transaction, not at the request's success, which comes before the commit: a write whose commit
      // then fails (quota, the disk) takes the fallback, the draft in memory, instead of reporting it kept.
      tx.oncomplete = () => resolve(req.result);
      tx.onabort = () => resolve(fallback()); // a failed request aborts its transaction: onerror too would run the fallback twice
    } catch {
      resolve(fallback());
    }
  }));
}

export const drafts = {
  get: (key: string) => run<Draft | undefined>('readonly', (s) => s.get(key), () => memory.get(key)),
  put: (d: Draft) => {
    memory.set(d.key, d);
    return run<IDBValidKey>('readwrite', (s) => s.put(d), () => d.key);
  },
  del: (key: string) => {
    memory.delete(key);
    return run<undefined>('readwrite', (s) => s.delete(key), () => undefined);
  },
  /** Every draft, gone: a logout or a revoked session. */
  wipe: () => new Promise<void>((done) => {
    wiped = true;
    memory.clear();
    try {
      const req = indexedDB.deleteDatabase(DB);
      req.onsuccess = req.onerror = req.onblocked = () => done();
    } catch {
      done();
    }
  }),
  /** Keep on disk again after a wipe: a session was read from the server (session.loadMe). */
  resume: () => void (wiped = false),
};
