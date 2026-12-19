"""Timed tasks: an assigned goal reaches its agent's inbox at the goal's own date and time, not before, and makes
the agent due then. Times are Europe/Berlin, the server's timezone: UTC+2 until 25 October 2026, UTC+1 after."""

import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from conftest import rewind
from test_inbox import AGENTS, API, GOALS, comment, due, make, orchestrator, run_as, setup  # noqa: F401 (fixtures)
from loam import db, goals, inbox, recurrence, runs, tokens


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = datetime(2026, 10, 20, 8, 0, tzinfo=UTC)  # Tue 20 Oct, 10:00 in Berlin
    c = Clock()
    for module, name in ((runs, "_now"), (tokens, "_now"), (inbox, "_clock")):
        monkeypatch.setattr(module, name, lambda: c.now)
    return c


def assigned(agent) -> list[tuple[str, str]]:
    """(goal_id, at) of the agent's open `assigned` items, as GET /inbox lists them."""
    return [(i["goal_id"], i["at"]) for i in agent.get(f"{API}/inbox").json()["items"] if i["kind"] == "assigned"]


def arrived(agent) -> list[tuple[str, str, str]]:
    """(goal_id, author, at) of the agent's open `assigned` items."""
    return [(i["goal_id"], i["author"], i["at"]) for i in agent.get(f"{API}/inbox").json()["items"] if i["kind"] == "assigned"]


def task(client, agent, date: str = "2026-10-21", start_time: str | None = "14:00", path: str = GOALS, **body) -> dict:
    r = client.post(path, json={"title": "Analyse report", "horizon": "day", "date": date, "start_time": start_time,
                                "assignee_id": agent.id, **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_a_goal_for_tomorrow_at_14_arrives_then_once_and_makes_its_agent_due(app, owner, orchestrator, make, clock):
    assistant = make("assistant")
    g = task(owner, assistant)
    comment(owner, g["id"], "The report is in the shared folder")  # no reply before it has arrived either
    assert assigned(assistant) == [] and assistant.get(f"{API}/inbox").json()["items"] == []
    assert due(orchestrator) == []
    clock.now = datetime(2026, 10, 21, 11, 59, tzinfo=UTC)  # 13:59
    assert due(orchestrator) == [] and assigned(assistant) == []
    assert orchestrator.post(f"{API}/agents/{assistant.id}/runs").json()["error"]["code"] == "not_due"

    clock.now = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # 14:00
    assert due(orchestrator) == [("assistant", "inbox")]
    assert due(orchestrator) == [("assistant", "inbox")]
    assert assigned(assistant) == [(g["id"], "2026-10-21T12:00:00.000Z")]  # once, however often loam looks
    run = run_as(app, owner, orchestrator, assistant)
    assert "started by: 1 new inbox item." in run.get(f"{API}/runs/{run.run_id}/bundle").json()["command"][2]
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    clock.now += timedelta(days=1)
    assert due(orchestrator) == [] and len(assigned(assistant)) == 1

    comment(owner, g["id"], "Thanks!")  # now it follows the thread
    assert assistant.get(f"{API}/inbox").json()["items"][-1]["kind"] == "reply"


def test_retiming_or_moving_moves_the_pick_up_and_done_deleted_or_unassigned_dont_arrive(owner, orchestrator, make, clock):
    assistant, ben = make("assistant"), make("ben")
    later, back, done, gone, handed, passed = (task(owner, assistant, title=t) for t in ("later", "back", "done", "gone", "handed", "passed"))
    owner.patch(f"{GOALS}/{later['id']}", json={"start_time": "15:00"})
    owner.post(f"{GOALS}/{back['id']}/move", json={"horizon": "day", "date": "2026-10-19"})  # yesterday: available now
    assert assigned(assistant) == [(back["id"], "2026-10-20T08:00:00.000Z")]  # the time it was assigned
    owner.patch(f"{GOALS}/{done['id']}", json={"done_date": "2026-10-20"})
    owner.delete(f"{GOALS}/{gone['id']}")
    owner.patch(f"{GOALS}/{handed['id']}", json={"assignee": None})
    owner.patch(f"{GOALS}/{passed['id']}", json={"assignee_id": ben.id})  # reassigned: ben's now

    clock.now = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # 14:00
    assert [i for i, _ in assigned(assistant)] == [back["id"]]
    assert assigned(ben) == [(passed["id"], "2026-10-21T12:00:00.000Z")]
    clock.now = datetime(2026, 10, 21, 13, 0, tzinfo=UTC)  # 15:00
    assert [i for i, _ in assigned(assistant)] == [back["id"], later["id"]]

    # Reopened or restored after its time had come: at once, as if whoever reopened it had just assigned it. Only
    # assistant or you reopen assistant's goal; ben, an agent, may still restore it.
    assert ben.patch(f"{API}/goals/{done['id']}", json={"done_date": None}).json()["error"]["code"] == "not_assignee"
    owner.patch(f"{GOALS}/{done['id']}", json={"done_date": None})
    clock.now = datetime(2026, 10, 21, 13, 30, tzinfo=UTC)
    ben.post(f"{API}/goals/{gone['id']}/restore")
    assert arrived(assistant)[2:] == [(done["id"], "me", "2026-10-21T13:00:00.000Z"), (gone["id"], "ben", "2026-10-21T13:30:00.000Z")]
    # Once arrived, never again: ticked and reopened, deleted and restored, a day later.
    for g in (back, later, done):
        owner.patch(f"{GOALS}/{g['id']}", json={"done_date": "2026-10-21"})
        owner.patch(f"{GOALS}/{g['id']}", json={"done_date": None})
    owner.delete(f"{GOALS}/{gone['id']}")
    owner.post(f"{GOALS}/{gone['id']}/restore")
    clock.now += timedelta(days=1)
    assert [i for i, _ in assigned(assistant)] == [back["id"], later["id"], done["id"], gone["id"]]
    assert handed["id"] not in str(assigned(assistant)) + str(assigned(ben))  # unassigned: never
    assert sorted(due(orchestrator)) == [("assistant", "inbox"), ("ben", "inbox")]


def test_reopened_or_restored_before_its_time_it_arrives_at_its_time(owner, make, clock):
    assistant, ben = make("assistant"), make("ben")
    done, gone = (task(ben, assistant, path=f"{API}/goals", title=t) for t in ("done", "gone"))  # ben assigned them
    owner.patch(f"{GOALS}/{done['id']}", json={"done_date": "2026-10-20"})
    owner.delete(f"{GOALS}/{gone['id']}")
    clock.now = datetime(2026, 10, 21, 11, 0, tzinfo=UTC)  # 13:00
    assert assigned(assistant) == []
    owner.patch(f"{GOALS}/{done['id']}", json={"done_date": None})
    owner.post(f"{GOALS}/{gone['id']}/restore")
    assert assigned(assistant) == []  # it waits again
    clock.now = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # 14:00
    assert arrived(assistant) == [(done["id"], "ben", "2026-10-21T12:00:00.000Z"), (gone["id"], "ben", "2026-10-21T12:00:00.000Z")]
    assert len(arrived(assistant)) == 2


def test_an_unticked_occurrence_arrives_unless_it_already_had(owner, make, clock):
    assistant, ben = make("assistant"), make("ben")
    clock.now = datetime(2026, 10, 20, 6, 0, tzinfo=UTC)  # 08:00
    s = task(owner, assistant, date="2026-10-20", start_time="09:00", title="Standup", recur={"freq": "daily"})
    for day in ("2026-10-21", "2026-10-22"):
        owner.patch(f"{GOALS}/{occ(s, day)}", json={"done_date": "2026-10-20"})  # done ahead
    clock.now = datetime(2026, 10, 21, 8, 0, tzinfo=UTC)  # 21 October, 10:00: today's time has passed
    assert arrived(assistant) == [(occ(s, "2026-10-20"), "me", "2026-10-20T07:00:00.000Z")]

    assert ben.patch(f"{API}/goals/{occ(s, '2026-10-21')}", json={"done_date": None}).status_code == 403  # assistant's: not_assignee
    owner.patch(f"{GOALS}/{occ(s, '2026-10-21')}", json={"done_date": None})                            # at once, from you
    owner.patch(f"{GOALS}/{occ(s, '2026-10-22')}", json={"done_date": None})                            # tomorrow: at its time
    assert arrived(assistant)[1:] == [(occ(s, "2026-10-21"), "me", "2026-10-21T08:00:00.000Z")]
    for day in ("2026-10-20", "2026-10-21"):  # had it already: ticking and un-ticking again changes nothing
        owner.patch(f"{GOALS}/{occ(s, day)}", json={"done_date": "2026-10-21"})
        owner.patch(f"{GOALS}/{occ(s, day)}", json={"done_date": None})
    owner.delete(f"{GOALS}/{occ(s, '2026-10-21')}")             # skipped and restored: the same
    owner.post(f"{GOALS}/{occ(s, '2026-10-21')}/restore")
    assert len(arrived(assistant)) == 2
    clock.now = datetime(2026, 10, 22, 7, 0, tzinfo=UTC)  # 22 October, 09:00
    assert arrived(assistant)[2:] == [(occ(s, "2026-10-22"), "me", "2026-10-22T07:00:00.000Z")]
    assert len(arrived(assistant)) == 3


def test_an_occurrence_moved_to_another_horizon_arrives_as_a_goal_once(owner, make, clock):
    assistant = make("assistant")
    clock.now = datetime(2026, 10, 20, 6, 0, tzinfo=UTC)  # 08:00
    s = task(owner, assistant, date="2026-10-20", start_time="09:00", title="Standup", recur={"freq": "daily"})
    clock.now = datetime(2026, 10, 20, 7, 30, tzinfo=UTC)  # 09:30: today's has arrived
    assert [i for i, _ in assigned(assistant)] == [occ(s, "2026-10-20")]
    week = {"horizon": "week", "date": "2026-10-19"}
    today = owner.post(f"{GOALS}/{occ(s, '2026-10-20')}/move", json=week).json()  # had it already: nothing new
    assert today["assignee_id"] == assistant.id and len(assigned(assistant)) == 1

    new_id = "01JABCDEFGHJKMNPQRSTVWXYZ0"
    for _ in range(2):  # a retried move hands nothing out twice
        tomorrow = owner.post(f"{GOALS}/{occ(s, '2026-10-21')}/move", json=week | {"new_id": new_id}).json()
    patched = owner.patch(f"{GOALS}/{occ(s, '2026-10-22')}", json=week).json()  # the same through PATCH
    assert tomorrow["id"] == new_id and tomorrow["start_time"] is None  # a week goal has no time: at once
    assert assigned(assistant)[1:] == [(new_id, "2026-10-20T07:30:00.000Z"), (patched["id"], "2026-10-20T07:30:00.000Z")]
    clock.now = datetime(2026, 10, 22, 7, 0, tzinfo=UTC)  # 22 October, 09:00: the series skips the moved ones
    assert [i for i, _ in assigned(assistant)] == [occ(s, "2026-10-20"), new_id, patched["id"]]


def test_a_capture_the_outbox_sends_late_reaches_its_agent_then_and_never_before_its_time(owner, make, clock):
    """"Call @assistant 9:30", captured offline at 9:00, reaches it when the outbox sends it but never before 9:30:
    sent at 9:15, at 9:30; sent at 10:00, at once. Sent twice (its first answer lost), it arrives once."""
    assistant = make("assistant")

    def capture(title: str) -> dict:  # as the outbox sends it: the client's ULID, the time read from "9:30"
        body = {"id": goals.new_ulid(), "title": title, "horizon": "day", "date": "2026-10-20", "start_time": "09:30", "assignee_id": assistant.id}
        first, again = owner.post(GOALS, json=body), owner.post(GOALS, json=body)
        assert (first.status_code, again.status_code) == (201, 200), (first.text, again.text)
        return first.json()

    clock.now = datetime(2026, 10, 20, 7, 15, tzinfo=UTC)  # 9:15
    early = capture("Call")
    clock.now = datetime(2026, 10, 20, 7, 29, tzinfo=UTC)  # 9:29
    assert assigned(assistant) == []
    clock.now = datetime(2026, 10, 20, 7, 30, tzinfo=UTC)  # 9:30
    assert assigned(assistant) == [(early["id"], "2026-10-20T07:30:00.000Z")]
    clock.now = datetime(2026, 10, 20, 8, 0, tzinfo=UTC)  # 10:00
    late = capture("Call again")
    assert assigned(assistant) == [(early["id"], "2026-10-20T07:30:00.000Z"), (late["id"], "2026-10-20T08:00:00.000Z")]


def test_a_goal_without_a_time_arrives_when_its_period_starts_not_before(owner, make, clock):
    """Never before its time, a date being a time too: 00:00 on its day, or on the first day of its week."""
    assistant = make("assistant")
    today = task(owner, assistant, date="2026-10-20", start_time=None, title="Today, any time")
    week = owner.post(GOALS, json={"title": "This week", "horizon": "week", "date": "2026-10-19", "assignee_id": assistant.id}).json()
    tomorrow = task(owner, assistant, start_time=None, title="Tomorrow, any time")
    next_week = owner.post(GOALS, json={"title": "Next week", "horizon": "week", "date": "2026-10-26", "assignee_id": assistant.id}).json()
    timed = task(owner, assistant, title="Timed")
    owner.patch(f"{GOALS}/{timed['id']}", json={"start_time": None})  # its time taken away: still tomorrow
    step = owner.post(GOALS, json={"title": "Step", "parent_id": tomorrow["id"], "assignee_id": assistant.id}).json()  # its parent's date
    assert assigned(assistant) == [(today["id"], "2026-10-20T08:00:00.000Z"), (week["id"], "2026-10-20T08:00:00.000Z")]
    clock.now = datetime(2026, 10, 20, 21, 59, tzinfo=UTC)  # 23:59
    assert len(assigned(assistant)) == 2
    clock.now = datetime(2026, 10, 20, 22, 0, tzinfo=UTC)  # midnight in Berlin
    midnight = "2026-10-20T22:00:00.000Z"
    assert assigned(assistant)[2:] == [(tomorrow["id"], midnight), (timed["id"], midnight), (step["id"], midnight)]
    clock.now = datetime(2026, 10, 25, 22, 59, tzinfo=UTC)  # Sunday 23:59, winter time
    assert len(assigned(assistant)) == 5
    clock.now = datetime(2026, 10, 25, 23, 0, tzinfo=UTC)  # Monday 26 October, 00:00
    assert assigned(assistant)[5:] == [(next_week["id"], "2026-10-25T23:00:00.000Z")]


def occ(series: dict, day: str) -> str:
    return f"recurrence:{series['series_id']}:{day}"


def test_a_daily_goal_at_9_gives_one_item_per_occurrence_at_9(app, owner, orchestrator, make, clock):
    assistant = make("assistant")
    clock.now = datetime(2026, 10, 20, 6, 0, tzinfo=UTC)  # 08:00
    s = task(owner, assistant, date="2026-10-20", start_time="09:00", title="Standup", recur={"freq": "daily"})
    assert assigned(assistant) == [] and due(orchestrator) == []
    clock.now = datetime(2026, 10, 20, 7, 0, tzinfo=UTC)  # 09:00
    assert due(orchestrator) == [("assistant", "inbox")]
    assert assigned(assistant) == [(occ(s, "2026-10-20"), "2026-10-20T07:00:00.000Z")]
    run_as(app, owner, orchestrator, assistant)

    owner.delete(f"{GOALS}/{occ(s, '2026-10-21')}")                                      # skipped
    owner.patch(f"{GOALS}/{occ(s, '2026-10-22')}", json={"done_date": "2026-10-20"})    # done ahead
    owner.patch(f"{AGENTS}/{assistant.id}", json={"state": "paused"})
    for hour in range(0, 24 * 6, 1):  # loam looks every hour while it's paused, 20 to 26 October
        clock.now = datetime(2026, 10, 20, 8, 0, tzinfo=UTC) + timedelta(hours=hour)
        assert due(orchestrator) == []
    clock.now = datetime(2026, 10, 26, 7, 30, tzinfo=UTC)  # Monday 08:30, winter time
    owner.patch(f"{AGENTS}/{assistant.id}", json={"state": "enabled"})
    assert due(orchestrator) == [("assistant", "inbox")]
    assert assigned(assistant) == [(occ(s, "2026-10-20"), "2026-10-20T07:00:00.000Z"), (occ(s, "2026-10-23"), "2026-10-23T07:00:00.000Z"),
                              (occ(s, "2026-10-24"), "2026-10-24T07:00:00.000Z"), (occ(s, "2026-10-25"), "2026-10-25T08:00:00.000Z")]
    clock.now = datetime(2026, 10, 26, 8, 0, tzinfo=UTC)  # 09:00
    assert assigned(assistant)[-1] == (occ(s, "2026-10-26"), "2026-10-26T08:00:00.000Z") and len(assigned(assistant)) == 5


def test_a_weekdays_goal_at_7_arrives_on_friday_then_monday_never_at_the_weekend(owner, make, clock):
    """No new code, the release expands the series as it does a daily one. The clocks go back on that Sunday."""
    assistant = make("assistant")
    s = task(owner, assistant, date="2026-10-23", start_time="07:00", title="Morning check", recur={"freq": "weekdays"})
    for hour in range(24 * 6 - 2):  # loam looks every hour, from Tuesday 10:00 to Monday 06:00, winter time
        clock.now = datetime(2026, 10, 20, 8, 0, tzinfo=UTC) + timedelta(hours=hour)
        seen = assigned(assistant)
    assert seen == [(occ(s, "2026-10-23"), "2026-10-23T05:00:00.000Z")]  # Friday 07:00, summer time; nothing at the weekend
    clock.now = datetime(2026, 10, 26, 6, 0, tzinfo=UTC)  # Monday 07:00
    assert assigned(assistant) == [*seen, (occ(s, "2026-10-26"), "2026-10-26T06:00:00.000Z")]


def test_a_weekdays_task_at_7_starts_its_agents_run_at_7_on_workdays_only(app, owner, orchestrator, make, clock):
    """With the cron Schedule gone, a recurring task assigned to an agent is what starts it, `0 7 * * 1-5` included."""
    assistant = make("assistant")
    clock.now = datetime(2026, 10, 23, 4, 0, tzinfo=UTC)  # Friday 06:00
    task(owner, assistant, date="2026-10-23", start_time="07:00", title="Morning check", recur={"freq": "weekdays"})
    starts = []
    for hour in range(24 * 4):  # loam looks every hour, Friday 06:00 to Tuesday 05:00 (the clocks go back on Sunday)
        clock.now = datetime(2026, 10, 23, 4, 0, tzinfo=UTC) + timedelta(hours=hour)
        if due(orchestrator):
            starts.append(clock.now.astimezone(ZoneInfo("Europe/Berlin")).strftime("%a %H:%M"))
            run = run_as(app, owner, orchestrator, assistant)
            run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    assert starts == ["Fri 07:00", "Mon 07:00"]


def test_occurrences_follow_their_moves_and_untimed_ones_arrive_when_their_period_starts(owner, make, clock):
    assistant = make("assistant")
    s = task(owner, assistant, date="2026-10-19", start_time=None, title="Inbox zero", recur={"freq": "daily"})
    owner.post(f"{GOALS}/{occ(s, '2026-10-21')}/move", json={"date": "2026-10-23"})   # later
    owner.post(f"{GOALS}/{occ(s, '2026-10-24')}/move", json={"date": "2026-10-19"})   # into the past
    created = "2026-10-20T08:00:00.000Z"
    # Today's at once; yesterday's isn't handed out (it was before the assignment), the one moved there is.
    assert assigned(assistant) == [(occ(s, "2026-10-20"), created), (occ(s, "2026-10-24"), created)]
    clock.now = datetime(2026, 10, 20, 21, 59, tzinfo=UTC)
    assert len(assigned(assistant)) == 2
    clock.now = datetime(2026, 10, 20, 22, 0, tzinfo=UTC)  # midnight in Berlin: 21 October, whose occurrence moved away
    assert len(assigned(assistant)) == 2
    clock.now = datetime(2026, 10, 21, 22, 0, tzinfo=UTC)  # 22 October
    assert [i for i, _ in assigned(assistant)][2:] == [occ(s, "2026-10-22")]
    clock.now = datetime(2026, 10, 22, 22, 0, tzinfo=UTC)  # 23 October: its own and the one moved there
    assert assigned(assistant)[3:] == [(occ(s, "2026-10-21"), "2026-10-22T22:00:00.000Z"), (occ(s, "2026-10-23"), "2026-10-22T22:00:00.000Z")]


def test_the_due_check_expands_a_series_only_as_far_as_it_needs(owner, make, clock, settings, monkeypatch):
    assistant = make("assistant")
    s = task(owner, assistant, date="2016-10-20", start_time="09:00", title="Ten years of standups", recur={"freq": "daily"})
    windows, real = [], recurrence.generate
    monkeypatch.setattr(recurrence, "generate", lambda segs, lo, hi: windows.append((hi - lo).days) or real(segs, lo, hi))
    with closing(db.connect(settings.db_path)) as conn:
        for minutes in range(0, 3 * 24 * 60, 10):  # three days, looking every ten minutes
            inbox.release(conn, clock.now + timedelta(minutes=minutes), ZoneInfo("Europe/Berlin"))
    assert len(windows) == 3 * 24 * 6 and max(windows) == 2  # today's period, and yesterday's on the first look after midnight
    assert [i for i, _ in assigned(assistant)] == [occ(s, f"2026-10-{d}") for d in (20, 21, 22, 23)]  # none from before


def test_series_assigned_before_the_migration_get_their_pick_up(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as conn:
        db.migrate(conn)
        conn.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (5, 'assistant', 1, 1, 'x', 'x')")
        for gid, root, freq in (("A" * 26, None, "daily"), ("B" * 26, "A" * 26, "daily"), ("C" * 26, None, None)):
            conn.execute("INSERT INTO goal (id, title, horizon, period_start, recur_freq, recur_anchor, series_root_id, assignee_id,"
                         " created_at, modified_at) VALUES (?, 't', 'day', '2026-10-20', ?, '2026-10-20', ?, 5, 'x', 'x')",
                         (gid, freq, root))
        conn.execute("DROP TABLE pickup")
        conn.execute("DROP TABLE attachment")  # a database from before migration 18 has none of the later tables either
        conn.execute("DROP TABLE event_writer")  # nor the later tables and columns
        conn.execute("DROP TABLE held_secret")
        for kind, name in conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('view', 'trigger') AND name LIKE 'search%'").fetchall():
            conn.execute(f"DROP {kind} {name}")  # the search index's (migration 34), before the tables it reads
        for table in ("destination_log", "secret_log", "stored_secret", "walkthrough_step", "recovery_code", "setup_token", "search_fts", "search_doc", "contact_tag", "contact_entry", "contact_alias", "contact_merge", "contact", "account", "recipient", "outbox", "gateway_log", "gateway_stop", "run_transcript",
                      "share_link", "briefing", "memory_log", "memory", "note_log", "chat_message", "conversation", "chat_group", "meeting_file",
                      "skill_file", "skill_blob", "skill_version", "skill", "contact_review", "instance", "reader_inbox_failed", "reader_inbox", "run_change",
                      "reader_feed_entry", "kept_message", "briefing_config", "unplanned", "review_day", "highlight_review", "highlight_favorite", "user_md", "memory_message",
                      "memory_episode", "memory_dream", "user_md_suggestion", "reading_origin", "push_token", "reading_listing", "ingest", "ingest_job", "reader_queue", "lint", "lint_job",
                      "desk_fetch", "desk_draft", "desk_event", "desk_story", "desk_edition", "desk_code", "desk_spark", "briefing_trial", "briefing_one_off",
                      "briefing_template", "reader_newsletter", "chat_context", "chat_anchor", "memory_conclusion", "github_read", "backup",
                      "github_allowance", "private_rule", "refusal_dismissal", "password_reset", "webhook_delivery", "webhook_target",
                      "hook_goal", "hook_call", "hook_allowance", "release_check", "release_update",  # migrations 140, 141, 144 and 145
                      "note_organise_place", "note_organise", "note_reading"):  # 149 and 151
            conn.execute(f"DROP TABLE {table}")
        conn.execute("ALTER TABLE login_attempt DROP COLUMN recovery")  # 105
        conn.execute("ALTER TABLE agent DROP COLUMN can_reading")
        conn.execute("ALTER TABLE agent DROP COLUMN can_contacts")
        conn.execute("ALTER TABLE agent DROP COLUMN can_assigned")
        conn.execute("ALTER TABLE agent DROP COLUMN grants_json")
        conn.execute("ALTER TABLE agent DROP COLUMN max_sends_per_hour")
        conn.execute("ALTER TABLE agent DROP COLUMN max_cost_usd")
        conn.execute("ALTER TABLE agent DROP COLUMN keep_transcripts")
        conn.execute("ALTER TABLE agent DROP COLUMN forget_memory")
        conn.execute("ALTER TABLE agent DROP COLUMN vault_grants_json")
        conn.execute("ALTER TABLE agent DROP COLUMN max_chats_per_day")
        conn.execute("ALTER TABLE agent DROP COLUMN clearance")  # migration 129's
        conn.execute("ALTER TABLE owner DROP COLUMN review_daily")  # migration 60's
        conn.execute("ALTER TABLE owner DROP COLUMN chief_of_staff_id")  # migration 83's
        for column in ("desk_editor_id", "desk_at", "desk_task_id"):  # migration 86's
            conn.execute(f"ALTER TABLE owner DROP COLUMN {column}")
        conn.execute("ALTER TABLE agent DROP COLUMN skills_json")
        conn.execute("ALTER TABLE agent ADD COLUMN schedule TEXT NOT NULL DEFAULT ''")  # migration 16's, until 57 dropped it
        conn.execute("ALTER TABLE agent_run DROP COLUMN skills_json")
        conn.execute("ALTER TABLE agent_run DROP COLUMN user_md_id")  # migration 62's
        conn.execute("ALTER TABLE agent_run DROP COLUMN tools_json")
        conn.execute("ALTER TABLE agent_run DROP COLUMN level")  # migration 130's, which replaced 39's restricted
        conn.execute("ALTER TABLE agent_run DROP COLUMN level_why")
        conn.execute("ALTER TABLE agent_run DROP COLUMN ceiling")  # migration 132's
        conn.execute("ALTER TABLE goal DROP COLUMN private")
        conn.execute("ALTER TABLE goal DROP COLUMN ceiling")
        conn.execute("ALTER TABLE comment DROP COLUMN level")  # migration 130's
        conn.execute("ALTER TABLE comment DROP COLUMN run_id")  # migration 113's
        conn.execute("ALTER TABLE integration_source DROP COLUMN owner_only")
        conn.execute("ALTER TABLE integration_source DROP COLUMN level")  # migration 128's
        for column in ("goals_level", "contacts_level", "reading_level", "profile_read_level", "profile_write_level"):  # 128's
            conn.execute(f"ALTER TABLE owner DROP COLUMN {column}")
        conn.execute("DROP INDEX item_message_fetched")
        conn.execute("DROP INDEX item_message_id")
        conn.execute("ALTER TABLE item DROP COLUMN provenance")
        conn.commit()
        rewind(conn, 17)
        db.migrate(conn)
        rows = conn.execute("SELECT goal_id, agent_id, author_id, next_date FROM pickup").fetchall()
        assert [tuple(r) for r in rows] == [("A" * 26, 5, 0, None)]  # one per series, by its root; plain goals had theirs
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO pickup (goal_id, agent_id, author_id, chain_depth, created_at) VALUES (?, 5, 0, 0, 'x')", ("A" * 26,))


def test_the_assignee_hands_back_or_passes_on_a_waiting_task_and_its_pick_up_follows(owner, make, clock):
    """Only assistant or you change assistant's assignment; her own hand-back or reassignment moves the pick-up as yours does."""
    assistant, ben = make("assistant"), make("ben")
    handed, passed = task(owner, assistant, title="handed"), task(owner, assistant, title="passed")
    assert ben.patch(f"{API}/goals/{handed['id']}", json={"assignee": None}).json()["error"]["code"] == "not_assignee"
    assert assistant.patch(f"{API}/goals/{handed['id']}", json={"assignee": None}).status_code == 200
    assert assistant.patch(f"{API}/goals/{passed['id']}", json={"assignee_id": ben.id}).status_code == 200
    assert assigned(assistant) == assigned(ben) == []  # nothing before its time
    clock.now = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # 14:00
    assert assigned(assistant) == []
    assert arrived(ben) == [(passed["id"], "assistant", "2026-10-21T12:00:00.000Z")]  # from assistant, at its time


# --- Never before its time, on every path (the owner, 23 October 2026) ----------------------------------------


def tasks(app, owner, orchestrator, agent) -> list[str]:
    """The goal ids a run of the agent started now is handed, after pressing Run now if nothing else makes it due."""
    if not due(orchestrator):
        owner.post(f"{AGENTS}/{agent.id}/run-now")
    run = run_as(app, owner, orchestrator, agent)
    ids = [t["goal_id"] for t in run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"]]
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    return ids


def test_a_goal_assigned_for_tomorrow_and_timed_after_waits_for_its_time(app, owner, orchestrator, make, clock):
    """The report: planned on the 22nd for 07:00 on the 23rd and assigned to assistant before it had its time (captured as
    "thing @assistant" in tomorrow's column, then given 07:00), assistant ran at once. Neither step may hand it out early."""
    assistant = make("assistant")
    clock.now = datetime(2026, 10, 22, 19, 0, tzinfo=UTC)  # Thursday 22 October, 21:00
    g = task(owner, assistant, date="2026-10-23", start_time=None, title="The thing")
    assert assigned(assistant) == [] and due(orchestrator) == []
    owner.patch(f"{GOALS}/{g['id']}", json={"start_time": "07:00"})
    assert assigned(assistant) == [] and due(orchestrator) == []
    clock.now = datetime(2026, 10, 22, 22, 0, tzinfo=UTC)  # midnight: its day, not yet its time
    assert assigned(assistant) == [] and due(orchestrator) == []
    clock.now = datetime(2026, 10, 23, 4, 59, tzinfo=UTC)  # 06:59
    assert orchestrator.post(f"{API}/agents/{assistant.id}/runs").json()["error"]["code"] == "not_due"
    assert tasks(app, owner, orchestrator, assistant) == []  # a run for another reason doesn't get it either
    assert assigned(assistant) == []

    clock.now = datetime(2026, 10, 23, 5, 0, tzinfo=UTC)  # 07:00 in Berlin
    assert due(orchestrator) == [("assistant", "inbox")]
    assert assigned(assistant) == [(g["id"], "2026-10-23T05:00:00.000Z")]
    assert tasks(app, owner, orchestrator, assistant) == [g["id"]]


def test_a_goal_that_reached_its_agent_and_is_then_moved_later_is_taken_back_until_then(owner, orchestrator, make, clock):
    assistant = make("assistant")
    later, moved, kept = (task(owner, assistant, date="2026-10-20", start_time=None, title=t) for t in ("later", "moved", "kept"))
    assert len(assigned(assistant)) == 3 and due(orchestrator) == [("assistant", "inbox")]  # today, no time: at once
    owner.patch(f"{GOALS}/{later['id']}", json={"start_time": "14:00"})                       # later today
    owner.post(f"{GOALS}/{moved['id']}/move", json={"horizon": "day", "date": "2026-10-22"})  # the day after tomorrow
    assert [i for i, _ in assigned(assistant)] == [kept["id"]]
    clock.now = datetime(2026, 10, 20, 11, 59, tzinfo=UTC)
    assert [i for i, _ in assigned(assistant)] == [kept["id"]]
    clock.now = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)  # 14:00: again, with a new id, so it wakes assistant
    assert assigned(assistant)[1:] == [(later["id"], "2026-10-20T12:00:00.000Z")]
    clock.now = datetime(2026, 10, 21, 22, 0, tzinfo=UTC)  # 22 October
    assert assigned(assistant)[2:] == [(moved["id"], "2026-10-21T22:00:00.000Z")] and len(assigned(assistant)) == 3


def test_a_run_never_gets_a_goal_before_its_time_whatever_its_inbox_says(app, owner, orchestrator, make, clock, settings):
    """The run's tasks check the time themselves, so a goal that reached no pick-up (assigned before an earlier change, or by a
    path not yet thought of) still waits."""
    assistant = make("assistant")
    g = task(owner, assistant, title="Tomorrow 14:00")
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("DELETE FROM pickup")
    assert tasks(app, owner, orchestrator, assistant) == []
    meeting = owner.post(GOALS, json={"title": "Board meeting", "horizon": "day", "date": "2026-10-27", "start_time": "09:00"}).json()
    comment(owner, meeting["id"], "@assistant prepare the deck for this")  # mentioned, not assigned: hers to start on now
    assert tasks(app, owner, orchestrator, assistant) == [meeting["id"]]
    clock.now = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # 14:00
    assert g["id"] in tasks(app, owner, orchestrator, assistant)


def test_due_at_reads_a_goals_date_and_time_in_the_servers_timezone():
    conn = sqlite3.connect(":memory:")  # read only for a checklist item's parent
    berlin, g = ZoneInfo("Europe/Berlin"), {"id": "g", "period_start": "2026-10-23", "start_time": "07:00", "parent_id": None}
    assert inbox.due_at(conn, g, berlin) == "2026-10-23T05:00:00.000Z"  # summer time, UTC+2
    assert inbox.due_at(conn, g | {"period_start": "2026-10-26"}, berlin) == "2026-10-26T06:00:00.000Z"  # winter time, UTC+1
    assert inbox.due_at(conn, g, ZoneInfo("America/New_York")) == "2026-10-23T11:00:00.000Z"
    assert inbox.due_at(conn, g, ZoneInfo("UTC")) == "2026-10-23T07:00:00.000Z"
    assert inbox.due_at(conn, g | {"start_time": None}, berlin) == "2026-10-22T22:00:00.000Z"  # its day, from 00:00
    assert inbox.due_at(conn, g | {"period_start": None}, berlin) == ""  # nothing dates it: at once


@pytest.mark.parametrize("bad", ["24:00", "29:59"])  # what the column's CHECK (two digits, colon, two) still lets in
def test_a_time_that_cant_be_read_is_never_handed_out_and_is_logged(app, owner, orchestrator, make, clock, settings, caplog, bad):
    """Fail closed: a goal whose time loam can't read (written into the database by hand or a bad restore) reaches no
    agent, before or after it reached its inbox, and says so in the log."""
    assistant = make("assistant")
    waiting = task(owner, assistant, title="Waiting")                                      # tomorrow 14:00: a pick-up
    reached = task(owner, assistant, date="2026-10-20", start_time=None, title="Reached")  # at once
    assert [i for i, _ in assigned(assistant)] == [reached["id"]]
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("UPDATE goal SET start_time = ? WHERE id IN (?, ?)", (bad, waiting["id"], reached["id"]))
    caplog.set_level(logging.WARNING, "loam")
    for days in range(3):
        clock.now = datetime(2026, 10, 20, 8, 0, tzinfo=UTC) + timedelta(days=days)
        assert assigned(assistant) == [] and due(orchestrator) == []
    assert tasks(app, owner, orchestrator, assistant) == []
    assert f"timed task {waiting['id']}: its date '2026-10-21' or time {bad!r} can't be read, so no agent gets it" in caplog.text
    assert f"timed task {reached['id']}:" in caplog.text
