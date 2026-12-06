// The Highlights page's lists. Documents: the documents that have highlights, Archive's too, newest saved
// first, or a search among them. Its own list, apart from the Reader's Inbox, so a search or a page of either never
// shows in the other. A document's highlights themselves are the Reader's (lib/reading.svelte.ts): the list opens a
// document's highlights view there. Favorites: every highlight you starred, across the library and Archive,
// newest starred first, each with its document, one shown beside them. Both load again in place on a return
// (`reload`): as many as were shown, so where you were is still listed.

import { tick } from 'svelte';
import { api } from './api';
import { documentsSaid, keyOf, type Favorite } from './highlights';
import { PAGE, Reading, upTo } from './reading.svelte';
import { reviewing } from './review.svelte';

export const byDocument = new Reading(true);

/** Back from the Reader to Highlights: the row there of what it showed, Documents' or a favorite's (its
 *  address), set as the Reader goes (Reader.svelte). The Highlights page puts the focus on it once, as its list has it.
 *  Or back to the source's pane it was opened from, Highlights' or the Reader's: that pane's row of it, which
 *  the pane (HighlightSource, ReaderSources) puts the focus on once its documents are here. */
export const returnTo = $state<{ row: string | null }>({ row: null });
/** In an $effect: once its list is `ready`, the hand-off taken, once, and the focus on that row (a link, by its
 *  address) in `within` (none: the focus stays where it is), once it's drawn, and only if the focus is still nowhere,
 *  or on a pane's heading, where the page put it as it opened (a source's pane on a phone): a slow list doesn't
 *  take it from where you put it meanwhile. No row there (gone meanwhile), and the focus stays where it is. */
export function takeRow(ready: boolean, within: () => HTMLElement | null | undefined) {
  const row = returnTo.row;
  if (!row || !ready) return;
  returnTo.row = null;
  void tick().then(() => {
    const at = document.activeElement;
    if (!at || at === document.body || at.matches('h1[tabindex="-1"]')) within()?.querySelector<HTMLElement>(`a[href="${row}"]`)?.focus();
  });
}

type Page = { highlights: Favorite[]; total: number };

export class Favorites {
  list = $state<Favorite[] | null>(null);
  total = $state(0);
  failed = $state(false);
  private asked = 0; // the newest request: an older answer arriving late is dropped
  private loading?: Promise<void>; // the newest load, till it's done

  get more() {
    return !!this.list && this.list.length < this.total;
  }

  /** The first page, or with `keep` as many as are shown now (a page at least). */
  load(keep = false) {
    this.next = undefined; // a page on its way is for the list this replaces: its answer is dropped, so none joins it
    const loading: Promise<void> = this.fetch(keep).finally(() => void (this.loading === loading && (this.loading = undefined)));
    return (this.loading = loading);
  }

  private async fetch(keep: boolean) {
    const n = ++this.asked;
    try {
      const got = await upTo(keep ? Math.max(PAGE, this.list?.length ?? 0) : PAGE, async (offset, limit) => {
        const page = await api.get<Page>(`/reading/highlights?favorite=true&limit=${limit}&offset=${offset}`);
        return { items: page.highlights, total: page.total };
      });
      if (n !== this.asked) return;
      [this.list, this.total, this.failed] = [got.items, got.total, false];
    } catch {
      if (n === this.asked) this.failed = true;
    }
  }

  reload() {
    return this.load(true);
  }

  /** One you took the star from: it leaves the list at once. */
  drop(h: Favorite) {
    if (!this.list?.some((x) => keyOf(x) === keyOf(h))) return;
    [this.list, this.total] = [this.list.filter((x) => keyOf(x) !== keyOf(h)), this.total - 1];
  }

  /** Pages on until the favorite with this key is listed, or none are left: a link to one past the first page.
   *  A load on its way (a return to the page loads the list again) comes first, and a page its answer made stale is
   *  asked again after it, so neither undoes the other. A page that brings nothing new stops it.
   *  staff-engineer: a page a request, so one far down the list takes as many; favorites are few, and there's no route
   *  for one favorite alone. */
  async seek(key: string) {
    for (let had = -1; ;) {
      if (this.loading) {
        await this.loading;
        continue; // another may have begun meanwhile: its rows first
      }
      if (!this.list || !this.more || had >= this.list.length || this.list.some((h) => keyOf(h) === key)) return;
      had = this.list.length;
      if (!(await this.loadMore())) had = -1; // its answer dropped for a newer load's: once that's in, again
    }
  }

  /** The next page; whether its answer was taken (not, when a load began meanwhile: its rows are the list's). Asked
   *  once while it's on its way (Show more, ↓ at the last row, a seek), unless the list changed length meanwhile. Asked
   *  while a load is on its way, it's that load's next page, asked once the load is in. */
  loadMore(): Promise<boolean> {
    if (this.loading) return this.loading.then(() => this.loadMore());
    if (!this.more) return Promise.resolve(false); // none (asked while a load was on its way that listed them all)
    const url = `/reading/highlights?favorite=true&limit=${PAGE}&offset=${this.list?.length ?? 0}`;
    if (this.next?.url === url) return this.next.answer;
    const answer: Promise<boolean> = this.fetchMore(url).finally(() => this.next?.answer === answer && (this.next = undefined));
    this.next = { url, answer };
    return answer;
  }
  private next?: { url: string; answer: Promise<boolean> };

  private async fetchMore(url: string) {
    const n = this.asked;
    const page = await api.get<Page>(url);
    if (n !== this.asked || !this.list) return false;
    const have = new Set(this.list.map(keyOf));
    [this.list, this.total] = [[...this.list, ...page.highlights.filter((h) => !have.has(keyOf(h)))], page.total];
    return true;
  }
}

export const favorites = new Favorites();

/** Highlights' list title (docs/UI.md rule 10), on the Highlights page and beside a document opened from it in the
 *  Reader: every document with highlights (the strip's count), said, and the meta line, that and today's review while
 *  some are left ("86 documents · 9 to review"). */
export const highlightsTitle = {
  get documents() {
    return byDocument.listing?.counts.highlighted;
  },
  get said() {
    const n = this.documents;
    return n == null ? undefined : documentsSaid(n);
  },
  get meta() {
    const left = reviewing.now?.left ?? 0;
    return this.said && `${this.said}${left ? ` · ${left} to review` : ''}`;
  },
};
