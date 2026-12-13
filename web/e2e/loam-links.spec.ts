// A link to a page of loam opens in loam's own window, not a second one (lib/loamlinks): a highlight's passage links
// with target="_blank", and its link to loam goes to that page here, the link unchanged. A Ctrl- or Cmd-click on it
// still opens a tab of its own, as asked. The note editor's links: editor.spec.ts.
import { expect, test } from './fixtures';

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

test('a link to a page of loam in a passage opens here; a Ctrl- or Cmd-click opens it apart', async ({ page, context }) => {
  await page.goto('/');
  const origin = new URL(page.url()).origin;
  const content = `See [the highlights](${origin}/#/highlights) and [elsewhere](https://example.com/away).`;
  const book = (await (await page.request.post('/e2e/book', { data: { title: 'Links home', highlights: [{ content, location: 1 }] } })).json()).id as string;

  await page.goto(`/#/reader/${book}/highlights`);
  const passage = page.locator('.end-view .hls > li .passage');
  const home = passage.getByRole('link', { name: 'the highlights' });
  await expect(home).toHaveAttribute('target', '_blank'); // as it was: only the click is loam's
  await expect(passage.getByRole('link', { name: 'elsewhere' })).toHaveAttribute('target', '_blank');

  const [apart] = await Promise.all([context.waitForEvent('page'), home.click({ modifiers: ['ControlOrMeta'] })]);
  await apart.close();
  await expect(page).toHaveURL(new RegExp(`#/reader/${book}/highlights$`));

  await home.click();
  await expect(page).toHaveURL(`${origin}/#/highlights`);
  await expect(page.locator('aside .item').filter({ hasText: 'Links home' })).toBeVisible();
  expect(context.pages()).toEqual([page]);
});
