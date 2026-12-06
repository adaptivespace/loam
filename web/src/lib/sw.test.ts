import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it, vi } from 'vitest';

// The service worker (ADR 0053), public/sw.js as it is, run with a fake `self`, caches and network: which requests
// it answers and from where, what it gets when the network fails, what it precaches and which caches it drops. The build
// fills in BUILD and FILES (vite.config.ts); here build b2, with three files. loam-b1 is an older build's cache, holding
// the same paths: the worker must never answer from it.
const ORIGIN = 'https://loam.example';
const FILES = ['/', '/assets/index-abc.js', '/theme.js'];
type Event = {
  request?: { url: string; mode: string; method: string };
  respondWith?: (r: Promise<Response>) => void;
  waitUntil?: (p: Promise<unknown>) => void;
};
const CACHES: Record<string, Record<string, string>> = {
  'loam-b1': { '/': 'b1 shell', '/assets/index-abc.js': 'b1 js', '/theme.js': 'b1 theme' },
  'loam-b2': { '/': 'shell', '/assets/index-abc.js': 'cached js', '/theme.js': 'cached theme' },
};

/** A Request as far as the worker reads one, with a relative address, as a browser allows and Node doesn't. */
class FakeRequest {
  constructor(readonly url: string, readonly init: RequestInit = {}) {}
}

function worker(network: () => Promise<Response> = async () => new Response('network'), caches: object = {}) {
  const on: Record<string, (event: Event) => void> = {};
  const match = async (key: string, { cacheName }: { cacheName?: string } = {}) => {
    const body = (cacheName ? [CACHES[cacheName] ?? {}] : Object.values(CACHES)).find((c) => key in c)?.[key];
    return body === undefined ? undefined : new Response(body);
  };
  const source = readFileSync(new URL('../../public/sw.js', import.meta.url), 'utf8')
    .replace("const BUILD = 'dev';", "const BUILD = 'b2';")
    .replace('const FILES = [];', `const FILES = ${JSON.stringify(FILES)};`);
  runInNewContext(source, {
    self: { addEventListener: (type: string, fn: (event: Event) => void) => (on[type] = fn), location: { origin: ORIGIN } },
    caches: { match, ...caches },
    fetch: network, URL, Request: FakeRequest, Response,
  });
  /** What the worker answers `path` with, or undefined when it leaves it to the network. */
  const fetch = (path: string, mode = 'cors', method = 'GET') => {
    let answer: Promise<Response> | undefined;
    on.fetch({ request: { url: new URL(path, ORIGIN).href, mode, method }, respondWith: (r) => (answer = r) });
    return answer;
  };
  return { fetch, on };
}

const offline = async (): Promise<Response> => { throw new TypeError('Failed to fetch'); };

describe('the service worker', () => {
  const { fetch } = worker();

  it.each(['/ui/api/me', '/ui/api', '/api/v1/goals', '/api', '/feeds/abc.ics', '/feeds', '/health', '/s/token', '/s', '/s/share.css', '/mcp'])(
    'never answers the server’s own %s, not even as a page load',
    (path) => {
      expect(fetch(path)).toBeUndefined();
      expect(fetch(path, 'navigate')).toBeUndefined();
    },
  );

  it.each(['/', '/reader/save?text=x', '/setup', '/settings', '/apis', '/healthy', '/sw'])('answers a page load of %s', (path) => {
    expect(fetch(path, 'navigate')).toBeDefined();
  });

  it('answers a hashed file from its own build’s cache, and nothing that isn’t the build’s', async () => {
    expect(await (await fetch('/assets/index-abc.js'))!.text()).toBe('cached js');
    expect(fetch('/assets/other.js')).toBeUndefined();
    expect(fetch('/', 'navigate', 'POST')).toBeUndefined();
    expect(fetch('https://elsewhere.example/', 'navigate')).toBeUndefined();
  });

  it('a file without a hash is the network’s, a newer build’s, else its own build’s copy: never index.html', async () => {
    const theme = async (network: () => Promise<Response>) => (await worker(network).fetch('/theme.js'))!.text();
    expect(await theme(async () => new Response('b3 theme'))).toBe('b3 theme');
    expect(await theme(offline)).toBe('cached theme');
    expect(await theme(async () => new Response('bad gateway', { status: 502 }))).toBe('cached theme');
  });

  it('a page load is the network’s, else its build’s index.html: offline and on a 5xx, never on a 4xx', async () => {
    const body = async (network: () => Promise<Response>) => (await worker(network).fetch('/reader', 'navigate'))!.text();
    expect(await body(async () => new Response('network'))).toBe('network');
    expect(await body(async () => new Response('not found', { status: 404 }))).toBe('not found');
    expect(await body(async () => new Response('bad gateway', { status: 502 }))).toBe('shell');
    expect(await body(offline)).toBe('shell');
  });

  it('installing, it precaches every file of its build into its own cache, from the server past the HTTP cache', async () => {
    const added: Record<string, FakeRequest[]> = {};
    const { on } = worker(undefined, { open: async (name: string) => ({ addAll: async (r: FakeRequest[]) => void (added[name] = r) }) });
    let done: Promise<unknown> | undefined;
    on.install({ waitUntil: (p) => (done = p) });
    await done;
    expect(Object.keys(added)).toEqual(['loam-b2']);
    expect(added['loam-b2'].map((r) => [r.url, r.init.cache])).toEqual(FILES.map((f) => [f, 'reload']));
  });

  it('activating, it drops the older builds’ caches and keeps its own', async () => {
    const deleted: string[] = [];
    const { on } = worker(undefined, { keys: async () => ['loam-b1', 'loam-b2', 'other'], delete: async (k: string) => deleted.push(k) });
    let done: Promise<unknown> | undefined;
    on.activate({ waitUntil: (p) => (done = p) });
    await done;
    expect(deleted).toEqual(['loam-b1']);
  });
});

// Background Sync (ADR 0057): the worker's replay of the page's outbox, `drain`, with a fake outbox and a fake
// server: the page's rules (outbox.svelte.ts), with loam closed.
describe('the service worker’s Background Sync', () => {
  type Row = { seq: number; goal: string; method: string; path: string; body?: Record<string, unknown>; failed?: { status: number; message: string } };
  type Answer = { status: number; ok: boolean; data: Record<string, unknown> };
  const answer = (status: number, data: Record<string, unknown> = {}): Answer => ({ status, ok: status < 300, data });
  const refused = (status: number, code: string, message = code) => answer(status, { error: { code, message } });

  function context(extra: object = {}) {
    const on: Record<string, (event: object) => void> = {};
    const ctx: Record<string, unknown> = {
      self: { addEventListener: (type: string, fn: (event: object) => void) => (on[type] = fn), location: { origin: ORIGIN } },
      caches: {}, URL, Response, ...extra,
    };
    runInNewContext(readFileSync(new URL('../../public/sw.js', import.meta.url), 'utf8'), ctx);
    return { on, drain: ctx.drain as (box: object, send: (...a: unknown[]) => Promise<Answer>) => Promise<void> };
  }

  /** The outbox's rows, and a server answering each request with `reply` (and the nth GET /me with `me`, else a token);
   *  what was sent, and with which token, and what a wipe deleted and told the tabs. Its deletes end as `deleted`
   *  resolves: done, or blocked by a page that won't let go. */
  type Deleted = 'onsuccess' | 'onblocked';
  function run(rows: Row[], reply: (method: string, path: string, token?: string) => Answer | Error, me?: (n: number) => Answer | Error, deleted: Promise<Deleted> = Promise.resolve('onsuccess')) {
    const kept = new Map(rows.map((r) => [r.seq, r]));
    const sent: string[] = [];
    let tokens = 0;
    const box = { rows: async () => [...kept.values()], put: async (r: Row) => void kept.set(r.seq, r), del: async (seq: number) => void kept.delete(seq) };
    const send = async (method: unknown, path: unknown, _body: unknown, token: unknown) => {
      if (path === '/me') tokens++;
      sent.push(path === '/me' ? 'GET /me' : `${method} ${path} ${token}`);
      const a = path === '/me' ? (me?.(tokens) ?? answer(200, { csrf_token: `t${tokens}` })) : reply(method as string, path as string, token as string);
      if (a instanceof Error) throw a;
      return a;
    };
    const wiped: string[] = [];
    const wipes = {
      indexedDB: {
        deleteDatabase: (name: string) => {
          wiped.push(name);
          const req: Partial<Record<Deleted, () => void>> = {};
          void deleted.then((end) => req[end]?.());
          return req;
        },
      },
      BroadcastChannel: class { constructor(private name: string) {} postMessage(m: string) { wiped.push(`${this.name}: ${m}`); } },
    };
    return { done: context(wipes).drain(box, send), kept, sent, wiped };
  }
  const tick = (seq: number, goal: string, over: Partial<Row> = {}): Row => ({ seq, goal, method: 'PATCH', path: `/goals/${goal}`, body: { done_date: '2026-11-25' }, ...over });
  const capture = (seq: number, goal: string, parent: string | null): Row => ({ seq, goal, method: 'POST', path: '/goals', body: { id: goal, parent_id: parent } });

  it('reads a fresh token, then sends in order and takes each off as the server has it', async () => {
    const { done, kept, sent } = run([tick(1, 'a'), capture(2, 'b', null), tick(3, 'b')], (_, path) => answer(path === '/goals' ? 201 : 200));
    await done;
    expect(sent).toEqual(['GET /me', 'PATCH /goals/a t1', 'POST /goals t1', 'PATCH /goals/b t1']);
    expect(kept.size).toBe(0);
  });

  it('reads nothing when nothing is to be sent', async () => {
    const { done, sent } = run([tick(1, 'a', { failed: { status: 404, message: 'gone' } }), tick(2, 'a')], () => answer(200));
    await done;
    expect(sent).toEqual([]);
  });

  it.each([
    ['no answer', () => new TypeError('Failed to fetch')],
    ['a gateway’s 502', () => answer(502)],
    ['loam’s own 503', () => refused(503, 'secrets_unavailable')],
  ])('on %s it stops and throws, so the browser tries again; what was sent is off, the rest stays', async (_, fail) => {
    const { done, kept, sent } = run([tick(1, 'a'), tick(2, 'b'), tick(3, 'c')], (_m, path) => (path === '/goals/b' ? fail() : answer(200)));
    await expect(done).rejects.toThrow();
    expect(sent).toEqual(['GET /me', 'PATCH /goals/a t1', 'PATCH /goals/b t1']);
    expect([...kept.keys()]).toEqual([2, 3]);
  });

  it('stops on 401, without throwing: the page asks for the login', async () => {
    const { done, kept, sent, wiped } = run([tick(1, 'a'), tick(2, 'b')], () => refused(401, 'unauthenticated'));
    await done;
    expect(sent).toEqual(['GET /me', 'PATCH /goals/a t1']);
    expect(kept.size).toBe(2);
    expect(wiped).toEqual([]);
  });

  const revoked = () => refused(401, 'session_revoked');
  /** The first /me a token, every later one `then`: the read that confirms a revoke. */
  const confirm = (then: () => Answer | Error) => (n: number) => (n === 1 ? answer(200, { csrf_token: 't1' }) : then());

  it('on a revoked session, at its token or at a write, stops, reads /me to be sure, wipes both databases and tells the tabs', async () => {
    const all = ['loam-offline', 'titan-drafts', 'loam-wipe: wiped'];
    const atWrite = run([tick(1, 'a'), tick(2, 'b')], revoked, confirm(revoked));
    await atWrite.done;
    expect(atWrite.sent).toEqual(['GET /me', 'PATCH /goals/a t1', 'GET /me']);
    expect(atWrite.wiped).toEqual(all);
    const atToken = run([tick(1, 'a')], () => answer(200), revoked);
    await atToken.done;
    expect(atToken.sent).toEqual(['GET /me', 'GET /me']);
    expect(atToken.wiped).toEqual(all);
    const noAnswer = run([tick(1, 'a')], revoked, confirm(() => new TypeError('Failed to fetch'))); // or past its 10 s
    await noAnswer.done;
    expect(noAnswer.wiped).toEqual(all); // gone, the safe side
  });

  it('wipes nothing when the revoke came late: the session read now is valid, a login since', async () => {
    const { done, kept, sent, wiped } = run([tick(1, 'a'), tick(2, 'b')], revoked);
    await done;
    expect(sent).toEqual(['GET /me', 'PATCH /goals/a t1', 'GET /me']);
    expect(kept.size).toBe(2); // sent by the page, under the new session
    expect(wiped).toEqual([]);
  });

  it('waits for its deletes, so the sync’s waitUntil keeps the worker alive until they finish', async () => {
    let finish!: (end: Deleted) => void;
    const { done, wiped } = run([tick(1, 'a')], revoked, confirm(revoked), new Promise((r) => (finish = r)));
    let settled = false;
    void done.then(() => (settled = true));
    await vi.waitFor(() => expect(wiped).toContain('loam-wipe: wiped'));
    await new Promise((r) => setTimeout(r));
    expect(settled).toBe(false);
    finish('onsuccess');
    await done;
  });

  it('settles on a delete blocked by a page that won’t let go (an older build’s), never holding the outbox’s lock', async () => {
    const { done, wiped } = run([tick(1, 'a')], revoked, confirm(revoked), Promise.resolve('onblocked'));
    await done;
    expect(wiped).toEqual(['loam-offline', 'titan-drafts', 'loam-wipe: wiped']);
  });

  it('on 403 csrf reads a fresh token and sends once more; a second goes to “Couldn’t sync”', async () => {
    const once = run([tick(1, 'a')], (_m, _p, token) => (token === 't1' ? refused(403, 'csrf') : answer(200)));
    await once.done;
    expect(once.sent).toEqual(['GET /me', 'PATCH /goals/a t1', 'GET /me', 'PATCH /goals/a t2']);
    expect(once.kept.size).toBe(0);
    const twice = run([tick(1, 'a')], () => refused(403, 'csrf', 'Missing or invalid CSRF token'));
    await twice.done;
    expect(twice.kept.get(1)?.failed).toEqual({ status: 403, message: 'Missing or invalid CSRF token' });
  });

  it('marks a refused write for “Couldn’t sync”; later writes to its goal and captures under it wait, others go', async () => {
    const rows = [tick(1, 'gone'), tick(2, 'gone'), capture(3, 'sub', 'gone'), tick(4, 'sub'), tick(5, 'other')];
    const { done, kept, sent } = run(rows, (_m, path) => (path === '/goals/gone' ? refused(404, 'not_found', 'Goal gone not found') : answer(200)));
    await done;
    expect(sent).toEqual(['GET /me', 'PATCH /goals/gone t1', 'PATCH /goals/other t1']);
    expect(kept.get(1)?.failed).toEqual({ status: 404, message: 'Goal gone not found' });
    expect([...kept.keys()]).toEqual([1, 2, 3, 4]);
  });

  it.each([1, 3])('sends nothing from a database at version %i, whose rows it may not know: the page sends them', async (version) => {
    const closed: number[] = [];
    const req: Record<string, unknown> = {};
    const locks = { request: async () => { throw new Error('never sent: no lock taken'); } };
    const { on } = context({ indexedDB: { open: () => req }, navigator: { locks } });
    let waited: Promise<unknown> | undefined;
    on.sync({ tag: 'loam-outbox', waitUntil: (p: Promise<unknown>) => (waited = p) });
    req.result = { version, close: () => closed.push(version) };
    (req.onsuccess as () => void)();
    await expect(waited).resolves.toBeUndefined();
    expect(closed).toEqual([version]);
  });

  it('answers only its own sync, and never creates the database a logout deleted', async () => {
    const aborted: string[] = [];
    const req: Record<string, unknown> = { transaction: { abort: () => aborted.push('upgrade') } };
    const { on } = context({ indexedDB: { open: () => req }, navigator: {} });
    let waited: Promise<unknown> | undefined;
    on.sync({ tag: 'other', waitUntil: (p: Promise<unknown>) => (waited = p) });
    expect(waited).toBeUndefined();
    on.sync({ tag: 'loam-outbox', waitUntil: (p: Promise<unknown>) => (waited = p) });
    (req.onupgradeneeded as () => void)(); // there was none: the open would make it
    (req.onerror as () => void)(); // the upgrade aborted
    await expect(waited).resolves.toBeUndefined();
    expect(aborted).toEqual(['upgrade']);
  });
});
