import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { audit } from './fresh';
import { writeHeaders } from './helpers';

// Add to knowledge's guided setup (#59): with an agent but nothing that files your reading, Add to knowledge opens the
// setup over the article. Esc closes it and nothing is made; then each step in turn, the vault preselected, the folder
// knowledge/ for a vault without one, a new curator from loam's soul, what it may do, your chief of staff, when it runs,
// and one Set it up, which says when it runs, queues the article and goes back to it. server.py's fake Ingest.git, as
// knowledge-queue.spec.ts; it leaves nothing behind. On a desktop and at 360 px, where it fills the screen.
const URL = 'https://github.test/work-account/Ingest.git';
const TITLE = 'On base rates';

type Made = { vault: number; chief: number; doc: string; headers: Record<string, string> };
type Agent = { id: number; name: string };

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
  const chief = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-chief', scopes: ['write'] } });
  expect(chief.status()).toBe(201);
  const doc = (await (await page.request.post('/e2e/library', { data: { title: TITLE, html: '<p>Base rates beat stories.</p>' } })).json()).id as string;
  return { vault, chief: (await chief.json()).id, doc, headers };
}

async function tearDown(page: Page, m: Made | null) {
  if (!m) return;
  const { headers } = m;
  const del = async (path: string) => expect.soft((await page.request.delete(`/ui/api${path}`, { headers })).ok(), path).toBe(true);
  const jobs = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs as { id: number }[];
  for (const j of jobs) await del(`/ingest/jobs/${j.id}`);
  await del(`/reading/documents/${m.doc}/knowledge`);
  expect.soft((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: null } })).ok()).toBe(true);
  for (const a of (await (await page.request.get('/ui/api/agents')).json()).agents as Agent[]) {
    const tasks = (await (await page.request.get(`/ui/api/goals?assignee_id=${a.id}&open=true`)).json()).goals as { id: string }[];
    for (const t of tasks) await del(`/goals/${t.id}?apply=following`);
    await del(`/agents/${a.id}`);
  }
  for (const s of (await (await page.request.get('/ui/api/skills')).json()).skills as { id: number }[]) await del(`/skills/${s.id}`);
  await del(`/integrations/${m.vault}`);
  expect.soft((await page.request.delete('/e2e/library')).status()).toBe(204);
}

const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);

async function guided(page: Page, m: Made, phone: boolean) {
  await page.goto(`/#/reader/${m.doc}/highlights`);
  const add = page.getByRole('group', { name: 'This article' }).getByRole('group', { name: 'Add to knowledge' });
  await add.getByRole('button', { name: 'Add to knowledge' }).click();
  const dialog = page.getByRole('dialog', { name: 'Set up Add to knowledge' });
  const heading = (name: string) => dialog.getByRole('heading', { name, level: 3 });
  const next = () => dialog.getByRole('button', { name: 'Continue' }).click();

  // Esc closes it, nothing made, the focus back on Add to knowledge.
  await expect(heading('Where your reading goes')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(add.getByRole('button', { name: 'Add to knowledge' })).toBeFocused();
  expect(((await (await page.request.get('/ui/api/agents')).json()).agents as Agent[]).map((a) => a.name)).toEqual(['e2e-chief']);

  await add.getByRole('button', { name: 'Add to knowledge' }).click();
  await expect(dialog).toContainText('Step 1 of 7');
  if (phone) expect((await dialog.boundingBox())!.width).toBe(page.viewportSize()!.width); // full screen
  await expect(dialog.getByLabel('Vault')).toHaveValue(/.+/); // the one vault, preselected
  await expect(dialog).toContainText('Every agent with access to that vault can read what’s filed there');
  await expect(dialog.getByLabel('Folder for the curator’s notes')).toHaveValue('knowledge/');
  await fits(page);
  await next();

  await expect(heading('Which notes the curator files too')).toBeFocused();
  await expect(dialog.getByRole('checkbox', { name: 'Notes in Ingest' })).toBeChecked();
  await expect(dialog.getByLabel('Folders in Ingest')).toHaveValue('Daily/**');
  await next();

  await expect(heading('Your curator')).toBeFocused();
  await expect(dialog.getByRole('radio', { name: 'A new curator' })).toBeChecked();
  await expect(dialog.getByLabel('Name')).toHaveValue('Curator');
  await expect(dialog.getByRole('textbox', { name: 'Soul' })).toHaveValue(/^---\nname: curator\n[\s\S]*You are the curator/);
  await fits(page);
  await next();

  await expect(heading('What it may do')).toBeFocused();
  await expect(dialog).toContainText('It can’t send mail or messages.');
  await expect(dialog.getByRole('region', { name: 'What Curator may do' })).toContainText('your articles, newsletters and highlights');
  await expect(dialog.getByLabel('Clearance')).toHaveValue('restricted');
  await audit(page);
  await next();

  await expect(heading('Your chief of staff')).toBeFocused();
  await dialog.getByLabel('Chief of staff').selectOption({ label: 'e2e-chief' });
  await next();

  await expect(heading('When it runs')).toBeFocused();
  await expect(dialog.getByLabel('Filing, every evening at')).toHaveValue('21:00');
  await expect(dialog.getByLabel('Vault lint, every week on')).toHaveValue('sun');
  await next();

  await expect(heading('Check and set up')).toBeFocused();
  const summary = dialog.getByRole('list', { name: 'What Set it up does' });
  await expect(summary).toContainText('Your curator: a new agent, Curator, with the skill curate-knowledge.');
  await expect(summary).toContainText('Its reports go to e2e-chief.');
  await fits(page);
  await audit(page);
  await dialog.getByRole('button', { name: 'Set it up' }).click();

  await expect(heading('It’s set up')).toBeFocused();
  await expect(dialog.getByRole('status')).toHaveText(
    /^Knowledge intake is scheduled: (tonight|tomorrow) at 21:00\. The vault lint runs every Sunday at 20:00\. This article is queued for the curator\.$/);
  await dialog.getByRole('button', { name: 'Back to the article' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(add).toContainText('Queued for tonight');
  await expect(add.getByRole('button', { name: 'Undo' })).toBeFocused();
  const state = await (await page.request.get(`/ui/api/reading/documents/${m.doc}/knowledge`)).json();
  expect(state).toMatchObject({ state: 'waiting', available: true, setup_complete: true });
  const skills = (await (await page.request.get('/ui/api/skills')).json()).skills as { name: string; used_by: Agent[] }[];
  expect(skills.map((s) => [s.name, s.used_by.map((a) => a.name)])).toEqual([['curate-knowledge', ['Curator']]]);
}

test('add to knowledge with nothing set up opens the guided setup, which sets it up and queues the article', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    await guided(page, m, false);
  } finally {
    await tearDown(page, m);
  }
});

test.describe('at 360 px', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the guided setup fills a phone’s screen', async ({ page }) => {
    let m: Made | null = null;
    try {
      m = await setUp(page);
      await guided(page, m, true);
    } finally {
      await tearDown(page, m);
    }
  });
});
