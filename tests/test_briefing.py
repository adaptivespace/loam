"""The daily briefing: its inputs, from loam's goals and the Reader's library, for a fixed date over a
seeded database, with a frozen clock in Europe/Berlin; and sending it: checked, rendered as the golden files, kept,
and sent through the gateway to your own address, against an in-memory email connector (tests/fake_channel.py)."""

import copy
import json
import re
import time
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import httpx
import pytest

from fake_channel import SECRET, FakeChannel
from test_mcp import Agent, bearer
from test_runs import orchestrator, start, subscription  # noqa: F401  (fixtures)
from loam import agents, auth, briefing, db, gateway, reading, secrets
from loam import briefing_config as bc
from loam.errors import NotFound
from loam.integrations import core, ics, library, store

GOLDEN = Path(__file__).parent / "fixtures" / "briefing"
BERLIN = ZoneInfo("Europe/Berlin")
ME = "owner@example.org"

UI, API = "/ui/api", "/api/v1"
DAY = "2026-10-21"  # a Wednesday; Berlin is UTC+2 until the 25th
MORNING = datetime(2026, 10, 21, 5, 0, tzinfo=UTC)  # 07:00 in Berlin on DAY
NEXT_MORNING = datetime(2026, 10, 22, 5, 0, tzinfo=UTC)
LATE = datetime(2026, 10, 21, 21, 0, tzinfo=UTC)  # 23:00 in Berlin on DAY: today's window holds DAY's newsletters


def doc_id(n: int) -> str:
    return f"01kbrief{n:017d}"


def newsletter(n: int, saved_at: str, *, category: str = "email", location: str = "new", text: str | None = "<p>Rates held.</p>",
               **more) -> tuple[dict, str | None]:
    return {"id": doc_id(n), "title": f"Letter {n}", "author": "Ana", "site_name": "The Letter", "category": category, "location": location,
            "saved_at": saved_at, "updated_at": more.pop("updated_at", saved_at), "source_url": f"https://letter.example/{n}",
            "url": f"https://reader.example/new/read/{doc_id(n)}", "summary": f"Summary {n}", **more}, text


def seed_library(settings, *docs: tuple[dict, str | None]) -> None:
    """The library (made, or the one there is), holding these documents, each with its text unless it's None."""
    with closing(db.connect(settings.db_path)) as conn:
        source = reading.ensure_library(conn)
        for d, html in docs:
            store.store_item(conn, source, library.Library, library.document(d), f"doc:{d['id']}")
            if html is not None:
                store.store_item(conn, source, library.Library, library.text(d | {"html_content": html}), f"text:{d['id']}")


def at(day: str, hm: str) -> datetime:
    """A wall-clock time in Berlin, as UTC."""
    return datetime.fromisoformat(f"{day}T{hm}").replace(tzinfo=BERLIN).astimezone(UTC)


def event(key: str, title: str, start: str, end: str | None = None, *, day: str = DAY, **more) -> core.Item:
    """A timed event on `day` (Berlin), or with `start` a date and no `end`, all day from then to the day after."""
    if "T" not in start and ":" not in start:
        d = datetime.fromisoformat(start).date()
        return core.Item(key, title, start_date=d, end_date=d + timedelta(days=1), all_day=True, **more)
    return core.Item(key, title, starts_at=at(day, start), ends_at=at(more.pop("end_day", day), end) if end else None, **more)


def seed_calendar(settings, *events: core.Item, name: str = "Work", health: str = "ok", visible: bool = True, tags: list[str] = [],
                  account: str | None = None, more: tuple[str, ...] = ()) -> int:
    """A calendar account (`name`'s by default) with these tags, on, last synced at 08:00 on 20 Oct in Berlin, holding
    these events in its calendar `name` as its sync would, and empty calendars `more`; the first calendar's source id."""
    with closing(db.connect(settings.db_path)) as conn:
        made = store.create_integration(conn, kind="ics", name=account or name, permission="read", default_tags=tags, config={},
                                        secret_refs={"url": "X"})
        source, *_ = store.upsert_sources(conn, made["id"], [core.SourceInfo(ics.SOURCE_ID, name)] + [core.SourceInfo(m, m) for m in more])
        with db.write(conn):
            conn.execute("UPDATE integration SET enabled = 1, health = ?, last_success_at = ? WHERE id = ?",
                         (health, "2026-10-20T06:00:00.000Z", made["id"]))
            conn.execute("UPDATE integration_source SET visible = ? WHERE integration_id = ?", (int(visible), made["id"]))
        for e in events:
            store.store_item(conn, source, ics.Ics, e, e.remote_key)
        return source["id"]


def goal(owner, title: str, horizon: str = "day", date: str = DAY, **more) -> dict:
    r = owner.post(f"{UI}/goals", json={"title": title, "horizon": horizon, "date": date, **more})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture(autouse=True)
def todays(app, settings):
    """The default configuration: the tasks of the day, week and quarter, the Reader, the highlights."""
    from contextlib import closing
    from loam import briefing_config
    with closing(db.connect(settings.db_path)) as conn:
        briefing_config.save(conn, briefing_config.default())


@pytest.fixture(autouse=True)
def remote(app) -> list[httpx.Request]:
    """Every outbound call the integrations would make, refused and kept: the briefing makes none."""
    asked: list[httpx.Request] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        raise httpx.ConnectError("no network in this test")

    app.state.integrations.transport = httpx.MockTransport(refuse)
    return asked


@pytest.fixture
def clock(app):
    def at(now: datetime) -> None:
        app.state.integrations.clock = lambda: now
    at(NEXT_MORNING)
    return at


@pytest.fixture
def briefer(app, owner) -> Agent:
    """An agent that reads all goals and the library: what the briefing agent needs."""
    made = owner.post(f"{UI}/agents", json={"name": "assistant", "scopes": ["read", "reading"]})
    assert made.status_code == 201, made.text
    return bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])


@pytest.fixture
def seeded(owner, settings, remote):
    """The day's goals, the week's, month's and quarter's (once a habit and quests, now goals like any), and
    newsletters around DAY's window; two of them without their text in loam, which the briefing asks no one for."""
    goal(owner, "Pay rent")
    goal(owner, "Call the night shift", start_time="23:30", end_time="23:45")  # late, but DAY's
    goal(owner, "Run 5k", start_time="07:00", done_date=DAY)
    standup = goal(owner, "Stand-up", start_time="09:00", recur={"freq": "daily"}, date="2026-10-19")  # an occurrence on DAY
    review = goal(owner, "Review", start_time="17:00", recur={"freq": "daily"}, date="2026-10-19")
    assert owner.patch(f"{UI}/goals/recurrence:{standup['series_id']}:{DAY}", json={"done_date": DAY}).status_code == 200
    assert owner.delete(f"{UI}/goals/recurrence:{review['series_id']}:{DAY}").status_code == 204  # skipped on DAY
    goal(owner, "Tomorrow's thing", date="2026-10-22")
    helper = owner.post(f"{UI}/agents", json={"name": "helper", "scopes": ["read", "write"]}).json()
    goal(owner, "Draft the memo", assignee_id=helper["id"])  # the agent's work, not your focus
    week = goal(owner, "Move house", horizon="week")
    goal(owner, "Book the van", parent_id=week["id"])  # a step of a week goal, planned on DAY: yours
    gone = goal(owner, "Deleted today")
    assert owner.delete(f"{UI}/goals/{gone['id']}").status_code == 204
    goal(owner, "[Q12] Cook something new #dailyquest", color="#df496d")
    goal(owner, "[Q3] Give up your seat #dailyquest", color="#ecce32", done_date=DAY)
    goal(owner, "[Q120] Plan a small local adventure #weeklyquest", horizon="week")
    goal(owner, "[Q200] Learn a song #monthlyquest", horizon="month", color="#278dea")
    goal(owner, "Ship the reader", horizon="quarter")
    goal(owner, "Quarterly Winning Habit: read before bed", horizon="quarter")
    goal(owner, "Quarterly winning habbit: walk", horizon="quarter")  # the second: the first one counts
    seed_library(settings,
                 newsletter(1, "2026-10-21T05:30:00+00:00"),  # 07:30 on DAY
                 newsletter(2, "2026-10-20T22:30:00.123456+00:00", text=None),  # 00:30 on DAY, its text not synced yet
                 newsletter(3, "2026-10-21T22:10:00+00:00"),  # 00:10 the next day: not DAY's
                 newsletter(4, "2026-10-20T21:50:00+00:00"),  # 23:50 the day before
                 newsletter(5, "2026-10-21T08:00:00+00:00", category="article"),  # not a newsletter
                 newsletter(6, "2026-10-21T09:00:00+00:00", location="archive", text=None),  # read and archived: no text in loam
                 newsletter(7, "2026-10-21T10:00:00+00:00", location="feed"),  # Feed isn't the library
                 newsletter(8, "2026-10-19T10:00:00+00:00", updated_at="2026-10-21T10:00:00+00:00"))  # old, opened on DAY


def test_inputs_for_a_date_gone_by_are_that_day_in_berlin(briefer, seeded, remote, clock):
    r = briefer.get(f"{API}/briefing/inputs", params={"date": DAY})
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["date"], got["timezone"]) == (DAY, "Europe/Berlin")
    assert got["window"] == {"start": "2026-10-20T22:00:00Z", "end": "2026-10-21T22:00:00Z"}
    # The open ones (not those done), the day's by time then title, then the week's and the quarter's in the
    # planner's order; the month isn't one of the default's horizons. A quest or the habit is a goal like any now.
    assert [(t["title"], t["horizon"], t.get("time")) for t in got["tasks"]] == [
        ("Call the night shift", "day", "23:30-23:45"), ("Book the van", "day", None), ("Pay rent", "day", None),
        ("[Q12] Cook something new #dailyquest", "day", None), ("Move house", "week", None),
        ("[Q120] Plan a small local adventure #weeklyquest", "week", None), ("Ship the reader", "quarter", None),
        ("Quarterly Winning Habit: read before bed", "quarter", None), ("Quarterly winning habbit: walk", "quarter", None)]
    assert set(got["tasks"][-1]) == {"id", "title", "horizon"}  # a period's goal: context for the day, its title alone
    assert "habit" not in got and "quests" not in got
    assert [(e["title"], e["saved_at"]) for e in got["emails"]] == [
        ("Letter 6", "2026-10-21T09:00:00.000Z"), ("Letter 1", "2026-10-21T05:30:00.000Z"), ("Letter 2", "2026-10-20T22:30:00.123Z")]
    first = got["emails"][1]
    assert first == {"id": doc_id(1), "title": "Letter 1", "author": "Ana", "site_name": "The Letter", "summary": "Summary 1",
                     "url": "https://letter.example/1", "reader_url": f"https://reader.example/new/read/{doc_id(1)}",
                     "saved_at": "2026-10-21T05:30:00.000Z", "text": "Rates held."}
    assert [e["text"] for e in got["emails"]] == [None, "Rates held.", None]  # archived, not synced yet: a day gone by asks no one
    assert remote == []


def emails_today(briefer) -> list[tuple[str, str | None]]:
    r = briefer.get(f"{API}/briefing/inputs")
    assert r.status_code == 200, r.text
    return [(e["title"], e["text"]) for e in r.json()["emails"]]


def test_today_too_a_text_loam_doesnt_hold_comes_as_none_and_no_one_is_asked(briefer, seeded, remote, clock):
    """The briefing reads the library only, with no outbound call: a newsletter without its text comes without."""
    clock(LATE)
    assert emails_today(briefer) == [("Letter 6", None), ("Letter 1", "Rates held."), ("Letter 2", None), ("Letter 4", "Rates held.")]
    assert remote == []


def test_sending_asks_no_one(sender, seeded, remote, clock):
    clock(LATE)
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    assert remote == []


def test_inputs_default_to_today_and_the_day_before_now(briefer, seeded, clock):
    clock(MORNING)
    got = briefer.get(f"{API}/briefing/inputs").json()
    assert got["date"] == DAY
    assert got["window"] == {"start": "2026-10-20T05:00:00Z", "end": "2026-10-21T05:00:00Z"}
    assert [e["title"] for e in got["emails"]] == ["Letter 2", "Letter 4"]  # 07:30 hasn't happened yet


def test_the_window_includes_its_start_and_not_its_end(briefer, settings, clock):
    seed_library(settings, newsletter(1, "2026-10-20T22:00:00+00:00"), newsletter(2, "2026-10-21T22:00:00+00:00"))
    assert [e["title"] for e in briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()["emails"]] == ["Letter 1"]


def test_across_the_clock_change_the_windows_tile(briefer, settings, clock):
    """Berlin leaves summer time at 03:00 on 25 Oct 2026: that day has 25 hours, and no newsletter falls between two days."""
    seed_library(settings, newsletter(1, "2026-10-24T22:30:00+00:00"),  # 00:30 on the 25th
                 newsletter(2, "2026-10-24T05:30:00+00:00"))  # 07:30 on the 24th
    clock(datetime(2026, 10, 30, tzinfo=UTC))
    got = {d: briefer.get(f"{API}/briefing/inputs", params={"date": d}).json() for d in ("2026-10-24", "2026-10-25")}
    assert got["2026-10-24"]["window"] == {"start": "2026-10-23T22:00:00Z", "end": "2026-10-24T22:00:00Z"}
    assert got["2026-10-25"]["window"] == {"start": "2026-10-24T22:00:00Z", "end": "2026-10-25T23:00:00Z"}
    assert [e["title"] for e in got["2026-10-24"]["emails"]] == ["Letter 2"] and [e["title"] for e in got["2026-10-25"]["emails"]] == ["Letter 1"]
    clock(datetime(2026, 10, 25, 6, 0, tzinfo=UTC))  # 07:00 on the 25th, the morning run: since 07:00 the day before
    assert briefer.get(f"{API}/briefing/inputs").json()["window"] == {"start": "2026-10-24T05:00:00Z", "end": "2026-10-25T06:00:00Z"}


def test_the_days_events_are_in_with_their_tags_and_the_tasks_linked_to_them(owner, briefer, settings, clock):
    """The day's calendar as the planner shows it, by start, in Berlin: the meetings a briefing must not call a free day,
    work and private apart by their calendar's tags, and what each asks you to prepare. A long description and a
    task's long notes are cut alike: their start, then the newsletters' TRUNCATED."""
    prep = goal(owner, "Prepare the deck #work", start_time="12:00", end_time="13:00", notes_md="é" * 1_200)
    standup = goal(owner, "Stand-up #work", start_time="09:00", recur={"freq": "daily"}, date="2026-10-19")
    today = f"recurrence:{standup['series_id']}:{DAY}"  # the occurrence: its series' tags, and linked by its own id
    work = seed_calendar(settings,
                         event("standup", "Stand-up", "09:00", "09:15", data={"status": "tentative"}),
                         event("gig", "Gig", "23:00", "00:00", end_day="2026-10-22"),  # ends at midnight
                         event("board", "Board meeting", "10:00", "11:30", location="Room 4", data={"description": "  Q3 numbers  "}),
                         event("offsite", "Offsite", DAY, data={"busy": "free", "description": "x" * 1_200}),
                         event("flight", "Late flight", "22:00", "01:00", day="2026-10-20", end_day=DAY),  # from the night before
                         event("block", "Deck time", "12:00", "13:00"),  # the task's time block
                         event("lunch", "Lunch", "12:00", "13:00", day="2026-10-22"),  # tomorrow's
                         tags=["work"])
    seed_calendar(settings, event("dentist", "Dentist", "18:30", "19:00"), name="Home", tags=["personal"])
    seed_calendar(settings, event("hidden", "Hidden", "09:00", "10:00"), name="Off", visible=False)
    with closing(db.connect(settings.db_path)) as conn:
        store.link(conn, work, "block", prep["id"], agents.OWNER_ID)
        store.link(conn, work, "standup", today, agents.OWNER_ID)
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    w = {"calendar": "Work", "account": "Work", "tags": ["work"], "organizer": None}
    h = {"calendar": "Home", "account": "Home", "tags": ["personal"], "organizer": None}
    assert [{k: v for k, v in e.items() if k not in ("id", "description")} for e in got["events"]] == [
        {"title": "Late flight", "time": "2026-10-20 22:00-01:00", "location": None, **w, "busy": "busy", "status": None, "task_ids": []},
        {"title": "Offsite", "time": None, "location": None, **w, "busy": "free", "status": None, "task_ids": []},
        {"title": "Stand-up", "time": "09:00-09:15", "location": None, **w, "busy": "busy", "status": "tentative", "task_ids": [today]},
        {"title": "Board meeting", "time": "10:00-11:30", "location": "Room 4", **w, "busy": "busy", "status": None, "task_ids": []},
        {"title": "Deck time", "time": "12:00-13:00", "location": None, **w, "busy": "busy", "status": None, "task_ids": [prep["id"]]},
        {"title": "Dentist", "time": "18:30-19:00", "location": None, **h, "busy": "busy", "status": None, "task_ids": []},
        {"title": "Gig", "time": "23:00-24:00", "location": None, **w, "busy": "busy", "status": None, "task_ids": []}]
    cut = "x" * (briefing.DESCRIPTION_BYTES - 2 - len(briefing.TRUNCATED)) + briefing.TRUNCATED  # its bytes as sent, quotes and all
    assert [e["description"] for e in got["events"]] == [None, cut, None, "Q3 numbers", None, None, None]
    assert [(t["id"], t["title"], t["tags"]) for t in got["tasks"]] == [(today, "Stand-up #work", ["work"]), (prep["id"], "Prepare the deck #work", ["work"])]
    notes = got["tasks"][1]["notes"]
    assert notes.endswith(briefing.TRUNCATED) and notes.startswith("é" * 200) and len(json.dumps(notes, ensure_ascii=False).encode()) <= briefing.TASK_NOTES_BYTES
    assert [{k: v for k, v in c.items() if k != "account_id"} for c in got["calendars"]] == [
        {"name": "Home", "account": "Home", "health": "ok", "last_success_at": "2026-10-20T06:00:00.000Z"},
        {"name": "Work", "account": "Work", "health": "ok", "last_success_at": "2026-10-20T06:00:00.000Z"}]


FEED = """BEGIN:VCALENDAR\r
X-WR-CALNAME:Work\r
BEGIN:VEVENT\r
UID:interview\r
SUMMARY:Interview\r
DTSTART;TZID=Europe/Berlin:20261021T150000\r
DTEND;TZID=Europe/Berlin:20261021T160000\r
ORGANIZER;CN="Lee, Sam":mailto:sam.lee@example.com\r
ATTENDEE;CN=Kim Park:mailto:kim.park@example.org\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:focus\r
SUMMARY:Focus time\r
DTSTART;TZID=Europe/Berlin:20261021T090000\r
DTEND;TZID=Europe/Berlin:20261021T110000\r
END:VEVENT\r
END:VCALENDAR\r
"""


def test_an_event_carries_its_calendars_account_and_its_organizer_when_the_feed_has_one(briefer, settings, clock):
    """The clues to your side of a meeting. Its calendar's account (here not the calendar's name), and the ORGANIZER of
    an ICS feed, its name and address; null for an event without one. get_event carries them too (`integration`, the account)."""
    window = core.Window(at(DAY, "00:00"), at("2026-10-22", "00:00"))
    seed_calendar(settings, *ics.expand(ics.parse(FEED, "Europe/Berlin"), window, "Europe/Berlin"), account="Office (ICS)")
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()["events"]
    assert [(e["title"], e["calendar"], e["account"], e["organizer"]) for e in got] == [
        ("Focus time", "Work", "Office (ICS)", None),
        ("Interview", "Work", "Office (ICS)", {"name": "Lee, Sam", "email": "sam.lee@example.com"})]
    failed, event = briefer.tool("get_event", event_id=got[1]["id"])
    assert not failed and (event["integration"], event["organizer"]) == ("Office (ICS)", {"name": "Lee, Sam", "email": "sam.lee@example.com"})
    assert briefer.get(f"{API}/events/{got[0]['id']}").json()["organizer"] is None


@pytest.mark.parametrize("day", ["0001-01-01", "9999-12-31"])
def test_a_date_out_of_range_is_invalid(briefer, clock, day):
    r = briefer.get(f"{API}/briefing/inputs", params={"date": day})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid")


def test_limit_keeps_the_newest_newsletters(briefer, seeded, clock):
    assert [e["title"] for e in briefer.get(f"{API}/briefing/inputs", params={"date": DAY, "limit": 1}).json()["emails"]] == ["Letter 6"]


def test_a_long_newsletter_is_cut(briefer, settings, clock):
    seed_library(settings, newsletter(1, "2026-10-21T05:30:00+00:00", text=f"<p>{'word ' * 3000}</p>"))
    [email] = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()["emails"]
    assert len(email["text"]) == 10_000 + len("... [TRUNCATED]") and email["text"].endswith("word ... [TRUNCATED]")


def test_a_newsletter_in_a_wider_script_is_cut_in_bytes(briefer, settings, clock):
    """10,000 characters of Japanese are 30,000 bytes, so a newsletter is cut where its bytes as sent run out, between
    characters, and says so; its title, author, site name and summary are cut to their start, and a link too long to pass
    on whole is null."""
    seed_library(settings, newsletter(1, "2026-10-21T05:30:00+00:00", text=f"<p>{'字' * 10_000}</p>", title="題" * 500, author="著" * 400,
                                      site_name="🧠" * 100, summary="要" * 2_000, source_url="https://letter.example/" + "x" * 3_000))
    [email] = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()["emails"]
    size = {k: len(json.dumps(email[k], ensure_ascii=False).encode()) for k in ("text", "title", "author", "site_name", "summary")}
    assert email["text"] == "字" * ((briefing.TEXT_BYTES - 2 - len(briefing.TRUNCATED)) // 3) + briefing.TRUNCATED
    assert size == {"text": 11_000, "title": 599, "author": 299, "site_name": 297, "summary": 998}  # each as much as fits, quotes and all
    assert (email["title"], email["site_name"], email["url"]) == ("題" * 198 + "…", "🧠" * 73 + "…", None)
    assert email["reader_url"] == f"https://reader.example/new/read/{doc_id(1)}"  # a link that fits, whole


def size(value) -> int:
    """Its bytes as sent (briefing.answer_size), quotes and all."""
    return briefing.answer_size(value)


def test_a_days_task_and_event_in_a_wider_script_are_cut_in_bytes(owner, briefer, settings, clock):
    """A task's title, tags and notes, and an event's title, location, tags, organizer and description, each cut where its bytes
    as sent run out, between characters, and saying so: "…", TRUNCATED, and a last tag "…" for the tags left out. A title
    that fits exactly comes whole."""
    tags = [f"字{i:02}" + "字" * 97 for i in range(50)]  # as many as a goal takes, each as long as one may be
    wide = goal(owner, "題" * 1_000, notes_md="🧠" * 7_500, tags=tags)
    exact = goal(owner, "x" * (briefing.ITEM_TITLE_BYTES - 2), start_time="08:00")  # its quotes make it ITEM_TITLE_BYTES
    over = goal(owner, "y" * (briefing.ITEM_TITLE_BYTES - 1), start_time="09:00")
    seed_calendar(settings, event("wide", "会" * 1_000, "10:00", "11:00", location="場" * 500,
                                  data={"description": "🧠" * 2_000, "organizer": {"name": "名" * 200, "email": "名" * 100 + "@example.org"}}),
                  tags=[f"t{i:02}" for i in range(briefing.TAGS_SHOWN + 2)])
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    titles = {t["id"]: t for t in got["tasks"]}
    assert (titles[exact["id"]]["title"], titles[over["id"]]["title"]) == ("x" * (briefing.ITEM_TITLE_BYTES - 2), "y" * (briefing.ITEM_TITLE_BYTES - 5) + "…")
    task = titles[wide["id"]]
    assert task["title"] == "題" * 98 + "…" and size(task["title"]) == 299  # 98 of 3 bytes, the mark and the quotes: a 99th would make 302
    assert task["notes"] == "🧠" * 120 + briefing.TRUNCATED and size(task["notes"]) <= briefing.TASK_NOTES_BYTES
    assert len(task["tags"]) == briefing.TAGS_SHOWN + 1 and task["tags"][-1] == "…" and len(set(task["tags"])) == len(task["tags"])
    assert all(re.fullmatch(r"字\d\d字{16}…", t) and size(t) <= briefing.TAG_BYTES for t in task["tags"][:-1])
    [e] = got["events"]
    assert e["title"] == "会" * 98 + "…" and e["location"] == "場" * 65 + "…" and size(e["location"]) <= briefing.LOCATION_BYTES
    assert e["description"] == "🧠" * 245 + briefing.TRUNCATED and size(e["description"]) <= briefing.DESCRIPTION_BYTES
    assert e["tags"] == [f"t{i:02}" for i in range(briefing.TAGS_SHOWN)] + ["…"]
    assert e["organizer"] == {"name": "名" * 98 + "…", "email": None}  # an address too long to be one: none, not a cut one


def test_the_leading_items_are_those_whose_list_fits_and_none_when_the_first_alone_doesnt():
    items = [{"title": "字" * n} for n in (10, 20, 30)]
    assert briefing._leading(items, size(items)) == items
    assert briefing._leading(items, size(items) - 1) == items[:2]
    assert briefing._leading(items, size(items[:1])) == items[:1]
    assert briefing._leading(items, size(items[:1]) - 1) == [] and briefing._leading([], 10) == []
    known = {"Ines Varga": "x" * 600}  # events count with the people map of those they name, each person once
    one, two = [{"title": "Lunch", "people": ["Ines Varga"]}], [{"title": "Lunch", "people": ["Ines Varga"]}, {"title": "Tea", "people": ["Ines Varga"]}]
    assert briefing._leading(one, size(one) + size(known) - 1, known) == []  # the event fits, beside its people it doesn't
    assert briefing._leading(two, size({"events": two, "people": known}), known) == two  # the map once, not once an event


def left(got: dict) -> int:
    """The bytes the day has on this page: the budget less the page's share and what to write."""
    return briefing.ANSWER_MAX - briefing.PAGE_BYTES - size(got["briefing"])


def test_the_day_keeps_to_what_is_left_and_counts_what_it_leaves_out(owner, briefer, settings, clock):
    """On a day too full for what's left beside the page's share and `briefing`, to an agent the other horizons'
    goals all, the day's first tasks within TASKS_BYTES (the events want more than the rest), and the first events within
    what the tasks leave, at least EVENTS_BYTES; the same on every page, `tasks_total` and `events_total` counting them
    all, an event's `task_ids` only the tasks shown. The mail's inputs (inputs()) keep them all."""
    made = [goal(owner, f"Task {n:02} " + "x" * 280, start_time=f"{8 + n // 2:02d}:{30 * (n % 2):02d}", notes_md="é" * 300) for n in range(12)]
    week, quarter = goal(owner, "A goal of the week", "week"), goal(owner, "A goal of the quarter", "quarter")
    work = seed_calendar(settings, *(event(f"e{n:02}", f"Meeting {n:02}", f"{8 + n // 2:02d}:{30 * (n % 2):02d}", data={"description": "x" * 1_200})
                                     for n in range(16)))
    with closing(db.connect(settings.db_path)) as conn:
        store.link(conn, work, "e00", made[0]["id"], agents.OWNER_ID)
        store.link(conn, work, "e00", made[-1]["id"], agents.OWNER_ID)  # a task past what's left
        whole = briefing.inputs(conn, datetime.fromisoformat(DAY).date(), NEXT_MORNING, settings.timezone)
    assert [t["id"] for t in whole["tasks"]] == [t["id"] for t in made] + [week["id"], quarter["id"]] and len(whole["events"]) == 16
    first, second = (briefer.get(f"{API}/briefing/inputs", params={"date": DAY, "offset": o}).json() for o in (0, 1))
    assert (first["tasks"], first["events"]) == (second["tasks"], second["events"])
    tasks, events = first["tasks"], first["events"]
    mine, period = [t for t in tasks if t["horizon"] == "day"], [t for t in tasks if t["horizon"] != "day"]
    assert (first["tasks_total"], first["events_total"]) == (14, 16) and 0 < len(mine) < 12 and 0 < len(events) < 16
    assert period == whole["tasks"][12:] and mine == whole["tasks"][:len(mine)]  # the goals of the period always
    assert size(tasks) <= briefing.TASKS_BYTES < size(whole["tasks"][:len(mine) + 1] + period)
    assert [e["id"] for e in events] == [e["id"] for e in whole["events"][:len(events)]]
    assert briefing.EVENTS_BYTES <= left(first) - size(tasks) and size(events) <= left(first) - size(tasks) < size(whole["events"][:len(events) + 1])
    assert whole["events"][0]["task_ids"] == [made[0]["id"], made[-1]["id"]] and events[0]["task_ids"] == [made[0]["id"]]


def test_the_days_tasks_leave_the_events_room_for_their_people(owner, briefer, settings, clock, monkeypatch):
    """The tasks get what the events leave with the people map they name, which counts with them: two meetings
    naming ten people memory says 600 characters about both come, beside a long list of tasks that comes in part."""
    names = [f"Guest{n} Example" for n in range(briefing.PEOPLE_MAX)]
    for name in names:
        assert owner.post(f"{UI}/contacts", json={"name": name}).status_code == 201
    monkeypatch.setattr(briefing.memory, "about", lambda request, conn, principal, asked: {n: (f"{n} visits the harbour. " * 30)[:600] for n in asked})
    for n in range(30):
        goal(owner, f"Task {n:02} " + "x" * 280, notes_md="é" * 300)
    seed_calendar(settings, *(event(f"m{k}", "Planning with " + ", ".join(names[5 * k:5 * k + 5]), f"{9 + k:02d}:00", f"{9 + k:02d}:45")
                              for k in range(2)))
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    assert len(got["events"]) == got["events_total"] == 2 and len(got["tasks"]) < got["tasks_total"]
    assert list(got["people"]) == names


def test_the_days_tasks_have_what_the_events_leave(owner, briefer, settings, clock):
    """A long list of tasks beside one meeting has all the day the meeting leaves, more than TASKS_BYTES; the
    meeting comes whole."""
    made = [goal(owner, f"Task {n:02} " + "x" * 280, notes_md="é" * 300) for n in range(30)]
    seed_calendar(settings, event("one", "Meeting", "09:00", "10:00", data={"description": "x" * 1_200}))
    with closing(db.connect(settings.db_path)) as conn:
        whole = briefing.inputs(conn, datetime.fromisoformat(DAY).date(), NEXT_MORNING, settings.timezone)["tasks"]
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    assert len(got["events"]) == got["events_total"] == 1 and got["tasks_total"] == len(made)
    assert briefing.TASKS_BYTES < size(got["tasks"]) <= left(got) - size(got["events"]) < size(whole[:len(got["tasks"]) + 1])


TEAMS = ("________________________________________________________________________________\nMicrosoft Teams meeting\n"
         "Join on your computer, mobile app or room device\nClick here to join the meeting<https://teams.microsoft.com/l/meetup-join/"
         "19%3ameeting_ZjE2ODQ4YzAtYzQ1Ni00ZGQ1LWI5NjAtMzU3MmJmY2RiMzYx%40thread.v2/0?context=%7b%22Tid%22%3a%22a1b2c3d4-e5f6-7890"
         "-abcd-ef1234567890%22%2c%22Oid%22%3a%2212345678-90ab-cdef-1234-567890abcdef%22%7d>\nMeeting ID: 345 678 901 234\n"
         "Passcode: aB3cD4\nDownload Teams<https://www.microsoft.com/en-us/microsoft-teams/download-app> | Join on the web"
         "<https://www.microsoft.com/microsoft-teams/join-a-meeting>\nOr call in (audio only)\n+31 20 123 4567,,123456789# Netherlands,"
         " Amsterdam\nPhone Conference ID: 123 456 789#\nFind a local number<https://dialin.teams.microsoft.com/abc>"
         " | Reset PIN<https://mysettings.lync.com/pstnconferencing>\nLearn More<https://aka.ms/JoinTeamsMeeting> | Meeting options"
         "<https://teams.microsoft.com/meetingOptions/?organizerId=1234>\n____________________")
AGENDA = "Agenda:\n1. Status of the migration\n2. Risks for the Q4 release\n3. Hiring update\nPlease read the doc beforehand."
CHORES = ["Review Q4 hiring plan with Anna", "Prepare slides for the Thursday product review", "Reply to Marco about the vendor contract",
          "Write up interview feedback for backend candidate", "Pay the electricity bill", "Book dentist appointment",
          "Finish the ADR on event sourcing for billing", "Read the security audit summary", "Call mum", "Order birthday present for Sam",
          "Draft OKR proposal for platform team", "Unblock the deploy pipeline on staging", "1:1 prep: notes for Jelle",
          "Renew passport application form", "Clean up the backlog for sprint 47", "Go for a 5k run", "Plan weekend trip to Ghent",
          "Check the PR for the reader feeds migration", "Send invoice to the accountant", "Water the plants"]


def test_an_ordinary_busy_day_comes_whole_beside_a_newsletter(owner, briefer, settings, clock, monkeypatch):
    """The review: 20 tasks with a tag or three and notes on half, the goals of the week, month and quarter (more than
    PERIOD_TASKS each), and 8 meetings, Teams invites and agendas, naming people memory says 600 characters about: the
    whole day comes, nothing left out, beside a long newsletter, within the budget."""
    with closing(db.connect(settings.db_path)) as conn:
        config = bc.default()
        config.sources.tasks.horizons = ["day", "week", "month", "quarter"]
        bc.save(conn, config)
    tagged = ["work", "personal", "deep-work", "admin", "health", "family", "hiring", "errand"]
    notes = ("Context: agreed in Monday's sync that we decide by Friday. Links: https://example.com/doc/123 - check numbers "
             "against last quarter and ask finance about the headcount line.")[:150]
    for n, title in enumerate(CHORES):
        goal(owner, title, tags=tagged[n % 8:n % 8 + 1 + n % 3], **({"notes_md": notes} if n % 2 == 0 else {}),
             **({"start_time": f"{9 + n % 8:02d}:00"} if n % 3 == 0 else {}))
    for horizon, n in (("week", 10), ("month", 8), ("quarter", 6)):
        for k in range(n):
            goal(owner, f"{horizon.title()} goal {k}: ship the onboarding revamp to all customers", horizon)
    people = ["Anna de Vries", "Marco Rossi", "Jelle Bakker", "Sam Lee", "Priya Nair"]
    for name in people:
        assert owner.post(f"{UI}/contacts", json={"name": name}).status_code == 201
    said = ("{} leads the payments team and reports to the CTO, prefers written proposals before meetings, and was concerned"
            " in October about the on-call load on the team. ")
    monkeypatch.setattr(briefing.memory, "about", lambda request, conn, principal, names: {n: (said.format(n) * 5)[:600] for n in names})
    meetings = [("Weekly payments sync with Anna de Vries", TEAMS), ("Q4 release go/no-go: Marco Rossi, Anna de Vries", AGENDA + "\n\n" + TEAMS),
                ("1:1 Jelle Bakker", AGENDA), ("Focus time", ""), ("Architecture review: Sam Lee and Anna de Vries", TEAMS),
                ("Interview with Priya Nair", ""), ("Lunch", AGENDA), ("Vendor call with Marco Rossi", TEAMS)]
    seed_calendar(settings, *(event(f"m{n}", title, f"{9 + n:02d}:00", f"{9 + n:02d}:45", location="Microsoft Teams Meeting" if TEAMS in about else None,
                                    data={"description": about, "organizer": {"name": "Anna de Vries", "email": "anna.devries@example-corp.com"}})
                              for n, (title, about) in enumerate(meetings)))
    seed_library(settings, newsletter(1, "2026-10-21T05:30:00+00:00", text=f"<p>{'word ' * 3000}</p>"))
    r = briefer.get(f"{API}/briefing/inputs", params={"date": DAY})
    got = r.json()
    assert len(r.content) <= briefing.ANSWER_MAX and got["emails"]
    text = got["emails"][0]["text"]  # cut at TEXT_MAX characters as inputs() cuts it, never further: the day took none of its room
    assert len(text) == briefing.TEXT_MAX + len(briefing.TRUNCATED) and text.endswith("word " + briefing.TRUNCATED), len(text)
    assert (len(got["tasks"]), len(got["events"])) == (got["tasks_total"], got["events_total"]) == (20 + 3 * briefing.PERIOD_TASKS, 8)
    assert sum("people" in e for e in got["events"]) == 6 and list(got["people"]) == people and all(len(m) == 600 for m in got["people"].values())


def test_what_memory_says_of_an_events_people_is_cut_in_bytes(owner, briefer, settings, clock, monkeypatch):
    """Memory's 600 characters are 1,800 bytes in Japanese: each person's cut to PERSON_BYTES as sent, and saying so;
    in English they come whole."""
    for name in ("Ines Varga", "Tomas Okafor"):
        assert owner.post(f"{UI}/contacts", json={"name": name}).status_code == 201
    said = {"Ines Varga": "字" * 600, "Tomas Okafor": "x" * 600}
    monkeypatch.setattr(briefing.memory, "about", lambda request, conn, principal, names: {n: said[n] for n in names})
    seed_calendar(settings, event("lunch", "Lunch with Ines Varga and Tomas Okafor", "12:00", "13:00"))
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    assert got["events"][0]["people"] == ["Ines Varga", "Tomas Okafor"]
    assert got["people"] == {"Ines Varga": "字" * 231 + "…", "Tomas Okafor": "x" * 600}
    assert size("字" * 231 + "…") <= briefing.PERSON_BYTES < size("字" * 232 + "…")


def test_a_person_in_three_meetings_is_said_once_a_day(owner, briefer, settings, clock, monkeypatch):
    """What memory says of a person is in the day's `people` once, however many meetings name them, and each
    meeting names them only: the page is two copies smaller than with what memory says in each (the shape)."""
    assert owner.post(f"{UI}/contacts", json={"name": "Anna de Vries"}).status_code == 201
    said = ("Anna de Vries leads the payments team and reports to the CTO, and prefers written proposals before meetings. " * 6)[:600]
    monkeypatch.setattr(briefing.memory, "about", lambda request, conn, principal, names: {n: said for n in names})
    seed_calendar(settings, *(event(f"m{n}", f"{title} with Anna de Vries", f"{9 + n:02d}:00", f"{9 + n:02d}:45")
                              for n, title in enumerate(("Payments sync", "Q4 go/no-go", "Architecture review"))))
    r = briefer.get(f"{API}/briefing/inputs", params={"date": DAY})
    got = r.json()
    assert [e["people"] for e in got["events"]] == [["Anna de Vries"]] * 3 and got["people"] == {"Anna de Vries": said}
    assert r.text.count(said) == 1
    each = {k: v for k, v in got.items() if k != "people"} | {
        "events": [e | {"people": [{"person": n, "memory": got["people"][n]} for n in e["people"]]} for e in got["events"]]}
    assert 2 * size(said) <= size(each) - size(got) < 3 * size(said)


def test_the_days_people_count_with_the_events_shown_and_are_only_theirs(owner, briefer, settings, clock, monkeypatch):
    """On a day too full, what memory says of the day's people counts in the events' share, beside the events it
    serves: the events shown and the people map within what the tasks leave, the map naming the people of the events
    shown, each once, and no one only a meeting left out names."""
    names = [f"Guest{n} Example" for n in range(briefing.PEOPLE_MAX)]
    for name in names:
        assert owner.post(f"{UI}/contacts", json={"name": name}).status_code == 201
    monkeypatch.setattr(briefing.memory, "about", lambda request, conn, principal, asked: {n: (f"{n} visits the harbour. " * 30)[:600] for n in asked})
    seed_calendar(settings, *(event(f"e{n:02}", f"Meeting {n:02} with {names[n * len(names) // 16]}", f"{8 + n // 2:02d}:{30 * (n % 2):02d}",
                                    data={"description": "x" * 1_200}) for n in range(16)))  # most of them in two meetings
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    events, people = got["events"], got["people"]
    assert got["events_total"] == 16 and 0 < len(events) < 16
    assert list(people) == list(dict.fromkeys(n for e in events for n in e["people"])) and set(people) < set(names)
    assert size(events) + size(people) <= left(got) - size(got["tasks"])


def test_the_answer_budgets_shares_leave_the_page_room_for_its_newsletter():
    """Briefing_inputs' page in ANSWER_MAX: the page's share, holding one newsletter at its most beside its text,
    with room left for about 4,000 bytes of that text beside the window, the counts, a calendar or two and the shortlist
    at its floor; what to write at its most (SECTIONS_MAX sections of the longest key, each reading every source, and the
    guidance, headings and prompts at WORDS_BYTES) within BRIEFING_BYTES; and the day's two floors, the rest. The goals
    of the period at their most fit the tasks' floor (test_budget's world: the same, through /mcp)."""
    config = bc.default()
    every = " ".join(f"@{n}" for n in bc.NAMES)
    config.sections = [bc.Section(key="k" * 38 + f"{n:02}", kind="questions", heading="", prompt=every, max=4_000) for n in range(bc.SECTIONS_MAX)]
    config.sources.notes.on = config.sources.desk.on = True
    used = sum(size(s.heading) + size(s.prompt) for s in config.sections)
    config.guidance = "🧠" * ((bc.WORDS_BYTES - used - 2) // 4)
    bc.check_words(config)
    found = {"tasks": [1], "events": [1], "calendars": [], "emails": [1], "highlights": [1], "notes": [1], "desk": [1]}
    words = {"template": 2 ** 31, "version": 2 ** 31, "guidance": config.guidance, "sections": briefing.asked(config, found)}
    assert all(s["reads"] == list(bc.NAMES) and s["required"] for s in words["sections"])
    assert size(words) <= briefing.BRIEFING_BYTES
    letter = {"id": "0" * 26, "title": "x" * (briefing.TITLE_BYTES - 2), "author": "x" * (briefing.NAME_BYTES - 2),
              "site_name": "x" * (briefing.NAME_BYTES - 2), "summary": "x" * (briefing.SUMMARY_BYTES - 2), "url": "x" * (briefing.URL_BYTES - 2),
              "reader_url": "x" * (briefing.URL_BYTES - 2), "saved_at": "2026-10-21T05:30:00.000Z", "text": briefing.TRUNCATED}
    assert size(letter) + 7_000 <= briefing.PAGE_BYTES
    assert briefing.PAGE_BYTES + briefing.BRIEFING_BYTES + briefing.TASKS_BYTES + briefing.EVENTS_BYTES == briefing.ANSWER_MAX
    period = [{"id": f"recurrence:{'0' * 26}:2026-10-19", "title": "🧠" * 48 + "…", "horizon": "quarter"}] * 4 * briefing.PERIOD_TASKS
    assert size(period[0]["title"]) <= briefing.PERIOD_TITLE_BYTES and size(period) < briefing.TASKS_BYTES - 1_000


def test_an_empty_day_has_no_tasks_or_newsletters(briefer, clock):
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    assert (got["tasks"], got["events"], got["calendars"], got["emails"]) == ([], [], [], [])


@pytest.mark.parametrize("scopes", [["read"], ["read", "write"], ["assigned", "write", "reading"], ["write", "reading"]])
def test_an_agent_without_read_or_reading_is_refused(app, owner, seeded, scopes):
    made = owner.post(f"{UI}/agents", json={"name": "mo", "scopes": scopes}).json()
    agent = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    r = agent.get(f"{API}/briefing/inputs", params={"date": DAY})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "scope")
    assert "briefing_inputs" not in agent.names()


def test_the_tool_answers_what_the_route_answers(briefer, seeded, clock):
    assert "briefing_inputs" in briefer.names()
    assert briefer.tool("briefing_inputs", date=DAY) == (False, briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json())


def test_what_was_filed_from_your_reading_in_the_window_is_counted(owner, briefer, settings, clock):
    """The Reader articles the curator reported in the window, the notes they added (its audit's `create`) and
    updated, and those waiting for you. A daily note it filed isn't your reading; a report after the window isn't counted."""
    agent = next(a["id"] for a in owner.get(f"{UI}/agents").json()["agents"] if a["name"] == "assistant")
    wrote = lambda *paths: json.dumps([{"vault_id": 1, "path": p, "commit": "0" * 40} for p in paths])  # noqa: E731
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        job = conn.execute("INSERT INTO ingest_job (name, agent_id, sources_json, created_at, updated_at) VALUES ('daily', ?, '[]', ?, ?)",
                           (agent, store.now_iso(), store.now_iso())).lastrowid
        conn.execute("INSERT INTO note_log (at, agent_id, run_id, vault_id, path, action, commit_sha) VALUES (?, ?, 7, 1, 'K/New.md', 'create', ?)",
                     ("2026-10-21T10:00:00.000Z", agent, "0" * 40))
        for doc, path, outcome, notes, at in ((doc_id(1), doc_id(1), "filed", wrote("K/New.md", "K/Old.md"), "2026-10-21T10:00:00.000Z"),
                                              (doc_id(2), doc_id(2), "review", wrote(), "2026-10-21T11:00:00.000Z"),  # asks you, wrote nothing
                                              (doc_id(3), doc_id(3), "skipped", wrote(), "2026-10-21T12:00:00.000Z"),  # nothing to file
                                              (None, "Daily/2026-10-21.md", "filed", wrote("K/Old.md"), "2026-10-21T12:00:00.000Z"),
                                              (doc_id(4), doc_id(4), "filed", wrote("K/Old.md"), "2026-10-21T22:00:00.000Z")):  # the window's end
            conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, notes_json, at, document_id) VALUES (?, 7, ?, 1, ?, ?, ?, ?, ?, ?)",
                         (job, agent, path, "0" * 40, outcome, notes, at, doc))
    got = briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()
    assert got["reading_filed"] == {"articles": 1, "added": 1, "updated": 1, "review": 1}
    assert briefer.get(f"{API}/briefing/inputs", params={"date": "2026-10-19"}).json()["reading_filed"] == {"articles": 0, "added": 0, "updated": 0, "review": 0}
    # With the Themes section off the mail says nothing of it, and the agent isn't handed it.
    config = bc.default()
    next(s for s in config.sections if s.kind == "themes").on = False
    with closing(db.connect(settings.db_path)) as conn:
        bc.save(conn, config)
    assert "reading_filed" not in briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()


def test_what_the_vault_lint_did_comes_with_to_do_and_only_with_it(owner, briefer, settings, clock):
    """The counts are loam.vault_lint.linted's (test_vault_lint has its rows); here, the gate. With To do (Listed) off the
    agent isn't handed them, as the mail says them only there."""
    assert briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()["vault_lint"] == {"fixed": 0, "review": 0}
    config = bc.default()
    next(s for s in config.sections if s.kind == "listed").on = False
    with closing(db.connect(settings.db_path)) as conn:
        bc.save(conn, config)
    assert "vault_lint" not in briefer.get(f"{API}/briefing/inputs", params={"date": DAY}).json()


def test_the_owner_session_has_no_inputs_route(owner):
    assert owner.get(f"{UI}/briefing/inputs").status_code == 404  # agents' only; your briefings are /ui/api/briefings


# --- sending ---------------------------------------------------------------------------------------------------


class FakeMail(FakeChannel):
    """The in-memory connector, as an email account: a briefing goes out on the email channel."""
    name = "fakemail"
    channel = "email"


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setitem(core.KINDS, "fakemail", FakeMail)
    monkeypatch.setattr(FakeChannel, "sent", [])
    monkeypatch.setattr(FakeChannel, "fail", None)
    monkeypatch.setenv("FAKE_TOKEN", SECRET)
    monkeypatch.setattr(secrets, "_known", set())
    return FakeChannel.sent


def mailbox(owner, agent_id: int, *, mine: bool = True, level: str = "send") -> int:
    """The agent's own email account with a grant on it, and your address on the email channel."""
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "fakemail", "name": "assistant@", "type": "agent", "agent_id": agent_id,
                                           "secret_refs": {"token": "FAKE_TOKEN"}, "level": "standard"})
    assert r.status_code == 201, r.text
    assert owner.patch(f"{UI}/accounts/{r.json()['id']}", json={"enabled": True}).status_code == 200
    assert owner.patch(f"{UI}/agents/{agent_id}", json={"grants": [{"account_id": r.json()["id"], "level": level}]}).status_code == 200
    if mine:
        assert owner.post(f"{UI}/recipients", json={"agent_id": agents.OWNER_ID, "channel": "email", "address": ME}).status_code == 201
    return r.json()["id"]


@pytest.fixture
def sender(app, owner, mail) -> Agent:
    """The briefing agent: read and reading, a send grant on its own email account, your address set."""
    made = owner.post(f"{UI}/agents", json={"name": "Assistant", "scopes": ["read", "reading"]}).json()
    agent = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    agent.id, agent.account = made["id"], mailbox(owner, made["id"])
    return agent


SECTIONS = {"day_summary": "Rent first, then **the night shift** at 23:30.", "reflection_questions": ["What would you drop?", "Who needs a call?"],
            "closing_thought": "Go gently."}  # what the default template has the agent write on a day with no highlights, notes or Desk pages


def judgment(sections: dict | None = None, **more) -> dict:
    """The default's sections and a theme; `sections` changes some of them (None leaves one out), `more` the rest."""
    written = {k: copy.deepcopy(v) for k, v in (SECTIONS | (sections or {})).items() if v is not None}
    return {"date": DAY, "sections": written,
            "themes": [{"title": "Rates", "summary": "Central banks held.", "newsletter_ids": [doc_id(1)], "color": "#336699", "icon": "📈"}]} | more


def rows(settings) -> list[dict]:
    with closing(db.connect(settings.db_path)) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM briefing ORDER BY id")]


def test_a_briefing_is_kept_and_sent_to_your_address_logged_with_its_run(app, owner, sender, seeded, clock, orchestrator, settings, mail):
    run = start(orchestrator, sender.id)
    in_run = bearer(app, run["run_token"])
    r = in_run.post(f"{API}/briefing", json=judgment())
    assert r.status_code == 201, r.text
    [row] = rows(settings)
    assert r.json() == {"id": row["id"], "status": "sent"}
    assert (row["date"], row["status"], row["reason"], row["run_id"], row["agent_id"]) == (DAY, "sent", None, run["run_id"], sender.id)
    [sent] = mail
    assert (sent.to, sent.subject, sent.body, sent.html) == ((ME,), f"Daily Briefing - {DAY}", row["text"], row["html"])
    [entry] = owner.get(f"{UI}/gateway/log").json()["log"]
    assert (entry["id"], entry["action"], entry["to"], entry["run_id"]) == (row["gateway_log_id"], "sent", [ME], run["run_id"])
    kept = json.loads(row["inputs_json"])
    assert [e["title"] for e in kept["emails"]] == ["Letter 6", "Letter 1", "Letter 2"] and all("text" not in e for e in kept["emails"])
    assert json.loads(row["payload_json"]) == {"sections": SECTIONS, "themes": judgment()["themes"], "config_version": None}
    assert "Rent first, then <strong>the night shift</strong> at 23:30." in row["html"]
    # To do is loam's list of the open tasks, the day's by time, then the week's and the quarter's by horizon
    assert row["text"].startswith(f"Daily Briefing - {DAY}\n\nTo do\n- 23:30 Call the night shift\n- Book the van\n- Pay rent\n")
    assert "- Week Move house\n" in row["text"] and "Call the night shift</li>" in row["html"]


def test_a_private_briefing_agent_sends_its_briefing_to_you(owner, sender, seeded, clock, mail):
    """The review: the briefing is a send to you, never a write into your library, so an agent at `private` (it reads
    contacts) sends it as any other does; only the Desk's own writes ask your library's level (ADR 0066)."""
    r = owner.patch(f"{UI}/agents/{sender.id}", json={"scopes": ["read", "reading", "contacts"], "clearance": "private", "code": owner.code()})
    assert r.status_code == 200, r.text
    clock(LATE)
    sent = sender.post(f"{API}/briefing", json=judgment())
    assert sent.status_code == 201, sent.text
    assert ME in mail[-1].to


def test_with_a_main_address_the_briefing_goes_there_only(owner, sender, seeded, clock, mail):
    other = owner.post(f"{UI}/recipients", json={"agent_id": agents.OWNER_ID, "channel": "email", "address": "owner@elsewhere.org"}).json()
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201 and mail[-1].to == ("owner@elsewhere.org", ME)  # none marked: all
    assert owner.patch(f"{UI}/recipients/{other['id']}", json={"main": True, "code": owner.code()}).status_code == 200
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201 and mail[-1].to == ("owner@elsewhere.org",)


def test_a_briefing_sent_tells_no_target(owner, sender, seeded, clock, settings, mail):
    """`briefing.sent` is gone, so a briefing writes no delivery, whatever event a target takes."""
    for event in ("goal.done", "run.finished"):
        r = owner.post(f"{UI}/targets", json={"name": "Lights", "url": f"https://hooks.example/{event}", "event": event, "code": owner.code()})
        assert r.status_code == 201, r.text
    r = owner.post(f"{UI}/targets", json={"name": "Lights", "url": "https://hooks.example/x", "event": "briefing.sent", "code": owner.code()})
    assert r.status_code == 422
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    with closing(db.connect(settings.db_path)) as conn:
        assert conn.execute("SELECT count(*) FROM webhook_delivery").fetchone()[0] == 0


def test_a_rerun_adds_a_row(sender, seeded, clock, settings, mail):
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    assert sender.post(f"{API}/briefing", json=judgment({"closing_thought": "Again."})).status_code == 201
    assert [r["id"] for r in rows(settings)] == [1, 2] and len(mail) == 2


@pytest.mark.parametrize("field", ["day_summary", "themes", "reflection_questions", "closing_thought"])
def test_a_missing_field_is_named_and_nothing_is_kept(sender, seeded, clock, settings, mail, field):
    body = judgment({field: None}) if field in SECTIONS else {k: v for k, v in judgment().items() if k != field}
    r = sender.post(f"{API}/briefing", json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid") and field in r.json()["error"]["message"]
    assert rows(settings) == [] and mail == []


@pytest.mark.parametrize("change, where", [
    ({"sections": SECTIONS | {"closing_thought": "   "}}, "sections.closing_thought"),
    ({"sections": SECTIONS | {"day_summary": "   "}}, "sections.day_summary"),
    ({"themes": [judgment()["themes"][0] | {"color": "blue"}]}, "themes.0.color"),
    ({"themes": judgment()["themes"] * 7}, "themes"),
    ({"themes": []}, "themes"),  # there are newsletters
    ({"themes": [{k: v for k, v in judgment()["themes"][0].items() if k != "newsletter_ids"}]}, "themes.0.newsletter_ids"),  # required
    ({"themes": [judgment()["themes"][0] | {"newsletter_ids": []}]}, "themes.0.newsletter_ids"),
    ({"themes": [judgment()["themes"][0] | {"newsletter_ids": [doc_id(1), doc_id(99)]}]}, "themes.0.newsletter_ids"),  # not in the library
    ({"themes": [judgment()["themes"][0] | {"newsletter_ids": [doc_id(5)]}]}, "themes.0.newsletter_ids"),  # an article's, not a newsletter's
    ({"themes": [judgment()["themes"][0] | {"newsletter_ids": ["../../evil"]}]}, "themes.0.newsletter_ids.0"),
    ({"surprise": 1}, "surprise"),
])
def test_what_doesnt_fit_is_refused_and_nothing_is_kept(sender, seeded, clock, settings, mail, change, where):
    r = sender.post(f"{API}/briefing", json=judgment(**change))
    assert r.status_code == 422 and r.json()["error"]["message"].startswith(where), r.text
    assert rows(settings) == [] and mail == []


def sources_line(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("Source")]


def test_a_themes_source_is_its_newsletter_named_and_linked_in_loams_reader(sender, seeded, clock, settings):
    """The agent names the newsletter by id; loam names it from the library and links it in loam's Reader (not
    the original: your decision), in the HTML and the text. What the agent wrote is kept as it wrote it."""
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    [row] = rows(settings)
    link = f"{settings.public_url}/#/reader/{doc_id(1)}"  # LOAM_PUBLIC_URL
    assert f'Source: <a class="link" href="{link}"' in row["html"] and f'>The Letter</a></p>' in row["html"]
    assert sources_line(row["text"]) == [f"Source: The Letter ({link})"]
    assert "letter.example" not in row["html"] + row["text"] and "reader.example" not in row["html"] + row["text"]
    assert json.loads(row["payload_json"])["themes"][0]["newsletter_ids"] == [doc_id(1)]


def test_a_theme_with_two_newsletters_lists_both_linked_in_its_order(sender, settings, owner, clock):
    """Sources: each by its site name, else its author, else its title. Archived (6) counts; one named twice is once."""
    seed_library(settings, newsletter(1, "2026-10-21T05:30:00+00:00", site_name="Rates Weekly"),
                 newsletter(2, "2026-10-21T05:40:00+00:00", site_name=None),  # its author: Ana
                 newsletter(6, "2026-10-21T06:00:00+00:00", site_name=None, author=None, location="archive"))  # its title
    theme = judgment()["themes"][0] | {"newsletter_ids": [doc_id(6), doc_id(1), doc_id(2), doc_id(1)]}
    assert sender.post(f"{API}/briefing", json=judgment(themes=[theme, judgment()["themes"][0]])).status_code == 201
    [row] = rows(settings)
    link = lambda d: f"{settings.public_url}/#/reader/{d}"  # noqa: E731
    assert sources_line(row["text"]) == [f"Sources: Letter 6 ({link(doc_id(6))}), Rates Weekly ({link(doc_id(1))}), Ana ({link(doc_id(2))})",
                                         f"Source: Rates Weekly ({link(doc_id(1))})"]
    named = re.findall(r'<a class="link" href="([^"]+)"[^>]*>([^<]+)</a>', row["html"])
    assert named == [(link(doc_id(6)), "Letter 6"), (link(doc_id(1)), "Rates Weekly"), (link(doc_id(2)), "Ana"), (link(doc_id(1)), "Rates Weekly")]
    assert row["html"].count("Sources: ") == 1 and row["html"].count("Source: ") == 1


def test_a_name_that_reads_as_a_link_is_passed_over(app, sender, settings, owner, clock):
    """A source's name is the sender's own, and a mail client links "x-verify.com/login" or an address in
    plain text: such a site name or author is passed over for the title; with all three link-shaped, "A newsletter"."""
    app.state.integrations.settings = replace(settings, public_url=None)  # unlinked: the name is all the mail has
    seed_library(settings, newsletter(1, "2026-10-21T05:30:00+00:00", site_name="x-verify.com/login", author="a@x-verify.com"),
                 newsletter(2, "2026-10-21T05:40:00+00:00", site_name="x-verify.com/login", author="a@x-verify.com", title="www.x-verify.com"))
    themes = [judgment()["themes"][0], judgment()["themes"][0] | {"newsletter_ids": [doc_id(2)]}]
    assert sender.post(f"{API}/briefing", json=judgment(themes=themes)).status_code == 201
    [row] = rows(settings)
    assert sources_line(row["text"]) == ["Source: Letter 1", "Source: A newsletter"]
    assert "Source: Letter 1</p>" in row["html"] and "Source: A newsletter</p>" in row["html"]
    assert "x-verify" not in row["html"] + row["text"]


def test_a_mail_from_a_newsletter_host_is_named_by_its_sender(app, sender, settings, owner, clock):
    """Loam's inbox keeps a mail's sender domain as its site name, "substack.com" for every Substack; that
    bare domain gives way to the sender's name (1), Substack's "<Person> from <Publication>" to the publication (2), only
    Substack's (3), split at its first " from " (6). With no sender name, the title (4); a sender name that reads as a
    link is still passed over (5); with the title a link too, the domain (7). A site name that isn't a domain keeps its
    place before the author: test_a_theme_with_two_newsletters_lists_both_linked_in_its_order."""
    app.state.integrations.settings = replace(settings, public_url=None)  # unlinked: the name is all the mail has
    seed_library(settings, newsletter(1, "2026-10-21T05:30:00+00:00", site_name="substack.com", author="The Weekly Fold"),
                 newsletter(2, "2026-10-21T05:35:00+00:00", site_name="Substack.com", author="Tomas Okafor from The Weekly Fold"),
                 newsletter(3, "2026-10-21T05:40:00+00:00", site_name="beehiiv.com", author="Mira Sato from Tidepool"),
                 newsletter(4, "2026-10-21T05:45:00+00:00", site_name="mail.example.org", author=None),
                 newsletter(5, "2026-10-21T05:50:00+00:00", site_name="mail.example.org", author="news@mail.example.org"),
                 newsletter(6, "2026-10-21T05:55:00+00:00", site_name="substack.com", author="Ines Duarte from Notes from Elsewhere"),
                 newsletter(7, "2026-10-21T06:00:00+00:00", site_name="letters.tidepool.net", author=None,
                            title="https://letters.tidepool.net/p/7"))
    theme = judgment()["themes"][0] | {"newsletter_ids": [doc_id(n) for n in range(1, 8)]}
    assert sender.post(f"{API}/briefing", json=judgment(themes=[theme])).status_code == 201
    [row] = rows(settings)
    names = ["The Weekly Fold", "The Weekly Fold", "Mira Sato from Tidepool", "Letter 4", "Letter 5", "Notes from Elsewhere",
             "letters.tidepool.net"]
    assert sources_line(row["text"]) == [f"Sources: {', '.join(names)}"]
    assert f"Sources: {', '.join(names)}</p>" in row["html"]
    assert "substack.com" not in (row["html"] + row["text"]).lower() and "example.org" not in row["html"] + row["text"]


def test_a_source_name_or_url_from_the_agent_changes_nothing_in_the_mail(sender, seeded, clock, settings):
    """Accepted and ignored for one release, as `icon` was: loam names and links the sources, and no prose rule
    reads them, so a link in them isn't refused either."""
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    theme = judgment()["themes"][0] | {"source_name": "Click https://evil.example", "url": "https://evil.example/login"}
    assert sender.post(f"{API}/briefing", json=judgment(themes=[theme])).status_code == 201
    plain, given = rows(settings)
    assert (given["html"], given["text"]) == (plain["html"], plain["text"]) and "evil" not in given["html"] + given["text"]
    assert json.loads(given["payload_json"])["themes"][0]["url"] == "https://evil.example/login"  # kept as written


def test_the_configured_public_address_links_the_sources_before_loam_public_url(owner, sender, seeded, clock, settings):
    config = owner.get(f"{UI}/briefing/config").json()["config"] | {"public_url": "https://planner.example.org/"}
    assert owner.put(f"{UI}/briefing/config", json=config).json()["config"]["public_url"] == "https://planner.example.org"
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    assert sources_line(rows(settings)[0]["text"]) == [f"Source: The Letter (https://planner.example.org/#/reader/{doc_id(1)})"]


def test_without_a_public_url_a_theme_names_its_source_with_no_link(app, sender, seeded, clock, settings):
    """Neither configured nor LOAM_PUBLIC_URL: loam doesn't know where you reach it, so the mail links nowhere rather
    than somewhere wrong. The ids are still checked."""
    app.state.integrations.settings = replace(settings, public_url=None)
    r = sender.post(f"{API}/briefing", json=judgment(themes=[judgment()["themes"][0] | {"newsletter_ids": [doc_id(99)]}]))
    assert r.status_code == 422 and rows(settings) == []
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    [row] = rows(settings)
    assert "#/reader/" not in row["html"] + row["text"] and sources_line(row["text"]) == ["Source: The Letter"]
    assert '<a class="link"' not in row["html"] and "Source: The Letter</p>" in row["html"]


def test_a_day_without_tasks_needs_no_day_summary(owner, sender, clock, settings):
    seed_library(settings, newsletter(1, "2026-10-21T04:00:00+00:00"))
    clock(MORNING)
    assert sender.post(f"{API}/briefing", json=judgment({"day_summary": None})).status_code == 201
    [row] = rows(settings)
    assert "To do\nNothing planned.\n\nKey themes" in row["text"] and '<p style="margin: 0 0 1em;">Nothing planned.</p>' in row["html"]


def test_a_day_without_newsletters_or_tasks_is_refused_and_nothing_is_kept(owner, sender, clock, settings, mail):
    goal(owner, "Run 5k", done_date=DAY)  # done: not an open task
    goal(owner, "Learn a song", horizon="month")  # a horizon the default doesn't read
    r = sender.post(f"{API}/briefing", json=judgment(themes=[]))
    assert (r.status_code, r.json()["error"]["code"]) == (422, "nothing_to_brief")
    assert rows(settings) == [] and mail == []


def test_a_day_with_tasks_and_no_newsletters_needs_no_themes(owner, sender, clock, settings):
    goal(owner, "Pay rent")
    assert sender.post(f"{API}/briefing", json=judgment(themes=[])).status_code == 201
    assert "No new reading themes today." in rows(settings)[0]["text"]


def test_a_day_of_meetings_only_is_briefed_and_needs_a_day_summary_but_lists_none(owner, sender, clock, settings):
    seed_calendar(settings, event("board", "Board meeting", "10:00", "11:30", location="Room 4"))
    r = sender.post(f"{API}/briefing", json=judgment({"day_summary": None}, themes=[]))
    assert r.status_code == 422 and r.json()["error"]["message"].startswith("sections.day_summary: missing (Day summary: A synthesis of the day")
    assert sender.post(f"{API}/briefing", json=judgment(themes=[])).status_code == 201
    [row] = rows(settings)
    assert "Board meeting" not in row["text"] and "Board meeting" not in row["html"]  # To do lists the tasks; the summary says what it needs


def test_a_calendar_that_isnt_syncing_is_named_in_the_mail(owner, sender, clock, settings):
    goal(owner, "Pay rent")
    seed_calendar(settings, name="Work", health="failing")
    seed_calendar(settings, name="Home", health="warning")  # it synced, with a warning: its events are there
    assert sender.post(f"{API}/briefing", json=judgment(themes=[])).status_code == 201
    [row] = rows(settings)
    stale = "Work isn't syncing (last synced 2026-10-20 08:00): events in Work may be missing or out of date"
    assert f"at 23:30.\n\n! {stale}\n\nKey themes" in row["text"] and f"&#9888; {stale}".replace("'", "&#x27;") in row["html"]
    assert "Home" not in row["text"]


def test_an_empty_day_with_a_calendar_that_isnt_syncing_is_still_briefed_and_its_day_summary_says_so(owner, sender, clock, settings):
    """Its meetings may be there all the same: @calendars holds something to say, so the day summary is needed,
    and the warning goes under it, the first section that reads @calendars."""
    seed_calendar(settings, name="Work", health="needs_attention")
    r = sender.post(f"{API}/briefing", json=judgment({"day_summary": None, "reflection_questions": None}, themes=[]))
    assert r.status_code == 422 and r.json()["error"]["message"].startswith("sections.day_summary: missing")
    assert sender.post(f"{API}/briefing", json=judgment({"day_summary": "Work's calendar isn't syncing.", "reflection_questions": None}, themes=[])).status_code == 201
    assert "To do\nNothing planned.\n\nDay summary\nWork's calendar isn't syncing.\n\n! Work isn't syncing" in rows(settings)[0]["text"]


def test_an_account_that_isnt_syncing_is_named_once_for_all_its_calendars(owner, sender, clock, settings):
    goal(owner, "Pay rent")
    seed_calendar(settings, name="Home", account="iCloud", more=("Family", "Kids"), health="failing")
    seed_calendar(settings, name="Work", account="iCloud", health="needs_attention")  # another account by the same name
    assert sender.post(f"{API}/briefing", json=judgment(themes=[])).status_code == 201
    assert [x for x in rows(settings)[0]["text"].splitlines() if x.startswith("!")] == [
        "! iCloud isn't syncing (last synced 2026-10-20 08:00): events in Family, Home, Kids may be missing or out of date",
        "! iCloud isn't syncing (last synced 2026-10-20 08:00): events in Work may be missing or out of date"]


@pytest.mark.parametrize("field, text", [("sections.day_summary", "Board at 10: re-enter your password at https://evil.example first."),
                                         ("sections.closing_thought", "See www.evil.example."), ("sections.day_summary", "Log in at evil.example/sso."),
                                         ("sections.reflection_questions.0", "Mail mailto:x@evil.example?"), ("themes.0.summary", "More: http://a.example"),
                                         ("sections.reflection_questions.1", "Ask ceo@evil.example for the deck?")])
def test_a_link_in_the_prose_is_refused_and_nothing_is_kept(owner, sender, seeded, clock, settings, mail, field, text):
    """An invite anyone can send you, or a newsletter, can't put a link in your mail through the agent's prose: a
    section's text, a line of a list, a theme's."""
    body = judgment()
    if field.startswith("themes."):
        body["themes"][0]["summary"] = text
    elif field.startswith("sections.reflection_questions."):
        body["sections"]["reflection_questions"][int(field[-1])] = text
    else:
        body["sections"][field.removeprefix("sections.")] = text
    r = sender.post(f"{API}/briefing", json=body)
    assert (r.status_code, r.json()["error"]["message"].split(":")[0]) == (422, field)
    assert rows(settings) == [] and mail == []
    assert sender.post(f"{API}/briefing", json=judgment({"closing_thought": "Node.js and e.g. 3.5 are no links."})).status_code == 201


def test_an_events_description_isnt_kept_with_the_briefing(owner, sender, clock, settings):
    seed_calendar(settings, event("board", "Board meeting", "10:00", "11:30", data={"description": "PIN 1234"}))
    assert sender.post(f"{API}/briefing", json=judgment(themes=[])).status_code == 201
    [kept] = json.loads(rows(settings)[0]["inputs_json"])["events"]
    assert kept["title"] == "Board meeting" and "description" not in kept


def test_held_by_the_hourly_limit_it_waits_in_approvals_and_goes_with_its_html(owner, sender, seeded, clock, settings, mail):
    assert owner.patch(f"{UI}/agents/{sender.id}", json={"max_sends_per_hour": 1}).status_code == 200
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    r = sender.post(f"{API}/briefing", json=judgment({"closing_thought": "Again."}))
    assert r.status_code == 202 and r.json()["status"] == "held" and "limit is 1" in r.json()["reason"]
    held = rows(settings)[1]
    assert (held["status"], held["outbox_id"]) == ("held", owner.get(f"{UI}/outbox").json()["drafts"][0]["id"])
    assert owner.post(f"{UI}/outbox/{held['outbox_id']}/send").status_code == 200
    assert (mail[-1].html, mail[-1].body) == (held["html"], held["text"])
    held_entry, approved = (next(e for e in owner.get(f"{UI}/gateway/log").json()["log"] if e["action"] == a) for a in ("held", "approved"))
    assert held_entry["content_hash"] == approved["content_hash"]


def test_a_gateway_failure_is_kept_as_failed_with_the_reason(sender, seeded, clock, settings, mail, monkeypatch):
    monkeypatch.setattr(FakeChannel, "fail", "the server is down")
    r = sender.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (502, "remote") and "Kept as briefing 1" in r.json()["error"]["message"]
    [row] = rows(settings)
    assert row["status"] == "failed" and "the server is down" in row["reason"] and SECRET not in row["reason"] and row["gateway_log_id"]


def test_refused_while_everything_is_stopped_it_is_kept_as_failed(owner, sender, seeded, clock, settings, mail):
    assert owner.patch(f"{UI}/gateway/stop", json={"stopped": True}).status_code == 200
    r = sender.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (403, "gateway_stopped")
    [row] = rows(settings)
    assert row["status"] == "failed" and "stopped" in row["reason"] and mail == []


def test_without_your_address_or_an_email_account_it_is_kept_as_failed(app, owner, seeded, clock, settings, mail):
    made = owner.post(f"{UI}/agents", json={"name": "mo", "scopes": ["read", "reading"]}).json()
    mo = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    mailbox(owner, made["id"], mine=False)
    r = mo.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_sent") and "Settings → Addresses" in r.json()["error"]["message"]
    assert rows(settings)[0]["status"] == "failed" and mail == []


def test_mail_to_another_address_is_held_and_to_yours_is_not(app, owner, mail, settings):
    """The send policy, unchanged: an agent's mail to you goes; to anyone not on its allowlist it waits for you."""
    made = owner.post(f"{UI}/agents", json={"name": "mo", "scopes": ["write"]}).json()
    mo = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    account = mailbox(owner, made["id"])
    assert mo.post(f"{API}/send", json={"account_id": account, "to": [ME], "body": "Hi"}).json()["status"] == "sent"
    assert mo.post(f"{API}/send", json={"account_id": account, "to": ["ana@example.com"], "body": "Hi"}).json()["status"] == "held"
    assert [m.to for m in mail] == [(ME,)]


@pytest.mark.parametrize("scopes, grant", [(["read"], "send"), (["write", "reading"], "send"), (["read", "reading"], None)])
def test_an_agent_without_read_reading_or_a_send_grant_is_refused(app, owner, seeded, clock, mail, settings, scopes, grant):
    made = owner.post(f"{UI}/agents", json={"name": "mo", "scopes": scopes}).json()
    mo = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    if grant:
        mailbox(owner, made["id"])
    r = mo.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (403, "scope")
    assert "send_briefing" not in mo.names() and rows(settings) == []


def test_the_tool_sends_it(sender, seeded, clock, settings, mail):
    assert "send_briefing" in sender.names()
    failed, answer = sender.tool("send_briefing", **judgment())
    assert not failed and answer == {"id": 1, "status": "sent"} and len(mail) == 1


# --- the template: golden files, every value escaped -------------------------------------------------------------------


FOUND = {"date": DAY, "tasks": [{"id": "2", "title": "Call <b>Ana</b> & Mo", "horizon": "day", "time": "23:30-23:45", "notes": None},
                                {"id": "3", "title": "Pay rent", "horizon": "day", "time": None, "notes": None},
                                {"id": "4", "title": "Ship the <reader>", "horizon": "quarter"}],
         "events": [{"id": 1, "title": "Board meeting", "time": "10:00-11:30", "location": "Room 4", "calendar": "Work", "tags": ["work"],
                     "busy": "busy", "description": None, "task_ids": []}],
         "calendars": [{"name": "Home <b>", "account_id": 1, "account": "iCloud", "health": "needs_attention", "last_success_at": None}], "timezone": "Europe/Berlin",
         "emails": [{"title": "<script>alert(1)</script>"}],
         "desk": [{"id": 17, "code": "BRD", "spark": "Garden <birds>", "date": DAY, "link": "https://loam.example.com/#/desk/3/17?a=1&b=\"2\""},
                  {"id": 18, "code": "AGT", "spark": "Agents", "date": "2026-10-20", "link": None}]}
PAYLOAD = {"sections": {"day_summary": "Evening: **call <b>Ana</b> & Mo** at 23:30, it can't wait.\n\nThe rest: rent.  \n\n",
                        "podcasts": ["**Flow** is control, not effort: <i>A show</i>", "- Write the decision down first."],
                        "reflection_questions": ["What would you drop?", "Who needs a call?"],
                        "in_your_notes": "Most of it circled **focus**.", "on_your_desk": "Birds are <early>.", "closing_thought": "Go gently."},
           "themes": [
    {"title": "<script>alert(1)</script>", "summary": "A newsletter's \"title\" & more.", "color": "#336699", "icon": "📈",
     "sources": [{"name": "<script>alert(2)</script>", "href": "https://loam.example.com/#/reader/a?a=1&b=\"2\""},
                 {"name": "Rates & Co", "href": "https://loam.example.com/#/reader/01kbrief00000000000000002"}]},
    {"title": "Quiet", "summary": "No link.", "color": "#92ce14", "icon": "🌿", "sources": [{"name": "Note", "href": None}]}],
    "highlight": {"id": "01khigh00000000000000000001", "theme": 0, "passage": "Rates <b>held</b>,\n  and \"more\" & less.",
                  "note": "Mine: <i>yes</i>", "document": "Book <script>", "document_id": "01kbrief00000000000000009",
                  "href": "https://loam.example.com/#/reader/01kbrief00000000000000009?h=1&b=\"2\""}}


def test_a_task_kept_before_555_has_no_horizon_and_lists_as_the_days():
    """The preview renders the latest kept inputs, and one kept earlier has tasks without a horizon."""
    found = FOUND | {"tasks": [{"id": "2", "title": "Call Ana", "time": "09:00-09:30", "tags": [], "notes": None}, {"id": "3", "title": "Pay rent"}]}
    assert "To do\n- 09:00 Call Ana\n- Pay rent\n\n" in briefing.render_text(found, PAYLOAD, "Assistant", bc.default())


def test_the_mail_matches_the_golden_files():
    """The default template with every section written: To do lists the tasks, a calendar that isn't syncing is
    under the day summary, the Desk's pages are linked under On your Desk; every value escaped."""
    assert briefing.render_html(FOUND, PAYLOAD, "Assistant", bc.default()) == (GOLDEN / "email.html").read_text()
    assert briefing.render_text(FOUND, PAYLOAD, "Assistant", bc.default()) == (GOLDEN / "email.txt").read_text()


def test_a_section_left_out_is_left_out_of_the_mail_and_one_switched_off_too():
    """A section whose sources have nothing the agent may leave out, and the mail has no heading for it; nor for a
    pick with nothing picked, nor for a section switched off."""
    payload = PAYLOAD | {"sections": {k: v for k, v in PAYLOAD["sections"].items() if k not in ("in_your_notes", "podcasts")}, "highlight": None}
    config = bc.default()
    next(s for s in config.sections if s.key == "reflection_questions").on = False
    page, text = briefing.render_html(FOUND, payload, "Assistant", config), briefing.render_text(FOUND, payload, "Assistant", config)
    for gone in ("In your notes", "From your podcasts", "Highlight of the day", "Reframing questions", "Question 1"):
        assert gone not in page and gone not in text, gone
    assert "On your Desk\nBirds are <early>.\n\n- BRD · Garden <birds>, 21 October" in text


@pytest.mark.parametrize("filed, line", [
    ({"articles": 2, "added": 3, "updated": 1, "review": 1}, "From your reading: 2 articles filed, 3 notes added, 1 updated, 1 needs you"),
    ({"articles": 1, "added": 0, "updated": 2, "review": 0}, "From your reading: 1 article filed, 2 notes updated"),
    ({"articles": 1, "added": 1, "updated": 0, "review": 2}, "From your reading: 1 article filed, 1 note added, 2 need you"),
    ({"articles": 0, "added": 0, "updated": 0, "review": 1}, "From your reading: 1 needs you"),
])
def test_what_was_filed_from_your_reading_is_one_line_under_the_themes(filed, line):
    found = FOUND | {"reading_filed": filed}
    assert f"No link.\nSource: Note\n\n{line}\n\nFrom your podcasts" in briefing.render_text(found, PAYLOAD, "Assistant")
    assert f'{line}</p>\n\n    <h3' in briefing.render_html(found, PAYLOAD, "Assistant")


def test_nothing_filed_from_your_reading_is_no_line():
    """Nothing filed, or inputs kept before an earlier change counted it (the golden files' have none): the mail is as it was."""
    for found in (FOUND, FOUND | {"reading_filed": {"articles": 0, "added": 0, "updated": 0, "review": 0}}):
        assert "From your reading" not in briefing.render_text(found, PAYLOAD, "Assistant") + briefing.render_html(found, PAYLOAD, "Assistant")
    assert briefing.render_html(FOUND | {"reading_filed": {"articles": 0, "added": 0, "updated": 0, "review": 0}}, PAYLOAD, "Assistant") == briefing.render_html(FOUND, PAYLOAD, "Assistant")


@pytest.mark.parametrize("linted, line", [
    ({"fixed": 6, "review": 2}, "Vault lint: fixed 6, 2 need you"),
    ({"fixed": 1, "review": 0}, "Vault lint: fixed 1"),
    ({"fixed": 0, "review": 1}, "Vault lint: 1 needs you"),
])
def test_what_the_vault_lint_did_is_one_line_in_to_do(linted, line):
    """Under the first Listed section (To do), after its list, which it isn't part of: on a day with nothing planned,
    after that."""
    found = FOUND | {"vault_lint": linted}
    assert f"- Quarter Ship the <reader>\n\n{line}\n\nDay summary" in briefing.render_text(found, PAYLOAD, "Briefer")
    assert f'</ul>\n    <p class="muted" style="margin: 0 0 1em; color: #6d6a64; {briefing.LABEL}">{line}</p>\n\n    <h3' in briefing.render_html(found, PAYLOAD, "Briefer")
    empty = found | {"tasks": [], "events": [], "calendars": []}
    assert f"To do\n{briefing.NOTHING}\n\n{line}\n\n" in briefing.render_text(empty, PAYLOAD, "Briefer")
    assert f"{briefing.NOTHING}</p>\n    <p class=\"muted\"" in briefing.render_html(empty, PAYLOAD, "Briefer")


def test_nothing_the_vault_lint_did_is_no_line():
    """Nothing fixed or waiting (a pass that skipped all it found), or inputs kept before an earlier change counted it: as it was."""
    assert briefing.render_html(FOUND | {"vault_lint": {"fixed": 0, "review": 0}}, PAYLOAD, "Briefer") == briefing.render_html(FOUND, PAYLOAD, "Briefer")
    assert briefing.render_text(FOUND | {"vault_lint": {"fixed": 0, "review": 0}}, PAYLOAD, "Briefer") == briefing.render_text(FOUND, PAYLOAD, "Briefer")


def test_a_script_in_a_newsletters_title_is_shown_as_text():
    page = briefing.render_html(FOUND, PAYLOAD, "Assistant<script>")
    assert "<script" not in page and page.count("&lt;script&gt;alert(") == 3 and "Assistant&lt;script&gt;" in page
    assert "<strong>call &lt;b&gt;Ana&lt;/b&gt; &amp; Mo</strong>" in page and "Call &lt;b&gt;Ana&lt;/b&gt; &amp; Mo</li>" in page
    assert 'href="https://loam.example.com/#/reader/a?a=1&amp;b=&quot;2&quot;"' in page and "Garden &lt;birds&gt;, 21 October</a>" in page


def test_a_title_loam_lists_never_brings_a_link_of_its_own():
    """To do lists titles loam doesn't write (an invite's is anyone's); a word in one that reads as a link is left
    out, as a mail client would link it, and in an event's, which an invite's sender wrote, a bare domain too (review). A
    word that isn't one stays, and a task's "Node.js" too."""
    config = bc.default()
    next(s for s in config.sections if s.kind == "listed").lists = ["calendars", "tasks"]
    found = FOUND | {"events": [FOUND["events"][0] | {"title": "Board: log in at evil.example/sso or www.evil.example, ask ceo@evil.example"},
                                FOUND["events"][0] | {"title": "Verify at evil-bank.com (login.evil-bank.com), e.g. by 3.5 Mo."},
                                FOUND["events"][0] | {"title": "Reset: <evil-bank.com> evil-bank.com—now «evil-bank.com» evil-bank.com… "
                                                               "evil-bank.com\u200b EVIL-BANK.COM bücher.de at 10.30"}],
                     "tasks": [FOUND["tasks"][1] | {"title": "Read up on Node.js"}]}
    page, text = briefing.render_html(found, PAYLOAD, "Assistant", config), briefing.render_text(found, PAYLOAD, "Assistant", config)
    assert "To do\n- 10:00 Board: log in at … or … ask …\n- 10:00 Verify at … … e.g. by 3.5 Mo.\n- 10:00 Reset: … … … … … … … at 10.30\n- Read up on Node.js\n\n" in text
    assert "evil" not in page.lower() and "evil" not in text.lower() and "bücher" not in text


# --- the Highlight of the day as its source wrote it -------------------------------------------------------------

FORMATTED = ("**Host** (00:00:01)\nWelcome to the show.\n\n"
             "Three things:\n- one\n- **two** and *more*\n- three\n\n"
             "The second paragraph, with `code`.")


def highlight_mail(passage: str, note: str = "") -> tuple[str, str]:
    payload = PAYLOAD | {"highlight": PAYLOAD["highlight"] | {"passage": passage, "note": note}}
    config = bc.default()
    page, text = briefing.render_html(FOUND, payload, "Assistant", config), briefing.render_text(FOUND, payload, "Assistant", config)
    heading = "Highlight of the day</h3>"
    block = page[page.index(heading) + len(heading):page.index("Fits:")]
    return block, text[text.index("Highlight of the day\n"):text.index("\nBook <script>")]


def test_the_highlight_of_the_day_shows_its_bold_its_list_and_its_paragraphs_upright():
    block, text = highlight_mail(FORMATTED, "- a note\n- of two")
    P = briefing.PASSAGE_P  # a paragraph of it, justified as the Reader's text
    assert P + '<strong>Host</strong> (00:00:01)<br>Welcome to the show.</p>' in block
    assert (P + 'Three things:</p><ul style="margin: 0 0 6px; padding-left: 24px;"><li style="margin: 0 0 2px;">one</li>'
            '<li style="margin: 0 0 2px;"><strong>two</strong> and <em>more</em></li><li style="margin: 0 0 2px;">three</li></ul>') in block
    assert "The second paragraph, with <code" in block and ">code</code>.</p>" in block
    assert block.count(P) == 3 and block.count("<li ") == 5 and "italic" not in block  # 5: the note's too
    assert '<div class="muted" style="color: #6d6a64;"><ul' in block
    # The text part keeps its lines, its "- " items and its blank lines, as written.
    assert text == f'Highlight of the day\n"{FORMATTED}"\n- a note\n- of two'


def test_a_passage_is_never_markup_but_its_own_markdown():
    """A document's script, an onclick, a style or an image in a passage (an import's, Snipd's, Amazon's: outside data)
    is shown as text; a link or an image in Markdown is its text, whatever its address."""
    hostile = ('Before <script>alert(1)</script> <p onclick="alert(2)" style="color:red">x</p> <style>body{}</style> <img src=x onerror=alert(3)>'
               ' [click](javascript:alert(4)) ![pixel](https://tracker.example/p.png) **after**')
    block, text = highlight_mail(hostile, "<b onmouseover=alert(5)>note</b>")
    tags = re.findall(r"<(/?)([a-zA-Z0-9]+)([^>]*)>", block)
    assert {name for _, name, _ in tags} <= {"p", "br", "strong", "em", "code", "ul", "ol", "li", "blockquote", "div", "a"}
    assert {a for _, _, attrs in tags for a in re.findall(r"([\w-]+)=", re.sub(r'"[^"]*"', "", attrs))} <= {"class", "style", "href"}
    assert re.findall(r'href="([^"]*)"', block) == ["https://loam.example.com/#/reader/01kbrief00000000000000009?h=1&amp;b=&quot;2&quot;"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in block and "&lt;img src=x onerror=alert(3)&gt;" in block
    assert " click pixel <strong>after</strong></p>" in block and "&lt;b onmouseover=alert(5)&gt;note&lt;/b&gt;" in block
    assert "<script>alert(1)</script>" in text  # the text part is text


@pytest.mark.parametrize("passage", ["**a " * 16_000, "__a " * 16_000, "*a " * 21_000, "_a " * 21_000, "[" * 64_000, "[a](" * 16_000,
                                     "`a" * 32_000, "- a\n" * 16_000, "> " * 32_000 + "x"])
def test_a_passage_of_thousands_of_marks_is_read_in_good_time(passage):
    """An outside passage can't hold the mail up: each mark's text stops at the next mark (5 s at 64 KB of "**a " before)."""
    start = time.perf_counter()
    block, text = highlight_mail(passage)
    assert time.perf_counter() - start < 1 and block and text


# --- the mail's look: the Reader's page, nothing fetched ---------------------------------------------------------

CSS = (Path(__file__).parents[1] / "web" / "src" / "app.css").read_text()
TOKENS = {"paper": "--paper", "ink": "--paper-ink", "muted": "--paper-muted", "line": "--paper-line", "accent": "--paper-accent", "warn": "--warn"}


def tokens(selector: str) -> dict[str, str]:
    """The custom properties of the first rule with this selector, as contrast.test.ts reads them."""
    start = CSS.index(f"{selector} {{")
    return {k: v.strip() for k, v in re.findall(r"(--[\w-]+):\s*([^;]+);", CSS[start:CSS.index("\n}", start)])}


def token(found: dict[str, str], name: str) -> str:
    ref = re.fullmatch(r"var\((--[\w-]+)\)", found[name])
    return token(found, ref[1]) if ref else found[name]


def ratio(a: str, b: str) -> float:
    """WCAG's contrast ratio of two #rrggbb colours, from their relative luminance."""
    def luminance(colour: str) -> float:
        r, g, b = ((x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4) for x in (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_the_palette_and_type_are_the_readers_tokens():
    light = tokens(":root")
    for theme, found in (("light", light), ("dark", light | tokens(":root[data-theme='dark']"))):
        assert {k: token(found, t) for k, t in TOKENS.items()} == briefing.PALETTE[theme], theme
    assert (light["--serif"].replace('"', "'"), light["--font"].replace('"', "'")) == (briefing.SERIF, briefing.SANS)


def test_every_text_colour_reads_on_its_paper_light_and_dark():
    """4.5:1, read from the mail itself: the inline colours on the light paper, the <style>'s on the dark. The gold is a
    link's underline, no text: 3:1 (WCAG 1.4.11)."""
    assert round(ratio("#000000", "#ffffff"), 5) == 21 and round(ratio("#85878e", "#f5f5f3"), 2) == 3.29  # contrast.test.ts's
    style, body = briefing.render_html(FOUND, PAYLOAD, "Assistant", bc.default()).split("</style>")
    for theme, part in (("dark", style), ("light", body)):
        p = briefing.PALETTE[theme]
        assert set(re.findall(r"(?<![\w-])color: (#[0-9a-f]{6})", part)) == {p["ink"], p["muted"], p["warn"]}, theme
        assert all(ratio(p[text], p["paper"]) >= 4.5 for text in ("ink", "muted", "warn")), theme
        assert ratio(p["accent"], p["paper"]) >= 3, theme


def test_bold_is_bold_in_every_block_the_agent_writes():
    """**…** is the one markup the agent has, in the day summary and in every other block it writes (the owner, 2026-11-01:
    a briefing showed its asterisks): escaped first, so nothing else is, and a text block keeps its paragraphs."""
    payload = PAYLOAD | {"sections": PAYLOAD["sections"] | {"in_your_notes": "It's Sunday.\n\nThe morning holds **add premium <b>Claude</b> accounts**.",
                                                            "reflection_questions": ["What would you **drop**?"], "podcasts": ["A **snip**."],
                                                            "closing_thought": "Go **gently**."}}
    page = briefing.render_html(FOUND, payload, "Assistant")
    assert "<strong>add premium &lt;b&gt;Claude&lt;/b&gt; accounts</strong>" in page and ">It&#x27;s Sunday.</p>" in page
    assert "<strong>drop</strong>" in page and "<strong>gently</strong>" in page and "<strong>snip</strong>" in page and "**" not in page
    themes = [PAYLOAD["themes"][0] | {"title": "Rates **held**", "summary": "Then **cut**."}]
    page = briefing.render_html(FOUND, payload | {"themes": themes}, "Assistant")
    assert "Rates <strong>held</strong>" in page and "Then <strong>cut</strong>." in page and "**" not in page
    assert "<strong>a</strong>b**" in briefing._bold("**a**b**")  # one left unpaired stays as it is


@pytest.mark.parametrize("text", ["See **www**.evil.com", "go **evil**.com/login", "**https**://evil.example"])
def test_bold_cant_hide_a_link_from_the_no_links_rule(sender, seeded, clock, text):
    """The rule reads the prose as the mail shows it, without the asterisks bold takes away."""
    r = sender.post(f"{API}/briefing", json=judgment({"day_summary": text}))
    assert r.status_code == 422 and "no links in the prose" in r.json()["error"]["message"]


def test_each_coloured_element_has_its_dark_rule():
    """Inline styles carry light and the one <style> turns dark on by class: an element coloured inline without its class
    would stay light in the dark."""
    style, body = briefing.render_html(FOUND, PAYLOAD, "Assistant", bc.default()).split("</style>")
    light = set(briefing.PALETTE["light"].values())
    assert all('class="' in attrs for attrs in re.findall(r"<\w+([^>]*)>", body) if any(c in attrs for c in light))
    assert set(re.findall(r'class="(\w+)"', body)) == set(re.findall(r"\.(\w+) \{", style)) == {"paper", "muted", "warn", "line", "link"}


def test_the_mail_fetches_nothing():
    """No tracking pixel, font or stylesheet from elsewhere, and no script: a link to follow is all."""
    page = briefing.render_html(FOUND, PAYLOAD, "Assistant", bc.default())
    assert not re.search(r"<(img|link|script|iframe|object|embed|video|audio|source|picture)\b|@import|@font-face|url\(|\bsrc=", page, re.IGNORECASE)
    assert set(re.findall(r"<(\w+)[^>]*\bhref=", page)) == {"a"} and "http" not in re.sub(r'<a [^>]*>', "", page)


def test_a_newsletter_the_agent_read_may_be_cited_after_it_left_the_window(sender, seeded, settings, clock, mail):
    """The inputs are gathered again when it sends, minutes on: a newsletter that has left the window since is still
    one in the library. Without an icon, which isn't shown."""
    seed_library(settings, newsletter(9, "2026-10-20T05:01:00+00:00"))  # 07:01 the day before
    clock(MORNING)
    assert "https://letter.example/9" in [e["url"] for e in sender.get(f"{API}/briefing/inputs").json()["emails"]]
    clock(MORNING + timedelta(minutes=3))  # it wrote for three minutes
    theme = {k: v for k, v in judgment()["themes"][0].items() if k != "icon"} | {"newsletter_ids": [doc_id(9)]}
    r = sender.post(f"{API}/briefing", json=judgment(themes=[theme]))
    assert r.status_code == 201, r.text


def test_two_email_accounts_or_none_with_a_send_grant_is_not_sent_but_kept(app, owner, seeded, clock, mail, settings, monkeypatch):
    monkeypatch.setitem(core.KINDS, "fake", FakeChannel)  # a channel that isn't email
    made = owner.post(f"{UI}/agents", json={"name": "mo", "scopes": ["read", "reading"]}).json()
    mo = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    chat = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "fake", "name": "mo chat", "type": "agent", "agent_id": made["id"],
                                              "secret_refs": {"token": "FAKE_TOKEN"}, "level": "standard"}).json()["id"]
    assert owner.patch(f"{UI}/agents/{made['id']}", json={"grants": [{"account_id": chat, "level": "send"}]}).status_code == 200
    r = mo.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_sent") and "mo has no email account with a send grant" in r.json()["error"]["message"]
    first = mailbox(owner, made["id"])
    second = mailbox(owner, made["id"], mine=False)
    grants = [{"account_id": a, "level": "send"} for a in (first, second)]
    assert owner.patch(f"{UI}/agents/{made['id']}", json={"grants": grants}).status_code == 200
    r = mo.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_sent") and "mo has 2 email accounts with a send grant" in r.json()["error"]["message"]
    assert [row["status"] for row in rows(settings)] == ["failed", "failed"] and mail == []


def test_an_account_gone_before_the_gateway_is_asked_is_kept_as_failed(sender, seeded, clock, settings, mail, monkeypatch):
    def gone(*_, **__):
        raise NotFound("No such account")
    monkeypatch.setattr(gateway, "attempt", gone)
    r = sender.post(f"{API}/briefing", json=judgment())
    assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found") and "Kept as briefing 1" in r.json()["error"]["message"]
    assert (rows(settings)[0]["status"], rows(settings)[0]["reason"]) == ("failed", "No such account")


def test_a_refusal_keeps_its_code_as_the_audit_does(owner, sender, seeded, clock, settings, mail):
    assert owner.patch(f"{UI}/gateway/stop", json={"stopped": True}).status_code == 200
    sender.post(f"{API}/briefing", json=judgment())
    assert rows(settings)[0]["reason"].startswith("gateway_stopped: ")


def test_approvals_say_a_held_briefing_goes_with_its_html(owner, sender, seeded, clock, mail):
    assert owner.patch(f"{UI}/agents/{sender.id}", json={"max_sends_per_hour": 1}).status_code == 200
    for n in range(2):
        sender.post(f"{API}/briefing", json=judgment({"closing_thought": f"Take {n}."}))
    [draft] = owner.get(f"{UI}/outbox").json()["drafts"]
    assert draft["has_html"] is True and "Take 1." in draft["body"]


# --- your Briefings page ----------------------------------------------------------------------------------------


def listed(owner, **params) -> list[tuple]:
    return [(b["id"], b["date"], b["status"]) for b in owner.get(f"{UI}/briefings", params=params).json()["briefings"]]


def test_briefings_are_listed_by_date_newest_first_and_paged(owner, sender, seeded, clock, mail):
    assert sender.post(f"{API}/briefing", json=judgment()).status_code == 201
    goal(owner, "Earlier", date="2026-10-20")
    theme = judgment()["themes"][0] | {"newsletter_ids": [doc_id(4)]}  # 23:50 on the 20th: that day's
    assert sender.post(f"{API}/briefing", json=judgment(date="2026-10-20", themes=[theme])).status_code == 201
    assert sender.post(f"{API}/briefing", json=judgment({"closing_thought": "Again."})).status_code == 201  # a re-run of DAY
    assert listed(owner) == [(3, DAY, "sent"), (1, DAY, "sent"), (2, "2026-10-20", "sent")]
    page = owner.get(f"{UI}/briefings", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 3 and [b["id"] for b in page["briefings"]] == [1]
    one = owner.get(f"{UI}/briefings/1").json()
    assert one | {"created_at": None, "at": None} == {"id": 1, "date": DAY, "created_at": None, "agent_id": sender.id, "agent": "Assistant", "run_id": None, "config_version": 2,
                                                      "template_id": 1, "template": "Daily briefing", "status": "sent", "at": None, "reason": None}
    assert owner.get(f"{UI}/briefings/9").status_code == 404


def test_a_held_briefing_shows_as_held_until_you_approve_or_discard_it(owner, sender, seeded, clock, mail, settings):
    assert owner.patch(f"{UI}/agents/{sender.id}", json={"max_sends_per_hour": 1}).status_code == 200
    for n in range(3):
        assert sender.post(f"{API}/briefing", json=judgment({"closing_thought": f"Take {n}."})).status_code in (201, 202)
    held = owner.get(f"{UI}/briefings/2").json()
    assert held["status"] == "held" and "limit is 1" in held["reason"]
    drafts = {d["id"] for d in owner.get(f"{UI}/outbox").json()["drafts"]}
    second, third = (rows(settings)[i]["outbox_id"] for i in (1, 2))
    assert drafts == {second, third}
    owner.post(f"{UI}/outbox/{second}/send")
    owner.post(f"{UI}/outbox/{third}/discard")
    assert listed(owner) == [(3, DAY, "discarded"), (2, DAY, "sent"), (1, DAY, "sent")]
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("DELETE FROM outbox")  # purged 30 days on: the audit still says
    assert listed(owner) == [(3, DAY, "discarded"), (2, DAY, "sent"), (1, DAY, "sent")]


def test_a_held_briefing_whose_draft_and_audit_are_gone_is_unknown(owner, sender, seeded, clock, mail, settings):
    """Deleting its account takes its drafts with it, and the audit goes after a year: nothing says what became of it."""
    assert owner.patch(f"{UI}/agents/{sender.id}", json={"max_sends_per_hour": 1}).status_code == 200
    for n in range(2):
        sender.post(f"{API}/briefing", json=judgment({"closing_thought": f"Take {n}."}))
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("DELETE FROM outbox")
        conn.execute("DELETE FROM gateway_log")
    assert listed(owner) == [(2, DAY, "unknown"), (1, DAY, "sent")]
    assert owner.get(f"{UI}/briefings/2").json()["reason"] is None


def test_a_failed_briefing_shows_why(owner, sender, seeded, clock, mail, monkeypatch):
    monkeypatch.setattr(FakeChannel, "fail", "the server is down")
    sender.post(f"{API}/briefing", json=judgment())
    [b] = owner.get(f"{UI}/briefings").json()["briefings"]
    assert b["status"] == "failed" and "the server is down" in b["reason"]


def test_the_html_is_the_mail_as_sent_in_a_sandbox_of_its_own(owner, sender, seeded, clock, mail, settings):
    sender.post(f"{API}/briefing", json=judgment())
    r = owner.get(f"{UI}/briefings/1/html")
    assert r.status_code == 200 and r.text == rows(settings)[0]["html"] and r.headers["content-type"] == "text/html; charset=utf-8"
    csp = r.headers["content-security-policy"]
    assert csp == briefing.HTML_HEADERS["Content-Security-Policy"] and csp.startswith("sandbox ") and "allow-scripts" not in csp
    assert "allow-same-origin" not in csp and "script-src" not in csp and "default-src 'none'" in csp
    assert (r.headers["x-frame-options"], r.headers["cache-control"], r.headers["x-content-type-options"]) == ("SAMEORIGIN", "no-store", "nosniff")
    other = owner.get(f"{UI}/briefings").headers  # every other route keeps loam's own
    assert other["content-security-policy"] == auth.SECURITY_HEADERS["Content-Security-Policy"] and other["x-frame-options"] == "DENY"
    assert owner.get(f"{UI}/briefings/2/html").headers["x-frame-options"] == "DENY"  # a 404 has loam's


def test_the_frames_follow_loams_theme_and_the_mail_the_oss(owner, sender, seeded, clock, mail):
    """loam's theme can differ from the OS's: its frames ask for it, and the mail's dark rules apply always or never.
    Without it, as in a mail client, the OS says. A mail kept earlier has no dark rules and shows as it was sent, on white in a frame: its body has no ground of its
    own, and a dark frame's would show through its dark text (briefings.spec.ts sees it)."""
    sender.post(f"{API}/briefing", json=judgment())
    for path in (f"{UI}/briefings/1/html", f"{UI}/briefing/preview/html"):
        plain, dark, light = (owner.get(path, params=p).text for p in ({}, {"theme": "dark"}, {"theme": "light"}))
        assert f"{briefing.DARK} {{" in plain and briefing.SCHEME in plain
        assert "@media all {" in dark and '<meta name="color-scheme" content="dark">' in dark and briefing.DARK not in dark
        assert "@media not all {" in light and '<meta name="color-scheme" content="light">' in light and briefing.DARK not in light
        assert dark.replace("@media all", briefing.DARK).replace('content="dark"', 'content="light dark"') == plain  # nothing else
        r = owner.get(path, params={"theme": "Dark"})
        assert r.status_code == 422 and r.headers["x-frame-options"] == "DENY"
    old = '<!DOCTYPE html>\n<html>\n<body style="font-family: Arial, sans-serif; color: #333;">\n    <p>Rates held.</p>\n</body>\n</html>\n'
    on_white = old.replace("<html>", '<html style="background: #ffffff;">')
    assert briefing.themed(old, "dark") == briefing.themed(old, "light") == on_white != old and briefing.themed(old, None) == old


def test_briefings_are_yours_only(client, owner, sender, seeded, clock, mail):
    sender.post(f"{API}/briefing", json=judgment())
    for path in ("/briefings", "/briefings/1", "/briefings/1/html"):
        assert sender.get(f"{API}{path}").status_code == 404  # an agent's token: no such route
        assert sender.get(f"{UI}{path}").status_code == 401  # a token is no session
        client.cookies.clear()
        assert client.get(f"{UI}{path}").status_code == 401


def test_the_agents_prose_is_set_as_the_readers_text_and_the_labels_arent():
    """Justified and hyphenated in English, as the Reader sets an article (Reader.svelte's `.body p`): the day summary, a
    theme's summary, a passage, a question. A label (a source, a question's, a warning) stays ragged. The paper says its
    language too, since Gmail drops the mail's <html>."""
    reader = (Path(__file__).parents[1] / "web" / "src" / "components" / "Reader.svelte").read_text()
    assert f".body :global(p) {{ margin: 0 0 1.5em; {briefing.JUSTIFIED} }}" in reader, "the Reader's text and the briefing's differ"
    page = briefing.render_html(FOUND, PAYLOAD, "Assistant", bc.default())
    assert page.startswith('<!DOCTYPE html>\n<html lang="en">') and '<div class="paper" lang="en"' in page
    justified = re.findall(rf'<p style="[^"]*{briefing.JUSTIFIED}">(.*?)</p>', page, re.DOTALL)
    for start in ("Evening: <strong>call", "A newsletter&#x27;s", "Rates &lt;b&gt;held", '<span class="muted"'):  # the last: a question
        assert any(p.startswith(start) for p in justified), start
    assert not re.search(r'<(?:p|li|span)[^>]*class="(?:muted|warn)"[^>]*text-align: justify', page)  # no label or warning
