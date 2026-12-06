// api.ts: a write refused for its CSRF token (403 csrf: another tab logged in, or changed the password) reads the
// session's token afresh and is sent once more; never twice, never for /auth/, never after a re-login's retry.
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import { api, HttpError, onStaleCsrf, onUnauthorized, setCsrf } from './api';

const json = (status: number, data: unknown) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const refused = (status: number, code: string) => json(status, { error: { code, message: code } });

let sent: string[]; // the CSRF token of each request, in order
let answer: (csrf: string, n: number) => Response;
let refresh: Mock<() => Promise<void>>;

beforeEach(() => {
  sent = [];
  setCsrf('stale');
  refresh = vi.fn(async () => void setCsrf('fresh'));
  onStaleCsrf(refresh);
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
    const csrf = (init.headers as Record<string, string>)['X-CSRF-Token'];
    sent.push(csrf);
    return answer(csrf, sent.length);
  }));
});

afterEach(() => {
  onUnauthorized(null);
  vi.unstubAllGlobals();
});

describe('a write refused for its CSRF token', () => {
  it('reads a fresh token and is sent once more, with it', async () => {
    answer = (csrf) => (csrf === 'fresh' ? json(200, { ok: true }) : refused(403, 'csrf'));
    expect(await api.post('/goals', { title: 'a' })).toEqual({ ok: true });
    expect(sent).toEqual(['stale', 'fresh']);
    expect(refresh).toHaveBeenCalledOnce();
  });

  it('refused again, fails: no second retry', async () => {
    answer = () => refused(403, 'csrf');
    await expect(api.patch('/goals/a', {})).rejects.toMatchObject({ status: 403, code: 'csrf' });
    expect(sent).toEqual(['stale', 'fresh']);
    expect(refresh).toHaveBeenCalledOnce();
  });

  it('under /auth/, fails at once: a password, a code or a login is never sent twice', async () => {
    answer = () => refused(403, 'csrf');
    await expect(api.post('/auth/password', {})).rejects.toBeInstanceOf(HttpError);
    expect(sent).toEqual(['stale']);
    expect(refresh).not.toHaveBeenCalled();
  });

  it('after a re-login’s retry, fails: one retry per request', async () => {
    onUnauthorized(async () => {});
    answer = (_csrf, n) => (n === 1 ? refused(401, 'unauthenticated') : refused(403, 'csrf'));
    await expect(api.post('/goals', {})).rejects.toMatchObject({ status: 403, code: 'csrf' });
    expect(sent).toHaveLength(2);
    expect(refresh).not.toHaveBeenCalled();
  });

  it('any other 403 is not retried', async () => {
    answer = () => refused(403, 'origin');
    await expect(api.del('/goals/a')).rejects.toMatchObject({ status: 403, code: 'origin' });
    expect(sent).toHaveLength(1);
    expect(refresh).not.toHaveBeenCalled();
  });
});
