// A book (an import's, brought over once, or Kindle's) is a document whose highlights are its content. Seeded
// here as a way in brings one (the server's /e2e/book), its highlights stored out of their order. It shows under
// Highlights → Books, in location order, opening its highlights view with no article, no way back to one, no Archive,
// Share or Edit passage; the Reader's Inbox never lists it, and any address of it opens that view, a highlight's (?h=) at it.
// At 360 px nothing scrolls sideways.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const HTML = '<p>The first rule is to choose. You cannot read everything slowly.</p>';
const OUT_OF_ORDER = [
  { content: 'Attention is the rarest form of generosity.', location: 2210 },
  { content: 'Start where the noise is lowest.', location: 120 },
  { content: 'A quiet hour is built, not found.', location: 845 },
];
const IN_ORDER = ['Start where the noise is lowest.', 'A quiet hour is built, not found.', 'Attention is the rarest form of generosity.'];

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** A book, and an article with a highlight beside it in the Inbox. */
async function seed(page: Page): Promise<{ book: string; article: string }> {
  const article = (await (await page.request.post('/e2e/library', { data: { title: 'On choosing', author: 'Ana Example', html: HTML } })).json()).id as string;
  const made = await page.request.post(`/ui/api/reading/documents/${article}/highlights`, { headers: await writeHeaders(page), data: { content: 'The first rule is to choose.' } });
  expect(made.status(), await made.text()).toBe(201);
  const book = (await (await page.request.post('/e2e/book', { data: { title: 'A Field Guide to Attention', author: 'Mara Example', highlights: OUT_OF_ORDER } })).json()).id as string;
  return { book, article };
}

const items = (page: Page) => page.locator('aside .item');
const view = (page: Page) => page.locator('.end-view');
const kinds = (page: Page) => page.getByRole('combobox', { name: 'Show articles, books or podcasts' });
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

async function theBook(page: Page, book: string) {
  await page.goto('/#/highlights');
  await expect(items(page)).toHaveCount(2);
  await kinds(page).selectOption('books');
  await expect(items(page)).toHaveText([/A Field Guide to Attention/]);
  await expect(items(page).locator('.place')).toHaveText('Book');
  await expect(items(page).locator('.dot')).toHaveCount(0); // opened: no unread dot
  await kinds(page).selectOption('articles');
  await expect(items(page)).toHaveText([/On choosing/]);
  await kinds(page).selectOption('books');
  await expect(items(page)).toHaveText([/A Field Guide to Attention/]); // else the click can land on the article still listed

  await items(page).first().click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${book}/highlights\\?from=highlights$`));
  await expect(view(page).getByRole('heading', { name: 'A Field Guide to Attention', level: 2 })).toBeVisible();
  await expect(view(page).locator('.hls li .passage')).toHaveText(IN_ORDER); // in location order, though stored otherwise
  await expect(view(page).getByRole('button', { name: 'Back to the article' })).toHaveCount(0);
  await expect(view(page).getByRole('button', { name: 'Archive' })).toHaveCount(0);
  await expect(view(page).getByRole('button', { name: /^Share/ })).toHaveCount(0);
  await expect(page.locator('.scroll article')).toHaveCount(0); // no article text beneath
  await view(page).locator('.hls li .quote').first().click(); // its drawer: no Edit passage, no Show in article
  await expect(view(page).getByRole('button', { name: 'Edit passage' })).toHaveCount(0);
  await expect(view(page).getByRole('button', { name: 'Show in article' })).toHaveCount(0);
}

test('a book shows under Highlights → Books in location order, with no article, and never in the Reader’s Inbox', async ({ page }) => {
  const { book } = await seed(page);
  await theBook(page, book);

  await page.goto('/#/reader');
  await expect(items(page)).toHaveText([/On choosing/]); // the Inbox: the article only
  await page.getByRole('searchbox', { name: 'Find in your library' }).fill('Attention');
  await expect(page.locator('aside')).toContainText('Nothing matches.');

  // Any address of it (a search hit's, a task's) opens its highlights view.
  await page.goto(`/#/reader/${book}`);
  await expect(page).toHaveURL(new RegExp(`#/reader/${book}/highlights\\?from=highlights$`));
  await expect(view(page).locator('.hls li')).toHaveCount(3);

  // A task's link to one of its highlights (?h=) lands on that highlight, the address keeping it.
  const hls = (await (await page.request.get(`/ui/api/reading/documents/${book}`)).json()).highlights as { id: string; content: string }[];
  const last = hls[hls.length - 1];
  await page.goto('/#/highlights');
  await page.goto(`/#/reader/${book}?h=${last.id}`);
  await expect(page).toHaveURL(new RegExp(`#/reader/${book}/highlights\\?h=${last.id}&from=highlights$`));
  await expect(view(page).locator('.hls li .quote').last()).toBeFocused();
  await expect(view(page).locator('.hls li .quote').last()).toHaveAccessibleName(last.content); // the passage's button, named by it
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true });

  test('a book under Highlights → Books, its highlights in order, nothing sideways at 360 px', async ({ page }) => {
    const { book } = await seed(page);
    await theBook(page, book);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await page.getByRole('button', { name: /^Highlights: show the list/ }).click(); // Highlights' list, folded beside it (docs/UI.md rule 9)
    await page.locator('aside').getByRole('group', { name: 'Highlights' }).getByRole('button', { name: 'Documents' }).click();
    await expect(page).toHaveURL(/#\/highlights$/);
    await expect(items(page)).toHaveText([/A Field Guide to Attention/]); // the filter stays
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
});
