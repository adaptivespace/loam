import { enterCode, expect, test } from './fixtures';
import { createGoal, removeGoals, savedGoals, todayInLoam, writeHeaders } from './helpers';

// `p` marks the selected goal #private, with its subgoals, and its row shows the pill; `z` undoes it
// exactly. A task's details have its Ceiling: setting one is free, removing it asks for the 6-digit code.
const PREFIX = 'Private e2e';

test('p marks a goal #private with its subgoals and z undoes it; a task’s Ceiling, and the code to remove it', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-ceiling', scopes: ['read'] } });
  expect(made.status(), await made.text()).toBe(201);
  const agent = (await made.json()).id as number;
  try {
    const parent = await createGoal(page, { title: `${PREFIX} move house`, horizon: 'week', date: today });
    await createGoal(page, { title: `${PREFIX} pack the books`, parent_id: parent.id });
    await createGoal(page, { title: `${PREFIX} daily report`, horizon: 'week', date: today, assignee_id: agent });
    const marks = async () => (await savedGoals(page)).filter((g) => /move house|pack the books/.test(g.title)).map((g) => g.private).sort();
    await page.reload();
    const week = page.getByRole('region', { name: 'Week' });
    const row = week.getByRole('option', { name: /move house/ });

    await row.getByText(`${PREFIX} move house`).click();
    await page.keyboard.press('Escape');
    await page.keyboard.press('p');
    await expect(row.locator('.private')).toHaveText('#private');
    await expect.poll(marks).toEqual([true, true]); // its subgoal with it
    await page.keyboard.press('z');
    await expect(row.locator('.private')).toHaveCount(0);
    await expect.poll(marks).toEqual([false, false]); // exactly as before: the subgoal too

    await week.getByRole('option', { name: /daily report/ }).locator('.title').click();
    const details = page.getByRole('dialog');
    const ceiling = details.getByRole('combobox', { name: /^Ceiling/ });
    await ceiling.selectOption('restricted'); // setting one: free
    await expect(details.getByText(/^Its runs read up to restricted/)).toBeVisible();
    await expect.poll(async () => (await savedGoals(page)).find((g) => g.title.endsWith('daily report'))?.ceiling).toBe('restricted');
    await ceiling.selectOption(''); // removing it: the code
    await enterCode(page);
    await expect.poll(async () => (await savedGoals(page)).find((g) => g.title.endsWith('daily report'))?.ceiling).toBeNull();
    await expect(ceiling).toHaveValue('');
  } finally {
    await removeGoals(page, (t) => t.startsWith(PREFIX));
    expect.soft((await page.request.delete(`/ui/api/agents/${agent}`, { headers })).ok()).toBe(true);
  }
});
