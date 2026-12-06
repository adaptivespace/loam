// Fakes for the courier's tests: Amazon's notebook, loam's push and the browser's `chrome`. No network.

export const HOST = "read.amazon.com";
export const LIBRARY = `https://${HOST}/notebook`;
export const PUSH = "https://loam.example.org/api/v1/integrations/7/push";
export const TOKEN = `loampush_${"a".repeat(32)}`;
export const book = (asin, token) => `${LIBRARY}?asin=${asin}${token ? `&token=${token}` : ""}&contentLimitState=`;

const response = (status, body, { url = "", type = "basic" } = {}) => ({
  status, ok: status >= 200 && status < 300, url, type, redirected: false,
  text: async () => body, json: async () => JSON.parse(body),
});

/** A fetch that answers Amazon's pages from `pages` (url → html, or a function of the request) and loam's push with
 * `loam(body)` → [status, json]. Every request is in `calls`. */
export function fakeFetch({ pages = {}, loam = () => [200, { fetch: [] }] } = {}) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    calls.push({ url, ...init });
    if (url === PUSH) {
      const [status, json] = await loam(JSON.parse(init.body), init);
      return response(status, JSON.stringify(json));
    }
    const page = pages[url];
    if (typeof page === "function") return page(url, init);
    if (page === undefined) return response(404, "not found", { url });
    return response(200, page, { url });
  };
  fetch.calls = calls;
  fetch.amazon = () => calls.filter((c) => c.url !== PUSH && c.redirect !== "manual").map((c) => c.url);
  fetch.pushed = () => calls.filter((c) => c.url === PUSH).map((c) => JSON.parse(c.body));
  return fetch;
}

/** Amazon redirecting to its sign-in: on the notebook's host (followed), or off it (a followed fetch fails there, and
 * a manual one is an opaque redirect). */
export const signIn = {
  here: (url) => response(200, "<form name=signIn>", { url: `https://${HOST}/ap/signin?return_to=${encodeURIComponent(url)}` }),
  elsewhere: (url, init) => {
    if (init.redirect === "manual") return response(0, "", { url, type: "opaqueredirect" });
    throw new TypeError("Failed to fetch");
  },
};

/** The parts of `chrome` the extension uses, over an in-memory storage.local. storage.sync throws: nothing goes there. */
export function fakeChrome({ local = {}, tabs = [] } = {}) {
  const listeners = { alarm: [], message: [], installed: [], startup: [], changed: [] };
  const on = (list) => ({ addListener: (f) => list.push(f) });
  const alarms = {};
  const chrome = {
    local, listeners, made: alarms, openTabs: tabs, badge: "", sent: [],
    storage: {
      local: {
        get: async (keys) => (keys === null ? structuredClone(local)
          : Object.fromEntries([keys].flat().filter((k) => k in local).map((k) => [k, structuredClone(local[k])]))),
        set: async (items) => void Object.assign(local, structuredClone(items)),
        setAccessLevel: async ({ accessLevel }) => void (chrome.accessLevel = accessLevel),
      },
      get sync() {
        throw new Error("the extension never uses storage.sync");
      },
      onChanged: on(listeners.changed),
    },
    alarms: {
      get: async (name) => alarms[name],
      create: async (name, info) => void (alarms[name] = info),
      onAlarm: on(listeners.alarm),
    },
    runtime: {
      id: "loam-kindle", getURL: (path) => `chrome-extension://loam-kindle/${path}`, getPlatformInfo: async () => ({}),
      openOptionsPage: async () => void (chrome.optionsOpened = true),
      onMessage: on(listeners.message), onInstalled: on(listeners.installed), onStartup: on(listeners.startup),
    },
    tabs: {
      // a tab: {id, url, fetch}, its notebook.js answering with `fetch` (none: a tab opened before the extension was loaded)
      query: async () => tabs.map(({ id, url }) => ({ id, url })),
      sendMessage: async (id, message) => {
        chrome.sent.push({ id, message });
        const tab = tabs.find((t) => t.id === id);
        if (!tab?.fetch) throw new Error("Could not establish connection. Receiving end does not exist.");
        if (message.type === "loam-ping") return { here: true };
        try {
          const r = await tab.fetch(message.url, { redirect: message.redirect });
          return { type: r.type, status: r.status, ok: r.ok, url: r.url, html: await r.text() };
        } catch {
          return { failed: true };
        }
      },
    },
    action: { setBadgeText: async ({ text }) => void (chrome.badge = text) },
  };
  return chrome;
}
