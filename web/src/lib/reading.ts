// Reader: your library's shapes, and the text model the page highlights with. Pure, so vitest runs it
// without a DOM: the page hands it the article's text nodes as pieces, in order, each with the block it sits in.
//
// A passage is taken character for character, whitespace aside; across blocks, joined by a space. So the model
// is the article's text with every run of whitespace one space and a "\n" between blocks (a <br> too): a passage is a
// slice of it with each "\n" a space, sent as it reads. A highlight made elsewhere (one an import brought) is
// found in the same text with the block breaks read as spaces. A highlight itself, wherever it's shown, is
// lib/highlights.ts's.

import { ago } from './format';
import type { Highlight } from './highlights';
import type { Added } from './knowledge';

/** A document is in the Inbox (`new`), in Archive, or deleted: no Later or Shortlist. */
export type Location = 'new';
/** The library: loam's own, the one kind there is. */
export type Library = {
  integration_id: number; kind: 'library'; enabled: boolean; health: string; last_success_at: string | null; last_error: string | null;
  documents: number; with_text: number; writable: boolean;
};
export type Doc = {
  id: string; title: string; author: string | null; site_name: string | null; summary: string; category: string | null;
  location: string | null; tags: string[]; word_count: number | null; reading_minutes: number | null; reading_progress: number | null;
  opened: boolean; saved_at: string | null; published_date: string | number | null; url: string | null; reader_url: string | null;
  highlight_count: number; has_text: boolean;
  /** The feed that brought it in, when one did: its id, named by GET /reading/feeds. */
  feed_id?: number | null;
  /** A newsletter's issue: its sender, and the name you gave the newsletter, which its byline shows. */
  sender?: string | null;
  newsletter?: string | null;
  /** A book: its highlights are its content. No text, in Archive for good, opened in its highlights view, and
   *  listed in Highlights only. One of category `podcasts` is a podcast episode (Snipd's): its snips. */
  highlights_only?: boolean;
  /** Queued for the curator, as its list row says it: yours only, and only while it waits or a run has it. */
  knowledge?: QueuedState | null;
  /** What the curator's latest report on it said came of it, yours only: its list row says so while it isn't queued. */
  knowledge_added?: Added | null;
};

/** Where a document stands with the curator. `done`: the answer to adding what it already has, unchanged. */
export type QueuedState = 'waiting' | 'working';
/** `available`: a run would take it (else Add to knowledge opens the setup, KnowledgeSetup.svelte); `agents_exist`: Add to
 *  knowledge shows at all; `setup_complete`: nothing is missing, the vault lint and a chief of staff included. */
export type KnowledgeState = { document_id: string; state: 'none' | 'done' | QueuedState; reason: string; queued_at: string | null; available: boolean;
  agents_exist: boolean; setup_complete: boolean };

/** Why it matters: as long as the field takes (loam.ingest's REASON_MAX). */
export const REASON_MAX = 200;
/** A queued document's list row. */
export const knowledgeLabel = (s: QueuedState) => ({ waiting: 'Waiting for tonight', working: 'Curator working' })[s];
/** Only while it waits or a run has it does its list row say so. */
export const listedKnowledge = (k: KnowledgeState): QueuedState | null => (k.state === 'waiting' || k.state === 'working' ? k.state : null);
/** What the panel says will lead: your highlights, or with none the article. */
export const leadLine = (highlights: number) => highlights === 0
  ? 'No highlights, so the curator weighs the article itself.'
  : `Your ${highlights === 1 ? 'highlight leads' : `${highlights} highlights lead`}. The rest of the article is context.`;

/** What a document is, as Highlights names it: an article (it has text), a podcast episode or a book, by its
 *  category, never by where it came from. */
export const kindOf = (d: Pick<Doc, 'highlights_only'> & { category?: string | null }): 'article' | 'book' | 'podcast' =>
  !d.highlights_only ? 'article' : d.category === 'podcasts' ? 'podcast' : 'book';
/** Its kind as Highlights' list tags it (Article beside Book, and Podcast). */
export const kindLabel = (d: Parameters<typeof kindOf>[0]) => ({ article: 'Article', book: 'Book', podcast: 'Podcast' })[kindOf(d)];
export type FullDoc = Doc & { highlights: Highlight[]; html?: string | null; text_error?: string };
export type Listing = { documents: Doc[]; total: number; counts: Record<Location | 'highlighted', number>; library: Library | null };

/** Where a document is, said on its list item when that isn't the Inbox. */
export const PLACES: Record<string, string> = { archive: 'Archive' };

/** A run of text in the article: a text node's data, and which block element holds it (any id, the same per block). */
export type Piece = { text: string; block: number };

/** The article's text as loam matches passages in it. `at[i]` is where character i came from ([piece, offset]);
 *  `from[p][o]` is the character a position in piece p falls on (whitespace: the next character). */
export type Model = { text: string; at: [number, number][]; from: number[][] };

const SPACE = /\s/;

export function model(pieces: Piece[]): Model {
  let text = '';
  const at: [number, number][] = [];
  const from: number[][] = [];
  let block: number | null = null;
  let space = false; // whitespace seen since the last character: one space before the next
  pieces.forEach((p, pi) => {
    const f: number[] = new Array(p.text.length + 1);
    if (block !== null && p.block !== block && text && !text.endsWith('\n')) {
      text += '\n';
      at.push([pi, 0]);
      space = false;
    }
    block = p.block;
    for (let i = 0; i < p.text.length; i++) {
      const c = p.text[i];
      if (SPACE.test(c)) {
        if (text && !text.endsWith('\n')) space = true;
        f[i] = text.length + (space ? 1 : 0);
        continue;
      }
      if (space) {
        text += ' ';
        at.push([pi, i]);
        space = false;
      }
      f[i] = text.length;
      text += c;
      at.push([pi, i]);
    }
    f[p.text.length] = text.length + (space ? 1 : 0);
    from.push(f);
  });
  return { text, at, from };
}

/** Whitespace collapsed and trimmed: how a passage is compared, and sent. */
export const normalize = (s: string) => s.replace(/\s+/g, ' ').trim();

/** A selection between two model positions as the passage it highlights: where, its edges snapped (`snap`), and its
 *  text, across blocks too, each break one space (one highlight, not one per paragraph); null when
 *  there's nothing but whitespace. */
export function passageOf(m: Model, start: number, end: number): { at: [number, number]; text: string } | null {
  const at = snap(m.text, start, end);
  return at && { at, text: normalize(m.text.slice(...at)) };
}

// --- a selection's edges ---------------------------------------------------------------------------------------
// A selection a character off (a finger, a drag that started late) is snapped to clean edges before it's highlighted,
// and shown so: whitespace trimmed, an edge inside a word moved out to the word's boundary, quotes and brackets
// balanced. Nothing more is guessed: no sentences, and the punctuation that ends the last word (. , ! ? ; :) stays.

const LETTER = /[\p{L}\p{N}\p{M}]/u;
/** Character i is part of a word: a letter or a digit, or an apostrophe between two (it's, you’re). */
function inWord(t: string, i: number): boolean {
  const c = t[i] ?? '';
  return LETTER.test(c) || ((c === "'" || c === '’') && LETTER.test(t[i - 1] ?? '') && LETTER.test(t[i + 1] ?? ''));
}
const space = (t: string, i: number) => SPACE.test(t[i] ?? '');

// Quotes before brackets, so an inner pair settles first: (“word”). A straight " opens after a space, an opening mark
// or the start, and closes anywhere else.
const PAIRS: [string, string][] = [['“', '”'], ['‘', '’'], ['"', '"'], ['(', ')'], ['[', ']']];
function mark(t: string, i: number, [open, close]: [string, string]): 'open' | 'close' | null {
  const c = t[i];
  if (c === undefined || inWord(t, i)) return null; // an apostrophe, not a quote
  if (open === close) return c !== open ? null : i === 0 || space(t, i - 1) || '“‘([—–'.includes(t[i - 1]) ? 'open' : 'close';
  return c === open ? 'open' : c === close ? 'close' : null;
}

/** A ‘ opened before position s in its paragraph and not closed by then: a ’ after a letter further on closes it. */
function quoting(t: string, s: number): boolean {
  const from = t.lastIndexOf('\n', s - 1) + 1;
  const open = t.lastIndexOf('‘', s - 1);
  return open >= from && ![...t.slice(open, s)].some((c, k) => c === '’' && !inWord(t, open + k));
}

/** One kind of pair balanced in [s, e): a closing mark without its opening one takes that in when it's just outside,
 *  else, alone at the very end, it's dropped; the same the other way for an opening mark. A ’ after a letter, with no
 *  ‘ for it in its paragraph, is an apostrophe (the students’): it stays. */
function balance(t: string, s: number, e: number, pair: [string, string]): [number, number] {
  const opens: number[] = [];
  const loose: number[] = [];
  for (let i = s; i < e; i++) {
    const k = mark(t, i, pair);
    if (k === 'open') opens.push(i);
    else if (k === 'close' && opens.length) opens.pop();
    else if (k === 'close') loose.push(i);
  }
  if (loose.length) {
    if (mark(t, s - 1, pair) === 'open') s -= 1;
    else if (loose.at(-1) === e - 1 && !(pair[1] === '’' && LETTER.test(t[e - 2] ?? '') && !quoting(t, s))) e -= 1;
  }
  if (opens.length) {
    if (mark(t, e, pair) === 'close') e += 1;
    else if (opens[0] === s) s += 1;
  }
  return [s, e];
}

function trim(t: string, s: number, e: number): [number, number] {
  while (s < e && space(t, s)) s++;
  while (e > s && space(t, e - 1)) e--;
  return [s, e];
}

/** A selection's clean edges in the text `t` (either way round), or null when it's only whitespace. */
export function snap(t: string, start: number, end: number): [number, number] | null {
  let [s, e] = trim(t, Math.max(0, Math.min(start, end)), Math.min(t.length, Math.max(start, end)));
  if (s === e) return null;
  if (inWord(t, s) && inWord(t, s - 1)) while (inWord(t, s - 1)) s--;
  if (inWord(t, e - 1) && inWord(t, e)) while (inWord(t, e)) e++;
  for (let pass = 0; pass < PAIRS.length; pass++) { // until it holds: one pair's change can loosen another's
    const was = [s, e];
    for (const pair of PAIRS) [s, e] = balance(t, s, e, pair);
    [s, e] = trim(t, s, e);
    if (s === was[0] && e === was[1]) break;
  }
  return s < e ? [s, e] : null;
}

export type Edge = 'start' | 'end';
const ENDING = /[.,!?;:…”’")\]]/; // what may end the last word; snap then balances its marks

/** An edge of [s, e) moved by one word (`by`: -1 earlier, 1 later), then snapped as a selection is: editing a passage's
 *  nudge buttons. The end takes the punctuation that ends its word. The same range when that would leave
 *  nothing, or there's no word that way. */
export function nudge(t: string, [s, e]: [number, number], edge: Edge, by: -1 | 1): [number, number] {
  let i = edge === 'start' ? s : e;
  const back = (word: boolean) => { while (i > 0 && inWord(t, i - 1) === word) i--; };
  const on = (word: boolean) => { while (i < t.length && inWord(t, i) === word) i++; };
  if (edge === 'start' && by < 0) { back(false); back(true); } // to the start of the word before
  else if (edge === 'start') { on(false); on(true); on(false); } // past its word, to the start of the next
  else if (by > 0) { on(false); on(true); while (ENDING.test(t[i] ?? '')) i++; } // to the end of the next word
  else { // its last word and what ends it off, back to the end of the one before
    while (i > 0 && !inWord(t, i - 1) && !space(t, i - 1)) i--;
    back(true);
    back(false);
    while (ENDING.test(t[i] ?? '')) i++;
  }
  const moved = edge === 'start' ? snap(t, Math.min(i, e), e) : snap(t, s, Math.max(i, s));
  return moved ?? [s, e];
}

/** Where a passage is in the article, [start, end) in the model, or null. Of several places, the one nearest `hint`
 *  (0–1: how far into the text its offset says it is), else the first. Block breaks count as spaces here, so an
 *  imported highlight across paragraphs is found too. */
export function locate(m: Model, passage: string, hint: number | null = null): [number, number] | null {
  const p = normalize(passage);
  if (!p) return null;
  const flat = m.text.replace(/\n/g, ' ');
  let best: number | null = null;
  for (let i = flat.indexOf(p); i >= 0; i = flat.indexOf(p, i + 1)) {
    if (best === null) best = i;
    if (hint === null) break;
    if (Math.abs(i / flat.length - hint) < Math.abs(best / flat.length - hint)) best = i;
  }
  return best === null ? null : [best, best + p.length];
}

/** How far into the article a highlight's offset puts it, as a share of this text: a tie-breaker between equal passages. */
export const hintOf = (h: Highlight, m: Model) => (h.offset !== null && m.text.length ? Math.min(h.offset / m.text.length, 1) : null);

/** Where to take you for a highlight: its passage (`exact`, to flash), or, when loam's copy doesn't have
 *  it, near where its offset says it is, to scroll to only. An imported highlight's offset may be in another unit
 *  (loam reads it as characters into the text), so that place is approximate: one character, clamped to the text,
 *  never flashed as if it were the passage. Null when neither says. */
export function spotOf(m: Model, h: Highlight): { at: [number, number]; exact: boolean } | null {
  const at = locate(m, h.content, hintOf(h, m));
  if (at) return { at, exact: true };
  if (h.offset === null || !m.text.length) return null;
  const near = Math.min(Math.max(h.offset, 0), m.text.length - 1);
  return { at: [near, near + 1], exact: false };
}

/** Who wrote it and where, said once: Substack bylines often repeat the site ("James Clear · James Clear", or "Ethan
 *  Mollick from One Useful Thing · One Useful Thing"), so a site the author already names, in whole words, is left out.
 *  Inside a word doesn't count: "X" stays after "Max Read". */
export const byline = (d: Pick<Doc, 'author' | 'site_name' | 'newsletter'>): string => bylineParts(d).join(' · ');

/** The byline's parts, each said once: the author (a newsletter's, the name you gave it), then the site, either one
 *  left out when it's empty or named already. */
export function bylineParts(d: Pick<Doc, 'author' | 'site_name' | 'newsletter'>): string[] {
  const author = (d.newsletter || d.author)?.trim() ?? '';
  const site = d.site_name?.trim() ?? '';
  const names = author && site && ` ${author.toLowerCase()} `.includes(` ${site.toLowerCase()} `);
  return names ? [author] : [author, site].filter(Boolean);
}

/** A summary worth a line in the list: a scrap shorter than 10 characters (`"…`, an emoji) is an import's noise. */
export const summaryOf = (d: Pick<Doc, 'summary'>) => (normalize(d.summary).length < 10 ? '' : d.summary);

/** A list item's one meta line, byline first: the Reader's list and the Highlights page's. It wraps after a dot
 *  only, never before one or inside "6 min". */
export const listMeta = (d: Doc) => [byline(d).replaceAll(' ·', '\u00a0·'), ...[d.reading_minutes && `${d.reading_minutes} min`, d.saved_at && ago(d.saved_at),
  d.highlight_count && `${d.highlight_count} highlight${d.highlight_count === 1 ? '' : 's'}`].map((f) => f && f.replaceAll(' ', '\u00a0'))].filter(Boolean).join('\u00a0· ');

/** Where the article's pane is at a scroll event: how far down it is, and how far that leaves it from its end. */
export type PaneAt = { top: number; gap: number };
/** An article just opened, before any scroll event of its own: at its top, with its end as far as can be. */
export const UNSCROLLED: PaneAt = { top: 0, gap: Infinity };

/** A scroll brings you to the article's end, which opens its highlights view, only when you made it: the
 *  pane went down and its end came nearer, to within `endPx`, since the place it was last seen at. Measured from where
 *  it is, the browser's own scrolls don't do both: a clamp to content that shrank moves the pane up, scroll anchoring
 *  moves it by as much as the text above it grew or shrank, its end no nearer, and a layout shift below it doesn't move
 *  it at all. That holds only while the place is kept current: the Reader takes it again at each scroll event, when
 *  the article's size changes and when the window's does, since those change the end without a scroll event. */
export const reachedEnd = (was: PaneAt, now: PaneAt, endPx: number) => now.top > was.top && now.gap < was.gap && now.gap < endPx;

/** Swiping a list item left archives it. A gesture's axis is settled once, by its first movement past `lock` px,
 *  and kept: a movement mostly along the list is its scroll, never a swipe (a tie is a scroll too). */
export const SWIPE = { lock: 8, share: 0.3 };

export function axisOf(dx: number, dy: number): 'x' | 'y' | null {
  if (Math.hypot(dx, dy) < SWIPE.lock) return null;
  return Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
}

/** Where an item `width` px wide is drawn `dx` px into a swipe, left only and never past its width, and whether letting
 *  go there archives it: past 30% of its width. Short of that it snaps back. */
export function swiped(dx: number, width: number): { offset: number; archives: boolean } {
  const offset = Math.max(Math.min(dx, 0), -width);
  return { offset, archives: width > 0 && offset <= -width * SWIPE.share };
}

/** The Reader's list title's meta line (docs/UI.md, Reader): how many of the listed documents are unread, "2 unread";
 *  "20+ unread" while more pages could hold others; null until the list is in, so no "0 unread" shows meanwhile. The
 *  server counts places, not reads, so the count is of the documents loaded. */
export function unreadSaid(docs: Pick<Doc, 'opened'>[] | null, more: boolean): { n: string; said: string } | null {
  if (!docs) return null;
  const n = `${docs.filter((d) => !d.opened).length}${more ? '+' : ''}`;
  return { n, said: `${n} unread` };
}
