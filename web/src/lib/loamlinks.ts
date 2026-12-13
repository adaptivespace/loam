// A link to a page of loam itself opens in loam's own window, not a new one: in the installed app a new tab of loam's
// scope is a second loam window. Links stay as they are (target="_blank", for every other address); a click on one of
// loam's own goes to its page instead, as a wikilink does. A Ctrl-, Cmd-, Shift- or Alt-click, or a middle click, still
// opens it apart, as asked.

type Here = Pick<URL, 'href' | 'origin' | 'pathname' | 'search'>;

/** The page (`#/…`) a web address is of loam here: this origin and this page, only the hash its own. Null for anything
 *  else: another address (loam under another hostname too), one of loam's files or routes (`/ui/api/…`), a relative
 *  address (a note's `#heading`), or loam's address with no page. */
export function loamPage(href: string, here: Here = location): string | null {
  if (!/^https?:\/\//i.test(href.trim())) return null;
  let url: URL;
  try {
    url = new URL(href);
  } catch {
    return null;
  }
  return url.origin === here.origin && url.pathname === here.pathname && url.search === here.search && url.hash.startsWith('#/') ? url.hash : null;
}

/** A click anywhere on the page (App.svelte): on a link of loam's own that would open apart, its page here instead.
 *  Last, on the document: a click a handler took already (the Reader's link menu) is left to it. */
export function stayInLoam(e: MouseEvent) {
  if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  const a = e.target instanceof Element ? e.target.closest('a[target="_blank" i]') : null;
  const to = loamPage(a?.getAttribute('href') ?? '');
  if (!to) return;
  e.preventDefault();
  location.hash = to;
}
