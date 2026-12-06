// The setup link (ADR 0050), and a password reset link the same way: install.sh prints <loam's address>/setup#<token>. The token is the fragment, which a
// browser never sends to a server, so no server's or proxy's log sees it. The page takes it out of the address bar
// before anything else runs, so it stays out of the history and a bookmark, and off a screen someone may see.

const TOKEN = /^[A-Za-z0-9_-]{20,256}$/; // loam.auth's token_urlsafe(32): 43 characters

/** The token of a link to `path` this page was opened with ('' for one without a token that could be one), the address
 *  bar left at plain `/`; null, and the address left alone, when the page wasn't opened at `path`. */
function takeToken(path: string, at: Pick<Location, 'pathname' | 'hash'>, hist: Pick<History, 'replaceState'>): string | null {
  if (at.pathname !== path) return null;
  const token = at.hash.slice(1);
  hist.replaceState(null, '', '/');
  return TOKEN.test(token) ? token : '';
}

/** The token of the setup link this page was opened with, or ''. Either way the address bar is left at plain `/`. */
export function takeSetupToken(
  at: Pick<Location, 'pathname' | 'hash'> = location,
  hist: Pick<History, 'replaceState'> = history,
): string {
  return takeToken('/setup', at, hist) ?? '';
}

/** A password reset link's token: <loam's address>/reset#<token>, emailed from the login page's "Forgot your
 *  password?", taken out of the address bar as the setup link's is. null: the page wasn't opened with one; '': opened at
 *  /reset without a token that could be one (cut short in a mail app), which the page says doesn't work. */
export function takeResetToken(
  at: Pick<Location, 'pathname' | 'hash'> = location,
  hist: Pick<History, 'replaceState'> = history,
): string | null {
  return takeToken('/reset', at, hist);
}

/** What someone pasted: the whole link, or the token alone (as the container's log has it). '' if it's neither. */
export function tokenOf(pasted: string): string {
  const text = pasted.trim();
  const token = text.slice(text.lastIndexOf('#') + 1);
  return TOKEN.test(token) ? token : '';
}
