// A hook, an address another app calls to add to your Inbox. Added in Settings → Sources like any source, it shows
// its address and who can reach it (from how loam serves https); a token takes the 6-digit code and is shown once,
// with the steps for Shortcuts, Home Assistant and curl; a call with it (as curl would make it) adds an entry to your
// Inbox, the same key changes it; the token's last call and its address show; revoked, it adds nothing. With the
// keyboard, on a desktop and at 360 px. A hook's action, Save to the Reader or Make a task.
import type { Page } from '@playwright/test';
import { periodStart } from '../src/lib/periods';
import { enterCode, expect, test } from './fixtures';
import { openPage, removeGoals, todayInLoam, writeHeaders } from './helpers';

test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json() as { integrations: { id: number; kind: string }[] };
  for (const i of integrations.filter((x) => x.kind === 'webhook')) {
    expect.soft((await page.request.delete(`/ui/api/integrations/${i.id}`, { headers })).ok(), 'cleanup: the hook').toBe(true);
  }
  expect.soft((await page.request.delete('/e2e/unplanned')).ok(), 'cleanup: your Inbox').toBe(true);
  expect.soft((await page.request.delete('/e2e/library')).ok(), 'cleanup: the Reader').toBe(true);
  await removeGoals(page, (t) => t.startsWith('E2E hook'));
  const { agents } = await (await page.request.get('/ui/api/agents')).json() as { agents: { id: number; name: string }[] };
  for (const a of agents.filter((x) => x.name.startsWith('e2e-hook'))) {
    expect.soft((await page.request.delete(`/ui/api/agents/${a.id}`, { headers })).ok(), 'cleanup: the agent').toBe(true);
  }
});

/** A call as Shortcuts, Home Assistant or curl makes it: the token in the header, the entry as JSON. */
async function call(page: Page, iid: string, token: string, data: object) {
  return page.request.post(`/api/v1/integrations/${iid}/push`, { data, headers: { Authorization: `Bearer ${token}` } });
}

for (const phone of [false, true]) test(`add a hook, make its token, add to your Inbox with it, revoke it${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('webhook');
  await expect(page.getByText(/An address another app calls to add to your Inbox, save a page to your Reader, make a task or hand it to an agent/)).toBeVisible();
  await expect(page.getByText(/pushed to loam by a browser extension/)).toHaveCount(0);
  await page.getByLabel('Name', { exact: true }).fill('Home');
  await page.getByLabel('Name', { exact: true }).press('Enter');

  await expect(page.getByRole('heading', { name: 'Home', exact: true })).toBeVisible();
  const iid = /#\/settings\/sources\/(\d+)$/.exec(page.url())![1];
  for (const gone of ['Sync now', 'Test', 'Discover']) await expect(page.getByRole('button', { name: gone, exact: true })).toHaveCount(0);
  const hook = page.getByRole('region', { name: 'Address and tokens' });
  await expect(hook.getByLabel('Address')).toHaveValue(`https://loam.example.com/api/v1/integrations/${iid}/push`); // its public address
  await expect(hook.getByText(/apps that reach loam’s address can call this hook/)).toBeVisible(); // https in front of loam, as here
  await expect(hook.getByText('No tokens yet')).toBeVisible();
  await page.getByRole('button', { name: 'Enable' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: 'Disable' })).toBeVisible();

  // A token, with the keyboard: it asks for the code, Enter in the code's field makes it.
  await hook.getByRole('button', { name: 'New token' }).focus();
  await page.keyboard.press('Enter');
  await enterCode(page);
  const shown = hook.getByLabel('New push token');
  await expect(shown).toHaveValue(/^loampush_[A-Za-z0-9]{32}$/);
  const token = await shown.inputValue();
  const shortcuts = hook.getByText('Apple Shortcuts');
  await shortcuts.focus();
  await page.keyboard.press('Enter');
  await expect(hook.getByText(/Add the action Get Contents of URL/)).toBeVisible();
  await hook.getByText('Home Assistant', { exact: true }).click();
  await expect(hook.locator('pre').first()).toContainText(`authorization: "Bearer ${token}"`);
  await expect(hook.locator('pre').first()).toContainText(`payload: '{"title": {{ title | to_json }}}'`); // any title, quotes too
  await hook.getByText('curl, or a script').click();
  await expect(hook.locator('pre').nth(1)).toContainText(`Authorization: Bearer ${token}`);
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await hook.getByRole('button', { name: 'Done, I’ve stored it' }).click();
  await expect(hook.getByLabel('New push token')).toHaveCount(0); // shown once
  await expect(page.getByText(token)).toHaveCount(0);
  await expect(hook.getByRole('row').nth(1)).toContainText(`${token.slice(0, token.indexOf('_') + 5)}…`);
  await expect(hook.getByRole('row').nth(1)).toContainText('Never');

  // Calls, as curl makes them: a new entry, then the same key changes it.
  const first = await call(page, iid, token, { title: 'Call the plumber', key: 'plumber' });
  expect(first.status(), await first.text()).toBe(201);
  const again = await call(page, iid, token, { title: 'Call the plumber @assistant', key: 'plumber' });
  expect(again.status()).toBe(200);
  expect(await again.json()).toEqual(await first.json());
  await page.reload();
  await expect(page.locator('table.log').getByRole('row').nth(1)).toContainText(/push.*ok.*1 updated/s);
  await expect(hook.getByRole('row').nth(1)).not.toContainText('Never'); // the last call, and from where
  await expect(hook.getByRole('row').nth(1).locator('.ip')).not.toBeEmpty();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.goto('/#/inbox');
  const entry = page.locator('li.entry').filter({ hasText: 'Call the plumber @assistant' });
  await expect(entry.locator('.title')).toHaveText('Call the plumber @assistant'); // as written: no one is mentioned
  await expect(entry.locator('.source')).toHaveText('Home'); // the hook it came from, by its name

  // Revoked, with the keyboard: it adds nothing.
  await page.goto(`/#/settings/sources/${iid}`);
  await hook.getByRole('button', { name: 'Revoke' }).focus();
  await page.keyboard.press('Enter');
  await hook.getByRole('button', { name: 'Revoke' }).last().focus();
  await page.keyboard.press('Enter');
  await expect(hook.getByText('No tokens yet')).toBeVisible();
  expect((await call(page, iid, token, { title: 'After revoking' })).status()).toBe(401);
});

// a hook's action. Chosen on Add (Save to the Reader here), its steps ask for a url, a call saves the page at it to
// your Reader once, and changing the action back to your Inbox takes the 6-digit code. With the keyboard, on a desktop
// and at 360 px.
for (const phone of [false, true]) test(`a hook that saves to the Reader, then adds to your Inbox once the code says so${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('webhook');
  const action = page.getByRole('group', { name: 'What a call does' });
  await expect(action.getByLabel('Add to your Inbox')).toBeChecked(); // what every hook did before an earlier change
  await action.getByLabel('Save to the Reader').focus();
  await page.keyboard.press('Space');
  await page.getByLabel('Name', { exact: true }).fill('Clipper');
  await page.getByLabel('Name', { exact: true }).press('Enter');

  await expect(page.getByRole('heading', { name: 'Clipper', exact: true })).toBeVisible();
  const iid = /#\/settings\/sources\/(\d+)$/.exec(page.url())![1];
  await expect(action.getByLabel('Save to the Reader')).toBeChecked();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByRole('button', { name: 'Disable' })).toBeVisible();
  const hook = page.getByRole('region', { name: 'Address and tokens' });
  await expect(hook.getByText(/Another app saves pages to your Reader by calling this address/)).toBeVisible();
  await hook.getByRole('button', { name: 'New token' }).click();
  await enterCode(page);
  const token = await hook.getByLabel('New push token').inputValue();
  await hook.getByText('curl, or a script').click();
  await expect(hook.locator('pre').nth(1)).toContainText(`-d '{"url": "https://example.org/an-article"}'`);
  await hook.getByText('Home Assistant', { exact: true }).click();
  await expect(hook.locator('pre').first()).toContainText(`payload: '{"url": {{ url | to_json }}}'`);
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await hook.getByRole('button', { name: 'Done, I’ve stored it' }).click();

  // A page, as curl saves it: once; the same address again answers with that document.
  const first = await call(page, iid, token, { url: 'https://news.example/p/cafe' });
  expect(first.status(), await first.text()).toBe(201);
  const again = await call(page, iid, token, { url: 'https://news.example/p/cafe#comments' });
  expect(again.status()).toBe(200);
  expect(await again.json()).toEqual(await first.json());
  expect((await call(page, iid, token, { title: 'An Inbox entry' })).status()).toBe(422); // the Reader's payload, not the Inbox's
  const { documents } = await (await page.request.get('/ui/api/reading/documents')).json() as { documents: { title: string }[] };
  expect(documents.map((d) => d.title)).toEqual(['The café opens | Café News']);
  await page.reload();
  await expect(page.locator('table.log').getByRole('row').nth(1)).toContainText(/push.*ok.*1 added/s);

  // Back to your Inbox: Save asks for the code, Enter in its field saves it.
  await action.getByLabel('Add to your Inbox').focus();
  await page.keyboard.press('Space');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Changing what a hook does, or whom it hands calls to, needs the 6-digit code' })).toBeVisible();
  await enterCode(page);
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await expect(action.getByLabel('Add to your Inbox')).toBeChecked();
  await expect(hook.getByText(/Another app adds to your Inbox by calling this address/)).toBeVisible();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  expect((await call(page, iid, token, { title: 'Read the café piece' })).status()).toBe(201);
});

// a hook that makes a task. Chosen on Add, its steps ask for a title and say a date or a horizon says when; a call
// makes an unassigned goal on your board, the same key changes it, and an @name in it stays text. With the keyboard, on
// a desktop and at 360 px.
const TASK = 'E2E hook: call the plumber @assistant';
for (const phone of [false, true]) test(`a hook that makes a task${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('webhook');
  const action = page.getByRole('group', { name: 'What a call does' });
  await action.getByLabel('Make a task').focus();
  await page.keyboard.press('Space');
  await page.getByLabel('Name', { exact: true }).fill('Agenda');
  await page.getByLabel('Name', { exact: true }).press('Enter');

  await expect(page.getByRole('heading', { name: 'Agenda', exact: true })).toBeVisible();
  const iid = /#\/settings\/sources\/(\d+)$/.exec(page.url())![1];
  await expect(action.getByLabel('Make a task')).toBeChecked();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByRole('button', { name: 'Disable' })).toBeVisible();
  const hook = page.getByRole('region', { name: 'Address and tokens' });
  await expect(hook.getByText(/Another app makes tasks by calling this address/)).toBeVisible();
  await hook.getByRole('button', { name: 'New token' }).click();
  await enterCode(page);
  const token = await hook.getByLabel('New push token').inputValue();
  await expect(hook.getByText(/A date \(YYYY-MM-DD\) or a horizon .* says when/)).toBeVisible();
  await hook.getByText('Home Assistant', { exact: true }).click();
  await expect(hook.locator('pre').first()).toContainText('loam_task:');
  await expect(hook.locator('pre').first()).toContainText(`payload: '{"title": {{ title | to_json }}}'`);
  await hook.getByText('curl, or a script').click();
  await expect(hook.locator('pre').nth(1)).toContainText(`-d '{"title": "Call the plumber"}'`);
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await hook.getByRole('button', { name: 'Done, I’ve stored it' }).click();

  // A task, as curl makes it: on this week; the same key changes its title, and it stays where it was.
  const first = await call(page, iid, token, { title: 'E2E hook: call the plumber', horizon: 'week', key: 'plumber' });
  expect(first.status(), await first.text()).toBe(201);
  const again = await call(page, iid, token, { title: TASK, key: 'plumber' });
  expect(again.status(), await again.text()).toBe(200);
  expect(await again.json()).toEqual(await first.json());
  expect((await call(page, iid, token, { title: 'E2E hook: both', date: '2026-12-08', horizon: 'week' })).status()).toBe(422);
  const goal = await (await page.request.get(`/ui/api/goals/${(await first.json()).goal_id}`)).json();
  expect(goal).toMatchObject({ title: TASK, horizon: 'week', period_start: periodStart('week', todayInLoam()), assignee_id: null });
  await page.reload();
  await expect(page.locator('table.log').getByRole('row').nth(1)).toContainText(/push.*ok.*1 updated/s);

  // On the board's Week, as any goal of yours, the @name as written.
  await openPage(page, 'Plan', 'Horizons', phone);
  if (phone) await page.getByRole('navigation', { name: 'Horizons' }).getByRole('button', { name: 'Week' }).click(); // one at a time
  await expect(page.getByRole('region', { name: 'Week' }).getByText(TASK)).toBeVisible();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
});

// a hook that hands its calls to an agent, asking you first. Chosen on Add with the code, only an agent cleared for
// its level, what that agent can do shown; a call waits in your Inbox as an approval, raw, its hidden characters shown,
// one with the same key and other content marked "Changed since"; Allow once with a (and Enter), Allow for 30 days with
// d and the code; the hook's page then says until when, links the task, and Ask me first again puts the next call back
// in your Inbox. With the keyboard on a desktop; clicked at 360 px, where nothing scrolls sideways.
const INSTRUCTION = 'E2E hook: summarise this for me';
for (const phone of [false, true]) test(`a hook that hands calls to an agent, asking first${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-hook-clipper', scopes: ['assigned', 'write'] } });
  expect(made.status(), await made.text()).toBe(201);
  await page.reload();
  await page.getByLabel('Kind', { exact: true }).selectOption('webhook');
  const action = page.getByRole('group', { name: 'What a call does' });
  await action.getByLabel('Hand to an agent').focus();
  await page.keyboard.press('Space');
  const hand = page.getByRole('group', { name: 'Hand to an agent' });
  await hand.getByLabel('Agent', { exact: true }).selectOption({ label: 'e2e-hook-clipper' });
  await expect(hand.getByText('What e2e-hook-clipper can do')).toBeVisible();
  await expect(hand.getByText(/Recommended: a narrow agent of its own for hooks/)).toBeVisible();
  await hand.getByLabel('Your instruction').fill(INSTRUCTION);
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await page.getByLabel('Name', { exact: true }).fill('E2E clipper');
  await page.getByLabel('Name', { exact: true }).press('Enter');
  await enterCode(page); // choosing Hand to an agent

  await expect(page.getByRole('heading', { name: 'E2E clipper', exact: true })).toBeVisible();
  const iid = /#\/settings\/sources\/(\d+)$/.exec(page.url())![1];
  await expect(hand.getByText('Asks you first: each call waits in your Inbox until you allow it.')).toBeVisible();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByRole('button', { name: 'Disable' })).toBeVisible();
  const hook = page.getByRole('region', { name: 'Address and tokens' });
  await expect(hook.getByText(/Another app hands calls to an agent by calling this address/)).toBeVisible();
  await hook.getByRole('button', { name: 'New token' }).click();
  await enterCode(page);
  const token = await hook.getByLabel('New push token').inputValue();
  await hook.getByRole('button', { name: 'Done, I’ve stored it' }).click();

  // Two calls with one key: the second, with other content, is a new item, and the first stays as it was.
  const first = await call(page, iid, token, { text: 'A café opens‮', key: 'cafe' });
  expect(first.status(), await first.text()).toBe(202);
  expect((await call(page, iid, token, { text: 'A café opens‮', key: 'cafe' })).status()).toBe(200);
  expect((await call(page, iid, token, { text: 'A café closes', key: 'cafe' })).status()).toBe(202);

  await page.goto('/#/inbox');
  const items = page.getByRole('list', { name: 'Inbox' }).locator(':scope > li').filter({ hasText: 'E2E clipper wants e2e-hook-clipper to act' });
  await expect(items).toHaveCount(2);
  const [older, changed] = [items.filter({ hasText: 'A café opens' }), items.filter({ hasText: 'A café closes' })];
  await expect(older.getByLabel('The call')).toContainText('A café opens\\u202e'); // its direction change, visible
  await expect(older).toContainText(INSTRUCTION);
  await expect(older).toContainText('Restricted');
  await expect(older.getByText(/Changed since/)).toHaveCount(0);
  await expect(changed.getByText(/Changed since/)).toBeVisible();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  if (phone) {
    await older.getByRole('button', { name: 'Allow once' }).click();
  } else {
    // a goes to Allow once, never past it: Enter allows.
    await older.getByRole('button', { name: 'Dismiss' }).focus();
    await page.keyboard.press('a');
    await expect(older.getByRole('button', { name: 'Allow once' })).toBeFocused();
    expect((await (await page.request.get('/ui/api/hook-calls')).json()).calls).toHaveLength(2); // nothing handed yet
    await page.keyboard.press('Enter');
  }
  await expect(page.getByText('Allowed once: handed to e2e-hook-clipper')).toBeVisible();
  await expect(items).toHaveCount(1);

  // Allow for 30 days: what it changes, marked wider, then the code.
  if (phone) await changed.getByRole('button', { name: 'Allow for 30 days…' }).click();
  else {
    await changed.getByRole('button', { name: 'Dismiss' }).focus();
    await page.keyboard.press('d');
  }
  const wider = page.getByRole('group', { name: 'Allow for 30 days: what changes' });
  await expect(wider.getByText('Wider')).toBeVisible();
  await expect(wider).toContainText('without asking you, for 30 days');
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await enterCode(page);
  await expect(page.getByText('Allowed for 30 days: handed to e2e-hook-clipper')).toBeVisible();
  await expect(items).toHaveCount(0);

  // Straight on now; the hook's page says until when, links the task, and Ask me first again ends it.
  expect((await call(page, iid, token, { text: 'Straight on' })).status()).toBe(202);
  expect((await (await page.request.get('/ui/api/hook-calls')).json()).calls).toEqual([]);
  await page.goto(`/#/settings/sources/${iid}`);
  await expect(hand.getByText(/^Hands calls straight to e2e-hook-clipper until /)).toBeVisible();
  const handed = page.locator('table.log').getByRole('row').nth(1);
  await expect(handed).toContainText('Handed to e2e-hook-clipper');
  await expect(handed.getByRole('button', { name: 'task' })).toBeVisible();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await hand.getByRole('button', { name: 'Ask me first again' }).click();
  await expect(hand.getByText('Asks you first: each call waits in your Inbox until you allow it.')).toBeVisible();
  expect((await call(page, iid, token, { text: 'Asks again' })).status()).toBe(202);
  expect((await (await page.request.get('/ui/api/hook-calls')).json()).calls).toHaveLength(1);
});
