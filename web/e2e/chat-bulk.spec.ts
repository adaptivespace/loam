import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { removeChats, writeHeaders } from './helpers';

// A chat's row menu and several chats at once (ADR 0020's amendment): ⋯ (or a right-click) archives with Undo,
// renames in the row, deletes after asking, and selects; the checkboxes stay out of view and out of the tab order until
// something is selected; Shift+click ticks a range; the bar at the list's foot archives or deletes them; Esc clears,
// Delete asks. Desktop only: a mouse, so the hover query's rules apply (the ⋯ shows on a pointed-at or focused row).

/** An agent of the test's own and its chats, made in this order: the list shows the last one first. */
async function chatsWith(page: Page, name: string, titles: string[]) {
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/agents', { data: { name, description: 'Never answers', scopes: ['write'] }, headers });
  expect(made.status()).toBe(201);
  const agentId = (await made.json()).id as number;
  for (const text of titles) { // one at a time: each is newer than the last
    const r = await page.request.post('/ui/api/chat/conversations', { data: { agent_id: agentId, text }, headers });
    expect(r.status()).toBe(201);
  }
  return {
    agentId,
    cleanup: async () => {
      await removeChats(page, agentId);
      await page.request.delete(`/ui/api/agents/${agentId}`, { headers });
    },
  };
}

test('a row’s menu archives with Undo, opens at its row from the keys and renames in the row; Delete on a focused row asks first',
  async ({ page }) => {
    await page.goto('/');
    const { cleanup } = await chatsWith(page, 'e2e-bulk-a', ['Alpha', 'Bravo', 'Charlie']);
    try {
      await page.goto('/#/chat');
      const chats = page.getByRole('navigation', { name: 'Chats' });
      const rows = chats.getByRole('link').filter({ hasText: '@e2e-bulk-a' });
      await expect(rows).toHaveText([/Charlie/, /Bravo/, /Alpha/]);

      // ⋯ → Archive: out of the list, the focus on the row now in its place; Undo brings it back.
      await chats.getByRole('button', { name: 'Actions for “Bravo”' }).click();
      const bravo = page.getByRole('menu', { name: 'Actions for “Bravo”' });
      await expect(bravo.getByRole('menuitem', { name: 'Archive' })).toBeFocused();
      await bravo.getByRole('menuitem', { name: 'Archive' }).click();
      await expect(page.getByText('Archived “Bravo”: its reply will land in Archived')).toBeVisible(); // its turn waits
      await expect(rows).toHaveText([/Charlie/, /Alpha/]);
      await expect(chats.getByRole('link', { name: /Alpha/ })).toBeFocused();
      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(rows).toHaveText([/Charlie/, /Bravo/, /Alpha/]);

      // From the keys: Tab from a row's link to its ⋯ (the checkbox isn't in the tab order yet), Enter opens the menu
      // under it, at its row; ↓ past Move to group… to Rename, Enter: the title is edited in the row, Enter saves it.
      await chats.getByRole('link', { name: /Alpha/ }).focus();
      await page.keyboard.press('Tab');
      const dots = chats.getByRole('button', { name: 'Actions for “Alpha”' });
      await expect(dots).toBeFocused();
      await page.keyboard.press('Enter');
      const alpha = page.getByRole('menu', { name: 'Actions for “Alpha”' });
      await expect(alpha.getByRole('menuitem', { name: 'Archive' })).toBeFocused();
      const [m, d] = [await alpha.boundingBox(), await dots.boundingBox()];
      expect(Math.abs(m!.y - (d!.y + d!.height))).toBeLessThan(2); // just under its ⋯
      expect(Math.abs(m!.x + m!.width - (d!.x + d!.width))).toBeLessThan(2); // its right edge at the ⋯'s
      await page.keyboard.press('ArrowDown');
      await expect(alpha.getByRole('menuitem', { name: 'Move to group…' })).toBeFocused();
      await page.keyboard.press('ArrowDown');
      await expect(alpha.getByRole('menuitem', { name: 'Rename' })).toBeFocused();
      await page.keyboard.press('Enter');
      const title = chats.getByRole('textbox', { name: 'Chat title' });
      await expect(title).toBeFocused();
      await expect(title).toHaveValue('Alpha');
      await title.fill('Alpha two');
      await title.press('Enter');
      await expect(chats.getByRole('link', { name: /Alpha two/ })).toBeFocused();

      // Esc closes the menu, the focus back on its ⋯.
      await page.keyboard.press('Tab');
      await page.keyboard.press('Enter');
      await expect(page.getByRole('menu', { name: 'Actions for “Alpha two”' })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(page.getByRole('menu')).toHaveCount(0);
      const twoDots = chats.getByRole('button', { name: 'Actions for “Alpha two”' });
      await expect(twoDots).toBeFocused();

      // ⋯ → Delete asks; Esc keeps the chat, the focus back on its ⋯ (not lost with the menu).
      await page.keyboard.press('Enter');
      const two = page.getByRole('menu', { name: 'Actions for “Alpha two”' });
      await expect(two.getByRole('menuitem', { name: 'Archive' })).toBeFocused();
      await page.keyboard.press('End');
      await page.keyboard.press('ArrowUp');
      await expect(two.getByRole('menuitem', { name: 'Delete' })).toBeFocused();
      await page.keyboard.press('Enter');
      const asked = page.getByRole('alertdialog', { name: 'Delete “Alpha two” for good, with all its messages and files?' });
      await expect(asked.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(asked).toBeHidden();
      await expect(twoDots).toBeFocused();
      await expect(rows).toHaveText([/Charlie/, /Bravo/, /Alpha two/]);

      // Delete with nothing selected asks for the row the focus is on, the focus on Cancel.
      await page.keyboard.press('Shift+Tab');
      await expect(chats.getByRole('link', { name: /Alpha two/ })).toBeFocused();
      await page.keyboard.press('Delete');
      const ask = page.getByRole('alertdialog', { name: 'Delete “Alpha two” for good, with all its messages and files?' });
      await expect(ask.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await ask.getByRole('button', { name: 'Delete chat' }).click();
      await expect(rows).toHaveText([/Charlie/, /Bravo/]);
    } finally {
      await cleanup();
    }
  });

test('several at once: ⋯ → Select from the keys, Space, Esc; Shift+click ticks a range; the bar archives with Undo and deletes after one question',
  async ({ page }) => {
    await page.goto('/');
    const { cleanup } = await chatsWith(page, 'e2e-bulk-b', ['Note one', 'Note two', 'Note three', 'Note four']);
    try {
      await page.goto('/#/chat');
      const chats = page.getByRole('navigation', { name: 'Chats' });
      const rows = chats.getByRole('link').filter({ hasText: '@e2e-bulk-b' });
      const box = (title: string) => chats.getByRole('checkbox', { name: `Select “${title}”` });
      await expect(rows).toHaveText([/Note four/, /Note three/, /Note two/, /Note one/]);
      await expect(chats.getByRole('checkbox')).toHaveCount(0); // out of view until something is selected

      // The keys: ⋯ → Select ticks that row and puts the focus on its box; every row's box is in the tab order now.
      await chats.getByRole('link', { name: /Note four/ }).focus();
      await page.keyboard.press('Tab');
      await page.keyboard.press('Enter');
      const menu = page.getByRole('menu', { name: 'Actions for “Note four”' });
      await expect(menu.getByRole('menuitem', { name: 'Archive' })).toBeFocused();
      await page.keyboard.press('End');
      await expect(menu.getByRole('menuitem', { name: 'Select' })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(box('Note four')).toBeFocused();
      await expect(box('Note four')).toBeChecked();
      await expect(chats.getByRole('toolbar', { name: '1 chat selected' })).toBeVisible();
      for (let i = 0; i < 3; i++) await page.keyboard.press('Tab'); // its link, its ⋯, the next row's box
      await expect(box('Note three')).toBeFocused();
      await page.keyboard.press('Space');
      await expect(chats.getByRole('toolbar', { name: '2 chats selected' })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(chats.getByRole('toolbar')).toHaveCount(0);
      await expect(chats.getByRole('checkbox')).toHaveCount(0);
      await expect(chats.getByRole('link', { name: /Note three/ })).toBeFocused(); // its box hid: its link has the focus

      // The mouse: a pointed-at row shows its box; Shift+click ticks the range to it, over the rows showing.
      const range = async () => {
        await chats.getByRole('listitem').filter({ hasText: 'Note one' }).hover();
        await box('Note one').click();
        await box('Note three').click({ modifiers: ['Shift'] });
        await expect(chats.getByRole('toolbar', { name: '3 chats selected' })).toBeVisible();
        await expect(chats.getByRole('checkbox', { checked: true })).toHaveCount(3);
        await expect(box('Note four')).not.toBeChecked();
      };
      await range();

      // Archive them, with Undo.
      await chats.getByRole('toolbar').getByRole('button', { name: 'Archive' }).click();
      await expect(page.getByText('Archived 3 chats: replies on their way will land in Archived')).toBeVisible();
      await expect(rows).toHaveText([/Note four/]);
      await expect(chats.getByRole('toolbar')).toHaveCount(0);
      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(rows).toHaveText([/Note four/, /Note three/, /Note two/, /Note one/]);

      // Delete them: one question, naming how many.
      await range();
      await chats.getByRole('toolbar').getByRole('button', { name: 'Delete' }).click();
      const ask = page.getByRole('alertdialog', { name: 'Delete 3 chats for good, with all their messages and files?' });
      await expect(ask).toHaveAccessibleDescription('Their runs stay in the agents’ run logs.');
      await expect(ask.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await ask.getByRole('button', { name: 'Delete 3 chats' }).click();
      await expect(rows).toHaveText([/Note four/]);
      await expect(chats.getByRole('toolbar')).toHaveCount(0);
    } finally {
      await cleanup();
    }
  });

test('101 selected: the bar’s Delete is disabled, saying why; 100 may go at once', async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto('/');
  const { cleanup } = await chatsWith(page, 'e2e-bulk-c', Array.from({ length: 101 }, (_, i) => `Batch chat ${i + 1}`));
  try {
    await page.goto('/#/chat');
    const chats = page.getByRole('navigation', { name: 'Chats' });
    const items = chats.getByRole('listitem').filter({ hasText: '@e2e-bulk-c' });
    await expect(items).toHaveCount(101);
    await items.first().hover();
    await items.first().getByRole('checkbox').click();
    await items.last().getByRole('checkbox').click({ modifiers: ['Shift'] });
    const bar = chats.getByRole('toolbar', { name: '101 chats selected' });
    const remove = bar.getByRole('button', { name: 'Delete' });
    await expect(remove).toBeDisabled();
    await expect(remove).toHaveAccessibleDescription('Delete at most 100 at once');
    await expect(bar.getByText('Delete at most 100 at once')).toBeVisible();
    await expect(bar.getByRole('button', { name: 'Archive' })).toBeEnabled(); // archive takes up to 500
    await items.last().getByRole('checkbox').click(); // one fewer
    await expect(chats.getByRole('toolbar', { name: '100 chats selected' }).getByRole('button', { name: 'Delete' })).toBeEnabled();
    await chats.getByRole('toolbar').getByRole('button', { name: 'Clear' }).click();
    await expect(chats.getByRole('toolbar')).toHaveCount(0);
  } finally {
    await cleanup();
  }
});
