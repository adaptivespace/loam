"""Rituals and auto-done: plan a goal with steps again, independent copies, the history, and a
goal that completes itself when its last open child is ticked."""

from contextlib import closing
from datetime import date, timedelta

import pytest

from loam import db, goals, tags
from loam.agents import OWNER_ID as ME

D = date(2026, 10, 20)
NEXT = date(2026, 10, 27)


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def add(conn, title, horizon="week", d=D, **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d if horizon not in (None, "life") else None, **extra}, ME, D)[0]


def sub(conn, title, parent, **extra):
    return add(conn, title, None, parent_id=parent["id"], **extra)


def fresh(conn, g):
    return goals.find(conn, g["id"])


def done(conn, g, d=D):
    return goals.update(conn, g["id"], {"done_date": d}, ME, today=D)


def steps(conn, g):
    return [(k["title"], k["done_date"]) for k in goals.children(conn, g["id"], D)]


# --- plan again ------------------------------------------------------------------------------


def test_plan_again_copies_the_steps_unticked_and_keeps_title_notes_tags_and_color(conn):
    tags.create_tag(conn, "travel", pinned=True)
    packing = add(conn, "Packing list #travel", notes_md="Don't forget the charger", color="#278dea", tags=["holiday"])
    for t in ("Passport", "Charger", "Socks"):
        done(conn, sub(conn, t, packing))
    assert fresh(conn, packing)["done_date"] is not None  # auto-done: every step ticked

    copy, created = goals.plan_again(conn, packing["id"], "week", NEXT, ME, today=D)
    assert created
    assert (copy["title"], copy["notes_md"], copy["color"], copy["done_date"]) == ("Packing list #travel", "Don't forget the charger", "#278dea", None)
    assert (copy["horizon"], copy["period_start"], copy["copied_from"]) == ("week", "2026-10-26", packing["id"])
    assert sorted(tags.for_goals(conn, [copy["id"]])[copy["id"]]) == ["holiday", "travel"]
    assert steps(conn, copy) == [("Passport", None), ("Charger", None), ("Socks", None)]
    assert [k["copied_from"] for k in goals.children(conn, copy["id"], D)] == [k["id"] for k in goals.children(conn, packing["id"], D)]
    assert steps(conn, packing) == [("Passport", "2026-10-20"), ("Charger", "2026-10-20"), ("Socks", "2026-10-20")]  # the source is untouched


def test_every_copy_is_independent(conn):
    ritual = add(conn, "Weekly review")
    sub(conn, "Clear inbox", ritual)
    ahead = goals.plan_again(conn, ritual["id"], "week", NEXT, ME, today=D)[0]  # planned ahead before the edit
    later = goals.plan_again(conn, ritual["id"], "week", NEXT + timedelta(days=7), ME, today=D)[0]

    sub(conn, "Plan next week", later)  # a step added to one copy
    goals.update(conn, goals.children(conn, later["id"], D)[0]["id"], {"title": "Empty inbox"}, ME, today=D)
    assert steps(conn, ritual) == [("Clear inbox", None)]
    assert steps(conn, ahead) == [("Clear inbox", None)]
    assert steps(conn, later) == [("Empty inbox", None), ("Plan next week", None)]

    from_later = goals.plan_again(conn, later["id"], "week", NEXT + timedelta(days=14), ME, today=D)[0]  # the newest version carries on
    assert steps(conn, from_later) == [("Empty inbox", None), ("Plan next week", None)]
    assert from_later["copied_from"] == later["id"]


def test_plan_again_copies_the_whole_subtree_and_keeps_the_depth_cap(conn):
    top = add(conn, "Buy a computer")
    specs = sub(conn, "Get specs", top)
    card = sub(conn, "Video card", specs)
    sub(conn, "Compare VRAM", card)
    copy = goals.plan_again(conn, top["id"], "month", NEXT, ME, today=D)[0]
    assert [r["title"] for r in goals.subtree(conn, [copy["id"]], D)] == ["Get specs", "Video card", "Compare VRAM"]
    assert all(r["done_date"] is None for r in goals.subtree(conn, [copy["id"]], D))
    assert (copy["horizon"], copy["period_start"]) == ("month", "2026-10-01")


def test_dated_and_repeating_steps_are_planned_in_the_new_period(conn):
    trip = add(conn, "Trip", "month")
    add(conn, "Book the hotel", "day", D, parent_id=trip["id"])
    add(conn, "Pack", "day", D, parent_id=trip["id"], recur={"freq": "daily", "until": D + timedelta(days=2)})
    copy = goals.plan_again(conn, trip["id"], "month", date(2026, 12, 15), ME, today=D)[0]
    kids = goals.children(conn, copy["id"], D)
    assert [(k["title"], k["horizon"], k["period_start"], bool(k["recur_freq"])) for k in kids] == [
        ("Book the hotel", "day", "2026-12-01", False), ("Pack", "day", "2026-12-01", False),
    ]


def test_plan_again_an_occurrence_makes_a_plain_copy(conn):
    series = add(conn, "Stretch", "day", recur={"freq": "daily"})
    copy = goals.plan_again(conn, series["id"], "week", NEXT, ME, today=D)[0]
    assert (copy["title"], copy["recur_freq"], copy["horizon"], copy["copied_from"]) == ("Stretch", None, "week", series["id"])


def test_plan_again_is_idempotent_with_a_client_id(conn):
    g = add(conn, "Ritual")
    gid = goals.new_ulid()
    first, created = goals.plan_again(conn, g["id"], "week", NEXT, ME, new_id=gid, today=D)
    again, created_again = goals.plan_again(conn, g["id"], "week", NEXT, ME, new_id=gid, today=D)
    assert (first["id"], created, again["id"], created_again) == (gid, True, gid, False)


def test_history_lists_the_family_newest_first(conn, monkeypatch):
    # ids that sort against the order the copies were made in, as two made in one millisecond may, or a client's (its
    # clock); and all of them made in one millisecond, so that only the order loam made them in tells them apart
    copy_id = "01A{:023d}".format
    monkeypatch.setattr(goals, "now_iso", lambda: "2026-11-08T12:00:00.000Z")
    first = add(conn, "Packing list", d=date(2026, 3, 9))
    second = goals.plan_again(conn, first["id"], "week", date(2026, 6, 1), ME, new_id=copy_id(3), today=D)[0]
    third = goals.plan_again(conn, second["id"], "week", D, ME, new_id=copy_id(2), today=D)[0]
    side = goals.plan_again(conn, first["id"], "week", NEXT, ME, new_id=copy_id(1), today=D)[0]  # planned from the original, not the latest
    add(conn, "Packing list")  # same title, unrelated
    family = [g["id"] for g in goals.history(conn, second["id"])]
    assert family == [side["id"], third["id"], second["id"], first["id"]]
    goals.delete(conn, side["id"], ME)
    assert [g["id"] for g in goals.history(conn, third["id"])] == [third["id"], second["id"], first["id"]]


def test_search_puts_the_newest_copy_first(conn):
    old = add(conn, "Packing list", d=date(2026, 3, 9))
    done(conn, old, date(2026, 3, 10))
    newer = goals.plan_again(conn, old["id"], "week", date(2026, 6, 1), ME, today=D)[0]
    done(conn, newer, date(2026, 6, 2))
    hits = goals.search(conn, "packing", False, [], D)
    assert [h["id"] for h in hits] == [newer["id"], old["id"]]
    ahead = goals.plan_again(conn, newer["id"], "week", NEXT, ME, today=D)[0]
    assert [h["id"] for h in goals.search(conn, "packing", False, [], D)][0] == ahead["id"]  # open ones first, still


def test_search_puts_the_newest_of_copies_alike_first_by_when_loam_made_them(conn, monkeypatch):
    """Two copies in one week, open, of one title: the one made last comes first, whatever its id (a client names it with
    its clock). An agent's run takes the first runs.MAX_TASKS of these."""
    copy_id = "01A{:023d}".format
    old = add(conn, "Packing list", d=date(2026, 3, 9))
    monkeypatch.setattr(goals, "now_iso", lambda: "2026-11-08T12:00:00.000Z")
    earlier = goals.plan_again(conn, old["id"], "week", D, ME, new_id=copy_id(2), today=D)[0]
    monkeypatch.setattr(goals, "now_iso", lambda: "2026-11-08T12:00:00.001Z")
    later = goals.plan_again(conn, old["id"], "week", D, ME, new_id=copy_id(1), today=D)[0]
    assert [h["id"] for h in goals.search(conn, "packing", False, [], D)] == [later["id"], earlier["id"], old["id"]]


# --- auto-done -------------------------------------------------------------------------------


def test_ticking_the_last_open_child_marks_the_goal_done_and_unticking_reopens_it(conn):
    top = add(conn, "top")
    a, b = sub(conn, "a", top), sub(conn, "b", top)
    done(conn, a)
    assert fresh(conn, top)["done_date"] is None
    done(conn, b, date(2026, 10, 21))
    row = fresh(conn, top)
    assert (row["done_date"], row["done_auto"]) == ("2026-10-21", 1)  # dated like the step that completed it
    goals.update(conn, a["id"], {"done_date": None}, ME, today=D)
    assert (fresh(conn, top)["done_date"], fresh(conn, top)["done_auto"]) == (None, 0)


def test_auto_done_cascades_from_a_sub_step_to_the_top(conn):
    top = add(conn, "Buy a computer")
    specs = sub(conn, "Get specs", top)
    card = sub(conn, "Video card", specs)
    vram = sub(conn, "Compare VRAM", card)
    done(conn, vram)
    assert all(fresh(conn, g)["done_date"] for g in (card, specs, top))
    goals.update(conn, vram["id"], {"done_date": None}, ME, today=D)
    assert all(fresh(conn, g)["done_date"] is None for g in (card, specs, top))


def test_a_new_open_child_reopens_an_auto_done_goal(conn):
    top = add(conn, "top")
    done(conn, sub(conn, "a", top))
    assert fresh(conn, top)["done_date"]
    sub(conn, "b", top)
    assert fresh(conn, top)["done_date"] is None


def test_a_goal_done_by_hand_stays_done_when_a_child_reopens(conn):
    top = add(conn, "top")
    a = sub(conn, "a", top)
    done(conn, top)
    assert fresh(conn, a)["done_date"] is None  # children are left as they are
    done(conn, a)
    goals.update(conn, a["id"], {"done_date": None}, ME, today=D)
    assert (fresh(conn, top)["done_date"], fresh(conn, top)["done_auto"]) == ("2026-10-20", 0)
    sub(conn, "b", top)
    assert fresh(conn, top)["done_date"] == "2026-10-20"


def test_reopening_an_auto_done_goal_by_hand_makes_it_a_manual_state(conn):
    top = add(conn, "top")
    a = sub(conn, "a", top)
    done(conn, a)
    goals.update(conn, top["id"], {"done_date": None}, ME, today=D)  # "not yet": the steps stay ticked
    assert (fresh(conn, top)["done_date"], fresh(conn, a)["done_date"]) == (None, "2026-10-20")


def test_moving_a_child_in_or_out_settles_both_parents(conn):
    a, b = add(conn, "a"), add(conn, "b")
    x = sub(conn, "x", a)
    y = sub(conn, "y", b)
    done(conn, x)
    assert fresh(conn, a)["done_date"]
    goals.move(conn, y["id"], None, parent_id=a["id"], principal=ME, today=D)  # an open child joins a
    assert fresh(conn, a)["done_date"] is None
    done(conn, y)
    assert fresh(conn, a)["done_date"]
    assert fresh(conn, b)["done_date"] is None  # b has no children left: it stays as it was


def test_deleting_the_last_open_child_completes_the_parent_and_restore_reopens_it(conn):
    top = add(conn, "top")
    done(conn, sub(conn, "a", top))
    b = sub(conn, "b", top)
    assert fresh(conn, top)["done_date"] is None
    goals.delete(conn, b["id"], ME, today=D)
    assert fresh(conn, top)["done_date"]
    goals.restore(conn, b["id"], ME, today=D)
    assert fresh(conn, top)["done_date"] is None


def test_a_recurring_child_counts_when_its_occurrences_in_the_period_are_all_done(conn):
    week = add(conn, "Fitness week")
    run = add(conn, "Run", "day", D, parent_id=week["id"], recur={"freq": "daily", "until": D + timedelta(days=1)})
    goals.update(conn, run["id"], {"done_date": D}, ME, today=D)
    assert fresh(conn, week)["done_date"] is None
    goals.update(conn, f"recurrence:{run['_series']}:2026-10-21", {"done_date": D}, ME, today=D)
    assert fresh(conn, week)["done_date"]
    goals.update(conn, run["id"], {"done_date": None}, ME, today=D)
    assert fresh(conn, week)["done_date"] is None


# --- HTTP ------------------------------------------------------------------------------------


def test_plan_again_history_and_auto_done_over_the_api(owner):
    packing = owner.post("/ui/api/goals", json={"title": "Packing list", "horizon": "week", "date": "2026-10-20"}).json()
    items = [owner.post("/ui/api/goals", json={"title": t, "parent_id": packing["id"]}).json() for t in ("Passport", "Socks")]
    for it in items:
        owner.patch(f"/ui/api/goals/{it['id']}", json={"done_date": "2026-10-20"})
    assert owner.get(f"/ui/api/goals/{packing['id']}").json()["done_auto"] is True

    copy = owner.post(f"/ui/api/goals/{packing['id']}/plan-again", json={"horizon": "week", "date": "2026-10-27"})
    assert copy.status_code == 201, copy.text
    copy = copy.json()
    assert (copy["copied_from"], copy["done_date"], copy["period_start"]) == (packing["id"], None, "2026-10-26")
    kids = owner.get("/ui/api/goals", params={"parent_id": copy["id"]}).json()["goals"]
    assert [(k["title"], k["done_date"]) for k in kids] == [("Passport", None), ("Socks", None)]

    history = owner.get(f"/ui/api/goals/{packing['id']}/history").json()["goals"]
    assert [g["id"] for g in history] == [copy["id"], packing["id"]]

    owner.patch(f"/ui/api/goals/{kids[0]['id']}", json={"done_date": "2026-10-27"})
    owner.patch(f"/ui/api/goals/{kids[1]['id']}", json={"done_date": "2026-10-28"})
    assert owner.get(f"/ui/api/goals/{copy['id']}").json()["done_date"] == "2026-10-28"
    owner.patch(f"/ui/api/goals/{kids[1]['id']}", json={"done_date": None})
    assert owner.get(f"/ui/api/goals/{copy['id']}").json()["done_date"] is None
    assert owner.post(f"/ui/api/goals/{copy['id']}/plan-again", json={"horizon": "day"}).status_code == 422  # a day needs a date
    assert owner.post(f"/ui/api/goals/{goals.new_ulid()}/plan-again", json={"horizon": "life"}).status_code == 404
