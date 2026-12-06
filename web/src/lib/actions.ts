// User actions shared by the board, the details, the menus and the focus modes. Recurring goals ask
// "This one / This and following" where it matters; every action toasts with its Undo.

import { board, showFocus } from './board.svelte';
import { events } from './events.svelte';
import { periodLabel } from './format';
import type { Horizon } from './periods';
import { store, type Anchor, type Apply, type Editable, type MoveOpts } from './store.svelte';
import { toast } from './toasts.svelte';

type At = Element | { x: number; y: number } | null;
/** Fields whose change on one occurrence may also apply to the later ones; the rest never ask. */
const SCOPED: (keyof Editable)[] = ['title', 'notes_md', 'start_time', 'end_time'];

/** Edit a goal; on an occurrence, ask how far a title, notes or time change goes. False when cancelled. */
export async function edit(id: string, patch: Editable, at: At = null): Promise<boolean> {
  const g = store.goals[id];
  if (!g) return false;
  let apply: Apply = 'this';
  if (g.recurring && SCOPED.some((k) => k in patch)) {
    const choice = await board.askScope('edit', at ?? rowOf(id));
    if (!choice) return false;
    apply = choice;
  }
  store.update(id, patch, true, apply);
  return true;
}

/** Move to a slot; an occurrence moved to another period of its horizon asks first. False when cancelled. */
export async function moveTo(id: string, horizon: Horizon | null, period: string | null, anchor: Anchor = {}, opts: MoveOpts = {}, at: At = null, quiet = false): Promise<boolean> {
  const g = store.goals[id];
  if (!g) return false;
  if (g.recurring && horizon === g.horizon && period !== g.period_start) {
    const choice = await board.askScope('edit', at ?? rowOf(id));
    if (!choice) return false;
    opts = { ...opts, apply: choice };
  }
  const entry = store.move(id, horizon, period, anchor, true, opts);
  if (!quiet && entry && horizon && (horizon !== g.horizon || period !== g.period_start)) {
    toast(`Moved to ${periodLabel(horizon, period)}`, { action: { label: 'Undo', run: () => store.undo(entry) } });
  }
  return true;
}

/** Delete goals. A single occurrence asks: skip this one, or end the series here. */
export async function remove(ids: string[], at: At = null): Promise<void> {
  const goals = ids.map((id) => store.goals[id]).filter(Boolean);
  if (!goals.length || goals.some((g) => store.needsConnection(g.id))) return; // offline, a goal the server has
  let apply: Apply = 'this';
  if (goals.length === 1 && goals[0].recurring) {
    const choice = await board.askScope('delete', at ?? rowOf(goals[0].id));
    if (!choice) return;
    apply = choice;
  }
  if (board.details && ids.includes(board.details)) board.details = null;
  if (board.selected && ids.includes(board.selected)) board.selected = null;
  board.multi = [];
  const entries = goals.map((g) => store.remove(g.id, true, apply)).filter(Boolean);
  const what = goals.length > 1 ? `${goals.length} goals` : `“${goals[0].title}”`;
  const verb = goals[0].recurring && goals.length === 1 ? (apply === 'following' ? 'Ended the series at' : 'Skipped') : 'Deleted';
  toast(`${verb} ${what}`, { action: { label: 'Undo', run: () => entries.forEach((e) => store.undo(e)) } });
  // A goal's calendar event stays unless you say so (default no).
  const linked = goals.length === 1 ? events.linkedTo(goals[0].id).filter((e) => e.writable) : [];
  for (const e of linked) toast(`“${e.title}” is still in ${e.calendar}`, { action: { label: 'Delete it too', run: () => void events.remove(e.id) } });
}

/** Plan a goal again: a fresh copy with its steps unticked in the period; the board goes there. */
export async function planAgain(id: string, horizon: Horizon, period: string | null): Promise<void> {
  const copy = await store.planAgain(id, horizon, period);
  if (!copy) return;
  showFocus(null);
  board.details = null;
  board.goTo(horizon, period);
  board.col = horizon;
  board.multi = [];
  board.selected = copy.id;
  board.highlight(copy.id);
  toast(`Planned “${copy.title}” again for ${periodLabel(horizon, period)}`, { action: { label: 'Undo', run: () => store.removeTree(copy.id, board.today()) } });
}

/** Done for several goals: all done, unless they all are already (then all undone). Never asks. */
export function toggleDone(ids: string[], today: string) {
  const goals = ids.map((id) => store.goals[id]).filter(Boolean);
  const value = goals.every((g) => g.done_date) ? null : today;
  for (const g of goals) if (!!g.done_date !== !!value) store.update(g.id, { done_date: value });
}

function rowOf(id: string): Element | null {
  return document.querySelector(`[data-goal="${CSS.escape(id)}"]`) ?? document.querySelector('[role=dialog][aria-label="Goal details"] .title');
}
