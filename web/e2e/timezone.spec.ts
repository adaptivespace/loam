// ADR 0059: Settings → Appearance → Timezone. Without LOAM_TIMEZONE the zone is a setting: a name loam doesn't know
// is refused in plain words, and one it knows is saved with the keyboard and is the clock at once, with no restart.
// With LOAM_TIMEZONE set (fresh.ts's servers' Europe/Berlin), Settings shows that zone and offers no change. On a
// desktop and on a 360px phone, each on a fresh server.
import type { Page } from '@playwright/test';
import { expect, fits, test } from './fresh';
import { firstRun } from './loam';

test.describe.configure({ timeout: 60_000 });

const zoneOf = async (page: Page) => (await (await page.request.get('/ui/api/me')).json()).timezone;

for (const phone of [false, true]) {
  test.describe(phone ? '360px phone' : 'desktop', () => {
    if (phone) test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

    test.describe('no LOAM_TIMEZONE', () => {
      test.use({ freshEnv: { LOAM_TIMEZONE: '' } });

      test('a zone loam doesn’t know is refused; one it knows is the clock at once', async ({ page, fresh }) => {
        await firstRun(page, fresh.token);
        await page.goto('/#/settings/appearance');
        const field = page.getByRole('combobox', { name: 'Timezone' });
        await expect(field).toHaveValue('UTC');
        await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled(); // nothing changed yet
        await fits(page);

        await field.fill('Mars/Olympus_Mons');
        await field.press('Enter');
        await expect(page.getByRole('alert')).toHaveText('“Mars/Olympus_Mons” isn\'t a timezone loam knows: use a name like Europe/Berlin, America/New_York or UTC');
        await expect(field).toHaveAttribute('aria-invalid', 'true');
        expect(await zoneOf(page)).toBe('UTC');

        await field.fill('Pacific/Auckland');
        await field.press('Tab'); // the keyboard's way: from the field to Save
        await expect(page.getByRole('button', { name: 'Save' })).toBeFocused();
        await page.keyboard.press('Enter');
        await expect(page.getByRole('status').filter({ hasText: 'Saved' })).toHaveText('Saved: loam’s clock is on Pacific/Auckland now.');
        await expect(page.getByRole('alert')).toHaveCount(0);
        expect(await zoneOf(page)).toBe('Pacific/Auckland'); // the server's clock, the same process: no restart
        await fits(page);

        await page.reload();
        await expect(field).toHaveValue('Pacific/Auckland'); // stored
      });
    });

    test('LOAM_TIMEZONE set: Settings shows its zone and can’t change it', async ({ page, fresh }) => {
      await firstRun(page, fresh.token);
      await page.goto('/#/settings/appearance');
      await expect(page.getByText('loam runs on Europe/Berlin. It’s set by LOAM_TIMEZONE in loam’s environment, so it can’t be changed here: change it there, then restart loam.')).toBeVisible();
      await expect(page.getByRole('combobox', { name: 'Timezone' })).toHaveCount(0);
      await fits(page);
    });
  });
}
