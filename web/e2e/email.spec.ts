// An email account in Settings → Channels: its servers and TLS (no plain text to pick), secrets by name, no
// SMTP at all for one of yours, and its page saying read-only is loam's alone. No mail server here: connecting is
// tests/test_email.py's, against a scripted one.
import { enterCode, expect, test } from './fixtures';
import { writeHeaders } from './helpers';

test('Email account: added with secret names, no SMTP for one of yours, read-only by loam only', async ({ page }) => {
  await page.goto('/#/settings/channels/new');
  await page.getByLabel('Connector').selectOption('imap-smtp');
  await page.getByLabel('Name', { exact: true }).fill('e2e-mail@private');
  await expect(page.getByLabel('IMAP security').locator('option')).toHaveText(['TLS', 'STARTTLS']); // plain text isn't offered
  await page.getByLabel('IMAP security').selectOption('starttls');
  await expect(page.getByLabel('IMAP port')).toHaveValue('143'); // the usual port follows the mode
  await expect(page.getByText('None: nothing is ever sent from your own accounts.')).toBeVisible(); // Yours is the default type
  await expect(page.getByLabel('SMTP server')).toHaveCount(0);
  await page.getByLabel('IMAP server').fill('imap.example.org');
  await page.getByLabel('Secret imap_username').fill('MAIL_E2E_USERNAME');
  await page.getByLabel('Secret imap_password').fill('MAIL_E2E_PASSWORD');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  await expect(page).toHaveURL(/#\/settings\/channels\/\d+$/);
  await expect(page.getByText('imap-smtp · email · read-only enforced by loam only')).toBeVisible();
  const id = page.url().split('/').pop();
  const saved = await page.evaluate(async (id) => (await fetch(`/ui/api/accounts/${id}`)).json(), id);
  expect(saved.config).toMatchObject({ imap_host: 'imap.example.org', imap_port: 143, imap_tls: 'starttls', smtp_host: null, sync_days: 30 });
  expect(saved.secret_refs).toEqual({ imap_username: 'MAIL_E2E_USERNAME', imap_password: 'MAIL_E2E_PASSWORD' });

  // Shared, it may send: SMTP asks for the address it sends as and its login, and keeps them.
  await page.getByText('Shared', { exact: true }).click();
  await page.getByLabel('SMTP server').fill('smtp.example.org');
  await page.getByLabel('Sends as').fill('team@example.org');
  await page.getByLabel('Secret smtp_username').fill('MAIL_E2E_USERNAME');
  await page.getByLabel('Secret smtp_password').fill('MAIL_E2E_PASSWORD');
  await page.getByRole('button', { name: 'Save' }).click();
  await enterCode(page); // where it sends, and with which secrets (ADR 0061)
  await expect(page.getByText('Saved')).toBeVisible();
  const shared = await page.evaluate(async (id) => (await fetch(`/ui/api/accounts/${id}`)).json(), id);
  expect(shared.config).toMatchObject({ smtp_host: 'smtp.example.org', smtp_port: 465, addresses: ['team@example.org'] });
  expect(Object.keys(shared.secret_refs).sort()).toEqual(['imap_password', 'imap_username', 'smtp_password', 'smtp_username']);
  const gone = await page.request.delete(`/ui/api/accounts/${id}`, { headers: await writeHeaders(page) });
  expect(gone.status()).toBe(204);
});

test('Outlook.com account: Microsoft’s servers, its address and client id, no secrets', async ({ page }) => {
  await page.goto('/#/settings/channels/new');
  await page.getByLabel('Connector').selectOption('imap-smtp');
  await page.getByLabel('Name', { exact: true }).fill('e2e@outlook');
  await page.getByText('Shared', { exact: true }).click();
  await page.getByLabel('Sign-in').selectOption('microsoft');
  await expect(page.getByLabel('IMAP server')).toHaveCount(0); // Microsoft's, fixed
  await expect(page.getByLabel('Secret imap_password')).toHaveCount(0); // no password anywhere
  await page.getByLabel('Address', { exact: true }).fill('e2e@outlook.com');
  await page.getByLabel('Application (client) id').fill('00001111-aaaa-2222-bbbb-3333cccc4444');
  await page.getByRole('button', { name: 'Create' }).click();

  await expect(page).toHaveURL(/#\/settings\/channels\/\d+$/);
  const id = page.url().split('/').pop();
  const saved = await page.evaluate(async (id) => (await fetch(`/ui/api/accounts/${id}`)).json(), id);
  expect(saved.config).toMatchObject({ auth: 'microsoft', client_id: '00001111-aaaa-2222-bbbb-3333cccc4444', imap_host: 'outlook.office365.com',
    imap_port: 993, imap_tls: 'tls', smtp_host: 'smtp-mail.outlook.com', smtp_port: 587, smtp_tls: 'starttls', addresses: ['e2e@outlook.com'] });
  expect(saved.secret_refs).toEqual({});
  await expect(page.getByLabel('Sign-in')).toHaveValue('microsoft'); // and it reads back as one
  const gone = await page.request.delete(`/ui/api/accounts/${id}`, { headers: await writeHeaders(page) });
  expect(gone.status()).toBe(204);
});

test('Addresses: adding one is free; making one main and removing one take the 6-digit code', async ({ page }) => {
  await page.goto('/#/settings/addresses'); // You → Addresses (on Channels before an earlier change)
  const yours = page.getByRole('list', { name: 'Your addresses' });
  for (const address of ['e2e-main@example.org', 'e2e-other@example.org']) {
    await page.getByLabel('Channel', { exact: true }).selectOption('email');
    await page.getByLabel('Your address', { exact: true }).fill(address);
    await page.getByRole('button', { name: 'Add', exact: true }).click();
    await expect(yours.getByText(address)).toBeVisible(); // no code asked
  }
  await expect(page.getByLabel('The 6-digit code your authenticator shows now')).toHaveCount(0);
  const main = (address: string) => page.getByRole('button', { name: `Main: ${address}` });
  await main('e2e-main@example.org').click();
  await expect(page.getByRole('alert')).toContainText('Your main email address is where a password reset goes');
  await expect(main('e2e-main@example.org')).toHaveAttribute('aria-pressed', 'false'); // not before the code
  await enterCode(page);
  await expect(main('e2e-main@example.org')).toHaveAttribute('aria-pressed', 'true');
  await expect(main('e2e-main@example.org')).toBeFocused(); // the field gone, focus back on the same button
  await expect(page.getByLabel('The 6-digit code your authenticator shows now')).toHaveCount(0); // done: the field goes
  await page.setViewportSize({ width: 375, height: 800 }); // a phone: the row wraps within the screen
  const box = await yours.getByText('e2e-main@example.org').boundingBox();
  expect(box!.x + box!.width).toBeLessThanOrEqual(375);
  for (const address of ['e2e-main@example.org', 'e2e-other@example.org']) {
    await page.getByRole('button', { name: `Remove ${address}` }).click();
    await enterCode(page);
    await expect(yours.getByText(address)).toHaveCount(0);
    await expect(page.getByLabel('Your address', { exact: true })).toBeFocused(); // its row gone: to the field to add one
  }
});
