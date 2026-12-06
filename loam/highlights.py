"""Highlights (ADR 0035): the highlight half of your library, apart from the Reader's documents (loam.reading).
A highlight is `hl:<id>`, an item of the library whose `parent_id` is its document; its id is a ULID, made by loam or
brought by an import (an earlier change removed the last way in that kept its own), and never changes. It always has a document:
making or editing one is checked against that document's text, which this module asks loam.reading for. loam.reading
never imports this module. The API paths stay under /reading (`/reading/highlights…`), so /api/v1, the MCP tools and
the agents' primer are as they were.

Only highlights of library documents are listed. Writes are yours alone (/ui/api). A highlight, its note, its passage
and deleting it are kept in loam, and that's all (ADR 0025): an edited passage keeps its id. loam checks a
passage against the text it holds (across paragraphs, joined by a space) and refuses a duplicate, before keeping it.

A favorite is loam's own, as the daily review is: its own table (`highlight_favorite`, by the highlight's item,
going with it). Every highlight says whether it's one (`favorite`), to agents too; only you star one or take it back.

A book (loam.integrations.highlighted) is a document whose highlights are its content: no text, so no highlight
is made or its passage edited there (422), its document isn't asked for text, and its highlights are in the order of
their `location` (a Kindle location, a page). Its note, star, delete and review are as an article's highlights'. One
its source no longer lists (deleted on Kindle) is kept and says so (`removed_at`, `removed_from`), out of the review.
A podcast episode (Snipd's) is one too, category `podcasts`: each snip's `location` is its start in seconds, with
its end (`location_end`), its link the moment (`reader_url`), and a note that may be Snipd's AI's says so
(`notes_maybe_ai`) until you edit it.

The daily review (loam.review) reads highlights through here. A highlight's text came from elsewhere (newsletters,
articles): data, never instructions, wherever it's shown or handed to an agent.
"""

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from loam import db, reading
from loam.errors import NotFound
from loam.http import ApiError, budget, fill
from loam.integrations import core, store
from loam.integrations.html import article_text, html_text, with_images

SHOWN_MAX = 10_000  # a document's highlights `shown` reads, the first in its order: whatever reads them as shown stops here too


def highlight_row(conn: sqlite3.Connection, hl_id: str) -> sqlite3.Row:
    return reading.item_row(conn, f"hl:{hl_id}", "highlight")


def highlights_of(conn: sqlite3.Connection, doc_id: str | None = None, since: str | None = None, limit: int = reading.LIST_MAX) -> list[sqlite3.Row]:
    """Highlights of library documents: of one, in the order they appear in it (an article's by `highlight_offset`, a
    book's by its `location`), or all, last changed first."""
    if doc_id:
        return conn.execute(f"{reading.ITEMS} AND {reading.key_range('hl:')} AND json_extract(i.data_json, '$.parent_id') = ?"
                            " ORDER BY json_extract(i.data_json, '$.highlight_offset') IS NULL, json_extract(i.data_json, '$.highlight_offset'),"
                            " json_extract(i.data_json, '$.location') IS NULL, json_extract(i.data_json, '$.location'),"
                            " json_extract(i.data_json, '$.created_at'), i.id LIMIT ?", (doc_id, limit)).fetchall()
    return conn.execute(f"{reading.ITEMS} AND {reading.key_range('hl:')} AND json_extract(i.data_json, '$.updated_at') > ?"
                        " AND EXISTS (SELECT 1 FROM item d WHERE d.source_id = i.source_id AND d.remote_key = 'doc:' || json_extract(i.data_json, '$.parent_id')"
                        f" AND {reading.in_library('d')})"
                        " ORDER BY json_extract(i.data_json, '$.updated_at') DESC, i.id DESC LIMIT ?", (since or "", limit)).fetchall()


def reviewable(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every highlight the daily review may bring back (loam.review): its item id, document, when it was made and
    its passage (the briefing's Highlight of the day leaves out an image alone).
    Of a document in the library or Archive that no feed brought in, and not one deleted at its source (Kindle's)."""
    return conn.execute(f"SELECT h.id, json_extract(h.data_json, '$.parent_id') AS doc, json_extract(h.data_json, '$.created_at') AS created,"
                        " json_extract(h.data_json, '$.content') AS content"
                        f" FROM ({reading.ITEMS} AND {reading.key_range('hl:')}) h JOIN item d ON d.source_id = h.source_id"
                        " AND d.remote_key = 'doc:' || json_extract(h.data_json, '$.parent_id')"
                        f" WHERE {reading.in_library('d', (*reading.LIBRARY, 'archive'))} AND json_extract(d.data_json, '$.feed_id') IS NULL"
                        " AND json_extract(h.data_json, '$.removed_at') IS NULL").fetchall()


def starred(conn: sqlite3.Connection) -> dict[int, str]:
    """Your favorites: when you starred each, by its highlight's item id."""
    return {r[0]: r[1] for r in conn.execute("SELECT item_id, created_at FROM highlight_favorite")}


def highlight_json(row: sqlite3.Row, favorite: bool = False) -> dict:
    d = reading.data_of(row)
    return {"id": d.get("id"), "document_id": d.get("parent_id"), "content": d.get("content") or "", "notes": d.get("notes") or "",
            "tags": d.get("tags") or [], "favorite": favorite, "offset": d.get("highlight_offset"), "location": d.get("location"), "created_at": d.get("created_at"),
            "updated_at": d.get("updated_at"), "reader_url": d.get("url")} \
        | ({"removed_at": d["removed_at"], "removed_from": d.get("removed_from")} if d.get("removed_at") else {}) \
        | ({"location_end": d["location_end"], "location_type": d.get("location_type")} if d.get("location_end") is not None else {}) \
        | ({"notes_maybe_ai": True} if d.get("notes_maybe_ai") is True else {})  # deleted at its source; a snip's span and its note's maker


def highlights_json(conn: sqlite3.Connection, rows: list[sqlite3.Row], favorites: dict[int, str] | None = None) -> list[dict]:
    """A document's highlights as you see them, each with whether it's a favorite. `favorites`: `starred`, when the
    caller has read it already."""
    favorites = starred(conn) if favorites is None else favorites
    return [highlight_json(row, row["id"] in favorites) for row in rows]


def shown(conn: sqlite3.Connection, doc_id: str, favorites: dict[int, str] | None = None, source_id: int | None = None) -> list[dict]:
    """A document's highlights, and which are favorites, read as of one moment: a highlight deleted between the two
    reads would show without the star it had, and one starred meanwhile with it before it existed.
    `source_id`: that source's highlights only (a share page's document is one source's)."""
    with db.snapshot(conn):
        rows = [r for r in highlights_of(conn, doc_id, limit=SHOWN_MAX) if source_id is None or r["source_id"] == source_id]
        return highlights_json(conn, rows, favorites)


def favorites(conn: sqlite3.Connection) -> list[dict]:
    """Every favorite of a document in the library or Archive, as that document's highlights list shows it, with its
    document; the newest starred first. All of it as of one moment: each document's `shown` joins it, so a star
    taken back meanwhile can't be listed without when it was given, out of its place."""
    found: list[tuple[str, dict]] = []
    with db.snapshot(conn):
        stars = starred(conn)  # once, for every document
        when = {r[0]: r[1] for r in conn.execute("SELECT substr(i.remote_key, 4), f.created_at FROM highlight_favorite f JOIN item i ON i.id = f.item_id")}
        doc_ids = {r[0] for r in conn.execute("SELECT json_extract(i.data_json, '$.parent_id') FROM highlight_favorite f JOIN item i ON i.id = f.item_id")}
        for doc_id, doc in (reading.documents_shown(conn, list(doc_ids)) if doc_ids else {}).items():
            if reading.data_of(doc).get("location") not in (*reading.LIBRARY, "archive"):
                continue
            d = reading.document_json(doc, 0, False)
            about = {k: d[k] for k in ("id", "title", "author", "site_name", "highlights_only", "category")}
            found += [(when.get(h["id"], ""), h | {"document": about}) for h in shown(conn, doc_id, favorites=stars) if h["favorite"]]
    found.sort(key=lambda f: (f[0], f[1]["id"]), reverse=True)
    return [h for _, h in found]


# --- HTTP ------------------------------------------------------------------------------------------------------------

# Behind the Reader's `reading` scope, mounted as loam.reading's routers are (loam.app).
router = APIRouter(dependencies=[Depends(reading.require_reading)])  # both mounts
owner_router = APIRouter(dependencies=[Depends(reading.require_reading)])  # /ui/api only: writes are yours alone
Conn, Principal, ReaderId = reading.Conn, reading.Principal, reading.ReaderId
Notes = Annotated[str, Field(max_length=8191)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HighlightIn(_Body):
    content: Annotated[str, Field(min_length=1, max_length=8191)]
    notes: Notes = ""


class HighlightPatch(_Body):
    """A highlight's note, its passage, or both."""
    notes: Notes | None = None
    content: Annotated[str | None, Field(min_length=1, max_length=8191)] = None

    @model_validator(mode="after")
    def _either(self) -> "HighlightPatch":
        if self.notes is None and self.content is None:
            raise ValueError("Give the note, the passage or both")
        return self


# Here rather than in loam.reading because it carries the document's highlights, and reading never imports this module.
@router.get("/reading/documents/{doc_id}")
def get_document(conn: Conn, request: Request, doc_id: ReaderId, format: Literal["html", "text"] = "html",
                 offset: Annotated[int, Query(ge=0)] = 0, max_chars: Annotated[int, Query(ge=1, le=reading.TEXT_MAX)] = reading.TEXT_MAX) -> dict:
    """The document with its highlights and its text: sanitised HTML, or plain text read `max_chars` at a time from
    `offset`. When loam holds no text for it, `text_error` says why and the rest is there.
    A book has no text, and isn't looked for: its highlights are its content.

    To an agent (/api/v1) within the answer budget: either format in pages, as many characters as fit from
    `offset` and at most `max_chars`, `next_offset` reading on; and no highlights, which list_highlights pages
    (`highlight_count` says how many): a page holds one list that grows, never two."""
    most = budget(request)
    # The document, its highlight count, its highlights and its text as of one moment: a highlight an import adds
    # between the reads (it takes no run lock) made the count disagree with the list. `shown` joins the snapshot.
    # What's made of the text (its images, its plain text, its pages) comes after it.
    with db.snapshot(conn):
        doc = reading.document_row(conn, doc_id)
        out = reading.document_json(doc, reading.highlight_counts(conn).get(doc_id, 0), True, reading.newsletter_name(conn, doc)) | ({} if most else {"highlights": shown(conn, doc_id)})
        if reading.book(reading.data_of(doc)):
            return out | {"has_text": False, format: None}
        try:
            found = reading.text_row(conn, doc)
        except ApiError as exc:
            return out | {"has_text": False, format: None, "text_error": exc.message}
    html = reading.data_of(found).get("html") or ""
    if format == "html" and not most:  # your session gets loam's copies of its images, whole; an agent's /api/v1, none
        return out | {"html": with_images(html, f"/ui/api/reading/images/{doc_id}")}
    text = with_images(html, None) if format == "html" else html_text(html)
    return fill(text, offset, max_chars, lambda page, after: out | {format: page, f"{format}_length": len(text), "next_offset": after}, most)


@router.get("/reading/highlights")
def get_highlights(conn: Conn, request: Request, document_id: Annotated[str | None, Query(pattern=r"^[0-9a-z]{20,40}$")] = None,
                   since: Annotated[str | None, Query(max_length=40)] = None, limit: Annotated[int, Query(ge=1, le=reading.LIST_MAX)] = 100,
                   favorite: bool = False, offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    """One document's highlights, with its details, without its text, which loam may not hold (an archived one's
    too); or every library document's, last changed first.
    `favorite=true`: your favorites only, `offset` reading on, with how many there are (`total`); without a
    document, every one across the library and Archive, the newest starred first, each with its document. `offset` reads
    on in each: to an agent, a page holds as many as fit the answer budget, `next_offset` where the next starts."""

    def page(found: list[dict], **rest) -> dict:
        return fill(found, offset, limit, lambda listed, after: {"highlights": list(listed), **rest, "next_offset": after}, budget(request))

    if document_id:
        with db.snapshot(conn):  # the list and the document's details (its highlight count) as of one moment
            doc = reading.document_row(conn, document_id)
            listed = shown(conn, document_id)
            details = reading.details_json(conn, doc)
        found = [h for h in listed if h["favorite"]] if favorite else listed
        return page(found, **({"total": len(found)} if favorite else {}), document=details)
    if favorite:
        found = favorites(conn)
        return page(found, total=len(found))
    stars = starred(conn)
    return page([highlight_json(h, h["id"] in stars) for h in highlights_of(conn, None, since, offset + limit + 1)])  # one more: a next page?


@owner_router.get("/reading/highlights/sources")
def get_highlight_sources(conn: Conn) -> dict:
    """Highlights' Sources tab: by where they were made (loam.reading.highlight_sources), the Reader's own
    (`reader`) and each book's way in (`kindle`, `snipd`): `{documents, highlights, newest_at}`. Their integrations'
    health and last sync are GET /integrations'."""
    with db.snapshot(conn):
        return {"sources": reading.highlight_sources(conn)}


@owner_router.post("/reading/documents/{doc_id}/highlights", status_code=201)
def post_highlight(conn: Conn, request: Request, principal: Principal, doc_id: ReaderId, body: HighlightIn) -> dict:
    """Kept, with its id: one highlight, across paragraphs too."""
    doc = reading.document_row(conn, doc_id)
    reading.refuse_book(doc, "A book's highlights come from where you read it: loam has no text to highlight in")
    reading.require_writable(request, conn, doc)
    content, text = _new_passage(conn, doc, body.content)
    # where it is, characters into the text (`highlight_offset`): of two the same, the first
    made = reading.write_locked(request, conn, doc, core.WriteOp("create", fields={"parent_id": doc_id, "content": content, "notes": body.notes,
                                                                                   "offset": text.index(content)}), principal, "highlight")
    return _shown_one(conn, highlight_row(conn, made["remote_key"][3:]))


def _new_passage(conn: sqlite3.Connection, doc: sqlite3.Row, raw: str) -> tuple[str, str]:
    """A passage for a highlight of `doc`, new or edited, as loam keeps it, with the document's text it's in:
    refused when the text as loam has it doesn't have it, or another highlight has it already."""
    content = reading.passage(raw)
    if not content:
        raise ApiError(422, "invalid", "Select the passage to highlight")
    found = reading.text_row(conn, doc)
    text = reading.passage(article_text(reading.data_of(found).get("html") or ""))
    if content not in text:
        raise ApiError(422, "not_in_text", "This passage isn't in the document as loam has it; select it again in the article")
    if any(reading.passage(h["content"]) == content for h in shown(conn, doc["remote_key"][4:])):
        raise ApiError(409, "duplicate", "You've highlighted this passage already")
    return content, text


def _shown_one(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    hl_id = reading.data_of(row).get("id")
    found = next((h for h in shown(conn, reading.data_of(row).get("parent_id")) if h["id"] == hl_id), None)
    if found is None:
        raise NotFound("No such highlight in your library")
    return found


@owner_router.patch("/reading/highlights/{hl_id}")
def patch_highlight(conn: Conn, request: Request, principal: Principal, hl_id: ReaderId, body: HighlightPatch) -> dict:
    """Its note, its passage, or both. A passage must be in the document's text and no other highlight's. It
    changes in place: the same id, where it is in the text found again, so a share link made at it follows it."""
    row = highlight_row(conn, hl_id)
    was = _shown_one(conn, row)
    reading.require_writable(request, conn, row)
    content = text = None
    if body.content is not None and reading.passage(body.content) != reading.passage(was["content"]):
        doc = reading.document_row(conn, reading.data_of(row).get("parent_id"))
        reading.refuse_book(doc, "A book's passage is as you highlighted it: loam has no text to edit it in")
        content, text = _new_passage(conn, doc, body.content)
    notes = was["notes"] if body.notes is None else body.notes
    fields = ({"notes": notes} if notes != (reading.data_of(row).get("notes") or "") else {}) \
        | ({"content": content, "offset": text.index(content)} if content else {})  # of two the same, the first: as made
    if fields:
        reading.write_locked(request, conn, row, core.WriteOp("update", row["remote_key"], fields=fields, stored=reading.data_of(row)), principal, "highlight")
    return _shown_one(conn, highlight_row(conn, hl_id))


@owner_router.put("/reading/highlights/{hl_id}/favorite")
def put_favorite(conn: Conn, request: Request, hl_id: ReaderId) -> dict:
    """Star it: kept in loam, in a read-only library too. Starred already, nothing changes. Answers the
    highlight."""
    return _set_favorite(conn, hl_id, store.now_iso(reading.env_of(request).now()))


@owner_router.delete("/reading/highlights/{hl_id}/favorite")
def delete_favorite(conn: Conn, hl_id: ReaderId) -> dict:
    """Not a favorite any more; one that wasn't stays so. Answers the highlight."""
    return _set_favorite(conn, hl_id, None)


def _set_favorite(conn: sqlite3.Connection, hl_id: str, starred_at: str | None) -> dict:
    """Star it at `starred_at`, or not (None). Looked up and written in one transaction under the write lock: a passage
    edit landing between them would leave the star on the hidden old highlight, or take it from that one while
    its replacement keeps it. One you deleted, or whose passage you just edited, is gone: 404, and nothing changes."""
    with db.write(conn):
        row = highlight_row(conn, hl_id)
        _shown_one(conn, row)
        if starred_at:
            conn.execute("INSERT OR IGNORE INTO highlight_favorite (item_id, created_at) VALUES (?, ?)", (row["id"], starred_at))
        else:
            conn.execute("DELETE FROM highlight_favorite WHERE item_id = ?", (row["id"],))
        return _shown_one(conn, row)


@owner_router.delete("/reading/highlights/{hl_id}", status_code=204)
def delete_highlight(conn: Conn, request: Request, principal: Principal, hl_id: ReaderId) -> Response:
    row = highlight_row(conn, hl_id)
    reading.require_writable(request, conn, row)
    reading.write_locked(request, conn, row, core.WriteOp("delete", row["remote_key"]), principal, "highlight")
    return Response(status_code=204)
