import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { dismiss, focus, hover, toast, toasts } from './toasts.svelte';

describe('toasts', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    [...toasts].forEach((t) => dismiss(t.id));
    vi.useRealTimers();
  });

  it('go after 5 s, an error after 9 s', () => {
    toast('Saved');
    toast('Failed', { tone: 'error' });
    vi.advanceTimersByTime(5000);
    expect(toasts.map((t) => t.message)).toEqual(['Failed']);
    vi.advanceTimersByTime(4000);
    expect(toasts).toEqual([]);
  });

  it('are held while a mouse is over them, so Undo can be reached, and stay their whole time after (WCAG 2.2.1)', () => {
    const id = toast('Highlighted', { action: { label: 'Undo', run: () => {} } });
    vi.advanceTimersByTime(4000);
    hover(id, 'mouse', true);
    vi.advanceTimersByTime(60_000);
    expect(toasts.map((t) => t.id)).toEqual([id]);
    hover(id, 'mouse', false);
    vi.advanceTimersByTime(4999);
    expect(toasts.map((t) => t.id)).toEqual([id]);
    vi.advanceTimersByTime(1);
    expect(toasts).toEqual([]);
  });

  it('are held while one of their buttons has the focus, whatever the pointer does', () => {
    const id = toast('Highlighted');
    focus(id, true);
    hover(id, 'pen', true);
    hover(id, 'pen', false);
    vi.advanceTimersByTime(60_000);
    expect(toasts.map((t) => t.id)).toEqual([id]);
    focus(id, false);
    vi.advanceTimersByTime(5000);
    expect(toasts).toEqual([]);
  });

  it('go when tapped: a finger doesn’t hold one, though a phone’s :hover sticks to it', () => {
    const id = toast('Highlighted');
    hover(id, 'touch', true); // a tap's pointerenter; its pointerleave may never come
    vi.advanceTimersByTime(5000);
    expect(toasts).toEqual([]);
  });

  it('hold nothing for one already gone', () => {
    const id = toast('Highlighted');
    vi.advanceTimersByTime(5000); // gone while the pointer comes over where it was
    const set = vi.spyOn(Map.prototype, 'set');
    hover(id, 'mouse', true);
    focus(id, true);
    const kept = set.mock.calls.filter(([key]) => key === id);
    set.mockRestore();
    expect(kept).toEqual([]);
  });

  it('keep three, the oldest going first', () => {
    ['a', 'b', 'c', 'd'].forEach((m) => toast(m));
    expect(toasts.map((t) => t.message)).toEqual(['b', 'c', 'd']);
  });
});
