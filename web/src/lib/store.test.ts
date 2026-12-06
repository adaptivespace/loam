import { beforeEach, describe, expect, it, vi } from 'vitest';
import { HttpError } from './api';
import { board } from './board.svelte';
import type { Horizon } from './periods';
import { GoalStore, type Apply, type Goal, type MoveBody, type Transport } from './store.svelte';
import { parseTags, retag } from './tags';
import { ulid } from './ulid';

const D = '2026-10-20';

/** A fake server whose replies are released by the test, so ordering is deterministic. */
class FakeServer implements Transport {
  rows = new Map<string, Goal>();
  trash = new Map<string, Goal>(); // soft delete, like the real API
  log: string[] = [];
  sent: { op: string; id: string; body?: unknown }[] = [];
  held: { release: () => void; fail: (e: Error) => void }[] = [];
  hold = false;

  private reply<T>(label: string, fn: () => T): Promise<T> {
    return new Promise((resolve, reject) => {
      const release = () => { this.log.push(label); resolve(fn()); };
      if (this.hold) this.held.push({ release, fail: reject });
      else queueMicrotask(release);
    });
  }
  /** Like include=subtree: the slot's goals plus everything below them. */
  list = async (h: Horizon, from: string | null) => {
    const top = [...this.rows.values()].filter((g) => g.horizon === h && g.period_start === from);
    const below = (id: string): Goal[] => [...this.rows.values()].filter((g) => g.parent_id === id).flatMap((g) => [g, ...below(g.id)]);
    return [...top, ...top.flatMap((g) => below(g.id))];
  };
  create = (body: Record<string, unknown>) =>
    this.reply(`create:${body.title}`, () => {
      const g = { ...goal(), ...body, tags: [...((body.tags as string[]) ?? []), ...parseTags(body.title as string)], period_start: body.date, sort_period: this.rows.size + 1, modified_by: 'me' } as unknown as Goal;
      this.rows.set(g.id, g);
      return { ...g };
    });
  patch = (id: string, body: Record<string, unknown>) =>
    this.reply(`patch:${JSON.stringify(body)}`, () => {
      this.sent.push({ op: 'patch', id, body });
      if (!this.rows.has(id)) throw new HttpError(404, 'not_found', 'gone');
      const parent = this.rows.get(this.rows.get(id)!.parent_id ?? '');
      if (body.private === false && parent?.private) throw new HttpError(422, 'invalid', 'Its parent is #private'); // as the API
      if (body.private === true) this.below(id).forEach((k) => this.rows.set(k.id, { ...k, private: true })); // its subgoals too
      const g = { ...this.rows.get(id)!, ...body } as Goal;
      if (body.tags) g.title = retag(g.title, body.tags as string[]).title;
      if (body.title !== undefined && !body.tags) g.tags = parseTags(g.title);
      this.rows.set(id, g);
      return { ...g };
    });
  below = (id: string): Goal[] => [...this.rows.values()].filter((g) => g.parent_id === id).flatMap((g) => [g, ...this.below(g.id)]);
  move = (id: string, body: MoveBody) =>
    this.reply(`move:${body.date}`, () => {
      this.sent.push({ op: 'move', id, body });
      const prev = this.rows.get(id)!;
      if (body.new_id) { // an occurrence leaving its series
        const g = { ...prev, id: body.new_id, horizon: body.horizon, period_start: body.date, recurring: false, series_id: null };
        this.rows.set(prev.id, { ...prev, skipped: true });
        this.rows.set(g.id, g);
        return { ...g };
      }
      const day = body.horizon === 'day'; // like the API: leaving the day horizon clears times
      const parent = 'parent_id' in body ? { parent_id: body.parent_id ?? null } : {};
      const g = { ...prev, ...parent, horizon: body.horizon, period_start: body.date, start_time: day ? prev.start_time : null, end_time: day ? prev.end_time : null };
      this.rows.set(id, g);
      return { ...g };
    });
  remove = (id: string, apply?: Apply) => this.reply(`remove`, () => {
    this.sent.push({ op: 'remove', id, body: apply });
    const g = this.rows.get(id)!;
    if (g.recurring) return void this.rows.set(id, { ...g, skipped: true });
    this.trash.set(id, g);
    this.rows.delete(id);
    for (const k of this.rows.values()) if (k.parent_id === id) this.rows.set(k.id, { ...k, parent_id: null, horizon: k.horizon ?? g.horizon, period_start: k.horizon ? k.period_start : g.period_start });
  });
  restore = (id: string) => this.reply(`restore`, () => {
    this.rows.set(id, { ...(this.trash.get(id) ?? this.rows.get(id)!), skipped: false });
    return { ...this.rows.get(id)! };
  });
  planAgain = (id: string, body: { horizon: Horizon; date: string | null; id: string }) =>
    this.reply(`plan-again`, () => {
      this.sent.push({ op: 'plan-again', id, body });
      const src = this.rows.get(id)!;
      const copy = { ...src, id: body.id, horizon: body.horizon, period_start: body.date, done_date: null, done_auto: false, copied_from: id };
      this.rows.set(copy.id, copy);
      for (const k of [...this.rows.values()].filter((g) => g.parent_id === id)) {
        this.rows.set(ulid(), { ...k, id: ulid(), parent_id: copy.id, done_date: null, copied_from: k.id });
      }
      return { ...copy };
    });
}

/** A goal with every field, for fixtures. */
function goal(over: Partial<Goal> = {}): Goal {
  return {
    id: ulid(), title: 'x', notes_md: '', horizon: 'day', period_start: D, period_end: D, start_time: null, end_time: null,
    color: null, done_date: null, done_auto: false, copied_from: null, tags: [], parent_id: null, parent: null, progress: { done: 0, total: 0 }, recurring: false,
    series_id: null, occurrence_date: null, recur: null, skipped: false, in_parent: null, comment_count: 0, attachment_count: 0, assignee: null, assignee_id: null, private: false, ceiling: null, sort_period: 1,
    sort_parent: 0, created_at: '', modified_at: '', created_by: 'me', modified_by: 'me', ...over,
  };
}

const flush = () => new Promise((r) => setTimeout(r, 0));
let server: FakeServer;
let store: GoalStore;
let errors: { message: string; retry: (() => void) | null }[];

beforeEach(() => {
  server = new FakeServer();
  errors = [];
  store = new GoalStore(server, (message, retry) => errors.push({ message, retry }));
});

const add = (title: string) => store.create({ horizon: 'day', period_start: '2026-10-20', title });
const titles = () => store.inSlot('day', '2026-10-20').map((g) => g.title);

describe('optimistic store', () => {
  it('applies locally before the server answers, then reconciles to the server copy', async () => {
    server.hold = true;
    const g = add('Write plan');
    expect(titles()).toEqual(['Write plan']); // same tick, no await
    expect(store.isPending(g.id)).toBe(true);
    await flush();
    server.held.shift()!.release();
    await store.idle();
    expect(store.goals[g.id].sort_period).toBe(1); // the server's value replaced the local guess
  });

  it('serialises requests per goal: edits wait for the unconfirmed create', async () => {
    server.hold = true;
    const g = add('a');
    store.update(g.id, { title: 'b' });
    store.update(g.id, { title: 'c' });
    await flush();
    expect(server.held).toHaveLength(1); // only the create has left; patches queue behind it
    while (server.held.length || store.isPending(g.id)) {
      server.held.shift()?.release();
      await flush();
    }
    expect(server.log).toEqual(['create:a', 'patch:{"title":"b"}', 'patch:{"title":"c"}']);
    expect(store.goals[g.id].title).toBe('c');
  });

  it('sends an assignment as the agent’s id, never its name, and shows the name meanwhile', async () => {
    const created: Record<string, unknown>[] = [];
    const create = server.create;
    server.create = (body) => (created.push(body), create(body));
    server.hold = true;
    const g = store.create({ horizon: 'day', period_start: D, title: 'Draft review', assignee_id: 3, assignee: 'assistant' });
    expect(store.goals[g.id].assignee).toBe('assistant');
    store.update(g.id, { assignee_id: 4, assignee: 'Briefing' });
    expect(store.goals[g.id]).toMatchObject({ assignee_id: 4, assignee: 'Briefing' });
    store.update(g.id, { assignee_id: null, assignee: null });
    while (server.held.length || store.isPending(g.id)) {
      server.held.shift()?.release();
      await flush();
    }
    expect(created[0]).toMatchObject({ assignee_id: 3 });
    expect(created[0]).not.toHaveProperty('assignee');
    expect(server.log).toEqual(['create:Draft review', 'patch:{"assignee_id":4}', 'patch:{"assignee_id":null}']);
    expect(server.rows.get(g.id)!.assignee_id).toBeNull();
  });

  it('keeps later local edits visible while earlier replies arrive', async () => {
    server.hold = true;
    const g = add('a');
    store.update(g.id, { title: 'b' });
    await flush();
    server.held.shift()!.release(); // create reply arrives; the 'b' edit is still in flight
    await flush();
    expect(store.goals[g.id].title).toBe('b');
  });

  it('rolls back to the last confirmed state on failure and offers retry', async () => {
    const g = add('stable');
    await store.idle();
    server.hold = true;
    store.update(g.id, { title: 'doomed' });
    expect(store.goals[g.id].title).toBe('doomed');
    await flush();
    server.held.shift()!.fail(new HttpError(500, 'boom', 'Server error'));
    await store.idle();
    expect(store.goals[g.id].title).toBe('stable');
    expect(errors[0].message).toContain('Server error');
    server.hold = false;
    errors[0].retry!();
    await store.idle();
    expect(store.goals[g.id].title).toBe('doomed');
  });

  it("saved(id) settles once that goal's queued saves have landed or failed, not when they leave", async () => {
    const g = add('noted');
    await store.idle();
    server.hold = true;
    store.update(g.id, { notes_md: 'first' });
    store.update(g.id, { notes_md: 'second' });
    let settled = false;
    const done = store.saved(g.id).then(() => (settled = true));
    await flush();
    server.held.shift()!.release();
    await flush();
    expect(settled).toBe(false); // the second is still on its way
    server.held.shift()!.fail(new HttpError(500, 'boom', 'Server error'));
    await done;
    expect(store.goals[g.id].notes_md).toBe('first'); // put back to what the server has
    await store.saved('never-touched'); // nothing queued: at once
  });

  it('a create sends explicit tags, and shows them before the server answers', async () => {
    const g = store.create({ horizon: 'day', period_start: D, title: 'Buy stamps', tags: ['errands'] });
    expect(store.goals[g.id].tags).toEqual(['errands']);
    await flush();
    expect(server.rows.get(g.id)).toMatchObject({ title: 'Buy stamps', tags: ['errands'] });
  });

  it('a create keeps one of each tag when an explicit tag is also in the title', () => {
    const g = store.create({ horizon: 'day', period_start: D, title: 'Plan #Work week', tags: ['work', 'home'] });
    expect(store.goals[g.id].tags).toEqual(['Work', 'home']);
  });

  it('a failed create disappears instead of lingering as a ghost', async () => {
    server.hold = true;
    const g = add('ghost');
    await flush();
    server.held.shift()!.fail(new HttpError(0, 'offline', 'unreachable'));
    await store.idle();
    expect(store.goals[g.id]).toBeUndefined();
    expect(errors[0].message).toContain('offline');
  });
});

describe('undo', () => {
  it('inverts create, edit, done, delete and move', async () => {
    const a = add('a');
    const b = add('b');
    store.update(a.id, { title: 'A', color: '#278dea' });
    store.toggleDone(b.id, '2026-10-20');
    store.remove(a.id);
    store.move(b.id, 'week', '2026-10-19');
    await store.idle();
    expect(titles()).toEqual([]);

    store.undo(); // move
    await store.idle();
    expect(titles()).toEqual(['b']);
    store.undo(); // delete
    await store.idle();
    expect(titles()).toEqual(['A', 'b']);
    store.undo(); // done
    expect(store.goals[b.id].done_date).toBeNull();
    store.undo(); // edit restores both fields
    expect(store.goals[a.id]).toMatchObject({ title: 'a', color: null });
    store.undo(); // create b
    store.undo(); // create a
    await store.idle();
    expect(titles()).toEqual([]);
    expect(server.rows.size).toBe(0);
  });

  it('move undo returns the goal to its old neighbourhood', async () => {
    const [a, b, c] = ['a', 'b', 'c'].map(add);
    await store.idle();
    store.reorder(b.id, -1, store.inSlot('day', D), null);
    expect(titles()).toEqual(['b', 'a', 'c']);
    store.undo();
    expect(titles()).toEqual(['a', 'b', 'c']);
    store.move(c.id, 'day', '2026-10-20', { before_id: a.id });
    expect(titles()).toEqual(['c', 'a', 'b']);
  });

  it('keeps at most 20 steps', () => {
    for (let i = 0; i < 25; i++) add(`g${i}`);
    expect(store.undoDepth).toBe(20);
  });
});

describe('regressions from review', () => {
  it('goals typed in a row reach the server in that order, so its reply keeps them in place', async () => {
    server.hold = true;
    ['a', 'b', 'c'].map(add);
    for (let i = 0; i < 10; i++) {
      await flush();
      server.held.splice(0).reverse().forEach((h) => h.release()); // what's in flight together lands latest first
    }
    await store.idle();
    expect(titles()).toEqual(['a', 'b', 'c']);
  });

  it.each([0, 1, 2])('goals typed before their column has loaded stay last, as typed, while their saves land and the column loads (after %i saves)', async (before) => {
    // The server has goals the board hasn't loaded yet (an earlier spec's, in e2e), and puts each create last among
    // all of them, as the real one does (_sort_key): its keys are higher than the board's guesses.
    for (const [title, sort_period] of [['earlier', 1024], ['later', 2048]] as const) {
      const g = goal({ title, sort_period });
      server.rows.set(g.id, g);
    }
    const create = server.create;
    server.create = async (body) => {
      const made = await create(body);
      const others = [...server.rows.values()].filter((r) => r.id !== made.id && r.horizon === made.horizon && r.period_start === made.period_start);
      const saved = { ...made, sort_period: Math.max(0, ...others.map((r) => r.sort_period)) + 1024 };
      server.rows.set(saved.id, saved);
      return { ...saved };
    };
    const list = server.list;
    let releaseList!: () => void;
    server.list = (h, from) => new Promise((r) => (releaseList = () => void list(h, from).then(r)));
    server.hold = true;
    const loading = store.load('day', D, '2026-10-21');
    const [, , last] = ['Call mum', 'Standup', 'Email Sam'].map(add);
    store.toggleDone(last.id, D); // the last one has an edit waiting behind its create
    const typed = ['earlier', 'later', 'Call mum', 'Standup', 'Email Sam'];
    const step = async (shown: string[]) => { // one reply at a time: never a moment where the column reorders
      await flush();
      server.held.shift()?.release();
      await flush();
      expect(titles()).toEqual(shown);
    };
    for (let i = 0; i < before; i++) await step(typed.slice(2));
    releaseList();
    await loading;
    expect(titles()).toEqual(typed);
    for (let i = 0; i < 10; i++) await step(typed);
    await store.idle();
    expect(titles()).toEqual(typed);
    expect([...server.rows.values()].sort((a, b) => a.sort_period - b.sort_period).map((g) => g.title)).toEqual(typed);
  });

  it('a create saved on the server whose reply was lost takes its place from the server, not last for good', async () => {
    const earlier = goal({ title: 'earlier', sort_period: 1024 });
    server.rows.set(earlier.id, earlier);
    await store.load('day', D, '2026-10-21');
    const create = server.create;
    server.create = async (body) => { // saved, last; the reply never comes back
      const made = await create(body);
      server.rows.set(made.id, { ...made, sort_period: 2048 });
      throw new HttpError(0, 'offline', 'The reply was lost');
    };
    const move = server.move;
    server.move = async (id, body) => { // like the server: after its anchor, here the last
      const moved = { ...(await move(id, body)), sort_period: server.rows.get(body.after_id!)!.sort_period + 1024 };
      server.rows.set(id, moved);
      return { ...moved };
    };
    add('A');
    await store.idle();
    expect(errors).toHaveLength(1);
    await store.load('day', D, '2026-10-21'); // a refresh finds it saved
    expect(titles()).toEqual(['earlier', 'A']);
    store.reorder(earlier.id, 1, store.inSlot('day', D), null); // earlier after A
    await store.idle();
    await store.load('day', D, '2026-10-21');
    expect(titles()).toEqual(['A', 'earlier']);
  });

  it('a Retry of a failed create puts the goal last in its column at once, the column loaded meanwhile', async () => {
    await store.load('day', D, '2026-10-21');
    const create = server.create;
    server.create = () => Promise.reject(new HttpError(0, 'offline', 'Offline'));
    add('A');
    await store.idle();
    expect(titles()).toEqual([]);
    for (const [title, sort_period] of [['earlier', 1024], ['later', 2048]] as const) { // from elsewhere meanwhile
      const g = goal({ title, sort_period });
      server.rows.set(g.id, g);
    }
    await store.load('day', D, '2026-10-21');
    server.create = async (body) => { // back, and last, as the server puts it
      const made = { ...(await create(body)), sort_period: 3072 };
      server.rows.set(made.id, made);
      return { ...made };
    };
    errors[0].retry!();
    expect(titles()).toEqual(['earlier', 'later', 'A']);
    await store.idle();
    expect(titles()).toEqual(['earlier', 'later', 'A']);
  });

  it('cross-anchored moves on unconfirmed creates do not deadlock', async () => {
    server.hold = true;
    const a = add('a');
    const b = add('b');
    store.reorder(b.id, -1, store.inSlot('day', D), null); // b before a: anchored on a's unconfirmed create
    store.reorder(a.id, -1, store.inSlot('day', D), null); // a before b: anchored on b's
    for (let i = 0; i < 20 && (store.isPending(a.id) || store.isPending(b.id)); i++) {
      await flush();
      server.held.splice(0).forEach((h) => h.release());
    }
    expect(store.isPending(a.id) || store.isPending(b.id)).toBe(false);
  });

  it('a list reply older than a confirmed create does not delete it', async () => {
    const list = server.list;
    let releaseList!: () => void;
    server.list = () => new Promise((r) => (releaseList = () => r([]))); // computed before the create
    const listing = store.load('day', '2026-10-20', '2026-10-21');
    const g = add('fresh');
    await store.idle(); // the create is confirmed first…
    releaseList(); // …then the stale, empty list arrives
    await listing;
    server.list = list;
    expect(store.goals[g.id]?.title).toBe('fresh');
  });

  it('a list reply older than a confirmed edit does not revert it', async () => {
    const g = add('old');
    await store.idle();
    const stale = { ...store.goals[g.id] };
    const list = server.list;
    let releaseList!: () => void;
    server.list = () => new Promise((r) => (releaseList = () => r([stale])));
    const listing = store.load('day', '2026-10-20', '2026-10-21');
    store.update(g.id, { title: 'new' });
    await store.idle();
    releaseList();
    await listing;
    server.list = list;
    expect(store.goals[g.id].title).toBe('new');
  });

  it("a toast's undo reverts its own action, not the latest one", async () => {
    const a = add('a');
    const b = add('b');
    await store.idle();
    const deleted = store.remove(a.id)!;
    store.update(b.id, { title: 'B' });
    store.undo(deleted);
    await store.idle();
    expect(titles()).toEqual(['a', 'B']);
  });

  it('undoing a move off the day horizon restores the times', async () => {
    const g = store.create({ horizon: 'day', period_start: '2026-10-20', title: 'timed', start_time: '09:00', end_time: '09:30' });
    await store.idle();
    store.move(g.id, 'week', '2026-10-19');
    expect(store.goals[g.id].start_time).toBeNull();
    store.undo();
    await store.idle();
    expect(store.goals[g.id]).toMatchObject({ horizon: 'day', start_time: '09:00', end_time: '09:30' });
  });

  it('an anchor that left the period means "end", locally and in the request', async () => {
    const [a, b] = ['a', 'b'].map(add);
    await store.idle();
    const sent: unknown[] = [];
    const move = server.move;
    server.move = (id, body) => (sent.push(body), move(id, body));
    store.move(b.id, 'day', '2026-10-20', { before_id: 'NOT-HERE' });
    await store.idle();
    expect(sent).toEqual([{ horizon: 'day', date: '2026-10-20' }]);
    expect(titles()).toEqual(['a', 'b']);
    void a;
  });
});

describe('subgoals', () => {
  const sub = (title: string, parent: Goal) => store.create({ horizon: null, period_start: null, title, parent_id: parent.id });

  it('nests checklist items under their parent, in their own order, with local progress', async () => {
    const p = add('Buy a computer');
    const a = sub('Get specs', p);
    const b = sub('Compare prices', p);
    expect(store.topLevel('day', D).map((g) => g.title)).toEqual(['Buy a computer']);
    expect(store.childrenOf(p.id, D).map((g) => g.title)).toEqual(['Get specs', 'Compare prices']);
    store.toggleDone(b.id, D);
    expect(store.progressOf(store.goals[p.id], D)).toEqual({ done: 1, total: 2 });
    store.move(b.id, null, null, { before_id: a.id }, true, { parentId: p.id });
    expect(store.childrenOf(p.id, D).map((g) => g.title)).toEqual(['Compare prices', 'Get specs']);
    await store.idle();
  });

  it('a same-slot child shows nested, not twice', async () => {
    const p = add('parent');
    const c = add('child');
    store.move(c.id, null, null, {}, true, { parentId: p.id });
    expect(store.goals[c.id]).toMatchObject({ horizon: null, parent_id: p.id });
    expect(store.topLevel('day', D).map((g) => g.title)).toEqual(['parent']);
    store.undo();
    expect(store.topLevel('day', D).map((g) => g.title)).toEqual(['parent', 'child']);
    await store.idle();
    expect(server.rows.get(c.id)).toMatchObject({ horizon: 'day', parent_id: null });
  });

  it('enforces the depth cap and refuses cycles', () => {
    const top = add('top');
    const l1 = sub('l1', top);
    const l2 = sub('l2', l1);
    const l3 = sub('l3', l2);
    const other = add('other');
    const o1 = sub('o1', other);
    expect(store.canNest(other.id, l2.id, D)).toBe(false); // other carries o1 below it: level 4
    expect(store.canNest(o1.id, l2.id, D)).toBe(true);
    expect(store.canNest(o1.id, l3.id, D)).toBe(false);
    expect(store.canNest(l1.id, other.id, D)).toBe(true); // l1 and its two levels fit exactly
    expect(store.canNest(l1.id, o1.id, D)).toBe(false);
    expect(store.canNest(top.id, l2.id, D)).toBe(false);
  });

  it('deleting a parent orphans its children locally, and undo re-adopts them', async () => {
    const p = add('trip');
    const item = sub('book flights', p);
    await store.idle();
    store.remove(p.id);
    expect(store.goals[item.id]).toMatchObject({ parent_id: null, horizon: 'day', period_start: D });
    expect(titles()).toEqual(['book flights']);
    await store.idle();
    store.undo();
    await store.idle();
    await flush();
    expect(store.goals[p.id]?.title).toBe('trip');
  });

  it('a window reload drops a deleted subgoal but keeps occurrences shown elsewhere', async () => {
    const p = add('year goal');
    const kid = sub('checklist', p);
    await store.idle();
    const later = goal({ id: 'recurrence:S:2026-10-27', parent_id: p.id, recurring: true, series_id: 'S', period_start: '2026-10-27', period_end: '2026-10-27' });
    store.adopt(later);
    server.rows.delete(kid.id);
    await store.load('day', D, '2026-10-21');
    expect(store.goals[kid.id]).toBeUndefined();
    expect(store.goals[later.id]).toBeDefined();
  });
});

describe('auto-done', () => {
  const sub = (title: string, parent: Goal) => store.create({ horizon: null, period_start: null, title, parent_id: parent.id });

  it("settles by the user's today, not UTC's: at 00:30 Berlin a repeating step's occurrence is today's", async () => {
    const at = Date.parse('2026-10-23T22:30:00Z'); // 00:30 on Sat 24 Oct in Berlin, still Fri 23 Oct in UTC
    vi.useFakeTimers({ toFake: ['Date'], now: at });
    const tz = board.tz;
    board.tz = 'Europe/Berlin';
    try {
      const p = add('Week plan');
      const x = sub('Book the train', p);
      await store.idle();
      const occ = (day: string, done: boolean) => goal({ id: `recurrence:S:${day}`, parent_id: p.id, recurring: true, series_id: 'S',
        period_start: day, period_end: day, occurrence_date: day, done_date: done ? day : null });
      store.adopt(occ('2026-10-23', true)); // yesterday's is done,
      store.adopt(occ('2026-10-24', false)); // today's isn't
      store.remove(x.id); // the last plain step goes: the parent settles
      expect(store.goals[p.id].done_date).toBeNull();
    } finally {
      board.tz = tz;
      vi.useRealTimers();
    }
  });

  it('ticks the parent the moment its last step is ticked, and reopens it when a step reopens', async () => {
    const p = add('Packing list');
    const a = sub('Passport', p);
    const b = sub('Socks', p);
    store.toggleDone(a.id, D);
    expect(store.goals[p.id].done_date).toBeNull();
    store.toggleDone(b.id, '2026-10-21');
    expect(store.goals[p.id]).toMatchObject({ done_date: '2026-10-21', done_auto: true }); // same tick, no await
    store.toggleDone(a.id, D);
    expect(store.goals[p.id]).toMatchObject({ done_date: null, done_auto: false });
    await store.idle();
    expect(server.sent.filter((s) => s.op === 'patch').map((s) => s.id)).not.toContain(p.id); // the server applies the rule itself
  });

  it('cascades from a sub-step to the top, and a new open step reopens an auto-done goal', async () => {
    const top = add('Buy a computer');
    const specs = sub('Get specs', top);
    const card = sub('Video card', specs);
    store.toggleDone(card.id, D);
    expect([specs, top].map((g) => !!store.goals[g.id].done_date)).toEqual([true, true]);
    sub('Compare prices', specs);
    expect([specs, top].map((g) => !!store.goals[g.id].done_date)).toEqual([false, false]);
    await store.idle();
  });

  it('a goal done by hand stays done when a step reopens', async () => {
    const p = add('top');
    const a = sub('a', p);
    store.toggleDone(p.id, D);
    expect(store.goals[p.id]).toMatchObject({ done_date: D, done_auto: false });
    store.toggleDone(a.id, D);
    store.toggleDone(a.id, D);
    expect(store.goals[p.id].done_date).toBe(D);
    await store.idle();
  });

  it('plan again adopts the copy and undo deletes it with its steps', async () => {
    const p = add('Packing list');
    sub('Passport', p);
    const copy = (await store.planAgain(p.id, 'week', '2026-10-26'))!;
    expect(copy).toMatchObject({ copied_from: p.id, horizon: 'week', period_start: '2026-10-26', done_date: null });
    expect(store.goals[copy.id]).toBeDefined();
    await store.idle();
    expect(server.sent.at(-1)).toMatchObject({ op: 'plan-again', id: p.id, body: { horizon: 'week', date: '2026-10-26' } });
  });
});

describe('tags', () => {
  it('removing a name tag edits the title, and undo puts it back', async () => {
    const g = add('[Q014] Call mum #weekly');
    await store.idle();
    store.setTags([g.id], (tags) => tags.filter((t) => t !== 'weekly').concat('work'));
    expect(store.goals[g.id]).toMatchObject({ title: '[Q014] Call mum', tags: ['work'] });
    await store.idle();
    expect(server.rows.get(g.id)!.title).toBe('[Q014] Call mum');
    store.undo();
    expect(store.goals[g.id]).toMatchObject({ title: '[Q014] Call mum #weekly', tags: ['weekly'] });
  });

  it('a rename recomputes name tags and keeps explicit ones', () => {
    const g = add('Plan #trip');
    store.goals[g.id] = { ...store.goals[g.id], tags: ['work', 'trip'] };
    store.update(g.id, { title: 'Plan #holiday' });
    expect(store.goals[g.id].tags).toEqual(['work', 'holiday']);
  });

  it('bulk tagging is one undo step', async () => {
    const [a, b] = ['a', 'b'].map(add);
    store.setTags([a.id, b.id], (tags) => [...tags, 'work']);
    expect([store.goals[a.id].tags, store.goals[b.id].tags]).toEqual([['work'], ['work']]);
    store.undo();
    expect([store.goals[a.id].tags, store.goals[b.id].tags]).toEqual([[], []]);
    await store.idle();
  });
});

describe('occurrences', () => {
  const occ = (date: string, over: Partial<Goal> = {}) =>
    goal({ id: `recurrence:S:${date}`, title: 'Standup', recurring: true, series_id: 'S', occurrence_date: date, period_start: date, period_end: date, recur: { freq: 'daily', until: null }, ...over });
  const seed = (...gs: Goal[]) => gs.forEach((g) => { server.rows.set(g.id, g); store.adopt(g); });

  it('skipping hides one occurrence; undo shows it again', async () => {
    const o = occ(D);
    seed(o);
    store.remove(o.id);
    expect(titles()).toEqual([]);
    store.showSkipped = true;
    expect(titles()).toEqual(['Standup']);
    store.showSkipped = false;
    await store.idle();
    store.undo();
    await store.idle();
    expect(titles()).toEqual(['Standup']);
  });

  it('"this and following" changes the later loaded occurrences and tells the server', async () => {
    const [a, b, c] = ['2026-10-19', D, '2026-10-21'].map((d) => occ(d));
    seed(a, b, c);
    store.update(b.id, { title: 'Sync' }, true, 'following');
    expect([a, b, c].map((o) => store.goals[o.id].title)).toEqual(['Standup', 'Sync', 'Sync']);
    await store.idle();
    expect(server.sent.at(-1)).toEqual({ op: 'patch', id: b.id, body: { title: 'Sync', apply: 'following' } });
  });

  it('color and tags are series-wide; done is this one only', async () => {
    const [a, b] = [D, '2026-10-21'].map((d) => occ(d));
    seed(a, b);
    store.update(a.id, { color: '#278dea' });
    store.toggleDone(a.id, D);
    expect([store.goals[a.id].color, store.goals[b.id].color]).toEqual(['#278dea', '#278dea']);
    expect([store.goals[a.id].done_date, store.goals[b.id].done_date]).toEqual([D, null]);
    await store.idle();
    expect(server.sent.find((x) => x.op === 'patch' && 'done_date' in (x.body as object))?.body).toEqual({ done_date: D, apply: 'this' });
  });

  it('moving one to another horizon detaches it; undo puts it back in the series', async () => {
    const o = occ(D);
    seed(o);
    store.move(o.id, 'week', '2026-10-19');
    const standalone = store.inSlot('week', '2026-10-19');
    expect(standalone.map((g) => [g.title, g.recurring])).toEqual([['Standup', false]]);
    expect(titles()).toEqual([]);
    await store.idle();
    expect((server.sent.at(-1)!.body as MoveBody).new_id).toBe(standalone[0].id);
    store.undo();
    await store.idle();
    expect(titles()).toEqual(['Standup']);
    expect(store.inSlot('week', '2026-10-19')).toEqual([]);
  });
});

describe('#private (p)', () => {
  const sub = (title: string, parent: Goal) => store.create({ horizon: null, period_start: null, title, parent_id: parent.id });
  const marks = () => Object.fromEntries([...server.rows.values()].map((g) => [g.title, g.private]));

  it('undoing a mark unmarks only what it marked, parents first; a subgoal you marked yourself stays', async () => {
    await store.load('day', D, '2026-10-21');
    const p = add('Move house');
    const kid = sub('Pack the books', p);
    const grandkid = sub('Find boxes', kid);
    const own = sub('See the doctor', p);
    await store.idle();
    store.markPrivate([own.id], true);
    await store.idle();
    const marked = store.markPrivate([p.id], true)!;
    await store.idle();
    expect(marks()).toEqual({ 'Move house': true, 'Pack the books': true, 'Find boxes': true, 'See the doctor': true });
    server.sent = [];
    server.hold = true;
    store.undo(marked);
    for (let i = 0; i < 3; i++) { // one at a time: each is sent once the one above it has its answer
      await flush();
      expect(server.held.length).toBe(1);
      server.held.shift()!.release();
      await flush();
    }
    server.hold = false;
    await store.idle();
    expect(server.sent.map((x) => x.id)).toEqual([p.id, kid.id, grandkid.id]);
    expect(errors).toEqual([]);
    expect(marks()).toEqual({ 'Move house': false, 'Pack the books': false, 'Find boxes': false, 'See the doctor': true });
  });

  it('unmarking leaves the subgoals #private, and its undo marks the goal again', async () => {
    await store.load('day', D, '2026-10-21');
    const p = add('Move house');
    sub('Pack the books', p);
    await store.idle();
    store.markPrivate([p.id], true);
    await store.idle();
    const unmarked = store.markPrivate([p.id], false)!;
    await store.idle();
    expect(marks()).toEqual({ 'Move house': false, 'Pack the books': true });
    store.undo(unmarked);
    await store.idle();
    expect(marks()).toEqual({ 'Move house': true, 'Pack the books': true });
  });
});
