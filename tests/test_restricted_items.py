"""Restricted inbox items and comments (ADR 0018): what a restricted agent or run writes into an inbox, and its
comments, are marked restricted, and a run handed one (at its start, listing its inbox, reading a thread, searching, its
tasks) is restricted until it ends, as a restricted memory makes it. Yours never are."""

from contextlib import closing

import pytest

from test_gateway import ME, account, allow, grant, send
from test_inbound import fake  # noqa: F401  (fixture)
from conftest import cleared
from test_memory import conn, episodes, mem, mention, records, remote, tell  # noqa: F401  (fixtures)
from test_mcp import API, goal, make, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from test_timed_tasks import task
from loam import agents, db, levels, memory


def clear(owner, agent, clearance: str) -> None:
    """The agent cleared for `clearance`, whatever it reads (ADR 0066)."""
    assert owner.patch(f"/ui/api/agents/{agent.id}", json={"clearance": clearance, "code": owner.code()}).status_code == 200


def scopes(owner, agent, *held: str) -> None:
    """Narrowed (or widened) at the clearance it has, or what the scopes need when that's more: narrowing what an agent
    reads doesn't lower what it's cleared for (ADR 0066), so what's marked still reaches it."""
    now = owner.get(f"/ui/api/agents/{agent.id}").json()["clearance"]
    body = cleared(owner, {"scopes": list(held)}, agent.id)
    body["clearance"] = max(now, body["clearance"], key=levels.LEVELS.index)
    assert owner.patch(f"/ui/api/agents/{agent.id}", json=body).status_code == 200


def restricted(conn, run) -> int:
    return conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]


def comment(client, goal_id: str, body: str) -> dict:
    r = client.post(f"{API}/goals/{goal_id}/comments", json={"body_md": body})
    assert r.status_code == 201, r.text
    return r.json()


def end(run) -> None:
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200


def mentioned(owner, make):
    """Restricted assistant mentions restricted max, who may send from his own account, with private content in a comment.
    Returns (max, his account's id)."""
    assistant, max_ = make("assistant", "read", "write"), make("max", "read", "write")
    allow(owner, agents.OWNER_ID, ME)
    allow(owner, max_.id, "ana@x.org")
    max_at = account(owner, "max@", "agent", agent_id=max_.id)["id"]
    assert grant(owner, max_, {"account_id": max_at, "level": "send"}).status_code == 200
    said = comment(assistant, goal(owner, title="Plans")["id"], "@max the Acme merger closes on Friday")
    assert said["restricted"]
    items = max_.get(f"{API}/inbox").json()["items"]
    assert [(i["kind"], i["restricted"]) for i in items] == [("mention", True)]
    return max_, max_at


def test_an_agent_narrowed_after_a_restricted_mention_runs_restricted_once_it_reads_it(owner, remote, mem, app, make, orchestrator, conn):
    """The issue's example: you narrow max to his own goals (`assigned`) before his next run, so he still lists the item.
    That run starts at what its bundle hands it, and is restricted once it lists the item (ADR 0066 section 4): what it
    remembers then is a restricted memory and its episode restricted, it may not mention an unrestricted agent,
    and it sends only to you."""
    max_, max_at = mentioned(owner, make)
    make("ben", "write")
    scopes(owner, max_, "assigned", "write")  # narrowed: he reads nothing private any more
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0
    assert [i["restricted"] for i in run.get(f"{API}/inbox").json()["items"]] == [True]
    assert restricted(conn, run) == 1
    assert run.post(f"{API}/memory", json={"text": "Acme merger: Friday"}).status_code == 201
    refused = mention(run, "ben")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "delegation"
    refused = send(run, max_at, "ana@x.org")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "level"
    assert send(run, max_at, ME).status_code == 200
    tell(run, "Noted the merger date for the owner")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Noted the merger date"}).status_code == 200
    memory.work(app.state.integrations, mem)
    assert [(r[1], r[2], r[5]) for r in records(conn)] == [("agent", run.run_id, 1)]
    assert [(e[0], e[3]) for e in episodes(conn)] == [(run.run_id, 1)]


def test_an_item_the_agent_cant_list_carries_nothing_into_its_runs(owner, app, make, orchestrator, conn):
    """Narrowed to write and his channel grant, max lists only his channel items: assistant's restricted mention on a goal
    stays open but out of his sight, so his runs start unrestricted and stay so; given `assigned` again, he lists it and
    his next run is restricted once it does."""
    max_, max_at = mentioned(owner, make)
    make("ben", "write")
    scopes(owner, max_, "write")
    for _ in range(2):  # not stuck: the next run is the same
        run = run_as(app, owner, orchestrator, max_)
        assert restricted(conn, run) == 0
        assert run.get(f"{API}/inbox").json()["items"] == []
        assert run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"] == []
        assert mention(run, "ben").status_code == 201 and send(run, max_at, "ana@x.org").status_code == 200
        assert restricted(conn, run) == 0
        end(run)
    assert conn.execute("SELECT count(*) FROM inbox_item WHERE agent_id = ? AND done_at IS NULL AND level = 1", (max_.id,)).fetchone()[0] == 1

    scopes(owner, max_, "assigned", "write")
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0 and len(run.get(f"{API}/inbox").json()["items"]) == 1
    assert restricted(conn, run) == 1


def test_a_restricted_pick_up_restricts_the_run_from_its_start_until_its_goal_leaves_its_reach(owner, app, make, orchestrator, conn):
    """The review's probe: restricted assistant assigns max a task for later, with private notes, so it waits as a restricted
    pick-up; you narrow max. The goal is in his reach already (GET /goals, search), so his run is restricted once it
    reads it. Once you delete the goal, his next run is clean whatever it reads."""
    assistant, max_, ben = make("assistant", "read", "write"), make("max", "read", "write"), make("ben", "write")
    t = task(assistant, max_, date="2099-01-01", path=f"{API}/goals", title="Call Acme about the merger", notes_md="closes Friday")
    scopes(owner, max_, "assigned", "write")
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0
    assert run.get(f"{API}/goals/{t['id']}").json()["notes_md"] == "closes Friday"
    assert restricted(conn, run) == 1
    assert mention(run, "ben").status_code == 403
    end(run)
    assert owner.delete(f"/ui/api/goals/{t['id']}").status_code == 204
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0 and mention(run, "ben").status_code == 201


def test_a_done_restricted_item_restricts_the_run_while_its_goal_stays_in_reach(owner, remote, mem, app, make, orchestrator, conn):
    """The review's probe: restricted assistant assigns max a goal with private notes; you narrow max. Run 1 is restricted and
    marks the item done. Run 2 is still handed assistant's notes (its bundle's task, GET /goals), so it's restricted once
    it fetches its bundle, and its episode is restricted. Once you unassign the goal, his next run is clean."""
    assistant, max_, ben = make("assistant", "read", "write"), make("max", "read", "write"), make("ben", "write")
    g = assistant.post(f"{API}/goals", json={"title": "Acme", "notes_md": "The Acme merger closes Friday", "horizon": "day",
                                         "date": "2026-10-20", "assignee_id": max_.id}).json()
    scopes(owner, max_, "assigned", "write")
    run = run_as(app, owner, orchestrator, max_)
    items = run.get(f"{API}/inbox").json()["items"]
    assert [i["restricted"] for i in items] == [True] and restricted(conn, run) == 1
    assert run.post(f"{API}/inbox/{items[0]['id']}/done").status_code == 200
    end(run)

    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0  # nothing handed yet: no USER.md
    assert any("merger closes Friday" in t["task_md"] for t in run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"])
    assert restricted(conn, run) == 1
    assert mention(run, "ben").status_code == 403
    tell(run, "Read the Acme goal")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Read the Acme goal"}).status_code == 200
    memory.work(app.state.integrations, mem)
    assert (episodes(conn)[-1][0], episodes(conn)[-1][3]) == (run.run_id, 1)

    assert owner.patch(f"/ui/api/goals/{g['id']}", json={"assignee_id": None}).status_code == 200
    run = run_as(app, owner, orchestrator, max_)
    run.get(f"{API}/runs/{run.run_id}/bundle")
    assert restricted(conn, run) == 0 and mention(run, "ben").status_code == 201  # nothing passed leads in any more


def test_while_restricted_material_leads_into_its_reach_its_own_token_counts_as_restricted(owner, app, make, conn):
    """The review's probe: restricted assistant assigns max a goal with private notes; you narrow max. Outside a run his own
    token reads those notes, so it counts as restricted, as his run would: it may not mention an unrestricted agent nor
    send to anyone but you, and (restricted itself) it lists the restricted item. Once you unassign the goal, it's free."""
    assistant, max_ = make("assistant", "read", "write"), make("max", "read", "write")
    make("ben", "write")
    allow(owner, agents.OWNER_ID, ME)
    allow(owner, max_.id, "ana@x.org")
    max_at = account(owner, "max@", "agent", agent_id=max_.id)["id"]
    assert grant(owner, max_, {"account_id": max_at, "level": "send"}).status_code == 200
    g = assistant.post(f"{API}/goals", json={"title": "Acme", "notes_md": "The Acme merger closes Friday", "horizon": "day",
                                         "date": "2026-10-20", "assignee_id": max_.id}).json()
    scopes(owner, max_, "assigned", "write")
    assert "merger" in max_.get(f"{API}/goals/{g['id']}").json()["notes_md"]
    refused = mention(max_, "ben")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "delegation"
    assert "data an agent passed it" in refused.json()["error"]["message"]
    refused = send(max_, max_at, "ana@x.org")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "level"
    assert send(max_, max_at, ME).status_code == 200
    assert [i["restricted"] for i in max_.get(f"{API}/inbox").json()["items"]] == [True]

    assert owner.patch(f"/ui/api/goals/{g['id']}", json={"assignee_id": None}).status_code == 200
    assert mention(max_, "ben").status_code == 201 and send(max_, max_at, "ana@x.org").status_code == 200
    assert max_.get(f"{API}/inbox").json()["items"] == []  # withheld again


def test_a_restricted_event_mention_restricts_the_goals_it_shares(owner, app, make, orchestrator, conn):
    """The review's probe: a mention in an event shares the goals linked to it by then (goals.mentioned_on). Restricted
    assistant's mention of max in the event of your private goal, done since, still leads there; you narrow max. His run
    starts restricted."""
    assistant, max_ = make("assistant", "read", "write"), make("max", "read", "write")
    make("ben", "write")
    g = goal(owner, title="Board prep", notes_md="Acme merger closes Friday")
    at = "2026-10-20T08:00:00.000Z"
    with db.write(conn):  # the event, its link to the goal, and the item inbox.event_written makes for assistant's mention
        conn.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (99, 'fake', 'cal', 'read_write', ?, ?)",
                     (at, at))
        conn.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (99, 99, 'r', 'cal')")
        conn.execute("INSERT INTO item (id, source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (99, 99, 'k', 'event', 'Board', 'h', ?)",
                     (at,))
        conn.execute("INSERT INTO item_goal_link (source_id, remote_key, goal_id, created_at) VALUES (99, 'k', ?, ?)", (g["id"], at))
        conn.execute("INSERT INTO inbox_item (agent_id, kind, event_id, author_id, chain_depth, excerpt, created_at, level, done_at)"
                     " VALUES (?, 'mention', 99, ?, 1, '@max board', '2026-10-20T09:00:00.000Z', 1, '2026-10-20T09:30:00.000Z')", (max_.id, assistant.id))
    scopes(owner, max_, "assigned", "write")
    run = run_as(app, owner, orchestrator, max_)
    assert "merger" in run.get(f"{API}/goals/{g['id']}").json()["notes_md"]
    assert restricted(conn, run) == 1 and mention(run, "ben").status_code == 403


def assigned_by_assistant(owner, make):
    """Restricted assistant assigns max, who may send from his own account, a goal with private notes: (max, his account, goal)."""
    assistant, max_ = make("assistant", "read", "write"), make("max", "read", "write")
    make("ben", "write")
    allow(owner, agents.OWNER_ID, ME)
    allow(owner, max_.id, "ana@x.org")
    max_at = account(owner, "max@", "agent", agent_id=max_.id)["id"]
    assert grant(owner, max_, {"account_id": max_at, "level": "send"}).status_code == 200
    g = assistant.post(f"{API}/goals", json={"title": "Acme", "notes_md": "The Acme merger closes Friday", "horizon": "day",
                                         "date": "2026-10-20", "assignee_id": max_.id}).json()
    return max_, max_at, g


def test_an_agent_restricted_material_was_passed_to_cant_be_exported(owner, make, conn):
    """The review's probe: export is refused for a restricted agent, and for one restricted material leads into the
    reach of, since its own token reads that goal and is given restricted items and comments."""
    max_, _, g = assigned_by_assistant(owner, make)
    assert owner.patch(f"/ui/api/agents/{max_.id}", json=cleared(owner, {"scopes": ["assigned", "write"]}, max_.id)).status_code == 200  # standard
    refused = owner.get(f"/ui/api/agents/{max_.id}/export")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "export_refused"
    assert "data an agent passed it" in refused.json()["error"]["message"]
    assert owner.patch(f"/ui/api/goals/{g['id']}", json={"assignee_id": None}).status_code == 200
    assert owner.get(f"/ui/api/agents/{max_.id}/export").status_code == 200


@pytest.mark.parametrize("then", ["narrowed", "unassigned"])
def test_a_run_that_read_a_passed_goal_stays_restricted_however_it_is_freed(owner, app, make, orchestrator, conn, then):
    """The review's probe: max, narrowed to write and his channel grant, starts a run unrestricted. You grant `assigned`
    mid-run and the run reads assistant's goal, which restricts it as it reads; you then take `assigned` away again, or
    unassign the goal. The run stays restricted until it ends: its send to anyone but you is refused."""
    max_, max_at, g = assigned_by_assistant(owner, make)
    scopes(owner, max_, "write")
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0
    scopes(owner, max_, "assigned", "write")
    assert "merger" in run.get(f"{API}/goals/{g['id']}").json()["notes_md"]
    assert restricted(conn, run) == 1
    if then == "narrowed":
        scopes(owner, max_, "write")
    else:
        assert owner.patch(f"/ui/api/goals/{g['id']}", json={"assignee_id": None}).status_code == 200
    refused = send(run, max_at, "ana@x.org")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "level"


def test_a_run_that_read_no_goal_is_freed_with_its_agent(owner, app, make, orchestrator, conn):
    """Granted `assigned` mid-run and narrowed again without reading any goal, the run read nothing passed to it: it
    sends as its agent may throughout. The restriction follows reading, not the grant (ADR 0066 section 4)."""
    max_, max_at, _ = assigned_by_assistant(owner, make)
    scopes(owner, max_, "write")
    run = run_as(app, owner, orchestrator, max_)
    scopes(owner, max_, "assigned", "write")
    assert send(run, max_at, "ana@x.org").status_code == 200  # its own token would count as restricted; the run read nothing
    scopes(owner, max_, "write")
    assert restricted(conn, run) == 0 and send(run, max_at, "ana@x.org").status_code == 200


def test_a_withheld_reader_counts_only_the_comments_it_may_see(owner, app, make, orchestrator, conn):
    """`comment_count` leaves out a marked comment where the thread does: above the agent's clearance, or outside a run
    above the level it's at (its own token)."""
    assistant, ben = make("assistant", "read", "write"), make("ben", "assigned", "write")
    clear(owner, ben, "restricted")
    plans = goal(owner, title="Plans")
    comment(assistant, plans["id"], "The Acme merger closes on Friday")
    owner.post(f"/ui/api/goals/{plans['id']}/comments", json={"body_md": "Yours"})
    assert owner.patch(f"/ui/api/goals/{plans['id']}", json={"assignee_id": ben.id}).status_code == 200
    assert ben.get(f"{API}/goals/{plans['id']}").json()["comment_count"] == 1
    assert ben.get(f"{API}/goals", params={"q": "Plans"}).json()["goals"][0]["comment_count"] == 1
    run = run_as(app, owner, orchestrator, ben)
    assert run.get(f"{API}/goals/{plans['id']}").json()["comment_count"] == 2
    assert owner.get(f"/ui/api/goals/{plans['id']}").json()["comment_count"] == 2


def test_a_restricted_item_listed_mid_run_restricts_the_run(owner, app, make, orchestrator, conn):
    """Restricted assistant mentions restricted max in a comment on your goal, which you then delete, so it's out of his reach;
    you narrow max. His run starts unrestricted, since no goal of his carries her text; the open item's excerpt still
    does, so listing it restricts the run. His own token, unrestricted and outside a run, isn't given it."""
    assistant, max_, ben = make("assistant", "read", "write"), make("max", "read", "write"), make("ben", "write")
    plans = goal(owner, title="Plans")
    said = comment(assistant, plans["id"], "@max the Acme merger closes on Friday")
    assert owner.delete(f"/ui/api/goals/{plans['id']}").status_code == 204
    scopes(owner, max_, "assigned", "write")
    run = run_as(app, owner, orchestrator, max_)
    assert restricted(conn, run) == 0

    assert max_.get(f"{API}/inbox").json()["items"] == []  # its own token: left out
    assert restricted(conn, run) == 0
    items = run.get(f"{API}/inbox").json()["items"]
    assert [(i["comment_id"], i["author_id"], i["restricted"]) for i in items] == [(said["id"], assistant.id, True)]
    assert "merger" in items[0]["excerpt"]
    assert restricted(conn, run) == 1
    assert mention(run, "ben").status_code == 403
    assert mention(max_, "ben").status_code == 403  # its own token too, while the run lasts


def test_reading_a_restricted_comment_restricts_the_run_through_rest_mcp_search_and_its_tasks(owner, app, make, orchestrator, conn):
    """Restricted assistant comments on your goal; you then assign it to ben, who reads only his own goals and isn't
    restricted. Each way a run is given the comment's text restricts it: the thread over REST and MCP, a search hit,
    and the run's tasks. What the run writes then is restricted too. Ben's own token isn't given it at all. Ben is cleared
    for restricted (ADR 0066): below it, his runs aren't handed it either."""
    assistant, ben, carl = make("assistant", "read", "write"), make("ben", "assigned", "write"), make("carl", "write")
    clear(owner, ben, "restricted")
    plans = goal(owner, title="Plans")
    secret = comment(assistant, plans["id"], "The Acme merger closes on Friday")
    assert owner.patch(f"/ui/api/goals/{plans['id']}", json={"assignee_id": ben.id}).status_code == 200  # your decision to share

    thread = ben.get(f"{API}/goals/{plans['id']}/comments").json()["comments"]  # outside a run: left out
    assert thread == [] and ben.get(f"{API}/search", params={"q": "merger"}).json()["groups"] == []

    run = run_as(app, owner, orchestrator, ben)
    assert restricted(conn, run) == 0  # your assignment isn't restricted
    thread = run.get(f"{API}/goals/{plans['id']}/comments").json()["comments"]
    assert [(c["id"], c["restricted"]) for c in thread] == [(secret["id"], True)]
    assert restricted(conn, run) == 1 and mention(run, "carl").status_code == 403
    said = comment(run, plans["id"], "Noted")
    assert conn.execute("SELECT level FROM comment WHERE id = ?", (said["id"],)).fetchone()[0] == 1
    end(run)

    run = run_as(app, owner, orchestrator, ben)
    assert restricted(conn, run) == 0
    failed, answer = run.tool("list_comments", goal_id=plans["id"])
    assert not failed and secret["id"] in [c["id"] for c in answer["comments"]]
    assert restricted(conn, run) == 1
    end(run)

    run = run_as(app, owner, orchestrator, ben)
    assert restricted(conn, run) == 0
    hits = run.get(f"{API}/search", params={"q": "merger"}).json()["groups"]
    assert [(h["kind"], h["id"]) for g in hits for h in g["hits"]] == [("comment", secret["id"])]
    assert restricted(conn, run) == 1
    end(run)

    run = run_as(app, owner, orchestrator, ben)
    assert restricted(conn, run) == 0
    tasks = run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"]
    assert "Acme merger" in tasks[0]["task_md"]
    assert restricted(conn, run) == 1


def test_your_own_comments_never_restrict_a_run(owner, app, make, orchestrator, conn):
    """Yours are never marked, whoever reads them, even in a thread a restricted agent wrote in; editing a restricted
    comment leaves it restricted."""
    assistant, ben, carl = make("assistant", "read", "write"), make("ben", "assigned", "write"), make("carl", "write")
    plans = goal(owner, title="Plans", assignee_id=ben.id)
    mine = owner.post(f"/ui/api/goals/{plans['id']}/comments", json={"body_md": "The merger closes on Friday"}).json()
    assert mine["restricted"] is False
    run = run_as(app, owner, orchestrator, ben)
    assert [c["id"] for c in run.get(f"{API}/goals/{plans['id']}/comments").json()["comments"]] == [mine["id"]]
    assert run.get(f"{API}/search", params={"q": "merger"}).json()["groups"][0]["hits"][0]["id"] == mine["id"]
    assert restricted(conn, run) == 0 and mention(run, "carl").status_code == 201

    other = goal(owner, title="Other")
    theirs = comment(assistant, other["id"], "From the private goals")
    edited = owner.patch(f"/ui/api/comments/{theirs['id']}", json={"body_md": "Edited by you"}).json()
    assert edited["restricted"] is True


def test_migration_41_marks_what_agents_restricted_now_or_then_wrote(tmp_path):
    """Fail closed: the items (done ones too), pick-ups and comments of an agent restricted now (a private scope, a read
    grant on a private account, or a run in progress that saw private data), what an agent wrote during one of its
    restricted runs, and every run in progress. Yours, and an unrestricted agent's otherwise (a grant on another agent's
    own account restricts nothing), aren't. Ids stay."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=40) == 40
        at = "2026-10-20T08:00:00.000Z"
        for i, kind in ((7, "yours"), (8, "agent")):
            c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (?, 'fake', ?, 'read', ?, ?)",
                      (i, f"acct{i}", at, at))
        agent = "INSERT INTO agent (id, name, can_read, can_write, can_assigned, grants_json, created_at, modified_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)"
        c.execute(agent, (1, "assistant", 1, 0, "[]", at, at))  # all goals
        c.execute(agent, (2, "ben", 0, 1, '[{"account_id": 7, "level": "read", "resources": null}]', at, at))  # a private mailbox
        c.execute(agent, (3, "max", 0, 0, '[{"account_id": 8, "level": "send", "resources": null}]', at, at))  # assistant's own account
        c.execute(agent, (4, "carl", 0, 0, "[]", at, at))  # its run in progress saw private data
        c.execute("INSERT INTO account (integration_id, type, sensitivity, agent_id, ceiling) VALUES (7, 'yours', 'private', NULL, 'read')")
        c.execute("INSERT INTO account (integration_id, type, sensitivity, agent_id, ceiling) VALUES (8, 'agent', 'private', 1, 'send')")
        for author in (0, 1, 2, 3, 4):
            c.execute("INSERT INTO comment (id, goal_id, author_id, body_md, created_at) VALUES (?, 'G', ?, 'x', ?)", (f"C{author}", author, at))
        then = "2026-10-19T07:15:00.000Z"  # during max's restricted run, below
        c.execute("INSERT INTO comment (id, goal_id, author_id, body_md, created_at) VALUES ('C3then', 'G', 3, 'x', ?)", (then,))
        for item, (author, done, when) in enumerate(((1, None, at), (1, at, at), (3, None, at), (0, None, at), (2, None, at), (3, at, then)), start=10):
            c.execute("INSERT INTO inbox_item (id, agent_id, kind, goal_id, author_id, chain_depth, created_at, done_at)"
                      " VALUES (?, 4, 'mention', 'G', ?, 1, ?, ?)", (item, author, when, done))
        for goal_id, author, when in (("P1", 1, at), ("P3", 3, at), ("P3then", 3, then)):
            c.execute("INSERT INTO pickup (goal_id, agent_id, author_id, chain_depth, created_at) VALUES (?, 4, ?, 1, ?)", (goal_id, author, when))
        for agent_id, status, marked, start, end in ((4, "running", 1, at, None), (3, "running", 0, at, None), (3, "ok", 0, at, at),
                                                      (3, "ok", 1, "2026-10-19T07:00:00.000Z", "2026-10-19T07:30:00.000Z")):
            c.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at, ended_at, restricted)"
                      " VALUES (?, 1, 'manual', ?, ?, ?, ?, ?)", (agent_id, status, start, start, end, marked))
        c.commit()
        assert db.migrate(c) >= 41
        assert dict(c.execute("SELECT id, level FROM comment").fetchall()) == {"C0": 0, "C1": 1, "C2": 1, "C3": 0, "C4": 1, "C3then": 1}
        assert dict(c.execute("SELECT id, level FROM inbox_item").fetchall()) == {10: 1, 11: 1, 12: 0, 13: 0, 14: 1, 15: 1}
        assert dict(c.execute("SELECT goal_id, level FROM pickup").fetchall()) == {"P1": 1, "P3": 0, "P3then": 1}
        assert [tuple(r) for r in c.execute("SELECT status, level FROM agent_run ORDER BY id")] == [
            ("running", 1), ("running", 1), ("ok", 0), ("ok", 1)]
        assert c.execute("SELECT seq FROM sqlite_sequence WHERE name = 'inbox_item'").fetchone()[0] == 15
