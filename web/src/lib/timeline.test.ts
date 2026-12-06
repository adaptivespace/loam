import { describe, expect, it } from 'vitest';
import { layoutLanes, snap, toHHMM, toMinutes } from './timeline';

describe('timeline', () => {
  it('converts and snaps', () => {
    expect(toMinutes('09:30')).toBe(570);
    expect(toHHMM(570)).toBe('09:30');
    expect(snap(577)).toBe(570);
    expect(snap(578)).toBe(585);
    expect(snap(24 * 60 + 40)).toBe(24 * 60 - 15);
  });

  it('lays out overlaps side by side and lets separate clusters use full width', () => {
    const lanes = layoutLanes([
      { id: 'a', start: 540, end: 600 },
      { id: 'b', start: 555, end: 585 },
      { id: 'c', start: 590, end: 620 }, // overlaps a, reuses b's lane
      { id: 'd', start: 700, end: 730 }, // alone
    ]);
    expect(lanes.get('a')).toEqual({ lane: 0, lanes: 2 });
    expect(lanes.get('b')).toEqual({ lane: 1, lanes: 2 });
    expect(lanes.get('c')).toEqual({ lane: 1, lanes: 2 });
    expect(lanes.get('d')).toEqual({ lane: 0, lanes: 1 });
  });
});
