// The daily briefing's configuration, its settings (#/daily/settings), in three steps: Sources, Sections, Delivery.
// Untick a calendar (Sources) and rename a section (Sections), save: the preview shows the new heading, and
// briefing_inputs (an agent's) leaves that calendar out. A section added from a starter names its sources with the chips,
// says what it won't read, moves up, and is saved and shown in the mail beside the editor; the Sources step counts
// the sections that name a source. The Sources step's tasks by horizon and #tag chips, the Reader's
// count and a source switched off save and come back on reload. Desktop and 360 px; the Daily page's old Configure link
// leads there. The public address is loam's until you save one, said to be unsaved until then, and the
// preview's links use it. Delivery: the agent picked gets the recurring task at the time and days ticked, and the
// page says what each agent lacks, as loam works it out; the rules always applied are listed, read-only. The calendar is
// the e2e ICS feed (loam.ts, E2E_ICS_URL). After each test the configuration goes back to what it was, the calendar,
// agents and task go. Try it: a section edited and not saved is tried by the agent the task is assigned to, through
// its token as its run would, and what it wrote shows under the section; nothing is saved or kept as a briefing.
import type { Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { themeTabs, writeHeaders } from './helpers';

async function setUp(page: Page, playwright: import('@playwright/test').PlaywrightWorkerArgs['playwright'], baseURL: string) {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const before = (await (await page.request.get('/ui/api/briefing/config')).json()).config;
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'ics', name: 'E2E briefing calendar', permission: 'read', config: {}, secret_refs: { url: 'E2E_ICS_URL' } } });
  expect(made.status()).toBe(201);
  const calendar = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${calendar}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${calendar}`, { headers, data: { enabled: true } })).status()).toBe(200);
  const agent = ((await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-briefing', scopes: ['read', 'reading'] } })).json()) as { id: number }).id;
  const { token } = await (await page.request.post(`/ui/api/agents/${agent}/tokens`, { headers })).json();
  const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] }, extraHTTPHeaders: { Authorization: `Bearer ${token}` } });
  const calendars = async () => ((await (await api.get('/api/v1/briefing/inputs')).json()).calendars as { name: string }[]).map((c) => c.name);
  const cleanup = async () => {
    const h = await writeHeaders(page);
    await api.dispose();
    await page.request.put('/ui/api/briefing/config', { headers: h, data: before });
    await page.request.delete(`/ui/api/agents/${agent}`, { headers: h });
    await page.request.delete(`/ui/api/integrations/${calendar}`, { headers: h });
  };
  return { calendars, cleanup };
}

async function untickAndRename(page: Page) {
  await page.goto('/#/daily/settings');
  await expect(page.getByRole('heading', { name: 'Daily briefing settings', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Sources' })).toHaveAttribute('aria-selected', 'true');
  const calendar = page.getByRole('group', { name: 'Calendars the briefing reads' }).getByRole('checkbox', { name: /E2E work calendar/ });
  await expect(calendar).toBeChecked(); // a calendar is read until you untick it
  await calendar.uncheck();
  await page.getByRole('button', { name: 'Next: Sections →' }).click();
  await expect(page.getByRole('tab', { name: 'Sections' })).toBeFocused();
  await page.getByLabel('Heading of Day summary').fill('At a glance');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText(/^Saved as version \d+/)).toBeVisible();
  const preview = page.frameLocator('iframe[title="Preview of the briefing"]');
  await expect(preview.getByRole('heading', { name: 'At a glance' })).toBeVisible();
  await expect(preview.getByText('[At a glance: what the agent writes here]')).toBeVisible();
}

test('untick a calendar and rename a section: the preview shows it, and briefing_inputs leaves the calendar out', async ({ page, playwright, baseURL }) => {
  const { calendars, cleanup } = await setUp(page, playwright, baseURL!);
  try {
    expect(await calendars()).toContain('E2E work calendar');
    await page.goto('/#/settings');
    await page.goto('/#/daily/configure'); // the Daily page's Configure tab, before: replaced by the page's own settings
    await expect(page).toHaveURL(/#\/daily\/settings$/);
    await page.goBack(); // replaced, not kept: Back skips the old link
    await expect(page).toHaveURL(/#\/settings$/);
    await page.goForward();
    await expect(page).toHaveURL(/#\/daily\/settings$/);
    await expect(themeTabs(page, 'Read').getByRole('link', { name: 'Daily briefing' })).toHaveAttribute('aria-current', 'page'); // on its page
    await expect(page.locator('header.themebar').getByRole('link', { name: 'Daily briefing settings' })).toHaveAttribute('aria-current', 'page'); // its ⋯
    await untickAndRename(page);
    expect(await calendars()).not.toContain('E2E work calendar');
  } finally {
    await cleanup();
  }
});

test('the public address: loam’s when none is saved, saved as you set it, and the preview links with it', async ({ page }) => {
  await page.goto('/');
  const before = (await (await page.request.get('/ui/api/briefing/config')).json()).config;
  try {
    await page.request.put('/ui/api/briefing/config', { headers: await writeHeaders(page), data: { ...before, public_url: null } });
    await page.goto('/#/daily/settings');
    await page.getByRole('tab', { name: 'Delivery' }).click();
    const address = page.getByLabel('Public address');
    await expect(address).toHaveValue('https://loam.example.com'); // LOAM_PUBLIC_URL (loam.ts): none saved
    const unsaved = page.getByText('Not saved yet.', { exact: true });
    await expect(unsaved).toBeVisible(); // a Save of anything else would store it: say so
    const preview = page.frameLocator('iframe[title="Preview of the briefing"]');
    await expect(preview.getByRole('link', { name: '[A newsletter]' }).first()).toHaveAttribute('href', 'https://loam.example.com/#/reader');
    await address.fill('https://planner.example.org');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText(/^Saved as version \d+/)).toBeVisible();
    expect((await (await page.request.get('/ui/api/briefing/config')).json()).config.public_url).toBe('https://planner.example.org');
    await expect(unsaved).toBeHidden();
    await expect(preview.getByRole('link', { name: '[Another newsletter]' })).toHaveAttribute('href', 'https://planner.example.org/#/reader');
    await page.reload();
    await page.getByRole('tab', { name: 'Delivery' }).click();
    await expect(page.getByLabel('Public address')).toHaveValue('https://planner.example.org');
  } finally {
    await page.request.put('/ui/api/briefing/config', { headers: await writeHeaders(page), data: before });
  }
});

test('Sections: a starter names its sources with @, says what it won’t read, moves up, and shows in the mail', async ({ page }) => {
  await page.goto('/');
  const before = (await (await page.request.get('/ui/api/briefing/config')).json()).config;
  try {
    await page.goto('/#/daily/settings');
    await page.getByRole('tab', { name: 'Sections' }).click();
    const sections = page.getByRole('list', { name: 'Sections' });
    const headings = () => sections.getByRole('textbox', { name: /^Heading of / }).evaluateAll((all) => all.map((e) => (e as HTMLInputElement).value));
    expect(await headings()).toEqual(['To do', 'Day summary', 'Key themes', 'From your podcasts', 'Reframing questions', 'In your notes', 'On your Desk',
      'Highlight of the day', '']);
    await expect(sections.getByLabel('Show Highlight of the day')).toBeChecked();
    await expect(sections.getByLabel('Prompt for To do')).toHaveCount(0); // a list of loam's: no prompt
    await expect(sections.getByRole('group', { name: 'What To do lists' }).getByRole('checkbox', { name: 'Tasks' })).toBeChecked();
    await page.getByRole('button', { name: 'Blank prose' }).click();
    const heading = sections.getByLabel('Heading of New section');
    await expect(heading).toBeFocused(); // to name it
    await heading.fill('Week ahead');
    const prompt = sections.getByLabel('Prompt for Week ahead');
    await prompt.fill('What is coming up in');
    await sections.getByRole('group', { name: 'Sources Week ahead reads' }).getByRole('button', { name: '@tasks' }).click();
    await expect(prompt).toHaveValue('What is coming up in @tasks ');
    await expect(prompt).toBeFocused();
    const chip = sections.getByRole('group', { name: 'Sources Week ahead reads' }).getByRole('button', { name: '@tasks' });
    await expect(chip).toHaveAttribute('aria-pressed', 'true');
    await chip.click(); // pressed: takes the name out
    await expect(prompt).toHaveValue('What is coming up in ');
    await expect(chip).toHaveAttribute('aria-pressed', 'false');
    await chip.click();
    await expect(prompt).toHaveValue('What is coming up in @tasks ');
    await prompt.pressSequentially('and @weather');
    await expect(sections.getByText('No source is called @weather: this section won’t see it.')).toBeVisible();
    await expect(prompt).toHaveAccessibleDescription('No source is called @weather: this section won’t see it.');
    await prompt.fill('What is coming up in @tasks and on @desk.');
    await expect(sections.getByText('No source is called @weather: this section won’t see it.')).toHaveCount(0);
    await expect(sections.getByText('loam adds a link to each new Desk page under this section.')).toHaveCount(2); // On your Desk's and this one's
    await sections.getByLabel('Kind of Week ahead').selectOption('Bullets');
    await expect(sections.getByLabel('Kind of Week ahead').locator('option', { hasText: 'Themes' })).toBeDisabled(); // one Themes section at most
    await sections.getByRole('button', { name: 'Move Week ahead up' }).click();
    await expect(sections.getByRole('button', { name: 'Move Week ahead up' })).toBeFocused(); // on the moved card
    expect((await headings()).slice(-3)).toEqual(['Week ahead', 'Highlight of the day', '']); // added before the closing line, then up past the pick
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText(/^Saved as version \d+/)).toBeVisible();
    const preview = page.frameLocator('iframe[title="Preview of the briefing"]');
    await expect(preview.getByRole('heading', { name: 'Week ahead' })).toBeVisible();
    await expect(preview.getByRole('listitem').filter({ hasText: '[Week ahead: what the agent writes here]' })).toBeVisible();
    const saved = (await (await page.request.get('/ui/api/briefing/config')).json()).config.sections;
    expect(saved.find((s: { heading: string }) => s.heading === 'Week ahead')).toMatchObject({ kind: 'bullets', prompt: 'What is coming up in @tasks and on @desk.' });
    await page.getByRole('tab', { name: 'Sources' }).click();
    await expect(page.getByRole('group', { name: 'Desk updates' }).getByText('in 2 sections')).toBeVisible(); // by the names prompts have
  } finally {
    await page.request.put('/ui/api/briefing/config', { headers: await writeHeaders(page), data: before });
  }
});

test('Sources: tasks by horizon and #tag chips, the Reader at most N and a source off save and come back', async ({ page }) => {
  await page.goto('/');
  const before = (await (await page.request.get('/ui/api/briefing/config')).json()).config;
  try {
    await page.goto('/#/daily/settings');
    const tasks = page.getByRole('group', { name: 'Tasks' });
    await expect(tasks.getByText('@tasks')).toBeVisible();
    await expect(tasks.getByRole('checkbox', { name: /^Day/ })).toBeChecked();
    await tasks.getByRole('checkbox', { name: /^Year/ }).check();
    await tasks.getByRole('checkbox', { name: /^Week/ }).uncheck();
    const tag = tasks.getByLabel('Add a tag');
    await expect(tag).toHaveAttribute('placeholder', /^All tags/);
    await tag.fill('#work');
    await tag.press('Enter');
    await tag.fill('#Deep');
    await tag.press('Enter');
    await tag.fill('#WORK'); // the same tag: once
    await tag.press('Enter');
    await tasks.getByRole('button', { name: 'Remove #Deep' }).focus();
    await page.keyboard.press('Enter'); // by keyboard: the field has the focus after, not the page
    await expect(tag).toBeFocused();
    await expect(tasks.getByRole('button', { name: /^Remove #/ })).toHaveCount(1); // #work's chip, once
    await tag.fill('#dee'); // half-typed, then left: no tag of the planner's, so not taken
    await page.getByLabel('How many from the Reader at most').fill('5');
    const desk = page.getByRole('group', { name: 'Desk updates' });
    await expect(desk.getByText('@desk')).toBeVisible();
    await desk.getByRole('checkbox', { name: 'Read Desk updates' }).uncheck();
    await expect(desk.getByText('in 1 section')).toHaveCount(0); // off: no pill
    await desk.getByRole('checkbox', { name: 'Read Desk updates' }).check();
    await expect(desk.getByText('in 1 section')).toBeVisible(); // On your Desk names it
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText(/^Saved as version \d+/)).toBeVisible();
    const sources = (await (await page.request.get('/ui/api/briefing/config')).json()).config.sources;
    expect([sources.tasks, sources.reader.count, sources.desk.on]).toEqual([{ on: true, horizons: ['day', 'quarter', 'year'], tags: ['work'] }, 5, true]);
    await page.reload();
    await expect(tasks.getByRole('checkbox', { name: /^Year/ })).toBeChecked();
    await expect(tasks.getByRole('button', { name: /^Remove #/ })).toHaveCount(1); // #work's chip, once
    await expect(page.getByLabel('How many from the Reader at most')).toHaveValue('5');
    await page.getByRole('tab', { name: 'Sources' }).press('ArrowRight'); // the tabs, by keyboard
    await expect(page.getByRole('tab', { name: 'Sections' })).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('button', { name: 'Next: Delivery →' }).click();
    await page.getByRole('button', { name: '← Back: Sections' }).click();
    await expect(page.getByRole('tab', { name: 'Sections' })).toBeFocused();
  } finally {
    await page.request.put('/ui/api/briefing/config', { headers: await writeHeaders(page), data: before });
  }
});

test('Delivery: the agent picked gets the task at the time and days ticked, and the page says what it lacks', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const before = await (await page.request.get('/ui/api/briefing/config')).json();
  const make = async (name: string, scopes: string[]) =>
    ((await (await page.request.post('/ui/api/agents', { headers, data: { name, scopes } })).json()) as { id: number }).id;
  const writer = await make('e2e-writer', ['read', 'reading', 'write']);
  const blind = await make('e2e-blind', ['write']);
  try {
    await page.goto('/#/daily/settings');
    await expect(page.getByText(/no agent writes it yet: pick one in Delivery/)).toBeVisible();
    await page.getByRole('tab', { name: 'Delivery' }).click();
    const pick = page.getByLabel('Written by');
    await pick.selectOption({ label: 'e2e-blind' });
    await expect(page.getByRole('list', { name: 'What e2e-blind lacks' }).getByRole('listitem')).toHaveText([
      "e2e-blind can't read what the briefing is written from: briefing_inputs needs Read (all goals) and Reading",
      'e2e-blind has no email account with a send grant']);
    await expect(page.getByRole('link', { name: 'its Access' })).toHaveAttribute('href', `#/settings/agents/${blind}/access`);
    await pick.selectOption({ label: 'e2e-writer' });
    await expect(page.getByRole('list', { name: 'What e2e-writer lacks' }).getByRole('listitem')).toHaveText(['e2e-writer has no email account with a send grant']);
    await page.getByLabel('Send at').fill('06:45');
    const days = page.getByRole('group', { name: 'Days' });
    await days.getByRole('checkbox', { name: 'Sat' }).uncheck();
    await days.getByRole('checkbox', { name: 'Sun' }).uncheck();
    await expect(page.getByLabel('Voice')).toHaveValue(before.config.guidance); // the guidance, for every section
    await expect(page.getByRole('list', { name: 'Always applied' }).getByRole('listitem')).toHaveCount(before.always.length);
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText(/^Saved as version \d+/)).toBeVisible();
    await expect(page.getByText(/sent 06:45 Mon–Fri by e2e-writer/)).toBeVisible();
    expect((await (await page.request.get('/ui/api/briefing/config')).json()).task).toMatchObject(
      { agent: 'e2e-writer', time: '06:45', repeat: 'weekdays', days: ['mon', 'tue', 'wed', 'thu', 'fri'] });
    await page.reload();
    await page.getByRole('tab', { name: 'Delivery' }).click();
    await expect(page.getByLabel('Written by')).toHaveValue(String(writer));
    await expect(page.getByLabel('Send at')).toHaveValue('06:45');
    await expect(page.getByRole('group', { name: 'Days' }).getByRole('checkbox', { name: 'Sat' })).not.toBeChecked();
    await expect(page.getByRole('button', { name: 'Send one now' })).toHaveCount(0); // the Daily briefing page's overlay has it (docs/UI.md)
    // moved in the planner since the page loaded: a Save from another step leaves the task alone
    const [occ] = (await (await page.request.get(`/ui/api/goals?assignee_id=${writer}`)).json()).goals as { id: string }[];
    expect((await page.request.patch(`/ui/api/goals/${occ.id}`, { headers, data: { start_time: '08:15', apply: 'following' } })).status()).toBe(200);
    await page.getByRole('tab', { name: 'Sources' }).click();
    const saved = page.waitForResponse((r) => new URL(r.url()).pathname === '/ui/api/briefing/config' && r.request().method() === 'PUT');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    expect((await (await saved).json()).task.time).toBe('08:15');
  } finally {
    const h = await writeHeaders(page);
    await page.request.put('/ui/api/briefing/config', { headers: h, data: before.config });
    // the task this test made goes, from its first occurrence on (it's from tomorrow, so that's its only representative)
    const [task] = (await (await page.request.get(`/ui/api/goals?assignee_id=${writer}`)).json()).goals as { id: string }[];
    if (task) await page.request.delete(`/ui/api/goals/${task.id}?apply=following`, { headers: h });
    for (const id of [writer, blind]) await page.request.delete(`/ui/api/agents/${id}`, { headers: h });
  }
});

test('Try it: the agent writes one section as it stands, unsaved, and the page shows it under it; nothing is saved', async ({ page, playwright, baseURL }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const before = await (await page.request.get('/ui/api/briefing/config')).json();
  const kept = (await (await page.request.get('/ui/api/briefings')).json()).total;
  const agent = ((await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-trier', scopes: ['read', 'reading', 'write'] } })).json()) as { id: number }).id;
  const { token } = await (await page.request.post(`/ui/api/agents/${agent}/tokens`, { headers })).json();
  const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] }, extraHTTPHeaders: { Authorization: `Bearer ${token}` } });
  try {
    expect((await page.request.put('/ui/api/briefing/config', { headers, data: { ...before.config, task: { agent_id: agent } } })).status()).toBe(200);
    const version = (await (await page.request.get('/ui/api/briefing/config')).json()).version;
    await page.goto('/#/daily/settings');
    await page.getByRole('tab', { name: 'Sections' }).click();
    await expect(page.getByRole('tabpanel')).toContainText('Try it has e2e-trier write one section as it stands here, saved or not, from yesterday’s inputs:'
      + ' it costs one run of the agent, one trial at a time, and nothing is saved or sent.');
    const sections = page.getByRole('list', { name: 'Sections' });
    await expect(sections.getByRole('button', { name: 'Try it: To do' })).toHaveCount(0); // Listed by loam: no AI, nothing to try
    const prompt = sections.getByLabel('Prompt for the closing line');
    await prompt.fill('One short line to end on, not saved yet.');
    // Another tab tries the closing line first, as it stands there: this page learns of it from the 409, and polls it
    const config = { ...structuredClone(before.config), key: 'closing_thought' };
    config.sections.at(-1).prompt = 'One short line to end on, not saved yet.';
    expect((await page.request.post('/ui/api/briefing/trial', { headers, data: config })).status()).toBe(202);
    await sections.getByRole('button', { name: 'Try it: Day summary' }).click();
    await expect(page.getByText(/is still trying the closing line in Daily briefing: one trial at a time\. It ends when it answers/)).toBeVisible(); // the toast
    const box = sections.getByRole('status', { name: 'Trial of the closing line' });
    await expect(box).toContainText('e2e-trier is writing it from');
    const day = sections.getByRole('button', { name: 'Try it: Day summary' });
    await expect(day).toBeDisabled(); // one at a time, and said on the page, not only in a tooltip
    await expect(page.getByRole('tabpanel').getByText('e2e-trier is still trying the closing line in Daily briefing: one trial at a time.', { exact: true })).toBeVisible();
    await expect(day).toHaveAccessibleDescription('e2e-trier is still trying the closing line in Daily briefing: one trial at a time.');
    // The agent, as its run would: the trial its task names, the unsaved prompt, then its answer
    const { trial } = await (await page.request.get('/ui/api/briefing/trial')).json();
    const inputs = await (await api.get(`/api/v1/briefing/trials/${trial.id}`)).json();
    expect(inputs.briefing.sections.map((x: { key: string; prompt: string }) => [x.key, x.prompt])).toEqual([['closing_thought', 'One short line to end on, not saved yet.']]);
    expect((await api.post(`/api/v1/briefing/trials/${trial.id}`, { data: { sections: { closing_thought: 'Go **gently**.' } } })).status()).toBe(200);
    await expect(box).toContainText('A trial run by e2e-trier'); // the page asked again, and has it
    await expect(box.getByText('gently', { exact: true })).toHaveJSProperty('tagName', 'STRONG');
    await expect(box).toContainText('not saved, not sent');
    await expect(box).toContainText('Tried on yesterday’s inputs; a real briefing reads today’s.');
    await expect(sections.getByRole('button', { name: 'Try it: Day summary' })).toBeEnabled();
    await prompt.fill('Another line to end on.');
    await expect(box).toContainText('You’ve changed this section or the voice since it was tried');
    const now = await (await page.request.get('/ui/api/briefing/config')).json();
    expect([now.version, now.config.sections.at(-1).prompt]).toEqual([version, before.config.sections.at(-1).prompt]); // no version
    expect((await (await page.request.get('/ui/api/briefings')).json()).total).toBe(kept); // no briefing
  } finally {
    const h = await writeHeaders(page);
    await api.dispose();
    await page.request.put('/ui/api/briefing/config', { headers: h, data: before.config });
    const [task] = (await (await page.request.get(`/ui/api/goals?assignee_id=${agent}`)).json()).goals as { id: string }[];
    if (task) await page.request.delete(`/ui/api/goals/${task.id}?apply=following`, { headers: h });
    await page.request.delete(`/ui/api/agents/${agent}`, { headers: h });
  }
});

test('Templates: a new one is a copy with its own days, a day another has is refused, and it is renamed and deleted', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const before = await (await page.request.get('/ui/api/briefing/config')).json();
  const agent = ((await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-templater', scopes: ['read', 'reading', 'write'] } })).json()) as { id: number }).id;
  const templates = async () => (await (await page.request.get('/ui/api/briefing/config')).json()).templates as { id: number; name: string; task: { days: string[] } | null }[];
  try {
    const weekdays = ['mon', 'tue', 'wed', 'thu', 'fri'];
    expect((await page.request.put('/ui/api/briefing/config', { headers, data: { ...before.config, task: { agent_id: agent, days: weekdays } } })).status()).toBe(200);
    await page.goto('/#/daily/settings');
    const pick = page.getByLabel('Template', { exact: true });
    await expect(pick.locator('option:checked')).toHaveText('Daily briefing');
    const remove = page.getByRole('button', { name: 'Delete', exact: true });
    await expect(remove).toBeDisabled(); // and says why, in words
    await expect(remove).toHaveAccessibleDescription('One template always stays: make another to delete this one.');
    await expect(page.getByText('One template always stays: make another to delete this one.')).toBeVisible();
    await page.getByRole('button', { name: 'Rename' }).click();
    await page.getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('button', { name: 'Rename' })).toBeFocused(); // back where it opened
    await page.getByRole('button', { name: '+ New template' }).click();
    const name = page.getByLabel('New template, a copy of Daily briefing:');
    await expect(name).toBeFocused();
    await name.fill('Weekend');
    await name.press('Enter'); // names it: the page's form isn't saved
    await expect(pick.locator('option:checked')).toHaveText('Weekend');
    await expect(page.getByRole('button', { name: '+ New template' })).toBeFocused();
    await expect(page.getByText(/no agent writes it yet: pick one in Delivery/)).toBeVisible();

    await page.getByRole('tab', { name: 'Delivery' }).click();
    const days = page.getByRole('group', { name: 'Days' });
    for (const [day, ticked] of [['Mon', false], ['Fri', false], ['Sat', true], ['Sun', true]] as const) {
      await expect(days.getByRole('checkbox', { name: day })).toBeChecked({ checked: ticked }); // the days no other template has
    }
    await page.getByLabel('Written by').selectOption({ label: 'e2e-templater' });
    for (const day of ['Sat', 'Sun']) await days.getByRole('checkbox', { name: day }).uncheck();
    await expect(page.getByText('Tick the days it sends on: a template other than the first sends on none until you do')).toBeVisible();
    await expect(page.getByText('No day ticked: it goes out every day.')).toHaveCount(0); // only the first does
    for (const day of ['Sat', 'Sun']) await days.getByRole('checkbox', { name: day }).check();
    await days.getByRole('checkbox', { name: 'Mon' }).check();
    const clash = 'Daily briefing sends on Monday already, and two templates never send on the same day: untick it here, or take it off Daily briefing first';
    const said = page.getByRole('tabpanel').getByText(clash, { exact: true });
    await expect(said).toBeVisible();
    await expect(days).toHaveAccessibleDescription(clash);
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByRole('status').getByText(clash)).toBeVisible(); // the toast: nothing sent, nothing saved
    expect((await templates()).find((t) => t.name === 'Weekend')!.task).toBeNull();
    await days.getByRole('checkbox', { name: 'Mon' }).uncheck();
    await expect(said).toHaveCount(0);
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText(/^Saved as version \d+/)).toBeVisible();
    await expect(page.getByText(/sent 07:00 Sat and Sun by e2e-templater/)).toBeVisible();
    expect((await templates()).map((t) => [t.name, t.task?.days])).toEqual([['Daily briefing', weekdays], ['Weekend', ['sat', 'sun']]]);

    await page.getByLabel('Subject').fill('Not saved - {date}'); // a change not saved: leaving asks first
    page.once('dialog', (d) => void d.dismiss());
    await pick.selectOption({ label: 'Daily briefing' });
    await expect(pick.locator('option:checked')).toHaveText('Weekend');
    await expect(page.getByLabel('Subject')).toHaveValue('Not saved - {date}');
    page.once('dialog', (d) => void d.accept());
    await pick.selectOption({ label: 'Daily briefing' });
    await expect(page.getByText(/sent 07:00 Mon–Fri by e2e-templater/)).toBeVisible();
    await pick.selectOption({ label: 'Weekend' });
    await expect(page.getByText(/sent 07:00 Sat and Sun by e2e-templater/)).toBeVisible();
    await expect(page.getByLabel('Subject')).toHaveValue(before.config.subject);

    await page.getByLabel('Subject').fill('Kept - {date}');
    await page.getByRole('button', { name: 'Rename' }).click();
    await page.getByLabel('Name', { exact: true }).fill('Saturday and Sunday');
    await page.getByRole('button', { name: 'Save name' }).click();
    await expect(pick.locator('option:checked')).toHaveText('Saturday and Sunday');
    await expect(page.getByRole('button', { name: 'Rename' })).toBeFocused();
    await expect(page.getByLabel('Subject')).toHaveValue('Kept - {date}'); // a rename is the name only: the edit stays
    await remove.click();
    const confirmRow = page.getByRole('group', { name: 'Delete Saturday and Sunday' });
    await expect(confirmRow).toBeFocused();
    await confirmRow.getByRole('button', { name: 'Cancel' }).click();
    await expect(remove).toBeFocused();
    await remove.click();
    await confirmRow.getByRole('button', { name: 'Delete Saturday and Sunday' }).click();
    await expect(pick.locator('option')).toHaveText(['Daily briefing']);
    await expect(remove).toBeDisabled(); // one always stays
    await expect(pick).toBeFocused();
  } finally {
    const h = await writeHeaders(page);
    for (const t of (await templates()).slice(1)) await page.request.delete(`/ui/api/briefing/templates/${t.id}`, { headers: h });
    await page.request.put('/ui/api/briefing/config', { headers: h, data: before.config });
    for (const g of (await (await page.request.get(`/ui/api/goals?assignee_id=${agent}`)).json()).goals as { id: string }[]) {
      await page.request.delete(`/ui/api/goals/${g.id}?apply=following`, { headers: h });
    }
    await page.request.delete(`/ui/api/agents/${agent}`, { headers: h });
  }
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('the Daily briefing’s settings at 360 px, with no sideways scroll', async ({ page, playwright, baseURL }) => {
    const { calendars, cleanup } = await setUp(page, playwright, baseURL!);
    let made = 0;
    try {
      await untickAndRename(page);
      expect(await calendars()).not.toContain('E2E work calendar');
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      await page.getByRole('tab', { name: 'Delivery' }).click(); // its days and its save row wrap
      await expect(page.getByRole('group', { name: 'Days' })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      expect(await page.locator('.pane').evaluate((p) => p.scrollWidth <= p.clientWidth)).toBe(true); // Settings' page scrolls on its own
      // the Template bar's rows, with a long name: they wrap, and the confirm button stays one line
      const headers = await writeHeaders(page);
      made = (await (await page.request.post('/ui/api/briefing/templates', { headers, data: { name: 'Every other weekend, early and slow', copy_of: 1 } })).json()).template.id;
      await page.reload();
      await page.getByLabel('Template', { exact: true }).selectOption({ label: 'Every other weekend, early and slow' });
      await page.getByRole('button', { name: 'Rename' }).click();
      await expect(page.getByLabel('Name', { exact: true })).toBeFocused();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      expect(await page.locator('.pane').evaluate((p) => p.scrollWidth <= p.clientWidth)).toBe(true);
      await page.getByRole('button', { name: 'Delete', exact: true }).click();
      const yes = page.getByRole('button', { name: 'Delete Every other weekend, early and slow' });
      await expect(yes).toBeVisible();
      expect(await yes.evaluate((b) => b.scrollHeight <= b.clientHeight + 1)).toBe(true); // one line in its height
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
      expect(await page.locator('.pane').evaluate((p) => p.scrollWidth <= p.clientWidth)).toBe(true);
    } finally {
      if (made) await page.request.delete(`/ui/api/briefing/templates/${made}`, { headers: await writeHeaders(page) });
      await cleanup();
    }
  });
});
