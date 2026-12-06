// Calendar's Week (docs/UI.md, Calendar; once the timeline, then the owner's mockup): the seven days from today in the
// detail, a heading per day, and each ISO week's goals they touch in the list, under Unplanned, one flat list, each row
// saying its week; the keys' order of the blocks stays chronological, weeks and days alike. On a 360 px phone the days are one column, the list folded into
// its strip.
// The clock is pinned to a Sunday, so the seven days span two ISO weeks (19 and 20 of 2026), and the calendar is
// served as /ui/api/events would be (scroll.spec.ts does the same). The Sunday is before any spec's repeating goal
// begins (they start when made, at the real time or a later pinned one), so these days hold only this spec's goals.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { addDays } from '../src/lib/periods';
import { calendarList, calendarStrip, createGoal, focusOn, removeGoals, savedGoals } from './helpers';

const SUNDAY = '2026-05-10';
const AT = `${SUNDAY}T09:00:00+02:00`;
const DAYS = Array.from({ length: 7 }, (_, i) => addDays(SUNDAY, i));
const [WEEK_19, WEEK_20] = ['2026-05-04', '2026-05-11'];
// In the DOM: the weeks in the list, then the days in the detail.
const STOPS = [`week:${WEEK_19}`, `week:${WEEK_20}`, ...DAYS.map((d) => `day:${d}`)];
const DAY_STOPS = DAYS.map((d) => `day:${d}`);
const meta = (page: Page) => page.locator('aside.list .meta');

const stop = (page: Page, key: string) => page.locator(`[data-stop="${key}"]`);
const block = (page: Page, key: string) => stop(page, key).locator('.block');
const box = async (page: Page, key: string) => (await block(page, key).boundingBox())!;
const stopsShown = (page: Page) => page.locator('[data-stop]').evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.stop));
const find = async (page: Page, title: string) => (await savedGoals(page)).find((g) => g.title === title);

/** A connected calendar with a 07:00 call today (over by the pinned 09:00), a 10:00 standup and a 14:00 review tomorrow
 *  (Berlin summer time, UTC+2): healthy and loaded well past the seven days, unless a spec says otherwise. */
async function calendar(page: Page, { health = 'ok', to = addDays(SUNDAY, 60) } = {}) {
  const now = new Date().toISOString();
  const cal = { source_id: 1, integration_id: 1, name: 'Timeline calendar', color: null, integration: 'Fake', health, last_success_at: now, last_error: null, tags: [], writable: false, time_block: false };
  const event = (id: number, title: string, start: string, minutes: number) => ({
    id, source_id: 1, integration_id: 1, key: `tl${id}`, title, all_day: false, start, end: new Date(Date.parse(start) + minutes * 60_000).toISOString(),
    location: null, url: null, busy: 'busy', status: null, series: false, description: null, tags: [], color: null, calendar: cal.name, integration: 'Fake',
    goal_ids: [], writable: false, fetched_at: now });
  const events = [event(1, 'TL standup', `${DAYS[0]}T08:00:00Z`, 30), event(2, 'TL review', `${DAYS[1]}T12:00:00Z`, 60), event(3, 'TL early call', `${DAYS[0]}T05:00:00Z`, 30)];
  await page.route((url) => url.pathname === '/ui/api/events', (r) => r.fulfill({ json: { events, calendars: [cal], window: { from: addDays(SUNDAY, -30), to } } }));
}

async function seed(page: Page) {
  await page.goto('/');
  await createGoal(page, { title: 'TL after the standup', horizon: 'day', date: DAYS[0], start_time: '11:00', end_time: '11:30' });
  await createGoal(page, { title: 'TL before the standup', horizon: 'day', date: DAYS[0], start_time: '09:00', end_time: '09:30' });
  await createGoal(page, { title: 'TL untimed today', horizon: 'day', date: DAYS[0] });
  await createGoal(page, { title: 'TL this week', horizon: 'week', date: DAYS[0] });
  await createGoal(page, { title: 'TL next week', horizon: 'week', date: DAYS[1] });
}

test.afterEach(({ page }) => removeGoals(page, (t) => t.startsWith('TL ')));

for (const [device, use] of [
  ['desktop', { viewport: { width: 1440, height: 900 } }],
  ['phone', { viewport: { width: 360, height: 780 }, hasTouch: true, isMobile: true }],
] as const) {
  test.describe(device, () => {
    test.use(use);

    test(`seven day blocks from today, each week's goals in the list, the day in time order, no sideways scroll; the days scroll themselves (${device})`, async ({ page, pinClock }) => {
      await pinClock(AT);
      await calendar(page);
      await seed(page);
      await page.goto('/#/calendar/week');
      await expect(focusOn(page, 'Week')).toBeAttached(); // on a phone, in the folded list

      // In order: week 19 (the one ending today), then week 20, in the list; the days on from today in the detail.
      await expect.poll(() => stopsShown(page)).toEqual(STOPS);
      const today = stop(page, `day:${DAYS[0]}`);
      await expect(today.getByRole('heading', { level: 2 })).toHaveText('Today · Sun 10 May');
      await expect(today.getByRole('button', { name: 'Open Day focus on Sun 10 May' })).toHaveAttribute('aria-current', 'date');
      await expect(page.locator('[data-stop] [aria-current]')).toHaveCount(1);
      await expect(stop(page, `day:${DAYS[1]}`).getByRole('heading', { level: 2 })).toHaveText('Mon 11 May');
      await expect(meta(page)).toHaveText('Next 7 days · 10–16 May · 1 calendar'); // the faked calendar; no done count
      await calendarList(page);
      await expect(page.getByRole('button', { name: 'Previous' })).toBeVisible(); // Week pages back into the past too
      await expect(page.getByRole('heading', { name: 'Unplanned · 2' })).toBeVisible();
      // No heading, count or + per week: each row says its week. Its rows are its only buttons.
      await expect(page.locator('aside.list [data-stop]').getByRole('heading')).toHaveCount(0);
      await expect(page.locator('aside.list [data-stop]').getByRole('button')).toHaveText([/TL this week/, /TL next week/]);
      await expect(block(page, `week:${WEEK_19}`).locator('.row', { hasText: 'TL this week' })).toContainText('Week 19');
      await expect(block(page, `week:${WEEK_20}`).locator('.row', { hasText: 'TL next week' })).toContainText('Week 20');
      expect((await box(page, `week:${WEEK_19}`)).y).toBeLessThan((await box(page, `week:${WEEK_20}`)).y);
      if (device === 'phone') await calendarStrip(page).click(); // fold it again
      const tops = await Promise.all(DAY_STOPS.map(async (k) => (await box(page, k)).y));
      expect(tops).toEqual([...tops].sort((a, b) => a - b)); // top to bottom in time

      // Today: the events and timed goals in time order, then the untimed goals. An empty day says so, and is short.
      const sunday = page.getByRole('list', { name: 'Sun goals' });
      // Every row the order is read from, there first: the goals and the events load apart.
      for (const row of [/TL before the standup/, /TL standup/, /TL after the standup/, /TL untimed today/]) {
        await expect(sunday.locator('.row', { hasText: row }).first()).toBeVisible();
      }
      const order = await sunday.locator('.row').allInnerTexts();
      const at = (re: RegExp) => order.findIndex((t) => re.test(t));
      expect(at(/TL before the standup/)).toBeGreaterThanOrEqual(0);
      expect(at(/TL before the standup/)).toBeLessThan(at(/TL standup/));
      expect(at(/TL standup/)).toBeLessThan(at(/TL after the standup/));
      expect(at(/TL after the standup/)).toBeLessThan(at(/TL untimed today/));
      const empty = block(page, `day:${DAYS[2]}`);
      await expect(empty.getByText('Nothing planned')).toBeVisible();
      expect((await empty.boundingBox())!.height).toBeLessThan(100);

      // No sideways scroll, anywhere: the body clips, so ask the timeline's scroller and every block too.
      const scroller = page.locator('.scroller');
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(use.viewport.width);
      expect(await scroller.evaluate((s) => s.scrollWidth - s.clientWidth)).toBe(0);
      for (const k of device === 'phone' ? DAY_STOPS : STOPS) expect((await box(page, k)).x + (await box(page, k)).width).toBeLessThanOrEqual(use.viewport.width);
      // One column: every day starts at the same x.
      const xs = await Promise.all(DAY_STOPS.map(async (k) => (await box(page, k)).x));
      expect(new Set(xs).size).toBe(1);

      // A real wheel (desktop) or swipe (phone) takes the days to the last one: the page itself never scrolls. Plain
      // days fit a tall window, so a short one, where they don't.
      await page.setViewportSize({ width: use.viewport.width, height: 480 });
      const last = block(page, `day:${DAYS[6]}`);
      await expect(last).not.toBeInViewport();
      const s = (await scroller.boundingBox())!;
      if (device === 'desktop') {
        await page.mouse.move(s.x + s.width / 2, s.y + s.height / 2);
        for (let i = 0; i < 6; i++) await page.mouse.wheel(0, 800);
      } else {
        // A finger dragged up the screen, through the browser's input pipeline (Playwright has no swipe gesture).
        const cdp = await page.context().newCDPSession(page);
        const x = Math.round(s.x + s.width / 2);
        for (let i = 0; i < 4; i++) {
          await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y: Math.round(s.y + s.height - 20) }] });
          for (let y = s.y + s.height - 30; y > s.y + 20; y -= 15) await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: Math.round(y) }] });
          await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
        }
      }
      await expect(last).toBeInViewport({ ratio: 1 });
      expect(await page.evaluate(() => document.documentElement.scrollTop + document.body.scrollTop)).toBe(0);
      if (device === 'phone') {
        const bar = (await page.getByRole('navigation', { name: 'Sections' }).boundingBox())!;
        const end = (await last.boundingBox())!;
        expect(end.y + end.height).toBeLessThanOrEqual(bar.y); // clear of the tab bar
      }

      await page.setViewportSize(use.viewport);

      // capture and drop still work on either. A week's goal drags from the list onto a day; on a phone, where the
      // list covers the days, a day's goal onto another day.
      const add = stop(page, `day:${DAYS[6]}`).getByRole('button', { name: 'New goal on Sat 16 May' });
      if (device === 'phone') await expect(add).toHaveCSS('opacity', '1'); // no hover on a touch screen: always there
      else {
        await expect(add).toHaveCSS('opacity', '0'); // out of the way until the day is pointed at
        await block(page, `day:${DAYS[6]}`).hover();
        await expect(add).toHaveCSS('opacity', '1');
      }
      await add.click();
      await page.keyboard.type('TL captured on Saturday');
      await page.keyboard.press('Enter');
      await page.keyboard.press('Escape');
      await expect(block(page, `day:${DAYS[6]}`).getByText('TL captured on Saturday')).toBeVisible();
      await expect.poll(async () => (await find(page, 'TL captured on Saturday'))?.period_start).toBe(DAYS[6]);
      const moved = device === 'phone' ? 'TL untimed today' : 'TL next week';
      const from = device === 'phone' ? block(page, `day:${DAYS[0]}`) : block(page, `week:${WEEK_20}`);
      await from.getByText(moved).scrollIntoViewIfNeeded();
      await from.getByText(moved).hover();
      await page.mouse.down();
      await block(page, `day:${DAYS[1]}`).scrollIntoViewIfNeeded();
      const target = await box(page, `day:${DAYS[1]}`);
      await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 12 });
      await page.mouse.up();
      await expect(block(page, `day:${DAYS[1]}`).getByText(moved)).toBeVisible();
      await expect.poll(async () => (await find(page, moved))).toMatchObject({ horizon: 'day', period_start: DAYS[1] });
    });
  });
}

// A day isn't known to be empty while its calendar can't say: one that isn't syncing, or a day past the loaded window.
// Its note shows instead of "Nothing planned" (Schedule.svelte); a day with a goal or an event is unaffected.
test('an empty day under a calendar that is not syncing, or past the loaded window, shows the calendar note, not "Nothing planned"', async ({ page, pinClock }) => {
  await pinClock(AT);
  await calendar(page, { health: 'failing' });
  await seed(page);
  await page.goto('/#/calendar/week');
  await expect.poll(() => stopsShown(page)).toEqual(STOPS);
  const empty = block(page, `day:${DAYS[2]}`);
  await expect(empty.getByText(/^Fake: last synced/)).toBeVisible();
  await expect(empty.getByText('Nothing planned')).toHaveCount(0);
  await expect(block(page, `day:${DAYS[0]}`).getByText('TL untimed today')).toBeVisible();

  await page.unrouteAll();
  await calendar(page, { to: DAYS[3] }); // loaded up to Wednesday: Wednesday on is unknown
  await page.reload();
  await expect.poll(() => stopsShown(page)).toEqual(STOPS);
  await expect(block(page, `day:${DAYS[2]}`).getByText('Nothing planned')).toBeVisible(); // known, and empty
  const beyond = block(page, `day:${DAYS[4]}`);
  await expect(beyond.getByText('Calendar loaded until Wed 13 May')).toBeVisible();
  await expect(beyond.getByText('Nothing planned')).toHaveCount(0);
});

test('at 1440 px the weeks sit in the list and the days beside it, and the tab order goes through every row in order', async ({ page, pinClock }) => {
  await pinClock(AT);
  await calendar(page);
  await seed(page);
  await page.goto('/#/calendar/week');
  await expect.poll(() => stopsShown(page)).toEqual(STOPS);
  const list = (await page.locator('aside.list').boundingBox())!;
  for (const k of STOPS) {
    const b = await box(page, k);
    if (k.startsWith('week:')) expect(b.x + b.width, k).toBeLessThanOrEqual(list.x + list.width);
    else expect(b.x, k).toBeGreaterThan(list.x + list.width);
  }
  // The tips along the top say what ← → do here; the board's columns keep their own word.
  await expect(page.locator('.tips')).toContainText('blocks');
  await expect(page.locator('.tips')).not.toContainText('columns');

  // Every list is a plain list of buttons (docs/UI.md rule 19), never a listbox of options beside buttons: each
  // row, goal or event, is a Tab stop. Tab from the Day | Week switch passes through the weeks' goals in the list, then
  // each day's rows, in order, each row showing its focus ring (WCAG 2.4.7). A goal the keyboard focuses is selected,
  // and Tab goes on from it: in the Calendar it never makes a subgoal.
  await expect(page.locator('.cal').getByRole('listbox')).toHaveCount(0);
  await expect(page.locator('.cal').getByRole('option')).toHaveCount(0);
  await page.getByRole('group', { name: 'Focus' }).getByRole('button', { name: 'Week' }).focus();
  const passed: string[] = [];
  const rows: string[] = []; // the rows passed, each showing its focus ring
  const onRow = page.locator('.row:focus');
  for (let i = 0; i < 80 && passed.at(-1) !== `day:${DAYS[6]}`; i++) {
    const at = await page.evaluate(() => (document.activeElement?.closest('[data-stop]') as HTMLElement | null)?.dataset.stop ?? null);
    if (at && passed.at(-1) !== at) passed.push(at);
    if (await onRow.count()) {
      await expect(onRow).toHaveCSS('outline-style', 'solid');
      if (await onRow.getAttribute('data-goal')) await expect(onRow).toHaveAttribute('aria-current', 'true');
      rows.push((await onRow.locator('.title').textContent())!);
    }
    await page.keyboard.press('Tab');
  }
  expect(passed).toEqual(STOPS);
  expect(rows).toEqual(['TL this week', 'TL next week', 'TL early call', 'TL before the standup', 'TL standup', 'TL after the standup',
    'TL untimed today', 'TL review']);
  expect((await savedGoals(page)).filter((g) => g.title.startsWith('TL ') && g.parent_id)).toEqual([]);

  // From the page, nothing focused in a list, the keys move the selection alone, as on the board: ↑ ↓ select, Enter opens
  // the selected goal's details (no inline rename in these rows), x marks it done. A done goal and an event that is over
  // read dimmed, in the same ink; the rest don't.
  const row = (title: string) => block(page, `day:${DAYS[0]}`).locator('.row', { hasText: title });
  const ink = (title: string) => row(title).locator('.title').evaluate((el) => getComputedStyle(el).color);
  await page.getByRole('heading', { name: 'Calendar', level: 1 }).click();
  // The last row Tab reached, tomorrow's event, left nothing selected: ↑ from tomorrow goes to the goal before it on the
  // timeline, week 20's, then today's last, and up to today's first.
  for (let i = 0; i < 4; i++) await page.keyboard.press('ArrowUp');
  await expect(row('TL before the standup')).toHaveAttribute('aria-current', 'true');
  await expect(row('TL before the standup')).not.toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0);
  await page.keyboard.press('x');
  await expect(row('TL before the standup')).toHaveClass(/done/);
  await expect.poll(async () => (await find(page, 'TL before the standup'))?.done_date).toBe(DAYS[0]);
  await expect(row('TL early call')).toHaveClass(/past/);
  await page.keyboard.press('ArrowDown'); // off the done row: selected, it reads a step darker on the tint
  await expect(row('TL after the standup')).toHaveAttribute('aria-current', 'true');
  await page.mouse.move(0, 0); // no hover tint on what's read
  const dim = await ink('TL early call');
  expect(await ink('TL before the standup')).toBe(dim);
  for (const plain of ['TL standup', 'TL after the standup']) expect(await ink(plain), plain).not.toBe(dim);

  // With a row focused, the focus goes with the selection, so a screen reader reads what the keys act on: Tab from an
  // event onto the goal after it selects that goal, ↑ takes the selection and the focus up past the event to the goal
  // before it, x marks that one not done, and Space, as a button's, opens it.
  await row('TL standup').focus();
  await page.keyboard.press('Tab');
  await expect(row('TL after the standup')).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(row('TL before the standup')).toBeFocused();
  await expect(row('TL before the standup')).toHaveAttribute('aria-current', 'true');
  await expect(row('TL after the standup')).not.toHaveAttribute('aria-current');
  await page.keyboard.press('x');
  await expect(row('TL before the standup')).not.toHaveClass(/done/);
  await expect.poll(async () => (await find(page, 'TL before the standup'))?.done_date).toBeNull();
  await page.keyboard.press(' ');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0);

  // An event the keyboard focuses leaves no goal selected: x there changes nothing out of sight, and ↓ goes on from the
  // event's own place, to the goal right below it, not past it from the goal selected before.
  await row('TL after the standup').focus();
  await page.keyboard.press('Shift+Tab');
  await expect(row('TL standup')).toBeFocused();
  await expect(page.locator('.row[aria-current]')).toHaveCount(0);
  await page.keyboard.press('x');
  await expect(page.locator('.row.done')).toHaveCount(0);
  await expect.poll(async () => (await savedGoals(page)).filter((g) => g.title.startsWith('TL ') && g.done_date)).toEqual([]);
  await page.keyboard.press('ArrowDown');
  await expect(row('TL after the standup')).toBeFocused();
  await expect(row('TL after the standup')).toHaveAttribute('aria-current', 'true');

  // Ctrl/Cmd-click builds a multi-selection, as in the board's columns: both rows picked, the selection bar up.
  for (const [key, title] of [[`week:${WEEK_19}`, 'TL this week'], [`week:${WEEK_20}`, 'TL next week']] as const)
    await block(page, key).locator('.row', { hasText: title }).click({ modifiers: ['ControlOrMeta'] });
  for (const [key, title] of [[`week:${WEEK_19}`, 'TL this week'], [`week:${WEEK_20}`, 'TL next week']] as const)
    await expect(block(page, key).locator('.row', { hasText: title })).toHaveClass(/picked/);
  await expect(page.getByRole('toolbar', { name: /goals selected$/ })).toBeVisible();
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0); // a pick, not an open
});

// A day's goal goes back to Unplanned by a drop on its week, an empty week too: it keeps a row's height to drop on.
test('a day goal dropped on a week with no goals goes back to that week', async ({ page, pinClock }) => {
  await pinClock(AT);
  await page.goto('/');
  await createGoal(page, { title: 'TL back to the week', horizon: 'day', date: DAYS[1] });
  await page.goto('/#/calendar/week');
  await expect.poll(() => stopsShown(page)).toEqual(STOPS);
  await expect(page.getByRole('heading', { name: 'Unplanned · 0' })).toBeVisible();
  const week = await box(page, `week:${WEEK_20}`);
  expect(week.height).toBeGreaterThanOrEqual(28);
  await block(page, `day:${DAYS[1]}`).getByText('TL back to the week').hover();
  await page.mouse.down();
  await page.mouse.move(week.x + week.width / 2, week.y + week.height / 2, { steps: 12 });
  await page.mouse.up();
  await expect(block(page, `week:${WEEK_20}`).getByText('TL back to the week')).toBeVisible();
  await expect.poll(async () => (await find(page, 'TL back to the week'))).toMatchObject({ horizon: 'week', period_start: WEEK_20 });
});

// Every flow once with motion and once with prefers-reduced-motion: with it, nothing animates at all; without it, a
// block fades in the first time it is shown and paging back to it doesn't replay that.
for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  test(`capture on the third day, drag today → tomorrow, page and t, ← → ↑ ↓, a marker opens Day focus (motion: ${reducedMotion})`, async ({ page, pinClock }) => {
    await page.emulateMedia({ reducedMotion });
    await pinClock(AT);
    await seed(page);
    await createGoal(page, { title: 'TL drag me', horizon: 'day', date: DAYS[0] });
    // Every transition or animation that starts in the timeline, from the first paint (a reload after the init script).
    await page.addInitScript(() => {
      const w = window as unknown as { motion: string[] };
      w.motion = [];
      for (const type of ['transitionrun', 'animationstart'])
        document.addEventListener(type, (e) => {
          const s = (e.target as Element).closest?.('[data-stop]') as HTMLElement | null;
          if (s) w.motion.push(`${type} ${s.dataset.stop}${s === e.target ? '' : ' inside'}`); // a block's own fade, or anything in it
        }, true);
      // and every block set to wait for its fade, which app.css's zeroed durations under reduce would otherwise hide
      new MutationObserver((records) => records.forEach((r) => {
        const el = r.target as HTMLElement;
        if (el.dataset.reveal) w.motion.push(`waiting ${el.dataset.stop}`);
      })).observe(document, { subtree: true, attributes: true, attributeFilter: ['data-reveal'] });
    });
    await page.goto('/#/calendar/week');
    await page.reload();
    await expect.poll(() => stopsShown(page)).toEqual(STOPS);
    const motion = () => page.evaluate(() => (window as unknown as { motion: string[] }).motion.splice(0));
    if (reducedMotion === 'reduce') {
      await page.waitForTimeout(400);
      expect(await motion()).toEqual([]);
      await expect(page.locator('[data-reveal]')).toHaveCount(0); // not even waiting to fade
      expect(await page.evaluate(() => document.getAnimations().filter((a) => ((a.effect as KeyframeEffect | null)?.target as Element | null)?.closest('.scroller')).length)).toBe(0);
    } else await expect.poll(async () => (await motion()).some((m) => m === `transitionrun day:${DAYS[0]}`), { timeout: 3000 }).toBe(true);

    // Capture on the third day with its +.
    await stop(page, `day:${DAYS[2]}`).getByRole('button', { name: 'New goal on Tue 12 May' }).click();
    await page.keyboard.type('TL captured on Tuesday');
    await page.keyboard.press('Enter');
    await page.keyboard.press('Escape');
    await expect(block(page, `day:${DAYS[2]}`).getByText('TL captured on Tuesday')).toBeVisible();
    await expect.poll(async () => (await find(page, 'TL captured on Tuesday'))).toMatchObject({ horizon: 'day', period_start: DAYS[2] });

    // Drag a goal from today's block to tomorrow's.
    await block(page, `day:${DAYS[0]}`).getByText('TL drag me').hover();
    await page.mouse.down();
    const tomorrow = await box(page, `day:${DAYS[1]}`);
    await page.mouse.move(tomorrow.x + tomorrow.width / 2, tomorrow.y + tomorrow.height / 2, { steps: 12 });
    await page.mouse.up();
    await expect(block(page, `day:${DAYS[1]}`).getByText('TL drag me')).toBeVisible();
    await expect.poll(async () => (await find(page, 'TL drag me'))?.period_start).toBe(DAYS[1]);
    await expect(block(page, `day:${DAYS[0]}`).getByText('TL drag me')).toHaveCount(0);

    // ← → move between blocks, the week blocks included; the focused block's first goal is selected.
    const selected = page.locator('.row[data-goal][aria-current="true"]');
    const ids = (key: string) => block(page, key).locator('.row[data-goal]').evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.goal!));
    const [todays, mine] = [await ids(`day:${DAYS[0]}`), await find(page, 'TL next week')];
    await page.getByRole('heading', { name: 'Calendar', level: 1 }).click(); // the keyboard on the page, nothing in a field
    await page.keyboard.press('ArrowLeft'); // from today to week 19
    await expect(block(page, `week:${WEEK_19}`)).toHaveClass(/focused/);
    await expect(selected).toHaveText(/TL this week/);
    await page.keyboard.press('ArrowRight'); // back to today
    await expect(block(page, `day:${DAYS[0]}`)).toHaveClass(/focused/);
    await expect(selected).toHaveAttribute('data-goal', todays[0]);
    await page.keyboard.press('ArrowRight'); // week 20
    await expect(block(page, `week:${WEEK_20}`)).toHaveClass(/focused/);
    await expect(selected).toHaveAttribute('data-goal', mine!.id);
    await page.keyboard.press('ArrowRight');
    await expect(block(page, `day:${DAYS[1]}`)).toHaveClass(/focused/);
    await expect(selected).toHaveText(/TL drag me/);
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowRight'); // Wednesday, the focused block scrolled into view
    await expect(block(page, `day:${DAYS[3]}`)).toHaveClass(/focused/);
    await expect(block(page, `day:${DAYS[3]}`)).toBeInViewport();
    await expect(selected).toHaveCount(0); // an empty day: nothing to select

    // ↑ ↓ within a block, then on into the next block with goals: up from empty Wednesday lands on Tuesday's.
    await page.keyboard.press('ArrowUp');
    await expect(selected).toHaveText(/TL captured on Tuesday/);
    await expect(block(page, `day:${DAYS[2]}`)).toHaveClass(/focused/);
    await page.keyboard.press('ArrowUp'); // across into Monday
    await expect(selected).toHaveText(/TL drag me/);
    await page.keyboard.press('k'); // into week 20
    await expect(block(page, `week:${WEEK_20}`)).toHaveClass(/focused/);
    await expect(selected).toHaveAttribute('data-goal', mine!.id);
    await page.keyboard.press('k'); // into today, its last goal, then up within it
    await expect(block(page, `day:${DAYS[0]}`)).toHaveClass(/focused/);
    await expect(selected).toHaveAttribute('data-goal', todays.at(-1)!);
    await page.keyboard.press('ArrowUp');
    await expect(selected).toHaveAttribute('data-goal', todays.at(-2)!);
    await page.keyboard.press('j');
    await page.keyboard.press('ArrowDown'); // down out of today into week 20
    await expect(selected).toHaveAttribute('data-goal', mine!.id);
    await expect(block(page, `week:${WEEK_20}`)).toHaveClass(/focused/);

    // The focused block scrolls into view: from the top, → on to Saturday, an empty day nothing else would scroll to. In a
    // window short enough that the seven days don't fit.
    await page.setViewportSize({ width: 1440, height: 480 });
    const scroller = page.locator('.scroller');
    const scrollTop = () => scroller.evaluate((el) => el.scrollTop);
    await scroller.evaluate((el) => el.scrollTo({ top: 0 }));
    for (let i = 0; i < 6; i++) await page.keyboard.press('ArrowRight'); // week 20 → Saturday
    await expect(block(page, `day:${DAYS[6]}`)).toHaveClass(/focused/);
    await expect(block(page, `day:${DAYS[6]}`)).toBeInViewport();
    expect(await scrollTop()).toBeGreaterThan(0);
    await page.setViewportSize({ width: 1440, height: 900 });

    // Page forward and back by seven days; t brings it back to today. A new page starts at its top, on its first day
    // (or today), not where the last one was scrolled to. Blocks already shown don't fade in again.
    await page.keyboard.press('.');
    await expect.poll(() => stopsShown(page)).toEqual([`week:${WEEK_20}`, `week:${addDays(WEEK_20, 7)}`, ...DAYS.map((d) => `day:${addDays(d, 7)}`)]);
    await expect(meta(page)).toHaveText(/^17–23 May · Sun–Sat/);
    await expect(block(page, `day:${addDays(SUNDAY, 7)}`)).toHaveClass(/focused/);
    await expect.poll(scrollTop).toBe(0);
    if (reducedMotion === 'reduce') {
      expect(await motion()).toEqual([]);
      await expect(page.locator('[data-reveal]')).toHaveCount(0);
    } else await motion();
    await page.keyboard.press(',');
    await expect.poll(() => stopsShown(page)).toEqual(STOPS);
    await expect(meta(page)).toHaveText(/^Next 7 days · /);
    await page.waitForTimeout(400);
    expect((await motion()).filter((m) => m === `transitionrun day:${DAYS[0]}`)).toEqual([]); // today was shown: no replay
    if (reducedMotion === 'reduce') {
      expect(await motion()).toEqual([]);
      await expect(page.locator('[data-reveal]')).toHaveCount(0);
    }
    await page.getByRole('button', { name: 'Next', exact: true }).click(); // not "TL next week", a row in the list
    await expect.poll(() => stopsShown(page).then((s) => s.find((k) => k?.startsWith('day:')))).toBe(`day:${addDays(SUNDAY, 7)}`);
    await scroller.evaluate((el) => el.scrollTo({ top: el.scrollHeight }));
    await page.getByRole('heading', { name: 'Calendar', level: 1 }).click();
    await page.keyboard.press('t');
    await expect.poll(() => stopsShown(page)).toEqual(STOPS);
    await expect(block(page, `day:${DAYS[0]}`)).toHaveClass(/focused/);
    await expect.poll(scrollTop).toBe(0);
    if (reducedMotion === 'reduce') {
      expect(await motion()).toEqual([]);
      await expect(page.locator('[data-reveal]')).toHaveCount(0);
    }

    // A day's heading opens Day on that day.
    await stop(page, `day:${DAYS[3]}`).getByRole('button', { name: 'Open Day focus on Wed 13 May' }).click();
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(focusOn(page, 'Day')).toBeVisible();
    await expect(page.locator('.allday .date')).toHaveText('Wed 13 May');
  });
}
