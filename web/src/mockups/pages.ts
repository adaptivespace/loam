// Every section of loam, in its theme: one list for the router, the left bar, the theme tabs and the phone's tab
// bar. The Inbox stands alone, above the four themes: Plan holds the planner's two views, Horizons and
// Calendar; Read the Daily briefing, the Reader and Highlights; Explore the Desk and
// Knowledge; Do Chat and Contacts. Daily briefing to Contacts began as the mockups of an earlier issue. Each page
// loads on first visit, so the planner's bundle doesn't carry them (or their serif font). Horizons and Calendar are the
// planner itself: sections, not pages.

import type { Component } from 'svelte';
import type { IconName } from '../components/Icon.svelte';
import { focusOf } from '../lib/board.svelte';
import { fromHighlights } from '../lib/highlights';

/** A theme of the left bar and the phone's tab bar: its pages are its tabs, across the top. */
export type Theme = { id: 'plan' | 'read' | 'explore' | 'do'; label: string; icon: IconName };
export const THEMES: Theme[] = [
  { id: 'plan', label: 'Plan', icon: 'horizons' }, { id: 'read', label: 'Read', icon: 'reader' },
  { id: 'explore', label: 'Explore', icon: 'explore' }, { id: 'do', label: 'Do', icon: 'send' },
];

/** A place you go to. The id is the hash's: '' is Horizons (#/), 'calendar' Day focus. `theme`: null for the Inbox,
 *  which stands alone, and for a page you're only taken to. */
export type Section = { id: string; label: string; theme: Theme['id'] | null };

/** `hidden`: routed, but in no bar or tab (a page you're taken to). */
export type Page = Section & { load: () => Promise<{ default: Component }>; hidden?: boolean };

/** The planner's two views: Horizons, the columns, and Calendar, its focus mode. */
export const PLANNER: Section[] = [{ id: '', label: 'Horizons', theme: 'plan' }, { id: 'calendar', label: 'Calendar', theme: 'plan' }];

export const PAGES: Page[] = [
  { id: 'inbox', label: 'Inbox', theme: null, load: () => import('../components/Inbox.svelte') },
  { id: 'daily', label: 'Daily briefing', theme: 'read', load: () => import('../components/Briefings.svelte') },
  { id: 'reader', label: 'Reader', theme: 'read', load: () => import('../components/Reader.svelte') },
  { id: 'highlights', label: 'Highlights', theme: 'read', load: () => import('../components/Highlights.svelte') },
  { id: 'desk', label: 'Desk', theme: 'explore', load: () => import('../components/Desk.svelte') },
  { id: 'knowledge', label: 'Notes', theme: 'explore', load: () => import('../components/Knowledge.svelte') },
  { id: 'chat', label: 'Chat', theme: 'do', load: () => import('../components/Chat.svelte') },
  { id: 'contacts', label: 'Contacts', theme: 'do', load: () => import('../components/Contacts.svelte') },
  { id: 'messages', label: 'Message', theme: null, load: () => import('../components/MessageView.svelte'), hidden: true },
];

const visible: Section[] = [...PLANNER, ...PAGES.filter((p) => !p.hidden).map(({ id, label, theme }): Section => ({ id, label, theme }))];

/** A theme's pages, in their tabs' order. */
export const pagesOf = (theme: Theme['id']): Section[] => visible.filter((s) => s.theme === theme);

/** Every section you reach, in the left bar's order: the Inbox, then each theme's pages. */
export const SECTIONS: Section[] = [...visible.filter((s) => !s.theme), ...THEMES.flatMap((t) => pagesOf(t.id))];

/** The page a hash points at (#/reader), or undefined for the planner and Settings. */
export const pageOf = (hash: string): Page | undefined => PAGES.find((p) => hash === `#/${p.id}` || hash.startsWith(`#/${p.id}/`));

/** The section a hash is in, for the left bar, the theme tabs and the phone's tabs: its page's, but a document opened
 *  from Highlights' Documents list, or from a favorite, is in Highlights, though the Reader shows it.
 *  Settings and a hidden page are in none; anything else is the planner's, as App shows it: Calendar in focus mode,
 *  else Horizons. */
export function sectionOf(hash: string): string | undefined {
  if (fromHighlights(hash)) return 'highlights';
  if (hash === '#/settings' || hash.startsWith('#/settings/')) return undefined;
  const page = pageOf(hash);
  if (page) return page.hidden ? undefined : page.id;
  return focusOf(hash) ? 'calendar' : '';
}

/** The theme a section is in, or undefined: the Inbox, Settings, a hidden page. */
export function themeOf(id: string | undefined): Theme | undefined {
  const theme = SECTIONS.find((s) => s.id === id)?.theme;
  return THEMES.find((t) => t.id === theme);
}
