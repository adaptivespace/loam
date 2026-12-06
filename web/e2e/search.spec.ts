import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { createGoal, openPage, removeChats, writeHeaders } from './helpers';

/** POST as the owner, with the CSRF header the SPA would send. */
async function post(page: Page, path: string, data: unknown) {
  const res = await page.request.post(`/ui/api${path}`, { data, headers: await writeHeaders(page) });
  expect(res.ok()).toBe(true);
  return res.json();
}

/** The app is up (its sidebar is there): a shortcut pressed while it's still starting goes nowhere, as on main. */
const ready = (page: Page) => page.getByRole('navigation', { name: 'Main' }).waitFor();

test('Ctrl/Cmd+K searches everything, grouped, and opens a goal or a contact', async ({ page }) => {
  await page.goto('/');
  const word = `quokka${Date.now()}`; // only in what this spec writes
  await createGoal(page, { title: 'Book the ferry', horizon: 'month', date: '2027-04-01', notes_md: `Ask about the ${word} island` });
  const other = await createGoal(page, { title: 'Pack', horizon: 'week', date: '2027-05-03' });
  await post(page, `/goals/${other.id}/comments`, { body_md: `Sunscreen for the ${word} walk` });
  const contact = await post(page, '/contacts', { name: 'Rottnest Ranger' });
  await post(page, `/contacts/${contact.id}/history`, { text: `Talked about ${word} spotting` });

  await ready(page);
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type(word.slice(0, 8)); // a prefix of the word is enough
  const results = page.getByRole('listbox', { name: 'Found' });
  await expect(results.getByRole('group')).toHaveText([/Goals.*Book the ferry/s, /Comments.*Pack/s, /Contacts.*Rottnest Ranger/s]);
  await expect(results.getByRole('group', { name: 'Goals' }).locator('mark')).toHaveText(word);
  await expect(results.locator('[role=option] button, [role=option] a')).toHaveCount(0); // an option holds no control
  const again = page.getByRole('button', { name: 'Plan “Book the ferry” again' });
  await expect(again).toContainText('Plan “Book the ferry” again…'); // the chosen goal's, below, by name
  // On its way down to it the pointer passes the comment and the contact: they aren't chosen in passing.
  await results.getByRole('option').first().hover();
  const target = (await again.boundingBox())!;
  await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 8 });
  await page.waitForTimeout(300);
  await expect(again).toBeVisible();

  // Enter on the first hit: the goal, in its column, highlighted.
  await page.keyboard.press('Enter');
  const month = page.getByRole('region', { name: 'Month' });
  await expect(month.getByRole('button', { name: /Month: Apr 2027/ })).toBeVisible();
  await expect(month.getByRole('option', { name: /Book the ferry/ })).toHaveAttribute('aria-selected', 'true');

  // The contact: down twice, Enter opens its sheet.
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type(word);
  await expect(results.getByRole('option')).toHaveCount(3);
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`#/contacts/${contact.id}$`));
  await expect(page.getByRole('heading', { name: 'Rottnest Ranger' })).toBeVisible();
});

test('a message a search opens is marked on its account’s page, even one older than the page lists', async ({ page }) => {
  // No mail server here (email.spec.ts): a real account, and its messages as loam's routes would answer them.
  await page.goto('/');
  const account = await post(page, '/accounts', { code: await freshCode(), connector: 'imap-smtp', name: 'e2e-search@private', type: 'yours',
    config: { imap_host: 'imap.example.org' }, secret_refs: { imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' } });
  try {
    const message = (id: number, subject: string) => ({ id, account_id: account.id, account: account.name, channel: 'email', resource_id: 1,
      resource: 'Inbox', conversation: `c${id}`, provenance: 'unknown', trust: 'From someone loam can’t vouch for.', from: 'eve@example.org',
      evidence: null, to: [], cc: [], date: '2026-10-01T09:00:00.000Z', message_id: null, in_reply_to: null, attachments: [],
      content: { subject, snippet: 'From the trip' } });
    await page.route(`**/ui/api/accounts/${account.id}/messages?limit=20`, (r) => r.fulfill({ json: { messages: [message(90, 'Newer')] } }));
    let asked = 0;
    await page.route(`**/ui/api/accounts/${account.id}/messages/91`, (r) => (asked++, r.fulfill({ json: message(91, 'Photos from the trip') })));
    await page.goto(`/#/settings/channels/${account.id}/91`);
    const list = page.getByRole('list', { name: 'Messages' });
    await expect(list.getByRole('listitem')).toHaveCount(2);
    await expect(list.locator('li[aria-current="true"]')).toContainText('Photos from the trip');
    await expect(list.locator('li[aria-current="true"]')).toBeInViewport();
    expect(asked).toBe(1); // once the latest are in, not before and again after
  } finally {
    const res = await page.request.delete(`/ui/api/accounts/${account.id}`, { headers: await writeHeaders(page) });
    expect.soft(res.ok(), `cleanup: DELETE account ${account.id}: ${res.status()}`).toBe(true);
  }
});

test('an event is found by its description and opens its details', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  // The published feed of loam.ts, which has the word in one event's description only.
  const made = await post(page, '/integrations', { code: await freshCode(), kind: 'ics', name: 'Search feed', permission: 'read', secret_refs: { url: 'E2E_ICS_URL' } });
  try {
    await post(page, `/integrations/${made.id}/discover`, {});
    expect((await page.request.patch(`/ui/api/integrations/${made.id}`, { data: { enabled: true }, headers })).ok()).toBe(true);
    await expect.poll(async () => (await (await page.request.get('/ui/api/search?q=wombat')).json()).groups.length, { timeout: 15_000 }).toBe(1);

    await ready(page);
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type('wombat');
    const found = page.getByRole('listbox', { name: 'Found' }).getByRole('group', { name: 'Events' });
    await expect(found.getByRole('option').first()).toContainText('E2E planning');
    await expect(found.locator('mark').first()).toHaveText('wombat');
    await page.keyboard.press('Enter');
    const details = page.getByRole('dialog', { name: 'Event details' });
    await expect(details).toContainText('E2E planning');
    await expect(details).toContainText('Dial-in code wombat 4471');
    await page.keyboard.press('Escape');

    // From Calendar the details open over it, which stays.
    await openPage(page, 'Plan', 'Calendar');
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type('wombat');
    await expect(found.getByRole('option').first()).toContainText('E2E planning');
    await page.keyboard.press('Enter');
    await expect(details).toContainText('E2E planning');
    await expect(page).toHaveURL(/#\/calendar$/);
    await expect(page.getByRole('group', { name: 'Focus' })).toBeVisible();
    await page.keyboard.press('Escape');
  } finally {
    const res = await page.request.delete(`/ui/api/integrations/${made.id}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE integration ${made.id}: ${res.status()}`).toBe(true);
  }
});

test('a chat message is found and opens its conversation there, scrolled to it', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const word = `bilby${Date.now()}`;
  const agent = await post(page, '/agents', { name: 'e2e-search-chat', description: 'Never answers', scopes: ['write'] });
  try {
    // Your first message has the word; the turns after it (none answered: no run here) push it out of view at the end.
    const chat = await post(page, '/chat/conversations', { agent_id: agent.id, text: `Where do we see the ${word}?` });
    for (let i = 1; i <= 8; i++) await post(page, `/chat/conversations/${chat.id}/messages`, { text: `Later note ${i}\n\n\n\n\nend of ${i}` });

    await ready(page);
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type(word);
    const results = page.getByRole('listbox', { name: 'Found' });
    await expect(results.getByRole('group')).toHaveText([new RegExp(`Chats.*Where do we see the ${word}`, 's'), /Chat messages.*Where do we see/s]);
    await expect(results.getByRole('group', { name: 'Chat messages' }).locator('mark')).toHaveText(word);
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(new RegExp(`#/chat/${chat.id}$`)); // the address is the chat's again
    const talk = page.getByRole('region', { name: `Where do we see the ${word}?` });
    const first = talk.getByRole('listitem').filter({ hasText: word });
    await expect(first).toHaveClass(/flash/);
    await expect(first).toBeInViewport();
    await expect(talk.getByText('end of 8')).not.toBeInViewport(); // not the chat's end, where it opens otherwise

    // The chat's own hit opens it at its end, as its link in the list does.
    await page.goto('/#/chat');
    await ready(page);
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type(word);
    await expect(results.getByRole('option')).toHaveCount(2);
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(new RegExp(`#/chat/${chat.id}$`));
    await expect(talk.getByText('end of 8')).toBeInViewport();
  } finally {
    await removeChats(page, agent.id); // chat.spec.ts starts from none
    const res = await page.request.delete(`/ui/api/agents/${agent.id}`, { headers });
    expect.soft(res.ok(), `cleanup: DELETE agent ${agent.id}: ${res.status()}`).toBe(true);
  }
});

test('Ctrl/Cmd+K searches from every page, also from a text field, never over a dialog', async ({ page }) => {
  await page.goto('/');
  const word = `numbat${Date.now()}`;
  await createGoal(page, { title: 'Count the numbats', horizon: 'month', date: '2027-06-01', notes_md: `About the ${word} survey` });
  const contact = await post(page, '/contacts', { name: 'Survey lead', context_md: `Runs the ${word} count` });
  const palette = page.getByRole('dialog', { name: 'Search' });
  const results = page.getByRole('listbox', { name: 'Found' });

  // Contacts, from its own search field: the shortcut opens the palette and types nothing into the field; Escape gives
  // the field its focus back.
  await page.goto('/#/contacts');
  const field = page.getByLabel('Find a contact');
  await field.click();
  await page.keyboard.press('ControlOrMeta+k');
  await expect(palette).toBeVisible();
  await expect(field).toHaveValue('');
  await page.keyboard.press('Escape');
  await expect(palette).toHaveCount(0);
  await expect(field).toBeFocused();

  // Plan again… (Shift+Enter) from there: the board, with its picker for the goal.
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type(word);
  await expect(results.getByRole('option')).toHaveCount(2);
  await page.keyboard.press('Shift+Enter');
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('dialog', { name: 'Plan goal again' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Plan goal again' })).toHaveCount(0);

  // A contact opened from there: its sheet in the detail, the list and its field beside it, and focus never went back
  // to the field on the way.
  await page.goto('/#/contacts');
  await field.click();
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type(word);
  await expect(results.getByRole('option')).toHaveCount(2);
  await field.evaluate((el) => el.addEventListener('focus', () => ((window as unknown as { refocused?: boolean }).refocused = true)));
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`#/contacts/${contact.id}$`));
  await expect(page.getByRole('heading', { name: 'Survey lead' })).toBeVisible();
  await expect(field).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { refocused?: boolean }).refocused ?? false)).toBe(false);

  await page.goto('/#/contacts');
  await field.click();
  await page.keyboard.press('ControlOrMeta+k');
  await expect(palette).toBeVisible();
  await page.keyboard.type(word);
  await expect(results.getByRole('option')).toHaveCount(2);
  await page.keyboard.press('Enter'); // the goal: the board, its column there, the goal selected
  await expect(page).toHaveURL(/#\/$/);
  const month = page.getByRole('region', { name: 'Month' });
  await expect(month.getByRole('option', { name: /Count the numbats/ })).toHaveAttribute('aria-selected', 'true');

  // Settings: the contact opens in its sheet.
  await page.goto('/#/settings/tags');
  await ready(page);
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type(word);
  await expect(results.getByRole('option')).toHaveCount(2);
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`#/contacts/${contact.id}$`));
  await expect(page.getByRole('heading', { name: 'Survey lead' })).toBeVisible();

  // The Reader: it opens, and Escape closes it.
  await page.goto('/#/reader');
  await ready(page);
  await page.keyboard.press('ControlOrMeta+k');
  await expect(palette).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(palette).toHaveCount(0);

  // Never over a dialog: the shortcuts overlay (a modal layer) on the board, and any page's aria-modal dialog.
  await page.goto('/');
  await page.getByRole('region', { name: 'Day' }).waitFor();
  await page.keyboard.press('?');
  await page.keyboard.press('ControlOrMeta+k');
  await expect(palette).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.goto('/#/contacts');
  await ready(page); // so it's the dialog that keeps the palette closed, not a page still starting
  await page.evaluate(() => {
    const d = Object.assign(document.createElement('div'), { id: 'held' });
    d.setAttribute('role', 'dialog');
    d.setAttribute('aria-modal', 'true');
    document.body.append(d);
  });
  await page.keyboard.press('ControlOrMeta+k');
  await expect(palette).toHaveCount(0);
  await page.keyboard.press('?'); // nor the shortcuts, which `?` opens on every page (docs/UI.md rule 20)
  await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toHaveCount(0);
  await page.evaluate(() => document.getElementById('held')?.remove());
  await page.keyboard.press('ControlOrMeta+k');
  await expect(palette).toBeVisible();
});
