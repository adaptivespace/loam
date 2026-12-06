"""The ICS kind against a hand-written Outlook-style feed (tests/fixtures/outlook_synthetic.ics, no real data)."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from loam.integrations import core, ics
from loam.secrets import SecretAccessor, SecretStore
from loam.config import Settings

FIXTURE = Path(__file__).parent / "fixtures" / "outlook_synthetic.ics"
TZ = "Europe/Berlin"
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
WINDOW = core.Window(NOW - timedelta(days=60), NOW + timedelta(days=400))
URL = "https://outlook.office365.com/owa/calendar/abc123/calendar.ics"


@pytest.fixture
def text() -> str:
    return FIXTURE.read_text()


@pytest.fixture
def items(text):
    warnings = []
    parsed = ics.parse(text, TZ, warnings.append)
    out = {i.remote_key: i for i in ics.expand(parsed, WINDOW, TZ, warnings.append)}
    out["__warnings__"] = warnings
    return out


def local(item: core.Item) -> str:
    from zoneinfo import ZoneInfo
    return item.starts_at.astimezone(ZoneInfo(TZ)).strftime("%Y-%m-%d %H:%M")


# --- timezones ------------------------------------------------------------------------------------------------

def test_windows_tzids_map_to_iana_and_beat_the_embedded_vtimezone(text):
    parsed = ics.parse(text, TZ)
    assert parsed.tz_map["W. Europe Standard Time"] == "Europe/Berlin"
    assert parsed.tz_map["India Standard Time"] == "Asia/Calcutta"
    assert parsed.tz_map["Mauritius Standard Time"] == "Indian/Mauritius"
    # The feed's own VTIMEZONE for W. Europe has no daylight rule (a real Outlook quirk). Trusting it would put
    # the 13 Oct standup at 08:00Z; IANA knows it's summer time, so 07:00Z.
    standup = {i.remote_key: i for i in ics.expand(parsed, WINDOW, TZ)}["weekly-standup|20261013T070000Z"]
    assert standup.starts_at == datetime(2026, 10, 13, 7, 0, tzinfo=UTC)


def test_weekly_meeting_keeps_its_local_time_across_the_dst_change(items):
    # 25 Oct 2026: Europe/Berlin goes from +02:00 to +01:00. 09:00 local stays 09:00 local.
    before = items["weekly-standup|20261013T070000Z"]
    after = items["weekly-standup|20261117T080000Z"]
    assert local(before) == "2026-10-13 09:00" and before.starts_at.hour == 7
    assert local(after) == "2026-11-17 09:00" and after.starts_at.hour == 8


def test_an_india_meeting_shifts_by_an_hour_in_berlin_after_the_dst_change(items):
    # 14:30 IST is always 09:00Z: 11:00 in Berlin before 25 Oct, 10:00 after.
    assert local(items["india-sync|20261022T090000Z"]) == "2026-10-22 11:00"
    assert local(items["india-sync|20261029T090000Z"]) == "2026-10-29 10:00"
    assert items["india-sync|20261022T090000Z"].data["busy"] == "tentative"
    assert local(items["mauritius-call"]) == "2026-10-21 14:00" and items["mauritius-call"].data["busy"] == "oof"


def test_an_unknown_tzid_is_a_warning_not_a_failure(items):
    narnia = items["narnia"]
    assert local(narnia) == "2026-10-21 10:00"  # assumed to be loam's timezone
    assert any("Narnia Standard Time" in w and "assuming Europe/Berlin" in w for w in items["__warnings__"])


def test_an_unknown_tzid_with_its_own_vtimezone_uses_that_definition():
    text = FIXTURE.read_text().replace("TZID:Mauritius Standard Time", "TZID:Atlantis Time").replace("TZID=Mauritius Standard Time", "TZID=Atlantis Time")
    warnings = []
    parsed = ics.parse(text, TZ, warnings.append)
    call = {i.remote_key: i for i in ics.expand(parsed, WINDOW, TZ)}["mauritius-call"]
    assert call.starts_at == datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # +04:00 from the embedded VTIMEZONE
    assert any("Atlantis Time" in w and "calendar's own definition" in w for w in warnings)


# --- recurrence -------------------------------------------------------------------------------------------------

def test_exdate_drops_the_instance(items):
    assert "weekly-standup|20261020T070000Z" not in items
    assert not any(i.starts_at and i.starts_at.date() == date(2026, 10, 20) and i.data["uid"] == "weekly-standup" for i in items.values() if isinstance(i, core.Item))


def test_an_override_moves_an_instance_to_another_day_and_keeps_its_key(items):
    moved = items["weekly-standup|20261027T080000Z"]  # keyed by the RECURRENCE-ID (27 Oct 09:00+01:00)
    assert moved.title == "Team standup (moved)"
    assert local(moved) == "2026-10-28 14:00" and local(moved).startswith("2026-10-28")
    assert moved.data["recurrence_id"] == "20261027T080000Z"
    assert not any(i.data.get("uid") == "weekly-standup" and i.starts_at.date() == date(2026, 10, 27) for i in items.values() if isinstance(i, core.Item))


def test_an_override_changes_the_time_of_one_instance(items):
    longer = items["weekly-standup|20261110T080000Z"]
    assert longer.title == "Team standup (long)"
    assert longer.ends_at - longer.starts_at == timedelta(hours=1)


def test_a_cancelled_override_and_a_cancelled_event_are_dropped(items):
    assert "weekly-standup|20261103T080000Z" not in items
    assert "cancelled-single" not in items


def test_an_override_whose_master_is_outside_the_window_still_shows(items):
    retro = items["old-series|20260615T080000Z"]
    assert retro.title == "Retro (rescheduled)" and local(retro) == "2026-10-22 10:00"
    assert sum(1 for i in items.values() if isinstance(i, core.Item) and i.data["uid"] == "old-series") == 1


def test_an_override_moved_out_of_the_window_disappears(items):
    planning = [i for i in items.values() if isinstance(i, core.Item) and i.data["uid"] == "planning"]
    assert planning and not any(i.starts_at.date() == date(2026, 10, 30) for i in planning)
    assert not any(i.starts_at.year == 2028 for i in planning)
    assert "planning|20261030T130000Z" not in items


def test_a_yearly_series_expands_once_a_year(items):
    reviews = sorted(i.start_date for i in items.values() if isinstance(i, core.Item) and i.data["uid"] == "yearly-review")
    assert reviews == [date(2026, 11, 10), date(2027, 11, 10)]
    assert items["yearly-review|2026-11-10"].all_day and items["yearly-review|2026-11-10"].data["busy"] == "free"


# --- all-day, busy, misc ---------------------------------------------------------------------------------------------

def test_all_day_via_value_date_and_via_the_microsoft_flag(items):
    conf = items["date-allday"]
    assert (conf.all_day, conf.start_date, conf.end_date, conf.location) == (True, date(2026, 10, 24), date(2026, 10, 26), "Basel")
    offsite = items["ms-allday"]
    assert (offsite.all_day, offsite.start_date, offsite.end_date, offsite.data["busy"]) == (True, date(2026, 10, 23), date(2026, 10, 24), "oof")
    assert offsite.starts_at is None and offsite.data["tzid"] is None


def test_busy_falls_back_to_transp_and_defaults_to_busy(items):
    assert items["optional-talk"].data["busy"] == "free"
    assert items["narnia"].data["busy"] == "busy"


def test_description_is_unfolded_and_a_missing_end_means_zero_length(items):
    assert items["weekly-standup|20261013T070000Z"].data["description"] == "Daily sync for the platform team. Agenda in the wiki, bring your blockers."
    assert items["weekly-standup|20261013T070000Z"].location == "Room 4.12"
    assert items["no-end"].ends_at == items["no-end"].starts_at


def test_the_organizer_is_kept_with_its_name_and_address_and_is_null_without_one(items):
    """Who called a meeting is a clue to your side of it. Outlook quotes a CN with a comma and writes MAILTO in capitals."""
    assert items["india-sync|20261015T090000Z"].data["organizer"] == {"name": "Rao, Priya", "email": "priya.rao@example.com"}
    assert items["mauritius-call"].data["organizer"] is None and items["india-sync|20261015T090000Z"].data["scheduled"]


@pytest.mark.parametrize("line, organizer", [
    ("ORGANIZER:mailto:host@example.org", {"name": None, "email": "host@example.org"}),
    ("ORGANIZER;CN=Host:urn:uuid:1234", {"name": "Host", "email": None}),
    ("ORGANIZER:urn:uuid:1234", None),
    ("ORGANIZER;CN=Doe, Jane:mailto:jane@example.org", {"name": "Doe, Jane", "email": "jane@example.org"}),  # unquoted: a list
    (f"ORGANIZER;CN=\"A^nB {'x' * 300}\":mailto:not an address", {"name": "A B " + "x" * 196, "email": None}),
    (f"ORGANIZER:mailto:{'x' * 250}@example.org", None),
    ("ORGANIZER;CN=Host:mailto:no-at-sign", {"name": "Host", "email": None}),
    (f"ORGANIZER;CN={'x' * 199} y:mailto:host@example.org", {"name": "x" * 199, "email": "host@example.org"}),  # no space left at the cut
])
def test_an_organizer_without_a_name_or_an_address_keeps_what_it_has(line, organizer):
    feed = f"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:one\r\nSUMMARY:One\r\nDTSTART:20261021T100000Z\r\n{line}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    [item] = ics.expand(ics.parse(feed, TZ), WINDOW, TZ)
    assert item.data["organizer"] == organizer


def test_single_events_are_keyed_by_uid_and_series_instances_by_uid_and_instance(items):
    assert "mauritius-call" in items and "|" not in "mauritius-call"
    assert all("|" in k for k in items if k != "__warnings__" and items[k].data["series"])
    assert not items["mauritius-call"].data["series"] and items["weekly-standup|20261013T070000Z"].data["series"]


def test_inventory_reports_structural_counts_only(text):
    inv = ics.inventory(text, TZ, WINDOW)
    assert inv["events"] == 17 and inv["series"] == 5 and inv["exdates"] == 1 and inv["overrides"] == 5
    assert inv["timezones"] == ["India Standard Time", "Mauritius Standard Time", "Narnia Standard Time", "W. Europe Standard Time"]
    assert inv["unknown_timezones"] == ["Narnia Standard Time"]
    assert inv["instances_in_window"] > 60
    assert "standup" not in json.dumps(inv).lower()  # no titles


# --- fetching ---------------------------------------------------------------------------------------------------

@pytest.fixture
def ctx_for(monkeypatch):
    """ctx_for(transport, url) → the kind's context, with the feed's URL in the environment for this test only. Set in
    os.environ itself, it outlived the test into whatever the same process ran next, which pytest-xdist reorders."""
    def make(transport, url=URL, warnings=None):
        monkeypatch.setenv("TEST_ICS_URL", url)
        store = SecretStore(Settings(db_path=":memory:", env_timezone=TZ))
        return core.Ctx(config=ics.IcsConfig(), secrets=SecretAccessor(store, {"url": "TEST_ICS_URL"}), http=core.HttpClient(transport),
                        now=NOW, timezone=TZ, warn=(warnings if warnings is not None else []).append)
    return make


def test_conditional_get_uses_etag_and_last_modified(text, ctx_for):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.headers))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, text=text, headers={"ETag": '"v1"', "Last-Modified": "Tue, 20 Oct 2026 08:00:00 GMT"})

    kind = ics.Ics()
    first = kind.pull(ctx_for(httpx.MockTransport(handler)), core.SourceState("calendar"), WINDOW)
    assert not first.not_modified and len(first.items) > 60
    assert json.loads(first.http_validator) == {"etag": '"v1"', "last_modified": "Tue, 20 Oct 2026 08:00:00 GMT"}
    second = kind.pull(ctx_for(httpx.MockTransport(handler)), core.SourceState("calendar", http_validator=first.http_validator), WINDOW)
    assert second.not_modified and second.items == [] and second.http_validator == first.http_validator
    assert seen[1]["if-none-match"] == '"v1"' and seen[1]["if-modified-since"] == "Tue, 20 Oct 2026 08:00:00 GMT"
    assert "if-none-match" not in seen[0]


def test_a_gzipped_feed_is_read_as_google_serves_it(text, ctx_for):
    import gzip
    handler = lambda r: httpx.Response(200, content=gzip.compress(text.encode()), headers={"Content-Encoding": "gzip", "ETag": '"g1"'})
    assert ics.Ics().discover(ctx_for(httpx.MockTransport(handler)))[0].name == "Work (synthetic)"
    pulled = ics.Ics().pull(ctx_for(httpx.MockTransport(handler)), core.SourceState("calendar"), WINDOW)
    assert len(pulled.items) > 60 and json.loads(pulled.http_validator) == {"etag": '"g1"'}


def test_discover_names_the_calendar(text, ctx_for):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text=text))
    assert ics.Ics().discover(ctx_for(transport)) == [core.SourceInfo(remote_id="calendar", name="Work (synthetic)", color=None)]


@pytest.mark.parametrize("response, error, fragment", [
    (lambda r: httpx.Response(500), core.RetryableError, "outlook.office365.com: HTTP 500"),
    (lambda r: httpx.Response(404), core.RetryableError, "outlook.office365.com: HTTP 404"),
    (lambda r: httpx.Response(401), core.AuthError, "outlook.office365.com: access refused (HTTP 401)"),
    (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")), core.RetryableError, "outlook.office365.com: timed out after 30 s"),
    (lambda r: (_ for _ in ()).throw(httpx.ConnectError("nope")), core.RetryableError, "outlook.office365.com: connect error"),
    (lambda r: httpx.Response(200, text="<html>not a calendar</html>"), core.ConfigError, "outlook.office365.com: the response is not an iCalendar feed"),
])
def test_errors_name_the_host_only(response, error, fragment, ctx_for):
    url = URL + "?token=SUPERSECRET-token-value"
    with pytest.raises(error) as exc:
        ics.Ics().pull(ctx_for(httpx.MockTransport(response), url), core.SourceState("calendar"), WINDOW)
    assert str(exc.value) == fragment
    assert "SUPERSECRET" not in str(exc.value) and "/owa/" not in str(exc.value)


def test_the_body_cap_is_enforced(ctx_for):
    big = "BEGIN:VCALENDAR\r\n" + ("X-PAD:" + "x" * 1000 + "\r\n") * 22_000
    with pytest.raises(core.RetryableError, match="larger than 20 MB"):
        ics.Ics().pull(ctx_for(httpx.MockTransport(lambda r: httpx.Response(200, text=big))), core.SourceState("calendar"), WINDOW)


def test_a_non_http_url_is_a_config_error(ctx_for):
    with pytest.raises(core.ConfigError, match="http"):
        ics.Ics().pull(ctx_for(httpx.MockTransport(lambda r: httpx.Response(200)), "file:///etc/passwd"), core.SourceState("calendar"), WINDOW)
