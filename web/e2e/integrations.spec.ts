import { enterCode, expect, freshCode, test, worker } from './fixtures';
import { createGoal, focusOn, PINNED, removeGoals, savedGoals, todayInLoam, writeHeaders } from './helpers';
import { totp } from './totp';

// P5 done-when: connect the Outlook feed without touching the CLI; filtering by #personal hides work meetings;
// meetings show in Day and Week; "Make a goal from this event". The feed is the one loam.ts serves,
// referenced by the E2E_ICS_URL secret (the env fallback of the secret store). At the real time, then with the clock
// pinned: on a Sunday tomorrow's event is in next week, and on the Sunday summer time ends the day has 25 hours.
for (const at of [undefined, ...PINNED]) test(`connect an ICS calendar in Settings, see its events in Day and Week, filter them, make a goal${at ? ` at ${at}` : ''}`, async ({ page, pinClock }) => {
  if (at) await pinClock(at);
  await page.goto('/#/settings/sources');
  const section = page.getByRole('region', { name: 'Sources' });
  await expect(section.getByText('No sources yet')).toBeVisible();
  await section.getByRole('link', { name: 'Add' }).click();

  // Add: kind → name → permission (read & write is impossible for ICS) → default tag → secret reference → Create.
  await expect(page.getByRole('heading', { name: 'Add an integration' })).toBeVisible();
  await expect(page.getByLabel('Kind', { exact: true })).toHaveValue('ics');
  await expect(page.getByRole('radio', { name: /Read and write/ })).toHaveCount(0); // not offered where it isn't possible
  // A vault reads and writes; switched to ICS, the form is back on Read, the one choice it shows.
  await page.getByLabel('Kind', { exact: true }).selectOption('vault');
  await expect(page.getByRole('radio', { name: 'Read and write' })).toBeChecked();
  await page.getByLabel('Kind', { exact: true }).selectOption('ics');
  await expect(page.getByRole('radio', { name: 'Read', exact: true })).toBeChecked();
  await page.getByLabel('Name', { exact: true }).fill('Work (Outlook)');
  await page.getByLabel('Default tags').fill('#work');
  await page.getByLabel('Secret reference for url').fill('E2E_ICS_URL');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  // Detail page: Test → ✓ secret found → Discover → the calendar is listed → Enable → synced.
  await expect(page.getByRole('heading', { name: 'Work (Outlook)' })).toBeVisible();
  await expect(page.getByText('Disabled', { exact: false }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '✓ secret found' })).toBeVisible();
  await page.getByRole('button', { name: 'Discover', exact: true }).click();
  await expect(page.getByRole('row', { name: /E2E work calendar/ })).toBeVisible();
  await expect(page.getByRole('row', { name: /E2E work calendar/ }).getByLabel('Tags for E2E work calendar')).toHaveAttribute('placeholder', '#work');
  await page.getByRole('button', { name: 'Enable' }).click();
  await expect(page.getByText(/last synced/)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/3 events/)).toBeVisible();
  const log = page.locator('table.log');
  await expect(log.getByRole('row').nth(1)).toContainText(/manual.*ok.*3 added/s);
  await expect(page.getByText('e2e-secret-token')).toHaveCount(0); // the URL is a secret: never on the page

  // The list shows a green dot and the badge-free settings row.
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Sources' }).click();
  await expect(section.getByRole('link', { name: /Work \(Outlook\): ok/ })).toBeVisible();

  // Board: the Day column's schedule in the events band, no events in the Week column, a count on Month.
  const today = todayInLoam(at);
  await createGoal(page, { title: 'Between the meetings', horizon: 'day', date: today, start_time: '10:15', end_time: '10:45' });
  for (const horizon of ['day', 'week', 'month', 'quarter', 'year'] as const) await createGoal(page, { title: `Level in ${horizon}`, horizon, date: today });
  await page.goto('/#/');
  const day = page.getByRole('region', { name: 'Day' });
  const schedule = day.getByRole('region', { name: /^Schedule for/ });
  await expect(schedule.getByRole('button', { name: /E2E standup/ })).toBeVisible();
  await expect(schedule.getByRole('button', { name: /E2E offsite/ })).toBeVisible();
  await expect(schedule).toContainText('10:00–10:30');
  await expect(page.getByRole('region', { name: 'Week' })).not.toContainText('E2E standup'); // the Week column stays goals-only
  await expect(page.getByRole('region', { name: 'Month' })).not.toContainText(/events/); // no event count on Month and longer

  // no "Schedule N" header and no collapse; a healthy calendar shows no dot on the Day column's muted line
  // (the legend appears there only when a calendar needs attention).
  await expect(schedule.getByText(/^Schedule/)).toHaveCount(0);
  await expect(schedule.getByRole('button', { name: /^Schedule/ })).toHaveCount(0);
  await expect(day.locator('.sub').getByLabel(/calendar/i)).toHaveCount(0);

  // a timed goal between two events has its circle on the same x as their calendar icons.
  const between = schedule.locator('.row[data-goal]', { hasText: 'Between the meetings' });
  await expect(between).toBeVisible();
  const circle = (await between.locator('.check').boundingBox())!;
  const icon = (await schedule.locator('.row[data-event]', { hasText: 'E2E standup' }).locator('.icon').boundingBox())!;
  expect(Math.abs(circle.x - icon.x)).toBeLessThanOrEqual(1);
  const listed = (await day.getByRole('listbox', { name: 'Day goals' }).locator('.row[data-goal]', { hasText: 'Level in day' }).locator('.check').boundingBox())!;
  expect(Math.abs(listed.x - icon.x)).toBeLessThanOrEqual(1); // and in the list below it

  // the other columns' first goal sits level with the first scheduled row in Day.
  const firstTop = async (name: string) => (await page.getByRole('region', { name, exact: true }).getByRole('listbox').locator('.row[data-goal]').first().boundingBox())!.y;
  const scheduled = (await schedule.locator(':scope > *').first().boundingBox())!.y; // the all-day chips, or the first row
  const tops = await Promise.all(['Week', 'Month', 'Quarter', 'Year'].map(firstTop));
  for (const t of tops) expect(Math.abs(t - scheduled)).toBeLessThanOrEqual(1);
  // A timed row is three lines: the time above the title.
  const timeBox = (await between.locator('.time').boundingBox())!, titleBox = (await between.locator('.title').boundingBox())!;
  expect(timeBox.y + timeBox.height).toBeLessThanOrEqual(titleBox.y + 1);
  // An event that is over reads like a done goal: faded grey, never struck through. The standup ends at 10:30.
  const berlin = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Berlin', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(await page.evaluate(() => Date.now()));
  const nowMinutes = Number(berlin.find((p) => p.type === 'hour')!.value) * 60 + Number(berlin.find((p) => p.type === 'minute')!.value);
  const standup = schedule.locator('.row[data-event]', { hasText: 'E2E standup' });
  const decoration = (row: typeof standup, part: string) => row.locator(part).evaluate((el) => getComputedStyle(el).textDecorationLine);
  const ink = (row: typeof standup) => row.locator('.title').evaluate((el) => getComputedStyle(el).color);
  const muted = await page.locator('.sub').first().evaluate((el) => getComputedStyle(el).color);
  expect(await decoration(standup, '.title')).toBe('none');
  expect(await ink(standup) === muted).toBe(nowMinutes >= 10 * 60 + 30);
  expect(await decoration(standup, '.time')).toBe('none');
  await day.locator('.row[data-goal]', { hasText: 'Level in day' }).getByRole('button', { name: 'Mark done' }).click();
  await between.getByRole('button', { name: 'Mark done' }).click();
  await expect(between).toHaveClass(/done/);
  expect(await decoration(between, '.title')).toBe('none');
  expect(await ink(between)).toBe(muted);
  expect(await decoration(between, '.time')).toBe('none');

  // Filtering by #personal hides the work meetings; #work shows them; All brings everything back.
  await page.keyboard.press('2');
  await expect(page).toHaveTitle('[#personal] loam');
  await expect(schedule.getByRole('button', { name: /E2E standup/ })).toHaveCount(0);
  await page.keyboard.press('2');
  await page.keyboard.press('1');
  await expect(schedule.getByRole('button', { name: /E2E standup/ })).toBeVisible();
  await page.keyboard.press('0');

  // Event details → make a goal from it: a day goal with the time and the calendar's tag, linked back.
  await schedule.getByRole('button', { name: /E2E standup/ }).click();
  const details = page.getByRole('dialog', { name: 'Event details' });
  await expect(details).toContainText('Room 1');
  await expect(details).toContainText('E2E work calendar');
  await details.getByRole('button', { name: 'Make a goal from this event' }).click();
  await expect(details.getByRole('button', { name: 'E2E standup' })).toBeVisible(); // now listed under Goals
  await page.keyboard.press('Escape');
  await expect(day.locator('.row[data-goal]', { hasText: 'E2E standup' })).toHaveCount(1); // one goal row, in the Schedule block, with its time
  await expect(schedule.locator('.row[data-goal]', { hasText: 'E2E standup' })).toBeVisible();
  const goal = (await savedGoals(page)).find((g) => g.title === 'E2E standup');
  expect(goal).toMatchObject({ horizon: 'day', period_start: today, start_time: '10:00', end_time: '10:30', tags: ['work'] });

  // Week focus shows a day as one list (the owner's mockup): the all-day events, then events and timed goals in
  // time order, then the untimed goals.
  await page.keyboard.press('l');
  await page.keyboard.press('f');
  await expect(focusOn(page, 'Week')).toBeVisible();
  await expect(page.getByRole('button', { name: /E2E planning/ })).toBeVisible();
  const dow = new Intl.DateTimeFormat('en-GB', { weekday: 'short', timeZone: 'UTC' }).format(Date.parse(today));
  const todayList = page.getByRole('list', { name: `${dow} goals` });
  await expect(todayList.getByRole('button', { name: /E2E offsite/ })).toBeVisible();
  // Every row the order is read from, there first: the goals and the events load apart.
  for (const row of [/E2E standup/, /Between the meetings/, /Level in day/]) await expect(todayList.locator('.row', { hasText: row }).first()).toBeVisible();
  const order = await todayList.locator('.row').allInnerTexts();
  const pick = (re: RegExp) => order.findIndex((t) => re.test(t));
  expect(pick(/E2E standup/)).toBeGreaterThanOrEqual(0);
  expect(pick(/E2E standup/)).toBeLessThan(pick(/Between the meetings/)); // 10:00 before 10:15
  expect(pick(/Between the meetings/)).toBeLessThan(pick(/Level in day/)); // timed before untimed
  // One list, as the owner's mockup: the goal's time and the event's in one column, their titles in another.
  const edge = (row: string, kind: 'goal' | 'event', part: string) => todayList.locator(`.row[data-${kind}]`, { hasText: row }).locator(part).boundingBox();
  for (const part of ['.time', '.title']) expect(Math.abs((await edge('Between the meetings', 'goal', part))!.x - (await edge('E2E standup', 'event', part))!.x)).toBeLessThanOrEqual(1);
  await page.keyboard.press('Escape');

  // Day focus: the event is a block on the grid next to the goal.
  await page.keyboard.press('h');
  await page.keyboard.press('f');
  await expect(focusOn(page, 'Day')).toBeVisible();
  await expect(page.locator('.block.event', { hasText: 'E2E standup' })).toBeVisible();
  await page.keyboard.press('Escape');

  // Delete with confirmation removes it and its events.
  await page.goto('/#/settings/sources');
  await section.getByRole('link', { name: /Work \(Outlook\)/ }).click();
  await page.getByRole('button', { name: 'Delete source' }).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(section.getByText('No sources yet')).toBeVisible();
});

// A run that fails half-way leaves no calendar, Honcho or goals behind: the next run starts from "No sources yet", and a
// calendar left connected put review38's first Day row below the all-day row, 31px under the other columns'.
test.afterEach(async ({ page }) => {
  const headers = await writeHeaders(page);
  const { integrations } = await (await page.request.get('/ui/api/integrations')).json();
  for (const i of integrations.filter((i: { name: string }) => ['Work (Outlook)', 'Memory'].includes(i.name))) {
    const res = await page.request.delete(`/ui/api/integrations/${i.id}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE integration ${i.id}: ${res.status()}`).toBe(true);
  }
  await removeGoals(page, (t) => /^(Between the meetings|Level in \w+|E2E standup)$/.test(t));
});

// ADR 0061's gate: changing which secret an integration uses, or where it sends it, asks for the 6-digit code in
// plain words, its field focused, so the keyboard goes on from Save; a wrong code is said so. A new name asks for none.
// On a desktop and at 360 px, where nothing scrolls sideways.
for (const phone of [false, true]) test(`changing an integration’s secret asks for a fresh code, a new name doesn’t${phone ? ', at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 740 });
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(), kind: 'ics', name: 'e2e-gate',
    secret_refs: { url: 'E2E_ICS_URL' } } });
  expect(made.status()).toBe(201);
  const { id } = await made.json();
  try {
    await page.goto(`/#/settings/sources/${id}`);
    const field = page.getByLabel('The 6-digit code your authenticator shows now');
    const save = page.getByRole('button', { name: 'Save' });
    await page.getByLabel('Name', { exact: true }).fill('e2e-gate renamed');
    await save.click();
    await expect(page.getByRole('status').getByText('Saved', { exact: true })).toBeVisible();
    await expect(field).toHaveCount(0);

    await page.getByLabel('Secret reference for url').fill('E2E_OTHER_ICS_URL');
    await save.click();
    await expect(page.getByRole('alert').filter({ hasText: 'Changing where loam sends a password or key needs the 6-digit code your authenticator app shows now.' })).toBeVisible();
    await expect(field).toBeFocused();
    if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await field.fill(totp(worker().owner.secret) === '000000' ? '111111' : '000000');
    await field.press('Enter');
    await expect(page.getByRole('alert').filter({ hasText: 'That code doesn’t match' })).toBeVisible();
    await expect(field).toHaveValue('');
    await field.fill(await freshCode());
    await field.press('Enter');
    await expect(page.getByRole('status').getByText('Saved', { exact: true })).toBeVisible();
    await expect(field).toHaveCount(0);
    expect((await (await page.request.get(`/ui/api/integrations/${id}`)).json()).secret_refs).toEqual({ url: 'E2E_OTHER_ICS_URL' });
  } finally {
    expect.soft((await page.request.delete(`/ui/api/integrations/${id}`, { headers })).status()).toBe(204);
  }
});

// Honcho, where agents keep their memories, is added like any source: its server is configuration, the key a
// secret's name. Nothing reaches Honcho before Test, so no fake is needed here (tests/test_memory.py has one).
test('add Honcho for agent memory with its server, then delete it', async ({ page }) => {
  await page.goto('/#/settings/sources/new');
  await page.getByLabel('Kind', { exact: true }).selectOption('honcho');
  await expect(page.getByRole('radio', { name: /Read and write/ })).toHaveCount(0); // not offered where it isn't possible
  await expect(page.getByLabel('Default tags')).toHaveCount(0);
  await page.getByLabel('Name', { exact: true }).fill('Memory');
  await page.getByLabel('Honcho server').fill('http://honcho.example.org');
  await page.getByLabel('Secret reference for api_key').fill('HONCHO_API_KEY');
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByText(/inside this machine or its private network/)).toBeVisible(); // the key would travel in clear

  await page.getByLabel('Honcho server').fill('http://honcho-api:8000');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)
  await expect(page.getByRole('heading', { name: 'Memory' })).toBeVisible();
  await expect(page.getByLabel('Honcho server')).toHaveValue('http://honcho-api:8000');
  // your words go to memory until you switch it off, and the deriver's guidance starts generic, yours to word.
  await expect(page.getByLabel('Send my words to memory')).toBeChecked();
  await expect(page.getByLabel('Deriver guidance')).toHaveValue(/^Conclude facts about the owner: /);
  await expect(page.getByLabel('Nightly dream')).toHaveValue('03:00'); // generic; yours in Settings
  await page.getByLabel('Honcho server').fill('http://10.0.0.5:8000');
  await page.getByLabel('Nightly dream').fill('20:15');
  await page.getByLabel('Send my words to memory').uncheck();
  await page.getByLabel('Deriver guidance').fill('Keep decisions, and who made them.');
  await page.getByRole('button', { name: 'Save' }).click();
  await enterCode(page); // another server and guidance (ADR 0061); its dream and words alone would need none
  // Saved, not just saving: Save is disabled while it's sent too, and a reload then would cancel it.
  await expect(page.getByRole('status').getByText('Saved', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled();
  await page.reload();
  await expect(page.getByLabel('Honcho server')).toHaveValue('http://10.0.0.5:8000');
  await expect(page.getByLabel('Send my words to memory')).not.toBeChecked();
  await expect(page.getByLabel('Deriver guidance')).toHaveValue('Keep decisions, and who made them.');
  await expect(page.getByLabel('Nightly dream')).toHaveValue('20:15');
  await page.getByLabel('Nightly dream').fill(''); // never
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status').getByText('Saved', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled();
  await page.reload();
  await expect(page.getByLabel('Nightly dream')).toHaveValue('');

  await page.getByRole('button', { name: 'Delete source' }).click();
  await expect(page.getByText('their memories stay in Honcho')).toBeVisible();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Sources' }).getByText('No sources yet')).toBeVisible();
});

// how far scripts/memory-backfill.sh is, under Send my words to memory, as the server counts it (tests/test_memory.py):
// nothing before it ever ran, nor once all are sent.
test('Honcho shows how many of your past words the backfill has sent', async ({ page }) => {
  const made = await page.request.post('/ui/api/integrations', { headers: await writeHeaders(page), data: { code: await freshCode(), kind: 'honcho', name: 'Memory',
    config: { base_url: 'http://honcho-api:8000' }, secret_refs: { api_key: 'HONCHO_API_KEY' } } });
  expect(made.status()).toBe(201);
  const { id } = await made.json();
  await page.goto(`/#/settings/sources/${id}`);
  await expect(page.getByLabel('Send my words to memory')).toBeChecked();
  await expect(page.getByText(/^Backfill:/)).toHaveCount(0);
  let sent = 340;
  await page.route((url) => url.pathname === `/ui/api/integrations/${id}`, async (route) =>
    route.fulfill({ json: { ...(await (await route.fetch()).json()), backfill: { sent, total: 1200 } } }));
  await page.reload();
  await expect(page.getByText('Backfill: 340 of 1,200 sent')).toBeVisible();
  sent = 1200; // all sent: nothing more to say
  await page.reload();
  await expect(page.getByLabel('Send my words to memory')).toBeChecked();
  await expect(page.getByText(/^Backfill:/)).toHaveCount(0);
});

// the nightly dream's last outcomes beside its time, from loam's own record of them (server.py's PUT
// /e2e/memory/dreams, as the dream job keeps them), which the sync log's trimming never reaches, and when the next is.
// A refusal stands out, light and dark (--warn); at 360 px nothing scrolls sideways. The dream off: nothing to say.
test('Memory shows the nightly dream’s last outcomes and when the next one is', async ({ page, pinClock }) => {
  await pinClock('2026-11-16T12:00:00+01:00'); // noon in Berlin: this morning's dream at 03:00 has run
  const dreams = [
    { at: '2026-11-13T02:00:00.000Z', outcome: 'nothing_new' },
    { at: '2026-11-14T02:00:00.000Z', outcome: 'scheduled', conclusions: 3 },
    { at: '2026-11-15T02:00:00.000Z', outcome: 'nothing_new' },
    { at: '2026-11-16T02:00:00.000Z', outcome: 'refused', reason: 'dreams are off in Honcho (DREAM_ENABLED)' }];
  expect((await page.request.put('/e2e/memory/dreams', { data: { dreams } })).status()).toBe(204); // before it's on: none is due
  const headers = await writeHeaders(page);
  try {
    const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(), kind: 'honcho', name: 'Memory',
      config: { base_url: 'http://honcho-api:8000' }, secret_refs: { api_key: 'E2E_HONCHO_KEY' } } });
    expect(made.status()).toBe(201);
    const { id } = await made.json();
    expect((await page.request.post(`/ui/api/integrations/${id}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${id}`, { headers, data: { enabled: true } })).status()).toBe(200);
    // The dreams held back after the integration has come: the form waits for them, so Save never moves under your finger
    // once they show (arriving a round trip later, they pushed it down).
    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route('**/ui/api/memories/dreams', async (route) => { await held; await route.continue(); });
    const integration = page.waitForResponse((r) => new URL(r.url()).pathname === `/ui/api/integrations/${id}`);
    await page.goto(`/#/settings/sources/${id}`);
    await integration;
    const save = page.getByRole('button', { name: 'Save' });
    await expect(save).toHaveCount(0); // the integration is here, the dreams aren't: no form yet
    release();
    const last = page.getByRole('group', { name: 'Last dreams' });
    await expect(last).toBeVisible();
    await expect(save).toBeVisible();
    await page.unrouteAll({ behavior: 'wait' });

    await expect(last).toContainText('Of the last 4 nights: a dream asked for on 1, nothing new on 2, refused on 1. Next: tonight at 03:00.');
    const nights = last.getByRole('list', { name: 'Last dreams, newest first' }).getByRole('listitem');
    // The one date format (docs/UI.md rule 25): the year shows once these 2026 nights are in another year.
    const night = (day: string, date: string, said: string) => new RegExp(`^(${day} ${date}, 03:00|${date} 2026, 03:00|\\d+[mh] ago|just now) ${said.replace(/[()]/g, '\\$&')}$`);
    await expect(nights).toHaveText([night('Mon', '16 Nov', 'refused: dreams are off in Honcho (DREAM_ENABLED)'), night('Sun', '15 Nov', 'nothing new to dream about'),
      night('Sat', '14 Nov', 'asked Honcho to dream: 3 new conclusions'), night('Fri', '13 Nov', 'nothing new to dream about')]);
    const refused = nights.first();
    await expect(refused).toHaveCSS('color', 'rgb(143, 91, 0)'); // --warn
    await expect(refused).toHaveCSS('font-weight', '600');
    await expect(nights.nth(1)).not.toHaveCSS('font-weight', '600');
    await page.evaluate(() => window.loamTheme?.set('dark'));
    await expect(refused).toHaveCSS('color', 'rgb(233, 180, 76)'); // --warn, dark
    await page.evaluate(() => window.loamTheme?.set('system'));

    await page.setViewportSize({ width: 360, height: 740 });
    await refused.scrollIntoViewIfNeeded();
    await expect(refused).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await page.setViewportSize({ width: 1280, height: 800 });

    // Off: nothing due, nothing to show, even when the dreams' fetch after the Save fails (the page keeps what it
    // showed only while the dream is on).
    await page.route('**/ui/api/memories/dreams', (route) => route.fulfill({ status: 500, json: { error: { code: 'error', message: 'down' } } }));
    await page.getByLabel('Nightly dream').fill('');
    await save.click();
    await expect(page.getByRole('status').getByText('Saved', { exact: true })).toBeVisible();
    await expect(last).toHaveCount(0);
    await page.unrouteAll({ behavior: 'wait' });
  } finally {
    expect.soft((await page.request.put('/e2e/memory/dreams', { data: { dreams: [] } })).status()).toBe(204);
  }
});
