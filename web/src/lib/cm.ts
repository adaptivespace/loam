// The note editor's CodeMirror 6 (ADR 0019): live preview over the text, with atomic-editor's extensions. The
// Markdown text is the document and the rendering is the view's alone, so a save is exactly what you typed: Obsidian's
// syntax the preview doesn't know (callouts, %%comments%%, ^block-ids, Dataview) stays as its text. Raw mode (⌘E) is the
// same text, every character shown. Here: the extensions, the image embeds (`![[x.png]]` shown under their line), the
// alternate checkboxes (`- [>] `, lib/tasks), a pasted or dropped image uploaded and embedded, `[[<vault>:` completing a
// link into another vault as Obsidian's URI (lib/across), and the commands the keys and the phone's toolbar run.

import { atomicEditorTheme, atomicMarkdownSyntax, imageBlocks, inlinePreview, tables, wikiLinks, type WikiLinkSuggestion } from '@atomic-editor/editor';
import '@atomic-editor/editor/styles.css';
import { startCompletion } from '@codemirror/autocomplete';
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { markdown, markdownLanguage } from '@codemirror/lang-markdown';
import { syntaxTree } from '@codemirror/language';
import { EditorSelection, Prec, RangeSetBuilder, StateField, type EditorState, type Extension } from '@codemirror/state';
import { Decoration, EditorView, WidgetType, keymap, type DecorationSet } from '@codemirror/view';
import type { MarkdownConfig } from '@lezer/markdown';
import { across } from './across';
import { ACROSS } from './knowledge';
import { loamPage } from './loamlinks';
import { TASK, taskElement } from './tasks';

export type Hooks = {
  /** What `[[` offers for what's typed after it (a name, `name#heading`): notes, their headings, files. */
  suggest: (query: string) => Promise<WikiLinkSuggestion[]>;
  /** Whether a wikilink's target is a note. */
  resolves: (target: string) => boolean;
  /** A wikilink clicked: its target. */
  open: (target: string) => void;
  /** A Markdown link clicked that the page opens itself (a link into another vault): whether it did. */
  link?: (url: string) => boolean;
  /** An image embed's address, or null (not an image, or outside the vault). */
  picture: (target: string) => string | null;
  /** An image pasted or dropped: uploaded, its embed's target, or null when it couldn't be. */
  paste: (file: File) => Promise<string | null>;
  change: (text: string) => void;
  save: () => void;
  raw: () => void;
};

// --- commands: the keys' and the phone toolbar's -------------------------------------------------------------------------

type Command = (view: EditorView) => boolean;

/** `**` around the selection, or out of it when it has them already. */
export const bold: Command = (view) => {
  view.dispatch(view.state.changeByRange((r) => {
    const text = view.state.sliceDoc(r.from, r.to);
    const on = /^\*\*[\s\S]*\*\*$/.test(text) && text.length >= 4;
    const insert = on ? text.slice(2, -2) : `**${text}**`;
    return { changes: { from: r.from, to: r.to, insert }, range: r.empty ? EditorSelection.cursor(r.from + 2) : EditorSelection.range(r.from, r.from + insert.length) };
  }));
  view.focus();
  return true;
};

/** A Markdown link around the selection, the cursor where its address goes. */
export const link: Command = (view) => {
  view.dispatch(view.state.changeByRange((r) => {
    const text = view.state.sliceDoc(r.from, r.to);
    return { changes: { from: r.from, to: r.to, insert: `[${text}]()` }, range: EditorSelection.cursor(r.from + text.length + 3) };
  }));
  view.focus();
  return true;
};

/** `[[`, completion open; around the selection, a link to the note it names. */
export const wikilink: Command = (view) => {
  const r = view.state.selection.main;
  const text = view.state.sliceDoc(r.from, r.to);
  view.dispatch({ changes: { from: r.from, to: r.to, insert: text ? `[[${text}]]` : '[[' }, selection: { anchor: r.from + 2 + text.length } });
  view.focus();
  if (!text) startCompletion(view);
  return true;
};

function eachLine(view: EditorView, fn: (text: string) => string) {
  const lines = new Set<number>();
  for (const r of view.state.selection.ranges) {
    for (let n = view.state.doc.lineAt(r.from).number; n <= view.state.doc.lineAt(r.to).number; n++) lines.add(n);
  }
  view.dispatch({ changes: [...lines].map((n) => {
    const line = view.state.doc.line(n);
    return { from: line.from, to: line.to, insert: fn(line.text) };
  }) });
  view.focus();
}

/** A to-do on each line: `- [ ] `; a list item becomes one; one already a to-do stops being one. */
export const checkbox: Command = (view) => {
  eachLine(view, (t) => {
    if (/^\s*[-*+] \[[ xX]\] /.test(t)) return t.replace(/^(\s*)[-*+] \[[ xX]\] /, '$1');
    if (/^\s*[-*+] /.test(t)) return t.replace(/^(\s*)[-*+] /, '$1- [ ] ');
    return t.replace(/^(\s*)/, '$1- [ ] ');
  });
  return true;
};

/** The line a heading, a smaller one, then text again: none → ## → ### → none. */
export const heading: Command = (view) => {
  eachLine(view, (t) => {
    const m = t.match(/^(#{1,6}) /);
    const body = m ? t.slice(m[0].length) : t;
    return !m ? `## ${body}` : m[1].length === 2 ? `### ${body}` : body;
  });
  return true;
};

// --- Obsidian's syntax in the parse -----------------------------------------------------------------------------------------

const WIKILINK = /^!?\[\[[^[\]|#^\n]+(?:[#^][^[\]|\n]*)?(?:\|[^[\]\n]*)?\]\]/;
const CALLOUT = /^\[![\w-]+\][+-]?/;

/** `[[…]]`, `![[…]]`, a callout's `[!note]` and an alternate checkbox's `[>]` are nodes of their own: Markdown would read
 *  each as a link in brackets, which the preview shows as one, with an external link's icon. atomic-editor's wikiLinks
 *  draws the wikilinks; the boxes are drawn below. */
const obsidian: MarkdownConfig = {
  defineNodes: [{ name: 'WikiLink' }, { name: 'CalloutMark' }, { name: 'AltTaskMark' }],
  parseInline: [{
    name: 'WikiLink',
    before: 'Link',
    parse(cx, next, pos) {
      if (next !== 91 && next !== 33) return -1; // [ or !
      const m = cx.slice(pos, Math.min(cx.end, pos + 1000)).match(WIKILINK);
      return m ? cx.addElement(cx.elt('WikiLink', pos, pos + m[0].length)) : -1;
    },
  }, {
    name: 'CalloutMark',
    before: 'Link',
    parse(cx, next, pos) {
      if (next !== 91 || pos !== cx.offset) return -1; // only where a blockquote's first line starts
      const m = cx.slice(pos, Math.min(cx.end, pos + 100)).match(CALLOUT);
      return m ? cx.addElement(cx.elt('CalloutMark', pos, pos + m[0].length)) : -1;
    },
  }, {
    name: 'AltTaskMark',
    before: 'Link',
    // Where a paragraph's text starts: a list item's box, as the reading view reads it (lib/tasks TASK). GFM's own `[ ]`
    // and `[x]` with text after them are TaskMarkers before this runs, so it sees only the others, and an empty one.
    // staff-engineer: a paragraph that starts with a shortcut reference link (`[1] …`, with `[1]: url`) isn't a link here.
    parse(cx, next, pos) {
      if (next !== 91 || pos !== cx.offset) return -1;
      return TASK.test(cx.slice(pos, Math.min(cx.end, pos + 4))) ? cx.addElement(cx.elt('AltTaskMark', pos, pos + 3)) : -1;
    },
  }],
};

// --- alternate checkboxes ------------------------------------------------------------------------------------------------------

class TaskBox extends WidgetType {
  constructor(readonly mark: string) {
    super();
  }
  eq(other: TaskBox) {
    return other.mark === this.mark;
  }
  toDOM() {
    return taskElement(this.mark);
  }
  ignoreEvent() {
    return false; // a click puts the cursor there, which shows the text to change
  }
}

/** Each list item's AltTaskMark drawn as its box: in a bulleted list in place of `- [>] `, above atomic-editor's bullet;
 *  in a numbered one in place of `[>] `, after the number. Its line is marked with its character (tasks.css: cancelled
 *  struck through). While the cursor is on that text, the text, to change the character. From the parse, so code and
 *  anything else that isn't a list item's text stays as it is. */
function taskBoxes(state: EditorState): DecorationSet {
  const b = new RangeSetBuilder<Decoration>();
  syntaxTree(state).iterate({
    enter(node) {
      if (node.name !== 'AltTaskMark') return;
      const item = node.node.parent?.name === 'Paragraph' ? node.node.parent.parent : null;
      const mark = item?.name === 'ListItem' ? item.getChild('ListMark') : null;
      if (!item || !mark) return;
      const space = /[ \t]/.test(state.sliceDoc(node.to, node.to + 1)) ? 1 : 0;
      const from = item.parent?.name === 'BulletList' ? mark.from : node.from, to = node.to + space;
      const c = state.sliceDoc(node.from + 1, node.from + 2);
      b.add(state.doc.lineAt(node.from).from, state.doc.lineAt(node.from).from, Decoration.line({ attributes: { class: 'cm-task-line', 'data-task': c } }));
      if (!state.selection.ranges.some((r) => r.from <= to && r.to >= from)) b.add(from, to, Decoration.replace({ widget: new TaskBox(c) }));
    },
  });
  return b.finish();
}

// Above atomic-editor's preview, whose bullet would otherwise be drawn in front of the box. Again when the parse moves on.
const tasks = Prec.high(StateField.define<DecorationSet>({
  create: taskBoxes,
  update: (deco, tr) => (tr.docChanged || tr.selection || syntaxTree(tr.state) !== syntaxTree(tr.startState) ? taskBoxes(tr.state) : deco),
  provide: (f) => EditorView.decorations.from(f),
}));

// --- image embeds ------------------------------------------------------------------------------------------------------------

const EMBED = /!\[\[([^[\]|#^\n]+)(?:\|[^[\]\n]*)?\]\]/g;

class Picture extends WidgetType {
  constructor(readonly src: string, readonly alt: string) {
    super();
  }
  eq(other: Picture) {
    return other.src === this.src && other.alt === this.alt;
  }
  toDOM() {
    const box = document.createElement('span');
    box.className = 'cm-loam-embed';
    const img = document.createElement('img');
    img.src = this.src;
    img.alt = this.alt;
    img.loading = 'lazy';
    box.append(img);
    return box;
  }
  ignoreEvent() {
    return false;
  }
}

/** Each image embed shown as its image, but on a line you're editing: there, its text. Its end included: atomic-editor
 *  draws a link's name in a widget there, which the image takes the place of. */
function pictures(state: EditorState, picture: Hooks['picture']): DecorationSet {
  const b = new RangeSetBuilder<Decoration>();
  const editing = new Set(state.selection.ranges.flatMap((r) => [state.doc.lineAt(r.from).number, state.doc.lineAt(r.to).number]));
  for (let n = 1; n <= state.doc.lines; n++) {
    const line = state.doc.line(n);
    if (editing.has(n) || !line.text.includes('![[')) continue;
    for (const m of line.text.matchAll(EMBED)) {
      const src = picture(m[1].trim());
      if (src) b.add(line.from + m.index, line.from + m.index + m[0].length, Decoration.replace({ widget: new Picture(src, m[1].trim()), inclusiveEnd: true }));
    }
  }
  return b.finish();
}

const embeds = (picture: Hooks['picture']) => Prec.high(StateField.define<DecorationSet>({
  create: (state) => pictures(state, picture),
  update: (deco, tr) => (tr.docChanged || tr.selection ? pictures(tr.state, picture) : deco),
  provide: (f) => EditorView.decorations.from(f),
}));

// --- the whole -----------------------------------------------------------------------------------------------------------------

function images(view: EditorView, files: FileList | undefined | null, at: number | null, paste: Hooks['paste']): boolean {
  const list = [...(files ?? [])].filter((f) => f.type.startsWith('image/'));
  if (!list.length) return false;
  for (const f of list) {
    void paste(f).then((target) => {
      if (!target || !view.dom.isConnected) return; // the editor closed meanwhile: the image is in the vault, unembedded
      const insert = `![[${target}]]`;
      if (at === null) view.dispatch(view.state.replaceSelection(insert));
      else view.dispatch({ changes: { from: Math.min(at, view.state.doc.length), insert } });
    });
  }
  return true;
}

/** The page's nonce for <style> elements (loam/app.py), which CodeMirror puts its themes in: loam's CSP allows no
 *  other. None under Vite's dev server, which sends no CSP. */
const nonce = () => document.querySelector<HTMLMetaElement>('meta[name="csp-nonce"]')?.content ?? '';

/** A Markdown link clicked: the page's own (a link into another vault), a page of loam here (lib/loamlinks), else a
 *  web address in a tab of its own; any other scheme, nothing. The editor passes no click, so a Ctrl- or Cmd-click on
 *  a page of loam opens it here too. */
const opener = (hooks: Hooks) => (url: string) => {
  if (hooks.link?.(url)) return;
  const page = loamPage(url);
  if (page) location.hash = page;
  else if (/^https?:\/\//i.test(url)) window.open(url, '_blank', 'noopener,noreferrer');
};

/** The editor's extensions: live preview, or raw (every character shown, in a monospace face). */
export function extensions(hooks: Hooks, raw: boolean): Extension[] {
  return [
    EditorView.cspNonce.of(nonce()),
    history(),
    keymap.of([
      // Stopped here: ⌘K is the app's search everywhere else (lib/keys), and the page acts on ⌘S and ⌘E outside the editor.
      { key: 'Mod-s', run: () => (hooks.save(), true), preventDefault: true, stopPropagation: true },
      { key: 'Mod-e', run: () => (hooks.raw(), true), preventDefault: true, stopPropagation: true },
      { key: 'Mod-k', run: link, preventDefault: true, stopPropagation: true },
      { key: 'Mod-b', run: bold, preventDefault: true, stopPropagation: true },
      indentWithTab,
      ...defaultKeymap,
      ...historyKeymap,
    ]),
    markdown({ base: markdownLanguage, extensions: [obsidian] }),
    EditorView.lineWrapping,
    EditorView.contentAttributes.of({ 'aria-label': raw ? 'The note’s Markdown' : 'The note', spellcheck: 'true', autocapitalize: 'sentences' }),
    wikiLinks({
      suggest: hooks.suggest,
      resolve: async (target) => ({ target, label: target, status: hooks.resolves(target) ? 'resolved' : 'missing' }),
      onOpen: hooks.open,
      serializeSuggestion: (s) => (s.target.startsWith(ACROSS) ? s.target : `${s.target}]]`),
      maxSuggestions: 12,
    }),
    across,
    EditorView.updateListener.of((u) => u.docChanged && hooks.change(u.state.doc.toString())),
    EditorView.domEventHandlers({
      // An image without text: a spreadsheet's or a document's cells come with a picture of themselves too, and are text
      // (a browser's "Copy image" has HTML, an <img>, but no text: that's an image).
      paste: (e, view) => !e.clipboardData?.types.includes('text/plain')
        && images(view, e.clipboardData?.files, null, hooks.paste) && (e.preventDefault(), true),
      drop: (e, view) => images(view, e.dataTransfer?.files, view.posAtCoords({ x: e.clientX, y: e.clientY }), hooks.paste) && (e.preventDefault(), true),
    }),
    ...(raw ? [] : [
      inlinePreview({ onLinkClick: opener(hooks) }), tables({ onLinkClick: opener(hooks) }), imageBlocks(), embeds(hooks.picture), tasks, atomicEditorTheme, atomicMarkdownSyntax,
    ]),
  ];
}
