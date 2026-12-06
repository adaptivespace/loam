import { describe, expect, it } from 'vitest';
import { dressLink, layout, menuHref, type TableShape } from './article';

/** A link's attributes, as the sanitiser's hook reads and writes them: enough of an Element, without a DOM. */
function link(attrs: Record<string, string>) {
  const a = new Map(Object.entries(attrs));
  return {
    attrs: a,
    getAttribute: (n: string) => a.get(n) ?? null,
    setAttribute: (n: string, v: string) => void a.set(n, v),
    removeAttribute: (n: string) => void a.delete(n),
  };
}
const dressed = (href: string, more: Record<string, string> = {}) => {
  const a = link({ href, ...more });
  dressLink(a);
  return a;
};
const click = { button: 0, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false };

describe('dressLink', () => {
  it('a web link opens apart from loam and says a click opens the link menu', () => {
    expect(Object.fromEntries(dressed('https://news.example/p/cafe').attrs))
      .toEqual({ href: 'https://news.example/p/cafe', target: '_blank', rel: 'noopener noreferrer', 'aria-haspopup': 'menu' });
  });
  it('a mail link opens as before, without the menu, whatever the article said', () => {
    expect(Object.fromEntries(dressed('mailto:ana@news.example', { 'aria-haspopup': 'menu' }).attrs))
      .toEqual({ href: 'mailto:ana@news.example', target: '_blank', rel: 'noopener noreferrer' });
  });
  it('any other address goes, and the menu with it', () => {
    const a = dressed('javascript:alert(1)', { 'aria-haspopup': 'menu' });
    expect([a.attrs.has('href'), a.attrs.has('aria-haspopup')]).toEqual([false, false]);
  });
});

describe('menuHref', () => {
  const web = () => dressed('https://news.example/p/cafe');
  it('a plain click on a web link opens the menu for its address', () => {
    expect(menuHref(web(), click)).toBe('https://news.example/p/cafe');
  });
  it('leaves a mail link, a click with a modifier and another button to the browser', () => {
    expect(menuHref(dressed('mailto:ana@news.example'), click)).toBeNull();
    for (const k of ['ctrlKey', 'metaKey', 'shiftKey', 'altKey'] as const) expect(menuHref(web(), { ...click, [k]: true })).toBeNull();
    expect(menuHref(web(), { ...click, button: 1 })).toBeNull();
    expect(menuHref(null, click)).toBeNull();
  });
});

describe('layout', () => {
  // A table as markLayout reads it from the page: its own rows' cell counts, a header, a table in it, a table round it.
  const table = (cells: number[], more: Partial<Omit<TableShape, 'cells'>> = {}): TableShape =>
    ({ cells, header: false, nested: false, inside: false, ...more });

  it('a Substack-like mail is layout throughout: the frame, its header, its meta and button rows, its footer', () => {
    expect(layout(table([3], { nested: true }))).toBe(true); // the frame: a spacer, the content, a spacer, round it all
    expect(layout(table([1, 1, 1, 1], { nested: true, inside: true }))).toBe(true); // the post's header, its rows of one cell
    expect(layout(table([2], { inside: true }))).toBe(true); // the author and the date
    expect(layout(table([3], { inside: true }))).toBe(true); // Like, Comment, Restack
    expect(layout(table([2, 2], { inside: true }))).toBe(true); // a footer of 2-cell rows, inside the frame
    expect(layout(table([1, 1, 1], { inside: true }))).toBe(true); // the footer's lines, one cell each
  });
  it('a single row is layout, a row of headers too: Inky\'s full-width column, callout and menu', () => {
    expect(layout(table([2], { header: true }))).toBe(true);
    expect(layout(table([2], { header: true, inside: true }))).toBe(true); // <th>content</th><th class="expander"></th>
    expect(layout(table([3], { header: true, inside: true }))).toBe(true);
  });
  it('a table holding a table, or of one column, is layout, a header or not', () => {
    expect(layout(table([2, 2], { nested: true, header: true }))).toBe(true); // columns of th, as some mail frameworks do
    expect(layout(table([1]))).toBe(true);
    expect(layout(table([1, 1, 1], { header: true }))).toBe(true);
    expect(layout(table([]))).toBe(true);
  });
  it('a table with a header is data: Markdown\'s, alone or inside a mail\'s layout', () => {
    expect(layout(table([2, 2, 2], { header: true }))).toBe(false);
    expect(layout(table([3, 3], { header: true, inside: true }))).toBe(false);
  });
  it('a plain grid on its own is data, a 2×2 one too; a single row of cells is not a grid', () => {
    expect(layout(table([2, 2]))).toBe(false);
    expect(layout(table([4, 4, 4]))).toBe(false);
    expect(layout(table([2, 1, 2]))).toBe(false); // a row cut short (a colspan) leaves it a grid
    expect(layout(table([2]))).toBe(true);
  });
  it('inside a mail\'s layout, a grid of 3 columns is an editor\'s data table; one of 2 lays out a footer', () => {
    expect(layout(table([3, 3, 3], { inside: true }))).toBe(false); // Mailchimp's table block: td only
    expect(layout(table([4, 4], { inside: true }))).toBe(false);
    expect(layout(table([2, 2], { inside: true }))).toBe(true); // Get the app | Start writing, © | Unsubscribe
    expect(layout(table([2, 2, 2], { inside: true }))).toBe(true); // label | value rows
  });
});
