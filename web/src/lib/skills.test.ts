import { describe, expect, it } from 'vitest';
import escapes from '../../../tests/skills_escape_vectors.json';
import vectors from '../../../tests/skills_ignored_vectors.json';
import { cappedNote, changeCounts, copied, endings, firstLine, folderForm, frontmatter, hiddenNote, ignored, showAllLabel, skillLink, unified, visible } from './skills';

const ops = (r: ReturnType<typeof unified>) => r.lines.map((l) => (l.op === '…' ? `…${l.skipped}` : l.op + l.text));

describe('a skill’s diff', () => {
  it('is one column: the lines around each change, … with how many where more are left out', () => {
    const before = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j'].join('\n');
    expect(unified(before, before.replace('e', 'E'), 1)).toEqual({ capped: [], endings: null, lines: [
      { op: '…', skipped: 3 }, { op: ' ', text: 'd' }, { op: '-', text: 'e' }, { op: '+', text: 'E' }, { op: ' ', text: 'f' }, { op: '…', skipped: 4 },
    ] });
    expect(ops(unified(before, `${before}\nk`))).toEqual(['…7', ' h', ' i', ' j', '+k']);
    // two changes closer than twice the context share their lines
    expect(ops(unified('1\n2\n3\n4\n5', '1\nX\n3\nY\n5', 1))).toEqual([' 1', '-2', '+X', ' 3', '-4', '+Y', ' 5']);
    // a line that reads … is a line like any other
    expect(ops(unified('…\nx', '…\ny', 1))).toEqual([' …', '-x', '+y']);
  });
  it('an added file is all +, a removed one all −; no trailing empty line; equal texts are no lines', () => {
    expect(ops(unified(undefined, '---\nname: x\n'))).toEqual(['+---', '+name: x']);
    expect(ops(unified('gone\n', undefined))).toEqual(['-gone']);
    expect(unified('same\n', 'same').lines).toEqual([]); // only the last newline: the page says so
    expect(unified('a\nb', 'a\nb').lines).toEqual([]);
  });
  const quick = (fn: () => void, ms: number) => {
    const t = performance.now();
    fn();
    expect(performance.now() - t).toBeLessThan(ms);
  };
  it('one change in a long file with blank lines between its paragraphs is quick', () => {
    const md = Array.from({ length: 7999 }, (_, i) => (i % 2 ? '' : `Paragraph ${i}.`)) // a paragraph first and last;
    quick(() => expect(ops(unified(md.join('\n'), md.toSpliced(4000, 1, 'Changed.').join('\n'), 0))).toEqual(['…4000', '-Paragraph 4000.', '+Changed.', '…3998']), 500);
    const blank = Array(20_000).fill('');
    quick(() => expect(ops(unified(blank.join('\n'), ['x', ...blank].join('\n'), 0))).toEqual(['+x', '…19999']), 500);
  });
  it('a long stretch with as many lines on both sides is compared line against line: only what changed is marked', () => {
    const md = Array.from({ length: 7999 }, (_, i) => (i % 2 ? '' : 'Same.'));
    quick(() => {
      const r = unified(md.join('\n'), ['Top.', ...md.slice(1, -1), 'Bottom.'].join('\n'), 0);
      expect(r.capped).toEqual([]);
      expect(ops(r)).toEqual(['-Same.', '+Top.', '…7997', '-Same.', '+Bottom.']);
    }, 500);
    const short = 'a\n\nb\n\nc';
    expect(unified(short, `X\n${short}\nY`)).toEqual({ capped: [], endings: null, lines: [
      { op: '+', text: 'X' }, ...short.split('\n').map((text) => ({ op: ' ', text })), { op: '+', text: 'Y' },
    ] });
  });
  it('a long stretch of different lengths, past the cap: removed, then added, and which lines it is; still quick', () => {
    const md = Array.from({ length: 7999 }, (_, i) => (i % 2 ? '' : 'Same.'));
    quick(() => {
      const r = unified(['Head.', ...md, 'Tail.'].join('\n'), ['Head.', 'Top.', ...md.slice(1), 'Injected.', 'Tail.'].join('\n'), 0);
      expect(r.capped).toEqual([{ from: 2, old: 8000, new: 8001 }]);
      expect(r.lines.filter((l) => l.op === '-')).toHaveLength(7999);
      expect(r.lines.filter((l) => l.op === '+')).toHaveLength(8000);
      expect(r.lines.findIndex((l) => l.op === '+')).toBe(8000); // the … for Head., then every − first
    }, 500);
    expect(cappedNote(unified(['Head.', ...md, 'Tail.'].join('\n'), ['Head.', 'Top.', ...md.slice(1), 'Injected.', 'Tail.'].join('\n')).capped)).toBe(
      'Too long to compare line by line: lines 2–8000 (2–8001 in the new version) are shown as all removed, then all added.'
      + ' A change among them isn’t marked; read them, or compare the file elsewhere.');
  });
  it('a long file of unique lines edited at both ends is compared by diffComm: the change in its middle is marked', () => {
    const text = Array.from({ length: 6000 }, (_, i) => `line ${i}`);
    quick(() => {
      const r = unified(['top', ...text, 'bottom'].join('\n'), ['TOP', ...text.toSpliced(3000, 1, 'middle'), 'BOTTOM'].join('\n'), 0);
      expect(r.capped).toEqual([]);
      expect(ops(r)).toEqual(['-top', '+TOP', '…3000', '-line 3000', '+middle', '…2999', '-bottom', '+BOTTOM']);
    }, 500);
    // 31,000 lines with 1,000 blank ones would take diffComm 9 s: compared in place, quickly, the three changes marked
    const some = Array.from({ length: 31_000 }, (_, i) => (i % 31 ? `line ${i}` : ''));
    quick(() => {
      const r = unified(['top', ...some, 'end'].join('\n'), ['TOP', ...some.toSpliced(15_501, 1, 'mid'), 'last'].join('\n'), 0);
      expect(r.capped).toEqual([]);
      expect(r.lines.filter((l) => l.op !== '…').map((l) => l.op + (l as { text: string }).text)).toEqual(['-top', '+TOP', '-line 15501', '+mid', '-end', '+last']);
    }, 500);
    // one line removed near the top, one added lower down, too long for diffComm: anchored on its unique lines, only
    // those two marked (before, the 491 lines between them were a shifted run)
    const big = Array.from({ length: 40_000 }, (_, i) => `line ${i}`);
    quick(() => {
      const r = unified(['top', ...big, 'bottom'].join('\n'), ['TOP', ...big.toSpliced(10, 1).toSpliced(500, 0, 'new'), 'BOTTOM'].join('\n'), 0);
      expect(r.capped).toEqual([]);
      expect(r.lines.filter((l) => l.op !== '…').map((l) => l.op + (l as { text: string }).text)).toEqual(['-top', '+TOP', '-line 10', '+new', '-bottom', '+BOTTOM']);
    }, 1000);
  });
  it('an inserted line in a very long file of unique lines is marked, and a gap with no anchor still falls back', () => {
    const big = Array.from({ length: 60_000 }, (_, i) => `line ${i}`);
    quick(() => {
      const r = unified(big.join('\n'), big.toSpliced(30_000, 0, 'inserted').join('\n'), 0);
      expect(r.capped).toEqual([]);
      expect(r.lines.filter((l) => l.op !== '…')).toEqual([{ op: '+', text: 'inserted' }]);
    }, 1500);
    // a unique line between two long stretches of repeated lines: the gap before it that changed length is capped, the
    // one after it, as long on both sides, compared in place; and M, the anchor, is common
    quick(() => {
      const xs = (n: number) => Array(n).fill('x');
      const ys = Array(20_000).fill('y');
      const r = unified(['P', ...xs(20_000), 'M', ...ys, 'Q'].join('\n'), ['P2', ...xs(20_001), 'M', ...ys, 'Q2'].join('\n'), 0);
      expect(r.capped).toEqual([{ from: 1, old: 20_001, new: 20_002 }]);
      expect(r.lines.filter((l) => l.op !== '…').slice(-2)).toEqual([{ op: '-', text: 'Q' }, { op: '+', text: 'Q2' }]);
    }, 1500);
    expect(cappedNote([{ from: 5, old: 9, new: 12, fromNew: 6 }])).toContain('lines 5–9 (6–12 in the new version)');
    const many = Array.from({ length: 999 }, (_, i) => ({ from: i * 10 + 1, old: i * 10 + 5, new: i * 10 + 6 }));
    expect(cappedNote(many)).toContain('and 994 more stretches');
    expect(cappedNote(many).length).toBeLessThan(400); // not a 20 KB line
  });
  it('hostile files stay quick: one budget for the whole file, anchors at the top only, no spread of a huge gap', () => {
    // a gap reached through an anchor, with a change every other line: as many parts as lines, never spread into a push
    const a: string[] = [], b: string[] = [];
    for (let i = 0; i < 160_000; i++) { a.push(i % 2 ? 'x' : 'y'); b.push(i % 4 === 1 ? 'z' : (i % 2 ? 'x' : 'y')); }
    quick(() => expect(() => unified([...a, 'ANCHOR', 'end-a'].join('\n'), [...b, 'ANCHOR', 'end-b'].join('\n'))).not.toThrow(), 3000);
    // 50 gaps of blank lines, each under the old cap: summed, they're one budget
    const x = ['X'], y = ['Y'];
    for (let k = 0; k < 50; k++) { x.push(`u${k}`, ...Array(999).fill('')); y.push(`u${k}`, ...Array(1000).fill('')); }
    quick(() => expect(() => unified([...x, 'X'].join('\n'), [...y, 'Y'].join('\n'))).not.toThrow(), 1500);
    // lines once only inside a gap, nested 20,000 deep: anchored at the top level only, so no recursion past one
    const build = (extra: string[]) => { const o: string[] = []; for (let d = 0; d < 20_000; d++) o.push(`m${d + 1}`, `m${d}`); return [...o, ...Array(40_000).fill('f'), ...extra]; };
    quick(() => expect(() => unified(['X0', ...build([]), 'X1'].join('\n'), ['Y0', ...build(['g']), 'Y1'].join('\n'))).not.toThrow(), 3000);
  });
  it('Show all warns before drawing very many rows', () => {
    expect(showAllLabel(1200)).toBe('Show all 1,200 rows');
    expect(showAllLabel(135_000)).toBe('Show all 135,000 rows (this may take a while)');
  });
  it('a diff drawn to its first rows says how many more, and how many of them change something', () => {
    const rows = [...Array.from({ length: 5 }, (_, i) => ({ op: '-' as const, text: `${i}` })), { op: '…' as const, skipped: 9 },
      ...Array.from({ length: 6 }, (_, i) => ({ op: '+' as const, text: `${i}` }))];
    expect(hiddenNote(rows, 3)).toBe('… 9 more rows not shown: 2 removed, 6 added');
    expect(hiddenNote(rows, 6)).toBe('… 6 more rows not shown: 6 added');
    expect(hiddenNote(rows, 11)).toBe('… 1 more row not shown: 1 added');
    expect(hiddenNote(rows, 12)).toBeNull();
    expect(hiddenNote(Array.from({ length: 16_000 }, () => ({ op: '+' as const, text: '' })), 2000)).toBe('… 14,000 more rows not shown: 14,000 added');
  });
  it('a long added or removed file doesn’t overflow the stack', () => {
    const big = Array.from({ length: 200_000 }, (_, i) => `line ${i}`).join('\n');
    const added = unified(undefined, big).lines;
    expect(added).toHaveLength(200_000);
    expect(added.every((l) => l.op === '+')).toBe(true);
    expect(unified(big, undefined).lines.filter((l) => l.op === '-')).toHaveLength(200_000);
    expect(unified(big, `${big}\nmore`, 0).lines).toEqual([{ op: '…', skipped: 200_000 }, { op: '+', text: 'more' }]);
  });
  it('line endings that changed are said once, and the lines compared without them', () => {
    expect(unified('a\nb\n', 'a\r\nb\r\n')).toEqual({ lines: [], capped: [], endings: 'LF → CRLF' });
    expect(ops(unified('a\r\nb\r\n', 'a\nB\n'))).toEqual([' a', '-b', '+B']);
    expect(unified('a\r\nb\r\n', 'a\nB\n').endings).toBe('CRLF → LF');
    expect(unified('a\r\nb\r\n', 'a\r\nB\r\n')).toEqual({ capped: [], endings: null, lines: [{ op: ' ', text: 'a\r' }, { op: '-', text: 'b\r' }, { op: '+', text: 'B\r' }] });
    expect(unified(undefined, 'a\r\n').endings).toBeNull(); // an added file: nothing changed
    expect([endings('a\nb'), endings('a\r\nb\r\n'), endings('a\r\nb\n'), endings('one line'), endings(undefined)]).toEqual(['LF', 'CRLF', 'mixed', null, null]);
  });
  it('counts a diff’s files in words', () => {
    const c = (status: 'added' | 'changed' | 'removed') => ({ path: 'p', status, size: 1, binary: false });
    expect(changeCounts([c('added'), c('added'), c('removed')])).toBe('2 added, 1 removed');
    expect(changeCounts([])).toBe('no files changed');
  });
});

describe('invisible characters', () => {
  it('shows every control and format character but tab and newline as an escape', () => {
    expect(visible('a\u200bb\u{e0041}\u{e0042}\tc\nd\r\u202e\u0007')).toEqual([
      { text: 'a', escape: false }, { text: '\\u{200b}', escape: true }, { text: 'b', escape: false }, { text: '\\u{e0041}', escape: true },
      { text: '\\u{e0042}', escape: true }, { text: '\tc\nd', escape: false }, { text: '\\u{d}', escape: true }, { text: '\\u{202e}', escape: true },
      { text: '\\u{7}', escape: true },
    ]);
  });
  it('a CR that ends a line is a line ending, not an escape; a lone one is', () => {
    expect(visible('a\r\nb\r\n')).toEqual([{ text: 'a\r\nb\r\n', escape: false }]);
    expect(visible('a diff line\r')).toEqual([{ text: 'a diff line\r', escape: false }]);
    expect(visible('a\rb\r\r\n')).toEqual([{ text: 'a', escape: false }, { text: '\\u{d}', escape: true }, { text: 'b', escape: false },
      { text: '\\u{d}', escape: true }, { text: '\r\n', escape: false }]);
    expect(visible('plain café ✓')).toEqual([{ text: 'plain café ✓', escape: false }]);
    expect(visible('')).toEqual([]);
  });
  it('escapes what the server does (tests/skills_escape_vectors.json, which test_skills.py checks), and Cf and Default_Ignorable_Code_Point as the server has them', () => {
    for (const [text, shown] of escapes.escaped) expect(visible(text).map((p) => p.text).join(''), shown).toBe(shown);
    const within = (ranges: number[][], c: number) => ranges.some(([a, b]) => a <= c && c <= b);
    for (let c = 0; c <= 0x10ffff; c++) {
      const s = String.fromCodePoint(c);
      // Node may know newer characters than Python, and escaping more is safe: only one Python has and Node lacks fails.
      if ((within(escapes.ignorable, c) && !/\p{DI}/u.test(s)) || (within(escapes.format, c) && !/\p{Cf}/u.test(s))) expect.fail(`U+${c.toString(16)}`);
    }
  });
});

describe('a link in a skill’s Markdown', () => {
  const paths = ['SKILL.md', 'references/a.md', 'references/b c.md', 'scripts/x.py'];
  it('opens the skill’s file it names, from the file it’s in', () => {
    expect(skillLink('SKILL.md', 'references/a.md', paths)).toBe('references/a.md');
    expect(skillLink('SKILL.md', './references/a.md#part', paths)).toBe('references/a.md');
    expect(skillLink('SKILL.md', 'references/b%20c.md', paths)).toBe('references/b c.md');
    expect(skillLink('references/a.md', '../scripts/x.py', paths)).toBe('scripts/x.py');
    expect(skillLink('references/a.md', 'b%20c.md?x=1', paths)).toBe('references/b c.md');
  });
  it('is inert when it would leave the app: no such file, an anchor, a path from the root', () => {
    for (const href of ['references/none.md', '#part', '', '/ui/api/skills', '../../etc/passwd', '%E0%A4%A']) expect(skillLink('SKILL.md', href, paths), href).toBeNull();
  });
  it('a URL with a scheme is left as it is', () => {
    expect(skillLink('SKILL.md', 'https://example.org/a', paths)).toBeUndefined();
    expect(skillLink('SKILL.md', 'mailto:a@example.org', paths)).toBeUndefined();
  });
});

describe('a folder upload', () => {
  it('leaves out what the server does (tests/skills_ignored_vectors.json, which test_skills_ignored.py checks)', () => {
    for (const [path, expected] of vectors.files) expect(ignored(path as string), path as string).toBe(expected);
  });
  const file = (path: string, text = 'x') => Object.defineProperty(new File([text], path.split('/').at(-1)!), 'webkitRelativePath', { value: path });
  it('sends each kept file, copied, with its path in the folder, and says what it left out', async () => {
    const { form, left } = await folderForm(['crm/SKILL.md', 'crm/.venv/bin/python', 'crm/.venv/lib/y.py', 'crm/scripts/a.py', 'crm/.DS_Store'].map((p) => file(p, p)));
    expect(JSON.parse(form.get('paths') as string)).toEqual(['crm/SKILL.md', 'crm/scripts/a.py']);
    expect(await Promise.all((form.getAll('file') as File[]).map((f) => f.text()))).toEqual(['crm/SKILL.md', 'crm/scripts/a.py']);
    expect(left).toEqual(['.venv/', '.DS_Store']);
  });
  it('refuses more files than the server takes, after leaving out the ignored ones, in the server’s words', async () => {
    const many = Array.from({ length: 5001 }, (_, i) => file(`crm/f${i}.md`));
    await expect(folderForm(many)).rejects.toThrow('more than 5000 files (after leaving out .git, .venv, venv, __pycache__): too many for a skill');
    await expect(folderForm([...many.slice(1), file('crm/.venv/x')])).resolves.toBeTruthy();
  });
  it('a copy keeps the bytes it had', async () => {
    const f = await copied(new File(['before'], 'skill.zip'));
    expect([f.name, await f.text()]).toEqual(['skill.zip', 'before']);
  });
});

describe('SKILL.md on its page', () => {
  it('splits off the frontmatter, so only the instructions are Markdown', () => {
    expect(frontmatter('---\nname: x\ndescription: y\n---\n# X\n\nDo it.\n')).toEqual({ front: 'name: x\ndescription: y', body: '# X\n\nDo it.\n' });
    expect(frontmatter('\uFEFF---\r\nname: x\r\n...\r\nbody')).toEqual({ front: 'name: x', body: 'body' });
    expect(frontmatter('# No frontmatter\n---\nname: x\n---\n')).toEqual({ front: '', body: '# No frontmatter\n---\nname: x\n---\n' });
  });
  it('a description’s first line', () => {
    expect(firstLine('Writes in ASD-STE100.\nUse it when…')).toBe('Writes in ASD-STE100.');
  });
});
