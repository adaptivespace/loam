// ADR 0052: the recovery codes setup shows log in once each, with the password, in place of the 6-digit
// code; Settings → Sign-in and devices says how many are left and makes a new set for a fresh 6-digit code, which ends the old one.
// On a desktop and on a 360px phone, each on a fresh server (fresh.ts).
import type { Page } from '@playwright/test';
import { audit, expect, fits, OWNER, test } from './fresh';
import { firstRun } from './loam';
import { totp } from './totp';

const NOTICE = 'You logged in with a recovery code: 9 are left. If you lost your phone, set up a new authenticator first: Settings → Sign-in and devices says how.';

/** Nothing covers `name`'s button: a tap at its middle reaches it (a toast over the page's lower half would take it). */
async function unobstructed(page: Page, name: string) {
  const button = page.getByRole('button', { name });
  await button.scrollIntoViewIfNeeded();
  const box = (await button.boundingBox())!;
  const hit = await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest('button')?.textContent?.trim() ?? null,
    [box.x + box.width / 2, box.y + box.height / 2]);
  expect(hit).toBe(name);
}

test.describe.configure({ timeout: 60_000 });

async function logOut(page: Page) {
  await page.goto('/#/settings/sessions');
  await page.getByRole('row', { name: /This browser/ }).getByRole('button', { name: 'Log out' }).click();
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
  await page.goto('/'); // back in on the board, not on Settings → Sign-in and devices, which takes a code's toast away
}

async function logInWithCode(page: Page, code: string) {
  await page.getByLabel('Username').fill(OWNER.username);
  await page.getByLabel('Password').fill(OWNER.password);
  await page.getByRole('button', { name: 'Lost your phone? Use a recovery code' }).click();
  await expect(page.getByLabel('Recovery code')).toBeFocused(); // the field that took the 6-digit one's place
  await audit(page);
  await page.getByLabel('Recovery code').fill(code);
  await page.getByRole('button', { name: 'Log in' }).click();
}

for (const phone of [false, true]) {
  test.describe(phone ? '360px phone' : 'desktop', () => {
    if (phone) test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

    test('a code logs in once, and Settings makes a new set that ends the old one', async ({ page, fresh }) => {
      const { secret, codes } = await firstRun(page, fresh.token);
      expect(new Set(codes).size).toBe(10);

      // A code in place of the 6-digit one, with the password: in, told how many are left
      await logOut(page);
      await logInWithCode(page, codes[0].toUpperCase()); // as read off paper
      await expect(page.getByText(NOTICE)).toBeVisible();
      await expect(page.getByRole('heading', { name: 'Log in' })).toHaveCount(0);

      // Used: never again
      await logOut(page);
      await logInWithCode(page, codes[0]);
      await expect(page.getByRole('alert')).toHaveText('Invalid credentials');
      await page.getByLabel('Recovery code').fill(codes[1]);
      await page.getByRole('button', { name: 'Log in' }).click();
      const eight = page.getByText(NOTICE.replace('9 are left', '8 are left'));
      await expect(eight).toBeVisible();

      // Settings → Sign-in and devices, that toast still up: the page takes it away, so it covers nothing there. How many are left,
      // never the codes; a new set for a fresh 6-digit code
      await page.goto('/#/settings/sessions');
      const panel = page.getByRole('region', { name: 'Recovery codes' });
      await expect(eight).toHaveCount(0);
      await unobstructed(page, 'Make a new set');
      await expect(panel.getByText(/Set up a new authenticator first, on the computer loam runs on: reset-totp\.sh in loam’s folder, or scripts\/reset-totp\.sh in a checkout/)).toBeVisible();
      await expect(panel.getByText(/8 of 10\s+left, made/)).toBeVisible();
      await expect(panel.getByText(/one was last used/)).toBeVisible();
      for (const code of codes) await expect(page.getByText(code)).toHaveCount(0);
      if (phone) await fits(page);
      await audit(page);
      const field = panel.getByLabel(/the 6-digit code your authenticator shows now/);
      await field.fill('000000' === totp(secret) ? '111111' : '000000'); // wrong: refused, the set stands
      await panel.getByRole('button', { name: 'Make a new set' }).click();
      await expect(panel.getByRole('alert')).toHaveText(/That code doesn’t match/);
      await field.fill(totp(secret, Date.now() + 30_000)); // the next step: setup used this one
      await panel.getByRole('button', { name: 'Make a new set' }).click();
      const sheet = panel.getByRole('list', { name: 'Recovery codes' }).getByRole('listitem');
      await expect(sheet).toHaveCount(10);
      const fresh10 = await sheet.allInnerTexts();
      expect(fresh10).toHaveLength(10);
      expect(fresh10.filter((c) => codes.includes(c))).toEqual([]);
      if (phone) await fits(page);
      await audit(page); // the new set, shown this once
      await panel.getByRole('button', { name: 'I’ve saved them' }).click();
      await expect(panel.getByText(/10 of 10\s+left/)).toBeVisible();
      for (const code of fresh10) await expect(page.getByText(code)).toHaveCount(0); // shown that once

      // The old set no longer works; the new one does
      await logOut(page);
      await logInWithCode(page, codes[2]);
      await expect(page.getByRole('alert')).toHaveText('Invalid credentials');
      await page.getByLabel('Recovery code').fill(fresh10[0]);
      await page.getByRole('button', { name: 'Log in' }).click();
      await expect(page.getByText(NOTICE)).toBeVisible();
    });
  });
}
