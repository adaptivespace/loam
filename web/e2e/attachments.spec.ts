import { readFileSync } from 'node:fs';
import { expect, test } from './fixtures';
import { createGoal, todayInLoam } from './helpers';

const PDF = Buffer.from('%PDF-1.4\n% a small test document\n');

test('files attach from the drawer, download as files, and delete after a confirmation', async ({ page }) => {
  await page.goto('/');
  const goal = await createGoal(page, { title: 'Read the offsite PDF', horizon: 'day', date: todayInLoam() });
  await page.reload();
  await page.getByRole('region', { name: 'Day' }).getByText('Read the offsite PDF').click();
  const files = page.getByRole('dialog', { name: 'Goal details' }).getByRole('region', { name: 'Attachments' });

  await files.getByLabel('Files to attach').setInputFiles([
    { name: 'report.pdf', mimeType: 'application/pdf', buffer: PDF },
    { name: 'page.html', mimeType: 'text/html', buffer: Buffer.from('<script>window.__pwned = 1</script>') },
  ]);
  await expect(files.getByRole('link', { name: 'report.pdf' })).toBeVisible();
  await expect(files.getByRole('link', { name: 'page.html' })).toBeVisible();
  await expect(files.getByText(`${PDF.length} B`)).toBeVisible();

  const [download] = await Promise.all([page.waitForEvent('download'), files.getByRole('link', { name: 'report.pdf' }).click()]);
  expect(download.suggestedFilename()).toBe('report.pdf');
  expect(readFileSync((await download.path())!)).toEqual(PDF);

  // An uploaded HTML file is never shown, only saved: it can't run script in loam.
  const listed = (await (await page.request.get(`/ui/api/goals/${goal.id}/attachments`)).json()).attachments;
  const html = listed.find((a: { name: string }) => a.name === 'page.html');
  const res = await page.request.get(`/ui/api/attachments/${html.id}`);
  expect(res.headers()['content-disposition']).toBe('attachment; filename="page.html"');
  expect(res.headers()['content-type']).toBe('application/octet-stream');
  expect(res.headers()['x-content-type-options']).toBe('nosniff');
  const [saved] = await Promise.all([page.waitForEvent('download'), files.getByRole('link', { name: 'page.html' }).click()]);
  expect(saved.suggestedFilename()).toBe('page.html');
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();

  await files.getByRole('button', { name: 'Delete page.html' }).click();
  await files.getByRole('button', { name: 'Cancel' }).click();
  await expect(files.getByRole('link', { name: 'page.html' })).toBeVisible();
  await files.getByRole('button', { name: 'Delete page.html' }).click();
  await files.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(files.getByRole('link', { name: 'page.html' })).toHaveCount(0);
  await expect.poll(async () => (await (await page.request.get(`/ui/api/goals/${goal.id}`)).json()).attachment_count).toBe(1);
});
