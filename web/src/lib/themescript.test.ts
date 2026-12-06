import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

// public/theme.js as it is, run with a fake localStorage: loam was called titan before the rename, and its keys move once.
function run(stored: Record<string, string>) {
  const m = new Map(Object.entries(stored));
  const localStorage = {
    get length() { return m.size; },
    key: (i: number) => [...m.keys()][i] ?? null,
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, String(v)),
    removeItem: (k: string) => void m.delete(k),
  };
  const root = { dataset: {} as Record<string, string> };
  runInNewContext(readFileSync(new URL('../../public/theme.js', import.meta.url), 'utf8'), {
    localStorage, window: {},
    matchMedia: () => ({ matches: false, addEventListener: () => {} }),
    document: { documentElement: root, querySelectorAll: () => [] },
  });
  return { stored: Object.fromEntries(m), theme: root.dataset.theme };
}

describe('theme.js', () => {
  it('moves every key under the old name to the new one, once, before the theme is read', () => {
    const { stored, theme } = run({ 'titan.theme': 'dark', 'titan.board': '{"open":[1]}', 'other.key': 'x' });
    expect(stored).toEqual({ 'loam.theme': 'dark', 'loam.board': '{"open":[1]}', 'other.key': 'x' });
    expect(theme).toBe('dark');
    expect(run(stored).stored).toEqual(stored); // again: nothing left to move
  });

  it('keeps a key the new name already has, and drops the old one', () => {
    expect(run({ 'loam.theme': 'light', 'titan.theme': 'dark' })).toEqual({ stored: { 'loam.theme': 'light' }, theme: 'light' });
  });
});
