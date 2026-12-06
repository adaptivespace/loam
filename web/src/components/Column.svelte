<script lang="ts">
  import { untrack } from 'svelte';
  import { cubicOut } from 'svelte/easing';
  import { fly } from 'svelte/transition';
  import { agentDone, foldRuns } from '../lib/agentdone.svelte';
  import { board, showFocus } from '../lib/board.svelte';
  import { dropZone } from '../lib/dnd';
  import { filter, filterLabel } from '../lib/filter.svelte';
  import { columnTitle, HORIZON_NAMES, periodLabel } from '../lib/format';
  import { HORIZONS, shift, type Horizon } from '../lib/periods';
  import { store } from '../lib/store.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { matcher, scheduleShown, trees, viewOf } from '../lib/view.svelte';
  import type { Row } from '../lib/tree';
  import { events } from '../lib/events.svelte';
  import CalendarLegend from './CalendarLegend.svelte';
  import Capture from './Capture.svelte';
  import DoneRun from './DoneRun.svelte';
  import GoalRow from './GoalRow.svelte';
  import Icon from './Icon.svelte';
  import PeriodPicker from './PeriodPicker.svelte';
  import Schedule from './Schedule.svelte';

  let { horizon }: { horizon: Horizon } = $props();

  const start = $derived(board.periods[horizon]);
  const to = $derived(start ? shift(horizon, start, 1) : null);
  const key = $derived(`${horizon}|${start}|${to}`);
  const view = $derived(viewOf(horizon));
  const top = $derived(store.topLevel(horizon, start));
  const ready = $derived(!!store.loaded[key]);
  /** Offline, with nothing kept for this period: it says so, instead of a skeleton or the period before. */
  const away = $derived(!ready && !!store.unavailable[key]);
  const focused = $derived(board.col === horizon);
  // Any column collapses to a rail. A rail opens while it's the active column (← → reach it),
  // so collapsing the active column also moves the focus to a neighbour, or it would open again at once.
  const collapsed = $derived(board.rail(horizon));
  function collapse() {
    board.setCollapsed(horizon, true);
    if (board.col === horizon) {
      const i = HORIZONS.indexOf(horizon);
      const neighbour = [...HORIZONS.slice(0, i).reverse(), ...HORIZONS.slice(i + 1)].find((h) => !board.collapsed[h]);
      board.col = neighbour ?? horizon;
      board.selected = null;
    }
  }
  const isCurrent = $derived(start === board.current(horizon));
  const label = $derived(periodLabel(horizon, start));
  const heading = $derived(columnTitle(horizon, start, board.today()));
  const done = $derived(top.filter((g) => g.done_date).length);

  // The active column follows the pointer: the highlight and the keyboard target are one thing.
  // Only on real movement (Board notes every move first): a page change under a resting pointer must not switch,
  // and after ← → the pointer must not pull the focus straight back. Never during a drag or while something is open.
  function follow(e: PointerEvent) {
    if (e.pointerType === 'touch' || !board.pointerMoved) return;
    if (!focused && !board.hoverLocked) board.setCol(horizon);
  }

  // The Day column keeps its day's events fresh. This is also what tells the board a calendar is connected at
  // all (the reply lists the calendars), so it runs whether or not the schedule shows yet.
  $effect(() => {
    const [from, until] = [start, to];
    if (horizon !== 'day' || !from || !until) return;
    return untrack(() => events.track(from, until));
  });

  // Keep the last loaded rows on screen (dimmed) while a newly navigated period loads. They're the old period's goals,
  // so they're inert meanwhile: a click, a tick, a drag or a drop there would act on a goal you paged away from.
  let previous = $state<Row[]>([]);
  let showSkeleton = $state(false);
  $effect(() => {
    if (ready) previous = view.rows;
  });
  $effect(() => {
    const [h, from, until] = [horizon, start, to];
    const stop = untrack(() => store.track(h, from, until));
    showSkeleton = false;
    const timer = setTimeout(() => (showSkeleton = true), 150);
    return () => { stop(); clearTimeout(timer); };
  });
  const rows = $derived(ready ? view.rows : away ? [] : previous);
  const stale = $derived(!ready && !away && previous.length > 0);
  // With a calendar connected, the Day column's timed trees live in the events band; the list keeps the rest.
  const inSchedule = $derived(horizon === 'day' && scheduleShown());
  const scheduleTrees = $derived(inSchedule ? trees(rows).filter((t) => t[0].goal.start_time) : []);
  const listRows = $derived(inSchedule ? trees(rows).filter((t) => !t[0].goal.start_time).flat() : rows);
  // The Day column's done agent tasks take one line, and two or more next to each other fold into one row (DoneRun).
  const listPieces = $derived(foldRuns(trees(listRows), (t) => (horizon === 'day' ? agentDone(t) : null)));

  // Shift+N types a subgoal right below its parent's subtree.
  const subAt = $derived.by(() => {
    const i = rows.findIndex((r) => r.goal.id === board.subCapture);
    if (i < 0) return null;
    let j = i;
    while (rows[j + 1] && rows[j + 1].depth > rows[i].depth) j++;
    return { after: rows[j].goal.id, parent: rows[i].goal.id };
  });
  const lastTop = $derived(rows.filter((r) => r.depth === 0).at(-1)?.goal.id ?? null);

  // A click on the column's empty space opens capture there. A second click while it's open is the one
  // that blurs the input, which saves what was typed (or closes it when empty): that click must not reopen it.
  // pointerdown runs before the blur, so it remembers whether this click is closing an open capture.
  // A click on a dimmed row falls through to here (they're inert): it opens nothing, and nor does one pressed
  // while they were dimmed and let go once the period had loaded. So, while a period loads, nor does a click on the
  // column's real empty space; n still opens capture.
  let closing = false;
  let downStale = false;
  const onSpace = (e: Event) => !(e.target as Element).closest('[data-goal], [data-event], .capture, button, a, input, .skeleton');
  function spaceDown(e: PointerEvent) {
    closing = onSpace(e) && board.capture === horizon;
    downStale = stale;
  }
  function spaceClick(e: MouseEvent) {
    if (!onSpace(e) || board.dragging) return;
    if (closing) return void (closing = false);
    if (stale || downStale) return;
    board.setCol(horizon);
    board.subCapture = null;
    board.capture = horizon;
  }

  // When the column moves to another period its content slides in from the side it moves toward: paging to
  // the right (later) brings the new period in from the right. `dir` is the sign of the move; the {#key}
  // block below re-renders the content with that fly-in. Still under prefers-reduced-motion.
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  // svelte-ignore state_referenced_locally
  let shown = start;
  let dir = $state(0);
  $effect.pre(() => {
    const now = start;
    const was = untrack(() => shown);
    if (now !== was) {
      dir = now && was ? (now > was ? 1 : -1) : 0;
      shown = now;
    }
  });

  let picking = $state(false);
  let over = $state(false);
  let pageTimer: ReturnType<typeof setInterval> | undefined;
  const hoverPage = (delta: -1 | 1) => ({
    data: { kind: 'page' as const, horizon, delta },
    onEnter: () => (pageTimer = setInterval(() => board.page(horizon, delta), 600)),
    onLeave: () => clearInterval(pageTimer),
  });
</script>

<!-- Inert while stale, in the list and the events band alike, and dimmed in the band as the list's body is; the
     capture input and the band's events stay live.
     staff-engineer: a done run's fold (DoneRun) stays pressable on stale rows: it only shows or hides them. -->
{#snippet tree(list: Row[])}
  <div class="tree" class:stale inert={stale}>
  {#each list as row (row.goal.id)}
    <GoalRow goal={row.goal} {row} col={horizon} showTime={horizon === 'day' && row.depth === 0} compact={horizon === 'day' && !!agentDone(list)}
      target={{ kind: 'goal', id: row.goal.id, horizon: row.goal.horizon, period_start: row.goal.period_start, parentId: row.parentId }} />
    {#if subAt?.after === row.goal.id}
      <Capture {horizon} periodStart={start} parentId={subAt.parent} onClose={() => (board.subCapture = null)} />
    {/if}
  {/each}
  </div>
{/snippet}

{#if collapsed}
  <button
    class="rail"
    class:over
    onclick={() => { board.setCollapsed(horizon, false); board.setCol(horizon); }}
    use:dropZone={{ data: { kind: 'slot', horizon, period_start: start }, onOver: (v) => (over = v) }}
    aria-label="{HORIZON_NAMES[horizon]}: {top.length} goals. Expand"
  >
    <span class="rail-label">{HORIZON_NAMES[horizon]}</span>
    {#if top.length}<span class="count">{top.length}</span>{/if}
  </button>
{:else}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <section class="col" class:focused class:filtered={filter.active} class:drag={board.dragging} aria-label={HORIZON_NAMES[horizon]} data-horizon={horizon} onpointermove={follow}>
    {#key start}
    <div class="slide" in:fly={{ x: dir * 48, duration: reduced ? 0 : 240, easing: cubicOut }}>
    <!-- Every header is the same two lines: the title, and the muted line under it, kept even when empty.
         An undone goal of an earlier period stays there, open; nothing flags it as overdue. -->
    <header>
      <div class="head">
        {#if horizon === 'life'}
          <h2 class="title">{heading.title}</h2>
        {:else}
          <!-- svelte-ignore a11y_no_static_element_interactions -->
          <h2 class="title-wrap" ondblclick={() => (horizon === 'day' || horizon === 'week') && showFocus(horizon)}>
            <button class="title" onclick={() => (picking = !picking)} aria-haspopup="dialog" aria-expanded={picking} aria-label="{HORIZON_NAMES[horizon]}: {label}. Pick a period">{heading.title}</button>
          </h2>
        {/if}
        <div class="sub">
          <span class="sub-text">
            {heading.sub}{#if heading.sub && top.length}{' · '}{/if}{#if top.length}<span title="{done} of {top.length} done">{done}/{top.length}</span>{/if}{#if filter.active && view.hidden}<span class="hidden-count" title="Hidden by the filter">{' · '}{view.hidden} hidden</span>{/if}
          </span>
          {#if inSchedule}<CalendarLegend />{/if}
        </div>
      </div>
      {#if picking && start}
        <PeriodPicker {horizon} value={start} onPick={(p) => { board.goTo(horizon, p); picking = false; }} onClose={() => (picking = false)} />
      {/if}
    </header>

    <!-- Under the header, the column scrolls as one, across the events band and the list, on a phone too:
         a long events band never leaves the goals without room. -->
    <div class="scroll">
    <!-- The Day column's events band, once a calendar is connected. Its first row starts where every other
         column's first goal does, right under the header. -->
    {#if inSchedule && start}
      <div class="band">
        <Schedule date={start} goals={scheduleTrees} {tree} />
      </div>
    {/if}

    <!-- The keyboard's way in is `n`; a click on the empty space is the pointer's. -->
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <div
      class="body"
      class:stale
      class:over
      role="listbox"
      aria-busy={stale}
      tabindex="-1"
      aria-label="{HORIZON_NAMES[horizon]} goals"
      use:dropZone={{ data: { kind: 'slot', horizon, period_start: start }, onOver: (v) => (over = v) }}
      onpointerdown={spaceDown}
      onclick={spaceClick}
    >
      {#if away}
        <p class="empty">Not available offline</p>
      {:else if !ready && !previous.length}
        {#if showSkeleton}{#each [62, 80, 48] as w}<div class="skeleton" style:width="{w}%"></div>{/each}{/if}
      {:else}
        {#each listPieces as piece (piece.kind === 'run' ? `r${piece.items[0][0].goal.id}` : piece.item[0].goal.id)}
          {#if piece.kind === 'run'}<DoneRun date={start!} trees={piece.items} {tree} />{:else}{@render tree(piece.item)}{/if}
        {/each}
      {/if}
      <!-- One place for the capture input, loaded or not, so n works the moment the board appears and the
           input isn't recreated (and blurred) when the first load lands. -->
      {#if board.capture === horizon}
        <Capture {horizon} periodStart={start} above={stale ? null : lastTop} onClose={() => (board.capture = null)} />
      {:else if (ready || stale) && !listRows.length && filter.active && view.hidden}
        <p class="empty">
          No {filterLabel(filter.chips, filter.text, (k) => tagStore.display(k))} goals here · {view.hidden} hidden by filter —
          <button class="link" onclick={() => filter.clear()}>Clear</button>
        </p>
      {:else if (ready || stale) && !listRows.length && !scheduleTrees.length}
        <p class="empty">Nothing for {horizon === 'life' ? 'someday' : label} · press <kbd>n</kbd> to add</p>
      {/if}
    </div>
    </div>
    </div>
    {/key}

    <!-- Period nav at the bottom, shown while the pointer is over the column, while the keyboard is on one of its
         buttons, on touch screens, and during a drag (the arrows page the column you hover with a goal).
         Focus left behind by a click doesn't count, so the pill goes when the pointer moves to another column.
         Today waits until the drop: appearing as the column pages, it would push › out from under the goal. -->
    <div class="nav" role="toolbar" aria-label="{HORIZON_NAMES[horizon]} navigation">
      {#if horizon !== 'life'}
        <button class="arrow" aria-label="Previous period" onclick={() => board.page(horizon, -1)} use:dropZone={hoverPage(-1)}>‹</button>
        {#if !isCurrent && !board.dragging}<button class="today" onclick={() => board.toNow()}>Today</button>{/if}
        <button class="arrow" aria-label="Next period" onclick={() => board.page(horizon, 1)} use:dropZone={hoverPage(1)}>›</button>
      {/if}
      <button class="arrow fold" aria-label="Collapse {HORIZON_NAMES[horizon]}" title="Collapse" onclick={collapse}><Icon name="collapse" size={15} /></button>
    </div>
  </section>
{/if}

<style>
  .col { position: relative; flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; border-right: 1px solid var(--line); background: var(--bg); transition: background 120ms; }
  .col.focused { background: var(--surface); }
  .slide { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .col.filtered header { background: linear-gradient(var(--accent-soft), var(--accent-soft)), var(--bg); box-shadow: inset 0 -1px 0 color-mix(in srgb, var(--accent) 30%, transparent); }
  .col.filtered.focused header { background: linear-gradient(var(--accent-soft), var(--accent-soft)), var(--surface); }
  header { position: relative; flex: none; padding: var(--s4) var(--s3) var(--s3) var(--s4); }
  .head { display: flex; flex-direction: column; gap: 2px; }
  .title-wrap, .title { margin: 0; font-size: var(--fs-2xl); font-weight: 700; letter-spacing: -0.02em; line-height: 1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .title { border: 0; background: none; padding: 0; color: var(--ink); text-align: left; border-radius: 4px; max-width: 100%; }
  button.title:hover { color: var(--accent); }
  /* The muted line keeps its height even when it has nothing to say, so lists start level. */
  .sub { display: flex; align-items: center; gap: 6px; min-height: 20px; font-size: var(--fs-md); color: var(--ink-3); }
  .sub-text { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .hidden-count { color: var(--accent); font-weight: 600; }
  .band { flex: none; padding: 0 var(--s2); margin-bottom: var(--s1); border-bottom: 1px solid var(--line); }
  .scroll { flex: 1; min-height: 0; overflow-y: auto; scroll-padding-bottom: var(--s7); display: flex; flex-direction: column; }
  .body { flex: 1 0 auto; padding: 0 var(--s2) var(--s7); display: flex; flex-direction: column; gap: 1px; transition: opacity 120ms; }
  /* The rows of the period before, while the next one loads: the list's body, and the band's timed goals. */
  .body.stale, .band .tree.stale > :global(*) { opacity: 0.45; }
  .tree { display: contents; }
  .body.over { background: var(--accent-soft); }
  .empty { margin: var(--s2) var(--s2); color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.8; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); font-weight: 600; text-decoration: underline; text-underline-offset: 2px; }
  .skeleton { height: 10px; margin: 10px var(--s2) 10px 32px; border-radius: 5px; background: var(--hover); animation: pulse 1.2s ease-in-out infinite alternate; }
  @keyframes pulse { to { opacity: 0.4; } }

  .nav {
    position: absolute; left: 50%; bottom: var(--s2); translate: -50% 0; z-index: 2;
    display: flex; align-items: center; gap: 2px; padding: 2px;
    background: var(--raised); border: 1px solid var(--line); border-radius: 999px; box-shadow: var(--shadow);
    opacity: 0; transition: opacity 120ms;
  }
  .col:hover .nav, .col.drag .nav, .nav:has(:focus-visible) { opacity: 1; }
  @media (hover: none) { .nav { opacity: 1; } }
  .arrow { width: 26px; height: 26px; border: 0; background: none; border-radius: 999px; color: var(--ink-3); font-size: 18px; line-height: 1; padding: 0 0 2px; display: grid; place-items: center; }
  .arrow:hover { background: var(--hover); color: var(--ink); }
  .fold { padding: 0; }
  .today { margin: 0 2px; height: 20px; padding: 0 8px; border: 1px solid var(--accent); border-radius: 10px; background: none; color: var(--accent); font-size: var(--fs-xs); font-weight: 600; flex: none; }
  .today:hover { background: var(--accent-soft); }

  /* One column at a time on a phone: the list reads a size smaller. */
  @media (max-width: 760px) { .col { font-size: var(--fs-sm); } }

  .rail { width: 36px; border: 0; border-right: 1px solid var(--line); background: var(--bg); display: flex; flex-direction: column; align-items: center; gap: var(--s2); padding: var(--s4) 0; color: var(--ink-2); }
  .rail:hover, .rail.over { background: var(--surface); color: var(--ink); }
  .rail-label { writing-mode: vertical-rl; font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; }
  .count { font-size: var(--fs-xs); color: var(--ink-3); }
</style>
