// Every tag with its pin, badge and order (GET /tags). Pinned tags drive the filter chips and row badges.

import { api } from './api';
import { tagKey } from './tags';
import { toast } from './toasts.svelte';

export type Tag = { id: number; key: string; display: string; pinned: boolean; badge: Badge | null; sort: number; count: number };
/** Badge colors, deliberately not the 6 goal colors, so a badge is never mistaken for a goal's color. */
export const BADGES = ['slate', 'teal', 'sand', 'rose', 'indigo', 'olive'] as const;
export type Badge = (typeof BADGES)[number];

class Tags {
  list = $state<Tag[]>([]);
  pinned = $derived(this.list.filter((t) => t.pinned).sort((a, b) => a.sort - b.sort));
  pinnedKeys = $derived(new Set(this.pinned.map((t) => t.key)));
  #answered = () => {};
  /** Settles once the first load has answered, failed or timed out: what the filter keys mean waits for it (filter.key). */
  readonly ready = new Promise<void>((ok) => (this.#answered = ok));

  async load() {
    try {
      // staff-engineer: 10 s, as the outbox's: a stalled answer would hold the filter keys pressed meanwhile.
      this.list = (await api.get<{ tags: Tag[] }>('/tags', { timeout: 10_000 })).tags;
    } finally {
      this.#answered();
    }
  }

  byKey(key: string): Tag | undefined {
    return this.list.find((t) => t.key === tagKey(key));
  }

  /** A tag's colour: its badge, or for a tag that has none (badges come with pinning) a fixed pick by its name,
   *  so every tag has the same colour wherever it shows. */
  badgeOf(key: string): Badge {
    const badge = this.byKey(key)?.badge;
    if (badge) return badge;
    let h = 0;
    for (const c of tagKey(key)) h = (h * 31 + c.codePointAt(0)!) >>> 0;
    return BADGES[h % BADGES.length];
  }

  /** Tags in the server's order: pinned first, in pinned order, then the rest A–Z, so a reply doesn't reshuffle them. */
  ordered(tags: string[]): string[] {
    const rank = (t: string) => this.pinned.findIndex((p) => p.key === tagKey(t));
    return [...tags].sort((a, b) => ((rank(a) + 1 || Infinity) - (rank(b) + 1 || Infinity)) || tagKey(a).localeCompare(tagKey(b)));
  }

  display(key: string): string {
    return this.byKey(key)?.display ?? key;
  }

  async patch(id: number, body: Partial<Pick<Tag, 'pinned' | 'badge' | 'sort'>>) {
    const before = this.list;
    this.list = this.list.map((t) => (t.id === id ? { ...t, ...body } : t));
    try {
      await api.patch(`/tags/${id}`, body);
      await this.load();
    } catch (err) {
      this.list = before;
      toast(`Couldn’t change the tag: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  async pinByName(name: string) {
    try {
      await api.post('/tags', { name, pinned: true });
      await this.load();
    } catch (err) {
      toast(`Couldn’t pin #${name}: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  /** Move a pinned tag up or down the pinned order (filter chips 1–9 follow it). */
  async shift(id: number, delta: -1 | 1) {
    const list = this.pinned;
    const i = list.findIndex((t) => t.id === id);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= list.length) return;
    const beyond = list[j + delta];
    const sort = beyond ? (list[j].sort + beyond.sort) / 2 : list[j].sort + delta;
    await this.patch(id, { sort });
  }
}

export const tagStore = new Tags();
