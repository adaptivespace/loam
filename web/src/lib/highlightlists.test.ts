// The Highlights page's lists (lib/highlights.svelte.ts) loaded again in place: a return from a
// document past Documents' first page finds it still listed, and the Favorites list keeps as many as it showed.
// And a star sent from a document's highlights (reading.favorite).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, HttpError } from './api';
import type { Favorite, Highlight } from './highlights';
import { Favorites } from './highlights.svelte';
import type { Doc, Listing } from './reading';
import { reading, Reading } from './reading.svelte';
import { Stars } from './stars.svelte';

const docs = (n: number) => Array.from({ length: n }, (_, i) => ({ id: `d${i}`, title: `Doc ${i}` }) as Doc);
const ALL = docs(120);

/** The server's list: `limit` from `offset`, as /reading/documents answers. */
function documents(path: string): Listing {
  const p = new URL(path, 'http://x').searchParams;
  const [offset, limit] = [Number(p.get('offset')), Number(p.get('limit'))];
  return { documents: ALL.slice(offset, offset + limit), total: ALL.length, counts: { new: 0, archive: 0, highlighted: ALL.length } } as unknown as Listing;
}

const fav = (i: number) => ({ id: `h${i}`, document_id: 'd0', content: `Passage ${i}`, favorite: true }) as Favorite;
const FAVS = Array.from({ length: 70 }, (_, i) => fav(i));
function starred(path: string) {
  const p = new URL(path, 'http://x').searchParams;
  const [offset, limit] = [Number(p.get('offset')), Number(p.get('limit'))];
  return { highlights: FAVS.slice(offset, offset + limit), total: FAVS.length };
}

afterEach(() => vi.restoreAllMocks());

describe('Documents, again in place', () => {
  it('keeps every page it showed, so a document past the first is still listed', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => documents(path));
    const list = new Reading(true);
    await list.load();
    await list.loadMore();
    await list.loadMore();
    expect(list.docs).toHaveLength(120);
    await list.reload();
    expect(list.docs.map((d) => d.id)).toEqual(ALL.map((d) => d.id));
    await list.load(); // from the top, as a search or a tab does
    expect(list.docs).toHaveLength(50);
  });

  it('asks for at most 200 at a time, and a page at least the first time', async () => {
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => documents(path));
    const list = new Reading(true);
    await list.reload();
    expect(list.docs).toHaveLength(50);
    expect(get.mock.calls.map(([p]) => new URL(p, 'http://x').searchParams.get('limit'))).toEqual(['50']);
  });

  it('keeps what it had when loam can’t be asked', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => documents(path));
    const list = new Reading(true);
    await list.load();
    vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'));
    await list.reload();
    expect([list.docs.length, list.failed]).toEqual([50, true]);
  });
});

describe('Documents’ filter', () => {
  it('asks for all, articles, books or podcasts only, and the Reader’s list never names a kind', async () => {
    const asked: string[] = [];
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => (asked.push(path), documents(path)));
    const list = new Reading(true);
    for (const kinds of ['all', 'articles', 'books', 'podcasts'] as const) {
      list.kinds = kinds;
      await list.load();
    }
    expect(asked.map((p) => new URL(p, 'http://x').searchParams.get('kind'))).toEqual([null, 'articles', 'books', 'podcasts']);
    const inbox = new Reading();
    inbox.kinds = 'podcasts';
    await inbox.load();
    expect(asked.at(-1)).not.toContain('kind=');
  });
});

describe('Favorites, again in place', () => {
  it('keeps as many as it showed, newest starred first, and a star taken back leaves at once', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => starred(path));
    const favorites = new Favorites();
    await favorites.load();
    expect([favorites.list?.length, favorites.total, favorites.more]).toEqual([50, 70, true]);
    await favorites.loadMore();
    expect([favorites.list?.length, favorites.more]).toEqual([70, false]);
    await favorites.reload();
    expect(favorites.list?.map((h) => h.id)).toEqual(FAVS.map((h) => h.id));
    favorites.drop(FAVS[3]);
    expect([favorites.list?.length, favorites.total, favorites.list?.some((h) => h.id === 'h3')]).toEqual([69, 69, false]);
  });

  it('asks for the next page once while it’s on its way (Show more, ↓, a seek), again once the list changed', async () => {
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => starred(path));
    const favorites = new Favorites();
    await favorites.load();
    const offsets = () => get.mock.calls.slice(1).map(([p]) => new URL(p, 'http://x').searchParams.get('offset'));
    const [a, b, c] = [favorites.loadMore(), favorites.loadMore(), favorites.seek('h60')];
    expect(await Promise.all([a, b, c])).toEqual([true, true, undefined]);
    expect([favorites.list?.length, offsets()]).toEqual([70, ['50']]);
    get.mockImplementation(async (path: string) => documents(path));
    const list = new Reading(true);
    await list.load();
    get.mockClear();
    await Promise.all([list.loadMore(), list.loadMore()]);
    await list.loadMore(); // the one before has answered: the next
    expect([list.docs.length, get.mock.calls.map(([p]) => new URL(p, 'http://x').searchParams.get('offset'))]).toEqual([120, ['50', '100']]);
  });

  it('reads on to a favorite past the first page, and stops when there are no more, or a page brings nothing', async () => {
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => starred(path));
    const favorites = new Favorites();
    await favorites.load();
    await favorites.seek('h3'); // listed: nothing asked
    expect([favorites.list?.length, get.mock.calls.length]).toEqual([50, 1]);
    await favorites.seek('h60');
    expect([favorites.list?.length, get.mock.calls.length]).toEqual([70, 2]);
    await favorites.seek('gone'); // none left to read
    expect(get.mock.calls.length).toBe(2);

    const stuck = new Favorites();
    await stuck.load();
    get.mockImplementation(async () => ({ highlights: [], total: 70 })); // the server says there are more, and has none
    await stuck.seek('gone');
    expect([stuck.list?.length, get.mock.calls.length]).toEqual([50, 4]);
  });

  it('finds it when the list loads again meanwhile, whichever is asked first (a return to the page while a link is opened)', async () => {
    // The first page answers last: a load again in place is slower than the page after it.
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (new URL(path, 'http://x').searchParams.get('offset') === '0') await new Promise((r) => setTimeout(r, 5));
      return starred(path);
    });
    for (const seekFirst of [true, false]) {
      const favorites = new Favorites();
      await favorites.load();
      const both = seekFirst ? [favorites.seek('h60'), favorites.reload()] : [favorites.reload(), favorites.seek('h60')];
      await Promise.all(both);
      expect([seekFirst, favorites.list?.some((h) => h.id === 'h60')]).toEqual([seekFirst, true]);
    }
  });
});

describe('a next page asked for while a load is on its way', () => {
  /** Answers as the server does, but the first request `held` matches waits till `release()`. */
  function held(match: (p: URLSearchParams) => boolean, answer: (path: string) => unknown) {
    let release = () => {};
    let waiting = true;
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (waiting && match(new URL(path, 'http://x').searchParams)) {
        waiting = false;
        await new Promise<void>((ok) => (release = ok));
      }
      return answer(path) as never;
    });
    const asked = () => get.mock.calls.map(([p]) => new URL(p, 'http://x').searchParams);
    return { asked, release: () => release() };
  }

  it('is the next page of the new search, asked once its first page is in, so no rows are skipped', async () => {
    const { asked, release } = held((p) => p.get('q') === 'doc', documents);
    const list = new Reading(true);
    await list.load();
    await list.loadMore();
    expect(list.docs).toHaveLength(100);
    list.q = 'doc';
    const [loading, more] = [list.load(), list.loadMore()]; // you typed a search, then pressed ↓ at the last row
    expect(asked().length).toBe(3); // the search's first page only, so far
    release();
    await Promise.all([loading, more]);
    expect(asked().slice(2).map((p) => [p.get('q'), p.get('offset')])).toEqual([['doc', '0'], ['doc', '50']]);
    expect(list.docs.map((d) => d.id)).toEqual(ALL.slice(0, 100).map((d) => d.id));
  });

  it('started after a load, is a new request, not the dropped one on its way', async () => {
    const { asked, release } = held((p) => p.get('offset') === '50', documents);
    const list = new Reading(true);
    await list.load();
    const dropped = list.loadMore(); // its answer is held
    const after = [list.load(), list.loadMore()]; // the list from the top again, and its next page
    await Promise.all(after);
    release();
    await dropped;
    expect(asked().map((p) => p.get('offset'))).toEqual(['0', '50', '0', '50']);
    expect(list.docs.map((d) => d.id)).toEqual(ALL.slice(0, 100).map((d) => d.id));
  });

  it('is none while a search failed: the list before isn’t paged at its length, asked meanwhile or after', async () => {
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => documents(path));
    const list = new Reading(true);
    await list.load();
    await list.loadMore();
    get.mockImplementation(async (path: string) => {
      if (new URL(path, 'http://x').searchParams.get('q')) throw new Error('offline');
      return documents(path);
    });
    list.q = 'doc';
    await Promise.all([list.load(), list.loadMore()]); // ↓ at the last row while the search is on its way
    await list.loadMore(); // Show more after
    expect([list.failed, list.more, list.docs.length, get.mock.calls.length]).toEqual([true, false, 100, 3]);
  });

  it('asks nothing once the load it waited for listed them all', async () => {
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => starred(path));
    const favorites = new Favorites();
    await favorites.load();
    await favorites.loadMore();
    get.mockClear();
    await Promise.all([favorites.reload(), favorites.loadMore()]); // all 70 again, in one request
    expect([favorites.list?.length, get.mock.calls.length]).toEqual([70, 1]);
  });

  it('on Favorites is the next page of the list as it loads again', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => starred(path));
    const favorites = new Favorites();
    await favorites.load();
    await favorites.loadMore();
    const { asked, release } = held((p) => p.get('offset') === '0', starred);
    const [loading, more] = [favorites.load(), favorites.loadMore()];
    release();
    expect(await Promise.all([loading, more])).toEqual([undefined, true]);
    expect(asked().map((p) => p.get('offset'))).toEqual(['0', '50', '0', '50']);
    expect(favorites.list?.map((h) => h.id)).toEqual(FAVS.map((h) => h.id));
  });
});

describe('a star', () => {
  const h = { id: 'h1', document_id: 'd1', content: 'Passage', favorite: false } as Highlight;

  it('is put, or deleted, by the highlight’s id; the document’s highlights show the answer', async () => {
    const reading = new Reading();
    reading.open.d1 = { id: 'd1', highlights: [h] } as never;
    const put = vi.spyOn(api, 'put').mockResolvedValue({ ...h, favorite: true });
    expect(await reading.favorite(h, true)).toEqual({ ok: true, value: { ...h, favorite: true } });
    expect(put).toHaveBeenCalledWith('/reading/highlights/h1/favorite', {});
    expect(reading.open.d1.highlights[0].favorite).toBe(true);
    const del = vi.spyOn(api, 'del').mockResolvedValue({ ...h, favorite: false });
    await reading.favorite(reading.open.d1.highlights[0], false);
    expect(del).toHaveBeenCalledWith('/reading/highlights/h1/favorite');
    expect(reading.open.d1.highlights[0].favorite).toBe(false);
  });

  it('shows a tap at once and sends one at a time per highlight, the last tap winning; refused, it’s as loam has it', async () => {
    const sent: boolean[] = [];
    let answer: () => void = () => {};
    vi.spyOn(reading, 'favorite').mockImplementation(async (x, on) => {
      sent.push(on);
      await new Promise<void>((ok) => (answer = ok));
      return { ok: true, value: { ...x, favorite: on } };
    });
    const stars = new Stars();
    const heard: boolean[] = [];
    const first = stars.tap(h, (now) => heard.push(now.favorite));
    expect(stars.on(h)).toBe(true);
    void stars.tap(h); // off, while the first is on its way
    void stars.tap(h); // and on again
    expect([stars.on(h), sent]).toEqual([true, [true]]);
    answer();
    await first;
    expect([sent, heard, stars.on({ ...h, favorite: true })]).toEqual([[true], [true], true]); // on, as last tapped: once

    vi.spyOn(reading, 'favorite').mockResolvedValue({ ok: false, code: 'not_found', message: 'No such highlight in your library' });
    const codes: string[] = [];
    await stars.tap(h, () => heard.push(false), (code) => codes.push(code));
    expect([stars.on(h), codes, heard]).toEqual([false, ['not_found'], [true]]); // as loam has it; nothing taken, nothing heard
  });

  it('tells what loam took when a later tap of a burst is refused', async () => {
    let answer: () => void = () => {};
    const favorite = vi.spyOn(reading, 'favorite').mockImplementationOnce(async (x, on) => {
      await new Promise<void>((ok) => (answer = ok));
      return { ok: true, value: { ...x, favorite: on } };
    }).mockResolvedValueOnce({ ok: false, code: 'error', message: 'loam is down' });
    const stars = new Stars();
    const heard: boolean[] = [];
    const first = stars.tap(h, (now) => heard.push(now.favorite));
    void stars.tap(h); // off again, while the first is on its way: refused
    answer();
    await first;
    expect([favorite.mock.calls.map(([, on]) => on), heard]).toEqual([[true, false], [true]]); // starred, as loam has it
  });

  it('one gone leaves the list', async () => {
    const reading = new Reading();
    reading.open.d1 = { id: 'd1', highlights: [h] } as never;
    const put = vi.spyOn(api, 'put');
    put.mockRejectedValue(new HttpError(404, 'not_found', 'No such highlight in your library'));
    expect(await reading.favorite(h, true)).toEqual({ ok: false, code: 'not_found', message: 'No such highlight in your library' });
    expect(reading.open.d1.highlights).toEqual([]);
  });
});
