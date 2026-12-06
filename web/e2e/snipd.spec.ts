// Snipd's snips. Added in Settings → Sources, the kind says what it is and that its script signs it in, with its
// 30 minutes; its page shows the sign-in (the server's /e2e/snipd/signin runs loam's own pairing against the pytest
// suite's fake Snipd, tests/fake_snipd.py, as scripts/snipd-login.sh would). Synced, each episode shows under
// Highlights → Podcasts, tagged Podcast, its snips in time order, each linking to its moment, a note that may be
// Snipd's AI's saying so; the Reader's Inbox never lists one. At 360 px nothing scrolls sideways. Its Settings
// choose a snip's passage, Transcript + snip by default; Snip only, saved and synced, makes the snip its passage.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';

test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json() as { integrations: { id: number; kind: string }[] };
  for (const i of integrations.filter((x) => x.kind === 'snipd')) {
    expect.soft((await page.request.delete(`/ui/api/integrations/${i.id}`, { headers })).ok(), 'cleanup: the Snipd source').toBe(true);
  }
  expect.soft((await page.request.delete('/e2e/library')).ok(), 'cleanup: the library').toBe(true);
});

const kinds = (page: Page) => page.getByRole('combobox', { name: 'Show articles, books or podcasts' });
const items = (page: Page) => page.locator('aside .item');
const view = (page: Page) => page.locator('.end-view');

for (const phone of [false, true]) test(`connect Snipd, sync it, and an episode shows under Highlights → Podcasts${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('snipd');
  await expect(page.getByText(/Your Snipd snips, each episode in Highlights → Podcasts/)).toBeVisible();
  await expect(page.locator('code', { hasText: 'scripts/snipd-login.sh' })).toBeVisible();
  await expect(page.getByLabel('Sync interval in minutes')).toHaveValue('30');
  await page.getByLabel('Name', { exact: true }).fill('Snipd');
  await page.getByRole('button', { name: 'Create' }).click();

  await expect(page.getByRole('heading', { name: 'Snipd', exact: true })).toBeVisible();
  const settings = page.url();
  const signin = page.getByRole('region', { name: 'Sign-in' });
  await expect(signin).toContainText('Not signed in yet.');
  await expect(signin.locator('code')).toHaveText('scripts/snipd-login.sh');
  const signed = await page.request.post('/e2e/snipd/signin');
  expect(signed.status(), await signed.text()).toBe(200);
  await page.reload();
  await expect(signin).toContainText(/Signed in .*loam signs in to Snipd itself/);
  await expect(page.getByRole('button', { name: 'Disable' })).toBeVisible(); // the sign-in switched it on
  await page.getByRole('button', { name: 'Sync now' }).click();
  await expect(page.locator('table.log')).toContainText(/ok\s*9 added/, { timeout: 45_000 });
  await expect(page.getByText(/\d+ items?/)).toHaveCount(0); // its episodes are the library's, not its own items
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.goto('/#/highlights');
  await kinds(page).selectOption('podcasts');
  await expect(items(page)).toHaveCount(3);
  await expect(items(page).locator('.place')).toHaveText(['Podcast', 'Podcast', 'Podcast']);
  await kinds(page).selectOption('books');
  await expect(page.getByText('No books yet.')).toBeVisible();
  await kinds(page).selectOption('podcasts');
  await items(page).filter({ hasText: 'On Slow Gardens' }).click();
  await expect(view(page).getByRole('heading', { name: 'On Slow Gardens', level: 2 })).toBeVisible();
  await expect(view(page).locator('.hls li .passage')).toHaveText(['Weeds are only plants out of place.', 'A garden is a conversation that lasts for years.',
    'Leave one corner wild.']); // in time order
  const moments = view(page).locator('.hls li .moment a');
  await expect(moments).toHaveText(['▶ 1:35–2:20', '▶ 12:34–13:32', '▶ 1:02:05–1:03:10']);
  for (const href of await moments.evaluateAll((links) => links.map((a) => a.getAttribute('href')))) {
    expect(href).toMatch(/^https:\/\/share\.snipd\.com\/snip\/[0-9a-f-]{36}$/);
  }
  await expect(view(page).getByText('This note may be its source’s AI’s; edit it to make it yours.')).toHaveCount(1);
  await expect(view(page).getByRole('button', { name: 'Back to the article' })).toHaveCount(0);
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.goto('/#/reader');
  await expect(page.getByText('On Slow Gardens')).toHaveCount(0); // never in the Reader's Inbox
  if (phone) return;

  await page.goto(settings);
  const passage = page.getByRole('group', { name: 'A snip’s passage' });
  await expect(passage.getByRole('radio', { name: 'Transcript + snip' })).toBeChecked();
  await passage.getByRole('radio', { name: 'Snip only' }).check();
  await page.getByRole('button', { name: 'Save' }).click(); // a config saved syncs at once
  await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled();
  await expect(page.locator('table.log')).toContainText(/ok\s*1 updated/, { timeout: 45_000 });
  await page.reload();
  await expect(passage.getByRole('radio', { name: 'Snip only' })).toBeChecked();
  await page.goto('/#/highlights');
  await kinds(page).selectOption('podcasts');
  await items(page).filter({ hasText: 'On Slow Gardens' }).click();
  await expect(view(page).locator('.hls li .passage')).toHaveText(['Weeds are only plants out of place.', 'Ask Ana about her plot.',
    'Leave one corner wild.']); // the snip; one without is its transcript
  await expect(view(page).getByText('This note may be its source’s AI’s; edit it to make it yours.')).toHaveCount(0);
});
