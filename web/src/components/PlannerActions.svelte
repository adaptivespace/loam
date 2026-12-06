<script lang="ts">
  // The planner's action overlay (docs/UI.md: Horizons, Calendar): on Horizons, + New goal opens capture in Today when a
  // mouse clicks it (the owner's call: a mouse on its way down to the overlay passes over other columns, which the active
  // column follows, so "the column you're in" would be wherever the pointer crossed last); from the keyboard, a finger or
  // a phone, in the active column, as `n` does. Either way that column becomes the active one, as a click in a column's
  // empty space makes it. In Calendar (focus mode), + New event, when a calendar takes writes, on the day its header's
  // button used (the Day's, or today in a Week that holds it). Filter below, filled while a filter is on and saying what
  // it hides, as it must be impossible to miss. Help is the left bar's, a phone's top right's (rule 17).
  import { board } from '../lib/board.svelte';
  import { connection } from '../lib/connection.svelte';
  import { events } from '../lib/events.svelte';
  import { filter, filterLabel } from '../lib/filter.svelte';
  import { HORIZONS } from '../lib/periods';
  import { tagStore } from '../lib/tagstore.svelte';
  import { viewOf } from '../lib/view.svelte';
  import ActionOverlay, { type Create, type Tool } from './ActionOverlay.svelte';
  import FilterPopover from './FilterPopover.svelte';

  const counts = $derived.by(() => {
    if (!filter.active) return { shown: 0, hidden: 0 };
    const views = HORIZONS.map(viewOf);
    return { shown: views.reduce((n, v) => n + v.shown, 0), hidden: views.reduce((n, v) => n + v.hidden, 0) };
  });
  const label = $derived(filterLabel(filter.chips, filter.text, (k) => tagStore.display(k)));

  const eventDay = $derived.by(() => {
    const start = board.periods.day!, today = board.today();
    return board.focus === 'week' && board.focusWeek.includes(today) ? today : start;
  });
  const create = $derived<Create | undefined>(
    board.focus
      ? events.writableCalendars.length ? { label: 'New event', onclick: () => (board.newEvent = { day: eventDay }), off: connection.online ? undefined : 'Needs a connection' } : undefined
      : { label: 'New goal', onclick: (e) => { const h = byMouse(e) ? 'day' : board.col; board.setCol(h); board.capture = h; } },
  );
  /** A click a mouse made, not Enter or Space on the button (detail 0) nor a finger or pen: by its pointer type where the
   *  browser gives one, else by whether the screen has hover at all. */
  function byMouse(e: MouseEvent): boolean {
    if (e.detail === 0) return false;
    const type = (e as PointerEvent).pointerType;
    return type ? type === 'mouse' : matchMedia('(hover: hover)').matches;
  }
  const toggleFilter = () => (board.filterOpen = !board.filterOpen);
  const tools = $derived<Tool[]>([
    { label: filter.active ? `Filter: ${label}, ${counts.hidden} hidden` : 'Filter by tag', icon: 'filter', tip: 'Filter by tag · / or 0–9',
      onclick: toggleFilter, on: filter.active, pill: filter.active ? `${label} · ${counts.hidden} hidden` : undefined, expanded: board.filterOpen, toggle: true },
  ]);
</script>

<ActionOverlay {create} {tools} label="Quick actions">
  {#snippet above()}{#if board.filterOpen}<FilterPopover {counts} />{/if}{/snippet}
</ActionOverlay>
