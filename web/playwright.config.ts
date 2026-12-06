import { defineConfig } from '@playwright/test';

// staff-engineer: context.setOffline reaches a service worker's own requests in Chromium only with this flag (Playwright
// 1.56); without it app-shell.spec.ts's worker would fetch the page online and the offline reload would prove nothing.
// The spec checks the page came from the cache, so a Playwright that drops the flag fails it rather than passing blind.
process.env.PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS = '1';

// Each worker runs against a loam of its own, with its own port, database, owner and fakes: fixtures.ts starts
// it and points baseURL and the logged-in storageState at it. A file's tests run in order, in one worker.
export default defineConfig({
  testDir: 'e2e',
  // Four, unless `make e2e N=…` or --workers says (CI: one per CPU): about 2.6 GB at their peak. Not Playwright's default,
  // half the cores: each worker is a browser, a loam and a Radicale, and at eight on 16 cores a spec now and then lost
  // a race the busier machine opened.
  workers: 4,
  forbidOnly: !!process.env.CI, // a test.only left in a spec would have CI run that test alone, and pass
  timeout: 30_000,
  use: {
    // No service worker but where a spec allows one (app-shell.spec.ts, Share in reader-save-feeds.spec.ts). With
    // one, page.route never sees a request the worker answers (page loads, the build's files), context.setOffline would
    // leave its page loads to its cache rather than fail them, and every new context would fetch the whole build to
    // precache it: the specs' stubs and offline checks are written for the page's own requests, as without a worker.
    serviceWorkers: 'block',
    timezoneId: 'Europe/Berlin',
    viewport: { width: 1440, height: 900 },
  },
});
