// The only place that talks HTTP. Adds the CSRF header, tracks connectivity, and on 401 waits for
// the re-login modal and then retries the request once; on a 401 session_revoked, the session was ended on purpose
// (Settings → Sign-in and devices on another device, a lost phone): this browser deletes what it keeps of yours instead.
// A write refused for its CSRF token (403 csrf: another tab of this browser logged in, or changed the password, and the
// session's token with it) reads the session's token afresh and is sent once more: the gate refused it before any route
// ran, so it can't be done twice. One retry per request, of either kind; none under /auth/.
//
// Offline is one error, HttpError status 0 (ADR 0057): no answer at all, a request past its `timeout`, or a
// gateway's 5xx (Cloudflare's or Caddy's 502/503/504/52x/530 with loam stopped or the tunnel down). loam's own 5xx
// say what went wrong in their body, and stay the server's answer.

import { connection } from './connection.svelte';

export class HttpError extends Error {
  /** `body`: the whole answer, for one that says more than its error (a stale note's 412 has the note as it is now). */
  constructor(public status: number, public code: string, message: string, public body?: Record<string, unknown>) {
    super(message);
  }
}

let csrf = '';
export const setCsrf = (token: string) => (csrf = token);

type Reauth = () => Promise<void>;
let reauth: Reauth | null = null;
/** The session-expired modal registers here; requests that get a 401 wait for it, then retry once. */
export const onUnauthorized = (fn: Reauth | null) => (reauth = fn);

let revoked: () => Promise<void> = async () => {};
/** The wipe registers here (session.svelte.ts): a request answered 401 session_revoked waits for it, then fails. */
export const onRevoked = (fn: () => Promise<void>) => (revoked = fn);

let refresh: (opts: RequestOptions) => Promise<unknown> = async () => {};
/** The session read registers here (session.svelte.ts's loadMe): a write answered 403 csrf waits for it, then retries once. */
export const onStaleCsrf = (fn: (opts: RequestOptions) => Promise<unknown>) => (refresh = fn);

/** `keepalive`: the request outlives the page, sent as it closes (a form's last save); its body at most 64 KB.
 *  `timeout`: ms before it counts as offline (the outbox's 10 s, for one bar of signal); none by default, as a
 *  model's answer or an upload may take longer. */
export type RequestOptions = { keepalive?: boolean; timeout?: number };

/** A gateway's answer, not loam's: the statuses Cloudflare and Caddy give when loam is stopped or can't be reached. */
export const gateway = (status: number) => [502, 503, 504, 530].includes(status) || (status >= 520 && status <= 527);
const OFFLINE = () => new HttpError(0, 'offline', 'Server unreachable');

/** A request's time limit (`timeout`), over its answer's body too; one per attempt, so a re-login's wait isn't counted. */
export function deadline(ms?: number): { signal?: AbortSignal; clear: () => void } {
  if (!ms) return { clear: () => {} };
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  return { signal: ctl.signal, clear: () => clearTimeout(timer) };
}
/** A body cut off by the time limit (or the page going): no answer, as for the request itself. */
const cut = (err: unknown) => err instanceof DOMException && (err.name === 'AbortError' || err.name === 'TimeoutError');

async function send(method: string, path: string, body?: unknown, opts: RequestOptions = {}, signal?: AbortSignal): Promise<Response> {
  const form = body instanceof FormData; // an upload: the browser sets its multipart Content-Type
  try {
    const res = await fetch(`/ui/api${path}`, {
      method,
      credentials: 'same-origin',
      ...(opts.keepalive ? { keepalive: true } : {}),
      ...(signal ? { signal } : {}),
      headers: { ...(body === undefined || form ? {} : { 'Content-Type': 'application/json' }), ...(method === 'GET' ? {} : { 'X-CSRF-Token': csrf }) },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    });
    if (!gateway(res.status)) connection.online = true; // a gateway's is decided by its body (request)
    return res;
  } catch {
    connection.online = false;
    throw OFFLINE();
  }
}

export async function request<T>(method: string, path: string, body?: unknown, opts: RequestOptions = {}): Promise<T> {
  let limit = deadline(opts.timeout);
  try {
    let res = await send(method, path, body, opts, limit.signal);
    if (res.status === 401 && (await res.clone().json().catch(() => ({})))?.error?.code === 'session_revoked') {
      limit.clear(); // the check has its own; this one would cut the answer's body while it waits
      await revoked();
    } else if (res.status === 401 && reauth && !path.startsWith('/auth/')) {
      limit.clear();
      await reauth();
      limit = deadline(opts.timeout);
      res = await send(method, path, body, opts, limit.signal);
    } else if (res.status === 403 && method !== 'GET' && !path.startsWith('/auth/')
      && (await res.clone().json().catch(() => ({})))?.error?.code === 'csrf') {
      limit.clear();
      await refresh({ timeout: opts.timeout });
      limit = deadline(opts.timeout);
      res = await send(method, path, body, opts, limit.signal);
    }
    if (res.status === 204) return undefined as T;
    const data = await res.json().catch((err: unknown) => {
      if (!cut(err)) return {};
      connection.online = false;
      throw OFFLINE();
    });
    if (gateway(res.status)) {
      connection.online = !!data?.error?.code; // loam's own 503 says what went wrong; a gateway's error page doesn't
      if (!connection.online) throw OFFLINE();
    }
    if (!res.ok) {
      const err = data?.error ?? {};
      throw new HttpError(res.status, err.code ?? 'error', err.message ?? res.statusText, data);
    }
    return data as T;
  } finally {
    limit.clear();
  }
}

/** A request that outlives the page (sent as it closes: a delete whose Undo time hadn't run out). Its answer is never read. */
export function beacon(method: string, path: string) {
  try {
    void fetch(`/ui/api${path}`, { method, keepalive: true, credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf } }).catch(() => {});
  } catch {
    // the page is going: nothing more to do
  }
}

export const api = {
  get: <T>(path: string, opts?: RequestOptions) => request<T>('GET', path, undefined, opts),
  post: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>('POST', path, body ?? {}, opts),
  patch: <T>(path: string, body: unknown, opts?: RequestOptions) => request<T>('PATCH', path, body, opts),
  put: <T>(path: string, body: unknown) => request<T>('PUT', path, body),
  del: <T = void>(path: string, body?: unknown) => request<T>('DELETE', path, body), // a body: a removal's 6-digit code, never in the URL
  upload: <T>(path: string, form: FormData) => request<T>('POST', path, form),
};
