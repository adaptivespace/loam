# 0053 — An app shell service worker, and Android's Share into Save a page

- **Context:** loam installs as an app (the manifest and its icons) on the Android phone and in Chromium on the Mac. This slices two things out of the offline view (ADR 0055): the installed app opens on loam's own page with no connection, not the browser's error, and Android's Share sheet offers loam for a link. Cached goals and events, and `navigator.storage.persist()`, stay in the offline view (ADR 0055).
- **Facing:**
  - **Never a stale app:** after a deploy, the next load runs the new build; a page that's open keeps working.
  - **Never in the server's way:** the API, the agents' API and MCP, shared calendars, share links and `/health` answer as if there were no worker, offline or not.
  - **The CSP as it is** (`default-src 'self'`, a style nonce per page load): no new header, no `unsafe-inline`.
  - **ADR 0028:** a link alone never saves a page.
- **We decided for:**
  - **A hand-written `web/public/sw.js`, no Workbox**: about 50 lines. The build (`appShell` in `web/vite.config.ts`) fills in every file of `dist` but the fonts' `.woff` (every browser with service workers reads their `.woff2`), and an id of their contents and of the worker's own code, so the lazily loaded chunks and the public files (`theme.js`, the icons) are precached, and any change to the build or the worker changes `sw.js`. Every file in `dist`, not Vite's build manifest: the same chunks and assets plus the public folder, with no `.vite/manifest.json` for loam to serve.
  - **A cache per build** (`loam-<id>`), filled on install from the server past the HTTP cache; activating drops the older builds' caches. No `skipWaiting`: the new worker waits for the last page of the old build to close, so an open page never loses a chunk it hasn't fetched yet.
  - **Page loads go to the network first,** and fall back to the cached `index.html` when the network fails or answers 5xx (loam stopped behind Caddy or a tunnel answers their error page). Online, a page load is the server's whichever worker is active, so after a deploy it's the new build's `index.html`. Its hashed files have new names, which an old worker leaves to the network.
  - **Only hashed files (`/assets/`) come from the cache first.** The build's files without a hash (`theme.js`, the manifest, `favicon.svg`, the icons) go to the network first too, and fall back to their own build's copy, never to `index.html`: the old worker stays active while any page of its build is open, and must not hand the new build's page the old `theme.js`.
  - **Never handled:** anything not a GET, other origins, and `/ui/api`, `/api`, `/feeds`, `/health`, `/s` and `/mcp`. `web/src/lib/sw.test.ts` pins the list.
  - **`index.html` is precached as `/`,** the server's answer with its CSP header and its `<meta name="csp-nonce">`, not as the file: the cached page keeps a nonce that matches its CSP, so the note editor's `<style>` works offline.
  - **`/sw.js` is served `no-cache`** (`loam.app`), with the CSP every file gets: no `worker-src`, so `script-src 'self'` allows it.
  - **`sw.js` is never deleted.** Without it the SPA's fallback answers `/sw.js` with `index.html` (200, `text/html`), the browser's update check fails on the type, and the installed worker stays. To retire the worker, ship a `sw.js` that calls `skipWaiting()`, deletes the `loam-` caches and calls `self.registration.unregister()`.
  - **Registered in production builds only,** after the page's load. The e2e specs block service workers (`playwright.config.ts`) but `app-shell.spec.ts` and Share's logged-out test, so their `page.route` stubs see the page's own requests.
  - **Share is a GET `share_target` at `/reader/save`,** which the page turns into ADR 0028's save route, `#/reader/save?title=…&text=…&url=…`, before anything else runs (a share target's query can't go after a `#`). That opens Save a page with the link filled in, from `url` or else the first http(s) address in `text`; Save shows the article. Logged out, the login comes first, and the route is still there after it. The server already answers `/reader/save` with the SPA.
- **And neglected:**
  - **Workbox or vite-plugin-pwa:** a dependency and generated code for what fits in one file.
  - **Cache-first page loads,** or a navigation preload: a deploy would show the old build until the worker updates.
  - **Every precached file cache-first:** the old worker, active until its build's last page closes, would serve its `theme.js` to the new build's page.
  - **Caching each page load's `index.html` as it comes:** its nonce would change on every load, for nothing the install's copy lacks.
  - **`skipWaiting` and `clients.claim`:** the new build at once in open pages, at the cost of their lazily loaded chunks going missing.
  - **Saving on Share without a tap:** a share target's GET is a link like any other, which any page or mail could send to the installed app (with link capturing, from a mail app too). ADR 0028's reason holds: a link alone must not plant text in the library or make loam fetch an address of its choosing. A POST share target is no different: the worker or the server would see a cross-site form's POST the same way.
- **To achieve:** the installed app, and a reload in the browser, opening on loam's "Can't reach loam" with the server gone; the new build on the next load after a deploy; a link from Android's Share in the Reader in two taps (Share, Save).
- **Accepting that:**
  - **About 2.1 MB per build** sits in the browser's cache; the previous build's goes once its pages close.
  - **An offline load of a build reuses one style nonce,** the one cached at install. It guards `<style>` elements only, and an offline page has no server content to inject one into.
  - **A worker needs a secure context:** https with a certificate the device trusts (INSTALL.md, HTTPS), or `localhost`.
  - **Offline, the app opens and says it can't reach loam:** no goals or events until a later change (ADR 0055: it now opens on what it last read, kept by the page in IndexedDB, never by this worker).
  - **A rollback to an image from an earlier version leaves the worker installed** (it has no `sw.js`, see above) until a build with `sw.js` is deployed again. Online that changes nothing: page loads and files without a hash are the server's, and the old image's hashed files aren't in the worker's list. Its only effect is its own build's shell when loam is offline or answers 5xx.
  - **The offline e2e needs Playwright's `PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS`,** without which `setOffline` doesn't reach the worker's own requests; the spec checks the page came from the cache, so losing the flag fails it rather than passing blind.

Status: accepted; implemented.
