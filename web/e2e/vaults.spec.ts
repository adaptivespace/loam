import { enterCode, expect, test } from './fixtures';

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
