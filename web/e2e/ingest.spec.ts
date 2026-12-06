import type { Page } from '@playwright/test';
import { enterCode, expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// the ingest's two surfaces of yours. Settings → Agents → Ingest jobs, where a job is made and kept; and Needs you
// on the Knowledge page's Changes view, a source the curator couldn't place (the test server records one, as
// finish_ingest does from a run), with its reason and a link to it, until you dismiss it. A vault of this spec's own on
// server.py's fake GitHub (Ingest.git). Each test connects it and leaves nothing behind. On a desktop and at 360 px.
const URL = 'https://github.test/work-account/Ingest.git';
const MONDAY = 'Daily/2026-11-02.md';
const REASON = 'Work or home? It reads like both.';

type Made = { vault: number; agent: number; headers: Record<string, string> };

async function setUp(page: Page): Promise<Made> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Ingest', permission: 'read_write', default_tags: ['work'], interval_s: 3600,
    config: { url: URL }, secret_refs: { token: 'TEST_INGEST_VAULT_TOKEN' } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
    { timeout: 15_000 }).toBe(1);
  const agent = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-curator', scopes: ['write'], vault_grants: [{ vault_id: vault, level: 'write' }] } });
  expect(agent.status()).toBe(201);
  return { vault, agent: (await agent.json()).id, headers };
}

async function tearDown(page: Page, m: Made | null) {
  if (!m) return;
  const jobs = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs as { id: number; name: string }[];
  for (const j of jobs.filter((j) => j.name.startsWith('e2e'))) expect.soft((await page.request.delete(`/ui/api/ingest/jobs/${j.id}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft([204, 404]).toContain((await page.request.delete(`/ui/api/agents/${m.agent}`, { headers: m.headers })).status()); // 404: the test deleted it
  expect.soft((await page.request.delete(`/ui/api/integrations/${m.vault}`, { headers: m.headers })).ok()).toBe(true);
}

async function makeJob(page: Page) {
  await page.goto('/#/settings/agents');
  const section = page.getByRole('region', { name: 'Ingest jobs' });
  await section.getByRole('button', { name: 'New job' }).click();
  const form = section.getByRole('form', { name: 'New job' });
  await form.getByLabel('Job name').fill('e2e-daily');
  await form.getByLabel('Run by').selectOption({ label: 'e2e-curator' });
  await form.getByLabel('Patterns').fill('Daily/** Inputs/**');
  await form.getByLabel('Sources a run').fill('5');
  await form.getByLabel('Changed since').fill('');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Saved e2e-daily' })).toBeVisible();
  const jobs = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs;
  const job = jobs.find((j: { name: string }) => j.name === 'e2e-daily');
  const agents = (await (await page.request.get('/ui/api/agents')).json()).agents as { id: number; name: string }[];
  expect(job).toMatchObject({ cap: 5, since: null, agent_id: agents.find((a) => a.name === 'e2e-curator')!.id, sources: [{ patterns: ['Daily/**', 'Inputs/**'] }] });
  await page.reload();
  await expect(section.getByRole('form', { name: 'Job e2e-daily' }).getByLabel('Patterns')).toHaveValue('Daily/** Inputs/**');
  return job.id as number;
}

async function needsYou(page: Page, m: Made, job: number) {
  expect((await page.request.post('/e2e/ingest/review', { data: { job_id: job, agent_id: m.agent, vault_id: m.vault, path: MONDAY, reason: REASON } })).ok()).toBe(true);
  await page.goto('/#/knowledge');
  await page.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
  const needs = page.getByRole('region', { name: 'Needs you' });
  await expect(needs.getByRole('listitem')).toHaveCount(1);
  await expect(needs).toContainText(REASON);
  await expect(needs).toContainText('e2e-curator · e2e-daily');
  await expect(needs.getByRole('link', { name: MONDAY })).toHaveAttribute('href', `#/knowledge/${m.vault}/n/${encodeURIComponent(MONDAY)}`);
  await needs.getByRole('button', { name: 'Dismiss' }).click();
  await expect(needs).toHaveCount(0);
  await expect.poll(async () => (await (await page.request.get('/ui/api/ingest/review')).json()).review).toEqual([]);
}

test('make an ingest job in Settings → Agents, then dismiss a source that needs you on Changes', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    const job = await makeJob(page);
    await needsYou(page, m, job);
    // Its agent deleted, the job shows so, and saving it asks for a live one.
    expect((await page.request.delete(`/ui/api/agents/${m.agent}`, { headers: m.headers })).status()).toBe(204);
    await page.goto('/#/settings/agents');
    const form = page.getByRole('region', { name: 'Ingest jobs' }).getByRole('form', { name: 'Job e2e-daily' });
    await expect(form.getByLabel('Run by').locator('option:checked')).toHaveText('(deleted agent)');
    await form.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'choose the agent that runs it' })).toBeVisible();
  } finally {
    await tearDown(page, m);
  }
});

// the vault raised to private, above its curator's clearance (restricted, a new agent's): its job's source
// is held, and Needs you names the vault with loam's reason and the way out, a link to the curator's Access. Its clearance
// raised to private there (with the 6-digit code), the row is gone.
test('a source above its curator’s clearance is in Needs you until its clearance is raised', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    expect((await page.request.post('/ui/api/ingest/jobs', { headers: m.headers, data: { name: 'e2e-held', agent_id: m.agent,
      sources: [{ vault_id: m.vault, patterns: ['Daily/**'], target_vault_id: m.vault }] } })).status()).toBe(201);
    const { config } = await (await page.request.get(`/ui/api/integrations/${m.vault}`)).json();
    expect((await page.request.patch(`/ui/api/integrations/${m.vault}`, { headers: m.headers,
      data: { code: await freshCode(), config: { ...config, level: 'private' } } })).ok()).toBe(true);
    await page.goto('/#/knowledge');
    await page.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
    const needs = page.getByRole('region', { name: 'Needs you' });
    await expect(needs).toContainText('1 source waits: Ingest is private, above e2e-curator\'s clearance (restricted). Raise'
      + ' e2e-curator\'s clearance to private, or lower Ingest to restricted.');
    await expect(needs).toContainText('e2e-curator · e2e-held');
    await needs.getByRole('link', { name: 'e2e-curator’s Access' }).click();
    await expect(page).toHaveURL(new RegExp(`#/settings/agents/${m.agent}/access$`));
    await page.getByRole('radiogroup', { name: 'Clearance' }).getByRole('radio', { name: 'private' }).check();
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await enterCode(page);
    await expect(page.getByRole('status').getByText(/^Saved as version 2/)).toBeVisible();
    await page.goto('/#/knowledge');
    await page.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
    await expect(page.getByRole('heading', { name: 'Last 24 hours' })).toBeVisible();
    await expect(needs).toHaveCount(0);
  } finally {
    await tearDown(page, m);
  }
});

// what Knowledge's Needs you holds waits in your Inbox too, under Needs you: a source the curator couldn't place
// (Open, Filed, Dismiss), and a job's sources held for a level, with the one place to change that. Dismissed in the
// Inbox, it's gone from Knowledge too.
test('a source that needs you, and sources held for a level, wait in your Inbox too', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    const job = await page.request.post('/ui/api/ingest/jobs', { headers: m.headers, data: { name: 'e2e-inbox', agent_id: m.agent,
      sources: [{ vault_id: m.vault, patterns: ['Daily/**'], target_vault_id: m.vault }] } });
    expect(job.status()).toBe(201);
    expect((await page.request.post('/e2e/ingest/review', { data: { job_id: (await job.json()).id, agent_id: m.agent, vault_id: m.vault, path: MONDAY,
      reason: REASON } })).ok()).toBe(true);
    const { config } = await (await page.request.get(`/ui/api/integrations/${m.vault}`)).json();
    expect((await page.request.patch(`/ui/api/integrations/${m.vault}`, { headers: m.headers,
      data: { code: await freshCode(), config: { ...config, level: 'private' } } })).ok()).toBe(true);
    await page.goto('/#/inbox');
    const rows = page.getByRole('list', { name: 'Inbox' }).locator(':scope > li');
    const question = rows.filter({ hasText: REASON });
    await expect(question.locator('.kind')).toHaveText('Needs you');
    await expect(question).toContainText(`e2e-curator couldn’t file “${MONDAY}”: where should it go?`);
    await expect(question.getByRole('link', { name: 'Open' })).toHaveAttribute('href', `#/knowledge/${m.vault}/n/${encodeURIComponent(MONDAY)}`);
    const hold = rows.filter({ hasText: /waits? to be filed in Ingest/ });
    await expect(hold).toContainText('Ingest is private, above e2e-curator\'s clearance (restricted).');
    await expect(hold.getByRole('link', { name: 'e2e-curator’s Access' })).toHaveAttribute('href', `#/settings/agents/${m.agent}/access`);
    await question.getByRole('button', { name: 'Dismiss' }).click();
    await expect(question).toHaveCount(0);
    await expect.poll(async () => (await (await page.request.get('/ui/api/ingest/review')).json()).review).toEqual([]);
  } finally {
    await tearDown(page, m);
  }
});

test.describe('at 360 px', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the job form and Needs you fit a phone', async ({ page }) => {
    let m: Made | null = null;
    try {
      m = await setUp(page);
      const job = await makeJob(page);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      await needsYou(page, m, job);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    } finally {
      await tearDown(page, m);
    }
  });
});
