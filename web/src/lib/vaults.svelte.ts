// Your vaults as the agent page judges vault grants against them: GET /vaults, your session (every vault).

import { api } from './api';
import type { VaultTarget } from './agents';

class Vaults {
  list = $state<VaultTarget[]>([]);

  async load() {
    this.list = (await api.get<{ vaults: VaultTarget[] }>('/vaults')).vaults;
  }
}

export const vaults = new Vaults();
