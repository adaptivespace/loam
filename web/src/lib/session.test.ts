// The wipe (ADR 0058): a session the server says was revoked wipes this browser instead of waiting for a login;
// another tab's wipe is obeyed here; a logout made offline ends its session on the server once it can be told.
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import { api, onUnauthorized } from './api';
import { adoptNewSession, endSession, loadMe, logOut, onWiped } from './session.svelte';

type Sent = { method: string; path: string; csrf: string; signal?: AbortSignal };
const json = (status: number, data: unknown) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const refused = (status: number, code: string) => json(status, { error: { code, message: code } });
const ME = { principal: 'me', username: 'owner', csrf_token: 'old', source: '', revision: null };

let sent: Sent[];
let answer: (s: Sent) => Response | Error | Promise<Response>;
let wiped: Mock<() => void>;
let reauth: Mock<() => Promise<void>>;

beforeEach(() => {
  sent = [];
  answer = () => json(200, ME);
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const s = { method: init.method ?? 'GET', path: url.replace('/ui/api', ''), csrf: (init.headers as Record<string, string> | undefined)?.['X-CSRF-Token'] ?? '', signal: init.signal ?? undefined };
    sent.push(s);
    const a = await answer(s);
    if (a instanceof Error) throw a;
    return a;
  }));
  const kept = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
  wiped = vi.fn();
  onWiped(wiped);
  reauth = vi.fn(async () => {});
  onUnauthorized(reauth);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  onUnauthorized(null);
});

describe('a revoked session', () => {
  it('wipes this browser, never waits for a login, and fails the request', async () => {
    answer = () => refused(401, 'session_revoked');
    await expect(api.get('/goals')).rejects.toMatchObject({ status: 401, code: 'session_revoked' });
    expect(wiped).toHaveBeenCalledOnce();
    expect(reauth).not.toHaveBeenCalled();
    expect(sent.map((s) => s.path)).toEqual(['/goals', '/me']); // not sent again; the session read once, to be sure
  });

  it('wipes nothing when it came late: the session read now is valid (a login since, a frozen tab waking)', async () => {
    answer = (s) => (s.path === '/me' ? json(200, ME) : refused(401, 'session_revoked'));
    await expect(api.get('/goals')).rejects.toMatchObject({ status: 401, code: 'session_revoked' });
    expect(wiped).not.toHaveBeenCalled();
    expect(sent.map((s) => s.path)).toEqual(['/goals', '/me']);
  });

  it('counts no answer to its own read within 10 s as gone, and wipes; the request’s own limit stops meanwhile', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    answer = (s) => (s.path === '/me'
      ? new Promise((_, fail) => s.signal?.addEventListener('abort', () => fail(s.signal!.reason)))
      : refused(401, 'session_revoked'));
    const failing = expect(api.get('/goals', { timeout: 10_000 })).rejects.toMatchObject({ status: 401, code: 'session_revoked' });
    await vi.advanceTimersByTimeAsync(9_999);
    expect(sent.map((s) => s.path)).toEqual(['/goals', '/me']);
    expect(wiped).not.toHaveBeenCalled(); // still waiting on /me
    await vi.advanceTimersByTimeAsync(1);
    await failing;
    expect(wiped).toHaveBeenCalledOnce();
    expect(sent[0].signal?.aborted).toBe(false); // an outbox send's 10 s never cut the revoke's answer
  });

  it('only expired waits for the login, as before, and wipes nothing', async () => {
    answer = () => refused(401, 'unauthenticated');
    await expect(api.get('/goals')).rejects.toMatchObject({ status: 401 });
    expect(reauth).toHaveBeenCalledOnce();
    expect(wiped).not.toHaveBeenCalled();
  });
});

describe('another tab’s wipe', () => {
  it('is obeyed here, and a session read on its way across it is never adopted', async () => {
    let reply!: (r: Response) => void;
    answer = () => new Promise((r) => (reply = r));
    const reading = loadMe();
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    const other = new BroadcastChannel('loam-wipe'); // another tab's
    other.postMessage('wiped');
    other.close();
    await vi.waitFor(() => expect(wiped).toHaveBeenCalledOnce());
    reply(json(200, ME));
    await expect(reading).rejects.toMatchObject({ code: 'logged_out' });
  });
});

describe('a logout', () => {
  it('wipes at once, then ends the session on the server with its own token', async () => {
    answer = (s) => (s.path === '/me' ? json(200, { ...ME, csrf_token: 'its own' }) : new Response(null, { status: 204 }));
    await logOut();
    expect(wiped).toHaveBeenCalledOnce();
    expect(sent.map((s) => `${s.method} ${s.path}`)).toEqual(['GET /me', 'POST /auth/logout']);
    expect(sent[1].csrf).toBe('its own');
    expect(await endSession()).toBe(true); // nothing left to end
    expect(sent).toHaveLength(2);
  });

  it('made offline, ends the session at the next try that reaches the server; one that had ended counts as ended', async () => {
    answer = () => new TypeError('Failed to fetch');
    await logOut();
    expect(wiped).toHaveBeenCalledOnce();
    expect(await endSession()).toBe(false); // still offline: the next launch tries again
    answer = () => refused(503, 'secrets_unavailable');
    expect(await endSession()).toBe(false); // loam's own 5xx: not told either
    answer = (s) => (s.path === '/me' ? json(200, ME) : new Response(null, { status: 204 }));
    sent = [];
    expect(await endSession()).toBe(true);
    expect(sent.map((s) => `${s.method} ${s.path}`)).toEqual(['GET /me', 'POST /auth/logout']);

    answer = () => new TypeError('Failed to fetch');
    await logOut();
    answer = () => refused(401, 'unauthenticated'); // expired meanwhile: nothing to end
    expect(await endSession()).toBe(true);
    sent = [];
    expect(await endSession()).toBe(true);
    expect(sent).toEqual([]);
  });

  it('made offline, never ends a session a login made while its token was being read', async () => {
    answer = () => new TypeError('Failed to fetch');
    await logOut();
    let reply!: (r: Response) => void;
    answer = () => new Promise((r) => (reply = r));
    sent = [];
    const ending = endSession();
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    localStorage.removeItem('loam.logout'); // as adoptNewSession does, the login's cookie in place
    reply(json(200, { ...ME, csrf_token: 'the new session' }));
    expect(await ending).toBe(true);
    expect(sent.map((s) => `${s.method} ${s.path}`)).toEqual(['GET /me']); // no logout
  });

  it('made offline, is no longer this browser’s to send once a login replaced its cookie', async () => {
    answer = () => new TypeError('Failed to fetch');
    await logOut();
    answer = () => json(200, { ...ME, csrf_token: 'new' });
    await adoptNewSession();
    sent = [];
    expect(await endSession()).toBe(true);
    expect(sent).toEqual([]); // the new session stays
  });
});

describe('the drafts after a wipe', () => {
  it('stay in memory only, never on disk, until a session is read again', async () => {
    vi.resetModules(); // a drafts module of its own, with this test's IndexedDB
    const opened: string[] = [];
    vi.stubGlobal('indexedDB', {
      open: (name: string) => (opened.push(name), {}), // never answers: only whether it's asked counts
      deleteDatabase: () => {
        const req: { onsuccess?: () => void } = {};
        queueMicrotask(() => req.onsuccess?.());
        return req;
      },
    });
    const { drafts } = await import('./drafts');
    const draft = { key: '1:a.md', text: 'typed as the tab went to the login', etag: 'e', base: '', at: '' };
    await drafts.wipe();
    await drafts.put(draft); // an editor leaving as its page goes to the login
    expect(await drafts.get(draft.key)).toEqual(draft); // kept in this page
    expect(opened).toEqual([]); // and nowhere else
    drafts.resume();
    void drafts.put(draft);
    expect(opened).toEqual(['titan-drafts']);
  });
});
