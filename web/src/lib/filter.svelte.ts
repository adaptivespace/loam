// The quick filter: chips for pinned tags plus "Untagged" (OR), and a free filter box with text,
// #tags and @assignee (AND with the chips). Remembered per device.

import type { Goal } from './store.svelte';
import { tagKey } from './tags';
import { tagStore } from './tagstore.svelte';

const STORAGE = 'loam.filter';
/** The chip for goals without any pinned tag: the safety net, so nothing silently disappears. */
export const UNTAGGED = 'untagged:';

/** What the filter looks at: a goal, or an event (tags and a title, never an assignee). */
export type Filterable = Pick<Goal, 'tags' | 'title'> & { assignee?: string | null };

/** Whether a goal or an event passes: any chip (OR), then every word, #tag and @assignee of the box (AND). */
export function matches(g: Filterable, chips: string[], text: string, pinned: Set<string>): boolean {
  const keys = g.tags.map(tagKey);
  if (chips.length && !chips.some((c) => (c === UNTAGGED ? !keys.some((k) => pinned.has(k)) : keys.includes(c)))) return false;
  const title = g.title.toLowerCase();
  const assignee = g.assignee?.toLowerCase();
  for (const word of text.toLowerCase().split(/\s+/).filter(Boolean)) {
    const hit = word.startsWith('#') ? keys.includes(word.slice(1)) : word.startsWith('@') ? assignee === word.slice(1) : title.includes(word);
    if (!hit) return false;
  }
  return true;
}

/** Short words for what the filter shows: "#work", "#work · #personal", "Untagged", or the box's text. */
export function filterLabel(chips: string[], text: string, display: (key: string) => string): string {
  const parts = chips.map((c) => (c === UNTAGGED ? 'Untagged' : `#${display(c)}`));
  if (text.trim()) parts.push(`“${text.trim()}”`);
  return parts.join(' · ');
}

function saved(): { chips?: string[]; text?: string } {
  try {
    return JSON.parse(localStorage.getItem(STORAGE) ?? '{}');
  } catch {
    return {};
  }
}

class Filter {
  chips = $state<string[]>(saved().chips ?? []);
  text = $state(saved().text ?? '');
  active = $derived(this.chips.length > 0 || this.text.trim() !== '');

  /** The board's filter keys: 1–9 toggle a chip (the pinned tags in order, then Untagged; none past them), 0 shows all.
   *  They wait for the first tag list: the board shows before it has come, and until then Untagged is the only chip, so a
   *  1 pressed as the board appears would hide #work rather than show it. Chained on the one promise, they keep the
   *  order pressed: 1 then 0 is all. */
  key(n: number) {
    void tagStore.ready.then(() => {
      if (!n) return this.clear();
      const chip = [...tagStore.pinned.map((t) => t.key), UNTAGGED][n - 1];
      if (chip) this.toggle(chip);
    });
  }

  toggle(chip: string) {
    this.chips = this.chips.includes(chip) ? this.chips.filter((c) => c !== chip) : [...this.chips, chip];
    this.persist();
  }

  setText(text: string) {
    this.text = text;
    this.persist();
  }

  /** The All chip: no tag narrowing (the filter box stays as typed). */
  showAll() {
    this.chips = [];
    this.persist();
  }

  clear() {
    this.chips = [];
    this.text = '';
    this.persist();
  }

  private persist() {
    try {
      localStorage.setItem(STORAGE, JSON.stringify({ chips: this.chips, text: this.text }));
    } catch {
      /* storage unavailable: the filter just isn't remembered */
    }
  }
}

export const filter = new Filter();
