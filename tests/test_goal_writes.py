"""A restricted agent or run changes no goal another agent reads unrestricted (ADR 0018): an edit, a subgoal, a
file, a goal moved under it, a delete or a restore are refused 403 delegation, as reaching that agent is
(tests/test_delegation.py), and nothing is written. Its comments are marked instead (tests/test_restricted_items.py)."""

import random

import pytest

from test_attachments import upload
from test_caldav import cal, remote  # noqa: F401  (fixtures)
from test_inbound import fake  # noqa: F401  (fixture)
from test_integrations import sync
from test_memory import conn, mention, scopes  # noqa: F401  (fixtures)
from test_mcp import API, goal, make, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from test_restricted_items import assigned_by_assistant, restricted
from loam import db, goals, inbox, recurrence

GOALS = "/ui/api/goals"
SECRET = "The Acme merger closes on Friday"


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def seen(owner, goal_id: str) -> tuple:
    """The goal as you see it, with its subgoals and files."""
    return (owner.get(f"{GOALS}/{goal_id}").json(), owner.get(GOALS, params={"parent_id": goal_id}).json(),
            owner.get(f"{GOALS}/{goal_id}/attachments").json())


def say(owner, goal_id: str, body: str) -> None:
    assert owner.post(f"{GOALS}/{goal_id}/comments", json={"body_md": body}).status_code == 201


def bens(owner, make):
    """Restricted assistant, ben who reads only his own goals, and a goal you assigned him: (assistant, ben, goal)."""
    assistant, ben = make("assistant", "read", "write", "calendar"), make("ben", "assigned", "write")
    return assistant, ben, goal(owner, title="Plans", notes_md="Venue: the castle", assignee_id=ben.id)


def _restore(owner, assistant, g):
    step = goal(owner, title="Call the castle", horizon=None, parent_id=g["id"])
    assert owner.delete(f"{GOALS}/{step['id']}").status_code == 204
    return assistant.post(f"{API}/goals/{step['id']}/restore")


def _unattach(owner, assistant, g):
    file = upload(owner, g["id"]).json()
    return assistant.delete(f"{API}/attachments/{file['id']}")


WRITES = {
    "notes": lambda owner, assistant, g: assistant.patch(f"{API}/goals/{g['id']}", json={"notes_md": SECRET}),
    "date": lambda owner, assistant, g: assistant.patch(f"{API}/goals/{g['id']}", json={"date": "2026-10-21"}),
    "subgoal": lambda owner, assistant, g: assistant.post(f"{API}/goals", json={"title": SECRET, "parent_id": g["id"]}),
    "attachment": lambda owner, assistant, g: upload(assistant, g["id"], path=API),
    "moved under it": lambda owner, assistant, g: assistant.post(
        f"{API}/goals/{assistant.post(f'{API}/goals', json={'title': SECRET, 'horizon': 'day', 'date': '2026-10-20'}).json()['id']}/move",
        json={"parent_id": g["id"], "horizon": None}),
    "deleted": lambda owner, assistant, g: assistant.delete(f"{API}/goals/{g['id']}"),
    "restored": _restore,
    "attachment deleted": _unattach,
    "time-block": lambda owner, assistant, g: assistant.post(f"{API}/goals/{g['id']}/block"),
}


@pytest.mark.parametrize("write", WRITES)
def test_a_restricted_agent_changes_nothing_in_an_unrestricted_agents_goal(owner, make, write):
    assistant, ben, g = bens(owner, make)
    before = seen(owner, g["id"])
    r = WRITES[write](owner, assistant, g)
    assert error(r) == (403, "delegation"), r.text
    assert r.json()["error"]["message"] == ("assistant read all goals, so it can change a goal only if every agent that reads it"
                                            " reads restricted data too, and ben reads this goal but doesn't: ask your owner to"
                                            " make this change")
    if write == "attachment deleted":  # you added it first
        assert len(seen(owner, g["id"])[2]["attachments"]) == 1
    else:  # a restored step would show again
        assert seen(owner, g["id"]) == before
    assert SECRET not in str(ben.get(f"{API}/goals", params={"open": True, "include": "subtree"}).json())


def test_a_goal_an_unrestricted_agent_was_mentioned_on_is_refused_too_and_over_mcp(owner, make):
    assistant, ben = make("assistant", "read", "write"), make("ben", "assigned", "write")
    g = goal(owner, title="Offsite", notes_md="@ben have a look")
    before = seen(owner, g["id"])
    assert error(assistant.patch(f"{API}/goals/{g['id']}", json={"notes_md": SECRET})) == (403, "delegation")
    failed, refused = assistant.tool("update_goal", goal_id=g["id"], title=SECRET)
    assert failed and refused["error"]["code"] == "delegation"
    assert seen(owner, g["id"]) == before


def test_the_review_probe_edits_notes_ben_then_reads_unrestricted(owner, app, make, orchestrator, conn):
    """The probe: assistant's private text in the notes of ben's goal, read by ben's run unrestricted. Refused now."""
    assistant, ben, g = bens(owner, make)
    make("carl", "write")
    assert error(assistant.patch(f"{API}/goals/{g['id']}", json={"notes_md": SECRET})) == (403, "delegation")
    run = run_as(app, owner, orchestrator, ben)
    assert run.get(f"{API}/goals/{g['id']}").json()["notes_md"] == "Venue: the castle"
    assert restricted(conn, run) == 0 and mention(run, "carl").status_code == 201


def test_the_review_probe_adds_a_subgoal_ben_then_reads_unrestricted(owner, app, make, orchestrator, conn):
    assistant, ben, g = bens(owner, make)
    assert error(assistant.post(f"{API}/goals", json={"title": SECRET, "parent_id": g["id"]})) == (403, "delegation")
    run = run_as(app, owner, orchestrator, ben)
    assert run.get(f"{API}/goals", params={"parent_id": g["id"]}).json()["goals"] == []
    assert restricted(conn, run) == 0


def test_a_restored_goal_takes_back_only_the_orphans_nobody_changed_since(owner, app, make, orchestrator, conn):
    """The review's probe: you delete ben's goal, which orphans its steps; out of his reach, assistant may write into one.
    Ben restoring his goal takes back only the steps unchanged since the delete, so assistant's stays top-level, out of his
    reach, as does one she attached a file to."""
    assistant, ben, g = bens(owner, make)
    make("carl", "write")
    noted, filed, kept = (goal(owner, title=t, horizon=None, parent_id=g["id"]) for t in ("Call the castle", "Menu", "Music"))
    assert owner.delete(f"{GOALS}/{g['id']}").status_code == 204
    assert assistant.patch(f"{API}/goals/{noted['id']}", json={"notes_md": SECRET}).status_code == 200
    assert upload(assistant, filed["id"], path=API).status_code == 201
    assert ben.post(f"{API}/goals/{g['id']}/restore").status_code == 200
    run = run_as(app, owner, orchestrator, ben)
    assert [s["id"] for s in run.get(f"{API}/goals", params={"parent_id": g["id"]}).json()["goals"]] == [kept["id"]]
    assert run.get(f"{API}/goals/{noted['id']}").status_code == 404
    assert restricted(conn, run) == 0 and mention(run, "carl").status_code == 201


def test_a_restored_goal_leaves_a_split_series_changed_through_its_root_top_level(owner, app, make, orchestrator, conn):
    """The review's probe: a later segment of a series under ben's goal is a row of its own, but its occurrences'
    exceptions are keyed by the series' root. Assistant's override in its range keeps both segments top-level."""
    assistant, ben, p = bens(owner, make)
    x = goal(owner, title="Standup", parent_id=p["id"], recur={"freq": "daily"})
    root = x["series_id"]
    assert owner.patch(f"{GOALS}/recurrence:{root}:2026-10-23", json={"title": "Later", "apply": "following"}).status_code == 200
    seg = conn.execute("SELECT id FROM goal WHERE series_root_id = ?", (root,)).fetchone()[0]
    assert owner.delete(f"{GOALS}/{p['id']}").status_code == 204
    assert assistant.patch(f"{API}/goals/recurrence:{root}:2026-10-25", json={"title": SECRET}).status_code == 200
    assert ben.post(f"{API}/goals/{p['id']}/restore").status_code == 200
    assert [r[0] for r in conn.execute("SELECT parent_id FROM goal WHERE id IN (?, ?)", (root, seg))] == [None, None]
    run = run_as(app, owner, orchestrator, ben)
    assert run.get(f"{API}/goals/recurrence:{root}:2026-10-25").status_code == 404
    assert restricted(conn, run) == 0


def test_moving_a_linked_event_doesnt_retime_bens_goal(owner, make, cal, remote):
    """The review's probe: the event of ben's time-blocked goal sets its time (mirror_links), so assistant changing that event
    is refused as changing the goal is, before the calendar has it."""
    owner.patch(f"/ui/api/integrations/{cal['id']}/sources/{cal['source']['id']}", json={"time_block": True})
    assistant, ben = make("assistant", "read", "write", "calendar"), make("ben", "assigned", "write")
    g = goal(owner, title="Prep", horizon="day", date="2026-10-21", start_time="09:00", assignee_id=ben.id)
    block = owner.post(f"{GOALS}/{g['id']}/block")
    assert block.status_code == 201, block.text
    r = assistant.patch(f"{API}/events/{block.json()['id']}", json={"start": "2026-10-23T11:17:00+02:00"})
    assert error(r) == (403, "delegation"), r.text
    after = ben.get(f"{API}/goals/{g['id']}").json()
    assert (after["period_start"], after["start_time"]) == ("2026-10-21", "09:00")
    failed, refused = assistant.tool("update_event", event_id=block.json()["id"], start="2026-10-23T11:17:00+02:00")
    assert failed and refused["error"]["code"] == "delegation"


def test_retiming_her_goal_doesnt_move_bens_goal_linked_to_the_same_event(owner, app, make, cal, remote):
    """The review's probe: you link the event assistant time-blocked for her goal to ben's goal too. Her retiming her goal
    would move the event, and the next sync ben's goal with it (mirror_links): refused before the calendar has it. A
    rename moves nothing, so it passes."""
    owner.patch(f"/ui/api/integrations/{cal['id']}/sources/{cal['source']['id']}", json={"time_block": True})
    assistant, ben = make("assistant", "read", "write", "calendar"), make("ben", "assigned", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Mine", "horizon": "day", "date": "2026-10-21", "start_time": "09:00"}).json()
    block = assistant.post(f"{API}/goals/{mine['id']}/block")
    assert block.status_code == 201, block.text
    his = goal(owner, title="Ben's", horizon="day", date="2026-10-21", start_time="09:00", assignee_id=ben.id)
    assert owner.post(f"/ui/api/events/{block.json()['id']}/links", json={"goal_id": his["id"]}).status_code == 201
    r = assistant.patch(f"{API}/goals/{mine['id']}", json={"date": "2026-10-23", "start_time": "11:17"})
    assert error(r) == (403, "delegation"), r.text
    assert assistant.patch(f"{API}/goals/{mine['id']}", json={"title": "Mine, renamed"}).status_code == 200
    sync(app, cal["id"])
    after = ben.get(f"{API}/goals/{his['id']}").json()
    assert (after["period_start"], after["start_time"]) == ("2026-10-21", "09:00")


def test_what_only_restricted_agents_or_nobody_read_you_and_unrestricted_agents_change_as_before(owner, make):
    assistant, ben, g = bens(owner, make)
    peer = make("peer", "read", "write")
    for target in (goal(owner, title="Yours"), goal(owner, title="Peer's", assignee_id=peer.id),
                   assistant.post(f"{API}/goals", json={"title": "Assistant's", "horizon": "day", "date": "2026-10-20"}).json()):
        assert assistant.patch(f"{API}/goals/{target['id']}", json={"notes_md": SECRET}).status_code == 200
        assert assistant.post(f"{API}/goals", json={"title": "Step", "parent_id": target["id"]}).status_code == 201
        assert upload(assistant, target["id"], path=API).status_code == 201
    assert owner.patch(f"{GOALS}/{g['id']}", json={"notes_md": "Yours: anything"}).status_code == 200
    assert ben.patch(f"{API}/goals/{g['id']}", json={"notes_md": "His own"}).status_code == 200
    assert ben.post(f"{API}/goals", json={"title": "His step", "parent_id": g["id"]}).status_code == 201
    scopes(owner, ben, "read", "write")  # restricted now, so assistant may write into his goals
    assert assistant.patch(f"{API}/goals/{g['id']}", json={"notes_md": SECRET}).status_code == 200


def test_a_run_restricted_by_what_was_passed_to_it_is_refused_too(owner, app, make, orchestrator, conn):
    """Max reads only his own goals, but assistant's restricted goal is in his reach (agents.passed): his run is restricted,
    so it can't write into a goal of his that ben, unrestricted, was mentioned on. Without that goal, it can."""
    max_, _, passed = assigned_by_assistant(owner, make)
    scopes(owner, max_, "assigned", "write")
    offsite = goal(owner, title="Offsite", assignee_id=max_.id)
    say(owner, offsite["id"], "@ben have a look")
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0  # it read nothing yet (ADR 0066: a run is at what it actually read)
    assert run.get(f"{API}/goals/{passed['id']}").status_code == 200  # goal text assistant led into its reach
    assert restricted(conn, run) == 1
    assert error(run.patch(f"{API}/goals/{offsite['id']}", json={"notes_md": SECRET})) == (403, "delegation")
    assert owner.get(f"{GOALS}/{offsite['id']}").json()["notes_md"] == ""
    assert run.patch(f"{API}/goals/{passed['id']}", json={"notes_md": "Noted"}).status_code == 200  # only restricted assistant reads it


def test_readers_is_reach_turned_round(owner, make, conn):
    """goals.readers, which a write asks, agrees with goals.reach, which a read asks, for every goal and occurrence."""
    a, b, c, d = (make(n, "assigned", "write") for n in ("ann", "bob", "cid", "dan"))
    top = goal(owner, title="Top", assignee_id=a.id)
    step = goal(owner, title="Step", horizon=None, parent_id=top["id"])
    goal(owner, title="Deeper", horizon=None, parent_id=step["id"])
    gone = goal(owner, title="Gone", horizon=None, parent_id=top["id"])
    goal(owner, title="Under the gone one", horizon=None, parent_id=gone["id"])
    owner.delete(f"{GOALS}/{gone['id']}")
    own = b.post(f"{API}/goals", json={"title": "Bob's", "horizon": "day", "date": "2026-10-20"}).json()
    say(owner, own["id"], "@dan have a look")
    series = goal(owner, title="Standup", assignee_id=c.id, recur={"freq": "daily"})
    split = c.patch(f"{API}/goals/recurrence:{series['series_id']}:2026-10-23", json={"title": "Standup, later", "apply": "following"})
    assert split.status_code == 200, split.text
    say(owner, f"recurrence:{series['series_id']}:2026-10-21", "@ann join us")
    goal(owner, title="Ask @bob", notes_md="@dan too")
    goal(owner, title="Nobody's")
    board, later = goal(owner, title="Board prep"), goal(owner, title="Linked after the mention")
    at = "2026-10-20T08:00:00.000Z"
    with db.write(conn):  # an event linked to board, mentioning ann, then linked to `later` too (shares only board)
        conn.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (99, 'fake', 'cal', 'read_write', ?, ?)",
                     (at, at))
        conn.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (99, 99, 'r', 'cal')")
        conn.execute("INSERT INTO item (id, source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (99, 99, 'k', 'event', 'Board', 'h', ?)",
                     (at,))
        conn.executemany("INSERT INTO item_goal_link (source_id, remote_key, goal_id, created_at) VALUES (99, 'k', ?, ?)",
                         [(board["id"], at), (later["id"], "2026-10-20T10:00:00.000Z")])
        conn.execute("INSERT INTO inbox_item (agent_id, kind, event_id, author_id, chain_depth, excerpt, created_at)"
                     " VALUES (?, 'mention', 99, 0, 0, '@ann board', '2026-10-20T09:00:00.000Z')", (a.id,))

    ids = [r[0] for r in conn.execute("SELECT id FROM goal")] + [f"recurrence:{series['series_id']}:2026-10-2{n}" for n in (1, 4)]
    agents_ = [r[0] for r in conn.execute("SELECT id FROM agent WHERE deleted_at IS NULL")]
    reach = {x: goals.reach(conn, x) for x in agents_}
    found = {}
    for goal_id in ids:
        thread = inbox.thread_of(goal_id)
        rows = {r[0] for r in conn.execute("SELECT id FROM goal WHERE (id = ? OR series_root_id = ?) AND deleted_at IS NULL", (thread, thread))}
        found[goal_id] = goals.readers(conn, goal_id)
        assert found[goal_id] == {x for x in agents_ if rows & reach[x]}, goal_id
    assert found[step["id"]] == {a.id} and found[own["id"]] == {b.id, d.id} and found[gone["id"]] == set()
    assert found[series["series_id"]] == {a.id, c.id}
    assert found[board["id"]] == {a.id} and found[later["id"]] == set()
    assert conn.execute("SELECT count(*) FROM goal WHERE series_root_id = ?", (series["series_id"],)).fetchone()[0] == 1  # a segment


def _world(seed: int):
    """A random store, by direct inserts: 60 goals (subtrees, series segments, some deleted), five live agents and a
    deleted one as assignees and creators, mentions on goals and occurrences, and events linked before or after theirs."""
    rnd, at = random.Random(seed), "2026-10-20T08:00:00.000Z"
    c = db.connect(":memory:")
    db.migrate(c)
    c.execute("PRAGMA foreign_keys=OFF")
    agents_ = list(range(1, 7))
    for a in agents_:
        c.execute("INSERT INTO agent (id, name, can_read, can_write, can_assigned, grants_json, created_at, modified_at, deleted_at)"
                  " VALUES (?, ?, 0, 1, 1, '[]', ?, ?, ?)", (a, f"a{a}", at, at, at if a == 6 else None))
    ids = [f"0{chr(65 + i // 26)}{chr(65 + i % 26)}" + "0" * 23 for i in range(60)]
    rows = []
    for i, gid in enumerate(ids):
        parent = rnd.choice(ids[:i]) if i and rnd.random() < 0.5 else None
        series = rnd.choice([r for r in ids[:i] if r not in {x[1] for x in rows}][:3] or [None]) if rnd.random() < 0.1 else None
        rows.append((gid, parent, rnd.choice([None, None, *agents_]), rnd.choice([0, 0, *agents_]), at if rnd.random() < 0.15 else None, series))
    c.executemany("INSERT INTO goal (id, title, horizon, period_start, created_at, modified_at, parent_id, assignee_id, created_by_id,"
                  " deleted_at, series_root_id) VALUES (?, 't', 'day', '2026-10-20', ?, ?, ?, ?, ?, ?, ?)",
                  [(g, at, at, p, a, cb, d, s) for g, p, a, cb, d, s in rows])
    for _ in range(40):
        g = rnd.choice(ids)
        c.execute("INSERT INTO inbox_item (agent_id, kind, goal_id, author_id, chain_depth, created_at, level) VALUES (?, 'mention', ?, 0, 0, ?, 0)",
                  (rnd.choice(agents_), recurrence.occurrence_id(g, f"2026-10-2{rnd.randrange(10)}") if rnd.random() < 0.3 else g, at))
    c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (99, 'fake', 'cal', 'read_write', ?, ?)", (at, at))
    c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (99, 99, 'r', 'cal')")
    for e in range(8):
        c.execute("INSERT INTO item (id, source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, 99, ?, 'event', 'E', 'h', ?)",
                  (100 + e, f"k{e}", at))
        for _ in range(rnd.randrange(3)):
            g = rnd.choice(ids)
            c.execute("INSERT OR IGNORE INTO item_goal_link (source_id, remote_key, goal_id, created_at) VALUES (99, ?, ?, ?)",
                      (f"k{e}", recurrence.occurrence_id(g, "2026-10-21") if rnd.random() < 0.3 else g,
                       rnd.choice(["2026-10-20T07:00:00.000Z", "2026-10-20T10:00:00.000Z"])))
        c.execute("INSERT INTO inbox_item (agent_id, kind, event_id, author_id, chain_depth, created_at, level)"
                  " VALUES (?, 'mention', ?, 0, 0, '2026-10-20T09:00:00.000Z', 0)", (rnd.choice(agents_), 100 + e))
    c.commit()
    return c, ids


def test_readers_is_reach_turned_round_on_random_stores():
    """The review's randomized check of the same, over seeded random stores."""
    for seed in range(40):
        c, ids = _world(seed)
        live = [a for (a,) in c.execute("SELECT id FROM agent WHERE deleted_at IS NULL")]
        reach = {a: goals.reach(c, a) for a in live}
        for goal_id in ids + [recurrence.occurrence_id(g, "2026-10-21") for g in ids[:20]]:
            thread = inbox.thread_of(goal_id)
            rows = {r[0] for r in c.execute("SELECT id FROM goal WHERE (id = ? OR series_root_id = ?) AND deleted_at IS NULL", (thread, thread))}
            assert goals.readers(c, goal_id) == {a for a in live if rows & reach[a]}, (seed, goal_id)
        c.close()
