import { expect, test } from './fixtures';
import { createGoal, todayInLoam, writeHeaders } from './helpers';

test('a comment containing <script> renders inert; comments post from the drawer', async ({ page }) => {
  await page.goto('/');
  const goal = await createGoal(page, { title: 'Prepare the offsite', horizon: 'day', date: todayInLoam() });
  const hostile = 'Agent note <script>window.__pwned = 1</script><img src="x" onerror="window.__pwned = 2"> **booked**';
  const posted = await page.request.post(`/ui/api/goals/${goal.id}/comments`, {
    data: { body_md: hostile }, headers: await writeHeaders(page),
  });
  expect(posted.status()).toBe(201);
  await page.reload();

  await page.getByRole('region', { name: 'Day' }).getByText('Prepare the offsite').click();
  const thread = page.getByRole('dialog', { name: 'Goal details' }).getByRole('region', { name: 'Comments' });
  await expect(thread.locator('strong', { hasText: 'booked' })).toBeVisible();
  await expect(thread.locator('script')).toHaveCount(0);
  await expect(thread.locator('img')).not.toHaveAttribute('onerror', /./);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();

  await thread.getByLabel('New comment').fill('Venue confirmed for *Friday*');
  await page.keyboard.press('ControlOrMeta+Enter');
  await expect(thread.locator('em', { hasText: 'Friday' })).toBeVisible();
  await expect(thread.getByText('me', { exact: true }).first()).toBeVisible();
  // The thread shows the comment before its post lands: wait for the server to have it.
  const saved = async () => (await (await page.request.get(`/ui/api/goals/${goal.id}/comments`)).json()).comments;
  await expect.poll(async () => (await saved()).map((c: { author: string; body_md: string }) => [c.author, c.body_md])).toEqual([
    ['me', hostile], ['me', 'Venue confirmed for *Friday*'],
  ]);
});
