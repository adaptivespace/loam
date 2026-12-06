"""Skills (ADR 0022): your skill library. A skill is a folder with SKILL.md at its top (YAML frontmatter with
`name` and `description`, then instructions), and any reference files and scripts beside it. Only you manage skills: the
routes are on /ui/api, and the bearer gate refuses /api/v1/skills to every token (tokens.OWNER_ONLY). An agent's
definition lists the skills it's assigned (loam.agents); a run gets each at its latest version then (loam.runs),
and only its own run token fetches their files (`run_file`).

- **One import pipeline** for a zip (the browser), a folder's files (the browser) and a tar on stdin (`loam skill-import`,
  scripts/skill-import.sh): each adapter yields Entry, `examine` checks them all, nothing is ever extracted to disk.
  A preview stores nothing; a save sends the version it saw (`base_version`, 0 for a new skill), and one that moved
  meanwhile answers 409 skill_changed. Stateless: the client sends the whole skill again.
- **Refused:** a path that's absolute, has a backslash, an empty, `.` or `..` part, a control or invisible character, a part
  over 255 bytes, or is there twice after NFC; a file that is also a folder of another (`a` and `a/b`: no run could
  write both); anything but a regular file (a symlink, a hardlink, a device); a SKILL.md below the top (OpenCode would
  load it as a skill of its own); a name or description that breaks the rules (`loam-check` is runner-check's own);
  `hooks`, and `model` or `effort`, which would run it otherwise than its agent; an encrypted zip member; anything that looks like a secret (SECRETS, `.env`, `.netrc`), shown masked, never stored;
  a tag character (U+E0000–E007F) in a text file, or two or more in a row in any other: invisible text a model reads.
  
- **Ignored before anything is checked,** and listed: `.git/`, `.venv/`, `venv/`, `__pycache__/`, `*.pyc`, `.DS_Store`, `._*`.
- **Bomb guards, but no size limit:** at most MAX_FILES files; a zip member over 10 MB unpacking more than 100 times
  its size; never more bytes read than declared; the declared total within the free disk less RESERVE.
- **Warnings** (stored with the version): placeholders that look like secrets, literals assigned to secret-like names,
  network calls in scripts (a run reaches only loam and its model provider) with the loam feature that covers each
  need, Python imports neither in the standard library nor in the skill, frontmatter that does nothing in loam,
  `context: fork` (a subagent of its own, on the agent's model and tools), any other format character in a text file but
  a ZWJ and a leading BOM, any other character that renders as nothing but a variation selector where an emoji
  or a variant has one, and a file that isn't UTF-8 text.
- **Versions are immutable.** The same files and description as the latest version store nothing. Files are kept by
  sha256 in `skill_blob`, shared between versions; a delete removes the blobs no version uses any more.
"""

import ast
import bisect
import hashlib
import json
import logging
import lzma
import math
import re
import shutil
import sqlite3
import stat
import sys
import tarfile
import unicodedata
import zipfile
import zlib
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import groupby, islice
from pathlib import Path
from typing import Annotated, BinaryIO

import yaml
from fastapi import APIRouter, Depends, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from loam import db, tokens
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db
from loam.integrations import vault

log = logging.getLogger("loam")

MB = 1024 * 1024
NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
NAME_MAX, DESCRIPTION_MAX = 64, 1024
# The runtimes' own (Claude Code's synced skills, OpenCode's built-in), scripts/runner-check.sh's fixture (loam.cli
# CHECK_SKILL, which it imports and must never replace one of yours with), and anthropic-skills*.
RESERVED = ("synced", "customize-opencode", "loam-check")
MAX_FILES = 5000  # a guard against zip bombs, not a size limit (there's none)
BOMB_SIZE, BOMB_RATIO = 10 * MB, 100
RESERVE = 1024 * MB  # the free disk an import must leave
SEGMENT_BYTES = 255
DIFF_TEXT = MB  # a diff carries texts up to this size each
BINARY_HEAD = 8192
BLOB_MAX = 1_000_000_000  # SQLite's default SQLITE_MAX_LENGTH: the largest file a skill_blob holds
FRONTMATTER_MAX = 64 * 1024
LISTED = 20  # warnings or refusals of one kind in one file, before "and N more"
IGNORED_DIRS = frozenset({".git", ".venv", "venv", "__pycache__"})
SCRIPT_EXT = (".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts")
# Meant as text: one that isn't UTF-8 warns even with a NUL near its start (UTF-16); any other only without one.
TEXT_EXT = (".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".html", ".xml", *SCRIPT_EXT)
PROGRAMS = (b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"MZ")

# Refused anywhere, in text or in a binary file's bytes (ADR 0022 §3).
KEY = "a private key"  # PEM, PGP and PuTTY: the placeholder sits after the header, in the key's body
SECRETS = [
    (KEY, re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d+:")),
    ("an Anthropic or OpenAI key", re.compile(r"sk-(?:ant-|proj-|svcacct-|admin-|None-)[\w-]{32,}|sk-[A-Za-z0-9]{48}")),
    ("a GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{80,}")),
    ("a Slack token", re.compile(r"xox[abposre]-[\w-]{10,}|xapp-[\w-]{10,}|https://hooks\.slack\.com/(?:services|workflows|triggers)/T\w+/\w+/\w+")),
    ("an AWS access key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}")),
    ("a Google API key", re.compile(r"AIza[\w-]{35}")),
    ("a Stripe key", re.compile(r"(?:sk|rk)_live_\w{24,}|whsec_[A-Za-z0-9]{24,}")),
    ("a GitLab token", re.compile(r"glpat-[\w-]{20}")),
    ("an npm token", re.compile(r"npm_[A-Za-z0-9]{36}")),
    ("a Hugging Face token", re.compile(r"hf_[A-Za-z]{34}")),
    *((f"a loam {kind} token", re.compile(shape.pattern.removeprefix("^").removesuffix("$"))) for kind, shape in tokens.SHAPES.items()),
]
PLACEHOLDER = re.compile(r"EXAMPLE|example|XXXX|xxxx|your[_-]|<[^<>]*>|\.\.\.|\*\*\*")
ENV_KEPT = ("example", "sample", "template", "dist")  # .env.example and the like hold no secrets
SECRET_FILES = (".env", ".envrc", ".netrc", ".npmrc", ".pypirc", ".git-credentials")
BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")
TAG = re.compile("[\U000e0000-\U000e007f]")  # invisible ASCII: what a model reads and you don't see; refused
# Tag characters in a file that isn't text, by their UTF-8 bytes, as a runtime decoding it lossily reads them: two or more
# in a row, as one alone turns up by chance about once in 32 MB of compressed data (an image, a font). Refused too.
TAG_BYTES = re.compile(rb"(?:\xf3\xa0[\x80\x81][\x80-\xbf]){2,}")
# Any other format (Cf) character warns: not a ZWJ, which joins emoji (U+FE0F, which makes one, is a mark, not Cf), nor
# a bidi one (warned about on its own) or a tag (refused).
FORMAT = re.compile("[" + "".join(c for c in map(chr, range(sys.maxunicode + 1))
                                  if unicodedata.category(c) == "Cf" and c != "\u200d" and not BIDI.match(c) and not TAG.match(c)) + "]")
# Default_Ignorable_Code_Point, what renders as nothing, which unicodedata hasn't got: as Unicode 15.1's
# DerivedCoreProperties.txt lists it (Python 3.13's unicodedata); 16.0 and 17.0 list the same, and JavaScript has \p{DI}.
DEFAULT_IGNORABLE = ((0xAD, 0xAD), (0x34F, 0x34F), (0x61C, 0x61C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
                     (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
                     (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))
IGNORABLE = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in DEFAULT_IGNORABLE) + "]")
SELECTOR = "\u180b-\u180d\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef"  # Variation_Selector (PropList.txt)
# A selector out of place warns: two or more in a row (ZWJs between them aside), one after a ZWJ, or one first, after a
# space or after ASCII but # * 0-9, the only ASCII bases in Unicode 15.1's StandardizedVariants.txt and
# emoji-variation-sequences.txt (no base there is a space). No emoji or variant has one there, and each can carry a byte
# ("emoji smuggling"): in a run, or one after each letter of a sentence.
SELECTORS = re.compile(f"[{SELECTOR}](?=\u200d*[{SELECTOR}])|(?<=[\u200d{SELECTOR}])[{SELECTOR}]|(?<![#*0-9]|[^\\s\\x00-\\x7f])[{SELECTOR}]")
# The other ignorables, neither Cf, a selector nor a tag, warn: the grapheme joiner, the Hangul fillers (U+115F, U+1160,
# U+3164, U+FFA0), Khmer's two inherent vowels and the unassigned ones. As ranges: a class of 4,000 characters one by one
# is 100 times slower. tests/test_skills.py checks it against DEFAULT_IGNORABLE.
OTHER = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u2065\u3164\uffa0\ufff0-\ufff8\U000e0080-\U000e00ff\U000e01f0-\U000e0fff]")
_UNSAFE = re.compile(r"[^\x20-\x7e]")
# Warned about, in text only: a literal that may be a secret in no known format. Never a bare word or a read from the
# environment (os.environ…, process.env.X, $VAR, ${VAR}): only a quoted literal, of 16 or more characters, entropy ≥ 3.5.
ASSIGNED = re.compile(r"""(?<![\w-])([A-Za-z_][\w-]*)["']?\s*[:=]\s*(["'])([^"'\s]{16,})\2""")  # a name starts once: linear
SECRET_NAME = re.compile(r"(?:^|_)(?:api_?key|secret|token|passw(?:or)?d|pat|auth|authorization|bearer|private_?key)s?(?:_|$)")
HEADER = re.compile(r"""(?i)\bauthorization\b["']?\s*[:=]\s*["']?(?:bearer|basic|token)\s+([A-Za-z0-9._~+/=-]{20,})""")
USERINFO = re.compile(r"""(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^/\s:@"'<>]+:([^/\s@"'<>]+)@""")
JWT = re.compile(r"(?<![\w-])eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}")  # not \b: a `-` would start a try at every eyJ
# A run reaches only loam and its model provider (ADR 0004), so these fail there. Scripts only.
PY_NETWORK = ("urllib.request", "requests", "httpx", "aiohttp", "http.client", "smtplib", "imaplib", "poplib", "ftplib", "socket", "paramiko")
JS_NETWORK = re.compile(r"""\b(fetch)\s*\(|(?:require\s*\(\s*|from\s+|import\s*(?:\(\s*)?)["'](?:node:)?(https?|axios|got|node-fetch|undici|nodemailer|ws)["']""")
SH_NETWORK = re.compile(r"(?:^|[\s;|&(`])(curl|wget|nc|ssh|scp|rsync)(?=\s|$)")
COVERED = (("smtplib", "sending email: a send grant on an email account"), ("nodemailer", "sending email: a send grant on an email account"),
           ("imaplib", "reading email: read_messages, with a grant on the account"),
           ("mattermost", "Mattermost: a grant on a Mattermost account"), ("timestripe", "Timestripe's goals: loam's own goals"))


class Refused(Exception):
    """An upload loam stops reading: not an archive, damaged, or past a bomb guard."""


@dataclass
class Entry:
    """A member of an upload as its adapter reads it: the path as given, what it is (file, dir, link or other: a device
    or fifo), its declared size, how to open it, and the adapter's own reason to refuse it."""
    path: str
    kind: str
    size: int = 0
    open: Callable[[], BinaryIO] | None = None
    problem: str | None = None


@dataclass
class Checked:
    """What an upload is: its files by path, what was ignored, refused and warned about. `secret` holds the files with
    a secret in them: their text is never shown, in a diff or anywhere."""
    name: str | None = None
    description: str | None = None
    files: dict[str, bytes] = field(default_factory=dict)
    ignored: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    has_scripts: bool = False
    secret: set[str] = field(default_factory=set)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def free_space(conn: sqlite3.Connection) -> int:
    """The bytes an import may take: the free disk where the database is, less RESERVE."""
    folder = Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve().parent
    return shutil.disk_usage(folder).free - RESERVE


# --- the adapters --------------------------------------------------------------------------------------------------


def from_zip(source: BinaryIO) -> Iterator[Entry]:
    """A zip: names as zipfile decodes them (UTF-8 with flag 0x800, else cp437); the kind from the Unix mode in
    external_attr, so a symlink is one; encrypted members and ratio bombs (one member's, or the whole archive's)
    refused before anything is read."""
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError, ValueError):
        raise Refused("that isn't a zip file") from None
    with archive:
        infos = archive.infolist()
        total, packed = sum(i.file_size for i in infos), sum(i.compress_size for i in infos)
        if total > BOMB_SIZE and total > BOMB_RATIO * packed:  # many members, each under BOMB_SIZE
            raise Refused(f"it unpacks to {total} bytes from {packed} (a zip bomb?)")
        for info in infos:
            mode = info.external_attr >> 16
            kind = "dir" if info.is_dir() or stat.S_ISDIR(mode) else "link" if stat.S_ISLNK(mode) \
                else "other" if stat.S_IFMT(mode) not in (0, stat.S_IFREG) else "file"
            problem = "it's encrypted" if info.flag_bits & 0x1 else \
                f"it unpacks to {info.file_size} bytes from {info.compress_size} (a zip bomb?)" \
                if info.file_size > BOMB_SIZE and info.file_size > BOMB_RATIO * info.compress_size else None
            yield Entry(info.filename.rstrip("/") if kind == "dir" else info.filename, kind, info.file_size,
                        lambda info=info: archive.open(info), problem)


def from_tar(stream: BinaryIO) -> Iterator[Entry]:
    """A plain tar, read as a stream (stdin): `tar -cf - .` names members `./…`, and the folder itself `.`."""
    try:
        archive = tarfile.open(fileobj=stream, mode="r|")
        for member in archive:
            path = member.name.removeprefix("./")
            if path in (".", ""):
                continue
            kind = "file" if member.isreg() else "dir" if member.isdir() else "link" if member.issym() or member.islnk() else "other"
            yield Entry(path, kind, member.size if kind == "file" else 0, lambda member=member: archive.extractfile(member))
    except tarfile.TarError as exc:
        raise Refused(f"that isn't a tar archive, or it's damaged ({exc})") from None


def from_folder(uploads: list[UploadFile], paths: list[str]) -> Iterator[Entry]:
    """A folder's files from the browser, each with its relative path from `paths`: a browser's own slashes in a file
    name aren't trusted."""
    for upload, path in zip(uploads, paths, strict=True):
        yield Entry(path, "file", upload.size or 0, lambda upload=upload: upload.file)


# --- checking ------------------------------------------------------------------------------------------------------


def printable(text: str, keep: str = "\n\t") -> str:
    """Text safe to print on a terminal: control characters (C0 and C1, but `keep`), format characters (bidi) and any
    other that renders as nothing as escapes, `\\u{e0041}`, as the web shows them (web/src/lib/skills.ts visible)."""
    return _UNSAFE.sub(lambda m: f"\\u{{{ord(m[0]):x}}}" if (unicodedata.category(m[0]) in ("Cc", "Cf") or IGNORABLE.match(m[0]))
                       and m[0] not in keep else m[0], text)


def _shown(path: str) -> str:
    """A path as a refusal shows it: every control and format character as an escape."""
    return printable(path[:300], "")


def _ignored(path: str, is_dir: bool) -> str | None:
    """The ignored folder (with its '/') or file this member is or is in; None if it isn't ignored."""
    parts = path.split("/")
    for i, part in enumerate(parts):
        if part in IGNORED_DIRS and (i < len(parts) - 1 or is_dir):
            return "/".join(parts[: i + 1]) + "/"
    name = parts[-1]
    return path if not is_dir and (name == ".DS_Store" or name.startswith("._") or name.endswith(".pyc")) else None


def _path_problem(path: str) -> str | None:
    if path.startswith("/") or re.match(r"[A-Za-z]:", path):
        return "an absolute path"
    if "\\" in path:
        return "a backslash in its path"
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in path) or IGNORABLE.search(path):
        return "a control or invisible character in its path"
    for part in path.split("/"):
        if part in ("", ".", ".."):
            return "an empty, . or .. part in its path"
        if len(part.encode()) > SEGMENT_BYTES:
            return f"a part of its path is longer than {SEGMENT_BYTES} bytes"
    return None


def _read(entry: Entry, path: str) -> bytes:
    """The member's bytes, never more than it declared."""
    try:
        with entry.open() as f:
            data = f.read(entry.size + 1)
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, zlib.error, lzma.LZMAError, OSError, ValueError, NotImplementedError) as exc:
        raise Refused(f"{path}: can't be read: the archive is damaged or its sizes are wrong ({exc})") from None
    if len(data) != entry.size:
        raise Refused(f"{path}: isn't the size the archive says it is")
    return data


def _load(entries: Iterable[Entry], free: int, checked: Checked) -> None:
    ignored, declared = set(), 0
    for entry in entries:
        if hidden := _ignored(entry.path, entry.kind == "dir"):
            ignored.add(_shown(hidden))
            continue
        path = unicodedata.normalize("NFC", entry.path)
        if problem := _path_problem(path) or (None if entry.kind in ("file", "dir") else
                                              "a link or device: a skill holds only folders and files") or entry.problem:
            checked.refused.append(f"{_shown(entry.path)}: {problem}")
        elif entry.kind == "dir":
            continue
        elif path in checked.files:
            checked.refused.append(f"{_shown(path)}: there twice (after Unicode normalisation)")
        elif entry.size > BLOB_MAX:
            checked.refused.append(f"{path}: {entry.size} bytes, more than the {BLOB_MAX} bytes a file loam keeps can have (SQLite's limit)")
        elif len(checked.files) == MAX_FILES:
            raise Refused(f"more than {MAX_FILES} files (after leaving out {', '.join(IGNORED_DIRS)}): too many for a skill")
        else:
            declared += entry.size
            if declared > free:
                raise Refused(f"it doesn't fit: {declared} bytes and more, with {max(free, 0)} free (keeping {RESERVE // MB} MB)")
            checked.files[path] = _read(entry, path)
    checked.ignored = sorted(ignored)


def _text(data: bytes) -> str | None:
    """The file as text, or None for a binary one (a NUL in its first 8 KB, or not UTF-8)."""
    if b"\0" in data[:BINARY_HEAD]:
        return None
    try:
        return data.decode()
    except UnicodeDecodeError:
        return None


def _mask(value: str) -> str:
    return value[:4] + "…"


def _placeholder(found: str, around: str) -> bool:
    return bool(PLACEHOLDER.search(around)) or Counter(found).most_common(1)[0][1] >= 0.6 * len(found)


def _entropy(value: str) -> float:
    return -sum(n / len(value) * math.log2(n / len(value)) for n in Counter(value).values())


def _lines(text: str) -> Callable[[int], int]:
    """The line number of an offset in the text, from its newlines' offsets, found once."""
    newlines = [m.start() for m in re.finditer("\n", text)]
    return lambda at: bisect.bisect_left(newlines, at) + 1


def _listed(found: dict[str, list[str]]) -> list[str]:
    """Each kind's lines, at most LISTED of them, then how many more."""
    return [line for lines in found.values() for line in lines[:LISTED] + _more(len(lines) - LISTED)]


def _more(n: int) -> list[str]:
    return [f"… and {n} more like the one above"] if n > 0 else []


def _secrets(path: str, text: str | None, data: bytes, line: Callable[[int], int], checked: Checked) -> None:
    name = path.rsplit("/", 1)[-1]
    if name in SECRET_FILES or name.endswith(".env") or (name.startswith(".env.") and name.rsplit(".", 1)[-1] not in ENV_KEPT):
        checked.refused.append(f"{path}: a {name} file holds secrets; a skill must never carry one")
        checked.secret.add(path)
    where = text if text is not None else data.decode("latin-1")
    refused: dict[str, list[str]] = {}
    warned: dict[str, list[str]] = {}
    for kind, pattern in SECRETS:
        for m in pattern.finditer(where):
            at = f"{path}:{line(m.start())}" if text is not None else path
            # Only inside the match, so text beside a real key can't make it a placeholder; a key's body follows its header.
            if _placeholder(m[0], where[m.start(): m.end() + 80] if kind == KEY else m[0]):
                warned.setdefault(kind, []).append(f"{at}: looks like a placeholder for {kind} ({_mask(m[0])}); check it isn't a real one")
            else:
                refused.setdefault(kind, []).append(f"{at}: {kind} ({_mask(m[0])}); a skill must never carry a secret")
                checked.secret.add(path)
    checked.refused += _listed(refused)
    if text is not None:
        for m in ASSIGNED.finditer(text):
            key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", m[1]).lower().replace("-", "_")
            value = m[3]
            if SECRET_NAME.search(key) and "$" not in value and _entropy(value) >= 3.5 and not _placeholder(value, value) \
                    and not any(p.search(value) for _, p in SECRETS):
                warned.setdefault("literal", []).append(f"{path}:{line(m.start())}: a literal assigned to {m[1]} ({_mask(value)});"
                                                        " if it's a secret, take it out")
        for pattern, what in ((HEADER, "an Authorization header with a literal"), (USERINFO, "an address with a password"), (JWT, "a JWT")):
            for m in pattern.finditer(text):
                value = m[m.lastindex or 0]
                if "$" not in value and "{" not in value:
                    shown = f"{len(value)} characters" if pattern is USERINFO else _mask(value)
                    warned.setdefault(what, []).append(f"{path}:{line(m.start())}: {what} ({shown}); if it's a secret, take it out")
    checked.warnings += _listed(warned)


def _invisible(path: str, text: str | None, data: bytes, line: Callable[[int], int], checked: Checked) -> None:
    """Characters you can't see, by their code points, never themselves. In text: a bidi one warns once a file; tag
    characters are refused; any other format characters (but a ZWJ, and a BOM first), any other ignorables and
    variation selectors out of place warn; one line for each line they're on, at most LISTED of each. In a file that
    isn't text: tag characters two or more in a row are refused, one line for the file."""
    tagged = "invisible text an agent reads; a skill has no use for one"
    if text is None:
        runs = TAG_BYTES.finditer(data)
        if first := next(runs, None):
            last, count = first, len(first[0])
            for last in runs:
                count += len(last[0])
            checked.refused.append(f"{path}: {count // 4} tag characters ({_codes(first[0][:4].decode(), last[0][-4:].decode())}): {tagged}")
        return
    unseen = "what you read there may not be what an agent or a script gets"
    if bidi := BIDI.search(text):
        checked.warnings.append(f"{path}:{line(bidi.start())}: a bidi control character (U+{ord(bidi[0]):04X}): {unseen}")
    for pattern, start, into, one, many, why in (
            (TAG, 0, checked.refused, "a tag character", "tag characters", tagged),
            (FORMAT, int(text.startswith("\ufeff")), checked.warnings, "an invisible format character", "invisible format characters", unseen),
            (OTHER, 0, checked.warnings, "an invisible character", "invisible characters", unseen),
            (SELECTORS, 0, checked.warnings, "a variation selector out of place", "variation selectors out of place",
             "each can carry a byte of text an agent reads and you don't see")):
        runs = _runs(pattern.finditer(text, start), line)
        into += [f"{path}:{n}: {one if count == 1 else f'{count} {many}'} ({codes}): {why}" for n, count, codes in islice(runs, LISTED)]
        into += _more(sum(1 for _ in runs))


def _runs(hits: Iterator[re.Match], line: Callable[[int], int]) -> Iterator[tuple[int, int, str]]:
    """For each line with hits: its number, how many, and the first's and the last's code points ("U+200B … U+2060")."""
    for n, group in groupby(hits, lambda m: line(m.start())):
        first = last = next(group)[0]
        count = 1
        for count, m in enumerate(group, 2):
            last = m[0]
        yield n, count, _codes(first, last)


def _codes(first: str, last: str) -> str:
    return f"U+{ord(first):04X}" + (f" … U+{ord(last):04X}" if last != first else "")


def _language(path: str, text: str) -> str | None:
    """python, js or sh for a script (by its extension or its #! line), else None."""
    ext = Path(path).suffix
    first = text[:256].split("\n", 1)[0] if text.startswith("#!") else ""
    if ext == ".py" or "python" in first:
        return "python"
    if ext in (".js", ".mjs", ".cjs", ".ts") or any(w in first for w in ("node", "deno", "bun")):
        return "js"
    return "sh" if ext in (".sh", ".bash") or first else None


def _imports(text: str) -> set[str] | None:
    """Every module a Python file imports, dotted names and their parents' (`from a import b`: a and a.b)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


def _script(path: str, text: str, language: str, modules: set[str], checked: Checked) -> None:
    hits: list[str] = []
    if language == "python":
        imported = _imports(text)
        if imported is None:
            checked.warnings.append(f"{path}: doesn't parse as Python 3, so its imports weren't checked")
            imported = set()
        hits = [m for m in PY_NETWORK if any(n == m or n.startswith(f"{m}.") for n in imported)]
        missing = sorted({n.split(".")[0] for n in imported} - set(sys.stdlib_module_names) - modules - {"__future__"})
        if missing:
            checked.warnings.append(f"{path}: imports {', '.join(missing)}, neither in Python's standard library nor in the skill;"
                                    " vendor it into the skill: a run installs nothing")
    elif language == "js":
        hits = sorted({m[1] or m[2] for m in JS_NETWORK.finditer(text)})
    else:
        hits = sorted({m[1] for line in text.splitlines() if not line.lstrip().startswith("#") and "LOAM_URL" not in line
                       for m in SH_NETWORK.finditer(line)})
    if hits:
        lowered = text.lower()
        covers = sorted({what for key, what in COVERED if key in hits or key in lowered})
        checked.warnings.append(f"{path}: calls the network ({', '.join(hits)}), which fails in a run: a run reaches only loam and its"
                                " model provider" + (f". loam has: {'; '.join(covers)}" if covers else ""))


def _frontmatter(data: bytes, checked: Checked, own: str = "") -> None:
    text = _text(data)
    match = text is not None and re.match(r"---[ \t]*\r?\n(.*?)^(?:---|\.\.\.)[ \t]*\r?$", text.removeprefix("\ufeff"), re.S | re.M)
    if not match:
        checked.refused.append("SKILL.md: needs frontmatter at its top: a --- line, name and description, then a --- line")
        return
    if len(match[1]) > FRONTMATTER_MAX:
        checked.refused.append(f"SKILL.md: its frontmatter is over {FRONTMATTER_MAX // 1024} KB; name and description need far less")
        return
    try:  # vault's loader: no aliases, which is how a small document expands into a huge one
        meta = yaml.load(match[1], Loader=vault._Loader) if match[1].strip() else {}
    except Exception:  # anything a hostile document can make the parser raise
        meta = None
    if not isinstance(meta, dict):
        checked.refused.append("SKILL.md: its frontmatter isn't a YAML mapping")
        return
    name, description = meta.get("name"), meta.get("description")
    if not isinstance(name, str) or not NAME.fullmatch(name) or len(name) > NAME_MAX:
        checked.refused.append(f"SKILL.md: name must be lowercase letters and digits, single hyphens between them, at most {NAME_MAX} characters")
    elif (name in RESERVED and name != own) or name.startswith("anthropic-skills"):
        checked.refused.append(f"SKILL.md: the name {name} is reserved: the runtimes' own skills and loam's runner check use it")
    else:
        checked.name = name
    if not isinstance(description, str) or not 1 <= len(description.strip()) <= DESCRIPTION_MAX:
        checked.refused.append(f"SKILL.md: description must be text of 1 to {DESCRIPTION_MAX} characters")
    else:
        checked.description = description.strip()
    if "hooks" in meta:
        checked.refused.append("SKILL.md: hooks are refused: a skill can't run commands on its own (and runs switch hooks off)")
    # Checked with Claude Code 2.1.306 (tests/test_runtimes.py): with `context: fork`, `model` runs the skill's subagent on
    # that model, whatever the agent's; `effort` raises the effort of the agent's turn from there on.
    for key, what in (("model", "model"), ("effort", "effort")):
        if key in meta:
            checked.refused.append(f"SKILL.md: {key} is refused: the agent's {what} is set on its page, and a skill can't change it")
    if "allowed-tools" in meta:
        checked.warnings.append("SKILL.md: allowed-tools does nothing in loam: an agent's tools are its own setting")
    if meta.get("context") == "fork":
        checked.warnings.append("SKILL.md: context: fork runs the skill in a subagent of its own, with the agent's model and tools, and"
                                " hands back only its result")
    if meta.get("disable-model-invocation") is True:
        checked.warnings.append("SKILL.md: disable-model-invocation: true: no one types its command in a run, so the agent never uses it")
    if re.search(r"!`[^`\n]+`", text[match.end():]):
        checked.warnings.append("SKILL.md: !`…` commands are never run in loam: the agent reads them as text")


def examine(entries: Iterable[Entry], free: int, own: str = "") -> Checked:
    """Read and check an upload: everything refused, ignored and warned about, in one go. `own`: the one reserved name
    this import may use (loam.cli's fixture skill, which nothing else can import)."""
    checked = Checked()
    try:
        _load(entries, free, checked)
    except Refused as exc:
        return Checked(refused=[str(exc)])
    files = checked.files
    tops = {p.split("/", 1)[0] for p in files}
    top = tops.pop() if len(tops) == 1 and all("/" in p for p in files) else None
    if "SKILL.md" not in files and top and f"{top}/SKILL.md" in files:
        checked.files = files = {p.removeprefix(f"{top}/"): b for p, b in files.items()}  # one top folder: the skill's
        checked.ignored = [p.removeprefix(f"{top}/") for p in checked.ignored]
    folders = {p.rsplit("/", 1)[0] for p in files if "/" in p}
    folders |= {f.rsplit("/", i)[0] for f in folders for i in range(1, f.count("/") + 1)}
    checked.refused += [f"{_shown(p)}: a file and a folder of the same name: no run could write both" for p in sorted(folders & files.keys())]
    if "SKILL.md" in files:
        _frontmatter(files["SKILL.md"], checked, own)
    else:
        checked.refused.append("SKILL.md: missing; a skill is a folder with SKILL.md at its top")
    nested = [p for p in files if p != "SKILL.md" and p.rsplit("/", 1)[-1].lower() == "skill.md"]
    checked.refused += [f"{p}: a SKILL.md below the top is refused: OpenCode would load it as a skill of its own" for p in nested]
    # Its own folders and Python files: what its scripts may import besides the standard library (vendored code).
    modules = {part for p in files for part in p.split("/")[:-1]} | {Path(p).name.split(".")[0] for p in files if p.endswith((".py", ".so", ".pyd"))}
    for path, data in sorted(files.items()):
        text = _text(data)
        line = _lines(text or "")
        _secrets(path, text, data, line, checked)
        _invisible(path, text, data, line, checked)
        if text is None:
            if b"\0" not in data[:BINARY_HEAD] or path.lower().endswith(TEXT_EXT) or data.startswith(b"#!"):
                checked.warnings.append(f"{path}: not UTF-8 text, or a NUL near its start: loam can't show it, but an agent may read it")
            if data.startswith(PROGRAMS):
                checked.warnings.append(f"{path}: a program; it runs only if it's built for Linux on the runner's architecture")
            continue
        if language := _language(path, text):
            checked.has_scripts = True
            _script(path, text, language, modules, checked)
    return checked


# --- versions, diffs and the store ---------------------------------------------------------------------------------

_VERSION = ("SELECT s.id AS skill_id, s.name, s.created_at AS added_at, v.id AS version_id, v.version, v.description, v.size,"
            " v.file_count, v.has_scripts, v.warnings_json, v.created_at FROM skill s JOIN skill_version v ON v.skill_id = s.id")
_LATEST = f"{_VERSION} AND v.version = (SELECT max(version) FROM skill_version WHERE skill_id = s.id)"


def to_json(row: sqlite3.Row) -> dict:
    """A skill at one version (its latest, unless asked for another)."""
    return {"id": row["skill_id"], "name": row["name"], "version": row["version"], "description": row["description"],
            "size": row["size"], "file_count": row["file_count"], "has_scripts": bool(row["has_scripts"]),
            "warnings": json.loads(row["warnings_json"]), "created_at": row["added_at"], "updated_at": row["created_at"]}


def used_by(conn: sqlite3.Connection) -> dict[int, list[dict]]:
    """Per skill id, the live agents whose current definition lists it, by name: [{id, name}]."""
    out: dict[int, list[dict]] = {}
    for r in conn.execute("SELECT j.value, a.id, a.name FROM agent a, json_each(a.skills_json) j WHERE a.deleted_at IS NULL"
                          " ORDER BY a.name COLLATE NOCASE"):
        out.setdefault(r[0], []).append({"id": r[1], "name": r[2]})
    return out


def list_skills(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(f"{_LATEST} ORDER BY s.name").fetchall()


def latest(conn: sqlite3.Connection, skill_ids: list[int]) -> list[dict]:
    """The latest version of each of these skills that still exists, by name: what a run starting now gets (loam.runs)."""
    marks = ",".join("?" * len(skill_ids))
    return [{"id": r["skill_id"], "name": r["name"], "version": r["version"], "version_id": r["version_id"]}
            for r in conn.execute(f"{_LATEST} WHERE s.id IN ({marks}) ORDER BY s.name", skill_ids)] if skill_ids else []


def get(conn: sqlite3.Connection, skill_id: int, version: int | None = None) -> sqlite3.Row:
    row = conn.execute(f"{_LATEST} WHERE s.id = ?", (skill_id,)).fetchone() if version is None else \
        conn.execute(f"{_VERSION} WHERE s.id = ? AND v.version = ?", (skill_id, version)).fetchone()
    if row is None:
        raise NotFound("No such skill" if version is None else "No such version of the skill")
    return row


def _named(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute(f"{_LATEST} WHERE s.name = ?", (name,)).fetchone()


def versions(conn: sqlite3.Connection, skill_id: int) -> list[dict]:
    return [{k: (bool(r[k]) if k == "has_scripts" else r[k]) for k in ("version", "description", "size", "file_count", "has_scripts", "created_at")}
            for r in conn.execute("SELECT * FROM skill_version WHERE skill_id = ? ORDER BY version DESC", (skill_id,))]


def files(conn: sqlite3.Connection, version_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT path, size, sha256 FROM skill_file WHERE version_id = ? ORDER BY path", (version_id,))]


def _contents(conn: sqlite3.Connection, version_id: int) -> dict[str, bytes]:
    return {r[0]: r[1] for r in conn.execute("SELECT f.path, b.content FROM skill_file f JOIN skill_blob b ON b.sha256 = f.sha256"
                                             " WHERE f.version_id = ?", (version_id,))}


def run_file(conn: sqlite3.Connection, version_ids: list[int], sha256: str) -> bytes:
    """A file's bytes for a run (loam.runs' GET /runs/{id}/skills/{sha256}), only when one of the versions it got holds a
    file with that hash: 404 for any other, whatever the blob store has."""
    marks = ",".join("?" * len(version_ids))
    row = conn.execute(f"SELECT b.content FROM skill_file f JOIN skill_blob b ON b.sha256 = f.sha256 WHERE f.sha256 = ?"
                       f" AND f.version_id IN ({marks}) LIMIT 1", (sha256, *version_ids)).fetchone() if version_ids else None
    if row is None:
        raise NotFound("No such file among this run's skills")
    return row[0]


def file_text(conn: sqlite3.Connection, skill_id: int, version: int, path: str) -> dict:
    """One file of a version, as JSON: its text, or `binary` and no text. Never its raw bytes, so nothing a skill holds
    can render in your browser."""
    row = conn.execute("SELECT f.path, f.size, f.sha256, b.content FROM skill_file f JOIN skill_blob b ON b.sha256 = f.sha256"
                       " WHERE f.version_id = ? AND f.path = ?", (get(conn, skill_id, version)["version_id"], path)).fetchone()
    if row is None:
        raise NotFound("No such file in that version")
    text = _text(row["content"])
    return {"path": row["path"], "size": row["size"], "sha256": row["sha256"], "binary": text is None, "text": text}


def diff(old: dict[str, bytes], new: dict[str, bytes], hidden: set[str] = frozenset()) -> list[dict]:
    """What changed from `old` to `new`, by path: {path, status (added, removed, changed), size, binary}, and `before` and
    `after` for text up to DIFF_TEXT each, unless the path is `hidden` (a file with a secret in it)."""
    changes = []
    for path in sorted(old.keys() | new.keys()):
        before, after = old.get(path), new.get(path)
        if before == after:
            continue
        texts = {k: _text(v) for k, v in (("before", before), ("after", after)) if v is not None}
        binary = None in texts.values()
        change = {"path": path, "status": "added" if before is None else "removed" if after is None else "changed",
                  "size": len(after if after is not None else before), "binary": binary}
        if not binary and path not in hidden and all(len(v) <= DIFF_TEXT for v in (before, after) if v is not None):
            change |= texts
        changes.append(change)
    return changes


def version_diff(conn: sqlite3.Connection, skill_id: int, version: int) -> list[dict]:
    """A version's changes from the one before it (v1: every file added)."""
    row = get(conn, skill_id, version)
    before = get(conn, skill_id, version - 1)["version_id"] if version > 1 else None
    return diff(_contents(conn, before) if before else {}, _contents(conn, row["version_id"]))


def preview(conn: sqlite3.Connection, checked: Checked) -> dict:
    """What saving it would do, storing nothing: `status` new, changed, unchanged or refused, `base_version` the latest
    version now (0: none; what a save sends), `version` the one it would be, and the diff from the latest."""
    latest = _named(conn, checked.name) if checked.name else None
    base = latest["version"] if latest else 0
    old = _contents(conn, latest["version_id"]) if latest else {}
    unchanged = latest is not None and old == checked.files and latest["description"] == checked.description
    status = "refused" if checked.refused else "unchanged" if unchanged else "changed" if latest else "new"
    return {"name": checked.name, "status": status, "base_version": base,
            "version": None if checked.refused else base if unchanged else base + 1, "description": checked.description,
            "size": sum(map(len, checked.files.values())), "file_count": len(checked.files), "has_scripts": checked.has_scripts,
            "ignored": checked.ignored, "refused": checked.refused, "warnings": checked.warnings,
            "diff": diff(old, checked.files, checked.secret)}


def save(conn: sqlite3.Connection, checked: Checked, base_version: int | None) -> tuple[dict, bool]:
    """Store it as the skill's next version: (the skill at it, stored). The same as the latest stores nothing. A latest
    version that isn't `base_version` (None: don't check) is 409 skill_changed: what you saw isn't what it replaces."""
    if checked.refused:
        raise ApiError(422, "skill_refused", "; ".join(checked.refused))
    digests = {path: hashlib.sha256(data).hexdigest() for path, data in checked.files.items()}
    with db.write(conn):
        latest = _named(conn, checked.name)
        current = latest["version"] if latest else 0
        if latest and latest["description"] == checked.description and digests == {
                r[0]: r[1] for r in conn.execute("SELECT path, sha256 FROM skill_file WHERE version_id = ?", (latest["version_id"],))}:
            return to_json(latest), False
        if base_version is not None and base_version != current:
            raise ApiError(409, "skill_changed", f"{checked.name} is at v{current} now, not v{base_version}: look at its changes again")
        now = _now()
        skill_id = latest["skill_id"] if latest else conn.execute("INSERT INTO skill (name, created_at) VALUES (?, ?)", (checked.name, now)).lastrowid
        version_id = conn.execute(
            "INSERT INTO skill_version (skill_id, version, description, size, file_count, has_scripts, warnings_json, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (skill_id, current + 1, checked.description, sum(map(len, checked.files.values())),
                                                  len(checked.files), int(checked.has_scripts), json.dumps(checked.warnings), now)).lastrowid
        conn.executemany("INSERT OR IGNORE INTO skill_blob (sha256, content) VALUES (?, ?)",
                         [(digests[p], data) for p, data in checked.files.items()])
        conn.executemany("INSERT INTO skill_file (version_id, path, size, sha256) VALUES (?, ?, ?, ?)",
                         [(version_id, p, len(data), digests[p]) for p, data in checked.files.items()])
    log.info("Skill %s v%d saved (%d files)", checked.name, current + 1, len(checked.files))
    return to_json(get(conn, skill_id)), True


def delete(conn: sqlite3.Connection, skill_id: int) -> None:
    """The skill and every version of it, and the blobs no other version uses, in one transaction. Refused (409
    skill_in_use, naming them) while a live agent's current definition lists it; an older version of an agent may still
    list it, and restoring that version drops it (agents._clean_skills)."""
    with db.write(conn):
        if users := used_by(conn).get(skill_id):
            who = ", ".join(u["name"] for u in users)
            raise ApiError(409, "skill_in_use", f"{who} {'uses' if len(users) == 1 else 'use'} this skill: take it off"
                                                f" {'that agent' if len(users) == 1 else 'those agents'} first")
        if conn.execute("DELETE FROM skill WHERE id = ?", (skill_id,)).rowcount == 0:
            raise NotFound("No such skill")
        conn.execute("DELETE FROM skill_blob WHERE sha256 NOT IN (SELECT sha256 FROM skill_file)")


def verify(conn: sqlite3.Connection) -> tuple[int, list[tuple[str, int, str]]]:
    """(how many skill files there are, each one whose bytes don't hash to its sha256 or aren't its size: (skill,
    version, path)). Every blob is read and hashed once."""
    damaged = {r[0] for r in conn.execute("SELECT sha256, content FROM skill_blob") if hashlib.sha256(r[1]).hexdigest() != r[0]}
    rows = conn.execute("SELECT s.name, v.version, f.path, f.sha256, f.size, length(b.content) FROM skill_file f"
                        " JOIN skill_version v ON v.id = f.version_id JOIN skill s ON s.id = v.skill_id"
                        " LEFT JOIN skill_blob b ON b.sha256 = f.sha256 ORDER BY s.name, v.version, f.path").fetchall()
    return len(rows), [(r[0], r[1], r[2]) for r in rows if r[3] in damaged or r[5] != r[4]]


# --- HTTP: owner routes (/ui/api) ----------------------------------------------------------------------------------
# staff-engineer: an import holds the skill's files in memory while it's checked and stored, and SQLite takes a blob up
# to 1 GB. Skills are text and small scripts; should one ever outgrow that, skill_blob becomes files named by their hash,
# with the same schema.

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
UPLOAD = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "properties": {"zip": {"type": "string", "format": "binary", "description": "the skill as a .zip"},
                                     "file": {"type": "array", "items": {"type": "string", "format": "binary"}, "description": "a folder's files"},
                                     "paths": {"type": "string", "description": "JSON: each file's path in the folder, in order"}}}}}}}


def _no_space(free: int) -> ApiError:
    return ApiError(507, "no_space", f"loam has {max(free, 0) // MB} MB free beyond the {RESERVE // MB} MB it keeps: that skill doesn't fit")


async def _capped(request: Request, limit: int) -> AsyncIterator[bytes]:
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise _no_space(limit)
        yield chunk


def _entries(form) -> Iterator[Entry]:
    archive, uploads, paths = form.get("zip"), form.getlist("file"), form.get("paths")
    if isinstance(archive, UploadFile) and not uploads:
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


@owner_router.post("/skills", openapi_extra=UPLOAD)
async def post_skill(conn: Conn, request: Request, response: Response, looking: Annotated[bool, Query(alias="preview")] = False,
                     base_version: int | None = None) -> dict:
    """multipart/form-data: a .zip as `zip`, or a folder's files as `file` with `paths`. `preview=true` answers what saving
    would do and stores nothing; a save needs `base_version`, the latest version the preview showed (0: a new skill)."""
    free = await run_in_threadpool(free_space, conn)
    if int(request.headers.get("content-length") or 0) > free:
        raise _no_space(free)
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise Invalid("send the skill as multipart/form-data")
    if not looking and base_version is None:
        raise Invalid("base_version: required to save: the version the preview showed, 0 for a new skill")
    try:
        form = await MultiPartParser(request.headers, _capped(request, free), max_files=MAX_FILES, max_fields=4, max_part_size=4 * MB).parse()
    except MultiPartException as exc:
        raise Invalid(exc.message) from None
    try:
        entries = _entries(form)
        checked = await run_in_threadpool(examine, entries, free)
        if looking:
            return await run_in_threadpool(preview, conn, checked)
        saved, stored = await run_in_threadpool(save, conn, checked, base_version)
    finally:
        await form.close()
    response.status_code = 201 if stored else 200
    return saved


@owner_router.get("/skills")
def get_skills(conn: Conn) -> dict:
    """Every skill at its latest version, with `used_by`: the agents whose current definition lists it."""
    users = used_by(conn)
    return {"skills": [to_json(r) | {"used_by": users.get(r["skill_id"], [])} for r in list_skills(conn)]}


@owner_router.get("/skills/{skill_id}")
def get_skill(conn: Conn, skill_id: int, version: int | None = None) -> dict:
    """The skill at its latest version, or at `version`: its files (path, size, sha256), every version, newest first, and
    `used_by`."""
    row = get(conn, skill_id, version)
    return to_json(row) | {"files": files(conn, row["version_id"]), "versions": versions(conn, skill_id),
                           "used_by": used_by(conn).get(skill_id, [])}


@owner_router.get("/skills/{skill_id}/versions/{version}/files/{path:path}")
def get_file(conn: Conn, skill_id: int, version: int, path: str) -> dict:
    return file_text(conn, skill_id, version, path)


@owner_router.get("/skills/{skill_id}/versions/{version}/diff")
def get_diff(conn: Conn, skill_id: int, version: int) -> dict:
    return {"diff": version_diff(conn, skill_id, version)}


@owner_router.delete("/skills/{skill_id}", status_code=204)
def delete_skill(conn: Conn, skill_id: int) -> Response:
    delete(conn, skill_id)
    return Response(status_code=204)
