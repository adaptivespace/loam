<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { edit } from '../lib/actions';
  import { board } from '../lib/board.svelte';
  import { goalRow, type DropData, type Instruction } from '../lib/dnd';
  import { events } from '../lib/events.svelte';
  import { pickupLabel } from '../lib/agents';
  import { dateIn, shortPeriod, timeIn, timeRange } from '../lib/format';
  import { outbox } from '../lib/outbox.svelte';
  import type { Horizon } from '../lib/periods';
  import { store, type Goal } from '../lib/store.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { pullTags, tagKey } from '../lib/tags';
  import type { Row } from '../lib/tree';
  import Icon from './Icon.svelte';

  /** row: where it sits in a column's tree, and col: that column (both absent in the flat focus modes). compact: one
   *  line, for a done agent task in the Day column (lib/agentdone); renaming shows the full row for the input. stop: a
   *  row in a plain list of buttons (the Calendar's Day, docs/UI.md rule 19), not an option in a listbox: its title
   *  is a button and a Tab stop, and the keyboard's focus there selects the goal. Horizons' columns keep the listbox. */
  let { goal, target, showTime = false, row = null, col = null, compact = false, stop = false }: {
    goal: Goal; target: DropData | null; showTime?: boolean; row?: Row | null; col?: Horizon | null; compact?: boolean; stop?: boolean;
  } = $props();
  let dragging = $state(false);
  let edge = $state<'top' | 'bottom' | Instruction>(null);
  let draft = $state('');
  let input: HTMLInputElement | undefined = $state();
  let el: HTMLElement | undefined = $state();

  const selected = $derived(board.selected === goal.id);
  /** A change to it waits in the outbox: "saving", until the server has it. */
  const waiting = $derived(outbox.has(goal.id));
  const picked = $derived(board.multi.includes(goal.id));
  const editing = $derived(board.editing === goal.id);
  const oneLine = $derived(compact && !editing);
  const depth = $derived(row?.depth ?? 0);
  const time = $derived(timeRange(goal.start_time, goal.end_time));
  const progress = $derived(store.progressOf(goal, board.today()));
  // #tags show once, as tags: a title that still has them (older goals, agents, renames) reads without them.
  const shownTitle = $derived(pullTags(goal.title).title);
  const tags = $derived(tagStore.ordered(goal.tags));
  // Under a parent, a goal of another horizon shows where it lives; at the top of its own column, its parent.
  const pill = $derived(depth > 0 && goal.horizon ? shortPeriod(goal.horizon, goal.period_start) : '');
  const crumb = $derived(depth === 0 && goal.parent_id ? (store.goals[goal.parent_id]?.title ?? goal.parent?.title ?? '') : '');
  const open = $derived(!!board.open[goal.id]);
  const linkedEvent = $derived(events.linkedTo(goal.id)[0]);
  const nowIso = $derived(new Date(board.now).toISOString());
  // "@assistant · 14:00" until a timed goal reaches its agent's inbox.
  const pickup = $derived(goal.assignee ? pickupLabel(goal, `${dateIn(nowIso, board.tz)} ${timeIn(nowIso, board.tz)}`) : '');

  $effect(() => {
    if (editing) {
      draft = untrack(() => goal.title); // goal is a live prop: a refresh must not reset the draft
      queueMicrotask(() => input?.select());
    }
  });
  $effect(() => {
    if ((selected || board.flash === goal.id) && !editing) el?.scrollIntoView({ block: 'nearest' });
  });

  function commit() {
    if (board.editing !== goal.id) return;
    stopEditing();
    if (draft.trim() && draft !== goal.title) void edit(goal.id, { title: draft }, el ?? null);
  }

  /** Ends the rename. With stop, the focus the input had goes back to the title's button, not to the page; only if it
   *  did fall to the page: a repeating goal's scope prompt (edit) takes it on purpose. */
  function stopEditing() {
    const had = stop && document.activeElement === input;
    board.editing = null;
    if (had) void tick().then(() => (!document.activeElement || document.activeElement === document.body) && el?.querySelector<HTMLElement>('.name')?.focus());
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Enter') { e.preventDefault(); commit(); }
    if (e.key === 'Escape') { e.preventDefault(); stopEditing(); }
  }

  function click(e: MouseEvent) {
    if (e.metaKey || e.ctrlKey) { // build a multi-selection, starting from the selected goal
      board.pickMore(goal.id);
      if (col) board.col = col;
      return;
    }
    board.multi = [];
    board.selected = goal.id;
    if (col) board.col = col; // the keyboard now works in the column you clicked in
    if (!editing) board.details = goal.id;
  }

  /** stop: the title focused from the keyboard (Tab, or ↑ ↓ taking the focus along) selects the goal; a click selects by
   *  itself, and a Ctrl/Cmd-click adds to the selection instead. */
  function keyFocus(e: FocusEvent) {
    if ((e.currentTarget as HTMLElement).matches(':focus-visible') && board.selected !== goal.id) [board.multi, board.selected] = [[], goal.id];
  }
</script>

<!-- In Horizons an option of its column's listbox; with stop, a plain container whose title is the button. -->
<!-- svelte-ignore a11y_click_events_have_key_events -->
<div
  bind:this={el}
  class="row"
  class:selected
  class:picked
  class:done={!!goal.done_date}
  class:dragging
  class:dim={row?.dim}
  class:skipped={goal.skipped}
  class:flash={board.flash === goal.id}
  class:compact={oneLine}
  class:waiting
  {...(stop ? {} : { role: 'option', tabindex: -1, 'aria-selected': selected || picked })}
  data-goal={goal.id}
  data-edge={edge}
  style:--depth={depth}
  use:goalRow={{
    id: goal.id, target, depth,
    canNest: row && !goal.recurring ? (source) => store.canNest(source, goal.id, board.today()) : undefined,
    onDragging: (d) => (dragging = d), onEdge: (e) => (edge = e as typeof edge),
  }}
  onclick={click}
  oncontextmenu={(e) => {
    e.preventDefault();
    board.selected = goal.id;
    board.openMenu(goal.id, { x: e.clientX, y: e.clientY });
  }}
>
  <!-- A caret, or the room for one: every row keeps the gap, so the circle sits on one x everywhere, level with
       an event row's calendar icon. -->
  {#if oneLine}
    <!-- One line: the tick (no button: the details, the menu and x reopen it), the time, the title, its comments, its
         parent and, at the right, the agent, read as "Done by" since the tick is only drawn. Tags, the repeat, notes and
         linked-event glyphs and the @agent badge are in the details. -->
    <span class="caret-gap" aria-hidden="true"></span>
    <span class="tick" aria-hidden="true"><svg viewBox="0 0 16 16"><path d="M4.5 8.3l2.2 2.2 4.8-5" /></svg></span>
    {#if goal.start_time}<span class="time">{goal.start_time}</span>{/if}
    <span class="title" title={shownTitle}>{shownTitle}</span>
    {#if goal.comment_count}<span class="glyph" title="{goal.comment_count} comment{goal.comment_count === 1 ? '' : 's'}"><Icon name="comment" size={13} />{goal.comment_count}</span>{/if}
    <span class="spacer"></span>
    {#if crumb}<span class="crumb" title="Subgoal of “{crumb}”">↑ {crumb}</span>{/if}
    <span class="agent" title="Done by {goal.assignee}"><span class="sr-only">{'Done by '}</span>{goal.assignee}</span>
  {:else}
  {#if row?.hasKids}
    <button class="caret" class:expanded={open} aria-label={open ? 'Collapse subgoals' : 'Expand subgoals'}
      onclick={(e) => { e.stopPropagation(); board.setOpen(goal.id, !open); }}><Icon name="caret" size={14} /></button>
  {:else}
    <span class="caret-gap" aria-hidden="true"></span>
  {/if}
  <button
    class="check"
    style:--c={goal.color ?? 'var(--ink-3)'}
    class:colored={!!goal.color}
    aria-label={goal.done_date ? 'Mark not done' : 'Mark done'}
    onclick={(e) => { e.stopPropagation(); store.toggleDone(goal.id, board.today()); }}
  >
    <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 8.3l2.2 2.2 4.8-5" /></svg>
  </button>
  <div class="main">
    {#if waiting && !stop}<span class="sr-only">Waiting to sync: </span>{/if}
    {#if crumb}<span class="crumb" title="Subgoal of “{crumb}”">↑ {crumb}</span>{/if}
    {#if editing}
      <input bind:this={input} bind:value={draft} class="rename" onkeydown={onKey} onblur={commit} aria-label="Goal title" />
    {:else}
      <!-- The time is a line of its own, outside the title, so a done row's fade leaves it alone. -->
      {#if showTime && time}<span class="time">{time}</span>{/if}
      <!-- stop: the title is the row's button, its glyphs beside it (a button holds none); it says what the row shows. -->
      <span class="title">{#if stop}<button type="button" class="name" aria-current={selected ? 'true' : undefined} onfocus={keyFocus}>{#if waiting}<span class="sr-only">Waiting to sync: </span>{/if}{shownTitle}{#if goal.done_date}<span class="sr-only">, done</span>{/if}{#if picked}<span class="sr-only">, picked</span>{/if}</button>{:else}{shownTitle}{/if}{#if goal.recurring}<span class="glyph" title="Repeats">↻</span>{/if}{#if linkedEvent}<button class="glyph linked" title="Linked to “{linkedEvent.title}” in {linkedEvent.calendar}" aria-label="Open the linked event" onclick={(e) => { e.stopPropagation(); board.eventDetails = linkedEvent.id; }}><Icon name="calendar" size={13} /></button>{/if}{#if goal.notes_md.trim()}<span class="glyph" title="Has notes"><Icon name="notes" size={13} /></span>{/if}{#if goal.comment_count}<span class="glyph" title="{goal.comment_count} comment{goal.comment_count === 1 ? '' : 's'}"><Icon name="comment" size={13} />{goal.comment_count}</span>{/if}</span>
    {/if}
    {#if pill || goal.tags.length || progress.total || goal.assignee || goal.private}
      <span class="meta">
        {#if progress.total}<span class="progress" title="{progress.done} of {progress.total} subgoals done">{progress.done}/{progress.total}{#if row?.hiddenKids} · {row.hiddenKids} hidden{/if}</span>{/if}
        {#if pill}<span class="pill" title="Planned for {pill}">{pill}</span>{/if}
        {#if goal.private}<span class="private" title="#private: hidden from every agent below private">#private</span>{/if}
        {#if goal.assignee}<span class="assignee" title="Assigned to {goal.assignee}{pickup ? `, who gets it at ${pickup}` : ''}">@{goal.assignee}{#if pickup} · {pickup}{/if}</span>{/if}
        {#each tags as t (tagKey(t))}<span class="tag" data-badge={tagStore.badgeOf(t)}>#{tagStore.display(t)}</span>{/each}
      </span>
    {/if}
  </div>
  <button
    class="open"
    aria-label="Actions"
    aria-haspopup="menu"
    aria-expanded={board.menu?.id === goal.id}
    title="Actions"
    onclick={(e) => { e.stopPropagation(); board.selected = goal.id; board.openMenu(goal.id, e.currentTarget); }}
  ><Icon name="more" size={16} /></button>
  {/if}
</div>

<style>
  .row {
    position: relative; cursor: pointer; flex: none; /* a long list scrolls: with an explicit min-height a row would otherwise shrink to it and its tag line overlap the next row */
    display: flex; align-items: flex-start; gap: var(--s2);
    min-height: var(--row-h); padding: 6px var(--s2) 6px calc(var(--s2) + var(--depth) * 16px);
    border-radius: var(--radius);
    user-select: none;
    outline: none;
  }
  .row:hover { background: var(--hover); }
  .row.selected, .row.picked { background: var(--accent-soft); box-shadow: inset 2px 0 0 var(--accent); }
  .row.picked:not(.selected) { box-shadow: none; }
  .row.dragging { opacity: 0.35; }
  .row.dim > :not(.open) { opacity: 0.45; }
  .row.skipped .title { text-decoration: line-through; color: var(--ink-3); }
  .row.flash { animation: flash 1.6s var(--ease); }
  @keyframes flash { 0%, 40% { background: var(--accent-soft); box-shadow: 0 0 0 2px var(--accent); } }
  .row[data-edge='top']::before, .row[data-edge='bottom']::before {
    content: ''; position: absolute; left: calc(var(--s2) + var(--depth) * 16px); right: var(--s2); height: 2px; border-radius: 1px; background: var(--accent);
  }
  .row[data-edge='top']::before { top: -1.5px; }
  .row[data-edge='bottom']::before { bottom: -1.5px; }
  /* Nesting: the row is outlined and the line moves one level in; red when it would be too deep. */
  .row[data-edge='child'], .row[data-edge='blocked'] { box-shadow: inset 0 0 0 1.5px var(--accent); }
  .row[data-edge='child']::after, .row[data-edge='blocked']::after {
    content: ''; position: absolute; left: calc(var(--s2) + (var(--depth) + 1) * 16px + 24px); right: var(--s2); bottom: -1.5px; height: 2px; border-radius: 1px; background: var(--accent);
  }
  .row[data-edge='blocked'] { box-shadow: inset 0 0 0 1.5px var(--danger); cursor: not-allowed; }
  .row[data-edge='blocked']::after { background: var(--danger); }
  .caret, .caret-gap { flex: none; width: 14px; height: 18px; margin: 0 -4px 0 -2px; }
  .caret { display: grid; place-items: center; padding: 0; border: 0; border-radius: 3px; background: none; color: var(--ink-3); }
  .caret :global(svg) { transition: transform 120ms var(--ease); }
  .caret.expanded :global(svg) { transform: rotate(90deg); }
  .caret:hover { color: var(--ink); background: var(--hover); }
  .check {
    flex: none; width: 16px; height: 16px; margin-top: 1px; padding: 0;
    border: 1.5px solid var(--c); border-radius: 50%; background: transparent;
    display: grid; place-items: center;
  }
  .check.colored { background: color-mix(in srgb, var(--c) 14%, transparent); }
  .check svg { width: 12px; height: 12px; opacity: 0; }
  .check path { fill: none; stroke: var(--surface); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
  .check:hover svg { opacity: 0.6; }
  .check:hover path { stroke: var(--c); }
  .done .check { background: var(--c); }
  .done .check svg { opacity: 1; }
  .done .check:hover path { stroke: var(--surface); }
  .main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .title { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
  /* stop: the title's button reads as the title; its focus ring is the row's, as a button row's (WCAG 2.4.7). */
  .name { padding: 0; border: 0; background: none; text-align: left; white-space: inherit; overflow-wrap: inherit; outline: none; }
  .row:has(.name:focus-visible) { outline: 2px solid var(--accent); outline-offset: -2px; }
  .crumb { font-size: var(--fs-xs); color: var(--ink-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .glyph { display: inline-flex; align-items: center; gap: 2px; margin-left: 6px; color: var(--ink-3); vertical-align: -2px; font-size: var(--fs-xs); }
  button.glyph { border: 0; background: none; padding: 0; border-radius: 3px; cursor: pointer; }
  button.glyph:hover { color: var(--accent); }
  .meta { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; font-size: var(--fs-xs); color: var(--ink-3); }
  .progress { font-variant-numeric: tabular-nums; }
  .pill { padding: 0 5px; border: 1px solid var(--line-strong); border-radius: 8px; line-height: 15px; color: var(--ink-2); }
  /* Every tag, as #name in its colour; a touch of ink keeps the light badge colours readable at this size. */
  .tag { line-height: 15px; font-weight: 500; color: color-mix(in srgb, var(--b) 70%, var(--ink)); }
  /* Styled like a comment's author badge: the agent it's assigned to. */
  .private { padding: 0 5px; border-radius: 8px; border: 1px solid var(--line); color: var(--ink-2); font-weight: 600; line-height: 13px; }
  .assignee { padding: 0 5px; border-radius: 8px; background: var(--hover); color: var(--ink-2); font-weight: 600; line-height: 15px; }
  .open { flex: none; width: 24px; height: 22px; margin: -2px -4px -2px 0; display: grid; place-items: center; border: 0; border-radius: 4px; background: none; color: var(--ink-3); opacity: 0; }
  .row:hover .open, .open:focus-visible, .open[aria-expanded='true'] { opacity: 1; }
  .open:hover { background: var(--hover); color: var(--ink); }
  @media (hover: none) { .open { opacity: 1; } }
  /* Done reads as faded grey, never struck through: the title stays easy to read back. */
  .done .title { color: var(--ink-3); }
  .done .meta { opacity: 0.6; }
  /* A timed row is three lines: the time, the title under it, then the tags. */
  .time { font-family: var(--mono); font-size: var(--fs-xs); color: var(--ink-2); white-space: nowrap; }
  /* One line (compact): about 30px, the dimmed inks, the title cut short with an ellipsis. */
  .row.compact { align-items: center; height: var(--row-h); padding-top: 0; padding-bottom: 0; color: var(--ink-2); }
  .compact .tick { flex: none; width: 16px; height: 16px; border-radius: 50%; background: var(--ink-3); opacity: 0.7; display: grid; place-items: center; }
  .compact .tick svg { width: 12px; height: 12px; }
  .compact .tick path { fill: none; stroke: var(--surface); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
  .compact .time { flex: none; color: var(--ink-3); }
  .compact .title { flex: 0 1 auto; color: var(--ink-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .compact .glyph { flex: none; margin-left: 0; vertical-align: 0; }
  .compact .spacer { flex: 1; }
  .compact .agent { flex: none; max-width: 40%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-xs); color: var(--ink-3); }
  .compact .crumb { flex: 0 1 auto; min-width: 0; max-width: 30%; }
  /* On the selection's tint --ink-3 at this size falls under 4.5:1 (contrast.test.ts): a step darker there. */
  .row.compact.selected :is(.time, .agent, .crumb), .row.compact.picked :is(.time, .agent, .crumb) { color: var(--ink-2); }
  .rename {
    min-width: 0; margin: -3px -4px; padding: 2px 4px; height: 24px;
    border: 0; border-radius: 4px; background: var(--surface); box-shadow: 0 0 0 1.5px var(--accent); outline: none;
  }
</style>
