import { expect, test } from './fixtures';
import { createGoal, todayInLoam } from './helpers';

test('filter on/off: #work narrows every column, and the board says so everywhere', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Quarterly report #work', horizon: 'day', date: today });
  await createGoal(page, { title: 'Call grandma #personal', horizon: 'day', date: today });
  await createGoal(page, { title: 'Plan the garden', horizon: 'week', date: today });
  await createGoal(page, { title: 'Untagged quarter idea', horizon: 'quarter', date: today });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const week = page.getByRole('region', { name: 'Week' });
  const quarter = page.getByRole('region', { name: 'Quarter' });
  await expect(day.getByText('Call grandma')).toBeVisible();

  await page.keyboard.press('1'); // the first pinned tag: #work
  await expect(day.getByText('Quarterly report')).toBeVisible();
  await expect(day.getByText('Call grandma')).toHaveCount(0);
  await expect(week.getByText('Plan the garden')).toHaveCount(0);
  // Impossible to miss: the filled button with its label, every column marked, the counts, the tab title.
  await expect(page.getByRole('button', { name: /^Filter: #work, \d+ hidden$/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /#work · \d+ hidden/ })).toBeVisible();
  const columns = page.locator('section.col');
  await expect(columns).toHaveCount(await page.locator('section.col.filtered').count());
  expect(await columns.count()).toBeGreaterThanOrEqual(5);
  await expect(day.getByText(/· \d+ hidden/)).toBeVisible();
  await expect(page).toHaveTitle('[#work] loam');
  // An empty-but-filtered column explains itself and offers Clear.
  await expect(quarter.getByText(/No #work goals here · \d+ hidden by filter/)).toBeVisible();

  // Untagged (after the pinned tags) is the safety net: goals with no pinned tag.
  await page.keyboard.press('1');
  await page.keyboard.press('3');
  await expect(week.getByText('Plan the garden')).toBeVisible();
  await expect(day.getByText('Quarterly report')).toHaveCount(0);

  await page.keyboard.press('0');
  await expect(day.getByText('Quarterly report')).toBeVisible();
  await expect(day.getByText('Call grandma')).toBeVisible();
  await expect(page.locator('section.col.filtered')).toHaveCount(0);
  await expect(page).toHaveTitle('loam');

  // The filter box: words and #tags, combined with AND; remembered across a reload.
  await page.keyboard.press('/');
  await page.getByLabel('Filter box').fill('grandma');
  await page.keyboard.press('Enter');
  await expect(day.getByText('Call grandma')).toBeVisible();
  await expect(day.getByText('Quarterly report')).toHaveCount(0);
  await page.reload();
  await expect(day.getByText('Call grandma')).toBeVisible();
  await expect(day.getByText('Quarterly report')).toHaveCount(0);
  await quarter.getByRole('button', { name: 'Clear' }).click();
  await expect(day.getByText('Quarterly report')).toBeVisible();
});
