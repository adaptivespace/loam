# 0028 — Save a web page: the images' fetch, readability's text, one document per address

- **Context:** web pages reach Titan's own library (ADR 0025) by Save: a field in the Reader, a bookmarklet that opens Titan's save route for the current tab, and, once Titan installs as an app, Android's Share, which hands the same route an address in its `text`. The address is yours; the page is whoever wrote it, and any site can link to the save route.
- **Facing:**
  - **Server-side request forgery.** Titan sits on Docker networks next to Infisical, Honcho and the socket proxy. An address, or a redirect, must never make it reach any of them, nor the host itself.
  - **A page is attacker-controlled markup.** Script, tracking, and markup built to make a parser slow (nh3 is quadratic in nesting depth, ADR 0027).
  - **A page is mostly not the article:** navigation, footers, cookie banners, related links.
  - **The same article saved twice,** from a newsletter's tracking link, with a `#fragment`, or by its canonical address.
- **We decided for:**
  - **The Reader images' fetch, generalised:** `loam.reading_images.fetch_public` is the one guarded GET for images, pages and feeds: http(s) on 80/443 only, no userinfo; every resolved address public (`is_global`, not multicast, not NAT64), checked before connecting and connected to as vetted, with the real name as Host and SNI; at most 3 redirects, each checked the same way; no proxy from the environment, no cookies, no Referer, no compression; a size cap (5 MB for a page) and 15 s in all. Its refusals (`Refused`: never) and failures (`Failed`: not now, with a 429 or 503's `Retry-After`) are the one vocabulary every caller answers in. Only `text/html` and `application/xhtml+xml` are saved, checked on the response's headers before its body is read (a feed's entry linking to audio costs nothing).
  - **Readability-lxml for the main text** (a port of Mozilla's Readability, pinned in `uv.lock`), chosen over trafilatura (better metadata, but eight more dependencies) and a heuristic of Titan's own (no). Its output is sanitised like every way in's (`loam.integrations.html.sanitize`), after its links and images are made absolute; markup with more than 50,000 tags is refused before it's parsed (`html.too_complex`, the inbox's cap, now shared). The title, author, site, canonical address, published time and description come from the page's own `<title>`, `<meta>` and `<link rel="canonical">`, read by the standard library's HTMLParser. **A canonical address counts only on the page's own site** (the same registrable domain, by the public suffix list): a page can't file itself under another site's address, nor make a later save of the real page answer "already in your library" with its text.
  - **A page without readable text is kept** with its title and address, its summary saying why (a login, JavaScript): no headless browser.
  - **One address, one document:** an address saved already (the one given, without its `#fragment`; the one the fetch ended at; or the canonical one the page names) answers with that document, the first one before anything is fetched. The check and the store are one transaction.
  - **The save route never saves by itself:** `#/reader/save?url=…` (the bookmarklet, Share) fills in the Reader's Save field and focuses it; you press Save or Enter. Your session's cookie goes with any link to Titan, so a link alone saving would let any page or mail plant text in the library, where agents read it, and make Titan fetch an address of its choosing.
  - **Yours alone:** `POST /ui/api/reading/save`, never under `/api/v1`. The route is synchronous, so its fetch runs in a worker thread's own event loop and the database work stays there.
  - **No test switch for loopback** (as ADR 0013): the tests and the e2e server hand the fetch a fake transport and resolver (`Env.web_transport`, `Env.web_resolve`), never a production setting.
- **And neglected:**
  - **A headless browser** to read script-only pages: a large image, a process that runs the page's code, and a far larger attack surface.
  - **Fetching in the browser** (no CORS for arbitrary pages), or a browser extension (one to maintain per browser).
  - **Dedup by content hash:** the same article with a different ad or date line would be two documents anyway; addresses are what you save.
- **To achieve:** an article from the web in the Reader within a few seconds, its text only, sanitised, with nothing a page or an address can make Titan reach but the public internet.
- **Accepting that:**
  - **The page's server sees Titan's address** and when the page was saved.
  - **Readability guesses.** Some pages lose a paragraph or keep a related-links block. The original is one click away (`url`).
  - **Saved while Readwise is the Reader's library** is refused (`409 waiting`), as the inbox waits: there is no library to save into until a later change.
  - **A page that answers 401, 403 or 451 is not kept** (`502`, with the status), though an earlier issue asked that a page needing a login be kept with its address and title: such an answer has no title to keep, and a stored document that is only an address helps no one. A paywalled page that answers 200 is kept, saying it has no readable text.
  - **The bookmarklet takes two taps:** its own, and Save.

Status: accepted; implemented.

**Amendment (2026-11-11):** Save no longer answers `409 waiting`: there's no Readwise library to wait for.

**Amendment (2026-11-24):** Android's Share reaches the save route through the manifest's `share_target`, a GET to `/reader/save` that the page turns into `#/reader/save?…` (ADR 0053). It still never saves by itself.
