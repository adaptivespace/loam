<script lang="ts">
  import { board } from '../lib/board.svelte';
  import { recurSummary, FREQS_FOR } from '../lib/recur';
  import { store, type Freq, type Goal } from '../lib/store.svelte';

  // Repeat: Never | Daily | Weekdays | Weekly | Monthly | Yearly, only what the horizon allows. A rule
  // change applies from this occurrence onward and never asks. Weekly on chosen days (set in Settings →
  // Daily briefing) shows them, and keeps them when only its end changes; picking another rule drops them.
  let { goal }: { goal: Goal } = $props();
  const NAMES: Record<Freq, string> = { daily: 'Daily', weekdays: 'Weekdays', weekly: 'Weekly', monthly: 'Monthly', yearly: 'Yearly' };
  const freqs = $derived(goal.horizon ? FREQS_FOR[goal.horizon] : []);
  const current = $derived(goal.recur?.freq ?? null);
  const until = $derived(goal.recur?.until ?? null);
  const hasKids = $derived(store.childrenOf(goal.id, board.today()).length > 0);
  let el: HTMLElement | undefined = $state();

  $effect(() => {
    if (board.detailsFocus === 'repeat' && el) {
      el.querySelector<HTMLElement>('[aria-checked=true]')?.focus();
      board.detailsFocus = null;
    }
  });

  /** "Ends on" starts at the end of this year, or of the occurrence's year when that's later. */
  const defaultEnd = () => `${(goal.occurrence_date ?? board.today()) > board.today() ? goal.occurrence_date!.slice(0, 4) : board.today().slice(0, 4)}-12-31`;

  function set(freq: Freq | null, end: string | null = until) {
    if (freq === null && !goal.recurring) return;
    const id = goal.id;
    // A goal made recurring is now its first occurrence: the details and the selection follow it.
    const days = freq === current ? (goal.recur?.days ?? null) : null;
    void store.setRecur(id, freq ? { freq, until: end, days } : null, (next) => {
      if (board.details === id) board.details = next;
      if (board.selected === id) board.selected = next;
    });
  }
</script>

{#if goal.horizon && goal.horizon !== 'life'}
  <section class="repeat" aria-label="Repeat" bind:this={el}>
    <div class="line">
      <span class="label">Repeat</span>
      <div class="seg" role="radiogroup" aria-label="Repeat">
        <button role="radio" aria-checked={!current} class:on={!current} disabled={hasKids && !current}
          title={goal.recurring ? 'Stop repeating after this one' : 'Doesn’t repeat'} onclick={() => set(null)}>Never</button>
        {#each freqs as f}
          <button role="radio" aria-checked={current === f} class:on={current === f} disabled={hasKids}
            title={hasKids ? 'A goal with subgoals can’t repeat' : f === 'weekdays' ? 'Every weekday (Mon–Fri)' : undefined} onclick={() => current !== f && set(f)}>{NAMES[f]}</button>
        {/each}
      </div>
    </div>
    {#if current}
      <div class="line">
        <span class="label">Ends</span>
        <label class="radio"><input type="radio" name="ends" checked={!until} onchange={() => set(current, null)} /> Never</label>
        <label class="radio"><input type="radio" name="ends" checked={!!until} onchange={() => set(current, defaultEnd())} /> On</label>
        <input type="date" class="date" value={until ?? ''} min={goal.occurrence_date ?? undefined} disabled={!until} aria-label="Last date"
          onchange={(e) => e.currentTarget.value && set(current, e.currentTarget.value)} />
      </div>
      <p class="summary">{recurSummary(goal.horizon, current, goal.recur?.anchor ?? goal.occurrence_date ?? goal.period_start!, until, goal.recur?.days ?? null)}</p>
      <label class="skipped"><input type="checkbox" bind:checked={store.showSkipped} /> Show skipped occurrences</label>
    {:else if hasKids}
      <p class="summary">A goal with subgoals can’t repeat.</p>
    {/if}
  </section>
{/if}

<style>
  .repeat { display: flex; flex-direction: column; gap: var(--s2); }
  .line { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .label { width: 52px; }
  .seg { display: inline-flex; flex-wrap: wrap; gap: 2px; padding: 2px; background: var(--hover); border-radius: 8px; }
  .seg button { border: 0; background: none; height: 28px; padding: 0 var(--s3); border-radius: 6px; font-size: var(--fs-sm); color: var(--ink-2); }
  .seg button.on { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.12); }
  .seg button:disabled { opacity: 0.45; cursor: not-allowed; }
  .radio { display: inline-flex; align-items: center; gap: 4px; font-size: var(--fs-sm); color: var(--ink-2); }
  .date { height: 28px; border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); padding: 0 var(--s2); font-size: var(--fs-sm); color: var(--ink); }
  .date:disabled { opacity: 0.5; }
  .summary { margin: 0 0 0 calc(52px + var(--s3)); font-size: var(--fs-sm); color: var(--ink-2); }
  .skipped { margin-left: calc(52px + var(--s3)); display: inline-flex; gap: 6px; align-items: center; font-size: var(--fs-xs); color: var(--ink-3); }
</style>
