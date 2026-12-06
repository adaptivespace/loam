"""The `ics` kind: a published iCalendar feed, read-only. Tested against Outlook's quirks:
Windows timezone names, many RECURRENCE-ID overrides, EXDATEs, all-day events flagged the Microsoft way.

The URL is the secret. Errors name the host only.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import icalendar
import recurring_ical_events
from icalendar.timezone.windows_to_olson import WINDOWS_TO_OLSON
from pydantic import BaseModel, ConfigDict

from loam.integrations.core import (
    ConfigError, Ctx, Item, PullResult, RetryableError, SourceInfo, SourceState, Window, host_of,
)

SOURCE_ID = "calendar"  # one feed is one calendar; stable so links survive re-discovery
DESCRIPTION_MAX = 2000
BUSY = {"FREE": "free", "TENTATIVE": "tentative", "BUSY": "busy", "OOF": "oof", "WORKINGELSEWHERE": "busy"}
_TZID_PARAM = re.compile(r';TZID=("?)([^";:]+)\1')
_UNFOLD = re.compile(r"\r?\n[ \t]")


class IcsConfig(BaseModel):
    """Nothing besides the URL, which is a secret. Kept as a model so saving validates against it."""

    model_config = ConfigDict(extra="forbid")


@dataclass
class Parsed:
    calendar: icalendar.Calendar
    series_uids: set[str]
    tz_map: dict[str, str]  # TZID in the feed → what was used for it
    unknown_tzids: list[str]


# --- parsing --------------------------------------------------------------------------------------------------


def _iana(name: str) -> str | None:
    if name in WINDOWS_TO_OLSON:
        return WINDOWS_TO_OLSON[name]
    try:
        ZoneInfo(name)
        return name
    except (ZoneInfoNotFoundError, ValueError):
        return None


def parse(text: str, default_tz: str, warn=lambda m: None) -> Parsed:
    """Parse a feed, mapping every TZID to an IANA zone first: Windows names via CLDR (icalendar's table),
    unknown names to the feed's own VTIMEZONE if it has one, else to loam's timezone, with a warning each."""
    text = _UNFOLD.sub("", text)
    defined = set(re.findall(r"^TZID:(.+?)\r?$", text, re.MULTILINE))
    tz_map: dict[str, str] = {}
    unknown: list[str] = []

    def replace(m: re.Match) -> str:
        name = m.group(2)
        if name not in tz_map:
            iana = _iana(name)
            if iana:
                tz_map[name] = iana
            elif name in defined:
                tz_map[name] = name
                unknown.append(name)
                warn(f"Unknown timezone “{name}”: using the calendar's own definition of it")
            else:
                tz_map[name] = default_tz
                unknown.append(name)
                warn(f"Unknown timezone “{name}”: assuming {default_tz}")
        return f";TZID={tz_map[name]}"

    text = _TZID_PARAM.sub(replace, text)
    try:
        cal = icalendar.Calendar.from_ical(text)
    except Exception as exc:  # icalendar raises ValueError subclasses and its own errors
        raise RetryableError(f"the feed is not valid iCalendar ({type(exc).__name__})") from None
    series = {str(ev.get("UID")) for ev in cal.walk("VEVENT") if ev.get("UID") and ("RRULE" in ev or "RDATE" in ev or "RECURRENCE-ID" in ev)}
    return Parsed(cal, series, tz_map, unknown)


def inventory(text: str, default_tz: str, window: Window) -> dict:
    """Structural counts only (no titles, no times of any single event): what `loam integration check` prints."""
    warnings: list[str] = []
    parsed = parse(text, default_tz, warnings.append)
    events = list(parsed.calendar.walk("VEVENT"))
    exdates = 0
    for ev in events:
        ex = ev.get("EXDATE")
        for part in (ex if isinstance(ex, list) else [ex] if ex is not None else []):
            exdates += len(getattr(part, "dts", []) or [])
    items = expand(parsed, window, default_tz, warnings.append)
    return {
        "events": len(events),
        "series": sum(1 for ev in events if "RRULE" in ev),
        "exdates": exdates,
        "overrides": sum(1 for ev in events if "RECURRENCE-ID" in ev),
        "all_day": sum(1 for ev in events if _all_day_flag(ev) or isinstance(ev.get("DTSTART").dt, date) and not isinstance(ev.get("DTSTART").dt, datetime)),
        "timezones": sorted(parsed.tz_map),
        "unknown_timezones": parsed.unknown_tzids,
        "instances_in_window": len(items),
        "warnings": warnings,
    }


# --- expansion -------------------------------------------------------------------------------------------------


def _all_day_flag(ev) -> bool:
    return str(ev.get("X-MICROSOFT-CDO-ALLDAYEVENT", "")).upper() == "TRUE"


def _utc(dt: datetime, default_tz: str) -> datetime:
    if dt.tzinfo is None:  # floating time: the feed meant "wall clock"; loam's zone is the best guess
        dt = dt.replace(tzinfo=ZoneInfo(default_tz))
    return dt.astimezone(UTC)


def _end_of(ev, start):
    end = ev.get("DTEND")
    if end is not None:
        return end.dt
    duration = ev.get("DURATION")
    if duration is not None:
        return start + duration.dt
    return start + timedelta(days=1) if not isinstance(start, datetime) else start


def _key_part(value) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ") if value.tzinfo else value.strftime("%Y%m%dT%H%M%S")
    return value.isoformat()


def _text(ev, prop: str) -> str | None:
    value = ev.get(prop)
    return str(value).strip() or None if value is not None else None


NAME_MAX, EMAIL_MAX = 200, 254  # an organizer's name, and an address as SMTP allows it (RFC 5321)


def _organizer(ev) -> dict | None:
    """ORGANIZER as {name, email}: its CN and its mailto: address, each null when it has none; null without one. The first
    when a feed repeats it. The sender wrote both: the name is one line (newlines, RFC 6868's ^n too, are spaces) of at
    most NAME_MAX characters, and an address with a space, without an @ or longer than EMAIL_MAX is none."""
    value = ev.get("ORGANIZER")
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    cn = value.params.get("CN", "")
    name = " ".join(", ".join(cn if isinstance(cn, list) else [str(cn)]).split())[:NAME_MAX].rstrip() or None  # CN=Doe, Jane: a list
    address = str(value).strip()
    email = address[7:] if address[:7].lower() == "mailto:" else ""
    email = email if "@" in email and len(email) <= EMAIL_MAX and not any(c.isspace() for c in email) else None
    return {"name": name, "email": email} if name or email else None


def expand(parsed: Parsed, window: Window, default_tz: str, warn=lambda m: None) -> list[Item]:
    """Every instance in the window: RRULE/RDATE expanded, EXDATEs dropped, overrides applied (including
    ones that move an instance into or out of the window), cancelled instances dropped."""
    query = recurring_ical_events.of(parsed.calendar, skip_bad_series=True)
    items: dict[str, Item] = {}
    for ev in query.between(window.start, window.end):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        uid = str(ev.get("UID") or "")
        if not uid:
            warn("An event without a UID was skipped")
            continue
        start = ev.get("DTSTART").dt
        end = _end_of(ev, start)
        rid = ev.get("RECURRENCE-ID")
        series = uid in parsed.series_uids
        key = f"{uid}|{_key_part(rid.dt if rid is not None else start)}" if series else uid
        all_day = not isinstance(start, datetime)
        fields: dict = {}
        if not all_day and _all_day_flag(ev) and isinstance(end, datetime) and start.time() == end.time() == datetime.min.time():
            all_day, start, end = True, start.date(), end.date()  # Outlook's midnight-to-midnight all-day events
        if all_day:
            if isinstance(end, datetime):
                end = end.date() + (timedelta(days=1) if end.time() != datetime.min.time() else timedelta())
            if end <= start:
                end = start + timedelta(days=1)
            fields.update(start_date=start, end_date=end)
        else:
            s = _utc(start, default_tz)
            e = _utc(end, default_tz) if isinstance(end, datetime) else _utc(datetime.combine(end, datetime.min.time()), default_tz)
            fields.update(starts_at=s, ends_at=max(e, s))
        busy = str(ev.get("X-MICROSOFT-CDO-BUSYSTATUS", "")).upper()
        if busy not in BUSY:
            busy = "FREE" if str(ev.get("TRANSP", "")).upper() == "TRANSPARENT" else "BUSY"
        description = _text(ev, "DESCRIPTION")
        data = {
            "uid": uid,
            "series": series,
            "recurrence_id": _key_part(rid.dt) if rid is not None and series else None,
            "busy": BUSY[busy],
            "status": (str(ev.get("STATUS")).lower() if ev.get("STATUS") else None),
            "description": description[:DESCRIPTION_MAX] if description else None,
            "tzid": ev.get("DTSTART").params.get("TZID") if not all_day else None,
            "scheduled": "ORGANIZER" in ev or "ATTENDEE" in ev,  # an invite or a meeting with others: not only your text
            "organizer": _organizer(ev),  # who called it: a clue to your side of it
        }
        if key in items:
            warn(f"Two instances share the key {key[:12]}…; the later one was kept")
        items[key] = Item(
            remote_key=key, title=_text(ev, "SUMMARY") or "(no title)", all_day=all_day,
            location=_text(ev, "LOCATION"), url=_text(ev, "URL"), etag=None, data=data, **fields,
        )
    return list(items.values())


# --- the kind -------------------------------------------------------------------------------------------------


class Ics:
    name = "ics"
    capabilities = frozenset({"read"})
    item_type = "event"
    sync_mode = "snapshot"
    Config = IcsConfig
    secret_fields = ("url",)

    def _fetch(self, ctx: Ctx, validator: str | None) -> tuple[str | None, str | None]:
        """(text, validator). text is None when the server answered 304 to our conditional GET."""
        url = ctx.secrets.get("url")
        headers = {}
        try:
            saved = json.loads(validator) if validator else {}
        except ValueError:
            saved = {}
        if saved.get("etag"):
            headers["If-None-Match"] = saved["etag"]
        if saved.get("last_modified"):
            headers["If-Modified-Since"] = saved["last_modified"]
        res = ctx.http.get(url, headers)
        if res.status_code == 304:
            return None, validator
        fresh = {k: v for k, v in (("etag", res.headers.get("etag")), ("last_modified", res.headers.get("last-modified"))) if v}
        text = res.content.decode(res.encoding or "utf-8", errors="replace")
        if "BEGIN:VCALENDAR" not in text[:4096]:
            raise ConfigError(f"{host_of(url)}: the response is not an iCalendar feed")
        return text, json.dumps(fresh) if fresh else None

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        text, _ = self._fetch(ctx, None)
        parsed = parse(text or "", ctx.timezone, ctx.warn)
        cal = parsed.calendar
        name = str(cal.get("X-WR-CALNAME") or "").strip() or host_of(ctx.secrets.get("url"))
        color = str(cal.get("X-APPLE-CALENDAR-COLOR") or "").strip()[:7] or None
        return [SourceInfo(remote_id=SOURCE_ID, name=name, color=color if color and color.startswith("#") else None)]

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        text, validator = self._fetch(ctx, source.http_validator)
        if text is None:
            return PullResult(not_modified=True, http_validator=validator)
        parsed = parse(text, ctx.timezone, ctx.warn)
        return PullResult(items=expand(parsed, window, ctx.timezone, ctx.warn), http_validator=validator)
