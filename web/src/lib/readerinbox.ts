// The Reader's mailbox (ADR 0027): a mailbox of its own, set in the Reader’s settings, whose every mail becomes a
// document in the Reader and is then deleted. loam counts a new mailbox first and empties it only once you confirm;
// a change of server, user or folder is another mailbox, and asks again. Pure, so vitest runs it.

export type InboxConfig = { imap_host: string; imap_port: number; imap_tls: 'tls' | 'starttls'; user: string; folder: string };
/** `new`: not looked at yet; `confirm`: counted, waiting for you. */
export type InboxState = 'new' | 'confirm' | 'importing';
export type FailedMail = { subject: string | null; sender: string | null; reason: string; at: string };
export type Inbox = {
  id: number; config: InboxConfig; secret_refs: Record<string, string>; mailbox: string; state: InboxState; mails: number | null; message: string;
  /** When `mails` was counted; `held`: without UIDPLUS, the mail another client marked deleted that holds back the expunge. */
  counted_at: string | null; held: string | null;
  health: string; syncing: boolean; last_run_at: string | null; last_success_at: string | null; last_error: string | null; next_run_at: string | null;
  failed: FailedMail[]; failed_total: number;
};

export const INBOX_DEFAULTS: InboxConfig = { imap_host: '', imap_port: 993, imap_tls: 'tls', user: '', folder: 'INBOX' };
export const SECRET = 'READER_INBOX_PASSWORD'; // what scripts/reader-inbox.sh stores
const PORTS = { tls: 993, starttls: 143 } as const;

/** The port after a change of TLS mode: one still at the other mode's usual number follows the mode. */
export const portFor = (port: number, tls: InboxConfig['imap_tls']) => (port === PORTS[tls === 'tls' ? 'starttls' : 'tls'] ? PORTS[tls] : port);

/** Which mailbox a form names, as loam keys its confirmation: user@host/folder (loam.integrations.reader_inbox.mailbox). */
export const mailboxOf = (c: InboxConfig) => `${c.user.trim()}@${c.imap_host.trim().toLowerCase()}/${c.folder.trim()}`;

/** Whether saving the form makes it another mailbox, so you're asked to confirm again (a port, TLS or secret doesn't). */
export const asksAgain = (saved: Inbox | null, form: InboxConfig) => !!saved && saved.state !== 'new' && saved.mailbox !== mailboxOf(form);

/** What the Reader shows about its inbox, beside Check mail: nothing while all is well. */
export function readerNote(inbox: Inbox | null): string | null {
  if (!inbox) return null;
  if (['failing', 'needs_attention'].includes(inbox.health)) return `The Reader’s mailbox isn’t working: ${inbox.last_error ?? 'see the Reader’s settings'}.`;
  if (inbox.state === 'confirm') return `${inbox.message.replace(/\.$/, '')} once you confirm in the Reader’s settings.`;
  return null;
}
