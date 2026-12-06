from contextlib import closing
from datetime import date

import pytest

from loam import db, goals
from loam.agents import OWNER_ID as ME

TODAY = date(2026, 10, 20)


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def add(conn, title, horizon="day", d=TODAY, **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d if horizon not in (None, "life") else None, **extra}, ME)[0]


def titles(rows):
    return [r["title"] for r in rows]


def test_substring_any_case_in_every_period(conn):
    add(conn, "[Q014] Call mum", "day", date(2024, 1, 3))
    add(conn, "call the plumber", "month", date(2027, 5, 1))
    life = add(conn, "Calligraphy someday", "life")
    add(conn, "Call back about the visa", None, parent_id=life["id"])
    add(conn, "Unrelated")
    assert sorted(titles(goals.search(conn, "CALL", False, [], TODAY))) == sorted(
        ["[Q014] Call mum", "call the plumber", "Calligraphy someday", "Call back about the visa"])
    assert titles(goals.search(conn, "[q014]", False, [], TODAY)) == ["[Q014] Call mum"]


def test_open_goals_first_then_nearest_to_today(conn):
    add(conn, "plan far future", "day", date(2027, 6, 1))
    add(conn, "plan this week", "week", TODAY)
    add(conn, "plan yesterday", "day", date(2026, 10, 19))
    add(conn, "plan done today", "day", TODAY, done_date=TODAY)
    assert titles(goals.search(conn, "plan", False, [], TODAY)) == ["plan this week", "plan yesterday", "plan far future", "plan done today"]
    assert "plan done today" not in titles(goals.search(conn, "plan", True, [], TODAY))


def test_a_recurring_goal_appears_once_as_its_next_occurrence(conn):
    add(conn, "Standup", "day", date(2026, 9, 1), recur={"freq": "daily"})
    add(conn, "Old standup", "day", date(2025, 1, 6), recur={"freq": "weekly", "until": date(2025, 3, 1)})
    hits = goals.search(conn, "standup", False, [], TODAY)
    assert [(h["title"], h["period_start"]) for h in hits] == [("Standup", "2026-10-20"), ("Old standup", "2025-02-24")]


def test_tag_and_limit(conn):
    for i in range(5):
        add(conn, f"work item {i} #work")
    add(conn, "home #personal")
    assert len(goals.search(conn, None, False, ["work"], TODAY)) == 5
    assert len(goals.search(conn, None, False, ["work"], TODAY, limit=2)) == 2


def test_search_over_the_api(owner):
    owner.post("/ui/api/goals", json={"title": "Find me", "horizon": "quarter", "date": "2027-01-01"})
    owner.post("/ui/api/goals", json={"title": "Find me too", "horizon": "day", "date": "2026-10-20", "done_date": "2026-10-20"})
    found = owner.get("/ui/api/goals", params={"q": "find", "open": "true"}).json()["goals"]
    assert [(g["title"], g["horizon"], g["period_start"]) for g in found] == [("Find me", "quarter", "2027-01-01")]
    assert owner.get("/ui/api/goals").status_code == 422  # at least one filter
    window = {"horizon": "day", "from": "2026-10-20", "to": "2026-10-21"}
    assert owner.get("/ui/api/goals", params={**window, "open": "true"}).json()["goals"] == []
    assert len(owner.get("/ui/api/goals", params={**window, "q": "TOO"}).json()["goals"]) == 1
