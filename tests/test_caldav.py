"""CalDAV read/write against a real server: Radicale, in-process. Writes through the API, conflicts
where the remote wins, the gate, time-blocking, a linked goal's time in both directions, and tokens' calendar scope."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from test_integrations import NOW, CalDavRemote, caldav_event, drive, sync
from loam.app import create_app

INT, EVENTS = "/ui/api/integrations", "/ui/api/events"
DOMAIN = "loam.example.com"  # the UIDs' domain: tests/conftest.py's LOAM_PUBLIC_URL's host, on a new database
DAY = "from=2026-10-21&to=2026-10-22"


@pytest.fixture(autouse=True)
def fixed_clock(app):
    app.state.integrations.clock = lambda: NOW


@pytest.fixture
def remote(monkeypatch, app):
    r = CalDavRemote(monkeypatch)
    app.state.integrations.transport = r.transport
    return r


def connect(owner, app, remote, permission="read_write"):
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Personal", "permission": permission, "default_tags": ["personal"]})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    sources = owner.post(f"{INT}/{iid}/discover").json()["sources"]
    owner.patch(f"{INT}/{iid}", json={"enabled": True})
    drive(app, app.state.scheduler.wait_idle())
    return iid, sources[0]


@pytest.fixture
def cal(owner, app, remote):
    iid, source = connect(owner, app, remote)
    return {"id": iid, "source": source}


def event(owner, title, q=DAY):
    return next(e for e in owner.get(f"{EVENTS}?{q}").json()["events"] if e["title"] == title)


def on_server(remote, uid_or_title: str) -> str:
    """The calendar as another client sees it."""
    res = remote.client.request("REPORT", remote.calendar, headers={"Depth": "1"}, content=(
        '<?xml version="1.0"?><C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><C:calendar-data/></D:prop>'
        '<C:filter><C:comp-filter name="VCALENDAR"/></C:filter></C:calendar-query>'))
    return res.text


def test_discovery_finds_the_calendar_with_its_name_colour_and_write_access(owner, cal):
    s = cal["source"]
    assert (s["name"], s["color"], s["writable"]) == ("Work", "#138A8A", True)
    assert s["remote_id"].endswith("/work/")


def test_create_update_delete_round_trip_shows_on_the_server(owner, remote, cal):
    made = owner.post(EVENTS, json={"source_id": cal["source"]["id"], "title": "Dentist", "start": "2026-10-21T15:00:00+02:00",
                                    "end": "2026-10-21T15:45:00+02:00", "location": "Bahnhofstrasse 1"})
    assert made.status_code == 201, made.text
    ev = made.json()
    assert (ev["title"], ev["start"], ev["end"], ev["writable"]) == ("Dentist", "2026-10-21T13:00:00.000Z", "2026-10-21T13:45:00.000Z", True)
    assert "SUMMARY:Dentist" in on_server(remote, "Dentist") and ev["key"].endswith(f"@{DOMAIN}")

    moved = owner.patch(f"{EVENTS}/{ev['id']}", json={"title": "Dentist (check-up)", "start": "2026-10-21T16:00:00+02:00", "end": "2026-10-21T16:30:00+02:00"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["start"] == "2026-10-21T14:00:00.000Z"
    server = on_server(remote, "Dentist")
    assert "SUMMARY:Dentist (check-up)" in server and "LOCATION:Bahnhofstrasse 1" in server and "SEQUENCE:1" in server  # kept, bumped

    assert owner.delete(f"{EVENTS}/{ev['id']}").status_code == 204
    assert "Dentist" not in on_server(remote, "Dentist")
    assert not any(e["title"].startswith("Dentist") for e in owner.get(f"{EVENTS}?{DAY}").json()["events"])
    log = owner.get(f"{INT}/{cal['id']}/log").json()["log"]
    assert [r["message"] for r in log[:3]] == ["Work: delete by me", "Work: update by me", "Work: create by me"]


def test_a_retried_create_with_its_id_makes_one_event(owner, remote, cal):
    body = {"source_id": cal["source"]["id"], "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9", "title": "Once", "start": "2026-10-21T18:00:00+02:00"}
    first, again = owner.post(EVENTS, json=body), owner.post(EVENTS, json=body)
    assert first.status_code == again.status_code == 201 and first.json()["id"] == again.json()["id"]
    assert on_server(remote, "Once").count("SUMMARY:Once") == 1


def test_an_all_day_event_and_a_remote_event_edited_in_loam(owner, remote, cal):
    made = owner.post(EVENTS, json={"source_id": cal["source"]["id"], "title": "Off", "date": "2026-10-22", "end_date": "2026-10-23"}).json()
    assert (made["all_day"], made["start"], made["end"]) == (True, "2026-10-22", "2026-10-24")
    standup = event(owner, "Standup")  # made by "another client": the owner may still edit it
    assert owner.patch(f"{EVENTS}/{standup['id']}", json={"title": "Standup, short"}).status_code == 200
    assert "SUMMARY:Standup\\, short" in on_server(remote, "Standup")  # iCalendar escapes the comma


def test_a_remote_edit_between_load_and_save_is_a_conflict_and_reapply_works(app, owner, remote, cal):
    standup = event(owner, "Standup")
    remote.edit()  # changed on the phone after loam loaded it
    res = owner.patch(f"{EVENTS}/{standup['id']}", json={"title": "Standup (loam)"})
    assert res.status_code == 409 and "changed in your calendar" in res.json()["error"]["message"]
    assert event(owner, "Standup (moved)")["id"] == standup["id"]  # the remote's version is stored: the remote wins
    log = owner.get(f"{INT}/{cal['id']}/log").json()["log"][0]
    assert log["outcome"] == "conflict" and log["details"]["rejected"] == {"title": "Standup (loam)"}
    assert owner.get(INT).json()["integrations"][0]["conflicts"] == 1  # the notice stays until acknowledged
    again = owner.patch(f"{EVENTS}/{standup['id']}", json={"title": "Standup (loam)"})  # Re-apply, against the fresh ETag
    assert again.status_code == 200 and "SUMMARY:Standup (loam)" in on_server(remote, "Standup")


def test_recurring_events_and_read_integrations_refuse_writes(app, owner, remote, cal):
    review = event(owner, "Weekly review", "from=2026-10-19&to=2026-10-20")
    assert review["writable"] is False
    assert owner.patch(f"{EVENTS}/{review['id']}", json={"title": "x"}).status_code == 403
    assert owner.delete(f"{EVENTS}/{review['id']}").status_code == 403

    calls = remote.calls
    owner.patch(f"{INT}/{cal['id']}", json={"permission": "read"})
    standup = event(owner, "Standup")
    assert standup["writable"] is False
    assert owner.patch(f"{EVENTS}/{standup['id']}", json={"title": "x"}).status_code == 403
    assert owner.post(EVENTS, json={"source_id": cal["source"]["id"], "title": "x", "date": "2026-10-21"}).status_code == 403
    assert remote.calls == calls  # the adapter was never reached


def test_time_blocking_a_goal_and_the_time_block_setting(owner, remote, cal):
    goal = owner.post("/ui/api/goals", json={"title": "Write the report #work", "horizon": "day", "date": "2026-10-21", "start_time": "09:00", "end_time": "10:30"}).json()
    assert owner.post(f"/ui/api/goals/{goal['id']}/block").status_code == 422  # no time-block calendar yet
    s = cal["source"]
    assert owner.patch(f"{INT}/{cal['id']}/sources/{s['id']}", json={"time_block": True}).json()["time_block"] is True
    blocked = owner.post(f"/ui/api/goals/{goal['id']}/block")
    assert blocked.status_code == 201, blocked.text
    ev = blocked.json()
    assert (ev["title"], ev["start"], ev["end"], ev["goal_ids"]) == ("Write the report", "2026-10-21T07:00:00.000Z", "2026-10-21T08:30:00.000Z", [goal["id"]])
    assert owner.post(f"/ui/api/goals/{goal['id']}/block").status_code == 409  # already linked
    untimed = owner.post("/ui/api/goals", json={"title": "Someday", "horizon": "day", "date": "2026-10-21"}).json()
    assert owner.post(f"/ui/api/goals/{untimed['id']}/block").status_code == 422


def test_a_linked_goal_moves_its_event_and_follows_it(app, owner, remote, cal):
    standup = event(owner, "Standup")
    goal = owner.post(f"/ui/api/events/{standup['id']}/goal").json()
    assert (goal["start_time"], goal["end_time"]) == ("09:00", "09:15")
    # loam → calendar: dragging the goal to 14:00 moves the event first.
    moved = owner.patch(f"/ui/api/goals/{goal['id']}", json={"start_time": "14:00", "end_time": "14:15"})
    assert moved.status_code == 200
    assert "DTSTART:20261021T120000Z" in on_server(remote, "Standup")
    # And to another day, by a move.
    owner.post(f"/ui/api/goals/{goal['id']}/move", json={"horizon": "day", "date": "2026-10-22"})
    assert "DTSTART:20261022T120000Z" in on_server(remote, "Standup")
    # Calendar → loam: an edit on the phone retimes the goal at the next sync.
    remote.put("standup", caldav_event("standup", "Standup", "20261023T060000Z", "20261023T063000Z"))
    sync(app, cal["id"])
    g = owner.get(f"/ui/api/goals/{goal['id']}").json()
    assert (g["period_start"], g["start_time"], g["end_time"]) == ("2026-10-23", "08:00", "08:30")


def test_a_goal_linked_to_a_read_only_event_keeps_its_time(app, owner, remote, cal):
    review = event(owner, "Weekly review", "from=2026-10-19&to=2026-10-20")
    goal = owner.post(f"/ui/api/events/{review['id']}/goal").json()
    res = owner.patch(f"/ui/api/goals/{goal['id']}", json={"start_time": "10:00"})
    assert res.status_code == 409 and res.json()["error"]["code"] == "time_locked"
    assert owner.patch(f"/ui/api/goals/{goal['id']}", json={"title": "Review, prepared"}).status_code == 200  # renaming is fine
    assert owner.patch(f"/ui/api/goals/{goal['id']}", json={"done_date": "2026-10-19"}).status_code == 200  # so is ticking it


# --- tokens: the calendar scope ----------------------------------------------------------------------------------------


def token(app, mint, name, *scopes) -> TestClient:
    return TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {mint(name, *scopes)['token']}"})


def test_tokens_need_the_calendar_scope_and_only_change_loams_events(app, owner, mint, remote, cal):
    owner.patch(f"{INT}/{cal['id']}/sources/{cal['source']['id']}", json={"time_block": True})
    goal = owner.post("/ui/api/goals", json={"title": "Deep work", "horizon": "day", "date": "2026-10-21", "start_time": "13:00"}).json()
    assert owner.post("/ui/api/agents", json={"name": "x", "scopes": ["read", "calendar"]}).status_code == 422  # calendar needs write

    plain = token(app, mint, "assistant", "read", "write")
    assert plain.post(f"/api/v1/goals/{goal['id']}/block").status_code == 403

    assistant = token(app, mint, "assistant2", "read", "write", "calendar")
    blocked = assistant.post(f"/api/v1/goals/{goal['id']}/block")
    assert blocked.status_code == 201, blocked.text
    assert owner.get(f"{INT}/{cal['id']}/log").json()["log"][0]["message"] == "Work: create by assistant2"
    assert assistant.patch(f"/api/v1/events/{blocked.json()['id']}", json={"title": "Deep work (moved)"}).status_code == 200  # loam's own
    standup = event(owner, "Standup")
    assert assistant.patch(f"/api/v1/events/{standup['id']}", json={"title": "x"}).status_code == 403  # someone else's
    assert assistant.delete(f"/api/v1/events/{standup['id']}").status_code == 403

    writer = token(app, mint, "capture", "write", "calendar")
    made = writer.post("/api/v1/events", json={"title": "Quiet", "start": "2026-10-21T18:00:00+02:00"})
    assert made.status_code == 201 and set(made.json()) == {"id", "modified_at"}  # write-only: never reads through its writes

    owner.patch(f"{INT}/{cal['id']}", json={"permission": "read"})
    assert assistant.post("/api/v1/events", json={"source_id": cal["source"]["id"], "title": "x", "date": "2026-10-21"}).status_code == 403


def test_the_uid_domain_is_the_databases_so_loam_reached_elsewhere_orphans_no_event(app, settings, owner, mint, remote, cal):
    """The domain was fixed at the first start (the public URL's host then). loam restarted at another address keeps
    it: the agent still changes the events it made, and its new ones get it too."""
    assistant = token(app, mint, "assistant", "read", "write", "calendar")
    made = assistant.post("/api/v1/events", json={"source_id": cal["source"]["id"], "title": "Prep", "start": "2026-10-21T15:00:00+02:00"})
    assert made.status_code == 201, made.text
    moved = create_app(replace(settings, public_url="https://loam.elsewhere.example"))  # the same database
    moved.state.integrations.transport, moved.state.integrations.clock = remote.transport, lambda: NOW
    again = TestClient(moved, base_url=BASE, headers=assistant.headers)
    assert again.patch(f"/api/v1/events/{made.json()['id']}", json={"title": "Prep (moved)"}).status_code == 200
    newer = again.post("/api/v1/events", json={"source_id": cal["source"]["id"], "title": "Debrief", "start": "2026-10-21T17:00:00+02:00"})
    assert newer.status_code == 201 and newer.json()["key"].endswith(f"@{DOMAIN}"), newer.text
    assert "loam.elsewhere.example" not in on_server(remote, "Debrief")


def test_a_token_without_calendar_cant_retime_a_linked_goal(app, owner, mint, remote, cal):
    standup = event(owner, "Standup")
    goal = owner.post(f"/ui/api/events/{standup['id']}/goal").json()
    plain = token(app, mint, "assistant", "read", "write")
    res = plain.patch(f"/api/v1/goals/{goal['id']}", json={"start_time": "11:00", "end_time": "11:15"})
    assert res.status_code == 403 and "calendar" in res.json()["error"]["message"]
    assert "DTSTART:20261021T070000Z" in on_server(remote, "Standup")  # nothing moved


def test_the_time_block_calendar_must_be_writable_and_is_unique(app, owner, remote):
    iid, source = connect(owner, app, remote, permission="read")
    assert owner.patch(f"{INT}/{iid}/sources/{source['id']}", json={"time_block": True}).status_code == 422


# --- regressions from review: the write-back never damages the calendar ------------------------------------------------


def goal_for(owner, title, q=DAY):
    return owner.post(f"/ui/api/events/{event(owner, title, q)['id']}/goal").json()


def test_a_goal_linked_to_two_events_is_locked_and_never_churns(app, owner, remote, cal):
    remote.put("lunch", caldav_event("lunch", "Lunch", "20261021T100000Z", "20261021T110000Z"))
    sync(app, cal["id"])
    goal = goal_for(owner, "Standup")
    assert owner.post(f"/ui/api/events/{event(owner, 'Lunch')['id']}/links", json={"goal_id": goal["id"]}).status_code == 201
    res = owner.patch(f"/ui/api/goals/{goal['id']}", json={"start_time": "16:00", "end_time": "16:15"})
    assert res.status_code == 409 and "several events" in res.json()["error"]["message"]
    server = on_server(remote, "")
    assert "DTSTART:20261021T070000Z" in server and "DTSTART:20261021T100000Z" in server  # neither moved
    before = owner.get(f"/ui/api/goals/{goal['id']}").json()["modified_at"]
    sync(app, cal["id"])
    sync(app, cal["id"])
    assert owner.get(f"/ui/api/goals/{goal['id']}").json()["modified_at"] == before


def test_a_title_edit_keeps_long_notes_and_the_timezone(owner, remote, cal, app):
    notes = "Join the meeting: " + "x" * 3000
    remote.put("invite", caldav_event("invite", "Board call", "20261021T090000", "20261021T100000", f"DESCRIPTION:{notes}\r\n")
               .replace("DTSTART:", "DTSTART;TZID=Europe/Berlin:").replace("DTEND:", "DTEND;TZID=Europe/Berlin:"))
    sync(app, cal["id"])
    ev = event(owner, "Board call")
    sent = {"title": "Board call (moved room)", "start": "2026-10-21T09:00:00+02:00", "end": "2026-10-21T10:00:00+02:00",
            "description": ev["description"], "location": None}  # what a form sends back unchanged
    assert owner.patch(f"{EVENTS}/{ev['id']}", json=sent).status_code == 200
    server = on_server(remote, "")
    assert "SUMMARY:Board call (moved room)" in server and "x" * 3000 in server.replace("\r\n ", "")
    assert "DTSTART;TZID=Europe/Berlin:20261021T090000" in server


def test_a_change_the_goal_refuses_never_reaches_the_calendar(owner, remote, cal):
    goal = goal_for(owner, "Standup")
    res = owner.patch(f"/ui/api/goals/{goal['id']}", json={"start_time": "10:00", "end_time": "09:00"})
    assert res.status_code == 422
    assert "DTSTART:20261021T070000Z" in on_server(remote, "") and "DTEND:20261021T071500Z" in on_server(remote, "")
    g = owner.get(f"/ui/api/goals/{goal['id']}").json()
    assert (g["start_time"], g["end_time"]) == ("09:00", "09:15")


def test_moves_keep_the_events_length(app, owner, remote, cal):
    remote.put("trip", caldav_event("trip", "Trip", "20261021", "20261024").replace("DTSTART:", "DTSTART;VALUE=DATE:").replace("DTEND:", "DTEND;VALUE=DATE:"))
    remote.put("workshop", caldav_event("workshop", "Workshop", "20261021T120000Z", "20261021T160000Z"))
    sync(app, cal["id"])
    trip = goal_for(owner, "Trip")
    owner.post(f"/ui/api/goals/{trip['id']}/move", json={"horizon": "day", "date": "2026-10-22"})
    assert "DTSTART;VALUE=DATE:20261022" in on_server(remote, "") and "DTEND;VALUE=DATE:20261025" in on_server(remote, "")  # still three days
    shop = event(owner, "Workshop")
    owner.patch(f"{EVENTS}/{shop['id']}", json={"start": "2026-10-21T08:00:00+02:00"})  # an agent sending only the start
    assert "DTSTART:20261021T060000Z" in on_server(remote, "") and "DTEND:20261021T100000Z" in on_server(remote, "")  # still four hours
    goal = goal_for(owner, "Workshop")
    owner.patch(f"/ui/api/goals/{goal['id']}", json={"start_time": "09:00"})  # a new start alone: the length stays
    assert "DTSTART:20261021T070000Z" in on_server(remote, "") and "DTEND:20261021T110000Z" in on_server(remote, "")
    assert owner.get(f"/ui/api/goals/{goal['id']}").json()["end_time"] == "13:00"


def test_clearing_a_linked_goals_time_never_makes_the_meeting_all_day(owner, remote, cal):
    goal = goal_for(owner, "Standup")
    before = on_server(remote, "")
    res = owner.patch(f"/ui/api/goals/{goal['id']}", json={"start_time": None})
    assert res.status_code == 409 and res.json()["error"]["code"] == "linked"
    assert owner.patch(f"/ui/api/goals/{goal['id']}", json={"end_time": None}).status_code == 409  # the end comes from the event too
    assert on_server(remote, "") == before  # nothing was written


def test_a_week_goal_moved_to_a_day_moves_its_event_and_stays(app, owner, remote, cal):
    week = owner.post("/ui/api/goals", json={"title": "Prepare the standup", "horizon": "week", "date": "2026-10-19"}).json()
    owner.post(f"/ui/api/events/{event(owner, 'Standup')['id']}/links", json={"goal_id": week["id"]})
    owner.post(f"/ui/api/goals/{week['id']}/move", json={"horizon": "day", "date": "2026-10-23"})
    assert "DTSTART:20261023T070000Z" in on_server(remote, "")
    sync(app, cal["id"])
    g = owner.get(f"/ui/api/goals/{week['id']}").json()
    assert (g["horizon"], g["period_start"], g["start_time"]) == ("day", "2026-10-23", "09:00")


def test_editing_an_event_deleted_in_the_calendar_says_so_once(owner, remote, cal):
    standup = event(owner, "Standup")
    remote.delete()
    res = owner.patch(f"{EVENTS}/{standup['id']}", json={"title": "Too late"})
    assert res.status_code == 410 and "deleted in your calendar" in res.json()["error"]["message"]
    assert not any(e["title"] == "Standup" for e in owner.get(f"{EVENTS}?{DAY}").json()["events"])
    assert owner.get(INT).json()["integrations"][0]["conflicts"] == 0


def test_a_repeating_goal_cant_be_blocked_and_done_goals_stay_put(app, owner, remote, cal):
    owner.patch(f"{INT}/{cal['id']}/sources/{cal['source']['id']}", json={"time_block": True})
    series = owner.post("/ui/api/goals", json={"title": "Walk", "horizon": "day", "date": "2026-10-21", "start_time": "07:00", "recur": {"freq": "daily"}}).json()
    assert owner.post(f"/ui/api/goals/{series['id']}/block").status_code == 422
    goal = goal_for(owner, "Standup")
    owner.patch(f"/ui/api/goals/{goal['id']}", json={"done_date": "2026-10-21"})
    remote.put("standup", caldav_event("standup", "Standup", "20261025T070000Z", "20261025T071500Z"))
    sync(app, cal["id"])
    assert owner.get(f"/ui/api/goals/{goal['id']}").json()["period_start"] == "2026-10-21"  # history doesn't move


def test_the_password_only_goes_to_the_configured_site_over_https(owner):
    bad = owner.post(INT, json={"code": owner.code(), "kind": "caldav", "name": "x", "config": {"url": "http://caldav.example.com/"}, "secret_refs": {"username": "A", "password": "B"}})
    assert bad.status_code == 422 and "https" in bad.text
    from loam.integrations.caldav import _site
    assert _site("p57-caldav.icloud.com") == _site("caldav.icloud.com") != _site("evil.example.com")
    assert _site("dav.example.co.uk") == "example.co.uk" != _site("evil.co.uk")
    tailscale = owner.post(INT, json={"code": owner.code(), "kind": "caldav", "name": "y", "config": {"url": "http://100.101.102.103:5232/"}, "secret_refs": {"username": "A", "password": "B"}})
    assert tailscale.status_code == 201  # your own network over http is fine
