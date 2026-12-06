"""The `library` kind (ADR 0025): the Reader's library, loam's own. It has no remote: nothing syncs, and nothing
is sent anywhere.

Its items are `doc:<id>`, `text:<id>` and `hl:<id>` in one source, `library`, made by `document`, `text` and
`highlight` below. They keep the field names of the library an instance detached from Readwise Reader, which
became this one by its kind changing, every item keeping its id; an earlier change removed that kind. A new id is a ULID loam makes,
lowercase, and never reused.

Documents come in by loam's own ways in (the Reader's mailbox; Save; feeds), through `document_items`.
One from the inbox has its mail's `message_id` (a hash of the mail: loam.integrations.reader_inbox.newsletter), so a mail
seen again makes no second document; one from a feed its feed's source id, `feed_id`, so the Reader marks and filters it
by its feed. A book a way in brought with its highlights (loam.integrations.highlighted) is `highlights_only`: it has
no `text:`, its highlights are its content, and it says where it came from (`origin`), with its `asin` and `cover_url`. A
web page a Desk editor published is `origin` `desk`, and goes to Archive, never the Inbox.
They're loam's own keys (OWN), given apart, never read from a document's fields. `write`
does the Reader's changes, here and nowhere else: a highlight, its note, its passage and deleting it; moving a
document to Archive and back to the Inbox; marking it read; deleting it. Archive keeps a document's text: there's
nowhere to fetch it from again.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from loam import goals
from loam.integrations.core import ConfigError, Ctx, Item, PullResult, SourceInfo, SourceState, Window, WriteOp, Written
from loam.integrations.html import html_text, sanitize

SOURCE_ID = "library"
SOURCE = SourceInfo(SOURCE_ID, "Library", writable_hint=True)
TITLE_MAX, SUMMARY_MAX = 500, 2000


# --- what loam keeps of a document and a highlight -------------------------------------------------------------------


def when(value: Any) -> datetime | None:
    """An ISO time as UTC, or None."""
    try:
        return datetime.fromisoformat(str(value)).astimezone(UTC) if value else None
    except ValueError:
        return None


def _tags(value: Any) -> list[str]:
    """Reader sends a document's tags as {name: {...}}; loam keeps the names."""
    names = value.keys() if isinstance(value, dict) else value if isinstance(value, list) else []
    return sorted(str(n)[:100] for n in names)[:50]


def web(url: Any) -> str | None:
    """A web address (http or https), else None: the only kind a document, a highlight or a book's cover links to."""
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


# loam's own keys of a document, kept through every write. `hook_id`: the hook that saved it, for its cap.
OWN = ("message_id", "feed_id", "highlights_only", "origin", "asin", "cover_url", "sender", "unsubscribe", "hook_id")
DOC_FIELDS = ("id", "title", "author", "site_name", "summary", "category", "location", "word_count", "reading_progress",
              "first_opened_at", "saved_at", "published_date", "url", "source_url", "updated_at")


def document(d: dict, message_id: str | None = None, feed_id: int | None = None, **own: Any) -> Item:
    """`doc:<id>`. Its data keeps Reader's own field names (`url` is the document in Reader), so it rebuilds from them.
    `message_id`, the inbox's, `feed_id`, a feed's, and a book's own keys (`own`, the rest of OWN)
    only when given: never from `d`, so a document's data is as it was."""
    data = {k: d.get(k) for k in DOC_FIELDS} | {"tags": _tags(d.get("tags"))}
    data["title"] = (d.get("title") or "").strip()[:TITLE_MAX]
    data["summary"] = (d.get("summary") or "")[:SUMMARY_MAX]
    if message_id:
        data["message_id"] = message_id
    if feed_id is not None:
        data["feed_id"] = feed_id
    for k, v in own.items():
        if k not in OWN:
            raise TypeError(f"{k!r} isn't one of a document's own keys")
        if v is not None:
            data[k] = v
    return Item(f"doc:{d['id']}", data["title"] or "Untitled", starts_at=when(d.get("saved_at")), url=web(d.get("source_url")),
                etag=d.get("updated_at"), data=data)


def text(d: dict) -> Item:
    """`text:<id>`: the document's HTML, sanitised (loam.integrations.html): structure, text and links only."""
    html = d.get("html_content")
    return Item(f"text:{d['id']}", "", data={"html": sanitize(html) if isinstance(html, str) else ""})


def highlight(d: dict) -> Item:
    """`hl:<id>`. A book's highlight has no `highlight_offset`: where it is in the book is its `location` and
    `location_type` (a Kindle location, a page, an order), kept only when given, so an article's is as it was.
    So are `removed_at` and `removed_from`: deleted at its source (Kindle), marked, never deleted
    (loam.integrations.highlighted), kept through your edits; and a snip's `location_end` (its end, as
    `location` its start) and `notes_maybe_ai` (its note may be Snipd's AI's), which your edit of the note ends."""
    content = d.get("content") or ""
    data = {"id": d["id"], "parent_id": d.get("parent_id"), "content": content, "notes": d.get("notes") or "", "tags": _tags(d.get("tags")),
            "highlight_offset": d.get("highlight_offset"), "url": d.get("url"), "created_at": d.get("created_at"), "updated_at": d.get("updated_at")}
    data |= {k: d[k] for k in ("location", "location_type", "location_end", "removed_at", "removed_from") if d.get(k) is not None}
    if d.get("notes_maybe_ai") is True and data["notes"]:
        data["notes_maybe_ai"] = True
    return Item(f"hl:{d['id']}", " ".join(content.split())[:200], url=web(d.get("url")), etag=d.get("updated_at"), data=data)


# --- the kind -----------------------------------------------------------------------------------------------------------


def _own(stored: dict) -> dict:
    return {k: stored[k] for k in OWN if stored.get(k) is not None}


def told(stored: dict) -> dict:
    """The stored document without loam's own mark of an open (`opened_in_loam`, loam.reading.post_opened): for a
    write that sets Reader's (`first_opened_at`), which is what the mark was waiting for."""
    return {k: v for k, v in stored.items() if k != "opened_in_loam"}


def document_with(stored: dict, **changed) -> Item:
    """The stored document with these fields changed and everything else as it was: its own keys, and the marks kept
    beside Reader's fields (`opened_in_loam`, loam.reading.post_opened), which `document` alone would drop. Every
    write that rebuilds a document goes through it: a move, a read mark, a new text."""
    doc = document({**stored, **changed}, **_own(stored))
    doc.data.update({k: v for k, v in stored.items() if k not in doc.data})
    return doc


def new_id() -> str:
    return goals.new_ulid().lower()


def document_items(*, title: str, html: str, saved_at: datetime, now: datetime, author: str | None = None, site_name: str | None = None,
                   url: str | None = None, category: str = "article", summary: str = "", published_date: str | None = None,
                   message_id: str | None = None, feed_id: int | None = None, sender: str | None = None, origin: str | None = None,
                   location: str = "new", unsubscribe: dict | None = None, hook_id: int | None = None) -> list[Item]:
    """A new document in the Inbox (or `location`: `archive`), with its text, the HTML sanitised. `url` is where it came
    from; `sender`, a newsletter's From address (a Desk spark's sources name senders by it), and `unsubscribe`, how
    to leave its list (loam.integrations.reader_inbox.unsubscribe_of); `origin`, the way in
    that brought it when that's no feed or mail (`desk`: a web page a Desk editor published); `hook_id`, the hook
    set to Save to the Reader that saved it: a page you saved all the same, as Save's are, counted for its cap."""
    doc_id = new_id()
    body = text({"id": doc_id, "html_content": html})
    return [document({"id": doc_id, "title": title, "author": author, "site_name": site_name, "summary": summary, "category": category,
                      "location": location, "word_count": _words(body), "saved_at": saved_at.isoformat(),
                      "published_date": published_date, "source_url": url, "updated_at": now.isoformat()}, message_id, feed_id, sender=sender,
                     origin=origin, unsubscribe=unsubscribe, hook_id=hook_id), body]


def _words(body: Item) -> int | None:
    return len(html_text(body.data["html"]).split()) or None


class LibraryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Library:
    name = "library"
    capabilities = frozenset({"read", "write"})
    item_type = "reading"
    sync_mode = "delta"  # its pull brings nothing, and an empty delta deletes nothing
    Config = LibraryConfig
    secret_fields = ()
    single = "it is the Reader's library"
    local = True  # no remote: loam makes it (loam.reading.ensure_library), Settings neither adds nor lists it, nothing syncs it

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        return [SOURCE]

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        return PullResult()

    def write(self, ctx: Ctx, source: SourceState, op: WriteOp) -> Written:
        """loam is the remote: the item as it is now, or None after a delete."""
        now = ctx.now.isoformat()
        if op.action == "create":  # a highlight
            made = highlight({"id": new_id(), "parent_id": op.fields["parent_id"], "content": op.fields["content"],
                              "notes": op.fields.get("notes") or "", "highlight_offset": op.fields.get("offset"),
                              "created_at": now, "updated_at": now})
            return Written(made.remote_key, None, made)
        prefix = (op.remote_key or "").partition(":")[0]
        if prefix == "hl" and op.action == "delete":
            return Written(op.remote_key, None, None)
        if prefix == "hl" and op.action == "update":  # its note, its passage and where that is in the text, or both
            changed = ({"notes": op.fields["notes"] or "", "notes_maybe_ai": None} if "notes" in op.fields else {}) \
                | ({"content": op.fields["content"], "highlight_offset": op.fields["offset"]} if "content" in op.fields else {})
            return Written(op.remote_key, None, highlight({**op.stored, **changed, "updated_at": now}))
        if prefix == "doc" and op.action == "delete":  # with its text and highlights, which the caller names, as Reader's takes them
            return Written(op.remote_key, None, None, removed=tuple(op.fields.get("items") or ()))
        if prefix == "doc" and op.action == "update" and op.fields.get("seen"):
            return Written(op.remote_key, None, document_with(told(op.stored), first_opened_at=op.stored.get("first_opened_at") or now, updated_at=now))
        if prefix == "doc" and op.action == "update":
            return Written(op.remote_key, None, document_with(op.stored, location=op.fields["location"], updated_at=now))
        raise ConfigError(f"The library can't {op.action} {prefix or 'that'}")
