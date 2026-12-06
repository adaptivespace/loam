"""The Reader's newsletters: the senders whose mail came in through its inbox, each listed from its
documents (`sender`, the From address, lowercase), with what you made of it (`reader_newsletter`): a name of your own,
and whether you unsubscribed.

Unsubscribing goes by what the sender's mails say, newest first (`unsubscribe`, kept from their
List-Unsubscribe headers):
- One-Click (RFC 8058: an https address and `List-Unsubscribe=One-Click`): loam POSTs it itself, by the public fetch's
  rules (loam.reading_images.post_one_click), and records it once the sender answers 2xx. Anything else, a refusal or
  a failure, hands you the address to open instead.
- An https address without One-Click, or a mailto: yours to open (the browser, your mail client); you say once it's done.
- A mail from before the headers were kept: a link in the newest issue whose words say unsubscribe, to open.
- Nothing found: 422, it says so.

The addresses are the sender's, data like everything in a mail: loam never follows one but the One-Click POST, and
never with anything of yours. Its issues stay in the library whatever you do here; one that still comes after you
unsubscribed comes in, and the newsletter says how many did.
"""

import asyncio
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from loam import db, reading, reading_images
from loam.errors import NotFound
from loam.http import ApiError, get_db
from loam.integrations import engine, store
from loam.integrations.reader_inbox import unsubscribe_link

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Sender = Annotated[str, Path(min_length=3, max_length=320, pattern=r"^[^@\s/]+@[^@\s/]+$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
How = Literal["one_click", "link", "mailto"]

_EMAIL = "json_extract(i.data_json, '$.category') = 'email' AND json_extract(i.data_json, '$.sender') IS NOT NULL"
_UNREAD = ("json_extract(i.data_json, '$.first_opened_at') IS NULL AND json_extract(i.data_json, '$.opened_in_loam') IS NULL"
           " AND json_extract(i.data_json, '$.location') = 'new'")


def _rows(conn: sqlite3.Connection, sender: str | None = None) -> list[sqlite3.Row]:
    """Each sender's counts, its newest issue's From name and saved time, and what you set: one row per sender, newest
    issue first."""
    where, args = (" AND json_extract(i.data_json, '$.sender') = ?", (sender,)) if sender else ("", ())
    return conn.execute(
        f"SELECT d.sender, d.documents, d.unread, d.inbox, d.last_at, d.first_at, n.author, r.name, r.unsubscribed_at, r.unsubscribed_by,"
        f" (SELECT COUNT(*) FROM ({reading.ITEMS} AND {reading.key_range('doc:')} AND {_EMAIL}) i"
        f"   WHERE json_extract(i.data_json, '$.sender') = d.sender AND r.unsubscribed_at IS NOT NULL AND i.starts_at > r.unsubscribed_at) AS since"
        f" FROM (SELECT json_extract(i.data_json, '$.sender') AS sender, COUNT(*) AS documents, SUM({_UNREAD}) AS unread,"
        f"   SUM(json_extract(i.data_json, '$.location') = 'new') AS inbox, MAX(i.starts_at) AS last_at, MIN(i.starts_at) AS first_at"
        f"   FROM ({reading.ITEMS} AND {reading.key_range('doc:')} AND {_EMAIL}{where}) i GROUP BY 1) d"
        f" LEFT JOIN (SELECT json_extract(i.data_json, '$.sender') AS sender, json_extract(i.data_json, '$.author') AS author,"
        f"   ROW_NUMBER() OVER (PARTITION BY json_extract(i.data_json, '$.sender') ORDER BY i.starts_at DESC, i.id DESC) AS nth"
        f"   FROM ({reading.ITEMS} AND {reading.key_range('doc:')} AND {_EMAIL}{where}) i) n ON n.sender = d.sender AND n.nth = 1"
        " LEFT JOIN reader_newsletter r ON r.sender = d.sender ORDER BY d.last_at DESC, d.sender", (*args, *args)).fetchall()


def newsletter_json(r: sqlite3.Row) -> dict:
    return {"sender": r["sender"], "name": r["name"] or r["author"] or r["sender"], "named": r["name"] is not None,
            "from_name": r["author"], "documents": r["documents"], "unread": r["unread"] or 0, "inbox": r["inbox"] or 0,
            "last_at": r["last_at"], "first_at": r["first_at"], "unsubscribed_at": r["unsubscribed_at"],
            "unsubscribed_by": r["unsubscribed_by"], "since_unsubscribed": r["since"] or 0}


def _one(conn: sqlite3.Connection, sender: str) -> sqlite3.Row:
    found = _rows(conn, sender.lower())
    if not found:
        raise NotFound("No newsletter from that address in your library")
    return found[0]


def way_out(conn: sqlite3.Connection, sender: str) -> dict:
    """How to unsubscribe, by the newest issue that says (`unsubscribe`), else a link in the newest issue's text:
    {how: one_click | link | mailto | None, url, mailto, found}. `found`: a link read from the text, not the headers."""
    docs = conn.execute(f"{reading.ITEMS} AND {reading.key_range('doc:')} AND {_EMAIL} AND json_extract(i.data_json, '$.sender') = ?"
                        " ORDER BY i.starts_at DESC, i.id DESC", (sender,)).fetchall()
    for doc in docs:
        leave = reading.data_of(doc).get("unsubscribe")
        if not isinstance(leave, dict):
            continue
        # Checked again as it's read, whatever wrote it: only an https address or a mailto ever leaves here.
        https = leave.get("https") if isinstance(leave.get("https"), str) and leave["https"].lower().startswith("https://") else None
        mailto = leave.get("mailto") if isinstance(leave.get("mailto"), str) and leave["mailto"].lower().startswith("mailto:") else None
        if https or mailto:
            how = "one_click" if https and leave.get("one_click") else "link" if https else "mailto"
            return {"how": how, "url": https or mailto, "mailto": mailto, "found": False}
    if docs and (link := unsubscribe_link(reading.stored_text(conn, docs[0]) or "")):
        return {"how": "link", "url": link, "mailto": None, "found": True}
    return {"how": None, "url": None, "mailto": None, "found": False}


def _record(request: Request, conn: sqlite3.Connection, sender: str, how: How | None) -> None:
    """Unsubscribed now, by `how`, in the form an issue's `starts_at` has (so one that comes after is counted); or, with
    None, subscribed again."""
    when = store.now_iso(request.app.state.integrations.now()) if how else None
    conn.execute("INSERT INTO reader_newsletter (sender, unsubscribed_at, unsubscribed_by) VALUES (?, ?, ?)"
                 " ON CONFLICT (sender) DO UPDATE SET unsubscribed_at = excluded.unsubscribed_at, unsubscribed_by = excluded.unsubscribed_by",
                 (sender, when, how))


class NewsletterPatch(BaseModel):
    """`name`: yours, or null for the From name again. `unsubscribed`: true once you've done it by the address
    `unsubscribe` handed you (`how`: link or mailto), false if you subscribed again."""
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    unsubscribed: bool | None = None
    how: Literal["link", "mailto"] | None = None


@owner_router.get("/reading/newsletters")
def get_newsletters(conn: Conn) -> dict:
    """The senders whose mail is in your library, newest issue first."""
    return {"newsletters": [newsletter_json(r) for r in _rows(conn)]}


@owner_router.get("/reading/newsletters/{sender}")
def get_newsletter(conn: Conn, sender: Sender) -> dict:
    """One newsletter, with how to unsubscribe from it (`unsubscribe`: way_out)."""
    sender = sender.lower()
    return newsletter_json(_one(conn, sender)) | {"unsubscribe": way_out(conn, sender)}


@owner_router.patch("/reading/newsletters/{sender}")
def patch_newsletter(conn: Conn, request: Request, sender: Sender, body: NewsletterPatch) -> dict:
    """Rename it (`name`, null for its From name), or say you unsubscribed by its link or mail (`unsubscribed`, `how`),
    or that you're subscribed again (`unsubscribed` false)."""
    sender = sender.lower()
    _one(conn, sender)
    if body.unsubscribed and body.how is None:
        raise ApiError(422, "invalid", "how: link or mailto, the way you unsubscribed")
    with db.write(conn):
        if "name" in body.model_fields_set:
            conn.execute("INSERT INTO reader_newsletter (sender, name) VALUES (?, ?) ON CONFLICT (sender) DO UPDATE SET name = excluded.name",
                         (sender, body.name))
        if body.unsubscribed is not None:
            _record(request, conn, sender, body.how if body.unsubscribed else None)
    return get_newsletter(conn, sender)


@owner_router.post("/reading/newsletters/{sender}/unsubscribe")
def unsubscribe(conn: Conn, request: Request, sender: Sender) -> dict:
    """Unsubscribe (the module docstring). `unsubscribed` true: done by One-Click, recorded. False: `open` is the address
    to open (`how` link or mailto), with `reason` when One-Click was tried and didn't work. 422 `no_way` when the mails
    name none."""
    sender = sender.lower()
    _one(conn, sender)
    way = way_out(conn, sender)
    if way["how"] is None:
        raise ApiError(422, "no_way", "loam found no way to unsubscribe in this newsletter's mails: use the link at the foot of an issue")
    reason = None
    if way["how"] == "one_click":
        env: engine.Env = request.app.state.integrations
        try:  # a sync route runs in a worker thread, where no event loop runs: the POST gets its own
            asyncio.run(reading_images.post_one_click(way["url"], transport=env.web_transport,
                                                      resolve=env.web_resolve or reading_images.system_resolve))
        except (reading_images.Refused, reading_images.Failed) as exc:
            reason = f"One-Click didn't work: {exc}"
        else:
            with db.write(conn):
                _record(request, conn, sender, "one_click")
            return {"unsubscribed": True, "how": "one_click", "newsletter": get_newsletter(conn, sender)}
    how = "mailto" if way["how"] == "mailto" else "link"
    return {"unsubscribed": False, "how": how, "open": way["url"], "found": way["found"], "reason": reason,
            "newsletter": get_newsletter(conn, sender)}
