// Highlights' Sources: its fourth tab, beside Documents, Review and Favorites. Where your highlights were made:
// the Reader's own, and each integration that brings books with their highlights (Kindle, Snipd). Pure, so vitest runs it.
//
// Its addresses: #/highlights/sources, the list; #/highlights/sources/reader, the Reader's own in the pane;
// #/highlights/sources/<integration id>, one integration's; #/highlights/sources/<kind>, a kind whose integration is
// gone, its books still here.

import { ago } from './format';
import type { Integration } from './integrations.svelte';

import { SOURCES_TAB } from './highlights';

export { SOURCES_TAB };
/** The kinds whose integrations bring highlights (a book's `origin` is its kind). */
export const HIGHLIGHT_KINDS = ['kindle', 'snipd'] as const;
export type HighlightKind = (typeof HIGHLIGHT_KINDS)[number];
export const isHighlightKind = (kind: string): kind is HighlightKind => (HIGHLIGHT_KINDS as readonly string[]).includes(kind);

/** A source: the Reader's own highlights, an integration by its id, or a kind whose integration is gone. */
export type SourceKey = 'reader' | number | HighlightKind;
/** The names of the sources that aren't an integration: the Reader's own, and each kind's, as Sources lists
 *  them. */
export const SOURCE_NAMES: Record<Exclude<SourceKey, number>, string> = { reader: 'The Reader', kindle: 'Kindle', snipd: 'Snipd' };
/** How many documents with highlights a source has, how many highlights, and when the newest came
 *  (GET /reading/highlights/sources, by `reader` or a kind). */
export type Counts = { documents: number; highlights: number; newest_at: string | null };

export const sourceHref = (key: SourceKey) => `${SOURCES_TAB}/${key}`;
/** The source an address shows in the pane, or null (the list, or another tab). */
export function sourceOf(hash: string): SourceKey | null {
  const m = hash.match(/^#\/highlights\/sources\/(reader|kindle|snipd|[1-9][0-9]{0,15})$/);
  return !m ? null : m[1] === 'reader' || isHighlightKind(m[1]) ? (m[1] as 'reader' | HighlightKind) : Number(m[1]);
}
/** Settings' form for a new integration of this kind (Connect Kindle, Connect Snipd). */
export const connectHref = (kind: HighlightKind) => `#/settings/sources/new?kind=${kind}`;
export const CONNECT_LABELS: Record<HighlightKind, string> = { kindle: 'Connect Kindle', snipd: 'Connect Snipd' };

const NOUNS: Record<string, [string, string]> = { reader: ['article', 'articles'], kindle: ['book', 'books'], snipd: ['episode', 'episodes'] };
const count = (n: number, [one, many]: [string, string]) => `${n} ${n === 1 ? one : many}`;

/** What a source holds, in its own words: "3 books · 12 highlights", or that it has none yet. */
export function countsSaid(c: Counts | undefined, key: string): string {
  if (!c?.documents) return 'No highlights yet';
  return `${count(c.documents, NOUNS[key] ?? ['document', 'documents'])} · ${count(c.highlights, ['highlight', 'highlights'])}`;
}

/** An integration's sync, as Settings → Sources says it: Disabled, Syncing…, Synced <when>, or Not synced yet. */
export function syncSaid(i: Pick<Integration, 'enabled' | 'syncing' | 'last_success_at'>): string {
  if (!i.enabled) return 'Disabled';
  if (i.syncing) return 'Syncing…';
  return i.last_success_at ? `Synced ${ago(i.last_success_at)}` : 'Not synced yet';
}

/** Whether loam pulls this integration (Sync now), rather than its items being pushed to it (Kindle's extension). */
export const pulls = (i: Pick<Integration, 'ways_in'>) => (i.ways_in ?? []).includes('pull');
