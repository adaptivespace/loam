// A public link to a Reader article and its highlighted passages. Share from the article and from a highlight, open
// each in a fresh browser with no cookies (the article, the passage, never the note; no cookie set, no CSP violation), see
// both in Settings → Shared links, revoke one and then all: a reload answers "doesn’t work" (404).
// A note of a vault loam only reads, shared from Knowledge: the same page, the note's text alone (no frontmatter,
// path, vault or link to another note), the Share box saying it's a copy; listed in Settings → Shared links and revoked.
// An image of the vault in Markdown's form is on the page as an embedded one is; a comment after ```a`b, which is
// no fence, is not.
import type { Browser } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { watchCsp, writeHeaders } from './helpers';

const SLOW = '01ke2eslow00000000000000a1';
// One transparent pixel: an image by its bytes, as a vault's attachments are checked.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
// And another, grey: another file, so another copy.
const GREY = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

/** A stranger's browser: nothing of yours, not even the stored login. */
async function stranger(browser: Browser) {
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await context.newPage();
  return { context, page, csp: watchCsp(page) };
}

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  const html = '<h1>On slow reading</h1><p>The first rule is to choose. You cannot read everything slowly, and you should not try.</p>'
    + '<p>Most of what arrives deserves a glance and a <em>decision</em>.</p>';
  const doc = { id: SLOW, title: 'On slow reading', html, location: 'new', category: 'article', author: 'Ana Example', site_name: 'example.org',
    source_url: `https://example.org/${SLOW}`, saved_at: new Date().toISOString() };
  const highlight = { id: '01ke2ehigh00000000000000h1', document_id: SLOW, content: 'The first rule is to choose.', notes: 'made in Reader' };
  expect((await page.request.post('/e2e/reader', { data: { documents: [doc], highlights: [highlight] } })).ok()).toBe(true);
});

test.afterEach(async ({ page }) => {
  const h = await writeHeaders(page);
  const shares = await page.request.delete('/ui/api/shares', { headers: h });
  expect.soft(shares.ok(), `cleanup: DELETE shares: ${shares.status()}`).toBe(true);
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE the library: ${res.status()}`).toBe(true);
});

test('share an article and a highlight, open them without a login, revoke one and then all', async ({ page, browser }) => {
  await page.goto(`/#/reader/${SLOW}`);
  const article = page.locator('article');
  await expect(article.locator('.body')).toBeVisible();
  await article.locator('.meta').getByRole('button', { name: 'Share' }).click();
  const link = await article.getByLabel('Link to this article').inputValue();
  expect(link).toMatch(/^http:\/\/localhost:\d+\/s\/[A-Za-z0-9_-]{43}$/);
  await page.locator('.pane').getByRole('button', { name: 'Highlights', exact: true }).click(); // the highlights view
  const mine = page.locator('.end-view .hls li').filter({ hasText: 'The first rule is to choose.' });
  await mine.getByRole('button', { name: 'The first rule is to choose.' }).click(); // its drawer
  await mine.getByRole('button', { name: 'Share' }).click();
  const atPassage = await mine.getByLabel('Link to this passage').inputValue();
  expect(atPassage).toMatch(/\/s\/[A-Za-z0-9_-]{43}#h-[0-9a-f]{12}$/);

  const them = await stranger(browser);
  const res = await them.page.goto(link);
  expect(res?.status()).toBe(200);
  expect(res?.headers()['set-cookie']).toBeUndefined();
  expect(res?.headers()['content-security-policy']).toContain("default-src 'none'");
  await expect(them.page.getByRole('heading', { name: 'On slow reading', level: 1 })).toBeVisible();
  await expect(them.page.getByText('Ana Example · example.org')).toBeVisible();
  await expect(them.page.getByText('You cannot read everything slowly')).toBeVisible();
  await expect(them.page.locator('#highlights blockquote')).toHaveText(['The first rule is to choose.']);
  await expect(them.page.getByText('made in Reader')).toHaveCount(0); // the note never
  await expect(them.page.locator('script')).toHaveCount(0);
  const paper = () => them.page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const light = await paper();
  await them.page.getByRole('checkbox', { name: 'Switch between light and dark' }).focus(); // the switch, bottom right, by keyboard
  await them.page.keyboard.press('Space');
  expect(await paper()).not.toBe(light);
  await them.page.locator('label.toggle').click(); // and back, by the button you see
  expect(await paper()).toBe(light);
  expect(await them.context.cookies()).toEqual([]);

  const passage = await stranger(browser);
  await passage.page.goto(atPassage);
  await expect(passage.page.locator(`.body mark#${atPassage.split('#')[1]}`)).toBeInViewport(); // marked in the text

  await page.goto('/#/settings/links');
  const rows = page.getByRole('row').filter({ hasText: 'On slow reading' });
  await expect(rows).toHaveCount(2);
  await expect(rows.locator('td:nth-child(4)')).toHaveText(['1', '1']); // Views: each opened once
  await rows.first().getByRole('button', { name: /Revoke/ }).click(); // the newest: the passage's link
  await expect(rows).toHaveCount(1);
  const gone = await passage.page.reload();
  expect(gone?.status()).toBe(404);
  await expect(passage.page.getByRole('heading', { name: 'This link doesn’t work' })).toBeVisible();
  expect((await them.page.reload())?.status()).toBe(200);

  await page.getByRole('button', { name: 'Revoke all' }).click();
  await page.getByRole('button', { name: 'Revoke all' }).click(); // "Revoke all 1?"
  await expect(page.getByText('Nothing shared.')).toBeVisible();
  expect((await them.page.reload())?.status()).toBe(404);

  expect([...them.csp, ...passage.csp], 'CSP violations on the shared page').toEqual([]);
  await them.context.close();
  await passage.context.close();
});

test('share a note from Knowledge: its text alone on the same page, a copy, listed and revoked in Settings', async ({ page, browser }) => {
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Journal', permission: 'read_write', default_tags: ['personal'], interval_s: 300,
    config: { url: 'https://github.test/owner/personal.git' }, secret_refs: { token: 'TEST_VAULT_TOKEN' } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  const path = '📘 Knowledge/Concepts/Shared result.md';
  try {
    expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
    await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.map((v: { note_count: number }) => v.note_count),
      { timeout: 15_000 }).toEqual([6]);
    // A note with a frontmatter, links, comments and two images pasted into it, one embedded and one in Markdown's form
    // beside a web image, with an embed in its alt that must leave no address there: the images' names have
    // spaces, so the app's address for each (fileUrl, encoded) is what the server must read back (notes.embedded, decoded).
    const paste = async (buffer: Buffer) => {
      const pasted = await page.request.post(`/ui/api/vaults/${vault}/files`, { headers, multipart: { file: { name: 'dot.png', mimeType: 'image/png', buffer } } });
      expect(pasted.status()).toBe(201);
      const at = ((await pasted.json()) as { path: string }).path;
      expect(at).toMatch(/^Attachments\/Pasted image \d+( \d+)?\.png$/);
      return at;
    };
    const image = await paste(PNG), grey = await paste(GREY);
    const body = '---\ntitle: Shared result\ntype: concept\ntags: [decisions, poker]\nsources: [Thinking in Bets]\ncreated: 2026-09-01\n---\n'
      + `Judging a decision by its outcome. See [[Resulting]] and [[People/Ana Novak|Ana]].%%a private aside%%\n\n<p style="color: red">Styled</p>\n\n![[${image.slice('Attachments/'.length)}|A dot]]\n\n`
      + `![A grey ![[${image.slice('Attachments/'.length)}]]dot](${grey.split('/').map(encodeURIComponent).join('/')}) ![A web image](https://example.org/w.png)\n\n`
      + '```a`b\n%%a second aside%%\n';
    expect((await page.request.put(`/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`, { headers, data: { body } })).status()).toBe(201);
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { permission: 'read' } })).status()).toBe(200);

    // A vault loam only reads: its note is shared all the same (sharing only reads it).
    await page.goto(`/#/knowledge/${vault}/n/${encodeURIComponent(path)}`);
    const note = page.getByRole('region', { name: 'Note' });
    await expect(note.getByRole('heading', { name: 'Shared result', level: 1 })).toBeVisible();
    await note.getByRole('toolbar', { name: 'Note' }).getByRole('button', { name: 'Share' }).click();
    const link = await note.getByLabel('Link to this note').inputValue();
    expect(link).toMatch(/^http:\/\/localhost:\d+\/s\/[A-Za-z0-9_-]{43}$/);
    await expect(note.getByText('A copy of the note as it is now: a later edit doesn’t change it.')).toBeVisible();

    const them = await stranger(browser);
    const res = await them.page.goto(link);
    expect(res?.status()).toBe(200);
    expect(res?.headers()['set-cookie']).toBeUndefined();
    await expect(them.page.getByRole('heading', { name: 'Shared result', level: 1 })).toBeVisible();
    await expect(them.page.locator('.body')).toContainText('Judging a decision by its outcome. See Resulting and Ana.');
    await expect(them.page.locator('.body a, script')).toHaveCount(0); // wikilinks are text
    // The vault's two images, each from the link's own copy, under its token: loaded; the web's left out, and nothing
    // else of loam's addresses.
    const imgs = them.page.locator('.body img');
    await expect(imgs).toHaveCount(2);
    const srcs = new Set<string | null>();
    for (const [i, alt] of ['A dot', 'A grey dot'].entries()) {
      const img = imgs.nth(i);
      await expect(img).toHaveAttribute('alt', alt);
      srcs.add(await img.getAttribute('src'));
      await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth)).toBe(1);
    }
    expect(srcs.size).toBe(2);
    for (const src of srcs) expect(src).toMatch(new RegExp(`^${new URL(link).pathname}/i/[0-9a-f]{32}$`));
    await expect(them.page.locator('.body')).toContainText('```a`b');
    // A style attribute is left out before the page parses the note: no CSP violation on the owner's page
    // (cspGuard) when it renders and shares it, nor here.
    await expect(them.page.locator('.body')).toContainText('Styled');
    await expect(them.page.locator('.body [style]')).toHaveCount(0);
    const text = await them.page.locator('body').innerText();
    for (const leak of ['#decisions', 'poker', 'Thinking in Bets', 'concept', 'Journal', '📘', 'Concepts/', '2026-09-01', 'private aside', 'second aside', 'Pasted image'])
      expect(text).not.toContain(leak); // its frontmatter, vault, path, comments, the images' names
    expect(await them.page.content()).not.toMatch(/\/ui\/api|Pasted|vault\.invalid|example\.org/);
    expect(await them.context.cookies()).toEqual([]);

    await page.goto('/#/settings/links');
    const row = page.getByRole('row').filter({ hasText: 'Shared result' });
    await expect(row).toContainText('· note');
    await expect(row.locator('td:nth-child(4)')).toHaveText('1');
    await row.getByRole('button', { name: /Revoke/ }).click();
    await expect(row).toHaveCount(0);
    expect((await them.page.reload())?.status()).toBe(404);
    expect(them.csp, 'CSP violations on the shared page').toEqual([]);
    await them.context.close();
  } finally {
    await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { permission: 'read_write' } });
    await page.request.delete(`/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`, { headers });
    expect.soft((await page.request.delete(`/ui/api/integrations/${vault}`, { headers })).ok()).toBe(true);
  }
});
