// loam's Kindle courier (ADR 0034's amendment): it reads Amazon's notebook with your browser's own Amazon
// session and pushes each page to loam as it is. It never parses a page: loam reads it
// (loam/integrations/kindle_notebook.py) and answers the pages to read next, which the courier fetches only on its own
// Amazon host, at most MAX_PAGES a sync. No chrome.* in this file: background.js wires it to the browser, and
// test/courier.test.js runs it with fakes.

// Amazon's notebook, one host per Kindle store: kindle_notebook.HOSTS, the hosts loam reads and answers.
export const HOSTS = ["read.amazon.com", "read.amazon.co.uk", "read.amazon.de", "read.amazon.fr", "read.amazon.es", "read.amazon.it",
  "read.amazon.ca", "read.amazon.com.au", "read.amazon.in", "read.amazon.co.jp", "read.amazon.com.br", "read.amazon.com.mx",
  "read.amazon.nl"];
export const PATHS = ["/notebook", "/kp/notebook"]; // kindle_notebook.PATHS
// staff-engineer: every sync starts again at the library and goes breadth first (the library, every book's first page,
// then the later pages), so once a library takes more than MAX_PAGES pages, the same books' later pages, then the same
// books, are left out on every sync, for good: `capped` is a problem the popup shows, and `loam kindle-check` warns
// before the first sync. Not resumed where it stopped: loam answers a later page only after the one before it in the
// same walk, and a listing's marks rely on that. The upgrade path is a bigger cap, or a walk loam resumes.
export const MAX_PAGES = 200;
export const CHECK_BYTES = 32 * 1024 * 1024; // Options → Check's pages in all, sent in one message and saved in one file
export const PAUSE_MS = 500; // between two of Amazon's pages: a person paging through the notebook, not a crawler
export const BUSY_TRIES = 3; // a push loam answers 409 busy (a sync of the library holds it) is tried again
export const BUSY_WAIT_MS = 15_000; // loam waits 20 s for the lock itself before it answers busy
const TOKEN = /^(loam|titan)push_[A-Za-z0-9]{32}$/; // titan: loam's name before the rename, which a token issued then still has
const PUSH_PATH = /^\/api\/v1\/integrations\/[0-9]+\/push$/;

export const notebookUrl = (host) => `https://${host}/notebook`;

/** A page the courier may fetch: https, on its own Amazon host (one of HOSTS), at the notebook. Never another host,
 * another store's host, a port or a login in the address, whoever names it. */
export function allowed(url, host) {
  let at;
  try {
    at = new URL(url);
  } catch {
    return false;
  }
  return HOSTS.includes(host) && at.protocol === "https:" && at.hostname === host && at.port === "" && !at.username && !at.password
    && PATHS.includes(at.pathname.replace(/\/$/, ""));
}

/** The line scripts/kindle-extension.sh prints: loam's push address, a space, the push token. */
export function connection(text) {
  const words = String(text ?? "").trim().split(/\s+/);
  const wrong = (why) => new Error(`${why}: paste the one line scripts/kindle-extension.sh printed, the address and the token`);
  if (words.length !== 2) throw wrong("That isn't one address and one token");
  let at;
  try {
    at = new URL(words[0]);
  } catch {
    throw wrong("The address isn't one");
  }
  if (at.protocol !== "https:" || at.username || at.password || at.search || at.hash || !PUSH_PATH.test(at.pathname)) {
    throw wrong("The address isn't loam's push address over https");
  }
  if (!TOKEN.test(words[1])) throw wrong("The token isn't a push token");
  return { push: at.href, origin: at.origin, token: words[1] };
}

/** Reads one page of the notebook with `fetchFn` (the background's fetch, or the notebook tab's: background.js):
 * `{url, html}`, `{signedOut: true}` (a redirect to Amazon's sign-in), or `{error}`. */
export function reader(fetchFn, host) {
  const init = (redirect) => ({ credentials: "include", redirect, cache: "no-store" });
  return async (url) => {
    let res;
    try {
      res = await fetchFn(url, init("follow"));
    } catch {
      // A redirect off the notebook's host (Amazon's sign-in, at www.amazon.*) fails a fetch that follows it: the
      // extension may read the notebook only. Asked again without following, it shows as an opaque redirect.
      let probe = null;
      try {
        probe = await fetchFn(url, init("manual"));
      } catch {
        // the network, or the tab went away
      }
      return probe?.type === "opaqueredirect" ? { signedOut: true } : { error: "couldn't reach Amazon" };
    }
    let at;
    try {
      at = new URL(res.url || url);
    } catch {
      return { error: "Amazon answered from an address that isn't one" };
    }
    if (at.pathname.startsWith("/ap/")) return { signedOut: true };
    if (!res.ok) return { error: `Amazon answered ${res.status}` };
    if (!allowed(at.href, host)) return { error: "Amazon answered with a page that isn't its notebook" };
    return { url: at.href, html: await res.text() };
  };
}

/** Pushes one page to loam with the push token, and nothing else of the browser's (no cookie): `{state: "ok", fetch}`
 * or another state, with loam's message. 409 busy is tried again, BUSY_TRIES in all. */
export function pusher(fetchFn, push, token, sleep) {
  return async (page) => {
    for (let tries = 1; ; tries++) {
      let res;
      try {
        res = await fetchFn(push, {
          method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
          body: JSON.stringify({ url: page.url, html: page.html }), credentials: "omit", cache: "no-store", redirect: "error",
        });
      } catch {
        return { state: "loam_unreachable" };
      }
      const body = await res.json().catch(() => ({}));
      const code = body?.error?.code, message = body?.error?.message || `loam answered ${res.status}`;
      if (res.status === 200) {
        return Array.isArray(body.fetch) && body.fetch.every((u) => typeof u === "string")
          ? { state: "ok", fetch: body.fetch } : { state: "loam_error", message: "loam's answer isn't one the extension knows" };
      }
      if (res.status === 409 && code === "busy" && tries < BUSY_TRIES) {
        await sleep(BUSY_WAIT_MS);
        continue;
      }
      if (res.status === 401 || res.status === 403) return { state: "token_refused", message };
      if (res.status === 409 && code === "busy") return { state: "busy", message };
      if (res.status === 413) return { state: "too_large", message };
      if (res.status === 422) return { state: code === "signed_out" ? "signed_out" : "unreadable", message };
      return { state: "loam_error", message };
    }
  };
}

/** One sync: the library, then each page loam answers, each read and pushed as it is, in loam's order. Stops at the
 * first page it can't read or push (but one too large for loam: that one stays out), and at `max` pages. An address
 * off its host is never fetched (`refused`); one answered twice is fetched once. */
export async function walk({ host, read, push, max = MAX_PAGES, pause = async () => {}, progress = async () => {},
  on = async () => true }) {
  const queue = [notebookUrl(host)], seen = new Set(queue);
  const done = { pages: 0, refused: 0, tooLarge: 0 };
  while (queue.length) {
    if (done.pages >= max) return { state: "capped", ...done };
    if (done.pages) await pause();
    if (!(await on())) return { state: "stopped", ...done }; // Stop syncing, pressed meanwhile
    const page = await read(queue.shift());
    done.pages += 1;
    if (page.signedOut) return { state: "signed_out", ...done };
    if (page.error) return { state: "amazon_error", message: page.error, ...done };
    const answer = await push(page);
    if (answer.state === "too_large") {
      done.tooLarge += 1;
      continue;
    }
    if (answer.state !== "ok") return { ...answer, ...done };
    for (const next of answer.fetch) {
      if (!allowed(next, host)) done.refused += 1;
      else if (!seen.has(next)) {
        seen.add(next);
        queue.push(next);
      }
    }
    await progress(done.pages);
  }
  return { state: "ok", ...done };
}

/** Options → Check, once before the first sync (docs/OPERATIONS.md J11): the library read and pushed (loam stores nothing for it
 * and answers each book's first page), then those pages read and kept, never pushed, for scripts/kindle-extension.sh
 * --check, up to `bytes` of HTML in all. `{state: "ok", pages, left}` (`left`: books whose page didn't fit), or the state
 * that stopped it. */
export async function gather({ host, read, push, max = MAX_PAGES, pause = async () => {}, bytes = CHECK_BYTES }) {
  const stopped = (page) => (page.signedOut ? { state: "signed_out" } : page.error ? { state: "amazon_error", message: page.error } : null);
  const library = await read(notebookUrl(host));
  if (stopped(library)) return stopped(library);
  const answer = await push(library);
  if (answer.state !== "ok") return answer;
  const pages = [library], books = [...new Set(answer.fetch)].filter((u) => allowed(u, host)).slice(0, max - 1);
  let size = library.html.length;
  for (const url of books) {
    await pause();
    const page = await read(url);
    if (stopped(page)) return stopped(page);
    size += page.html.length;
    if (size > bytes) break;
    pages.push(page);
  }
  return { state: "ok", pages, left: books.length - (pages.length - 1) };
}

// `needs_tab`, `stopped` and `off` are no problem: the first is how this browser syncs (its background fetch has no
// Amazon session: background.js), the others your choice.
const PROBLEMS = new Set(["signed_out", "unreadable", "amazon_error", "token_refused", "loam_unreachable", "loam_error", "busy", "capped"]);
export const isProblem = (last) => PROBLEMS.has(last?.state);

/** What the popup says of the last sync. */
export function describe(last, { host = HOSTS[0], origin = "loam" } = {}) {
  const via = last.via === "tab" ? "from the notebook's tab" : "in the background";
  const extra = (last.tooLarge ? ` ${last.tooLarge} pages were larger than loam takes and stayed out.` : "")
    + (last.refused ? ` loam answered ${last.refused} addresses off ${host}: none was fetched.` : "");
  switch (last.state) {
    case "ok": return `Synced ${last.pages} pages, read ${via}.${extra}`;
    case "capped": return `Stopped at ${last.pages} pages, the most one sync reads: the books and pages after them are left out of every sync.${extra}`;
    case "needs_tab": return "Syncs when you open the notebook: this browser's background fetch has no Amazon session.";
    case "stopped": return "Stopped: you stopped syncing in Options.";
    case "signed_out": return `Signed out of Amazon. Sign in at ${notebookUrl(host)}; opening it syncs too.`;
    case "unreadable": return `Couldn't read Amazon's notebook: ${last.message}. loam's sync log says so too.`;
    case "amazon_error": return `Couldn't read Amazon's notebook: ${last.message}.`;
    case "token_refused": return `loam refused the token (${last.message}). A new one: scripts/kindle-extension.sh, then Options.`;
    case "busy": return "loam was busy; the next sync tries again.";
    case "loam_unreachable": return `Couldn't reach loam at ${origin}.`;
    case "off": return "Not syncing: it isn't connected, or you stopped it in Options.";
    default: return `loam failed: ${last.message}`;
  }
}
