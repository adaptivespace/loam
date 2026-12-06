// The Reader on a library as an instance that detached its Reader library holds it (Reader's ids and fields,
// seeded by the server's /e2e/reader). Read an article (whose script, styles and remote image never reach the page: the
// CSP guard would fail the spec), highlight a passage, a duplicate does nothing, note, delete, make a task, archive.
// Every write is checked in loam, where it's kept and goes nowhere. Read on open, a highlight from the
// Highlights page's Documents list, Archive in the highlights view. A task's link opens the article at
// its highlight. Swipe an item left to archive it, by trackpad and by finger, with Undo. A selection is
// highlighted when it ends, by mouse, keyboard or finger, across paragraphs too, with Undo. A note and a
// highlight's other actions are in a drawer beneath it; a read-only library opens none (library.spec.ts has the drawer
// itself). The highlights are in the article's highlights view, at the end of its text (reader-page.spec.ts has
// the view itself): here it's opened by its button. Editing a passage and deleting an article: library.spec.ts.
// Archive and Delete at the article's top, after Share, the foot's own: Archive with Undo, Delete asking once, in one
// place, Unarchive in Archive; from Highlights and a favorite, going where the foot goes; none in a read-only library;
// a line of their own on a phone.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { ends, openPage, removeGoals, savedGoals, writeHeaders } from './helpers';

// Spread over the workers, not one file's worth on one of them. Each stands alone: beforeEach seeds the library,
// afterEach takes it away again.
test.describe.configure({ mode: 'parallel' });

const SLOW = '01ke2eslow00000000000000a1';
const WEEK = '01ke2eweek00000000000000a2';
const LATE = '01ke2elate00000000000000a3';
const HL_SLOW = '01ke2ehigh00000000000000h1';
const HL_LATE = '01ke2ehigh00000000000000h2';

// The first article carries what the sanitisers must strip: a script, a style attribute, an event handler, an iframe
// and two tracking pixels. Any of them reaching the page would break the CSP and fail the spec (fixtures.ts, cspGuard).
// Its photo stays, served as loam's copy. Its address is private (10.0.0.1), so loam refuses it at once, with no
// lookup or network, and the page hides the image.
const ARTICLE = '<h1>On slow reading</h1>'
  + '<p style="color:red" onclick="alert(1)">The first rule is to choose. You cannot read everything slowly, and you should not try.</p>'
  + '<img src="https://track.example/o.gif" width="1" height="1"><img src="https://a4d65a79.open.convertkit-mail4.com/o">'
  + '<figure><img src="https://10.0.0.1/photo.png" alt="A shelf of books" width="600" height="400" style="width:600px"><figcaption>Books</figcaption></figure>'
  + '<iframe src="https://example.org/embed"></iframe><script>alert(1)</script>'
  + '<p>Most of what arrives deserves a glance and a <em>decision</em>: keep it, or “let it go”.</p>'
  + '<p>A third paragraph closes the piece, with <a href="https://example.org/more">a link</a> to read on.</p>';
// A long one: forty paragraphs, the passage you highlighted deep in them, well below the first screen, and
// above it an image loam can't get (a private address), which hides when it fails and moves the passage up.
const KEPT = 'Here, deep in the piece, is the passage worth keeping.';
// A letter whose lines break at a <br> and in a table: a passage across both is one highlight.
const WEEKLY = '<p>Hello from the weekly letter.<br>A line after a break.</p><table><tr><td>A cell</td><td>Its neighbour.</td></tr></table>'
  + '<p>Second thought here.</p>';
const LONG = Array.from({ length: 40 }, (_, i) => i === 31 ? `<p>${KEPT}</p>`
  : i === 20 ? '<figure><img src="https://10.0.0.1/late.png" alt="A long shelf" width="600" height="900"></figure>'
  : `<p>Paragraph ${i + 1} goes on about reading slowly, one page and one thought at a time, until the light fades and the tea is cold.</p>`).join('');
const daysAgo = (days: number) => new Date(Date.now() - 86_400_000 * days).toISOString();
const doc = (id: string, title: string, days: number, html: string, opened = false) => ({
  id, title, html, location: 'new', category: 'article', author: 'Ana Example', site_name: 'example.org', summary: `About ${title.toLowerCase()}`,
  word_count: 700, reading_progress: opened ? 0.5 : 0, first_opened_at: opened ? daysAgo(days) : null, saved_at: daysAgo(days),
  updated_at: daysAgo(days), source_url: `https://example.org/${id}`,
});
const LIBRARY = {
  documents: [doc(SLOW, 'On slow reading', 2, ARTICLE), doc(WEEK, 'A weekly letter', 3, WEEKLY, true), doc(LATE, 'Saved for later', 4, LONG)],
  highlights: [{ id: HL_SLOW, document_id: SLOW, content: 'The first rule is to choose.', notes: 'made in Reader', created_at: daysAgo(1) },
    { id: HL_LATE, document_id: LATE, content: KEPT, notes: '', created_at: daysAgo(1) }],
};

/** A document's highlights as loam keeps them. */
type Hl = { id: string; content: string; notes: string; created_at: string };
const docOf = async (page: Page, id: string) => (await page.request.get(`/ui/api/reading/documents/${id}`)).json();
const kept = async (page: Page, id = SLOW) => (await docOf(page, id)).highlights as Hl[];
const landed = async (page: Page, content: string) => (await kept(page)).filter((h) => h.content === content);
/** Each highlight the page makes is one POST: counted from where the test starts it. */
function saves(page: Page) {
  const made: string[] = [];
  page.on('request', (r) => { if (r.method() === 'POST' && /\/ui\/api\/reading\/documents\/[^/]+\/highlights$/.test(new URL(r.url()).pathname)) made.push(r.url()); });
  return made;
}
/** The library made read-only, as a permission change in its integration does. */
async function readOnly(page: Page) {
  const { library } = await (await page.request.get('/ui/api/reading/documents')).json();
  const res = await page.request.patch(`/ui/api/integrations/${library.integration_id}`, { headers: await writeHeaders(page), data: { permission: 'read' } });
  expect(res.status()).toBe(200);
}

/** Select from `text` to the end of `endText` (else of `text`) in the article, by script: a new selection, the last one
 *  let go of first; or, `adjusting`, the one there changed, as a phone's handles do. On its own, without your input,
 *  it isn't highlighted: `byKeys` or a finger's tap ends it as you would. */
async function select(page: Page, text: string, endText?: string, adjusting = false) {
  await page.locator('article .body').evaluate(async (body, [from, to, adjust]) => {
    const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    const nodes: Text[] = [];
    for (let n = w.nextNode(); n; n = w.nextNode()) nodes.push(n as Text);
    const start = nodes.find((n) => n.data.includes(from as string))!;
    const end = to ? nodes.find((n) => n.data.includes(to as string))! : start;
    const sel = getSelection()!;
    if (!adjust && sel.rangeCount) {
      const collapsed = new Promise((ok) => document.addEventListener('selectionchange', ok, { once: true }));
      sel.removeAllRanges();
      await Promise.race([collapsed, new Promise((ok) => setTimeout(ok, 200))]);
    }
    sel.setBaseAndExtent(start, start.data.indexOf(from as string), end, to ? end.data.indexOf(to as string) + (to as string).length
      : start.data.indexOf(from as string) + (from as string).length);
  }, [text, endText ?? '', adjusting] as const);
}

const painted = (page: Page) => page.evaluate(() => (CSS.highlights.get('reader') as Highlight | undefined)?.size ?? 0);

/** End the selection as a keyboard does: Shift+→ and Shift+← (the same selection again). It settles in 500 ms. The
 *  keys move the selection only while no control (the list's link just clicked) has the focus. */
async function byKeys(page: Page) {
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Shift+ArrowLeft');
}

/** The passages painted in the article, in its order, each on one line: what the page shows highlighted. A passage
 *  across blocks reads without their break: the highlights view has it as saved. */
const marks = (page: Page) => page.evaluate(() => ([...((CSS.highlights.get('reader') as Highlight | undefined) ?? [])] as Range[])
  .sort((a, b) => a.compareBoundaryPoints(Range.START_TO_START, b)).map((r) => r.toString().replace(/\s+/g, ' ')));

/** Select a passage, end it with the keys and let it settle: it's highlighted, no button. */
async function highlight(page: Page, text: string, endText?: string) {
  await select(page, text, endText);
  await byKeys(page);
  await expect.poll(async () => (await marks(page)).some((m) => m.startsWith(text))).toBe(true);
}

/** The article's highlights view, and the way to it and back: the Highlights button below the text. */
const view = (page: Page) => page.locator('.end-view');
async function toView(page: Page) {
  await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click();
  await expect(view(page).getByRole('heading', { level: 2 })).toBeFocused();
}
async function toArticle(page: Page) {
  await view(page).getByRole('button', { name: 'Back to the article' }).click();
  await expect(view(page)).toHaveCount(0);
}

/** Whether `passage` is on screen in the article's pane, scrolled to. */
const inView = (page: Page, passage: string) => page.locator('.pane .scroll').evaluate((pane, wanted) => {
  const body = pane.querySelector('.body');
  if (!body) return false; // the article still loading
  const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (!n.textContent!.includes(wanted)) continue;
    const r = document.createRange();
    r.selectNodeContents(n);
    const at = r.getBoundingClientRect();
    const box = pane.getBoundingClientRect();
    return at.top >= box.top && at.bottom <= box.bottom && pane.scrollTop > 0;
  }
  return false;
}, passage);
/** Watches for `passage` flashing on screen in the article's pane, scrolled to, all in one frame; the
 *  answer awaits what it saw. Started before the step that shows it and looked at every frame: the flash is on for
 *  1.6 s only, and a poll that began after a slow step could miss all of it. Its failure is kept for the answer,
 *  so none is left to reject when the page closes. */
function flashesInView(page: Page, passage: string): () => Promise<void> {
  const seen = page.waitForFunction((wanted) => {
    const pane = document.querySelector('.pane .scroll');
    const flash = CSS.highlights.get('reader-flash') as Highlight | undefined;
    if (!pane || !flash || pane.scrollTop <= 0) return false;
    const box = pane.getBoundingClientRect();
    return [...flash].some((r) => {
      const at = (r as Range).getBoundingClientRect();
      return (r as Range).toString() === wanted && at.top >= box.top && at.bottom <= box.bottom;
    });
  }, passage, { polling: 'raf', timeout: 10_000 }).then(() => null, (err: Error) => err);
  return async () => {
    const err = await seen;
    if (err) throw new Error(`“${passage}” never flashed on screen in the article's pane: ${err.message}`);
  };
}

/** Where `passage` is in the first frame it flashes in: 'in view' when it's on screen in the article's pane, the pane
 *  where the glide to it arrives: scrolled (`scrolled`), or at an end, for a passage in the first or last screen,
 *  which can't be a third of the way down (`top`, `end`); else how far down the pane it is. Watched at every frame,
 *  started before the step that shows it. */
function flashStarts(page: Page, passage: string, pane: 'scrolled' | 'top' | 'end' = 'scrolled'): Promise<string> {
  return page.waitForFunction(([wanted, want]) => {
    const p = document.querySelector('.pane .scroll');
    const flash = CSS.highlights.get('reader-flash') as Highlight | undefined;
    const r = p && flash && ([...flash] as Range[]).find((x) => x.toString() === wanted);
    if (!r) return false;
    const [box, at] = [p.getBoundingClientRect(), r.getBoundingClientRect()];
    const placed = want === 'scrolled' ? p.scrollTop > 0 : want === 'top' ? p.scrollTop < 1 : p.scrollHeight - p.clientHeight - p.scrollTop < 1;
    return at.top >= box.top && at.bottom <= box.bottom && placed ? 'in view'
      : `at ${Math.round(at.top - box.top)} px in a ${Math.round(box.height)} px pane scrolled ${Math.round(p.scrollTop)} of ${p.scrollHeight - p.clientHeight} px`;
  }, [passage, pane] as const, { polling: 'raf', timeout: 10_000 }).then((h) => h.jsonValue() as Promise<string>, (err: Error) => `never flashed: ${err.message}`);
}

/** A two-finger swipe on a trackpad over `item`: `steps` wheel events adding up to `dx`, `dy` (fingers left: deltaX > 0),
 *  `init` on each (a mouse's Shift, say), sent at once so nothing splits the gesture. Answers how the item was drawn
 *  while held, and once the gesture is over. No race with its 150 ms timer: timers run in deadline order, so the first
 *  look (0 ms) comes before it and the second (200 ms) after it. */
async function wheel(item: Locator, dx: number, dy = 0, init: { shiftKey?: boolean; deltaMode?: number } = {}, steps = 6) {
  return item.evaluate(async (el, { dx, dy, init, steps }) => {
    const drawn = () => ({ offset: parseFloat((el as HTMLElement).style.translate) || 0, held: el.classList.contains('held'),
      reveal: el.parentElement?.querySelector('.reveal')?.textContent ?? '' });
    const events = Array.from({ length: steps }, () => new WheelEvent('wheel', { deltaX: dx / steps, deltaY: dy / steps, bubbles: true, cancelable: true, ...init }));
    events.forEach((e) => el.dispatchEvent(e));
    const prevented = events.at(-1)!.defaultPrevented;
    await new Promise((ok) => setTimeout(ok, 0));
    const held = drawn();
    await new Promise((ok) => setTimeout(ok, 200));
    return { prevented, held, after: drawn() };
  }, { dx, dy, init, steps });
}

/** A finger on `item`, from near its right edge, moved by `dx`, `dy` and lifted: real touch input (CDP), so the item's
 *  touch-action applies and a pan the browser takes is its scroll (Playwright has no swipe gesture). */
async function finger(page: Page, item: Locator, dx: number, dy = 0) {
  const box = (await item.boundingBox())!;
  const [x, y] = [box.x + box.width * 0.9, box.y + box.height / 2];
  const cdp = await page.context().newCDPSession(page);
  const at = (f: number) => [{ x: x + dx * f, y: y + dy * f }];
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(0) });
  for (let f = 1; f <= 8; f++) await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: at(f / 8) });
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await cdp.detach();
}

const widthOf = (item: Locator) => item.evaluate((el) => (el as HTMLElement).offsetWidth);
const placeOf = async (page: Page, id: string) => (await docOf(page, id)).location;

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  expect((await page.request.post('/e2e/reader', { data: LIBRARY })).ok()).toBe(true);
});

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
  await removeGoals(page, (t) => t.startsWith('Think about:'));
});

test('read, highlight, note, delete, a task, archive', async ({ page }) => {
  await openPage(page, 'Read', 'Reader');
  await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: /Unread\s*3/ })).toHaveAttribute('aria-pressed', 'true');
  await page.locator('aside').getByRole('link', { name: /On slow reading/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${SLOW}$`));
  const article = page.locator('article');
  await expect(article.getByRole('heading', { name: 'On slow reading', level: 1 })).toBeVisible();
  await expect(page.locator('.pane .bar')).toHaveCSS('width', '0px'); // nothing read yet: no stub of a bar
  await expect(article.locator('.body iframe, .body script, .body [style], .body [onclick]')).toHaveCount(0);
  // The photo, never its own address: loam's copy, which loam can't get here, so it goes. The pixels never arrive.
  const photo = article.locator('.body img');
  await expect(photo).toHaveCount(1);
  await expect(photo).toHaveAttribute('src', new RegExp(`^/ui/api/reading/images/${SLOW}/[0-9a-f]{32}$`));
  await expect(photo).toHaveAttribute('alt', 'A shelf of books');
  await expect(photo).toBeHidden();
  await expect(article.getByRole('link', { name: 'a link' })).toHaveAttribute('target', '_blank');
  expect(await marks(page)).toEqual(['The first rule is to choose.']); // made in Reader, before the detach

  // A passage across an <em>, with its curly quotes, highlighted once the selection settles: loam keeps it, shows and
  // paints it at once.
  await highlight(page, 'deserves a glance and a', '“let it go”');
  await expect.poll(() => painted(page)).toBe(2);
  await expect.poll(async () => (await kept(page)).map((h) => h.content)).toContain('deserves a glance and a decision: keep it, or “let it go”');

  // The same passage again is a highlight already: nothing happens, no error, and loam doesn't keep a second.
  await select(page, 'deserves a glance and a', '“let it go”');
  await byKeys(page);
  await page.waitForTimeout(800); // past the 500 ms settle: nothing to wait for, since nothing comes
  await expect(page.getByRole('status').locator('.toast.error')).toHaveCount(0);
  expect(await painted(page)).toBe(2);
  expect(await kept(page)).toHaveLength(2);

  // A note, then delete. The highlight's drawer has them, in the highlights view.
  await toView(page);
  const hls = view(page).locator('.hls');
  await expect(hls.locator('blockquote')).toHaveText(['The first rule is to choose.', 'deserves a glance and a decision: keep it, or “let it go”']);
  const mine = hls.locator('li').filter({ hasText: 'deserves a glance' });
  await mine.getByRole('button', { name: /^deserves a glance/ }).click();
  await mine.getByLabel('Note', { exact: true }).fill('the rule of the week');
  await mine.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(mine.getByText('the rule of the week')).toBeVisible();
  const created = (await kept(page)).find((h) => h.content.startsWith('deserves'))!;
  expect(created.notes).toBe('the rule of the week');
  await mine.getByRole('button', { name: /^deserves a glance/ }).click();
  await mine.getByRole('button', { name: 'Make a task' }).click();
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title.startsWith('Think about: “deserves a glance'))?.notes_md ?? '')
    .toContain('the rule of the week');
  await mine.getByRole('button', { name: 'Delete' }).click();
  await mine.getByRole('button', { name: 'Delete' }).click(); // "Delete it?"
  await expect(hls.locator('blockquote')).toHaveCount(1);
  expect((await kept(page)).map((h) => h.id)).toEqual([HL_SLOW]);

  // Archive, in the highlights view. It leaves the list and loam opens the next one, at its top.
  await view(page).getByRole('button', { name: 'Archive', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${WEEK}$`));
  await expect(page.getByRole('status').locator('.toast', { hasText: 'Archived' }).getByRole('button', { name: 'Undo' })).toBeVisible();
  await expect(page.locator('aside').getByRole('link', { name: /On slow reading/ })).toHaveCount(0);
  expect(await placeOf(page, SLOW)).toBe('archive');
  // Archive keeps it, its text too: a search finds it, and it opens with its text.
  await page.getByRole('searchbox', { name: 'Find in your library' }).fill('slow reading');
  await page.locator('aside').getByRole('link', { name: /On slow reading/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${SLOW}$`));
  await expect(article.getByText('Most of what arrives deserves a glance')).toBeVisible();
  await toView(page);
  await expect(view(page).getByRole('group', { name: 'This article' }).getByRole('button')).toHaveText(['Delete', 'Share']); // no Archive, and no Later
});

test('the Inbox alone, Reader’s Later in it untagged, and opening an article marks it read', async ({ page }) => {
  await page.goto('/#/reader');
  const list = page.locator('aside');
  await expect(list.getByRole('group', { name: 'Reader' }).getByRole('button')).toHaveText([/^Unread\s*3$/, 'Sources']); // Highlights and Review: the Highlights page's; Sources
  const items = list.locator('.item');
  await expect(items).toHaveCount(3);
  await expect(items.filter({ hasText: 'Saved for later' })).toHaveAccessibleName(/·\s(\d+[mh]\sago|just\snow|\w{3}\s\d{1,2}\s\w{3})\s·\s1\shighlight$/); // its age, in the one date format // in Reader's Later: loam's Inbox
  await expect(list.locator('.place')).toHaveCount(0); // the Inbox's own say nothing
  const slow = items.filter({ hasText: 'On slow reading' });
  await expect(slow.locator('.dot')).toHaveCount(1);
  await expect(slow.locator('.t')).toHaveCSS('font-weight', '600');
  await slow.click();
  await expect(page.locator('article .body')).toBeVisible();
  await expect(slow.locator('.dot')).toHaveCount(0);
  await expect(slow.locator('.t')).toHaveCSS('font-weight', '500');
  await expect.poll(async () => (await docOf(page, SLOW)).opened).toBe(true); // kept in loam
  await page.reload(); // and it stays read
  await expect(page.locator('aside .item').filter({ hasText: 'On slow reading' }).locator('.dot')).toHaveCount(0);
});

test('Highlights: a document’s highlights view, and one of them shows the article scrolled to it', async ({ page }) => {
  await page.goto('/#/highlights');
  const list = page.locator('aside');
  await expect(list.locator('.item')).toHaveText([/On slow reading/, /Saved for later/]);
  await list.getByRole('link', { name: /Saved for later/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}/highlights\\?from=highlights$`)); // opened from Documents
  await expect(view(page).getByRole('heading', { name: 'Saved for later', level: 2 })).toBeFocused(); // its highlights view
  await expect(page.locator('.pane .scroll')).toHaveCSS('opacity', '0'); // the article beneath it, faded
  await expect(page.locator('.pane .scroll article .body')).toBeAttached();
  await view(page).getByRole('button', { name: KEPT }).click(); // its drawer
  const flashed = flashesInView(page, KEPT);
  await view(page).getByRole('button', { name: 'Show in article' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}\\?from=highlights$`)); // still from Documents
  await expect(view(page)).toHaveCount(0);
  await flashed();
  await expect.poll(() => inView(page, KEPT)).toBe(true);
  await expect(page.locator('.pane .scroll')).toBeFocused(); // not lost to the page with the button
});

// The flash starts when the passage arrives, not when the glide to it starts, on a desktop and on a phone.
// A phone 844 px high: at 740 the theme's tabs above the pane put the first paragraph past a third of the way down.
for (const [device, use] of [['desktop', {}], ['phone', { viewport: { width: 360, height: 844 }, hasTouch: true, isMobile: true }]] as const) {
  test.describe(`the flash, on the passage once it's there: ${device}`, () => {
    test.use(use);

    test('a page that stalls 2 s, longer than the flash, as the glide begins still shows it', async ({ page }) => {
      // The image above the passage fails once the glide has begun, as a lazy image loam has no copy of does,
      // and the main thread then stalls 2 s: it hides, the passage moves up, the pane is aimed again.
      let glides!: () => void;
      const begun = new Promise<void>((ok) => (glides = ok));
      await page.exposeFunction('e2eGlides', () => glides());
      await page.route(new RegExp(`/ui/api/reading/images/${LATE}/`), async (route) => {
        await begun;
        await route.fulfill({ status: 404 });
      });
      try {
        await page.goto(`/#/reader/${LATE}/highlights`);
        await view(page).getByRole('button', { name: KEPT }).click();
        await page.locator('.pane .scroll').evaluate((pane) => {
          const to = pane.scrollTo.bind(pane);
          pane.scrollTo = ((o: ScrollToOptions) => {
            to(o);
            if (o.behavior === 'smooth') void (window as unknown as { e2eGlides: () => Promise<void> }).e2eGlides();
          }) as typeof pane.scrollTo;
          pane.querySelector('img[alt="A long shelf"]')!.addEventListener('error', () => {
            for (const t = performance.now(); performance.now() - t < 2000;); // busy
          }, { once: true });
        });
        const flashed = flashesInView(page, KEPT);
        await view(page).getByRole('button', { name: 'Show in article' }).click();
        await flashed();
        await expect.poll(() => inView(page, KEPT)).toBe(true);
      } finally {
        glides();
        await page.unrouteAll({ behavior: 'wait' });
      }
    });

    test('a scroll just before the glide, in the same task, doesn’t start it early', async ({ page }) => {
      await page.goto(`/#/reader/${LATE}/highlights`);
      await view(page).getByRole('button', { name: KEPT }).click();
      // An instant scroll first: Chromium sends its `scrollend` about 1 ms into the glide, far from the passage.
      await page.locator('.pane .scroll').evaluate((pane) => {
        const to = pane.scrollTo.bind(pane);
        let first = true;
        pane.scrollTo = ((o: ScrollToOptions) => {
          if (first && o.behavior === 'smooth') to({ top: pane.scrollTop + 1 });
          first &&= o.behavior !== 'smooth';
          to(o);
        }) as typeof pane.scrollTo;
      });
      const started = flashStarts(page, KEPT);
      await view(page).getByRole('button', { name: 'Show in article' }).click();
      expect(await started).toBe('in view');
    });

    // A passage in the first or last screen can't be a third of the way down: the glide arrives at the pane's end.
    test('a passage in the first screen flashes with the pane at its top', async ({ page }) => {
      const passage = 'The first rule is to choose.'; // HL_SLOW, the article's first paragraph
      await page.goto(`/#/reader/${SLOW}/highlights`);
      await view(page).getByRole('button', { name: passage }).click();
      const started = flashStarts(page, passage, 'top');
      await view(page).getByRole('button', { name: 'Show in article' }).click();
      expect(await started).toBe('in view');
    });

    test('a passage in the last screen flashes with the pane at its end', async ({ page }) => {
      const last = 'Paragraph 40 goes on about reading slowly, one page and one thought at a time, until the light fades and the tea is cold.';
      const made = await page.request.post(`/ui/api/reading/documents/${LATE}/highlights`, { headers: await writeHeaders(page), data: { content: last } });
      expect(made.status()).toBe(201); // here, not in LIBRARY: the list counts LATE's highlights
      await page.goto(`/#/reader/${LATE}/highlights`);
      await view(page).getByRole('button', { name: /^Paragraph 40 goes on/ }).click(); // its name is cut short
      const started = flashStarts(page, last, 'end');
      await view(page).getByRole('button', { name: 'Show in article' }).click();
      expect(await started).toBe('in view');
    });
  });
}

test('in a read-only library a highlight opens no drawer: its note shows, its other actions beneath it', async ({ page }) => {
  await readOnly(page);
  await page.goto(`/#/reader/${SLOW}/highlights`);
  {
    const mine = view(page).locator('.hls li').filter({ hasText: 'The first rule is to choose.' });
    await expect(mine.getByText('made in Reader')).toBeVisible();
    await expect(mine.locator('[aria-expanded]')).toHaveCount(0);
    await mine.locator('blockquote').click();
    await expect(mine.getByRole('textbox')).toHaveCount(0);
    await expect(mine.getByRole('button', { name: 'Make a task' })).toBeVisible();
    await expect(mine.getByRole('button', { name: 'Show in article' })).toBeVisible();
    await expect(mine.getByRole('button', { name: /Delete|Remove the note|Edit note/ })).toHaveCount(0);
  }
});

test('a task from a highlight links to loam’s reader, and its link opens the article scrolled to it', async ({ page }) => {
  await page.goto(`/#/reader/${LATE}/highlights`);
  const mine = view(page).locator('.hls li').filter({ hasText: KEPT });
  await mine.getByRole('button', { name: KEPT }).click();
  await mine.getByRole('button', { name: 'Make a task' }).click();
  await expect(mine.getByText('In This week')).toBeVisible();
  const notes = async () => (await savedGoals(page)).find((g) => g.title === `Think about: “${KEPT}”`)?.notes_md ?? '';
  await expect.poll(notes).toContain(`[Open in loam](#/reader/${LATE}?h=${HL_LATE})`);

  await page.goto('/#/');
  await page.getByRole('region', { name: 'Week' }).getByText(`Think about: “${KEPT}”`).click();
  const flashed = flashesInView(page, KEPT);
  await page.getByRole('dialog', { name: 'Goal details' }).getByRole('link', { name: 'Open in loam' }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}$`));
  await expect(page.getByRole('heading', { name: 'Saved for later', level: 1 })).toBeVisible();
  await flashed();
  await expect.poll(() => inView(page, KEPT)).toBe(true);
});

test('Archive is in the highlights view, after your highlights, and says why when it can’t', async ({ page }) => {
  await page.goto(`/#/reader/${SLOW}/highlights`);
  const [highlights, row] = await Promise.all([view(page).locator('.hls'), view(page).getByRole('group', { name: 'This article' })]
    .map(async (l) => (await l.boundingBox())!));
  expect(row.y).toBeGreaterThan(highlights.y + highlights.height);
  await expect(view(page).getByRole('group', { name: 'This article' }).getByRole('button', { name: 'Archive', exact: true })).toBeVisible();
  await readOnly(page);
  await page.reload();
  const archive = view(page).getByRole('button', { name: 'Archive', exact: true });
  await expect(archive).toBeDisabled();
  await expect(archive).toHaveAccessibleDescription('This library is read-only in loam');
});

test.describe('Archive and Delete at the top, after Share', () => {
  const meta = (page: Page) => page.locator('article .meta');
  const asked = (page: Page) => meta(page).getByRole('group', { name: 'Delete this article?' });

  test('Archive archives, opens the next on the byline’s line, and Undo puts it back', async ({ page }) => {
    await page.goto(`/#/reader/${SLOW}`);
    await expect(meta(page).getByRole('button')).toHaveText(['Share', 'Archive', 'Delete']);
    const [site, share] = await Promise.all([meta(page).getByRole('link', { name: 'example.org', exact: true }), meta(page).getByRole('button', { name: 'Share' })]
      .map(async (l) => (await l.boundingBox())!));
    expect(Math.abs(share.y + share.height / 2 - (site.y + site.height / 2))).toBeLessThan(site.height / 2); // on the byline's line, on a desktop
    await meta(page).getByRole('button', { name: 'Archive this article', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/reader/${WEEK}$`)); // the next one
    await expect(page.locator('article h1')).toHaveText('A weekly letter');
    await expect(page.locator('.pane .scroll')).toBeFocused(); // the focus, gone with the button, on the article
    await expect(page.locator('aside').getByRole('link', { name: /On slow reading/ })).toHaveCount(0);
    await expect.poll(() => placeOf(page, SLOW)).toBe('archive');
    await page.getByRole('status').locator('.toast', { hasText: 'Archived' }).getByRole('button', { name: 'Undo' }).click();
    await expect.poll(() => placeOf(page, SLOW)).toBe('new');
    await expect(page.locator('aside').getByRole('link', { name: /On slow reading/ })).toBeVisible();
  });

  test('Delete asks first, inline, Keep and Esc back on it; asked at the top, the foot isn’t asking; then it goes', async ({ page }) => {
    await page.goto(`/#/reader/${WEEK}`);
    const del = meta(page).getByRole('button', { name: 'Delete this article', exact: true });
    await del.click();
    await expect(asked(page)).toContainText('Delete this article? Its highlights and notes go too.');
    await expect(meta(page).getByRole('button', { name: 'Archive this article' })).toHaveCount(0); // the question in their place
    await expect(asked(page).getByRole('button', { name: 'Keep', exact: true })).toBeFocused();
    await asked(page).getByRole('button', { name: 'Keep', exact: true }).click();
    await expect(asked(page)).toHaveCount(0);
    await expect(del).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(asked(page).getByRole('button', { name: 'Keep', exact: true })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(asked(page)).toHaveCount(0);
    await expect(del).toBeFocused();
    await expect(page).toHaveURL(new RegExp(`#/reader/${WEEK}$`)); // Esc was Keep, and no more
    expect(await placeOf(page, WEEK)).toBe('new');

    // One question at a time, in one place: asked at the top, the foot offers Delete; asked at the foot, the top does.
    await del.click();
    await expect(asked(page)).toBeVisible();
    await toView(page);
    const row = view(page).getByRole('group', { name: 'This article' });
    await expect(row.getByRole('group', { name: 'Delete this article?' })).toHaveCount(0);
    await expect(row.getByRole('button')).toHaveText(['Archive', 'Delete', 'Share']);
    await row.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(row.getByRole('group', { name: 'Delete this article?' })).toBeVisible();
    await toArticle(page);
    await expect(asked(page)).toHaveCount(0);
    await expect(del).toBeVisible();

    // Deleted from the top: the next one opens, and a toast says which went.
    await del.click();
    await asked(page).getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}$`));
    await expect(page.getByRole('status').locator('.toast', { hasText: 'Deleted “A weekly letter”' })).toBeVisible();
    await expect(page.locator('article h1')).toHaveText('Saved for later');
    await expect(page.locator('.pane .scroll')).toBeFocused(); // the focus, gone with the button, on the article
    expect((await page.request.get(`/ui/api/reading/documents/${WEEK}`)).status()).toBe(404);
  });

  test('in Archive, Unarchive moves it to the Inbox, where you stay, and is Archive again', async ({ page }) => {
    const moved = await page.request.patch(`/ui/api/reading/documents/${LATE}`, { headers: await writeHeaders(page), data: { location: 'archive' } });
    expect(moved.ok()).toBe(true);
    await page.goto(`/#/reader/${LATE}`);
    await expect(meta(page).getByRole('button')).toHaveText(['Share', 'Unarchive', 'Delete']);
    const button = meta(page).getByRole('button', { name: 'Unarchive: move to Unread', exact: true });
    await button.click();
    await expect(page.getByRole('status').locator('.toast', { hasText: 'Moved to Unread' })).toBeVisible();
    await expect.poll(() => placeOf(page, LATE)).toBe('new');
    await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}$`));
    const archive = meta(page).getByRole('button', { name: 'Archive this article', exact: true });
    await expect(archive).toBeFocused(); // the focus kept on it, turned
    await expect(page.locator('aside').getByRole('link', { name: /Saved for later/ })).toBeVisible();
  });

  test('from Highlights, on through its list, as the foot goes', async ({ page }) => {
    await page.goto(`/#/reader/${SLOW}?from=highlights`);
    await expect(page.locator('aside').getByRole('link', { name: /Saved for later/ })).toBeVisible(); // Documents, its next
    await expect(meta(page).getByRole('button')).toHaveText(['Share', 'Archive', 'Delete']);
    await meta(page).getByRole('button', { name: 'Archive this article', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}/highlights\\?from=highlights$`)); // the next one's highlights view, as Documents opens it
    await expect(view(page).getByRole('heading', { name: 'Saved for later', level: 2 })).toBeFocused();
    await expect(page.getByRole('status').locator('.toast', { hasText: 'Archived' })).toBeVisible();
    await expect.poll(() => placeOf(page, SLOW)).toBe('archive');
  });

  test('from a favorite, Archive back to it and Delete to Favorites, as the foot goes', async ({ page }) => {
    expect((await page.request.put(`/ui/api/reading/highlights/${HL_SLOW}/favorite`, { headers: await writeHeaders(page) })).status()).toBe(200);
    const fromFavorite = `/#/reader/${SLOW}?from=favorites/${HL_SLOW}`;
    await page.goto(fromFavorite);
    await expect(meta(page).getByRole('button')).toHaveText(['Share', 'Archive', 'Delete']);
    await meta(page).getByRole('button', { name: 'Archive this article', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/highlights/favorites/${HL_SLOW}$`)); // back to the favorite: no Next from one
    await expect(page.getByRole('status').locator('.toast', { hasText: 'Archived' })).toBeVisible();
    await expect.poll(() => placeOf(page, SLOW)).toBe('archive');

    await page.goto(fromFavorite);
    await expect(meta(page).getByRole('button')).toHaveText(['Share', 'Unarchive', 'Delete']); // in Archive now
    await meta(page).getByRole('button', { name: 'Delete this article', exact: true }).click();
    await asked(page).getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(page).toHaveURL(/#\/highlights\/favorites$/); // its favorite gone with it: Favorites
    await expect(page.getByRole('status').locator('.toast', { hasText: 'Deleted “On slow reading”' })).toBeVisible();
    expect((await page.request.get(`/ui/api/reading/documents/${SLOW}`)).status()).toBe(404);
  });

  test('none in a read-only library: Share alone', async ({ page }) => {
    // Read-only, known to be by the foot's Archive saying why.
    await readOnly(page);
    await page.goto(`/#/reader/${SLOW}/highlights`);
    await expect(view(page).getByRole('button', { name: 'Archive', exact: true })).toHaveAccessibleDescription('This library is read-only in loam');
    await toArticle(page);
    await expect(meta(page).getByRole('button')).toHaveText(['Share']);
  });
});

test('the list: a quiet header, one signal per state, one left edge for read and unread items', async ({ page }) => {
  await page.goto(`/#/reader/${WEEK}`);
  const list = page.locator('aside');
  await expect(list.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();
  await expect(list.getByText('Reader', { exact: true }).filter({ visible: true })).toHaveCount(1); // the title alone: no eyebrow
  await expect(list.getByText('2 unread', { exact: true })).toBeVisible(); // its meta line (docs/UI.md, Reader): A weekly letter was opened
  await expect(list.getByText(/in your Inbox/)).toHaveCount(0); // no counts sentence: the tabs say it
  const items = list.locator('.item');
  await expect(items).toHaveCount(3);
  await expect(items.filter({ has: page.locator('.dot') })).toHaveCount(2); // never opened; A weekly letter was
  await expect(items.filter({ hasText: 'A weekly letter' })).toHaveAttribute('aria-current', 'page');
  // byline and meta are one line, "Ana Example · example.org · 1 min · Tue 17 Nov", held together by no-break spaces (\s)
  await expect(items.first().locator('.m')).toHaveText(/^Ana Example\s·\sexample\.org\s·\s\d+\smin\s·\s/);
  // Where each line's text starts, not its box: the dot hangs left of that edge, in the gutter.
  const edges = await items.evaluateAll((els) => els.map((item) => {
    const start = (el: Element) => {
      const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode()) {
        if (!n.textContent!.trim() || n.parentElement!.closest('.sr')) continue;
        const r = document.createRange();
        r.selectNodeContents(n);
        return r.getClientRects()[0].left;
      }
      return NaN;
    };
    return { lines: [...item.querySelectorAll('.t, .s, .m')].map(start), dot: item.querySelector('.dot')?.getBoundingClientRect().right ?? null };
  }));
  const xs = edges.flatMap((e) => e.lines);
  expect(xs).toHaveLength(9);
  for (const x of xs) expect(x).toBeCloseTo(xs[0], 0);
  expect(edges[0].dot).toBeLessThan(xs[0]);
});

test.describe('highlighting when the selection ends', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto(`/#/reader/${SLOW}`);
    await expect(page.locator('article .body')).toBeVisible();
    await expect.poll(() => painted(page)).toBe(1);
  });

  test('a mouse selection is highlighted when the button is let go, without a button; Undo removes it', async ({ page }) => {
    const passage = 'You cannot read everything slowly';
    const { from, to } = await ends(page, passage);
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(to.x, to.y, { steps: 8 });
    await page.mouse.up();
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.', passage]);
    await expect(page.getByRole('button', { name: 'Highlight', exact: true })).toHaveCount(0);
    expect(await page.evaluate(() => getSelection()!.toString())).toBe(passage); // still selected: it can be copied
    await expect.poll(async () => (await landed(page, passage)).length).toBe(1);
    const said = page.getByRole('status'); // announced
    await expect(said).toContainText('Highlighted');
    await said.getByRole('button', { name: 'Undo' }).click();
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.']);
    await expect.poll(async () => (await landed(page, passage)).length).toBe(0);
    await page.mouse.click(5, 5); // a click elsewhere: the same selection isn't highlighted again
    await page.waitForTimeout(800);
    expect(await painted(page)).toBe(1);
  });

  test('Shift and a click extend a mouse selection, and replace the highlight it made', async ({ page }) => {
    const { from, to } = await ends(page, 'You cannot read');
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(to.x, to.y, { steps: 5 });
    await page.mouse.up();
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.', 'You cannot read']);
    const further = (await ends(page, 'everything slowly')).to;
    await page.keyboard.down('Shift');
    await page.mouse.click(further.x, further.y);
    await page.keyboard.up('Shift');
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.', 'You cannot read everything slowly']);
    await expect.poll(async () => (await kept(page)).map((h) => h.content).sort())
      .toEqual(['The first rule is to choose.', 'You cannot read everything slowly']);
  });

  test('a selection nobody made in the page (find, a screen reader, a script), or a right-click’s, isn’t highlighted', async ({ page }) => {
    const made = saves(page);
    await select(page, 'You cannot read'); // as find in page leaves it
    await page.waitForTimeout(800); // past the 500 ms settle
    expect(await painted(page)).toBe(1);
    // A right-click, and a Ctrl-click (the same on macOS): macOS selects the word under it for Look Up and Copy.
    const word = (await ends(page, 'cannot')).from;
    await page.mouse.move(word.x, word.y);
    for (const ctrl of [false, true]) {
      if (ctrl) await page.keyboard.down('Control');
      await page.mouse.down({ button: ctrl ? 'left' : 'right' });
      await select(page, 'cannot');
      await page.mouse.up({ button: ctrl ? 'left' : 'right' });
      if (ctrl) await page.keyboard.up('Control');
      await page.waitForTimeout(800);
      expect(await painted(page)).toBe(1);
    }
    expect(made).toEqual([]);
    await highlight(page, 'You cannot read'); // and a selection you make still is: nothing was left pressed
  });

  test('a passage across a <br> and a table cell is one highlight, found by loam in its text', async ({ page }) => {
    await page.goto(`/#/reader/${WEEK}`);
    const across = 'weekly letter. A line after a break. A cell Its neighbour';
    await highlight(page, 'weekly letter.', 'Its neighbour');
    await expect.poll(async () => (await kept(page, WEEK)).map((h) => h.content)).toEqual([across]);
    await toView(page);
    await expect(view(page).locator('.hls blockquote')).toHaveText([across]);
  });

  test('a read-only library says so once, when a selection ends', async ({ page }) => {
    await readOnly(page);
    await page.reload();
    await expect(page.locator('article .body')).toBeVisible();
    const said = page.getByRole('status').locator('.toast', { hasText: 'This library is read-only in loam' });
    await select(page, 'You cannot read');
    await byKeys(page);
    await expect(said).toHaveCount(1);
    await select(page, 'Most of what');
    await byKeys(page);
    await page.waitForTimeout(800);
    await expect(said).toHaveCount(1);
    expect(await painted(page)).toBe(1);
  });

  test('a selection across two paragraphs is one highlight, painted as one, one save; Undo removes it', async ({ page }) => {
    const across = 'keep it, or “let it go”. A third paragraph closes the piece';
    const made = saves(page);
    await highlight(page, 'keep it, or', 'A third paragraph closes the piece');
    expect(await painted(page)).toBe(2); // one span across both
    await expect.poll(async () => (await landed(page, across)).length).toBe(1);
    expect(made).toHaveLength(1);
    await toView(page);
    await expect(view(page).locator('.hls blockquote')).toHaveText(['The first rule is to choose.', across]);
    await page.getByRole('status').getByRole('button', { name: 'Undo' }).click();
    await expect(view(page).locator('.hls blockquote')).toHaveCount(1);
    await expect.poll(() => painted(page)).toBe(1);
    await expect.poll(async () => (await landed(page, across)).length).toBe(0);
  });

  test('a keyboard selection is highlighted once it settles for 500 ms; extending it replaces that highlight', async ({ page }) => {
    // "You cannot…": its first letter selected, then Shift and the arrows, each key sooner than the settle.
    const made = saves(page);
    await select(page, 'You cannot', 'Y');
    for (let i = 1; i < 'You cannot'.length; i++) await page.keyboard.press('Shift+ArrowRight');
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.', 'You cannot']);
    await expect.poll(async () => (await landed(page, 'You cannot')).length).toBe(1);
    expect(made).toHaveLength(1); // once, not once a key
    for (let i = 0; i < ' read'.length; i++) await page.keyboard.press('Shift+ArrowRight');
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.', 'You cannot read']);
    await expect.poll(async () => (await kept(page)).map((h) => h.content).sort()).toEqual(['The first rule is to choose.', 'You cannot read']);
    // Once its toast is gone, a change adds another: the one there keeps its id (the links).
    const there = (await landed(page, 'You cannot read'))[0].id;
    await page.getByRole('status').locator('.toast', { hasText: 'Highlighted' }).getByRole('button', { name: 'Dismiss' }).click();
    await toView(page); // and back: the selection stays
    await toArticle(page);
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    for (let i = 0; i < ' everything'.length; i++) await page.keyboard.press('Shift+ArrowRight');
    await expect.poll(() => painted(page)).toBe(3); // overlapping: two marks of three passages
    await toView(page);
    await expect(view(page).locator('.hls blockquote')).toHaveText(['The first rule is to choose.', 'You cannot read', 'You cannot read everything']);
    await expect.poll(async () => (await landed(page, 'You cannot read everything')).length).toBe(1);
    expect((await landed(page, 'You cannot read'))[0]?.id).toBe(there);
  });

});

test('a trackpad swipe left archives an item, Undo puts it back, a short or a vertical one doesn’t', async ({ page }) => {
  await page.goto('/#/reader');
  const list = page.locator('aside');
  const items = list.locator('.item');
  const late = items.filter({ hasText: 'Saved for later' });
  await expect(items).toHaveText([/On slow reading/, /A weekly letter/, /Saved for later/]);
  const w = await widthOf(late);

  // Short of 30%: it follows, held, then snaps back.
  const short = await wheel(late, w * 0.2);
  expect(short.held).toMatchObject({ offset: expect.closeTo(-w * 0.2), held: true, reveal: 'Archive' });
  expect(short.prevented).toBe(true); // a swipe: no sideways scroll, nor back
  expect(short.after).toMatchObject({ offset: 0, held: false });
  // Mostly vertical: the list's scroll, never a swipe. A mouse wheel, sideways with Shift or in lines, never swipes.
  for (const [dy, init] of [[w * 0.8, {}], [0, { shiftKey: true }], [0, { deltaMode: 1 }]] as const) {
    const { prevented, held, after } = await wheel(late, w * 0.6, dy, init);
    expect([prevented, held.offset, after.offset]).toEqual([false, 0, 0]);
  }
  expect(await placeOf(page, LATE)).toBe('new'); // in Reader's Later before an earlier change: loam's Inbox

  // Past 30%: "Archive" shows in the room it leaves, it slides out, and it's archived.
  expect((await wheel(late, w * 0.6)).after).toMatchObject({ offset: -w, held: false });
  await expect(late).toHaveCount(0);
  await expect.poll(() => placeOf(page, LATE)).toBe('archive');
  await expect(page.getByRole('button', { name: /Unread\s*2/ })).toBeVisible();
  const toast = page.getByRole('status').locator('.toast', { hasText: 'Archived' });
  await toast.getByRole('button', { name: 'Undo' }).click();
  await expect.poll(() => placeOf(page, LATE)).toBe('new'); // the Inbox: there is no Later
  await expect(items).toHaveText([/On slow reading/, /A weekly letter/, /Saved for later/]); // in its place again
  await expect(late.locator('.place')).toHaveCount(0);
  await expect(page.getByRole('button', { name: /Unread\s*3/ })).toBeVisible();
  // Its text stayed with it through the archive.
  await late.click();
  await expect(page.locator('article .body').getByText(KEPT)).toBeVisible();
});

test('Undo during a search keeps to the search; in a read-only library a swipe snaps back, saying why', async ({ page }) => {
  await page.goto('/#/reader');
  const items = page.locator('aside .item');
  const slow = items.filter({ hasText: 'On slow reading' });
  await wheel(slow, (await widthOf(slow)) * 0.6);
  await expect.poll(() => placeOf(page, SLOW)).toBe('archive');
  const find = page.getByRole('searchbox', { name: 'Find in your library' });
  await find.fill('weekly');
  await expect(items).toHaveText([/A weekly letter/]);
  await page.getByRole('status').locator('.toast', { hasText: 'Archived' }).getByRole('button', { name: 'Undo' }).click();
  await expect.poll(() => placeOf(page, SLOW)).toBe('new');
  await expect(items).toHaveText([/A weekly letter/]); // not into a search it doesn't match
  await find.fill('');
  await expect(items).toHaveText([/On slow reading/, /A weekly letter/, /Saved for later/]);

  await readOnly(page);
  await page.reload();
  const late = items.filter({ hasText: 'Saved for later' });
  const w = await widthOf(late);
  const { held, after } = await wheel(late, w * 0.6);
  expect(held).toMatchObject({ offset: expect.closeTo(-w * 0.6), reveal: 'Read-only' });
  expect(after).toMatchObject({ offset: 0, held: false });
  await expect(late).toBeVisible();
  expect(await placeOf(page, LATE)).toBe('new');
});

test.describe('phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('a selection a finger adjusts is highlighted once, when it has settled for a second', async ({ page }) => {
    const made = saves(page);
    await page.goto(`/#/reader/${SLOW}`);
    await expect.poll(() => painted(page)).toBe(1);
    await page.locator('article .body p').first().tap(); // a finger, not the mouse
    await select(page, 'You cannot');
    for (const end of ['read', 'everything', 'slowly']) {
      await page.waitForTimeout(600); // a handle dragged on, longer than a keyboard's settle
      await select(page, 'You cannot', end, true);
    }
    await expect.poll(() => marks(page)).toEqual(['The first rule is to choose.', 'You cannot read everything slowly']);
    await expect.poll(async () => (await landed(page, 'You cannot read everything slowly')).length).toBe(1);
    expect(made).toHaveLength(1);
  });

  test('a touch long before a selection doesn’t highlight it, and a tapped toast still goes', async ({ page }) => {
    await page.goto(`/#/reader/${SLOW}`);
    await expect.poll(() => painted(page)).toBe(1);
    const text = page.locator('article .body p').first();
    await text.tap(); // a scroll's touch, say
    await page.waitForTimeout(2500); // its window and any settle it started are over
    await select(page, 'You cannot read'); // then a selection made otherwise
    await page.waitForTimeout(1500); // past a finger's settle
    expect(await painted(page)).toBe(1);
    await text.tap();
    await select(page, 'You cannot read');
    const said = page.getByRole('status').locator('.toast', { hasText: 'Highlighted' });
    await expect(said).toHaveCount(1);
    await said.locator('span').tap(); // a finger doesn't hold it (toasts.test.ts: emulation's :hover doesn't stick)
    await expect(said).toHaveCount(0, { timeout: 8000 });
  });

  // docs/UI.md rule 9: the list folds into a strip beside the article, and the strip widens it again; no back link.
  test('the list gives way to the article, folded into its strip, and the strip brings it back', async ({ page }) => {
    await page.goto('/#/reader');
    const list = page.locator('aside');
    await list.getByRole('link', { name: /On slow reading/ }).click();
    const article = page.getByRole('heading', { name: 'On slow reading', level: 1 });
    await expect(article).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeHidden();
    await expect(page.getByRole('link', { name: /^‹/ })).toHaveCount(0);
    const scroll = page.locator('.pane .scroll');
    await scroll.evaluate((el) => (el.scrollTop = 120));
    // The strip says what it holds, its count with its unit; widened, the list has the focus.
    await page.getByRole('button', { name: /^Reader: show the list, \d+\+? unread$/ }).tap();
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();
    await expect(list).toBeFocused();
    await expect(article).toBeHidden();
    // The open article's own row folds it back (no hashchange), the article where it was: laid out under the list.
    await list.getByRole('link', { name: /On slow reading/ }).tap();
    await expect(article).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeHidden();
    expect(await scroll.evaluate((el) => el.scrollTop)).toBe(120);
    // The focus went from the list to the article it uncovered, not to the page's body.
    expect(await page.evaluate(() => !!document.activeElement?.closest('.detail') && document.activeElement !== document.body)).toBe(true);
  });

  test('Share, Archive and Delete at the top take a line of their own under the byline, on one line', async ({ page }) => {
    await page.goto(`/#/reader/${SLOW}`);
    const meta = page.locator('article .meta');
    const buttons = meta.getByRole('button');
    await expect(buttons).toHaveText(['Share', 'Archive', 'Delete']);
    const site = (await meta.getByRole('link', { name: 'example.org', exact: true }).boundingBox())!;
    const tops = await buttons.evaluateAll((els) => els.map((el) => el.getBoundingClientRect().top));
    expect(tops[0]).toBeGreaterThanOrEqual(site.y + site.height - 1); // under the byline, not in it
    for (const top of tops) expect(top).toBeCloseTo(tops[0], 0); // and together
    await expect(meta.locator('.acts .sep')).toBeHidden(); // no dot to start their line
  });

  test('the last article archived from the top: the list, with the focus on it, not lost with the article', async ({ page }) => {
    const h = await writeHeaders(page);
    for (const id of [SLOW, WEEK]) expect((await page.request.patch(`/ui/api/reading/documents/${id}`, { headers: h, data: { location: 'archive' } })).ok()).toBe(true);
    await page.goto(`/#/reader/${LATE}`);
    await page.locator('article .meta').getByRole('button', { name: 'Archive this article', exact: true }).tap();
    await expect(page).toHaveURL(/#\/reader$/); // no next: the list
    await expect(page.locator('aside')).toBeFocused();
    await expect.poll(() => placeOf(page, LATE)).toBe('archive');
  });

  test('a finger’s room at the top: each action’s area reaches past its text, Delete’s and Keep’s apart, the byline’s link its own', async ({ page }) => {
    await page.goto(`/#/reader/${SLOW}`);
    const meta = page.locator('article .meta');
    await expect(meta.getByRole('button')).toHaveText(['Share', 'Archive', 'Delete']);
    const site = meta.getByRole('link', { name: 'example.org', exact: true });
    expect(await site.evaluate((a) => { // the bottom of the byline's link is still the link, not Share's area under it
      const r = a.getBoundingClientRect();
      return document.elementFromPoint(r.left + r.width / 2, r.bottom - 1) === a;
    })).toBe(true);
    await meta.getByRole('button', { name: 'Delete this article', exact: true }).tap();
    const asked = meta.getByRole('group', { name: 'Delete this article?' });
    await expect(asked).toHaveAccessibleDescription('Its highlights and notes go too.');
    const hits = await asked.evaluate((group) => {
      const [del, keep] = [...group.querySelectorAll('button')];
      const [a, b] = [del.getBoundingClientRect(), keep.getBoundingClientRect()];
      const at = (x: number, y: number) => document.elementFromPoint(x, y);
      return {
        line: Math.abs(a.top - b.top) < 1,
        above: at(a.left + a.width / 2, a.top - 8) === del, // 8 px over its text: still Delete
        below: at(b.left + b.width / 2, b.bottom + 8) === keep,
        between: [del, keep].includes(at((a.right + b.left) / 2, a.top + a.height / 2) as HTMLButtonElement), // the " · ": neither
      };
    });
    expect(hits).toEqual({ line: true, above: true, below: true, between: false });
  });

  test('a finger swipes an item left to archive it; Undo brings it back to the Inbox', async ({ page }) => {
    await page.goto('/#/reader');
    const week = page.locator('aside .item').filter({ hasText: 'A weekly letter' });
    const w = await widthOf(week);

    // A short swipe snaps back; a mostly vertical one is a scroll.
    await finger(page, week, -w * 0.2);
    await finger(page, week, -w * 0.3, w * 0.6);
    await page.waitForTimeout(400);
    await expect(week).toHaveCSS('translate', 'none');
    expect(await placeOf(page, WEEK)).toBe('new');
    await expect(page).toHaveURL(/#\/reader$/); // and neither opened it

    await finger(page, week, -w * 0.6);
    await expect(week).toHaveCount(0);
    await expect.poll(() => placeOf(page, WEEK)).toBe('archive');
    await page.getByRole('status').locator('.toast', { hasText: 'Archived' }).getByRole('button', { name: 'Undo' }).click();
    await expect.poll(() => placeOf(page, WEEK)).toBe('new');
    await expect(week.locator('.place')).toHaveCount(0); // the Inbox's own say nothing
    await week.click();
    await expect(page.locator('article').getByText('Hello from the weekly letter.')).toBeVisible();
  });
});

test('the article’s site links to the original article; the author stays text', async ({ page }) => {
  await page.goto(`/#/reader/${WEEK}`);
  const meta = page.locator('article .meta');
  await expect(meta).toContainText(/^Ana Example · example\.org · \d+ min/);
  const site = meta.getByRole('link', { name: 'example.org', exact: true });
  await expect(site).toHaveAttribute('href', `https://example.org/${WEEK}`);
  await expect(site).toHaveAttribute('target', '_blank');
  await expect(site).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(site).toHaveAttribute('title', 'The original article');
  await expect(meta.getByRole('link', { name: 'Ana Example' })).toHaveCount(0);
});

// at the article's end, only a scroll you made opens its highlights view. A scroll event with no move, the
// browser clamping the pane as the content shrinks, scroll anchoring as the text above grows (after the end came nearer
// with no scroll event too), a scroll up, and a phone turned open nothing; a wheel down does. Each check waits for the
// scroll event the change brings, not for a time: onScroll, which opens the view at once, has run by then.
test.describe('a scroll at the article’s end', () => {
  const at = (scroll: Locator) => scroll.evaluate((el) => ({ top: el.scrollTop, gap: el.scrollHeight - el.clientHeight - el.scrollTop }));
  /** The long article open, its image failed and hidden first, so no late layout shift comes in between. */
  async function open(page: Page) {
    await page.goto(`/#/reader/${LATE}`);
    const scroll = page.locator('.pane .scroll');
    await expect(scroll.locator('article .body')).toContainText('Paragraph 40');
    await scroll.evaluate((el) => el.querySelector('figure img')!.scrollIntoView());
    await expect(scroll.locator('figure img')).toBeHidden();
    return scroll;
  }
  const stays = (page: Page) => expect(page).toHaveURL(new RegExp(`#/reader/${LATE}$`));

  test('opens the highlights view going down, never by the browser’s own scroll or going up', async ({ page }) => {
    const scroll = await open(page);

    // Down to 100 px from the end, a spacer at the end of the text below: not the end yet.
    await scroll.evaluate((el) => new Promise<void>((done) => {
      el.addEventListener('scroll', () => done(), { once: true });
      const spacer = Object.assign(document.createElement('div'), { id: 'spacer' });
      spacer.style.height = '200px';
      el.querySelector('.body')!.append(spacer);
      el.scrollTop = el.scrollHeight - el.clientHeight - 100;
    }));
    await stays(page);
    const start = await at(scroll);
    expect(start.gap).toBeCloseTo(100, 0);

    // The spacer shrinks to leave the pane 10 px from its end, unmoved, with no scroll event; a frame later, 300 px
    // more text above: scroll anchoring moves the pane down as far. Its end is no nearer than the resize left it.
    await scroll.evaluate((el) => new Promise<void>((done) => {
      el.querySelector<HTMLElement>('#spacer')!.style.height = '110px';
      requestAnimationFrame(() => requestAnimationFrame(() => {
        el.addEventListener('scroll', () => done(), { once: true });
        const above = document.createElement('div');
        above.style.height = '300px';
        el.querySelector('.body')!.prepend(above);
      }));
    }));
    await stays(page);
    const shifted = await at(scroll);
    expect(shifted).toEqual({ top: expect.closeTo(start.top + 300, 0), gap: expect.closeTo(10, 0) });

    // A scroll event with no move: nothing (onScroll runs within the dispatch).
    await scroll.evaluate((el) => el.dispatchEvent(new Event('scroll')));
    await stays(page);

    // The spacer goes: the browser clamps the pane up to the end, by its 110 px and a little more as the margins round
    // it collapse.
    await scroll.evaluate((el) => new Promise<void>((done) => {
      el.addEventListener('scroll', () => done(), { once: true });
      el.querySelector('#spacer')!.remove();
    }));
    await stays(page);
    const clamped = await at(scroll);
    expect(clamped.top).toBeLessThanOrEqual(shifted.top - 100);
    expect(clamped.gap).toBeCloseTo(0, 0);

    // Up 5 px, still within 20 px of the end.
    await scroll.evaluate((el) => new Promise<void>((done) => {
      el.addEventListener('scroll', () => done(), { once: true });
      el.scrollTop -= 5;
    }));
    await stays(page);
    const near = await at(scroll);
    expect(near.gap).toBeCloseTo(5, 0);

    // 300 px more text above again, now within 20 px of the end: down as far, the end no nearer.
    await scroll.evaluate((el) => new Promise<void>((done) => {
      el.addEventListener('scroll', () => done(), { once: true });
      const above = document.createElement('div');
      above.style.height = '300px';
      el.querySelector('.body')!.prepend(above);
    }));
    await stays(page);
    expect(await at(scroll)).toEqual({ top: expect.closeTo(near.top + 300, 0), gap: expect.closeTo(5, 0) });

    // A wheel down, the last 5 px: the view.
    await scroll.hover();
    await page.mouse.wheel(0, 100);
    await expect(page).toHaveURL(new RegExp(`#/reader/${LATE}/highlights$`));
    await expect(view(page).getByRole('heading', { name: 'Saved for later', level: 2 })).toBeFocused();
  });

  test('a phone turned near the end, the text reflowed and the pane moved, opens nothing', async ({ page }) => {
    await page.setViewportSize({ width: 740, height: 360 });
    const scroll = await open(page);
    await scroll.evaluate((el) => new Promise<void>((done) => {
      el.addEventListener('scroll', () => done(), { once: true });
      el.scrollTop = el.scrollHeight - el.clientHeight - 150;
    }));
    await stays(page);
    const before = await at(scroll);
    type Moved = Window & { moved?: Promise<void> };
    await scroll.evaluate((el) => void ((window as Moved).moved = new Promise<void>((done) => el.addEventListener('scroll', () => done(), { once: true }))));
    await page.setViewportSize({ width: 360, height: 740 });
    await page.evaluate(() => (window as Moved).moved);
    await stays(page);
    expect((await at(scroll)).top).not.toBe(before.top);
  });
});
