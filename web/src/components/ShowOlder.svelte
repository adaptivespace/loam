<script lang="ts" generics="T extends { id: number | string }">
  // Show older under a log list (lib/logpage): the next page below, offered only while there is more.
  import { HttpError } from '../lib/api';
  import type { LogPage } from '../lib/logpage.svelte';
  import { toast } from '../lib/toasts.svelte';

  let { list }: { list: LogPage<T> } = $props();
  const older = () => list.older().catch((err) => toast(err instanceof HttpError ? err.message : 'Couldn’t load older entries', { tone: 'error' }));
</script>

{#if list.more}
  <button class="btn older" onclick={older} disabled={list.busy}>{list.busy ? 'Loading…' : 'Show older'}</button>
{/if}

<style>
  .older { width: fit-content; margin-top: var(--s3); }
</style>
