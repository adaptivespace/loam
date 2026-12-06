<script lang="ts" module>
  import type { IconName } from './Icon.svelte';
  /** `href`: a link elsewhere (Highlights' Connect Kindle), not a form here: no open state. */
  export type AddChoice = { id: string; label: string; icon: IconName; href?: string };
</script>

<script lang="ts">
  // A Sources tab's add buttons (and Highlights'): one per kind of source, the same shape, side by side. The
  // one whose form is open says so (aria-expanded); picking it again closes it.
  import Icon from './Icon.svelte';

  let { choices, open = null, onpick, controls }: { choices: AddChoice[]; open?: string | null; onpick?: (id: string | null) => void; controls?: string } = $props();
</script>

<div class="add" role="group" aria-label="Add a source">
  {#each choices as c (c.id)}
    {#if c.href}
      <a class="choice" href={c.href}><Icon name={c.icon} size={18} />{c.label}</a>
    {:else}
      <button class="choice" class:on={open === c.id} aria-expanded={open === c.id} aria-controls={open === c.id ? controls : undefined}
        onclick={() => onpick?.(open === c.id ? null : c.id)}>
        <Icon name={c.icon} size={18} />{c.label}
      </button>
    {/if}
  {/each}
</div>

<style>
  .add { display: grid; grid-template-columns: repeat(auto-fit, minmax(92px, 1fr)); gap: var(--s2); }
  a.choice { text-decoration: none; }
  .choice { display: flex; flex-direction: column; align-items: center; gap: 6px; min-height: 64px; padding: var(--s3) var(--s2); border: 1px solid var(--line-strong);
    border-radius: var(--radius); background: var(--raised); color: var(--ink); font-size: var(--fs-sm); font-weight: 500; line-height: 1.2; text-align: center; }
  .choice :global(svg) { color: var(--accent); }
  .choice:hover { background: var(--hover); }
  .choice.on { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent) inset; background: var(--accent-soft); }
</style>
