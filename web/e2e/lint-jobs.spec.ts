import type { APIRequestContext, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// Settings → Agents → Lint jobs, where you say which vault the curator looks over as a whole and which agent
// does; and a problem its run sent you, in Needs you beside a source the ingest couldn't place (the test server records
// each, as finish_lint and finish_ingest do from a run), filed or dismissed there. A vault of server.py's fake GitHub
// (Ingest.git, as ingest.spec.ts connects it); each test connects it and leaves nothing behind. On a desktop and at 360 px.
// And a pass in Knowledge → Changes' changelog: a real run of the linting agent (an orchestrator token starts it; its run
// token reads the problems and writes, as the runner would) mends a link in a note you wrote and asks you about another
// problem, in a vault of this spec's own (Lint.git), each test's note a name of its own, since the runs' fixes stay there.
const URL = 'https://github.test/work-account/Ingest.git';
const PASS_URL = 'https://github.test/work-account/Lint.git';
const FIXED = 'Points the link at Base rates, the note it meant.';
const QUESTION = 'No obvious home: <b>merge</b> it into Base rates?';

type Made = { vault: number; agent: number; headers: Record<string, string> };

const noteHref = (vault: number, path: string) => `#/knowledge/${vault}/n/${encodeURIComponent(path)}`;
const notePath = (path: string) => path.split('/').map(encodeURIComponent).join('/');
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);

async function setUp(page: Page, url = URL, secret = 'TEST_INGEST_VAULT_TOKEN'): Promise<Made> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Linted', permission: 'read_write', default_tags: ['work'], interval_s: 3600,
    config: { url, lint_paths: ['Knowledge/'] }, secret_refs: { token: secret } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  const agent = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-linter', scopes: ['write'], vault_grants: [{ vault_id: vault, level: 'write' }] } });
  expect(agent.status()).toBe(201);
  return { vault, agent: (await agent.json()).id, headers };
}

async function tearDown(page: Page, m: Made | null) {
  if (!m) return;
  const jobs = (await (await page.request.get('/ui/api/lint/jobs')).json()).jobs as { id: number; vault_id: number }[];
  for (const j of jobs.filter((j) => j.vault_id === m.vault)) expect.soft((await page.request.delete(`/ui/api/lint/jobs/${j.id}`, { headers: m.headers })).ok()).toBe(true);
  const ingest = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs as { id: number; name: string }[];
  for (const j of ingest.filter((j) => j.name === 'e2e-lint-daily')) expect.soft((await page.request.delete(`/ui/api/ingest/jobs/${j.id}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft((await page.request.delete(`/ui/api/agents/${m.agent}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft((await page.request.delete(`/ui/api/integrations/${m.vault}`, { headers: m.headers })).ok()).toBe(true);
}

/** Make the vault's lint job in Settings, see it kept, then delete it there. */
async function makeAndDelete(page: Page, m: Made) {
  await page.goto('/#/settings/agents');
  const section = page.getByRole('region', { name: 'Lint jobs' });
  await section.getByRole('button', { name: 'New lint job' }).click();
  const form = section.getByRole('form', { name: 'New lint job' });
  await form.getByLabel('Vault').selectOption({ label: 'Linted' });
  await form.getByLabel('Run by').selectOption({ label: 'e2e-linter' });
  await form.getByLabel('Problems a run').fill('7');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Saved the lint of Linted' })).toBeVisible();
  const jobs = (await (await page.request.get('/ui/api/lint/jobs')).json()).jobs;
  expect(jobs.find((j: { vault_id: number }) => j.vault_id === m.vault)).toMatchObject({ agent_id: m.agent, cap: 7 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
  await page.reload();
  const kept = section.getByRole('form', { name: 'Lint job Linted' });
  await expect(kept.getByLabel('Problems a run')).toHaveValue('7');
  // A second one for the vault is refused, with why.
  await section.getByRole('button', { name: 'New lint job' }).click();
  const twice = section.getByRole('form', { name: 'New lint job' });
  await twice.getByLabel('Vault').selectOption({ label: 'Linted' });
  await twice.getByLabel('Run by').selectOption({ label: 'e2e-linter' });
  await twice.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Linted has a lint job already' })).toBeVisible();
  await twice.getByRole('button', { name: 'Delete' }).click();
  await twice.getByRole('button', { name: 'Delete' }).click();
  await kept.getByRole('button', { name: 'Delete' }).click();
  await kept.getByRole('button', { name: 'Delete' }).click();
  await expect(kept).toHaveCount(0);
  await expect.poll(async () => (await (await page.request.get('/ui/api/lint/jobs')).json()).jobs.filter((j: { vault_id: number }) => j.vault_id === m.vault)).toEqual([]);
}

/** A lint problem and an ingest source wait in Needs you together: dismiss the one, file the other. */
async function needsYou(page: Page, m: Made) {
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === m.vault)?.note_count,
    { timeout: 15_000 }).toBe(1);
  const lint = await page.request.post('/ui/api/lint/jobs', { headers: m.headers, data: { vault_id: m.vault, agent_id: m.agent } });
  expect(lint.status()).toBe(201);
  const ingest = await page.request.post('/ui/api/ingest/jobs', { headers: m.headers, data: {
    name: 'e2e-lint-daily', agent_id: m.agent, sources: [{ vault_id: m.vault, patterns: ['Daily/**'], target_vault_id: m.vault }] } });
  expect(ingest.status()).toBe(201);
  expect((await page.request.post('/e2e/lint/review', { data: { job_id: (await lint.json()).id, agent_id: m.agent, vault_id: m.vault,
    path: 'Knowledge/Concepts/Sunk cost.md', rule: 'orphan', reason: 'No obvious home for it.' } })).ok()).toBe(true);
  expect((await page.request.post('/e2e/ingest/review', { data: { job_id: (await ingest.json()).id, agent_id: m.agent, vault_id: m.vault,
    path: 'Daily/2026-11-02.md', reason: 'Work or home?' } })).ok()).toBe(true);
  await page.goto('/#/knowledge');
  await page.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
  const needs = page.getByRole('region', { name: 'Needs you' });
  await expect(needs.getByRole('listitem')).toHaveCount(2);
  const problem = needs.getByRole('listitem').filter({ hasText: 'No obvious home for it.' });
  await expect(problem).toContainText('e2e-linter · lint: orphan');
  await expect(problem.getByRole('link', { name: 'Knowledge/Concepts/Sunk cost.md' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
  await problem.getByRole('button', { name: 'Dismiss' }).click();
  await expect(needs.getByRole('listitem')).toHaveCount(1);
  await expect(needs).toContainText('Work or home?');
  await needs.getByRole('button', { name: 'Filed' }).click();
  await expect(needs).toHaveCount(0);
  await expect.poll(async () => (await (await page.request.get('/ui/api/ingest/review')).json()).review).toEqual([]);
}

/** The linting agent's weekly run, as its runtime would make it, on a note you just wrote: it mends the note's broken link,
 *  asks you about its being an orphan and skips the rest. Then Changes' changelog has the pass as one entry: its counts,
 *  the note with its sentence and diff, the question as text, leading to Needs you, where you dismiss it; the run's commit
 *  is in the pass, your own a row of its own. */
async function lintPass(page: Page, starter: APIRequestContext, m: Made) {
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === m.vault)?.note_count,
    { timeout: 15_000 }).toBeGreaterThanOrEqual(1);
  const job = await page.request.post('/ui/api/lint/jobs', { headers: m.headers, data: { vault_id: m.vault, agent_id: m.agent } });
  expect(job.status()).toBe(201);
  const title = `Sunk cost ${Date.now()}`, path = `Knowledge/Concepts/${title}.md`;
  const yours = await page.request.put(`/ui/api/vaults/${m.vault}/notes/${notePath(path)}`, { headers: m.headers, data: {
    body: `---\ntitle: ${title}\ntype: concept\n---\n# ${title}\nSee [[Base rate]].\n` } });
  expect(yours.status(), await yours.text()).toBe(201);

  const token = await (await page.request.post('/ui/api/orchestrator/tokens', { headers: m.headers })).json();
  try {
    expect((await page.request.post(`/ui/api/agents/${m.agent}/run-now`, { headers: m.headers })).ok()).toBe(true);
    const started = await starter.post(`/api/v1/agents/${m.agent}/runs`, { headers: { Authorization: `Bearer ${token.token}` } });
    expect(started.status()).toBe(201);
    const { run_id, run_token } = await started.json();
    const auth = { Authorization: `Bearer ${run_token}` };
    const got = await (await starter.get(`/api/v1/vaults/${m.vault}/lint/inputs`, { headers: auth })).json();
    const mine = (got.problems as { path: string; sha: string; rule: string; key: string }[]).filter((p) => p.path === path);
    const broken = mine.find((p) => p.rule === 'broken_link')!, orphan = mine.find((p) => p.rule === 'orphan')!;
    expect(broken && orphan).toBeTruthy();
    const api = `/api/v1/vaults/${m.vault}/notes/${notePath(path)}`;
    const now = await (await starter.get(api, { headers: auth })).json();
    expect((await starter.put(api, { headers: auth, data: { body: now.body.replace('[[Base rate]]', '[[Base rates]]'), etag: now.etag } })).status()).toBe(200);
    const one = (p: typeof broken, outcome: string, more = {}) => ({ path: p.path, sha: p.sha, rule: p.rule, key: p.key, outcome, ...more });
    const reported = await starter.post(`/api/v1/lint/${(await job.json()).id}`, { headers: auth, data: { problems: [
      one(broken, 'fixed', { notes: [{ vault_id: m.vault, path, changed: FIXED }] }), one(orphan, 'review', { reason: QUESTION }),
      ...mine.filter((p) => p !== broken && p !== orphan).map((p) => one(p, 'skipped'))] } });
    expect(reported.status(), await reported.text()).toBe(200);
    expect((await starter.post(`/api/v1/runs/${run_id}/end`, { headers: auth, data: { status: 'ok', summary: 'Linted' } })).ok()).toBe(true);
    const skipped = mine.length - 2;

    await page.goto('/#/knowledge');
    const list = page.getByRole('complementary', { name: 'Notes' });
    await list.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
    const log = list.getByRole('region', { name: 'Last 24 hours' });
    const pass = log.getByRole('listitem').filter({ hasText: 'Vault lint · e2e-linter' });
    await expect(pass).toHaveCount(1);
    await expect(pass).toContainText(`Fixed 1, 1 needs you${skipped ? `, ${skipped} skipped` : ''}`);
    await expect(pass.getByRole('link', { name: title, exact: true }).first()).toHaveAttribute('href', noteHref(m.vault, path));
    await expect(pass).toContainText(`Updated · concept · fixed: broken link · diff ${FIXED}`);
    await expect(pass).toContainText(`${title} · orphan: ${QUESTION}`); // the agent's words, as text: no tag in them is HTML
    await expect(pass.locator('b')).toHaveCount(0);
    // The run's commit is the pass's; yours, writing the note, is a row of its own.
    await expect(log.getByRole('listitem').filter({ hasText: 'e2e-linter (run' })).toHaveCount(0);
    await expect(log.getByRole('listitem').filter({ hasText: 'You · ' }).filter({ has: page.getByRole('link', { name: path, exact: true }) })).toHaveCount(1);
    await fits(page);

    await pass.getByRole('link', { name: 'Resolve it in Needs you' }).click();
    const needs = list.getByRole('region', { name: 'Needs you' });
    await expect(list.getByRole('heading', { name: 'Needs you' })).toBeFocused();
    const asked = needs.getByRole('listitem').filter({ hasText: QUESTION });
    await expect(asked).toContainText('e2e-linter · lint: orphan');
    await fits(page);
    await asked.getByRole('button', { name: 'Dismiss' }).click();
    await expect(needs).toHaveCount(0);
    await expect(pass).toContainText(`Fixed 1${skipped ? `, ${skipped} skipped` : ''}, 1 resolved`);
    await expect(pass).toContainText(`orphan: ${QUESTION} Dismissed`);

    await pass.getByRole('link', { name: `Its diff: ${title}` }).click();
    await expect(page.getByRole('region', { name: 'Note' }).locator('pre.diff')).toContainText('+See [[Base rates]].');
    await fits(page);
  } finally {
    expect.soft((await page.request.delete(`/ui/api/orchestrator/tokens/${token.id}`, { headers: m.headers })).status()).toBe(204);
  }
}

test('make a lint job in Settings → Agents, and delete it', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    await makeAndDelete(page, m);
  } finally {
    await tearDown(page, m);
  }
});

test('a lint problem in Needs you, beside an ingest source: dismiss one, file the other', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    await needsYou(page, m);
  } finally {
    await tearDown(page, m);
  }
});

test('a lint pass in the changelog: what it fixed and what it asked you, resolved in Needs you', async ({ page, playwright, baseURL }) => {
  let m: Made | null = null;
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    m = await setUp(page, PASS_URL, 'TEST_LINT_VAULT_TOKEN');
    await lintPass(page, starter, m);
  } finally {
    await starter.dispose();
    await tearDown(page, m);
  }
});

test.describe('at 360 px', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the lint job form fits a phone', async ({ page }) => {
    let m: Made | null = null;
    try {
      m = await setUp(page);
      await makeAndDelete(page, m);
    } finally {
      await tearDown(page, m);
    }
  });

  test('a lint pass in the changelog fits a phone', async ({ page, playwright, baseURL }) => {
    let m: Made | null = null;
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      m = await setUp(page, PASS_URL, 'TEST_LINT_VAULT_TOKEN');
      await lintPass(page, starter, m);
    } finally {
      await starter.dispose();
      await tearDown(page, m);
    }
  });

  test('Needs you with a lint problem fits a phone', async ({ page }) => {
    let m: Made | null = null;
    try {
      m = await setUp(page);
      await needsYou(page, m);
    } finally {
      await tearDown(page, m);
    }
  });
});
