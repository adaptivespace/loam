// A chat about a passage of a note (ADR 0046): you select text in the note editor, or in a note's reading view,
// and ask an agent about it in the panel beside the note (components/PassagePanel.svelte), which only answers, or
// change it in place (#87). This is what the page needs of it, kept apart so it can be tested: where a selection is in
// the note's whole file, where the anchor is in the editor's text, and the words a change put in.
//
// Ranges are UTF-16 code units, as a JavaScript string and CodeMirror count them, of the note's whole file (`body`,
// frontmatter included): what loam stores and slices by (loam/notes.py `slice16`).

/** The passage a chat is about, as loam/chat.py `anchor_json` gives it. The whole note: no range (`from` and
 *  `to` null), and `passage` the note's text while it's within PASSAGE_MAX, else null. */
export type Anchor = { vault_id: number; path: string; from: number | null; to: number | null; passage: string | null; etag: string };
/** A change a reply's run proposed for the passage (loam/passage.py), and the anchor's version it was made for: a
 *  change in place's, or an old card's from when the panel made them (#87). */
export type Proposal = { text: string; etag: string; applied: boolean };

export const PASSAGE_MAX = 5_000; // characters of a passage (loam/chat.py PASSAGE_MAX)

/** CodeMirror reads `\r\n` and a lone `\r` as one line break, `\n`: the editor's text is the file's with them so. */
const asEditor = (text: string) => text.replace(/\r\n?/g, '\n');

/** The editor's selection [from, to) of its text `doc` as a range of the note's whole file `body`, `doc` being
 *  `body`'s [start, end) (after the frontmatter, before the closing sections: lib/noteedit `partsOf`; or all of it when
 *  the editor shows the raw file), with the file's own text of it; null when `doc` isn't that part of `body` (edits not
 *  saved yet) or the selection is empty. */
export function toBody(body: string, start: number, doc: string, from: number, to: number, end = body.length): { from: number; to: number; passage: string } | null {
  if (from >= to || asEditor(body.slice(start, end)) !== doc) return null;
  const at = (pos: number) => {
    let i = start;
    for (let j = 0; j < pos; j++) i += body[i] === '\r' && body[i + 1] === '\n' ? 2 : 1;
    return i;
  };
  const a = at(from), b = at(to);
  return { from: a, to: b, passage: body.slice(a, b) };
}

/** Whether the editor's selection [from, to) of its text `doc` is over PASSAGE_MAX as loam counts a passage: in code
 *  points of the note's own text of it (`\r\n` two of them), when the editor shows `body` as it's saved; else (edits not
 *  saved yet) of the editor's text, which Change… saves first. */
export function overMax(body: string, start: number, doc: string, from: number, to: number, end = body.length): boolean {
  return [...(toBody(body, start, doc, from, to, end)?.passage ?? doc.slice(from, to))].length > PASSAGE_MAX;
}

/** The anchor's range [from, to) of the whole file `body` in the editor's text `doc`, which shows `body`'s [start, end):
 *  null when `doc` isn't `body`'s text up to the range's end (edits not saved yet above or in it: where it is can't be
 *  known), or the range isn't all in what the editor shows (the frontmatter, the closing sections). */
export function toDoc(body: string, start: number, doc: string, from: number, to: number, end = body.length): { from: number; to: number } | null {
  if (from < start || to > end || from > to || !doc.startsWith(asEditor(body.slice(start, to)))) return null;
  const at = (pos: number) => asEditor(body.slice(start, pos)).length;
  return { from: at(from), to: at(to) };
}

// --- a selection in the reading view ------------------------------------------------------------------------------
// A note you can't edit here (a vault loam only reads, an append-only note), asked about only, shows its rendered Markdown (lib/knowledge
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
 *  couldn't read it: asked about only), a selection over PASSAGE_MAX (`long`: the whole note too, selected all), or a
 *  change on its way already (one at a time). */
export function changeOff(o: { editable: boolean; generated: boolean; chief: boolean | null | undefined; privateNote: boolean; long: boolean; waiting: boolean }): string | null {
  if (!o.editable || o.generated) return 'This note takes no changes here';
  if (o.chief == null) return 'Pick a chief of staff in Settings → Agents: it makes the change';
  if (!o.chief) return 'Your chief of staff can’t read this vault: grant it on its Access tab';
  if (o.privateNote) return 'This note is #private and its vault isn’t: ask an agent about it instead';
  if (o.long) return `The selection is over ${PASSAGE_MAX.toLocaleString('en-GB')} characters: select less to change it, or ask an agent about it`;
  if (o.waiting) return 'A change to this note is on its way';
  return null;
}

/** Whether a change that arrived may go in: only in the editor it was asked from (`same`: the note and the editor it
 *  was asked in), where the passage is still exactly as it was asked about (`now`: its text where it is now, null when
 *  it's gone). Otherwise it's shown with Copy, and nothing is placed. */
export const placeable = (original: string, now: string | null, same: boolean) => same && now === original;
