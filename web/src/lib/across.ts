// The note editor's half of links into another vault: `[[<vault>:` completion's change, made a Markdown link
// with Obsidian's URI. On its own, away from lib/cm (atomic-editor's build loads only in a browser), so it's tested on
// its own (across.test.ts); lib/cm puts it in the editor.

import { EditorState } from '@codemirror/state';
import { ACROSS } from './knowledge';

/** `[[` completion's change for a link into another vault (its target starts with lib/knowledge's ACROSS, then the
 *  Markdown link): from the `[[` on (`![[` too: a link, never an embed), the Markdown link alone, the cursor after it.
 *  So the note gets `[title](obsidian://…)`, never a `[[…]]` Obsidian can't resolve. Any other change carrying the mark
 *  (several at once, no `[[` before it) loses it: it never reaches a commit. */
export const across = EditorState.transactionFilter.of((tr) => {
  if (!tr.docChanged) return tr;
  const changes: { from: number; to: number; insert: string }[] = [];
  tr.changes.iterChanges((fromA, toA, _fromB, _toB, inserted) => changes.push({ from: fromA, to: toA, insert: inserted.toString() }));
  if (!changes.some((c) => c.insert.includes(ACROSS))) return tr;
  const [one] = changes;
  if (changes.length === 1 && one.insert.startsWith(ACROSS) && !one.insert.slice(1).includes(ACROSS)
      && one.from >= 2 && tr.startState.sliceDoc(one.from - 2, one.from) === '[[') {
    const from = one.from - (one.from >= 3 && tr.startState.sliceDoc(one.from - 3, one.from - 2) === '!' ? 3 : 2);
    const insert = one.insert.slice(1);
    return { changes: { from, to: one.to, insert }, selection: { anchor: from + insert.length } };
  }
  return { changes: changes.map((c) => ({ ...c, insert: c.insert.replaceAll(ACROSS, '') })) };
});
