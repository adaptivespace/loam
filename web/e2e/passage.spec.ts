import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { facesLoaded, writeHeaders } from './helpers';

// Ask an agent about a passage of a note (ADR 0046, version B): select it in the editor, ask in the panel beside the
// note (a sheet on a 360px phone), and get an answer with the note as it was, naming other notes with @. The panel only
// answers (#87): no run of it is offered a change, and a card from before keeps its text with Copy and no Apply. The
// orchestrator's and the runner's sides are stubbed with their tokens, as chat.spec.ts does. A vault of its own
// (server.py's Passages.git); each test writes the note it asks about, so a test never meets another's change.

const PASSAGE = 'A decision log keeps the reasons next to the outcome.';
const BODY = `---\ntitle: Decision memory\n---\n# Decision memory\n\n🧩 Teams forget why they decided something. ${PASSAGE} Written at the time, it costs five minutes.\n\nThe log only pays off if people read it.\n`;
const NEW = 'A decision log keeps the reasons next to the outcome, and the weekly review is where it gets read.';
const HINT = 'It answers here, and reads the notes you name. To change text, pick Change… on a selection in the note.';
const at = (vault: number, path: string) => `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;

type Setup = { vault: number; path: string; id: number; name: string; tokenId: number; auth: Record<string, string>; headers: Record<string, string>; starter: APIRequestContext };

/** `only`: the vault made one loam only reads, or the note append-only, once the note is written. */
async function setUp(page: Page, playwright: { request: { newContext: (o: object) => Promise<APIRequestContext> } }, baseURL: string | undefined, label: string,
  { body = BODY, only }: { body?: string; only?: 'read' | 'append' } = {}): Promise<Setup> {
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
  const path = `Concepts/Decision memory ${label} ${Date.now()}.md`;
  expect((await page.request.put(at(vault, path), { headers, data: { body } })).status()).toBe(201);
  if (only) {
    const change = only === 'read' ? { permission: 'read' } : { config: { ...config, append_only_paths: [path] } };
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: change })).status()).toBe(200);
  }
  const name = `e2e-passage-${label}`.slice(0, 20);
  const agent = await page.request.post('/ui/api/agents', { headers, data: { name, description: 'Answers in e2e', scopes: ['write'], vault_grants: [{ vault_id: vault, level: 'read' }] } });
  expect(agent.status()).toBe(201);
  const id = (await agent.json()).id as number;
  expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: id } })).status()).toBe(200); // who the panel asks first
  const issued = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  return { vault, path, id, name, tokenId: issued.id, auth: { Authorization: `Bearer ${issued.token}` }, headers, starter };
}

async function tearDown(page: Page, s: Setup) {
  await s.starter.dispose();
  await page.request.put('/ui/api/agents/chief-of-staff', { headers: s.headers, data: { agent_id: null } });
  await page.request.delete(`/ui/api/agents/${s.id}`, { headers: s.headers });
  await page.request.delete(`/ui/api/orchestrator/tokens/${s.tokenId}`, { headers: s.headers });
  expect.soft((await page.request.delete(`/ui/api/integrations/${s.vault}`, { headers: s.headers })).ok()).toBe(true);
}

/** The text selected in the editor, as a mouse would: a DOM range, which CodeMirror takes as its selection. */
async function select(editor: Locator, text: string) {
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
  }, text);
  await editor.page().waitForFunction((wanted) => getSelection()?.toString() === wanted, text);
}

/** The panel: beside the note on a desktop; a modal sheet, a dialog, on a phone. */
const passagePanel = (page: Page, label: string) => page.getByRole(label === 'phone' ? 'dialog' : 'complementary', { name: 'About this passage' });

/** Select the passage and ask: Ctrl/Cmd+J on a desktop (its menu, Change… focused: ↓ to Ask an agent, #87), the
 *  formatting bar's Ask on a phone. */
async function ask(page: Page, label: string, s: Setup): Promise<Locator> {
  await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
  const editor = page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note' });
  await expect(editor).toContainText(PASSAGE);
  await select(editor, PASSAGE);
  if (label === 'desktop') {
    await page.keyboard.press('ControlOrMeta+j');
    await expect(page.getByRole('menuitem', { name: /^Change…/ })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
  } else await page.getByRole('toolbar', { name: 'Formatting' }).getByRole('button', { name: 'Ask an agent' }).click();
  const panel = passagePanel(page, label);
  await expect(panel).toBeVisible();
  await expect(panel.locator('blockquote')).toContainText(PASSAGE);
  await expect(panel.getByLabel('Agent')).toHaveValue(String(s.id)); // your chief of staff, unless you pick another
  if (label === 'phone') {
    expect((await panel.boundingBox())?.width).toBe(360); // a sheet over the whole page
    await expect(panel).toHaveAttribute('aria-modal', 'true');
    for (const key of ['Tab', 'Tab', 'Tab', 'Tab', 'Tab', 'Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab']) {
      await page.keyboard.press(key);
      expect(await panel.evaluate((el) => el.contains(document.activeElement))).toBe(true); // the focus stays in the sheet
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
  return panel;
}

/** The orchestrator's and the runner's part: the waiting turn's run, its bundle; then its reply. A panel's run is
 *  never offered a change (#87): no propose_change tool, told it can't change the note, and a proposal is refused. */
async function run(s: Setup, reply: string, quoted: string | null = `> ${PASSAGE}`) {
  const r = await (await s.starter.post(`/api/v1/agents/${s.id}/runs`, { headers: s.auth })).json();
  const own = { Authorization: `Bearer ${r.run_token}` };
  const bundle = await (await s.starter.get(`/api/v1/runs/${r.run_id}/bundle`, { headers: own })).json();
  if (quoted) expect(bundle.prompt).toContain(quoted); // the passage, quoted, in its prompt
  expect(bundle.prompt).toContain("You can't change the note from this chat"); // the panel only answers
  const listed = await (await s.starter.post('/mcp', { headers: own, data: { jsonrpc: '2.0', id: 1, method: 'tools/list' } })).json();
  expect(listed.result.tools.map((t: { name: string }) => t.name)).not.toContain('propose_change');
  expect((await s.starter.post('/api/v1/chat/proposal', { headers: own, data: { text: 'Changed.' } })).status()).toBe(404);
  expect((await s.starter.post(`/api/v1/runs/${r.run_id}/end`, { headers: s.auth, data: { status: 'ok', reply } })).status()).toBe(200);
  return bundle;
}

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`select a passage, ask, and get an answer with the note as it was (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    const s = await setUp(page, playwright, baseURL, label);
    try {
      const panel = await ask(page, label, s);
      const box = panel.getByLabel('Ask about the passage');
      await box.fill('How is this different from an ADR?');
      await box.press('Enter');
      await expect(page).toHaveURL(/\?chat=[0-9A-HJKMNP-TV-Z]{26}$/); // a chat, which Chat lists too
      await expect(panel.locator('.mine')).toHaveText('How is this different from an ADR?');
      const mark = page.locator('.cm-passage');
      if (label === 'desktop') {
        await expect(mark).toHaveText(PASSAGE); // marked, its number in the margin
        await expect(page.locator('.cm-passage-line')).toHaveAttribute('data-passage', '1');
      }
      await run(s, 'An ADR is a decision log with a fixed form, for architecture.');
      await expect(panel.locator('.reply').getByText('An ADR is a decision log with a fixed form')).toBeVisible();
      await expect(panel.getByRole('region', { name: 'Proposed change' })).toHaveCount(0);
      await expect(panel.locator('.hint')).toHaveText(HINT); // it answers; a change is Change…
      expect((await (await page.request.get(at(s.vault, s.path))).json()).body).toBe(BODY); // the text stays as it is

      // In Chat as any chat; opening the note from there brings the panel back, the passage marked.
      const chat = page.url().split('?chat=')[1];
      await page.goto(`/#/chat/${chat}`);
      await page.getByRole('link', { name: /Decision memory/ }).first().click();
      await expect(page).toHaveURL(new RegExp(`\\?chat=${chat}$`));
      await expect(panel.locator('.reply').getByText('An ADR is a decision log with a fixed form')).toBeVisible();
      if (label === 'desktop') {
        await expect(mark).toHaveText(PASSAGE);
        // Ctrl/Cmd+J while typing in the panel leaves its chat and your draft alone, with text selected in the note too.
        await page.getByRole('region', { name: 'Note' }).locator('.cm-line').filter({ hasText: 'The log only pays off' }).click();
        await page.keyboard.press('Home');
        await page.keyboard.press('Shift+End'); // selected with the keys: in CodeMirror's own selection at once
        await panel.getByLabel('Ask about the passage').fill('A draft');
        await page.keyboard.press('ControlOrMeta+j');
        await expect(page).toHaveURL(new RegExp(`\\?chat=${chat}$`));
        await expect(panel.getByLabel('Ask about the passage')).toHaveValue('A draft');
      }
      // Esc closes it, and you're back in the note's text.
      await panel.getByLabel('Ask about the passage').focus();
      await page.keyboard.press('Escape');
      await expect(panel).toHaveCount(0);
      await expect(mark).toHaveCount(0);
      await expect(page).not.toHaveURL(/\?chat=/);
      await expect(page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note' })).toBeFocused();

      // Another note's address with this chat: not opened there, on the wrong note.
      await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent('Concepts/Weekly review.md')}?chat=${chat}`);
      await expect(page.getByRole('status').or(page.getByRole('alert')).filter({ hasText: 'isn’t about a passage of this note' })).toBeVisible();
      await expect(passagePanel(page, label)).toHaveCount(0);
      await expect(page).not.toHaveURL(/\?chat=/);
    } finally {
      await tearDown(page, s);
    }
  });

  test(`select a passage, ask naming two notes with @: an answer, and no change offered (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    const s = await setUp(page, playwright, baseURL, label);
    try {
      const panel = await ask(page, label, s);
      const box = panel.getByLabel('Ask about the passage');
      await expect(box).toHaveAttribute('placeholder', 'Ask about it… @ adds a note');
      const finder = page.getByRole('dialog', { name: 'Add a note or agent' });
      await box.pressSequentially('Expand on this using @');
      await expect(finder).toBeVisible();
      await page.keyboard.type('weekly rev');
      await expect(finder.getByRole('option', { name: /Weekly review/ })).toBeVisible();
      await page.keyboard.press('Enter');
      await box.pressSequentially('and @');
      await page.keyboard.type('architecture dec');
      await expect(finder.getByRole('option', { name: /Architecture decision records/ })).toBeVisible();
      await page.keyboard.press('Enter');
      await expect(finder).toHaveCount(0);
      await expect(box).toHaveValue('Expand on this using Weekly review and Architecture decision records ');
      await box.press('Enter');
      await expect(panel.locator('.mine').getByRole('list', { name: 'Notes' }).getByRole('listitem')).toHaveText(['▤ Weekly review', '▤ Architecture decision records']);

      const bundle = await run(s, `Here it is, from your two notes: ${NEW}`);
      expect(bundle.chat_files.files.map((f: { path: string }) => f.path.split('/')[1]).sort()).toEqual(['Architecture decision records.md', 'Weekly review.md']);
      await expect(panel.locator('.reply').getByText('the weekly review is where it gets read')).toBeVisible(); // new text in its reply
      await expect(panel.getByRole('region', { name: 'Proposed change' })).toHaveCount(0);
      await expect(panel.getByRole('button', { name: /Apply/ })).toHaveCount(0);
      expect((await (await page.request.get(at(s.vault, s.path))).json()).body).toBe(BODY);
    } finally {
      await tearDown(page, s);
    }
  });
}

test('a card from before the panel only answered keeps its text and Copy, with no Apply', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'old card');
  try {
    const panel = await ask(page, 'desktop', s);
    const box = panel.getByLabel('Ask about the passage');
    await box.fill('Make it longer');
    await box.press('Enter');
    await expect(page).toHaveURL(/\?chat=/);
    await run(s, 'Longer.');
    await expect(panel.locator('.reply').getByText('Longer.')).toBeVisible();
    const chat = page.url().split('?chat=')[1];
    const reply = (await (await page.request.get(`/ui/api/chat/conversations/${chat}`)).json()).messages.at(-1).id as string;
    expect((await page.request.put(`/e2e/chat/messages/${reply}/proposal`, { data: { text: NEW } })).status()).toBe(204);
    await page.reload();
    const card = panel.getByRole('region', { name: 'Proposed change' });
    await expect(card).toContainText('Change to passage 1');
    await expect(card.locator('.change')).toHaveText(NEW);
    await expect(card.getByRole('button')).toHaveText(['Copy']); // Copy alone: no Apply
    expect((await page.request.post(`/ui/api/chat/messages/${reply}/apply`, { headers: s.headers })).status()).toBe(404); // nor its route
    expect((await (await page.request.get(at(s.vault, s.path))).json()).body).toBe(BODY);
  } finally {
    await tearDown(page, s);
  }
});

// --- the selection's menu and the whole note ---------------------------------------------------------------------

const editorOf = (page: Page) => page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note', exact: true });
const selectionMenu = (page: Page) => page.getByRole('menu', { name: 'Selected text' });

/** Where `text` starts and ends in the editor, in the page's coordinates: inside its first and its last character;
 *  measured in the editor's own faces, as `drag` is. */
async function ends(editor: Locator, text: string) {
  await facesLoaded(editor.page(), editor);
  return editor.evaluate((el, wanted) => {
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      const i = n.textContent!.indexOf(wanted);
      if (i < 0) continue;
      const r = document.createRange();
      r.setStart(n, i);
      r.setEnd(n, i + 1);
      const a = r.getBoundingClientRect();
      r.setStart(n, i + wanted.length - 1);
      r.setEnd(n, i + wanted.length);
      const b = r.getBoundingClientRect();
      // Just past the last character (a full stop is a few px wide: a point inside it may fall before its middle).
      return { x0: a.left + 1, y0: a.top + a.height / 2, x1: b.right + 1, y1: b.top + b.height / 2 };
    }
    throw new Error(`Not in the editor: ${wanted}`);
  }, text);
}

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`a selection made with the mouse has its menu, in the Reader's link menu's look, and Ask opens the panel on it (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    const s = await setUp(page, playwright, baseURL, `menu-${label}`);
    try {
      await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
      const editor = editorOf(page);
      await expect(editor).toContainText(PASSAGE);
      const at = await ends(editor, PASSAGE);
      await page.mouse.move(at.x0, at.y0);
      await page.mouse.down();
      await page.mouse.move((at.x0 + at.x1) / 2, (at.y0 + at.y1) / 2, { steps: 4 });
      await page.mouse.move(at.x1, at.y1, { steps: 4 });
      await page.waitForTimeout(700); // past the keys' pause: still dragging, so no menu
      await expect(selectionMenu(page)).toHaveCount(0);
      await page.mouse.up();
      const menu = selectionMenu(page);
      await expect(menu).toBeVisible();
      expect(await page.evaluate(() => getSelection()?.toString())).toBe(PASSAGE);
      await expect(menu.getByRole('menuitem')).toHaveText(['Change… ⌘J', 'Ask an agent']); // Change… first (#87)
      const item = menu.getByRole('menuitem').nth(1);
      await expect(item).toHaveAccessibleName('Ask an agent');
      // The Reader's link menu's look: the app's ink, rounded; 32 px items, or a sheet at the pane's foot with 44 px ones.
      const look = await menu.evaluate((el) => {
        const probe = document.createElement('div');
        probe.style.color = 'var(--ink)';
        document.body.append(probe);
        const ink = getComputedStyle(probe).color;
        probe.remove();
        return { bg: getComputedStyle(el).backgroundColor, ink, radius: getComputedStyle(el).borderRadius };
      });
      expect([look.bg, look.radius]).toEqual([look.ink, '10px']);
      const [box, itemBox, pane] = [await menu.boundingBox(), await item.boundingBox(), await page.getByRole('region', { name: 'Note' }).boundingBox()];
      if (label === 'phone') {
        expect(itemBox!.height).toBe(44);
        expect(box!.width).toBeGreaterThan(pane!.width - 24);
        expect(pane!.y + pane!.height - (box!.y + box!.height)).toBeLessThan(16);
      } else {
        expect(itemBox!.height).toBe(32);
        expect(box!.y).toBeGreaterThan(at.y1); // under the selection's end, on screen
        expect(box!.x + box!.width).toBeLessThanOrEqual(viewport.width);
      }
      await item.click();
      await expect(menu).toHaveCount(0);
      const panel = passagePanel(page, label);
      await expect(panel).toBeVisible();
      await expect(panel.locator('blockquote')).toContainText(PASSAGE);
      await expect(panel.getByLabel('Ask about the passage')).toBeFocused();
    } finally {
      await tearDown(page, s);
    }
  });

  test(`the selection's menu by the keys: ↓ into it, Esc back to the editor, Tab still indents; a press elsewhere or a collapsed selection closes it (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    const s = await setUp(page, playwright, baseURL, `keys-${label}`);
    try {
      await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
      const editor = editorOf(page);
      await expect(editor).toContainText(PASSAGE);
      const line = page.getByRole('region', { name: 'Note' }).locator('.cm-line').filter({ hasText: 'The log only pays off' });
      await line.click();
      await page.keyboard.press('End');
      await page.keyboard.press('Shift+Home'); // selected with the keys: the menu after a pause
      const menu = selectionMenu(page);
      const ask = menu.getByRole('menuitem', { name: 'Ask an agent' });
      const change = menu.getByRole('menuitem', { name: 'Change…' });
      await expect(menu).toBeVisible();
      await expect(editor).toBeFocused(); // it doesn't take the focus by itself
      await expect(page.locator('[aria-live=polite]').filter({ hasText: 'A menu for the selected text is open: the down arrow moves into it' })).toHaveCount(1);
      await page.keyboard.press('ArrowDown');
      await expect(change).toBeFocused(); // its first item
      await page.keyboard.press('ArrowDown');
      await expect(ask).toBeFocused();
      await page.keyboard.press('ArrowDown'); // round
      await expect(change).toBeFocused();
      await page.keyboard.press('ArrowUp');
      await expect(ask).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(menu).toHaveCount(0);
      await expect(editor).toBeFocused();
      expect(await page.evaluate(() => getSelection()?.toString())).toBe('The log only pays off if people read it.'); // as it was
      await page.waitForTimeout(700);
      await expect(menu).toHaveCount(0); // not again for the selection Esc closed it on

      await page.keyboard.press('Shift+ArrowLeft'); // another selection: its menu
      await expect(menu).toBeVisible();
      await page.keyboard.press('ArrowRight'); // collapsed: closed
      await expect(menu).toHaveCount(0);
      await page.keyboard.press('Shift+Home');
      await expect(menu).toBeVisible();
      await page.getByRole('region', { name: 'Note' }).getByRole('heading', { level: 1 }).click(); // a press elsewhere
      await expect(menu).toHaveCount(0);

      await line.click();
      await page.keyboard.press('End');
      await page.keyboard.press('Shift+Home');
      await expect(menu).toBeVisible();
      // Tab and Shift+Tab stay the editor's while the menu shows: a list item is indented and dedented as before.
      await page.keyboard.press('Tab');
      await expect(editor).toBeFocused();
      await expect.poll(() => line.evaluate((el) => el.textContent ?? '')).toMatch(/^\s+The log only pays off/);
      await expect(menu).toBeVisible();
      await page.keyboard.press('Shift+Tab');
      await expect(editor).toBeFocused();
      await expect.poll(() => line.evaluate((el) => el.textContent ?? '')).toMatch(/^The log only pays off/);
      await expect(menu).toBeVisible();
      await page.keyboard.press('ArrowDown');
      await page.keyboard.press('ArrowDown');
      await expect(ask).toBeFocused();
      await page.keyboard.press('Enter');
      const panel = passagePanel(page, label);
      await expect(panel).toBeVisible();
      await expect(panel.locator('blockquote')).toContainText('The log only pays off if people read it.');
      expect((await (await page.request.get(at(s.vault, s.path))).json()).body).toBe(BODY); // indented and dedented again
    } finally {
      await tearDown(page, s);
    }
  });
}

const LONG = `---\ntitle: Long memory\n---\n# Long memory\n\n${'A decision log is read before a question is opened again. '.repeat(100)}\n`;

// The editor holds the note's text without its frontmatter, split as the note opened. Split anew, the saved file would
// give these to the frontmatter: the passage was refused, "Select the passage again", until the note was opened again.
for (const [label, body, typed, saved] of [
  ['a blank line', BODY, '\n', BODY.replace('---\n# ', '---\n\n# ')],
  ['a frontmatter', BODY.replace(/^---[\s\S]*?---\n/, ''), '---\ntitle: Decision memory\n---\n', BODY],
] as const) {
  test(`${label} typed at the top of the note: a passage is asked about and changed as before`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    const s = await setUp(page, playwright, baseURL, `top-${typed.length}`, { body });
    try {
      await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
      const editor = editorOf(page);
      await expect(editor).toContainText(PASSAGE);
      await editor.focus();
      await page.keyboard.press('ControlOrMeta+Home');
      await page.keyboard.type(typed);
      await select(editor, PASSAGE);
      await page.getByRole('toolbar', { name: 'Note' }).getByRole('button', { name: 'Ask an agent' }).click();
      const panel = passagePanel(page, 'desktop');
      await expect(panel.locator('blockquote')).toContainText(PASSAGE);
      await expect(page.locator('.cm-passage')).toHaveText(PASSAGE); // marked where it is, not a line off
      expect((await (await page.request.get(at(s.vault, s.path))).json()).body).toBe(saved);
      await panel.getByRole('button', { name: 'Close' }).click();

      await select(editor, PASSAGE);
      await page.keyboard.press('ControlOrMeta+j');
      await page.keyboard.press('Enter');
      const asked = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/ui/api/chat/changes'));
      await page.getByRole('dialog', { name: 'Change the selected text' }).getByRole('button', { name: 'Make shorter' }).click();
      const from = saved.indexOf(PASSAGE);
      expect((await asked).status()).toBe(201);
      expect((await asked).request().postDataJSON().anchor).toMatchObject({ from, to: from + PASSAGE.length, passage: PASSAGE });
      await expect(page.locator('.cm-changing')).toHaveText(PASSAGE);
      await page.getByRole('group', { name: 'Change in place' }).getByRole('button', { name: 'Stop' }).click();
    } finally {
      await tearDown(page, s);
    }
  });
}

test('the passage stays marked where it is, or not at all, as the raw text is edited and shown again unsaved', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'marks');
  try {
    const editor = editorOf(page), mark = page.locator('.cm-passage');
    const toggle = async (raw: boolean) => {
      await page.keyboard.press('ControlOrMeta+e');
      await expect(page.locator('.note-editor.raw')).toHaveCount(raw ? 1 : 0);
      await page.locator('.cm-content').focus(); // a new editor, with a name of its own when raw
    };
    for (const [edit, change, marked] of [
      ['a frontmatter line added', async () => { // after `title:`
        await page.keyboard.press('ControlOrMeta+Home');
        await page.keyboard.press('ArrowDown');
        await page.keyboard.press('End');
        await page.keyboard.type('\ntype: concept');
      }, true],
      ['the frontmatter deleted', async () => {
        await page.keyboard.press('ControlOrMeta+Home');
        for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowDown');
        await page.keyboard.press('Delete');
      }, true],
      ['typed below the passage', async () => {
        await page.keyboard.press('ControlOrMeta+End');
        await page.keyboard.type('More.');
      }, true],
      ['typed above the passage', async () => {
        await page.keyboard.press('ControlOrMeta+Home');
        for (let i = 0; i < 3; i++) await page.keyboard.press('ArrowDown');
        await page.keyboard.type('More.');
      }, false],
    ] as [string, () => Promise<void>, boolean][]) {
      await test.step(edit, async () => {
        const path = s.path.replace('.md', `, ${edit}.md`); // a note of its own: leaving one saves its edit
        expect((await page.request.put(at(s.vault, path), { headers: s.headers, data: { body: BODY } })).status()).toBe(201);
        await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(path)}`);
        await expect(page).toHaveURL(new RegExp(`${encodeURIComponent(`${edit}.md`)}$`));
        await expect(page.locator('[data-passage-panel]')).toHaveCount(0); // the note before's: gone with it
        await expect(editor).toContainText(PASSAGE);
        await editor.focus();
        await page.keyboard.press('ControlOrMeta+Home');
        if (edit.startsWith('typed')) await page.keyboard.press('Enter'); // a blank line at the top too, saved as the text's
        await select(editor, PASSAGE);
        await page.getByRole('toolbar', { name: 'Note' }).getByRole('button', { name: 'Ask an agent' }).click();
        await expect(mark).toHaveText(PASSAGE);
        await editor.focus();
        await toggle(true);
        await expect(mark).toHaveText(PASSAGE);
        await change();
        await toggle(false);
        await expect(page.getByRole('region', { name: 'Note' }).locator('.status')).toHaveText('Edited'); // not saved: the panel's passage is of the version before
        if (marked) await expect.soft(mark).toHaveText(PASSAGE);
        else await expect.soft(mark).toHaveCount(0);
      });
    }
  } finally {
    await tearDown(page, s);
  }
});

test('Ctrl/Cmd+J with nothing selected asks about the whole note: an answer, and no change offered', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'whole');
  try {
    await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
    await expect(editorOf(page)).toContainText(PASSAGE);
    await page.getByRole('region', { name: 'Note' }).locator('.cm-line').filter({ hasText: 'The log only pays off' }).click(); // a caret, nothing selected
    await page.keyboard.press('ControlOrMeta+j');
    const panel = page.getByRole('complementary', { name: 'About this note' });
    await expect(panel).toBeVisible();
    await expect(panel.locator('blockquote')).toHaveText('Whole note: Decision memory');
    await expect(panel.getByLabel('Agent')).toHaveValue(String(s.id)); // your chief of staff, loaded: Enter sends to it
    await expect(panel.getByRole('button', { name: '✓ whole note' })).toBeDisabled(); // on from the start
    await expect(page.locator('.cm-passage')).toHaveCount(0); // nothing marked: it's all of it
    const box = panel.getByLabel('Ask about the note');
    await box.fill('What is this note about?');
    await box.press('Enter');
    await expect(page).toHaveURL(/\?chat=/);
    const bundle = await run(s, 'Why decisions need their reasons written down.', '> 🧩 Teams forget why they decided something.');
    expect(bundle.prompt).toContain('whole note');
    expect(bundle.chat_files.files.map((f: { path: string }) => f.path.split('/')[1])).toEqual([s.path.split('/')[1]]); // a copy, as @ adds one
    await expect(panel.locator('.reply').getByText('Why decisions need their reasons written down.')).toBeVisible();
    await expect(panel.getByRole('region', { name: 'Proposed change' })).toHaveCount(0);
    await expect(panel.locator('.hint')).toHaveText(HINT);
  } finally {
    await tearDown(page, s);
  }
});

test('a long note asked about whole gets an answer; its selection\'s menu follows the scroll', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'long');
  try {
    const now = await (await page.request.get(at(s.vault, s.path))).json();
    expect((await page.request.put(at(s.vault, s.path), { headers: s.headers, data: { body: LONG, etag: now.etag } })).status()).toBe(200);
    await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
    const editor = editorOf(page);
    await expect(editor).toContainText('A decision log is read');
    // The selection's menu follows it as the note scrolls, and stays on screen when the selection has gone off it.
    await select(editor, 'is read before a question');
    const menu = selectionMenu(page);
    await expect(menu).toBeVisible();
    const scroller = page.getByRole('region', { name: 'Note' }).locator('.scroll');
    const before = (await menu.boundingBox())!.y;
    await scroller.evaluate((el) => el.scrollBy(0, 60));
    await expect.poll(async () => Math.round(before - (await menu.boundingBox())!.y)).toBe(60);
    await scroller.evaluate((el) => el.scrollBy(0, 2000));
    const [shown, seen] = [(await menu.boundingBox())!, (await scroller.boundingBox())!];
    expect(shown.y).toBeGreaterThanOrEqual(seen.y);
    expect(shown.y + shown.height).toBeLessThanOrEqual(seen.y + seen.height);
    await page.keyboard.press('Escape');
    await expect(menu).toHaveCount(0);
    await page.keyboard.press('ArrowRight'); // nothing selected
    await scroller.evaluate((el) => el.scrollTo(0, 0));
    await page.getByRole('region', { name: 'Note' }).getByRole('button', { name: 'Ask an agent' }).click(); // the toolbar's: nothing selected
    const panel = page.getByRole('complementary', { name: 'About this note' });
    await expect(panel.locator('blockquote')).toHaveText('Whole note: Long memory');
    await expect(panel.getByLabel('Agent')).toHaveValue(String(s.id)); // your chief of staff, loaded: Enter sends to it
    const box = panel.getByLabel('Ask about the note');
    await box.fill('Summarise it');
    await box.press('Enter');
    await expect(page).toHaveURL(/\?chat=/);
    const bundle = await run(s, 'It says to read the log first.', null);
    expect(bundle.prompt).not.toContain('A decision log is read before'); // too long to quote: its copy alone
    await expect(panel.locator('.reply').getByText('It says to read the log first.')).toBeVisible();
  } finally {
    await tearDown(page, s);
  }
});

// --- the reading view, ask only ----------------------------------------------------------------------------------
// A note that opens without its editor (a vault loam only reads, an append-only note) is its reading view: a selection
// there maps to the note's Markdown through where each rendered part is, bold and links whole, and the panel asks only.

const MARKDOWN = '**decision log** keeps the [reasons](https://example.org/why)';
const FORMATTED = `---\ntitle: Decision memory\n---\n# Decision memory\n\n🧩 Teams forget why. A ${MARKDOWN} next to the outcome.\n\n`
  + '> A quote that\n> runs on two lines.\n\nThe log only pays off if people read it.\n';
const readingOf = (page: Page) => page.getByRole('region', { name: 'Note' }).locator('.body');

/** Drag over the reading view from the start of `first` to the end of `last`, as a mouse does. Measured once the note's
 *  faces have loaded: its text shows in a fallback first, and the swap moves every word. */
async function drag(page: Page, first: string, last: string) {
  await facesLoaded(page, readingOf(page));
  const at = await readingOf(page).evaluate((el, [a, b]) => {
    const box = (text: string, end: boolean) => {
      const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let n = walk.nextNode(); n; n = walk.nextNode()) {
        const i = n.textContent!.indexOf(text);
        if (i < 0) continue;
        const r = document.createRange();
        r.setStart(n, end ? i + text.length - 1 : i);
        r.setEnd(n, end ? i + text.length : i + 1);
        return r.getBoundingClientRect();
      }
      throw new Error(`Not in the note: ${text}`);
    };
    const [s, e] = [box(a, false), box(b, true)];
    return { x0: s.left + 1, y0: s.top + s.height / 2, x1: e.right - 1, y1: e.top + e.height / 2 };
  }, [first, last] as const);
  await page.mouse.move(at.x0, at.y0);
  await page.mouse.down();
  await page.mouse.move((at.x0 + at.x1) / 2, (at.y0 + at.y1) / 2, { steps: 4 });
  await page.mouse.move(at.x1, at.y1, { steps: 4 });
  await page.mouse.up();
}

/** The conversation the page's address names: its anchor as loam keeps it. */
async function anchorOf(page: Page) {
  return (await (await page.request.get(`/ui/api/chat/conversations/${page.url().split('?chat=')[1]}`)).json()).anchor;
}

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`a selection across bold and a link in a read-only note's reading view: its menu, the panel on exactly that Markdown, an answer and no Apply (${label})`, async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    const s = await setUp(page, playwright, baseURL, `read-${label}`, { body: FORMATTED, only: 'read' });
    try {
      await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
      await expect(readingOf(page)).toContainText('decision log keeps the reasons');
      await expect(page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note' })).toHaveCount(0); // no editor: the reading view
      await drag(page, 'decision log', 'reasons');
      expect(await page.evaluate(() => getSelection()?.toString())).toBe('decision log keeps the reasons');
      const menu = selectionMenu(page);
      await expect(menu).toBeVisible();
      if (label === 'desktop') { // Esc closes the menu and leaves you on the note; the next selection has it again
        await page.keyboard.press('Escape');
        await expect(menu).toHaveCount(0);
        await expect(readingOf(page)).toBeVisible();
        await drag(page, 'decision log', 'reasons');
        await expect(menu).toBeVisible();
      }
      if (label === 'desktop') await menu.getByRole('menuitem', { name: 'Ask an agent' }).click();
      else { // the toolbar's Ask, its tap taking the selection away first, as iOS Safari can: asked on what the menu opened on
        const button = page.getByRole('toolbar', { name: 'Note' }).getByRole('button', { name: 'Ask an agent' });
        await button.evaluate((b) => b.addEventListener('pointerdown', () => getSelection()?.removeAllRanges(), { once: true }));
        await button.hover();
        await page.mouse.down();
        await page.waitForTimeout(150); // the selection's going is heard before the tap ends
        await page.mouse.up();
      }
      const panel = passagePanel(page, label);
      await expect(panel).toBeVisible();
      await expect(panel.locator('blockquote')).toContainText(MARKDOWN); // the Markdown, bold and link whole
      await expect(panel.locator('.hint')).toHaveText(HINT); // asked only, said from the start
      await expect(panel.getByLabel('Ask about the passage')).toHaveAttribute('placeholder', 'Ask about it… @ adds a note');
      await expect(panel.getByLabel('Agent')).toHaveValue(String(s.id)); // your chief of staff, loaded: Enter sends to it
      const box = panel.getByLabel('Ask about the passage');
      await box.fill('Why does this matter?');
      await box.press('Enter');
      await expect(page).toHaveURL(/\?chat=[0-9A-HJKMNP-TV-Z]{26}$/);
      const anchor = await anchorOf(page);
      const from = FORMATTED.indexOf(MARKDOWN); // a JavaScript index: UTF-16 code units, the emoji before it two
      expect(anchor).toMatchObject({ from, to: from + MARKDOWN.length, passage: MARKDOWN });
      await run(s, 'Because the reasons are what get lost.', `> ${MARKDOWN}`);
      await expect(panel.locator('.reply').getByText('Because the reasons are what get lost.')).toBeVisible();
      await expect(panel.getByRole('region', { name: 'Proposed change' })).toHaveCount(0);
      await expect(panel.getByRole('button', { name: 'Apply to note' })).toHaveCount(0);
      await expect(panel.locator('.hint')).toHaveText(HINT); // and once the chat is loam's
    } finally {
      await tearDown(page, s);
    }
  });
}

test('an append-only note: Ctrl/Cmd+J with nothing selected asks about it whole, ask only; a selection over two blocks that can’t be mapped is refused', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await setUp(page, playwright, baseURL, 'append', { body: FORMATTED, only: 'append' });
  try {
    await page.goto(`/#/knowledge/${s.vault}/n/${encodeURIComponent(s.path)}`);
    await expect(page.getByLabel('This note takes additions at its end only')).toBeVisible(); // the reading view, with its addition box
    // A triple click selects a paragraph to the start of the next block: its own text is the passage.
    await readingOf(page).getByText('The log only pays off').click({ clickCount: 3 });
    await page.keyboard.press('ControlOrMeta+j');
    const asked = page.getByRole('complementary', { name: 'About this passage' });
    await expect(asked.locator('blockquote')).toContainText('“The log only pays off if people read it.”');
    await asked.getByRole('button', { name: 'Close panel' }).click();
    await drag(page, 'runs on', 'The log'); // from a quote's second line, which isn't placed, into the next paragraph
    await page.keyboard.press('ControlOrMeta+j');
    await expect(page.getByRole('status').or(page.getByRole('alert')).filter({ hasText: 'Select within one paragraph, or ask about the whole note with nothing selected' })).toBeVisible();
    await expect(page.getByRole('complementary', { name: /^About this/ })).toHaveCount(0); // no panel
    // Settled, a selection has its menu, which keeps what it was opened on for a tap on Ask that takes the selection away
    // (iOS). A key is no such tap: a click elsewhere and ⌘J straight after asks about the whole note, though Chromium has
    // the key before the click's selectionchange. staff-engineer: this step catches a ⌘J that uses what the menu
    // kept only while Chromium delivers the key before that selectionchange (39 of 40 times when an earlier issue was fixed); if
    // that order ever changes, the step passes without proving anything.
    await drag(page, 'runs on', 'The log');
    await expect(selectionMenu(page)).toBeVisible();

    await page.getByRole('region', { name: 'Note' }).getByRole('heading', { level: 1 }).first().click(); // nothing selected
    await page.keyboard.press('ControlOrMeta+j');
    const panel = page.getByRole('complementary', { name: 'About this note' });
    await expect(panel.locator('blockquote')).toHaveText('Whole note: Decision memory');
    await expect(panel.locator('.hint')).toHaveText(HINT);
    await expect(panel.getByLabel('Agent')).toHaveValue(String(s.id)); // your chief of staff, loaded: Enter sends to it
    const box = panel.getByLabel('Ask about the note');
    await box.fill('What is this note about?');
    await box.press('Enter');
    await expect(page).toHaveURL(/\?chat=/);
    expect(await anchorOf(page)).toMatchObject({ from: null, to: null });
    const bundle = await run(s, 'Why decisions need their reasons written down.', null);
    expect(bundle.chat_files.files.map((f: { path: string }) => f.path.split('/')[1])).toEqual([s.path.split('/')[1]]); // a copy, as @ adds one
    await expect(panel.locator('.reply').getByText('Why decisions need their reasons written down.')).toBeVisible();
    await expect(panel.getByRole('button', { name: 'Apply to note' })).toHaveCount(0);
  } finally {
    await tearDown(page, s);
  }
});
