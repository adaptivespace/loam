// A Mattermost account in Settings → Channels: its server and its token by name, Test, its channels to tick
// (direct messages are synced, channels until you pick them), read-only by loam alone, and your address on it a user
// id shown with its username. The server is the pytest suite's fake (tests/fake_mattermost.py), wired in by
// web/e2e/server.py at https://mattermost.test; syncing and sending are tests/test_mattermost.py's.
import { enterCode, expect, test } from './fixtures';
import { writeHeaders } from './helpers';

const OWNER = 'owner000000000000000000000';

test('Mattermost account: server and token by name, Test, direct messages synced, your user id with its name', async ({ page }) => {
  await page.goto('/#/settings/channels/new');
  await expect(page.getByLabel('Connector')).toHaveValue('imap-smtp'); // the page has loaded its connectors and picked the first
  await page.getByLabel('Connector').selectOption('mattermost');
  await page.getByLabel('Name', { exact: true }).fill('e2e-mattermost');
  await expect(page.getByLabel('IMAP server')).toHaveCount(0); // no mail settings here
  await page.getByLabel('Server').fill('https://mattermost.test/');
  await page.getByLabel('Secret token').fill('TEST_MATTERMOST_TOKEN');
  await page.getByRole('button', { name: 'Create' }).click();
  await enterCode(page); // it names a secret: a fresh 6-digit code (ADR 0061)

  await expect(page).toHaveURL(/#\/settings\/channels\/\d+$/);
  await expect(page.getByText('mattermost · mattermost · read-only enforced by loam only')).toBeVisible();
  const id = page.url().split('/').pop();
  const saved = await page.evaluate(async (id) => (await fetch(`/ui/api/accounts/${id}`)).json(), id);
  expect(saved.config).toEqual({ url: 'https://mattermost.test' });
  expect(saved.secret_refs).toEqual({ token: 'TEST_MATTERMOST_TOKEN' });
  await expect(page.getByLabel('Server')).toHaveValue('https://mattermost.test'); // and it reads back

  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByText('ping ok, user @assistant, 2 channels')).toBeVisible();
  await page.getByRole('button', { name: 'Discover' }).click();
  const resources = page.getByRole('region', { name: 'Resources' });
  await expect(resources.getByLabel('Direct: @owner')).toBeChecked();
  await expect(resources.getByLabel('Adaptive Space › Town Square')).not.toBeChecked();
  await page.getByRole('button', { name: 'Switch on' }).click();
  await expect(page.getByRole('button', { name: 'Switch off' })).toBeVisible();

  // Your address on it is your user id (Settings → Addresses); loam asks the account who that is.
  await page.goto('/#/settings/addresses');
  const yours = page.getByRole('list', { name: 'Your addresses' });
  await expect(page.getByLabel('Channel', { exact: true })).toHaveValue('email'); // loaded, the first channel picked
  await page.getByLabel('Channel', { exact: true }).selectOption('mattermost');
  await expect(page.getByLabel('Your address', { exact: true })).toHaveAttribute('placeholder', 'your user id (26 letters and digits)');
  await page.getByLabel('Your address', { exact: true }).fill('@owner');
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(page.getByText('On Mattermost an address is a user id (yours: only that)')).toBeVisible();
  await page.getByLabel('Your address', { exact: true }).fill(OWNER);
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(yours.getByText(OWNER)).toBeVisible();
  await expect(yours.getByText('@owner', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: `Remove ${OWNER}` }).click();
  await enterCode(page); // removing one of your addresses: a fresh 6-digit code
  await expect(yours.getByText(OWNER)).toHaveCount(0);
  const gone = await page.request.delete(`/ui/api/accounts/${id}`, { headers: await writeHeaders(page) });
  expect(gone.status()).toBe(204);
});
