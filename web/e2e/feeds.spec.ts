// P7: shared calendars. Make one in Settings, fetch its link as a stranger would, change what it shares,
// rotate it, download the file, stop sharing.
import { request as http } from '@playwright/test';
import { expect, test } from './fixtures';
import { createGoal, removeGoals, todayInLoam } from './helpers';

test.afterEach(({ page }) => removeGoals(page, (t) => t === 'Client workshop #work' || t === 'Dentist #personal'));

test('a shared calendar: create, subscribe as a stranger, busy only, rotate, download, delete', async ({ page, baseURL }) => {
  const today = todayInLoam();
  await page.goto('/#/settings/shared');
  await createGoal(page, { title: 'Client workshop #work', horizon: 'day', date: today, start_time: '13:00', end_time: '15:00', notes_md: 'Bring the prototype' });
  await createGoal(page, { title: 'Dentist #personal', horizon: 'day', date: today, start_time: '08:00' });
  const section = page.getByRole('region', { name: 'Shared calendars' });

  await section.getByRole('link', { name: 'New shared calendar' }).click();
  const form = page.getByRole('form', { name: 'New shared calendar' });
  await form.getByRole('textbox', { name: /Name/ }).fill('Work week');
  await expect(form.getByRole('button', { name: 'Create link' })).toBeDisabled(); // no tag yet
  await form.getByRole('button', { name: '#work' }).click();
  await form.getByRole('button', { name: 'Create link' }).click();

  // Its page: the link, how to subscribe, and what it shares.
  await expect(page.getByRole('heading', { name: 'Work week', level: 1 })).toBeVisible();
  await expect(page.getByText('Send this link to whoever should see the calendar.')).toBeVisible();
  await expect(page.getByText('#work · Day · titles')).toBeVisible();
  const link = await page.getByRole('textbox', { name: 'Link for Work week' }).inputValue();
  expect(link).toMatch(/\/feeds\/tcal_[A-Za-z0-9]{32}\.ics$/);

  // A stranger: no cookie, just the link.
  const stranger = await http.newContext({ baseURL });
  const first = await stranger.get(link);
  expect(first.status()).toBe(200);
  expect(first.headers()['content-type']).toBe('text/calendar; charset=utf-8');
  const ics = await first.text();
  expect(ics).toContain('SUMMARY:Client workshop');
  expect(ics).not.toContain('Dentist');
  expect(ics).not.toContain('prototype'); // titles only

  // Busy only: the same link, nothing but "Busy".
  const shares = page.getByRole('form', { name: 'What it shares' });
  await shares.getByRole('radio', { name: 'Busy only' }).check();
  await shares.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('#work · Day · busy only')).toBeVisible();
  const busy = await (await stranger.get(link)).text();
  expect(busy).toContain('SUMMARY:Busy');
  expect(busy).not.toContain('Client');
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Shared calendars' }).click();
  await expect(section.getByRole('link', { name: /Work week/ })).toContainText('#work · Day · busy only');
  await expect(section.getByRole('link', { name: /Work week/ })).toContainText(/Fetched/);
  await section.getByRole('link', { name: /Work week/ }).click();

  // Download is the same file, as an attachment.
  const download = page.waitForEvent('download');
  await page.getByRole('link', { name: 'Download .ics' }).click();
  expect((await download).suggestedFilename()).toBe('loam-work-week.ics');

  // Rotate: the old link stops working.
  await page.getByRole('button', { name: 'Rotate' }).click();
  await page.getByRole('button', { name: 'Rotate' }).click(); // confirm
  await expect(page.getByRole('textbox', { name: 'Link for Work week' })).not.toHaveValue(link);
  expect((await stranger.get(link)).status()).toBe(404);
  const rotated = await page.getByRole('textbox', { name: 'Link for Work week' }).inputValue();
  expect((await stranger.get(rotated)).status()).toBe(200);

  // Delete: stops sharing, and says what it can't undo.
  await page.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByText('Subscribers keep the last copy their app fetched.')).toBeVisible();
  await page.getByRole('button', { name: 'Delete' }).click();
  await expect(section.getByText('Nothing shared yet.')).toBeVisible();
  expect((await stranger.get(rotated)).status()).toBe(404);
  await stranger.dispose();
});
