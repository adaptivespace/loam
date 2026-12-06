// loam's Kindle courier in Amazon's notebook tab, on the notebook's pages only: it says the notebook loaded, so
// the extension syncs, and fetches a page of this same notebook for it when only this tab carries your Amazon session
// (background.js). It never reads the page you see, never touches a form, and never leaves this tab's origin.
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (message?.type === "loam-ping") {
    reply({ here: true });
    return false;
  }
  if (message?.type !== "loam-fetch") return false;
  let at;
  try {
    at = new URL(message.url);
  } catch {
    at = null;
  }
  if (!at || at.origin !== location.origin) {
    reply({ failed: true });
    return false;
  }
  fetch(at.href, { credentials: "include", redirect: message.redirect === "manual" ? "manual" : "follow", cache: "no-store" })
    .then(async (r) => reply({ type: r.type, status: r.status, ok: r.ok, url: r.url, html: r.type === "opaqueredirect" ? "" : await r.text() }))
    .catch(() => reply({ failed: true }));
  return true; // answered later
});
chrome.runtime.sendMessage({ type: "notebook-loaded" }).catch(() => {});
