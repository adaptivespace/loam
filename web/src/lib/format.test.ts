import { describe, expect, it } from 'vitest';
import { ago, calendarMeta, columnTitle, dayLabel, fileSize, nextRun, focusWeekTitle, isoWeek, linkify, notesAndImages, periodLabel, shortPeriod, splitTime, stamp, timeRange, zoned } from './format';

describe('format', () => {
  it('counts notes and images, with the verb that goes with them', () => {
    expect(notesAndImages(1, 0)).toEqual({ what: '1 note', verb: 'is' });
    expect(notesAndImages(0, 1)).toEqual({ what: '1 image', verb: 'is' });
    expect(notesAndImages(1, 1)).toEqual({ what: '1 note and 1 image', verb: 'are' });
    expect(notesAndImages(2000, 0)).toEqual({ what: '2,000 notes', verb: 'are' });
  });
  it('says a row’s time: a range, a start alone, or nothing', () => {
    expect([timeRange('09:30', '11:00'), timeRange('09:30', null), timeRange(null, null)]).toEqual(['09:30–11:00', '09:30', '']);
  });
  it('says Calendar’s week and calendars under its title', () => {
    const today = '2026-11-24'; // a Tuesday in week 48
    expect(calendarMeta('day', today, today, 2)).toBe('Week 48 · 23–29 Nov · 2 calendars');
    expect(calendarMeta('day', '2026-11-30', today, 1)).toBe('Week 49 · 30 Nov–6 Dec · 1 calendar');
    expect(calendarMeta('week', today, today, 0)).toBe('Next 7 days · 24–30 Nov');
    expect(calendarMeta('week', '2026-11-30', today, 2)).toBe('Week 49 · 30 Nov–6 Dec · 2 calendars');
    expect(calendarMeta('week', '2026-12-01', today, 0)).toBe('1–7 Dec · Tue–Mon');
    expect(calendarMeta('day', today, today, 2, 3, 5)).toBe('Week 48 · 23–29 Nov · 2 calendars · 3/5 done');
    expect(calendarMeta('week', today, today, 0, 0, 4)).toBe('Next 7 days · 24–30 Nov · 0/4 done');
  });
  it('shows file sizes as people read them', () => {
    expect(fileSize(0)).toBe('0 B');
    expect(fileSize(1023)).toBe('1023 B');
    expect(fileSize(1536)).toBe('1.5 KB');
    expect(fileSize(25 * 1024 * 1024)).toBe('25 MB');
    expect(fileSize(200 * 1024 * 1024)).toBe('200 MB');
    expect(fileSize(3 * 1024 ** 3)).toBe('3.0 GB');
  });
  it('labels periods', () => {
    expect(periodLabel('day', '2026-10-20')).toBe('Tue 20 Oct');
    expect(periodLabel('day', '2027-01-01')).toBe('Fri 1 Jan');
    expect(periodLabel('week', '2026-10-19')).toBe('W43 · 19–25 Oct');
    expect(periodLabel('week', '2026-12-28')).toBe('W53 · 28 Dec–3 Jan');
    expect(periodLabel('quarter', '2026-10-01')).toBe('Q4 2026');
  });
  it('has short pills for subgoals in other horizons', () => {
    expect(['day', 'week', 'month', 'quarter', 'year'].map((h) => shortPeriod(h as 'day', h === 'week' ? '2026-10-19' : '2026-10-01')))
      .toEqual(['1 Oct', 'W43', 'Oct', 'Q4', '2026']);
  });
  it('computes ISO weeks across years', () => {
    expect(isoWeek('2027-01-03')).toBe(53);
    expect(isoWeek('2027-01-04')).toBe(1);
    expect(isoWeek('2024-12-30')).toBe(1);
  });
  it('splits a trailing time and nothing else', () => {
    expect(splitTime('Standup 9:30')).toEqual({ title: 'Standup', start_time: '09:30', end_time: null });
    expect(splitTime('Call mum @9:30-10:15')).toEqual({ title: 'Call mum', start_time: '09:30', end_time: '10:15' });
    expect(splitTime('[Q014] Run 5k #health 7:00')).toEqual({ title: '[Q014] Run 5k #health', start_time: '07:00', end_time: null });
    expect(splitTime('Meet at 9:30 sharp').start_time).toBeNull();
    expect(splitTime('Bad 25:00').start_time).toBeNull();
    expect(splitTime('Backwards 10:00-9:00').start_time).toBeNull();
    expect(splitTime('9:30').start_time).toBeNull(); // a bare time is a title, not a time
  });
  it('reads the ways people type an hour: 7am, 7pm, 7h, 7h30, at 7', () => {
    const at = (t: string) => splitTime(t).start_time;
    expect(splitTime('Gym 7am')).toEqual({ title: 'Gym', start_time: '07:00', end_time: null });
    expect(splitTime('Gym at 7')).toEqual({ title: 'Gym', start_time: '07:00', end_time: null });
    expect(splitTime('Gym 7h')).toEqual({ title: 'Gym', start_time: '07:00', end_time: null });
    expect([at('Call 7pm'), at('Call 7 PM'), at('Call 7:30pm'), at('Call 12am'), at('Call 12pm'), at('Call 7h30'), at('Call 19h')])
      .toEqual(['19:00', '19:00', '19:30', '00:00', '12:00', '07:30', '19:00']);
    expect([at('Call At 9:30'), at('Call at 7am'), at('Call @7'), at('Call at 07')]).toEqual(['09:30', '07:00', '07:00', '07:00']);
    expect(splitTime('Call at 9:30-10:15')).toEqual({ title: 'Call', start_time: '09:30', end_time: '10:15' });
  });
  it('leaves what isn’t an hour on the clock in the title, a number on its own too', () => {
    const at = (t: string) => splitTime(t).start_time;
    expect(splitTime('Sprint 12')).toEqual({ title: 'Sprint 12', start_time: null, end_time: null });
    expect(splitTime('Buy 2')).toEqual({ title: 'Buy 2', start_time: null, end_time: null });
    expect([at('Gym 7'), at('Call 07'), at('Chapter 7-9')]).toEqual([null, null, null]);
    expect([at('Bad 24'), at('Bad 13pm'), at('Bad 0am'), at('Bad 7h60'), at('Bad at 24'), at('Room 101'), at('Version 2.5'), at('Q4 2026')])
      .toEqual([null, null, null, null, null, null, null, null]);
    expect([at('7'), at('at 7'), at('7am'), at('Meet at 7 sharp'), at('Run 5k'), at('Chat'), at('Gym 7 am pm')]).toEqual([null, null, null, null, null, null, null]);
  });
  it('finds links in text and leaves trailing punctuation out of them', () => {
    expect(linkify('Join https://meet.google.com/abc-defg-hij.')).toEqual([{ text: 'Join ' }, { text: 'https://meet.google.com/abc-defg-hij', href: 'https://meet.google.com/abc-defg-hij' }, { text: '.' }]);
    expect(linkify('(see http://x.y/a_(b)) and https://z.z?q=1&r=2\nnext')).toEqual([
      { text: '(see ' }, { text: 'http://x.y/a_(b)', href: 'http://x.y/a_(b)' }, { text: ') and ' }, { text: 'https://z.z?q=1&r=2', href: 'https://z.z?q=1&r=2' }, { text: '\nnext' },
    ]);
    expect(linkify('no links here')).toEqual([{ text: 'no links here' }]);
  });
  it('titles columns the way you’d say them', () => {
    const today = '2026-10-20';
    expect(columnTitle('day', '2026-10-20', today)).toEqual({ title: 'Today', sub: '20 October' });
    expect(columnTitle('day', '2026-10-21', today)).toEqual({ title: 'Tomorrow', sub: '21 October' });
    expect(columnTitle('day', '2026-10-23', today)).toEqual({ title: 'Friday', sub: '23 October' });
    expect(columnTitle('day', '2027-01-04', today)).toEqual({ title: 'Monday', sub: '4 January 2027' });
    expect(columnTitle('week', '2026-10-19', today)).toEqual({ title: 'Week 43', sub: '19–25 Oct' });
    expect(columnTitle('week', '2026-10-26', today)).toEqual({ title: 'Week 44', sub: '26 Oct–1 Nov' });
    expect(columnTitle('week', '2027-01-04', today)).toEqual({ title: 'Week 1', sub: '4–10 Jan 2027' });
    expect(columnTitle('week', '2026-12-28', today)).toEqual({ title: 'Week 53', sub: '28 Dec–3 Jan' });
    expect(columnTitle('month', '2026-10-01', today)).toEqual({ title: 'October', sub: '' });
    expect(columnTitle('quarter', '2027-01-01', today)).toEqual({ title: 'Q1', sub: '2027' });
    expect(columnTitle('year', '2026-01-01', today)).toEqual({ title: '2026', sub: '' });
    expect(columnTitle('life', null, today)).toEqual({ title: 'Life', sub: 'Someday' });
  });
  it('titles Week focus by where its seven days start', () => {
    const today = '2026-10-22'; // a Thursday
    expect(focusWeekTitle(today, today)).toEqual({ title: 'Next 7 days', sub: '22–28 Oct' });
    expect(focusWeekTitle('2026-10-29', today)).toEqual({ title: '29 Oct–4 Nov', sub: 'Thu–Wed' });
    expect(focusWeekTitle('2026-10-26', today)).toEqual({ title: 'Week 44', sub: '26 Oct–1 Nov' });
    expect(focusWeekTitle('2026-10-19', '2026-10-19')).toEqual({ title: 'Next 7 days', sub: '19–25 Oct' });
    expect(focusWeekTitle('2026-12-31', today)).toEqual({ title: '31 Dec–6 Jan', sub: 'Thu–Wed' });
  });
});

describe('zoned', () => {
  it('turns a Berlin wall time into UTC on both sides of the DST change', () => {
    expect(zoned('2026-10-24', '09:00', 'Europe/Berlin')).toBe('2026-10-24T07:00:00.000Z');
    expect(zoned('2026-10-26', '09:00', 'Europe/Berlin')).toBe('2026-10-26T08:00:00.000Z');
    expect(zoned('2026-10-21', '23:30', 'America/New_York')).toBe('2026-10-22T03:30:00.000Z');
  });
});

// docs/UI.md rule 25: one date format.
describe('the one date format', () => {
  const now = Date.parse('2026-11-24T12:00:00Z');
  it('says a day as "Tue 24 Nov" in this year and with its year in another', () => {
    expect(dayLabel('2026-11-17', '2026-11-24')).toBe('Tue 17 Nov');
    expect(dayLabel('2025-11-24', '2026-11-24')).toBe('24 Nov 2025');
    expect(dayLabel('2027-01-04', '2026-11-24')).toBe('4 Jan 2027');
  });
  it('is relative within a day, past or future, and a day past that', () => {
    expect(ago('2026-11-24T11:59:30Z', now)).toBe('just now');
    expect(ago('2026-11-24T11:55:00Z', now)).toBe('5m ago');
    expect(ago('2026-11-24T09:00:00Z', now)).toBe('3h ago');
    expect(ago('2026-11-24T14:00:00Z', now)).toBe('in 2h');
    expect(ago('2026-11-23T11:00:00Z', now)).toBe('Mon 23 Nov'); // 25h ago: no longer "1d ago"
    expect(ago('2025-06-02T08:00:00Z', now)).toBe('2 Jun 2025');
  });
  it('gives a moment its day and clock in loam\'s time zone once it is past a day', () => {
    expect(stamp('2026-11-24T10:00:00Z', 'Europe/Berlin', now)).toBe('2h ago');
    expect(stamp('2026-11-17T08:12:00Z', 'Europe/Berlin', now)).toBe('Tue 17 Nov, 09:12');
    expect(stamp('2026-11-16T23:30:00Z', 'Europe/Berlin', now)).toBe('Tue 17 Nov, 00:30'); // the zone's day, not UTC's
    expect(stamp('2025-03-01T10:00:00Z', 'UTC', now)).toBe('1 Mar 2025, 10:00');
  });
  it('names the day in loam\'s zone, not UTC\'s', () => {
    expect(ago('2026-11-22T23:30:00Z', now, 'Europe/Berlin')).toBe('Mon 23 Nov'); // 00:30 on the 23rd there
    expect(ago('2026-11-22T23:30:00Z', now, 'UTC')).toBe('Sun 22 Nov');
  });
  it('says when a run is next, or that it is due', () => {
    expect(nextRun('2026-11-24T14:00:00Z', now)).toBe('next in 2h');
    expect(nextRun('2026-11-24T11:00:00Z', now)).toBe('due now');
  });
});
