// Editing a note: pure helpers for the editor (components/NoteEditor.svelte) and the Knowledge page, tested on
// their own (noteedit.test.ts): the note split where its text starts, both sides of a conflict, a three-way merge, where
// a new note goes and what it starts with, and which note a wikilink is (loam/integrations/vault.py's Resolver, here).

import { diffComm, merge } from 'node-diff3';
import { byType, type Entry, type Note, type Vault } from './knowledge';

// --- the note's text ---------------------------------------------------------------------------------------------------

/** A note's file as [its frontmatter, the rest], split by the server's rule (loam/integrations/vault.py `frontmatter`):
 *  a first line `---`, up to a line `---` or `...`, and the blank lines after it. The editor gets the rest, and a save
 *  puts the frontmatter back as it was, byte for byte. No frontmatter (or one never closed): ['', the file]. */
export function frontOf(file: string): [string, string] {
  const start = file.startsWith('\ufeff') ? 1 : 0;
  const nl = file.indexOf('\n', start);
  if (nl < 0 || file.slice(start, nl).replace(/\r$/, '') !== '---') return ['', file];
  const end = /^(?:---|\.\.\.)[ \t]*\r?$/m.exec(file.slice(nl + 1));
  if (!end) return ['', file];
  const rest = file.slice(nl + 1 + end.index + end[0].length).replace(/^[\r\n]+/, '');
  return [file.slice(0, file.length - rest.length), rest];
}

// --- the sections a note ends with (#118) ------------------------------------------------------------------------------
// A note may end with `### Related to`, `### Tags` and `### Source(s)` (older notes have them, agents add to yours:
// loam/notes.py `CLOSING`, ADR 0019). The page shows them in the note's colophon, so the editor never holds them, as it
// never holds the frontmatter: a save carries them back byte for byte.

const CLOSING = new Set(['related to', 'tags', 'source', 'sources']);
const HEADING = /^(#{1,6})[ \t]+([^\n]*?)[ \t#]*$/; // loam/lint.py HEADING (`.` there takes a lone \r)
const SETEXT = /^ {0,3}(?:=+|-+)[ \t]*$/; // loam/lint.py SETEXT
const MARKER = /^(?:[-*+]|\d{1,9}[.)])(?:[ \t]+|$)/; // a list item's marker
const TAG_LINE = /^(?:[ \t,]*#[^\s#,]+)*[ \t,]*$/; // #tags, commas and spaces only
const linesOf = (text: string) => text.match(/[^\n]*\n|[^\n]+$/g) ?? []; // each with its end (loam/notes.py `_lines`)

/** Where the closing sections begin among these lines, exactly as loam/notes.py `_closing`: the first `### Related to`,
 *  `### Tags` or `### Source(s)` heading that only such headings follow to the end; `lines.length` when there's none.
 *  Fenced code holds no heading; a setext heading (text over a line of = or -) is never one of them. */
function closing(lines: string[]): number {
  let start = lines.length, fence: string | null = null, prev = '';
  lines.forEach((raw, i) => {
    const line = raw.replace(/[\r\n]+$/, '');
    const stripped = line.trimStart();
    let m: RegExpExecArray | null;
    if (fence) fence = stripped.startsWith(fence) ? null : fence;
    else if (stripped.startsWith('```') || stripped.startsWith('~~~')) fence = stripped.slice(0, 3);
    else if ((m = HEADING.exec(line))) start = m[1].length === 3 && CLOSING.has(m[2].trim().toLowerCase()) ? Math.min(start, i) : lines.length;
    else if (SETEXT.test(line) && prev.trim()) start = lines.length;
    prev = line;
  });
  return start;
}

/** The closing sections' items, and whether there's a Source section (`sourced`: its own list, even an empty one, which
 *  the frontmatter's sources give way to; knowledge `hasSourceHeading` says the same of a text). */
export type Sections = { related: string[]; tags: string[]; source: string[]; sourced: boolean };

const DEFINITION = /^\s{0,3}\[[^\]]+\]:/; // a link reference's definition (`[1]: url`) or a footnote's (`[^1]: text`)

/** The closing sections of a tail (`partsOf`'s), each as its items: its non-blank lines, their list markers taken off.
 *  Null when the colophon couldn't show all of it: a line indented or fenced, a link reference's or footnote's
 *  definition (the colophon's items don't show it, and the prose's `[text][1]` wouldn't resolve without it), a Tags
 *  section with anything but #tags, commas, spaces and list markers, or a section twice (`### Source` and `### Sources`
 *  are one). */
export function closingSections(tail: string): Sections | null {
  const out: Sections = { related: [], tags: [], source: [], sourced: false };
  const seen = new Set<keyof Sections>();
  let at: keyof Sections | null = null;
  for (const raw of linesOf(tail)) {
    const line = raw.replace(/[\r\n]+$/, '');
    if (!line.trim()) continue;
    if (/^[ \t]/.test(line) || /^(?:```|~~~)/.test(line) || DEFINITION.test(line)) return null;
    const m = HEADING.exec(line);
    if (m) {
      const name = m[2].trim().toLowerCase();
      if (m[1].length !== 3 || !CLOSING.has(name)) return null; // not one of them: `_closing` would have said no tail
      at = name === 'related to' ? 'related' : name === 'tags' ? 'tags' : 'source';
      if (seen.has(at)) return null;
      seen.add(at);
      continue;
    }
    const item = line.replace(MARKER, '').trim();
    if (DEFINITION.test(item)) return null; // a definition written as a list item (`- [1]: url`) is one too
    if (at === 'tags' && !TAG_LINE.test(item)) return null;
    if (at && item) out[at].push(item);
  }
  out.sourced = seen.has('source');
  return out;
}

/** A note's file as [its frontmatter, its text, the closing sections it ends with], `front + text + tail === file`
 *  whatever the file. `front` is frontOf's; `tail` starts at `_closing`'s heading, with the line breaks before it, so
 *  the text ends where its prose does and nothing typed at its end can join the heading's line. No tail ('') when
 *  there's none, when nothing comes before it in the text (no line break to keep them apart), or when the colophon
 *  couldn't show all of it (`closingSections`): such a note shows its sections in its text, as before. */
export function partsOf(file: string): [string, string, string] {
  const [front, rest] = frontOf(file);
  const lines = linesOf(rest);
  const k = closing(lines);
  if (k === lines.length) return [front, rest, ''];
  const prose = lines.slice(0, k).join('');
  const breaks = /(?:\r?\n[ \t]*)*$/.exec(prose)![0];
  const text = prose.slice(0, prose.length - breaks.length);
  const tail = rest.slice(text.length);
  return /^\r?\n/.test(tail) && closingSections(tail) ? [front, text, tail] : [front, rest, ''];
}

/** Whether a path is one of these, or inside one (a prefix ending in `/` is a folder), whatever the case: the server's
 *  `under`, for the vault's append-only notes. */
export function under(path: string, prefixes: string[]): boolean {
  const p = path.normalize('NFC').toLowerCase();
  return prefixes.some((q) => {
    const k = q.normalize('NFC').toLowerCase();
    return p === k.replace(/\/$/, '') || p.startsWith(k.endsWith('/') ? k : `${k}/`);
  });
}

/** Whether a backlink's note is one of its vault's own (loam's or the lint's), which the colophon doesn't list: one of
 *  its generated indexes, under its append-only paths (the logs), or a hub, a file directly at the top of a lint path
 *  (loam/lint.py: "the files at a lint path's top (an index, a glossary, a log) are its hubs"). By place, never by
 *  name. A vault the page doesn't know has none. staff-engineer: a glossary kept deeper in a folder still shows; a
 *  vault setting is the upgrade if that bites. */
export function systemNote(path: string, vault: Pick<Vault, 'append_only' | 'generated_indexes' | 'lint_paths'> | undefined): boolean {
  if (!vault) return false;
  const p = path.normalize('NFC').toLowerCase();
  return (vault.generated_indexes ?? []).some((g) => g.normalize('NFC').toLowerCase() === p) || under(path, vault.append_only)
    || (vault.lint_paths ?? []).some((l) => {
      const top = `${l.normalize('NFC').toLowerCase().replace(/\/+$/, '')}/`; // lint.py `_folder`
      return p.startsWith(top) && !p.slice(top.length).includes('/');
    });
}

/** Whether a note opens in its editor: its vault one you may write (undefined till the vault list has come), the note
 *  whole, and not under an append-only path. The Knowledge page follows it live, so the editor opens whenever it turns
 *  true: a list that comes after the note, a Try again after it failed, a vault made writable while the note is open. */
export function editableIn(note: Pick<Note, 'path' | 'truncated'> | null, vault: Pick<Vault, 'level' | 'append_only'> | undefined): boolean {
  return !!note && vault?.level === 'write' && !note.truncated && !under(note.path, vault.append_only);
}

// --- conflicts ---------------------------------------------------------------------------------------------------------

export type Side = { label: string; text: string };

/** The two versions of a file git left conflict markers in (a sync's, loam/integrations/vault.py `pick`): every clash
 *  taken from its first side, then from its second, with the labels git gave them. null: no markers. */
export function sides(text: string): { first: Side; second: Side } | null {
  const first: string[] = [];
  const second: string[] = [];
  let labels: [string, string] | null = null;
  let at: 'both' | 'first' | 'base' | 'second' = 'both';
  let a = '';
  for (const line of text.split('\n')) {
    const bare = line.replace(/\r$/, '');
    if (at === 'both' && (bare === '<<<<<<<' || bare.startsWith('<<<<<<< '))) {
      at = 'first';
      a = bare.slice(8);
    } else if (at === 'first' && (bare === '|||||||' || bare.startsWith('||||||| '))) {
      at = 'base'; // diff3 style: what both started from, in neither result
    } else if ((at === 'first' || at === 'base') && bare === '=======') {
      at = 'second';
    } else if (at === 'second' && (bare === '>>>>>>>' || bare.startsWith('>>>>>>> '))) {
      at = 'both';
      labels ??= [a, bare.slice(8)];
    } else if (at === 'both') {
      first.push(line);
      second.push(line);
    } else if (at === 'first') first.push(line);
    else if (at === 'second') second.push(line);
  }
  if (!labels || at !== 'both') return null; // none, or one never closed: not git's
  return { first: { label: labels[0], text: first.join('\n') }, second: { label: labels[1], text: second.join('\n') } };
}

/** Yours and theirs merged against the version you both started from: what only one side changed is taken; a clash is
 *  left between markers (`mine`, `theirs`) for you to settle by hand. */
export function merged(base: string, mine: string, theirs: string): { text: string; clean: boolean } {
  const m = merge(mine, base, theirs, { stringSeparator: '\n', label: { a: 'mine', b: 'theirs' } });
  return { text: m.result.join('\n'), clean: !m.conflict };
}

export type Row = { text: string; changed: boolean };

/** Two versions line by line, side by side: each line marked when the other side doesn't have it there. */
export function compare(a: string, b: string): { left: Row[]; right: Row[] } {
  const left: Row[] = [];
  const right: Row[] = [];
  for (const part of diffComm(a.split('\n'), b.split('\n'))) {
    if (part.common) {
      for (const text of part.common) {
        left.push({ text, changed: false });
        right.push({ text, changed: false });
      }
    } else {
      for (const text of part.buffer1 ?? []) left.push({ text, changed: true });
      for (const text of part.buffer2 ?? []) right.push({ text, changed: true });
    }
  }
  return { left, right };
}

// --- a new note ----------------------------------------------------------------------------------------------------------

/** The folders the vault's notes are in, by path, the top ('') first. */
export function folders(notes: Entry[]): string[] {
  const all = new Set<string>(['']);
  for (const n of notes) {
    const parts = n.path.split('/').slice(0, -1);
    parts.forEach((_, i) => all.add(parts.slice(0, i + 1).join('/')));
  }
  const order = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  return [...all].sort((a, b) => order.compare(a, b));
}

/** The types the notes have, by their list's name (lib/knowledge `byType`), each with the spelling most of its notes use
 *  and the folder most of them are in: where a new note of that type goes (Personal files each type in a folder of its own). */
export function kinds(notes: Entry[]): { label: string; type: string; folder: string }[] {
  const most = (values: string[]) => {
    const counts = new Map<string, number>();
    for (const v of values) counts.set(v, (counts.get(v) ?? 0) + 1);
    return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]?.[0] ?? '';
  };
  return byType(notes).map(([label, list]) => ({
    label, type: most(list.map((n) => n.type!.trim())), folder: most(list.map((n) => n.path.split('/').slice(0, -1).join('/'))),
  }));
}

/** A title as a file's name: without the characters Obsidian refuses in one, nor a leading dot, nor spaces at its ends. */
export const fileTitle = (title: string): string => title.replace(/[*"\\/<>:|?#^[\]\u0000-\u001f]/g, ' ').replace(/\s+/g, ' ').trim().replace(/^\.+/, '');

/** A new folder's path as typed: each folder's name as a file's (`fileTitle`), so none is `..` or starts with a dot, and
 *  no empty one; `/` between them. '' for none. */
export const folderPath = (typed: string): string => typed.split('/').map(fileTitle).filter(Boolean).join('/');

/** What the new-note and rename forms (components/NoteForm.svelte) ask for. */
export type Submit = { vault: number; path: string; title: string; type: string | null };

/** Where a note of this title goes in this folder. */
export const pathFor = (folder: string, title: string): string => `${folder ? `${folder}/` : ''}${fileTitle(title)}.md`;

const yamlText = (s: string) => (/^[\wÀ-￿][\wÀ-￿ .,'()&+-]*$/u.test(s) && !/^(true|false|null|yes|no|on|off|~|[\d.+-]+)$/i.test(s) ? s : JSON.stringify(s));

/** A new note: its frontmatter (title, type, created and updated today, the vault's tag: none in a vault without one,
 *  as Meetings), then nothing yet. */
export function newNote(title: string, type: string | null, tag: string | null, today: string): string {
  return ['---', `title: ${yamlText(title.trim())}`, ...(type ? [`type: ${yamlText(type)}`] : []), `created: ${today}`, `updated: ${today}`,
    ...(tag ? [`tags: [${yamlText(tag)}]`] : []), '---', ''].join('\n');
}

// A frontmatter's `title:` and the lines its value goes on: indented ones (a block scalar, blank lines inside it too: only
// those another indented line follows) and a list's `- ` items at column 0. Every one of them: PyYAML takes a key's
// last, so a duplicate left as it was would keep the old heading. staff-engineer: a line scan, not a YAML parser (none
// in the web build); a frontmatter it can't follow is one the server couldn't read either.
const TITLE_LINES = /^title:[^\n]*?(\r?\n)(?:(?:[ \t]*\r?\n)*(?:[ \t]+\S|-[ \t]|-\r?$)[^\n]*\n)*/gm;

/** The file with its frontmatter's title set to `title` (each `title:` there, CRLF kept); null when it has none. */
export function retitled(file: string, title: string): string | null {
  const [front, rest] = frontOf(file);
  if (front.search(TITLE_LINES) < 0) return null;
  return front.replace(TITLE_LINES, (_, nl: string) => `title: ${yamlText(title.trim())}${nl}`) + rest;
}

// --- links ---------------------------------------------------------------------------------------------------------------

const key = (s: string) => s.trim().normalize('NFC').toLowerCase().replace(/\.md$/, '');

/** Which note a wikilink's target is, by Obsidian's rule (the server's Resolver): a name alone is the note of that name
 *  anywhere, when there's one; a target with a `/` is a path from the top, or the one note whose path ends so. */
export function resolver(paths: string[]): (target: string) => string | null {
  const byPath = new Map<string, string>();
  const byName = new Map<string, string[]>();
  for (const p of paths) {
    if (!p.endsWith('.md')) continue;
    const k = key(p);
    byPath.set(k, p);
    const name = k.split('/').pop()!;
    byName.set(name, [...(byName.get(name) ?? []), p]);
  }
  return (target) => {
    const k = key(target);
    if (!k.includes('/')) {
      const found = byName.get(k) ?? [];
      return found.length === 1 ? found[0] : null;
    }
    if (byPath.has(k)) return byPath.get(k)!;
    const tail = `/${k.replace(/^\/+/, '')}`;
    const ends = [...byPath].filter(([p]) => p.endsWith(tail)).map(([, p]) => p);
    return ends.length === 1 ? ends[0] : null;
  };
}

/** What a link to this note says: its name, or its path when another note has the name too. */
export function linkTarget(path: string, paths: string[]): string {
  const name = path.split('/').pop()!.replace(/\.md$/, '');
  return resolver(paths)(name) === path ? name : path.replace(/\.md$/, '');
}
