<script lang="ts">
  // What the Settings entry carries, wherever it is (the left bar, a phone's top right), in the status chip's colours
  // (docs/UI.md rules 4, 23): the global stop, in --danger, while it's on. What waits for you, the held messages and
  // GitHub writes and the sources that need a look among it, is counted on the Inbox.
  import { gateway } from '../lib/gateway.svelte';

  let { compact = false }: { compact?: boolean } = $props();
</script>

{#if gateway.stopped}
  <span class="badges" class:compact>
    <span class="badge stopped" title="All outgoing agent messages and GitHub actions are stopped" aria-label="Outgoing agent messages and GitHub actions stopped">{compact ? '!' : 'Stopped'}</span>
  </span>
{/if}

<style>
  .badges { display: inline-flex; gap: var(--s1); }
  .badge { min-width: 18px; height: 18px; padding: 0 5px; display: grid; place-items: center; border-radius: 9px; background: var(--danger); color: #fff; font-size: var(--fs-xs); font-weight: 700; }
  .compact .badge { min-width: 14px; height: 14px; padding: 0 3px; font-size: 9px; }
</style>
