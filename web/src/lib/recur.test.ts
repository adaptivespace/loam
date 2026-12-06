import { describe, expect, it } from 'vitest';
import { FREQS_FOR, daysText, recurSummary } from './recur';

describe('repeat summaries', () => {
  it('says what the rule does', () => {
    expect(recurSummary('day', 'weekly', '2026-10-20', '2026-12-31')).toBe('Every Tuesday, until 31 Dec 2026');
    expect(recurSummary('day', 'daily', '2026-10-20', null)).toBe('Every day');
    expect(recurSummary('day', 'weekdays', '2026-10-26', null)).toBe('Every weekday');
    expect(recurSummary('day', 'weekdays', '2026-10-26', '2026-12-31')).toBe('Every weekday, until 31 Dec 2026');
    expect(recurSummary('day', 'monthly', '2027-01-31', null)).toBe('Monthly on the 31st (last day in shorter months)');
    expect(recurSummary('day', 'monthly', '2026-10-22', null)).toBe('Monthly on the 22nd');
    expect(recurSummary('day', 'yearly', '2028-02-29', null)).toBe('Every year on 29 Feb (28 Feb in other years)');
    expect(recurSummary('week', 'weekly', '2026-10-19', null)).toBe('Every week');
    expect(recurSummary('month', 'yearly', '2026-10-01', null)).toBe('Every year in October');
    expect(recurSummary('quarter', 'yearly', '2026-10-01', null)).toBe('Every year in Q4');
    expect(recurSummary('day', 'weekly', '2026-10-24', null, ['sat', 'mon', 'wed'])).toBe('Every Mon, Wed and Sat');
    expect(recurSummary('day', 'weekly', '2026-10-24', '2026-12-31', ['sun'])).toBe('Every Sun, until 31 Dec 2026');
  });

  it('says days in words, in the week’s order', () => {
    expect(daysText(['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'])).toBe('every day');
    expect(daysText(['fri', 'thu', 'wed', 'tue', 'mon'])).toBe('Mon–Fri');
    expect(daysText(['sun', 'sat'])).toBe('Sat and Sun');
    expect(daysText(['tue'])).toBe('Tue');
  });

  it('offers weekdays to a day goal only, as the server allows (loam/recurrence.py ALLOWED)', () => {
    expect(FREQS_FOR.day).toEqual(['daily', 'weekdays', 'weekly', 'monthly', 'yearly']);
    expect(Object.entries(FREQS_FOR).filter(([, freqs]) => freqs.includes('weekdays')).map(([h]) => h)).toEqual(['day']);
  });
});
