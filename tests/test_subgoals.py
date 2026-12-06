from contextlib import closing
from datetime import date, timedelta

import pytest

from loam import db, goals, tags
from loam.errors import Invalid
from loam.agents import OWNER_ID as ME

D = date(2026, 10, 20)


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def add(conn, title, horizon="week", d=D, **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d if horizon not in (None, "life") else None, **extra}, ME)[0]


def sub(conn, title, parent, **extra):
    return add(conn, title, None, parent_id=parent["id"], **extra)


def fresh(conn, g):
    return conn.execute("SELECT * FROM goal WHERE id = ?", (g["id"],)).fetchone()


def window(conn, horizon, d=D):
    return [r["title"] for r in goals.list_window(conn, [horizon], d, d + timedelta(days=1))]


def test_three_levels_below_a_top_level_goal_and_no_deeper(conn):
    top = add(conn, "Buy a computer")
    specs = sub(conn, "Get specs", top)
    card = sub(conn, "Get specs on video card", specs)
    vram = sub(conn, "Compare VRAM options", card)
    with pytest.raises(Invalid, match="3 levels"):
        sub(conn, "too deep", vram)
    assert [r["title"] for r in goals.subtree(conn, [top["id"]])] == ["Get specs", "Get specs on video card", "Compare VRAM options"]


def test_moving_a_subtree_counts_its_own_height(conn):
    a, b = add(conn, "a"), add(conn, "b")
    b1 = sub(conn, "b1", b)
    sub(conn, "b2", b1)  # b has two levels below it
    a1 = sub(conn, "a1", a)
    with pytest.raises(Invalid, match="3 levels"):
        goals.move(conn, b["id"], None, parent_id=a1["id"], principal=ME)  # a1 (1) + b (1) + 2 below = 4
    goals.move(conn, b["id"], None, parent_id=a["id"], principal=ME)  # a (0) + 1 + 2 = 3
    assert fresh(conn, b)["parent_id"] == a["id"]


def test_a_goal_cannot_be_nested_under_itself_or_its_descendants(conn):
    top = add(conn, "top")
    child = sub(conn, "child", top)
    with pytest.raises(Invalid, match="itself"):
        goals.move(conn, top["id"], None, parent_id=child["id"], principal=ME)
    with pytest.raises(Invalid, match="itself"):
        goals.move(conn, top["id"], None, parent_id=top["id"], principal=ME)


def test_checklist_subgoals_live_only_under_their_parent(conn):
    top = add(conn, "top")
    item = sub(conn, "item", top)
    assert (item["horizon"], item["period_start"]) == (None, None)
    assert window(conn, "week") == ["top"]
    with pytest.raises(Invalid, match="horizon is required"):
        goals.create(conn, {"title": "floating", "horizon": None}, ME)


def test_children_keep_their_own_order(conn):
    top = add(conn, "top")
    a, b, c = (sub(conn, t, top) for t in "abc")
    goals.move(conn, c["id"], None, parent_id=top["id"], before_id=a["id"], principal=ME)
    goals.move(conn, a["id"], None, parent_id=top["id"], after_id=b["id"], principal=ME)
    assert [r["title"] for r in goals.children(conn, top["id"])] == ["c", "b", "a"]


def test_progress_counts_done_children(conn):
    top = add(conn, "top")
    kids = [sub(conn, t, top) for t in "abcd"]
    for k in kids[:2]:
        goals.update(conn, k["id"], {"done_date": D}, ME)
    assert goals.to_json(conn, fresh(conn, top))["progress"] == {"done": 2, "total": 4}
    assert goals.to_json(conn, fresh(conn, kids[0]))["progress"] == {"done": 0, "total": 0}


def test_a_new_subgoal_takes_its_parents_pinned_tags(conn):
    tags.create_tag(conn, "work", pinned=True)
    top = add(conn, "Ship it #work #later")
    item = sub(conn, "Write the notes", top)
    assert tags.for_goals(conn, [item["id"]])[item["id"]] == ["work"]  # pinned only, as an explicit tag
    assert fresh(conn, item)["title"] == "Write the notes"


def test_delete_orphans_children_and_restore_readopts_them(conn):
    parent = add(conn, "Plan the trip", "week")
    checklist = sub(conn, "Book flights", parent)
    cross = add(conn, "Call the hotel", "day", parent_id=parent["id"])
    goals.delete(conn, parent["id"], ME)

    item, call = fresh(conn, checklist), fresh(conn, cross)
    assert (item["parent_id"], item["horizon"], item["period_start"]) == (None, "week", "2026-10-19")  # takes the slot
    assert (call["parent_id"], call["horizon"], call["period_start"]) == (None, "day", "2026-10-20")  # just loses its parent
    assert window(conn, "week") == ["Book flights"]

    goals.restore(conn, parent["id"], ME)
    item, call = fresh(conn, checklist), fresh(conn, cross)
    assert (item["parent_id"], item["horizon"], item["period_start"]) == (parent["id"], None, None)
    assert (call["parent_id"], call["horizon"]) == (parent["id"], "day")
    assert window(conn, "week") == ["Plan the trip"]
    assert fresh(conn, parent)["restore_json"] is None


def test_restore_leaves_children_that_moved_on(conn):
    parent, other = add(conn, "parent"), add(conn, "other")
    kept, moved = sub(conn, "kept", parent), sub(conn, "moved", parent)
    goals.delete(conn, parent["id"], ME)
    goals.move(conn, moved["id"], None, parent_id=other["id"], principal=ME)
    goals.restore(conn, parent["id"], ME)
    assert (fresh(conn, kept)["parent_id"], fresh(conn, moved)["parent_id"]) == (parent["id"], other["id"])


def test_restoring_a_child_whose_parent_was_deleted_meanwhile_keeps_it_visible(conn):
    parent = add(conn, "parent", "month")
    item = sub(conn, "item", parent)
    goals.delete(conn, item["id"], ME)
    goals.delete(conn, parent["id"], ME)
    goals.restore(conn, item["id"], ME)
    row = fresh(conn, item)
    assert (row["parent_id"], row["horizon"], row["period_start"]) == (None, "month", "2026-10-01")


def test_checklist_grandchildren_of_a_deleted_checklist_goal_take_the_dated_ancestors_slot(conn):
    top = add(conn, "top", "life")
    mid = sub(conn, "mid", top)
    leaf = sub(conn, "leaf", mid)
    goals.delete(conn, mid["id"], ME)
    assert (fresh(conn, leaf)["horizon"], fresh(conn, leaf)["period_start"]) == ("life", None)


def test_indent_into_a_dated_goal_and_outdent_back_to_the_top(conn):
    above, goal = add(conn, "above", "day"), add(conn, "goal", "day")
    goals.move(conn, goal["id"], None, parent_id=above["id"], principal=ME)  # indent: becomes a checklist item
    assert (fresh(conn, goal)["horizon"], fresh(conn, goal)["parent_id"]) == (None, above["id"])
    goals.move(conn, goal["id"], "day", D, after_id=above["id"], parent_id=None, principal=ME)  # outdent
    assert (fresh(conn, goal)["horizon"], fresh(conn, goal)["parent_id"]) == ("day", None)
    assert window(conn, "day") == ["above", "goal"]
    with pytest.raises(Invalid, match="needs a parent"):
        goals.move(conn, goal["id"], None, parent_id=None, principal=ME)


def test_a_cross_horizon_child_reorders_in_its_column_and_keeps_its_parent(conn):
    year = add(conn, "52 blogposts", "year")
    a = add(conn, "a", "week")
    post = add(conn, "Write a blogpost", "week", parent_id=year["id"])
    goals.move(conn, post["id"], "week", D, before_id=a["id"], principal=ME)
    assert window(conn, "week") == ["Write a blogpost", "a"]
    assert fresh(conn, post)["parent_id"] == year["id"]


# --- HTTP ------------------------------------------------------------------------------------


def test_subtree_and_children_over_the_api(owner):
    top = owner.post("/ui/api/goals", json={"title": "Buy a computer", "horizon": "month", "date": "2026-10-01"}).json()
    specs = owner.post("/ui/api/goals", json={"title": "Get specs", "parent_id": top["id"]}).json()
    owner.post("/ui/api/goals", json={"title": "Video card", "parent_id": specs["id"]})
    week = owner.post("/ui/api/goals", json={"title": "Visit the shop", "horizon": "week", "date": "2026-10-20", "parent_id": top["id"]}).json()
    assert (week["parent"]["title"], week["parent"]["period_end"]) == ("Buy a computer", "2026-10-31")

    window = {"horizon": "month", "from": "2026-10-01", "to": "2026-11-01"}
    plain = owner.get("/ui/api/goals", params=window).json()["goals"]
    assert [g["title"] for g in plain] == ["Buy a computer"]
    assert plain[0]["progress"] == {"done": 0, "total": 2}
    full = owner.get("/ui/api/goals", params={**window, "include": "subtree"}).json()["goals"]
    assert {g["title"] for g in full} == {"Buy a computer", "Get specs", "Video card", "Visit the shop"}
    kids = owner.get("/ui/api/goals", params={"parent_id": top["id"]}).json()["goals"]
    assert [g["title"] for g in kids] == ["Get specs", "Visit the shop"]
    assert owner.get("/ui/api/goals", params={"parent_id": goals.new_ulid()}).status_code == 404


def test_move_api_nests_and_unnests(owner):
    a = owner.post("/ui/api/goals", json={"title": "a", "horizon": "day", "date": "2026-10-20"}).json()
    b = owner.post("/ui/api/goals", json={"title": "b", "horizon": "day", "date": "2026-10-20"}).json()
    nested = owner.post(f"/ui/api/goals/{b['id']}/move", json={"parent_id": a["id"], "horizon": None}).json()
    assert (nested["parent_id"], nested["horizon"], nested["period_start"]) == (a["id"], None, None)
    back = owner.post(f"/ui/api/goals/{b['id']}/move", json={"parent_id": None, "horizon": "day", "date": "2026-10-20"}).json()
    assert (back["parent_id"], back["horizon"]) == (None, "day")
    kept = owner.post(f"/ui/api/goals/{b['id']}/move", json={"date": "2026-10-21"}).json()  # horizon left out: kept
    assert (kept["horizon"], kept["period_start"]) == ("day", "2026-10-21")
    assert owner.post(f"/ui/api/goals/{b['id']}/move", json={"horizon": None}).status_code == 422


def test_patch_parent_id(owner):
    a = owner.post("/ui/api/goals", json={"title": "a", "horizon": "week", "date": "2026-10-20"}).json()
    b = owner.post("/ui/api/goals", json={"title": "b", "horizon": "week", "date": "2026-10-20"}).json()
    patched = owner.patch(f"/ui/api/goals/{b['id']}", json={"parent_id": a["id"], "title": "b!"}).json()
    assert (patched["parent_id"], patched["horizon"], patched["title"]) == (a["id"], "week", "b!")
    failed = owner.patch(f"/ui/api/goals/{a['id']}", json={"parent_id": b["id"], "title": "never"})
    assert failed.status_code == 422
    assert owner.get(f"/ui/api/goals/{a['id']}").json()["title"] == "a"  # nothing half-applied


def test_delete_and_restore_over_the_api(owner):
    top = owner.post("/ui/api/goals", json={"title": "top", "horizon": "week", "date": "2026-10-20"}).json()
    item = owner.post("/ui/api/goals", json={"title": "item", "parent_id": top["id"]}).json()
    owner.delete(f"/ui/api/goals/{top['id']}")
    orphan = owner.get(f"/ui/api/goals/{item['id']}").json()
    assert (orphan["parent_id"], orphan["horizon"], orphan["period_start"]) == (None, "week", "2026-10-19")
    owner.post(f"/ui/api/goals/{top['id']}/restore")
    assert owner.get(f"/ui/api/goals/{item['id']}").json()["parent_id"] == top["id"]
