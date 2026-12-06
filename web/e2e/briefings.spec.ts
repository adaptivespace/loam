// Daily: the briefings an agent sent, newest first, each shown as it went out in a sandboxed frame, with what
// became of it. The briefings are made through the agent API by an agent whose email account is switched off: none can
// go (409 when none of your addresses is set, as here unless email.spec.ts set one; else 403 from the gateway), and
// each is kept, as failed. The briefing has two sections on here, the day summary and the closing line, so what
// other specs left in this loam (Desk pages, highlights) asks for no section of its own.
import { expect, freshCode, test } from './fixtures';
import { createGoal, openPage, removeGoals, todayInLoam, writeHeaders } from './helpers';

test.afterEach(({ page }) => removeGoals(page, (t) => t === 'E2E briefing task'));

test('Daily briefing lists the briefings newest first and shows each in a sandbox without scripts', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const agent = await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-brief', scopes: ['read', 'reading'] } })).json();
  const imap = { config: { imap_host: 'imap.example.org' }, secret_refs: { imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' } };
  let account: { id: number } | undefined;
  const config = (await (await page.request.get('/ui/api/briefing/config')).json()).config;
  const two = { ...config, sections: config.sections.map((s: { key: string }) => ({ ...s, on: ['day_summary', 'closing_thought'].includes(s.key) })) };
  expect((await page.request.put('/ui/api/briefing/config', { headers, data: two })).ok()).toBe(true);
  try {
    const made = await page.request.post('/ui/api/accounts', {
      headers, data: { code: await freshCode(), connector: 'imap-smtp', name: 'e2e-brief@', type: 'agent', agent_id: agent.id, ...imap } });
    expect(made.status(), `setup: POST account: ${made.status()}`).toBe(201);
    account = (await made.json()) as { id: number };
    expect((await page.request.patch(`/ui/api/agents/${agent.id}`, { headers, data: { grants: [{ account_id: account.id, level: 'send' }] } })).ok()).toBe(true);
    const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
    const today = todayInLoam();
    await createGoal(page, { title: 'E2E briefing task', horizon: 'day', date: today });
    const send = (closing: string) => page.request.post('/api/v1/briefing', {
      headers: { Authorization: `Bearer ${token}` },
      data: { sections: { day_summary: 'Just the **E2E** task.', closing_thought: closing }, themes: [] },
    });
    for (const closing of ['The first one.', 'The second one.']) expect([403, 409]).toContain((await send(closing)).status()); // kept, not sent
    const [second, first] = (await (await page.request.get('/ui/api/briefings?limit=2')).json()).briefings;

    await openPage(page, 'Read', 'Daily briefing');
    await expect(page).toHaveURL(/#\/daily$/);
    // A full-width page (docs/UI.md, Daily briefing): the newest open, ‹ to the one before it, no › past the newest.
    const row = page.locator('.title-row');
    await expect(row.getByRole('heading', { level: 1, name: 'Daily briefing' })).toBeVisible();
    await expect(row.getByText(/^· 1 of \d+ in the archive$/)).toBeVisible();
    await expect(row.getByRole('link', { name: 'Next briefing' })).toHaveCount(0);
    await expect(row.getByRole('link', { name: 'Previous briefing' })).toHaveAttribute('href', `#/daily/${first.id}`);
    // It didn't go out: a word on the right, the whole sentence above the mail with where to look.
    await expect(row.getByText('Not sent', { exact: true })).toBeVisible();
    await expect(page.getByRole('main').getByText(/^Not sent: (None of your own email addresses is set|e2e-brief@ is switched off)/)).toBeVisible();
    await expect(page.locator('.notice').getByRole('link', { name: 'the briefing’s settings' })).toHaveAttribute('href', '#/daily/settings');
    // On a phone the right side (when, and from whom) is left out: it would take a line of its own. The notice stays.
    await expect(row.getByText(/^from e2e-brief/)).toBeVisible();
    const desk = page.viewportSize()!;
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(row.getByText(/^from e2e-brief/)).toHaveCount(0);
    await expect(row.getByText('Not sent', { exact: true })).toHaveCount(0);
    await expect(page.locator('.notice')).toBeVisible();
    await page.setViewportSize(desk);
    await expect(row.getByText(/^from e2e-brief/)).toBeVisible();
    // Send one now, the overlay's one tool: the template of the briefing on screen. Answered here, so no agent runs.
    const runs: string[] = [];
    await page.route('**/ui/api/briefing/run**', (r) => { runs.push(r.request().url()); return r.fulfill({ status: 202, json: { goal_id: 'e2e' } }); });
    await page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'Send one now' }).click();
    await expect(page.getByText(/^Your agent writes today’s .+ now$/)).toBeVisible();
    expect(runs.map((u) => new URL(u).searchParams.get('template'))).toEqual([second.template_id === null ? null : String(second.template_id)]);
    await page.unroute('**/ui/api/briefing/run**');

    const frame = page.locator('iframe');
    const sandbox = await frame.getAttribute('sandbox');
    expect(sandbox).not.toBeNull();
    expect(sandbox).not.toContain('allow-scripts');
    expect(sandbox).not.toContain('allow-same-origin');
    const mail = page.frameLocator('iframe');
    await expect(mail.getByText('The second one.')).toBeVisible();
    await expect(mail.getByText('E2E briefing task')).toHaveCount(0); // not listed: To do is off here
    await expect(mail.locator('strong', { hasText: /^E2E$/ })).toBeVisible(); // the day in prose, its bold as bold
    // Its own CSP lets the mail's inline styles apply (loam's wouldn't), and it runs no script.
    expect(await mail.locator('h3').first().evaluate((h) => getComputedStyle(h).borderTopStyle)).toBe('solid');

    await page.keyboard.press(','); // the one before it
    await expect(page).toHaveURL(new RegExp(`#/daily/${first.id}$`));
    await expect(mail.getByText('The first one.')).toBeVisible();
    await expect(row.getByText(/^· 2 of \d+ in the archive$/)).toBeVisible();
    await row.getByRole('link', { name: 'Next briefing' }).click();
    await expect(page).toHaveURL(new RegExp(`#/daily/${second.id}$`));
    await expect(mail.getByText('The second one.')).toBeVisible();

    await page.goto('/#/daily/999999'); // a link to a briefing loam doesn't have
    await expect(page.getByText('No such briefing.')).toBeVisible();
    await page.getByRole('link', { name: 'The newest one' }).click();
    await expect(page.frameLocator('iframe').getByText('The second one.')).toBeVisible();

    // One sent earlier has no dark palette: in loam's dark theme it keeps a light ground under its dark text.
    const old = '<!DOCTYPE html>\n<html>\n<head>\n    <meta charset="UTF-8">\n    <base target="_blank">\n    <title>Daily Briefing</title>\n</head>\n'
      + '<body style="font-family: Arial, sans-serif; line-height: 1.6; max-width: 640px; margin: 0 auto; padding: 20px; color: #333;">\n'
      + '    <p>Sent earlier.</p>\n</body>\n</html>\n';
    expect((await page.request.put(`/e2e/briefings/${first.id}/html`, { data: { html: old } })).status()).toBe(204);
    await page.evaluate(() => window.loamTheme?.set('dark'));
    await page.goto(`/#/daily/${first.id}`);
    const before = page.frameLocator('iframe');
    await expect(before.locator('p')).toHaveText('Sent earlier.');
    await expect(before.locator('html')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
    await expect(before.locator('p')).toHaveCSS('color', 'rgb(51, 51, 51)');
  } finally {
    await page.request.put('/ui/api/briefing/config', { headers, data: config });
    if (account) {
      const res = await page.request.delete(`/ui/api/accounts/${account.id}`, { headers });
      expect.soft(res.ok(), `cleanup: DELETE account ${account.id}: ${res.status()}`).toBe(true);
    }
    const gone = await page.request.delete(`/ui/api/agents/${agent.id}`, { headers });
    expect.soft(gone.ok(), `cleanup: DELETE agent ${agent.id}: ${gone.status()}`).toBe(true);
  }
});
