// The Reader's own mailbox, set in the Reader’s settings against the pytest suite's mail host (server.py's /e2e/imap).
// loam counts it first and asks; once confirmed, the newsletter is in the Reader and gone from the mailbox. At 360 px
// too. After each test the inbox, the mail and the library go, so the other specs find the Reader as they expect it.
import type { Page } from '@playwright/test';
import { enterCode, expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const HTML = '<h1>Our new café</h1><p>It opens on Monday.</p><script>document.title = "pwned"</script><p>See you there.</p>';

test.afterEach(async ({ page }) => {
  const inbox = await page.request.delete('/ui/api/reading/inbox', { headers: await writeHeaders(page) });
  expect.soft([204, 404], `cleanup: DELETE the inbox: ${inbox.status()}`).toContain(inbox.status());
  for (const path of ['/e2e/imap', '/e2e/library']) {
    const res = await page.request.delete(path);
    expect.soft(res.ok(), `cleanup: DELETE ${path}: ${res.status()}`).toBe(true);
  }
});

async function setUpAndConfirm(page: Page) {
  await page.goto('/');
  expect((await page.request.post('/e2e/imap/mail', { data: { subject: 'Our new café', html: HTML } })).ok()).toBe(true);
  const host = await (await page.request.get('/e2e/imap')).json();
  await page.goto('/#/reader/settings');
  await expect(page.getByRole('heading', { name: 'Reader settings', level: 1 })).toBeVisible();
  await page.getByLabel('IMAP server').fill('localhost');
  await page.getByLabel('IMAP port').fill(String(host.port));
  await page.getByLabel('User').fill(host.user);
  await expect(page.getByLabel('Folder')).toHaveValue('INBOX');
  await page.getByLabel('Secret imap_password').fill('E2E_READER_INBOX_PASSWORD');
  await page.getByRole('button', { name: 'Set up' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  // Counted, not touched: loam asks first.
  await expect(page.getByText('1 mail will be imported and deleted.')).toBeVisible();
  expect((await (await page.request.get('/e2e/imap')).json()).mails).toBe(1);
  await page.getByRole('button', { name: 'Import and delete them' }).click();
  await expect(page.getByText('Each mail becomes a document in your Reader, then is deleted from the mailbox.')).toBeVisible();
  await expect.poll(async () => (await (await page.request.get('/e2e/imap')).json()).mails).toBe(0);
}

test('set up the Reader’s inbox, confirm, and a newsletter arrives in the Reader', async ({ page }) => {
  await setUpAndConfirm(page);
  const test = await page.request.post('/ui/api/reading/inbox/test', { headers: await writeHeaders(page) });
  expect((await test.json()).checks[0].message).toBe('Signed in as reader@example.org: 0 mails in INBOX');

  await page.goto('/#/reader');
  await expect(page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'Check mail' })).toBeVisible(); // the overlay's
  await page.locator('aside').getByRole('link', { name: /Our new café/ }).click();
  const article = page.locator('article');
  await expect(article.getByText('It opens on Monday.')).toBeVisible();
  await expect(article.getByText('Café News')).toBeVisible();
  expect(await page.title()).not.toBe('pwned');
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('set up the Reader’s inbox, confirm, and a newsletter arrives, at 360 px', async ({ page }) => {
    await setUpAndConfirm(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await page.goto('/#/reader');
    await page.getByRole('link', { name: /Our new café/ }).click();
    await expect(page.locator('article').getByText('It opens on Monday.')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  });
});
