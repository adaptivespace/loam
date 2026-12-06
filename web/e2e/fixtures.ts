import { expect, test as base, type Page } from '@playwright/test';
import { watchCsp } from './helpers';
import { startLoam, type loam } from './loam';

let current: loam | undefined;

/** This worker's loam and its fakes, as the `loam` fixture gives a test: for a spec's helpers, called in a test. */
export function worker(): loam {
  if (!current) throw new Error('no loam in this worker yet: call worker() from a test or a hook');
  return current;
}

/** A fresh 6-digit code from this worker's owner's authenticator (totp.ts), for a change that asks for one (ADR 0061). */
export const freshCode = () => worker().owner.code();

/** A change in Settings that turned out to need that code (ADR 0061): the page asks in plain words, its field focused;
 *  filled, and Enter sends the change again. */
export async function enterCode(page: Page) {
  const field = page.getByLabel('The 6-digit code your authenticator shows now');
  await expect(page.getByRole('alert').filter({ hasText: 'needs the 6-digit code your authenticator app shows now' })).toBeVisible();
  await expect(field).toBeFocused();
  await field.fill(await freshCode());
  await field.press('Enter');
}

/** Each Playwright worker's own loam (loam.ts), started before its first test and stopped after its last, and
 *  the specs' baseURL and logged-in state on it. A worker that failed a test is replaced, and so is its loam: a spec
 *  that runs after a failure starts on a fresh one. `unguarded` is the CSP guard's positive control's: without it. */
export const unguarded = base.extend<object, { loam: loam }>({
  loam: [
    async ({ browser }, use, { workerIndex }) => {
      current = await startLoam(browser, `worker ${workerIndex}`);
      await use(current);
      await current.stop();
      current = undefined;
    },
    { scope: 'worker', timeout: 90_000 }, // Radicale and loam may take 30 s each to start (loam.ts), one after the other, then the setup
  ],
  baseURL: async ({ loam }, use) => use(loam.url),
  storageState: async ({ loam }, use) => use(loam.storageState),
});

/** Every spec fails if the page breaks the CSP the server sends (the real headers, not a stub). `pinClock(at)` sets
 *  the clock to the instant `at`, from where it runs on: the browser's (page.clock, before the first goto), the
 *  worker's server's "today" and its ICS feed's (loam.ts). The server and the feed go back to the real time after
 *  the test, passed or not. */
export const test = unguarded.extend<{ cspGuard: void; pinClock: (at: string) => Promise<void> }>({
  cspGuard: [
    async ({ page }, use) => {
      const violations = watchCsp(page);
      await use();
      expect(violations, 'CSP violations').toEqual([]);
    },
    { auto: true },
  ],
  pinClock: async ({ page, loam }, use) => {
    const set = (at?: string) => Promise.all(['/e2e/clock', `${loam.feed}/clock`].map(async (url) => {
      const res = await page.request.put(url, { params: at ? { at } : {} });
      if (!res.ok()) throw new Error(`${url}: ${res.status()}`);
    }));
    let pinned = false;
    await use(async (at) => {
      pinned = true;
      await page.clock.install({ time: at });
      await set(at);
    });
    if (pinned) await set();
  },
});

export { expect };
