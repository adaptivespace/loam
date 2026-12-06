// The daily review on the Highlights page: today's set as loam last answered, for the Review tab's count
// and its card. Every change answers the set as it is then, so nothing here is optimistic. An answer loam refuses because the
// card was stale (`not_today`: past midnight, a new day's set; `answered`: in another tab) loads the set again.

import { api, HttpError } from './api';
import type { Result } from './reading.svelte';
import type { Answer, Review } from './review';

const STALE = ['not_today', 'answered'];

class Reviewing {
  now = $state<Review | null>(null);
  failed = $state(false);
  /** Bumped as each of loam's answers is shown. A look drops its own if another was shown while it was out: that one
   *  may be newer, an answer saved meanwhile (which a look read before would undo on screen) or a later look. A change
   *  that failed showed nothing, and doesn't count. */
  private shown = 0;

  /** Today's set; loam picks it on the day's first look. */
  async load() {
    const at = this.shown;
    try {
      const got = await api.get<Review>('/reading/review');
      if (at !== this.shown) return;
      this.now = got;
      this.shown++;
      this.failed = false;
    } catch {
      this.failed = true;
    }
  }

  private async send(run: () => Promise<Review>): Promise<Result<Review>> {
    try {
      this.now = await run();
      this.shown++;
      return { ok: true, value: this.now };
    } catch (err) {
      const code = err instanceof HttpError ? err.code : 'error';
      if (STALE.includes(code)) await this.load();
      return { ok: false, code, message: err instanceof Error ? err.message : 'Something went wrong' };
    }
  }

  answer = (id: string, answer: Answer) => this.send(() => api.post<Review>(`/reading/review/${id}`, { answer }));
  /** Undo: the day's last answer, which must be this highlight's. */
  undo = (id: string) => this.send(() => api.del<Review>(`/reading/review/${id}`));
  /** One more: five more for today, when there are any. */
  more = () => this.send(() => api.post<Review>('/reading/review/more'));

  /** A note saved on a card (reading.note sends it): the card shows it without asking again. */
  noted(id: string, notes: string) {
    if (this.now) this.now = { ...this.now, highlights: this.now.highlights.map((h) => (h.id === id ? { ...h, notes } : h)) };
  }

  /** A card starred or not (reading.favorite sends it): not an answer, so the card stays where it is. */
  starred(id: string, favorite: boolean) {
    if (this.now) this.now = { ...this.now, highlights: this.now.highlights.map((h) => (h.id === id ? { ...h, favorite } : h)) };
  }
}

export const reviewing = new Reviewing();
