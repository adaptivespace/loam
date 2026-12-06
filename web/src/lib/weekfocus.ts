// Week focus as a timeline: what sits on the line, in what order, how a day's marker reads, its rows, and where
// ↑ ↓ go. Data only, no layout: WeekFocus.svelte draws it (the weeks in the list, the days in the detail).

import type { Placed } from './events.svelte';
import { periodStart } from './periods';
import type { Goal } from './store.svelte';

/** One block on the line: an ISO week's goals (keyed by its Monday), or a day. */
export type Stop = { kind: 'week'; start: string } | { kind: 'day'; date: string };

/** A stop's identity across paging: `week:2026-11-02`, `day:2026-11-04`. */
export const stopKey = (s: Stop) => (s.kind === 'week' ? `week:${s.start}` : `day:${s.date}`);

/** The seven days in order, each ISO week's block where that week begins on the line: the first day's week at the
 *  top, and when the seven don't start on a Monday, the next week's block just above its Monday (option b). */
export function timelineStops(days: string[]): Stop[] {
  return days.flatMap((date, i): Stop[] => {
    const week = periodStart('week', date)!;
    return i === 0 || week === date ? [{ kind: 'week', start: week }, { kind: 'day', date }] : [{ kind: 'day', date }];
  });
}

/** How a day's marker reads: today in the accent, a day already over (after paging back) muted, a weekend quieter. */
export function dayTone(date: string, today: string): 'today' | 'past' | 'weekend' | 'plain' {
  if (date === today) return 'today';
  if (date < today) return 'past';
  const dow = new Date(`${date}T00:00:00Z`).getUTCDay();
  return dow === 0 || dow === 6 ? 'weekend' : 'plain';
}

/** One row of a day: a calendar event, or a goal planned on the day. */
export type Line = { kind: 'event'; placed: Placed } | { kind: 'goal'; goal: Goal };

/** A day's rows as one list (docs/UI.md, Calendar): the all-day events, then the timed events and goals in time order
 *  (an event first at the same minute), then the untimed goals in their own order. */
export function dayLines(goals: Goal[], placed: Placed[]): Line[] {
  // staff-engineer: events.svelte's `minutes` too, kept here so this module stays free of the events store (and its
  // runes) for the unit tests; both read "HH:MM", which is all a goal's start_time ever is.
  const minutes = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));
  const event = (placed: Placed): Line => ({ kind: 'event', placed });
  const goal = (goal: Goal): Line => ({ kind: 'goal', goal });
  const timed = [
    ...placed.filter((p) => !p.event.all_day).map((p) => ({ at: p.start, line: event(p) })),
    ...goals.filter((g) => g.start_time).map((g) => ({ at: minutes(g.start_time!), line: goal(g) })),
  ].sort((a, b) => a.at - b.at);
  return [...placed.filter((p) => p.event.all_day).map(event), ...timed.map((t) => t.line), ...goals.filter((g) => !g.start_time).map(goal)];
}

/** ↑ ↓ along the timeline: the goal before or after the selected one, within its block and then on into the next
 *  block that has goals (an empty block is passed over); it stops at either end. With nothing selected in the focused
 *  block `at`, its first goal, or if it has none, the nearest goal in the direction pressed. `blocks` holds each stop's
 *  goal ids in the order shown. Null when there is nowhere to go. */
export function stepGoal(blocks: string[][], at: number, selected: string | null, delta: 1 | -1): { block: number; id: string } | null {
  const flat = blocks.flatMap((ids, block) => ids.map((id) => ({ block, id })));
  const i = selected === null ? -1 : flat.findIndex((x) => x.id === selected);
  if (i >= 0) return flat[Math.max(0, Math.min(flat.length - 1, i + delta))];
  return flat.find((x) => x.block === at) ?? (delta > 0 ? flat.find((x) => x.block > at) : flat.findLast((x) => x.block < at)) ?? null;
}

/** ↑ ↓ from an event the keyboard has focused: it isn't a selection, so the keys start from its place in its
 *  day's rows `lines` (block `at`, row `row`). The goal next to it in the direction pressed; with none that way in the
 *  day, on along the timeline as from the day's goal on its other side (stepGoal). Null when there is nowhere to go. */
export function stepFromRow(blocks: string[][], at: number, lines: Line[], row: number, delta: 1 | -1): { block: number; id: string } | null {
  const ids = (ls: Line[]) => ls.flatMap((l) => (l.kind === 'goal' ? [l.goal.id] : []));
  const [before, after] = [ids(lines.slice(0, row)), ids(lines.slice(row + 1))];
  const near = delta > 0 ? after[0] : before.at(-1);
  if (near) return { block: at, id: near };
  const other = (delta > 0 ? before.at(-1) : after[0]) ?? null;
  const next = stepGoal(blocks, at, other, delta);
  return next && next.id !== other ? next : null; // at the timeline's end: the goal behind it is no step forward
}
