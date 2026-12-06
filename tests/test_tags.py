import json
from contextlib import closing
from pathlib import Path

import pytest

from loam import db, goals, tags
from loam.agents import OWNER_ID as ME

VECTORS = json.loads((Path(__file__).parent / "tags_vectors.json").read_text())


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def add(conn, title, **extra):
    return goals.create(conn, {"title": title, "horizon": "day", "date": goals.date(2026, 10, 20), **extra}, ME)[0]


def tags_of(conn, goal_id):
    return tags.for_goals(conn, [goal_id])[goal_id]


@pytest.mark.parametrize("case", VECTORS["parse"], ids=lambda c: c["title"])
def test_parse_vectors(case):
    assert tags.parse(case["title"]) == case["tags"]


@pytest.mark.parametrize("case", VECTORS["strip"], ids=lambda c: f'{c["title"]}-{c["key"]}')
def test_strip_vectors(case):
    assert tags.strip_token(case["title"], case["key"]) == case["result"]


# --- service ---------------------------------------------------------------------------------


def test_case_insensitive_merge_shows_the_most_common_spelling(conn):
    for title in ["a #assistant", "b #assistant", "c #Assistant"]:
        add(conn, title)
    assert [(t["key"], t["display"], t["count"]) for t in tags.list_tags(conn)] == [("assistant", "assistant", 3)]
    for title in ["d #Assistant", "e #Assistant"]:
        add(conn, title)
    assert tags.list_tags(conn)[0]["display"] == "Assistant"


def test_a_tag_must_start_with_a_letter(conn):
    g = add(conn, "step #3 of #15 #ok")
    assert tags_of(conn, g["id"]) == ["ok"]
    with pytest.raises(goals.Invalid):
        goals.update(conn, g["id"], {"tags": ["3d"]}, ME)


def test_title_changes_recompute_name_tags(conn):
    g = add(conn, "write #a")
    goals.update(conn, g["id"], {"title": "write #b"}, ME)
    assert tags_of(conn, g["id"]) == ["b"]
    assert [t["key"] for t in tags.list_tags(conn)] == ["b"]  # an unused, unpinned tag goes away


def test_removing_a_name_tag_removes_its_token_from_the_title(conn):
    g = add(conn, "[Q014] Call mum #weekly")
    after = goals.update(conn, g["id"], {"tags": []}, ME)
    assert after["title"] == "[Q014] Call mum"
    assert tags_of(conn, g["id"]) == []


def test_explicit_tags_are_never_written_into_the_title(conn):
    g = add(conn, "Plan the offsite")
    after = goals.update(conn, g["id"], {"tags": ["work"]}, ME)
    assert after["title"] == "Plan the offsite"
    assert tags_of(conn, g["id"]) == ["work"]
    goals.update(conn, g["id"], {"tags": []}, ME)
    assert tags_of(conn, g["id"]) == []


def test_title_wins_for_a_tag_that_is_both(conn):
    g = add(conn, "Plan", tags=["work"])
    goals.update(conn, g["id"], {"title": "Plan #work"}, ME)
    goals.update(conn, g["id"], {"title": "Plan"}, ME)  # the title is the source of truth
    assert tags_of(conn, g["id"]) == []


def test_create_adds_tags_to_the_titles_own(conn):
    g = add(conn, "Call #mum", tags=["#work"])
    assert g["title"] == "Call #mum"
    assert sorted(tags_of(conn, g["id"])) == ["mum", "work"]


def test_title_edit_and_tag_list_in_one_patch(conn):
    g = add(conn, "Plan")
    after = goals.update(conn, g["id"], {"title": "Plan #trip", "tags": ["work"]}, ME)
    assert after["title"] == "Plan"  # #trip is not in the list, so it leaves the title
    assert tags_of(conn, g["id"]) == ["work"]


def test_pinned_tags_come_first_in_pinned_order(conn):
    for name in ["personal", "work"]:
        tags.create_tag(conn, name, pinned=True)
    g = add(conn, "x #alpha #work #personal")
    assert tags_of(conn, g["id"]) == ["personal", "work", "alpha"]


def test_pinning_assigns_a_free_badge(conn):
    first = tags.create_tag(conn, "work", pinned=True)
    second = tags.create_tag(conn, "health", pinned=True)
    assert (first["badge"], second["badge"]) == ("slate", "teal")
    assert second["sort"] > first["sort"]


def test_backfill_indexes_titles_written_before_tags(conn):
    conn.execute(
        "INSERT INTO goal (id, title, horizon, period_start, created_at, modified_at, created_by_id, modified_by_id)"
        " VALUES ('01J0000000000000000000000A', 'Old goal #legacy', 'day', '2026-10-20', 'x', 'x', 0, 0)"
    )
    conn.commit()
    assert tags.backfill(conn) == 1
    assert tags_of(conn, "01J0000000000000000000000A") == ["legacy"]
    assert tags.backfill(conn) == 0


def test_deleted_goals_do_not_count(conn):
    g = add(conn, "x #solo")
    goals.delete(conn, g["id"], ME)
    assert tags.list_tags(conn)[0]["count"] == 0


# --- HTTP ------------------------------------------------------------------------------------


def test_setup_pins_work_and_personal_with_badges(owner):
    listed = owner.get("/ui/api/tags").json()["tags"]
    assert [(t["display"], t["pinned"], t["badge"]) for t in listed] == [("work", True, "indigo"), ("personal", True, "teal")]


def test_tags_round_trip_through_the_api_and_filter(owner):
    body = {"title": "[Q014] Call mum #weekly", "horizon": "day", "date": "2026-10-20", "color": "#ecce32", "tags": ["work"]}
    created = owner.post("/ui/api/goals", json=body).json()
    assert (created["title"], created["color"], created["tags"]) == (body["title"], "#ecce32", ["work", "weekly"])
    owner.post("/ui/api/goals", json={"title": "Personal thing", "horizon": "day", "date": "2026-10-20", "tags": ["personal"]})
    window = {"horizon": "day", "from": "2026-10-20", "to": "2026-10-21"}
    assert [g["title"] for g in owner.get("/ui/api/goals", params={**window, "tag": "Work"}).json()["goals"]] == [body["title"]]
    both = owner.get("/ui/api/goals", params=[*window.items(), ("tag", "work"), ("tag", "personal")]).json()["goals"]
    assert len(both) == 2


def test_patch_tags_replaces_the_list(owner):
    g = owner.post("/ui/api/goals", json={"title": "Read #book", "horizon": "week", "date": "2026-10-20"}).json()
    after = owner.patch(f"/ui/api/goals/{g['id']}", json={"tags": ["personal"]}).json()
    assert (after["title"], after["tags"]) == ("Read", ["personal"])
    assert owner.patch(f"/ui/api/goals/{g['id']}", json={"tags": None}).status_code == 422
    assert owner.patch(f"/ui/api/goals/{g['id']}", json={"tags": ["#15"]}).status_code == 422


def test_pin_and_badge_a_tag(owner):
    created = owner.post("/ui/api/tags", json={"name": "#health", "pinned": True}).json()
    assert (created["display"], created["pinned"], created["badge"]) == ("health", True, "slate")
    patched = owner.patch(f"/ui/api/tags/{created['id']}", json={"badge": "olive", "sort": 0.5}).json()
    assert (patched["badge"], patched["sort"]) == ("olive", 0.5)
    assert [t["display"] for t in owner.get("/ui/api/tags").json()["tags"]][:1] == ["health"]
    assert owner.patch(f"/ui/api/tags/{created['id']}", json={"badge": "#ecce32"}).status_code == 422
    owner.patch(f"/ui/api/tags/{created['id']}", json={"pinned": False})
    assert "health" not in [t["display"] for t in owner.get("/ui/api/tags").json()["tags"]]  # unused once unpinned


def test_tags_need_a_session(client):
    assert client.get("/ui/api/tags").status_code == 401
    assert client.patch("/ui/api/tags/1", json={"pinned": True}).status_code == 401
