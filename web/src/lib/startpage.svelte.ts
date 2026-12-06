// The start page: the section loam opens on, without an address, and the one the left bar's logo goes to. Chosen
// in Settings → Appearance and kept in this browser, as the theme is: each device has its own. With nothing saved, or
// storage blocked or cleared, it's what it was before there was a choice: a phone opens on today's Day focus (the
// Calendar), anything else on Horizons. A saved id that's gone counts as nothing saved.

import { SECTIONS, type Section } from '../mockups/pages';

const KEY = 'loam.start-page';

/** A section's address: '' is Horizons (#/), as its id is. */
export const hashOf = (id: string): string => (id ? `#/${id}` : '#/');

/** The section a saved id names, or null for none: not a string, or a section that's gone. */
export function resolveStart(saved: unknown): Section | null {
  return typeof saved === 'string' ? SECTIONS.find((s) => s.id === saved) ?? null : null;
}

/** With no choice: the Calendar on a phone, else Horizons. */
export const fallback = (phone: boolean): Section => resolveStart(phone ? 'calendar' : '')!;

function load(): unknown {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? 'null');
  } catch {
    return null; // blocked storage, or not JSON: no choice
  }
}

class StartPage {
  chosen = $state.raw<Section | null>(resolveStart(load()));

  /** Where loam opens and the logo goes: the chosen section, else the fallback. */
  section(phone: boolean): Section {
    return this.chosen ?? fallback(phone);
  }

  /** No choice again: the fallback. */
  reset() {
    this.chosen = null;
    try {
      localStorage.removeItem(KEY);
    } catch {
      // blocked storage: there was nothing to forget
    }
  }

  /** Choose one; an id that isn't a section is refused. */
  choose(id: string) {
    const s = resolveStart(id);
    if (!s) return;
    this.chosen = s;
    try {
      localStorage.setItem(KEY, JSON.stringify(id));
    } catch {
      // a private window or blocked storage: used now, not remembered
    }
  }
}

export const startPage = new StartPage();
