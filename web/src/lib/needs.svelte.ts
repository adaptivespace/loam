// Needs you from the knowledge jobs: the sources a curator couldn't place, the problems a vault
// lint left you, and the vaults a job's sources wait on for their levels (GET /ingest/review). One read serves your
// Inbox, its count in the sidebar, and Knowledge's Changes view, so a question settled in one is gone from both.

import { api } from './api';

/** A question: a source the curator couldn't place (`source`), or a vault lint's problem it sent you (`lint`,
 *  with its `rule`). Each ledger numbers its own rows, so a row is its kind and its id. */
export type Review = {
  id: number; kind: 'source' | 'lint'; job: string; agent: string; vault_id: number; path: string; reason: string; at: string; document_id: string | null;
  title: string | null; rule?: string;
};
/** A vault a job's sources wait on for their levels (ADR 0066): above the vault's level (`why` `level`),
 *  or above its agent's clearance (`clearance`). `reason` is loam's, naming the levels and the way out; `reading`: their
 *  source is your reading library. `sources`: how many of an ingest job's wait; null for a vault lint's, whose problems
 *  are found only by reading the vault. Nothing is stored: it's gone once the level, the clearance or the job's target
 *  changes. */
export type Held = {
  kind: 'source' | 'lint'; job: string; agent: string; agent_id: number; vault_id: number; name: string; sources: number | null;
  why: 'level' | 'clearance'; reading: boolean; reason: string;
};

/** Where a hold's way out is set, when it isn't the vault's own settings: the agent's Access for its clearance, Sources
 *  for your reading library's level (among loam's own). */
export function heldLink(h: Held): { href: string; text: string } | null {
  if (h.why === 'clearance') return { href: `#/settings/agents/${h.agent_id}/access`, text: `${h.agent}’s Access` };
  if (h.reading) return { href: '#/settings/sources', text: 'Your reading library’s level' };
  return null;
}

class Needs {
  review = $state<Review[]>([]);
  held = $state<Held[]>([]);
  /** Told of a question you settled, wherever: Knowledge's changelog marks it there. */
  resolved: ((r: Review, outcome: 'filed' | 'dismissed') => void) | null = null;

  async load() {
    ({ review: this.review, held: this.held } = await api.get<{ review: Review[]; held: Held[] }>('/ingest/review'));
  }

  /** You filed it yourself, or dismiss it: it leaves Needs you. */
  async resolve(r: Review, outcome: 'filed' | 'dismissed') {
    await api.post(`/ingest/review/${r.id}`, { outcome, kind: r.kind });
    this.review = this.review.filter((x) => x.kind !== r.kind || x.id !== r.id);
    this.resolved?.(r, outcome);
  }
}

export const needs = new Needs();
