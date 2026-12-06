<script lang="ts">
  // Calendar's Day (docs/UI.md, Calendar), a list-and-detail page (ListPane): the list holds ‹ Today ›, the Day | Week
  // switch and Unplanned, the day's untimed goals (the code's "untimed", not the Inbox's "unplanned"), a drop zone that
  // clears a block's time; the detail the hour grid on --surface, its all-day row always there, led by the day's date.
  // Below 860 px the list peeks over the grid's left edge (ListPane's peek), so a row drags onto the grid; a drop folds it,
  // and ↑ ↓ open or fold it to show what they select (step). The rail and the grid are plain lists of buttons
  // (docs/UI.md rule 19), as Week's are: every goal and event a Tab stop, the keyboard's focus selects (an event selects
  // nothing), and while a row has the focus, ↑ ↓ take it along. A block's handles resize it by mouse, or by ↑ ↓ (nudge).
  import { monitorForElements, dropTargetForElements } from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
  import { onMount, tick, untrack } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { dropZone, goalRow, isGoalDrag } from '../lib/dnd';
  import { outbox } from '../lib/outbox.svelte';
  import { events } from '../lib/events.svelte';
  import { calendarMeta, dayLabel } from '../lib/format';
  import { bind } from '../lib/keys';
  import { addDays } from '../lib/periods';
  import { pullTags } from '../lib/tags';
  import { store, type Goal } from '../lib/store.svelte';
  import { DEFAULT_MINUTES, layoutLanes, snap, SNAP, toHHMM, toMinutes } from '../lib/timeline';
  import { edit } from '../lib/actions';
  import { eventColor, eventOver, eventsOn, matcher } from '../lib/view.svelte';
  import { dayLines, stepFromRow } from '../lib/weekfocus';
  import Capture from './Capture.svelte';
  import FocusHeader from './FocusHeader.svelte';
  import GoalRow from './GoalRow.svelte';
  import ListPane from './ListPane.svelte';

  const HOUR = 48;
  const date = $derived(board.periods.day!);
  const goals = $derived(store.inSlot('day', date).filter(matcher() ?? (() => true)));
  const untimed = $derived(goals.filter((g) => !g.start_time));
  const timed = $derived(goals.filter((g) => g.start_time).sort((a, b) => a.start_time!.localeCompare(b.start_time!)));
  const ordered = $derived([...untimed, ...timed]);

  // Live preview while resizing; committed on pointer-up.
  let resizing = $state<{ id: string; start: number; end: number } | null>(null);
  const span = (g: Goal) => {
    if (resizing?.id === g.id) return resizing;
    const start = toMinutes(g.start_time!);
    return { id: g.id, start, end: g.end_time ? toMinutes(g.end_time) : start + DEFAULT_MINUTES };
  };
  // Calendar events share the grid's lanes with timed goals; all-day ones sit above it.
  const placed = $derived(eventsOn(date));
  const allDay = $derived(placed.filter((p) => p.event.all_day));
  const timedEvents = $derived(placed.filter((p) => !p.event.all_day));
  const spans = $derived([...timed.map(span), ...timedEvents.map((p) => ({ id: `e${p.event.id}`, start: p.start, end: Math.max(p.end, p.start + 15) }))]);
  const lanes = $derived(layoutLanes(spans));
  // The grid's rows in time order (an event first at the same minute), so Tab goes through them as they read.
  const gridLines = $derived(dayLines(timed, timedEvents));
  const BUSY: Record<string, string> = { free: 'Free', tentative: 'Tentative', busy: 'Busy', oof: 'Out of office' };

  const nowMinutes = $derived.by(() => {
    const parts = new Intl.DateTimeFormat('en-GB', { timeZone: board.tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(board.now);
    const get = (type: string) => Number(parts.find((p) => p.type === type)?.value);
    return get('hour') * 60 + get('minute');
  });

  const metaLine = $derived(calendarMeta('day', date, board.today(), events.calendars.length, goals.filter((g) => g.done_date).length, goals.length)
    + (store.unavailable[`day|${date}|${addDays(date, 1)}`] ? ' · Not available offline' : ''));
  const lead = $derived(date === board.today() ? `Today · ${dayLabel(date, board.today())}` : dayLabel(date, board.today()));
  let narrow = $state<boolean>(); // ListPane: below 860 px, the list folds into its strip (and peeks: board.calendarOpen)
  let root: HTMLElement | undefined = $state();
  let scroller: HTMLElement | undefined = $state();
  let grid: HTMLElement | undefined = $state();
  let railOver = $state(false);
  let gridOver = $state<{ start: number; length: number } | null>(null);

  $effect(() => {
    const d = date;
    return untrack(() => {
      const stops = [store.track('day', d, addDays(d, 1)), events.track(d, addDays(d, 1))];
      return () => stops.forEach((stop) => stop());
    });
  });

  function minutesAt(clientY: number, grabY = 0) {
    return snap(((clientY - grabY - grid!.getBoundingClientRect().top) / HOUR) * 60);
  }

  /** Where a dragged goal would land: a timed block keeps the offset it was grabbed at; a rail row doesn't. */
  function landing(id: string, clientY: number, grabY: number) {
    const g = store.goals[id];
    const timed = !!g?.start_time;
    return { start: minutesAt(clientY, timed ? grabY : 0), length: timed ? span(g).end - span(g).start : DEFAULT_MINUTES };
  }

  function setTime(id: string, start: number, end: number, at: { x: number; y: number } | null = null) {
    void edit(id, { start_time: toHHMM(start), end_time: toHHMM(Math.min(end, 24 * 60 - 1)) }, at);
  }

  function startResize(e: PointerEvent, g: Goal, edge: 'start' | 'end') {
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const base = span(g);
    resizing = { ...base };
    const move = (ev: PointerEvent) => {
      const m = minutesAt(ev.clientY);
      resizing = edge === 'start' ? { ...base, start: Math.min(m, base.end - SNAP) } : { ...base, end: Math.max(m, base.start + SNAP) };
    };
    const up = () => {
      window.removeEventListener('pointermove', move);
      if (resizing && (resizing.start !== base.start || resizing.end !== base.end)) setTime(g.id, resizing.start, resizing.end);
      resizing = null;
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up, { once: true });
  }

  /** The keyboard's resize: ↑ ↓ on a focused handle move its edge a step (SNAP) up or down, as far as a drag may. */
  function nudge(e: KeyboardEvent, g: Goal, edge: 'start' | 'end') {
    const d = e.key === 'ArrowUp' ? -SNAP : e.key === 'ArrowDown' ? SNAP : 0;
    if (!d || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    e.stopPropagation(); // the handle's ↑ ↓, not loam's through the goals
    const { start, end } = span(g);
    const [s, n] = edge === 'start' ? [Math.max(0, Math.min(start + d, end - SNAP)), end] : [start, Math.min(24 * 60 - SNAP, Math.max(end + d, start + SNAP))];
    // Nothing to do at a bound, nor against the key (an end past 23:45, set elsewhere, stays where it is on ↓).
    if ((s === start && n === end) || (s - start) * d < 0 || (n - end) * d < 0) return;
    setTime(g.id, s, n);
    // A start moved past another block's reorders the grid's rows, which can drop the focus: the handle gets it back.
    // Only then: a repeating goal's scope prompt (edit) has taken it on purpose.
    const handle = e.currentTarget as HTMLElement;
    void tick().then(() => handle.isConnected && (!document.activeElement || document.activeElement === document.body) && handle.focus());
  }

  onMount(() => {
    scroller?.scrollTo({ top: 7 * HOUR - 8 });
    const unbind = bind({
      colPrev: () => board.page('day', -1),
      colNext: () => board.page('day', 1),
      periodPrev: () => board.page('day', -1),
      periodNext: () => board.page('day', 1),
      selPrev: () => step(-1),
      selNext: () => step(1),
      // Capture is in the list: below the fold, the list peeks for it, so what you type goes in.
      new: () => {
        board.capture = 'day';
        if (narrow) board.calendarOpen = true;
      },
      // Time blocks have no inline editor: rename happens in the details modal.
      rename: () => (board.selected && store.goals[board.selected]?.start_time ? void (board.details = board.selected) : false),
    }, { priority: 1 });
    const cleanup = [
      dropTargetForElements({
        element: grid!,
        canDrop: ({ source }) => isGoalDrag(source.data),
        getData: () => ({ kind: 'grid' }),
        onDrag: ({ location, source }) => (gridOver = landing(source.data.goalId as string, location.current.input.clientY, Number(source.data.grabY ?? 0))),
        onDragLeave: () => (gridOver = null),
        onDrop: () => (gridOver = null),
      }),
      monitorForElements({
        canMonitor: ({ source }) => isGoalDrag(source.data),
        onDrop: ({ source, location }) => {
          board.calendarOpen = false; // a drop folds the peeking list (docs/UI.md, Calendar)
          const g = store.goals[source.data.goalId as string];
          const targets = location.current.dropTargets.map((t) => t.data.kind);
          if (!g || g.horizon !== 'day' || g.period_start !== date) return;
          if (targets[0] === 'grid') {
            const { start, length } = landing(g.id, location.current.input.clientY, Number(source.data.grabY ?? 0));
            setTime(g.id, start, start + length, { x: location.current.input.clientX, y: location.current.input.clientY });
          } else if (targets.includes('rail') && g.start_time) {
            void edit(g.id, { start_time: null, end_time: null }, { x: location.current.input.clientX, y: location.current.input.clientY });
          }
        },
      }),
    ];
    return () => { unbind(); cleanup.forEach((c) => c()); };
  });

  /** An unplanned goal is in the list, a timed block in the grid: below the fold, the list peeks when ↑ ↓ reach an
   *  unplanned goal and folds when they reach a block, so what they select is always in view (on a phone the open list
   *  covers the grid). As Week's reach. From an event the keyboard has focused, they go from its place in the grid. */
  function step(delta: 1 | -1) {
    const at = root?.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.event : undefined;
    const row = at === undefined ? -1 : gridLines.findIndex((l) => l.kind === 'event' && String(l.placed.event.id) === at);
    const i = ordered.findIndex((g) => g.id === board.selected);
    const id = row >= 0 ? stepFromRow([untimed.map((g) => g.id), timed.map((g) => g.id)], 1, gridLines, row, delta)?.id
      : ordered[i < 0 ? 0 : Math.min(ordered.length - 1, Math.max(0, i + delta))]?.id;
    const next = id ? store.goals[id] : undefined;
    if (!next) return;
    follow(() => {
      board.selected = next.id;
      if (narrow) board.calendarOpen = !next.start_time;
    });
  }

  /** Moves the selection; while a row has the focus, the focus goes with it, so a screen reader reads what the keys now
   *  act on. From anywhere else they move the selection alone, as on the board. As Week's follow. */
  function follow(move: () => void) {
    const inRow = !!root?.contains(document.activeElement) && !!document.activeElement?.matches('.rail .name, .grid .block');
    move();
    const id = board.selected && CSS.escape(board.selected);
    if (inRow && id) void tick().then(() => root?.querySelector<HTMLElement>(`.rail [data-goal="${id}"] .name, .grid .block[data-goal="${id}"]`)?.focus());
  }

  /** A block the keyboard focuses is the selection; an event (which can't be) leaves nothing selected, so x acts on no
   *  goal out of sight. Not one a pointer focuses: a click selects by itself. */
  function focusedRow(e: FocusEvent, id: string | null) {
    if ((e.currentTarget as HTMLElement).matches(':focus-visible') && board.selected !== id) [board.multi, board.selected] = [[], id];
  }
</script>

<div class="cal" bind:this={root}>
<ListPane title="Calendar" count={untimed.length} countLabel="{untimed.length} unplanned" peek bind:open={board.calendarOpen} bind:narrow>
  {#snippet meta()}{metaLine}{/snippet}
  {#snippet column()}
    <FocusHeader horizon="day" />
    <section class="rail" class:over={railOver} aria-labelledby="unplanned-h" use:dropZone={{ data: { kind: 'rail' }, onOver: (v) => (railOver = v) }}>
      <h2 class="label" id="unplanned-h">Unplanned · {untimed.length}</h2>
      <!-- role: list-style none drops the list from Safari's accessibility tree -->
      <ul class="list" role="list" aria-label="Unplanned goals">
        {#each untimed as goal (goal.id)}
          <li><GoalRow {goal} stop target={{ kind: 'goal', id: goal.id, horizon: 'day', period_start: date, parentId: null }} /></li>
        {/each}
        {#if board.capture === 'day'}
          <li><Capture horizon="day" periodStart={date} onClose={() => (board.capture = null)} /></li>
        {/if}
      </ul>
      {#if board.capture !== 'day' && !untimed.length}
        <p class="hint">Drag a goal onto the grid to give it a time, or press <kbd>n</kbd>.</p>
      {/if}
    </section>
  {/snippet}
  {#snippet detail()}
    <div class="scroller" bind:this={scroller}>
      <div class="allday" aria-label="All day">
        <span class="date" class:today={date === board.today()}>{lead}</span>
        {#each allDay as p (p.event.id)}
          <button class="chip" style:--c={eventColor(p.event)} class:oof={p.event.busy === 'oof'} title="{p.event.title} · {p.event.calendar}" onclick={() => (board.eventDetails = p.event.id)}>{p.event.title}</button>
        {/each}
        {#if events.beyondWindow(date)}<span class="muted note">Calendar loaded until {events.beyondWindow(date)}</span>{/if}
      </div>
      <!-- A double-click on the grid's empty space starts a calendar event there (P6), when a calendar is writable. -->
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div class="grid" bind:this={grid} style:height="{24 * HOUR}px"
        ondblclick={(e) => { if (events.writableCalendars.length && !(e.target as Element).closest('.slot')) board.newEvent = { day: date, start: toHHMM(minutesAt(e.clientY)) }; }}>
        {#each Array.from({ length: 24 }, (_, h) => h) as h}
          <div class="hour" class:work={h >= 7 && h < 21} style:top="{h * HOUR}px"><span>{String(h).padStart(2, '0')}:00</span></div>
        {/each}
        {#if gridOver !== null}
          <div class="ghost" style:top="{(gridOver.start / 60) * HOUR}px" style:height="{(gridOver.length / 60) * HOUR}px"><span>{toHHMM(gridOver.start)}</span></div>
        {/if}
        <ul class="rows" role="list" aria-label="Timed goals and events">
          {#each gridLines as line (line.kind === 'goal' ? line.goal.id : `e${line.placed.event.id}`)}
            {#if line.kind === 'goal'}
              {@const g = line.goal}
              {@const s = span(g)}
              {@const l = lanes.get(g.id) ?? { lane: 0, lanes: 1 }}
              <!-- A goal's block: a button (Enter, Space or a click opens the details, right-click the actions); it drags.
                   Its handles beside it, over its edges, as a button holds no button. -->
              <li class="slot" style:top="{(s.start / 60) * HOUR}px" style:height="{Math.max(((s.end - s.start) / 60) * HOUR, 20)}px"
                style:left="calc({(l.lane / l.lanes) * 100}% + 2px)" style:width="calc({100 / l.lanes}% - 4px)">
                <button
                  type="button"
                  class="block"
                  class:selected={board.selected === g.id}
                  class:done={!!g.done_date}
                  class:waiting={outbox.has(g.id)}
                  class:short={s.end - s.start < 45}
                  aria-current={board.selected === g.id ? 'true' : undefined}
                  data-goal={g.id}
                  style:--c={g.color ?? 'var(--ink-3)'}
                  use:goalRow={{ id: g.id, target: null }}
                  onfocus={(e) => focusedRow(e, g.id)}
                  onclick={() => { board.selected = g.id; board.details = g.id; }}
                  oncontextmenu={(e) => { e.preventDefault(); board.selected = g.id; board.openMenu(g.id, { x: e.clientX, y: e.clientY }); }}
                >
                  <span class="t">{toHHMM(s.start)}–{toHHMM(s.end)}</span>
                  {#if outbox.has(g.id)}<span class="sr-only">Waiting to sync: </span>{/if}
                  <span class="title">{pullTags(g.title).title}</span>
                  {#if g.done_date}<span class="sr-only">, done</span>{/if}
                </button>
                <button type="button" class="handle top" aria-label="Change start, {toHHMM(s.start)}" title="Change start: drag, or ↑ ↓"
                  onpointerdown={(e) => startResize(e, g, 'start')} onkeydown={(e) => nudge(e, g, 'start')}></button>
                <button type="button" class="handle bottom" aria-label="Change end, {toHHMM(s.end)}" title="Change end: drag, or ↑ ↓"
                  onpointerdown={(e) => startResize(e, g, 'end')} onkeydown={(e) => nudge(e, g, 'end')}></button>
              </li>
            {:else}
              {@const p = line.placed}
              {@const l = lanes.get(`e${p.event.id}`) ?? { lane: 0, lanes: 1 }}
              {@const len = Math.max(p.end - p.start, 15)}
              <li class="slot" style:top="{(p.start / 60) * HOUR}px" style:height="{Math.max((len / 60) * HOUR, 20)}px"
                style:left="calc({(l.lane / l.lanes) * 100}% + 2px)" style:width="calc({100 / l.lanes}% - 4px)">
                <button
                  type="button"
                  class="block event {p.event.busy}"
                  class:short={len < 45}
                  class:past={eventOver(date, p)}
                  style:--c={eventColor(p.event)}
                  title="{p.event.title} · {p.event.calendar} · {BUSY[p.event.busy]}"
                  data-event={p.event.id}
                  onfocus={(e) => focusedRow(e, null)}
                  onclick={() => (board.eventDetails = p.event.id)}
                >
                  <span class="t">{toHHMM(p.start)}–{toHHMM(p.end)}</span>
                  <span class="title">{p.event.title}</span>
                </button>
              </li>
            {/if}
          {/each}
        </ul>
        {#if date === board.today()}
          <div class="now" style:top="{(nowMinutes / 60) * HOUR}px"></div>
        {/if}
      </div>
    </div>
  {/snippet}
</ListPane>
</div>

<style>
  /* The frame, the list's title and its fold are ListPane's. */
  .cal { flex: 1; min-height: 0; display: flex; }
  .cal > :global(*) { flex: 1; min-width: 0; }
  /* Unplanned, a drop zone the height of the list's room at the least, so a block dragged back onto it lands. */
  .rail { min-height: 50vh; margin: 0 calc(-1 * var(--s2)); padding: 0 var(--s2) var(--s2); border-radius: var(--radius); }
  .rail.over { background: var(--accent-soft); }
  .rail h2 { margin: 0 var(--s2) var(--s2); }
  .list { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 1px; }
  .list > li { display: flex; flex-direction: column; } /* its row as wide as the list, as if it were in it directly */
  .hint { margin: var(--s2); color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.8; }
  @media (max-width: 760px) { .hint { display: none; } } /* a phone's list covers the grid, which it says to drag onto */
  .scroller { min-height: 0; overflow-y: auto; background: var(--surface); }
  .grid { position: relative; margin-left: 56px; margin-right: var(--s4); }
  .hour { position: absolute; left: 0; right: 0; height: 48px; border-top: 1px solid var(--line); }
  .hour:not(.work) { background: color-mix(in srgb, var(--bg) 60%, transparent); }
  .hour span { position: absolute; left: -48px; top: -7px; font-size: var(--fs-xs); color: var(--ink-3); font-family: var(--mono); }
  .ghost { position: absolute; left: 2px; right: 2px; border-radius: var(--radius); border: 1.5px dashed var(--accent); background: var(--accent-soft); pointer-events: none; }
  .ghost span { font: var(--fs-xs) var(--mono); color: var(--accent); padding: 2px 6px; display: block; }
  /* The grid's rows: the list over the grid, each row placed by its time and lane, its block filling it. */
  .rows { position: absolute; inset: 0; margin: 0; padding: 0; list-style: none; }
  .slot { position: absolute; }
  .block {
    width: 100%; height: 100%; overflow: hidden; display: flex; flex-direction: column; justify-content: flex-start; gap: 0;
    padding: 3px 8px 3px 10px; border: 0; border-radius: var(--radius); text-align: left;
    background: color-mix(in srgb, var(--c) 16%, var(--surface));
    box-shadow: inset 3px 0 0 var(--c);
    font-size: var(--fs-sm); line-height: 1.3; cursor: grab;
  }
  .block.selected { outline: 2px solid var(--accent); outline-offset: 1px; }
  .block.done .title { color: var(--ink-3); }
  .t { font: var(--fs-xs) var(--mono); color: var(--ink-2); }
  .block.short { flex-direction: row; align-items: baseline; gap: 6px; padding-top: 1px; white-space: nowrap; }
  .block.short .title { overflow: hidden; text-overflow: ellipsis; }
  .title { font-weight: 500; overflow-wrap: anywhere; }
  .handle { position: absolute; left: 0; right: 0; height: 7px; border: 0; padding: 0; background: transparent; cursor: ns-resize; }
  .handle.top { top: 0; }
  .handle.bottom { bottom: 0; }
  .allday { position: sticky; top: 0; z-index: 2; display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-left: 56px; margin-right: var(--s4); padding: 10px 0; border-bottom: 1px solid var(--line); background: var(--surface); }
  .date { margin-right: var(--s2); font-weight: 600; color: var(--ink); }
  .date.today { color: var(--accent); }
  .chip { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; height: 22px; padding: 0 8px; border: 0; border-radius: 11px; font-size: var(--fs-xs); color: var(--ink-2); background: color-mix(in srgb, var(--c) 14%, var(--surface)); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c) 35%, transparent); }
  .chip.oof { background: repeating-linear-gradient(135deg, color-mix(in srgb, var(--c) 18%, var(--surface)) 0 4px, var(--surface) 4px 8px); }
  .note { font-size: var(--fs-xs); }
  /* Events: muted, read-only, shaded by busy status (busy solid, tentative hatched, free outlined, OOF striped). */
  /* The border in the calendar's colour, so a glance says which calendar an event belongs to. */
  .block.event { color: var(--ink-2); cursor: pointer; background: color-mix(in srgb, var(--c) 10%, var(--surface)); box-shadow: inset 3px 0 0 var(--c), inset 0 0 0 1.5px var(--c); }
  .block.event.tentative { background: repeating-linear-gradient(135deg, color-mix(in srgb, var(--c) 12%, var(--surface)) 0 3px, var(--surface) 3px 7px); font-style: italic; }
  .block.event.free { background: var(--surface); color: var(--ink-3); }
  .block.event.oof { background: repeating-linear-gradient(90deg, color-mix(in srgb, var(--c) 16%, var(--surface)) 0 6px, var(--surface) 6px 10px); }
  .block.event.past { opacity: 0.55; }
  .block.event:hover { color: var(--ink); }
  .now { position: absolute; left: -6px; right: 0; height: 2px; background: var(--accent); pointer-events: none; }
  .now::before { content: ''; position: absolute; left: 0; top: -3px; width: 8px; height: 8px; border-radius: 50%; background: var(--accent); }
</style>
