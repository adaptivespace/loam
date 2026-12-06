// Your Inbox (ADR 0030): work a source brought that isn't on a day, week or month yet. Each entry is placed on a
// horizon, which creates the goal, or dismissed. Yours alone: agents never see it, and nothing here reaches one.
// Called `unplanned` in code, beside the agents' inbox (loam.inbox), so the two never mix.

import { api, HttpError } from './api';
import { store, type Goal } from './store.svelte';
import { toast } from './toasts.svelte';

export type Place = 'day' | 'week' | 'month' | 'year';
export type Entry = {
  id: number; source: string; key: string; title: string; link: string | null; tags: string[];
  /** The source's suggestion, if any. */
  horizon: Place | null;
  created_at: string; state: 'open' | 'planned' | 'dismissed'; goal_id: string | null;
};

/** The choices, in the row's order, with their keys: Pick a date (`pick`) is a day you choose. Dismiss (x) follows. Later
 *  (a year) went with docs/UI.md: a source may still suggest `year`, which then marks no button as suggested. */
export const PLACES: { label: string; key: string; horizon: Place; pick?: true }[] = [
  { label: 'Today', key: 't', horizon: 'day' },
  { label: 'This week', key: 'w', horizon: 'week' },
  { label: 'This month', key: 'm', horizon: 'month' },
  { label: 'Pick a date', key: 'd', horizon: 'day', pick: true },
];

export interface Transport {
  list(): Promise<Entry[]>;
  plan(id: number, horizon: Place, date: string | null): Promise<{ entry: Entry; goal: Goal }>;
  dismiss(id: number): Promise<unknown>;
}

const http: Transport = {
  list: async () => (await api.get<{ entries: Entry[] }>('/unplanned?state=open')).entries,
  plan: (id, horizon, date) => api.post(`/unplanned/${id}/plan`, date ? { horizon, date } : { horizon }),
  dismiss: (id) => api.post(`/unplanned/${id}/dismiss`),
};

export type Notify = (message: string, tone?: 'info' | 'error') => void;

/** A list's writes on their way (`takeOut`), so reading the list can't undo one. An answer leaves out a row whose
 *  write is still on its way; an answer to a read that was out when a write landed is read again, since loam may have
 *  answered it before the write. The Inbox reads its lists as loam starts and again as the page opens: under load the
 *  later answer came after a key had placed an entry, and brought the entry back.
 *  staff-engineer: read again for as long as writes land during each read, at a person's pace: in practice once. */
export class Writes {
  private out = new Set<number>();
  private landed = 0;

  async read<T extends { id: number }>(list: () => Promise<T[]>): Promise<T[]> {
    for (;;) {
      const at = this.landed;
      const rows = await list();
      if (at === this.landed) return rows.filter((r) => !this.out.has(r.id));
    }
  }

  async run(id: number, write: () => Promise<unknown>) {
    this.out.add(id);
    try {
      await write();
    } finally {
      this.out.delete(id);
      this.landed += 1;
    }
  }
}

/** A list a row is taken out of at once (`takeOut`), its reads through `writes`. */
export type Rows<T> = { get: () => T[]; set: (rows: T[]) => void; writes: Writes };

/** The row leaves the list at once while `run` writes. Refused, it's back where it was, `restore` is told (the Inbox
 *  selects it again), and `notify` says why; settled meanwhile elsewhere (409: another tab), it stays gone, `conflict`
 *  is told (a stale change's 409 isn't silent) and `reload` reads the list again. Your Inbox's two lists, the unplanned entries and the contact decisions, both take their rows
 *  out this way. */
export async function takeOut<T extends { id: number }>(rows: Rows<T>, id: number, run: () => Promise<unknown>, reload: () => Promise<unknown>,
                                                         notify: Notify, failure: string, restore?: ((id: number) => void) | null,
                                                         conflict?: (err: HttpError) => void) {
  const i = rows.get().findIndex((e) => e.id === id);
  if (i < 0) return;
  const row = rows.get()[i];
  rows.set(rows.get().filter((e) => e.id !== id));
  try {
    await rows.writes.run(id, run);
  } catch (err) {
    if (err instanceof HttpError && err.status === 409) {
      conflict?.(err); // one a 409 says more about than "settled elsewhere"
      return void reload().catch(() => {});
    }
    rows.set([...rows.get().slice(0, i), row, ...rows.get().slice(i)]);
    restore?.(id);
    notify(`${failure}: ${err instanceof Error ? err.message : 'try again'}`, 'error');
  }
}

export class Unplanned {
  /** The open entries, newest first; their count is part of the sidebar's badge. */
  entries = $state.raw<Entry[]>([]);
  loaded = $state(false);
  /** Told of an entry a refused write put back (`takeOut`): the Inbox selects it again while it's open. */
  restored: ((id: number) => void) | null = null;
  private writes = new Writes();

  constructor(private t: Transport = http, private placed: (goal: Goal) => void = (g) => store.adopt(g),
              private notify: Notify = (message, tone) => void toast(message, { tone })) {}

  async load() {
    this.entries = await this.writes.read(() => this.t.list());
    this.loaded = true;
  }

  /** Place the entry in the horizon's period containing `date` (today's without one). */
  place(id: number, horizon: Place, date: string | null = null, label = '') {
    return this.take(id, async () => {
      const { goal } = await this.t.plan(id, horizon, date);
      this.placed(goal);
      if (label) this.notify(`Placed: ${label}`);
    }, 'Couldn’t place it');
  }

  dismiss(id: number) {
    return this.take(id, () => this.t.dismiss(id), 'Couldn’t dismiss it');
  }

  /** Placed or dismissed: out of the list at once (`takeOut`). */
  private take(id: number, run: () => Promise<unknown>, failure: string) {
    return takeOut({ get: () => this.entries, set: (rows) => (this.entries = rows), writes: this.writes }, id, run, () => this.load(), this.notify, failure,
                   this.restored);
  }
}

export const unplanned = new Unplanned();
