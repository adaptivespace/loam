"""The `vault` kind (ADR 0019): a git repository of Markdown notes (an Obsidian vault) that loam clones under
/data/vaults/<integration id>/, fetches on the scheduler and pushes to when a note changes in loam. One source, the
notes on the branch. Agents never touch git or GitHub (ADR 0004): loam does, here.

- **Items:** one per `*.md` file outside the hidden paths, keyed by its path. `etag` is the blob sha; `data` the parsed
  frontmatter, the outgoing wikilinks and embeds, its links into a vault by name
  (`obsidian://open?vault=…&file=…`), the first lines, whether it carries conflict markers and whether it's `#private` (`marked`). The body
  isn't stored: it's in the clone. Notes are read from git's objects, never through the working tree, so a symlink in
  the repository can't point the index at a file outside it; one over NOTE_MAX is indexed by its name only.
- **Pull is a delta from git:** settle the clone (what a run that died left behind), fetch, bring the clone up to the
  remote, then `git diff` from the cursor's commit. loam's own unpushed commits are those between where the remote was
  before the fetch and HEAD, and only those are ever pushed: rebased onto the remote, or merged with the conflict
  markers committed (never resolved by loam); a remote whose history was rewritten (a force-push) is taken as it is,
  with loam's unpushed commits put back on top. A first sync, another branch, changed hidden paths or a cursor whose
  commit the clone doesn't have (a restore re-cloned it) lists every note again. A clone of another address or branch,
  or one loam can't settle, is cloned again.
- **Writes are commits:** create, update or delete one note with the blob sha as the ETag; each is one commit,
  authored `loam (<who>)`, pushed at once. A push the remote refuses as not a fast-forward drops the commit, brings the
  clone up to the remote and writes again if the note didn't change there (else a Conflict with its version). A write
  that can't be pushed is dropped, so what the caller is told is what GitHub has.
- **A base kept in loam** (`local`, ADR 0072): the same, with no remote and so no token: a repository loam makes itself,
  at most one. It's the notes' only copy, so it's never cloned, emptied, replaced or made again: what loam can't read needs
  attention and stays as it is (`_kept`), and no vault that gets its folder clones over it (ONLY_COPY). A write's commit is
  the whole write, on disk before it's answered (DURABLE), and the source's cursor moves to it with the index (`_recorded`).
  It's in loam's backup (loam.notes_backup), and a restore takes it back, keeping the version before (`Repo.turn`, `back`).
- **The token** (a fine-grained PAT for this one repository) reaches only git's environment, through a credential
  helper for the vault's host that reads it from there: never a URL, an argument, `.git/config` or a log. Git runs
  without system or global configuration, without hooks, over https only, with an empty home of its own.

Errors name the host only.
"""

import hashlib
import json
import logging
import math
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import unicodedata
import uuid
import zlib
from contextlib import suppress
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal
from urllib.parse import unquote, urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from loam.errors import Invalid
from loam.integrations.core import (
    AuthError, ConfigError, Conflict, Ctx, IntegrationError, Item, PullResult, ReadOnly, Refused, RetryableError, SourceInfo,
    SourceState, Unreachable, Window, WriteOp, Written, host_of,
)
from loam.levels import DEFAULT, Level

SOURCE_ID = "notes"
RULES = 5  # how a listing decides what's a note: 2, hidden paths whatever the case; 3, tool folders at any depth;
# 4, links into a vault by name, which the notes listed before it don't have; 5, `private` (`marked`)
GIT = "git"  # the binary, from PATH
NAME_MAX = 255  # bytes in a file's or a folder's name, as Linux's and macOS's disks take it
PATH_MAX = 1000  # characters in a note's path, as a write's route takes one (loam.notes.NotePath)
ROOM = 64 * 1024 * 1024  # bytes a batch leaves free on the disk beyond what it writes (Vault._batch)
GIT_TIMEOUT = 100.0  # seconds a git command may take; a clone, CLONE_TIMEOUT
CLONE_TIMEOUT = 780.0  # a first clone of a large vault (some are hundreds of MB on GitHub)
RUN_TIMEOUT = 900.0  # the scheduler's limit for one of a vault's runs (Vault.run_timeout): a clone, then the rest
# Never items, and never written, whatever the vault's own hidden paths say: git's, Obsidian's and the agent tools' folders.
HIDDEN_ALWAYS = (".git/", ".obsidian/", ".trash/", ".agents/", ".claude/", ".gemini/", ".opencode/")
TOOL_FOLDERS = frozenset(p.rstrip("/").casefold() for p in HIDDEN_ALWAYS)  # hidden at any depth, not only the root
# What agents take as their instructions, wherever it is: an agent may read it, never write it, so one led astray
# can't rewrite the rules another follows. staff-engineer: the files of the agents that run on the vaults (Claude Code,
# Codex and OpenCode's AGENTS.md, Gemini); another tool's (.github/copilot-instructions.md) joins here if it ever runs there.
INSTRUCTIONS = frozenset({"agents.md", "claude.md", "claude.local.md", "gemini.md"})
NOTE_MAX = 2 * 1024 * 1024  # a note larger than this is indexed by its name only
# staff-engineer: a note larger than this is `#private` without being read: reading it for the tag would cost a
# sync (and a diff, and a write's check) its whole size in memory. 20 MB is ten times NOTE_MAX, far past any note a
# person writes; a vault that keeps larger ones in Markdown would scan them in chunks (git cat-file --batch) instead.
MARK_MAX = 20 * 1024 * 1024
BATCH = 32 * 1024 * 1024  # bytes of notes read from git at a time
FRONTMATTER_MAX = 64 * 1024
FRONTMATTER_END = re.compile(r"^(?:---|\.\.\.)[ \t]*\r?$", re.MULTILINE)  # the line that ends a frontmatter, after its first
EXCERPT = 300  # characters of the body after the frontmatter
LINKS_MAX = 500
TITLE_MAX = 500
PATHS_MAX = 50  # hidden or append-only paths per vault
PATHSPECS_MAX = 500  # paths on one git command line; more, and the whole tree is listed instead
AUTHOR_EMAIL = "loam@localhost"
# Its committer address before the rename (ADR 0068): the commits it made then are its own too, in every vault's history and in
# one not yet pushed when the name changed. Never drop it.
OLD_EMAIL = "titan@localhost"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's tree with nothing in it: what a root commit is diffed against
# A credential helper that answers git's "get" with the token from git's own environment, and nothing else.
HELPER = '!f() { test "$1" = get && printf "username=x-access-token\\npassword=%s\\n" "$LOAM_VAULT_TOKEN"; }; f'
SAFE = ("-c", "credential.helper=", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.autocrlf=false",
        "-c", "core.quotePath=false", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "submodule.recurse=false",
        "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=30", "-c", "merge.conflictStyle=merge")
# For a base kept in loam, whose repository is its only copy: a write's objects, its branch and the index are on disk when
# git returns. Git's own default (2.36 on) syncs packs only, none of what a commit makes: a power cut could lose it.
# And no `git maintenance run --auto --detach` after a command: it would go on in the repository after git returns, outside
# the run lock loam's work on it assumes (its stale locks cleared, the folder moved), and from git 2.5x repacks and prunes.
# git's tidying runs once a night instead, after the backup, under the run lock and in the foreground (`Repo.gc`).
DURABLE = ("-c", "core.fsync=added", "-c", "maintenance.auto=false")
# `Repo.gc`'s: in the foreground, and what it prunes at git's defaults, whatever the repository's own config says.
GC = ("gc.autoDetach=false", "gc.pruneExpire=2.weeks.ago", "gc.reflogExpire=90.days", "gc.reflogExpireUnreachable=30.days")
# In .git, what a `git gc` stopped leaves that would stop the next one: its pid file (git ignores it after 12 hours) and the
# locks only it takes here. Not a ref's or the index's: a write's or `loam` drill's (outside the run lock) may be one of them.
GC_LEFT = ("gc.pid", "packed-refs.lock", "objects/info/commit-graph.lock", "objects/info/commit-graphs/commit-graph-chain.lock")
KEPT = "refs/loam/kept/"  # in such a repository: each version a restore took it back from, named for its commit (Repo.turn)
ONLY_COPY = "loam-only-copy"  # a file in such a repository's .git: loam never clones over a folder that has it, whatever the config says
MOVES = ("Organise ", "Put back ")  # how loam's commits that move notes start (Repo.moves): no other write's does
BATCH_INDEX = "loam-batch-index"  # in its .git: the index a batch builds its commit in (Vault._batch), never the repository's own
# A wikilink or embed: `!`, the target, its heading or block (`#…`, `^…`) and its alias, as lib/knowledge.ts reads them.
WIKILINK = re.compile(r"(!?)\[\[([^\[\]|#^\n]+)([#^][^\[\]|\n]*)?(?:\|([^\[\]\n]*))?\]\]")
# Where a link to an Obsidian URI starts: a Markdown link's address, `](…)` or `](<…>)` (spaces and one line end
# allowed before it, as CommonMark does), or an autolink, `<…>`.
URI = re.compile(r"(?:(\]\([ \t]*(?:\n[ \t]*)?)(<)?|(<))(?=obsidian://open\?)", re.IGNORECASE)
PUNCTUATION = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")  # what a backslash escapes in CommonMark
SPACES = " \t\n\r\f\v"  # what's trimmed off a URI's parameter, here and in lib/knowledge.ts alike
BRANCH = re.compile(r"^(?!-)(?!.*\.\.)[A-Za-z0-9._/-]{1,200}$")
# A repository's host as a vault's address may name it: a name or an IPv4 address, or an IPv6 one in brackets, and a port.
# Nothing else, since it's spelled into git's `-c credential.<scheme>://<host>.helper=` (helper), which git splits at its first `=`.
HOST = re.compile(r"^([A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?$")
# A generated index's templates: `{field}` or `{field|what it says when the note has none}`, a field a frontmatter
# key or one of the note's own (loam.vault_index.render); `{{` and `}}` are a brace.
TEMPLATE = re.compile(r"\{\{|\}\}|\{([^{}|\n]+)(?:\|([^{}\n]*))?\}")
TEMPLATE_MAX = 300
_home: str | None = None
log = logging.getLogger(__name__)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")  # overrides that make a name read otherwise


def clean_path(value: str, normalize: bool = True) -> str:
    """A path inside the vault as git spells it: relative, `/`-separated, no `.` or `..` part, no control character
    (a newline would end up in a commit message); NFC unless `normalize` is off (a note's key, as git spelled it)."""
    path = nfc(value.strip()) if normalize else value
    parts = path.split("/")
    if not path or path.startswith("/") or "\\" in path or any(unicodedata.category(c) == "Cc" or c in BIDI for c in path) \
            or any(p in ("", ".", "..") for p in parts[:-1]) or parts[-1] in (".", ".."):
        raise ValueError(f"{value!r} isn't a path inside the vault")
    return path


def under(path: str, prefixes: tuple[str, ...]) -> bool:
    """Whether a path is one of these, or inside one (a prefix ending in `/` is a folder), whatever the case: on a Mac's
    disk `.Claude/` is `.claude/`, so a note there would land in the hidden folder."""
    path = nfc(path).casefold()
    return any(path == (q := nfc(p).casefold()).rstrip("/") or path.startswith(q if q.endswith("/") else q + "/") for p in prefixes)


def concealed(path: str, prefixes: tuple[str, ...]) -> bool:
    """Hidden: under one of these prefixes, or anywhere inside git's, Obsidian's or an agent tool's folder."""
    return under(path, prefixes) or any(nfc(part).casefold() in TOOL_FOLDERS for part in path.split("/")[:-1])


def case_twin(path: str, paths) -> str | None:
    """The existing file or folder that `path`, or one of its folders, matches only when case is ignored: on a Mac's disk
    (Obsidian's clone, a runner's) the two would be one, so a new note there would land in another's folder."""
    parts = path.split("/")
    known: dict[str, set[str]] = {}
    for p in paths:
        q = p.split("/")
        for i in range(1, len(q) + 1):
            prefix = "/".join(q[:i])
            known.setdefault(nfc(prefix).casefold(), set()).add(prefix)
    for i in range(1, len(parts) + 1):
        prefix = "/".join(parts[:i])
        spelled = known.get(nfc(prefix).casefold(), set())
        if spelled and prefix not in spelled:
            return sorted(spelled)[0]
    return None


def in_the_way(path: str, paths) -> str | None:
    """The file that is one of `path`'s folders (`a.md`, for `a.md/b.md`), or `path` itself when it's a folder of one of
    `paths`: no disk holds both, so a write there would fail. None when nothing is."""
    paths = set(paths)
    parts = path.split("/")
    for i in range(1, len(parts)):
        if (prefix := "/".join(parts[:i])) in paths:
            return prefix
    return path if any(p.startswith(path + "/") for p in paths) else None


def path_problem(path: str) -> str | None:
    """Why a batch may make no file at `path` (Vault._batch, and an import's preview of it), in words; None when it may: a
    path inside the vault as loam writes one (`clean_path`: NFC, nothing around it to trim), UTF-8, not a Windows drive's,
    at most PATH_MAX characters and NAME_MAX bytes a name."""
    try:
        path.encode("utf-8")
        if clean_path(path) != path:
            return "its name has a space at its start or end, or isn't written as loam writes names"
    except ValueError:  # UnicodeEncodeError too
        return "its name isn't one a file inside your notes can have (absolute, .., a backslash or a control character)"
    if re.match(r"[A-Za-z]:(/|$)", path):  # Windows's C:/
        return "its name is absolute"
    if len(path) > PATH_MAX:
        return f"its path is longer than {PATH_MAX:,} characters"
    if any(len(part.encode()) > NAME_MAX for part in path.split("/")):
        return f"a name in its path is longer than {NAME_MAX} bytes"
    return None


class Names:
    """The files of a tree, and what's added to them, to tell in one look whether a new path clashes with one: the same
    file or folder spelled otherwise (by case, or by Unicode's two ways of writing an accent: on a Mac's disk they're
    one), or a file where a folder is, or the other way round. `case_twin` and `in_the_way` for many paths at once."""

    def __init__(self, paths: Iterable[str] = ()):
        self.files: set[str] = set()
        self.spelled: dict[str, set[str]] = {}
        for p in paths:
            self.add(p)

    def add(self, path: str) -> None:
        self.files.add(path)
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            self.spelled.setdefault(nfc(prefix).casefold(), set()).add(prefix)

    def clash(self, path: str) -> str | None:
        """What's in the way of a new file at `path`: a file there, or its or a folder's name spelled otherwise, or a file
        where one of its folders would be, or a folder at it; None for nothing."""
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            spelled = self.spelled.get(nfc(prefix).casefold(), set())
            if spelled and prefix not in spelled:
                return sorted(spelled)[0]
            if prefix in self.files or (i == len(parts) and spelled):
                return prefix
        return None


def blob_sha(data: bytes) -> str:
    """The sha git gives a file of these bytes: the etag a note at them has."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def attached(path: str) -> bool:
    """A file a note embeds, as loam writes one: in the top folder Attachments/ (any case), and not a note."""
    return not path.endswith(".md") and "/" in path and nfc(path.split("/", 1)[0]).casefold() == "attachments"


def repository_key(url: str) -> str:
    """A repository's address as loam compares it: in lowercase, without https's own port (443), a trailing / or .git, so
    the same repository typed another way is found as the one it is (scripts/vault-add.sh changes its vault; Settings →
    Setup refuses a second). staff-engineer: the path's case too, as GitHub, GitLab and Gitea ignore it; a host that
    told Notes from notes would have them taken for one repository."""
    parts = urlsplit(url.strip())
    scheme, netloc = parts.scheme.lower(), parts.netloc.lower()
    netloc = netloc.removesuffix(":443") if scheme == "https" else netloc
    return f"{scheme}://{netloc}{parts.path.rstrip('/').casefold().removesuffix('.git')}"


def helper(url: str) -> tuple[str, ...]:
    """The credential helper, for the vault's own scheme and host only: a redirect elsewhere gets no token."""
    parts = urlsplit(url)
    return ("-c", f"credential.{parts.scheme}://{parts.netloc}.helper={HELPER}")  # netloc: no user info (refused), a port kept


def only_copy(folder: Path) -> bool:
    """Whether this folder is a base kept in loam (`Repo.init`): its notes have no other copy."""
    return (folder / ".git" / ONLY_COPY).exists()


class VaultConfig(BaseModel):
    """Where the repository is (or `local`: nowhere but in loam), which branch (empty: the remote's default), the paths no agent is ever served, those a
    write may only add to the end of, and its level (loam.levels, ADR 0066), which only a fresh code changes."""

    model_config = ConfigDict(extra="forbid")

    local: bool = False  # kept in loam, with no remote (ADR 0072): no url or branch; never changed once made (Vault.reconfigured)
    url: Annotated[str, Field(validate_default=True)] = ""  # after `local`, which its check reads: needed without it
    branch: str = ""
    hidden_paths: list[str] = []
    append_only_paths: list[str] = []
    level: Level = DEFAULT  # restricted, standard or private (loam.levels); above standard, reading it restricts an agent
    owner_emails: list[str] = []  # the addresses your own commits carry (Obsidian's git): a note's provenance is `owner`
    # The name Obsidian knows it by (its folder's), as `obsidian://open?vault=` says it: links from a note reach
    # it only by this name; empty, and no link across vaults reaches it.
    obsidian_vault: str = ""
    # Where agents' notes are linted on every write (loam.lint): the notes in a folder inside one of these.
    lint_paths: list[str] = []
    # The vault's index notes (none by default): the vault lint asks that each lists the
    # typed notes below its folder and that its entries' notes exist; each is a hub, never linted as a typed note.
    index_paths: list[str] = []
    # The index notes loam generates from the notes' frontmatter (none by default), each also in index_paths: a
    # section a note (`index_section`, its heading) and a row (`index_row`), templates (TEMPLATE); the vault lint's
    # index rules are off for them, and an agent's write to one is refused (loam.vault_index).
    generated_index_paths: list[str] = []
    index_section: str = "{type}"
    index_row: str = "- {link}: {summary}"
    # Where a note the vault lints is asked for a one-line `summary:` in its frontmatter (nowhere by default).
    summary_paths: list[str] = []

    @field_validator("url")
    @classmethod
    def _url(cls, value: str, info: ValidationInfo) -> str:
        value = value.strip()
        if info.data.get("local"):
            if value:
                raise ValueError("notes kept in loam have no address")
            return value
        parts = urlsplit(value)  # staff-engineer: urlsplit drops a tab or line end silently, so those are refused here first
        # no space, control, format (a zero-width space, a right-to-left override) or unassigned character: none spoofs the address
        if any(c.isspace() or unicodedata.category(c)[0] == "C" for c in value) or not HOST.match(parts.netloc) \
                or parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment \
                or parts.path.strip("/") == "":
            raise ValueError("use the repository's https:// address, e.g. https://github.com/you/notes.git, without a token in it")
        return value

    @field_validator("branch")
    @classmethod
    def _branch(cls, value: str, info: ValidationInfo) -> str:
        value = value.strip()
        if value and info.data.get("local"):
            raise ValueError("notes kept in loam have no branch to choose")
        if value and not BRANCH.match(value):
            raise ValueError("a branch name: letters, digits, . _ / and -")
        return value

    @field_validator("hidden_paths", "append_only_paths", "lint_paths", "index_paths", "generated_index_paths", "summary_paths")
    @classmethod
    def _paths(cls, value: list[str]) -> list[str]:
        if len(value) > PATHS_MAX:
            raise ValueError(f"at most {PATHS_MAX} paths")
        return list(dict.fromkeys(clean_path(p) for p in value if p.strip()))

    @field_validator("index_paths", "generated_index_paths")
    @classmethod
    def _notes(cls, value: list[str]) -> list[str]:  # after _paths: each is clean already
        if any(not p.casefold().endswith(".md") for p in value):
            raise ValueError("an index is a note: its path, ending .md")
        return value

    @field_validator("index_section", "index_row")
    @classmethod
    def _template(cls, value: str) -> str:
        value = value.strip()
        if len(value) > TEMPLATE_MAX or "\n" in value or "\r" in value:
            raise ValueError(f"one line, at most {TEMPLATE_MAX} characters")
        if re.search(r"[{}]", TEMPLATE.sub("", value)):
            raise ValueError("a field is {name} or {name|what it says without one}; write a brace as {{ or }}")
        return value

    @model_validator(mode="after")
    def _generated(self) -> "VaultConfig":
        """A generated index is one of the vault's index notes, a note loam may write and keeps whole (never hidden,
        append-only or agents' instructions); a summary is asked only where the vault lints."""
        named = {nfc(p).casefold() for p in self.index_paths}
        for p in self.generated_index_paths:
            if nfc(p).casefold() not in named:
                raise ValueError(f"generated_index_paths: {p} is an index, so name it in index_paths too")
            if concealed(p, self.hidden()) or under(p, tuple(self.append_only_paths)) or nfc(PurePosixPath(p).name).casefold() in INSTRUCTIONS:
                raise ValueError(f"generated_index_paths: {p} is hidden, append-only or agents' instructions, so loam can't keep it")
        if not any(m[1] for m in TEMPLATE.finditer(self.index_row)):
            raise ValueError("index_row: a row needs a field of its note, e.g. - {link}: {summary}")
        for p in self.summary_paths:
            if not under(p, tuple(lp if lp.endswith("/") else lp + "/" for lp in self.lint_paths)):
                raise ValueError(f"summary_paths: {p} isn't inside a lint path, and a summary is asked only of the notes the vault lints")
        return self

    @field_validator("owner_emails")
    @classmethod
    def _emails(cls, value: list[str]) -> list[str]:
        if len(value) > PATHS_MAX:
            raise ValueError(f"at most {PATHS_MAX} addresses")
        out = [v.strip() for v in value if v.strip()]
        if any(not re.fullmatch(r"[^@\s]+@[^@\s]+", v) for v in out):
            raise ValueError("an email address per entry")
        return list(dict.fromkeys(out))

    @field_validator("obsidian_vault")
    @classmethod
    def _obsidian(cls, value: str) -> str:
        value = nfc(value.strip())
        if len(value) > 200 or any(c in "/\\" or unicodedata.category(c) == "Cc" or c in BIDI for c in value):
            raise ValueError("the vault's folder name, as Obsidian shows it: no / or \\")
        return value

    def hidden(self) -> tuple[str, ...]:
        return HIDDEN_ALWAYS + tuple(self.hidden_paths)


# --- what loam keeps of a note ---------------------------------------------------------------------------------------


class _Loader(yaml.SafeLoader):
    """YAML without aliases: a note's frontmatter may be anyone's (a colleague's, on the work repository), and aliases
    are how a small document expands into a huge one."""

    def compose_node(self, parent, index):  # type: ignore[override]
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases aren't allowed in frontmatter")
        return super().compose_node(parent, index)


def _plain(value: Any) -> Any:
    """Frontmatter as JSON: dates as ISO strings, `.inf` and `.nan` as text, anything else YAML can make as text."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def frontmatter(text: str) -> tuple[dict, str, bool]:
    """(the frontmatter, the body after it, whether it parsed). No frontmatter: ({}, text, True)."""
    text = text.removeprefix("﻿")
    first, sep, rest = text.partition("\n")
    if first.rstrip("\r") != "---" or not sep:
        return {}, text, True
    end = FRONTMATTER_END.search(rest)
    if end is None:
        return {}, text, False
    raw, body = rest[:end.start()], rest[end.end():].lstrip("\r\n")
    if len(raw) > FRONTMATTER_MAX:
        return {}, body, False
    try:  # anything a hostile document can make the parser raise (nesting too deep, an integer too long) is a bad header
        loaded = _plain(yaml.load(raw, Loader=_Loader)) if raw.strip() else {}
    except Exception:
        return {}, body, False
    if not isinstance(loaded, dict):
        return {}, body, False
    return loaded, body, True


FENCE = re.compile(r"[ \t>]*(`{3,}|~{3,})(.*)")  # a fence's line, in a quote too: its run of ``` or ~~~, and what follows it
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")  # inline code on one line, of any number of backticks


def _fenced(lines: list[str]) -> Iterator[tuple[str, bool]]:
    """Each line, and whether it's fenced code (its fences too): a fence closes on a run of its own character at least
    as long, with nothing after it, as CommonMark has it."""
    fence = None
    for line in lines:
        m = FENCE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
            yield line, fence is not None
        else:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence = None
            yield line, True


def _unfenced(body: str) -> str:
    """The body without its fenced code blocks (``` or ~~~), line by line."""
    return "\n".join(line for line, code in _fenced(body.split("\n")) if not code)


def outgoing(body: str) -> tuple[list[str], list[str], list[dict]]:
    """Everything a body links to: its wikilinks' notes and its embeds' files, by the name written (Obsidian resolves
    it), and its links into a vault by name, Obsidian's URIs (`[a](obsidian://open?vault=…&file=…)`:
    `{"vault", "target"}`), in order, once each. Fenced code isn't looked at."""
    text = _unfenced(body)
    links: dict[str, None] = {}
    embeds: dict[str, None] = {}
    for m in WIKILINK.finditer(text):
        target = m.group(2).strip()
        if target:
            (embeds if m.group(1) else links).setdefault(target, None)
    across: dict[tuple[str, str], None] = {}
    for m in URI.finditer(text):
        address = _address(text, m.end(), angled=bool(m.group(2) or m.group(3)), escapes=bool(m.group(1)))
        found = vault_link(address) if address else None
        if found:
            across.setdefault(found, None)
    return list(links)[:LINKS_MAX], list(embeds)[:LINKS_MAX], [{"vault": v, "target": t} for v, t in list(across)[:LINKS_MAX]]


def _address(text: str, at: int, angled: bool, escapes: bool) -> str | None:
    """A link's address from `at`, as CommonMark (and so marked, which renders it) reads it, or None for one that isn't:
    between `<` and `>`, or up to the space or the `)` that isn't one of its own pairs (`file=Note%20(draft)` keeps its
    brackets). In a Markdown link's address a backslash escapes punctuation (`\\)` is a `)`); in an autolink, nothing.
    One line at most."""
    end = text.find("\n", at)
    line = text[at:] if end < 0 else text[at:end]
    out: list[str] = []
    depth, i = 0, 0
    while i < len(line):
        c = line[i]
        if escapes and c == "\\" and i + 1 < len(line) and line[i + 1] in PUNCTUATION:
            out.append(line[i + 1])
            i += 2
            continue
        if angled and c == ">":
            return "".join(out)
        if angled and (c == "<" or (not escapes and (c.isspace() or ord(c) < 0x20))):
            return None  # not a link: `<` inside, or an autolink with a space
        if not angled and (c.isspace() or ord(c) < 0x20 or c == "﻿" or (c == ")" and depth == 0)):
            return "".join(out) if depth == 0 else None
        depth += {"(": 1, ")": -1}.get(c, 0) if not angled else 0
        out.append(c)
        i += 1
    return None  # the line ended first: no `>`, or no `)` that closes the link


def vault_link(uri: str) -> tuple[str, str] | None:
    """An `obsidian://open` URI's vault and note, decoded, or None: the note is Obsidian's `file`, a path from the
    vault's root or a name, its `.md` left out. Percent-decoding only, never a form's: `+` is a plus, as Obsidian's own
    URIs (encodeURIComponent) mean it. A parameter given twice counts the first time, empty or not. lib/knowledge.ts's
    vaultLink reads them the same way."""
    query = uri.split("?", 1)[1].split("#", 1)[0] if "?" in uri else ""
    params: dict[str, str] = {}
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        params.setdefault(unquote(key, errors="replace"), unquote(value, errors="replace"))
    name, target = nfc(params.get("vault", "").strip(SPACES)), params.get("file", "").strip(SPACES)
    return (name, target) if name and target and len(name) <= 200 and len(target) <= 1000 else None


def has_markers(text: str) -> bool:
    """Whether a merge left conflict markers: a `<<<<<<<` line, then `=======`, then `>>>>>>>`, in one pass. Fenced code
    counts too: git puts markers wherever the lines clash."""
    state = 0
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if state == 0 and (line == "<<<<<<<" or line.startswith("<<<<<<< ")):
            state = 1
        elif state == 1 and line == "=======":
            state = 2
        elif state == 2 and (line == ">>>>>>>" or line.startswith(">>>>>>> ")):
            return True
    return False


# The tag `#private` written in a note's text: not after a letter, digit, `#`, `&` or `/` (a word, a heading link's
# `[[Note#private]]`, an entity, a URL's fragment), nor followed by what would make it another tag (`#privately`,
# `#private-ish`); a tag below it (`#private/health`) counts, as Obsidian's tag search counts it.
PRIVATE_TAG = re.compile(r"(?<![\w#&/])#private(?![\w-])", re.IGNORECASE)


def marked(text: str, fm: dict, parsed: bool) -> bool:
    """Whether a note is `#private` (ADR 0066's part 3b amendment): its frontmatter's `tags` (or `tag`) hold
    `private` or a tag below it (`private/…`), in any case, with or without its `#`; or its text has `#private` anywhere
    (`PRIVATE_TAG`), its frontmatter's lines and fenced code included, which Obsidian doesn't count: loam's answer is
    never narrower than Obsidian's. A frontmatter that doesn't read, with the word in it, counts too: fail closed."""
    for key, value in fm.items():  # `Tags`, `TAGS` and `Tag` too: YAML's keys keep their case, Obsidian's don't
        if str(key).casefold() not in ("tags", "tag"):
            continue
        for t in value if isinstance(value, list) else re.split(r"[\s,]+", value) if isinstance(value, str) else []:
            tag = str(t).strip().lstrip("#").casefold()
            if tag == "private" or tag.startswith("private/"):
                return True
    return bool(PRIVATE_TAG.search(text)) or (not parsed and "private" in text.casefold())


PRIVATE_BYTES = re.compile(PRIVATE_TAG.pattern.encode(), re.IGNORECASE)  # the same, in a note's bytes (ASCII's \w)


def marked_large(raw: bytes) -> bool:
    """`marked`, for a note over NOTE_MAX, never decoded whole: the frontmatter from its head (one longer than that
    doesn't read, so the word in it counts), the tag anywhere in its bytes."""
    head = raw[:FRONTMATTER_MAX + 4096].decode("utf-8", "replace")
    fm, _, parsed = frontmatter(head)
    return marked(head, fm, parsed) or bool(PRIVATE_BYTES.search(raw))


def note(path: str, blob: str, raw: bytes | None, committed: datetime | None, size: int) -> Item:
    """A note's item; one over NOTE_MAX is indexed by its name only, and whether it's `#private` (`marked_large`; with
    no `raw`, or over MARK_MAX, it isn't read for it: `private`, failing closed)."""
    if raw is None or size > NOTE_MAX:
        return Item(path, PurePosixPath(path).stem, starts_at=committed, etag=blob, data={
            "frontmatter": {}, "links": [], "embeds": [], "vault_links": [], "excerpt": "", "conflict": False, "size": size, "too_large": True,
            "private": raw is None or size > MARK_MAX or marked_large(raw)})
    text = raw.decode("utf-8", "replace")
    fm, body, parsed = frontmatter(text)
    links, embeds, across = outgoing(body)
    title = fm.get("title")
    title = (title.strip() if isinstance(title, str) else "")[:TITLE_MAX] or PurePosixPath(path).stem
    data = {"frontmatter": fm, "links": links, "embeds": embeds, "vault_links": across, "excerpt": " ".join(body.split())[:EXCERPT],
            "conflict": has_markers(text), "size": size, "private": marked(text, fm, parsed)}
    if not parsed:
        data["frontmatter_invalid"] = True
    return Item(path, title, starts_at=committed, etag=blob, data=data)


class Resolver:
    """Which note a wikilink's target is, by Obsidian's rule: a name alone is the note of that name anywhere in the vault,
    when there's one (two of one name: neither, only a path picks one); a target with a `/` is a path from the vault's
    root, or the one note whose path ends so. Case and Unicode normalisation don't matter, as in Obsidian on a Mac."""

    def __init__(self, paths):
        self.by_name: dict[str, list[str]] = {}
        self.by_path: dict[str, str] = {}
        for p in paths:
            if p.endswith(".md"):
                key = nfc(p[:-3]).casefold()
                self.by_path[key] = p
                self.by_name.setdefault(key.rsplit("/", 1)[-1], []).append(p)

    def matches(self, target: str) -> list[str]:
        """Every note the target could be: one, the note it resolves to; two or more, neither (the vault lint says
        which)."""
        key = nfc(target.strip()).casefold().removesuffix(".md")
        if "/" not in key:
            return list(self.by_name.get(key, []))  # a copy: the caller's to keep
        if key in self.by_path:
            return [self.by_path[key]]
        # staff-engineer: a target with a folder that isn't a path from the root scans every note, so the vault lint's
        # links cost notes × such links (O(n·L)); fine at a few thousand. An index by each path's suffixes is the upgrade.
        return [p for k, p in self.by_path.items() if k.endswith("/" + key.lstrip("/"))]

    def resolve(self, target: str) -> str | None:
        found = self.matches(target)
        return found[0] if len(found) == 1 else None

    def target(self, path: str) -> str:
        """What a wikilink to the note at `path` says to reach it: its name when that's the one note of that name, else its
        path, without `.md`.
        staff-engineer: a name with `#`, `^`, `|`, `[` or `]` (which Obsidian warns against) makes a broken link; and your
        notes in hidden paths are never items, so a name one of them shares is ambiguous in Obsidian though unique here.
        Escaping, and resolving over the clone's whole tree, are the upgrades if a vault needs them."""
        stem = PurePosixPath(path).stem
        return stem if self.resolve(stem) == path else path.removesuffix(".md")


def relink(text: str, target: Any) -> str:
    """The text with each wikilink outside code (fenced or inline) given the target `target` returns for it (None: as it is), keeping
    its heading, block, alias and `!`."""
    def swap(m: re.Match) -> str:
        new = target(m.group(2))
        if new is None:
            return m.group(0)
        start, end = m.start(2) - m.start(0), m.end(2) - m.start(0)
        return m.group(0)[:start] + new + m.group(0)[end:]

    out = []
    for line, code in _fenced(text.split("\n")):
        if not code:  # between its inline code
            parts, at = [], 0
            for m in CODE_SPAN.finditer(line):
                parts += [WIKILINK.sub(swap, line[at:m.start()]), m.group(0)]
                at = m.end()
            line = "".join(parts) + WIKILINK.sub(swap, line[at:])
        out.append(line)
    return "\n".join(out)


def relinked(repo: "Repo", moves: dict[str, str], tree: dict[str, str]) -> dict[str, bytes | None]:
    """The files of moving notes (`moves`, old path → new, against `tree`, the files at the commit it's written on): each
    note under its new path, and every note (yours in hidden paths too) whose wikilinks resolved to one, with those
    links pointing at it: a link that spells out a folder by its new path; one by its name as it is when the name stays
    (a move), else by its new name when that's unique, else by its path. A link the moves would take to another note (one
    whose path ends the same) points at the one it did, by its path. A note's new path taken is refused."""
    for old, new in moves.items():
        rest = [p for p in tree if p != old]
        if new in rest or case_twin(new, rest) or in_the_way(new, rest) or list(moves.values()).count(new) > 1:
            raise Refused(f"there's a note at {new} already (or a file or folder spelled otherwise there)")
    notes = {p: s for p, s in tree.items() if p.endswith(".md") and not concealed(p, HIDDEN_ALWAYS)}
    before, after = Resolver(notes), Resolver([moves.get(p, p) for p in notes])

    def target(link: str) -> str | None:
        """What a link must say after the moves (None: as it is)."""
        was = before.resolve(link)
        if was in moves:
            new = moves[was]
            if "/" in link:
                return new.removesuffix(".md")
            if PurePosixPath(new).stem == PurePosixPath(was).stem:
                return None  # a name: the same note's after a move
            return PurePosixPath(new).stem if after.resolve(PurePosixPath(new).stem) == new else new.removesuffix(".md")
        if was is not None and after.resolve(link) != was:
            return was.removesuffix(".md")
        return None

    sizes = repo.sizes(list(notes.values()))
    changes: dict[str, bytes | None] = dict.fromkeys(moves)
    for content in repo.blobs([s for s in dict.fromkeys(notes.values()) if sizes[s] <= NOTE_MAX], sizes):
        for p, sha in notes.items():
            if sha not in content:
                continue
            text = content[sha].decode("utf-8", "surrogateescape")
            rewritten = relink(text, target)
            if p in moves:
                changes[moves[p]] = rewritten.encode("utf-8", "surrogateescape")
            elif rewritten != text:
                changes[p] = rewritten.encode("utf-8", "surrogateescape")
    for old, new in moves.items():
        if new not in changes:  # too large to read for its links: moved as it is
            changes[new] = repo.blob(tree[old])
    return changes


# --- the cursor ---------------------------------------------------------------------------------------------------------


@dataclass
class Cursor:
    head: str  # the commit the stored items are of
    branch: str
    hidden: list[str]  # the hidden paths they were listed with
    conflicts: list[str] = field(default_factory=list)  # notes with conflict markers in them, as of `head`
    rules: int = 1  # RULES the items were listed by; older: a full listing (hidden paths compared case-blind since 2)

    def dump(self) -> str:
        return json.dumps({"v": 1, **asdict(self)}, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def load(cls, raw: str | None) -> "Cursor | None":
        try:
            d = json.loads(raw or "")
            if d.pop("v") != 1:
                return None
            return cls(**d)
        except (ValueError, TypeError, KeyError, AttributeError):
            return None


# --- git --------------------------------------------------------------------------------------------------------------

_AUTH = re.compile(r"Authentication failed|could not read (Username|Password)|Invalid username or password|terminal prompts disabled"
                   r"|returned error: 40[13]|Permission to .* denied|Repository not found|HTTP Basic: Access denied", re.IGNORECASE)
_READ_ONLY = re.compile(r"Permission to .* denied|returned error: 403|You are not allowed to push|User permission denied", re.IGNORECASE)
_NO_BRANCH = re.compile(r"Remote branch .* not found|couldn't find remote ref", re.IGNORECASE)
_REJECTED = re.compile(r"\[rejected\].*\((fetch first|non-fast-forward)\)", re.IGNORECASE)
_REFUSED = re.compile(r"\[remote rejected\][^(\n]*\(([^)\n]{1,200})\)", re.IGNORECASE)
# Why a command that reached for the remote failed, and how: Unreachable when it never answered (Settings → Setup says
# so in plain words, ADR 0062), a RetryableError like any other to a sync.
_WHY = ((re.compile(r"Could not resolve host", re.I), "the host isn't found", Unreachable),
        (re.compile(r"timed out", re.I), "timed out", Unreachable),
        (re.compile(r"too slow", re.I), "timed out", RetryableError),  # it answered, slowly
        (re.compile(r"Connection refused|Failed to connect", re.I), "connection refused", Unreachable),
        (re.compile(r"returned error: 429", re.I), "too many requests (HTTP 429)", RetryableError),
        (re.compile(r"returned error: (5\d\d)", re.I), "HTTP {0}", RetryableError))


class Rejected(Exception):
    """The remote refused a push as not a fast-forward."""


# What a base kept in loam that `_kept` refuses offers you (Settings → Sources), and how loam.integrations.api knows it does.
KEEP = "Keep the notes as they are now"


class Keepable(ConfigError):
    """A base kept in loam that only you get out of (`Vault.keep`, or a backup put back): its branch went back over notes
    loam saved, or a note's copy in git and its file are both damaged."""


class Damaged(IntegrationError):
    """A file of a base kept in loam whose text git can't read: loam.notes says so, rather than "syncing"."""


def _some(paths: list[str]) -> str:
    return ", ".join(paths[:3]) + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")


def _git_home() -> str:
    """An empty folder of loam's own for git's HOME, so no `.netrc` or other file in a shared one is read."""
    global _home
    if _home is None or not os.path.isdir(_home):
        _home = tempfile.mkdtemp(prefix="loam-git-home-")
    return _home


class Repo:
    """The clone of one vault, and git run on it under the rules above."""

    def __init__(self, ctx: Ctx, folder: Path | None = None):
        """`folder`: where the clone is; the vault's own (ctx.workdir) unless another is given. Commands that only talk to
        the remote (ls-remote) need none."""
        self.ctx, self.dir = ctx, folder or ctx.workdir
        self.url: str = ctx.config.url
        self.local: bool = ctx.config.local
        self.host = "loam" if self.local else host_of(self.url)

    # running git

    def _env(self, network: bool, author: str = "loam", email: str = AUTHOR_EMAIL) -> dict[str, str]:
        """`email`: the author's; the committer's is always AUTHOR_EMAIL, which is how `own` finds loam's commits."""
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": _git_home(), "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_LITERAL_PATHSPECS": "1",
               "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": AUTHOR_EMAIL}
        if self.local and self.dir:  # a damaged one isn't a repository: never the one its data is inside of (a checkout's)
            env["GIT_CEILING_DIRECTORIES"] = str(self.dir.parent)
        if network:
            token = self.ctx.secrets.get("token")
            # the credential helper prints it as a line of git's credential protocol: a line end in it would add another
            if any(c.isspace() or unicodedata.category(c)[0] == "C" for c in token):
                raise ConfigError("the access token isn't one word")
            env["LOAM_VAULT_TOKEN"] = token
        return env

    def git(self, *args: str, cwd: Path | None = None, network: bool = False, check: bool = True, author: str = "loam",
            stdin: bytes | None = None, timeout: float = GIT_TIMEOUT, email: str = AUTHOR_EMAIL,
            config: tuple[str, ...] = (), index: Path | None = None) -> subprocess.CompletedProcess:
        """`index`: an index file of the caller's own instead of the repository's (a batch's, `Vault._batch`)."""
        env = self._env(network, author, email) | ({"GIT_INDEX_FILE": str(index)} if index else {})
        try:
            res = subprocess.run(self._argv(args, config), cwd=cwd or self.dir or tempfile.gettempdir(),
                                 env=env, input=stdin, capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise (Unreachable if network else RetryableError)(f"{self.host}: git {args[0]} timed out after {timeout:.0f} s") from None
        except OSError:
            raise ConfigError("git isn't installed where loam runs") from None
        if res.returncode != 0 and check:
            raise self._error(args[0], res.stderr.decode("utf-8", "replace"), network)
        return res

    def _argv(self, args: tuple[str, ...], config: tuple[str, ...] = ()) -> list[str]:
        return [GIT, *SAFE, *(DURABLE if self.local else helper(self.url)), *(x for c in config for x in ("-c", c)), *args]

    def gc(self, timeout: float = CLONE_TIMEOUT) -> None:
        """git's own tidying of a base kept in loam, `git gc --auto`: on most nights nothing; else its loose objects packed, and
        what no ref, reflog or index reaches pruned once it's two weeks old, at git's defaults whatever the repository's own
        config says (GC). In the foreground (gc.autoDetach=false), so it's done when this returns, under the lock its caller
        holds (loam.notes_backup.tidy), with DURABLE's fsync and no maintenance of its own. A loose object that's in a pack too
        (`prune-packable`: loam's mend of a damaged packed copy, `store`, among them) takes a whole `git gc`: `--auto`'s
        incremental repack would delete it as packed already, and the version with it; a whole one packs it anew first.
        Past `timeout` its whole process group is stopped: git gc's repack and prune are processes of their own, which a stop
        of git alone (subprocess.run's) would leave running after the lock goes. Then what it leaves that would stop the next
        night's goes (GC_LEFT, its temporary packs); a ref's lock it took is the next settle's (`Vault._kept`), as a write's is."""
        if not self.local:
            raise ConfigError("loam tidies only a base kept in loam: a git vault's clone is its host's")
        packed_too = re.search(r"^prune-packable: (\d+)$", self.out("count-objects", "-v"), re.MULTILINE)
        whole = bool(packed_too and int(packed_too.group(1)))
        proc = subprocess.Popen(self._argv(("gc", "--quiet") if whole else ("gc", "--auto", "--quiet"), GC), cwd=self.dir,
                                env=self._env(False), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                start_new_session=True)
        try:
            _, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            meta = self.dir / ".git"
            for left in (*(meta / f for f in GC_LEFT), *(meta / "objects" / "pack").glob("tmp_*")):
                left.unlink(missing_ok=True)
            raise RetryableError(f"{self.place}: git gc timed out after {timeout:.0f} s") from None
        if proc.returncode:
            raise self._error("gc", stderr.decode("utf-8", "replace"), False)

    def archive(self, commit: str) -> Iterator[bytes]:
        """A zip of the files at `commit`, as `git archive` writes it (git's own files are never in it), a piece at a time,
        so a large base is never all in memory. Stopped early (a download cancelled), git is stopped with it."""
        proc = subprocess.Popen(self._argv(("archive", "--format=zip", commit)), cwd=self.dir, env=self._env(False),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            while chunk := proc.stdout.read(64 * 1024):
                yield chunk
            if proc.wait(timeout=GIT_TIMEOUT):
                raise IntegrationError(f"{self.place}: git archive failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def _error(self, command: str, stderr: str, network: bool) -> IntegrationError:
        if network and _AUTH.search(stderr):
            return AuthError(f"{self.host}: access refused; check that the token can read and write this repository")
        if network and (m := _REFUSED.search(stderr)):
            return ConfigError(f"{self.host}: the remote refused the push ({m.group(1)})")
        if network and _NO_BRANCH.search(stderr):
            return ConfigError(f"{self.host}: the branch {self.ctx.config.branch or '(default)'} isn't there")
        for pattern, why, error in _WHY:
            if network and (m := pattern.search(stderr)):
                return error(f"{self.host}: git {command}: {why.format(*m.groups())}")
        if network:
            return RetryableError(f"{self.host}: git {command} failed")
        if self.local:  # git's own last words: "No space left on device" is what someone can act on
            said = stderr.strip().splitlines()[-1][:200] if stderr.strip() else ""
            return IntegrationError(f"{self.place}: git {command} failed" + (f" ({said})" if said else ""))
        return IntegrationError(f"the vault's clone: git {command} failed")

    def out(self, *args: str) -> str:
        return self.git(*args).stdout.decode("utf-8", "surrogateescape").strip()

    def ok(self, *args: str) -> bool:
        return self.git(*args, check=False).returncode == 0

    # the clone

    @property
    def cloned(self) -> bool:
        if self.dir is None:
            raise ConfigError("the vault has no folder for its clone")
        return (self.dir / ".git").is_dir()

    def clone(self) -> None:
        """A fresh clone, made aside and moved in whole: a clone cut short never looks like one. What an earlier clone
        cut short left aside goes first. Never over a base kept in loam (`spare`)."""
        self.spare()
        self.dir.parent.mkdir(parents=True, exist_ok=True)
        for leftover in self.dir.parent.glob(f".{self.dir.name}.*"):
            shutil.rmtree(leftover, ignore_errors=True)
        aside = self.dir.parent / f".{self.dir.name}.{uuid.uuid4().hex}"
        branch = self.ctx.config.branch
        try:
            self.git("clone", "--no-tags", "--single-branch", *(("--branch", branch) if branch else ()), "--", self.url, str(aside),
                     cwd=self.dir.parent, network=True, timeout=CLONE_TIMEOUT)
            shutil.rmtree(self.dir, ignore_errors=True)
            aside.rename(self.dir)
        finally:
            shutil.rmtree(aside, ignore_errors=True)

    def spare(self) -> None:
        """Refuses a vault whose folder holds a base kept in loam: a restored database from before the base was made doesn't
        know it, so the next vault made gets its id, and its folder."""
        if only_copy(self.dir):
            raise ConfigError(f"{self.place} holds notes kept only in loam, from before a restore, so this vault can't use it;"
                              " nothing in it was changed. Delete this vault and add it again: it gets a folder of its own")

    # a base kept in loam: the notes' only copy

    @property
    def place(self) -> str:
        return f"the folder {self.dir.parent.name}/{self.dir.name} in loam's data"

    def init(self) -> None:
        """The repository of a base kept in loam, with a first commit (there's no HEAD without one), made aside and moved in
        whole, as a clone is, but never over anything: a rename onto a folder with something in it fails."""
        aside = self.dir.parent / f".{self.dir.name}.{uuid.uuid4().hex}"
        try:
            self.dir.parent.mkdir(parents=True, exist_ok=True)
            self.git("init", "-q", "-b", "main", "--", str(aside), cwd=self.dir.parent)
            (aside / ".git" / ONLY_COPY).touch()
            self.git("commit", "-q", "--allow-empty", "-m", "Start", cwd=aside)
            aside.rename(self.dir)
        except OSError as exc:
            raise ConfigError(f"loam couldn't make {self.place} ({exc.strerror})") from None
        finally:
            shutil.rmtree(aside, ignore_errors=True)

    def whole(self) -> None:
        """Refuses a base kept in loam that isn't there, or whose branch git can't read, changing nothing. Asked before
        `settle`: its `reset --hard` succeeds, and empties the working tree, when the branch's commit is gone."""
        if not self.dir.exists():
            raise ConfigError(f"{self.place}, where these notes are kept, is missing. loam made no new one: put it back, then Sync now")
        if not (only_copy(self.dir) and self.ok("symbolic-ref", "-q", "HEAD") and self.ok("rev-parse", "-q", "--verify", "HEAD^{commit}")):
            raise ConfigError(f"{self.place}, where these notes are kept, is damaged. loam changed and removed nothing in it")

    def turn(self, commit: str) -> None:
        """A restore's: the base at `commit`, which it has, and the version it was at kept under KEPT first, so neither goes
        whatever stops this. Run again, it ends the same. Both are read whole first: a version kept with an object of it
        missing is none, and a checkout would replace a good file in the folder with nothing to bring it back from. Called with
        nothing else using the repository."""
        self.git("fsck", "--no-dangling", "--no-progress", self.head(), commit, timeout=CLONE_TIMEOUT)
        for lock in (self.dir / ".git" / "refs").rglob("*.lock"):  # a run's that died in here
            lock.unlink(missing_ok=True)
        if (head := self.head()) != commit:
            self.git("update-ref", f"{KEPT}{head}", head)
        self.git("reset", "-q", "--hard", commit)

    def back(self, commit: str) -> bool:
        """After a restore of a database whose backup had no notes in it (the one an offline restore kept, ADR 0056): its
        `commit` isn't in the base's history when a restore took the base back from it, and then the base goes to the
        kept version that has it, the nearest of several. Returns whether it did."""
        if not re.fullmatch(r"[0-9a-f]{40}", commit) or not self.has(commit) or self.ancestor(commit, "HEAD"):
            return False
        kept = self.out("for-each-ref", f"--contains={commit}", "--format=%(objectname)", KEPT).split()
        if not kept:
            return False
        self.turn(min(kept, key=lambda k: int(self.out("rev-list", "--count", f"{commit}..{k}"))))
        return True

    def settle(self) -> None:
        """Whatever a run that died left behind (a rebase, merge or cherry-pick under way, a lock, a detached HEAD,
        changes in the working tree), undone: back on the branch at its last commit. Called under the run lock, so
        nothing else is using the clone."""
        meta = self.dir / ".git"
        for marker, command in (("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("MERGE_HEAD", "merge"),
                                ("CHERRY_PICK_HEAD", "cherry-pick")):
            if (meta / marker).exists() and not self.local:  # loam never starts one in a base kept in loam: its reset undoes anyone's
                self.git(command, "--abort", check=False)
        for leftover in ("rebase-merge", "rebase-apply"):
            shutil.rmtree(meta / leftover, ignore_errors=True)
        for leftover in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "index.lock", "HEAD.lock"):
            (meta / leftover).unlink(missing_ok=True)
        if self.local:  # on its branch (`whole`)
            self._restore()
            return
        if not self.ok("symbolic-ref", "-q", "HEAD"):
            branches = self.out("for-each-ref", "--format=%(refname:strip=2)", "refs/heads").split("\n")
            if len(branches) != 1 or not branches[0]:
                raise IntegrationError("the vault's clone is in a state loam can't tell")
            self.git("checkout", "-q", "-f", branches[0])
        self.git("reset", "-q", "--hard")

    def differing(self) -> dict[str, str | None]:
        """Path → its blob at HEAD (None: it has none) of each file the working tree has otherwise, as `reset --hard` would
        write it, the index refreshed first: a file with new times and the same text (a folder copied back) is the same."""
        self.git("update-index", "-q", "--unmerged", "--refresh")  # unmerged: a merge someone began by hand, which the reset ends
        raw = self.git("diff-index", "-z", "--no-renames", "HEAD").stdout.decode("utf-8", "surrogateescape").split("\0")
        found = {}
        for meta, path in zip(raw[0:-1:2], raw[1::2]):  # ":<mode> <mode> <HEAD's blob> <the other> <status>", its path
            mode, _, sha = meta.split(" ")[:3]
            found[path] = sha if sha.strip("0") and mode != ":160000" else None
        return found

    def indexed(self) -> dict[str, str]:
        """Path → blob of each file the index has (a submodule's commit aside)."""
        found = {}
        for entry in filter(None, self.git("ls-files", "-s", "-z").stdout.decode("utf-8", "surrogateescape").split("\0")):
            meta, _, path = entry.partition("\t")
            mode, sha, _ = meta.split(" ")
            if mode != "160000":
                found[path] = sha
        return found

    def _restore(self) -> None:
        """`settle`'s reset for a base kept in loam, which never takes a file it can't write again. Each file it would
        write, and every note, is read from git whole first: one git can't read is made again from its file when that has
        its text (a warning names it); else a ConfigError names it, and nothing changed."""
        damaged = self.damaged({p: s for p, s in self.differing().items() if s})
        for sha in set(damaged.values()):
            self._remade(damaged, sha)
        left = self.unreadable(list(set(damaged.values()))) if damaged else set()
        if lost := sorted(p for p, s in damaged.items() if s in left):
            raise Keepable(f"git's copy of {_some(lost)}, in {self.place}, is damaged, and its file hasn't that text: loam changed"
                           f" nothing. {KEEP} in Settings → Sources, or restore a backup")
        if damaged:
            mended = _some(sorted(damaged))
            log.warning("A base kept in loam: git's copy of %s was damaged; made again from its file", mended)  # a write's warning isn't kept
            self.ctx.warn(f"git's copy of {mended} was damaged; loam made it again from its file. Check the disk loam's data is on")
        self.git("reset", "-q", "--hard")

    def _remade(self, damaged: dict[str, str], sha: str) -> bool:
        """Git's copy of a blob made again from a file that has its text (whose hash is the blob's), written aside, synced
        and moved over whatever damaged one is there: git reads a loose copy when its pack's is corrupt."""
        for path in (p for p, s in damaged.items() if s == sha):
            try:
                data = (self.dir / path).read_bytes()
            except OSError:
                continue
            if blob_sha(data) != sha:
                continue
            try:
                self.store(data)
                return True
            except OSError:
                pass
        return False

    def store(self, data: bytes) -> str:
        """`data` as one of git's loose objects, written aside, synced and moved in over any copy there (git reads a loose
        copy before a damaged pack's): its sha. Nothing reaches it until a commit does."""
        raw = b"blob %d\0" % len(data) + data
        sha = hashlib.sha1(raw).hexdigest()
        loose = self.dir / ".git" / "objects" / sha[:2] / sha[2:]
        aside = loose.parent / f"tmp_obj_{uuid.uuid4().hex}"
        try:
            loose.parent.mkdir(exist_ok=True)
            with open(aside, "wb") as f:
                f.write(zlib.compress(raw, 1))  # git's own level for a loose object (core.looseCompression)
                f.flush()
                os.fsync(f.fileno())
            os.replace(aside, loose)
        finally:
            aside.unlink(missing_ok=True)
        return sha

    def origin(self) -> str:
        """The address the clone was made from, as written (not rewritten by any insteadOf)."""
        return self.git("config", "--get", "remote.origin.url", check=False).stdout.decode("utf-8", "replace").strip()

    def branch(self) -> str:
        return self.out("symbolic-ref", "--short", "HEAD")

    def head(self) -> str:
        return self.out("rev-parse", "HEAD")

    def has(self, commit: str) -> bool:
        return self.ok("cat-file", "-e", f"{commit}^{{commit}}")

    def ancestor(self, a: str, b: str) -> bool:
        return self.ok("merge-base", "--is-ancestor", a, b)

    def tracking(self, branch: str) -> str | None:
        """Where the remote's branch was when loam last fetched or pushed it."""
        res = self.git("rev-parse", "-q", "--verify", f"refs/remotes/origin/{branch}^{{commit}}", check=False)
        return res.stdout.decode().strip() or None if res.returncode == 0 else None

    def commits(self, since: str) -> list[str]:
        """The commits on HEAD that `since` doesn't have, oldest first."""
        return self.out("rev-list", "--reverse", f"{since}..HEAD").split()

    def own(self, since: str) -> list[str]:
        """Of those, the ones loam made itself (its committer address), merges aside: never one of the remote's."""
        return self.out("rev-list", "--reverse", "--no-merges", f"--committer=<{AUTHOR_EMAIL}>", f"--committer=<{OLD_EMAIL}>",
                        f"{since}..HEAD").split()

    def unpushed(self, branch: str) -> int:
        old = self.tracking(branch)
        return len(self.own(old)) if old else 0

    def fetch(self, branch: str) -> str:
        """The remote's branch now, fetched into a ref of loam's own: `refs/remotes/origin/<branch>` moves only once the
        clone has caught up (_integrate), so a run that dies in between can't take the remote's commits for loam's."""
        self.git("fetch", "--no-tags", "origin", f"+refs/heads/{branch}:refs/loam/fetched", network=True)
        return self.out("rev-parse", "refs/loam/fetched")

    def push(self, branch: str) -> None:
        res = self.git("push", "--porcelain", "origin", f"HEAD:refs/heads/{branch}", network=True, check=False)
        if res.returncode != 0:
            text = res.stderr.decode("utf-8", "replace") + res.stdout.decode("utf-8", "replace")
            if _REJECTED.search(text):
                raise Rejected()
            raise self._error("push", text, True)

    def conflicted(self) -> list[str]:
        out = self.git("diff", "--name-only", "-z", "--diff-filter=U").stdout.decode("utf-8", "surrogateescape")
        return sorted(filter(None, out.split("\0")))

    def pick(self, commit: str) -> list[str]:
        """Cherry-pick one of loam's commits (never a merge: `own` leaves them out); a conflict is committed with its
        markers. Returns the paths in conflict."""
        if self.ok("cherry-pick", commit):
            return []
        clashed = self.conflicted()
        if not clashed:  # nothing left of it once the rewritten history had its changes
            self.git("cherry-pick", "--skip", check=False)
            return []
        self.git("add", "-A")
        self.git("commit", "-q", "--no-edit", "--allow-empty")
        return clashed

    # what's in it

    def tree(self, paths: list[str] | None = None, at: str = "HEAD", every: bool = False) -> dict[str, str]:
        """Path → blob sha of the regular files at a commit (not symlinks or submodules), all or these; `every`: those
        too, each with its object's sha."""
        out = self.git("ls-tree", "-r", "-z", at, *(("--", *paths) if paths else ())).stdout.decode("utf-8", "surrogateescape")
        found = {}
        for entry in filter(None, out.split("\0")):
            meta, _, path = entry.partition("\t")
            mode, kind, sha = meta.split(" ")
            if every or (kind == "blob" and mode in ("100644", "100755")):
                found[path] = sha
        return found

    def occupied(self, path: str) -> str | None:
        """What's in the folder where a new file at `path` would go, whatever git knows of it: something at `path` (a file,
        a folder, a link), or a file or a link where one of its folders would be; None for nothing. `reset --hard` would
        replace it."""
        at = self.dir
        parts = path.split("/")
        for i, part in enumerate(parts):
            at = at / part
            if os.path.lexists(at) and (i == len(parts) - 1 or at.is_symlink() or not at.is_dir()):
                return "/".join(parts[:i + 1])
        return None

    def sizes(self, shas: list[str]) -> dict[str, int]:
        if not shas:
            return {}
        out = self.git("cat-file", "--batch-check", stdin="".join(f"{s}\n" for s in dict.fromkeys(shas)).encode()).stdout.decode()
        return {sha: int(size) for sha, _, size in (line.split(" ") for line in out.splitlines() if line.count(" ") == 2)}

    def blobs(self, shas: list[str], sizes: dict[str, int]) -> Iterator[dict[str, bytes]]:
        """The bytes of these blobs, BATCH bytes at a time, so a big vault is never all in memory at once."""
        for batch in self._batches(shas, sizes):
            yield self._read(batch)

    def _batches(self, shas: list[str], sizes: dict[str, int]) -> Iterator[list[str]]:
        batch: list[str] = []
        total = 0
        for sha in dict.fromkeys(shas):
            if batch and total + sizes[sha] > BATCH:
                yield batch
                batch, total = [], 0
            batch.append(sha)
            total += sizes[sha]
        if batch:
            yield batch

    def unreadable(self, shas: list[str]) -> set[str]:
        """Of these blobs, those git can't read: gone, empty or corrupt. Each is read whole, as only that finds a corrupt one."""
        sizes = self.sizes(shas)
        bad = set(shas) - sizes.keys()
        for batch in self._batches(list(sizes), sizes):
            if self.git("cat-file", "--batch", stdin="".join(f"{s}\n" for s in batch).encode(), check=False).returncode:
                bad |= {s for s in batch if not self.ok("cat-file", "-p", s)}
        return bad

    def damaged(self, also: dict[str, str] | None = None) -> dict[str, str]:
        """Path → blob of the files at HEAD, and `also`, whose text git can't read: every note and `also` read whole, any
        other file only looked up (staff-engineer: reading every image at each sync costs too much; a corrupt one is found
        when it's opened, or its file changes)."""
        tree, also = self.tree(), also or {}
        bad = self.unreadable([s for p, s in tree.items() if p.endswith(".md")] + list(also.values()))
        bad |= set(tree.values()) - self.sizes(list(tree.values())).keys()
        return {p: s for p, s in (tree | also).items() if s in bad}

    def _read(self, shas: list[str]) -> dict[str, bytes]:
        out = self.git("cat-file", "--batch", stdin="".join(f"{s}\n" for s in shas).encode()).stdout
        found, i = {}, 0
        while i < len(out):
            nl = out.index(b"\n", i)
            sha, _, size = out[i:nl].decode().split(" ")
            start = nl + 1
            found[sha] = out[start:start + int(size)]
            i = start + int(size) + 1
        return found

    def blob(self, sha: str) -> bytes:
        res = self.git("cat-file", "blob", sha, check=not self.local)
        if res.returncode:
            raise Damaged("git's copy of this note is damaged, so loam can't read it; Settings → Sources says more")
        return res.stdout

    def changes(self, since: str, head: str) -> list[tuple[str, str]]:
        """(status letter, path) of what changed between two commits, renames as a delete and an add."""
        out = self.git("diff", "--no-renames", "-z", "--name-status", since, head).stdout.decode("utf-8", "surrogateescape")
        parts = out.split("\0")
        return [(parts[i][0], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]

    def changed(self, commits: list[tuple[str, str | None]], spec: list[str] = ()) -> dict[str, list[str]]:
        """Each commit's changed paths against its first parent (a root commit: its files), from `git diff-tree --stdin
        --name-status -z`: each commit's id, then a status and a path for each change, all NUL-separated. A path is only
        ever read where a path stands, after its status, so no name a pusher picks (a sha's, a separator) is taken for
        anything else."""
        if not commits:
            return {}
        stdin = "".join(f"{c} {p}\n" if p else f"{c}\n" for c, p in commits).encode()
        out = self.git("diff-tree", "--stdin", "--root", "-r", "-z", "--name-status", "--no-renames", "--", *spec, stdin=stdin).stdout
        tokens = out.decode("utf-8", "surrogateescape").split("\0")
        found: dict[str, list[str]] = {c: [] for c, _ in commits}
        current, i = None, 0
        while i < len(tokens):
            if tokens[i] in found:  # where a status would stand: a commit's id (a status is one letter)
                current, i = tokens[i], i + 1
            elif tokens[i] and current and i + 1 < len(tokens):
                found[current].append(tokens[i + 1])
                i += 2
            else:
                i += 1
        return found

    def committed(self, paths: set[str], since: str | None, at: str = "HEAD", oldest: bool = False) -> dict[str, datetime]:
        """When each of these paths last changed on the branch, from its history (all of it, or since a commit), up to
        `at`; `oldest`, when it first did (loam's moves not followed). A merge counts as changing what it brought in (first
        parent only). Loam's own commits that move notes (`moves`: Organise my notes, Put them back) count for none: a
        note they moved, or whose links or properties they changed, has the date it had before them, a moved one its old
        path's, from the whole history before them."""
        wanted, found = set(paths), {}
        spec = sorted(wanted) if len(wanted) <= PATHSPECS_MAX else []
        # Six fields a commit, NUL-separated (-z): none can hold a NUL, so a subject or a name can't shift them.
        fields = self.git("log", "-z", "--first-parent", *(("--reverse",) if oldest else ()), "--format=%H%x00%ct%x00%P%x00%an%x00%ce%x00%s",
                          *((f"{since}..{at}",) if since else (at,)), "--", *spec).stdout.decode("utf-8", "surrogateescape").split("\0")
        listed = [fields[i:i + 6] for i in range(0, len(fields) - 5, 6)]
        for i in range(0, len(listed), 500):  # newest first, a batch at a time, until every path is found
            batch = listed[i:i + 500]
            changes = self.changed([(c[0], c[2].split(" ")[0] or None) for c in batch], spec)
            for c in batch:
                when = datetime.fromtimestamp(int(c[1]), UTC)
                left = [p for p in changes[c[0]] if p in wanted and p not in found]
                if left and not oldest and (moved := self._moving(c)) is not None:  # its own date isn't theirs: from before it
                    earlier = self.committed({moved.get(p, p) for p in left}, None, f"{c[0]}^")
                    found |= {p: earlier[moved.get(p, p)] for p in left if moved.get(p, p) in earlier}
                    wanted -= set(left) - set(found)  # none before it: no date
                    continue
                for path in left:
                    found[path] = when
            if len(found) == len(wanted):
                break
        return found

    def _moving(self, c: list[str]) -> dict[str, str] | None:
        """`moves` of a commit `committed` lists (its sha, time, parents, author, committer's email and subject), read
        only for one that may be such a commit."""
        return self.moves(c[0]) if self.local and c[3] == "loam (me)" and c[4] == AUTHOR_EMAIL and c[5].startswith(MOVES) else None

    def moves(self, commit: str) -> dict[str, str] | None:
        """new path → old path of each note a commit of loam's moved (Organise my notes, Put them back: `MOVES` starts
        its subject, and its message's last line is {"organise" or "back": the ask's id, "moved": [[old, new], ...]}),
        {} for one that moved none; None for any other commit: one not yours by loam, with more or fewer than one parent,
        or in a git vault (their commits are anyone's)."""
        if not self.local:
            return None
        head, _, body = self.out("log", "-1", "--format=%an%x00%ce%x00%P%x00%s%x00%b", commit).partition("\0")
        email, parents, subject, body = body.split("\0", 3)
        if head != "loam (me)" or email != AUTHOR_EMAIL or len(parents.split()) != 1 or not subject.startswith(MOVES):
            return None
        try:
            pairs = json.loads(body.strip().rsplit("\n", 1)[-1])["moved"]
            return {str(new): str(old) for old, new in pairs}
        except (ValueError, KeyError, TypeError):
            return None

    # for loam.notes: reads at a commit, from git's objects only

    def author(self, path: str, at: str) -> tuple[str, str, datetime] | None:
        """Who made the last commit that changed the note, up to `at`: (name, email, when)."""
        out = self.git("log", "-1", "--first-parent", "-m", "--format=%an%x00%ae%x00%ct", at, "--", path).stdout.decode("utf-8", "replace").strip()
        if not out:
            return None
        name, email, when = out.split("\0")
        return name, email, datetime.fromtimestamp(int(when), UTC)

    def history(self, since: str | None, at: str, limit: int) -> tuple[list[dict], bool]:
        """The branch's commits (first parent) and whether there are more: after `since`, the oldest `limit` first, so the
        last is where the next page starts; without it, the newest `limit`, newest first. Each with its sha, when,
        author, subject and the paths it changed (a merge's against its first parent)."""
        listed = self.out("rev-list", "--first-parent", *(("--reverse", f"{since}..{at}") if since else (f"--max-count={limit + 1}", at))).split()
        shas, more = listed[:limit], len(listed) > limit
        return self._described(shas), more

    def between(self, at: str, until: int, after: int | None, limit: int) -> tuple[list[dict], bool]:
        """The commits made at `until` or before and after `after` (Unix seconds, as git keeps a commit's time), in git's
        walk order (newest first, but a commit can come before a later-dated parent), at most `limit`, as `history`
        describes them, and whether there are more. Every parent's, merges left out
        (Knowledge's changelog): Obsidian Git commits on the laptop, then pulls with a merge, so what loam pushed
        meanwhile, an agent's commits among it, is on the merge's second parent, and on the first parent it would be the
        merge's, by whoever merged. `--since-as-filter`, not `--max-age`: that one stops the walk at the first commit
        older than `after`, and a merge brings in commits dated out of order."""
        # staff-engineer: the filter doesn't stop the walk, so each call reads the vault's whole history once per vault per
        # request: fine at a personal vault's thousands of commits. The upgrade: bound it with --max-age=<after - 30 days>
        # beside the filter (a commit dated that far out of order is lost), and write a commit-graph after each sync.
        window = (f"--min-age={until}", *((f"--since-as-filter=@{after + 1}",) if after is not None else ()))
        listed = self.out("rev-list", "--no-merges", f"--max-count={limit + 1}", *window, at).split()
        return self._described(listed[:limit]), len(listed) > limit

    def _described(self, shas: list[str]) -> list[dict]:
        if not shas:
            return []
        # Six fields a commit, NUL-separated (-z): none can hold a NUL, so a subject or a name can't shift them.
        fields = self.git("log", "--no-walk=unsorted", "-z", "--format=%H%x00%P%x00%an%x00%ae%x00%ct%x00%s", *shas,
                          "--").stdout.decode("utf-8", "surrogateescape").split("\0")
        meta = [fields[i:i + 6] for i in range(0, len(fields) - 5, 6)]
        paths = self.changed([(m[0], m[1].split(" ")[0] or None) for m in meta])
        return [{"sha": sha, "at": datetime.fromtimestamp(int(when), UTC), "author": name, "email": email, "message": subject,
                 "paths": paths[sha]} for sha, _, name, email, when, subject in meta]

    def diff(self, commit: str, path: str, limit: int) -> tuple[str, bool]:
        """What a commit changed in one file, against its first parent (a root commit: against nothing), as a unified
        diff, at most `limit` characters; and whether it was cut. A note loam moved (`moves`) against its old path, so
        what it changed in it shows, not the whole note as new."""
        parent = self.git("rev-parse", "-q", "--verify", f"{commit}^1^{{commit}}", check=False).stdout.decode().strip() or EMPTY_TREE
        old = (self.moves(commit) or {}).get(path) if parent != EMPTY_TREE else None
        was, now = (self.tree([old], at=parent).get(old), self.tree([path], at=commit).get(path)) if old else (None, None)
        if was and now:
            out = self.git("diff", "--no-color", "--no-ext-diff", "-U3", was, now).stdout.decode("utf-8", "replace")
            return out[:limit], len(out) > limit
        out = self.git("diff", "--no-color", "--no-ext-diff", "--no-renames", "-U3", parent, commit, "--", path).stdout.decode("utf-8", "replace")
        return out[:limit], len(out) > limit

    def grep(self, words: list[str], at: str) -> set[str]:
        """The files at `at` whose text has every one of these words, any case (fixed strings, never patterns)."""
        args = [a for w in words for a in ("-e", w)]
        res = self.git("grep", "-z", "-I", "-i", "-F", "-l", "--all-match", *args, at, check=False)
        if res.returncode not in (0, 1):
            raise IntegrationError(f"{self.place if self.local else "the vault's clone"}: git grep failed")
        return {p.removeprefix(f"{at}:") for p in res.stdout.decode("utf-8", "surrogateescape").split("\0") if p}


# --- the kind ---------------------------------------------------------------------------------------------------------


class Vault:
    name = "vault"
    capabilities = frozenset({"read", "write"})
    item_type = "note"
    sync_mode = "delta"
    Config = VaultConfig
    secret_fields = ("token",)
    # What loam does with its notes, changed without a code; where it pushes them with the token (url, branch: gh-pages
    # would publish the vault) needs one (ADR 0061), and so does its level, either way (store.level_changed, ADR 0066)
    everyday_config = ("hidden_paths", "append_only_paths", "level", "owner_emails", "obsidian_vault", "lint_paths", "index_paths",
                       "generated_index_paths", "index_section", "index_row", "summary_paths")
    workdir = "vaults"  # its clone is under /data/vaults/<integration id> (core.workdir)
    interval_s = 300  # synced every 5 minutes, so a note changed in your editor reaches loam soon
    run_timeout = RUN_TIMEOUT  # a first clone takes longer than the scheduler's usual 120 s

    @classmethod
    def secrets_for(cls, config: dict) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(required, optional): no token for a base kept in loam."""
        return ((), ()) if config.get("local") else (cls.secret_fields, ())

    @staticmethod
    def check_new(conn: sqlite3.Connection, config: dict) -> None:
        """Inside the write that makes one (store): one base kept in loam at most."""
        if config["local"] and (row := conn.execute("SELECT name FROM integration WHERE kind = 'vault'"
                                                    " AND json_extract(config_json, '$.local')").fetchone()):
            raise Invalid(f"loam keeps one notes base of its own, and you have it already: {row['name']}")

    @staticmethod
    def reconfigured(conn: sqlite3.Connection, integration_id: int, before: dict, after: dict) -> None:
        """Inside the write that changes its config: a vault stays what it was made as. A base kept in loam switched to git
        would have its notes' only copy cloned over."""
        if bool(before.get("local")) != bool(after.get("local")):
            raise Invalid("config.local: notes kept in loam and a git repository's can't be switched into each other; add another source")

    @staticmethod
    def is_note(path: str, hidden: tuple[str, ...]) -> bool:
        return path.endswith(".md") and not concealed(path, hidden)

    def _remote_branch(self, ctx: Ctx) -> str:
        """The branch to sync: the configured one, which must exist, or the remote's default."""
        repo = Repo(ctx, Path(tempfile.gettempdir()))
        if ctx.config.branch:
            out = repo.git("ls-remote", "--heads", "--", repo.url, f"refs/heads/{ctx.config.branch}", network=True).stdout
            if not out.strip():
                raise ConfigError(f"{repo.host}: the branch {ctx.config.branch} isn't there")
            return ctx.config.branch
        out = repo.git("ls-remote", "--symref", "--", repo.url, "HEAD", network=True).stdout.decode("utf-8", "replace")
        m = re.search(r"^ref: refs/heads/(\S+)\tHEAD$", out, re.MULTILINE)
        if not m:
            raise ConfigError(f"{repo.host}: the repository is empty or has no default branch")
        return m.group(1)

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        """One source, the notes on the branch, once the token reaches the repository (a base kept in loam: at once)."""
        if ctx.config.local:
            return [SourceInfo(SOURCE_ID, "kept in loam", writable_hint=True)]
        branch = self._remote_branch(ctx)
        name = PurePosixPath(urlsplit(ctx.config.url).path).as_posix().strip("/").removesuffix(".git")
        return [SourceInfo(SOURCE_ID, f"{name} ({branch})", writable_hint=True)]

    def may_push(self, ctx: Ctx) -> None:
        """Whether the token may write, sending nothing (Settings → Setup's check, ADR 0062): a dry-run push that deletes a
        branch nobody has, from an empty repository of its own, goes through the remote's receive-pack, which takes only
        a token that may write, and stops there ("remote ref does not exist", or [deleted] as a dry run). ReadOnly when
        the remote refuses it the write (403, "Permission … denied"); else as git's errors are. staff-engineer: verified
        against tests/fake_vault.py (a bare repository behind git's file transport) only; confirm on GitHub, GitLab and
        Gitea over https."""
        folder = Path(tempfile.mkdtemp(prefix="loam-vault-push-"))
        try:
            repo = Repo(ctx, folder)
            repo.git("init", "-q")
            res = repo.git("push", "--dry-run", "--porcelain", "--", repo.url, f":refs/heads/loam-check-{uuid.uuid4().hex}",
                           network=True, check=False)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        said = (res.stdout + res.stderr).decode("utf-8", "replace")
        if res.returncode == 0 or "remote ref does not exist" in said:
            return
        if _READ_ONLY.search(said):
            raise ReadOnly(f"{repo.host}: the token may read this repository, but not write to it")
        raise repo._error("push", said, True)

    def check(self, ctx: Ctx) -> list[tuple[bool, str]]:
        """Test: a shallow fetch into a temporary folder, structure only ("reachable, branch main, 412 notes"), and a push
        that only asks whether it would be accepted, so a token that can't write is found now. For a base kept in loam,
        whether its repository is there and reads."""
        try:
            if ctx.config.local:
                repo = Repo(ctx)
                repo.whole()
                notes = sum(1 for p in repo.tree() if self.is_note(p, ctx.config.hidden()))
                damaged = sorted(repo.damaged())
                return [(True, f"kept in loam, {notes} note{'s' if notes != 1 else ''}")] + [
                    (False, f"git's copy of {_some(damaged)} is damaged: the next sync makes it again from its file, if that has its text")] * bool(damaged)
            branch = self._remote_branch(ctx)
            with tempfile.TemporaryDirectory(prefix="loam-vault-check-") as tmp:
                repo = Repo(ctx, Path(tmp))
                repo.git("init", "-q", "-b", branch)
                repo.git("fetch", "--depth", "1", "--no-tags", "--", repo.url, f"refs/heads/{branch}", network=True)
                files = repo.git("ls-tree", "-r", "-z", "--name-only", "FETCH_HEAD").stdout.decode("utf-8", "surrogateescape")
                notes = sum(1 for p in filter(None, files.split("\0")) if self.is_note(p, ctx.config.hidden()))
                found = [(True, f"reachable, branch {branch}, {notes} note{'s' if notes != 1 else ''}")]
                try:
                    repo.git("push", "--dry-run", "--porcelain", "--", repo.url, f"FETCH_HEAD:refs/heads/{branch}", network=True)
                    found.append((True, "the token may push"))
                except AuthError:
                    found.append((False, "the token can read but not push: give it Contents: Read and write"))
        except IntegrationError as exc:
            return [(False, str(exc))]
        return found

    @staticmethod
    def status(cursor: str | None) -> dict:
        """What the vault's page shows of the clone: the branch, the commit and the notes with conflict markers."""
        cur = Cursor.load(cursor)
        return {"branch": cur.branch, "head": cur.head, "conflicts": cur.conflicts} if cur else {}

    # --- the clone --------------------------------------------------------------------------------------------------

    def _ready(self, ctx: Ctx, repo: Repo, cur: Cursor | None = None) -> bool:
        """The clone, settled and of this address and branch; cloned again otherwise. Returns whether it was cloned now.
        A base kept in loam is only ever settled (`_kept`), its branch checked against `cur`, the source's cursor."""
        if ctx.config.local:
            self._kept(repo, cur)
            return False
        repo.spare()
        why = None
        if not repo.cloned:
            why = ""
        elif repo.origin() != ctx.config.url:
            why = "the vault's address changed"
        else:
            try:
                repo.settle()  # first: a dead run may have left HEAD detached, with no branch to compare
            except IntegrationError:
                why = "loam's clone was in a state it couldn't settle"
            else:
                if not ctx.config.branch or repo.branch() == ctx.config.branch:
                    return False
                why = "the vault's branch changed"
        if why:
            try:
                lost = repo.unpushed(repo.branch()) if why != "the vault's address changed" else 0
            except IntegrationError:
                lost = 0
            ctx.warn(f"{why}: cloned it again" + (f"; {lost} change(s) loam hadn't pushed yet are lost" if lost else ""))
        repo.clone()
        return True

    @staticmethod
    def _kept(repo: Repo, cur: Cursor | None = None) -> None:
        """A base kept in loam, settled, or a ConfigError (it needs attention) with its files left as they are: there's
        nowhere to clone it from. A timeout is a moment's, so it's tried again. Its branch behind the commit the index is
        of (`cur`, the source's cursor) went back: moved on to that commit again when it's that commit's past and all
        between reads (nothing is dropped, nothing guessed), with a warning; else, when settling would take the notes saved
        since (that commit is still there, or files the branch hasn't), it's Keepable. First, if a restore took it back from
        that commit and a version it kept has it, it goes there (`back`). An older copy put back whole (that commit unknown,
        nothing else in the folder) is listed as it is (`pull`)."""
        try:
            repo.whole()
            for lock in ("index.lock", "HEAD.lock", f"refs/heads/{repo.branch()}.lock", BATCH_INDEX, f"{BATCH_INDEX}.lock",
                         "packed-refs.lock"):  # a dead write's, or a stopped git gc's (`Repo.gc`); a clone is made again instead
                (repo.dir / ".git" / lock).unlink(missing_ok=True)
            if cur is not None:  # first: a restore took it back from that commit, which a version it kept has (loam.notes_backup.finish too)
                repo.back(cur.head)
            if cur is not None and not repo.ancestor(cur.head, "HEAD"):
                was = repo.head()
                between = repo.git("rev-list", "--objects", "--no-object-names", cur.head, "--not", was, check=False)
                if repo.ancestor(was, cur.head) and between.returncode == 0 and not repo.unreadable(between.stdout.decode().split()):
                    repo.git("update-ref", f"refs/heads/{repo.branch()}", cur.head, was)
                    said = f"the branch of {repo.place} had gone back to {was[:7]}; loam moved it on to {cur.head[:7]}, where it was, losing nothing"
                    log.warning("A base kept in loam: %s", said)
                    repo.ctx.warn(said)
                elif repo.has(cur.head) or repo.differing():
                    raise Keepable(f"{repo.place}, where these notes are kept, is at an older version than loam saved last ({cur.head[:7]}),"
                                   f" so settling it would take the notes saved since. loam changed nothing. {KEEP} in Settings → Sources,"
                                   " or restore a backup")
            repo.settle()
        except (ConfigError, RetryableError):
            raise
        except (IntegrationError, OSError):
            raise ConfigError(f"loam can't settle {repo.place}, where these notes are kept. It removed none of them") from None

    def keep(self, ctx: Ctx, cursor: str | None) -> str:
        """You keep a base that `_kept` refuses (Keepable) as its folder is now: every file in it committed as it is, a
        note whose copy in git is damaged with its file's text, on top of the branch as it is. Nothing in the folder is
        deleted, the branch's commits stay its history, and those it went back from stay under refs/loam/kept/. Returns
        the source's cursor: at that commit, a listing of every note due (rules 0), so the index follows the folder.
        Refused for a base that needs nothing kept."""
        repo, cur = Repo(ctx), Cursor.load(cursor)
        try:
            self._kept(repo, cur)
        except Keepable:
            pass
        else:
            raise Refused("these notes need nothing kept: they sync as they are")
        if cur is not None and repo.has(cur.head):
            repo.git("update-ref", f"refs/loam/kept/{cur.head}", cur.head)
        for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD"):  # a commit, not a merge's
            (repo.dir / ".git" / marker).unlink(missing_ok=True)
        # A file the index has as it is goes into the commit by the index's copy, unread: each must read, made again from
        # its file when that has its text, else taken out of the index, so git takes the file's text instead.
        damaged = repo.damaged(repo.indexed())
        for sha in set(damaged.values()):
            repo._remade(damaged, sha)
        left = repo.unreadable(list(set(damaged.values()))) if damaged else set()
        if lost := [p for p, s in damaged.items() if s in left]:
            repo.git("rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", *lost)  # -f: the index only, whatever it has
        repo.git("add", "-A")
        if not repo.ok("diff", "--cached", "--quiet"):
            repo.git("commit", "-q", "-m", KEEP, author="loam (me)")
        return Cursor(repo.head(), repo.branch(), list(ctx.config.hidden()), [], 0).dump()

    def _integrate(self, ctx: Ctx, repo: Repo, branch: str) -> list[str]:
        """Bring the clone up to the remote, and the remote up to what loam committed and couldn't push. loam's own
        are the commits it made itself (its committer, no merges) since where the remote was before this fetch, and
        only those ever go to the remote: HEAD as it is when that's the remote plus them, else the remote's branch with
        them cherry-picked on top (a clash committed with its markers). Returns the paths that came into conflict, for
        you to resolve, never resolved here. A remote whose history was rewritten (a force-push) is taken as it is."""
        old = repo.tracking(branch)
        remote = repo.fetch(branch)
        mine = repo.own(old) if old else []
        rewritten = bool(old) and not repo.ancestor(old, remote)
        conflicted: list[str] = []
        if rewritten or not repo.ancestor(remote, repo.head()) or repo.commits(remote) != mine:
            repo.git("reset", "-q", "--hard", remote)
            for commit in mine:
                conflicted += repo.pick(commit)
        if rewritten:
            ctx.warn("the remote's history was rewritten; loam took it as it is"
                     + (f" and put back {len(mine)} change(s) of its own it hadn't pushed" if mine else ""))
        repo.git("update-ref", f"refs/remotes/origin/{branch}", remote)  # caught up; a push moves it on to HEAD
        if repo.head() != remote:
            try:
                repo.push(branch)
            except Rejected:  # the remote moved again meanwhile: the next sync
                ctx.warn("the remote changed while loam pushed; the next sync pushes again")
        return conflicted

    # --- reading ------------------------------------------------------------------------------------------------------

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        cur = Cursor.load(source.cursor)
        repo = Repo(ctx)
        hidden = ctx.config.hidden()
        if ctx.config.local and source.cursor is None and not repo.dir.exists():  # never synced: a new base, with nothing to lose
            repo.init()
        fresh = self._ready(ctx, repo, cur)
        if ctx.config.local and cur is not None and not repo.has(cur.head):
            ctx.warn("these notes are an older copy than loam had: it lists them as they are")
        branch = repo.branch()
        conflicted = [] if fresh or ctx.config.local else self._integrate(ctx, repo, branch)
        head = repo.head()
        full = cur is None or cur.branch != branch or cur.hidden != list(hidden) or cur.rules != RULES or not repo.has(cur.head)
        deleted: list[str] = []
        if full:
            tree = repo.tree()
            blobs = {p: s for p, s in tree.items() if self.is_note(p, hidden)}
            # Notes now under a hidden path go at once, not behind keep_only's guard: hiding half the vault is a decision.
            deleted = [p for p in tree if p.endswith(".md") and concealed(p, hidden)]
        elif cur.head == head:
            blobs = {}
        else:
            changed = []
            for status, path in repo.changes(cur.head, head):
                if not self.is_note(path, hidden):
                    continue
                (deleted if status == "D" else changed).append(path)
            # Many changed paths (a folder renamed): one listing of the tree, not a command line of paths.
            tree = repo.tree(changed) if 0 < len(changed) <= PATHSPECS_MAX else repo.tree() if changed else {}
            blobs = {p: tree[p] for p in changed if p in tree}
            deleted += [p for p in changed if p not in blobs]  # now a symlink or a submodule: no longer a note
        sizes = repo.sizes(list(blobs.values()))
        when = repo.committed(set(blobs), None if full else cur.head) if blobs else {}
        by_sha: dict[str, list[str]] = {}
        for path, sha in blobs.items():
            by_sha.setdefault(sha, []).append(path)
        # A note over NOTE_MAX is read alone, only to tell whether it's #private (marked_large); over MARK_MAX, not at all.
        items = [note(p, sha, repo.blob(sha) if sizes[sha] <= MARK_MAX else None, when.get(p), sizes[sha])
                 for sha, paths in by_sha.items() if sizes[sha] > NOTE_MAX for p in paths]
        for content in repo.blobs([s for s in by_sha if sizes[s] <= NOTE_MAX], sizes):
            items += [note(p, sha, raw, when.get(p), sizes[sha]) for sha, raw in content.items() for p in by_sha[sha]]
        items.sort(key=lambda i: i.remote_key)
        marked = {i.remote_key for i in items if i.data["conflict"]}
        before = set(cur.conflicts) if cur else set()
        conflicts = sorted(marked if full else (before - set(blobs) - set(deleted)) | marked)
        new = tuple(p for p in conflicts if p not in before)
        others = [p for p in conflicted if not self.is_note(p, hidden)]
        if others:
            ctx.warn(f"a merge left conflict markers in {', '.join(others[:3])}: not notes, so resolve them in Obsidian or git")
        if conflicts:
            ctx.warn(f"conflict markers in {_some(conflicts)}: resolve them in Obsidian or loam")
        listed = tuple(sorted(blobs))
        return PullResult(items=items, deleted_keys=sorted(set(deleted)), cursor=Cursor(head, branch, list(hidden), conflicts, RULES).dump(),
                          history=cur is None, keep_only=(("", listed),) if full and cur is not None else (), conflicts=new)

    # --- writing --------------------------------------------------------------------------------------------------------

    def write(self, ctx: Ctx, source: SourceState, op: WriteOp) -> Written:
        """Create, replace or delete one note, or rename it (an update with `rename`: one commit that also rewrites the
        links to it in every note). `op.fields`: `path` (a create's), `body` (the note's text), `rename` (the new path),
        `owner` (you: your hidden paths may be written, never git's or Obsidian's), and who it's for the commit, `author`
        ("me", an agent's name, "Granola"), `author_email` (loam@localhost unless given) and `run_id`. `check`: called, for a
        replace or an append, with the note's blob, its bytes and the bytes it would have, before anything is committed;
        what it raises refuses the write (loam.notes: what an agent may change in your note). `data` (bytes) instead of `body` creates a file a note embeds, yours alone
        (an image pasted into a note): it's never an item. The ETag is the blob sha. What's answered is what GitHub
        has: a write that can't be pushed is dropped. A base kept in loam has no push: the commit is the write."""
        repo = Repo(ctx)
        if ctx.config.local and source.cursor is None:  # only a pull makes the repository, and the cursor is how it knows it did
            raise RetryableError("these notes are still being set up; try again in a moment")
        if op.action == "batch" and not (ctx.config.local and op.fields.get("owner")):
            raise Refused("only your owner changes many notes at once, and only in the notes kept in loam")
        self._ready(ctx, repo, Cursor.load(source.cursor))
        if op.action == "batch":
            return self._batch(ctx, source, repo, op)
        hidden = HIDDEN_ALWAYS if op.fields.get("owner") else ctx.config.hidden()
        try:
            path = clean_path(op.fields.get("path") or "") if op.action == "create" else clean_path(op.remote_key or "", normalize=False)
            renamed = clean_path(op.fields["rename"]) if op.fields.get("rename") is not None else None
        except ValueError as exc:
            raise Refused(str(exc)) from None
        data = op.fields.get("data")
        if data is not None and not (isinstance(data, bytes) and op.action == "create" and op.fields.get("owner") and attached(path)):
            raise Refused("only your owner adds a file, and only a new one in Attachments/ that isn't a note")
        for p in (path, renamed):
            if p is not None:
                self._check(p, hidden, bool(op.fields.get("owner")), data is not None)
        if renamed is not None and op.action != "update":
            raise Refused("only a note that's there can be renamed")
        appendonly = tuple(ctx.config.append_only_paths)
        if renamed is not None and (under(path, appendonly) or under(renamed, appendonly)):
            raise Refused(f"{path} is append-only: it can't be renamed")
        body, append = op.fields.get("body"), op.fields.get("append")
        if op.action != "delete" and renamed is None and not isinstance(body, str) and not isinstance(append, str) and data is None:
            raise Refused("a note needs its text")
        new = data if data is not None else body.encode("utf-8") if isinstance(body, str) else b""

        def plan() -> tuple[str | None, dict[str, bytes | None]]:
            """(the blob the note has now, the files to change), against the clone as it is: refused or a Conflict if
            the note isn't as the caller saw it."""
            current = repo.tree([path]).get(path)
            if op.action == "create" and current is not None:
                raise Conflict(path, current, None if data is not None else self._stored(repo, path, current))
            if op.action == "create" and (twin := case_twin(path, tree := repo.tree())):
                raise Refused(f"{twin} is there already, spelled otherwise; on a Mac's disk it's the same, so write there instead")
            if op.action == "create" and (blocking := in_the_way(path, tree)):
                raise Refused(f"{blocking} is a {'folder' if blocking == path else 'note'} there already, so nothing can be written at {path}")
            if op.action != "create" and current is None:
                raise Conflict(path, op.etag, None, gone=True)
            check = op.fields.get("check")
            if append is not None:  # added to whatever the note has now, as bytes: a retry after a refused push adds to GitHub's
                old = repo.blob(current)
                sep = b"\n" if old and not old.endswith(b"\n") and not append.startswith("\n") else b""
                added = old + sep + append.encode("utf-8")
                if check is not None:
                    check(current, old, added)
                return current, {path: added}
            if op.action != "create" and op.etag != current:
                raise Conflict(path, current, self._stored(repo, path, current))
            if renamed is not None:
                return current, self._renamed(repo, path, renamed)
            if op.action == "update" and repo.sizes([current])[current] > NOTE_MAX:
                raise Refused(f"{path} is larger than loam reads whole ({NOTE_MAX // (1024 * 1024)} MB): change it in Obsidian")
            if under(path, appendonly):
                old = repo.blob(current) if current else b""
                if op.action == "delete" or not new.startswith(old):
                    raise Refused(f"{path} is append-only: a write may only add to its end")
            if check is not None and op.action == "update":
                check(current, repo.blob(current), new)
            return current, {path: None if op.action == "delete" else new}

        verb = "Rename" if renamed else {"create": "Create", "update": "Update", "delete": "Delete"}[op.action]
        what = f"{path} → {renamed}" if renamed else path
        run = op.fields.get("run_id")
        message = f"{verb} {what}" + (f" (run {run})" if run else "")
        who = f"loam ({op.fields.get('author') or 'me'})"
        email = op.fields.get("author_email") or AUTHOR_EMAIL  # loam's filing of Granola's meetings is granola@localhost
        current, changes = plan()
        if not self._commit(repo, changes, message, who, email):  # the note already reads so: nothing to write
            return self._unchanged(ctx, repo, path, current)
        branch = repo.branch()
        try:
            if not ctx.config.local:
                repo.push(branch)
        except Rejected:  # the remote moved: catch up, and write again if this note didn't change there
            repo.git("reset", "-q", "--hard", "HEAD~1")
            self._integrate(ctx, repo, branch)
            current, changes = plan()
            if not self._commit(repo, changes, message, who, email):
                return self._unchanged(ctx, repo, path, current)
            try:
                repo.push(branch)
            except Rejected:
                repo.git("reset", "-q", "--hard", "HEAD~1")
                raise RetryableError(f"{repo.host}: the remote kept changing while loam pushed; try again") from None
            except Exception:  # whatever stopped it (the secret store down too), the commit mustn't go out later
                repo.git("reset", "-q", "--hard", "HEAD~1")
                raise
        except Exception:
            repo.git("reset", "-q", "--hard", "HEAD~1")
            raise
        if op.action == "delete":
            return Written(path, None, None, cursor=self._recorded(ctx, source, repo, changes))
        if data is not None:  # a file, not a note: nothing to index
            return Written(path, repo.tree([path]).get(path), None, cursor=self._recorded(ctx, source, repo, changes))
        landed = repo.tree(list(changes) if len(changes) <= PATHSPECS_MAX else None)
        items = {p: note(p, landed[p], content, ctx.now, len(content)) for p, content in changes.items()
                 if content is not None and p in landed and not concealed(p, ctx.config.hidden())}
        key = renamed or path
        item = None if concealed(key, ctx.config.hidden()) else items.pop(key, None) or self._stored(repo, key, landed[key])  # a hidden note: never an item
        marked = [i.remote_key for i in (item, *items.values()) if i is not None and i.data["conflict"]]
        return Written(key, landed.get(key), item, removed=(path,) if renamed else (), also=tuple(items.values()),
                       cursor=self._recorded(ctx, source, repo, changes, marked))

    @staticmethod
    def _check(path: str, hidden: tuple[str, ...], owner: bool, file: bool) -> None:
        """Refuses a path no write may change: a name in it longer than a disk takes, not a note (`file`: a file a note
        embeds may be another), in a hidden path, or agents' instructions for any writer but you."""
        if any(len(part.encode()) > NAME_MAX for part in path.split("/")):  # the disk's limit: else an OSError
            raise Refused(f"a note's or a folder's name is at most {NAME_MAX} bytes: give it a shorter one")
        if not path.endswith(".md") and not file:
            raise Refused("only Markdown notes (.md) can be written")
        if concealed(path, hidden):
            raise Refused(f"{path} is in a hidden path of this vault")
        if not owner and nfc(PurePosixPath(path).name).casefold() in INSTRUCTIONS:
            raise Refused(f"{path} holds agents' instructions: only your owner changes it")

    def _batch(self, ctx: Ctx, source: SourceState, repo: Repo, op: WriteOp) -> Written:
        """Many files in one commit, yours alone, in the notes kept in loam (an import and its undo, loam.notes_transfer):
        `files`, path → a callable that reads its bytes when they're written (so they're never all in memory), or None to
        delete it; `head`, the commit the batch was planned against (any other: refused, nothing written); `message`.
        Each path as a write's (`_check`), a file only in Attachments/; a new one where nothing is, whatever the case, and a
        deleted one there. git's objects first, then an index of the batch's own (BATCH_INDEX), the commit and the branch,
        and the folder last: stopped before the branch moves, the base is as it was, and after, the next settle finishes it.
        A folder that can't follow (`reset --hard` fails) takes the branch back: the cursor never moved, so nothing is lost.
        A new path is refused where anything is, in git (a link too) or in the folder, or where there isn't room for it all;
        `over`, the paths of notes there it may write over (a note whose links a move rewrites, Organise my notes);
        `details`, more of the commit's message after a blank line (Organise's moves). Each note keeps the date its history
        gives it (`Repo.committed`), read before the branch moves. `Written.remote_key` is the message's first line, for the log."""
        files: dict[str, Any] = op.fields["files"]
        over = frozenset(op.fields.get("over", ()))
        head, message = repo.head(), op.fields["message"]
        if head != op.fields["head"]:
            raise Refused("your notes changed since this was planned, so nothing was written: look at it again")
        tree = repo.tree(every=True)  # a link or a submodule is in the way too
        names = Names(tree)
        for path, read in files.items():
            if path in over:
                if read is None or tree.get(path) is None or not path.endswith(".md"):
                    raise Refused(f"{path} isn't a note there to write over")
                self._target(repo, path)  # no link on the way
                continue
            if problem := path_problem(path):
                raise Refused(f"{path}: {problem}")
            self._check(path, HIDDEN_ALWAYS, True, attached(path))
            if read is None and path not in tree:
                raise Refused(f"{path} isn't there")
            if read is None and under(path, tuple(ctx.config.append_only_paths)):
                raise Refused(f"{path} is append-only: it can't be taken out")
            if read is not None and (clash := names.clash(path) or repo.occupied(path)):
                raise Refused(f"{clash} is there already, so nothing can be written at {path}")
            if read is not None:
                self._target(repo, path)  # no link on the way
                names.add(path)
        written: list[tuple[str, str, bytes | None, int]] = []  # each note's path, blob, bytes (to MARK_MAX) and size
        index = repo.dir / ".git" / BATCH_INDEX
        branch = repo.branch()
        try:
            repo.git("read-tree", head, index=index)  # the repository's own index and the folder stay as they are till the branch moves
            lines, size = [], 0
            for path, read in files.items():
                if read is None:
                    lines.append(f"0 {'0' * 40}\t{path}")  # mode 0: out of the index
                    continue
                data = read()
                size += len(data)
                lines.append(f"100644 {repo.store(data)}\t{path}")
                if path.endswith(".md") and not concealed(path, ctx.config.hidden()):
                    written.append((path, blob_sha(data), data if len(data) <= MARK_MAX else None, len(data)))
            repo.git("update-index", "-z", "--index-info", stdin="".join(f"{line}\0" for line in lines).encode("utf-8"), index=index)
            who = f"loam ({op.fields.get('author') or 'me'})"
            text = message + (f"\n\n{op.fields['details']}" if op.fields.get("details") else "")  # on stdin: no argument's limit
            commit = repo.git("commit-tree", repo.git("write-tree", index=index).stdout.decode().strip(), "-p", head, "-F", "-",
                              author=who, stdin=text.encode("utf-8")).stdout.decode().strip()
            new = [p for p, r in files.items() if r is not None and p not in over]
            folders = {f for p in new for f in PurePosixPath(p).parents if str(f) != "." and not (repo.dir / f).exists()}
            if (free := shutil.disk_usage(repo.dir).free) < size + ROOM:  # the folder must take it all, or the base would stall
                raise Refused(f"there isn't room on the disk for these files ({size // 2**20:,} MB, with {free // 2**20:,} MB free and"
                              f" {ROOM // 2**20} MB kept free), so nothing was written")
            # each note's dates before the branch moves: failing, nothing was written (`committed` reads them at `commit`)
            when = repo.committed({p for p, *_ in written}, None, at=commit) if written else {}
            repo.git("update-ref", f"refs/heads/{branch}", commit, head)  # only from `head`: the write is this line
        finally:
            index.unlink(missing_ok=True)  # stopped harder than this, settling removes it (`_kept`)
            index.with_name(f"{BATCH_INDEX}.lock").unlink(missing_ok=True)
        try:
            repo.git("reset", "-q", "--hard")  # the folder follows: stopped before, the next settle finishes it
        except IntegrationError as exc:  # the folder can't follow (the disk): the branch goes back, so the base never stalls on it
            repo.git("update-ref", f"refs/heads/{branch}", head, commit)
            for path in new:  # what git wrote before it failed: nothing was at these paths (`occupied`), so it's all its
                if (repo.dir / path).is_file():
                    (repo.dir / path).unlink()
            for folder in sorted(folders, key=lambda f: -len(f.parts)):  # and the folders it made, once they're empty
                with suppress(OSError):
                    (repo.dir / folder).rmdir()
            repo.git("reset", "-q", "--hard")
            raise Refused(f"loam couldn't write these files into the folder, so nothing was changed ({exc})") from None
        items = [note(path, sha, data, when.get(path, ctx.now), size) for path, sha, data, size in written]
        marked = [i.remote_key for i in items if i.data["conflict"]]
        return Written(message, commit, None, removed=tuple(p for p, r in files.items() if r is None), also=tuple(items),
                       cursor=self._recorded(ctx, source, repo, files, marked))

    @staticmethod
    def _recorded(ctx: Ctx, source: SourceState, repo: Repo, changed: Iterable[str], marked: Iterable[str] = ()) -> str | None:
        """The cursor a write to a base kept in loam leaves, as a pull of its commit would: stored with what it changed, so
        the database always says which commit it's of. None (it stays) unless it was at the commit before. Behind that,
        loam died between a commit and its database write, and only a pull from where the cursor is finds what's missing;
        the same when a pull is due to list every note. None for a git vault: only a pull moves its cursor."""
        if not ctx.config.local:
            return None
        cur = Cursor.load(source.cursor)
        if cur is None or cur.hidden != list(ctx.config.hidden()) or cur.rules != RULES or cur.head != repo.out("rev-parse", "HEAD~1"):
            return None
        conflicts = sorted(set(cur.conflicts) - set(changed) | set(marked))
        return Cursor(repo.head(), cur.branch, cur.hidden, conflicts, RULES).dump()

    def _unchanged(self, ctx: Ctx, repo: Repo, path: str, current: str | None) -> Written:
        """The answer to a write that changed nothing (`existed`: no commit was made, so nothing to store)."""
        return Written(path, current, None, existed=True)

    def _renamed(self, repo: Repo, old: str, new: str) -> dict[str, bytes | None]:
        """A rename's files: `relinked` for a map of one."""
        return relinked(repo, {old: new}, repo.tree())

    def _commit(self, repo: Repo, changes: dict[str, bytes | None], message: str, who: str, email: str = AUTHOR_EMAIL) -> bool:
        """The changes as one commit, authored `who` <`email`>. False when they change nothing (the notes already read so)."""
        for path, content in changes.items():
            target = self._target(repo, path)
            if content is None:
                repo.git("rm", "-q", "--", path)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                repo.git("add", "--", path)
        if repo.ok("diff", "--cached", "--quiet"):
            return False
        repo.git("commit", "-q", "-m", message, author=who, email=email)
        return True

    @staticmethod
    def _target(repo: Repo, path: str) -> Path:
        """The file in the working tree, refused if any folder on the way, or the file, is a symlink: a link in the
        repository must not let a write land outside it."""
        target = repo.dir
        for part in path.split("/"):
            target = target / part
            if target.is_symlink():
                raise Refused(f"{path} goes through a symlink in the vault")
        return target

    @staticmethod
    def _stored(repo: Repo, path: str, blob: str) -> Item:
        size = repo.sizes([blob])[blob]
        when = repo.committed({path}, None).get(path)
        return note(path, blob, repo.blob(blob) if size <= MARK_MAX else None, when, size)
