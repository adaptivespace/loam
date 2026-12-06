// Shared calendars: your goals as calendars other people subscribe to. Each shares only the tags
// and horizons you pick, at the detail you pick; the list and each one's page (Settings → Shared calendars) use these.

import { api } from './api';
import { tagStore } from './tagstore.svelte';

export type Horizon = 'day' | 'week' | 'month' | 'quarter' | 'year';
export type Detail = 'titles' | 'full' | 'busy';
export type Feed = {
  id: number; name: string; prefix: string; path: string | null; tags: string[]; all_goals: boolean; horizons: Horizon[];
  detail: Detail; include_done: boolean; include_linked: boolean; created_at: string; last_fetched_at: string | null;
}; // path is null when the server's key changed since: rotate for a new link
export type FeedDraft = Omit<Feed, 'id' | 'prefix' | 'path' | 'created_at' | 'last_fetched_at'>;

export const HORIZONS: [Horizon, string][] = [['day', 'Day'], ['week', 'Week'], ['month', 'Month'], ['quarter', 'Quarter'], ['year', 'Year']];
export const DETAILS: [Detail, string, string][] = [
  ['titles', 'Titles', 'Goal titles and times.'],
  ['full', 'Full', 'Titles, tags and notes.'],
  ['busy', 'Busy only', 'Timed goals as “Busy”: no titles, notes or tags.'],
];

export const blankFeed = (): FeedDraft => ({ name: '', tags: [], all_goals: false, horizons: ['day'], detail: 'titles', include_done: true, include_linked: true });
export const draftOf = (f: Feed): FeedDraft => ({ name: f.name, tags: [...f.tags], all_goals: f.all_goals, horizons: [...f.horizons], detail: f.detail,
  include_done: f.include_done, include_linked: f.include_linked });

/** What a shared calendar holds, in a line: "#work · Day · titles". */
export function holds(f: Pick<Feed, 'all_goals' | 'tags' | 'horizons' | 'detail'>): string {
  const what = f.all_goals ? 'All goals' : f.tags.map((t) => `#${tagStore.display(t)}`).join(', ');
  const when = f.horizons.map((h) => HORIZONS.find(([x]) => x === h)![1]).join(', ');
  return `${what} · ${when} · ${DETAILS.find(([d]) => d === f.detail)![1].toLowerCase()}`;
}

export const loadFeeds = async () => (await api.get<{ feeds: Feed[] }>('/feeds')).feeds;
export const feedUrl = (f: Feed) => (f.path ? `${location.origin}${f.path}` : '');
