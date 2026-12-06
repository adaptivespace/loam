// A goal's title shows in full in its details, wrapped over as many lines as it needs, on a desktop and a 360 px
// phone: when the sheet opens, once the fonts have loaded, after the window changes width, and as you type. Never
// clipped, never its own scrollbar; a one-word title stays one line high.
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { createGoal, todayInLoam, writeHeaders } from './helpers';

/** The title field's lines, as its box holds them: nothing hidden (scrollHeight is clientHeight), and how many lines tall. */
const measure = (field: Locator) => field.evaluate((el) => {
  const lh = parseFloat(getComputedStyle(el).lineHeight);
  return { hidden: el.scrollHeight - el.clientHeight, lines: Math.round(el.clientHeight / lh) };
});

async function expectWhole(field: Locator, atLeast: number) {
  await expect.poll(async () => (await measure(field)).hidden).toBeLessThanOrEqual(0);
  expect((await measure(field)).lines).toBeGreaterThanOrEqual(atLeast);
}

async function openDetails(page: Page, title: string) {
  await page.getByRole('region', { name: 'Day', exact: true }).getByText(title, { exact: true }).click();
  const field = page.getByRole('dialog', { name: 'Goal details' }).getByLabel('Title');
  await expect(field).toHaveValue(title);
  return field;
}

// Three lines and a bit at each width: 28 px bold in the sheet's title column (about 560 px wide on a desktop, 230 px at 360 px).
const LONG = {
  desktop: 'Write the quarterly planning memo for the platform team, with the hiring plan, the budget and the risks we see',
  phone: 'Book the venue for the team offsite in March',
};

for (const [device, viewport] of [['desktop', { width: 1440, height: 900 }], ['phone', { width: 360, height: 780 }]] as const) {
  test(`a long title shows in full in its details, as it opens, after a resize and as you type (${device})`, async ({ page }) => {
    const title = `${LONG[device]} (${device})`;
    await page.setViewportSize(viewport);
    await page.goto('/#/');
    const goal = await createGoal(page, { title, horizon: 'day', date: todayInLoam() });
    const word = await createGoal(page, { title: `Short${device}`, horizon: 'day', date: todayInLoam() });
    try {
      await page.reload();
      const field = await openDetails(page, title);
      await expectWhole(field, 3);
      await page.evaluate(() => document.fonts.ready);
      await expectWhole(field, 3);

      // Narrower with the sheet open (as many lines or more, none clipped), then back.
      await page.setViewportSize(device === 'desktop' ? { width: 700, height: 900 } : { width: 320, height: 780 });
      await expectWhole(field, 3);
      await page.setViewportSize(viewport);
      await expectWhole(field, 3);

      // Typing more, at the end: the field grows with it. Enter still saves rather than typing a newline.
      await field.press('End');
      await field.pressSequentially(' and one more thing to add at the end of it');
      await expectWhole(field, 4);
      await field.press('Enter');
      await expect(field).not.toBeFocused();
      expect(await field.inputValue()).not.toContain('\n');

      // A one-word title is one line high.
      await page.keyboard.press('Escape');
      const short = await openDetails(page, `Short${device}`);
      await expect.poll(async () => (await measure(short)).hidden).toBeLessThanOrEqual(0);
      expect((await measure(short)).lines).toBe(1);
    } finally {
      const headers = await writeHeaders(page);
      for (const g of [goal, word]) expect.soft((await page.request.delete(`/ui/api/goals/${g.id}`, { headers })).ok()).toBe(true);
    }
  });
}
