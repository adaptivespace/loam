"""Save a web page (ADR 0028): an article from the web becomes a document in loam's own library (ADR 0025), from
the Reader's Save field, a bookmarklet, (once the web manifest exists) Android's Share, or a hook set to Save to
the Reader (loam.integrations.push), each through `save_url`.

The address is yours to give, and the page is whoever wrote it: so the fetch is the Reader images' (loam.reading_images
.fetch_public: http(s) on 80/443, public addresses as resolved, redirects checked, no cookies, size and time caps), and
what's kept of the page is its main text by readability-lxml, its lazy-loaded images by their real address and, when
it has no image, its lead image (og:image, else twitter:image) at the top, sanitised like every way in
(loam.integrations.html.page).
No headless browser: a page that needs JavaScript or a login has no text loam can read, and is kept with its title and
address all the same, saying so in its summary.

One page is one document: an address already saved (the one you gave, the one it ended at, or the canonical address
it names) answers with that document, and nothing is fetched or stored twice. Everything on the page is its author's:
data in the library like any document's, read by agents only through `reading`; nothing here wakes anyone.
"""

import asyncio
import re
import sqlite3
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from loam import db, reading, reading_images
from loam.http import ApiError, get_db
from loam.integrations import engine, html

PAGE_BYTES = 5 * 1024 * 1024  # of a page as it comes: a long article is a few hundred KB
ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"
HTML_TYPES = ("text/html", "application/xhtml+xml")
UNREADABLE = "loam couldn't read this page's text (it may need a login or JavaScript): open it at its site."
_CHARSET = re.compile(rb"""<meta[^>]{0,200}?charset=["']?([A-Za-z0-9_-]{1,40})""", re.I)


def address(url: str) -> str:
    """An address as loam keeps and compares it: without its #fragment, which names a place in the same page."""
    return url.split("#", 1)[0].strip()


def _decode(page: reading_images.Page) -> str:
    """The page's text: by its Content-Type's charset, else a <meta charset> near its start, else UTF-8 (what doesn't
    decode is replaced, never refused)."""
    found = re.search(r"charset=([A-Za-z0-9_-]{1,40})", page.headers.get("content-type", ""), re.I)
    meta = _CHARSET.search(page.body[:4096])
    for charset in (found.group(1) if found else None, meta.group(1).decode("ascii") if meta else None, "utf-8"):
        if charset:
            try:
                return page.body.decode(charset, "replace")
            except (LookupError, UnicodeError):  # a charset Python doesn't know, or one that decodes nothing (idna)
                continue
    return page.body.decode("utf-8", "replace")


async def fetch_page(env: engine.Env, url: str) -> html.Page:
    """The page at `url`, read (loam.integrations.html.page). Refused when it isn't a web page loam fetches (an
    address, a size, a type: never tried again), Failed when it couldn't be had now."""
    got = await reading_images.fetch_public(url, accept=ACCEPT, max_bytes=PAGE_BYTES, types=HTML_TYPES, transport=env.web_transport,
                                            resolve=env.web_resolve or reading_images.system_resolve)
    try:
        return html.page(_decode(got), got.url)
    except ValueError as exc:
        raise reading_images.Refused(str(exc)) from None


def saved(conn: sqlite3.Connection, urls: list[str], not_feed: int | None = None) -> str | None:
    """The id of the document of loam's own library saved from one of these addresses, or None. `not_feed`: never one
    that feed brought in (its entries may share a link, a site's home page: each is its own document). Never a book:
    a book's address is where it's sold, not a page you saved."""
    urls = list(dict.fromkeys(u for u in urls if u))
    found = conn.execute("SELECT json_extract(i.data_json, '$.id') FROM item i JOIN integration_source s ON s.id = i.source_id"
                         f" JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'library' AND i.remote_key LIKE 'doc:%'"
                         f" AND i.url IN ({','.join('?' * len(urls))}) AND coalesce(json_extract(i.data_json, '$.feed_id'), -1) != ?"
                         f" AND NOT ({reading.BOOK.format(alias='i')}) LIMIT 1",
                         (*urls, -2 if not_feed is None else not_feed)).fetchone()
    return found[0] if found else None


def keep(conn: sqlite3.Connection, now: datetime, page: html.Page, url: str, *, category: str = "article", **more) -> str:
    """The page as a new document of the library (loam.reading.add_document), under its canonical address: its id.
    One without text is kept with its title and address, its summary saying so. `more` is the library's (a feed's)."""
    return reading.add_document(conn, now, title=page.title or url, html=page.html, author=page.author, site_name=page.site_name,
                                url=address(page.canonical), category=category, summary=page.summary if page.html else UNREADABLE,
                                published_date=page.published, **more)


def save_url(conn: sqlite3.Connection, env: engine.Env, url: str, **more) -> tuple[str, bool]:
    """The document of the page at `url`: (its id, whether it was saved now). One saved from that address before is it,
    and nothing is fetched (an address that redirects is fetched again before its canonical one finds it: only that one
    is kept). `more`: the new document's own keys (a hook's `hook_id`). 422 when loam doesn't fetch it (an address that
    isn't public, not http(s), too large, not a web page), 502 when it couldn't be fetched now; either stores nothing.
    Called from a worker thread, where no event loop runs: the fetch gets its own."""
    url = address(url)
    if (found := saved(conn, [url])) is not None:
        return found, False
    try:
        page = asyncio.run(fetch_page(env, url))
    except reading_images.Refused as exc:
        raise ApiError(422, "refused", f"loam doesn't fetch that: {exc}") from None
    except reading_images.Failed as exc:
        raise ApiError(502, "unreachable", f"loam couldn't fetch that page: {exc}") from None
    with db.write(conn):  # the same page saved twice at once is one document
        if (found := saved(conn, [url, address(page.canonical)])) is not None:
            return found, False
        return keep(conn, env.now(), page, url, **more), True


# --- HTTP: yours alone (/ui/api) ---------------------------------------------------------------------------------------

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class SaveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


def _answer(conn: sqlite3.Connection, doc_id: str, saved_now: bool) -> dict:
    doc = reading.document_row(conn, doc_id)
    return {"document": reading.details_json(conn, doc), "saved": saved_now, "readable": bool(reading.stored_text(conn, doc))}


@owner_router.post("/reading/save")
def save(conn: Conn, request: Request, response: Response, body: SaveIn) -> dict:
    """Save the page at `url` into the library (save_url): 201 with the document, or 200 with the one saved from that
    address before. 422 when loam doesn't fetch it, 502 when it couldn't be fetched now."""
    doc_id, saved_now = save_url(conn, request.app.state.integrations, body.url)  # a sync route: in a worker thread
    if saved_now:
        response.status_code = 201
    return _answer(conn, doc_id, saved_now)
