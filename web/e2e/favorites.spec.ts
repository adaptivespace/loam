// Favorite highlights, on loam's own library (the server's /e2e/library). A star on each highlight of a
// document's highlights view, kept at once and still there after a reload; "Favorites only" there; the Highlights
// page's Favorites tab, with each one's document, its way into the Reader still in Highlights, and a star taken back
// taking it off; the review card's star and its key f, which answers nothing and isn't undone by u; keyboard only, Tab
// to the star and Space. At 360 px the same, the star always shown, and nothing scrolling sideways. A document gone
// (404) from Highlights lands back there. Favorites as a list and the one picked on the paper, in the address
// (a reload, a link past the first page), the next shown when its star goes; on a phone, one at a time, the list in
// its strip, and Esc back to the list where it was. A favorite's document and its passage, opened from it, have
// Favorites beside them (on a phone in the strip) and lead back to that favorite, its row there and Esc alike; no Next there, Archive
// back to the favorite, Delete (and a 404) to Favorites. Edit passage on a favorite opens its article with the
// edit started, and Save, Cancel or Esc go back to that favorite, at desktop and at 360 px; one the article can't place
// says so and goes back to it too.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { themeTabs, writeHeaders } from './helpers';

const HTML = '<p>The first rule is to choose. You cannot read everything slowly.</p><p>Most of what arrives deserves a glance.</p>';
const [FIRST, SLOWLY, SECOND] = ['The first rule is to choose.', 'You cannot read everything slowly.', 'Most of what arrives deserves a glance.'];

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** "On choosing" with FIRST and SECOND, "On slowness" with SLOWLY, archived. With `made` and `day`, the highlights are
 *  made at `made` and the server's clock is at `day` after (the review's: a highlight comes once it's a week old). */
async function seed(page: Page, made?: string, day?: string): Promise<{ choosing: string; slowness: string }> {
  if (made) await page.request.put('/e2e/clock', { params: { at: made } });
  const h = await writeHeaders(page);
  const add = async (title: string) => (await (await page.request.post('/e2e/library', { data: { title, author: 'Ana Example', html: HTML } })).json()).id as string;
  const [choosing, slowness] = [await add('On choosing'), await add('On slowness')];
  for (const [doc, content] of [[choosing, FIRST], [choosing, SECOND], [slowness, SLOWLY]]) {
    const res = await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content } });
    expect(res.status(), await res.text()).toBe(201);
  }
  const archived = await page.request.patch(`/ui/api/reading/documents/${slowness}`, { headers: h, data: { location: 'archive' } });
  expect(archived.status(), await archived.text()).toBe(200);
  if (day) await page.request.put('/e2e/clock', { params: { at: day } });
  return { choosing, slowness };
}

const inView = (page: Page, text: string) => page.locator('.end-view .hls > li').filter({ hasText: text });
const star = (where: Locator) => where.getByRole('button', { name: 'Favorite' });
const rows = (page: Page) => page.getByRole('list', { name: 'Your favorites' }).getByRole('link');
const shown = (page: Page) => page.locator('.favorites .hls > li'); // the favorite on the paper
const ids = async (page: Page, doc: string): Promise<Record<string, string>> =>
  Object.fromEntries((await (await page.request.get(`/ui/api/reading/highlights?document_id=${doc}`)).json()).highlights.map((h: { id: string; content: string }) => [h.content, h.id]));
/** Starred in this order: the last is the newest. */
async function starAll(page: Page, ...hls: string[]) {
  const h = await writeHeaders(page);
  for (const id of hls) expect((await page.request.put(`/ui/api/reading/highlights/${id}/favorite`, { headers: h })).status()).toBe(200);
}
const at = (id: string) => new RegExp(`#/highlights/favorites/${id}$`);
/** "A long one", `n` lines each highlighted and starred in order, the first the oldest: their ids, by line number. */
async function longOne(page: Page, n: number): Promise<string[]> {
  const h = await writeHeaders(page);
  const lines = Array.from({ length: n }, (_, i) => `Line number ${i + 1} of the long one.`);
  const doc = (await (await page.request.post('/e2e/library', { data: { title: 'A long one', html: lines.map((l) => `<p>${l}</p>`).join('') } })).json()).id as string;
  for (const content of lines) expect((await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content } })).status()).toBe(201);
  const byText = await ids(page, doc);
  await starAll(page, ...lines.map((l) => byText[l]));
  return lines.map((l) => byText[l]);
}
/** Before the Tabs: a row has its passage's button before the star once the list's answer says the library is writable,
 *  which can come after the document's (Reader.svelte `writable`); till then a Tab skips straight to the star. */
const writableRows = (page: Page) => expect(inView(page, FIRST).locator('.quote')).toBeAttached();
const favoritesTab = (page: Page) => page.locator('aside .tabs').getByRole('button', { name: /^Favorites/ });
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test('star in a document’s highlights, kept after a reload; Favorites only; the Favorites tab, its links, and a star taken back there', async ({ page }) => {
  const { choosing, slowness } = await seed(page);
  await page.goto(`/#/reader/${choosing}/highlights`);
  await expect(inView(page, FIRST)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Favorites only' })).toHaveCount(0); // none yet
  await expect(star(inView(page, FIRST))).toHaveAttribute('aria-pressed', 'false');
  await star(inView(page, FIRST)).click();
  await expect(star(inView(page, FIRST))).toHaveAttribute('aria-pressed', 'true');
  await expect(inView(page, FIRST).locator('.drawer')).toHaveCount(0); // the star doesn't open the drawer
  await expect(page.getByRole('status').locator('.toast')).toHaveCount(0); // and says nothing

  // Favorites only: the starred one alone, and all again.
  const only = page.getByRole('button', { name: 'Favorites only' });
  await only.click();
  await expect(only).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.end-view .hls > li')).toHaveText([new RegExp(FIRST.replace('.', '\\.'))]);
  await only.click();
  await expect(page.locator('.end-view .hls > li')).toHaveCount(2);

  await page.reload();
  await expect(star(inView(page, FIRST))).toHaveAttribute('aria-pressed', 'true');
  await expect(star(inView(page, SECOND))).toHaveAttribute('aria-pressed', 'false');

  // Archive's too: SLOWLY, starred later, comes first.
  await page.goto(`/#/reader/${slowness}/highlights`);
  const kept = page.waitForResponse((r) => r.url().endsWith('/favorite') && r.request().method() === 'PUT');
  await star(inView(page, SLOWLY)).click();
  await kept; // shown at once; Favorites below asks loam, which has it once this answers
  await expect(star(inView(page, SLOWLY))).toHaveAttribute('aria-pressed', 'true');

  await page.goto('/#/highlights');
  await expect(favoritesTab(page)).toHaveText(/^Favorites$/); // its count is over its list
  await favoritesTab(page).click();
  await expect(page.locator('aside .count')).toHaveText('2 favorites');
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await expect(favoritesTab(page)).toHaveAttribute('aria-pressed', 'true');
  await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  // The list, newest starred first, each its passage and its document; none picked, the newest on the paper, marked.
  await expect(rows(page)).toHaveCount(2);
  await expect(rows(page).nth(0)).toContainText(SLOWLY);
  await expect(rows(page).nth(0)).toContainText('On slowness');
  await expect(rows(page).nth(1)).toContainText(FIRST);
  await expect(rows(page).nth(0)).toHaveAttribute('aria-current', 'page');
  await expect(shown(page)).toHaveCount(1);
  await expect(shown(page)).toContainText(SLOWLY);
  await expect(shown(page).getByRole('link', { name: 'On slowness' })).toBeVisible();
  await expect(star(shown(page))).toHaveAttribute('aria-pressed', 'true');

  // A click shows that one on the paper, marked, in the address.
  await rows(page).nth(1).click();
  await expect(page).toHaveURL(/#\/highlights\/favorites\/[0-9a-z]+$/);
  await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page');
  await expect(rows(page).nth(0)).not.toHaveAttribute('aria-current');
  await expect(shown(page)).toContainText(FIRST);

  // Its document opens in the Reader, still in Highlights, its way back this favorite; Show in article, at the
  // passage, likewise.
  const first = (await ids(page, choosing))[FIRST];
  await shown(page).getByRole('link', { name: 'On choosing' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}/highlights\\?from=favorites/${first}$`));
  await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.goBack();
  await expect(shown(page)).toContainText(FIRST);
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Show in article' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}\\?from=favorites/${first}$`)); // its ?h= spent once it's there
  await expect(page.locator('article .body')).toContainText(FIRST);
  await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.goBack();

  // A note made here is kept, as anywhere.
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('textbox', { name: 'Note' }).fill('Worth keeping');
  await shown(page).getByRole('button', { name: 'Save' }).click();
  await expect(shown(page).locator('.note')).toContainText('Worth keeping');

  // A star taken back takes it off, at once, and the one before shows (it was the last); the last one leaves the
  // empty list's words.
  await star(shown(page)).click();
  await expect(rows(page)).toHaveCount(1);
  await expect(shown(page)).toContainText(SLOWLY);
  await expect(rows(page).nth(0)).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('aside .count')).toHaveText('1 favorite');
  await expect(star(shown(page))).toBeFocused();
  await star(shown(page)).click();
  await expect(page.locator('aside')).toContainText('Star a highlight to keep it here.');
  await expect(shown(page)).toHaveCount(0);
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await page.goto(`/#/reader/${choosing}/highlights`);
  await expect(star(inView(page, FIRST))).toHaveAttribute('aria-pressed', 'false');
});

test('Favorites as a list and the one picked: kept by a reload; its star taken back shows the next, the last the one before', async ({ page }) => {
  const { choosing, slowness } = await seed(page);
  const [mine, slow] = [await ids(page, choosing), await ids(page, slowness)];
  await starAll(page, mine[FIRST], mine[SECOND], slow[SLOWLY]); // newest first: SLOWLY, SECOND, FIRST
  await page.goto('/#/highlights/favorites');
  await expect(rows(page)).toHaveCount(3);
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, SECOND, FIRST]);
  const clamp = await rows(page).first().locator('.t').evaluate((el) => getComputedStyle(el).webkitLineClamp);
  expect(clamp).toBe('3');

  await rows(page).nth(1).click();
  await expect(page).toHaveURL(at(mine[SECOND]));
  await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page');
  await expect(shown(page)).toContainText(SECOND);
  await page.reload();
  await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page');
  await expect(shown(page)).toContainText(SECOND);

  // Its star taken back: the next shows, in the address, and Back doesn't return to the one gone.
  await star(shown(page)).click();
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, FIRST]);
  await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page');
  await expect(shown(page)).toContainText(FIRST);
  await expect(star(shown(page))).toBeFocused();
  await page.goBack(); // past where it was: the list, as it was opened
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await page.goForward(); // the one shown in place of it
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(shown(page)).toContainText(FIRST);
  // The last one's: the one before.
  await star(shown(page)).click();
  await expect(page).toHaveURL(at(slow[SLOWLY]));
  await expect(shown(page)).toContainText(SLOWLY);
  await expect(rows(page)).toHaveCount(1);

  // Deleted, it goes the same way: none left, the empty list's words.
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Delete' }).click();
  await shown(page).getByRole('button', { name: 'Delete' }).click();
  await expect(page.locator('aside')).toContainText('Star a highlight to keep it here.');
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await expect(page.locator('.favorites h2')).toBeFocused();

  // A link to one that isn't a favorite (any more) says so.
  await page.goto(`/#/highlights/favorites/${mine[FIRST]}`);
  await expect(page.locator('.favorites')).toContainText('This highlight isn’t among your favorites.');
});

test('a link to a favorite past the list’s first page opens it, listed and marked; a page that fails says so; Show more; the next past the page', async ({ page }) => {
  const byLine = await longOne(page, 52); // newest first: line 52 … line 1
  const second = /\/reading\/highlights\?favorite=true&limit=50&offset=50$/;
  await page.route(second, (route) => route.abort());
  await page.goto(`/#/highlights/favorites/${byLine[0]}`); // the oldest, 52nd in the list
  await expect(page.locator('.favorites')).toContainText('Couldn’t load your favorites.');
  await page.unroute(second);
  await page.locator('.favorites').getByRole('button', { name: 'Try again' }).click();
  await expect(shown(page)).toContainText('Line number 1 of');
  await expect(rows(page)).toHaveCount(52);
  await expect(rows(page).last()).toHaveAttribute('aria-current', 'page');

  await page.goto('/#/highlights');
  await favoritesTab(page).click();
  await expect(rows(page)).toHaveCount(52); // as many as it showed, again in place
  await page.reload(); // anew: a page
  await expect(rows(page)).toHaveCount(50);
  await page.getByRole('button', { name: 'Show more' }).click();
  await expect(rows(page)).toHaveCount(52);
  await expect(page.getByRole('button', { name: 'Show more' })).toHaveCount(0);

  // The last one loaded, its star taken back: the next is the next page's first, not the one before.
  await page.reload();
  await expect(rows(page)).toHaveCount(50);
  await rows(page).nth(49).click();
  await expect(shown(page)).toContainText('Line number 3 of');
  const nextPage = /\/reading\/highlights\?favorite=true&limit=50&offset=49$/; // slow: the paper meanwhile
  await page.route(nextPage, async (route) => {
    await new Promise((r) => setTimeout(r, 1000));
    await route.continue();
  });
  await page.evaluate(() => {
    const paper = () => document.querySelector('.favorites')?.textContent ?? '';
    new MutationObserver(() => paper().includes('Couldn’t load') && document.body.setAttribute('data-saw-failed', ''))
      .observe(document.body, { subtree: true, childList: true, characterData: true });
  });
  await star(shown(page)).click();
  await expect(page.locator('.favorites')).toContainText('Loading…'); // while the next page is on its way
  await expect(page).toHaveURL(at(byLine[1]));
  // The next page may still be held here. Unrouted under it, Playwright lets it through at once, and the held handler's
  // continue then fails, Route is already handled (as desk.spec.ts's link spec did): wait for it. unrouteAll
  // removes every route of this page, so one added to this test before here would go too.
  await page.unrouteAll({ behavior: 'wait' });
  await expect(page.locator('body')).not.toHaveAttribute('data-saw-failed'); // never "Couldn't load", meanwhile
  await expect(shown(page)).toContainText('Line number 2 of');
  await expect(rows(page)).toHaveCount(51);
  await expect(rows(page).nth(49)).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('button', { name: 'Show more' })).toHaveCount(0);
});

test('a link past the first page, followed after leaving Favorites, opens it though the list loads again meanwhile', async ({ page }) => {
  const byLine = await longOne(page, 52);
  for (let i = 0; i < 3; i++) { // a race: three times over
    await page.goto('/#/highlights/favorites');
    await expect(rows(page)).toHaveCount(50); // the list holds a page
    await page.evaluate(() => (location.hash = '#/settings'));
    await expect(page.locator('aside.list')).toHaveCount(0);
    await page.evaluate((h) => (location.hash = h), `#/highlights/favorites/${byLine[0]}`); // the oldest, 52nd
    await expect(shown(page)).toContainText('Line number 1 of');
    await expect(rows(page)).toHaveCount(52);
    await expect(rows(page).last()).toHaveAttribute('aria-current', 'page');
    await page.reload(); // anew: a page again
  }
});

test('the open favorite deleted, past the first page: the next shows, and the list isn’t read to its end', async ({ page }) => {
  const byLine = await longOne(page, 52);
  await page.goto('/#/highlights/favorites');
  await expect(rows(page)).toHaveCount(50);
  await rows(page).first().click();
  await expect(page).toHaveURL(at(byLine[51]));
  const pages: string[] = [];
  page.on('request', (r) => r.url().includes('favorite=true') && pages.push(new URL(r.url()).searchParams.get('offset')!));
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Delete' }).click();
  await shown(page).getByRole('button', { name: 'Delete' }).click();
  await expect(page).toHaveURL(at(byLine[50]));
  await expect(shown(page)).toContainText('Line number 51 of');
  await expect(rows(page).first()).toHaveAttribute('aria-current', 'page');
  await expect(rows(page)).toHaveCount(50); // as many as it showed (of 51 left), loaded again in place
  await expect(page.getByRole('button', { name: 'Show more' })).toBeVisible();
  expect(pages).toEqual(['0']); // the reload, and no page past it

  // A favorite's address that names none: the list.
  await page.goto('/#/highlights/favorites/NOT-AN-ID');
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await expect(rows(page)).toHaveCount(50);
});

test('keyboard only: Tab to the star, Space stars it and again takes it back; quiet until then, on a desktop', async ({ page }) => {
  const { choosing } = await seed(page);
  await page.goto(`/#/reader/${choosing}/highlights`);
  await page.mouse.move(1, 1);
  await expect(page.locator('.end-view h2')).toBeFocused();
  await writableRows(page);
  const first = star(inView(page, FIRST));
  await expect(first).toHaveCSS('opacity', '0'); // outlined, and quiet till the row is pointed at or focused
  await page.keyboard.press('Tab');
  await expect(inView(page, FIRST).locator('.quote')).toBeFocused();
  await expect(first).toHaveCSS('opacity', '1');
  await page.keyboard.press('Tab');
  await expect(first).toBeFocused();
  // Each tap is shown at once and kept in loam before the next: taps while one is on its way go one at a time,
  // the last winning, and a reload cuts that off. So loam's `true` after the third is the third's, not the first's.
  const starred = async () => (await (await page.request.get(`/ui/api/reading/highlights?document_id=${choosing}`)).json())
    .highlights.find((h: { content: string }) => h.content === FIRST).favorite;
  await page.keyboard.press('Space');
  await expect(first).toHaveAttribute('aria-pressed', 'true');
  await expect(first).toBeFocused();
  await expect(inView(page, FIRST).locator('.drawer')).toHaveCount(0);
  await expect.poll(starred).toBe(true);
  await page.keyboard.press('Space');
  await expect(first).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(starred).toBe(false);
  await page.keyboard.press('Space');
  await page.keyboard.press('Tab'); // on to the next passage: a favorite's star stays shown
  await expect(inView(page, SECOND).locator('.quote')).toBeFocused();
  await expect(first).toHaveCSS('opacity', '1');
  await expect(star(inView(page, SECOND))).toHaveCSS('opacity', '1');
  await expect.poll(starred).toBe(true); // the reload below asks loam
  await page.reload();
  await expect(star(inView(page, FIRST))).toHaveAttribute('aria-pressed', 'true');
});

test('keyboard only under Favorites only: a star taken back hands the focus to the next one, the last keeps it', async ({ page }) => {
  const { choosing } = await seed(page);
  const h = await writeHeaders(page);
  const { highlights } = await (await page.request.get(`/ui/api/reading/highlights?document_id=${choosing}`)).json();
  for (const one of highlights) expect((await page.request.put(`/ui/api/reading/highlights/${one.id}/favorite`, { headers: h })).status()).toBe(200);
  await page.goto(`/#/reader/${choosing}/highlights`);
  await expect(page.locator('.end-view h2')).toBeFocused();
  await writableRows(page);
  await page.keyboard.press('Tab');
  const only = page.getByRole('button', { name: 'Favorites only' });
  await expect(only).toBeFocused();
  await page.keyboard.press('Space');
  await expect(only).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await expect(star(inView(page, FIRST))).toBeFocused();
  await page.keyboard.press('Space'); // its row goes: the focus to the next favorite's star
  await expect(inView(page, FIRST)).toHaveCount(0);
  await expect(star(inView(page, SECOND))).toBeFocused();
  await page.keyboard.press('Space'); // the last: the filter goes, and the focus stays on this star
  await expect(only).toHaveCount(0);
  await expect(page.locator('.end-view .hls > li')).toHaveCount(2);
  await expect(star(inView(page, SECOND))).toBeFocused();
  await expect(star(inView(page, SECOND))).toHaveAttribute('aria-pressed', 'false');
  await page.keyboard.press('Space'); // and still works from there
  await expect(star(inView(page, SECOND))).toHaveAttribute('aria-pressed', 'true');
});

test('the review card’s star and f: no answer, the card stays, and u doesn’t take it back', async ({ page, pinClock }) => {
  await pinClock('2027-01-11T10:00:00+01:00');
  await seed(page, '2027-01-01T10:00:00+01:00', '2027-01-11T10:00:00+01:00');
  await page.goto('/#/highlights/review');
  const passage = page.locator('.review .card blockquote');
  const cardStar = star(page.locator('.review .card'));
  await expect(passage).toHaveText(SLOWLY);
  await expect(page.getByRole('button', { name: 'Keep', exact: true })).toBeFocused();
  await expect(cardStar).toHaveAttribute('aria-pressed', 'false');
  await expect(cardStar).toHaveAttribute('aria-keyshortcuts', 'f');

  await page.keyboard.press('f');
  await expect(cardStar).toHaveAttribute('aria-pressed', 'true');
  await expect(passage).toHaveText(SLOWLY); // not an answer
  await expect(page.locator('.review .where')).toHaveText(/1 of 3/);
  await page.keyboard.press('u'); // nothing to undo: the star stays
  await expect(cardStar).toHaveAttribute('aria-pressed', 'true');
  await expect(passage).toHaveText(SLOWLY);
  await page.keyboard.press('f');
  await expect(cardStar).toHaveAttribute('aria-pressed', 'false');
  await cardStar.click();
  await expect(cardStar).toHaveAttribute('aria-pressed', 'true');
  await expect(passage).toHaveText(SLOWLY);

  // Answered and back, it's still starred; Favorites has it.
  await page.getByRole('button', { name: 'Keep', exact: true }).click();
  await expect(passage).toHaveText(SECOND);
  await page.getByRole('status').locator('.toast', { hasText: 'Kept' }).getByRole('button', { name: 'Undo' }).click();
  await expect(passage).toHaveText(SLOWLY);
  await expect(cardStar).toHaveAttribute('aria-pressed', 'true');
  await favoritesTab(page).click();
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY]);
});

test('a document gone, opened from Highlights, lands back on Highlights', async ({ page }) => {
  await page.goto('/#/reader/01kmissing000000000000000/highlights?from=highlights');
  await expect(page).toHaveURL(/#\/highlights$/);
  await expect(page.getByRole('heading', { name: 'Highlights', level: 1 })).toBeVisible();
  // Opened from a favorite, on Favorites: the favorite went with it.
  await page.goto('/#/reader/01kmissing000000000000000/highlights?from=favorites/01khigh000000000000000006');
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
});

test('from a favorite: Favorites beside it, the favorite marked, its way back that favorite; no Next; Archive back to it, Delete to Favorites', async ({ page }) => {
  const { choosing, slowness } = await seed(page);
  const [mine, slow] = [await ids(page, choosing), await ids(page, slowness)];
  await starAll(page, mine[FIRST], mine[SECOND], slow[SLOWLY]); // newest first: SLOWLY, SECOND, FIRST
  const from = (id: string) => `from=favorites/${id}`;
  const back = page.locator('.pane > a.back'); // a phone's: on a desktop the list beside it is the way back
  const row = page.getByRole('group', { name: 'This article' });

  // Show in article: the article at the passage, in Highlights, Favorites beside it with that favorite marked.
  await page.goto(`/#/highlights/favorites/${mine[FIRST]}`);
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Show in article' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}\\?${from(mine[FIRST])}$`));
  await expect(page.locator('article .body')).toContainText(FIRST);
  await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(favoritesTab(page)).toHaveAttribute('aria-pressed', 'true');
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, SECOND, FIRST]);
  await expect(rows(page).nth(2)).toHaveAttribute('aria-current', 'page');
  await expect(back).toHaveCount(0); // a desktop's way back is the list beside it (docs/UI.md rule 9); a phone's is its strip
  // Reloaded, the list is still there, marked: the Reader loads it itself, without Favorites' paper.
  await page.reload();
  await expect(page.locator('article .body')).toContainText(FIRST);
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, SECOND, FIRST]);
  await expect(rows(page).nth(2)).toHaveAttribute('aria-current', 'page');
  // A star taken back in its highlights view takes that favorite off the list beside it.
  await page.goto(`/#/reader/${choosing}/highlights?${from(mine[FIRST])}`);
  await expect(star(inView(page, SECOND))).toHaveAttribute('aria-pressed', 'true');
  const unstarred = page.waitForResponse((r) => r.url().endsWith(`/highlights/${mine[SECOND]}/favorite`) && r.request().method() !== 'GET');
  await star(inView(page, SECOND)).click();
  expect((await unstarred).ok()).toBe(true);
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, FIRST]);
  await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page');
  // Another favorite in the list beside it opens on Favorites' paper.
  await rows(page).nth(0).click();
  await expect(page).toHaveURL(at(slow[SLOWLY]));
  await expect(shown(page)).toContainText(SLOWLY);

  // Its document's highlights view: from Documents it has a Next; from the favorite none, the favorite marked.
  await page.goto(`/#/reader/${slowness}/highlights?from=highlights`);
  await expect(row.locator('.next')).toContainText('Next: On choosing');
  await page.goto(`/#/highlights/favorites/${slow[SLOWLY]}`);
  await shown(page).getByRole('link', { name: 'On slowness' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${slowness}/highlights\\?${from(slow[SLOWLY])}$`));
  await expect(inView(page, SLOWLY)).toBeVisible();
  await expect(rows(page).nth(0)).toHaveAttribute('aria-current', 'page');
  await expect(row.getByRole('button', { name: 'Delete', exact: true })).toBeVisible();
  await expect(row.locator('.next')).toHaveCount(0);

  // Deleted, its favorite goes with it: on to Favorites, without it.
  await row.getByRole('button', { name: 'Delete', exact: true }).click();
  const deleted = page.waitForResponse((r) => r.request().method() === 'DELETE' && r.url().endsWith(`/reading/documents/${slowness}`));
  await row.getByRole('group', { name: 'Delete this article?' }).getByRole('button', { name: 'Delete', exact: true }).click();
  expect((await deleted).ok()).toBe(true);
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await expect(rows(page).locator('.t')).toHaveText([FIRST]);

  // Archived, it's still a favorite (Archive's are): back to it.
  await page.goto(`/#/reader/${choosing}/highlights?${from(mine[FIRST])}`);
  await expect(inView(page, FIRST)).toBeVisible();
  await row.getByRole('button', { name: 'Archive' }).click();
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(shown(page)).toContainText(FIRST);
  await expect(page.getByRole('status').locator('.toast', { hasText: 'Archived' })).toBeVisible();
});

test('from a favorite past the list’s first page, reloaded: the list beside the Reader reads on till it has it, marked', async ({ page }) => {
  const byLine = await longOne(page, 52); // newest first: line 52 … line 1, the oldest past the first page of 50
  await page.goto(`/#/highlights/favorites/${byLine[0]}`);
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Show in article' }).click();
  await expect(page).toHaveURL(new RegExp(`\\?from=favorites/${byLine[0]}$`));
  await page.reload();
  const marked = rows(page).and(page.locator('[aria-current="page"]'));
  await expect(marked).toHaveCount(1);
  await expect(marked).toContainText('Line number 1 of the long one.');
  await expect(rows(page)).toHaveCount(52);
});

test('Edit passage on a favorite: its article, the edit started; Cancel and Save back to that favorite, its row focused; Undo; Back doesn’t edit again', async ({ page }) => {
  const { choosing } = await seed(page);
  const mine = await ids(page, choosing);
  await starAll(page, mine[FIRST], mine[SECOND]); // newest first: SECOND, FIRST
  const bar = page.getByRole('group', { name: 'Edit the passage' });
  const longer = `${FIRST} You`;
  const article = new RegExp(`#/reader/${choosing}\\?from=favorites/${mine[FIRST]}$`);

  await page.goto(`/#/highlights/favorites/${mine[FIRST]}`);
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Edit passage' }).click();
  await expect(bar).toBeVisible();
  await expect(bar.getByRole('button', { name: 'Start a word earlier' })).toBeFocused();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe(FIRST);
  await expect(page).toHaveURL(article); // the edit asked for is spent: the article's address, its way back the favorite
  await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page'); // Favorites beside it

  // Cancel: back to the favorite, as it was.
  await bar.getByRole('button', { name: 'End a word later' }).click();
  await bar.getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(shown(page).locator('blockquote')).toHaveText(FIRST);
  await expect(rows(page).nth(1)).toBeFocused();

  // Save: back to it, its passage the new one, its id the same (loam's own library keeps the highlight).
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Edit passage' }).click();
  await bar.getByRole('button', { name: 'End a word later' }).click();
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe(longer);
  await bar.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(shown(page).locator('blockquote')).toHaveText(longer);
  await expect(rows(page).nth(1).locator('.t')).toHaveText(longer);
  await expect(rows(page).nth(1)).toBeFocused();

  // Undo, from Favorites: the passage as it was, on the paper too.
  await page.getByRole('status').locator('.toast', { hasText: 'Passage changed' }).getByRole('button', { name: 'Undo' }).click();
  await expect(shown(page).locator('blockquote')).toHaveText(FIRST);
  expect((await ids(page, choosing))[FIRST]).toBe(mine[FIRST]);

  // Back: the article, not editing it again.
  await page.goBack();
  await expect(page).toHaveURL(article);
  await expect(page.locator('article .body')).toContainText(FIRST);
  await expect(bar).toHaveCount(0);
});

test('Edit passage on a favorite the article can’t place: it says so and goes back to that favorite, in place of the article', async ({ page }) => {
  const { choosing } = await seed(page);
  const mine = await ids(page, choosing);
  await starAll(page, mine[FIRST]);
  await page.goto(`/#/highlights/favorites/${mine[FIRST]}`);
  await expect(shown(page)).toContainText(FIRST);
  await page.route(new RegExp(`/reading/documents/${choosing}$`), async (route) => { // its copy of the article, without the passage
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), html: '<p>Another text altogether.</p>' } });
  });
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Edit passage' }).click();
  await expect(page.getByRole('status').locator('.toast', { hasText: 'loam can’t find this passage in its copy of the article' })).toBeVisible();
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(page.getByRole('group', { name: 'Edit the passage' })).toHaveCount(0);
  await expect(rows(page).nth(0)).toBeFocused();
  await page.goBack(); // the article was replaced by the favorite: Back opens neither it nor the edit
  await expect(page).toHaveURL(at(mine[FIRST]));
  await expect(page.locator('article')).toHaveCount(0);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true });

  test('the star always shown, kept after a reload; Favorites and its way back; keyboard; nothing sideways, at 360 px', async ({ page }) => {
    const { choosing } = await seed(page);
    await page.goto(`/#/reader/${choosing}/highlights`);
    const first = star(inView(page, FIRST));
    await expect(first).toHaveCSS('opacity', '1'); // no hover on a phone: always shown
    await expect(star(inView(page, SECOND))).toHaveCSS('opacity', '1');
    const box = (await first.boundingBox())!;
    expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(40); // a finger's target
    const saved = page.waitForResponse((r) => r.url().endsWith('/favorite') && r.request().method() === 'PUT');
    await first.tap();
    await expect(first).toHaveAttribute('aria-pressed', 'true');
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await saved; // shown at once; the reload below asks loam, which has it once this answers
    await page.reload();
    await expect(star(inView(page, FIRST))).toHaveAttribute('aria-pressed', 'true');

    // Keyboard only, here too.
    await expect(page.locator('.end-view h2')).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Favorites only' })).toBeFocused();
    for (let i = 0; i < 4; i++) await page.keyboard.press('Tab'); // FIRST's passage and star, SECOND's passage, its star
    await expect(star(inView(page, SECOND))).toBeFocused();
    const kept = page.waitForResponse((r) => r.url().endsWith('/favorite') && r.request().method() === 'PUT');
    await page.keyboard.press('Space');
    await expect(star(inView(page, SECOND))).toHaveAttribute('aria-pressed', 'true');
    await kept; // shown at once; Favorites below asks loam, which has it once this answers

    await page.goto('/#/highlights/favorites');
    await expect(page.locator('.favorites')).toBeHidden(); // the list first, alone, none marked
    await expect(rows(page)).toHaveCount(2);
    await expect(rows(page).and(page.locator('[aria-current]'))).toHaveCount(0);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');

    // A tap opens one full screen, the focus on the paper, the list folded into its strip (docs/UI.md rule 9); the strip
    // opens the list over it, that one marked, and Esc folds it again; Esc then goes back to the list, on its row.
    await rows(page).nth(1).tap();
    await expect(page).toHaveURL(/#\/highlights\/favorites\/[0-9a-z]+$/);
    await expect(page.getByRole('list', { name: 'Your favorites' })).toBeHidden();
    await expect(shown(page)).toContainText(FIRST);
    await expect(page.locator('.favorites h2')).toBeFocused();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await page.getByRole('button', { name: /^Highlights: show the list/ }).tap();
    await expect(rows(page).nth(1)).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('.favorites')).toBeHidden(); // under the list
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await page.keyboard.press('Escape');
    await expect(page.locator('.favorites')).toBeVisible();
    await expect(page.getByRole('list', { name: 'Your favorites' })).toBeHidden();
    await expect(page).toHaveURL(/#\/highlights\/favorites\/[0-9a-z]+$/);
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(/#\/highlights\/favorites$/);
    await expect(page.locator('.favorites')).toBeHidden();
    await expect(rows(page).nth(1)).toBeFocused();

    // A document from here, and its way back is that favorite, then the list.
    const second = (await ids(page, choosing))[SECOND];
    await rows(page).first().tap();
    await shown(page).getByRole('link', { name: 'On choosing' }).tap();
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}/highlights\\?from=favorites/${second}$`));
    await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('.end-view h2')).toBeFocused(); // the Reader ready, its keys bound
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(at(second));
    await expect(shown(page)).toContainText(SECOND);
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(/#\/highlights\/favorites$/);

    // Its star taken back: the next, full screen; the last gone, the list's empty words.
    await rows(page).first().tap();
    await star(shown(page)).tap();
    await expect(shown(page)).toContainText(FIRST);
    await expect(star(shown(page))).toBeFocused();
    await star(shown(page)).tap();
    await expect(page).toHaveURL(/#\/highlights\/favorites$/);
    await expect(page.locator('aside')).toContainText('Star a highlight to keep it here.');
    await expect(page.locator('aside .none')).toBeFocused();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });

  test('Esc goes back to the list where it was scrolled to, at 360 px', async ({ page }) => {
    const byLine = await longOne(page, 20);
    await page.goto('/#/highlights/favorites');
    await expect(rows(page)).toHaveCount(20);
    const list = page.locator('aside.list .content'); // ListPane's scroller
    // Not centred: the row's focus on the way back centres one out of view, so a list that lost its place would land
    // where scrollIntoViewIfNeeded put it.
    await rows(page).nth(16).evaluate((el) => el.scrollIntoView({ block: 'end' }));
    const top = await list.evaluate((el) => el.scrollTop);
    expect(top).toBeGreaterThan(0);
    await rows(page).nth(16).tap();
    await expect(page).toHaveURL(at(byLine[3])); // the 4th line, the 17th newest
    // The page opened it, not only the address: the address changes as the tap's click lands, but the page hears
    // of it with the hashchange, a task later, and a key pressed at once comes first; that Esc found the list still
    // showing and did nothing, then the hashchange hid the list under the checks below.
    await expect(page.locator('.favorites h2')).toBeFocused();
    await page.keyboard.press('Escape');
    // Gone back: an Esc that did nothing passed the checks below too, the row focused by the tap.
    await expect(page).toHaveURL(/#\/highlights\/favorites$/);
    await expect(rows(page).nth(16)).toBeFocused();
    expect(await list.evaluate((el) => el.scrollTop)).toBe(top);
    await expect(rows(page).nth(16)).toBeInViewport();
  });

  test('from a favorite, its row in the strip and Esc go back to that favorite, Highlights marked, at 360 px', async ({ page }) => {
    const { choosing } = await seed(page);
    const mine = await ids(page, choosing);
    await starAll(page, mine[FIRST], mine[SECOND]);
    await page.goto(`/#/highlights/favorites/${mine[FIRST]}`);
    await shown(page).locator('.quote').tap();
    await shown(page).getByRole('button', { name: 'Show in article' }).tap();
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}\\?from=favorites/${mine[FIRST]}$`));
    await expect(page.locator('article .body')).toContainText(FIRST);
    await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await page.getByRole('button', { name: /^Highlights: show the list/ }).tap(); // Favorites, that one marked: its row is the way back
    await page.getByRole('list', { name: 'Your favorites' }).locator('[aria-current="page"]').tap();
    await expect(page).toHaveURL(at(mine[FIRST]));
    await expect(shown(page)).toContainText(FIRST);

    // Its document's highlights view: no Next, and Esc is the way back, to the same favorite.
    await shown(page).getByRole('link', { name: 'On choosing' }).tap();
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}/highlights\\?from=favorites/${mine[FIRST]}$`));
    await expect(page.locator('.end-view h2')).toBeFocused();
    await expect(page.getByRole('group', { name: 'This article' }).locator('.next')).toHaveCount(0);
    await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Highlights', exact: true })).toHaveAttribute('aria-current', 'page');
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(at(mine[FIRST]));
    await expect(shown(page)).toContainText(FIRST);
  });

  test('the review card’s star and f at 360 px: no answer, and the answers stay a bar', async ({ page, pinClock }) => {
    await pinClock('2027-01-21T10:00:00+01:00');
    await seed(page, '2027-01-11T10:00:00+01:00', '2027-01-21T10:00:00+01:00');
    await page.goto('/#/highlights/review');
    const passage = page.locator('.review .card blockquote');
    const cardStar = star(page.locator('.review .card'));
    await expect(passage).toHaveText(SLOWLY);
    await cardStar.tap();
    await expect(cardStar).toHaveAttribute('aria-pressed', 'true');
    await expect(passage).toHaveText(SLOWLY);
    await page.keyboard.press('f');
    await expect(cardStar).toHaveAttribute('aria-pressed', 'false');
    await expect(passage).toHaveText(SLOWLY);
    await expect(page.getByRole('button', { name: 'Keep', exact: true })).toBeInViewport();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });

  test('Edit passage on a favorite at 360 px: the edit started in the article; Save and Esc back to that favorite; nothing sideways', async ({ page }) => {
    const { choosing } = await seed(page);
    const mine = await ids(page, choosing);
    await starAll(page, mine[FIRST]);
    const bar = page.getByRole('group', { name: 'Edit the passage' });
    const longer = `${FIRST} You`;
    await page.goto(`/#/highlights/favorites/${mine[FIRST]}`);
    await shown(page).locator('.quote').tap();
    await shown(page).getByRole('button', { name: 'Edit passage' }).tap();
    await expect(bar).toBeInViewport({ ratio: 1 });
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}\\?from=favorites/${mine[FIRST]}$`));
    await expect(page.getByRole('button', { name: /^Highlights: show the list/ })).toBeVisible(); // its list, Favorites, folded beside it
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await bar.getByRole('button', { name: 'End a word later' }).tap();
    await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe(longer);
    await bar.getByRole('button', { name: 'Save', exact: true }).tap();
    await expect(page).toHaveURL(at(mine[FIRST]));
    await expect(shown(page).locator('blockquote')).toHaveText(longer);
    await expect(page.locator('.favorites h2')).toBeFocused();

    // Again, and Esc: back to it, as it is.
    await shown(page).locator('.quote').tap();
    await shown(page).getByRole('button', { name: 'Edit passage' }).tap();
    await expect(bar).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(at(mine[FIRST]));
    await expect(shown(page).locator('blockquote')).toHaveText(longer);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
});
