// loam's service worker (ADR 0053): the app shell, so the installed app opens offline on its own page, not the
// browser's error. It caches the build and nothing else: no goals, no events, no API answer (an earlier change adds those, in
// IndexedDB). And Background Sync (at the end): it sends the outbox the page kept, with loam closed. Registered by
// src/main.ts in production builds only.
//
// The build fills in BUILD and FILES (vite.config.ts, appShell): an id of this build's files and this script, and every
// file in dist but the fonts' .woff (their .woff2 is what a browser with service workers reads).
// A build that changes any of them, or this script's code, changes the script, so the browser installs it as a new worker with a cache of its
// own; activating, it deletes the older builds' caches. It waits for the last page of the old build to close first, so
// an open page never loses a lazily loaded file it hasn't fetched yet; a reload still runs the new build online, as
// page loads, and files without a hash in their name, try the network first.
//
// Never delete this file: the server would answer /sw.js with index.html, the browser's update check fails on its type,
// and the installed worker stays. To retire it, ship one that calls skipWaiting(), deletes the loam- caches and calls
// self.registration.unregister() (ADR 0053).
const BUILD = 'dev';
const FILES = [];
const CACHE = `loam-${BUILD}`;
// The server's own paths: never answered here, so their requests go to the network as if there were no worker.
const SERVER_ONLY = /^\/(ui\/api|api|feeds|health|s|mcp)(\/|$)/;

self.addEventListener('install', (event) => {
  // `reload`: from the server, past the HTTP cache, so a file without a hash in its name (theme.js) is this build's.
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(FILES.map((f) => new Request(f, { cache: 'reload' })))));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith('loam-') && k !== CACHE).map((k) => caches.delete(k)))));
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || SERVER_ONLY.test(url.pathname)) return;
  if (request.mode === 'navigate') event.respondWith(fresh(request, '/'));
  else if (!FILES.includes(url.pathname)) return;
  // A hashed file (/assets/) never changes under its name: the cache's copy is the server's.
  else if (url.pathname.startsWith('/assets/')) event.respondWith(cached(url.pathname).then((hit) => hit ?? fetch(request)));
  // One without a hash (theme.js, the manifest, the icons) may be a newer build's while this worker is still active, as it
  // stays until the old build's last page closes: the network's, else this build's copy.
  else event.respondWith(fresh(request, url.pathname));
});

const cached = (key) => caches.match(key, { cacheName: CACHE });

// The network's answer, else this build's copy of `fallback`: when the network fails, or answers 5xx (with loam stopped
// behind Caddy or a tunnel, the answer is their error page, not a network error). A page load's fallback is index.html,
// precached as `/`.
// staff-engineer: the cached page keeps the style nonce its CSP header and its <meta> were sent with at install (loam.app,
// loam.auth): the two still match, so the note editor's <style> works offline, but that nonce is the same on every
// offline load of this build. It guards <style> elements only (script-src has no nonce), and an offline page has no
// server content to inject one into.
async function fresh(request, fallback) {
  try {
    const res = await fetch(request);
    return res.status < 500 ? res : ((await cached(fallback)) ?? res);
  } catch (err) {
    const hit = await cached(fallback);
    if (hit) return hit;
    throw err;
  }
}

// --- Background Sync (ADR 0057) ----------------------------------------------------------------------------------
// The page keeps every tick and capture in its outbox (IndexedDB `loam-offline`, store `outbox`, src/lib/outbox.svelte.ts)
// before it sends it, and registers a sync when a send stops for want of a connection. The browser fires `sync` when the
// connection returns, loam open or not, and this sends what waits as the page would: in order, after a fresh CSRF token
// from GET /ui/api/me, as the page's own requests (same origin: the session cookie and Origin go with them).
//   - no answer, a timeout or any 5xx: it stops and throws, so the browser tries the sync again later;
//   - 401: it stops; the page asks for the login when it opens. A revoked session's (session_revoked, ADR 0058):
//     it stops and, unless a read of /me finds the session valid now (a late answer), wipes as the page would, both
//     databases, and tells every open tab, which wipes too;
//   - 403 csrf: a fresh token, and once more;
//   - any other 4xx: the row is marked as the page marks it, for "Couldn't sync", and the writes to its goal, and
//     captures under it, wait behind it.
// A row sent here is gone from the database, so the page, which checks before each send, never sends it again.
// staff-engineer: these rules are the page's (outbox.svelte.ts: deliver, sendable), written again here rather than
// shared: this is a hand-written classic worker without a build step (ADR 0053), and sharing would need one. sw.test.ts
// pins them; a change to the page's rules changes these too.
const OUTBOX_TIMEOUT = 10_000;
/** The version of `loam-offline` whose rows this worker knows (STEPS in src/lib/offline.ts): at any other, it sends
 *  nothing, and the page, which knows its own rows, sends them. */
const SCHEMA = 2;

self.addEventListener('sync', (event) => {
  if (event.tag === 'loam-outbox') event.waitUntil(replay());
});

async function replay() {
  const db = await openKept();
  if (!db) return; // nothing kept: logged out, or never used
  try {
    await navigator.locks.request('loam-outbox', () => drain(outboxOf(db), send)); // never while a page is sending
  } finally {
    db.close();
  }
}

/** Send what waits in `box`, in order, with `send`. Throws when it has to wait for the connection; returns when it's
 *  done, or stopped by a 401. */
async function drain(box, send) {
  const held = new Set();
  let token; // read once something is to be sent; null: no session
  for (const row of await box.rows()) {
    if (row.failed || held.has(row.goal) || held.has(row.body?.parent_id)) {
      held.add(row.goal);
      continue;
    }
    if (token === undefined) token = await csrf(send);
    if (token === null) return;
    let res = await send(row.method, row.path, row.body, token);
    if (res.status === 403 && res.data.error?.code === 'csrf') {
      token = await csrf(send);
      if (token === null) return;
      res = await send(row.method, row.path, row.body, token);
    }
    if (res.status === 401) return stop(res, send);
    if (res.status >= 500) throw new Error(`loam answered ${res.status}: the sync goes again later`);
    if (res.ok) await box.del(row.seq);
    else {
      await box.put({ ...row, failed: { status: res.status, message: res.data.error?.message ?? `HTTP ${res.status}` } });
      held.add(row.goal);
    }
  }
}

/** A 401: no session. A revoked one (ADR 0058) deletes what this browser keeps, as the page's wipe
 *  (session.svelte.ts), and tells the open tabs, which go to the login. As the page, it first reads /me itself: a late
 *  answer (sent with the old cookie before a login) mustn't wipe a session valid now; anything but a valid session,
 *  no answer included, counts as gone. Resolves once the deletes are done, or blocked by a page that won't let
 *  go (an older build's): the sync's waitUntil keeps the worker alive until then, never holding the outbox's lock. */
async function stop(res, send) {
  if (res.data.error?.code !== 'session_revoked') return;
  const me = await send('GET', '/me').catch(() => null);
  if (me?.ok) return;
  const gone = ['loam-offline', 'titan-drafts'].map((name) => new Promise((done) => {
    const req = indexedDB.deleteDatabase(name);
    req.onsuccess = req.onerror = req.onblocked = done;
  }));
  new BroadcastChannel('loam-wipe').postMessage('wiped');
  await Promise.all(gone);
}

/** The session's CSRF token; null when there's no session (401). */
async function csrf(send) {
  const me = await send('GET', '/me');
  if (me.status === 401) {
    await stop(me, send);
    return null;
  }
  if (!me.ok) throw new Error(`loam answered ${me.status} to /me: the sync goes again later`);
  return me.data.csrf_token;
}

/** One request as the page's api.ts sends it, within the outbox's 10 s, its answer's body included: its status and its
 *  JSON ({} for none, or a gateway's error page). Throws when no answer comes. */
async function send(method, path, body, token) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), OUTBOX_TIMEOUT);
  try {
    const res = await fetch(`/ui/api${path}`, {
      method, credentials: 'same-origin', signal: ctl.signal,
      headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...(method === 'GET' ? {} : { 'X-CSRF-Token': token }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    let data = {};
    try {
      data = JSON.parse(text);
    } catch {
      // empty (a 204), or a gateway's error page
    }
    return { status: res.status, ok: res.ok, data };
  } finally {
    clearTimeout(timer);
  }
}

/** `loam-offline` with its outbox, if the page made it; never made here, so a logout's wipe stays wiped. */
function openKept() {
  return new Promise((done) => {
    const req = indexedDB.open('loam-offline'); // at the version it has: only the page upgrades it
    req.onupgradeneeded = () => req.transaction.abort(); // it didn't exist: leave it so
    req.onsuccess = () => {
      const db = req.result;
      db.onversionchange = () => db.close(); // a page upgrading it, or a logout deleting it, goes first
      if (db.version === SCHEMA) return done(db);
      db.close(); // a build from before the outbox, or a newer one's rows: the page sends them
      done(null);
    };
    req.onerror = () => done(null);
  });
}

/** The outbox store, a transaction per call. */
function outboxOf(db) {
  const run = (mode, fn) => new Promise((ok, fail) => {
    const t = db.transaction('outbox', mode);
    const req = fn(t.objectStore('outbox'));
    t.oncomplete = () => ok(req.result);
    t.onabort = () => fail(t.error);
  });
  return {
    rows: () => run('readonly', (s) => s.getAll()),
    put: (row) => run('readwrite', (s) => s.put(row)),
    del: (seq) => run('readwrite', (s) => s.delete(seq)),
  };
}
