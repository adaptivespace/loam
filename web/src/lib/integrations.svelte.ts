// Settings → Sources: the list with health, one integration's detail and sync
// log, and the "needs attention" count the sidebar badge shows.

import { api } from './api';
import type { SourceLevel } from './agents';

export type Health = 'ok' | 'warning' | 'failing' | 'needs_attention' | 'disabled';
export type Permission = 'read' | 'read_write';
export type Source = {
  id: number; integration_id: number; remote_id: string; name: string; color: string | null; visible: boolean;
  permission_override: 'read' | null; tags_override: string[] | null; tags: string[]; writable: boolean; time_block: boolean; owner_only: boolean; last_synced_at: string | null;
  level?: SourceLevel; // a calendar's or a repository's own (ADR 0066): a repository's is standard when it's public
  status?: { branch?: string; head?: string; conflicts?: string[] } // a vault's clone
    & { visibility?: 'public' | 'private' | 'internal'; archived?: boolean; mine?: boolean; fork?: boolean; owner?: string; gone?: boolean }; // a GitHub repository, as GitHub said at the last sync
};
export type LogRow = {
  id: number; at: string; trigger: 'schedule' | 'manual' | 'write' | 'agent' | 'import' | 'push'; action: 'sync' | 'write' | 'discover' | 'memory';
  outcome: 'ok' | 'warning' | 'error' | 'conflict'; counts: Record<string, number> | null; message: string | null;
  details: Record<string, unknown> | null; acknowledged: boolean;
};
export type Integration = {
  id: number; kind: string; name: string; permission: Permission; capabilities: string[]; default_tags: string[];
  ways_in: WayIn[]; signin: SignIn | null; shapes?: string[]; // the declared kind (ADR 0034 §1): how its items come in, how it signs in, its shapes
  login?: { at: string } | null; // a kind whose script signs it in (`signin_script`): when it was signed in, or null
  config: Record<string, unknown>; secret_refs: Record<string, string>; interval_s: number; enabled: boolean; health: Health;
  syncing: boolean; last_run_at: string | null; last_success_at: string | null; last_error: string | null; consecutive_failures: number;
  next_run_at: string | null; attention: boolean; conflicts: number; item_count: number; created_at: string; modified_at: string;
  sources?: Source[];
  backfill?: { sent: number; total: number } | null; // Honcho's: your past words the backfill sends, null before it ran
  keep?: boolean; // notes kept in loam that only you get out of (ADR 0072): its page offers to keep them as they are now
};
export type WayIn = 'pull' | 'push' | 'import';
export type SignIn = 'secret' | 'held_login' | 'push_token';
export type KindInfo = { kind: string; capabilities: string[]; secret_fields: string[]; sync_mode: string; item_type: string; config_schema: Record<string, unknown>;
  ways_in: WayIn[]; signin: SignIn; shapes: string[];
  // What Settings says of it, from its declaration (ADR 0034 §2): its default interval, what it is, and the script that signs it in.
  interval_s?: number; about?: string | null; signin_script?: string | null };
/** Its items go into the library as documents with highlights (Snipd's episodes), not into its own source. */
export const shelved = (k: { shapes?: string[] } | null | undefined) => (k?.shapes ?? []).includes('document_with_highlights');
/** A hook: another app calls its address to add to your Inbox, or save a page to your Reader or make a task. By its shape, never its kind's name. */
export const hooked = (k: { shapes?: string[] } | null | undefined) => (k?.shapes ?? []).includes('inbox_entry');

/** Where loam is reached and how it serves https, as Settings → Setup shows it (GET /address). */
export type Address = { public_url: string | null; https: 'off' | 'internal' | 'auto' };

/** Where an entry in your Inbox came from, as you'd name it: a hook's own name (its id is the key's start), else its source. */
export function entryFrom(entry: { source: string; key: string }, list: { id: number; name: string }[]): string {
  if (entry.source !== 'webhook') return entry.source;
  const id = Number(entry.key.split(':')[0]);
  return list.find((i) => i.id === id)?.name ?? 'A hook';
}

/** A hook's address: at loam's public address when it has one, else where this page reached it. */
export const hookUrl = (id: number, address: Address | null, origin: string) =>
  `${(address?.public_url ?? origin).replace(/\/+$/, '')}/api/v1/integrations/${id}/push`;

/** Who can call a hook, in plain words, from how loam serves https: a sender reaches the hook where it reaches loam.
 *  `protocol`: this page's (location.protocol), for an address loam wasn't told: https there is something in front of loam. */
export function hookReach({ https, public_url }: Address, protocol: string): string {
  if (https === 'auto') return 'loam is on the internet with https, so any app that has a token can call this hook: Shortcuts on your phone, Home Assistant, and services in the cloud such as Zapier, IFTTT or n8n.';
  if (https === 'internal') return 'loam is on your own network, so apps there can call this hook: Shortcuts on your phone at home or on your tailnet, and Home Assistant once it trusts loam’s certificate, as each of your devices does. Services in the cloud, such as Zapier or IFTTT, can’t reach it.';
  if (public_url ? public_url.startsWith('https://') : protocol === 'https:') return 'loam is reached through something in front of it, such as Tailscale or a web server of yours: apps that reach loam’s address can call this hook. Services in the cloud, such as Zapier or IFTTT, reach it only if that address is public.';
  return 'loam serves plain http, so a token would cross your network unprotected. Call this hook only from your own network, or switch https on first, as the install guide shows. Services in the cloud can’t reach it.';
}
/** loam pulls it on a schedule: a kind without pull (Kindle's, pushed) has no interval, Sync now, test or sources. */
export const pulled = (k: { ways_in?: WayIn[] } | null | undefined) => (k?.ways_in ?? ['pull']).includes('pull');
export type SecretCheck = { ok: boolean; store: 'infisical' | 'environment'; secrets: Record<string, { ref: string; found: boolean; error: string | null }>;
  checks?: { ok: boolean; message: string }[] }; // what a kind that can check its connection found, structure only

export const KIND_LABELS: Record<string, string> = { ics: 'ICS subscription', caldav: 'CalDAV (iCloud, Fastmail, Nextcloud…)', honcho: 'Honcho (agent memory)',
  vault: 'Vault (Markdown notes in a git repository)', granola: 'Granola (meeting notes)', kindle: 'Kindle (highlights, pushed by loam’s browser extension)', snipd: 'Snipd (podcast snips)',
  github: 'GitHub (an account’s repositories)', webhook: 'Hook (another app adds to your Inbox)' };
/** A notes base kept in loam (ADR 0072), with no git host: a vault whose config says `local`. */
export const keptInLoam = (i: { config: Record<string, unknown> } | null | undefined) => i?.config.local === true;
export const KEPT_LABEL = 'Notes kept in loam';
/** An integration's kind as you'd name it. */
export const sourceLabel = (i: Pick<Integration, 'kind' | 'config'>) => (keptInLoam(i) ? KEPT_LABEL : KIND_LABELS[i.kind] ?? i.kind);
export const HEALTH_LABELS: Record<Health, string> = { ok: 'OK', warning: 'Warning', failing: 'Failing', needs_attention: 'Needs attention', disabled: 'Disabled' };

/** The nightly dream on Settings → Sources → Memory (GET /memories/dreams): its latest outcomes, newest first, and
 *  the next one, `dream_at` in loam's `timezone`. null while memory or its dream is off. */
export type Dream = { id: number; at: string; outcome: 'scheduled' | 'nothing_new' | 'refused'; conclusions: number | null; reason: string | null };
export type Dreams = { dream_at: string; timezone: string; ran: boolean; dreams: Dream[];
  next: { at: string; day: 'now' | 'tonight' | 'today' | 'tomorrow' } | { at: null; day: 'waiting' } }; // waiting: Memory fails or needs you

/** One night's outcome in plain words. A scheduled or refused one from an earlier version has no count or reason kept. */
export function dreamSaid(d: Dream): string {
  if (d.outcome === 'refused') return d.reason ? `refused: ${d.reason}` : 'refused by Honcho';
  if (d.outcome === 'nothing_new') return 'nothing new to dream about';
  return d.conclusions === null ? 'asked Honcho to dream' : `asked Honcho to dream: ${d.conclusions} new conclusion${d.conclusions === 1 ? '' : 's'}`;
}

/** The outcomes shown, counted: "Of the last 14 nights: a dream asked for on 2, nothing new on 11, refused on 1." */
export function dreamsSaid(dreams: Dream[]): string {
  if (!dreams.length) return 'None yet.';
  if (dreams.length === 1) return `The first: ${dreamSaid(dreams[0])}.`;
  const n = (o: Dream['outcome']) => dreams.filter((d) => d.outcome === o).length;
  const parts: [number, string][] = [[n('scheduled'), 'a dream asked for'], [n('nothing_new'), 'nothing new'], [n('refused'), 'refused']];
  return `Of the last ${dreams.length} nights: ${parts.filter(([k]) => k).map(([k, what]) => `${what} on ${k}`).join(', ')}.`;
}

/** When the next dream is: "tonight at 03:00"; "now" while the latest night due hasn't run; none while Memory fails. */
export function nextDreamSaid(d: Dreams): string {
  if (d.next.day === 'waiting') return 'once Memory works again';
  return d.next.day === 'now' ? `now (the one at ${d.dream_at} hasn’t run yet)` : `${d.next.day} at ${d.dream_at}`;
}

class Integrations {
  list = $state<Integration[]>([]);
  attention = $state(0);
  kinds = $state<KindInfo[]>([]);

  async load() {
    const reply = await api.get<{ integrations: Integration[]; attention: number }>('/integrations');
    this.list = reply.integrations;
    this.attention = reply.attention;
  }

  async loadKinds() {
    if (!this.kinds.length) this.kinds = (await api.get<{ kinds: KindInfo[] }>('/integrations/kinds')).kinds;
    return this.kinds;
  }

  get(id: number) {
    return api.get<Integration>(`/integrations/${id}`);
  }

  create(body: Record<string, unknown>) {
    return api.post<Integration>('/integrations', body);
  }

  patch(id: number, body: Record<string, unknown>) {
    return api.patch<Integration>(`/integrations/${id}`, body);
  }

  /** `name`: the notes base kept in loam is deleted only with its name, typed. */
  remove(id: number, name?: string) {
    return api.del(`/integrations/${id}`, name === undefined ? undefined : { name });
  }

  test(id: number) {
    return api.post<SecretCheck>(`/integrations/${id}/test`);
  }

  discover(id: number) {
    return api.post<{ sources: Source[] }>(`/integrations/${id}/discover`);
  }

  patchSource(id: number, sourceId: number, body: Record<string, unknown>) {
    return api.patch<Source>(`/integrations/${id}/sources/${sourceId}`, body);
  }

  sync(id: number) {
    return api.post<{ status: string }>(`/integrations/${id}/sync`);
  }

  acknowledge(id: number) {
    return api.post(`/integrations/${id}/acknowledge`);
  }
}

export const integrations = new Integrations();
