<script lang="ts">
  // Week focus is seven days from the Day column's day (board.focusWeek), not the ISO week. The flip from Day
  // starts today, so on the next 7 days (the owner's call), as does focusing the board's Week column on this week; a
  // Week column paged to another week shows its Monday to Sunday (board.setFocus), or today's 7 days if that week is
  // past. ‹ › , . page by seven days, into the past as well. Calendar's Week (docs/UI.md, Calendar; the owner's
  // mockup), a list-and-detail page (ListPane): the list holds ‹ Today ›, the Day | Week switch and Unplanned, one flat list
  // of the week-horizon goals of each ISO week the seven days touch, each row its title, its tags and its week; the detail
  // the seven days in one centred column on --surface, a heading per day and a thin rule between them, then plain rows:
  // the time, the title, the tags. Events and goals are one list in time order (lib/weekfocus dayLines), with no checkbox,
  // icon, count or now-line: an event that is over and a goal that is done read in --ink-3. Each list, a day's or a
  // week's, is a plain list of buttons (docs/UI.md, Keys): every row a Tab stop; a row the keyboard focuses is
  // selected, and while a row has the focus, the keys that move the selection take the focus along. A day's + shows on hover or
  // keyboard focus (always on a touch screen). The blocks (lib/weekfocus.ts) keep their time order for ← → and capture,
  // weeks and days alike; each is a drop zone, so a week's goal dropped on a day lands on it, and a day's goal dropped on a
  // week (one with no goals included) goes back to it. Below 860 px the list peeks over the days (ListPane's peek), and a
  // drop folds it.
  import { monitorForElements } from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
  import { onMount, tick, untrack } from 'svelte';
  import { board, showFocus } from '../lib/board.svelte';
  import { goalRow, dropZone, isGoalDrag } from '../lib/dnd';
  import { outbox } from '../lib/outbox.svelte';
  import { events, eventTime } from '../lib/events.svelte';
  import { calendarMeta, isoWeek, periodLabel, timeRange } from '../lib/format';
  import { bind } from '../lib/keys';
  import { addDays, shift } from '../lib/periods';
  import { store, type Goal } from '../lib/store.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { pullTags, tagKey } from '../lib/tags';
  import { calendarNote, eventBadges, eventOver, eventsOn, matcher } from '../lib/view.svelte';
  import { dayLines, dayTone, stepFromRow, stepGoal, stopKey, timelineStops } from '../lib/weekfocus';
  import Capture from './Capture.svelte';
  import FocusHeader from './FocusHeader.svelte';
  import Icon from './Icon.svelte';
  import ListPane from './ListPane.svelte';

  const today = $derived(board.today());
  const days = $derived(board.focusWeek);
  const stops = $derived(timelineStops(days));
  const shown = (list: Goal[]) => list.filter(matcher() ?? (() => true));
  const linesAt = $derived(stops.map((s) => (s.kind === 'day' ? dayLines(shown(store.inSlot('day', s.date)), eventsOn(s.date)) : [])));
  // The goals of each block in the order shown, for the keyboard: a week's as stored, a day's as its rows run.
  const goalsAt = $derived(stops.map((s, i) => (s.kind === 'week' ? shown(store.inSlot('week', s.start)) : linesAt[i].flatMap((l) => (l.kind === 'goal' ? [l.goal] : [])))));
  const weekGoals = $derived(stops.reduce((n, s, i) => n + (s.kind === 'week' ? goalsAt[i].length : 0), 0));
  const metaLine = $derived(calendarMeta('week', days[0], today, events.calendars.length)
    + (store.unavailable[`day|${days[0]}|${addDays(days[0], 7)}`] ? ' · Not available offline' : ''));
  let narrow = $state<boolean>(); // ListPane: below 860 px, the list folds into its strip (and peeks: board.calendarOpen)
  /** A week's block is in the list, a day's in the detail: below the fold, the list peeks when the keys or capture reach
   *  a week and folds when they reach a day, so what they act on is always in view (on a phone the open list covers it). */
  const reach = (i: number) => {
    if (narrow) board.calendarOpen = stops[i]?.kind === 'week';
  };

  // The focused block (where n captures and ← → move from) is an index into the stops: today's day if it's among
  // them, else the first day. So on the way in, and again on every page (‹ › , . t): a new window starts at its top.
  const landing = () => Math.max(1, stops.findIndex((s) => s.kind === 'day' && s.date === today));
  let focusIdx = $state(untrack(landing));
  const focused = $derived(Math.min(focusIdx, stops.length - 1));
  // The focused block is marked only while the keyboard moves it: a click or a tap clears the mark, so at rest the
  // page is as quiet as the mockup.
  let keyed = $state(false);
  let capturing = $state<string | null>(null);
  let dropOver = $state<string | null>(null);
  let dragged = $state<string | null>(null); // the goal being dragged, its row dimmed meanwhile
  const blockEls: HTMLElement[] = [];
  let scroller: HTMLElement | undefined = $state();
  let root: HTMLElement | undefined = $state();

  let shownFrom = untrack(() => days[0]);
  $effect(() => {
    const from = days[0];
    if (from === shownFrom) return;
    shownFrom = from;
    untrack(() => {
      focusIdx = landing();
      scroller?.scrollTo({ top: 0 });
    });
  });

  $effect(() => {
    const [from, weeks] = [days[0], stops.flatMap((s) => (s.kind === 'week' ? [s.start] : []))];
    const stopTracking = untrack(() => [store.track('week', weeks[0], shift('week', weeks.at(-1)!, 1)), store.track('day', from, addDays(from, 7)), events.track(from, addDays(from, 7))]);
    return () => stopTracking.forEach((stop) => stop());
  });

  // The selected goal stays in view, wherever the selection came from (the keys, a search, a drop), once the list has
  // peeked or folded for it (reach).
  $effect(() => {
    const id = board.selected;
    if (id) untrack(() => void tick().then(() => root?.querySelector(`[data-goal="${CSS.escape(id)}"]`)?.scrollIntoView({ block: 'nearest' })));
  });

  function focusBlock(i: number) {
    focusIdx = Math.max(0, Math.min(stops.length - 1, i));
    reach(focusIdx);
    follow(() => (board.selected = goalsAt[focusIdx][0]?.id ?? null));
    blockEls[focusIdx]?.scrollIntoView({ block: 'nearest' });
  }

  function step(delta: 1 | -1) {
    const blocks = goalsAt.map((list) => list.map((g) => g.id));
    const event = root?.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.event : undefined;
    const row = event === undefined ? -1 : linesAt[focused].findIndex((l) => l.kind === 'event' && String(l.placed.event.id) === event);
    const next = row >= 0 ? stepFromRow(blocks, focused, linesAt[focused], row, delta) : stepGoal(blocks, focused, board.selected, delta);
    if (next) follow(() => ([focusIdx, board.selected] = [next.block, next.id]));
    if (next) reach(next.block);
  }

  /** Moves the selection; while one of the rows has the focus, the focus goes with it, so a screen reader reads what the
   *  keys now act on. From anywhere else they move the selection alone, as on the board. */
  function follow(move: () => void) {
    const inRow = !!root?.contains(document.activeElement) && !!document.activeElement?.matches('.row');
    move();
    const id = board.selected;
    if (inRow && id) void tick().then(() => root?.querySelector<HTMLElement>(`.row[data-goal="${CSS.escape(id)}"]`)?.focus());
  }

  /** A row the keyboard focuses (Tab, or the keys above) is the selection, and its block is where ← → and n go from: a
   *  goal is selected, an event (which can't be) leaves nothing selected, so x acts on no goal out of sight, and ↑ ↓ go
   *  from its place (step). Not a row a pointer focuses: a click selects by itself, a Ctrl/Cmd-click adds to the
   *  selection instead. */
  function focusedRow(e: FocusEvent, i: number, goal: Goal | null) {
    if (!(e.currentTarget as HTMLElement).matches(':focus-visible')) return;
    focusIdx = i;
    if (board.selected !== (goal?.id ?? null)) [board.multi, board.selected] = [[], goal?.id ?? null];
  }

  function capture(i: number) {
    focusIdx = i;
    reach(i);
    capturing = stopKey(stops[i]);
    blockEls[i]?.scrollIntoView({ block: 'nearest' });
  }

  /** A day's heading opens Day focus on that day. Focus first: leaving Week focus for Day shows today when it's among
   *  the seven (board.setFocus), and then the day asked for. */
  function openDay(d: string) {
    showFocus('day');
    board.goTo('day', d);
  }

  /** A click opens the goal's details; Ctrl/Cmd-click builds a multi-selection, as in the board's columns. */
  function pick(goal: Goal, e: MouseEvent) {
    if (e.metaKey || e.ctrlKey) return board.pickMore(goal.id);
    board.multi = [];
    board.selected = goal.id;
    board.details = goal.id;
  }

  onMount(() => {
    const byKey = (f: () => void) => () => { keyed = true; f(); };
    const unbind = bind({
      colPrev: byKey(() => focusBlock(focused - 1)),
      colNext: byKey(() => focusBlock(focused + 1)),
      selPrev: byKey(() => step(-1)),
      selNext: byKey(() => step(1)),
      periodPrev: () => board.pageFocus(-1),
      periodNext: () => board.pageFocus(1),
      new: byKey(() => capture(focused)),
      // No inline rename in these rows: Enter opens the details, as on Day's time blocks.
      rename: () => (board.selected && goalsAt.some((list) => list.some((g) => g.id === board.selected)) ? void (board.details = board.selected) : false),
    }, { priority: 1 });
    // A goal dropped anywhere folds the peeking list (docs/UI.md, Calendar); the drop zones do the moving.
    const unmonitor = monitorForElements({ canMonitor: ({ source }) => isGoalDrag(source.data), onDrop: () => (board.calendarOpen = false) });
    return () => { unbind(); unmonitor(); };
  });

  // Calm motion: a block fades in, a few pixels up, the first time it scrolls into view, and never again while
  // Week focus is open, paging back to it included. Under prefers-reduced-motion nothing moves at all.
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const seen = new Set<string>();
  function reveal(el: HTMLElement, key: string) {
    if (reduced || seen.has(key)) return;
    el.dataset.reveal = 'waiting';
    const io = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      seen.add(key);
      delete el.dataset.reveal;
      io.disconnect();
    });
    io.observe(el);
    return { destroy: () => io.disconnect() };
  }

  const dayName = (d: string) => new Intl.DateTimeFormat('en-GB', { weekday: 'short', timeZone: 'UTC' }).format(Date.parse(d));
  const goalTags = (g: Goal) => tagStore.ordered(g.tags).map((t) => ({ key: tagKey(t), name: tagStore.display(t), badge: tagStore.badgeOf(t) }));
</script>

{#snippet tags(list: { key: string; name: string; badge: string | null }[])}
  <span class="tags">{#each list as t (t.key)}<span class="tag" data-badge={t.badge}>#{t.name}</span>{/each}</span>
{/snippet}

<!-- A goal's row: in a day, its time, title and tags; in the list (week set), its title and tags over its week. A button:
     Enter, Space or a click opens the details, right-click the actions; it drags onto a day. aria-current marks the
     selected goal; a goal picked beside it (Ctrl/Cmd-click) and a done one say so in words. -->
{#snippet goalLine(goal: Goal, week: string | null, i: number)}
  <li><button type="button" class="row" class:selected={board.selected === goal.id} class:picked={board.multi.includes(goal.id)} class:done={!!goal.done_date}
    class:dragging={dragged === goal.id} class:waiting={outbox.has(goal.id)} aria-current={board.selected === goal.id ? 'true' : undefined}
    data-goal={goal.id} use:goalRow={{ id: goal.id, target: null, onDragging: (d) => (dragged = d ? goal.id : null) }}
    onfocus={(e) => focusedRow(e, i, goal)} onclick={(e) => pick(goal, e)}
    oncontextmenu={(e) => { e.preventDefault(); board.selected = goal.id; board.openMenu(goal.id, { x: e.clientX, y: e.clientY }); }}>
    {#if !week}<span class="time">{timeRange(goal.start_time, goal.end_time)}</span>{/if}
    {#if outbox.has(goal.id)}<span class="sr-only">Waiting to sync: </span>{/if}
    <span class="title">{pullTags(goal.title).title}</span>
    {#if goal.done_date}<span class="sr-only">, done</span>{/if}
    {#if board.multi.includes(goal.id)}<span class="sr-only">, picked</span>{/if}
    {@render tags(goalTags(goal))}
    {#if week}<span class="sub">Week {isoWeek(week)}<span class="hint">{' · drag onto the day'}</span></span>{/if}
  </button></li>
{/snippet}

{#snippet stopBlock(s: (typeof stops)[number], i: number)}
  {@const key = stopKey(s)}
  {@const goals = goalsAt[i]}
  {@const lines = linesAt[i]}
  {@const tone = s.kind === 'day' ? dayTone(s.date, today) : 'week'}
  {@const said = s.kind === 'day' ? calendarNote(s.date, !lines.length) : null}
  <li use:reveal={key} data-stop={key}>
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <section class="block {tone}" class:focused={focused === i} class:over={dropOver === key} bind:this={blockEls[i]}
      onpointerdown={() => { focusIdx = i; keyed = false; }}
      use:dropZone={{ data: s.kind === 'week' ? { kind: 'slot', horizon: 'week', period_start: s.start } : { kind: 'slot', horizon: 'day', period_start: s.date },
                      onOver: (v) => (dropOver = v ? key : dropOver === key ? null : dropOver) }}>
      {#if s.kind === 'day'}
        <header>
          <!-- The day's heading opens Day on it. -->
          <h2><button class="open" aria-current={tone === 'today' ? 'date' : undefined} aria-label="Open Day focus on {periodLabel('day', s.date)}"
            title="Open Day focus on {periodLabel('day', s.date)}" onclick={() => openDay(s.date)}>{tone === 'today' ? `Today · ${periodLabel('day', s.date)}` : periodLabel('day', s.date)}</button></h2>
          {#if capturing !== key}
            <button class="add" aria-label="New goal on {periodLabel('day', s.date)}" title="New goal (n)" onclick={() => capture(i)}><Icon name="plus" size={15} /></button>
          {/if}
        </header>
      {/if}
      {#if said}<p class="note" class:warn={said.warn}>{said.text}</p>{/if}
      <!-- role: list-style none drops the list from Safari's accessibility tree -->
      <ul class="list" role="list" aria-label="{s.kind === 'day' ? dayName(s.date) : `Week ${isoWeek(s.start)}`} goals">
        {#if s.kind === 'week'}
          {#each goals as goal (goal.id)}{@render goalLine(goal, s.start, i)}{/each}
        {:else}
          {#each lines as line (line.kind === 'goal' ? line.goal.id : `e${line.placed.event.id}`)}
            {#if line.kind === 'goal'}
              {@render goalLine(line.goal, null, i)}
            {:else}
              {@const p = line.placed}
              {@const time = eventTime(p.event, p.start, p.end) || 'All day'}
              <li><button type="button" class="row" class:past={eventOver(s.date, p)} data-event={p.event.id}
                aria-label="{p.event.title}, {time}, {p.event.calendar}" onfocus={(e) => focusedRow(e, i, null)} onclick={() => (board.eventDetails = p.event.id)}>
                <span class="time">{time}</span>
                <span class="title">{p.event.title}</span>
                {@render tags(eventBadges(p.event).map((t) => ({ key: t.key, name: t.display, badge: t.badge })))}
              </button></li>
            {/if}
          {/each}
        {/if}
        {#if capturing === key}
          <li><Capture horizon={s.kind} periodStart={s.kind === 'week' ? s.start : s.date} onClose={() => (capturing = null)} /></li>
        {/if}
      </ul>
      {#if s.kind === 'day' && !lines.length && !said && capturing !== key}<p class="empty">Nothing planned</p>{/if}
    </section>
  </li>
{/snippet}

<div class="cal" class:keyed bind:this={root}>
<ListPane title="Calendar" count={weekGoals} countLabel="{weekGoals} unplanned" peek bind:open={board.calendarOpen} bind:narrow>
  {#snippet meta()}{metaLine}{/snippet}
  {#snippet column()}
    <FocusHeader horizon="week" />
    <h2 class="label unplanned">Unplanned · {weekGoals}</h2>
    <!-- role: list-style none drops the list from Safari's accessibility tree -->
    <ol class="weeks" role="list" aria-label="Unplanned">
      {#each stops as s, i (stopKey(s))}{#if s.kind === 'week'}{@render stopBlock(s, i)}{/if}{/each}
    </ol>
  {/snippet}
  {#snippet detail()}
    <!-- The days scroll inside themselves: the page never does. -->
    <div class="scroller" bind:this={scroller}>
      <ol class="days" role="list">
        {#each stops as s, i (stopKey(s))}{#if s.kind === 'day'}{@render stopBlock(s, i)}{/if}{/each}
      </ol>
    </div>
  {/snippet}
</ListPane>
</div>

<style>
  /* The frame, the list's title and its fold are ListPane's. */
  .cal { flex: 1; min-height: 0; display: flex; }
  .cal > :global(*) { flex: 1; min-width: 0; }
  ol, .list { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; }
  ol > li { transition: opacity 200ms var(--ease), transform 200ms var(--ease); }
  /* set and cleared by reveal(), so Svelte can't see it */
  ol > li:global([data-reveal='waiting']) { opacity: 0; transform: translateY(6px); }
  .unplanned { margin: 0 0 var(--s1); }

  /* The days, on --surface, one column at reading width (rule 24): a heading per day, a thin rule between them, plain
     rows. Room at the end for the overlay. */
  .scroller { min-height: 0; overflow-y: auto; overscroll-behavior: contain; background: var(--surface); padding: var(--s5) var(--s5) calc(2 * var(--s7)); }
  .days { max-width: 720px; margin: 0 auto; }
  .days > li + li { border-top: 1px solid var(--line); }

  .block { position: relative; min-width: 0; display: flex; flex-direction: column; border-radius: var(--radius); }
  .days .block { padding: var(--s4) 0; }
  .days > li:first-child .block { padding-top: 0; }
  /* A drop's target, tinted a little past its rows. */
  .block.over { background: var(--accent-soft); box-shadow: 0 0 0 var(--s2) var(--accent-soft); }
  .keyed .block.focused::before { content: ''; position: absolute; left: calc(-1 * var(--s3)); top: var(--s2); bottom: var(--s2); width: 2px; border-radius: 1px; background: var(--accent); }
  .weeks .block.focused::before { top: 0; bottom: 0; }
  /* A week with no goals stays a drop target a row high, empty at rest: a day's goal can always go back to its week. */
  .weeks .block { min-height: var(--row-h); }
  header { display: flex; align-items: center; gap: var(--s2); margin-bottom: var(--s2); }
  header h2 { margin: 0; font-size: var(--fs-md); font-weight: 600; }
  .open { padding: 0; border: 0; background: none; color: var(--ink); font: inherit; text-align: left; }
  .open:hover { text-decoration: underline; }
  .block.today .open { color: var(--accent); }
  .block.past .open { color: var(--ink-3); }
  /* A day's +: out of the way until the day is pointed at or the + has the keyboard; always there on a touch screen. */
  .add { margin: -4px 0 -4px auto; width: 26px; height: 26px; display: grid; place-items: center; padding: 0; border: 0; border-radius: var(--radius);
         background: none; color: var(--ink-3); opacity: 0; }
  .block:hover .add, .add:focus-visible { opacity: 1; }
  .add:hover { background: var(--hover); color: var(--ink); }
  @media (hover: none) { .add { opacity: 1; } }
  .note { margin: 0 0 var(--s1); font-size: var(--fs-sm); color: var(--ink-3); }
  .note.warn { color: var(--warn); }
  .empty { margin: 0; color: var(--ink-3); }
  .list > li { display: flex; flex-direction: column; } /* its row as wide as the list, as if it were in it directly */

  /* A row: the time (mono, a fixed column), the title, the tags at the right. Pulled out by its padding, so its text
     lines up with the headings and its hover and selection have room. */
  .row { display: grid; grid-template-columns: 88px minmax(0, 1fr) auto; align-items: baseline; column-gap: var(--s4);
         margin: 0 calc(-1 * var(--s2)); padding: 3px var(--s2); border: 0; border-radius: var(--radius); background: none;
         color: inherit; font: inherit; text-align: left; cursor: pointer; user-select: none; outline: none; }
  /* Every row is a Tab stop: its ring from the keyboard (WCAG 2.4.7), none from a click. */
  .row:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .row:hover { background: var(--hover); }
  .row.selected, .row.picked { background: var(--accent-soft); box-shadow: inset 2px 0 0 var(--accent); }
  .row.picked:not(.selected) { box-shadow: none; }
  .row.dragging { opacity: 0.35; }
  .time { font-family: var(--mono); font-size: var(--fs-sm); color: var(--ink-3); white-space: nowrap; }
  .title { overflow-wrap: anywhere; }
  .tags { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 0 6px; font-size: var(--fs-sm); }
  .tag { color: color-mix(in srgb, var(--b) 70%, var(--ink)); }
  /* Over (an event) or done (a goal), as on Day: faded to --ink-3, never struck through; the time is already. */
  .row.past :is(.title, .tag), .row.done :is(.title, .tag) { color: var(--ink-3); }
  /* On the selection's tint --ink-3 at this size falls under 4.5:1 (contrast.test.ts): a step darker there. */
  .row:is(.selected, .picked) :is(.time, .sub), .row:is(.selected, .picked):is(.done, .past) :is(.title, .tag) { color: var(--ink-2); }

  /* The list's rows: the title and tags, the week below. */
  .weeks .row { grid-template-columns: minmax(0, 1fr) auto; row-gap: 2px; padding-top: 10px; padding-bottom: 10px; }
  .weeks .title { font-weight: 500; }
  .sub { grid-column: 1 / -1; font-size: var(--fs-sm); color: var(--ink-3); }

  @media (max-width: 760px) {
    .scroller { padding-left: var(--s3); padding-right: var(--s3); }
    .row { column-gap: var(--s3); }
    .add { width: 36px; height: 36px; margin: -9px -5px -9px auto; }
    .hint { display: none; } /* a phone's list covers the days it says to drag onto */
  }
</style>
