// Going through your highlights with the keyboard, on loam's own library (the server's /e2e/library). In
// Favorites, j/k and the arrows show each favorite on the paper at once, in place of the one in the address, stopping
// at either end, and at the end of a loaded page load the next; o on the paper opens its drawer, n its note, and the
// drawer closes when another is shown; f takes its star back; `?` lists the keys. In Documents, j and Enter or o open
// a document's highlights view, and ↓ at the last loads more; there j moves from highlight to highlight, Enter and o
// open the drawer and Esc closes it, f stars and n notes. Never while you type in a field. On a phone, j moves along
// the list, Enter opens one, j shows the next, and Esc goes back to the list, at once from a drawer left open; in a
// document's highlights view, Esc closes the drawer, then goes back, but not from Delete's question. Back from the
// Reader to Documents, or to a favorite from Show in article, its row has the focus, in view, and j goes on from it;
// on a phone the way back does the same, and a favorite open there has its paper's heading focused.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const HTML = '<p>The first rule is to choose. You cannot read everything slowly.</p><p>Most of what arrives deserves a glance.</p>';
const [FIRST, SLOWLY, SECOND] = ['The first rule is to choose.', 'You cannot read everything slowly.', 'Most of what arrives deserves a glance.'];

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
  await page.request.put('/e2e/clock'); // the real time again, should a seed have failed with the clock moved
});

/** "On choosing" with FIRST and SECOND, saved last, so Documents lists it first; "On slowness" with SLOWLY; with
 *  `star`, all three starred, SLOWLY the newest. */
async function seed(page: Page, star = false): Promise<{ choosing: string; slowness: string; id: Record<string, string> }> {
  const h = await writeHeaders(page);
  const add = async (title: string, at: string) => {
    expect((await page.request.put('/e2e/clock', { params: { at } })).ok()).toBe(true);
    return (await (await page.request.post('/e2e/library', { data: { title, author: 'Ana Example', html: HTML } })).json()).id as string;
  };
  const slowness = await add('On slowness', '2026-11-01T09:00:00Z');
  const choosing = await add('On choosing', '2026-11-02T09:00:00Z');
  await page.request.put('/e2e/clock');
  const id: Record<string, string> = {};
  for (const [doc, content] of [[choosing, FIRST], [choosing, SECOND], [slowness, SLOWLY]]) {
    const res = await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content } });
    expect(res.status(), await res.text()).toBe(201);
    id[content] = (await res.json()).id;
  }
  if (star) for (const content of [FIRST, SECOND, SLOWLY]) {
    expect((await page.request.put(`/ui/api/reading/highlights/${id[content]}/favorite`, { headers: h })).status()).toBe(200);
  }
  return { choosing, slowness, id };
}

/** `n` documents with a highlight each, saved a minute apart: Documents lists the last first. Their ids, as listed. */
async function documents(page: Page, n: number): Promise<string[]> {
  const h = await writeHeaders(page);
  const made: string[] = [];
  for (let i = 0; i < n; i++) {
    expect((await page.request.put('/e2e/clock', { params: { at: new Date(Date.UTC(2026, 10, 1, 9, i)).toISOString() } })).ok()).toBe(true);
    const doc = (await (await page.request.post('/e2e/library', { data: { title: `Document ${i + 1}`, html: HTML } })).json()).id as string;
    expect((await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content: FIRST } })).status()).toBe(201);
    made.push(doc);
  }
  await page.request.put('/e2e/clock');
  return made.reverse();
}

/** "A long one", `n` lines each highlighted and starred in order: their ids, as Favorites lists them (newest first). */
async function starred(page: Page, n: number): Promise<string[]> {
  const h = await writeHeaders(page);
  const lines = Array.from({ length: n }, (_, i) => `Line number ${i + 1} of the long one.`);
  const doc = (await (await page.request.post('/e2e/library', { data: { title: 'A long one', html: lines.map((l) => `<p>${l}</p>`).join('') } })).json()).id as string;
  const ids: string[] = [];
  for (const content of lines) {
    const res = await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content } });
    expect(res.status()).toBe(201);
    ids.push((await res.json()).id);
  }
  for (const hl of ids) expect((await page.request.put(`/ui/api/reading/highlights/${hl}/favorite`, { headers: h })).status()).toBe(200);
  return ids.reverse();
}

const rows = (page: Page) => page.getByRole('list', { name: 'Your favorites' }).getByRole('link');
const shown = (page: Page) => page.locator('.favorites .hls > li');
const notes = (page: Page) => page.getByRole('textbox', { name: 'Note' });
const at = (id: string) => new RegExp(`#/highlights/favorites/${id}$`);
const inView = (page: Page, text: string) => page.locator('.end-view .hls > li').filter({ hasText: text });
const unstarred = (page: Page) => page.waitForResponse((r) => r.url().endsWith('/favorite') && r.request().method() === 'DELETE');
const items = (page: Page) => page.locator('aside .item');

test('Favorites: j, k and the arrows show each on the paper, stopping at the ends; o and n its drawer, closed as another shows; f takes its star back; ? lists them', async ({ page }) => {
  const { id } = await seed(page, true);
  await page.goto('/#/highlights/favorites');
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, SECOND, FIRST]);
  await expect(rows(page).nth(0)).toHaveAttribute('aria-current', 'page'); // none picked: the newest, so j is the second
  const before = await page.evaluate(() => history.length);

  // o on the paper opens its drawer, as the passage says, and adds no address (none is picked).
  await expect(shown(page).locator('.quote')).toHaveAttribute('aria-keyshortcuts', 'Enter o');
  await shown(page).locator('.quote').focus();
  await page.keyboard.press('o');
  await expect(notes(page)).toBeFocused();
  await expect(page).toHaveURL(/#\/highlights\/favorites$/);
  await page.keyboard.press('Escape'); // the note's own: Cancel
  await expect(notes(page)).toHaveCount(0);
  await expect(shown(page).locator('.quote')).toBeFocused();
  await page.keyboard.press('o');
  await expect(notes(page)).toBeFocused();
  await page.keyboard.press('Tab'); // to Cancel: o there is the page's, and closes it
  await page.keyboard.press('o');
  await expect(notes(page)).toHaveCount(0);
  await expect(shown(page).locator('.quote')).toBeFocused();
  expect(await page.evaluate(() => history.length)).toBe(before);

  const on = async (i: number, text: string) => {
    await expect(page).toHaveURL(at(id[text]));
    await expect(rows(page).nth(i)).toHaveAttribute('aria-current', 'page');
    await expect(rows(page).nth(i)).toBeFocused();
    await expect(shown(page)).toContainText(text);
  };
  await page.keyboard.press('j');
  await on(1, SECOND);
  await page.keyboard.press('ArrowDown');
  await on(2, FIRST);
  await page.keyboard.press('j'); // the last: it stays
  await on(2, FIRST);
  await page.keyboard.press('k');
  await on(1, SECOND);
  await page.keyboard.press('ArrowUp');
  await on(0, SLOWLY);
  await page.keyboard.press('ArrowUp'); // the first: it stays
  await on(0, SLOWLY);
  expect(await page.evaluate(() => history.length)).toBe(before); // each in place of the one before: Back leaves Favorites
  await expect(shown(page).getByRole('button', { name: 'Favorite' })).toHaveAttribute('aria-keyshortcuts', 'f');

  // n: its note, written in the drawer; typed there, the keys are text. Esc from Cancel closes it.
  await page.keyboard.press('n');
  await expect(notes(page)).toBeFocused();
  await page.keyboard.type('jk');
  await expect(notes(page)).toHaveValue('jk');
  await expect(page).toHaveURL(at(id[SLOWLY]));
  await page.keyboard.press('Tab');
  await page.keyboard.press('Escape');
  await expect(notes(page)).toHaveCount(0);
  await expect(shown(page).locator('.quote')).toBeFocused();

  // A drawer left open closes as another is shown, and doesn't open again on the way back.
  await page.keyboard.press('n');
  await page.keyboard.press('Tab');
  await page.keyboard.press('j');
  await on(1, SECOND);
  await expect(notes(page)).toHaveCount(0);
  await page.keyboard.press('k');
  await on(0, SLOWLY);
  await expect(notes(page)).toHaveCount(0);

  // f: its star taken back, the next shown. (This j would be typed in a drawer reopened.)
  await page.keyboard.press('j');
  await on(1, SECOND);
  const gone = unstarred(page);
  await page.keyboard.press('f');
  await gone;
  await expect(rows(page).locator('.t')).toHaveText([SLOWLY, FIRST]);
  await expect(page).toHaveURL(at(id[FIRST]));
  await expect(shown(page)).toContainText(FIRST);
  await page.keyboard.press('k'); // from the one shown, though the focus went to its star
  await on(0, SLOWLY);

  // ?: the keys, in the Highlights group.
  await page.keyboard.press('?');
  const help = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  await expect(help).toContainText('Next highlight (a document, in Documents)');
  await expect(help).toContainText('Favorite or unfavorite');
  await page.keyboard.press('Escape');
  await expect(help).toHaveCount(0);
});

test('Favorites: ↓ at the last one loaded loads the next page, once, and goes on to it', async ({ page }) => {
  const ids = (await starred(page, 52)).reverse(); // by line: line 1 first
  // Newest first: line 52 … line 1. The 50th row is line 3, the last of the first page.
  await page.goto(`/#/highlights/favorites/${ids[2]}`);
  await expect(rows(page)).toHaveCount(50);
  await expect(rows(page).nth(49)).toHaveAttribute('aria-current', 'page');
  const second = /\/reading\/highlights\?favorite=true&limit=50&offset=50$/;
  let asked = 0;
  page.on('request', (r) => second.test(r.url()) && asked++);
  await page.route(second, async (route) => { // slow: Show more and ↓ meanwhile
    await new Promise((r) => setTimeout(r, 500));
    await route.continue();
  });
  await page.getByRole('button', { name: 'Show more' }).click();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  await expect(rows(page)).toHaveCount(52);
  await expect(page).toHaveURL(at(ids[1]));
  await expect(rows(page).nth(50)).toBeFocused();
  await expect(shown(page)).toContainText('Line number 2 of');
  expect(asked).toBe(1);
  await page.keyboard.press('j');
  await page.keyboard.press('j'); // the very last: it stays
  await expect(page).toHaveURL(at(ids[0]));
  await expect(rows(page).nth(51)).toBeFocused();
});

test('Documents: j, Enter and o open a document’s highlights; there j moves, Enter and o open the drawer, Esc closes it; f and n; never while typing', async ({ page }) => {
  const { id, choosing } = await seed(page);
  await page.goto('/#/highlights');
  await expect(items(page).locator('.t')).toHaveText([/On choosing$/, /On slowness$/]); // newest saved first

  // Typing in the search field, the keys are text.
  const find = page.getByRole('searchbox', { name: 'Find a document you highlighted' });
  await find.click();
  await page.keyboard.type('j');
  await expect(find).toHaveValue('j');
  await expect(items(page).first()).not.toBeFocused();
  await find.fill('');
  await expect(items(page)).toHaveCount(2);
  await page.locator('aside h1').click(); // out of the field

  await page.keyboard.press('j');
  await expect(items(page).nth(0)).toBeFocused();
  await page.keyboard.press('j');
  await expect(items(page).nth(1)).toBeFocused();
  await page.keyboard.press('j'); // the last: it stays
  await expect(items(page).nth(1)).toBeFocused();
  await page.keyboard.press('k');
  await expect(items(page).nth(0)).toBeFocused();
  await expect(page).toHaveURL(/#\/highlights$/); // the focus moves; nothing opens
  const view = new RegExp(`#/reader/${choosing}/highlights\\?from=highlights$`);
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(view);
  await expect(page.locator('.end-view h2')).toHaveText('On choosing'); // the Reader, before Back
  await page.goBack();
  await expect(page.getByText('Pick a document to see its highlights.')).toBeVisible(); // Highlights, not the Reader's list
  await expect(items(page)).toHaveCount(2);
  await expect(items(page).nth(0)).toBeFocused(); // the row opened
  await page.keyboard.press('o');
  await expect(page).toHaveURL(view);
  await expect(page.locator('.end-view h2')).toHaveText('On choosing');

  const [first, second] = [inView(page, FIRST), inView(page, SECOND)];
  await expect(second).toBeVisible(); // its highlights loaded: the title comes first, from the list
  await page.keyboard.press('j');
  await expect(first.locator('.quote')).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(second.locator('.quote')).toBeFocused();
  await page.keyboard.press('j'); // the last: it stays
  await expect(second.locator('.quote')).toBeFocused();
  await page.keyboard.press('k');
  await expect(first.locator('.quote')).toBeFocused();

  // Enter opens its drawer, Esc closes it, the focus back on the passage.
  await page.keyboard.press('Enter');
  await expect(first.getByRole('textbox', { name: 'Note' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(first.locator('.drawer')).toHaveCount(0);
  await expect(first.locator('.quote')).toBeFocused();
  // o too, and Esc from a control in the drawer (not the note's own).
  await page.keyboard.press('o');
  await expect(first.getByRole('textbox', { name: 'Note' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(first.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(first.locator('.drawer')).toHaveCount(0);
  await expect(first.locator('.quote')).toBeFocused();

  // n writes its note; f stars it.
  await page.keyboard.press('n');
  await page.keyboard.type('Worth it');
  const saved = page.waitForResponse((r) => r.url().includes(`/highlights/${id[FIRST]}`) && r.request().method() === 'PATCH');
  await page.keyboard.press('Control+Enter');
  await saved;
  await expect(first.locator('.note')).toContainText('Worth it');
  await expect(first.locator('.quote')).toBeFocused();
  const starred = page.waitForResponse((r) => r.url().endsWith('/favorite') && r.request().method() === 'PUT');
  await page.keyboard.press('f');
  await starred;
  await expect(first.getByRole('button', { name: 'Favorite' })).toHaveAttribute('aria-pressed', 'true');
});

test('Documents: ↓ at the last one loaded loads the next page and goes on to it', async ({ page }) => {
  const h = await writeHeaders(page);
  for (let i = 0; i < 51; i++) {
    const doc = (await (await page.request.post('/e2e/library', { data: { title: `Document ${i + 1}`, html: HTML } })).json()).id as string;
    expect((await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers: h, data: { content: FIRST } })).status()).toBe(201);
  }
  await page.goto('/#/highlights');
  await expect(items(page)).toHaveCount(50);
  await items(page).nth(49).focus();
  const next = page.waitForRequest(/\/reading\/documents\?limit=50&offset=50&highlighted=true$/);
  await page.keyboard.press('ArrowDown');
  await next;
  await expect(items(page)).toHaveCount(51);
  await expect(items(page).nth(50)).toBeFocused();
  await expect(page).toHaveURL(/#\/highlights$/);
});

test('Back from the Reader to Documents: the row opened has the focus, in view, and j goes on from it', async ({ page }) => {
  const docs = await documents(page, 20);
  await page.goto('/#/highlights');
  await expect(items(page)).toHaveCount(20);
  await expect(items(page).nth(0).locator('.t')).toHaveText(/Document 20$/);
  await items(page).nth(15).focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`#/reader/${docs[15]}/highlights\\?from=highlights$`));
  await expect(page.locator('.end-view h2')).toHaveText('Document 5');
  await page.goBack();
  await expect(page).toHaveURL(/#\/highlights$/);
  await expect(items(page).nth(15)).toBeFocused();
  await expect(items(page).nth(15)).toBeInViewport();
  await page.keyboard.press('j');
  await expect(items(page).nth(16)).toBeFocused();

  // Next in the Reader, then Back twice: the row of the one it came back from.
  await page.keyboard.press('Enter');
  await expect(page.locator('.end-view h2')).toHaveText('Document 4');
  await page.getByRole('group', { name: 'This article' }).locator('.next').click();
  await expect(page.locator('.end-view h2')).toHaveText('Document 3');
  await page.goBack();
  await expect(page.locator('.end-view h2')).toHaveText('Document 4');
  await page.goBack();
  await expect(items(page).nth(16)).toBeFocused();

  // Elsewhere first, then Highlights: no row is handed back, so j starts at the first (from row 16 it would go to 17).
  await page.keyboard.press('Enter');
  await expect(page.locator('.end-view h2')).toHaveText('Document 4');
  await page.goto('/#/reader');
  await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible(); // the Reader's own list now
  await page.goto('/#/highlights');
  await expect(items(page)).toHaveCount(20);
  await page.keyboard.press('j');
  await expect(items(page).nth(0)).toBeFocused();
});

test('Back from Show in article to a favorite: its row has the focus, in view, and j goes on from it', async ({ page }) => {
  const ids = await starred(page, 20);
  await page.goto(`/#/highlights/favorites/${ids[15]}`);
  await expect(rows(page).nth(15)).toHaveAttribute('aria-current', 'page');
  await shown(page).locator('.quote').click();
  await shown(page).getByRole('button', { name: 'Show in article' }).click();
  await expect(page).toHaveURL(new RegExp(`\\?h=${ids[15]}&from=favorites/${ids[15]}$`));
  await expect(page.locator('article .body')).toContainText('Line number 5 of');
  await page.goBack();
  await expect(page).toHaveURL(at(ids[15]));
  await expect(rows(page).nth(15)).toBeFocused();
  await expect(rows(page).nth(15)).toBeInViewport();
  await page.keyboard.press('j');
  await expect(page).toHaveURL(at(ids[16]));
  await expect(rows(page).nth(16)).toBeFocused();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true });

  test('Favorites: j moves along the list, Enter opens one, j shows the next (a drawer left open closed), Esc goes back to the list', async ({ page }) => {
    const { id } = await seed(page, true);
    await page.goto('/#/highlights/favorites');
    await expect(rows(page)).toHaveCount(3);
    await expect(page.locator('.favorites')).toBeHidden();
    await page.keyboard.press('j');
    await expect(rows(page).nth(0)).toBeFocused();
    await page.keyboard.press('j');
    await expect(rows(page).nth(1)).toBeFocused();
    await expect(page).toHaveURL(/#\/highlights\/favorites$/); // nothing opens
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(at(id[SECOND]));
    await expect(shown(page)).toContainText(SECOND);
    await page.keyboard.press('n'); // a drawer, left open
    await expect(notes(page)).toBeFocused();
    await page.keyboard.press('Tab');
    await page.keyboard.press('j');
    await expect(page).toHaveURL(at(id[FIRST]));
    await expect(shown(page)).toContainText(FIRST);
    await expect(notes(page)).toHaveCount(0);
    await expect(shown(page).locator('.quote')).toBeFocused();
    await page.keyboard.press('Escape'); // once
    await expect(page).toHaveURL(/#\/highlights\/favorites$/);
    await expect(page.locator('.favorites')).toBeHidden();
    await expect(rows(page).nth(2)).toBeFocused();
  });

  test('a document’s highlights view: Esc closes the drawer, then goes back to the list; from Delete’s question it only keeps', async ({ page }) => {
    const { choosing } = await seed(page);
    await page.goto(`/#/reader/${choosing}/highlights?from=highlights`);
    const first = inView(page, FIRST);
    await expect(inView(page, SECOND)).toBeVisible();
    await expect(page.locator('.end-view h2')).toBeFocused(); // the view is up, its keys bound (as the test waits)
    await page.keyboard.press('j'); // the library's writability known or not (the test below)
    await expect(first.locator('.quote')).toBeFocused();
    await page.keyboard.press('o');
    await expect(notes(page)).toBeFocused();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Escape');
    await expect(notes(page)).toHaveCount(0);
    await expect(first.locator('.quote')).toBeFocused();

    // Delete asks; Esc there is Keep, and no more.
    const view = page.locator('.end-view');
    await view.getByRole('button', { name: 'Delete' }).click();
    await expect(view.getByRole('button', { name: 'Keep' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(view.getByRole('button', { name: 'Keep' })).toHaveCount(0);
    await expect(view.getByRole('button', { name: 'Delete' })).toBeFocused();
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}/highlights\\?from=highlights$`));

    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(/#\/highlights$/);
  });

  test('j before the library is known to be writable: the focus stays on the passage, then on the button that replaces it', async ({ page }) => {
    const { choosing } = await seed(page);
    // The reading list's answer says the library is writable; held back till j has put the focus on the read-only passage.
    let answer!: () => void;
    const held = new Promise<void>((ok) => (answer = ok));
    await page.route((url) => url.pathname === '/ui/api/reading/documents', async (route) => {
      await held;
      await route.continue();
    });
    await page.goto(`/#/reader/${choosing}/highlights?from=highlights`);
    const first = inView(page, FIRST);
    await expect(page.locator('.end-view h2')).toBeFocused();
    await expect(first.locator('.quote')).toHaveCount(0);
    await page.keyboard.press('j');
    await expect(first.locator('blockquote[tabindex]')).toBeFocused();
    answer();
    await expect(first.locator('.quote')).toBeFocused();
    await page.keyboard.press('j'); // on from it, not from the top
    await expect(inView(page, SECOND).locator('.quote')).toBeFocused();
  });

  test('Back from the Reader, by Esc or a favorite’s row in the strip: the row opened has the focus; a favorite, its paper', async ({ page }) => {
    const { choosing, id } = await seed(page, true);
    await page.goto('/#/highlights');
    await expect(items(page)).toHaveCount(2);
    await items(page).nth(1).tap();
    await expect(page.locator('.end-view h2')).toHaveText('On slowness');
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(/#\/highlights$/);
    await expect(items(page).nth(1)).toBeFocused();
    await page.keyboard.press('k');
    await expect(items(page).nth(0)).toBeFocused();

    await page.goto(`/#/highlights/favorites/${id[SECOND]}`);
    await shown(page).locator('.quote').tap();
    await shown(page).getByRole('button', { name: 'Show in article' }).tap();
    await expect(page).toHaveURL(new RegExp(`#/reader/${choosing}\\?h=${id[SECOND]}&from=favorites/${id[SECOND]}$`));
    await page.getByRole('button', { name: /^Highlights: show the list/ }).tap(); // Favorites, that one marked: its row is the way back
    await page.getByRole('list', { name: 'Your favorites' }).locator('[aria-current="page"]').tap();
    await expect(page).toHaveURL(at(id[SECOND]));
    await expect(page.locator('.favorites h2')).toBeFocused();
    await page.keyboard.press('j'); // the next, on the paper: SLOWLY, SECOND, FIRST
    await expect(page).toHaveURL(at(id[FIRST]));
    await expect(shown(page)).toContainText(FIRST);
  });
});
