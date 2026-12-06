// Repeat rules in words, and which frequencies a horizon allows (the server checks the same).

import { periodLabel } from './format';
import { parse, type Horizon } from './periods';
import type { Day, Freq } from './store.svelte';

/** The days of the week, Monday first, as a weekly rule names them (loam.recurrence.DAYS), and each in words. */
export const DAYS: Day[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
export const DAY_NAMES: Record<Day, string> = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' };

/** Days in words, in the week's order: "every day", "Mon–Fri", "Mon, Wed and Fri". */
export function daysText(days: Day[]): string {
  const on = DAYS.filter((d) => days.includes(d)).map((d) => DAY_NAMES[d]);
  if (on.length === 7) return 'every day';
  if (on.join() === 'Mon,Tue,Wed,Thu,Fri') return 'Mon–Fri';
  return on.length > 1 ? `${on.slice(0, -1).join(', ')} and ${on.at(-1)}` : (on[0] ?? 'no day');
}

export const FREQS_FOR: Record<Horizon, Freq[]> = {
  day: ['daily', 'weekdays', 'weekly', 'monthly', 'yearly'],
  week: ['weekly', 'monthly', 'yearly'],
  month: ['monthly', 'yearly'],
  quarter: ['yearly'],
  year: ['yearly'],
  life: [],
};

const fmt = (iso: string, opts: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...opts }).format(parse(iso));
const ordinal = (n: number) => `${n}${n % 10 === 1 && n !== 11 ? 'st' : n % 10 === 2 && n !== 12 ? 'nd' : n % 10 === 3 && n !== 13 ? 'rd' : 'th'}`;

/** "Every Tuesday, until 31 Dec 2026", "Monthly on the 31st (last day in shorter months)", "Every Mon, Wed and Fri".
 *  `anchor` is the date the rule counts from; `days` a weekly rule's chosen days. */
export function recurSummary(horizon: Horizon, freq: Freq, anchor: string, until: string | null, days: Day[] | null = null): string {
  const day = Number(anchor.slice(8));
  const text = (() => {
    if (horizon === 'day') {
      if (freq === 'daily') return 'Every day';
      if (freq === 'weekdays') return 'Every weekday';
      if (freq === 'weekly') return days?.length ? `Every ${daysText(days)}` : `Every ${fmt(anchor, { weekday: 'long' })}`;
      if (freq === 'monthly') return `Monthly on the ${ordinal(day)}${day > 28 ? ' (last day in shorter months)' : ''}`;
      return `Every year on ${fmt(anchor, { day: 'numeric', month: 'short' })}${anchor.slice(5) === '02-29' ? ' (28 Feb in other years)' : ''}`;
    }
    if (horizon === 'week') {
      if (freq === 'weekly') return 'Every week';
      if (freq === 'monthly') return `Every month, in the week of the ${ordinal(day)}`;
      return `Every year, in the week of ${fmt(anchor, { day: 'numeric', month: 'short' })}`;
    }
    if (horizon === 'month') return freq === 'monthly' ? 'Every month' : `Every year in ${fmt(anchor, { month: 'long' })}`;
    if (horizon === 'quarter') return `Every year in ${periodLabel('quarter', anchor).slice(0, 2)}`;
    return 'Every year';
  })();
  return until ? `${text}, until ${fmt(until, { day: 'numeric', month: 'short', year: 'numeric' })}` : text;
}
