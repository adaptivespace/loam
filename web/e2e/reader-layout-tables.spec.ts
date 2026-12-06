// A newsletter as its mail lays it out, in nested tables (a synthetic one, as Substack builds its mails: a frame
// of three cells, a header table of one-cell rows with the author's and the buttons' rows in it, the post, a footer of
// 2-cell rows). Its layout tables read as text: no cell borders, no sideways scroll at 360 px; the data table in its post
// keeps its grid. A passage selected inside the layout is highlighted, one across two of its cells too, and both are
// still there, in their places, after a reload. Only a newsletter (category email): another article keeps its tables.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';

const PASSAGE = 'A letter read slowly gives back more than it took.';
const LONG = 'lettersexamplecomonreadingslowlywithabookopenonthetableandapencil'; // a word too long for a phone, nowhere to break
// As a mail has them; the sanitiser takes role, width, class and style (loam/integrations/html.py), so the page can't tell.
const T = '<table role="presentation" width="100%" border="0" cellspacing="0" cellpadding="0"';
const HTML = `${T} class="email-body-container"><tr><td></td><td class="content" width="550">`
  + `${T} class="header"><tr><td><h1 class="post-title"><a href="https://letters.example.com/p/slow">On reading slowly</a></h1></td></tr>`
  + '<tr><td><h3 class="subtitle">Why a book open on the table beats a feed</h3></td></tr>'
  + `<tr><td>${T} class="post-meta"><tr><td><a href="https://letters.example.com/@ana">Ana Example</a></td><td>Nov 2</td></tr></table></td></tr>`
  + `<tr><td>${T} class="post-ufi"><tr><td><a href="https://letters.example.com/p/slow/like">Like</a></td>`
  + '<td><a href="https://letters.example.com/p/slow/comments">Comment</a></td><td><a href="https://letters.example.com/p/slow/restack">Restack</a></td></tr></table></td></tr></table>'
  + '<div class="body markup"><p>There is a quality of mind that slow reading asks for: not passivity, but a kind of active waiting. '
  + `${PASSAGE} You hold the sentence open as you move through it.</p>`
  + '<p>Here is what the month brought:</p>'
  + '<table><thead><tr><th>Book</th><th>Pages</th></tr></thead><tbody><tr><td>The open book</td><td>212</td></tr><tr><td>A pencil beside it</td><td>148</td></tr></tbody></table>'
  + '<p>See you next month.</p></div>'
  + `${T} class="footer"><tr><td><a href="https://letters.example.com/app">Get the app</a></td><td><a href="https://letters.example.com/publish">Start writing</a></td></tr>`
  + '<tr><td>© 2026 Ana Example</td><td><a href="https://letters.example.com/unsubscribe">Unsubscribe</a></td></tr></table>'
  + `${T} class="footer-address"><tr><td>Read it online at ${LONG}</td></tr></table>`
  + '</td><td></td></tr></table>';

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

/** A document in loam's own library (sanitised as a way in does), open in the Reader: by default the newsletter, as
 *  the Reader's inbox brings one (category email). */
async function open(page: Page, html = HTML, category = 'email', last = 'See you next month.'): Promise<string> {
  await page.goto('/');
  const made = await page.request.post('/e2e/library', { data: { title: 'On reading slowly', author: 'Ana Example', html, category } });
  expect(made.ok()).toBe(true);
  const { id } = await made.json();
  await page.goto(`/#/reader/${id}`);
  await expect(page.locator('article .body')).toContainText(last);
  return id;
}

/** Select from the start of `from` to the end of `to` in the article (the first text node with each, `to` at or after
 *  `from`), and end the selection as a keyboard does (library.spec.ts's `highlight`). */
async function highlight(page: Page, from: string, to = from) {
  await page.locator('article .body').evaluate((body, [a, b]) => {
    const w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    let start: [Node, number] | null = null;
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const text = (n as Text).data;
      if (!start && text.includes(a)) start = [n, text.indexOf(a)];
      const end = start ? text.indexOf(b, n === start[0] ? start[1] : 0) : -1;
      if (start && end >= 0) return void getSelection()!.setBaseAndExtent(start[0], start[1], n, end + b.length);
    }
  }, [from, to]);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Shift+ArrowLeft');
}

/** Each cell's borders and padding, as the page draws them: [top, right, bottom, left] widths, then padding-left. */
const drawn = (cells: Locator) => cells.evaluateAll((all) => all.map((c) => {
  const s = getComputedStyle(c);
  return [s.borderTopWidth, s.borderRightWidth, s.borderBottomWidth, s.borderLeftWidth, s.paddingLeft].join(' ');
}));

test('a newsletter’s layout tables show no grid; the data table in it keeps its own', async ({ page }) => {
  await open(page);
  const body = page.locator('article .body');
  await expect(body.locator('table')).toHaveCount(7);
  await expect(body.locator('table[data-layout]')).toHaveCount(6); // all but the post's data table
  const layout = body.locator('table[data-layout] > tbody > tr > td');
  expect(new Set(await drawn(layout))).toEqual(new Set(['0px 0px 0px 0px 0px']));
  expect(await layout.evaluateAll((all) => all.map((c) => getComputedStyle(c).display))).not.toContain('table-cell');
  expect(await body.locator('table[data-layout]').evaluateAll((all) => all.map((t) => getComputedStyle(t).overflowX))).not.toContain('auto');

  const data = body.locator('table:not([data-layout])');
  await expect(data).toContainText('A pencil beside it');
  for (const cell of await drawn(data.locator('th, td'))) expect(cell).toMatch(/^1px 1px 1px 1px [1-9]/);
  expect(await data.evaluate((t) => [getComputedStyle(t).display, getComputedStyle(t.querySelector('td')!).display])).toEqual(['block', 'table-cell']);
});

test('a passage inside the layout, and one across two of its cells, are highlighted, and still there after a reload', async ({ page }) => {
  const id = await open(page);
  const saved = async () => ((await (await page.request.get(`/ui/api/reading/documents/${id}`)).json()).highlights as { content: string }[])
    .map((h) => h.content).sort();
  const painted = () => page.evaluate(() => [...((CSS.highlights.get('reader') as Highlight | undefined) ?? [])].map((r) => (r as Range).toString()).sort());
  await highlight(page, PASSAGE);
  await expect.poll(saved).toEqual([PASSAGE]);
  // From the author's cell into the date's: a block apart, so a space between them in the passage, none in the page's text.
  await highlight(page, 'Ana Example', 'Nov 2');
  await expect.poll(saved).toEqual([PASSAGE, 'Ana Example Nov 2'].sort());

  await page.reload();
  await expect(page.locator('article .body')).toContainText('See you next month.');
  await expect.poll(painted).toEqual([PASSAGE, 'Ana ExampleNov 2'].sort());
});

test('an article that isn’t a newsletter keeps its tables’ grid, a single row too: a web page’s code with line numbers', async ({ page }) => {
  const code = '<p>A function, as a web page shows it:</p><table><tbody><tr><td><pre>1\n2</pre></td>'
    + '<td><pre>def read():\n    return slowly</pre></td></tr></tbody></table><p>That is all.</p>';
  await open(page, code, 'article', 'That is all.');
  const body = page.locator('article .body');
  await expect(body.locator('table')).toHaveCount(1);
  await expect(body.locator('table[data-layout]')).toHaveCount(0);
  const cells = await drawn(body.locator('td'));
  expect(cells).toHaveLength(2);
  for (const cell of cells) expect(cell).toMatch(/^1px 1px 1px 1px [1-9]/);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('a newsletter reads at 360 px with nothing to scroll sideways, a word too long for it broken', async ({ page }) => {
    await open(page);
    await expect(page.locator('article .body')).toContainText(LONG);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    expect(await page.locator('.pane .scroll').evaluate((s) => s.scrollWidth <= s.clientWidth)).toBe(true);
    const body = page.locator('article .body');
    expect(await body.evaluate((b) => b.scrollWidth <= b.clientWidth)).toBe(true);
    await expect(body.locator('table[data-layout]')).toHaveCount(6);
    expect(await body.locator('table').evaluateAll((all) => all.every((t) => t.scrollWidth <= t.clientWidth))).toBe(true); // none scrolls on its own
  });
});
