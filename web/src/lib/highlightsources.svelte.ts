// Highlights' Sources: the integrations that bring highlights and how many each brought, loaded once for the list
// and the pane beside it, and again after a change (Sync now, Pause, Resume).

import { api } from './api';
import { isHighlightKind, type Counts } from './highlightsources';
import type { Integration } from './integrations.svelte';

class HighlightSources {
  integrations = $state<Integration[] | null>(null);
  counts = $state<Record<string, Counts>>({});
  failed = $state(false);

  async load() {
    try {
      const [listed, counted] = await Promise.all([
        api.get<{ integrations: Integration[] }>('/integrations'),
        api.get<{ sources: Record<string, Counts> }>('/reading/highlights/sources'),
      ]);
      this.integrations = listed.integrations.filter((i) => isHighlightKind(i.kind)).sort((a, b) => a.name.localeCompare(b.name));
      this.counts = counted.sources;
      this.failed = false;
    } catch (err) {
      this.failed = true;
      throw err;
    }
  }
}

export const highlightSources = new HighlightSources();
