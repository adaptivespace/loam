import { afterEach, describe, expect, it, vi } from 'vitest';
import { resolveLast } from './navthemes.svelte';

describe('a theme opens on the page used last there', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('a saved page counts only in its own theme; anything else is nothing saved', () => {
    expect(resolveLast({ plan: 'calendar', read: 'highlights', explore: 'knowledge', do: 'contacts' }))
      .toEqual({ plan: 'calendar', read: 'highlights', explore: 'knowledge', do: 'contacts' });
    expect(resolveLast({ plan: '', read: 'chat', explore: 'gone', do: 42, more: 'reader' })).toEqual({ plan: '' });
    for (const saved of [null, 'reader', ['reader'], 7]) expect(resolveLast(saved)).toEqual({});
  });

  function storage(init: Record<string, string> = {}) {
    const m = new Map(Object.entries(init));
    return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), m };
  }
  async function fresh(s: unknown) {
    vi.resetModules(); // the store reads storage once, when it loads
    vi.stubGlobal('localStorage', s);
    return (await import('./navthemes.svelte')).navThemes;
  }

  it('each theme its first page until another is used; a visit is kept in this browser', async () => {
    const s = storage({ 'loam.theme-pages': '{"read":"reader","do":"gone"}' });
    const navThemes = await fresh(s);
    expect(['plan', 'read', 'explore', 'do'].map((t) => navThemes.page(t as never).id)).toEqual(['', 'reader', 'desk', 'chat']);
    navThemes.visit('calendar');
    navThemes.visit('contacts');
    for (const none of ['inbox', undefined, 'messages']) navThemes.visit(none);
    expect(navThemes.page('plan').id).toBe('calendar');
    expect(navThemes.page('do').id).toBe('contacts');
    expect(JSON.parse(s.m.get('loam.theme-pages')!)).toEqual({ read: 'reader', plan: 'calendar', do: 'contacts' });
    expect((await fresh(s)).page('plan').id).toBe('calendar');
  });

  it('blocked storage: used now, not remembered', async () => {
    const navThemes = await fresh({ getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } });
    navThemes.visit('highlights');
    expect(navThemes.page('read').id).toBe('highlights');
  });
});
