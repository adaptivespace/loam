// A column scrolls as one, across its events band and its list, under a header that stays.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { addDays } from '../src/lib/periods';
import { createGoal, removeGoals, todayInLoam } from './helpers';

test.afterEach(({ page }) => removeGoals(page, (t) => t.startsWith('Scroll ')));

/** A calendar with twenty meetings today, so the Day column's events band is long. */
async function longDay(page: Page, today: string) {
  const now = new Date().toISOString();
  const calendar = { source_id: 1, integration_id: 1, name: 'Scroll calendar', color: null, integration: 'Fake', health: 'ok', last_success_at: now, last_error: null, tags: [], writable: false, time_block: false };
  const events = Array.from({ length: 20 }, (_, i) => {
    const start = Date.parse(`${today}T08:00:00Z`) + i * 20 * 60_000;
    return { id: i + 1, source_id: 1, integration_id: 1, key: `k${i}`, title: `Scroll meeting ${i}`, all_day: false, start: new Date(start).toISOString(), end: new Date(start + 15 * 60_000).toISOString(),
      location: null, url: null, busy: 'busy', status: null, series: false, description: null, tags: [], color: null, calendar: calendar.name, integration: 'Fake', goal_ids: [], writable: false, fetched_at: now };
  });
  await page.route((url) => url.pathname === '/ui/api/events', (r) => r.fulfill({ json: { events, calendars: [calendar], window: { from: addDays(today, -30), to: addDays(today, 60) } } }));
}

const box = async (l: Locator) => (await l.boundingBox())!;

/** The column's elements that scroll, and what each holds. */
const scrollers = (col: Locator) => col.evaluate((el) => [el, ...el.querySelectorAll('*')]
  .filter((e) => ['auto', 'scroll'].includes(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight)
  .map((e) => ({ header: !!e.querySelector('header'), band: !!e.querySelector('.band'), list: !!e.querySelector('[role=listbox]') })));

test('desktop: the Day column scrolls as one under its header; drag, keys and capture still reach the list; a phone scrolls the same way', async ({ page }) => {
  const today = todayInLoam();
  await longDay(page, today);
  await page.goto('/');
  await createGoal(page, { title: 'Scroll timed', horizon: 'day', date: today, start_time: '23:00', end_time: '23:30' });
  for (let i = 0; i < 25; i++) await createGoal(page, { title: `Scroll goal ${i}`, horizon: 'day', date: today });
  await page.reload();
  const day = page.getByRole('region', { name: 'Day' });
  const week = page.getByRole('region', { name: 'Week' });
  const firstMeeting = day.getByRole('region', { name: /^Schedule for/ }).getByText('Scroll meeting 0');
  const rows = day.getByRole('listbox').locator('.row[data-goal]', { hasText: 'Scroll goal' });
  await expect(rows).toHaveCount(25);
  await expect(firstMeeting).toBeInViewport();

  // One scrollbar, holding the band and the list, not the header.
  expect(await scrollers(day)).toEqual([{ header: false, band: true, list: true }]);
  const header = day.locator('header');
  const headerTop = (await header.boundingBox())!.y;

  // k selects the last goal and scrolls it into view: the band has scrolled away, the header stayed.
  await page.keyboard.press('k');
  await expect(rows.last()).toBeInViewport();
  await expect(firstMeeting).not.toBeInViewport();
  await expect(header).toBeInViewport();
  expect((await header.boundingBox())!.y).toBe(headerTop);
  // Back up through the list into the band: the timed goal comes into view again, not hidden under the header.
  const timed = day.locator('.band .row[data-goal]', { hasText: 'Scroll timed' });
  for (let i = 0; i < 60 && (await timed.getAttribute('aria-selected')) !== 'true'; i++) await page.keyboard.press('k'); // other specs' goals may sit in between
  await expect(timed).toHaveAttribute('aria-selected', 'true');
  await expect(timed).toBeInViewport();
  const head = (await header.boundingBox())!;
  expect((await timed.boundingBox())!.y).toBeGreaterThanOrEqual(head.y + head.height - 1);

  // n: the capture at the end of the list scrolls into view.
  await page.keyboard.press('n');
  await expect(day.getByLabel('New goal')).toBeFocused();
  await expect(day.getByLabel('New goal')).toBeInViewport();
  await page.keyboard.press('Escape');

  // A drag held near the column's bottom scrolls it (the browser's own autoscroll, on the one scroller), left of the
  // nav pill, which would page the column. Let go over the header, which is no drop target: nothing moves.
  const sc = day.locator('.scroll'), b = (await sc.boundingBox())!;
  await rows.first().scrollIntoViewIfNeeded();
  await rows.first().hover();
  const from = await sc.evaluate((s) => s.scrollTop);
  await page.mouse.down();
  await page.mouse.move(b.x + 30, b.y + b.height / 2, { steps: 8 });
  await expect.poll(async () => { await page.mouse.move(b.x + 30, b.y + b.height - 4); return sc.evaluate((s) => s.scrollTop); }).toBeGreaterThan(from);
  const top = await box(header);
  await page.mouse.move(top.x + 30, top.y + top.height / 2, { steps: 4 });
  await page.mouse.up();
  await expect(page.locator('.col.drag')).toHaveCount(0);

  // A short list still fills the column, so the empty space below it is a drop target and a click target down to
  // the bottom; a goal dragged from the scrolled Day column lands there.
  const list = (await week.getByRole('listbox').boundingBox())!, col = (await week.boundingBox())!;
  expect(Math.abs(list.y + list.height - (col.y + col.height))).toBeLessThanOrEqual(1);
  await rows.last().scrollIntoViewIfNeeded();
  await rows.last().hover();
  await page.mouse.down();
  await page.mouse.move(list.x + list.width / 2, list.y + list.height - 80, { steps: 12 });
  await page.mouse.up();
  await expect(week.getByText('Scroll goal 24')).toBeVisible();

  // A phone scrolls the same way, under the header: nothing overlaps it, the column ends above the tab bar, the
  // selection bar floats over the list only, and the page never scrolls sideways.
  for (const width of [360, 390]) {
    await page.setViewportSize({ width, height: 800 });
    await page.getByRole('navigation', { name: 'Horizons' }).getByRole('button', { name: 'Day' }).click();
    await expect.poll(() => scrollers(day)).toEqual([{ header: false, band: true, list: true }]);
    await page.keyboard.press('k');
    await page.keyboard.press('Shift+ArrowUp');
    const selection = page.getByRole('toolbar', { name: /goals selected/ });
    await expect(selection).toBeVisible();
    await expect(rows.last()).toBeInViewport();
    await expect(header).toBeInViewport({ ratio: 1 });
    const [bar, head, scroll, tabs, sel] = await Promise.all([page.getByRole('navigation', { name: 'Horizons' }), header, day.locator('.scroll'),
      page.getByRole('navigation', { name: 'Sections' }), selection].map(box));
    expect(bar.y + bar.height).toBeLessThanOrEqual(head.y + 0.5);
    expect(head.y + head.height).toBeLessThanOrEqual(scroll.y + 0.5);
    expect(scroll.y + scroll.height).toBeLessThanOrEqual(tabs.y + 0.5);
    expect(sel.y).toBeGreaterThan(head.y + head.height);
    expect(sel.y + sel.height).toBeLessThanOrEqual(tabs.y);
    expect(await day.locator('.scroll').evaluate((s) => s.scrollWidth - s.clientWidth)).toBe(0); // the body clips, so ask the scroller
    await page.keyboard.press('Escape');
    await expect(selection).toHaveCount(0);
  }
});
