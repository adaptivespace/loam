// Contact decisions in your Inbox (ADR 0065): what an agent couldn't settle about a contact waits here, beside the
// unplanned work, for you to decide. Yours alone, as the rest of the Inbox: no agent reads one, and nothing you decide
// reaches an agent but what it writes in the agent's name. A `match`: a moment whose name could be more than one
// contact, added to one of them, made a contact of its own, or ignored. A `change`: an agent's overwrite or removal,
// applied (while the contact holds what it held) or dismissed. A `merge`: two contacts that may be one person, merged in
// the merge view or dismissed (not the same, for good). Ignoring and dismissing take a note, if you like.
// The Inbox shows them among everything else that waits for you (lib/inbox), with one selection (`kept`, `step`).

import { api } from './api';
import type { Review } from './contacts';
import { toast } from './toasts.svelte';
import { takeOut, Writes, type Notify } from './unplanned.svelte';

export type Settle = { action: 'add'; contact_id: string } | { action: 'create' } | { action: 'ignore'; note?: string }
  | { action: 'apply' } | { action: 'dismiss'; note?: string };

export interface Transport {
  list(): Promise<Review[]>;
  settle(id: number, body: Settle): Promise<unknown>;
}

const http: Transport = {
  list: async () => (await api.get<{ reviews: Review[] }>('/contact-reviews')).reviews,
  settle: (id, body) => api.post(`/contact-reviews/${id}`, body),
};

export class Decisions {
  /** The decisions waiting, oldest first as loam lists them; their count is part of the sidebar's badge. */
  reviews = $state.raw<Review[]>([]);
  loaded = $state(false);
  /** Told of a decision a refused write put back (`takeOut`): the Inbox selects it again while it's open. */
  restored: ((id: number) => void) | null = null;
  private writes = new Writes();

  constructor(private t: Transport = http, private notify: Notify = (message, tone) => void toast(message, { tone })) {}

  async load() {
    this.reviews = await this.writes.read(() => this.t.list());
    this.loaded = true;
  }

  /** Settle one: it leaves the list at once (`takeOut`), and `said` is the toast once loam has it. */
  settle(id: number, body: Settle, said: string) {
    return takeOut({ get: () => this.reviews, set: (rows) => (this.reviews = rows), writes: this.writes }, id, async () => {
      await this.t.settle(id, body);
      this.notify(said);
    }, () => this.load(), this.notify, 'Couldn’t settle it', this.restored, (err) => {
      if (err.code === 'stale') this.notify('Changed since: nothing was applied', 'error'); // the contact changed after your Inbox loaded
    });
  }
}

export const decisions = new Decisions();

/** Where the selection is once the rows changed from `before` to `after`: on its row while that's there; a row gone (you
 *  placed, dismissed or settled it), on the next one still there, else the one above; with none selected, the first. */
export function kept(before: string[], selected: string | null, after: string[]): string | null {
  if (selected !== null && after.includes(selected)) return selected;
  const at = selected === null ? -1 : before.indexOf(selected);
  const next = [...before.slice(at + 1), ...before.slice(0, Math.max(at, 0)).reverse()].find((k) => after.includes(k));
  return (at >= 0 ? next : undefined) ?? after[0] ?? null;
}

/** The selection one row up (-1) or down (+1); at an end it stays. */
export function step(keys: string[], selected: string | null, by: -1 | 1): string | null {
  const i = selected === null ? -1 : keys.indexOf(selected);
  return keys[Math.min(Math.max(i + by, 0), keys.length - 1)] ?? null;
}
