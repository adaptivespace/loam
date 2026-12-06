// Your Inbox is the one place for everything that waits for you. A message the gateway held waits under Approve,
// in plain words with exactly what would go out, and is discarded there; a send refused for a level, which only the
// agent was told of before, is a Problem, with what it tried, why, and the way to its rights, dismissed for good (on the server, so everywhere).
// No key alone sends it: a goes to Send. Beside work to plan, the chips filter by kind with their counts, and the sidebar's count covers all of it. At 1280
// and at 360 px, with nothing scrolling sideways. Each test removes its agents, their accounts and what they left.
import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

const rows = (page: Page) => page.getByRole('list', { name: 'Inbox' }).locator(':scope > li');
const PLAN = 'E2E inbox kinds: reply to Sam';

type Made = { held: number; cleanup: () => Promise<void> };

/** Two agents, each with its own mail account, at `standard`. The writer may write only: its mail to someone not on its
 *  allowlist is held. The reader reads all your goals, which are restricted: its mail to anyone but you is refused. */
async function seed(page: Page): Promise<Made> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made: { agents: number[]; accounts: number[] } = { agents: [], accounts: [] };
  const cleanup = async () => {
    for (const d of (await (await page.request.get('/ui/api/outbox')).json()).drafts as { id: number }[]) {
      await page.request.post(`/ui/api/outbox/${d.id}/discard`, { headers, data: {} });
    }
    for (const id of made.accounts) expect.soft((await page.request.delete(`/ui/api/accounts/${id}`, { headers })).ok(), `cleanup: account ${id}`).toBe(true);
    for (const id of made.agents) expect.soft((await page.request.delete(`/ui/api/agents/${id}`, { headers })).ok(), `cleanup: agent ${id}`).toBe(true);
    expect.soft((await page.request.delete('/e2e/unplanned')).ok()).toBe(true);
  };
  try {
    const sender = async (name: string, scopes: string[]) => {
      const agent = await (await page.request.post('/ui/api/agents', { headers, data: { name, scopes } })).json();
      made.agents.push(agent.id);
      const r = await page.request.post('/ui/api/accounts', { headers, data: { code: await freshCode(), connector: 'imap-smtp', name: `${name}@`,
        type: 'agent', agent_id: agent.id, level: 'standard', config: { imap_host: 'imap.example.org' },
        secret_refs: { imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' } } });
      expect(r.status(), await r.text()).toBe(201);
      const account = (await r.json()).id as number;
      made.accounts.push(account);
      expect((await page.request.patch(`/ui/api/accounts/${account}`, { headers, data: { enabled: true } })).ok()).toBe(true);
      expect((await page.request.patch(`/ui/api/agents/${agent.id}`, { headers, data: { grants: [{ account_id: account, level: 'send' }] } })).ok()).toBe(true);
      const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
      return (to: string, body: string) => page.request.post('/api/v1/send', { headers: { Authorization: `Bearer ${token}` },
        data: { account_id: account, to: [to], subject: 'Saturday', body } });
    };
    const writer = await sender('e2e-kinds-writer', ['write']);
    const reader = await sender('e2e-kinds-reader', ['read', 'write']);
    const held = await writer('sam@example.org', 'Hi Sam, Saturday at 10\u200B works.'); // a zero-width space, shown as its code
    expect(held.status(), await held.text()).toBe(202);
    const refused = await reader('ana@example.org', 'The numbers are in.');
    expect(refused.status()).toBe(403);
    expect((await refused.json()).error.code).toBe('level');
    expect((await page.request.post('/e2e/unplanned', { data: { source: 'mail', key: 'e2e-kinds', title: PLAN, tags: ['personal'] } })).ok()).toBe(true);
    return { held: (await held.json()).id, cleanup };
  } catch (e) {
    await cleanup();
    throw e;
  }
}

for (const [label, viewport] of [['1280 px', { width: 1280, height: 900 }], ['360 px', { width: 360, height: 780 }]] as const) {
  test.describe(label, () => {
    test.use(viewport.width === 360 ? { viewport, hasTouch: true, isMobile: true } : { viewport });

    test(`approve, a problem and work to plan wait together, filtered by kind (${label})`, async ({ page }) => {
      const phone = viewport.width === 360;
      const made = await seed(page);
      try {
        await page.goto('/#/inbox');
        await expect(page.getByText('1 to approve · 1 problem · 1 to plan · agents never see your Inbox')).toBeVisible();
        if (!phone) await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: /Inbox/ })).toContainText('3');
        await expect(rows(page)).toHaveCount(3);

        // Approve, first: who wants what, in a sentence, then exactly what would go out.
        const held = rows(page).filter({ hasText: 'wants to send' });
        await expect(rows(page).first()).toContainText('wants to send');
        await expect(held.locator('.kind')).toHaveText('Approve');
        await expect(held).toContainText('e2e-kinds-writer wants to send an email to sam@example.org');
        await expect(held.getByText('Saturday', { exact: true })).toBeVisible();
        // Its hidden characters as codes, the raw one nowhere.
        await expect(held.getByText('Hi Sam, Saturday at 10⟨U+200B⟩ works.')).toBeVisible();
        expect(await held.locator('.decision').textContent()).not.toContain('\u200B');
        await expect(held).toContainText('Send sends exactly this, from e2e-kinds-writer@; Discard drops it.');
        await expect(held).toContainText('Waiting because not on e2e-kinds-writer\'s allowlist: sam@example.org');
        await expect(held.getByRole('link', { name: 'What e2e-kinds-writer can do' })).toHaveAttribute('href', /#\/settings\/agents\/\d+\/rights$/);
        // Never faint: it's what goes out as you.
        await expect(held.getByRole('button', { name: 'Send' })).not.toHaveCSS('border-top-color', 'rgba(0, 0, 0, 0)');

        // A problem: the send refused for a level, in words, with the way to the agent's rights.
        const problem = rows(page).filter({ hasText: 'tried to send' });
        await expect(rows(page).nth(1)).toContainText('tried to send');
        await expect(problem.locator('.kind')).toHaveText('Refused');
        await expect(problem).toContainText('e2e-kinds-reader tried to send a message to ana@example.org');
        await expect(problem).toContainText('e2e-kinds-reader read all goals, so it can only send to you');
        await expect(problem).toContainText('Nothing was sent.');
        await expect(problem.getByRole('link', { name: 'Change what e2e-kinds-reader can do…' })).toHaveAttribute('href', /#\/settings\/agents\/\d+\/access$/);
        await expect(rows(page).nth(2)).toContainText(PLAN);
        if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

        // The chips, each with its count; Problems shows the one problem.
        const show = page.getByRole('group', { name: 'Show' });
        await expect(show.getByRole('button')).toHaveText(['All 3', 'Approve 1', 'Problems 1', 'To plan 1']);
        await show.getByRole('button', { name: /^Problems/ }).click();
        await expect(rows(page)).toHaveCount(1);
        await problem.getByRole('button', { name: 'Dismiss' }).click();
        await expect(page.getByRole('status').filter({ hasText: 'Dismissed' })).toBeVisible();
        const listed = (await (await page.request.get('/ui/api/refusals')).json()).refusals as { agent: string }[];
        expect(listed.filter((r) => r.agent === 'e2e-kinds-reader')).toEqual([]); // loam's, not this browser's
        await expect(rows(page)).toHaveCount(2); // one kind left in the chips' place: all of it
        await expect(show).toBeVisible();
        await show.getByRole('button', { name: /^All/ }).click();

        if (phone) {
          await held.getByRole('button', { name: 'Discard' }).tap();
        } else {
          // The keys: no key alone sends. k up to the held row focuses the row itself, never Send: a stray Enter sends
          // nothing. a only goes to Send (Enter or a click there would send); x discards.
          await rows(page).nth(1).getByRole('button', { name: 'Today' }).focus();
          await page.keyboard.press('k');
          await expect(held.getByRole('group', { name: 'e2e-kinds-writer wants to send an email to sam@example.org', exact: true })).toBeFocused();
          await expect(page.getByText('a Go to Send · x Discard')).toBeVisible();
          await page.keyboard.press('Enter');
          await page.keyboard.press('a');
          await expect(held.getByRole('button', { name: 'Send' })).toBeFocused();
          await expect(rows(page)).toHaveCount(2);
          expect((await (await page.request.get('/ui/api/outbox')).json()).drafts).toHaveLength(1); // still held: nothing sent
          await page.keyboard.press('x');
        }
        await expect(page.getByRole('status').filter({ hasText: 'Discarded: nothing was sent' })).toBeVisible();
        await expect(rows(page)).toHaveCount(1);
        await expect(page.getByRole('group', { name: 'Show' })).toHaveCount(0); // one kind left
        await expect(page.getByText('1 to plan · agents never see your Inbox')).toBeVisible();
        if (!phone) await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: /Inbox/ })).toContainText('1');
        expect((await (await page.request.get('/ui/api/outbox')).json()).drafts).toEqual([]);

        // Dismissed stays dismissed.
        await page.reload();
        await expect(rows(page)).toHaveCount(1);
      } finally {
        await made.cleanup();
      }
    });
  });
}
