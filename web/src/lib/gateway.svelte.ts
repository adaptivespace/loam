// The channel gateway: accounts, your addresses and the agents' allowlists, the held messages (Settings →
// Approvals) with the count the sidebar badge shows, and the global stop (§5). Only your session manages any of it;
// the policy itself is loam's (loam/gateway.py).

import { api } from './api';
import { dateIn, dayLabel, timeIn } from './format';
import { LEVELS, type Level, type SourceLevel } from './agents';

export { LEVELS };

export type AccountType = 'yours' | 'agent' | 'shared';
export type Account = {
  id: number; connector: string; channel: string | null; name: string; type: AccountType; level: SourceLevel; ceiling: Level;
  agent_id: number | null; agent: string | null; read_only_by: string | null; enabled: boolean; health: string; last_error: string | null;
  secret_refs: Record<string, string>; config: Record<string, unknown>; resources: { id: number; remote_id: string; name: string; synced: boolean }[];
  grants: { agent_id: number; agent: string; level: Level; effective: Level | null; resources: number[] | null }[];
  created_at: string; modified_at: string;
};
export type Connector = {
  connector: string; channel: string; secret_fields: string[]; optional_secret_fields: string[]; config_schema: Record<string, unknown>;
};
export type Recipient = { id: number; agent_id: number; channel: string; address: string; main: boolean; created_at: string };
/** A held GitHub write (loam/github_act.py, ADR 0063): what it is, where, as named when it was held, and that
 *  address on github.com. `words` and `template` are its kind, what Allow always is for ("commit a file", PUT
 *  /contents/{path}). Its text is the draft's `body`, shown raw (`reveal`): a comment's, a new issue's (`title` its
 *  title, `number` null), a review's (`event`, the `commit_id` and `base` it's of, its line comments); a label's has
 *  none, `labels` its names; a general write (`api`) has its `method`, `path` and JSON body (`json`), and a committed
 *  file's text (`content_text`). */
// `may_have_posted`: GitHub didn't answer for sure when it was sent (the agent's own try, or a Post): look there first.
export type GitHubKind = 'comment' | 'issue' | 'label_add' | 'label_remove' | 'review' | 'api';
export type ReviewEvent = 'COMMENT' | 'APPROVE' | 'REQUEST_CHANGES';
export type LineComment = { path: string; line: number; side: 'LEFT' | 'RIGHT'; start_line?: number; start_side?: 'LEFT' | 'RIGHT'; body: string };
export type GitHubAction = {
  kind: GitHubKind; template: string; words: string; repo: string; number: number | null; title: string | null; labels: string[] | null;
  event: ReviewEvent | null; commit_id: string | null; base: string | null; comments: LineComment[] | null;
  method: string | null; path: string | null; json: unknown; content_text: string | null; url: string; may_have_posted: boolean;
  code: string | null; // why allowing it, once too, takes the 6-digit code, in the server's words (github_act.code_needed); null: your session does
  covers: string | null; // what an Allow always of it lets through beyond its words (github_act.covers)
  allowed_always: boolean; // its kind is allowed always: it waits only for what its text holds
};
/** What Approvals says of a write whose every Allow takes the code: the server's sentence (which kinds is its rule alone), or null. */
export const codeNote = (g: Pick<GitHubAction, 'code'>): string | null => g.code && `${g.code} Allow once asks for it too, as Allow always does.`;
/** An Allow always: writes of `kind` on one repository by one agent go through without waiting, until removed. */
export type Allowance = { id: number; agent_id: number; agent: string; source_id: number; repo: string; account_id: number; kind: string; words: string; created_at: string };
export type Draft = {
  id: number; agent_id: number; agent: string; account_id: number; account: string | null; channel: string | null; to: string[];
  subject: string | null; body: string; has_html: boolean; in_reply_to: string | null; content_hash: string; reason: string; status: 'held' | 'sending' | 'sent' | 'discarded';
  error: string | null; created_at: string; decided_at: string | null;
  github: GitHubAction | null; // null: a message
};
export type LogEntry = {
  id: number; at: string; agent_id: number; agent: string; account_id: number; channel: string;
  action: 'sent' | 'refused' | 'held' | 'approved' | 'discarded' | 'failed'; to: string[]; content_hash: string; reason: string | null;
  outbox_id: number | null; by: string; run_id: number | null; // the run it happened in, when a run token sent it
  repo_id: string | null; kind: string | null; result: string | null; // a GitHub action's: GitHub's repository id, what it was, its URL once posted
  asked_github: boolean; // a refusal decided after loam asked GitHub: it counts toward the account's hour
};
/** What Approvals calls each kind of GitHub action. */
export const GITHUB_KINDS: Record<GitHubKind, string> = {
  comment: 'Comment', issue: 'New issue', label_add: 'Add labels', label_remove: 'Remove label', review: 'Review', api: 'Write',
};
/** A kind in words, as a sentence starts: "Commit a file". */
export const kindWords = (g: Pick<GitHubAction, 'words'>): string => g.words.charAt(0).toUpperCase() + g.words.slice(1);
/** A review's event, as GitHub's buttons say it. */
export const REVIEW_EVENTS: Record<ReviewEvent, string> = { COMMENT: 'Comment', APPROVE: 'Approve', REQUEST_CHANGES: 'Request changes' };
/** What Approvals says on a held approval (ADR 0063): loam can't take it back once posted. */
export const APPROVAL_STAYS = 'Your approval stays on this pull request when its author pushes again, unless its branch rule dismisses stale approvals.';

// Invisible and direction-changing characters (loam/github_act.py `hidden`, which this mirrors): format characters
// (zero-width ones, bidirectional controls, tags), controls but tab and line ends, private-use, unassigned and surrogate
// ones, every default-ignorable one (variation selectors, the Hangul fillers, U+034F, U+17B4…) and the blank braille pattern.
const HIDDEN = /[\p{Cf}\p{Co}\p{Cn}\p{Cs}\p{Default_Ignorable_Code_Point}\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F\u2800]/gu;

/** A held text as Approvals shows it: raw, never rendered, and every invisible or direction-changing character as its
 *  code (⟨U+202E⟩), so what you read is what would be posted. */
export const reveal = (text: string): string =>
  text.replace(HIDDEN, (c) => `⟨U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}⟩`);

/** A held GitHub action as Approvals shows it besides its text: what it does, a new issue's title and the labels one by
 *  one, each raw with its hidden characters as codes, so a label that looks like another can't pass for it. */
export const shownAction = (g: GitHubAction): { what: string; title: string | null; labels: string[]; request: string | null; json: string | null } => ({
  what: g.kind === 'review' && g.event ? `${GITHUB_KINDS.review} (${REVIEW_EVENTS[g.event]})` : g.kind === 'api' ? kindWords(g) : GITHUB_KINDS[g.kind],
  title: g.title === null ? null : reveal(g.title), labels: (g.labels ?? []).map(reveal),
  request: g.kind === 'api' ? reveal(`${g.method} ${g.path || '/'}`) : null,
  json: g.kind === 'api' && g.json != null ? reveal(JSON.stringify(g.json, null, 2)) : null,
});

/** A held review as Approvals shows it, or null for any other action: the commit it's of, whole (Post checks it's still
 *  the head), with its page on github.com under the pull request's address loam built (`url`, by the repository's name
 *  as GitHub gave it), only for a commit id of hex digits as loam took it: no other text of the agent's goes into the
 *  link; the base it was against; and each line comment where it goes (`path:line`, `path:start–line` for a range,
 *  "(old)" on the LEFT side, the old file's lines) with its text, all raw, hidden characters as codes. */
export const shownReview = (
  g: GitHubAction,
): { commit: string; commitUrl: string | null; base: string; comments: { where: string; body: string }[] } | null =>
  g.kind !== 'review' ? null : {
    commit: reveal(g.commit_id ?? ''),
    commitUrl: /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(g.commit_id ?? '') ? `${g.url}/commits/${g.commit_id}` : null,
    base: reveal(g.base ?? ''),
    comments: (g.comments ?? []).map((c) => ({
      where: `${reveal(c.path)}:${c.start_line ? `${c.start_line}–${c.line}` : c.line}${c.side === 'LEFT' ? ' (old)' : ''}`, body: reveal(c.body),
    })),
  };
/** Who a message is from, as loam decided it: `owner` only with the channel's proof that it's you. */
export type Provenance = 'owner' | 'known' | 'unknown';
/** A message that came in on an account (loam/inbound.py): who sent it first, what they wrote under `content`. */
export type InboundMessage = {
  id: number; account_id: number; account: string; channel: string | null; resource_id: number; resource: string; conversation: string;
  provenance: Provenance; trust: string; from: string; evidence: string | null; to: string[]; cc: string[]; date: string | null;
  message_id: string | null; in_reply_to: string | null; attachments: { name: string; size: number }[];
  content: { subject: string | null; snippet: string };
};
export const PROVENANCE_LABELS: Record<Provenance, string> = { owner: 'You', known: 'Known', unknown: 'Unknown' };

/** An email account's settings, as loam keeps them (loam/integrations/imap_smtp.py): never a secret. `auth`
 *  microsoft: an Outlook.com account, on Microsoft's servers, signed in with the Microsoft login loam holds. */
export type Tls = 'tls' | 'starttls';
export type EmailAuth = 'password' | 'microsoft';
export type EmailConfig = {
  auth: EmailAuth; client_id: string | null;
  imap_host: string; imap_port: number; imap_tls: Tls; smtp_host: string | null; smtp_port: number; smtp_tls: Tls;
  imap_username?: string | null; // the login, when it's config (Settings → Setup's, ADR 0062); else a secret reference
  addresses: string[]; sync_days: number; authserv_id: string | null; received_by: string[];
};
export const EMAIL = 'imap-smtp';
export const PORTS: Record<'imap' | 'smtp', Record<Tls, number>> = { imap: { tls: 993, starttls: 143 }, smtp: { tls: 465, starttls: 587 } };
export const OUTLOOK = { imap_host: 'outlook.office365.com', imap_port: 993, imap_tls: 'tls', smtp_host: 'smtp-mail.outlook.com', smtp_port: 587, smtp_tls: 'starttls' } as const;
export const EMAIL_DEFAULTS: EmailConfig = {
  auth: 'password', client_id: null, imap_host: '', imap_port: 993, imap_tls: 'tls', smtp_host: null, smtp_port: 465, smtp_tls: 'tls', addresses: [], sync_days: 30, authserv_id: null, received_by: [],
};

/** A Mattermost account's settings (loam/integrations/mattermost.py): the server; its token is a secret reference. */
export const MATTERMOST = 'mattermost';
export type MattermostConfig = { url: string };

/** Words in a list field ("a@x.org, b@x.org" or one per line), without blanks or repeats. */
export function words(text: string): string[] {
  return [...new Set(text.split(/[\s,;]+/).map((w) => w.trim()).filter(Boolean))];
}

/** What to save for an email account: SMTP (its server, addresses and login) only where a server is given, and never on
 *  one of yours, from which nothing is ever sent. Empty references are left out: loam asks for the ones it needs. An
 *  Outlook.com account has Microsoft's servers, its address (the mailbox it signs in as) and no references at all. */
export function emailSettings(config: EmailConfig, refs: Record<string, string>, type: AccountType): { config: EmailConfig; secret_refs: Record<string, string> } {
  const sends = type !== 'yours' && !!config.smtp_host?.trim();
  if (config.auth === 'microsoft') {
    return {
      config: { ...config, ...OUTLOOK, smtp_host: sends ? OUTLOOK.smtp_host : null, client_id: config.client_id?.trim() || null, imap_username: null,
                authserv_id: config.authserv_id?.trim() || null },
      secret_refs: {},
    };
  }
  const secret_refs = Object.fromEntries(Object.entries(refs).map(([k, v]) => [k, v.trim()]).filter(([k, v]) => v && (sends || !k.startsWith('smtp_'))));
  return {
    config: { ...config, imap_host: config.imap_host.trim(), smtp_host: sends ? config.smtp_host!.trim() : null, addresses: sends ? config.addresses : [],
              ...(config.imap_username != null ? { imap_username: config.imap_username.trim() || null } : {}),
              authserv_id: config.authserv_id?.trim() || null, client_id: null },
    secret_refs,
  };
}

/** Test's answer in one line: which secrets aren't found, else what the connection check found ("IMAP ok, 4 folders · SMTP auth ok"). */
export type AccountCheck = {
  ok: boolean; store: string; secrets: Record<string, { ref: string; found: boolean }>; checks?: { ok: boolean; message: string }[];
};
export function checkSummary(check: AccountCheck): string {
  const missing = Object.values(check.secrets).filter((s) => !s.found).map((s) => s.ref);
  if (missing.length) return `Not found in ${check.store}: ${missing.join(', ')}`;
  if (check.checks?.length) return check.checks.map((c) => c.message).join(' · ');
  const n = Object.keys(check.secrets).length;
  return `Test passed: its secret${n === 1 ? ' is' : 's are'} in ${check.store}`;
}

/** The global stop: while on, every agent's send is refused and no held draft can be sent. Its flips, newest first. */
export type Stop = { stopped: boolean; history: { id: number; at: string; stopped: boolean; by: string }[] };

export const TYPE_LABELS: Record<AccountType, string> = { yours: 'Yours', agent: 'An agent’s own', shared: 'Shared' };
export const LEVEL_LABELS: Record<Level, string> = {
  read: 'Read', draft: 'Draft: every message waits for you', send: 'Send: to its allowlist, the rest waits for you',
};

/** The levels a grant for this agent may have on the account: up to its ceiling, and none on another agent's own
 *  account. loam refuses anything else when you save (loam/agents.py); this keeps the choices to what it allows. */
export function levelsFor(account: Pick<Account, 'type' | 'agent_id' | 'ceiling'>, agentId: number | null): Level[] {
  if (account.type === 'agent' && account.agent_id !== agentId) return [];
  return LEVELS.slice(0, LEVELS.indexOf(account.ceiling) + 1);
}

/** When the stop was turned on, for "stopped since 14:02", in loam's time zone: the time on the same day as `now`, else
 *  the day too ("Wed 21 Oct, 09:05", the one date format). */
export function stoppedSince(at: string, tz: string, now = Date.now()): string {
  const [day, today] = [dateIn(at, tz), dateIn(new Date(now).toISOString(), tz)];
  return day === today ? timeIn(at, tz) : `${dayLabel(day, today)}, ${timeIn(at, tz)}`;
}

class Gateway {
  accounts = $state<Account[]>([]);
  connectors = $state<Connector[]>([]);
  drafts = $state<Draft[]>([]);
  held = $state(0); // the badge: drafts waiting for you
  stopped = $state(false); // the global stop, as /outbox reports it with the badge; it shows in red
  stop = $state<Stop | null>(null); // null until loaded: a stop switch never shows a state it hasn't read

  async loadStop() {
    this.stop = await api.get<Stop>('/gateway/stop');
    this.stopped = this.stop.stopped;
  }

  async setStopped(stopped: boolean) {
    this.stop = await api.patch<Stop>('/gateway/stop', { stopped });
    this.stopped = this.stop.stopped;
  }

  async loadAccounts() {
    ({ accounts: this.accounts, connectors: this.connectors } = await api.get<{ accounts: Account[]; connectors: Connector[] }>('/accounts'));
  }

  async loadOutbox() {
    ({ drafts: this.drafts, held: this.held, stopped: this.stopped } = await api.get<{ drafts: Draft[]; held: number; stopped: boolean }>('/outbox'));
  }

  /** The channels addresses can be kept for: those of the connectors installed. */
  get channels() {
    return [...new Set(this.connectors.map((c) => c.channel))].sort();
  }
}

export const gateway = new Gateway();
