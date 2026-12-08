"""Runtime settings, read once from the environment, and the timezone Settings stores (ADR 0059)."""

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import available_timezones

# Where loam's source is (AGPL-3.0 §13: a network service offers its users its source). A fork that changes the code sets
# LOAM_SOURCE_URL to its own repository.
SOURCE_URL = "https://github.com/adaptivespace/loam"
# How loam serves its site (LOAM_HTTPS, loam.serve): off, uvicorn alone; internal or auto, Caddy in front.
HTTPS_MODES = ("off", "internal", "auto")


@dataclass
class StoredZone:
    """The zone Settings → Appearance → Timezone stored (loam.instance.timezone), held for the process: create_app and the CLI read
    it as they start, and saving one sets it, so every reader of Settings.timezone has it at once, with no restart."""
    name: str | None = None


@dataclass(frozen=True)
class Settings:
    db_path: str = "/data/loam.db"
    env_timezone: str | None = None  # LOAM_TIMEZONE: when set, loam's zone, which Settings → Appearance → Timezone can't change
    # One per process, shared by every copy (dataclasses.replace keeps it): see `timezone`
    stored_timezone: StoredZone = field(default_factory=StoredZone, compare=False)
    public_url: str | None = None  # where you reach loam, e.g. https://loam.example.com: links that leave loam point here
    https: str = "off"  # LOAM_HTTPS, the mode loam.serve started the container in: Settings → Setup shows it
    totp_key: str | None = field(default=None, repr=False)  # never printed in tracebacks or logs
    static_dir: Path | None = None
    trusted_proxy: str | None = None  # host whose forwarded-for headers are believed; None trusts nobody
    cloudflare: bool = False  # Cloudflare sits in front of that proxy (LOAM_TRUSTED_PROXY's ",cloudflare"): see _trusted_proxy
    scheduler: bool = True  # the background sync loop; tests drive the scheduler by hand
    # Infisical machine identity, read-only on one folder (docs/OPERATIONS.md D1). Unset: env fallback only.
    infisical_url: str | None = None
    infisical_client_id: str | None = field(default=None, repr=False)
    infisical_client_secret: str | None = field(default=None, repr=False)
    infisical_project_id: str | None = None
    infisical_env: str = "prod"
    infisical_path: str = "/loam/integrations"
    reading_images_mb: int = 1024  # the Reader's cache of article images, next to the database
    user_md_chars: int = 1375  # USER.md's limit (loam.user_md): Hermes Agent's own, about 500 tokens
    source_url: str = SOURCE_URL  # the repository of the code this runs (LOAM_SOURCE_URL)
    revision: str | None = None  # the commit (or release tag) the image was built from: the Dockerfile's LOAM_REVISION
    # The runtimes the agent runner has (ADR 0045): runs of agents on any other are refused. None: unknown, none is.
    runner_runtimes: frozenset[str] | None = None
    # Where loam backs itself up (loam.backups): the folder as loam sees it, /backups in its container, where
    # compose.yml mounts LOAM_BACKUP_DIR (LOAM_BACKUP_MOUNT for a loam outside one: `make dev`, the e2e servers); and
    # LOAM_BACKUP_DIR itself, the folder on the computer loam runs on, for Settings to name (None: its environment doesn't say).
    backup_dir: Path = Path("/backups")
    backup_host: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        static = os.environ.get("LOAM_STATIC")
        env = os.environ.get
        proxy, cloudflare = _trusted_proxy(env("LOAM_TRUSTED_PROXY"))
        return cls(
            db_path=env("LOAM_DB", cls.db_path),
            env_timezone=_timezone(env("LOAM_TIMEZONE")),
            public_url=address(env("LOAM_PUBLIC_URL")),
            https=https_mode(env("LOAM_HTTPS")),
            totp_key=env("LOAM_TOTP_KEY") or None,
            static_dir=Path(static) if static else None,
            trusted_proxy=proxy,
            cloudflare=cloudflare,
            scheduler=env("LOAM_SCHEDULER", "1") not in ("0", "false", "no"),
            infisical_url=(env("INFISICAL_URL") or "").rstrip("/") or None,
            infisical_client_id=env("INFISICAL_CLIENT_ID") or None,
            infisical_client_secret=env("INFISICAL_CLIENT_SECRET") or None,
            infisical_project_id=env("INFISICAL_PROJECT_ID") or None,
            infisical_env=env("INFISICAL_ENV", cls.infisical_env),
            infisical_path=env("INFISICAL_PATH", cls.infisical_path),
            reading_images_mb=int(env("LOAM_READING_IMAGES_MB", cls.reading_images_mb)),
            user_md_chars=_user_md_chars(env("LOAM_USER_MD_CHARS")),
            source_url=_source_url(env("LOAM_SOURCE_URL")),
            revision=_revision(env("LOAM_REVISION")),
            runner_runtimes=_runtimes(env("LOAM_RUNNER_RUNTIMES")),
            backup_dir=Path(env("LOAM_BACKUP_MOUNT") or cls.backup_dir),
            backup_host=env("LOAM_BACKUP_DIR") or None,
        )

    @property
    def timezone(self) -> str:
        """loam's clock ("today", a task's time, the nightly jobs): LOAM_TIMEZONE, else the zone Settings → Appearance → Timezone
        stored, else UTC. Never TZ: compose hands the container .env's, and before an earlier change LOAM_TIMEZONE always came first.
        Read at each use, never kept: a zone saved in Settings is everyone's at once."""
        return self.env_timezone or self.stored_timezone.name or "UTC"

    @property
    def source(self) -> str:
        """The source of the version running: the repository at its commit or tag, or the repository alone when the build
        didn't say which (a checkout run with `make dev`, an image built without the scripts' LOAM_REVISION)."""
        # staff-engineer: <repository>/tree/<ref> is GitHub's form (GitLab and Codeberg answer it too). A forge without it
        # would need LOAM_SOURCE_URL as a template with the ref in it; no fork needs that yet.
        return f"{self.source_url}/tree/{self.revision}" if self.revision else self.source_url

    @property
    def infisical_configured(self) -> bool:
        return bool(self.infisical_url and self.infisical_client_id and self.infisical_client_secret and self.infisical_project_id)


def _timezone(loam: str | None) -> str | None:
    """LOAM_TIMEZONE, when set: loam's zone over any Settings stores, so an instance that sets it keeps it. Not
    the host's own: a container doesn't see it. The installer no longer sets it: the first run's About you suggests the
    browser's zone, which Settings stores (ADR 0060). One that isn't a zone (`zone`'s check, as Settings') stops the start."""
    if not loam:
        return None
    try:
        return zone(loam)
    except ValueError:
        raise ValueError(f"LOAM_TIMEZONE={loam!r} isn't a timezone; use one like Europe/Berlin") from None


def https_mode(mode: str | None) -> str:
    """LOAM_HTTPS, `off` when unset (compose's default). One that isn't a mode stops the start, as loam.serve does."""
    if (mode := mode or "off") not in HTTPS_MODES:
        raise ValueError(f"LOAM_HTTPS={mode!r} isn't one of {', '.join(HTTPS_MODES)}")
    return mode


def _trusted_proxy(value: str | None) -> tuple[str | None, bool]:
    """LOAM_TRUSTED_PROXY: the proxy whose forwarded headers loam believes, e.g. traefik.edge, and whether Cloudflare sits
    in front of it, as `traefik.edge,cloudflare`. Only then is Cloudflare's CF-Connecting-IP the client's address
    (loam.auth.client_ip): any other proxy passes on a CF-Connecting-IP a client sent itself. Anything else after a comma
    stops the start."""
    host, comma, rest = (value or "").partition(",")
    if (comma and (rest != "cloudflare" or not host)) or host == "cloudflare":  # Cloudflare isn't the proxy loam sees
        raise ValueError(f"LOAM_TRUSTED_PROXY={value!r} isn't your proxy's address, with ,cloudflare after it when "
                         "Cloudflare sits in front of that proxy: e.g. traefik.edge or traefik.edge,cloudflare")
    return host or None, bool(comma)


def zone(name: str) -> str:
    """`name` when it's a timezone loam knows: in zoneinfo's list, in its case. Else ValueError in plain words."""
    if name not in available_timezones() - {"localtime"}:  # localtime: the machine's own file, not a zone's name
        raise ValueError(f"“{name}” isn't a timezone loam knows: use a name like Europe/Berlin, America/New_York or UTC")
    return name


def _user_md_chars(value: str | None) -> int:
    """USER.md's limit: at least 1, or the start stops (a limit of 0 would refuse every write, silently)."""
    chars = int(value) if value else Settings.user_md_chars
    if chars < 1:
        raise ValueError(f"LOAM_USER_MD_CHARS={value!r}: USER.md's limit is 1 character or more (1375 by default)")
    return chars


def _source_url(url: str | None) -> str:
    """LOAM_SOURCE_URL, else loam's own repository. An http(s) address with a path and nothing else: it is a link every
    user is shown, so nothing that could be a script, carry a password or break out of the href stops the start."""
    if not url:
        return SOURCE_URL
    try:
        parts = urlsplit(url.strip().rstrip("/"))
        ok = (parts.scheme in ("http", "https") and _host(parts) and parts.username is None and parts.password is None
              and not (parts.query or parts.fragment) and re.fullmatch(r"[\w./~-]*", parts.path) is not None)
    except ValueError:
        ok = False
    if not ok:
        raise ValueError(f"LOAM_SOURCE_URL={url!r} isn't a repository's address like {SOURCE_URL}")
    return parts.geturl()


def _revision(value: str | None) -> str | None:
    """The build's commit or tag (git's characters: no space, slash or quote), else None. A malformed one stops the start
    rather than link to nowhere."""
    if not value:
        return None
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,63}", value):
        raise ValueError(f"LOAM_REVISION={value!r} isn't a commit or a tag")
    return value


def _runtimes(value: str | None) -> frozenset[str] | None:
    """LOAM_RUNNER_RUNTIMES: the runtimes the runner image has, separated by spaces, as its label loam.runtimes says
    (the scripts pass it on: scripts/lib.sh built_runtimes). None when it's empty: loam doesn't know, and refuses no agent
    for it, as before. A name that isn't one (a comma included) stops the start."""
    names = frozenset((value or "").split())
    if any(not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", n) for n in names):
        raise ValueError(f"LOAM_RUNNER_RUNTIMES={value!r} isn't a list of runtimes like 'claude-code codex opencode'")
    return names or None


HOST = re.compile(r"[\w.-]+")  # a DNS name (an IDN or a Docker name with "_" too) or an IPv4 address: no quote, space or bracket


def _host(parts) -> bool:
    """A port, if any, is a number in range, and the host a name or IPv4 (`HOST`) or a bracketed IPv6 literal: nothing
    that could break out of an href or a URL. Raises ValueError for a port or IPv6 literal that isn't one."""
    parts.port  # urlsplit checks the port only when it is read: out of range or not a number raises
    if parts.netloc.rpartition("@")[2].startswith("["):
        ipaddress.IPv6Address(parts.hostname or "")
        return True
    return bool(HOST.fullmatch(parts.hostname or ""))


def address(url: str | None, name: str = "LOAM_PUBLIC_URL") -> str | None:
    """Scheme and host (and port) only: loam's links assume it sits at the root, and an address goes out in mail.
    `name`: what holds it, for the error (the environment's, or the briefing's configuration's, which you edit)."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip().rstrip("/"))  # raises for a bracketed host that isn't IPv6
        ok = (parts.scheme in ("http", "https") and _host(parts) and parts.username is None and parts.password is None
              and not (parts.path or parts.query or parts.fragment))
    except ValueError:
        ok = False
    if not ok:
        raise ValueError(f"{name}={url!r} isn't an address like https://loam.example.com (no path, no user)")
    return parts.geturl()
