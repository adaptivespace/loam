// Settings → Setup. "Finish setting up loam" lists the walkthrough's steps from the same progress:
// one skipped is left, and opens its screen again, which goes back to Settings once it's left; About you, opened again,
// writes only what you change; back on Setup the focus is where you were; once nothing is left, one line says so and
// the nav counts nothing. A first goal skipped is done once any goal exists. Your calendar, your mail, the Reader's
// inbox and your notes are the checklist's only (the walkthrough never opened them): each connected from here for one
// 6-digit code, checked first and refused in plain words, or skipped. The Reader's inbox waits for you until it's confirmed in
// the Reader’s settings. Below them, where loam is reached and how it serves https, as its environment says, and where
// they're changed. On a desktop with the keyboard, and on a 360px phone by touch, each on a fresh server whose
// first run skipped both steps (loam.ts firstRun), with a calendar of the test's own to connect (`remote`), the
// server's own mail host (server.py's /e2e/imap, on this machine with a CA loam trusts there only) and its own git host
// for your notes (server.py's fake vaults: owner/notes.git).
import type { Locator, Page } from '@playwright/test';
import { createServer, type RequestListener } from 'node:http';
import { audit, expect, fits, test } from './fresh';
import { createGoal, writeHeaders } from './helpers';
import { firstRun } from './loam';
import { authenticator, totp } from './totp';

test.describe.configure({ timeout: 90_000 }); // a server's start, the first run, then a code or two to wait for

const items = (page: Page) => page.getByRole('list', { name: 'Finish setting up loam' }).getByRole('listitem');
// Agents, shown on each list but never left: these servers have no agent runner (setup-agents.spec.ts has it set up)
const AGENTS = /Agents.*Not set up on this computer/s;
// Backups, shown on each list but never left: these servers have no backup folder (backups.spec.ts has one)
const BACKUPS = /Backups.*No backup folder is set.*Not set up on this computer.*Backups, in the install guide/s;
const PRIVATE_PART = 'e2e-only-not-a-real-link-part'; // the link's private part, which no page may show again
const MAILBOX = { address: 'sam@example.org', password: 'e2e-only-not-a-real-password' }; // server.py's MAILBOX
const READER = { address: 'reader@example.org', password: 'e2e-only-not-a-real-reader-password' }; // server.py's READER
const WRONG = 'e2e-only-not-the-right-password';
const NOTES = { url: 'https://github.test/owner/notes.git', token: 'e2e-only-not-a-real-vault-token' }; // server.py's
const READ_ONLY_TOKEN = 'e2e-only-read-only-vault-token'; // one server.py's git host takes for reading only
/** A code the authenticator doesn't show now: the code's own refusal, without using up one of its steps. */
const wrongCode = (secret: string) => String((Number(totp(secret)) + 500_000) % 1_000_000).padStart(6, '0');

/** The mail server's address as Setup takes it: server.py's mail host, on this machine. */
const mailServer = async (page: Page) => `localhost:${(await (await page.request.get('/e2e/imap')).json()).port}`;

/** A calendar's server for one test, on a port the OS picks: its link (a feed at /calendar.ics?token=…, 404 elsewhere),
 *  or, refusing, an account whose every request is refused. stop() when the test ends. */
async function remote(handle: RequestListener) {
  const server = createServer(handle);
  await new Promise<void>((ok) => server.listen(0, '127.0.0.1', ok));
  return { url: `http://127.0.0.1:${(server.address() as { port: number }).port}`, stop: () => new Promise<void>((ok) => (server.close(() => ok()), server.closeAllConnections())) };
}
const FEED: RequestListener = (req, res) => {
  if (req.url !== `/calendar.ics?token=${PRIVATE_PART}`) return void res.writeHead(404).end();
  res.writeHead(200, { 'Content-Type': 'text/calendar' }).end(
    'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//e2e//EN\r\nX-WR-CALNAME:Sam’s calendar\r\nEND:VCALENDAR\r\n');
};
const REFUSING: RequestListener = (_req, res) => void res.writeHead(401, { 'WWW-Authenticate': 'Basic realm="e2e"' }).end();

/** Tab from where the focus is until `target` has it, as someone on the keyboard gets there. */
async function tabTo(page: Page, target: Locator) {
  for (let i = 0; i < 80; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error('Tab never reached it');
}

test.describe('desktop', () => {
  test('what’s left, done from Settings with the keyboard; then nothing is', async ({ page, fresh }) => {
    const calendar = await remote(FEED);
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    // Something of the owner's own in USER.md, which About you opened again leaves as it is
    const file = await (await page.request.get('/ui/api/user-md')).json();
    const put = await page.request.put('/ui/api/user-md', { data: { body: 'Works nights.', etag: file.etag }, headers: await writeHeaders(page) });
    expect(put.status()).toBe(200);

    await page.goto('/#/settings/setup');
    const heading = page.getByRole('heading', { level: 1 });
    const nav = page.getByRole('navigation', { name: 'Settings' });
    await expect(heading).toHaveText('Setup');
    await expect(nav.getByRole('link', { name: /^Setup/ })).toContainText('6 left');
    await expect(items(page)).toHaveText([/About you.*Skipped/s, /A first goal.*Skipped/s, /Your calendar.*Do it now/s, /Your mail.*Do it now/s,
      /The Reader’s mailbox.*Do it now/s, /Your notes.*Do it now/s, AGENTS, BACKUPS]);
    await expect(items(page).nth(2)).not.toContainText('Skipped'); // never opened: the walkthrough left them out
    await expect(items(page).nth(3)).not.toContainText('Skipped');
    await expect(items(page).nth(4)).not.toContainText('Skipped');
    await expect(items(page).nth(5)).not.toContainText('Skipped');
    await audit(page);

    // About you again: the name is written beside the owner's entry, and Settings is back with one step left
    await tabTo(page, page.getByRole('button', { name: 'Do it now: About you' }));
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('About you');
    await expect(page.getByLabel('Your name')).toBeFocused();
    await expect(page.getByRole('list', { name: 'Walkthrough progress' })).toHaveCount(0); // one screen, not a step of two
    await expect(page.getByText(/Step \d of \d/)).toHaveCount(0);
    await audit(page);
    await page.keyboard.type('Sam Example');
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');
    expect((await (await page.request.get('/ui/api/user-md')).json()).body).toBe('Works nights.\n\nName: Sam Example');
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Skipped/s, /Your calendar/, /Your mail/, /The Reader’s mailbox/, /Your notes/, AGENTS, BACKUPS]);
    await expect(page.getByRole('button', { name: 'Do it now: About you' })).toHaveCount(0); // done is done
    await expect(nav.getByRole('link', { name: /^Setup/ })).toContainText('5 left');

    // A first goal, from where the focus came back to
    await expect(page.getByRole('button', { name: 'Do it now: A first goal' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('All set, Sam Example');
    await expect(page.getByLabel('Your first goal, for today')).toBeFocused();
    await audit(page);
    await page.keyboard.type('Water the plants');
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');

    // Your calendar: a link that leads nowhere is said so in plain words, and nothing is saved; the right one, with a
    // fresh code, connects it
    await expect(page.getByRole('button', { name: 'Do it now: Your calendar' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Your calendar');
    await expect(page.getByRole('radio', { name: /A link to your calendar/ })).toBeFocused();
    await audit(page);
    await page.keyboard.press('Tab');
    const link = page.getByLabel('The link to your calendar');
    await expect(link).toBeFocused();
    await page.keyboard.type(`${calendar.url}/old.ics?token=${PRIVATE_PART}`);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(page.getByRole('alert')).toHaveText("loam reached that address, but didn't get a calendar from it. Check you copied the whole link, or try again later.");
    await expect(link).toBeFocused();
    await expect(link).toHaveValue(''); // emptied: never kept on the page
    await audit(page); // with its alert
    expect((await (await page.request.get('/ui/api/integrations')).json()).integrations).toEqual([]);
    await page.keyboard.type(`${calendar.url}/calendar.ics?token=${PRIVATE_PART}`);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');

    // Your mail: a password the server refuses is said so in plain words, emptied, and nothing is saved; the right one,
    // with a fresh code, connects it
    await expect(page.getByRole('button', { name: 'Do it now: Your mail' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Your mail');
    await expect(page.getByLabel('Your email address')).toBeFocused();
    await audit(page);
    await page.keyboard.type(MAILBOX.address);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await mailServer(page));
    await page.keyboard.press('Tab'); // the username: left empty, it's the address
    await page.keyboard.press('Tab');
    const mailPassword = page.getByLabel('Password', { exact: true });
    await expect(mailPassword).toBeFocused();
    await page.keyboard.type(WRONG);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(page.getByRole('alert')).toHaveText('The username or password was refused. If your provider has app passwords, make one for loam and use it here.');
    await expect(mailPassword).toBeFocused();
    await expect(mailPassword).toHaveValue('');
    await expect(page.getByLabel('Your email address')).toHaveValue(MAILBOX.address); // not a secret to type again
    await audit(page); // with its alert
    expect((await (await page.request.get('/ui/api/accounts')).json()).accounts).toEqual([]);
    await page.keyboard.type(MAILBOX.password);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');

    // The Reader's inbox, connected with the keyboard. The mailbox is only counted: the item waits for you, and its link
    // goes to the Reader’s settings
    await expect(page.getByRole('button', { name: 'Do it now: The Reader’s mailbox' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('The Reader’s mailbox');
    await expect(page.getByText('It should be a mailbox of its own, used for nothing else.', { exact: false })).toBeVisible();
    await expect(page.getByLabel('The Reader’s email address')).toBeFocused();
    await audit(page);
    await page.keyboard.type(READER.address);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await mailServer(page));
    await page.keyboard.press('Tab'); // the username: left empty, it's the address
    await page.keyboard.press('Tab');
    const readerPassword = page.getByLabel('Password', { exact: true });
    await expect(readerPassword).toBeFocused();
    await page.keyboard.type(READER.password);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');
    // every item is listed while one is left, the Reader's inbox with what it waits for
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Done/s, /Your calendar.*Done/s, /Your mail.*Done/s,
      /The Reader’s mailbox.*Connected\. loam reads nothing from it until you confirm there.*Waiting for you.*Confirm in the Reader’s settings/s,
      /Your notes.*Do it now/s, AGENTS, BACKUPS]);
    await expect(nav.getByRole('link', { name: /^Setup/ })).toContainText('2 left');
    const toReader = page.getByRole('link', { name: 'Confirm in the Reader’s settings: The Reader’s mailbox' });
    await expect(toReader).toBeFocused();
    await audit(page);

    // Your notes, the last, with the keyboard: its two choices (#90), then a git repository's: the repository's address, the
    // branch left empty, the token, the code
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Do it now: Your notes' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Your notes');
    await expect(page.getByText('Write your notes in loam, in Markdown, linked to each other.', { exact: false })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Start writing' })).toBeFocused();
    await audit(page);
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'I keep my notes in a git repository' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByLabel('The repository’s address')).toBeFocused();
    await audit(page);
    await page.keyboard.type(NOTES.url);
    await page.keyboard.press('Tab'); // the branch: left empty, it's the repository's own
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('Access token')).toBeFocused();
    await page.keyboard.type(NOTES.token);
    await page.keyboard.press('Tab');
    await page.keyboard.type(await code());
    await page.keyboard.press('Enter');
    await expect(heading).toHaveText('Setup');
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Done/s, /Your calendar.*Done/s, /Your mail.*Done/s,
      /The Reader’s mailbox.*Waiting for you/s, /Your notes.*Done/s, AGENTS, BACKUPS]); // read again on the way back: done at once
    await expect(nav.getByRole('link', { name: /^Setup/ })).toContainText('1 left');
    await expect(toReader).toBeFocused(); // the one left

    // The Reader's inbox confirmed in the Reader’s settings: nothing is left, so the list goes and the count with it
    const reader = async () => (await (await page.request.get('/ui/api/reading/inbox')).json()).inbox;
    await expect.poll(async () => (await reader()).state).toBe('confirm'); // counted: nothing imported or deleted until you say so
    await page.keyboard.press('Enter');
    await expect(page.getByRole('heading', { name: 'Reader settings', level: 1 })).toBeVisible();
    await expect(page.getByText('0 mails will be imported and deleted.')).toBeVisible();
    await tabTo(page, page.getByRole('button', { name: 'Import and delete them' }));
    await page.keyboard.press('Enter');
    await expect.poll(async () => (await reader()).state).toBe('importing');
    await page.goto('/#/settings/setup');
    await expect(heading).toHaveText('Setup');
    await expect(page.getByText('All done: nothing is left to set up.')).toBeVisible();
    await expect(items(page)).toHaveCount(0);
    await expect(nav.getByRole('link', { name: 'Setup', exact: true })).toBeVisible();
    const goals = await (await page.request.get('/ui/api/goals?q=Water%20the%20plants')).json();
    expect(JSON.stringify(goals)).toContain('Water the plants');
    const [made, notes, ...more] = (await (await page.request.get('/ui/api/integrations')).json()).integrations; // as they were made
    expect(more).toEqual([]);
    expect([made.kind, made.name, made.enabled, made.permission]).toEqual(['ics', 'Sam’s calendar', true, 'read']);
    expect(made.secret_refs).toEqual({ url: `ICS_${made.id}_URL` }); // a name loam picked, in its own store
    expect(JSON.stringify(await (await page.request.get('/ui/api/secrets')).json())).toContain(`ICS_${made.id}_URL`);
    expect(await page.content()).not.toContain(PRIVATE_PART);
    await calendar.stop();
    // One of yours, read only, private, switched on; its login config, its password in loam's store under a name loam picked
    const [mail] = (await (await page.request.get('/ui/api/accounts')).json()).accounts;
    expect([mail.connector, mail.name, mail.type, mail.ceiling, mail.level, mail.enabled]).toEqual(['imap-smtp', MAILBOX.address, 'yours', 'read', 'restricted', true]);
    expect([mail.config.imap_username, mail.config.smtp_host]).toEqual([MAILBOX.address, null]);
    expect(mail.secret_refs).toEqual({ imap_password: `IMAP_SMTP_${mail.id}_IMAP_PASSWORD` });
    expect(await page.content()).not.toContain(MAILBOX.password);
    // The Reader's inbox: its login config, its password in loam's store under a name loam picked
    const inbox = await reader();
    expect([inbox.config.user, inbox.config.imap_tls, inbox.config.folder]).toEqual([READER.address, 'tls', 'INBOX']);
    expect(inbox.secret_refs).toEqual({ imap_password: `READER_INBOX_${inbox.id}_IMAP_PASSWORD` });
    expect(await page.content()).not.toContain(READER.password);
    // Your notes: read and write, private, switched on; the token in loam's store under a name loam picked
    expect([notes.kind, notes.name, notes.enabled, notes.permission, notes.config.url, notes.config.level]).toEqual(['vault', 'notes', true, 'read_write', NOTES.url, 'restricted']);
    expect(notes.secret_refs).toEqual({ token: `VAULT_${notes.id}_TOKEN` });
    expect(await page.content()).not.toContain(NOTES.token);

    // Where loam is reached, as the installer leaves a fresh one here: no address, https off; and where it's changed
    await expect(page.getByText('Not set: loam doesn’t know the address you reach it at.')).toBeVisible();
    await expect(page.getByText('Off: loam itself serves plain http. Something in front of it can serve https, as the install guide shows.')).toBeVisible();
    await expect(page.getByText('Both are set on the computer loam runs on, so they can’t be changed here:')).toBeVisible();
    await expect(page.getByRole('link', { name: 'HTTPS, in the install guide' }))
      .toHaveAttribute('href', 'https://github.com/adaptivespace/loam/blob/HEAD/docs/INSTALL.md#https');
    await audit(page); // nothing left: the one line, and where loam is reached
  });
});

test.describe('phone', () => {
  test.use({
    viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true,
    freshEnv: { LOAM_PUBLIC_URL: 'https://loam.example.org', LOAM_HTTPS: 'internal' },
  });

  test('360px: Setup from the Settings index, a step skipped again stays left, a goal made counts, a refused calendar account said so, your mail and the Reader’s inbox connected, a token that can only read said so, the address and https shown', async ({ page, fresh }) => {
    const account = await remote(REFUSING);
    const { secret } = await firstRun(page, fresh.token);
    const code = authenticator(secret);
    await page.goto('/#/settings');
    const setup = page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: /^Setup/ });
    await expect(setup).toContainText('6 left');
    await fits(page);
    await audit(page);
    await setup.tap();
    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toHaveText('Setup');
    await expect(page.getByText('https://loam.example.org')).toBeVisible();
    await expect(page.getByText('On. loam serves https itself, with a certificate of its own that each of your devices trusts once.')).toBeVisible();
    await fits(page);
    await audit(page);

    // Opened and skipped again: still left, and back on Setup
    await page.getByRole('button', { name: 'Do it now: A first goal' }).tap();
    await expect(heading).toHaveText('All set');
    await fits(page);
    await audit(page);
    await page.getByRole('button', { name: 'Skip for now' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(items(page)).toHaveText([/About you.*Skipped/s, /A first goal.*Skipped/s, /Your calendar/, /Your mail/, /The Reader’s mailbox/, /Your notes/, AGENTS, BACKUPS]);
    await expect(page.getByRole('button', { name: 'Do it now: A first goal' })).toBeFocused(); // its own row, still left

    // About you, done from here
    await page.getByRole('button', { name: 'Do it now: About you' }).tap();
    await expect(heading).toHaveText('About you');
    await audit(page);
    await page.getByLabel('Your name').fill('Sam Example');
    await page.getByRole('button', { name: 'Save and continue' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Skipped/s, /Your calendar/, /Your mail/, /The Reader’s mailbox/, /Your notes/, AGENTS, BACKUPS]);
    await fits(page);

    // A calendar account whose password is refused: said in plain words, the password emptied; then skipped, it waits here
    await page.getByRole('button', { name: 'Do it now: Your calendar' }).tap();
    await expect(heading).toHaveText('Your calendar');
    await page.getByRole('radio', { name: /A calendar account/ }).tap();
    await page.getByLabel('The server’s address').fill(account.url);
    await page.getByLabel('Username', { exact: true }).fill('sam@example.org');
    const password = page.getByLabel('Password', { exact: true });
    await expect(password).toHaveAttribute('type', 'password');
    await expect(password).toHaveAttribute('autocomplete', 'new-password');
    await password.fill('app-password-e2e-refused');
    await expect(page.getByRole('checkbox', { name: /Let loam add events too/ })).not.toBeChecked(); // read only, unless you say
    await page.getByLabel('The 6-digit code your authenticator shows now').fill(await code());
    await fits(page);
    await page.getByRole('button', { name: 'Connect' }).tap();
    await expect(page.getByRole('alert')).toHaveText('The username or password was refused. If your provider has app passwords, make one for loam and use it here.');
    await expect(password).toHaveValue('');
    await expect(page.getByLabel('Username', { exact: true })).toHaveValue('sam@example.org'); // not a secret to type again
    await fits(page);
    await audit(page); // the account's fields, with its alert
    await page.getByRole('button', { name: 'Skip for now' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Skipped/s, /Your calendar.*Skipped/s, /Your mail/, /The Reader’s mailbox/, /Your notes/, AGENTS, BACKUPS]);
    await expect(page.getByRole('button', { name: 'Do it now: Your calendar' })).toBeFocused();
    expect(await page.content()).not.toContain('app-password-e2e-refused');

    // Your mail, by touch: what agents may do with it said in one line, the password hidden, connected for one code
    await page.getByRole('button', { name: 'Do it now: Your mail' }).tap();
    await expect(heading).toHaveText('Your mail');
    await expect(page.getByText('Agents can only read it, and only those you allow in Settings → Who can see what. It’s Restricted:', { exact: false })).toBeVisible();
    await page.getByLabel('Your email address').fill(MAILBOX.address);
    await page.getByLabel('The address of your mail server').fill(await mailServer(page));
    const mailPassword = page.getByLabel('Password', { exact: true });
    await expect(mailPassword).toHaveAttribute('type', 'password');
    await expect(mailPassword).toHaveAttribute('autocomplete', 'new-password');
    await mailPassword.fill(MAILBOX.password);
    await page.getByLabel('The 6-digit code your authenticator shows now').fill(await code());
    await fits(page);
    await audit(page);
    await page.getByRole('button', { name: 'Connect' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Skipped/s, /Your calendar.*Skipped/s, /Your mail.*Done/s, /The Reader’s mailbox/, /Your notes/, AGENTS, BACKUPS]);
    expect(await page.content()).not.toContain(MAILBOX.password);

    // The Reader's inbox, by touch: what it's for and that it's a mailbox of its own said, the password hidden. A wrong
    // code asks for the code alone again, the password kept; the right one connects it. Back on Setup, the focus is on
    // its link to the Reader’s settings, where it's confirmed. (Here, not on the desktop: that one's two refused checks and a wrong code would be three
    // failures, and the login's delay after three would refuse the next code.)
    await page.getByRole('button', { name: 'Do it now: The Reader’s mailbox' }).tap();
    await expect(heading).toHaveText('The Reader’s mailbox');
    await expect(page.getByText('An address you subscribe newsletters with; loam reads them into the Reader.', { exact: false })).toBeVisible();
    await expect(page.getByText('none is imported or deleted until you say so in the Reader’s settings', { exact: false })).toBeVisible();
    await fits(page);
    await audit(page);
    await page.getByLabel('The Reader’s email address').fill(READER.address);
    await page.getByLabel('The address of its mail server').fill(await mailServer(page));
    const readerPassword = page.getByLabel('Password', { exact: true });
    await expect(readerPassword).toHaveAttribute('type', 'password');
    await expect(readerPassword).toHaveAttribute('autocomplete', 'new-password');
    await readerPassword.fill(READER.password);
    const readerCode = page.getByLabel('The 6-digit code your authenticator shows now');
    await readerCode.fill(wrongCode(secret));
    await fits(page);
    await page.getByRole('button', { name: 'Connect' }).tap();
    await expect(page.getByRole('alert')).toHaveText('That code doesn’t match. Enter the 6-digit code your authenticator shows now.');
    await expect(readerCode).toBeFocused();
    await expect(readerCode).toHaveValue('');
    await expect(readerPassword).toHaveValue(READER.password); // only the code is asked for again
    expect((await (await page.request.get('/ui/api/reading/inbox')).json()).inbox).toBeNull();
    await fits(page);
    await audit(page); // with its alert
    await readerCode.fill(await code());
    await page.getByRole('button', { name: 'Connect' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Skipped/s, /Your calendar.*Skipped/s, /Your mail.*Done/s,
      /The Reader’s mailbox.*Waiting for you/s, /Your notes/, AGENTS, BACKUPS]); // connected, not done: confirming it is the Reader’s settings'
    await expect(page.getByRole('link', { name: 'Confirm in the Reader’s settings: The Reader’s mailbox' })).toBeFocused();
    await expect(page.getByRole('button', { name: 'Do it now: The Reader’s mailbox' })).toHaveCount(0);
    await fits(page);
    expect(await page.content()).not.toContain(READER.password);

    // Your notes, by touch: a git repository's, behind its two choices (#90): what it is and that loam writes to it said,
    // the token hidden. A token that may read but not write is said so in plain words and emptied, the address kept, and
    // nothing is saved; then skipped, it waits here
    await page.getByRole('button', { name: 'Do it now: Your notes' }).tap();
    await expect(heading).toHaveText('Your notes');
    await expect(page.getByText('loam reads them from it, and writes the ones changed in loam back to it', { exact: false })).toBeVisible();
    await fits(page);
    await page.getByRole('button', { name: 'I keep my notes in a git repository' }).tap();
    await expect(page.getByText('It’s Restricted: sensitive, but others may read it, so a run that has read it sends messages only to you.', { exact: false })).toBeVisible();
    await expect(page.getByText('No agent reads it until you give one Read on it, on the agent’s Access tab in Settings → Agents.', { exact: false })).toBeVisible();
    await fits(page);
    await audit(page);
    await page.getByLabel('The repository’s address').fill(NOTES.url);
    const token = page.getByLabel('Access token');
    await expect(token).toHaveAttribute('type', 'password');
    await expect(token).toHaveAttribute('autocomplete', 'new-password');
    await token.fill(READ_ONLY_TOKEN);
    await page.getByLabel('The 6-digit code your authenticator shows now').fill(await code());
    await page.getByRole('button', { name: 'Connect' }).tap();
    await expect(page.getByRole('alert')).toHaveText('That token can read the repository but not write to it: give it write access, then connect again.');
    await expect(token).toHaveValue('');
    await expect(page.getByLabel('The repository’s address')).toHaveValue(NOTES.url); // not a secret to type again
    expect((await (await page.request.get('/ui/api/integrations')).json()).integrations).toEqual([]);
    await fits(page);
    await audit(page); // with its alert
    await page.getByRole('button', { name: 'Skip for now' }).tap();
    await expect(heading).toHaveText('Setup');
    await expect(page.getByRole('button', { name: 'Do it now: Your notes' })).toBeFocused();
    expect(await page.content()).not.toContain(READ_ONLY_TOKEN);

    // A goal made on the board: the first goal skipped counts as done, so only the calendar is left
    await createGoal(page, { title: 'Call the dentist', horizon: 'week', date: '2026-11-23' });
    await page.reload();
    await expect(items(page)).toHaveText([/About you.*Done/s, /A first goal.*Done/s, /Your calendar.*Skipped/s, /Your mail.*Done/s,
      /The Reader’s mailbox.*Waiting for you/s, /Your notes.*Skipped/s, AGENTS, BACKUPS]);
    await fits(page);
    await account.stop();
  });
});
