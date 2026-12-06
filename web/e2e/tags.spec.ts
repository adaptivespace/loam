import { expect, test } from './fixtures';
import { createGoal, savedGoals, todayInLoam } from './helpers';

test('tags: g opens the picker, digits toggle pinned tags, badges show; bulk-tag a selection', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Draft the budget', horizon: 'week', date: today });
  await createGoal(page, { title: 'Review the budget', horizon: 'week', date: today });
  await page.reload();
  const week = page.getByRole('region', { name: 'Week' });
  const draft = week.getByRole('option', { name: /Draft the budget/ });

  await draft.getByText('Draft the budget').click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('g');
  const picker = page.getByRole('dialog', { name: /Tags for/ });
  await page.keyboard.press('1'); // #work, the first pinned tag
  await page.keyboard.type('finance');
  await page.keyboard.press('Enter'); // creates #finance
  await page.keyboard.press('Escape');
  await expect(picker).toHaveCount(0);
  await expect(draft.locator('.tag', { hasText: '#work' })).toBeVisible();
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Draft the budget')?.tags.sort()).toEqual(['finance', 'work']);
  expect((await savedGoals(page)).find((g) => g.title === 'Draft the budget')?.title).toBe('Draft the budget'); // never written into the title

  // Ctrl/Cmd+click builds a selection; # tags all of it at once.
  await week.getByText('Review the budget').click({ modifiers: ['ControlOrMeta'] });
  await expect(page.getByRole('toolbar', { name: '2 goals selected' })).toBeVisible();
  await page.keyboard.press('#');
  await page.keyboard.press('2'); // #personal
  await page.keyboard.press('Escape');
  await expect.poll(async () => (await savedGoals(page)).filter((g) => /the budget$/.test(g.title)).map((g) => g.tags.includes('personal')))
    .toEqual([true, true]);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('toolbar', { name: /selected/ })).toHaveCount(0);
});

test('a #tag already in a title shows once, as a tag in its colour', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'Pay the rent #Home', horizon: 'week', date: todayInLoam() }); // as an agent or an older goal has it
  await page.reload();
  const row = page.getByRole('region', { name: 'Week' }).getByRole('option', { name: /Pay the rent/ });
  await expect(row.locator('.title')).toHaveText('Pay the rent');
  await expect(row.locator('.tag')).toHaveText('#Home');
  await row.locator('.title').click(); // the title itself is untouched: the details still show it whole
  await expect(page.getByRole('dialog').getByRole('textbox', { name: /title/i })).toHaveValue('Pay the rent #Home');
});
