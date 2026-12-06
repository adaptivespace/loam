import { enterCode, expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// ADR 0066: an agent's clearance, on its Access tab. A new agent is restricted; what it reads is listed
// with each level, one above its clearance said so and kept from saving; raising the clearance takes the 6-digit code,
// and so does lowering it. The vault is server.py's fake GitHub, made private (with the code) for the test.
for (const phone of [false, true]) test(`an agent's clearance on its Access tab${phone ? ' at 390 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Diary', permission: 'read', default_tags: ['personal'], interval_s: 300,
    config: { url: 'https://github.test/owner/personal.git', level: 'private' }, secret_refs: { token: 'TEST_VAULT_TOKEN' } } });
  expect(made.status(), await made.text()).toBe(201);
  const vault = (await made.json()).id;
  let agent: { id: number } | undefined;
  try {
    agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-clear', scopes: ['write'] } })).json()) as { id: number };
    await page.goto(`/#/settings/agents/${agent.id}/access`);
    const clearance = page.getByRole('radiogroup', { name: 'Clearance' });
    await expect(clearance.getByRole('radio', { name: 'restricted' })).toBeChecked(); // a new agent's

    await page.getByLabel('Access to Diary').selectOption('read');
    const reads = page.getByRole('list', { name: 'What it reads' });
    await expect(reads).toContainText('Diary, a vault: private · above its clearance: it reads nothing there');
    await expect(page.getByRole('region', { name: 'Unsaved changes' })).toContainText('Diary, a vault is private, above e2e-clear’s clearance (restricted)');
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();

    await clearance.getByRole('radio', { name: 'private' }).check();
    await expect(reads).not.toContainText('above its clearance');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await enterCode(page); // up takes the code
    await expect(page.getByRole('status').getByText(/^Saved as version 2/)).toBeVisible();
    await page.reload();
    await expect(page.getByRole('radiogroup', { name: 'Clearance' }).getByRole('radio', { name: 'private' })).toBeChecked();
    expect((await (await page.request.get(`/ui/api/agents/${agent.id}`)).json()).clearance).toBe('private');

    await page.getByLabel('Access to Diary').selectOption('');
    await page.getByRole('radiogroup', { name: 'Clearance' }).getByRole('radio', { name: 'standard' }).check();
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await enterCode(page); // and down too
    await expect(page.getByRole('status').getByText(/^Saved as version 3/)).toBeVisible();
    if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    if (agent) expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok()).toBe(true);
    expect.soft((await page.request.delete(`/ui/api/integrations/${vault}`, { headers })).ok()).toBe(true);
  }
});
