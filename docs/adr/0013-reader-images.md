# 0013 — Reader images: Titan's own copies, fetched on first view, from public addresses only

- **Context:** the Reader (ADR 0012) dropped every image from an article, because of the CSP (`img-src 'self'`) and newsletters' tracking pixels. Charts, photos and diagrams matter, so images should show.
- **Facing:**
  - **Volume:** about 5 images per document across 20 Inbox documents, nearly all on CDNs (substackcdn.com, media.beehiiv.com). Scaled to the library that's about 13,000 images; the four fetched as a test weighed 100–260 KB each, so GBs.
  - **Trackers:** Reader didn't remove them: one image came from `a4d65a79.open.convertkit-mail4.com`, an email-open pixel.
  - **The URLs are attacker-controllable,** while Titan sits on Docker networks next to Infisical and n8n's webhooks.
- **We decided for:**
  - **Stored as sanitised:** `img` keeps an absolute http(s) `src`, `alt`, and a numeric `width`/`height` (`loam/integrations/html.py`, nh3 with an attribute filter). Relative, protocol-relative, `data:` and `javascript:` sources take the image away.
  - **Open-tracking pixels go before anything is stored.** That means known open-tracking hosts and paths (`*.open.convertkit-mail*.com`, `list-manage.com/track/open`, `/wf/open`) and images declared 2 px or smaller. It's narrow on purpose: no `pixel` substring rule, which would take `pixel-art.png`.
  - **Served as Titan's copy.** When your session reads an article, each `src` becomes `/ui/api/reading/images/<document>/<key>`, where `key` is the first 32 hex digits of the URL's sha256; the original address never reaches the browser. `/api/v1` (agents) gets the article without images. The route serves only a key in that document's stored text: it's never an open proxy.
  - **Fetched on first view** (`loam/reading_images.py`, an `async` route), and only from public addresses:
    - http(s) on 80/443, no userinfo, parsed once with `httpx.URL`;
    - every address `getaddrinfo` returns must be `is_global`, not multicast, not NAT64 `64:ff9b::/96`, and an IPv4-mapped address is judged by its IPv4. Literals in any form are judged by what the resolver returns;
    - the connection goes to the vetted address, each in turn, with the real name as `Host` and TLS SNI, so the certificate is still checked and DNS rebinding changes nothing;
    - at most 3 redirects, followed and checked by Titan;
    - `trust_env=False`, no cookies or Referer, `Accept-Encoding: identity`;
    - at most 10 MB decoded, 15 s in all, at most 4 fetches at a time;
    - only PNG, JPEG, GIF, WebP or AVIF by their first bytes, which also give the served type. Never SVG.
  - **The cache:** files `<data>/reading-images/<key>`, shared by documents, written to a part file and renamed. A file read is touched; the least recently used go before the folder would pass `LOAM_READING_IMAGES_MB` (default 1024). What failed is remembered in memory for a day, a refusal for good.
  - **Served with care:** the type from the bytes, `nosniff`, `inline`, and `Cache-Control: private, max-age=31536000, immutable`. That is the one exemption from `no-store` under `/ui/api` (`loam/auth.py`). A missing image answers 404 with `no-store`, and the page hides it.
  - **The browser checks again** (`web/src/lib/article.ts`): an `img` stays only when its `src` is exactly that route; `data:` and anything else take it away.
  - **Text synced before images were kept** is fetched again in the background. The Readwise cursor carries a text version (`TEXT_VERSION`); an older one queues the text fill again. No manual step.
- **And neglected:**
  - **Prefetching every image at sync:** it would hide when you read, but means about 13,000 images and GBs.
  - **Loosening the CSP to `img-src https:`:** every image and pixel would load in your browser, telling each sender your address, your device and when you read.
  - **A table per image:** a migration, and a write on every image request competing with syncs. Files, mtime and memory do it.
  - **Detecting pixels after fetching:** the open is reported by then.
  - **A per-image lock:** two fetches of one URL write the same bytes, renamed atomically.
  - **A test-only switch allowing loopback:** it would be an SSRF bypass in production too. e2e checks the rewritten `src` and the hidden 404; pytest covers fetching with a fake resolver and transport.
- **To achieve:** articles with their images, loaded by Titan, never by your browser from elsewhere. No newsletter can make Titan reach anything but the public internet, and no open-tracking pixel Titan knows of is ever fetched.
- **Accepting that:**
  - **The first view of an image is visible to its server:** Titan's address, at that moment. For a per-recipient image URL that Titan doesn't recognise as a tracker, that reveals the open.
  - **A URL pointing at the homelab's own public address** reaches it through the router like any site. That matters only if something there trusts LAN sources by address.
  - **The cache isn't backed up;** it fills again on view.
  - **The tracker list is short** and will miss trackers it doesn't know.
  - **Rolling back** to a Titan from an earlier version reads the Readwise cursor's new `text_v` as an unreadable cursor and starts a first sync again (about 40 minutes); nothing is lost.

Status: accepted; implemented. Supersedes ADR 0012's "images through a proxy" under *neglected*.

**Amendment (2026-11-11):** "The Readwise cursor carries a text version" no longer holds: Readwise's sync is gone, and
the library's texts are kept as they came, images and all.

**Amendment (2026-11-17): one POST, the newsletters' One-Click unsubscribe.** These rules were for GETs. They
also cover one POST: RFC 8058's One-Click unsubscribe (`reading_images.post_one_click`), sent when you press
Unsubscribe on a newsletter whose newest issue offers it. It goes through the same `_pinned` path as every fetch:
- the URL checked, resolved by loam, every address public, pinned, with the real name as Host and SNI;
- no proxy, no cookies, 15 s in all.

It adds the RFC's own rules: https only, the body `List-Unsubscribe=One-Click` and nothing of yours, and no redirect
followed (a redirect, an error or a refusal hands you the address to open instead).
- **Accepted:** the address is the sender's, read from a mail's headers, and loam doesn't yet check that those headers are DKIM-signed, as RFC 8058 asks a receiver to. A forged From can therefore point One-Click at any public https address. The POST reveals only loam's address and that you pressed Unsubscribe. The button names the host it will reach, so you see where it goes.
- **The long-term fix:** check DKIM (with an aligned signature covering List-Unsubscribe and List-Unsubscribe-Post) before offering One-Click, and otherwise hand you the link to open.
