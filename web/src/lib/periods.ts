// Twin of loam/periods.py for instant navigation. Dates are 'YYYY-MM-DD' strings; all maths is in UTC
// so the browser's own timezone never leaks in. Both twins are tested against tests/periods_vectors.json.

export const HORIZONS = ['day', 'week', 'month', 'quarter', 'year', 'life'] as const;
export type Horizon = (typeof HORIZONS)[number];

const MONTHS: Partial<Record<Horizon, number>> = { month: 1, quarter: 3, year: 12 };
const DAY_MS = 86_400_000;

export const parse = (iso: string) => {
  const [y, m, d] = iso.split('-').map(Number);
  return Date.UTC(y, m - 1, d);
};
export const fmt = (ms: number) => new Date(ms).toISOString().slice(0, 10);
export const addDays = (iso: string, n: number) => fmt(parse(iso) + n * DAY_MS);

export function periodStart(h: Horizon, iso: string): string | null {
  const t = new Date(parse(iso));
  const y = t.getUTCFullYear();
  const m = t.getUTCMonth();
  switch (h) {
    case 'day': return iso;
    case 'week': return addDays(iso, -((t.getUTCDay() + 6) % 7));
    case 'month': return fmt(Date.UTC(y, m, 1));
    case 'quarter': return fmt(Date.UTC(y, m - (m % 3), 1));
    case 'year': return fmt(Date.UTC(y, 0, 1));
    case 'life': return null;
  }
}

export function shift(h: Horizon, start: string, n: number): string {
  if (h === 'day') return addDays(start, n);
  if (h === 'week') return addDays(start, 7 * n);
  const t = new Date(parse(start));
  return fmt(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + n * MONTHS[h]!, 1));
}

export const periodEnd = (h: Horizon, start: string) => addDays(shift(h, start, 1), -1);

/** Today's date in `tz` (an IANA name), regardless of the browser's timezone. */
export function today(tz: string, now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(now);
  const get = (type: string) => parts.find((p) => p.type === type)!.value;
  return `${get('year')}-${get('month')}-${get('day')}`;
}
