// The agents (GET /agents), for @name in capture, the filter box and the drawer's "Assigned to".

import { api } from './api';
import type { Agent } from './agents';
import { offline, unreachable } from './offline';

class Agents {
  list = $state<Agent[]>([]);
  chief = $state<number | null>(null); // your chief of staff (ADR 0039): who a passage's panel asks first
  runtimes = $state<string[] | null>(null); // the runtimes loam's agent runner has, null: unknown; the agent page offers Codex by it

  async load() {
    const got = await api.get<{ agents: Agent[]; chief_of_staff_id?: number | null; runtimes?: string[] | null }>('/agents').catch(async (err: unknown) => {
      // Offline, the names last read, so "Call @assistant 9:30" captured offline is assigned as it is online.
      if (unreachable(err) && !this.list.length) this.list = (await offline.get<Agent[]>('agents')) ?? [];
      throw err;
    });
    this.list = got.agents;
    void offline.put('agents', got.agents.map(({ id, name }) => ({ id, name }))); // ids and names only
    this.chief = got.chief_of_staff_id ?? null;
    this.runtimes = got.runtimes ?? null;
  }
}

export const agentStore = new Agents();
