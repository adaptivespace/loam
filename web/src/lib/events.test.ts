import { describe, expect, it, vi } from 'vitest';
import { api, HttpError } from './api';
import { board } from './board.svelte';
import { busyMinutes, events, keptEvents, type CalEvent } from './events.svelte';
import { offline } from './offline';

const base: Omit<CalEvent, 'id' | 'title' | 'start' | 'end' | 'all_day'> = {
  source_id: 1, integration_id: 1, key: 'k', location: null, url: null, busy: 'busy', status: null, series: false, description: null,
  tags: ['work'], color: '#123456', calendar: 'Work', integration: 'Outlook', goal_ids: [], writable: false, fetched_at: '2026-10-20T00:00:00.000Z',
};
const timed = (id: number, start: string, end: string, busy: CalEvent['busy'] = 'busy'): CalEvent => ({ ...base, id, title: `e${id}`, start, end, all_day: false, busy });
const allDay = (id: number, start: string, end: string): CalEvent => ({ ...base, id, title: `a${id}`, start, end, all_day: true });

describe('events on a local day (Europe/Berlin)', () => {
  board.tz = 'Europe/Berlin';
  events.events = {
    1: timed(1, '2026-10-21T12:00:00.000Z', '2026-10-21T13:00:00.000Z'), // 14:00–15:00 local (summer time)
    2: timed(2, '2026-10-21T22:30:00.000Z', '2026-10-21T23:00:00.000Z'), // 00:30–01:00 on the 22nd local
    3: timed(3, '2026-10-20T21:00:00.000Z', '2026-10-21T07:00:00.000Z'), // overnight: 23:00 on the 20th to 09:00 on the 21st
    4: allDay(4, '2026-10-21', '2026-10-23'), // 21st and 22nd
    5: timed(5, '2026-10-28T08:00:00.000Z', '2026-10-28T08:30:00.000Z', 'free'), // 09:00 local after the DST change
    6: timed(6, '2026-10-21T13:00:00.000Z', '2026-10-21T13:00:00.000Z'), // zero length
  };

  it('converts UTC to local minutes and splits overnight events across days', () => {
    const on21 = events.onDay('2026-10-21').map((p) => [p.event.id, p.start, p.end]);
    expect(on21).toEqual([[4, 0, 1440], [3, 0, 540], [1, 840, 900], [6, 900, 900]]);
    expect(events.onDay('2026-10-22').map((p) => [p.event.id, p.start, p.end])).toEqual([[4, 0, 1440], [2, 30, 60]]);
    expect(events.onDay('2026-10-20').map((p) => [p.event.id, p.start, p.end])).toEqual([[3, 1380, 1440]]);
    expect(events.onDay('2026-10-23')).toEqual([]);
    expect(events.onDay('2026-10-28').map((p) => [p.event.id, p.start])).toEqual([[5, 540]]);
  });

  it('counts busy minutes inside working hours, ignoring free and all-day events', () => {
    expect(busyMinutes(events.onDay('2026-10-21'))).toBe(120 + 60); // 07:00–09:00 of the overnight one, plus 14:00–15:00
    expect(busyMinutes(events.onDay('2026-10-28'))).toBe(0);
    expect(busyMinutes(events.onDay('2026-10-22'))).toBe(0); // 00:30 is outside 07–21
  });

  it('lists a range once per event and finds events linked to a goal', () => {
    events.events[1] = { ...events.events[1], goal_ids: ['g1'] };
    expect(events.inRange('2026-10-21', '2026-10-23').map((e) => e.id).sort()).toEqual([1, 2, 3, 4, 6]);
    expect(events.linkedTo('g1').map((e) => e.id)).toEqual([1]);
    expect(events.linkedTo('nope')).toEqual([]);
  });

  it('says when a date is past the loaded window', () => {
    events.window = { from: '2026-08-21', to: '2027-11-24' };
    events.calendars = [{ source_id: 1, integration_id: 1, name: 'Work', color: null, integration: 'Outlook', health: 'ok', last_success_at: null, last_error: null, tags: [], writable: false, time_block: false }];
    expect(events.beyondWindow('2026-10-21')).toBeNull();
    expect(events.beyondWindow('2027-11-24')).toBe('2027-11-24');
    expect(events.beyondWindow('2026-01-01')).toBe('2027-11-24');
    events.calendars = [];
    expect(events.beyondWindow('2028-01-01')).toBeNull(); // nothing connected: nothing to say
  });
});

describe('events offline', () => {
  const reply = (...list: CalEvent[]) => ({ events: list, calendars: [], window: { from: '2026-11-01', to: '2027-01-01' } });

  it('never brings back an event deleted on this page from what’s kept', async () => {
    board.tz = 'Europe/Berlin';
    const a = timed(101, '2026-11-25T09:00:00.000Z', '2026-11-25T10:00:00.000Z'), b = timed(102, '2026-11-25T11:00:00.000Z', '2026-11-25T12:00:00.000Z');
    vi.spyOn(offline, 'read').mockResolvedValueOnce(reply(a, b));
    await events.load('2026-11-25', '2026-11-26');
    vi.spyOn(api, 'del').mockResolvedValue(undefined);
    vi.spyOn(offline, 'read').mockRejectedValue(new HttpError(0, 'offline', 'Server unreachable')); // its refresh, too
    await events.remove(102);
    vi.spyOn(offline, 'kept').mockResolvedValue(reply(a, b));
    await events.load('2026-11-23', '2026-11-30'); // wider days, not loaded yet: from what's kept
    expect(events.events[102]).toBeUndefined();
    expect(events.events[101]).toBeDefined();
    vi.restoreAllMocks();
  });

  it('keeps no description or link, which carry dial-ins and passcodes, and nothing to edit from what’s kept', () => {
    const e = { ...timed(103, '2026-11-25T09:00:00.000Z', '2026-11-25T10:00:00.000Z'), description: 'Code 4471', url: 'https://example.org/j/1?pwd=x', location: 'Room 1', writable: true };
    const [kept] = keptEvents(reply(e)).events;
    expect(kept).toEqual({ ...e, description: null, url: null, writable: false });
  });
});
