"""HTML from elsewhere (a mail's HTML part, a Reader article, a saved web page): as readable text, or sanitised to keep
as HTML, and what a web page says about itself (`page`: its title, author, site, canonical address and feeds, and its
main text by readability-lxml, with its lazy-loaded images' real addresses and its lead image).

None of these raise, but `page` refuses markup that's too complex to read safely (`too_complex`): broken markup gives
what could be read. None fetches anything.
"""

import hashlib
from dataclasses import dataclass
import html as entities
import re
from bisect import bisect_right
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import lxml.html
import nh3
from publicsuffixlist import PublicSuffixList
from readability import Document

# What an article keeps: its text and structure, links and images, and nothing that runs, styles or loads
# by itself: no script, style, media, frames, forms or SVG, no style, class or id attributes, no event handlers. An
# image keeps an absolute http(s) `src` (nothing relative, protocol-relative or data:), `alt` and its size; the browser
# never loads it from there: loam rewrites it to its own copy when it serves the article (loam.reading).
TAGS = {"p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "li", "pre", "code", "em", "strong", "b", "i",
        "u", "s", "sub", "sup", "a", "hr", "figure", "figcaption", "table", "thead", "tbody", "tr", "th", "td", "div", "span", "img"}
ATTRIBUTES = {"a": {"href"}, "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"}, "img": {"src", "alt", "width", "height"}}
# Open tracking: a newsletter's pixel that reports when, and that, you opened it. loam fetches images itself, so a
# sender never sees your browser, but a fetched pixel still reports the open: these are dropped before anything is
# stored. Known open-tracking hosts and paths, and images declared 2 px or smaller. Narrow on purpose: a real image
# must never go (ADR 0013).
TRACKERS = re.compile(r"^https?://([^/]*\.)?open\.convertkit-mail\d*\.com(:\d+)?/|list-manage\.com/track/open|/wf/open\b", re.I)
# nh3 quotes every value and escapes `"`, `<` and `>` in it, so `<img` is only ever a tag; the pattern skips quoted
# values all the same (tests/test_reading_images.py pins that serialisation).
_IMG = re.compile(r'<img\b(?:[^>"]|"[^"]*")*>')
_A = re.compile(r'<a\b(?:[^>"]|"[^"]*")*>')
_SIZE = re.compile(r"[0-9]{1,5}")  # ASCII digits: str.isdigit takes "²", and int() refuses 5,000 of them
_ATTR = re.compile(r'(\w+)="([^"]*)"')
WEB = {"http", "https"}  # a link of these leaves loam only with a host (with_links)
SCHEMES = WEB | {"mailto"}
# Calls to action a newsletter platform puts into the text: a block whose whole text is one of these, in any case
# and spacing, isn't part of the article and goes. Exact phrases only, so an article that quotes one keeps it.
CALLS_TO_ACTION = frozenset({"continue reading this post for free in the substack app", "claim my free post"})
_BLOCK = "p|h[1-6]|div|li|blockquote|figcaption"
# A block with no block inside it: what a button or a heading-styled link comes in as, after nh3 (lowercase, closed tags).
_LEAF = re.compile(rf"<({_BLOCK})>((?:(?!<(?:{_BLOCK}|ul|ol|table|pre|figure)\b).)*?)</\1>", re.S)
_TAG = re.compile(r"<[^>]*>")
MAX_HTML = 2_000_000  # characters kept of one document's markup; longer ones are cut and closed by the sanitiser
# Tags in markup from elsewhere at most: nh3 slows down with how deep tags nest (about 12 s for 100,000 nested `<div>`,
# quadratic), so markup with more is refused before it's sanitised, which bounds that at about 3 s. A real newsletter or
# article has a few thousand. Every way in checks it (the Reader's mailbox, Save, feeds: ADR 0027).
TAGS_MAX = 50_000


def too_complex(markup: str) -> bool:
    """More than TAGS_MAX tags (by `<`, counted in linear time): refused before it's sanitised or parsed."""
    return markup.count("<") > TAGS_MAX


DEPTH_MAX = 1_000  # elements nested in a share link's copy at most: its page sanitises it again on every view
_VOID = re.compile(r"<(?:br|hr|img)\b")


def too_deep(clean: str) -> bool:
    """Sanitised markup nesting more than DEPTH_MAX elements, by one pass over its tags (nh3 writes each `<` and `>` in a
    value as an entity). What nh3's time grows with, as the square: 50,000 nested `<div>` (TAGS_MAX allows them) take
    about 3 s, 1,000 a millisecond; the same number side by side, milliseconds."""
    depth = 0
    for m in _TAG.finditer(clean):
        if m.group(0).startswith("</"):
            depth -= 1
        elif not _VOID.match(m.group(0)):
            depth += 1
            if depth > DEPTH_MAX:
                return True
    return False


class _Text(HTMLParser):
    """An HTML part's readable text: no tags, scripts or styles; a line break at each block; a blockquote's lines start
    with ">", as a plain part quotes, so the core leaves quoted mail out of your own text (core.own_text)."""

    BLOCKS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "table"}
    QUOTE = "> "

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._quote = 0

    def _break(self):
        self.parts.append("\n" + self.QUOTE * self._quote)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "title"):
            self._skip += 1
        elif tag in self.BLOCKS:
            self._quote += tag == "blockquote"
            self._break()

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "title"):
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCKS:
            self._quote = max(0, self._quote - (tag == "blockquote"))
            self._break()

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data.replace("\n", "\n" + self.QUOTE * self._quote))


class _Article(_Text):
    """An article's text as the Reader page reads it: a break at each of TAGS' block tags and a <br>, and nothing
    before a quoted line, so a passage across blocks, joined by a space, is found here as it reads there. The same list
    is BLOCKS in web/src/components/Reader.svelte (a <br> aside): tests/test_library.py checks."""

    BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "ul", "ol", "li", "table", "thead", "tbody",
              "tr", "th", "td", "figure", "figcaption", "hr", "br"}
    QUOTE = ""


def html_text(markup: str) -> str:
    return _read(_Text(), markup)


def article_text(markup: str) -> str:
    return _read(_Article(), markup)


def _read(parser: _Text, markup: str) -> str:
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # broken markup: what was read so far
        pass
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _attribute(tag: str, name: str, value: str) -> str | None:
    """nh3's attribute filter: an image's src only absolute http(s), and never of a reserved `.invalid` host, which a
    shared note's image copies are named by (loam.share.VAULT_IMAGE): no article can name one; its size only digits."""
    if tag == "img" and name == "src":
        return value if value.lower().startswith(("https://", "http://")) and not _invalid(value) else None
    if tag == "img" and name in ("width", "height"):
        return value if _SIZE.fullmatch(value) else None
    return value


def _attrs(tag: str) -> dict[str, str]:
    """The attributes of one `<img>` as sanitize writes it (values quoted, entities encoded), decoded."""
    return {k.lower(): entities.unescape(v) for k, v in _ATTR.findall(tag)}


def _kept(tag: str) -> str:
    a = _attrs(tag)
    tiny = any(_SIZE.fullmatch(a.get(d, "")) and int(a[d]) <= 2 for d in ("width", "height"))
    return "" if "src" not in a or tiny or TRACKERS.search(a["src"]) else tag


def _call_to_action(m: re.Match) -> str:
    text = " ".join(entities.unescape(_TAG.sub(" ", m.group(2))).split()).casefold()
    return "" if text in CALLS_TO_ACTION else m.group(0)


def sanitize(markup: str, mail: bool = False) -> str:
    """Markup safe to keep and to show: only TAGS and ATTRIBUTES, links to SCHEMES opening apart from loam
    (rel=noopener noreferrer), comments and the content of script and style dropped, images without an absolute
    http(s) src and tracking pixels dropped, and blocks that are only a known call to action. At most MAX_HTML
    characters in. A `mail`'s HTML part also loses what a mail client never shows: its <title>, and the text it
    hides by style, its preheader (_unhidden)."""
    if mail:
        clean = _unhidden(nh3.clean(markup[:MAX_HTML], tags=TAGS, clean_content_tags=_UNSHOWN, attributes=ATTRIBUTES | {"*": _GENERIC | {"style"}},
                                    url_schemes=SCHEMES, strip_comments=True, link_rel="noopener noreferrer", attribute_filter=_hiding))
    else:
        clean = nh3.clean(markup[:MAX_HTML], tags=TAGS, attributes=ATTRIBUTES, url_schemes=SCHEMES, strip_comments=True,
                          link_rel="noopener noreferrer", attribute_filter=_attribute)
    return _LEAF.sub(_call_to_action, _IMG.sub(lambda m: _kept(m.group(0)), clean))


def _invalid(url: str) -> bool:
    """Of the reserved `.invalid` domain, or not an address at all. Never raises: it runs inside nh3's filter, which would
    swallow the error and keep the value."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:  # "http://[::1": no address
        return True
    return host == "invalid" or host.endswith(".invalid")


def sanitize_note(markup: str, keep: Callable[[str], bool]) -> str:
    """A note as the app rendered it, for a share link's copy (ADR 0015): as `sanitize`, with two rules more. No
    attribute is kept on every tag (ammonia's `title` would keep a tooltip the app wrote, a vault's name in one), and an
    image keeps only a src `keep` keeps (a check of the address alone: it runs inside nh3, which would swallow an error),
    or goes. `with_srcs` then makes each the link's own copy."""
    def attribute(tag: str, name: str, value: str) -> str | None:
        return (value if keep(value) else None) if tag == "img" and name == "src" else _attribute(tag, name, value)

    clean = nh3.clean(markup[:MAX_HTML], tags=TAGS, attributes=ATTRIBUTES | {"*": set()}, url_schemes=SCHEMES, strip_comments=True,
                      link_rel="noopener noreferrer", attribute_filter=attribute)
    return _IMG.sub(lambda m: _kept(m.group(0)), clean)


def image_key(url: str) -> str:
    """An image's key: where loam keeps its copy, and how the browser asks for it. The URL never leaves the server."""
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def image_urls(markup: str) -> dict[str, str]:
    """{key: url} of the images in sanitised markup, in order: what a document may serve, and nothing else."""
    return {image_key(a["src"]): a["src"] for a in map(_attrs, _IMG.findall(markup)) if "src" in a}


def image_srcs(markup: str) -> dict[str, str]:
    """{key: src as sanitised markup writes it, its entities encoded}: how another stored text with the same image is
    found without parsing it (loam.reading, deleting a document)."""
    return {image_key(entities.unescape(src)): src for src in (dict(_ATTR.findall(tag)).get("src") for tag in _IMG.findall(markup)) if src}


def with_images(markup: str, path: str | None, keep: Callable[[str], bool] | None = None) -> str:
    """Sanitised markup with each image's src made `<path>/<key>` (loam's copy), or with no images when `path` is None.
    With `keep`, only the images whose key it keeps (a share link: those loam has a copy of)."""
    return with_srcs(markup, lambda src: None if path is None or (keep is not None and not keep(image_key(src))) else f"{path}/{image_key(src)}")


def with_srcs(markup: str, swap: Callable[[str], str | None]) -> str:
    """Sanitised markup with each image's src made `swap(src)`, or the image gone (None), its alt and size kept."""
    def one(m: re.Match) -> str:
        a = _attrs(m.group(0))
        src = swap(a["src"]) if "src" in a else None
        if src is None:
            return ""
        return "<img" + "".join(f' {k}="{entities.escape(v)}"' for k, v in ({"src": src} | {k: a[k] for k in ("alt", "width", "height") if k in a}).items()) + ">"
    return _IMG.sub(one, markup)


def with_links(markup: str, base: str | None) -> str:
    """Sanitised markup whose relative links (`/p/other`, `//host/`, `#note`) point where they did on the original page:
    resolved against `base`, its http(s) address, or left without an href when there's none. On a page loam serves
    they would otherwise point into loam (loam.share), and so would an http(s) one without a host (`https:foo`)."""
    def away(url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme in SCHEMES and (parts.scheme not in WEB or bool(parts.hostname))

    def swap(m: re.Match) -> str:
        href = _attrs(m.group(0)).get("href")
        if href is None or away(href):
            return m.group(0)
        url = urljoin(base, href) if base else ""
        url = url if away(url) else ""
        return f'<a href="{entities.escape(url)}" rel="noopener noreferrer">' if url else '<a rel="noopener noreferrer">'
    return _A.sub(swap, markup)


class _Pieces(HTMLParser):
    """Sanitised markup as it came, tag by tag, and its text runs, each with the block that holds it, as the Reader's
    page reads them (buildModel in web/src/components/Reader.svelte): a block is the nearest of _Article's block tags
    around the text, and after a <br> the text is in another."""

    BLOCKS = _Article.BLOCKS - {"br"}
    VOID = {"br", "hr", "img"}  # TAGS without an end tag
    BARE = {"table", "thead", "tbody", "tr", "ul", "ol"}  # where whitespace is the markup's, not the text's

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str | int] = []  # a tag, as it came, or the index of a text run
        # (text, its block, how much of its start no mark may hold): all of whitespace that's only the markup's (a mark
        # there would be moved out of a table), and a <pre>'s first newline, which the browser drops after <pre> only.
        self.pieces: list[tuple[str, int, int]] = []
        self._open: list[tuple[str, int]] = []  # the open elements, each a block's serial or 0
        self._serial = self._block = 0
        self._last: int | None = None

    def handle_starttag(self, tag, attrs):
        self.out.append(self.get_starttag_text())
        if tag == "br":
            self._last = None
        if tag not in self.VOID:
            self._serial += 1
            self._open.append((tag, self._serial if tag in self.BLOCKS else 0))

    def handle_startendtag(self, tag, attrs):
        self.out.append(self.get_starttag_text())
        if tag == "br":
            self._last = None

    def handle_endtag(self, tag):
        self.out.append(f"</{tag}>")
        for i in range(len(self._open) - 1, -1, -1):
            if self._open[i][0] == tag:
                del self._open[i:]
                break

    def handle_data(self, data):
        el = next((serial for _, serial in reversed(self._open) if serial), 0)
        if el != self._last:
            self._block, self._last = self._block + 1, el
        bare = bool(self._open) and self._open[-1][0] in self.BARE and not _WORD.search(data)
        pre = bool(self.out) and isinstance(self.out[-1], str) and self.out[-1].startswith("<pre") and data.startswith("\n")
        self.out.append(len(self.pieces))
        self.pieces.append((data, self._block, len(data) if bare else int(pre)))


# Whitespace as JavaScript's \s reads it, which the Reader's model does: Python's \s and str.split() differ on a few.
_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_WORD = re.compile(f"[^{_SPACE}]+")


def _model(pieces: list[tuple[str, int, int]]) -> tuple[str, list[tuple[int, int, int]]]:
    """The article's text as the Reader matches passages in it (`model` in web/src/lib/reading.ts): every run of
    whitespace one space, and a "\\n" between blocks. With it, where each run of other characters came from:
    (its start in the text, its piece, its offset in the piece). A passage starts and ends on one of those."""
    parts: list[str] = []
    runs: list[tuple[int, int, int]] = []
    length, block, space, broken = 0, None, False, False  # broken: the text ends with "\n"
    for pi, (text, b, _) in enumerate(pieces):
        if block is not None and b != block and length and not broken:
            parts.append("\n")
            length, space, broken = length + 1, False, True
        block = b
        last = 0
        for m in _WORD.finditer(text):
            if m.start() > last and length and not broken:
                space = True
            if space:
                parts.append(" ")
                length, space = length + 1, False
            runs.append((length, pi, m.start()))
            parts.append(m.group())
            length, broken, last = length + len(m.group()), False, m.end()
        if last < len(text) and length and not broken:
            space = True
    return "".join(parts), runs


def with_marks(markup: str, marks: dict[str, str]) -> tuple[str, set[str]]:
    """Sanitised markup with each passage of `marks` ({passage: id}) marked where it is in the text, as the Reader
    paints it (`locate` in web/src/lib/reading.ts: whitespace aside, across blocks too, the first place it's found):
    every text run of it in a <mark>, the first with the id. Passages that overlap share their marks. Also the ids
    placed: a passage the text doesn't have is left out, and so is one whose id is placed already or that starts where
    one placed already does: those are marked all the same, without it."""
    if not marks:
        return markup, set()
    parser = _Pieces()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # broken markup: as it is, unmarked
        return markup, set()
    text, runs = _model(parser.pieces)
    flat, starts = text.replace("\n", " "), [r[0] for r in runs]

    def at(i: int) -> tuple[int, int]:
        start, pi, offset = runs[bisect_right(starts, i) - 1]
        return pi, offset + i - start

    spans: dict[int, list[tuple[int, int]]] = {}  # piece → the [start, end) of it marked
    ids: dict[int, dict[int, str]] = {}  # piece → {offset: the id a mark starting there has}
    placed: set[str] = set()
    for passage, place in marks.items():
        p = " ".join(_WORD.findall(passage))
        i = flat.find(p) if p else -1
        if i < 0:
            continue
        (ps, os), (pe, oe) = at(i), at(i + len(p) - 1)
        for pi in range(ps, pe + 1):
            spans.setdefault(pi, []).append((os if pi == ps else 0, oe + 1 if pi == pe else len(parser.pieces[pi][0])))
        if place not in placed and os not in ids.get(ps, {}):  # an id once, and one per mark
            ids.setdefault(ps, {})[os] = place
            placed.add(place)

    def piece(pi: int) -> str:
        data, _, kept = parser.pieces[pi]
        if pi not in spans or kept == len(data):
            return entities.escape(data, quote=False)
        cuts = sorted({0, kept, len(data), *ids.get(pi, {}), *(x for span in spans[pi] for x in span)})
        out = []
        for a, b in zip(cuts, cuts[1:]):
            chunk = entities.escape(data[a:b], quote=False)
            if a >= kept and any(s <= a and b <= e for s, e in spans[pi]):
                place = ids.get(pi, {}).get(a)
                chunk = f'<mark id="{entities.escape(place)}">{chunk}</mark>' if place else f"<mark>{chunk}</mark>"
            out.append(chunk)
        return "".join(out)

    return "".join(piece(x) if isinstance(x, int) else x for x in parser.out), placed


# --- a mail: what a mail client never shows, and a Substack mail's post -----------------------------------------

# What a mail client never shows, though a mail's HTML part has it: a <title>, and text an inline style hides (the only
# way a mail can hide anything), its preheader: the line an inbox lists under the subject, then a run of invisible
# characters. nh3 drops styles, so a mail is sanitised with a hiding style kept as one marker (style="hidden"), and what
# it hides goes when that's only text. A hidden block with an image, a link or a table is the other half of a layout
# for small screens, which a media query shows: it stays, as before. `max-height: 0` hides only with `overflow: hidden`
# (without it, what's inside is still drawn).
# staff-engineer: a `visibility: hidden` block whose child says `visibility: visible` shows that child; here the child
# goes with its parent. A preheader is hidden whole, so mail seen so far doesn't do that to its text; the upgrade is
# keeping a child that makes itself visible again.
_UNSHOWN = {"script", "style", "title"}
_GENERIC = {"lang", "title"}  # ammonia's attributes of every tag, which `attributes` with a "*" replaces
_HIDES = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_NO_HEIGHT = re.compile(r"max-height\s*:\s*0(?![.0-9])", re.I)
_CLIPS = re.compile(r"overflow\s*:\s*hidden", re.I)
_HIDDEN = "hidden"
_RICH = {"img", "a", "table"}
_WORDISH = re.compile(r"\w+")  # a word: the padding characters of a preheader (U+034F, a soft hyphen, ZWNJ) aren't


def _hiding(tag: str, name: str, value: str) -> str | None:
    """sanitize's attribute filter for a mail: a style only as the marker, when it hides."""
    if name == "style":
        return _HIDDEN if _HIDES.search(value) or (_NO_HEIGHT.search(value) and _CLIPS.search(value)) else None
    return _attribute(tag, name, value)


@dataclass
class _Element:
    tag: str
    attrs: dict[str, str]
    parent: int | None  # its index among the elements, or None at the top
    start: int  # where its start tag starts in the markup
    inner: int  # where its start tag ends: its content starts
    close: int = -1  # where its end tag starts (`inner` for br, hr and img)
    end: int = -1  # where its end tag ends


class _Spans(HTMLParser):
    """Sanitised markup's elements, in order, each with where it is in the markup: nh3 writes every element closed
    and nested, so each is one span of it, and a span's slice is markup nh3 could have written."""

    def __init__(self, markup: str):
        super().__init__(convert_charrefs=False)
        self.elements: list[_Element] = []
        self.open: list[int] = []
        self._lines = [0, *(m.end() for m in re.finditer("\n", markup))]

    def _at(self) -> int:
        line, column = self.getpos()
        return self._lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        start = self._at()
        e = _Element(tag, {k: v or "" for k, v in attrs}, self.open[-1] if self.open else None, start, start + len(self.get_starttag_text() or ""))
        self.elements.append(e)
        if tag in _Pieces.VOID:
            e.close = e.end = e.inner
        else:
            self.open.append(len(self.elements) - 1)

    def handle_endtag(self, tag):
        if self.open and self.elements[self.open[-1]].tag == tag:
            e = self.elements[self.open.pop()]
            e.close = self._at()
            e.end = e.close + len(tag) + 3


def _spans(markup: str) -> list[_Element] | None:
    """The elements of sanitised markup, or None when they aren't each one span of it (markup nh3 didn't write)."""
    parser = _Spans(markup)
    try:
        parser.feed(markup)
        parser.close()
    except Exception:
        return None
    if parser.open or not all(e.end >= 0 and markup.startswith(f"<{e.tag}", e.start) and (e.tag in _Pieces.VOID or markup.startswith(f"</{e.tag}>", e.close))
                              for e in parser.elements):
        return None
    return parser.elements


def _unhidden(marked: str) -> str:
    """nh3's output with the hiding styles as markers: without the elements they hide that hold only text, and
    without the markers."""
    marker = f' style="{_HIDDEN}"'
    if marker not in marked:
        return marked
    elements = _spans(marked)
    if elements is None:  # never nh3's; the markers go all the same, and nothing hidden does
        return nh3.clean(marked, tags=TAGS, attributes=ATTRIBUTES, url_schemes=SCHEMES, link_rel="noopener noreferrer", attribute_filter=_attribute)
    rich = [e.tag in _RICH for e in elements]
    for i in range(len(elements) - 1, -1, -1):  # children come after their parent: each passes on what it holds
        if rich[i] and elements[i].parent is not None:
            rich[elements[i].parent] = True
    out, at = [], 0
    for i, e in enumerate(elements):
        if e.start < at or e.attrs.get("style") != _HIDDEN:  # inside one that went, or not hidden
            continue
        if rich[i]:
            out += [marked[at:e.start], marked[e.start:e.inner].replace(marker, "", 1)]
            at = e.inner
        else:
            out.append(marked[at:e.start])
            at = e.end
    return "".join(out) + marked[at:]


def _text(markup: str) -> str:
    """Markup's words, cheaply: its tags out, its entities read."""
    return entities.unescape(_TAG.sub(" ", markup))


def _content(markup: str) -> bool:
    return bool(_WORDISH.search(_text(markup))) or "<img" in markup


def _words(markup: str) -> int:
    return len(_WORDISH.findall(_text(markup)))


# A Substack mail wraps its post in the mail's frame: a header (View in browser, or "Forwarded this email?
# Subscribe here"; the publication's own: a testimonial, a sponsor's banner; the post's title, subtitle, byline, date
# and cover again; the like, comment, share and restack icons; READ IN APP), then after the post a call to subscribe or
# upgrade, the icons again, the publisher's © and address, and Unsubscribe. In the mail the header and the post are
# sibling <div>s, so the post is the first element after READ IN APP's that holds anything: loam keeps that one. Only what
# survives nh3 says so (sanitize keeps no class). A frame of more than SUBSTACK_FRAME words isn't the one this knows, and
# the mail stays whole: a missed cleanup is better than a lost paragraph (ADR 0033).
# staff-engineer: this knows Substack's 2025-2026 mail; a template that moves READ IN APP or nests the post otherwise
# makes those mails come in whole again (never cut wrong). The upgrade is a look at the new mail, and a fixture of it.
SUBSTACK_FRAME = 400  # words around the post at most
SUBSTACK_HEADER = 150  # words before READ IN APP at most (the preheader, kept as text in a stored one, included)
PITCH = 150  # words of an opening pitch at most
PITCH_ICON = 40  # pixels: an image in a pitch is an icon (the Subscribed button's check mark) at most
_PITCH_BUTTON = frozenset({"subscribe", "subscribed", "subscribe now", "upgrade to paid"})
_PITCH_NEVER = {"figure", "table", "h1", "h2", "h3", "h4", "h5", "h6"}  # the post's own, never a pitch's


def _substack(href: str) -> bool:
    try:
        host = (urlsplit(href).hostname or "").lower()
    except ValueError:
        return False
    return host == "substack.com" or host.endswith(".substack.com")


def _read_in_app(e: _Element, markup: str) -> bool:
    """READ IN APP: a link to Substack, by its campaign or, in English, by its words."""
    href = e.attrs.get("href", "")
    return e.tag == "a" and _substack(href) and ("utm_campaign=email-read-in-app" in href or
                                                 " ".join(_text(markup[e.inner:e.close]).split()).casefold() == "read in app")


def _frame_after(e: _Element, markup: str) -> bool:
    """A link of the frame after the post: Substack's Like or Comment (its app link asks for one), or Unsubscribe. A
    post doesn't quote these, and a document cut already has none: it's never cut twice."""
    href = e.attrs.get("href", "")
    return e.tag == "a" and _substack(href) and ("submitLike=true" in href or "comments=true" in href
                                                 or " ".join(_text(markup[e.inner:e.close]).split()).casefold() == "unsubscribe")


def _children(elements: list[_Element]) -> dict[int | None, list[int]]:
    found: dict[int | None, list[int]] = {}
    for i, e in enumerate(elements):
        found.setdefault(e.parent, []).append(i)
    return found


def substack_post(clean: str) -> str:
    """A Substack mail's sanitised HTML as its post alone, without an opening pitch (_without_pitch); anything
    else as it is. A slice of it, element by element, so it's markup as nh3 writes it."""
    return substack_cut(clean)[0]


def substack_cut(clean: str) -> tuple[str, str | None]:
    """substack_post, and why a mail with Substack's READ IN APP stays whole: the guard that refused its frame,
    so a test can tell which one held. None when it's cut, or when it isn't a Substack mail."""
    if "substack.com" not in clean:
        return clean, None
    elements = _spans(clean)
    anchor = next((i for i, e in enumerate(elements or []) if _read_in_app(e, clean)), None)
    if elements is None or anchor is None:
        return clean, None
    children, node = _children(elements), anchor
    while True:  # up from READ IN APP to the first ancestor with something after it: the post
        e, parent = elements[node], elements[node].parent
        after = [elements[s] for s in children[parent] if elements[s].start >= e.end]
        post = next((s for s in after if _content(clean[s.start:s.end])), None)
        until = post.start if post else (elements[parent].close if parent is not None else len(clean))
        if _content(clean[e.end:until]):  # text of the header's own after READ IN APP: not the frame this knows
            return clean, "text after READ IN APP that isn't Substack's frame"
        if post is not None:
            break
        if parent is None:
            return clean, "nothing after READ IN APP"
        node = parent
    # The header and the post are two blocks side by side, and the frame goes on after the post.
    if (e.tag, post.tag) != ("div", "div"):
        return clean, "the header and the post aren't two blocks side by side"
    if _words(clean[:elements[anchor].start]) > SUBSTACK_HEADER:
        return clean, f"over {SUBSTACK_HEADER} words before READ IN APP"
    if _words(clean) - _words(clean[post.start:post.end]) > SUBSTACK_FRAME:
        return clean, f"over {SUBSTACK_FRAME} words around the post"
    if not any(_frame_after(f, clean) for f in elements if f.start >= post.end):
        return clean, "no Like, Comment or Unsubscribe after the post"
    return _without_pitch(clean[post.start:post.end]), None


def _without_pitch(post: str) -> str:
    """A post without its opening pitch: the blocks before its first rule, with the rule, when they're short (PITCH words
    at most, fewer than what follows), hold a button that's only "Subscribe", "Subscribed", "Subscribe now" or "Upgrade to
    paid", and nothing of a post's own: no figure, table, heading or image bigger than an icon. An author's "👋 Hey
    there, I'm …" with their links, a Subscribed button and a "P.S." offer are one."""
    elements = _spans(post)
    if not elements:
        return post
    children, holder = _children(elements), None
    while len(children.get(holder, [])) == 1:  # into the wrappers that hold all of it
        only = elements[children[holder][0]]
        inner, close = (elements[holder].inner, elements[holder].close) if holder is not None else (0, len(post))
        if _content(post[inner:only.start] + post[only.end:close]) or only.tag in _Pieces.VOID:
            break
        holder = children[holder][0]
    blocks = [elements[i] for i in children.get(holder, [])]
    rule = next((n for n, b in enumerate(blocks) if b.tag == "hr" or ("<hr>" in post[b.start:b.end] and not _content(post[b.start:b.end]))), None)
    if not rule:  # none, or the post starts with it
        return post
    first, last = blocks[0], blocks[rule]
    pitch = post[first.start:last.start]
    inner = elements[holder].inner if holder is not None else 0
    if _content(post[inner:first.start]) or _words(pitch) > PITCH or _words(pitch) >= _words(post[last.end:]):
        return post
    inside = [e for e in elements if first.start <= e.start < last.start]
    if any(e.tag in _PITCH_NEVER or (e.tag == "img" and not _icon(e)) for e in inside):
        return post
    # Links only: html5ever never nests <a>, so each character is read once (a pitch of nested blocks costs no more).
    asks = any(e.tag == "a" and " ".join(_text(post[e.inner:e.close]).split()).casefold() in _PITCH_BUTTON for e in inside)
    return post[:first.start] + post[last.end:] if asks else post


def _icon(e: _Element) -> bool:
    """An image declared PITCH_ICON pixels or smaller each way; one without a size isn't."""
    sizes = [e.attrs.get(d, "") for d in ("width", "height")]
    return all(_SIZE.fullmatch(v) and int(v) <= PITCH_ICON for v in sizes)


# --- a web page: what it says about itself, and its main text -----------------------------------------------

FEED_TYPES = {"application/rss+xml", "application/atom+xml", "application/rdf+xml", "application/feed+xml", "text/xml", "application/xml"}
META_MAX = 500  # characters kept of a page's title, author or site name
_psl = PublicSuffixList()


class _Head(HTMLParser):
    """A page's <title>, its <meta> names and properties, and its <link>s, anywhere in it (some put them in the body)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.meta: dict[str, str] = {}
        self.links: list[dict[str, str]] = []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "meta" and (key := (a.get("property") or a.get("name") or "").lower()) and key not in self.meta:
            self.meta[key] = " ".join(a.get("content", "").split())
        elif tag == "link" and a.get("href"):
            self.links.append(a)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title.append(data)


def absolute(href: str, base: str) -> str | None:
    """`href` resolved against `base`: an http(s) address with a host, or None. The one such check for a page's links,
    feeds and OPML (loam.integrations.reader_feeds)."""
    try:
        url = urljoin(base, href.strip())
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme in WEB and parts.hostname else None


@dataclass(frozen=True)
class Page:
    """What a web page says about itself, and its main text, sanitised. `canonical` is the address it names as its own,
    on its own site (else the one it was fetched from)."""

    title: str
    author: str | None
    site_name: str | None
    canonical: str
    published: str | None
    summary: str
    html: str


def _site(url: str) -> str:
    """The registrable domain of an address (www.example.co.uk → example.co.uk): what a page may name as its own."""
    host = (urlsplit(url).hostname or "").lower()
    return _psl.privatesuffix(host) or host


def page_head(markup: str, url: str) -> _Head:
    head = _Head()
    try:
        head.feed(markup[:MAX_HTML])
        head.close()
    except Exception:  # broken markup: what was read so far
        pass
    return head


def feeds_of(markup: str, url: str) -> tuple[tuple[str, str], ...]:
    """The feeds a page links to (`<link rel="alternate" type="application/rss+xml" href=…>`), absolute, in order."""
    found: dict[str, str] = {}
    for a in page_head(markup, url).links:
        if "alternate" in a.get("rel", "").lower().split() and a.get("type", "").lower().split(";")[0].strip() in FEED_TYPES:
            if (href := absolute(a["href"], url)) and href not in found:
                found[href] = " ".join(a.get("title", "").split())[:META_MAX]
    return tuple(found.items())


# Where a lazy-loading page keeps an image's real address while its src is a placeholder (#124), in order.
LAZY_SRC = ("data-src", "data-lazy-src", "data-original")
_LAZY = re.compile(r"data-src|data-lazy-src|data-original|srcset", re.I)  # in a page with a lazy image: one without isn't parsed
_GIF = re.compile(r"\.gif(?:[?#]|$)", re.I)  # the address of a gif, a lazy page's usual placeholder
_DESCRIPTOR = re.compile(r"([0-9]{1,6}(?:\.[0-9]{1,6})?)[wx]")  # a candidate's width or density: always a float


def _largest(srcset: str | None) -> str | None:
    """The address of a srcset's largest candidate, by its width (else its density; none is 1x), or None. Split as the
    HTML standard splits it: an address runs to whitespace (so a CDN's `w_400,h_300` stays whole), commas at its end
    end the candidate, and its descriptors run to the next comma. One pass over its words: a page's srcset can be
    megabytes."""
    found: list[tuple[float, str]] = []
    address, size = None, 1.0
    for word in (srcset or "").split():
        if address is not None:  # a descriptor, up to a comma that ends the candidate and may start the next
            descriptor, comma, word = word.partition(",")
            if m := _DESCRIPTOR.fullmatch(descriptor):
                size = float(m[1])
            if not comma:
                continue
            found.append((size, address))
            address = None
        if url := word.lstrip(","):
            address, size = url.rstrip(","), 1.0
            if address != url:
                found.append((size, address))
                address = None
    if address is not None:
        found.append((size, address))
    return max(found, key=lambda c: c[0])[1] if found else None


def _placeholder(img) -> bool:
    """Whether an `<img>`'s src isn't its image: missing, blank, a `data:` URI, or a gif while it names a lazy address.
    staff-engineer: a placeholder at an http(s) address that isn't a gif can't be told from a real image without
    fetching it: it stays (the lazy address is lost), as any `<img>` with a real src does."""
    src = (img.get("src") or "").strip()
    lazy = any(img.get(a) for a in (*LAZY_SRC, "data-srcset"))
    return not src or src.lower().startswith("data:") or (lazy and _GIF.search(src) is not None)


def _unlazy(markup: str, url: str) -> str:
    """The page with each lazy-loaded image's src made its real address (#124): its LAZY_SRC, else the largest candidate
    of its data-srcset or srcset, else of its <picture>'s <source>s, the first that `absolute` takes against the page's
    <base href> (else `url`), as readability resolves a src. An `<img>` with a real src is left as it is. The markup
    itself, unparsed, when it names no lazy address; as it came when there's none to fix or it can't be parsed: this
    never raises, and the sanitiser still judges every address."""
    if not _LAZY.search(markup):
        return markup
    try:
        doc = lxml.html.document_fromstring(markup.encode("utf-8", "replace"), parser=lxml.html.HTMLParser(encoding="utf-8"))  # as readability parses
        base = next((a for b in doc.iter("base") if b.get("href") and (a := absolute(b.get("href"), url))), url)
        first = lambda found: next((r for f in found if f and (r := absolute(f, base))), None)  # noqa: E731
        # each <source>'s largest candidate, read once however many <picture>s hold it: libxml2 doesn't know <source> is
        # empty, so an img may sit inside one, and a page can nest pictures as deep as libxml2 allows
        sources: dict | None = None
        pictures: dict = {}  # a <picture>'s address, found once however many images it holds
        fixed = False
        for img in doc.iter("img"):
            if not _placeholder(img):
                continue
            real = first((*(img.get(a) for a in LAZY_SRC), *(_largest(img.get(a)) for a in ("data-srcset", "srcset") if img.get(a))))
            if real is None and (picture := next(img.iterancestors("picture"), None)) is not None:
                if sources is None:
                    sources = {s: first([_largest(s.get("data-srcset") or s.get("srcset"))]) for s in doc.iter("source")}
                if picture not in pictures:
                    pictures[picture] = next((sources[s] for s in picture.iter("source") if sources.get(s)), None)
                real = pictures[picture]
            if real:
                img.set("src", real)
                fixed = True
        return lxml.html.tostring(doc, encoding="unicode") if fixed else markup
    except Exception:  # markup lxml can't read (an empty page): readability gets it as it came
        return markup


def page(markup: str, url: str) -> Page:
    """A web page fetched from `url`: its title (og:title, else <title>), author, site (og:site_name, else the host),
    canonical address (on its own site), publication time and description, and its main text by readability-lxml, with links
    and images made absolute and sanitised. ValueError when it's too complex to read safely (too_complex). The text is
    empty when readability finds none (a page that needs a login or JavaScript). Lazy-loaded images get their real
    address first (_unlazy); a text gets the page's lead image (og:image, else twitter:image) at its top, its title as
    its alt, unless the text shows that image already (the same address, as image_key compares them)."""
    if too_complex(markup):
        raise ValueError("it's too complex to read safely")
    head = page_head(markup, url)
    meta = head.meta
    clip = lambda text: " ".join((text or "").split())[:META_MAX] or None  # noqa: E731
    author = clip(meta.get("author") or meta.get("article:author") or meta.get("twitter:creator"))
    if author and absolute(author, url) == author:  # article:author is often a profile page's address
        author = None
    canonical = next((h for a in head.links if "canonical" in a.get("rel", "").lower().split() and (h := absolute(a["href"], url))
                      and _site(h) == _site(url)), None)  # a page names its own address, never another site's
    try:
        main = Document(_unlazy(markup[:MAX_HTML], url), url=url).summary(html_partial=True)
    except Exception:  # readability gives up on some markup (nothing it can score): no main text
        main = ""
    clean = sanitize(main)
    if not html_text(clean).strip() and "<img" not in clean:
        clean = ""
    title = clip(meta.get("og:title") or "".join(head.title)) or ""
    lead = next((a for k in ("og:image", "twitter:image") if meta.get(k) and (a := absolute(meta[k], url))), None)
    if clean and lead:
        # sanitised alone, like every image: a tracker or a reserved address goes; compared after nh3, as `clean` is
        shown = sanitize(f'<p><img src="{entities.escape(lead)}" alt="{entities.escape(title)}"></p>')
        if (keys := image_urls(shown)) and not keys.keys() & image_urls(clean).keys():
            clean = shown + clean
    return Page(title=title, author=author,
                site_name=clip(meta.get("og:site_name")) or urlsplit(url).hostname, canonical=canonical or url,
                published=clip(meta.get("article:published_time")), summary=(clip(meta.get("og:description") or meta.get("description")) or "")[:2000],
                html=clean)
