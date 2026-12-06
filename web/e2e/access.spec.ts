// Settings → Who can see what, its grid (Settings → Access before an earlier change): every agent's grants on every account, one grid. A cell offers only what the account
// allows, shows what saving would mean before you save, and saves a new version of that agent, the same one its Versions
// tab lists; what loam refuses comes back with the reason. Accounts and agents are made through the API, then removed.
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

test('Access: a cell warns before it restricts an agent, saves a version, never undoes a change made elsewhere, and a level above the ceiling is refused', async ({ page }) => {
  await page.goto('/#/settings');
  const headers = await writeHeaders(page);
  const call = async (method: 'post' | 'patch' | 'delete', path: string, data?: unknown) => {
    const r = await page.request[method](`/ui/api${path}`, { headers, data });
    expect(r.ok(), await r.text()).toBe(true);
    return r.status() === 204 ? null : r.json();
  };
  const mail = { config: { imap_host: 'imap.example.org' }, secret_refs: { imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' } };
  const agent = await call('post', '/agents', { name: 'e2e-grid', scopes: ['assigned', 'write'] });
  const paused = await call('post', '/agents', { name: 'e2e-resting', scopes: ['assigned', 'write'] });
  await call('patch', `/agents/${paused.id}`, { state: 'paused' });
  // each names a secret: a fresh 6-digit code each (ADR 0061), the second the authenticator's next
  const mine = await call('post', '/accounts', { code: await freshCode(), connector: 'imap-smtp', name: 'e2e-grid@private', type: 'yours', ...mail });
  const team = await call('post', '/accounts', { code: await freshCode(), connector: 'imap-smtp', name: 'e2e-grid team', type: 'shared', ceiling: 'draft', ...mail });

  await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Who can see what' }).click(); // Access before an earlier change
  await expect(page.getByRole('heading', { name: 'Who can see what', level: 1 })).toBeVisible();
  const grid = page.getByRole('region', { name: 'What agents may do with your mailboxes and chat accounts' }); // the page's last part: loam's own levels have a Save too
  await expect(page.getByRole('columnheader', { name: /^e2e-resting/ })).toContainText('Paused'); // a paused agent stays, marked

  // Only what the account allows is offered; the consequence shows before anything is saved.
  const cell = page.getByRole('button', { name: /^e2e-grid on e2e-grid@private:/ });
  await expect(cell).toHaveAccessibleName('e2e-grid on e2e-grid@private: no access');
  await cell.click();
  const level = page.getByLabel('Grant on e2e-grid@private');
  await expect(level.locator('option')).toHaveText(['No access', 'Read']); // yours: nothing is ever sent from it
  await expect(page.getByRole('status').filter({ hasText: 'reads' })).toHaveCount(0);
  await level.selectOption('read');
  await expect(page.getByRole('status').filter({ hasText: 'e2e-grid reads e2e-grid@private, a restricted account. A run that has read any of it sends only to you, on every channel,' }))
    .toBeVisible();
  await expect(page.getByText('Unsaved · saving stores e2e-grid’s version 2')).toBeVisible();
  await expect(cell).toHaveAccessibleName('e2e-grid on e2e-grid@private: read, unsaved');
  expect((await (await page.request.get(`/ui/api/agents/${agent.id}`)).json()).grants).toEqual([]); // nothing saved yet
  await grid.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Saved e2e-grid as version 2')).toBeVisible();
  await expect(cell).toHaveAccessibleName('e2e-grid on e2e-grid@private: read');
  await expect(page.getByRole('columnheader', { name: /^e2e-grid/ }).first()).toContainText('Reads restricted data'); // what it reads, not a level of its own
  await expect(page.getByRole('columnheader', { name: /^e2e-grid/ }).first().locator('.pill.warn'))
    .toHaveAttribute('title', /^e2e-grid reads e2e-grid@private, a restricted account(?: and your profile)?\. A run that has read any of it/); // what the mark counts

  // An agent changed elsewhere since the page loaded isn't overwritten: its grants would undo that change.
  await page.getByRole('button', { name: /^e2e-grid on e2e-grid team:/ }).click();
  await page.getByLabel('Grant on e2e-grid team').selectOption('draft');
  await call('patch', `/agents/${agent.id}`, { description: 'Changed in another tab' });
  await grid.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('e2e-grid changed since this page loaded (now version 3): check this grant and save again');
  await expect(page.getByText('Unsaved · saving stores e2e-grid’s version 4')).toBeVisible(); // the draft stays

  // loam stays the authority: a ceiling lowered after the page loaded refuses the save, with the reason, and nothing changes.
  await call('patch', `/accounts/${team.id}`, { ceiling: 'read' });
  await grid.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('Draft on e2e-grid team is more than it allows: its ceiling is read');
  await grid.getByRole('button', { name: 'Discard' }).click();
  expect((await (await page.request.get(`/ui/api/agents/${agent.id}`)).json()).version).toBe(3);

  // The same grants, the same versions: the agent's own page lists the new one.
  await page.getByRole('columnheader', { name: /^e2e-grid/ }).first().getByRole('link', { name: 'e2e-grid' }).click();
  await expect(page.getByLabel('Grant on e2e-grid@private')).toHaveValue('read');
  await page.getByRole('tab', { name: 'Versions' }).click();
  const v2 = page.getByRole('region', { name: 'Versions' }).getByRole('row', { name: /^v2/ });
  await v2.getByRole('button', { name: 'Changes' }).click();
  await expect(page.getByText('none → e2e-grid@private: read')).toBeVisible();

  for (const path of [`/agents/${agent.id}`, `/agents/${paused.id}`, `/accounts/${mine.id}`, `/accounts/${team.id}`]) await call('delete', path);
});
