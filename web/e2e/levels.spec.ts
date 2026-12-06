// Settings → Safety → Who can see what: the key of the three levels in the owner's words, then loam's own data at
// Standard, Restricted or Private (ADR 0066: on Sources before an earlier change), each change for a fresh code, either way. Put back
// after, as the other specs of this worker's loam expect what the migration gave.
import { enterCode, expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

const KEY = [
  'Private', 'Only you. Only agents cleared for private read it, and whatever they make goes only to you or to places only you read.',
  'Restricted', 'Sensitive, but others may read it. Agents that read it write only to restricted or private places, and send messages only to you.',
  'Standard', 'Not sensitive.',
];

for (const phone of [false, true]) test(`Who can see what: the key, then loam’s own data, changed only with a fresh code, either way${phone ? ' at 360 px' : ''}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 360, height: 780 });
  await page.goto('/#/settings');
  const headers = await writeHeaders(page);
  const before = await (await page.request.get('/ui/api/levels')).json();
  expect(before).toEqual({ goals: 'restricted', contacts: 'private', reading: 'restricted', profile_read: 'restricted', profile_write: 'private' });
  try {
    await page.goto('/#/settings/levels');
    await expect(page.getByRole('heading', { name: 'Who can see what', level: 1 })).toBeVisible();
    await expect(page.locator('dl.key > *')).toHaveText(KEY); // the three words, one meaning each, before anything else

    const own = page.getByRole('region', { name: 'loam’s own data' });
    const contacts = own.getByRole('radiogroup', { name: 'Contacts', exact: true });
    await expect(contacts.getByRole('radio')).toHaveCount(3);
    await expect(contacts.locator('label')).toHaveText(['Standard', 'Restricted', 'Private']);
    await expect(contacts.getByRole('radio', { name: 'Private' })).toBeChecked();
    await expect(own.getByRole('radiogroup', { name: 'Goals', exact: true }).getByRole('radio', { name: 'Restricted' })).toBeChecked();
    await expect(own.getByText('Changing a level, either way, takes your 6-digit code', { exact: false })).toBeVisible(); // said before Save
    const save = own.getByRole('button', { name: 'Save' });
    await expect(save).toBeDisabled(); // nothing changed yet
    await contacts.getByText('Restricted', { exact: true }).click();
    await save.click();
    await enterCode(page); // down widens where contacts may travel: a fresh code too
    await expect(page.getByRole('status').getByText('Saved', { exact: true })).toBeVisible();
    await page.reload();
    await expect(page.getByRole('region', { name: 'loam’s own data' }).getByRole('radiogroup', { name: 'Contacts', exact: true }).getByRole('radio', { name: 'Restricted' }))
      .toBeChecked();
    expect((await (await page.request.get('/ui/api/levels')).json()).contacts).toBe('restricted');

    // Then the #private rules, then the grid, named in plain words
    await expect(page.locator('.pane').getByRole('heading', { level: 2 })).toHaveText(['loam’s own data', '#private rules', 'What agents may do with your mailboxes and chat accounts']);
    if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  } finally {
    const back = await page.request.patch('/ui/api/levels', { headers, data: { ...before, code: await freshCode() } });
    expect.soft(back.ok(), `cleanup: the levels back: ${back.status()}`).toBe(true);
  }
});
