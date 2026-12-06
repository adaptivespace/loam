// The outbox (ADR 0057): offline, ticks and captures are kept on the device, shown as made across a reload with
// "N changes waiting", and reach the server once the connection returns, with the day of the tick as their done date. A
// write the server refuses (a tick on a goal deleted meanwhile) waits in "Couldn't sync", with its title, until it's
// discarded. Everything else that writes is disabled offline.
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { createGoal, removeGoals, savedGoals, todayInLoam, writeHeaders } from './helpers';

test.use({ serviceWorkers: 'allow' }); // the shell comes from the worker's cache on an offline reload (playwright.config.ts)

const TITLE = 'Outbox';

/** When the offline view was last kept whole (ADR 0055): the board opens on it offline. */
const synced = (page: Page) => page.evaluate(() => new Promise<number | null>((ok) => {
  const req = indexedDB.open('loam-offline');
  req.onerror = () => ok(null);
  req.onsuccess = () => {
    const db = req.result;
    try {
      const get = db.transaction('meta').objectStore('meta').get('synced');
      get.onsuccess = () => ok(get.result ?? null);
      get.onerror = () => ok(null);
    } catch {
      ok(null);
    } finally {
      db.close();
    }
  };
}));

/** Open the board online, and wait until it would open offline: the window kept, the service worker's shell cached. */
async function ready(page: Page) {
  await page.goto('/#/');
  await expect.poll(() => synced(page), { timeout: 15_000 }).not.toBeNull();
  await page.evaluate(() => navigator.serviceWorker.ready);
}

/** How many writes the outbox keeps in IndexedDB. */
const onDisk = (page: Page) => page.evaluate(() => new Promise<number>((ok) => {
  const req = indexedDB.open('loam-offline');
  req.onsuccess = () => {
    const count = req.result.transaction('outbox').objectStore('outbox').count();
    count.onsuccess = () => {
      req.result.close();
      ok(count.result);
    };
  };
}));

/** The banner: a polite live region at the top (App.svelte), not a role=status, which is the toasts'. */
const banner = (page: Page) => page.locator('.offline').filter({ hasText: /Offline|Syncing|waiting|Couldn’t sync/ });

/** Series to end after a test: deleting each of their occurrences one by one would take minutes. */
let series: string[] = [];

test.afterEach(async ({ page, context }) => {
  await context.setOffline(false);
  const headers = await writeHeaders(page);
  for (const id of series.splice(0)) await page.request.delete(`/ui/api/goals/${encodeURIComponent(id)}?apply=following`, { headers });
  await removeGoals(page, (t) => t.startsWith(TITLE) && t !== `${TITLE} daily`);
});

test('offline, 3 ticks and 2 captures survive a reload, and reach the server when the connection returns', async ({ page, context }) => {
  const today = todayInLoam();
  const first = await createGoal(page, { title: `${TITLE} first`, horizon: 'day', date: today });
  const second = await createGoal(page, { title: `${TITLE} second`, horizon: 'day', date: today });
  const daily = await createGoal(page, { title: `${TITLE} daily`, horizon: 'day', date: today, recur: { freq: 'daily' } });
  series.push(daily.id);
  const parent = await createGoal(page, { title: `${TITLE} parent`, horizon: 'day', date: today });
  await ready(page);
  const day = page.getByRole('region', { name: 'Day' });
  const row = (id: string) => day.locator(`[data-goal="${id}"]`);

  await context.setOffline(true);
  for (const g of [first, second, daily]) await row(g.id).getByRole('button', { name: 'Mark done' }).click();
  // A capture with its time read from the title, as online, and a subgoal (Shift+N on the selected goal).
  await row(second.id).click();
  await page.keyboard.press('Escape'); // the click opened the details
  await page.keyboard.press('n');
  await page.keyboard.type(`${TITLE} captured 9:30`);
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await row(parent.id).click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Shift+N');
  await page.keyboard.type(`${TITLE} step`);
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect(banner(page)).toHaveText(/^Offline · 5 changes waiting · last synced \d\d:\d\d$/);

  // Anything else that writes waits for the connection, and says so: a goal the server has takes a tick and subgoals only.
  await row(first.id).hover();
  await row(first.id).getByRole('button', { name: 'Actions' }).click();
  const menu = page.getByRole('menu', { name: `Actions for ${TITLE} first` });
  await expect(menu.getByRole('menuitem', { name: /Delete/ })).toBeDisabled();
  await expect(menu.getByRole('menuitem', { name: /Reschedule/ })).toBeDisabled();
  await expect(menu.getByRole('menuitem', { name: /Add subgoal/ })).toBeEnabled();
  await page.keyboard.press('Escape');

  await page.reload();
  await expect(banner(page)).toHaveText(/^Offline · 5 changes waiting · last synced \d\d:\d\d$/);
  for (const g of [first, second, daily]) await expect(row(g.id).getByRole('button', { name: 'Mark not done' })).toBeVisible();
  await expect(day.getByText(`${TITLE} captured`)).toBeVisible();
  await expect(day.getByText(`${TITLE} step`)).toBeVisible();
  expect((await savedGoals(page)).filter((g) => g.title.startsWith(TITLE) && g.done_date)).toEqual([]); // nothing sent yet

  await context.setOffline(false);
  // Within 30 s: at once here, as the connection's return sends what waits. The last one sent is the subgoal.
  const done = async (id: string) => (await (await page.request.get(`/ui/api/goals/${encodeURIComponent(id)}`)).json()).done_date;
  const step = async () => (await savedGoals(page)).find((g) => g.title === `${TITLE} step`);
  await expect.poll(step, { timeout: 30_000 }).toMatchObject({ parent_id: parent.id });
  expect(await done(first.id)).toBe(today);
  expect(await done(second.id)).toBe(today);
  expect(await done(daily.id)).toBe(today); // the occurrence, not the series
  expect((await savedGoals(page)).find((g) => g.title === `${TITLE} captured`)).toMatchObject({ horizon: 'day', period_start: today, start_time: '09:30' });
  await expect(banner(page)).toHaveCount(0);
  await expect(row(daily.id).getByRole('button', { name: 'Mark not done' })).toBeVisible(); // the server's copy now
});

// Week's rows and Day's blocks aren't GoalRows: they show a waiting change the same way (app.css's .waiting).
test('a tick made offline in Week shows its row waiting, to the eye and to a screen reader, until it reaches the server', async ({ page, context }) => {
  const today = todayInLoam();
  const g = await createGoal(page, { title: `${TITLE} in week`, horizon: 'day', date: today });
  await ready(page);
  await page.goto('/#/calendar/week');
  const row = page.locator(`[data-stop="day:${today}"] [data-goal="${g.id}"]`);
  await expect(row).toBeVisible();

  await context.setOffline(true);
  await row.click();
  await page.keyboard.press('Escape'); // the click opened the details
  await page.keyboard.press('x');
  await expect(row).toHaveClass(/done/);
  await expect(row).toHaveClass(/waiting/);
  await expect(row.locator('.sr-only', { hasText: 'Waiting to sync' })).toHaveText('Waiting to sync:');
  await expect(row).toHaveAccessibleName(/^Waiting to sync: .*, done/); // a screen reader hears both: waiting, and done
  await expect.poll(() => onDisk(page)).toBe(1);

  await context.setOffline(false);
  await expect(row).not.toHaveClass(/waiting/);
  await expect.poll(async () => (await (await page.request.get(`/ui/api/goals/${encodeURIComponent(g.id)}`)).json()).done_date).toBe(today);
});

test('Background Sync: the service worker sends a tick made offline, with loam closed', async ({ page, context }) => {
  const today = todayInLoam();
  const g = await createGoal(page, { title: `${TITLE} in the background`, horizon: 'day', date: today });
  const app = await context.newPage(); // loam, in a tab of its own: `page` stays on about:blank, for the test's requests
  await ready(app);
  await context.setOffline(true);
  await app.getByRole('region', { name: 'Day' }).locator(`[data-goal="${g.id}"]`).getByRole('button', { name: 'Mark done' }).click();
  await expect(banner(app)).toHaveText(/^Offline · 1 change waiting/);
  await expect.poll(() => onDisk(app)).toBe(1); // kept, not only listed
  await app.close(); // loam closed; its worker stays

  await context.setOffline(false);
  // staff-engineer: the browser's own `sync` event can't be had here: Chromium turns Background Sync off in a context that
  // isn't a saved profile (Playwright's), and DevTools' dispatchSyncEvent goes through it. So the test runs the worker's
  // sync handler itself (replay, public/sw.js), in the real worker: its IndexedDB, Web Lock, session cookie and Origin.
  // The page's registration, and the browser firing it, are the manual phone check's.
  const [worker] = context.serviceWorkers();
  await worker.evaluate(() => (globalThis as unknown as { replay: () => Promise<void> }).replay());
  expect((await (await page.request.get(`/ui/api/goals/${g.id}`)).json()).done_date).toBe(today);
});

test('a tick on a goal deleted on the server meanwhile waits in “Couldn’t sync” with its title, until it’s discarded', async ({ page, context }) => {
  const today = todayInLoam();
  const doomed = await createGoal(page, { title: `${TITLE} doomed`, horizon: 'day', date: today });
  await ready(page);
  const day = page.getByRole('region', { name: 'Day' });

  await context.setOffline(true);
  await day.locator(`[data-goal="${doomed.id}"]`).getByRole('button', { name: 'Mark done' }).click();
  await expect(banner(page)).toHaveText(/^Offline · 1 change waiting/);
  // An agent deletes it while the phone is offline (the test's own requests aren't the page's: they still go).
  expect((await page.request.delete(`/ui/api/goals/${doomed.id}`, { headers: await writeHeaders(page) })).ok()).toBe(true);

  await context.setOffline(false);
  const unsynced = banner(page).getByRole('button', { name: 'Couldn’t sync (1)' });
  await expect(unsynced).toBeVisible({ timeout: 30_000 });
  await unsynced.click();
  const list = page.getByRole('dialog', { name: 'Couldn’t sync' });
  await expect(list.getByText(`Tick “${TITLE} doomed”`)).toBeVisible();
  await expect(list.getByText(/not found/)).toBeVisible();
  for (const key of ['Tab', 'Tab', 'Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab']) { // a modal: Tab stays in it
    await page.keyboard.press(key);
    await expect(list.locator(':focus')).toHaveCount(1);
  }
  await list.getByRole('button', { name: 'Discard' }).click();
  await expect(list).toHaveCount(0);
  await expect(banner(page)).toHaveCount(0);
  await expect(day.getByText(`${TITLE} doomed`)).toHaveCount(0); // the server's board: it's gone
});
