import { expect, test } from './fixtures';
import { createGoal, todayInLoam } from './helpers';

test('Ctrl/Cmd+K jumps to a goal in any period and highlights it', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'Renew the passport', horizon: 'month', date: '2027-03-15' });
  const parent = await createGoal(page, { title: 'Garden project', horizon: 'week', date: '2027-05-04' });
  await createGoal(page, { title: 'Order the seeds', parent_id: parent.id });
  await page.reload();
  const month = page.getByRole('region', { name: 'Month' });
  // The app is up (the board is there) before the shortcut: a key pressed while it's still starting goes nowhere,
  // and the check below passes as well on a page that hasn't rendered yet.
  await expect(month).toBeVisible();
  await expect(month.getByText('Renew the passport')).toHaveCount(0);

  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('passport');
  await expect(page.getByRole('option', { name: /Renew the passport/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(month.getByRole('button', { name: /Month: Mar 2027/ })).toBeVisible();
  await expect(month.getByRole('option', { name: /Renew the passport/ })).toHaveAttribute('aria-selected', 'true');

  // A checklist item: its dated ancestor's column goes there, and the tree opens to it.
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('seeds');
  await page.getByRole('option', { name: /Order the seeds/ }).waitFor();
  await page.keyboard.press('Enter');
  const week = page.getByRole('region', { name: 'Week' });
  await expect(week.getByRole('option', { name: /Order the seeds/ })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('t');
  await expect(week.getByText('Order the seeds')).toHaveCount(0);
  void todayInLoam;
});
