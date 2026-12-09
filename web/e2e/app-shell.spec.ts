// The app shell (ADR 0053): the production build's service worker precaches the build, lazily loaded chunks
// included, and a reload with no network opens loam's own page from it, not the browser's error. playwright.config.ts
// blocks service workers; this spec allows them.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';

test.use({ serviceWorkers: 'allow' });

const nonceOf = (html: string) => /<meta name="csp-nonce" content="([^"]+)">/.exec(html)?.[1];

/** The worker's cache once it's active: its name, the paths in it, and the index.html it keeps. */
async function precached(page: Page) {
  return page.evaluate(async () => {
    await navigator.serviceWorker.ready;
    const names = await caches.keys();
    const cache = await caches.open(names[0]);
    const paths = (await cache.keys()).map((r) => new URL(r.url).pathname);
    return { names, paths, index: await (await cache.match('/'))!.text() };
  });
}

test('offline, a reload opens loam’s own page from the cached build, and online again it’s loam as before', async ({ page, context }) => {
  await page.goto('/#/reader');
  await expect(page.getByRole('group', { name: 'Reader' })).toBeVisible();
  const { names, paths, index } = await precached(page);
  expect(names).toEqual([expect.stringMatching(/^loam-[0-9a-f]{16}$/)]);
  expect(paths).toEqual(expect.arrayContaining(['/', '/theme.js', '/manifest.webmanifest', expect.stringMatching(/^\/assets\/NoteEditor-.+\.js$/)]));
  expect(paths.filter((p) => /^\/(ui\/api|api|feeds|health|s|mcp)(\/|$)/.test(p))).toEqual([]);

  // The shell alone, with nothing of yours kept: offline.spec.ts opens on the offline view.
  await page.evaluate(() => new Promise((done) => {
    const req = indexedDB.deleteDatabase('loam-offline');
    req.onsuccess = req.onerror = done;
  }));
  // An update asked for in About a moment ago (ADR 0070): the cached page says what to do if loam doesn't come back.
  await page.evaluate(() => localStorage.setItem('loam-update-asked', JSON.stringify({ version: '2026.12.1', at: Date.now() })));
  // Offline for the service worker's own requests too (playwright.config.ts): it falls back to its cache.
  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Can’t reach loam' })).toBeVisible();
  await expect(page.locator('#update-running')).toContainText('~/loam/update.log');
  await expect(page.locator('.offline').filter({ hasText: 'Offline' })).toBeVisible();
  // The page is the cached one, with the nonce it was cached with (its CSP header's too: cspGuard sees no violation).
  expect(await page.locator('meta[name="csp-nonce"]').getAttribute('content')).toBe(nonceOf(index));

  await context.setOffline(false);
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByRole('group', { name: 'Reader' })).toBeVisible();
  await page.reload(); // online, a page load is the network's: a nonce of its own
  await expect(page.getByRole('group', { name: 'Reader' })).toBeVisible();
  expect(await page.locator('meta[name="csp-nonce"]').getAttribute('content')).not.toBe(nonceOf(index));
});
