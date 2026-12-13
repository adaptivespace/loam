// Settings' map: grouped navigation with the page you're on, old links landing where their pages live now, an
// agent's tabs by keyboard with the save bar, and on a phone the Horizons header's way in and the nav as an index you
// drill into and back out of.
import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

test('Settings: grouped nav, old links redirected, an agent’s tabs by keyboard, the save bar', async ({ page }) => {
  await page.goto('/#/settings');
  const nav = page.getByRole('navigation', { name: 'Settings' });
  await expect(nav.getByRole('link', { name: 'About' })).toHaveAttribute('aria-current', 'page'); // bare #/settings on a desktop: the first
  await expect(page.getByRole('heading', { name: 'About', level: 1 })).toBeVisible();
  // The menu: five groups, Log out below them.
  for (const [group, links] of [['loam', ['About', 'Appearance', 'Backups', /^Setup/]], ['You', ['Addresses', 'Tags', 'Password', 'Sign-in and devices']],
    ['Connections', ['Sources', 'Shared links', 'Shared calendars']], ['Agents', ['Providers', 'Agents', 'Channels', 'Skills', 'User & Memory']],
    ['Safety', ['Who can see what', /^Approval rules/, 'Secrets']]] as const) {
    await expect(nav.getByRole('list', { name: group }).getByRole('link'), group).toHaveText([...links]);
  }
  await expect(nav.getByRole('button', { name: /^Log out/ })).toBeVisible();
  await nav.getByRole('link', { name: 'Tags' }).click();
  await expect(page).toHaveURL(/#\/settings\/tags$/);
  await expect(nav.getByRole('link', { name: 'Tags' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('list', { name: 'Pinned tags' })).toContainText('#work');

  // Old addresses (bookmarks, the calendar legend before) land on their new pages, without a history entry.
  await page.goto('/#/settings/integrations/new');
  await expect(page).toHaveURL(/#\/settings\/sources\/new$/);
  await expect(page.getByRole('heading', { name: 'Add an integration' })).toBeVisible();
  await expect(nav.getByRole('link', { name: 'Sources' })).toHaveAttribute('aria-current', 'location');
  await page.goto('/#/settings/accounts');
  await expect(page).toHaveURL(/#\/settings\/channels$/);
  await expect(page.getByRole('heading', { name: 'Channels', level: 1 })).toBeVisible();
  // The sections an earlier change renamed or moved: each old address shows its new place, the page's own settings among them.
  for (const [old, to, heading] of [['about', /#\/settings\/memory$/, 'User & Memory'], ['about?agent=0', /#\/settings\/memory\?agent=0$/, 'User & Memory'],
    ['access', /#\/settings\/levels$/, 'Who can see what'], ['timezone', /#\/settings\/appearance$/, 'Appearance'],
    ['briefing', /#\/daily\/settings$/, 'Daily briefing settings'], ['reader', /#\/reader\/settings$/, 'Reader settings'],
    ['desk', /#\/desk\/settings$/, 'Desk settings']] as const) {
    await page.goto(`/#/settings/${old}`);
    await expect(page, old).toHaveURL(to);
    await expect(page.getByRole('heading', { name: heading, level: 1 }), old).toBeVisible();
  }
  await page.goto('/#/daily/configure'); // the Daily page's Configure tab, long ago
  await expect(page).toHaveURL(/#\/daily\/settings$/);

  // A new agent: three tabs, opening on What it can do's flow, the arrow keys move between them, and Create waits
  // for a name.
  await page.goto('/#/settings/agents/new');
  const tabs = page.getByRole('tablist');
  await expect(tabs.getByRole('tab')).toHaveText(['What it can do', 'Profile', 'Access']);
  await expect(page.getByRole('heading', { name: 'What should it help with?' })).toBeVisible();
  await tabs.getByRole('tab', { name: 'What it can do' }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(tabs.getByRole('tab', { name: 'Profile' })).toBeFocused();
  await expect(tabs.getByRole('tab', { name: 'Profile' })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('ArrowRight');
  await expect(tabs.getByRole('tab', { name: 'Access' })).toBeFocused();
  await expect(page).toHaveURL(/#\/settings\/agents\/new\/access$/);
  await expect(page.getByRole('tabpanel')).toContainText('What this agent can do');
  await page.keyboard.press('ArrowRight');
  await expect(tabs.getByRole('tab', { name: 'What it can do' })).toHaveAttribute('aria-selected', 'true'); // round to the first
  await page.keyboard.press('ArrowRight');
  const bar = page.getByRole('region', { name: 'Unsaved changes' });
  await expect(bar).toContainText('It needs a name');
  await expect(bar.getByRole('button', { name: 'Create' })).toBeDisabled();
  await page.getByLabel('Name', { exact: true }).fill('e2e-tabs');
  await bar.getByRole('button', { name: 'Create' }).click();

  // Saved: an edit dots its tab and brings the bar back; Discard puts the saved values back.
  await expect(page.getByText('Enabled · v1')).toBeVisible();
  await page.getByRole('tab', { name: 'Access' }).click();
  await page.getByLabel('Runs per day').fill('5');
  await expect(page.getByRole('tab', { name: 'Access, unsaved changes' })).toBeVisible();
  await page.getByRole('tab', { name: /^Profile/ }).click();
  await expect(bar).toContainText('saving stores version 2'); // still there on another tab
  await bar.getByRole('button', { name: 'Discard' }).click();
  await expect(bar).toHaveCount(0);
  await page.getByRole('tab', { name: 'Access' }).click();
  await expect(page.getByLabel('Runs per day')).toHaveValue('20');

  await page.getByRole('tab', { name: 'Profile' }).click();
  await page.getByRole('button', { name: 'Delete agent' }).click();
  await page.getByRole('button', { name: 'Delete e2e-tabs' }).click();
  await expect(page).toHaveURL(/#\/settings\/agents$/);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('the gear at the top right opens Settings, an index: a row opens its page, which leads back', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('navigation', { name: 'Horizons' }).waitFor();
    const gear = page.locator('header.themebar').getByRole('link', { name: 'Settings', exact: true }); // the left bar is hidden: the top right's
    await gear.tap();
    await expect(page).toHaveURL(/#\/settings$/);
    await expect(gear).toHaveAttribute('aria-current', 'page');
    const nav = page.getByRole('navigation', { name: 'Settings' });
    await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
    await nav.getByRole('link', { name: 'Sign-in and devices' }).click();
    await expect(page.getByRole('heading', { name: 'Sign-in and devices', level: 1 })).toBeVisible();
    await expect(nav).toBeHidden();
    await page.locator('a.back', { hasText: 'Settings' }).click(); // the page's way back
    await expect(nav.getByRole('link', { name: 'Agents' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
});

// A detail page left while it loads (AgentPage's in agents.spec.ts): what it still asks is for the page it began on, and
// it doesn't take you back to its list from where you went. Each holds one of its requests till you've gone to Tags.
test('a channel’s page left while it loads keeps you where you went; what it still asks is for its account', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/accounts', { headers, data: { code: await freshCode(), connector: 'mattermost', name: 'e2e-left', type: 'shared',
    ceiling: 'read', config: { url: 'https://mattermost.test' }, secret_refs: { token: 'TEST_MATTERMOST_TOKEN' } } });
  expect(made.status()).toBe(201);
  const account = (await made.json()).id as number;
  try {
    // The agents it may belong to answer once you've gone; its messages then fail, as if loam had gone down meanwhile.
    let answer = () => {};
    const held = new Promise<void>((ok) => (answer = ok));
    await page.route(/\/ui\/api\/agents$/, async (route) => (await held, route.continue()));
    await page.route(/\/ui\/api\/accounts\/[^/]+\/messages\?/, (route) => route.fulfill({ status: 500, json: { code: 'error', message: 'e2e: loam is down' } }));
    const agents = page.waitForRequest(/\/ui\/api\/agents$/);
    await page.goto(`/#/settings/channels/${account}`);
    await agents;
    await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Tags' }).click();
    await expect(page).toHaveURL(/#\/settings\/tags$/);

    const [one, messages] = [page.waitForRequest(/\/ui\/api\/accounts\/[^/?]+$/), page.waitForRequest(/\/ui\/api\/accounts\/[^/]+\/messages\?/)];
    answer();
    expect(new URL((await one).url()).pathname).toBe(`/ui/api/accounts/${account}`); // not the route's id now: it has none
    expect(new URL((await messages).url()).pathname).toBe(`/ui/api/accounts/${account}/messages`);
    await (await (await messages).response())?.finished();
    await page.evaluate(() => new Promise(requestAnimationFrame)); // the page has had the failure
    await expect(page).toHaveURL(/#\/settings\/tags$/);
    await expect(page.getByRole('status').getByText('e2e: loam is down')).toHaveCount(0);
  } finally {
    expect.soft((await page.request.delete(`/ui/api/accounts/${account}`, { headers })).ok()).toBe(true);
  }
});

for (const fails of [false, true]) test(`a shared calendar’s page left while it loads keeps you where you went${fails ? ', its load failing' : ''}`, async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/feeds', { headers, data: { name: 'e2e-left', tags: [], all_goals: true, horizons: ['day'],
    detail: 'titles', include_done: true, include_linked: true } });
  expect(made.status()).toBe(201);
  const feed = (await made.json()).id as number;
  try {
    // The shared calendars answer once you've gone: the one it began on is among them, whatever the route names now;
    // or they fail, as if loam had gone down meanwhile.
    let answer = () => {};
    const held = new Promise<void>((ok) => (answer = ok));
    await page.route(/\/ui\/api\/feeds$/, async (route) => {
      await held;
      return fails ? route.fulfill({ status: 500, json: { code: 'error', message: 'e2e: loam is down' } }) : route.continue();
    });
    const feeds = page.waitForRequest(/\/ui\/api\/feeds$/);
    await page.goto(`/#/settings/shared/${feed}`);
    await feeds;
    await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Tags' }).click();
    await expect(page).toHaveURL(/#\/settings\/tags$/);

    const answered = page.waitForResponse(/\/ui\/api\/feeds$/);
    answer();
    await (await answered).finished();
    await page.evaluate(() => new Promise(requestAnimationFrame)); // the page has had them
    await expect(page).toHaveURL(/#\/settings\/tags$/);
    await expect(page.getByRole('status').getByText('Couldn’t load that shared calendar')).toHaveCount(0);
  } finally {
    expect.soft((await page.request.delete(`/ui/api/feeds/${feed}`, { headers })).ok()).toBe(true);
  }
});
