// Highlights' Documents list tags an article Article beside a book's Book and an episode's Podcast. A passage
// and its note show as their source wrote them (Snipd's transcript and AI note are Markdown, as the server's /e2e/book
// brings one here): bold, a list of three, paragraphs, upright, in a document's highlights view, on Favorites' paper and
// on a review card; a list's row runs it on one line, its bold kept. A screen reader gets the list as a list, and the
// passage's caret is its button: Enter, o and a tap open it; a selection in the note doesn't. An https link opens in a
// new tab, without a referrer; raw HTML and a javascript: link in a passage are text. At 360 px the same, nothing
// scrolling sideways. These check what the browser shows, after DOMPurify; markdown.test.ts holds the renderer itself.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const SNIP = '**Host** (00:00:01)\nWelcome to the show.\n\nThree things:\n- one\n- **two**\n- three\n\nThe second paragraph, [linked](https://example.com/show).';
const NOTE = '- an AI note\n- of *two* points';
const HOSTILE = 'Before <img src=x onerror=alert(1)> [click](javascript:alert(2)) after';

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** An article with a highlight, a book, and an episode whose newest snip is SNIP (the review's first) with its note. */
async function seed(page: Page): Promise<{ episode: string; snip: string }> {
  const h = await writeHeaders(page);
  const article = (await (await page.request.post('/e2e/library', { data: { title: 'On choosing', html: '<p>The first rule is to choose.</p>' } })).json()).id;
  expect((await page.request.post(`/ui/api/reading/documents/${article}/highlights`, { headers: h, data: { content: 'The first rule is to choose.' } })).status()).toBe(201);
  await page.request.post('/e2e/book', { data: { title: 'A Field Guide', highlights: [{ content: 'Start where the noise is lowest.', location: 1 }] } });
  const episode = (await (await page.request.post('/e2e/book', { data: { title: 'On Slow Gardens', category: 'podcasts', highlights: [
    { content: HOSTILE, location: 20 }, { content: SNIP, notes: NOTE, location: 10 }] } })).json()).id as string;
  const hls = (await (await page.request.get(`/ui/api/reading/highlights?document_id=${episode}`)).json()).highlights as { id: string; content: string }[];
  const snip = hls.find((x) => x.content === SNIP)!.id;
  expect((await page.request.put(`/ui/api/reading/highlights/${snip}/favorite`, { headers: h })).status()).toBe(200);
  return { episode, snip };
}

const items = (page: Page) => page.locator('aside .item');
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

for (const phone of [false, true]) test(`tags by kind, and a passage and its note keep their formatting everywhere${phone ? ' at 360 px' : ''}`, async ({ page, pinClock }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await pinClock(`2026-12-${phone ? 12 : 11}T10:00:00+01:00`); // the snips a week old; a day's set each (kept once picked)
  const { episode } = await seed(page);

  // Documents: each document's kind, an article too; the Reader's own list says nothing of it (reader.spec).
  await page.goto('/#/highlights');
  await expect(items(page)).toHaveCount(3);
  await expect(items(page).filter({ hasText: 'On choosing' }).locator('.place')).toHaveText('Article');
  await expect(items(page).filter({ hasText: 'A Field Guide' }).locator('.place')).toHaveText('Book');
  await expect(items(page).filter({ hasText: 'On Slow Gardens' }).locator('.place')).toHaveText('Podcast');

  // The episode's highlights view: the snip's bold, its list of three and its paragraphs, upright; its note's list.
  await items(page).filter({ hasText: 'On Slow Gardens' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${episode}/highlights`));
  const snip = page.locator('.end-view .hls > li').filter({ hasText: 'Welcome to the show.' });
  const passage = snip.locator('.passage');
  await expect(passage.locator('strong')).toHaveText(['Host', 'two']);
  await expect(passage.getByRole('list').getByRole('listitem')).toHaveText(['one', 'two', 'three']);
  await expect(passage.locator(':scope > p')).toHaveText([/^Host \(00:00:01\)\s*Welcome to the show\.$/, 'Three things:', 'The second paragraph, linked.']);
  const link = passage.getByRole('link', { name: 'linked' });
  await expect(link).toHaveAttribute('href', 'https://example.com/show');
  await expect(link).toHaveAttribute('target', '_blank');
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer nofollow');
  await expect(passage).toHaveCSS('font-style', 'normal');
  await expect(passage.locator('br')).toHaveCount(1); // the transcript's line break, kept
  await expect(snip.locator('.note').getByRole('listitem')).toHaveText(['an AI note', 'of two points']);
  await expect(snip.locator('.note em')).toHaveText('two');

  // Its caret is its button, named by its first words: Enter, o and a tap on the passage each open it.
  const open = snip.getByRole('button', { name: /^Host \(00:00:01\) Welcome to the show\./ });
  await expect(open).toHaveAttribute('aria-expanded', 'false');
  await open.focus();
  await page.keyboard.press('Enter');
  await expect(open).toHaveAttribute('aria-expanded', 'true');
  await expect(snip.getByLabel('Note')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(open).toHaveAttribute('aria-expanded', 'false');
  await expect(open).toBeFocused();
  await page.keyboard.press('o');
  await expect(open).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('Escape');
  await passage.locator('li').first().click();
  await expect(open).toHaveAttribute('aria-expanded', 'true');
  await snip.getByRole('button', { name: 'Cancel' }).click();
  await expect(snip.getByRole('button', { name: 'Edit note: an AI note of two points' })).toBeVisible();
  // A selection in the note is for copying: it doesn't open the drawer; a tap does.
  // Cancel slides the drawer out above the note (220 ms) while the note is already there: the drag starts once the
  // drawer is gone, and the note no longer moves.
  await expect(snip.locator('.drawer')).toHaveCount(0);
  const noteText = snip.locator('.note .text');
  const box = (await noteText.boundingBox())!;
  await page.mouse.move(box.x + 2, box.y + 8);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + 8, { steps: 6 });
  await page.mouse.up();
  const selected = await noteText.evaluate((note) => {
    const s = getSelection();
    return { text: s?.toString() ?? '', inside: Boolean(s?.toString()) && note.contains(s!.anchorNode) && note.contains(s!.focusNode) };
  });
  expect(selected.inside, `the note's own text is selected, not ${JSON.stringify(selected.text)}`).toBe(true);
  await expect(open).toHaveAttribute('aria-expanded', 'false');
  await noteText.getByText('an AI note').click();
  await expect(open).toHaveAttribute('aria-expanded', 'true');
  await snip.getByRole('button', { name: 'Cancel' }).click();

  // Raw HTML and a javascript: link are the passage's text, never markup (the CSP guard fails on any inline handler run).
  const hostile = page.locator('.end-view .hls > li .passage').filter({ hasText: 'Before' });
  await expect(hostile).toHaveText('Before <img src=x onerror=alert(1)> click after');
  await expect(hostile.locator('img, a, script')).toHaveCount(0);
  if (phone) expect(await sideways(page)).toBeLessThanOrEqual(0);

  // Favorites: the row on one line, its bold kept and its items a dot apart; the paper as the highlights view has it.
  await page.goto('/#/highlights/favorites');
  const row = page.getByRole('list', { name: 'Your favorites' }).getByRole('link').first();
  await expect(row.locator('.t strong')).toHaveText(['Host', 'two']);
  await expect(row.locator('.t')).toContainText('Three things: one · two · three The second paragraph, linked.');
  await expect(row.locator('.t a')).toHaveCount(0); // the row is the link
  await expect(row.locator('.t :is(p, ul, li, br)')).toHaveCount(0);
  if (phone) await row.click();
  const paper = page.locator('.favorites .hls > li .passage');
  await expect(paper.getByRole('list').getByRole('listitem')).toHaveText(['one', 'two', 'three']);
  await expect(paper.locator(':scope > p')).toHaveCount(3);
  if (phone) expect(await sideways(page)).toBeLessThanOrEqual(0);

  // The review card: the same, upright, and its note's pen edits it.
  await page.goto('/#/highlights/review');
  const card = page.locator('.review .card');
  await expect(card.locator('blockquote strong')).toHaveText(['Host', 'two']);
  await expect(card.locator('blockquote').getByRole('list').getByRole('listitem')).toHaveText(['one', 'two', 'three']);
  await expect(card.locator('blockquote > p')).toHaveCount(3);
  await expect(card.locator('blockquote')).toHaveCSS('font-style', 'normal');
  await expect(card.locator('.note').getByRole('listitem')).toHaveText(['an AI note', 'of two points']);
  await card.getByRole('button', { name: 'Edit note: an AI note of two points' }).click();
  await expect(card.getByLabel('Note')).toHaveValue(NOTE);
  if (phone) expect(await sideways(page)).toBeLessThanOrEqual(0);
});
