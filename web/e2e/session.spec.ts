import { expect, test } from './fixtures';
import { removeGoals, savedGoals, todayInLoam } from './helpers';
import { usedCodeNotice } from '../src/lib/recovery';

test('session expiry: re-login in the modal, then the failed change is sent once', async ({ page, loam: { owner } }) => {
  await page.goto('/');
  const day = page.getByRole('region', { name: 'Day' });
  await day.waitFor();

  // Lose the session as an expiry would: the next request gets a 401. (Clearing this browser's cookie
  // rather than revoking server-side keeps the worker's e2e session usable for its other specs.)
  await page.context().clearCookies();

  await page.keyboard.press('n');
  await page.keyboard.type('Written while logged out');
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');

  const modal = page.getByRole('dialog', { name: 'Your session ended' });
  await expect(modal).toBeVisible();
  await expect(day.getByText('Written while logged out')).toBeVisible(); // still shown optimistically
  await modal.getByLabel('Username').fill(owner.username);
  await modal.getByLabel('Password').fill(owner.password);
  await modal.getByLabel('Authenticator code').fill(await owner.code()); // a step no change on this worker used yet
  await modal.getByRole('button', { name: 'Log in' }).click();

  await expect(modal).toHaveCount(0);
  await expect.poll(async () => (await savedGoals(page)).filter((g) => g.title === 'Written while logged out').length).toBe(1);
  expect((await savedGoals(page)).find((g) => g.title === 'Written while logged out')?.period_start).toBe(todayInLoam());
});

test('session expiry: the modal logs in with a recovery code in place of the 6-digit one', async ({ page, loam: { owner } }) => {
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  // Other specs on this worker use up the owner's codes too (each its own), so how many are left depends on which ran
  // first: read it while still logged in, rather than assume 9.
  const { left } = await (await page.request.get('/ui/api/recovery-codes')).json();
  await page.context().clearCookies(); // as an expiry would, keeping the worker's session for its other specs

  await page.keyboard.press('n');
  await page.keyboard.type('Written before a recovery code');
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');

  const modal = page.getByRole('dialog', { name: 'Your session ended' });
  await expect(modal).toBeVisible();
  await modal.getByLabel('Username').fill(owner.username);
  await modal.getByLabel('Password').fill(owner.password);
  await modal.getByRole('button', { name: 'Lost your phone? Use a recovery code' }).click();
  await expect(modal.getByLabel('Recovery code')).toBeFocused();
  await modal.getByLabel('Recovery code').fill(owner.codes[9]); // the worker's last: no other spec uses its codes
  await modal.getByRole('button', { name: 'Log in' }).click();

  await expect(modal).toHaveCount(0);
  await expect(page.getByText(usedCodeNotice(left - 1))).toBeVisible();
  await expect.poll(async () => (await savedGoals(page)).filter((g) => g.title === 'Written before a recovery code').length).toBe(1);
  await removeGoals(page, (t) => t === 'Written before a recovery code');
});
