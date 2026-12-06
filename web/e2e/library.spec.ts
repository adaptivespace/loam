// The Reader on loam's own library. A document as a way in will bring one (the server's
// /e2e/library): read it, highlight a passage, note it, archive it and Undo, delete the highlight.
// Every change is kept in loam. The library goes after each test, so the other specs find the Reader as they expect
// it (empty, or as they seed it): by the server's own route, since the owner's API refuses.
// A highlight's note in its drawer, in the article's highlights view, desktop and phone: by tap, by keys,
// a draft kept, × with Undo, a double-click's word kept selected, its drawer open or not; and the drawer's motion, none
// under prefers-reduced-motion. A selection snaps to whole words and balanced quotes, as the page shows it; Edit
// passage, from the highlights view, desktop and phone: its edges nudged a word at a time, by Shift with an arrow or a
// click, Cancel, Save (the same id), Undo, back in the view at that highlight, and one over another highlight refused.
// In the row at the foot of the highlights view (no Later), Share makes the header's link, Next opens the next, and Delete asks
// first, Keep (or Esc) leaves the article, Delete removes it and opens the next, desktop and phone.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { ends, writeHeaders } from './helpers';

const HTML = '<p>The first rule is to choose. You cannot read everything slowly.</p><p>Most of what arrives deserves a glance.</p>';

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** Select `text` in the article and end the selection as a keyboard does (reader.spec.ts's `select` and `byKeys`). */
async function highlight(page: Page, text: string) {
  await page.locator('article .body').evaluate((body, wanted) => {
    const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const at = (n as Text).data.indexOf(wanted);
      if (at >= 0) return void getSelection()!.setBaseAndExtent(n, at, n, at + wanted.length);
    }
  }, text);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Shift+ArrowLeft');
}

test('a document in loam’s own library: highlight, note, Archive and Undo, delete, all kept in loam', async ({ page }) => {
  await page.goto('/');
  const made = await page.request.post('/e2e/library', { data: { title: 'On choosing', author: 'Ana Example', html: HTML } });
  expect(made.ok()).toBe(true);
  const { id } = await made.json();
  await page.goto('/#/reader');
  await page.locator('aside').getByRole('link', { name: /On choosing/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${id}$`));
  const article = page.locator('article');
  await expect(article.getByText('Most of what arrives deserves a glance.')).toBeVisible();
  const view = page.locator('.end-view');
  await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
  await expect(view.getByText('Nothing highlighted yet.')).toBeVisible();
  await view.getByRole('button', { name: 'Back to the article' }).click();

  await highlight(page, 'The first rule is to choose.');
  await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
  const mine = view.locator('.hls li').filter({ hasText: 'The first rule is to choose.' });
  await expect(mine).toHaveCount(1);
  await expect(view.locator('.hls li.pending, .hls li.failed')).toHaveCount(0); // nothing waits: there's nowhere to send it
  await mine.getByRole('button', { name: 'The first rule is to choose.' }).click();
  await mine.getByLabel('Note', { exact: true }).fill('the rule of the week');
  await mine.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(mine.getByText('the rule of the week')).toBeVisible();

  await view.getByRole('button', { name: 'Archive', exact: true }).click();
  await expect(page.locator('aside').getByRole('link', { name: /On choosing/ })).toHaveCount(0);
  await page.getByRole('status').locator('.toast', { hasText: 'Archived' }).getByRole('button', { name: 'Undo' }).click();
  await expect(page.locator('aside .item').filter({ hasText: 'On choosing' })).toHaveCount(1); // back in the Inbox
  await expect.poll(async () => (await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).location).toBe('new');

  await page.locator('aside').getByRole('link', { name: /On choosing/ }).click();
  await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
  await mine.getByRole('button', { name: 'The first rule is to choose.' }).click();
  await mine.getByRole('button', { name: 'Delete' }).click();
  await mine.getByRole('button', { name: 'Delete' }).click(); // "Delete it?"
  await expect(view.locator('.hls blockquote')).toHaveCount(0);
  const kept = await (await page.request.get(`/ui/api/reading/documents/${id}`)).json();
  expect([kept.location, kept.highlights]).toEqual(['new', []]);
});

const FIRST = 'The first rule is to choose.';
const SECOND = 'Most of what arrives deserves a glance.';

/** A document in loam's own library with two highlights, made through the API as a selection makes them. */
async function noted(page: Page): Promise<string> {
  await page.goto('/');
  const made = await page.request.post('/e2e/library', { data: { title: 'On choosing', author: 'Ana Example', html: HTML } });
  expect(made.ok()).toBe(true);
  const { id } = await made.json();
  const h = await writeHeaders(page);
  for (const content of [FIRST, SECOND]) {
    expect((await page.request.post(`/ui/api/reading/documents/${id}/highlights`, { headers: h, data: { content } })).status()).toBe(201);
  }
  return id;
}

/** Each highlight's notes, as loam keeps them. */
const kept = async (page: Page, id: string) =>
  Object.fromEntries(((await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights as { content: string; notes: string }[])
    .map((h) => [h.content, h.notes]));

const quote = (li: Locator) => li.locator('.quote'); // the passage's button: its caret

for (const [device, viewport] of [['desktop', { width: 1440, height: 900 }], ['phone', { width: 360, height: 740 }]] as const) {
  test.describe(`a highlight's note, ${device}`, () => {
    test.use({ viewport });
    for (const where of ['button', 'address'] as const) {
      test(`in the highlights view, by its ${where}: tap, Save, edit, Cancel, a draft kept, × and Undo, a double-click, by keys`, async ({ page }) => {
        const id = await noted(page);
        await page.goto(where === 'button' ? `/#/reader/${id}` : `/#/reader/${id}/highlights`);
        if (where === 'button') await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
        const list = page.locator('.end-view .hls');
        const [first, second] = [FIRST, SECOND].map((t) => list.locator('li').filter({ hasText: t }));
        await expect(quote(first)).toHaveAttribute('aria-expanded', 'false');

        // A selection inside a passage opens nothing: its text can be copied.
        // Across its first line's own characters, measured once the serif is in: a passage that wraps (a phone, beside the
        // list's strip) has no text at its box's middle, which is the gap between two lines.
        await first.locator('blockquote').scrollIntoViewIfNeeded();
        await page.evaluate(() => document.fonts.ready);
        const [from, to] = await first.locator('blockquote').evaluate((q) => {
          const t = document.createTreeWalker(q, NodeFilter.SHOW_TEXT).nextNode()!;
          const at = (i: number) => { const r = document.createRange(); r.setStart(t, i); r.setEnd(t, i + 1); return r.getBoundingClientRect(); };
          const [a, b] = [at(0), at(Math.min(8, t.textContent!.length - 1))];
          return [{ x: a.left + 1, y: a.top + a.height / 2 }, { x: b.right - 1, y: b.top + b.height / 2 }];
        });
        await page.mouse.move(from.x, from.y);
        await page.mouse.down();
        await page.mouse.move(to.x, to.y, { steps: 6 });
        await page.mouse.up();
        expect(await page.evaluate(() => getSelection()?.toString() ?? '')).not.toBe('');
        await expect(quote(first)).toHaveAttribute('aria-expanded', 'false');
        // Nor does a double-click's word, though its first click alone would.
        await first.locator('blockquote').getByText(FIRST).dblclick({ position: { x: 8, y: 10 } }); // on "The"
        expect(await page.evaluate(() => getSelection()?.toString().trim() ?? '')).toMatch(/^\w+$/);
        await expect(quote(first)).toHaveAttribute('aria-expanded', 'false');
        await expect(first.getByLabel('Note', { exact: true })).toHaveCount(0, { timeout: 1000 }); // closed again, its slide done

        // Tap, type, Save: the note beneath the passage, kept after a reload.
        await quote(first).click();
        await expect(quote(first)).toHaveAttribute('aria-expanded', 'true');
        const field = first.getByLabel('Note', { exact: true });
        await expect(field).toBeFocused();
        await expect(field).toHaveAttribute('placeholder', 'Leave a thought…');
        await expect(first.getByRole('button', { name: 'Save', exact: true })).toBeInViewport();
        await field.fill('choose, then keep');
        await first.getByRole('button', { name: 'Save', exact: true }).click();
        await expect(field).toHaveCount(0);
        await expect(quote(first)).toBeFocused();
        await expect(first.getByRole('button', { name: 'Edit note: choose, then keep' })).toBeVisible();
        await page.reload();
        await expect(first.getByRole('button', { name: 'Edit note: choose, then keep' })).toBeVisible();

        // Tap the note to edit it.
        await first.getByRole('button', { name: 'Edit note: choose, then keep' }).click();
        await expect(field).toHaveValue('choose, then keep');
        await field.fill('choose, and keep few');
        await first.getByRole('button', { name: 'Save', exact: true }).click();
        await expect(first.getByRole('button', { name: 'Edit note: choose, and keep few' })).toBeVisible();

        // Cancel discards a change, and its draft.
        await quote(first).click();
        await field.fill('never mind');
        await first.getByRole('button', { name: 'Cancel' }).click();
        await expect(first.getByRole('button', { name: 'Edit note: choose, and keep few' })).toBeVisible();
        await quote(first).click();
        await expect(field).toHaveValue('choose, and keep few');
        // Its drawer open, a double-click's word stays selected, and the drawer open.
        await first.locator('blockquote').getByText(FIRST).dblclick({ position: { x: 8, y: 10 } }); // on "The"
        await expect(quote(first)).toHaveAttribute('aria-expanded', 'true');
        await expect(field).not.toBeFocused();
        await page.waitForTimeout(300); // past the drawer's slide
        expect(await page.evaluate(() => getSelection()?.toString().trim() ?? '')).toBe('The');
        await expect(field).toHaveValue('choose, and keep few');

        // Another highlight closes this one and keeps what was typed in it, as its draft.
        await field.fill('half a thought');
        await quote(second).click();
        await expect(list.getByLabel('Note', { exact: true })).toHaveCount(1);
        await expect(second.getByLabel('Note', { exact: true })).toBeFocused();
        await expect(first).toContainText('Draft, not saved yet.');
        await quote(first).click();
        await expect(second.getByLabel('Note', { exact: true })).toHaveCount(0);
        await expect(field).toHaveValue('half a thought');
        await first.getByRole('button', { name: 'Cancel' }).click();
        await expect(first).not.toContainText('Draft');

        // × clears it at once; Undo brings it back.
        await first.getByRole('button', { name: 'Remove the note' }).click();
        await expect(first.getByRole('button', { name: /^Edit note/ })).toHaveCount(0);
        await expect.poll(async () => (await kept(page, id))[FIRST]).toBe('');
        await page.getByRole('status').locator('.toast', { hasText: 'Note removed' }).getByRole('button', { name: 'Undo' }).click();
        await expect(first.getByRole('button', { name: 'Edit note: choose, and keep few' })).toBeVisible();

        // Keys only: Enter opens, Ctrl+Enter saves, Esc cancels, Space toggles; the focus comes back to the passage.
        await quote(second).focus();
        await page.keyboard.press('Enter');
        await expect(second.getByLabel('Note', { exact: true })).toBeFocused();
        await page.keyboard.type('by keys');
        await page.keyboard.press('Control+Enter');
        await expect(quote(second)).toBeFocused();
        await expect(second.getByRole('button', { name: 'Edit note: by keys' })).toBeVisible();
        await page.keyboard.press('Enter');
        await page.keyboard.type(' and more');
        await page.keyboard.press('Escape');
        await expect(second.getByLabel('Note', { exact: true })).toHaveCount(0);
        await expect(quote(second)).toBeFocused();
        await page.keyboard.press('Space');
        await expect(second.getByLabel('Note', { exact: true })).toHaveValue('by keys');
        await page.keyboard.press('Escape');
        expect(await kept(page, id)).toEqual({ [FIRST]: 'choose, and keep few', [SECOND]: 'by keys' });

        // Deleted, the focus goes to the next passage, else the one before, else the list, never to the page.
        await quote(first).click();
        await first.getByRole('button', { name: 'Delete' }).click();
        await first.getByRole('button', { name: 'Delete' }).click();
        await expect(first).toHaveCount(0);
        await expect(quote(second)).toBeFocused();
        await quote(second).click();
        await second.getByRole('button', { name: 'Delete' }).click();
        await second.getByRole('button', { name: 'Delete' }).click();
        await expect(list.locator('blockquote')).toHaveCount(0);
        await expect(list).toBeFocused();
      });
    }
  });
}

test('the drawer opens in about 220 ms, and at once with reduced motion', async ({ page }) => {
  const id = await noted(page);
  /** The drawer's height a frame after the passage is clicked, and its whole height. */
  const opening = () => page.locator('.end-view .hls [aria-expanded]').first().evaluate(async (el) => {
    (el as HTMLElement).click();
    await new Promise(requestAnimationFrame);
    const drawer = el.closest('li')!.querySelector<HTMLElement>('[id$="-drawer"]')!;
    return [drawer.getBoundingClientRect().height, drawer.scrollHeight];
  });
  await page.goto(`/#/reader/${id}/highlights`);
  const [mid, whole] = await opening();
  expect(mid).toBeLessThan(whole);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.reload();
  const [at, all] = await opening();
  expect(at).toBeCloseTo(all, 0);
});

test('the highlights view, opened, has a highlight made elsewhere since the article opened, and a note keeps both', async ({ page }) => {
  await page.goto('/');
  const { id } = await (await page.request.post('/e2e/library', { data: { title: 'On choosing', html: HTML } })).json();
  const h = await writeHeaders(page);
  const make = async (content: string) =>
    expect((await page.request.post(`/ui/api/reading/documents/${id}/highlights`, { headers: h, data: { content } })).status()).toBe(201);
  await make(FIRST);
  await page.goto(`/#/reader/${id}`);
  await expect.poll(() => page.evaluate(() => (CSS.highlights.get('reader') as Highlight | undefined)?.size ?? 0)).toBe(1);
  await make(SECOND); // in another tab, say: the article's list, kept from its open, doesn't have it
  await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
  const marks = page.locator('.end-view .hls li');
  await expect(marks).toHaveCount(2);
  const second = marks.filter({ hasText: SECOND });
  await second.locator('[aria-expanded]').click();
  await second.getByLabel('Note', { exact: true }).fill('noted on the highlights page');
  await second.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(second.getByRole('button', { name: 'Edit note: noted on the highlights page' })).toBeVisible();
  await expect(marks).toHaveCount(2);
});

test('a long note’s button is named by its first 80 characters', async ({ page }) => {
  const id = await noted(page);
  const long = `${'A thought that goes on '.repeat(20)}\nand on.`;
  const [hl] = (await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights;
  expect((await page.request.patch(`/ui/api/reading/highlights/${hl.id}`, { headers: await writeHeaders(page), data: { notes: long } })).status()).toBe(200);
  await page.goto(`/#/reader/${id}/highlights`);
  const note = page.locator('.end-view .hls').getByRole('button', { name: /^Edit note/ });
  const name = `Edit note: ${long.replace(/\s+/g, ' ').slice(0, 80).trimEnd()}…`;
  await expect(note).toHaveAccessibleName(name);
  await expect(page.locator('.end-view .hls .note')).toContainText('and on.'); // the note itself, whole, beside its pen
});

const COACH = '<p>The coach said: “Do the work early. Train while it’s easy so you’re ready when it’s hard.” Then she left.</p>';
const DEVICES = [['desktop', { width: 1440, height: 900 }], ['phone', { width: 360, height: 740 }]] as const;

for (const [device, viewport] of DEVICES) {
  test.describe(`a highlight's passage, ${device}`, () => {
    test.use({ viewport });

    test('a selection from mid-word, missing its quote’s opening, saves whole words and no stray quote, and shows so', async ({ page }) => {
      await page.goto('/');
      const { id } = await (await page.request.post('/e2e/library', { data: { title: 'The coach', html: COACH } })).json();
      await page.goto(`/#/reader/${id}`);
      await highlight(page, 'rain while it’s easy so you’re ready when it’s hard.”');
      const clean = 'Train while it’s easy so you’re ready when it’s hard.';
      await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe(clean); // what you see is what's saved
      await expect.poll(async () => (await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights
        .map((h: { content: string }) => h.content)).toEqual([clean]);
      await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
      await expect(page.locator('.end-view .hls blockquote')).toHaveText([clean]);
    });

    test('Edit passage: the start a word earlier, Save; the passage, its note and the list change, its id stays; Undo', async ({ page }) => {
      await page.goto('/');
      const { id } = await (await page.request.post('/e2e/library', { data: { title: 'The coach', html: COACH } })).json();
      const h = await writeHeaders(page);
      const [was, after] = ['Train while it’s easy so you’re ready when it’s hard.', 'early. Train while it’s easy so you’re ready when it’s hard.'];
      const made = await page.request.post(`/ui/api/reading/documents/${id}/highlights`, { headers: h, data: { content: was, notes: 'the coach’s rule' } });
      const hl = await made.json();
      await page.goto(`/#/reader/${id}/highlights`);
      const list = page.locator('.end-view .hls');
      const item = list.locator('li');
      await quote(item).click();
      await item.getByRole('button', { name: 'Edit passage' }).click();
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}$`)); // in the article

      // The highlight is the selection, its edges marked, and the bar's first ‹ has the focus.
      const bar = page.getByRole('group', { name: 'Edit the passage' });
      await expect(bar).toBeVisible();
      await expect(page.locator('.end-view')).toHaveCount(0);
      expect(await page.evaluate(() => getSelection()?.toString())).toBe(was);
      await expect(page.locator('article .edge-mark')).toHaveCount(2);
      await expect(bar.getByRole('button', { name: 'Start a word earlier' })).toBeFocused();

      // ‹ on the start, then › and ‹ again: one word each way. Cancel leaves it; Esc too.
      await bar.getByRole('button', { name: 'Start a word earlier' }).click();
      await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe(after);
      await bar.getByRole('button', { name: 'Start a word later' }).click();
      await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe(was);
      await bar.getByRole('button', { name: 'Start a word earlier' }).click();
      await bar.getByRole('button', { name: 'Cancel' }).click();
      await expect(bar).toHaveCount(0);
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}/highlights$`)); // back in the view, at that highlight
      await expect(list.locator('blockquote')).toHaveText([was]);
      await expect(quote(item)).toBeFocused();

      await quote(item).click();
      await item.getByRole('button', { name: 'Edit passage' }).click();
      await bar.getByRole('button', { name: 'Start a word earlier' }).click();
      await bar.getByRole('button', { name: 'Save', exact: true }).click();
      await expect(bar).toHaveCount(0);
      await expect(list.locator('blockquote')).toHaveText([after]);
      await expect(quote(item)).toBeFocused();
      await expect(item.getByRole('button', { name: 'Edit note: the coach’s rule' })).toBeVisible();
      expect(await page.evaluate(() => (CSS.highlights.get('reader') as Highlight | undefined)?.size)).toBe(1);
      const kept = (await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights;
      expect(kept.map((x: { id: string; content: string; notes: string }) => [x.id, x.content, x.notes])).toEqual([[hl.id, after, 'the coach’s rule']]);

      await page.getByRole('status').locator('.toast', { hasText: 'Passage changed' }).getByRole('button', { name: 'Undo' }).click();
      await expect(list.locator('blockquote')).toHaveText([was]);
      expect((await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights[0].id).toBe(hl.id);
    });

    test('Edit passage in the highlights view edits it in the article; one over another highlight isn’t saved', async ({ page }) => {
      const id = await noted(page);
      await page.goto(`/#/reader/${id}/highlights`);
      const second = page.locator('.end-view .hls li').filter({ hasText: SECOND });
      await quote(second).click();
      await second.getByRole('button', { name: 'Edit passage' }).click();
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}$`));
      const bar = page.getByRole('group', { name: 'Edit the passage' });
      await expect(bar).toBeVisible();
      expect(await page.evaluate(() => getSelection()?.toString())).toBe(SECOND);
      for (let i = 0; i < 7; i++) await bar.getByRole('button', { name: 'Start a word earlier' }).click(); // into the first
      await bar.getByRole('button', { name: 'Save', exact: true }).click();
      await expect(page.getByRole('status')).toContainText('runs into another highlight');
      await expect(bar).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(bar).toHaveCount(0);
      expect(Object.keys(await kept(page, id))).toEqual([FIRST, SECOND]);
    });
  });
}

test('editing a passage on a desktop: Shift and an arrow move its end, Shift with a click its nearer edge, each snapped', async ({ page }) => {
  await page.goto('/');
  const { id } = await (await page.request.post('/e2e/library', { data: { title: 'The coach', html: COACH } })).json();
  const was = 'Train while it’s easy so you’re ready when it’s hard.';
  expect((await page.request.post(`/ui/api/reading/documents/${id}/highlights`, { headers: await writeHeaders(page), data: { content: was } })).status()).toBe(201);
  await page.goto(`/#/reader/${id}/highlights`);
  const item = page.locator('.end-view .hls li');
  await quote(item).click();
  await item.getByRole('button', { name: 'Edit passage' }).click();
  const bar = page.getByRole('group', { name: 'Edit the passage' });
  await expect(bar.getByRole('button', { name: 'Start a word earlier' })).toBeFocused();
  for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowRight'); // the focus in the bar: the selection's end still moves
  const selected = () => page.evaluate(() => getSelection()?.toString());
  await expect.poll(selected).toBe(`${was}” T`);
  await expect.poll(selected).toBe(`${was}” Then`); // settled: the word whole
  // Shift with a click before the passage moves its start there, not its end.
  const at = (await ends(page, 'coach said')).from;
  await page.keyboard.down('Shift');
  await page.mouse.click(at.x + 1, at.y);
  await page.keyboard.up('Shift');
  await expect.poll(selected).toBe(`coach said: “Do the work early. ${was}” Then`);
  await bar.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(item.locator('blockquote')).toHaveText([`coach said: “Do the work early. ${was}” Then`]);
});

for (const [device, viewport] of DEVICES) {
  test.describe(`deleting an article, ${device}`, () => {
    test.use({ viewport });
    test('at the foot of the highlights view, Share makes a link, Next opens the next; Delete asks first, Keep leaves it, Delete removes it and opens the next', async ({ page }) => {
      await page.goto('/');
      const ids: string[] = [];
      for (const title of ['An older letter', 'A newer letter']) {
        const made = await page.request.post('/e2e/library', { data: { title, author: 'Ana Example', html: HTML } });
        expect(made.ok()).toBe(true);
        ids.push((await made.json()).id);
      }
      const [older, newer] = ids;
      const h = await writeHeaders(page);
      expect((await page.request.post(`/ui/api/reading/documents/${newer}/highlights`, { headers: h, data: { content: FIRST } })).status()).toBe(201);
      await page.goto('/#/reader');
      await page.locator('aside').getByRole('link', { name: /A newer letter/ }).click();
      const view = page.locator('.end-view');
      const row = view.getByRole('group', { name: 'This article' });
      const highlights = page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true });
      await highlights.click();
      await expect(row.getByRole('button')).toHaveText(['Archive', 'Delete', 'Share']); // no Later
      await expect(row.getByRole('link')).toHaveText(/^Next: An older letter/);

      // Next: the next article, at its top.
      await row.getByRole('link', { name: /^Next/ }).click();
      await expect(page).toHaveURL(new RegExp(`#/reader/${older}$`));
      await expect(view).toHaveCount(0);
      await expect(page.locator('article h1')).toHaveText('An older letter');
      expect(await page.locator('.pane .scroll').evaluate((el) => el.scrollTop)).toBe(0);
      await expect(page.locator('.pane .scroll')).toBeFocused(); // the focus, gone with the link, on the article
      await page.goto(`/#/reader/${newer}/highlights`);

      // Share, from the foot of the view: the header's link.
      await row.getByRole('button', { name: 'Share' }).click();
      await expect(page.getByRole('status')).toContainText(/Link (copied|made)/);
      const link = await row.getByLabel('Link to this article').inputValue();
      expect(link).toMatch(/\/s\/[A-Za-z0-9_-]{43}$/);
      expect((await page.request.get(link)).status()).toBe(200);

      // Delete asks first; Keep, or Esc, and nothing changed.
      const ask = row.getByRole('group', { name: 'Delete this article?' });
      await row.getByRole('button', { name: 'Delete' }).click();
      await expect(ask).toContainText('Delete this article? Its highlights and notes go too.');
      await expect(ask.getByRole('button', { name: 'Keep' })).toBeFocused();
      await ask.getByRole('button', { name: 'Keep' }).click();
      await expect(ask).toHaveCount(0);
      await expect(row.getByRole('button', { name: 'Delete' })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(ask.getByRole('button', { name: 'Keep' })).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(ask).toHaveCount(0);
      expect((await page.request.get(`/ui/api/reading/documents/${newer}`)).status()).toBe(200);

      // Deleted: the next article opens, a toast says which went, and so did its highlight and its link.
      await row.getByRole('button', { name: 'Delete' }).click();
      await ask.getByRole('button', { name: 'Delete' }).click();
      await expect(page).toHaveURL(new RegExp(`#/reader/${older}$`));
      await expect(page.getByRole('status')).toContainText('Deleted “A newer letter”');
      await expect(page.locator('article h1')).toHaveText('An older letter');
      expect((await page.request.get(`/ui/api/reading/documents/${newer}`)).status()).toBe(404);
      expect((await page.request.get(link)).status()).toBe(404);
      expect((await (await page.request.get('/ui/api/reading/highlights')).json()).highlights).toEqual([]);

      // The last one: the list, empty.
      await highlights.click();
      await expect(row.getByRole('link')).toHaveCount(0); // no Next
      await row.getByRole('button', { name: 'Delete' }).click();
      await ask.getByRole('button', { name: 'Delete' }).click();
      await expect(page).toHaveURL(/#\/reader$/);
      await expect(page.getByRole('status')).toContainText('Deleted “An older letter”');
      await expect(page.locator('aside .item')).toHaveCount(0);
    });
  });
}
