"""Public share links (ADR 0015): one Reader article and the passages you highlighted in it, never your notes, at
/s/<token> for anyone holding the link, without a login, until it expires (14 days) or you revoke it. Or one note of a
vault (ADR 0015 § Notes): its title and its text as the app rendered it, never its frontmatter, path, vault or
another note.

loam's only page served to a browser without a session, so it's built as a boundary:
- the token (32 random bytes) is the credential, and only its sha256 is kept: the link is shown once, when it's made;
- an expired, revoked or unknown link, and anything else under /s/, answers the same 404 (GONE): whether a link ever
  existed can't be told;
- the page is one fixed template filled from `page()`, which reads the link's row and the one document it names and
  returns ALLOWED, nothing else: never a note, an id, the document's `reader_url` or anything else in loam. The text is the
  link's own copy, made when the link was (so archiving the article doesn't end it), sanitised again as it's served,
  its relative links resolved against the original's address so none points into loam, and the passages marked in it;
- no script at all (CSP `default-src 'none'`), its own stylesheet (the Reader's article view, its light/dark switch
  included, in CSS only), no cookie, no-store, noindex and no Referer (HEADERS);
- images only as copies loam already holds (loam.reading_images), under the same token, and the others left out: a
  visitor never makes loam fetch anything. Sharing fetches the article's images in the background, as your reading
  them would;
- a rate limit per client address and per link, in this process (Limiter); a 404 counts towards the address's, so
  guessing is slow as well as hopeless.

A note's link is the same page, filled from the link's own copy alone: the note as the app rendered it when the link
was made (wikilinks and links into a vault as plain text, embedded notes left out), sanitised here then and again as
it's served (html.sanitize_note), its images copies of the vault's attachments made then (VAULT_IMAGE). It goes with the
note's item (deleted, renamed or moved, its vault removed: ON DELETE CASCADE), and answers 404 while its vault is
switched off or the note is under a path hidden from agents (notes.public), and an image of it while its attachment is.

Your routes (/ui/api) make a link, list the live ones and revoke one or all. One made at a highlight keeps which, and its
anchor, never shown: the anchor follows that highlight's passage when it's edited. A link goes with its
document: deleted, or its integration deleted, the `doc:` item goes and takes its
links, copies and all (ON DELETE CASCADE). Archived, the document stays, and so does the link. Expired links go
with the daily purge.
"""

import asyncio
import functools
import hashlib
import html
import ipaddress
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from loam import auth, db, highlights, notes, reading
from loam.errors import NotFound
from loam.http import ApiError, get_db
from loam.integrations import store
from loam.integrations.html import (MAX_HTML, image_key, image_urls, sanitize, sanitize_note, too_complex, too_deep, with_images,
                                     with_links, with_marks, with_srcs)

log = logging.getLogger("loam")

LIFETIME = timedelta(days=14)
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32): 256 bits
PER_ADDRESS = 30  # requests a minute from one client address (an IPv6 /64), 404s included
PER_LINK = 60  # pages a minute of one link, wherever it's opened from
IMAGES_PER_ADDRESS = 300  # an article's images, a minute from one client address
# What the page shows, and all it may: a test fails when the page shows anything else of the document or its highlights.
ALLOWED = ("title", "author", "site_name", "reading_minutes", "original_url", "html", "passages", "anchored")
# The page's size is the stored text's (at most html.MAX_HTML characters, cut when it was sanitised) and at most
# reading.LIST_MAX passages of at most 8191 characters; an image is at most reading_images.MAX_BYTES.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
}
_METHODS = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]
# A vault's image in a note's copy: `<img src>` is this and the image's blob sha, an address of the reserved
# .invalid domain (RFC 2606) that never resolves and never leaves the server: the page shows the link's own copy of it
# (loam.reading_images, under image_key of this address), or no image. staff-engineer: one form for every image a link
# keeps, so the page, its image route and the cache serve a note's images as they serve an article's.
VAULT_IMAGE = "https://vault.invalid/"


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def anchor(content: str) -> str:
    """A passage's place on the page: from its text, which the page shows anyway, so no id goes out with the link."""
    return "h-" + _sha256(reading.passage(content))[:12]


# --- the rate limit --------------------------------------------------------------------------------------------------


class Limiter:
    """At most `limit` hits per key in a minute that starts with the key's first hit: a counter per key, O(1). A refused
    hit isn't counted, so a client that keeps going through its 429s is let in again when its minute is over.

    staff-engineer: a fixed window, so a client can fit up to twice `limit` across the turn of its minute; enough for a
    page that has nothing to brute-force but a 256-bit token. In this process, as loam runs one (docs/DESIGN.md): a restart forgets
    it, and more workers would each allow their own. Windows that ended are dropped once a minute; past MAX_KEYS live
    ones, a new key is refused (a flood from that many addresses waits; the page stays up for those already counted).
    Upgrade path: a Cloudflare rate-limiting rule on /s/.
    """

    MAX_KEYS = 100_000

    def __init__(self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._windows: dict[str, list[float]] = {}  # key → [its window's start, hits in it]
        self._swept = clock()
        self._lock = threading.Lock()

    def full(self, key: str) -> bool:
        with self._lock:
            w = self._windows.get(key)
            return bool(w) and self.clock() - w[0] < self.window and w[1] >= self.limit

    def hit(self, key: str) -> bool:
        """Count one hit; False, uncounted, when the key has had `limit` in its minute, or it's new and there are
        MAX_KEYS already."""
        with self._lock:
            now = self.clock()
            if now - self._swept >= self.window:
                self._windows = {k: w for k, w in self._windows.items() if now - w[0] < self.window}
                self._swept = now
            w = self._windows.get(key)
            if w is None or now - w[0] >= self.window:
                if w is None and len(self._windows) >= self.MAX_KEYS:
                    return False
                w = self._windows[key] = [now, 0]
            if w[1] >= self.limit:
                return False
            w[1] += 1
            return True


class Limits:
    """One per process (app.state.share_limits)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.address = Limiter(PER_ADDRESS, clock=clock)
        self.link = Limiter(PER_LINK, clock=clock)
        self.images = Limiter(IMAGES_PER_ADDRESS, clock=clock)


def client(request: Request) -> str:
    """Whom the address limit counts: the client's address as login lockout reads it (the trusted proxy's forwarded
    address), an IPv6 one by its /64, which one subscriber usually holds whole."""
    ip = auth.client_ip(request) or "unknown"
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(ipaddress.ip_network(f"{address}/64", strict=False)) if address.version == 6 else ip


# --- service ---------------------------------------------------------------------------------------------------------


def create(conn: sqlite3.Connection, doc: sqlite3.Row, markup: str, at: tuple[str, str] | None = None) -> tuple[sqlite3.Row, str]:
    """A new link to the document, holding its own sanitised copy of `markup` (the document's text now) and the keys
    of its images, made `at` a highlight (its id, and the anchor its path takes) or not; its token is returned this
    once and never stored."""
    hl_id, place = at or (None, None)
    return _insert(conn, doc["id"], sanitize(markup), hl_id=hl_id, anchor=place)


def create_note(conn: sqlite3.Connection, item: sqlite3.Row, copy: str, images: dict[str, str]) -> tuple[sqlite3.Row, str]:
    """A new link to the note that is this item, holding `copy` (the note as the app rendered it, sanitised by
    sanitize_note), its title as they are now, and the vault's path of each image it copied, by key; its token is
    returned this once and never stored."""
    return _insert(conn, item["id"], copy, title=item["title"], images=images)


def _insert(conn: sqlite3.Connection, item_id: int, copy: str, hl_id: str | None = None, anchor: str | None = None,
            title: str | None = None, images: dict[str, str] | None = None) -> tuple[sqlite3.Row, str]:
    token, now = secrets.token_urlsafe(32), _now()
    with db.write(conn):
        link_id = conn.execute("INSERT INTO share_link (item_id, token_hash, created_at, expires_at, html, image_keys_json, highlight_id, anchor,"
                               " title, image_paths_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (item_id, _sha256(token), _iso(now), _iso(now + LIFETIME), copy, json.dumps(list(image_urls(copy))), hl_id, anchor,
                                title, None if images is None else json.dumps(images))).lastrowid
    log.info("Share link %s made", link_id)  # never the token
    return _get(conn, link_id), token


# A link as Settings lists it: what it's to (an article, or a note and its vault, by its title now) and its counts; never
# a token or a copy.
_LISTED = ("SELECT l.id, l.item_id, l.created_at, l.expires_at, l.views, l.last_viewed_at, i.title, i.remote_key,"
           " i.item_type, s.integration_id FROM share_link l JOIN item i ON i.id = l.item_id JOIN integration_source s ON s.id = i.source_id")


def _get(conn: sqlite3.Connection, link_id: int) -> sqlite3.Row:
    row = conn.execute(f"{_LISTED} WHERE l.id = ?", (link_id,)).fetchone()
    if row is None:
        raise NotFound("No such link")
    return row


def live_links(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Live links, newest first; never their copies of the text."""
    return conn.execute(f"{_LISTED} WHERE l.expires_at > ? ORDER BY l.created_at DESC, l.id DESC", (_iso(_now()),)).fetchall()


def revoke(conn: sqlite3.Connection, link_id: int | None = None) -> int:
    """Delete one link, or every one: it answers 404 from the next request on."""
    with db.write(conn):
        if link_id is None:
            gone = conn.execute("DELETE FROM share_link").rowcount
        else:
            gone = conn.execute("DELETE FROM share_link WHERE id = ?", (link_id,)).rowcount
    if link_id is not None and not gone:
        raise NotFound("No such link")
    log.info("Share links revoked: %s", link_id if link_id is not None else f"all ({gone})")
    return gone


def purge(conn: sqlite3.Connection, now: datetime | None = None) -> None:
    """Expired links, with the daily purge (loam.integrations.scheduler). They answer 404 from their expiry on anyway."""
    with db.write(conn):
        conn.execute("DELETE FROM share_link WHERE expires_at <= ?", (_iso(now or _now()),))


def live(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """The link this token opens, while it does: not expired, and not revoked (deleted, as when its document went)."""
    if not _TOKEN.fullmatch(token):
        return None
    return conn.execute("SELECT * FROM share_link WHERE token_hash = ? AND expires_at > ?", (_sha256(token), _iso(_now()))).fetchone()


_FIRST_HEADING = re.compile(r"\s*<(h[1-3])>(.*?)</\1>", re.S)


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _without_title(markup: str, title: str) -> str:
    """The text without a first heading that only repeats the title, which the page shows already (as the Reader does,
    web/src/lib/article.ts). Sanitised markup: a heading has no attributes."""
    m = _FIRST_HEADING.match(markup)
    if m and _squash(html.unescape(re.sub(r"<[^>]*>", "", m.group(2)))) == _squash(title):
        return markup[m.end():]
    return markup


def _text(value) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _ours(src: str) -> bool:
    """A note's image as its copy keeps it (VAULT_IMAGE), and no other."""
    return src.startswith(VAULT_IMAGE)


def shown(conn: sqlite3.Connection, link: sqlite3.Row, key: str | None = None) -> bool:
    """Whether the link's article or note is there to show now: the document as the library has it, or the note while
    a stranger may see it (notes.public). With `key`, that image of it too: one its copy has, and a note's only while
    its attachment's path isn't hidden from agents either. A note's link is the one that keeps its images' paths."""
    if key is not None and key not in json.loads(link["image_keys_json"]):
        return False
    if link["image_paths_json"] is not None:
        paths = json.loads(link["image_paths_json"])
        return (key is None or key in paths) and notes.public(conn, link["item_id"], (paths[key],) if key else ())
    return reading.document_by_item(conn, link["item_id"]) is not None


def page(conn: sqlite3.Connection, link: sqlite3.Row, token: str, has_copy: Callable[[str], bool]) -> dict | None:
    """What the page shows: ALLOWED, and nothing else. A note's is read from the link's row alone: its title and
    its copy, sanitised again, with the images loam holds a copy of; what only an article has is empty. An article's,
    each read by name from the link's own copy of the text and from the one document it names (by its item, as the
    library has it: its integration on, its source shown). The
    highlights are the document's now, as you see them in the Reader, archived or not (one made a moment ago shows, one
    deleted doesn't). Of its images, those `has_copy` says loam holds. A link made at a highlight whose passage
    was edited since keeps its anchor on that passage (`anchored`): an edit keeps the highlight's id."""
    if link["image_paths_json"] is not None:  # a note's
        if not shown(conn, link):
            return None
        title = link["title"] or ""
        markup = with_images(_without_title(sanitize_note(link["html"], _ours), title), f"/s/{token}/i",
                             lambda key: has_copy(key) and shown(conn, link, key))
        return {"title": title, "author": None, "site_name": None, "reading_minutes": None, "original_url": None,
                "html": with_links(markup, None), "passages": [], "anchored": {}}
    doc = reading.document_by_item(conn, link["item_id"])
    if doc is None:
        return None
    d = store._loads(doc["data_json"], {})
    doc_id = doc["remote_key"][4:]
    marked = sorted(highlights.shown(conn, doc_id, source_id=doc["source_id"]),
                    key=lambda h: (h["offset"] is None, h["offset"] or 0, h.get("location") is None, h.get("location") or 0, h["created_at"] or ""))
    passages = [_text(h.get("content")) for h in marked]
    aimed = next((h.get("content") for h in marked if link["highlight_id"] and h.get("id") == link["highlight_id"]), None)
    original = doc["url"] if (doc["url"] or "").startswith(("https://", "http://")) else None
    markup = with_images(_without_title(sanitize(link["html"]), doc["title"] or ""), f"/s/{token}/i", has_copy)
    return {"title": doc["title"], "author": _text(d.get("author")), "site_name": _text(d.get("site_name")),
            "reading_minutes": reading.minutes(d), "original_url": original,
            "html": with_links(markup, original), "passages": [p.strip() for p in passages if p],
            "anchored": {aimed.strip(): link["anchor"]} if _text(aimed) and anchor(aimed) != link["anchor"] else {}}


def _counted(conn: sqlite3.Connection, link: sqlite3.Row) -> None:
    """A view, best effort: a busy database must not hold up the page."""
    try:
        with db.write(conn):
            conn.execute("UPDATE share_link SET views = views + 1, last_viewed_at = ? WHERE id = ?", (_iso(_now()), link["id"]))
    except sqlite3.OperationalError as exc:
        log.warning("Share link %s view not counted: %s", link["id"], exc)


# --- the page ---------------------------------------------------------------------------------------------------------

_e = lambda value: html.escape(value, quote=True)  # noqa: E731

# The Reader's article view (web/src/components/Reader.svelte), without a script: warm paper and a serif, the text
# fading at the top and bottom edges, the gold progress line (CSS scroll-driven, where the browser has it), the passages
# marked in the text, and a light/dark switch (a checkbox the stylesheet reads, so a reload goes back to the system's).
PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<link rel="stylesheet" href="{stylesheet}">
</head>
<body>
<div class="bar" aria-hidden="true"></div>
<article>
<h1>{title}</h1>
{meta}
<div class="body">{text}</div>
{passages}<p class="credit">Shared with you to read. The text belongs to its author; this link works for 14 days at most.</p>
</article>
<input type="checkbox" id="theme" class="theme" autocomplete="off" aria-label="Switch between light and dark">
<label for="theme" class="toggle" title="Light or dark">
<svg class="moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z"/></svg>
<svg class="sun" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
</label>
</body>
</html>
"""

GONE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>Link not found</title>
<link rel="stylesheet" href="{stylesheet}">
</head>
<body>
<article>
<h1>This link doesn’t work</h1>
<p>It may have expired or been revoked. Ask whoever sent it for a new one.</p>
</article>
</body>
</html>
"""

# The Reader's tokens (web/src/app.css), those the page uses: tests/test_share.py fails when the two differ.
LIGHT = """--font: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", system-ui, Roboto, "Helvetica Neue", sans-serif;
  --mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --serif: "EB Garamond", "Iowan Old Style", Palatino, Georgia, serif;
  --fs-xs: 11px; --fs-md: 13px; --s4: 16px; --s6: 32px; --radius: 6px;
  --bg: #f9f7f3; --surface: #fefdfb; --ink: #252422; --ink-2: #57544e; --ink-3: #6d6a64; --line: #e9e5dd; --line-strong: #d7d2c8;
  --accent: #615676;
  --paper: var(--bg); --paper-ink: var(--ink); --paper-muted: var(--ink-3); --paper-line: var(--line);
  --paper-accent: #b8860b; --paper-mark: #fef3c7; --paper-mark-edge: var(--paper-accent); --paper-flash: #f0d97a; --paper-progress: #c8b99a;
  --paper-select: rgb(184 134 11 / 0.09);
  --read-fs: 21px; --read-h1: 1.5em; --read-h2: 1.25em; --read-h3: 1.05em; --read-sm: 0.85em; --read-pad: 88px var(--s6) 120px;
  --moon: block; --sun: none;
  color-scheme: light;"""
DARK = """--bg: #141311; --surface: #1b1a17; --ink: #ece9e2; --ink-2: #aaa59b; --ink-3: #918c82; --line: #2b2925; --line-strong: #3a3732;
  --accent: #c6b6dd; --paper: var(--surface);
  --paper-accent: #d9b25a; --paper-mark: rgb(217 178 90 / 0.2); --paper-mark-edge: rgb(217 178 90 / 0.6); --paper-flash: rgb(217 178 90 / 0.35);
  --paper-progress: var(--paper-mark-edge);
  --paper-select: rgb(217 178 90 / 0.1);
  --moon: none; --sun: block;
  color-scheme: dark;"""

CSS = """:root { %(light)s }
/* Dark by the system's setting, or by the switch against it. */
@media (prefers-color-scheme: dark) { :root:not(:has(.theme:checked)) { %(dark)s } }
@media (prefers-color-scheme: light) { :root:has(.theme:checked) { %(dark)s } }
@media (max-width: 760px) { :root { --read-fs: 19px; --read-h1: 1.35em; --read-pad: 56px 20px 96px; } }
*, *::before, *::after { box-sizing: border-box; }
html { background: var(--paper); }
body { margin: 0; background: var(--paper); color: var(--paper-ink); -webkit-font-smoothing: antialiased; }
::selection { background: var(--paper-select); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; border-radius: 3px; }
/* The text dissolves at the top and bottom edges as it scrolls: the Reader masks its pane; here the paper lies over the
   page's edges, so the page keeps the browser's own scrolling. */
body::before, body::after { content: ""; position: fixed; left: 0; right: 0; z-index: 1; height: 72px; pointer-events: none; }
body::before { top: 0; background: linear-gradient(var(--paper), transparent); }
body::after { bottom: 0; background: linear-gradient(transparent, var(--paper)); }
/* How far you've read, in gold, where the browser drives an animation by scrolling; elsewhere none. */
.bar { position: fixed; top: 0; left: 0; z-index: 2; width: 100%%; height: 3px; background: var(--paper-progress); transform-origin: 0 50%%; transform: scaleX(0); }
@supports (animation-timeline: scroll()) { .bar { animation: read linear both; animation-timeline: scroll(root block); } }
@keyframes read { to { transform: scaleX(1); } }
article { max-width: 33em; margin: 0 auto; padding: var(--read-pad); font: 400 var(--read-fs) / 1.6 var(--serif); letter-spacing: -0.01em; }
article h1 { margin: 0 0 0.3em; font-size: var(--read-h1); font-weight: 500; line-height: 1.2; letter-spacing: -0.015em; text-wrap: balance; }
.meta { margin: 0 0 2.5em; font: 400 var(--fs-md) / 1.4 var(--font); color: var(--paper-muted); }
.meta a, .body a { color: var(--paper-ink); text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
.meta a:hover, .body a:hover { text-decoration-color: currentColor; }
.body p { margin: 0 0 1em; text-align: justify; hyphens: auto; }
.body :is(h1, h2, h3, h4, h5, h6) { margin: 1.6em 0 0.6em; font-weight: 600; line-height: 1.3; letter-spacing: -0.01em; }
.body :is(h1, h2) { font-size: var(--read-h2); }
.body :is(h3, h4, h5, h6) { font-size: var(--read-h3); }
.body :is(ul, ol) { margin: 0 0 1em; padding-left: 1.4em; }
.body li { margin: 0 0 0.4em; }
.body blockquote { margin: 0 0 1em; padding-left: 1em; border-left: 3px solid var(--paper-line); color: var(--paper-muted); font-style: italic; }
.body pre { overflow-x: auto; padding: 0.8em; border-radius: var(--radius); background: var(--paper-line); font: 400 var(--read-sm) / 1.5 var(--mono); }
.body code { font: 400 var(--read-sm) var(--mono); }
.body pre code { font-size: inherit; }
.body hr { border: 0; border-top: 1px solid var(--paper-line); margin: 2em 0; }
.body table { border-collapse: collapse; margin: 0 0 1em; font-size: var(--read-sm); display: block; overflow-x: auto; }
.body :is(td, th) { border: 1px solid var(--paper-line); padding: 0.3em 0.6em; vertical-align: top; }
.body figcaption { font-size: var(--read-sm); color: var(--paper-muted); }
.body img { display: block; max-width: 100%%; height: auto; margin: 0 auto 1em; border-radius: var(--radius); }
.body figure { margin: 0 0 1em; }
.body figure img { margin-bottom: 0.4em; }
/* Your highlights, as the Reader paints them; one you were sent to flashes, a third of the way down. */
.body mark { background: var(--paper-mark); color: inherit; }
.body mark[id], .hls blockquote[id] { scroll-margin-top: 33vh; }
:is(.body mark, .hls blockquote):target { animation: flash 1.6s steps(1, end); }
@keyframes flash { from { background-color: var(--paper-flash); } }
footer { margin-top: 4em; padding-top: 2em; border-top: 1px solid var(--paper-line); scroll-margin-top: 72px; }
.end { margin: 0 0 1.5em; font: 600 var(--fs-xs) / 1 var(--font); letter-spacing: 0.12em; text-transform: uppercase; color: var(--paper-muted); }
.hls { display: grid; gap: 1.5em; list-style: none; margin: 0 0 3em; padding: 0; }
.hls li { padding-left: var(--s4); box-shadow: inset 3px 0 0 var(--paper-mark-edge); }
.hls blockquote { margin: 0; font-style: italic; line-height: 1.6; }
.mark { color: inherit; text-decoration: none; }
.mark:hover { text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
.credit { margin: 4em 0 0; font: 400 var(--fs-md) / 1.5 var(--font); color: var(--paper-muted); }
/* The switch: a checkbox out of sight, and its label, the button you see, bottom right. */
.theme { position: fixed; width: 1px; height: 1px; margin: 0; opacity: 0; pointer-events: none; }
.toggle { position: fixed; right: var(--s4); bottom: var(--s4); z-index: 3; display: grid; place-items: center; width: 36px; height: 36px;
  border: 1px solid var(--line-strong); border-radius: 50%%; background: var(--paper); color: var(--ink-2); cursor: pointer; }
.toggle:hover { color: var(--paper-ink); }
.theme:focus-visible ~ .toggle { outline: 2px solid var(--accent); outline-offset: 2px; }
.toggle svg { width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.moon { display: var(--moon); }
.sun { display: var(--sun); }
@supports not selector(:has(*)) { .toggle { display: none; } }
@media print { body::before, body::after, .bar, .toggle { display: none; } }
""" % {"light": LIGHT, "dark": DARK}

# The serif, from the SPA's own copies (its build names them by their hash), as the Reader loads it: web/src/mockups/fonts.ts.
FONTS = (("normal", 400), ("italic", 400), ("normal", 500), ("normal", 600))
_FONT_FILE = re.compile(r"[\w-]+\.woff2")  # a name that goes into url() as it is


@functools.cache
def stylesheet_text(static_dir: Path | None) -> str:
    """CSS, after the serif's faces where the built SPA has them (without, the page falls back to the system's serif)."""
    faces = []
    for style, weight in FONTS:
        found = sorted(f for f in (static_dir / "assets").glob(f"eb-garamond-latin-{weight}-{style}-*.woff2")
                       if _FONT_FILE.fullmatch(f.name)) if static_dir else []
        if found:
            faces.append(f'@font-face {{ font-family: "EB Garamond"; font-style: {style}; font-weight: {weight}; font-display: swap;'
                         f' src: url(/assets/{found[0].name}) format("woff2"); }}\n')
    return "".join(faces) + CSS


@functools.cache
def stylesheet_version(static_dir: Path | None) -> str:
    """A hash of the stylesheet (cached with it: a test that changes CSS clears both)."""
    return _sha256(stylesheet_text(static_dir))[:12]


def stylesheet_url(static_dir: Path | None) -> str:
    """Where the pages link their stylesheet: by its hash, so a browser or Cloudflare that keeps the last one (an hour,
    or Cloudflare's 4 h) takes the new one when it changes. The page itself is never kept: it would show new markup
    with old styles. Assumes Cloudflare keys its cache on the query string (its default); check-live.sh verifies it."""
    return f"/s/share.css?v={stylesheet_version(static_dir)}"


def byline(author: str | None, site: str | None) -> str:
    """Who wrote it and where, said once, as the Reader's `byline` (web/src/lib/reading.ts) says it: a site the author
    already names, in whole words, is left out."""
    author, site = (author or "").strip(), (site or "").strip()
    if author and site and f" {site.lower()} " in f" {author.lower()} ":
        return author
    return " · ".join(v for v in (author, site) if v)


def render(fields: dict, stylesheet: str) -> str:
    """The page. staff-engineer: the passages are marked on every view, about 0.2 s for a text at MAX_HTML and nothing
    for a usual one; PER_LINK bounds what one link can cost. Upgrade path: keep the marked text per link and passages."""
    places = {}
    for p in fields["passages"]:  # the same passage twice (an import may hold it) is marked, and anchored, once
        places.setdefault(p, fields["anchored"].get(p) or anchor(p))
    text, placed = with_marks(fields["html"], places) if fields["html"] else ("", set())
    seen: set[str] = set()
    quotes = []
    for p in fields["passages"]:  # a passage in the text links to it; one the text doesn't have takes the anchor here
        place = fields["anchored"].get(p) or anchor(p)
        if place in placed:
            quotes.append(f'<li><blockquote><a class="mark" href="#{place}">{_e(p)}</a></blockquote></li>')
        else:
            quotes.append(f'<li><blockquote id="{place}">{_e(p)}</blockquote></li>' if place not in seen else f"<li><blockquote>{_e(p)}</blockquote></li>")
        seen.add(place)
    n = len(quotes)
    meta = [_e(v) for v in (byline(fields["author"], fields["site_name"]), fields["reading_minutes"] and f"{fields['reading_minutes']} min") if v]
    if fields["original_url"]:
        meta.append(f'<a href="{_e(fields["original_url"])}" rel="noopener noreferrer">Read the original</a>')
    if n:
        meta.append(f'<a href="#highlights">{n} highlight{"" if n == 1 else "s"}</a>')
    return PAGE.format(
        stylesheet=_e(stylesheet),
        title=_e(fields["title"] or "Untitled"),
        meta=f'<p class="meta">{" · ".join(meta)}</p>' if meta else "",
        text=text or "<p>There’s no text to show for this one.</p>",
        passages=f'<footer id="highlights">\n<h2 class="end">Highlighted</h2>\n<ul class="hls">\n{chr(10).join(quotes)}\n</ul>\n</footer>\n' if n else "",
    )


def _gone(request: Request) -> Response:
    css = stylesheet_url(request.app.state.settings.static_dir)
    return Response(GONE.format(stylesheet=_e(css)), status_code=404, media_type="text/html; charset=utf-8", headers=HEADERS)


def _busy() -> Response:
    return Response("Too many requests; try again in a minute.\n", status_code=429, media_type="text/plain; charset=utf-8",
                    headers=HEADERS | {"Retry-After": "60"})


# --- HTTP: the public page (no session) -------------------------------------------------------------------------------

Conn = Annotated[sqlite3.Connection, Depends(get_db)]

# Mounted before the SPA, which would otherwise answer any unknown GET with index.html and 200.
public_router = APIRouter()


@public_router.get("/s/share.css", include_in_schema=False)
def stylesheet(request: Request) -> Response:
    """The stylesheet, kept for an hour only under its own hash: asked for by another (an old process answering a new
    page during a deploy, or the other way round) it's sent, but not to be kept under that address."""
    static_dir = request.app.state.settings.static_dir
    kept = request.query_params.get("v") in (None, stylesheet_version(static_dir))
    return Response(stylesheet_text(static_dir), media_type="text/css; charset=utf-8",
                    headers=HEADERS | ({"Cache-Control": "public, max-age=3600"} if kept else {}))


@public_router.get("/s/{token}", include_in_schema=False)
def shared(request: Request, conn: Conn, token: str) -> Response:
    limits: Limits = request.app.state.share_limits
    if not limits.address.hit(client(request)):
        return _busy()
    link = live(conn, token)
    if link is None:
        return _gone(request)
    if not limits.link.hit(str(link["id"])):
        return _busy()
    images = request.app.state.reading_images
    fields = page(conn, link, token, lambda key: images.path(key).is_file())
    if fields is None:
        return _gone(request)
    _counted(conn, link)
    css = stylesheet_url(request.app.state.settings.static_dir)
    return Response(render(fields, css), media_type="text/html; charset=utf-8", headers=HEADERS)


@public_router.get("/s/{token}/i/{key}", include_in_schema=False)
def shared_image(request: Request, conn: Conn, token: str, key: str) -> Response:
    """One of the shared article's or note's images, from loam's copy (loam.reading_images): only an image the link's
    copy of the text has, and never fetched now."""
    limits: Limits = request.app.state.share_limits
    who = client(request)
    if limits.address.full(who):  # before the lookup, so a refusal says nothing about the token
        return _busy()
    link = live(conn, token)
    if link is None:
        limits.address.hit(who)
        return _gone(request)
    if not limits.images.hit(who):
        return _busy()
    # The keys the link's copy has, kept with it: no text is read or parsed here.
    image = request.app.state.reading_images.cached(key) if shown(conn, link, key) else None
    if image is None:
        return _gone(request)
    path, kind = image
    return FileResponse(path, media_type=kind, headers=HEADERS | {"Content-Disposition": "inline"})


@public_router.api_route("/s", methods=_METHODS, include_in_schema=False)
@public_router.api_route("/s/{path:path}", methods=_METHODS, include_in_schema=False)
def elsewhere(request: Request, path: str = "") -> Response:
    """Anything else under /s/ (another method, another path): the same 404, counted as a guess."""
    if not request.app.state.share_limits.address.hit(client(request)):
        return _busy()
    return _gone(request)


# --- HTTP: yours (/ui/api) --------------------------------------------------------------------------------------------

owner_router = APIRouter()


class ShareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    highlight_id: Annotated[str | None, Field(pattern=r"^[0-9a-z]{20,40}$")] = None


class NoteShareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Annotated[str, Field(min_length=1, max_length=1000)]
    etag: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]  # the version the app rendered
    html: Annotated[str, Field(max_length=MAX_HTML)]  # the note as the app renders it to share (web/src/lib/knowledge.ts shareHtml)


def to_json(row: sqlite3.Row) -> dict:
    """A link as Settings lists it: to an article (its document) or to a note (its vault and `note_path`, yours to open)."""
    to = ({"kind": "note", "vault_id": row["integration_id"], "note_path": row["remote_key"]} if row["item_type"] == "note"
          else {"kind": "article", "document_id": row["remote_key"][4:]})
    return {"id": row["id"]} | to | {"title": row["title"], "created_at": row["created_at"], "expires_at": row["expires_at"],
                                     "views": row["views"], "last_viewed_at": row["last_viewed_at"]}


@owner_router.post("/reading/documents/{doc_id}/shares", status_code=201, dependencies=[Depends(reading.require_reading)])
def post_share(conn: Conn, request: Request, doc_id: reading.ReaderId, body: ShareIn) -> dict:
    """A new link to the document, or to the same page at one of its highlights. `path` is the link, shown this once.
    The link keeps its own copy of the text, so archiving the article later doesn't end the link; its
    images are fetched in the background. A book has no text to share: 422."""
    doc = reading.document_row(conn, doc_id)
    reading.refuse_book(doc, "A book has no text to share: sharing one isn't there yet")
    at = None
    if body.highlight_id:
        h = highlights.highlight_row(conn, body.highlight_id)
        data = store._loads(h["data_json"], {})
        if data.get("parent_id") != doc_id:
            raise NotFound("No such highlight in this document")
        at = (body.highlight_id, anchor(data.get("content") or ""))
    markup = store._loads(reading.text_row(conn, doc)["data_json"], {}).get("html") or ""
    row, token = create(conn, doc, markup, at)
    images = request.app.state.reading_images
    for key, url in image_urls(markup).items():  # the page shows those loam holds
        asyncio.run_coroutine_threadsafe(images.get(key, url), request.app.state.loop)
    return to_json(row) | {"path": f"/s/{token}{f'#{at[1]}' if at else ''}"}


@owner_router.post("/vaults/{vault_id}/shares", status_code=201)
def post_note_share(conn: Conn, request: Request, vault_id: int, body: NoteShareIn) -> dict:
    """A new link to one note, of a vault you may write or only read: `html` is the note at `etag` as the app
    renders it to share, sanitised here (sanitize_note), the vault's images in it copied and any other left out. `path`
    is the link, shown this once. 404 for a note hidden from agents (or none), or #private (saying so); 422 for a
    vault switched off (its page would answer 404), markup too complex to sanitise (`too_complex`, ADR 0027), and a note
    whose frontmatter doesn't read (`frontmatter`: it would be shared as its text); 412 when the note changed since
    `etag`."""
    acc = notes.access(conn, request, vault_id)
    item = conn.execute(f"SELECT id, title, etag, {notes.MARKED} AS private FROM item WHERE source_id = ? AND item_type = 'note'"
                        " AND remote_key = ?", (acc.source["id"], body.path)).fetchone()
    if item is None or notes.hidden(acc, body.path):  # a note in a hidden path is never an item: the two are one answer
        raise NotFound("No such note, or one hidden from agents: only a note agents may see can be shared")
    if item["private"]:  # yours to know, so it says why
        raise NotFound("This note is #private: only a note agents may see can be shared. Take #private off it to share it")
    if not acc.vault["enabled"]:
        raise ApiError(422, "vault_off", "This vault is switched off: switch it on in Settings → Sources to share its notes")
    if too_complex(body.html):
        raise ApiError(422, "too_complex", "This note is too complex to share safely")
    if item["etag"] != body.etag:
        raise ApiError(412, "stale", "The note changed since you opened it: open it again, then share it")
    if not notes.readable_whole(request, acc, body.etag):
        raise ApiError(422, "frontmatter", "Fix its frontmatter first: it would be shared as text (or the note is over 2 MB)")
    images, paths = request.app.state.reading_images, {}
    files = f"/ui/api/vaults/{acc.id}/files/"

    @functools.cache
    def copied(src: str) -> str | None:
        """The vault's image at `src`, kept in loam's copies as an article's are (ADR 0013), by its blob: its address
        in the copy. None for any other image, and for one that couldn't be kept: the page leaves it out."""
        if (found := notes.embedded(request, acc, src)) is None:
            return None
        path, sha, data = found
        try:
            if images.cached(key := image_key(VAULT_IMAGE + sha)) is None:
                images.keep(key, data)
        except OSError as exc:  # a full disk, shared with the database
            log.warning("Share link: a note's image not kept: %s", exc)
            return None
        paths[key] = path
        return VAULT_IMAGE + sha

    clean = sanitize_note(body.html, lambda src: src.startswith(files))
    if too_deep(clean):  # every view sanitises it again: bounded here, to milliseconds
        raise ApiError(422, "too_complex", "This note is too complex to share safely: its markup nests too deep")
    # Kept as it's shown: no relative link, and only the images copied (the page does both again).
    copy = with_links(with_srcs(clean, copied), None)
    row, token = create_note(conn, item, copy, paths)
    return to_json(row) | {"path": f"/s/{token}"}


@owner_router.get("/shares")
def get_shares(conn: Conn) -> dict:
    return {"shares": [to_json(r) for r in live_links(conn)]}


@owner_router.delete("/shares/{link_id}", status_code=204)
def delete_share(conn: Conn, link_id: int) -> Response:
    revoke(conn, link_id)
    return Response(status_code=204)


@owner_router.delete("/shares", status_code=204)
def delete_shares(conn: Conn) -> Response:
    revoke(conn)
    return Response(status_code=204)
