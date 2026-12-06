import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// a vault grant is part of an agent's definition, on its Access tab: read, or read and write, a private vault
// restricting it, said before you save; the vault's page lists who can reach it. The vault is server.py's fake GitHub.
for (const phone of [false, true]) test(`grant an agent a vault on its Access tab${phone ? ' at 390 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Personal', permission: 'read_write', default_tags: ['personal'], interval_s: 300,
    config: { url: 'https://github.test/owner/personal.git', hidden_paths: ['🏃🏽‍♀️ Personal/'] }, secret_refs: { token: 'TEST_VAULT_TOKEN' } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id;
  let agent: { id: number } | undefined;
  try {
    expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
    await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults[0]?.note_count, { timeout: 15_000 }).toBe(5);
    agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-curator', scopes: ['write'] } })).json()) as { id: number };

    await page.goto(`/#/settings/agents/${agent.id}/access`);
    const access = page.getByLabel('Access to Personal');
    await expect(access).toHaveValue('');
    await access.selectOption('write');
    await expect(page.getByText(/reads Personal, a restricted vault\. A run that has read any of it sends only to you/)).toBeVisible();
    await expect(page.getByText('Reads and writes the notes in Personal')).toBeVisible();
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByRole('status').getByText(/^Saved as version/)).toBeVisible(); // saved: a reload before could cancel it
    await page.reload();
    await expect(page.getByLabel('Access to Personal')).toHaveValue('write');
    if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

    await page.goto(`/#/settings/sources/${vault}`);
    await expect(page.locator('dl.vault')).toContainText('e2e-curator (read and write)');
  } finally {
    if (agent) expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok()).toBe(true);
    expect.soft((await page.request.delete(`/ui/api/integrations/${vault}`, { headers })).ok()).toBe(true);
  }
});
