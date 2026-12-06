// Highlights (ADR 0035): a highlight as loam shows it, wherever it's shown, the Reader's article and its
// highlights view, the Highlights page's review, a task made from one; and the Highlights page's addresses. Pure, so
// vitest runs it. A highlight always has a document; the document and its text are lib/reading.ts's.

import { normalize, type Doc } from './reading';

/** A highlight as loam shows it: kept as it's made, with its id. `favorite`: you starred it, loam's own.
 *  `location`: where a book's highlight is in the book (a Kindle location, a page), as an article's is `offset`. */
export type Highlight = {
  id: string; document_id: string; content: string; notes: string; tags: string[]; favorite: boolean; offset: number | null;
  location?: number | null; created_at: string | null; updated_at: string | null; reader_url: string | null;
  removed_at?: string; removed_from?: string | null; // deleted at its source ("Deleted on Kindle"), kept, out of the review
  // A snip's: where it ends, as `location` where it starts (`time_offset`: seconds), its link (`reader_url`) the
  // moment; and a note that may be its source's AI's, till you edit it.
  location_end?: number; location_type?: string | null; notes_maybe_ai?: boolean;
};

/** "12:34" or "1:02:03": a time into an episode. */
export const clock = (seconds: number) => {
  const s = Math.max(0, Math.floor(seconds));
  const [h, m, r] = [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60];
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
};

/** A snip's span, "12:34–13:32", or null for a highlight that isn't one. */
export const span = (h: Pick<Highlight, 'location' | 'location_end' | 'location_type'>) =>
  h.location_type === 'time_offset' && h.location != null ? `${clock(h.location)}${h.location_end != null ? `–${clock(h.location_end)}` : ''}` : null;

/** A document's highlights in its order: an article's by where each is in its text (`offset`), a book's by its
 *  `location`, then by when each was made; one with neither last. As loam.highlights.highlights_of orders them. */
export const byPlace = (a: Highlight, b: Highlight) =>
  (a.offset ?? Infinity) - (b.offset ?? Infinity) || (a.location ?? Infinity) - (b.location ?? Infinity)
  || (a.created_at ?? '').localeCompare(b.created_at ?? '');

/** Documents' filter: every document with highlights, articles only, books only, or podcast episodes only. */
export type Kinds = 'all' | 'articles' | 'books' | 'podcasts';

/** A highlight's key on the page and in an address: its id. */
export const keyOf = (h: Pick<Highlight, 'id'>) => h.id;

/** How many documents, said: "1 document", "1,204 documents". */
export const documentsSaid = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'document' : 'documents'}`;

/** What the page's state about a highlight (a note being edited, a delete being confirmed) is keyed by: its passage,
 *  one per document (loam refuses a second), as the article finds and paints it. */
export const stateKey = (h: Pick<Highlight, 'content'>) => normalize(h.content);

/** A title or a passage in a task's notes, its brackets and parentheses (and backslashes) escaped: text from a newsletter
 *  can't plant a link of its own there. */
const literal = (s: string) => s.replace(/[\\[\]()]/g, '\\$&');

/** "Think about: “…”", the task a highlight becomes, and its notes, which say where it came from: a link to loam's
 *  reader at the highlight, never to where the document came from. */
export function taskOf(h: Highlight, d: Pick<Doc, 'title' | 'author'>): { title: string; notes_md: string } {
  const text = normalize(h.content);
  const title = `Think about: “${text.length > 70 ? text.slice(0, 70).trimEnd() + '…' : text}”`;
  const from = `From “${literal(d.title)}”${d.author ? ` by ${literal(d.author)}` : ''} · [Open in loam](#/reader/${h.document_id}?h=${h.id})`;
  return { title, notes_md: `> ${literal(text)}${h.notes ? `\n\n${h.notes}` : ''}\n\n${from}` };
}

/** A favorite as the Favorites tab lists it: with its document. */
export type Favorite = Highlight & { document: Pick<Doc, 'id' | 'title' | 'author' | 'site_name' | 'highlights_only'> & Partial<Pick<Doc, 'category'>> };

/** The Highlights page's tabs: Documents (`#/highlights`), the documents that have highlights, Archive's too, each
 *  opening its highlights view in the Reader; Review (`#/highlights/review`), the daily review; and Favorites
 *  (`#/highlights/favorites`), every highlight you starred, one of them at `#/highlights/favorites/<key>`. */
export const BY_DOCUMENT = '#/highlights';
export const REVIEW = '#/highlights/review';
export const FAVORITES = '#/highlights/favorites';
/** Sources (lib/highlightsources): where your highlights were made, at `#/highlights/sources`, one of them at
 *  `#/highlights/sources/<reader | integration id>`. */
export const SOURCES_TAB = '#/highlights/sources';
export type Tab = 'document' | 'review' | 'favorites' | 'sources';
export const tabOf = (hash: string): Tab => (hash === REVIEW ? 'review' : hash === FAVORITES || favoriteOf(hash) ? 'favorites'
  : hash === SOURCES_TAB || hash.startsWith(`${SOURCES_TAB}/`) ? 'sources' : 'document');

/** A favorite's key in an address: its id (keyOf). */
const KEY = String.raw`[0-9a-z]{20,40}`;

/** A favorite shown on its own, by its key (keyOf). */
export const favoriteHref = (key: string) => `${FAVORITES}/${key}`;
export const favoriteOf = (hash: string): string | null => hash.match(new RegExp(String.raw`^#\/highlights\/favorites\/(${KEY})$`))?.[1] ?? null;

/** The row ↓ or ↑ (`by` 1 or -1) moves to, of `n`, from row `at`: the next or the one before, stopping at
 *  either end; from none (-1), the first. */
export const stepTo = (at: number, n: number, by: 1 | -1) => (at < 0 ? 0 : Math.max(0, Math.min(n - 1, at + by)));

/** Where a document opened in the Reader came from, in its address's `from=`, so it stays in Highlights: Documents
 *  (`highlights`), or a favorite (`favorites/<key>`), by its key (keyOf). The Reader then shows that list beside
 *  it, the favorite marked; its way back is Documents, or that favorite itself, not just the list; and the sidebar and
 *  the phone's tabs mark Highlights (lib/pages' sectionOf). From Documents, Next, Archive and Delete go on through its list; from
 *  a favorite, a list of highlights, there's no next document (Reader.svelte).
 *  Or a source's pane (`sources/<key>`), its way back: Highlights' (`<key>` the Reader's own, a kind or an
 *  integration's id), which stays in Highlights as Documents does, or the Reader's (`<key>` its pane's
 *  `<kind>/<id>`, a feed, a newsletter or the pages you save), which is the reading list's. */
export type From = 'highlights' | `favorites/${string}` | `sources/${string}`;
export const fromFavorite = (key: string): From => `favorites/${key}`;
const READER_SOURCE = String.raw`(?:feed\/[1-9][0-9]{0,15}|newsletter\/[^&/]+|pages)`;
const FROM_SOURCE = String.raw`sources\/(?:reader|kindle|snipd|[1-9][0-9]{0,15}|${READER_SOURCE})`;
export const fromOf = (hash: string): From | null =>
  (hash.match(new RegExp(String.raw`^#\/reader\/[^?]+\?(?:[^&]*&)*from=(highlights|favorites\/(?:${KEY})|${FROM_SOURCE})$`))?.[1] as From | undefined) ?? null;
/** A source's pane as a `from=`, by its address: #/highlights/sources/<key> or #/reader/sources/<kind>/<id>. */
export const fromPane = (href: string): From => href.replace(/^#\/(?:highlights|reader)\//, '') as From;
const IN_READER = new RegExp(String.raw`^sources\/${READER_SOURCE}$`);
/** The address of the source's pane a document was opened from, its way back; null from anywhere else. */
export const paneOf = (from: From | null) =>
  !from?.startsWith('sources/') ? null : IN_READER.test(from) ? `#/reader/${from}` : `#/highlights/${from}`;
/** Opened from Highlights: from anywhere but the Reader's Sources. */
export const fromHighlights = (hash: string) => {
  const from = fromOf(hash);
  return !!from && !IN_READER.test(from);
};
/** The favorite a document was opened from, by its key; null from Documents, or from neither. */
export const favoriteFrom = (from: From | null) => (from?.startsWith('favorites/') ? from.slice('favorites/'.length) : null);

/** A document's address in the Reader: its article, or its highlights view (`view`), opened from Highlights
 *  (`from`) or not. */
export const readerHref = (id: string, view = false, from: From | null = null) => `#/reader/${id}${view ? '/highlights' : ''}${from ? `?from=${from}` : ''}`;

/** A favorite in its article, opened from Favorites: it stays in Highlights, and its way back is this
 *  favorite. */
export const passageHref = (h: Pick<Highlight, 'id' | 'document_id'>) => `#/reader/${h.document_id}?h=${h.id}&from=${fromFavorite(keyOf(h))}`;

/** A favorite's passage edited in its article, opened from Favorites: the Reader starts the edit (`edit`), and
 *  its way back, where Save and Cancel go too, is this favorite, by its key. */
export const editHref = (h: Pick<Highlight, 'id' | 'document_id'>) => `#/reader/${h.document_id}?edit&from=${fromFavorite(keyOf(h))}`;
/** The favorite whose passage an address asks to have edited, by its key; null for any other address. */
export const editOf = (hash: string) => (/^#\/reader\/[0-9a-z]{20,40}\?edit&/.test(hash) ? favoriteFrom(fromOf(hash)) : null);

/** The Reader's old addresses for what moved here: its Review tab's, and #/reader/highlights for its Highlights
 *  tab, which had no address of its own; and a favorite's address that names none, Favorites. Null for any other. */
export function highlightsRedirect(hash: string): string | null {
  if (hash.startsWith(`${FAVORITES}/`) && !favoriteOf(hash)) return FAVORITES; // a favorite's address, mistyped
  return hash === '#/reader/review' ? REVIEW : hash === '#/reader/highlights' ? BY_DOCUMENT : null;
}
