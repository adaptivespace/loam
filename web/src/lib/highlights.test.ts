import { describe, expect, it } from 'vitest';
import { marked } from 'marked';
import { BY_DOCUMENT, byPlace, clock, documentsSaid, editHref, editOf, FAVORITES, favoriteFrom, favoriteHref, favoriteOf, fromFavorite, fromHighlights, fromOf, fromPane, highlightsRedirect, paneOf, passageHref, readerHref, REVIEW, span, stepTo, tabOf, taskOf, type Highlight } from './highlights';
import { HIGHLIGHT_KINDS, sourceHref } from './highlightsources';
import { feedHref, newsletterHref, PAGES_HREF } from './readersources';
import { kindOf } from './reading';

describe('a podcast episode and its snips', () => {
  it('names an episode by its category, never a book, and says where a snip is in it', () => {
    expect(kindOf({ highlights_only: true, category: 'podcasts' })).toBe('podcast');
    expect(kindOf({ highlights_only: true, category: 'books' })).toBe('book');
    expect(kindOf({ highlights_only: true })).toBe('book');
    expect(kindOf({ highlights_only: false, category: 'podcasts' })).toBe('article');
    expect([clock(0), clock(95), clock(754), clock(3725)]).toEqual(['0:00', '1:35', '12:34', '1:02:05']);
    expect(span({ location: 754, location_end: 812, location_type: 'time_offset' })).toBe('12:34–13:32');
    expect(span({ location: 754, location_type: 'time_offset' })).toBe('12:34');
    expect(span({ location: 1200, location_type: 'location' })).toBeNull(); // a Kindle location isn't a time
  });
});

describe('the Highlights page’s tabs', () => {
  it('has Documents, Review and Favorites, each at its own address', () => {
    expect(FAVORITES).toBe('#/highlights/favorites');
    expect([BY_DOCUMENT, REVIEW, FAVORITES].map(tabOf)).toEqual(['document', 'review', 'favorites']);
    expect(tabOf('#/highlights/elsewhere')).toBe('document');
    expect(highlightsRedirect(FAVORITES)).toBeNull();
  });

  it('holds the favorite shown in its address: by its id', () => {
    const at = favoriteHref('01khigh000000000000000006');
    expect(at).toBe('#/highlights/favorites/01khigh000000000000000006');
    expect([at, favoriteHref('outbox:12')].map(favoriteOf)).toEqual(['01khigh000000000000000006', null]); // an address from an earlier version
    expect(tabOf(at)).toBe('favorites');
    expect([FAVORITES, `${FAVORITES}/`, `${FAVORITES}/x`, `${FAVORITES}/01KHIGH000000000000000006`, `${at}?x`].map(favoriteOf)).toEqual([null, null, null, null, null]);
    expect([`${FAVORITES}/`, `${FAVORITES}/x`, `${at}?x`].map(highlightsRedirect)).toEqual([FAVORITES, FAVORITES, FAVORITES]); // to the list
    expect([at, `${FAVORITES}x`].map(highlightsRedirect)).toEqual([null, null]);
    expect(highlightsRedirect(favoriteHref('outbox:12'))).toBe(FAVORITES); // an address from an earlier version: the list
  });

  it('opens a favorite’s passage in its article, still in Highlights, its way back that favorite', () => {
    const DOC = '01kslow000000000000000001';
    const at = passageHref({ id: '01khigh000000000000000006', document_id: DOC });
    expect(at).toBe(`#/reader/${DOC}?h=01khigh000000000000000006&from=favorites/01khigh000000000000000006`);
    expect(fromHighlights(at)).toBe(true);
    expect(favoriteFrom(fromOf(at))).toBe('01khigh000000000000000006');
  });

  it('opens a favorite’s passage in its article to be edited, its way back that favorite', () => {
    const DOC = '01kslow000000000000000001';
    const at = editHref({ id: '01khigh000000000000000006', document_id: DOC });
    expect(at).toBe(`#/reader/${DOC}?edit&from=favorites/01khigh000000000000000006`);
    expect(editOf(at)).toBe('01khigh000000000000000006');
    expect(favoriteFrom(fromOf(at))).toBe('01khigh000000000000000006');
    // Only with a favorite to go back to, and only in an article's address.
    for (const hash of [readerHref(DOC, false, fromFavorite('01khigh000000000000000006')), `#/reader/${DOC}?edit&from=highlights`, `#/reader/${DOC}?edit`,
      `#/reader/${DOC}/highlights?edit&from=favorites/01khigh000000000000000006`, `#/reader/${DOC}?h=01khigh000000000000000006&edit&from=favorites/01khigh000000000000000006`]) {
      expect(editOf(hash)).toBeNull();
    }
  });
});

describe('how many documents, said (the title’s meta line and the strip)', () => {
  it('counts one, none and many', () => {
    expect(documentsSaid(1)).toBe('1 document');
    expect(documentsSaid(0)).toBe('0 documents');
    expect(documentsSaid(1204)).toBe(`${(1204).toLocaleString()} documents`);
  });
});

describe('the keys through a list', () => {
  it('move one on or back, stopping at either end; from none, to the first', () => {
    expect([stepTo(0, 3, 1), stepTo(1, 3, -1), stepTo(2, 3, 1), stepTo(0, 3, -1)]).toEqual([1, 0, 2, 0]);
    expect([stepTo(-1, 3, 1), stepTo(-1, 3, -1)]).toEqual([0, 0]);
  });
});

describe('a highlight as a task', () => {
  it('quotes it, keeps its note and links to it in loam’s reader, never to where it came from', () => {
    const h = { id: '01khigh000000000000000006', document_id: '01kslow000000000000000001', content: 'Keep it,\n or let it go.', notes: 'my take',
      reader_url: 'https://reader.example/read/01khigh000000000000000006' } as Highlight;
    const doc = { title: 'Slow reading', author: 'Ana', reader_url: 'https://reader.example/new/read/01kslow000000000000000001' };
    const task = taskOf(h, doc);
    expect(task).toEqual({
      title: 'Think about: “Keep it, or let it go.”',
      notes_md: '> Keep it, or let it go.\n\nmy take\n\nFrom “Slow reading” by Ana · [Open in loam](#/reader/01kslow000000000000000001?h=01khigh000000000000000006)',
    });
    expect(task.notes_md).not.toContain('reader.example');
    const long = { content: 'x'.repeat(80), notes: '' } as Highlight;
    expect(taskOf(long, { title: 'T', author: null }).title).toBe(`Think about: “${'x'.repeat(70)}…”`);
  });

  it('escapes a title or passage that would plant a link of its own', () => {
    const h = { id: 'h1', document_id: 'd1', content: 'Click [here](https://evil.example) \\o/', notes: '' } as Highlight;
    const { notes_md } = taskOf(h, { title: 'Win](https://evil.example) [now', author: 'A (B)' });
    expect(notes_md).toBe('> Click \\[here\\]\\(https://evil.example\\) \\\\o/\n\n'
      + 'From “Win\\]\\(https://evil.example\\) \\[now” by A \\(B\\) · [Open in loam](#/reader/d1?h=h1)');
    const html = marked.parse(notes_md, { async: false }) as string; // a bare address may still show as itself, linked
    expect(html).not.toMatch(/>(here|now)<\/a>/);
    expect(html.match(/<a href="#\/reader\//g)).toHaveLength(1);
  });
});

describe('the Reader’s old addresses', () => {
  it('take its Review tab and its Highlights tab to the Highlights page', () => {
    expect(highlightsRedirect('#/reader/review')).toBe(REVIEW);
    expect(highlightsRedirect('#/reader/highlights')).toBe(BY_DOCUMENT);
    expect(REVIEW).toBe('#/highlights/review');
    expect(BY_DOCUMENT).toBe('#/highlights');
  });

  it('leave every other address alone, a document’s highlights view among them', () => {
    for (const hash of ['#/reader', '#/reader/01kslow000000000000000001/highlights', '#/reader/review/x', '#/highlights/review', '']) {
      expect(highlightsRedirect(hash)).toBeNull();
    }
  });
});

describe('a document opened from Documents', () => {
  const ID = '01kslow000000000000000001';
  it('carries where it came from in its address, its article and its highlights view alike', () => {
    expect(readerHref(ID)).toBe(`#/reader/${ID}`);
    expect(readerHref(ID, true)).toBe(`#/reader/${ID}/highlights`);
    expect(readerHref(ID, true, 'highlights')).toBe(`#/reader/${ID}/highlights?from=highlights`);
    expect(readerHref(ID, false, 'highlights')).toBe(`#/reader/${ID}?from=highlights`);
    for (const hash of [readerHref(ID, true, 'highlights'), readerHref(ID, false, 'highlights'), `#/reader/${ID}?h=01khigh000000000000000006&from=highlights`]) {
      expect(fromOf(hash)).toBe('highlights');
      expect(fromHighlights(hash)).toBe(true);
      expect(favoriteFrom(fromOf(hash))).toBeNull();
    }
  });

  it('or from a favorite, by its key', () => {
    const fav = fromFavorite('01khigh000000000000000006');
    expect(readerHref(ID, true, fav)).toBe(`#/reader/${ID}/highlights?from=favorites/01khigh000000000000000006`);
    for (const hash of [readerHref(ID, true, fav), readerHref(ID, false, fav)]) {
      expect(fromHighlights(hash)).toBe(true);
    }
    expect(favoriteFrom(fromOf(readerHref(ID, false, fav)))).toBe('01khigh000000000000000006');
  });

  it('or from a source’s pane, Highlights’ or the Reader’s, its way back that pane', () => {
    const highlights = ['#/highlights/sources/reader', '#/highlights/sources/kindle', '#/highlights/sources/snipd', '#/highlights/sources/12'];
    const reader = ['#/reader/sources/feed/3', '#/reader/sources/newsletter/news%40letters.example', '#/reader/sources/pages'];
    for (const pane of [...highlights, ...reader]) {
      const from = fromPane(pane);
      for (const hash of [readerHref(ID, true, from), readerHref(ID, false, from), `#/reader/${ID}?h=01khigh000000000000000006&from=${from}`]) {
        expect(fromOf(hash)).toBe(from);
        expect(paneOf(fromOf(hash))).toBe(pane);
        expect(fromHighlights(hash)).toBe(highlights.includes(pane)); // Highlights' stays in Highlights; the Reader's is the Reader's
        expect(favoriteFrom(fromOf(hash))).toBeNull();
      }
    }
    expect(fromPane('#/highlights/sources/12')).toBe('sources/12');
    expect(fromPane('#/reader/sources/feed/3')).toBe('sources/feed/3');
    expect([paneOf(null), paneOf('highlights'), paneOf(fromFavorite('01khigh000000000000000006'))]).toEqual([null, null, null]);
    // A newsletter's key that names no sender is still the Reader's: back to its Sources, which shows the list.
    const odd = `#/reader/${ID}?from=sources/newsletter/foo`;
    expect(fromOf(odd)).toBe('sources/newsletter/foo');
    expect(paneOf(fromOf(odd))).toBe('#/reader/sources/newsletter/foo');
    expect(fromHighlights(odd)).toBe(false);
  });

  it('every source’s pane round-trips through its from=, Highlights’ and the Reader’s never overlapping', () => {
    // A new kind missing from FROM_SOURCE, or a Highlights key named like a Reader pane, fails here.
    for (const href of [...HIGHLIGHT_KINDS, 'reader' as const, 12].map(sourceHref)) {
      const hash = readerHref(ID, true, fromPane(href));
      expect(paneOf(fromOf(hash))).toBe(href);
      expect(fromHighlights(hash)).toBe(true);
    }
    for (const href of [feedHref(3), newsletterHref('letters@weekly.example'), PAGES_HREF]) {
      const hash = readerHref(ID, true, fromPane(href));
      expect(paneOf(fromOf(hash))).toBe(href);
      expect(fromHighlights(hash)).toBe(false);
    }
  });

  it('nothing else does', () => {
    for (const hash of [`#/reader/${ID}?from=sources`, `#/reader/${ID}?from=sources/`, `#/reader/${ID}?from=sources/0`, `#/reader/${ID}?from=sources/web`,
      `#/reader/${ID}?from=sources/feed/x`, `#/reader/${ID}?from=sources/newsletter/`, `#/reader/${ID}?from=sources/pages/2`,
      readerHref(ID), readerHref(ID, true), `#/reader/${ID}?h=01khigh000000000000000006`, '#/highlights', '#/reader?from=highlights',
      `#/reader/${ID}?from=favorites`, `#/reader/${ID}?from=favorites/x`, `#/reader/${ID}?from=favorites/01KHIGH000000000000000006`, `#/reader/${ID}?from=junk`]) {
      expect(fromOf(hash)).toBeNull();
      expect(fromHighlights(hash)).toBe(false);
    }
  });
});

describe('a document’s highlights in its order', () => {
  const h = (content: string, offset: number | null, location: number | null, created_at: string) =>
    ({ content, offset, location, created_at }) as Highlight;

  it('puts an article’s by where each is in its text, a book’s by its location, then by when each was made', () => {
    const article = [h('b', 40, null, '2026-01-01'), h('a', 3, null, '2026-01-02'), h('unplaced', null, null, '2026-01-01')];
    expect([...article].sort(byPlace).map((x) => x.content)).toEqual(['a', 'b', 'unplaced']);
    const book = [h('third', null, 2210, '2026-01-01'), h('none', null, null, '2026-01-01'), h('first', null, 120, '2026-01-03'),
      h('second', null, 845, '2026-01-02'), h('also first', null, 120, '2026-01-04')];
    expect([...book].sort(byPlace).map((x) => x.content)).toEqual(['first', 'also first', 'second', 'third', 'none']);
  });
});
