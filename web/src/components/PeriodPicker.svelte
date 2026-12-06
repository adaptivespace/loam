<script lang="ts">
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { periodLabel } from '../lib/format';
  import { bind } from '../lib/keys';
  import { addDays, periodStart, shift, type Horizon } from '../lib/periods';

  let { horizon, value, onPick, onClose }: { horizon: Horizon; value: string; onPick: (start: string) => void; onClose: () => void } = $props();

  // Grid geometry per horizon: how many columns, and how a page of cells is anchored.
  const COLS: Partial<Record<Horizon, number>> = { day: 7, week: 1, month: 3, quarter: 4, year: 4 };
  const cols = $derived(COLS[horizon]!);
  // svelte-ignore state_referenced_locally
  let cursor = $state(value);

  function page(c: string): string[] {
    if (horizon === 'day' || horizon === 'week') {
      const first = periodStart('week', periodStart('month', c)!)!;
      const days = Array.from({ length: 42 }, (_, i) => addDays(first, i));
      return horizon === 'day' ? days : days.filter((_, i) => i % 7 === 0);
    }
    const anchor = { month: periodStart('year', c)!, quarter: shift('year', periodStart('year', c)!, -1),
      year: `${Number(c.slice(0, 4)) - (Number(c.slice(0, 4)) % 10)}-01-01` }[horizon as 'month']!; // a page of 12 years from a round decade
    return Array.from({ length: 12 }, (_, i) => shift(horizon, anchor, i));
  }

  const cells = $derived(page(cursor));
  const month = $derived(cursor.slice(0, 7));
  const title = $derived(
    horizon === 'day' || horizon === 'week' ? periodLabel('month', periodStart('month', cursor))
    : horizon === 'month' ? cursor.slice(0, 4)
    : `${periodLabel(horizon === 'quarter' ? 'year' : horizon, cells[0])}–${periodLabel(horizon === 'quarter' ? 'year' : horizon, cells.at(-1)!)}`,
  );
  const now = $derived(board.current(horizon));
  const pageBy = (n: number) => (cursor = horizon === 'day' || horizon === 'week' ? shift('month', periodStart('month', cursor)!, n) : shift(horizon, cursor, 12 * n));
  const step = (n: number) => (cursor = shift(horizon, cursor, n));
  const cellLabel = (c: string) => (horizon === 'day' ? String(Number(c.slice(8))) : horizon === 'month' ? periodLabel('month', c).slice(0, 3) : horizon === 'quarter' ? periodLabel('quarter', c) : periodLabel(horizon, c));

  onMount(() =>
    bind({
      colPrev: () => step(-1), colNext: () => step(1),
      selPrev: () => step(-cols), selNext: () => step(cols),
      periodPrev: () => pageBy(-1), periodNext: () => pageBy(1),
      rename: () => onPick(cursor), escape: () => onClose(), today: () => (cursor = now!),
    }, { exclusive: true }),
  );
</script>

<svelte:window onpointerdown={(e) => !(e.target as Element).closest('.picker, .period') && onClose()} />

<div class="picker" role="dialog" aria-label="Pick a period">
  <div class="head">
    <button aria-label="Previous" onclick={() => pageBy(-1)}>‹</button>
    <span>{title}</span>
    <button aria-label="Next" onclick={() => pageBy(1)}>›</button>
  </div>
  {#if horizon === 'day'}
    <div class="grid" style:--cols={7}>{#each ['M', 'T', 'W', 'T', 'F', 'S', 'S'] as d}<span class="dow">{d}</span>{/each}</div>
  {/if}
  <div class="grid" style:--cols={cols} role="grid">
    {#each cells as c (c)}
      <button
        class="cell"
        class:out={horizon === 'day' && c.slice(0, 7) !== month}
        class:now={c === now}
        class:value={c === value}
        class:cursor={c === cursor}
        onclick={() => onPick(c)}
      >{cellLabel(c)}</button>
    {/each}
  </div>
  <p class="keys">Arrows move · <kbd>Enter</kbd> picks · <kbd>,</kbd> <kbd>.</kbd> page</p>
</div>

<style>
  .picker { position: absolute; z-index: 30; top: calc(100% - 4px); left: var(--s2); width: 260px; padding: var(--s3); background: var(--raised); border: 1px solid var(--line); border-radius: 10px; box-shadow: var(--shadow); }
  .head { display: flex; align-items: center; justify-content: space-between; margin-bottom: var(--s2); font-weight: 600; }
  .head button { border: 0; background: none; width: 28px; height: 28px; border-radius: 4px; font-size: 18px; color: var(--ink-2); }
  .head button:hover { background: var(--hover); }
  .grid { display: grid; grid-template-columns: repeat(var(--cols), 1fr); gap: 2px; }
  .dow { text-align: center; font-size: var(--fs-xs); color: var(--ink-3); padding: 2px 0 4px; }
  .cell { height: 30px; border: 0; background: none; border-radius: 5px; font-size: var(--fs-sm); white-space: nowrap; }
  .cell:hover { background: var(--hover); }
  .cell.out { color: var(--ink-3); }
  .cell.now { color: var(--accent); font-weight: 700; }
  .cell.value { background: var(--accent-soft); }
  .cell.cursor { box-shadow: inset 0 0 0 1.5px var(--accent); }
  .keys { margin: var(--s3) 0 0; font-size: var(--fs-xs); color: var(--ink-3); display: flex; gap: 3px; align-items: center; flex-wrap: wrap; }
  .keys kbd { padding: 2px 4px; min-width: 0; }
</style>
