import { describe, expect, it } from 'vitest';
import { asksAgain, INBOX_DEFAULTS, mailboxOf, portFor, readerNote, type Inbox } from './readerinbox';

const saved = (over: Partial<Inbox> = {}): Inbox => ({
  id: 1, config: { ...INBOX_DEFAULTS, imap_host: 'imap.example.org', user: 'reader@example.org' }, secret_refs: { imap_password: 'READER_INBOX_PASSWORD' },
  mailbox: 'reader@example.org@imap.example.org/INBOX', state: 'importing', mails: 0, counted_at: null, held: null, message: '', health: 'ok', syncing: false,
  last_run_at: null, last_success_at: null, last_error: null, next_run_at: null, failed: [], failed_total: 0, ...over,
});

describe('The Reader’s mailbox', () => {
  it('keys a mailbox by its user, host and folder, as loam does', () => {
    expect(mailboxOf({ ...INBOX_DEFAULTS, imap_host: ' IMAP.Example.org ', user: 'reader@example.org ', folder: 'Newsletters' }))
      .toBe('reader@example.org@imap.example.org/Newsletters');
  });
  it('asks again only for another mailbox', () => {
    const s = saved();
    expect(asksAgain(s, { ...s.config })).toBe(false);
    expect(asksAgain(s, { ...s.config, imap_port: 143, imap_tls: 'starttls' })).toBe(false);
    expect(asksAgain(s, { ...s.config, folder: 'Newsletters' })).toBe(true);
    expect(asksAgain(s, { ...s.config, user: 'other@example.org' })).toBe(true);
    expect(asksAgain(s, { ...s.config, imap_host: 'mail.example.org' })).toBe(true);
    expect(asksAgain(null, s.config)).toBe(false); // a new inbox is asked about anyway
    expect(asksAgain(saved({ state: 'new' }), { ...s.config, folder: 'Other' })).toBe(false); // nothing confirmed yet
  });
  it('moves a usual port with the TLS mode, and leaves another alone', () => {
    expect(portFor(993, 'starttls')).toBe(143);
    expect(portFor(143, 'tls')).toBe(993);
    expect(portFor(1993, 'starttls')).toBe(1993);
  });
  it('tells the Reader only what needs you', () => {
    expect(readerNote(null)).toBeNull();
    expect(readerNote(saved())).toBeNull();
    expect(readerNote(saved({ state: 'confirm', message: '3 mails will be imported and deleted.' })))
      .toBe('3 mails will be imported and deleted once you confirm in the Reader’s settings.');
    expect(readerNote(saved({ health: 'needs_attention', last_error: 'localhost: login refused' }))).toBe('The Reader’s mailbox isn’t working: localhost: login refused.');
  });
});
