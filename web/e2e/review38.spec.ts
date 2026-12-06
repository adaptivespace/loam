// Collapsible columns, the bottom nav, the active column following the pointer, the theme setting,
// level columns, and planning a ritual again. The calendar-dependent checks (band, circle alignment, Week
// focus) live in integrations.spec.ts, where a calendar is connected.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { addDays, periodStart, shift } from '../src/lib/periods';
import { createGoal, PINNED, removeGoals, savedGoals, todayInLoam, writeHeaders } from './helpers';

const region = (page: Page, name: string) => page.getByRole('region', { name, exact: true });
/** The top of a column's first row: in Day with a calendar connected that is the schedule's first row. */
const firstRowTop = async (col: Locator) => (await col.locator('.row[data-goal], .row[data-event]').first().boundingBox())!.y;
// The first-goal test runs once per clock and makes its goals each time: they go after every test, passed or not.
test.afterEach(({ page }) => removeGoals(page, (t) => t === 'Left open last week' || t.startsWith('First in ')));

test('every column collapses to a rail and opens again; the state survives a reload', async ({ page }) => {
  await page.goto('/');
  await region(page, 'Day').waitFor();
  for (const name of ['Week', 'Quarter']) {
    const column = region(page, name);
    await column.hover();
    await column.getByRole('button', { name: `Collapse ${name}` }).click();
    await expect(column).toHaveCount(0);
    await expect(page.getByRole('button', { name: new RegExp(`^${name}: .* Expand$`) })).toBeVisible();
  }
  await page.reload();
  await region(page, 'Day').waitFor();
  await expect(region(page, 'Week')).toHaveCount(0);
  await expect(region(page, 'Quarter')).toHaveCount(0);
  await expect(region(page, 'Month')).toBeVisible();
  await page.getByRole('button', { name: /^Week: .* Expand$/ }).click();
  await expect(region(page, 'Week')).toBeVisible();
  await expect(region(page, 'Week')).toHaveClass(/focused/); // opening a rail makes it the active column
  await page.getByRole('button', { name: /^Quarter: .* Expand$/ }).click();
  await page.reload();
  await region(page, 'Quarter').waitFor();
  await expect(region(page, 'Week')).toBeVisible();
});

test('the period nav sits at the bottom and shows on hover and on focus', async ({ page }) => {
  await page.goto('/');
  const month = region(page, 'Month');
  await month.waitFor();
  const nav = month.getByRole('toolbar', { name: 'Month navigation' });
  const header = month.getByRole('button', { name: /^Month: .* Pick a period$/ });
  await expect(nav).toHaveCSS('opacity', '0');
  await page.mouse.move(10, 10); // the pointer is nowhere near it
  await expect(nav).toHaveCSS('opacity', '0');
  await month.hover();
  await expect(nav).toHaveCSS('opacity', '1');
  const navBox = (await nav.boundingBox())!, colBox = (await month.boundingBox())!, headBox = (await header.boundingBox())!;
  expect(navBox.y).toBeGreaterThan(headBox.y + headBox.height); // below the header…
  expect(navBox.y + navBox.height).toBeGreaterThan(colBox.y + colBox.height - 60); // …at the bottom of the column
  await page.mouse.move(10, 10);
  await expect(nav).toHaveCSS('opacity', '0');
  await nav.getByRole('button', { name: 'Next period' }).focus(); // keyboard: focus on its buttons shows it
  await expect(nav).toHaveCSS('opacity', '1');
  await page.keyboard.press('Enter');
  const next = shift('month', periodStart('month', todayInLoam())!, 1);
  await expect(month).toContainText(new Intl.DateTimeFormat('en-GB', { month: 'long', timeZone: 'UTC' }).format(Date.parse(next)));
  await nav.getByRole('button', { name: 'Today' }).click();
  await expect(nav.getByRole('button', { name: 'Today' })).toHaveCount(0);

  // focus left by a click doesn't pin it. Click the arrow, then move to another column: it goes.
  await month.hover();
  await nav.getByRole('button', { name: 'Next period' }).click();
  await region(page, 'Week').hover();
  await expect(nav).toHaveCSS('opacity', '0');
  await expect(region(page, 'Week').getByRole('toolbar', { name: 'Week navigation' })).toHaveCSS('opacity', '1');
  await month.getByRole('listbox', { name: 'Month goals' }).click({ position: { x: 40, y: 200 } }); // opens capture
  await region(page, 'Week').hover();
  await expect(nav).toHaveCSS('opacity', '0');
});

test('the active column follows the pointer; leaving a column clears the selection, not a multi-selection', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const a = await createGoal(page, { title: 'Hover day goal', horizon: 'day', date: today });
  await createGoal(page, { title: 'Hover week goal', horizon: 'week', date: today });
  await page.reload();
  const day = region(page, 'Day'), week = region(page, 'Week'), month = region(page, 'Month');
  await day.waitFor();

  await month.hover();
  await expect(month).toHaveClass(/focused/);
  await expect(day).not.toHaveClass(/focused/);
  await page.keyboard.press('n'); // capture opens in the column under the pointer
  await expect(month.getByLabel('New goal')).toBeFocused();
  await page.keyboard.press('Escape');

  // A selected goal in Week; the pointer moves into Month: the selection is gone, so x changes nothing.
  await week.getByText('Hover week goal').click();
  await page.keyboard.press('Escape'); // the click opened the details
  await expect(week.getByRole('option', { name: /Hover week goal/ })).toHaveAttribute('aria-selected', 'true');
  await month.hover();
  await expect(month).toHaveClass(/focused/);
  await expect(week.getByRole('option', { name: /Hover week goal/ })).toHaveAttribute('aria-selected', 'false');
  await page.keyboard.press('x');
  await page.waitForTimeout(300);
  expect((await savedGoals(page)).find((g) => g.title === 'Hover week goal')?.done_date).toBeNull();
  await page.keyboard.press('ArrowDown'); // picks a goal again (none in Month: nothing happens), then ← keeps the column until the pointer moves
  await page.keyboard.press('ArrowLeft');
  await expect(week).toHaveClass(/focused/);

  // A Ctrl+click selection across two columns survives the pointer moving on.
  await day.getByText('Hover day goal').click({ modifiers: ['ControlOrMeta'] });
  await week.getByText('Hover week goal').click({ modifiers: ['ControlOrMeta'] });
  await expect(page.getByRole('toolbar', { name: '2 goals selected' })).toBeVisible();
  await month.hover();
  await expect(page.getByRole('toolbar', { name: '2 goals selected' })).toBeVisible();
  await expect(day.getByRole('option', { name: /Hover day goal/ })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Escape');
  expect(a.id).toBeTruthy();
});

test('the theme setting is applied and remembered', async ({ page }) => {
  await page.goto('/#/settings/appearance'); // Settings opens on About: the theme is on Appearance
  const group = page.getByRole('radiogroup', { name: 'Theme' });
  // The browser's bar takes the theme in use, Dark on a light device too: both theme-color tags are its --bg.
  const barIsBg = async () => expect(await page.evaluate(() => [...document.querySelectorAll('meta[name="theme-color"]')].map((m) => m.getAttribute('content'))))
    .toEqual(Array(2).fill(await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--bg').trim())));
  await expect(group.getByRole('radio', { name: 'System' })).toHaveAttribute('aria-checked', 'true');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light'); // Playwright emulates a light device
  await group.getByRole('radio', { name: 'Dark' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await barIsBg();
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark'); // set before the app mounts, no flash
  await barIsBg();
  await expect(page.getByRole('radio', { name: 'Dark' })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('radio', { name: 'System' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await barIsBg();
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark'); // System tracks the device
  await barIsBg();
});

// At the real time, then with the clock pinned to a Sunday, the one summer time ends, and a weekday.
for (const at of [undefined, ...PINNED]) test(`the first goal sits at the same height in every column; the Week header is two lines; nothing is flagged overdue${at ? ` at ${at}` : ''}`, async ({ page, pinClock }) => {
  if (at) await pinClock(at);
  const today = todayInLoam(at);
  await page.setViewportSize({ width: 824, height: 800 }); // narrow enough for a one-line header to wrap: the board as wide as at 960 px beside the 200 px bar
  await page.goto('/');
  await createGoal(page, { title: 'Left open last week', horizon: 'week', date: addDays(periodStart('week', today)!, -7) });
  for (const horizon of ['day', 'week', 'month', 'quarter', 'year'] as const) await createGoal(page, { title: `First in ${horizon}`, horizon, date: today });
  await page.reload();
  const week = region(page, 'Week');
  await expect(week.getByText('First in week')).toBeVisible();
  await expect(week).not.toContainText(/overdue/i); // an undone goal of an earlier period stays there, unflagged
  await week.hover();
  await week.getByRole('toolbar', { name: 'Week navigation' }).getByRole('button', { name: 'Previous period' }).click();
  await expect(week.getByText('Left open last week')).toBeVisible();
  await week.getByRole('toolbar', { name: 'Week navigation' }).getByRole('button', { name: 'Today' }).click();
  await expect(week.getByText('First in week')).toBeVisible();
  const heading = week.getByRole('button', { name: /^Week: .* Pick a period$/ });
  const monday = periodStart('week', today)!;
  const iso = (d: string) => { const t = new Date(Date.parse(d)); t.setUTCDate(t.getUTCDate() + 3 - ((t.getUTCDay() + 6) % 7)); const jan4 = Date.UTC(t.getUTCFullYear(), 0, 4); return 1 + Math.round(((t.getTime() - jan4) / 86_400_000 - 3 + ((new Date(jan4).getUTCDay() + 6) % 7)) / 7); };
  await expect(heading).toHaveText(`Week ${iso(monday)}`);
  const d = (s: string, o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...o }).format(Date.parse(s));
  const sunday = addDays(monday, 6);
  const span = `${d(monday, monday.slice(5, 7) === sunday.slice(5, 7) ? { day: 'numeric' } : { day: 'numeric', month: 'short' })}–${d(sunday, { day: 'numeric', month: 'short' })}`;
  await expect(week.locator('.sub')).toContainText(span);
  await expect(week).not.toContainText('This week');

  const tops = await Promise.all(['Day', 'Week', 'Month', 'Quarter', 'Year'].map((n) => firstRowTop(region(page, n))));
  for (const t of tops) expect(Math.abs(t - tops[0])).toBeLessThanOrEqual(1);
});

test('plan a ritual again: the copy has the same steps unticked, and the drawer lists the history', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const packing = await createGoal(page, { title: 'Packing list', horizon: 'week', date: today });
  for (const step of ['Passport', 'Charger', 'Socks']) {
    const s = await createGoal(page, { title: step, parent_id: packing.id });
    const ticked = await page.request.patch(`/ui/api/goals/${s.id}`, { data: { done_date: today }, headers: await writeHeaders(page) });
    expect(ticked.ok(), `setup: PATCH goal ${step}: ${ticked.status()}`).toBe(true);
  }
  await page.reload();
  const week = region(page, 'Week');
  const row = week.getByRole('option', { name: /Packing list/ });
  await expect(row).toHaveClass(/done/); // auto-done: every step was ticked
  await row.getByRole('button', { name: 'Actions' }).click();
  await page.getByRole('menuitem', { name: 'Plan again…' }).click();
  const dialog = page.getByRole('dialog', { name: 'Plan goal again' });
  await expect(dialog).toContainText('Packing list');
  await dialog.getByRole('button', { name: 'Plan again' }).click(); // the default: the week after this one

  const nextWeek = shift('week', periodStart('week', today)!, 1);
  await expect(page.getByText(/Planned “Packing list” again/)).toBeVisible();
  await expect.poll(async () => (await savedGoals(page)).filter((g) => g.title === 'Packing list').length).toBe(2);
  const copy = (await savedGoals(page)).find((g) => g.title === 'Packing list' && g.id !== packing.id)!;
  expect(copy).toMatchObject({ horizon: 'week', period_start: nextWeek, done_date: null });
  const steps = (await savedGoals(page)).filter((g) => g.parent_id === copy.id);
  expect(steps.map((s) => [s.title, s.done_date])).toEqual([['Passport', null], ['Charger', null], ['Socks', null]]);
  await expect(week.getByRole('option', { name: /Packing list/ })).not.toHaveClass(/done/); // the column went to next week
  await expect(week.getByRole('option', { name: /Packing list/ })).toHaveAttribute('aria-selected', 'true');

  // The drawer of the copy says when it was planned before; the original says it was planned again.
  await week.getByText('Packing list').click();
  const details = page.getByRole('dialog', { name: 'Goal details' });
  await expect(details.getByText(/Planned before:/)).toBeVisible();
  await details.getByRole('button', { name: new RegExp(`^W${iso(periodStart('week', today)!)}`) }).click();
  await expect(details.getByText(/Planned again:/)).toBeVisible();
  await page.keyboard.press('Escape');

  // Ticking a step on the copy changes nothing on the original; ticking the last step completes the copy.
  const headers = await writeHeaders(page);
  expect((await page.request.post(`/ui/api/goals`, { data: { title: 'Adapter', parent_id: copy.id }, headers })).status()).toBe(201);
  expect((await savedGoals(page)).filter((g) => g.parent_id === packing.id)).toHaveLength(3);
  await page.reload();
  await week.getByRole('option', { name: /Packing list/ }).waitFor(); // this week's original…
  await week.hover();
  await week.getByRole('toolbar', { name: 'Week navigation' }).getByRole('button', { name: 'Next period' }).click(); // …then the copy
  await expect(week.getByRole('option', { name: /Packing list/ })).not.toHaveClass(/done/);
  await week.getByRole('option', { name: /Packing list/ }).getByRole('button', { name: 'Expand subgoals' }).click();
  for (const title of ['Passport', 'Charger', 'Socks']) await week.getByRole('option', { name: new RegExp(` ${title} `) }).getByRole('button', { name: 'Mark done' }).click();
  await expect(week.getByRole('option', { name: /Packing list/ })).not.toHaveClass(/done/); // Adapter is still open
  await week.getByRole('option', { name: / Adapter / }).getByRole('button', { name: 'Mark done' }).click();
  await expect(week.getByRole('option', { name: /Packing list/ })).toHaveClass(/done/); // the moment the last one goes
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.id === copy.id)?.done_date).toBe(today);
  await week.getByRole('option', { name: / Adapter / }).getByRole('button', { name: 'Mark not done' }).click();
  await expect(week.getByRole('option', { name: /Packing list/ })).not.toHaveClass(/done/);
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.id === copy.id)?.done_date).toBeNull();

  function iso(d: string) {
    const t = new Date(Date.parse(d));
    t.setUTCDate(t.getUTCDate() + 3 - ((t.getUTCDay() + 6) % 7));
    const jan4 = Date.UTC(t.getUTCFullYear(), 0, 4);
    return 1 + Math.round(((t.getTime() - jan4) / 86_400_000 - 3 + ((new Date(jan4).getUTCDay() + 6) % 7)) / 7);
  }
});
