import type { Page, Request } from '@playwright/test';
import { expect, test } from './fixtures';
import { periodLabel } from '../src/lib/format';
import { addDays, periodStart, shift, type Horizon } from '../src/lib/periods';
import { createGoal, removeGoals, savedGoals, todayInLoam } from './helpers';

// A column moved to another period keeps the last period's rows on screen, dimmed, until the new one's arrive. Those
// rows are the old period's goals: nothing in them may be opened, ticked, renamed or dropped on meanwhile.

test.afterEach(({ page }) => removeGoals(page, (t) => t.startsWith('Stale ')));

/** Hold a column's requests for the goals of the periods `from` picks (one period, or a test of its start) until
 *  `release()`; `asked` settles once the page has asked for the first of them. */
async function hold(page: Page, horizon: Horizon, from: string | ((start: string) => boolean)) {
  let release = () => {};
  const held = new Promise<void>((ok) => (release = ok));
  const picked = typeof from === 'string' ? (start: string) => start === from : from;
  const theOne = (url: URL) => url.pathname === '/ui/api/goals' && url.searchParams.get('horizon') === horizon && picked(url.searchParams.get('from') ?? '');
  await page.route(theOne, async (route) => (await held, route.continue()));
  return { asked: page.waitForRequest((r) => theOne(new URL(r.url()))), release };
}

const centre = (box: { x: number; y: number; width: number; height: number } | null) => ({ x: box!.x + box!.width / 2, y: box!.y + box!.height / 2 });
const details = (page: Page) => page.getByRole('dialog', { name: 'Goal details' });
const pickA = (horizon: string, start: string) => `${horizon}: ${periodLabel(horizon.toLowerCase() as Horizon, start)}. Pick a period`;

// On a phone the board opens on Day focus, which shows no stale rows (it draws the store's goals for its day): there,
// the Week column, reached from the Horizons bar.
for (const [device, use, horizon] of [
  ['desktop', { viewport: { width: 1440, height: 900 } }, 'day'],
  ['phone', { viewport: { width: 360, height: 780 }, hasTouch: true, isMobile: true }, 'week'],
] as const) {
  test.describe(device, () => {
    test.use(use);

    test(`a dimmed row of the period before opens nothing and ticks nothing while the next one loads (${device})`, async ({ page }) => {
      const now = periodStart(horizon, todayInLoam())!;
      const later = shift(horizon, now, 1);
      const name = horizon === 'day' ? 'Day' : 'Week';
      await page.goto('/');
      const mine = await createGoal(page, { title: 'Stale now', horizon, date: now });
      await createGoal(page, { title: 'Stale later', horizon, date: later });
      await page.reload();
      if (device === 'phone') await page.getByRole('navigation', { name: 'Horizons' }).getByRole('button', { name }).tap();
      const column = page.getByRole('region', { name, exact: true });
      const row = column.locator(`[data-goal="${mine.id}"]`);
      await expect(row).toBeVisible();

      const next = await hold(page, horizon, later);
      if (device === 'phone') await column.getByRole('button', { name: 'Next period' }).tap();
      else await page.keyboard.press('.');
      await next.asked;
      await expect(column.getByRole('button', { name: pickA(name, later) })).toBeVisible();
      await expect(row).toBeVisible(); // this period's, dimmed: the next one's are held back

      // Where a hand would press: the mouse or a finger at the row, not a locator's click, which waits for the row to take it.
      const press = ({ x, y }: { x: number; y: number }) => (device === 'phone' ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
      await press(centre(await row.getByText('Stale now').boundingBox()));
      await expect(details(page)).toHaveCount(0);
      await press(centre(await row.getByRole('button', { name: 'Mark done' }).boundingBox()));
      await expect(details(page)).toHaveCount(0);
      await expect(column.getByRole('textbox')).toHaveCount(0); // nor a capture, from a press through to the column's space

      // n still captures, into the next period; Tab finds no goal above to nest under: the dimmed ones aren't its.
      await page.keyboard.press('n');
      await page.keyboard.type('Stale captured');
      await page.keyboard.press('Tab');
      await page.keyboard.press('Enter');
      await page.keyboard.press('Escape');
      await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Stale captured'))
        .toMatchObject({ horizon, period_start: later, parent_id: null });

      next.release();
      await page.unrouteAll({ behavior: 'wait' });
      await expect(column.getByText('Stale later')).toBeVisible();
      await expect(row).toHaveCount(0);
      await expect(details(page)).toHaveCount(0);
      await page.keyboard.press('t');
      await expect(row.getByRole('button', { name: 'Mark done' })).toBeVisible(); // not ticked, here or in loam
      expect((await savedGoals(page)).find((g) => g.id === mine.id)).toMatchObject({ title: 'Stale now', done_date: null });
    });
  });
}

test('the selected goal doesn’t follow its column to the next day: x, o and F2 then act on nothing', async ({ page }) => {
  const today = todayInLoam();
  const tomorrow = addDays(today, 1);
  await page.goto('/');
  const mine = await createGoal(page, { title: 'Stale selected', horizon: 'day', date: today });
  await createGoal(page, { title: 'Stale tomorrow', horizon: 'day', date: tomorrow });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const row = day.locator(`[data-goal="${mine.id}"]`);
  await row.click();
  await page.keyboard.press('Escape'); // a click opens the details; closed, the goal stays selected for the board's keys
  await expect(details(page)).toHaveCount(0);
  await expect(row).toHaveAttribute('aria-selected', 'true');

  // Paged with the pointer: , and . already let go of the selection, the column's › didn't.
  const next = await hold(page, 'day', tomorrow);
  await day.getByRole('button', { name: 'Next period' }).click();
  await next.asked;
  await expect(day.getByRole('button', { name: pickA('Day', tomorrow) })).toBeVisible();
  await expect(row).toBeVisible(); // dimmed, and no longer selected
  await expect(row).toHaveAttribute('aria-selected', 'false');

  for (const key of ['x', 'o', 'F2']) await page.keyboard.press(key); // done, open, rename (Enter would press the focused ›)
  await expect(details(page)).toHaveCount(0);
  await expect(day.getByRole('textbox')).toHaveCount(0);

  // A press on the dimmed row held until tomorrow has loaded: the click it makes then opens no capture either.
  const at = centre(await row.getByText('Stale selected').boundingBox());
  await page.mouse.move(at.x, at.y);
  await page.mouse.down();
  next.release();
  await page.unrouteAll({ behavior: 'wait' });
  await expect(day.getByText('Stale tomorrow')).toBeVisible();
  await expect(row).toHaveCount(0);
  await page.mouse.up();
  await expect(day.getByRole('textbox')).toHaveCount(0);
  await expect(details(page)).toHaveCount(0);
  await expect(day.getByRole('option', { selected: true })).toHaveCount(0); // cleared, not moved onto tomorrow's
  await page.keyboard.press('t');
  await expect(row.getByRole('button', { name: 'Mark done' })).toBeVisible();
  await expect(row).toHaveAttribute('aria-selected', 'false');
  expect((await savedGoals(page)).find((g) => g.id === mine.id)).toMatchObject({ title: 'Stale selected', done_date: null });
});

test('a goal dropped on a dimmed row lands in the period the column moved to, not the one before', async ({ page }) => {
  const today = todayInLoam();
  const thisMonth = periodStart('month', today)!;
  await page.goto('/');
  const anchor = await createGoal(page, { title: 'Stale this month', horizon: 'month', date: thisMonth });
  const moving = await createGoal(page, { title: 'Stale dropped', horizon: 'day', date: today });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const month = page.getByRole('region', { name: 'Month' });
  const dimmed = month.locator(`[data-goal="${anchor.id}"]`);
  await expect(dimmed).toBeVisible();

  // Hovering › with the goal pages the Month column every 600 ms, as long as it stays there. Every later month is held
  // back, so however many times it pages before the pointer is off the arrow, this month's rows stay on screen, dimmed.
  const later = await hold(page, 'month', (start) => start > thisMonth);
  await day.getByText('Stale dropped').hover();
  await page.mouse.down();
  const arrow = centre(await month.getByRole('button', { name: 'Next period' }).boundingBox());
  await page.mouse.move(arrow.x, arrow.y, { steps: 12 });
  await later.asked;
  const on = centre(await dimmed.boundingBox());
  await page.mouse.move(on.x, on.y, { steps: 6 }); // off the arrow: it pages no more
  await expect(dimmed).toBeVisible();
  const label = await month.getByRole('button', { name: /^Month: .*\. Pick a period$/ }).getAttribute('aria-label');
  const shown = [1, 2, 3, 4, 5, 6].map((n) => shift('month', thisMonth, n)).find((m) => label === pickA('Month', m));
  expect(shown, `${label}: a month after this one`).toBeTruthy();
  // The drop's save itself, rather than a poll of the server's copy: the board shows a move before the server has it, so
  // a failure says whether the move was never sent, sent and never answered, or refused, and with what.
  // staff-engineer: 10 s, well inside the test's 30, so the failure is this message and not the test's timeout.
  const isMove = (r: Request) => r.method() === 'POST' && new URL(r.url()).pathname === `/ui/api/goals/${moving.id}/move`;
  const sent = page.waitForRequest(isMove, { timeout: 10_000 }).then(() => true, () => false);
  const answered = page.waitForResponse((r) => isMove(r.request()), { timeout: 10_000 }).catch(() => null);
  await page.mouse.up();

  // Answered while the later months are still held, the column still dimmed; only then let them go. unrouteAll turns
  // Playwright's interception off, and a request that starts as it does can go unseen by waitForRequest, or stall
  // in the browser: the move, sent the moment the goal is dropped, did, 3 times in 60 under load.
  const res = await answered;
  if (!res) throw new Error((await sent) ? 'the drop sent its move, and it had no answer within 10 s' : 'the drop never sent its move');
  expect(res.status(), `the move was answered ${res.status()}: ${await res.text()}`).toBe(200);
  expect(await res.json()).toMatchObject({ horizon: 'month', period_start: shown, parent_id: null });
  later.release();
  await page.unrouteAll({ behavior: 'wait' });
  await expect(month.getByText('Stale dropped')).toBeVisible();
  await expect(dimmed).toHaveCount(0);
  expect((await savedGoals(page)).find((g) => g.id === moving.id)).toMatchObject({ horizon: 'month', period_start: shown, parent_id: null });
});
