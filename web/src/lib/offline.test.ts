import { describe, expect, it } from 'vitest';
import { HttpError } from './api';
import { covering, dropped, offline, shown, windowOf, within, type Range, type Slice } from './offline';
import { GoalStore, type Goal, type Transport } from './store.svelte';

const range = (kind: Range['kind'], horizon: Range['horizon'], from: string | null, to: string | null): Range => ({ kind, horizon, from, to });
const slice = (r: Range, at: number, data: unknown = []): Slice => ({ ...r, key: `${r.kind}|${r.horizon}|${r.from}|${r.to}`, at, data });
type G = { id: string; parent_id: string | null; horizon: Range['horizon']; period_start: string | null };
const goal = (id: string, horizon: G['horizon'], period_start: string | null, parent_id: string | null = null): G => ({ id, horizon, period_start, parent_id });

describe('the offline window (decision 3)', () => {
  it('is days and their events from last week’s Monday to the end of the third week ahead, weeks alike, others ±1', () => {
    // A Wednesday: this week starts Monday 23 November.
    expect(windowOf('2026-11-25')).toEqual([
      range('goals', 'day', '2026-11-16', '2026-12-21'),
      range('goals', 'week', '2026-11-16', '2026-12-21'),
      range('goals', 'month', '2026-10-01', '2027-01-01'),
      range('goals', 'quarter', '2026-07-01', '2027-04-01'),
      range('goals', 'year', '2025-01-01', '2028-01-01'),
      range('goals', 'life', null, null),
      range('events', null, '2026-11-16', '2026-12-21'),
    ]);
  });

  it('starts on Monday a week back on a Monday and on a Sunday alike', () => {
    expect(windowOf('2026-11-23')[0]).toEqual(range('goals', 'day', '2026-11-16', '2026-12-21'));
    expect(windowOf('2026-11-29')[0]).toEqual(range('goals', 'day', '2026-11-16', '2026-12-21'));
    expect(windowOf('2026-11-30')[0]).toEqual(range('goals', 'day', '2026-11-23', '2026-12-28'));
  });
});

describe('a kept answer for a range', () => {
  const wide = slice(range('goals', 'day', '2026-11-16', '2026-12-21'), 100);
  const today = slice(range('goals', 'day', '2026-11-25', '2026-11-26'), 200);
  const life = slice(range('goals', 'life', null, null), 50);

  it('is the newest whose range holds the one asked for, of its kind and horizon', () => {
    const slices = [wide, today, life, slice(range('goals', 'week', '2026-11-16', '2026-12-21'), 300), slice(range('events', null, '2026-11-16', '2026-12-21'), 300)];
    expect(covering(slices, range('goals', 'day', '2026-11-25', '2026-11-26'))).toBe(today);
    expect(covering(slices, range('goals', 'day', '2026-11-26', '2026-11-27'))).toBe(wide);
    expect(covering([{ ...today, at: 50 }, wide], range('goals', 'day', '2026-11-25', '2026-11-26'))).toBe(wide);
    expect(covering(slices, range('goals', 'day', '2026-12-20', '2026-12-22'))).toBeUndefined(); // past its end
    expect(covering(slices, range('goals', 'day', '2026-11-15', '2026-11-16'))).toBeUndefined();
    expect(covering(slices, range('goals', 'month', '2026-11-01', '2026-12-01'))).toBeUndefined();
    expect(covering(slices, range('goals', 'life', null, null))).toBe(life);
  });

  it('narrows a wider answer to the range’s goals and every goal below them, as include=subtree lists them', () => {
    const goals = [
      goal('a', 'day', '2026-11-25'), goal('a1', null, null, 'a'), goal('a11', null, null, 'a1'),
      goal('b', 'day', '2026-11-26'), goal('b1', null, null, 'b'),
      goal('w', 'week', '2026-11-23'), goal('w1', 'day', '2026-11-26', 'w'), // a wider answer's other horizon: only below
      goal('c', 'day', '2026-11-25', 'b'), // a day goal under another day's goal is in its own day
    ];
    const ids = (r: Range) => within(goals, r).map((g) => g.id);
    expect(ids(range('goals', 'day', '2026-11-25', '2026-11-26'))).toEqual(['a', 'a1', 'a11', 'c']);
    expect(ids(range('goals', 'day', '2026-11-26', '2026-11-27'))).toEqual(['b', 'b1', 'w1', 'c']);
    expect(ids(range('goals', 'week', '2026-11-23', '2026-11-30'))).toEqual(['w', 'w1']);
  });

  it('is dropped by a sync once neither the window’s nor among the 24 newest of the rest', () => {
    const window = windowOf('2026-11-25');
    const others = Array.from({ length: 30 }, (_, i) => slice(range('goals', 'month', `2030-${String((i % 12) + 1).padStart(2, '0')}-01`, `${2031 + i}-01-01`), i));
    const kept = window.map((r) => slice(r, 0));
    expect(dropped([...kept, ...others], window, 30)).toEqual(others.slice(0, 6).reverse().map((s) => s.key));
    expect(dropped(kept, window, 30)).toEqual([]);
  });

  it('is dropped by a sync once older than 7 days, unless the window’s', () => {
    const window = windowOf('2026-11-25');
    const DAY = 86_400_000, now = 100 * DAY;
    const old = slice(range('goals', 'month', '2030-01-01', '2030-02-01'), now - 8 * DAY);
    const recent = slice(range('goals', 'month', '2030-02-01', '2030-03-01'), now - 6 * DAY);
    expect(dropped([old, recent, slice(window[0], now - 30 * DAY)], window, now)).toEqual([old.key]);
  });
});

describe('the 7-day cutoff', () => {
  it('shows what’s kept until 7 days after the window was last read whole, and never when it wasn’t', () => {
    const DAY = 86_400_000, synced = 100 * DAY;
    expect(shown(synced, synced)).toBe(true);
    expect(shown(synced, synced + 7 * DAY - 1)).toBe(true);
    expect(shown(synced, synced + 7 * DAY)).toBe(false);
    expect(shown(synced, synced + 30 * DAY)).toBe(false);
    expect(shown(null, synced)).toBe(false);
    expect(shown(undefined, synced)).toBe(false);
  });
});


describe('reading with the offline view', () => {
  // Node has no IndexedDB: nothing is kept, as in a browser that refuses it, and reads behave as without the view.
  it('answers as the server did, errors and all, and with nothing kept has nothing to offer', async () => {
    const r = range('goals', 'day', '2026-11-25', '2026-11-26');
    expect(await offline.read(r, async () => ['fresh'])).toEqual(['fresh']);
    const gone = new HttpError(0, 'offline', 'Server unreachable');
    await expect(offline.read(r, () => Promise.reject(gone))).rejects.toBe(gone);
    expect(await offline.kept(r)).toBeUndefined();
  });
});

describe('the goal store offline', () => {
  const D = '2026-11-25';
  const g = (id: string, title: string, over: Partial<Goal> = {}): Goal =>
    ({ id, title, horizon: 'day', period_start: D, period_end: D, parent_id: null, recur: null, recurring: false, series_id: null, skipped: false, sort_period: 1, sort_parent: 0, done_date: null, ...over }) as Goal;
  const gone = () => Promise.reject(new HttpError(0, 'offline', 'Server unreachable'));
  /** A transport whose list answers `online` until that is null (no connection), and keeps `kept`. */
  function server(online: Goal[] | null, kept?: Goal[]) {
    const t = { online, list: () => (t.online ? Promise.resolve(t.online) : gone()), kept: async () => kept, remove: async () => undefined };
    return t;
  }

  it('opens a period not loaded yet on what’s kept', async () => {
    const s = new GoalStore(server(null, [g('a', 'Kept')]) as unknown as Transport, () => {});
    await s.load('day', D, '2026-11-26');
    expect(s.loaded[`day|${D}|2026-11-26`]).toBe(true);
    expect(s.inSlot('day', D).map((x) => x.title)).toEqual(['Kept']);
    expect(s.unavailable).toEqual({});
  });

  it('never puts what’s kept over what this page loaded: a refresh offline changes nothing', async () => {
    const t = server([g('a', 'Ticked', { done_date: D }), g('b', 'New since')], [g('a', 'Ticked'), g('c', 'Gone since')]);
    const s = new GoalStore(t as unknown as Transport, () => {});
    await s.load('day', D, '2026-11-26');
    t.online = null;
    await expect(s.load('day', D, '2026-11-26')).rejects.toThrow();
    expect(s.inSlot('day', D).map((x) => [x.title, x.done_date])).toEqual([['Ticked', D], ['New since', null]]);
    expect(s.unavailable).toEqual({}); // shown, so Day and Week focus don't say it isn't
  });

  it('never brings back a goal deleted on this page from what’s kept', async () => {
    const t = server([g('a', 'Stays'), g('b', 'Deleted')], [g('a', 'Stays'), g('b', 'Deleted')]);
    const s = new GoalStore(t as unknown as Transport, () => {});
    await s.load('day', D, '2026-11-26');
    s.remove('b');
    await new Promise((r) => setTimeout(r, 0));
    t.online = null;
    await s.load('day', '2026-11-23', '2026-11-30'); // a wider range, not loaded yet: from what's kept
    expect(s.goals.b).toBeUndefined();
    expect(s.goals.a.title).toBe('Stays');
  });

  it('only adds what it doesn’t hold to a range not loaded yet, and deletes nothing', async () => {
    const t = server([g('a', 'Fresh', { done_date: D }), g('b', 'New since', { sort_period: 2 })], [g('a', 'Old'), g('k', 'Kept only', { sort_period: 3 })]);
    const s = new GoalStore(t as unknown as Transport, () => {});
    await s.load('day', D, '2026-11-26');
    t.online = null;
    await s.load('day', '2026-11-23', '2026-11-30'); // a wider range, not loaded yet: from what's kept
    expect(s.inSlot('day', D).map((x) => [x.title, x.done_date])).toEqual([['Fresh', D], ['New since', null], ['Kept only', null]]);
  });

  it('marks a period it can’t show offline, until a load of it lands', async () => {
    const t = server(null);
    const s = new GoalStore(t as unknown as Transport, () => {});
    await expect(s.load('year', '2028-01-01', '2029-01-01')).rejects.toThrow();
    expect(s.unavailable['year|2028-01-01|2029-01-01']).toBe(true);
    t.online = [];
    await s.load('year', '2028-01-01', '2029-01-01');
    expect(s.unavailable).toEqual({});
  });

  it('marks nothing for a refusal that isn’t the connection, and doesn’t look at what’s kept', async () => {
    const t = { list: () => Promise.reject(new HttpError(500, 'error', 'Boom')), kept: async () => [g('a', 'Kept')] } as unknown as Transport;
    const s = new GoalStore(t, () => {});
    await expect(s.load('year', '2028-01-01', '2029-01-01')).rejects.toThrow('Boom');
    expect(s.unavailable).toEqual({});
    expect(s.goals).toEqual({});
  });
});
