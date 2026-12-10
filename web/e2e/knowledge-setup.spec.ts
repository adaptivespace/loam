import type { Page } from '@playwright/test';
import { enterCode, expect, freshCode, test } from './fixtures';
import { audit } from './fresh';
import { writeHeaders } from './helpers';

// Add to knowledge's guided setup (#59): with an agent but nothing that files your reading, Add to knowledge opens the
// setup over the article. Esc closes it and nothing is made; then each step in turn, the vault preselected, the folder
// knowledge/ for a vault without one, a new curator from loam's soul, what it may do, your chief of staff, when it runs,
// and one Set it up, which says when it runs, queues the article and goes back to it, on a desktop and at 360 px, where
// it fills the screen. On a desktop too: an agent you have as the curator, raised to Private with the 6-digit code; and a
// setup changed in Settings meanwhile, said in words and set up from what it is now; and a private vault's notes as a
// source, which would wait at a new curator's clearance: left out, or the clearance raised. server.py's fake Ingest.git, as
// knowledge-queue.spec.ts; it leaves nothing behind.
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
  await expect(dialog).toContainText('loam’s curator, named Curator,');
  await expect(dialog.getByRole('textbox', { name: 'Soul' })).toBeHidden(); // folded: nothing to change unless you want to
  await dialog.getByText('Change its instructions').click();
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

/** The setup opened from the article's Add to knowledge, and its helpers. */
async function opened(page: Page, m: Made) {
  await page.goto(`/#/reader/${m.doc}/highlights`);
  const add = page.getByRole('group', { name: 'This article' }).getByRole('group', { name: 'Add to knowledge' });
  await add.getByRole('button', { name: 'Add to knowledge' }).click();
  const dialog = page.getByRole('dialog', { name: 'Set up Add to knowledge' });
  const heading = (name: string) => dialog.getByRole('heading', { name, level: 3 });
  const next = async (from: string) => {
    await expect(heading(from)).toBeVisible();
    await dialog.getByRole('button', { name: 'Continue' }).click();
  };
  return { add, dialog, heading, next };
}

test('an agent you have as the curator, raised to Private, asks for the 6-digit code', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    const filer = await page.request.post('/ui/api/agents', { headers: m.headers, data: { name: 'e2e-filer', scopes: ['assigned', 'write'] } });
    expect(filer.status()).toBe(201);
    const { add, dialog, heading, next } = await opened(page, m);
    await next('Where your reading goes');
    await next('Which notes the curator files too');
    await dialog.getByRole('radio', { name: 'An agent you have' }).check();
    await dialog.getByRole('combobox', { name: 'Agent' }).selectOption({ label: 'e2e-filer' });
    await next('Your curator');
    await expect(heading('What it may do')).toBeFocused();
    await expect(dialog).toContainText('e2e-filer keeps what it may do now.');
    await expect(dialog).not.toContainText('It can’t send mail or messages.');
    await expect(dialog.getByRole('region', { name: 'What changes' })).toContainText('Wider');
    await dialog.getByLabel('Clearance').selectOption('private');
    await expect(dialog).toContainText('so Set it up asks for the 6-digit code your authenticator shows');
    await next('What it may do');
    await expect(dialog.getByLabel('Chief of staff')).not.toContainText('e2e-filer'); // never its own chief of staff
    await dialog.getByLabel('Chief of staff').selectOption({ label: 'e2e-chief' });
    await next('Your chief of staff');
    await next('When it runs');
    await expect(dialog.getByRole('list', { name: 'What Set it up does' })).toContainText('Your curator: e2e-filer, an agent you have, with the skill curate-knowledge.');
    await dialog.getByRole('button', { name: 'Set it up' }).click();
    await enterCode(page);
    await expect(heading('It’s set up')).toBeFocused();
    await dialog.getByRole('button', { name: 'Back to the article' }).click();
    await expect(add).toContainText('Queued for tonight');
    const agent = await (await page.request.get(`/ui/api/agents/${(await filer.json()).id}`)).json();
    expect(agent).toMatchObject({ clearance: 'private', vault_grants: [{ vault_id: m.vault, level: 'write' }] });
    expect(agent.scopes).toContain('reading');
    expect(agent.skills).toHaveLength(1);
  } finally {
    await tearDown(page, m);
  }
});

/** A private vault's notes as a source: at a new curator's clearance they'd wait. As the only notes, Choose other
 *  notes goes back to them; beside others, Leave it out; then Raise to Private, with the code. */
async function sourceClearance(page: Page) {
  let m: Made | null = null;
  let lint: number | null = null;
  try {
    m = await setUp(page);
    const made = await page.request.post('/ui/api/integrations', { headers: m.headers, data: { code: await freshCode(),
      kind: 'vault', name: 'Lint', permission: 'read_write', default_tags: ['home'], interval_s: 3600,
      config: { url: 'https://github.test/work-account/Lint.git', level: 'private' }, secret_refs: { token: 'TEST_LINT_VAULT_TOKEN' } } });
    expect(made.status(), await made.text()).toBe(201);
    lint = (await made.json()).id as number;
    expect((await page.request.patch(`/ui/api/integrations/${lint}`, { headers: m.headers, data: { enabled: true } })).status()).toBe(200);
    const { add, dialog, heading, next } = await opened(page, m);
    await dialog.getByLabel('Vault').selectOption({ label: 'Ingest' });
    await next('Where your reading goes');
    await dialog.getByRole('checkbox', { name: 'Notes in Ingest' }).uncheck();
    await dialog.getByRole('checkbox', { name: 'Notes in Lint' }).check();
    await next('Which notes the curator files too');
    await next('Your curator');
    const warning = dialog.getByRole('alert').filter({ hasText: 'they’d wait and never be filed' });
    await expect(warning).toContainText('Cleared to restricted, Curator can’t read the notes from Lint (private)');
    await expect(warning).toContainText('or choose other notes for it to file.');
    await expect(dialog.getByRole('button', { name: 'Continue' })).toBeDisabled(); // never raised for you
    await expect(warning.getByRole('button', { name: 'Leave Lint out' })).toHaveCount(0); // the only notes it files
    await fits(page);
    await audit(page);
    await warning.getByRole('button', { name: 'Choose other notes' }).click();
    await expect(heading('Which notes the curator files too')).toBeFocused();
    await dialog.getByRole('checkbox', { name: 'Notes in Ingest' }).check();
    await next('Which notes the curator files too');
    await next('Your curator');
    await expect(warning).toContainText(', or leave them out.');
    await warning.getByRole('button', { name: 'Leave Lint out' }).click();
    await expect(warning).toHaveCount(0);
    await expect(dialog.getByLabel('Clearance')).toHaveValue('restricted');
    await dialog.getByRole('button', { name: 'Back' }).click();
    await dialog.getByRole('button', { name: 'Back' }).click();
    await dialog.getByRole('checkbox', { name: 'Notes in Lint' }).check();
    await next('Which notes the curator files too');
    await next('Your curator');
    await warning.getByRole('button', { name: 'Raise to Private' }).click();
    await expect(warning).toHaveCount(0);
    await expect(dialog).toContainText('so Set it up asks for the 6-digit code your authenticator shows');
    await next('What it may do');
    await dialog.getByLabel('Chief of staff').selectOption({ label: 'e2e-chief' });
    await next('Your chief of staff');
    await next('When it runs');
    await dialog.getByRole('button', { name: 'Set it up' }).click();
    await enterCode(page);
    await expect(heading('It’s set up')).toBeFocused();
    await dialog.getByRole('button', { name: 'Back to the article' }).click();
    await expect(add).toContainText('Queued for tonight');
    const curator = ((await (await page.request.get('/ui/api/agents')).json()).agents as (Agent & { clearance: string })[]).find((a) => a.name === 'Curator');
    expect(curator?.clearance).toBe('private');
    const jobs = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs as { sources: { vault_id: number }[] }[];
    expect(jobs[0].sources.map((x) => x.vault_id).sort()).toEqual([m.vault, lint].sort());
  } finally {
    await tearDown(page, m);
    if (m && lint !== null) expect.soft((await page.request.delete(`/ui/api/integrations/${lint}`, { headers: m.headers })).ok()).toBe(true);
  }
}

test('notes from a vault above the curator’s clearance: left out, or the clearance raised with the code', async ({ page }) => sourceClearance(page));

test('a setup changed in Settings meanwhile is said, and set up from what it is now', async ({ page }) => {
  let m: Made | null = null;
  try {
    m = await setUp(page);
    const { add, dialog, heading, next } = await opened(page, m);
    for (const from of ['Where your reading goes', 'Which notes the curator files too', 'Your curator', 'What it may do']) await next(from);
    await dialog.getByLabel('Chief of staff').selectOption({ label: 'e2e-chief' });
    await next('Your chief of staff');
    await next('When it runs');
    // Meanwhile, in Settings: a job that files your reading, run by another agent.
    const other = await page.request.post('/ui/api/agents', { headers: m.headers, data: { name: 'e2e-other', scopes: ['assigned', 'write', 'reading'],
      vault_grants: [{ vault_id: m.vault, level: 'write' }] } });
    expect(other.status()).toBe(201);
    expect((await page.request.post('/ui/api/ingest/jobs', { headers: m.headers, data: { name: 'e2e-other-job', agent_id: (await other.json()).id,
      reader_vault_id: m.vault, sources: [{ vault_id: m.vault, patterns: ['Daily/**'], target_vault_id: m.vault }] } })).status()).toBe(201);
    await dialog.getByRole('button', { name: 'Set it up' }).click();
    await expect(dialog.getByRole('alert')).toContainText('Your reading is now filed by e2e-other.');
    await expect(heading('Where your reading goes')).toBeFocused(); // from the first step again: its folder is still to set
    await expect(dialog).toContainText('Your articles are filed as notes in Ingest.');
    await next('Where your reading goes');
    await dialog.getByLabel('Chief of staff').selectOption({ label: 'e2e-chief' });
    await next('Your chief of staff');
    await next('When it runs');
    await dialog.getByRole('button', { name: 'Set it up' }).click();
    await expect(heading('It’s set up')).toBeFocused();
    await dialog.getByRole('button', { name: 'Back to the article' }).click();
    await expect(add).toContainText('Queued for tonight');
    const names = ((await (await page.request.get('/ui/api/agents')).json()).agents as Agent[]).map((a) => a.name).sort();
    expect(names).toEqual(['e2e-chief', 'e2e-other']); // no curator made beside it
  } finally {
    await tearDown(page, m);
  }
});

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

  test('notes that would wait: the choices fit a phone', async ({ page }) => sourceClearance(page));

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
