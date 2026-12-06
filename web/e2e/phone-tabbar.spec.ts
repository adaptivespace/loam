// On an Android phone the tab bar went missing on Daily. With 4 briefings or more, the hidden text in the
// phone's strip of briefings (absolutely positioned, so placed against the whole page) made the page wider than the
// screen, and a phone browser then widens the layout viewport to fit, which puts a fixed bar below the screen. A Pixel,
// emulated: on every tab, and on Daily with six briefings and one open in its frame, the page is as wide as the screen,
// the bar is wholly inside it, nothing is over it, and the page itself never scrolls. With a gesture bar and a camera
// cutout the bar's links stay clear of both.
//
// The bar holds five fixed tabs, the Inbox with its count and the four themes, each opening on the page you
// used last there; a theme's pages are the tabs across its top, and Search, Help and Settings are at the top right. No
// More sheet, no choosing: the labels at a large font, the theme you're in marked, Back, and a desktop without the bar.
import { devices, type Locator, type Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { createGoal, focusOn, keptBriefings, removeGoals, themeTabs, todayInLoam } from './helpers';

const { defaultBrowserType: _, ...pixel } = devices['Pixel 7'];
test.use(pixel);

test.afterEach(({ page }) => removeGoals(page, (t) => t === 'E2E phone briefing task'));

/** The bar spans the bottom of the viewport, is what a tap at its middle hits, and the page can't be scrolled. */
async function barInView(page: Page) {
  const bar = page.getByRole('navigation', { name: 'Sections' });
  await expect(bar).toBeInViewport({ ratio: 1 });
  const box = (await bar.boundingBox())!, vp = page.viewportSize()!;
  expect(box.x).toBe(0);
  expect(box.width).toBe(vp.width);
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeCloseTo(vp.height, 0);
  const state = await page.evaluate(() => {
    const bar = document.querySelector('nav[aria-label="Sections"]')!, r = bar.getBoundingClientRect();
    window.scrollTo(0, 10_000); // focus, find-in-page or a script could scroll it as well as this
    return { hit: bar.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)), scrollY: window.scrollY,
             overflow: document.scrollingElement!.scrollHeight - innerHeight };
  });
  expect(state).toEqual({ hit: true, scrollY: 0, overflow: 0 });
}

/** A section as a person reaches it: the Inbox by its tab, Settings at the top right, a page by its theme's tab
 *  in the bar, then its own across the top; its tab is then the current page. */
const THEME: Record<string, string> = { Horizons: 'Plan', Calendar: 'Plan', 'Daily briefing': 'Read', Reader: 'Read', Highlights: 'Read', Desk: 'Explore',
  Notes: 'Explore', Chat: 'Do', Contacts: 'Do' };
async function go(page: Page, section: string) {
  const bar = page.getByRole('navigation', { name: 'Sections' });
  if (section === 'Settings') return page.locator('header.themebar').getByRole('link', { name: 'Settings', exact: true }).click();
  if (section === 'Inbox') {
    await bar.getByRole('link', { name: /Inbox/ }).click();
    return expect(bar.getByRole('link', { name: /Inbox/ })).toHaveAttribute('aria-current', 'page');
  }
  await bar.getByRole('link', { name: THEME[section] }).click();
  const tab = themeTabs(page, THEME[section]).getByRole('link', { name: section, exact: true });
  await tab.click();
  await expect(tab).toHaveAttribute('aria-current', 'page');
  await expect(bar.getByRole('link', { name: THEME[section] })).toHaveAttribute('aria-current', 'true');
}

test('phone: the tab bar stays in view on every tab, on Daily with a briefing open too', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'E2E phone briefing task', horizon: 'day', date: todayInLoam() });
  // Six, the one opened last so it's the newest: the strip overflowed from the fourth on.
  const { cleanup } = await keptBriefings(page, 'e2e-phone-brief', ['b', 'c', 'd', 'e', 'f', 'The phone one.'], await freshCode());
  try {
    for (const section of ['Calendar', 'Horizons', 'Reader', 'Inbox', 'Daily briefing', 'Desk', 'Highlights', 'Notes', 'Contacts', 'Chat', 'Settings']) {
      await go(page, section);
      await barInView(page);
    }

    await go(page, 'Daily briefing');
    const mail = page.frameLocator('iframe').getByText('The phone one.');
    await expect(mail).toBeVisible();
    expect(await page.evaluate(() => innerWidth)).toBe(pixel.viewport.width);
    await barInView(page);
    await mail.click(); // the frame focused
    await barInView(page);

    // A short viewport (a small phone on its side): Daily's frame shrinks to fit, under the theme's tabs and over the bar
    // (360 px, not 300, now that the tabs take a row of their own above the page).
    await page.setViewportSize({ width: pixel.viewport.width, height: 360 });
    await barInView(page);
    const rect = (l: Locator) => l.evaluate((el) => el.getBoundingClientRect().toJSON());
    const frame = await rect(page.locator('iframe')), bar = await rect(page.getByRole('navigation', { name: 'Sections' }));
    expect(frame.bottom).toBeLessThanOrEqual(bar.top + 0.5); // ends above the bar, not just clipped under it
  } finally {
    await cleanup();
  }
});

test('phone: the tab bar keeps its links clear of a gesture bar and a camera cutout', async ({ page }) => {
  await page.goto('/');
  const insets = { bottom: 24, left: 30, right: 30 };
  try {
    await (await page.context().newCDPSession(page)).send('Emulation.setSafeAreaInsetsOverride', { insets });
  } catch (e) {
    test.skip(true, `this Chromium can't emulate safe-area insets: ${e}`);
  }
  await barInView(page);
  const links = await page.getByRole('navigation', { name: 'Sections' }).locator('a, button').evaluateAll((els) => els.map((a) => a.getBoundingClientRect().toJSON()));
  for (const r of links) expect(r.bottom).toBeLessThanOrEqual(pixel.viewport.height - insets.bottom);
  expect(links[0].left).toBeGreaterThanOrEqual(insets.left);
  expect(links.at(-1)!.right).toBeLessThanOrEqual(pixel.viewport.width - insets.right);
});

test.describe('five fixed tabs', () => {
  test.use({ viewport: { width: 360, height: 740 } });
  const bar = (page: Page) => page.getByRole('navigation', { name: 'Sections' });
  const cells = (page: Page) => bar(page).getByRole('link');

  test('the Inbox and the four themes, Plan on today’s Day focus; a theme opens on the page used last there; Back', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveURL(/#\/calendar$/); // no start page chosen: a phone on today's Day focus, as before
    await expect(focusOn(page, 'Day')).toBeAttached(); // in Calendar's folded list
    await expect(cells(page)).toHaveText(['Inbox', 'Plan', 'Read', 'Explore', 'Do']);
    await expect(bar(page).getByRole('button')).toHaveCount(0); // no More
    await expect(bar(page).getByRole('link', { name: 'Plan' })).toHaveAttribute('aria-current', 'true');
    await expect(themeTabs(page, 'Plan').getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');

    // Read opens on its first page; its Reader tab, then Explore; Read again is the Reader.
    await bar(page).getByRole('link', { name: 'Read' }).click();
    await expect(page).toHaveURL(/#\/daily$/);
    await themeTabs(page, 'Read').getByRole('link', { name: 'Reader' }).click();
    await expect(page).toHaveURL(/#\/reader$/);
    await bar(page).getByRole('link', { name: 'Explore' }).click();
    await expect(page).toHaveURL(/#\/desk$/);
    await expect(bar(page).getByRole('link', { name: 'Explore' })).toHaveAttribute('aria-current', 'true');
    await expect(bar(page).getByRole('link', { name: 'Read' })).not.toHaveAttribute('aria-current');
    await bar(page).getByRole('link', { name: 'Read' }).click();
    await expect(page).toHaveURL(/#\/reader$/);
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();

    // Settings at the top right: no tab is current there. Back leaves each page in turn.
    await page.locator('header.themebar').getByRole('link', { name: 'Settings', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
    await expect(bar(page).locator('[aria-current]')).toHaveCount(0);
    await page.goBack();
    await expect(page).toHaveURL(/#\/reader$/);
    await page.goBack();
    await expect(page).toHaveURL(/#\/desk$/);
  });

  test('five tabs: no label cut at 360px, at a large system font too, light and dark', async ({ page }) => {
    await page.goto('/#/inbox');
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      await page.reload();
      await expect(cells(page)).toHaveText(['Inbox', 'Plan', 'Read', 'Explore', 'Do']);
      // loam's type is in px, which a browser's font size doesn't scale: 1.3× the label's size stands in for a phone's
      // largest text (Android's "Largest" before its nonlinear scaling).
      for (const scale of [1, 1.3]) {
        await page.evaluate((s) => document.documentElement.style.setProperty('--fs-xs', `${11 * s}px`), scale);
        const cut = await bar(page).locator('.name').evaluateAll((els) => els.filter((s) => s.scrollWidth > s.clientWidth).map((s) => s.textContent));
        expect(cut, `${colorScheme} at ${scale}×`).toEqual([]);
      }
    }
  });

  test('nothing to choose: Appearance doesn’t show the tabs, and tabs chosen before are let go', async ({ page }) => {
    await page.goto('/#/settings/appearance');
    await page.evaluate(() => localStorage.setItem('loam.phone-tabs', JSON.stringify(['contacts', 'reader'])));
    await page.reload();
    await expect(page.getByRole('radiogroup', { name: 'Theme' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Phone tabs' })).toHaveCount(0); // fixed, so not shown
    await expect(cells(page)).toHaveText(['Inbox', 'Plan', 'Read', 'Explore', 'Do']);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
});

test.describe('on a desktop', () => {
  test.use({ viewport: { width: 1440, height: 900 }, isMobile: false, hasTouch: false });

  test('no tab bar; the left bar holds the same five', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('region', { name: 'Day' })).toBeVisible(); // no hash on a desktop: the board, as before
    await expect(page.getByRole('navigation', { name: 'Sections' })).toBeHidden();
    const main = page.getByRole('navigation', { name: 'Main' });
    await expect(main.getByRole('list').first().getByRole('link')).toHaveText(['Inbox', 'Plan', 'Read', 'Explore', 'Do']);
    await expect(main.getByRole('button')).toHaveText(['Search', 'Help']);
  });
});
