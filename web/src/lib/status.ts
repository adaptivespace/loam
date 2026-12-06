// The one status chip (docs/UI.md rule 23): four states, each a token. OK in --ok, needs attention in --warn, off in
// --line-strong, failed in --danger. An integration's five healths map onto them: warning is a failure the next sync may
// clear, so it reads as failed; needs_attention waits for you, so it's the amber one.

import { HEALTH_LABELS, type Health } from './integrations.svelte';

export type Status = 'ok' | 'attention' | 'off' | 'failed';

export const healthStatus = (health: Health): Status =>
  health === 'ok' ? 'ok' : health === 'needs_attention' ? 'attention' : health === 'disabled' ? 'off' : 'failed';

/** A chip's props for an integration: its state, the words it's named by, hollow before its first sync, pulsing while
 *  one runs. A disabled one is never "not synced yet": it's off. */
export function healthChip({ health, synced, syncing }: { health: Health; synced: boolean; syncing: boolean }) {
  const unsynced = !synced && health !== 'disabled';
  return {
    status: healthStatus(health),
    label: syncing ? 'Syncing…' : unsynced ? 'Not synced yet' : HEALTH_LABELS[health],
    hollow: unsynced,
    pulsing: syncing,
  };
}
