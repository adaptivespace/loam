import { expect, test } from './fixtures';
import { addDays, periodStart } from '../src/lib/periods';
import { createGoal, removeGoals, savedGoals, todayInLoam } from './helpers';

// The goals these tests make go after each, so a test run again (--repeat-each) or a later spec finds the columns as
// they were: a second "Standup" made the spree's locators ambiguous.
const MADE = new Set(['[Q014] Call mum', 'Standup', 'Email Sam', 'Email Sam and Alex', 'Weekly review', 'Already here', 'Typed then clicked away', 'From the overlay']);
test.afterEach(({ page }) => removeGoals(page, (t) => MADE.has(t)));

test('the overlay\'s + New goal: Today with a mouse, the active column from the keyboard (docs/UI.md, Horizons)', async ({ page }) => {
  await page.goto('/');
  const day = page.getByRole('region', { name: 'Day' });
  const week = page.getByRole('region', { name: 'Week' });
  await expect(day).toBeVisible();
  const add = page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'New goal' });

  // A mouse: Week is the active column, and the pointer crosses others on its way down to the button; capture opens in
  // Today all the same.
  await week.hover();
  const box = (await add.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 30 });
  await page.mouse.down();
  await page.mouse.up();
  await expect(day.getByRole('textbox', { name: 'New goal' })).toBeFocused();
  await expect(week.getByRole('textbox', { name: 'New goal' })).toHaveCount(0);
  await page.keyboard.type('From the overlay');
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect(day.getByText('From the overlay')).toBeVisible();

  // The keyboard: from Day, → makes Week the active column; the button takes the focus (as Tab brings it there, without
  // tabbing through the whole board), and Enter opens capture in Week. The pointer leaves in one jump, over no column.
  await day.hover();
  await page.mouse.move(0, 0);
  await page.keyboard.press('ArrowRight');
  await add.focus();
  await page.keyboard.press('Enter');
  await expect(week.getByRole('textbox', { name: 'New goal' })).toBeFocused();
  await page.keyboard.press('Escape');
});

test('keyboard capture spree: plan a day without touching the mouse', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const day = page.getByRole('region', { name: 'Day' });
  const week = page.getByRole('region', { name: 'Week' });
  await expect(day).toBeVisible();

  // n, then Enter after each title keeps the input open for the next one.
  await page.keyboard.press('n');
  for (const title of ['[Q014] Call mum #weekly', 'Standup 9:30-9:45', 'Email Sam']) {
    await page.keyboard.type(title);
    await page.keyboard.press('Enter');
  }
  await page.keyboard.press('Escape');
  await expect(day.getByText('Standup')).toBeVisible();
  await expect(day.getByText('09:30–09:45')).toBeVisible();
  // A typed #tag leaves the title and shows as a tag in its colour, with no dot.
  const mum = day.getByRole('option', { name: /\[Q014\] Call mum/ });
  await expect(mum.locator('.title')).toHaveText('[Q014] Call mum');
  await expect(mum.locator('.tag')).toHaveText('#weekly');
  expect(await mum.locator('.tag').evaluate((el) => getComputedStyle(el, '::before').content)).toBe('none');

  // The last capture stays selected: done, color, rename.
  await page.keyboard.press('x');
  await page.keyboard.press('c');
  await page.keyboard.press('2');
  await page.keyboard.press('Enter');
  await page.keyboard.press('ControlOrMeta+a');
  await page.keyboard.type('Email Sam and Alex');
  await page.keyboard.press('Enter');
  await expect(day.getByText('Email Sam and Alex')).toBeVisible();

  // Delete, then undo brings it back.
  await page.keyboard.press('k');
  await page.keyboard.press('Delete');
  await expect(day.getByText('Standup')).toHaveCount(0);
  await page.keyboard.press('z');
  await expect(day.getByText('Standup')).toBeVisible();

  // Alt+. pushes the selected goal to tomorrow; the column follows with '.'.
  await day.getByText('[Q014] Call mum', { exact: true }).click();
  await page.keyboard.press('Escape'); // a click opens the details; close them to use board keys
  await page.keyboard.press('Alt+Period');
  await expect(day.getByText('[Q014] Call mum', { exact: true })).toHaveCount(0);
  await page.keyboard.press('.');
  await expect(day.getByText('[Q014] Call mum', { exact: true })).toBeVisible();
  await page.keyboard.press('t');

  // → to the week column, capture there too.
  await page.keyboard.press('l');
  await page.keyboard.press('n');
  await page.keyboard.type('Weekly review');
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect(week.getByText('Weekly review')).toBeVisible();

  // Everything reached the server as typed, the #tag as a tag. Wait for these saves themselves, not for a count of
  // goals: an earlier spec's goal makes a count true before the last save lands.
  await expect.poll(async () => Object.fromEntries((await savedGoals(page)).map((g) => [g.title, g]))).toMatchObject({
    Standup: { horizon: 'day', period_start: today, start_time: '09:30', end_time: '09:45' },
    'Email Sam and Alex': { done_date: today, color: '#df496d' },
    '[Q014] Call mum': { period_start: addDays(today, 1), tags: ['weekly'] },
    'Weekly review': { horizon: 'week', period_start: periodStart('week', today) },
  });
  // Saved in the order typed, so the server's replies never reorder the column under the selection.
  const order = (await savedGoals(page)).filter((g) => g.horizon === 'day' && g.period_start === today).sort((a, b) => a.sort_period - b.sort_period);
  expect(order.map((g) => g.title).filter((t) => t === 'Standup' || t === 'Email Sam and Alex')).toEqual(['Standup', 'Email Sam and Alex']);

  // And it survives a reload.
  await page.reload();
  await expect(day.getByText('Email Sam and Alex')).toBeVisible();
});

test('? lists every shortcut from the keymap', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.keyboard.press('?');
  const help = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  for (const label of ['New goal in column', 'Toggle done (x on a focused row)', 'Push to next period', 'Undo', 'Focus Day or Week; again to leave']) {
    await expect(help.getByText(label, { exact: true })).toBeVisible();
  }
  await page.keyboard.press('Escape');
  await expect(help).toHaveCount(0);
});

test('? lists the Inbox’s and the daily review’s keys a row each, descriptions at one x, no sideways scroll at 1440 and 360 px', async ({ page }) => {
  const help = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  const group = (name: string) => help.locator('section').filter({ has: page.getByRole('heading', { name, exact: true }) });
  for (const [width, height] of [[1440, 1000], [360, 740]]) {
    await page.setViewportSize({ width, height });
    await page.goto('/');
    await page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'Filter by tag' }).waitFor(); // a phone has no Day column to wait for
    await page.keyboard.press('?');
    await expect(group('Inbox').locator('dt')).toHaveText(['t', 'w', 'm', 'd', 'x', 'a/o', 'n', 'Shift X']); // its contact decisions' too
    await expect(group('Inbox').locator('dd')).toHaveText(['Today', 'This week', 'This month', 'Pick a date · Allow for 30 days…', 'Dismiss or refuse',
      'Add, apply, go to Send…', 'New contact · Allow from now on…', 'The same, with a note…']);
    await expect(group('Daily review').locator('dt')).toHaveText(['Enter/k', 'm', 'l', 'x', 'o', 'n', 'f', 'u']);
    await expect(group('Daily review').locator('dd')).toHaveText(['Keep', 'More often', 'Less often', 'Not again',
      'Open in its article, book or episode', 'Add or edit the note', 'Favorite or unfavorite', 'Undo the last answer']);
    const layout = await help.evaluate((sheet) => {
      const box = sheet.getBoundingClientRect();
      return {
        scroll: sheet.scrollWidth - sheet.clientWidth,
        page: document.documentElement.scrollWidth - innerWidth,
        outside: [...sheet.querySelectorAll('dt, dd')].filter((el) => el.getBoundingClientRect().right > box.right).length,
        // each description's x within its group: one, in every group
        at: [...new Set([...sheet.querySelectorAll('section')].flatMap((s) =>
          [...s.querySelectorAll('dd')].map((dd) => Math.round(dd.getBoundingClientRect().left - s.getBoundingClientRect().left))))],
      };
    });
    expect(layout, `${width} px`).toEqual({ scroll: 0, page: 0, outside: 0, at: [expect.any(Number)] });
    await expect(help.locator('header p')).toHaveText('Inactive while typing, except Esc Enter Tab'); // copied, too
    if (width === 1440) {
      // On a laptop: no key row wraps, the widest leaves room for a wider mono (SF Mono's), and nothing scrolls. The
      // last two measure fonts: CI's Linux has no SF Mono, and GitHub's ubuntu-24.04 falls back to wider, taller ones
      // (0.88, and the sheet scrolled 59 px), so CI checks the wrapping only; a Mac runs all three (`make e2e`).
      const keys = await help.evaluate((sheet) => {
        const range = document.createRange();
        const dts = [...sheet.querySelectorAll('dt')];
        return {
          wrapped: dts.filter((dt) => dt.getBoundingClientRect().height > 1.5 * dt.querySelector('kbd')!.getBoundingClientRect().height)
            .map((dt) => dt.textContent),
          widest: Math.max(...dts.map((dt) => (range.selectNodeContents(dt), range.getBoundingClientRect().width / dt.clientWidth))),
          scroll: sheet.scrollHeight - sheet.clientHeight,
        };
      });
      expect(keys.wrapped).toEqual([]);
      if (!process.env.CI) {
        expect(keys.widest).toBeLessThanOrEqual(0.85);
        expect(keys.scroll).toBe(0);
      }
    }
    await page.keyboard.press('Escape');
    await expect(help).toHaveCount(0);
  }
});

test('a click on a column’s empty space opens capture; a second click closes it or saves what was typed', async ({ page }) => {
  const today = todayInLoam();
  await page.goto('/');
  const week = page.getByRole('region', { name: 'Week' });
  await createGoal(page, { title: 'Already here', horizon: 'week', date: today });
  await page.reload();
  await expect(week.getByText('Already here')).toBeVisible();
  const space = async () => { const b = (await week.getByRole('listbox').boundingBox())!; return { x: b.x + b.width / 2, y: b.y + b.height - 80 }; };

  const before = new Date().toISOString();
  await page.mouse.click((await space()).x, (await space()).y);
  await expect(week.getByLabel('New goal')).toBeFocused();
  await expect(week).toHaveClass(/focused/);
  await page.mouse.click((await space()).x, (await space()).y); // empty: closes, nothing created
  await expect(week.getByLabel('New goal')).toHaveCount(0);
  await page.waitForTimeout(200);
  expect((await savedGoals(page)).filter((g) => g.horizon === 'week' && g.period_start === periodStart('week', today) && g.created_at > before)).toHaveLength(0); // nothing new

  await page.mouse.click((await space()).x, (await space()).y);
  await page.keyboard.type('Typed then clicked away');
  await page.mouse.click((await space()).x, (await space()).y); // saves and closes
  await expect(week.getByLabel('New goal')).toHaveCount(0);
  await expect(week.getByText('Typed then clicked away')).toBeVisible();
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Typed then clicked away')?.horizon).toBe('week');

  await week.getByText('Already here').click(); // a goal row keeps its meaning: the details open, no capture
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toBeVisible();
  await expect(week.getByLabel('New goal')).toHaveCount(0);
  await page.keyboard.press('Escape');

  // Day is twice a Week.
  const day = (await page.getByRole('region', { name: 'Day' }).boundingBox())!, wk = (await week.boundingBox())!;
  expect(Math.abs(day.width / wk.width - 2)).toBeLessThan(0.05);
});
