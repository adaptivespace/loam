import { setLoamZone } from './format';
import { api, deadline, HttpError, onRevoked, onStaleCsrf, setCsrf, type RequestOptions } from './api';
import { board } from './board.svelte';
import { drafts } from './drafts';
import { offline, shown } from './offline';

/** source: where the code running is, at its version (revision) when the build said it (Settings → About). */
export type Me = { principal: string; username: string; csrf_token: string; timezone?: string; source: string; revision: string | null };

export const session = $state({ username: '', expired: false, source: '', revision: null as string | null });

/** A section of INSTALL, of the version running (Settings → Setup, Settings → Backups): session.source is
 *  <repository>/tree/<revision>, or the repository. */
export function installGuide(section: string): string {
  // staff-engineer: GitHub's /blob/ form, as config.Settings.source's /tree/ is; HEAD when the build named no revision.
  const repository = session.revision ? session.source.slice(0, -`/tree/${session.revision}`.length) : session.source;
  return `${repository}/blob/${session.revision ?? 'HEAD'}/docs/INSTALL.md#${section}`;
}

/** Adopt a fresh session: CSRF token for writes, and the server's timezone for "today". */
export function adopt(me: Me) {
  setCsrf(me.csrf_token);
  session.username = me.username;
  session.source = me.source;
  session.revision = me.revision;
  if (me.timezone && me.timezone !== board.tz) {
    board.tz = me.timezone;
    setLoamZone(me.timezone);
    board.toNow();
  }
}

/** Logouts on this page, and wipes heard from another tab: a session read that was on its way across one is the
 *  logged-out session's, never adopted. */
let logouts = 0;

/** `opts`: the outbox's time limit, so a read that hangs doesn't hold back what waits. */
export async function loadMe(opts?: RequestOptions) {
  const before = logouts;
  const me = await api.get<Me>('/me', opts);
  // A logout made offline reaches the server only later (endSession), which answers for the session meanwhile.
  if (logouts !== before) throw new HttpError(401, 'logged_out', 'Logged out');
  adopt(me);
  // Kept for the offline view, never its CSRF token: a write needs one this page load read from the server.
  const { csrf_token: _, ...kept } = me;
  offline.resume(); // a session read from the server: after a logout's wipe, keeping starts again
  drafts.resume();
  void offline.put('me', kept);
}
onStaleCsrf(loadMe); // a write refused for its CSRF token reads it afresh here, then is sent once more (api.ts)

// The wipe (ADR 0058). A logout, or a session the server says was revoked, deletes everything this browser keeps
// of yours: the offline view and the outbox (offline.ts), and the note drafts (drafts.ts). Every tab obeys: the one
// that wipes tells the others, which delete it again, count it as a logout, and go to the login (onWiped). The
// service worker's Background Sync does the same on a revoked session, and tells the tabs too (public/sw.js).

const tabs = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('loam-wipe');
let ended = () => {};
/** App registers what a wipe does to the page: the login, nothing waiting, no session-expired modal. */
export const onWiped = (fn: () => void) => (ended = fn);

/** `tell`: false in a tab that heard of it from another. That tab deletes again all the same: a request of its own on
 *  its way across the first may have made the database again. Resolves once the deletes are done. */
function wipe(tell = true) {
  logouts++;
  if (tell) tabs?.postMessage('wiped');
  const gone = Promise.all([offline.wipe(), drafts.wipe()]); // each keeps nothing more from its first line on
  // The login at once, not after the deletes: a page that never lets go (an older build's, during a deploy) would hold
  // them, and this tab on the board.
  ended();
  return gone;
}
tabs?.addEventListener('message', () => void wipe(false));
onRevoked(async () => {
  // A late answer (sent with the old cookie before a login, or a frozen tab waking) mustn't wipe a session read since:
  // only a browser whose session is gone now is wiped. Within 10 s, as it holds up the request waiting on
  // it (an outbox send holds the Web Lock): no answer by then counts as gone, the safe side.
  const limit = deadline(10_000); // not AbortSignal.timeout: Safari before 16 has none, and would never wipe
  const me = await fetch('/ui/api/me', { credentials: 'same-origin', signal: limit.signal }).catch(() => null);
  limit.clear();
  void me?.body?.cancel().catch(() => {}); // only its status is wanted: an unread body holds the request open
  if (me?.ok) return;
  await wipe();
});

/** A logout the server hasn't heard yet: one made offline, whose session is still valid there. */
const ENDING = 'loam.logout';

/** Log out: everything kept here goes at once, then the server ends the session. Offline, or with loam not answering,
 *  the latter waits for the next launch with a connection (App's boot sends it before it reads the session). */
export async function logOut() {
  localStorage.setItem(ENDING, '1');
  await wipe();
  await endSession();
}

/** End on the server the session a logout left (ENDING): its CSRF token, then the logout. True once nothing is left to
 *  end, also when the session had ended already (401); false while the server can't be told. */
export async function endSession(): Promise<boolean> {
  if (!localStorage.getItem(ENDING)) return true;
  try {
    const me = await api.get<Me>('/me', { timeout: 10_000 });
    // A login meanwhile replaced the cookie and cleared ENDING: this answer may be its session's, which stays.
    if (!localStorage.getItem(ENDING)) return true;
    setCsrf(me.csrf_token); // never adopted: it's the session that ends
    await api.post('/auth/logout', {}, { timeout: 10_000 });
  } catch (err) {
    if (!(err instanceof HttpError && err.status === 401)) return false;
  }
  localStorage.removeItem(ENDING);
  return true;
}

/** Offline, the session as it was last read, so the board can open on what's kept: its name and timezone. Without a
 *  CSRF token, writes are refused until a read of the session succeeds again (App's boot). Null with nothing kept;
 *  'old' when it may not be shown, the window last read 7 days ago or more (offline.shown): the login instead. */
export async function adoptKept(): Promise<'kept' | 'old' | null> {
  const [me, synced] = await Promise.all([offline.get<Omit<Me, 'csrf_token'>>('me'), offline.get<number>('synced')]);
  if (!me) return null;
  if (!shown(synced, Date.now())) return 'old';
  adopt({ ...me, csrf_token: '' });
  return 'kept';
}

/** Shown when the server accepted a login but the next request arrives without the session cookie. */
export const COOKIE_REFUSED =
  'Logged in, but this browser didn’t keep the session cookie. On http://localhost Safari refuses secure cookies; use Chrome or Firefox locally (https in production is fine).';

/** After a login or setup that the server accepted: load the session, explaining a refused cookie. Its cookie took the
 *  place of the one a logout made offline left, so that session is no longer this browser's to end (ENDING). */
export async function adoptNewSession() {
  localStorage.removeItem(ENDING);
  try {
    await loadMe();
  } catch (err) {
    if (err instanceof HttpError && err.status === 401) throw new HttpError(401, 'cookie_refused', COOKIE_REFUSED);
    throw err;
  }
}
