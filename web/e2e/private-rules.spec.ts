import { expect, freshCode, test } from './fixtures';

// the #private rules, on Settings → Who can see what (on Sources before an earlier change). Adding one is free; removing it asks for the 6-digit code.
// Each ask in a row is said anew (a new alert, the same words) and brings the keyboard back to the code's field.
test('a #private rule for events is added for free and removed with the code', async ({ page }) => {
  await page.goto('/#/settings/levels');
  const rules = page.getByRole('region', { name: '#private rules' });
  await expect(rules.getByText('None yet.')).toBeVisible();
  await rules.getByRole('combobox', { name: 'Mark' }).selectOption('event');
  await rules.getByRole('textbox', { name: 'Keyword in the title' }).fill('zebra');
  await rules.getByRole('button', { name: 'Add rule' }).click();
  const listed = rules.getByRole('list', { name: '#private rules' });
  await expect(listed.getByText('Events with “zebra” in the title, in any calendar')).toBeVisible();

  const remove = listed.getByRole('button', { name: 'Remove' });
  const field = page.getByLabel('The 6-digit code your authenticator shows now');
  await remove.click();
  await expect(page.getByRole('alert').filter({ hasText: 'needs the 6-digit code your authenticator app shows now' })).toBeVisible();
  await expect(field).toBeFocused();
  // Every alert put on the page from here on, by its words: what a screen reader announces.
  await page.evaluate(() => {
    const said: string[] = ((window as unknown as { said: string[] }).said = []);
    new MutationObserver((changes) => changes.forEach((c) => c.addedNodes.forEach((n) => {
      if (n instanceof HTMLElement && n.matches('[role=alert]')) said.push(n.textContent ?? '');
    }))).observe(document.body, { childList: true, subtree: true });
  });
  // No wrong codes: those count against the login's lockouts, which a worker shares across specs. Remove with the field
  // empty is asked again in the same words, the case, and isn't a guess.
  const words = 'Removing a #private rule, or changing one so it matches less, lets agents read what it hid, so it needs the 6-digit code your authenticator app shows now.';
  for (const tries of [1, 2]) {
    await remove.click(); // the keyboard leaves the field: being asked again brings it back
    await expect.poll(() => page.evaluate(() => (window as unknown as { said: string[] }).said)).toEqual(Array(tries).fill(words));
    await expect(field).toBeFocused();
  }
  await field.fill(await freshCode());
  await field.press('Enter');
  await expect(rules.getByText('None yet.')).toBeVisible();
  const left = await page.request.get('/ui/api/private-rules');
  expect((await left.json()).rules).toEqual([]);
});
