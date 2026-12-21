import { describe, expect, it } from 'vitest';
import type { Entry } from './knowledge';
import { closingSections, compare, editableIn, fileTitle, folderPath, folders, frontOf, kinds, linkTarget, merged, newNote, partsOf, pathFor, resolver, retitled, sides, systemNote, under } from './noteedit';

const entry = (path: string, type: string | null = null): Entry =>
  ({ path, title: path.split('/').pop()!.replace(/\.md$/, ''), type, tags: [], updated: null, etag: 'e', conflict: false });

describe('the note’s text', () => {
  it('splits off the frontmatter by the server’s rule, and joins back byte for byte', () => {
    const body = '---\ntitle: X\r\ntags: [a]\n...\n\n\nText [[A]]\n%% kept %%\n';
    const [front, text] = frontOf(body);
    expect(text).toBe('Text [[A]]\n%% kept %%\n'); // what the server's `text` is too (test_notes: a note says where its text starts)
    expect(front + text).toBe(body);
    expect(frontOf('\ufeff---\r\na: 1\r\n---\r\nBody')).toEqual(['\ufeff---\r\na: 1\r\n---\r\n', 'Body']);
    expect(frontOf('No frontmatter\n---\n')).toEqual(['', 'No frontmatter\n---\n']);
    expect(frontOf('---\nnever closed\n')).toEqual(['', '---\nnever closed\n']);
    expect(frontOf('---\na: 1\n---')).toEqual(['---\na: 1\n---', '']);
    expect(frontOf('--- \nnot one\n---\n')).toEqual(['', '--- \nnot one\n---\n']); // the server wants `---` alone
  });
  it('knows an append-only note, whatever the case, and a folder from a name that starts alike', () => {
    expect(under('📘 Knowledge/log.md', ['📘 Knowledge/log.md'])).toBe(true);
    expect(under('📘 knowledge/LOG.md', ['📘 Knowledge/log.md'])).toBe(true);
    expect(under('Logs/a.md', ['Logs/'])).toBe(true);
    expect(under('Logsheet.md', ['Logs/', 'Log'])).toBe(false);
  });
});

describe('the sections a note ends with (#118)', () => {
  // Made up, in the shape of tests/test_agents_only_add.py's YOURS: what `_closing` reads there, this reads alike.
  const FRONT = '---\ntitle: An example\ntype: concept\ntags: [examples]\n---\n';
  const PROSE = 'The first thought.\n\nA second thought.';
  const TAIL = '\n### Related to\n- [[Note one]]\n\n### Tags\n#examples, #more\n';
  const YOURS = FRONT + PROSE + TAIL;
  const join = (p: [string, string, string]) => p.join('');

  it('splits the frontmatter, the text and the closing sections, and joins back byte for byte whatever the file', () => {
    const cases: [string, string, boolean][] = [ // [why, the file, whether its sections are hidden]
      ['frontmatter, text and sections', YOURS, true],
      ['no frontmatter', PROSE + TAIL, true],
      ['a BOM', `\ufeff${YOURS}`, true],
      ['CRLF', YOURS.replace(/\n/g, '\r\n'), true],
      ['no blank line before the first section', `${FRONT}Text.\n### Tags\n#a\n`, true],
      ['no line break at the end', `${FRONT}Text.\n### Source\n- A made-up book`, true],
      ['a Source and a Sources section are one, twice', `${FRONT}Text.\n### Source\n- A\n### Sources\n- B\n`, false],
      ['a section in a fence', `${FRONT}Text.\n\`\`\`\n### Tags\n#a\n\`\`\`\n`, false],
      ['a fence before the sections', `${FRONT}Text.\n~~~\n### Tags\n~~~\n### Tags\n#a\n`, true],
      ['a setext heading after', `${FRONT}Text.\n### Tags\n#a\nA heading\n---\n`, false],
      ['a level-4 heading inside', `${FRONT}Text.\n### Related to\n#### Inside\n- [[A]]\n`, false],
      ['another heading after', `${FRONT}Text.\n### Related to\n- [[A]]\n## More prose\nWords.\n`, false],
      ['only sections and no prose', `${FRONT}### Related to\n- [[A]]\n`, false],
      ['only sections, no frontmatter', '### Tags\n#a\n', false],
      ['a second Tags section', `${FRONT}Text.\n### Tags\n#a\n### Tags\n#b\n`, false],
      ['Tags with prose', `${FRONT}Text.\n### Tags\n#a and some words\n`, false],
      ['a fence in the tail', `${FRONT}Text.\n### Related to\n\`\`\`\n[[A]]\n\`\`\`\n`, false],
      ['a link reference definition under Source', `${FRONT}Prose\n\n### Source\n- Kahneman, Thinking [1]\n\n[1]: https://example.org/book\n`, false], // its URL kept
      ['a prose reference defined in the tail', `${FRONT}See [the book][1].\n\n### Related to\n- [[A]]\n\n[1]: https://example.org/book\n`, false], // it resolves
      ['a footnote definition in the tail', `${FRONT}A claim.[^1]\n\n### Source\n- A book\n\n[^1]: Page 12.\n`, false],
      ['a definition written as a list item', `${FRONT}See [the book][1].\n\n### Source\n- A book\n- [1]: https://example.org/book\n`, false],
      ['an indented line in the tail', `${FRONT}Text.\n### Related to\n- [[A]]\n  - [[B]]\n`, false],
      ['a line of text after a section', `${FRONT}Text.\n### Related to\n- [[A]]\n\nA line after it.\n`, true], // no heading: the section's
      ['no sections', `${FRONT}Text only.\n`, false],
      ['empty', '', false],
      ['frontmatter never closed', '---\ntitle: x\nText.\n### Tags\n#a\n', true],
    ];
    for (const [why, file, hidden] of cases) {
      const parts = partsOf(file);
      expect(join(parts), why).toBe(file);
      expect(parts[0], why).toBe(frontOf(file)[0]);
      expect(parts[2] !== '', why).toBe(hidden);
    }
  });

  it('starts the tail with the line breaks before its heading, so the text ends where the prose does', () => {
    expect(partsOf(YOURS)).toEqual([FRONT, PROSE, TAIL]);
    expect(partsOf(`${FRONT}Words.  \n  \n\n### Tags\n#a\n`)).toEqual([FRONT, 'Words.  ', '\n  \n\n### Tags\n#a\n']); // a hard break's spaces stay
    expect(partsOf(YOURS.replace(/\n/g, '\r\n'))[2]).toBe(TAIL.replace(/\n/g, '\r\n'));
  });

  it('keeps the tail byte for byte, its heading at a line’s start, whatever is done to the text', () => {
    const [front, text, tail] = partsOf(YOURS);
    for (const edited of ['', text.slice(0, -1), `${text}\nA line typed at the end.`, `${text}\n`]) {
      const file = front + edited + tail;
      expect(file.endsWith(TAIL)).toBe(true);
      expect(file).toMatch(/(?:^|\n)### Related to\n/);
    }
    expect(partsOf(front + `${text}\n` + tail)).toEqual([front, text, `\n${tail}`]); // a newline typed at the end: the tail's next time
  });

  it('reads the sections’ items: their non-blank lines without list markers', () => {
    expect(closingSections(TAIL)).toEqual({ related: ['[[Note one]]'], tags: ['#examples, #more'], source: [], sourced: false });
    expect(closingSections('\n### Sources\n* One\n\n1. Two\n+ Three\n-\nFour\n')).toEqual({ related: [], tags: [], source: ['One', 'Two', 'Three', 'Four'], sourced: true });
    expect(closingSections('\n### Tags\n- #a\n- #b, #c\n')?.tags).toEqual(['#a', '#b, #c']);
    expect(closingSections('\n### Tags\n#a, b\n')).toBeNull(); // a word that isn't a #tag
    expect(closingSections('\n### Tags\n# a\n')).toBeNull(); // a heading of another kind
    expect(closingSections('\n### Sources\n- A\n[1]: https://example.org/\n')).toBeNull(); // a definition: the colophon can't show it
  });

  it('says whether the tail has a Source section, even an empty one: the Sources row follows the split, not the saved text', () => {
    expect(closingSections('\n### Source\n')?.sourced).toBe(true); // its own list, empty: the frontmatter's give way
    expect(closingSections('\n### Related to\n- [[A]]\n')?.sourced).toBe(false); // none: the frontmatter's show
    expect(closingSections('\n### Tags\n#a\n### sources ##\n- B\n')?.sourced).toBe(true);
    // A Source section added at the end (as in Markdown, before the save), and then taken out: the split says so.
    expect(closingSections(partsOf(`${YOURS}\n### Source\n- A book\n`)[2])).toMatchObject({ source: ['A book'], sourced: true });
    expect(closingSections(partsOf(YOURS)[2])?.sourced).toBe(false);
  });

  it('knows a vault’s own notes by place: its generated indexes, its logs and the hubs at a lint path’s top', () => {
    const v = { append_only: ['Wiki/log.md'], generated_indexes: ['Wiki/index.md'], lint_paths: ['Wiki/'] };
    expect(systemNote('Wiki/index.md', v)).toBe(true); // a generated index
    expect(systemNote('Wiki/log.md', v)).toBe(true); // append-only
    expect(systemNote('Wiki/Glossary.md', v)).toBe(true); // a hub at the lint path's top
    expect(systemNote('wiki/GLOSSARY.md', v)).toBe(true); // any case
    expect(systemNote('Caf\u00e9/Glossary.md', { ...v, lint_paths: ['Cafe\u0301'] })).toBe(true); // NFC on both, a lint path without its slash
    expect(systemNote('Cafe\u0301/Glossary.md', { ...v, lint_paths: ['Caf\u00e9/'] })).toBe(true);
    expect(systemNote('Wiki/Concepts/Glossary.md', v)).toBe(false); // one folder down: a typed note
    expect(systemNote('Daily/2026-12-01.md', v)).toBe(false);
    expect(systemNote('Wiki/index.md', undefined)).toBe(false); // a vault the page doesn't know
    expect(systemNote('Wiki/index.md', { append_only: [] })).toBe(false); // none of these settings
  });
});

describe('conflicts', () => {
  it('takes every clash from one side, then the other, with git’s labels', () => {
    const text = 'top\n<<<<<<< HEAD\nGitHub’s\n=======\nLoam’s\n>>>>>>> 1a2b3c4 (Update x.md)\nmiddle\n<<<<<<< HEAD\nA\n||||||| base\nO\n=======\nB\n>>>>>>> 1a2b3c4 (Update x.md)\nend\n';
    const s = sides(text)!;
    expect(s.first).toEqual({ label: 'HEAD', text: 'top\nGitHub’s\nmiddle\nA\nend\n' });
    expect(s.second).toEqual({ label: '1a2b3c4 (Update x.md)', text: 'top\nLoam’s\nmiddle\nB\nend\n' });
    expect(sides('no markers\n')).toBeNull();
    expect(sides('<<<<<<< HEAD\nnever closed\n=======\n')).toBeNull();
  });
  it('merges what only one side changed, and leaves a clash between markers', () => {
    const base = 'a\nb\nc\nd\n';
    expect(merged(base, 'a\nB\nc\nd\n', 'a\nb\nc\nD\n')).toEqual({ text: 'a\nB\nc\nD\n', clean: true });
    const clash = merged(base, 'a\nmine\nc\nd\n', 'a\ntheirs\nc\nd\n');
    expect(clash.clean).toBe(false);
    expect(clash.text).toBe('a\n<<<<<<< mine\nmine\n=======\ntheirs\n>>>>>>> theirs\nc\nd\n');
    expect(sides(clash.text)!.second.text).toBe('a\ntheirs\nc\nd\n'); // a hand merge is read back as any conflict
  });
  it('lines up two versions, marking what differs', () => {
    const { left, right } = compare('a\nb\nc', 'a\nB\nc\nd');
    expect(left).toEqual([{ text: 'a', changed: false }, { text: 'b', changed: true }, { text: 'c', changed: false }]);
    expect(right.filter((r) => r.changed).map((r) => r.text)).toEqual(['B', 'd']);
  });
});

describe('a new note', () => {
  it('takes a new folder as typed, each name as a file’s, never `..`, a dot first or an empty one', () => {
    expect(folderPath(' Projects / Garden ')).toBe('Projects/Garden');
    expect(folderPath('../x/./.hidden//y/')).toBe('x/hidden/y');
    expect(folderPath('a:b')).toBe('a b');
    expect(folderPath(' / .. ')).toBe('');
    expect(pathFor(folderPath('Ideas'), 'First')).toBe('Ideas/First.md');
  });
  const notes = [entry('📘 Knowledge/Concepts/A.md', 'concept'), entry('📘 Knowledge/Concepts/B.md', 'Concepts'),
    entry('📘 Knowledge/Inbox/C.md', 'concept'), entry('People/Ana.md', 'person'), entry('index.md')];
  it('goes where most notes of its type are, spelled as most of them spell it', () => {
    expect(kinds(notes)).toEqual([
      { label: 'Concepts', type: 'concept', folder: '📘 Knowledge/Concepts' }, { label: 'People', type: 'person', folder: 'People' }]);
    expect(folders(notes)).toEqual(['', '📘 Knowledge', '📘 Knowledge/Concepts', '📘 Knowledge/Inbox', 'People']);
  });
  it('is named as Obsidian allows, and starts with its frontmatter', () => {
    expect(fileTitle('  What/why: a [[test]]? ')).toBe('What why a test');
    expect(fileTitle('..hidden')).toBe('hidden');
    expect(pathFor('People', 'Ana Novak')).toBe('People/Ana Novak.md');
    expect(pathFor('', 'Top')).toBe('Top.md');
    expect(newNote('Resulting', 'concept', 'personal', '2026-10-26'))
      .toBe('---\ntitle: Resulting\ntype: concept\ncreated: 2026-10-26\nupdated: 2026-10-26\ntags: [personal]\n---\n');
    expect(newNote('Why: it works', null, null, '2026-10-26')).toBe('---\ntitle: "Why: it works"\ncreated: 2026-10-26\nupdated: 2026-10-26\n---\n'); // a vault without a tag: no tags line
    expect(newNote('true', null, 'a b', '2026-10-26')).toContain('title: "true"');
  });
});

describe('a title typed over', () => {
  it('replaces the frontmatter’s title, and nothing else of the file', () => {
    expect(retitled('---\ntitle: Old\ntype: concept\n---\nText with title: Old.\n', 'New: one'))
      .toBe('---\ntitle: "New: one"\ntype: concept\n---\nText with title: Old.\n');
    expect(retitled('---\r\ntype: x\r\ntitle:   Old  \r\n---\r\nText\r\n', 'New')).toBe('---\r\ntype: x\r\ntitle: New\r\n---\r\nText\r\n');
    expect(retitled('---\ntitle: >\n  Folded\n  old\ntags: [a]\n---\n', 'New')).toBe('---\ntitle: New\ntags: [a]\n---\n');
  });
  it('takes the whole of a title on several lines, and every title: there, so no line of the old one is left', () => {
    // A block scalar with a blank line in it; the blank line before the next key stays.
    expect(retitled('---\ntitle: |\n  a\n\n  b\n\ntype: x\n---\nText\n', 'New')).toBe('---\ntitle: New\n\ntype: x\n---\nText\n');
    // A list at column 0, and an empty item in it.
    expect(retitled('---\ntitle:\n- a\n-\n- b\ntype: x\n---\n', 'New')).toBe('---\ntitle: New\ntype: x\n---\n');
    // The key twice: PyYAML reads the last, so both say the new title.
    expect(retitled('---\ntitle: A\ntype: x\ntitle: B\n---\n', 'New')).toBe('---\ntitle: New\ntype: x\ntitle: New\n---\n');
    // CRLF, a block scalar with a blank line in it.
    expect(retitled('---\r\ntitle: |\r\n  a\r\n\r\n  b\r\ntype: x\r\n---\r\n', 'New')).toBe('---\r\ntitle: New\r\ntype: x\r\n---\r\n');
    // Not a title's: a nested key, and the closing line.
    expect(retitled('---\nmeta:\n  title: x\ntitle: |\n  a\n---\n', 'New')).toBe('---\nmeta:\n  title: x\ntitle: New\n---\n');
  });
  it('leaves a file without a title in its frontmatter as it is: the title is the file’s name', () => {
    expect(retitled('Just text\ntitle: no\n', 'New')).toBeNull();
    expect(retitled('---\ntype: concept\n---\ntitle: in the text\n', 'New')).toBeNull();
    expect(retitled('---\nsubtitle: x\n---\n', 'New')).toBeNull();
  });
});

describe('links', () => {
  const paths = ['📘 Knowledge/Mental Models/Decision log.md', 'People/Ana Novak.md', 'A/Twin.md', 'B/Twin.md', 'Attachments/x.png'];
  it('resolves by Obsidian’s rule, as the server does', () => {
    const resolve = resolver(paths);
    expect(resolve('decision LOG')).toBe('📘 Knowledge/Mental Models/Decision log.md');
    expect(resolve('People/Ana Novak')).toBe('People/Ana Novak.md');
    expect(resolve('Mental Models/Decision log.md')).toBe('📘 Knowledge/Mental Models/Decision log.md');
    expect(resolve('Twin')).toBeNull(); // two of one name: only a path picks one
    expect(resolve('B/Twin')).toBe('B/Twin.md');
    expect(resolve('x.png')).toBeNull();
  });
  it('links by the name, or by the path when the name is two notes’', () => {
    expect(linkTarget('People/Ana Novak.md', paths)).toBe('Ana Novak');
    expect(linkTarget('A/Twin.md', paths)).toBe('A/Twin');
  });
});

describe('whether a note opens in its editor (passage.spec.ts, CI run 46274875355)', () => {
  const note = { path: 'Concepts/Decision memory.md', truncated: false };
  const vault = (level: 'read' | 'write', append_only: string[] = []) => ({ level, append_only });

  it('the note’s answer before the vault list, or a list that failed and then Try again: not yet, then yes once it comes', () => {
    expect(editableIn(note, undefined)).toBe(false); // the list on its way, or failed: knowledge.vaults has no such vault
    expect(editableIn(note, vault('write'))).toBe(true);
  });

  it('a vault made writable while the note is open: yes from then on', () => {
    expect(editableIn(note, vault('read'))).toBe(false);
    expect(editableIn(note, vault('write'))).toBe(true);
  });

  it('never for no note, a note cut short, or one under an append-only path', () => {
    expect(editableIn(null, vault('write'))).toBe(false);
    expect(editableIn({ ...note, truncated: true }, vault('write'))).toBe(false);
    expect(editableIn(note, vault('write', ['Concepts/']))).toBe(false);
    expect(editableIn(note, vault('write', ['People/']))).toBe(true);
  });
});
