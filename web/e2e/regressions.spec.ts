import { expect, test, unguarded } from './fixtures';
import { createGoal, savedGoals, todayInLoam, watchCsp } from './helpers';

test.describe('without a session', () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test('a fresh browser lands on the login form, not a blank page', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect(page.getByLabel('Authenticator code')).toBeVisible();
  });
});

test('a background refresh does not reset an inline rename in progress', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'Original', horizon: 'day', date: todayInLoam() });
  await page.reload();
  await page.getByRole('region', { name: 'Day' }).getByText('Original', { exact: true }).click();
  await page.keyboard.press('Escape'); // a click opens the details; close them to use board keys
  await page.keyboard.press('Enter');
  const input = page.getByLabel('Goal title');
  await input.press('End');
  await input.pressSequentially(' plus typed text');
  await page.evaluate(() => window.dispatchEvent(new Event('focus'))); // triggers store.refresh()
  await page.waitForTimeout(300);
  await expect(input).toHaveValue('Original plus typed text');
  await page.keyboard.press('Escape');
});

test('Enter on a focused button activates the button, not a board shortcut', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Help' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
});

unguarded('the CSP guard notices an inline style (positive control)', async ({ page }) => {
  const violations = watchCsp(page);
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.evaluate(() => document.body.setAttribute('style', 'outline: 1px solid red'));
  await expect.poll(() => violations.length).toBeGreaterThan(0);
});

test('the Life rail opens on click and closes again with ×', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  for (const name of ['Life']) {
    await page.getByRole('button', { name: new RegExp(`^${name}: .* Expand$`) }).click();
    const column = page.getByRole('region', { name });
    await expect(column).toBeVisible();
    await column.getByRole('button', { name: `Collapse ${name}` }).click();
    await expect(column).toHaveCount(0);
    await expect(page.getByRole('button', { name: new RegExp(`^${name}: .* Expand$`) })).toBeVisible();
  }
  // Reached with the keyboard, the rail opens while focused; × still closes it.
  for (let i = 0; i < 5; i++) await page.keyboard.press('l');
  const life = page.getByRole('region', { name: 'Life' });
  await expect(life).toBeVisible();
  await life.getByRole('button', { name: 'Collapse Life' }).click();
  await expect(life).toHaveCount(0);
});

test('Settings lives in the left bar only', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await expect(page.getByRole('group', { name: 'Quick actions' }).getByRole('link', { name: 'Settings' })).toHaveCount(0);
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings' })).toBeVisible();
});

test('there is no Decade horizon anywhere on the board', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await expect(page.getByText(/decade/i)).toHaveCount(0);
});

test('clicking a goal opens its details as a centred modal', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'Needs some notes', horizon: 'day', date: todayInLoam() });
  await page.reload();
  const row = page.getByRole('option', { name: /Needs some notes/ });
  await row.getByText('Needs some notes').click();

  const modal = page.getByRole('dialog', { name: 'Goal details' });
  await expect(modal).toBeVisible();
  const view = page.viewportSize()!;
  await expect(async () => { // centred, once the open animation has settled
    const box = (await modal.boundingBox())!;
    expect(Math.abs(box.x + box.width / 2 - view.width / 2)).toBeLessThan(2);
    expect(Math.abs(box.y + box.height / 2 - view.height / 2)).toBeLessThan(2);
  }).toPass({ timeout: 2000 });

  await modal.getByRole('button', { name: 'Add note' }).click();
  await modal.getByLabel('Notes').fill('Ask about **parking**');
  await page.keyboard.press('Escape'); // leaves the field, saving it
  await expect(modal.locator('strong', { hasText: 'parking' })).toBeVisible();
  await page.keyboard.press('j'); // the board behind the modal ignores keys
  await expect(row).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Escape'); // second Esc closes
  await expect(modal).toHaveCount(0);
  await expect(row.getByTitle('Has notes')).toBeVisible();

  await page.keyboard.press('o'); // keyboard path: same modal
  await expect(modal).toBeVisible();
  await page.mouse.click(5, 5); // click outside closes
  await expect(modal).toHaveCount(0);
});

test('hovering shows … on the right of the first line; it opens the actions menu', async ({ page }) => {
  await page.goto('/');
  await createGoal(page, { title: 'Menu target', horizon: 'day', date: todayInLoam() });
  await page.reload();
  const row = page.getByRole('option', { name: /Menu target/ });
  const more = row.getByRole('button', { name: 'Actions' });
  await expect(more).toHaveCSS('opacity', '0'); // only on hover
  await row.hover();
  await expect(more).toHaveCSS('opacity', '1');
  const rowBox = (await row.boundingBox())!;
  const moreBox = (await more.boundingBox())!;
  expect(rowBox.x + rowBox.width - (moreBox.x + moreBox.width)).toBeLessThan(12); // right-aligned
  expect(Math.abs(moreBox.y - rowBox.y)).toBeLessThan(10); // on the first line

  await more.click();
  const menu = page.getByRole('menu', { name: /Menu target/ });
  await expect(menu).toBeVisible();
  await expect(page.getByRole('dialog', { name: 'Goal details' })).toHaveCount(0); // menu, not details
  await menu.getByRole('menuitemradio', { name: 'Blue' }).click();
  await expect(menu).toHaveCount(0);
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === 'Menu target')?.color).toBe('#278dea');

  await row.click({ button: 'right' }); // right-click opens the same menu
  await expect(menu).toBeVisible();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);

  await row.hover();
  await more.click();
  await page.getByRole('menuitem', { name: /Reschedule/ }).click();
  await expect(page.getByRole('dialog', { name: 'Move goal' })).toBeVisible();
  await page.keyboard.press('Escape');

  await row.hover();
  await more.click();
  await page.getByRole('menuitem', { name: /Delete/ }).click();
  await expect(row).toHaveCount(0);
  await page.getByRole('status').getByRole('button', { name: 'Undo' }).last().click();
  await expect(page.getByRole('option', { name: /Menu target/ })).toBeVisible();
});
