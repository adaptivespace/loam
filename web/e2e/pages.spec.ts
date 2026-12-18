// The pages next to the planner (now real: Reader, reader.spec.ts; Daily, briefings.spec.ts; Knowledge
// knowledge.spec.ts): reached from their theme in the left bar and, on a phone, in the tabs along the bottom, then
// their tab across the top.
import { expect, test } from './fixtures';
import { openPage, themeTabs } from './helpers';

test('Notes opens from Explore, and offers Start writing or a git repository when there is no vault', async ({ page }) => {
  await page.goto('/');
  await openPage(page, 'Explore', 'Notes');
  await expect(page.getByRole('heading', { name: 'Notes', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start writing' })).toBeVisible(); // none connected in this spec
  await expect(page.getByRole('link', { name: 'I keep my notes in a git repository' })).toHaveAttribute('href', '#/settings/sources/new');
  await openPage(page, 'Plan', 'Horizons');
  await expect(page.getByRole('region', { name: 'Day' })).toBeVisible();
});

test.describe('phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('tabs along the bottom reach the planner and the pages', async ({ page }) => {
    await page.goto('/');
    const tabs = page.getByRole('navigation', { name: 'Sections' });
    await expect(tabs).toBeVisible();
    await openPage(page, 'Read', 'Reader', true);
    await expect(tabs.getByRole('link', { name: 'Read' })).toHaveAttribute('aria-current', 'true');
    await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Reader' })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('heading', { name: 'Reader', exact: true })).toBeVisible();
    await expect(page.getByText('Your library is empty')).toBeVisible(); // nothing in it in this spec
    await openPage(page, 'Plan', 'Horizons', true);
    await expect(page.getByRole('region', { name: 'Day' })).toBeVisible();
    const bar = (await tabs.boundingBox())!, col = (await page.getByRole('region', { name: 'Day' }).boundingBox())!;
    expect(col.y + col.height).toBeLessThanOrEqual(bar.y + 1); // the column ends above the tabs
  });
});
