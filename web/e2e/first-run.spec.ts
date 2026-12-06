// A fresh loam, from the installer's setup link through the walkthrough (About you, then Done) to a first goal,
// in the browser alone. On a desktop with the keyboard only, where About you saves your name and the zone this browser
// suggests and a reload goes on where you were; and on a 360px phone by touch, where a stale link sends you for a fresh
// one, the zone set by the environment is shown, and another device goes on where the first stopped. Each test has a
// server of its own, as the installer leaves it (loam.ts freshLoam): the worker's is set up.
import { readFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { audit, expect, fits, OWNER, test } from './fresh';
import { calendarList } from './helpers';
import { totp } from './totp';

test.describe.configure({ timeout: 60_000 }); // a server's start, then the first run

const userMd = async (page: Page) => (await (await page.request.get('/ui/api/user-md')).json()).body;
const zoneOf = async (page: Page) => (await (await page.request.get('/ui/api/me')).json()).timezone;

test.describe('desktop', () => {
  // No LOAM_TIMEZONE, as install.sh leaves it now: the zone is a setting, which About you suggests from the browser
  test.use({ freshEnv: { LOAM_TIMEZONE: '' }, timezoneId: 'Asia/Tokyo' });

  test('the setup link to a first goal with the keyboard alone', async ({ page, fresh }) => {
    const heading = page.getByRole('heading', { level: 1 });
    await page.goto('/'); // without the link first: the screen that asks for it, audited here as on the phone
    await expect(heading).toHaveText('Open your setup link');
    await audit(page);
    await page.goto(`/setup#${fresh.token}`);
    await expect(heading).toHaveText('Two things to know first');
    expect(page.url()).not.toContain(fresh.token); // out of the address bar, the history and a bookmark at once
    expect(new URL(page.url()).pathname).toBe('/');
    await expect(page.getByText('Step 1 of 4 · Takes a minute · required · changes nothing')).toBeVisible();
    await audit(page);

    // Two things to know: each confirmed, from the keyboard
    await expect(page.getByRole('checkbox', { name: /no email reset/ })).toBeFocused();
    await page.keyboard.press('Space');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Space');
    await expect(page.getByRole('checkbox', { name: /Back up the file \.env/ })).toBeChecked();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');

    // The account
    await expect(heading).toHaveText('Create your account');
    await expect(page.getByText('Step 2 of 4 · Takes a minute · required · the username can’t be changed later, the password can')).toBeVisible();
    await expect(page.getByLabel('Username')).toBeFocused();
    await audit(page);
    await page.keyboard.type(OWNER.username);
    await page.keyboard.press('Tab');
    await page.keyboard.type(OWNER.password);

    // A page loam refuses for what it is, not for its link (insecure_origin, origin: as a server behind a misconfigured
    // proxy would answer): its message, on this step, with the link kept; only a stale link asks for a fresh one
    for (const [code, message] of [['insecure_origin', 'loam sets up over https only'], ['origin', 'Cross-origin request refused']]) {
      await page.route('**/ui/api/auth/setup/start', (route) => route.fulfill({ status: 403, json: { error: { code, message } } }), { times: 1 });
      await page.keyboard.press('Enter');
      await expect(page.getByRole('alert')).toHaveText(message);
      await expect(heading).toHaveText('Create your account');
    }
    await audit(page); // with its alert
    await page.keyboard.press('Enter');

    // The authenticator: the app's code for the key shown
    await expect(heading).toHaveText('Add your authenticator');
    await expect(page.getByText('Step 3 of 4 · Takes 2 minutes · required · a new phone can be set up later, from the computer loam runs on')).toBeVisible();
    await expect(page.getByRole('img', { name: 'QR code for your authenticator app' })).toBeVisible();
    const secret = (await page.locator('.secret').innerText()).replace(/\s/g, '');
    await expect(page.getByLabel('6-digit code')).toBeFocused();
    await audit(page);
    await page.keyboard.type(totp(secret));
    await page.keyboard.press('Enter');

    // The recovery codes, shown this once: downloaded from the keyboard, then confirmed saved
    await expect(heading).toHaveText('Save your recovery codes');
    await expect(page.getByText('Step 4 of 4 · Takes a minute · required · a new set can be made later in Settings → Sign-in and devices, which ends this one')).toBeVisible();
    const codes = await page.getByRole('list', { name: 'Recovery codes' }).getByRole('listitem').allInnerTexts();
    expect(codes).toHaveLength(10);
    await expect(page.getByRole('checkbox', { name: /I’ve saved my recovery codes/ })).toBeFocused();
    await audit(page);
    await page.keyboard.press('Shift+Tab');
    await expect(page.getByRole('button', { name: 'Download' })).toBeFocused();
    const [download] = await Promise.all([page.waitForEvent('download'), page.keyboard.press('Enter')]);
    expect(download.suggestedFilename()).toBe('loam-recovery-codes.txt');
    const file = readFileSync(await download.path(), 'utf8');
    expect(file).toContain(`loam recovery codes for ${new URL(fresh.url).host}`);
    for (const code of codes) expect(file).toContain(code);
    await page.keyboard.press('Tab');
    await page.keyboard.press('Space');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');

    // About you: the name and what to call you, into USER.md; the zone, this browser's, into the timezone setting
    await expect(heading).toHaveText('About you');
    await expect(page.getByText('Step 1 of 2 · Takes a minute · optional, so skip it if you like · change any of it later in Settings')).toBeVisible();
    await expect(page.getByLabel('Your name')).toBeFocused();
    await audit(page);
    await page.keyboard.type('Sam Example');
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('What should loam call you?')).toBeFocused();
    await page.keyboard.type('Sam');
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('Your timezone')).toBeFocused();
    await expect(page.getByLabel('Your timezone')).toHaveValue('Asia/Tokyo');
    await expect(page.getByText('Filled in from this device.')).toBeVisible();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Skip for now' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Save and continue' })).toBeFocused();
    await page.keyboard.press('Enter');

    // Done: what's set up, and a first goal
    await expect(heading).toHaveText('All set, Sam');
    await expect(page.getByText('Step 2 of 2 · Takes a minute · optional, so skip it if you like · change or delete the goal any time')).toBeVisible();
    await expect(page.getByRole('list', { name: 'What’s set up' })).toContainText('Set up: your name, Sam Example; what to call you, Sam; your timezone, Asia/Tokyo.');
    expect(await userMd(page)).toBe('Name: Sam Example\n\nLikes to be called: Sam');
    expect(await zoneOf(page)).toBe('Asia/Tokyo');
    await audit(page);

    // Left and come back: the walkthrough goes on where it stopped, kept on the server
    await page.reload();
    await expect(heading).toHaveText('All set, Sam');
    await expect(page.getByLabel('Your first goal, for today')).toBeFocused();
    await page.keyboard.type('Water the plants');
    await page.keyboard.press('Enter');

    const day = page.getByRole('region', { name: 'Day' });
    await expect(day.getByText('Water the plants')).toBeVisible();
    await page.reload(); // logged in, on the board: the walkthrough is over and doesn't show again
    await expect(day.getByText('Water the plants')).toBeVisible();
    await page.goto(`/setup#${fresh.token}`); // the link, used, opens loam and nothing else
    await expect(day).toBeVisible();
  });
});

test.describe('phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });

  test('360px: a stale link asks for a fresh one, pasted, and another device goes on to a first goal', async ({ page, fresh, browser }) => {
    const heading = page.getByRole('heading', { level: 1 });

    // Opened without the link: what it is, where it comes from, and how to get a fresh one
    await page.goto('/');
    await expect(heading).toHaveText('Open your setup link');
    await expect(page.getByText('run the installer again')).toBeVisible();
    await fits(page);
    await audit(page);

    // A link that doesn't work (here, made up) is found out when the account is made: back here, then on from there
    await page.getByLabel('Or paste the link here').fill(`${fresh.url}/setup#${'x'.repeat(43)}`);
    await page.getByRole('button', { name: 'Continue' }).tap();
    await expect(heading).toHaveText('Two things to know first');
    await fits(page);
    await audit(page);
    await page.getByRole('checkbox', { name: /no email reset/ }).tap();
    await page.getByRole('checkbox', { name: /Back up the file/ }).tap();
    await page.getByRole('button', { name: 'I understand, continue' }).tap();
    await expect(heading).toHaveText('Create your account');
    await fits(page);
    await audit(page);
    await page.getByLabel('Username').fill(OWNER.username);
    await page.getByLabel(/^Password/).fill(OWNER.password);
    await page.getByRole('button', { name: 'Continue' }).tap();
    await expect(heading).toHaveText('Open your setup link');
    await expect(page.getByRole('alert')).toHaveText(/This setup link doesn’t work|This setup link doesn't work/);
    await page.getByLabel('Or paste the link here').fill('not a link');
    await page.getByRole('button', { name: 'Continue' }).tap();
    await expect(page.getByRole('alert')).toHaveText(/That isn’t a setup link/);
    await audit(page); // with its alert
    await page.getByLabel('Or paste the link here').fill(`${fresh.url}/setup#${fresh.token}`);
    await page.getByRole('button', { name: 'Continue' }).tap();
    await expect(heading).toHaveText('Create your account'); // where it stopped, with what was typed
    await expect(page.getByLabel('Username')).toHaveValue(OWNER.username);
    await page.getByRole('button', { name: 'Continue' }).tap();

    await expect(heading).toHaveText('Add your authenticator');
    await fits(page);
    await audit(page);
    const secret = (await page.locator('.secret').innerText()).replace(/\s/g, '');
    // A phone can't scan its own screen: the authenticator app opens loam's otpauth:// link instead
    const app = page.getByRole('link', { name: 'Open in your authenticator app' });
    await expect(app).toBeVisible();
    await expect(app).toHaveAttribute('href', new RegExp(`^otpauth://totp/loam:${OWNER.username}\\?secret=${secret}&issuer=loam$`));
    await page.getByLabel('6-digit code').fill(totp(secret));
    await page.getByRole('button', { name: 'Finish setup' }).tap();

    await expect(heading).toHaveText('Save your recovery codes');
    const codes = page.getByRole('list', { name: 'Recovery codes' }).getByRole('listitem');
    await expect(codes).toHaveCount(10);
    const code = await codes.first().innerText();
    await fits(page);
    await audit(page);
    await page.getByRole('button', { name: 'Continue' }).tap(); // not before they're confirmed saved
    await expect(heading).toHaveText('Save your recovery codes');
    await page.getByRole('checkbox', { name: /I’ve saved my recovery codes/ }).tap();
    await page.getByRole('button', { name: 'Continue' }).tap();

    // About you, with the zone set by loam's environment (fresh.ts's LOAM_TIMEZONE): shown, not offered; skipped
    await expect(heading).toHaveText('About you');
    await expect(page.getByText('loam’s timezone is Europe/Berlin. It’s set on the computer loam runs on, so it can’t be changed here.')).toBeVisible();
    await expect(page.getByLabel('Your timezone')).toHaveCount(0);
    await fits(page);
    await audit(page);
    await page.getByRole('button', { name: 'Skip for now' }).tap();
    await expect(heading).toHaveText('All set');
    await expect(page.getByRole('list', { name: 'What’s set up' })).toContainText('Skipped: About you.');
    await fits(page);
    await audit(page);
    expect(await userMd(page)).toBe(''); // nothing written for a skipped step

    // Another phone, logged in with a recovery code: the walkthrough goes on there, at Done
    const other = await browser.newContext({ baseURL: fresh.url, viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true });
    const phone = await other.newPage();
    await phone.goto('/');
    await phone.getByLabel('Username').fill(OWNER.username);
    await phone.getByLabel('Password').fill(OWNER.password);
    await phone.getByRole('button', { name: 'Lost your phone? Use a recovery code' }).tap();
    await phone.getByLabel('Recovery code').fill(code);
    await phone.getByRole('button', { name: 'Log in' }).tap();
    await expect(phone.getByRole('heading', { level: 1 })).toHaveText('All set');
    await phone.getByLabel('Your first goal, for today').fill('Call the dentist');
    await phone.getByRole('button', { name: 'Add goal' }).tap();
    await calendarList(phone); // a phone opens on Calendar, whose Unplanned (the day's untimed goals) is in its folded list
    await expect(phone.getByText('Call the dentist')).toBeVisible();
    await fits(phone);
    await other.close();

    // Finished there: here too, at the next start
    await page.reload();
    await calendarList(page);
    await expect(page.getByText('Call the dentist')).toBeVisible();
  });
});
