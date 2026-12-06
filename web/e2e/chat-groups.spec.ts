import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { removeChats, writeHeaders } from './helpers';

// Chat groups (ADR 0020's amendment): the list in sections, Ungrouped first, then the groups by their newest chat;
// each its 5 newest, More (N) and Less, its header collapsing it, remembered on the device; on a phone, groups start
// closed and Ungrouped open. Move to group (with New group…, whose Undo deletes the group it made when it's empty), the
// group's menu (New chat in this group, Rename, Delete: its chats go to Ungrouped). Every group this spec makes is
// deleted after it, whatever happened: with a group left over, the other chat specs' lists would have sections.

type Made = { agentId: number; name: string; ids: Record<string, string>; groups: () => Promise<{ id: number; name: string }[]>;
  group: (name: string) => Promise<number>; move: (id: string, group: number | null) => Promise<void>; cleanup: () => Promise<void> };

/** An agent of the test's own, its chats made in this order (the list shows the last one first), `grouped` in a group
 *  of that name each, made first. */
async function setUp(page: Page, name: string, titles: string[], grouped: Record<string, string> = {}): Promise<Made> {
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/agents', { data: { name, description: 'Never answers', scopes: ['write'] }, headers });
  expect(made.status()).toBe(201);
  const agentId = (await made.json()).id as number;
  const groups = async () => (await (await page.request.get('/ui/api/chat/conversations')).json()).groups as { id: number; name: string }[];
  const group = async (g: string) => {
    const r = await page.request.post('/ui/api/chat/groups', { data: { name: g }, headers });
    expect(r.status()).toBe(201);
    return (await r.json()).id as number;
  };
  const named: Record<string, number> = {};
  for (const g of new Set(Object.values(grouped))) named[g] = await group(g);
  const ids: Record<string, string> = {};
  for (const text of titles) { // one at a time: each is newer than the last
    const group_id = grouped[text] ? named[grouped[text]] : undefined;
    const r = await page.request.post('/ui/api/chat/conversations', { data: { agent_id: agentId, text, ...(group_id ? { group_id } : {}) }, headers });
    expect(r.status()).toBe(201);
    ids[text] = (await r.json()).id;
  }
  return {
    agentId, name, ids, groups, group,
    move: async (id, group_id) => {
      expect((await page.request.patch('/ui/api/chat/conversations', { data: { changes: [{ id, group_id }] }, headers })).status()).toBe(204);
    },
    cleanup: async () => {
      for (const g of await groups()) if (g.name.startsWith('e2e ')) await page.request.delete(`/ui/api/chat/groups/${g.id}`, { headers });
      await removeChats(page, agentId);
      await page.request.delete(`/ui/api/agents/${agentId}`, { headers });
    },
  };
}

const list = (page: Page) => page.getByRole('navigation', { name: 'Chats' });
const section = (page: Page, name: string) => list(page).getByRole('region', { name, exact: true });
const header = (page: Page, name: string) => section(page, name).getByRole('heading', { level: 2 }).getByRole('button');
const undo = (page: Page, said: string) => page.locator('.toast', { hasText: said }).getByRole('button', { name: 'Undo' });

test('Move to group makes a group and moves chats there, with Undo; Undo of a move into a new group deletes it only while it’s empty',
  async ({ page }) => {
    test.setTimeout(60_000);
    await page.goto('/');
    const m = await setUp(page, 'e2e-groups-a', ['Alpha', 'Bravo', 'Charlie']);
    try {
      await page.goto('/#/chat');
      await expect(list(page).getByRole('heading', { level: 2 })).toHaveCount(0); // no group: no sections, as before groups

      // ⋯ → Move to group… → New group…: made, and Alpha moved into it.
      await list(page).getByRole('button', { name: 'Actions for “Alpha”' }).click();
      await page.getByRole('menu', { name: 'Actions for “Alpha”' }).getByRole('menuitem', { name: 'Move to group…' }).click();
      const dialog = page.getByRole('dialog', { name: 'Move “Alpha” to' });
      const here = dialog.getByRole('button', { name: 'Ungrouped (current)' }); // its own section: marked, and does nothing
      await expect(dialog.getByRole('button', { name: 'New group…' })).toBeFocused(); // the first that isn't its own
      await expect(here).toHaveAttribute('aria-current', 'true');
      await here.click();
      await expect(dialog).toBeVisible();
      await dialog.getByRole('button', { name: 'New group…' }).click();
      await dialog.getByRole('textbox', { name: 'New group’s name' }).fill('e2e Trips');
      await dialog.getByRole('button', { name: 'Make and move' }).click();
      await expect(dialog).toBeHidden();
      const trips = section(page, 'e2e Trips');
      await expect(trips.getByRole('link')).toHaveText([/Alpha/]);
      await expect(section(page, 'Ungrouped').getByRole('link').filter({ hasText: '@e2e-groups-a' })).toHaveText([/Charlie/, /Bravo/]);

      // Its Undo moves it back and deletes the group, empty again.
      await undo(page, 'Moved “Alpha” to “e2e Trips”').click();
      await expect(trips).toHaveCount(0);
      await expect(list(page).getByRole('heading', { level: 2 })).toHaveCount(0);
      expect((await m.groups()).map((g) => g.name)).not.toContain('e2e Trips');

      // Again; meanwhile another tab moves Charlie there: Undo moves Alpha back, and the group stays, Charlie in it.
      await list(page).getByRole('button', { name: 'Actions for “Alpha”' }).click();
      await page.getByRole('menu', { name: 'Actions for “Alpha”' }).getByRole('menuitem', { name: 'Move to group…' }).click();
      await dialog.getByRole('button', { name: 'New group…' }).click();
      await dialog.getByRole('textbox', { name: 'New group’s name' }).fill('e2e Trips');
      await dialog.getByRole('button', { name: 'Make and move' }).click();
      await expect(trips.getByRole('link')).toHaveText([/Alpha/]);
      const id = (await m.groups()).find((g) => g.name === 'e2e Trips')!.id;
      await m.move(m.ids.Charlie, id);
      await undo(page, 'Moved “Alpha” to “e2e Trips”').click();
      await expect(trips.getByRole('link')).toHaveText([/Charlie/]);
      await expect(section(page, 'Ungrouped').getByRole('link').filter({ hasText: '@e2e-groups-a' })).toHaveText([/Bravo/, /Alpha/]);

      // A name another group has, in another case, is said in the dialog, the field kept.
      await list(page).getByRole('button', { name: 'Actions for “Bravo”' }).click();
      await page.getByRole('menu', { name: 'Actions for “Bravo”' }).getByRole('menuitem', { name: 'Move to group…' }).click();
      const bravo = page.getByRole('dialog', { name: 'Move “Bravo” to' });
      await bravo.getByRole('button', { name: 'New group…' }).click();
      await bravo.getByRole('textbox', { name: 'New group’s name' }).fill('E2E TRIPS');
      await bravo.getByRole('button', { name: 'Make and move' }).click();
      await expect(bravo.getByRole('alert')).toHaveText("There's a group “E2E TRIPS” already");
      await page.keyboard.press('Escape');
      await expect(bravo).toBeHidden();
      await expect(list(page).getByRole('button', { name: 'Actions for “Bravo”' })).toBeFocused();

      // Two at once from the bar, into the group; Undo puts each back in its own section.
      await section(page, 'Ungrouped').getByRole('listitem').filter({ hasText: 'Bravo' }).hover();
      await list(page).getByRole('checkbox', { name: 'Select “Bravo”' }).click();
      await list(page).getByRole('checkbox', { name: 'Select “Alpha”' }).click();
      await list(page).getByRole('toolbar', { name: '2 chats selected' }).getByRole('button', { name: 'Move to group…' }).click();
      await page.getByRole('dialog', { name: 'Move 2 chats to' }).getByRole('button', { name: 'e2e Trips' }).click();
      await expect(trips.getByRole('link')).toHaveText([/Charlie/, /Bravo/, /Alpha/]);
      await expect(list(page).getByRole('toolbar')).toHaveCount(0);
      await undo(page, 'Moved 2 chats to “e2e Trips”').click();
      await expect(trips.getByRole('link')).toHaveText([/Charlie/]);
      await expect(section(page, 'Ungrouped').getByRole('link').filter({ hasText: '@e2e-groups-a' })).toHaveText([/Bravo/, /Alpha/]);
    } finally {
      await m.cleanup();
    }
  });

test('Esc and Cancel wait while New group… makes the group: the chat is moved into it, no empty group left behind', async ({ page }) => {
  await page.goto('/');
  const m = await setUp(page, 'e2e-groups-e', ['Slow one']);
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  try {
    await page.route('**/ui/api/chat/groups', async (route) => {
      await held;
      await route.continue();
    });
    await page.goto('/#/chat');
    await list(page).getByRole('button', { name: 'Actions for “Slow one”' }).click();
    await page.getByRole('menu', { name: 'Actions for “Slow one”' }).getByRole('menuitem', { name: 'Move to group…' }).click();
    const dialog = page.getByRole('dialog', { name: 'Move “Slow one” to' });
    await dialog.getByRole('button', { name: 'New group…' }).click();
    await dialog.getByRole('textbox', { name: 'New group’s name' }).fill('e2e Slow');
    await dialog.getByRole('button', { name: 'Make and move' }).click();
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeVisible();
    release();
    await expect(dialog).toBeHidden();
    await expect(section(page, 'e2e Slow').getByRole('link')).toHaveText([/Slow one/]);
    await expect(page.getByText('Moved “Slow one” to “e2e Slow”')).toBeVisible();
  } finally {
    release(); // the route stays: it matches the POST alone, never the clean-up's DELETE /chat/groups/<id>
    await m.cleanup();
  }
});

test('a group shows its 5 newest and More (1), remembered after a reload as is a collapsed header; the open chat’s row always shows',
  async ({ page }) => {
    test.setTimeout(60_000);
    await page.goto('/');
    const titles = ['One', 'Two', 'Three', 'Four', 'Five', 'Six'];
    const m = await setUp(page, 'e2e-groups-b', titles, Object.fromEntries(titles.map((t) => [t, 'e2e Six'])));
    try {
      await page.goto('/#/chat');
      const six = section(page, 'e2e Six');
      await expect(six.getByRole('link')).toHaveText([/Six/, /Five/, /Four/, /Three/, /Two/]);
      await expect(header(page, 'e2e Six')).toHaveAttribute('aria-expanded', 'true');
      const more = six.getByRole('button', { name: 'More (1)' });
      await more.click();
      await expect(six.getByRole('link')).toHaveText([/Six/, /Five/, /Four/, /Three/, /Two/, /One/]);
      const less = six.getByRole('button', { name: 'Less' });
      await expect(less).toBeFocused(); // the same button, turned into Less
      await expect(less).toHaveAttribute('aria-expanded', 'true');
      await page.reload();
      await expect(six.getByRole('link')).toHaveCount(6); // remembered on the device
      await six.getByRole('button', { name: 'Less' }).click();
      await expect(six.getByRole('link')).toHaveCount(5);

      // The header collapses it to itself, and that's remembered too.
      await header(page, 'e2e Six').click();
      await expect(header(page, 'e2e Six')).toHaveAttribute('aria-expanded', 'false');
      await expect(six.getByRole('link')).toHaveCount(0);
      await page.reload();
      await expect(header(page, 'e2e Six')).toHaveAttribute('aria-expanded', 'false');
      await expect(six.getByRole('link')).toHaveCount(0);

      // The open chat's row shows in its collapsed section, and the section stays collapsed once you've left it.
      await page.goto(`/#/chat/${m.ids.One}`);
      await expect(six.getByRole('link')).toHaveText([/One/]);
      await expect(header(page, 'e2e Six')).toHaveAttribute('aria-expanded', 'false');
      await page.goto('/#/chat');
      await expect(six.getByRole('link')).toHaveCount(0);
    } finally {
      await m.cleanup();
    }
  });

test('at a phone’s width the groups are their headers and Ungrouped shows its chats; a group opened stays open after a reload',
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto('/');
    const m = await setUp(page, 'e2e-groups-c', ['Filed', 'Loose'], { Filed: 'e2e Pocket' });
    try {
      await page.goto('/#/chat');
      await expect(header(page, 'e2e Pocket')).toHaveAttribute('aria-expanded', 'false');
      await expect(section(page, 'e2e Pocket').getByRole('link')).toHaveCount(0);
      await expect(header(page, 'Ungrouped')).toHaveAttribute('aria-expanded', 'true');
      await expect(section(page, 'Ungrouped').getByRole('link', { name: /Loose/ })).toBeVisible();
      await header(page, 'e2e Pocket').click();
      await expect(section(page, 'e2e Pocket').getByRole('link')).toHaveText([/Filed/]);
      await page.reload();
      await expect(header(page, 'e2e Pocket')).toHaveAttribute('aria-expanded', 'true');
      await expect(section(page, 'e2e Pocket').getByRole('link')).toHaveText([/Filed/]);
    } finally {
      await m.cleanup();
    }
  });

test('a group’s menu: rename it, start a new chat in it, and delete it, its chats to Ungrouped', async ({ page }) => {
  test.setTimeout(60_000);
  await page.goto('/');
  const m = await setUp(page, 'e2e-groups-d', ['Kept one', 'Kept two'], { 'Kept one': 'e2e Old', 'Kept two': 'e2e Old' });
  try {
    await page.goto('/#/chat');
    const actions = (name: string) => list(page).getByRole('button', { name: `Actions for group “${name}”` });

    // Rename, in its header: Enter saves.
    await actions('e2e Old').click();
    await page.getByRole('menu', { name: 'Actions for group “e2e Old”' }).getByRole('menuitem', { name: 'Rename' }).click();
    const name = list(page).getByRole('textbox', { name: 'Group name' });
    await expect(name).toBeFocused();
    await name.fill('e2e Dest');
    await name.press('Enter');
    await expect(header(page, 'e2e Dest')).toBeFocused();
    await expect(section(page, 'e2e Dest').getByRole('link')).toHaveText([/Kept two/, /Kept one/]);

    // New chat in this group: the chat is made there.
    await actions('e2e Dest').click();
    await page.getByRole('menu', { name: 'Actions for group “e2e Dest”' }).getByRole('menuitem', { name: 'New chat in this group' }).click();
    await expect(page).toHaveURL(/#\/chat\/new\?group=\d+$/);
    await expect(page.getByText('in e2e Dest')).toBeVisible();
    const box = page.getByLabel('Message', { exact: true });
    await box.pressSequentially('@e2e-groups-d Where are we?');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/#\/chat\/[0-9A-HJKMNP-TV-Z]{26}$/);
    await expect(section(page, 'e2e Dest').getByRole('link')).toHaveText([/Where are we\?/, /Kept two/, /Kept one/]);

    // Delete: one question, saying its chats go to Ungrouped; none is deleted.
    await actions('e2e Dest').click();
    await page.getByRole('menu', { name: 'Actions for group “e2e Dest”' }).getByRole('menuitem', { name: 'Delete' }).click();
    const ask = page.getByRole('alertdialog', { name: 'Delete the group “e2e Dest”?' });
    await expect(ask).toHaveAccessibleDescription('Its 3 chats move to Ungrouped; none is deleted.');
    await expect(ask.getByRole('button', { name: 'Cancel' })).toBeFocused();
    await ask.getByRole('button', { name: 'Delete group' }).click();
    await expect(section(page, 'e2e Dest')).toHaveCount(0);
    await expect(list(page)).toBeFocused(); // no section below it (no group left): the list
    await expect(list(page).getByRole('link').filter({ hasText: '@e2e-groups-d' })).toHaveText([/Where are we\?/, /Kept two/, /Kept one/]);
    expect((await m.groups()).map((g) => g.name)).not.toContain('e2e Dest');
  } finally {
    await m.cleanup();
  }
});
