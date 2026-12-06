// The outbox (ADR 0057): kept before it's sent, sent in order one at a time, kept across a reload, and each kind of
// answer handled: offline (no answer, a timeout, a gateway's 5xx) waits and tries again, 401 waits for
// a login, 403 csrf takes a fresh token and tries once more, any other 4xx goes to "Couldn't sync".
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import { onStaleCsrf, setCsrf } from './api';
import { connection } from './connection.svelte';
import { ELSEWHERE, Outbox, Unsynced, type Disk, type Draft, type Entry } from './outbox.svelte';
import { GoalStore, type Goal, type Transport } from './store.svelte';
import { toasts } from './toasts.svelte';
import { ulid } from './ulid';

/** IndexedDB’s outbox store as the outbox uses it, structured clone included: rows by an increasing key, kept across "reloads" (a new Outbox). */
class FakeDisk implements Disk {
  rows = new Map<number, object>();
  private last = 0;
  queued = async <T>() => [...this.rows.entries()].sort(([a], [b]) => a - b).map(([, r]) => r as T);
  queue = async (row: object) => {
    try {
      const copy = structuredClone(row); // as IndexedDB: the board's reactive proxies can't be stored
      const seq = (row as { seq?: number }).seq ?? ++this.last;
      this.rows.set(seq, { ...copy, seq });
      return seq;
    } catch {
      return undefined; // as offline.ts's tx: refused
    }
  };
  holds = async (seq: number) => this.rows.has(seq);
  unqueue = async (...seqs: number[]) => void seqs.forEach((s) => this.rows.delete(s));
}

type Sent = { method: string; path: string; body: unknown; csrf: string; signal: boolean };
type Answer = Response | Error | Promise<Response>;
const json = (status: number, data: unknown) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const refused = (status: number, code: string, message = code) => json(status, { error: { code, message } });

let disk: FakeDisk;
let sent: Sent[];
let answer: (s: Sent) => Answer;
let token: Mock<() => Promise<void>>;
let box: Outbox;

beforeEach(() => {
  disk = new FakeDisk();
  sent = [];
  answer = (s) => json(200, { id: s.path, ok: true });
  token = vi.fn(async () => void setCsrf('fresh'));
  onStaleCsrf(() => token()); // api.ts's read of a fresh token on a 403 csrf: the same session read as the outbox's
  setCsrf('first');
  connection.online = true;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const s: Sent = { method: init.method!, path: url.replace('/ui/api', ''), body: init.body ? JSON.parse(init.body as string) : undefined,
      csrf: (init.headers as Record<string, string>)['X-CSRF-Token'], signal: !!init.signal };
    sent.push(s);
    const a = await answer(s);
    if (a instanceof Error) throw a;
    return a;
  }));
  box = new Outbox(disk, token);
});

afterEach(() => {
  box.reset();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const draft = (goal: string, over: Partial<Draft> = {}): Draft =>
  ({ goal, label: 'Tick', title: `Goal ${goal}`, method: 'PATCH', path: `/goals/${goal}`, body: { done_date: '2026-11-25' }, local: null, ...over });
const idle = async () => {
  for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0));
};
const paths = () => sent.map((s) => `${s.method} ${s.path}`);

describe('the outbox', () => {
  it('keeps a write on disk before it sends it, and takes it off once the server has it', async () => {
    let onDisk = 0;
    answer = (s) => ((onDisk = disk.rows.size), json(200, { id: 'a', path: s.path }));
    const reply = await box.add(draft('a'));
    expect(onDisk).toBe(1);
    expect(reply).toEqual({ id: 'a', path: '/goals/a' });
    expect(disk.rows.size).toBe(0);
    expect(box.entries).toEqual([]);
    expect(sent[0]).toMatchObject({ method: 'PATCH', body: { done_date: '2026-11-25' }, signal: true }); // with its 10 s timeout
  });

  it('reads a fresh CSRF token before its first send', async () => {
    await box.add(draft('a'));
    expect(token).toHaveBeenCalledOnce();
    expect(sent[0].csrf).toBe('fresh');
  });

  it('sends in the order made, one at a time', async () => {
    const release: (() => void)[] = [];
    answer = (s) => new Promise((ok) => release.push(() => ok(json(200, { path: s.path }))));
    const replies = ['a', 'b', 'c'].map((g) => box.add(draft(g)));
    await idle();
    expect(paths()).toEqual(['PATCH /goals/a']); // the next waits for the server's answer
    release.shift()!();
    await idle();
    expect(paths()).toEqual(['PATCH /goals/a', 'PATCH /goals/b']);
    release.shift()!();
    await idle();
    release.shift()!();
    expect(await Promise.all(replies)).toEqual(['/goals/a', '/goals/b', '/goals/c'].map((path) => ({ path })));
  });

  it('keeps what it couldn’t send across a reload, in order, and sends it when the connection returns', async () => {
    answer = () => new TypeError('Failed to fetch');
    void box.add(draft('a'));
    void box.add(draft('b', { method: 'POST', path: '/goals', label: 'Capture', body: { id: 'b', title: 'New' } }));
    await idle();
    expect(connection.online).toBe(false);
    expect(box.waiting.map((e) => e.goal)).toEqual(['a', 'b']);
    box.reset(); // the page goes; the disk stays

    answer = (s) => json(s.method === 'POST' ? 201 : 200, { path: s.path });
    sent = [];
    const again = new Outbox(disk, token);
    const kept = await again.restore(); // and sends them at once, not on the 30 s timer
    expect(kept.map(({ entry }) => entry.goal)).toEqual(['a', 'b']);
    expect(again.unsynced('b')).toBe(true);
    await idle();
    expect(paths()).toEqual(['PATCH /goals/a', 'POST /goals']);
    expect(await kept[1].sent).toEqual({ path: '/goals' });
    expect(disk.rows.size).toBe(0);
    expect(again.waiting).toEqual([]);
    again.reset();
  });

  it.each([
    ['no answer', () => new TypeError('Failed to fetch')],
    ['a timeout', () => new DOMException('The operation timed out.', 'TimeoutError')],
    ['Cloudflare’s 502', () => new Response('<html>Bad gateway</html>', { status: 502 })],
    ['Cloudflare’s 522', () => new Response('<html>Connection timed out</html>', { status: 522 })],
    ['Cloudflare’s 530', () => new Response('<html>Tunnel down</html>', { status: 530 })],
  ])('counts %s as offline: the write stays, and goes again later', async (_, fail) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    answer = fail;
    const reply = box.add(draft('a'));
    await vi.advanceTimersByTimeAsync(0);
    expect(sent).toHaveLength(1);
    expect(connection.online).toBe(false);
    expect(box.waiting).toHaveLength(1);
    expect(disk.rows.size).toBe(1);
    answer = (s) => json(200, { path: s.path });
    await vi.advanceTimersByTimeAsync(1_999);
    expect(sent).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1); // backing off: 2 s after the first failure
    expect(await reply).toEqual({ path: '/goals/a' });
    expect(connection.online).toBe(true);
  });

  it('backs off to every 30 s while the connection stays away', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    answer = () => new TypeError('Failed to fetch');
    void box.add(draft('a'));
    await vi.advanceTimersByTimeAsync(0);
    for (const wait of [2_000, 4_000, 8_000, 16_000, 30_000, 30_000]) {
      const before = sent.length;
      await vi.advanceTimersByTimeAsync(wait - 1);
      expect(sent.length).toBe(before);
      await vi.advanceTimersByTimeAsync(1);
      expect(sent.length).toBeGreaterThan(before);
    }
  });

  it('asks for Background Sync as loam goes to the background, with writes waiting, and only then', async () => {
    const register = vi.fn(async () => {});
    vi.stubGlobal('navigator', { serviceWorker: { ready: Promise.resolve({ sync: { register } }) } });
    box.hidden();
    await idle();
    expect(register).not.toHaveBeenCalled(); // nothing waits
    answer = () => new Promise(() => {}); // a send on weak signal, still out as loam goes
    void box.add(draft('a'));
    await idle();
    register.mockClear();
    box.hidden();
    await idle();
    expect(register).toHaveBeenCalledWith('loam-outbox');
  });

  it('asks for Background Sync when a send stops for want of a connection, not when it waits for a login', async () => {
    const register = vi.fn(async () => {});
    vi.stubGlobal('navigator', { serviceWorker: { ready: Promise.resolve({ sync: { register } }) } });
    answer = () => refused(401, 'unauthenticated');
    void box.add(draft('a'));
    await idle();
    expect(register).not.toHaveBeenCalled(); // the page asks for the login; the worker would stop on it too
    answer = () => new TypeError('Failed to fetch');
    await box.flush();
    await idle();
    expect(register).toHaveBeenCalledWith('loam-outbox');
  });

  it('treats loam’s own 5xx as the server’s, not as offline, and still tries again', async () => {
    answer = () => refused(503, 'secrets_unavailable');
    void box.add(draft('a'));
    await idle();
    expect(connection.online).toBe(true);
    expect(box.waiting).toHaveLength(1);
    expect(box.failed).toHaveLength(0);
  });

  it('pauses on 401 until a login, then sends', async () => {
    answer = () => refused(401, 'unauthenticated');
    const reply = box.add(draft('a'));
    await idle();
    expect(box.waiting).toHaveLength(1);
    expect(box.failed).toHaveLength(0);
    answer = (s) => json(200, { path: s.path });
    await box.flush(); // App, after the login
    expect(await reply).toEqual({ path: '/goals/a' });
    expect(token).toHaveBeenCalledTimes(2); // a fresh token after the pause
  });

  it('on 403 csrf reads a fresh token and sends once more', async () => {
    let n = 0;
    answer = (s) => (n++ === 0 ? refused(403, 'csrf') : json(200, { csrf: s.csrf }));
    setCsrf('stale');
    token.mockImplementationOnce(async () => {}).mockImplementation(async () => void setCsrf('fresh')); // the first read keeps the stale one
    expect(await box.add(draft('a'))).toEqual({ csrf: 'fresh' });
    expect(sent).toHaveLength(2);
  });

  it('a second 403 csrf goes to “Couldn’t sync”', async () => {
    answer = () => refused(403, 'csrf', 'Missing or invalid CSRF token');
    await expect(box.add(draft('a'))).rejects.toBeInstanceOf(Unsynced);
    expect(sent).toHaveLength(2);
    expect(box.failed.map((e) => e.failed)).toEqual([{ status: 403, message: 'Missing or invalid CSRF token' }]);
  });

  it('puts a refused write in “Couldn’t sync” with what the server said; later writes to its goal wait, others go', async () => {
    answer = (s) => (s.path === '/goals/gone' ? refused(404, 'not_found', 'Goal gone not found') : json(200, { path: s.path }));
    const tick = box.add(draft('gone', { title: 'Buy milk' }));
    const untick = box.add(draft('gone', { label: 'Untick', body: { done_date: null } }));
    const other = box.add(draft('b'));
    await expect(tick).rejects.toThrow('Goal gone not found');
    expect(await other).toEqual({ path: '/goals/b' });
    expect(paths()).toEqual(['PATCH /goals/gone', 'PATCH /goals/b']); // the untick waits behind the tick
    expect(box.failed).toMatchObject([{ goal: 'gone', label: 'Tick', title: 'Buy milk', failed: { status: 404, message: 'Goal gone not found' } }]);
    expect(box.waiting.map((e) => e.label)).toEqual(['Untick']);
    expect((await disk.queued<Entry>()).map((e) => [e.label, !!e.failed])).toEqual([['Tick', true], ['Untick', false]]); // kept as it is

    await box.discard(box.failed[0].seq);
    await expect(untick).rejects.toBeInstanceOf(Unsynced); // the board goes back to the server's copy
    expect(box.entries).toEqual([]);
    expect(disk.rows.size).toBe(0);
  });

  it('sends a subgoal’s capture whose parent is gone again as a top-level goal where the parent was', async () => {
    answer = (s) => ((s.body as { parent_id?: string }).parent_id ? refused(404, 'not_found', 'Goal p not found') : json(201, s.body));
    const capture = box.add(draft('s', {
      label: 'Capture', method: 'POST', path: '/goals', body: { id: 's', title: 'Step', horizon: null, date: null, parent_id: 'p' },
      slot: { horizon: 'day', date: '2026-11-25' },
    }));
    const tick = box.add(draft('s'));
    await expect(capture).rejects.toBeInstanceOf(Unsynced);
    await box.asTopLevel(box.failed[0].seq);
    await idle();
    expect(sent.at(-2)!.body).toEqual({ id: 's', title: 'Step', horizon: 'day', date: '2026-11-25', parent_id: null });
    expect(paths().at(-1)).toBe('PATCH /goals/s'); // what waited behind it follows
    expect(await tick).toEqual({ done_date: '2026-11-25' }); // the server's answer, as this fake echoes it
    expect(box.entries).toEqual([]);
  });

  it('takes a write another tab or the service worker sent as done, without sending it again', async () => {
    answer = () => new TypeError('Failed to fetch');
    const reply = box.add(draft('a'));
    await idle();
    disk.rows.clear(); // Background Sync sent it
    answer = (s) => json(200, { path: s.path });
    sent = [];
    await box.flush();
    expect(await reply).toBe(ELSEWHERE);
    expect(sent.filter((s) => s.path !== '/me')).toEqual([]);
  });

  it('still sends when the browser keeps nothing (IndexedDB refused), and says so once', async () => {
    box = new Outbox({ ...disk, queue: async () => undefined, holds: async () => undefined, unqueue: async () => undefined, queued: async () => undefined }, token);
    const before = toasts.length;
    expect(await box.add(draft('a'))).toEqual({ id: '/goals/a', ok: true });
    await box.add(draft('b'));
    expect(toasts.slice(before).map((t) => t.message)).toEqual(['Kept in this tab only: keep loam open until it syncs']);
  });

  it('gives up on a session read that hangs after 10 s, and tries again as it backs off', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    box = new Outbox(disk); // its own token read: GET /me, with the outbox's time limit
    const hang = (s: Sent, signal: AbortSignal) => new Promise<Response>((_, fail) => signal.addEventListener('abort', () => fail(new DOMException('Aborted', 'AbortError'))));
    vi.mocked(fetch).mockImplementation(async (url, init) => {
      const s: Sent = { method: init!.method!, path: String(url).replace('/ui/api', ''), body: undefined, csrf: '', signal: !!init!.signal };
      sent.push(s);
      return hang(s, init!.signal!);
    });
    void box.add(draft('a'));
    await vi.advanceTimersByTimeAsync(9_999);
    expect(paths()).toEqual(['GET /me']);
    expect(connection.online).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(connection.online).toBe(false); // given up: offline
    await vi.advanceTimersByTimeAsync(1_999);
    expect(paths()).toEqual(['GET /me']);
    await vi.advanceTimersByTimeAsync(1); // 2 s later, as the backoff says
    expect(paths()).toEqual(['GET /me', 'GET /me']);
    expect(box.waiting).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(10_000); // the second gives up too, and lets go of the lock (Node has Web Locks)
  });

  it('counts an answer whose body is cut off by the time limit as offline, not as an empty answer', async () => {
    answer = () => new Response(new ReadableStream({ start: (c) => c.error(new DOMException('Aborted', 'AbortError')) }), { status: 200 });
    const reply = vi.fn();
    void box.add(draft('a')).then(reply, () => {});
    await idle();
    expect(reply).not.toHaveBeenCalled();
    expect(box.waiting).toHaveLength(1);
    expect(connection.online).toBe(false);
  });

  it('waits at most 10 s for the board’s earlier request, then sends anyway, and what’s behind it too', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    void box.add(draft('a'), new Promise(() => {})); // an earlier request that never settles
    void box.add(draft('x'));
    await vi.advanceTimersByTimeAsync(9_999);
    expect(sent).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(paths()).toEqual(['PATCH /goals/a', 'PATCH /goals/x']);
  });

  it('never sends a write a logout took off while it waited for the board’s earlier request', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    let earlier!: () => void;
    void box.add(draft('a'), new Promise<void>((ok) => (earlier = ok)));
    await vi.advanceTimersByTimeAsync(0);
    box.reset();
    earlier();
    await vi.advanceTimersByTimeAsync(0);
    expect(sent).toEqual([]);
  });

  it('discards a subgoal’s capture with the capture it waited behind', async () => {
    answer = (s) => ((s.body as { id?: string }).id === 'p' ? refused(422, 'invalid', 'title too long') : json(201, s.body));
    const capture = (id: string, parent_id: string | null) =>
      box.add(draft(id, { label: 'Capture', method: 'POST', path: '/goals', body: { id, title: id, horizon: 'day', date: '2026-11-25', parent_id } }));
    await expect(capture('p', null)).rejects.toBeInstanceOf(Unsynced);
    const sub = capture('s', 'p');
    await idle();
    await box.discard(box.failed[0].seq);
    await expect(sub).rejects.toBeInstanceOf(Unsynced);
    expect(box.entries).toEqual([]);
    expect(disk.rows.size).toBe(0);
  });

  it('discards everything captured under it, however deep, and later writes to those too; nothing else', async () => {
    answer = (s) => ((s.body as { id?: string }).id === 'p' ? refused(422, 'invalid', 'title too long') : new TypeError('Failed to fetch'));
    const capture = (id: string, parent_id: string | null) =>
      box.add(draft(id, { label: 'Capture', method: 'POST', path: '/goals', body: { id, title: id, horizon: null, date: null, parent_id } }));
    await expect(capture('p', null)).rejects.toBeInstanceOf(Unsynced);
    const taken = [capture('s', 'p'), capture('g', 's'), box.add(draft('s')), box.add(draft('g'))];
    void box.add(draft('other'));
    await idle();
    await box.discard(box.failed[0].seq);
    for (const t of taken) await expect(t).rejects.toBeInstanceOf(Unsynced);
    expect(box.entries.map((e) => e.goal)).toEqual(['other']);
  });

  it('holds a subgoal’s capture under a capture that couldn’t sync, rather than sending it to fail', async () => {
    answer = (s) => ((s.body as { id?: string }).id === 'p' ? refused(422, 'invalid', 'title too long') : json(201, s.body));
    const capture = (id: string, parent_id: string | null) =>
      box.add(draft(id, { label: 'Capture', method: 'POST', path: '/goals', body: { id, title: id, horizon: 'day', date: '2026-11-25', parent_id } }));
    await expect(capture('p', null)).rejects.toBeInstanceOf(Unsynced);
    void capture('s', 'p');
    void capture('other', null);
    await idle();
    expect(sent.map((s) => (s.body as { id: string }).id)).toEqual(['p', 'other']);
    expect(box.waiting.map((e) => e.goal)).toEqual(['s']);
  });
});

describe('the board’s writes through the outbox', () => {
  const D = '2026-11-25';
  const goal = (over: Partial<Goal> = {}): Goal => ({
    id: ulid(), title: 'x', notes_md: '', horizon: 'day', period_start: D, period_end: D, start_time: null, end_time: null,
    color: null, done_date: null, done_auto: false, copied_from: null, tags: [], parent_id: null, parent: null, progress: { done: 0, total: 0 }, recurring: false,
    series_id: null, occurrence_date: null, recur: null, skipped: false, in_parent: null, comment_count: 0, attachment_count: 0, assignee: null, assignee_id: null, private: false, ceiling: null,
    sort_period: 1, sort_parent: 0, created_at: '', modified_at: '', created_by: 'me', modified_by: 'me', ...over,
  });
  let store: GoalStore;
  let restoring: Promise<Goal>;
  let notes: string[];
  let direct: string[];
  const known = goal({ title: 'Synced' });
  const occurrence = goal({ id: `recurrence:${ulid()}:${D}`, title: 'Daily', recurring: true, series_id: 'S', occurrence_date: D });
  // Another occurrence of the same series, and a goal of nothing to do with it.
  const other = goal({ id: `recurrence:${ulid()}:2026-11-26`, title: 'Daily', recurring: true, series_id: 'S', occurrence_date: '2026-11-26', period_start: '2026-11-26' });
  const plain = goal({ title: 'Unrelated' });

  beforeEach(() => {
    notes = [];
    direct = [];
    restoring = Promise.resolve(known);
    const t: Transport = {
      list: async () => [known, occurrence, other, plain],
      create: async () => { direct.push('create'); return goal(); },
      patch: async (id) => { direct.push(`patch ${id}`); return known; },
      move: async () => { direct.push('move'); return known; },
      remove: async () => void direct.push('remove'),
      restore: () => restoring,
      planAgain: async () => known,
      queue: (w, after) => box.add({ goal: w.id, label: w.label, title: w.title, method: w.op === 'create' ? 'POST' : w.op === 'remove' ? 'DELETE' : 'PATCH', path: w.op === 'create' ? '/goals' : `/goals/${w.id}`, body: w.body, local: w.local, slot: w.slot }, after),
      unsynced: (id) => box.unsynced(id),
    };
    store = new GoalStore(t, (m) => notes.push(m));
    answer = (s) => new TypeError('Failed to fetch');
  });

  it('offline, keeps ticks (an occurrence’s too, with the day of the tick) and captures, and refuses other writes', async () => {
    await store.load('day', D, '2026-11-26');
    connection.online = false;
    store.toggleDone(known.id, D);
    store.toggleDone(occurrence.id, D);
    const sub = store.create({ horizon: null, period_start: null, title: 'Step', parent_id: known.id });
    store.update(known.id, { title: 'Renamed' }); // a goal the server has
    store.update(sub.id, { title: 'Step one' }); // one captured offline
    await idle();
    expect(box.waiting.map((e) => [e.label, e.path, e.body])).toEqual([
      ['Tick', `/goals/${known.id}`, { done_date: D }],
      ['Tick', `/goals/${occurrence.id}`, { done_date: D, apply: 'this' }],
      ['Capture', '/goals', expect.objectContaining({ id: sub.id, title: 'Step', parent_id: known.id })],
      ['Edit', `/goals/${sub.id}`, { title: 'Step one' }],
    ]);
    expect(box.waiting[2].slot).toEqual({ horizon: 'day', date: D });
    expect((await disk.queued<Entry>()).map((e) => e.label)).toEqual(['Tick', 'Tick', 'Capture', 'Edit']); // all kept on disk
    expect(notes).toEqual(['Needs a connection']);
    expect(store.goals[known.id].title).toBe('Synced');
    expect(store.goals[known.id].done_date).toBe(D);
    expect(store.editable(known.id)).toBe(false);
    expect(store.editable(sub.id)).toBe(true);
    expect(direct).toEqual([]);
  });

  it('never lets a request stuck behind a held write stall the outbox: past 10 s, what waits on it goes anyway', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    await store.load('day', D, '2026-11-27');
    answer = (s) => (s.path === `/goals/${occurrence.id}` ? refused(404, 'not_found', 'Goal not found') : json(200, { ...plain, path: s.path }));
    store.toggleDone(occurrence.id, D); // refused: "Couldn't sync"
    await vi.advanceTimersByTimeAsync(0);
    expect(box.failed).toHaveLength(1);
    store.update(occurrence.id, { done_date: null }); // held behind it, its request pending for good
    store.update(occurrence.id, { color: '#ecce32' }); // a series edit, straight to the server, behind that held write
    store.toggleDone(other.id, D); // waits for the series edit
    store.toggleDone(plain.id, D); // behind it in the outbox
    await vi.advanceTimersByTimeAsync(9_999);
    expect(paths()).toEqual([`PATCH /goals/${occurrence.id}`]);
    await vi.advanceTimersByTimeAsync(1);
    expect(paths()).toEqual([`PATCH /goals/${occurrence.id}`, `PATCH /goals/${other.id}`, `PATCH /goals/${plain.id}`]);
    expect(box.waiting.map((e) => e.label)).toEqual(['Untick']); // only the held one waits
    expect(direct).toEqual([]); // the series edit still waits on the held untick, as it did before the outbox
  });

  it('sends a tick after the board’s own restore of the goal before it, not ahead of it', async () => {
    await store.load('day', D, '2026-11-26');
    let restored!: (g: Goal) => void;
    restoring = new Promise((ok) => (restored = ok));
    answer = (s) => json(200, { ...known, done_date: D, path: s.path });
    store.restore(known); // Undo of a delete: straight to the server, and slow
    store.toggleDone(known.id, D); // through the outbox
    await idle();
    expect(sent.filter((s) => s.method === 'PATCH')).toEqual([]); // the server would answer 404: not restored yet
    restored(known);
    await idle();
    expect(paths().filter((p) => p.startsWith('PATCH'))).toEqual([`PATCH /goals/${known.id}`]);
  });

  it('shows a write kept from before a reload until the server has it', async () => {
    let release!: (reply: unknown) => void;
    const local = { ...known, done_date: D };
    store.resume(known.id, local, new Promise((ok) => (release = ok)));
    await store.load('day', D, '2026-11-26'); // the server's copy, from before the tick reached it
    expect(store.goals[known.id].done_date).toBe(D);
    expect(store.isPending(known.id)).toBe(true);
    release({ ...local, title: 'From the server' });
    await idle();
    expect(store.goals[known.id].title).toBe('From the server');
    expect(store.isPending(known.id)).toBe(false);
  });
});
