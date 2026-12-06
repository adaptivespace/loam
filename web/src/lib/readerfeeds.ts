// Ways into the Reader besides its inbox: Save a web page (ADR 0028) and feeds (ADR 0029). Pure, so vitest
// runs it.

import { HttpError } from './api';
import type { Doc } from './reading';

/** A feed you follow (loam.reader_feeds.feed_json): `health` new until its first fetch, then ok, failing or
 *  needs_attention (an address loam doesn't fetch: switch it off and on to try again). */
export type Feed = {
  id: number; url: string; name: string; enabled: boolean; health: 'new' | 'ok' | 'failing' | 'needs_attention'; error: string | null;
  fetched_at: string | null; ok_at: string | null; next_at: string | null; documents: number; site: string | null;
};
export type Feeds = { feeds: Feed[] };
/** Adding by a site's address that links to several feeds: the ones to choose from. */
export type Choice = { url: string; title: string };
export type OpmlResult = { added: string[]; known: string[]; refused: string[] };

/** Where a Save from elsewhere lands: the Reader fills in its Save field with the address, for you to save. */
export const SAVE_ROUTE = '#/reader/save';

/** Android's Share: the manifest's share_target opens this path with `title`, `text` and `url` as its query (a
 *  share target's query can't go after a `#`). The page opens the save route with that query instead, as a link would. */
export const SHARE_TARGET = '/reader/save';

/** The address bar a share target's page is moved to, before the start page would replace it; null for any other page. */
export function sharedHref(at: Pick<Location, 'pathname' | 'search'>): string | null {
  return at.pathname === SHARE_TARGET ? `/${SAVE_ROUTE}${at.search}` : null;
}

/** The bookmarklet for this loam: opens its save page for the current tab, in a new tab. */
export function bookmarklet(origin: string): string {
  return `javascript:void(window.open(${JSON.stringify(`${origin}/${SAVE_ROUTE}?url=`)}+encodeURIComponent(location.href)))`;
}

/** The address a save route was handed: `url`, else the first http(s) address in `text` (Android's Share puts it
 *  there), else null. */
export function sharedUrl(hash: string): string | null {
  const query = hash.split('?', 2)[1];
  if (!hash.startsWith(SAVE_ROUTE) || query === undefined) return null;
  const params = new URLSearchParams(query);
  const found = [params.get('url'), ...(params.get('text') ?? '').split(/\s+/)].find((v) => !!v && /^https?:\/\/\S+$/i.test(v.trim()));
  return found ? found.trim() : null;
}

/** What a feed's line in Settings says about how it's doing. */
export function feedStatus(f: Feed): string {
  if (!f.enabled) return 'Off';
  if (f.health === 'needs_attention') return `Needs you: ${f.error ?? 'loam stopped fetching it'}. Switch it off and on to try again.`;
  if (f.health === 'failing') return `Failing: ${f.error ?? 'see the log'}; loam tries again later.`;
  if (f.health === 'new') return 'Not fetched yet';
  return `${f.documents} document${f.documents === 1 ? '' : 's'}`;
}

/** POST /reading/save's answer: `saved` false when it was in the library already. */
export type Saved = { document: Doc; saved: boolean; readable: boolean };

/** The answer to a save, as a toast says it; with the page's `title` when you stay where you are (a link in an
 *  article), cut at 60 characters. */
export function savedNote(saved: boolean, readable: boolean, title?: string): string {
  const named = title ? `: ${title.length > 60 ? `${title.slice(0, 60).trimEnd()}…` : title}` : '';
  if (!saved) return `Already in your library${named}`;
  if (!readable) return 'Saved, but loam couldn’t read its text: open it at its site';
  return `Saved to your library${named}`;
}

/** Why a save was refused, as its error toast says it: the server's reason (not a public address, couldn't fetch it),
 *  else the network's failure. */
export const savedError = (err: unknown) => (err instanceof HttpError ? err.message : 'Couldn’t save that page');
