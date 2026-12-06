// A hook's calls waiting for you before they're handed to its agent (loam/hook_calls.py, GET /hook-calls): your
// Inbox's approvals of that kind. Allow once, Allow for 30 days, Allow from now on (those two with the 6-digit code) or
// Dismiss (POST /hook-calls/{id}); an allow names what you saw (`seen`), so it hands exactly that.

import { api } from './api';
import type { SourceLevel } from './agents';

export type HookCall = {
  id: number; integration_id: number; hook: string; agent_id: number; agent: string | null; instruction: string; level: SourceLevel;
  content: string; // the call as the agent gets it: JSON, every hidden character written as its escape
  changed: boolean; // it came while an earlier call with its key and other content waited, or was handed and not done
  created_at: string; seen: string;
  problem: string | null; // why it can't be handed now, in loam's words: only Dismiss
};
export type Decision = 'once' | 'days' | 'always' | 'dismiss';

/** A hook's settings for Hand to an agent, in its config (loam/integrations/webhook.py), as Settings edits them. */
export type HookSettings = { agent_id: number | null; instruction: string; level: SourceLevel; runs_per_hour: number; runs_per_day: number };
export const HOOK_DEFAULTS: HookSettings = { agent_id: null, instruction: '', level: 'restricted', runs_per_hour: 10, runs_per_day: 50 };

/** A hook's settings as saved: its config's, each the default where it has none. */
export const hookOf = (config: Record<string, unknown>): HookSettings => ({
  agent_id: (config.agent_id as number | null | undefined) ?? null, instruction: (config.instruction as string | null | undefined) ?? '',
  level: (config.level as SourceLevel | undefined) ?? HOOK_DEFAULTS.level, runs_per_hour: (config.runs_per_hour as number | undefined) ?? HOOK_DEFAULTS.runs_per_hour,
  runs_per_day: (config.runs_per_day as number | undefined) ?? HOOK_DEFAULTS.runs_per_day,
});

/** What a call asks, in a sentence: "Zapier news wants Clipper to act". */
export const asks = (c: HookCall): string => `${c.hook} wants ${c.agent ?? 'a deleted agent'} to act`;

/** A text long enough to open in full: past 12 lines or 1,200 characters. */
export const long = (text: string): boolean => text.length > 1200 || text.split('\n').length > 12;

class HookCalls {
  /** The Inbox's rows, and part of its count. */
  list = $state.raw<HookCall[]>([]);

  async load() {
    this.list = (await api.get<{ calls: HookCall[] }>('/hook-calls')).calls;
  }

  /** Your decision; the server's refusal throws (a code it wants, `changed`, `cant`), and the list is loaded again either way. */
  async decide(c: HookCall, action: Decision, more: { code?: string } = {}) {
    try {
      await api.post(`/hook-calls/${c.id}`, { action, seen: c.seen, ...more });
    } finally {
      await this.load().catch(() => {});
    }
  }
}

export const hookCalls = new HookCalls();
