import { describe, expect, it } from 'vitest';
import {
  EMAIL_DEFAULTS, checkSummary, codeNote, emailSettings, kindWords, levelsFor, reveal, shownAction, shownReview, stoppedSince, words, type GitHubAction,
} from './gateway.svelte';

describe('a held GitHub action’s text (ADR 0063)', () => {
  it('shows every invisible or direction-changing character as its code, and the rest as it is', () => {
    expect(reveal('ok\u202Edlrow\u200B @a\t\n\r\u{E0041}x\uFE0F\u3164')).toBe('ok⟨U+202E⟩dlrow⟨U+200B⟩ @a\t\n\r⟨U+E0041⟩x⟨U+FE0F⟩⟨U+3164⟩');
    expect(reveal('\u0000\u007F\uE000\uD800 ✓ é')).toBe('⟨U+0000⟩⟨U+007F⟩⟨U+E000⟩⟨U+D800⟩ ✓ é');
    expect(reveal('a\u034Fb\u17B4c\u180Bd\u2800e\u{E0100}f')).toBe('a⟨U+034F⟩b⟨U+17B4⟩c⟨U+180B⟩d⟨U+2800⟩e⟨U+E0100⟩f'); // default-ignorable, braille blank
    expect(reveal('![x](https://evil.example/a.png)')).toBe('![x](https://evil.example/a.png)'); // raw, never rendered
  });

  it('shows a new issue’s title and each label raw, one by one, their hidden characters as codes (4d)', () => {
    const held = (over: Partial<GitHubAction>): GitHubAction =>
      ({ kind: 'comment', template: 'POST /issues/{number}/comments', words: 'comment on an issue or a pull request', repo: 'octo-owner/site', number: 7,
         title: null, labels: null, event: null, commit_id: null, base: null, comments: null, method: null, path: null, json: null, content_text: null,
         url: 'https://github.com/octo-owner/site/issues/7', may_have_posted: false, code: null, covers: null, allowed_always: false, ...over });
    const plain = { request: null, json: null };
    expect(shownAction(held({}))).toEqual({ what: 'Comment', title: null, labels: [], ...plain });
    expect(shownAction(held({ kind: 'issue', number: null, title: 'Fix the **build**\u200B' }))).toEqual({ what: 'New issue', title: 'Fix the **build**⟨U+200B⟩', labels: [], ...plain });
    expect(shownAction(held({ kind: 'label_add', labels: ['bug', 'safe-to-test\u200D', 'a, b', '%2E%2E'] }))).toEqual(
      { what: 'Add labels', title: null, labels: ['bug', 'safe-to-test⟨U+200D⟩', 'a, b', '%2E%2E'], ...plain }); // a comma is a name's, not a separator
    expect(shownAction(held({ kind: 'label_remove', labels: ['do-not-merge'] })).what).toBe('Remove label');
  });

  it('shows a general write in words, with its request and JSON raw', () => {
    const write: GitHubAction = {
      kind: 'api', template: 'PUT /contents/{path}', words: 'commit a file', repo: 'octo-owner/site', number: null, title: null, labels: null, event: null,
      commit_id: null, base: null, comments: null, method: 'PUT', path: '/contents/docs/a.md', json: { message: 'Add a\u202E', content: 'aGk=' },
      content_text: 'hi', url: 'https://github.com/octo-owner/site', may_have_posted: false, code: null, covers: 'any file on any branch', allowed_always: false };
    expect(kindWords(write)).toBe('Commit a file');
    expect(shownAction(write)).toEqual({ what: 'Commit a file', title: null, labels: [], request: 'PUT /contents/docs/a.md',
      json: '{\n  "message": "Add a⟨U+202E⟩",\n  "content": "aGk="\n}' });
    expect(shownAction({ ...write, method: 'DELETE', path: '', json: null }).request).toBe('DELETE /');
  });

  it('shows a review’s event, its commit and base, and each line comment where it goes, raw (4e)', () => {
    const review = (over: Partial<GitHubAction>): GitHubAction => ({
      kind: 'review', template: 'POST /pulls/{number}/reviews {event: APPROVE}', words: 'approve a pull request', repo: 'octo-owner/site',
      number: 7, title: null, labels: null, event: 'APPROVE', commit_id: 'abc1234def'.padEnd(40, '0'), base: 'main', comments: [],
      method: null, path: null, json: null, content_text: null, url: 'https://github.com/octo-owner/site/pull/7', may_have_posted: false,
      code: 'Approving a pull request as you needs the 6-digit code your authenticator app shows now.', covers: null, allowed_always: false, ...over,
    });
    expect(shownAction(review({})).what).toBe('Review (Approve)');
    // the server's sentence, whatever the kind: the web keeps no copy of which kinds take the code
    expect(codeNote(review({}))).toBe('Approving a pull request as you needs the 6-digit code your authenticator app shows now. Allow once asks for it too, as Allow always does.');
    expect(codeNote({ code: 'Deleting a branch as you needs the code.' })).toMatch(/^Deleting a branch as you needs the code\. /);
    expect(codeNote({ code: null })).toBeNull();
    expect(shownAction(review({ event: 'REQUEST_CHANGES' })).what).toBe('Review (Request changes)');
    expect(shownAction(review({ event: 'COMMENT' })).what).toBe('Review (Comment)');
    const sha = 'abc1234def'.padEnd(40, '0');
    expect(shownReview(review({}))).toEqual({ commit: sha, commitUrl: `https://github.com/octo-owner/site/pull/7/commits/${sha}`, base: 'main', comments: [] });
    // a commit id loam didn't take as hex digits (it never would) links nowhere: only loam's own address goes into a link
    for (const odd of ['ABC'.padEnd(40, '0'), 'abc/../../x', 'a'.repeat(41), 'javascript:alert(1)']) {
      expect(shownReview(review({ commit_id: odd }))?.commitUrl).toBeNull();
    }
    expect(shownReview(review({ commit_id: 'f'.repeat(64) }))?.commitUrl).toBe(`https://github.com/octo-owner/site/pull/7/commits/${'f'.repeat(64)}`);
    expect(shownReview(review({
      base: 'ma\u202Ein',
      comments: [{ path: 'notes.md', line: 3, side: 'RIGHT', body: 'Why?' }, { path: 'notes.md', line: 2, side: 'LEFT', body: '```suggestion\nx\n```' },
        { path: 'src/a\u200B.py', start_line: 2, line: 3, side: 'RIGHT', start_side: 'RIGHT', body: '![x](https://evil.example/a.png)' },
        { path: 'old.md', start_line: 1, line: 3, side: 'LEFT', start_side: 'LEFT', body: 'ok\u2066' }],
    }))).toEqual({ commit: sha, commitUrl: `https://github.com/octo-owner/site/pull/7/commits/${sha}`, base: 'ma⟨U+202E⟩in', comments: [
      { where: 'notes.md:3', body: 'Why?' }, { where: 'notes.md:2 (old)', body: '```suggestion\nx\n```' }, // raw, never rendered
      { where: 'src/a⟨U+200B⟩.py:2–3', body: '![x](https://evil.example/a.png)' }, { where: 'old.md:1–3 (old)', body: 'ok⟨U+2066⟩' }] });
    expect(shownReview(review({ kind: 'comment' }))).toBeNull();
  });
});

describe('grant levels', () => {
  it('go up to the account’s ceiling', () => {
    expect(levelsFor({ type: 'yours', agent_id: null, ceiling: 'read' }, 3)).toEqual(['read']);
    expect(levelsFor({ type: 'shared', agent_id: null, ceiling: 'draft' }, 3)).toEqual(['read', 'draft']);
    expect(levelsFor({ type: 'agent', agent_id: 3, ceiling: 'send' }, 3)).toEqual(['read', 'draft', 'send']);
  });
  it('are none on another agent’s own account', () => {
    expect(levelsFor({ type: 'agent', agent_id: 4, ceiling: 'send' }, 3)).toEqual([]);
    expect(levelsFor({ type: 'agent', agent_id: 4, ceiling: 'send' }, null)).toEqual([]); // a new agent owns nothing yet
  });
});

describe('the stop’s notice', () => {
  it('says since when: the time today, the date and time before', () => {
    const now = Date.parse('2026-10-22T14:30:00Z');
    expect(stoppedSince('2026-10-22T12:02:00Z', 'Europe/Berlin', now)).toBe('14:02');
    expect(stoppedSince('2026-10-21T07:05:00Z', 'Europe/Berlin', now)).toBe('Wed 21 Oct, 09:05');
    expect(stoppedSince('2026-10-21T22:30:00Z', 'Europe/Berlin', now)).toBe('00:30'); // loam's day, not the browser's or UTC's
  });
});

describe('an email account’s settings', () => {
  const refs = { imap_username: ' MAIL_ASSISTANT_USERNAME ', imap_password: 'MAIL_ASSISTANT_PASSWORD', smtp_username: 'MAIL_ASSISTANT_USERNAME', smtp_password: '' };
  const config = { ...EMAIL_DEFAULTS, imap_host: ' imap.example.net ', smtp_host: 'smtp.example.net', addresses: ['assistant@example.net'], authserv_id: ' ' };
  it('keep SMTP and its login where a server is given', () => {
    const saved = emailSettings(config, refs, 'agent');
    expect(saved.config).toMatchObject({ imap_host: 'imap.example.net', smtp_host: 'smtp.example.net', addresses: ['assistant@example.net'], authserv_id: null });
    expect(saved.secret_refs).toEqual({ imap_username: 'MAIL_ASSISTANT_USERNAME', imap_password: 'MAIL_ASSISTANT_PASSWORD', smtp_username: 'MAIL_ASSISTANT_USERNAME' });
  });
  it('have no SMTP at all on one of yours, or without a server', () => {
    for (const saved of [emailSettings(config, refs, 'yours'), emailSettings({ ...config, smtp_host: ' ' }, refs, 'shared')]) {
      expect(saved.config).toMatchObject({ smtp_host: null, addresses: [] });
      expect(Object.keys(saved.secret_refs)).toEqual(['imap_username', 'imap_password']);
    }
  });
  it('are Microsoft’s servers and no references for an Outlook.com account', () => {
    const outlook = { ...EMAIL_DEFAULTS, auth: 'microsoft' as const, client_id: ' 00001111-aaaa-2222-bbbb-3333cccc4444 ', addresses: ['assistant@outlook.com'] };
    const sending = emailSettings({ ...outlook, smtp_host: 'smtp-mail.outlook.com' }, refs, 'agent');
    expect(sending.config).toMatchObject({ imap_host: 'outlook.office365.com', imap_port: 993, imap_tls: 'tls', smtp_host: 'smtp-mail.outlook.com',
      smtp_port: 587, smtp_tls: 'starttls', addresses: ['assistant@outlook.com'], client_id: '00001111-aaaa-2222-bbbb-3333cccc4444' });
    expect(sending.secret_refs).toEqual({});
    const mine = emailSettings({ ...outlook, smtp_host: 'smtp-mail.outlook.com' }, refs, 'yours'); // nothing is ever sent from yours
    expect(mine.config).toMatchObject({ smtp_host: null, addresses: ['assistant@outlook.com'] });
  });
  it('keep a login that is config, as Settings → Setup saves it, and leave none on an Outlook.com account (ADR 0062)', () => {
    const setup = { ...EMAIL_DEFAULTS, imap_host: 'imap.example.org', imap_username: ' sam@example.org ' };
    const saved = emailSettings(setup, { imap_password: 'IMAP_SMTP_12_IMAP_PASSWORD' }, 'yours');
    expect(saved.config.imap_username).toBe('sam@example.org');
    expect(saved.secret_refs).toEqual({ imap_password: 'IMAP_SMTP_12_IMAP_PASSWORD' });
    expect(emailSettings({ ...setup, auth: 'microsoft' }, {}, 'yours').config.imap_username).toBeNull(); // it signs in as its address
    expect('imap_username' in emailSettings(config, refs, 'agent').config).toBe(false); // one made in Channels: a reference, as before
  });
  it('take lists separated by commas or lines', () => {
    expect(words('a@x.org, b@x.org\n a@x.org ;c@x.org ')).toEqual(['a@x.org', 'b@x.org', 'c@x.org']);
  });
  it('report Test in one line: missing secrets first, else what the connection found', () => {
    const secrets = { imap_password: { ref: 'MAIL_ASSISTANT_PASSWORD', found: true } };
    expect(checkSummary({ ok: false, store: 'infisical', secrets: { x: { ref: 'MAIL_X', found: false } } })).toBe('Not found in infisical: MAIL_X');
    expect(checkSummary({ ok: true, store: 'infisical', secrets, checks: [{ ok: true, message: 'IMAP ok, 4 folders' }, { ok: true, message: 'SMTP auth ok' }] }))
      .toBe('IMAP ok, 4 folders · SMTP auth ok');
    expect(checkSummary({ ok: true, store: 'environment', secrets })).toBe('Test passed: its secret is in environment');
  });
});
