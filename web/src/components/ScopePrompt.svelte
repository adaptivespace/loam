<script lang="ts">
  import { onMount } from 'svelte';
  import type { ScopeAsk } from '../lib/board.svelte';
  import { bind } from '../lib/keys';

  // "This one / This and following" for a change to a repeating goal: 1 or Enter, 2, Esc cancels.
  let { ask }: { ask: ScopeAsk } = $props();
  let el: HTMLElement | undefined = $state();
  let pos = $state({ left: -9999, top: -9999 }); // measured before it becomes visible
  // svelte-ignore state_referenced_locally
  const [one, all] = ask.kind === 'delete' ? ['Skip this one', 'End series here'] : ['This one', 'This and following'];

  onMount(() => {
    const w = el!.offsetWidth, h = el!.offsetHeight;
    pos = { left: Math.min(Math.max(8, ask.x), innerWidth - w - 8), top: ask.y + h > innerHeight - 8 ? Math.max(8, ask.y - h - 40) : ask.y };
    el!.querySelector<HTMLElement>('button')?.focus();
    return bind({
      filterChip: (e) => (e.key === '1' ? ask.answer('this') : e.key === '2' ? ask.answer('following') : false),
      rename: () => ask.answer('this'),
      escape: () => ask.answer(null),
    }, { exclusive: true, priority: 4 });
  });
</script>

<svelte:window onpointerdown={(e) => !el?.contains(e.target as Node) && ask.answer(null)} />

<div class="prompt" role="dialog" aria-label={ask.kind === 'delete' ? 'Skip or end the series' : 'Change which occurrences'} bind:this={el}
  style:left="{pos.left}px" style:top="{pos.top}px">
  <p>{ask.kind === 'delete' ? 'This goal repeats.' : 'This goal repeats. Change'}</p>
  <button class="choice" onclick={() => ask.answer('this')}><span>{one}</span><kbd>1</kbd></button>
  <button class="choice" onclick={() => ask.answer('following')}><span>{all}</span><kbd>2</kbd></button>
</div>

<style>
  .prompt {
    position: fixed; z-index: 80; width: 240px; padding: var(--s2);
    background: var(--raised); border: 1px solid var(--line); border-radius: 10px; box-shadow: var(--shadow);
    animation: appear 120ms var(--ease);
  }
  @keyframes appear { from { opacity: 0; translate: 0 -4px; } }
  p { margin: var(--s1) var(--s2) var(--s2); font-size: var(--fs-sm); color: var(--ink-2); }
  .choice { width: 100%; height: 32px; display: flex; align-items: center; justify-content: space-between; padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: var(--ink); text-align: left; }
  .choice:hover, .choice:focus-visible { background: var(--accent-soft); outline: none; }
  .choice:first-of-type { font-weight: 600; }
  kbd { padding: 1px 5px; border-bottom-width: 1px; }
</style>
