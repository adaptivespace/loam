// Settings → Setup's "Agents". Without agents set up on this computer it says what they add and links to
// the install guide, with no button, and isn't counted as left. Once the runner is built (LOAM_RUNNER_RUNTIMES) and the
// orchestrator answers (its token used for GET /runs/due, as its long poll does), Do it now opens a screen that says
// whether your subscription is connected, and which script on loam's computer connects it (no token is typed in here:
// the owner, 2026-11-28), and picks your chief of staff. Each on a fresh server whose first run skipped both steps
// (loam.ts firstRun), on a desktop with the keyboard and on a 360px phone by touch. Nothing runs an agent: no model is
// ever asked.
import type { Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';

test.describe.configure({ timeout: 90_000 }); // a server's start and the first run

const TOKEN = 'sk-ant-oat01-e2e-only-not-a-real-token-K2'; // in the desktop server's environment, as claude-token.sh puts one in .env
const UNAVAILABLE = /Agents.*Agents take on tasks for you.*Not set up on this computer.*Agents, in the install guide/s;
const items = (page: Page) => page.getByRole('list', { name: 'Finish setting up loam' }).getByRole('listitem');
const agentsItem = (page: Page) => items(page).filter({ has: page.getByText('Agents', { exact: true }) });
/** The quiet count beside Setup in Settings' menu. */
const count = async (page: Page) => Number((await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: /^Setup/ })
  .innerText()).match(/(\d+) left/)?.[1] ?? 0);

/** The orchestrator answering, as it does: an orchestrator token, used for its long poll of the due runs. */
async function orchestratorAnswers(page: Page) {
  const issued = await page.request.post('/ui/api/orchestrator/tokens', { headers: await writeHeaders(page) });
  expect(issued.status()).toBe(201);
  const due = await page.request.get('/api/v1/runs/due', { headers: { Authorization: `Bearer ${(await issued.json()).token}` } });
  expect(due.status()).toBe(200);
}

async function agent(page: Page, name: string) {
  const made = await page.request.post('/ui/api/agents', { data: { name, scopes: ['read', 'write'] }, headers: await writeHeaders(page) });
  expect(made.status()).toBe(201);
}

test.describe('desktop', () => {
  test.use({ freshEnv: { LOAM_RUNNER_RUNTIMES: 'claude-code', CLAUDE_CODE_OAUTH_TOKEN: TOKEN } });

  test('not set up here: said, linked, not left; set up: the token said connected, a chief of staff picked, with the keyboard', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await page.goto('/#/settings/setup');
    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toHaveText('Setup');

    // The runner, but no orchestrator yet: nothing starts agents, so it's said where they're set up, and not counted
    await expect(agentsItem(page)).toHaveText(UNAVAILABLE);
    await expect(page.getByRole('button', { name: 'Do it now: Agents' })).toHaveCount(0); // no button that can't do anything
    await expect(page.getByRole('link', { name: 'Agents, in the install guide' }))
      .toHaveAttribute('href', 'https://github.com/adaptivespace/loam/blob/HEAD/docs/INSTALL.md#agents-optional');
    const before = await count(page);
    await audit(page);

    // The orchestrator answers, and an agent exists: the item is left, with Do it now
    await orchestratorAnswers(page);
    await agent(page, 'Chief');
    await page.reload();
    await expect(agentsItem(page)).toHaveText(/Agents.*Your Claude or ChatGPT subscription, and the agent your other agents report to\..*Do it now/s);
    expect(await count(page)).toBe(before + 1);
    await page.getByRole('button', { name: 'Do it now: Agents' }).focus();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Agents');

    // The token loam's environment has: said connected, with no field for one
    await expect(page.getByText('Connected. Your Claude token is set on the computer loam runs on.')).toBeVisible();
    await expect(page.locator('input[type="password"]')).toHaveCount(0);
    const picker = page.getByRole('combobox', { name: 'Chief of staff', exact: true });
    await expect(picker).toBeFocused();
    await expect(page.getByText('The agent your other agents report to: what needs you reaches you through it.')).toBeVisible();
    await audit(page);
    await expect(page.getByRole('button', { name: 'Done' })).toHaveCount(0); // no chief of staff yet
    await picker.selectOption({ label: 'Chief' });
    const done = page.getByRole('button', { name: 'Done' });
    await expect(done).toBeVisible();
    await done.focus();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');
    await expect(agentsItem(page)).toHaveText(/Agents.*Done/s);
    expect(await count(page)).toBe(before);

    // The pick is Settings → Agents' own; nothing was saved, and the page never held the token
    const agents = await (await page.request.get('/ui/api/agents')).json();
    expect(agents.chief_of_staff_id).toBe(agents.agents[0].id);
    expect((await (await page.request.get('/ui/api/secrets')).json()).secrets).toEqual([]);
    expect(await page.content()).not.toContain(TOKEN);
  });
});

test.describe('phone', () => {
  test.use({
    viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true,
    freshEnv: { LOAM_RUNNER_RUNTIMES: 'claude-code opencode', CLAUDE_CODE_OAUTH_TOKEN: '' },
  });

  test('360px: not set up here, then which scripts connect each subscription, no agent to pick yet, skipped', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await page.goto('/#/settings/setup');
    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toHaveText('Setup');
    await expect(agentsItem(page)).toHaveText(UNAVAILABLE);
    await fits(page);
    await audit(page);

    await orchestratorAnswers(page);
    await page.reload();
    await page.getByRole('button', { name: 'Do it now: Agents' }).tap();
    await expect(heading).toHaveText('Agents');
    // A quick install's command, with the runtimes the runner has, and a checkout's script
    await expect(page.getByText('Your Claude subscription isn’t connected yet. On the computer loam runs on, run bash install.sh --agents'
      + ' claude-code,opencode where you downloaded install.sh (with --dir FOLDER if you installed loam elsewhere), answer claude, and paste the token claude setup-token prints. In a'
      + ' checkout, scripts/claude-token.sh asks for it.', { exact: false })).toBeVisible();
    await expect(page.getByText('Your ChatGPT subscription isn’t connected yet. On the computer loam runs on, run bash install.sh --agents'
      + ' claude-code,opencode where you downloaded install.sh (with --dir FOLDER if you installed loam elsewhere), and answer chatgpt: loam signs in. In a checkout,'
      + ' scripts/openai-login.sh does.', { exact: false })).toBeVisible();
    await expect(page.getByText('You have no agents yet. Make one in Settings → Agents, then pick it here or there.')).toBeVisible();
    await expect(page.locator('input[type="password"]')).toHaveCount(0);
    await fits(page);
    await audit(page);

    // Nothing to connect from here, and no chief of staff to pick: skipped, it waits on Setup
    await page.getByRole('button', { name: 'Skip for now' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(agentsItem(page)).toHaveText(/Agents.*Skipped.*Do it now/s);
    await expect(page.getByRole('button', { name: 'Do it now: Agents' })).toBeFocused();
    await fits(page);
  });
});
