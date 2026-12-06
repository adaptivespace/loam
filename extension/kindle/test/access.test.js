// A browser whose storage.local.setAccessLevel throws at once still loads the worker, its listeners added (background.js).
// Its own file: the worker is imported once per process.
import assert from "node:assert/strict";
import { test } from "node:test";

import { fakeChrome } from "./fakes.js";

test("a setAccessLevel that throws doesn't stop the worker from loading", async () => {
  const chrome = fakeChrome();
  chrome.storage.local.setAccessLevel = () => {
    throw new Error("This StorageArea doesn't take an access level");
  };
  globalThis.chrome = chrome;
  await import("../background.js");
  assert.deepEqual(Object.fromEntries(Object.entries(chrome.listeners).map(([k, v]) => [k, v.length])),
    { alarm: 1, message: 1, installed: 1, startup: 1, changed: 0 });
});
