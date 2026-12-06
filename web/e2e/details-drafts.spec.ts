// In Horizons, the note you type in a goal's details is never lost, whichever way you leave them, and the app's
// refresh never takes the focus from what you're typing, or clears it. Desktop and 360 px, a plain goal and a repeating one.
import type { Locator, Page } from '@playwright/test';
import { addDays } from '../src/lib/periods';
import { expect, test } from './fixtures';
import { createGoal, savedGoals, todayInLoam, writeHeaders } from './helpers';

const DEVICES = [['desktop', { width: 1440, height: 900 }], ['phone', { width: 360, height: 780 }]] as const;

const details = (page: Page) => page.getByRole('dialog', { name: 'Goal details' });
const scope = (page: Page) => page.getByRole('dialog', { name: 'Change which occurrences' });

/** A goal's title in the Day column, glyphs after it (↻, a comment count). Titles here have nothing a RegExp would read. */
const row = (page: Page, title: string) => page.getByRole('region', { name: 'Day', exact: true }).getByText(new RegExp(`^${title}[↻\\d]*$`));

async function open(page: Page, title: string) {
  await row(page, title).click();
  await expect(details(page).getByLabel('Title')).toHaveValue(title);
}

/** Into the note's field, from "Add note" or by clicking the note shown, and type `text` over what's there. */
async function typeNote(modal: Locator, text: string) {
  const add = modal.getByRole('button', { name: 'Add note' });
  await ((await add.isVisible()) ? add : modal.getByTitle('Click to edit')).click();
  await modal.getByLabel('Notes').fill(text);
  await expect(modal.getByLabel('Notes')).toBeFocused();
}

/** Today's goals as the server has them: a repeating one's occurrence for today. */
async function savedToday(page: Page) {
  const today = todayInLoam();
  return savedGoals(page, `horizon=day&from=${today}&to=${addDays(today, 1)}&include=subtree`);
}
const savedNote = async (page: Page, title: string) => (await savedToday(page)).find((g) => g.title === title)?.notes_md;

/** The goals a test made, deleted after it, passed or not: a repeating one as a whole series, or later specs would
 *  expand it. In afterEach, which has time of its own: a cleanup in the test's own `finally` doesn't run once the test
 *  has timed out, and the goal it leaves fails every later repeat with two rows. */
let made: { id: string; recurring: boolean }[] = [];
test.afterEach(async ({ page }) => {
  if (!made.length) return;
  const headers = await writeHeaders(page);
  for (const g of made.reverse()) {
    const res = await page.request.delete(`/ui/api/goals/${g.id}${g.recurring ? '?apply=following' : ''}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE goal ${g.id}: ${res.status()}`).toBe(true);
  }
  made = [];
});

/** Make the goals (deleted again after the test), then run the test on them. */
async function withGoals(page: Page, make: () => Promise<{ id: string; recurring: boolean }[]>, run: () => Promise<void>) {
  made = await make();
  await run();
}

for (const [device, viewport] of DEVICES) {
  for (const repeating of [false, true]) {
    const kind = repeating ? 'a repeating goal' : 'a plain goal';
    const base = `Details 328 ${device} ${repeating ? 'repeating' : 'plain'}`;
    const goals = (page: Page, title: string) => async () => {
      const parent = repeating ? null : await createGoal(page, { title: `${title} parent`, horizon: 'week', date: todayInLoam() });
      const goal = await createGoal(page, { title, horizon: 'day', date: todayInLoam(), ...(parent ? { parent_id: parent.id } : { recur: { freq: 'daily' } }) });
      return [...(parent ? [{ id: parent.id, recurring: false }] : []), { id: goal.id, recurring: repeating }];
    };
    /** On a repeating goal, saving asks how far: this one. */
    const answer = async (page: Page) => {
      if (repeating) await scope(page).getByRole('button', { name: /This one/ }).click({ timeout: 5000 });
    };
    const reopened = async (page: Page, title: string, note: string) => {
      await expect(details(page)).toHaveCount(0);
      await expect.poll(() => savedNote(page, title)).toBe(note);
      await page.reload();
      await open(page, title);
      await expect(details(page).getByTitle('Click to edit')).toHaveText(note);
    };

    test(`${kind}'s note is saved on every way out of its details (${device})`, async ({ page }) => {
      test.setTimeout(60_000);
      const title = `${base} out`;
      await page.setViewportSize(viewport);
      await page.goto('/#/');
      await withGoals(page, goals(page, title), async () => {
        await page.reload();
        const modal = details(page);

        // A click on the scrim, straight from the field: it closes the sheet on pointerdown, before any blur.
        await open(page, title);
        await typeNote(modal, 'Left by the scrim');
        await page.mouse.click(5, 5);
        await answer(page);
        await reopened(page, title, 'Left by the scrim');

        // Esc (it leaves the field, saving it; a second closes), and the close button.
        await typeNote(modal, 'Left with Esc');
        await page.keyboard.press('Escape');
        await answer(page);
        await page.keyboard.press('Escape');
        await reopened(page, title, 'Left with Esc');
        await typeNote(modal, 'Left with the close button');
        await modal.getByRole('button', { name: 'Close details' }).click();
        await answer(page);
        await reopened(page, title, 'Left with the close button');

        // The title too, left by the scrim.
        await modal.getByLabel('Title').fill(`${title} renamed`);
        await page.mouse.click(5, 5);
        await answer(page);
        await expect(modal).toHaveCount(0);
        await expect.poll(async () => (await savedToday(page)).some((g) => g.title === `${title} renamed`)).toBe(true);
        await row(page, `${title} renamed`).click();
        await modal.getByLabel('Title').fill(title);
        await modal.getByLabel('Title').press('Enter');
        await answer(page);
        await expect.poll(() => savedNote(page, title)).toBe('Left with the close button');

        if (!repeating) { // a repeating goal has no parent; opening another goal from the sheet saves this one first
          await typeNote(modal, 'Left for the parent');
          await modal.getByRole('button', { name: `↑ ${title} parent` }).click();
          await expect(modal.getByLabel('Title')).toHaveValue(`${title} parent`);
          await page.keyboard.press('Escape');
          await reopened(page, title, 'Left for the parent');
        }
      });
    });

    test(`${kind}'s note survives leaving the board and reloading the page (${device})`, async ({ page }) => {
      test.setTimeout(60_000);
      const title = `${base} reload`;
      await page.setViewportSize(viewport);
      await page.goto('/#/');
      await withGoals(page, goals(page, title), async () => {
        await page.reload();
        const modal = details(page);

        // The tab closing (a reload: pagehide, no blur): the draft brings the note back, not saved yet.
        await open(page, title);
        await typeNote(modal, 'Typed before a reload');
        await page.reload();
        await open(page, title);
        await expect(modal.getByLabel('Notes')).toHaveValue('Typed before a reload');
        await expect(modal.getByLabel('Notes')).not.toBeFocused();
        expect(await savedNote(page, title)).toBe('');

        // Another page from there (Back, a link in a note), no field left with a blur: a plain goal saves as the sheet
        // goes; a repeating one can't ask, and keeps its draft. Back on the board, the sheet is open again.
        await page.evaluate(() => (location.hash = '#/settings'));
        await expect(modal).toHaveCount(0);
        await page.evaluate(() => (location.hash = '#/'));
        if (repeating) {
          await expect(modal.getByLabel('Notes')).toHaveValue('Typed before a reload');
          expect(await savedNote(page, title)).toBe('');
        } else {
          await expect(modal.getByTitle('Click to edit')).toHaveText('Typed before a reload');
        }
        await page.mouse.click(5, 5);
        await answer(page);
        await reopened(page, title, 'Typed before a reload');
        await page.keyboard.press('Escape');
        await page.reload();
        await open(page, title);
        await expect(modal.getByLabel('Notes')).toHaveCount(0); // saved, so no draft is brought back

        // The same from the field itself: the blur Chromium sends as the sheet goes asks nothing on a repeating goal.
        await typeNote(modal, 'Left for Settings');
        await page.evaluate(() => (location.hash = '#/settings'));
        await expect(modal).toHaveCount(0);
        await page.evaluate(() => (location.hash = '#/'));
        await expect(modal.getByLabel('Title')).toHaveValue(title);
        await expect(scope(page)).toHaveCount(0);
        if (repeating) await expect(modal.getByLabel('Notes')).toHaveValue('Left for Settings');
        else await expect(modal.getByTitle('Click to edit')).toHaveText('Left for Settings');
        await modal.getByRole('button', { name: 'Close details' }).click();
        await answer(page);
        await reopened(page, title, 'Left for Settings');
      });
    });
  }

  test(`a repeating goal's note stays in its field when "this one or following?" is cancelled (${device})`, async ({ page }) => {
    const title = `Details 328 ${device} cancelled`;
    await page.setViewportSize(viewport);
    await page.goto('/#/');
    await withGoals(page, async () => [{ id: (await createGoal(page, { title, horizon: 'day', date: todayInLoam(), recur: { freq: 'daily' } })).id, recurring: true }], async () => {
      await page.reload();
      const modal = details(page);
      await open(page, title);
      await typeNote(modal, 'Not sure how far yet');
      await modal.getByText(/Created by/).click(); // outside the field, inside the sheet
      await expect(scope(page)).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(scope(page)).toHaveCount(0);
      await expect(modal.getByLabel('Notes')).toHaveValue('Not sure how far yet');

      // A refresh meanwhile doesn't put the stored note back over it.
      const refreshed = page.waitForResponse((r) => r.url().includes('/ui/api/goals?'));
      await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await refreshed;
      await expect(modal.getByLabel('Notes')).toHaveValue('Not sure how far yet');

      // Leaving asks again; cancelled, the sheet still goes, the title edit with it, and the note waits in its draft
      // (the owner's decision): opened again, the note is back, unsaved; answered then, it's saved.
      await modal.getByLabel('Title').fill(`${title} renamed`);
      await page.mouse.click(5, 5);
      await expect(scope(page)).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(modal).toHaveCount(0);
      expect(await savedNote(page, title)).toBe('');
      await open(page, title);
      await expect(modal.getByLabel('Title')).toHaveValue(title);
      await expect(modal.getByLabel('Notes')).toHaveValue('Not sure how far yet');
      await modal.getByRole('button', { name: 'Close details' }).click();
      await scope(page).getByRole('button', { name: /This one/ }).click();
      await expect(modal).toHaveCount(0);
      await expect.poll(() => savedNote(page, title)).toBe('Not sure how far yet');
    });
  });
}

test('a refresh never re-mounts the details, moves the focus or clears what you are typing', async ({ page }) => {
  const title = 'Details 328 refresh';
  // Paused: timers run only in runFor. A clock left running syncs with real time in a loop of its own, and when that
  // loop ends after a runFor it sets the clock back to where it began, undoing the minute: the refresh's next tick is
  // then out of the next runFor's reach (Playwright 1.56).
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 1_000);
  await page.goto('/#/');
  await withGoals(page, async () => [{ id: (await createGoal(page, { title, horizon: 'day', date: todayInLoam() })).id, recurring: false }], async () => {
    const id = (await savedToday(page)).find((g) => g.title === title)!.id;
    const headers = await writeHeaders(page);
    expect((await page.request.post(`/ui/api/goals/${id}/comments`, { data: { body_md: 'First comment' }, headers })).status()).toBe(201);
    await page.reload();
    await open(page, title);
    const modal = details(page);
    await modal.evaluate((el) => (el.dataset.mounted = 'once'));
    // Each round, an agent tags the goal, so the refresh's reply is seen to have landed in the sheet.
    let round = 0;
    const refresh = async (how: 'timer' | 'focus') => {
      const tag = `refresh${++round}`;
      expect((await page.request.patch(`/ui/api/goals/${id}`, { data: { tags: [tag] }, headers })).ok()).toBe(true);
      if (how === 'timer') await page.clock.runFor(60_000); // App's refresh, and board.now's tick
      else await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await expect(modal.getByText(`#${tag}`)).toBeVisible();
      await expect(modal).toHaveAttribute('data-mounted', 'once');
    };

    const comment = modal.getByLabel('New comment');
    await comment.fill('Half a comm');
    await refresh('timer');
    await expect(comment).toBeFocused();
    await expect(comment).toHaveValue('Half a comm');
    await refresh('focus');
    await expect(comment).toBeFocused();

    await modal.getByRole('button', { name: 'Edit', exact: true }).click();
    const edited = modal.getByLabel('Edit comment');
    await edited.fill('First comment, half edi');
    await refresh('focus');
    await expect(edited).toBeFocused();
    await expect(edited).toHaveValue('First comment, half edi');

    await page.keyboard.press('Escape'); // saves the edit
    await typeNote(modal, 'Half a no');
    await refresh('focus');
    await expect(modal.getByLabel('Notes')).toBeFocused();
    await expect(modal.getByLabel('Notes')).toHaveValue('Half a no');

    // Into the title, the note's field is left, which saves it: a refresh while that save is on its way keeps the
    // goal as it is here, by design (store.load), so the round's tag would wait for the next one.
    const noteSaved = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith(`/ui/api/goals/${id}`));
    await modal.getByLabel('Title').fill(`${title}, half ren`);
    await noteSaved;
    await refresh('timer');
    await expect(modal.getByLabel('Title')).toBeFocused();
    await expect(modal.getByLabel('Title')).toHaveValue(`${title}, half ren`);
    await expect(comment).toHaveValue('Half a comm');
  });
});

const comments = async (page: Page, id: string) => (await (await page.request.get(`/ui/api/goals/${id}/comments`)).json()).comments;

test('a half-written comment stays with its goal: opening a subgoal from the sheet starts with an empty field', async ({ page }) => {
  const title = 'Details 328 comment parent';
  await page.goto('/#/');
  const both: { id: string; recurring: boolean }[] = [];
  await withGoals(page, async () => {
    const parent = await createGoal(page, { title, horizon: 'day', date: todayInLoam() });
    const kid = await createGoal(page, { title: 'Details 328 comment step', horizon: null, parent_id: parent.id });
    both.push({ id: parent.id, recurring: false }, { id: kid.id, recurring: false });
    return [...both];
  }, async () => {
    await page.reload();
    await open(page, title);
    const modal = details(page);
    await modal.getByLabel('New comment').fill('For the parent only');
    await modal.getByRole('button', { name: 'Details 328 comment step' }).click();
    await expect(modal.getByLabel('Title')).toHaveValue('Details 328 comment step');
    await expect(modal.getByLabel('New comment')).toHaveValue('');
    await modal.getByLabel('New comment').press('ControlOrMeta+Enter'); // nothing to post
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await expect(modal).toHaveCount(0);
    for (const g of both) expect(await comments(page, g.id)).toEqual([]);
  });
});

test('a note whose save fails is kept: back in its field, and through a reload, until a save lands', async ({ page }) => {
  const title = 'Details 328 failed save';
  await page.goto('/#/');
  await withGoals(page, async () => [{ id: (await createGoal(page, { title, horizon: 'day', date: todayInLoam() })).id, recurring: false }], async () => {
    const id = (await savedToday(page)).find((g) => g.title === title)!.id;
    await page.route(`**/ui/api/goals/${id}`, (route) => route.request().method() === 'PATCH'
      ? route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: { code: 'boom', message: 'Server error' } }) })
      : route.continue());
    await page.reload();
    await open(page, title);
    const modal = details(page);
    await typeNote(modal, 'Not saved yet');
    await modal.getByText(/Created by/).click(); // leaves the field: the save goes, and fails
    await expect(page.getByText(/Couldn’t save the change/).first()).toBeVisible();
    await expect(modal.getByLabel('Notes')).toHaveValue('Not saved yet'); // not the stored (empty) note
    await modal.getByRole('button', { name: 'Close details' }).click(); // tries again, fails again
    await expect(modal).toHaveCount(0);

    await page.unroute(`**/ui/api/goals/${id}`);
    await page.reload();
    await open(page, title);
    await expect(modal.getByLabel('Notes')).toHaveValue('Not saved yet');
    expect(await savedNote(page, title)).toBe('');
    await modal.getByRole('button', { name: 'Close details' }).click();
    await expect.poll(() => savedNote(page, title)).toBe('Not saved yet');
    await page.reload();
    await open(page, title);
    await expect(modal.getByTitle('Click to edit')).toHaveText('Not saved yet');
    await expect(modal.getByLabel('Notes')).toHaveCount(0); // landed, so its draft is gone
  });
});

test('a draft typed over a note that has changed since is offered, not put over it', async ({ page }) => {
  const title = 'Details 328 changed since';
  await page.goto('/#/');
  await withGoals(page, async () => [{ id: (await createGoal(page, { title, horizon: 'day', date: todayInLoam(), notes_md: 'Original' })).id, recurring: false }], async () => {
    const id = (await savedToday(page)).find((g) => g.title === title)!.id;
    await page.reload();
    await open(page, title);
    const modal = details(page);
    await typeNote(modal, 'My draft');
    await page.reload(); // kept as a draft, not saved
    const changed = await page.request.patch(`/ui/api/goals/${id}`, { data: { notes_md: 'Changed by an agent' }, headers: await writeHeaders(page) });
    expect(changed.ok()).toBe(true);
    await page.reload();
    await open(page, title);
    await expect(modal.getByTitle('Click to edit')).toHaveText('Changed by an agent');
    await page.getByRole('button', { name: 'Restore draft' }).click();
    await expect(modal.getByLabel('Notes')).toHaveValue('My draft');
    await modal.getByRole('button', { name: 'Close details' }).click();
    await expect.poll(() => savedNote(page, title)).toBe('My draft');
  });
});

test('a press that leaves the note and is then cancelled still closes its field', async ({ page }) => {
  const title = 'Details 328 cancelled press';
  await page.goto('/#/');
  await withGoals(page, async () => [{ id: (await createGoal(page, { title, horizon: 'day', date: todayInLoam() })).id, recurring: false }], async () => {
    await page.reload();
    await open(page, title);
    const modal = details(page);
    await typeNote(modal, 'Pressed away');
    const box = (await modal.getByRole('button', { name: 'Close details' }).boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down(); // the note's field blurs, and waits for the press to end
    await page.evaluate(() => window.dispatchEvent(new PointerEvent('pointercancel')));
    await expect(modal.getByTitle('Click to edit')).toHaveText('Pressed away');
    await page.mouse.up();
    await expect.poll(() => savedNote(page, title)).toBe('Pressed away');
  });
});
