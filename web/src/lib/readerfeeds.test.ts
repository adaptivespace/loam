import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, HttpError } from './api';
import { bookmarklet, feedStatus, savedError, savedNote, sharedHref, sharedUrl, type Feed } from './readerfeeds';
import { ReaderFeeds } from './readerfeeds.svelte';
import { reading } from './reading.svelte';

describe('sharedUrl', () => {
  it('takes url, else the first address in text', () => {
    expect(sharedUrl('#/reader/save?url=https%3A%2F%2Fnews.example%2Fp%3Fa%3D1')).toBe('https://news.example/p?a=1');
    expect(sharedUrl('#/reader/save?title=Hi&text=Read%20this%20https%3A%2F%2Fnews.example%2Fp%20now')).toBe('https://news.example/p');
  });
  it('takes nothing but http(s), and nothing elsewhere', () => {
    expect(sharedUrl('#/reader/save?url=javascript%3Aalert(1)')).toBeNull();
    expect(sharedUrl('#/reader/save?text=no%20link')).toBeNull();
    expect(sharedUrl('#/reader/save')).toBeNull();
    expect(sharedUrl('#/reader/abc?url=https%3A%2F%2Fx.example')).toBeNull();
  });
});

describe('sharedHref', () => {
  it('moves Android’s Share to the save route with its query, which finds the address in text', () => {
    const href = sharedHref({ pathname: '/reader/save', search: '?title=Hi&text=Read%20https%3A%2F%2Fnews.example%2Fp' });
    expect(href).toBe('/#/reader/save?title=Hi&text=Read%20https%3A%2F%2Fnews.example%2Fp');
    expect(sharedUrl(new URL(href!, 'https://loam.example').hash)).toBe('https://news.example/p');
  });
  it('leaves any other page alone', () => {
    expect(sharedHref({ pathname: '/', search: '?text=https%3A%2F%2Fx.example' })).toBeNull();
    expect(sharedHref({ pathname: '/reader/save/x', search: '' })).toBeNull();
  });
});

describe('bookmarklet', () => {
  it('opens this loam’s save page for the current tab', () => {
    expect(bookmarklet('https://loam.example.org')).toBe(
      'javascript:void(window.open("https://loam.example.org/#/reader/save?url="+encodeURIComponent(location.href)))');
  });
});

describe('feedStatus and savedNote', () => {
  const f: Feed = { id: 1, url: 'https://x.example/feed', name: 'X', enabled: true, health: 'ok', error: null, fetched_at: null, ok_at: null,
    next_at: null, documents: 1, site: null };
  it('says how a feed is doing', () => {
    expect(feedStatus(f)).toBe('1 document');
    expect(feedStatus({ ...f, documents: 3 })).toBe('3 documents');
    expect(feedStatus({ ...f, enabled: false })).toBe('Off');
    expect(feedStatus({ ...f, health: 'failing', error: 'HTTP 503' })).toBe('Failing: HTTP 503; loam tries again later.');
    expect(feedStatus({ ...f, health: 'needs_attention', error: 'not a public address' })).toContain('Switch it off and on');
    expect(feedStatus({ ...f, health: 'new' })).toBe('Not fetched yet');
  });
  it('says what a save did', () => {
    expect(savedNote(true, true)).toBe('Saved to your library');
    expect(savedNote(false, true)).toBe('Already in your library');
    expect(savedNote(true, false)).toContain('couldn’t read its text');
  });
  it('names the page when you stay where you are (a link in an article)', () => {
    expect(savedNote(true, true, 'The café opens')).toBe('Saved to your library: The café opens');
    expect(savedNote(false, true, 'The café opens')).toBe('Already in your library: The café opens');
    expect(savedNote(false, false, 'The café opens')).toBe('Already in your library: The café opens');
    expect(savedNote(true, false, 'The café opens')).toBe('Saved, but loam couldn’t read its text: open it at its site');
    expect(savedNote(true, true, 'x'.repeat(80))).toBe(`Saved to your library: ${'x'.repeat(60)}…`);
  });
  it('says why a save was refused', () => {
    const refused = "loam doesn't fetch that: not a public address";
    expect(savedError(new HttpError(422, 'refused', refused))).toBe(refused);
    expect(savedError(new HttpError(502, 'unreachable', "loam couldn't fetch that page: HTTP 404"))).toBe("loam couldn't fetch that page: HTTP 404");
    expect(savedError(new TypeError('Failed to fetch'))).toBe('Couldn’t save that page');
  });
});

// The Reader's feeds, one list for both tabs, watched for a first fetch that lands.
describe('ReaderFeeds', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const one = (fetched_at: string | null, name = 'Café Feed') =>
    ({ id: 1, url: 'https://news.example/feed.xml', name, enabled: true, health: fetched_at ? 'ok' : 'new', error: null, fetched_at, ok_at: fetched_at,
      next_at: null, documents: fetched_at ? 3 : 0, site: null }) as Feed;

  it('reloads the Inbox when a load finds a feed fetched since the one before, not when it finds a feed new to it', async () => {
    const reload = vi.spyOn(reading, 'reload').mockResolvedValue();
    const answers = [[one(null)], [one(null)], [one('2026-11-18T16:00:00Z')], [one('2026-11-18T16:00:00Z')]];
    vi.spyOn(api, 'get').mockImplementation(async () => ({ feeds: answers.shift() }));
    const feeds = new ReaderFeeds();
    await feeds.load(); // followed: new to the list
    expect(feeds.unfetched).toBe(true);
    await feeds.load(); // still on its way
    expect(reload).not.toHaveBeenCalled();
    await feeds.load(); // landed
    expect(feeds.unfetched).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
    await feeds.load();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('watches once: a second watch replaces the first, so the feeds are asked for once a tick', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('document', { visibilityState: 'visible' });
    const get = vi.spyOn(api, 'get').mockImplementation(async () => ({ feeds: [one(null)] }));
    const feeds = new ReaderFeeds();
    await feeds.load();
    feeds.watch();
    const stop = feeds.watch();
    await vi.advanceTimersByTimeAsync(1_500);
    expect(get).toHaveBeenCalledTimes(2); // the load above, and one tick's
    stop();
    await vi.advanceTimersByTimeAsync(3_000);
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('drops an older answer arriving after a newer one: a poll’s can’t undo a rename that came after it', async () => {
    let answerPoll: (v: unknown) => void = () => {};
    vi.spyOn(api, 'get')
      .mockImplementationOnce(() => new Promise((r) => (answerPoll = r)))
      .mockImplementationOnce(async () => ({ feeds: [one(null, 'Coffee feed')] }));
    const feeds = new ReaderFeeds();
    const poll = feeds.load();
    await feeds.load(); // after the rename
    answerPoll({ feeds: [one(null)] });
    await poll;
    expect(feeds.list.map((f) => f.name)).toEqual(['Coffee feed']);
  });
});
