// A highlight's star, wherever it's shown (HighlightItem, the review card): a tap shows at once, and goes to
// loam (reading.favorite), one request at a time per highlight; taps while one is on its way change what's wanted, and
// the last one wins. Refused, the star is back as loam has it, and a toast says why. No toast otherwise.

import { keyOf, type Highlight } from './highlights';
import { reading } from './reading.svelte';
import { toast } from './toasts.svelte';

export class Stars {
  private want = $state<Record<string, boolean>>({}); // by keyOf, while loam doesn't have it yet
  private sending = new Set<string>();

  /** Whether it's shown starred: what you last tapped, else what loam says. */
  on(h: Highlight): boolean {
    return this.want[keyOf(h)] ?? h.favorite;
  }

  /** A tap: the other way. `after` hears the highlight as loam has it once the taps have gone, if loam took any of
   *  them (a later one refused too); `failed`, why one was refused (`not_found`: deleted elsewhere). */
  async tap(h: Highlight, after?: (now: Highlight) => void, failed?: (code: string) => void) {
    const k = keyOf(h);
    this.want[k] = !this.on(h);
    if (this.sending.has(k)) return;
    this.sending.add(k);
    let now = h;
    try {
      while (k in this.want && this.want[k] !== now.favorite) {
        const done = await reading.favorite(now, this.want[k]);
        if (!done.ok) {
          toast(done.message, { tone: 'error' });
          failed?.(done.code);
          break;
        }
        now = done.value;
      }
      if (now !== h) after?.(now);
    } finally {
      this.sending.delete(k);
      delete this.want[k];
    }
  }
}

export const stars = new Stars();
