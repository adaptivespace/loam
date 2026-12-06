import { afterEach, describe, expect, it, vi } from 'vitest';
import { agentDone, foldRuns, runSummary } from './agentdone.svelte';
import type { Goal } from './store.svelte';
import type { Row } from './tree';

const D = '2026-11-11';
let n = 0;
/** A goal with every field, for fixtures. */
function goal(over: Partial<Goal> = {}): Goal {
  return {
    id: `g${++n}`, title: 'x', notes_md: '', horizon: 'day', period_start: D, period_end: D, start_time: null, end_time: null,
    color: null, done_date: null, done_auto: false, copied_from: null, tags: [], parent_id: null, parent: null, progress: { done: 0, total: 0 }, recurring: false,
    series_id: null, occurrence_date: null, recur: null, skipped: false, in_parent: null, comment_count: 0, attachment_count: 0, assignee: null, assignee_id: null, private: false, ceiling: null, sort_period: 1,
    sort_parent: 0, created_at: '', modified_at: '', created_by: 'me', modified_by: 'me', ...over,
  };
}
const row = (g: Goal, over: Partial<Row> = {}): Row => ({ goal: g, depth: 0, parentId: null, dim: false, hiddenKids: 0, hasKids: false, ...over });
/** A done task of an agent's, at `time`. */
const byAgent = (assignee: string, time: string | null = null, comments = 0) =>
  goal({ done_date: D, assignee, assignee_id: 1, start_time: time, comment_count: comments });

// The Day column's entries as Schedule has them: trees of goal rows, and events, which never fold.
type Item = { goal: Goal } | { event: string };
const tree = (g: Goal): Item => ({ goal: g });
const event = (title: string): Item => ({ event: title });
const goalOf = (i: Item) => ('goal' in i ? agentDone([row(i.goal)]) : null);
const shape = (items: Item[]) => foldRuns(items, goalOf).map((p) => (p.kind === 'run' ? p.goals.length : 'event' in p.item ? 'event' : agentDone([row(p.item.goal)]) ? 'line' : 'full'));

describe('which tasks read as one line', () => {
  it('a done task assigned to an agent, recurring instances too', () => {
    expect(agentDone([row(byAgent('assistant'))])).not.toBeNull();
    expect(agentDone([row(goal({ done_date: D, assignee: 'helper', assignee_id: 2, recurring: true, series_id: 's', occurrence_date: D }))])).not.toBeNull();
  });
  it('not an open task, nor a done one of the owner’s, nor one with subgoals or under a parent', () => {
    expect(agentDone([row(goal({ assignee: 'assistant' }))])).toBeNull();
    expect(agentDone([row(goal({ done_date: D }))])).toBeNull();
    const parent = byAgent('assistant');
    expect(agentDone([row(parent, { hasKids: true })])).toBeNull();
    expect(agentDone([row(parent, { hasKids: true }), row(goal({ parent_id: parent.id }), { depth: 1, parentId: parent.id })])).toBeNull();
    expect(agentDone([row(byAgent('assistant'), { depth: 1 })])).toBeNull();
  });
});

describe('runs of done agent tasks fold', () => {
  it('one alone stays a line; two and more next to each other fold', () => {
    expect(shape([tree(byAgent('assistant'))])).toEqual(['line']);
    expect(shape([tree(byAgent('assistant')), tree(byAgent('helper'))])).toEqual([2]);
    expect(shape([tree(byAgent('assistant')), tree(byAgent('helper')), tree(byAgent('assistant')), tree(byAgent('helper'))])).toEqual([4]);
  });
  it('an event or an open task between them ends a run, where it is in the list', () => {
    const open = tree(goal({ assignee: 'assistant' }));
    expect(shape([tree(byAgent('a')), tree(byAgent('b')), event('Standup'), tree(byAgent('c')), tree(byAgent('d')), tree(byAgent('e'))])).toEqual([2, 'event', 3]);
    expect(shape([tree(byAgent('a')), open, tree(byAgent('b'))])).toEqual(['line', 'full', 'line']);
    expect(shape([event('Standup'), tree(byAgent('a')), tree(byAgent('b')), open])).toEqual(['event', 2, 'full']);
  });
  it('done tasks of the owner’s keep their full rows and end a run', () => {
    const mine = tree(goal({ done_date: D }));
    expect(shape([tree(byAgent('a')), mine, tree(byAgent('b')), tree(byAgent('c'))])).toEqual(['line', 'full', 2]);
    expect(shape([mine, mine])).toEqual(['full', 'full']);
  });
  it('a run keeps its items in order, and nothing is lost or repeated', () => {
    const items = [tree(byAgent('a')), event('x'), tree(byAgent('b')), tree(byAgent('c')), tree(goal())];
    const pieces = foldRuns(items, goalOf);
    expect(pieces.flatMap((p) => (p.kind === 'run' ? p.items : [p.item]))).toEqual(items);
  });
});

describe('what the fold row says', () => {
  it('how many, first time to last, the comments together and each agent once', () => {
    const run = [byAgent('assistant', '01:00', 1), byAgent('assistant', '02:00', 1), byAgent('helper', '03:00'), byAgent('assistant', '07:00', 3)];
    expect(runSummary(run)).toEqual({ count: 4, span: '01:00–07:00', comments: 5, agents: ['assistant', 'helper'] });
  });
  it('no comments is 0; one time is that time; no time is none', () => {
    expect(runSummary([byAgent('helper', '09:30'), byAgent('helper')])).toEqual({ count: 2, span: '09:30', comments: 0, agents: ['helper'] });
    expect(runSummary([byAgent('helper'), byAgent('assistant')]).span).toBe('');
  });
});

describe('assigned to an agent means by its id', () => {
  it('a name without an agent id is no agent’s', () => {
    expect(agentDone([row(goal({ done_date: D, assignee: 'assistant', assignee_id: null }))])).toBeNull();
    expect(agentDone([row(goal({ done_date: D, assignee: 'assistant (deleted)', assignee_id: 7 }))])).not.toBeNull();
  });
});

describe('which runs are open, kept in this browser', () => {
  afterEach(() => vi.unstubAllGlobals());

  function storage(init: Record<string, string> = {}) {
    const m = new Map(Object.entries(init));
    return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), m };
  }
  async function fresh(s: unknown, now = Date.parse(`${D}T12:00:00Z`)) {
    vi.resetModules(); // the store reads storage once, when it loads
    vi.stubGlobal('localStorage', s);
    (await import('./board.svelte')).board.now = now; // today, for pruning: the module the fresh store imports
    return (await import('./agentdone.svelte')).doneRuns;
  }
  const saved = (s: ReturnType<typeof storage>) => Object.keys(JSON.parse(s.m.get('loam.done-runs')!)).sort();

  it('folded by default; opened per day; remembered; folding forgets it', async () => {
    const s = storage();
    const runs = await fresh(s);
    expect(runs.isOpen(D, ['g1', 'g2'])).toBe(false);
    runs.set(D, ['g1', 'g2'], true);
    expect(runs.isOpen(D, ['g1', 'g2'])).toBe(true);
    expect(runs.isOpen(D, ['g3', 'g4'])).toBe(false);
    expect(runs.isOpen('2026-11-12', ['g1', 'g2'])).toBe(false);
    expect((await fresh(s)).isOpen(D, ['g1', 'g2'])).toBe(true);
    runs.set(D, ['g1', 'g2'], false);
    expect(saved(s)).toEqual([]);
  });

  it('a run stays open when a task joins it at the front or the back, or one leaves it; folding forgets every task', async () => {
    const s = storage();
    const runs = await fresh(s);
    runs.set(D, ['g2', 'g3'], true);
    expect(runs.isOpen(D, ['g1', 'g2', 'g3'])).toBe(true); // an earlier task done since
    expect(runs.isOpen(D, ['g2', 'g3', 'g4'])).toBe(true);
    expect(runs.isOpen(D, ['g3', 'g4'])).toBe(true);
    runs.set(D, ['g1', 'g2', 'g3'], false);
    expect(runs.isOpen(D, ['g1', 'g2', 'g3'])).toBe(false);
    expect(saved(s)).toEqual([]);
  });

  it('days a month before today, and keys that aren’t a day’s, are forgotten on the next write, whichever day is written', async () => {
    const s = storage({ 'loam.done-runs': JSON.stringify({ '2026-10-01|old': true, '2026-10-20|recent': true, 'junk': true, '2026-1-5|x': true, '2026-11-30|later': true }) });
    const runs = await fresh(s);
    runs.set('2026-12-31', ['g1'], true); // a day ahead: still counted from today
    expect(saved(s)).toEqual(['2026-10-20|recent', '2026-11-30|later', '2026-12-31|g1']);
  });

  it('without storage, or with junk in it, every run is folded and opening one still works', async () => {
    const blocked = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
    const runs = await fresh(blocked);
    expect(runs.isOpen(D, ['g1'])).toBe(false);
    runs.set(D, ['g1'], true);
    expect(runs.isOpen(D, ['g1'])).toBe(true);
    for (const junk of ['not json', '[1,2]', 'null', '7']) expect((await fresh(storage({ 'loam.done-runs': junk }))).isOpen(D, ['g1'])).toBe(false);
    expect((await fresh(undefined)).isOpen(D, ['g1'])).toBe(false);
  });
});
