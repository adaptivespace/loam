import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { periodLabel } from '../src/lib/format';
import { periodStart, shift } from '../src/lib/periods';
import { createGoal, savedGoals, todayInLoam } from './helpers';

async function drag(page: Page, source: Locator, target: Locator, opts: { hoverMs?: number } = {}) {
  await source.hover();
  await page.mouse.down();
  const box = (await target.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + Math.min(box.height / 2, 40), { steps: 12 });
  if (opts.hoverMs) await page.waitForTimeout(opts.hoverMs);
  await page.mouse.up();
}

test('drag across columns, and onto › to reach the next period', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Drag me into the week', horizon: 'day', date: today });
  await createGoal(page, { title: 'Drag me to next month', horizon: 'day', date: today });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const week = page.getByRole('region', { name: 'Week' });
  const month = page.getByRole('region', { name: 'Month' });

  await drag(page, day.getByText('Drag me into the week'), week.getByRole('listbox'));
  await expect(week.getByText('Drag me into the week')).toBeVisible();
  await expect(day.getByText('Drag me into the week')).toHaveCount(0);

  // Hovering › for 600 ms pages the month column while the drag is still in progress.
  const next = periodStart('month', shift('month', periodStart('month', today)!, 1))!;
  await drag(page, day.getByText('Drag me to next month'), month.getByRole('button', { name: 'Next period' }), { hoverMs: 900 });
  await expect(month.getByText('Drag me to next month')).toBeVisible();

  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Drag me to next month')?.period_start).toBe(next);
  const saved = await savedGoals(page);
  expect(saved.find((g) => g.title === 'Drag me into the week')).toMatchObject({ horizon: 'week', period_start: periodStart('week', today) });
});

test('a drag dropped off every target after paging still ends: Today shows again', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'Dropped nowhere', horizon: 'day', date: todayInLoam() });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const month = page.getByRole('region', { name: 'Month' });

  // Paging takes the dragged row's day off screen, so the browser has no row to send dragend to.
  await day.getByText('Dropped nowhere').hover();
  await page.mouse.down();
  const next = (await month.getByRole('button', { name: 'Next period' }).boundingBox())!;
  await page.mouse.move(next.x + next.width / 2, next.y + next.height / 2, { steps: 12 });
  const nextMonth = shift('month', periodStart('month', todayInLoam())!, 1);
  await expect(month.getByRole('button', { name: /^Month: .* Pick a period$/ })).toHaveAttribute('aria-label', `Month: ${periodLabel('month', nextMonth)}. Pick a period`);
  const head = (await month.getByRole('heading').boundingBox())!;
  await page.mouse.move(head.x + 10, head.y + head.height / 2, { steps: 4 });
  await page.mouse.up();
  // pdnd ends a drag whose source is gone on the 21st pointer move after it began (detect-broken-drag.js).
  await page.mouse.move(head.x + 20, head.y + head.height / 2, { steps: 25 });
  await expect(month.getByRole('button', { name: 'Today' })).toBeVisible();
});

test('keyboard move and drag produce the same result', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Moved by keys', horizon: 'day', date: today });
  await createGoal(page, { title: 'Moved by drag', horizon: 'day', date: today });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const week = page.getByRole('region', { name: 'Week' });

  await day.getByText('Moved by keys').click();
  await page.keyboard.press('Escape'); // a click opens the details; close them to use board keys
  await page.keyboard.press('m');
  await page.keyboard.press('w');
  await page.keyboard.press('Enter');
  await drag(page, day.getByText('Moved by drag'), week.getByRole('listbox'));

  await expect(week.getByText('Moved by keys')).toBeVisible();
  await expect(week.getByText('Moved by drag')).toBeVisible();
  await expect.poll(async () => {
    const goals = await savedGoals(page);
    const pick = (t: string) => goals.find((g) => g.title === t);
    return [pick('Moved by keys')?.horizon, pick('Moved by keys')?.period_start, pick('Moved by drag')?.horizon, pick('Moved by drag')?.period_start];
  }).toEqual(['week', periodStart('week', today), 'week', periodStart('week', today)]);
});
