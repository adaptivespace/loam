// What each column shows right now: its rows given the expanded trees and the quick filter. Column renders
// it and Board navigates it, so the keyboard always moves through exactly what's on screen.

import { board } from './board.svelte';
import { events } from './events.svelte';
import { filter, matches, type Filterable } from './filter.svelte';
import { ago, dayLabel, localIn } from './format';
import type { Horizon } from './periods';
import { store, type Goal } from './store.svelte';
import type { CalEvent, Placed } from './events.svelte';
import { tagKey } from './tags';
import { tagStore, type Tag } from './tagstore.svelte';
import { columnView, type ColumnView, type Row } from './tree';

/** The filter as a predicate, or null when it's off. Events pass through it too. */
export function matcher(): ((g: Filterable) => boolean) | null {
  if (!filter.active) return null;
  const { chips, text } = filter;
  const pinned = tagStore.pinnedKeys;
  return (g) => matches(g, chips, text, pinned);
}

export function viewOf(h: Horizon): ColumnView {
  const view = columnView(store, h, board.periods[h], board.today(), (id) => !!board.open[id], matcher());
  return h === 'day' && scheduleShown() ? { ...view, rows: timedFirst(view.rows) } : view;
}

/** Once a calendar is connected every column gets the events band, and the Day column's timed goals live
 *  in it, interleaved with the events. Without one the Day column is just its goals. */
export function scheduleShown(): boolean {
  return events.calendars.length > 0;
}

/** A day's events as placed on it, through the filter. */
export function eventsOn(date: string): Placed[] {
  const match = matcher();
  return events.onDay(date).filter((p) => !match || match(p.event));
}

/** The colour an event shows in: its first pinned tag's badge (#work is teal everywhere, on goals and events
 *  alike), else the calendar's own colour, else grey. */
export function eventColor(e: CalEvent): string {
  const badge = tagStore.pinned.find((t) => t.badge && e.tags.some((x) => tagKey(x) === t.key))?.badge;
  return badge ? `var(--badge-${badge})` : (e.color ?? 'var(--ink-3)');
}

/** Each top-level row with its subtree, so the two halves of the Day column can be laid out separately. */
export function trees(rows: Row[]): Row[][] {
  const out: Row[][] = [];
  for (const r of rows) {
    if (r.depth === 0) out.push([r]);
    else out.at(-1)?.push(r);
  }
  return out;
}

/** Timed trees (in the Schedule block, by start time) ahead of the rest, so the keyboard order matches the eye. */
function timedFirst(rows: Row[]): Row[] {
  const all = trees(rows);
  const timed = all.filter((t) => t[0].goal.start_time).sort((a, b) => a[0].goal.start_time!.localeCompare(b[0].goal.start_time!));
  return [...timed, ...all.filter((t) => !t[0].goal.start_time)].flat();
}

/** An event that is over: on an earlier day, or today with its end (its start, without length) behind the clock. It
 *  reads like a done goal. */
export function eventOver(date: string, p: { start: number; end: number }): boolean {
  const today = board.today();
  return date < today || (date === today && Math.max(p.start, p.end) <= localIn(new Date(board.now).toISOString(), board.tz).minutes);
}

/** A day's events can't be vouched for past the loaded window, or (with nothing on the day) while a calendar isn't
 *  syncing: the note that says so, where "No events" or "Nothing planned" would otherwise claim the day is empty. */
export function calendarNote(date: string, empty: boolean): { text: string; warn: boolean } | null {
  const beyond = events.beyondWindow(date);
  if (beyond) return { text: `Calendar loaded until ${dayLabel(beyond, board.today())}`, warn: false };
  const sick = empty ? events.calendars.find((c) => c.health !== 'ok') : undefined;
  return sick ? { text: `${sick.integration}: ${sick.last_success_at ? `last synced ${ago(sick.last_success_at)}` : 'not synced yet'}`, warn: true } : null;
}

/** An event's pinned tags only: a calendar's default tags would otherwise repeat on every one of its events. */
export const eventBadges = (e: CalEvent): Tag[] => tagStore.pinned.filter((t) => e.tags.some((x) => tagKey(x) === t.key));
