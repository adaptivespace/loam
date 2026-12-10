import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// Add to knowledge, on the article's end view: a reason behind its arrow, which says your highlights will lead; Undo;
// queued again with one tap; and the article's list row, Waiting for tonight and, once a run has it, Curator working. A
// job needs a vault, so this connects server.py's fake Ingest.git, as ingest.spec.ts does, and the setup's one call
// (POST /reading/knowledge/setup) gives its agent the tasks a run needs, so Add to knowledge queues rather than opening
// the setup (knowledge-setup.spec.ts); it leaves nothing behind. On a desktop and at 360 px.
const URL = 'https://github.test/work-account/Ingest.git';
const TITLE = 'On base rates';
const FIRST = 'Base rates beat stories.';
const SECOND = 'Write the base rate down first.';
const REASON = 'For the pricing work';

type Made = { vault: number; agent: number; doc: string; headers: Record<string, string> };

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
  const agent = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-curator', scopes: ['write', 'reading'], vault_grants: [{ vault_id: vault, level: 'write' }] } });
  expect(agent.status()).toBe(201);
  const agentId = (await agent.json()).id as number;
  const job = await page.request.post('/ui/api/ingest/jobs', { headers, data: {
    name: 'e2e-knowledge', agent_id: agentId, reader_vault_id: vault, sources: [{ vault_id: vault, patterns: ['Daily/**'], target_vault_id: vault }] } });
  expect(job.status()).toBe(201);
  const setUp = await page.request.post('/ui/api/reading/knowledge/setup', { headers, data: { agent_id: agentId } });
  expect(setUp.status(), await setUp.text()).toBe(200);
  expect((await setUp.json()).available).toBe(true);
  const doc = (await (await page.request.post('/e2e/library', { data: { title: TITLE, html: `<p>${FIRST} Most forecasts ignore them.</p><p>${SECOND}</p>` } })).json()).id as string;
  for (const content of [FIRST, SECOND]) {
    expect((await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers, data: { content } })).status()).toBe(201);
  }
  return { vault, agent: agentId, doc, headers };
}

async function tearDown(page: Page, m: Made | null) {
  if (!m) return;
  const jobs = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs as { id: number; name: string }[];
  for (const j of jobs.filter((j) => j.name.startsWith('e2e'))) expect.soft((await page.request.delete(`/ui/api/ingest/jobs/${j.id}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft((await page.request.delete(`/ui/api/reading/documents/${m.doc}/knowledge`, { headers: m.headers })).ok()).toBe(true); // no job now, so nothing holds it
  const tasks = (await (await page.request.get(`/ui/api/goals?assignee_id=${m.agent}&open=true`)).json()).goals as { id: string }[];
  for (const t of tasks) expect.soft((await page.request.delete(`/ui/api/goals/${t.id}?apply=following`, { headers: m.headers })).status()).toBe(204);
  expect.soft((await page.request.delete(`/ui/api/agents/${m.agent}`, { headers: m.headers })).status()).toBe(204);
  expect.soft((await page.request.delete(`/ui/api/integrations/${m.vault}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft((await page.request.delete('/e2e/library')).status()).toBe(204);
}

const knowledge = async (page: Page, doc: string) => (await page.request.get(`/ui/api/reading/documents/${doc}/knowledge`)).json();
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);

/** Queue it with a reason from its end view, Undo, and queue it again with one tap. */
async function queueUndoQueue(page: Page, m: Made) {
  await page.goto(`/#/reader/${m.doc}/highlights`);
  const row = page.getByRole('group', { name: 'This article' });
  const group = row.getByRole('group', { name: 'Add to knowledge' });
  await expect(group.getByRole('button', { name: 'Add to knowledge' })).toBeVisible();
  await group.getByRole('button', { name: 'Why it matters' }).click();
  const form = row.getByRole('form', { name: 'Why it matters' });
  await expect(form).toContainText('Your 2 highlights lead. The rest of the article is context.');
  await form.getByLabel('Why it matters').press('Escape');
  await expect(form).toHaveCount(0);
  await expect(group.getByRole('button', { name: 'Why it matters' })).toBeFocused();
  await group.getByRole('button', { name: 'Why it matters' }).click();
  await form.getByLabel('Why it matters').fill(REASON);
  await fits(page);
  await form.getByRole('button', { name: 'Add to knowledge' }).click();
  await expect(group).toContainText('Queued for tonight');
  await expect(form).toHaveCount(0);
  await expect(group.getByRole('button', { name: 'Undo' })).toBeFocused();
  await fits(page);
  expect(await knowledge(page, m.doc)).toMatchObject({ state: 'waiting', reason: REASON });
  await group.getByRole('button', { name: 'Undo' }).click();
  await expect(group.getByRole('button', { name: 'Add to knowledge' })).toBeFocused();
  expect(await knowledge(page, m.doc)).toMatchObject({ state: 'none', reason: '' });
  await group.getByRole('button', { name: 'Add to knowledge' }).click();
  await expect(group).toContainText('Queued for tonight');
  expect(await knowledge(page, m.doc)).toMatchObject({ state: 'waiting', reason: '' });
}

/** The article's list row: Waiting for tonight, then, once a run has it, Curator working, with no Undo on its end view. */
async function listRow(page: Page, m: Made) {
  await page.goto('/#/reader');
  const item = page.locator('a.list-row').filter({ hasText: TITLE });
  await expect(item).toContainText('Waiting for tonight');
  await fits(page);
  expect((await page.request.post('/e2e/ingest/take', { data: { document_id: m.doc, agent_id: m.agent } })).ok()).toBe(true);
  await page.reload();
  await expect(item).toContainText('Curator working');
  await fits(page);
  await page.goto(`/#/reader/${m.doc}/highlights`);
  const group = page.getByRole('group', { name: 'This article' }).getByRole('group', { name: 'Add to knowledge' });
  await expect(group).toContainText('Curator working');
  await expect(group.getByRole('button', { name: 'Undo' })).toHaveCount(0);
  const refused = await page.request.delete(`/ui/api/reading/documents/${m.doc}/knowledge`, { headers: m.headers });
  expect(refused.status()).toBe(409);
}

test('add an article to knowledge with a reason, undo it, add it again; its list row says where it stands', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    await queueUndoQueue(page, m);
    await listRow(page, m);
  } finally {
    await tearDown(page, m);
  }
});

test.describe('at 360 px', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('add to knowledge and its list row fit a phone', async ({ page }) => {
    let m: Made | null = null;
    try {
      m = await setUp(page);
      await queueUndoQueue(page, m);
      await listRow(page, m);
    } finally {
      await tearDown(page, m);
    }
  });
});
