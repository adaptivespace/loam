// The Reader's Sources, where every way in is added and managed, each add form in the pane beside the list, Cancel or
// Esc putting the pane back as it was: save a web page, from Save a page, from
// the bookmarklet (run on a fixture page) or Android's Share (the manifest's share_target), those two filling the form in for
// you to Save, never saving by a link alone (ADR 0028); follow a feed by a site's address, see its documents
// arrive, filter the Inbox by it, and rename it, pause it and unfollow it in its pane; newsletters by sender, renamed and
// unsubscribed from. Desktop and 360 px. Pages and feeds come from server.py's fake public web (/e2e/web), behind loam's
// public-address guard as in production; newsletters' issues from /e2e/library. After each test the feeds, the library
// (with what you made of its newsletters) and the fake web go back as they were, so the other specs find the Reader as
// they expect it.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { themeTabs, writeHeaders } from './helpers';

const ARTICLE = 'https://news.example/p/cafe';
const WORDS = 'The café on the corner opens on Monday';
const SOURCES = '/#/reader/sources';

test.afterEach(async ({ page }) => {
  const feeds = await (await page.request.get('/ui/api/reading/feeds')).json();
  for (const f of feeds.feeds ?? []) {
    const res = await page.request.delete(`/ui/api/reading/feeds/${f.id}`, { headers: await writeHeaders(page) });
    expect.soft(res.status(), `cleanup: DELETE feed ${f.id}`).toBe(204);
  }
  for (const path of ['/e2e/library', '/e2e/web']) {
    const res = await page.request.delete(path);
    expect.soft(res.ok(), `cleanup: DELETE ${path}: ${res.status()}`).toBe(true);
  }
});

const sourcesList = (page: Page) => page.locator('aside.list');
const pane = (page: Page) => page.getByRole('region', { name: 'Source' });
const saveForm = (page: Page) => page.getByRole('form', { name: 'Save a web page' });

async function saveFromSources(page: Page) {
  await page.goto('/#/reader');
  await page.getByRole('button', { name: 'Sources' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources$/);
  await page.getByRole('button', { name: 'Save a page' }).click();
  await page.getByLabel('Address of a web page to save').fill(ARTICLE);
  await saveForm(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Saved to your library')).toBeVisible();
  await expect(page.locator('article').getByText(WORDS).first()).toBeVisible();
  await expect(page).toHaveURL(/#\/reader\/[0-9a-z]{20,40}$/);
}

/** news.example's feed followed by the site's address, in its pane; its first fetch runs in the background. */
async function follow(page: Page) {
  await page.goto(SOURCES);
  await page.getByRole('button', { name: 'Follow a feed' }).click();
  await page.getByLabel('Feed or site address').fill('https://news.example/');
  await page.getByRole('form', { name: 'Follow a feed' }).getByRole('button', { name: 'Follow', exact: true }).click();
  await expect(page.getByText(/^Following Café Feed/)).toBeVisible();
  await expect(page).toHaveURL(/#\/reader\/sources\/feed\/\d+$/);
}

async function followByTheSite(page: Page) {
  await follow(page);
  await expect(pane(page).getByRole('heading', { name: 'Café Feed' })).toBeVisible();
  await expect(pane(page).getByText('https://news.example/feed.xml')).toBeVisible();
  // Its first fetch runs in the background: its latest entries arrive, and its pane says so when they do.
  await expect(pane(page).getByText(/^3 documents · fetched /)).toBeVisible({ timeout: 15_000 });
}

async function newsletter(page: Page, title: string, hours: number, unsubscribe?: object) {
  const saved_at = new Date(Date.now() - hours * 3600_000).toISOString();
  const res = await page.request.post('/e2e/library', { data: {
    title, html: `<p>${title}: this week’s essays.</p>`, author: 'The Weekly Letter', site_name: 'weekly.example', category: 'email',
    message_id: `sha256:${title}`, sender: 'letters@weekly.example', saved_at, ...(unsubscribe ? { unsubscribe } : {}),
  } });
  expect(res.ok()).toBe(true);
}

test('the Reader has two tabs, Inbox and Sources, in its address', async ({ page }) => {
  await page.goto('/#/reader');
  const tabs = page.getByRole('group', { name: 'Reader' });
  await expect(tabs.getByRole('button', { name: 'Unread' })).toHaveAttribute('aria-pressed', 'true');
  await tabs.getByRole('button', { name: 'Sources' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources$/);
  await expect(sourcesList(page).getByRole('heading', { name: 'Newsletters' })).toBeVisible();
  await expect(sourcesList(page).getByRole('heading', { name: 'Feeds' })).toBeVisible();
  await expect(sourcesList(page).getByRole('link', { name: /Saved pages/ })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('group', { name: 'Reader' }).getByRole('button', { name: 'Sources' })).toHaveAttribute('aria-pressed', 'true');
  await page.goBack();
  await expect(page).toHaveURL(/#\/reader$/);
  await expect(page.getByLabel('Address of a web page to save')).toHaveCount(0); // the Inbox has no Save box now
});

test('the Reader’s +: a menu of the Sources tab’s add choices, by mouse and by keys; Check mail below it only with an inbox', async ({ page }) => {
  await page.goto('/#/reader');
  const overlay = page.getByRole('group', { name: 'Quick actions' });
  const add = overlay.getByRole('button', { name: 'Add' });
  const menu = page.getByRole('menu', { name: 'Add' });
  await expect(add).toHaveAttribute('aria-haspopup', 'menu');
  await expect(overlay.getByRole('button', { name: 'Check mail' })).toHaveCount(0); // no inbox set up here
  await add.click();
  await expect(add).toHaveAttribute('aria-expanded', 'true');
  await expect(menu.getByRole('menuitem')).toHaveText(['Save a page', 'Follow a feed', 'Get a newsletter']);
  await menu.getByRole('menuitem', { name: 'Follow a feed' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\?add=feed$/);
  await expect(menu).toHaveCount(0);
  await expect(page.getByLabel('Feed or site address')).toBeFocused(); // the form took the focus, as it does on arriving
  // From the keyboard: ↓ opens it on the first item, ↑ ↓ move round, Esc closes it back onto the +, Enter follows one.
  await add.focus();
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('menuitem', { name: 'Save a page' })).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(menu.getByRole('menuitem', { name: 'Get a newsletter' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(add).toBeFocused();
  await expect(page).toHaveURL(/\?add=feed$/); // Esc closed the menu only
  await page.keyboard.press('Enter');
  await expect(menu.getByRole('menuitem', { name: 'Save a page' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#\/reader\/sources\?add=page$/);
  await expect(saveForm(page)).toBeVisible();
  // A click elsewhere closes it.
  await add.click();
  await expect(menu).toBeVisible();
  await page.mouse.click(400, 300);
  await expect(menu).toHaveCount(0);
  // On a phone with a source's pane open: the form takes the pane, the source under it, back on Cancel, the focus on the +.
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto(`${SOURCES}/pages`);
  await expect(pane(page)).toBeVisible();
  await add.click();
  await menu.getByRole('menuitem', { name: 'Save a page' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\/pages\?add=page$/);
  await expect(page.getByLabel('Address of a web page to save')).toBeVisible();
  await expect(page.getByLabel('Address of a web page to save')).toBeFocused();
  await expect(pane(page)).toBeHidden();
  await page.getByRole('region', { name: 'Save a page' }).getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\/pages$/);
  await expect(pane(page).getByRole('heading', { name: 'Saved pages' })).toBeVisible();
  await expect(add).toBeFocused();
});

test('an add form opens in the pane, the list beside it; Esc or Cancel puts the pane back and the focus where it was', async ({ page }) => {
  await page.goto(`${SOURCES}/pages`);
  await expect(pane(page).getByRole('heading', { name: 'Saved pages' })).toBeVisible();
  const choice = sourcesList(page).getByRole('button', { name: 'Follow a feed' });
  await choice.click();
  await expect(page).toHaveURL(/#\/reader\/sources\/pages\?add=feed$/);
  const form = page.getByRole('region', { name: 'Follow a feed' });
  await expect(form.getByRole('heading', { name: 'Follow a feed' })).toBeVisible();
  await expect(form.getByLabel('Feed or site address')).toBeFocused();
  await expect(choice).toHaveAttribute('aria-expanded', 'true');
  await expect(pane(page)).toBeHidden(); // the form in its place
  await expect(sourcesList(page).getByRole('link', { name: /Saved pages/ })).toBeVisible(); // the list beside it
  await expect(sourcesList(page).getByRole('link', { name: /Saved pages/ })).not.toHaveAttribute('aria-current', /.+/);
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/reader\/sources\/pages$/);
  await expect(pane(page).getByRole('heading', { name: 'Saved pages' })).toBeVisible();
  await expect(form).toHaveCount(0);
  await expect(choice).toBeFocused();
  // A row followed in the list meanwhile closes it too, the focus staying on the row.
  await choice.click();
  await sourcesList(page).getByRole('link', { name: /Saved pages/ }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\/pages$/);
  await expect(form).toHaveCount(0);
  await expect(sourcesList(page).getByRole('link', { name: /Saved pages/ })).toBeFocused();
  // The saved pages' own Save a page: Cancel goes back onto it.
  await pane(page).getByRole('button', { name: 'Save a page' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\/pages\?add=page$/);
  await page.getByRole('region', { name: 'Save a page' }).getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\/pages$/);
  await expect(pane(page).getByRole('button', { name: 'Save a page' })).toBeFocused();
});

test('save a web page from Sources; a second save is the same document; one loam never fetches is refused', async ({ page }) => {
  await saveFromSources(page);
  const article = page.locator('article');
  await expect(article.getByText('Ana Novak').first()).toBeVisible();
  await expect(article.getByText('Privacy')).toHaveCount(0); // the page's footer isn't its text

  await page.goto(`${SOURCES}?add=page`);
  await page.getByLabel('Address of a web page to save').fill(`${ARTICLE}#comments`);
  await saveForm(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Already in your library')).toBeVisible();
  await expect(page.locator('aside').getByRole('link', { name: /The café opens/ })).toHaveCount(1); // one copy in the Inbox

  await page.goto(`${SOURCES}?add=page`);
  await page.getByLabel('Address of a web page to save').fill('http://127.0.0.1/ui/api/me');
  await saveForm(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText("loam doesn't fetch that: not a public address")).toBeVisible(); // loopback: never fetched

  await page.goto(SOURCES);
  await sourcesList(page).getByRole('link', { name: /Saved pages/ }).click();
  await expect(pane(page).getByText('1 saved, from the Reader or the bookmarklet')).toBeVisible();
  await expect(pane(page).getByRole('link', { name: /The café opens/ })).toBeVisible();
});

test('the bookmarklet opens Save a page with the page it’s clicked on, and Save keeps it', async ({ page, context, baseURL }) => {
  await page.goto(`${SOURCES}?add=page`);
  const link = page.getByRole('link', { name: 'Save to loam' });
  const code = (await link.getAttribute('href'))!;
  expect(code).toBe(`javascript:void(window.open("${baseURL}/#/reader/save?url="+encodeURIComponent(location.href)))`);

  // A fixture page at the article's address, in the browser; loam fetches the same address from the fake web.
  await context.route(ARTICLE, (route) => route.fulfill({ contentType: 'text/html', body: '<html><head><title>The café opens</title></head><body><p>Hello</p></body></html>' }));
  const fixture = await context.newPage();
  await fixture.goto(ARTICLE);
  const opened = context.waitForEvent('page');
  await fixture.evaluate((js) => new Function(js)(), decodeURIComponent(code.replace(/^javascript:/, '')));
  const loam = await opened;
  const field = loam.getByLabel('Address of a web page to save');
  await expect(field).toHaveValue(ARTICLE);
  // A browser brings the tab window.open makes to the front; headless Chromium leaves it behind the fixture's, where no
  // element is focused (document.hasFocus() is false), whatever has the focus inside it.
  await loam.bringToFront();
  await expect(field).toBeFocused();
  await expect(loam).toHaveURL(/#\/reader\/sources\?add=page&url=/);
  await expect(loam.getByRole('region', { name: 'Save a page' }).getByLabel('Address of a web page to save')).toBeVisible(); // in the pane, the list beside it
  await expect(sourcesList(loam).getByRole('heading', { name: 'Feeds' })).toBeVisible();
  expect((await (await loam.request.get('/ui/api/reading/documents')).json()).documents).toEqual([]); // nothing saved by the link alone
  await loam.keyboard.press('Enter');
  await expect(loam.locator('article').getByText(WORDS).first()).toBeVisible();
  await expect(loam).toHaveURL(/#\/reader\/[0-9a-z]{20,40}$/);
});

test('follow a feed by a site’s address, filter the Inbox by it, and rename, pause and unfollow it in its pane', async ({ page }) => {
  await saveFromSources(page); // a document from elsewhere, which the filter leaves out
  await followByTheSite(page);
  await expect(pane(page).getByRole('link', { name: /Feed issue 0/ })).toBeVisible(); // what it brought in, in its pane

  await page.goto('/#/reader');
  const list = page.locator('aside');
  await expect(list.getByRole('link', { name: /Feed issue 0/ }).locator('.place.feed')).toHaveText('Café Feed');
  await page.getByLabel('Show one feed’s documents').selectOption({ label: 'From Café Feed' });
  await expect(list.getByRole('link', { name: /Feed issue/ })).toHaveCount(3);
  await expect(list.getByRole('link', { name: /The café opens/ })).toHaveCount(0);
  await list.getByRole('link', { name: /Feed issue 1/ }).click(); // an article opens from the feed's list
  await expect(page.locator('article').getByText(WORDS).first()).toBeVisible();
  await page.getByLabel('Show one feed’s documents').selectOption({ label: 'All documents' });
  await expect(list.getByRole('link', { name: /The café opens/ })).toHaveCount(1);

  await page.goto(SOURCES);
  await sourcesList(page).getByRole('link', { name: /Café Feed/ }).click();
  await pane(page).getByRole('button', { name: 'Rename' }).click();
  await pane(page).getByLabel('Name of Café Feed').fill('Coffee feed');
  await pane(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(pane(page).getByRole('heading', { name: 'Coffee feed' })).toBeVisible();
  await expect(sourcesList(page).getByRole('link', { name: /Coffee feed/ })).toBeVisible();
  await pane(page).getByRole('button', { name: 'Pause' }).click();
  await expect(sourcesList(page).getByRole('link', { name: /Coffee feed/ })).toContainText('Paused');
  await expect(pane(page).getByRole('button', { name: 'Resume' })).toBeVisible();

  await page.goto('/#/reader');
  await expect(page.locator('aside').getByRole('link', { name: /Feed issue 0/ }).locator('.place.feed')).toHaveText('Coffee feed');

  await page.goto(SOURCES);
  await sourcesList(page).getByRole('link', { name: /Coffee feed/ }).click();
  await pane(page).getByRole('button', { name: 'Unfollow' }).click();
  await pane(page).getByRole('button', { name: 'Unfollow' }).click(); // it asks first
  await expect(page.getByText(/^Stopped following Coffee feed/)).toBeVisible();
  await expect(page).toHaveURL(/#\/reader\/sources$/);
  await expect(sourcesList(page).getByText('You don’t follow any feeds yet.')).toBeVisible();
  await page.goto('/#/reader');
  await expect(page.locator('aside').getByRole('link', { name: /Feed issue/ })).toHaveCount(3); // its documents stay
});

/** Followed, then straight to the Inbox, in the same page (a hash change: the Reader isn't loaded again): what the first
 *  fetch brings in shows there when it lands. */
async function followAndLeave(page: Page) {
  await follow(page);
  await page.goto('/#/reader');
  await expect(page.getByRole('link', { name: /Feed issue 0/ })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('link', { name: /Feed issue/ })).toHaveCount(3);
}

test('a feed followed and left at once: its first fetch shows in the Inbox when it lands', async ({ page }) => {
  await followAndLeave(page);
});

test('a newsletter is listed by sender, renamed there and in the Inbox, and unsubscribed from by its link', async ({ page, context }) => {
  await newsletter(page, 'Issue 11', 30);
  await newsletter(page, 'Issue 12', 5, { https: 'https://weekly.example/leave?u=42', mailto: null, one_click: false });
  await page.goto(SOURCES);
  const row = sourcesList(page).getByRole('link', { name: /The Weekly Letter/ });
  await expect(row).toContainText('2 unread');
  await row.click();
  await expect(page).toHaveURL(/#\/reader\/sources\/newsletter\/letters%40weekly\.example$/);
  await expect(pane(page).getByText('letters@weekly.example')).toBeVisible();
  await expect(pane(page).getByRole('link', { name: /Issue 12/ })).toBeVisible();
  await expect(pane(page).getByRole('link', { name: /Issue 11/ })).toBeVisible();

  await pane(page).getByRole('button', { name: 'Rename' }).click();
  await pane(page).getByLabel('Name of The Weekly Letter').fill('Weekly');
  await pane(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(pane(page).getByRole('heading', { name: 'Weekly', exact: true })).toBeVisible();
  await page.goto('/#/reader');
  await expect(page.locator('aside').getByRole('link', { name: /Issue 12/ })).toContainText('Weekly');

  await page.goto(SOURCES);
  await sourcesList(page).getByRole('link', { name: /Weekly/ }).click();
  await expect(pane(page).getByText('Opens the sender’s unsubscribe page.')).toBeVisible();
  await context.route('https://weekly.example/**', (route) => route.fulfill({ contentType: 'text/html', body: '<p>Unsubscribe?</p>' }));
  // A real link (a popup opened after a request is blocked by browsers), to the sender's page: yours to open, loam sends nothing.
  const leave = pane(page).getByRole('link', { name: 'Unsubscribe' });
  await expect(leave).toHaveAttribute('href', 'https://weekly.example/leave?u=42');
  await expect(leave).toHaveAttribute('rel', 'noopener noreferrer');
  const opened = context.waitForEvent('page');
  await leave.click();
  expect((await opened).url()).toBe('https://weekly.example/leave?u=42');
  await page.bringToFront();
  await pane(page).getByRole('button', { name: 'Yes, mark it' }).click();
  await expect(pane(page).getByText(/^You unsubscribed by its link on /)).toBeVisible();
  await expect(sourcesList(page).getByRole('link', { name: /Weekly/ })).toContainText('Unsubscribed');
  await pane(page).getByRole('button', { name: 'Subscribed again' }).click();
  await expect(pane(page).getByRole('link', { name: 'Unsubscribe' })).toBeVisible();
});

test('a feed that doesn’t exist goes back to the list; One-Click that fails offers the sender’s page, opening nothing itself', async ({ page, context }) => {
  await page.goto(`${SOURCES}/feed/987654`);
  await expect(page).toHaveURL(/#\/reader\/sources$/);

  await newsletter(page, 'Issue 12', 5, { https: 'https://leave.invalid/u/42', mailto: null, one_click: true });
  await page.reload(); // the list as it is now, with that newsletter
  await sourcesList(page).getByRole('link', { name: /The Weekly Letter/ }).click();
  await expect(pane(page).getByText('loam asks leave.invalid to remove you, in one click.')).toBeVisible();
  let popups = 0;
  context.on('page', () => popups++);
  await pane(page).getByRole('button', { name: 'Unsubscribe' }).click();
  const instead = pane(page).getByRole('link', { name: 'Unsubscribe at the sender’s' });
  await expect(instead).toHaveAttribute('href', 'https://leave.invalid/u/42');
  await expect(pane(page).getByRole('status')).toContainText(/One-Click didn.t work/);
  expect(popups).toBe(0); // nothing opened on its own
  await expect(sourcesList(page).getByRole('link', { name: /The Weekly Letter/ })).not.toContainText('Unsubscribed'); // nothing recorded
});

test('Get a newsletter gives the Reader’s address, or says where to set a mailbox up', async ({ page }) => {
  await page.goto(SOURCES);
  // No mailbox, whatever another spec left: 404 when there's none already.
  const gone = await page.request.delete('/ui/api/reading/inbox', { headers: await writeHeaders(page) });
  expect([204, 404]).toContain(gone.status());
  await page.reload();
  await page.getByRole('button', { name: 'Get a newsletter' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources\?add=newsletter$/);
  await expect(page.getByRole('link', { name: 'set one up in the Reader’s settings' })).toBeVisible(); // this server's Reader has no mailbox
  // No field: its heading takes the focus, so Esc closes it.
  await expect(page.getByRole('region', { name: 'Get a newsletter' }).getByRole('heading', { name: 'Get a newsletter' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/reader\/sources$/);
  await expect(page.getByRole('button', { name: 'Get a newsletter' })).toBeFocused();
  await page.getByRole('button', { name: 'Get a newsletter' }).click();
  await page.getByRole('button', { name: 'Get a newsletter' }).click(); // again: closed
  await expect(page).toHaveURL(/#\/reader\/sources$/);
  await page.getByRole('button', { name: 'Get a newsletter' }).click();
  await page.getByRole('region', { name: 'Get a newsletter' }).getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/#\/reader\/sources$/);
  await expect(page.getByRole('button', { name: 'Get a newsletter' })).toBeFocused();
});

// an article opened from a source's pane goes back to that pane, by its link ("‹ <the newsletter's name>"), on a
// desktop too, and by Esc in its highlights view; it stays in the Reader. Back there, by either or by Back, its
// row has the focus, as Highlights' Documents' has.
for (const [device, use] of [['desktop', {}], ['360 px', { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true }]] as const) {
  test.describe(device, () => {
    test.use(use);
    test('an issue opened from its newsletter’s pane goes back to that pane, its row focused', async ({ page }) => {
      await newsletter(page, 'Issue 12', 5);
      await page.goto(`${SOURCES}/newsletter/letters%40weekly.example`);
      await pane(page).getByRole('link', { name: /Issue 12/ }).click();
      await expect(page).toHaveURL(/#\/reader\/[0-9a-z]{20,40}\?from=sources\/newsletter\/letters%40weekly\.example$/);
      await expect(page.locator('article').getByText('Issue 12: this week’s essays.')).toBeVisible();
      await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Reader', exact: true })).toHaveAttribute('aria-current', 'page');
      const back = page.getByRole('region', { name: 'Article' }).locator('a.back');
      await expect(back).toHaveText('‹ The Weekly Letter');
      await back.click();
      await expect(page).toHaveURL(/#\/reader\/sources\/newsletter\/letters%40weekly\.example$/);
      await expect(pane(page).getByRole('heading', { name: 'The Weekly Letter' })).toBeVisible();
      await expect(pane(page).getByRole('link', { name: /Issue 12/ })).toBeFocused();

      await pane(page).getByRole('link', { name: /Issue 12/ }).click();
      await page.getByRole('region', { name: 'Article' }).getByRole('button', { name: 'Highlights', exact: true }).click(); // its highlights view
      await expect(page).toHaveURL(/\/highlights\?from=sources\/newsletter\/letters%40weekly\.example$/);
      await expect(page.locator('.end-view').getByRole('heading', { level: 2 })).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(page).toHaveURL(/#\/reader\/sources\/newsletter\/letters%40weekly\.example$/);
      await expect(pane(page).getByRole('link', { name: /Issue 12/ })).toBeFocused();

      await pane(page).getByRole('link', { name: /Issue 12/ }).click();
      await expect(page.locator('article').getByText('Issue 12: this week’s essays.')).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(/#\/reader\/sources\/newsletter\/letters%40weekly\.example$/);
      await expect(pane(page).getByRole('link', { name: /Issue 12/ })).toBeFocused();
    });
  });
}

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('save a page and follow a feed at 360 px, the list and a source one at a time, with no sideways scroll', async ({ page }) => {
    await saveFromSources(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await followByTheSite(page);
    // The pane takes the screen beside the list's strip (docs/UI.md rule 9).
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeHidden();
    await expect(page.getByRole('button', { name: /^Reader: show the list/ })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await expect(pane(page).locator('a.back')).toHaveCount(0); // the strip is the way to the list (docs/UI.md rule 9)
    await page.getByRole('button', { name: /^Reader: show the list/ }).tap();
    await expect(sourcesList(page).getByRole('link', { name: /Saved pages/ })).toBeVisible();
    await expect(pane(page)).toBeHidden();
    // An add button in the widened list: its form takes the screen; Cancel shows the feed again, the focus on its heading,
    // the button folded away with the list.
    await sourcesList(page).getByRole('button', { name: 'Follow a feed' }).click();
    await expect(page.getByLabel('Feed or site address')).toBeFocused();
    await page.getByRole('region', { name: 'Follow a feed' }).getByRole('button', { name: 'Cancel' }).click();
    await expect(page).toHaveURL(/#\/reader\/sources\/feed\/\d+$/);
    await expect(pane(page).getByRole('heading', { name: 'Café Feed' })).toBeFocused();
    await page.getByRole('button', { name: /^Reader: show the list/ }).tap();
    // Save a page from the saved pages' pane: its form takes the screen, beside the list's strip, as the pane did.
    await sourcesList(page).getByRole('link', { name: /Saved pages/ }).click();
    await pane(page).getByRole('button', { name: 'Save a page' }).click();
    await expect(page).toHaveURL(/#\/reader\/sources\/pages\?add=page$/);
    await expect(page.getByLabel('Address of a web page to save')).toBeVisible();
    await expect(pane(page)).toBeHidden();
    await expect(page.getByRole('button', { name: /^Reader: show the list/ })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await page.goto('/#/reader');
    await page.getByLabel('Show one feed’s documents').selectOption({ label: 'From Café Feed' });
    await expect(page.getByRole('link', { name: /Feed issue/ })).toHaveCount(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  });

  test('a feed followed and left at once at 360 px: its first fetch shows in the Inbox when it lands', async ({ page }) => {
    await followAndLeave(page);
  });

  // Android's Share opens the manifest's share_target with the link in `text`, as Chrome sends it: Save a page,
  // filled in, and Save shows the article.
  const SHARED = `/reader/save?title=Caf%C3%A9&text=${encodeURIComponent(`Look: ${ARTICLE}`)}`;
  async function saveShared(page: Page) {
    await expect(page.getByLabel('Address of a web page to save')).toHaveValue(ARTICLE);
    await saveForm(page).getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.locator('article').getByText(WORDS).first()).toBeVisible();
    await expect(page).toHaveURL(/\/#\/reader\/[0-9a-z]{20,40}$/);
  }

  test('Android’s Share opens Save a page with the address from its text, and Save shows the article', async ({ page }) => {
    await page.goto(SHARED);
    await saveShared(page);
  });

  test.describe('in the installed app, its service worker in place', () => {
    test.use({ serviceWorkers: 'allow' });

    test('Android’s Share while logged out: the login, then Save a page with the shared address', async ({ page, loam: { owner } }) => {
      await page.goto('/');
      await page.evaluate(async () => void (await navigator.serviceWorker.ready)); // the Share's page load goes through it
      await page.context().clearCookies(); // as an expiry would, keeping the worker's session for its other specs
      await page.goto(SHARED);
      expect(await page.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true);
      await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
      await page.getByLabel('Username').fill(owner.username);
      await page.getByLabel('Password').fill(owner.password);
      await page.getByRole('button', { name: 'Lost your phone? Use a recovery code' }).click();
      await page.getByLabel('Recovery code').fill(owner.codes[8]); // no other spec uses it (session.spec.ts takes [9])
      await page.getByRole('button', { name: 'Log in' }).click();
      await saveShared(page);
    });
  });
});
