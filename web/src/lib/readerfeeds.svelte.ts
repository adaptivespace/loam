// The feeds you follow: one list for the Reader's two tabs, the Inbox and Sources. A feed's first fetch
// runs in the background, after POST /reading/feeds has answered, and adds its entries one at a time: a load
// that finds a feed fetched since the one before reloads the Inbox, which has all it brought in now. Sources' pane
// follows its feed's `fetched_at` (ReaderSources.svelte).

import { api } from './api';
import type { Feed, Feeds } from './readerfeeds';
import { reading } from './reading.svelte';

const WATCH_MS = 1_500;

export class ReaderFeeds {
  list = $state<Feed[]>([]);
  private asked = 0; // the newest load: an older answer arriving late is dropped (a poll's, after a rename or a pause)
  private unwatch?: () => void;

  /** A feed that's on and hasn't been fetched yet: its first fetch is on its way. */
  get unfetched() {
    return this.list.some((f) => f.enabled && f.health === 'new');
  }

  async load(): Promise<void> {
    const n = ++this.asked;
    const { feeds } = await api.get<Feeds>('/reading/feeds');
    if (n !== this.asked) return;
    const was = new Map(this.list.map((f) => [f.id, f.fetched_at]));
    this.list = feeds;
    if (feeds.some((f) => was.has(f.id) && f.fetched_at !== was.get(f.id))) void reading.reload();
  }

  /** While the Reader shows, on either tab: the feeds again every WATCH_MS while one is unfetched and the page is in
   *  view, one load at a time. Returns its stop. One watch at a time: a second (a Reader mounted before the last one
   *  is gone) replaces the first.
   *  staff-engineer: a poll, as IntegrationPage's for a source's first sync. A feed the scheduler never fetches keeps it
   *  asking while the Reader is open; an event from the server would replace it if more of the Reader needed one. */
  watch(): () => void {
    this.unwatch?.();
    let on = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const next = () => (timer = setTimeout(async () => {
      if (this.unfetched && document.visibilityState === 'visible') await this.load().catch(() => {});
      if (on) next();
    }, WATCH_MS));
    next();
    return (this.unwatch = () => {
      on = false;
      clearTimeout(timer);
    });
  }
}

export const readerFeeds = new ReaderFeeds();
