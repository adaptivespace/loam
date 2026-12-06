import { EditorState } from '@codemirror/state';
import { describe, expect, it } from 'vitest';
import { across } from './across';
import { ACROSS } from './knowledge';

// The completion's change for a link into another vault: what reaches the note, never the mark.
describe('a link into another vault, from completion', () => {
  const LINK = '[Pricing review](obsidian://open?vault=Office&file=Meetings%2FPricing)';
  const apply = (doc: string, changes: { from: number; to?: number; insert: string }[]) => {
    const state = EditorState.create({ doc, extensions: [across] }).update({ changes }).state;
    return { text: state.doc.toString(), cursor: state.selection.main.head };
  };
  it('takes the [[ (and an embed’s !) away: a Markdown link, the cursor after it', () => {
    expect(apply('See [[office:Pri', [{ from: 6, to: 16, insert: ACROSS + LINK }])).toEqual({ text: `See ${LINK}`, cursor: 4 + LINK.length });
    expect(apply('See ![[office:Pri]] now', [{ from: 7, to: 19, insert: ACROSS + LINK }])).toEqual({ text: `See ${LINK} now`, cursor: 4 + LINK.length });
  });
  it('never lets the mark through otherwise', () => {
    expect(apply('no brackets', [{ from: 3, insert: ACROSS + LINK }]).text).toBe(`no ${LINK}brackets`);
    expect(apply('[[a [[b', [{ from: 3, insert: ACROSS + 'x' }, { from: 7, insert: ACROSS + 'y' }]).text).toBe('[[ax [[by');
    expect(apply('[[a', [{ from: 2, to: 3, insert: `${ACROSS}x${ACROSS}` }]).text).toBe('[[x');
  });
});
