import { describe, expect, it } from 'vitest';
import { filterLabel, matches, UNTAGGED } from './filter.svelte';
import type { Goal } from './store.svelte';

const g = (title: string, tags: string[]) => ({ title, tags }) as Goal;
const pinned = new Set(['work', 'personal']);

describe('quick filter', () => {
  it('chips combine with OR, and Untagged means no pinned tag', () => {
    expect(matches(g('a', ['work']), ['work', 'personal'], '', pinned)).toBe(true);
    expect(matches(g('a', ['Personal']), ['work', 'personal'], '', pinned)).toBe(true);
    expect(matches(g('a', ['assistant']), ['work'], '', pinned)).toBe(false);
    expect(matches(g('a', ['assistant']), [UNTAGGED], '', pinned)).toBe(true);
    expect(matches(g('a', ['work', 'assistant']), [UNTAGGED], '', pinned)).toBe(false);
  });
  it('the box combines with the chips using AND, words and #tags alike', () => {
    expect(matches(g('Call mum #urgent', ['work', 'urgent']), ['work'], '#urgent', pinned)).toBe(true);
    expect(matches(g('Call mum', ['work']), ['work'], '#urgent', pinned)).toBe(false);
    expect(matches(g('[Q014] Call mum', []), [], 'q014 MUM', pinned)).toBe(true);
    expect(matches(g('[Q014] Call mum', []), [], 'q014 dad', pinned)).toBe(false);
  });
  it('@name in the box is the assignee, any case, combined with #tags', () => {
    const assistants = { title: 'Draft review', tags: ['work'], assignee: 'Assistant' };
    expect(matches(assistants, [], '@assistant', pinned)).toBe(true);
    expect(matches(assistants, [], '#work @ASSISTANT draft', pinned)).toBe(true);
    expect(matches(assistants, [], '#personal @assistant', pinned)).toBe(false);
    expect(matches(assistants, [], '@briefing', pinned)).toBe(false);
    expect(matches(g('Draft review', ['work']), [], '@assistant', pinned)).toBe(false); // unassigned, or an event
  });
  it('labels the active filter', () => {
    expect(filterLabel(['work', UNTAGGED], ' tax ', (k) => k)).toBe('#work · Untagged · “tax”');
  });
});
