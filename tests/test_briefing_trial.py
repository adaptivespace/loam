"""Try it (loam.briefing_trial): one section of the daily briefing, as the page has it (saved or not), written by
the agent the Daily briefing task is assigned to, from yesterday's inputs, through the same inputs and checks as a real
section, and shown in Settings. Nothing is kept as a briefing, sent or saved as a version; one trial at a time, each
expiring; only its own agent reads or answers it. The seeded day is test_briefing's: the clock is the morning after it."""

import json
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from conftest import PUBLIC_URL, cleared
from test_briefing import (API, DAY, NEXT_MORNING, UI, clock, doc_id, mail, mailbox, orchestrator, remote, rows,  # noqa: F401
                           seeded, start, subscription, todays)
from test_briefing_config import highlighted, notes_vault
from test_mcp import Agent, bearer
from loam import briefing, briefing_trial, db
from loam.integrations import store

TRIAL = f"{UI}/briefing/trial"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def agent(app, owner, name: str = "assistant", scopes: tuple[str, ...] = ("read", "reading", "write"), **more) -> Agent:
    made = owner.post(f"{UI}/agents", json={"name": name, "scopes": list(scopes), **more})
    assert made.status_code == 201, made.text
    a = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
    a.id = made.json()["id"]
    return a


@pytest.fixture
def writer(app, owner, mail) -> Agent:
    """The agent the Daily briefing task is assigned to: Read, Reading and Write, and a mailbox it could send from."""
    a = agent(app, owner)
    mailbox(owner, a.id)
    config = owner.get(f"{UI}/briefing/config").json()["config"]
    assert owner.put(f"{UI}/briefing/config", json=config | {"task": {"agent_id": a.id}}).status_code == 200
    return a


def page(owner) -> dict:
    """The configuration as the page has it."""
    return owner.get(f"{UI}/briefing/config").json()["config"]


def section(config: dict, key: str) -> dict:
    return next(s for s in config["sections"] if s["key"] == key)


def try_it(owner, config: dict, key: str, status: int = 202) -> dict:
    r = owner.post(TRIAL, json=config | {"key": key})
    assert r.status_code == status, r.text
    return r.json()


def versions(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM briefing_config").fetchone()[0]


def test_a_trial_writes_one_unsaved_section_from_yesterdays_inputs_and_leaves_no_briefing_mail_or_version(
        app, owner, writer, seeded, clock, conn, orchestrator, mail, settings):
    clock(NEXT_MORNING)  # the 22nd: yesterday is DAY
    config = page(owner)
    section(config, "day_summary")["prompt"] = "In one line, the first thing to do in @tasks."  # edited, not saved
    before = versions(conn)
    trial = try_it(owner, config, "day_summary")
    assert (trial["status"], trial["date"], trial["agent"], trial["key"], trial["text"]) == ("waiting", DAY, "assistant", "day_summary", None)
    assert trial["section"]["prompt"] == "In one line, the first thing to do in @tasks."  # what was tried, for the page to show
    assert trial["guidance"] == config["guidance"]  # and the voice it was tried in
    # The agent is told as with any work: a task of today's, assigned by you, naming the trial; its inbox makes it due.
    run = start(orchestrator, writer.id, run_now=False)
    bundle = json.dumps(bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").json())
    assert briefing_trial.TITLE in bundle and f"trial_id {trial['id']}" in bundle
    assert "Don't call `send_briefing` for this" in bundle  # the agent that tries is the one that sends: never a real mail
    in_run = bearer(app, run["run_token"])
    got = in_run.get(f"{API}/briefing/trials/{trial['id']}")
    assert got.status_code == 200, got.text
    inputs = got.json()
    # briefing_inputs' answer for yesterday, for that section alone: its unsaved prompt, and only the source it names
    assert inputs["date"] == DAY and inputs["briefing"]["version"] is None
    assert [(s["key"], s["prompt"], s["reads"], s["required"]) for s in inputs["briefing"]["sections"]] == [
        ("day_summary", "In one line, the first thing to do in @tasks.", ["tasks"], True)]
    assert "Pay rent" in [t["title"] for t in inputs["tasks"]] and inputs["emails"] == [] and inputs["events"] == []
    assert "highlights" not in inputs and "notes" not in inputs and "desk" not in inputs
    answered = in_run.post(f"{API}/briefing/trials/{trial['id']}", json={"sections": {"day_summary": "Pay **rent** first."}})
    assert answered.status_code == 200, answered.text
    assert answered.json() == {"id": trial["id"], "status": "done"}
    shown = owner.get(TRIAL).json()["trial"]
    assert (shown["status"], shown["text"], shown["run_id"]) == ("done", "Day summary\nPay **rent** first.", run["run_id"])
    # Nothing kept as a briefing, sent or saved; its task gone from the board and from the agent's inbox
    assert rows(settings) == [] and mail == [] and versions(conn) == before
    goal = conn.execute("SELECT id, deleted_at FROM goal WHERE title = ?", (briefing_trial.TITLE,)).fetchone()
    assert goal["deleted_at"] is not None
    assert conn.execute("SELECT COUNT(*) FROM inbox_item WHERE goal_id = ? AND done_at IS NULL", (goal["id"],)).fetchone()[0] == 0
    again = in_run.post(f"{API}/briefing/trials/{trial['id']}", json={"sections": {"day_summary": "Again."}})
    assert (again.status_code, again.json()["error"]["code"]) == (409, "trial_ended")  # once
    assert in_run.get(f"{API}/briefing/trials/{trial['id']}").status_code == 409


@pytest.mark.parametrize("key, answer, where", [
    ("day_summary", {"sections": {}}, "sections.day_summary: missing"),  # required: its sources hold something
    ("day_summary", {"sections": {"day_summary": "See https://evil.example/login now."}}, "sections.day_summary: no links"),
    ("day_summary", {"sections": {"day_summary": ["A list"]}}, "sections.day_summary: Prose: text"),
    ("day_summary", {"sections": {"closing_thought": "Not this one."}}, "sections.closing_thought: not a section"),
    ("reflection_questions", {"sections": {"reflection_questions": "Text, not lines"}}, "sections.reflection_questions: Questions: a list"),
    ("themes", {"sections": {}}, "themes: at least one theme"),
])
def test_an_answer_is_checked_as_a_sections_send_is_and_a_refusal_keeps_the_trial_waiting(app, owner, writer, seeded, clock, key, answer, where):
    clock(NEXT_MORNING)
    trial = try_it(owner, page(owner), key)
    r = writer.post(f"{API}/briefing/trials/{trial['id']}", json=answer)
    assert r.status_code == 422 and r.json()["error"]["message"].startswith(where), r.text
    assert owner.get(TRIAL).json()["trial"]["status"] == "waiting"  # fix it and call again


def test_a_theme_is_named_and_linked_by_loam_and_a_section_whose_sources_held_nothing_is_left_out(app, owner, writer, seeded, clock):
    clock(NEXT_MORNING)
    trial = try_it(owner, page(owner), "themes")
    theme = {"title": "Rates", "summary": "Central banks held.", "newsletter_ids": [doc_id(1)], "color": "#336699"}
    assert writer.post(f"{API}/briefing/trials/{trial['id']}", json={"themes": [theme]}).status_code == 200
    assert owner.get(TRIAL).json()["trial"]["text"] == (
        f"Key themes\n1. Rates\nCentral banks held.\nSource: The Letter ({PUBLIC_URL}/#/reader/{doc_id(1)})")
    # On your Desk reads @desk alone, which had nothing yesterday: not required, and no "nothing to brief" either
    trial = try_it(owner, page(owner), "on_your_desk")
    assert writer.get(f"{API}/briefing/trials/{trial['id']}").json()["briefing"]["sections"][0]["required"] is False
    assert writer.post(f"{API}/briefing/trials/{trial['id']}", json={}).status_code == 200
    assert owner.get(TRIAL).json()["trial"]["text"] == ""


def test_one_trial_at_a_time_each_expiring_and_its_task_gone_with_it(app, owner, writer, seeded, clock, conn):
    clock(NEXT_MORNING)
    first = try_it(owner, page(owner), "day_summary")
    r = owner.post(TRIAL, json=page(owner) | {"key": "closing_thought"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "trial_waiting")
    assert "assistant is still trying Day summary" in r.json()["error"]["message"]
    clock(NEXT_MORNING + briefing_trial.TTL)  # it never answered
    assert owner.get(TRIAL).json()["trial"]["status"] == "expired"
    goal = conn.execute("SELECT id, deleted_at FROM goal WHERE title = ?", (briefing_trial.TITLE,)).fetchone()
    assert goal["deleted_at"] is not None  # an agent that never got to it doesn't run for it later
    assert conn.execute("SELECT COUNT(*) FROM inbox_item WHERE goal_id = ? AND done_at IS NULL", (goal["id"],)).fetchone()[0] == 0
    late = writer.post(f"{API}/briefing/trials/{first['id']}", json={"sections": {"day_summary": "Late."}})
    assert (late.status_code, late.json()["error"]["code"]) == (409, "trial_ended") and "expired" in late.json()["error"]["message"]
    second = try_it(owner, page(owner), "closing_thought")  # now another may start; the newest only is kept
    assert second["id"] > first["id"]
    assert [r[0] for r in conn.execute("SELECT id FROM briefing_trial")] == [second["id"]]
    # The daily purge: an ended trial a day old goes
    assert writer.post(f"{API}/briefing/trials/{second['id']}", json={"sections": {"closing_thought": "Go gently."}}).status_code == 200
    briefing_trial.purge(conn, NEXT_MORNING + briefing_trial.TTL + briefing_trial.KEEP + timedelta(minutes=1))
    assert owner.get(TRIAL).json() == {"trial": None}


def test_only_its_own_agent_reads_or_answers_a_trial(app, owner, writer, seeded, clock):
    clock(NEXT_MORNING)
    trial = try_it(owner, page(owner), "day_summary")
    other = agent(app, owner, "other")
    assert other.get(f"{API}/briefing/trials/{trial['id']}").status_code == 404  # as one that doesn't exist
    assert other.post(f"{API}/briefing/trials/{trial['id']}", json={"sections": {"day_summary": "Mine now."}}).status_code == 404
    assert other.get(f"{API}/briefing/trials/{trial['id'] + 1}").status_code == 404
    assert owner.get(TRIAL).json()["trial"]["status"] == "waiting"
    # The agent's own access, as a run's: without Reading it reads nothing of it
    assert owner.patch(f"{UI}/agents/{writer.id}", json=cleared(owner, {"scopes": ["read", "write"]}, writer.id)).status_code == 200
    assert writer.get(f"{API}/briefing/trials/{trial['id']}").status_code == 403
    # No agent can start one: the Daily briefing's settings is yours alone
    assert writer.post(f"{API}/briefing/trial", json=page(owner) | {"key": "day_summary"}).status_code == 404


def test_a_trial_reads_only_what_its_agent_may_and_the_page_says_what_it_lacks(app, owner, settings, mail, clock):
    clock(NEXT_MORNING)
    home = notes_vault(settings, "Home", {"Ideas/New.md": "2026-10-21T08:00:00+00:00"})
    work = notes_vault(settings, "Work", {"Secret.md": "2026-10-21T09:00:00+00:00"})
    a = agent(app, owner, vault_grants=[{"vault_id": home, "level": "read"}])
    config = page(owner)
    config["sources"]["notes"] = {"on": True, "vaults": [home, work]}
    assert owner.put(f"{UI}/briefing/config", json=config | {"task": {"agent_id": a.id}}).status_code == 200
    trial = try_it(owner, page(owner), "in_your_notes")
    assert trial["lacks"] == ["assistant has no grant on the vault Work, so its note updates stay out"]
    got = a.get(f"{API}/briefing/trials/{trial['id']}").json()
    assert [n["path"] for n in got["notes"]] == ["Ideas/New.md"] and got["notes_total"] == 1  # Work's never named


@pytest.mark.parametrize("change, status, code", [
    ({"key": "todo"}, 422, "invalid"),  # Listed by loam: no AI, nothing to try
    ({"key": "nothing"}, 422, "invalid"),
    ({"guidance": "🧠" * 1_600}, 422, "invalid"),  # what it tells the agent, over the budget
])
def test_what_cant_be_tried_is_refused_and_no_task_is_made(app, owner, writer, conn, clock, change, status, code):
    clock(NEXT_MORNING)
    r = owner.post(TRIAL, json=page(owner) | {"key": "day_summary"} | change)
    assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text
    assert conn.execute("SELECT COUNT(*) FROM goal WHERE title = ?", (briefing_trial.TITLE,)).fetchone()[0] == 0


def ran(conn, agent_id: int, n: int, at: datetime) -> None:
    """`n` runs of the agent, ended, started at `at`: what its daily cap counts."""
    with db.write(conn):
        for _ in range(n):
            conn.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at) VALUES (?, 1, 'inbox', 'ok', ?, ?)",
                         (agent_id, store.now_iso(at), store.now_iso(at)))


@pytest.mark.parametrize("scopes, state, runs, why", [
    (("read", "reading"), "enabled", 0, "can't read what the briefing is written from or hand a section back"),
    (("read", "reading", "write"), "paused", 0, "is paused"),
    (("read", "reading", "write"), "enabled", 3, "has had its 3 runs today, its cap"),  # on loam's clock: its today
])
def test_an_agent_that_couldnt_try_it_is_refused_at_once(app, owner, conn, clock, scopes, state, runs, why):
    clock(NEXT_MORNING)
    r = owner.post(TRIAL, json=page(owner) | {"key": "day_summary"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "no_agent")  # none has the task yet
    a = agent(app, owner, scopes=scopes, max_runs_per_day=3)
    assert owner.put(f"{UI}/briefing/config", json=page(owner) | {"task": {"agent_id": a.id}}).status_code == 200
    assert owner.patch(f"{UI}/agents/{a.id}", json={"state": state}).status_code == 200
    ran(conn, a.id, runs, NEXT_MORNING - timedelta(hours=1))
    r = owner.post(TRIAL, json=page(owner) | {"key": "day_summary"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "cannot_try") and why in r.json()["error"]["message"], r.text
    assert conn.execute("SELECT COUNT(*) FROM briefing_trial").fetchone()[0] == 0


def test_a_trial_never_takes_the_run_todays_briefing_still_needs(app, owner, conn, clock):
    """With one run left under its cap and today's briefing still to come, a trial would leave the briefing
    none. Once today's has gone, the last run is the trial's to take."""
    clock(NEXT_MORNING)  # the task is made from tomorrow, the 23rd, at 07:00
    a = agent(app, owner, max_runs_per_day=3)
    assert owner.put(f"{UI}/briefing/config", json=page(owner) | {"task": {"agent_id": a.id, "time": "07:00"}}).status_code == 200
    morning = NEXT_MORNING + timedelta(days=1) - timedelta(hours=1)  # 06:00 on the 23rd: today's at 07:00 is still to come
    clock(morning)
    ran(conn, a.id, 2, morning - timedelta(hours=1))
    r = owner.post(TRIAL, json=page(owner) | {"key": "day_summary"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "cannot_try") and "today's briefing still needs it" in r.json()["error"]["message"], r.text
    clock(morning + timedelta(hours=2))  # 08:00: today's has gone
    try_it(owner, page(owner), "day_summary")


def test_an_answer_the_trial_outlived_while_it_was_written_is_409_and_keeps_nothing(app, owner, writer, seeded, clock, conn, monkeypatch, settings):
    clock(NEXT_MORNING)
    trial = try_it(owner, page(owner), "day_summary")
    checked = briefing.check_written

    def late(*args):  # the trial expires between the agent's call and its end: the conditional end refuses it
        checked(*args)
        with closing(db.connect(settings.db_path)) as other:
            briefing_trial.expire(other, NEXT_MORNING + briefing_trial.TTL)
    monkeypatch.setattr(briefing, "check_written", late)
    r = writer.post(f"{API}/briefing/trials/{trial['id']}", json={"sections": {"day_summary": "Pay rent first."}})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "trial_ended"), r.text
    assert (owner.get(TRIAL).json()["trial"]["status"], owner.get(TRIAL).json()["trial"]["text"]) == ("expired", None)


def test_the_daily_purge_expires_a_trial_nobody_watched_and_closes_its_task(app, owner, writer, clock, conn):
    """No page polls, no agent asks: the purge alone ends it, so the agent's open item doesn't run it later."""
    clock(NEXT_MORNING)
    trial = try_it(owner, page(owner), "closing_thought")
    goal = conn.execute("SELECT goal_id FROM briefing_trial WHERE id = ?", (trial["id"],)).fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM inbox_item WHERE goal_id = ? AND done_at IS NULL", (goal,)).fetchone()[0] == 1
    briefing_trial.purge(conn, NEXT_MORNING + briefing_trial.TTL)
    assert conn.execute("SELECT status FROM briefing_trial WHERE id = ?", (trial["id"],)).fetchone()[0] == "expired"
    assert conn.execute("SELECT COUNT(*) FROM inbox_item WHERE goal_id = ? AND done_at IS NULL", (goal,)).fetchone()[0] == 0
    assert conn.execute("SELECT deleted_at FROM goal WHERE id = ?", (goal,)).fetchone()[0] is not None


def test_a_pick_is_checked_against_the_shortlist_and_loam_writes_its_passage_and_link(app, owner, writer, clock, settings):
    clock(NEXT_MORNING)
    [hl] = highlighted(settings, 50, "Glaciers carve valleys.")
    trial = try_it(owner, page(owner), "highlight")
    got = writer.get(f"{API}/briefing/trials/{trial['id']}").json()
    assert [h["id"] for h in got["highlights"]] == [hl] and got["briefing"]["sections"][0]["kind"] == "pick"
    for wrong, where in (({"id": "01khigh999000000000000000"}, "highlight.id: not one of"), ({"id": hl, "theme": 0}, "highlight.theme: there are no themes")):
        r = writer.post(f"{API}/briefing/trials/{trial['id']}", json={"highlight": wrong})
        assert r.status_code == 422 and r.json()["error"]["message"].startswith(where), r.text
    assert writer.post(f"{API}/briefing/trials/{trial['id']}", json={"highlight": {"id": hl}}).status_code == 200
    text = owner.get(TRIAL).json()["trial"]["text"]
    assert text.startswith('Highlight of the day\n"Glaciers carve valleys."\n')
    assert f"Book 50 ({PUBLIC_URL}/#/reader/{doc_id(50)}?h={hl})" in text  # loam's link, never the agent's
