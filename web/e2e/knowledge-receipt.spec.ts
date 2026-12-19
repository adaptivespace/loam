import type { APIRequestContext, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { colophonRow, writeHeaders } from './helpers';

// what came of what the curator filed. A real run of a curator agent (an orchestrator token starts it; its run
// token reads the job and writes, as the runner would) files an article you queued and a daily note: it adds a note,
// updates one and leaves you a question. Then the article's list row says so, See what opens its receipt, and the
// receipt's question leads to Needs you; Knowledge → Changes' changelog shows the day grouped by source, your own edit
// as a plain row, Show older reaching a day before, and opens a note, a diff and the article from it. A vault of this
// spec's own on server.py's fake GitHub (Receipt.git), whose notes its runs add to: each run's new note has a name of
// its own. A second vault (Ingest.git, as ingest.spec.ts connects it) is there for Knowledge's scope: the receipt's
// question finds Needs you with the other vault picked. Back to the source: the note the run made says it came from the
// article and opens it in the Reader at the highlight it came from; the note it changed lists both its sources, latest
// first. Everything else it leaves behind goes. On a desktop and at 360 px.
const URL = 'https://github.test/work-account/Receipt.git';
const DAILY = 'Daily/2026-11-02.md';
const RATES = 'Knowledge/Concepts/Base rates.md';
const TITLE = 'Base rates, before the story';
const NEW_TITLE = 'Write the base rate first';
const MADE = 'Says to write the base rate down before the story.';
const LINKED = 'Links the new note as its practice.';
const DAILY_SAID = 'Notes the pricing review as a place to use it.';
const QUESTION = 'Work or home? <b>Both</b>, it reads.';
const OLD_QUESTION = 'An older daily note: which vault?';
const PASSAGE = 'Base rates beat stories.';
// Longer than any screen, the highlighted passage at its end: following a link to it must take you there.
const ARTICLE = `${'<p>A forecast starts from a story, and the story is usually wrong in the same way.</p>'.repeat(60)}<p>${PASSAGE} Most forecasts ignore them.</p>`;

type Made = { vault: number; other: number; agent: number; job: number; doc: string; created: string; token: number; headers: Record<string, string> };

const noteHref = (vault: number, path: string) => `#/knowledge/${vault}/n/${encodeURIComponent(path)}`;
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);

async function setUp(page: Page, starter: APIRequestContext): Promise<Made> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Receipt', permission: 'read_write', default_tags: ['work'], interval_s: 3600,
    config: { url: URL, lint_paths: ['Knowledge/'] }, secret_refs: { token: 'TEST_RECEIPT_VAULT_TOKEN' } } });  // else its sources are held
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  const second = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Other', permission: 'read_write', default_tags: ['personal'], interval_s: 3600,
    config: { url: 'https://github.test/work-account/Ingest.git' }, secret_refs: { token: 'TEST_INGEST_VAULT_TOKEN' } } });
  expect(second.status()).toBe(201);
  const other = (await second.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${other}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${other}`, { headers, data: { enabled: true } })).status()).toBe(200);
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
    { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
  const agentMade = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-curator', scopes: ['write', 'reading'], vault_grants: [{ vault_id: vault, level: 'write' }] } });
  expect(agentMade.status()).toBe(201);
  const agent = (await agentMade.json()).id as number;
  const jobMade = await page.request.post('/ui/api/ingest/jobs', { headers, data: {
    name: 'e2e-receipt', agent_id: agent, reader_vault_id: vault, sources: [{ vault_id: vault, patterns: ['Daily/**'], target_vault_id: vault }], since: null } });
  expect(jobMade.status()).toBe(201);
  const job = (await jobMade.json()).id as number;
  const doc = (await (await page.request.post('/e2e/library', { data: { title: TITLE, html: ARTICLE } })).json()).id as string;
  expect((await page.request.post(`/ui/api/reading/documents/${doc}/highlights`, { headers, data: { content: PASSAGE } })).status()).toBe(201);
  expect((await page.request.put(`/ui/api/reading/documents/${doc}/knowledge`, { headers, data: { reason: 'For the pricing work' } })).status()).toBe(200);
  const token = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
  const m = { vault, other, agent, job, doc, created: `Knowledge/Concepts/${NEW_TITLE} ${Date.now()}.md`, token: token.id as number, headers };
  await curatorRun(page, starter, m, token.token as string);
  return m;
}

/** The curator's evening run, as its runtime would make it: it reads the job, adds a note, changes another and reports
 *  the article (a question for you) and the daily note. */
async function curatorRun(page: Page, starter: APIRequestContext, m: Made, orchestrator: string) {
  expect((await page.request.post(`/ui/api/agents/${m.agent}/run-now`, { headers: m.headers })).ok()).toBe(true);
  const started = await starter.post(`/api/v1/agents/${m.agent}/runs`, { headers: { Authorization: `Bearer ${orchestrator}` } });
  expect(started.status()).toBe(201);
  const { run_id, run_token } = await started.json();
  const auth = { Authorization: `Bearer ${run_token}` };
  const inputs = await (await starter.get('/api/v1/ingest/inputs', { headers: auth, params: { job: 'e2e-receipt' } })).json();
  const article = inputs.sources.find((s: { kind: string }) => s.kind === 'article');
  const daily = inputs.sources.find((s: { path?: string }) => s.path === DAILY);
  const note = (path: string) => `/api/v1/vaults/${m.vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;
  expect((await starter.put(note(m.created), { headers: auth, data: { body: `---\ntitle: ${NEW_TITLE}\ntype: concept\n---\n# ${NEW_TITLE}\nBefore the story, the base rate.\n\n### Source\n- ${TITLE}\n` } })).status()).toBe(201);
  const rates = await (await starter.get(note(RATES), { headers: auth })).json();
  expect((await starter.put(note(RATES), { headers: auth, data: { body: `${rates.body}\nIn practice: [[${NEW_TITLE}]].\n`, etag: rates.etag } })).status()).toBe(200);
  const reported = await starter.post(`/api/v1/ingest/${m.job}`, { headers: auth, data: { sources: [
    { document_id: m.doc, sha: article.sha, outcome: 'review', reason: QUESTION, notes: [
      { vault_id: m.vault, path: m.created, changed: MADE, highlights: [article.highlights[0].id] }, { vault_id: m.vault, path: RATES, changed: LINKED }] },
    { vault_id: m.vault, path: DAILY, sha: daily.sha, outcome: 'filed', notes: [{ vault_id: m.vault, path: RATES, changed: DAILY_SAID }] },
  ] } });
  expect(reported.status(), await reported.text()).toBe(200);
  expect((await starter.post(`/api/v1/runs/${run_id}/end`, { headers: auth, data: { status: 'ok', summary: 'Filed 2 sources' } })).ok()).toBe(true);
  // Your own edit, after the run; and a question from three days ago, for Show older.
  const mine = await (await page.request.get(`/ui/api${note(DAILY).slice('/api/v1'.length)}`)).json();
  expect((await page.request.put(`/ui/api${note(DAILY).slice('/api/v1'.length)}`, { headers: m.headers, data: { body: `${mine.body}\nAsk about the base rate.\n`, etag: mine.etag } })).ok()).toBe(true);
  const old = new Date(Date.now() - 3 * 86_400_000).toISOString();
  expect((await page.request.post('/e2e/ingest/review', { data: { job_id: m.job, agent_id: m.agent, vault_id: m.vault, path: DAILY, reason: OLD_QUESTION, at: old } })).ok()).toBe(true);
}

async function tearDown(page: Page, m: Made | null) {
  if (!m) return;
  const jobs = (await (await page.request.get('/ui/api/ingest/jobs')).json()).jobs as { id: number; name: string }[];
  for (const j of jobs.filter((j) => j.name.startsWith('e2e'))) expect.soft((await page.request.delete(`/ui/api/ingest/jobs/${j.id}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft((await page.request.delete(`/ui/api/orchestrator/tokens/${m.token}`, { headers: m.headers })).status()).toBe(204);
  expect.soft((await page.request.delete(`/ui/api/agents/${m.agent}`, { headers: m.headers })).status()).toBe(204);
  for (const v of [m.vault, m.other]) expect.soft((await page.request.delete(`/ui/api/integrations/${v}`, { headers: m.headers })).ok()).toBe(true);
  expect.soft((await page.request.delete('/e2e/library')).status()).toBe(204);
}

/** The list row says what it added; See what opens the receipt; its question leads to Needs you, even with Knowledge
 *  last on the other vault, which would hide it. */
async function receipt(page: Page, m: Made) {
  await page.goto('/#/knowledge');
  await page.getByRole('radiogroup', { name: 'Which vaults' }).getByRole('radio', { name: 'Personal' }).click();
  await page.goto('/#/reader');
  const seeWhat = page.getByRole('link', { name: 'Added 1 note, updated 1 · Needs you · See what' });
  await expect(seeWhat).toBeVisible();
  await fits(page);
  await seeWhat.click();
  const heading = page.getByRole('heading', { name: 'What this article added' });
  await expect(heading).toBeFocused();
  await expect(page).toHaveURL(new RegExp(`#/reader/${m.doc}/highlights$`)); // the address is the view's again
  const added = page.getByRole('region', { name: 'What this article added' });
  await expect(added).toContainText('Needs you · e2e-curator');
  const made = added.getByRole('listitem').filter({ hasText: NEW_TITLE });
  await expect(made).toContainText(`Added · concept${MADE}`);
  await expect(made.getByRole('link', { name: NEW_TITLE, exact: true })).toHaveAttribute('href', noteHref(m.vault, m.created));
  const changed = added.getByRole('listitem').filter({ hasText: 'Base rates' });
  await expect(changed).toContainText(`Updated · concept${LINKED}`);
  await expect(added).toContainText(QUESTION); // the curator's words, as text: no tag in them is HTML
  await expect(added.locator('b')).toHaveCount(0);
  await fits(page);
  await added.getByRole('link', { name: 'Resolve it in Notes' }).click();
  await expect(page.getByRole('heading', { name: 'Needs you' })).toBeFocused();
  await expect(page).toHaveURL(/#\/knowledge$/);
  await expect(page.getByRole('region', { name: 'Needs you' })).toContainText(QUESTION);
  await expect(page.getByRole('radiogroup', { name: 'Which vaults' }).getByRole('radio', { name: 'Work' })).toBeChecked();
  await fits(page);
}

/** Changes' changelog: the day by source, your edit on its own, Show older; a note, a diff and the article from it. */
async function changelog(page: Page, m: Made) {
  await page.goto('/#/knowledge');
  const list = page.getByRole('complementary', { name: 'Notes' });
  await list.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
  const log = list.getByRole('region', { name: 'Last 24 hours' });
  const article = log.getByRole('listitem').filter({ has: page.getByRole('link', { name: TITLE }) });
  await expect(article).toContainText('Article · Needs you · e2e-curator');
  await expect(article).toContainText(MADE);
  await expect(article).toContainText(QUESTION);
  const daily = log.getByRole('listitem').filter({ has: page.locator(`a[href="${noteHref(m.vault, DAILY)}"]`) }).filter({ hasText: 'Filed' });
  await expect(daily).toContainText(DAILY_SAID);
  const yours = log.getByRole('listitem').filter({ hasText: 'You · ' }).filter({ has: page.getByRole('link', { name: DAILY, exact: true }) }).first();
  await expect(yours).toBeVisible();
  await expect(log).not.toContainText(OLD_QUESTION);
  await fits(page);
  await log.getByRole('button', { name: 'Show older' }).click();
  await expect(log).toContainText(OLD_QUESTION);
  await fits(page);
  // Its own question leads to Needs you, below it, and the older day stays.
  await article.getByRole('link', { name: 'Resolve it in Needs you' }).click();
  await expect(list.getByRole('heading', { name: 'Needs you' })).toBeFocused();
  await expect(log).toContainText(OLD_QUESTION);

  const note = page.getByRole('region', { name: 'Note' });
  await article.getByRole('link', { name: NEW_TITLE, exact: true }).click();
  await expect(note.getByRole('heading', { name: NEW_TITLE, level: 1 })).toBeVisible();
  await fits(page);
  await page.goto('/#/knowledge');
  await list.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
  await article.getByRole('link', { name: `Its diff: ${NEW_TITLE}` }).click();
  await expect(note.locator('pre.diff')).toContainText('+Before the story, the base rate.');
  await fits(page);
  await page.goto('/#/knowledge');
  await list.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Changes' }).click();
  await article.getByRole('link', { name: TITLE }).click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${m.doc}$`));
  await expect(page.getByRole('region', { name: 'Article' }).getByRole('heading', { name: TITLE, level: 1 })).toBeVisible();
}

/** Back to the source: from a note to the article it came from, in the Reader, at the highlight; a note with two sources
 *  lists both in its colophon's Sources (#118), latest first, the article's at the article when the note came from no
 *  highlight of it. */
async function backToSource(page: Page, m: Made) {
  const [highlight] = (await (await page.request.get(`/ui/api/reading/highlights?document_id=${m.doc}`)).json()).highlights as { id: string }[];
  const came = colophonRow(page.getByRole('region', { name: 'Note' }), 'Sources');
  await page.goto(`/${noteHref(m.vault, RATES)}`);
  await expect(came.getByRole('listitem')).toHaveText([DAILY, TITLE]);
  await expect(came.getByRole('link', { name: DAILY })).toHaveAttribute('href', noteHref(m.vault, DAILY));
  await expect(came.getByRole('link', { name: TITLE })).toHaveAttribute('href', `#/reader/${m.doc}`);
  await fits(page);
  // Its Source section names the article: that item, as written, carries the way back.
  await page.goto(`/${noteHref(m.vault, m.created)}`);
  const back = came.getByRole('link', { name: 'Open in Reader' });
  await expect(came.getByRole('listitem')).toHaveText([new RegExp(`^${TITLE} · Open in Reader`)]);
  await expect(back).toHaveAttribute('href', `#/reader/${m.doc}?h=${highlight.id}`);
  await fits(page);
  await back.click();
  await expect(page).toHaveURL(new RegExp(`#/reader/${m.doc}$`)); // its ?h= spent once the Reader is at it
  const article = page.getByRole('region', { name: 'Article' });
  await expect(article.getByRole('heading', { name: TITLE, level: 1 })).toBeAttached();
  await expect(article.getByText(PASSAGE)).toBeInViewport(); // at the highlight, sixty paragraphs down
  await fits(page);
}

test('a filed run: the article’s receipt and its list row, and the changelog in Changes', async ({ page, playwright, baseURL }) => {
  let m: Made | null = null;
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    m = await setUp(page, starter);
    await receipt(page, m);
    await changelog(page, m);
    await backToSource(page, m);
  } finally {
    await starter.dispose();
    await tearDown(page, m);
  }
});

test.describe('at 360 px', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the receipt, its list row, the changelog and back to the source fit a phone', async ({ page, playwright, baseURL }) => {
    let m: Made | null = null;
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      m = await setUp(page, starter);
      await receipt(page, m);
      await changelog(page, m);
      await backToSource(page, m);
    } finally {
      await starter.dispose();
      await tearDown(page, m);
    }
  });
});
