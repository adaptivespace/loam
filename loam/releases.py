"""Settings → About: whether a newer release of loam is out (ADR 0069).

- **Who asks:** a release install only (Settings.revision a version, YYYY.MM.N) whose LOAM_SOURCE_URL is a repository on
  github.com. A checkout (a commit, or no revision) asks nothing: it follows `main`, and `make deploy` updates it.
- **When:** once a day, from the scheduler, while the check is on (Settings → About; on by default): due once a day has
  passed since the last check, whether that one worked or not. So a new install asks at its first tick, and a restart
  asks nothing more.
- **What:** `GET api.github.com/repos/<owner>/<name>/releases/latest`, unauthenticated, then the release's `actions.txt`
  from github.com when it has one. Each with a short timeout and a size cap (core.HttpClient); no secret is ever sent.
- **What's trusted:** nothing GitHub says as markup or as an address. A version must match VERSION; the link to a
  release is made here, from LOAM_SOURCE_URL and that version; the steps are plain text the web shows as text.
- **actions.txt** (the release workflow's, docs/RELEASING.md): blocks separated by an empty line, newest version first;
  a block's first line is its version, each line after it one step to do by hand. The newest release's holds every
  earlier release's blocks, so its file alone covers any jump. A release without one has no steps.
- **A check never raises.** One that fails keeps what the last good one found, and says what went wrong; About says
  when the check last worked. A malformed actions.txt fails it too: About must never suggest an update without the
  steps it needs.

One-click updates (ADR 0070): About's button, owner only and for a fresh 6-digit code, stores one request, the newer
version About shows; the host's watcher takes it through `docker exec` (`loam update-take`, which is its heartbeat too)
and pushes status lines back (`loam update-status`). loam only asks: it never runs the update.

Only you see it (owner_router, /ui/api): how far behind this loam is says which known flaws it still has, which no
agent needs, and none could act on it.
"""

import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from loam import auth, db
from loam.config import Settings
from loam.http import ApiError, get_db
from loam.integrations import core

log = logging.getLogger("loam")

# A release's version: scripts/release.py's VERSION, which tags it (tests/test_releases.py holds them the same). ASCII
# digits only: \d takes any script's.
VERSION = re.compile(r"(20[0-9][0-9])\.(0[1-9]|1[0-2])\.(0|[1-9][0-9]{0,3})")
# /owner/name on github.com: an account's name, and a repository's that isn't only dots (no dot segment reaches a URL)
REPOSITORY = re.compile(r"/([A-Za-z0-9][A-Za-z0-9-]{0,38})/(?!\.+$)([A-Za-z0-9._-]{1,100})")
API = "https://api.github.com"
ASSET = "actions.txt"
EVERY = timedelta(days=1)
TIMEOUT = 10.0  # seconds, each of connecting and reading: a check holds no one up, but its thread must end on its own
# staff-engineer: httpx's timeout is per operation, not the whole request, so a server that trickles bytes holds the
# check's thread until the size cap. Harmless: the scheduler runs one check at a time, and blocks nothing on it. If it
# ever matters, a deadline over the whole read (as reading_images.TOTAL_S) is the upgrade.
RELEASE_MAX = 1024 * 1024  # a release's JSON: its notes are at most 125,000 characters, its assets a few
ASSET_MAX = 64 * 1024  # actions.txt: a few lines a release
# The host's watcher runs `loam update-take` every 5 minutes (ADR 0070): fresh while it ran in the last 11, so one missed
# run keeps the button and two take it away.
FRESH = timedelta(minutes=11)
# A request is handed out for an hour after the click, never later (a watcher back from a sleeping Mac, a restored
# backup); and for an hour after the watcher took one, About shows it running, not the button.
ASKED_FOR = timedelta(hours=1)
STATUS_MAX = 300  # characters of a status line: update.sh's are a short sentence and a path


def version(text: object) -> tuple[int, int, int] | None:
    """A version's (year, month, n), compared as numbers (2026.11.10 is after 2026.11.9); None for anything else."""
    m = VERSION.fullmatch(text) if isinstance(text, str) else None
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def repository(source_url: str) -> str | None:
    """owner/name when LOAM_SOURCE_URL is a repository on github.com, else None: loam asks no other forge."""
    parts = urlsplit(source_url)
    m = REPOSITORY.fullmatch(parts.path.removesuffix(".git"))
    return f"{m[1]}/{m[2]}" if m and parts.scheme in ("http", "https") and parts.netloc.lower() == "github.com" else None


def checks(settings: Settings) -> bool:
    """Whether this loam can check: a release install of a repository on github.com."""
    return version(settings.revision) is not None and repository(settings.source_url) is not None


def parse(text: str) -> list[tuple[str, list[str]]]:
    """actions.txt's blocks, newest first: (version, its steps). ValueError, in words, when it isn't in that form.
    Lenient on spaces, line ends and extra empty lines; strict on versions and their order."""
    blocks: list[list[str]] = [[]]
    for line in text.splitlines():
        if line.strip():
            blocks[-1].append(line.strip())
        elif blocks[-1]:
            blocks.append([])
    found: list[tuple[str, list[str]]] = []
    for first, *steps in (b for b in blocks if b):
        if (v := version(first)) is None:
            raise ValueError(f"github.com: {ASSET} has a block that doesn't start with a version")
        if any(version(step) for step in steps):  # two blocks run together: the second's steps would read as the first's
            raise ValueError(f"github.com: {ASSET} has a version among a block's steps: an empty line is missing before it")
        if found and v >= version(found[-1][0]):
            raise ValueError(f"github.com: {ASSET} doesn't list its versions newest first, each once")
        found.append((first, steps))
    return found


def between(blocks: list[tuple[str, list[str]]], running: str, latest: str) -> list[dict]:
    """The steps of each version after `running`, up to `latest`, oldest first: the order they're done in."""
    return [{"version": v, "steps": steps} for v, steps in reversed(blocks) if version(running) < version(v) <= version(latest)]


# --- the check, from the scheduler ------------------------------------------------------------------------------------


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _row(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT enabled, checked_at, error, ok_at, latest, actions FROM release_check WHERE id = 1").fetchone()


def due(conn: sqlite3.Connection, settings: Settings, now: datetime) -> bool:
    """On, able to check, and a day since the last check, or none yet. A last check a day ahead of the clock (one that
    ran fast, then was set back) counts as a day ago: the check never stops for good."""
    if not checks(settings):
        return False
    row = _row(conn)
    return bool(row["enabled"]) and (row["checked_at"] is None or abs(now - datetime.fromisoformat(row["checked_at"])) >= EVERY)


def _from_github(res, host: str, *, downloads: bool = False) -> None:
    """ValueError unless the answer came, after any redirect, over https from `host`, or, for a download, from github.com or
    GitHub's download hosts (*.githubusercontent.com).

    staff-engineer: this stops loam trusting what a redirect off GitHub answers, but the hop's bodiless GET has been sent
    by then (core.HttpClient follows redirects itself). Refusing the hop itself would need a redirect-host predicate in
    core.HttpClient; not worth it now, for one unauthenticated GET that carries nothing of yours."""
    url = res.request.url
    ok = url.host == host or (downloads and (url.host == "github.com" or url.host.endswith(".githubusercontent.com")))
    if url.scheme != "https" or not ok:
        raise ValueError(f"{host}: redirected off GitHub")


def _ask(http: core.HttpClient, repo: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """The latest release's version and its actions.txt's blocks. ValueError or core's errors, in words naming a host."""
    res = http.request("GET", f"{API}/repos/{repo}/releases/latest", timeout=TIMEOUT, limit=RELEASE_MAX, own=(403, 429),
                       headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    _from_github(res, "api.github.com")
    if res.status_code in (403, 429):  # unauthenticated, GitHub allows an address 60 requests an hour
        raise ValueError(f"api.github.com: GitHub's rate limit for this computer's address was reached (HTTP {res.status_code});"
                         " loam tries again tomorrow")
    if res.status_code == 404:  # a release install of a repository with none: LOAM_SOURCE_URL names another
        raise ValueError(f"api.github.com: GitHub has no release of {repo}: check LOAM_SOURCE_URL names this loam's repository")
    if res.status_code != 200:
        raise ValueError(f"api.github.com: HTTP {res.status_code}")
    try:
        release = res.json()
    except ValueError:
        raise ValueError("api.github.com: an answer loam can't read") from None
    tag = release.get("tag_name") if isinstance(release, dict) else None
    if version(tag) is None:
        raise ValueError("api.github.com: the latest release's tag isn't a version")
    assets = release.get("assets")
    if not (isinstance(assets, list) and any(isinstance(a, dict) and a.get("name") == ASSET for a in assets)):
        return tag, []
    # Its address made here, never the asset's URL GitHub sent: github.com answers it with a redirect to its download host
    res = http.request("GET", f"https://github.com/{repo}/releases/download/{tag}/{ASSET}", timeout=TIMEOUT, limit=ASSET_MAX)
    _from_github(res, "github.com", downloads=True)
    if res.status_code != 200:
        raise ValueError(f"github.com: {ASSET} of {tag}: HTTP {res.status_code}")
    try:
        return tag, parse(res.content.decode("utf-8"))
    except UnicodeDecodeError:
        raise ValueError(f"github.com: {ASSET} of {tag} isn't text") from None


def check(conn: sqlite3.Connection, settings: Settings, now: datetime, http: core.HttpClient) -> None:
    """Ask GitHub, and keep what it said, or what went wrong beside what the last good check found. Never raises."""
    error = None
    try:
        if (repo := repository(settings.source_url)) is None:  # `due` never lets it get here: never a request to a made-up path
            raise ValueError("LOAM_SOURCE_URL isn't a repository on github.com, so loam doesn't check")
        latest, blocks = _ask(http, repo)
    except (core.IntegrationError, ValueError) as exc:  # both name a host only, never more than GitHub's status
        error = str(exc)
    except Exception:  # noqa: BLE001: kept and shown, and tried again tomorrow
        log.exception("Release check")
        error = "loam couldn't check: its log says why"
    with db.write(conn):
        if error:
            conn.execute("UPDATE release_check SET checked_at = ?, error = ? WHERE id = 1", (_iso(now), error))
        else:
            conn.execute("UPDATE release_check SET checked_at = ?, error = NULL, ok_at = ?, latest = ?, actions = ? WHERE id = 1",
                         (_iso(now), _iso(now), latest, json.dumps(blocks)))
    if error:
        log.warning("Release check: %s", error)


# --- Settings → About ---------------------------------------------------------------------------------------------------

owner_router = APIRouter()


class ReleaseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check: bool


def release_json(conn: sqlite3.Connection, settings: Settings) -> dict:
    """What About says of updates. `release`: a release install (else a checkout, which follows main); `repository`:
    owner/name on github.com, None when LOAM_SOURCE_URL is elsewhere (no check); `check`: whether it's on; the last
    check (`checked_at`, `error`, None when it worked) and the last that worked (`ok_at`); `newer`, while the check is on
    and found one: its version, its release page and the steps of each version since this one's. `update` (ADR 0070):
    `running` for an hour after the watcher took a request; `one_click` when the newer one needs no step by hand, the
    host's watcher looked in the last 11 minutes and no update runs; the request waiting for it (`asked`, `asked_at`),
    and the last status line it pushed (`status`, `status_at`)."""
    row, repo, up = _row(conn), repository(settings.source_url), _update(conn)
    release = version(settings.revision) is not None
    newer = None
    if release and repo and row["enabled"] and version(row["latest"]) and version(row["latest"]) > version(settings.revision):
        newer = {"version": row["latest"], "url": f"https://github.com/{repo}/releases/tag/{row['latest']}",
                 "steps": between(json.loads(row["actions"]), settings.revision, row["latest"])}
    now = datetime.now(UTC)
    seen = _within(up["heartbeat_at"], now, FRESH)
    running = _within(up["taken_at"], now, ASKED_FOR)
    update = {"one_click": bool(newer and not newer["steps"] and seen and not running), "running": running,
              "asked": up["asked"], "asked_at": up["asked_at"], "status": up["status"], "status_at": up["status_at"]}
    return {"release": release, "repository": repo, "check": bool(row["enabled"]), "checked_at": row["checked_at"],
            "error": row["error"], "ok_at": row["ok_at"], "newer": newer, "update": update, "timezone": settings.timezone}


@owner_router.get("/release")
def get_release(request: Request, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict:
    return release_json(conn, request.app.state.settings)


@owner_router.put("/release")
def put_release(request: Request, body: ReleaseIn, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict:
    """The check on or off. On again a day or more after the last one: the next tick checks."""
    with db.write(conn):
        conn.execute("UPDATE release_check SET enabled = ? WHERE id = 1", (int(body.check),))
    return release_json(conn, request.app.state.settings)


# --- One-click updates (ADR 0070) --------------------------------------------------------------------------------------


def _update(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT asked, asked_at, heartbeat_at, taken_at, status, status_at FROM release_update WHERE id = 1").fetchone()


def _within(at: str | None, now: datetime, span: timedelta) -> bool:
    """`at` (ISO-8601) less than `span` before `now`, or after it by less: a clock set back ends it within `span` too."""
    return at is not None and abs(now - datetime.fromisoformat(at)) < span


class UpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Annotated[str, Field(max_length=16)]
    code: auth.Code


@owner_router.post("/release/update")
def ask_update(request: Request, body: UpdateIn, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict:
    """About's button: asks the host's watcher to install `version`, for a fresh 6-digit code. Only the newer release
    About shows, on a release install, with no step by hand between, while the watcher looks and no update runs (409
    otherwise, in words);
    it replaces any request still waiting. The code's step is claimed in the same write, so a refusal leaves it usable."""
    settings = request.app.state.settings
    step = auth.fresh_code(conn, request, body.code, "An update")
    with db.write(conn):
        about = release_json(conn, settings)
        newer = about["newer"]
        if not about["release"]:
            raise ApiError(409, "checkout", "This loam runs from a copy of the repository: make deploy updates it")
        if not (newer and newer["version"] == body.version):
            raise ApiError(409, "not_newer", f"{body.version} isn't the newer release: reload the page")
        if newer["steps"]:
            raise ApiError(409, "needs_terminal", "This update needs a terminal: do its steps by hand, then run ~/loam/update.sh")
        if about["update"]["running"]:
            raise ApiError(409, "running", "The computer loam runs on took an update in the last hour: if it failed, its log"
                           " is ~/loam/update.log there, and ~/loam/update.sh tries again")
        if not about["update"]["one_click"]:
            raise ApiError(409, "no_watcher", "The computer loam runs on hasn't looked for updates lately: run ~/loam/update.sh there")
        auth.claim_step(conn, step)
        conn.execute("UPDATE release_update SET asked = ?, asked_at = ? WHERE id = 1", (body.version, _iso(datetime.now(UTC))))
    log.warning("Update to %s asked for (ip=%s)", body.version, auth.client_ip(request))
    return release_json(conn, settings)


def take(conn: sqlite3.Connection, settings: Settings, now: datetime) -> str | None:
    """`loam update-take`, the watcher's look: the heartbeat touched and the waiting request taken, in one write, so it's
    read once, and a click meanwhile waits for the write lock and lands after it, never lost. None when none waits, when
    it was asked for an hour ago or more (ASKED_FOR), or when it isn't newer than this loam (updated by hand since):
    dropped all the same."""
    with db.write(conn):
        up = _update(conn)
        asked, running = version(up["asked"]), version(settings.revision)
        ok = bool(asked and running and asked > running and _within(up["asked_at"], now, ASKED_FOR))
        conn.execute("UPDATE release_update SET heartbeat_at = ?, asked = NULL, asked_at = NULL WHERE id = 1", (_iso(now),))
        if ok:
            conn.execute("UPDATE release_update SET taken_at = ? WHERE id = 1", (_iso(now),))
    return up["asked"] if ok else None


def set_status(conn: sqlite3.Connection, text: str, now: datetime) -> None:
    """`loam update-status`: one line, in place of the last, its control characters and runs of spaces made one space,
    cut at STATUS_MAX. ValueError when nothing is left."""
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split())[:STATUS_MAX]
    if not line:
        raise ValueError("a status needs some text")
    with db.write(conn):
        conn.execute("UPDATE release_update SET status = ?, status_at = ? WHERE id = 1", (line, _iso(now)))
