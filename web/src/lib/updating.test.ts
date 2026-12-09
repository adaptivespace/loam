import { describe, expect, it } from 'vitest';
import { asked, remember } from './updating';

const store = () => {
  const kept = new Map<string, string>();
  return { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v) };
};

describe('the update you asked for', () => {
  it('is remembered for an hour, then forgotten', () => {
    const s = store();
    expect(asked(s, 0)).toBeNull();
    remember('2026.12.1', s, 1_000);
    expect(asked(s, 1_000)).toBe('2026.12.1');
    expect(asked(s, 1_000 + 59 * 60_000)).toBe('2026.12.1');
    expect(asked(s, 1_000 + 60 * 60_000)).toBeNull();
    expect(asked(s, 0)).toBeNull(); // a clock set back: not "the last hour"
  });

  it('reads nothing it can’t make sense of', () => {
    const s = store();
    for (const kept of ['{', '[]', '{"version": 1, "at": 0}', '{"version": "2026.12.1"}']) {
      s.setItem('loam-update-asked', kept);
      expect(asked(s, 0)).toBeNull();
    }
  });
});
