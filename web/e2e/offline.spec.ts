// The offline view (ADR 0055): what the board last read is kept in IndexedDB, and with no connection a reload of
// the installed app (the service worker's shell, ADR 0053) opens on it: today's goals and events, "Offline · last synced",
// the window's other days, "Not available offline" past it, and "Needs a connection" on the Reader. Logging out, online
// or not, leaves nothing kept. A logout with changes waiting warns first, and wipes every tab; one made offline
// reaches the server at the next launch; a session revoked from another device wipes the phone as it connects; and a
// kept view last synced 7 days ago or more isn't shown.
import type { Browser, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { createGoal, removeGoals, savedGoals, todayInLoam, writeHeaders } from './helpers';
import type { loam } from './loam';
import { addDays, periodStart } from '../src/lib/periods';

test.use({ serviceWorkers: 'allow' }); // the shell comes from the worker's cache offline (playwright.config.ts)

const TITLE = 'Kept offline';

/** What the offline view keeps, as the page wrote it: when the window was last kept whole (ms), and every kept answer
 *  as JSON; null while there's no database. */
const kept = (page: Page) => page.evaluate(async () => {
  if (!(await stored()).includes('loam-offline')) return null; // opening it here would create it
  return new Promise<{ synced: number | null; slices: string } | null>((ok) => {
    const req = indexedDB.open('loam-offline');
    req.onerror = () => ok(null);
    req.onsuccess = () => {
      const db = req.result;
      try {
        const t = db.transaction(['meta', 'slices']);
        const synced = t.objectStore('meta').get('synced');
        const slices = t.objectStore('slices').getAll();
        t.oncomplete = () => ok({ synced: synced.result ?? null, slices: JSON.stringify(slices.result) });
        t.onabort = () => ok(null);
      } catch {
        ok(null);
      } finally {
        db.close();
      }
    };
  });

  async function stored() {
    return (await indexedDB.databases()).map((d) => d.name);
  }
});

/** The page's IndexedDB databases, by name. */
const databases = (page: Page) => page.evaluate(async () => (await indexedDB.databases()).map((d) => d.name));

test('offline, a reload opens on the last sync: today’s goals and events, the window, and nothing past it', async ({ page, context }) => {
  const headers = await writeHeaders(page);
  const today = todayInLoam();
  const post = async (path: string, data: unknown) => {
    const res = await page.request.post(`/ui/api${path}`, { data, headers });
    expect(res.ok(), `setup: POST ${path}: ${res.status()}`).toBe(true);
    return res.json();
  };
  // The published feed of loam.ts: "E2E standup" today.
  const feed = await post('/integrations', { code: await freshCode(), kind: 'ics', name: 'Offline feed', permission: 'read', secret_refs: { url: 'E2E_ICS_URL' } });
  try {
    await post(`/integrations/${feed.id}/discover`, {});
    expect((await page.request.patch(`/ui/api/integrations/${feed.id}`, { data: { enabled: true }, headers })).ok()).toBe(true);
    await expect.poll(async () => (await (await page.request.get(`/ui/api/events?from=${today}&to=${addDays(today, 1)}`)).json()).events.length, { timeout: 15_000 }).toBeGreaterThan(0);
    await createGoal(page, { title: `${TITLE} today`, horizon: 'day', date: today });
    await createGoal(page, { title: `${TITLE} tomorrow`, horizon: 'day', date: addDays(today, 1) }); // in the window, never on screen online
    // The week after tomorrow's, where Week's › lands once Day's › has taken the columns to tomorrow: next week, but on a
    // Sunday tomorrow is in next week already, so the one after. Never on screen online, in the window any day, and
    // never among the rows of the week paged from, which stay on screen dimmed while the next one loads.
    await createGoal(page, { title: `${TITLE} a later week`, horizon: 'week', date: addDays(periodStart('week', addDays(today, 1))!, 7) });

    await page.goto('/#/');
    const day = page.getByRole('region', { name: 'Day' });
    await expect(day.getByText(`${TITLE} today`)).toBeVisible();
    await expect(day.getByRole('region', { name: /^Schedule for/ }).getByRole('button', { name: /E2E standup/ })).toBeVisible();
    await expect.poll(async () => (await kept(page))?.synced ?? null, { timeout: 15_000 }).not.toBeNull(); // the window, kept at boot
    // The events are kept without description or link: tomorrow's "E2E planning" has a dial-in code in its description.
    expect((await kept(page))!.slices).toContain('E2E planning');
    expect((await kept(page))!.slices).not.toContain('wombat');
    await page.evaluate(() => navigator.serviceWorker.ready);

    await context.setOffline(true);
    await page.reload();
    await expect(page.locator('.offline')).toHaveText(/^Offline · last synced \d\d:\d\d$/);
    await expect(day.getByText(`${TITLE} today`)).toBeVisible();
    await expect(day.getByRole('region', { name: /^Schedule for/ }).getByRole('button', { name: /E2E standup/ })).toBeVisible();

    // The window's other periods, read at the sync and never looked at, are there too.
    await day.getByRole('toolbar', { name: 'Day navigation' }).getByRole('button', { name: 'Next period' }).click();
    await expect(day.getByText(`${TITLE} tomorrow`)).toBeVisible();
    const week = page.getByRole('region', { name: 'Week' });
    await week.getByRole('toolbar', { name: 'Week navigation' }).getByRole('button', { name: 'Next period' }).click();
    await expect(week.getByText(`${TITLE} a later week`)).toBeVisible();
    // Past it, the column says so, rather than a skeleton or the period before.
    const year = page.getByRole('region', { name: 'Year' });
    for (let i = 0; i < 2; i++) await year.getByRole('toolbar', { name: 'Year navigation' }).getByRole('button', { name: 'Next period' }).click();
    await expect(year.getByText('Not available offline')).toBeVisible();

    // The Reader is online-only: it opens, and says so, not an error; the connection's return opens it.
    await page.evaluate(() => (location.hash = '#/reader'));
    await expect(page.getByRole('heading', { name: 'Needs a connection' })).toBeVisible();
    await context.setOffline(false);
    await expect(page.getByRole('group', { name: 'Reader' })).toBeVisible();
    await expect(page.locator('.offline').filter({ hasText: 'Offline' })).toHaveCount(0);

    // Settings needs a connection too, but offers Log out, which deletes what's kept though loam can't be told.
    // Opened offline from the start, so no answer that left online lands after it.
    await context.setOffline(true);
    await page.evaluate(() => (location.hash = '#/settings'));
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Needs a connection' })).toBeVisible();
    await page.getByRole('button', { name: 'Log out owner' }).click();
    await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect.poll(() => databases(page)).not.toContain('loam-offline'); // its deletion may finish just after
    // The connection's return doesn't undo it, though the server hasn't heard of the logout yet: the next launch tells it.
    await context.setOffline(false);
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(3_000); // staff-engineer: nothing to wait for; the check is that nothing happens meanwhile
    await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
    expect(await databases(page)).not.toContain('loam-offline');
  } finally {
    await context.setOffline(false);
    await removeGoals(page, (t) => t.startsWith(TITLE));
    const res = await page.request.delete(`/ui/api/integrations/${feed.id}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE integration ${feed.id}: ${res.status()}`).toBe(true);
  }
});

test('logging out leaves nothing kept, though the window was still being read', async ({ page }) => {
  // The server's logout answered here, so the worker's session stays for its other specs.
  await page.route('**/ui/api/auth/logout', (route) => route.fulfill({ status: 204 }));
  await page.goto('/#/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.evaluate(() => (location.hash = '#/settings')); // at once: the boot's reads of the window are on their way
  await page.getByRole('button', { name: 'Log out owner' }).click();
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
  await page.waitForLoadState('networkidle'); // every read that was out has landed, and kept nothing
  expect(await databases(page)).not.toContain('loam-offline');
});

/** A second browser logged in as the owner, as the phone is: with a recovery code, so no other spec's 6-digit code
 *  is spent, and a session of its own, so its logout or revoke leaves the worker's alone. */
async function phone(browser: Browser, loam: loam, code: string) {
  const context = await browser.newContext({ baseURL: loam.url, serviceWorkers: 'block', timezoneId: 'Europe/Berlin' });
  const res = await context.request.post('/ui/api/auth/login', {
    data: { username: loam.owner.username, password: loam.owner.password, recovery_code: code }, headers: { Origin: loam.url },
  });
  expect(res.ok(), `setup: login with a recovery code: ${res.status()}`).toBe(true);
  const id = (await (await context.request.get('/ui/api/sessions')).json()).find((s: { current: boolean }) => s.current).id as string;
  return { context, id };
}

/** The board, opened online, with the window kept (what an offline launch would open on), and nothing of its boot
 *  still on its way: an answer landing after the connection drops would say it's back. */
async function board(page: Page) {
  await page.goto('/#/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await expect.poll(async () => (await kept(page))?.synced ?? null, { timeout: 15_000 }).not.toBeNull();
  await page.waitForLoadState('networkidle');
}

/** A capture made offline: kept in the outbox, "1 change waiting". */
async function captureOffline(page: Page, title: string) {
  await page.keyboard.press('n');
  await page.keyboard.type(title);
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect(page.locator('.offline')).toContainText('1 change waiting');
}

const sessionIds = async (page: Page) => (await (await page.request.get('/ui/api/sessions')).json()).map((s: { id: string }) => s.id);

test('a logout with a change waiting in any tab warns first, then every tab is wiped, and the server hears of it once online', async ({ page, browser, loam }) => {
  const { context, id } = await phone(browser, loam, loam.owner.codes[7]); // session.spec.ts takes [9], reader-save-feeds [8]
  try {
    const [one, two] = [await context.newPage(), await context.newPage()];
    await board(two);
    await one.goto('/#/');
    await one.getByRole('region', { name: 'Day' }).waitFor();
    await one.waitForLoadState('networkidle'); // no answer of its boot lands after the connection drops, saying it's back

    await context.setOffline(true);
    await captureOffline(two, `${TITLE} discarded`); // in the other tab: the warning counts every tab's
    // staff-engineer: Playwright's setOffline fires no `offline` event, and tab one has sent nothing since to find out.
    await one.evaluate(() => dispatchEvent(new Event('offline')));
    await one.evaluate(() => (location.hash = '#/settings'));
    await expect(one.getByRole('heading', { name: 'Needs a connection' })).toBeVisible();

    // Asked first; "Cancel" keeps everything as it was.
    const asked: string[] = [];
    one.once('dialog', (d) => {
      asked.push(d.message());
      void d.dismiss();
    });
    await one.getByRole('button', { name: 'Log out owner' }).click();
    await expect.poll(() => asked).toEqual(['1 change hasn’t synced. Log out and discard it?']);
    await expect(one.getByRole('heading', { name: 'Needs a connection' })).toBeVisible();
    expect(await databases(one)).toContain('loam-offline');

    one.once('dialog', (d) => void d.accept());
    await one.getByRole('button', { name: 'Log out owner' }).click();
    // Both tabs: the login, and nothing of yours left in IndexedDB (the offline view, the outbox, the note drafts).
    for (const tab of [one, two]) await expect(tab.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect.poll(() => databases(two)).toEqual([]);

    // Offline, the server never heard of it: the session is still valid there, until the next launch with a connection.
    expect(await sessionIds(page)).toContain(id);
    await context.setOffline(false);
    await one.reload();
    await expect(one.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect.poll(() => sessionIds(page)).not.toContain(id);
    expect((await savedGoals(page)).map((g) => g.title)).not.toContain(`${TITLE} discarded`);
  } finally {
    await context.close();
  }
});

test('a session revoked on another device wipes the phone as it connects, with what was waiting', async ({ page, browser, loam }) => {
  const { context, id } = await phone(browser, loam, loam.owner.codes[6]);
  try {
    const lost = await context.newPage();
    await board(lost);
    await context.setOffline(true);
    await captureOffline(lost, `${TITLE} from the lost phone`);

    // The Mac revokes it, as Settings → Sign-in and devices → Revoke does.
    expect((await page.request.delete(`/ui/api/sessions/${id}`, { headers: await writeHeaders(page) })).status()).toBe(204);

    await context.setOffline(false); // the phone connects: its next request hears session_revoked
    await expect(lost.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect.poll(() => databases(lost)).toEqual([]);
    await lost.waitForLoadState('networkidle');
    expect((await savedGoals(page)).map((g) => g.title)).not.toContain(`${TITLE} from the lost phone`);
  } finally {
    await context.close();
  }
});

test('after 7 days without reaching loam, the kept view isn’t shown offline: the login instead', async ({ page, context }) => {
  const DAY = 86_400_000;
  const now = Date.now();
  await page.clock.install({ time: now });
  await board(page);
  await page.evaluate(() => navigator.serviceWorker.ready);
  try {
    await context.setOffline(true);
    await page.clock.setSystemTime(now + 7 * DAY - 10 * 60_000); // not quite 7 days: still shown
    await page.reload();
    await expect(page.locator('.offline')).toHaveText(/^Offline · last synced /);
    await expect(page.getByRole('region', { name: 'Day' })).toBeVisible();

    await page.clock.setSystemTime(now + 7 * DAY + 60_000);
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Day' })).toHaveCount(0);
    expect(await databases(page)).toContain('loam-offline'); // hidden, not wiped: changes waiting would sync after a login
  } finally {
    await context.setOffline(false);
  }
});

test('a board opened online and left open offline closes 7 days after the last sync, as a launch would', async ({ page, context }) => {
  const now = Date.now();
  await page.clock.install({ time: now });
  await board(page);
  try {
    await context.setOffline(true);
    await page.evaluate(() => dispatchEvent(new Event('offline'))); // as the browser says it (setOffline doesn't)
    await page.clock.setSystemTime(now + 7 * 86_400_000 + 60_000);
    await page.evaluate(() => dispatchEvent(new Event('focus'))); // it comes to the front: App's refresh
    await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
  } finally {
    await context.setOffline(false);
  }
});
