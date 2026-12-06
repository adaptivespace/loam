import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// Log lists: the latest 20, newest first, and Show older for the next 20 while there are more. The gateway's
// log, on Settings → Approval rules and on an agent's Runs tab, holds 45 refusals of one agent: its only account is
// switched off, so each send is refused and logged. Desktop and a 360 px phone.

const SENDS = 45;

async function refusals(page: Page, name: string): Promise<{ agent: number; cleanup: () => Promise<void> }> {
  const headers = await writeHeaders(page);
  const agent = await (await page.request.post('/ui/api/agents', { headers, data: { name, scopes: ['write'] } })).json();
  const account = await (await page.request.post('/ui/api/accounts', { headers, data: { code: await freshCode(),
    connector: 'imap-smtp', name: `${name}@`, type: 'agent', agent_id: agent.id, config: { imap_host: 'imap.example.org' },
    secret_refs: { imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' } } })).json();
  const cleanup = async () => {
    expect.soft((await page.request.delete(`/ui/api/accounts/${account.id}`, { headers })).ok(), `cleanup: DELETE account ${account.id}`).toBe(true);
    expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok(), `cleanup: DELETE agent ${agent.id}`).toBe(true);
  };
  try {
    expect((await page.request.patch(`/ui/api/agents/${agent.id}`, { headers, data: { grants: [{ account_id: account.id, level: 'send' }] } })).ok()).toBe(true);
    const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
    for (let i = 0; i < SENDS; i++) {
      const res = await page.request.post('/api/v1/send', { headers: { Authorization: `Bearer ${token}` },
        data: { account_id: account.id, to: [`r${i}@example.org`], subject: 'Hi', body: 'Hello' } });
      expect(res.status()).toBe(403); // channel_disabled: refused, and logged
    }
  } catch (e) {
    await cleanup();
    throw e;
  }
  return { agent: agent.id, cleanup };
}

const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

async function pages(page: Page, rows: ReturnType<Page['locator']>, older: ReturnType<Page['locator']>, name: string) {
  await expect(rows).toHaveCount(20);
  await expect(rows.first()).toContainText(`r${SENDS - 1}@example.org`); // newest first
  await older.click();
  await expect(rows).toHaveCount(40);
  await expect(rows.nth(20)).toContainText(`r${SENDS - 21}@example.org`); // the next 20, below: none twice, none skipped
  expect(await sideways(page), name).toBeLessThanOrEqual(0);
}

for (const [label, viewport] of [['desktop', { width: 1440, height: 900 }], ['360 px', { width: 360, height: 740 }]] as const) {
  test.describe(label, () => {
    test.use({ viewport });

    test(`the gateway's log shows 20, then Show older 40, on Approvals and an agent's Runs tab (${label})`, async ({ page }) => {
      const { agent, cleanup } = await refusals(page, `e2e-logs-${viewport.width}`);
      try {
        await page.goto('/#/settings/approvals');
        const log = page.getByRole('region', { name: 'Gateway log' });
        await pages(page, log.locator('tbody tr'), log.getByRole('button', { name: 'Show older' }), 'Approvals');

        await page.goto(`/#/settings/agents/${agent}/runs`);
        const messages = page.getByRole('region', { name: 'Messages' });
        const older = messages.getByRole('button', { name: 'Show older' });
        await pages(page, messages.getByRole('listitem'), older, 'Runs');
        await older.click();
        await expect(messages.getByRole('listitem')).toHaveCount(SENDS);
        await expect(older).toHaveCount(0); // no more: no button
      } finally {
        await cleanup();
      }
    });
  });
}
