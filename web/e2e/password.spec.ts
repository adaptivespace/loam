// Settings → Password changes your password for the current one and a fresh 6-digit code, signs out your other
// devices and keeps this one, under a fresh token (a second change from the same page, no reload, takes its CSRF token);
// then the newest password logs in, the old one doesn't. On a desktop and on a 360px phone,
// each on a fresh server (fresh.ts), so the worker's own owner keeps its password.
import type { Page } from '@playwright/test';
import { audit, expect, fits, OWNER, test } from './fresh';
import { firstRun } from './loam';
import { authenticator } from './totp';

const NEW = 'a brand new passphrase';
const AGAIN = 'another new passphrase';

test.describe.configure({ timeout: 60_000 });

async function logIn(page: Page, password: string, code: { code?: string; recovery?: string }) {
  await page.getByLabel('Username').fill(OWNER.username);
  await page.getByLabel('Password').fill(password);
  if (code.recovery) {
    await page.getByRole('button', { name: 'Lost your phone? Use a recovery code' }).click();
    await page.getByLabel('Recovery code').fill(code.recovery);
  } else {
    await page.getByLabel('Authenticator code').fill(code.code!);
  }
  await page.getByRole('button', { name: 'Log in' }).click();
}

for (const phone of [false, true]) {
  test.describe(phone ? '360px phone' : '1280px desktop', () => {
    test.use(phone ? { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true } : { viewport: { width: 1280, height: 800 } });

    test('a new password for the current one and a fresh code signs out the other devices, and logs in', async ({ page, browser, fresh }) => {
      const { secret, codes } = await firstRun(page, fresh.token);
      const code = authenticator(secret);

      // Another device, logged in with a recovery code (no 6-digit code's step to wait for)
      const other = await browser.newContext({ baseURL: fresh.url, serviceWorkers: 'block' });
      const otherPage = await other.newPage();
      await otherPage.goto('/');
      await logIn(otherPage, OWNER.password, { recovery: codes[0] });
      await expect(otherPage.getByRole('heading', { name: 'Log in' })).toHaveCount(0);

      // Another tab of this browser, open before the change: it shares the cookie, not the CSRF token in its memory
      const tab = await page.context().newPage();
      await tab.goto('/#/desk/settings');
      await expect(tab.getByLabel('New pages at')).toBeEnabled();

      // Settings → Password, before Sign-in and devices in You; it says up front what happens, and why the code
      await page.goto(phone ? '/#/settings' : '/#/settings/sessions');
      const nav = page.getByRole('navigation', { name: 'Settings' });
      await expect(nav.getByRole('list', { name: 'You' }).getByRole('link')).toContainText(['Addresses', 'Tags', 'Password', 'Sign-in and devices']);
      await nav.getByRole('link', { name: 'Password' }).click();
      await expect(page).toHaveURL(/#\/settings\/password$/);
      await expect(page.getByRole('heading', { name: 'Password', level: 1 })).toBeVisible();
      await expect(page.getByText(/Your other phones and computers are signed out/)).toBeVisible();
      await expect(page.getByText('So loam knows it’s really you, and not someone at a computer you left logged in.')).toBeVisible();
      if (phone) await fits(page);
      await audit(page);

      const current = page.getByLabel('Current password');
      const fresh6 = page.getByLabel('6-digit code from your authenticator');
      const change = page.getByRole('button', { name: 'Change password' });

      // Too short: said at once, inline, nothing sent
      await current.fill(OWNER.password);
      await page.getByLabel(/^New password/).fill('too short');
      const six = await code();
      await fresh6.fill(six);
      await change.click();
      await expect(page.getByRole('alert')).toHaveText('Use at least 12 characters.');

      // A wrong current password: refused inline, in one sentence for both; the code isn't used up
      await current.fill('not my passphrase');
      await page.getByLabel(/^New password/).fill(NEW);
      await change.click();
      await expect(page.getByRole('alert')).toHaveText(/Your current password or the code doesn’t match/);
      if (phone) await fits(page);
      await audit(page); // with its error

      await current.fill(OWNER.password);
      await fresh6.fill(six);
      await change.click();
      await expect(page.getByText('Password changed. One other device was signed out.')).toBeVisible();
      await expect(current).toHaveValue('');
      await expect(page.getByRole('alert')).toHaveCount(0);

      // The other device is out; this one stays
      await otherPage.reload();
      await expect(otherPage.getByRole('heading', { name: 'Log in' })).toBeVisible();
      await other.close();

      // The other tab writes on without a reload: its stale CSRF token refused, it reads the fresh one and sends once more
      const saved = tab.waitForResponse((r) => r.url().endsWith('/ui/api/desk/settings') && r.request().method() === 'PUT' && r.ok());
      await tab.getByLabel('New pages at').fill('06:45');
      await saved;
      await expect(tab.getByText(/CSRF/)).toHaveCount(0);
      await tab.close();

      // This page goes on under the session's fresh token: a write with the CSRF token the change answered, no reload
      await current.fill(NEW);
      await page.getByLabel(/^New password/).fill(AGAIN);
      await fresh6.fill(await code());
      await change.click();
      await expect(page.getByText('Password changed.', { exact: true })).toBeVisible();
      await expect(page.getByRole('alert')).toHaveCount(0);
      await page.reload();
      await expect(page.getByRole('heading', { name: 'Password', level: 1 })).toBeVisible();

      // Log out, then in: the old password no longer works, the newest one does
      await page.goto('/#/settings/sessions');
      await page.getByRole('row', { name: /This browser/ }).getByRole('button', { name: 'Log out' }).click();
      await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
      const next = await code();
      await logIn(page, OWNER.password, { code: next });
      await expect(page.getByRole('alert')).toHaveText('Invalid credentials');
      await logIn(page, AGAIN, { code: next }); // the refusal didn't use the code
      await expect(page.getByRole('heading', { name: 'Log in' })).toHaveCount(0);
    });
  });
}
