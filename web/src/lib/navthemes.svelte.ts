// The four navigation themes' memory (Plan, Read, Explore, Do; not lib/theme, light or dark): a theme opens on the page you used last there, from the left bar or the phone's tab
// bar. Kept in this browser, as light or dark and the start page are: each device has its own. With nothing saved, or
// storage blocked or cleared, a theme opens on its first page; a saved page that's gone, or isn't the theme's, counts as
// nothing saved.

import { board, showFocus } from './board.svelte';
import { pagesOf, themeOf, THEMES, type Section, type Theme } from '../mockups/pages';

/** The phone's breakpoint (TabBar's and ThemeBar's media query): below it there's no left bar. */
export const PHONE = '(max-width: 760px)';
const KEY = 'loam.theme-pages';

type Last = Partial<Record<Theme['id'], string>>;

/** The pages saved ids give, each its theme's: anything else is dropped. */
export function resolveLast(saved: unknown): Last {
  const out: Last = {};
  if (!saved || typeof saved !== 'object') return out;
  for (const t of THEMES) {
    const id = (saved as Record<string, unknown>)[t.id];
    if (pagesOf(t.id).some((s) => s.id === id)) out[t.id] = id as string;
  }
  return out;
}

function load(): unknown {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? 'null');
  } catch {
    return null; // blocked storage, or not JSON: nothing saved
  }
}

class NavThemes {
  last = $state.raw<Last>(resolveLast(load()));

  /** The page a theme opens on: the one used last there, else its first. */
  page(theme: Theme['id']): Section {
    const pages = pagesOf(theme);
    return pages.find((s) => s.id === this.last[theme]) ?? pages[0];
  }

  /** You're on a section: its theme opens there next time. The Inbox, Settings and a hidden page are in none. */
  visit(id: string | undefined) {
    const theme = themeOf(id);
    if (!theme || this.last[theme.id] === id) return;
    this.last = { ...this.last, [theme.id]: id };
    try {
      localStorage.setItem(KEY, JSON.stringify(this.last));
    } catch {
      // a private window or blocked storage: used now, not remembered
    }
  }
}

export const navThemes = new NavThemes();

/** A plain click on a link to a section: Calendar always opens on today's Day focus (its flip to Week isn't
 *  remembered), Horizons leaves focus mode at once, so a key pressed next already sees it; a page goes by its link. A
 *  click with a modifier key is the browser's, a new tab or window. */
export function openSection(e: MouseEvent, id: string) {
  if (id !== '' && id !== 'calendar') return;
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  if (id === 'calendar') board.toNow();
  showFocus(id === 'calendar' ? 'day' : null);
}
