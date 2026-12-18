// A chat about a passage of a note (ADR 0046): you select text in the note editor, or in a note's reading view,
// and ask an agent about it in the panel beside the note (components/PassagePanel.svelte). This is what the page
// needs of it, kept apart so it can be tested: where a selection is in the note's whole file, where the anchor is in the
// editor's text, and the change a reply proposes as the passage's words, kept, taken out and put in.
//
// Ranges are UTF-16 code units, as a JavaScript string and CodeMirror count them, of the note's whole file (`body`,
// frontmatter included): what loam stores and slices by (loam/notes.py `slice16`).

/** The passage a chat is about, as loam/chat.py `anchor_json` gives it. The whole note: no range (`from` and
 *  `to` null), and `passage` the note's text while it's short enough to change whole, else null (edits need a selection). */
export type Anchor = {
  vault_id: number; path: string; from: number | null; to: number | null; passage: string | null; etag: string;
  /** Why no change can be applied to the note: a vault loam only reads, an append-only note, an index loam generates.
   *  The server's has its message; the page's own (before the chat is made) its code alone. */
  blocked: { code: string; message?: string } | null;
};
/** A change a reply's run proposed for the passage (loam/passage.py), and the anchor's version it was made for. */
export type Proposal = { text: string; etag: string; applied: boolean };

export const PASSAGE_MAX = 5_000; // characters of a passage (loam/chat.py PASSAGE_MAX)

/** CodeMirror reads `\r\n` and a lone `\r` as one line break, `\n`: the editor's text is the file's with them so. */
const asEditor = (text: string) => text.replace(/\r\n?/g, '\n');

/** The editor's selection [from, to) of its text `doc` as a range of the note's whole file `body`, `start` where `doc`
 *  begins in it (after the frontmatter, or 0 when the editor shows the raw file), with the file's own text of it; null
 *  when `doc` isn't that part of `body` (edits not saved yet) or the selection is empty. */
export function toBody(body: string, start: number, doc: string, from: number, to: number): { from: number; to: number; passage: string } | null {
  if (from >= to || asEditor(body.slice(start)) !== doc) return null;
  const at = (pos: number) => {
    let i = start;
    for (let j = 0; j < pos; j++) i += body[i] === '\r' && body[i + 1] === '\n' ? 2 : 1;
    return i;
  };
  const a = at(from), b = at(to);
  return { from: a, to: b, passage: body.slice(a, b) };
}

/** The anchor's range [from, to) of the whole file `body` in the editor's text, `start` where that text begins: null
 *  when the editor doesn't show `body` (edits not saved yet) or the range isn't all in what it shows (the frontmatter). */
export function toDoc(body: string, start: number, doc: string, from: number, to: number): { from: number; to: number } | null {
  if (from < start || to > body.length || from > to || asEditor(body.slice(start)) !== doc) return null;
  const at = (pos: number) => asEditor(body.slice(start, pos)).length;
  return { from: at(from), to: at(to) };
}

/** A proposed change as the card shows it: the words both have before and after it, and what's taken out and put in.
 *  By words and the spaces between them, so a sentence added at the end reads as one insertion. */
export function changeOf(before: string, after: string): { head: string; out: string; in: string; tail: string } {
  const words = (s: string) => s.match(/\s+|\S+/g) ?? [];
  const a = words(before), b = words(after);
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  let j = 0;
  while (j < a.length - i && j < b.length - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
  return { head: a.slice(0, i).join(''), out: a.slice(i, a.length - j).join(''), in: b.slice(i, b.length - j).join(''), tail: a.slice(a.length - j).join('') };
}

/** A long run of kept words cut to its last (`end`: its first) few, with an ellipsis for the rest. */
export function trimmed(text: string, end = false, keep = 8): string {
  const words = text.match(/\S+\s*/g) ?? [];
  if (words.length <= keep) return text;
  return end ? `${words.slice(0, keep).join('').trimEnd()} …` : `… ${words.slice(-keep).join('')}`;
}

/** Why a proposal's Apply to note is off, or null when it may be applied. */
export function applyBlocked(p: Proposal, anchor: Anchor): string | null {
  if (p.applied) return 'Applied to the note';
  if (anchor.blocked) return anchor.blocked.message ?? askOnly(anchor);
  if (p.etag !== anchor.etag) return 'Another change to this passage was applied since: ask again';
  return null;
}

/** Why no change can be applied to a note that opens without an editor, by loam/notes.py `unchangeable`'s
 *  code: a vault loam only reads, or an append-only note; null for any other (the server still says so of an index it
 *  generates). Its code alone: the words are the panel's (`askOnly`) until the chat's anchor brings the server's. */
export function blockedFor(readOnly: boolean, appendOnly: boolean): Anchor['blocked'] {
  return readOnly ? { code: 'read_only' } : appendOnly ? { code: 'append_only' } : null;
}

const ASK_ONLY: Record<string, string> = {
  read_only: 'loam only reads this vault', append_only: 'this note only takes additions at its end', generated: 'loam generates this index from its notes',
};

/** What the panel says of a chat about a note no change may be applied to: its agent is asked only. */
export const askOnly = (anchor: Anchor): string | null =>
  anchor.blocked && `Ask only: ${ASK_ONLY[anchor.blocked.code] ?? 'this note can’t take a change'}, so changes can’t be applied here.`;

// --- a selection in the reading view ------------------------------------------------------------------------------
// A note you can't edit here (a vault loam only reads, an append-only note) shows its rendered Markdown (lib/knowledge
// renderNote), each part saying where its Markdown is: a block and a formatted part `data-src="from,to"`, a run of plain
// text and code `data-text="from,to"`, in UTF-16 code units of the text it rendered (`\n` line endings). A selection's
// ends map through them: an end in plain text exactly, by its offset there, as long as the text before it is the
// Markdown's own (after an entity or an escape it isn't: then the end takes in the whole run); an end in a part whose
// text isn't its Markdown (a wikilink's label, a contact) takes in the whole part. A formatted part with only one end in
// it is taken in whole, so a passage never cuts `**bold**` or `[a link](…)` in two. Ends in two blocks map only when
// both do; within one block, an end that doesn't (a quote's or a list item's further lines, a table) falls back to the
// selected text, found exactly once in the block's Markdown, and only within a line of a block that's plain text: its Markdown,
// without each line's `>` and list marker, is its text but for spaces. Anywhere else the selected text could be found
// in a link's address, in an entity's spelling or in another part than the one selected (`AT&amp;T` and `AT&T` read
// alike), and the range would be the wrong one, with the passage's text all the same.

/** The reading view's DOM as the mapping reads it: the browser's, or a test's stand-in. */
export interface ReadEl {
  readonly tagName: string;
  readonly parentElement: ReadEl | null;
  readonly textContent: string | null;
  getAttribute(name: string): string | null;
  contains(other: never): boolean; // `never`: the DOM's takes a Node, a stand-in anything
}
export type ReadText = { readonly data: string; readonly parentElement: ReadEl | null };
/** An end of a selection: a text node and an offset in it, in UTF-16 code units. */
export type Spot = { node: ReadText; offset: number };

/** A part within a block: formatting, a link, a code span, a leaf's span. Any other element with a place is a block. */
const INLINE = new Set(['A', 'CODE', 'DEL', 'EM', 'SPAN', 'STRONG']);
/** The renderer's own blocks: the only ones a fallback reads (a note's raw HTML can wrap one in an element of its own). */
const BLOCKS = new Set(['P', 'LI', 'BLOCKQUOTE', 'UL', 'OL', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'PRE', 'TABLE']);
/** A line's container syntax: its quote marks and its list marker. */
const LEAD = /^[ \t]*(?:>[ \t]?)*(?:(?:[-+*]|\d{1,9}[.)])(?:[ \t]+|$))?/gm;
const spaced = (s: string) => s.replace(/\s+/g, ' ').trim();
export const ONE_BLOCK = 'Select within one paragraph, or ask about the whole note with nothing selected';
export const NOT_ONCE = 'Select a little more: the selected text is in its paragraph more than once';
export const NOT_FOUND = 'This selection can’t be found in the note’s text: select within one paragraph, or ask about the whole note';

/** The selection `start`–`end` in `root`, the text between them `selected`, as a range [from, to) of `src` (what
 *  renderNote rendered), or why it can't be. */
export function fromReading(src: string, root: ReadEl, start: Spot, end: Spot, selected: string): { from: number; to: number } | { error: string } {
  const placed = (el: ReadEl, name: string): [number, number] | null => {
    const m = /^(\d+),(\d+)$/.exec(el.getAttribute(name) ?? '');
    return m && +m[1] <= +m[2] && +m[2] <= src.length ? [+m[1], +m[2]] : null;
  };
  /** The parts an end is in, innermost first, up to its block. */
  const parts = (s: Spot) => {
    const out: ReadEl[] = [];
    for (let el = s.node.parentElement; el && el !== root && INLINE.has(el.tagName); el = el.parentElement) out.push(el);
    return out;
  };
  const blockOf = (s: Spot) => parts(s).at(-1)?.parentElement ?? s.node.parentElement;
  const map = (s: Spot, isEnd: boolean): number | null => {
    const leaf = s.node.parentElement;
    const text = leaf && placed(leaf, 'data-text'); // a leaf is one text node
    if (text) {
      const at = text[0] + s.offset;
      return at <= text[1] && src.slice(text[0], at) === s.node.data.slice(0, s.offset) ? at : text[isEnd ? 1 : 0];
    }
    for (const el of parts(s)) {
      const p = placed(el, 'data-src');
      if (p) return p[isEnd ? 1 : 0];
    }
    return null;
  };
  let from = map(start, false), to = map(end, true);
  if (from !== null && to !== null) {
    for (const el of parts(start)) if (!el.contains(end.node as never)) from = Math.min(from, placed(el, 'data-src')?.[0] ?? from);
    for (const el of parts(end)) if (!el.contains(start.node as never)) to = Math.max(to, placed(el, 'data-src')?.[1] ?? to);
    return from < to ? { from, to } : { error: NOT_FOUND };
  }
  if (blockOf(start) !== blockOf(end)) return { error: ONE_BLOCK };
  for (let el = blockOf(start); el && el !== root && BLOCKS.has(el.tagName); el = el.parentElement) { // the nearest block that has a place
    const span = placed(el, 'data-src');
    if (!span) continue;
    // Over a line break the Markdown has the next line's `>` or indent, but a lazy line hasn't: the text would be found there.
    if (selected.includes('\n')) return { error: NOT_FOUND };
    const within = src.slice(...span), at = selected ? within.indexOf(selected) : -1;
    if (at < 0 || spaced(within.replace(LEAD, '')) !== spaced(el.textContent ?? '')) return { error: NOT_FOUND }; // not plain text: refused
    if (within.indexOf(selected, at + 1) >= 0) return { error: NOT_ONCE };
    return { from: span[0] + at, to: span[0] + at + selected.length };
  }
  return { error: NOT_FOUND };
}

/** A DOM selection's ends in `root` as spots, and the text between them: its first and its last selected character in
 *  text, past an end a triple click or a drag leaves at an element's edge, in the next block, or in the blank between
 *  two blocks; of a selection that runs out of `root`, its part in it. Null when nothing in `root` is selected. */
export function ends(root: Element, range: Range): { start: Spot; end: Spot; selected: string } | null {
  if (range.collapsed || !range.intersectsNode(root)) return null;
  const texts: Text[] = []; // its text in root: a triple click on the last paragraph ends past it
  for (let walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), n = walk.nextNode(); n; n = walk.nextNode()) if (range.intersectsNode(n)) texts.push(n as Text);
  const part = (n: Text): [number, number] => [n === range.startContainer ? range.startOffset : 0, n === range.endContainer ? range.endOffset : n.data.length];
  const kept = texts.filter((n) => {
    const [a, b] = part(n);
    return a < b && (n.data.slice(a, b).trim() !== '' || n.parentElement?.hasAttribute('data-text'));
  });
  if (!kept.length) return null;
  const [first, last] = [kept[0], kept.at(-1)!];
  const selected = texts.slice(texts.indexOf(first), texts.indexOf(last) + 1)
    .map((n) => n.data.slice(n === first ? part(n)[0] : 0, n === last ? part(n)[1] : n.data.length)).join('');
  return { start: { node: first, offset: part(first)[0] }, end: { node: last, offset: part(last)[1] }, selected };
}

// --- a change in place (#87) -----------------------------------------------------------------------------------------
// Select text in the editor, Change…, and your chief of staff's proposal replaces it in one step, kept unless you undo it
// (components/Knowledge.svelte, NoteEditor.svelte). loam/passage.py `post_change` makes the request.

/** The presets of the Change… field: each is sent as the request's words. */
export const PRESETS = ['Fix spelling and grammar', 'Make shorter', 'Make clearer'] as const;

/** Why Change… is off for this note, or null when it's on: the note takes no change here, no chief of staff or one that
 *  can't read the vault (GET /vaults `chief_reads`: null with none), a #private note in a vault below `private` (its run
 *  couldn't read it: asked about only), or a change on its way already (one at a time). */
export function changeOff(o: { editable: boolean; generated: boolean; chief: boolean | null | undefined; privateNote: boolean; waiting: boolean }): string | null {
  if (!o.editable || o.generated) return 'This note takes no changes here';
  if (o.chief == null) return 'Pick a chief of staff in Settings → Agents: it makes the change';
  if (!o.chief) return 'Your chief of staff can’t read this vault: grant it on its Access tab';
  if (o.privateNote) return 'This note is #private and its vault isn’t: ask an agent about it instead';
  if (o.waiting) return 'A change to this note is on its way';
  return null;
}

/** Whether a change that arrived may go in: only in the editor it was asked from (`same`: the note and the editor it
 *  was asked in), where the passage is still exactly as it was asked about (`now`: its text where it is now, null when
 *  it's gone). Otherwise it's shown with Copy, and nothing is placed. */
export const placeable = (original: string, now: string | null, same: boolean) => same && now === original;

/** The words of `after` that a change put in, as ranges [from, to) of `after`, to highlight: a diff by words (LCS), each
 *  run of new words one range, the spaces around it left out. A change that only takes words out has none. */
export function changedWords(before: string, after: string): { from: number; to: number }[] {
  const words = (s: string) => s.match(/\s+|\S+/g) ?? [];
  const a = words(before), b = words(after), n = a.length, m = b.length;
  // staff-engineer: an n×m table. A passage is at most PASSAGE_MAX characters, so this is at most a few million cells;
  // past the cap it's one range from the first changed word to the last (changeOf), which is still true, only coarser.
  if (n * m > 4_000_000) {
    const c = changeOf(before, after), from = c.head.length + (c.in.length - c.in.trimStart().length);
    return c.in.trim() ? [{ from, to: from + c.in.trim().length }] : [];
  }
  const lcs = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const kept = new Array<boolean>(m).fill(false);
  for (let i = 0, j = 0; i < n && j < m;) {
    if (a[i] === b[j]) {
      kept[j] = true;
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) i++;
    else j++;
  }
  const out: { from: number; to: number }[] = [];
  let cur: { from: number; to: number } | null = null;
  for (let j = 0, at = 0; j < m; at += b[j++].length) {
    if (!/\S/.test(b[j])) continue; // spaces neither start nor end a range
    if (kept[j]) cur = null;
    else if (cur) cur.to = at + b[j].length;
    else out.push(cur = { from: at, to: at + b[j].length });
  }
  return out;
}
