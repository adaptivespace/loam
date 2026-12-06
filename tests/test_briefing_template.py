"""Named templates of the daily briefing (ADR 0044, loam.briefing_config): each with its own versions and its own
recurring task, so its own days, time and agent; two never send on the same day (the save refuses it, saying why); each
run reads the template of the task it runs, or the one its task names, and each kept briefing records its template and
version. The migration makes the one configuration there was the first template, with every version, briefing and trial
it had and its Daily briefing task; one deleted is archived, its task ended, and one always stays."""

import sqlite3
from contextlib import closing
from datetime import date
from zoneinfo import ZoneInfo

import pytest

from conftest import TIMEZONE
from test_briefing import API, UI, clock, goal, judgment, mail, mailbox, orchestrator, rows, sender  # noqa: F401
from test_briefing_config import berlin, conn, made, loams_clock  # noqa: F401
from test_briefing_trial import agent
from test_mcp import bearer
from test_runs import finish, start
from loam import agents, briefing, db, goals, inbox, recurrence, runs, tokens
from loam import briefing_config as bc

WEEKDAYS, WEEKEND = list(recurrence.DAYS[:5]), ["sat", "sun"]


def config(owner, template: int | None = None, status: int = 200) -> dict:
    r = owner.get(f"{UI}/briefing/config", params={} if template is None else {"template": template})
    assert r.status_code == status, r.text
    return r.json()


def save(owner, template: int, task: dict | None = None, status: int = 200, **change) -> dict:
    """The template's configuration saved again, with `change` and the Delivery step's `task`: the answer."""
    body = config(owner, template)["config"] | change | ({"task": task} if task else {})
    r = owner.put(f"{UI}/briefing/config", params={"template": template}, json=body)
    assert r.status_code == status, r.text
    return r.json()


def new(owner, name: str, copy_of: int = 1, status: int = 201) -> dict:
    r = owner.post(f"{UI}/briefing/templates", json={"name": name, "copy_of": copy_of})
    assert r.status_code == status, r.text
    return r.json()


def roots(conn) -> dict[str, int]:
    """Each template's task, by its series' root."""
    return {r[0]: r[1] for r in conn.execute("SELECT task_id, id FROM briefing_template WHERE task_id IS NOT NULL")}


def sent_by(conn, at) -> list[tuple[str, int]]:
    """(date, template) of each occurrence the inbox has handed out by `at`, by the template whose task it is."""
    inbox.release(conn, at, ZoneInfo(TIMEZONE))
    mine, ids = roots(conn), [recurrence.parse_id(r[0]) for r in conn.execute("SELECT goal_id FROM inbox_item WHERE kind = 'assigned'")]
    return sorted((d.isoformat(), mine[root]) for root, d in filter(None, ids) if root in mine)


# --- the overlap rule ---------------------------------------------------------------------------------------------------


def test_two_templates_never_send_on_the_same_day_and_the_save_says_which_and_keeps_nothing(owner, app, conn, clock, loams_clock):
    """Days another template sends on are refused (409), naming it and the days, with nothing saved: neither a version
    nor the task. The days counted are those the save leaves the task with: the ones ticked, else the ones it has, else
    (a task it makes) every day. A rule the planner set by the month may fall on any day, so it shares them all."""
    [assistant] = made(owner, "Assistant")
    clock(berlin(21, 12))  # a Wednesday
    daily = save(owner, 1, {"agent_id": assistant, "time": "07:00", "days": list(recurrence.DAYS)})
    weekend = new(owner, "Weekend")
    w = weekend["template"]["id"]
    assert (weekend["task"], weekend["config"]) == (None, daily["config"]) and weekend["version"] > daily["version"]  # a copy, its own version
    assert [(t["name"], t["task"] and t["task"]["days"]) for t in weekend["templates"]] == [("Daily briefing", list(recurrence.DAYS)), ("Weekend", None)]

    r = owner.put(f"{UI}/briefing/config", params={"template": w}, json=weekend["config"] | {"task": {"agent_id": assistant, "days": WEEKEND}})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "days_taken")
    assert r.json()["error"]["message"] == ("days: Daily briefing sends on Saturday and Sunday already, and two templates never send on the same day: untick"
                                   " them here, or take them off Daily briefing first")
    r = owner.put(f"{UI}/briefing/config", params={"template": w}, json=weekend["config"] | {"task": {"agent_id": assistant}})
    assert (r.status_code, r.json()["error"]["message"]) == (422, "days: " + bc.NO_DAYS)  # no days: not every day, as the first's would
    after = config(owner, w)
    assert (after["version"], after["task"]) == (weekend["version"], None)  # nothing saved
    assert conn.execute("SELECT COUNT(*) FROM goal WHERE recur_freq IS NOT NULL AND deleted_at IS NULL AND series_root_id IS NULL").fetchone()[0] == 1

    save(owner, 1, {"agent_id": assistant, "days": WEEKDAYS})
    assert save(owner, w, {"agent_id": assistant, "time": "09:00", "days": WEEKEND})["task"]["days"] == WEEKEND
    r = owner.put(f"{UI}/briefing/config", params={"template": 1}, json=daily["config"] | {"task": {"agent_id": assistant, "days": ["fri", "sat"]}})
    assert r.status_code == 409 and r.json()["error"]["message"].startswith("days: Weekend sends on Saturday already") and "untick it here" in r.json()["error"]["message"]
    save(owner, 1, {"agent_id": assistant, "time": "06:30"})  # the days it has: none of Weekend's
    save(owner, 1, {"agent_id": assistant, "days": ["thu", "fri"]})  # Monday to Wednesday free now: no clash

    task = config(owner, 1)["task"]  # the planner makes it monthly: any day of the week may be its
    goals.update(conn, recurrence.occurrence_id(task["id"], "2026-10-22"), {"recur": {"freq": "monthly"}}, agents.OWNER_ID)
    r = owner.put(f"{UI}/briefing/config", params={"template": w}, json=config(owner, w)["config"] | {"task": {"agent_id": assistant, "time": "10:00"}})
    assert r.status_code == 409 and r.json()["error"]["message"].startswith("days: Daily briefing repeats monthly, as set in the planner, which may fall on any day")
    save(owner, w, guidance="Saved without its task: no days change, nothing to refuse")


def test_a_day_moved_between_templates_the_day_it_still_is_the_others_sends_once(owner, app, conn, clock, loams_clock):
    """Saturday 07:30, Daily briefing's 07:00 gone. Daily briefing becomes Monday to Friday (from Sunday),
    then Weekend Saturday and Sunday: `clash` reads Daily briefing's new days, but today is still its by the old ones, so
    Weekend's Saturdays start next week. One hand-out on Saturday, never two."""
    [assistant] = made(owner, "Assistant")
    clock(berlin(21, 12))
    save(owner, 1, {"agent_id": assistant, "time": "07:00", "days": WEEKDAYS + ["sat"]})
    w = new(owner, "Weekend")["template"]["id"]
    save(owner, w, {"agent_id": assistant, "time": "09:00", "days": ["sun"]})
    clock(berlin(24, 7, 30))
    save(owner, 1, {"agent_id": assistant, "days": WEEKDAYS})
    save(owner, w, {"agent_id": assistant, "days": WEEKEND})
    got = sent_by(conn, berlin(31, 10))
    assert [t for d, t in got if d == "2026-10-24"] == [1]  # today's, once
    assert [(d, t) for d, t in got if d >= "2026-10-25"] == [("2026-10-25", w), ("2026-10-26", 1), ("2026-10-27", 1), ("2026-10-28", 1),
                                                             ("2026-10-29", 1), ("2026-10-30", 1), ("2026-10-31", w)]


# --- done when: each sends on its own days --------------------------------------------------------------------------------


def test_two_templates_with_their_own_days_each_send_on_their_own(owner, app, conn, sender, settings, clock, loams_clock, mail):
    """Done when: Daily briefing on weekdays and Weekend on Saturday and Sunday, each its own task. The inbox
    hands out each on its days; briefing_inputs reads the template whose day it is, send_briefing checks against it, and
    each kept briefing records its template and version. The window is one stream: Saturday's reads on from Friday's."""
    clock(berlin(21, 12))  # Wednesday
    daily = save(owner, 1, {"agent_id": sender.id, "time": "07:00", "days": WEEKDAYS})
    w = new(owner, "Weekend")["template"]["id"]
    weekend = save(owner, w, {"agent_id": sender.id, "time": "08:00", "days": WEEKEND}, subject="Weekend - {date}")
    assert daily["task"]["id"] != weekend["task"]["id"]
    assert sent_by(conn, berlin(26, 9)) == [("2026-10-22", 1), ("2026-10-23", 1), ("2026-10-24", w), ("2026-10-25", w), ("2026-10-26", 1)]

    goal(owner, "Pay the rent", date="2026-10-23")
    goal(owner, "Hike", date="2026-10-24")
    clock(berlin(23, 7, 5))  # Friday's run
    got = sender.get(f"{API}/briefing/inputs").json()["briefing"]
    assert (got["template"], got["version"]) == (1, daily["version"])
    r = sender.post(f"{API}/briefing", json=judgment(date="2026-10-23", themes=[], config_version=got["version"]))
    assert r.status_code == 201, r.text
    clock(berlin(24, 8, 5))  # Saturday's
    found = sender.get(f"{API}/briefing/inputs").json()
    assert (found["briefing"]["template"], found["briefing"]["version"]) == (w, weekend["version"])
    r = sender.post(f"{API}/briefing", json=judgment(date="2026-10-24", themes=[], config_version=weekend["version"]))
    assert r.status_code == 201, r.text
    friday, saturday = rows(settings)
    assert [(b["template_id"], b["config_id"]) for b in (friday, saturday)] == [(1, daily["version"]), (w, weekend["version"])]
    assert [m.subject for m in mail] == ["Daily Briefing - 2026-10-23", "Weekend - 2026-10-24"]
    assert found["window"]["start"] == "2026-10-23T05:05:00Z"  # since Friday's, the other template's: one stream
    listed = owner.get(f"{UI}/briefings").json()["briefings"]
    assert [(b["date"], b["template_id"], b["template"], b["config_version"]) for b in listed] == [
        ("2026-10-24", w, "Weekend", weekend["version"]), ("2026-10-23", 1, "Daily briefing", daily["version"])]


def test_send_one_now_names_its_template_whatever_the_day_and_a_version_names_its_own(owner, app, conn, sender, settings, clock, loams_clock, mail):
    """Send one now on a Wednesday for Weekend: its one-off task names the template, briefing_inputs reads that one when
    asked, and send_briefing goes by the version it's given. A version that isn't its template's newest, or of none
    live, is config_changed; a template that isn't live, 404."""
    clock(berlin(21, 6))
    save(owner, 1, {"agent_id": sender.id, "days": WEEKDAYS})
    w = new(owner, "Weekend")["template"]["id"]
    weekend = save(owner, w, {"agent_id": sender.id, "days": WEEKEND}, subject="Weekend - {date}")
    goal(owner, "Pay the rent", date="2026-10-21")
    assert owner.post(f"{UI}/briefing/run", params={"template": w}).status_code == 202
    [notes] = [r[0] for r in conn.execute("SELECT notes_md FROM goal WHERE title = ? AND recur_freq IS NULL", (briefing.TITLE,))]
    assert notes == briefing.TASK + f"\nThis one is for template {w}: call `briefing_inputs` with `template` {w}, on every page.\n"
    assert sender.get(f"{API}/briefing/inputs").json()["briefing"]["template"] == 1  # Wednesday's
    asked = sender.get(f"{API}/briefing/inputs", params={"template": w}).json()["briefing"]
    assert (asked["template"], asked["version"]) == (w, weekend["version"])
    assert sender.get(f"{API}/briefing/inputs", params={"template": 99}).status_code == 404
    stale = sender.post(f"{API}/briefing", json=judgment(themes=[], config_version=weekend["version"] - 1))  # Weekend's first, a copy
    assert (stale.status_code, stale.json()["error"]["code"]) == (422, "config_changed")
    r = sender.post(f"{API}/briefing", json=judgment(themes=[], config_version=weekend["version"]))
    assert r.status_code == 201, r.text
    assert (rows(settings)[-1]["template_id"], mail[-1].subject) == (w, "Weekend - 2026-10-21")
    gone = new(owner, "Gone", copy_of=w)  # a template deleted since: its version is no live template's
    assert owner.delete(f"{UI}/briefing/templates/{gone['template']['id']}").status_code == 200
    r = sender.post(f"{API}/briefing", json=judgment(themes=[], config_version=gone["version"]))
    assert (r.status_code, r.json()["error"]["code"]) == (422, "config_changed")
    assert len(rows(settings)) == 1


# --- a run's template is its task's -------------------------------------------------------------------------------


@pytest.fixture
def runs_clock(app, monkeypatch):
    """Runs and their tokens on loam's clock too, as the inbox and the goals are (`loams_clock`): a run starts, and its
    pick-ups are handed out, at the test's time."""
    for module in (runs, tokens):
        monkeypatch.setattr(module, "_now", lambda: app.state.integrations.now())


def test_a_run_writes_the_template_of_the_task_it_runs_not_the_dates(owner, app, conn, sender, settings, clock, loams_clock, runs_clock, orchestrator, mail):
    """A run's template is that of the briefing task it started with, so the two limits ADR 0044 accepted are gone.
    Daily briefing Monday to Thursday at 07:00, Weekend Saturday and Sunday at 08:00; the planner then makes Weekend
    fall on Thursdays too (an overlap the save would refuse) and moves Saturday's to Friday. A backlog's run writes the
    newest of the date asked, else the newest; the moved one writes Weekend's on a Friday; a Send one now in the same
    run as a recurring one is the template it names; alone, its own. Outside a run, the date's, as before."""
    def run_at(at) -> tuple:
        clock(at)
        run = start(orchestrator, sender.id, run_now=False)
        return run["run_id"], bearer(app, run["run_token"])

    def template(agent, **params) -> int:
        r = agent.get(f"{API}/briefing/inputs", params=params)
        assert r.status_code == 200, r.text
        return r.json()["briefing"]["template"]

    clock(berlin(19, 12))  # Monday
    save(owner, 1, {"agent_id": sender.id, "time": "07:00", "days": ["mon", "tue", "wed", "thu"]})
    w = new(owner, "Weekend")["template"]["id"]
    save(owner, w, {"agent_id": sender.id, "time": "08:00", "days": WEEKEND}, subject="Weekend - {date}")
    weekend = config(owner, w)["task"]["id"]
    goals.rule_from(conn, recurrence.occurrence_id(weekend, "2026-10-24"), date(2026, 10, 22), {"freq": "weekly", "days": ["thu", "sat", "sun"]},
                    agents.OWNER_ID)  # the planner: Thursdays too
    assert owner.post(f"{UI}/goals/{recurrence.occurrence_id(weekend, '2026-10-24')}/move", json={"date": "2026-10-23"}).status_code == 200

    run_id, in_run = run_at(berlin(20, 7, 5))
    assert template(in_run) == 1
    finish(orchestrator, run_id)
    assert briefing.still_to_come(conn, berlin(22, 7, 30), TIMEZONE, sender.id)  # Weekend's Thursday at 08:00: its run is needed too

    run_id, in_run = run_at(berlin(22, 8, 5))  # Wednesday's and Thursday's Daily briefing and Thursday's Weekend
    assert template(in_run) == w  # Thursday's two: the newest
    assert template(in_run, date="2026-10-21") == 1  # Wednesday's
    assert template(in_run, date="2026-10-20") == w  # none of that date in this run: the newest
    assert template(sender) == 1  # outside a run: the date's, the first of the two
    finish(orchestrator, run_id)

    goal(owner, "Pay the rent", date="2026-10-23")
    run_id, in_run = run_at(berlin(23, 8, 5))  # Friday: Saturday's Weekend, moved here
    assert (template(in_run), template(sender)) == (w, 1)  # no template's day: the first's, outside the run
    r = in_run.post(f"{API}/briefing", json=judgment(date="2026-10-23", themes=[]))  # no config_version: the run's template
    assert r.status_code == 201, r.text
    assert (rows(settings)[-1]["template_id"], mail[-1].subject) == (w, "Weekend - 2026-10-23")
    finish(orchestrator, run_id)

    clock(berlin(25, 8, 1))  # Sunday: Weekend's at 08:00, and a Send one now of Daily briefing's
    briefing.run_now(conn, "Assistant", TIMEZONE, berlin(25, 8, 1), template_id=1)
    run_id, in_run = run_at(berlin(25, 8, 5))
    assert (template(in_run), template(in_run, template=1)) == (w, 1)  # the recurring task's; the one-off names its own
    finish(orchestrator, run_id)
    briefing.run_now(conn, "Assistant", TIMEZONE, berlin(25, 9), template_id=1)
    run_id, in_run = run_at(berlin(25, 9, 5))
    assert (template(in_run), template(sender)) == (1, w)  # a Send one now alone: its template, though it names it too
    finish(orchestrator, run_id)
    assert {r[0] for r in conn.execute("SELECT DISTINCT date FROM briefing")} == {"2026-10-23"}


def test_one_run_with_several_briefing_tasks_writes_the_recurring_ones_then_the_first_templates(owner, app, conn, sender, clock, loams_clock,
                                                                                                    runs_clock, orchestrator):
    """The rules where the date doesn't decide. A run late on Sunday morning holds Saturday's Weekend (not of the
    date asked) and a Send one now of Daily briefing's made after it: the call naming no template is the recurring
    task's, though the one-off came in later. On a Monday the planner made both templates' at 07:00, one run holds both,
    of the same minute: the first template's."""
    def run_at(at) -> tuple:
        clock(at)
        run = start(orchestrator, sender.id, run_now=False)
        return run["run_id"], bearer(app, run["run_token"])

    def template(agent) -> int:
        return agent.get(f"{API}/briefing/inputs").json()["briefing"]["template"]

    clock(berlin(19, 12))
    save(owner, 1, {"agent_id": sender.id, "time": "07:00", "days": WEEKDAYS})
    w = new(owner, "Weekend")["template"]["id"]
    save(owner, w, {"agent_id": sender.id, "time": "08:00", "days": WEEKEND})
    weekend = config(owner, w)["task"]["id"]
    run_id, _ = run_at(berlin(23, 7, 5))  # Tuesday to Friday's, out of the way
    finish(orchestrator, run_id)

    clock(berlin(25, 7))  # Sunday 07:00: Saturday's Weekend not written, Sunday's at 08:00 still to come
    briefing.run_now(conn, "Assistant", TIMEZONE, berlin(25, 7), template_id=1)
    run_id, in_run = run_at(berlin(25, 7, 5))
    assert template(in_run) == w  # Saturday's recurring task, not the newer one-off
    finish(orchestrator, run_id)

    goals.rule_from(conn, recurrence.occurrence_id(weekend, "2026-10-31"), date(2026, 10, 26), {"freq": "weekly", "days": ["mon", "sat", "sun"]},
                    agents.OWNER_ID, start_time="07:00")  # the planner: Mondays too, at Daily briefing's time
    run_id, in_run = run_at(berlin(26, 7, 5))  # Sunday's Weekend, and Monday's two at 07:00
    assert template(in_run) == 1
    finish(orchestrator, run_id)


def test_a_runs_items_are_those_open_when_it_started_and_a_chat_run_has_none(owner, app, conn, sender, clock, loams_clock, runs_clock, orchestrator):
    """inbox.run_assigned: a one-off the agent marks done during its run is still the run's, so its template
    stays the run's; one taken back as the run starts (moved to tomorrow: `recalled`) isn't, so the run reads the
    date's; a chat run takes a turn, not items."""
    clock(berlin(19, 12))  # Monday: no template's task falls today, so the date's is the first
    save(owner, 1, {"agent_id": sender.id, "time": "07:00", "days": WEEKDAYS})
    w = new(owner, "Weekend")["template"]["id"]
    save(owner, w, {"agent_id": sender.id, "time": "08:00", "days": WEEKEND})

    def inputs(agent) -> int:
        return agent.get(f"{API}/briefing/inputs").json()["briefing"]["template"]

    goal = briefing.run_now(conn, "Assistant", TIMEZONE, berlin(19, 12), template_id=w)
    run = start(orchestrator, sender.id, run_now=False)
    in_run = bearer(app, run["run_token"])
    clock(berlin(19, 12, 10))  # later than the run's start: done during it
    with db.write(conn):
        conn.execute("UPDATE inbox_item SET done_at = ? WHERE goal_id = ?", (inbox._iso(berlin(19, 12, 10)), goal["id"]))
    assert inputs(in_run) == w
    with db.write(conn):
        conn.execute("UPDATE agent_run SET trigger = 'chat' WHERE id = ?", (run["run_id"],))
    assert inputs(in_run) == 1  # a chat run's items are none
    finish(orchestrator, run["run_id"])

    clock(berlin(19, 13))
    goal = briefing.run_now(conn, "Assistant", TIMEZONE, berlin(19, 13), template_id=w)  # handed out at once: today, untimed
    with db.write(conn):  # then moved to tomorrow, behind the inbox's back: the run's start takes it back
        conn.execute("UPDATE goal SET period_start = '2026-10-20' WHERE id = ?", (goal["id"],))
    run = start(orchestrator, sender.id)  # Run now: due without the item
    taken = conn.execute("SELECT i.done_at, r.started_at FROM inbox_item i JOIN agent_run r ON r.id = ? WHERE i.goal_id = ?",
                         (run["run_id"], goal["id"])).fetchone()
    assert taken[0] == taken[1]  # taken back as the run started, by its own clock read
    assert inputs(bearer(app, run["run_token"])) == 1  # the date's
    finish(orchestrator, run["run_id"])


# --- new, rename, delete ---------------------------------------------------------------------------------------------------


def test_a_template_is_renamed_and_deleted_as_an_archive_its_task_ended_and_one_always_stays(owner, app, conn, clock, loams_clock):
    """A name is a live template's alone, case aside (409). Renamed: its name only, no version. Deleted: archived, so its
    versions and briefings keep pointing at it (and name it), its task ended from today's still to come, what was in
    flight for it gone (a trial waiting expires; a Send one now not done is deleted, its inbox item done), and its id
    never another's; the last one stays (409)."""
    [assistant] = made(owner, "Assistant")
    clock(berlin(21, 12))
    save(owner, 1, {"agent_id": assistant, "days": WEEKDAYS})
    new(owner, "Daily BRIEFING", status=409)
    w = new(owner, "Weekend")["template"]["id"]
    version = save(owner, w, {"agent_id": assistant, "time": "08:00", "days": WEEKEND})["version"]
    r = owner.patch(f"{UI}/briefing/templates/{w}", json={"name": " daily briefing "})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "name_taken")
    got = owner.patch(f"{UI}/briefing/templates/{w}", json={"name": "Saturday and Sunday"}).json()
    assert (got["template"], got["version"]) == ({"id": w, "name": "Saturday and Sunday"}, version)
    with db.write(conn):
        conn.execute("INSERT INTO briefing (date, agent_id, inputs_json, payload_json, html, text, status, created_at, config_id, template_id)"
                     " VALUES ('2026-10-18', ?, '{}', '{}', '', '', 'sent', 'x', ?, ?)", (assistant, version, w))

    clock(berlin(24, 7))  # Saturday 07:00: today's at 08:00 still to come
    assert owner.post(f"{UI}/briefing/run", params={"template": w}).status_code == 202
    [one_off] = [r[0] for r in conn.execute("SELECT id FROM goal WHERE title = ? AND recur_freq IS NULL", (briefing.TITLE,))]
    assert conn.execute("SELECT template_id FROM briefing_one_off WHERE goal_id = ?", (one_off,)).fetchone()[0] == w
    with db.write(conn):  # a later release words its notes otherwise; the delete finds it all the same
        conn.execute("UPDATE goal SET notes_md = ? WHERE id = ?", (briefing.TASK + "\nWrite the briefing of another template.\n", one_off))
    trial = owner.post(f"{UI}/briefing/trial", json=config(owner, w)["config"] | {"key": "closing_thought", "template": w}).json()
    assert owner.delete(f"{UI}/briefing/templates/{w}").json()["template"] == {"id": 1, "name": "Daily briefing"}
    assert conn.execute("SELECT status FROM briefing_trial WHERE id = ?", (trial["id"],)).fetchone()[0] == "expired"
    assert conn.execute("SELECT deleted_at IS NOT NULL FROM goal WHERE id = ?", (one_off,)).fetchone()[0] == 1
    assert sent_by(conn, berlin(27, 9)) == [("2026-10-22", 1), ("2026-10-23", 1), ("2026-10-26", 1), ("2026-10-27", 1)]  # none of its days
    assert conn.execute("SELECT COUNT(*) FROM inbox_item WHERE goal_id = ? AND done_at IS NULL", (one_off,)).fetchone()[0] == 0  # nor the one-off
    assert [t["name"] for t in config(owner)["templates"]] == ["Daily briefing"]
    config(owner, w, status=404)
    assert owner.put(f"{UI}/briefing/config", params={"template": w}, json=config(owner)["config"]).status_code == 404
    assert owner.get(f"{UI}/briefings").json()["briefings"][0]["template"] == "Saturday and Sunday"  # kept, by its name then
    assert conn.execute("SELECT archived_at IS NOT NULL FROM briefing_template WHERE id = ?", (w,)).fetchone()[0] == 1
    r = owner.delete(f"{UI}/briefing/templates/1")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "last_template")
    assert new(owner, "Saturday and Sunday")["template"]["id"] == w + 1  # its name free again, its id never


def test_a_template_deleted_after_todays_went_keeps_todays(owner, app, conn, clock, loams_clock):
    [assistant] = made(owner, "Assistant")
    clock(berlin(21, 12))
    save(owner, 1, {"agent_id": assistant, "days": WEEKDAYS})
    w = new(owner, "Weekend")["template"]["id"]
    save(owner, w, {"agent_id": assistant, "time": "08:00", "days": WEEKEND})
    clock(berlin(24, 9))
    owner.delete(f"{UI}/briefing/templates/{w}")
    assert [d for d, t in sent_by(conn, berlin(26, 9)) if t == w] == ["2026-10-24"]


# --- Try it and the run it may need ----------------------------------------------------------------------------------------


def test_a_trial_is_of_its_template_by_that_templates_agent_and_todays_briefing_keeps_its_agents_last_run(owner, app, conn, clock, loams_clock, mail):
    """Try it on Weekend's page is tried by Weekend's agent, and the trial says its template, so the page shows it under
    that template's section. The run a trial may not take is the one today's briefing needs: today's template's agent's."""
    clock(berlin(21, 12))
    assistant, writer = agent(app, owner, "Assistant"), agent(app, owner, "Writer")
    mailbox(owner, writer.id)
    save(owner, 1, {"agent_id": assistant.id, "days": WEEKDAYS})
    w = new(owner, "Weekend")["template"]["id"]
    page = save(owner, w, {"agent_id": writer.id, "days": WEEKEND})["config"]
    r = owner.post(f"{UI}/briefing/trial", json=page | {"key": "closing_thought", "template": w})
    assert r.status_code == 202, r.text
    assert (r.json()["template_id"], r.json()["agent"]) == (w, "Writer")
    assert owner.post(f"{UI}/briefing/trial", json=page | {"key": "closing_thought", "template": 99}).status_code == 404
    r = owner.post(f"{UI}/briefing/trial", json=config(owner)["config"] | {"key": "closing_thought"})  # one at a time, any template's
    assert r.status_code == 409 and r.json()["error"]["message"].startswith("Writer is still trying the closing line in Weekend: one trial at a time.")
    saturday = berlin(24, 6)  # today's at 07:00 still to come
    assert [briefing.still_to_come(conn, saturday, "Europe/Berlin", a.id) for a in (assistant, writer)] == [False, True]
    assert [briefing.still_to_come(conn, berlin(23, 6), "Europe/Berlin", a.id) for a in (assistant, writer)] == [True, False]


# --- the migration ---------------------------------------------------------------------------------------------------------


GOAL = ("INSERT INTO goal (id, title, horizon, period_start, recur_freq, recur_anchor, series_root_id, assignee_id, created_at, modified_at,"
        " deleted_at) VALUES (?, ?, 'day', '2026-10-01', ?, '2026-10-01', ?, ?, ?, 'x', ?)")


def test_migration_95_makes_the_one_configuration_the_first_template_with_its_versions_briefings_trial_and_task(tmp_path):
    """The owner's instance: one configuration with many versions, briefings with and without one, a trial, and its Daily
    briefing task. After it: the first template, with every one of them and that task (the oldest live recurring one
    assigned to an agent: not a deleted one, a one-off or another's segment), every row and id as it was, no version
    made again or edited, and ids never handed out again."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=94) == 94
        with db.write(c):
            c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (7, 'assistant', 1, 1, 'x', 'x')")
            c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (8, 'writer', 1, 1, 'x', 'x')")
            for gid, title, freq, root, who, at, gone in (
                    ("G" * 26, "Daily briefing", "daily", None, 7, "2026-09-01T05:00:00.000Z", "2026-09-30T05:00:00.000Z"),  # deleted
                    ("A" * 26, "Daily briefing", "daily", None, 7, "2026-10-01T05:00:00.000Z", None),  # the one
                    ("B" * 26, "Daily briefing", "weekdays", "A" * 26, 7, "2026-09-02T05:00:00.000Z", None),  # its later segment
                    ("C" * 26, "Daily briefing", None, None, 7, "2026-08-01T05:00:00.000Z", None),  # a Send one now
                    ("D" * 26, "Daily briefing", "daily", None, None, "2026-08-01T05:00:00.000Z", None),  # nobody's
                    ("E" * 26, "Daily briefing", "daily", None, 8, "2026-10-05T05:00:00.000Z", None)):  # another agent's, newer
                c.execute(GOAL, (gid, title, freq, root, who, at, gone))
            for n, made_at in enumerate(("2026-10-01T05:00:00.000Z", "2026-10-05T05:00:00.000Z", "2026-10-09T05:00:00.000Z"), 1):
                c.execute("INSERT INTO briefing_config (config_json, created_at, created_by) VALUES (?, ?, 0)",
                          (bc.default().model_dump_json(), made_at))
            c.execute("DELETE FROM briefing_config WHERE id = 3")  # the newest gone: its id never handed out again
            for config_id in (None, 2):
                c.execute("INSERT INTO briefing (date, agent_id, inputs_json, payload_json, html, text, status, created_at, config_id)"
                          " VALUES ('2026-10-10', 7, '{}', '{}', '', '', 'sent', 'x', ?)", (config_id,))
            c.execute("INSERT INTO briefing_trial (agent_id, date, config_json, status, created_at, expires_at) VALUES (7, 'd', '{}', 'done', 'x', 'x')")
        before = {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY id")] for t in ("briefing_config", "briefing", "briefing_trial", "goal")}

        assert db.migrate(c) >= 95
        assert [tuple(r) for r in c.execute("SELECT * FROM briefing_template")] == [(1, "Daily briefing", "A" * 26, "2026-10-01T05:00:00.000Z", None)]
        after = {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY id")] for t in before}
        assert [r[:len(before["goal"][0])] for r in after["goal"]] == before["goal"]  # nothing made again (132 adds columns after)
        for t in ("briefing_config", "briefing", "briefing_trial"):
            assert after[t] == [row + (1,) for row in before[t]], t  # each as it was, of the first template
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        bc.ensure(c)
        assert bc.current(c) == (2, bc.default())  # its current version, in schema 3 already: none made
        assert briefing.task_json(c, 1)["id"] == "A" * 26
        assert bc.save(c, bc.default()) == 4 and c.execute("SELECT template_id FROM briefing_config WHERE id = 4").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):  # one live name once, case aside
            c.execute("INSERT INTO briefing_template (name, created_at) VALUES ('daily BRIEFING', 'x')")


# The line the Send one now ended its one-off's notes with, as it was: written out, not briefing.ONE_OFF, so a later
# wording of that changes nothing here.
ONE_OFF_559 = "\nThis one is for template {id}: call `briefing_inputs` with `template` {id}, on every page.\n"


def test_migration_96_finds_the_send_one_now_one_offs_made_before_it_by_their_notes(tmp_path):
    """Send one now's one-offs made before `briefing_one_off`, each by the line its notes ended with (its line
    breaks \r\n too), so a template deleted later still finds its own (and only its own: template 1 never takes 12's); a
    task that names none, or a recurring one, is no one-off. Deleting template 2 then deletes its one-off still open, and
    no other."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=95) == 95
        today = date(2026, 10, 21)
        with db.write(c):
            c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (7, 'assistant', 1, 1, 'x', 'x')")
            for n in range(2, 13):
                c.execute("INSERT INTO briefing_template (name, created_at) VALUES (?, 'x')", (f"T{n}",))
            made = {}
            task = "Write and send today's daily briefing.\n\n1. Call `briefing_inputs`.\n"
            for key, notes, recur in (("two", 2, None), ("one", 1, None), ("twelve", 12, None), ("crlf", 3, None), ("plain", None, None),
                                      ("daily", 2, {"freq": "daily"})):
                text = task + (ONE_OFF_559.format(id=notes) if notes else "")
                data = {"title": briefing.TITLE, "horizon": "day", "date": today, "assignee_id": 7, "recur": recur,
                        "notes_md": text.replace("\n", "\r\n") if key == "crlf" else text}
                g = goals.create(c, data, agents.OWNER_ID, today)[0]
                made[key] = (recurrence.parse_id(g["id"]) or (g["id"],))[0]  # a series by its root
        assert c.execute("SELECT notes_md FROM goal WHERE id = ?", (made["crlf"],)).fetchone()[0].endswith("page.\r\n")
        db.migrate(c)
        assert dict(c.execute("SELECT goal_id, template_id FROM briefing_one_off").fetchall()) == {
            made["two"]: 2, made["one"]: 1, made["twelve"]: 12, made["crlf"]: 3}
        with db.write(c):
            briefing.end_task(c, 2, berlin(21, 12), TIMEZONE)
        assert {k for k, g in made.items() if c.execute("SELECT deleted_at FROM goal WHERE id = ?", (g,)).fetchone()[0]} == {"two"}


def test_a_fresh_instance_has_one_template_with_no_task_and_its_version_1(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        bc.ensure(c)
        bc.ensure(c)
        assert [(t["id"], t["name"], t["task_id"]) for t in bc.templates(c)] == [(1, "Daily briefing", None)]
        assert [tuple(r) for r in c.execute("SELECT id, template_id FROM briefing_config")] == [(1, 1)]
        assert briefing.template_for(c, date(2026, 10, 24)) == 1  # a day no task sends on: the first's


def test_setup_gives_the_first_template_its_task_once_and_reports_another_agents(owner, app, conn, settings):
    """scripts/briefing-task.sh (briefing.setup_task): the first template's task, attached to it; run for a second agent,
    no second task (a template has one), and the other agent's named as what this one lacks."""
    made(owner, "Assistant", "Writer")
    done, _ = briefing.setup_task(conn, "assistant", settings.timezone, public_url=settings.public_url)
    assert any("every day at 07:00" in d for d in done) and config(owner)["task"]["agent"] == "Assistant"
    done, lacks = briefing.setup_task(conn, "writer", settings.timezone, public_url=settings.public_url)
    assert done == [] and "The template Daily briefing's Daily briefing task is Assistant's: pick Writer in the Daily briefing's settings → Delivery" in lacks
    assert conn.execute("SELECT COUNT(*) FROM goal WHERE title = ? AND recur_freq IS NOT NULL", (briefing.TITLE,)).fetchone()[0] == 1
