import { describe, expect, it } from 'vitest';
import { noteHtml } from './knowledge';
import { frontOf, partsOf } from './noteedit';
import { changedWords, changeOff, changeOf, fromReading, overMax, placeable, NOT_FOUND, NOT_ONCE, ONE_BLOCK, toBody, toDoc } from './passage';

const FRONT = '---\ntitle: Decision memory\n---\n';
const REST = '🧩 Teams forget why. A decision log keeps the reasons. It costs five minutes.\n';
const BODY = FRONT + REST;
const PASSAGE = 'A decision log keeps the reasons.';

describe('a selection in the editor as a range of the whole file', () => {
  it('is the editor’s offsets after the frontmatter, in UTF-16 code units, emoji counted as two', () => {
    const at = REST.indexOf(PASSAGE);
    expect(at).toBe(21); // 🧩 is two code units: a JavaScript index already counts so
    expect(toBody(BODY, FRONT.length, REST, at, at + PASSAGE.length)).toEqual({ from: FRONT.length + at, to: FRONT.length + at + PASSAGE.length, passage: PASSAGE });
  });

  it('is the offsets themselves in the raw file', () => {
    const at = BODY.indexOf(PASSAGE);
    expect(toBody(BODY, 0, BODY, at, at + PASSAGE.length)?.passage).toBe(PASSAGE);
  });

  it('counts a CRLF note’s line breaks as the file has them, which the editor reads as one', () => {
    const body = 'First line.\r\nSecond, the passage.\r\nThird.\r\n';
    const doc = 'First line.\nSecond, the passage.\nThird.\n';
    const at = doc.indexOf('Second');
    const got = toBody(body, 0, doc, at, doc.indexOf('Third') + 5)!;
    expect(got).toEqual({ from: 13, to: body.indexOf('Third') + 5, passage: 'Second, the passage.\r\nThird' });
    expect(toDoc(body, 0, doc, got.from, got.to)).toEqual({ from: at, to: doc.indexOf('Third') + 5 });
  });

  it('is nothing for an empty selection or edits not saved yet', () => {
    expect(toBody(BODY, FRONT.length, REST, 5, 5)).toBeNull();
    expect(toBody(BODY, FRONT.length, `${REST}typed`, 0, 3)).toBeNull();
  });
});

describe('the anchor in the editor', () => {
  it('is the range less the frontmatter, and nothing when it is in the frontmatter', () => {
    const from = BODY.indexOf(PASSAGE);
    expect(toDoc(BODY, FRONT.length, REST, from, from + PASSAGE.length)).toEqual({ from: from - FRONT.length, to: from - FRONT.length + PASSAGE.length });
    expect(toDoc(BODY, FRONT.length, REST, 4, 10)).toBeNull();
    expect(toDoc(BODY, FRONT.length, `${REST}typed`, from, from + 3)).toBeNull();
  });
});

describe('a note whose closing sections are outside the editor (#118)', () => {
  const TAIL = '\n### Related to\n- [[Note one]]\n';
  const body = `${BODY}${TAIL}`;
  const [front, text, tail] = partsOf(body);
  const end = body.length - tail.length;

  it('maps between the editor’s text and the file within [start, end)', () => {
    expect([front, tail]).toEqual([FRONT, `\n${TAIL}`]); // REST's own last line break too
    const at = text.indexOf(PASSAGE);
    const got = toBody(body, front.length, text, at, at + PASSAGE.length, end)!;
    expect(got).toEqual({ from: FRONT.length + at, to: FRONT.length + at + PASSAGE.length, passage: PASSAGE });
    expect(toDoc(body, front.length, text, got.from, got.to, end)).toEqual({ from: at, to: at + PASSAGE.length });
    expect(toBody(body, front.length, text, at, at + PASSAGE.length)).toBeNull(); // without `end`: the tail isn't the editor's
    expect(toDoc(body, front.length, text, end + 2, end + 6, end)).toBeNull(); // a range in the closing sections
    expect(overMax(body, front.length, text, 0, text.length, end)).toBe(false);
  });

  it('counts a CRLF note’s line breaks as the file has them', () => {
    const crlf = body.replace(/\n/g, '\r\n');
    const [f, t, tl] = partsOf(crlf);
    const doc = t.replace(/\r\n/g, '\n'), e = crlf.length - tl.length;
    const from = doc.indexOf('🧩'), to = doc.length;
    const got = toBody(crlf, f.length, doc, from, to, e)!;
    expect(got.passage).toBe(t.slice(t.indexOf('🧩')));
    expect(toDoc(crlf, f.length, doc, got.from, got.to, e)).toEqual({ from, to });
  });
});

describe('a change as one span', () => {
  it('keeps the words both have and marks what is taken out and put in', () => {
    expect(changeOf('A log keeps the reasons. It costs five minutes.', 'A log keeps the reasons. Written at the time, it costs five minutes.'))
      .toEqual({ head: 'A log keeps the reasons. ', out: 'It', in: 'Written at the time, it', tail: ' costs five minutes.' });
    expect(changeOf('Short.', 'Short. And more.')).toEqual({ head: 'Short.', out: '', in: ' And more.', tail: '' });
  });
});

// --- a selection in the reading view ------------------------------------------------------------------------------
// The note rendered as the reading view renders it (noteHtml, before DOMPurify, which keeps every data- attribute), read
// into a small stand-in of the DOM (the suite has none), and a selection made in its text as a browser makes one: from
// its first selected character to its last (lib/passage `ends` does that in the page; e2e/passage.spec.ts tests it there).

class FakeText {
  constructor(readonly data: string, readonly parentElement: FakeEl) {}
}
class FakeEl {
  readonly kids: (FakeEl | FakeText)[] = [];
  constructor(readonly tagName: string, private readonly attrs: Record<string, string>, readonly parentElement: FakeEl | null) {}
  getAttribute(name: string) { return this.attrs[name] ?? null; }
  contains(other: unknown): boolean { return other === this || this.kids.some((k) => k === other || (k instanceof FakeEl && k.contains(other))); }
  texts(): FakeText[] { return this.kids.flatMap((k) => (k instanceof FakeEl ? k.texts() : [k])); }
  get textContent() { return this.texts().map((t) => t.data).join(''); }
}
const decode = (s: string) => s.replace(/&(amp|lt|gt|quot|#39);/g, (_, e: string) => ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" })[e]!);

/** marked's HTML, which is well formed, as a tree: tags, their attributes, and text. */
function parse(html: string): FakeEl {
  const root = new FakeEl('ARTICLE', {}, null);
  let at = root;
  for (const m of html.matchAll(/<(\/?)([a-z][a-z0-9]*)((?:\s+[a-z-]+(?:="[^"]*")?)*)\s*\/?>|([^<]+)/gi)) {
    if (m[4] !== undefined) at.kids.push(new FakeText(decode(m[4]), at));
    else if (m[1]) at = at.parentElement!;
    else {
      const el = new FakeEl(m[2].toUpperCase(), Object.fromEntries([...m[3].matchAll(/([a-z-]+)(?:="([^"]*)")?/gi)].map((a) => [a[1], decode(a[2] ?? '')])), at);
      at.kids.push(el);
      if (!['br', 'hr', 'img', 'input'].includes(m[2].toLowerCase())) at = el;
    }
  }
  return root;
}

const ctx = { vault: 7, resolve: (t: string) => (t === 'Decision log' ? 'Concepts/Decision log.md' : null) };

/** Select the `n`th `shown` in the rendered note `body` (the whole file), ask, and get the anchor's range and passage. */
function select(body: string, shown: string, n = 0, dom = (html: string) => html) {
  const text = frontOf(body)[1], src = text.replace(/\r\n?/g, '\n');
  const root = parse(dom(noteHtml(text, ctx)));
  const nodes = root.texts(), all = nodes.map((t) => t.data).join('');
  let i = all.indexOf(shown);
  for (let k = 0; k < n; k++) i = all.indexOf(shown, i + 1);
  if (i < 0) throw new Error(`Not rendered: ${shown}`);
  const spot = (at: number, last: boolean) => {
    let before = 0;
    for (const node of nodes) {
      if (last ? at <= before + node.data.length : at < before + node.data.length) return { node, offset: at - before };
      before += node.data.length;
    }
    throw new Error('past the end');
  };
  const got = fromReading(src, root, spot(i, false), spot(i + shown.length, true), shown);
  if ('error' in got) throw new Error(got.error); // the page's toast
  return toBody(body, body.length - text.length, src, got.from, got.to)!;
}

const NOTE = `---\ntitle: Formatting\n---\n🧩 Some **bold text** and a [link](https://example.org/a_b) here; see [[Decision log|the log]], [[Nowhere]] and \`make test\`.\n\n- first item\n- second **item**\n  - nested *one*\n\n## A heading\n\n> quoted line one\n> line two, line again\n\nLast paragraph.\n`;
const range = (passage: string) => ({ from: NOTE.indexOf(passage), to: NOTE.indexOf(passage) + passage.length, passage });

describe('a selection in the reading view as a range of the whole file', () => {
  it('maps a selection across bold and a link to their whole Markdown, exactly', () => {
    expect(select(NOTE, 'bold text and a link')).toEqual(range('**bold text** and a [link](https://example.org/a_b)'));
    expect(select(NOTE, 'Some bold')).toEqual(range('Some **bold text**'));
    expect(select(NOTE, 'old tex')).toEqual(range('old tex')); // inside the bold: exactly that
    expect(select(NOTE, 'link here')).toEqual(range('[link](https://example.org/a_b) here'));
  });

  it('counts UTF-16 code units, an emoji as two, as the server slices', () => {
    const got = select(NOTE, 'Some bold');
    expect(got.from).toBe(NOTE.indexOf('Some')); // a JavaScript index counts so
    expect(got.from).toBe([...NOTE.slice(0, NOTE.indexOf('Some'))].length + 1); // one more than the code points before it
  });

  it('takes in a wikilink whole, its label not being its Markdown', () => {
    expect(select(NOTE, 'the log')).toEqual(range('[[Decision log|the log]]'));
    expect(select(NOTE, 'he lo')).toEqual(range('[[Decision log|the log]]'));
    expect(select(NOTE, 'see the')).toEqual(range('see [[Decision log|the log]]'));
    expect(select(NOTE, 'Nowhere (no note yet) and')).toEqual(range('[[Nowhere]] and')); // its screen reader's words too, as a drag takes them
  });

  it('takes in a refused image whole, as the link renderNote’s DOM pass makes of it, and in a link the link', () => {
    // The DOM pass (lib/knowledge `loading`), as it does it: a link to the image's address, its alt the words, its place
    // kept; inside a link, the words only.
    const pass = (html: string) => html
      .replace(/(<a [^>]*>)<img data-src="[^"]*" src="[^"]*" alt="([^"]*)">/g, '$1$2')
      .replace(/<img data-src="([^"]*)" src="([^"]*)" alt="([^"]*)">/g, '<a href="$2" data-src="$1">$3</a>');
    const body = 'See ![a chart](https://example.org/c.png) and [![md](https://e/md.png)](https://b) here.\n';
    const whole = (passage: string) => ({ from: body.indexOf(passage), to: body.indexOf(passage) + passage.length, passage });
    expect(select(body, 'chart', 0, pass)).toEqual(whole('![a chart](https://example.org/c.png)'));
    expect(select(body, 'See a', 0, pass)).toEqual(whole('See ![a chart](https://example.org/c.png)'));
    expect(select(body, 'md', 0, pass)).toEqual(whole('[![md](https://e/md.png)](https://b)'));
    expect(select(body, 'md here', 0, pass)).toEqual(whole('[![md](https://e/md.png)](https://b) here'));
  });

  it('maps in a code span exactly, and takes it in whole when the selection leaves it', () => {
    expect(select(NOTE, 'make')).toEqual(range('make'));
    expect(select(NOTE, 'and make test')).toEqual(range('and `make test`'));
    expect(select(NOTE, 'test.')).toEqual(range('`make test`.'));
  });

  it('maps a list item, a nested one, a heading, and a selection from one item into the next', () => {
    expect(select(NOTE, 'second item')).toEqual(range('second **item**'));
    expect(select(NOTE, 'nested one')).toEqual(range('nested *one*'));
    expect(select(NOTE, 'A heading')).toEqual(range('A heading'));
    expect(select(NOTE, 'item\nsecond')).toEqual(range('item\n- second'));
  });

  it('refuses ends in two blocks unless both map, and finds a quote’s further lines by their text, once', () => {
    expect(() => select(NOTE, 'line again\n\nLast')).toThrow(ONE_BLOCK); // the quote's second line isn't placed
    expect(select(NOTE, 'line two')).toEqual(range('line two'));
    expect(() => select(NOTE, 'line')).toThrow(NOT_ONCE);
    expect(select(NOTE, 'paragraph.')).toEqual(range('paragraph.'));
  });

  it('maps a quote’s paragraphs, the blank between them not being in the Markdown as marked has it', () => {
    expect(select('> First.\n>\n> Second **bold** end.\n', 'bold end')).toEqual({ from: 20, to: 32, passage: '**bold** end' });
  });

  it('never places a part past words, where only another part’s text matches it', () => {
    // The quote's first paragraph, read without its `>`, is "x one\ny", which is in the note only in its second (a lazy line).
    const body = '> x one\n> y\n>\n> q x one\ny\n';
    expect(() => select(body, 'x one')).toThrow(NOT_ONCE); // not the second paragraph's
    expect(select(body, 'q x').passage).toBe('q x');
  });

  it('takes in a run whose text isn’t its Markdown (an entity, an escape) whole, and keeps CRLF line endings', () => {
    const body = 'Fish &amp; chips \\*today\\*.\r\nNext line.\r\n';
    expect(select(body, 'Fish')).toEqual({ from: 0, to: 4, passage: 'Fish' }); // before the entity: exact
    expect(select(body, 'chips').passage).toBe('Fish &amp; chips ');
    expect(select(body, 'today').passage).toBe('today');
    expect(select(body, '*today*').passage).toBe('\\*today\\*'); // each escape whole
    expect(select(body, 'chips *today*.\nNext').passage).toBe('Fish &amp; chips \\*today\\*.\r\nNext');
  });

  it('falls back to the selected text only in a block that’s plain text, never where it reads alike elsewhere', () => {
    // Each in a quote's second line, which isn't placed: found once in the Markdown, but not where it was selected.
    expect(() => select('> line one\n> AT&amp;T vs AT&T\n', 'AT&T')).toThrow(NOT_FOUND); // the first is an entity's
    expect(() => select('> line one\n> [CRM:01M5DC2Q8VJ6S9WZ0GXE4K7B1T] contact me\n', 'contact')).toThrow(NOT_FOUND); // the link's label
    expect(() => select('> line one\n> see [click](https://x.com/AT&T) and AT&amp;T\n', 'AT&T')).toThrow(NOT_FOUND); // inside the address
    expect(() => select('> one\n> \\*note\\* and *note*\n', 'note')).toThrow(NOT_FOUND); // the escaped one, not the italic
    expect(select('> line one\n> plain words here\n', 'words').passage).toBe('words'); // plain text still is
    // Over a line break: the Markdown has the prefixed line's `x\n> y`, a lazy line's `x\ny` would be found instead.
    expect(() => select('> foo x\n> y bar x\ny\n', 'x\ny')).toThrow(NOT_FOUND);
    expect(() => select('- foo x\n  y bar x\ny\n', 'x\ny')).toThrow(NOT_FOUND);
    expect(select('- a\n  b c\n', 'b c')).toEqual({ from: 6, to: 9, passage: 'b c' }); // an item's further line, its marker stripped
  });

  it('places a list item’s text after its marker, and a code span’s after its backticks', () => {
    expect(select('1. 1\n2. 2\n', '1')).toEqual({ from: 3, to: 4, passage: '1' });
    expect(select('10. 0\n', '0')).toEqual({ from: 4, to: 5, passage: '0' });
    expect(select('1) 1\n', '1')).toEqual({ from: 3, to: 4, passage: '1' });
    expect(select('A `` ` `` b\n', '`')).toEqual({ from: 5, to: 6, passage: '`' });
  });

  it('places a fenced block’s code past its first line, where its language is', () => {
    expect(select('```js\njs\n```\n', 'js')).toEqual({ from: 6, to: 8, passage: 'js' });
  });

  it('refuses an empty range, a place past the note’s end, and text outside the renderer’s blocks', () => {
    const at = (html: string, src: string) => {
      const root = parse(html), [node] = root.texts();
      return fromReading(src, root, { node, offset: 0 }, { node, offset: node.data.length }, node.data);
    };
    expect(at('<p data-src="0,3"><span data-text="2,2">x</span></p>', 'abc')).toEqual({ error: NOT_FOUND });
    expect(at('<p><span data-text="0,9">ab</span></p>', 'ab')).toEqual({ error: NOT_FOUND });
    // Text in an element of a note's own HTML is in no block of the renderer's, even inside one that has a place.
    expect(at('<blockquote data-src="0,5"><div>x y x</div></blockquote>', 'x y x')).toEqual({ error: NOT_FOUND });
  });

  it('never trusts a place a note’s own HTML claims', () => {
    const html = noteHtml('A <span data-src="0,1" data-text="0,1">fake</span> part.', ctx);
    expect(html).toContain('data-note-src="0,1"');
    expect(html).not.toMatch(/<span data-(?:src|text)="0,1"/);
  });

  it('leaves the text in a paragraph’s inline SVG unplaced, and maps the text around it exactly', () => {
    const body = 'Before <svg viewBox="0 0 9 9"><text x="1" y="5">Hi</text></svg> after it.\n';
    expect(noteHtml(body, ctx)).toContain('<text x="1" y="5">Hi</text>'); // no <span> the browser moves out of the SVG
    expect(select(body, 'after it')).toEqual({ from: body.indexOf('after it'), to: body.indexOf('after it') + 8, passage: 'after it' });
    expect(() => select(body, 'Hi')).toThrow(NOT_FOUND);
  });

  it('places every run of plain text where its text is in the note', () => {
    const md = frontOf(NOTE)[1];
    for (const m of noteHtml(md, ctx).matchAll(/data-text="(\d+),(\d+)">([^<]*)</g)) expect(md.slice(+m[1], +m[2])).toBe(decode(m[3]));
  });
});

describe('a change in place', () => {
  it('highlights the words a change put in, each run one range, never the spaces around it', () => {
    const before = 'A decision log keeps teh reasons next to the outcome.';
    const after = 'A decision log keeps the reasons beside the outcome.';
    expect(changedWords(before, after).map((r) => after.slice(r.from, r.to))).toEqual(['the', 'beside']);
    expect(changedWords('One two three.', 'One, two and three.').map((r) => [r.from, r.to])).toEqual([[0, 4], [9, 12]]);
    expect(changedWords('Keep it all here.', 'Keep it here.')).toEqual([]); // only taken out: nothing to mark
    expect(changedWords('', 'All new words')).toEqual([{ from: 0, to: 13 }]); // spaces inside a run stay in it
    expect(changedWords('Same.', 'Same.')).toEqual([]);
  });

  it('is one range from the first new word to the last past its cap, still true', () => {
    const before = Array.from({ length: 2100 }, (_, i) => `w${i}`).join(' ');
    const after = before.replace('w5 ', 'x5 ').replace('w2000', 'x2000');
    const got = changedWords(before, after);
    expect(got).toHaveLength(1);
    expect(after.slice(got[0].from, got[0].to)).toMatch(/^x5 .* x2000$/);
  });

  it('counts a selection for its 5,000 characters as loam does: the note’s own line endings, code points', () => {
    const lines = Array.from({ length: 100 }, () => 'x'.repeat(49)), doc = `${lines.join('\n')}\n`; // 5,000 in the editor
    expect(doc.length).toBe(5_000);
    expect(overMax(doc, 0, doc, 0, doc.length)).toBe(false);
    const crlf = doc.replace(/\n/g, '\r\n'); // the same note saved with \r\n: 5,100 as loam counts it
    expect(overMax(crlf, 0, doc, 0, doc.length)).toBe(true);
    const front = '---\r\na: b\r\n---\r\n';
    expect(overMax(front + crlf, front.length, doc, 0, 4_900)).toBe(false); // after the frontmatter: 4,998 with its 98 \r\n
    expect(overMax(crlf, 0, `${doc}typed`, 0, 5_001)).toBe(true); // edits not saved yet: the editor's own text
    const emoji = '🧩'.repeat(5_000); // 10,000 UTF-16 code units, 5,000 code points
    expect(overMax(emoji, 0, emoji, 0, emoji.length)).toBe(false);
  });

  it('says why Change… is off, or nothing', () => {
    const on = { editable: true, generated: false, chief: true, privateNote: false, long: false, waiting: false };
    expect(changeOff(on)).toBeNull();
    expect(changeOff({ ...on, editable: false })).toBe('This note takes no changes here');
    expect(changeOff({ ...on, generated: true })).toBe('This note takes no changes here');
    expect(changeOff({ ...on, chief: null })).toMatch(/^Pick a chief of staff/);
    expect(changeOff({ ...on, chief: false })).toMatch(/can’t read this vault/);
    expect(changeOff({ ...on, privateNote: true })).toMatch(/#private/);
    expect(changeOff({ ...on, long: true })).toBe('The selection is over 5,000 characters: select less to change it, or ask an agent about it');
    expect(changeOff({ ...on, waiting: true })).toBe('A change to this note is on its way');
  });
});

describe('placing a change that arrived', () => {
  it('only where the passage is exactly as asked, in the editor it was asked from', () => {
    expect(placeable(PASSAGE, PASSAGE, true)).toBe(true);
    expect(placeable(PASSAGE, `${PASSAGE} `, true)).toBe(false); // changed meanwhile: shown with Copy
    expect(placeable(PASSAGE, null, true)).toBe(false); // gone
    expect(placeable(PASSAGE, PASSAGE, false)).toBe(false); // another note, or a new editor (Markdown switched)
  });
});
