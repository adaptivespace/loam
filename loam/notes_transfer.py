"""Taking your notes out of loam, and bringing notes in (#96, ADR 0072 "Export and import"): for the notes kept in loam
only, and yours alone. These routes are /ui/api only (`owner_router`): no agent's token or MCP tool reaches them.

- **Export** is a zip of the base at its commit now, as `git archive` writes it: every note in its folders, with its
  images, and none of git's own files. Your `#private` notes are in it too, which the page says before you download.
"""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from loam import notes
from loam.errors import Invalid
from loam.http import get_db, get_today

owner_router = APIRouter()  # /ui/api only
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def _local(conn: sqlite3.Connection, request: Request, vault_id: int, need: str = "read") -> notes.Access:
    """Your access to the notes kept in loam; a git vault's notes are in its repository already (out of scope: `422`)."""
    acc = notes.access(conn, request, vault_id, need)
    if not acc.config.local:
        raise Invalid("Only the notes kept in loam are exported and imported here: a git vault's are in its repository")
    return acc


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
