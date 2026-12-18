// Make it intelligent (#91): from no agents to asking about a note, one step at a time, on the Notes page. The list is
// agents on this computer, what they run on, your knowledge base (#93, make-intelligent.spec.ts); only the first missing
// step is open, the done ones ticked, and it goes on where it was after a reload. Agents arrive without a reload (the
// orchestrator answering, as install.sh --agents leaves it); ChatGPT is connected in the list, on Providers' own cards,
// and the assistant loam makes with Only the assistant runs on it, never on Claude Code. With a chief of staff already,
// no agent is made: it's asked to read the notes, saying what changes. Notes keep working throughout. On a desktop by keyboard, and on a 360px phone by touch, each on a fresh
// server (fresh.ts). Nothing runs an agent.
import type { Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';
import { authenticator } from './totp';

test.describe.configure({ timeout: 150_000 }); // a server's start, the first run, a 6-digit code, and the 5 s asks

const list = (page: Page) => page.getByRole('dialog', { name: 'Make it intelligent' });
const step = (page: Page, name: string) => list(page).getByRole('listitem').filter({ has: page.getByRole('heading', { name: new RegExp(name) }) });
/** A step's own heading: its title, then " (done)" once it's done. */
const heading = (page: Page, name: string) => list(page).getByRole('heading', { name: new RegExp(`^${name}`) });
const pane = (page: Page) => page.getByRole('region', { name: 'Note' });
const open = (page: Page) => page.getByRole('button', { name: 'Make it intelligent' });

/** Start writing on the Notes page, a first line saved. */
async function startWriting(page: Page, text: string) {
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(pane(page).getByRole('textbox', { name: 'The note' })).toBeFocused();
  await page.keyboard.type(text);
  await page.keyboard.press('ControlOrMeta+s');
  await expect(pane(page).getByRole('status')).toHaveText('Saved');
}

/** The orchestrator answering, as it does: an orchestrator token, used for its long poll of the due runs. */
async function orchestratorAnswers(page: Page) {
  const issued = await page.request.post('/ui/api/orchestrator/tokens', { headers: await writeHeaders(page) });
  expect(issued.status()).toBe(201);
  const due = await page.request.get('/api/v1/runs/due', { headers: { Authorization: `Bearer ${(await issued.json()).token}` } });
  expect(due.status()).toBe(200);
}

const agents = async (page: Page) => (await (await page.request.get('/ui/api/agents')).json()) as {
  agents: { id: number; name: string; runtime: string; provider: string; model: string; max_cost_usd: number; scopes: string[]; vault_grants: { vault_id: number; level: string }[] }[];
  chief_of_staff_id: number | null };

test.describe('desktop', () => {
  test.use({ freshEnv: { LOAM_RUNNER_RUNTIMES: 'claude-code opencode', CLAUDE_CODE_OAUTH_TOKEN: '' } });

  test('agents arrive without a reload, a reload goes on where it was, ChatGPT connected in the list runs the assistant, by keyboard', async ({ page, fresh }) => {
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    await startWriting(page, 'Plans for the garden.');
    await page.goto('/#/knowledge');

    // Agents not here yet: the first step is open, with the command; nothing after it is
    // Installed without agents (no runner built: loam says no runtimes), whatever this server's runner has
    await page.route(/\/ui\/api\/agent-setup$/, async (route) => {
      const real = await route.fetch();
      await route.fulfill({ response: real, json: { ...(await real.json()), runtimes: [] } });
    });
    await open(page).focus();
    await page.keyboard.press('Enter');
    await expect(list(page)).toBeVisible();
    await expect(heading(page, 'Agents on this computer')).toBeFocused();
    await expect(step(page, 'Agents on this computer')).toContainText('loam was installed without them. To add them, run this there');
    await expect(list(page).locator('code').filter({ hasText: /^bash install\.sh --agents claude-code,opencode$/ })).toBeVisible();
    await expect(list(page).getByRole('button', { name: 'Copy the command that adds agents' })).toBeVisible();
    await expect(list(page).getByRole('region', { name: /^ChatGPT/ })).toHaveCount(0);
    await expect(list(page).getByRole('button', { name: /Only the assistant/ })).toHaveCount(0);
    await expect(list(page)).not.toContainText(/GitHub|Obsidian/);
    await audit(page);

    // install.sh --agents done: the orchestrator answers, and the list moves on by itself
    await orchestratorAnswers(page);
    await expect(heading(page, 'What your agents run on')).toBeFocused({ timeout: 15_000 });
    await expect(step(page, 'Agents on this computer')).toContainText('✓');
    await expect(heading(page, 'Agents on this computer')).toHaveAccessibleName(/\(done\)/);
    await expect(list(page).getByRole('region', { name: /^ChatGPT/ })).toBeVisible();

    // Closed halfway, the page reloaded: it opens again at the same step
    await page.keyboard.press('Escape');
    await expect(list(page)).toHaveCount(0);
    await expect(open(page)).toBeFocused();
    await page.reload();
    await open(page).click();
    await expect(heading(page, 'What your agents run on')).toBeFocused();
    await expect(step(page, 'Agents on this computer')).toContainText('✓');

    // ChatGPT, on its own card in the list: the code, then typed at OpenAI; the list goes on to the assistant
    const chatgpt = list(page).getByRole('region', { name: /^ChatGPT/ });
    await chatgpt.getByRole('button', { name: 'Connect: ChatGPT' }).focus();
    await page.keyboard.press('Enter');
    const signIn = page.getByRole('dialog', { name: 'Connect your ChatGPT subscription' });
    await signIn.getByRole('button', { name: 'Get a code' }).press('Enter');
    await signIn.getByLabel('The 6-digit code your authenticator shows now').fill(await code());
    await page.keyboard.press('Enter');
    await expect(signIn.getByLabel('Your one-time code')).toHaveText('ABCD-1234');
    expect((await page.request.post('/e2e/openai/entered')).status()).toBe(204);
    // its last screen is seen whole: the list waits for it to close before it goes on
    await expect(signIn.getByRole('heading', { name: 'Connected to ChatGPT' })).toBeFocused({ timeout: 10_000 });
    await expect(heading(page, 'What your agents run on')).not.toHaveAccessibleName(/\(done\)/);
    await page.keyboard.press('Tab');
    await expect(signIn.getByRole('button', { name: 'Done' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(heading(page, 'Your knowledge base')).toBeFocused();
    await expect(step(page, 'What your agents run on')).toContainText('✓');
    await expect(step(page, 'Your knowledge base')).toContainText('your assistant, called Assistant: it answers when you ask about your notes');
    // what it runs on, its model named, before the press
    await expect(step(page, 'Your knowledge base')).toContainText(/Your assistant runs on your ChatGPT plan, with the model \S+\./);
    const said = (await step(page, 'Your knowledge base').textContent())!.match(/with the model (\S+)\./)![1];
    await audit(page);

    // Only the assistant makes it alone: on ChatGPT (OpenCode), never Claude Code; picked; reading the notes alone
    await list(page).getByRole('button', { name: 'Only the assistant' }).focus();
    await page.keyboard.press('Enter');
    await expect(list(page).getByRole('status').filter({ hasText: 'loam made Assistant, your assistant.' })).toBeFocused();
    await expect(list(page)).toContainText('Select text in a note and press ⌘J');
    const now = await agents(page);
    expect(now.agents.map((a) => [a.name, a.runtime, a.provider, [...a.scopes].sort()])).toEqual([['Assistant', 'opencode', '', ['assigned', 'write']]]);
    expect(now.chief_of_staff_id).toBe(now.agents[0].id);
    expect([now.agents[0].model, now.agents[0].max_cost_usd]).toEqual([said, 2]); // the model it said
    expect(now.agents[0].vault_grants.map((g) => g.level)).toEqual(['read']);
    await list(page).getByRole('button', { name: 'Done' }).press('Enter');
    await expect(list(page)).toHaveCount(0);
    await expect(open(page)).toBeVisible(); // the rest of the knowledge base is still offered

    // Asking is there at once: the note's Ask an agent, with no reload
    await page.locator('.list').getByRole('link', { name: /Untitled/ }).click();
    await expect(pane(page).getByRole('toolbar', { name: 'Note' }).getByRole('button', { name: 'Ask an agent' })).toBeVisible();
    await expect(pane(page).getByRole('textbox', { name: 'The note' })).toContainText('Plans for the garden.');
  });
});

test.describe('phone', () => {
  test.use({
    viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true,
    freshEnv: { LOAM_RUNNER_RUNTIMES: 'claude-code', CLAUDE_CODE_OAUTH_TOKEN: 'sk-ant-oat01-e2e-only-not-a-real-token-K2' },
  });

  test('with a chief of staff already, no agent is made: it is asked to read the notes, saying what changes, at 360 px', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await startWriting(page, 'A thought to ask about.');
    const made = await page.request.post('/ui/api/agents', { data: { name: 'Chief', scopes: ['read', 'write'] }, headers: await writeHeaders(page) });
    expect(made.status()).toBe(201);
    const chief = (await made.json()).id as number;
    expect((await page.request.put('/ui/api/agents/chief-of-staff', { data: { agent_id: chief }, headers: await writeHeaders(page) })).status()).toBe(200);

    // Agents not here: still the first step, whatever else is there; the notes keep working
    await page.goto('/#/knowledge');
    await open(page).tap();
    await expect(heading(page, 'Agents on this computer')).toBeFocused();
    // the runner is built and the orchestrator not running: started, not added
    await expect(step(page, 'Agents on this computer')).toContainText('They’re installed there, but not running. To start them, run this there');
    await expect(list(page).locator('code').filter({ hasText: /^bash install\.sh --agents claude-code$/ })).toBeVisible();
    await fits(page);
    await audit(page);
    await list(page).getByRole('button', { name: 'Close' }).tap();

    // Agents here and Claude's token there: the first two ticked, your chief of staff asked to read the notes
    await orchestratorAnswers(page);
    await open(page).tap();
    await expect(heading(page, 'Your knowledge base')).toBeFocused();
    for (const done of ['Agents on this computer', 'What your agents run on']) await expect(step(page, done)).toContainText('✓');
    await expect(step(page, 'Your knowledge base')).toContainText('Chief, your chief of staff, may read every note in');
    await expect(step(page, 'Your knowledge base')).toContainText('Nothing else about Chief changes');
    await expect(step(page, 'Your knowledge base')).not.toContainText('your assistant, called Assistant');
    await fits(page);
    await audit(page);
    await list(page).getByRole('button', { name: 'Only the assistant' }).tap();
    await expect(list(page).getByRole('status').filter({ hasText: 'Chief reads your notes now.' })).toBeVisible();
    const now = await agents(page);
    expect(now.agents.map((a) => a.name)).toEqual(['Chief']); // no new agent
    expect(now.agents[0].vault_grants.map((g) => g.level)).toEqual(['read']);
    await list(page).getByRole('button', { name: 'Done' }).tap();
    await expect(open(page)).toBeVisible();
  });
});
