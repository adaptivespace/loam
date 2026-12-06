"""Feeds (ADR 0029): RSS and Atom feeds you subscribe to in the Reader's Sources, as a way into loam's own
library. They're the sources of one `reader-feeds` integration (loam.integrations.reader_feeds: reading a feed), never
listed in Settings → Sources and never a channel; the engine schedules it like any source and hands its run to `run`.

A feed is a source: its address is its `remote_id`, its name yours to change, on or off its `visible`, its conditional
GET's validators (ETag, Last-Modified) its `http_validator`, and the rest of its state its `cursor` (FeedState: health,
the last error, failures, when it was fetched and is next due, how many documents it brought in).

A run, under the integration's run lock, fetches each feed that's on and due, oldest due first, within RUN_BUDGET:
- **Politely:** through the Reader images' fetch (loam.reading_images.fetch_public: http(s) on 80/443, public addresses
  as resolved, redirects checked, no cookies, loam's own User-Agent, size and time caps), as a conditional GET. A feed
  is due hourly while it posts within two days, every 4 hours within two weeks, else twice a day (`period`). A failure
  backs off (an hour, doubling, at most a day) and waits at least what a 429 or 503's Retry-After asked; an address
  loam doesn't fetch (Refused) stops the feed until you switch it off and on, or remove it.
- **Each new entry becomes a document** (loam.reading.add_document, category `rss`), oldest first, with its title,
  author, time and link, saved when it came in (on subscribing, at its time where it says one, never later than now), the feed's name as its site, and its full content when the feed carries it; else the linked
  page's main text, read as Save reads one (loam.reader_save.fetch_page), else its summary. An entry is known by its
  feed and its guid or Atom id, else its link (`reader_feed_entry`): a second fetch, a changed entry or a document you
  deleted makes no other, and nor does one whose link is a document in the library already (a page you saved, a feed
  followed again). **On subscribing, only the latest 10 come in;** the older ones are noted as seen.
- **One feed's failure is its own:** whatever goes wrong with one feed fails it and backs it off; the run goes on.

Everything a feed says is its author's: data in the library like any document's, read by agents only through `reading`.
Nothing here makes an inbox item, a run or a mention, and no agent can add, change or remove a feed (/ui/api only).
"""

import asyncio
import json
import logging
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, ParseError, SubElement, tostring

import defusedxml.ElementTree as safe_xml
from defusedxml import DefusedXmlException
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from loam import db, reader_save, reading, reading_images
from loam.errors import NotFound
from loam.http import ApiError, get_db
from loam.integrations import core, engine, html, store
from loam.integrations import reader_feeds as kind
from loam.integrations.html import html_text, too_complex
from loam.secrets import scrub

log = logging.getLogger("loam")

KIND = kind.ReaderFeeds.name
NAME = "Reader feeds"
CATEGORY = "rss"
FIRST = 10  # entries that come in when you subscribe: the latest; the older ones are noted as seen
RUN_BUDGET = 60.0  # seconds of fetching per run; the scheduler gives a run 120 s
FEED_BYTES = 5 * 1024 * 1024
ACCEPT = "application/rss+xml, application/atom+xml, application/rdf+xml;q=0.9, application/xml;q=0.8, text/xml;q=0.8, text/html;q=0.5, */*;q=0.1"
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
FEEDS_MAX = 1000
OPML_MAX = 2_000_000  # characters of an OPML file


@dataclass
class FeedState:
    """A feed's state between fetches, kept as its source's cursor (JSON). `attention`: an address loam doesn't fetch;
    no fetch until you switch it off and on. A key it no longer has (`waiting`) is ignored."""

    health: str = "new"  # new | ok | failing | needs_attention
    error: str | None = None
    failures: int = 0
    attention: bool = False
    fetched_at: str | None = None  # the last fetch, whatever it gave
    ok_at: str | None = None  # the last that worked
    next_at: str | None = None  # None: due now
    documents: int = 0  # documents it brought in
    every: int = 3600  # seconds between fetches, as its entries last said (period): a 304 keeps it
    site: str | None = None
    # Its backfill done: its first fetch with entries handled them all. Kept, not inferred, so a first fetch cut
    # short (the run's budget, a cancel, a crash) goes on as one. None: a feed from an earlier version, done once it has any.
    backfilled: bool | None = None

    @classmethod
    def of(cls, source: sqlite3.Row) -> "FeedState":
        raw = store._loads(source["cursor"], {})
        return cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__}) if isinstance(raw, dict) else cls()


def _save(conn: sqlite3.Connection, source_id: int, state: FeedState, validator: dict | None = None, now: datetime | None = None) -> None:
    sets = {"cursor": json.dumps(asdict(state))} | ({"http_validator": json.dumps(validator)} if validator is not None else {}) \
        | ({"last_synced_at": store.now_iso(now)} if now else {})
    with db.write(conn):
        conn.execute(f"UPDATE integration_source SET {', '.join(f'{c} = ?' for c in sets)} WHERE id = ?", (*sets.values(), source_id))


def period(entries: tuple[kind.Entry, ...], now: datetime) -> timedelta:
    """How long until a feed is due again: hourly while it posts within two days (or says no times), every 4 hours
    within two weeks, else twice a day."""
    newest = max((e.published for e in entries if e.published), default=None)
    if newest is None or now - newest < 2 * DAY:
        return HOUR
    return 4 * HOUR if now - newest < 14 * DAY else 12 * HOUR


def backoff(failures: int, wait: float | None) -> timedelta:
    """After the n-th failure in a row: an hour, doubling, at most a day; at least what the feed asked (Retry-After)."""
    return max(min(HOUR * 2 ** min(max(failures - 1, 0), 5), DAY), timedelta(seconds=core.wait_s(wait) or 0))


def _row(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM integration WHERE kind = ?", (KIND,)).fetchone()


def _web(env: engine.Env) -> dict:
    return {"transport": env.web_transport, "resolve": env.web_resolve or reading_images.system_resolve}


async def _fetch(env: engine.Env, url: str, headers: dict[str, str] | None = None) -> reading_images.Page:
    return await reading_images.fetch_public(url, accept=ACCEPT, max_bytes=FEED_BYTES, headers=headers, **_web(env))


# --- a run --------------------------------------------------------------------------------------------------------------


class _Run:
    def __init__(self, conn: sqlite3.Connection, integration_id: int, env: engine.Env, cancelled: threading.Event):
        self.conn, self.id, self.env, self.cancelled = conn, integration_id, env, cancelled
        self.counts = {"imported": 0, "failed": 0}
        self.said: list[str] = []
        self.behind = False

    def go(self) -> bool:
        """The run; False when it was cancelled (timed out) before it could finish."""
        now = self.env.now()
        due = []
        for s in store.list_sources(self.conn, self.id, visible_only=True):
            st = FeedState.of(s)
            if not st.attention and (st.next_at is None or st.next_at <= store.now_iso(now)):
                due.append((st.next_at or "", s["id"], s, st))
        if not due:
            return True
        due.sort(key=lambda d: (d[0], d[1]))
        deadline, started = time.monotonic() + RUN_BUDGET, False
        for _, _, source, st in due:
            if started and time.monotonic() > deadline:
                self.behind = True
                break
            started = True
            try:  # one feed's bug fails that feed, never the ones after it: it backs off like any failure
                self._feed(source, st, deadline)
            except Exception as exc:
                log.exception("Reader feed %s (%s)", source["id"], source["name"])
                self._failed(source, st, engine._classify(exc)[0])
            if self.cancelled.is_set():
                return False
        return True

    def _failed(self, source: sqlite3.Row, st: FeedState, why: str, *, attention: bool = False, wait: float | None = None) -> None:
        now = self.env.now()
        st.failures += 1
        st.error, st.fetched_at = scrub(why), store.now_iso(now)
        st.health, st.attention = ("needs_attention", True) if attention else ("failing", False)
        st.next_at = None if attention else store.now_iso(now + backoff(st.failures, wait))
        _save(self.conn, source["id"], st)
        self.counts["failed"] += 1
        self.said.append(f"{source['name']}: {st.error}")

    def _feed(self, source: sqlite3.Row, st: FeedState, deadline: float) -> None:
        url = source["remote_id"]
        validator = store._loads(source["http_validator"], {}) or {}
        headers = ({"If-None-Match": validator["etag"]} if validator.get("etag") else {}) \
            | ({"If-Modified-Since": validator["last_modified"]} if validator.get("last_modified") else {})
        try:
            got = asyncio.run(_fetch(self.env, url, headers))
            feed = kind.parse(got.body, got.url) if got.status == 200 else None
        except reading_images.Refused as exc:
            return self._failed(source, st, f"loam doesn't fetch it: {exc}", attention=True)
        except reading_images.Failed as exc:
            return self._failed(source, st, str(exc), wait=exc.retry_after)
        except kind.NotAFeed as exc:
            return self._failed(source, st, str(exc))
        now = self.env.now()
        st.fetched_at = st.ok_at = store.now_iso(now)
        st.health, st.error, st.failures = "ok", None, 0
        if feed is None:  # 304: nothing changed
            st.next_at = store.now_iso(now + timedelta(seconds=st.every))
            _save(self.conn, source["id"], st, now=now)
            return
        done = self._entries(source, st, feed, deadline)
        st.site = feed.site
        st.every = int(period(feed.entries, now).total_seconds())
        st.next_at = store.now_iso(now if not done else now + timedelta(seconds=st.every))
        if not done:
            self.behind = True
        if self.cancelled.is_set():  # the scheduler gave up on this run: it writes nothing more (its entries so far are in)
            return
        if source["name"] == url and feed.title:  # added from OPML without a title: the feed's own
            with db.write(self.conn):
                self.conn.execute("UPDATE integration_source SET name = ? WHERE id = ? AND name = remote_id", (feed.title[:200], source["id"]))
        keep = {"etag": got.headers.get("etag"), "last_modified": got.headers.get("last-modified")} if done else validator
        _save(self.conn, source["id"], st, {k: v for k, v in keep.items() if v}, now)

    def _entries(self, source: sqlite3.Row, st: FeedState, feed: kind.Feed, deadline: float) -> bool:
        """Its new entries into the library, oldest first; True when every one was handled in this run."""
        seen = {r[0] for r in self.conn.execute("SELECT entry FROM reader_feed_entry WHERE source_id = ?", (source["id"],))}
        fresh = list({e.key: e for e in reversed(feed.entries) if e.key not in seen}.values())[::-1]  # once each, in the feed's order
        skipped: list[kind.Entry] = []
        # Subscribing (its backfill, until a fetch with entries handled them all): the latest FIRST, by their time where they
        # say one, else the feed's order; each saved at its time (as if followed all along). Later, a new post is
        # saved when it came in, so none published just before a briefing and fetched after it misses the briefings.
        if st.backfilled is None:
            st.backfilled = bool(seen) or st.documents > 0
        subscribing = not st.backfilled
        if subscribing:
            newest = sorted(fresh, key=lambda e: e.published.timestamp() if e.published else float("-inf"), reverse=True) \
                if all(e.published for e in fresh) else fresh
            take = {e.key for e in newest[:FIRST]}
            skipped = [e for e in fresh if e.key not in take]
            fresh = [e for e in fresh if e.key in take]
        if skipped:
            with db.write(self.conn):
                self.conn.executemany("INSERT OR IGNORE INTO reader_feed_entry (source_id, entry, document_id, at) VALUES (?, ?, NULL, ?)",
                                      [(source["id"], e.key, store.now_iso(self.env.now())) for e in skipped])
        ordered = sorted(fresh, key=lambda e: e.published.timestamp() if e.published else 0) if all(e.published for e in fresh) else fresh[::-1]
        for n, entry in enumerate(ordered):
            if n and time.monotonic() > deadline:
                return False
            if self.cancelled.is_set():
                return False
            text, summary = self._text(entry)
            with db.write(self.conn):
                if self.conn.execute("SELECT 1 FROM reader_feed_entry WHERE source_id = ? AND entry = ?", (source["id"], entry.key)).fetchone():
                    continue
                if entry.link and (have := reader_save.saved(self.conn, [entry.link], not_feed=source["id"])):  # a feed followed again, a page you saved
                    self.conn.execute("INSERT INTO reader_feed_entry (source_id, entry, document_id, at) VALUES (?, ?, ?, ?)",
                                      (source["id"], entry.key, have, store.now_iso(self.env.now())))
                    continue
                now = self.env.now()
                doc_id = reading.add_document(self.conn, now, saved_at=min(entry.published, now) if subscribing and entry.published else None,
                                              title=entry.title or entry.link or source["name"], html=text,
                                              author=entry.author, site_name=source["name"], url=entry.link, category=CATEGORY,
                                              summary=summary, published_date=entry.published.isoformat() if entry.published else None,
                                              feed_id=source["id"])
                self.conn.execute("INSERT INTO reader_feed_entry (source_id, entry, document_id, at) VALUES (?, ?, ?, ?)",
                                  (source["id"], entry.key, doc_id, store.now_iso(self.env.now())))
            st.documents += 1
            self.counts["imported"] += 1
        if subscribing and feed.entries:  # a feed with no entries yet backfills on a later fetch
            st.backfilled = True
        return True

    def _text(self, entry: kind.Entry) -> tuple[str, str]:
        """(its text as HTML, its summary as plain text): the feed's full content; else the linked page's main text;
        else the feed's summary. Markup too complex to read safely is left out (html.too_complex)."""
        summary = "" if too_complex(entry.summary) else entry.summary
        brief = html_text(html.sanitize(summary))[:2000] if summary else ""
        if entry.content and not too_complex(entry.content):
            return entry.content, brief
        if entry.link:
            try:
                page = asyncio.run(reader_save.fetch_page(self.env, entry.link))
                if page.html:
                    return page.html, brief
            except (reading_images.Refused, reading_images.Failed):
                pass  # its summary will do
        return summary, ""


def run(env: engine.Env, integration_id: int, trigger: str, cancelled: threading.Event | None = None) -> engine.RunResult | None:
    """One run of the feeds (engine.run_integration hands it here). None when it was cancelled (timed out) mid-way."""
    cancelled = cancelled or threading.Event()
    with closing(env.connect()) as conn:
        try:
            store.get_integration(conn, integration_id)
        except NotFound:
            return None
        work = _Run(conn, integration_id, env, cancelled)
        error = None
        try:
            if not work.go():
                return None
        except Exception as exc:  # a bug in one run: logged, and the next run tries again
            error, _ = engine._classify(exc)
            log.exception("Reader feeds %s: %s", integration_id, error)
        counts = work.counts
        if error:
            outcome, message = "error", scrub(error)
        else:
            done = [f"{counts['imported']} imported"] if counts["imported"] else []
            outcome = "warning" if counts["failed"] else "ok"
            message = scrub("; ".join(done + work.said)) or None
        if message:  # a run that found nothing to do says nothing: the log isn't filled every quarter of an hour
            store.add_log(conn, integration_id, trigger=trigger, action="sync", outcome=outcome, counts=counts, message=message,
                          at=store.now_iso(env.now()))
        store.record_run(conn, integration_id, outcome=outcome, error=message if error else None, attention=False, now=env.now(),
                         soon=work.behind, timezone=env.settings.timezone)
        return engine.RunResult(outcome, message, counts, {}, False)


# --- adding a feed: by its address, or a site's ---------------------------------------------------------------------------


async def find(env: engine.Env, url: str) -> tuple[str, kind.Feed] | list[dict]:
    """The feed at `url`, or the one a page there links to (`<link rel="alternate">`): (its address, the feed). The
    feeds to choose from when the page links to several. NotAFeed when there's none."""
    got = await _fetch(env, url)
    kind_ = got.headers.get("content-type", "").split(";")[0].strip().lower()
    head = got.body[:1024].lstrip().lower()
    if kind_ in reader_save.HTML_TYPES or head.startswith((b"<!doctype html", b"<html")):
        markup = reader_save._decode(got)
        if too_complex(markup):
            raise kind.NotAFeed("that page is too complex to read safely")
        linked = html.feeds_of(markup, got.url)
        if not linked:
            raise kind.NotAFeed("that page names no RSS or Atom feed; give the feed's own address")
        if len(linked) > 1:
            return [{"url": u, "title": t} for u, t in linked]
        got = await _fetch(env, linked[0][0])
    return got.url, kind.parse(got.body, got.url)


def _integration(conn: sqlite3.Connection) -> sqlite3.Row:
    g = _row(conn)
    if g is None:
        g = store.create_integration(conn, kind=KIND, name=NAME, permission="read", default_tags=[], config={}, secret_refs={})
        g = store.update_integration(conn, g["id"], {"enabled": True})
    return g


def _known(conn: sqlite3.Connection, url: str) -> sqlite3.Row | None:
    return conn.execute("SELECT s.* FROM integration_source s JOIN integration g ON g.id = s.integration_id WHERE g.kind = ? AND s.remote_id = ?",
                        (KIND, url)).fetchone()


def _add(conn: sqlite3.Connection, url: str, name: str) -> sqlite3.Row:
    """A new feed, due at once; inside the caller's write."""
    g = _integration(conn)
    if conn.execute("SELECT COUNT(*) FROM integration_source WHERE integration_id = ?", (g["id"],)).fetchone()[0] >= FEEDS_MAX:
        raise ApiError(422, "too_many", f"loam follows at most {FEEDS_MAX} feeds")
    cur = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name, visible, cursor) VALUES (?, ?, ?, 1, ?)",
                       (g["id"], url, (name or url)[:200], json.dumps(asdict(FeedState(backfilled=False)))))
    return conn.execute("SELECT * FROM integration_source WHERE id = ?", (cur.lastrowid,)).fetchone()


# --- HTTP: the Reader's Sources (/ui/api only: yours alone) -----------------------------------------------------------

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Url = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FeedIn(_Body):
    url: Url


class FeedPatch(_Body):
    name: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] = None
    enabled: bool | None = None


class OpmlIn(_Body):
    opml: Annotated[str, StringConstraints(min_length=1, max_length=OPML_MAX)]


def feed_json(conn: sqlite3.Connection, s: sqlite3.Row) -> dict:
    st = FeedState.of(s)
    return {"id": s["id"], "url": s["remote_id"], "name": s["name"], "enabled": bool(s["visible"]), "health": st.health, "error": st.error,
            "fetched_at": st.fetched_at, "ok_at": st.ok_at, "next_at": st.next_at, "documents": st.documents, "site": st.site}


def _feeds(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    g = _row(conn)
    return store.list_sources(conn, g["id"]) if g else []


def _found(conn: sqlite3.Connection, feed_id: int) -> sqlite3.Row:
    s = next((s for s in _feeds(conn) if s["id"] == feed_id), None)
    if s is None:
        raise NotFound("No such feed")
    return s


def _start(request: Request, integration_id: int) -> bool:
    return request.app.state.scheduler.spawn_from_thread(request.app.state.loop, integration_id, "manual")


@owner_router.get("/reading/feeds")
def get_feeds(conn: Conn) -> dict:
    """Your feeds, by name."""
    return {"feeds": [feed_json(conn, s) for s in sorted(_feeds(conn), key=lambda s: (s["name"].casefold(), s["id"]))]}


@owner_router.post("/reading/feeds")
def add_feed(conn: Conn, request: Request, response: Response, body: FeedIn) -> dict:
    """Follow a feed, by its address or a site's: 201 with the feed, its first fetch started at once, in the background
    (its latest 10 entries come in; the feed's `health` is `new` till it's done); 200 with `choose` when the site links
    to several feeds (post again with one); 409 when you follow it already; 422 when there's no feed there or loam
    doesn't fetch the address; 502 when it couldn't be fetched now."""
    url = reader_save.address(body.url)
    if _known(conn, url):
        raise ApiError(409, "known", "You follow this feed already")
    try:
        found = asyncio.run(find(request.app.state.integrations, url))
    except reading_images.Refused as exc:
        raise ApiError(422, "refused", f"loam doesn't fetch that: {exc}") from None
    except reading_images.Failed as exc:
        raise ApiError(502, "unreachable", f"loam couldn't fetch that: {exc}") from None
    except kind.NotAFeed as exc:
        raise ApiError(422, "not_a_feed", f"No feed there: {exc}") from None
    if isinstance(found, list):
        return {"choose": found}
    feed_url, feed = found
    with db.write(conn):
        if _known(conn, feed_url):
            raise ApiError(409, "known", "You follow this feed already")
        source = _add(conn, feed_url, feed.title or (urlsplit(feed_url).hostname or feed_url))
    _start(request, source["integration_id"])  # its first fetch, at once in the background (busy: the next tick)
    response.status_code = 201
    return feed_json(conn, conn.execute("SELECT * FROM integration_source WHERE id = ?", (source["id"],)).fetchone())


@owner_router.patch("/reading/feeds/{feed_id}")
def patch_feed(conn: Conn, request: Request, feed_id: int, body: FeedPatch) -> dict:
    """Rename a feed, or switch it off or on. Switched on, it's due at once, and one that needed you is tried again."""
    s = _found(conn, feed_id)
    with db.write(conn):
        if body.name is not None:
            conn.execute("UPDATE integration_source SET name = ? WHERE id = ?", (body.name, s["id"]))
        if body.enabled is not None:
            conn.execute("UPDATE integration_source SET visible = ? WHERE id = ?", (int(body.enabled), s["id"]))
            if body.enabled and not s["visible"]:
                st = FeedState.of(s)
                st.attention, st.next_at = False, None
                _save(conn, s["id"], st)
    if body.enabled and not s["visible"]:
        _start(request, s["integration_id"])
    return feed_json(conn, _found(conn, feed_id))


@owner_router.delete("/reading/feeds/{feed_id}", status_code=204)
def delete_feed(conn: Conn, request: Request, feed_id: int) -> Response:
    """Stop following a feed. Its documents stay in the library."""
    s = _found(conn, feed_id)
    with request.app.state.scheduler.holding(s["integration_id"], place="Reader's feeds"):
        with db.write(conn):
            conn.execute("DELETE FROM integration_source WHERE id = ?", (s["id"],))
    return Response(status_code=204)


@owner_router.get("/reading/feeds/opml")
def export_opml(conn: Conn) -> Response:
    """Your feeds as OPML 2.0, which other readers import."""
    root = Element("opml", version="2.0")
    SubElement(SubElement(root, "head"), "title").text = "loam feeds"
    body = SubElement(root, "body")
    for s in sorted(_feeds(conn), key=lambda s: (s["name"].casefold(), s["id"])):
        attrs = {"type": "rss", "text": s["name"], "title": s["name"], "xmlUrl": s["remote_id"]}
        if site := FeedState.of(s).site:
            attrs["htmlUrl"] = site
        SubElement(body, "outline", attrs)
    return Response(b'<?xml version="1.0" encoding="UTF-8"?>\n' + tostring(root, encoding="utf-8"), media_type="text/x-opml",
                    headers={"Content-Disposition": 'attachment; filename="loam-feeds.opml"'})


@owner_router.post("/reading/feeds/opml")
def import_opml(conn: Conn, request: Request, body: OpmlIn) -> dict:
    """Follow every feed an OPML file lists (most feed readers export one): `added`, `known` (followed
    already) and `refused` (not an http(s) address), each by address. They're fetched in the next run, each with its
    latest 10 entries."""
    try:
        root = safe_xml.fromstring(body.opml.encode())
    except (ParseError, DefusedXmlException, ValueError):
        raise ApiError(422, "not_opml", "That isn't an OPML file loam can read") from None
    if root.tag != "opml":
        raise ApiError(422, "not_opml", "That isn't an OPML file loam can read")
    added, known, refused = [], [], []
    with db.write(conn):
        for outline in root.iter("outline"):
            url = (outline.get("xmlUrl") or "").strip()
            if not url:
                continue  # a folder
            name = " ".join((outline.get("title") or outline.get("text") or "").split())
            if html.absolute(url, url) != url:
                refused.append(url[:2000])
            elif _known(conn, url) or url in added:
                known.append(url)
            else:
                _add(conn, url, name or url)
                added.append(url)
    if added:
        _start(request, _row(conn)["id"])
    return {"added": added, "known": known, "refused": refused}
