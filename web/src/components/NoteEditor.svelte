<script lang="ts">
  // A note, editable in place: CodeMirror 6 with live preview (lib/cm), dressed as the Knowledge page's reading
  // view (paper and serif), or raw Markdown in a monospace face. The page keeps the text and saving (lib/notesave); this
  // only shows it and says what changed. Toggling raw makes a new editor (the page passes the other text), so each
  // keeps its own undo history. A chat about a passage: the page asks what's selected, and has the passage
  // marked, with its number in the margin, while its panel is open. The selection's menu: the page hears when a
  // selection settles (the pointer up, or a pause after the keys moved it; never while dragging) and when it goes or
  // moves again, and asks where it is on screen. A change in place (#87): the passage shimmers while it's asked for, and
  // the new text goes in as one step, all of it marked (#131); the editor carries both through your typing and
  // says when you typed inside a passage on its way, or anywhere once the change is in (`onchange`).
  import { onMount } from 'svelte';
  import { ensureSyntaxTree } from '@codemirror/language';
  import { isolateHistory } from '@codemirror/commands';
  import { Annotation, EditorSelection, EditorState, StateEffect, StateField } from '@codemirror/state';
  import { Decoration, EditorView, type DecorationSet } from '@codemirror/view';
  import { bold, checkbox, extensions, heading, link, wikilink, type Hooks } from '../lib/cm';
  import { outline } from '../lib/knowledge';

  type Mark = { from: number; to: number; n: number } | null;
  let { doc, raw = false, hooks, mark = null, onsettle, onchange }: {
    doc: string; raw?: boolean; hooks: Hooks;
    /** The passage a panel is open for, in the editor's text, marked and numbered in the margin. */
    mark?: Mark;
    /** A selection settled (true), or the selection went or is moving (false). */
    onsettle?: (settled: boolean) => void;
    /** A change in place (#87): you typed inside the passage on its way ('inside'), or anywhere once it's in ('typed'),
     *  or took it back with ⌘Z ('undone'), or edited across an edge of the text put in, or emptied it ('across'): its
     *  Undo could no longer put back the original exactly. */
    onchange?: (what: 'inside' | 'typed' | 'undone' | 'across') => void;
  } = $props();
  const SETTLE_MS = 400; // a pause after Shift+arrows: the selection is where you wanted it
  let host: HTMLDivElement;
  let view: EditorView | undefined;
  const COMMANDS = { bold, link, wikilink, checkbox, heading };

  /** A command of the toolbar's (the phone's), on the editor. */
  export function run(name: keyof typeof COMMANDS) {
    if (view) COMMANDS[name](view);
  }
  export function focus() {
    view?.focus();
  }

  /** Where the selection starts and ends on screen (client coordinates), or null for none. */
  export function selectionBox(): { from: DOMRect; to: DOMRect } | null {
    const r = view?.state.selection.main;
    const [a, b] = view && r && !r.empty ? [view.coordsAtPos(r.from, 1), view.coordsAtPos(r.to, -1)] : [null, null];
    return a && b ? { from: new DOMRect(a.left, a.top, 0, a.bottom - a.top), to: new DOMRect(b.left, b.top, 0, b.bottom - b.top) } : null;
  }

  // Pressed in the editor: a selection being made by the pointer, settled when it's let go.
  let pressed = false;
  let settle: ReturnType<typeof setTimeout> | undefined;
  function settled() {
    clearTimeout(settle);
    if (!pressed && view && !view.state.selection.main.empty) onsettle?.(true);
  }
  function moving(wait: number) {
    clearTimeout(settle);
    onsettle?.(false);
    if (!pressed) settle = setTimeout(settled, wait);
  }
  function onPointerDown(e: PointerEvent) {
    if (!host.contains(e.target as Node)) return;
    pressed = true;
    moving(0);
  }
  function onPointerUp() {
    if (!pressed) return;
    pressed = false;
    settle = setTimeout(settled); // after CodeMirror has taken the pointer's last move
  }

  /** The selection in the editor's text, with that text: null when nothing is selected. */
  export function selected(): { from: number; to: number; doc: string } | null {
    const r = view?.state.selection.main;
    return view && r && !r.empty ? { from: r.from, to: r.to, doc: view.state.doc.toString() } : null;
  }

  const marking = StateEffect.define<Mark>();
  const marked = StateField.define<DecorationSet>({
    create: () => Decoration.none,
    update(set, tr) {
      for (const e of tr.effects) if (e.is(marking)) return shown(tr.state, e.value);
      return set.map(tr.changes);
    },
    provide: (f) => EditorView.decorations.from(f),
  });
  function shown(state: EditorState, m: Mark): DecorationSet {
    if (!m || m.to > state.doc.length) return Decoration.none;
    const line = state.doc.lineAt(m.from);
    return Decoration.set([
      Decoration.line({ class: 'cm-passage-line', attributes: { 'data-passage': String(m.n) } }).range(line.from),
      ...(m.from < m.to ? [Decoration.mark({ class: 'cm-passage' }).range(m.from, m.to)] : []),
    ], true);
  }
  $effect(() => {
    const m = mark;
    view?.dispatch({ effects: marking.of(m ? { ...m } : null) });
  });

  // --- a change in place (#87) ---------------------------------------------------------------------------------------
  type Changing = { from: number; to: number; placed: boolean; marked: boolean } | null;
  const ours = Annotation.define<boolean>(); // the change's own edits: never your typing
  const changingTo = StateEffect.define<Changing>();
  // The passage asked about (`placed` false) or the text put in (true), `marked` until Done or Undo (#131): what Undo
  // would revert. Mapped through every edit, an insertion at either edge staying outside it.
  const changing = StateField.define<Changing>({
    create: () => null,
    update(c, tr) {
      for (const e of tr.effects) if (e.is(changingTo)) return e.value;
      if (!c || !tr.docChanged) return c;
      const from = tr.changes.mapPos(c.from, 1);
      return { ...c, from, to: Math.max(from, tr.changes.mapPos(c.to, -1)) };
    },
    provide: (f) => EditorView.decorations.from(f, (c) => {
      // staff-engineer: a change that took the whole passage out leaves an empty range, and a mark can't be empty:
      // nothing is marked then, and the bar's Undo still puts the original back.
      if (!c || c.from >= c.to || (c.placed && !c.marked)) return Decoration.none;
      return Decoration.set([Decoration.mark({ class: c.placed ? 'cm-changed' : 'cm-changing' }).range(c.from, c.to)]);
    }),
  });
  /** Your typing, told to the page: inside the passage on its way, or anywhere once the change is in. */
  const typing = EditorView.updateListener.of((u) => {
    const c = u.startState.field(changing);
    for (const tr of u.transactions) {
      if (!c || !tr.docChanged || tr.annotation(ours)) continue;
      let inside = false, across = false;
      tr.changes.iterChangedRanges((a, b) => {
        if (a < c.to && b > c.from) inside = true;
        if ((a < c.from && b > c.from) || (a < c.to && b > c.to)) across = true;
      });
      const now = tr.state.field(changing);
      if (c.placed && inside && tr.isUserEvent('undo')) return onchange?.('undone'); // the page checks it's the original
      if (c.placed && (across || (inside && (!now || now.from >= now.to)))) return onchange?.('across');
      if (c.placed) return onchange?.('typed');
      if (inside) return onchange?.('inside');
    }
  });

  /** The editor's text made `text` (a title typed over, written in a frontmatter that's in the text), only what differs
   *  replaced, as one step of its own in the history: the focus, the caret and your typing go on. */
  export function become(text: string) {
    if (!view) return;
    const now = view.state.doc.toString(), most = Math.min(now.length, text.length);
    let a = 0, z = 0; // the same at the start, and at the end
    while (a < most && now[a] === text[a]) a++;
    while (z < most - a && now[now.length - 1 - z] === text[text.length - 1 - z]) z++;
    view.dispatch({ changes: { from: a, to: now.length - z, insert: text.slice(a, text.length - z) }, annotations: [ours.of(true), isolateHistory.of('full')] });
  }

  /** The selection's range in the editor's text, as a change in place asks for it, shimmering until it's answered. */
  export function startChange(from: number, to: number) {
    view?.dispatch({ effects: changingTo.of({ from, to, placed: false, marked: false }) });
  }
  /** Where the passage asked about (or the text put in) is now, and its text; null for none. */
  export function changeRange(): { from: number; to: number; text: string } | null {
    const c = view?.state.field(changing);
    return view && c ? { ...c, text: view.state.sliceDoc(c.from, c.to) } : null;
  }
  /** The new text in place of the passage, as one step of its own in the history (⌘Z takes it back after any later
   *  typing), all of it marked. */
  export function place(text: string) {
    const c = view?.state.field(changing);
    if (!view || !c) return;
    view.dispatch({
      changes: { from: c.from, to: c.to, insert: text }, annotations: [ours.of(true), isolateHistory.of('full')],
      effects: changingTo.of({ from: c.from, to: c.from + text.length, placed: true, marked: true }),
    });
  }
  /** Undo: the text put in (wherever your typing moved it) back to `original`, exactly, the caret after it. */
  export function restore(original: string) {
    const c = view?.state.field(changing);
    if (!view || !c) return;
    view.dispatch({ changes: { from: c.from, to: c.to, insert: original }, annotations: [ours.of(true), isolateHistory.of('full')],
      effects: changingTo.of(null), selection: EditorSelection.cursor(c.from + original.length) });
  }
  /** The passage asked about no longer shimmering, still followed through your typing (Ask about this). */
  export function stillChange() {
    const c = view?.state.field(changing);
    if (c) view?.dispatch({ effects: changingTo.of({ ...c, placed: true, marked: false }) });
  }
  /** No change in place any more: nothing shimmers or is marked. */
  export function endChange() {
    if (view?.state.field(changing)) view.dispatch({ effects: changingTo.of(null) });
  }
  /** This range selected, in view, the focus in the editor (Ask about this, after a change proposed nothing). */
  export function select(from: number, to: number) {
    view?.dispatch({ selection: EditorSelection.range(from, to), scrollIntoView: true });
    view?.focus();
  }

  /** The heading with this id (lib/knowledge `outline`'s, as the outline links to it) scrolled to the top. */
  export function reveal(id: string) {
    if (!view) return;
    const at = outline(view.state.doc.toString()).findIndex((h) => h.id === id);
    const tree = at < 0 ? null : ensureSyntaxTree(view.state, view.state.doc.length, 500);
    let i = 0;
    let pos = -1;
    tree?.iterate({ enter: (n) => {
      if (pos >= 0) return false;
      if (!/^(ATX|Setext)Heading/.test(n.name)) return undefined;
      if (i++ === at) pos = n.from;
      return false;
    } });
    if (pos >= 0) view.dispatch({ effects: EditorView.scrollIntoView(pos, { y: 'start', yMargin: 24 }) });
  }

  onMount(() => {
    const selecting = EditorView.updateListener.of((u) => u.selectionSet && moving(SETTLE_MS));
    view = new EditorView({ parent: host, state: EditorState.create({ doc, extensions: [extensions(hooks, raw), marked, selecting, changing, typing] }) });
    if (mark) view.dispatch({ effects: marking.of({ ...mark }) });
    return () => {
      clearTimeout(settle);
      view?.destroy();
    };
  });
</script>

<svelte:document onpointerdown={onPointerDown} onpointerup={onPointerUp} onpointercancel={onPointerUp} />
<div class="note-editor" class:raw>
  <div class="atomic-cm-editor" bind:this={host}></div>
</div>

<style>
  /* atomic-editor reads its look from --atomic-editor-*: loam's paper, serif and ink, in either theme. Set on its own
     element, over its light theme's values (which `html[data-theme=light]` turns on). A link stays ink when hovered, as
     in the note's reading view: the gold isn't for text (3:1, app.css), nor for anything but your reading. */
  .note-editor.note-editor :global(.atomic-cm-editor) {
    --atomic-editor-fg: var(--paper-ink);
    --atomic-editor-fg-muted: var(--paper-muted);
    --atomic-editor-fg-faint: var(--paper-muted);
    --atomic-editor-bg: transparent;
    --atomic-editor-border: var(--paper-line);
    --atomic-editor-font: var(--serif);
    --atomic-editor-font-mono: var(--mono);
    --atomic-editor-body-size: var(--read-fs);
    --atomic-editor-body-leading: 1.6;
    --atomic-editor-measure: none;
    --atomic-editor-link: var(--paper-ink);
    --atomic-editor-link-hover: var(--paper-ink);
    --atomic-editor-accent: var(--paper-accent);
    --atomic-editor-accent-soft: var(--paper-mark-edge);
    --atomic-editor-selection-bg: var(--paper-select);
    --atomic-editor-code-bg: var(--hover);
    --atomic-editor-bg-panel: var(--hover);
    --atomic-editor-bg-surface: var(--hover);
    height: auto;
  }
  .note-editor :global(.cm-editor) { background: transparent; }
  .note-editor :global(.cm-editor.cm-focused) { outline: none; }
  .note-editor :global(.cm-content) { padding-inline: 0; letter-spacing: -0.01em; caret-color: var(--paper-ink); }
  .note-editor :global(.cm-scroller) { overflow: visible; } /* the page scrolls, as when reading */
  .note-editor :global(.cm-atomic-wiki-link-missing) { color: var(--paper-muted); text-decoration: underline dotted 1px; }
  .note-editor :global(.cm-loam-embed img) { display: block; max-width: 100%; height: auto; border-radius: var(--radius); margin: 0.4em 0; }
  /* `[[`'s completion: loam's menu, not CodeMirror's. */
  .note-editor.note-editor :global(.cm-tooltip.cm-tooltip-autocomplete) {
    border: 1px solid var(--line); border-radius: var(--radius); background: var(--raised); box-shadow: var(--shadow); overflow: hidden;
  }
  .note-editor.note-editor :global(.cm-tooltip-autocomplete > ul) { font: 400 var(--fs-md) / 1.4 var(--font); max-height: 18em; }
  .note-editor.note-editor :global(.cm-tooltip-autocomplete > ul > li) { padding: 4px var(--s3); color: var(--ink); }
  .note-editor.note-editor :global(.cm-tooltip-autocomplete > ul > li[aria-selected]) { background: var(--selected); color: var(--ink); }
  .note-editor.note-editor :global(.cm-completionDetail) { margin-left: var(--s2); font-style: normal; font-size: var(--fs-sm); color: var(--ink-3); }
  .note-editor.note-editor :global(.cm-completionMatchedText) { text-decoration: none; font-weight: 600; }
  .raw :global(.cm-content) { font: var(--read-sm) / 1.6 var(--mono); letter-spacing: 0; white-space: pre-wrap; }
  /* The passage a panel is open for: marked, and its number in the margin before its first line, as in the mockup. */
  .note-editor :global(.cm-passage) { background: var(--paper-mark); box-shadow: 0 0 0 2px var(--paper-mark); border-radius: 2px; }
  .note-editor :global(.cm-passage-line) { position: relative; }
  .note-editor :global(.cm-passage-line)::before {
    content: attr(data-passage); position: absolute; left: -30px; top: 0.25em; display: grid; place-items: center; width: 20px; height: 20px;
    border-radius: 50%; background: var(--accent); color: var(--accent-ink); font: 600 11px / 1 var(--font);
  }
  @media (max-width: 760px) { .note-editor :global(.cm-passage-line)::before { left: -16px; width: 14px; height: 14px; font-size: 9px; } }
  /* A change in place (#87): the passage shimmers while it's asked for (still, with reduced motion), and the whole new
     passage is marked until you press Done or Undo (#131). */
  .note-editor :global(.cm-changing) { background: var(--paper-mark); border-radius: 2px; }
  @media (prefers-reduced-motion: no-preference) {
    .note-editor :global(.cm-changing) {
      background: linear-gradient(90deg, var(--paper-mark) 0%, var(--paper-select) 50%, var(--paper-mark) 100%) 0 0 / 200% 100%;
      animation: cm-shimmer 1.4s linear infinite;
    }
  }
  @keyframes -global-cm-shimmer { to { background-position: -200% 0; } }
  .note-editor :global(.cm-changed) { background: var(--paper-mark); box-shadow: 0 0 0 2px var(--paper-mark); border-radius: 2px; }
</style>
