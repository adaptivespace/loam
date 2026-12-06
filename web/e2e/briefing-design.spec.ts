// The briefing reads like the Reader. Its preview, in the Daily briefing’s settings, is on its paper, in its serif, with
// no sideways scroll, desktop and 360 px; and in loam's theme, which can differ from the OS's, as it changes.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';

const PAPER = { light: 'rgb(249, 247, 243)', dark: 'rgb(27, 26, 23)' }; // --paper, as briefing.PALETTE has it

async function preview(page: Page) {
  await page.goto('/#/daily/settings');
  await page.getByRole('tab', { name: 'Sections' }).click(); // the mail shows from Sections on
  const mail = page.frameLocator('iframe[title="Preview of the briefing"]');
  await expect(mail.locator('h2')).toBeVisible();
  return mail;
}

test('the preview is on the paper, in the serif, and follows loam’s theme, not the OS’s', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.addInitScript(() => localStorage.setItem('loam.theme', 'light'));
  const mail = await preview(page);
  await expect(mail.locator('div.paper')).toHaveCSS('background-color', PAPER.light);
  expect(await mail.locator('h2').evaluate((h) => getComputedStyle(h).fontFamily)).toMatch(/^"EB Garamond"/);
  expect(await mail.locator('h3').first().evaluate((h) => getComputedStyle(h).fontWeight)).toBe('500');
  await page.evaluate(() => window.loamTheme?.set('dark')); // as Settings → Appearance does, the page open
  await expect(mail.locator('div.paper')).toHaveCSS('background-color', PAPER.dark);
  await page.evaluate(() => window.loamTheme?.set('system')); // the OS's: dark here
  await page.emulateMedia({ colorScheme: 'light' });
  await expect(mail.locator('div.paper')).toHaveCSS('background-color', PAPER.light);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the preview at 360 px, with no sideways scroll, in the dark theme too', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('loam.theme', 'dark'));
    const mail = await preview(page);
    await expect(mail.locator('div.paper')).toHaveCSS('background-color', PAPER.dark);
    await expect(mail.locator('div.paper')).toHaveCSS('color', 'rgb(236, 233, 226)'); // its ink
    expect(await mail.locator('html').evaluate((h) => h.scrollWidth - h.clientWidth)).toBeLessThanOrEqual(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  });
});
