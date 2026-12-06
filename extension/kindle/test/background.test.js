// The courier's background (background.js) and the notebook tab's script (notebook.js), with fakes for `chrome` and
// `fetch`: when it syncs, with whose session, and what it keeps.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beforeEach, test } from "node:test";
import vm from "node:vm";

import { describe } from "../courier.js";
import { book, fakeChrome, fakeFetch, HOST, LIBRARY, PUSH, signIn, TOKEN } from "./fakes.js";

const READY = { push: PUSH, token: TOKEN, host: HOST, syncing: true };
const PAGES = { [LIBRARY]: "<library>", [book("B0A")]: "<a1>" };
const LOAM = (body) => [200, { fetch: body.url === LIBRARY ? [book("B0A")] : [] }];
const EXTENSION_PAGE = { id: "loam-kindle", url: "chrome-extension://loam-kindle/popup.html" };

globalThis.chrome = fakeChrome();
const atImport = globalThis.chrome;
const { ALARM, check, EVERY_MINUTES, onMessage, schedule, sync } = await import("../background.js");

beforeEach(() => {
  globalThis.chrome = fakeChrome({ local: structuredClone(READY) });
  globalThis.fetch = fakeFetch({ pages: PAGES, loam: LOAM });
});

async function until(done) {
  for (let i = 0; i < 200 && !done(); i++) await new Promise((r) => setTimeout(r, 10));
  assert.ok(done());
}

test("its listeners are the alarm, messages, install and start; installing opens Options; the 3-hour alarm is made once", async () => {
  assert.deepEqual(Object.fromEntries(Object.entries(atImport.listeners).map(([k, v]) => [k, v.length])),
    { alarm: 1, message: 1, installed: 1, startup: 1, changed: 0 });
  assert.equal(atImport.accessLevel, "TRUSTED_CONTEXTS"); // no content script reads the token
  await atImport.listeners.installed[0]({ reason: "update" });
  assert.equal(chrome.optionsOpened, undefined);
  await atImport.listeners.installed[0]({ reason: "install" });
  assert.equal(chrome.optionsOpened, true);
  chrome.made[ALARM].kept = true;
  await schedule();
  assert.deepEqual(chrome.made[ALARM], { periodInMinutes: EVERY_MINUTES, delayInMinutes: EVERY_MINUTES, kept: true });
  assert.equal(EVERY_MINUTES, 180);
});

test("nothing syncs before Start syncing, or without loam's address and token", async () => {
  for (const local of [{ ...READY, syncing: false }, { host: HOST, syncing: true }, { ...READY, host: "read.amazon.example" }]) {
    globalThis.chrome = fakeChrome({ local });
    assert.deepEqual(await sync("alarm"), { state: "off" });
  }
  assert.deepEqual(fetch.calls, []);
});

test("an alarm syncs in the background and keeps the outcome in storage.local, never storage.sync", async () => {
  const last = await sync("alarm");
  assert.deepEqual([last.state, last.via, last.pages, last.trigger], ["ok", "background", 2, "alarm"]);
  assert.deepEqual(fetch.pushed(), Object.entries(PAGES).map(([url, html]) => ({ url, html })));
  assert.deepEqual(chrome.local.last, last);
  assert.deepEqual([chrome.local.lastOk, chrome.local.lastOkVia], [last.at, "background"]);
  assert.equal(chrome.local.token, TOKEN); // only in storage.local; the fake's storage.sync throws when touched
  assert.equal(chrome.badge, "");
});

test("signed out in the background, the same sync runs through the open notebook tab", async () => {
  globalThis.fetch = fakeFetch({ pages: { [LIBRARY]: signIn.elsewhere }, loam: LOAM });
  const tab = fakeFetch({ pages: PAGES });
  chrome.openTabs.push({ id: 3, url: LIBRARY }, { id: 4, url: LIBRARY, fetch: tab }); // tab 3: opened before the extension, no notebook.js
  const last = await sync("alarm");
  assert.deepEqual([last.state, last.via, last.pages], ["ok", "tab", 2]);
  assert.deepEqual(tab.amazon(), Object.keys(PAGES));
  assert.deepEqual(fetch.pushed().map((p) => p.url), Object.keys(PAGES)); // pushed by the background, with the token
  assert.ok(chrome.sent.some(({ id, message }) => id === 4 && message.type === "loam-fetch"));
});

test("a sign-in page Amazon answers in the background without a redirect, which loam reads as signed out, falls back to the tab too", async () => {
  const signedOut = () => [422, { error: { code: "signed_out", message: "you're signed out of Amazon" } }];
  globalThis.fetch = fakeFetch({ pages: { [LIBRARY]: "<form name=signIn>" }, loam: (body) => (body.html.includes("signIn") ? signedOut() : LOAM(body)) });
  chrome.openTabs.push({ id: 4, url: LIBRARY, fetch: fakeFetch({ pages: PAGES }) });
  const last = await sync("alarm");
  assert.deepEqual([last.state, last.via, last.pages], ["ok", "tab", 2]);
});

test("signed out mid-sync stays signed out: only a first page signed out tries the tab", async () => {
  globalThis.fetch = fakeFetch({ pages: { [LIBRARY]: "<library>", [book("B0A")]: signIn.here }, loam: LOAM });
  chrome.openTabs.push({ id: 4, url: LIBRARY, fetch: fakeFetch({ pages: PAGES }) });
  const last = await sync("alarm");
  assert.deepEqual([last.state, last.via, last.pages], ["signed_out", "background", 2]);
  assert.deepEqual(chrome.sent, []);
});

test("signed out in the background with no notebook tab: the popup says signed out, the badge shows it", async () => {
  globalThis.fetch = fakeFetch({ pages: { [LIBRARY]: signIn.here }, loam: LOAM });
  const last = await sync("alarm");
  assert.deepEqual([last.state, last.via], ["signed_out", "background"]);
  assert.deepEqual(fetch.pushed(), []);
  assert.equal(chrome.badge, "!");
  assert.equal(chrome.local.lastOk, undefined);
});

test("a browser that syncs through the tab, its background signed out and no tab open, says so without a problem", async () => {
  Object.assign(chrome.local, { lastOk: 1000, lastOkVia: "tab" });
  globalThis.fetch = fakeFetch({ pages: { [LIBRARY]: signIn.elsewhere }, loam: LOAM });
  const last = await sync("alarm");
  assert.deepEqual([last.state, chrome.badge, chrome.local.lastOk], ["needs_tab", "", 1000]);
  assert.equal(describe(last), "Syncs when you open the notebook: this browser's background fetch has no Amazon session.");
  chrome.openTabs.push({ id: 4, url: LIBRARY, fetch: fakeFetch({ pages: PAGES }) });
  assert.deepEqual([(await sync("alarm")).state, chrome.local.lastOkVia], ["ok", "tab"]);
});

test("the minute between a notebook tab's syncs counts from the last sync that went through, not a failed one", async () => {
  Object.assign(chrome.local, { last: { state: "signed_out", at: Date.now() }, lastOk: Date.now() - 5 * 60_000 });
  assert.equal((await sync("tab", 4)).state, "ok"); // the failed alarm a moment ago doesn't hold back the tab that fixes it
  assert.deepEqual(await sync("tab", 4), { state: "recent" });
});

test("Stop syncing ends a sync under way before its next page", async () => {
  globalThis.fetch = fakeFetch({ pages: PAGES, loam: (body) => {
    chrome.local.syncing = false; // pressed while the library was being pushed
    return LOAM(body);
  } });
  const last = await sync("alarm");
  assert.deepEqual([last.state, last.pages, chrome.badge], ["stopped", 1, ""]);
  assert.deepEqual(fetch.amazon(), [LIBRARY]);
});

test("a check waits for the sync under way, and a sync for the check", async () => {
  const order = [];
  const pages = Object.fromEntries(Object.entries(PAGES).map(([url, html]) => [url, (u) => {
    order.push(u);
    return { status: 200, ok: true, url: u, type: "basic", text: async () => html };
  }]));
  globalThis.fetch = fakeFetch({ pages, loam: LOAM });
  const [synced, checked, again] = [sync("alarm"), check(), sync("now")];
  assert.notEqual(synced, again); // the second sync comes after the check, not into the first
  assert.deepEqual([(await synced).state, (await checked).state, (await again).state], ["ok", "ok", "ok"]);
  assert.deepEqual(order, [...Object.keys(PAGES), ...Object.keys(PAGES), ...Object.keys(PAGES)]);
});

test("loam refusing the token is kept for the popup", async () => {
  globalThis.fetch = fakeFetch({ pages: PAGES, loam: () => [401, { error: { code: "unauthenticated", message: "Missing or invalid push token" } }] });
  assert.equal((await sync("now")).state, "token_refused");
  assert.equal(chrome.local.last.message, "Missing or invalid push token");
});

test("a notebook tab loading syncs through its tab's host, and not again within a minute", async () => {
  assert.equal(onMessage({ type: "notebook-loaded" }, { id: "loam-kindle", tab: { id: 4 }, url: "https://read.amazon.de/notebook" }), false);
  assert.equal(onMessage({ type: "notebook-loaded" }, { id: "loam-kindle", tab: { id: 4 }, url: LIBRARY }), false);
  await until(() => chrome.local.last);
  assert.equal(chrome.local.last.trigger, "tab");
  assert.deepEqual(fetch.amazon(), Object.keys(PAGES)); // the other store's tab started nothing
  assert.deepEqual(await sync("tab", 4), { state: "recent" });
  assert.equal((await sync("now")).state, "ok"); // Sync now isn't held back
});

test("two triggers at once make one sync", async () => {
  const [a, b] = [sync("alarm"), sync("now")];
  assert.equal(a, b);
  await a;
  assert.deepEqual(fetch.amazon(), Object.keys(PAGES));
});

test("the check reads the library and each book's first page, pushing only the library, even before Start syncing", async () => {
  chrome.local.syncing = false;
  const got = await check();
  assert.deepEqual(got, { state: "ok", via: "background", pages: Object.entries(PAGES).map(([url, html]) => ({ url, html })), left: 0 });
  assert.deepEqual(fetch.pushed().map((p) => p.url), [LIBRARY]);
  globalThis.fetch = fakeFetch({ pages: { [LIBRARY]: signIn.here }, loam: LOAM });
  assert.deepEqual(await check(), { state: "signed_out", via: "background",
    message: "Signed out of Amazon. Sign in at https://read.amazon.com/notebook; opening it syncs too." });
});

test("only the extension's own pages can start a sync or a check; a content script only says a notebook loaded", async () => {
  const replies = [];
  const reply = (r) => replies.push(r);
  assert.equal(onMessage({ type: "check" }, { id: "loam-kindle", tab: { id: 4 }, url: LIBRARY }, reply), false);
  assert.equal(onMessage({ type: "sync" }, { id: "another-extension", url: "chrome-extension://another-extension/x.html" }, reply), false);
  assert.equal(onMessage({ type: "nonsense" }, EXTENSION_PAGE, reply), false);
  assert.deepEqual(fetch.calls, []);
  assert.equal(onMessage({ type: "sync" }, EXTENSION_PAGE, reply), true);
  await until(() => replies.length);
  assert.equal(replies[0].state, "ok");
});

test("notebook.js fetches only on its own tab's origin, with the tab's session, and says the notebook loaded", async () => {
  const listeners = [], sent = [], fetched = [];
  const context = {
    URL, location: { origin: `https://${HOST}` },
    fetch: async (url, init) => {
      fetched.push({ url, ...init });
      return { type: "basic", status: 200, ok: true, url, text: async () => "<a1>" };
    },
    chrome: { runtime: { id: "loam-kindle", onMessage: { addListener: (f) => listeners.push(f) }, sendMessage: async (m) => void sent.push(m) } },
  };
  vm.runInNewContext(readFileSync(new URL("../notebook.js", import.meta.url), "utf8"), context);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [{ type: "notebook-loaded" }]); // another realm's objects
  const [listen] = listeners;
  const ask = (message, sender = { id: "loam-kindle" }) => new Promise((resolve) => {
    if (!listen(message, sender, (r) => resolve(JSON.parse(JSON.stringify(r))))) setTimeout(() => resolve("no answer"), 20);
  });
  assert.deepEqual(await ask({ type: "loam-fetch", url: "https://evil.example/notebook" }), { failed: true });
  assert.deepEqual(await ask({ type: "loam-fetch", url: "https://read.amazon.de/notebook" }), { failed: true });
  assert.equal(await ask({ type: "loam-fetch", url: book("B0A") }, { id: "another-extension" }), "no answer");
  assert.deepEqual(fetched, []);
  assert.deepEqual(await ask({ type: "loam-fetch", url: book("B0A"), redirect: "manual" }),
    { type: "basic", status: 200, ok: true, url: book("B0A"), html: "<a1>" });
  assert.deepEqual(fetched, [{ url: book("B0A"), credentials: "include", redirect: "manual", cache: "no-store" }]);
  assert.deepEqual(await ask({ type: "loam-ping" }), { here: true });
});
