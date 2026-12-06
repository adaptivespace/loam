"""The `kindle` kind (ADR 0034): your Kindle highlights, pushed by loam's browser extension, which
reads Amazon's notebook in your logged-in browser. Amazon has no API, and loam never holds your Amazon login: the
extension is a courier, and loam reads the page itself (loam.integrations.kindle_notebook).

It's a declared kind: its way in is push (`ways_in`), it signs in with a push token (loam.integrations.push), and its
items are the document-with-highlights shape's (loam.integrations.highlighted): each book a `doc:` of the library's
source, `highlights_only`, its highlights `hl:` under it. The integration holds the push tokens, the sync log, health
and its lock; nothing is stored in its own source, and loam never runs it (no pull).

- **A push is one notebook page** (`Push`: its address and its HTML, at most `push_limit` bytes in all). The library
  page answers each book's first page; a book's page brings its highlights and answers its next page, if it has one.
- **A book is found by its ASIN** (`kindle`, `<ASIN>`), so one an import brought over is that book; a highlight by
  its place and passage (kindle_notebook.key), and one the book has already, the same passage at the same place, is that
  one (its favorite, review and note kept), never a copy.
- **Its pages are a listing:** at a book's last page, its highlights Kindle listed before and not now are marked
  "Deleted on Kindle", never deleted (highlighted.Listing).
- **The extension's check** (`check`, `loam kindle-check`, docs/OPERATIONS.md J11): the pages the extension saved once,
  before its first sync, read as a push reads them and matched as a push would match them, changing nothing: whether
  loam reads your real notebook as its fixtures (tests/fixtures/kindle/) have it, and whether Kindle's locations are
  those of the highlights an import brought, which adopting them relies on.
"""

import sqlite3
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from loam.integrations import core, highlighted
from loam.integrations import kindle_notebook as notebook
from loam.integrations.highlighted import Book, Listing, Mark

WAY = "kindle"  # its keys in reading_origin: a book's ASIN (as imported books keep it), a highlight's notebook.key
NAME = "Kindle"  # as a highlight it no longer lists says: "Deleted on Kindle"
PUSH_LIMIT = 2 * 1024 * 1024  # bytes of one push's whole JSON body, its HTML escaped: a notebook page is a few hundred kB


class KindleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KindlePush(BaseModel):
    """One notebook page as the extension fetched it: its address (where loam answers the next ones) and its HTML. Its
    size is the body's, PUSH_LIMIT in all, checked before it's parsed (loam.integrations.push)."""

    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=16384)  # a token and a limit state of up to 2,048 characters each (notebook.TOKEN), each encoded as up to 3
    html: str


class Kindle:
    name = "kindle"
    capabilities = frozenset({"read"})
    item_type = "reading"
    sync_mode = "delta"
    Config = KindleConfig
    secret_fields = ()
    single = "its books are your library's, whichever browser pushes them"
    ways_in = frozenset({"push"})
    signin = "push_token"
    shapes = frozenset({"document_with_highlights"})
    Push = KindlePush
    push_limit = PUSH_LIMIT
    rate_limited = False  # only your browser's extension pushes, up to 200 pages a sync (extension/kindle/courier.js MAX_PAGES)
    push_hosts = notebook.HOSTS  # where a push comes from, and the only hosts its answers name

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        return []  # no sources: its books are the library's

    def push(self, ctx: core.Ctx, payload: KindlePush) -> core.Pushed:
        return pushed(payload)


def pushed(payload: KindlePush) -> core.Pushed:
    """The page read (kindle_notebook.read), as books of the shape and the pages to fetch next. Unreadable when it's not
    a page of Amazon's notebook loam knows."""
    at = notebook.address(payload.url)
    page = notebook.read(payload.html, at)
    if isinstance(page, notebook.LibraryPage):
        return core.Pushed(fetch=tuple(notebook.page_url(at.host, asin) for asin in page.asins))
    marks = tuple(Mark(notebook.key(page.asin, a), a.passage, notes=a.note, location=a.location, location_type=a.location_type)
                  for a in page.annotations)
    following = notebook.page_url(at.host, page.asin, page.next, page.limit_state) if page.next else None
    listing = Listing(page.token, page.next, notebook.page_url(at.host, page.asin), NAME, following, partial=bool(page.withheld))  # the next page: not for a book you deleted
    book = Book(WAY, page.asin, page.title or "", marks, author=page.author, origin=WAY, asin=page.asin, cover_url=page.cover_url,
                listing=listing)
    return core.Pushed(documents=(book,))


# --- the extension's check (docs/OPERATIONS.md J11) ----------------------------------------------------------------------------

# What the check found, as its exit code: the worst of them (scripts/kindle-extension.sh --check says what each means).
FINE, MOVED, UNREADABLE, DIFFERS = 0, 3, 4, 5
_WORSE = (FINE, DIFFERS, MOVED, UNREADABLE)  # from least to most
SYNC_PAGES = 200  # the most pages the extension reads in one sync (extension/kindle/courier.js MAX_PAGES)


class Saved(BaseModel):
    """What the extension's Options → Check saved (loam-kindle-check.json): how it read Amazon (`background`: a
    background fetch carried your Amazon session; `tab`: only the notebook's open tab did, the spike's question) and the
    pages as it would push them, the library's and each book's first."""

    model_config = ConfigDict(extra="forbid")
    via: Literal["background", "tab"]
    pages: list[KindlePush] = Field(min_length=1, max_length=1000)


def _library_source(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The library's source, as it is: None while there's none. A check never makes one (reading.ensure_library would)."""
    return conn.execute("SELECT s.* FROM integration_source s JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'library'"
                        " ORDER BY s.id").fetchone()


def _elsewhere(marks: list[Mark], have: list[highlighted.Held]) -> list[tuple[int | float, int | float]]:
    """Of the highlights a push would bring as new, those whose passage the book has at another location: (Kindle's
    location, loam's). Each would be a second copy."""
    out = []
    for m in marks:
        there = next((h.location for h in have if h.passage == highlighted.passage(m.content) and None not in (h.location, m.location)
                      and h.location != m.location), None)
        if there is not None:
            out.append((m.location, there))
    return out


def check(conn: sqlite3.Connection, text: str, say: Callable[[str], None] = print) -> int:
    """The saved pages read as a push reads them, and each book's highlights matched as a push would match them
    (highlighted.resolve), changing nothing. It prints no passage: counts, locations, titles and ASINs. Returns the worst
    found: FINE; DIFFERS (read, but not as the fixtures have it, or a library larger than one sync reads: it works, and
    the fixtures or the cap want changing); MOVED (Kindle
    places a highlight loam has at another location: a sync would bring it twice); UNREADABLE (a page loam can't read).
    ValueError when it isn't the extension's file."""
    try:
        saved = Saved.model_validate_json(text)
    except ValidationError as exc:
        raise ValueError(f"that isn't the file the extension's Check saves ({exc.errors()[0]['msg']})") from None
    worst = FINE

    def found(level: int, line: str) -> None:
        nonlocal worst
        worst = max(worst, level, key=_WORSE.index)
        say(line)

    say("Read by a background fetch: it carries your Amazon session in this browser, so syncing needs no open tab."
        if saved.via == "background" else
        "Read from the notebook's open tab: a background fetch was signed out in this browser, so it syncs while a notebook tab is open.")
    source, same_place, moved, compared, books, later, books_read = _library_source(conn), 0, 0, 0, 0, 0, 0
    for n, payload in enumerate(saved.pages, 1):
        try:
            got = pushed(payload)
        except core.Unreadable as exc:
            found(UNREADABLE, f"Page {n}: loam can't read it: {exc}")
            continue
        if not got.documents:
            books = max(books, len(got.fetch))
            found(FINE if got.fetch else DIFFERS, f"The library: {len(got.fetch)} books." if got.fetch else
                  "The library: no books, where the fixture's has three. Amazon lists none for you, or its library changed.")
            continue
        [book] = got.documents
        books_read += 1
        later += book.listing.next is not None
        root = notebook.parse_html(payload.html)
        hidden = sum(1 for _ in root.find_all(id="kp-annotation-location", tag="input"))
        missing = [what for what, there in (("title", book.title), ("author", book.author), ("cover", book.cover_url),
                                            ("limit state", root.find(cls="kp-notebook-content-limit-state", tag="input"))) if not there]
        say(f"“{book.title or 'Untitled'}” ({book.key}): {len(book.marks)} highlights on its first page,"
            f" {sum(m.location_type == 'location' for m in book.marks)} at a Kindle location,"
            f" {sum(m.location_type == 'page' for m in book.marks)} on a page, {sum(m.location is None for m in book.marks)} unplaced;"
            f" {'a next page' if book.listing.next else 'no next page'}.")
        if missing:
            found(DIFFERS, f"  Differs from the fixtures: no {', no '.join(missing)} where they have one.")
        if not notebook.rows(root.find(id="kp-notebook-annotations")):  # read() found the pane
            found(DIFFERS, "  Differs from the fixtures: no annotation on its first page, though the library lists the book"
                           " (it lists only books with some): Amazon's rows may have changed.")
        if hidden < len(book.marks):
            found(DIFFERS, f"  Differs from the fixtures: {len(book.marks) - hidden} highlights without Kindle's hidden location"
                           " field; their place came from the header's words.")
        brought = highlighted.resolve(conn, source, book)
        if brought.state in ("new", "empty"):
            say("  Not in loam yet: nothing to compare.")
            continue
        if brought.state == "deleted":
            say("  You deleted it in loam: a sync leaves it deleted.")
            continue
        here = sum(1 for m, h in brought.dupes if h.location is not None and h.location == m.location)
        elsewhere = _elsewhere(brought.marks, highlighted.held(conn, source, brought.document))
        compared, same_place, moved = compared + 1, same_place + here, moved + len(elsewhere)
        say(f"  In loam: {here} at the same location, {len(brought.dupes) - here} the same passage where one has no location,"
            f" {len(elsewhere)} the same passage at another location, {len(brought.marks) - len(elsewhere)} new on Kindle.")
        for kindle_at, loam_at in elsewhere[:5]:
            say(f"    Kindle's location {kindle_at:g}, loam's {loam_at:g}")
    if 1 + books + later > SYNC_PAGES:  # at least: the library, each book's first page, a second for those that have one
        found(DIFFERS, f"Your library takes at least {1 + books + later} pages, more than the {SYNC_PAGES} one sync reads: the books"
                       " and pages after them would be left out of every sync.")
    if moved:
        found(MOVED, f"Kindle's locations aren't loam's for {moved} highlights: a sync would bring each again, beside the one"
                     " loam has.")
    elif same_place:
        say(f"Kindle's locations are the ones loam has ({same_place} highlights at the same place): a sync takes them over,"
            " none twice.")
    elif books_read and not compared:
        say("No book here is one loam has: nothing to compare, and nothing a sync could double.")
    if worst in (FINE, MOVED):
        say("loam reads your notebook as its fixtures (tests/fixtures/kindle/) have it.")
    return worst
