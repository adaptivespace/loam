// The courier's loop and its URL allow-list (courier.js), with a fake fetch for Amazon and loam.
import assert from "node:assert/strict";
import { test } from "node:test";

import { allowed, BUSY_TRIES, BUSY_WAIT_MS, connection, describe, gather, HOSTS, isProblem, pusher, reader, walk } from "../courier.js";
import { book, fakeFetch, HOST, LIBRARY, PUSH, signIn, TOKEN } from "./fakes.js";

function courier(fetch, { max } = {}) {
  const slept = [];
  const sleep = async (ms) => void slept.push(ms);
  const run = () => walk({ host: HOST, read: reader(fetch, HOST), push: pusher(fetch, PUSH, TOKEN, sleep), max });
  return { run, slept };
}

/** loam as an earlier issue answers: the library each book's first page, a book's first page its next one, else nothing. */
const loam = (answers) => (body) => [200, { fetch: answers[body.url] ?? [] }];

test("only Amazon's notebook on the courier's own host, over https, is fetched", () => {
  assert.equal(HOSTS.length, 13);
  for (const ok of [LIBRARY, `${LIBRARY}/`, book("B0KINDLE02", "t1"), `https://${HOST}/kp/notebook?asin=B0KINDLE02`]) assert.ok(allowed(ok, HOST), ok);
  for (const no of ["http://read.amazon.com/notebook", "https://read.amazon.de/notebook", "https://evil.example/notebook",
    "https://read.amazon.com.evil.example/notebook", "https://read.amazon.com:8443/notebook", "https://me:pw@read.amazon.com/notebook",
    "https://read.amazon.com/ap/signin", "https://read.amazon.com/notebookx", "https://www.amazon.com/notebook", "javascript:alert(1)",
    "not a url", "//read.amazon.com/notebook"]) {
    assert.equal(allowed(no, HOST), false, no);
  }
  assert.equal(allowed("https://read.amazon.de/notebook", "read.amazon.de"), true);
  assert.equal(allowed("https://read.amazon.example/notebook", "read.amazon.example"), false); // not a Kindle store's host
});

test("the setup line is loam's push address over https and a push token, nothing else", () => {
  assert.deepEqual(connection(`  ${PUSH}   ${TOKEN}\n`), { push: PUSH, origin: "https://loam.example.org", token: TOKEN });
  for (const bad of [TOKEN, `${PUSH}`, `http://loam.example.org/api/v1/integrations/7/push ${TOKEN}`,
    `https://loam.example.org/api/v1/integrations/7/push?x=1 ${TOKEN}`, `https://loam.example.org/ui/api/me ${TOKEN}`,
    `${PUSH} loam_${"a".repeat(32)}`, `${PUSH} ${TOKEN} extra`, `https://u:p@loam.example.org/api/v1/integrations/7/push ${TOKEN}`]) {
    assert.throws(() => connection(bad), /scripts\/kindle-extension\.sh/, bad);
  }
});

test("a sync pushes each page as Amazon sent it and follows only what loam answers, in its order", async () => {
  const pages = { [LIBRARY]: "<library>", [book("B0A")]: "<a1>", [book("B0B")]: "<b1>", [book("B0A", "p2")]: "<a2>" };
  const fetch = fakeFetch({ pages, loam: loam({ [LIBRARY]: [book("B0A"), book("B0B")], [book("B0A")]: [book("B0A", "p2")] }) });
  const result = await courier(fetch).run();
  assert.deepEqual(result, { state: "ok", pages: 4, refused: 0, tooLarge: 0 });
  assert.deepEqual(fetch.pushed(), [LIBRARY, book("B0A"), book("B0B"), book("B0A", "p2")].map((url) => ({ url, html: pages[url] })));
  const amazon = fetch.calls.filter((c) => c.url !== PUSH), loamCalls = fetch.calls.filter((c) => c.url === PUSH);
  assert.ok(amazon.every((c) => c.credentials === "include")); // the browser's Amazon session
  assert.ok(loamCalls.every((c) => c.credentials === "omit" && c.headers.Authorization === `Bearer ${TOKEN}` && c.method === "POST"));
});

test("signed out of Amazon: a redirect to its sign-in, here or on www.amazon, pushes nothing", async () => {
  for (const redirect of [signIn.here, signIn.elsewhere]) {
    const fetch = fakeFetch({ pages: { [LIBRARY]: redirect } });
    const result = await courier(fetch).run();
    assert.equal(result.state, "signed_out");
    assert.deepEqual(fetch.pushed(), []);
    assert.match(describe(result), /^Signed out of Amazon/);
  }
  const offline = fakeFetch({ pages: { [LIBRARY]: () => { throw new TypeError("offline"); } } });
  assert.deepEqual(await courier(offline).run(), { state: "amazon_error", message: "couldn't reach Amazon", pages: 1, refused: 0, tooLarge: 0 });
  const down = fakeFetch({ pages: {} });
  const answered = await courier(down).run();
  assert.equal(answered.state, "amazon_error");
  assert.equal(describe(answered), "Couldn't read Amazon's notebook: Amazon answered 404.");
});

test("loam saying the page is signed out or unreadable stops the sync with its reason", async () => {
  const signedOut = fakeFetch({ pages: { [LIBRARY]: "<signin>" }, loam: () => [422, { error: { code: "signed_out", message: "you're signed out" } }] });
  assert.equal((await courier(signedOut).run()).state, "signed_out");
  const changed = fakeFetch({ pages: { [LIBRARY]: "<x>", [book("B0A")]: "<y>" },
    loam: () => [422, { error: { code: "unreadable", message: "Amazon's notebook changed" } }] });
  const result = await courier(changed).run();
  assert.deepEqual([result.state, result.pages], ["unreadable", 1]);
  assert.equal(describe(result), "Couldn't read Amazon's notebook: Amazon's notebook changed. loam's sync log says so too.");
});

test("loam refusing the token stops at once", async () => {
  for (const [status, code] of [[401, "unauthenticated"], [403, "push_only"]]) {
    const fetch = fakeFetch({ pages: { [LIBRARY]: "<library>" }, loam: () => [status, { error: { code, message: "no" } }] });
    const result = await courier(fetch).run();
    assert.deepEqual([result.state, result.pages, fetch.pushed().length], ["token_refused", 1, 1]);
    assert.match(describe(result), /^loam refused the token/);
  }
});

test("409 busy is tried again after a wait, and a sync still busy after that says so", async () => {
  let answers = [[409, { error: { code: "busy", message: "The library is syncing" } }], [200, { fetch: [] }]];
  const fetch = fakeFetch({ pages: { [LIBRARY]: "<library>" }, loam: () => answers.shift() });
  const { run, slept } = courier(fetch);
  assert.equal((await run()).state, "ok");
  assert.deepEqual([fetch.pushed().length, slept], [2, [BUSY_WAIT_MS]]);

  answers = Array(BUSY_TRIES).fill([409, { error: { code: "busy", message: "The library is syncing" } }]);
  const busy = courier(fakeFetch({ pages: { [LIBRARY]: "<library>" }, loam: () => answers.shift() }));
  assert.equal((await busy.run()).state, "busy");
  assert.equal(busy.slept.length, BUSY_TRIES - 1);
});

test("a page too large for loam (413) stays out and the sync goes on", async () => {
  const pages = { [LIBRARY]: "<library>", [book("B0A")]: "<huge>", [book("B0B")]: "<b>" };
  const fetch = fakeFetch({ pages, loam: (body) => (body.url === book("B0A") ? [413, { error: { code: "too_large", message: "2 MB" } }]
    : [200, { fetch: body.url === LIBRARY ? [book("B0A"), book("B0B")] : [] }]) });
  const result = await courier(fetch).run();
  assert.deepEqual(result, { state: "ok", pages: 3, refused: 0, tooLarge: 1 });
  assert.match(describe(result), /1 pages were larger than loam takes/);
});

test("at most MAX pages a sync: the fetch cap", async () => {
  const many = Array.from({ length: 10 }, (_, i) => book(`B0${i}`));
  const pages = Object.fromEntries([LIBRARY, ...many].map((u) => [u, "<p>"]));
  const fetch = fakeFetch({ pages, loam: loam({ [LIBRARY]: many }) });
  const result = await courier(fetch, { max: 4 }).run();
  assert.deepEqual(result, { state: "capped", pages: 4, refused: 0, tooLarge: 0 });
  assert.deepEqual(fetch.amazon(), [LIBRARY, ...many.slice(0, 3)]);
  assert.ok(isProblem(result)); // the same books are left out every sync: the popup shows it, with a "!"
  assert.match(describe(result), /left out of every sync/);
  for (const fine of ["ok", "needs_tab", "stopped", "off"]) assert.equal(isProblem({ state: fine }), false, fine);
});

test("an address off its host, on another Amazon store's or not over https is never fetched", async () => {
  const offHost = ["https://evil.example/notebook", "https://read.amazon.de/notebook?asin=B0A", "http://read.amazon.com/notebook?asin=B0A",
    "https://read.amazon.com/ap/signin", "https://www.amazon.com/notebook", 42];
  const fetch = fakeFetch({ pages: { [LIBRARY]: "<library>" }, loam: (body) => [200, { fetch: body.url === LIBRARY ? offHost.filter((u) => typeof u === "string") : [] }] });
  const result = await courier(fetch).run();
  assert.deepEqual(result, { state: "ok", pages: 1, refused: 5, tooLarge: 0 });
  assert.deepEqual(fetch.amazon(), [LIBRARY]);
  const odd = fakeFetch({ pages: { [LIBRARY]: "<library>" }, loam: () => [200, { fetch: [42] }] });
  assert.equal((await courier(odd).run()).state, "loam_error"); // an answer it doesn't know: nothing followed
});

test("an endless fetch loop from loam is stopped by the cap, and a page answered twice is fetched once", async () => {
  let n = 0;
  const pages = new Proxy({}, { get: (_, url) => (String(url).startsWith(LIBRARY) ? "<page>" : undefined) });
  const endless = fakeFetch({ pages, loam: () => [200, { fetch: [book("B0LOOP", `t${++n}`)] }] });
  assert.deepEqual(await courier(endless, { max: 25 }).run(), { state: "capped", pages: 25, refused: 0, tooLarge: 0 });

  const again = fakeFetch({ pages, loam: () => [200, { fetch: [book("B0A"), LIBRARY, book("B0A")] }] });
  assert.deepEqual(await courier(again).run(), { state: "ok", pages: 2, refused: 0, tooLarge: 0 });
});

test("loam out of reach, or failing, ends the sync saying so", async () => {
  const away = fakeFetch({ pages: { [LIBRARY]: "<l>" }, loam: () => { throw new TypeError("offline"); } });
  const result = await courier(away).run();
  assert.equal(result.state, "loam_unreachable");
  assert.equal(describe(result, { origin: "https://loam.example.org" }), "Couldn't reach loam at https://loam.example.org.");
  const failing = fakeFetch({ pages: { [LIBRARY]: "<l>" }, loam: () => [500, { error: { code: "internal", message: "loam made an address" } }] });
  assert.equal(describe(await courier(failing).run()), "loam failed: loam made an address");
});

test("the check pushes the library only and keeps each book's first page as Amazon sent it", async () => {
  const pages = { [LIBRARY]: "<library>", [book("B0A")]: "<a1>", [book("B0B")]: "<b1>" };
  const fetch = fakeFetch({ pages, loam: loam({ [LIBRARY]: [book("B0A"), book("B0B"), "https://evil.example/notebook"] }) });
  const got = await gather({ host: HOST, read: reader(fetch, HOST), push: pusher(fetch, PUSH, TOKEN, async () => {}) });
  assert.deepEqual(got, { state: "ok", pages: Object.entries(pages).map(([url, html]) => ({ url, html })), left: 0 });
  assert.deepEqual(fetch.pushed().map((p) => p.url), [LIBRARY]);
  const small = await gather({ host: HOST, read: reader(fetch, HOST), push: pusher(fetch, PUSH, TOKEN, async () => {}), bytes: 14 });
  assert.deepEqual([small.pages.map((p) => p.url), small.left], [[LIBRARY, book("B0A")], 1]); // one message, a bounded file
  assert.deepEqual(await gather({ host: HOST, read: reader(fakeFetch({ pages: { [LIBRARY]: signIn.here } }), HOST), push: null }),
    { state: "signed_out" });
});
