// Settings → About's updates (loam.releases, ADR 0069). The specs' servers are checkouts (no LOAM_REVISION): About says
// it follows main and updates with make deploy, and asks GitHub nothing. A release install's answers are stood in for
// by the page's own route: a newer release with its steps (text, never markup) and the command that updates; a failed
// check, and when one last worked; and the switch that turns the check off. Copy puts the command on the clipboard, or,
// with no clipboard for the page (plain http), selects it. One click (ADR 0070): while the host's watcher looks, the
// button in the command's place, for the 6-digit code; the update's status as text; and loam down after a click.
import { type Page } from '@playwright/test';
import { expect, test } from './fixtures';

const UPDATE = { one_click: false, running: false, asked: null, asked_at: null, status: null, status_at: null };
const RELEASE = { release: true, repository: 'adaptivespace/loam', check: true, checked_at: '2026-12-09T11:00:00.000Z', error: null,
  ok_at: '2026-12-09T11:00:00.000Z', newer: null, update: UPDATE, timezone: 'Europe/Berlin' };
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

test('one click while the watcher looks: Update to X asks for the code, then says it’s asked, and the status is text', async ({ page }) => {
  const newer = { ...NEWER, steps: [] };
  await release(page, { ...RELEASE, newer, update: { ...UPDATE, one_click: true, status: '<b>Updated</b> to 2026.11.1', status_at: '2026-12-01T09:00:00.000Z' } });
  const asked = { ...RELEASE, newer, update: { ...UPDATE, one_click: true, asked: '2026.12.1', asked_at: '2026-12-09T11:05:00.000Z' } };
  await page.route((url) => url.pathname === '/ui/api/release/update', (route) => route.fulfill({ json: asked }));
  await page.goto('/#/settings/version');
  await expect(page.locator('#app-update-status')).toHaveText(/^The last update said, .+: <b>Updated<\/b> to 2026\.11\.1$/);
  await expect(updates(page).locator('b')).toHaveCount(0);
  await expect(updates(page).locator('pre')).toHaveCount(0); // no command: the button in its place
  await updates(page).getByRole('button', { name: 'Update to 2026.12.1' }).click();
  const code = page.getByLabel('The 6-digit code your authenticator shows now');
  await expect(code).toBeFocused();
  await code.fill('123456');
  const post = page.waitForRequest((r) => r.url().endsWith('/ui/api/release/update'));
  await code.press('Enter');
  expect((await post).postDataJSON()).toEqual({ version: '2026.12.1', code: '123456' });
  await expect(page.locator('#app-update-asked')).toHaveText(/^You asked for loam 2026\.12\.1, .+\. The computer loam runs on starts it within 5 minutes/);
  await expect(updates(page).getByRole('button', { name: /^Update to/ })).toHaveCount(0);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem('loam-update-asked')!).version)).toBe('2026.12.1');
});

test('a wrong code asks again with the field focused; a refusal reads About again, and the command takes the button’s place', async ({ page }) => {
  const newer = { ...NEWER, steps: [] };
  let about: object = { ...RELEASE, newer, update: { ...UPDATE, one_click: true } };
  await page.route((url) => url.pathname === '/ui/api/release', (route) => route.fulfill({ json: about }));
  const answers = [
    { status: 400, json: { error: { code: 'invalid_code', message: 'That code doesn’t match. Enter the 6-digit code your authenticator shows now.' } } },
    { status: 409, json: { error: { code: 'no_watcher', message: 'The computer loam runs on hasn’t looked for updates lately: run ~/loam/update.sh there' } } },
  ];
  await page.route((url) => url.pathname === '/ui/api/release/update', (route) => route.fulfill(answers.shift()!));
  await page.goto('/#/settings/version');
  await updates(page).getByRole('button', { name: 'Update to 2026.12.1' }).click();
  const code = page.getByLabel('The 6-digit code your authenticator shows now');
  await expect(code).toBeFocused();
  await expect(updates(page).getByRole('alert')).toHaveCount(0); // nothing announced on open
  await code.fill('111111');
  await code.press('Enter');
  await expect(updates(page).getByRole('alert')).toHaveText('That code doesn’t match. Enter the 6-digit code your authenticator shows now.');
  await expect(code).toBeFocused();
  await expect(code).toHaveValue('');

  about = { ...RELEASE, newer, update: { ...UPDATE, one_click: false } }; // the watcher stopped meanwhile
  await code.fill('222222');
  await code.press('Enter');
  await expect(page.getByText('The computer loam runs on hasn’t looked for updates lately: run ~/loam/update.sh there')).toBeVisible();
  await expect(updates(page).locator('pre')).toHaveText('~/loam/update.sh');
  await expect(code).toHaveCount(0);
});

test('after the watcher took it: what may have happened, with the status and the command, and no button', async ({ page }) => {
  await release(page, { ...RELEASE, newer: { ...NEWER, steps: [] }, update: { ...UPDATE, running: true, status: 'Backing up loam', status_at: '2026-12-09T11:06:00.000Z' } });
  await page.goto('/#/settings/version');
  await expect(page.locator('#app-update-running')).toHaveText('The computer loam runs on took your update. loam restarts when it’s done, and is back within'
    + ' minutes. If the line below says it failed or was refused, its log is ~/loam/update.log on that computer, and running the command below there tries again.');
  await expect(page.locator('#app-update-status')).toHaveText(/: Backing up loam$/);
  await expect(updates(page).getByRole('button', { name: /^Update to/ })).toHaveCount(0);
  await expect(updates(page).locator('pre')).toHaveText('~/loam/update.sh'); // a terminal's waits at the host's lock
});

test('steps by hand: a terminal’s, with the command and no button', async ({ page }) => {
  await release(page, { ...RELEASE, newer: NEWER, update: { ...UPDATE, one_click: false } });
  await page.goto('/#/settings/version');
  await expect(page.getByText('This update needs a terminal. Do these by hand, for each version after yours:')).toBeVisible();
  await expect(updates(page).locator('pre')).toHaveText('~/loam/update.sh');
  await expect(updates(page).getByRole('button', { name: /^Update to/ })).toHaveCount(0);
});

test('loam down within the hour after a click: the page says it may be updating, where the log is and what to run', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('loam-update-asked', JSON.stringify({ version: '2026.12.1', at: Date.now() })));
  await page.route((url) => url.pathname.startsWith('/ui/api/'), (route) => route.abort());
  await page.goto('/#/settings/version');
  await expect(page.locator('#update-running')).toHaveText('If loam is updating to 2026.12.1, it’s back within minutes. The update’s log is on the computer'
    + ' loam runs on, in loam’s folder: ~/loam/update.log by default. If loam doesn’t come back, run ~/loam/update.sh there.');
});
