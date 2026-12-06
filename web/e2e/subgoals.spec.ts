import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { createGoal, savedGoals, todayInLoam } from './helpers';

/** Drag a row by its left part and let go with the pointer `right` px further right over the target. */
async function dragOnto(page: Page, source: Locator, target: Locator, right: number, check?: () => Promise<void>) {
  const s = (await source.boundingBox())!;
  const t = (await target.boundingBox())!;
  await page.mouse.move(s.x + 40, s.y + s.height / 2);
  await page.mouse.down();
  await page.mouse.move(t.x + 40 + right, t.y + t.height / 2, { steps: 12 });
  await check?.();
  await page.mouse.up();
}

test('nest via drag: right of a goal makes a subgoal; past level 3 the drop is refused', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const parent = await createGoal(page, { title: 'Buy a computer', horizon: 'week', date: today });
  await createGoal(page, { title: 'Get specs', horizon: 'week', date: today });
  await page.reload();
  const week = page.getByRole('region', { name: 'Week' });
  const target = week.getByRole('option', { name: /Buy a computer/ });

  await dragOnto(page, week.getByRole('option', { name: /Get specs/ }), target, 60, async () => {
    await expect(target).toHaveAttribute('data-edge', 'child');
  });
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Get specs')).toMatchObject({ parent_id: parent.id, horizon: null });
  await expect(target.getByTitle(/subgoals done/)).toHaveText('0/1');
  await expect(week.getByRole('option', { name: /Get specs/ })).toBeVisible(); // its parent opened

  // Three levels below a top-level goal and no deeper: a level-3 goal refuses a child, in red.
  const l2 = await createGoal(page, { title: 'Video card', parent_id: (await savedGoals(page)).find((g) => g.title === 'Get specs')!.id });
  await createGoal(page, { title: 'Compare VRAM', parent_id: l2.id });
  await createGoal(page, { title: 'Loose end', horizon: 'week', date: today });
  await page.reload();
  await week.getByRole('option', { name: /Get specs/ }).getByRole('button', { name: 'Expand subgoals' }).click();
  await week.getByRole('option', { name: /Video card/ }).getByRole('button', { name: 'Expand subgoals' }).click();
  const deepest = week.getByRole('option', { name: /Compare VRAM/ });
  await dragOnto(page, week.getByRole('option', { name: /Loose end/ }), deepest, 3 * 16 + 60, async () => { // past its indent
    await expect(deepest).toHaveAttribute('data-edge', 'blocked');
  });
  await expect(page.getByText('Subgoals go at most 3 levels deep')).toBeVisible();
  expect((await savedGoals(page)).find((g) => g.title === 'Loose end')?.parent_id).toBeNull();
});

test('Tab nests under the goal above, Shift+Tab takes it back out; Shift+N adds a subgoal', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  // The parent is known by its id: about-you.spec.ts makes a goal with the same title on the worker's server.
  const parent = await createGoal(page, { title: 'Plan the move', horizon: 'month', date: today });
  await createGoal(page, { title: 'Book a van', horizon: 'month', date: today });
  await page.reload();
  const month = page.getByRole('region', { name: 'Month' });
  await month.getByText('Book a van').click();
  await page.keyboard.press('Escape'); // a click opens the details; close them to use board keys
  await page.keyboard.press('Tab');
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Book a van')?.horizon).toBeNull();
  await expect(month.getByRole('option', { name: /Book a van/ })).toHaveCSS('--depth', '1');

  await page.keyboard.press('Shift+Tab');
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Book a van')).toMatchObject({ horizon: 'month', parent_id: null });

  await month.getByText('Plan the move').click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Shift+N');
  await page.keyboard.type('Pack the books');
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Pack the books')?.parent_id).toBe(parent.id);
  await expect(month.getByRole('option', { name: /Plan the move/ }).getByTitle(/subgoals done/)).toHaveText('0/1');
});
