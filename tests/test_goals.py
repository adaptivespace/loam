import sqlite3
import statistics
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

from loam import agents, db, goals
from loam.periods import HORIZONS, period_start, shift
from loam.agents import OWNER_ID as ME

PALETTE = ["#ecce32", "#df496d", "#92ce14", "#278dea", "#955be0", "#f2713a"]


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def add(conn, title, horizon="day", d=date(2026, 10, 20), **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d, **extra}, ME)[0]


def titles(conn, horizon="day", d=date(2026, 10, 20)):
    return [r["title"] for r in goals.list_window(conn, [horizon], d, d + timedelta(days=1))]


# --- service ---------------------------------------------------------------------------------


def test_migrations_are_idempotent(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert db.migrate(conn) == version


def test_hundred_inserts_at_one_position_keep_order(conn):
    first, last = add(conn, "first"), add(conn, "last")
    for i in range(100):
        g = add(conn, f"n{i}")
        goals.move(conn, g["id"], "day", date(2026, 10, 20), after_id=first["id"], principal=ME)
    assert titles(conn) == ["first", *[f"n{i}" for i in reversed(range(100))], "last"]


def test_insert_before(conn):
    a, b = add(conn, "a"), add(conn, "b")
    c = add(conn, "c")
    goals.move(conn, c["id"], "day", date(2026, 10, 20), before_id=a["id"], principal=ME)
    goals.move(conn, b["id"], "day", date(2026, 10, 20), before_id=a["id"], principal=ME)
    assert titles(conn) == ["c", "b", "a"]


def test_window_uses_overlap_semantics(conn):
    add(conn, "week of 19 Oct", "week", date(2026, 10, 25))
    add(conn, "october", "month", date(2026, 10, 31))
    add(conn, "november", "month", date(2026, 11, 1))
    add(conn, "someday", "life", None)
    window = goals.list_window(conn, [], date(2026, 10, 21), date(2026, 10, 22))
    assert {r["title"] for r in window} == {"week of 19 Oct", "october", "someday"}
    spanning = goals.list_window(conn, ["month"], date(2026, 10, 15), date(2026, 11, 2))
    assert [r["title"] for r in spanning] == ["october", "november"]


def test_writes_snap_to_period_start(conn):
    g = goals.to_json(conn, add(conn, "q", "quarter", date(2026, 11, 30)))
    assert (g["period_start"], g["period_end"]) == ("2026-10-01", "2026-12-31")


def test_moving_off_day_clears_times(conn):
    g = add(conn, "standup", start_time="09:30", end_time="09:45")
    assistant = agents.create(conn, {"name": "assistant", "description": "", "soul_md": "", "runtime": "claude-code", "model": "",
                                "can_read": 1, "can_write": 1, "can_calendar": 0, "builtin_tools_json": "[]"})["id"]
    moved = goals.move(conn, g["id"], "week", date(2026, 10, 20), principal=assistant)
    assert (moved["start_time"], moved["end_time"], moved["modified_by_id"]) == (None, None, assistant)
    assert goals.to_json(conn, moved)["modified_by"] == "assistant"


def test_soft_delete_restore_and_purge(conn):
    g = add(conn, "gone")
    goals.delete(conn, g["id"], ME)
    assert titles(conn) == []
    goals.restore(conn, g["id"], ME)
    assert titles(conn) == ["gone"]
    goals.delete(conn, g["id"], ME)
    assert goals.purge_deleted(conn) == 0
    conn.execute("UPDATE goal SET deleted_at = '2000-01-01T00:00:00.000Z'")
    assert goals.purge_deleted(conn) == 1


def test_window_query_p95_under_50ms_with_5000_goals(conn):
    rows = []
    for i in range(5000):
        h = HORIZONS[i % 5]  # life excluded so every row has a period
        d = period_start(h, date(2026, 1, 1) + timedelta(days=i % 730))
        rows.append((goals.new_ulid(), f"goal {i}", h, d.isoformat(), float(i)))
    with conn:
        conn.executemany(
            "INSERT INTO goal (id, title, horizon, period_start, sort_period, created_at, modified_at, created_by_id,"
            " modified_by_id) VALUES (?,?,?,?,?,'x','x',0,0)",
            rows,
        )
    for i, (h, freq) in enumerate([("day", "daily"), ("day", "weekly"), ("week", "weekly"), ("month", "monthly")] * 5):
        goals.create(conn, {"title": f"series {i} #work", "horizon": h, "date": date(2026, 1, 1), "recur": {"freq": freq}}, ME)
    # CPU time of this process, so a busy machine (other builds, browsers) can't fail the test. Timed the
    # way the board asks: every horizon for a week, as JSON (tags, parents, progress, occurrences).
    timings = []
    for week in range(60):
        start = shift("week", date(2026, 1, 5), week)
        t = time.process_time()
        goals.serialize(conn, goals.list_window(conn, [], start, start + timedelta(days=7)))
        timings.append(time.process_time() - t)
    assert statistics.quantiles(timings, n=20)[-1] < 0.05
    # The reason it's fast, checked deterministically: the window query is served by the period index.
    plan = " ".join(str(tuple(r)) for r in conn.execute("EXPLAIN QUERY PLAN SELECT * FROM goal WHERE deleted_at IS NULL"
                                                       " AND horizon = 'week' AND period_start >= '2026-01-05' AND period_start < '2026-01-12'"))
    assert "goal_window" in plan, plan


# --- HTTP ------------------------------------------------------------------------------------


def test_title_and_colors_round_trip_byte_exact(owner):
    for i, color in enumerate(PALETTE):
        title = ["[Q014] Call mum #weekly", "[CRM:abc-123] Coffee ☕ ", "  spaced  ", "naïve — “quotes”", "a\tb", "x" * 1000][i]
        created = owner.post("/ui/api/goals", json={"title": title, "horizon": "day", "date": "2026-10-20", "color": color})
        assert created.status_code == 201, created.text
        fetched = owner.get(f"/ui/api/goals/{created.json()['id']}").json()
        assert (fetched["title"], fetched["color"]) == (title, color)


def test_client_supplied_id_is_idempotent(owner):
    body = {"id": goals.new_ulid(), "title": "once", "horizon": "week", "date": "2026-10-22"}
    assert owner.post("/ui/api/goals", json=body).status_code == 201
    again = owner.post("/ui/api/goals", json=body)
    assert again.status_code == 200 and again.json()["period_start"] == "2026-10-19"
    assert len(owner.get("/ui/api/goals", params={"horizon": "week", "from": "2026-10-19", "to": "2026-10-26"}).json()["goals"]) == 1


def test_patch_move_delete_restore_flow(owner):
    g = owner.post("/ui/api/goals", json={"title": "plan", "horizon": "day", "date": "2026-10-20"}).json()
    assert g["created_by"] == "me"
    patched = owner.patch(f"/ui/api/goals/{g['id']}", json={"done_date": "2026-10-20", "start_time": "09:30"}).json()
    assert (patched["done_date"], patched["start_time"]) == ("2026-10-20", "09:30")
    moved = owner.post(f"/ui/api/goals/{g['id']}/move", json={"horizon": "month", "date": "2026-11-15"}).json()
    assert (moved["horizon"], moved["period_start"], moved["start_time"]) == ("month", "2026-11-01", None)
    assert owner.delete(f"/ui/api/goals/{g['id']}").status_code == 204
    assert owner.get(f"/ui/api/goals/{g['id']}").json()["error"]["code"] == "not_found"
    assert owner.post(f"/ui/api/goals/{g['id']}/restore").json()["title"] == "plan"


@pytest.mark.parametrize(
    "body",
    [
        {"title": "x", "horizon": "day", "date": "2026-10-20", "color": "#ECCE32"},
        {"title": "x", "horizon": "week", "date": "2026-10-20", "start_time": "09:00"},
        {"title": "x", "horizon": "day", "date": "2026-10-20", "start_time": "10:00", "end_time": "09:00"},
        {"title": "x", "horizon": "day"},
        {"title": "   ", "horizon": "day", "date": "2026-10-20"},
        {"title": "x", "horizon": "day", "date": "2026-10-20", "bogus": 1},
        {"title": "x", "horizon": "fortnight", "date": "2026-10-20"},
        {"title": "x", "horizon": "decade", "date": "2026-10-20"},
    ],
)
def test_invalid_creates_are_rejected(owner, body):
    r = owner.post("/ui/api/goals", json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid"


def test_window_requires_bounds(owner):
    assert owner.get("/ui/api/goals", params={"horizon": "day"}).status_code == 422
    assert owner.get("/ui/api/goals", params={"horizon": "life"}).status_code == 200


def test_invalid_patch_changes_nothing(owner):
    g = owner.post("/ui/api/goals", json={"title": "standup", "horizon": "day", "date": "2026-10-20", "start_time": "09:00"}).json()
    r = owner.patch(f"/ui/api/goals/{g['id']}", json={"horizon": "week", "start_time": "09:00"})
    assert r.status_code == 422
    after = owner.get(f"/ui/api/goals/{g['id']}").json()
    assert (after["horizon"], after["start_time"], after["modified_at"]) == ("day", "09:00", g["modified_at"])


def test_patch_relocates_and_edits_in_one_step(owner):
    g = owner.post("/ui/api/goals", json={"title": "a", "horizon": "day", "date": "2026-10-20", "start_time": "09:00"}).json()
    moved = owner.patch(f"/ui/api/goals/{g['id']}", json={"horizon": "week", "title": "b"}).json()
    assert (moved["horizon"], moved["period_start"], moved["start_time"], moved["title"]) == ("week", "2026-10-19", None, "b")


def test_patch_rejects_null_date(owner):
    g = owner.post("/ui/api/goals", json={"title": "a", "horizon": "day", "date": "2026-10-20"}).json()
    assert owner.patch(f"/ui/api/goals/{g['id']}", json={"date": None}).status_code == 422


def test_delete_is_idempotent(owner):
    g = owner.post("/ui/api/goals", json={"title": "a", "horizon": "day", "date": "2026-10-20"}).json()
    assert owner.delete(f"/ui/api/goals/{g['id']}").status_code == 204
    assert owner.delete(f"/ui/api/goals/{g['id']}").status_code == 204
    assert owner.delete(f"/ui/api/goals/{goals.new_ulid()}").status_code == 404


def test_decade_goals_become_life_goals_and_decade_is_gone(tmp_path):
    with closing(db.connect(str(tmp_path / "old.db"))) as c:
        old = "".join((Path(db.__file__).parent / "migrations" / f).read_text() for f in ("0001_goals.sql", "0002_auth.sql"))
        c.executescript(f"BEGIN; {old} PRAGMA user_version=2; COMMIT;")
        c.execute(
            "INSERT INTO goal (id, title, horizon, period_start, sort_period, created_at, modified_at, created_by, modified_by)"
            " VALUES ('01J0000000000000000000000A', '[Q014] Learn French #b2', 'decade', '2020-01-01', 1, 'x', 'x', 'me', 'me')"
        )
        c.commit()
        db.migrate(c)
        row = c.execute("SELECT title, horizon, period_start FROM goal").fetchone()
        assert tuple(row) == ("[Q014] Learn French #b2", "life", None)
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO goal (id, title, horizon, period_start, created_at, modified_at, created_by_id, modified_by_id)"
                      " VALUES ('x', 'y', 'decade', '2020-01-01', 'x', 'x', 0, 0)")
