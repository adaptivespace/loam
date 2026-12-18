"""The `imap-smtp` connector: any mailbox at any host, read over IMAP and sent from over SMTP, as a channel on
the gateway (ADR 0009, ADR 0011). It only translates: who may read or send, and a message's label, are the core's.

**Reading never changes the mailbox**. Folders are opened with EXAMINE and messages fetched with BODY.PEEK,
so nothing is marked read. That's enforced here in code, not by discipline: every command goes through `_Guard`, which
refuses anything outside an allowlist of reads before a byte is sent (`WriteRefused`): no STORE, EXPUNGE, MOVE, COPY,
APPEND, DELETE, SELECT, nor a FETCH of BODY[] or RFC822 (they set \\Seen). An IMAP password gives full access at the
host, so read-only is enforced by loam alone (`read_only_by = "loam"`; the account page says so).

**Sync is a delta**. The cursor holds UIDVALIDITY:HIGHESTMODSEQ (CONDSTORE) with UIDNEXT and the message
count, and the UIDs loam holds in the window: when none of the first changed, nothing did, and nothing is fetched (a
server without CONDSTORE falls back to UIDNEXT and the count). Otherwise one `UID SEARCH SINCE` lists what's there:
UIDs not held yet are fetched, held ones gone are expunged (`deleted_keys`). A new UIDVALIDITY renumbered the folder:
every old key is deleted and the folder fetched again, a full resync. Messages are immutable at the provider, so a
message is fetched once, whole (BODY.PEEK[]: DKIM signs the body), and checked by mail_auth for `Sender.verified`.

A sync that can't fetch everything in one run (a first sync of a busy inbox) fetches what fits in RUN_BUDGET and goes
on next time; mail that was there before loam first read the folder is `history` (stored, wakes nobody), and new mail
that arrives meanwhile is fetched first.

**Sending** is SMTP only, through the gateway (core.Channel.send, called by loam.gateway after its policy):
From is the account's first address; Message-ID, In-Reply-To and References are set for a reply. Nothing is appended
to a Sent folder. An account without SMTP can't send at all; a `yours` account never gets that far (its ceiling).

**Secrets** (imap_username/imap_password, smtp_username/smtp_password) are SecretStore references, resolved when
connecting. No server text reaches an error message: servers echo commands, and LOGIN and AUTH carry the password. A
username isn't a secret (the owner, 2026-11-27): an account Settings → Setup connects keeps its IMAP login in the config
(`imap_username`), and only the password is a reference (ADR 0062). One made before keeps both as references.

**An Outlook.com account** (`auth` microsoft, ADR 0023) has no secret references: Microsoft takes no passwords
there, only OAuth2, and loam holds its Microsoft login (loam.microsoft, `Ctx.login`). Its servers are Microsoft's,
fixed; it signs in with SASL XOAUTH2 (`user=<its address>^Aauth=Bearer <token>^A^A`), IMAP `AUTHENTICATE XOAUTH2`
and SMTP `AUTH XOAUTH2` after STARTTLS. A token refused is refreshed once and tried again; refused again, it needs you.
"""

import base64
import binascii
import email.policy
import imaplib
import json
import re
import smtplib
import socket
import ssl
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime, make_msgid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from loam.integrations import core, mail_auth
from loam.integrations.core import AuthError, ConfigError, RetryableError
from loam.integrations.html import html_text
from loam.secrets import SecretError, scrub

TIMEOUT = 30.0  # seconds, every socket operation: a thread can't be killed, so it must end on its own
MAX_MESSAGE = 25 * 1024 * 1024  # fetched whole up to this; bigger ones only their start (PARTIAL), and unverified
PARTIAL = 1024 * 1024
BATCH_COUNT, BATCH_BYTES = 25, 20 * 1024 * 1024  # one FETCH: at most this many messages, about this much mail
RUN_BUDGET = 60.0  # seconds of fetching per run, over all folders; the scheduler gives a run 120 s
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

Host = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=1, max_length=253, pattern=r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")]
Port = Annotated[int, Field(ge=1, le=65535)]
ClientId = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$")]
OUTLOOK_IMAP, OUTLOOK_SMTP = ("outlook.office365.com", 993, "tls"), ("smtp-mail.outlook.com", 587, "starttls")  # Microsoft's, for Outlook.com
EXPIRED = "the Microsoft sign-in stopped working; scripts/outlook-mail-login.sh signs in again"
IMAP_EXPIRED = ("the Microsoft sign-in stopped working; is IMAP on in Outlook.com (Settings → Mail → Forwarding and IMAP)?"
                " Else scripts/outlook-mail-login.sh signs in again")


def tls_context() -> ssl.SSLContext:
    """Certificates verified against the system's CAs, TLS 1.2 or later. Tests trust their own CA here."""
    return ssl.create_default_context()


dns: mail_auth.Dns | None = None  # the resolver for DMARC; made on first use (tests set a fake)


def _dns() -> mail_auth.Dns:
    global dns
    if dns is None:
        dns = mail_auth.Resolver()
    return dns


# --- the account's settings ----------------------------------------------------------------------------


def _tls(value):
    if value not in ("tls", "starttls"):
        raise ValueError("use tls or starttls: plain text is refused, the password would cross the network readable")
    return value


class ImapSmtpConfig(BaseModel):
    """Not secret: hosts, ports, TLS, the addresses it sends as, how far back to sync, and what your receiving server
    writes that loam may trust (mail_auth). The logins are SecretStore references, or with `auth` microsoft (an
    Outlook.com account) the Microsoft login loam holds: its servers are Microsoft's, its first address the mailbox
    it signs in as, and `client_id` your app registration's (docs/OPERATIONS.md I8; not a secret)."""

    model_config = ConfigDict(extra="forbid")
    auth: Literal["password", "microsoft"] = "password"
    client_id: ClientId | None = None
    imap_host: Host
    imap_port: Port = 993
    imap_tls: Literal["tls", "starttls"] = "tls"
    imap_username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320, pattern=r"^\S+$")] | None = None  # None: a reference
    smtp_host: Host | None = None  # none: the account can only ever be read
    smtp_port: Port = 465
    smtp_tls: Literal["tls", "starttls"] = "tls"
    addresses: Annotated[list[str], Field(max_length=10)] = []  # what it sends as: From is the first
    sync_days: Annotated[int, Field(ge=1, le=365)] = 30
    authserv_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=253, pattern=r"^[^\s;]*$")] | None = None
    received_by: Annotated[list[Host], Field(max_length=10)] = []

    @field_validator("imap_tls", "smtp_tls", mode="before")
    @classmethod
    def _plain_text_refused(cls, v):
        return _tls(v)

    @field_validator("smtp_host", "authserv_id", "client_id", "imap_username", mode="before")
    @classmethod
    def _empty_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @model_validator(mode="before")
    @classmethod
    def _microsoft_servers(cls, data):
        if isinstance(data, dict) and data.get("auth") == "microsoft":  # what isn't given is Microsoft's
            data = dict(zip(("imap_host", "imap_port", "imap_tls"), OUTLOOK_IMAP)) | dict(zip(("smtp_port", "smtp_tls"), OUTLOOK_SMTP[1:])) | data
        return data

    @field_validator("addresses")
    @classmethod
    def _addresses(cls, v: list[str]) -> list[str]:
        out = [a.strip().lower() for a in v]
        for a in out:
            if not mail_auth.ADDRESS.match(a):
                raise ValueError(f"{a!r} isn't an email address")
        return list(dict.fromkeys(out))

    @model_validator(mode="after")
    def _sends_as(self):
        if self.smtp_host and not self.addresses:
            raise ValueError("an account with SMTP needs the address it sends as")
        if self.auth == "password":
            if self.client_id:
                raise ValueError("client_id is for an Outlook.com account (auth microsoft) only")
            return self
        if self.imap_username:
            raise ValueError("an Outlook.com account signs in as its address: it takes no imap_username")
        if (self.imap_host, self.imap_port, self.imap_tls) != OUTLOOK_IMAP or \
                (self.smtp_host and (self.smtp_host, self.smtp_port, self.smtp_tls) != OUTLOOK_SMTP):
            raise ValueError("an Outlook.com account uses Microsoft's servers: outlook.office365.com:993 (TLS) and smtp-mail.outlook.com:587 (STARTTLS)")
        if not self.addresses:
            raise ValueError("an Outlook.com account needs its address: loam signs in as it")
        if not self.client_id:
            raise ValueError("an Outlook.com account needs your app registration's application (client) id (docs/OPERATIONS.md I8)")
        return self


# --- IMAP, read-only by construction ----------------------------------------------------------------------------


class WriteRefused(RuntimeError):
    """A command that isn't a read reached the guard: a bug in loam, never sent. Not an IntegrationError, so the
    engine logs it loudly with its traceback."""


READS = frozenset({"CAPABILITY", "NOOP", "LOGOUT", "STARTTLS", "LOGIN", "AUTHENTICATE", "ENABLE", "LIST", "EXAMINE", "UID"})
UID_READS = frozenset({"FETCH", "SEARCH"})
_FETCH_ITEM = re.compile(r"UID|FLAGS|INTERNALDATE|RFC822\.SIZE|BODYSTRUCTURE|ENVELOPE|MODSEQ|BODY\.PEEK\[[^\]]*\](<\d+\.\d+>)?", re.I)
_FETCH_TOKEN = re.compile(r"BODY\.PEEK\[[^\]]*\](?:<[\d.]+>)?|[^\s()]+", re.I)


def allowed(name: str, args: tuple) -> None:
    """Raise WriteRefused unless the command only reads. The one place that decides it."""
    text = [a.decode("latin-1") if isinstance(a, bytes) else str(a) for a in args if a is not None]
    name = name.upper()
    if name not in READS:
        raise WriteRefused(f"IMAP {name} isn't a read: refused")
    if name == "ENABLE" and [t.upper() for t in text] != ["CONDSTORE"]:
        raise WriteRefused("IMAP ENABLE is allowed for CONDSTORE only")
    if name == "AUTHENTICATE" and [t.upper() for t in text] not in (["PLAIN"], ["XOAUTH2"]):
        raise WriteRefused("IMAP AUTHENTICATE is allowed for PLAIN and XOAUTH2 only")
    if name == "UID":
        sub = text[0].upper() if text else ""
        if sub not in UID_READS:
            raise WriteRefused(f"IMAP UID {sub} isn't a read: refused")
        if sub == "FETCH":
            items = _FETCH_TOKEN.findall(" ".join(text[2:]))
            if not items or not all(_FETCH_ITEM.fullmatch(i) for i in items):
                raise WriteRefused(f"IMAP FETCH {' '.join(text[2:])} could mark messages read: only BODY.PEEK is allowed")


class _Guard:
    """Every command imaplib sends passes through _command: checked here first."""

    def _command(self, name, *args):
        allowed(name, args)
        return super()._command(name, *args)


class _Imap(_Guard, imaplib.IMAP4):
    pass


class _ImapTls(_Guard, imaplib.IMAP4_SSL):
    pass


@dataclass(frozen=True)
class Folder:
    uidvalidity: int
    uidnext: int | None
    exists: int
    modseq: int | None  # HIGHESTMODSEQ; None without CONDSTORE


def _why(exc: BaseException) -> str:
    """What went wrong, in loam's words: never a server's text (it may echo a command, and a login carries the password)."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return f"its TLS certificate isn't trusted ({exc.verify_message})"
    if isinstance(exc, ssl.SSLError):
        return "the TLS handshake failed"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"timed out after {TIMEOUT:.0f} s"
    if isinstance(exc, socket.gaierror):
        return "host not found"
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    if isinstance(exc, OSError):
        return "connection failed"
    if isinstance(exc, (imaplib.IMAP4.abort, smtplib.SMTPServerDisconnected)):
        return "the server closed the connection"
    return type(exc).__name__


def _unanswered(exc: BaseException) -> type[RetryableError]:
    """core.Unreachable when the host never answered (no such host, refused, timed out), so Setup can say so; else a
    RetryableError: something was listening (TLS that failed, a connection reset, aborted or cut off, an IMAP error).
    Syncs retry both alike."""
    answered = (ssl.SSLError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
    return core.Unreachable if isinstance(exc, OSError) and not isinstance(exc, answered) else RetryableError


def xoauth2(user: str, token: str) -> bytes:
    """SASL XOAUTH2's answer: the mailbox and the access token (the caller base64-encodes it)."""
    return f"user={user}\x01auth=Bearer {token}\x01\x01".encode()


def signed_in(ctx: core.Ctx, attempt, expired: str = EXPIRED) -> None:
    """Sign in with the Microsoft login loam holds: `attempt(token)` says whether the server took it. One refused is
    refreshed (Ctx.login with it: Microsoft may have ended it before it expired) and tried once more; refused again,
    the login needs you (`expired` says so)."""
    token = ctx.login(None)
    if not attempt(token) and not attempt(ctx.login(token)):
        raise AuthError(expired)


class Session:
    """One logged-in IMAP connection, read-only (the guard), closed with LOGOUT. `clients` are the guarded imaplib
    classes it connects with (plain, TLS): the Reader's mailbox has its own (loam.integrations.reader_inbox)."""

    clients: tuple[type[imaplib.IMAP4], type[imaplib.IMAP4_SSL]] = (_Imap, _ImapTls)

    def __init__(self, ctx: core.Ctx):
        cfg = ctx.config
        self.host = cfg.imap_host
        self.condstore = self._enabled = False
        plain, tls = self.clients
        try:
            if cfg.imap_tls == "tls":
                self.client = tls(cfg.imap_host, cfg.imap_port, ssl_context=tls_context(), timeout=TIMEOUT)
            else:
                self.client = plain(cfg.imap_host, cfg.imap_port, timeout=TIMEOUT)
                if "STARTTLS" not in self.client.capabilities:
                    self.client.shutdown()
                    raise ConfigError(f"{self.host}: the server offers no STARTTLS, and loam never logs in over plain text")
                self.client.starttls(ssl_context=tls_context())
        except (OSError, imaplib.IMAP4.error) as exc:
            raise _unanswered(exc)(f"{self.host}: {_why(exc)}") from None
        try:
            self._login(ctx)
        except BaseException:
            self.close()
            raise

    def _login(self, ctx: core.Ctx) -> None:
        c = self.client
        try:
            if getattr(ctx.config, "auth", "password") == "microsoft":
                if "AUTH=XOAUTH2" not in c.capabilities:
                    raise ConfigError(f"{self.host}: the server offers no XOAUTH2 sign-in")

                def attempt(token: str) -> bool:
                    try:
                        c.authenticate("XOAUTH2", lambda challenge: b"" if challenge else xoauth2(ctx.config.addresses[0], token))
                        return True
                    except imaplib.IMAP4.abort:
                        raise
                    except imaplib.IMAP4.error:  # NO: the token refused (an empty answer to an error challenge first)
                        return False
                signed_in(ctx, attempt, IMAP_EXPIRED)  # Outlook.com refuses a good token too while IMAP is off there
            elif "AUTH=PLAIN" in c.capabilities:  # UTF-8 safe, unlike LOGIN's quoted string
                user, password = self.user(ctx), ctx.secrets.get("imap_password")
                c.authenticate("PLAIN", lambda _: f"\0{user}\0{password}".encode())
            elif "LOGINDISABLED" in c.capabilities:
                raise ConfigError(f"{self.host}: the server offers no login loam can use")
            else:
                c.login(self.user(ctx), ctx.secrets.get("imap_password"))
        except imaplib.IMAP4.abort as exc:
            raise RetryableError(f"{self.host}: {_why(exc)}") from None
        except (imaplib.IMAP4.error, UnicodeError):
            raise AuthError(f"{self.host}: login refused") from None
        except OSError as exc:
            raise RetryableError(f"{self.host}: {_why(exc)}") from None
        self.condstore = "CONDSTORE" in c.capabilities

    @staticmethod
    def user(ctx: core.Ctx) -> str:
        """Who to log in as: the config's, else the reference's (an account made before 2026-11-27)."""
        return ctx.config.imap_username or ctx.secrets.get("imap_username")

    def close(self) -> None:
        try:
            self.client.logout()
        except Exception:  # going away anyway
            try:
                self.client.shutdown()
            except Exception:
                pass

    def _run(self, what: str, call, *args):
        try:
            typ, data = call(*args)
        except imaplib.IMAP4.abort as exc:
            raise RetryableError(f"{self.host}: {what}: {_why(exc)}") from None
        except imaplib.IMAP4.error:
            raise RetryableError(f"{self.host}: {what} refused") from None
        except OSError as exc:
            raise RetryableError(f"{self.host}: {what}: {_why(exc)}") from None
        if typ != "OK":
            raise RetryableError(f"{self.host}: {what} refused")
        return data

    def folders(self) -> list[tuple[str, str]]:
        """(the name to EXAMINE, the name to show) for every folder that can be opened."""
        out = []
        for entry in self._run("LIST", self.client.list):
            if entry is None:
                continue
            line, literal = (entry[0], entry[1]) if isinstance(entry, tuple) else (entry, None)
            found = re.match(rb'\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) ?(?P<name>.*)$', line)
            if not found:
                continue
            if re.search(rb"\\(Noselect|NonExistent)\b", found["flags"], re.I):
                continue
            name = literal if literal is not None else found["name"].strip()
            if literal is None and name.startswith(b'"') and name.endswith(b'"'):
                name = re.sub(rb'\\(.)', rb"\1", name[1:-1])
            raw = name.decode("utf-8", "replace")
            out.append((raw, decode_folder(raw)))
        return out

    def examine(self, folder: str, select: bool = False) -> Folder:
        """The folder opened read-only (EXAMINE). `select`: read-write (SELECT), which this module's guard refuses: only
        the Reader's mailbox, whose own guard allows it, opens a folder to delete from (loam.integrations.reader_inbox)."""
        c = self.client
        if self.condstore and "ENABLE" in c.capabilities and not self._enabled:
            self._run("ENABLE CONDSTORE", c.enable, "CONDSTORE")
            self._enabled = True
        try:
            typ, _ = c.select(folder_arg(folder), readonly=not select)  # readonly: EXAMINE
        except (imaplib.IMAP4.error, OSError) as exc:
            raise RetryableError(f"{self.host}: {'SELECT' if select else 'EXAMINE'}: {_why(exc)}") from None
        if typ != "OK":
            raise ConfigError(f"{self.host}: the folder {decode_folder(folder)} can't be opened (renamed or deleted? run Discover)")

        def number(code: str) -> int | None:
            values = c.untagged_responses.get(code) or []
            try:
                return int(values[-1].split()[0]) if values and values[-1] else None
            except (ValueError, IndexError):
                return None

        validity = number("UIDVALIDITY")
        if validity is None:
            raise RetryableError(f"{self.host}: the server sent no UIDVALIDITY")
        return Folder(validity, number("UIDNEXT"), number("EXISTS") or 0, number("HIGHESTMODSEQ"))

    def since(self, day: datetime) -> set[int]:
        """The UIDs of messages that arrived on or after that day (INTERNALDATE)."""
        data = self._run("SEARCH", self.client.uid, "SEARCH", "SINCE", f"{day.day}-{MONTHS[day.month - 1]}-{day.year}")
        return {int(n) for line in data if line for n in re.findall(rb"\d+", line.split(b"(")[0])}

    def sizes(self, uids: Iterable[int]) -> dict[int, tuple[int, datetime | None]]:
        """uid → (size in bytes, when it arrived) for those still there. Asked 500 at a time: a server limits how long
        a command line may be, and scattered UIDs make a long set."""
        out, ordered = {}, sorted(set(uids))
        for start in range(0, len(ordered), 500):
            data = self._run("FETCH", self.client.uid, "FETCH", uid_set(ordered[start:start + 500]), "(UID RFC822.SIZE INTERNALDATE)")
            for meta, _ in _records(data):
                uid, size = re.search(rb"\bUID (\d+)", meta), re.search(rb"\bRFC822\.SIZE (\d+)", meta)
                if uid and size:
                    when = re.search(rb'\bINTERNALDATE "([^"]+)"', meta)
                    out[int(uid[1])] = (int(size[1]), _internaldate(when[1].decode() if when else ""))
        return out

    def bodies(self, uids: Iterable[int], partial: int | None = None) -> dict[int, bytes]:
        """uid → the message as stored (BODY.PEEK[], or its first `partial` bytes). PEEK: nothing is marked read."""
        part = f"BODY.PEEK[]<0.{partial}>" if partial else "BODY.PEEK[]"
        out = {}
        for meta, literal in _records(self._run("FETCH", self.client.uid, "FETCH", uid_set(uids), f"(UID {part})")):
            uid = re.search(rb"\bUID (\d+)", meta)
            if uid and literal is not None:
                out[int(uid[1])] = literal
        return out


@contextmanager
def session(ctx: core.Ctx) -> Iterator[Session]:
    s = Session(ctx)
    try:
        yield s
    finally:
        s.close()


def _records(data: list) -> list[tuple[bytes, bytes | None]]:
    """imaplib's FETCH answer as (the response line, its literal or None), one per message."""
    out: list[list] = []
    for part in data or []:
        if isinstance(part, tuple):
            out.append([part[0], part[1]])
        elif isinstance(part, bytes) and re.match(rb"\d+ \(", part):
            out.append([part, None])
        elif isinstance(part, bytes) and out:
            out[-1][0] += b" " + part
    return [(m, lit) for m, lit in out]


def _internaldate(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), "%d-%b-%Y %H:%M:%S %z")
    except ValueError:
        return None


def uid_set(uids: Iterable[int]) -> str:
    """1,2,3,5 → "1:3,5": IMAP's sequence-set, which is also how the cursor keeps them."""
    out, run = [], []
    for u in sorted(set(uids)):
        if run and u == run[-1] + 1:
            run.append(u)
            continue
        if run:
            out.append(f"{run[0]}:{run[-1]}" if len(run) > 1 else str(run[0]))
        run = [u]
    if run:
        out.append(f"{run[0]}:{run[-1]}" if len(run) > 1 else str(run[0]))
    return ",".join(out)


def uids_of(text: str) -> set[int]:
    out: set[int] = set()
    for part in filter(None, (text or "").split(",")):
        a, _, b = part.partition(":")
        out.update(range(int(a), int(b or a) + 1))
    return out


_ATOM = re.compile(r"[!#$&'+,\-./0-9:;<=>?@A-Z\[\]^_`a-z|}~]+")  # an astring IMAP takes unquoted (RFC 3501 §9)


def folder_arg(name: str) -> str:
    """A folder name as an IMAP command takes it: as it is when it's an atom (`INBOX`, `Entw&APw-rfe`), else quoted,
    `\\` and `"` escaped (`Follow up` → `"Follow up"`). imaplib quotes it itself only from Python 3.13.15; before, it
    sent `EXAMINE Follow up` bare, and the server refused it. A name quoted here goes out as it is on either."""
    if _ATOM.fullmatch(name):
        return name
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def decode_folder(name: str) -> str:
    """IMAP's modified UTF-7 (RFC 3501 §5.1.3) to text: "Entw&APw-rfe" → "Entwürfe"."""
    def one(m: re.Match) -> str:
        if m[1] == "":
            return "&"
        data = m[1].replace(",", "/")
        try:
            return base64.b64decode(data + "=" * (-len(data) % 4)).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            return m[0]
    return re.sub(r"&([A-Za-z0-9+,]*)-", one, name)


# --- the cursor ---------------------------------------------------------------------------------------------------


@dataclass
class Cursor:
    uidvalidity: int
    modseq: int | None
    uidnext: int | None
    exists: int
    uids: set[int] = field(default_factory=set)  # what loam holds of the folder, within the window
    history: int = 0  # UIDs below this were there before loam first read the folder (or resynced it)
    behind: bool = False  # not everything was fetched yet: the next run can't skip

    def dump(self) -> str:
        return json.dumps({"uidvalidity": self.uidvalidity, "modseq": self.modseq, "uidnext": self.uidnext, "exists": self.exists,
                           "uids": uid_set(self.uids), "history": self.history, "behind": self.behind}, separators=(",", ":"))

    @classmethod
    def load(cls, text: str | None) -> "Cursor | None":
        """None for a missing or unreadable cursor: a full sync, as if new."""
        try:
            d = json.loads(text or "")
            return cls(int(d["uidvalidity"]), d.get("modseq"), d.get("uidnext"), int(d.get("exists") or 0), uids_of(d.get("uids") or ""),
                       int(d.get("history") or 0), bool(d.get("behind")))
        except (ValueError, TypeError, KeyError, AttributeError):
            return None


# --- a message, as loam keeps it ----------------------------------------------------------------------------------


def _parse(raw: bytes) -> EmailMessage:
    return BytesParser(policy=email.policy.default).parsebytes(raw)


def plain_text(raw: bytes) -> str:
    """The message's readable text: its plain part, else its HTML part as text. Never raises."""
    try:
        msg = _parse(raw)
        body = msg.get_body(preferencelist=("plain", "html"))
        if body is None:
            return ""
        try:
            content = body.get_content()
        except Exception:
            content = (body.get_payload(decode=True) or b"").decode("utf-8", "replace")
        content = content if isinstance(content, str) else ""
        return html_text(content) if body.get_content_subtype() == "html" else content.replace("\r\n", "\n").strip()
    except Exception:
        return ""


def _header(msg: EmailMessage, name: str) -> str | None:
    try:
        value = msg.get(name)
    except Exception:  # a header the parser can't make sense of
        return None
    return None if value is None else " ".join(str(value).split()) or None


def _addresses(msg: EmailMessage, name: str) -> tuple[str, ...]:
    out = []
    try:
        for header in msg.get_all(name) or []:
            out += [a.addr_spec.lower() for a in getattr(header, "addresses", ()) if a.addr_spec and "@" in a.addr_spec]
    except Exception:
        pass
    return tuple(dict.fromkeys(out))


_MSGID = re.compile(r"<[^<>\s]+>")


def _ids(value: str | None) -> list[str]:
    return _MSGID.findall(value or "")


def inbound(key: str, raw: bytes, arrived: datetime, sender: core.Sender) -> core.Inbound:
    """What loam stores of one message (core.Inbound, cut to size there)."""
    msg = _parse(raw)
    references, reply_to = _ids(_header(msg, "References")), _ids(_header(msg, "In-Reply-To"))
    attachments = []
    try:
        for part in msg.walk():
            if not part.is_multipart() and (part.is_attachment() or (part.get_filename() and part.get_content_maintype() != "text")):
                attachments.append(core.Attachment(part.get_filename() or "attachment", len(part.get_payload(decode=True) or b"")))
    except Exception:
        pass
    return core.Inbound(key, sender, arrived, to=_addresses(msg, "To"), cc=_addresses(msg, "Cc"), subject=_header(msg, "Subject"),
                        message_id=(_ids(_header(msg, "Message-ID")) or [None])[0], in_reply_to=(reply_to or [None])[0],
                        conversation=(references or reply_to or [None])[0], text=plain_text(raw),
                        attachments=tuple(attachments))


class _CachedDns:
    """One pull's lookups, each asked once (the same senders' keys and policies come up again and again), failures
    too, so a name that times out costs its timeout once. `failed` counts the names that did."""

    def __init__(self, inner: mail_auth.Dns):
        self.inner, self.seen, self.failed = inner, {}, 0
        self._answers: bool | None = None

    def answers(self, host: str) -> bool:
        """Whether the resolver itself works, asked once per pull for a name that must resolve: the mail server's,
        just connected to. A sender's domain that doesn't answer is the sender's problem; no answer at all is ours."""
        if self._answers is None:
            try:
                self.inner.query(host, "A")
                self._answers = True
            except mail_auth.DnsError:
                self._answers = False
        return self._answers

    def query(self, name: str, rtype: str) -> list[str]:
        k = (name.lower(), rtype)
        if k not in self.seen:
            try:
                self.seen[k] = self.inner.query(name, rtype)
            except mail_auth.DnsError as exc:
                self.failed += 1
                self.seen[k] = exc
        if isinstance(self.seen[k], Exception):
            raise self.seen[k]
        return self.seen[k]


# --- SMTP -------------------------------------------------------------------------------------------------------


@contextmanager
def smtp(ctx: core.Ctx) -> Iterator[smtplib.SMTP]:
    """A logged-in SMTP connection over TLS (implicit or STARTTLS; plain text never)."""
    cfg = ctx.config
    host = cfg.smtp_host
    if not host:
        raise ConfigError("no SMTP server: this account can only be read")
    microsoft = cfg.auth == "microsoft"
    user, password = (None, None) if microsoft else (ctx.secrets.get("smtp_username"), ctx.secrets.get("smtp_password"))
    try:
        if cfg.smtp_tls == "tls":
            s = smtplib.SMTP_SSL(host, cfg.smtp_port, timeout=TIMEOUT, context=tls_context())
        else:
            s = smtplib.SMTP(host, cfg.smtp_port, timeout=TIMEOUT)
            s.ehlo()
            if not s.has_extn("starttls"):
                s.close()
                raise ConfigError(f"{host}: the server offers no STARTTLS, and loam never logs in over plain text")
            s.starttls(context=tls_context())
            s.ehlo()
    except (OSError, smtplib.SMTPException) as exc:
        raise RetryableError(f"{host}: {_why(exc)}") from None
    try:
        try:
            if microsoft:
                if "XOAUTH2" not in s.esmtp_features.get("auth", "").upper().split():
                    raise ConfigError(f"{host}: the server offers no XOAUTH2 sign-in")

                def attempt(token: str) -> bool:
                    try:  # as Microsoft documents it: AUTH XOAUTH2, 334, the answer; an error challenge gets an empty one
                        s.auth("XOAUTH2", lambda challenge=None: "" if challenge else xoauth2(cfg.addresses[0], token).decode(),
                               initial_response_ok=False)
                        return True
                    except smtplib.SMTPAuthenticationError as exc:
                        if exc.smtp_code < 500:  # 454 and the like: the server's trouble, not the token's
                            raise RetryableError(f"{host}: login failed for now ({exc.smtp_code})") from None
                        return False
                signed_in(ctx, attempt)
            else:
                s.login(user, password)
        except smtplib.SMTPAuthenticationError as exc:  # 4xx is for now; 5xx refuses the login
            raise (AuthError(f"{host}: login refused ({exc.smtp_code})") if exc.smtp_code >= 500 else
                   RetryableError(f"{host}: login failed for now ({exc.smtp_code})")) from None
        except smtplib.SMTPNotSupportedError:
            raise ConfigError(f"{host}: the server offers no login loam can use") from None
        except UnicodeError:
            raise ConfigError(f"{host}: the SMTP {'address' if microsoft else 'password'} has characters SMTP login can't carry") from None
        except binascii.Error:  # a 334 whose text isn't base64: the server's trouble
            raise RetryableError(f"{host}: login failed (its answer couldn't be read)") from None
        except (OSError, smtplib.SMTPException) as exc:
            raise RetryableError(f"{host}: login failed ({_why(exc)})") from None
        yield s
    finally:
        try:
            s.quit()
        except Exception:
            s.close()


def _one_line(text: str) -> str:
    return " ".join(text.split())


# --- the connector ------------------------------------------------------------------------------------------------


class ImapSmtp:
    name = "imap-smtp"
    capabilities = frozenset({"read"})  # sends go through the gateway (core.Channel.send), never write()
    item_type = "message"
    sync_mode = "delta"
    Config = ImapSmtpConfig
    secret_fields = ("imap_username", "imap_password")
    optional_secret_fields = ("smtp_username", "smtp_password")  # with SMTP: an account without it only reads
    everyday_config = ("sync_days",)  # how far back it reads; its servers, logins and addresses need a code (ADR 0061)
    channel = "email"
    read_only_by = "loam"  # an IMAP password opens everything at the host: only loam keeps it read-only

    @classmethod
    def secrets_for(cls, config: dict) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(required, optional) secret fields: an Outlook.com account has none, loam holds its Microsoft login; one with
        its IMAP login in the config (Settings → Setup's, ADR 0062) the password alone, a login reference beside it
        ignored, as CalDav's; else both, as for an account made before."""
        if config.get("auth") == "microsoft":
            return (), ()
        if config.get("imap_username"):
            return ("imap_password",), ("imap_username", *cls.optional_secret_fields)
        return cls.secret_fields, cls.optional_secret_fields

    @staticmethod
    def signs_in_as(config: dict) -> tuple:
        """What a login loam holds is bound to (store drops it when this changes): the app and the mailbox."""
        return (config.get("auth"), config.get("client_id"), (config.get("addresses") or [None])[0])

    @staticmethod
    def access(env, integration_id: int, refused: str | None = None) -> str:
        """What engine.make_ctx hands the adapter as Ctx.login: loam.microsoft.access (only an Outlook.com account asks)."""
        from loam import microsoft  # the login lives there; it imports this module
        return microsoft.access(env, integration_id, refused)

    def __init__(self) -> None:
        self._deadline = time.monotonic() + RUN_BUDGET  # one instance per run (engine.run_integration): shared by its folders

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        with session(ctx) as s:
            folders = s.folders()
        # Only the inbox is synced until you pick others: Junk, Trash and Sent are mail too, and rarely what an agent needs.
        return [core.SourceInfo(raw, shown, visible=raw.upper() == "INBOX") for raw, shown in folders]

    def check(self, ctx: core.Ctx) -> list[tuple[bool, str]]:
        """For Test and `loam integration check`: structural results only, never a message."""
        out = []
        try:
            with session(ctx) as s:
                count = len(s.folders())
                who = f"signed in as {ctx.config.addresses[0]}, " if ctx.config.auth == "microsoft" else ""
                out.append((True, f"{who}IMAP ok, {count} folder{'s' if count != 1 else ''}{', CONDSTORE' if s.condstore else ''}"))
        except Exception as exc:  # each part says what it found, so one failing doesn't hide the other
            out.append((False, f"IMAP: {_safe(exc)}"))
        if ctx.config.smtp_host:
            try:
                with smtp(ctx):
                    out.append((True, "SMTP auth ok"))
            except Exception as exc:
                out.append((False, f"SMTP: {_safe(exc)}"))
        else:
            out.append((True, "no SMTP: this account can only be read"))
        return out

    def pull(self, ctx: core.Ctx, source: core.SourceState, window: core.Window) -> core.PullResult:
        with session(ctx) as s:
            box = s.examine(source.remote_id)
            prev = Cursor.load(source.cursor)
            deleted: list[str] = []
            if prev is not None and prev.uidvalidity != box.uidvalidity:  # renumbered: a full resync
                deleted = [f"{prev.uidvalidity}:{u}" for u in sorted(prev.uids)]
                prev = None
            if prev is not None and not prev.behind and (prev.modseq, prev.uidnext, prev.exists) == (box.modseq, box.uidnext, box.exists):
                return core.PullResult(not_modified=True)
            current = s.since(ctx.now - timedelta(days=ctx.config.sync_days))
            known = prev.uids if prev else set()
            history = prev.history if prev else (box.uidnext or max(current, default=0) + 1)
            gone = known - current
            deleted += [f"{box.uidvalidity}:{u}" for u in sorted(gone)]
            new = current - known
            fresh = sorted(u for u in new if u >= history)
            if fresh:  # what arrived since loam started reading goes first, and may wake an agent
                todo, is_history = fresh, False
            else:
                todo, is_history = sorted(new), True  # oldest first: UIDs grow with arrival, so ids stay in order
            items, got = self._fetch(ctx, s, box, todo)
            cursor = Cursor(box.uidvalidity, box.modseq, box.uidnext, box.exists, (known - gone) | got, history, len(got) < len(new))
            if len(got) < len(new):
                ctx.warn(f"{decode_folder(source.remote_id)}: {len(new) - len(got)} messages still to fetch; the next sync goes on")
            return core.PullResult(items=items, deleted_keys=deleted, cursor=cursor.dump(), history=is_history)

    def _fetch(self, ctx: core.Ctx, s: Session, box: Folder, uids: list[int]) -> tuple[list[core.Item], set[int]]:
        """As many as fit the run's budget (at least one batch, so every run gets further), in the order given."""
        items: list[core.Item] = []
        got: set[int] = set()
        if not uids:
            return items, got
        meta = s.sizes(uids)
        resolver = _CachedDns(_dns())
        pending = [u for u in uids if u in meta]  # one expunged meanwhile is simply gone
        while pending and not (got and time.monotonic() > self._deadline):
            batch, size = [], 0
            while pending and len(batch) < BATCH_COUNT and not (batch and size + min(meta[pending[0]][0], MAX_MESSAGE) > BATCH_BYTES):
                size += min(meta[pending[0]][0], MAX_MESSAGE)
                batch.append(pending.pop(0))
            whole = [u for u in batch if meta[u][0] <= MAX_MESSAGE]
            raws = s.bodies(whole) if whole else {}
            for u in batch:
                if u not in whole:
                    raws |= s.bodies([u], partial=PARTIAL)
            for u in batch:
                if u in raws:
                    items.append(self._item(ctx, box, u, raws[u], meta[u], resolver))
                    got.add(u)
        return items, got

    def _item(self, ctx: core.Ctx, box: Folder, uid: int, raw: bytes, meta: tuple[int, datetime | None], resolver: mail_auth.Dns) -> core.Item:
        cfg = ctx.config
        size, arrived = meta
        if size > MAX_MESSAGE:  # only its start was fetched: the body hash can't be checked
            address, _ = mail_auth.from_address(mail_auth.headers(raw))
            sender = core.Sender(address, False, f"too large to verify ({size // (1024 * 1024)} MB)")
        else:
            sender = mail_auth.verify(raw, resolver, authserv_id=cfg.authserv_id, received_by=cfg.received_by)
            # A label is set once: mail checked while DNS is down would stay unverified for good. Try again later instead.
            if isinstance(resolver, _CachedDns) and resolver.failed and not resolver.answers(cfg.imap_host):
                raise RetryableError("DNS isn't answering, so no sender can be checked; the next sync tries again")
        return inbound(f"{box.uidvalidity}:{uid}", raw, arrived or ctx.now, sender).item()

    def fetch_body(self, ctx: core.Ctx, source: core.SourceState, remote_key: str) -> str | None:
        validity, _, uid = remote_key.partition(":")
        if not uid.isdigit():
            return None
        with session(ctx) as s:
            box = s.examine(source.remote_id)
            if str(box.uidvalidity) != validity:  # renumbered since: the next sync brings it back under a new key
                return None
            meta = s.sizes([int(uid)])
            if int(uid) not in meta:
                return None  # expunged
            size = meta[int(uid)][0]
            raw = s.bodies([int(uid)], partial=None if size <= MAX_MESSAGE else PARTIAL).get(int(uid))
        return None if raw is None else plain_text(raw)

    def send(self, ctx: core.Ctx, message: core.Message) -> core.Sent:
        """One message, as the gateway decided it may go. Nothing is kept at the provider (no Sent folder)."""
        cfg = ctx.config
        if not cfg.smtp_host:
            raise ConfigError("no SMTP server: this account can only be read")
        for to in message.to:
            if not mail_auth.ADDRESS.match(to):
                raise ConfigError(f"{to!r} isn't an email address: write each recipient as name@example.org")
        sender = cfg.addresses[0]
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = ", ".join(message.to)
        if message.subject and message.subject.strip():
            msg["Subject"] = _one_line(message.subject)
        msg["Date"] = format_datetime(ctx.now)
        msg["Message-ID"] = message_id = make_msgid(domain=sender.rsplit("@", 1)[1])
        if message.in_reply_to:
            parent = _ids(message.in_reply_to)
            if len(parent) != 1:
                raise ConfigError("in_reply_to takes a message's message_id, e.g. <id@example.org>")
            # staff-engineer: References is the parent alone; RFC 5322 wants the parent's References too, which loam
            # doesn't keep (only the thread's first id). Clients thread on In-Reply-To and the last References id.
            msg["In-Reply-To"] = msg["References"] = parent[0]
        msg.set_content(message.body)
        if message.html:
            msg.add_alternative(message.html, subtype="html")
        with smtp(ctx) as s:
            try:
                s.send_message(msg, from_addr=sender, to_addrs=list(message.to))
            except smtplib.SMTPRecipientsRefused as exc:
                codes = ", ".join(f"{a} ({c[0]})" for a, c in exc.recipients.items())
                raise ConfigError(f"{cfg.smtp_host}: refused the recipients {codes}") from None
            except smtplib.SMTPSenderRefused as exc:
                raise ConfigError(f"{cfg.smtp_host}: refused the sender {sender} ({exc.smtp_code})") from None
            except smtplib.SMTPResponseException as exc:
                raise RetryableError(f"{cfg.smtp_host}: refused the message ({exc.smtp_code})") from None
            except (OSError, smtplib.SMTPException) as exc:
                raise RetryableError(f"{cfg.smtp_host}: {_why(exc)}") from None
        return core.Sent(message_id)


def _safe(exc: BaseException) -> str:
    """Our own messages carry no secret, and scrub removes any anyway; anything else shows only its kind."""
    return scrub(str(exc)) if isinstance(exc, (core.IntegrationError, SecretError)) else type(exc).__name__
