// The daily review (ADR 0031): today's set of your highlights as loam keeps it, answered one at a time. loam
// picks the set and keeps where you are (each highlight answered today is done), so the page shows what it answers.
// Pure, so vitest runs it.

import type { Highlight } from './highlights';
import type { Doc } from './reading';

export type Answer = 'keep' | 'more' | 'less' | 'never';
export type Card = Highlight & { id: string; document: Pick<Doc, 'id' | 'title' | 'author' | 'site_name' | 'highlights_only'> & Partial<Pick<Doc, 'category'>>; done: boolean };
/** Today's set (GET /reading/review): `left` to answer, `reviewed` today, and how many tomorrow's would hold now. */
export type Review = { date: string; highlights: Card[]; left: number; reviewed: number; tomorrow: number };

/** The answers: the card's buttons, their keys (lib/keys.ts's `review` row) and what the toast says. */
export const ANSWERS: { id: Answer; label: string; key: string; said: string }[] = [
  { id: 'keep', label: 'Keep', key: 'k', said: 'Kept' },
  { id: 'more', label: 'More often', key: 'm', said: 'Coming back more often' },
  { id: 'less', label: 'Less often', key: 'l', said: 'Coming back less often' },
  { id: 'never', label: 'Not again', key: 'x', said: 'Out of your review' },
];

/** The highlight to answer now: the set's first not answered today; none at the end, or with nothing to review. */
export const current = (r: Review | null): Card | null => r?.highlights.find((h) => !h.done) ?? null;

/** Where you are in the set, for a screen reader and the card's corner: "2 of 5". */
export const position = (r: Review, card: Card) => `${r.highlights.indexOf(card) + 1} of ${r.highlights.length}`;

/** The end of the set: how many you reviewed, and what tomorrow brings (a count only). */
export function ending(r: Review): string {
  const n = (k: number, what: string) => `${k} ${what}${k === 1 ? '' : 's'}`;
  const tomorrow = r.tomorrow ? `Tomorrow: ${n(r.tomorrow, 'highlight')}.` : 'Nothing is due tomorrow.';
  return `You reviewed ${n(r.reviewed, 'highlight')} today. ${tomorrow}`;
}
