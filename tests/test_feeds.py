"""Shared calendars: goals published as read-only ICS feeds behind a token in the URL."""

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import icalendar
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import pyotp
from conftest import BASE, PASSWORD, setup_token
from loam import db, feeds, goals, instance, tags
from loam.app import create_app
from loam.http import get_today
from loam.integrations import ics
from loam.integrations.core import Window
from loam.agents import OWNER_ID as ME

TZ = "Europe/Berlin"
SAT, MON = date(2026, 10, 24), date(2026, 10, 26)  # either side of the 25 Oct 2026 DST change
FEEDS = "/ui/api/feeds"


# --- the file: selection and mapping (service level) --------------------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        instance.settle(c, "https://loam.example.com")
        yield c


@pytest.fixture
def fernet():
    return Fernet(Fernet.generate_key())


def add(conn, title, horizon="day", d=SAT, **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d, **extra}, ME, SAT)[0]


def feed(conn, fernet, **fields):
    return feeds.create(conn, fernet, {"name": "Work", "tags": ["work"], **fields})


def events(conn, row, today=SAT) -> dict[str, icalendar.Event]:
    cal = icalendar.Calendar.from_ical(feeds.build(conn, row, today, TZ))
    return {str(e["SUMMARY"]): e for e in cal.walk("VEVENT")}


def test_a_timed_day_goal_is_in_utc_on_both_sides_of_the_dst_change(conn, fernet):
    add(conn, "Standup #work", start_time="09:00", end_time="09:15")
    add(conn, "Review #work", d=MON, start_time="09:00")  # no end: 30 minutes, as Day focus
    got = events(conn, feed(conn, fernet))
    assert got["Standup"]["DTSTART"].dt == datetime(2026, 10, 24, 7, 0, tzinfo=UTC)  # CEST, UTC+2
    assert got["Standup"]["DTEND"].dt == datetime(2026, 10, 24, 7, 15, tzinfo=UTC)
    assert got["Review"]["DTSTART"].dt == datetime(2026, 10, 26, 8, 0, tzinfo=UTC)  # CET, UTC+1
    assert got["Review"]["DTEND"].dt == datetime(2026, 10, 26, 8, 30, tzinfo=UTC)
    assert "TRANSP" not in got["Standup"]  # timed goals block time


def test_lengths_are_real_minutes_across_both_dst_changes(conn, fernet):
    add(conn, "Night shift #work", d=date(2026, 10, 25), start_time="02:30")  # no end, in the hour that repeats
    add(conn, "Gap #work", d=date(2027, 3, 28), start_time="02:30", end_time="03:00")  # a wall time that doesn't exist
    got = events(conn, feed(conn, fernet, horizons=["day"]), today=date(2026, 12, 1))
    night, gap = got["Night shift"], got["Gap"]
    assert night["DTEND"].dt - night["DTSTART"].dt == timedelta(minutes=30)
    assert gap["DTEND"].dt > gap["DTSTART"].dt


def test_untimed_and_period_goals_are_all_day_and_free(conn, fernet):
    add(conn, "Pay rent #work")
    add(conn, "Ship the release #work", horizon="week")
    add(conn, "Plan Q1 #work", horizon="month")
    got = events(conn, feed(conn, fernet, horizons=["day", "week"]))
    assert set(got) == {"Pay rent", "Ship the release"}  # month wasn't chosen
    rent, ship = got["Pay rent"], got["Ship the release"]
    assert (rent["DTSTART"].dt, rent["DTEND"].dt, str(rent["TRANSP"])) == (SAT, SAT + timedelta(days=1), "TRANSPARENT")
    assert (ship["DTSTART"].dt, ship["DTEND"].dt) == (date(2026, 10, 19), date(2026, 10, 26))  # Mon–Sun, DTEND exclusive


def test_only_the_chosen_tags_are_shared_unless_all_goals_is_on(conn, fernet):
    add(conn, "Call the client #work")
    add(conn, "Dentist #personal")
    add(conn, "Untagged thing")
    assert set(events(conn, feed(conn, fernet))) == {"Call the client"}
    assert set(events(conn, feed(conn, fernet, tags=[], all_goals=True))) == {"Call the client", "Dentist", "Untagged thing"}
    with pytest.raises(Exception, match="at least one tag"):
        feeds.create(conn, fernet, {"name": "Oops", "tags": []})


def test_done_goals_are_ticked_or_left_out(conn, fernet):
    g = add(conn, "Send the invoice #work")
    goals.update(conn, g["id"], {"done_date": SAT}, ME, today=SAT)
    assert set(events(conn, feed(conn, fernet))) == {"✓ Send the invoice"}
    assert events(conn, feed(conn, fernet, include_done=False)) == {}


def test_titles_lose_their_tag_tokens_and_full_detail_adds_tags_and_notes(conn, fernet):
    add(conn, "Prepare #work slides", notes_md="Use the Q3 numbers")
    titles = events(conn, feed(conn, fernet))["Prepare slides"]
    assert "DESCRIPTION" not in titles and "CATEGORIES" not in titles
    full = events(conn, feed(conn, fernet, detail="full"))["Prepare slides"]
    assert str(full["DESCRIPTION"]) == "Use the Q3 numbers"
    assert [str(c) for c in full["CATEGORIES"].cats] == ["work"]


def test_busy_detail_leaks_nothing_and_leaves_out_untimed_goals(conn, fernet):
    add(conn, "Secret merger call #work", start_time="14:00", end_time="15:00", notes_md="Acme is buying Initech")
    add(conn, "Read the board pack #work")  # untimed: an all-day "Busy" says nothing
    row = feed(conn, fernet, detail="busy")
    body = feeds.build(conn, row, SAT, TZ).decode()
    assert list(events(conn, row)) == ["Busy"]
    for leak in ("Secret", "merger", "Acme", "work", "board"):
        assert leak not in body.replace("X-WR-CALNAME:Work", "")  # the feed's own name is the one thing shown


def test_busy_detail_has_one_stamp_and_no_edit_times(conn, fernet):
    series = add(conn, "Gym #work", start_time="18:00", recur={"freq": "daily"})
    add(conn, "Call #work", start_time="10:00")
    goals.update(conn, f"recurrence:{series['_series']}:2026-10-26", {"title": "Gym, legs #work"}, ME, today=SAT)
    body = feeds.build(conn, feed(conn, fernet, detail="busy"), SAT, TZ).decode()
    assert "LAST-MODIFIED" not in body
    assert len({line for line in body.split("\r\n") if line.startswith("DTSTAMP")}) == 1


def test_a_recurring_goal_is_expanded_without_skipped_occurrences(conn, fernet):
    series = add(conn, "Walk #work", start_time="07:30", recur={"freq": "daily"})
    goals.delete(conn, f"recurrence:{series['_series']}:2026-10-25", ME, today=SAT)  # skip Sunday
    cal = icalendar.Calendar.from_ical(feeds.build(conn, feed(conn, fernet), SAT, TZ))
    days = {e["DTSTART"].dt.date() for e in cal.walk("VEVENT")}
    assert date(2026, 10, 24) in days and date(2026, 10, 26) in days and date(2026, 10, 25) not in days
    assert "RRULE" not in cal.to_ical().decode()
    assert len(days) == len(cal.walk("VEVENT")) <= 181  # the feed's own window: today .. +180 d


def test_uids_are_stable_across_edits_and_rotation_and_differ_per_feed(conn, fernet):
    g = add(conn, "Standup #work", start_time="09:00")
    row = feed(conn, fernet)
    before = str(events(conn, row)["Standup"]["UID"])
    goals.update(conn, g["id"], {"title": "Daily standup #work"}, ME, today=SAT)
    row = feeds.rotate(conn, fernet, row["id"])
    assert str(events(conn, row)["Daily standup"]["UID"]) == before
    assert str(events(conn, feed(conn, fernet))["Daily standup"]["UID"]) != before
    assert g["id"] not in before and before.endswith("@loam.example.com")  # opaque: no ULID, no series; the instance's domain


def test_occurrence_uids_survive_an_edit_and_a_split_and_feeds_never_reuse_them(conn, fernet):
    series = add(conn, "Review #work", horizon="week", d=date(2026, 10, 19), recur={"freq": "weekly"})
    row = feed(conn, fernet, horizons=["week"])
    uids = lambda: {e["DTSTART"].dt: str(e["UID"]) for e in icalendar.Calendar.from_ical(feeds.build(conn, row, SAT, TZ)).walk("VEVENT")}
    before = uids()
    root = series["_series"]
    goals.update(conn, f"recurrence:{root}:2026-11-02", {"title": "Review, with numbers #work"}, ME, today=SAT)
    goals.update(conn, f"recurrence:{root}:2026-11-16", {"title": "Review v2 #work"}, ME, apply="following", today=SAT)
    assert uids() == before and len(before) > 10
    feeds.delete(conn, row["id"])
    again = feed(conn, fernet, horizons=["week"])
    assert again["id"] != row["id"]  # AUTOINCREMENT: a new feed never takes a deleted one's UIDs


def test_planned_again_checklist_and_linked_goals(conn, fernet):
    old = add(conn, "Write the report #work")
    goals.plan_again(conn, old["id"], "day", MON, ME, today=SAT)
    parent = add(conn, "Trip #work")
    goals.create(conn, {"title": "Pack #work", "horizon": None, "parent_id": parent["id"]}, ME, SAT)
    linked = add(conn, "Blocked time #work", start_time="10:00")
    conn.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (1, 'ics', 'x', 'read', '2026-10-24', '2026-10-24')")
    conn.execute("INSERT INTO integration_source (id, integration_id, remote_id, name, visible) VALUES (1, 1, 'r', 'cal', 1)")
    conn.execute("INSERT INTO item_goal_link VALUES (1, 'uid-1', ?, '2026-10-24', 'me')", (linked["id"],))
    conn.commit()
    got = events(conn, feed(conn, fernet))
    assert sorted(got) == ["Blocked time", "Trip", "Write the report"]  # the copy only, no checklist step
    assert got["Write the report"]["DTSTART"].dt == MON
    assert "Blocked time" not in events(conn, feed(conn, fernet, include_linked=False))


def test_the_file_reads_back_through_loams_own_ics_adapter(conn, fernet):
    add(conn, 'Say "hi"; then, leave #work', start_time="09:00", notes_md="line one\nline two, with a comma")
    add(conn, "A very long title " * 8 + "#work")
    body = feeds.build(conn, feed(conn, fernet, detail="full"), SAT, TZ).decode()
    assert "\r\n" in body and all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    window = Window(datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC))
    items = ics.expand(ics.parse(body, TZ), window, TZ)
    assert sorted(i.title for i in items) == ['A very long title ' * 7 + 'A very long title', 'Say "hi"; then, leave']


def test_pull_matches_the_spa_twin():
    assert tags.pull("Buy stamps #errands") == ("Buy stamps", ["errands"])
    assert tags.pull("#a#a x") == ("x", ["a"])
    assert tags.pull("Fix C# build, step #3") == ("Fix C# build, step #3", [])
    assert tags.pull(" #errands ") == (" #errands ", [])


# --- HTTP: the public URL and the owner routes ----------------------------------------------------------------------


@pytest.fixture
def spa(tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>loam</title>")
    return static


@pytest.fixture
def web(settings, spa):
    """The app with the SPA mounted (its catch-all is what the feed routes must win against) and a fixed today."""
    app = create_app(settings.__class__(**{**settings.__dict__, "static_dir": spa}))
    app.dependency_overrides[get_today] = lambda: SAT
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as c:
        yield c


@pytest.fixture
def owned(web):
    token = setup_token(web.app)
    start = web.post("/ui/api/auth/setup/start", json={"token": token, "username": "owner", "password": PASSWORD})
    secret = pyotp.parse_uri(start.json()["totp_uri"]).secret
    finish = web.post("/ui/api/auth/setup/finish", json={"token": token, "code": pyotp.TOTP(secret).now()})
    web.headers["X-CSRF-Token"] = finish.json()["csrf_token"]
    web.post("/ui/api/goals", json={"title": "Standup #work", "horizon": "day", "date": str(SAT), "start_time": "09:00"})
    return web


def anonymous(web) -> TestClient:
    return TestClient(web.app, base_url=BASE)


def test_a_feed_serves_a_calendar_to_get_and_head(owned):
    made = owned.post(FEEDS, json={"name": "Work", "tags": ["#work"]})
    assert made.status_code == 201, made.text
    path = made.json()["path"]
    r = anonymous(owned).get(path, headers={"User-Agent": "Google-Calendar-Importer " + "x" * 400})
    assert r.status_code == 200 and r.headers["content-type"] == "text/calendar; charset=utf-8"
    assert r.headers["cache-control"] == "private, max-age=300" and r.headers["x-robots-tag"] == "noindex, nofollow"
    assert b"SUMMARY:Standup" in r.content and b"X-WR-CALNAME:Work" in r.content
    listed = owned.get(FEEDS).json()["feeds"][0]
    assert listed["last_fetched_at"] and len(listed["last_fetched_ua"]) == feeds.UA_MAX
    assert listed["path"] == path  # the link can be copied again
    head = anonymous(owned).head(path)
    assert head.status_code == 200 and head.headers["content-type"].startswith("text/calendar") and head.content == b""


def test_anything_else_under_feeds_is_a_bare_404_never_the_spa(owned):
    path = owned.post(FEEDS, json={"name": "Work", "tags": ["work"]}).json()["path"]
    c = anonymous(owned)
    for probe in ("/feeds/x", "/feeds/", f"/feeds/tcal_{'A' * 32}.ics", path.removesuffix(".ics"), path + "/x"):
        for method in ("GET", "HEAD"):
            r = c.request(method, probe)
            assert (r.status_code, r.content) == (404, b""), (method, probe)
    assert c.post(path).status_code == 404
    for method, probe in (("GET", "/feeds"), ("PROPFIND", path), ("REPORT", "/feeds/x")):
        assert (c.request(method, probe).status_code, c.request(method, probe).content) == (404, b""), (method, probe)
    assert c.get("/somewhere").status_code == 200  # the SPA still has every other path


def test_rotate_and_delete_stop_the_old_url(owned):
    made = owned.post(FEEDS, json={"name": "Work", "tags": ["work"]}).json()
    c = anonymous(owned)
    rotated = owned.post(f"{FEEDS}/{made['id']}/rotate").json()
    assert c.get(made["path"]).status_code == 404 and c.get(rotated["path"]).status_code == 200
    assert owned.delete(f"{FEEDS}/{made['id']}").status_code == 204
    assert c.get(rotated["path"]).status_code == 404


def test_an_unchanged_feed_answers_304_to_strong_and_weak_etags(owned):
    path = owned.post(FEEDS, json={"name": "Work", "tags": ["work"]}).json()["path"]
    c = anonymous(owned)
    etag = c.get(path).headers["etag"]
    assert c.get(path, headers={"If-None-Match": etag}).status_code == 304
    assert c.get(path, headers={"If-None-Match": f'"other", W/{etag}'}).status_code == 304  # as Cloudflare sends it
    owned.post("/ui/api/goals", json={"title": "New #work", "horizon": "day", "date": str(SAT)})
    assert c.get(path, headers={"If-None-Match": etag}).status_code == 200


def test_feed_management_is_owner_only_and_the_token_is_never_stored_in_clear(owned, settings):
    made = owned.post(FEEDS, json={"name": "Work", "tags": ["work"]}).json()
    token = made["path"].removeprefix("/feeds/").removesuffix(".ics")
    assert anonymous(owned).get(FEEDS).status_code == 401
    assert anonymous(owned).get(f"{FEEDS}/{made['id']}/download").status_code == 401
    raw = b"".join(p.read_bytes() for p in Path(settings.db_path).parent.glob("loam.db*"))
    assert token.encode() not in raw
    with closing(sqlite3.connect(settings.db_path)) as c:
        assert token not in str(c.execute("SELECT * FROM feed").fetchall())


def test_a_changed_server_key_hides_the_link_but_keeps_the_list(owned):
    owned.post(FEEDS, json={"name": "Work", "tags": ["work"]})
    owned.app.state.fernet = Fernet(Fernet.generate_key())
    listed = owned.get(FEEDS)
    assert listed.status_code == 200 and listed.json()["feeds"][0]["path"] is None


def test_the_selection_is_validated(owned):
    refused = owned.post(FEEDS, json={"name": "Everything"})
    assert refused.status_code == 422 and "at least one tag" in refused.json()["error"]["message"]
    assert owned.post(FEEDS, json={"name": "Everything", "all_goals": True}).status_code == 201
    assert owned.post(FEEDS, json={"name": "Life", "tags": ["work"], "horizons": ["life"]}).status_code == 422
    assert owned.post(FEEDS, json={"name": "Bad", "tags": ["#15"]}).status_code == 422
    made = owned.post(FEEDS, json={"name": "Work", "tags": ["work"]}).json()
    assert owned.patch(f"{FEEDS}/{made['id']}", json={"tags": []}).status_code == 422
    changed = owned.patch(f"{FEEDS}/{made['id']}", json={"detail": "busy", "horizons": ["week", "day"]}).json()
    assert (changed["detail"], changed["horizons"], changed["tags"]) == ("busy", ["day", "week"], ["work"])


def test_download_is_an_attachment_with_a_safe_filename(owned):
    made = owned.post(FEEDS, json={"name": 'München "team"\r\nX-Evil: 1', "tags": ["work"]})
    assert made.status_code == 422  # control characters refused in the name
    made = owned.post(FEEDS, json={"name": 'München "team" / Q4', "tags": ["work"]}).json()
    r = owned.get(f"{FEEDS}/{made['id']}/download")
    assert r.status_code == 200 and b"SUMMARY:Standup" in r.content
    assert r.headers["content-disposition"] == "attachment; filename=\"loam-munchen-team-q4.ics\"; filename*=UTF-8''loam-munchen-team-q4.ics"
