// A highlight's passage and note rendered from the Markdown its source gives, and nothing else. vitest runs
// without a DOM, where DOMPurify hands its input back as it was: these hold the renderer's own output to the allow-list
// and prove nothing of DOMPurify, the second line in the browser.
import { describe, expect, it } from 'vitest';
import { brief, passageHtml, passageLine } from './markdown';

const TAGS = /<\/?([a-z0-9]+)/gi;
const tags = (html: string) => new Set([...html.matchAll(TAGS)].map((m) => m[1].toLowerCase()));

describe('passageHtml', () => {
  it('shows a snip as Snipd writes it: speakers in bold, a paragraph each, its lines kept', () => {
    expect(passageHtml('**Host** (00:00:01)\nWelcome to the show.\n\n**Guest** (00:00:05)\nThanks for having me.')).toBe(
      '<p><strong>Host</strong> (00:00:01)<br>Welcome to the show.</p>\n<p><strong>Guest</strong> (00:00:05)<br>Thanks for having me.</p>\n');
  });

  it('shows a list as a list, numbered from where it starts, and bold, italics and code', () => {
    expect(passageHtml('- point one\n- point __two__\n- point *three*')).toBe(
      '<ul>\n<li>point one</li>\n<li>point <strong>two</strong></li>\n<li>point <em>three</em></li>\n</ul>\n');
    expect(passageHtml('3. Third\n4. Fourth with `code`')).toBe('<ol start="3">\n<li>Third</li>\n<li>Fourth with <code>code</code></li>\n</ol>\n');
    expect(passageHtml('> Leave one corner wild.\n> — Ana')).toBe('<blockquote>\n<p>Leave one corner wild.<br>— Ana</p>\n</blockquote>\n');
  });

  it('leaves plain text as it was: one item is no list, and no headings, rules, tables or code blocks', () => {
    expect(passageHtml('1984. That year was odd.')).toBe('<p>1984. That year was odd.</p>\n');
    expect(passageHtml('1984. A year\n1985. Another')).toBe('<p>1984. A year<br>1985. Another</p>\n'); // years, past 999
    expect(passageHtml('- [ ] a\n- [x] b')).toBe('<ul>\n<li>[ ] a</li>\n<li>[x] b</li>\n</ul>\n'); // a task list's boxes are text
    expect(passageHtml('- said he, and left')).toBe('<p>- said he, and left</p>\n');
    expect(passageHtml('# Not a heading')).toBe('<p># Not a heading</p>\n');
    expect(passageHtml('Title\n---\nmore')).toBe('<p>Title</p>\n<p>---<br>more</p>\n'); // a rule's line ends a paragraph, but stays
    expect(passageHtml('a | b\n--|--\n1 | 2')).toBe('<p>a | b<br>--|--<br>1 | 2</p>\n');
    expect(passageHtml('    four spaces in')).toBe('<p>    four spaces in</p>\n');
    expect(passageHtml('snake_case_name and ~about~ 5')).toBe('<p>snake_case_name and ~about~ 5</p>\n');
    expect(passageHtml('')).toBe('');
  });

  it('shows raw HTML as text, never as markup', () => {
    for (const hostile of ['<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '"><svg onload=alert(1)>', '<a href="javascript:alert(1)">x</a>',
      '<style>body{display:none}</style>', '<p class="x" id="y" style="color:red">z</p>', '<button>Delete everything</button>', '<iframe src=//e.example>']) {
      const html = passageHtml(`Before ${hostile} after`);
      expect([...tags(html)], hostile).toEqual(['p']);
      expect(html).toContain('&lt;');
    }
  });

  it('keeps only http(s) and mailto links, escaped, opening in a new tab; an image is its alt text', () => {
    expect(passageHtml('[x](javascript:alert(1)) [y](data:text/html,hi) [z](vbscript:x) [w](/#/settings)')).toBe('<p>x y z w</p>\n');
    expect(passageHtml('[a](HTTPS://e.example/"onmouseover="alert(1))')).toBe(
      '<p><a href="HTTPS://e.example/&quot;onmouseover=&quot;alert(1)" target="_blank" rel="noopener noreferrer nofollow">a</a></p>\n');
    expect(passageHtml('see https://e.example/x')).toContain('<a href="https://e.example/x" target="_blank" rel="noopener noreferrer nofollow">');
    expect(passageHtml('![a <b>tracker</b>](https://t.example/p.png "t")')).toBe('<p>a &lt;b&gt;tracker&lt;/b&gt;</p>\n');
    expect(passageHtml('[ref]: https://e.example\n[ref]')).not.toContain('[ref]</a>');
  });

  it('makes only the tags it allows, whatever it is given', () => {
    const allowed = new Set(['p', 'br', 'strong', 'em', 'code', 'ul', 'ol', 'li', 'blockquote', 'a']);
    const all = passageHtml(['**b** *i* `c` [l](https://e.example) ![i](https://e.example/i.png)', '- a\n- b', '1. a\n2. b', '> q',
      '# h', '***', '```\ncode\n```', '<b>raw</b>', '- [ ] a\n- [x] b', '| a | b |\n|---|---|\n| 1 | 2 |', '~~gone~~', '<details><summary>s</summary>t</details>'].join('\n\n'));
    for (const t of tags(all)) expect(allowed, t).toContain(t);
  });
});

describe('a passage marked can’t read in good time, or fails on', () => {
  it('is its escaped text with its line breaks, quickly', () => {
    const cases = ['> '.repeat(3000) + 'x', '- '.repeat(5000) + 'x', '**a '.repeat(16_000), '_a '.repeat(2_000), `${'word '.repeat(4_100)}<b>`];
    for (const text of cases) {
      const start = performance.now();
      const html = passageHtml(text);
      const line = passageLine(text);
      expect(performance.now() - start, text.slice(0, 12)).toBeLessThan(1_000); // 23 s for the third before the cap
      expect([...tags(html)].every((t) => ['p', 'br', 'strong', 'em', 'code', 'ul', 'ol', 'li', 'blockquote', 'a'].includes(t)), text.slice(0, 12)).toBe(true);
      expect(tags(line).size, text.slice(0, 12)).toBe(0);
    }
    expect(passageHtml('**a '.repeat(16_000)).startsWith('<p>**a **a ')).toBe(true); // past the caps: as written
    expect(passageHtml(`${'x'.repeat(20_001)}\n<b>`)).toBe(`<p>${'x'.repeat(20_001)}<br>&lt;b&gt;</p>`);
  });
});

describe('passageLine', () => {
  it('is one line: its blocks run together, a list’s items with a dot, bold and italics kept, no link and no block', () => {
    expect(passageLine('**Host** (00:00:01)\nWelcome.\n\nThanks.')).toBe('<strong>Host</strong> (00:00:01)\nWelcome. Thanks.');
    expect(passageLine('Three things:\n\n- one\n- *two*\n- three')).toBe('Three things: one · <em>two</em> · three');
    expect(passageLine('Read [this](https://e.example) & <b>that</b>')).toBe('Read this &amp; &lt;b&gt;that&lt;/b&gt;');
    expect(passageLine('> - a\n> - b')).toBe('a · b');
    expect(passageLine('a hard  \nbreak and\\\nanother')).toBe('a hard break and another'); // a <br> would be dropped, gluing words
  });
});

describe('brief', () => {
  it('names a control by the passage’s words, without Markdown’s marks, on one line', () => {
    expect(brief('**Host** (00:00:01)\nWelcome.')).toBe('Host (00:00:01) Welcome.');
    expect(brief('- point one\n- point *two*')).toBe('point one point two');
    expect(brief('choose,   then keep')).toBe('choose, then keep');
    expect(brief('Before [click](javascript:alert(2)) after')).toBe('Before click after');
    expect(brief('a'.repeat(100))).toBe(`${'a'.repeat(80)}…`);
    expect(brief('2*3*4 is *not* `code`')).toBe('2*3*4 is not code'); // only pairs around words
    for (const marks of ['***', '* * *', '- ', '> ', '1. ']) expect(brief(marks), marks).not.toBe(''); // never empty when there's text
    expect(brief('')).toBe('');
  });
});
