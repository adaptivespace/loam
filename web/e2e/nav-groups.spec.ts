// The sections in four themes. The left bar (docs/UI.md rules 1–5), an 84 px rail, holds the Inbox with its
// count, then Plan, Read, Explore and Do, each its icon above its name; at its bottom, below a line, Search, Settings and
// Help. A theme's pages are the tabs across its top (Plan: Horizons, Calendar; Read: Daily briefing, Reader, Highlights;
// Explore: Desk, Knowledge; Do: Chat, Contacts), the one you're on the current page, and a theme opens on the page you
// used last there. Settings has five groups (loam, You, Connections, Agents, Safety), About first; About you is "User &
// Memory"; the Daily briefing, the Reader and the Desk have their settings on their pages, behind a ⋯. On a phone, Search, Help and
// Settings are at the top right of every page (phone-tabbar.spec.ts has the tab bar).
import { type Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { themeTabs } from './helpers';

const main = (page: Page) => page.getByRole('navigation', { name: 'Main' });

test.describe('on a desktop', () => {
  test.use({ viewport: { width: 1440, height: 900 }, isMobile: false, hasTouch: false });
  test.afterEach(({ page }) => page.evaluate(() => localStorage.clear()));

  test('the left bar: the Inbox and four themes, then Search, Settings and Help; each theme its pages as tabs', async ({ page }) => {
    await page.goto('/');
    expect((await main(page).boundingBox())!.width).toBe(84);
    await expect(main(page).getByRole('img', { name: 'loam' })).toBeVisible(); // the logo is named loam
    await expect(main(page).getByRole('list').first().getByRole('listitem')).toHaveText(['Inbox', 'Plan', 'Read', 'Explore', 'Do']);
    await expect(main(page).locator('.bottom li')).toHaveText(['Search', 'Settings', 'Help']);

    // Horizons, in Plan: the theme is current, and its tab is the page.
    await expect(main(page).getByRole('link', { name: 'Plan' })).toHaveAttribute('aria-current', 'true');
    await expect(themeTabs(page, 'Plan').getByRole('link')).toHaveText(['Horizons', 'Calendar']);
    await expect(themeTabs(page, 'Plan').getByRole('link', { name: 'Horizons' })).toHaveAttribute('aria-current', 'page');

    // Each theme opens on its first page, its tabs in order, only its own; the Desk is in Explore, Contacts in Do.
    for (const [theme, url, tabs] of [['Read', /#\/daily$/, ['Daily briefing', 'Reader', 'Highlights']], ['Explore', /#\/desk$/, ['Desk', 'Notes']],
      ['Do', /#\/chat$/, ['Chat', 'Contacts']]] as const) {
      await main(page).getByRole('link', { name: theme }).click();
      await expect(page).toHaveURL(url);
      await expect(main(page).getByRole('link', { name: theme })).toHaveAttribute('aria-current', 'true');
      await expect(main(page).locator('[aria-current]')).toHaveCount(1);
      await expect(themeTabs(page, theme).getByRole('link')).toHaveText([...tabs]);
      await expect(themeTabs(page, theme).getByRole('link', { name: tabs[0], exact: true })).toHaveAttribute('aria-current', 'page');
      await expect(page.getByRole('heading', { name: tabs[0], level: 1, exact: true })).toBeVisible(); // the page's title is its tab's name
      await expect(themeTabs(page, 'Plan')).toHaveCount(0);
    }

    // A theme opens on the page you used last there, after a reload too; the Inbox and Settings are in none.
    await main(page).getByRole('link', { name: 'Read' }).click();
    await themeTabs(page, 'Read').getByRole('link', { name: 'Reader' }).click();
    await expect(page).toHaveURL(/#\/reader$/);
    await main(page).getByRole('link', { name: /Inbox/ }).click();
    await expect(main(page).getByRole('link', { name: /Inbox/ })).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('header.themebar')).toBeHidden(); // no theme, no tabs
    await page.reload();
    await expect(main(page).getByRole('link', { name: 'Read' })).toHaveAttribute('href', '#/reader');
    await main(page).getByRole('link', { name: 'Read' }).click();
    await expect(page).toHaveURL(/#\/reader$/);
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();

    // Calendar, used last in Plan: Plan opens on today's Day focus.
    await page.goto('/#/calendar/week');
    await main(page).getByRole('link', { name: 'Read' }).click();
    await main(page).getByRole('link', { name: 'Plan' }).click();
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(themeTabs(page, 'Plan').getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');
  });

  test('Search and Help at the bottom, below the line: the palette and the shortcuts on any page, as Ctrl K and ? do', async ({ page }) => {
    await page.goto('/#/contacts');
    const search = main(page).getByRole('button', { name: 'Search' });
    await search.click();
    await expect(page.getByRole('combobox', { name: 'Search' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Search' })).toHaveCount(0);

    const help = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    const button = main(page).getByRole('button', { name: 'Help' });
    await button.click();
    await expect(help).toBeVisible();
    await expect(help).toBeFocused(); // a modal takes the focus, and gives it back
    await page.keyboard.press('Escape');
    await expect(help).toHaveCount(0);
    await expect(button).toBeFocused();
    await page.keyboard.press('?'); // rule 20: on every page, not only the planner's and the Reader's
    await expect(help).toBeVisible();
    await page.keyboard.press('?');
    await expect(help).toHaveCount(0);
    // The planner's overlay doesn't carry it (rule 17).
    await main(page).getByRole('link', { name: 'Plan' }).click();
    await expect(page.getByRole('region', { name: 'Day' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'Keyboard shortcuts' })).toHaveCount(0);
  });

  test('Settings: five groups, User & Memory where About you was, and About first', async ({ page }) => {
    await page.goto('/#/settings');
    const nav = page.getByRole('navigation', { name: 'Settings' });
    const groups = { loam: ['About', 'Appearance', 'Backups', /^Setup/], You: ['Addresses', 'Tags', 'Password', 'Sign-in and devices'],
      Connections: ['Sources', 'Shared links', 'Shared calendars'], Agents: ['Providers', 'Agents', 'Channels', 'Skills', 'User & Memory'],
      Safety: ['Who can see what', /^Approval rules/, 'Secrets'] };
    await expect(nav.locator('.label')).toHaveText(Object.keys(groups));
    for (const [name, links] of Object.entries(groups)) await expect(nav.getByRole('list', { name }).getByRole('link')).toHaveText(links);
    await expect(nav.getByRole('link', { name: 'About', exact: true })).toHaveAttribute('aria-current', 'page'); // the first
    await expect(main(page).getByRole('link', { name: 'Settings', exact: true })).toHaveAttribute('aria-current', 'page');
    await nav.getByRole('link', { name: 'User & Memory' }).click();
    await expect(page).toHaveURL(/#\/settings\/memory$/); // #/settings/about before an earlier change
    await expect(page.getByRole('heading', { name: 'User & Memory', level: 1 })).toBeVisible();
    // About: the licence, and the source of the version running (AGPL-3.0 §13). This loam's build said no version, so
    // the link is the repository's, LOAM_SOURCE_URL's default.
    await nav.getByRole('link', { name: 'About', exact: true }).click();
    await expect(page).toHaveURL(/#\/settings\/version$/);
    await expect(page.getByRole('heading', { name: 'About', level: 1 })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Source code', exact: true })).toHaveAttribute('href', 'https://github.com/adaptivespace/loam');
  });

  test('a page’s own settings: the ⋯ on the Daily briefing, the Reader and the Desk, and back to the page', async ({ page }) => {
    const bar = page.locator('header.themebar');
    for (const [theme, tab, at] of [['Read', 'Daily briefing', 'daily'], ['Read', 'Reader', 'reader'], ['Explore', 'Desk', 'desk']] as const) {
      await page.goto(`/#/${at}`);
      await bar.getByRole('link', { name: `${tab} settings` }).click();
      await expect(page).toHaveURL(new RegExp(`#/${at}/settings$`));
      await expect(page.getByRole('heading', { name: `${tab} settings`, level: 1 })).toBeVisible();
      await expect(themeTabs(page, theme).getByRole('link', { name: tab })).toHaveAttribute('aria-current', 'page'); // still on its page
      await expect(bar.getByRole('link', { name: `${tab} settings` })).toHaveAttribute('aria-current', 'page');
      await page.locator('a.back', { hasText: tab }).click(); // the way back, to the page
      await expect(page).toHaveURL(new RegExp(`#/${at}$`));
    }
    for (const none of ['/#/', '/#/highlights', '/#/knowledge', '/#/chat', '/#/inbox', '/#/settings']) { // no settings of their own
      await page.goto(none);
      await expect(bar.getByRole('link', { name: /settings$/ }), none).toHaveCount(0);
    }
  });
});

test.describe('on a phone, 360 px', () => {
  test.use({ viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });
  const top = (page: Page) => page.locator('header.themebar'); // ThemeBar's

  test('Search, Help and Settings at the top right of every page, the Inbox’s and Settings’ too', async ({ page }) => {
    for (const at of ['/#/', '/#/reader', '/#/inbox', '/#/settings']) {
      await page.goto(at);
      await expect(top(page).getByRole('button', { name: 'Search' })).toBeVisible();
      await expect(top(page).getByRole('button', { name: 'Help' })).toBeVisible();
      await expect(top(page).getByRole('link', { name: 'Settings', exact: true })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), at).toBe(true);
    }
    await expect(top(page).getByRole('link', { name: 'Settings', exact: true })).toHaveAttribute('aria-current', 'page');
    await top(page).getByRole('button', { name: 'Search' }).click();
    await expect(page.getByRole('combobox', { name: 'Search' })).toBeFocused();
    await page.keyboard.press('Escape');
    await top(page).getByRole('button', { name: 'Help' }).click();
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
    await page.keyboard.press('Escape');
    await page.goto('/#/reader');
    await top(page).getByRole('link', { name: 'Reader settings' }).click(); // the page's own, its ⋯ before the icons
    await expect(page.getByRole('heading', { name: 'Reader settings', level: 1 })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await top(page).getByRole('link', { name: 'Settings', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
  });

  test('the Settings index shows its five groups', async ({ page }) => {
    await page.goto('/#/settings');
    const nav = page.getByRole('navigation', { name: 'Settings' });
    await expect(nav.locator('.label')).toHaveText(['loam', 'You', 'Connections', 'Agents', 'Safety']);
    await expect(nav.getByRole('link', { name: 'User & Memory' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
});
