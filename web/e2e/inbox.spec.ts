// Your Inbox. Entries come from a source; here the test server adds them (POST /e2e/unplanned), since loam has no
// route that does. One is placed on This week, which makes the goal, and another dismissed, which makes nothing; the
// sidebar's badge counts what's left. On a desktop by tap and by key, and at 360 px by tap with no horizontal scroll.
// Each test leaves no entry and no goal behind. Contact decisions wait in the same list, under Needs you:
// an agent's moments, sent through the API as an agent sends them, added to a contact, made a contact of their own, or
// ignored.
import type { Page } from '@playwright/test';
import { periodStart } from '../src/lib/periods';
import { expect, freshCode, test } from './fixtures';
import { openPage, removeGoals, savedGoals, todayInLoam, writeHeaders } from './helpers';

const REVIEW = 'E2E inbox: review @assistant’s pull request';
const NOT_MINE = 'E2E inbox: not for me';

test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/unplanned');
  expect.soft(res.ok(), `cleanup: DELETE /e2e/unplanned: ${res.status()}`).toBe(true);
  await removeGoals(page, (t) => t.startsWith('E2E inbox'));
});

async function seed(page: Page) {
  const entries = [
    { source: 'github', key: 'owner/project#1', title: REVIEW, link: 'https://github.com/owner/project/pull/1', tags: ['work'], horizon: 'week' },
    { source: 'github', key: 'owner/project#2', title: NOT_MINE },
  ];
  for (const data of entries) expect((await page.request.post('/e2e/unplanned', { data })).ok()).toBe(true);
}

const rows = (page: Page) => page.getByRole('list', { name: 'Inbox' }).locator(':scope > li'); // a decision's candidates are a list of their own
const choices = (page: Page, title: string) => page.getByRole('group', { name: `Place “${title}”` });

/** The goal placing made: on this week, yours, unassigned, the title as it came. Polled: an entry leaves the list as
 *  you place or dismiss it, before the server has it (lib/unplanned's take). */
async function placedOnThisWeek(page: Page) {
  await expect.poll(async () => (await savedGoals(page)).find((g) => g.title === REVIEW)).toMatchObject({
    horizon: 'week', period_start: periodStart('week', todayInLoam()), tags: ['work'], assignee_id: null,
    notes_md: 'https://github.com/owner/project/pull/1' });
  await expect.poll(async () => (await (await page.request.get('/ui/api/unplanned?state=dismissed')).json()).entries
    .map((e: { title: string }) => e.title)).toEqual([NOT_MINE]);
  expect((await savedGoals(page)).filter((g) => g.title === NOT_MINE)).toEqual([]);
}

test('place one entry on This week and dismiss another; the badge counts what is left', async ({ page }) => {
  await seed(page);
  await page.goto('/');
  const inbox = page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: /Inbox/ });
  await expect(inbox).toContainText('2');
  await inbox.click();
  await expect(page.getByRole('heading', { name: 'Inbox', level: 1 })).toBeVisible();
  await expect(rows(page)).toHaveCount(2);
  await expect(rows(page).first()).toContainText(NOT_MINE); // newest first

  const review = rows(page).filter({ hasText: REVIEW });
  await expect(review.getByText('github', { exact: true })).toBeVisible();
  await expect(review.getByText('#work')).toBeVisible();
  await expect(review.getByRole('link')).toHaveCount(0); // no link out: the source says where it came from (docs/UI.md, Inbox)
  await expect(review.locator('time')).toHaveText(/^(just now|\d+m ago)$/); // its age
  await expect(page.getByText('2 to plan · agents never see your Inbox')).toBeVisible();
  // Faint until pointed at (docs/UI.md, Inbox): a row that isn't selected shows quiet buttons, borderless; pointing at it
  // brings the buttons up. Quiet, not see-through: their words keep 4.5:1.
  const today = choices(page, REVIEW).getByRole('button', { name: 'Today' });
  await expect(today).toHaveCSS('border-top-color', 'rgba(0, 0, 0, 0)');
  await review.hover();
  await expect(today).not.toHaveCSS('border-top-color', 'rgba(0, 0, 0, 0)');
  await expect(choices(page, REVIEW).getByRole('button', { name: 'This week (suggested)' })).toBeVisible();

  await choices(page, REVIEW).getByRole('button', { name: /This week/ }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Placed: This week' })).toBeVisible();
  await expect(rows(page)).toHaveCount(1);
  await expect(inbox).toContainText('1');
  await choices(page, NOT_MINE).getByRole('button', { name: 'Dismiss' }).click();
  await expect(page.getByText('Nothing waits for you.')).toBeVisible();
  await expect(inbox).toHaveText('Inbox'); // no badge
  await placedOnThisWeek(page);

  // The goal is on the board's Week, as any goal.
  await openPage(page, 'Plan', 'Horizons');
  await expect(page.getByRole('region', { name: 'Week' }).getByText(REVIEW)).toBeVisible();
});

test('the keys: j and k move, w places on this week, x dismisses; the date picker holds them while it is open', async ({ page }) => {
  await seed(page);
  await page.goto('/#/inbox');
  await expect(rows(page)).toHaveCount(2);
  // The first entry is selected once both of the Inbox's lists are in; a j before that selects the first.
  await expect(rows(page).first()).toHaveAttribute('aria-current', 'true');
  await page.keyboard.press('j'); // from the first entry (selected) to the second, focused
  await expect(choices(page, REVIEW).getByRole('button', { name: 'Today' })).toBeFocused();
  await page.keyboard.press('k');
  await expect(choices(page, NOT_MINE).getByRole('button', { name: 'Today' })).toBeFocused();
  await page.keyboard.press('j');

  await page.keyboard.press('d'); // Pick a date: its picker takes the keys until it closes
  await expect(page.getByRole('dialog', { name: 'Pick a period' })).toBeVisible();
  await page.keyboard.press('x');
  await expect(rows(page)).toHaveCount(2);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Pick a period' })).toHaveCount(0);

  await page.keyboard.press('w');
  await expect(rows(page)).toHaveCount(1);
  await expect(choices(page, NOT_MINE).getByRole('button', { name: 'Today' })).toBeFocused();
  await page.keyboard.press('x');
  await expect(page.getByText('Nothing waits for you.')).toBeVisible();
  await placedOnThisWeek(page);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the Inbox is a screen of its own, the tab bar’s first, with its count: place one on This week and dismiss another, at 360 px', async ({ page }) => {
    await seed(page);
    await page.goto('/');
    const tab = page.getByRole('navigation', { name: 'Sections' }).getByRole('link', { name: /Inbox/ });
    await expect(tab).toContainText('2');
    await tab.click();
    await expect(tab).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('heading', { name: 'Inbox', level: 1 })).toBeVisible();
    await expect(rows(page)).toHaveCount(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    for (const row of await rows(page).all()) expect((await row.boundingBox())!.width).toBeLessThanOrEqual(360);

    await choices(page, REVIEW).getByRole('button', { name: /This week/ }).tap();
    await expect(rows(page)).toHaveCount(1);
    await choices(page, NOT_MINE).getByRole('button', { name: 'Dismiss' }).tap();
    await expect(page.getByText('Nothing waits for you.')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await placedOnThisWeek(page);
  });
});

// ADR 0065: contact decisions wait in the same list. An agent's moments whose name could be more than one contact,
// and its changes that overwrite, come in through the API, as an agent sends them; each test removes its contacts, its
// agent and what it left waiting.
type Asked = {
  ids: number[]; contacts: string[]; cleanup: () => Promise<void>;
  /** The agent's PATCH of a contact: its status and its answer. */
  patch: (id: string, data: Record<string, unknown>) => Promise<{ status: number; body: Record<string, unknown> }>;
};

async function askAbout(page: Page, playwright: import('@playwright/test').PlaywrightWorkerArgs['playwright'], baseURL: string,
                        moments: { name: string; text: string }[]): Promise<Asked> {
  const headers = await writeHeaders(page);
  const contacts: string[] = [];
  for (const data of [{ name: 'Ana Novak', company: 'Example AG', email: 'ana@example.org' }, { name: 'Ana Petrović' }]) {
    contacts.push((await (await page.request.post('/ui/api/contacts', { headers, data })).json()).id);
  }
  const agent = ((await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-inbox', scopes: ['read', 'write', 'contacts'], clearance: 'private', code: await freshCode() } })).json()) as { id: number }).id;
  const { token } = await (await page.request.post(`/ui/api/agents/${agent}/tokens`, { headers })).json();
  const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  const ids: number[] = [];
  for (const m of moments) {
    const r = await api.post('/api/v1/contacts/moments', { headers: { Authorization: `Bearer ${token}` },
      data: { ...m, tag: 'work', source: { kind: 'goal', id: '01JQZ0V3K6Y8J2M4N5P6Q7R8S9' }, company: 'Example AG' } });
    expect(r.status()).toBe(202);
    ids.push((await r.json()).review_id);
  }
  return {
    ids,
    contacts,
    patch: async (id, data) => {
      const r = await api.patch(`/api/v1/contacts/${id}`, { headers: { Authorization: `Bearer ${token}` }, data });
      return { status: r.status(), body: await r.json() };
    },
    cleanup: async () => {
      await api.dispose();
      for (const r of (await (await page.request.get('/ui/api/contact-reviews')).json()).reviews as { id: number; kind: string }[]) {
        await page.request.post(`/ui/api/contact-reviews/${r.id}`, { headers, data: { action: r.kind === 'match' ? 'ignore' : 'dismiss' } }); // a merge (loam's check): not the same
      }
      const all = (await (await page.request.get('/ui/api/contacts?limit=500')).json()).contacts as { id: string; name: string }[];
      for (const c of all.filter((c) => contacts.includes(c.id) || c.name === 'Ana')) {
        expect.soft((await page.request.delete(`/ui/api/contacts/${c.id}`, { headers })).ok()).toBe(true);
      }
      expect.soft((await page.request.delete(`/ui/api/agents/${agent}`, { headers })).ok()).toBe(true);
    },
  };
}

const MARKUP = '<img src=x onerror="document.title=1"> [a link](javascript:void(0)) **bold** \u202Ereversed';

test('contact decisions beside the work: filter by kind, a adds (a chooser for several), n makes a contact, Shift X ignores with a note',
  async ({ page, playwright, baseURL }) => {
    await page.goto('/');
    await seed(page); // first: the work is older than the decisions, so they come first, newest first
    const asked = await askAbout(page, playwright, baseURL!, [
      { name: 'Ana', text: 'Ignore me, with a note' }, { name: 'Ana', text: MARKUP }, { name: 'Ana', text: 'Pick between two' },
      { name: 'Ana N.', text: 'Asked about the budget' }]);
    try {
      await page.goto('/');
      const inbox = page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: /Inbox/ });
      await expect(inbox).toContainText('6'); // two to plan, four to decide
      await inbox.click();
      await expect(page.getByText('4 need you · 2 to plan · agents never see your Inbox')).toBeVisible();
      await expect(rows(page)).toHaveCount(6);
      const filters = page.getByRole('group', { name: 'Show' });
      await expect(filters.getByRole('button')).toHaveText(['All 6', 'Needs you 4', 'To plan 2']);
      await filters.getByRole('button', { name: /^Needs you/ }).click();
      await expect(rows(page)).toHaveCount(4);
      await page.keyboard.press('4');
      await expect(rows(page)).toHaveCount(2);
      await page.keyboard.press('0');
      await expect(rows(page)).toHaveCount(6);
      // `4` showed only the work, so the selection went to a work row and stays there: select the newest decision.
      await rows(page).first().getByRole('group', { name: 'Decide about “Ana N.”' }).getByRole('button').first().focus();
      await expect(rows(page).first()).toHaveAttribute('aria-current', 'true');

      // What the agent wrote is text: no image, no link, no bold.
      const marked = rows(page).filter({ hasText: 'javascript:' });
      await expect(marked.getByText(MARKUP)).toBeVisible();
      await expect(marked.locator('img, strong, a[href^="javascript"]')).toHaveCount(0);
      expect(await page.title()).not.toBe('1');
      const first = rows(page).first(); // the newest: "Ana N.", one candidate
      await expect(first).toContainText('Is “Ana N.” Ana Novak?');
      await expect(first).toContainText('Example AG');
      await expect(first.getByRole('list', { name: 'Who “Ana N.” could be' })).toContainText('Ana Novak ana@example.org, Example AG, no contact yet');
      await expect(page.getByText('a Add to… · n New contact · x Ignore · Shift X with a note')).toBeVisible();

      await page.keyboard.press('a'); // one candidate: added at once
      await expect(page.getByRole('status').filter({ hasText: 'Added to Ana Novak' })).toBeVisible();
      await expect(rows(page)).toHaveCount(5);
      await page.keyboard.press('a'); // two: the chooser holds the keys
      const chooser = page.getByRole('dialog', { name: 'Add “Ana” to' });
      await expect(chooser.getByRole('button').first()).toBeFocused();
      await page.keyboard.press('x'); // not Ignore while the chooser is open
      await expect(rows(page)).toHaveCount(5);
      await page.keyboard.press('j');
      await expect(chooser.getByRole('button', { name: /Ana Petrović/ })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByRole('status').filter({ hasText: 'Added to Ana Petrović' })).toBeVisible();
      await expect(rows(page)).toHaveCount(4);
      await page.keyboard.press('n');
      await expect(page.getByRole('status').filter({ hasText: 'Made a contact of Ana' })).toBeVisible();
      await page.keyboard.press('Shift+X');
      const note = page.getByRole('textbox', { name: /Your note/ });
      await expect(note).toBeFocused();
      await note.fill('A neighbour, not a contact');
      await note.press('Enter');
      await expect(rows(page)).toHaveCount(2);
      await expect(page.getByRole('status').filter({ hasText: 'Ignored' })).toBeVisible(); // loam has it: the row left at once
      await expect(page.getByText('t Today · w This week · m This month · d Pick a date · x Dismiss')).toBeVisible(); // work again
      await expect(page.getByRole('group', { name: 'Show' })).toHaveCount(0); // one kind left

      const settled = ((await (await page.request.get('/ui/api/contact-reviews?state=settled')).json()).reviews as
        { id: number; outcome: string; note: string | null }[]).filter((r) => asked.ids.includes(r.id)); // this worker's other specs settle some too
      expect(settled.map((r) => [r.id, r.outcome, r.note])).toEqual([[asked.ids[0], 'ignored', 'A neighbour, not a contact'],
        [asked.ids[1], 'created', null], [asked.ids[2], 'added', null], [asked.ids[3], 'added', null]]);
    } finally {
      await asked.cleanup();
    }
  });

test('a moment’s old address on the Contacts page opens your Inbox with it selected', async ({ page, playwright, baseURL }) => {
  await page.goto('/');
  const asked = await askAbout(page, playwright, baseURL!, [{ name: 'Ana', text: 'Older' }, { name: 'Ana', text: 'Newer' }]);
  try {
    await page.goto(`/#/contacts/review/${asked.ids[0]}`);
    await expect(page).toHaveURL(/#\/inbox$/);
    await expect(rows(page).filter({ hasText: 'Older' })).toHaveAttribute('aria-current', 'true');
    await expect(page.getByRole('group', { name: 'Decide about “Ana”' }).first()).toBeVisible();
  } finally {
    await asked.cleanup();
  }
});

test('an agent’s overwrite waits: what adds is written, one changed after the Inbox loaded says so, a changed-since one only dismisses, a applies',
  async ({ page, playwright, baseURL }) => {
    await page.goto('/');
    const asked = await askAbout(page, playwright, baseURL!, []);
    const [novak, petrovic] = asked.contacts;
    try {
      const email = await asked.patch(novak, { email: 'ana.novak@example.org', phone: '+41 79 000 00 00' });
      expect(email.status).toBe(202); // the email overwrites: it waits; the phone was empty: written
      expect([(email.body.held as { fields: string[] }).fields, email.body.email, email.body.phone])
        .toEqual([['email'], 'ana@example.org', '+41 79 000 00 00']);
      const name = await asked.patch(petrovic, { name: 'Ana Petrović-Ruiz' });
      expect(name.status).toBe(202);
      const headers = await writeHeaders(page); // you rename her meanwhile: the agent's change no longer applies
      expect((await page.request.patch(`/ui/api/contacts/${petrovic}`, { headers, data: { name: 'Ana Ruiz' } })).ok()).toBe(true);
      const company = await asked.patch(novak, { company: 'Example SA' }); // the newest
      expect(company.status).toBe(202);

      await page.goto('/#/inbox');
      await expect(rows(page)).toHaveCount(3);
      // The company changes after your Inbox loaded: a applies nothing, says so, and the row goes.
      await expect(rows(page).first()).toContainText('Change Ana Novak’s company');
      await expect(rows(page).first()).toHaveAttribute('aria-current', 'true');
      expect((await page.request.patch(`/ui/api/contacts/${novak}`, { headers, data: { company: 'Example GmbH' } })).ok()).toBe(true);
      await page.keyboard.press('a');
      await expect(page.getByRole('status').filter({ hasText: 'Changed since: nothing was applied' })).toBeVisible();
      await expect(rows(page)).toHaveCount(2);
      const stale = rows(page).first(); // the next one, selected
      await expect(stale).toContainText('Change Ana Ruiz’s name');
      await expect(stale).toContainText('Ana Petrović → Ana Petrović-Ruiz');
      await expect(stale).toContainText('Changed since: now name Ana Ruiz');
      await expect(stale).toHaveAttribute('aria-current', 'true');
      await expect(stale.getByRole('button', { name: 'Apply' })).toHaveCount(0);
      await expect(page.getByText('x Dismiss · Shift X with a note', { exact: true })).toBeVisible();
      await page.keyboard.press('a'); // nothing to apply
      await page.keyboard.press('Shift+X');
      const note = page.getByRole('textbox', { name: 'Your note' });
      await expect(note).toBeFocused();
      await note.fill('Keeps her own name');
      await note.press('Enter');
      await expect(page.getByRole('status').filter({ hasText: 'Dismissed' })).toBeVisible();
      await expect(rows(page)).toHaveCount(1);

      const change = rows(page).first();
      await expect(change).toContainText('Change Ana Novak’s email');
      await expect(change).toContainText('ana@example.org → ana.novak@example.org');
      await expect(change).toHaveAttribute('aria-current', 'true');
      await expect(page.getByText('a Apply · x Dismiss · Shift X with a note', { exact: true })).toBeVisible();
      await page.keyboard.press('a');
      // Not hasText 'Applied': the toast above, "…nothing was applied", has it too. The row leaves before loam answers.
      await expect(page.getByRole('status').getByText('Applied', { exact: true })).toBeVisible();
      await expect(rows(page)).toHaveCount(0);
      await expect(page.getByText('Nothing waits for you.')).toBeVisible();

      await expect.poll(async () => {
        const ana = await (await page.request.get(`/ui/api/contacts/${novak}`)).json();
        return [ana.email, ana.phone, ana.modified_by];
      }).toEqual(['ana.novak@example.org', '+41 79 000 00 00', 'e2e-inbox']);
      const mine = [email.body.held, name.body.held].map((h) => (h as { review_id: number }).review_id);
      const settled = ((await (await page.request.get('/ui/api/contact-reviews?state=settled')).json()).reviews as
        { id: number; kind: string; outcome: string; note: string | null }[]).filter((r) => mine.includes(r.id));
      expect(settled.map((r) => [r.id, r.kind, r.outcome, r.note])).toEqual([[mine[0], 'change', 'applied', null],
        [mine[1], 'change', 'dismissed', 'Keeps her own name']]);
    } finally {
      await asked.cleanup();
    }
  });
