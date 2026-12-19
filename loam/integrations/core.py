"""The integration contract (ADR 0003), the HTTP client adapters use, the permission gate and the registry.

An adapter translates between a remote system and these types. It never touches the database and never
checks permissions: the engine applies PullResults, and `writer_for` is the only place that decides whether
a write may happen.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

from loam.inbox import MENTION  # the one @name rule: goals, comments, events and messages
from loam.secrets import SecretAccessor

HTTP_TIMEOUT = 30.0  # seconds, every call: a thread can't be killed, so it must end on its own
BEHIND_S = 60  # seconds to the next run of a source whose pull is `behind`
MAX_WAIT_S = 6 * 3600  # the longest a remote may make a sync wait (a 429's Retry-After): store.MAX_BACKOFF
MAX_BODY = 20 * 1024 * 1024
WINDOW_BACK_DAYS, WINDOW_AHEAD_DAYS = 60, 400  # the days before and after now that a pull covers
PERMISSIONS = ("read", "read_write")


# --- errors ---------------------------------------------------------------------------------------------------


class IntegrationError(Exception):
    """Base: the message is safe to show (adapters mention hosts, never URLs or credentials)."""


class RetryableError(IntegrationError):
    """Transient: network, timeout, 5xx, 429. The integration becomes `failing` and retries with backoff.
    `retry_after`: the seconds the remote asked to wait (a 429's Retry-After), when it said."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class Unreachable(RetryableError):
    """No answer at all: the host couldn't be reached, or didn't answer in time. A RetryableError like any other to a
    sync; told apart where loam says what went wrong in plain words (connecting from Settings → Setup)."""


class Refused(IntegrationError):
    """A write the remote refused for what it says, not for who sent it or when (a passage that isn't in the document):
    sending it again changes nothing. Answered as 422; the integration's health is untouched."""


class TooLarge(RetryableError):
    """An answer past MAX_BODY. Retryable, as it always was; a kind whose answers can't shrink by waiting (Snipd's export)
    makes it Unreadable, so it asks for attention instead of failing forever."""


class AuthError(IntegrationError):
    """Credentials refused. `needs_attention`: no retries until the config changes or you press Sync now."""


class ReadOnly(AuthError):
    """Credentials the remote takes for reading, but not for writing (a vault's token without write access): told apart
    where Settings → Setup says what went wrong in plain words."""


class ConfigError(IntegrationError):
    """The configuration can't work (missing secret, bad URL). `needs_attention`, like AuthError."""


class Unreadable(IntegrationError):
    """What was pushed can't be read (ADR 0034 §4): the page isn't one the kind takes, or its layout changed. Answered
    422 with `code`, and a line in the sync log. `attention`: loam's parser has to change (a layout it doesn't know),
    so the integration needs attention; False when only you can do something (signed out at the source): a warning."""

    def __init__(self, message: str, *, code: str = "unreadable", attention: bool = True):
        super().__init__(message)
        self.code, self.attention = code, attention


class Conflict(IntegrationError):
    """A write hit a changed remote; the remote wins (ADR 0003)."""

    def __init__(self, remote_key: str, etag: str | None, remote: "Item | None", *, gone: bool = False):
        super().__init__(f"{remote_key} {'is gone' if gone else 'changed remotely'}")
        self.remote_key, self.etag, self.remote, self.gone = remote_key, etag, remote, gone


# --- values ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    start: datetime  # UTC, inclusive
    end: datetime  # UTC, exclusive


@dataclass(frozen=True)
class SourceInfo:
    remote_id: str
    name: str
    color: str | None = None
    writable_hint: bool = False
    visible: bool = True  # whether a newly found source is synced until you change it (a mailbox: only its inbox)


@dataclass(frozen=True)
class SourceState:
    remote_id: str
    cursor: str | None = None
    http_validator: str | None = None


@dataclass(frozen=True)
class Item:
    """One thing a source brings in. Timed items carry UTC datetimes; all-day items carry dates (end exclusive)."""

    remote_key: str
    title: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    all_day: bool = False
    location: str | None = None
    url: str | None = None
    etag: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PullResult:
    items: list[Item] = field(default_factory=list)
    deleted_keys: list[str] = field(default_factory=list)  # delta kinds only
    cursor: str | None = None
    http_validator: str | None = None
    not_modified: bool = False  # the remote said nothing changed; items is empty and the store keeps everything
    # Delta kinds: these items were at the provider before loam first read the source (a first sync done over several
    # runs, a full resync). Stored and labelled like any, they wake nobody, as a source's first sync doesn't.
    history: bool = False
    # Delta kinds: a full listing of some of the source's items, by key prefix: (("doc:", keys), …). Stored items with
    # that prefix and a key not listed are deleted, behind the empty-snapshot guard. How a delta kind that can't see
    # remote deletions in its delta still learns of them, from a periodic sweep.
    keep_only: tuple[tuple[str, tuple[str, ...]], ...] = ()
    behind: bool = False  # more to fetch than one run could (a first sync): the next run comes in BEHIND_S, not at the interval
    # Items that came into conflict at the remote since the last pull (a vault's notes a merge left with markers): one
    # `conflict` row in the sync log names them, so the integration shows it needs you until you acknowledge it. What
    # was pulled is stored as usual, and the schedule goes on: the next pull is what sees them resolved.
    conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pushed:
    """What one push brought (ADR 0034 §4), in the kind's declared shape: for `document_with_highlights`, `documents`
    are loam.integrations.highlighted's Books, each a document's highlights from one page, with that page's place in
    its listing (its next page's address too, `Listing.after`). `fetch`: other addresses the pusher reads and pushes
    next (the library's books), on hosts the kind allows only."""

    documents: tuple[Any, ...] = ()
    fetch: tuple[str, ...] = ()


@dataclass(frozen=True)
class WriteOp:
    action: Literal["create", "update", "delete", "batch"]  # batch: many files in one commit (vault.Vault._batch)
    remote_key: str | None = None
    etag: str | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    stored: dict[str, Any] = field(default_factory=dict)  # the stored item's data (e.g. a CalDAV href and raw resource)


@dataclass(frozen=True)
class Written:
    remote_key: str
    etag: str | None
    item: Item | None  # None after a delete
    existed: bool = False  # nothing was written: a create found the event there already (a retry, or someone else's UID), a note already read so
    removed: tuple[str, ...] = ()  # other items the write took away at the remote (an archived document's text)
    also: tuple["Item", ...] = ()  # other items the write changed at the remote (the notes a vault's rename relinked)
    cursor: str | None = None  # where the source's cursor is now, stored with the items (a base kept in loam); None: where it was
    commit: str | None = None  # the commit a note's write made, as loam.notes.land_locked hands it to its `then`


# --- the HTTP client adapters get --------------------------------------------------------------------------------


def host_of(url: str) -> str:
    try:
        return urlsplit(url).hostname or "remote"
    except ValueError:
        return "remote"


_BODY_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})


def retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """A Retry-After header as seconds from now: delay-seconds or an HTTP date (RFC 9110 §10.2.3); None if absent or junk."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
    return max((when - (now or datetime.now(UTC))).total_seconds(), 0.0)


def wait_s(seconds: float | None) -> float | None:
    """How long a remote asked to wait, as loam waits it: at most MAX_WAIT_S, and that for anything not a number
    (infinity, NaN: a header that says "forever" is a remote that's down for now, not one to drop)."""
    if seconds is None:
        return None
    return min(max(seconds, 0.0), MAX_WAIT_S) if math.isfinite(seconds) else float(MAX_WAIT_S)


class HttpClient:
    """httpx with the contract's rules: a 30 s timeout, a 20 MB cap, and errors that name only the host
    (the URL may be the secret). Every HTTP error becomes a contract error."""

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport

    def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        """A feed fetch: like request(), and any other 4xx but 304 is retryable too (a reset feed link answers 404)."""
        res = self.request("GET", url, headers=headers)
        if res.status_code >= 400 and res.status_code != 304:
            raise RetryableError(f"{host_of(url)}: HTTP {res.status_code}")
        return res

    def request(self, method: str, url: str, *, headers: dict[str, str] | None = None, content: bytes | str | None = None,
                auth: tuple[str, str] | None = None, own: tuple[int, ...] = (), redirects: bool = True,
                timeout: float = HTTP_TIMEOUT, limit: int = MAX_BODY) -> httpx.Response:
        """Any method (PROPFIND, REPORT, PUT, DELETE…) under the same rules as get(). 401/403 → AuthError, 429 and
        5xx → RetryableError; other statuses (404, 412…) come back for the adapter to read: they mean something. So do
        401 and 403 when they're in `own`: an adapter that tells them apart (Granola: a stale token, or a refusal), and
        429, for an adapter whose remote says how long to wait in a header of its own (Mattermost's X-RateLimit-Reset).
        `redirects` False: a 3xx but 304 is a ConfigError, never followed (an adapter whose token must go to its server only).
        `timeout`: longer than the contract's, for a call that waits on the remote's LLM (`loam memory check`).
        `limit`: a body larger than this is TooLarge (MAX_BODY, the contract's, at most): refused on its Content-Length before
        any of it is read, else once that much was read."""
        host = host_of(url)
        if urlsplit(url).scheme not in ("http", "https"):
            raise ConfigError("the URL must start with http:// or https://")
        try:
            with httpx.Client(timeout=timeout, follow_redirects=redirects, transport=self._transport,
                              headers={"User-Agent": "loam/1 (+integrations)"}, auth=auth) as client:
                with client.stream(method, url, headers=headers or {}, content=content) as res:
                    if not redirects and 300 <= res.status_code < 400 and res.status_code != 304:  # a 304 is "unchanged", not elsewhere
                        raise ConfigError(f"{host}: redirected elsewhere (HTTP {res.status_code}), which loam doesn't follow: check the address")
                    if res.status_code in (401, 403) and res.status_code not in own:
                        raise AuthError(f"{host}: access refused (HTTP {res.status_code})")
                    if res.status_code == 429 and 429 not in own:
                        wait = wait_s(retry_after(res.headers.get("retry-after")))
                        raise RetryableError(f"{host}: too many requests (HTTP 429)" + (f"; try again in {wait:.0f} s" if wait else ""), wait)
                    if res.status_code >= 500:
                        raise RetryableError(f"{host}: HTTP {res.status_code}")
                    limit = min(limit, MAX_BODY)
                    said = f"{limit // (1024 * 1024)} MB" if limit % (1024 * 1024) == 0 else f"{limit:,} bytes"
                    # Early on its Content-Length only when that's the body's own size (no Content-Encoding) and there is one
                    # (not a 304's); the loop below holds the limit either way.
                    length = res.headers.get("content-length", "")
                    if res.status_code != 304 and "content-encoding" not in res.headers and length.isdigit() and int(length) > limit:
                        raise TooLarge(f"{host}: response larger than {said}")
                    body = bytearray()
                    for chunk in res.iter_bytes():
                        body += chunk
                        if len(body) > limit:
                            raise TooLarge(f"{host}: response larger than {said}")
                    kept = httpx.Headers([(k, v) for k, v in res.headers.multi_items() if k.lower() not in _BODY_HEADERS])
                    return httpx.Response(res.status_code, headers=kept, content=bytes(body), request=res.request)
        except httpx.InvalidURL:  # not an HTTPError: an address httpx can't send (a newline in an id), refused as ours
            raise ConfigError(f"{host}: an address loam can't send a request to") from None
        except httpx.TimeoutException:
            raise Unreachable(f"{host}: timed out after {timeout:.0f} s") from None
        except httpx.HTTPError as exc:
            said = exc.__class__.__name__.replace('Error', ' error').lower().strip()
            raise (Unreachable if isinstance(exc, httpx.TransportError) else RetryableError)(f"{host}: {said}") from None


@dataclass
class Ctx:
    """What an adapter gets for one call."""

    config: BaseModel
    secrets: SecretAccessor
    http: HttpClient
    now: datetime
    timezone: str
    warn: Callable[[str], None]
    workdir: Path | None = None  # a kind with files of its own (a vault's clone): its folder under /data (workdir())
    # A kind whose login loam may hold (an `access`: Granola's, an Outlook.com account's): an access token, refreshed first
    # when it's due, or when it's the one the remote just refused (the argument; None: any valid one). None for the rest.
    login: Callable[[str | None], str] | None = None
    # A kind that pulls the document-with-highlights shape (Snipd's, ADR 0036): where its documents go, the library's
    # source, each under the library's run lock (loam.integrations.highlighted.Shelf, set by engine.run_integration).
    # The adapter hands it each document as it has it, and never touches the database itself. None for the rest.
    shelf: Any = None


def workdir(db_path: str, kind: type, integration_id: int) -> Path | None:
    """The folder a kind that keeps files (`workdir = "vaults"`) keeps them in for one integration, next to the
    database: /data/vaults/<integration id>. Ids are never reused, so a deleted integration's folder is never another's."""
    folder = getattr(kind, "workdir", None)
    return Path(db_path).resolve().parent / folder / str(integration_id) if folder else None


# --- the contract ---------------------------------------------------------------------------------------------


@runtime_checkable
class Kind(Protocol):
    name: ClassVar[str]
    capabilities: ClassVar[frozenset[str]]  # {"read"} or {"read", "write"}
    item_type: ClassVar[str]
    sync_mode: ClassVar[Literal["snapshot", "delta"]]
    Config: ClassVar[type[BaseModel]]
    secret_fields: ClassVar[tuple[str, ...]]

    def discover(self, ctx: Ctx) -> list[SourceInfo]: ...
    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult: ...


@runtime_checkable
class Writable(Protocol):
    def write(self, ctx: Ctx, source: SourceState, op: WriteOp) -> Written: ...


# --- channels: kinds whose items are messages, and that send ----------------------------------------------


@dataclass(frozen=True)
class Message:
    """One message going out, exactly as the gateway decided it may: recipients as the channel addresses them.

    staff-engineer: `html` is an alternative to `body` that loam rendered itself (the daily briefing, loam.briefing),
    never an agent's: /send takes none. Email sends both; a channel without HTML (Mattermost) sends `body` alone."""

    to: tuple[str, ...]
    body: str
    subject: str | None = None
    in_reply_to: str | None = None  # the provider's id of the message this answers
    html: str | None = None


@dataclass(frozen=True)
class Sent:
    remote_key: str  # the provider's id for what went out: a Message-ID, a post id


@dataclass(frozen=True)
class Sender:
    """Who a message is from, and what the connector could prove about that. **The connector proves, the
    gateway core labels** (loam.inbound.label): `owner` only when `verified` and `address` is one of your own addresses
    on the channel, which the adapter never sees. So an adapter can't make anyone you, and can't forget a rule.

    `verified` means the connector's own check passed for exactly this address, as each connector defines it: mail,
    DMARC passing with an aligned SPF or DKIM result that loam checked itself; Mattermost, the post's server-side
    user id. Anything the sender could have written into the message (a From header, an Authentication-Results header
    from elsewhere) is never proof. Unsure: False."""

    address: str  # as the channel addresses people: an email address, a Mattermost user id
    verified: bool = False
    evidence: str = ""  # what was checked, shown beside the label: "dmarc=pass (dkim example.org)"; never a secret


@dataclass(frozen=True)
class Attachment:
    name: str
    size: int  # bytes. Names and sizes only: no attachment is stored or served


SNIPPET = 300  # characters of a message's own text kept with it; the rest is fetched on demand (Channel.fetch_body)
_LINE, _ADDRESS, _MANY = 998, 320, 100  # a header line, an address, recipients or attachments: what's kept of each
_TEXT = 1_000_000  # characters of a message's text looked at, at most
_MENTIONS, _AROUND = 20, 100  # @names kept per message, each with this many characters either side for its excerpt
# Where the sender's own text ends: a reply's attribution line ("On … wrote:", "Am … schrieb …:"; it may wrap onto a
# second line) or a forwarded or quoted original. Lines starting with ">" are quoted wherever they are.
_ATTRIBUTION = re.compile(r"^\s*(On\s.*\bwrote:|Am\s.*\bschrieb\b.*:)\s*$", re.IGNORECASE)
_ATTRIBUTION_START = re.compile(r"^\s*(On|Am)\s", re.IGNORECASE)
_ORIGINAL = re.compile(r"^\s*(-{2,}\s*(Original Message|Ursprüngliche Nachricht|Forwarded message|Weitergeleitete Nachricht)\b"
                       r"|Begin forwarded message:|Anfang der weitergeleiteten Nachricht:)", re.IGNORECASE)


def _clip(text: str | None, n: int) -> str | None:
    return None if text is None else text[:n]


def own_text(text: str) -> str:
    """The sender's own text in a message: without lines quoted with ">", and nothing from a reply's attribution line
    or a quoted or forwarded original on. So a reply quoting an old "@assistant" doesn't count as a new one.

    staff-engineer: plain-text conventions (Gmail, Apple Mail, Outlook, Thunderbird; English and German). An own line
    that itself reads "On Friday Ana wrote:" ends the own text early: a mention after it is missed, never invented.
    Outlook's header-block quotes ("From: … Sent: …" without a separator) aren't recognised; their mentions count."""
    lines = text[:_TEXT].splitlines()
    own = []
    for i, line in enumerate(lines):
        wrapped = f"{line} {lines[i + 1]}" if i + 1 < len(lines) and _ATTRIBUTION_START.match(line) else line
        if _ORIGINAL.match(line) or _ATTRIBUTION.match(line) or _ATTRIBUTION.match(wrapped):
            break
        if not line.lstrip().startswith(">"):
            own.append(line)
    return "\n".join(own).strip()


def mentions(text: str) -> list[str]:
    """Each @name in `text` (MENTION: a@b.ch is an address, not one) with up to _AROUND characters either side, as one
    line: what loam keeps so the core can tell, when it stores a message, whom it names. Not the text itself."""
    found: list[str] = []
    for m in MENTION.finditer(text):
        around = " ".join(text[max(0, m.start() - _AROUND) : m.end() + _AROUND].split())
        if around not in found:
            found.append(around)
        if len(found) == _MENTIONS:
            break
    return found


@dataclass(frozen=True)
class Inbound:
    """One message a channel brings in, as its connector reads it: what loam stores per message, so an agent
    can find it without the body. `item()` makes it the Item `pull` returns: items of a channel are messages.

    staff-engineer: one shape for mail and chat; a field a channel doesn't have stays empty (a chat post has no subject
    or cc). Provenance isn't a field: the core sets it from `sender` (Sender), the adapter can't."""

    remote_key: str  # stable within its resource: IMAP `UIDVALIDITY:UID`, a post id
    sender: Sender
    date: datetime  # aware; when it arrived as the provider recorded it (IMAP INTERNALDATE, a post's create_at)
    to: tuple[str, ...] = ()
    cc: tuple[str, ...] = ()
    subject: str | None = None
    message_id: str | None = None  # the provider's id that send's in_reply_to takes: a Message-ID, a post id
    in_reply_to: str | None = None
    conversation: str | None = None  # the thread it belongs to (the first References id, a root post id); None: its own
    text: str = ""  # its whole text, plain (a mail's text/plain part, or its HTML as text), as the connector has it at sync
    attachments: tuple[Attachment, ...] = ()
    direct: bool = True  # written to the account itself: every mail is; a chat post only in a direct message

    def item(self) -> Item:
        """What loam stores. Everything in a message is the sender's to write, so each field is cut to a size here.
        Of `text` only the snippet (the start of the sender's own text, own_text) and the @names in that own text, each
        with a little around it (mentions), are kept: whom it names is decided from those, the body isn't stored."""
        subject = _clip(self.subject, _LINE)
        own = own_text(self.text)
        return Item(self.remote_key, subject or "", starts_at=self.date, data={
            "sender": {"address": self.sender.address[:_ADDRESS], "verified": self.sender.verified is True, "evidence": self.sender.evidence[:_LINE]},
            "to": [a[:_ADDRESS] for a in self.to[:_MANY]], "cc": [a[:_ADDRESS] for a in self.cc[:_MANY]], "subject": subject,
            "message_id": _clip(self.message_id, _LINE), "in_reply_to": _clip(self.in_reply_to, _LINE),
            "conversation": _clip(self.conversation, _LINE), "snippet": " ".join((own or self.text[:_TEXT]).split())[:SNIPPET],
            "own": bool(own),  # the snippet is the sender's own text, not what they quoted or forwarded (a memory's)
            "mentions": mentions(own),
            "attachments": [{"name": a.name[:255], "size": max(int(a.size), 0)} for a in self.attachments[:_MANY]]}
            | ({} if self.direct is True else {"direct": False}))  # kept only when it isn't, so a mail's data is as it was


@runtime_checkable
class Channel(Protocol):
    """A Kind that is a channel connector: email, Mattermost. Its sources are the account's resources
    (folders, teams, channels) and its items messages (Inbound.item), synced as any delta kind is. It only translates:
    whether a message may go is decided by the gateway core (loam.gateway), the only caller of send, and who may read
    what, and what a message's provenance is, by loam.inbound, the only caller of fetch_body. Never by the adapter.

    Reading never changes anything at the provider: nothing is marked read, moved or deleted (EXAMINE and
    BODY.PEEK[]), and the contract has no operation that would."""

    channel: ClassVar[str]  # what allowlists and your own addresses are kept per: "email", "mattermost"
    read_only_by: ClassVar[Literal["provider", "loam"]]  # who holds a read-only grant to read-only: the provider too, or loam only

    def send(self, ctx: Ctx, message: Message) -> Sent: ...

    def fetch_body(self, ctx: Ctx, source: SourceState, remote_key: str) -> str | None:
        """The message's full text, plain (the core caps its length), or None when it's gone at the provider."""
        ...


def is_channel(kind: type) -> bool:
    return isinstance(getattr(kind, "channel", None), str)


def is_local(kind: type | None) -> bool:
    """A kind without a remote (`local`: the Reader's library, loam.integrations.library): loam makes its one
    integration itself, Settings neither adds nor lists it, and the scheduler never syncs it."""
    return getattr(kind, "local", False) is True


def in_sources(kind: type | None) -> bool:
    """Whether Settings → Sources adds and lists it: not a channel (an account, loam.gateway), not the library (loam
    makes it), not a kind set on a page of its own (`page`: the Reader's mailbox and feeds, the Reader's settings)."""
    return kind is not None and not is_channel(kind) and not is_local(kind) and not getattr(kind, "page", None)


# --- the declared kind (ADR 0034 §1) --------------------------------------------------------------------------

WAYS_IN = frozenset({"pull", "push", "import"})  # §4: pulled on a schedule, pushed to loam, or brought once
SIGNINS = frozenset({"secret", "held_login", "push_token"})  # §5
# §3: decided so far; a hook's entry, page, goal and call for an agent
SHAPES = frozenset({"document_with_highlights", "inbox_entry", "web_page", "goal", "hook_call"})
OPEN_SHAPES = frozenset({"hook_call"})  # a payload an agent reads whole: any JSON object, so it names no field but `key`


def ways_in(kind: type) -> frozenset[str]:
    """How its items come in: `ways_in` as declared, else pull (every kind before an earlier change)."""
    return frozenset(getattr(kind, "ways_in", None) or {"pull"})


def pulls(kind: type | None) -> bool:
    """loam pulls it on a schedule. A kind without pull is never run: not by the scheduler (store.due_integrations),
    not by Sync now, not when it's enabled."""
    return kind is not None and "pull" in ways_in(kind)


def signin(kind: type) -> str:
    """How it signs in: `signin` as declared, else a login loam holds (it has `access`: Granola's, an Outlook.com
    account's), else a secret in Infisical or .env."""
    declared = getattr(kind, "signin", None)
    return declared if declared else "held_login" if callable(getattr(kind, "access", None)) else "secret"


def shapes(kind: type) -> frozenset[str]:
    """The shapes it brings its items in (§3); none for a kind that maps its own (every kind before an earlier change)."""
    return frozenset(getattr(kind, "shapes", None) or ())


def push_model(kind: type, config: dict) -> type[BaseModel]:
    """The model a push to an integration of this kind with this config is read by: its kind's `Push`, or, for a kind
    whose integrations each choose what a push does (a hook), the model of its config's `action` (`payloads`)."""
    payloads = getattr(kind, "payloads", None)
    return payloads[kind.Config.model_validate(config).action] if payloads else kind.Push


def check_kind(kind: type) -> None:
    """The declarations every kind must get right; the contract suite asserts this for each entry in KINDS."""
    assert isinstance(kind.name, str) and kind.name
    assert kind.capabilities and kind.capabilities <= {"read", "write"} and "read" in kind.capabilities
    assert kind.sync_mode in ("snapshot", "delta")
    assert isinstance(kind.item_type, str) and kind.item_type
    assert issubclass(kind.Config, BaseModel)
    for f, p in kind.Config.model_json_schema().get("properties", {}).items():  # a choice's hint (§1): a label for each value
        values = p.get("enum") or p.get("items", {}).get("enum", ())  # one of them, or a list of them (a checkbox each)
        assert "choices" not in p or set(p["choices"]) == set(values), f"{f}: its choices label its values, each one"
        assert p.get("input") in (None, "text") and (p.get("input") != "text" or p.get("type") == "string"), f"{f}: a text hint is a string's"
    assert all(isinstance(f, str) for f in kind.secret_fields + getattr(kind, "optional_secret_fields", ()))
    ways = ways_in(kind)
    assert ways <= WAYS_IN, f"its ways in are some of {sorted(WAYS_IN)}"
    assert signin(kind) in SIGNINS, f"its sign-in is one of {sorted(SIGNINS)}"
    assert shapes(kind) <= SHAPES, f"its shapes are some of {sorted(SHAPES)}"
    assert callable(getattr(kind, "discover", None))
    if hasattr(kind, "interval_s"):  # its default schedule (§1), which Add starts from
        assert isinstance(kind.interval_s, int) and 60 <= kind.interval_s <= 86_400 and "pull" in ways, "a pulled kind's default interval, 1 min to 1 day"
    if hasattr(kind, "signin_script") or hasattr(kind, "about"):  # what Settings says of it, from the declaration (§2)
        assert isinstance(getattr(kind, "about", ""), str) and isinstance(getattr(kind, "signin_script", ""), str)
        assert not hasattr(kind, "signin_script") or (signin(kind) == "held_login" and kind.signin_script.startswith("scripts/")), \
            "a sign-in script is a held login's, one of scripts/"
    if "pull" in ways:
        assert callable(getattr(kind, "pull", None)), "a kind that pulls implements pull()"
    else:
        assert not hasattr(kind, "pull"), "a kind without pull has no pull(): nothing would call it"
    if "push" in ways:  # a push is checked against the kind's model and limit before it's read (loam.integrations.push)
        assert callable(getattr(kind, "push", None)), "a kind that takes pushes implements push(ctx, payload)"
        payloads = getattr(kind, "payloads", None)  # a model per action, else one for every push
        if payloads is not None:
            assert not hasattr(kind, "Push"), "a kind with a model per action has no one Push"
            action = kind.Config.model_json_schema().get("properties", {}).get("action", {})
            assert set(payloads) == set(action.get("enum", ())), "its config's `action` chooses one of its payloads, each of them"
            assert all(getattr(m, "shape", None) in shapes(kind) for m in payloads.values()), "each payload names a shape of its kind's"
        models = list(payloads.values()) if payloads is not None else [getattr(kind, "Push", None)]
        assert all(isinstance(m, type) and issubclass(m, BaseModel) for m in models), "a push has its model"
        assert all(m.model_config.get("extra") == ("allow" if getattr(m, "shape", None) in OPEN_SHAPES else "forbid") for m in models), \
            "a push's model forbids what it doesn't name, but one an agent reads whole"
        assert isinstance(getattr(kind, "push_limit", None), int) and 0 < kind.push_limit <= MAX_BODY, "a push has its size limit"
        if "document_with_highlights" in shapes(kind):  # the one shape whose push answers addresses to fetch next
            hosts = getattr(kind, "push_hosts", None)
            assert isinstance(hosts, frozenset) and hosts and all(isinstance(h, str) and h for h in hosts), "a push names the hosts it answers"
        else:
            assert not hasattr(kind, "push_hosts"), "only a push that answers addresses names their hosts"
        assert isinstance(getattr(kind, "rate_limited", None), bool), "a push says whether it's rate_limited: True or False"
        assert signin(kind) == "push_token", "a push signs in with a push token"
        assert shapes(kind), "a push brings its items in a declared shape"
        assert not kind.secret_fields and "write" not in kind.capabilities, "a push kind has no secret and writes nothing back"
    else:
        assert not any(hasattr(kind, a) for a in ("push", "Push", "payloads", "rate_limited")), \
            "only a kind with push in its ways in takes pushes"
        assert signin(kind) != "push_token", "a push token is for a kind that takes pushes"
    if "write" in kind.capabilities:
        assert callable(getattr(kind, "write", None)), "a kind with the write capability must implement write()"
    else:
        assert not callable(getattr(kind, "write", None)), "a read-only kind must not implement write()"
    if getattr(kind, "own_run", False) is True:  # engine.run_integration hands it its whole run (the Reader's mailbox)
        assert callable(getattr(kind, "run", None)) and not is_channel(kind), "a kind with its own run implements run() and is no channel"
    else:
        assert not hasattr(kind, "run"), "only a kind that declares own_run = True has a run()"
    if is_channel(kind):  # a send isn't an item write: the account's ceiling and the gateway govern it, not `permission`
        assert kind.channel and kind.read_only_by in ("provider", "loam") and callable(getattr(kind, "send", None))
        assert callable(getattr(kind, "fetch_body", None)), "a channel fetches a message's body on demand"
        assert kind.item_type == "message" and kind.sync_mode == "delta", "a channel's items are messages, synced as a delta"
        assert "write" not in kind.capabilities, "a channel sends through the gateway, not write()"


# --- the one permission gate (ADR 0003) --------------------------------------------------------------------------


def effective_permission(kind: type, permission: str, override: str | None) -> str:
    """read_write only if the kind can write, the integration allows it, and the source doesn't narrow it."""
    if "write" in kind.capabilities and permission == "read_write" and override != "read":
        return "read_write"
    return "read"


@dataclass(frozen=True)
class Writer:
    """A bound write: the only way an adapter's write() is ever reached."""

    kind: Any
    ctx: Ctx
    source: SourceState

    def __call__(self, op: WriteOp) -> Written:
        return self.kind.write(self.ctx, self.source, op)


def writer_for(kind: type, permission: str, override: str | None, make_ctx: Callable[[], Ctx], source: SourceState) -> Writer | None:
    """None unless every layer allows writing. Callers that get None answer 403 and never invoke the adapter."""
    if effective_permission(kind, permission, override) != "read_write":
        return None
    return Writer(kind(), make_ctx(), source)


# --- registry (a dict, no plugin loader: ADR 0003) --------------------------------------------------------------

from loam.integrations.caldav import CalDav  # noqa: E402  (at the bottom: the adapters need the contract above)
from loam.integrations.github import GitHub  # noqa: E402
from loam.integrations.granola import Granola  # noqa: E402
from loam.integrations.honcho import Honcho  # noqa: E402
from loam.integrations.ics import Ics  # noqa: E402
from loam.integrations.imap_smtp import ImapSmtp  # noqa: E402
from loam.integrations.kindle import Kindle  # noqa: E402
from loam.integrations.library import Library  # noqa: E402
from loam.integrations.mattermost import Mattermost  # noqa: E402
from loam.integrations.reader_feeds import ReaderFeeds  # noqa: E402
from loam.integrations.reader_inbox import ReaderInbox  # noqa: E402
from loam.integrations.snipd import Snipd  # noqa: E402
from loam.integrations.vault import Vault  # noqa: E402
from loam.integrations.webhook import Webhook  # noqa: E402

KINDS: dict[str, type] = {"ics": Ics, "caldav": CalDav, "imap-smtp": ImapSmtp, "honcho": Honcho, "vault": Vault,
                          "granola": Granola, "mattermost": Mattermost, "library": Library, "reader-inbox": ReaderInbox,
                          "reader-feeds": ReaderFeeds, "kindle": Kindle, "snipd": Snipd, "github": GitHub, "webhook": Webhook}
