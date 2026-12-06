// USER.md's suggestions: what the nightly review suggests changing in USER.md, waiting for you on User & Memory
// (loam/user_md.py). One read serves the list and the badge on Settings → User & Memory, which counts those waiting.

import { api } from './api';

export type Operation = { action: 'add' | 'patch' | 'remove'; text?: string; old_text?: string };
export type Suggestion = {
  id: number; operations: Operation[]; reason: string; facts: string[]; agent_id: number; agent: string; run_id: number | null;
  user_md_id: number | null; state: 'waiting' | 'stale'; created_at: string; decided_at: string | null;
  /** The change as two texts: against USER.md now while it applies, else against the version it was made against. */
  before: string; after: string | null;
  /** `before`'s etag: what Approve sends, so it applies only to the USER.md you saw it against. */
  etag: string;
  /** Why it no longer applies (or, stale, didn't when you approved it); null while it does. */
  why: string | null;
};

class Suggestions {
  list = $state.raw<Suggestion[]>([]); // newest first: those waiting, and stale ones of the last 30 days
  waiting = $state(0); // the badge

  async load() {
    ({ suggestions: this.list, waiting: this.waiting } = await api.get<{ suggestions: Suggestion[]; waiting: number }>('/user-md/suggestions'));
  }
}

export const suggestions = new Suggestions();
