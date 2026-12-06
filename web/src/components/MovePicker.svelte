<script lang="ts">
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { HORIZON_NAMES, periodLabel } from '../lib/format';
  import { bind } from '../lib/keys';
  import { periodStart, shift, type Horizon } from '../lib/periods';
  import { moveTo, planAgain } from '../lib/actions';
  import { store } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';

  /** mode 'move': reschedule the goal (m). mode 'plan': plan it again, a fresh copy with its steps, in the period. */
  let { id, mode = 'move' }: { id: string; mode?: 'move' | 'plan' } = $props();
  // svelte-ignore state_referenced_locally
  const goal = store.goals[id];
  const CHOICES: [string, Horizon][] = [['d', 'day'], ['w', 'week'], ['m', 'month'], ['q', 'quarter'], ['y', 'year']];
  const anchorDate = goal?.period_start ?? board.today();
  // svelte-ignore state_referenced_locally
  let horizon = $state<Horizon>(goal?.horizon === 'life' ? 'year' : goal?.horizon ?? 'day');
  // svelte-ignore state_referenced_locally
  let period = $state(mode === 'plan' && goal?.horizon && goal.horizon !== 'life' ? shift(goal.horizon, periodStart(goal.horizon, anchorDate)!, 1) : periodStart(horizon, anchorDate)!);
  const many = $derived(mode === 'move' && board.targets().length > 1 && board.targets().includes(id));

  function pick(h: Horizon) {
    horizon = h;
    period = periodStart(h, anchorDate)!;
  }

  const close = () => (mode === 'plan' ? (board.planning = null) : (board.moving = null));

  async function commit() {
    if (mode === 'plan') {
      const [goalId, h, p] = [id, horizon, period]; // props are live: capture before closing
      close();
      return void planAgain(goalId, h, p);
    }
    const ids = board.targets().includes(id) ? board.targets() : [id]; // props are live: capture before closing
    board.moving = null;
    board.multi = [];
    for (const goalId of ids) {
      const g = store.goals[goalId];
      if (!g || (g.horizon === horizon && g.period_start === period)) continue;
      // A checklist item given a slot keeps its parent: it becomes a subgoal in its own horizon.
      await moveTo(goalId, horizon, period, {}, {}, null, ids.length > 1);
    }
    if (ids.length > 1) toast(`Moved ${ids.length} goals to ${periodLabel(horizon, period)}`);
  }

  onMount(() => {
    const onLetter = (e: KeyboardEvent) => {
      const hit = CHOICES.find(([k]) => k === e.key.toLowerCase());
      if (hit && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); e.stopImmediatePropagation(); pick(hit[1]); }
    };
    window.addEventListener('keydown', onLetter, true);
    const unbind = bind({
      colPrev: () => (period = shift(horizon, period, -1)), colNext: () => (period = shift(horizon, period, 1)),
      periodPrev: () => (period = shift(horizon, period, -1)), periodNext: () => (period = shift(horizon, period, 1)),
      rename: () => commit(), escape: close,
    }, { exclusive: true });
    return () => { unbind(); window.removeEventListener('keydown', onLetter, true); };
  });
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && close()}>
  <div class="dialog" role="dialog" aria-modal="true" aria-label={mode === 'plan' ? 'Plan goal again' : 'Move goal'}>
    {#if mode === 'plan'}
      <p class="what">Plan <strong>{goal?.title}</strong> again for</p>
    {:else}
      <p class="what">Move <strong>{many ? `${board.targets().length} goals` : goal?.title}</strong> to</p>
    {/if}
    <div class="seg" role="radiogroup">
      {#each CHOICES as [k, h]}
        <button role="radio" aria-checked={horizon === h} class:on={horizon === h} onclick={() => pick(h)}>
          {HORIZON_NAMES[h]} <kbd>{k}</kbd>
        </button>
      {/each}
    </div>
    <div class="period">
      <button aria-label="Earlier" onclick={() => (period = shift(horizon, period, -1))}>‹</button>
      <span>{periodLabel(horizon, period)}</span>
      <button aria-label="Later" onclick={() => (period = shift(horizon, period, 1))}>›</button>
    </div>
    {#if mode === 'plan'}
      <p class="hint">A fresh copy with every step unticked. Editing it changes no other copy.</p>
    {/if}
    <div class="actions">
      <span class="muted"><kbd>←</kbd> <kbd>→</kbd> period · <kbd>Enter</kbd> {mode === 'plan' ? 'plan' : 'move'}</span>
      <button class="btn primary" onclick={commit}>{mode === 'plan' ? 'Plan again' : 'Move'}</button>
    </div>
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 50; background: var(--scrim); display: grid; place-items: start center; padding: 18vh var(--s4) 0; }
  .dialog { width: min(100%, 440px); background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); padding: var(--s5); }
  .what { margin: 0 0 var(--s4); color: var(--ink-2); overflow-wrap: anywhere; }
  .what strong { color: var(--ink); font-weight: 600; }
  .seg { display: grid; grid-template-columns: repeat(5, 1fr); gap: 2px; padding: 2px; background: var(--hover); border-radius: 8px; }
  .seg button { border: 0; background: none; height: 34px; border-radius: 6px; font-size: var(--fs-sm); color: var(--ink-2); display: flex; align-items: center; justify-content: center; gap: 6px; }
  .seg button.on { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.12); }
  .seg kbd { padding: 1px 4px; min-width: 0; border-bottom-width: 1px; }
  @media (max-width: 480px) { .seg kbd { display: none; } }
  .period { display: flex; align-items: center; justify-content: center; gap: var(--s4); margin: var(--s5) 0; font-size: var(--fs-xl); font-weight: 600; letter-spacing: -0.015em; }
  .period button { border: 0; background: none; width: 36px; height: 36px; border-radius: 6px; font-size: 22px; color: var(--ink-2); }
  .period button:hover { background: var(--hover); }
  .hint { margin: calc(-1 * var(--s3)) 0 var(--s4); text-align: center; font-size: var(--fs-sm); color: var(--ink-3); }
  .actions { display: flex; justify-content: space-between; align-items: center; font-size: var(--fs-xs); }
</style>
