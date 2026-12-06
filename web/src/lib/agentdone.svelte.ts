// The Day column's done agent tasks, out of the way (a design review's option B): a done goal assigned to an agent
// reads as one line, and two or more of them next to each other in the list fold into one row at their place in the
// day, folded by default. Open goals, events and done goals of yours keep their full rows. Which runs you opened is a
// convenience of this browser's, per day: storage blocked or cleared, every run is folded.

import { board } from './board.svelte';
import type { Goal } from './store.svelte';
import type { Row } from './tree';

/** The goal of a tree that reads as one line: a done top-level goal assigned to an agent, with no subgoals (a goal
 *  with some keeps its caret and its full row). Null for anything else. */
export function agentDone(tree: Row[]): Goal | null {
  const [r] = tree;
  return tree.length === 1 && r.depth === 0 && !r.hasKids && r.goal.done_date && r.goal.assignee_id != null ? r.goal : null;
}

/** A list's entries as they show: one at a time, or a run of two or more done agent tasks next to each other. */
export type Piece<T> = { kind: 'one'; item: T } | { kind: 'run'; items: T[]; goals: Goal[] };

/** Fold `items` in their order: `goalOf` says which are done agent tasks (agentDone). Anything else, an event, an open
 *  goal or the now-line, ends a run; a run of one stays one. */
export function foldRuns<T>(items: T[], goalOf: (item: T) => Goal | null): Piece<T>[] {
  const out: Piece<T>[] = [];
  let run: { items: T[]; goals: Goal[] } = { items: [], goals: [] };
  const flush = () => {
    if (run.items.length > 1) out.push({ kind: 'run', ...run });
    else if (run.items.length) out.push({ kind: 'one', item: run.items[0] });
    run = { items: [], goals: [] };
  };
  for (const item of items) {
    const g = goalOf(item);
    if (g) {
      run.items.push(item);
      run.goals.push(g);
    } else {
      flush();
      out.push({ kind: 'one', item });
    }
  }
  flush();
  return out;
}

/** What a fold row says about its run: how many, first time to last (start times; '' when none has one), the
 *  comments on them all, and the agents, each once, in the order they first come. */
export function runSummary(goals: Goal[]): { count: number; span: string; comments: number; agents: string[] } {
  const times = goals.map((g) => g.start_time).filter((t): t is string => !!t);
  const [first, last] = [times[0], times.at(-1)];
  return {
    count: goals.length,
    span: !first ? '' : first === last ? first : `${first}–${last}`,
    comments: goals.reduce((n, g) => n + (g.comment_count ?? 0), 0),
    agents: [...new Set(goals.map((g) => g.assignee!))],
  };
}

const KEY = 'loam.done-runs';
/** staff-engineer: how far back from today opened runs are remembered; older days, and keys that aren't a day's, are
 *  forgotten on the next write, so the map stays a few keys. A day further back than this simply shows folded again. */
const KEEP_DAYS = 30;

function load(): Record<string, true> {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '{}');
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
  } catch {
    return {}; // blocked storage, or not JSON: every run folded
  }
}

const dayBefore = (date: string, days: number) => new Date(Date.parse(`${date}T00:00:00Z`) - days * 86_400_000).toISOString().slice(0, 10);

const DAY_KEY = /^\d{4}-\d{2}-\d{2}\|/;

/** The runs this browser opened, as `date|goal id` for every task in them: a run is open when any of its tasks is
 *  here, so it stays open when a task joins it or leaves it. Folding it forgets them all. */
class DoneRuns {
  open = $state.raw<Record<string, true>>(load());

  isOpen(date: string, ids: string[]): boolean {
    return ids.some((id) => this.open[`${date}|${id}`]);
  }

  set(date: string, ids: string[], open: boolean) {
    const oldest = dayBefore(board.today(), KEEP_DAYS);
    const mine = new Set(ids.map((id) => `${date}|${id}`));
    const next = Object.fromEntries(Object.entries(this.open).filter(([k]) => !mine.has(k) && DAY_KEY.test(k) && k.slice(0, 10) >= oldest));
    if (open) for (const k of mine) next[k] = true;
    this.open = next;
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      // a private window or blocked storage: open now, not remembered
    }
  }
}

export const doneRuns = new DoneRuns();
