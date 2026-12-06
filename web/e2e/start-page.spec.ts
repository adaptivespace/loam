// The start page, chosen in Settings → Appearance and kept in this browser. loam opens on it without an
// address, and the left bar's logo goes to it; with none chosen, a desktop opens on Horizons and a phone on today's Day
// focus, as before.
import { devices } from '@playwright/test';
import { expect, test } from './fixtures';
import { themeTabs } from './helpers';

const { defaultBrowserType: _, ...pixel } = devices['Pixel 7'];

test.describe('on a desktop', () => {
  test.use({ viewport: { width: 1440, height: 900 }, isMobile: false, hasTouch: false });

  test('none chosen is Horizons; the Reader chosen opens loam there, and the logo goes there', async ({ page }) => {
    await page.goto('/#/settings/appearance');
    const start = page.getByRole('combobox', { name: 'Start page' });
    await expect(start).toHaveValue('auto');
    await expect(start.locator('option:checked')).toHaveText('Default (Horizons)');
    await expect(start).toHaveAccessibleDescription('Where loam opens, and where its logo takes you.');
    // Default and the Inbox, then each theme's pages under its name
    expect(await start.evaluate((s) => [...s.children].map((c) => c instanceof HTMLOptGroupElement
      ? [c.label, [...c.querySelectorAll('option')].map((o) => o.text)] : (c as HTMLOptionElement).text))).toEqual(['Default (Horizons)', 'Inbox',
      ['Plan', ['Horizons', 'Calendar']], ['Read', ['Daily briefing', 'Reader', 'Highlights']], ['Explore', ['Desk', 'Notes']], ['Do', ['Chat', 'Contacts']]]);
    const logo = page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'loam' });
    await expect(logo).toHaveAttribute('href', '#/');
    await expect(logo).toHaveAttribute('title', 'Start page: Horizons');

    await start.selectOption({ label: 'Reader' });
    await expect(logo).toHaveAttribute('href', '#/reader');
    await expect(logo).toHaveAttribute('title', 'Start page: Reader');
    await logo.click();
    await expect(page).toHaveURL(/#\/reader$/);

    // Kept in this browser: a fresh start without an address opens the Reader; a link to a section still opens it.
    await page.goto('/');
    await expect(page).toHaveURL(/#\/reader$/);
    await page.goto('/#/highlights');
    await expect(page).toHaveURL(/#\/highlights$/);
    await logo.click();
    await expect(page).toHaveURL(/#\/reader$/);
  });

  test('Calendar chosen: the logo opens today’s Day focus, as its button does; Horizons back at #/', async ({ page }) => {
    await page.goto('/#/settings/appearance');
    const start = page.getByRole('combobox', { name: 'Start page' });
    await start.selectOption({ label: 'Calendar' });
    const logo = page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'loam' });
    await logo.click();
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(themeTabs(page, 'Plan').getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');
    await page.goto('/'); // opened without an address, a desktop too goes there now
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(themeTabs(page, 'Plan').getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');

    await page.goto('/#/settings/appearance');
    await start.selectOption({ label: 'Horizons' });
    await logo.click();
    await expect(page).toHaveURL(/#\/$/);
    await expect(themeTabs(page, 'Plan').getByRole('link', { name: 'Horizons' })).toHaveAttribute('aria-current', 'page');
  });
});

test.describe('on a phone', () => {
  test.use(pixel);

  test('none chosen is today’s Day focus; a choice wins over it', async ({ page }) => {
    await page.goto('/#/settings/appearance');
    const start = page.getByRole('combobox', { name: 'Start page' });
    await expect(start.locator('option:checked')).toHaveText('Default (Calendar)');
    await start.selectOption({ label: 'Highlights' });
    await page.goto('/');
    await expect(page).toHaveURL(/#\/highlights$/);

    // Default again: no choice.
    await page.goto('/#/settings/appearance');
    await expect(start).toHaveValue('highlights');
    await start.selectOption({ label: 'Default (Calendar)' });
    expect(await page.evaluate(() => localStorage.getItem('loam.start-page'))).toBeNull();
    await page.goto('/');
    await expect(page).toHaveURL(/#\/calendar$/);
  });
});
