// Settings → About's updates (loam.releases, ADR 0069). The specs' servers are checkouts (no LOAM_REVISION): About says
// it follows main and updates with make deploy, and asks GitHub nothing. A release install's answers are stood in for
// by the page's own route: a newer release with its steps (text, never markup) and the command that updates; a failed
// check, and when one last worked; and the switch that turns the check off. Copy puts the command on the clipboard, or,
// with no clipboard for the page (plain http), selects it.
import { type Page } from '@playwright/test';
import { expect, test } from './fixtures';

const RELEASE = { release: true, repository: 'adaptivespace/loam', check: true, checked_at: '2026-12-09T11:00:00.000Z', error: null,
  ok_at: '2026-12-09T11:00:00.000Z', newer: null, timezone: 'Europe/Berlin' };
const NEWER = { version: '2026.12.1', url: 'https://github.com/adaptivespace/loam/releases/tag/2026.12.1',
  steps: [{ version: '2026.12.0', steps: ['Run <b>this</b> once.', 'Then that.'] }, { version: '2026.12.1', steps: ['One more.'] }] };

/** /ui/api/release answers `answer` to a GET, and to a PUT `answer` with the check as it was sent. */
async function release(page: Page, answer: object) {
  await page.route((url) => url.pathname === '/ui/api/release', (route) => route.fulfill({
    json: route.request().method() === 'PUT' ? { ...answer, ...route.request().postDataJSON(), newer: null } : answer }));
}

const updates = (page: Page) => page.locator('section[aria-labelledby="app-about-h"]');

test('a checkout follows main and checks nothing', async ({ page }) => {
  await page.goto('/#/settings/version');
  await expect(page.getByRole('heading', { name: 'Updates', level: 2 })).toBeVisible();
  await expect(page.locator('#app-checkout')).toHaveText('This loam runs from a copy of the repository: it follows main, and make deploy updates it. It doesn’t check for releases.');
  await expect(page.getByLabel('Check for a newer release once a day')).toHaveCount(0);
});

test('a newer release: its page, the steps for each version after this one, as text, and the command that updates', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await release(page, { ...RELEASE, newer: NEWER });
  await page.goto('/#/settings/version');
  await expect(page.getByText('loam 2026.12.1 is out.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'What’s new in 2026.12.1' })).toHaveAttribute('href', NEWER.url);
  await expect(page.getByRole('heading', { name: 'Action needed', level: 3 })).toBeVisible();
  await expect(updates(page).locator('.for')).toHaveText(['2026.12.0', '2026.12.1']);
  await expect(updates(page).getByRole('listitem')).toHaveText(['Run <b>this</b> once.', 'Then that.', 'One more.']);
  await expect(updates(page).locator('b')).toHaveCount(0); // GitHub's text is never markup
  await expect(updates(page).locator('pre')).toHaveText('~/loam/update.sh');
  await updates(page).getByRole('button', { name: 'Copy' }).click();
  await expect(page.getByText('Update command copied')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('~/loam/update.sh');
  await expect(page.getByLabel('Check for a newer release once a day')).toBeChecked();
});

test('no clipboard (plain http): Copy selects the command instead, and says so', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(Navigator.prototype, 'clipboard', { get: () => undefined }));
  await release(page, { ...RELEASE, newer: NEWER });
  await page.goto('/#/settings/version');
  await updates(page).getByRole('button', { name: 'Copy' }).click();
  await expect(page.getByText('Couldn’t copy: the command is selected, copy it yourself')).toBeVisible();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('~/loam/update.sh');
});

test('the newest release, and a failed check saying when one last worked', async ({ page }) => {
  await release(page, RELEASE);
  await page.goto('/#/settings/version');
  await expect(page.getByText(/^This is the newest release\. Checked /)).toBeVisible();

  await page.unrouteAll();
  await release(page, { ...RELEASE, checked_at: '2026-12-10T11:00:00.000Z', error: 'api.github.com: timed out after 10 s' });
  await page.reload();
  await expect(page.locator('#app-check-failed')).toHaveText(/^The last check for a newer release failed, .+: api\.github\.com: timed out after 10 s\.\s+It last worked .+\.$/);
  await expect(page.getByText(/^This is the newest release/)).toHaveCount(0);
});

test('the check is yours to turn off, on the real server too', async ({ page }) => {
  await release(page, { ...RELEASE, newer: NEWER });
  await page.goto('/#/settings/version');
  const box = page.getByLabel('Check for a newer release once a day');
  const put = page.waitForRequest((r) => r.url().endsWith('/ui/api/release') && r.method() === 'PUT');
  await box.uncheck();
  expect((await put).postDataJSON()).toEqual({ check: false });
  await expect(box).not.toBeChecked();
  await expect(page.getByText('loam 2026.12.1 is out.')).toHaveCount(0); // off: nothing found is shown

  // The server stores it: a checkout keeps the switch, for the day it runs a release
  await page.unrouteAll();
  const saved = await page.evaluate(async () => {
    const csrf = (await (await fetch('/ui/api/me')).json()).csrf_token;
    const put = (check: boolean) => fetch('/ui/api/release', { method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify({ check }) });
    const off = await (await put(false)).json();
    const on = await (await put(true)).json();
    return [off.check, on.check, on.release];
  });
  expect(saved).toEqual([false, true, false]);
});
