// A goal opened from elsewhere, in its column on the board, highlighted: a search hit, or a contact
// entry's source.

import { api } from './api';
import { board, focusOf, showFocus } from './board.svelte';
import { events, type CalEvent } from './events.svelte';
import { filter } from './filter.svelte';
import { store, type Goal } from './store.svelte';
import { toast } from './toasts.svelte';
import { matcher } from './view.svelte';

/** Where a goal lives on the board: its own slot, or for a checklist item its nearest dated ancestor's. */
async function home(g: Goal): Promise<{ dated: Goal; chain: Goal[] }> {
  const chain: Goal[] = [];
  let cur = g;
  while (!cur.horizon && cur.parent_id && chain.length <= 3) {
    cur = store.goals[cur.parent_id] ?? (await api.get<Goal>(`/goals/${cur.parent_id}`));
    chain.push(cur);
  }
  return { dated: cur, chain };
}

/** Open something search or a chat reply points at: a goal in its column, an event's details, else its link. */
export function openFound(found: { goal?: Goal; event?: CalEvent; link?: string }) {
  if (found.goal) return void revealGoal(found.goal);
  if (found.event) {
    if (!focusOf(location.hash)) location.hash = '#/'; // the details open over the board, or over Calendar
    events.events[found.event.id] = found.event; // it may be outside the days loaded
    board.eventDetails = found.event.id;
    return;
  }
  if (found.link) location.hash = found.link;
}

/** The goal in its column, its ancestors open and the filter cleared if it would hide it; selected and highlighted. */
export async function revealGoal(g: Goal) {
  store.adopt(g);
  const { dated, chain } = await home(g);
  chain.forEach((a) => { store.adopt(a); board.setOpen(a.id, true); });
  const h = dated.horizon ?? 'life';
  showFocus(null);
  board.goTo(h, dated.period_start);
  if (board.collapsed[h]) board.setCollapsed(h, false);
  board.col = h;
  const match = matcher();
  if (match && ![g, ...chain].some(match)) {
    filter.clear();
    toast('Filter cleared to show it');
  }
  board.multi = [];
  board.selected = g.id;
  board.highlight(g.id);
}
