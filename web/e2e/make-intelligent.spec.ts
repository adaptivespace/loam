// Make it intelligent (#93): with agents here and something they run on, the list goes straight to one summary and one
// button, which sets up the whole knowledge base: the assistant, the curator, the wiki's folder and its index, AGENTS.md,
// filing each evening and a check each week. The times, the curator's clearance and its instructions are under Change;
// the notes you have stay as they are, unless you choose to have them worked through (#95, notes-backlog.spec.ts). Afterwards the Notes page says the base is intelligent and when the curator runs
// next. On a desktop by keyboard, and on a 360px phone by touch, each on a fresh server (fresh.ts). Nothing runs an agent.
import type { Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';

test.describe.configure({ timeout: 120_000 });

const list = (page: Page) => page.getByRole('dialog', { name: 'Make it intelligent' });
const step = (page: Page, name: string) => list(page).getByRole('listitem').filter({ has: page.getByRole('heading', { name: new RegExp(name) }) });
const heading = (page: Page, name: string) => list(page).getByRole('heading', { name: new RegExp(`^${name}`) });
const pane = (page: Page) => page.getByRole('region', { name: 'Note' });
const open = (page: Page) => page.getByRole('button', { name: 'Make it intelligent' });
const TEXT = 'Plans for the garden.';

/** Start writing, a first line saved; then agents here, as install.sh --agents leaves them. */
async function ready(page: Page) {
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(pane(page).getByRole('textbox', { name: 'The note' })).toBeFocused();
  await page.keyboard.type(TEXT);
  await page.keyboard.press('ControlOrMeta+s');
  await expect(pane(page).getByRole('status')).toHaveText('Saved');
  const issued = await page.request.post('/ui/api/orchestrator/tokens', { headers: await writeHeaders(page) });
  const due = await page.request.get('/api/v1/runs/due', { headers: { Authorization: `Bearer ${(await issued.json()).token}` } });
  expect(due.status()).toBe(200);
  await page.goto('/#/knowledge');
}

/** What one press made, as loam says it: agents, the chief, the jobs, the tasks, and the base's notes. */
async function made(page: Page) {
  const a = (await (await page.request.get('/ui/api/agents')).json()) as { agents: { id: number; name: string; clearance: string }[]; chief_of_staff_id: number };
  const vaults = (await (await page.request.get('/ui/api/vaults')).json()).vaults as { id: number; local: boolean }[];
  const base = vaults.find((v) => v.local)!.id;
  const setup = await (await page.request.get(`/ui/api/reading/knowledge/setup?base_id=${base}`)).json();
  const notes = ((await (await page.request.get(`/ui/api/vaults/${base}/notes`)).json()).notes as { path: string }[]).map((n) => n.path).sort();
  return { agents: a.agents.map((x) => x.name).sort(), chief: a.agents.find((x) => x.id === a.chief_of_staff_id)?.name, setup, notes };
}

const ENV = { LOAM_RUNNER_RUNTIMES: 'claude-code', CLAUDE_CODE_OAUTH_TOKEN: 'sk-ant-oat01-e2e-only-not-a-real-token-K2' };

test.describe('desktop', () => {
  test.use({ freshEnv: ENV });

  test('agents here: one summary, one button, and the whole base is set up, by keyboard', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await ready(page);
    await open(page).focus();
    await page.keyboard.press('Enter');
    // Criterion 1: the first two steps are done, and the third is the summary with one button
    await expect(heading(page, 'Your knowledge base')).toBeFocused();
    for (const done of ['Agents on this computer', 'What your agents run on']) await expect(step(page, done)).toContainText('✓');
    const summary = step(page, 'Your knowledge base');
    await expect(summary).toContainText('your assistant, called Assistant');
    await expect(summary).toContainText('a curator, called Curator: each evening it files what lasts in your new notes');
    await expect(summary).toContainText('knowledge/');
    await expect(summary).toContainText('AGENTS.md');
    await expect(summary).toContainText('filing every evening at 21:00, and a check of the whole wiki every Sunday at 20:00');
    await expect(summary).toContainText('The notes you have now stay where they are, as they are.');
    await expect(summary).toContainText('Articles you add in the Reader are filed here too.');
    await expect(summary).toContainText(/Your assistant runs on your Claude plan.+stops a run once it uses \$2 of your plan\..*The curator runs on your Claude plan, with Claude Code’s own model, and stops a run once it uses \$2 of your plan/);
    await expect(list(page)).not.toContainText(/GitHub|Obsidian/);
    await expect(summary.getByRole('button', { name: 'Make it intelligent' })).toHaveCount(1);
    await audit(page);

    // Change: the evening's time, by keyboard; no code is asked, the clearance unchanged
    await summary.getByText('Change', { exact: true }).focus();
    await page.keyboard.press('Enter');
    const filing = summary.getByLabel('Filing, every evening at');
    await expect(filing).toBeVisible();
    await filing.fill('20:30');
    await expect(summary.getByLabel('What Curator may read')).toHaveValue('restricted');
    await expect(summary).toContainText('filing every evening at 20:30');
    await audit(page);

    await summary.getByRole('button', { name: 'Make it intelligent' }).focus();
    await page.keyboard.press('Enter');
    // The notes you have (#95): counted at once, then your choice; only new and changed notes leaves yours as they are
    await expect(heading(page, 'The notes you have')).toBeFocused({ timeout: 15_000 });
    const notesStep = step(page, 'The notes you have');
    await expect(notesStep).toContainText('You have 1 note. How should the curator work through them?');
    await expect(notesStep.getByRole('radio', { name: /All of them now/ })).toBeChecked();
    await notesStep.getByRole('radio', { name: /Only new and changed notes/ }).focus();
    await page.keyboard.press('Space');
    await notesStep.getByRole('button', { name: 'Choose' }).press('Enter');
    await expect(list(page).getByRole('status').filter({ hasText: 'Your notes are intelligent' })).toBeFocused({ timeout: 15_000 });
    await expect(list(page).getByLabel(/6-digit code/)).toHaveCount(0);

    // Criterion 2: the assistant, the curator, both tasks, the index and AGENTS.md are there; your note as it was
    const now = await made(page);
    expect(now.agents).toEqual(['Assistant', 'Curator']);
    expect(now.chief).toBe('Assistant');
    expect(now.setup.complete).toBe(true);
    expect(now.setup.base).toMatchObject({ folder: 'knowledge/', index: 'knowledge/index.md', agents_md: true });
    expect(now.notes).toContain('AGENTS.md');
    expect(now.setup.runs.next_at).toBeTruthy();

    await list(page).getByRole('button', { name: 'Done' }).press('Enter');
    await expect(list(page)).toHaveCount(0);
    // Afterwards: intelligent, and when the curator runs first; no button
    await expect(page.getByRole('status').filter({ hasText: 'Intelligent.' })).toContainText(/Curator files your new notes\. Its first run is .+, 2\d:\d\d\./);
    await expect(open(page)).toHaveCount(0);
    await page.locator('.list').getByRole('link', { name: /Untitled/ }).click();
    await expect(pane(page).getByRole('textbox', { name: 'The note' })).toContainText(TEXT);
  });
});

test.describe('phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true, freshEnv: ENV });

  test('the summary and its Change fit at 360 px, and one tap sets it all up', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await ready(page);
    await open(page).tap();
    const summary = step(page, 'Your knowledge base');
    await expect(heading(page, 'Your knowledge base')).toBeFocused();
    const quiet = await summary.getByRole('button', { name: 'Only the assistant' }).boundingBox();
    expect(quiet!.height).toBeGreaterThanOrEqual(44); // a touch target
    await summary.getByText('Change', { exact: true }).tap();
    await expect(summary.getByLabel('Curator’s instructions')).toBeVisible();
    await fits(page);
    await audit(page);
    await summary.getByRole('button', { name: 'Make it intelligent' }).tap();
    await step(page, 'The notes you have').getByRole('button', { name: 'Choose' }).tap({ timeout: 15_000 }); // all of them now: suggested
    await expect(list(page).getByRole('status').filter({ hasText: 'Your notes are intelligent' })).toBeVisible({ timeout: 15_000 });
    expect((await made(page)).setup.complete).toBe(true);
    await fits(page);
    await list(page).getByRole('button', { name: 'Done' }).tap();
    await expect(page.getByRole('status').filter({ hasText: 'Intelligent.' })).toBeVisible();
    await fits(page);
  });
});
