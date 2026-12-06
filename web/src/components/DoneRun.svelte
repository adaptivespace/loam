<script lang="ts">
  // Two or more done agent tasks next to each other in the Day column, as one row at their place in the day
  // (lib/agentdone): how many, their time span, their comments and the agents. Pressing it opens them as one-line rows
  // under a thin rule; pressing again folds them. Folded by default; this browser remembers the choice per day.
  import type { Snippet } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { doneRuns, runSummary } from '../lib/agentdone.svelte';
  import type { Row } from '../lib/tree';
  import Icon from './Icon.svelte';

  let { date, trees, tree }: { date: string; trees: Row[][]; tree: Snippet<[Row[]]> } = $props();
  const goals = $derived(trees.map((t) => t[0].goal));
  const ids = $derived(goals.map((g) => g.id));
  const sum = $derived(runSummary(goals));
  // staff-engineer: the keyboard walks every goal of the column (Board), folded or not, and a jump flashes one, so a
  // run holding the selection or the flash shows open while it does, without remembering it; the selection is never
  // out of sight, as the filter never hides a match (lib/tree).
  const holds = $derived([board.selected, board.flash, ...board.multi].some((id) => id && ids.includes(id)));
  const open = $derived(doneRuns.isOpen(date, ids) || holds);
  const runId = $props.id();

  function toggle() {
    doneRuns.set(date, ids, !open);
    if (open && holds) { // folding the selection away: it goes, or the run would stay open for it
      if (board.selected && ids.includes(board.selected)) board.selected = null;
      if (board.flash && ids.includes(board.flash)) board.flash = null;
      board.multi = board.multi.filter((id) => !ids.includes(id));
    }
  }
</script>

<!-- In the column's listbox, as the capture input is: aria-controls ties it to the rows it shows. -->
<button class="fold" aria-expanded={open} aria-controls={open ? runId : undefined} onclick={toggle}>
  <span class="tick" aria-hidden="true"><svg viewBox="0 0 16 16"><path d="M4.5 8.3l2.2 2.2 4.8-5" /></svg></span>
  <span class="what">{sum.count} done by agents</span>
  {#if sum.span}<span class="time">{sum.span}</span>{/if}
  {#if sum.comments}<span class="comments" title="{sum.comments} comment{sum.comments === 1 ? '' : 's'}"><Icon name="comment" size={13} />{sum.comments}</span>{/if}
  <span class="spacer"></span>
  <span class="agents" title={sum.agents.join(' · ')}>{sum.agents.join(' · ')}</span>
  <span class="chevron" class:open aria-hidden="true"><Icon name="caret" size={14} /></span>
</button>
{#if open}
  <div class="run" id={runId} role="group" aria-label="{sum.count} done by agents">
    {#each trees as t (t[0].goal.id)}{@render tree(t)}{/each}
  </div>
{/if}

<style>
  /* Level with a goal row: the tick where its circle is (GoalRow's caret gap, then the circle). */
  .fold {
    flex: none; display: flex; align-items: center; gap: var(--s2); width: 100%; min-height: 44px; min-width: 0;
    padding: 0 var(--s2) 0 calc(var(--s2) + 16px); border: 0; border-radius: var(--radius); background: none;
    font: inherit; color: var(--ink-2); text-align: left; cursor: pointer;
  }
  .fold:hover { background: var(--hover); }
  .tick { flex: none; width: 16px; height: 16px; border-radius: 50%; background: var(--ink-3); opacity: 0.7; display: grid; place-items: center; }
  .tick svg { width: 12px; height: 12px; }
  .tick path { fill: none; stroke: var(--surface); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
  .what { flex: none; white-space: nowrap; color: var(--ink); }
  .time { flex: none; font: var(--fs-xs) var(--mono); color: var(--ink-3); white-space: nowrap; }
  .comments { flex: none; display: inline-flex; align-items: center; gap: 2px; font-size: var(--fs-xs); color: var(--ink-3); }
  .spacer { flex: 1; }
  .agents { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-xs); color: var(--ink-3); }
  .chevron { flex: none; display: grid; place-items: center; color: var(--ink-3); transition: transform 150ms var(--ease); }
  .chevron.open { transform: rotate(90deg); }
  @media (prefers-reduced-motion: reduce) { .chevron { transition: none; } }
  /* Under the fold, indented on a thin rule from the tick. */
  .run { display: flex; flex-direction: column; gap: 1px; margin: 0 0 var(--s1) calc(var(--s2) + 23px); border-left: 1px solid var(--line-strong); }
</style>
