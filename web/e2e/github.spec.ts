// A GitHub account in Settings → Sources, against the pytest suite's fake GitHub (tests/fake_github_api.py).
// Added with its account, tag and token's name (a fresh code: it names a secret); Test says whose the token is; Discover
// lists its repositories, each off; one switched on and enabled is checked on GitHub, and for a private one you say who
// can read it, kept: Private (no one else reads it) or Restricted (others may), either way with a fresh code (ADR 0066, ADR 0063 part 4). Part 3: an agent's Access tab grants it some of the account's repositories, says before you save
// that a private one restricts it, and saves the grant as its next version, by keyboard too. No What loam reads; a
// write an agent asks for waits in your Inbox in words, Allow always says what it changes and takes the code, and
// the account's page lists it, removed with no code. At 360 px nothing scrolls sideways.
import { enterCode, expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json() as { integrations: { id: number; kind: string }[] };
  for (const i of integrations.filter((x) => x.kind === 'github')) {
    expect.soft((await page.request.delete(`/ui/api/integrations/${i.id}`, { headers })).ok(), 'cleanup: the GitHub account').toBe(true);
  }
});

for (const phone of [false, true]) test(`add a GitHub account, check its token, and say who can read a repository${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('github');
  await expect(page.getByText(/A GitHub account, read by loam with a fine-grained token/)).toBeVisible();
  await expect(page.getByLabel('Sync interval in minutes')).toHaveValue('5');
  await expect(page.getByRole('radio', { name: /Read and write/ })).toHaveCount(0); // not offered where it isn't possible
  await page.getByLabel('Name', { exact: true }).fill('Personal on GitHub');
  await page.getByLabel('GitHub account', { exact: true }).fill('octo-owner');
  await page.getByLabel('Tag', { exact: true }).fill('#personal');
  await page.getByLabel('Secret reference for token').fill('E2E_GITHUB_TOKEN');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  await expect(page.getByRole('heading', { name: 'Personal on GitHub' })).toBeVisible();
  await expect(page.getByLabel('GitHub account', { exact: true })).toHaveValue('octo-owner');
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: "The token is octo-owner's; it sees 5 repositories" })).toBeVisible();
  await page.getByRole('button', { name: 'Discover', exact: true }).click();
  const notes = page.getByRole('row', { name: /octo-owner\/notes/ });
  await expect(notes.getByText('Not checked yet')).toBeVisible();
  await expect(notes.getByLabel('Show octo-owner/notes')).not.toBeChecked(); // each off until you switch it on
  await notes.getByLabel('Show octo-owner/notes').check();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByText(/last synced/)).toBeVisible({ timeout: 15_000 });

  await expect(page.getByRole('row', { name: 'Show Source Permission Level Synced' })).toBeVisible(); // the repository's level, by its name
  const who = page.getByRole('combobox', { name: 'Level of octo-owner/notes' });
  await expect(who).toHaveValue('restricted'); // private on GitHub: Restricted, until you say Private
  await expect(who.locator('option')).toHaveText(['Restricted', 'Private']);
  await who.selectOption('private');
  await enterCode(page); // a level changes only with a fresh code (ADR 0066)
  await expect(page.getByRole('group', { name: 'Level of octo-owner/notes' })).toHaveCount(0);
  await page.reload();
  await expect(who).toHaveValue('private');
  await who.selectOption('restricted');
  await enterCode(page); // back down takes one too
  await expect(page.getByRole('group', { name: 'Level of octo-owner/notes' })).toHaveCount(0);
  await page.reload();
  await expect(who).toHaveValue('restricted');
  await expect(page.getByRole('row', { name: /octo-owner\/site/ }).getByText('Not checked yet')).toBeVisible(); // off: never asked
  await expect(page.getByRole('group', { name: 'What loam reads' })).toHaveCount(0); // the token decides
  await expect(page.getByRole('region', { name: 'Allowed always' })).toContainText('Nothing: every write an agent asks for here waits for you in your Inbox.');
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
});

for (const phone of [false, true]) test(`grant an agent some of a GitHub account's repositories${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings');
  const headers = await writeHeaders(page);
  const call = async (method: 'post' | 'patch' | 'delete', path: string, data?: unknown) => {
    const r = await page.request[method](`/ui/api${path}`, { headers, data });
    expect(r.ok(), await r.text()).toBe(true);
    return r.status() === 204 ? null : r.json();
  };
  const account = await call('post', '/integrations', { kind: 'github', name: 'Personal on GitHub', default_tags: ['personal'], config: { login: 'octo-owner' },
    secret_refs: { token: 'E2E_GITHUB_TOKEN' }, code: await freshCode() });
  await call('post', `/integrations/${account.id}/discover`);
  const { sources } = await (await page.request.get(`/ui/api/integrations/${account.id}`)).json() as { sources: { id: number; name: string }[] };
  const id = (name: string) => sources.find((s) => s.name === name)!.id;
  for (const name of ['octo-owner/notes', 'octo-owner/site']) await call('patch', `/integrations/${account.id}/sources/${id(name)}`, { visible: true });
  const agent = await call('post', '/agents', { name: 'e2e-reviewer', scopes: ['assigned', 'write'] });

  await page.goto(`/#/settings/agents/${agent.id}/access`);
  const access = page.getByLabel('Access to Personal on GitHub');
  await expect(access).toHaveValue('');
  await access.selectOption('some');
  const notes = page.getByRole('checkbox', { name: /octo-owner\/notes/ });
  await expect(notes).toBeChecked(); // some: every one switched on, to untick from
  await expect(page.getByRole('checkbox', { name: /octo-owner\/site/ })).toBeChecked();
  await expect(page.getByRole('checkbox', { name: /example-org\/infra/ })).toHaveCount(0); // switched off: not offered
  await expect(page.getByRole('status').filter({ hasText: 'octo-owner/notes, a restricted repository' }).first()).toBeVisible(); // before saving
  await expect(page.getByText('Reads GitHub: Personal on GitHub (octo-owner/notes, octo-owner/site)')).toBeVisible();
  await notes.focus();
  await page.keyboard.press('Space'); // by keyboard
  await expect(notes).not.toBeChecked();
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toContainText('saving stores version 2');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toHaveCount(0);
  const saved = await (await page.request.get(`/ui/api/agents/${agent.id}`)).json();
  expect(saved.github_grants).toEqual([{ account_id: account.id, level: 'read', repos: [id('octo-owner/site')] }]); // no `direct`
  await page.reload();
  await expect(page.getByLabel('Access to Personal on GitHub')).toHaveValue('some');
  await expect(page.getByRole('checkbox', { name: /octo-owner\/notes/ })).not.toBeChecked();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await call('delete', `/agents/${agent.id}`);
});

for (const phone of [false, true]) test(`a write waits in your Inbox in words, Allow always says what it changes and takes the code, and Settings removes it${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings');
  const headers = await writeHeaders(page);
  const call = async (method: 'post' | 'patch' | 'delete', path: string, data?: unknown) => {
    const r = await page.request[method](`/ui/api${path}`, { headers, data });
    expect(r.ok(), await r.text()).toBe(true);
    return r.status() === 204 ? null : r.json();
  };
  const account = await call('post', '/integrations', { kind: 'github', name: 'Personal on GitHub', default_tags: ['personal'], config: { login: 'octo-owner' },
    secret_refs: { token: 'E2E_GITHUB_TOKEN' }, code: await freshCode() });
  await call('post', `/integrations/${account.id}/discover`);
  const { sources } = await (await page.request.get(`/ui/api/integrations/${account.id}`)).json() as { sources: { id: number; name: string }[] };
  const site = sources.find((s) => s.name === 'octo-owner/site')!.id;
  await call('patch', `/integrations/${account.id}/sources/${site}`, { visible: true });
  await call('patch', `/integrations/${account.id}`, { enabled: true });
  const agent = await call('post', '/agents', { name: 'e2e-writer', scopes: ['write'], github_grants: [{ account_id: account.id, level: 'act', repos: [site] }] });
  const { token } = await call('post', `/agents/${agent.id}/tokens`);
  const ask = (method: string, path: string, body: object) => page.request.post(`/api/v1/github/repos/${site}/api`, {
    headers: { Authorization: `Bearer ${token}` }, data: { method, path, body } });
  const commit = (message: string, more: object = {}) =>
    ask('PUT', 'contents/docs/e2e.md', { message, content: 'SGVsbG8gZnJvbSBlMmUK', ...more }); // "Hello from e2e\n"
  expect((await commit('Add a page')).status()).toBe(202); // held

  await page.goto('/#/inbox');
  const inbox = page.getByRole('list', { name: 'Inbox' }).locator(':scope > li');
  const held = inbox.filter({ hasText: 'e2e-writer' });
  await expect(held.locator('.kind')).toHaveText('Approve');
  await expect(held).toContainText('e2e-writer wants to commit a file in octo-owner/site, as you'); // in words, first
  await expect(held.getByText('Hello from e2e')).toBeVisible(); // the file's text, decoded
  await expect(held).toContainText('It posts under your name on octo-owner/site, and nothing on GitHub says an agent wrote it.');
  // The request, in a fold open from the start: a general write's JSON is what goes out, a commit's message too.
  await expect(held.locator('details', { hasText: 'What loam sends to GitHub' })).toHaveAttribute('open', '');
  await expect(held.getByText('"message": "Add a page"')).toBeVisible();
  await expect(held.getByText('Kind: Commit a file')).toBeVisible();
  await expect(held.getByText('PUT /contents/{path}')).toBeVisible();
  await expect(held.getByText('PUT /contents/docs/e2e.md')).toBeVisible();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360); // the open fold too
  await expect(held.getByRole('button', { name: 'Allow once' })).toBeVisible();
  await expect(held.getByRole('button', { name: 'Refuse' })).toBeVisible();
  await held.getByRole('button', { name: 'Allow always…' }).click();
  // What it changes, marked wider, before the code: and what it covers beyond its words.
  const always = held.getByRole('group', { name: 'Allow always: what changes' });
  await expect(always.getByText('Wider')).toBeVisible();
  await expect(always.getByText(/From now on, e2e-writer may commit a file on octo-owner\/site without asking you, this one included: any file on any branch, workflow files included/)).toBeVisible();
  await expect(always).toContainText('Personal on GitHub’s page under Settings → Sources lists it');
  await enterCode(page); // it widens what runs may do without you
  await expect(page.getByText('Allowed always: commit a file on octo-owner/site by e2e-writer')).toBeVisible();
  await expect(held).toHaveCount(0);
  expect((await commit('Another change')).status()).toBe(200); // the same kind, repository and agent: through at once
  expect((await commit('A noisy change', { body: 'cc @octo-friend' })).status()).toBe(202); // its text holds, allowance or not
  await page.reload();
  const noisy = inbox.filter({ hasText: 'e2e-writer' });
  await expect(noisy.getByText('Allowed always, but held because of what its text holds')).toBeVisible();
  await expect(noisy.getByText(/is allowed always to commit a file on octo-owner\/site, but this one is held because its text holds an @mention/)).toBeVisible();
  await noisy.getByRole('button', { name: 'Refuse' }).click();
  await expect(noisy).toHaveCount(0);

  // A merge, as an approval: allowing it once takes the code too (the owner, 2026-11-27, kept by an earlier issue).
  expect((await ask('PUT', 'pulls/7/merge', { merge_method: 'squash' })).status()).toBe(202);
  await page.reload();
  const merge = inbox.filter({ hasText: 'wants to merge a pull request' });
  await expect(merge.getByText('Merging a pull request as you needs the 6-digit code your authenticator app shows now. Allow once asks for it too')).toBeVisible();
  await merge.getByRole('button', { name: 'Allow once' }).click();
  await enterCode(page); // asked before it posts
  await expect(page.getByText('Posted on octo-owner/site')).toBeVisible();
  await expect(merge).toHaveCount(0);

  // Settings → Approval rules lists every Allow always, as the account's page does its own.
  await page.goto('/#/settings/approvals');
  await expect(page.getByRole('region', { name: 'Allowed always' })).toContainText('e2e-writer may commit a file on octo-owner/site');
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.goto(`/#/settings/sources/${account.id}`);
  const allowed = page.getByRole('region', { name: 'Allowed always' });
  await expect(allowed).toContainText('e2e-writer may commit a file without asking you');
  await allowed.getByRole('button', { name: 'Remove: e2e-writer may commit a file on octo-owner/site' }).click(); // no code
  await expect(allowed).toContainText('Nothing: every write an agent asks for here waits for you in your Inbox.');
  expect((await commit('A third change')).status()).toBe(202); // held again
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  for (const d of (await (await page.request.get('/ui/api/outbox')).json()).drafts) await call('post', `/outbox/${d.id}/discard`);
  await call('delete', `/agents/${agent.id}`);
});
