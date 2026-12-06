"""The `granola` kind (ADR 0021): your Granola meeting notes, each kept in loam for good. Granola shows only the
last 30 days on its free plan; loam keeps what it fetched after Granola stops listing it, so nothing here ever deletes.

loam talks to Granola's MCP server (https://mcp.granola.ai/mcp, streamable HTTP, JSON-RPC 2.0) as a minimal client
of its own, over the contract's HttpClient (its timeout, 20 MB cap and host-only errors), not the `mcp` SDK (async,
and its own HTTP stack). One session a run: `initialize` (our protocolVersion; the server's must be one loam knows),
`notifications/initialized`, then `tools/call`. The server answers JSON or an SSE stream; a 404 with a session open
means it forgot it, so loam opens a new one, once. The access token comes from the login loam holds (loam.granola,
`Ctx.login`); a 401 makes it refresh once and try again, and a second 401 needs you (AuthError). A 403 refuses what
was asked (a scope, the plan), not the login: a failure like any other, with Granola's reason.

The tools' answers, as recorded on 2026-10-27 (ADR 0021): text with XML-like markup, not JSON, except
`get_account_info`'s. `list_meetings` pages through a time range (`next_cursor`); `get_meetings` takes up to 10 ids and
answers each meeting's participants, private notes and summary (Markdown, not escaped: a summary may hold anything,
`</summary>` too). Attribute values are XML-escaped. The meeting id is required; every other field is taken if it's
there. An answer that doesn't parse is an error of its own (Granola changed shape), not one that needs you.

A run lists the whole 30-day window, then fetches the details of each meeting that is new, whose listing changed (its
`updated_at`), or that is from the last BACKSTOP days (Granola still writes its notes after a meeting), at most
FETCH_CALLS calls of BATCH a run, newest first: a first sync takes a few runs, a minute apart (`behind`). The cursor
holds a hash of each meeting's listing as last fetched, for PRUNE days. A night missed is caught up while the window
still lists it.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html import unescape
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, field_validator

from loam.integrations.core import (
    AuthError, ConfigError, Ctx, IntegrationError, Item, PullResult, RetryableError, SourceInfo, SourceState, Window,
)

MCP_URL = "https://mcp.granola.ai/mcp"  # pinned: the access token goes nowhere else (never from config or discovery)
PROTOCOL = "2025-06-18"
PROTOCOLS = ("2025-03-26", "2025-06-18", "2025-11-25")  # the versions whose streamable HTTP this client speaks
SOURCE_ID = "meetings"
BATCH = 10  # ids per get_meetings call, Granola's limit
FETCH_CALLS = 4  # get_meetings calls a run: 40 meetings, well inside Granola's ~100 requests a minute
PAGE, PAGES = 100, 20  # list_meetings' limit on the free plan; pages a run, at most
BACKSTOP = timedelta(days=3)
STALE = timedelta(days=20)  # no meeting this recent in the window: a warning, well before Granola's 30-day wall
PRUNE = timedelta(days=40)
TITLE_MAX = 500
SHAPE = "Granola's answer changed shape; loam needs an update to read it"
MISSING = "Granola: loam holds no login for it; scripts/granola-login.sh signs in"
EXPIRED = "Granola: the sign-in stopped working; scripts/granola-login.sh signs in again"


class GranolaConfig(BaseModel):
    """When the nightly sync runs, loam's local time (LOAM_TIMEZONE). There's no address: Granola's are pinned.
    Where each meeting is filed (loam.meetings, PR B of an earlier issue): `vault_id` the vault (None: nowhere, the meetings stay
    in loam only), `folder` in it, and the `tag_rules` that tag each file (none matching: the integration's default
    tags), one a line, `domain example.com: #work` or `title mentoring: #personal #mentoring`."""

    model_config = ConfigDict(extra="forbid")

    sync_at: str = "19:30"
    vault_id: int | None = None
    folder: str = "Transcripts"
    tag_rules: list[str] = []

    @field_validator("sync_at")
    @classmethod
    def _hhmm(cls, value: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value.strip()):
            raise ValueError("use HH:MM, e.g. 19:30")
        return value.strip()

    @field_validator("folder")
    @classmethod
    def _folder(cls, value: str) -> str:
        from loam.integrations.vault import clean_path  # the vault's own rule for a path in it
        return clean_path(value.strip().strip("/"))

    @field_validator("tag_rules")
    @classmethod
    def _rules(cls, value: list[str]) -> list[str]:
        from loam import meetings  # its parser is the one that applies them
        meetings.parse_rules(value)  # a ValueError names the line
        return [line.strip() for line in value if line.strip()]


# --- the MCP session ------------------------------------------------------------------------------------------------


class ToolFailed(IntegrationError):
    """A tool answered an error (`isError`) that isn't a rate limit: about what was asked, so a batch is asked one by one."""


def _rpc(res: httpx.Response, rid: int) -> dict:
    """The JSON-RPC answer with this id, from a JSON body or an SSE stream (its `data:` events).

    staff-engineer: HttpClient reads the whole body before it returns, so a server that keeps an SSE stream open after
    the answer costs the 30 s timeout and the run fails as retryable. Granola's ends the stream (recorded 2026-10-27);
    reading events as they come is the upgrade if that changes."""
    try:
        if res.headers.get("content-type", "").startswith("text/event-stream"):
            for event in res.text.replace("\r\n", "\n").split("\n\n"):
                data = "\n".join(line[5:].removeprefix(" ") for line in event.split("\n") if line.startswith("data:"))
                if data and isinstance(found := json.loads(data), dict) and found.get("id") == rid:
                    return found
            raise ValueError("no answer")
        found = res.json()
    except ValueError:
        raise IntegrationError(SHAPE) from None
    if not isinstance(found, dict) or found.get("id") != rid:
        raise IntegrationError(SHAPE)
    return found


class Session:
    def __init__(self, ctx: Ctx):
        if ctx.login is None:
            raise ConfigError(MISSING)
        self.ctx, self.sid, self.version, self.n = ctx, None, None, 0
        self.structured = False  # whether a tool answered structuredContent (check() says which)

    def _post(self, body: dict) -> httpx.Response:
        def send(token: str) -> httpx.Response:
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
            if self.version:
                headers["MCP-Protocol-Version"] = self.version
            if self.sid:
                headers["Mcp-Session-Id"] = self.sid
            return self.ctx.http.request("POST", MCP_URL, headers=headers, content=json.dumps(body), own=(401, 403))
        token = self.ctx.login(None)
        res = send(token)
        if res.status_code == 401:  # the token was refused before it expired: a fresh one, once; refused again needs you
            res = send(self.ctx.login(token))
            if res.status_code == 401:
                raise AuthError(EXPIRED)
        if res.status_code == 403:  # a refusal of what was asked (a scope, the plan), not of the login: no new sign-in helps
            why = " ".join((res.headers.get("www-authenticate") or res.text).split())[:200]
            raise IntegrationError("mcp.granola.ai: refused (HTTP 403)" + (f": {why}" if why else ""))
        return res

    def request(self, method: str, params: dict, retry: bool = True) -> dict:
        self.n += 1
        res = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        if res.status_code == 404 and self.sid and retry:  # the server forgot the session: a new one, once
            self.open()
            return self.request(method, params, retry=False)
        if res.status_code != 200:
            raise RetryableError(f"mcp.granola.ai: {method} answered HTTP {res.status_code}")
        if method == "initialize":
            self.sid = res.headers.get("mcp-session-id")
        answer = _rpc(res, self.n)
        if "error" in answer or not isinstance(answer.get("result"), dict):
            raise IntegrationError(f"mcp.granola.ai: {method} failed")
        return answer["result"]

    def open(self) -> "Session":
        self.sid = self.version = None
        result = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "loam", "version": "1"}})
        if result.get("protocolVersion") not in PROTOCOLS:  # retried: a loam that knows it picks up on its own
            raise IntegrationError("Granola's MCP server speaks a protocol version loam doesn't know; loam needs an update")
        self.version = result["protocolVersion"]
        res = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if res.status_code not in (200, 202, 204):
            raise RetryableError(f"mcp.granola.ai: initialized answered HTTP {res.status_code}")
        return self

    def tool(self, name: str, arguments: dict) -> Any:
        """A tool's answer: its structuredContent when it has one, else its text."""
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        text = "\n".join(c["text"] for c in result.get("content") or [] if isinstance(c, dict) and isinstance(c.get("text"), str))
        if result.get("isError"):
            if re.search(r"rate.?limit|too many requests", text, re.IGNORECASE):
                raise RetryableError("mcp.granola.ai: too many requests")
            raise ToolFailed(f"mcp.granola.ai: {name} failed")
        if result.get("structuredContent") is not None:
            self.structured = True
            return result["structuredContent"]
        return text

    def tools(self) -> list[str]:
        return sorted(t["name"] for t in self.request("tools/list", {}).get("tools") or [] if isinstance(t, dict) and isinstance(t.get("name"), str))


# --- reading the answers -------------------------------------------------------------------------------------------

ATTR = re.compile(r'([A-Za-z_][\w-]*)="([^"]*)"')
HEADER = re.compile(r'^\s*<meeting\s+id="[^"]*"[^>\n]*>\s*$', re.MULTILINE)
MEETINGS_DATA = re.compile(r"<meetings_data\b([^>]*)>")
MEETING_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
PERSON = re.compile(r"^(.*?)\s*(\((note creator)\))?\s*(\(([^()\s]+@[^()\s]+)\))?$")
EMAIL = re.compile(r"[^()\s@]+@[^()\s@]+")


def _attrs(tag: str) -> dict[str, str]:
    return {k: unescape(v) for k, v in ATTR.findall(tag)}


def _when(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value).astimezone(UTC) if value else None
    except ValueError:
        return None


def _between(text: str, start: str, end: str, last: bool = False) -> str | None:
    i = text.find(start)
    if i < 0:
        return None
    j = text.rfind(end) if last else text.find(end, i + len(start))
    return text[i + len(start):j] if j > i else None


def _people(text: str, me: str | None) -> list[dict]:
    """Every participant, one a line: `Name (note creator) (email)`, `Name (email)`, an email or just a name. `me`: you.
    Only the participants element before the notes and the summary counts: those may hold anything, a list of them too."""
    ends = [i for i in (text.find("<private_notes"), text.find("<summary>")) if i >= 0]
    block = _between(text[:min(ends, default=len(text))], "<known_participants", "</known_participants>") or ""
    out = []
    for line in block.partition(">")[2].splitlines():
        m = PERSON.match(unescape(line.strip()))
        if m and (m.group(1) or m.group(5)):
            email = m.group(5) or (m.group(1) if EMAIL.fullmatch(m.group(1)) else None)
            out.append({"name": m.group(1) or email, "email": email, **({"creator": True} if m.group(3) else {}),
                        **({"me": True} if email and me and email.casefold() == me.casefold() else {})})
    return out


@dataclass
class Listed:
    id: str
    title: str
    meeting_at: datetime | None
    attrs: dict[str, str]
    people: list[dict] = field(default_factory=list)

    @property
    def hash(self) -> str:
        """What a change in Granola's listing shows: any attribute (`updated_at` above all) or a participant."""
        return hashlib.sha256(json.dumps([self.attrs, self.people], sort_keys=True).encode()).hexdigest()[:16]


def _data(text: str) -> tuple[str, dict[str, str]]:
    """The meetings_data element's body and attributes; Granola's own preamble before it (its envelope) is left out."""
    m = MEETINGS_DATA.search(text)
    end = text.rfind("</meetings_data>")
    if m is None or end < m.end():
        raise IntegrationError(SHAPE)
    return text[m.end():end], _attrs(m.group(1))


def _segments(body: str) -> list[tuple[dict[str, str], str]]:
    """Each meeting: its header's attributes, and its text up to its last `</meeting>` before the next header."""
    heads = list(HEADER.finditer(body))
    out = []
    for i, h in enumerate(heads):
        attrs = _attrs(h.group(0))
        if not MEETING_ID.fullmatch(attrs.get("id", "")):
            raise IntegrationError(SHAPE)
        rest = body[h.end():heads[i + 1].start() if i + 1 < len(heads) else len(body)]
        out.append((attrs, rest[:rest.rfind("</meeting>")] if "</meeting>" in rest else rest))
    return out


def _count(top: dict[str, str]) -> int | None:
    return int(top["count"]) if top.get("count", "").isdigit() else None


def parse_list(text: str) -> tuple[list[Listed], str | None, str | None, int | None]:
    """list_meetings: (the meetings, the next page's cursor or None, the connected user's email, how many it says it
    lists). A listing that shows another number than it says isn't refused (pull warns): a meeting it lists wrongly is
    only asked for, and every other one would wait until it leaves the window."""
    body, top = _data(text)
    me = top.get("connected_user_email") or None
    found = [Listed(a["id"], a.get("title", ""), _when(a.get("meeting_at")), a, _people(rest, me)) for a, rest in _segments(body)]
    page = re.search(r"<pagination\b([^>]*)/?>", text[text.rfind("</meetings_data>"):])
    more = _attrs(page.group(1)) if page else {}
    return found, (more.get("next_cursor") or None) if more.get("has_more") == "true" else None, me, _count(top)


def parse_meetings(text: str, one: str | None = None) -> tuple[dict[str, tuple[dict[str, str], str]], str | None, int | None]:
    """get_meetings: ({id: (attributes, text)}, the connected user's email, how many the answer says it holds). The
    first header of an id is its own; a later one (inside a summary) is text. With `one`, the only id asked for, nothing
    is split on headers: its text runs from its first header to the last `</meeting>`, whatever lines look like one."""
    body, top = _data(text)
    me = (_between(text[:text.find("<meetings_data")], "<connected_user_email>", "</connected_user_email>") or "").strip() or None
    found: dict[str, tuple[dict[str, str], str]] = {}
    if one is not None:
        head = next((h for h in HEADER.finditer(body) if _attrs(h.group(0)).get("id") == one), None)
        if head is not None:
            rest = body[head.end():]
            found[one] = (_attrs(head.group(0)), rest[:rest.rfind("</meeting>")] if "</meeting>" in rest else rest)
    else:
        for attrs, rest in _segments(body):
            found.setdefault(attrs["id"], (attrs, rest))
    return found, unescape(me) if me else None, _count(top)


def _web(url: str | None) -> str | None:
    return url if url and url.startswith("https://notes.granola.ai/") else None


def meeting(attrs: dict[str, str], rest: str, me: str | None) -> Item:
    """One meeting as loam keeps it: every participant with name and email (you marked `me`), your private notes and
    the summary, as Markdown. Notes Granola doesn't include (another's) or that are empty say so in `notes_status`."""
    head = rest.find("<summary>")  # the notes element comes before the summary: a summary may quote one
    notes_tag = re.compile(r"<private_notes\b([^>]*?)(/?)>").search(rest, 0, head if head >= 0 else len(rest))
    notes, status, after = "", None, rest
    if notes_tag:
        status, after = _attrs(notes_tag.group(1)).get("status"), rest[notes_tag.end():]
        if not notes_tag.group(2) and "</private_notes>" in after:
            notes, _, after = after.partition("</private_notes>")
            notes = notes.strip("\n")
    summary = _between(after, "<summary>", "</summary>", last=True)
    title = " ".join(attrs.get("title", "").split())[:TITLE_MAX]
    return Item(attrs["id"], title or "Meeting", starts_at=_when(attrs.get("meeting_at")), url=_web(attrs.get("url")),
                etag=attrs.get("updated_at"), data={
                    "id": attrs["id"], "title": title, "me": me, "attendees": _people(rest, me), "notes": notes,
                    "notes_status": status, "summary": (summary or "").strip("\n"), "meeting_at": attrs.get("meeting_at"),
                    "created_at": attrs.get("created_at"), "updated_at": attrs.get("updated_at")})


# --- the cursor ---------------------------------------------------------------------------------------------------


def _load(raw: str | None) -> dict[str, list]:
    """{meeting id: [its listing's hash when last fetched, its meeting_at]}; anything unreadable starts over."""
    try:
        d = json.loads(raw or "")
        return {k: v for k, v in d["seen"].items() if isinstance(v, list) and len(v) == 2} if d.get("v") == 1 else {}
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}


class Granola:
    name = "granola"
    capabilities = frozenset({"read"})
    item_type = "meeting"
    sync_mode = "delta"
    Config = GranolaConfig
    secret_fields = ()
    single = "it holds the meetings of the one Granola account loam is signed in to"
    held_login = True  # its credential is the login loam.granola holds (Ctx.login, access), not a secret reference
    everyday_config = ("sync_at", "vault_id", "folder", "tag_rules")  # when and where it files: its host is Granola's (ADR 0061)

    @staticmethod
    def narrows(before: tuple[dict, list[str]], after: tuple[dict, list[str]]) -> bool:
        """Whether a change of (config, default tags) leaves a meeting #private before it unmarked (store.narrowed):
        loam.meetings.private_dropped, on the tag rules."""
        from loam import meetings  # it files meetings with this module's config

        return meetings.private_dropped((before[0].get("tag_rules") or [], before[1]), (after[0].get("tag_rules") or [], after[1]))

    @staticmethod
    def access(env, integration_id: int, refused: str | None = None) -> str:
        """What engine.make_ctx hands the adapter as Ctx.login: loam.granola.access."""
        from loam import granola  # the login lives there; it imports this module
        return granola.access(env, integration_id, refused)

    @staticmethod
    def forget(conn) -> None:
        """The login loam holds, and a sign-in waiting, gone (the source is deleted)."""
        from loam import granola
        granola.forget(conn)

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        """One source, your meetings, once Granola answers for the login."""
        Session(ctx).open().tool("get_account_info", {})
        return [SourceInfo(SOURCE_ID, "Meetings")]

    def check(self, ctx: Ctx) -> list[tuple[bool, str]]:
        """Who loam is signed in as, the workspace and plan, and the tools Granola offers."""
        try:
            s = Session(ctx).open()
            account = s.tool("get_account_info", {})
            if isinstance(account, str):
                account = json.loads(account)
            names = s.tools()
        except ValueError:
            return [(False, SHAPE)]
        except IntegrationError as exc:
            return [(False, str(exc))]
        ws = account.get("active_workspace") if isinstance(account.get("active_workspace"), dict) else {}
        return [(True, f"signed in as {account.get('email')}, workspace {ws.get('display_name')}, plan {account.get('mcp_plan')}"),
                (True, f"tools: {', '.join(names)}"),
                (True, f"answers as {'structuredContent' if s.structured else 'text'}")]

    def sign_out(self, ctx: Ctx) -> None:
        """Ends loam's session at Granola (disconnecting). Best effort: the caller forgets the login either way."""
        Session(ctx).open().tool("sign_out", {})

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        seen = {k: v for k, v in _load(source.cursor).items() if (_when(v[1]) or ctx.now) >= ctx.now - PRUNE}
        s = Session(ctx).open()
        listed: list[Listed] = []
        cursor = me = None
        for _ in range(PAGES):
            text = s.tool("list_meetings", {"time_range": "last_30_days", "limit": PAGE} | ({"cursor": cursor} if cursor else {}))
            if not isinstance(text, str):
                raise IntegrationError(SHAPE)
            page, cursor, me, count = parse_list(text)
            if count is not None and count != len(page):
                ctx.warn(f"Granola's listing said {count} meetings and showed {len(page)}; loam took the ones it showed")
            listed += page
            if not cursor:
                break
        else:
            ctx.warn(f"Granola listed more than {PAGES * PAGE} meetings; the rest next run")
        if not any(m.meeting_at and m.meeting_at >= ctx.now - STALE for m in listed):
            ctx.warn("Granola: no meeting in the last 20 days. If you had some, check Granola; it shows only the last 30")
        due = [m for m in sorted(listed, key=lambda m: m.meeting_at or ctx.now, reverse=True)
               if m.id not in seen or seen[m.id][0] != m.hash or (m.meeting_at or ctx.now) >= ctx.now - BACKSTOP]
        items: list[Item] = []
        # staff-engineer: a batch Granola refuses after progress is `behind` like a 429 (a run a minute, then the failure
        # backoff once a run's first batch is refused). It repeats every minute only when 10 meetings in a row are
        # refused for good, one by one too, behind a batch that always answers (10 or more meetings from the last 3
        # days): about 13 requests a minute, well inside Granola's ~100, until the 3-day window moves on.
        calls = 0
        while due and calls < FETCH_CALLS:
            batch, due = due[:BATCH], due[BATCH:]
            try:
                found = self._details(s, [m.id for m in batch], me, ctx.warn)
            except (RetryableError, ToolFailed) as exc:  # keep what was read; the rest next run (a 429 says when)
                if not calls:
                    raise
                ctx.warn(f"Granola: {exc}; the rest next run")
                due = batch + due
                break
            calls += 1
            for m in batch:
                if m.id in found:  # an id Granola doesn't answer for now is asked again while it's listed
                    items.append(found[m.id])
                    seen[m.id] = [m.hash, m.meeting_at.isoformat() if m.meeting_at else None]
        return PullResult(items=items, cursor=json.dumps({"v": 1, "seen": seen}, separators=(",", ":")), behind=bool(due))

    def _details(self, s: Session, ids: list[str], me: str | None, warn) -> dict[str, Item]:
        """The meetings with these ids; `me` the listing's connected user, for an answer that doesn't say. Each is asked
        for on its own when the batch can't be read safely: an answer with more meeting headers than it says it holds
        (one inside a summary), or a tool error (an id Granola refuses would fail them all). When some answer, one refused
        alone is skipped with a warning and asked for again while it's listed; when none does, it's the tool that fails,
        not a meeting, and so does the run (ToolFailed)."""
        one = ids[0] if len(ids) == 1 else None
        try:
            text = s.tool("get_meetings", {"meeting_ids": ids, "attachments": "none"})
        except ToolFailed:
            if one is None:
                return self._each(s, ids, me, warn)
            raise
        if not isinstance(text, str):
            raise IntegrationError(SHAPE)
        found, said, count = parse_meetings(text, one)
        if one is None and count != len(HEADER.findall(_data(text)[0])):
            return self._each(s, ids, me, warn)
        return {i: meeting(*found[i], said or me) for i in ids if i in found}

    def _each(self, s: Session, ids: list[str], me: str | None, warn) -> dict[str, Item]:
        found: dict[str, Item] = {}
        refused: list[tuple[str, ToolFailed]] = []
        for i in ids:
            try:
                found |= self._details(s, [i], me, warn)
            except ToolFailed as exc:
                refused.append((i, exc))
        if len(refused) == len(ids):
            raise refused[0][1]
        for i, _ in refused:
            warn(f"Granola: get_meetings failed for meeting {i}; asked again next run")
        return found
