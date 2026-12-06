// A column as the rows it shows: the slot's top-level goals with their subtrees, expanded or not, and
// what the quick filter does to them (hidden rows, dimmed ancestors that give a match its context).

import type { Horizon } from './periods';
import type { Goal, GoalStore } from './store.svelte';

export type Row = {
  goal: Goal;
  depth: number;
  /** The parent it shows under in this column; null at the top level. */
  parentId: string | null;
  /** Shown only because something below it matches the filter. */
  dim: boolean;
  /** Children the filter hides ("2/5 · 3 hidden"). */
  hiddenKids: number;
  hasKids: boolean;
};

/** shown/hidden count every goal in the column's trees, expanded or not. */
export type ColumnView = { rows: Row[]; shown: number; hidden: number };

/** Rows of one column. `open` says whether a goal is expanded; with a filter, an ancestor whose subtree
 *  holds a match opens regardless, so the match is never out of sight. */
export function columnView(store: GoalStore, h: Horizon, start: string | null, today: string, open: (id: string) => boolean,
                           match: ((g: Goal) => boolean) | null): ColumnView {
  const kidsOf = new Map<string, Goal[]>();
  const kids = (g: Goal) => kidsOf.get(g.id) ?? kidsOf.set(g.id, store.childrenOf(g.id, today)).get(g.id)!;
  const memo = new Map<string, boolean>();
  // Whether the goal or anything below it passes the filter. A cycle in stale local data must not hang.
  const visible = (g: Goal, path: Set<string> = new Set()): boolean => {
    if (!match) return true;
    if (memo.has(g.id)) return memo.get(g.id)!;
    if (path.has(g.id)) return false;
    path.add(g.id);
    let any = match(g);
    for (const k of kids(g)) any = visible(k, path) || any;
    memo.set(g.id, any);
    return any;
  };

  const rows: Row[] = [];
  let shown = 0, hidden = 0;
  const seen = new Set<string>();
  const count = (g: Goal) => {
    if (seen.has(g.id)) return;
    seen.add(g.id);
    if (!match || match(g)) shown++;
    else hidden++;
    kids(g).forEach(count);
  };
  const emitted = new Set<string>();
  const emit = (g: Goal, depth: number, parentId: string | null) => {
    if (emitted.has(g.id)) return;
    emitted.add(g.id);
    const all = kids(g);
    const passing = all.filter((k) => visible(k));
    const self = !match || match(g);
    rows.push({ goal: g, depth, parentId, dim: !self, hiddenKids: all.length - passing.length, hasKids: all.length > 0 });
    if (open(g.id) || !self) for (const k of passing) emit(k, depth + 1, g.id);
  };

  for (const g of store.topLevel(h, start)) {
    count(g);
    if (visible(g)) emit(g, 0, null);
  }
  return { rows, shown, hidden };
}
