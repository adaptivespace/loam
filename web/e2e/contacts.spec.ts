import { expect, test } from './fixtures';
import { openPage, todayInLoam, writeHeaders } from './helpers';
import type { Locator } from '@playwright/test';

test('a contact with details, a tag shared with goals, context and a history; deleted after a confirmation', async ({ page }) => {
  await page.goto('/');
  await openPage(page, 'Do', 'Contacts'); // Contacts is in Do
  await expect(page.getByRole('heading', { name: 'Contacts' })).toBeVisible();
  await page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'New contact' }).click(); // the overlay's +

  // Saved as you type (docs/UI.md, Contacts): made once it has a name, its address then the contact's, and Back from it
  // never an empty new contact again.
  const made = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/ui/api/contacts');
  await page.getByLabel('Name').fill('Ana Novak');
  await page.getByLabel('Name').blur();
  expect((await made).status()).toBe(201);
  await expect(page).toHaveURL(/#\/contacts\/[0-9A-HJKMNP-TV-Z]{26}$/);
  await expect(page.getByLabel('Name')).toHaveValue('Ana Novak'); // the same sheet, not a fresh one
  await page.getByLabel('Email').fill('ana@example.org');
  await page.getByLabel('Company').fill('Example AG');
  await page.getByLabel('Role').fill('CFO');
  await page.getByLabel('Tags', { exact: true }).fill('work');
  await page.getByLabel('Tags', { exact: true }).press('Enter');
  // An email half typed isn't sent: no error, and the other fields still save meanwhile.
  await page.getByLabel('Email').fill('ana');
  const partial = page.waitForResponse((r) => r.request().method() === 'PATCH' && /\/ui\/api\/contacts\//.test(r.url())
    && r.request().postDataJSON()?.role === 'CFO, Finance');
  await page.getByLabel('Role').fill('CFO, Finance');
  await page.getByLabel('Role').blur();
  const sent = await partial;
  expect(sent.status()).toBe(200);
  expect(Object.keys(sent.request().postDataJSON())).not.toContain('email');
  await expect(page.locator('.toast.error')).toHaveCount(0);
  await page.getByLabel('Email').fill('ana@example.org');
  await page.getByLabel('Role').fill('CFO');
  await page.getByRole('button', { name: 'Edit', exact: true }).click();
  await page.getByLabel('Context', { exact: true }).fill('Met at the offsite. Cares about **clear numbers**. <img src=x onerror="window.__pwned=1">');
  await page.getByRole('button', { name: 'Done' }).click();
  const state = page.locator('.who [role="status"]');
  await expect(state).toHaveText('Saved');
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Create' })).toHaveCount(0);

  await expect(page.getByRole('heading', { name: 'Ana Novak' })).toBeVisible();
  await expect(page.getByText('No contact yet', { exact: true })).toBeVisible(); // the sheet's, not the list row's "no contact yet"
  await expect(page.locator('.md strong')).toHaveText('clear numbers'); // the context, rendered
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
  // All of it saved: a reload has it.
  await page.reload();
  await expect(page.getByLabel('Email')).toHaveValue('ana@example.org');
  await expect(page.getByLabel('Role')).toHaveValue('CFO');
  await expect(page.locator('.tags .tag')).toHaveText(['#work×']);
  await expect(page.locator('.md strong')).toHaveText('clear numbers');
  await page.goBack();
  await expect(page).not.toHaveURL(/#\/contacts\/new$/);

  await page.goForward();
  await page.getByLabel('What happened').fill('Lunch in Bern; she is moving to Lisbon in spring');
  await page.getByRole('button', { name: 'Add entry' }).click();
  const history = page.getByRole('region', { name: 'History' });
  await expect(history.getByText('Lunch in Bern; she is moving to Lisbon in spring')).toBeVisible();
  await expect(history.locator(`time[datetime="${todayInLoam()}"]`)).toBeVisible(); // its day, in the one date format
  await expect(page.getByText('Last contact today')).toBeVisible();

  // The list beside the sheet follows it: the row has the initials, company and role, and the last contact.
  const row = page.getByRole('link', { name: /Ana Novak/ });
  await expect(row).toHaveAttribute('aria-current', 'page');
  await expect(row.locator('.av')).toHaveText('AN');
  await expect(row).toContainText('Example AG · CFO');
  await expect(row).toContainText('today');
  await page.getByRole('link', { name: 'Contacts' }).first().click();
  await expect(row).not.toHaveAttribute('aria-current', 'page');
  await page.getByLabel('Find a contact').fill('nobody');
  await expect(page.getByText('No contact matches.')).toBeVisible();
  await page.getByLabel('Find a contact').fill('example');
  await expect(row).toBeVisible();

  await row.click();
  await page.getByRole('button', { name: 'Delete contact' }).click();
  await page.getByRole('button', { name: 'Delete Ana Novak' }).click();
  await expect(page.getByText('No contacts yet.')).toBeVisible();
  await expect(page.locator('.toast.error')).toHaveCount(0); // a delete leaves nothing unsaved to warn of
});

test('opened on a contact (a link, Ctrl+K, a reload), the list loads beside it with that contact marked', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const res = await page.request.post('/ui/api/contacts', { data: { name: 'Lina Opened', company: 'Example AG' }, headers });
  const { id } = await res.json();
  try {
    await page.goto(`/#/contacts/${id}`);
    await expect(page.getByRole('heading', { name: 'Lina Opened', level: 1 })).toBeVisible();
    await expect(page.getByRole('link', { name: /Lina Opened/ })).toHaveAttribute('aria-current', 'page');
    await page.reload();
    await expect(page.getByRole('link', { name: /Lina Opened/ })).toHaveAttribute('aria-current', 'page');
  } finally {
    await page.request.delete(`/ui/api/contacts/${id}`, { headers });
  }
});

test('a long list scrolls, A–Z under letter headings, and the index jumps by letter, also on a phone', async ({ page }) => {
  const names = ['Ana Novak', 'Ćiro Ivić', 'Émile Roux', 'Zoë Baker', '3M contact',
    ...Array.from({ length: 36 }, (_, i) => `M${String.fromCharCode(97 + (i % 26))}rta ${i}`)];
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made: string[] = [];
  try {
    for (const name of names) {
      const res = await page.request.post('/ui/api/contacts', { data: { name }, headers });
      expect(res.status()).toBe(201);
      made.push((await res.json()).id);
    }
    for (const viewport of [{ width: 1280, height: 720 }, { width: 390, height: 700 }]) {
      await page.setViewportSize(viewport);
      await page.goto('/#/contacts');
      await page.reload(); // the same address keeps the list's scroll: from its top again, at this size
      await expect(page.getByRole('heading', { name: 'Contacts', level: 1 })).toBeVisible();
      await expect(page.getByRole('radio', { name: 'A–Z' })).toHaveAttribute('aria-checked', 'true');
      // Letter headings in order, accents filed under their letter, # last.
      await expect(page.locator('h2.letter')).toHaveText(['A', 'C', 'E', 'M', 'Z', '#']);
      const zoe = page.getByRole('link', { name: /Zoë Baker/ });
      await expect(zoe).not.toBeInViewport();
      // The index: Z jumps to Zoë; a letter with nobody (Q) to the next one that has someone (Z).
      const index = page.getByRole('navigation', { name: 'Jump to a letter' });
      await index.getByRole('button', { name: 'Z', exact: true }).click();
      await expect(zoe).toBeInViewport();
      await index.getByRole('button', { name: 'A', exact: true }).click();
      await expect(page.getByRole('link', { name: /Ana Novak/ })).toBeInViewport();
      await expect(zoe).not.toBeInViewport();
      // Back into a long letter, from below it and from inside it: its first contact, not where its heading is stuck.
      const firstM = page.getByText('Marta 0', { exact: true });
      const lastM = page.getByText('Mzrta 25', { exact: true });
      await index.getByRole('button', { name: 'Z', exact: true }).click();
      await index.getByRole('button', { name: 'M', exact: true }).click();
      await expect(firstM).toBeInViewport();
      await expect(lastM).not.toBeInViewport();
      await page.getByText('Mkrta 10', { exact: true }).scrollIntoViewIfNeeded();
      await expect(firstM).not.toBeInViewport();
      await index.getByRole('button', { name: 'M', exact: true }).click();
      await expect(firstM).toBeInViewport();
      // And the page scrolls by itself, with the wheel too, down to the last contact.
      await page.getByRole('link', { name: /Ana Novak/ }).hover();
      await page.mouse.wheel(0, 20_000);
      await expect(page.getByRole('link', { name: /3M contact/ })).toBeInViewport();
    }
    // Press on the index and slide along it, as on a phone's contacts: it follows your finger.
    const index = page.getByRole('navigation', { name: 'Jump to a letter' });
    await index.getByRole('button', { name: 'A', exact: true }).click();
    await expect(page.getByRole('link', { name: /Zoë Baker/ })).not.toBeInViewport();
    const from = (await index.getByRole('button', { name: 'B', exact: true }).boundingBox())!;
    const to = (await index.getByRole('button', { name: 'Z', exact: true }).boundingBox())!;
    await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
    await page.mouse.down();
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 12 });
    await expect(page.getByRole('link', { name: /Zoë Baker/ })).toBeInViewport();
    await page.mouse.up();
    // Recent: no headings, no index; the choice is remembered.
    await page.getByRole('radio', { name: 'Recent' }).click();
    await expect(page.locator('h2.letter')).toHaveCount(0);
    await expect(page.getByRole('navigation', { name: 'Jump to a letter' })).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole('radio', { name: 'Recent' })).toHaveAttribute('aria-checked', 'true');
    await page.getByRole('radio', { name: 'A–Z' }).click();
  } finally {
    for (const id of made) await page.request.delete(`/ui/api/contacts/${id}`, { headers });
  }
});

test('the list stays where it was beside a contact, and below 860 px comes back where it was, with its sort, search and tags', async ({ page }) => {
  const names = ['Ana Novak', 'Zoë Baker', ...Array.from({ length: 36 }, (_, i) => `M${String.fromCharCode(97 + (i % 26))}rta ${i}`)];
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made: string[] = [];
  const strip = page.getByRole('button', { name: /^Contacts: show the list/ }); // ListPane's strip, below 860 px
  /** Open `row` and come back with `how`: the row is where it was, in view; below 860 px it has the focus too. */
  async function roundTrip(row: Locator, name: string, how: () => Promise<unknown>, narrow: boolean) {
    const before = (await row.boundingBox())!;
    await row.click();
    await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
    if (!narrow) { // wide: the list stays beside the sheet, as it was
      await expect(row).toBeInViewport();
      expect(Math.abs((await row.boundingBox())!.y - before.y)).toBeLessThanOrEqual(1);
    } else await expect(row).toBeHidden(); // folded into the strip
    await how();
    await expect(row).toBeInViewport();
    if (narrow) await expect(row).toBeFocused();
    expect(Math.abs((await row.boundingBox())!.y - before.y)).toBeLessThanOrEqual(1); // where it was: no layout shift
  }
  try {
    for (const [i, name] of names.entries()) {
      const res = await page.request.post('/ui/api/contacts', { data: { name, tags: i < 22 ? ['keep'] : [] }, headers });
      expect(res.status()).toBe(201);
      made.push((await res.json()).id);
    }
    for (const viewport of [{ width: 1280, height: 720 }, { width: 360, height: 740 }]) {
      const narrow = viewport.width < 860;
      await page.setViewportSize(viewport);
      await page.goto('/#/contacts');
      const index = page.getByRole('navigation', { name: 'Jump to a letter' });
      // A–Z, scrolled into M: back by the browser's Back.
      await index.getByRole('button', { name: 'M', exact: true }).click();
      const row = page.getByRole('link', { name: /Mkrta 10/ });
      await row.scrollIntoViewIfNeeded();
      await expect(page.getByRole('link', { name: /Ana Novak/ })).not.toBeInViewport();
      await roundTrip(row, 'Mkrta 10', () => page.goBack(), narrow);
      await expect(page).toHaveURL(/#\/contacts$/);
      if (narrow) { // the strip widens the list over the contact, scrolled where it was
        await row.click();
        await strip.click();
        await expect(row).toBeInViewport();
        await page.goBack();
      }

      // Recent, a search and a tag: all three are still there when you come back, and so is your place.
      await page.getByRole('radio', { name: 'Recent' }).click();
      await page.getByLabel('Find a contact').fill('rta');
      await page.getByRole('button', { name: '#keep' }).click();
      const rows = page.locator('a.row');
      await expect(rows).toHaveCount(20);
      await rows.last().scrollIntoViewIfNeeded();
      await expect(rows.first()).not.toBeInViewport();
      const last = (await rows.last().locator('.name').textContent())!;
      const lastRow = page.getByRole('link', { name: new RegExp(`^${last}`) });
      await roundTrip(lastRow, last, () => page.goBack(), narrow);
      await expect(page.getByRole('radio', { name: 'Recent' })).toHaveAttribute('aria-checked', 'true');
      await expect(page.getByLabel('Find a contact')).toHaveValue('rta');
      await expect(page.getByRole('button', { name: '#keep' })).toHaveAttribute('aria-pressed', 'true');
      await expect(rows).toHaveCount(20);
      await page.getByRole('button', { name: '#keep' }).click();
      await page.getByLabel('Find a contact').fill('');
      await page.getByRole('radio', { name: 'A–Z' }).click();
    }

    // A slow fresh list below 860 px: by the time it lands you've moved on, to the top and into the search, and it
    // leaves you there.
    await page.setViewportSize({ width: 360, height: 740 });
    await page.reload();
    const index = page.getByRole('navigation', { name: 'Jump to a letter' });
    const field = page.getByLabel('Find a contact');
    await index.getByRole('button', { name: 'M', exact: true }).click();
    const mkrta = page.getByRole('link', { name: /Mkrta 10/ });
    await mkrta.scrollIntoViewIfNeeded();
    await mkrta.click();
    await expect(page.getByRole('heading', { name: 'Mkrta 10', level: 1 })).toBeVisible();
    let release!: () => void;
    const held = new Promise<void>((ok) => (release = ok));
    const list = (url: URL) => url.pathname === '/ui/api/contacts' && url.searchParams.get('limit') === '500';
    await page.route(list, async (route) => {
      await held;
      const res = await route.fetch();
      const body = await res.json();
      await route.fulfill({ response: res, json: { ...body, contacts: body.contacts.filter((c: { name: string }) => c.name !== 'Zoë Baker') } });
    });
    await page.goBack();
    await expect(mkrta).toBeFocused(); // from the list as you left it, before the fresh one
    await mkrta.hover();
    await page.mouse.wheel(0, -20_000);
    await expect(field).toBeInViewport();
    await field.click();
    release();
    await expect(page.getByRole('link', { name: /Zoë Baker/ })).toHaveCount(0); // the fresh list is in
    await expect(field).toBeFocused();
    await expect(page.getByRole('link', { name: /Ana Novak/ })).toBeInViewport();
    await expect(mkrta).not.toBeInViewport();
    await page.unroute(list);

    // Opened by Ctrl+K while out of view: that isn't your place. Back, the list is as it was, no row off screen focused.
    await page.reload();
    const far = page.getByRole('link', { name: /Mzrta 25/ });
    await expect(page.getByRole('link', { name: /Ana Novak/ })).toBeInViewport();
    await expect(far).not.toBeInViewport();
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type('Mzrta');
    await page.getByRole('listbox', { name: 'Found' }).getByRole('option', { name: /Mzrta 25/ }).click();
    await expect(page.getByRole('heading', { name: 'Mzrta 25', level: 1 })).toBeVisible();
    await page.goBack();
    await expect(page.getByRole('link', { name: /Ana Novak/ })).toBeInViewport();
    await expect(far).not.toBeInViewport();
    await expect(far).not.toBeFocused();

    // Deleted meanwhile: the list lands on the one below it. Renamed to another letter: near where it was, not at Z.
    await page.reload();
    await index.getByRole('button', { name: 'M', exact: true }).click();
    await mkrta.scrollIntoViewIfNeeded();
    await mkrta.click();
    await page.getByRole('button', { name: 'Delete contact' }).click();
    await page.getByRole('button', { name: 'Delete Mkrta 10' }).click();
    const next = page.getByRole('link', { name: /Mlrta 11/ });
    await expect(next).toBeInViewport();
    await expect(next).toBeFocused();
    await next.click();
    const saved = page.waitForResponse((r) => r.request().method() === 'PATCH' && /\/ui\/api\/contacts\//.test(r.url()));
    await page.getByLabel('Name').fill('Zz renamed'); // saved as you type, once you pause
    expect((await saved).ok()).toBe(true);
    await expect(page.getByRole('heading', { name: 'Zz renamed', level: 1 })).toBeVisible();
    await page.goBack();
    await expect(page.getByRole('link', { name: /Mmrta 12/ })).toBeInViewport();
    await expect(page.getByRole('link', { name: /Mmrta 12/ })).toBeFocused();
    await expect(page.getByRole('link', { name: /Zz renamed/ })).not.toBeInViewport();
  } finally {
    for (const id of made) await page.request.delete(`/ui/api/contacts/${id}`, { headers });
  }
});
