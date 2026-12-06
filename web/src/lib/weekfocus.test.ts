import { describe, expect, it } from 'vitest';
import { addDays } from './periods';
import type { Placed } from './events.svelte';
import type { Goal } from './store.svelte';
import { dayLines, dayTone, stepFromRow, stepGoal, timelineStops, type Line } from './weekfocus';

const seven = (from: string) => Array.from({ length: 7 }, (_, i) => addDays(from, i));
const keys = (from: string) => timelineStops(seven(from)).map((s) => (s.kind === 'week' ? `W ${s.start}` : s.date));

describe('the timeline’s stops', () => {
  it('from a Monday: one week block at the top, then the seven days', () => {
    expect(keys('2026-11-02')).toEqual(['W 2026-11-02', '2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05', '2026-11-06', '2026-11-07', '2026-11-08']);
  });
  it('from a Sunday: the week ending today at the top, the next week’s block where its Monday begins', () => {
    expect(keys('2026-11-01')).toEqual(['W 2026-10-26', '2026-11-01', 'W 2026-11-02', '2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05', '2026-11-06', '2026-11-07']);
  });
  it('from a Wednesday: the second week starts five days on', () => {
    const k = keys('2026-10-21');
    expect(k[0]).toBe('W 2026-10-19');
    expect(k.indexOf('W 2026-10-26')).toBe(k.indexOf('2026-10-26') - 1);
    expect(k.filter((x) => x.startsWith('W'))).toHaveLength(2);
  });
  it('across a year: week 53 of 2026, then week 1 of 2027', () => {
    expect(keys('2026-12-31').filter((x) => x.startsWith('W'))).toEqual(['W 2026-12-28', 'W 2027-01-04']);
  });
});

describe('a day marker’s tone', () => {
  it('today, a day over, a weekend, a plain weekday', () => {
    const today = '2026-11-04'; // a Wednesday
    expect(dayTone(today, today)).toBe('today');
    expect(dayTone('2026-11-01', today)).toBe('past'); // a past Sunday reads as past, not as a weekend
    expect(dayTone('2026-11-07', today)).toBe('weekend');
    expect(dayTone('2026-11-08', today)).toBe('weekend');
    expect(dayTone('2026-11-05', today)).toBe('plain');
  });
});

describe('↑ ↓ across blocks', () => {
  const blocks = [['w1'], ['a', 'b'], [], ['c']];
  it('moves within a block, then on into the next with goals, passing an empty one; stops at the ends', () => {
    expect(stepGoal(blocks, 1, 'a', 1)).toEqual({ block: 1, id: 'b' });
    expect(stepGoal(blocks, 1, 'b', 1)).toEqual({ block: 3, id: 'c' });
    expect(stepGoal(blocks, 3, 'c', -1)).toEqual({ block: 1, id: 'b' });
    expect(stepGoal(blocks, 1, 'a', -1)).toEqual({ block: 0, id: 'w1' });
    expect(stepGoal(blocks, 0, 'w1', -1)).toEqual({ block: 0, id: 'w1' });
    expect(stepGoal(blocks, 3, 'c', 1)).toEqual({ block: 3, id: 'c' });
  });
  it('with nothing selected: the focused block’s first goal, else the nearest in the direction pressed', () => {
    expect(stepGoal(blocks, 1, null, -1)).toEqual({ block: 1, id: 'a' });
    expect(stepGoal(blocks, 2, null, 1)).toEqual({ block: 3, id: 'c' });
    expect(stepGoal(blocks, 2, null, -1)).toEqual({ block: 1, id: 'b' });
    expect(stepGoal(blocks, 2, 'gone', 1)).toEqual({ block: 3, id: 'c' }); // a selection that isn't on screen counts as none
    expect(stepGoal([[], []], 0, null, 1)).toBeNull();
  });
});

describe('↑ ↓ from a focused event', () => {
  const ev = (id: number): Line => ({ kind: 'event', placed: { event: { id } as Placed['event'], start: 0, end: 0 } });
  const g = (id: string): Line => ({ kind: 'goal', goal: { id } as Goal });
  const blocks = [['w1'], ['a', 'b'], [], ['c']];
  const day = [ev(1), g('a'), ev(2), g('b'), ev(3)];
  it('the goal next to it in the day, either way', () => {
    expect(stepFromRow(blocks, 1, day, 2, 1)).toEqual({ block: 1, id: 'b' });
    expect(stepFromRow(blocks, 1, day, 2, -1)).toEqual({ block: 1, id: 'a' });
    expect(stepFromRow(blocks, 1, day, 0, 1)).toEqual({ block: 1, id: 'a' });
  });
  it('with none that way in the day, on along the timeline; at its end, nowhere', () => {
    expect(stepFromRow(blocks, 1, day, 4, 1)).toEqual({ block: 3, id: 'c' }); // after b, the day's last goal
    expect(stepFromRow(blocks, 1, day, 0, -1)).toEqual({ block: 0, id: 'w1' }); // before a, its first
    expect(stepFromRow(blocks, 2, [ev(4)], 0, 1)).toEqual({ block: 3, id: 'c' }); // a day of events only
    expect(stepFromRow(blocks, 2, [ev(4)], 0, -1)).toEqual({ block: 1, id: 'b' });
    expect(stepFromRow([['a']], 0, [g('a'), ev(5)], 1, 1)).toBeNull();
    expect(stepFromRow([['a']], 0, [ev(5), g('a')], 0, -1)).toBeNull();
  });
});

describe('a day’s rows', () => {
  const goal = (id: string, start_time: string | null = null) => ({ id, start_time }) as Goal;
  const event = (id: number, start: number, all_day = false) => ({ event: { id, all_day }, start, end: start + 30 }) as Placed;
  const ids = (goals: Goal[], placed: Placed[]) => dayLines(goals, placed).map((l) => (l.kind === 'goal' ? l.goal.id : `e${l.placed.event.id}`));
  it('all-day events, then events and timed goals as one list in time order, then the untimed goals as they were', () => {
    expect(ids([goal('untimed b'), goal('11:00', '11:00'), goal('untimed a'), goal('09:30', '09:30')], [event(1, 600), event(2, 0, true), event(3, 510)]))
      .toEqual(['e2', 'e3', '09:30', 'e1', '11:00', 'untimed b', 'untimed a']);
  });
  it('an event before a goal at the same minute', () => {
    expect(ids([goal('g', '10:00')], [event(1, 600)])).toEqual(['e1', 'g']);
  });
  it('two goals at the same minute keep the store’s order', () => {
    expect(ids([goal('second', '10:00'), goal('first', '10:00'), goal('early', '09:00')], [])).toEqual(['early', 'second', 'first']);
  });
  it('two events with the same start keep the order they came in, whatever their ends', () => {
    const long = { ...event(1, 600), end: 720 };
    expect(ids([], [long, event(2, 600)])).toEqual(['e1', 'e2']);
    expect(ids([], [event(2, 600), long])).toEqual(['e2', 'e1']);
  });
});
