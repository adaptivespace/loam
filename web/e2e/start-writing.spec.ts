// Start writing (#90): on a fresh install, as the installer leaves it, the Notes page makes the notes base kept in loam
// (ADR 0072) at the first press and opens a first note, the caret in it: no code, token or setting. A link to a note
// that isn't there offers to make it, into a new folder; both are there after a reload, linked. No agent can read the
// notes, so nothing offers to ask one; once one may, Ask an agent, ⌘J and the selection's menu are there, and they go
// again with its grant. Two tabs pressing at once make one base. Setup's "Your notes" offers the same, and is done.
// While loam has no backup folder, the page says the notes aren't backed up. Switched off, the notes say so, and Activate
// the notes here switches them on. Nothing names GitHub or Obsidian.
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { Locator, Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';
import { authenticator } from './totp';

test.describe.configure({ timeout: 120_000 }); // a server's start, the first run, and a 6-digit code of its own (totp.ts)

const noHost = async (page: Page) => expect(await page.locator('body').innerText()).not.toMatch(/GitHub|Obsidian/);
const pane = (page: Page) => page.getByRole('region', { name: 'Note' });

/** The text selected in the editor, as a mouse would (passage.spec.ts's). */
async function select(editor: Locator, text: string) {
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

/** Start writing on the Notes page: the first note open, the caret in it. */
async function startWriting(page: Page) {
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(pane(page).getByRole('heading', { name: 'Untitled', level: 1 })).toBeVisible();
  await expect(pane(page).getByRole('textbox', { name: 'The note' })).toBeFocused();
}

for (const phone of [false, true]) test(`a fresh install: Start writing, a linked note in a new folder, and a reload${phone ? ' at 360 px' : ''}`, async ({ page, fresh }) => {
  await firstRun(page, fresh.token);
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/knowledge');
  await expect(page.getByRole('link', { name: 'I keep my notes in a git repository' })).toBeVisible();
  await noHost(page);
  await startWriting(page);
  const note = pane(page);
  if (!phone) { // the list beside it has the note at once, never "Couldn't load its notes"
    await expect(page.locator('.list').getByRole('link', { name: /Untitled/ })).toBeVisible();
    await expect(page.getByText('Couldn’t load its notes')).toHaveCount(0);
  }
  await page.keyboard.type('Plans. See [[Garden]].');
  await page.keyboard.press('Enter'); // off its line, the link is drawn as one
  await page.keyboard.press('ControlOrMeta+s');
  await expect(note.getByRole('status')).toHaveText('Saved');

  // No agent may read it: nothing offers to ask one, ⌘J does nothing, and a selection has no menu.
  await expect(page.getByRole('button', { name: 'Ask an agent' })).toHaveCount(0);
  await page.keyboard.press('ControlOrMeta+j');
  await select(note.getByRole('textbox', { name: 'The note' }), 'Plans');
  await page.waitForTimeout(800); // longer than a selection takes to settle
  await expect(page.getByRole('menu', { name: 'Selected text' })).toHaveCount(0);
  await expect(page.getByRole(phone ? 'dialog' : 'complementary', { name: 'About this passage' })).toHaveCount(0);
  await noHost(page);

  // The link to a note that isn't there: loam offers to make it, here in a new folder.
  await note.locator('.cm-atomic-wiki-link', { hasText: 'Garden' }).click();
  const form = page.getByRole('dialog', { name: 'New note' });
  await expect(form.getByLabel('Title')).toHaveValue('Garden');
  await expect(form.getByLabel('Folder')).toHaveValue(''); // an empty base has no folder but the top
  await form.getByLabel('Folder').selectOption({ label: 'New folder…' });
  await form.getByRole('textbox', { name: 'New folder' }).fill('Ideas');
  await expect(form.getByText('Ideas/Garden.md')).toBeVisible();
  await noHost(page);
  await form.getByRole('button', { name: 'Create' }).click();
  await expect(note.getByRole('heading', { name: 'Garden', level: 1 })).toBeVisible();

  await page.reload();
  await expect(note.getByRole('heading', { name: 'Garden', level: 1 })).toBeVisible();
  await expect(note.getByRole('link', { name: 'Untitled', exact: true })).toBeVisible(); // linked from it
  await noHost(page);
  await page.goto('/#/knowledge'); // the list, a phone's too: the folder, the first note, and the warning
  await expect(page.locator('.list').getByText('Ideas')).toBeVisible();
  await expect(page.locator('.list').getByRole('link', { name: /Untitled/ })).toBeVisible();
  await expect(page.getByText('Your notes aren’t backed up: loam has no backup folder.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'How to set one' })).toHaveAttribute('href', '#/settings/backups');
  await noHost(page);
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.goto('/#/settings/setup');
  await expect(page.getByRole('list', { name: 'Finish setting up loam' }).getByRole('listitem').filter({ hasText: /^Your notes/ })).toContainText('Done');
});

test('Start writing in two tabs at once makes one base, and both write in the same first note', async ({ page, fresh }) => {
  await firstRun(page, fresh.token);
  const other = await page.context().newPage();
  await Promise.all([page, other].map((p) => p.goto('/#/knowledge')));
  // both show it before either presses: a tab whose vaults load after the other's press shows the base, rightly
  const start = (p: Page) => p.getByRole('button', { name: 'Start writing' });
  for (const p of [page, other]) await expect(start(p)).toBeVisible();
  await Promise.all([page, other].map((p) => start(p).click()));
  for (const p of [page, other]) await expect(pane(p).getByRole('heading', { name: 'Untitled', level: 1 })).toBeVisible();
  expect(page.url()).toBe(other.url());
  const { vaults } = await (await page.request.get('/ui/api/vaults')).json();
  expect(vaults.map((v: { name: string; local: boolean }) => [v.name, v.local])).toEqual([['Notes', true]]);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json();
  expect(integrations).toHaveLength(1);
  await other.close();
});

test('Ask an agent shows once an agent may read the notes, and goes with its grant', async ({ page, fresh }) => {
  const { secret } = await firstRun(page, fresh.token);
  const code = authenticator(secret);
  await startWriting(page);
  await page.keyboard.type('A thought worth asking about.');
  await page.keyboard.press('ControlOrMeta+s');
  await expect(pane(page).getByRole('status')).toHaveText('Saved');
  await expect(page.getByRole('button', { name: 'Ask an agent' })).toHaveCount(0);
  const at = page.url();
  const headers = await writeHeaders(page);
  const [{ id: vault }] = (await (await page.request.get('/ui/api/vaults')).json()).vaults;
  const made = await page.request.post('/ui/api/agents', { headers, data: { name: 'assistant', scopes: ['write'], clearance: 'restricted',
    vault_grants: [{ vault_id: vault, level: 'read' }], code: await code() } });
  expect(made.status(), await made.text()).toBe(201);
  const agent = (await made.json()).id as number;

  await page.goto('/#/settings'); // away and back: the page asks again, with no reload
  await page.goto(at);
  const ask = pane(page).getByRole('toolbar', { name: 'Note' }).getByRole('button', { name: 'Ask an agent' });
  await expect(ask).toBeVisible();
  const editor = pane(page).getByRole('textbox', { name: 'The note' });
  await editor.click();
  await select(editor, 'thought');
  await expect(page.getByRole('menu', { name: 'Selected text' }).getByRole('menuitem', { name: /Ask an agent/ })).toBeVisible();
  await page.keyboard.press('ControlOrMeta+j'); // the menu, Change… focused (#87): ↓ to Ask an agent
  await expect(page.getByRole('menuitem', { name: /^Change…/ })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('complementary', { name: 'About this passage' })).toBeVisible();

  expect((await page.request.patch(`/ui/api/agents/${agent}`, { headers, data: { vault_grants: [] } })).status()).toBe(200);
  await page.goto('/#/settings');
  await page.goto(at);
  await expect(pane(page).getByRole('heading', { name: 'Untitled', level: 1 })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Ask an agent' })).toHaveCount(0);
});

for (const phone of [false, true]) test(`an agent's note says so, and an agent only adds to yours (#92)${phone ? ' at 360 px' : ''}`, async ({ page, fresh }) => {
  const { secret } = await firstRun(page, fresh.token);
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await startWriting(page);
  await page.keyboard.type('My own words.');
  await page.keyboard.press('ControlOrMeta+s');
  await expect(pane(page).getByRole('status')).toHaveText('Saved');
  const at = page.url();
  const headers = await writeHeaders(page);
  const [{ id: vault }] = (await (await page.request.get('/ui/api/vaults')).json()).vaults;
  const made = await page.request.post('/ui/api/agents', { headers, data: { name: 'curator', scopes: ['write'], clearance: 'restricted',
    vault_grants: [{ vault_id: vault, level: 'write' }], code: await authenticator(secret)() } });
  expect(made.status(), await made.text()).toBe(201);
  const { token } = await (await page.request.post(`/ui/api/agents/${(await made.json()).id}/tokens`, { headers })).json();
  const auth = { Authorization: `Bearer ${token}` };
  const note = (path: string) => `/api/v1/vaults/${vault}/notes/${encodeURIComponent(path)}`;
  expect((await page.request.put(note('Filed.md'), { headers: auth, data: { body: '---\ntitle: Filed\n---\nFiled by an agent.\n' } })).status()).toBe(201);
  const { etag } = await (await page.request.get(note('Untitled.md'), { headers: auth })).json();
  const changed = await page.request.put(note('Untitled.md'), { headers: auth, data: { body: 'Its words instead.\n', etag } });
  expect([changed.status(), (await changed.json()).error.code]).toEqual([403, 'add_only']);
  expect((await page.request.patch(note('Untitled.md'), { headers: auth, data: { append: '\n\nAdded by an agent.' } })).status()).toBe(200);

  await page.goto('/#/settings'); // away and back: the note as the agent left it
  await page.goto(at);
  await expect(pane(page).getByText('My own words.')).toBeVisible();
  await expect(pane(page).getByText('Added by an agent.')).toBeVisible();
  await expect(pane(page).getByText('Written by an agent')).toHaveCount(0); // yours
  await page.goto(at.replace('Untitled.md', 'Filed.md'));
  await expect(pane(page).getByRole('heading', { name: 'Filed', level: 1 })).toBeVisible();
  await expect(pane(page).getByText('Written by an agent')).toBeVisible();
});

test('a first sync slower than the first note’s write: Start writing says so and opens nothing; pressed again, it does', async ({ page, fresh }) => {
  await firstRun(page, fresh.token);
  const busy = '**/ui/api/vaults/*/notes/Untitled.md';
  await page.route(busy, (r) => r.request().method() === 'PUT' // the run lock held past the write's wait (scheduler.WRITE_WAIT)
    ? r.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ error: { code: 'busy', message: 'The vault is syncing; try again in a moment' } }) })
    : r.fallback());
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(page.getByText('loam is still setting your notes up: try again in a moment')).toBeVisible();
  expect(page.url()).not.toContain('/n/');
  await expect(page.getByText('This note isn’t there any more, or is hidden.')).toHaveCount(0);
  await page.unroute(busy);
  await page.getByRole('button', { name: 'Start writing' }).click(); // the base there is, and its first note now
  await expect(pane(page).getByRole('heading', { name: 'Untitled', level: 1 })).toBeVisible();
});

test('Setup’s Start writing on notes switched off says so, links to them, and leaves them off', async ({ page, fresh }) => {
  await firstRun(page, fresh.token);
  await startWriting(page);
  const headers = await writeHeaders(page);
  const [{ id }] = (await (await page.request.get('/ui/api/vaults')).json()).vaults;
  expect((await page.request.patch(`/ui/api/integrations/${id}`, { headers, data: { enabled: false } })).status()).toBe(200);
  await page.goto('/#/settings/setup');
  await page.getByRole('button', { name: 'Do it now: Your notes' }).click();
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(page.getByRole('alert')).toContainText('Your notes in loam are switched off.');
  await expect(page.getByRole('heading', { name: 'Your notes' })).toBeVisible(); // not done: still here
  expect((await (await page.request.get(`/ui/api/integrations/${id}`)).json()).enabled).toBe(false);
  await page.getByRole('link', { name: 'See them in Settings → Sources' }).click();
  await expect(page.getByRole('heading', { name: 'Notes', exact: true })).toBeVisible();
  expect(page.url()).toContain(`#/settings/sources/${id}`);
});

for (const phone of [false, true]) test(`notes switched off say so on the Notes page, and Activate the notes here switches them on${phone ? ' at 360 px' : ''}`, async ({ page, fresh }) => {
  await firstRun(page, fresh.token);
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await startWriting(page);
  await page.keyboard.type('Plans.');
  await page.keyboard.press('ControlOrMeta+s');
  await expect(pane(page).getByRole('status')).toHaveText('Saved');
  const [{ id }] = (await (await page.request.get('/ui/api/vaults')).json()).vaults;
  expect((await page.request.patch(`/ui/api/integrations/${id}`, { headers: await writeHeaders(page), data: { enabled: false } })).status()).toBe(200);

  await page.goto('/#/settings/sources'); // switched off there, then back to Notes, which reads its vaults again
  await page.goto('/#/knowledge');
  const list = page.getByRole('complementary', { name: 'Notes' });
  const off = list.getByRole('status').filter({ hasText: 'Your notes in loam are switched off.' });
  await expect(off).toBeVisible();
  await expect(list.getByRole('link', { name: /Untitled/ })).toBeVisible(); // yours still listed while off
  await expect(list.getByRole('button', { name: 'Make it intelligent' })).toHaveCount(0); // it would only say they're off
  await fits(page);
  await audit(page);
  // refused: said, and the focus stays on the button
  const patch = `**/ui/api/integrations/${id}`;
  await page.route(patch, (r) => r.request().method() === 'PATCH'
    ? r.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: { code: 'unavailable', message: 'loam is busy' } }) })
    : r.fallback());
  const activate = off.getByRole('button', { name: 'Activate the notes here' });
  await activate.click();
  await expect(page.getByText('Couldn’t switch them on: loam is busy')).toBeVisible();
  await expect(activate).toBeFocused();
  await page.unroute(patch);
  await activate.click();
  await expect(off).toHaveCount(0);
  await expect(page.getByText('Your notes are switched on')).toBeVisible();
  await expect(list).toBeFocused(); // the button gone: the list, as ListPane gives it
  await expect(list.getByRole('link', { name: /Untitled/ })).toBeVisible();
  expect((await (await page.request.get(`/ui/api/integrations/${id}`)).json()).enabled).toBe(true);

  // Make it intelligent as ever: its setup no longer says the notes are off
  const setup = await (await page.request.get(`/ui/api/reading/knowledge/setup?base_id=${id}`)).json();
  expect(JSON.stringify(setup)).not.toContain('notes_off');
  await list.getByRole('button', { name: 'Make it intelligent' }).click();
  const dialog = page.getByRole('dialog', { name: 'Make it intelligent' });
  await expect(dialog.getByRole('heading', { name: /^Agents on this computer/ })).toBeFocused();
  await expect(dialog).not.toContainText('switched off');
  await page.keyboard.press('Escape');
  // and Start writing: the base there is, on, so Setup's Your notes is done
  const base = await (await page.request.post('/ui/api/vaults/start', { headers: await writeHeaders(page), data: {} })).json();
  expect([base.id, base.enabled, base.health]).toEqual([id, true, 'ok']);
  await page.goto('/#/settings/setup');
  await expect(page.getByRole('list', { name: 'Finish setting up loam' }).getByRole('listitem').filter({ hasText: /^Your notes/ })).toContainText('Done');
});

test.describe('with a backup folder', () => {
  const FOLDER = mkdtempSync(join(tmpdir(), 'loam-backups-'));
  test.use({ freshEnv: { LOAM_BACKUP_MOUNT: FOLDER, LOAM_BACKUP_DIR: '/home/sam/loam-backups' } });
  test.afterAll(() => rmSync(FOLDER, { recursive: true, force: true }));

  for (const phone of [false, true]) test(`Setup's Your notes: Start writing makes the base, done, and no warning${phone ? ' at 360 px' : ''}`, async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    if (phone) await page.setViewportSize({ width: 360, height: 780 });
    await page.goto('/#/settings/setup');
    await page.getByRole('button', { name: 'Do it now: Your notes' }).click();
    await expect(page.getByRole('button', { name: 'Start writing' })).toBeFocused();
    await noHost(page);
    await page.getByRole('button', { name: 'Start writing' }).click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Setup');
    await expect(page.getByRole('list', { name: 'Finish setting up loam' }).getByRole('listitem').filter({ hasText: /^Your notes/ })).toContainText('Done');
    await page.goto('/#/knowledge');
    await expect(page.getByText('No notes yet.')).toBeVisible();
    await expect(page.getByText(/aren’t backed up/)).toHaveCount(0);
    await noHost(page);
  });
});
