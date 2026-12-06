import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';
import type { Page } from '@playwright/test';

// Merging two contacts (ADR 0065, docs/UI.md Contacts): Merge with… on a contact's page, the merge view, Merge,
// Undo from its toast and later from the kept contact's page, a contact changed meanwhile, and an old address. Every
// name here is made up.

type Made = { id: string; name: string };
let mine: string[] = []; // the contacts this test made: deleted after it, whichever of them a merge kept

async function made(page: Page, headers: Record<string, string>, body: Record<string, unknown>): Promise<Made> {
  const res = await page.request.post('/ui/api/contacts', { data: body, headers });
  expect(res.status()).toBe(201);
  const c = await res.json();
  mine.push(c.id);
  return c;
}

/** Each contact the test made, by its own id: one merged away is an alias, which a delete refuses (404 merged), and the
 *  one kept goes by its own id. */
async function cleanup(page: Page, headers: Record<string, string>) {
  for (const id of mine) await page.request.delete(`/ui/api/contacts/${id}`, { headers });
  mine = [];
}

test('merge two contacts from one’s page, the details you choose, then undo from the toast and from the page', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  try {
    const sam = await made(page, headers, { name: 'Sam Lee', email: 'sam@example.net', phone: '+41 79 000 00 01', company: 'Example AG',
      context_md: 'Met at the offsite. <img src=x onerror="window.__pwned=1">', tags: ['work'] });
    const samantha = await made(page, headers, { name: 'Samantha Lee', email: 'samantha@example.org', company: 'Example AG', role: 'CFO',
      context_md: 'Prefers email.', tags: ['finance'] });
    await page.request.post(`/ui/api/contacts/${sam.id}/history`, { data: { text: 'Lunch in Bern' }, headers });
    await made(page, headers, { name: 'Bea Rossi' });

    await page.goto(`/#/contacts/${sam.id}`);
    await expect(page.getByRole('heading', { name: 'Sam Lee', level: 1 })).toBeVisible();
    await page.getByRole('button', { name: 'Merge with…' }).click();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}/merge$`));
    await expect(page.getByRole('heading', { name: 'Merge Sam Lee with…' })).toBeFocused();
    const find = page.getByLabel('Find the other contact');
    await find.fill('nobody');
    await expect(page.getByText('No other contact matches.')).toBeVisible();
    await find.fill('samantha');
    await expect(page.getByText('1 contact; Enter opens the first, Samantha Lee')).toBeVisible();
    await find.press('Enter'); // the first match, by keyboard
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}/merge/${samantha.id}$`));

    // The view: both side by side, the older kept by default, each detail's default, the joined context, as text.
    await expect(page.getByRole('heading', { name: 'Merge Sam Lee and Samantha Lee' })).toBeFocused();
    const stays = page.getByRole('group', { name: 'Which one stays' });
    await expect(stays.getByRole('radio', { name: /Sam Lee/ })).toBeChecked();
    await expect(page.getByRole('group', { name: 'Role' }).getByRole('radio', { name: 'CFO' })).toBeChecked(); // an empty one never wins
    await expect(page.getByRole('group', { name: 'Phone' }).getByRole('radio', { name: '+41 79 000 00 01' })).toBeChecked();
    const context = page.getByLabel('Context');
    await expect(context).toHaveValue(/Prefers email\.\n\nMet at the offsite\. <img src=x onerror="window.__pwned=1">/);
    await expect(page.getByText(/of 30,000 bytes/)).toBeVisible();
    // Enter on a radio never merges: only the Merge button does. Counted from here to the Merge click below.
    let posts = 0;
    page.on('request', (r) => { if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/merge')) posts++; });
    await page.getByRole('group', { name: 'Company' }).getByRole('radio').first().focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}/merge/${samantha.id}$`));
    for (const c of [sam, samantha]) expect((await (await page.request.get(`/ui/api/contacts/${c.id}`)).json()).id).toBe(c.id);
    await expect(page.getByText('1 history entry of Sam Lee moves to Samantha Lee, as it is.')).toHaveCount(0); // Sam stays by default
    // Keep Samantha instead, and Sam's email; the context too long, then fine.
    await stays.getByRole('radio', { name: /Samantha Lee/ }).check();
    await expect(page.getByText('1 history entry of Sam Lee moves to Samantha Lee, as it is.')).toBeVisible();
    await page.getByRole('group', { name: 'Email' }).getByRole('radio', { name: 'sam@example.net' }).check();
    await context.fill('x'.repeat(20_001));
    await expect(page.getByText('20,001 characters: at most 20,000. Shorten it to merge.')).toBeVisible();
    await expect(page.getByRole('status').filter({ hasText: 'The context is over a contact’s limit' })).toHaveCount(1); // said once
    const button = page.getByRole('button', { name: 'Merge', exact: true });
    await expect(button).toHaveAttribute('aria-disabled', 'true'); // still reachable, saying why
    await expect(button).toHaveAccessibleDescription('20,001 characters: at most 20,000. Shorten it to merge.');
    await button.focus(); // reachable by keyboard (Playwright won't click what's aria-disabled)
    await page.keyboard.press('Enter');
    await expect(context).toBeFocused(); // nothing sent: the context to shorten
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}/merge/${samantha.id}$`));
    await context.fill('Prefers email. Met at the offsite.');
    await expect(button).toHaveAttribute('aria-disabled', 'false');
    expect(posts, 'a merge sent before the Merge click').toBe(0);
    await page.getByRole('button', { name: 'Merge', exact: true }).click();

    // The kept contact opens, its heading focused, with Undo in the toast; the old address leads to it.
    await expect(page).toHaveURL(new RegExp(`#/contacts/${samantha.id}$`));
    await expect(page.getByRole('heading', { name: 'Samantha Lee', level: 1 })).toBeFocused();
    await expect(page.getByLabel('Email')).toHaveValue('sam@example.net');
    await expect(page.getByRole('region', { name: 'History' }).getByText('Lunch in Bern')).toBeVisible();
    await expect(page.getByText(/Merged from Sam Lee,/)).toBeVisible();
    await expect(page.getByRole('link', { name: /^Sam Lee/ })).toHaveCount(0); // gone from the list beside
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
    const toast = page.locator('.toast').filter({ hasText: 'Merged Sam Lee into Samantha Lee' });
    await toast.getByRole('button', { name: 'Undo' }).click();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}$`)); // the one that came back opens
    await expect(page.getByRole('heading', { name: 'Sam Lee', level: 1 })).toBeFocused();
    await expect(page.locator('.toast').filter({ hasText: 'Sam Lee is back on its own.' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'History' }).getByText('Lunch in Bern')).toBeVisible();

    // Merged again, then undone later from the kept contact's page.
    await page.goto(`/#/contacts/${sam.id}/merge/${samantha.id}`);
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}$`)); // Sam stays by default, the older one
    await expect(page.getByRole('heading', { name: 'Samantha Lee', level: 1 })).toBeFocused(); // the newer name, by default
    await page.goto(`/#/contacts/${samantha.id}`); // an old address: the contact it is now, at its own address
    await expect(page).toHaveURL(new RegExp(`#/contacts/${sam.id}$`));
    await page.getByRole('button', { name: 'Undo the merge' }).click();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${samantha.id}$`));
    await expect(page.getByRole('heading', { name: 'Samantha Lee', level: 1 })).toBeFocused();
    await expect(page.getByText(/Merged from/)).toHaveCount(0);
  } finally {
    await cleanup(page, headers);
  }
});

test('a contact changed since the merge view opened: nothing merged, what changed shown, and a look again', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  try {
    const ana = await made(page, headers, { name: 'Ana Novak', email: 'ana@example.org' });
    const twin = await made(page, headers, { name: 'Ana Novák', company: 'Example AG' });
    await page.goto(`/#/contacts/${ana.id}/merge/${twin.id}`);
    await expect(page.getByRole('heading', { name: 'Merge Ana Novak and Ana Novák' })).toBeFocused();
    const name = page.getByRole('group', { name: 'Name' });
    await name.getByRole('radio', { name: 'Ana Novak' }).check(); // your choices: kept on Look again while they mean the same
    await page.getByLabel('Context').fill('Edited in the view.');
    await page.request.patch(`/ui/api/contacts/${twin.id}`, { data: { role: 'Designer' }, headers });
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    const alert = page.getByRole('alert');
    await expect(alert).toContainText('Nothing was merged: a contact changed since you opened this.');
    await expect(alert).toContainText('Ana Novák’s role changed');
    await expect(alert).toBeFocused();
    await page.getByRole('button', { name: 'Look again' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Looked again: the role changed, so it’s back to loam’s default.' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Role' }).getByRole('radio', { name: 'Designer' })).toBeChecked();
    await expect(name.getByRole('radio', { name: 'Ana Novak' })).toBeChecked();
    await expect(page.getByLabel('Context')).toHaveValue('Edited in the view.');
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${ana.id}$`));
    await expect(page.getByRole('heading', { name: 'Ana Novak', level: 1 })).toBeFocused();
    await expect(page.getByLabel('Role')).toHaveValue('Designer');
  } finally {
    await cleanup(page, headers);
  }
});

test('a merge whose answer was lost is done when sent again; offline, nothing is sent', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  try {
    const ana = await made(page, headers, { name: 'Ana Novak' });
    const twin = await made(page, headers, { name: 'Ana N.' });
    await page.goto(`/#/contacts/${ana.id}/merge/${twin.id}`);
    await page.getByRole('group', { name: 'Name' }).getByRole('radio', { name: 'Ana Novak' }).check();
    // The merge lands, its answer doesn't: the page says it may have merged; sent again, loam says it's merged into the one
    // chosen, which is done, not an error.
    let lost = false;
    await page.route('**/ui/api/contacts/*/merge', async (route) => {
      if (route.request().method() !== 'POST' || lost) return route.continue();
      lost = true;
      await route.fetch();
      await route.abort('connectionreset');
    });
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page.getByRole('alert')).toContainText('loam didn’t answer, so it may have merged them or not.');
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${ana.id}$`));
    await expect(page.locator('.toast').filter({ hasText: 'Merged Ana N. into Ana Novak' })).toBeVisible();
    await expect(page.getByText(/Merged from Ana N\.,/)).toBeVisible(); // Undo stays on the page

    const bea = await made(page, headers, { name: 'Bea Rossi' });
    const bo = await made(page, headers, { name: 'Bo Rossi' });
    await page.goto(`/#/contacts/${bea.id}/merge/${bo.id}`);
    await expect(page.getByRole('heading', { name: 'Merge Bea Rossi and Bo Rossi' })).toBeFocused();
    let sent = 0;
    page.on('request', (r) => { if (r.method() === 'POST' && r.url().endsWith('/merge')) sent++; });
    await page.context().setOffline(true);
    await page.evaluate(() => window.dispatchEvent(new Event('offline')));
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page.getByRole('alert')).toContainText('a merge needs loam to answer');
    await page.context().setOffline(false);
    expect(sent).toBe(0);
  } finally {
    await page.context().setOffline(false);
    await cleanup(page, headers);
  }
});

test('a deleted contact’s address says so; the merge view works on a phone', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  try {
    const gone = await made(page, headers, { name: 'Cleo Gone' });
    await page.request.delete(`/ui/api/contacts/${gone.id}`, { headers });
    await page.goto(`/#/contacts/${gone.id}`);
    await expect(page.getByRole('heading', { name: 'This contact was deleted' })).toBeFocused();

    await page.setViewportSize({ width: 390, height: 800 });
    const ana = await made(page, headers, { name: 'Ana Novak', email: 'ana@example.org' });
    const twin = await made(page, headers, { name: 'Ana Novák', email: 'ana.n@example.org' });
    await page.goto(`/#/contacts/${ana.id}/merge/${twin.id}`);
    const email = page.getByRole('group', { name: 'Email' });
    const [left, right] = [email.locator('label').first(), email.locator('label').last()];
    const [a, b] = [await left.boundingBox(), await right.boundingBox()];
    expect(b!.y).toBeGreaterThan(a!.y + a!.height - 1); // one above the other
    expect(b!.x + b!.width).toBeLessThanOrEqual(390);
    await right.click();
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page.getByLabel('Email')).toHaveValue('ana.n@example.org');
  } finally {
    await cleanup(page, headers);
  }
});

test('names and details an agent wrote are text everywhere in a merge, and Back after it leads to the contact kept', async ({ page }) => {
  const hostile = 'Eve <img src=x onerror="window.__pwned=1"> [x](javascript:alert(1))';
  await page.goto('/');
  const headers = await writeHeaders(page);
  try {
    const eve = await made(page, headers, { name: hostile, company: '<b>Evil</b> AG' });
    const two = await made(page, headers, { name: 'Eve Two', email: 'eve@example.org' });
    await page.goto(`/#/contacts/${eve.id}`);
    await page.getByRole('button', { name: 'Merge with…' }).click();
    await expect(page.getByRole('heading', { level: 1, name: `Merge ${hostile} with…` })).toBeFocused();
    await page.getByLabel('Find the other contact').fill('two');
    await page.locator('.picks').getByRole('link', { name: /Eve Two/ }).click();
    await expect(page.getByRole('heading', { level: 1, name: `Merge ${hostile} and Eve Two` })).toBeFocused();
    await page.getByRole('group', { name: 'Which one stays' }).getByRole('radio', { name: /Eve Two/ }).check();
    await expect(page.getByRole('group', { name: 'Name' }).getByRole('radio', { name: hostile })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Company' }).getByRole('radio', { name: '<b>Evil</b> AG' })).toBeVisible();
    await page.getByRole('group', { name: 'Name' }).getByRole('radio', { name: 'Eve Two' }).check();
    await expect(page.getByRole('region', { name: 'What else the merge does' })).toContainText(`0 history entries of ${hostile} move to Eve Two`);
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await expect(page.locator('.toast').filter({ hasText: `Merged ${hostile} into Eve Two` })).toBeVisible();
    await expect(page.getByText(`Merged from ${hostile},`)).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
    await expect(page.locator('img[src="x"], .page b')).toHaveCount(0);
    await page.goBack(); // the picker of a contact merged away: the contact kept, at its own address
    await expect(page).toHaveURL(new RegExp(`#/contacts/${two.id}$`));
  } finally {
    await cleanup(page, headers);
  }
});

test('Merge with… opens for a contact the list doesn’t hold, and finds another past it', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  try {
    const old = await made(page, headers, { name: 'Olga Old' });
    const older = await made(page, headers, { name: 'Olga Older' });
    await made(page, headers, { name: 'Abe Decoy' }); // first in the list before anything is typed
    // The list beside, as if Olga Old were past its 500: the picker asks loam who she is, and stays.
    await page.route('**/ui/api/contacts?limit=500', async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      // Both past it: the picker's search asks loam, not the list.
      await route.fulfill({ response: res, json: { ...body, contacts: body.contacts.filter((c: Made) => !c.name.startsWith('Olga')) } });
    });
    await page.goto(`/#/contacts/${old.id}/merge`);
    await expect(page.getByRole('heading', { level: 1, name: 'Merge Olga Old with…' })).toBeFocused();
    await expect(page).toHaveURL(new RegExp(`#/contacts/${old.id}/merge$`));
    await page.getByLabel('Find the other contact').fill('older');
    await expect(page.locator('.picks').getByRole('link', { name: /Olga Older/ })).toBeVisible();
    // Typed fast and Enter at once: the first match of what's typed, once loam answers it, never one shown before.
    const find = page.getByLabel('Find the other contact');
    await find.fill('');
    await expect(page.locator('.picks').getByRole('link').first()).toBeVisible();
    await find.pressSequentially('older');
    await find.press('Enter');
    await expect(page).toHaveURL(new RegExp(`#/contacts/${old.id}/merge/${older.id}$`));
  } finally {
    await page.unroute('**/ui/api/contacts?limit=500');
    await cleanup(page, headers);
  }
});

test('suggested merges in your Inbox: loam’s and an agent’s, o opens the merge view with it, x says not the same, for good',
  async ({ page, playwright, baseURL }) => {
    const markup = '<img src=x onerror="window.__pwned=1"> [a link](javascript:void(0)) **bold**'; // a bidi override: refused (422)
    await page.goto('/');
    const headers = await writeHeaders(page);
    const agent = (await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-suggest', scopes: ['read', 'write', 'contacts'], clearance: 'private', code: await freshCode() } })).json()).id;
    const { token } = await (await page.request.post(`/ui/api/agents/${agent}/tokens`, { headers })).json();
    const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    try {
      await made(page, headers, { name: 'Ana Novak', email: 'ana@example.org' });
      await made(page, headers, { name: 'A. Novak', email: 'ANA@example.org' }); // loam's check: the same email
      const bea = await made(page, headers, { name: 'Bea Rossi' });
      const bo = await made(page, headers, { name: 'Bo Rossi' });
      const suggest = () => api.post(`/api/v1/contacts/${bea.id}/merge-suggestions`, { headers: { Authorization: `Bearer ${token}` },
        data: { other_id: bo.id, reason: markup } });
      expect((await suggest()).status()).toBe(202);

      await page.goto('/#/inbox');
      const list = page.getByRole('list', { name: 'Inbox' });
      const loams = list.locator(':scope > li').filter({ hasText: 'Same email' });
      const agents = list.locator(':scope > li').filter({ hasText: 'Same person? Bea Rossi · Bo Rossi' });
      await expect(loams).toContainText(/Same person\? (Ana Novak · A\. Novak|A\. Novak · Ana Novak)/);
      await expect(loams).toContainText('loam');
      await expect(agents.getByText(markup, { exact: true })).toBeVisible(); // the reason as text
      expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();

      // Not the same, with a note: gone, and the agent is refused for good.
      await agents.getByRole('button', { name: 'Not the same', exact: true }).focus();
      await expect(page.getByText('o Merge… · x Not the same · Shift X with a note', { exact: true })).toBeVisible();
      await page.keyboard.press('Shift+X');
      const note = page.getByRole('textbox', { name: 'Your note' });
      await expect(note).toBeFocused();
      await expect(note).toHaveAccessibleDescription('Goes to memory, for the agents that read your profile'); // ADR 0065 §5
      await note.fill('Brothers');
      await note.press('Enter');
      await expect(page.getByRole('status').filter({ hasText: 'Not the same: never suggested again' })).toBeVisible();
      await expect(agents).toHaveCount(0);
      const again = await suggest();
      expect([again.status(), (await again.json()).error.code]).toEqual([409, 'dismissed']);

      // o opens the merge view with it; merging settles it.
      await loams.getByRole('button', { name: 'Merge…' }).focus();
      await page.keyboard.press('o');
      await expect(page).toHaveURL(/#\/contacts\/[0-9A-Z]{26}\/merge\/[0-9A-Z]{26}\/review\/\d+$/);
      await expect(page.getByRole('heading', { level: 1, name: /^Merge / })).toBeFocused();
      await page.getByRole('button', { name: 'Merge', exact: true }).click();
      await expect(page.locator('.toast').filter({ hasText: /^Merged / })).toBeVisible();
      await page.goto('/#/inbox');
      await expect(loams).toHaveCount(0);
      const settled = (await (await page.request.get('/ui/api/contact-reviews?state=settled')).json()).reviews as { kind: string; outcome: string; note: string | null }[];
      expect(settled.filter((r) => r.kind === 'merge').map((r) => [r.outcome, r.note]).sort()).toEqual([['dismissed', 'Brothers'], ['merged', null]]);
    } finally {
      await api.dispose();
      await page.request.delete(`/ui/api/agents/${agent}`, { headers });
      await cleanup(page, headers);
    }
  });
