// The courier's background: when it syncs, and with whose Amazon session. The courier itself is courier.js.
//
// When: every 3 hours while the browser runs (an alarm), when a notebook tab loads (notebook.js says so), and on Sync
// now; never before you press Start syncing in Options, so the check (Options → Check, docs/OPERATIONS.md J11) comes first.
//
// Whose session: a background fetch first. If Amazon answers it as signed out at the very first page, the same sync
// runs again through an open notebook tab (notebook.js fetches there, as the page itself would), so it works whether or
// not a background fetch carries your Amazon session in this browser (the spike's question). With neither, the popup
// says you're signed out; but in a browser whose last sync went through the tab, a background fetch without a session is
// how it is, not news: it says it syncs when you open the notebook (`needs_tab`), with no "!".
//
// One job at a time, a sync or a check: a sync triggered while a sync runs joins it; anything else waits its turn. Stop
// syncing ends a sync under way before its next page.
//
// Everything is in chrome.storage.local (never .sync): loam's push address, the push token, the Amazon host, whether
// it syncs, the last sync's outcome.

import { describe, gather, HOSTS, isProblem, PATHS, PAUSE_MS, pusher, reader, walk } from "./courier.js";

export const ALARM = "sync";
export const EVERY_MINUTES = 180;
export const TAB_GAP_MS = 60_000; // a notebook tab reloaded within a minute of a sync that went through doesn't start another

let running = null; // {kind: "sync" | "check", promise}: the job under way

// Content scripts never read the token: storage.local is the extension's pages' and worker's only. Firefox has no
// setAccessLevel; notebook.js never touches storage there either. A browser that refuses it, at once or later, still
// loads the worker.
try {
  chrome.storage.local.setAccessLevel?.({ accessLevel: "TRUSTED_CONTEXTS" })?.catch(() => {});
} catch {
  // the listeners below must still be added
}

// staff-engineer: an MV3 service worker is stopped after 30 s without an extension API call; a pause or loam's busy
// wait calls one first, and each page stores progress. A push loam holds longer than ~30 s still may be cut off; the
// next sync carries on from the library.
const sleep = async (ms) => {
  await chrome.runtime.getPlatformInfo();
  await new Promise((resolve) => setTimeout(resolve, ms));
};

const ready = (s) => Boolean(s.push && s.token && HOSTS.includes(s.host));

function tabFetch(tabId) {
  // A fetch made by notebook.js in that tab: the tab's own session, its own origin.
  return async (url, init) => {
    const r = await chrome.tabs.sendMessage(tabId, { type: "loam-fetch", url, redirect: init.redirect });
    if (!r || r.failed) throw new TypeError("the notebook's tab couldn't fetch it");
    return { type: r.type, status: r.status, ok: r.ok, url: r.url, text: async () => r.html };
  };
}

async function notebookTab(host) {
  // An open notebook tab whose notebook.js answers (one opened before the extension was loaded has none).
  const tabs = await chrome.tabs.query({ url: PATHS.map((p) => `https://${host}${p}*`) }).catch(() => []);
  for (const tab of tabs) {
    if (await chrome.tabs.sendMessage(tab.id, { type: "loam-ping" }).then((r) => r?.here, () => false)) return tab.id;
  }
  return null;
}

/** Runs `job(read)` with a background fetch, then, when it was signed out at its very first page (a redirect to the
 * sign-in, or a page loam read as Amazon's sign-in), through a notebook tab. */
async function withSession(s, tabId, job) {
  let reads = 0;
  const read = reader((url, init) => fetch(url, init), s.host);
  const result = await job((url) => {
    reads += 1;
    return read(url);
  });
  if (result.state !== "signed_out" || reads !== 1) return { ...result, via: "background" };
  const tab = tabId ?? (await notebookTab(s.host));
  if (tab == null) return { ...result, via: "background", noTab: true };
  return { ...(await job(reader(tabFetch(tab), s.host))), via: "tab" };
}

async function syncOnce(trigger, tabId) {
  const s = await chrome.storage.local.get(null);
  if (!ready(s) || !s.syncing) return { state: "off" };
  if (trigger === "tab" && Date.now() - (s.lastOk ?? 0) < TAB_GAP_MS) return { state: "recent" };
  const push = pusher((url, init) => fetch(url, init), s.push, s.token, sleep);
  const progress = (pages) => chrome.storage.local.set({ progress: { at: Date.now(), pages } });
  const on = async () => (await chrome.storage.local.get("syncing")).syncing === true;
  const { noTab, ...result } = await withSession(s, tabId, (read) => walk({ host: s.host, read, push, pause: () => sleep(PAUSE_MS),
    progress, on }));
  const at = Date.now();
  const last = { ...result, ...(noTab && s.lastOkVia === "tab" ? { state: "needs_tab" } : {}), at, trigger };
  const synced = last.state === "ok" || last.state === "capped";
  await chrome.storage.local.set({ last, ...(synced ? { lastOk: at, lastOkVia: last.via } : {}), progress: null });
  await chrome.action?.setBadgeText({ text: isProblem(last) ? "!" : "" });
  return last;
}

function exclusive(kind, job) {
  if (running?.kind === kind && kind === "sync") return running.promise; // a second trigger joins the sync under way
  const before = running?.promise.catch(() => {});
  const entry = {
    kind, promise: (async () => {
      await before;
      return job();
    })(),
  };
  running = entry;
  const done = () => {
    if (running === entry) running = null;
  };
  entry.promise.then(done, done);
  return entry.promise;
}

/** One sync at a time: `trigger` alarm, tab (a notebook tab loaded: `tabId`) or now. */
export function sync(trigger, tabId) {
  return exclusive("sync", () => syncOnce(trigger, tabId));
}

/** Options → Check, after any sync under way: the library and each book's first page, read as a sync reads them, only
 * the library pushed. */
export function check() {
  return exclusive("check", checkOnce);
}

async function checkOnce() {
  const s = await chrome.storage.local.get(null);
  if (!ready(s)) return { state: "off" };
  const push = pusher((url, init) => fetch(url, init), s.push, s.token, sleep);
  const { noTab, ...result } = await withSession(s, null, (read) => gather({ host: s.host, read, push, pause: () => sleep(PAUSE_MS) }));
  return result.state === "ok" ? result : { ...result, message: describe(result, { host: s.host, origin: new URL(s.push).origin }) };
}

export function onMessage(message, sender, reply) {
  if (sender.id !== chrome.runtime.id) return false;
  if (message?.type === "notebook-loaded" && sender.tab?.id != null) {
    chrome.storage.local.get("host").then(({ host }) => {
      if (sender.url && new URL(sender.url).hostname === host) sync("tab", sender.tab.id);
    });
    return false;
  }
  if (!sender.url?.startsWith(chrome.runtime.getURL(""))) return false; // the rest is for the extension's own pages only
  if (message?.type === "sync") sync("now").then(reply, (e) => reply({ state: "loam_error", message: String(e) }));
  else if (message?.type === "check") check().then(reply, (e) => reply({ state: "loam_error", message: String(e) }));
  else return false;
  return true; // answered later
}

export async function schedule() {
  // Created once: replacing it at each start would put it off for good in a browser restarted more often than that.
  if (!(await chrome.alarms.get(ALARM))) await chrome.alarms.create(ALARM, { periodInMinutes: EVERY_MINUTES, delayInMinutes: EVERY_MINUTES });
}

chrome.alarms.onAlarm.addListener((alarm) => alarm.name === ALARM && sync("alarm"));
chrome.runtime.onMessage.addListener(onMessage);
chrome.runtime.onInstalled.addListener(({ reason }) => {
  if (reason === "install") chrome.runtime.openOptionsPage(); // the next step is Options → Connect
  return schedule();
});
chrome.runtime.onStartup.addListener(schedule);
