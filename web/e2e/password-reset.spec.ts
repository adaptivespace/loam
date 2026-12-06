// The login page's "Forgot your password?" emails a link to your main address, and the link sets a new password
// with the 6-digit code your authenticator shows; every device is signed out, and the new password logs in. The mail
// goes from your chief of staff's email account, here to the e2e server's SMTP fake (server.py, GET /e2e/smtp). On a
// desktop and on a 360px phone, each on a fresh server (fresh.ts), so the worker's own owner keeps its password.
import type { Page } from '@playwright/test';
import { audit, expect, fits, OWNER, test } from './fresh';
import { firstRun } from './loam';
import { authenticator } from './totp';

const NEW = 'a brand new passphrase';
const YOU = 'owner@example.org';

test.describe.configure({ timeout: 60_000 });
// loam mails a link only with an https LOAM_PUBLIC_URL; the test opens its token on this server, at localhost
test.use({ freshEnv: { LOAM_PUBLIC_URL: 'https://loam.example.org' } });

type Mail = { to: string; subject: string; text: string };
const sent = async (page: Page) => (await (await page.request.get('/e2e/smtp')).json()) as { port: number; user: string; mails: Mail[] };

/** Your chief of staff, with a send grant on its own email account at the SMTP fake, and your main address. */
async function mailSetUp(page: Page, code: () => Promise<string>) {
  const me = await page.request.get('/ui/api/me');
  const headers = { 'X-CSRF-Token': (await me.json()).csrf_token, Origin: new URL(me.url()).origin };
  const ok = async (res: Promise<import('@playwright/test').APIResponse>, what: string) => {
    const r = await res;
    expect(r.ok(), `setup: ${what}: ${r.status()} ${await r.text()}`).toBe(true);
    return r.json();
  };
  const { port, user } = await sent(page);
  const agent = await ok(page.request.post('/ui/api/agents', { headers, data: { name: 'Assistant', scopes: ['write'] } }), 'agent');
  const account = await ok(page.request.post('/ui/api/accounts', { headers, data: {
    code: await code(), connector: 'imap-smtp', name: 'assistant@', type: 'agent', agent_id: agent.id, level: 'standard',
    config: { imap_host: 'imap.example.org', smtp_host: 'localhost', smtp_port: port, addresses: [user] },
    secret_refs: { imap_username: 'E2E_SENDER_USERNAME', imap_password: 'E2E_SENDER_PASSWORD',
                   smtp_username: 'E2E_SENDER_USERNAME', smtp_password: 'E2E_SENDER_PASSWORD' },
  } }), 'account');
  await ok(page.request.patch(`/ui/api/accounts/${account.id}`, { headers, data: { enabled: true } }), 'switch on');
  await ok(page.request.patch(`/ui/api/agents/${agent.id}`, { headers, data: { grants: [{ account_id: account.id, level: 'send' }] } }), 'grant');
  await ok(page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: agent.id } }), 'chief of staff');
  const address = await ok(page.request.post('/ui/api/recipients', { headers, data: { agent_id: 0, channel: 'email', address: YOU } }), 'address');
  await ok(page.request.patch(`/ui/api/recipients/${address.id}`, { headers, data: { main: true, code: await code() } }), 'main address'); // a fresh code
}

for (const phone of [false, true]) {
  test.describe(phone ? '360px phone' : '1280px desktop', () => {
    test.use(phone ? { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true } : { viewport: { width: 1280, height: 800 } });

    test('a link by email and a fresh code set a new password, which then logs in', async ({ page, fresh }) => {
      const { secret } = await firstRun(page, fresh.token);
      const code = authenticator(secret);

      await mailSetUp(page, code);

      // Logged out: the login page's "Forgot your password?"
      await page.goto('/#/settings/sessions');
      await page.getByRole('row', { name: /This browser/ }).getByRole('button', { name: 'Log out' }).click();
      await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
      await page.getByRole('button', { name: 'Forgot your password?' }).click();
      await expect(page.getByRole('heading', { name: 'Forgot your password?' })).toBeVisible();
      await expect(page.getByText('No email? Reset it on the computer loam runs on: reset-password.sh.')).toBeVisible();
      await page.getByLabel('Your email address').fill('Owner@Example.org');
      await page.getByRole('button', { name: 'Email me a link' }).click();
      await expect(page.getByText('If that’s your address, a link is on its way. It works for 30 minutes.')).toBeVisible();
      if (phone) await fits(page);
      await audit(page);

      await expect.poll(async () => (await sent(page)).mails.length).toBe(1);
      const [mail] = (await sent(page)).mails;
      expect([mail.to, mail.subject]).toEqual([YOU, 'Reset your loam password']);
      const token = mail.text.match(/https:\/\/loam\.example\.org\/reset#([A-Za-z0-9_-]+)/)![1];

      // The link: its token out of the address bar at once; a new password and the code your authenticator shows now
      await page.goto(`/reset#${token}`);
      await expect(page.getByRole('heading', { name: 'Set a new password' })).toBeVisible();
      expect(page.url()).not.toContain(token);
      await page.getByLabel(/^New password/).fill(NEW);
      await page.getByLabel('6-digit code from your authenticator').fill(await code());
      if (phone) await fits(page);
      await audit(page);
      await page.getByRole('button', { name: 'Set new password' }).click();
      await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
      await expect(page.getByText('Password changed. Log in with your new one.')).toBeVisible();
      await expect.poll(async () => (await sent(page)).mails.map((m) => m.subject)).toEqual(['Reset your loam password', 'Your loam password was changed']);
      expect((await sent(page)).mails[1].text).toContain('If this wasn’t you');

      // The link worked once
      await page.goto(`/reset#${token}`);
      await page.getByLabel(/^New password/).fill('yet another passphrase');
      await page.getByLabel('6-digit code from your authenticator').fill(await code());
      await page.getByRole('button', { name: 'Set new password' }).click();
      await expect(page.getByRole('alert')).toHaveText(/This link doesn’t work: it was used/);
      await page.getByRole('button', { name: 'Back to log in' }).click();

      // The old password no longer logs in; the new one does
      await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
      await page.getByLabel('Username').fill(OWNER.username);
      await page.getByLabel('Password').fill(OWNER.password);
      const next = await code();
      await page.getByLabel('Authenticator code').fill(next);
      await page.getByRole('button', { name: 'Log in' }).click();
      await expect(page.getByRole('alert')).toHaveText('Invalid credentials');
      await page.getByLabel('Password').fill(NEW);
      await page.getByLabel('Authenticator code').fill(next); // the refusal didn't use the code
      await page.getByRole('button', { name: 'Log in' }).click();
      await expect(page.getByRole('heading', { name: 'Log in' })).toHaveCount(0);
    });
  });
}
