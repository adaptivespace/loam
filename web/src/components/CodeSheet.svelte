<script lang="ts">
  // A new set of recovery codes, the one time loam shows them (ADR 0052): at setup, and in Settings → Sign-in and devices. Copy
  // and Download give the same text (lib/recovery.ts).
  import { codesText, saveCodes } from '../lib/recovery';
  import { toast } from '../lib/toasts.svelte';

  let { codes }: { codes: string[] } = $props();

  async function copy() {
    try {
      await navigator.clipboard.writeText(codesText(codes, location.host));
      toast('Recovery codes copied');
    } catch {
      toast('Couldn’t copy them: download them instead', { tone: 'error' });
    }
  }
</script>

<ol class="codes" aria-label="Recovery codes">
  {#each codes as code (code)}<li><code>{code}</code></li>{/each}
</ol>
<div class="actions">
  <button type="button" class="btn" onclick={copy}>Copy</button>
  <button type="button" class="btn" onclick={() => saveCodes(codes, location.host)}>Download</button>
</div>

<style>
  .codes { margin: 0; padding: var(--s3) var(--s4); list-style: none; display: grid; grid-template-columns: repeat(2, auto); justify-content: space-between; gap: var(--s2) var(--s4); background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
  code { font: var(--fs-sm) var(--mono); color: var(--ink); user-select: all; }
  .actions { display: flex; gap: var(--s2); }
  .actions .btn { flex: 1; justify-content: center; }
</style>
