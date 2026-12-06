// On a phone a long list scrolls, the list text is a size smaller, and a swipe slides the next column in.
import { expect, test } from './fixtures';
import { createGoal, removeGoals, todayInLoam } from './helpers';

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

/** A horizontal swipe on the columns, as touch events (Playwright has no swipe gesture). */
async function swipe(page: import('@playwright/test').Page, dx: number) {
  await page.locator('main.columns').evaluate((el, dx) => {
    const at = (x: number) => [new Touch({ identifier: 1, target: el, clientX: x, clientY: 400 })];
    el.dispatchEvent(new TouchEvent('touchstart', { touches: at(300), changedTouches: at(300), bubbles: true }));
    el.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: at(300 + dx), bubbles: true }));
  }, dx);
}

// A this-week list this long would push later specs' goals below the fold: remove it again.
test.afterEach(({ page }) => removeGoals(page, (t) => t.startsWith('Phone goal ')));

test('phone: a long list scrolls without rows overlapping; a swipe slides the next column in', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  for (let i = 0; i < 25; i++) await createGoal(page, { title: `Phone goal ${i}`, horizon: 'week', date: today, tags: ['work'] });
  await page.reload();
  await page.getByRole('navigation', { name: 'Horizons' }).getByRole('button', { name: 'Week' }).click();
  const week = page.getByRole('region', { name: 'Week', exact: true });
  const rows = week.locator('.row[data-goal]', { hasText: 'Phone goal' });
  await expect(rows).toHaveCount(25);

  // Rows keep their height (title and tag line) instead of squeezing into each other.
  const boxes = await rows.evaluateAll((els) => els.map((el) => el.getBoundingClientRect()).map((r) => ({ top: r.top, bottom: r.bottom })));
  for (let i = 1; i < boxes.length; i++) expect(boxes[i].top).toBeGreaterThanOrEqual(boxes[i - 1].bottom - 0.5);
  expect(await rows.first().locator('.title').evaluate((el) => getComputedStyle(el).fontSize)).toBe('12px');

  // The column scrolls to the last goal.
  const last = rows.last();
  await expect(last).not.toBeInViewport();
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeInViewport();

  // Swipe left: Month comes in from the right; swipe right: back to Week from the left.
  await swipe(page, -120);
  const month = page.getByRole('region', { name: 'Month', exact: true });
  await expect(month).toBeVisible();
  await expect(week).toBeHidden();
  const slide = () => page.locator('.slot.active').evaluate((el) => [getComputedStyle(el).animationName, getComputedStyle(el).getPropertyValue('--from')]);
  expect((await slide())[0]).toContain('col-in');
  expect((await slide())[1].trim()).toBe('48px');
  await swipe(page, 120);
  await expect(week).toBeVisible();
  expect((await slide())[1].trim()).toBe('-48px');
});
