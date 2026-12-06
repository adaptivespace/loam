import { describe, expect, it } from 'vitest';
import { board, focusHash, focusOf } from './board.svelte';

describe('columns move together', () => {
  it('paging one column takes the others to the period holding its first day', () => {
    board.goTo('day', '2026-10-20');
    board.page('day', -2); // Tue 20 → Sun 18 Oct: the week before
    expect(board.periods).toMatchObject({ day: '2026-10-18', week: '2026-10-12', month: '2026-10-01', quarter: '2026-10-01', year: '2026-01-01' });
    board.goTo('week', '2026-10-19');
    board.page('week', 2); // week 43 → 45: Mon 2 Nov, so November
    expect(board.periods).toMatchObject({ day: '2026-11-02', week: '2026-11-02', month: '2026-11-01', quarter: '2026-10-01', year: '2026-01-01' });
    board.page('month', 2); // November → January: the 1st, in week 53, Q1 of 2027
    expect(board.periods).toMatchObject({ day: '2027-01-01', week: '2026-12-28', month: '2027-01-01', quarter: '2027-01-01', year: '2027-01-01' });
    board.page('year', -1);
    expect(board.periods).toMatchObject({ day: '2026-01-01', week: '2025-12-29', month: '2026-01-01', quarter: '2026-01-01', year: '2026-01-01' });
    expect(board.periods.life).toBeNull();
  });
  it('the picker goes through the same rule; Life has no period', () => {
    board.goTo('quarter', '2026-05-15');
    expect(board.periods).toMatchObject({ day: '2026-04-01', week: '2026-03-30', month: '2026-04-01', quarter: '2026-04-01' });
    board.goTo('life', null);
    expect(board.periods.quarter).toBe('2026-04-01');
  });
  it('a move lets go of the selection and the multi-selection, whichever way it comes; staying put keeps it', () => {
    board.now = Date.parse('2026-10-22T10:00:00Z');
    board.toNow();
    const moves: [string, () => void][] = [
      ['page', () => board.page('day', 1)], ['goTo', () => board.goTo('month', '2026-12-03')], ['toNow', () => board.toNow()],
      ['pageFocus', () => board.pageFocus(-1)],
    ];
    for (const [how, move] of moves) {
      [board.selected, board.multi] = ['g1', ['g1', 'g2']];
      move();
      expect([board.selected, board.multi], how).toEqual([null, []]);
    }
    board.toNow();
    [board.selected, board.multi] = ['g1', ['g1', 'g2']];
    board.toNow(); // already there
    board.goTo('day', '2026-10-22'); // the picker, on the day showing
    board.goTo('life', null);
    expect([board.selected, board.multi]).toEqual(['g1', ['g1', 'g2']]);
    [board.selected, board.multi] = [null, []];
  });
});

describe('focus mode', () => {
  it('reads from the hash and writes back to it', () => {
    expect(focusOf('#/calendar')).toBe('day');
    expect(focusOf('#/calendar/week')).toBe('week');
    expect(focusOf('#/calendar/')).toBe('day');
    for (const off of ['', '#/', '#/calendars', '#/settings', '#/reader', '#/reader/calendar']) expect(focusOf(off)).toBeNull();
    for (const f of ['day', 'week', null] as const) expect(focusOf(focusHash(f))).toBe(f);
  });
  it('Week focus opens on the next 7 days whatever was showing, and pages by seven; Week → Day', () => {
    board.now = Date.parse('2026-10-22T10:00:00Z'); // a Thursday
    board.toNow();
    board.setFocus('day');
    board.pageFocus(3); // Day focus on Sunday
    board.setFocus('week'); // Day → Week: from today all the same
    expect([board.focusWeek[0], board.focusWeek[6]]).toEqual(['2026-10-22', '2026-10-28']);
    board.pageFocus(1);
    expect(board.focusWeek[0]).toBe('2026-10-29');
    board.setFocus('day'); // today isn't among them: their first day
    expect(board.periods.day).toBe('2026-10-29');
    board.setFocus(null);
    board.goTo('week', '2026-10-19'); // f from the board's Week column on this week (Day column on its Monday): today
    board.setFocus('week');
    expect(board.focusWeek[0]).toBe('2026-10-22');
    board.pageFocus(2); // paged on, left, and back in (Back): the same seven days, no jump
    board.setFocus(null);
    board.setFocus('week');
    expect(board.focusWeek[0]).toBe('2026-11-05');
    board.setFocus(null);
    board.goTo('week', '2026-11-09'); // f from the board's Week column paged to week 46: Monday to Sunday
    board.setFocus('week');
    expect([board.focusWeek[0], board.focusWeek[6]]).toEqual(['2026-11-09', '2026-11-15']);
    board.goTo('day', '2026-10-20'); // seven days that hold today without starting at it (a goTo from elsewhere)
    board.setFocus('day'); // today is among them: today
    expect(board.periods.day).toBe('2026-10-22');
    board.setFocus(null);
  });
  it('Week pages back by seven days into the past, and a past week opens on today', () => {
    board.now = Date.parse('2026-10-22T10:00:00Z'); // a Thursday
    board.toNow();
    board.setFocus('week');
    board.pageFocus(-1); // from today's window, the seven days before it
    expect(board.focusWeek[0]).toBe('2026-10-15');
    board.setFocus('week'); // again, as each address change does (App's syncFocus): the past window stays
    expect(board.focusWeek[0]).toBe('2026-10-15');
    board.pageFocus(1);
    expect(board.focusWeek[0]).toBe('2026-10-22');
    board.setFocus(null);
    board.goTo('week', '2026-10-26'); // a Monday less than seven days on: back by seven goes past today
    board.setFocus('week');
    board.pageFocus(-1);
    expect(board.focusWeek[0]).toBe('2026-10-19');
    board.setFocus(null);
    board.goTo('week', '2026-10-05'); // f from a past week on the board
    board.setFocus('week');
    expect(board.focusWeek[0]).toBe('2026-10-22');
    board.setFocus('day');
    board.pageFocus(-2);
    expect(board.periods.day).toBe('2026-10-20');
    board.calendarOpen = true;
    board.setFocus(null); // leaving Calendar folds its list
    expect(board.calendarOpen).toBe(false);
    board.setFocus(null);
  });
});
