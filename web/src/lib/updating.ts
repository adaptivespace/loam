// One-click updates (ADR 0070): this browser remembers the update you asked for in Settings → About, so for an hour after,
// while loam doesn't answer, the cached app shell (ADR 0053) says it may be updating, where its log is and what to run.
// The host's watcher starts it within 5 minutes; the backup, the download and the restart take a few more.
const KEY = 'loam-update-asked';
const FOR = 60 * 60_000;

type Store = Pick<Storage, 'getItem' | 'setItem'>;

/** You asked for `version` now. */
export function remember(version: string, store: Store = localStorage, now = Date.now()) {
  try {
    store.setItem(KEY, JSON.stringify({ version, at: now }));
  } catch {
    // staff-engineer: a browser that keeps nothing (private mode, storage full) only loses the note on the down page
  }
}

/** The version you asked for in the last hour, else null. */
export function asked(store: Store = localStorage, now = Date.now()): string | null {
  try {
    const { version, at } = JSON.parse(store.getItem(KEY) ?? 'null') ?? {};
    return typeof version === 'string' && typeof at === 'number' && now - at >= 0 && now - at < FOR ? version : null;
  } catch {
    return null;
  }
}
