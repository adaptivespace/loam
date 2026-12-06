// User & Memory: USER.md edited in the vaults' editor (NoteEditor, NoteSave, NoteConflict), with its count against the
// limit; an agent's change in between is a conflict you settle; the history shows that change and Undo saves the text
// from before it. Over the limit, the save fails with loam's message. Desktop and a 360 px phone, with no sideways
// scroll. Its memories half is agents.spec.ts's memory test. The Suggestions an agent's review makes: their diff,
// Approve, Dismiss, a stale one and the badge on Settings → User & Memory. Honcho's card beside USER.md, the memories by
// session with each fact's level, count and Why, and Delete, at desktop and 360 px.
import { createServer, type AddressInfo, type Socket } from 'node:net';
import type { Page, PlaywrightWorkerArgs } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

type UserMd = { body: string; etag: string };

/** USER.md emptied, as your save, so the spec starts from nothing whatever ran before it. */
async function emptied(page: Page) {
  const headers = await writeHeaders(page);
  const now = (await (await page.request.get('/ui/api/user-md')).json()) as UserMd;
  if (now.body) expect((await page.request.put('/ui/api/user-md', { headers, data: { body: '', etag: now.etag } })).status()).toBe(200);
}

/** A restricted agent (it reads all goals) with a token: what may change USER.md. */
async function restricted(page: Page, name: string) {
  const headers = await writeHeaders(page);
  const agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name, scopes: ['read', 'write'] } })).json()) as { id: number };
  const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
  return { id: agent.id, token: token as string, remove: () => page.request.delete(`/ui/api/agents/${agent.id}`, { headers }) };
}

const saved = async (page: Page) => ((await (await page.request.get('/ui/api/user-md')).json()) as UserMd);

/** USER.md set to `body`, as your save. */
async function put(page: Page, body: string) {
  expect((await page.request.put('/ui/api/user-md', { headers: await writeHeaders(page), data: { body, etag: (await saved(page)).etag } })).status()).toBe(200);
}

/** The agent's suggestions, as its nightly review makes them over its token: each answers 201. */
async function suggest(playwright: PlaywrightWorkerArgs['playwright'], baseURL: string | undefined, token: string, ...made: Record<string, unknown>[]) {
  const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  for (const data of made) {
    const r = await api.post('/api/v1/user-md/suggestions', { headers: { Authorization: `Bearer ${token}` }, data });
    expect(r.status(), await r.text()).toBe(201);
  }
  await api.dispose();
}

/** None left waiting, stale or dismissed, so the badge and later specs start from nothing, and a run again can make the
 * same suggestions: a dismissed one refuses its twin for 30 days. */
async function cleared(page: Page) {
  expect((await page.request.delete('/e2e/user-md/suggestions')).status()).toBe(204);
}

type Version = { id: number; author_id: number; author: string };
const versions = async (page: Page) => ((await (await page.request.get('/ui/api/user-md/versions')).json()).versions as Version[]);

/** Who made USER.md's versions newer than version `after`, newest first, as the history names them (AboutYou.svelte's
 * who(), mirrored): this test's, whatever a run before left. */
const madeSince = async (page: Page, after: number) =>
  (await versions(page)).filter((v) => v.id > after).map((v) => (v.author_id === 0 ? 'You' : v.author));
const editor = (page: Page) => page.getByRole('region', { name: 'USER.md' }).locator('.cm-content');

test('User & Memory: USER.md in the vault editor with its count, an agent’s change as a conflict, its history and Undo', async ({ page, playwright, baseURL }) => {
  await page.goto('/');
  await emptied(page);
  const before = (await versions(page))[0]?.id ?? 0; // the newest version from before this test
  const assistant = await restricted(page, 'e2e-profile');
  try {
    await page.goto('/#/settings/memory');
    const nav = page.getByRole('navigation', { name: 'Settings' });
    await expect(nav.getByRole('list', { name: 'Agents' }).getByRole('link', { name: 'User & Memory' })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('heading', { name: 'User & Memory', level: 1 })).toBeVisible();
    const region = page.getByRole('region', { name: 'USER.md' });
    await expect(region.getByText('0 of 1,375 characters')).toBeVisible();

    // Yours: typed in the editor (CodeMirror, NoteEditor), counted as loam counts (code points: the emoji is one), ⌘S saves.
    await editor(page).click();
    await page.keyboard.insertText('Likes tea 🍵.');
    await expect(region.getByText('12 of 1,375 characters')).toBeVisible();
    await expect(region.getByRole('status')).toHaveText('Edited');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(region.getByRole('status')).toHaveText('Saved');
    const mine = await saved(page);
    expect(mine.body).toBe('Likes tea 🍵.');

    // An agent's change meanwhile: your next save meets it, side by side.
    const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const added = await api.post('/api/v1/user-md', { headers: { Authorization: `Bearer ${assistant.token}` },
      data: { operations: [{ action: 'add', text: 'Works as a teacher.' }], etag: mine.etag } });
    expect(added.status(), await added.text()).toBe(200);
    await api.dispose();
    await editor(page).click();
    await page.keyboard.press('ControlOrMeta+End');
    await page.keyboard.insertText(' With milk.');
    await page.keyboard.press('ControlOrMeta+s');
    const conflict = page.getByRole('region', { name: 'Changed elsewhere while you edited' });
    await expect(conflict.getByText('Theirs, as it is now')).toBeVisible();
    await expect(conflict).toContainText('Works as a teacher.');
    await expect(region.getByRole('status')).toHaveText('Changed elsewhere');
    await conflict.getByRole('button', { name: 'Take theirs' }).click();
    await expect(editor(page)).toContainText('Works as a teacher.');
    // Yours for ten seconds more, as a vault note's: Undo shows the two again.
    await expect(page.getByText('Took theirs: yours is gone once this goes')).toBeVisible();
    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(conflict).toContainText('With milk.');
    await conflict.getByRole('button', { name: 'Take theirs' }).click();
    await expect(editor(page)).toContainText('Works as a teacher.');
    const toasts = page.getByRole('button', { name: 'Dismiss' });
    while (await toasts.count()) await toasts.first().click(); // the history's Undo below is the one to find

    // The history: the agent's change, by name, its diff side by side; Undo saves the text from before it. This test's
    // versions only, newest first, above the ones a run before left.
    const history = page.getByRole('list', { name: 'History' }).getByRole('listitem');
    const author = (n: number) => history.nth(n).locator('.author');
    const change = history.nth(0);
    expect(await madeSince(page, before)).toEqual(['e2e-profile', 'You']);
    await expect(author(0)).toHaveText('e2e-profile');
    await expect(author(1)).toHaveText('You');
    await change.getByRole('button', { name: 'Show change' }).click();
    const diff = change.getByRole('region', { name: /e2e-profile’s change/ });
    await expect(diff.getByText('Before', { exact: true })).toBeVisible();
    await diff.getByRole('button', { name: 'Undo' }).click();
    await expect(region.getByRole('status')).toHaveText('Saved');
    await expect.poll(async () => (await saved(page)).body).toBe('Likes tea 🍵.');
    expect(await madeSince(page, before)).toEqual(['You', 'e2e-profile', 'You']); // a new version: nothing was deleted
    await expect(author(0)).toHaveText('You');
    await expect(author(1)).toHaveText('e2e-profile');
    await expect(editor(page)).not.toContainText('teacher');

    // Over the limit: refused, and the save says so, with loam's message; your text stays.
    await editor(page).click();
    await page.keyboard.press('ControlOrMeta+End');
    await page.keyboard.insertText(` ${'x'.repeat(1400)}`);
    await expect(region.getByText('1,413 of 1,375 characters')).toBeVisible();
    await page.keyboard.press('ControlOrMeta+s');
    await expect(region.getByRole('status')).toHaveText('Not saved');
    await expect(region.getByRole('alert')).toContainText('USER.md would be 1,413 of 1,375 characters: nothing was written');
    expect((await saved(page)).body).toBe('Likes tea 🍵.');
  } finally {
    await page.goto('/#/settings'); // leave the page before emptying it, so nothing is saved on the way out
    await emptied(page);
    expect.soft((await assistant.remove()).ok()).toBe(true);
  }
});

test('Suggestions: the review’s changes wait with their diff, reason and facts; Approve, Dismiss, a stale one, and the badge', async ({ page, playwright, baseURL }) => {
  await page.goto('/');
  await cleared(page);
  await put(page, 'Works as a teacher.\n\nPrefers tea to coffee.');
  const assistant = await restricted(page, 'e2e-review');
  try {
    const facts = ['The owner is a head teacher.', 'The owner drinks coffee, not tea.'];
    await suggest(playwright, baseURL, assistant.token,
      { operations: [{ action: 'patch', old_text: 'a teacher', text: 'a head teacher' }], reason: 'Memory says the owner was promoted.', facts: facts.slice(0, 1) },
      { operations: [{ action: 'remove', old_text: 'Prefers tea to coffee.' }], reason: 'Memory says the owner drinks coffee now.', facts: facts.slice(1) },
      { operations: [{ action: 'patch', old_text: 'tea to coffee', text: 'green tea to coffee' }], reason: 'A narrower preference.', facts: [] },
      { operations: [{ action: 'add', text: 'Cycles to work.' }], reason: 'Room for a new fact.', facts: [] });
    await page.goto('/#/settings/memory');
    const link = page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'User & Memory' });
    await expect(link.getByLabel('4 suggestions waiting')).toHaveText('4');

    const list = page.getByRole('list', { name: 'Suggestions' });
    const item = (reason: string) => list.getByRole('listitem').filter({ hasText: reason }).first();
    await expect(list.getByRole('listitem').filter({ hasText: 'e2e-review' })).toHaveCount(4);
    // Each one: its agent, its reason, the facts it rests on, and the change side by side, as Approve would write it.
    const promoted = item('Memory says the owner was promoted.');
    await expect(promoted.getByRole('list', { name: 'From memory' })).toHaveText('The owner is a head teacher.');
    const diff = promoted.getByRole('region', { name: /e2e-review’s suggestion/ });
    await expect(diff.getByText('Before', { exact: true })).toBeVisible();
    await expect(diff.locator('figure').last()).toContainText('Works as a head teacher.');

    // Approve: a new version, the agent's, in the editor and the history; the badge counts one fewer.
    await diff.getByRole('button', { name: 'Approve' }).click();
    await expect(editor(page)).toContainText('Works as a head teacher.');
    await expect(link.getByLabel('3 suggestions waiting')).toBeVisible();
    await expect(page.getByRole('list', { name: 'History' }).getByRole('listitem').first()).toContainText(/e2e-review\s*approved by you/);
    expect((await saved(page)).body).toBe('Works as a head teacher.\n\nPrefers tea to coffee.');

    // Another approved takes the entry a third patches: that one turns stale at once, says why, and can only be dismissed.
    await item('Memory says the owner drinks coffee now.').getByRole('button', { name: 'Approve' }).click();
    await expect(editor(page)).not.toContainText('tea to coffee');
    const narrower = item('A narrower preference.');
    await expect(narrower.getByText('Stale', { exact: true })).toBeVisible();
    await expect(narrower).toContainText('Stale, nothing was written: operations.0 (patch): old_text is in no entry');
    await expect(narrower.getByRole('button', { name: 'Approve' })).toHaveCount(0);
    expect((await saved(page)).body).toBe('Works as a head teacher.');
    await expect(link.getByLabel('1 suggestion waiting')).toBeVisible();

    // Dismiss: gone from the list, kept for the review to read; the stale one too.
    await item('Room for a new fact.').getByRole('button', { name: 'Dismiss' }).click();
    await narrower.getByRole('button', { name: 'Dismiss' }).click();
    await expect(list).toBeHidden();
    await expect(link.locator('.badge')).toBeHidden();
    expect((await saved(page)).body).toBe('Works as a head teacher.');
  } finally {
    await page.goto('/#/settings');
    await cleared(page);
    await emptied(page);
    expect.soft((await assistant.remove()).ok()).toBe(true);
  }
});

test('User & Memory: Honcho’s card beside USER.md, memories by session, each fact’s level, count and Why, at desktop and 360 px', async ({ page, playwright, baseURL }) => {
  // Honcho is server.py's fake: your comment goes to it by the memory job, run now; the deriver's and dream's
  // conclusions, and your card, are put there as Honcho would make them.
  await page.goto('/');
  await emptied(page);
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'honcho', name: 'Memory', config: { base_url: 'http://honcho-api:8000' }, secret_refs: { api_key: 'E2E_HONCHO_KEY' } } });
  expect(made.status()).toBe(201);
  const honcho = (await made.json()).id;
  const agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-words', scopes: ['write'] } })).json()) as { id: number };
  const people: string[] = [];
  try {
    expect((await page.request.post(`/ui/api/integrations/${honcho}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${honcho}`, { headers, data: { enabled: true } })).status()).toBe(200);
    const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
    const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const goal = await (await api.post('/api/v1/goals', { headers: { Authorization: `Bearer ${token}` },
      data: { title: 'Plan the move', horizon: 'day', date: new Date().toISOString().slice(0, 10) } })).json();
    await api.dispose();
    const said = await page.request.post(`/ui/api/goals/${goal.id}/comments`, { headers, data: { body_md: 'I take the train on Mondays' } });
    expect(said.status()).toBe(201); // it reaches e2e-words, which follows its goal
    expect((await page.request.post('/e2e/memory/work')).status()).toBe(204);
    const comment = (await said.json()).id;
    for (const data of [{ content: 'Takes the train on Mondays', times_derived: 3, comment_id: comment },
      { content: 'Commutes by rail', level: 'deductive', comment_id: comment }, { content: 'Plans ahead', level: 'inductive' }]) {
      expect((await page.request.post('/e2e/honcho/conclusion', { data })).status()).toBe(200);
    }
    expect((await page.request.put('/e2e/honcho/card', { data: { facts: ['Takes the train on Mondays', 'Lives near the lake'] } })).status()).toBe(204);
    await put(page, 'Takes the train on Mondays.');
    // A merge you made (ADR 0065 §5): your decision, in loam's words, in the shared view once the job posts it.
    for (const name of ['Sam Lee', 'Samantha Lee']) people.push((await (await page.request.post('/ui/api/contacts', { headers, data: { name } })).json()).id);
    const view = await (await page.request.get(`/ui/api/contacts/${people[0]}/merge?other=${people[1]}`)).json();
    expect((await page.request.post(`/ui/api/contacts/${people[0]}/merge`, { headers, data: { other_id: people[1], keep: people[0], fields: view.fields,
      context_md: view.context_md, seen: Object.fromEntries(view.contacts.map((c: { id: string; modified_at: string }) => [c.id, c.modified_at])) } })).status()).toBe(200);
    expect((await page.request.post('/e2e/memory/work')).status()).toBe(204);

    await page.goto('/#/settings/memory');
    // The card, beside USER.md: each fact USER.md already says, marked.
    const card = page.getByRole('complementary', { name: 'What Honcho keeps as stable facts about you' });
    await expect(card.getByRole('listitem')).toHaveText([/^Takes the train on Mondays\s*In USER.md$/, 'Lives near the lake']);
    const paper = page.getByRole('region', { name: 'USER.md' }).locator('.paper');
    await expect(paper).toBeVisible();
    const [left, right] = [await paper.boundingBox(), await card.boundingBox()];
    expect(right!.x).toBeGreaterThanOrEqual(left!.x + left!.width); // beside it

    // By session: the goal's, linked; the dream's, Other; the agent's own. Each fact's level, and how often it was seen.
    const facts = page.getByRole('list', { name: 'Memories from Plan the move' }).locator(':scope > li');
    await expect(facts).toHaveText([/Commutes by rail/, /Takes the train on Mondays/]); // newest first
    await expect(facts.first()).toContainText('worked out');
    await expect(facts.last()).toContainText('you said');
    await expect(facts.last()).toContainText('seen 3 times');
    await expect(page.getByRole('heading', { name: 'Plan the move' }).getByRole('button', { name: 'Plan the move' })).toBeVisible();
    await expect(page.getByRole('list', { name: 'Memories from Other' }).getByRole('listitem')).toHaveText([/Plans ahead.*pattern/]);
    await expect(page.getByRole('list', { name: 'e2e-words’s memories' }).getByRole('listitem')).toHaveText([/I take the train on Mondays/]);
    const kinds = page.getByRole('list', { name: 'Memories by where they came from' });
    await expect(kinds.getByRole('listitem')).toHaveText(['Goals2', 'Your decisions1', 'Agents’ own1', 'Other1']);
    const decided = page.getByRole('list', { name: 'Memories from your contact decisions' }).getByRole('listitem');
    await expect(decided).toHaveText([/is the same person as/]);
    await expect(decided.getByRole('link', { name: 'Your decision' })).toHaveAttribute('href', `#/contacts/${people[0]}`); // the contact kept
    await expect(page.getByRole('list', { name: 'What Honcho concluded from your words, by level' }).getByRole('listitem'))
      .toHaveText(['you said2', 'worked out1', 'pattern1']); // your decision is explicit too: it's yours, as you said it

    // The level filter, beside the agent's.
    await page.getByLabel('Level', { exact: true }).selectOption('deductive');
    await expect(facts).toHaveText([/Commutes by rail/]);
    await expect(page.getByRole('list', { name: 'Memories from Other' })).toHaveCount(0); // the shared view's of that level only
    await expect(page.getByRole('list', { name: 'e2e-words’s memories' })).toHaveCount(0);
    await page.getByLabel('Level', { exact: true }).selectOption('');
    await expect(facts).toHaveCount(2);

    // Delete all doesn't wait for Honcho's counts: with the summary failing, it's there for the agent picked, and the
    // level filter, the shared view's, is off for it.
    const summary = '**/ui/api/memories/summary';
    await page.route(summary, (r) => r.fulfill({ status: 503, json: { error: { code: 'memory_unavailable', message: 'Honcho is unavailable' } } }));
    await page.goto(`/#/settings/memory?agent=${agent.id}`);
    await page.reload();
    await expect(page.getByLabel('Agent', { exact: true })).toHaveValue(String(agent.id));
    await expect(page.getByRole('list', { name: 'e2e-words’s memories' })).toBeVisible();
    await expect(page.getByRole('list', { name: 'Memories by where they came from' })).toHaveCount(0); // no summary
    await expect(page.getByRole('button', { name: 'Delete all of e2e-words’s memories' })).toBeEnabled();
    await expect(page.getByLabel('Level', { exact: true })).toBeDisabled();
    await page.unroute(summary);
    await page.goto('/#/settings/memory');
    await page.reload();

    // Why: the comment it came from, from loam's own records, linked.
    const tea = facts.filter({ hasText: 'Takes the train on Mondays' });
    await tea.getByRole('button', { name: 'Why' }).click();
    const why = tea.getByRole('list', { name: 'Why: the messages it came from' });
    await expect(why).toContainText('I take the train on Mondays');
    await expect(why.getByRole('button', { name: 'Your comment' })).toBeVisible();

    // Delete still works: gone here, and in Honcho.
    const other = page.getByRole('list', { name: 'Memories from Other' }).getByRole('listitem');
    await other.getByRole('button', { name: 'Delete', exact: true }).click();
    await other.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(page.getByRole('list', { name: 'Memories from Other' })).toHaveCount(0);
    await page.reload();
    await expect(facts).toHaveCount(2);
    await expect(page.getByRole('list', { name: 'Memories from Other' })).toHaveCount(0);

    // On a phone: the card under USER.md, Why open, no sideways scroll.
    await page.setViewportSize({ width: 360, height: 740 });
    const [top, under] = [await paper.boundingBox(), await card.boundingBox()];
    expect(under!.y).toBeGreaterThanOrEqual(top!.y + top!.height);
    await tea.getByRole('button', { name: 'Why' }).click();
    await why.getByRole('button', { name: 'Your comment' }).scrollIntoViewIfNeeded();
    await expect(why.getByRole('button', { name: 'Your comment' })).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await page.setViewportSize({ width: 1440, height: 900 });
    // The link opens the goal your comment is on.
    await why.getByRole('button', { name: 'Your comment' }).click();
    await expect(page).toHaveURL(/#\/$/);
    await expect(page.getByText('Plan the move').first()).toBeVisible();
  } finally {
    await page.goto('/#/settings');
    await emptied(page);
    await page.request.delete('/e2e/honcho/yours');
    for (const id of people) await page.request.delete(`/ui/api/contacts/${id}`, { headers });
    expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok()).toBe(true);
    expect.soft((await page.request.delete(`/ui/api/integrations/${honcho}`, { headers })).ok()).toBe(true);
  }
});

test('what you type while a save is on its way, then close the tab at once, is kept as its draft', async ({ page }) => {
  // The clock paused: the draft's own timer (lib/notesave KEEP_MS) never runs. The save sent where it never comes back,
  // a port that takes the connection and never answers, so loam never has it: what's typed after it is the leaving's
  // alone to keep. The tab closed, not reloaded: a reload ends that connection while the page still runs, and the
  // failed save's retry would keep the draft instead.
  const held: Socket[] = [];
  const silent = createServer((socket) => held.push(socket));
  await new Promise<void>((listening) => silent.listen(0, '127.0.0.1', listening));
  const nowhere = `http://127.0.0.1:${(silent.address() as AddressInfo).port}/`;
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 1_000);
  await page.goto('/');
  await emptied(page);
  await page.route('**/ui/api/user-md', (route) => (route.request().method() === 'PUT' ? route.continue({ url: nowhere }) : route.continue()));
  const again = await page.context().newPage();
  try {
    await page.goto('/#/settings/memory');
    await editor(page).click();
    await page.keyboard.insertText('Likes tea.');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(page.getByRole('region', { name: 'USER.md' }).getByRole('status')).toHaveText('Saving…');
    await page.keyboard.insertText(' With milk.');
    await page.close({ runBeforeUnload: false });

    await again.goto('/#/settings/memory');
    const region = again.getByRole('region', { name: 'USER.md' });
    await expect(editor(again)).toHaveText('Likes tea. With milk.');
    await expect(region.getByRole('status')).toHaveText('Edited');
    await again.keyboard.press('ControlOrMeta+s');
    await expect(region.getByRole('status')).toHaveText('Saved');
    expect((await saved(again)).body).toBe('Likes tea. With milk.');
  } finally {
    for (const socket of held) socket.destroy();
    silent.close();
    await again.goto('/#/settings');
    await emptied(again);
  }
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('User & Memory at 360 px, with no sideways scroll', async ({ page }) => {
    await page.goto('/');
    await emptied(page);
    const headers = await writeHeaders(page);
    const now = await saved(page);
    expect((await page.request.put('/ui/api/user-md', { headers, data: { body: `Works as a teacher.\n\n${'A long fact '.repeat(20)}`, etag: now.etag } })).status()).toBe(200);
    try {
      await page.goto('/#/settings');
      await page.getByRole('link', { name: 'User & Memory' }).click();
      await expect(page.getByRole('heading', { name: 'User & Memory', level: 1 })).toBeVisible();
      await expect(editor(page)).toContainText('Works as a teacher.');
      await page.getByRole('list', { name: 'History' }).getByRole('button', { name: 'Show change' }).first().click();
      await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    } finally {
      await page.goto('/#/settings');
      await emptied(page);
    }
  });

  test('Suggestions at 360 px: its diff, Approve, the badge, no sideways scroll', async ({ page, playwright, baseURL }) => {
    await page.goto('/');
    await cleared(page);
    await put(page, `Works as a teacher.\n\n${'A long fact '.repeat(20)}`);
    const assistant = await restricted(page, 'e2e-review-phone');
    try {
      await suggest(playwright, baseURL, assistant.token, { operations: [{ action: 'patch', old_text: 'as a teacher', text: 'as a head teacher at the school by the lake' }],
                                                      reason: 'Memory says the owner was promoted.', facts: ['The owner is a head teacher at the school by the lake.'] });
      await page.goto('/#/settings');
      await page.reload(); // loam opened afresh: the badge is read as it starts
      await expect(page.getByRole('link', { name: 'User & Memory' }).getByLabel('1 suggestion waiting')).toBeVisible();
      await page.getByRole('link', { name: 'User & Memory' }).click();
      const item = page.getByRole('list', { name: 'Suggestions' }).getByRole('listitem').first();
      await expect(item).toContainText('Memory says the owner was promoted.');
      await expect(item.getByRole('region', { name: /e2e-review-phone’s suggestion/ })).toContainText('school by the lake');
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      await item.getByRole('button', { name: 'Approve' }).click();
      await expect(editor(page)).toContainText('Works as a head teacher at the school by the lake.');
      await expect(page.getByRole('list', { name: 'Suggestions' })).toBeHidden();
    } finally {
      await page.goto('/#/settings');
      await cleared(page);
      await emptied(page);
      expect.soft((await assistant.remove()).ok()).toBe(true);
    }
  });
});
