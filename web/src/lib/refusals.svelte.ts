// Writes refused because of a level (GET /refusals): what an agent tried to send, post or write, and loam kept it
// from because of what it had read. The agent is told at once; your Inbox's Problems tell you, for the 7 days loam lists
// them. Dismiss is loam's (POST /refusals/dismiss): gone in every browser and on every device.

import { api } from './api';

export type Refusal = {
  key: string; kind: 'message' | 'github' | 'note'; code: string; at: string; agent_id: number; agent: string; run_id: number | null;
  what: string; where: string; path: string | null; reason: string; repeats: number;
};

/** What the agent tried, in a sentence: "curator tried to change “Plans.md” in Work". */
export function tried(r: Refusal): string {
  if (r.kind === 'note') return `${r.agent} tried to change ${r.path ? `“${r.path}”` : 'a note'} in ${r.where}`;
  if (r.kind === 'message') return `${r.agent} tried to send a message to ${r.where}`;
  return `${r.agent} tried to ${r.what} on ${r.where}, as you`;
}

/** loam's reason, ending on what became of it. */
export function outcome(r: Refusal): string {
  const said = r.reason.replace(/\.?\s*$/, '');
  return /Nothing was (written|sent)/.test(said) ? `${said}.` : `${said}. Nothing was ${r.kind === 'message' ? 'sent' : 'written'}.`;
}

class Refusals {
  /** The Inbox's rows, and part of its count. */
  list = $state.raw<Refusal[]>([]);

  async load() {
    this.list = (await api.get<{ refusals: Refusal[] }>('/refusals')).refusals;
  }

  /** Gone from the list, everywhere; a refused dismissal throws, and the row stays. */
  async dismiss(key: string) {
    await api.post('/refusals/dismiss', { keys: [key] });
    this.list = this.list.filter((r) => r.key !== key);
  }
}

export const refusals = new Refusals();
