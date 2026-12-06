import { describe, expect, it } from 'vitest';
import vectors from '../../../tests/periods_vectors.json';
import { periodEnd, periodStart, shift, today, type Horizon } from './periods';

describe('periods (shared vectors)', () => {
  it.each(vectors.snap)('snap $horizon $date', (v) => {
    const start = periodStart(v.horizon as Horizon, v.date);
    expect(start).toBe(v.start);
    if (start) expect(periodEnd(v.horizon as Horizon, start)).toBe(v.end);
  });
  it.each(vectors.shift)('shift $horizon $start by $n', (v) => {
    expect(shift(v.horizon as Horizon, v.start, v.n)).toBe(v.result);
  });
  it.each(vectors.today)('today in $tz at $utc', (v) => {
    expect(today(v.tz, new Date(v.utc))).toBe(v.date);
  });
});
