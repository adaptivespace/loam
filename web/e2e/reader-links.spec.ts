// A click on a web link in an article's text offers Save to loam or Open in browser, in a menu at the link (on a
// phone, a sheet at the pane's foot). Save keeps the page in the background (server.py's fake public web, as
// reader-save-feeds.spec.ts): you stay where you were, and a toast says so, with Open; saved already, or refused, it
// says that. Open in browser, a Ctrl/Cmd-click and the refused save's toast open a new tab. Enter, the arrow keys and
// Escape; a click outside or a scroll closes it; a mail link is the browser's; no motion under reduced motion. Desktop
// and phone. The library and the fake web go back as they were after each test.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { facesLoaded } from './helpers';

const CAFE = 'https://news.example/p/cafe'; // the fake web's article: "The café opens"
const GONE = 'https://news.example/p/gone'; // nothing there: loam can't fetch it
const FILL = (n: number) => Array.from({ length: n }, (_, i) => `<p>Paragraph ${i}: the letter goes on about the street, its shops and the people in them.</p>`).join('');
const HTML = `${FILL(20)}<p>Read about <a href="${CAFE}">the café</a>, <a href="${GONE}">a lost page</a> or <a href="mailto:ana@news.example">write to Ana</a>.</p>${FILL(20)}`;

test.afterEach(async ({ page }) => {
  for (const path of ['/e2e/library', '/e2e/web']) {
    const res = await page.request.delete(path);
    expect.soft(res.ok(), `cleanup: DELETE ${path}: ${res.status()}`).toBe(true);
  }
});

/** The letter open in its own faces, scrolled so its links are in view; the browser's new tabs answered here, not by
 *  the network. */
async function open(page: Page): Promise<Locator> {
  await page.context().route('https://news.example/**', (route) => route.fulfill({ contentType: 'text/html', body: '<p>Elsewhere</p>' }));
  await page.goto('/');
  const made = await page.request.post('/e2e/library', { data: { title: 'A letter with links', author: 'Ana Example', html: HTML } });
  expect(made.ok()).toBe(true);
  await page.goto(`/#/reader/${(await made.json()).id}`);
  const article = page.locator('article .body');
  const cafe = article.getByRole('link', { name: 'the café' });
  await expect(cafe).toHaveAttribute('aria-haspopup', 'menu');
  await facesLoaded(page);
  await cafe.scrollIntoViewIfNeeded();
  return article;
}

const scrollTop = (page: Page) => page.locator('.pane .scroll').evaluate((el) => el.scrollTop);
const menuOf = (page: Page) => page.getByRole('menu');

for (const [device, use] of [['desktop', {}], ['phone', { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true }]] as const) {
  test.describe(`a link in an article, ${device}`, () => {
    test.use(use);
    const press = (l: Locator) => (device === 'phone' ? l.tap() : l.click());

    test('a click opens its menu; Save to loam keeps the page where you are, Open goes to it; again, it’s in your library already', async ({ page }) => {
      const article = await open(page);
      const cafe = article.getByRole('link', { name: 'the café' });
      const url = page.url();
      await press(cafe);
      const menu = menuOf(page);
      await expect(menu).toHaveAccessibleName(CAFE);
      await expect(menu.getByRole('menuitem')).toHaveText(['Save to loam', 'Open in browser']);
      if (device === 'phone') { // the sheet at the pane's foot, its full width
        const [box, pane] = [await menu.boundingBox(), await page.locator('.pane').boundingBox()];
        expect(box!.width).toBeGreaterThan(pane!.width - 24);
        expect(pane!.y + pane!.height - (box!.y + box!.height)).toBeLessThan(16);
      } else { // under the link
        const [box, link] = [await menu.boundingBox(), await cafe.boundingBox()];
        expect(Math.abs(box!.x - link!.x)).toBeLessThan(2);
        expect(box!.y).toBeGreaterThan(link!.y + link!.height - 1);
      }
      // Taken with the menu open: any scroll closes it (the press itself may scroll, as Playwright retries one).
      const at = await scrollTop(page);
      await press(menu.getByRole('menuitem', { name: 'Save to loam' }));
      await expect(menu).toHaveCount(0);
      const toast = page.getByRole('status').locator('.toast', { hasText: 'Saved to your library: The café opens' });
      await expect(toast).toBeVisible();
      expect(page.url()).toBe(url);
      expect(await scrollTop(page)).toBe(at);
      await expect(page.locator('aside .item', { hasText: 'The café opens' })).toHaveCount(1); // in the list (hidden beside the article on a phone)

      await press(cafe);
      await press(menuOf(page).getByRole('menuitem', { name: 'Save to loam' }));
      await expect(page.getByRole('status').locator('.toast', { hasText: 'Already in your library: The café opens' })).toBeVisible();

      await toast.getByRole('button', { name: 'Open' }).click();
      await expect(page).toHaveURL(/#\/reader\/[0-9a-z]{20,40}$/);
      expect(page.url()).not.toBe(url);
      await expect(page.locator('article > h1')).toHaveText(/^The café opens/);
    });

    test('a refused save says why and offers the browser; Open in browser opens a new tab, loam stays put', async ({ page }) => {
      const article = await open(page);
      const url = page.url();
      await press(article.getByRole('link', { name: 'a lost page' }));
      await press(menuOf(page).getByRole('menuitem', { name: 'Save to loam' }));
      const refused = page.getByRole('status').locator('.toast.error', { hasText: 'loam couldn\'t fetch that page' });
      await expect(refused).toBeVisible();
      let popup = page.waitForEvent('popup');
      await refused.getByRole('button', { name: 'Open in browser' }).click();
      expect((await popup).url()).toBe(GONE);

      await press(article.getByRole('link', { name: 'the café' }));
      await expect(menuOf(page)).toBeVisible();
      const at = await scrollTop(page); // with the menu open, as above
      popup = page.waitForEvent('popup');
      await press(menuOf(page).getByRole('menuitem', { name: 'Open in browser' }));
      expect((await popup).url()).toBe(CAFE);
      await expect(menuOf(page)).toHaveCount(0);
      expect(page.url()).toBe(url);
      expect(await scrollTop(page)).toBe(at);
    });

    test('a Ctrl/Cmd-click opens a new tab at once, a mail link is the browser’s; a click outside or a scroll closes the menu', async ({ page }) => {
      const article = await open(page);
      const cafe = article.getByRole('link', { name: 'the café' });
      const tab = page.context().waitForEvent('page');
      await cafe.click({ modifiers: ['ControlOrMeta'] });
      await expect(await tab).toHaveURL(CAFE);
      await expect(menuOf(page)).toHaveCount(0);

      // The mail link's click isn't taken: the browser would open the mail app (stopped here, after the page is done).
      const prevented = await article.getByRole('link', { name: 'write to Ana' }).evaluate((a) => {
        let seen = true; // loam prevented its default
        document.addEventListener('click', (e) => { seen = e.defaultPrevented; e.preventDefault(); }, { once: true });
        (a as HTMLElement).click();
        return seen;
      });
      expect(prevented).toBe(false);
      await expect(menuOf(page)).toHaveCount(0);

      await press(cafe);
      await expect(menuOf(page)).toBeVisible();
      await press(page.locator('article h1'));
      await expect(menuOf(page)).toHaveCount(0);
      await press(cafe);
      await expect(menuOf(page)).toBeVisible();
      await page.locator('.pane .scroll').evaluate((el) => el.scrollBy(0, 40));
      await expect(menuOf(page)).toHaveCount(0);
    });

    test('by keys: Enter opens it at Save to loam, the arrows move, Escape closes it back on the link', async ({ page }) => {
      const article = await open(page);
      const cafe = article.getByRole('link', { name: 'the café' });
      await cafe.focus();
      await page.keyboard.press('Enter');
      const menu = menuOf(page);
      const [save, browser] = [menu.getByRole('menuitem', { name: 'Save to loam' }), menu.getByRole('menuitem', { name: 'Open in browser' })];
      await expect(save).toBeFocused();
      await page.keyboard.press('ArrowDown');
      await expect(browser).toBeFocused();
      await page.keyboard.press('ArrowDown');
      await expect(save).toBeFocused();
      await page.keyboard.press('ArrowUp');
      await expect(browser).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(menu).toHaveCount(0);
      await expect(cafe).toBeFocused();
      await expect(page).toHaveURL(/#\/reader\/[0-9a-z]{20,40}$/); // Escape left nothing else

      await page.keyboard.press('Enter');
      await expect(save).toBeFocused();
      await page.keyboard.press('Tab'); // closes it back on the link, and moves on from there
      await expect(menu).toHaveCount(0);
      await expect(article.getByRole('link', { name: 'a lost page' })).toBeFocused();

      await cafe.focus();
      await page.keyboard.press('Enter');
      await page.keyboard.press('Enter'); // Save to loam
      await expect(page.getByRole('status').locator('.toast', { hasText: 'Saved to your library: The café opens' })).toBeVisible();
      await expect(cafe).toBeFocused();
    });

    test('a highlighted link still opens its menu on a click; under reduced motion the menu has none', async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      const article = await open(page);
      await article.locator('p', { hasText: 'Read about' }).evaluate((p) => getSelection()!.selectAllChildren(p));
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await page.keyboard.press('Shift+ArrowLeft'); // ends the selection as the keyboard does: it's highlighted
      await expect(page.getByRole('status').locator('.toast', { hasText: 'Highlighted' })).toBeVisible();
      await press(article.getByRole('link', { name: 'the café' }));
      const menu = menuOf(page);
      await expect(menu).toBeVisible();
      expect(await menu.evaluate((el) => getComputedStyle(el).animationDuration)).toBe('0s');
    });
  });
}
