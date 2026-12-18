"""Taking your notes out of loam, and bringing notes in (#96, ADR 0072 "Export and import"): for the notes kept in loam
only, and yours alone. These routes are /ui/api only (`owner_router`): no agent's token or MCP tool reaches them.

- **Export** is a zip of the base at its commit now, as `git archive` writes it: every note in its folders, with its
  images, and none of git's own files. Your `#private` notes are in it too, which the page says before you download.
- **Import** takes a zip, or a folder's files from a browser that can pick one (their paths below the folder picked), as
  skills do (loam.skills): a preview stores nothing and answers what it would do and its `plan`, a digest of the commit
  the base is at and of every file it would write, where, with what bytes; the import sends the same upload again with
  that `plan`, and anything else (the base or the upload changed) is `409 changed`, nothing written. It's one commit,
  through the vault's own write (vault.Vault._batch: the run lock, `head` checked again under it).
- **An upload is untrusted.** Refused whole, nothing written: not a zip, damaged, encrypted or packed in a way loam doesn't
  read; a path the write refuses (vault.path_problem, one check for both: not UTF-8, absolute, a backslash, a control
  character, an empty, `.` or `..` part, a space at a name's start or end, a name longer than a disk takes, a path over
  1,000 characters, a taken name's numbered one included); a link or anything but a file or folder; two names that are
  one on a Mac's disk (case, or Unicode's two ways to write an accent) in the upload or against your notes, or a file
  where a folder is; a path where your notes' folder has something loam doesn't keep (vault.Repo.occupied); more than
  ENTRIES_MAX members, a table of contents over DIRECTORY_MAX (zipfile reads it whole first), sizes over UNPACKED_MAX in
  all, or a file that isn't the size its zip says (each is read no further). Nothing in it is unpacked to disk.
- **Skipped, and listed with why:** what's hidden (a name starting with `.`, which includes git's, Obsidian's and the agent
  tools' folders, and macOS's `__MACOSX/`), agents' instructions (`AGENTS.md`, `CLAUDE.md`, …), anything not a `.md`
  note or an image (a PNG, JPEG, GIF, WebP or AVIF by its name and its bytes, as pasting reads one) in Attachments/, a
  note over 2 MB, an image over 20 MB (neither is read), a note that isn't UTF-8 text (never guessed at), and a note
  identical to one you have, at its path or beside it.
- **Nothing you have is replaced:** a note or image whose path is taken goes beside it, `Plans 1.md`, the first number
  free. Its text is never changed, so its folders and links are as they were.
- **Imported notes are notes from before** (#95): in the write that stores them, each is in the ledger of every job
  that takes the base's notes as there before (loam.ingest.mark_before), so none is new material; they join the notes
  the curator works through at the pace you chose (loam.notes_backlog), and with none chosen they stay as they are.
- **Undo import** takes out what one import added, in one commit of its own, while each file is as the import left it.
  A later write is never undone with it, and the import stays in the history.
"""

import hashlib
import json
import sqlite3
import lzma
import stat
import zipfile
import zlib
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
from typing import Annotated, Any, BinaryIO, NamedTuple
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from loam import db, ingest, notes, skills
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db, get_principal, get_today
from loam.integrations import core, vault

MB = 1024 * 1024
ENTRIES_MAX = 20_000  # a zip's members, its folders too, or a folder's files: a bomb guard, past any notes base's size
# A zip's table of contents, which zipfile reads whole before anything else: 20,000 members of 300 bytes each (46 of its
# own, a path of 200 and what Mac and Unix tools add), and at worst about 130,000 empty entries, some 60 MB parsed.
DIRECTORY_MAX = 6 * MB
UNPACKED_MAX = 1024 * MB  # bytes in all, as the sizes say and each read is held to: twice the largest base measured (ADR 0072)
NOTE_MAX = vault.NOTE_MAX  # a note larger is skipped: loam opens none larger
IMAGE_MAX = notes.FILE_MAX  # an image larger is skipped: loam serves none larger
SHOWN = 500  # names taken and files skipped, each, in a preview's answer: their totals say how many more
METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA)  # what zipfile unpacks itself
IMPORT = "Import "  # how an import's commit message starts: no other write's does (Create, Update, Delete, Rename, Keep)

owner_router = APIRouter()  # /ui/api only
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class Refused(Exception):
    """An upload loam won't import any of: `422 refused`, in words for the page."""


def _local(conn: sqlite3.Connection, request: Request, vault_id: int, need: str = "read") -> notes.Access:
    """Your access to the notes kept in loam; a git vault's notes are in its repository already (out of scope: `422`)."""
    acc = notes.access(conn, request, vault_id, need)
    if not acc.config.local:
        raise Invalid("Only the notes kept in loam are exported and imported here: a git vault's are in its repository")
    return acc


# --- export ------------------------------------------------------------------------------------------------------------


@owner_router.get("/vaults/{vault_id}/export")
def get_export(conn: Conn, request: Request, vault_id: int) -> StreamingResponse:
    """The base at its commit now, as a zip (the module's docstring), streamed: `<name> <today>.zip`."""
    acc = _local(conn, request, vault_id)
    with notes.reading():
        repo = notes._repo(request, acc)
        commit = repo.head()  # one commit, whatever is written meanwhile: its objects never change
    name = f"{acc.vault['name']} {get_today(request).isoformat()}.zip"
    return StreamingResponse(repo.archive(commit), media_type="application/zip",
                             headers=notes.download(name) | {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


# --- reading an upload --------------------------------------------------------------------------------------------------


class Member(NamedTuple):
    """A zip's member or a folder's file: its path as given, what it is (file, dir, link or other), its size as given
    (a zip's says; a folder's file's is what came), and how to open it."""
    path: str
    kind: str
    size: int
    open: Callable[[], Any]  # a context manager: the file to read


def from_zip(f: BinaryIO) -> Iterator[Member]:
    """A zip's members, its table of contents bounded before zipfile reads it, names read as UTF-8 only."""
    try:
        end = zipfile._EndRecData(f)  # staff-engineer: zipfile's own reading of the end record, private but there since Python 2
    except OSError:
        end = None
    if not end:
        raise Refused("That isn't a zip file.")
    if end[zipfile._ECD_SIZE] > DIRECTORY_MAX or end[zipfile._ECD_ENTRIES_TOTAL] > ENTRIES_MAX:
        raise Refused(f"It holds more than {ENTRIES_MAX:,} files: import it in parts.")
    f.seek(0)
    try:
        archive = zipfile.ZipFile(f, metadata_encoding="utf-8")  # an unmarked name is UTF-8 or refused, never guessed at
    except UnicodeDecodeError:
        raise Refused("A file name in it isn't UTF-8, so loam can't read it: make the zip again with a newer tool.") from None
    except (zipfile.BadZipFile, NotImplementedError, ValueError, OSError, EOFError):
        raise Refused("That zip is damaged, or isn't one loam reads.") from None
    infos = archive.infolist()
    if len(infos) > ENTRIES_MAX:
        raise Refused(f"It holds more than {ENTRIES_MAX:,} files: import it in parts.")
    for info in infos:
        mode = info.external_attr >> 16
        kind = "dir" if info.is_dir() or stat.S_ISDIR(mode) else "link" if stat.S_ISLNK(mode) \
            else "other" if stat.S_IFMT(mode) not in (0, stat.S_IFREG) else "file"
        if info.flag_bits & 0x1:
            raise Refused(f"{_shown(info.filename)} is protected by a password.")
        if kind == "file" and info.compress_type not in METHODS:
            raise Refused(f"{_shown(info.filename)} is packed in a way loam doesn't read.")
        yield Member(info.filename.rstrip("/") if kind == "dir" else info.filename, kind, info.file_size, lambda info=info: archive.open(info))


def from_folder(uploads: list[UploadFile], paths: list[str]) -> Iterator[Member]:
    """A folder's files from the browser, each with its path from `paths`: a browser's slashes in a name aren't trusted."""
    for upload, path in zip(uploads, paths, strict=True):
        yield Member(path, "file", upload.size or 0, lambda upload=upload: _rewound(upload.file))


def _rewound(f: BinaryIO):
    """A folder's file to read from its start, and left open: it's read again to import it, and the form closes it."""
    f.seek(0)
    return nullcontext(f)


def _encodes(path: str) -> bool:
    try:
        path.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def _shown(path: str) -> str:
    """A name as a message shows it: any control or format character as an escape."""
    return skills.printable(path[:300], "")


def _problem(path: str) -> str | None:
    """Why the write would refuse a file at `path` (vault.path_problem, the batch's own check), or None."""
    return vault.path_problem(path)


def _skipped(path: str) -> str | None:
    """Why a file is left out before it's read, or None for a note or an image to read."""
    parts = path.split("/")
    if any(p.startswith(".") or p == "__MACOSX" for p in parts):  # every folder vault.HIDDEN_ALWAYS names starts with `.`
        return "hidden: a tool's or the system's own file"
    if vault.nfc(parts[-1]).casefold() in vault.INSTRUCTIONS:
        return "it would instruct agents"
    if path.endswith(".md"):
        return None
    if vault.PurePosixPath(path).suffix.lower() not in notes.INLINE:
        return "not a note or an image"
    return None if vault.attached(path) else "an image outside the Attachments folder, where loam shows them from"


@dataclass
class Found:
    """A note or image to import: where it goes, as found, its blob's sha, and the member to read it from again."""
    path: str
    sha: str
    member: Member


@dataclass
class Scan:
    found: list[Found] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)


def _bytes(member: Member, path: str, cap: int) -> bytes:
    """The member's bytes, never more than it says it has: a piece more is a lie, and refused."""
    try:
        with member.open() as f:
            data = f.read(min(member.size, cap) + 1)
    except (zipfile.BadZipFile, EOFError, OSError, ValueError, NotImplementedError, RuntimeError, zlib.error, lzma.LZMAError) as exc:
        raise Refused(f"{_shown(path)} can't be read: the zip is damaged ({type(exc).__name__}).") from None
    if len(data) != member.size:
        raise Refused(f"{_shown(path)} isn't the size the zip says it is.")
    return data


def scan(members: Iterator[Member]) -> Scan:
    """What an upload holds (the module's docstring): refused whole (Refused), or each note and image to import, read
    once to know its sha, and each file skipped with why."""
    out, n = Scan(), 0
    names = vault.Names()
    wanted: list[tuple[str, Member]] = []
    for member in members:
        n += 1
        if n > ENTRIES_MAX:
            raise Refused(f"It holds more than {ENTRIES_MAX:,} files: import it in parts.")
        path = vault.nfc(member.path) if _encodes(member.path) else member.path
        if problem := _problem(path):
            raise Refused(f"{_shown(member.path)}: {problem}.")
        if member.kind not in ("file", "dir"):
            raise Refused(f"{_shown(member.path)} is a link or a device: only files and folders are imported.")
        if member.kind == "dir" or (why := _skipped(path)):
            if member.kind != "dir":
                out.skipped.append({"path": path, "why": why})
            continue
        cap = NOTE_MAX if path.endswith(".md") else IMAGE_MAX
        if member.size > cap:
            out.skipped.append({"path": path, "why": f"larger than {cap // MB} MB"})
            continue
        if clash := names.clash(path):
            raise Refused(f"{_shown(path)} is in it twice." if clash == path else
                          f"{_shown(path)} and {_shown(clash)} would be one file on a Mac: rename one, then import again.")
        names.add(path)
        wanted.append((path, member))
    if sum(m.size for _, m in wanted) > UNPACKED_MAX:
        raise Refused(f"It unpacks to more than {UNPACKED_MAX // MB:,} MB: import it in parts.")
    for path, member in wanted:
        data = _bytes(member, path, NOTE_MAX if path.endswith(".md") else IMAGE_MAX)
        if why := _unreadable(path, data):
            out.skipped.append({"path": path, "why": why})
        else:
            out.found.append(Found(path, vault.blob_sha(data), member))
    return out


def _unreadable(path: str, data: bytes) -> str | None:
    """Why a note or image's bytes aren't one, or None."""
    if not path.endswith(".md"):
        return None if notes.image_type(data) else "not an image, whatever its name says"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "not UTF-8 text"
    return "not text: it has a NUL character" if b"\0" in data else None


# --- the plan ----------------------------------------------------------------------------------------------------------


@dataclass
class Plan:
    """What an import does to the base at `head`: each file it writes, where (`files`, path → its Found), the names taken
    (`taken`: where each went instead), what's identical and skipped, and its digest (`id`)."""
    head: str
    files: dict[str, Found]
    taken: list[dict]
    identical: int
    skipped: list[dict]

    @property
    def id(self) -> str:
        return hashlib.sha256(json.dumps([self.head, sorted((p, f.sha) for p, f in self.files.items())]).encode()).hexdigest()

    def json(self) -> dict:
        notes_n = sum(p.endswith(".md") for p in self.files)
        return {"plan": self.id, "head": self.head, "notes": notes_n, "images": len(self.files) - notes_n, "identical": self.identical,
                "taken": self.taken[:SHOWN], "taken_total": len(self.taken), "skipped": self.skipped[:SHOWN],
                "skipped_total": len(self.skipped)}


def numbered(path: str, n: int) -> str:
    """`Ideas/Plans.md` as `Ideas/Plans 1.md`: a name beside it."""
    p = vault.PurePosixPath(path)
    return str(p.with_name(f"{p.stem} {n}{p.suffix}"))


def plan(found: Scan, tree: dict[str, str], head: str, occupied: Callable[[str], str | None]) -> Plan:
    """The scan against the base at `head`, `tree` every entry of it (a link too), and its folder (`occupied`, what's at
    a path whatever git knows: vault.Repo.occupied): a file identical to one there (at its path, or beside it under a
    number, from an earlier import) is skipped; one whose path is taken goes beside it, at the first number free; a name
    that's another's but for case, a file where a folder is, something in the folder loam doesn't keep, or a numbered
    name the write would refuse, is refused (Refused)."""
    names, files, taken, identical = vault.Names(tree), {}, [], 0
    for f in sorted(found.found, key=lambda f: f.path):
        if tree.get(f.path) == f.sha:
            identical += 1
            continue
        target = f.path
        if f.path in tree:
            for n in count(1):
                target = numbered(f.path, n)
                if tree.get(target) == f.sha or not (names.clash(target) or occupied(target)):
                    break
            if tree.get(target) == f.sha:
                identical += 1
                continue
            if problem := _problem(target):
                raise Refused(f"{_shown(f.path)} is taken, and the name beside it, {_shown(target)}, can't be used: {problem}.")
            taken.append({"path": f.path, "as": target})
        elif clash := names.clash(f.path):
            raise Refused(f"{_shown(f.path)}: your notes have {_shown(clash)}, which would be the same file on a Mac (or a"
                          " folder of that name): rename one, then import again.")
        elif there := occupied(f.path):
            raise Refused(f"{_shown(f.path)}: your notes' folder has {_shown(there)}, which loam doesn't keep as a note: move it,"
                          " then import again.")
        names.add(target)
        files[target] = f
    return Plan(head, files, taken, identical, found.skipped)


def _reread(f: Found) -> Callable[[], bytes]:
    """How the write reads the file again: the same bytes, or the upload changed under it, and nothing is written."""
    def read() -> bytes:
        try:
            data = _bytes(f.member, f.path, NOTE_MAX if f.path.endswith(".md") else IMAGE_MAX)
        except Refused as exc:
            raise core.Refused(str(exc)) from None
        if vault.blob_sha(data) != f.sha:
            raise core.Refused(f"{f.path} changed while it was imported")
        return data
    return read


# --- the routes ---------------------------------------------------------------------------------------------------------


UPLOAD = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "properties": {"zip": {"type": "string", "format": "binary", "description": "the notes as a .zip"},
                                     "file": {"type": "array", "items": {"type": "string", "format": "binary"}, "description": "a folder's files"},
                                     "paths": {"type": "string", "description": "JSON: each file's path below the folder, in order"}}}}}}}


def _too_large(limit: int) -> ApiError:
    if limit <= 0:  # a disk nearly full: free_space is less than its reserve
        return ApiError(413, "too_large", "There isn't room on loam's disk for an import now.")
    return ApiError(413, "too_large", f"An import can be at most {limit // MB:,} MB, and that much free room")


async def _capped(request: Request, limit: int) -> AsyncIterator[bytes]:
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise _too_large(limit)
        yield chunk


def _members(form) -> Iterator[Member]:
    archive, uploads, paths = form.get("zip"), form.getlist("file"), form.get("paths")
    if isinstance(archive, UploadFile) and not uploads:
        archive.file.seek(0)
        return from_zip(archive.file)
    if uploads and isinstance(paths, str):
        try:
            names = json.loads(paths)
        except ValueError:
            names = None
        if not (isinstance(names, list) and len(names) == len(uploads) and all(isinstance(n, str) for n in names)
                and all(isinstance(u, UploadFile) for u in uploads)):
            raise Invalid("paths: a JSON list with each file's path, in the order of the files")
        return from_folder(uploads, names)
    raise Invalid("send a .zip in a field named zip, or a folder's files in fields named file with their paths in paths")


def _planned(request: Request, acc: notes.Access, form) -> Plan:
    try:
        found = scan(_members(form))
        with notes.reading():
            repo = notes._repo(request, acc)
            head = repo.head()
            return plan(found, repo.tree(at=head, every=True), head, repo.occupied)
    except Refused as exc:
        raise ApiError(422, "refused", f"Nothing was imported. {exc}") from None


def _curator(conn: sqlite3.Connection, vault_id: int) -> bool:
    """Whether an agent's job files notes from this base (loam.ingest: a source of a job whose agent is there)."""
    return conn.execute("SELECT 1 FROM ingest_job j, json_each(j.sources_json) s WHERE json_extract(s.value, '$.vault_id') = ?"
                        " AND j.agent_id IN (SELECT id FROM agent WHERE deleted_at IS NULL) LIMIT 1", (vault_id,)).fetchone() is not None


def _import(request: Request, conn: sqlite3.Connection, acc: notes.Access, form, wanted: str | None) -> dict:
    planned = _planned(request, acc, form)
    if wanted is None:
        return planned.json()
    if wanted != planned.id:
        raise ApiError(409, "changed", "Your notes, or what you chose to import, changed since the preview, so nothing was"
                                       " imported: look at it again")
    if not planned.files:
        return {"commit": None, "notes": 0, "images": 0, "curator": False, "pace": None}
    n = sum(p.endswith(".md") for p in planned.files)
    said = " and ".join(x for x in (f"{n} note{'s' * (n != 1)}" if n else "",
                                    f"{len(planned.files) - n} image{'s' * (len(planned.files) - n != 1)}" if len(planned.files) > n else "") if x)
    op = core.WriteOp("batch", fields={"files": {p: _reread(f) for p, f in planned.files.items()}, "head": planned.head,
                                       "message": f"{IMPORT}{said}"})
    imported = {p: f.sha for p, f in planned.files.items() if p.endswith(".md")}

    def before(_: core.Written) -> None:  # in the write that stores the notes: none is ever new material, even for a moment
        for job in conn.execute("SELECT DISTINCT j.id, j.agent_id FROM ingest_job j, json_each(j.sources_json) s"
                                " WHERE json_extract(s.value, '$.vault_id') = ?", (acc.id,)).fetchall():
            ingest.mark_before(conn, job[0], job[1], acc.id, imported, ingest.IMPORTED_REASON)

    with request.app.state.scheduler.holding(acc.id, place="vault"):
        written = notes.land_locked(request.app.state.integrations, conn, acc, op, get_principal(request), then=before)
    return {"commit": written.etag, "notes": n, "images": len(planned.files) - n, "curator": n > 0 and _curator(conn, acc.id),
            "pace": _pace(conn, request, acc.id) if n else None}


def _pace(conn: sqlite3.Connection, request: Request, vault_id: int) -> str | int | None:
    """The pace the imported notes are worked through at (loam.notes_backlog): they join the notes from before. All of
    them now asks for a run, as choosing it does ("later" while the curator is paused or has had its runs for today:
    none is asked), or becomes the suggested number each evening once more than NOW_MAX are left, so an import never
    starts run after run."""
    from loam import notes_backlog  # it reads loam.knowledge_setup, which reads much of loam: imported here
    found = notes_backlog._job(conn, vault_id)
    if found is None or found[0]["backlog_pace"] is None:
        return None
    job, agent = found
    if job["backlog_pace"] != 0:
        return job["backlog_pace"]
    tz = ZoneInfo(request.app.state.settings.timezone)
    try:
        left = ingest.pending(conn, agent, job)[2].left
    except (ApiError, NotFound):  # a grant gone: the import landed, and the curator's next run says what's wrong
        return "now"
    with db.write(conn):
        if left > notes_backlog.NOW_MAX:
            conn.execute("UPDATE ingest_job SET backlog_pace = ? WHERE id = ?", (notes_backlog.SUGGESTED, job["id"]))
            return notes_backlog.SUGGESTED
        if not notes_backlog._runnable(conn, agent, tz):
            return "later"
        notes_backlog.ask(conn, job, agent, datetime.now(tz))  # all of them now: these too, at once
    return "now"


@owner_router.post("/vaults/{vault_id}/import", openapi_extra=UPLOAD)
async def post_import(conn: Conn, request: Request, vault_id: int, looking: Annotated[bool, Query(alias="preview")] = False,
                      wanted: Annotated[str | None, Query(alias="plan", pattern=r"^[0-9a-f]{64}$")] = None) -> dict:
    """multipart/form-data: a .zip as `zip`, or a folder's files as `file` with `paths`. `preview=true` answers what the
    import would do and its `plan`, writing nothing; `plan=` imports exactly that, or answers `409 changed`."""
    if not looking and wanted is None:
        raise Invalid("plan: required to import: the one the preview answered (preview=true first)")
    limit = min(UNPACKED_MAX, await run_in_threadpool(skills.free_space, conn))
    if int(request.headers.get("content-length") or 0) > limit:
        raise _too_large(limit)
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise Invalid("send the notes as multipart/form-data")
    acc = await run_in_threadpool(_local, conn, request, vault_id, "write")
    try:
        form = await MultiPartParser(request.headers, _capped(request, limit), max_files=ENTRIES_MAX, max_fields=4,
                                     max_part_size=8 * MB).parse()
    except MultiPartException as exc:
        raise Invalid(exc.message) from None
    try:
        return await run_in_threadpool(_import, request, conn, acc, form, None if looking else wanted)
    finally:
        await form.close()


# --- undo -------------------------------------------------------------------------------------------------------------


def _added(repo: vault.Repo, commit: str) -> dict[str, str]:
    """What an import's commit added, path → blob, refused (Refused) for any commit that isn't an import of yours
    on the branch: its message, its author and committer loam's for you, one parent, and only files added."""
    if not repo.has(commit) or not repo.ancestor(commit, "HEAD"):
        raise Refused("That import isn't in your notes' history.")
    subject, author, email, parents = repo.out("log", "-1", "--format=%s%x00%an%x00%ce%x00%p", commit).split("\0")
    if not subject.startswith(IMPORT) or author != "loam (me)" or email != vault.AUTHOR_EMAIL or len(parents.split()) != 1:
        raise Refused("That commit isn't an import.")
    raw = repo.git("diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", "--name-status", f"{commit}^", commit).stdout
    parts = raw.decode("utf-8", "surrogateescape").split("\0")
    changes = list(zip(parts[0:-1:2], parts[1::2]))
    if any(status != "A" for status, _ in changes):
        raise Refused("That commit isn't an import.")
    return repo.tree([p for _, p in changes], at=commit) if changes else {}


def undoable(repo: vault.Repo, commit: str) -> tuple[dict[str, str], str | None]:
    """What undoing an import takes out, and why it can't, in words (None: it can): only while every file it added is
    there as it left it."""
    added = _added(repo, commit)
    now = repo.tree(list(added)) if added else {}
    if not any(now.get(p) == s for p, s in added.items()):
        return added, "This import was taken out already."
    if changed := sorted(p for p, s in added.items() if now.get(p) != s):
        more = f" and {len(changed) - 1} more" if len(changed) > 1 else ""
        return added, f"{changed[0]}{more} changed since the import (or moved, or went), so undoing it would lose that."
    return added, None


class UndoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


def _last(request: Request, acc: notes.Access) -> dict:
    with notes.reading():
        repo = notes._repo(request, acc)
        # staff-engineer: the last 50 commits of loam's with the words in them: an import further back isn't offered
        listed = repo.out("log", "-n", "50", "--format=%H %s", "--fixed-strings", f"--committer=<{vault.AUTHOR_EMAIL}>", f"--grep={IMPORT}", "HEAD")
        commit = next((line[:40] for line in listed.splitlines() if line[41:].startswith(IMPORT)), None)
        if commit is None:
            return {"last": None}
        try:
            added, why = undoable(repo, commit)
        except Refused:  # a message that only has the words in it
            return {"last": None}
        at = repo.out("log", "-1", "--format=%cI", commit)
        subject = repo.out("log", "-1", "--format=%s", commit)
    return {"last": {"commit": commit, "at": at, "message": subject, "files": len(added), "undo": why is None, "why": why}}


@owner_router.get("/vaults/{vault_id}/import")
def get_import(conn: Conn, request: Request, vault_id: int) -> dict:
    """Your last import into the base, and whether Undo import may take it out now (`why` not, in words)."""
    return _last(request, _local(conn, request, vault_id))


@owner_router.post("/vaults/{vault_id}/import/undo")
def post_undo(conn: Conn, request: Request, vault_id: int, body: UndoIn) -> dict:
    """Undo import: what that import added taken out, in one commit, while each file is as it left it; else `409
    changed`, in words, nothing written."""
    acc = _local(conn, request, vault_id, "write")
    with notes.reading():
        repo = notes._repo(request, acc)
        head = repo.head()
        try:
            added, why = undoable(repo, body.commit)
        except Refused as exc:
            raise ApiError(422, "refused", str(exc)) from None
    if why:
        raise ApiError(409, "changed", why)
    files: dict[str, Any] = dict.fromkeys(added)  # each one None: out
    notes._land(request, conn, acc, core.WriteOp("batch", fields={"files": files, "head": head, "message": f"Undo import {body.commit[:7]}"}), None)
    return {"files": len(added)}
