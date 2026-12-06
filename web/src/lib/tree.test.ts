import { describe, expect, it } from 'vitest';
import { GoalStore, type Goal, type Transport } from './store.svelte';
import { columnView } from './tree';

const D = '2026-10-20';
const never = () => new Promise<never>(() => {});
const offline = { list: never, create: never, patch: never, move: never, remove: never, restore: never } as unknown as Transport;

function setup() {
  const s = new GoalStore(offline, () => {});
  const top = s.create({ horizon: 'day', period_start: D, title: 'Trip #personal' });
  const a = s.create({ horizon: null, period_start: null, title: 'Book flights #work', parent_id: top.id });
  const b = s.create({ horizon: null, period_start: null, title: 'Pack', parent_id: top.id });
  const other = s.create({ horizon: 'day', period_start: D, title: 'Email #work' });
  return { s, top, a, b, other };
}
const titles = (rows: { goal: Goal; depth: number; dim: boolean }[]) => rows.map((r) => `${'  '.repeat(r.depth)}${r.goal.title}${r.dim ? ' (dim)' : ''}`);

describe('column view', () => {
  it('shows children only when expanded', () => {
    const { s, top } = setup();
    expect(titles(columnView(s, 'day', D, D, () => false, null).rows)).toEqual(['Trip #personal', 'Email #work']);
    const open = columnView(s, 'day', D, D, (id) => id === top.id, null);
    expect(titles(open.rows)).toEqual(['Trip #personal', '  Book flights #work', '  Pack', 'Email #work']);
    expect(open.rows[0]).toMatchObject({ hasKids: true, hiddenKids: 0 });
  });

  it('a filter hides non-matching goals and dims an ancestor that holds a match', () => {
    const { s } = setup();
    const work = (g: Goal) => g.tags.includes('work');
    const view = columnView(s, 'day', D, D, () => false, work);
    expect(titles(view.rows)).toEqual(['Trip #personal (dim)', '  Book flights #work', 'Email #work']);
    expect(view.rows[0].hiddenKids).toBe(1); // Pack
    expect([view.shown, view.hidden]).toEqual([2, 2]);
  });
});
