// The theme setting (System · Light · Dark). /theme.js, loaded from <head>, owns the storage and applies the
// choice before the first paint; this is the typed, reactive handle Settings uses.

export type ThemePref = 'system' | 'light' | 'dark';

declare global {
  interface Window { loamTheme?: { pref(): ThemePref; set(p: ThemePref): void } }
}

const applied = (): 'light' | 'dark' => (typeof document !== 'undefined' && document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');

// `applied` is the theme in force, as /theme.js last set it on <html> (System: the OS's, as it changes), for what can't
// read loam's CSS: a briefing's frame asks its route for it.
export const theme = $state({ pref: (typeof window !== 'undefined' && window.loamTheme?.pref()) || ('system' as ThemePref), applied: applied() });
if (typeof document !== 'undefined') {
  new MutationObserver(() => (theme.applied = applied())).observe(document.documentElement, { attributeFilter: ['data-theme'] });
}

export function setTheme(pref: ThemePref) {
  theme.pref = pref;
  window.loamTheme?.set(pref);
}
