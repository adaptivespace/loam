"""CalDAV (RFC 4791): read and write calendars on iCloud, Fastmail, Nextcloud, Radicale… (ADR 0003).

Plain CalDAV with HTTP Basic auth and an app-specific password. Discovery follows RFC 6764 (/.well-known/caldav
→ current-user-principal → calendar-home-set → the calendars). A pull is a time-range REPORT expanded locally by
the ICS adapter's code, so timezones, overrides and cancellations behave exactly as for ICS feeds. Writes PUT one
resource with If-None-Match (create) or If-Match (update, delete); a 412 means the remote changed, and the
remote wins. Recurring events are read-only here: editing a series over CalDAV costs far more than it's worth.
"""

import ipaddress
import secrets
import time
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from urllib.parse import quote, urljoin, urlsplit

import icalendar
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from loam.integrations.core import (
    ConfigError, Conflict, Ctx, IntegrationError, Item, PullResult, RetryableError, SourceInfo, SourceState, Window,
    WriteOp, Written, host_of,
)
from loam.integrations.ics import expand, parse

NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "cs": "http://calendarserver.org/ns/", "ical": "http://apple.com/ns/ical/"}
EVERYTHING = Window(datetime(1970, 1, 1, tzinfo=UTC), datetime(2200, 1, 1, tzinfo=UTC))
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


_LOCAL_NAMES = (".local", ".lan", ".home.arpa", ".internal")
_SUFFIX_LABELS = {"co", "com", "net", "org", "gov", "ac", "edu", "ne", "or"}  # co.uk, com.au…: not one site


def _local(host: str) -> bool:
    """This machine or your own network (private, Tailscale's shared range, .local/.lan names): the only places
    plain http may carry the password."""
    if host == "localhost" or host.endswith(_LOCAL_NAMES):
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return False


def https_or_local(url: str) -> str:
    """The URL, when it's https, or plain http to this machine or your own network: anywhere else, plain http would carry
    the password (or a link that is itself the secret) in clear text."""
    parts = urlsplit(url)
    if parts.scheme != "https" and not _local(parts.hostname or ""):
        raise ValueError("use https:// (plain http only for a server on this machine or your own network)")
    return url


class CalDavConfig(BaseModel):
    """The server, e.g. https://caldav.icloud.com, and the username: neither is a secret (the owner, 2026-11-27). The
    password is. An integration made before keeps its username as a secret reference: `username` None."""

    model_config = ConfigDict(extra="forbid")
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=500, pattern=r"^https?://"), AfterValidator(https_or_local)]
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)] | None = None


def _site(host: str) -> str:
    """The host's registrable part, near enough without a public-suffix list: the last two labels
    (p57-caldav.icloud.com → icloud.com), or three under a two-part suffix (dav.example.co.uk → example.co.uk)."""
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        labels = host.lower().rstrip(".").split(".")
        keep = 3 if len(labels) >= 3 and labels[-2] in _SUFFIX_LABELS else 2
        return ".".join(labels[-keep:])


def new_uid(domain: str) -> str:
    """A UID for an event loam creates: a ULID @ the instance's domain (loam.instance), which agents may change."""
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    return "".join(_CROCKFORD[(value >> s) & 31] for s in range(125, -1, -5)) + f"@{domain}"


def _propfind(props: str) -> bytes:
    return (f'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" xmlns:c="{NS["c"]}" xmlns:cs="{NS["cs"]}"'
            f' xmlns:ical="{NS["ical"]}"><d:prop>{props}</d:prop></d:propfind>').encode()


def _stamp(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _query(window: Window) -> bytes:
    return (f'<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" xmlns:c="{NS["c"]}">'
            "<d:prop><d:getetag/><c:calendar-data/></d:prop>"
            '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
            f'<c:time-range start="{_stamp(window.start)}" end="{_stamp(window.end)}"/>'
            "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>").encode()


def _responses(text: bytes, host: str) -> list[ET.Element]:
    try:
        return ET.fromstring(text).findall("d:response", NS)
    except ET.ParseError:
        raise RetryableError(f"{host}: the server's answer is not valid XML") from None


def _ok_prop(response: ET.Element, path: str) -> ET.Element | None:
    """A property from the response's 200 propstat (servers list missing ones under 404)."""
    for propstat in response.findall("d:propstat", NS):
        status = propstat.findtext("d:status", "", NS)
        if " 200 " in f" {status} ":
            found = propstat.find(f"d:prop/{path}", NS)
            if found is not None:
                return found
    return None


def _color(value: str | None) -> str | None:
    value = (value or "").strip()
    return value[:7] if value.startswith("#") and len(value) in (7, 9) else None


class CalDav:
    name = "caldav"
    capabilities = frozenset({"read", "write"})
    item_type = "event"
    sync_mode = "snapshot"
    Config = CalDavConfig
    secret_fields = ("username", "password")

    @classmethod
    def secrets_for(cls, config: dict) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(required, optional) secret fields: the password alone when the config has the username (Settings → Setup's,
        ADR 0062); else both, as for an integration made before. A username reference beside a config one is ignored."""
        return (("password",), ("username",)) if config.get("username") else (cls.secret_fields, ())

    # --- plumbing -------------------------------------------------------------------------------------------------

    def _auth(self, ctx: Ctx) -> tuple[str, str]:
        return ctx.config.username or ctx.secrets.get("username"), ctx.secrets.get("password")

    def _call(self, ctx: Ctx, method: str, url: str, *, depth: str | None = None, body: bytes | None = None,
              headers: dict[str, str] | None = None):
        # staff-engineer: hrefs come from the server's answers, and every call carries the password. It only goes
        # to the configured server's own site (iCloud moves you to pNN-caldav.icloud.com) and never down to http.
        base, target = urlsplit(ctx.config.url), urlsplit(url)
        if _site(target.hostname or "") != _site(base.hostname or "") or (base.scheme == "https" and target.scheme != "https"):
            raise ConfigError(f"{host_of(ctx.config.url)}: the server pointed to another host ({host_of(url)}); not sending the password there")
        h = dict(headers or {})
        if depth is not None:
            h["Depth"] = depth
        if body is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/xml; charset=utf-8"
        return ctx.http.request(method, url, headers=h, content=body, auth=self._auth(ctx))

    def _href(self, ctx: Ctx, url: str, prop: str) -> str | None:
        """One href-valued property of `url` (PROPFIND depth 0), as an absolute URL."""
        res = self._call(ctx, "PROPFIND", url, depth="0", body=_propfind(f"<{prop}/>"))
        if res.status_code == 404:
            return None
        if res.status_code != 207:
            raise RetryableError(f"{host_of(url)}: PROPFIND answered HTTP {res.status_code}")
        for response in _responses(res.content, host_of(url)):
            found = _ok_prop(response, f"{prop}/d:href")
            if found is not None and (found.text or "").strip():
                return urljoin(str(res.url), found.text.strip())
        return None

    # --- the contract ---------------------------------------------------------------------------------------------

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        base = ctx.config.url
        start = urljoin(base, "/.well-known/caldav") if urlsplit(base).path in ("", "/") else base
        try:  # some servers answer the well-known address with 403/405 rather than 404: fall back to the URL as given
            principal = self._href(ctx, start, "d:current-user-principal") if start != base else None
        except IntegrationError:
            principal = None
        principal = principal or self._href(ctx, base, "d:current-user-principal") or base
        home = self._href(ctx, principal, "c:calendar-home-set") or principal
        res = self._call(ctx, "PROPFIND", home, depth="1", body=_propfind(
            "<d:resourcetype/><d:displayname/><ical:calendar-color/><c:supported-calendar-component-set/><d:current-user-privilege-set/>"))
        if res.status_code != 207:
            raise ConfigError(f"{host_of(home)}: no calendars found (HTTP {res.status_code})")
        found: list[SourceInfo] = []
        for response in _responses(res.content, host_of(home)):
            if _ok_prop(response, "d:resourcetype/c:calendar") is None:
                continue
            comps = _ok_prop(response, "c:supported-calendar-component-set")
            if comps is not None and comps.findall("c:comp", NS) and not any(c.get("name") == "VEVENT" for c in comps.findall("c:comp", NS)):
                continue  # a task list or journal, not a calendar
            href = urljoin(str(res.url), response.findtext("d:href", "", NS).strip())
            privileges = _ok_prop(response, "d:current-user-privilege-set")
            writable = privileges is None or any(privileges.find(f".//d:{p}", NS) is not None for p in ("write", "write-content", "all"))
            name = (_ok_prop(response, "d:displayname").text if _ok_prop(response, "d:displayname") is not None else None) or href.rstrip("/").rsplit("/", 1)[-1]
            color = _ok_prop(response, "ical:calendar-color")
            found.append(SourceInfo(remote_id=href, name=name.strip(), color=_color(color.text if color is not None else None), writable_hint=writable))
        if not found:
            raise ConfigError(f"{host_of(home)}: the account has no calendars")
        return found

    def _ctag(self, ctx: Ctx, url: str) -> str | None:
        """The collection's change tag (getctag or sync-token): unchanged means nothing to fetch."""
        res = self._call(ctx, "PROPFIND", url, depth="0", body=_propfind("<cs:getctag/><d:sync-token/>"))
        if res.status_code == 404:
            raise ConfigError(f"{host_of(url)}: the calendar is gone (HTTP 404); run Discover again")
        if res.status_code != 207:
            return None
        for response in _responses(res.content, host_of(url)):
            for prop in ("cs:getctag", "d:sync-token"):
                found = _ok_prop(response, prop)
                if found is not None and (found.text or "").strip():
                    return f"{prop}={found.text.strip()}"
        return None

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        url = source.remote_id
        # The window moves every day, so the change tag only skips a pull within the same day.
        ctag = self._ctag(ctx, url)
        validator = f"{window.start.date().isoformat()}|{ctag}" if ctag else None
        if validator and validator == source.http_validator:
            return PullResult(not_modified=True, http_validator=validator)
        res = self._call(ctx, "REPORT", url, depth="1", body=_query(window))
        if res.status_code != 207:
            raise RetryableError(f"{host_of(url)}: REPORT answered HTTP {res.status_code}")
        resources = []
        for response in _responses(res.content, host_of(url)):
            data = _ok_prop(response, "c:calendar-data")
            if data is None or not (data.text or "").strip():
                continue
            etag = _ok_prop(response, "d:getetag")
            resources.append((urljoin(str(res.url), response.findtext("d:href", "", NS).strip()), etag.text.strip() if etag is not None else None, data.text))
        return PullResult(items=self._items(ctx, resources, window), http_validator=validator)

    def _items(self, ctx: Ctx, resources: list[tuple[str, str | None, str]], window: Window) -> list[Item]:
        """Every resource's instances in the window, with the resource's href and ETag for writes. A single event
        also keeps its raw resource, so an update changes only what loam edits and keeps alarms, attendees…"""
        items: list[Item] = []
        for href, etag, raw in resources:
            for item in expand(parse(raw, ctx.timezone, ctx.warn), window, ctx.timezone, ctx.warn):
                extra = {"href": href} if item.data.get("series") else {"href": href, "raw": raw}
                items.append(replace(item, etag=etag, data={**item.data, **extra}))
        return items

    def _fetch(self, ctx: Ctx, href: str) -> tuple[Item | None, str | None, bool]:
        """The current remote version of one resource: (item, etag, gone). item is None but not gone when it has
        become something loam can't edit (a recurring event)."""
        res = self._call(ctx, "GET", href)
        if res.status_code in (404, 410):
            return None, None, True
        if res.status_code != 200:
            raise RetryableError(f"{host_of(href)}: GET answered HTTP {res.status_code}")
        etag = res.headers.get("etag")
        items = self._items(ctx, [(href, etag, res.text)], EVERYTHING)
        return (items[0] if len(items) == 1 else None), etag, False

    def _refused(self, ctx: Ctx, href: str, key: str) -> Conflict:
        remote, etag, gone = self._fetch(ctx, href)
        return Conflict(key, etag, remote, gone=gone)

    def write(self, ctx: Ctx, source: SourceState, op: WriteOp) -> Written:
        if op.action == "create":
            # The caller picks the UID (loam.integrations.api): a client-chosen one makes a retried create land on the same
            # resource, and If-None-Match turns it into a no-op.
            uid = op.fields["uid"]
            href = urljoin(source.remote_id if source.remote_id.endswith("/") else source.remote_id + "/", quote(uid) + ".ics")
            body = _calendar(uid, op.fields)
            res = self._call(ctx, "PUT", href, body=body, headers={"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
            if res.status_code == 412:  # already there: this is a retry
                item, etag, _ = self._fetch(ctx, href)
                if item is not None:
                    return Written(item.remote_key, etag, item, existed=True)
            if res.status_code not in (200, 201, 204):
                raise RetryableError(f"{host_of(href)}: PUT answered HTTP {res.status_code}")
            return self._written(ctx, href, uid, body, res.headers.get("etag"))
        href = op.stored.get("href")
        key = op.remote_key or ""
        if not href or op.stored.get("series"):
            raise ConfigError("a recurring event can only be changed in your calendar app")
        etag = op.etag
        if not etag:  # the server gave no ETag with the event: get one, so the write stays conditional (remote wins)
            current, etag, gone = self._fetch(ctx, href)
            if gone:
                if op.action == "delete":
                    return Written(key, None, None)
                raise Conflict(key, None, None, gone=True)
            if current is None or not etag:
                raise Conflict(key, etag, current)
        if op.action == "delete":
            res = self._call(ctx, "DELETE", href, headers={"If-Match": etag})
            if res.status_code == 412:
                refused = self._refused(ctx, href, key)
                if refused.gone:
                    return Written(key, None, None)  # deleted meanwhile: what was asked
                raise refused
            if res.status_code not in (200, 204, 404):  # 404: already gone, which is what was asked
                raise RetryableError(f"{host_of(href)}: DELETE answered HTTP {res.status_code}")
            return Written(key, None, None)
        body = _edit(op.stored.get("raw") or "", op.fields)
        res = self._call(ctx, "PUT", href, body=body, headers={"Content-Type": "text/calendar; charset=utf-8", "If-Match": etag})
        if res.status_code in (404, 412):
            raise self._refused(ctx, href, key)
        if res.status_code not in (200, 201, 204):
            raise RetryableError(f"{host_of(href)}: PUT answered HTTP {res.status_code}")
        return self._written(ctx, href, op.remote_key or "", body, res.headers.get("etag"))

    def _written(self, ctx: Ctx, href: str, key: str, body: bytes, etag: str | None) -> Written:
        """What the server now holds. Some servers answer a PUT without an ETag (they changed the data): ask."""
        if not etag:
            item, etag, _ = self._fetch(ctx, href)
            if item is not None:
                return Written(item.remote_key, etag, item)
        items = self._items(ctx, [(href, etag, body.decode())], EVERYTHING)
        return Written(items[0].remote_key if items else key, etag, items[0] if items else None)


# --- building and editing the iCalendar resource -----------------------------------------------------------------


def _set_times(ev: icalendar.Event, fields: dict) -> None:
    if "all_day" not in fields and "starts_at" not in fields and "start_date" not in fields:
        return
    for prop in ("DTSTART", "DTEND", "DURATION"):
        ev.pop(prop, None)
    if fields.get("all_day"):
        start: date = fields["start_date"]
        ev.add("dtstart", start)
        ev.add("dtend", fields.get("end_date") or start + timedelta(days=1))
    else:
        ev.add("dtstart", fields["starts_at"].astimezone(UTC))
        ev.add("dtend", (fields.get("ends_at") or fields["starts_at"] + timedelta(minutes=30)).astimezone(UTC))


def _set_text(ev: icalendar.Event, fields: dict) -> None:
    for name, prop in (("title", "SUMMARY"), ("location", "LOCATION"), ("description", "DESCRIPTION")):
        if name in fields:
            ev.pop(prop, None)
            if fields[name]:
                ev.add(prop.lower(), fields[name])


def _calendar(uid: str, fields: dict) -> bytes:
    cal = icalendar.Calendar()
    cal.add("version", "2.0")
    cal.add("prodid", "-//loam//loam//EN")
    ev = icalendar.Event()
    ev.add("uid", uid)
    ev.add("dtstamp", datetime.now(UTC))
    ev.add("sequence", 0)
    _set_text(ev, fields)
    _set_times(ev, {"all_day": False, **fields})
    cal.add_component(ev)
    return cal.to_ical()


def _edit(raw: str, fields: dict) -> bytes:
    """Change only what loam edits in the stored resource, and bump SEQUENCE so clients see an update."""
    try:
        cal = icalendar.Calendar.from_ical(raw)
    except Exception:
        raise ConfigError("the stored event can't be read; sync again and retry") from None
    events = [e for e in cal.walk("VEVENT") if "RECURRENCE-ID" not in e]
    if len(events) != 1:
        raise ConfigError("a recurring event can only be changed in your calendar app")
    ev = events[0]
    _set_text(ev, fields)
    _set_times(ev, fields)
    ev.pop("DTSTAMP", None)
    ev.add("dtstamp", datetime.now(UTC))
    sequence = int(ev.get("SEQUENCE", 0) or 0) + 1
    ev.pop("SEQUENCE", None)
    ev.add("sequence", sequence)
    return cal.to_ical()


