import { execFileSync } from 'node:child_process';
import { readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { enterCode, expect, test } from './fixtures';
import { writeHeaders } from './helpers';

// a vault added in Settings → Sources: its repository, tag, hidden, append-only and index paths and token reference;
// Test clones it aside and reports structure only, Discover finds its one source, Enable syncs it, and the page shows
// the branch, the commit, the notes and its paths. The repository is server.py's fake GitHub (tests/fake_vault.py).
for (const phone of [false, true]) test(`add a vault, test, discover and sync it${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('vault');
  await expect(page.getByRole('radio', { name: 'Read and write' })).toBeChecked();
  await page.getByLabel('Repository').fill('https://github.test/owner/personal.git');
  await page.getByLabel('Hidden paths').fill('🏃🏽‍♀️ Personal/\nIn Progress/');
  await page.getByLabel('Append-only paths').fill('📘 Knowledge/log.md');
  await page.getByLabel('Index paths').fill('📘 Knowledge/index.md\n📘 Knowledge/Concepts/index.md');
  await expect(page.getByLabel('Index row')).toHaveValue('- {link}: {summary}'); // a generated index's, none named here
  await page.getByLabel('Index section').fill('{type|Other}');
  await page.getByLabel('Name in Obsidian').fill('My Personal'); // what links from another vault give
  await expect(page.getByRole('radio', { name: /^Restricted/ })).toBeChecked(); // a new source starts restricted (ADR 0066)
  const name = phone ? 'Personal (phone)' : 'Personal';
  await page.getByLabel('Name', { exact: true }).fill(name);
  await page.getByLabel('Tag', { exact: true }).fill('#personal');
  await page.getByLabel('Secret reference for token').fill('TEST_VAULT_TOKEN');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  await expect(page.getByRole('heading', { name })).toBeVisible();
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '✓ reachable, branch main, 5 notes' })).toBeVisible();
  await page.getByRole('button', { name: 'Discover', exact: true }).click();
  await expect(page.getByRole('row', { name: /owner\/personal \(main\)/ })).toBeVisible();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByText(/5 notes/).first()).toBeVisible({ timeout: 15_000 });
  const vault = page.locator('dl.vault');
  await expect(vault).toContainText(/main · [0-9a-f]{7} · 5 notes/);
  await expect(vault).toContainText('🏃🏽‍♀️ Personal/ · In Progress/');
  await expect(vault).toContainText('📘 Knowledge/log.md');
  await expect(vault).toContainText('📘 Knowledge/index.md · 📘 Knowledge/Concepts/index.md');
  await page.reload();
  await expect(page.getByLabel('Index paths')).toHaveValue('📘 Knowledge/index.md\n📘 Knowledge/Concepts/index.md');
  await expect(page.getByLabel('Index section')).toHaveValue('{type|Other}'); // kept by a save, as every vault setting
  await expect(vault).toContainText('none: every index is kept by hand');
  await expect(vault).toContainText('My Personal');
  await expect(page.getByText('github_pat_')).toHaveCount(0); // the token never reaches the page
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.getByRole('button', { name: 'Delete source' }).click();
  await expect(page.getByText(/loam's clone of it\? Nothing is deleted on GitHub/)).toBeVisible();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Sources' })).toBeVisible();
});

// Notes kept in loam (ADR 0072): added by name alone, with no address, token or code, and ready at once; its settings
// save without turning it into a repository's; deleting it says how many notes go and takes its name.
for (const phone of [false, true]) test(`add notes kept in loam, write one, and delete them by name${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption({ label: 'Notes kept in loam' });
  for (const asked of ['Repository', 'Branch', 'Tag', 'Secret reference for token']) await expect(page.getByLabel(asked, { exact: true })).toHaveCount(0);
  await expect(page.getByLabel('Name', { exact: true })).toHaveValue('Notes');
  await page.getByRole('button', { name: 'Create' }).click();

  await expect(page.getByRole('heading', { name: 'Notes', exact: true })).toBeVisible();
  await expect(page.getByText(/last synced/)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('row', { name: /kept in loam/ })).toBeVisible();
  const id = Number(page.url().split('/').pop());
  const made = await page.request.put(`/ui/api/vaults/${id}/notes/First.md`, { data: { body: 'Only here.\n' }, headers: await writeHeaders(page) });
  expect(made.status()).toBe(201);
  await page.getByLabel('Hidden paths').fill('Diary/');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '✓ kept in loam, 1 note' })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Hidden paths')).toHaveValue('Diary/');
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.getByRole('button', { name: 'Delete source' }).click();
  await expect(page.getByText(/its 1 note, those in its hidden folders, with their images and history\? loam has the only copy/)).toBeVisible();
  const remove = page.getByRole('button', { name: 'Delete', exact: true });
  await expect(remove).toBeDisabled();
  await page.getByLabel('Type the name to delete it').fill('Notes');
  await remove.click();
  await expect(page.getByRole('heading', { name: 'Sources' })).toBeVisible();
});

// Notes kept in loam whose folder isn't as loam saved it, a note's copy in git damaged and its file changed (ADR 0072):
// loam stops and says why, and the page offers to keep the notes as they are now, which keeps every file and syncs again.
for (const phone of [false, true]) test(`keep notes kept in loam as they are now${phone ? ' at 360 px' : ''}`, async ({ page, loam }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption({ label: 'Notes kept in loam' });
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByText(/last synced/)).toBeVisible({ timeout: 15_000 });
  const id = Number(page.url().split('/').pop());
  const keep = page.getByRole('button', { name: 'Keep the notes as they are now' });
  await expect(keep).toHaveCount(0);
  expect((await page.request.put(`/ui/api/vaults/${id}/notes/First.md`, { data: { body: 'Saved.\n' }, headers: await writeHeaders(page) })).status()).toBe(201);

  const folder = join(loam.dir, 'vaults', String(id));
  const sha = execFileSync('git', ['rev-parse', 'HEAD:First.md'], { cwd: folder, encoding: 'utf8' }).trim();
  unlinkSync(join(folder, '.git', 'objects', sha.slice(0, 2), sha.slice(2)));
  writeFileSync(join(folder, 'First.md'), 'Changed here.\n');
  await page.getByRole('button', { name: 'Sync now' }).click();
  await expect(async () => {
    await page.reload();
    await expect(keep).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 15_000 });
  await expect(page.getByRole('alert').filter({ hasText: 'First.md' })).toBeVisible();
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await keep.click();
  await expect(keep).toHaveCount(0);
  await expect(async () => {
    await page.reload();
    await expect(page.getByRole('alert')).toHaveCount(0, { timeout: 1_000 });
    await expect(page.getByText(/last synced/)).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 15_000 });
  expect(readFileSync(join(folder, 'First.md'), 'utf8')).toBe('Changed here.\n');
  expect((await (await page.request.get(`/ui/api/vaults/${id}/notes/First.md`)).json()).body).toBe('Changed here.\n');

  await page.getByRole('button', { name: 'Delete source' }).click();
  await page.getByLabel('Type the name to delete it').fill('Notes');
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Sources' })).toBeVisible();
});
