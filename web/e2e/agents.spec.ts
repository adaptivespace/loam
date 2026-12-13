import type { Locator, Page } from '@playwright/test';
import { enterCode, expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

const toAgents = async (page: Page) => {
  await page.goto('/');
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Agents' }).click();
};
const tab = (page: Page, name: string) => page.getByRole('tab', { name: new RegExp(`^${name}`) }).click(); // "Profile, unsaved changes" too
const crumb = (page: Page) => page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Agents' }).click();

test('Agents: create, issue a token, pause, edit, restore, rename, rotate, revoke, delete', async ({ page, context, playwright, baseURL }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await toAgents(page);
  const list = page.getByRole('region', { name: 'Agents' });
  await expect(list.getByText('No agents yet')).toBeVisible();

  await list.getByRole('link', { name: 'New agent' }).click();
  await page.getByLabel('Name', { exact: true }).fill('e2e-agent'); // What it can do's flow, where a new agent starts
  await tab(page, 'Profile');
  await page.getByLabel('Description').fill('Plans my week');
  await tab(page, 'Access');
  await expect(page.getByRole('region', { name: 'What e2e-agent can do' })).toContainText('Reads only its own goals and those it’s mentioned on · writes goals'); // narrow
  await page.getByRole('combobox', { name: 'Read' }).selectOption('read');
  await expect(page.getByRole('region', { name: 'What e2e-agent can do' })).toContainText('Reads all goals · writes goals');
  await tab(page, 'Profile');
  await expect(page.getByLabel('Description')).toHaveValue('Plans my week'); // the draft outlives a tab switch
  await page.getByLabel('Soul', { exact: true }).fill('You are **Assistant**.');
  await page.getByRole('radio', { name: 'Preview' }).click();
  await expect(page.locator('.md strong')).toHaveText('Assistant');
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByRole('heading', { name: 'e2e-agent', level: 1 })).toBeVisible();
  await expect(page.getByText('Enabled · v1')).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Tokens' })).toHaveAttribute('aria-selected', 'true'); // a new agent's next step

  const section = page.getByRole('region', { name: 'API tokens' });
  await expect(section.getByText('No tokens yet')).toBeVisible();
  await section.getByRole('button', { name: 'Issue token' }).click();
  await expect(section.getByText('Copy e2e-agent’s token now. It won’t be shown again.')).toBeVisible();
  const token = await section.getByLabel('New token for e2e-agent').inputValue();
  expect(token).toMatch(/^loam_e2e-agent_[A-Za-z0-9]{32}$/);
  await expect(section.getByLabel('Test command')).toHaveValue(`curl -H "Authorization: Bearer ${token}" ${baseURL}/api/v1/me`);
  await section.getByRole('button', { name: 'Copy' }).first().click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(token);

  // What an agent does: no cookies, just the token.
  const agent = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const auth = (t: string) => ({ headers: { Authorization: `Bearer ${t}` } });
  expect(await (await agent.get('/api/v1/me', auth(token))).json()).toEqual({ id: expect.any(Number), principal: 'e2e-agent', scopes: ['read', 'write'], accounts: [], vaults: [], owner_addresses: {} }); // no channel to send on
  expect((await agent.patch('/api/v1/agents/1', { ...auth(token), data: { scopes: ['read', 'write', 'calendar'] } })).status()).toBe(403);

  await section.getByRole('button', { name: 'Done, I’ve stored it' }).click();
  await expect(section.getByLabel('New token for e2e-agent')).toHaveCount(0);
  const row = section.getByRole('row').nth(1); // the one token; its prefix follows a rename on rotate
  await expect(row).toContainText('just now'); // last used, by the call above

  // Pause is the kill switch.
  await page.getByRole('button', { name: 'Pause' }).click();
  await expect(page.getByText('Paused · v1')).toBeVisible();
  const paused = await agent.get('/api/v1/me', auth(token));
  expect([paused.status(), (await paused.json()).error.code]).toEqual([403, 'agent_paused']);
  await page.getByRole('button', { name: 'Resume' }).click();
  await expect(page.getByText('Enabled · v1')).toBeVisible();
  expect((await agent.get('/api/v1/me', auth(token))).status()).toBe(200);

  // Every save is a version; Restore saves an old one again as the newest. An edit marks its tab and shows the bar.
  await tab(page, 'Profile');
  await page.getByRole('radio', { name: 'Write' }).click();
  await page.getByLabel('Soul', { exact: true }).fill('You are Assistant, version two.');
  await expect(page.getByRole('tab', { name: 'Profile, unsaved changes' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toContainText('saving stores version 2');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('Enabled · v2')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toHaveCount(0);
  await tab(page, 'Versions');
  const versions = page.getByRole('region', { name: 'Versions' });
  await versions.getByRole('row', { name: /^v1/ }).getByRole('button', { name: 'Restore' }).click();
  await expect(page.getByText('Enabled · v3')).toBeVisible();
  await expect(versions.getByRole('row', { name: /^v3/ })).toContainText('restored from v1');
  await tab(page, 'Profile');
  await expect(page.getByLabel('Soul', { exact: true })).toHaveValue('You are **Assistant**.');

  // A rename is a version, and the agent's token answers to the new name at once.
  await page.getByLabel('Name', { exact: true }).fill('e2e-renamed');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('heading', { name: 'e2e-renamed', level: 1 })).toBeVisible();
  await expect(page.getByText('Enabled · v4')).toBeVisible();
  expect((await (await agent.get('/api/v1/me', auth(token))).json()).principal).toBe('e2e-renamed');

  await tab(page, 'Tokens');

  await row.getByRole('button', { name: 'Rotate' }).click();
  await row.getByRole('button', { name: 'Rotate' }).click(); // confirm
  await expect(section.getByText('The old token has stopped working.')).toBeVisible();
  const rotated = await section.getByLabel('New token for e2e-renamed').inputValue();
  expect((await agent.get('/api/v1/me', auth(token))).status()).toBe(401);
  expect((await agent.get('/api/v1/me', auth(rotated))).status()).toBe(200);

  await row.getByRole('button', { name: 'Revoke' }).click();
  await row.getByRole('button', { name: 'Revoke' }).click(); // confirm
  await expect(section.getByText('No tokens yet')).toBeVisible();
  await expect(section.getByLabel('New token for e2e-renamed')).toHaveCount(0); // the revoked token isn't left on screen
  expect((await agent.get('/api/v1/me', auth(rotated))).status()).toBe(401);
  await agent.dispose();

  await crumb(page);
  await expect(list.getByRole('link', { name: /e2e-renamed/ })).toContainText('Plans my week');

  // Delete: for good, after a confirmation that says what happens.
  await list.getByRole('link', { name: /e2e-renamed/ }).click();
  await tab(page, 'Profile');
  await page.getByRole('button', { name: 'Delete agent' }).click();
  await expect(page.getByText('What it wrote stays, shown as “e2e-renamed (deleted)”')).toBeVisible();
  await page.getByRole('button', { name: 'Delete e2e-renamed' }).click();
  await expect(list.getByText('No agents yet')).toBeVisible();
});

test('Agents: no Schedule, the runs-per-day cap, built-in tools, Run now, the orchestrator token and the run log', async ({ page, playwright, baseURL }) => {
  await toAgents(page);
  const list = page.getByRole('region', { name: 'Agents' });
  await list.getByRole('link', { name: 'New agent' }).click();
  await page.getByLabel('Name', { exact: true }).fill('e2e-runner');
  await tab(page, 'Access');
  await page.getByLabel('Read files').check();
  await page.getByLabel('Runs per day').fill('3'); // on Access since the Schedule tab went
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByText('Enabled · v1')).toBeVisible();
  await expect(page.getByRole('tablist').getByRole('tab')).toHaveText(['What it can do', 'Profile', 'Access', 'Tokens', 'Runs', 'Versions']); // memories: User & Memory
  await tab(page, 'Access');
  await expect(page.getByLabel('Runs per day')).toHaveValue('3');
  await tab(page, 'Runs');
  await expect(page.getByRole('region', { name: 'Runs' }).getByText('No runs yet.')).toBeVisible();
  await page.getByRole('button', { name: 'Run now' }).click();
  await expect(page.getByRole('button', { name: 'Run requested' })).toBeDisabled();
  await expect(page.getByText('Enabled · v1')).toBeVisible(); // Run now isn't a version

  // The orchestrator's side: its token from Settings, then due → start → end.
  await crumb(page);
  const orchestrator = page.getByRole('region', { name: 'Orchestrator' });
  await orchestrator.getByRole('button', { name: 'Issue token' }).click();
  const token = await orchestrator.getByLabel('New token for the orchestrator').inputValue();
  expect(token).toMatch(/^loamorch_[A-Za-z0-9]{32}$/);
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  const { due } = await (await starter.get('/api/v1/runs/due', auth)).json();
  expect(due).toEqual([{ agent_id: expect.any(Number), name: 'e2e-runner', trigger: 'manual', runtime: 'claude-code', egress: 'api.anthropic.com' }]);
  expect((await starter.get('/api/v1/goals?q=x', auth)).status()).toBe(403);
  const run = await (await starter.post(`/api/v1/agents/${due[0].agent_id}/runs`, auth)).json();
  const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { ...auth, data: { status: 'ok', cost_usd: 0.12, summary: 'Planned the week' } });
  expect(end.status()).toBe(200);
  await starter.dispose();

  await list.getByRole('link', { name: /e2e-runner/ }).click();
  await tab(page, 'Runs');
  await expect(page).toHaveURL(/#\/settings\/agents\/\d+\/runs$/); // the old run log's address is the Runs tab
  const row = page.getByRole('region', { name: 'Runs' }).getByRole('row').nth(1);
  for (const text of ['v1', 'Run now', 'OK', '$0.12', 'Planned the week']) await expect(row).toContainText(text);
  await expect(page.getByRole('button', { name: 'Run now' })).toBeEnabled();

  await tab(page, 'Profile');
  await page.getByRole('button', { name: 'Delete agent' }).click();
  await page.getByRole('button', { name: 'Delete e2e-runner' }).click();
  await expect(list.getByText('No agents yet')).toBeVisible();
});

// With SHOTS=<folder>, the states below are also saved as screenshots at 1280 and 390 px, light and dark, for review.
// `focus`: what to scroll into view first, since on a phone the page scrolls inside its frame.
async function shots(page: Page, name: string, focus?: Locator) {
  const dir = process.env.SHOTS;
  if (!dir) return;
  const toasts = page.getByRole('button', { name: 'Dismiss' });
  while (await toasts.count()) await toasts.first().click();
  for (const width of [1280, 390]) {
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme });
      await focus?.scrollIntoViewIfNeeded();
      await page.screenshot({ path: `${dir}/${name}-${width}-${colorScheme}.png`, fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: 'light' });
}

test('Agents: cost limit, transcripts, what a run did, version changes, network and export', async ({ page, context, playwright, baseURL }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await toAgents(page);
  const list = page.getByRole('region', { name: 'Agents' });
  await list.getByRole('link', { name: 'New agent' }).click();
  await page.getByLabel('Name', { exact: true }).fill('e2e-audit');
  await tab(page, 'Profile');
  await page.getByLabel('Soul', { exact: true }).fill('You are Assistant.\nPlan the week.');
  await tab(page, 'Access');
  await page.getByLabel('Read files').check();
  await page.getByLabel('Web fetch').check();
  const network = page.getByRole('group', { name: 'Network' });
  await expect(network).toContainText('reaches loam and api.anthropic.com, its model provider');
  await expect(network).toContainText('Web fetch reaches only those hosts in the runner');
  await page.getByLabel('Web fetch').uncheck();
  await page.getByLabel('Cost per run').fill('0.5');
  await expect(page.getByText('Claude Code stops a run once its API-equivalent cost reaches $0.5')).toBeVisible();
  await page.getByLabel('Keep transcripts of its runs').check();
  await expect(page.getByText('your mail included')).toBeVisible();
  await shots(page, 'access-runs', page.getByRole('group', { name: 'Runs' }));
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByText('Enabled · v1')).toBeVisible();

  // A second version: the Versions tab says what changed.
  await tab(page, 'Profile');
  await page.getByLabel('Soul', { exact: true }).fill('You are Assistant.\nPlan the week, gently.');
  await tab(page, 'Access');
  await page.getByLabel('Cost per run').fill('1');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('Enabled · v2')).toBeVisible();
  await tab(page, 'Versions');
  await page.getByRole('button', { name: 'Changes' }).click();
  const changes = page.locator('.changes');
  await expect(changes).toContainText('Cost per run');
  await expect(changes).toContainText('$0.5 → $1');
  await expect(changes.locator('.diff .del')).toHaveText('- Plan the week.');
  await expect(changes.locator('.diff .add')).toHaveText('+ Plan the week, gently.');
  await shots(page, 'versions', changes);

  // A run that called tools and kept its transcript, as the runner reports it.
  await page.getByRole('button', { name: 'Run now' }).click();
  await crumb(page);
  const orchestrator = page.getByRole('region', { name: 'Orchestrator' });
  await orchestrator.getByRole('button', { name: 'Issue token' }).click();
  const token = await orchestrator.getByLabel('New token for the orchestrator').inputValue();
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const { due } = await (await starter.get('/api/v1/runs/due', { headers: { Authorization: `Bearer ${token}` } })).json();
  const id = due.find((d: { name: string }) => d.name === 'e2e-audit').agent_id;
  const run = await (await starter.post(`/api/v1/agents/${id}/runs`, { headers: { Authorization: `Bearer ${token}` } })).json();
  const transcript = [
    { type: 'assistant', message: { content: [{ type: 'text', text: 'Reading the inbox.' }, { type: 'tool_use', id: 't1', name: 'mcp__loam__list_inbox', input: {} }] } },
    { type: 'user', message: { content: [{ type: 'tool_result', tool_use_id: 't1', content: '{"items": []}' }] } },
    { type: 'assistant', message: { content: [{ type: 'tool_use', id: 't2', name: 'Bash', input: { command: 'curl example.com' } }] } },
    { type: 'user', message: { content: [{ type: 'tool_result', tool_use_id: 't2', is_error: true, content: 'No such tool available: Bash' }] } },
    { type: 'result', subtype: 'success', is_error: false, result: 'Nothing new' },
  ].map((e) => JSON.stringify(e)).join('\n');
  const end = await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: { Authorization: `Bearer ${run.run_token}` }, data: {
    status: 'ok', cost_usd: 0.03, summary: 'Nothing new', transcript,
    tools: [{ name: 'mcp__loam__list_inbox', calls: 1, errors: 0 }, { name: 'Bash', calls: 1, errors: 1 }] } });
  expect(end.status()).toBe(200);
  await orchestrator.getByRole('button', { name: 'Done, I’ve stored it' }).click();
  await starter.dispose();

  await list.getByRole('link', { name: /e2e-audit/ }).click();
  await tab(page, 'Runs');
  const row = page.getByRole('region', { name: 'Runs' }).getByRole('row').nth(1);
  await expect(row).toContainText('Bash 1× (1 refused or failed) · mcp__loam__list_inbox 1×');
  await row.getByRole('button', { name: 'Transcript' }).click();
  const lines = page.getByRole('list', { name: /Transcript of the run/ });
  await expect(lines.locator('.agent')).toHaveText('Reading the inbox.');
  await expect(lines.locator('.error').first()).toHaveText('No such tool available: Bash');
  await shots(page, 'runs', lines);

  // On your Mac: refused while it's cleared above standard (ADR 0066), then the export, not enforced.
  await tab(page, 'Profile');
  const mac = page.getByRole('region', { name: /On your Mac/ });
  await expect(mac.getByRole('status')).toHaveText('e2e-audit’s clearance is restricted, so it runs only in the runner, where it can reach nothing but'
    + ' loam and its model provider: it can’t be exported to your Mac.');
  await expect(mac.getByRole('button', { name: 'Export' })).toHaveCount(0);
  await tab(page, 'Access');
  await page.getByRole('combobox', { name: 'Read' }).selectOption('assigned');
  await page.getByLabel('Write', { exact: true }).check();
  await page.getByRole('radio', { name: 'standard' }).check(); // its own goals only: standard is enough
  await page.getByRole('button', { name: 'Save' }).click();
  await enterCode(page); // a clearance changes only with the code (ADR 0066)
  await expect(page.getByText('Enabled · v3')).toBeVisible();
  await tab(page, 'Profile');
  await page.getByRole('button', { name: 'Export' }).click();
  await expect(mac.getByText('Not enforced', { exact: true })).toBeVisible();
  await expect(mac).toContainText('Save as ~/.claude/agents/e2e-audit.md');
  await expect(mac).toContainText('LOAM_TOKEN=… claude --agent e2e-audit');
  await mac.getByRole('button', { name: 'Copy' }).first().click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/^---\nname: "e2e-audit"\n/);
  await shots(page, 'export', mac);
  await tab(page, 'Access');
  await shots(page, 'access', page.getByRole('group', { name: 'Network' }));

  await tab(page, 'Profile');
  await page.getByRole('button', { name: 'Delete agent' }).click();
  await page.getByRole('button', { name: 'Delete e2e-audit' }).click();
  await expect(list.getByText('No agents yet')).toBeVisible();
});

test('Agents: an agent whose runtime the runner lacks is marked, with why and the command that adds it', async ({ page }) => {
  // loam's words (GET /agents' not_built, tests/test_runs.py); here they're given to the page, as this worker's loam was
  // started without LOAM_RUNNER_RUNTIMES and refuses none.
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-no-runtime', scopes: ['read'] } });
  expect(made.status()).toBe(201);
  const { id } = (await made.json()) as { id: number };
  const why = "loam's agent runner has no claude-code: it was built with opencode. To add it, run scripts/runner-setup.sh --runtimes claude-code,opencode on loam's host";
  const listing = (url: URL) => url.pathname === '/ui/api/agents';
  try {
    await page.route(listing, async (route) => {
      const listed = await (await route.fetch()).json();
      await route.fulfill({ json: { ...listed, not_built: { [String(id)]: why } } });
    });
    await toAgents(page);
    const list = page.getByRole('region', { name: 'Agents' });
    await expect(list.getByRole('link', { name: /e2e-no-runtime/ })).toContainText('Not in the runner');
    await expect(list.getByRole('status').filter({ hasText: 'e2e-no-runtime:' })).toHaveText(`e2e-no-runtime: ${why}`);
    await page.unroute(listing);
    await page.reload(); // every runtime there: nothing marked
    await expect(list.getByRole('link', { name: /e2e-no-runtime/ })).not.toContainText('Not in the runner');
    await expect(list.getByText('runner-setup.sh')).toHaveCount(0);
  } finally {
    await page.request.delete(`/ui/api/agents/${id}`, { headers });
  }
});

test('Agents: Codex is offered only when the runner has it, and a grant it can’t give is refused, not widened', async ({ page }) => {
  // GET /agents' runtimes and GET /providers/chatgpt/models (loam's words, tests/test_codex.py), given to the page: this
  // worker's loam was started without LOAM_RUNNER_RUNTIMES and holds no ChatGPT login.
  const listing = (url: URL) => url.pathname === '/ui/api/agents';
  await page.route(listing, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    await route.fulfill({ json: { ...(await (await route.fetch()).json()), runtimes: ['claude-code', 'codex', 'opencode'] } });
  });
  const models = { codex: ['gpt-6.1-terra', 'gpt-6-luna'], opencode: ['gpt-6-luna', 'gpt-6-sol'] }; // what each can run of the account's
  await page.route((url) => url.pathname === '/ui/api/providers/chatgpt/models', (route) =>
    route.fulfill({ json: { models: models[new URL(route.request().url()).searchParams.get('runtime') as keyof typeof models] } }));
  await toAgents(page);
  await page.getByRole('region', { name: 'Agents' }).getByRole('link', { name: 'New agent' }).click();
  await tab(page, 'Profile');
  const runtime = page.getByRole('combobox', { name: 'Runtime' });
  await expect(runtime).toHaveCount(0); // a runtime to pick only on ChatGPT
  await page.getByRole('combobox', { name: 'Runs on' }).selectOption('chatgpt');
  await expect(runtime.locator('option')).toHaveText(['OpenCode', 'Codex']);
  const model = page.getByRole('combobox', { name: 'Model' });
  await runtime.selectOption('opencode');
  await expect(model).toHaveValue('gpt-6-luna'); // the first the account offers that OpenCode can run
  await runtime.selectOption('codex'); // asked again, for Codex: the account's default
  await expect(model.locator('option')).toHaveText(['gpt-6.1-terra (default)', 'gpt-6-luna']);
  await expect(model).toHaveValue('gpt-6-luna'); // what it had, which Codex runs too
  await model.selectOption('gpt-6.1-terra');
  await runtime.selectOption('opencode'); // which OpenCode can't run: back to its first
  await expect(model.locator('option')).toHaveText(['gpt-6-luna (default)', 'gpt-6-sol']);
  await expect(model).toHaveValue('gpt-6-luna');
  await runtime.selectOption('codex');
  await tab(page, 'Access');
  const refused = page.getByRole('status').filter({ hasText: 'Codex reads, finds and searches files only with its shell' });
  await page.getByLabel('Read files', { exact: true }).check();
  await expect(refused).toBeVisible();
  await page.getByLabel('Shell', { exact: true }).check();
  await expect(refused).toHaveCount(0);
  await expect(page.getByRole('status').filter({ hasText: 'can read your ChatGPT conversation history' })).toBeVisible(); // ADR 0006, as for OpenCode

  await page.unroute(listing);
  await page.reload(); // loam doesn't know what the runner has: Codex isn't offered to a new agent
  await tab(page, 'Profile');
  await page.getByRole('combobox', { name: 'Runs on' }).selectOption('chatgpt');
  await expect(runtime.locator('option')).toHaveText(['OpenCode']);
});

test('User & Memory: what the agents remember, grouped, filtered and searched; the old Memory tab lands there, and Delete', async ({ page, playwright, baseURL }) => {
  // Honcho is server.py's fake, at http://honcho-api:8000; each agent remembers through its own token.
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'honcho', name: 'Memory', config: { base_url: 'http://honcho-api:8000' }, secret_refs: { api_key: 'E2E_HONCHO_KEY' } } });
  expect(made.status()).toBe(201);
  const honcho = (await made.json()).id;
  const agentsMade: { id: number }[] = [];
  try {
    expect((await page.request.post(`/ui/api/integrations/${honcho}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${honcho}`, { headers, data: { enabled: true } })).status()).toBe(200);
    const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    for (const [name, texts] of [['e2e-memory', ['Prefers tea in the morning', 'The review is in Lausanne']], ['e2e-other', ['Walks to work']]] as const) {
      // standard: with memory on, a new agent (restricted) gets your profile, and what it remembers is restricted (ADR 0066)
      const agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name, scopes: ['write'], clearance: 'standard', code: await freshCode() } })).json()) as { id: number };
      agentsMade.push(agent);
      const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
      for (const text of texts) {
        expect((await api.post('/api/v1/memory', { headers: { Authorization: `Bearer ${token}` }, data: { text } })).status()).toBe(201);
      }
    }
    await api.dispose();
    const [agent] = agentsMade;

    // The agent page has no Memory tab: its old link opens User & Memory, filtered to the agent.
    await page.goto(`/#/settings/agents/${agent.id}/memory`);
    await expect(page).toHaveURL(new RegExp(`#/settings/memory\\?agent=${agent.id}$`));
    await expect(page.getByRole('heading', { name: 'User & Memory', level: 1 })).toBeVisible();
    await expect(page.getByLabel('Agent', { exact: true })).toHaveValue(String(agent.id));
    const memories = page.getByRole('list', { name: 'e2e-memory’s memories' }).getByRole('listitem');
    await expect(memories).toHaveText([/The review is in Lausanne/, /Prefers tea in the morning/]); // newest first
    await expect(page.getByRole('list', { name: 'e2e-other’s memories' })).toHaveCount(0);
    await expect(memories.first()).toContainText('It remembered this');
    await expect(memories.first().getByText('Restricted')).toHaveCount(0);
    await expect(page.getByLabel('Agent', { exact: true }).locator('option:checked')).toHaveText('e2e-memory (2)'); // its count, in the filter
    await expect(page.getByRole('list', { name: 'Memories made each week' }).getByRole('listitem')).toHaveCount(12);

    // Every agent's, grouped; a source filter; Honcho's search.
    await page.getByLabel('Agent', { exact: true }).selectOption('');
    await expect(page).toHaveURL(/#\/settings\/memory$/);
    await expect(page.getByRole('list', { name: 'e2e-other’s memories' }).getByRole('listitem')).toHaveText([/Walks to work/]);
    await expect(memories).toHaveCount(2);
    // What Honcho concludes from your words has a filter of its own: nothing here, where no words were posted.
    await page.getByLabel('Agent', { exact: true }).selectOption('0');
    await expect(page).toHaveURL(/#\/settings\/memory\?agent=0$/);
    await expect(page.getByText('No memories like that.')).toBeVisible();
    await page.getByLabel('Agent', { exact: true }).selectOption('');
    await expect(memories).toHaveCount(2);
    await page.getByLabel('Source', { exact: true }).selectOption('unknown');
    await expect(page.getByText('No memories like that.')).toBeVisible();
    await page.getByLabel('Source', { exact: true }).selectOption('');
    await page.getByRole('searchbox', { name: 'Search memories' }).fill('tea morning');
    await page.getByRole('searchbox', { name: 'Search memories' }).press('Enter');
    const found = page.getByRole('list', { name: 'Closest to “tea morning”' }).getByRole('listitem');
    await expect(found.first()).toContainText('Prefers tea in the morning');
    await expect(found.first()).toContainText('e2e-memory');
    await page.getByRole('searchbox', { name: 'Search memories' }).fill('');
    await expect(memories).toHaveCount(2);
    await shots(page, 'memory');

    const tea = memories.filter({ hasText: 'Prefers tea in the morning' });
    await tea.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(tea.getByText('Delete this memory?')).toBeVisible();
    await tea.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(memories).toHaveText([/The review is in Lausanne/]);
    await page.reload();
    await expect(memories).toHaveText([/The review is in Lausanne/]); // gone in Honcho too
    await page.setViewportSize({ width: 360, height: 740 });
    await memories.first().getByRole('button', { name: 'Delete', exact: true }).scrollIntoViewIfNeeded(); // below USER.md
    await expect(memories.first().getByRole('button', { name: 'Delete', exact: true })).toBeInViewport({ ratio: 1 }); // not cut off at the side
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.setViewportSize({ width: 1440, height: 900 });
    // Delete all, beside the agent filtered on, goes to loam's memory job; the page says so until it has.
    await expect(page.getByRole('button', { name: /^Delete all of/ })).toHaveCount(0); // all agents: none
    await page.getByLabel('Agent', { exact: true }).selectOption(String(agent.id));
    await page.getByRole('button', { name: 'Delete all of e2e-memory’s memories' }).click();
    await page.getByRole('button', { name: 'Delete all', exact: true }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Deleting all of e2e-memory’s memories in Honcho, in the background' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Delete all of e2e-memory’s memories' })).toBeDisabled();
    await page.getByLabel('Agent', { exact: true }).selectOption(String(agentsMade[1].id));
    await expect(page.getByRole('button', { name: 'Delete all of e2e-other’s memories' })).toBeEnabled();
  } finally {
    for (const a of agentsMade) {
      const res = await page.request.delete(`/ui/api/agents/${a.id}`, { headers });
      expect.soft(res.ok(), `cleanup: DELETE agent ${a.id}: ${res.status()}`).toBe(true);
    }
    const res = await page.request.delete(`/ui/api/integrations/${honcho}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE integration ${honcho}: ${res.status()}`).toBe(true);
  }
});

test('Agents: skills on the Access tab, saved as a version, shown in Versions and Runs, and kept from deletion', async ({ page, playwright, baseURL }) => {
  const headers = await writeHeaders(page);
  const md = '---\nname: e2e-words\ndescription: Writes in plain words\n---\nUse short words.\n';
  const upload = new FormData(); // a folder's files, as Settings → Skills sends them
  upload.append('file', new Blob([md]), 'SKILL.md');
  upload.append('file', new Blob(['Short.\n']), 'rules.md');
  upload.append('file', new Blob(['print("short")\n']), 'count.py');
  upload.append('paths', JSON.stringify(['SKILL.md', 'references/rules.md', 'scripts/count.py']));
  const imported = await page.request.post('/ui/api/skills?base_version=0', { multipart: upload, headers });
  expect(imported.status()).toBe(201);
  const skill = await imported.json();

  await toAgents(page);
  await page.getByRole('region', { name: 'Agents' }).getByRole('link', { name: 'New agent' }).click();
  await page.getByLabel('Name', { exact: true }).fill('e2e-skilled');
  await tab(page, 'Access');
  const skills = page.getByRole('group', { name: 'Skills' });
  await skills.getByRole('checkbox', { name: /^e2e-words v1/ }).check();
  await expect(skills).toContainText(`1 assigned, ${md.length + 7 + 15} B in all`);
  await expect(skills.getByRole('status')).toHaveText(['e2e-words: its other files need Read files. Without it, e2e-skilled gets only its SKILL.md.',
    'e2e-words: its scripts run only with bash (Shell). Without it, e2e-skilled uses it as text only. Grant bash']);
  await skills.getByRole('button', { name: 'Grant bash' }).click(); // into the draft, as ticking Shell does
  await expect(page.getByLabel('Shell')).toBeChecked();
  await expect(skills.getByRole('status')).toHaveCount(0); // with Shell, it opens the other files too
  await page.getByLabel('Read files').check();
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByText('Enabled · v1')).toBeVisible();
  const agent = (await (await page.request.get('/ui/api/agents')).json()).agents.find((a: { name: string }) => a.name === 'e2e-skilled');
  expect([agent.skills, agent.builtin_tools]).toEqual([[skill.id], ['bash', 'read']]);

  const refused = await page.request.delete(`/ui/api/skills/${skill.id}`, { headers });
  expect([refused.status(), (await refused.json()).error]).toEqual([409, { code: 'skill_in_use', message: 'e2e-skilled uses this skill: take it off that agent first' }]);
  // Settings → Skills shows who uses it, and its page shows why Delete is refused.
  await page.goto('/#/settings/skills');
  const listed = page.getByRole('list', { name: 'Skills' }).getByRole('link', { name: /e2e-words/ });
  await expect(listed).toContainText('used by 1');
  await listed.click();
  await page.getByRole('button', { name: 'Delete skill' }).click();
  await page.getByRole('button', { name: 'Delete e2e-words' }).click();
  await expect(page.getByRole('alert')).toHaveText('e2e-skilled uses this skill: take it off that agent first');
  await page.goto(`/#/settings/agents/${agent.id}/profile`);
  await expect(page.getByText('Enabled · v1')).toBeVisible();

  // A run: it got the skill, and its runtime reported using it.
  const issued = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const auth = { headers: { Authorization: `Bearer ${issued.token}` } };
  await page.getByRole('button', { name: 'Run now' }).click();
  await expect(page.getByRole('button', { name: 'Run requested' })).toBeDisabled();
  const run = await (await starter.post(`/api/v1/agents/${agent.id}/runs`, auth)).json();
  await starter.post(`/api/v1/runs/${run.run_id}/end`, { ...auth, data: { status: 'ok', summary: 'Wrote it plainly', tools: [{ name: 'Skill(e2e-words)', calls: 1, errors: 0 }] } });
  await starter.dispose();
  await tab(page, 'Runs');
  await expect(page.getByRole('region', { name: 'Runs' }).getByRole('row').nth(1)).toContainText('Skills: e2e-words v1 (used)');

  await tab(page, 'Access');
  await skills.getByRole('checkbox', { name: /^e2e-words/ }).uncheck();
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('Enabled · v2')).toBeVisible();
  await tab(page, 'Versions');
  const versions = page.getByRole('region', { name: 'Versions' });
  await expect(versions.getByRole('row').nth(2)).toContainText('skills: e2e-words');
  await versions.getByRole('button', { name: 'Changes' }).first().click();
  await expect(versions.getByText('e2e-words → none')).toBeVisible();

  expect((await page.request.delete(`/ui/api/skills/${skill.id}`, { headers })).status()).toBe(204); // no agent uses it now
  expect((await page.request.delete(`/ui/api/orchestrator/tokens/${issued.id}`, { headers })).status()).toBe(204);
  expect((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).status()).toBe(204);
});

test('Agents: leaving an agent’s page while it loads keeps you where you went; what it still asks is for its agent', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-left', scopes: ['read'] } })).json()) as { id: number };
  try {
    // Its versions answer once you've gone; its runs then fail, as if loam had gone down meanwhile.
    let answer = () => {};
    const held = new Promise<void>((ok) => (answer = ok));
    await page.route(/\/ui\/api\/agents\/[^/]+\/versions$/, async (route) => (await held, route.continue()));
    await page.route(/\/ui\/api\/agents\/[^/]+\/runs\?/, (route) => route.fulfill({ status: 500, json: { code: 'error', message: 'e2e: loam is down' } }));
    const versions = page.waitForRequest(/\/ui\/api\/agents\/[^/]+\/versions$/);
    await page.goto(`/#/settings/agents/${agent.id}/access`);
    await versions;
    await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Tags' }).click();
    await expect(page).toHaveURL(/#\/settings\/tags$/);

    const runs = page.waitForRequest(/\/ui\/api\/agents\/[^/]+\/runs\?/);
    answer();
    expect(new URL((await runs).url()).pathname).toBe(`/ui/api/agents/${agent.id}/runs`); // not the route's id now: it has none
    await (await (await runs).response())?.finished();
    await page.evaluate(() => new Promise(requestAnimationFrame)); // the page has had the failure
    await expect(page).toHaveURL(/#\/settings\/tags$/);
    await expect(page.getByRole('status').getByText('e2e: loam is down')).toHaveCount(0);
  } finally {
    expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok()).toBe(true);
  }
});

test('Agents: your chief of staff is picked under the list, and a soul that names it warns while none is (ADR 0039)', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const make = async (data: Record<string, unknown>) => (await (await page.request.post('/ui/api/agents', { headers, data })).json()) as { id: number };
  const worker = await make({ name: 'e2e-worker', scopes: ['read', 'write'], soul_md: 'Report to {{chief_of_staff}}.' });
  const chief = await make({ name: 'e2e-chief', scopes: ['read', 'write'] });
  try {
    await toAgents(page);
    const picker = page.getByLabel('Chief of staff');
    await expect(picker).toHaveValue('');
    await expect(page.getByRole('status').filter({ hasText: 'none is picked' })).toContainText('e2e-worker reports to your chief of staff, and none is picked');
    await picker.selectOption({ label: 'e2e-chief' });
    await expect(page.getByText('none is picked')).toHaveCount(0);
    await page.reload();
    await expect(page.getByLabel('Chief of staff')).toHaveValue(String(chief.id)); // saved, not just shown
    await page.getByLabel('Chief of staff').selectOption({ label: 'None' });
    await expect(page.getByText('e2e-worker reports to your chief of staff, and none is picked')).toBeVisible();
  } finally {
    for (const a of [worker, chief]) expect.soft((await page.request.delete(`/ui/api/agents/${a.id}`, { headers })).ok()).toBe(true);
  }
});
