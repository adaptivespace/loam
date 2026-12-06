// A message an agent logged on a contact opens in a reader-like view (#/messages/<id>), not on its account's
// Settings page; Back returns to the contact. A search hit opens the same view. Desktop and 360 px. The message comes
// from server.py's fake Mattermost: a direct message from you, synced by a read-only shared account.
import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

const WORD = 'quinceharvest';

async function linked(page: Page, playwright: import('@playwright/test').PlaywrightWorkerArgs['playwright'], baseURL: string) {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made: { account?: number; agent?: number; contact?: string } = {};
  expect((await page.request.post('/e2e/mattermost/dm', { data: { text: `Lunch on Friday? The ${WORD} is ready.\n\nAna` } })).ok()).toBe(true);
  const acct = await page.request.post('/ui/api/accounts', { headers, data: { code: await freshCode(), connector: 'mattermost', name: 'e2e-messages', type: 'shared',
    ceiling: 'read', config: { url: 'https://mattermost.test' }, secret_refs: { token: 'TEST_MATTERMOST_TOKEN' } } });
  expect(acct.status()).toBe(201);
  made.account = (await acct.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${made.account}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/accounts/${made.account}`, { headers, data: { enabled: true } })).status()).toBe(200);
  expect((await page.request.post(`/ui/api/integrations/${made.account}/sync`, { headers })).status()).toBe(202);
  let id = 0;
  await expect.poll(async () => {
    const list = await (await page.request.get(`/ui/api/accounts/${made.account}/messages`)).json();
    id = (list.messages ?? []).find((m: { content: { snippet: string } }) => m.content.snippet.includes(WORD))?.id ?? 0;
    return id;
  }, { timeout: 15_000 }).toBeGreaterThan(0);
  made.agent = ((await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-messages', scopes: ['read', 'write', 'contacts'], clearance: 'private', code: await freshCode() } })).json()) as { id: number }).id;
  // a read grant on the account: an agent links only a message it may read
  expect((await page.request.patch(`/ui/api/agents/${made.agent}`, { headers, data: { grants: [{ account_id: made.account, level: 'read' }] } })).status()).toBe(200);
  const { token } = await (await page.request.post(`/ui/api/agents/${made.agent}/tokens`, { headers })).json();
  const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const moment = await api.post('/api/v1/contacts/moments', { headers: { Authorization: `Bearer ${token}` },
    data: { name: 'Ana Messages', text: 'Proposed lunch on Friday', tag: 'work', source: { kind: 'message', id } } });
  expect(moment.status()).toBe(201);
  // the answer names no contact (ADR 0066): yours does
  made.contact = ((await (await page.request.get('/ui/api/contacts')).json()).contacts as { id: string; name: string }[]).find((c) => c.name === 'Ana Messages')!.id;
  await api.dispose();
  const cleanup = async () => {
    const h = await writeHeaders(page);
    if (made.contact) await page.request.delete(`/ui/api/contacts/${made.contact}`, { headers: h });
    if (made.agent) await page.request.delete(`/ui/api/agents/${made.agent}`, { headers: h });
    if (made.account) await page.request.delete(`/ui/api/accounts/${made.account}`, { headers: h });
  };
  return { id, contact: made.contact, cleanup };
}

async function opensFromTheContact(page: Page, id: number, contact: string) {
  await page.goto(`/#/contacts/${contact}`);
  await page.getByRole('region', { name: 'History' }).getByRole('link', { name: 'a message' }).click();
  await expect(page).toHaveURL(new RegExp(`#/messages/${id}$`));
  const article = page.getByRole('article');
  await expect(article.getByRole('paragraph').filter({ hasText: `Lunch on Friday? The ${WORD} is ready.` })).toBeVisible();
  await expect(article.getByText('From', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '‹ Back' }).click();
  await expect(page).toHaveURL(new RegExp(`#/contacts/${contact}$`));
}

/** A message longer than the screen, served as /ui/api/messages/<id> would, wheeled down to its last line: the page
 *  itself never scrolls, so the message view must. On a phone (`tabbar`) its last line clears the tab bar. */
async function scrollsToItsEnd(page: Page, { tabbar }: { tabbar: boolean }) {
  const body = Array.from({ length: 60 }, (_, i) => `Paragraph ${i + 1} of a long letter, long enough to wrap on a phone.`).join('\n\n');
  await page.route((url) => url.pathname === '/ui/api/messages/990001', (r) => r.fulfill({ json: {
    id: 990001, account_id: 1, account: 'e2e-long', channel: null, resource: 'Direct', from: 'ana@example.org', to: ['you@example.org'],
    cc: [], date: '2026-11-01T10:00:00Z', provenance: 'known', trust: 'From someone you know.', attachments: [],
    content: { subject: 'A long letter', snippet: 'Paragraph 1', body, truncated: false }, kept: false, gone: false } }));
  await page.goto('/#/messages/990001');
  const last = page.getByRole('article').getByText('Paragraph 60 of a long letter');
  await expect(last).toBeAttached();
  await expect(last).not.toBeInViewport();
  await page.getByRole('heading', { name: 'A long letter' }).hover();
  for (let i = 0; i < 10; i++) await page.mouse.wheel(0, 1500);
  await expect(last).toBeInViewport();
  await expect(page.getByRole('button', { name: '‹ Back' })).not.toBeInViewport();
  if (tabbar) {
    const nav = page.locator('nav.tabbar');
    await expect(nav).toBeVisible();
    const [text, bar] = [(await last.boundingBox())!, (await nav.boundingBox())!];
    expect(text.y + text.height).toBeLessThanOrEqual(bar.y);
  }
}

test('a contact’s message opens in the message view, Back returns to the contact, and search opens it there too', async ({ page, playwright, baseURL }) => {
  const { id, contact, cleanup } = await linked(page, playwright, baseURL!);
  try {
    await opensFromTheContact(page, id, contact);
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByRole('combobox', { name: 'Search' }).fill(WORD); // by name: the contact's "Tags" field is a combobox too
    await page.getByRole('option', { name: new RegExp(WORD) }).first().click();
    await expect(page).toHaveURL(new RegExp(`#/messages/${id}$`));
    await expect(page.getByRole('article').getByRole('paragraph').filter({ hasText: `Lunch on Friday? The ${WORD} is ready.` })).toBeVisible();
    await expect(page.locator('nav').getByRole('link', { name: 'Message' })).toHaveCount(0); // never in a bar or a theme's tabs
  } finally {
    await cleanup();
  }
});

test('a long message scrolls to its last line', ({ page }) => scrollsToItsEnd(page, { tabbar: false }));

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the message view at 360 px, with no sideways scroll', async ({ page, playwright, baseURL }) => {
    const { id, contact, cleanup } = await linked(page, playwright, baseURL!);
    try {
      await opensFromTheContact(page, id, contact);
      await page.goto(`/#/messages/${id}`);
      await expect(page.getByRole('article').getByRole('paragraph').filter({ hasText: `Lunch on Friday? The ${WORD} is ready.` })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      expect((await page.getByRole('button', { name: '‹ Back' }).boundingBox())!.x).toBeGreaterThan(0); // the view's padding, not the screen's edge
    } finally {
      await cleanup();
    }
  });

  test('a long message scrolls to its last line, above the tab bar', ({ page }) => scrollsToItsEnd(page, { tabbar: true }));
});
