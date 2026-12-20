"""Attachments: files on a goal or an occurrence, stored on disk and handed to agents with their tasks (ADR 0005).

- The file is `<data>/attachments/<id>`: <data> is the database's folder (/data in the container), <id> a ULID, so a
  name is never reused. Files are immutable: added or removed, never changed. The `attachment` row holds the goal,
  file name, media type, size, sha256, uploader and time.
- Limits: MAX_FILE per file and MAX_GOAL per goal, any type; more answers 413 `too_large`.
- An upload streams to a spooled temporary file (Starlette keeps 1 MB in memory, the rest on disk), then is copied
  to `.part-<id>` while it's hashed, renamed into place, and only then gets its row. A crash leaves at most a file
  nothing refers to; `cleanup` removes those (scripts/restore.sh --cleanup).
- A download is always `Content-Disposition: attachment` as `application/octet-stream` with `nosniff`, so an uploaded
  HTML or SVG file never renders, and no upload can serve as a script for another.
- A deleted goal keeps its attachments until it's purged (`purge`, after goals.purge_deleted). Deleting one removes
  its row and its file at once. You may delete any; an agent only its own, like comments.
- Files in a chat message are rows here too, with `message_id` in place of `goal_id` (migration 80), so backups,
  restores, `check` and `cleanup` cover them as they cover a goal's. Nothing here serves or deletes one: they're your
  chat's (loam.chat), and a run gets them only through its bundle (loam.runs).
"""

import hashlib
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, BinaryIO, NamedTuple

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from loam import agents, db, goals
from loam.errors import Invalid, NotFound
from loam.http import ApiError, budget, fill, get_db, get_principal, written

MB = 1024 * 1024
MAX_FILE = 25 * MB
MAX_GOAL = 200 * MB
FORM_SLACK = 64 * 1024  # a multipart body's boundaries, headers and `id` field on top of the file
NAME_BYTES = 200  # UTF-8 bytes; a runner writes the name into a path, and file systems allow 255
CHUNK = MB
UNUSED_AFTER = 3600  # seconds: cleanup leaves younger files alone, which may be an upload landing right now
MEDIA = re.compile(r"^[\w.+-]+/[\w.+-]+$")
_ULID = TypeAdapter(goals.GoalId)


def directory(conn: sqlite3.Connection) -> Path:
    """Where the files are: `attachments/` beside the database file."""
    return Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve().parent / "attachments"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def sanitise(name: str | None) -> str:
    """The name to keep: its last path component, without control, format or line and paragraph separator characters
    (no newline, no right-to-left override, no U+2028 or U+2029: a name reaches another agent's files.md), trimmed, at most NAME_BYTES of UTF-8 (keeping a short extension), never '', '.' or '..'."""
    name = re.split(r"[/\\]", name or "")[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp")).strip()
    if len(name.encode()) > NAME_BYTES:
        stem, dot, ext = name.rpartition(".")
        ext = f".{ext}" if dot and stem and len(ext) <= 16 else ""
        name = (stem if ext else name).encode()[: NAME_BYTES - len(ext.encode())].decode(errors="ignore") + ext
    return name if name.strip(".") else "attachment"


def to_json(row: sqlite3.Row, names: dict[int, str]) -> dict:
    return {k: row[k] for k in ("id", "goal_id", "name", "media_type", "size", "sha256", "uploader_id", "created_at")} \
        | {"uploader": names[row["uploader_id"]]}


def list_for(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    goals.find(conn, goal_id)
    return conn.execute("SELECT * FROM attachment WHERE goal_id = ? ORDER BY created_at, id", (goal_id,)).fetchall()


def get(conn: sqlite3.Connection, attachment_id: str) -> sqlite3.Row:
    """An attachment of a live goal: a deleted goal's are kept for a restore, not served, and a chat's file is no goal's."""
    row = conn.execute("SELECT * FROM attachment WHERE id = ? AND goal_id IS NOT NULL", (attachment_id,)).fetchone()
    if row is None:
        raise NotFound("No such attachment")
    try:
        goals.find(conn, row["goal_id"])
    except NotFound:
        raise NotFound("No such attachment") from None
    return row


def _too_large(what: str) -> ApiError:
    return ApiError(413, "too_large", what)


def _copy(source: BinaryIO, target: Path) -> tuple[int, str]:
    """Copy into a new file at `target`, hashing as it goes; (size, sha256). 413 past MAX_FILE."""
    digest, size = hashlib.sha256(), 0
    with open(target, "xb") as out:
        while chunk := source.read(CHUNK):
            size += len(chunk)
            if size > MAX_FILE:
                raise _too_large(f"A file can be at most {MAX_FILE // MB} MB")
            digest.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    return size, digest.hexdigest()


class Staged(NamedTuple):
    """A file copied to `part` and hashed, waiting for its row (`place`)."""
    id: str
    part: Path
    size: int
    sha256: str
    name: str
    media_type: str


def stage(conn: sqlite3.Connection, source: BinaryIO, name: str | None, media_type: str | None, attachment_id: str) -> Staged:
    """Copy `source` to `.part-<id>`, hashing as it goes; 413 past MAX_FILE. Outside any write, so a 25 MB copy doesn't
    hold the write lock. The caller places it or unlinks the part."""
    folder = directory(conn)
    folder.mkdir(exist_ok=True)
    part = folder / f".part-{attachment_id}"
    try:
        size, digest = _copy(source, part)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return Staged(attachment_id, part, size, digest, sanitise(name),
                  media_type if media_type and MEDIA.fullmatch(media_type) else "application/octet-stream")


def place(conn: sqlite3.Connection, staged: Staged, principal: int, *, goal_id: str | None = None, message_id: str | None = None) -> None:
    """Inside the caller's write: the file into place, then its row, so a crash leaves at most a file nothing refers to.
    The file goes again if its row can't be written."""
    final = directory(conn) / staged.id
    os.replace(staged.part, final)
    try:
        conn.execute("INSERT INTO attachment (id, goal_id, message_id, name, media_type, size, sha256, uploader_id, created_at)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (staged.id, goal_id, message_id, staged.name, staged.media_type, staged.size, staged.sha256, principal, goals.now_iso()))
    except BaseException:
        final.unlink(missing_ok=True)
        raise


@contextmanager
def staging(conn: sqlite3.Connection, files: Iterable[tuple[BinaryIO, str | None, str | None]]) -> Iterator[list[Staged]]:
    """Each (source, name, media type) staged, with ids in their order, for the caller to `place` inside its write. On the
    way out the parts go; should the caller fail, so do the files it placed, whose rows its rolled-back write took along."""
    staged: list[Staged] = []
    try:
        for source, name, media_type in files:
            staged.append(stage(conn, source, name, media_type, goals.ulid_after(staged[-1].id) if staged else goals.new_ulid()))
        yield staged
    except BaseException:
        for s in staged:
            (directory(conn) / s.id).unlink(missing_ok=True)
        raise
    finally:
        for s in staged:
            s.part.unlink(missing_ok=True)


def save(conn: sqlite3.Connection, goal_id: str, source: BinaryIO, name: str | None, media_type: str | None,
         principal: int, attachment_id: str | None = None) -> tuple[sqlite3.Row, bool]:
    """Store `source` as a new attachment of the goal: returns (row, created). A client-supplied id makes a retried
    upload harmless: the goal's attachment of that id comes back and nothing is written. An id another goal's or a chat's
    file has is 409 `id_taken`: handing that row back would drop the upload without a word, and ids are never reused."""
    goals.find(conn, goal_id)
    attachment_id = attachment_id or goals.new_ulid()
    existing = conn.execute("SELECT * FROM attachment WHERE id = ?", (attachment_id,)).fetchone()
    if existing and existing["goal_id"] == goal_id:
        return existing, False
    if existing:
        raise ApiError(409, "id_taken", "Another file has that id; send a new ULID, or none")
    staged = stage(conn, source, name, media_type, attachment_id)
    try:
        with db.write(conn):  # the per-goal total can't change under us: BEGIN IMMEDIATE holds the write lock
            used = conn.execute("SELECT coalesce(sum(size), 0) FROM attachment WHERE goal_id = ?", (goal_id,)).fetchone()[0]
            if used + staged.size > MAX_GOAL:
                raise _too_large(f"A goal's attachments can be at most {MAX_GOAL // MB} MB together; this one has"
                                 f" {used / MB:.1f} MB")
            place(conn, staged, principal, goal_id=goal_id)
    finally:
        staged.part.unlink(missing_ok=True)
    return conn.execute("SELECT * FROM attachment WHERE id = ?", (attachment_id,)).fetchone(), True


def remove(conn: sqlite3.Connection, attachment_id: str, principal: int) -> None:
    """Delete a goal's attachment, the row, then the file. Deleting one that's gone succeeds, so a retry is harmless. A
    chat's file counts as gone: it goes with its conversation (loam.chat.delete)."""
    row = conn.execute("SELECT * FROM attachment WHERE id = ? AND goal_id IS NOT NULL", (attachment_id,)).fetchone()
    if row is None:
        return
    if principal != agents.OWNER_ID and row["uploader_id"] != principal:
        raise ApiError(403, "forbidden", "Only the attachment's uploader can delete it")
    with db.write(conn):
        conn.execute("DELETE FROM attachment WHERE id = ?", (attachment_id,))
    (directory(conn) / attachment_id).unlink(missing_ok=True)


def purge(conn: sqlite3.Connection) -> int:
    """After goals.purge_deleted: the attachments of goals that are gone, rows and files."""
    with db.write(conn):
        gone = [r[0] for r in conn.execute(
            "SELECT id FROM attachment WHERE goal_id IS NOT NULL"  # a chat's file goes with its conversation
            " AND (CASE WHEN goal_id LIKE 'recurrence:%' THEN substr(goal_id, 12, 26) ELSE goal_id END) NOT IN (SELECT id FROM goal)")]
        conn.executemany("DELETE FROM attachment WHERE id = ?", [(i,) for i in gone])
    for attachment_id in gone:
        (directory(conn) / attachment_id).unlink(missing_ok=True)
    return len(gone)


def check(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Every attachment whose file isn't what its row says: (id, 'missing' | 'damaged')."""
    folder, bad = directory(conn), []
    for row in conn.execute("SELECT id, size, sha256 FROM attachment ORDER BY id"):
        path = folder / row["id"]
        if not path.is_file():
            bad.append((row["id"], "missing"))
        elif path.stat().st_size != row["size"] or sha256_file(path) != row["sha256"]:
            bad.append((row["id"], "damaged"))
    return bad


def put(conn: sqlite3.Connection, attachment_id: str, source: BinaryIO) -> None:
    """Put a file back from a backup, in place of a missing or damaged one: only if its sha256 is the row's."""
    row = conn.execute("SELECT sha256 FROM attachment WHERE id = ?", (attachment_id,)).fetchone()
    if row is None:
        raise LookupError(f"loam has no attachment {attachment_id}")
    folder = directory(conn)
    folder.mkdir(exist_ok=True)
    part = folder / f".part-{attachment_id}"
    part.unlink(missing_ok=True)
    try:
        digest = hashlib.sha256()
        with open(part, "xb") as out:
            while chunk := source.read(CHUNK):
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if digest.hexdigest() != row["sha256"]:
            raise ValueError(f"That isn't attachment {attachment_id}: its sha256 doesn't match")
        os.replace(part, folder / attachment_id)
    finally:
        part.unlink(missing_ok=True)


def unused(conn: sqlite3.Connection, older_than: float = UNUSED_AFTER) -> list[Path]:
    """Files in the folder no attachment refers to, such as a newer one's after restoring an older database, or a
    crashed upload's leftovers. Younger ones may be an upload landing right now and are left alone."""
    folder = directory(conn)
    if not folder.is_dir():
        return []
    known = {r[0] for r in conn.execute("SELECT id FROM attachment")}
    cutoff = time.time() - older_than
    return sorted(p for p in folder.iterdir() if p.name not in known and p.is_file() and p.stat().st_mtime < cutoff)


def cleanup(conn: sqlite3.Connection, older_than: float = UNUSED_AFTER) -> list[Path]:
    paths = unused(conn, older_than)
    for path in paths:
        path.unlink(missing_ok=True)
    return paths


# --- HTTP ------------------------------------------------------------------------------------

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]


async def capped(request: Request, limit: int = MAX_FILE + FORM_SLACK, why: str = f"A file can be at most {MAX_FILE // MB} MB") -> AsyncIterator[bytes]:
    """The request body, stopped with 413 `why` as soon as it's longer than `limit` bytes, any allowed upload's."""
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise _too_large(why)
        yield chunk


def send(conn: sqlite3.Connection, row: sqlite3.Row) -> FileResponse:
    """The file to save, never to show, whoever asks for it (a goal's or a chat's): `attachment`, octet-stream, nosniff."""
    path = directory(conn) / row["id"]
    if not path.is_file():
        raise ApiError(500, "file_missing", "The file is missing; scripts/restore.sh --attachments puts it back from the backup")
    return FileResponse(path, media_type="application/octet-stream", filename=row["name"], content_disposition_type="attachment",
                        headers={"X-Content-Type-Options": "nosniff"})


@router.get("/goals/{goal_id}/attachments")
def get_attachments(conn: Conn, request: Request, scope: goals.Scope, goal_id: str, offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    """Oldest first: to an agent, as many as fit the answer budget from `offset`, `next_offset` reading on."""
    if scope is not None:  # an agent with goals `assigned`: only on a goal in its reach
        goals.readable(conn, scope, goal_id)
    names, rows = agents.names(conn), list_for(conn, goal_id)
    goals.answered(request, conn, [goal_id])  # its files' names, and how many: a #private goal's
    return fill(rows, offset, len(rows), lambda page, after: {"attachments": [to_json(r, names) for r in page], "total": len(rows),
                                                              "next_offset": after}, budget(request))


# The body is parsed here, not by FastAPI, so it can stop at the limit: this tells openapi.json what it takes.
UPLOAD = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["file"],
    "properties": {"file": {"type": "string", "format": "binary"}, "id": {"type": "string", "description": "your own ULID"}}}}}}}


@router.post("/goals/{goal_id}/attachments", status_code=201, openapi_extra=UPLOAD, dependencies=[goals.REFUSALS])
async def post_attachment(conn: Conn, principal: Principal, goal_id: str, request: Request, response: Response) -> dict:
    """multipart/form-data: the file in `file`, and optionally your own ULID as `id` to make a retry harmless."""
    if int(request.headers.get("content-length") or 0) > MAX_FILE + FORM_SLACK:
        raise _too_large(f"A file can be at most {MAX_FILE // MB} MB")
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise Invalid("send the file as multipart/form-data, in a field named file")
    await run_in_threadpool(goals.find, conn, goal_id)  # 404 before reading the body
    await run_in_threadpool(goals.check_write, request, conn, goal_id)  # an agent with goals `assigned`: its reach
    await run_in_threadpool(agents.check_goal_write, conn, principal, goal_id, getattr(request.state, "in_run", None))  # a restricted one: no other's reach
    try:
        form = await MultiPartParser(request.headers, capped(request), max_files=1, max_fields=1).parse()
    except MultiPartException as exc:
        raise Invalid(f"file: {exc.message}") from None
    try:
        upload, given_id = form.get("file"), form.get("id")
        if not isinstance(upload, UploadFile):
            raise Invalid("file: send the file in a field named file")
        if given_id is not None:
            try:
                _ULID.validate_python(given_id)
            except ValidationError:
                raise Invalid("id: must be a ULID") from None
        row, created = await run_in_threadpool(save, conn, goal_id, upload.file, upload.filename, upload.content_type,
                                               principal, given_id)
    finally:
        await form.close()
    response.status_code = 201 if created else 200
    out = written(request, full := to_json(row, agents.names(conn)), modified_at=row["created_at"])
    if out is full:
        await run_in_threadpool(goals.answered, request, conn, [goal_id])
    return out


@router.get("/attachments/{attachment_id}")
def download(conn: Conn, request: Request, scope: goals.Scope, attachment_id: str) -> FileResponse:
    row = get(conn, attachment_id)
    if scope is not None:
        try:
            goals.readable(conn, scope, row["goal_id"])
        except NotFound:
            raise NotFound("No such attachment") from None  # as one that doesn't exist
    goals.answered(request, conn, [row["goal_id"]])
    return send(conn, row)


@router.delete("/attachments/{attachment_id}", status_code=204, dependencies=[goals.REFUSALS])
def delete_attachment(conn: Conn, principal: Principal, attachment_id: str, request: Request) -> None:
    row = conn.execute("SELECT goal_id FROM attachment WHERE id = ? AND goal_id IS NOT NULL", (attachment_id,)).fetchone()
    try:  # an agent with goals `assigned`: only in its reach; gone already: a retry, harmless as before
        goals.check_write(request, conn, row and row["goal_id"])
    except NotFound:
        raise NotFound("No such attachment") from None  # as one that doesn't exist
    agents.check_goal_write(conn, principal, row and row["goal_id"], getattr(request.state, "in_run", None))
    remove(conn, attachment_id, principal)
