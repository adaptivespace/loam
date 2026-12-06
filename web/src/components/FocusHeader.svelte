<script lang="ts">
  // Calendar's controls, atop its list (docs/UI.md, Calendar): ‹ Today › and the Day | Week switch. The page's title and
  // its meta line are ListPane's (calendarMeta); no bar runs above the page (rule 7). Today always sits between the arrows
  // (the owner's mockup), quiet on today and in the accent away from it.
  import { tick } from 'svelte';
  import { board, showFocus, type Focus } from '../lib/board.svelte';

  let { horizon }: { horizon: 'day' | 'week' } = $props();
  // Both focus modes start at the Day column's day: Day focus shows it, Week focus the seven days from it.
  const start = $derived(board.periods.day!);
  const today = $derived(board.today());

  /** Flip Day ↔ Week. Each view has its own controls, so the pressed button goes with the old one: give the keyboard
   *  focus to the switch's pressed segment in the new one, where it was pressed. The list's open state is board's
   *  (calendarOpen), so a list peeking below the fold stays open across the flip. */
  async function flip(f: Focus, e: MouseEvent) {
    const had = document.activeElement === e.currentTarget;
    showFocus(f);
    await tick();
    if (!had) return;
    // The new switch, if it shows (the list open, or wide); else the strip it's folded into.
    const pressed = document.querySelector<HTMLElement>('[data-focus-switch] [aria-pressed="true"]');
    if (pressed?.checkVisibility()) pressed.focus();
    else document.querySelector<HTMLElement>('.frame .strip')?.focus();
  }
</script>

<div class="navrow">
  <span class="navs">
    <button class="arrow" aria-label="Previous" title="Previous (,)" onclick={() => board.pageFocus(-1)}>‹</button>
    <button class="today" class:away={start !== today} aria-current={start === today ? 'date' : undefined} title="Today (t)" onclick={() => board.toNow()}>Today</button>
    <button class="arrow" aria-label="Next" title="Next (.)" onclick={() => board.pageFocus(1)}>›</button>
  </span>
  <!-- staff-engineer: a two-option segmented control rather than one button whose label flips. Both modes stay
       in view, so the label can't be misread as the action instead of the state, and on a phone the other mode is one
       tap on a target of its own. aria-pressed says which is on. -->
  <div class="mode" role="group" aria-label="Focus" data-focus-switch>
    <button aria-pressed={horizon === 'day'} title="Day" onclick={(e) => flip('day', e)}>Day</button>
    <button aria-pressed={horizon === 'week'} title="Week" onclick={(e) => flip('week', e)}>Week</button>
  </div>
</div>

<style>
  .navrow { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); margin-bottom: var(--s3); }
  .navs { margin-right: auto; display: flex; align-items: center; gap: 2px; }
  .arrow { width: 28px; height: 30px; border: 0; background: none; border-radius: 5px; color: var(--ink-3); font-size: 20px; }
  .arrow:hover { background: var(--hover); color: var(--ink); }
  .today { height: 30px; padding: 0 var(--s2); border: 0; border-radius: 5px; background: none; color: var(--ink); font-size: var(--fs-md); }
  .today:hover { background: var(--hover); }
  .today.away { color: var(--accent); font-weight: 600; }
  .mode { display: flex; padding: 2px; border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); }
  .mode button { height: 26px; padding: 0 var(--s3); border: 0; border-radius: calc(var(--radius) - 2px); background: none; color: var(--ink-3); font-size: var(--fs-sm); font-weight: 500; }
  .mode button:hover { color: var(--ink); }
  .mode button[aria-pressed='true'] { background: var(--hover); color: var(--ink); font-weight: 600; }
  @media (max-width: 760px) {
    .mode button { height: 32px; }
  }
</style>
