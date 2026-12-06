// Highlights, a section of its own right after the Reader, on loam's own library (the server's /e2e/library).
// Its Documents tab lists the documents that have highlights, Archive's too, and a search among them; one opens its
// highlights view in the Reader, with that list beside it: Next, Archive and the way back go on through it, and the
// Read theme's tabs say Highlights. Its Review tab is review.spec.ts's. The Reader keeps only its Unread tab. The
// Reader's old addresses redirect. At 360 px: Highlights under Read, the list and a document's view, and nothing
// scrolling sideways.
import type { Page, Route } from '@playwright/test';
import { expect, test } from './fixtures';
import { themeTabs } from './helpers';
import { writeHeaders } from './helpers';

const HTML = '<p>The first rule is to choose. You cannot read everything slowly.</p><p>Most of what arrives deserves a glance.</p>';

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** Three documents: "On choosing" with two highlights, "On slowness" with one and archived, "Unmarked" with none. */
async function seed(page: Page): Promise<{ choosing: string; slowness: string }> {
  const h = await writeHeaders(page);
  const add = async (title: string) => (await (await page.request.post('/e2e/library', { data: { title, author: 'Ana Example', html: HTML } })).json()).id as string;
  const [choosing, slowness] = [await add('On choosing'), await add('On slowness')];
  await add('Unmarked');
  for (const [doc, content] of [[choosing, 'The first rule is to choose.'], [choosing, 'Most of what arrives deserves a glance.'],
    [slowness, 'You cannot read everything slowly.']]) {
    const made = await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content } });
    expect(made.status(), await made.text()).toBe(201);
  }
  const archived = await page.request.patch(`/ui/api/reading/documents/${slowness}`, { headers: h, data: { location: 'archive' } });
  expect(archived.status(), await archived.text()).toBe(200);
  return { choosing, slowness };
}

const tabs = (page: Page) => page.locator('aside').getByRole('group', { name: 'Highlights' }).getByRole('button');
const items = (page: Page) => page.locator('aside .item');
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

const view = (page: Page) => page.locator('.end-view');
const read = (page: Page) => themeTabs(page, 'Read');

/** A document opened from Documents stays in Highlights: Next is the list's next document's highlights view,
 *  Archive lands there too (or on the list, after the last), and the way back is Highlights. The list's order is
 *  newest saved first, read from the page. */
async function fromByDocument(page: Page, ids: Record<string, string>, phone: boolean) {
  await page.goto('/#/highlights');
  await expect(items(page)).toHaveCount(2);
  const [first, second] = (await items(page).locator('.t').allTextContents()).map((t) => t.replace(/^Unread: /, '').trim());
  const at = (title: string) => new RegExp(`#/reader/${ids[title]}/highlights\\?from=highlights$`);

  await items(page).filter({ hasText: first }).click();
  await expect(page).toHaveURL(at(first));
  await expect(view(page).getByRole('heading', { name: first, level: 2 })).toBeVisible();
  await expect(read(page).getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(read(page).getByRole('link', { name: 'Reader', exact: true })).not.toHaveAttribute('aria-current');
  if (!phone) {
    // Beside it, Highlights' list, this document marked, as the Reader's Highlights tab was.
    await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
    await expect(items(page).filter({ hasText: first })).toHaveAttribute('aria-current', 'page');
  }

  // Next: the list's next document, its highlights view; the last has none.
  await view(page).getByRole('link', { name: `Next: ${second}` }).click();
  await expect(page).toHaveURL(at(second));
  await expect(view(page).getByRole('heading', { name: second, level: 2 })).toBeVisible();
  await expect(view(page).locator('.next')).toHaveCount(0);
  if (!phone) await expect(items(page).filter({ hasText: second })).toHaveAttribute('aria-current', 'page');

  // Archive "On choosing", the one in the Inbox: it lands on the list's next, or on the list after the last.
  await page.goto(`/#/reader/${ids['On choosing']}/highlights?from=highlights`);
  await view(page).getByRole('button', { name: 'Archive' }).click();
  await expect(page.getByRole('status').locator('.toast', { hasText: 'Archived' })).toBeVisible();
  if (first === 'On choosing') await expect(page).toHaveURL(at(second));
  else await expect(page).toHaveURL(/#\/highlights$/);

  // The way back is Highlights; the archived one is listed there, tagged.
  if (first === 'On choosing' && phone) await page.keyboard.press('Escape');
  else if (first === 'On choosing') await read(page).getByRole('link', { name: 'Highlights', exact: true }).click();
  await expect(page).toHaveURL(/#\/highlights$/);
  await expect(items(page).filter({ hasText: 'On choosing' }).locator('.place')).toHaveText(['Article', 'Archive']);
}

test('Highlights follows the Reader; Documents lists what you highlighted, Archive’s too, and opens its view in the Reader', async ({ page }) => {
  const { choosing } = await seed(page);
  await page.goto('/#/reader');
  // Highlights right after the Reader, in Read: drawn once the session is known.
  await expect(read(page).getByRole('link')).toHaveText(['Daily briefing', 'Reader', 'Highlights']);
  // The Reader keeps reading: its Unread tab, no Highlights or Review tab.
  await expect(page.locator('aside').getByRole('group', { name: 'Reader' }).getByRole('button')).toHaveText([/^Unread\s*2$/, 'Sources']);
  await expect(page.locator('aside').getByRole('button', { name: /^(Highlights|Review)/ })).toHaveCount(0);

  await read(page).getByRole('link', { name: 'Highlights', exact: true }).click();
  await expect(page).toHaveURL(/#\/highlights$/);
  await expect(read(page).getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
  await expect(tabs(page)).toHaveText([/^Documents$/, /^Review/, /^Favorites$/, /^Sources$/]);
  await expect(tabs(page).first()).toHaveAttribute('aria-pressed', 'true');
  // The four fit the list on one line: each tab one line high, the last inside the list's padding (ListPane's
  // scroller, .content, 16 px a side of 320).
  const boxes = await tabs(page).evaluateAll((els) => els.map((e) => e.getBoundingClientRect()));
  const inner = await page.locator('aside .content').evaluate((e) => e.getBoundingClientRect().right - parseFloat(getComputedStyle(e).paddingRight));
  expect(new Set(boxes.map((b) => b.top)).size).toBe(1);
  for (const b of boxes) expect(b.height).toBe(28);
  expect(boxes[3].right).toBeLessThanOrEqual(inner);
  await expect(items(page)).toHaveCount(2);
  // How many: in the search box and the title's meta line (docs/UI.md rule 10), not on the tab; over the list only
  // what a search or a filter leaves.
  await expect(page.getByRole('searchbox', { name: 'Find a document you highlighted' })).toHaveAttribute('placeholder', 'Find among 2 documents');
  await expect(page.locator('aside .head .meta')).toHaveText(/^2 documents( · \d+ to review)?$/);
  await expect(page.locator('aside .count')).toHaveCount(0);
  await expect(items(page).filter({ hasText: 'Unmarked' })).toHaveCount(0);
  await expect(items(page).filter({ hasText: 'On choosing' })).toHaveAccessibleName(/2\shighlights · Article$/);
  await expect(items(page).filter({ hasText: 'On slowness' }).locator('.place')).toHaveText(['Article', 'Archive']);
  await expect(page.locator('.pane')).toContainText('Pick a document to see its highlights.');

  // A search finds among the documents you highlighted only.
  await page.getByRole('searchbox', { name: 'Find a document you highlighted' }).fill('Ana Example');
  await expect(items(page)).toHaveCount(2); // "Unmarked" is hers too, but has no highlights
  await page.getByRole('searchbox', { name: 'Find a document you highlighted' }).fill('slowness');
  await expect(items(page)).toHaveText([/On slowness/]);
  await tabs(page).first().click(); // the tab clears it
  await expect(page.getByRole('searchbox', { name: 'Find a document you highlighted' })).toHaveValue('');
  await expect(items(page)).toHaveCount(2);

  // A document opens its highlights view, in the Reader; Back comes here again.
  await items(page).filter({ hasText: 'On choosing' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}/highlights\\?from=highlights$`));
  await expect(page.locator('.end-view').getByRole('heading', { name: 'On choosing', level: 2 })).toBeFocused();
  await expect(page.locator('.end-view .hls li')).toHaveCount(2);
  await page.goBack();
  await expect(page).toHaveURL(/#\/highlights$/);
  await expect(items(page)).toHaveCount(2);

  // The Review tab, at its own address.
  await tabs(page).nth(1).click();
  await expect(page).toHaveURL(/#\/highlights\/review$/);
  await expect(tabs(page).nth(1)).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('heading', { name: 'Nothing to review yet' })).toBeVisible(); // made today: a week to wait
  await tabs(page).first().click();
  await expect(page).toHaveURL(/#\/highlights$/);
});

test('from Documents, Next and Archive go on through its list, beside the document; Highlights is where you are', async ({ page }) => {
  const { choosing, slowness } = await seed(page);
  await fromByDocument(page, { 'On choosing': choosing, 'On slowness': slowness }, false);
});

test('the Reader’s old addresses redirect: its Review tab’s and #/reader/highlights', async ({ page }) => {
  await page.goto('/#/reader/review');
  await expect(page).toHaveURL(/#\/highlights\/review$/);
  await expect(tabs(page).nth(1)).toHaveAttribute('aria-pressed', 'true');
  await page.goto('/#/reader/highlights');
  await expect(page).toHaveURL(/#\/highlights$/);
  await expect(tabs(page).first()).toHaveAttribute('aria-pressed', 'true');
  // Back doesn't bounce off them: they were replaced.
  await page.goBack();
  await expect(page).toHaveURL(/#\/highlights\/review$/);
});

test('a search that fails says so over the list it leaves, and Try again finds it: the Reader’s and Documents’', async ({ page }) => {
  await seed(page);
  const search = /\/ui\/api\/reading\/documents\?.*[?&]q=/;
  const down = (route: Route) => route.fulfill({ status: 500, json: { code: 'error', message: 'e2e: loam is down' } });
  for (const [at, box, notice] of [['/#/reader', 'Find in your library', 'Couldn’t load your library.'],
    ['/#/highlights', 'Find a document you highlighted', 'Couldn’t load your highlights.']]) {
    await page.goto(at);
    await expect(items(page)).toHaveCount(2);
    await page.route(search, down);
    await page.getByRole('searchbox', { name: box }).fill('slowness');
    await expect(page.locator('aside').getByText(notice)).toBeVisible();
    await expect(items(page)).toHaveCount(2); // the list before, still shown under it
    await page.unroute(search, down);
    await page.locator('aside').getByRole('button', { name: 'Try again' }).click();
    await expect(items(page)).toHaveText([/On slowness/]);
    await expect(page.locator('aside').getByText(notice)).toHaveCount(0);
  }
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true });

  test('Highlights under Read, which opens there next time; Documents and a document’s view, nothing sideways, at 360 px', async ({ page }) => {
    const { choosing } = await seed(page);
    await page.goto('/#/reader');
    const bar = page.getByRole('navigation', { name: 'Sections' });
    // Highlights after the Reader in Read's tabs. Asserted as it's drawn, not read once after the click.
    await expect(read(page).getByRole('link')).toHaveText(['Daily briefing', 'Reader', 'Highlights']);
    await read(page).getByRole('link', { name: 'Highlights' }).click();
    await expect(page).toHaveURL(/#\/highlights$/);
    await expect(read(page).getByRole('link', { name: 'Highlights' })).toHaveAttribute('aria-current', 'page');
    await expect(bar.getByRole('link', { name: 'Read' })).toHaveAttribute('aria-current', 'true');
    await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
    await expect(items(page)).toHaveCount(2);
    await expect(page.locator('.pane')).toBeHidden(); // the list has the screen
    expect(await sideways(page)).toBeLessThanOrEqual(0);

    await items(page).filter({ hasText: 'On choosing' }).click();
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}/highlights\\?from=highlights$`));
    await expect(page.locator('.end-view .hls li')).toHaveCount(2);
    expect(await sideways(page)).toBeLessThanOrEqual(0);

    // Read opens on Highlights now, the page used last there, from Settings too.
    await page.goto('/#/settings/appearance');
    await bar.getByRole('link', { name: 'Read' }).click();
    await expect(page).toHaveURL(/#\/highlights$/);
    await expect(read(page).getByRole('link', { name: 'Highlights' })).toHaveAttribute('aria-current', 'page');
    await expect(tabs(page)).toHaveText([/^Documents$/, /^Review/, /^Favorites$/, /^Sources$/]);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
  test('from Documents at 360 px: Next, Archive and the strip, back to the list', async ({ page }) => {
    const { choosing, slowness } = await seed(page);
    await fromByDocument(page, { 'On choosing': choosing, 'On slowness': slowness }, true);
    // The way back from a document's view, at 360 px, is Highlights' list, folded into a strip titled so with its
    // documents (docs/UI.md rule 9): no back link. The strip opens it, its tabs and all; Documents is Highlights.
    await items(page).first().click();
    await expect(page.locator('.pane > a.back')).toHaveCount(0);
    await page.getByRole('button', { name: /^Highlights: show the list, \d+ documents?$/ }).click();
    await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
    await tabs(page).first().click();
    await expect(page).toHaveURL(/#\/highlights$/);
    await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
});
