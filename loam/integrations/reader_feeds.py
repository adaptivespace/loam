"""The `reader-feeds` kind (ADR 0029): RSS and Atom feeds you subscribe to, as a way into loam's own library.
Each feed is a source of the one `reader-feeds` integration, as a calendar is a source of its account (ADR 0003). This
module reads a feed; what a run does with it, and when, is loam.reader_feeds's.

**Never a channel, never in Settings → Sources.** The kind has no `channel`, `send` or `fetch_body`, and is set in
the Reader's Sources (`page`): nothing can grant it to an agent, and nothing it brings wakes anyone. It stores no items of its
own: what it brings is the library's documents.

**A feed is someone else's XML.** It's parsed by defusedxml's ElementTree, which refuses entity declarations (an XML
bomb), external entities and external DTDs before any is expanded or fetched, over at most MAX_BYTES of a feed (the
fetch's cap). RSS 2.0 (and 0.9x), RSS 1.0 (RDF) and Atom 1.0 are read, with the content module (`content:encoded`) and
Dublin Core (`dc:creator`, `dc:date`); nothing else. Text is kept as HTML, which the library sanitises like every way in's.
"""

import hashlib
import html as entities
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element, ParseError

import defusedxml.ElementTree as safe_xml
from defusedxml import DefusedXmlException
from pydantic import BaseModel, ConfigDict

from loam.integrations import core
from loam.integrations.core import ConfigError
from loam.integrations.html import absolute

ATOM = "{http://www.w3.org/2005/Atom}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
RSS1 = "{http://purl.org/rss/1.0/}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
DC = "{http://purl.org/dc/elements/1.1/}"
XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
ENTRIES_MAX = 500  # entries read of one feed; a feed lists its latest few dozen
TITLE_MAX, URL_MAX = 500, 2000


class NotAFeed(Exception):
    """Not an RSS or Atom feed loam reads (HTML, broken XML), or one it refuses to parse (entities, a DTD)."""


@dataclass(frozen=True)
class Entry:
    """One entry, as a feed says it: `key` is what loam knows it by (its guid or Atom id, else its link: entry_key)."""

    key: str
    title: str
    link: str | None
    author: str | None
    published: datetime | None
    content: str  # its full text, as HTML, when the feed carries it (content:encoded, Atom content); else ""
    summary: str  # its description or Atom summary, as HTML; may be ""


@dataclass(frozen=True)
class Feed:
    title: str
    site: str | None  # the site's address, as the feed names it
    entries: tuple[Entry, ...]


def _text(el: Element | None) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _web(url: str | None, base: str) -> str | None:
    """An http(s) address with a host, resolved against `base`, or None (html.absolute); one longer than URL_MAX too."""
    found = absolute(url, base) if url else None
    return found if found and len(found) <= URL_MAX else None


def _when(value: str) -> datetime | None:
    """An RSS date (RFC 822) or an Atom / Dublin Core one (RFC 3339), as UTC; None when it can't be read."""
    value = value.strip()
    if not value:
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
    return when.astimezone(UTC) if when.tzinfo else when.replace(tzinfo=UTC)


def _atom_text(el: Element | None) -> str:
    """An Atom text construct as HTML: `html` is markup escaped in the XML, `xhtml` markup in it, `text` plain text."""
    if el is None:
        return ""
    kind = el.get("type", "text")
    if kind == "xhtml":
        return "".join(safe_xml.tostring(_bare(child), encoding="unicode") for child in el)
    text = el.text or ""
    return text if kind == "html" or kind.endswith("html") else _paragraphs(text)


def _bare(el: Element) -> Element:
    """A copy of XHTML content without its namespace, so it serialises as plain HTML tags (`<p>`, not `<html:p>`)."""
    copy = Element(el.tag.rsplit("}", 1)[-1], {k.rsplit("}", 1)[-1]: v for k, v in el.attrib.items()})
    copy.text, copy.tail = el.text, el.tail
    copy.extend(_bare(child) for child in el)
    return copy


def _paragraphs(text: str) -> str:
    """Plain text as HTML: escaped, a <p> per paragraph."""
    blocks = [" ".join(b.split()) for b in text.replace("\r", "").split("\n\n")]
    return "".join(f"<p>{entities.escape(b)}</p>" for b in blocks if b)


def entry_key(guid: str | None, link: str | None, title: str, published: datetime | None) -> str:
    """What an entry is known by in its feed: its guid or Atom id, else its link, else its title and time; hashed, so
    it's a short key whatever the feed puts there."""
    basis = f"id:{guid}" if guid else f"link:{link}" if link else f"title:{title}|{published.isoformat() if published else ''}"
    return hashlib.sha256(basis.encode()).hexdigest()


def parse(body: bytes, url: str) -> Feed:
    """A feed's title, site and entries, in the feed's order. NotAFeed when it isn't one loam reads."""
    try:
        root = safe_xml.fromstring(body)
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise NotAFeed("it isn't a feed loam can read (" + ("it declares entities" if isinstance(exc, DefusedXmlException) else "not RSS or Atom XML") + ")") from None
    try:
        return _read(root, url)
    except RecursionError:  # markup nested deeper than Python recurses (Atom xhtml content, itertext): a hostile feed
        raise NotAFeed("it's nested too deeply to read safely") from None


def _read(root: Element, url: str) -> Feed:
    if root.tag == f"{ATOM}feed":
        return _atom(root, url)
    if root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise NotAFeed("it isn't a feed loam can read (an RSS without a channel)")
        return _rss(channel, channel.findall("item"), "", url)
    if root.tag == f"{RDF}RDF":
        channel = root.find(f"{RSS1}channel")
        return _rss(channel if channel is not None else Element("channel"), root.findall(f"{RSS1}item"), RSS1, url)
    raise NotAFeed("it isn't a feed loam can read (not RSS or Atom XML)")


def _rss(channel: Element, items: list[Element], ns: str, url: str) -> Feed:
    site = _web(_text(channel.find(f"{ns}link")), url)
    entries = []
    for item in items[:ENTRIES_MAX]:
        guid = _text(item.find("guid")) or item.get(f"{RDF}about") or None
        link = _web(_text(item.find(f"{ns}link")), url)
        if not link and (g := item.find("guid")) is not None and g.get("isPermaLink", "true") != "false":
            link = _web(_text(g), url)
        title = entities.unescape(_text(item.find(f"{ns}title")))[:TITLE_MAX]
        published = _when(_text(item.find("pubDate")) or _text(item.find(f"{DC}date")))
        author = _text(item.find(f"{DC}creator")) or _text(item.find("author")) or None
        content = item.find(f"{CONTENT}encoded")
        description = item.find(f"{ns}description")
        entries.append(Entry(entry_key(guid, link, title, published), title, link, (author or "")[:TITLE_MAX] or None, published,
                             (content.text or "") if content is not None else "", (description.text or "") if description is not None else ""))
    return Feed(entities.unescape(_text(channel.find(f"{ns}title")))[:TITLE_MAX], site, tuple(entries))


def _atom_link(el: Element, base: str) -> str | None:
    links = el.findall(f"{ATOM}link")
    chosen = next((link for link in links if link.get("rel", "alternate") == "alternate" and link.get("type", "text/html").startswith("text/html")), None)
    return _web((chosen if chosen is not None else links[0]).get("href"), base) if links else None


def _atom(root: Element, url: str) -> Feed:
    base = _web(root.get(XML_BASE), url) or url
    feed_author = _text(root.find(f"{ATOM}author/{ATOM}name")) or None
    entries = []
    for entry in root.findall(f"{ATOM}entry")[:ENTRIES_MAX]:
        here = _web(entry.get(XML_BASE), base) or base
        guid = _text(entry.find(f"{ATOM}id")) or None
        link = _atom_link(entry, here)
        title = entities.unescape(_text(entry.find(f"{ATOM}title")))[:TITLE_MAX]
        published = _when(_text(entry.find(f"{ATOM}published")) or _text(entry.find(f"{ATOM}updated")))
        author = _text(entry.find(f"{ATOM}author/{ATOM}name")) or feed_author
        content = entry.find(f"{ATOM}content")
        if content is not None and content.get("src"):  # content elsewhere: the link is the text
            content = None
        entries.append(Entry(entry_key(guid, link, title, published), title, link, (author or "")[:TITLE_MAX] or None, published,
                             _atom_text(content), _atom_text(entry.find(f"{ATOM}summary"))))
    return Feed(entities.unescape(_text(root.find(f"{ATOM}title")))[:TITLE_MAX], _atom_link(root, base), tuple(entries))


# --- the kind -------------------------------------------------------------------------------------------------------


class ReaderFeedsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")  # nothing: each feed is a source, its address its remote id


class ReaderFeeds:
    name = "reader-feeds"
    capabilities = frozenset({"read"})
    item_type = "reading"
    sync_mode = "delta"
    Config = ReaderFeedsConfig
    secret_fields = ()
    single = "the Reader has one set of feeds"
    page = "the Reader's Sources"  # set there, never in Settings → Sources (core.in_sources)
    own_run = True  # engine.run_integration calls `run`, never `pull`: it writes into the library

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        return []  # feeds are added in the Reader's Sources, one by one or from OPML; none is discovered

    def pull(self, ctx: core.Ctx, source: core.SourceState, window: core.Window) -> core.PullResult:
        raise ConfigError("feeds run as a whole (loam.reader_feeds)")  # never called: `own_run`

    @staticmethod
    def run(env, integration_id: int, trigger: str, cancelled=None):
        """A run is the feeds' own (engine.run_integration calls it instead of pulling): it writes into the library."""
        from loam import reader_feeds  # the run's; it imports the library and this module
        return reader_feeds.run(env, integration_id, trigger, cancelled)
