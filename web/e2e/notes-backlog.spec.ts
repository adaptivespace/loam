// The notes you had, at your pace (#95): after Make it intelligent's press, loam has counted your notes, without an
// agent, and asks how the curator works through them. With few, all of them now is suggested: the Notes page shows the
// count as it goes, new notes go first, and it finishes without you, your text unchanged and no old to-do in your Inbox.
// With many, 10 each evening is suggested, with the evenings it takes; Stop leaves them as they are. Nothing runs an
// agent: each run is its calls, with its own token. On a desktop by keyboard, and on a 360px phone by touch, each on a
// fresh server (fresh.ts).
import type { APIRequestContext, Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';

test.describe.configure({ timeout: 180_000 });

const ENV = { LOAM_RUNNER_RUNTIMES: 'claude-code', CLAUDE_CODE_OAUTH_TOKEN: 'sk-ant-oat01-e2e-only-not-a-real-token-K2' };
const list = (page: Page) => page.getByRole('dialog', { name: 'Make it intelligent' });
const step = (page: Page) => list(page).getByRole('listitem').filter({ has: page.getByRole('heading', { name: /The notes you have/ }) });
const line = (page: Page) => page.getByRole('status').filter({ hasText: 'Working through your notes' });
const idea = (n: number) => `Ideas/Idea ${n}.md`;

/** A base with `count` notes of yours, then Make it intelligent pressed: the step that asks about them is open. */
async function pressed(page: Page, count: number): Promise<{ base: number; orchestrator: string }> {
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note' })).toBeFocused();
  const orchestrator = (await (await page.request.post('/ui/api/orchestrator/tokens', { headers: await writeHeaders(page) })).json()).token as string;
  await page.request.get('/api/v1/runs/due', { headers: { Authorization: `Bearer ${orchestrator}` } });
  const base = ((await (await page.request.get('/ui/api/vaults')).json()).vaults as { id: number; local: boolean }[]).find((v) => v.local)!.id;
  const headers = await writeHeaders(page);
  for (let n = 0; n < count; n++) {
    const r = await page.request.put(`/ui/api/vaults/${base}/notes/${idea(n)}`, { headers, data: { body: `Idea number ${n}: call Ana about the garden.\n` } });
    expect(r.status()).toBe(201);
  }
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Make it intelligent' }).click();
  await list(page).getByRole('button', { name: 'Make it intelligent' }).click();
  await expect(list(page).getByRole('heading', { name: /^The notes you have/ })).toBeFocused({ timeout: 15_000 });
  return { base, orchestrator };
}

/** One run of the curator, as its runtime would make it: every source it's served, a concept note from the first
 *  note from before, linking back, a link added below that note's text, each reported with a follow-up; then the end.
 *  What it was served. */
async function run(request: APIRequestContext, base: number, orchestrator: string): Promise<{ path: string; from_before?: boolean }[]> {
  const agents = (await (await request.get('/ui/api/agents')).json()).agents as { id: number; name: string }[];
  const curator = agents.find((a) => a.name === 'Curator')!;
  const started = await request.post(`/api/v1/agents/${curator.id}/runs`, { headers: { Authorization: `Bearer ${orchestrator}` } });
  expect(started.status(), await started.text()).toBe(201);
  const { run_id, run_token } = await started.json();
  const auth = { Authorization: `Bearer ${run_token}` };
  const job = (await (await request.get('/ui/api/ingest/jobs')).json()).jobs[0] as { id: number; name: string };
  const given = (await (await request.get('/api/v1/ingest/inputs', { headers: auth, params: { job: job.name } })).json()).sources as
    { path: string; sha: string; vault_id: number; title: string; from_before?: boolean }[];
  const notes: Record<string, { vault_id: number; path: string }[]> = {};
  const first = given.find((s) => s.from_before);
  if (first) {
    const concept = `knowledge/Concepts/About ${first.title}.md`;
    const made = await request.put(`/api/v1/vaults/${base}/notes/${concept}`, { headers: auth,
      data: { body: `---\ntitle: About ${first.title}\ntype: concept\nsummary: "An idea from your note."\n---\nAn idea from [[${first.title}]].\n` } });
    expect(made.status(), await made.text()).toBe(201);
    const linked = await request.patch(`/api/v1/vaults/${base}/notes/${first.path}`, { headers: auth, data: { append: `\n\n### Related to\n- [[About ${first.title}]]\n` } });
    expect(linked.status(), await linked.text()).toBe(200);
    notes[first.path] = [{ vault_id: base, path: concept }, { vault_id: base, path: first.path }];
  }
  if (given.length) {
    const reported = await request.post(`/api/v1/ingest/${job.id}`, { headers: auth, data: { sources: given.map((s) => ({ vault_id: s.vault_id, path: s.path, sha: s.sha,
      outcome: 'filed', notes: notes[s.path] ?? [], followups: [{ title: `Call Ana (${s.path})` }] })) } });
    expect(reported.status(), await reported.text()).toBe(200);
  }
  expect((await request.post(`/api/v1/runs/${run_id}/end`, { headers: auth, data: { status: 'ok', summary: `Filed ${given.length}` } })).ok()).toBe(true);
  return given;
}

test.describe('desktop', () => {
  test.use({ freshEnv: ENV });

  test('with ten notes, all of them now: the count rises, Change keeps your tick, new notes first, and it finishes without you, by keyboard', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    const { base, orchestrator } = await pressed(page, 10);
    // Criterion 1: counted at once; the empty first note stays out; "now" is suggested
    await expect(step(page)).toContainText('You have 11 notes. 1 is empty, so it stays out. How should the curator work through them?');
    await expect(step(page).getByRole('radio', { name: /All of them now/ })).toBeChecked();
    await expect(step(page).getByRole('radio', { name: /10 each evening/ })).toHaveAccessibleName(/1 evening/);
    await audit(page);
    await step(page).getByRole('button', { name: 'Choose' }).press('Enter');
    await expect(list(page).getByRole('status').filter({ hasText: 'Your notes are intelligent' })).toBeFocused({ timeout: 15_000 });
    await list(page).getByRole('button', { name: 'Done' }).press('Enter');
    await expect(line(page)).toContainText('Working through your notes: 0 of 10.');
    await expect(line(page).getByRole('button', { name: 'Stop' })).toBeVisible();
    await audit(page);
    // Change while it works: the line reads again every 5 s, and your tick stays yours until you choose or cancel
    await line(page).getByRole('button', { name: 'Change' }).press('Enter');
    const d = page.getByRole('dialog', { name: 'The notes you had' });
    await d.getByRole('radio', { name: /5 each evening/ }).check();
    await page.waitForTimeout(6_500); // staff-engineer: past one read (EVERY = 5 s); nothing to wait for but the clock
    await expect(d.getByRole('radio', { name: /5 each evening/ })).toBeChecked();
    await expect(d.getByRole('radio', { name: /All of them now/ })).not.toBeChecked();
    await d.getByRole('button', { name: 'Cancel' }).press('Enter');
    await expect(d).toHaveCount(0);
    await expect(line(page)).toContainText('Working through your notes: 0 of 10.');
    // Criterion 4: a note you write during it comes first
    const fresh_ = await page.request.put(`/ui/api/vaults/${base}/notes/Fresh/Today.md`, { headers: await writeHeaders(page), data: { body: 'Today: buy seeds.\n' } });
    expect(fresh_.status()).toBe(201);
    const before = (await (await page.request.get(`/ui/api/vaults/${base}/notes/${idea(0)}`)).json()).body as string;
    const one = await run(page.request, base, orchestrator);
    expect(one[0].path).toBe('Fresh/Today.md');
    expect(one.slice(1).every((s) => s.from_before)).toBe(true);
    await expect(line(page)).toContainText(`Working through your notes: ${one.length - 1} of 10.`, { timeout: 15_000 }); // without a reload
    const two = await run(page.request, base, orchestrator); // the end of the first asked for it
    expect(two.length).toBe(11 - one.length);
    await expect(page.getByText('The notes you had are worked through: 10 notes.')).toBeVisible({ timeout: 15_000 });
    // Criterion 2: the concept note links back; your text is as it was, the link below it
    const after = (await (await page.request.get(`/ui/api/vaults/${base}/notes/${idea(0)}`)).json()).body as string;
    expect(after.startsWith(before)).toBe(true);
    expect(after).toContain('### Related to');
    // Criterion 5: only the new note's follow-up is in your Inbox
    const entries = (await (await page.request.get('/ui/api/unplanned')).json()).entries as { title: string }[];
    expect(entries.map((e) => e.title).filter((t) => t.startsWith('Call Ana'))).toEqual(['Call Ana (Fresh/Today.md)']);
  });
});

test.describe('phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true, freshEnv: ENV });

  test('with fifty notes, ten each evening takes five evenings; Change and Stop fit at 360 px', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await pressed(page, 50);
    // Criterion 3: no "now" above its limit, ten each evening suggested, with the evenings it takes
    await expect(step(page).getByRole('radio', { name: /All of them now/ })).toHaveCount(0);
    await expect(step(page).getByRole('radio', { name: /10 each evening/ })).toBeChecked();
    await expect(step(page).getByRole('radio', { name: /10 each evening/ })).toHaveAccessibleName(/about 5 evenings/);
    const opt = await step(page).locator('label.opt').first().boundingBox();
    expect(opt!.height).toBeGreaterThanOrEqual(44); // a touch target
    await fits(page);
    await audit(page);
    await step(page).getByRole('button', { name: 'Choose' }).tap();
    await list(page).getByRole('button', { name: 'Done' }).tap({ timeout: 15_000 });
    await expect(line(page)).toContainText('Working through your notes: 0 of 50, about 5 evenings left.');
    await fits(page);
    // Change: 20 each evening
    await line(page).getByRole('button', { name: 'Change' }).tap();
    const d = page.getByRole('dialog', { name: 'The notes you had' });
    await expect(d.getByRole('heading', { name: 'The notes you had' })).toBeFocused();
    await d.getByRole('radio', { name: /20 each evening/ }).tap();
    await fits(page);
    await audit(page);
    await d.getByRole('button', { name: 'Choose' }).tap();
    await expect(d).toHaveCount(0);
    await expect(line(page)).toContainText('about 3 evenings left');
    // Criterion 7's other half: Stop leaves them as they are
    await line(page).getByRole('button', { name: 'Stop' }).tap();
    await expect(page.getByText('The 50 notes you had stay as they are.')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Work through them…' })).toBeVisible();
    await fits(page);
  });
});
