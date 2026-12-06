"""Assigning goals to agents: validation, who may assign, renames and deletes, recurring series, move and
plan again, and the `assignee` query an agent starts its run with."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from loam.http import get_today

GOALS, AGENTS, API = "/ui/api/goals", "/ui/api/agents", "/api/v1"
TODAY = date(2026, 10, 20)  # a Tuesday


@pytest.fixture(autouse=True)
def fixed_today(app):
    app.dependency_overrides[get_today] = lambda: TODAY


@pytest.fixture
def assistant(app, mint) -> TestClient:
    """An agent with read and write, as its token's client; .id is the agent's id."""
    made = mint("assistant")
    c = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {made['token']}"})
    c.id = made["agent_id"]
    return c


def agent(owner, name: str, *scopes: str) -> int:
    r = owner.post(AGENTS, json={"name": name, "scopes": list(scopes or ("read",))})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def goal(client, path: str = GOALS, **body) -> dict:
    r = client.post(path, json={"title": "Draft Q4 review", "horizon": "day", "date": "2026-10-20", **body})
    assert r.status_code == 201, r.text
    return r.json()


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def test_assign_by_name_any_case_or_by_id_and_hand_back(owner):
    assistant, briefing = agent(owner, "assistant"), agent(owner, "Briefing")
    g = goal(owner, assignee="ASSISTANT")
    assert (g["assignee"], g["assignee_id"]) == ("assistant", assistant)
    assert owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": briefing}).json()["assignee"] == "Briefing"
    assert owner.patch(f"{GOALS}/{g['id']}", json={"title": "Renamed"}).json()["assignee_id"] == briefing  # left alone
    handed = owner.patch(f"{GOALS}/{g['id']}", json={"assignee": None}).json()
    assert (handed["assignee"], handed["assignee_id"]) == (None, None)
    assert goal(owner)["assignee"] is None


@pytest.mark.parametrize("body", [
    {"assignee": "nobody"}, {"assignee_id": 999},       # unknown
    {"assignee": "me"}, {"assignee": " Me "}, {"assignee_id": 0},  # unassigned already means yours
    {"assignee": "assistant", "assignee_id": 1},             # one of the two
])
def test_unknown_agents_me_and_both_fields_are_422(owner, body):
    agent(owner, "assistant")
    g = goal(owner)
    assert error(owner.post(GOALS, json={"title": "x", "horizon": "day", "date": "2026-10-20", **body})) == (422, "invalid")
    assert error(owner.patch(f"{GOALS}/{g['id']}", json=body)) == (422, "invalid")
    assert owner.get(f"{GOALS}/{g['id']}").json()["assignee"] is None


def test_a_deleted_agent_cant_be_assigned_but_its_assignments_stay(owner):
    ghost = agent(owner, "ghost")
    g = goal(owner, assignee_id=ghost)
    assert owner.delete(f"{AGENTS}/{ghost}").status_code == 204
    shown = owner.get(f"{GOALS}/{g['id']}").json()
    assert (shown["assignee"], shown["assignee_id"]) == ("ghost (deleted)", ghost)
    assert error(owner.patch(f"{GOALS}/{g['id']}", json={"assignee": "ghost"})) == (422, "invalid")
    assert error(owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": ghost})) == (422, "invalid")
    # Its goals can still be found by id, not by a name that's free again.
    assert [x["id"] for x in owner.get(GOALS, params={"assignee_id": ghost}).json()["goals"]] == [g["id"]]
    assert error(owner.get(GOALS, params={"assignee": "ghost"})) == (422, "invalid")
    again = agent(owner, "ghost")  # a new agent with the name gets a new id and none of the old one's goals
    assert again != ghost and owner.get(GOALS, params={"assignee": "ghost"}).json()["goals"] == []


def test_a_rename_shows_the_new_name_at_once(owner):
    assistant = agent(owner, "assistant")
    g = goal(owner, assignee="assistant")
    assert owner.patch(f"{AGENTS}/{assistant}", json={"name": "Assistant Chief"}).status_code == 200
    assert owner.get(f"{GOALS}/{g['id']}").json()["assignee"] == "Assistant Chief"
    assert [x["id"] for x in owner.get(GOALS, params={"assignee": "assistant chief"}).json()["goals"]] == [g["id"]]


def test_an_agent_with_write_assigns_to_others_but_never_to_itself(owner, assistant, app, mint):
    briefing = agent(owner, "briefing")
    made = goal(assistant, f"{API}/goals", assignee="briefing")
    assert made["assignee_id"] == briefing and made["created_by"] == "assistant"
    for body in ({"assignee": "assistant"}, {"assignee": "ASSISTANT"}, {"assignee_id": assistant.id}):
        assert error(assistant.post(f"{API}/goals", json={"title": "x", "horizon": "day", "date": "2026-10-20", **body})) == (403, "delegation")
        assert error(assistant.patch(f"{API}/goals/{made['id']}", json=body)) == (403, "delegation")
    assert assistant.get(f"{API}/goals/{made['id']}").json()["assignee"] == "briefing"
    # You may assign to assistant; assistant hands it back by clearing it.
    mine = goal(owner, assignee="assistant")
    assert assistant.patch(f"{API}/goals/{mine['id']}", json={"assignee": None}).json()["assignee"] is None
    # Assigning is a write: a read-only agent can't.
    reader = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {mint('reader', 'read')['token']}"})
    assert error(reader.patch(f"{API}/goals/{mine['id']}", json={"assignee": "briefing"})) == (403, "scope")


def test_on_a_recurring_goal_the_assignee_is_series_wide(owner):
    assistant = agent(owner, "assistant")
    first = goal(owner, title="Standup", date="2026-10-19", recur={"freq": "daily"})
    series = first["series_id"]
    occ = f"recurrence:{series}:2026-10-21"
    assert owner.patch(f"{GOALS}/{occ}", json={"assignee": "assistant"}).status_code == 200
    window = owner.get(GOALS, params={"horizon": "day", "from": "2026-10-19", "to": "2026-10-26"}).json()["goals"]
    assert {g["assignee_id"] for g in window} == {assistant}
    # A "this and following" split makes a new segment; it carries the assignee along.
    owner.patch(f"{GOALS}/recurrence:{series}:2026-10-23", json={"title": "Standup (new room)", "apply": "following"})
    window = owner.get(GOALS, params={"horizon": "day", "from": "2026-10-19", "to": "2026-10-26"}).json()["goals"]
    assert {g["title"] for g in window} == {"Standup", "Standup (new room)"} and {g["assignee_id"] for g in window} == {assistant}
    # Handing back on one occurrence hands back the series.
    owner.patch(f"{GOALS}/{occ}", json={"assignee": None})
    window = owner.get(GOALS, params={"horizon": "day", "from": "2026-10-19", "to": "2026-10-26"}).json()["goals"]
    assert {g["assignee_id"] for g in window} == {None}


def test_a_moved_occurrence_keeps_it_plan_again_and_subgoals_dont_get_it(owner):
    assistant = agent(owner, "assistant")
    first = goal(owner, title="Weekly report", date="2026-10-19", recur={"freq": "weekly"}, assignee="assistant")
    detached = owner.post(f"{GOALS}/recurrence:{first['series_id']}:2026-10-26/move", json={"horizon": "week", "date": "2026-10-26"}).json()
    assert not detached["recurring"] and detached["assignee_id"] == assistant
    plain = goal(owner, title="Pack", assignee="assistant")
    step = goal(owner, title="Socks", horizon=None, date=None, parent_id=plain["id"])
    assert step["assignee"] is None
    copy = owner.post(f"{GOALS}/{plain['id']}/plan-again", json={"horizon": "day", "date": "2026-10-27"}).json()
    assert copy["copied_from"] == plain["id"] and copy["assignee"] is None
    moved = owner.post(f"{GOALS}/{plain['id']}/move", json={"horizon": "week", "date": "2026-10-26"}).json()
    assert moved["assignee_id"] == assistant


def test_an_agent_finds_its_open_goals_without_a_range(owner, assistant):
    """The run loop: GET /me, then GET /goals?assignee_id=<its id>&open=true&include=subtree."""
    agent(owner, "briefing")
    me = assistant.get(f"{API}/me").json()
    assert (me["id"], me["principal"]) == (assistant.id, "assistant")
    old = goal(owner, title="Old", date="2025-03-01", assignee="assistant")
    goal(owner, title="Done", assignee="assistant", done_date="2026-10-20")
    goal(owner, title="Briefing's", assignee="briefing")
    goal(owner, title="Unassigned")
    later = goal(owner, title="Q4 plan", horizon="quarter", date="2026-10-01", assignee="assistant")
    step = goal(owner, title="Draft", horizon=None, date=None, parent_id=later["id"])
    goal(owner, title="Standup", date="2026-09-01", recur={"freq": "daily"}, assignee="assistant")

    found = assistant.get(f"{API}/goals", params={"assignee_id": me["id"], "open": "true", "include": "subtree"}).json()["goals"]
    by_title = {g["title"]: g for g in found}
    assert sorted(by_title) == ["Draft", "Old", "Q4 plan", "Standup"]
    assert by_title["Standup"]["id"].endswith(":2026-10-20")  # once, as its current occurrence
    assert by_title["Draft"]["id"] == step["id"] and by_title["Draft"]["assignee"] is None  # a step, not assigned
    assert by_title["Old"]["id"] == old["id"]
    # By name too, and the same without include=subtree has no steps.
    plain = assistant.get(f"{API}/goals", params={"assignee": me["principal"], "open": "true"}).json()["goals"]
    assert sorted(g["title"] for g in plain) == ["Old", "Q4 plan", "Standup"]
    # After a rename the loop finds the same goals by id; the old name is nobody now.
    assert owner.patch(f"{AGENTS}/{assistant.id}", json={"name": "Assistant Chief"}).status_code == 200
    again = assistant.get(f"{API}/goals", params={"assignee_id": assistant.get(f"{API}/me").json()["id"], "open": "true"}).json()["goals"]
    assert sorted(g["title"] for g in again) == ["Old", "Q4 plan", "Standup"] and {g["assignee"] for g in again} == {"Assistant Chief"}
    assert error(assistant.get(f"{API}/goals", params={"assignee": "assistant"})) == (422, "invalid")


@pytest.mark.parametrize("params", [{"assignee": "nobody"}, {"assignee_id": 999}, {"assignee": "me"}, {"assignee_id": 0},
                                    {"assignee": "assistant", "assignee_id": 1}])
def test_an_unknown_agent_me_or_both_query_params_are_422(owner, params):
    agent(owner, "assistant")
    assert error(owner.get(GOALS, params={"open": "true", **params})) == (422, "invalid")


def test_a_name_is_always_a_name_even_digits(owner):
    """An agent called "42" is found by ?assignee=42, whatever agent has id 42; ids go in ?assignee_id=."""
    assistant = agent(owner, "assistant")
    forty_two = agent(owner, "42")
    g = goal(owner, assignee="42")
    assert g["assignee_id"] == forty_two
    assert [x["id"] for x in owner.get(GOALS, params={"assignee": "42"}).json()["goals"]] == [g["id"]]
    assert error(owner.get(GOALS, params={"assignee": str(assistant)})) == (422, "invalid")  # "1" is no agent's name
    assert [x["id"] for x in owner.get(GOALS, params={"assignee_id": forty_two}).json()["goals"]] == [g["id"]]


def test_with_a_range_assignee_filters_the_window(owner):
    assistant = agent(owner, "assistant")
    goal(owner, title="Hers", assignee="assistant")
    goal(owner, title="Mine")
    goal(owner, title="Hers next week", date="2026-10-27", assignee="assistant")
    goal(owner, title="Standup", date="2026-10-19", recur={"freq": "daily"}, assignee_id=assistant)
    window = owner.get(GOALS, params={"horizon": "day", "from": "2026-10-19", "to": "2026-10-22", "assignee": "Assistant"}).json()["goals"]
    assert sorted((g["title"], g["period_start"]) for g in window) == [
        ("Hers", "2026-10-20"), ("Standup", "2026-10-19"), ("Standup", "2026-10-20"), ("Standup", "2026-10-21")]
