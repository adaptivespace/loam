import type { APIRequestContext, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { createGoal, ends, writeHeaders } from './helpers';

// The README's pictures, in docs/readme/, from made-up goals, articles and notes, light and dark:
// - horizons: the Horizons board, today beside the week, the month, the quarter and the year;
// - reader-highlight: an article in the Reader, a passage just highlighted with the mouse;
// - reader-add: its highlights at the article's end, and Add to knowledge with why it matters;
// - notes-select: a note, a passage of it selected, and its menu's Change… and Ask an agent;
// - notes-agent: the panel beside the note, a question about the passage and the agent's proposed change.
// Only with README_SHOTS=<folder>. Name the file in full: a bare "readme-shots" also matches every spec under a
// worktree whose path holds it.
//   cd web && README_SHOTS=../docs/readme npx playwright test e2e/readme-shots.spec.ts --workers=1
// The clock is pinned to a Wednesday in March, so the board's titles and dates stay the same from one run to the next.
// The notes and the Reader's curator use server.py's Passages.git, as passage.spec.ts does; the agent's run is stubbed
// with the orchestrator's token, as there.

const AT = '2026-03-11T10:40:00+01:00';
const DAY = '2026-03-11';
const SIZE = { width: 1440, height: 800 };
const dir = process.env.README_SHOTS;

test.skip(!dir, 'README_SHOTS is not set');
test.describe.configure({ mode: 'serial' });

/** The page as it is now, light and dark: `<name>.png` and `<name>-dark.png`. */
async function shoot(page: Page, name: string) {
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme });
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${dir}/${name}${colorScheme === 'dark' ? '-dark' : ''}.png` });
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

type Setup = { vault: number; id: number; headers: Record<string, string>; auth: Record<string, string>; starter: APIRequestContext };
let made: Setup | undefined;

/** A vault of made-up notes on Passages.git, its agent (your chief of staff, whom a passage's panel asks) and the
 *  orchestrator's token to stub the agent's runs: made by the first test, kept for the others (one worker, in order). */
async function notes(page: Page, playwright: { request: { newContext: (o: object) => Promise<APIRequestContext> } }, baseURL: string | undefined) {
  made ??= await connect(page, playwright, baseURL);
  return made;
}

async function connect(page: Page, playwright: { request: { newContext: (o: object) => Promise<APIRequestContext> } }, baseURL: string | undefined): Promise<Setup> {
  const headers = await writeHeaders(page);
  const added = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(), kind: 'vault', name: 'Notes',
    permission: 'read_write', default_tags: [], interval_s: 3600,
    config: { url: 'https://github.test/work-account/Passages.git', level: 'standard' }, secret_refs: { token: 'TEST_PASSAGES_VAULT_TOKEN' } } });
  expect(added.status()).toBe(201);
  const vault = (await added.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
    { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
  for (const [path, body] of Object.entries(NOTES)) {
    const at = `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;
    expect((await page.request.put(at, { headers, data: { body } })).status()).toBe(201);
  }
  const agent = await page.request.post('/ui/api/agents', { headers, data: { name: 'assistant', description: 'Helps with notes and reading',
    scopes: ['write', 'reading'], vault_grants: [{ vault_id: vault, level: 'write' }] } });
  expect(agent.status()).toBe(201);
  const id = (await agent.json()).id as number;
  expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: id } })).status()).toBe(200);
  const issued = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  return { vault, id, headers, auth: { Authorization: `Bearer ${issued.token}` }, starter };
}

test('horizons', async ({ page, pinClock, playwright, baseURL }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ ...SIZE, height: 640 }); // the board's goals end high up: no empty half
  await pinClock(AT);
  await page.goto('/');
  await notes(page, playwright, baseURL); // the agent a task is given to
  const goal = (horizon: string | null, title: string, more: Record<string, unknown> = {}) =>
    createGoal(page, { title, ...(horizon ? { horizon, date: DAY } : {}), ...more });

  await goal('year', 'Write a short book on soil #book');
  await goal('year', 'Run a half marathon #run');
  await goal('year', 'A month in Portugal with the kids');
  await goal('quarter', 'Finish the first draft #book');
  await goal('quarter', 'Renovate the kitchen #home');
  await goal('quarter', 'Read six books', { done_date: DAY });
  await goal('month', 'Draft chapters 3 and 4 #book');
  await goal('month', 'Choose the kitchen tiles #home');
  await goal('month', 'Run 60 km #run');
  const chapter = await goal('week', 'Chapter 3: compost, first pass #book');
  await goal(null, 'Outline the chapter', { parent_id: chapter.id, done_date: DAY });
  await goal(null, 'Visit the allotment compost bays', { parent_id: chapter.id });
  await goal(null, 'Rewrite the opening', { parent_id: chapter.id });
  await goal('week', 'Get three quotes for the worktop #home');
  await goal('week', 'Long run on Sunday #run');
  await goal('week', 'Plan the spring beds', { done_date: DAY });

  await goal('day', 'Call with the editor', { start_time: '09:00', end_time: '09:30', done_date: DAY });
  await goal('day', 'Write 800 words on compost #book', { start_time: '11:00', end_time: '12:30' });
  await goal('day', 'Pick up the tile samples #home', { start_time: '15:00', end_time: '15:30' });
  await goal('day', 'Easy 5 km run #run', { start_time: '18:00', end_time: '18:45' });
  await goal('day', 'Summarise the newsletters on soil health', { assignee: 'assistant', done_date: DAY });
  await goal('day', 'Reply to Maya about the garden', { done_date: DAY });
  await goal('day', 'Book the train to Lisbon');
  const task = await goal('day', 'Find worktop suppliers near home', { assignee: 'assistant' });

  await page.reload();
  await expect(page.getByText('Write 800 words on compost')).toBeVisible();
  await page.getByRole('button', { name: 'Dismiss tips' }).click();
  await shoot(page, 'horizons');
  // The open task gone, so the notes' stubbed run is the passage's, not the task's.
  expect((await page.request.delete(`/ui/api/goals/${task.id}`, { headers: await writeHeaders(page) })).ok()).toBe(true);
});

const PASSAGE = 'A compost heap is not a bin but a city, and like any city it needs air, water and a steady supply of food.';
const KEPT = 'Turning the heap is less about mixing than about breathing.';
const ARTICLE = [
  '<p>Most gardeners meet compost as a chore: a corner of the garden where peelings go to be forgotten. It takes a season or two to see it for what it is, the slowest and most generous part of the whole plot.</p>',
  `<p>${PASSAGE} The bacteria do the first work, warming the middle of the heap within days. Fungi follow, threading through the woody stems the bacteria cannot reach. Then come the worms, the mites and the springtails, and by the time you see them the heap is already half soil.</p>`,
  '<h2>Browns and greens</h2>',
  '<p>The old rule of thumb is to add two or three parts of dry, brown material, such as cardboard, straw and fallen leaves, for every part of green: grass, peelings, the tops of last year\'s beans. Too much green and the heap turns wet and sour; too much brown and nothing happens at all.</p>',
  `<p>${KEPT} Air lets the right microbes win, and a heap that is turned every week or two can be ready in three months. Left alone, it will still get there, in a year or so, and some gardeners think the slow kind is the better soil.</p>`,
  '<blockquote>Feed the soil, not the plant.</blockquote>',
  '<p>None of it needs equipment. A pallet bay, a fork and some patience are enough, and the reward is a dark, crumbly soil that smells of a forest floor after rain.</p>',
].join('');
const READING = [
  { title: 'The quiet economics of seed libraries', author: 'Ines Example', html: '<p>Next.</p>' },
  { title: 'Why every runner should walk more', author: 'Tom Sample', html: '<p>Next.</p>' },
  { title: 'Kitchens that age well', author: 'Lea Placeholder', html: '<p>Next.</p>' },
  { title: 'Notes on keeping a commonplace book', author: 'Sam Example', html: '<p>Next.</p>' },
];

test('reader', async ({ page, playwright, baseURL }) => {
  test.setTimeout(120_000);
  await page.setViewportSize(SIZE);
  await page.goto('/');
  const s = await notes(page, playwright, baseURL);
  const job = await page.request.post('/ui/api/ingest/jobs', { headers: s.headers, data: {
    name: 'knowledge', agent_id: s.id, reader_vault_id: s.vault, sources: [{ vault_id: s.vault, patterns: ['Daily/**'], target_vault_id: s.vault }] } });
  expect(job.status()).toBe(201);
  for (const doc of READING) expect((await page.request.post('/e2e/library', { data: doc })).ok()).toBe(true);
  const { id } = await (await page.request.post('/e2e/library', { data: { title: 'The patient city in your compost heap', author: 'Ana Example', html: ARTICLE } })).json();
  expect((await page.request.post(`/ui/api/reading/documents/${id}/highlights`, { headers: s.headers, data: { content: KEPT } })).status()).toBe(201);

  // A passage highlighted as you would: pressed, dragged over and let go.
  await page.goto(`/#/reader/${id}`);
  await expect(page.locator('article .body')).toContainText('forest floor');
  const { from, to } = await ends(page, PASSAGE);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 8 });
  await page.mouse.up();
  const toast = page.getByRole('status').locator('.toast', { hasText: 'Highlighted' });
  await expect(toast).toBeVisible();
  await shoot(page, 'reader-highlight');
  await toast.getByRole('button', { name: 'Dismiss' }).click();

  // At its end, its highlights, and Add to knowledge with why it matters.
  await page.goto(`/#/reader/${id}/highlights`);
  await page.waitForTimeout(1200); // the article faded out into it
  const row = page.getByRole('group', { name: 'This article' });
  await row.getByRole('group', { name: 'Add to knowledge' }).getByRole('button', { name: 'Why it matters' }).click();
  await row.getByRole('form', { name: 'Why it matters' }).getByLabel('Why it matters').fill('For chapter 3 of the book');
  await shoot(page, 'reader-add');
});

const NOTE = 'Books/Soil/Chapter 3 - Compost.md';
const SELECTED = 'Compost is what happens when you give the soil’s smallest animals a place to work, and then leave them to it.';
const NOTES: Record<string, string> = {
  [NOTE]: `---\ntitle: Chapter 3 - Compost\n---\n# Chapter 3: Compost\n\n## Opening\n\n${SELECTED} Most of the work is theirs; ours is to keep the heap fed, damp and open to the air.\n\n` +
    '## Browns and greens\n\n- Two or three parts brown (cardboard, straw, leaves) to one part green.\n- Too wet: add brown. Too dry: add green, or water.\n- See [[Carbon and nitrogen]].\n\n' +
    '## To do\n\n- [x] Visit the allotment compost bays\n- [ ] A photo of a heap at each stage\n- [ ] Ask Maya about her leaf mould\n',
  'Books/Soil/Chapter 4 - Roots.md': '# Chapter 4: Roots\n\nRoots feed the soil as much as they take from it.\n',
  'Books/Soil/Outline.md': '# Outline\n\n1. Ground\n2. Water\n3. Compost\n4. Roots\n',
  'Concepts/Carbon and nitrogen.md': '# Carbon and nitrogen\n\nA heap works best at about 30 parts carbon to 1 part nitrogen by weight.\n',
  'Concepts/Soil food web.md': '# Soil food web\n\nBacteria, fungi, protozoa, nematodes, mites, worms.\n',
  'Garden/Spring beds 2026.md': '# Spring beds 2026\n\nBeans in bed 2, squash where the heap was.\n',
  'Home/Kitchen.md': '# Kitchen\n\nTiles: the green samples. Worktop: oak or terrazzo.\n',
};
const NEW = 'Compost is what happens when you give the soil’s smallest animals a place to work: bacteria first, then fungi, then worms. Feed them about 30 parts carbon to 1 part nitrogen, and leave them to it.';

test('notes', async ({ page, playwright, baseURL }) => {
  test.setTimeout(120_000);
  await page.setViewportSize(SIZE);
  await page.goto('/');
  const s = await notes(page, playwright, baseURL);

  // The passage selected: its menu, Change… and Ask an agent.
  await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(NOTE)}`);
  const editor = page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note' });
  await expect(editor).toContainText(SELECTED);
  await editor.click();
  await editor.evaluate((el, wanted) => {
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      const i = n.textContent!.indexOf(wanted);
      if (i < 0) continue;
      const r = document.createRange();
      r.setStart(n, i);
      r.setEnd(n, i + wanted.length);
      getSelection()!.removeAllRanges();
      getSelection()!.addRange(r);
      return;
    }
    throw new Error(`Not in the editor: ${wanted}`);
  }, SELECTED);
  await page.waitForFunction((wanted) => getSelection()?.toString() === wanted, SELECTED);
  await expect(page.getByRole('menuitem', { name: /Ask an agent/ })).toBeVisible();
  await shoot(page, 'notes-select');

  // Asked; the agent's answer, with the change it proposes to the passage.
  await page.getByRole('menuitem', { name: /Ask an agent/ }).click();
  const panel = page.getByRole('complementary', { name: 'About this passage' });
  const box = panel.getByLabel('Ask about the passage');
  await box.fill('Make this more concrete: name who does the work, and add the ratio from my note on carbon and nitrogen.');
  await box.press('Enter');
  await expect(page).toHaveURL(/\?chat=/);
  const r = await (await s.starter.post(`/api/v1/agents/${s.id}/runs`, { headers: s.auth })).json();
  const own = { Authorization: `Bearer ${r.run_token}` };
  expect((await s.starter.get(`/api/v1/runs/${r.run_id}/bundle`, { headers: own })).ok()).toBe(true); // the run starts, as a runner's does
  expect((await s.starter.post('/api/v1/chat/proposal', { headers: own, data: { text: NEW } })).status()).toBe(200);
  expect((await s.starter.post(`/api/v1/runs/${r.run_id}/end`, { headers: s.auth, data: { status: 'ok',
    reply: 'Here it is with the three groups that do the work, in the order they arrive, and the 30:1 ratio from Carbon and nitrogen.' } })).status()).toBe(200);
  await expect(panel.getByRole('region', { name: 'Proposed change' })).toBeVisible();
  await shoot(page, 'notes-agent');
});
