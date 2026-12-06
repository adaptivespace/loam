// Highlights' Sources tab, beside Documents, Review and Favorites: where your highlights were made. The Reader's
// own, and each integration that brings books with their highlights (a Kindle source here; a book as one brings it, the
// server's /e2e/book), each with its health dot, what it holds and its sync in Settings' words. A source's pane lists its
// documents newest highlight first, each opening its highlights; it pauses and resumes the integration and links to its
// Settings; a kind not connected yet has its Connect button, which opens Settings' form with that kind picked. Desktop
// and 360 px. After each test the Kindle source and the library go, as the other specs expect.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { themeTabs, writeHeaders } from './helpers';

test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json() as { integrations: { id: number; kind: string }[] };
  for (const i of integrations.filter((x) => x.kind === 'kindle')) {
    expect.soft((await page.request.delete(`/ui/api/integrations/${i.id}`, { headers })).ok(), 'cleanup: the Kindle source').toBe(true);
  }
  expect.soft((await page.request.delete('/e2e/library')).ok(), 'cleanup: the library').toBe(true);
});

async function sources(page: Page): Promise<number> {
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: {
    kind: 'kindle', name: 'Kindle', permission: 'read', default_tags: [], config: {}, secret_refs: {} } });
  expect(made.ok(), await made.text()).toBe(true);
  await page.request.post('/e2e/book', { data: { title: 'Garden Birds', author: 'Mara Example', highlights: [
    { content: 'Robins stay through the winter.', location: 10 }, { content: 'Wrens sing in the cold.', location: 20 }] } });
  const doc = (await (await page.request.post('/e2e/library', { data: { title: 'On soil', html: '<p>Loam holds water and air.</p>' } })).json()).id as string;
  const hl = await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers, data: { content: 'Loam holds water' } });
  expect(hl.status()).toBe(201);
  return (await made.json()).id as number;
}

for (const phone of [false, true]) test(`Sources lists where highlights come from, and a source's pane manages it${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/highlights');
  const id = await sources(page);
  await page.reload();
  const list = page.locator('aside.list');
  await list.getByRole('group', { name: 'Highlights' }).getByRole('button', { name: 'Sources' }).click();
  await expect(page).toHaveURL(/#\/highlights\/sources$/);
  await expect(list.getByRole('link', { name: /The Reader/ })).toContainText('1 article · 1 highlight');
  const kindle = list.getByRole('link', { name: /Kindle/ });
  await expect(kindle).toContainText('1 book · 2 highlights · Disabled'); // a new Kindle source is off until you enable it
  await expect(kindle.getByRole('img')).toHaveAttribute('aria-label', /.+/); // its health dot, as Settings shows it
  await expect(list.getByRole('link', { name: 'Connect Kindle' })).toHaveCount(0); // connected already
  await expect(list.getByRole('link', { name: 'Connect Snipd' })).toHaveAttribute('href', '#/settings/sources/new?kind=snipd');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true); // no sideways scroll

  await kindle.click();
  await expect(page).toHaveURL(new RegExp(`#/highlights/sources/${id}$`));
  const pane = page.getByRole('region', { name: 'Source' });
  await expect(pane.getByRole('heading', { name: 'Kindle', exact: true })).toBeVisible();
  if (phone) {
    await expect(list.getByRole('group', { name: 'Highlights' })).toBeHidden(); // one at a time, the list folded into its strip
    await expect(pane.getByRole('heading', { name: 'Kindle', exact: true })).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await page.keyboard.press('Escape'); // back to the list, on its row
    await expect(page).toHaveURL(/#\/highlights\/sources$/);
    await expect(kindle).toBeFocused();
    await kindle.click();
  }
  await expect(pane.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', `#/settings/sources/${id}`);
  await expect(pane.getByRole('button', { name: 'Sync now' })).toHaveCount(0); // pushed to loam, never pulled
  await pane.getByRole('button', { name: 'Resume' }).click();
  await expect(pane.getByRole('button', { name: 'Pause' })).toBeVisible();
  await expect(pane.getByText(/^Not synced yet$/)).toBeVisible();
  await pane.getByRole('button', { name: 'Pause' }).click();
  await expect(pane.getByText('Disabled', { exact: true })).toBeVisible();

  await pane.getByRole('link', { name: /Garden Birds/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/[0-9a-z]{20,40}/highlights\\?from=sources/${id}$`)); // its way back this pane
  await expect(page.getByText('Robins stay through the winter.')).toBeVisible();

  await page.goto('/#/highlights/sources/kindle'); // the kind's address, while it's connected: its integration's pane
  await expect(page).toHaveURL(new RegExp(`#/highlights/sources/${id}$`));

  await page.goto('/#/highlights/sources/reader');
  await expect(page.getByRole('region', { name: 'Source' }).getByRole('link', { name: /On soil/ })).toBeVisible();
  if (phone) {
    await expect(page.getByRole('region', { name: 'Source' }).locator('a.back')).toHaveCount(0); // the strip is the way (docs/UI.md rule 9)
    await page.getByRole('button', { name: /^Highlights: show the list/ }).click();
    await expect(list.getByRole('link', { name: /The Reader/ })).toBeVisible();
  }

  await page.goto('/#/highlights/sources');
  await page.locator('aside.list').getByRole('link', { name: 'Connect Snipd' }).click();
  await expect(page).toHaveURL(/#\/settings\/sources\/new\?kind=snipd$/);
  await expect(page.getByLabel('Kind', { exact: true })).toHaveValue('snipd');
});

// a book or an article opened from a source's pane goes back to that pane, by its link ("‹ Kindle"), shown on a
// desktop too, and by Esc in its highlights view; and it stays in Highlights. Back there, by either or by Back,
// its row has the focus, as Documents' has.
for (const phone of [false, true]) test(`a document opened from a source's pane goes back to it, its row focused${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/highlights');
  const id = await sources(page);
  const pane = page.getByRole('region', { name: 'Source' });
  const back = page.getByRole('region', { name: 'Article' }).locator('a.back');

  await page.goto(`/#/highlights/sources/${id}`);
  await pane.getByRole('link', { name: /Garden Birds/ }).click();
  await expect(page.getByText('Robins stay through the winter.')).toBeVisible();
  await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(back).toHaveText('‹ Kindle');
  await back.click();
  await expect(page).toHaveURL(new RegExp(`#/highlights/sources/${id}$`));
  await expect(pane.getByRole('heading', { name: 'Kindle', exact: true })).toBeVisible();
  await expect(pane.getByRole('link', { name: /Garden Birds/ })).toBeFocused();

  await page.goto('/#/highlights/sources/reader');
  await pane.getByRole('link', { name: /On soil/ }).click();
  await expect(page).toHaveURL(/#\/reader\/[0-9a-z]{20,40}\/highlights\?from=sources\/reader$/);
  await expect(page.locator('.end-view').getByRole('heading', { name: 'On soil', level: 2 })).toBeFocused();
  await expect(back).toHaveText('‹ The Reader');
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/highlights\/sources\/reader$/);
  await expect(pane.getByRole('link', { name: /On soil/ })).toBeFocused();

  await pane.getByRole('link', { name: /On soil/ }).click();
  await expect(page.locator('.end-view').getByRole('heading', { name: 'On soil', level: 2 })).toBeFocused();
  await page.goBack();
  await expect(page).toHaveURL(/#\/highlights\/sources\/reader$/);
  await expect(pane.getByRole('link', { name: /On soil/ })).toBeFocused();
});

// On a phone: back in a source's pane whose documents then fail to load, no row takes the focus, and it stays on
// the pane's heading, where a source opened puts it.
test('back in a source’s pane that can’t load its documents, at 360 px, the focus is on its heading', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/highlights');
  await sources(page);
  const pane = page.getByRole('region', { name: 'Source' });
  await page.goto('/#/highlights/sources/reader');
  await pane.getByRole('link', { name: /On soil/ }).click();
  await expect(page.locator('.end-view').getByRole('heading', { name: 'On soil', level: 2 })).toBeFocused();
  await page.route((url) => url.pathname === '/ui/api/reading/documents' && url.searchParams.get('highlighted') === 'true',
    (route) => route.fulfill({ status: 500, json: { detail: 'down' } }));
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/highlights\/sources\/reader$/);
  await expect(pane.getByText('Couldn’t load its documents.')).toBeVisible();
  await expect(pane.getByRole('heading', { level: 1 })).toBeFocused();
});

test('a source that isn’t there goes back to the list', async ({ page }) => {
  await page.goto('/#/highlights/sources/987654');
  await expect(page).toHaveURL(/#\/highlights\/sources$/);
});

test('Sync now: the pane says Syncing… while it runs, then Synced, and can sync again', async ({ page }) => {
  // A Snipd source, as GET /integrations would list it; its sync takes two looks. Mocked: e2e can't sign in to Snipd.
  const state = { syncing: false, looks: 0, last: '2026-11-01T08:00:00Z' };
  const snipd = () => ({
    id: 4242, kind: 'snipd', name: 'Snipd', permission: 'read', capabilities: [], ways_in: ['pull'], signin: 'held_login', shapes: ['document_with_highlights'],
    default_tags: [], config: {}, secret_refs: {}, interval_s: 1800, enabled: true, health: 'ok', syncing: state.syncing, last_run_at: state.last,
    last_success_at: state.last, last_error: null, consecutive_failures: 0, next_run_at: null, attention: false, conflicts: 0, item_count: 0,
    created_at: '2026-10-01T08:00:00Z', modified_at: '2026-10-01T08:00:00Z',
  });
  await page.route((url) => url.pathname === '/ui/api/integrations', (route) => {
    if (state.syncing && ++state.looks >= 2) [state.syncing, state.last] = [false, new Date().toISOString()];
    return route.fulfill({ json: { integrations: [snipd()], attention: 0 } });
  });
  let syncs = 0;
  await page.route((url) => url.pathname === '/ui/api/integrations/4242/sync', (route) => {
    syncs++;
    state.syncing = true;
    return route.fulfill({ status: 202, json: { status: 'started' } });
  });
  await page.goto('/#/highlights/sources/4242');
  const pane = page.getByRole('region', { name: 'Source' });
  await expect(pane.getByRole('heading', { name: 'Snipd', exact: true })).toBeVisible();
  await pane.getByRole('button', { name: 'Sync now' }).click();
  await expect(pane.getByRole('button', { name: 'Syncing…' })).toBeDisabled();
  await expect(pane.getByText(/^Synced (just now|\d+s ago|now)/)).toBeVisible({ timeout: 10_000 }); // looked at again while it ran
  await expect(pane.getByRole('button', { name: 'Sync now' })).toBeEnabled();
  expect(syncs).toBe(1);
});

test('a kind whose integration is gone keeps a row for its books, with Connect', async ({ page }) => {
  await page.request.post('/e2e/book', { data: { title: 'Garden Birds', author: 'Mara Example', highlights: [{ content: 'Robins stay.', location: 10 }] } });
  await page.goto('/#/highlights/sources');
  const row = page.locator('aside.list').getByRole('link', { name: /^Kindle/ }); // not Connect Kindle
  await expect(row).toContainText('1 book · 1 highlight · not connected');
  await row.click();
  await expect(page).toHaveURL(/#\/highlights\/sources\/kindle$/);
  const pane = page.getByRole('region', { name: 'Source' });
  await expect(pane.getByText(/Its integration is gone/)).toBeVisible();
  await expect(pane.getByRole('link', { name: 'Connect Kindle' })).toHaveAttribute('href', '#/settings/sources/new?kind=kindle');
  await expect(pane.getByRole('link', { name: /Garden Birds/ })).toBeVisible();
});
