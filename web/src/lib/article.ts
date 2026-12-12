// An article's HTML, safe to show. The server sanitised it already (loam/integrations/html.py); this is the
// second wall, on its own DOMPurify instance so its hooks don't touch Markdown. Text, structure, links and images,
// nothing that runs or styles. An image only from loam's own copies (/ui/api/reading/images/<doc>/<key>): any
// other src, data: included, takes the image away. Links open apart from loam; a click on a web link offers to save it
// in loam first (Reader.svelte's link menu). A newsletter's layout tables are marked as such, to read as text.

import DOMPurify from 'dompurify';

let purify: ReturnType<typeof DOMPurify> | null = null;

const FORBID_TAGS = ['script', 'style', 'picture', 'source', 'video', 'audio', 'track', 'iframe', 'object', 'embed', 'svg', 'math',
  'form', 'input', 'button', 'textarea', 'select', 'link', 'meta', 'base'];
const FORBID_ATTR = ['style', 'class', 'id', 'name', 'srcset', 'sizes', 'background', 'poster'];
export const IMAGE = /^\/ui\/api\/reading\/images\/[0-9a-z]{20,40}\/[0-9a-f]{32}$/;

const squash = (s: string) => s.replace(/\s+/g, ' ').trim().toLowerCase();

type Attrs = Pick<Element, 'getAttribute' | 'setAttribute' | 'removeAttribute'>;
const WEB = /^https?:/i;

/** An article's link as the page shows it: only a web or mail address kept, opening apart from loam; a web link says
 *  a click opens a menu, Save to loam or Open in browser. */
export function dressLink(a: Attrs) {
  const href = a.getAttribute('href') ?? '';
  if (!WEB.test(href) && !/^mailto:/i.test(href)) a.removeAttribute('href');
  a.setAttribute('target', '_blank');
  a.setAttribute('rel', 'noopener noreferrer');
  if (WEB.test(href)) a.setAttribute('aria-haspopup', 'menu');
  else a.removeAttribute('aria-haspopup'); // the article's own, on a mail link, would open the menu for it
}

/** The address a click on an article's link opens the link menu for, or null when the browser keeps it as before: a
 *  mail link, a Ctrl-, Cmd-, Shift- or Alt-click, any button but the main one (a middle click is an auxclick anyway). */
export function menuHref(a: Pick<Element, 'getAttribute'> | null, e: Pick<MouseEvent, 'button' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>): string | null {
  if (!a || a.getAttribute('aria-haspopup') !== 'menu' || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return null;
  return a.getAttribute('href');
}

/** A table as `layout` reads it: its own rows' cell counts, whether it has a header (a `th` or a `thead`), holds a
 *  table, or is inside one. */
export type TableShape = { cells: number[]; header: boolean; nested: boolean; inside: boolean };

/** A mail's layout table, not data. The sanitisers take the `role`, `width` and `class` that said so, and the
 *  documents kept have none (html.py), so it goes by the structure. Data: no table in it, 2 rows at least, and a header
 *  with a row of 2 cells, or else a grid: 2 rows of 2 cells on its own, of 3 inside another table (an editor's table in
 *  a mail; a footer's or a label's 2-cell rows aren't). Everything else lays the mail out: a table holding a table, one
 *  of a single column, a single row (an author and a date, buttons, Inky's columns and callouts: a row of `th`). */
export function layout({ cells, header, nested, inside }: TableShape): boolean {
  const rows = (n: number) => cells.filter((c) => c >= n).length; // rows of n cells or more
  return nested || cells.length < 2 || (header ? !rows(2) : rows(inside ? 3 : 2) < 2);
}

/** Each table's `data-layout` set or taken away (an article's own is not trusted): only an attribute, so the text and
 *  its blocks, and the highlights' places in them, stay as they are. */
function markLayout(root: ParentNode) {
  const tables = [...root.querySelectorAll('table')];
  const around = tables.map((t) => t.parentElement?.closest('table') ?? null);
  const holding = new Set(around);
  tables.forEach((t, i) => {
    const rows = [...t.rows];
    const header = !!t.tHead || rows.some((r) => [...r.cells].some((c) => c.tagName === 'TH'));
    t.toggleAttribute('data-layout', layout({ cells: rows.map((r) => r.cells.length), header, nested: holding.has(t), inside: !!around[i] }));
  });
}

/** The article as safe HTML, without a first heading that only repeats its title (the page shows the title already). A
 *  `mail`'s layout tables are marked; any other article's tables are its own, a web page's code or data. */
export function sanitizeArticle(html: string, title = '', mail = false): string {
  if (!purify) {
    purify = DOMPurify(window);
    purify.addHook('afterSanitizeAttributes', (node) => {
      if (node.tagName === 'A') dressLink(node);
      if (node.tagName === 'IMG') {
        if (!IMAGE.test(node.getAttribute('src') ?? '')) return void node.removeAttribute('src'); // the image goes below
        node.setAttribute('loading', 'lazy');
        node.setAttribute('decoding', 'async');
      }
    });
  }
  const clean = purify.sanitize(html, { FORBID_TAGS, FORBID_ATTR, ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|\/ui\/api\/reading\/images\/)/i, RETURN_DOM_FRAGMENT: true });
  if (!clean) return ''; // no <body> to sanitise (e.g. a frameset document): show nothing
  clean.querySelectorAll('img:not([src])').forEach((n) => n.remove());
  if (mail) markLayout(clean);
  const first = clean.firstElementChild;
  if (first && /^H[1-3]$/.test(first.tagName) && title && squash(first.textContent ?? '') === squash(title)) first.remove();
  const out = document.createElement('div');
  out.append(clean);
  return out.innerHTML;
}
