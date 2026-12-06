import { describe, expect, it } from 'vitest';
import { fallback, hashOf, resolveStart } from './startpage.svelte';

describe('the start page', () => {
  it('a saved section is the start page; Horizons is one, by its empty id', () => {
    expect(resolveStart('reader')?.label).toBe('Reader');
    expect(resolveStart('')?.label).toBe('Horizons');
    expect(resolveStart('calendar')?.label).toBe('Calendar');
  });

  it('nothing saved, a section that’s gone, or not a string, is no choice', () => {
    for (const saved of [null, undefined, 'gone', 'messages', 42, ['reader'], { id: 'reader' }]) expect(resolveStart(saved)).toBeNull();
  });

  it('with no choice: a phone on the Calendar, anything else on Horizons, as before there was one', () => {
    expect(fallback(true).id).toBe('calendar');
    expect(fallback(false).id).toBe('');
  });

  it('a section’s address: Horizons is #/', () => {
    expect(hashOf('')).toBe('#/');
    expect(hashOf('calendar')).toBe('#/calendar');
    expect(hashOf('reader')).toBe('#/reader');
  });
});
