// Settings → Skills (ADR 0022): what the skills API answers, the folders a folder upload leaves out itself, and
// a file's changes as one column, unified, on node-diff3's diffComm (a skill's texts run to 1 MB, too long for
// agents.ts lineDiff's table).

import { diffComm } from 'node-diff3';

export type Skill = {
  id: number; name: string; version: number; description: string; size: number; file_count: number; has_scripts: boolean;
  warnings: string[]; created_at: string; updated_at: string;
  used_by?: { id: number; name: string }[]; // the agents whose skills list it
};
export type SkillFile = { path: string; size: number; sha256: string };
export type SkillVersion = { version: number; description: string; size: number; file_count: number; has_scripts: boolean; created_at: string };
export type SkillDetail = Skill & { files: SkillFile[]; versions: SkillVersion[] };
export type FileText = SkillFile & { binary: boolean; text: string | null };
/** A file's change: `before` and `after` are there for text up to 1 MB, never for binary or a file with a secret in it. */
export type Change = { path: string; status: 'added' | 'changed' | 'removed'; size: number; binary: boolean; before?: string; after?: string };
export type Preview = {
  name: string | null; status: 'new' | 'changed' | 'unchanged' | 'refused'; base_version: number; version: number | null;
  description: string | null; size: number; file_count: number; has_scripts: boolean; ignored: string[]; refused: string[];
  warnings: string[]; diff: Change[];
};

// loam/skills.py IGNORED_DIRS, _ignored and MAX_FILES: the server takes at most 5,000 files, so a folder's .venv
// can't be sent. Both sides are tested against tests/skills_ignored_vectors.json.
const IGNORED_DIRS = ['.git', '.venv', 'venv', '__pycache__'];
const MAX_FILES = 5000;

/** The ignored folder (with its '/') or file this path is in, as the server says it; null if it isn't ignored. */
export function ignored(path: string): string | null {
  const parts = path.split('/');
  const at = parts.findIndex((p, i) => i < parts.length - 1 && IGNORED_DIRS.includes(p));
  if (at >= 0) return `${parts.slice(0, at + 1).join('/')}/`;
  const name = parts.at(-1)!;
  return name === '.DS_Store' || name.startsWith('._') || name.endsWith('.pyc') ? path : null;
}

/** A file's bytes as they are now, so Save sends what the preview showed, not what's on disk by then (a browser
 *  reads a picked file only when it's sent, and some refuse one that changed). */
export const copied = async (f: File) => new File([await f.arrayBuffer()], f.name);

/** A picked folder's upload: its files, copied, with their paths in it, the ignored ones left out, and what was left
 *  out (without the folder's own name, as the server lists it). More files than the server takes is an Error, in the
 *  server's words. */
export async function folderForm(files: File[]): Promise<{ form: FormData; left: string[] }> {
  const kept: [string, File][] = [];
  const left = new Set<string>();
  for (const f of files) {
    const path = f.webkitRelativePath || f.name;
    const hidden = ignored(path);
    if (hidden) left.add(hidden.replace(/^[^/]*\//, ''));
    else kept.push([path, f]);
  }
  if (kept.length > MAX_FILES) throw new Error(`more than ${MAX_FILES} files (after leaving out ${IGNORED_DIRS.join(', ')}): too many for a skill`);
  const form = new FormData();
  for (const [, f] of kept) form.append('file', await copied(f));
  form.append('paths', JSON.stringify(kept.map(([path]) => path)));
  return { form, left: [...left] };
}

/** SKILL.md's frontmatter and the Markdown after it, so the page renders only the instructions. */
export function frontmatter(md: string): { front: string; body: string } {
  const text = md.replace(/^\uFEFF/, '');
  const m = text.match(/^---[ \t]*\r?\n([\s\S]*?)^(?:---|\.\.\.)[ \t]*(?:\r?\n|$)/m);
  return m?.index === 0 ? { front: m[1].replace(/\r?\n$/, ''), body: text.slice(m[0].length) } : { front: '', body: md };
}

/** Text in parts, each control and format character (but tab and newline) and each other that renders as nothing
 *  (Default_Ignorable_Code_Point) an escape, `\u{e0041}`, as the server's printable() shows them: zero-width, tag
 *  characters and runs of variation selectors can carry instructions a model reads and you don't see. A `\r` that ends
 *  a line (before `\n`, or a diff line's last) isn't one: the page says CRLF once (`endings`). Both sides are tested
 *  against tests/skills_escape_vectors.json. */
export function visible(text: string): { text: string; escape: boolean }[] {
  const parts: { text: string; escape: boolean }[] = [];
  let at = 0;
  for (const m of text.matchAll(/\r(?!\n|$)|[^\P{Cc}\t\n\r]|[\p{Cf}\p{DI}]/gu)) {
    if (m.index > at) parts.push({ text: text.slice(at, m.index), escape: false });
    parts.push({ text: `\\u{${m[0].codePointAt(0)!.toString(16)}}`, escape: true });
    at = m.index + m[0].length;
  }
  if (at < text.length) parts.push({ text: text.slice(at), escape: false });
  return parts;
}

/** A text's line endings: LF, CRLF, mixed, or null when it has no line break. */
export function endings(text: string | undefined): 'LF' | 'CRLF' | 'mixed' | null {
  const all = text?.match(/\n/g)?.length ?? 0;
  const crlf = text?.match(/\r\n/g)?.length ?? 0;
  return !all ? null : !crlf ? 'LF' : crlf === all ? 'CRLF' : 'mixed';
}

/** Where a link in a skill's Markdown leads: undefined for a URL with a scheme (left as it is), else the path of the
 *  skill's file it names, from the file `from`, or null when it names none (made inert: it would leave the app). */
export function skillLink(from: string, href: string, paths: string[]): string | null | undefined {
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return undefined;
  const target = href.replace(/[?#].*$/, '');
  if (!target || target.startsWith('/')) return null;
  const parts = from.split('/').slice(0, -1);
  let named: string;
  try {
    named = decodeURIComponent(target);
  } catch {
    return null;
  }
  for (const part of named.split('/')) {
    if (part === '..') parts.pop();
    else if (part !== '.' && part !== '') parts.push(part);
  }
  const path = parts.join('/');
  return paths.includes(path) ? path : null;
}

export type Line = { op: ' ' | '-' | '+'; text: string } | { op: '…'; skipped: number };
/** A file's diff: its lines; the stretch too long to compare line by line, if any (its first line, and its last in
 *  the old text and in the new); and how its line endings changed (`LF → CRLF`), if they did. */
export type Stretch = { from: number; old: number; new: number; fromNew?: number }; // fromNew: where it starts in the new text, when not at `from`
export type Unified = { lines: Line[]; capped: Stretch[]; endings: string | null };
// node-diff3's diffComm (3.2.1) can scan its candidates, up to the shorter text's length, for each pair of matching
// lines: its time grows with pairs × lines. Measured: 1,000 blank lines a side (10⁹) 0.3 s, 30,000 unique lines
// (9 × 10⁸) 0.5 s, 31,000 lines with 1,000 blank (3 × 10¹⁰) 9 s. Past WORK a stretch isn't compared by diffComm. A
// run of more than RUN changed lines in a compare by position is shown as it is, removed then added, and said to be.
// Before either, a stretch is anchored on the lines that occur once in each text, in the order both have them (a
// patience pass): an inserted line in a file of 40,000 unique lines is marked, and only the gaps between anchors
// are compared, each by the same rules but not anchored again, and all of them within one WORK for the whole file.
// Above SLOW_ROWS rows, Show all says it may take a while (135,000 rows: 3 s).
const WORK = 1_000_000_000;
const RUN = 100;
export const SLOW_ROWS = 50_000;
const SHOWN = 5; // capped stretches the note names; the rest it counts

/** Show all's label: how many rows, and that drawing them may take a while when there are many. */
export const showAllLabel = (rows: number) => `Show all ${rows.toLocaleString('en-US')} rows${rows > SLOW_ROWS ? ' (this may take a while)' : ''}`;

/** How many pairs of equal lines two texts have: for each line, its count in one times its count in the other. */
function pairs(x: string[], y: string[]): number {
  const count = new Map<string, number>();
  for (const l of x) count.set(l, (count.get(l) ?? 0) + 1);
  let n = 0;
  for (const l of y) n += count.get(l) ?? 0;
  return n;
}

/** The note for the stretches shown as all removed, then all added: which lines, and that a change among them isn't
 *  marked. */
export function cappedNote(capped: Stretch[]): string {
  const span = (s: Stretch) => `${s.from}–${s.old}${s.new === s.old && (s.fromNew ?? s.from) === s.from ? '' : ` (${s.fromNew ?? s.from}–${s.new} in the new version)`}`;
  const named = capped.slice(0, SHOWN).map(span).join(', ') + (capped.length > SHOWN ? ` and ${capped.length - SHOWN} more stretches` : '');
  return `Too long to compare line by line: ${capped.length === 1 ? 'lines' : 'the lines'} ${named}`
    + ` ${capped.length === 1 ? 'are' : 'are each'} shown as all removed, then all added. A change among them isn’t marked;`
    + ' read them, or compare the file elsewhere.';
}

const lines = (text: string | undefined, crlf: boolean) => {
  const all = text ? text.replace(/\n$/, '').split('\n') : [];
  return crlf ? all.map((l) => l.replace(/\r$/, '')) : all;
};

/** Where the lines that occur once in each text are in both, in the order both have them (the longest such run):
 *  [i, j] pairs, i into x and j into y, both increasing. */
function anchors(x: string[], y: string[]): [number, number][] {
  const seen = new Map<string, [number, number, number]>(); // line → [count in x, its index in x, count in y]
  x.forEach((l, i) => { const e = seen.get(l); seen.set(l, e ? [e[0] + 1, e[1], 0] : [1, i, 0]); });
  const inY = new Map<string, number>();
  y.forEach((l, j) => { const e = seen.get(l); if (e) { e[2]++; inY.set(l, j); } });
  const both = [...seen].filter(([, [nx, , ny]]) => nx === 1 && ny === 1).map(([l, [, i]]) => [i, inY.get(l)!] as [number, number]);
  both.sort((p, q) => p[0] - q[0]);
  // the longest run increasing in j (patience sorting): tails[k] is the pair ending the best run of length k + 1
  const tails: number[] = [];
  const back: number[] = new Array(both.length);
  both.forEach(([, j], k) => {
    let lo = 0, hi = tails.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (both[tails[mid]][1] < j) lo = mid + 1; else hi = mid; }
    back[k] = lo ? tails[lo - 1] : -1;
    tails[lo] = k;
  });
  const out: [number, number][] = [];
  for (let k = tails.length ? tails[tails.length - 1] : -1; k >= 0; k = back[k]) out.push(both[k]);
  return out.reverse();
}

type Part = { common?: string[]; buffer1?: string[]; buffer2?: string[] };

/** A stretch's parts, as diffComm's, within one WORK `budget` for the whole file: by diffComm while the budget
 *  covers it; else, at the top level only (`anchor`), between the lines both texts have once, each gap by these same
 *  rules but never anchored again (so no recursion past one level, and each line is in one gap); else, with as many
 *  lines on both sides, each line against the one in its place (a run of more than RUN changes `capped`); else all
 *  removed, then all added (`capped`). `at`: its first line in each text, from 1. Linear beyond diffComm's share. */
function parts(x: string[], y: string[], at: { old: number; new: number }, capped: Stretch[], budget: { left: number }, anchor = true): Part[] {
  const cost = pairs(x, y) * Math.min(x.length, y.length);
  if (cost <= budget.left) {
    budget.left -= cost;
    return diffComm(x, y);
  }
  const found = anchor ? anchors(x, y) : [];
  if (found.length) {
    const out: Part[] = [];
    let [pi, pj] = [0, 0];
    for (const [i, j] of [...found, [x.length, y.length] as [number, number]]) {
      if (i > pi || j > pj) {
        for (const part of parts(x.slice(pi, i), y.slice(pj, j), { old: at.old + pi, new: at.new + pj }, capped, budget, false)) out.push(part);
      }
      if (i < x.length) out.push({ common: [x[i]] });
      [pi, pj] = [i + 1, j + 1];
    }
    return out;
  }
  const stretch = (i: number, j: number, ni: number, nj: number) => capped.push({ from: at.old + i, old: at.old + ni - 1, new: at.new + nj - 1,
    ...(at.new + j === at.old + i ? {} : { fromNew: at.new + j }) });
  if (x.length !== y.length) {
    stretch(0, 0, x.length, y.length);
    return [{ buffer1: x, buffer2: y }];
  }
  const out: Part[] = []; // as many lines: each against the one in its place, a run of changed ones − then +
  for (let i = 0; i < x.length;) {
    let j = i;
    while (j < x.length && x[j] !== y[j]) j++;
    if (j === i) out.push({ common: [x[i++]] });
    else {
      if (j - i > RUN) stretch(i, i, j, j); // lines shifted, likely
      out.push({ buffer1: x.slice(i, j), buffer2: y.slice(i, j) });
      i = j;
    }
  }
  return out;
}

/** A file's change as a unified diff: `context` unchanged lines around each change, a `…` with how many where more
 *  are left out. The lines both texts start and end with are set aside first; what's between them is compared by
 *  `parts`. When the line endings changed, lines are compared without their `\r`, and `endings` says how. No lines
 *  when none changed (only the last newline, or the endings). */
export function unified(before: string | undefined, after: string | undefined, context = 3): Unified {
  const [was, now] = [endings(before), endings(after)];
  const changedEndings = !!was && !!now && was !== now;
  const a = lines(before, changedEndings);
  const b = lines(after, changedEndings);
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const x = a.slice(start, a.length - end);
  const y = b.slice(start, b.length - end);
  const all: { op: ' ' | '-' | '+'; text: string }[] = [];
  const push = (op: ' ' | '-' | '+', texts: string[]) => {
    for (const text of texts) all.push({ op, text }); // not push(...texts): a long file overflows the stack
  };
  push(' ', a.slice(0, start));
  const capped: Stretch[] = [];
  for (const part of parts(x, y, { old: start + 1, new: start + 1 }, capped, { left: WORK })) {
    if (part.common) push(' ', part.common);
    else {
      push('-', part.buffer1 ?? []);
      push('+', part.buffer2 ?? []);
    }
  }
  push(' ', a.slice(a.length - end));
  const result = { capped, endings: changedEndings ? `${was} → ${now}` : null };
  const changed = all.flatMap((l, k) => (l.op === ' ' ? [] : [k]));
  if (!changed.length) return { lines: [], ...result };
  const out: Line[] = [];
  let c = 0; // the first changed line not yet behind k
  all.forEach((l, k) => {
    while (changed[c] < k - context) c++;
    const last = out.at(-1);
    if (l.op !== ' ' || (changed[c] !== undefined && changed[c] <= k + context)) out.push(l);
    else if (last?.op === '…') last.skipped++;
    else out.push({ op: '…', skipped: 1 });
  });
  return { lines: out, ...result };
}

/** What a diff drawn to its first `shown` rows leaves out: "… 13,999 more rows not shown: 5,990 removed, 6,001
 *  added", or null when it leaves out none. */
export function hiddenNote(lines: Line[], shown: number): string | null {
  if (lines.length <= shown) return null;
  let [removed, added] = [0, 0];
  for (let k = shown; k < lines.length; k++) {
    if (lines[k].op === '-') removed++;
    else if (lines[k].op === '+') added++;
  }
  const n = (v: number) => v.toLocaleString('en-US');
  const kinds = [removed && `${n(removed)} removed`, added && `${n(added)} added`].filter(Boolean).join(', ');
  return `… ${n(lines.length - shown)} more ${lines.length - shown === 1 ? 'row' : 'rows'} not shown${kinds ? `: ${kinds}` : ''}`;
}

/** "3 added, 1 changed": a diff's counts in words. */
export function changeCounts(diff: Change[]): string {
  return (['added', 'changed', 'removed'] as const).map((s) => [diff.filter((c) => c.status === s).length, s] as const)
    .filter(([n]) => n).map(([n, s]) => `${n} ${s}`).join(', ') || 'no files changed';
}

export const firstLine = (text: string) => text.split('\n', 1)[0];
