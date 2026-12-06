import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { createGoal, removeGoals, writeHeaders } from './helpers';

// The Day column's done agent tasks (lib/agentdone): one alone is a line, three next to each other fold into one row,
// folded by default, open or folded as you left it on this day. Midday on a day no other spec pins, so the now-line
// sits after every task, and the day holds only this spec's goals; a calendar connected or not, the order is the same.
// In the past: a day still to come is one day the real today, where other specs make goals.
const AT = '2026-02-18T12:00:00+01:00';
const DAY = '2026-02-18';
const PREFIX = 'Agent done e2e';

async function setup(page: Page) {
  const headers = await writeHeaders(page);
  const agents: number[] = [];
  for (const name of ['assistant', 'helper']) {
    const res = await page.request.post('/ui/api/agents', { headers, data: { name, scopes: ['read'] } });
    if (!res.ok()) throw new Error(`setup: POST agent ${name}: ${res.status()} ${await res.text()}`);
    agents.push((await res.json()).id);
  }
  const task = (title: string, time: string, assignee: string | null, done = true) =>
    createGoal(page, { title: `${PREFIX} ${title}`, horizon: 'day', date: DAY, start_time: time, ...(done ? { done_date: DAY } : {}), ...(assignee ? { assignee } : {}) });
  const one = await task('curate the notes', '01:00', 'assistant');
  await task('scan the logs', '02:00', 'helper');
  const three = await task('summarise the week', '03:00', 'assistant');
  await task('read the brief', '04:00', null, false); // yours and open: ends the run
  const alone = await task('send the digest', '05:00', 'helper');
  for (const [goal, n] of [[one, 1], [three, 2]] as const) {
    for (let i = 0; i < n; i++) {
      const res = await page.request.post(`/ui/api/goals/${goal.id}/comments`, { headers, data: { body_md: `Note ${i + 1}` } });
      if (!res.ok()) throw new Error(`setup: comment: ${res.status()}`);
    }
  }
  const cleanup = async () => {
    await removeGoals(page, (t) => t.startsWith(PREFIX));
    for (const id of agents) expect.soft((await page.request.delete(`/ui/api/agents/${id}`, { headers })).ok(), `cleanup: DELETE agent ${id}`).toBe(true);
  };
  return { alone, cleanup };
}

test('done agent tasks: one is a line, three in a row fold, the fold opens and stays as left', async ({ page, pinClock }) => {
  await pinClock(AT);
  await page.goto('/');
  const { alone, cleanup } = await setup(page);
  try {
    await page.reload();
    const day = page.getByRole('region', { name: 'Day' });
    await expect(day.getByText(`${PREFIX} read the brief`)).toBeVisible();
    await expect(day.locator('header')).toContainText('4/5'); // the count is the day's goals, folded or not

    // Alone: one line, about 30px, the agent at the right and no @agent badge.
    const line = day.locator(`[data-goal="${alone.id}"]`);
    await expect(line).toHaveClass(/compact/);
    await expect(line).toContainText('05:00');
    await expect(line).toContainText('helper');
    await expect(line).not.toContainText('@helper');
    await expect(line).toHaveAccessibleName(/Done by helper/); // the tick is only drawn: the words say it's done
    expect((await line.boundingBox())!.height).toBeLessThanOrEqual(32);

    // Three in a row: one row, folded, saying how many, when, the comments and who.
    const fold = day.getByRole('button', { name: /3 done by agents/ });
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await expect(fold).toContainText('01:00–03:00');
    await expect(fold).toContainText('3'); // 1 + 2 comments
    await expect(fold).toContainText('assistant · helper');
    expect((await fold.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await expect(day.getByText(`${PREFIX} scan the logs`)).toHaveCount(0);

    // Pressing it shows them, as lines; the keyboard folds it again and opens it.
    await fold.click();
    await expect(fold).toHaveAttribute('aria-expanded', 'true');
    const run = day.getByRole('group', { name: '3 done by agents' });
    await expect(run.locator('[data-goal].compact')).toHaveCount(3);
    await expect(run).toHaveAttribute('id', (await fold.getAttribute('aria-controls'))!);
    await fold.focus();
    await page.keyboard.press('Enter');
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await expect(run).toHaveCount(0);
    await page.keyboard.press(' ');
    await expect(fold).toHaveAttribute('aria-expanded', 'true');

    // A line opens its task as a full row does.
    await run.getByText(`${PREFIX} scan the logs`).click();
    const details = page.getByRole('dialog', { name: 'Goal details' });
    await expect(details.getByLabel('Title')).toHaveValue(`${PREFIX} scan the logs`);
    await page.keyboard.press('Escape');
    await expect(details).toHaveCount(0);

    // Folding it with the selection inside: the selection goes with it, or the run would stay open for it.
    await expect(run.locator('.row.selected')).toContainText('scan the logs');
    await fold.click();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await expect(day.locator('.row.selected')).toHaveCount(0);
    await fold.click();
    await expect(fold).toHaveAttribute('aria-expanded', 'true');

    // Open survives a reload; folded too.
    await page.reload();
    await expect(fold).toHaveAttribute('aria-expanded', 'true');
    await expect(run.getByText(`${PREFIX} curate the notes`)).toBeVisible();
    await fold.click();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await page.reload();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await expect(day.getByText(`${PREFIX} curate the notes`)).toHaveCount(0);
  } finally {
    await cleanup();
  }
});

test('with a calendar: an event ends a run in the schedule, and the keyboard opens a fold it walks into', async ({ page, pinClock }) => {
  await pinClock(AT);
  // A calendar with a meeting at 02:30, between the second and third done task (as scroll.spec.ts fakes one), one at
  // 12:00, the pinned now, and one at 14:00, still to come.
  const now = new Date().toISOString();
  const calendar = { source_id: 1, integration_id: 1, name: 'Fake calendar', color: null, integration: 'Fake', health: 'ok', last_success_at: now, last_error: null, tags: [], writable: false, time_block: false };
  const event = { id: 1, source_id: 1, integration_id: 1, key: 'k1', title: 'Night call', all_day: false, start: '2026-02-18T01:30:00Z', end: '2026-02-18T01:45:00Z',
    location: null, url: null, busy: 'busy', status: null, series: false, description: null, tags: [], color: null, calendar: calendar.name, integration: 'Fake', goal_ids: [], writable: false, fetched_at: now };
  const events = [event, { ...event, id: 2, key: 'k2', title: 'Noon call', start: '2026-02-18T11:00:00Z', end: '2026-02-18T11:00:00Z' },
    { ...event, id: 3, key: 'k3', title: 'Afternoon call', start: '2026-02-18T13:00:00Z', end: '2026-02-18T13:30:00Z' }];
  await page.route((url) => url.pathname === '/ui/api/events', (r) => r.fulfill({ json: { events, calendars: [calendar], window: { from: '2026-10-01', to: '2027-01-01' } } }));
  await page.goto('/');
  const { cleanup } = await setup(page);
  try {
    await page.reload();
    const schedule = page.getByRole('region', { name: 'Day' }).getByRole('region', { name: /^Schedule for/ });
    await expect(schedule.getByRole('button', { name: /Night call/ })).toBeVisible();
    const fold = schedule.getByRole('button', { name: /2 done by agents/ });
    await expect(fold).toContainText('01:00–02:00');
    await expect(fold).toContainText('assistant · helper');
    await expect(schedule.locator('.row.compact')).toHaveCount(2); // 03:00 after the call, and 05:00 after your open task
    await expect(schedule.getByRole('button', { name: /done by agents/ })).toHaveCount(1);
    // The now-line comes before the first entry still to come: after the call at 12:00 (not after now), before 14:00's.
    await expect(schedule.locator('.timed > .now')).toHaveCount(1);
    const around = await schedule.locator('.timed > .now').evaluate((el) => [el.previousElementSibling, el.nextElementSibling].map((e) => e?.getAttribute('data-event')));
    expect(around).toEqual(['2', '3']);

    // From your open task, ↑ walks onto the 03:00 line, then into the fold, which shows open while it holds the
    // selection, and folds again once the selection leaves; nothing of that is remembered.
    await schedule.getByText(`${PREFIX} read the brief`).click();
    await page.keyboard.press('Escape');
    await page.keyboard.press('ArrowUp');
    await expect(schedule.locator('.row.compact.selected')).toContainText('summarise the week');
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await page.keyboard.press('ArrowUp');
    await expect(fold).toHaveAttribute('aria-expanded', 'true');
    await expect(schedule.locator('.row.compact.selected')).toContainText('scan the logs');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await page.reload();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
  } finally {
    await cleanup();
  }
});
