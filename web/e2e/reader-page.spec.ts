// part 2: the Reader's page as in the focused-reader mockup, on loam's own library (library.spec.ts's way in).
// The text in its column and size, desktop and phone, always the serif; the progress bar always there; the page's own
// labels in DM Sans served by loam; the chevron near the end of the text, bobbing, and still under reduced motion.
// part 5: the highlights view, desktop and phone: at the end of the text the article fades into it, at
// #/reader/<id>/highlights, a highlight made just before in it; up at its top (a wheel, a finger's pull) back to the
// article 150 px above its end; opened at its address with the article beneath; by the Highlights button, End and
// Space at the end, the focus to its title and back; a short article still reaches it; "Nothing highlighted yet.";
// no fade with reduced motion. Between 761 and 960 px the article has the pane to itself, and the passage-editing bar
// fits it. With SHOTS=<folder>, the page is also saved as screenshots at 1440, 1024, 780 and 360 px, light and dark:
// its top, a highlight in the text, its end, the fade into the highlights view halfway, the view, a drawer open, its
// foot, Delete asking, a passage being edited, the fade back halfway, the article again, and an empty view.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const PASSAGE = 'The information in a sentence is not separable from its form.';
const HTML = [
  '<p>There is a quality of mind that slow reading asks for: not passivity, but a kind of active waiting. You hold the sentence open as you move through it, resisting the pull to fold it into a summary before its rhythm has finished. That is harder than it sounds.</p>',
  `<p>What goes missing when we only extract is the texture of the thinking. Every serious piece of prose has a pace at which it means most, a tempo built into its sentences. ${PASSAGE} Shape is sense, and when we rush we read a different, thinner thing.</p>`,
  '<h2>Attention is a physical act</h2>',
  '<p>Your eyes move differently; your posture changes. Something in the body knows that it is doing real work, and the tiredness after an hour with a difficult book is not the flat fatigue of scrolling but the ache of used muscles.</p>',
  '<blockquote>The mind has been somewhere. It has lifted something.</blockquote>',
  '<p>The more fully you give your attention to a text, the more the text gives back. Details that look minor on a first pass turn out to be load-bearing on the second: a word used slightly off, a metaphor stretched one register too far, a gap the prose hurries past.</p>',
  '<p>What resists this is not laziness, exactly. It is the noise of everything else that wants our eyes. To read slowly is a small act of refusal, an insistence that one thing may have you fully, for an hour, without competition.</p>',
  '<p>None of this means slowness for its own sake. Some books reward skimming. The question is whether you can tell the difference, and that is a skill you learn by doing it, badly at first and then less badly.</p>',
  '<p>One day you find yourself forty pages in and unwilling to stop, not because the plot compels you, but because you have become curious about the mind behind the sentences. That is the thing worth protecting.</p>',
  '<p>So keep a book open on the table, and a pencil beside it:</p>',
  '<ul><li><p>Mark what stops you.</p></li><li><p>Come back to it a week later.</p></li><li><p>See whether it still does.</p></li></ul>',
  '<p>That is all the method there is.</p>',
].join('');

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** The article in loam's own library, with one highlight, open in the Reader. */
async function open(page: Page): Promise<string> {
  await page.goto('/');
  const made = await page.request.post('/e2e/library', { data: { title: 'The patient work of attention', author: 'Ana Example', html: HTML } });
  expect(made.ok()).toBe(true);
  const { id } = await made.json();
  const h = await writeHeaders(page);
  expect((await page.request.post(`/ui/api/reading/documents/${id}/highlights`, { headers: h, data: { content: PASSAGE } })).status()).toBe(201);
  await page.goto(`/#/reader/${id}`);
  await expect(page.locator('article .body')).toContainText('worth protecting');
  return id;
}

const style = (l: Locator, ...props: string[]) => l.evaluate((el, ps) => ps.map((p) => getComputedStyle(el).getPropertyValue(p)), props);
const opacity = async (l: Locator) => Number((await style(l, 'opacity'))[0]);
/** Scroll the page so the end of the text is `by` px below the bottom of the screen (negative: above it). */
const toEnd = (page: Page, by: number) => page.locator('.pane .scroll').evaluate((el, d) => {
  const body = el.querySelector('.body')!;
  el.scrollTop += body.getBoundingClientRect().bottom - el.getBoundingClientRect().bottom - d;
}, by);

test('the text: 21 px, lines of 1.8, a 700 px column, justified, in the serif; 19 px on a phone', async ({ page }) => {
  await open(page);
  const article = page.locator('.pane article');
  expect(await style(article, 'font-size', 'line-height', 'max-width')).toEqual(['21px', '37.8px', '700px']);
  expect((await style(article, 'font-family'))[0]).toMatch(/^"EB Garamond"/);
  expect((await style(article.locator('.body p').first(), 'text-align', 'margin-bottom'))).toEqual(['justify', '31.5px']); // the mockup's 1.5em
  expect((await style(article, 'padding-top'))[0]).toBe('100px'); // the title clear of the 100 px fade
  // The page's own labels are DM Sans, the reading list keeps the system's.
  expect((await style(article.locator('.meta'), 'font-family'))[0]).toMatch(/^"DM Sans"/);
  expect((await style(page.locator('aside h1'), 'font-family'))[0]).not.toMatch(/DM Sans/);

  await page.setViewportSize({ width: 360, height: 740 });
  expect((await style(article, 'font-size'))[0]).toBe('19px');
});

test('the progress bar is always there and the article always the serif, whatever the mockup\'s controls once stored; DM Sans from loam itself', async ({ page, baseURL }) => {
  const fonts: string[] = [];
  page.on('request', (r) => r.resourceType() === 'font' && fonts.push(r.url()));
  // What the removed Sans and Bar off left in a browser that tried them: no longer read.
  await page.addInitScript(() => localStorage.setItem('loam.reader.page', JSON.stringify({ sans: true, bar: false })));
  await open(page);
  await expect(page.locator('.pane .bar')).toHaveCount(1);
  await expect(page.getByRole('group', { name: 'Reading' })).toHaveCount(0);
  expect((await style(page.locator('.pane article'), 'font-family', 'max-width'))).toEqual([expect.stringMatching(/^"EB Garamond"/), '700px']);
  expect(await page.evaluate(async () => (await document.fonts.ready, document.fonts.check('16px "DM Sans"')))).toBe(true);
  expect(fonts.some((u) => /dm-sans-latin-400-normal/.test(u))).toBe(true);
  expect(fonts.every((u) => u.startsWith(baseURL!))).toBe(true);
});

test('the chevron below the text shows within 280 px of its end, and bobs', async ({ page }) => {
  await open(page);
  const onward = page.locator('.pane .onward');
  await expect(onward).toHaveAccessibleName('Highlights');
  await expect(onward).not.toHaveClass(/near/); // the end is far below
  await toEnd(page, 400);
  await expect(onward).not.toHaveClass(/near/);
  await toEnd(page, 200);
  await expect(onward).toHaveClass(/near/);
  await expect.poll(() => opacity(onward)).toBe(1);
  expect((await style(onward.locator('svg'), 'animation-name'))[0]).toMatch(/bob/);
  // It sits below the text, centred in its column.
  const [text, chevron] = await Promise.all([page.locator('.pane .body').boundingBox(), onward.locator('svg').boundingBox()]);
  expect(chevron!.y).toBeGreaterThan(text!.y + text!.height);
  expect(Math.abs(chevron!.x + chevron!.width / 2 - (text!.x + text!.width / 2))).toBeLessThan(2);
});

test('with reduced motion the chevron is still and shows at once', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await open(page);
  const onward = page.locator('.pane .onward');
  await toEnd(page, 0);
  await expect(onward).toHaveClass(/near/);
  expect(await opacity(onward)).toBe(1); // no fade in
  expect((await style(onward.locator('svg'), 'animation-name'))[0]).toBe('none');
});

test('an item set in a paragraph keeps the item’s gap, not a block’s', async ({ page }) => {
  await open(page);
  const items = page.locator('.pane .body li');
  expect(await style(items.first().locator('p'), 'margin-bottom')).toEqual(['0px']);
  const [a, b] = [await items.nth(0).boundingBox(), await items.nth(1).boundingBox()];
  expect(b!.y - (a!.y + a!.height)).toBeCloseTo(0.4 * 21, 0);
});

/** Select `text` in the article and end the selection as a keyboard does (library.spec.ts's `highlight`). */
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

const scrolled = (page: Page) => page.locator('.pane .scroll').evaluate((el) => ({ top: el.scrollTop, max: el.scrollHeight - el.clientHeight }));
/** Running animations longer than nothing, on the view. */
const fading = (l: Locator) => l.evaluate((el) => el.getAnimations().map((a) => Number(a.effect?.getTiming().duration)).filter((d) => d > 0));

for (const [device, viewport] of [['desktop', { width: 1440, height: 900 }], ['phone', { width: 360, height: 740 }]] as const) {
  test.describe(`the highlights view, ${device}`, () => {
    test.use({ viewport, hasTouch: device === 'phone' });

    test('at the end of the text the article fades into its highlights, one just made too; up at their top, back near its end', async ({ page }) => {
      const id = await open(page);
      const [scroll, view] = [page.locator('.pane .scroll'), page.locator('.end-view')];
      await highlight(page, 'Shape is sense');
      await expect.poll(() => page.evaluate(() => (CSS.highlights.get('reader') as Highlight | undefined)?.size)).toBe(2);
      const entries = await page.evaluate(() => history.length);
      await scroll.evaluate((el) => (el.scrollTop = el.scrollHeight - el.clientHeight - 40)); // 40 px from the end: not yet
      await page.waitForTimeout(200);
      await expect(view).toHaveCount(0);

      await scroll.evaluate((el) => (el.scrollTop = el.scrollHeight));
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}/highlights$`));
      expect(await fading(view)).toEqual([700]); // fading in, 0.7 s
      expect(await style(scroll, 'transition-duration')).toEqual(['0.7s']); // and the article out
      await expect(scroll).toHaveCSS('opacity', '0');
      await expect(view).toHaveCSS('opacity', '1');
      await expect(scroll).toHaveAttribute('inert', '');
      await expect(view.locator('.label')).toHaveText('Highlights');
      await expect(view.getByRole('heading', { name: 'The patient work of attention', level: 2 })).toBeFocused();
      await expect(view.locator('.hls blockquote')).toHaveText([PASSAGE, 'Shape is sense']);
      expect(await style(view, 'overscroll-behavior-y')).toEqual(['contain']);
      expect(await page.evaluate(() => history.length)).toBe(entries); // the address replaced, not another entry

      // Too short to scroll, the view can't contain a pull: the page's own overscroll is off while it's there, so a
      // phone's pull-to-refresh never reloads it.
      const overscroll = () => page.evaluate(() => getComputedStyle(document.documentElement).overscrollBehaviorY);
      expect(await overscroll()).toBe('none');
      // A wheel up in a note being written leaves nothing.
      if (device === 'desktop') {
        await view.locator('.hls [aria-expanded]').first().click();
        const note = view.getByLabel('Note', { exact: true });
        await expect(note).toBeFocused();
        await note.hover();
        await page.mouse.wheel(0, -100);
        await page.waitForTimeout(200);
        await expect(page).toHaveURL(/\/highlights$/);
        await note.press('Escape');
      }

      // Down in it, nothing; up at its top, the article again, 150 px above its end.
      const box = (await view.boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      if (device === 'desktop') {
        await page.mouse.wheel(0, 100);
        await page.waitForTimeout(200);
        await expect(page).toHaveURL(/\/highlights$/);
        // Its own scroll cancelled, the wheel can't also scroll the article, which Chrome did now and then.
        type Spent = Window & { spent?: boolean };
        await page.evaluate(() => addEventListener('wheel', (e) => ((window as Spent).spent = e.defaultPrevented), { once: true }));
        await page.mouse.wheel(0, -100);
        await expect.poll(() => page.evaluate(() => (window as Spent).spent)).toBe(true);
      } else { // a finger's pull down at its top, more than 40 px
        const cdp = await page.context().newCDPSession(page);
        const [x, y] = [box.x + box.width / 2, box.y + 200];
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
        for (const dy of [10, 20, 30]) await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y + dy }] });
        await expect(page).toHaveURL(/\/highlights$/); // 30 px: not yet
        for (const dy of [45, 60]) await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y + dy }] });
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
        await cdp.detach();
      }
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}$`));
      await expect(view).toHaveCount(0);
      await expect(scroll).toHaveCSS('opacity', '1');
      const at = await scrolled(page);
      expect(at.max - at.top).toBeCloseTo(150, 0);
      expect(await page.evaluate(() => history.length)).toBe(entries);
      expect(await overscroll()).toBe('auto'); // the page's own again
    });

    test('reached from the Inbox and reloaded, the list stays on the Inbox and Next is there', async ({ page }) => {
      test.skip(device === 'phone', 'the list is behind the article on a phone');
      await page.goto('/');
      await page.request.post('/e2e/library', { data: { title: 'Notes on keeping a commonplace book', html: '<p>Next.</p>' } });
      const id = await open(page);
      await page.locator('.pane .scroll').evaluate((el) => (el.scrollTop = el.scrollHeight));
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}/highlights$`));
      await page.reload();
      const view = page.locator('.end-view');
      await expect(view.getByRole('heading', { level: 2 })).toBeFocused();
      await expect(page.locator('aside').getByRole('button', { name: /^Unread/ })).toHaveAttribute('aria-pressed', 'true');
      await expect(view.getByRole('link', { name: /^Next: Notes on keeping a commonplace book/ })).toBeVisible();
    });

    test('opened at its address, with the article beneath; Back to the article lands near its end, on the Highlights button', async ({ page }) => {
      const id = await open(page);
      await page.goto(`/#/reader/${id}/highlights`);
      await page.reload();
      const view = page.locator('.end-view');
      await expect(view.getByRole('heading', { name: 'The patient work of attention', level: 2 })).toBeFocused();
      await expect(view.locator('.hls blockquote')).toHaveText([PASSAGE]);
      await expect(page.locator('.pane .scroll article .body')).toContainText('worth protecting'); // the article, beneath
      await view.getByRole('button', { name: 'Back to the article' }).click();
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}$`));
      await expect(view).toHaveCount(0);
      const at = await scrolled(page);
      expect(at.max - at.top).toBeCloseTo(150, 0);
      await expect(page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true })).toBeFocused();
    });

    test('the Highlights button, End, and Space at the end open it; the focus goes to its title, and back where it was', async ({ page }) => {
      const id = await open(page);
      const view = page.locator('.end-view');
      const heading = view.getByRole('heading', { level: 2 });
      const button = page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true });
      // Space far from the end is the page's own.
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await page.keyboard.press(' ');
      await page.waitForTimeout(200);
      await expect(view).toHaveCount(0);
      // End: the view; back by the keyboard, to the Highlights button, where the article is left.
      await page.keyboard.press('End');
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}/highlights$`));
      await expect(heading).toBeFocused();
      await page.keyboard.press('Shift+Tab');
      await expect(view.getByRole('button', { name: 'Back to the article' })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(button).toBeFocused();
      // The button, by the keyboard, and the focus back on it.
      await page.keyboard.press('Enter');
      await expect(heading).toBeFocused();
      await view.getByRole('button', { name: 'Back to the article' }).click();
      await expect(button).toBeFocused();
      // Space at the end of the text, the chevron showing.
      await toEnd(page, 200);
      await expect(button).toHaveClass(/near/);
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await page.keyboard.press(' ');
      await expect(heading).toBeFocused();
    });

    test('a short article still reaches its end, and its view says "Nothing highlighted yet."', async ({ page }) => {
      await page.goto('/');
      const made = await page.request.post('/e2e/library', { data: { title: 'A short note', html: '<p>Only a line.</p>' } });
      const { id } = await made.json();
      await page.goto(`/#/reader/${id}`);
      await expect(page.locator('article .body')).toContainText('Only a line.');
      expect((await scrolled(page)).max).toBeGreaterThanOrEqual(300); // a screen and 300 px
      await page.locator('.pane .scroll').evaluate((el) => (el.scrollTop = el.scrollHeight));
      await expect(page).toHaveURL(new RegExp(`#/reader/${id}/highlights$`));
      const empty = page.locator('.end-view').getByText('Nothing highlighted yet.');
      await expect(empty).toBeVisible();
      expect(await style(empty, 'font-style', 'color')).toEqual(['italic', await page.evaluate(() => {
        const probe = document.createElement('span');
        probe.style.color = 'var(--paper-muted)';
        document.querySelector('.end-view')!.append(probe);
        return getComputedStyle(probe).color;
      })]);
    });

    test('with reduced motion nothing fades: the views switch at once', async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await open(page);
      const [scroll, view] = [page.locator('.pane .scroll'), page.locator('.end-view')];
      // End opens it where the page is. Not the Highlights button: Playwright's click centres it first, which takes a
      // long article to its end, and the end opens the view by itself, over the button, racing the click.
      await page.keyboard.press('End');
      await expect(view).toHaveCount(1);
      expect(await fading(view)).toEqual([]);
      expect(await style(scroll, 'opacity', 'transition-duration')).toEqual(['0', '0s']);
      await view.getByRole('button', { name: 'Back to the article' }).click();
      await expect(view).toHaveCount(0, { timeout: 100 });
      expect(await style(scroll, 'opacity')).toEqual(['1']);
    });
  });
}

// docs/UI.md rule 9: below 860 px the list folds into its strip, and the article keeps the rest.
test('at 780 px the list is a strip beside the article, and the passage-editing bar fits it', async ({ page }) => {
  await page.setViewportSize({ width: 780, height: 800 });
  const id = await open(page);
  const strip = page.getByRole('button', { name: /^Reader: show the list/ });
  await expect(strip).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeHidden();
  const pane = (await page.locator('.pane').boundingBox())!;
  expect(pane.width).toBeGreaterThanOrEqual(420);
  await strip.click();
  await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();
  await page.goto(`/#/reader/${id}/highlights`);
  await page.locator('.end-view .hls [aria-expanded]').click();
  await page.getByRole('button', { name: 'Edit passage' }).click();
  const bar = (await page.getByRole('group', { name: 'Edit the passage' }).boundingBox())!;
  expect(bar.x).toBeGreaterThanOrEqual(pane.x);
  expect(bar.x + bar.width).toBeLessThanOrEqual(pane.x + pane.width);
  await page.setViewportSize({ width: 1024, height: 800 }); // and beside the list again: the frame is 776 px or more (ListPane's FOLD_PX)
  await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Reader: show the list/ })).toBeHidden();
});

test('screenshots for review, with SHOTS=<folder>', async ({ page }) => {
  const dir = process.env.SHOTS;
  test.skip(!dir, 'SHOTS is not set');
  test.setTimeout(300_000);
  const scroll = page.locator('.pane .scroll');
  const view = page.locator('.end-view');
  for (const [width, height] of [[1440, 900], [1024, 768], [780, 800], [360, 740]]) {
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.setViewportSize({ width, height });
      await page.emulateMedia({ colorScheme });
      await page.request.post('/e2e/library', { data: { title: 'Notes on keeping a commonplace book', html: '<p>Next.</p>' } }); // the next one
      const id = await open(page);
      const at = `${dir}/${width}-${colorScheme}`;
      await scroll.evaluate((el) => (el.scrollTop = 0));
      await page.screenshot({ path: `${at}-top.png` });
      // The highlight, a third of the way down.
      await scroll.evaluate((el, p) => {
        const r = [...el.querySelectorAll('.body p')].find((x) => x.textContent!.includes(p))!.getBoundingClientRect();
        el.scrollTop += r.top - el.getBoundingClientRect().top - el.clientHeight / 3;
      }, PASSAGE);
      await page.screenshot({ path: `${at}-highlight.png` });
      await toEnd(page, -120);
      await expect(page.locator('.pane .onward')).toHaveClass(/near/);
      await page.waitForTimeout(700);
      await page.screenshot({ path: `${at}-end.png` });
      // The end of the text: the fade into the highlights view, halfway, and the view.
      await scroll.evaluate((el) => (el.scrollTop = el.scrollHeight));
      await page.waitForTimeout(350);
      await page.screenshot({ path: `${at}-fade-in.png` });
      await page.waitForTimeout(600);
      await page.screenshot({ path: `${at}-view.png` });
      await view.locator('.hls .passage').first().hover();
      await page.waitForTimeout(300);
      await page.screenshot({ path: `${at}-view-hover.png` });
      await view.locator('.hls .quote').first().click();
      await page.waitForTimeout(400);
      await page.screenshot({ path: `${at}-drawer.png` });
      await view.evaluate((el) => (el.scrollTop = el.scrollHeight));
      await page.screenshot({ path: `${at}-foot.png` });
      await view.getByRole('group', { name: 'This article' }).getByRole('button', { name: 'Delete', exact: true }).click();
      await page.screenshot({ path: `${at}-asking.png` });
      await view.getByRole('button', { name: 'Keep', exact: true }).click();
      // Editing the passage from its drawer: in the article, its bar alone at the page's foot.
      await view.getByRole('button', { name: 'Edit passage' }).click();
      await expect(page.getByRole('group', { name: 'Edit the passage' })).toBeVisible();
      await page.waitForTimeout(900);
      await page.screenshot({ path: `${at}-editing.png` });
      await page.keyboard.press('Escape');
      await expect(view).toBeVisible();
      await page.waitForTimeout(800);
      // Back up to the article, halfway.
      await view.evaluate((el) => (el.scrollTop = 0));
      await view.dispatchEvent('wheel', { deltaY: -100 });
      await page.waitForTimeout(350);
      await page.screenshot({ path: `${at}-fade-out.png` });
      await page.waitForTimeout(600);
      await page.screenshot({ path: `${at}-back.png` });
      // An article with nothing highlighted, its view opened at its address.
      expect((await page.request.delete(`/ui/api/reading/highlights/${(await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights[0].id}`,
        { headers: await writeHeaders(page) })).ok()).toBe(true);
      await page.goto(`/#/reader/${id}/highlights`);
      await page.reload();
      await expect(view.getByText('Nothing highlighted yet.')).toBeVisible();
      await page.waitForTimeout(800);
      await page.screenshot({ path: `${at}-empty.png` });
      await page.request.delete('/e2e/library');
    }
  }
});
