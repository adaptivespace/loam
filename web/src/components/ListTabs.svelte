<script lang="ts">
  // A list's tabs, over the list beside the article: the Reader's Inbox, the Highlights page's Documents, Review,
  // Favorites and Sources. A tab never wraps. Buttons that say which is on (aria-pressed); each may carry a count, and `said` what the count is to a
  // screen reader ("3 left today").
  export type ListTab = { id: string; label: string; on: boolean; n?: number | null; said?: string };
  let { label, tabs, onpick }: { label: string; tabs: ListTab[]; onpick: (id: string) => void } = $props();
</script>

<div class="tabs" role="group" aria-label={label}>
  {#each tabs as t (t.id)}
    <button aria-pressed={t.on} class:on={t.on} onclick={() => onpick(t.id)}>
      {t.label}{#if t.n}<span class="n">{#if t.said}<span class="sr">, </span>{/if}{t.n}{#if t.said}<span class="sr"> {t.said}</span>{/if}</span>{/if}
    </button>
  {/each}
</div>

<style>
  .tabs { display: flex; gap: 2px; }
  /* 6 px a side, so Highlights' four fit the 320 px list's 288 px inside its padding (docs/UI.md rule 8). */
  .tabs button { height: 28px; padding: 0 6px; border: 0; border-radius: var(--radius); background: none; color: var(--ink-2); font-size: var(--fs-sm); white-space: nowrap; }
  .tabs button:hover { background: var(--hover); }
  /* One signal per state: the active tab is bold ink over an ink rule, square at the foot so the rule runs straight. */
  .tabs button.on { border-radius: var(--radius) var(--radius) 0 0; color: var(--ink); font-weight: 600; box-shadow: inset 0 -2px 0 var(--ink); }
  .n { margin-left: 5px; color: var(--ink-3); font-weight: 400; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
