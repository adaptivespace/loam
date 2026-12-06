"""Amazon's Kindle notebook (read.amazon.com/notebook), read in loam: the one place that knows its pages,
so a change to them breaks here, loudly, and in one place (tests/fixtures/kindle/). The browser extension is
only a courier: it fetches a page with the browser's own Amazon session and pushes it to loam as it is; loam reads
it and answers the pages to fetch next.

Its pages, told apart by their address (an `asin` in it, or none; a `token` too for a book's later page) and then checked to have what that page has:
- **The library** (`#kp-notebook-library`): a block per book (`.kp-notebook-library-each-book`, its id the ASIN). It
  brings nothing; loam answers each book's first page.
- **A book's page** (`#kp-notebook-annotations`, its ASIN in `#kp-notebook-asin`): its title, author and cover on the
  first page (`h3.kp-notebook-metadata` and the `p.kp-notebook-metadata` after it, `.kp-notebook-cover-image-border`;
  the caption before the title, "Your Kindle Notes For:", isn't the author), then a row per annotation: its
  header (`#annotationHighlightHeader`: "Yellow highlight | Location: 120", or "Page: 12"), the Kindle location
  (`#kp-annotation-location`), the passage (`#highlight`) and the note (`#note`). A book with more annotations than a
  page holds has the next page's token in `.kp-notebook-annotations-next-page-start` (empty on its last page), which
  loam answers as the next page's address, with `.kp-notebook-content-limit-state` as Amazon sends it. The pane's
  last row is a hidden, empty one (`.aok-hidden`, no annotation in it), on every page: it isn't an annotation.
  A highlight past the book's export limit has a warning (`.kp-notebook-highlight-empty-text`) in place of its
  passage: it isn't kept, and its page says it withheld one (`BookPage.withheld`), so the book's listing marks nothing
  deleted. A row with no passage, no note's text and no such warning, or holding several annotations, is Unreadable. As the check read the real notebook (2026-11); tests/fixtures/kindle/ are shaped like it,
  with invented text.
- **A book's later page** (an address with a `token`) is a fragment: the two inputs and the rows, with no pane around
  them and no ASIN, title or cover (read 2026-11-08). Its book is the address's; a fragment without a row is refused.
- **Signed out:** Amazon's sign-in form (`/ap/signin`, `#ap_email`), which only you can do something about.
Anything else is a layout loam doesn't know: `core.Unreadable`, and the integration needs attention.

**Outside data, read as such.** The page is parsed by the standard library's `html.parser` into a small tree, capped
in size; nothing in it is executed or fetched, and nothing it links to is followed. The only addresses loam answers
are ones it makes itself, on the host the page came from, which must be one of Amazon's notebook hosts (HOSTS), over
https. An ASIN is ten letters and digits; a token or limit state is up to 2,048 printable
ASCII characters with no space, or the page is refused.
"""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit

from loam.integrations.core import Unreadable

# Amazon's notebook, per Kindle store: the hosts a push may come from and loam answers addresses on.
HOSTS = frozenset({"read.amazon.com", "read.amazon.co.uk", "read.amazon.de", "read.amazon.fr", "read.amazon.es", "read.amazon.it",
                   "read.amazon.ca", "read.amazon.com.au", "read.amazon.in", "read.amazon.co.jp", "read.amazon.com.br",
                   "read.amazon.com.mx", "read.amazon.nl"})
PATHS = ("/notebook", "/kp/notebook")
NODES_MAX = 200_000  # elements in one page, at most: Amazon's has a few thousand
TEXT_MAX = 20_000  # characters of one passage or note kept
ASIN = re.compile(r"^[A-Z0-9]{10}$")
# A page token or limit state as Amazon sends them: printable, no spaces. A real next-page token is 587 characters (an earlier issue's
# check); loam only ever puts one back into an address it builds itself, encoded (page_url).
TOKEN = re.compile(r"^[\x21-\x7e]{1,2048}$")
VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
SKIPPED = frozenset({"script", "style", "template", "noscript"})  # their text is never a passage
# The header's words for where a highlight is, in the stores' languages: a page, else a Kindle location.
PAGE = re.compile(r"\b(page|seite|página|pagina|ページ)\b", re.I)
NUMBER = re.compile(r"([0-9][0-9.,\s]{0,15})")


# --- a page, as a tree -------------------------------------------------------------------------------------------------


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "Node | None"):
        self.tag, self.attrs, self.children, self.parent = tag, attrs, [], parent

    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())

    def walk(self):
        stack = [self]
        while stack:
            node = stack.pop()
            if isinstance(node, Node):
                yield node
                stack.extend(reversed(node.children))

    def find(self, *, id: str | None = None, cls: str | None = None, tag: str | None = None) -> "Node | None":
        return next(self.find_all(id=id, cls=cls, tag=tag), None)

    def find_all(self, *, id: str | None = None, cls: str | None = None, tag: str | None = None):
        for node in self.walk():
            if node is self:
                continue
            if (id is None or node.attrs.get("id") == id) and (cls is None or cls in node.classes()) and (tag is None or node.tag == tag):
                yield node

    def text(self) -> str:
        """Its text, its whitespace collapsed; never a script's or a style's."""
        parts: list[str] = []
        stack: list = [self]
        while stack:
            node = stack.pop()
            if isinstance(node, str):
                parts.append(node)
            elif node.tag not in SKIPPED:
                stack.extend(reversed(node.children))
        return " ".join("".join(parts).split())


class _Tree(HTMLParser):
    """html.parser into Nodes: an end tag closes the nearest open element of its name, one never opened is ignored, and
    the text of scripts and styles is dropped. Character references are decoded (convert_charrefs)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.at = self.root
        self.count = 0
        self.open: Counter[str] = Counter()  # elements open, by name: an end tag none is open for costs nothing

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if self.count > NODES_MAX:
            raise Unreadable(f"the page has more than {NODES_MAX:,} elements, more than Amazon's notebook ever has")
        node = Node(tag, {k: v or "" for k, v in attrs}, self.at)
        self.at.children.append(node)
        if tag not in VOID:
            self.at = node
            self.open[tag] += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        """Closes the nearest open element of its name, and those opened inside it: each element is closed once, so a
        page of stray end tags is read in linear time."""
        if not self.open[tag]:
            return
        while self.at.tag != tag:
            self.open[self.at.tag] -= 1
            self.at = self.at.parent
        self.open[tag] -= 1
        self.at = self.at.parent

    def handle_data(self, data):
        if self.at.tag not in SKIPPED:
            self.at.children.append(data)


def parse_html(html: str) -> Node:
    tree = _Tree()
    tree.feed(html)
    tree.close()
    return tree.root


# --- what a page says --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Annotation:
    passage: str
    note: str
    location: int | None
    location_type: str | None  # `location` (a Kindle location) or `page`


@dataclass(frozen=True)
class BookPage:
    asin: str
    token: str | None  # this page's (None: the book's first page)
    next: str | None  # the next page's token; None: this is its last
    limit_state: str
    title: str | None  # on its first page
    author: str | None
    cover_url: str | None
    annotations: tuple[Annotation, ...]
    withheld: int = 0  # highlights past the book's export limit: a warning in place of each one's passage


@dataclass(frozen=True)
class LibraryPage:
    asins: tuple[str, ...]


@dataclass(frozen=True)
class Address:
    """Where a pushed page came from: an https address on one of HOSTS, at the notebook."""

    host: str
    asin: str | None
    token: str | None
    limit_state: str


def address(url: str) -> Address:
    """The page's address, checked: Unreadable (not needing attention: the pusher's mistake) unless it's https on one of
    Amazon's notebook hosts."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise Unreadable("the page's address isn't one", code="host", attention=False) from None
    if parts.scheme != "https" or host not in HOSTS or port not in (None, 443) or parts.username or parts.password:
        raise Unreadable(f"loam reads Amazon's notebook only, at https://{sorted(HOSTS)[0]}/notebook or another store's", code="host",
                         attention=False)
    if parts.path.startswith("/ap/"):
        raise Unreadable("you're signed out of Amazon: sign in at read.amazon.com, then sync again", code="signed_out", attention=False)
    if parts.path.rstrip("/") not in PATHS:
        raise Unreadable("the page isn't Amazon's notebook", code="host", attention=False)
    query = parse_qs(parts.query, keep_blank_values=True)
    asin = (query.get("asin") or [""])[0] or None
    token = (query.get("token") or [""])[0] or None
    state = (query.get("contentLimitState") or [""])[0]
    if asin is not None and not ASIN.match(asin):
        raise Unreadable("the page's address names no book loam knows the shape of", code="host", attention=False)
    if (token is not None and not TOKEN.match(token)) or (state and not TOKEN.match(state)):
        raise Unreadable("the page's address has a token loam doesn't take", code="host", attention=False)
    return Address(host, asin, token, state)


def page_url(host: str, asin: str, token: str | None = None, limit_state: str = "") -> str:
    """A book's page in the notebook, as loam answers it: its first (no token), or the one after a token."""
    if host not in HOSTS or not ASIN.match(asin):
        raise ValueError("not an address loam answers")
    query = {"asin": asin} | ({"token": token} if token else {}) | {"contentLimitState": limit_state}
    return f"https://{host}/notebook?{urlencode(query)}"


def _value(root: Node, *, id: str | None = None, cls: str | None = None) -> str | None:
    found = root.find(id=id, cls=cls, tag="input")
    return found.attrs.get("value", "").strip() if found is not None else None


def _token(value: str | None, what: str) -> str:
    if value and not TOKEN.match(value):
        raise Unreadable(f"the page's {what} isn't one loam takes")
    return value or ""


def _location(row: Node) -> tuple[int | None, str | None]:
    """Where an annotation is: its Kindle location (the hidden input, what imported books kept too), else the header's
    number, a page or a location as its words say."""
    hidden = re.sub(r"[\s.,]", "", _value(row, id="kp-annotation-location") or "")  # "1,207" as a store writes it
    if re.fullmatch(r"[0-9]{1,9}", hidden):
        return int(hidden), "location"
    header = row.find(id="annotationHighlightHeader")
    words = header.text() if header is not None else ""
    _, _, where = words.rpartition("|")
    number = NUMBER.search(where)
    if number is None:
        return None, None
    digits = re.sub(r"[^0-9]", "", number[1])[:9]
    return int(digits), "page" if PAGE.search(where) else "location"


def _filler(row: Node) -> bool:
    """The pane's hidden, empty last row (the check: on every page, `.aok-hidden`, no element ids in it): not an
    annotation. Only it is skipped: every other row must have a passage or a note, or the page is Unreadable, so a
    change to Amazon's rows breaks loudly, never as "no highlights"."""
    return "aok-hidden" in row.classes() and not any(n.attrs.get("id") for n in row.walk() if n is not row)


def rows(pane: Node) -> list[Node]:
    """The pane's annotation rows: its divs with an id, but its filler."""
    return [r for r in pane.children if isinstance(r, Node) and r.tag == "div" and r.attrs.get("id") and not _filler(r)]


def _withheld(row: Node) -> bool:
    """A highlight past the book's export limit: Amazon's warning where its passage would be."""
    return row.find(cls="kp-notebook-highlight-empty-text") is not None


def _annotation(row: Node) -> Annotation | None:
    """A row: its passage, note and place; None for a note without a highlight (loam keeps highlights) and for a
    highlight Amazon withholds. Unreadable when it has none of them, or holds several annotations: a layout loam
    doesn't know, never "no highlights"."""
    ids = Counter(n.attrs.get("id") for n in row.walk())
    if ids["highlight"] > 1 or ids["note"] > 1:
        raise Unreadable("a row on the page holds several annotations: Amazon's notebook changed")
    passage, note = row.find(id="highlight"), row.find(id="note")
    if passage is None and note is None:
        raise Unreadable("an annotation on the page has no highlight and no note where loam looks for them: Amazon's notebook changed")
    if passage is None and not note.text() and not _withheld(row):
        raise Unreadable("an annotation on the page has no passage, no note and no export-limit warning where loam looks for them:"
                         " Amazon's notebook changed")
    text = passage.text()[:TEXT_MAX] if passage is not None else ""
    if not text:
        return None
    location, kind = _location(row)
    return Annotation(text, note.text()[:TEXT_MAX] if note is not None else "", location, kind)


def _after(node: Node, *, cls: str, tag: str) -> Node | None:
    """The first element of `tag` and `cls` after `node` among its siblings."""
    siblings = [c for c in node.parent.children if isinstance(c, Node)] if node.parent is not None else []
    later = siblings[siblings.index(node) + 1:]
    return next((s for s in later if s.tag == tag and cls in s.classes()), None)


def read(html: str, at: Address) -> BookPage | LibraryPage:
    """What the page at `at` says. Unreadable (needing attention) when it's neither the library nor a book's page;
    signed out (not needing it) when it's Amazon's sign-in."""
    root = parse_html(html)
    if root.find(id="ap_email") is not None or root.find(id="ap_password") is not None or any(
            f.attrs.get("name") == "signIn" for f in root.find_all(tag="form")):
        raise Unreadable("you're signed out of Amazon: sign in at read.amazon.com, then sync again", code="signed_out", attention=False)
    # The address says which page it is: the library without an ASIN, a book's page with one. A library page that also
    # shows a book's highlights is the library; a page that isn't what its address says is one loam doesn't know.
    if at.asin is None:
        library = root.find(id="kp-notebook-library")
        if library is None:
            raise Unreadable("loam doesn't know this page: it isn't the notebook's library, as its address says. Amazon's notebook changed")
        asins = [b.attrs.get("id", "") for b in library.find_all(cls="kp-notebook-library-each-book")]
        if any(not ASIN.match(a) for a in asins):
            raise Unreadable("a book in the library has no ASIN where loam looks for it: Amazon's notebook changed")
        return LibraryPage(tuple(dict.fromkeys(asins)))
    pane = root.find(id="kp-notebook-annotations")
    if pane is None and at.token is not None and rows(root):
        pane = root  # a later page: its inputs and rows alone, with no pane around them
    if pane is None:
        raise Unreadable("loam doesn't know this page: it isn't a book's highlights, as its address says. Amazon's notebook changed")
    asin = _value(root, id="kp-notebook-asin") or _value(root, id="kp-notebook-annotations-asin") or at.asin
    if not ASIN.match(asin):
        raise Unreadable("the book's page has no ASIN where loam looks for it: Amazon's notebook changed")
    if asin != at.asin:
        raise Unreadable("the page is another book's than its address says")
    following = _value(root, cls="kp-notebook-annotations-next-page-start")
    if following is None:
        raise Unreadable("the book's page has no next-page token where loam looks for it: Amazon's notebook changed")
    title = root.find(cls="kp-notebook-metadata", tag="h3")
    author = _after(title, cls="kp-notebook-metadata", tag="p") if title is not None else None
    cover = root.find(cls="kp-notebook-cover-image-border", tag="img")
    found = rows(pane)
    made = tuple(a for a in (_annotation(r) for r in found) if a is not None)
    written = author.text().removeprefix("By:").removeprefix("Von:").removeprefix("De :").strip() if author is not None else ""
    return BookPage(asin, at.token, _token(following, "next-page token") or None, _token(_value(root, cls="kp-notebook-content-limit-state"), "limit state"),
                    (title.text() if title is not None else "") or None, written or None,
                    cover.attrs.get("src") if cover is not None else None, made, sum(1 for r in found if _withheld(r)))


def key(asin: str, a: Annotation) -> str:
    """A highlight's key in the `kindle` way (reading_origin): its book, its place and its passage. The same passage at
    the same place is the same highlight; another passage there, or this one elsewhere, is another."""
    digest = hashlib.sha256(" ".join(a.passage.split()).encode()).hexdigest()[:16]
    return f"hl:{asin}:{a.location_type or ''}:{'' if a.location is None else a.location}:{digest}"
