import { expect, test } from './fixtures';

// the Granola source's page. Its tag rules (one a line) and default tags save and come back as saved; a bad line
// is refused with the server's message, which names it; it shows the evening it syncs, not an interval; deleting it
// says its meetings go too. No sign-in: the rules are the source's own settings.
for (const phone of [false, true]) test(`Granola's tag rules save and a bad line is named${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('granola');
  await expect(page.getByText('synced every evening at 19:30')).toBeVisible();
  await expect(page.getByLabel('Sync interval in minutes')).toHaveCount(0);
  await page.getByLabel('Name', { exact: true }).fill('Granola');
  await page.getByRole('button', { name: 'Create' }).click();

  await expect(page.getByRole('heading', { name: 'Granola' })).toBeVisible();
  await expect(page.getByText('Syncs every evening at 19:30')).toBeVisible();
  await page.getByLabel('Tag rules').fill('domain example.com: #work\n\ntitle mentoring: #personal #mentoring');
  await page.getByLabel('Default tags').fill('#meetings');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status').getByText('Saved')).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Tag rules')).toHaveValue('domain example.com: #work\ntitle mentoring: #personal #mentoring');
  await expect(page.getByLabel('Default tags')).toHaveValue('#meetings');

  await page.getByLabel('Tag rules').fill('domain example.com: #work\nfolder Clients: #work');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText(/tag rule line 2 \(folder Clients: #work\): folder rules need a paid Granola plan/)).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Tag rules')).toHaveValue('domain example.com: #work\ntitle mentoring: #personal #mentoring'); // nothing saved
  if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

  await page.getByRole('button', { name: 'Delete source' }).click();
  await expect(page.getByText(/every meeting loam kept of it/)).toBeVisible();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Sources' })).toBeVisible();
});
