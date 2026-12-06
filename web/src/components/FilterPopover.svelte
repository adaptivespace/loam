<script lang="ts">
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { filter, UNTAGGED } from '../lib/filter.svelte';
  import { bind } from '../lib/keys';
  import { tagStore } from '../lib/tagstore.svelte';

  // The quick filter: All · pinned tags · Untagged (OR), and a box for words and #tags (AND).
  let { counts }: { counts: { shown: number; hidden: number } } = $props();
  let el: HTMLElement | undefined = $state();
  let input: HTMLInputElement | undefined = $state();
  const chips = $derived([...tagStore.pinned.map((t) => ({ key: t.key, label: `#${t.display}`, badge: t.badge })), { key: UNTAGGED, label: 'Untagged', badge: null }]);
  /** Closes it; when the keyboard was in it (Escape, Enter), the focus goes back to the Filter button that opened it. */
  function close() {
    const had = !!el?.contains(document.activeElement);
    board.filterOpen = false;
    if (had) document.querySelector<HTMLElement>('button.round[data-filter-toggle]')?.focus();
  }

  onMount(() => {
    void tagStore.load().catch(() => {});
    input?.focus();
    return bind({ escape: close, filterFocus: () => input?.focus() }, { priority: 3 });
  });

  function keys(e: KeyboardEvent) {
    if (e.key === 'Escape' || e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }
</script>

<svelte:window onpointerdown={(e) => !el?.contains(e.target as Node) && !(e.target as Element).closest('[data-filter-toggle]') && close()} />

<div class="pop" role="dialog" aria-label="Filter" bind:this={el}>
  {#if filter.active}
    <div class="status">
      <span>Filtered · {counts.shown} shown · {counts.hidden} hidden</span>
      <button class="clear" onclick={() => filter.clear()}>× Clear</button>
    </div>
  {/if}
  <div class="chips" role="group" aria-label="Show">
    <button class="chip" class:on={!filter.chips.length} aria-pressed={!filter.chips.length} onclick={() => filter.showAll()}>All <kbd>0</kbd></button>
    {#each chips as c, i (c.key)}
      <button class="chip" class:on={filter.chips.includes(c.key)} aria-pressed={filter.chips.includes(c.key)} data-badge={c.badge}
        onclick={() => filter.toggle(c.key)}>{c.label}{#if i < 9}<kbd>{i + 1}</kbd>{/if}</button>
    {/each}
  </div>
  <input bind:this={input} value={filter.text} oninput={(e) => filter.setText(e.currentTarget.value)} onkeydown={keys}
    placeholder="Words, #tags or @agent, all must match" aria-label="Filter box" />
</div>

<style>
  .pop {
    width: 300px; padding: var(--s3); background: var(--raised); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--shadow);
    display: flex; flex-direction: column; gap: var(--s3); animation: appear 120ms var(--ease);
  }
  @keyframes appear { from { opacity: 0; translate: 0 4px; } }
  .status { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); padding: var(--s1) var(--s2); border-radius: var(--radius); background: var(--accent-soft); color: var(--accent); font-size: var(--fs-sm); font-weight: 600; }
  .clear { border: 0; background: none; color: inherit; font-weight: 600; padding: 2px 4px; border-radius: 4px; }
  .clear:hover { background: var(--hover); }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 var(--s2) 0 var(--s3); border: 1px solid var(--line-strong); border-radius: 14px; background: var(--surface); color: var(--ink-2); font-size: var(--fs-sm); }
  .chip[data-badge]::before { content: ''; width: 7px; height: 7px; margin-left: -4px; border-radius: 50%; background: var(--b); }
  .chip:hover { border-color: var(--accent); color: var(--ink); }
  .chip.on { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); font-weight: 600; }
  .chip.on[data-badge]::before { background: var(--accent-ink); }
  .chip kbd { padding: 0 4px; min-width: 0; border-bottom-width: 1px; background: transparent; color: inherit; border-color: currentColor; opacity: 0.6; }
  input { height: 34px; padding: 0 var(--s3); border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); outline: none; }
  input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
</style>
