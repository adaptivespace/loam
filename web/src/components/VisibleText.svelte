<script lang="ts">
  // A skill's text as it is, with its control and format characters as escapes you can see (lib/skills visible).
  import { visible } from '../lib/skills';

  let { text }: { text: string } = $props();
</script>

{#each visible(text) as p, i (i)}{#if p.escape}<span class="esc" title="An invisible character">{p.text}</span>{:else}{p.text}{/if}{/each}

<style>
  .esc { padding: 0 2px; border-radius: 3px; background: var(--warn-soft); color: var(--warn); font-weight: 600; }
</style>
