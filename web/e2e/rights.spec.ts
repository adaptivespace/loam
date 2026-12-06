// An agent's rights: a new agent starts in What it can do's flow, from a job, at the narrowest each job needs; the
// preview says what it will see, change and send before Save, marks what's wider, and asks for the 6-digit code there,
// with why, when the server will; once saved, the same summary is its rights at a glance, and Change what it can do
// narrows them again without a code. By keyboard where the owner would use one, on a desktop and at 360 px.
import type { Page } from '@playwright/test';
import { enterCode, expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(() => innerWidth));

for (const phone of [false, true]) test(`What it can do: a new agent from its jobs, the preview, the code before Save, then its rights at a glance${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  const name = phone ? 'e2e-rights-phone' : 'e2e-rights';
  await page.goto('/#/settings/agents');
  const headers = await writeHeaders(page);
  try {
    await page.getByRole('region', { name: 'Agents' }).getByRole('link', { name: 'New agent' }).click();
    await expect(page.getByRole('heading', { name: 'What should it help with?' })).toBeVisible(); // a new agent starts in the flow
    await expect(page.getByRole('region', { name: 'Unsaved changes' })).toHaveCount(0); // the flow has its own Save

    // Step 1, by keyboard: Next wants a name first; then two jobs.
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByText('It needs a name first.')).toBeVisible();
    await expect(page.getByLabel('Name', { exact: true })).toBeFocused();
    await page.keyboard.type(name);
    for (const job of ['Plan my days and weeks', 'Look after my contacts']) {
      await page.getByRole('checkbox', { name: new RegExp(`^${job}`) }).focus();
      await page.keyboard.press('Space');
    }
    await page.getByRole('button', { name: 'Next' }).focus();
    await page.keyboard.press('Enter');

    // Step 2: what the jobs suggest, as plain choices; a choice wider than that is marked.
    await expect(page.getByRole('heading', { name: 'Here’s what that needs' })).toBeFocused();
    await expect(page.getByRole('combobox', { name: 'Your goals' })).toHaveValue('all'); // contacts come only with all your goals
    await expect(page.getByRole('combobox', { name: 'Your contacts' })).toHaveValue('on');
    const calendar = page.getByRole('combobox', { name: /^Your calendars/ });
    await expect(calendar).toHaveValue('none');
    await expect(calendar.locator('option')).toHaveText(['Can’t change your calendars', 'Can add and change events (wider)']);
    await calendar.selectOption('on');
    await expect(page.getByText('Wider', { exact: true })).toBeVisible();
    await calendar.selectOption('none');
    await expect(page.getByText('Wider', { exact: true })).toHaveCount(0);
    if (phone) await fits(page);
    await page.getByRole('button', { name: 'Next' }).click();

    // Step 3: the preview, what changes, and the code with why, before Save.
    await expect(page.getByRole('heading', { name: 'Check before you save' })).toBeFocused();
    const preview = page.getByRole('region', { name: `After saving, ${name} can` });
    await expect(preview.getByRole('region', { name: 'See' })).toContainText('your contacts');
    await expect(preview.getByRole('region', { name: 'Send or post to' })).toHaveText(/only you, because it reads private things/);
    const changes = preview.getByRole('region', { name: 'What changes' });
    await expect(changes.getByRole('listitem').filter({ hasText: 'Your contacts' })).toContainText('Wider');
    await expect(changes.getByRole('listitem').filter({ hasText: 'The most private things it may read: restricted → private' })).toContainText('Wider');
    await expect(page.getByText('Saving asks for your 6-digit code.')).toBeVisible();
    await expect(page.getByText(`This lets ${name} read private things, so loam checks it’s really you`)).toBeVisible();
    await preview.getByText('Show loam’s terms').click();
    await expect(preview.getByText('scopes: read, write, contacts')).toBeVisible();
    if (phone) await fits(page);
    const code = page.getByLabel('The 6-digit code your authenticator shows now');
    await code.fill(await freshCode());
    await page.getByRole('button', { name: 'Create' }).click();

    // Created as previewed; its page then says what it can do, the same way.
    await expect(page.getByRole('tab', { name: 'Tokens' })).toHaveAttribute('aria-selected', 'true');
    const agent = (await (await page.request.get('/ui/api/agents')).json()).agents.find((a: { name: string }) => a.name === name);
    expect([agent.scopes, agent.clearance]).toEqual([['read', 'write', 'contacts'], 'private']);
    await page.getByRole('tab', { name: 'What it can do' }).click();
    const glance = page.getByRole('region', { name: `What ${name} can do` });
    await expect(glance.getByRole('region', { name: 'See' })).toContainText('your contacts');
    await expect(glance.getByRole('region', { name: 'Send or post to' })).toHaveText(/only you, because it reads private things/);
    if (phone) await fits(page);

    // Narrower takes no code: the clearance stays where it is (lowering it is on Access, with the code). A change made on
    // Access first is saved with it, so the last step names it.
    await page.getByRole('tab', { name: 'Access' }).click();
    await page.getByLabel('Runs per day').fill('7');
    await page.getByRole('tab', { name: 'What it can do' }).click();
    await page.getByRole('button', { name: 'Change what it can do' }).click();
    await expect(page.getByRole('heading', { name: `What should ${name} help with?` })).toBeFocused();
    await page.getByRole('checkbox', { name: /^Look after my contacts/ }).uncheck();
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByRole('combobox', { name: 'Your goals' })).toHaveValue('all'); // unticked, the job goes; your goals stay as they were
    await page.getByRole('combobox', { name: 'Your goals' }).selectOption('own');
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByRole('region', { name: 'What changes' }).getByRole('listitem').filter({ hasText: 'Your contacts' })).toContainText('Narrower');
    await expect(page.getByText(`Saving needs no code: the most private things ${name} may read stay private.`)).toBeVisible();
    await expect(page.getByRole('note').filter({ hasText: 'Saving also saves what you changed on Profile and Access: its runs per day.' })).toBeVisible();
    if (!phone) {
      // The server is the judge: its clearance changed meanwhile (another tab), so this Save changes it after all, and the
      // server asks for the code the flow didn't expect. The draft stays, at this step; the field shows with its words.
      const meanwhile = await page.request.patch(`/ui/api/agents/${agent.id}`, { headers, data: { scopes: ['assigned', 'write'], clearance: 'restricted', code: await freshCode() } });
      expect(meanwhile.ok()).toBe(true);
      await page.getByRole('button', { name: 'Save', exact: true }).click();
      await expect(page.getByRole('heading', { name: 'Check before you save' })).toBeVisible();
      await expect(page.getByRole('region', { name: 'What changes' }).getByRole('listitem').filter({ hasText: 'Your contacts' })).toContainText('Narrower');
      await expect(page.getByRole('combobox', { name: 'Your goals' })).toHaveCount(0); // still the preview, not back at a step
      await enterCode(page); // its words, the field focused; Enter saves again
    } else await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByRole('status').getByText(/^Saved as version \d/)).toBeVisible();
    await expect(glance.getByRole('region', { name: 'See' })).not.toContainText('your contacts');
    await expect(glance.getByRole('region', { name: 'See' })).toContainText('the goals you give it');
    const now = (await (await page.request.get(`/ui/api/agents/${agent.id}`)).json());
    expect([now.scopes, now.clearance, now.max_runs_per_day]).toEqual([['assigned', 'write'], 'private', 7]); // as previewed, the runs per day too

    await page.getByRole('link', { name: 'Show every setting' }).click(); // the full Access tab, for everything else
    await expect(page.getByRole('radiogroup', { name: 'Clearance' })).toBeVisible();
  } finally {
    const left = (await (await page.request.get('/ui/api/agents')).json()).agents.find((a: { name: string }) => a.name === name);
    if (left) expect.soft((await page.request.delete(`/ui/api/agents/${left.id}`, { headers })).ok()).toBe(true);
  }
});
