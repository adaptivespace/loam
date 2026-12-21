import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// A change in place (#87): select text in a note, Change… (or ⌘J, Enter), a preset or your words, and your chief of
// staff's proposal replaces the passage as one step, all of it marked (#131), with Undo · Done. Nothing is saved while
// the bar is untouched; Done saves; Undo puts the original back, after typing elsewhere too. Stop, typing inside the
// passage and leaving the note end the request and change nothing; typing elsewhere doesn't. No proposal: its answer,
// with Ask about this. The orchestrator's and the runner's sides are stubbed with their tokens, as passage.spec.ts
// does, in a vault of their own (server.py's Passages.git); each test writes the note it changes.

const PASSAGE = 'A decision log keeps the reasons next to the outcome.';
const OTHER = 'The log only pays off if people read it.';
const BODY = `---\ntitle: Decision memory\n---\n# Decision memory\n\nTeams forget why they decided something. ${PASSAGE} Written at the time, it costs five minutes.\n\n${OTHER}\n`;
const SHORT = 'A decision log keeps the reasons.';
const at = (vault: number, path: string) => `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;

type Setup = { vault: number; path: string; id: number; tokenId: number; auth: Record<string, string>; headers: Record<string, string>; starter: APIRequestContext };

// staff-engineer: a lean copy of passage.spec.ts's setUp (a spec can't import another's: its tests would run twice).
async function setUp(page: Page, playwright: { request: { newContext: (o: object) => Promise<APIRequestContext> } }, baseURL: string | undefined, label: string): Promise<Setup> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const config = { url: 'https://github.test/work-account/Passages.git', level: 'standard' };
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Passages', permission: 'read_write', default_tags: ['work'], interval_s: 3600, config, secret_refs: { token: 'TEST_PASSAGES_VAULT_TOKEN' } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
    { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
  const path = `Concepts/Change ${label} ${Date.now()}.md`;
  expect((await page.request.put(at(vault, path), { headers, data: { body: BODY } })).status()).toBe(201);
  const agent = await page.request.post('/ui/api/agents', { headers, data: { name: `e2e-change-${label}`.slice(0, 20), description: 'Changes text in e2e', scopes: ['write'],
    vault_grants: [{ vault_id: vault, level: 'read' }] } });
  expect(agent.status()).toBe(201);
  const id = (await agent.json()).id as number;
  expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: id } })).status()).toBe(200); // who makes the change
  const issued = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  return { vault, path, id, tokenId: issued.id, auth: { Authorization: `Bearer ${issued.token}` }, headers, starter };
}

async function tearDown(page: Page, s: Setup) {
  await s.starter.dispose();
  await page.request.put('/ui/api/agents/chief-of-staff', { headers: s.headers, data: { agent_id: null } });
  await page.request.delete(`/ui/api/agents/${s.id}`, { headers: s.headers });
  await page.request.delete(`/ui/api/orchestrator/tokens/${s.tokenId}`, { headers: s.headers });
  expect.soft((await page.request.delete(`/ui/api/integrations/${s.vault}`, { headers: s.headers })).ok()).toBe(true);
}

const editorOf = (page: Page) => page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note', exact: true });
const bar = (page: Page) => page.getByRole('group', { name: 'Change in place' });
const said = (page: Page) => page.locator('[data-change-news]'); // what a screen reader is told
const saved = async (page: Page, s: Setup) => (await (await page.request.get(at(s.vault, s.path))).json()).body as string;
/** The page's request for a change (POST /chat/changes), or its Stop of one (POST /chat/messages/…/stop), answered. */
const answered = (page: Page, what: 'changes' | 'stop') => page.waitForResponse((r) => r.request().method() === 'POST'
  && (what === 'changes' ? r.url().endsWith('/ui/api/chat/changes') : /\/ui\/api\/chat\/messages\/[^/]+\/stop$/.test(r.url())));

/** The text selected in the editor, as a mouse would: a DOM range, which CodeMirror takes as its selection. Across
 *  text nodes too: the changed text's mark is a span of its own, so a selection over its edge spans two. */
async function select(editor: Locator, text: string) {
  await editor.click();
  await editor.evaluate((el, wanted) => {
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), nodes: Text[] = [];
    for (let n = walk.nextNode(); n; n = walk.nextNode()) nodes.push(n as Text);
    const i = nodes.map((n) => n.data).join('').indexOf(wanted);
    if (i < 0) throw new Error(`Not in the editor: ${wanted}`);
    /** The node and offset at `at` in the joined text; `end`: the end of a node rather than the start of the next. */
    const spot = (at: number, end: boolean): [Text, number] => {
      for (const n of nodes) {
        if (end ? at <= n.data.length : at < n.data.length) return [n, at];
        at -= n.data.length;
      }
      throw new Error('past the end');
    };
    const r = document.createRange();
    r.setStart(...spot(i, false));
    r.setEnd(...spot(i + wanted.length, true));
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(r);
  }, text);
  await editor.page().waitForFunction((wanted) => getSelection()?.toString() === wanted, text);
}

/** Open the note, select the passage, and ask for `change`: ⌘J, Enter, and a preset or your words, by the keys alone.
 *  `typed`: typed at the end of the last paragraph first, and not saved yet when Change… is asked for. */
async function askChange(page: Page, s: Setup, change: string, preset = true, typed = '') {
  await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
  const editor = editorOf(page);
  await expect(editor).toContainText(PASSAGE);
  if (typed) {
    await page.getByRole('region', { name: 'Note' }).locator('.cm-line').filter({ hasText: OTHER }).click();
    await page.keyboard.press('End');
    await page.keyboard.type(typed);
    await expect(page.getByRole('region', { name: 'Note' }).locator('.status')).toHaveText('Edited'); // not saved yet
  }
  await select(editor, PASSAGE);
  await page.keyboard.press('ControlOrMeta+j');
  await expect(page.getByRole('menuitem', { name: 'Change…' })).toBeFocused();
  await page.keyboard.press('Enter');
  const field = page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('textbox', { name: 'Describe your change' });
  await expect(field).toBeFocused();
  const made = answered(page, 'changes');
  if (preset) {
    await page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('button', { name: change }).focus();
    await page.keyboard.press('Enter');
  } else {
    await field.fill(change);
    await field.press('Enter');
  }
  await expect(page.locator('.cm-changing')).toHaveText(PASSAGE); // it shimmers
  expect((await made).status()).toBe(201);
  await expect(bar(page).getByRole('button', { name: 'Stop' })).toBeVisible();
}

/** The orchestrator's and the runner's part: the waiting turn's run, `quoted` in its prompt; `propose` its change ('':
 *  the passage taken out); then its reply. */
async function run(s: Setup, reply: string, propose?: string, quoted = PASSAGE) {
  const started = await s.starter.post(`/api/v1/agents/${s.id}/runs`, { headers: s.auth });
  expect(started.status(), await started.text()).toBe(201);
  const r = await started.json();
  const own = { Authorization: `Bearer ${r.run_token}` };
  const bundle = await (await s.starter.get(`/api/v1/runs/${r.run_id}/bundle`, { headers: own })).json();
  expect(bundle.prompt).toContain(`> ${quoted}\n`);
  expect(bundle.prompt).toContain('change to the passage in place');
  if (propose !== undefined) expect((await s.starter.post('/api/v1/chat/proposal', { headers: own, data: { text: propose } })).status()).toBe(200);
  expect((await s.starter.post(`/api/v1/runs/${r.run_id}/end`, { headers: s.auth, data: { status: 'ok', reply } })).status()).toBe(200);
}

test('⌘J, Enter, Make shorter: changed in place, nothing saved until Done; Undo after typing elsewhere puts it back', async ({ page, playwright, baseURL }) => {
  test.setTimeout(90_000);
  await page.clock.install(); // the time the bar is left alone, fast-forwarded below
  const s = await setUp(page, playwright, baseURL, 'keys');
  try {
    await askChange(page, s, 'Make shorter');
    await run(s, 'Shortened it.', SHORT);
    const editor = editorOf(page);
    await expect(editor).toContainText(SHORT);
    await expect(editor).not.toContainText(PASSAGE);
    await expect(page.locator('.cm-changed')).toHaveText([SHORT]); // the whole new passage, marked: what Undo reverts
    await expect(said(page).filter({ hasText: 'Changed. Undo puts the text back; Done keeps it.' })).toHaveCount(1);
    await expect(page.getByRole('complementary', { name: /^About this/ })).toHaveCount(0); // no panel
    await page.clock.fastForward(61_000); // a minute with the bar untouched: a pause's commit would be due twice over
    await page.waitForTimeout(1500); // time for one to have gone
    expect(await saved(page, s)).toBe(BODY); // nothing saved while you weren't looking
    await expect(page.getByRole('region', { name: 'Note' }).locator('.status')).toHaveText('Edited');
    await expect(editor).toBeFocused(); // the text stays yours to type in; Esc goes to the bar, as Tab indents
    await page.keyboard.press('Escape');
    await expect(bar(page).getByRole('button', { name: 'Undo' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(bar(page).getByRole('button', { name: 'Done' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(bar(page)).toHaveCount(0);
    await expect.poll(() => saved(page, s)).toBe(BODY.replace(PASSAGE, SHORT));
    await expect(page.locator('.cm-changed')).toHaveCount(0);

    // Again, and this time typing elsewhere, then Undo: the original back exactly, your typing kept; autosave as usual.
    await select(editor, SHORT);
    await page.keyboard.press('ControlOrMeta+j');
    await page.keyboard.press('Enter');
    const made = answered(page, 'changes');
    await page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('button', { name: 'Make clearer' }).click();
    expect((await made).status()).toBe(201);
    await run(s, 'Clearer now.', PASSAGE, SHORT);
    await expect(editor).toContainText(PASSAGE);
    await page.getByRole('region', { name: 'Note' }).locator('.cm-line').filter({ hasText: OTHER }).click();
    await page.keyboard.press('End');
    await page.keyboard.type(' Really.');
    await page.keyboard.press('Escape'); // to the bar, and Esc back to the text: never out of the note
    await expect(bar(page).getByRole('button', { name: 'Undo' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(editor).toBeFocused();
    expect(page.url()).toContain(`/n/${encodeURIComponent(s.path)}`);
    await bar(page).getByRole('button', { name: 'Undo' }).click();
    await expect(editor).toContainText(SHORT);
    await expect(editor).toContainText(`${OTHER} Really.`);
    await expect(bar(page)).toHaveCount(0);
    await page.keyboard.press('ControlOrMeta+s');
    await expect.poll(() => saved(page, s)).toBe(BODY.replace(PASSAGE, SHORT).replace(OTHER, `${OTHER} Really.`));

    // ⌘Z: typing inside the new text, then ⌘Z, takes back the typing alone (the bar stays); ⌘Z again takes back the change,
    // which closes the bar as Undo does.
    await select(editor, SHORT);
    await page.keyboard.press('ControlOrMeta+j');
    await page.keyboard.press('Enter');
    const again = answered(page, 'changes');
    await page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('button', { name: 'Make clearer' }).click();
    expect((await again).status()).toBe(201);
    await run(s, 'Clearer now.', PASSAGE, SHORT);
    await expect(editor).toContainText(PASSAGE);
    await page.locator('.cm-changed').first().click();
    await page.keyboard.type('Q');
    await page.keyboard.press('ControlOrMeta+z');
    await expect(editor).toContainText(PASSAGE);
    await expect(bar(page).getByRole('button', { name: 'Undo' })).toBeVisible();
    await page.keyboard.press('ControlOrMeta+z');
    await expect(editor).toContainText(SHORT);
    await expect(editor).not.toContainText(PASSAGE);
    await expect(bar(page)).toHaveCount(0);
  } finally {
    await tearDown(page, s);
  }
});

test('a change that takes the whole passage out marks nothing, and Undo puts it back (#131)', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'emptied');
  try {
    await askChange(page, s, 'Remove this sentence', false);
    await run(s, 'Took it out.', '');
    const editor = editorOf(page);
    await expect(editor).not.toContainText(PASSAGE);
    await expect(bar(page).getByRole('button', { name: 'Done' })).toBeVisible();
    await expect(page.locator('.cm-changed')).toHaveCount(0); // an empty passage: nothing to mark, and nothing thrown
    await bar(page).getByRole('button', { name: 'Undo' }).click();
    await expect(editor).toContainText(`something. ${PASSAGE} Written`);
    await expect(bar(page)).toHaveCount(0);
  } finally {
    await tearDown(page, s);
  }
});

test('typing elsewhere while waiting stays, and the change lands where the passage moved to', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'elsewhere');
  try {
    await askChange(page, s, 'Make it plainer', false, ' Unsaved.'); // saved first, as the request's version
    const editor = editorOf(page);
    await page.getByRole('region', { name: 'Note' }).locator('.cm-line').filter({ hasText: 'Decision memory' }).first().click();
    await page.keyboard.press('End');
    await page.keyboard.type(' (draft)'); // before the passage: it moves
    await expect(page.locator('.cm-changing')).toHaveText(PASSAGE); // still on its way
    await run(s, 'Plainer.', SHORT);
    await expect(editor).toContainText(SHORT);
    await expect(editor).toContainText('Decision memory (draft)');
    await expect(editor).toContainText('Teams forget why they decided something. A decision log keeps the reasons. Written at the time');
    await bar(page).getByRole('button', { name: 'Done' }).click();
    await expect.poll(() => saved(page, s)).toBe(BODY.replace(PASSAGE, SHORT).replace('# Decision memory', '# Decision memory (draft)')
      .replace(OTHER, `${OTHER} Unsaved.`));
  } finally {
    await tearDown(page, s);
  }
});

test('Stop, typing inside the passage and leaving the note each end the request and change nothing; no proposal shows its answer', async ({ page, playwright, baseURL }) => {
  test.setTimeout(90_000);
  const s = await setUp(page, playwright, baseURL, 'stops');
  /** No turn waits: nothing to run (the request was stopped). */
  const nothingDue = async () => {
    const r = await s.starter.post(`/api/v1/agents/${s.id}/runs`, { headers: s.auth });
    expect([r.status(), (await r.json()).error?.code]).toEqual([409, 'not_due']);
  };
  try {
    // Stop.
    await askChange(page, s, 'Make shorter');
    let stop = answered(page, 'stop');
    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect(page.locator('.cm-changing')).toHaveCount(0);
    await expect(bar(page)).toHaveCount(0);
    await expect(said(page).filter({ hasText: 'Stopped: nothing was changed.' })).toHaveCount(1);
    expect((await stop).status()).toBe(200);
    await nothingDue();
    // Typing inside the passage.
    await askChange(page, s, 'Make clearer');
    stop = answered(page, 'stop');
    await page.locator('.cm-changing').click();
    await page.keyboard.type('x');
    await expect(bar(page)).toHaveCount(0);
    await expect(said(page).filter({ hasText: 'Stopped: you changed the passage' })).toHaveCount(1);
    expect((await stop).status()).toBe(200);
    await nothingDue();
    await page.keyboard.press('Backspace');
    await page.keyboard.press('ControlOrMeta+s');
    await expect.poll(() => saved(page, s)).toBe(BODY);
    // Leaving the note.
    await askChange(page, s, 'Fix spelling and grammar');
    stop = answered(page, 'stop');
    await page.goto('/#/knowledge');
    expect((await stop).status()).toBe(200);
    await nothingDue();
    expect(await saved(page, s)).toBe(BODY);
    // No proposal: the answer, with Ask about this, which opens the panel on the passage.
    await askChange(page, s, 'Make shorter');
    await run(s, 'It is short already.');
    await expect(bar(page)).toContainText('It is short already.');
    await expect(editorOf(page)).toContainText(PASSAGE);
    await expect(page.locator('.cm-changed')).toHaveCount(0); // followed for Ask about this, never marked
    await bar(page).getByRole('button', { name: 'Ask about this' }).click();
    const panel = page.getByRole('complementary', { name: 'About this passage' });
    await expect(panel.locator('blockquote')).toContainText(PASSAGE);
    // The requests are in no list of Chat's.
    const listed = await (await page.request.get('/ui/api/chat/conversations')).json();
    expect(listed.conversations.filter((c: { agent_id: number }) => c.agent_id === s.id)).toEqual([]);
  } finally {
    await tearDown(page, s);
  }
});

test('never saved unseen: the focus kept on the bar, another tab, an edit across the change, a merge by hand', async ({ page, playwright, baseURL }) => {
  test.setTimeout(90_000);
  const s = await setUp(page, playwright, baseURL, 'unseen');
  try {
    // Esc to Stop, then the result: the focus on Undo, never dropped to the page, where Esc would leave the note (saving).
    await askChange(page, s, 'Make shorter');
    const editor = editorOf(page);
    await page.keyboard.press('Escape');
    await expect(bar(page).getByRole('button', { name: 'Stop' })).toBeFocused();
    await run(s, 'Shortened it.', SHORT);
    await expect(editor).toContainText(SHORT);
    await expect(bar(page).getByRole('button', { name: 'Undo' })).toBeFocused();

    // Another tab opening the note meanwhile reads it as saved: no draft of the agent's text to take up and commit.
    await page.waitForTimeout(1000); // a draft is kept 400 ms after an edit
    const other = await page.context().newPage();
    await other.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
    await expect(editorOf(other)).toContainText(PASSAGE);
    await other.waitForTimeout(1000); // a draft is taken up once the note is read
    await expect(editorOf(other)).not.toContainText(SHORT);
    await other.close();

    // An edit from before the new text into it: Undo couldn't put the original back exactly, so the bar goes, the edit yours.
    await select(editor, 'something. A decision');
    await page.keyboard.type('X');
    await expect(bar(page)).toHaveCount(0);
    await expect(editor).toContainText('they decided X log keeps the reasons.');
    await expect(said(page).filter({ hasText: 'Kept: you edited across the changed text' })).toHaveCount(1);
    await page.keyboard.press('ControlOrMeta+s');
    const mine = BODY.replace(`something. ${PASSAGE}`, 'X log keeps the reasons.');
    await expect.poll(() => saved(page, s)).toBe(mine);

    // The change met another writer's, merged by hand: its conflict markers wait for ⌘S, never saved on the way.
    await select(editor, OTHER);
    await page.keyboard.press('ControlOrMeta+j');
    await page.keyboard.press('Enter');
    const made = answered(page, 'changes');
    await page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('button', { name: 'Make clearer' }).click();
    expect((await made).status()).toBe(201);
    await run(s, 'Clearer.', 'People have to read the log.', OTHER);
    await expect(editor).toContainText('People have to read the log.');
    const theirs = mine.replace(OTHER, 'Nobody reads it.');
    const etag = (await (await page.request.get(at(s.vault, s.path))).json()).etag as string;
    expect((await page.request.put(at(s.vault, s.path), { headers: s.headers, data: { body: theirs, etag } })).status()).toBe(200);
    await page.keyboard.press('ControlOrMeta+s');
    const clash = page.getByRole('region', { name: 'Changed elsewhere while you edited' });
    await expect(clash).toBeVisible();
    await clash.getByRole('button', { name: 'Merge by hand' }).click();
    await expect(clash).toHaveCount(0);
    await page.waitForTimeout(1500); // time for a commit to have gone
    expect(await saved(page, s)).toBe(theirs);
  } finally {
    await tearDown(page, s);
  }
});

test('Change… is off, saying why, without a chief of staff', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'off');
  try {
    expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers: s.headers, data: { agent_id: null } })).status()).toBe(200);
    await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
    await select(editorOf(page), PASSAGE);
    await page.keyboard.press('ControlOrMeta+j');
    const change = page.getByRole('menuitem', { name: 'Change…' });
    await expect(change).toBeFocused();
    await expect(change).toHaveAttribute('aria-disabled', 'true');
    await expect(change).toHaveAccessibleDescription(/^Pick a chief of staff in Settings → Agents/);
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'Change the selected text' })).toHaveCount(0);
  } finally {
    await tearDown(page, s);
  }
});

test('a whole short note: select all of it, Change…, and it changes whole; past 5,000 characters Change… is off, saying why', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'whole');
  try {
    const front = '---\ntitle: Decision memory\n---\n', head = '# Decision memory\n\n';
    const text = (n: number) => head + 'A decision log keeps the reasons. '.repeat(200).slice(0, n - head.length - 1) + '\n'; // n characters
    const put = async (body: string) => {
      const now = await (await page.request.get(at(s.vault, s.path))).json();
      expect((await page.request.put(at(s.vault, s.path), { headers: s.headers, data: { body, etag: now.etag } })).status()).toBe(200);
    };
    const selectAll = async () => {
      await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
      await page.reload(); // the note as it's saved now, not as this page last had it
      await expect(editorOf(page)).toContainText('A decision log keeps the reasons.');
      await editorOf(page).click();
      await page.keyboard.press('ControlOrMeta+a');
      await page.keyboard.press('ControlOrMeta+j');
      return page.getByRole('menuitem', { name: 'Change…' });
    };
    // At most 5,000 characters, the whole note (what the editor shows, after its frontmatter) is a passage like any.
    await put(front + text(5_000));
    const change = await selectAll();
    await expect(change).toBeFocused();
    await expect(change).not.toHaveAttribute('aria-disabled', 'true');
    await page.keyboard.press('Enter');
    const made = answered(page, 'changes');
    await page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('button', { name: 'Make shorter' }).click();
    expect((await made).status()).toBe(201);
    const shorter = `${head}A decision log keeps the reasons.\n`;
    await run(s, 'Shortened it.', shorter, '# Decision memory');
    await expect(editorOf(page)).not.toContainText('reasons. A decision log');
    await bar(page).getByRole('button', { name: 'Done' }).click();
    await expect.poll(() => saved(page, s)).toBe(front + shorter); // the frontmatter as it was
    // One more character, and Change… is off, saying why; Ask an agent still asks about it.
    await put(front + text(5_001));
    const off = await selectAll();
    await expect(off).toBeFocused();
    await expect(off).toHaveAttribute('aria-disabled', 'true');
    await expect(off).toHaveAccessibleDescription('The selection is over 5,000 characters: select less to change it, or ask an agent about it');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'Change the selected text' })).toHaveCount(0);
  } finally {
    await tearDown(page, s);
  }
});

test('on a phone: the menu and the field are sheets, Make clearer, and Done (360 px)', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 360, height: 740 });
  const s = await setUp(page, playwright, baseURL, 'phone');
  try {
    await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
    await select(editorOf(page), PASSAGE);
    const menu = page.getByRole('menu', { name: 'Selected text' });
    await expect(menu).toBeVisible();
    await menu.getByRole('menuitem', { name: 'Change…' }).click();
    const field = page.getByRole('dialog', { name: 'Change the selected text' });
    await expect(field).toBeVisible();
    const [box, pane] = [(await field.boundingBox())!, (await page.getByRole('region', { name: 'Note' }).boundingBox())!];
    expect(box.width).toBeGreaterThan(pane.width - 24); // a sheet, the pane's width
    expect((await field.getByRole('button', { name: 'Make clearer' }).boundingBox())!.height).toBe(44); // a finger's size
    const made = answered(page, 'changes');
    await field.getByRole('button', { name: 'Make clearer' }).click();
    expect((await made).status()).toBe(201);
    await expect(page.locator('.cm-changing')).toHaveText(PASSAGE);
    await run(s, 'Clearer.', SHORT);
    await expect(editorOf(page)).toContainText(SHORT);
    const done = bar(page).getByRole('button', { name: 'Done' });
    await expect(done).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await done.click();
    await expect.poll(() => saved(page, s)).toBe(BODY.replace(PASSAGE, SHORT));
  } finally {
    await tearDown(page, s);
  }
});
