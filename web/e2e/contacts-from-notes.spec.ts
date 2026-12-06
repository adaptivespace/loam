import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// contacts from notes. An agent logs what it read in a note; a contact it made says so, "From notes" finds it, and
// the entry's source opens the note in Knowledge. A name that could be two contacts waits in your Inbox until you
// add it to one. The vault is server.py's fake GitHub (tests/fake_vault.py, Personal's layout), as in knowledge.spec.ts.
const URL = 'https://github.test/owner/personal.git';
const NOTE = '📘 Knowledge/Concepts/Resulting.md';

test('a moment from a note: created by its agent, From notes, the source opens the note, and your Inbox settles an ambiguous name', async ({ page, playwright, baseURL }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  let vault: number | undefined;
  let agent: number | undefined;
  const contacts: string[] = [];
  try {
    const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
      kind: 'vault', name: 'Personal', permission: 'read', default_tags: ['personal'], interval_s: 300,
      config: { url: URL }, secret_refs: { token: 'TEST_VAULT_TOKEN' } } });
    expect(made.status()).toBe(201);
    vault = (await made.json()).id as number;
    expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
    await expect.poll(async () => (await page.request.get(`/ui/api/vaults/${vault}/notes/${NOTE.split('/').map(encodeURIComponent).join('/')}`)).status(),
      { timeout: 15_000 }).toBe(200);
    const { etag } = await (await page.request.get(`/ui/api/vaults/${vault}/notes/${NOTE.split('/').map(encodeURIComponent).join('/')}`)).json();

    for (const data of [{ name: 'Ana Novak', company: 'Example AG' }, { name: 'Ana Petrović' }]) {
      contacts.push((await (await page.request.post('/ui/api/contacts', { headers, data })).json()).id);
    }
    agent = ((await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-notes', scopes: ['read', 'write', 'contacts'], clearance: 'private', code: await freshCode() } })).json()) as { id: number }).id;
    const { token } = await (await page.request.post(`/ui/api/agents/${agent}/tokens`, { headers })).json();
    const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const moment = (data: Record<string, unknown>) => api.post('/api/v1/contacts/moments', { headers: { Authorization: `Bearer ${token}` },
      data: { tag: 'personal', source: { kind: 'note', vault_id: vault, path: NOTE, sha: etag }, ...data } });
    const sarah = await moment({ name: 'Sarah Chen', text: 'Recommended Thinking in Bets' });
    expect(sarah.status()).toBe(201);
    // the answer names no contact (ADR 0066): yours does
    contacts.push(((await (await page.request.get('/ui/api/contacts')).json()).contacts as { id: string; name: string }[]).find((c) => c.name === 'Sarah Chen')!.id);
    const ana = await moment({ name: 'Ana', text: 'Disagreed about resulting' }); // your owner decides, by default
    expect(ana.status()).toBe(202);
    // A note whose name has no space to break at: it wraps on a phone instead of pushing the page sideways.
    const long = `Daily/${'Meeting-notes-with-the-Lisbon-office-'.repeat(5)}end.md`;
    expect((await moment({ name: 'Sarah Chen', text: 'Asked about the Lisbon office', source: { kind: 'note', vault_id: vault, path: long, sha: etag } })).status()).toBe(201);
    await api.dispose();

    await page.goto('/#/inbox');
    // Your Inbox: the moment, where it was read, and each candidate with what tells it apart and its page.
    const ask = 'Is “Ana” Ana Novak or Ana Petrović?';
    const row = page.getByRole('list', { name: 'Inbox' }).locator(':scope > li').filter({ hasText: ask });
    await expect(row).toContainText('Disagreed about resulting');
    await expect(row.getByRole('link', { name: 'Resulting' })).toBeVisible();
    const candidates = row.getByRole('list', { name: 'Who “Ana” could be' }).getByRole('listitem');
    await expect(candidates).toHaveText([/Ana Novak\s+Example AG, no contact yet/, /Ana Petrović\s+no contact yet/]);
    await expect(candidates.first().getByRole('link', { name: 'Ana Novak' })).toHaveAttribute('href', `#/contacts/${contacts[0]}`);
    await expect(row.getByRole('group', { name: 'Decide about “Ana”' }).getByRole('button', { name: 'New contact' })).toBeVisible();
    // On a small phone the question and its candidates wrap: nothing scrolls sideways.
    await page.setViewportSize({ width: 360, height: 760 });
    await expect(row.getByRole('button', { name: 'Ignore', exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await page.setViewportSize({ width: 1440, height: 900 });
    await row.getByRole('button', { name: 'Add to…' }).click();
    await page.getByRole('dialog', { name: 'Add “Ana” to' }).getByRole('button', { name: /Ana Petrović/ }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Added to Ana Petrović' })).toBeVisible();
    await expect(row).toHaveCount(0);

    await page.goto('/#/contacts');
    await expect(page.getByRole('link', { name: /Sarah Chen/ })).toContainText('created by e2e-notes');
    const rows = page.locator('section.group a.row');
    await expect(rows).toHaveCount(3);
    // On a small phone a long note name wraps in the history: nothing scrolls sideways.
    await page.setViewportSize({ width: 360, height: 760 });
    await page.getByRole('link', { name: /Sarah Chen/ }).click();
    await expect(page.getByRole('region', { name: 'History' }).getByText(/^Meeting-notes/)).toBeVisible(); // a note not in loam: no link, and why
    const detail = page.locator('.detail > .scroll');
    expect(await detail.evaluate((s) => s.scrollWidth <= s.clientWidth)).toBe(true);
    await page.goBack();
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.getByRole('button', { name: 'From notes' }).click();
    await expect(rows).toHaveCount(2); // Sarah Chen, and Ana Petrović, who has an entry from the note now
    await page.getByRole('link', { name: /Ana Petrović/ }).click();
    const history = page.getByRole('region', { name: 'History' });
    await expect(history.getByText('Disagreed about resulting')).toBeVisible();
    await history.getByRole('link', { name: 'Resulting' }).click();
    await expect(page.getByRole('region', { name: 'Note' }).getByRole('heading', { name: 'Resulting', level: 1 })).toBeVisible();
  } finally {
    for (const r of (await (await page.request.get('/ui/api/contact-reviews')).json()).reviews as { id: number }[]) {
      await page.request.post(`/ui/api/contact-reviews/${r.id}`, { headers, data: { action: 'ignore' } });
    }
    for (const id of contacts) expect.soft((await page.request.delete(`/ui/api/contacts/${id}`, { headers })).ok()).toBe(true);
    if (agent) expect.soft((await page.request.delete(`/ui/api/agents/${agent}`, { headers })).ok()).toBe(true);
    if (vault) expect.soft((await page.request.delete(`/ui/api/integrations/${vault}`, { headers })).ok()).toBe(true);
  }
});
