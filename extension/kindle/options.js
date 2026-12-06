// Options (docs/OPERATIONS.md J11): connect to loam (the line scripts/kindle-extension.sh printed) and pick the Kindle store,
// granting the extension loam's address and that store's notebook; the check, once; Start and Stop syncing.
import { connection, describe, HOSTS, PATHS } from "./courier.js";

const $ = (id) => document.getElementById(id);
let current = await chrome.storage.local.get(null);

for (const host of HOSTS) $("host").append(new Option(host, host, false, host === (current.host ?? HOSTS[0])));

function show() {
  $("saved").textContent = current.push
    ? `loam at ${new URL(current.push).origin}, token ${current.token.slice(0, 14)}…; Amazon at ${current.host}.` : "Not connected yet.";
  $("syncing").textContent = current.syncing ? "Stop syncing" : "Start syncing";
  $("syncing").disabled = $("check").disabled = !current.push;
}

async function notebookScript(host) {
  // read.amazon.com's notebook.js is in the manifest; another store's is registered here, with the optional "scripting".
  if (!chrome.scripting) return;
  await chrome.scripting.unregisterContentScripts({ ids: ["notebook"] }).catch(() => {});
  if (host !== HOSTS[0]) {
    await chrome.scripting.registerContentScripts([{ id: "notebook", js: ["notebook.js"], matches: PATHS.map((p) => `https://${host}${p}*`),
      runAt: "document_idle" }]);
  }
}

$("save").addEventListener("click", () => {
  // Nothing is awaited before permissions.request: it needs this click's user gesture.
  let link;
  try {
    link = $("line").value.trim() ? connection($("line").value)
      : current.push ? { push: current.push, origin: new URL(current.push).origin, token: current.token } : null;
    if (!link) throw new Error("Paste the line scripts/kindle-extension.sh printed first");
  } catch (e) {
    $("saved").textContent = e.message;
    return;
  }
  const host = $("host").value;
  const notebook = `https://${host}`;
  chrome.permissions.request({ origins: [`${link.origin}/*`, `${notebook}/*`], ...(host !== HOSTS[0] ? { permissions: ["scripting"] } : {}) })
    .then(async (granted) => {
      if (!granted) {
        $("saved").textContent = "Not saved: the extension needs to reach your loam server and the notebook, and the browser wasn't allowed to.";
        return;
      }
      await notebookScript(host);
      const stale = [current.push && new URL(current.push).origin, current.host !== HOSTS[0] && current.host && `https://${current.host}`]
        .filter((o) => o && o !== link.origin && o !== notebook);
      if (stale.length) await chrome.permissions.remove({ origins: stale.map((o) => `${o}/*`) }).catch(() => {});
      await chrome.storage.local.set({ push: link.push, token: link.token, host });
      $("line").value = "";
      current = await chrome.storage.local.get(null);
      show();
    }, (e) => {
      $("saved").textContent = `Not saved: ${e.message}`;
    });
});

$("check").addEventListener("click", async () => {
  $("checked").textContent = "Reading the notebook…";
  const r = await chrome.runtime.sendMessage({ type: "check" });
  if (r?.state !== "ok") {
    $("checked").textContent = r?.state === "signed_out" && r.via === "background"
      ? `A background fetch was signed out, and no notebook tab is open: open https://${current.host}/notebook, signed in, then Check again.`
      : r?.message ?? "The extension isn't connected yet.";
    return;
  }
  const file = JSON.stringify({ via: r.via, pages: r.pages.map(({ url, html }) => ({ url, html })) });
  const link = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(new Blob([file], { type: "application/json" })), download: "loam-kindle-check.json",
  });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
  $("checked").textContent = `Read ${r.via === "tab" ? "from the notebook's tab" : "by a background fetch"}: the library and`
    + ` ${r.pages.length - 1} books' first pages, saved as loam-kindle-check.json in your downloads.`
    + (r.left ? ` ${r.left} more books' pages didn't fit in one check, 32 MB: it checks the others.` : "")
    + " Next: the check command scripts/kindle-extension.sh printed (docs/OPERATIONS.md J11).";
});

$("syncing").addEventListener("click", async () => {
  await chrome.storage.local.set({ syncing: !current.syncing });
  current = await chrome.storage.local.get(null);
  show();
  $("sync-state").textContent = current.syncing ? "Syncing…" : "Stopped: it doesn't sync until you start it again.";
  if (!current.syncing) return;
  const last = await chrome.runtime.sendMessage({ type: "sync" });
  $("sync-state").textContent = describe(last, { host: current.host, origin: new URL(current.push).origin });
});

show();
