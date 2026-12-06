import { expect, test } from './fixtures';
import { removeChats, writeHeaders } from './helpers';

// Archive a chat (ADR 0020's amendment): from its header, with Undo; Archived (N) at the list's end; found by
// search, marked; your message brings it back. Delete asks in a modal dialog, the focus on Cancel.

test('archive a chat from its header and undo it; an archived one is found, marked, and a message brings it back; delete asks first',
  async ({ page }) => {
    test.setTimeout(60_000);
    await page.goto('/');
    const headers = await writeHeaders(page);
    const made = await page.request.post('/ui/api/agents', { data: { name: 'e2e-archive', description: 'Never answers', scopes: ['write'] }, headers });
    expect(made.status()).toBe(201);
    const agentId = (await made.json()).id as number;
    const word = `wombat${Date.now()}`;
    const chat = async (text: string) => (await (await page.request.post('/ui/api/chat/conversations', { data: { agent_id: agentId, text }, headers })).json()).id as string;
    try {
      const kept = await chat('Keep this one');
      const id = await chat(`Plan the ${word} trip`);
      await page.goto(`/#/chat/${id}`);
      const talk = page.getByRole('region', { name: `Plan the ${word} trip` });
      const chats = page.getByRole('navigation', { name: 'Chats' });
      const rows = chats.getByRole('link').filter({ hasText: '@e2e-archive' }); // this spec's: another's may be there
      await expect(rows).toHaveCount(2);

      // Archive from the header: out of the list, into Archived (1); the chat stays open, saying so. Undo puts it back.
      await talk.getByRole('button', { name: 'Archive chat' }).click();
      await expect(page.getByText(`Archived “Plan the ${word} trip”: its reply will land in Archived`)).toBeVisible(); // its turn waits
      await expect(talk.getByRole('button', { name: 'Unarchive chat' })).toBeFocused(); // the same button, turned
      await expect(rows).toHaveCount(1);
      await expect(talk.getByText('Archived. Sending a message brings it back to the list.')).toBeVisible();
      await page.getByRole('button', { name: 'Undo' }).click();
      await expect(rows).toHaveCount(2);
      await expect(chats.getByRole('button', { name: /^Archived/ })).toHaveCount(0);
      await expect(talk.getByRole('button', { name: 'Archive chat' })).toBeVisible();

      // Archived again: Archived (1) shows it, in place, and hides it again.
      await talk.getByRole('button', { name: 'Archive chat' }).click();
      await expect(rows).toHaveCount(1);
      const more = chats.getByRole('button', { name: 'Archived (1)' });
      await expect(more).toHaveAttribute('aria-expanded', 'false');
      await more.click();
      await expect(chats.getByRole('list', { name: 'Archived chats' }).getByRole('link', { name: new RegExp(word) })).toBeVisible();
      await chats.getByRole('button', { name: 'Hide archived' }).click();
      await expect(chats.getByRole('list', { name: 'Archived chats' })).toHaveCount(0);

      // Search still finds it, marked archived; opened, a message brings it back to the list.
      await page.goto(`/#/chat/${kept}`);
      await page.getByRole('navigation', { name: 'Main' }).waitFor();
      await page.keyboard.press('ControlOrMeta+k');
      await page.getByRole('combobox', { name: 'Search' }).fill(word);
      const found = page.getByRole('listbox', { name: 'Found' }).getByRole('group', { name: 'Chats' }).getByRole('option');
      await expect(found).toContainText('archived');
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(new RegExp(`#/chat/${id}$`));
      await expect(talk.getByText('Archived. Sending a message brings it back to the list.')).toBeVisible();
      const box = page.getByLabel('Message', { exact: true });
      await box.fill('Back to this');
      await box.press('Enter');
      await expect(talk.getByText('Archived. Sending a message brings it back to the list.')).toHaveCount(0);
      await expect(rows).toHaveCount(2);
      await expect(chats.getByRole('button', { name: /^Archived/ })).toHaveCount(0);

      // Delete asks in a modal dialog, the focus on Cancel: Esc and Cancel keep the chat, Delete chat deletes it.
      const ask = page.getByRole('alertdialog', { name: `Delete “Plan the ${word} trip” for good, with all its messages and files?` });
      await talk.getByRole('button', { name: 'Delete chat' }).click();
      await expect(ask).toBeVisible();
      await expect(ask).toHaveAccessibleDescription('Its runs stay in the agent’s run log.');
      await expect(ask.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await page.keyboard.press('ControlOrMeta+k'); // a modal holds the page: no search over it
      await expect(page.getByRole('dialog', { name: 'Search' })).toHaveCount(0);
      await page.keyboard.press('Escape');
      await expect(ask).toBeHidden();
      await expect(talk.getByRole('button', { name: 'Delete chat' })).toBeFocused(); // back where it was
      await talk.getByRole('button', { name: 'Delete chat' }).click();
      await ask.getByRole('button', { name: 'Delete chat' }).click();
      await expect(page).toHaveURL(/#\/chat$/);
      await expect(rows).toHaveCount(1);
    } finally {
      await removeChats(page, agentId);
      await page.request.delete(`/ui/api/agents/${agentId}`, { headers });
    }
  });
