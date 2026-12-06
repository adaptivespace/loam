import { afterEach, describe, expect, it, vi } from 'vitest';
import { bind, dispatch, HELP, KEYMAP, LISTED } from './keys';

const ev = (key: string, init: Partial<KeyboardEvent> = {}) =>
  ({ key, code: init.code ?? '', ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, isComposing: false,
     target: null, preventDefault: vi.fn(), ...init }) as unknown as KeyboardEvent;

const unbinds: (() => void)[] = [];
afterEach(() => unbinds.splice(0).forEach((u) => u()));

describe('keymap', () => {
  it('has unique ids and every P1 action', () => {
    const ids = KEYMAP.map((d) => d.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const id of ['new', 'rename', 'done', 'open', 'color', 'delete', 'undo', 'pushNext', 'movePicker', 'focus', 'today', 'help'])
      expect(ids).toContain(id);
  });

  it('routes to the top layer and stops at exclusive layers', () => {
    const low = vi.fn(), high = vi.fn();
    unbinds.push(bind({ new: low, done: low }));
    unbinds.push(bind({ new: high }, { exclusive: true }));
    dispatch(ev('n'));
    dispatch(ev('x'));
    expect(high).toHaveBeenCalledTimes(1);
    expect(low).not.toHaveBeenCalled();
  });

  it('ignores keys while typing in a field', () => {
    const fn = vi.fn();
    unbinds.push(bind({ new: fn }));
    expect(dispatch(ev('n', { target: { tagName: 'INPUT', isContentEditable: false } as unknown as EventTarget }))).toBe(false);
    expect(fn).not.toHaveBeenCalled();
  });

  it('handles the c-then-digit chord and Alt combos by physical key', () => {
    const color = vi.fn(), push = vi.fn(), done = vi.fn();
    unbinds.push(bind({ color, pushNext: push, done }));
    dispatch(ev('c'));
    dispatch(ev('3'));
    expect(color).toHaveBeenCalledWith(expect.objectContaining({ key: '3' }));
    dispatch(ev('3')); // without the chord a digit is a filter chip, not a color
    expect(color).toHaveBeenCalledTimes(1);
    dispatch(ev('≥', { altKey: true, code: 'Period' }));
    expect(push).toHaveBeenCalledOnce();
  });

  it('orders layers by priority, not by bind order', () => {
    const focus = vi.fn(), boardFn = vi.fn();
    unbinds.push(bind({ colNext: focus }, { priority: 1 }));
    unbinds.push(bind({ colNext: boardFn }));
    dispatch(ev('l'));
    expect(focus).toHaveBeenCalled();
    expect(boardFn).not.toHaveBeenCalled();
  });

  it('a handler returning false falls through to the layer below', () => {
    const low = vi.fn(), high = vi.fn(() => false as const);
    unbinds.push(bind({ escape: low }));
    unbinds.push(bind({ escape: high }));
    dispatch(ev('Escape'));
    expect(high).toHaveBeenCalled();
    expect(low).toHaveBeenCalled();
  });
});

describe('P2 keys', () => {
  it('Shift+arrow extends the selection instead of moving it; Tab and Shift+Tab differ', () => {
    const sel = vi.fn(), extend = vi.fn(), indent = vi.fn(), outdent = vi.fn();
    unbinds.push(bind({ selNext: sel, extendNext: extend, indent, outdent }));
    dispatch(ev('ArrowDown', { shiftKey: true }));
    dispatch(ev('Tab'));
    dispatch(ev('Tab', { shiftKey: true }));
    expect([sel.mock.calls.length, extend.mock.calls.length, indent.mock.calls.length, outdent.mock.calls.length]).toEqual([0, 1, 1, 1]);
  });

  it('a list of buttons: Enter and Space on a focused row are the row’s, its other keys loam’s; a Tab no layer takes is the browser’s', () => {
    const done = vi.fn(), rename = vi.fn(), sel = vi.fn(), indent = vi.fn(() => false as const);
    unbinds.push(bind({ done, rename, selNext: sel, indent })); // the board's Tab declines in the Calendar
    const row = { tagName: 'BUTTON', isContentEditable: false, closest: () => row } as unknown as EventTarget;
    expect([dispatch(ev('Enter', { target: row })), dispatch(ev(' ', { target: row }))]).toEqual([false, false]);
    expect([dispatch(ev('x', { target: row })), dispatch(ev('ArrowDown', { target: row }))]).toEqual([true, true]);
    const tab = ev('Tab', { target: row });
    expect(dispatch(tab)).toBe(false);
    expect(tab.preventDefault).not.toHaveBeenCalled(); // the focus moves on
    expect([rename, done, sel, indent].map((f) => f.mock.calls.length)).toEqual([0, 1, 1, 1]);
  });

  it('digits are filter chips unless they finish a color chord', () => {
    const chip = vi.fn(), color = vi.fn(), all = vi.fn();
    unbinds.push(bind({ filterChip: chip, color, filterAll: all }));
    dispatch(ev('2'));
    dispatch(ev('c'));
    dispatch(ev('2'));
    dispatch(ev('0'));
    expect([chip.mock.calls.length, color.mock.calls.length, all.mock.calls.length]).toEqual([1, 1, 1]);
  });

  it('the Inbox’s letters: t, m and x come as today, movePicker and done, w and d as place (y, Later, is gone: docs/UI.md, Inbox)', () => {
    const got: string[] = [];
    const as = (id: string) => (e: KeyboardEvent) => void got.push(`${e.key}:${id}`);
    unbinds.push(bind({ today: as('today'), movePicker: as('movePicker'), done: as('done'), place: as('place') }));
    for (const k of ['t', 'w', 'm', 'd', 'y', 'x']) dispatch(ev(k));
    expect(got).toEqual(['t:today', 'w:place', 'm:movePicker', 'd:place', 'x:done']);
  });

  it('the daily review’s letters (f): each reaches the row that has it first, u the review’s own', () => {
    const got: string[] = [];
    const as = (id: string) => (e: KeyboardEvent) => void got.push(`${e.key}:${id}`);
    unbinds.push(bind({ rename: as('rename'), selPrev: as('selPrev'), movePicker: as('movePicker'), colNext: as('colNext'), done: as('done'),
      open: as('open'), new: as('new'), focus: as('focus'), review: as('review') }));
    for (const k of ['Enter', 'k', 'm', 'l', 'x', 'o', 'n', 'f', 'u']) dispatch(ev(k));
    expect(got).toEqual(['Enter:rename', 'k:selPrev', 'm:movePicker', 'l:colNext', 'x:done', 'o:open', 'n:new', 'f:focus', 'u:review']);
    expect(KEYMAP.find((d) => d.id === 'review')?.keys).toEqual(['Enter', 'k', 'm', 'l', 'x', 'o', 'n', 'f', 'u']);
  });

  it('going through your highlights: `?` lists each key in the Highlights group, each reaches the row that has it first', () => {
    const rows = HELP.find((g) => g.name === 'Highlights')!.rows;
    expect(rows.map((d) => d.keys)).toEqual([['↓', 'j'], ['↑', 'k'], ['Enter', 'o'], ['f'], ['n'], ['Esc']]);
    expect(rows.filter((d) => 'id' in d).length).toBe(0); // listed only: none can be bound, and fire never
    // @ts-expect-error a listed row has no id to bind (svelte-check fails if it ever does)
    bind({ hlStar: () => {} })();
    const got: string[] = [];
    const as = (id: string) => (e: KeyboardEvent) => void got.push(`${e.key}:${id}`);
    unbinds.push(bind({ selNext: as('selNext'), selPrev: as('selPrev'), rename: as('rename'), open: as('open'), focus: as('focus'),
      new: as('new'), escape: as('escape') }));
    for (const k of ['ArrowDown', 'j', 'ArrowUp', 'k', 'Enter', 'o', 'f', 'n', 'Escape']) dispatch(ev(k));
    expect(got).toEqual(['ArrowDown:selNext', 'j:selNext', 'ArrowUp:selPrev', 'k:selPrev', 'Enter:rename', 'o:open', 'f:focus', 'n:new',
      'Escape:escape']);
  });

  it('the Inbox’s contact decisions: a and Shift X are their own rows, n comes as new and x as done', () => {
    const got: string[] = [];
    const as = (id: string) => (e: KeyboardEvent) => void got.push(`${e.key}:${id}`);
    unbinds.push(bind({ decide: as('decide'), decideNote: as('decideNote'), new: as('new'), done: as('done') }));
    for (const k of ['a', 'n', 'x', 'X']) dispatch(ev(k));
    expect(got).toEqual(['a:decide', 'n:new', 'x:done', 'X:decideNote']);
  });

  it('`?` lists the Inbox’s and the daily review’s keys a row each, every key their dispatch rows have', () => {
    const shown = (name: string) => HELP.find((g) => g.name === name)!.rows.map((d) => `${d.keys.join(' / ')}: ${d.label}`);
    expect(shown('Inbox')).toEqual(['t: Today', 'w: This week', 'm: This month', 'd: Pick a date · Allow for 30 days…', 'x: Dismiss or refuse',
      'a / o: Add, apply, go to Send…', 'n: New contact · Allow from now on…', 'Shift X: The same, with a note…']);
    expect(shown('Daily review')).toEqual(['Enter / k: Keep', 'm: More often', 'l: Less often', 'x: Not again',
      'o: Open in its article, book or episode', 'n: Add or edit the note', 'f: Favorite or unfavorite', 'u: Undo the last answer']);
    const unlisted = KEYMAP.filter((d) => d.listed === false);
    expect(unlisted.map((d) => d.id)).toEqual(['place', 'decide', 'decideNote', 'review']);
    for (const group of new Set(unlisted.map((d) => d.group))) {
      const rows = HELP.find((g) => g.name === group)!.rows;
      const keys = unlisted.filter((d) => d.group === group).flatMap((d) => d.keys);
      expect(rows.flatMap((r) => r.keys).sort()).toEqual(keys.sort()); // each key once, none its dispatch rows don't have
      expect(rows.some((r) => 'id' in r)).toBe(false);
    }
  });

  it('every row `?` lists has keys and a label, and every listed KEYMAP row and LISTED row is in it', () => {
    const rows = HELP.flatMap((g) => g.rows);
    for (const r of rows) {
      expect(r.keys.length, r.label).toBeGreaterThan(0);
      expect(r.label.trim(), r.keys.join(' ')).not.toBe('');
    }
    for (const d of [...KEYMAP.filter((d) => d.listed !== false), ...LISTED]) expect(rows).toContain(d);
    expect(HELP.map((g) => g.name)).toEqual(['Navigate', 'Capture & edit', 'Move', 'Inbox', 'Daily review', 'Highlights', 'Chat', 'Filter']);
    expect(HELP.every((g) => g.rows.length)).toBe(true);
  });

  it('none of the Highlights keys fires while typing in a field', () => {
    const fn = vi.fn();
    unbinds.push(bind({ selNext: fn, selPrev: fn, rename: fn, open: fn, focus: fn, new: fn, escape: fn }));
    for (const tagName of ['INPUT', 'TEXTAREA']) {
      const target = { tagName, isContentEditable: false } as unknown as EventTarget;
      for (const k of ['ArrowDown', 'j', 'ArrowUp', 'k', 'Enter', 'o', 'f', 'n', 'Escape']) expect(dispatch(ev(k, { target }))).toBe(false);
    }
    expect(fn).not.toHaveBeenCalled();
  });

  it('Ctrl/Cmd+K works even while typing; plain keys do not', () => {
    const search = vi.fn(), tag = vi.fn();
    unbinds.push(bind({ search, tag }));
    const input = { tagName: 'INPUT', isContentEditable: false } as unknown as EventTarget;
    dispatch(ev('k', { metaKey: true, target: input }));
    dispatch(ev('#', { shiftKey: true, target: input }));
    dispatch(ev('#', { shiftKey: true }));
    expect([search.mock.calls.length, tag.mock.calls.length]).toEqual([1, 1]);
  });
});
