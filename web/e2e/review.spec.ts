// The daily review, the Highlights page's Review tab, on loam's own library (the server's
// /e2e/library), its highlights made ten days before the day reviewed (the server's clock, PUT /e2e/clock). The Review
// tab with what's left, a card at a time: answered by buttons and by keys, Undo, Open in article landing on the
// highlight, the end of the set, One more, Put back in a document's highlights view; at 360 px the answers a bar above
// the tab bar, a left swipe keeping one, and nothing scrolling sideways. Each test reviews a day of its own: a day's
// set is kept once picked.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const HTML = '<p>The first rule is to choose. You cannot read everything slowly.</p><p>Most of what arrives deserves a glance.</p>';
const [FIRST, SLOWLY, SECOND] = ['The first rule is to choose.', 'You cannot read everything slowly.', 'Most of what arrives deserves a glance.'];

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** Two documents and three highlights made at `made` (the server's clock there for it, and back at `day` after):
 *  FIRST and SECOND of "On choosing", then SLOWLY of "On slowness", the newest, so today's set is SLOWLY, SECOND, FIRST. */
async function seed(page: Page, made: string, day: string): Promise<{ choosing: string; slowness: string }> {
  await page.request.put('/e2e/clock', { params: { at: made } });
  const h = await writeHeaders(page);
  const add = async (title: string) => (await (await page.request.post('/e2e/library', { data: { title, author: 'Ana Example', html: HTML } })).json()).id as string;
  const [choosing, slowness] = [await add('On choosing'), await add('On slowness')];
  for (const [doc, content] of [[choosing, FIRST], [choosing, SECOND], [slowness, SLOWLY]]) {
    const made = await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content } });
    expect(made.status(), await made.text()).toBe(201);
  }
  await page.request.put('/e2e/clock', { params: { at: day } });
  return { choosing, slowness };
}

const passage = (page: Page) => page.locator('.review .card blockquote');
const where = (page: Page) => page.locator('.review .where');
const reviewTab = (page: Page) => page.locator('aside .tabs').getByRole('button', { name: /^Review/ });
const toast = (page: Page, text: string): Locator => page.getByRole('status').locator('.toast', { hasText: text });
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test('review today’s set by buttons and keys, Undo, Open in article, the end and Put back, on a desktop', async ({ page, pinClock }) => {
  await pinClock('2026-12-11T10:00:00+01:00');
  const { choosing, slowness } = await seed(page, '2026-12-01T10:00:00+01:00', '2026-12-11T10:00:00+01:00');
  await page.goto('/#/highlights');
  await expect(reviewTab(page)).toHaveText(/Review\s*,?\s*3/);
  await reviewTab(page).click();
  await expect(page).toHaveURL(/#\/highlights\/review$/);
  await expect(reviewTab(page)).toHaveAttribute('aria-pressed', 'true');
  await expect(passage(page)).toHaveText(SLOWLY);
  await expect(where(page)).toHaveText(/1 of 3/);
  await expect(page.locator('.review .source')).toHaveText('On slowness · Ana Example');
  await expect(page.locator('aside .day li')).toHaveCount(3);

  // Open in article: the article, at the highlight; the review is where it was.
  await page.getByRole('link', { name: 'Open in article' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${slowness}$`)); // its ?h= spent once it's there
  await expect(page.locator('article .body')).toContainText(SLOWLY);
  await page.goBack(); // to the review, on the Highlights page
  await expect(page).toHaveURL(/#\/highlights\/review$/);
  await expect(passage(page)).toHaveText(SLOWLY);

  // Keep by its button, and Undo in the toast.
  await page.getByRole('button', { name: 'Keep', exact: true }).click();
  await expect(passage(page)).toHaveText(SECOND);
  await expect(where(page)).toHaveText(/2 of 3/);
  await expect(reviewTab(page)).toHaveText(/2/);
  await toast(page, 'Kept').getByRole('button', { name: 'Undo' }).click();
  await expect(passage(page)).toHaveText(SLOWLY);
  await expect(where(page)).toHaveText(/1 of 3/);

  // A trackpad's swipe left keeps it; a mouse's wheel (sideways with Shift, or in lines) never does (the rules).
  const wheel = (init: { deltaX: number; shiftKey?: boolean; deltaMode?: number }) => page.locator('.review .card').evaluate(async (el, init) => {
    for (let i = 0; i < 6; i++) el.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, ...init }));
    await new Promise((ok) => setTimeout(ok, 300));
  }, init);
  await wheel({ deltaX: 60, shiftKey: true });
  await wheel({ deltaX: 60, deltaMode: 1 });
  await expect(passage(page)).toHaveText(SLOWLY);
  await wheel({ deltaX: 60 });
  await expect(passage(page)).toHaveText(SECOND);
  await toast(page, 'Kept').getByRole('button', { name: 'Undo' }).click();
  await expect(passage(page)).toHaveText(SLOWLY);

  // By keys: k keeps, u undoes it, Enter keeps, m more often, x not again; F2 (Rename elsewhere) doesn't keep.
  await expect(page.getByRole('button', { name: 'Keep', exact: true })).toBeFocused();
  await page.keyboard.press('F2');
  await expect(where(page)).toHaveText(/1 of 3/);
  await page.keyboard.press('k');
  await expect(passage(page)).toHaveText(SECOND);
  await page.keyboard.press('u');
  await expect(passage(page)).toHaveText(SLOWLY);
  await page.keyboard.press('Enter');
  await expect(passage(page)).toHaveText(SECOND);
  await page.keyboard.press('m');
  await expect(passage(page)).toHaveText(FIRST);
  await expect(toast(page, 'Coming back more often')).toBeVisible();
  await page.keyboard.press('x');

  // The end: what you reviewed and what's next; reloaded, the same.
  await expect(page.getByRole('heading', { name: 'Done for today' })).toBeFocused();
  await expect(page.locator('.review .end')).toContainText('You reviewed 3 highlights today. Nothing is due tomorrow.');
  await expect(reviewTab(page)).toHaveText(/^\s*Review\s*$/);
  const looks: string[] = [];
  page.on('request', (r) => new URL(r.url()).pathname === '/ui/api/reading/review' && looks.push(r.method()));
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Done for today' })).toBeVisible();
  expect(looks).toEqual(['GET']); // one look, the Review tab's own
  await page.getByRole('button', { name: 'One more' }).click();
  await expect(toast(page, 'Nothing more to review today')).toBeVisible();
  expect(await sideways(page)).toBeLessThanOrEqual(0);

  // Not again: its document's highlights view says so, and Put back brings it back.
  await page.goto(`/#/reader/${choosing}/highlights`);
  const first = page.locator('.end-view .hls li').filter({ hasText: FIRST });
  await expect(first).toContainText('Not in review');
  await expect(page.locator('.end-view .hls li').filter({ hasText: SECOND })).not.toContainText('Not in review');
  await first.getByRole('button', { name: 'Put back' }).click();
  await expect(toast(page, 'Back in your review')).toBeVisible();
  await expect(first).not.toContainText('Not in review');
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true });

  test('one card at a time, the answers above the tab bar, a left swipe keeps, nothing scrolls sideways, at 360 px', async ({ page, pinClock }) => {
    await pinClock('2026-12-25T10:00:00+01:00');
    await seed(page, '2026-12-15T10:00:00+01:00', '2026-12-25T10:00:00+01:00');
    await page.goto('/#/highlights');
    await reviewTab(page).click();
    await expect(passage(page)).toHaveText(SLOWLY);
    await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeHidden(); // the card has the screen
    const bar = (await page.locator('.review .answers').boundingBox())!;
    const tabs = (await page.locator('nav.tabbar').boundingBox())!;
    expect(bar.y + bar.height).toBeLessThanOrEqual(tabs.y + 1);
    for (const name of ['Keep', 'More often', 'Less often', 'Not again']) await expect(page.getByRole('button', { name, exact: true })).toBeInViewport();
    expect(await sideways(page)).toBeLessThanOrEqual(0);

    await page.getByRole('button', { name: 'Keep', exact: true }).tap();
    await expect(passage(page)).toHaveText(SECOND);

    // A short swipe snaps back; past 30% of the card it keeps it (real touch input, as reader.spec.ts's `finger`).
    const card = page.locator('.review .card');
    const box = (await card.boundingBox())!;
    const swipe = async (dx: number) => {
      const [x, y] = [box.x + box.width * 0.9, box.y + box.height / 2];
      const cdp = await page.context().newCDPSession(page);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
      for (let f = 1; f <= 8; f++) await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + (dx * f) / 8, y }] });
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await cdp.detach();
    };
    await swipe(-box.width * 0.15);
    await expect(card).toHaveCSS('translate', 'none');
    await expect(passage(page)).toHaveText(SECOND);
    await swipe(-box.width * 0.6);
    await expect(passage(page)).toHaveText(FIRST);
    await expect(toast(page, 'Kept')).toBeVisible();

    // Clicked from here on, not tapped: Chrome takes a tap this soon after a swipe as part of it, with no click.
    await page.getByRole('button', { name: 'Not again', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Done for today' })).toBeVisible();
    await expect(page.locator('.review .end')).toContainText('You reviewed 3 highlights today.');
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    // The list, folded beside the card (docs/UI.md rule 9): the strip opens it, and Esc or the tab already on, Review,
    // fold it again; Documents is Highlights.
    const strip = page.getByRole('button', { name: /^Highlights: show the list/ });
    const listTabs = page.locator('aside').getByRole('group', { name: 'Highlights' });
    await strip.click();
    await expect(listTabs).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(listTabs).toBeHidden();
    await expect(page.getByRole('heading', { name: 'Done for today' })).toBeVisible();
    await strip.click();
    await listTabs.getByRole('button', { name: /^Review/ }).click();
    await expect(listTabs).toBeHidden();
    await expect(page).toHaveURL(/#\/highlights\/review$/);
    await strip.click();
    await listTabs.getByRole('button', { name: 'Documents' }).click();
    await expect(page).toHaveURL(/#\/highlights$/);
    await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
  });
});
