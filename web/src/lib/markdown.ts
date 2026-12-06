// Markdown to safe HTML for notes and comments. Agents can write both, so their text is untrusted:
// DOMPurify drops scripts and event handlers, and we also refuse styles and form controls.

import DOMPurify from 'dompurify';
import { Marked, marked, Tokenizer, type MarkedExtension } from 'marked';

export const SANITIZE = { FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select'], FORBID_ATTR: ['style'] };

// Everything rendered here can be an agent's (a reply, a comment, a goal's notes): no `class` or `id`, or it could draw
// loam's own buttons beside the real ones. A note keeps them (lib/knowledge: its wikilinks are loam's classes).
const UNTRUSTED = { ...SANITIZE, FORBID_ATTR: [...SANITIZE.FORBID_ATTR, 'class', 'id'] };
export const renderMarkdown = (md: string): string => DOMPurify.sanitize(marked.parse(md || '', { async: false }) as string, UNTRUSTED);

// --- a highlight's passage and note ------------------------------------------------------------------------------
// They are other people's words (Snipd's transcripts and AI notes, imported highlights, Amazon's) or plain text (the
// Reader's, Kindle's), so Markdown is read only for what a passage has: paragraphs and line breaks, lists, a quote,
// bold, italics, code and links. Everything else stays the text it was: raw HTML (shown, never run), headings, rules,
// tables, indented or fenced code, link definitions and strikethrough; an image is its alt text; a link is http(s) or
// mailto only, opening in a new tab; a task list's box is its text ("[ ] "); and a "list" of one item, or numbered
// past 999 (years, most likely), is the lines it was ("1984. That year…" is no list). The renderer makes only those
// tags, its own text escaped (markdown.test.ts holds it to that, without a DOM); DOMPurify then keeps only them, in the
// browser. A passage too long or with too many marks for marked to read in good time (its emphasis is quadratic in
// them: 2 s at 20,000 characters of "**a "), or one it fails on (a quote nested thousands deep overflows its stack), is
// its escaped text with its line breaks: a passage from outside can't freeze or break the page.

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const SAFE_URL = /^(?:https?:\/\/|mailto:)/i;
const off = () => undefined; // a tokenizer that never matches: what it would have read stays text
const OFF = { heading: off, lheading: off, hr: off, code: off, fences: off, table: off, html: off, tag: off, def: off, del: off };
const MAX = 20_000; // characters read as Markdown; loam keeps 8,191 of a highlight it makes
const MARKS = 1_000; // * and _ read as Markdown: about 30 ms at most

function passages(line: boolean): Marked {
  const ext: MarkedExtension = {
    gfm: true,
    breaks: !line,
    tokenizer: { ...OFF, list(src) {
      const t = Tokenizer.prototype.list.call(this, src);
      return t && t.items.length > 1 && !(t.ordered && Number(t.start) > 999) ? t : undefined;
    } },
    renderer: {
      image: ({ text }) => esc(text),
      checkbox: ({ checked }) => (checked ? '[x] ' : '[ ] '),
      link({ href, tokens }) {
        const text = this.parser.parseInline(tokens);
        return !line && SAFE_URL.test(href) ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer nofollow">${text}</a>` : text;
      },
      // One line (a list's row): the same inline marks, its blocks run together, a list's items with a dot between them.
      ...(line && {
        paragraph({ tokens }) { return `${this.parser.parseInline(tokens)} `; },
        br: () => ' ',
        blockquote({ tokens }) { return this.parser.parse(tokens); },
        list({ items }) { return `${items.map((i) => this.parser.parse(i.tokens).trim()).join(' · ')} `; },
      }),
    },
  };
  return new Marked(ext);
}

const PASSAGE = { ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'code', 'ul', 'ol', 'li', 'blockquote', 'a'], ALLOWED_ATTR: ['href', 'start', 'target', 'rel'] };
const LINE = { ALLOWED_TAGS: ['strong', 'em', 'code'], ALLOWED_ATTR: [] as string[] };
const [paper, row] = [passages(false), passages(true)];
// staff-engineer: without a DOM (vitest's node) DOMPurify has no sanitize; the renderer's own output is what's tested.
const clean = (html: string, allow: typeof PASSAGE) => (typeof DOMPurify.sanitize === 'function' ? DOMPurify.sanitize(html, allow) : html);

/** Marked's HTML of `text`, or null when it's too much for it to read in good time, or it fails. */
function read(md: Marked, text: string): string | null {
  if (text.length > MAX || (text.match(/[*_]/g)?.length ?? 0) > MARKS) return null;
  try {
    return md.parse(text, { async: false }) as string;
  } catch {
    return null;
  }
}

/** A highlight's passage or note as HTML for the paper: the Reader's highlights view, Favorites and a review card. */
export const passageHtml = (text: string): string =>
  clean(read(paper, text || '') ?? (text ? `<p>${esc(text.trim()).replace(/\n/g, '<br>')}</p>` : ''), PASSAGE);

/** The same on one line, for a list's row: bold, italics and code only, no link (the row is one), blocks run together. */
export const passageLine = (text: string): string => clean((read(row, text || '') ?? esc(text || '')).trim(), LINE);

/** A passage or note as a control's name: its words without Markdown's marks (a link its text, a pair of ** or __ or
 *  * or ` around words), on one line, its first `n` characters; all of it when that leaves nothing ("***", "- "). */
export function brief(text: string, n = 80): string {
  const plain = (text || '').slice(0, MAX).replace(/!?\[([^[\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)/g, '$1')
    .replace(/(\*\*|__)(?=\S)([^*_\n]+?)(?<=\S)\1/g, '$2').replace(/(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])/g, '$1')
    .replace(/`([^`\n]+)`/g, '$1').replace(/^\s*(?:[-*+>]|\d{1,9}[.)])\s+/gm, '');
  const line = plain.replace(/\s+/g, ' ').trim() || (text || '').replace(/\s+/g, ' ').trim();
  return line.length > n ? `${line.slice(0, n).trimEnd()}…` : line;
}
