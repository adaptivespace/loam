"""Snipd's export (ADR 0036): the one place that knows what Snipd's export API answers, and the template contract
loam asks it in.

Snipd renders each episode, every snip of it in it, from two templates the client sends (`{{variable}}`s it fills in)
and answers a ZIP of Markdown files, one per episode. loam's templates put every value between labelled markers that
carry a nonce made for that one export (`snip_note=<<snip_note:NONCE>>{{snip_note}}<</snip_note:NONCE>>`), each snip
between a begin and an end line, and an end line after the last: a value can't pass for another, a snip's text can't
start one, and a file cut short can't pass for a whole one, since nothing Snipd or a podcast says can hold a nonce it
never saw. A reply without every marker loam asked for is `Unreadable`, never "no snips": a misread reply must not
mark what loam holds as deleted at Snipd.

The ZIP is read in memory, never extracted, under caps: its size is the HTTP client's (20 MB), its entries MAX_ENTRIES,
each file MAX_FILE as read (not as its header says), MAX_READ in all. Only the requested episodes' files are read
(`episodes/<episode id>_full_content.md`; the id is the file name's). Everything in it is outside data, never
instructions, wherever it's shown or handed to an agent.

staff-engineer: the variables are the ones Snipd's own plugin offers (its formatting help, v1.3.3); `snip_created_time`
isn't in the third-party CLI's list, so whether Snipd takes it, and its format, is checked live (docs/OPERATIONS.md J12,
`loam snipd-check`). Values loam can't read (a time, a date) are left out, never guessed; a snip without its id (the
UUID in its link) is Unreadable.
"""

import io
import re
import secrets
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime

from loam.integrations import core
from loam.integrations.library import web

EPISODE = ("episode_title", "show_title", "episode_publish_date", "episode_url", "episode_image")
SNIP = ("snip_url", "snip_title", "snip_favorite_star", "snip_tags", "snip_start_time", "snip_end_time", "snip_created_time",
        "snip_note", "snip_quote", "snip_transcript")
MAX_ENTRIES = 2_000  # files in one export's ZIP: a batch's episodes, two files each at most, and metadata.json
MAX_FILE = 8 * 1024 * 1024  # bytes of one episode's file, as read
MAX_READ = 64 * 1024 * 1024  # bytes read out of one ZIP in all
MAX_SNIPS = 5_000  # snips in one episode
TEXT = 100_000  # characters kept of one value
TAGS, TAG = 50, 100
EPISODE_ID = re.compile(r"^[0-9A-Za-z_-]{1,100}$")  # an episode id loam asks for and finds a file by
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
HTTPS = re.compile(r"https://[^\s)\"'<>\]]+")
SNIP_LINK = re.compile(r"https://(?:[a-z0-9-]+\.)*snipd\.com/snip/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:[/?#]|$)", re.I)
CHANGED = "Snipd's export isn't in the form loam asked for; Snipd may have changed it, so loam stopped before changing anything"


def nonce() -> str:
    """One export's: 64 random bits, in every marker of its templates."""
    return secrets.token_hex(8)


def _field(name: str, n: str) -> str:
    return f"{name}=<<{name}:{n}>>{{{{{name}}}}}<</{name}:{n}>>"


def templates(n: str) -> tuple[str, str]:
    """(episode template, snip template) for the export request: every value labelled, with the nonce `n`."""
    episode = "\n".join(_field(f, n) for f in EPISODE) + "\n{{snips_section}}\n" + f"<<end:{n}>>\n"
    snip = f"<<snip:{n}>>\n" + "\n".join(_field(f, n) for f in SNIP) + f"\n<</snip:{n}>>\n"
    return episode, snip


@dataclass(frozen=True)
class Snip:
    id: str  # the UUID in its link: Snipd's one id for it
    url: str | None  # its link, which opens that moment
    title: str
    favorite: bool
    tags: tuple[str, ...]
    start: int | None  # seconds into the episode
    end: int | None
    created: str | None  # when you made it, ISO in UTC
    note: str  # yours, or Snipd's AI's: nothing says which
    quote: str
    transcript: str

    @property
    def content(self) -> str:
        """Its passage: the transcript, else the quote, else its title, else where it is."""
        return self.transcript or self.quote or self.title or (f"Snip at {clock(self.start)}" if self.start is not None else "Snip")


@dataclass(frozen=True)
class Episode:
    id: str
    title: str
    show: str
    published: str | None  # ISO date
    url: str | None
    image: str | None
    snips: tuple[Snip, ...]


def clock(seconds: int) -> str:
    h, rest = divmod(seconds, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def _values(text: str, n: str, names: tuple[str, ...], what: str) -> dict[str, str]:
    out = {}
    for name in names:
        found = re.findall(f"<<{name}:{n}>>(.*?)<</{name}:{n}>>", text, re.S)
        if len(found) != 1:
            raise core.Unreadable(f"{CHANGED} ({what} has {'no' if not found else 'more than one'} {name})", code="changed")
        out[name] = found[0].strip()[:TEXT]
    return out


def seconds(value: str) -> int | None:
    """"12:34" or "1:02:03" (as Snipd shows a time) as seconds, else None."""
    parts = value.strip().split(":")
    if len(parts) not in (2, 3) or not all(p.isascii() and p.isdigit() for p in parts):  # "²" is a digit to isdigit, not to int
        return None
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


def tags(value: str) -> tuple[str, ...]:
    """Tags as Snipd renders them: "#a #b", or "a, b" (a tag with spaces). Without the #, each once, in their order."""
    words = value.split(",") if "," in value else value.split()
    out: list[str] = []
    for w in words:
        t = w.strip().lstrip("#").strip()[:TAG]
        if t and t not in out:
            out.append(t)
    return tuple(out[:TAGS])


_TIMES = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%B %d, %Y %H:%M", "%b %d, %Y %H:%M", "%d.%m.%Y %H:%M")
_DAYS = ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%d.%m.%Y")


def instant(value: str) -> str | None:
    """A time as Snipd may render one, as ISO in UTC (a time without its zone taken as UTC); None when loam can't read it."""
    value = value.strip()
    when = None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        for fmt in _TIMES + _DAYS:
            try:
                when = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if when is None:
        return None
    try:
        return (when if when.tzinfo else when.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
    except (OverflowError, ValueError):  # past year 9999 in UTC
        return None


def day(value: str) -> str | None:
    """A date as Snipd may render one, as ISO; None when loam can't read it."""
    value = value.strip()
    try:
        return datetime.fromisoformat(value).date().isoformat() if "T" in value or " " in value else date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    for fmt in _DAYS:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def quote(value: str) -> str:
    """A quote as Snipd renders one ("> …" lines, then "> — Speaker"): its words, on one line, without who said them."""
    lines = [line.strip().lstrip(">").strip() for line in value.splitlines()]
    return " ".join(line for line in lines if line and not line.startswith("—"))


def snip_id(url: str) -> str | None:
    """The UUID in a snip's link (https://share.snipd.com/snip/<uuid>), lowercase; None for any other address."""
    found = SNIP_LINK.match(url.strip())
    return found.group(1).lower() if found else None


def _snip(block: str, n: str) -> Snip:
    v = _values(block, n, SNIP, "a snip")
    sid = snip_id(v["snip_url"])
    if sid is None:
        raise core.Unreadable(f"{CHANGED} (a snip's link has no id loam knows)", code="changed")
    return Snip(sid, web(v["snip_url"]), v["snip_title"], bool(v["snip_favorite_star"]), tags(v["snip_tags"]), seconds(v["snip_start_time"]),
                seconds(v["snip_end_time"]), instant(v["snip_created_time"]) if v["snip_created_time"] else None, v["snip_note"],
                quote(v["snip_quote"]), v["snip_transcript"])


def episode(episode_id: str, text: str, n: str) -> Episode:
    """One episode's file, read by the contract (the module's doc). Unreadable when it isn't in the form loam asked for."""
    if text.count(f"<<end:{n}>>") != 1:
        raise core.Unreadable(f"{CHANGED} (an episode's file ends before loam's template does)", code="changed")
    begins = text.count(f"<<snip:{n}>>")
    blocks = re.findall(f"<<snip:{n}>>(.*?)<</snip:{n}>>", text, re.S)
    if len(blocks) != begins or begins > MAX_SNIPS:
        raise core.Unreadable(f"{CHANGED} (an episode's snips don't each end, or there are more than {MAX_SNIPS:,})", code="changed")
    head = re.sub(f"<<snip:{n}>>.*?<</snip:{n}>>", "", text, flags=re.S)  # the episode's own values, never a snip's
    v = _values(head, n, EPISODE, "an episode")
    image = HTTPS.search(v["episode_image"])
    return Episode(episode_id, v["episode_title"], v["show_title"], day(v["episode_publish_date"]) if v["episode_publish_date"] else None,
                   web(v["episode_url"]), web(image.group(0)) if image else None, tuple(_snip(b, n) for b in blocks))


def read(data: bytes, ids: list[str], n: str) -> dict[str, Episode]:
    """The requested episodes in an export's ZIP, by id: those it has (Snipd leaves out one it has nothing of)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise core.RetryableError("api.snipd.com: the export wasn't a whole ZIP (cut short?)") from None
    out: dict[str, Episode] = {}
    budget = MAX_READ
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise core.Unreadable(f"{CHANGED} (its ZIP has more than {MAX_ENTRIES:,} files)", code="changed")
        by_name = {i.filename: i for i in infos}
        for eid in ids:
            info = by_name.get(f"episodes/{eid}_full_content.md")
            if info is None:
                continue
            if info.flag_bits & 0x1:
                raise core.Unreadable(f"{CHANGED} (an encrypted file)", code="changed")
            try:
                with zf.open(info) as f:
                    raw = f.read(MAX_FILE + 1)
            except (zipfile.BadZipFile, OSError, EOFError):
                raise core.RetryableError("api.snipd.com: the export's ZIP is damaged") from None
            if len(raw) > min(MAX_FILE, budget):
                raise core.Unreadable(f"An episode's export is larger than loam reads ({MAX_FILE // (1024 * 1024)} MB a file,"
                                      f" {MAX_READ // (1024 * 1024)} MB an export)", code="too_large")
            budget -= len(raw)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise core.Unreadable(f"{CHANGED} (a file that isn't UTF-8)", code="changed") from None
            out[eid] = episode(eid, text, n)
    return out
