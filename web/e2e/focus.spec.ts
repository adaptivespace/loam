import { expect, test } from './fixtures';
import { addDays, periodStart } from '../src/lib/periods';
import { isoWeek } from '../src/lib/format';
import { calendarList, calendarStrip, createGoal, focusOn, removeGoals, savedGoals, themeTabs, todayInLoam } from './helpers';

const HOUR = 48; // px per hour in the day grid
const find = async (page: import('@playwright/test').Page, title: string) => (await savedGoals(page)).find((g) => g.title === title);

test('day focus: time-box from the rail, resize, and clear the time again', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Deep work block', horizon: 'day', date: today });
  await page.reload();
  await page.getByRole('region', { name: 'Day' }).getByText('Deep work block').click();
  await page.keyboard.press('Escape'); // a click opens the details; close them to use board keys
  await page.keyboard.press('f');
  const grid = page.locator('.grid');
  await expect(focusOn(page, 'Day')).toBeVisible();

  // Drop onto 10:00 → 10:00–10:30 (default 30 min).
  const box = (await grid.boundingBox())!;
  await page.locator('.rail').getByText('Deep work block').hover();
  await page.mouse.down();
  await page.mouse.move(box.x + 200, box.y + 10 * HOUR + 2, { steps: 12 });
  await page.mouse.up();
  await expect.poll(async () => [(await find(page, 'Deep work block'))?.start_time, (await find(page, 'Deep work block'))?.end_time]).toEqual(['10:00', '10:30']);

  // Drag the bottom edge down one hour → ends 11:30. The handles sit beside the block's button, over its edges.
  const block = page.locator('.grid .slot', { hasText: 'Deep work block' });
  const handle = (await block.locator('.handle.bottom').boundingBox())!;
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
  await page.mouse.down();
  await page.mouse.move(handle.x + handle.width / 2, box.y + 11.5 * HOUR, { steps: 8 });
  await page.mouse.up();
  await expect.poll(async () => (await find(page, 'Deep work block'))?.end_time).toBe('11:30');

  // Back to the rail clears the time.
  await block.hover();
  await page.mouse.down();
  const rail = (await page.locator('.rail').boundingBox())!;
  await page.mouse.move(rail.x + rail.width / 2, rail.y + rail.height - 40, { steps: 12 });
  await page.mouse.up();
  await expect.poll(async () => (await find(page, 'Deep work block'))?.start_time).toBeNull();
  await page.keyboard.press('Escape');
});

const dow = (d: string) => new Intl.DateTimeFormat('en-GB', { weekday: 'short', timeZone: 'UTC' }).format(Date.parse(d));
// Calendar's list title is "Calendar" (ListPane); what the page shows is said by its meta line, the Day's all-day row
// (led by its date) and the Week's day stops.
const meta = (page: import('@playwright/test').Page) => page.locator('aside.list .meta');
const lead = (page: import('@playwright/test').Page) => page.locator('.allday .date');
const dayStops = (page: import('@playwright/test').Page) =>
  page.locator('[data-stop^="day:"]').evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.stop!.slice(4)));
const seven = (from: string) => [0, 1, 2, 3, 4, 5, 6].map((i) => addDays(from, i));

test('week focus: drag a day goal to another day; drawer delete is undoable', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Move me to tomorrow', horizon: 'day', date: today });
  await page.reload();
  await page.getByRole('region', { name: 'Week' }).waitFor();
  await page.keyboard.press('l');
  await page.keyboard.press('f');
  await expect(focusOn(page, 'Week')).toBeVisible();

  // Onto tomorrow's block on the timeline (the next 7 days start today), a drop zone as a whole.
  const tomorrow = page.getByRole('list', { name: `${dow(addDays(today, 1))} goals` });
  const target = page.locator(`[data-stop="day:${addDays(today, 1)}"] .block`);
  await page.getByText('Move me to tomorrow').hover();
  await page.mouse.down();
  const t = (await target.boundingBox())!;
  await page.mouse.move(t.x + t.width / 2, t.y + t.height / 2, { steps: 12 });
  await page.mouse.up();
  await expect(tomorrow.getByText('Move me to tomorrow')).toBeVisible();
  await expect.poll(async () => (await find(page, 'Move me to tomorrow'))?.period_start).toBe(addDays(today, 1));

  await tomorrow.getByText('Move me to tomorrow').click(); // opens the details
  await page.getByRole('dialog', { name: 'Goal details' }).getByRole('button', { name: 'Actions' }).click();
  await page.getByRole('menuitem', { name: /Delete/ }).click();
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0);
  await expect(tomorrow.getByText('Move me to tomorrow')).toHaveCount(0);
  await expect.poll(async () => await find(page, 'Move me to tomorrow')).toBeUndefined();
  await page.keyboard.press('z');
  await expect(tomorrow.getByText('Move me to tomorrow')).toBeVisible();
  await expect.poll(async () => (await find(page, 'Move me to tomorrow'))?.title).toBe('Move me to tomorrow');
  await removeGoals(page, (title) => title === 'Move me to tomorrow');
});

// one Calendar entry. It opens Day focus on today; the header's Day | Week switch flips to the next 7 days and
// back; the hash says which (#/calendar, #/calendar/week), so links, Back and Plan's current tab follow it.
test('Calendar: Day focus on today, the switch flips to the next 7 days and back; deep links, Back, Esc', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const nav = themeTabs(page, 'Plan');
  await expect(nav.getByRole('link')).toHaveText(['Horizons', 'Calendar']);
  await expect(nav.getByRole('link', { name: 'Horizons' })).toHaveAttribute('aria-current', 'page');

  // Paged away first: Calendar still opens on today.
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.keyboard.press('.');
  await nav.getByRole('link', { name: 'Calendar' }).click();
  await expect(page).toHaveURL(/#\/calendar$/);
  await expect(focusOn(page, 'Day')).toBeVisible();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Calendar');
  // The list's Unplanned label is the same small caps in both modes.
  const unplanned = page.getByRole('heading', { name: /^Unplanned · / });
  const labelSize = await unplanned.evaluate((el) => getComputedStyle(el).fontSize);
  await expect(lead(page)).toHaveText(/^Today · /);
  await expect(nav.getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');

  // Day → Week: the next 7 days from today; › pages by seven.
  const group = page.getByRole('group', { name: 'Focus' });
  await group.getByRole('button', { name: 'Week' }).click();
  await expect(page).toHaveURL(/#\/calendar\/week$/);
  await expect(focusOn(page, 'Week')).toBeVisible();
  await expect(meta(page)).toHaveText(/^Next 7 days · /);
  await expect(unplanned).toHaveCSS('font-size', labelSize);
  await expect.poll(() => dayStops(page)).toEqual(seven(today));
  await expect(nav.getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');
  // This week's goals head the list's Unplanned; week-focus.spec.ts covers the next week's. ‹ pages back by seven,
  // into the past as well.
  const top = page.locator('[data-stop]').first();
  await expect(top).toHaveAttribute('data-stop', `week:${periodStart('week', today)}`);
  await expect(page.locator('aside.list').locator('[data-stop]').first()).toHaveAttribute('data-stop', `week:${periodStart('week', today)}`);
  await page.getByRole('button', { name: 'Previous' }).click();
  await expect.poll(() => dayStops(page)).toEqual(seven(addDays(today, -7)));
  await page.getByRole('button', { name: 'Today', exact: true }).click();
  await expect.poll(() => dayStops(page)).toEqual(seven(today));
  await page.getByRole('button', { name: 'Next' }).click();
  await expect.poll(() => dayStops(page)).toEqual(seven(addDays(today, 7)));
  await expect(page.locator(`[data-stop="day:${addDays(today, 7)}"] h2`)).toHaveText(new RegExp(`^${dow(addDays(today, 7))} `));
  await page.getByRole('button', { name: 'Previous' }).click(); // back to today's window
  await expect.poll(() => dayStops(page)).toEqual(seven(today));
  await page.keyboard.press(',');
  await expect.poll(() => dayStops(page)).toEqual(seven(addDays(today, -7)));
  await page.keyboard.press('.');
  await expect.poll(() => dayStops(page)).toEqual(seven(today));
  await page.getByRole('button', { name: 'Next' }).click();

  // Week → Day: today isn't among these seven, so their first day.
  await group.getByRole('button', { name: 'Day' }).click();
  await expect(page).toHaveURL(/#\/calendar$/);
  await expect(lead(page)).not.toHaveText(/^Today/);

  // Day → Week starts today whichever day was showing (here a week on), and back to Day that's today.
  await group.getByRole('button', { name: 'Week' }).click();
  await expect(meta(page)).toHaveText(/^Next 7 days · /);
  await expect.poll(() => dayStops(page)).toEqual(seven(today));
  await group.getByRole('button', { name: 'Day' }).click();
  await expect(lead(page)).toHaveText(/^Today · /);

  // From the keyboard, the switch keeps the focus across a flip (each mode has its own header).
  await group.getByRole('button', { name: 'Week' }).focus();
  await page.keyboard.press('Enter');
  await expect(focusOn(page, 'Week')).toBeFocused();
  await group.getByRole('button', { name: 'Day' }).focus();
  await page.keyboard.press(' ');
  await expect(focusOn(page, 'Day')).toBeFocused();

  // The flips replaced the entry: Back leaves focus mode for the board.
  await page.goBack();
  await expect(page).toHaveURL(/:\d+\/(#\/)?$/); // where Calendar was opened from: the board
  await expect(page.getByRole('group', { name: 'Focus' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Day' })).toBeVisible();
  await expect(nav.getByRole('link', { name: 'Horizons' })).toHaveAttribute('aria-current', 'page');

  // Deep links; Esc goes to #/.
  await page.goto('/#/calendar/week');
  await expect(focusOn(page, 'Week')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('region', { name: 'Day' })).toBeVisible();
  await page.goto('/#/calendar/xyz'); // an unknown one is Day focus, and says so
  await expect(page).toHaveURL(/#\/calendar$/);
  await expect(focusOn(page, 'Day')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/$/);

  // f follows the hash too: on, off.
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.keyboard.press('f');
  await expect(page).toHaveURL(/#\/calendar$/);
  await page.keyboard.press('f');
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('group', { name: 'Focus' })).toHaveCount(0);
});

// The board's active column is out of sight in Calendar: f goes by the mode on screen, so it leaves.
test('f in Calendar leaves, whichever column the board had active and whatever goal is selected', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  await createGoal(page, { title: 'Selected in Week focus', horizon: 'day', date: today });
  await page.reload();
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.keyboard.press('l');
  await page.keyboard.press('l'); // Month is the board's active column
  await themeTabs(page, 'Plan').getByRole('link', { name: 'Calendar' }).click();
  await expect(focusOn(page, 'Day')).toBeVisible();
  await page.keyboard.press('f');
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('group', { name: 'Focus' })).toHaveCount(0);
  await themeTabs(page, 'Plan').getByRole('link', { name: 'Calendar' }).click();
  await page.getByRole('group', { name: 'Focus' }).getByRole('button', { name: 'Week' }).click();
  await expect(focusOn(page, 'Week')).toBeVisible();
  // A day goal selected in Week focus: f still leaves rather than going to Day focus.
  await page.getByRole('list', { name: `${dow(today)} goals` }).getByText('Selected in Week focus').click();
  await page.keyboard.press('Escape'); // the click opened its details; the goal stays selected
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0);
  await page.keyboard.press('f');
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('group', { name: 'Focus' })).toHaveCount(0);
  await expect(page.getByText('Focus mode is for Day and Week')).toHaveCount(0);
  await removeGoals(page, (t) => t === 'Selected in Week focus');
});

// The board's Week column paged to another week: f shows that week, Monday to Sunday; Back into a paged Week focus
// shows the same seven days again.
test('f on a paged Week column shows that week; Back returns to a paged Week focus as it was', async ({ page }) => {
  const today = todayInLoam();
  const monday = addDays(periodStart('week', today)!, 21);
  await page.goto('/');
  await page.getByRole('region', { name: 'Week' }).waitFor();
  await page.keyboard.press('l');
  for (let i = 0; i < 3; i++) await page.keyboard.press('.');
  await page.keyboard.press('f');
  await expect(focusOn(page, 'Week')).toBeVisible();
  await expect(meta(page)).toHaveText(new RegExp(`^Week ${isoWeek(monday)} · `));
  await expect.poll(() => dayStops(page)).toEqual(seven(monday));
  await expect(page.locator('[data-stop^="day:"] h2').first()).toHaveText(/^Mon /);

  await page.getByRole('button', { name: 'Next' }).click();
  await expect.poll(() => dayStops(page)).toEqual(seven(addDays(monday, 7)));
  await page.keyboard.press('Escape');
  await expect(page.getByRole('group', { name: 'Focus' })).toHaveCount(0);
  await page.goBack();
  await expect(page).toHaveURL(/#\/calendar\/week$/);
  await expect.poll(() => dayStops(page)).toEqual(seven(addDays(monday, 7)));
  await expect(meta(page)).toHaveText(new RegExp(`^Week ${isoWeek(addDays(monday, 7))} · `));
});

// The Day's rail and grid are plain lists of buttons, as the Week's are (docs/UI.md rule 19): every goal and event
// a Tab stop with its ring, the keyboard's focus selects (an event selects nothing), and ↑ ↓ take a row's focus along. A
// block's handles resize it by keyboard too. Horizons' columns keep their listbox.
test('Day: the rail and the grid are lists of buttons, every row a Tab stop; ↑ ↓ take the focus along and resize from a handle', async ({ page, pinClock }) => {
  const at = '2027-03-10T08:00:00+01:00'; // a day no other spec plans on
  await pinClock(at);
  const day = todayInLoam(at);
  const now = new Date().toISOString();
  const cal = { source_id: 1, integration_id: 1, name: 'K704 calendar', color: null, integration: 'Fake', health: 'ok', last_success_at: now, last_error: null, tags: [], writable: false, time_block: false };
  const standup = { id: 1, source_id: 1, integration_id: 1, key: 'k704', title: 'K704 standup', all_day: false, start: `${day}T09:00:00Z`, end: `${day}T09:30:00Z`,
    location: null, url: null, busy: 'busy', status: null, series: false, description: null, tags: [], color: null, calendar: cal.name, integration: 'Fake', goal_ids: [], writable: false, fetched_at: now };
  await page.route((url) => url.pathname === '/ui/api/events', (r) => r.fulfill({ json: { events: [standup], calendars: [cal], window: { from: addDays(day, -30), to: addDays(day, 30) } } }));
  await page.goto('/#/calendar');
  for (const title of ['K704 first', 'K704 second']) await createGoal(page, { title, horizon: 'day', date: day });
  await createGoal(page, { title: 'K704 early', horizon: 'day', date: day, start_time: '09:00', end_time: '09:30' });
  await createGoal(page, { title: 'K704 late', horizon: 'day', date: day, start_time: '11:00', end_time: '12:00' });
  await createGoal(page, { title: 'K704 repeats', horizon: 'day', date: day, start_time: '22:30', end_time: '23:30', recur: { freq: 'daily', until: addDays(day, 1) } });
  await page.reload();
  await expect(focusOn(page, 'Day')).toBeVisible();
  const rail = page.getByRole('list', { name: 'Unplanned goals' });
  const grid = page.getByRole('list', { name: 'Timed goals and events' });
  const goal = (title: string) => rail.getByRole('button', { name: title, exact: true });
  const block = (title: string) => grid.getByRole('button', { name: new RegExp(title) });
  const current = page.locator('.cal [aria-current="true"]');
  await expect(block('K704 late')).toBeVisible();
  await expect(page.locator('.cal').getByRole('listbox')).toHaveCount(0);
  await expect(page.locator('.cal').getByRole('option')).toHaveCount(0);

  // Tab from the Day | Week switch passes every row in order, the rail's then the grid's in time order, each with its
  // focus ring; a goal it reaches is selected, an event leaves nothing selected; Tab never makes a subgoal.
  await page.getByRole('group', { name: 'Focus' }).getByRole('button', { name: 'Day' }).focus();
  const rows: string[] = [];
  for (let i = 0; i < 40 && rows.at(-1) !== 'K704 late'; i++) {
    await page.keyboard.press('Tab');
    const on = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement;
      if (!el.matches('.rail .name, .grid .block')) return null;
      return { title: (el.matches('.name') ? el.textContent : el.querySelector('.title')?.textContent)!, goal: !el.dataset.event,
        ring: getComputedStyle(el.matches('.name') ? el.closest('.row')! : el).outlineStyle };
    });
    if (!on?.title.startsWith('K704 ')) continue;
    rows.push(on.title);
    expect(on.ring, on.title).toBe('solid');
    if (on.goal) await expect(current).toHaveText(new RegExp(on.title));
    else await expect(current).toHaveCount(0);
  }
  expect(rows).toEqual(['K704 first', 'K704 second', 'K704 early', 'K704 standup', 'K704 late']);
  expect((await savedGoals(page)).filter((g) => g.title.startsWith('K704 ') && g.parent_id)).toEqual([]);

  // ↑ ↓ take the focus along, from the rail into the grid and past the event; from a focused event (x there does
  // nothing) they go on from its place. Enter and Space are a row's own: they open it.
  await goal('K704 second').focus();
  await page.keyboard.press('ArrowDown');
  await expect(block('K704 early')).toBeFocused();
  await expect(block('K704 early')).toHaveAttribute('aria-current', 'true');
  await page.keyboard.press('ArrowDown');
  await expect(block('K704 late')).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(block('K704 standup')).toBeFocused();
  await expect(current).toHaveCount(0);
  await page.keyboard.press('x');
  await page.keyboard.press('ArrowUp');
  await expect(block('K704 early')).toBeFocused();
  await expect(block('K704 early')).toHaveAttribute('aria-current', 'true');
  expect((await savedGoals(page)).filter((g) => g.title.startsWith('K704 ') && g.done_date)).toEqual([]);
  await page.keyboard.press('Tab'); // past early's two handles, onto the event
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await expect(block('K704 standup')).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(block('K704 late')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0);
  await block('K704 late').focus();
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('ArrowUp');
  await expect(goal('K704 second')).toBeFocused();
  await expect(goal('K704 second')).toHaveAttribute('aria-current', 'true');
  await page.keyboard.press(' ');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toBeVisible();
  await page.keyboard.press('Escape');

  // F2 renames in place; Esc or Enter ends it with the focus back on the title's button, not on the page.
  for (const key of ['Escape', 'Enter']) {
    await goal('K704 second').focus();
    await page.keyboard.press('F2');
    await expect(rail.getByLabel('Goal title')).toBeFocused();
    await page.keyboard.press(key);
    await expect(goal('K704 second'), key).toBeFocused();
  }

  // A handle resizes its block by ↑ ↓, a step at a time, and keeps the focus; the selection stays.
  const end = grid.getByRole('button', { name: 'Change end, 12:00' });
  await end.focus();
  await page.keyboard.press('ArrowDown');
  await expect(grid.getByRole('button', { name: 'Change end, 12:15' })).toBeFocused();
  await grid.getByRole('button', { name: 'Change start, 11:00' }).focus();
  await page.keyboard.press('ArrowUp');
  await expect(grid.getByRole('button', { name: 'Change start, 10:45' })).toBeFocused();
  await expect.poll(async () => { const g = await find(page, 'K704 late'); return [g?.start_time, g?.end_time]; }).toEqual(['10:45', '12:15']);
  await expect(goal('K704 second')).toHaveAttribute('aria-current', 'true');
  // A repeating goal's handle asks which occurrences first, and the prompt keeps the focus, so Enter answers it. The end
  // stops at 23:45, as a drag's does, on the quarter hours.
  await grid.getByRole('button', { name: 'Change end, 23:30' }).focus();
  await page.keyboard.press('ArrowDown');
  const scope = page.getByRole('dialog', { name: 'Change which occurrences' });
  await expect(scope.getByRole('button', { name: /This one/ })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(scope).toHaveCount(0);
  await expect(grid.getByRole('button', { name: 'Change end, 23:45' })).toBeVisible();
  await grid.getByRole('button', { name: 'Change end, 23:45' }).focus();
  await page.keyboard.press('ArrowDown'); // at the end of the day: nothing to change, nothing asked
  await expect(scope).toHaveCount(0);
  await expect(grid.getByRole('button', { name: 'Change end, 23:45' })).toBeFocused();

  // Renaming a repeating goal in the rail asks which occurrences, and the prompt keeps the focus, so Enter answers it.
  await createGoal(page, { title: 'K704 daily', horizon: 'day', date: day, recur: { freq: 'daily', until: addDays(day, 1) } });
  await page.reload();
  await goal('K704 daily').focus();
  await page.keyboard.press('F2');
  await expect(rail.getByLabel('Goal title')).toBeFocused();
  await page.keyboard.type('K704 daily renamed');
  await page.keyboard.press('Enter');
  await expect(scope.getByRole('button', { name: /This one/ })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(scope).toHaveCount(0);
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0);
  await expect(goal('K704 daily renamed')).toBeVisible();

  // Horizons is left as it was: its Day column is a listbox of options, none a Tab stop (Tab there makes a subgoal).
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('region', { name: 'Day' }).getByRole('option', { name: /K704 first/ })).toHaveAttribute('tabindex', '-1');
  await removeGoals(page, (t) => t.startsWith('K704 '));
});

test.describe('phone', () => {
  test.use({ viewport: { width: 360, height: 780 }, hasTouch: true, isMobile: true });

  test('a Calendar tab opens Day focus; the tab bar fits at 360px', async ({ page }) => {
    await page.goto('/#/'); // the board: a bare / opens a phone's first tab, Calendar by default
    const tabs = themeTabs(page, 'Plan');
    await tabs.getByRole('link', { name: 'Calendar' }).click();
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(focusOn(page, 'Day')).toBeAttached(); // in the list, folded into its strip at 360 px
    await expect(tabs.getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');
    await calendarList(page);
    await page.getByRole('group', { name: 'Focus' }).getByRole('button', { name: 'Week' }).click();
    await expect(focusOn(page, 'Week')).toBeVisible(); // the list stays open across the flip
    await expect(tabs.getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');

    // The tab, again: back to today's Day focus, in place of the entry (Back leaves Calendar).
    await tabs.getByRole('link', { name: 'Calendar' }).click();
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(focusOn(page, 'Day')).toBeAttached();
    await page.goBack();
    await expect(page.getByRole('group', { name: 'Focus' })).toHaveCount(0);
    await tabs.getByRole('link', { name: 'Calendar' }).click();
    await expect(focusOn(page, 'Day')).toBeAttached();
    await expect(calendarStrip(page)).toHaveAttribute('aria-expanded', 'false'); // leaving Calendar folded it

    // Every tab's label fits its cell, and Calendar's controls stay on the screen (in its list, the strip opening it).
    await calendarList(page);
    const clipped = await page.getByRole('navigation', { name: 'Sections' }).locator('a').evaluateAll((els) => els.filter((a) => a.scrollWidth > a.clientWidth).map((a) => a.textContent));
    expect(clipped).toEqual([]);
    for (const b of await page.locator('.navrow button').all()) {
      const box = (await b.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(360);
    }

    // The horizons along the top lead back to the board's columns.
    await page.getByRole('navigation', { name: 'Horizons' }).getByRole('button', { name: 'Month' }).click();
    await expect(page.getByRole('region', { name: 'Month' })).toBeVisible();
    await expect(tabs.getByRole('link', { name: 'Horizons' })).toHaveAttribute('aria-current', 'page');
  });

  test('↑ ↓ fold the list over Day when they reach a block in the grid, and open it on an unplanned goal', async ({ page, pinClock }) => {
    const at = '2027-02-17T09:00:00+01:00'; // a day no other spec plans on: Day holds just these two
    await pinClock(at);
    const day = todayInLoam(at);
    await page.goto('/#/calendar');
    await createGoal(page, { title: 'K685 unplanned', horizon: 'day', date: day });
    await createGoal(page, { title: 'K685 block', horizon: 'day', date: day, start_time: '10:00', end_time: '11:00' });
    await page.reload();
    await expect(focusOn(page, 'Day')).toBeAttached();
    const strip = calendarStrip(page);
    const row = page.locator('.rail .row', { hasText: 'K685 unplanned' });
    const name = row.getByRole('button', { name: 'K685 unplanned' }); // the row's button
    const block = page.locator('.grid .block', { hasText: 'K685 block' });
    await expect(block).toBeVisible();

    await calendarList(page); // the panel over the grid, which it covers on a phone
    await expect(strip).toHaveAttribute('aria-expanded', 'true');
    await page.keyboard.press('ArrowDown'); // the unplanned goal, in the list: it stays open
    await expect(name).toHaveAttribute('aria-current', 'true');
    await expect(strip).toHaveAttribute('aria-expanded', 'true');
    await expect(row).toBeInViewport();

    await page.keyboard.press('ArrowDown'); // on into the grid: the list folds, so the block shows
    await expect(block).toHaveAttribute('aria-current', 'true');
    await expect(strip).toHaveAttribute('aria-expanded', 'false');
    await expect(row).toBeHidden();
    await expect(block).toBeInViewport();

    await page.keyboard.press('ArrowUp'); // back up to the unplanned goal: the list opens on it
    await expect(name).toHaveAttribute('aria-current', 'true');
    await expect(strip).toHaveAttribute('aria-expanded', 'true');
    await expect(row).toBeInViewport();

    // With a row focused, the focus goes along: into the grid as the list folds, and back up as it opens.
    await name.focus();
    await page.keyboard.press('ArrowDown');
    await expect(block).toBeFocused();
    await expect(strip).toHaveAttribute('aria-expanded', 'false');
    await page.keyboard.press('ArrowUp');
    await expect(name).toBeFocused();
    await expect(strip).toHaveAttribute('aria-expanded', 'true');
    await removeGoals(page, (t) => t.startsWith('K685 '));
  });
});
