import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// links across two vaults, as Obsidian's URIs. Two vaults of this spec's own on server.py's fake GitHub: Home
// (Personal's layout, which loam writes) and Office (a work vault loam only reads, so its note shows in the reading
// view), whose meeting note links into Home. The test connects both and leaves nothing connected.
const HOME = 'https://github.test/owner/home.git';
const OFFICE = 'https://github.test/work-account/Office.git';
const PRICING = 'Meetings/Pricing.md';
const RESULTING = '📘 Knowledge/Concepts/Resulting.md';
const DECISIONS = '📘 Knowledge/Mental Models/Decision log.md';

const at = (vault: number, path: string) => `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;
const href = (vault: number, path: string) => `/#/knowledge/${vault}/n/${encodeURIComponent(path)}`;
const read = async (page: Page, vault: number, path: string): Promise<{ body: string; etag: string }> => (await page.request.get(at(vault, path))).json();

async function connect(page: Page, headers: Record<string, string>, name: string, url: string, token: string, tag: string, notes: number): Promise<number> {
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name, permission: 'read_write', default_tags: [tag], interval_s: 3600,
    config: { url, hidden_paths: ['🏃🏽‍♀️ Personal/'], obsidian_vault: name }, secret_refs: { token } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
    { timeout: 15_000 }).toBeGreaterThanOrEqual(notes);
  return vault;
}

test('a link into the other vault opens there, is a backlink there, and [[office: writes one as Obsidian’s URI', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const vaults: number[] = [];
  let before: string | null = null;
  try {
    const home = await connect(page, headers, 'Home', HOME, 'TEST_HOME_VAULT_TOKEN', 'personal', 5);
    vaults.push(home);
    const office = await connect(page, headers, 'Office', OFFICE, 'TEST_OFFICE_VAULT_TOKEN', 'work', 1);
    vaults.push(office);
    expect((await page.request.patch(`/ui/api/integrations/${office}`, { headers, data: { permission: 'read' } })).status()).toBe(200); // its reading view
    before = (await read(page, home, RESULTING)).body;

    // Office's note: the link into Home is a link into loam, with Home's tag colour; one to a note Home doesn't have
    // opens Obsidian.
    await page.goto(href(office, PRICING));
    const pane = page.getByRole('region', { name: 'Note' });
    const into = pane.locator('.body a.across', { hasText: 'the decision log' });
    await expect(into).toHaveAttribute('href', `#/knowledge/${home}/n/${encodeURIComponent(DECISIONS)}`);
    await expect(into).toHaveAttribute('data-badge', /^[a-z]+$/);
    await expect(pane.locator('.body a.across', { hasText: 'a draft' })).toHaveAttribute('href', 'obsidian://open?vault=Home&file=Not%20written%20yet');
    const never = pane.locator('.body a', { hasText: 'never' }); // Obsidian's other actions (here: replace a note) stay dead
    await expect(never).toHaveCount(1);
    await expect(never).not.toHaveAttribute('href', /.*/);
    await into.click();
    await expect(pane.getByRole('heading', { name: 'Decision log', level: 1 })).toBeVisible();
    // Home's note lists Office's among its backlinks, marked with its vault.
    await expect(pane.locator('.backlinks li', { hasText: 'Pricing review' }).locator('.vault')).toHaveText('Work');

    // In Home's editor, `[[office:` (Office's name in Obsidian, any case) offers Office's notes, and the one chosen is a
    // Markdown link with Obsidian's URI, never a wikilink Obsidian couldn't resolve.
    await page.goto(href(home, RESULTING));
    const editor = pane.getByRole('textbox', { name: 'The note' });
    await expect(editor).toBeVisible();
    await editor.locator('.cm-line').nth(1).click(); // the blank line after its first paragraph, then back: that paragraph's end
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.type(' and [[office:Pri');
    await page.getByRole('option', { name: /office:Pricing review/ }).click();
    await page.keyboard.type(', ![[Office:Pri'); // an embed's `![[` too: a link, never an embed
    await page.getByRole('option', { name: /Office:Pricing review/ }).click();
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    const body = (await read(page, home, RESULTING)).body;
    const link = '[Pricing review](obsidian://open?vault=Office&file=Meetings%2FPricing)';
    expect(body).toContain(`[[Decision log#Why]]. and ${link}, ${link}\n`);
    expect(body).not.toMatch(/\[\[office|!\[Pricing|/i);

    // Office's note now has Home's among its backlinks.
    await page.goto(href(office, PRICING));
    await expect(pane.locator('.backlinks li', { hasText: 'Resulting' }).locator('.vault')).toHaveText('Personal');
  } finally {
    if (before !== null && vaults[0]) {
      const now = await read(page, vaults[0], RESULTING);
      if (now.body !== before) await page.request.put(at(vaults[0], RESULTING), { headers, data: { body: before, etag: now.etag } });
    }
    for (const v of vaults) expect.soft((await page.request.delete(`/ui/api/integrations/${v}`, { headers })).ok()).toBe(true);
  }
});
