// The popup: the last sync, what went wrong if something did, and Sync now. It reads chrome.storage.local only.
import { describe, isProblem } from "./courier.js";

const $ = (id) => document.getElementById(id);

async function show() {
  const s = await chrome.storage.local.get(null);
  const off = !s.push || !s.token ? "Not set up yet: Options." : !s.syncing ? "Not syncing yet: Options → Check, then Start syncing." : "";
  $("sync").hidden = Boolean(off);
  $("last").textContent = off || (s.lastOk ? `Last sync: ${new Date(s.lastOk).toLocaleString()}` : "No sync yet.");
  const syncing = s.progress && Date.now() - s.progress.at < 120_000; // a stopped worker leaves its last progress behind
  $("status").textContent = off ? "" : syncing ? `Syncing: ${s.progress.pages} pages read…`
    : s.last ? describe(s.last, { host: s.host, origin: new URL(s.push).origin }) : "";
  $("status").classList.toggle("problem", !off && isProblem(s.last));
}

$("sync").addEventListener("click", async () => {
  $("sync").disabled = true;
  $("status").textContent = "Syncing…";
  await chrome.runtime.sendMessage({ type: "sync" });
  $("sync").disabled = false;
  await show();
});
$("options").addEventListener("click", () => chrome.runtime.openOptionsPage());
chrome.storage.onChanged.addListener(show);
show();
