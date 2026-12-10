// The Reader's Sources: its second tab, beside the Inbox, where every way into the Reader is added and managed
// the same way: a page you save, a feed you follow, a newsletter by mail. Pure, so vitest runs it.
//
// Its addresses:
// - #/reader/sources: the list;
// - #/reader/sources/feed/<id>, #/reader/sources/newsletter/<sender>, #/reader/sources/pages: a source in the pane;
// - any of these with ?add=page|feed|newsletter: that kind's form in the pane in its place, ?url= filling in a page's
//   address (the bookmarklet's #/reader/save lands on #/reader/sources?add=page&url=…); closed, the pane is as before.
import type { IconName } from '../components/Icon.svelte';

import { ago, dayLabel, loamDay, loamToday } from './format';
import type { Feed } from './readerfeeds';

export const SOURCES = '#/reader/sources';
export const ADD_KINDS = ['page', 'feed', 'newsletter'] as const;
export type AddKind = (typeof ADD_KINDS)[number];

/** A newsletter (loam.reader_newsletters.newsletter_json): its issues' sender, the name shown (yours, `named`, else the
 *  newest issue's From name), its counts, and whether you unsubscribed. */
export type Newsletter = {
  sender: string; name: string; named: boolean; from_name: string | null; documents: number; unread: number; inbox: number;
  last_at: string | null; first_at: string | null; unsubscribed_at: string | null; unsubscribed_by: 'one_click' | 'link' | 'mailto' | null;
  since_unsubscribed: number;
};
/** How to unsubscribe from one, by its newest issue that says (`found`: a link read from its text, not its headers). */
export type WayOut = { how: 'one_click' | 'link' | 'mailto' | null; url: string | null; mailto: string | null; found: boolean };
export type NewsletterDetail = Newsletter & { unsubscribe: WayOut };
/** POST …/unsubscribe's answer: done by One-Click, or an address for you to open (`reason`: why One-Click didn't work). */
export type Unsubscribed =
  | { unsubscribed: true; how: 'one_click'; newsletter: NewsletterDetail }
  | { unsubscribed: false; how: 'link' | 'mailto'; open: string; found: boolean; reason: string | null; newsletter: NewsletterDetail };

export type Pane = { kind: 'feed'; id: number } | { kind: 'newsletter'; sender: string } | { kind: 'pages' } | null;
export type SourcesRoute = { pane: Pane; add: AddKind | null; url: string | null };

/** What a Sources address shows, or null when it isn't one. */
export function sourcesRoute(hash: string): SourcesRoute | null {
  if (hash !== SOURCES && !hash.startsWith(`${SOURCES}/`) && !hash.startsWith(`${SOURCES}?`)) return null;
  const [path, query = ''] = hash.slice(SOURCES.length).split('?', 2);
  const params = new URLSearchParams(query);
  const add = (ADD_KINDS as readonly string[]).includes(params.get('add') ?? '') ? (params.get('add') as AddKind) : null;
  const url = params.get('url')?.trim() || null;
  const [, kind, key] = path.split('/');
  let pane: Pane = null;
  if (kind === 'feed' && /^[1-9][0-9]{0,15}$/.test(key ?? '')) pane = { kind: 'feed', id: Number(key) };
  else if (kind === 'newsletter' && key) {
    try {
      const sender = decodeURIComponent(key).toLowerCase();
      if (/^[^@\s/]+@[^@\s/]+$/.test(sender)) pane = { kind: 'newsletter', sender };
    } catch { /* a malformed address: the list */ }
  } else if (kind === 'pages') pane = { kind: 'pages' };
  return { pane, add, url };
}

export const feedHref = (id: number) => `${SOURCES}/feed/${id}`;
export const newsletterHref = (sender: string) => `${SOURCES}/newsletter/${encodeURIComponent(sender)}`;
export const PAGES_HREF = `${SOURCES}/pages`;
/** A source's pane's address. */
export const paneHref = (p: NonNullable<Pane>) => (p.kind === 'feed' ? feedHref(p.id) : p.kind === 'newsletter' ? newsletterHref(p.sender) : PAGES_HREF);
/** The Sources tab's add choices, also the Reader's + (docs/UI.md rule 16): one per kind of source. */
export const ADD_CHOICES = [
  { kind: 'page', label: 'Save a page', icon: 'page' },
  { kind: 'feed', label: 'Follow a feed', icon: 'feed' },
  { kind: 'newsletter', label: 'Get a newsletter', icon: 'mail' },
] as const satisfies readonly { kind: AddKind; label: string; icon: IconName }[];
/** Sources with a kind's form open (and, for a page, its address filled in), over the source `at` in the pane. */
export const addHref = (kind: AddKind, url?: string | null, at: Pane = null) =>
  `${at ? paneHref(at) : SOURCES}?add=${kind}${url ? `&url=${encodeURIComponent(url)}` : ''}`;

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const day = (iso: string) => dayLabel(loamDay(iso), loamToday());

/** A newsletter's line in the list: unsubscribed, else its unread issues, then when the last came. */
export function newsletterMeta(n: Newsletter): string {
  if (n.unsubscribed_at) return n.since_unsubscribed ? `Unsubscribed · ${plural(n.since_unsubscribed, 'issue')} since` : 'Unsubscribed';
  return [n.unread ? `${n.unread} unread` : null, n.last_at ? ago(n.last_at) : null].filter(Boolean).join(' · ');
}

/** What its pane says about unsubscribing: when and how you did, and what came after. */
export function unsubscribedNote(n: Newsletter): string | null {
  if (!n.unsubscribed_at) return null;
  const how = { one_click: 'by One-Click', link: 'by its link', mailto: 'by mail' }[n.unsubscribed_by ?? 'link'];
  const since = n.since_unsubscribed ? ` ${plural(n.since_unsubscribed, 'issue')} came after it: the sender may still be sending.` : '';
  return `You unsubscribed ${how} on ${day(n.unsubscribed_at)}.${since}`;
}

/** An address loam hands you to open, as it renders it: an https page or a mail, nothing else (no javascript:, data:). */
export const openable = (url: string | null | undefined): url is string => !!url && /^(https:\/\/|mailto:)/i.test(url);

/** What the Unsubscribe button does, as its hint says it; One-Click names the host loam will reach, as the mail's
 *  headers give it (ADR 0013's amendment: they aren't checked for DKIM yet). */
export function wayOutHint(w: WayOut): string {
  if (w.how === 'one_click') {
    let host = '';
    try {
      host = w.url ? new URL(w.url).hostname : '';
    } catch { /* not a URL: said without its host */ }
    return host ? `loam asks ${host} to remove you, in one click.` : 'loam asks the sender to remove you, in one click.';
  }
  if (w.how === 'mailto') return 'Opens a mail to the sender asking to remove you.';
  if (w.how === 'link') return w.found ? 'Opens the unsubscribe link at the foot of its latest issue.' : 'Opens the sender’s unsubscribe page.';
  return 'Its mails name no way to unsubscribe: use the link at the foot of an issue.';
}

/** A feed's line in the list. */
export function feedMeta(f: Feed): string {
  if (!f.enabled) return 'Paused';
  if (f.health === 'needs_attention' || f.health === 'failing') return 'Not working';
  if (f.health === 'new') return 'Not fetched yet';
  return [plural(f.documents, 'document'), f.ok_at ? ago(f.ok_at) : null].filter(Boolean).join(' · ');
}

/** The address a newsletter is subscribed with: the Reader's mailbox login, when it's an address. */
export const mailboxAddress = (user: string | null | undefined) => (user && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(user.trim()) ? user.trim() : null);
