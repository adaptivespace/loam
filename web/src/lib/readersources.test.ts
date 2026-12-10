import { describe, expect, it } from 'vitest';
import type { Feed } from './readerfeeds';
import {
  addHref, feedHref, feedMeta, mailboxAddress, newsletterHref, newsletterMeta, openable, PAGES_HREF, paneHref, SOURCES, sourcesRoute, unsubscribedNote, wayOutHint,
  type Newsletter,
} from './readersources';
import { bylineParts } from './reading';

const NEWS: Newsletter = {
  sender: 'letters@weekly.example', name: 'The Weekly Letter', named: false, from_name: 'The Weekly Letter', documents: 12, unread: 2, inbox: 3,
  last_at: new Date(Date.now() - 2 * 3600_000).toISOString(), first_at: '2026-01-05T08:00:00Z', unsubscribed_at: null, unsubscribed_by: null,
  since_unsubscribed: 0,
};
const FEED: Feed = {
  id: 3, url: 'https://fieldnotes.example/feed.xml', name: 'Field Notes', enabled: true, health: 'ok', error: null, fetched_at: null, ok_at: null,
  next_at: null, documents: 14, site: null,
};

describe('Sources addresses', () => {
  it('reads the list, a form to open with a page filled in, and each kind of pane', () => {
    expect(sourcesRoute(SOURCES)).toEqual({ pane: null, add: null, url: null });
    expect(sourcesRoute(`${SOURCES}?add=page&url=${encodeURIComponent('https://a.example/p?x=1')}`)).toEqual({ pane: null, add: 'page', url: 'https://a.example/p?x=1' });
    expect(sourcesRoute(`${SOURCES}?add=nothing`)?.add).toBeNull();
    expect(sourcesRoute(feedHref(3))?.pane).toEqual({ kind: 'feed', id: 3 });
    expect(sourcesRoute(`${feedHref(3)}?add=feed`)).toEqual({ pane: { kind: 'feed', id: 3 }, add: 'feed', url: null });
    expect(sourcesRoute(newsletterHref('Letters@Weekly.example'))?.pane).toEqual({ kind: 'newsletter', sender: 'letters@weekly.example' });
    expect(sourcesRoute(PAGES_HREF)?.pane).toEqual({ kind: 'pages' });
  });

  it('gives each pane back its address, the way back of a document opened from it', () => {
    for (const href of [feedHref(3), newsletterHref('letters@weekly.example'), PAGES_HREF]) expect(paneHref(sourcesRoute(href)!.pane!)).toBe(href);
  });

  it('isn’t one for the Inbox, a document or a malformed source, which shows the list', () => {
    expect(sourcesRoute('#/reader')).toBeNull();
    expect(sourcesRoute('#/reader/01jaaaaaaaaaaaaaaaaaaaaaaa')).toBeNull();
    expect(sourcesRoute('#/reader/sourcesx')).toBeNull();
    expect(sourcesRoute(`${SOURCES}/feed/0`)?.pane).toBeNull();
    expect(sourcesRoute(`${SOURCES}/feed/x`)?.pane).toBeNull();
    expect(sourcesRoute(`${SOURCES}/newsletter/not-an-address`)?.pane).toBeNull();
    expect(sourcesRoute(`${SOURCES}/newsletter/%E0%A4%A`)?.pane).toBeNull(); // not decodable
  });

  it('makes a form’s address, a page’s address escaped', () => {
    expect(addHref('feed')).toBe(`${SOURCES}?add=feed`);
    expect(addHref('feed', null, { kind: 'feed', id: 3 })).toBe(`${feedHref(3)}?add=feed`); // closed, its pane is back
    expect(addHref('page', 'https://a.example/p?x=1&y=2')).toBe(`${SOURCES}?add=page&url=https%3A%2F%2Fa.example%2Fp%3Fx%3D1%26y%3D2`);
    expect(sourcesRoute(addHref('page', 'https://a.example/p?x=1&y=2'))?.url).toBe('https://a.example/p?x=1&y=2');
  });
});

describe('what Sources says', () => {
  it('a newsletter’s line: its unread issues and when the last came, or that you left it', () => {
    expect(newsletterMeta(NEWS)).toBe('2 unread · 2h ago');
    expect(newsletterMeta({ ...NEWS, unread: 0 })).toBe('2h ago');
    expect(newsletterMeta({ ...NEWS, unsubscribed_at: '2026-11-01T10:00:00Z' })).toBe('Unsubscribed');
    expect(newsletterMeta({ ...NEWS, unsubscribed_at: '2026-11-01T10:00:00Z', since_unsubscribed: 1 })).toBe('Unsubscribed · 1 issue since');
  });

  it('when and how you unsubscribed, and what came after', () => {
    expect(unsubscribedNote(NEWS)).toBeNull();
    const left = { ...NEWS, unsubscribed_at: '2026-11-01T10:00:00Z', unsubscribed_by: 'one_click' as const };
    expect(unsubscribedNote(left)).toMatch(/^You unsubscribed by One-Click on (Sun 1 Nov|1 Nov 2026)\.$/);
    expect(unsubscribedNote({ ...left, unsubscribed_by: 'mailto', since_unsubscribed: 2 })).toMatch(/by mail .* 2 issues came after it/);
  });

  it('what Unsubscribe will do', () => {
    expect(wayOutHint({ how: 'one_click', url: 'https://weekly.example/leave?u=1', mailto: null, found: false })).toBe('loam asks weekly.example to remove you, in one click.');
    expect(wayOutHint({ how: 'link', url: 'https://x', mailto: null, found: true })).toMatch(/foot of its latest issue/);
    expect(wayOutHint({ how: 'mailto', url: 'mailto:x@y', mailto: 'mailto:x@y', found: false })).toMatch(/mail to the sender/);
    expect(wayOutHint({ how: null, url: null, mailto: null, found: false })).toMatch(/no way/);
  });

  it('opens only an https page or a mail', () => {
    expect(openable('https://weekly.example/leave')).toBe(true);
    expect(openable('MAILTO:out@weekly.example')).toBe(true);
    for (const bad of ['javascript:alert(1)', 'data:text/html,hi', 'http://weekly.example/leave', ' https://x', '', null]) expect(openable(bad)).toBe(false);
  });

  it('a feed’s line', () => {
    expect(feedMeta(FEED)).toBe('14 documents');
    expect(feedMeta({ ...FEED, enabled: false })).toBe('Paused');
    expect(feedMeta({ ...FEED, health: 'failing' })).toBe('Not working');
    expect(feedMeta({ ...FEED, health: 'new' })).toBe('Not fetched yet');
  });

  it('the address to subscribe with is the mailbox login when it’s an address', () => {
    expect(mailboxAddress(' reader@example.org ')).toBe('reader@example.org');
    expect(mailboxAddress('reader')).toBeNull();
    expect(mailboxAddress(null)).toBeNull();
  });

  it('a newsletter’s issue goes by the name you gave it', () => {
    expect(bylineParts({ author: 'The Weekly Letter', site_name: 'weekly.example', newsletter: 'Weekly' })).toEqual(['Weekly', 'weekly.example']);
    expect(bylineParts({ author: 'The Weekly Letter', site_name: 'weekly.example', newsletter: null })).toEqual(['The Weekly Letter', 'weekly.example']);
  });
});
