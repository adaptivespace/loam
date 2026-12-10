// Your library on the Reader page: the Inbox or a search, a document with its highlights and text, and the
// writes. Each is kept at once and goes nowhere. Moving a document changes nothing here until loam has
// it: a move that fails says why. Marking a document read when you open it always answers opened. A document's
// highlights are one list, its own: the article and its highlights view show the same, so a count or a write is
// never another copy's. A highlight's passage can be edited in place. A document deleted leaves the list
// at once.

import { api, HttpError } from './api';
import { byPlace, type Highlight, type Kinds } from './highlights';
import { listedKnowledge, type Doc, type FullDoc, type KnowledgeState, type Listing, type Location } from './reading';
import type { Filing } from './knowledge';

export type Result<T> = { ok: true; value: T } | { ok: false; code: string; message: string };

export const PAGE = 50;
const MAX = 200; // one request's most: the server's LIST_MAX
const HIGHLIGHTS = MAX; // a document's, at most

/** The first `want` of a list (as many as there are, if fewer), asked for a page of at most MAX at a time. */
export async function upTo<T>(want: number, page: (offset: number, limit: number) => Promise<{ items: T[]; total: number }>) {
  let items: T[] = [];
  let total = 0;
  do {
    const got = await page(items.length, Math.min(MAX, want - items.length));
    [items, total] = [[...items, ...got.items], got.total];
    if (!got.items.length) break;
  } while (items.length < Math.min(want, total));
  return { items, total };
}

export class Reading {
  listing = $state<Listing | null>(null);
  docs = $state<Doc[]>([]);
  q = $state('');
  feed = $state<number | null>(null); // one feed's documents only, within the tab or search
  kinds = $state<Kinds>('all'); // Documents': articles, books or podcast episodes only; the Reader never lists one
  open = $state<Record<string, FullDoc>>({});
  failed = $state(false);
  private asked = 0; // the newest list request: an older answer arriving late is dropped
  private changes: Record<string, number> = {}; // per document: writes to its highlights, as they start and end

  /** `highlighted`: the documents that have highlights, Archive's too, a search among them only: the Highlights
   *  page's Documents list (lib/highlights.svelte.ts). Else the Inbox, a search across the library. */
  readonly highlighted: boolean;
  constructor(highlighted = false) {
    this.highlighted = highlighted;
  }

  /** None while its load failed: the list shown is the one before, and its length isn't an offset in the search now. */
  get more() {
    return !this.failed && !!this.listing && this.docs.length < this.listing.total;
  }

  private path(offset: number, limit = PAGE) {
    const q = this.q.trim();
    return `/reading/documents?limit=${limit}&offset=${offset}${q ? `&q=${encodeURIComponent(q)}` : ''}${this.highlighted ? '&highlighted=true' : ''}`
      + (this.feed ? `&feed=${this.feed}` : '') + (this.highlighted && this.kinds !== 'all' ? `&kind=${this.kinds}` : '');
  }

  /** The list from the top, or a search: its first page, or with `keep` as many as it lists now (a page at least). */
  load(keep = false): Promise<void> {
    this.next = undefined; // a page on its way is for the list this replaces: its answer is dropped, so none joins it
    const loading: Promise<void> = this.fetch(keep).finally(() => void (this.loading === loading && (this.loading = undefined)));
    return (this.loading = loading);
  }
  private loading?: Promise<void>; // the newest load, till it's done

  private async fetch(keep: boolean) {
    const n = ++this.asked;
    try {
      const last: { listing?: Listing } = {}; // the counts and the library, as the last page has them
      const { items } = await upTo(keep ? Math.max(PAGE, this.docs.length) : PAGE, async (offset, limit) => {
        const listing = (last.listing = await api.get<Listing>(this.path(offset, limit)));
        return { items: listing.documents, total: listing.total };
      });
      if (n !== this.asked || !last.listing) return;
      this.listing = last.listing;
      const seen = new Set<string>();
      this.docs = items.filter((d) => !seen.has(d.id) && !!seen.add(d.id)); // one that moved up a page meanwhile, once
      this.failed = false;
    } catch {
      if (n === this.asked) this.failed = true;
    }
  }

  /** The list again in place, as far as it was shown: a return to it from a document past its first page finds
   *  that document still listed, marked, with its Next. */
  reload() {
    return this.load(true);
  }

  /** The next page. Asked once while it's on its way (Show more, ↓ at the last row), unless the list or its
   *  search changed meanwhile. Asked while a load is on its way, it's that load's next page, asked once the load is in:
   *  else its offset would be the old list's length, and the rows between would be skipped. */
  loadMore(): Promise<void> {
    if (this.loading) return this.loading.then(() => this.loadMore());
    if (!this.more) return Promise.resolve(); // none, or none to ask while its load failed (asked while it was on its way)
    const url = this.path(this.docs.length);
    if (this.next?.url === url) return this.next.answer;
    const answer: Promise<void> = this.fetchMore(url).finally(() => void (this.next?.answer === answer && (this.next = undefined)));
    this.next = { url, answer };
    return answer;
  }
  private next?: { url: string; answer: Promise<void> };

  private async fetchMore(url: string) {
    const n = this.asked;
    const listing = await api.get<Listing>(url);
    if (n !== this.asked) return;
    this.listing = listing;
    this.docs = [...this.docs, ...listing.documents.filter((d) => !this.docs.some((x) => x.id === d.id))];
  }

  /** A document with its text and highlights. */
  async get(id: string): Promise<FullDoc> {
    const doc = await api.get<FullDoc>(`/reading/documents/${id}`);
    doc.highlights.sort(byPlace);
    this.open[id] = doc;
    this.patchListed(id, { has_text: doc.has_text, highlight_count: doc.highlights.length, opened: doc.opened });
    return doc;
  }

  /** You opened it: read. Asked on every open; loam answers opened even when it can't write the library (read-only,
   *  busy). It fails when the network does, or when the document was deleted meanwhile (`gone`): it leaves the list then. */
  async markOpened(id: string): Promise<Result<Doc>> {
    const done = await this.write(() => api.post<Doc>(`/reading/documents/${id}/opened`));
    if (done.ok) {
      if (this.open[id]) this.open[id] = { ...this.open[id], opened: done.value.opened };
      this.patchListed(id, { opened: done.value.opened });
    } else if (done.code === 'gone' && this.docs.some((d) => d.id === id)) {
      this.docs = this.docs.filter((d) => d.id !== id);
      if (this.listing) this.listing = { ...this.listing, total: this.listing.total - 1 };
    }
    return done;
  }

  private patchListed(id: string, change: Partial<Doc>) {
    this.docs = this.docs.map((d) => (d.id === id ? { ...d, ...change } : d));
  }

  private async write<T>(run: () => Promise<T>): Promise<Result<T>> {
    try {
      return { ok: true, value: await run() };
    } catch (err) {
      return { ok: false, code: err instanceof HttpError ? err.code : 'error', message: err instanceof Error ? err.message : 'Something went wrong' };
    }
  }

  /** A document's highlights, changed by `f`, and its count in the list with them. */
  private update(docId: string, f: (highlights: Highlight[]) => Highlight[]) {
    const doc = this.open[docId];
    if (!doc) return;
    const highlights = [...f(doc.highlights)].sort(byPlace);
    this.open[docId] = { ...doc, highlights, highlight_count: highlights.length };
    this.patchListed(docId, { highlight_count: highlights.length });
  }

  /** A write to a document's highlights, counted as it starts and as it ends: a look that began before it is stale. */
  private async change<T>(docId: string, run: () => Promise<Result<T>>): Promise<Result<T>> {
    this.changes[docId] = (this.changes[docId] ?? 0) + 1;
    try {
      return await run();
    } finally {
      this.changes[docId] += 1;
    }
  }

  async highlight(docId: string, content: string, notes = ''): Promise<Result<Highlight>> {
    return this.change(docId, async () => {
      const done = await this.write(() => api.post<Highlight>(`/reading/documents/${docId}/highlights`, { content, notes }));
      if (done.ok) this.update(docId, (hs) => [...hs, done.value]);
      return done;
    });
  }

  /** A document's highlights again (a change elsewhere: a favorite in another list). An answer a write overtook is
   *  dropped (it could bring back a highlight just deleted); `always` for the look a write itself takes. A failure waits
   *  for the next look. */
  async refresh(docId: string, always = false) {
    const seen = this.changes[docId] ?? 0;
    try {
      const { highlights } = await api.get<{ highlights: Highlight[] }>(`/reading/highlights?document_id=${docId}&limit=${HIGHLIGHTS}`);
      if (always || seen === (this.changes[docId] ?? 0)) this.update(docId, () => highlights);
    } catch {
      // the next look
    }
  }

  /** A note; a highlight deleted meanwhile (another tab: 404) leaves the list. */
  async note(h: Highlight, notes: string): Promise<Result<unknown>> {
    return this.change(h.document_id, async () => {
      const done = await this.write(() => api.patch<Highlight>(`/reading/highlights/${h.id}`, { notes }));
      if (done.ok) this.update(h.document_id, (hs) => hs.map((x) => (x.id === h.id ? done.value : x)));
      else if (done.code === 'not_found') this.update(h.document_id, (hs) => hs.filter((x) => x.id !== h.id));
      return done;
    });
  }

  /** A new passage for a highlight: the same highlight, its id kept, so a share link made at it follows it. */
  async passage(h: Highlight, content: string): Promise<Result<Highlight>> {
    return this.change(h.document_id, async () => {
      const done = await this.write(() => api.patch<Highlight>(`/reading/highlights/${h.id}`, { content }));
      if (done.ok) this.update(h.document_id, (hs) => hs.map((x) => (x.id === h.id ? done.value : x)));
      else if (done.code === 'not_found') this.update(h.document_id, (hs) => hs.filter((x) => x.id !== h.id));
      return done;
    });
  }

  /** Delete a highlight; one deleted already (another tab: 404) counts as deleted. */
  async remove(h: Highlight): Promise<Result<unknown>> {
    return this.change(h.document_id, async () => {
      const done = await this.write(() => api.del(`/reading/highlights/${h.id}`));
      if (done.ok || done.code === 'not_found') this.update(h.document_id, (hs) => hs.filter((x) => x.id !== h.id));
      return done;
    });
  }

  /** Star a highlight, or take its star back: kept in loam at once. */
  async favorite(h: Highlight, on: boolean): Promise<Result<Highlight>> {
    const id = h.id;
    return this.change(h.document_id, async () => {
      const path = `/reading/highlights/${id}/favorite`;
      const done = await this.write(() => (on ? api.put<Highlight>(path, {}) : api.del<Highlight>(path)));
      if (done.ok) this.update(h.document_id, (hs) => hs.map((x) => (x.id === id ? done.value : x)));
      else if (done.code === 'not_found') this.update(h.document_id, (hs) => hs.filter((x) => x.id !== id));
      return done;
    });
  }

  /** Delete a document, with its highlights and notes: it leaves the list and its counts. Gone already (another
   *  tab: 404) counts as deleted. The page's copy stays until it opens another: a look at this one again finds it gone. */
  async deleteDoc(doc: Doc): Promise<Result<unknown>> {
    const done = await this.write(() => api.del(`/reading/documents/${doc.id}`));
    if (!done.ok && done.code !== 'not_found') return done;
    const listed = this.docs.some((d) => d.id === doc.id);
    this.docs = this.docs.filter((d) => d.id !== doc.id);
    if (this.listing) {
      const counts = { ...this.listing.counts };
      if (doc.location && doc.location in counts) counts[doc.location as Location] -= 1;
      if (doc.highlight_count) counts.highlighted -= 1;
      this.listing = { ...this.listing, counts, total: this.listing.total - Number(listed) };
    }
    return { ok: true, value: null };
  }

  /** Where a document stands with the curator. */
  knowledgeOf(id: string): Promise<KnowledgeState> {
    return api.get<KnowledgeState>(`/reading/documents/${id}/knowledge`);
  }

  /** What it added: each time the curator reported it, latest first. */
  async receiptOf(id: string): Promise<Filing[]> {
    return (await api.get<{ filings: Filing[] }>(`/reading/documents/${id}/receipt`)).filings;
  }

  /** Add it to knowledge, with your reason: queued for the curator's evening run, and its list row says so. */
  async addToKnowledge(id: string, reason: string): Promise<Result<KnowledgeState>> {
    return this.queued(id, () => api.put<KnowledgeState>(`/reading/documents/${id}/knowledge`, { reason }));
  }

  /** Undo, while it still waits: a run that has it says so (409). */
  async undoKnowledge(id: string): Promise<Result<KnowledgeState>> {
    return this.queued(id, () => api.del<KnowledgeState>(`/reading/documents/${id}/knowledge`));
  }

  /** The setup queued it (POST /reading/knowledge/setup, KnowledgeSetup.svelte): its list row says so. */
  setUpKnowledge(id: string, k: KnowledgeState) {
    this.patchListed(id, { knowledge: listedKnowledge(k) });
  }

  private async queued(id: string, run: () => Promise<KnowledgeState>): Promise<Result<KnowledgeState>> {
    const done = await this.write(run);
    if (done.ok) this.patchListed(id, { knowledge: listedKnowledge(done.value) });
    return done;
  }

  /** To Archive, where it leaves the Inbox (Highlights and a search still find it); or back from Archive (Undo):
   *  into its place in the Inbox again, newest saved first as the server lists, and in a search or Highlights' list only
   *  its tag changes. */
  async move(doc: Doc, location: Location | 'archive'): Promise<Result<Doc>> {
    const done = await this.write(() => api.patch<Doc>(`/reading/documents/${doc.id}`, { location }));
    if (done.ok) {
      const to = done.value.location;
      const shows = (at: string | null) => !!this.q.trim() || this.highlighted || at !== 'archive';
      const saved = (d: Doc) => Date.parse(d.saved_at ?? '');
      if (!shows(to)) this.docs = this.docs.filter((d) => d.id !== doc.id);
      else if (this.docs.some((d) => d.id === doc.id)) this.docs = this.docs.map((d) => (d.id === doc.id ? { ...d, location: to } : d));
      else if (!this.highlighted && !this.q.trim()) { // a search it may not match, or Highlights' list, it doesn't join
        const i = this.docs.findIndex((d) => saved(d) < saved(done.value));
        this.docs = i < 0 ? [...this.docs, done.value] : [...this.docs.slice(0, i), done.value, ...this.docs.slice(i)];
      }
      if (this.open[doc.id]) this.open[doc.id] = { ...this.open[doc.id], location: to };
      if (this.listing) {
        const counts = { ...this.listing.counts };
        if (doc.location && doc.location in counts) counts[doc.location as Location] -= 1;
        if (to && to in counts) counts[to as Location] += 1;
        this.listing = { ...this.listing, counts, total: this.listing.total + Number(shows(to)) - Number(shows(doc.location)) };
      }
    }
    return done;
  }
}

export const reading = new Reading();
