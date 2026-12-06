<script lang="ts">
  import { monitorForElements } from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
  import { onMount } from 'svelte';
  import { moveTo, remove, toggleDone } from '../lib/actions';
  import { board, showFocus } from '../lib/board.svelte';
  import { edgeOf, instructionOf, isGoalDrag, type DropData } from '../lib/dnd';
  import { events } from '../lib/events.svelte';
  import { filter } from '../lib/filter.svelte';
  import { HORIZON_NAMES } from '../lib/format';
  import { bind } from '../lib/keys';
  import { HORIZONS, shift, type Horizon } from '../lib/periods';
  import { MAX_DEPTH, PALETTE, store, type Anchor, type Goal, type MoveOpts } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { viewOf } from '../lib/view.svelte';
  import Column from './Column.svelte';
  import DayFocus from './DayFocus.svelte';
  import EventDetails from './EventDetails.svelte';
  import GoalDetails from './GoalDetails.svelte';
  import LinkPicker from './LinkPicker.svelte';
  import GoalMenu from './GoalMenu.svelte';
  import MovePicker from './MovePicker.svelte';
  import NewEvent from './NewEvent.svelte';
  import ScopePrompt from './ScopePrompt.svelte';
  import SelectionBar from './SelectionBar.svelte';
  import TagPicker from './TagPicker.svelte';
  import WeekFocus from './WeekFocus.svelte';

  const rowsOf = (h: Horizon) => viewOf(h).rows;
  const listOf = (h: Horizon) => rowsOf(h).map((r) => r.goal);
  const selectedGoal = $derived(board.selected ? store.goals[board.selected] : undefined);
  const today = () => board.today();

  // On a phone the column that comes in slides from the side it's on: a later horizon from the right.
  // Set where a change starts (keys, swipe, tabs), and spent once the slide has run, so a column shown again
  // for another reason (leaving focus mode, a resize) doesn't slide in from a stale side.
  let colDir = $state(0);
  function toColumn(h: Horizon) {
    colDir = Math.sign(HORIZONS.indexOf(h) - HORIZONS.indexOf(board.col));
    board.col = h;
  }

  function stepColumn(delta: number) {
    const i = Math.min(HORIZONS.length - 1, Math.max(0, HORIZONS.indexOf(board.col) + delta));
    toColumn(HORIZONS[i]);
    board.multi = [];
    board.selected = listOf(board.col)[0]?.id ?? null;
  }

  function stepSelection(delta: number) {
    const list = listOf(board.col);
    if (!list.length) return;
    const i = list.findIndex((g) => g.id === board.selected);
    board.multi = [];
    board.selected = list[i < 0 ? (delta > 0 ? 0 : list.length - 1) : Math.min(list.length - 1, Math.max(0, i + delta))].id;
  }

  /** Shift+↑/↓: grow the multi-selection from the selected goal. */
  function extend(delta: number) {
    const list = listOf(board.col);
    const i = list.findIndex((g) => g.id === board.selected);
    const next = list[i + delta];
    if (i < 0 || !next) return;
    board.multi = [...new Set([...(board.multi.length ? board.multi : [board.selected!]), next.id])];
    board.selected = next.id;
  }

  /** After the selected goal leaves the view, select its neighbour so the keyboard keeps flowing. */
  function selectNeighbour(id: string) {
    const list = listOf(board.col);
    const i = list.findIndex((x) => x.id === id);
    board.selected = (list[i + 1] ?? list[i - 1])?.id ?? null;
  }

  async function push(delta: -1 | 1) {
    for (const id of board.targets()) {
      const g = store.goals[id];
      if (!g?.horizon || !g.period_start) continue;
      if (id === board.selected) selectNeighbour(id);
      await moveTo(id, g.horizon, shift(g.horizon, g.period_start, delta));
    }
    board.multi = [];
  }

  function rowOfSelected() {
    const rows = rowsOf(board.col);
    const i = rows.findIndex((r) => r.goal.id === board.selected);
    return { rows, i, row: rows[i] };
  }

  /** Tab: become the last subgoal of the sibling above (a checklist item). */
  function indent() {
    const { rows, i, row } = rowOfSelected();
    if (!row) return false;
    let j = i - 1;
    while (j >= 0 && rows[j].depth > row.depth) j--;
    const above = j >= 0 && rows[j].depth === row.depth ? rows[j].goal : null;
    if (!above) return void toast('Nothing above to nest it under');
    if (row.goal.recurring) return void toast('A repeating goal can’t become a checklist item');
    if (!store.canNest(row.goal.id, above.id, today())) return void toast(above.recurring ? 'A repeating goal can’t have subgoals' : `Subgoals go at most ${MAX_DEPTH} levels deep`);
    board.setOpen(above.id, true);
    void moveTo(row.goal.id, null, null, {}, { parentId: above.id }, null, true);
  }

  /** Shift+Tab: up a level, right after the old parent. A checklist item reaching the top takes its slot. */
  function outdent() {
    const { rows, row } = rowOfSelected();
    if (!row) return false;
    const g = row.goal;
    if (!row.parentId) { // top of its column with a parent elsewhere: just leave that parent
      if (g.parent_id) store.move(g.id, g.horizon, g.period_start, {}, true, { parentId: null });
      return;
    }
    const parent = store.goals[row.parentId];
    const parentRow = rows.find((r) => r.goal.id === parent.id);
    const stillNested = !!parentRow?.parentId;
    const [horizon, start] = g.horizon ? [g.horizon, g.period_start] : stillNested ? [null, null] : store.effectiveSlot(parent);
    void moveTo(g.id, horizon, start, { after_id: parent.id }, { parentId: parent.parent_id }, null, true);
  }

  function reorder(delta: -1 | 1) {
    const { rows, row } = rowOfSelected();
    if (!row) return;
    const siblings = rows.filter((r) => r.parentId === row.parentId && r.depth === row.depth).map((r) => r.goal);
    store.reorder(row.goal.id, delta, siblings, row.parentId);
  }

  function newSubgoal() {
    const g = selectedGoal;
    if (!g) return;
    if (g.recurring) return void toast('A repeating goal can’t have subgoals');
    if (store.ancestors(g).length + 1 > MAX_DEPTH) return void toast(`Subgoals go at most ${MAX_DEPTH} levels deep`);
    board.setOpen(g.id, true);
    board.subCapture = g.id;
  }

  const UNDO_LABELS: Record<string, string> = { Create: 'Removed new goal', Edit: 'Undid edit', Delete: 'Restored', Move: 'Moved back' };

  onMount(() => {
    const unbind = bind({
      colPrev: () => stepColumn(-1),
      colNext: () => stepColumn(1),
      selPrev: () => stepSelection(-1),
      selNext: () => stepSelection(1),
      extendPrev: () => extend(-1),
      extendNext: () => extend(1),
      periodPrev: () => board.page(board.col, -1),
      periodNext: () => board.page(board.col, 1),
      today: () => board.toNow(),
      focus: () => {
        if (board.focus) return showFocus(null); // f is on / off; the header's Day | Week switch flips
        const h = selectedGoal?.horizon === 'day' || selectedGoal?.horizon === 'week' ? selectedGoal.horizon : board.col;
        if (h === 'day' || h === 'week') showFocus(h);
        else toast('Focus mode is for Day and Week');
      },
      escape: () => {
        if (board.eventDetails) board.eventDetails = null;
        else if (board.multi.length) board.multi = [];
        else if (board.focus) showFocus(null);
        else board.selected = null;
      },
      new: () => (board.capture = board.focus ?? board.col),
      newSub: () => newSubgoal(),
      rename: () => void (selectedGoal && !store.needsConnection(selectedGoal.id) && (board.editing = selectedGoal.id)),
      done: () => toggleDone(board.targets(), today()),
      open: () => void (selectedGoal && (board.details = selectedGoal.id)),
      menu: () => {
        const row = selectedGoal && document.querySelector(`[data-goal="${CSS.escape(selectedGoal.id)}"]`);
        if (row) board.openMenu(selectedGoal.id, row.querySelector('.open') ?? row);
      },
      color: (e) => {
        const ids = board.targets();
        if (ids.some((id) => store.needsConnection(id))) return; // one "Needs a connection", not one per goal
        for (const id of ids) store.update(id, { color: e.key === '0' ? null : PALETTE[Number(e.key) - 1] });
      },
      private: () => {
        const ids = board.targets();
        if (!ids.length || ids.some((id) => store.needsConnection(id))) return false;
        const on = !ids.every((id) => store.goals[id]?.private);
        store.markPrivate(ids, on);
        toast(on ? '#private: hidden from every agent below private, with its subgoals' : 'No longer #private: its subgoals stay #private until you unmark each');
      },
      tag: () => (board.targets().length ? void (!board.targets().some((id) => store.needsConnection(id)) && (board.tagging = board.targets())) : false),
      recur: () => {
        if (!selectedGoal) return false;
        board.details = selectedGoal.id;
        board.detailsFocus = 'repeat';
      },
      delete: () => {
        const ids = board.targets();
        if (ids.length === 1) selectNeighbour(ids[0]);
        void remove(ids);
      },
      undo: () => {
        const label = store.undo();
        toast(label ? UNDO_LABELS[label] : 'Nothing to undo');
      },
      // The Calendar (board.focus) shows no tree to nest in, and its rows are Tab stops: there Tab and Shift+Tab
      // move the focus, as anywhere else.
      indent: () => (selectedGoal && !board.focus ? indent() : false),
      outdent: () => (selectedGoal && !board.focus ? outdent() : false),
      reorderUp: () => reorder(-1),
      reorderDown: () => reorder(1),
      pushNext: () => void push(1),
      pushPrev: () => void push(-1),
      movePicker: () => void (selectedGoal && !store.needsConnection(selectedGoal.id) && (board.moving = selectedGoal.id)),
      block: () => {
        const g = selectedGoal;
        if (!g) return false;
        if (!events.timeBlock) return void toast('Pick a time-block calendar in Settings → Sources first');
        if (g.recurring) return void toast('A repeating goal can’t be blocked in your calendar');
        if (g.horizon !== 'day' || !g.start_time) return void toast('Give the goal a time first, then press b');
        if (events.linkedTo(g.id).length) return void toast('This goal is already linked to an event');
        void events.block(g);
      },
      filterAll: () => filter.key(0),
      filterChip: (e) => filter.key(Number(e.key)),
      filterFocus: () => (board.filterOpen = true),
    });

    const unmonitor = monitorForElements({
      canMonitor: ({ source }) => isGoalDrag(source.data),
      onDragStart: () => (board.dragging = true),
      onDrop: ({ source, location }) => {
        board.dragging = false;
        const id = source.data.goalId as string;
        const target = location.current.dropTargets[0];
        const g = store.goals[id];
        if (!target || !g) return;
        const d = target.data as unknown as DropData;
        const at = { x: location.current.input.clientX, y: location.current.input.clientY };
        // Out of a tree to a column's top level: it stops being a subgoal there.
        const leave: MoveOpts = source.data.nested ? { parentId: null } : {};
        board.selected = id;
        if (g.start_time && location.current.dropTargets.some((t) => t.data.kind === 'rail')) return; // DayFocus clears the time
        if (d.kind === 'goal' && d.id !== id) {
          const instruction = instructionOf(target.data);
          if (instruction === 'blocked') return void toast(nestRefusal(g, store.goals[d.id]));
          if (instruction === 'child') {
            board.setOpen(d.id, true);
            return void moveTo(id, null, null, {}, { parentId: d.id }, at, true);
          }
          const anchor: Anchor = edgeOf(target.data) === 'top' ? { before_id: d.id } : { after_id: d.id };
          if (d.parentId) { // among a parent's children: a newcomer becomes a checklist item there
            const stays = g.parent_id === d.parentId;
            if (!stays && !store.canNest(id, d.parentId, today())) return void toast(nestRefusal(g, store.goals[d.id]));
            return void moveTo(id, stays ? g.horizon : null, stays ? g.period_start : null, anchor, { parentId: d.parentId }, at, true);
          }
          return void moveTo(id, d.horizon, d.period_start, anchor, leave, at, true);
        }
        if (d.kind === 'slot') {
          const list = store.topLevel(d.horizon, d.period_start);
          if (list.at(-1)?.id !== id || source.data.nested) void moveTo(id, d.horizon, d.period_start, {}, leave, at, true);
        } else if (d.kind === 'page') {
          void moveTo(id, d.horizon, board.periods[d.horizon], {}, leave, at, true);
        }
      },
    });
    return () => { unbind(); unmonitor(); };
  });

  function nestRefusal(g: Goal, parent: Goal | undefined) {
    if (g.recurring) return 'A repeating goal can’t become a checklist item';
    if (parent?.recurring) return 'A repeating goal can’t have subgoals';
    return `Subgoals go at most ${MAX_DEPTH} levels deep`;
  }

  // Narrow screens: one column at a time, swipe to change horizon. A mostly vertical swipe is a scroll.
  let touch = { x: 0, y: 0 };
  const swipeStart = (e: TouchEvent) => (touch = { x: e.touches[0].clientX, y: e.touches[0].clientY });
  const swipeEnd = (e: TouchEvent) => {
    const dx = e.changedTouches[0].clientX - touch.x, dy = e.changedTouches[0].clientY - touch.y;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 2 * Math.abs(dy)) stepColumn(dx < 0 ? 1 : -1);
  };

</script>

<!-- Every pointer move, dialogs included, before any column sees it: columns switch only on real movement. -->
<svelte:window onpointermovecapture={(e) => board.notePointer(e)} />

<div class="shell">
  {#if !board.tipsDismissed}
    <div class="tips">
      <span><kbd>n</kbd> new goal</span>
      <span><kbd>←</kbd><kbd>→</kbd> {board.focus === 'week' ? 'blocks' : 'columns'}</span>
      <span><kbd>,</kbd><kbd>.</kbd> earlier / later</span>
      <span><kbd>o</kbd> details</span>
      <span><kbd>f</kbd> focus Day or Week</span>
      <span><kbd>Ctrl</kbd><kbd>K</kbd> search</span>
      <span><kbd>?</kbd> every shortcut</span>
      <button class="x" aria-label="Dismiss tips" onclick={() => board.dismissTips()}>×</button>
    </div>
  {/if}

  <!-- A phone's header: the horizons (from Calendar, a tap goes back to that column). Settings is at the top right,
       above it (ThemeBar). -->
  <div class="phonebar">
    <nav class="tabs" aria-label="Horizons">
      {#each HORIZONS as h}
        <button class:on={!board.focus && board.col === h} onclick={() => { if (board.focus) showFocus(null); toColumn(h); }}>{HORIZON_NAMES[h]}</button>
      {/each}
    </nav>
  </div>

  {#if board.focus === 'day'}
    <DayFocus />
  {:else if board.focus === 'week'}
    <WeekFocus />
  {:else}
    <main class="columns" style:--from="{colDir * 48}px" ontouchstart={swipeStart} ontouchend={swipeEnd} onanimationend={() => (colDir = 0)}>
      {#each HORIZONS as h (h)}
        <div class="slot" class:active={board.col === h} class:rail={board.rail(h)} class:wide={h === 'day'} data-narrow={h === 'life' ? '' : undefined}>
          <Column horizon={h} />
        </div>
      {/each}
    </main>
  {/if}
</div>

{#if board.multi.length}<SelectionBar />{/if}
{#if board.details}<GoalDetails id={board.details} />{/if}
{#if board.eventDetails}<EventDetails id={board.eventDetails} />{/if}
{#if board.newEvent}<NewEvent {...board.newEvent} />{/if}
{#if board.linking}<LinkPicker eventId={board.linking} />{/if}
{#if board.menu}<GoalMenu {...board.menu} />{/if}
{#if board.moving}<MovePicker id={board.moving} />{/if}
{#if board.planning}<MovePicker id={board.planning} mode="plan" />{/if}
{#if board.tagging}<TagPicker ids={board.tagging} />{/if}
{#if board.scope}<ScopePrompt ask={board.scope} />{/if}

<style>
  .shell { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .tips { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s5); padding: var(--s2) var(--s2) var(--s2) var(--s4); font-size: var(--fs-sm); color: var(--ink-2); border-bottom: 1px solid var(--line); background: var(--bg); color: var(--ink-3); }
  .tips span { display: inline-flex; gap: 3px; align-items: center; }
  .tips kbd { margin-right: 3px; }
  .tips .x { margin-left: auto; border: 0; background: none; width: 28px; height: 28px; border-radius: 6px; color: var(--ink-3); font-size: 18px; }
  .tips .x:hover { background: var(--hover); }
  .columns { flex: 1; min-height: 0; display: flex; }
  .slot { display: flex; min-width: 0; min-height: 0; flex: 1 1 0; }
  .slot.wide { flex: 2 1 0; } /* Day is twice a Week: beside the left bar, Day + Week + Month + Quarter + Year fill the width */
  .slot.rail, .slot[data-narrow] { flex: 0 0 auto; }
  .slot[data-narrow] > :global(.col) { width: 240px; }
  .phonebar { display: none; }

  @keyframes col-in { from { translate: var(--from) 0; opacity: 0.4; } }

  @media (max-width: 760px) {
    .tips { display: none; }
    .phonebar { flex: none; display: flex; align-items: center; border-bottom: 1px solid var(--line); }
    .tabs { flex: 1; min-width: 0; display: flex; overflow-x: auto; gap: 2px; padding: var(--s1) var(--s2); scrollbar-width: none; }
    .tabs button { flex: none; border: 0; background: none; height: 32px; padding: 0 var(--s3); border-radius: 6px; color: var(--ink-2); font-weight: 500; }
    .tabs button.on { background: var(--accent-soft); color: var(--accent); }
    .slot { display: none; }
    .slot.active { display: flex; flex: 1; animation: col-in 240ms var(--ease); } /* runs each time a slot is shown */
    .slot.active > :global(*) { width: 100% !important; border-right: 0; }
  }
</style>
