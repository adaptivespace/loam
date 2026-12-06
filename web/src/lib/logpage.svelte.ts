// Every log list: the latest LOG_PAGE rows, newest first, and Show older adding the next LOG_PAGE below. The
// cursor is the id of the last row fetched (`before`), never an offset, so rows that arrive meanwhile are neither shown
// twice nor skipped. A page asks for one row more than it shows: that one says whether there is more. A contact's
// history pages by an entry's position (its day), so an entry whose day was edited may come again: a row already
// shown is left out. A cursor the server no longer has (404: the entry was deleted) loads the list again instead.

import { HttpError } from './api';

export const LOG_PAGE = 20;

type Id = number | string;

export class LogPage<T extends { id: Id }> {
  rows = $state<T[]>([]);
  more = $state(false);
  busy = $state(false); // Show older is loading
  loaded = $state(false); // the first page came
  private cursor: Id | undefined; // the last row fetched: the next page is after it
  private queue: Promise<unknown> = Promise.resolve();
  private waiting: Promise<void> | null = null; // a load queued, not started yet: another one joins it

  /** `fetch(query)`: the list's rows for `query` (`limit=…`, with `&before=…` after the first page), newest first. */
  constructor(private readonly fetch: (query: string) => Promise<T[]>) {}

  /** The latest page. Again (after a change, or a poll): as many pages as are shown, as they are now, and `extra` rows
   *  more. */
  load(extra = 0): Promise<void> {
    if (this.waiting && !extra) return this.waiting;
    const run = this.serial(async () => {
      if (this.waiting === run) this.waiting = null;
      const rows: T[] = [];
      const want = Math.max(this.rows.length, LOG_PAGE) + extra;
      let [more, cursor]: [boolean, Id | undefined] = [true, undefined];
      while (more && rows.length < want) [more, cursor] = await this.page(rows, cursor);
      [this.rows, this.more, this.loaded, this.cursor] = [rows, more, true, cursor];
    });
    if (!extra) this.waiting = run;
    return run;
  }

  /** Show older: the next page, below; past a page of rows all shown already, so a click always shows a row or ends. */
  async older(): Promise<void> {
    if (this.busy || !this.more) return;
    this.busy = true;
    try {
      await this.serial(async () => {
        const rows = [...this.rows];
        let [more, cursor] = await this.page(rows, this.cursor);
        while (more && rows.length === this.rows.length) [more, cursor] = await this.page(rows, cursor);
        [this.rows, this.more, this.cursor] = [rows, more, cursor];
      });
    } catch (err) {
      if (!(err instanceof HttpError && err.status === 404)) throw err;
      await this.load(LOG_PAGE); // the cursor is gone: what's shown, as it is now, and the next page
    } finally {
      this.busy = false;
    }
  }

  /** Adds the page after `after` to `rows`, without a row already there; whether there is more, and the new cursor. */
  private async page(rows: T[], after: Id | undefined): Promise<[boolean, Id | undefined]> {
    const got = await this.fetch(`limit=${LOG_PAGE + 1}${after === undefined ? '' : `&before=${encodeURIComponent(after)}`}`);
    const page = got.slice(0, LOG_PAGE);
    const shown = new Set(rows.map((r) => r.id));
    rows.push(...page.filter((r) => !shown.has(r.id)));
    return [got.length > LOG_PAGE, page.at(-1)?.id ?? after];
  }

  /** One at a time: a poll's load and a click's Show older never interleave. */
  private serial(fn: () => Promise<void>): Promise<void> {
    const run = this.queue.then(fn);
    this.queue = run.catch(() => {});
    return run;
  }
}
