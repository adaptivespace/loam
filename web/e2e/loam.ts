// A worker's own loam: a real server on a throwaway database, in a data folder of its own, with its own
// calendar feed and CalDAV server. It completes first-run setup through the UI the way a person would
// (the setup link from the log, account, authenticator code) and keeps the logged-in state. fixtures.ts starts one per
// Playwright worker, so no worker shares a port, a database, a file, an owner, a fake or a clock with another: an earlier issue's
// flakiness came from workers sharing one server.

import type { Browser, Page } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { watchCsp } from './helpers';
import { authenticator, totp } from './totp';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const OWNER = { username: 'owner', password: 'correct horse battery staple' };
/** P6's writable calendar: Radicale (a dev dependency) with one calendar, "Personal". */
const CALDAV = { user: 'e2e', password: 'e2e-app-password' };

export type loam = {
  url: string; // http://localhost:<port>: localhost is a secure context, so __Host- cookies work over http
  dir: string; // its data folder: the database, and a vault's folder under vaults/<id>
  feed: string; // the published calendar's server: /feed.ics, and PUT /clock (the pinClock fixture)
  caldav: { url: string; calendar: string; auth: Record<string, string> }; // for the specs to change events as a phone would
  // for the re-login tests: its authenticator's secret, its recovery codes; `code()` for a change that asks for one (totp.ts)
  owner: typeof OWNER & { secret: string; codes: string[]; code: () => Promise<string> };
  storageState: Awaited<ReturnType<import('@playwright/test').BrowserContext['storageState']>>;
  stop: () => Promise<void>;
};

/** A published calendar for the integrations flow: events relative to today, Outlook-style. */
function icsFeed(today: string): string {
  const d = (iso: string) => iso.replace(/-/g, '');
  const tomorrow = new Date(Date.parse(today) + 86_400_000).toISOString().slice(0, 10);
  return [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//e2e//loam//EN', 'X-WR-CALNAME:E2E work calendar',
    'BEGIN:VEVENT', 'UID:e2e-standup', 'SUMMARY:E2E standup', `DTSTART;TZID=W. Europe Standard Time:${d(today)}T100000`,
    `DTEND;TZID=W. Europe Standard Time:${d(today)}T103000`, 'LOCATION:Room 1', 'X-MICROSOFT-CDO-BUSYSTATUS:BUSY', 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:e2e-offsite', 'SUMMARY:E2E offsite', `DTSTART;VALUE=DATE:${d(today)}`, `DTEND;VALUE=DATE:${d(tomorrow)}`, 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:e2e-tomorrow', 'SUMMARY:E2E planning', `DTSTART;TZID=W. Europe Standard Time:${d(tomorrow)}T140000`,
    `DTEND;TZID=W. Europe Standard Time:${d(tomorrow)}T150000`, 'DESCRIPTION:Dial-in code wombat 4471', 'END:VEVENT',
    'END:VCALENDAR', '',
  ].join('\r\n');
}

/** The first run in the browser, from the setup link to the board: the two things to know, the account, the
 *  authenticator, its recovery codes, and the walkthrough's About you and first goal skipped. Returns the
 *  authenticator's secret and the codes. first-run.spec.ts walks it itself. */
export async function firstRun(page: Page, token: string, owner = OWNER): Promise<{ secret: string; codes: string[] }> {
  await page.goto(`/setup#${token}`);
  await page.getByRole('checkbox', { name: /no email reset/ }).check();
  await page.getByRole('checkbox', { name: /Back up the file/ }).check();
  await page.getByRole('button', { name: 'I understand, continue' }).click();
  await page.getByLabel('Username').fill(owner.username);
  await page.getByLabel(/^Password/).fill(owner.password);
  await page.getByRole('button', { name: 'Continue' }).click();
  const secret = (await page.locator('.secret').innerText()).replace(/\s/g, '');
  await page.getByLabel('6-digit code').fill(totp(secret));
  await page.getByRole('button', { name: 'Finish setup' }).click();
  const list = page.getByRole('list', { name: 'Recovery codes' });
  await list.waitFor();
  const codes = await list.getByRole('listitem').allInnerTexts();
  await page.getByRole('checkbox', { name: /I’ve saved my recovery codes/ }).check();
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByRole('heading', { name: 'About you' }).waitFor();
  await page.getByRole('button', { name: 'Skip for now' }).click();
  const allSet = page.getByRole('heading', { name: /^All set/ });
  await allSet.waitFor();
  await page.getByRole('button', { name: 'Skip for now' }).click();
  await allSet.waitFor({ state: 'detached' }); // the skip kept: a page opened next shows loam, never All set again
  return { secret, codes };
}

/** The setup link's token in a server's log: every start logs one, while no account exists (loam.auth.init). */
const setupToken = (log: string) => log.match(/Setup link: \S+\/setup#(\S+)/)?.[1];

/** loam's server (server.py) on a fresh database in `dir`, with what it needs to start and `more`: its url, the token
 *  of the setup link it logged, and stop(). Port 0: the OS picks a free one and uvicorn logs it, so neither two workers
 *  nor two checkouts' runs ever collide. */
async function startServer(name: string, dir: string, more: Record<string, string> = {}) {
  const server = await started(`${name}'s loam`, 'uv', ['run', 'python', 'web/e2e/server.py', '0'], {
    TMPDIR: dir,
    LOAM_DB: join(dir, 'loam.db'),
    LOAM_STATIC: join(root, 'web/dist'), // the one build `make e2e` made; read only
    LOAM_TIMEZONE: 'Europe/Berlin', // the specs' clock (helpers.ts todayInLoam)
    LOAM_TOTP_KEY: randomBytes(32).toString('base64').replace(/\+/g, '-').replace(/\//g, '_'), // Fernet: padded urlsafe base64
    ...more,
  }, (log) => {
    const token = setupToken(log);
    const port = log.match(/Uvicorn running on http:\/\/127\.0\.0\.1:(\d+)/)?.[1];
    return token && port ? { token, port } : undefined;
  });
  return { url: `http://localhost:${server.ready.port}`, token: server.ready.token, stop: server.stop };
}

/** A loam as the installer leaves it: a fresh server on an empty database, with only what loam needs to start
 *  and `more`, and no account yet. Its url, the token of the setup link it logged, and stop(), which deletes its folder. */
export async function freshLoam(name: string, more: Record<string, string> = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'loam-e2e-'));
  const remove = () => rmSync(dir, { recursive: true, force: true, maxRetries: 3 });
  try {
    const server = await startServer(name, dir, more);
    return { ...server, stop: async () => { await server.stop(); remove(); } };
  } catch (e) {
    remove();
    throw e;
  }
}

/** Starts it all, or stops what it started and throws. `stop()` ends the processes and deletes the folder. `name` is
 *  the worker's, for its processes' errors. */
export async function startLoam(browser: Browser, name: string): Promise<loam> {
  // The data folder: the database, the Reader's images, Radicale's storage, and (TMPDIR) every temporary folder the
  // server's fakes make, so stop() leaves nothing behind.
  const dir = mkdtempSync(join(tmpdir(), 'loam-e2e-'));
  const stops: (() => Promise<void> | void)[] = [() => rmSync(dir, { recursive: true, force: true, maxRetries: 3 })];
  const stop = async () => {
    for (const s of stops.reverse()) await s();
  };
  try {
    const feed = await startFeed();
    stops.push(feed.stop);
    const caldav = await startCaldav(dir, name);
    stops.push(caldav.proc.stop);

    const server = await startServer(name, dir, {
      LOAM_PUBLIC_URL: 'https://loam.example.com', // as in production: the briefing's links, Granola's redirect, the UIDs' domain
      // The feed loam subscribes to; its URL is the secret, handed to the server through the env fallback.
      E2E_ICS_URL: `${feed.url}/feed.ics?token=e2e-secret-token`,
      E2E_CALDAV_USER: CALDAV.user,
      E2E_CALDAV_PASSWORD: CALDAV.password,
      CLAUDE_CODE_OAUTH_TOKEN: 'sk-ant-oat01-e2e-not-a-real-token', // a run's bundle hands it out (the spec fetches one); nothing uses it
    });
    stops.push(server.stop);
    const url = server.url;

    const context = await browser.newContext({ baseURL: url });
    let secret: string, codes: string[], storageState: loam['storageState'];
    try {
      const page = await context.newPage();
      const csp = watchCsp(page);
      ({ secret, codes } = await firstRun(page, server.token));
      await page.getByRole('region', { name: 'Day' }).waitFor();
      storageState = await context.storageState();
      if (csp.length) throw new Error(`CSP violations during setup:\n${csp.join('\n')}`);
    } finally {
      await context.close();
    }
    return { url, dir, feed: feed.url, caldav: caldav.address, owner: { ...OWNER, secret, codes, code: authenticator(secret) }, storageState, stop };
  } catch (e) {
    await stop();
    throw e;
  }
}

/** The feed loam subscribes to. Its events are around today, or the day a spec pinned the clock to (PUT /clock, as
 *  on server.py; the pinClock fixture). */
async function startFeed() {
  let shift = 0;
  const feed = createServer((req, res) => {
    if (req.url?.startsWith('/feed.ics')) {
      res.writeHead(200, { 'Content-Type': 'text/calendar; charset=utf-8' });
      res.end(icsFeed(new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Berlin' }).format(Date.now() + shift)));
    } else if (req.method === 'PUT' && req.url?.startsWith('/clock')) {
      const at = new URL(req.url, 'http://feed').searchParams.get('at');
      if (at && (Number.isNaN(Date.parse(at)) || !/(Z|[+-]\d\d:?\d\d)$/i.test(at))) {
        // a NaN shift would throw in the next /feed.ics and take the worker down with it; a time without its
        // offset, which server.py refuses (422), would be read in this machine's zone
        res.writeHead(400);
      } else {
        shift = at ? Date.parse(at) - Date.now() : 0;
        res.writeHead(204);
      }
      res.end();
    } else {
      res.writeHead(404);
      res.end();
    }
  });
  await new Promise<void>((ok) => feed.listen(0, '127.0.0.1', ok));
  return {
    url: `http://127.0.0.1:${(feed.address() as { port: number }).port}`,
    stop: () => new Promise<void>((ok) => feed.close(() => ok())),
  };
}

/** A port that was free a moment ago: the OS picks it, and it is let go at once. */
async function freePort(): Promise<number> {
  const probe = createServer();
  await new Promise<void>((ok) => probe.listen(0, '127.0.0.1', ok));
  const { port } = probe.address() as { port: number };
  await new Promise<void>((ok) => probe.close(() => ok()));
  return port;
}

/** Radicale with one calendar, "Personal". Radicale (3.9 on) refuses port 0, so it gets a port that was free a moment
 *  ago. If something took that port in the meantime (another worker's Radicale, say), Radicale exits at once with
 *  "Address already in use", and it is started again on another port. */
async function startCaldav(dir: string, name: string) {
  let proc;
  for (let attempt = 1; !proc; attempt++) {
    const port = await freePort();
    try {
      proc = await started(`${name}'s Radicale`, 'uv', ['run', 'radicale', '--server-hosts', `127.0.0.1:${port}`, '--auth-type', 'none',
        '--rights-type', 'owner_only', '--storage-filesystem-folder', join(dir, 'radicale')], { TMPDIR: dir },
        (log) => (log.includes(`Listening on '127.0.0.1:${port}'`) ? port : undefined));
    } catch (e) {
      if (attempt === 5 || !String(e).includes('Address already in use')) throw e;
    }
  }
  const url = `http://127.0.0.1:${proc.ready}/`;
  const auth = { Authorization: `Basic ${Buffer.from(`${CALDAV.user}:${CALDAV.password}`).toString('base64')}` };
  const made = await fetch(`${url}${CALDAV.user}/personal/`, {
    method: 'MKCALENDAR', headers: auth,
    body: '<?xml version="1.0"?><C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:set><D:prop><D:displayname>Personal</D:displayname></D:prop></D:set></C:mkcalendar>',
  });
  if (made.status !== 201) {
    await proc.stop();
    throw new Error(`MKCALENDAR answered ${made.status}`);
  }
  return { proc, address: { url, calendar: `${url}${CALDAV.user}/personal/`, auth } };
}

/** What `make e2e`'s environment hands a worker's processes: only what uv, Python and Radicale need to run there.
 *  Nothing else of the shell reaches them: no INFISICAL_* (the secret store would reach a real Infisical), no LOAM_*
 *  setting (the specs would test something else than CI does, without saying so), no token. */
const INHERITED = new RegExp('^(' + [
  'PATH', // uv itself, and the git the vault fakes run
  'HOME', // where uv keeps its cache (~/.cache/uv) and its Pythons (~/.local/share/uv), on Linux and macOS alike
  'XDG_(CACHE|DATA|CONFIG)_HOME', // the same, when moved from HOME's defaults; uv's own config file
  // uv's settings: CI's UV_LOCKED, setup-uv's UV_CACHE_DIR and UV_PYTHON_INSTALL_DIR. Not UV_ENV_FILE: `uv run` would
  // load that file into the server (a checkout's .env: Infisical's identity, tokens); serverEnv sets UV_NO_ENV_FILE too.
  'UV_(?!ENV_FILE$)\\w+',
  'LANG', 'LC_\\w+', // the locale Python reads its files' and pipes' encoding from
  // The proxy. The servers make no outbound call, and `make e2e` syncs the venv before any worker starts (Makefile), so
  // their `uv run` fetches nothing either; a targeted `npx playwright test` in a fresh worktree skips that sync, and its
  // uv then fetches Python and the wheels through the proxy (CI's runner reaches the internet only through one). Kept so
  // a call a server shouldn't make goes where it did before an earlier change: CI's proxy refuses it. NO_PROXY comes along, or the
  // servers' calls to 127.0.0.1 (Radicale, the feed) would go to the proxy (CI
  // runner). A proxy's URL may hold its login: the machine's, which uv needs as much.
  '(HTTPS?|ALL|NO)_PROXY', '(https?|all|no)_proxy',
].join('|') + ')$');
/** Never inherited, even by a name above: a uv index's password, a token in the shell. An E2E_LOAM_ name like this
 *  stops the run instead (serverEnv): it was set on purpose, and dropping it silently would run the specs without it. */
const SECRET = /^INFISICAL_|_(TOKEN|SECRET|KEY)$|PASSWORD/i;

/** A worker's process's environment: `own`, what loam.ts sets on purpose, over what `parent` may hand down
 *  (`INHERITED`). Not VIRTUAL_ENV (uv sets the project's own for its Python, and warns about another), PYTHON* (would
 *  change what runs), TZ (UTC instead: loam's container sets no zone; the specs' zone is LOAM_TIMEZONE) or CI (nothing
 *  under uv reads it). A loam setting on purpose: `E2E_LOAM_FOO=x make e2e` gives each loam LOAM_FOO=x, unless
 *  loam.ts sets LOAM_FOO itself. UV_NO_ENV_FILE always: no .env file reaches a server through `uv run`. */
export function serverEnv(own: Record<string, string>, parent: NodeJS.ProcessEnv = process.env): Record<string, string> {
  const env: Record<string, string> = { TZ: 'UTC' };
  for (const [name, value] of Object.entries(parent)) {
    if (value === undefined) continue;
    const loam = name.startsWith('E2E_LOAM_');
    if (SECRET.test(name)) {
      if (loam) throw new Error(`${name}: e2e hands its servers no variable named like a secret (INFISICAL_*, *_TOKEN, `
        + `*_SECRET, *_KEY, *PASSWORD*), and won't run without the one you set; unset it`);
    } else if (INHERITED.test(name)) env[name] = value;
    else if (loam) env[name.slice('E2E_'.length)] = value;
  }
  return { ...env, ...own, UV_NO_ENV_FILE: '1' };
}

/** Spawns a process in a group of its own, its environment `serverEnv(own)`, and waits until `ready` finds what it needs
 *  in its output. The output is read on to the end (a full pipe would stall the process), keeping the last 64 KB, which
 *  go to stderr if it exits before stop(). stop() ends the whole group (uv, the Python under it, the git it runs) and
 *  waits for it. Exported for server-env.spec.ts, which checks a spawn's environment is serverEnv's. */
export async function started<T>(name: string, cmd: string, args: string[], own: Record<string, string>, ready: (log: string) => T | undefined) {
  const proc: ChildProcess = spawn(cmd, args, { cwd: root, env: serverEnv(own), detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
  const exited = new Promise<void>((ok) => proc.once('exit', () => ok()).once('error', () => ok())); // error: never spawned
  let log = '';
  let found: T | undefined;
  let stopping = false;
  const group = (signal: NodeJS.Signals) => {
    try {
      process.kill(-proc.pid!, signal);
    } catch {
      // gone already (ESRCH)
    }
  };
  // A worker that dies (a crash, Playwright killing it) runs no teardown: its group goes with it, synchronously.
  const orphaned = () => group('SIGKILL');
  if (proc.pid !== undefined) process.once('exit', orphaned);
  const end = async () => {
    stopping = true;
    process.off('exit', orphaned);
    if (proc.pid === undefined) return; // never spawned
    if (proc.exitCode !== null || proc.signalCode !== null) return group('SIGKILL'); // uv gone: whatever it left in the group
    group('SIGTERM');
    const timer = setTimeout(() => group('SIGKILL'), 5_000); // a connection uvicorn would wait on
    await exited;
    clearTimeout(timer);
  };
  try {
    found = await new Promise<T>((ok, fail) => {
      const timer = setTimeout(() => fail(new Error(`${name} did not start in 30 s:\n${log}`)), 30_000);
      const onData = (chunk: Buffer) => {
        log = (log + chunk).slice(-65_536);
        if (found !== undefined) return;
        const m = ready(log);
        if (m !== undefined) {
          clearTimeout(timer);
          ok(m);
        }
      };
      proc.stdout!.on('data', onData);
      proc.stderr!.on('data', onData);
      proc.once('error', fail);
      proc.once('exit', (code, signal) => {
        clearTimeout(timer);
        if (found === undefined) fail(new Error(`${name} exited (${code ?? signal}) before it started:\n${log}`));
        else if (!stopping) console.error(`${name} exited (${code ?? signal}) while the worker ran; its last output:\n${log}`);
      });
    });
  } catch (e) {
    await end();
    throw e;
  }
  return { ready: found as T, stop: end };
}
