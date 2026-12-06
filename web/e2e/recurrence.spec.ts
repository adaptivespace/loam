import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { addDays } from '../src/lib/periods';
import { calendarList, calendarFold, createGoal, focusOn, savedGoals, todayInLoam, writeHeaders } from './helpers';

const occurrences = async (page: Page, title: RegExp, from: string, to: string) =>
  (await savedGoals(page, `horizon=day&from=${from}&to=${to}`)).filter((g) => title.test(g.title));

test('recurrence: repeat weekly, then rename "this and following"; every id stays', async ({ page }) => {
  const today = todayInLoam();
  const until = addDays(today, 28);
  await page.goto('/');
  await createGoal(page, { title: 'Team sync', horizon: 'day', date: today });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  await day.getByText('Team sync').click();
  const details = page.getByRole('dialog', { name: 'Goal details' });
  await details.getByRole('radio', { name: 'Weekly' }).click();
  await expect(details.getByText(/^Every \w+day$/)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(day.getByRole('option', { name: /Team sync/ }).getByTitle('Repeats')).toBeVisible();

  const before = await occurrences(page, /^Team sync/, today, until);
  expect(before.map((g) => g.occurrence_date)).toEqual([0, 7, 14, 21].map((n) => addDays(today, n)));

  // Next week's occurrence: rename it and every later one. Clicked by its id: while next week loads, the Day column
  // keeps today's rows on screen, dimmed, and a click on "Team sync" there opened today's occurrence.
  const row = (g: { id: string }) => day.locator(`[data-goal="${g.id}"]`);
  for (let i = 0; i < 7; i++) await page.keyboard.press('.');
  await row(before[1]).click();
  await details.getByLabel('Title').fill('Team sync (room 4)');
  await details.getByLabel('Title').press('Enter');
  const prompt = page.getByRole('dialog', { name: 'Change which occurrences' });
  await expect(prompt.getByRole('button', { name: /This and following/ })).toBeVisible();
  await page.keyboard.press('2');
  await expect(prompt).toHaveCount(0);

  await expect.poll(async () => (await occurrences(page, /^Team sync/, today, until)).map((g) => g.title))
    .toEqual(['Team sync', 'Team sync (room 4)', 'Team sync (room 4)', 'Team sync (room 4)']);
  const after = await occurrences(page, /^Team sync/, today, until);
  expect(after.map((g) => g.id)).toEqual(before.map((g) => g.id));

  // "This one" (Enter) changes only that occurrence; Esc on the prompt saves nothing.
  await page.keyboard.press('Escape');
  await page.keyboard.press('t');
  await row(before[0]).click(); // today's, by id too: next week's "Team sync (room 4)" holds the same words
  await details.getByLabel('Title').fill('Team sync (cancelled edit)');
  await details.getByLabel('Title').press('Enter');
  await page.keyboard.press('Escape');
  await expect(details.getByLabel('Title')).toHaveValue('Team sync (cancelled edit)'); // kept in the field, unsaved
  await details.getByLabel('Title').fill('Team sync (just today)');
  await details.getByLabel('Title').press('Enter');
  await page.getByRole('dialog', { name: 'Change which occurrences' }).getByRole('button', { name: /This one/ }).click();
  await expect.poll(async () => (await occurrences(page, /^Team sync/, today, until)).map((g) => g.title))
    .toEqual(['Team sync (just today)', 'Team sync (room 4)', 'Team sync (room 4)', 'Team sync (room 4)']);
});

test('deleting an occurrence asks: skip this one, or end the series', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Water the plants', horizon: 'day', date: today, recur: { freq: 'daily' } });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  await day.getByText('Water the plants').click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Delete');
  await page.getByRole('button', { name: /Skip this one/ }).click();
  await expect(day.getByText('Water the plants')).toHaveCount(0);
  // The UI hides it before the DELETE lands (optimistic), so wait for the server to agree.
  await expect.poll(async () => (await occurrences(page, /^Water the plants/, today, addDays(today, 3))).map((g) => g.occurrence_date))
    .toEqual([addDays(today, 1), addDays(today, 2)]);
  await page.keyboard.press('z');
  await expect(day.getByText('Water the plants')).toBeVisible();
});

// Every weekday, on a desktop and a 360 px phone. Pinned to a Wednesday, so Week focus (the next seven days) holds a
// weekend: the task is on Wednesday to Friday and Monday to Tuesday, never on Saturday or Sunday.
for (const [device, viewport] of [['desktop', { width: 1440, height: 900 }], ['phone', { width: 360, height: 780 }]] as const) {
  test(`a task set to repeat every weekday is in Week focus Monday to Friday, never at the weekend (${device})`, async ({ page, pinClock }) => {
    await pinClock('2026-10-21T09:00:00+02:00');
    await page.setViewportSize(viewport);
    const title = `Inbox zero on weekdays, ${device}`;
    await page.goto('/');
    await createGoal(page, { title, horizon: 'day', date: '2026-10-21' });
    await page.goto('/#/calendar'); // Day focus, on either
    await page.reload();
    await calendarList(page); // on the phone, Unplanned is in the folded list
    await page.getByText(title).click();
    const details = page.getByRole('dialog', { name: 'Goal details' });
    await details.getByRole('radio', { name: 'Weekdays' }).click();
    await expect(details.getByText('Every weekday', { exact: true })).toBeVisible();
    // Six choices fit at 360 px: nothing in the details scrolls sideways.
    expect(await details.evaluate((el) => [el, ...el.querySelectorAll('*')].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'visible').length)).toBe(0);
    await page.keyboard.press('Escape');

    await calendarList(page);
    await page.getByRole('group', { name: 'Focus' }).getByRole('button', { name: 'Week' }).click();
    await expect(focusOn(page, 'Week')).toBeAttached();
    await calendarFold(page); // the list stays open across the flip; on the phone it covers the days
    for (const [day, count] of [['Wed', 1], ['Thu', 1], ['Fri', 1], ['Sat', 0], ['Sun', 0], ['Mon', 1], ['Tue', 1]] as const)
      await expect(page.getByRole('list', { name: `${day} goals` }).getByText(title), day).toHaveCount(count);
    const saved = await occurrences(page, new RegExp(`^${title}$`), '2026-10-21', '2026-10-28');
    expect(saved.map((g) => g.occurrence_date)).toEqual(['2026-10-21', '2026-10-22', '2026-10-23', '2026-10-26', '2026-10-27']);
    const gone = await page.request.delete(`/ui/api/goals/${saved[0].id}?apply=following`, { headers: await writeHeaders(page) });
    expect(gone.ok()).toBe(true); // the whole series, so no later spec finds it
  });
}
