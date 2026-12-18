// Loam's own backups, on a fresh server whose backup folder is a test's own (LOAM_BACKUP_MOUNT, where compose.yml
// mounts LOAM_BACKUP_DIR in loam's container; LOAM_BACKUP_DIR names it as the computer loam runs on does). The first
// backup is taken as loam starts, so Setup's Backups item is done by the first login, and Settings → Backups shows the
// folder, the last backup, the command that puts it back and .env to keep beside it; the time and how many to keep are
// saved there. A folder loam can't write to leaves the item to do: its screen says why, in plain words, and how to fix
// it. With no folder, Settings says so and how one is set (and finish-setup.spec.ts sees Setup say so on every list).
import { chmodSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, fits, test } from './fresh';
import { firstRun } from './loam';

test.describe.configure({ timeout: 90_000 }); // a server's start and the first run

const HOST = '/home/sam/loam-backups'; // LOAM_BACKUP_DIR, as the computer loam runs on names the folder
const OURS = /^loam-\d{4}-\d{2}-\d{2}-\d{6}Z-scheduled\.db$/;
const folder = () => mkdtempSync(join(tmpdir(), 'loam-backups-')); // one per describe and worker: never another test's backups
const backupsItem = (page: import('@playwright/test').Page) =>
  page.getByRole('list', { name: 'Finish setting up loam' }).getByRole('listitem').filter({ hasText: /^Backups/ });

test.describe('a backup folder', () => {
  const FOLDER = folder();
  test.use({ freshEnv: { LOAM_BACKUP_MOUNT: FOLDER, LOAM_BACKUP_DIR: HOST } });
  test.afterAll(() => rmSync(FOLDER, { recursive: true, force: true }));

  test('backed up as loam starts; Settings shows it, how to put it back, and when and how many', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    const [made] = readdirSync(FOLDER).filter((f) => OURS.test(f));
    expect(made).toBeTruthy();
    // a newer name someone else put there: Settings offers the copy loam made, never just the newest name
    writeFileSync(join(FOLDER, 'loam-2099-01-01-000000Z-scheduled.db'), 'not a backup of loam’s');

    await page.goto('/#/settings/setup');
    await expect(backupsItem(page)).toHaveText(/Backups.*A copy of your data every night.*Done/s);

    await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Backups' }).click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Backups');
    await expect(page.getByText(`${HOST}, on the computer loam runs on`)).toBeVisible();
    await expect(page.getByText(new RegExp(`^Worked, .*: ${made.replaceAll('.', '\\.')}, checked, [\\d.]+ [KM]B\\.$`))).toBeVisible();
    await expect(page.getByText(`~/loam/update.sh --restore ${HOST}/${made}`)).toBeVisible();
    await expect(page.getByText('Keep .env safe beside your backups.')).toBeVisible();

    // When and how many: saved, and still so after a reload
    const at = page.getByLabel('Every night at');
    await expect(at).toHaveValue('03:00');
    await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled(); // nothing changed yet
    await at.fill('22:30');
    await page.getByLabel('Backups to keep').fill('7');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.locator('form').getByRole('status')).toHaveText('Saved: every night at 22:30, the last 7 kept.');
    await page.reload();
    await expect(page.getByLabel('Every night at')).toHaveValue('22:30');
    await expect(page.getByLabel('Backups to keep')).toHaveValue('7');

    await page.setViewportSize({ width: 360, height: 740 }); // a phone: nothing wider than it
    await expect(page.getByLabel('Every night at')).toBeVisible();
    await fits(page);
  });
});

test.describe('a folder loam can’t write to', () => {
  const FOLDER = folder();
  chmodSync(FOLDER, 0o555); // as Linux leaves a folder of yours to loam's container
  test.use({ freshEnv: { LOAM_BACKUP_MOUNT: FOLDER, LOAM_BACKUP_DIR: HOST } });
  test.afterAll(() => (chmodSync(FOLDER, 0o755), rmSync(FOLDER, { recursive: true, force: true })));
  test.skip(process.getuid?.() === 0, 'root writes anywhere');

  test('Setup leaves it to do, and its screen says why and how to fix it', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await page.goto('/#/settings/setup');
    const doIt = page.getByRole('button', { name: 'Do it now: Backups' });
    await expect(backupsItem(page)).toContainText('A copy of your data every night');
    await doIt.click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Backups');
    await expect(page.locator('#backups-error')).toHaveText(
      `loam can't write to ${HOST}. On Linux, its container's user (10001) needs to: on the computer loam runs on, run chmod 1777 ${HOST}.`);
    await expect(page.getByText('Keep .env safe beside your backups.')).toBeVisible();
    await page.getByRole('button', { name: 'Back to Setup' }).click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Setup');
    await expect(doIt).toBeFocused(); // still left: the focus comes back to it
    expect(readdirSync(FOLDER)).toEqual([]);
  });
});

test.describe('no backup folder', () => {
  test('Settings says so plainly, and how one is set', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    await page.goto('/#/settings/backups');
    await expect(page.locator('#backups-none')).toContainText('No backup folder is set, so loam can’t back itself up.');
    await expect(page.locator('#backups-none')).toContainText('install.sh asks for it');
    await expect(page.getByRole('link', { name: 'Backups and restore, in the install guide' })).toHaveAttribute('href', /docs\/INSTALL\.md#backups-and-restore$/);
    await expect(page.getByLabel('Every night at')).toHaveCount(0);
    await expect(page.getByText('Keep .env safe beside your backups.')).toBeVisible();
  });
});
