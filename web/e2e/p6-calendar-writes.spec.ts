// P6: a calendar loam can write to (CalDAV; Radicale in the e2e setup). Connect it in Settings, add an event
// from Day focus, edit it, lose a race with "the phone" and Re-apply, delete it, and time-block goals with the
// menu and with b. Every change is checked on the CalDAV server itself, as another client would see it.
import { enterCode, expect, test, worker } from './fixtures';
import { createGoal, removeGoals, todayInLoam, writeHeaders } from './helpers';

/** The calendar as the server holds it (every resource's iCalendar text, unfolded). */
async function onServer(): Promise<string> {
  const dav = worker().caldav;
  const res = await fetch(dav.calendar, {
    method: 'REPORT', headers: { ...dav.auth, Depth: '1', 'Content-Type': 'application/xml' },
    body: '<?xml version="1.0"?><C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"/></C:filter></C:calendar-query>',
  });
  return (await res.text()).replace(/\r?\n[ \t]/g, '');
}

// Leave no calendar and no goals behind for later specs.
test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  for (const i of (await (await page.request.get('/ui/api/integrations')).json()).integrations) {
    if (i.kind !== 'caldav') continue;
    const res = await page.request.delete(`/ui/api/integrations/${i.id}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE integration ${i.id}: ${res.status()}`).toBe(true);
  }
  await removeGoals(page, (t) => t.startsWith('Block me') || t.startsWith('Press b'));
});

test('a writable calendar: connect, add, edit, conflict and Re-apply, delete, time-block', async ({ page, loam: { caldav: dav } }) => {
  const today = todayInLoam();
  await page.goto('/#/settings/sources');
  await page.getByRole('region', { name: 'Sources' }).getByRole('link', { name: 'Add' }).click();
  await page.getByLabel('Kind', { exact: true }).selectOption('caldav');
  await page.getByLabel('Server').fill(dav.url);
  await page.getByLabel('Name', { exact: true }).fill('Personal');
  await page.getByRole('radio', { name: /Read and write/ }).check();
  await page.getByLabel('Default tags').fill('#personal');
  await page.getByLabel('Secret reference for username').fill('E2E_CALDAV_USER');
  await page.getByLabel('Secret reference for password').fill('E2E_CALDAV_PASSWORD');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  await expect(page.getByRole('heading', { name: 'Personal' })).toBeVisible();
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '✓ secret found' })).toHaveCount(2);
  await page.getByRole('button', { name: 'Discover', exact: true }).click();
  const row = page.getByRole('row', { name: /Personal/ }).last();
  await row.getByRole('radio', { name: 'Time-block into Personal' }).check();
  await expect(row.getByRole('radio', { name: 'Time-block into Personal' })).toBeChecked();
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByText(/last synced/)).toBeVisible({ timeout: 15_000 });

  // A new event from Day focus.
  await page.goto('/#/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.keyboard.press('f');
  await page.getByRole('button', { name: 'New event' }).click();
  const form = page.getByRole('form', { name: 'New event' });
  await form.getByLabel('Title').fill('Dentist');
  await form.getByLabel('Start').fill('15:00');
  await form.getByLabel('End').fill('15:45');
  await form.getByLabel('Location').fill('Bahnhofstrasse 1');
  await form.getByRole('button', { name: 'Add to calendar' }).click();
  await expect(page.getByText('Added “Dentist” to Personal')).toBeVisible();
  expect(await onServer()).toMatch(/SUMMARY:Dentist\r?\n/);
  const block = page.locator('[data-event]', { hasText: 'Dentist' });
  await expect(block).toContainText('15:00–15:45');

  // Edit it.
  await block.click();
  const details = page.getByRole('dialog', { name: 'Event details' });
  await details.getByRole('button', { name: 'Edit' }).click();
  await details.getByLabel('Title').fill('Dentist (check-up)');
  await details.getByRole('button', { name: 'Save' }).click();
  await expect(details.getByRole('heading', { name: 'Dentist (check-up)' })).toBeVisible();
  const server = await onServer();
  expect(server).toContain('SUMMARY:Dentist (check-up)');
  expect(server).toContain('LOCATION:Bahnhofstrasse 1'); // what loam didn't edit stays

  // The phone changes it while it's open in loam: the calendar wins, the form keeps the edit, Re-apply sends it.
  const key = (await onServer()).match(/UID:(\S+@loam\.example\.com)/)![1]; // the only event loam made so far
  const phone = (await onServer()).match(/BEGIN:VCALENDAR[\s\S]*?END:VCALENDAR/)![0].replace('SUMMARY:Dentist (check-up)', 'SUMMARY:Dentist (moved by phone)');
  const put = await fetch(`${dav.calendar}${encodeURIComponent(key)}.ics`, { method: 'PUT', headers: { ...dav.auth, 'Content-Type': 'text/calendar' }, body: phone });
  expect(put.status).toBeLessThan(300);
  await details.getByRole('button', { name: 'Edit' }).click();
  await details.getByLabel('Title').fill('Dentist (loam)');
  await details.getByRole('button', { name: 'Save' }).click();
  await expect(details.getByRole('alert')).toContainText('This event changed in your calendar; your edit wasn’t applied.');
  await expect(details.getByLabel('Title')).toHaveValue('Dentist (loam)');
  await details.getByRole('button', { name: 'Re-apply' }).click();
  await expect(details.getByRole('heading', { name: 'Dentist (loam)' })).toBeVisible();
  expect(await onServer()).toContain('SUMMARY:Dentist (loam)');

  // Delete it.
  await details.getByRole('button', { name: 'Delete' }).click();
  await expect(details.getByRole('alert')).toContainText('loam can’t undo this');
  await details.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByText('Deleted “Dentist (loam)” from Personal')).toBeVisible();
  expect(await onServer()).not.toContain('Dentist');

  // Time-block from the goal menu, then with b.
  await page.keyboard.press('Escape'); // leave focus mode: goals are rows on the board
  await createGoal(page, { title: 'Block me', horizon: 'day', date: today, start_time: '13:00', end_time: '14:00' });
  await createGoal(page, { title: 'Press b', horizon: 'day', date: today, start_time: '16:00' });
  await page.reload();
  const dayCol = page.getByRole('region', { name: 'Day' });
  await dayCol.getByRole('option', { name: /Block me/ }).click({ button: 'right' });
  await page.getByRole('menuitem', { name: 'Block in Personal' }).click();
  await expect(page.getByText('Blocked “Block me” in Personal')).toBeVisible();
  await dayCol.getByRole('option', { name: /Press b/ }).locator('.title').click();
  await page.keyboard.press('Escape'); // the click opened its details; the goal stays selected
  await page.keyboard.press('b');
  await expect(page.getByText('Blocked “Press b” in Personal')).toBeVisible();
  const blocked = await onServer();
  expect(blocked).toContain('SUMMARY:Block me');
  expect(blocked).toContain('SUMMARY:Press b');
});
