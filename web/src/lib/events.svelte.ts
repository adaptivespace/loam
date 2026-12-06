// Calendar events brought in by integrations (GET /events): tracked by date range like the goal store, refreshed
// on the same cadence, shown next to goals in Day and Week. Events are not goals: they can't be checked off;
// "make a goal" and "link to goal" are the two bridges. A writable calendar's events can be created,
// changed and deleted here (P6); the write goes to the calendar first, so nothing is optimistic.

import { api, HttpError } from './api';
import { board } from './board.svelte';
import { localIn, timeRange } from './format';
import { offline, unreachable } from './offline';
import { addDays } from './periods';
import { store, type Goal } from './store.svelte';
import { toast } from './toasts.svelte';

export type Busy = 'free' | 'tentative' | 'busy' | 'oof';
export type CalEvent = {
  id: number;
  source_id: number;
  integration_id: number;
  key: string;
  title: string;
  all_day: boolean;
  start: string; // UTC timestamp, or a date for all-day events
  end: string; // exclusive end date for all-day events
  location: string | null;
  url: string | null;
  busy: Busy;
  status: string | null;
  series: boolean;
  description: string | null;
  tags: string[];
  color: string | null;
  calendar: string;
  integration: string;
  goal_ids: string[];
  writable: boolean; // loam may change or delete it: a writable calendar, and not a repeating event
  fetched_at: string;
};
/** What a create or edit sends: timed with an offset, or all-day with the last day (inclusive). */
export type EventFields = {
  title?: string; all_day?: boolean; start?: string; end?: string; date?: string; end_date?: string; location?: string | null; description?: string | null;
};
/** A write's outcome: done, refused because the calendar changed first (the form keeps your values), or failed. */
export type WriteResult = { ok: true; event?: CalEvent } | { ok: false; conflict: boolean; message: string };
export type Calendar = {
  source_id: number; integration_id: number; name: string; color: string | null; integration: string;
  health: 'ok' | 'warning' | 'failing' | 'needs_attention' | 'disabled'; last_success_at: string | null; last_error: string | null;
  tags: string[]; writable: boolean; time_block: boolean;
};
type Reply = { events: CalEvent[]; calendars: Calendar[]; window: { from: string; to: string } };

/** The events overlapping the local days [from, to), as the server lists them. */
export const fetchEvents = (from: string, to: string) => api.get<Reply>(`/events?${new URLSearchParams({ from, to })}`);
/** What the offline view keeps of an answer: the events without their description and link, which carry dial-ins
 *  and passcodes (an earlier change agreed on title, time and location), and not writable: an edit of one shown from what's kept would
 *  send its blank description over the calendar's. */
export const keptEvents = (r: Reply): Reply =>
  ({ ...r, events: r.events.map((e) => ({ ...e, description: null, url: null, writable: false })) });

/** One event placed on one local day: minutes since midnight (timed), or all-day. */
export type Placed = { event: CalEvent; start: number; end: number };

const DAY_MS = 86_400_000;

class Events {
  events = $state<Record<number, CalEvent>>({});
  calendars = $state<Calendar[]>([]);
  /** How far the integrations look: beyond `to` the planner says "Calendar loaded until …". */
  window = $state<{ from: string; to: string } | null>(null);
  loaded = $state<Record<string, boolean>>({});
  private tracked = new Map<string, { from: string; to: string; refs: number }>();
  /** Events this page saw deleted: what's kept from before never brings one back. */
  private gone = new Set<number>();

  /** Every event placed on each local day it touches, computed once per change of the events or the
   *  timezone (not per column per render: with hundreds of instances that made view switches crawl). */
  private byDay = $derived.by((): Map<string, Placed[]> => {
    const tz = board.tz;
    const index = new Map<string, Placed[]>();
    const put = (day: string, p: Placed) => (index.get(day) ?? index.set(day, []).get(day)!).push(p);
    for (const e of Object.values(this.events)) {
      if (e.all_day) {
        for (let d = e.start; d < e.end; d = addDays(d, 1)) put(d, { event: e, start: 0, end: 24 * 60 });
        continue;
      }
      const s = localIn(e.start, tz);
      const zero = e.end <= e.start;
      const last = zero ? s : localIn(new Date(Date.parse(e.end) - 1).toISOString(), tz);
      const endMinutes = zero ? s.minutes : localIn(e.end, tz).minutes;
      for (let d = s.day; d <= last.day; d = addDays(d, 1)) {
        const start = d === s.day ? s.minutes : 0;
        const end = zero ? start : d === last.day ? Math.max(endMinutes, start) : 24 * 60;
        put(d, { event: e, start, end });
      }
    }
    for (const list of index.values()) {
      list.sort((a, b) => Number(!a.event.all_day) - Number(!b.event.all_day) || a.start - b.start || a.end - b.end || a.event.id - b.event.id);
    }
    return index;
  });

  private byGoal = $derived.by((): Map<string, CalEvent[]> => {
    const index = new Map<string, CalEvent[]>();
    for (const e of Object.values(this.events)) for (const g of e.goal_ids) (index.get(g) ?? index.set(g, []).get(g)!).push(e);
    return index;
  });

  /** Events overlapping local day `d`, in time order; all-day first. */
  onDay(d: string): Placed[] {
    return this.byDay.get(d) ?? [];
  }

  /** Events overlapping [from, to) by local day. */
  inRange(from: string, to: string): CalEvent[] {
    const seen = new Set<number>();
    const out: CalEvent[] = [];
    for (let d = from; d < to; d = addDays(d, 1)) {
      for (const p of this.onDay(d)) if (!seen.has(p.event.id)) { seen.add(p.event.id); out.push(p.event); }
    }
    return out;
  }

  calendarOf(e: CalEvent): Calendar | undefined {
    return this.calendars.find((c) => c.source_id === e.source_id);
  }

  /** "Calendar loaded until <date>" when a shown date is past what the integrations fetched. */
  beyondWindow(d: string): string | null {
    return this.window && this.calendars.length && (d >= this.window.to || d < this.window.from) ? this.window.to : null;
  }

  /** Kept for the offline view on the way through. Offline, days not loaded yet come from what's kept: it only
   *  adds events (a kept answer for wider days brings theirs too), and deletes and replaces none, as the goal store. */
  async load(from: string, to: string) {
    const range = { kind: 'events', horizon: null, from, to } as const;
    let kept = false;
    const reply = await offline.read(range, () => fetchEvents(from, to), keptEvents).catch(async (err: unknown) => {
      const hit = unreachable(err) && !this.loaded[`${from}|${to}`] ? await offline.kept<Reply>(range) : undefined;
      if (!hit) throw err;
      kept = true;
      return hit;
    });
    const inRange = (e: CalEvent) => this.inRangeRaw(e, from, to);
    for (const e of kept ? [] : Object.values(this.events)) {
      if (inRange(e) && !reply.events.some((f) => f.id === e.id)) {
        delete this.events[e.id];
        this.gone.add(e.id);
      }
    }
    for (const e of reply.events) {
      if (kept && (this.events[e.id] || this.gone.has(e.id))) continue;
      this.events[e.id] = e;
      this.gone.delete(e.id);
    }
    if (!kept || !this.calendars.length) [this.calendars, this.window] = [reply.calendars, reply.window];
    this.loaded[`${from}|${to}`] = true;
  }

  private inRangeRaw(e: CalEvent, from: string, to: string) {
    if (e.all_day) return e.start < to && e.end > from;
    const s = localIn(e.start, board.tz).day;
    const end = localIn(new Date(Math.max(Date.parse(e.end), Date.parse(e.start)) - 1).toISOString(), board.tz).day;
    return s < to && end >= from;
  }

  /** Keep a date range fresh while something displays it; returns the cleanup. */
  track(from: string, to: string): () => void {
    const key = `${from}|${to}`;
    const entry = this.tracked.get(key) ?? { from, to, refs: 0 };
    entry.refs++;
    this.tracked.set(key, entry);
    if (!this.loaded[key]) this.load(from, to).catch(() => {});
    return () => {
      if (--entry.refs === 0) this.tracked.delete(key);
    };
  }

  refresh() {
    return Promise.allSettled([...this.tracked.values()].map((r) => this.load(r.from, r.to)));
  }

  /** "Make a goal from this event": a day goal with the event's time and tags, linked back. */
  async makeGoal(id: number): Promise<Goal | null> {
    try {
      const goal = await api.post<Goal>(`/events/${id}/goal`);
      store.adopt(goal);
      const e = this.events[id];
      if (e) this.events[id] = { ...e, goal_ids: [...e.goal_ids, goal.id] };
      return goal;
    } catch (err) {
      toast(`Couldn’t make a goal: ${(err as Error).message}`, { tone: 'error' });
      return null;
    }
  }

  async link(id: number, goalId: string) {
    try {
      const { goal_ids } = await api.post<{ goal_ids: string[] }>(`/events/${id}/links`, { goal_id: goalId });
      if (this.events[id]) this.events[id] = { ...this.events[id], goal_ids };
    } catch (err) {
      toast(`Couldn’t link: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  async unlink(id: number, goalId: string) {
    const e = this.events[id];
    if (e) this.events[id] = { ...e, goal_ids: e.goal_ids.filter((g) => g !== goalId) };
    try {
      await api.del(`/events/${id}/links/${goalId}`);
    } catch (err) {
      if (e) this.events[id] = e;
      toast(`Couldn’t unlink: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  /** The calendar `b` blocks goals into, if one is set and writable. */
  get timeBlock(): Calendar | undefined {
    return this.calendars.find((c) => c.time_block && c.writable);
  }

  get writableCalendars(): Calendar[] {
    return this.calendars.filter((c) => c.writable);
  }

  private async write(run: () => Promise<CalEvent | void>): Promise<WriteResult> {
    try {
      const event = (await run()) || undefined;
      if (event?.id) this.events[event.id] = event;
      void this.refresh();
      return { ok: true, event };
    } catch (err) {
      const conflict = err instanceof HttpError && err.status === 409 && err.code === 'conflict';
      if (conflict) void this.refresh(); // show the calendar's version; the caller keeps the rejected values
      return { ok: false, conflict, message: err instanceof Error ? err.message : 'Something went wrong' };
    }
  }

  create(fields: EventFields & { source_id?: number }) {
    return this.write(() => api.post<CalEvent>('/events', fields));
  }

  update(id: number, fields: EventFields) {
    return this.write(() => api.patch<CalEvent>(`/events/${id}`, fields));
  }

  remove(id: number) {
    const e = this.events[id];
    return this.write(async () => {
      await api.del(`/events/${id}`);
      if (e) delete this.events[id];
      this.gone.add(id);
    });
  }

  /** Time-block a timed day goal into the time-block calendar (`b`), linked to it. */
  async block(goal: Goal): Promise<WriteResult> {
    const result = await this.write(() => api.post<CalEvent>(`/goals/${encodeURIComponent(goal.id)}/block`));
    if (result.ok) toast(`Blocked “${goal.title}” in ${result.event?.calendar ?? 'your calendar'}`);
    else toast(result.message, { tone: 'error' });
    return result;
  }

  /** Events linked to a goal (for the 🗓 mark on goal rows). */
  linkedTo(goalId: string): CalEvent[] {
    return this.byGoal.get(goalId) ?? [];
  }
}

export const minutes = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));
export const hhmm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
/** An event's time as placed on a day: "10:00–10:30", its start alone without length, '' all day. */
export const eventTime = (e: CalEvent, start: number, end: number) => (e.all_day ? '' : timeRange(hhmm(start), end > start ? hhmm(end) : null));

/** Busy minutes on a day, clipped to [lo, hi) minutes: for the Week column's busy bars. */
export function busyMinutes(placed: Placed[], lo = 7 * 60, hi = 21 * 60): number {
  let total = 0;
  for (const p of placed) {
    if (p.event.all_day || p.event.busy === 'free') continue;
    total += Math.max(0, Math.min(p.end, hi) - Math.max(p.start, lo));
  }
  return Math.min(total, hi - lo);
}

export { DAY_MS };
export const events = new Events();
