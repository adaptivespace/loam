// Settings → Agents → Providers (ADR 0071): a card per provider, first in the Agents group. ChatGPT signs in from the
// browser: the setting OpenAI needs first, the 6-digit code once the server asks for it, then the code to type at OpenAI
// with its countdown, the page going on by itself once it's typed (e2e's OpenAI: tests/fake_openai.py, its code "typed"
// by POST /e2e/openai/entered). A reload opens it again by itself; Remove asks for the code too. Claude's card guides the command on
// the computer loam runs on, with no field for its token. An Anthropic API key is added from Add a provider, checked by
// loam with Anthropic (e2e's: tests/fake_anthropic.py) before the code, and an agent's Profile picks it under Runs on
// (#74). On a desktop by keyboard and on a 360px phone by touch, each on a fresh server (fresh.ts) whose runner has
// Claude Code and OpenCode.
import type { Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { firstRun } from './loam';
import { authenticator, totp } from './totp';

test.describe.configure({ timeout: 150_000 }); // a server's start, and changes each on a 6-digit code of its own (totp.ts)
test.use({ freshEnv: { LOAM_RUNNER_RUNTIMES: 'claude-code opencode', CLAUDE_CODE_OAUTH_TOKEN: '' } });

const card = (page: Page, name: string) => page.getByRole('region', { name: new RegExp(`^${name}`) });
const dialog = (page: Page) => page.getByRole('dialog');
const PREREQUISITE = 'in ChatGPT → Settings → Security, turn on device code sign-in for Codex';
const KEY = 'sk-ant-api03-FAKE-test-only-not-a-real-key-Q7'; // the one e2e's Anthropic takes (tests/fake_anthropic.py)
const tab = (page: Page, name: string) => page.getByRole('tab', { name: new RegExp(`^${name}`) }).click();

test.describe('desktop', () => {
  test('the page, Claude’s guided step, and ChatGPT signed in, resumed, checked and removed, by keyboard', async ({ page, fresh }) => {
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    await page.goto('/#/settings/providers');
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Providers');
    const nav = page.getByRole('navigation', { name: 'Settings' }).getByRole('list', { name: 'Agents' }).getByRole('link');
    await expect(nav.first()).toHaveText('Providers');
    await expect(nav.first()).toHaveAttribute('aria-current', 'page');
    await expect(card(page, 'ChatGPT')).toContainText('Not connected');
    await expect(card(page, 'ChatGPT')).toContainText('Agents with Shell on ChatGPT can read your ChatGPT conversation history');
    await expect(card(page, 'Claude')).toContainText('Not connected');
    await audit(page);

    // Claude: the command on the computer loam runs on, Check again, and no field that takes the token
    await card(page, 'Claude').getByRole('button', { name: 'Set it up: Claude' }).focus();
    await page.keyboard.press('Enter');
    await expect(dialog(page).getByRole('heading', { name: 'Set up your Claude subscription' })).toBeVisible();
    await expect(dialog(page).locator('code').filter({ hasText: /^claude setup-token$/ })).toBeVisible();
    await expect(dialog(page).locator('code').filter({ hasText: /^bash install\.sh --agents claude-code,opencode$/ })).toBeVisible();
    await expect(dialog(page).getByRole('button', { name: 'Copy the command that makes a token' })).toBeVisible();
    await expect(dialog(page).locator('input, textarea, select, [contenteditable]')).toHaveCount(0); // no field, ever
    await expect(dialog(page)).toContainText('Anthropic’s terms don’t let apps like loam take your Claude sign-in');
    await dialog(page).getByRole('button', { name: 'Check again' }).click();
    await expect(dialog(page).getByRole('status')).toHaveText('loam doesn’t find a Claude token yet. It looked on the computer it runs on, then in its own store.');
    await audit(page);
    await page.keyboard.press('Escape');
    await expect(dialog(page)).toHaveCount(0);

    // ChatGPT: the setting first; Get a code asks for the 6-digit code, then shows the one to type at OpenAI
    await card(page, 'ChatGPT').getByRole('button', { name: 'Connect: ChatGPT' }).focus();
    await page.keyboard.press('Enter');
    await expect(dialog(page).getByRole('heading', { name: 'Connect your ChatGPT subscription' })).toBeVisible();
    await expect(dialog(page)).toContainText(`Before you start: ${PREREQUISITE}.`);
    const get = dialog(page).getByRole('button', { name: 'Get a code' });
    await expect(get).toBeFocused();
    await page.keyboard.press('Enter');
    const field = dialog(page).getByLabel('The 6-digit code your authenticator shows now');
    await expect(field).toBeFocused();
    await expect(dialog(page).getByRole('alert')).toHaveText(/^Signing loam in to ChatGPT decides whose account your agents’ work goes to/);
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(dialog(page).getByRole('heading', { name: 'Type this code at OpenAI' })).toBeFocused();
    await expect(dialog(page).getByLabel('Your one-time code')).toHaveText('ABCD-1234');
    const open = dialog(page).getByRole('link', { name: 'Open auth.openai.com' });
    await expect(open).toHaveAttribute('href', 'https://auth.openai.com/codex/device');
    await expect(open).toHaveAttribute('target', '_blank');
    await expect(dialog(page)).toContainText(/The code expires in 1[45]:\d\d\./);
    await expect(dialog(page).getByText('Waiting for you at OpenAI.')).toHaveRole('status');
    await audit(page);

    // A reload doesn't lose the sign-in: its dialog opens again by itself, with the same code, and asks for no code
    await page.reload();
    await expect(dialog(page).getByLabel('Your one-time code')).toHaveText('ABCD-1234');
    await expect(dialog(page).getByLabel('The 6-digit code your authenticator shows now')).toHaveCount(0);

    // Typed at OpenAI: the page goes on by itself
    expect((await page.request.post('/e2e/openai/entered')).status()).toBe(204);
    await expect(dialog(page).getByRole('heading', { name: 'Connected to ChatGPT' })).toBeFocused({ timeout: 10_000 });
    await page.keyboard.press('Tab');
    await expect(dialog(page).getByRole('button', { name: 'Done' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(card(page, 'ChatGPT')).toContainText('Connected');
    await expect(card(page, 'ChatGPT')).toContainText('ChatGPT subscription · runs in Codex and OpenCode · used by no agent yet');

    // Details: where it's kept; Check now asks the account
    await card(page, 'ChatGPT').getByRole('button', { name: 'Details: ChatGPT' }).click();
    await expect(card(page, 'ChatGPT')).toContainText('chatgpt.com only');
    await card(page, 'ChatGPT').getByRole('button', { name: 'Check now' }).click();
    await expect(card(page, 'ChatGPT').getByRole('status')).toHaveText('Works: your account offers 3 models in Codex. Checked just now.');
    await audit(page);

    // Remove: what it does, then the code, the focus on Cancel first
    await card(page, 'ChatGPT').getByRole('button', { name: 'Remove' }).click();
    await expect(card(page, 'ChatGPT').getByRole('button', { name: 'Cancel' })).toBeFocused();
    await expect(card(page, 'ChatGPT')).toContainText('Remove ChatGPT? No agent runs on it. This removes loam’s copy of the login; your ChatGPT account isn’t changed.');
    await card(page, 'ChatGPT').getByRole('button', { name: 'Remove ChatGPT' }).click();
    const again = card(page, 'ChatGPT').getByLabel('The 6-digit code your authenticator shows now');
    await expect(again).toBeFocused();
    await again.fill(await code());
    await again.press('Enter');
    await expect(card(page, 'ChatGPT')).toContainText('Not connected');
    await expect(page.getByText('Removed ChatGPT')).toBeVisible();
    expect(await page.content()).not.toMatch(/access-\d|refresh-\d|dev-1|verifier-1/);
  });
});

test.describe('desktop, Runs on', () => {
  test('an Anthropic API key added, refused then saved with the code; an agent runs on it, picked on its Profile; removed', async ({ page, fresh }) => {
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    // The cards not read: Add a provider says why rather than doing nothing
    const providers = (url: URL) => url.pathname === '/ui/api/providers';
    await page.route(providers, (route) => route.fulfill({ status: 503, json: { error: { code: 'secrets_unavailable', message: 'loam can’t read its store now.' } } }));
    await page.goto('/#/settings/providers');
    await page.getByRole('button', { name: 'Add a provider' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'loam can’t read its store now.' }).last()).toBeVisible();
    await expect(dialog(page)).toHaveCount(0);
    await page.unroute(providers);
    await page.reload();
    await expect(card(page, 'Anthropic API key')).toContainText('Not connected');
    await page.getByRole('button', { name: 'Add a provider' }).click();
    await expect(dialog(page).getByRole('heading', { name: 'Add a provider' })).toBeVisible();
    await expect(dialog(page).getByRole('button')).toHaveText(['', /^ChatGPT subscription/, /^Claude subscription/, /^Anthropic API key/, 'Cancel']);
    await audit(page);
    await dialog(page).getByRole('button', { name: /^Anthropic API key/ }).click();
    await expect(dialog(page).getByRole('heading', { name: 'Connect an Anthropic API key' })).toBeVisible();
    await expect(dialog(page)).toContainText('make the key in a workspace you keep for loam, and set that workspace’s monthly spend limit in the Claude Console');
    await expect(dialog(page).getByRole('link', { name: 'Spend limits' })).toHaveAttribute('href', 'https://platform.claude.com/spending/spend-limits');
    const key = dialog(page).getByLabel('Your Anthropic API key');
    await expect(key).toHaveAttribute('type', 'password');
    await expect(key).toHaveAttribute('autocomplete', 'new-password');

    // A subscription token, refused before anything; a key Anthropic refuses, emptied: neither asks for the code
    await key.fill('sk-ant-oat01-FAKE-e2e-only-a-subscription-token');
    await key.press('Enter');
    await expect(dialog(page).getByRole('alert')).toHaveText(/^That’s a Claude subscription token, from claude setup-token/);
    await key.fill('sk-ant-api03-FAKE-e2e-only-a-revoked-key');
    await dialog(page).getByRole('button', { name: 'Check and save' }).click();
    await expect(dialog(page).getByRole('alert')).toHaveText(/^Anthropic didn’t accept that key\./);
    await expect(key).toHaveValue('');
    await expect(dialog(page).getByLabel('The 6-digit code your authenticator shows now')).toHaveCount(0);
    await audit(page);

    // Accepted by Anthropic: then the code, and it's saved
    await key.fill(KEY);
    await key.press('Enter');
    const field = dialog(page).getByLabel('The 6-digit code your authenticator shows now');
    await expect(field).toBeFocused();
    await expect(dialog(page).getByRole('alert')).toHaveText(/^Saving a key your agents run on needs the 6-digit code/);
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(dialog(page).getByRole('heading', { name: 'Connected' })).toBeFocused();
    await dialog(page).getByRole('button', { name: 'Done' }).click();
    await expect(card(page, 'Anthropic API key')).toContainText('API key, billed per use · runs in Claude Code · used by no agent yet');
    await expect(card(page, 'Anthropic API key')).toContainText('The monthly spend limit of the key’s workspace, in the Claude Console under Spend limits');
    await card(page, 'Anthropic API key').getByRole('button', { name: 'Details: Anthropic API key' }).click();
    await card(page, 'Anthropic API key').getByRole('button', { name: 'Check now' }).click();
    await expect(card(page, 'Anthropic API key').getByRole('status')).toHaveText('Works: Anthropic lists 3 Claude models for the key. Checked just now.');
    expect(await page.content()).not.toContain(KEY);
    await audit(page);

    // Runs on: the provider first, each saying when it can't run an agent; then that provider's models
    await page.goto('/#/settings/agents/new');
    await page.getByLabel('Name', { exact: true }).fill('e2e-on-key');
    await tab(page, 'Profile');
    const runsOn = page.getByRole('combobox', { name: 'Runs on' });
    await expect(runsOn.locator('option')).toHaveText(['ChatGPT subscription (not connected)', 'Claude subscription (not connected)', 'Anthropic API key']);
    await expect(runsOn).toHaveValue('claude');
    await expect(page.getByRole('status').filter({ hasText: 'Your Claude subscription isn’t set up, so e2e-on-key can’t run on it.' })
      .getByRole('link', { name: 'Settings → Agents → Providers' })).toHaveAttribute('href', '#/settings/providers');
    await expect(page.getByRole('textbox', { name: 'Model' })).toBeVisible(); // typed: loam asks Anthropic nothing with Claude's token
    await runsOn.selectOption('anthropic');
    const model = page.getByRole('combobox', { name: 'Model' });
    await expect(model.locator('option')).toHaveText(['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-4-5']);
    await expect(model).toHaveValue('claude-opus-5-5');
    await expect(page.getByRole('combobox', { name: 'Runtime' })).toHaveCount(0); // a runtime to pick only on ChatGPT
    await expect(page.getByText('On your Anthropic API key, billed per use, in Claude Code. Its runs reach api.anthropic.com only.')).toBeVisible();
    await runsOn.selectOption('chatgpt');
    await expect(page.getByRole('combobox', { name: 'Runtime' }).locator('option')).toHaveText(['OpenCode']);
    await expect(page.getByRole('status').filter({ hasText: 'ChatGPT isn’t connected, so e2e-on-key can’t run on it.' })).toBeVisible();
    await runsOn.selectOption('anthropic');
    await model.selectOption('claude-haiku-4-5');
    await audit(page);
    await page.getByRole('button', { name: 'Create' }).click();
    await expect(page.getByText('Enabled · v1')).toBeVisible();
    const id = /agents\/(\d+)/.exec(page.url())![1];
    const saved = await (await page.request.get(`/ui/api/agents/${id}`)).json();
    expect([saved.runtime, saved.provider, saved.model]).toEqual(['claude-code', 'anthropic', 'claude-haiku-4-5']);

    // Removed: allowed while the agent runs on it, which its Profile then says
    await page.goto('/#/settings/providers');
    await expect(card(page, 'Anthropic API key')).toContainText('used by e2e-on-key');
    await card(page, 'Anthropic API key').getByRole('button', { name: 'Details: Anthropic API key' }).click();
    await card(page, 'Anthropic API key').getByRole('button', { name: 'Remove Anthropic API key' }).click();
    await expect(card(page, 'Anthropic API key')).toContainText('Remove the Anthropic API key? e2e-on-key will stop running until it’s connected again. This removes loam’s copy. To revoke the key itself, delete it at console.anthropic.com.');
    await card(page, 'Anthropic API key').getByRole('button', { name: 'Remove Anthropic API key' }).click();
    const again = card(page, 'Anthropic API key').getByLabel('The 6-digit code your authenticator shows now');
    await again.fill(await code());
    await again.press('Enter');
    await expect(card(page, 'Anthropic API key')).toContainText('Not connected');
    await page.goto(`/#/settings/agents/${id}/profile`);
    await expect(page.getByRole('combobox', { name: 'Runs on' })).toHaveValue('anthropic');
    await expect(page.getByRole('status').filter({ hasText: 'The Anthropic API key isn’t connected, so e2e-on-key can’t run on it.' })).toBeVisible();
  });
});

test.describe('phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('360px: refused in plain words, then started and cancelled, by touch', async ({ page, fresh }) => {
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    await page.goto('/#/settings/providers');
    await expect(card(page, 'ChatGPT')).toBeVisible();
    await fits(page);
    await audit(page);

    expect((await page.request.put('/e2e/openai/refuse?on=true')).status()).toBe(204);
    await card(page, 'ChatGPT').getByRole('button', { name: 'Connect: ChatGPT' }).tap();
    await dialog(page).getByRole('button', { name: 'Get a code' }).tap();
    const field = dialog(page).getByLabel('The 6-digit code your authenticator shows now');
    await field.fill('000000' === totp(secret) ? '111111' : '000000');
    await dialog(page).getByRole('button', { name: 'Get a code' }).tap();
    await expect(dialog(page).getByRole('alert').first()).toHaveText(/That code doesn’t match/);
    await field.fill(await code());
    await dialog(page).getByRole('button', { name: 'Get a code' }).tap();
    await expect(dialog(page).getByRole('alert')).toHaveText(`OpenAI didn’t start the sign-in. In ChatGPT → Settings → Security, turn on device code sign-in for Codex, then try again. Nothing changed.`);
    await fits(page);
    await audit(page);

    expect((await page.request.put('/e2e/openai/refuse?on=false')).status()).toBe(204);
    await dialog(page).getByRole('button', { name: 'Try again' }).tap();
    await dialog(page).getByRole('button', { name: 'Get a code' }).tap();
    await field.fill(await code());
    await dialog(page).getByRole('button', { name: 'Get a code' }).tap();
    await expect(dialog(page).getByLabel('Your one-time code')).toHaveText('ABCD-1234');
    await fits(page);
    await audit(page);
    await dialog(page).getByRole('button', { name: 'Cancel' }).tap();
    await expect(page.getByText('Sign-in cancelled. Nothing changed.')).toBeVisible();
    expect((await (await page.request.get('/ui/api/providers/chatgpt/sign-in')).json()).pending).toBeNull();
    await expect(card(page, 'ChatGPT')).toContainText('Not connected');
  });

  test('360px: an Anthropic API key connected by touch, and an agent’s Runs on', async ({ page, fresh }) => {
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    await page.goto('/#/settings/providers');
    await page.getByRole('button', { name: 'Add a provider' }).tap();
    await fits(page);
    await audit(page);
    await dialog(page).getByRole('button', { name: /^Anthropic API key/ }).tap();
    await dialog(page).getByLabel('Your Anthropic API key').fill(KEY);
    await dialog(page).getByRole('button', { name: 'Check and save' }).tap();
    await dialog(page).getByLabel('The 6-digit code your authenticator shows now').fill(await code());
    await fits(page);
    await audit(page);
    await dialog(page).getByRole('button', { name: 'Save' }).tap();
    await expect(dialog(page).getByRole('heading', { name: 'Connected' })).toBeVisible();
    await dialog(page).getByRole('button', { name: 'Done' }).tap();
    await expect(card(page, 'Anthropic API key')).toContainText('Connected');

    await page.goto('/#/settings/agents/new');
    await page.getByLabel('Name', { exact: true }).fill('e2e-phone');
    await tab(page, 'Profile');
    await page.getByRole('combobox', { name: 'Runs on' }).selectOption('anthropic');
    await expect(page.getByRole('combobox', { name: 'Model' })).toHaveValue('claude-opus-5-5');
    await fits(page);
    await audit(page);
  });
});
