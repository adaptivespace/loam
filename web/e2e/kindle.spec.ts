// The Kindle source and its push tokens. Added in Settings → Sources like any source, it's never synced by loam:
// no interval, Test, sources or Sync now, and a push tokens panel instead (any kind that signs in with one has it). A
// token is shown once; a book pushed with it, as the browser extension will push Amazon's notebook pages (the
// pytest suite's neutral fixtures, tests/fixtures/kindle/), shows under Highlights → Books; revoked, it pushes nothing.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Page } from '@playwright/test';
import { enterCode, expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const fixtures = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'tests', 'fixtures', 'kindle');
const page_ = (name: string) => readFileSync(join(fixtures, name), 'utf8');
const GARDEN_1 = 'https://read.amazon.com/notebook?asin=B0KINDLE02&contentLimitState=';
const GARDEN_2 = 'https://read.amazon.com/notebook?asin=B0KINDLE02&token=PAGE2-TOKEN-b0kindle02&contentLimitState=limit-state-1';

test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json() as { integrations: { id: number; kind: string }[] };
  for (const i of integrations.filter((x) => x.kind === 'kindle')) {
    expect.soft((await page.request.delete(`/ui/api/integrations/${i.id}`, { headers })).ok(), 'cleanup: the Kindle source').toBe(true);
  }
  expect.soft((await page.request.delete('/e2e/library')).ok(), 'cleanup: the library').toBe(true);
});

/** One notebook page, pushed as the extension does: its worker's request, the token its only credential. */
async function push(page: Page, iid: string, token: string, url: string, html: string) {
  return page.request.post(`/api/v1/integrations/${iid}/push`, { data: { url, html }, headers: { Authorization: `Bearer ${token}` } });
}

for (const phone of [false, true]) test(`make a Kindle push token, push a book to Highlights → Books, revoke it${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('kindle');
  await expect(page.getByText(/what it has is pushed to loam by a browser extension/)).toBeVisible();
  await expect(page.getByLabel('Sync interval in minutes')).toHaveCount(0);
  await expect(page.getByRole('radio', { name: /Read and write/ })).toHaveCount(0); // not offered where it isn't possible
  await page.getByLabel('Name', { exact: true }).fill('Kindle');
  await page.getByRole('button', { name: 'Create' }).click();

  await expect(page.getByRole('heading', { name: 'Kindle', exact: true })).toBeVisible();
  const iid = /#\/settings\/sources\/(\d+)$/.exec(page.url())![1];
  for (const gone of ['Sync now', 'Test', 'Discover']) await expect(page.getByRole('button', { name: gone, exact: true })).toHaveCount(0);
  await expect(page.getByLabel('Setup steps')).toHaveCount(0);
  const tokens = page.getByRole('region', { name: 'Push tokens' });
  await expect(tokens.getByText('No tokens yet')).toBeVisible();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByRole('button', { name: 'Disable' })).toBeVisible();

  await tokens.getByRole('button', { name: 'New token' }).click();
  await enterCode(page); // every push token takes the 6-digit code
  const shown = tokens.getByLabel('New push token');
  await expect(shown).toHaveValue(/^loampush_[A-Za-z0-9]{32}$/);
  await expect(tokens.getByLabel('loam’s address')).toHaveValue(new URL(page.url()).origin);
  const token = await shown.inputValue();
  await tokens.getByRole('button', { name: 'Done, I’ve stored it' }).click();
  await expect(tokens.getByLabel('New push token')).toHaveCount(0); // shown once
  await expect(tokens.getByRole('row')).toHaveCount(2);
  await expect(tokens.getByRole('row').nth(1)).toContainText(`${token.slice(0, token.indexOf('_') + 5)}…`);
  await expect(tokens.getByRole('row').nth(1)).toContainText('Never');

  const first = await push(page, iid, token, GARDEN_1, page_('garden-1.html'));
  expect(first.status(), await first.text()).toBe(200);
  expect(await first.json()).toEqual({ fetch: [GARDEN_2] });
  expect((await push(page, iid, token, GARDEN_2, page_('garden-2.html'))).status()).toBe(200);
  await page.reload();
  await expect(page.locator('table.log').getByRole('row').nth(1)).toContainText(/push.*ok.*2 added/s);
  await expect(tokens.getByRole('row').nth(1)).not.toContainText('Never');
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.goto('/#/highlights');
  await page.getByRole('combobox', { name: 'Show articles, books or podcasts' }).selectOption('books');
  await expect(page.locator('aside .item')).toHaveText([/The Patient Garden/]);
  await page.locator('aside .item').first().click();
  await expect(page.locator('.end-view .hls li .passage')).toHaveText(['Leave one corner wild.', 'A garden is a conversation that lasts for years.',
    'Weeds are only plants out of place.', 'Patience is a tool, not a virtue.']);

  // Gone from the Kindle: marked, never deleted.
  const fewer = page_('garden-2.html').replace(/<div id="QTEXAMPLE0205"[\s\S]*?(?=<div id="QTEXAMPLEEND")/, '');  // its last row
  expect((await push(page, iid, token, GARDEN_1, page_('garden-1.html'))).status()).toBe(200);
  expect((await push(page, iid, token, GARDEN_2, fewer)).status()).toBe(200);
  await page.reload();
  const wild = page.locator('.end-view .hls li').filter({ hasText: 'Leave one corner wild.' });
  await expect(wild.getByText('Deleted on Kindle')).toBeVisible();

  await page.goto(`/#/settings/sources/${iid}`);
  await tokens.getByRole('button', { name: 'Revoke' }).click();
  await tokens.getByRole('button', { name: 'Revoke' }).click();
  await expect(tokens.getByText('No tokens yet')).toBeVisible();
  expect((await push(page, iid, token, GARDEN_1, page_('garden-1.html'))).status()).toBe(401);
});
