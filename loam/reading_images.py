"""Reader images (ADR 0013): an article's images, fetched by loam when you first look at them, and served
from its own copy. The browser only ever loads `/ui/api/reading/images/<document>/<key>` (the CSP stays `img-src
'self'`); a sender's server sees loam, never your browser, address, cookies or device. It does see when an image
was first looked at: that's accepted (ADR 0013), and open-tracking pixels are dropped before anything is stored
(loam.integrations.html).

The URL is a newsletter's, so whoever wrote it chooses where loam connects. So a fetch:
- takes http(s) on ports 80 and 443 only, without userinfo, parsed once (httpx.URL) for everything below, the host in
  its ASCII (punycode) form, as httpx encodes it: what's resolved is what's asked for and what TLS checks;
- resolves the host itself and connects only to addresses that are public: `is_global`, not multicast, not NAT64
  (64:ff9b::/96), an IPv4-mapped address judged as the IPv4 it holds. Literals in any form (decimal, octal, hex,
  short) are judged by what getaddrinfo returns, never by parsing the string. Docker's names (infisical, honcho-api) and
  its resolver at 127.0.0.11 resolve to private addresses and are refused. Accepted (ADR 0013): a public address that
  is the homelab's own reaches it through the router like any site;
- connects to the vetted address (each in turn), with the real name as Host and as TLS SNI, so the certificate is
  still checked against it: a DNS answer that changes between the check and the connect changes nothing;
- follows at most 3 redirects itself, each checked the same way, on a fresh connection (no keep-alive: a pooled
  connection is keyed by address, so another name on the same CDN address would skip its certificate check); no proxy
  from the environment (trust_env=False), no cookies, no Referer, no compression;
- keeps at most MAX_BYTES, within TOTAL_S seconds in all, and only a PNG, JPEG, GIF, WebP or AVIF by its first bytes
  (never SVG, which can carry script); that's the type it's served as.

The copies are files `<data>/reading-images/<key>`, a cache shared by all documents: written to a part file and renamed,
used ones touched, the least recently used removed before the folder would pass its cap (LOAM_READING_IMAGES_MB); part
files a crash left behind go after an hour. Not backed up. What couldn't be fetched is remembered in memory (one
process): a failure (down, slow, not an image now) for a day, a refusal (address, port, scheme, size) for good. A copy
removed by another request's eviction between finding it and sending it answers 500 once; accepted.
"""

import asyncio
import ipaddress
import math
import os
import re
import secrets
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from loam.integrations import core

MAX_BYTES = 10 * 1024 * 1024
TOTAL_S = 15.0  # one fetch, redirects and all
READ_S = 10.0
CONCURRENT = 4
REDIRECTS = 3
RETRY_FAILED_S = 86_400
PART_STALE_S = 3_600
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# A Content-Type said back in a refusal only when it's a plain type/subtype: the header is the server's, and a refusal
# reaches an agent (a Desk editor's 422) in loam's own words.
_MIME = re.compile(r"[a-z0-9.+-]{1,64}/[a-z0-9.+-]{1,64}")
_MAGIC: tuple[tuple[Callable[[bytes], bool], str], ...] = (
    (lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"), "image/png"),
    (lambda b: b.startswith(b"\xff\xd8\xff"), "image/jpeg"),
    (lambda b: b[:6] in (b"GIF87a", b"GIF89a"), "image/gif"),
    (lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP", "image/webp"),
    (lambda b: b[4:8] == b"ftyp" and b[8:12] in (b"avif", b"avis"), "image/avif"),
)

IMAGE_ACCEPT = "image/avif,image/webp,image/png,image/jpeg,image/gif"
USER_AGENT = "loam/1 (+reader)"
Resolve = Callable[[str, int], Awaitable[list[str]]]


class Refused(Exception):
    """Never fetched, and never will be: not an address, port or type loam fetches."""


class Failed(Exception):
    """Couldn't be fetched now (down, slow, 404): an image is tried again after a day. `retry_after`: the seconds a
    429 or 503 asked to wait, when it said (a feed waits that long, loam.reader_feeds)."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def folder(db_path: str) -> Path:
    """Where the copies are: next to the database (Images.folder, and the outbox's, which has no Images: remove)."""
    return Path(db_path).resolve().parent / "reading-images"


def remove(where: Path, keys: list[str]) -> None:
    """These copies go: their document was deleted. One asked for again is fetched again."""
    for key in keys:
        (where / key).unlink(missing_ok=True)


def image_type(head: bytes) -> str | None:
    """The image type its first bytes say, or None: what loam serves it as, whatever the sender's server claimed."""
    return next((kind for test, kind in _MAGIC if test(head)), None)


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not (isinstance(ip, ipaddress.IPv6Address) and ip in _NAT64)


async def system_resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def _checked(url: httpx.URL, ports: tuple[int, ...] | None = (80, 443)) -> tuple[str, int]:
    """(host, port) to fetch from, the host as httpx encodes it (ASCII, IDNA 2008): never the Unicode form, which the
    system resolver would encode differently (IDNA 2003: straße → strasse, another domain). `ports`: those taken, None
    for any (a target of yours, loam.targets: Home Assistant listens on 8123)."""
    try:
        host = url.raw_host.decode("ascii")  # encoding a name may fail here, late: IDNAError is a ValueError
        port = url.port or (443 if url.scheme == "https" else 80)
    except (httpx.InvalidURL, ValueError):
        raise Refused("not an address loam fetches") from None
    if url.scheme not in ("http", "https") or not host or url.userinfo:
        raise Refused("not an http(s) address loam fetches")
    if ports is not None and port not in ports:
        raise Refused(f"port {port}")
    return host, port


@dataclass(frozen=True)
class Page:
    """What a public fetch got: the address it ended at (after redirects), the status (200, or 304 for a conditional GET
    that changed nothing: no body), the response's headers and its bytes."""

    url: str
    status: int
    headers: httpx.Headers
    body: bytes


async def fetch_public(url: str, *, accept: str, max_bytes: int, headers: dict[str, str] | None = None, total_s: float | None = None,
                       types: tuple[str, ...] = (), transport: httpx.AsyncBaseTransport | None = None, resolve: Resolve = system_resolve) -> Page:
    """GET a URL someone else wrote, by the rules in the module docstring: an image's (Images), a saved page's or a
    feed's. `headers` may add a conditional GET's If-None-Match / If-Modified-Since: a 304 comes back as a Page
    with no body. `types`: the Content-Types taken, checked before the body is read (a page, not a podcast's audio).
    Refused (never, by the rules) or Failed (not now) otherwise; at most `total_s` in all."""
    try:
        target = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):  # IDNAError is a UnicodeError, a ValueError
        raise Refused("not a URL") from None
    limit = total_s or TOTAL_S
    try:
        async with asyncio.timeout(limit):
            async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(READ_S),
                                         limits=httpx.Limits(max_keepalive_connections=0)) as client:
                for _ in range(REDIRECTS + 1):
                    got = await _once(client, target, resolve, accept, max_bytes, headers or {}, types)
                    if isinstance(got, Page):
                        return got
                    try:
                        target = target.join(got)  # checked like the first on the next turn
                    except (httpx.InvalidURL, ValueError):
                        raise Refused("a redirect to no address loam can read") from None
    except TimeoutError:
        raise Failed(f"it took longer than {limit:g} s") from None
    except httpx.HTTPError as exc:  # a read timeout, a connection the server broke off: not now
        raise Failed(exc.__class__.__name__.replace("Error", " error").lower().strip()) from None
    raise Failed("too many redirects")


ONE_CLICK = b"List-Unsubscribe=One-Click"  # RFC 8058's body, the same for every sender
ANSWER_BYTES = 64 * 1024  # of a One-Click answer: read only to finish the request, never kept


async def post_one_click(url: str, *, transport: httpx.AsyncBaseTransport | None = None, resolve: Resolve = system_resolve) -> int:
    """Unsubscribe by RFC 8058: POST `List-Unsubscribe=One-Click` to a newsletter's https address, by the rules
    a fetch follows (the module docstring, through `_pinned`: a public address as resolved, pinned, the real name as Host
    and SNI, no cookies, no proxy, TOTAL_S in all), with the RFC's own: https only, nothing of yours sent, no redirect
    followed (a sender that answers with one wants a page opened). Its 2xx status; Refused or Failed otherwise."""
    try:
        target = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        raise Refused("not a URL") from None
    if target.scheme != "https":
        raise Refused("One-Click needs an https address")
    try:
        async with asyncio.timeout(TOTAL_S):
            async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(READ_S),
                                         limits=httpx.Limits(max_keepalive_connections=0)) as client:
                headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept-Encoding": "identity"}
                async with _pinned(client, target, resolve, "POST", headers, ONE_CLICK) as res:
                    read = 0
                    async for chunk in res.aiter_bytes():  # read only to finish the request, never kept
                        read += len(chunk)
                        if read > ANSWER_BYTES:
                            break
                    if 200 <= res.status_code < 300:
                        return res.status_code
                    if 300 <= res.status_code < 400:
                        raise Failed("the sender answered with a page to open")
                    raise Failed(f"HTTP {res.status_code}")
    except TimeoutError:
        raise Failed(f"it took longer than {TOTAL_S:g} s") from None
    except httpx.HTTPError as exc:
        raise Failed(exc.__class__.__name__.replace("Error", " error").lower().strip()) from None


def _not_public(address: str) -> str | None:
    return None if public(address) else "not a public address"


@asynccontextmanager
async def _pinned(client: httpx.AsyncClient, url: httpx.URL, resolve: Resolve, method: str, headers: dict[str, str],
                  content: bytes | None = None, *, refuse: Callable[[str], str | None] = _not_public,
                  ports: tuple[int, ...] | None = (80, 443)) -> AsyncIterator[httpx.Response]:
    """The one way loam reaches an address someone else wrote (the module docstring): the URL checked (`_checked`), its
    host resolved by loam and every address public, then each address in turn, pinned, with the real name as Host and as
    TLS SNI (so the certificate is checked against it), until one connects: its response, streaming. `headers` add to
    Host and User-Agent, never replace them. Refused, or Failed when none connects. `refuse` says why an address isn't
    one loam calls, or None, and `ports` which ports it takes: a target's own rules (loam.targets), every address still
    checked before any is connected to."""
    host, port = _checked(url, ports)
    try:
        addresses = await resolve(host, port)
    except OSError:
        raise Failed("the name doesn't resolve") from None
    why = next((w for a in addresses if (w := refuse(a))), None) if addresses else "not a public address"
    if why:
        raise Refused(why)
    sent = headers | {"Host": host if port in (80, 443) else f"{host}:{port}", "User-Agent": USER_AGENT}
    extensions = {"sni_hostname": host} if url.scheme == "https" else {}
    error: Exception | None = None
    async with AsyncExitStack() as stack:
        for address in addresses:  # each in turn: an AAAA first is no good without an IPv6 route
            try:
                res = await stack.enter_async_context(client.stream(method, url.copy_with(host=address, port=port), headers=sent, content=content,
                                                                    extensions=extensions))
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                error = exc
                continue
            yield res
            return
    # Its kind only: a connect error's text can carry the server's (a TLS certificate's names), and a failure reaches an
    # agent in loam's own words.
    raise Failed(f"couldn't connect ({error.__class__.__name__})")


async def _once(client: httpx.AsyncClient, url: httpx.URL, resolve: Resolve, accept: str, max_bytes: int, extra: dict[str, str],
                types: tuple[str, ...] = ()) -> Page | str:
    """One request: what it got, or where it redirects to."""
    async with _pinned(client, url, resolve, "GET", extra | {"Accept": accept, "Accept-Encoding": "identity"}) as res:
        if res.status_code in (301, 302, 303, 307, 308) and res.headers.get("location"):
            return res.headers["location"]
        if res.status_code == 304:
            return Page(str(url), 304, res.headers, b"")
        if res.status_code != 200:
            wait = res.headers.get("retry-after") if res.status_code in (429, 503) else None
            raise Failed(f"HTTP {res.status_code}", core.retry_after(wait))
        kind = res.headers.get("content-type", "").split(";")[0].strip().lower()
        if types and kind not in types:
            said = kind if _MIME.fullmatch(kind) else "another type" if kind else "no type"
            raise Refused(f"it isn't a web page ({said}); loam reads HTML pages only")
        body = bytearray()
        async for chunk in res.aiter_bytes():  # decoded: the cap holds even if it compresses anyway
            body += chunk
            if len(body) > max_bytes:
                raise Refused(f"larger than {max_bytes // (1024 * 1024)} MB")
        return Page(str(url), 200, res.headers, bytes(body))


@dataclass
class Images:
    """The cache and the fetcher, one per process (app.state.reading_images). `transport` and `resolve` are the
    tests' fakes."""

    folder: Path
    cap_bytes: int
    transport: httpx.AsyncBaseTransport | None = None
    resolve: Resolve = system_resolve
    _skip: dict[str, float] = field(default_factory=dict)  # key → monotonic time to try again; inf: never
    _gate: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(CONCURRENT))

    def path(self, key: str) -> Path:
        return self.folder / key

    def cached(self, key: str) -> tuple[Path, str] | None:
        """The copy and its type, touched as just used; None when there's none."""
        p = self.path(key)
        try:
            with p.open("rb") as f:
                kind = image_type(f.read(12))
            os.utime(p)
        except OSError:
            return None
        return (p, kind) if kind else None

    async def get(self, key: str, url: str) -> tuple[Path, str] | None:
        """The image, from the cache or fetched now; None when it can't be had (refused, or failed recently)."""
        if (found := self.cached(key)) is not None:
            return found
        if self._skip.get(key, 0) > time.monotonic():
            return None
        try:
            async with self._gate:
                body = await self.fetch(url)
            return self.keep(key, body)
        except (Refused, httpx.InvalidURL, ValueError):  # a URL httpx can't read, wherever it shows: never fetched
            self._skip[key] = math.inf
        except (Failed, TimeoutError, httpx.HTTPError, OSError):
            self._skip[key] = time.monotonic() + RETRY_FAILED_S
        return None

    async def fetch(self, url: str) -> bytes:
        """The image's bytes, by the rules above. Refused or Failed otherwise."""
        page = await fetch_public(url, accept=IMAGE_ACCEPT, max_bytes=MAX_BYTES, transport=self.transport, resolve=self.resolve)
        if image_type(page.body[:12]) is None:  # a CDN's challenge page today may be the image tomorrow
            raise Failed("not a PNG, JPEG, GIF, WebP or AVIF image")
        return page.body

    def keep(self, key: str, body: bytes) -> tuple[Path, str] | None:
        """A copy of these bytes under `key`: a fetched image, or a vault's a share link keeps (loam.share). OSError
        when it can't be written, leaving nothing behind."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self._make_room(len(body))
        part = self.folder / f".part-{key}-{secrets.token_hex(4)}"
        try:
            part.write_bytes(body)
            os.replace(part, self.path(key))
        except OSError:  # a full disk, shared with the database: give up on this one, leave nothing behind
            part.unlink(missing_ok=True)
            raise
        return self.cached(key)

    def _make_room(self, needed: int) -> None:
        """Remove the least recently used copies until `needed` more bytes fit under the cap."""
        files = []
        stale = time.time() - PART_STALE_S
        for entry in os.scandir(self.folder):
            if not entry.is_file():
                continue
            st = entry.stat()
            if entry.name.startswith(".part-"):
                if st.st_mtime < stale:  # left by a crash between writing and renaming
                    Path(entry.path).unlink(missing_ok=True)
                continue
            files.append((st.st_mtime, st.st_size, entry.path))
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total + needed <= self.cap_bytes:
                break
            Path(path).unlink(missing_ok=True)
            total -= size
