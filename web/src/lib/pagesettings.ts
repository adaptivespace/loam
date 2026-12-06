// A page's own settings: the Daily briefing's, the Reader's and the Desk's left Settings for their pages. Each is
// at #/<page>/settings, a view in place of the page, reached by the ⋯ at the right of the page's theme bar (ThemeBar);
// the page's tab stays current there, and its way back is to the page.

export type PageWithSettings = 'daily' | 'reader' | 'desk';

/** The pages that have settings, by their section's id, with the page's name. */
export const PAGE_SETTINGS: Record<PageWithSettings, string> = { daily: 'Daily briefing', reader: 'Reader', desk: 'Desk' };

/** A page's settings' address. */
export const pageSettingsHref = (page: PageWithSettings) => `#/${page}/settings`;

/** The page whose settings a hash shows, or null. */
export function pageSettingsOf(hash: string): PageWithSettings | null {
  const m = hash.match(/^#\/(daily|reader|desk)\/settings$/);
  return m ? (m[1] as PageWithSettings) : null;
}

/** Whether a section has settings of its own, for the ⋯ on its theme bar. */
export const hasSettings = (section: string | undefined): section is PageWithSettings => !!section && Object.hasOwn(PAGE_SETTINGS, section);
