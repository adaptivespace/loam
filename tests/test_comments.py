from contextlib import closing
from datetime import date

import pytest

from loam import comments, db, goals, recurrence
from loam.http import ApiError
from loam.agents import OWNER_ID as ME

SCRIPT = 'Hi <script>alert(1)</script> <img src=x onerror="alert(2)"> **bold**'


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def test_thread_on_a_goal(owner):
    g = owner.post("/ui/api/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    first = owner.post(f"/ui/api/goals/{g['id']}/comments", json={"body_md": "Booked the room"})
    assert first.status_code == 201
    c = first.json()
    assert (c["author"], c["body_md"], c["edited_at"]) == ("me", "Booked the room", None)
    owner.post(f"/ui/api/goals/{g['id']}/comments", json={"body_md": SCRIPT})
    thread = owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"]
    assert [x["body_md"] for x in thread] == ["Booked the room", SCRIPT]  # stored verbatim; the SPA sanitises
    assert owner.get(f"/ui/api/goals/{g['id']}").json()["comment_count"] == 2

    edited = owner.patch(f"/ui/api/comments/{c['id']}", json={"body_md": "Booked room 4"}).json()
    assert (edited["body_md"], edited["edited_at"] is not None) == ("Booked room 4", True)
    assert owner.delete(f"/ui/api/comments/{c['id']}").status_code == 204
    assert owner.delete(f"/ui/api/comments/{c['id']}").status_code == 204  # a retry
    assert len(owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"]) == 1


def test_comments_on_an_occurrence(owner):
    occ = owner.post("/ui/api/goals", json={"title": "Standup", "horizon": "day", "date": "2026-10-20", "recur": {"freq": "daily"}}).json()
    nxt = f"recurrence:{occ['series_id']}:2026-10-21"
    assert owner.post(f"/ui/api/goals/{nxt}/comments", json={"body_md": "ran long"}).status_code == 201
    assert [c["body_md"] for c in owner.get(f"/ui/api/goals/{nxt}/comments").json()["comments"]] == ["ran long"]
    assert owner.get(f"/ui/api/goals/{occ['id']}/comments").json()["comments"] == []


def test_invalid_comments(owner):
    g = owner.post("/ui/api/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    assert owner.post(f"/ui/api/goals/{g['id']}/comments", json={"body_md": "   "}).status_code == 422
    assert owner.post(f"/ui/api/goals/{goals.new_ulid()}/comments", json={"body_md": "x"}).status_code == 404
    assert owner.patch(f"/ui/api/comments/{goals.new_ulid()}", json={"body_md": "x"}).status_code == 404


def test_a_client_supplied_id_makes_posting_idempotent(owner):
    g = owner.post("/ui/api/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    body = {"body_md": "once", "id": goals.new_ulid()}
    assert owner.post(f"/ui/api/goals/{g['id']}/comments", json=body).status_code == 201
    assert owner.post(f"/ui/api/goals/{g['id']}/comments", json=body).status_code == 200
    assert len(owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"]) == 1


def test_comments_need_a_session(client):
    assert client.get(f"/ui/api/goals/{goals.new_ulid()}/comments").status_code == 401


def test_an_agent_changes_only_its_own_comments(conn):
    g = goals.create(conn, {"title": "Plan", "horizon": "day", "date": date(2026, 10, 20)}, ME)[0]
    mine, _ = comments.add(conn, g["id"], "from me", ME)
    assistant = 7  # an agent's principal id
    assistants, _ = comments.add(conn, g["id"], "from assistant", assistant)
    assert comments.edit(conn, assistants["id"], "edited by assistant", assistant)["body_md"] == "edited by assistant"
    with pytest.raises(ApiError):
        comments.edit(conn, mine["id"], "hijack", assistant)
    with pytest.raises(ApiError):
        comments.remove(conn, mine["id"], assistant)
    with pytest.raises(ApiError):
        comments.edit(conn, assistants["id"], "hijack", 8)  # another agent
    comments.remove(conn, assistants["id"], ME)  # the owner can tidy up any comment


def test_a_thread_follows_its_goal(conn):
    g = goals.create(conn, {"title": "Water plants", "horizon": "day", "date": date(2026, 10, 20)}, ME)[0]
    comments.add(conn, g["id"], "before it repeated", ME)
    first = goals.update(conn, g["id"], {"recur": {"freq": "weekly"}}, ME)
    assert [c["body_md"] for c in comments.list_for(conn, first["id"])] == ["before it repeated"]

    nxt = recurrence.occurrence_id(g["id"], "2026-10-27")
    comments.add(conn, nxt, "on the 27th", ME)
    standalone = goals.move(conn, nxt, "week", date(2026, 10, 27), principal=ME)
    assert [c["body_md"] for c in comments.list_for(conn, standalone["id"])] == ["on the 27th"]
    goals.restore(conn, nxt, ME)  # undoing the detach brings the thread back
    assert [c["body_md"] for c in comments.list_for(conn, nxt)] == ["on the 27th"]


def test_purge_removes_orphaned_threads(conn):
    g = goals.create(conn, {"title": "gone", "horizon": "day", "date": date(2026, 10, 20)}, ME)[0]
    comments.add(conn, g["id"], "bye", ME)
    goals.delete(conn, g["id"], ME)
    conn.execute("UPDATE goal SET deleted_at = '2000-01-01T00:00:00.000Z'")
    conn.commit()
    goals.purge_deleted(conn)
    assert conn.execute("SELECT COUNT(*) FROM comment").fetchone()[0] == 0
