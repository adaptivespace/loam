import { expect, test } from './fixtures';
import { columnTitle, periodLabel } from '../src/lib/format';
import { addDays, periodStart, shift } from '../src/lib/periods';
import { todayInLoam } from './helpers';

const region = (page: import('@playwright/test').Page, name: string) => page.getByRole('region', { name, exact: true });
const title = (page: import('@playwright/test').Page, name: string) => region(page, name).getByRole('button', { name: new RegExp(`^${name}: .* Pick a period$`) });

test('paging one column moves the others to the first day of the new period, and back to now with t', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const week = region(page, 'Week');
  await week.waitFor();

  // Week forward: Day shows that Monday, Month and Quarter the ones holding it.
  const nextMonday = shift('week', periodStart('week', today)!, 1);
  await week.hover();
  await week.getByRole('toolbar', { name: 'Week navigation' }).getByRole('button', { name: 'Next period' }).click();
  await expect(title(page, 'Day')).toHaveAttribute('aria-label', `Day: ${periodLabel('day', nextMonday)}. Pick a period`);
  await expect(title(page, 'Month')).toHaveText(columnTitle('month', periodStart('month', nextMonday), today).title);
  await expect(title(page, 'Quarter')).toHaveText(columnTitle('quarter', periodStart('quarter', nextMonday), today).title);
  await expect(title(page, 'Year')).toHaveText(nextMonday.slice(0, 4));

  // Day back one: the Sunday before, which is the week before.
  const sunday = addDays(nextMonday, -1);
  const day = region(page, 'Day');
  await day.hover();
  await day.getByRole('toolbar', { name: 'Day navigation' }).getByRole('button', { name: 'Previous period' }).click();
  await expect(title(page, 'Day')).toHaveAttribute('aria-label', `Day: ${periodLabel('day', sunday)}. Pick a period`);
  await expect(title(page, 'Week')).toHaveText(columnTitle('week', periodStart('week', sunday), today).title);
  await expect(title(page, 'Month')).toHaveText(columnTitle('month', periodStart('month', sunday), today).title);

  // Month forward with the keyboard: the 1st of the next month everywhere.
  await region(page, 'Month').hover();
  await page.keyboard.press('.');
  const first = shift('month', periodStart('month', sunday)!, 1);
  await expect(title(page, 'Day')).toHaveAttribute('aria-label', `Day: ${periodLabel('day', first)}. Pick a period`);
  await expect(title(page, 'Week')).toHaveText(columnTitle('week', periodStart('week', first), today).title);

  await page.keyboard.press('t');
  await expect(title(page, 'Day')).toHaveText('Today');
  await expect(title(page, 'Week')).toHaveText(columnTitle('week', periodStart('week', today), today).title);
});
