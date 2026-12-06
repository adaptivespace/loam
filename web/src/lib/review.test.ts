import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, HttpError } from './api';
import { ANSWERS, current, ending, position, type Card, type Review } from './review';
import { reviewing } from './review.svelte';

const card = (id: string, done = false): Card => ({
  id, document_id: 'd', content: `Passage ${id}`, notes: '', tags: [], favorite: false, offset: null, created_at: null, updated_at: null, reader_url: null,
  document: { id: 'd', title: 'On choosing', author: null, site_name: null }, done,
});
const day = (done: boolean[], tomorrow = 3): Review => ({
  date: '2026-10-20', highlights: done.map((d, i) => card(`h${i}`, d)), left: done.filter((d) => !d).length, reviewed: done.filter(Boolean).length, tomorrow,
});

describe('the daily review', () => {
  it('shows the first highlight not answered today, wherever answers left it', () => {
    expect(current(day([false, false, false]))?.id).toBe('h0');
    expect(current(day([true, false, false]))?.id).toBe('h1'); // answered: the next
    expect(current(day([false, true, false]))?.id).toBe('h0'); // the first undone: back where it was
    const r = day([true, true, false]);
    expect(position(r, current(r)!)).toBe('3 of 3');
  });

  it('ends when every one is answered, or with nothing to review', () => {
    expect(current(day([true, true]))).toBeNull();
    expect(current(day([]))).toBeNull();
    expect(current(null)).toBeNull();
    expect(ending(day([true, true, true, true, true], 3))).toBe('You reviewed 5 highlights today. Tomorrow: 3 highlights.');
    expect(ending(day([true], 1))).toBe('You reviewed 1 highlight today. Tomorrow: 1 highlight.');
    expect(ending(day([true], 0))).toBe('You reviewed 1 highlight today. Nothing is due tomorrow.');
  });

  it('takes a star as no answer: the card stays where it is, starred', () => {
    reviewing.now = day([false, false]);
    reviewing.starred('h0', true);
    expect(current(reviewing.now)?.id).toBe('h0');
    expect([reviewing.now.highlights.map((h) => h.favorite), reviewing.now.left]).toEqual([[true, false], 2]);
    reviewing.starred('h0', false);
    expect(reviewing.now.highlights[0].favorite).toBe(false);
  });

  it('answers with the keys the keymap row lists, Keep first', () => {
    expect(ANSWERS.map((a) => [a.id, a.key])).toEqual([['keep', 'k'], ['more', 'm'], ['less', 'l'], ['never', 'x']]);
  });
});

describe('a stale card', () => {
  afterEach(() => vi.restoreAllMocks());

  it('loads today’s set again when loam says it isn’t today’s, or was answered elsewhere; not for any other refusal', async () => {
    const fresh = day([true, false]);
    const get = vi.spyOn(api, 'get').mockResolvedValue(fresh);
    for (const [code, again] of [['not_today', 1], ['answered', 1], ['not_found', 0]] as const) {
      get.mockClear();
      reviewing.now = day([false, false]);
      vi.spyOn(api, 'post').mockRejectedValueOnce(new HttpError(409, code, 'refused'));
      const done = await reviewing.answer('h0', 'keep');
      expect(done).toEqual({ ok: false, code, message: 'refused' });
      expect([get.mock.calls.length, current(reviewing.now)?.id]).toEqual(again ? [1, 'h1'] : [0, 'h0']);
    }
  });
});

describe('a look that overlapped an answer', () => {
  afterEach(() => vi.restoreAllMocks());

  it('is dropped: the card the answer moved on from never comes back', async () => {
    let answer!: (r: Review) => void;
    vi.spyOn(api, 'get').mockReturnValue(new Promise((ok) => (answer = ok as (r: Review) => void)));
    vi.spyOn(api, 'post').mockResolvedValue(day([true, false]));
    reviewing.now = day([false, false]); // the set as the tab last showed it, while its own look is out
    const look = reviewing.load();
    expect(await reviewing.answer('h0', 'keep')).toMatchObject({ ok: true });
    answer(day([false, false])); // loam read the set before the answer was saved, and answered after it
    await look;
    expect(current(reviewing.now)?.id).toBe('h1');
  });

  it('is shown when the answer that overlapped it failed: nothing newer was shown', async () => {
    let answer!: (r: Review) => void;
    vi.spyOn(api, 'get').mockReturnValue(new Promise((ok) => (answer = ok as (r: Review) => void)));
    vi.spyOn(api, 'post').mockRejectedValue(new HttpError(500, 'error', 'loam is down'));
    reviewing.now = day([false, false]);
    const look = reviewing.load();
    expect(await reviewing.answer('h0', 'keep')).toMatchObject({ ok: false, code: 'error' });
    answer(day([true, false])); // today's set, as another tab left it
    await look;
    expect(current(reviewing.now)?.id).toBe('h1');
  });

  it('is dropped when a later look was shown first', async () => {
    const answers: ((r: Review) => void)[] = [];
    vi.spyOn(api, 'get').mockImplementation(() => new Promise((ok) => answers.push(ok as (r: Review) => void)));
    reviewing.now = day([false, false]);
    const [older, newer] = [reviewing.load(), reviewing.load()];
    answers[1](day([true, false]));
    await newer;
    answers[0](day([false, false]));
    await older;
    expect(current(reviewing.now)?.id).toBe('h1');
  });

  it('is shown when no answer overlapped it', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(day([true, false]));
    reviewing.now = day([false, false]);
    await reviewing.load();
    expect(current(reviewing.now)?.id).toBe('h1');
  });
});
