"""The `reader-inbox` kind (ADR 0027): the Reader's own mailbox, used for nothing else. Each mail in its folder
becomes a document in loam's library, and the mail is then deleted. This module speaks IMAP and reads a mail; what a
run does with them, and when, is loam.reader_inbox's.

**Never a channel** (ADR 0009). The kind has no `channel`, `send` or `fetch_body`, so the gateway can't make it an
account: nothing can grant it, `/me` never lists it, no message of it is stored, and nothing it brings wakes anyone.
It's set in the Reader's settings (`page`), or connected from Settings → Setup, never in Settings → Sources, and stores no
items of its own: what it brings is the library's.

**It deletes, so it has its own guard.** It reuses the email connector's IMAP client and parsing (loam.integrations
.imap_smtp), with its own pair of guarded imaplib classes (`Mailbox.clients`), never the connector's: those stay read-only
by construction, and these allow, besides the reads, SELECT, `UID STORE <set> +FLAGS.SILENT (\\Deleted)`, `UID EXPUNGE
<set>` and EXPUNGE, and nothing else. A mail is fetched with BODY.PEEK[], as the connector does.

**Deleting** (`Mailbox.delete`): \\Deleted, then `UID EXPUNGE` of exactly those mails where the server has UIDPLUS.
Without it, plain EXPUNGE removes every mail marked \\Deleted in the folder, so it's sent only while each of them is one
whose document is in the library (`ours`); otherwise the mails stay marked, and a later run expunges them.

**A mail is read in linear time.** Its sender writes it, and a regular expression that backtracks over it would hold
the GIL for minutes. So nothing here runs a pattern with unbounded backtracking over a mail: its links are found in the
sanitised HTML (nh3's output: every tag closed, every value quoted) by plain string search (`_links`), and its words by
`_VIEW`, whose gaps are bounded, with an address looked for only in a short window after them.

The user is part of the config (it's what the owner confirms, with the host and folder: loam.reader_inbox); the
password is a SecretStore reference, `imap_password`, as an email account's.
"""

import hashlib
import html as entities
import imaplib
import json
import re
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from loam.integrations import core, imap_smtp
from loam.integrations.core import ConfigError
from loam.integrations.html import html_text, sanitize, substack_post, too_complex
from loam.integrations.imap_smtp import WriteRefused, uid_set

SOURCE_TEXT = 1_000_000  # characters of a mail's text looked through for its "view online" link
LINKS_MAX, WORDS_MAX, URL_MAX = 2000, 500, 2000  # links looked at; characters of a link's words, of an address
_VIEW = re.compile(r"\b(view|read|open|see)\b[^.<>\n]{0,30}?\b(online|in (your |a |the )?browser|on the web|web version)\b|\bweb ?version\b"
                   r"|\bim browser\b|\bonline (ansehen|lesen|anzeigen)\b", re.I)
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_TAG = re.compile(r"<[^>]*>")
_HREF = re.compile(r'\bhref="([^"]*)"')
# A link that leaves a newsletter's list, by its words or its address: in English, Dutch, German or French.
_UNSUBSCRIBE = re.compile(r"\bunsubscribe|\bopt[ -]?out\b|\bafmelden\b|\buitschrijven\b|\babmelden\b|\babbestellen\b|\bd[ée]sabonner|\bd[ée]sinscri",
                          re.I)
_ANGLED = re.compile(r"<([^<>\s]{1,2000})>")
UNSUBSCRIBE_TAIL = 200_000  # characters at a mail's end looked through for an unsubscribe link: it's in the footer


class ReaderInboxConfig(BaseModel):
    """Where the mailbox is, who logs in, and the folder whose mail becomes documents. Not secret; the password is."""

    model_config = ConfigDict(extra="forbid")
    imap_host: imap_smtp.Host
    imap_port: imap_smtp.Port = 993
    imap_tls: Literal["tls", "starttls"] = "tls"
    user: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320, pattern=r"^\S+$")]
    folder: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\r\n\x00]+$")] = "INBOX"

    @field_validator("imap_tls", mode="before")
    @classmethod
    def _plain_text_refused(cls, v):
        return imap_smtp._tls(v)


def _config(config: dict | ReaderInboxConfig) -> ReaderInboxConfig:
    return config if isinstance(config, ReaderInboxConfig) else ReaderInboxConfig.model_validate(config)


def mailbox_key(config: dict | ReaderInboxConfig) -> str:
    """Which mailbox this is, as loam keeps the owner's confirmation for it: the user, the host and the folder, each
    apart (a user or folder may have `@` or `/` in it). Port, TLS and the password may change without asking again."""
    c = _config(config)
    return json.dumps([c.user, c.imap_host, c.folder])


def mailbox_name(config: dict | ReaderInboxConfig) -> str:
    """The mailbox as the owner is shown it, and confirms it: user@host/folder."""
    c = _config(config)
    return f"{c.user}@{c.imap_host}/{c.folder}"


# --- IMAP: the connector's reads, and deleting ---------------------------------------------------------------------


def allowed(name: str, args: tuple) -> None:
    """Raise WriteRefused unless the command is one of the connector's reads (imap_smtp.allowed) or what deleting a
    stored mail takes: SELECT, \\Deleted set by UID STORE, UID EXPUNGE and EXPUNGE. The one place that decides it here."""
    text = [a.decode("latin-1") if isinstance(a, bytes) else str(a) for a in args if a is not None]
    upper = name.upper()
    if upper in ("SELECT", "EXPUNGE"):
        return
    sub = text[0].upper() if upper == "UID" and text else ""
    if sub == "STORE":
        if len(text) != 4 or [t.upper() for t in text[2:]] != ["+FLAGS.SILENT", "(\\DELETED)"]:
            raise WriteRefused(f"IMAP UID STORE {' '.join(text[2:])}: only +FLAGS.SILENT (\\Deleted) is allowed")
        return
    if sub == "EXPUNGE":
        return
    imap_smtp.allowed(name, args)


class _Guard:
    def _command(self, name, *args):
        allowed(name, args)
        return super()._command(name, *args)


class _Imap(_Guard, imaplib.IMAP4):
    pass


class _ImapTls(_Guard, imaplib.IMAP4_SSL):
    pass


class Mailbox(imap_smtp.Session):
    """One logged-in connection to the Reader's mailbox, with this module's guard."""

    clients = (_Imap, _ImapTls)

    @staticmethod
    def user(ctx: core.Ctx) -> str:
        return ctx.config.user

    @property
    def uidplus(self) -> bool:
        return "UIDPLUS" in self.client.capabilities

    def find(self, folder: str) -> str:
        """The folder's name as the server has it (IMAP's modified UTF-7 for a name that isn't ASCII), by its name as
        shown; INBOX in any case."""
        for raw, shown in self.folders():
            if raw == folder or shown == folder or (raw.upper() == "INBOX" and folder.upper() == "INBOX"):
                return raw
        raise ConfigError(f"{self.host}: there's no folder {folder} for this login")

    def search(self, criterion: str) -> set[int]:
        data = self._run("SEARCH", self.client.uid, "SEARCH", criterion)
        return {int(n) for line in data if line for n in re.findall(rb"\d+", line.split(b"(")[0])}

    def delete(self, uids: Iterable[int], ours: set[int]) -> set[int]:
        """Mark these mails \\Deleted and expunge them: with UID EXPUNGE, exactly these; without UIDPLUS, by EXPUNGE,
        and only while every mail marked \\Deleted in the folder is in `ours` (in the library), as EXPUNGE takes them
        all. Returns the mails that hold them back, marked \\Deleted by another client and not in the library: while
        there are any, these stay marked."""
        ordered = sorted(set(uids))
        for start in range(0, len(ordered), 500):
            self._run("STORE", self.client.uid, "STORE", uid_set(ordered[start:start + 500]), "+FLAGS.SILENT", "(\\Deleted)")
        if not ordered:
            return set()
        if self.uidplus:
            for start in range(0, len(ordered), 500):
                self._run("EXPUNGE", self.client.uid, "EXPUNGE", uid_set(ordered[start:start + 500]))
            return set()
        # staff-engineer: another client marking a mail \Deleted between this SEARCH and the EXPUNGE loses it with
        # ours. Accepted on a server without UIDPLUS, for a mailbox that is the Reader's alone.
        if others := self.search("DELETED") - ours:
            return others
        self._run("EXPUNGE", self.client.expunge)
        return set()


@contextmanager
def session(ctx: core.Ctx) -> Iterator[Mailbox]:
    box = Mailbox(ctx)
    try:
        yield box
    finally:
        box.close()


class _Looking(Mailbox):
    """The Reader's mailbox through the email connector's read-only clients (imap_smtp's guard: no SELECT, STORE or
    EXPUNGE): what Test and Settings → Setup's check sign in with, so neither can delete, whatever mailbox it is."""

    clients = imap_smtp.Session.clients


def looked_at(ctx: core.Ctx) -> tuple[imap_smtp.Folder, bool]:
    """Sign in read-only and open the folder with EXAMINE, changing nothing: the folder, and whether the server has
    UIDPLUS. Raises as the login or the folder fails."""
    box = _Looking(ctx)
    try:
        return box.examine(box.find(ctx.config.folder)), box.uidplus
    finally:
        box.close()


# --- a mail, as a document ---------------------------------------------------------------------------------------------


class Unreadable(Exception):
    """This mail can't become a document; the message says why, in loam's words."""


@dataclass(frozen=True)
class Newsletter:
    key: str  # `sha256:` of its Message-ID, From address, Date, Subject and text: the same mail, the same key
    title: str
    author: str | None
    site_name: str | None
    saved_at: datetime
    url: str | None  # its "view online" link
    html: str  # sanitised (loam.integrations.html.sanitize); the library sanitises whatever it's given again
    sender: str | None = None  # its From address, lowercase: a Desk spark's sources name a newsletter by it
    unsubscribe: dict | None = None  # how to leave its list (`unsubscribe_of`): its List-Unsubscribe headers' https and mailto


def paragraphs(text: str) -> str:
    """A plain-text mail as HTML: a paragraph per block of lines, a line break per line, its web addresses linked."""
    def block(lines: str) -> str:
        return "<br>".join(_URL.sub(lambda m: f'<a href="{m[0]}">{m[0]}</a>', entities.escape(line, quote=False)) for line in lines.split("\n"))
    return "".join(f"<p>{block(b.strip())}</p>" for b in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n")) if b.strip())


def _links(clean: str):
    """(address, words) of each http(s) link in sanitised HTML, in one pass of string search: nh3 writes every tag
    closed and every attribute quoted, with `<`, `>` and `"` escaped inside values, and never nests links."""
    at = 0
    for _ in range(LINKS_MAX):
        start = clean.find("<a ", at)
        end = clean.find(">", start) if start >= 0 else -1
        close = clean.find("</a>", end) if end >= 0 else -1
        if close < 0:
            return
        href = _HREF.search(clean, start, end)
        if href and href[1].startswith(("http://", "https://")):
            yield entities.unescape(href[1]), entities.unescape(_TAG.sub(" ", clean[end + 1:min(close, end + 1 + WORDS_MAX)]))
        at = close + 4


def view_online(clean: str, text: str) -> str | None:
    """The mail's "view online" link: a link in its sanitised HTML whose words say so, else such words in its text with
    an address after them on the same line."""
    for href, words in _links(clean[:SOURCE_TEXT]):
        if _VIEW.search(words):
            return href
    for n, m in enumerate(_VIEW.finditer(text, 0, SOURCE_TEXT)):
        line = text[m.end():m.end() + 60].split("\n", 1)[0]
        found = [i for i in (line.find("http://"), line.find("https://")) if i >= 0]
        url = _URL.match(text, m.end() + min(found), m.end() + min(found) + URL_MAX) if found else None
        if url:  # a bare "http://" is no address: the next candidate
            return url[0]
        if n == LINKS_MAX:
            return None
    return None


def _sender(msg) -> tuple[str | None, str | None]:
    """(display name, address) of From."""
    try:
        found = getattr(msg.get("From"), "addresses", ()) or ()
    except Exception:  # a header the parser can't make sense of
        found = ()
    if not found:
        return None, None
    name, address = (found[0].display_name or "").strip() or None, (found[0].addr_spec or "").strip().lower() or None
    return name, address if address and "@" in address else None


def unsubscribe_of(list_unsubscribe: str | None, list_unsubscribe_post: str | None) -> dict | None:
    """How to leave a newsletter's list, from its headers (RFC 2369, RFC 8058): the first https address and the first
    mailto of List-Unsubscribe, each in angle brackets, and whether the sender takes RFC 8058's One-Click POST at that
    https address. None when it names neither. Data from the sender, like everything in a mail: loam only ever POSTs
    One-Click to the address, by the public fetch's rules, and hands the rest to you to open."""
    found = [u.strip() for u in _ANGLED.findall((list_unsubscribe or "")[:4000])]
    https = next((u for u in found if u.lower().startswith("https://") and len(u) <= URL_MAX), None)
    mailto = next((u for u in found if u.lower().startswith("mailto:") and "@" in u and len(u) <= 1000), None)
    if not https and not mailto:
        return None
    one_click = bool(https) and " ".join((list_unsubscribe_post or "").split()).lower() == "list-unsubscribe=one-click"
    return {"https": https, "mailto": mailto, "one_click": one_click}


def unsubscribe_link(clean: str) -> str | None:
    """A link in a newsletter's sanitised HTML whose words or address say unsubscribe: for a mail from before its
    headers were kept. Looked for in its last UNSUBSCRIBE_TAIL characters, where a footer is."""
    for href, words in _links(clean[-UNSUBSCRIBE_TAIL:]):
        if href.startswith("https://") and len(href) <= URL_MAX and (_UNSUBSCRIBE.search(words) or _UNSUBSCRIBE.search(href)):
            return href
    return None


def newsletter(raw: bytes, arrived: datetime, now: datetime) -> Newsletter:
    """What becomes of a mail: its subject the title, its sender's name the author and their domain the site,
    its Date when it was saved (never after `now`; else when it arrived), its "view online" link the document's URL,
    its HTML part the text, else its plain part as paragraphs. Unreadable when it has neither. A Substack mail's text
    is its post alone (html.substack_post), its "view online" link found in the whole mail first."""
    try:
        msg = imap_smtp._parse(raw)
        body = msg.get_body(preferencelist=("html", "plain"))
    except Exception:
        raise Unreadable("loam couldn't read this mail") from None
    if body is None:
        raise Unreadable("it has no text, only attachments or nothing")
    try:
        content = body.get_content()
    except Exception:
        content = (body.get_payload(decode=True) or b"").decode("utf-8", "replace")
    content = content if isinstance(content, str) else ""
    is_html = body.get_content_subtype() == "html"
    html = content if is_html else paragraphs(content)
    if too_complex(html):
        raise Unreadable("it's too complex to read safely")
    # Without what a mail client never shows (its preheader). The library sanitises it again (nh3 is idempotent):
    # every way in hands it the same.
    clean = sanitize(html, mail=True)
    words = html_text(clean)
    if not words.strip() and "<img" not in clean:
        raise Unreadable("its text is empty")
    name, address = _sender(msg)
    subject, date, message_id = imap_smtp._header(msg, "Subject"), imap_smtp._header(msg, "Date"), imap_smtp._ids(imap_smtp._header(msg, "Message-ID"))
    try:
        saved = parsedate_to_datetime(date) if date else None
        saved = saved.astimezone(UTC) if saved and saved.tzinfo else None
    except (TypeError, ValueError):
        saved = None
    # The mail itself is the key, not its Message-ID alone: a sender that reuses one for another issue still gets two
    # documents. The same mail (a crash before its delete, a copy sent to another alias) gets the same key.
    key = "sha256:" + hashlib.sha256(json.dumps([message_id[0] if message_id else None, address, date, subject, content]).encode()).hexdigest()
    leave = unsubscribe_of(imap_smtp._header(msg, "List-Unsubscribe"), imap_smtp._header(msg, "List-Unsubscribe-Post"))
    return Newsletter(key, subject or "", name or address, address.rsplit("@", 1)[1] if address else None, min(saved or arrived, now),
                      view_online(clean, words if is_html else content), substack_post(clean), address, leave)


def headers(raw: bytes) -> tuple[str | None, str | None, str | None]:
    """(subject, From address, Date) of a mail that failed, as far as they can be read: for the Reader's settings."""
    try:
        msg = imap_smtp._parse(raw)
        return imap_smtp._header(msg, "Subject"), _sender(msg)[1], imap_smtp._header(msg, "Date")
    except Exception:
        return None, None, None


# --- the kind -------------------------------------------------------------------------------------------------------


class ReaderInbox:
    name = "reader-inbox"
    capabilities = frozenset({"read"})
    item_type = "reading"
    sync_mode = "delta"
    Config = ReaderInboxConfig
    secret_fields = ("imap_password",)
    single = "the Reader has one inbox"
    page = "the Reader's settings"  # set there, never in Settings → Sources (core.in_sources)
    own_run = True  # engine.run_integration calls `run`, never `pull`: it writes into the library

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        """Signs in read-only (`looked_at`) and opens the folder, changing nothing, so Settings → Setup's check (ADR 0062) fails as the
        login or the folder does. No sources: what it brings is the library's."""
        looked_at(ctx)
        return []

    def pull(self, ctx: core.Ctx, source: core.SourceState, window: core.Window) -> core.PullResult:
        raise ConfigError("the Reader's mailbox runs as a whole (loam.reader_inbox)")  # never called: `own_run`

    def check(self, ctx: core.Ctx) -> list[tuple[bool, str]]:
        """Test: it logs in and counts the folder's mails, changing nothing."""
        try:
            folder, plus = looked_at(ctx)
        except Exception as exc:
            return [(False, imap_smtp._safe(exc))]
        n = folder.exists
        return [(True, f"Signed in as {ctx.config.user}: {n} mail{'' if n == 1 else 's'} in {ctx.config.folder}"
                       + ("" if plus else "; the server has no UIDPLUS, so loam expunges only while every mail marked deleted there is in your library"))]

    @staticmethod
    def run(env, integration_id: int, trigger: str, cancelled: threading.Event | None = None):
        """A run is the inbox's own (engine.run_integration calls it instead of pulling): it writes into the library."""
        from loam import reader_inbox  # the run's; it imports the library and this module
        return reader_inbox.run(env, integration_id, trigger, cancelled)
