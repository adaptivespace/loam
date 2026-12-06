"""Data flow and delegation: which agents are restricted (they read a private source: all goals, contacts),
goals `assigned` (an agent that reads only its own goals and those it was mentioned on, on REST and /mcp alike,
versioned like any scope), the delegation rule (a restricted agent assigns, mentions or replies only to restricted
agents: 403 delegation, and the write is undone), and who closes an assigned goal (docs/API.md, Data flow and delegation). Chain depth and the
daily cap are in tests/test_inbox.py."""

from contextlib import closing
from datetime import UTC, date, datetime

import pytest

from conftest import cleared
from test_attachments import PDF, upload
from test_caldav import cal, fixed_clock, on_server, remote  # noqa: F401  (fixtures)
from test_event_mentions import by_title, new_event
from test_mcp import WRITE, Agent, bearer, run_as
from loam import agents, db, inbox, secrets
from loam.http import get_today

AGENTS, GOALS, API = "/ui/api/agents", "/ui/api/goals", "/api/v1"
ASSIGNED_READS = {"me", "list_inbox", "list_goals", "get_goal", "list_comments", "list_attachments"}


@pytest.fixture(autouse=True)
def setup(app, monkeypatch):
    app.dependency_overrides[get_today] = lambda: date(2026, 10, 20)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(secrets, "_known", set())


@pytest.fixture
def make(app, owner):
    """make(name, *scopes) → an Agent (REST and /mcp) with a token of its own; .id is its id."""
    def new(name: str, *scopes: str) -> Agent:
        made = owner.post(AGENTS, json=cleared(owner, {"name": name, "scopes": list(scopes)}))
        assert made.status_code == 201, made.text
        c = bearer(app, owner.post(f"{AGENTS}/{made.json()['id']}/tokens").json()["token"])
        c.id = made.json()["id"]
        return c
    return new


@pytest.fixture
def orchestrator(app, owner):
    return bearer(app, owner.post("/ui/api/orchestrator/tokens").json()["token"])


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def goal(client, path: str = GOALS, **body) -> dict:
    r = client.post(path, json={"title": "Plan the offsite", "horizon": "week", "date": "2026-10-19"} | body)
    assert r.status_code == 201, r.text
    return r.json()


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def ids(r) -> list[str]:
    assert r.status_code == 200, r.text
    return sorted(g["id"] for g in r.json()["goals"])


# --- who is restricted ------------------------------------------------------------------------------------------------


def test_reading_all_goals_or_contacts_restricts_an_agent_and_assigned_goals_dont(owner, conn, make):
    reader, mine = make("reader", "read", "write"), make("mine", "assigned", "write")
    assert agents.restricted(conn, reader.id) == ["all goals"] and agents.restricted(conn, mine.id) == []
    assert agents.restricted(conn, agents.OWNER_ID) == []  # the rules are about what agents pass on
    owner.patch(f"{AGENTS}/{mine.id}", json=cleared(owner, {"scopes": ["read", "write"]}, mine.id))
    assert agents.restricted(conn, mine.id) == ["all goals"]  # as of its definition now, not when its run started


# --- goals `assigned`: a scope of its own --------------------------------------------------------------------------------


def test_assigned_is_a_versioned_scope_of_its_own(owner, conn, make):
    for scopes, message in ((["read", "assigned", "write"], "not both"), (["assigned"], "needs Write"),
                            (["assigned", "write", "contacts"], "Contacts needs Read")):
        r = owner.post(AGENTS, json={"name": "x", "scopes": scopes})
        assert error(r) == (422, "invalid") and message in r.json()["error"]["message"], scopes
    mine = make("mine", "assigned", "write")
    assert mine.get(f"{API}/me").json()["scopes"] == ["assigned", "write"]
    owner.patch(f"{AGENTS}/{mine.id}", json=cleared(owner, {"scopes": ["read", "write"]}, mine.id))
    assert [v["scopes"] for v in owner.get(f"{AGENTS}/{mine.id}/versions").json()["versions"]] == [["read", "write"], ["assigned", "write"]]
    assert owner.post(f"{AGENTS}/{mine.id}/versions/1/restore", json={"code": owner.code()}).json()["scopes"] == ["assigned", "write"]  # its clearance too

    # A version saved before a scope existed doesn't have it: restoring one turns it off, and never fails.
    with db.write(conn):
        conn.execute("UPDATE agent_version SET snapshot_json = json_remove(snapshot_json, '$.can_assigned', '$.can_contacts')"
                     " WHERE agent_id = ? AND version = 2", (mine.id,))
    owner.patch(f"{AGENTS}/{mine.id}", json={"scopes": ["read", "contacts"], "clearance": "private", "code": owner.code()})
    restored = owner.post(f"{AGENTS}/{mine.id}/versions/2/restore", json={"code": owner.code()})  # back to its clearance then
    assert restored.status_code == 200 and restored.json()["scopes"] == ["read", "write"], restored.text


def test_an_assigned_agent_reads_only_its_goals_their_subgoals_comments_and_files(owner, make):
    mine = make("mine", "assigned", "write")
    task = goal(owner, title="Book the venue", assignee_id=mine.id)
    step = goal(owner, title="Ask for quotes", horizon=None, parent_id=task["id"])
    substep = goal(owner, title="Call the castle", horizon=None, parent_id=step["id"])
    other = goal(owner, title="Book the dentist")
    elsewhere = goal(owner, title="Not hers either", horizon=None, parent_id=other["id"])
    series = goal(owner, title="Book the stand-up room", horizon="day", date="2026-10-20", recur={"freq": "daily"}, assignee_id=mine.id)
    later = f"recurrence:{series['series_id']}:2026-10-23"
    owner.patch(f"{GOALS}/{later}", json={"title": "Book the big room", "apply": "following"})  # a second segment
    for g in (task, other):
        owner.post(f"{GOALS}/{g['id']}/comments", json={"body_md": f"On {g['title']}"})
        upload(owner, g["id"])

    window = {"from": "2026-10-19", "to": "2026-10-26"}
    occurrences = [f"recurrence:{series['series_id']}:2026-10-{d}" for d in range(20, 26)]
    assert ids(mine.get(f"{API}/goals", params=window)) == sorted([task["id"], *occurrences])
    assert ids(mine.get(f"{API}/goals", params=window | {"include": "subtree"})) == sorted([task["id"], step["id"], substep["id"], *occurrences])
    assert ids(mine.get(f"{API}/goals", params={"q": "book"})) == sorted([task["id"], series["id"]])
    assert ids(mine.get(f"{API}/goals", params={"parent_id": task["id"]})) == [step["id"]]
    assert ids(mine.get(f"{API}/goals", params={"parent_id": other["id"]})) == []
    for g in (task["id"], step["id"], substep["id"], later):
        assert mine.get(f"{API}/goals/{g}").status_code == 200, g
    assert mine.get(f"{API}/goals/{task['id']}/comments").json()["comments"][0]["body_md"] == "On Book the venue"
    [file] = mine.get(f"{API}/goals/{task['id']}/attachments").json()["attachments"]
    assert mine.get(f"{API}/attachments/{file['id']}").content == PDF

    # Everything else is as if it didn't exist (404), or not its to read at all (403 scope).
    [hidden] = owner.get(f"{GOALS}/{other['id']}/attachments").json()["attachments"]
    for path in (f"goals/{other['id']}", f"goals/{elsewhere['id']}", f"goals/{other['id']}/comments", f"goals/{other['id']}/attachments",
                 f"attachments/{hidden['id']}"):
        assert error(mine.get(f"{API}/{path}")) == (404, "not_found"), path
    for path in ("events?from=2026-10-19&to=2026-10-26", "tags", f"goals/{task['id']}/history", "contacts"):
        r = mine.get(f"{API}/{path}")
        assert error(r) == (403, "scope") and "assigned to it" in r.json()["error"]["message"], path

    # It writes only within its reach, and like a write-only agent gets back only ids.
    assert error(mine.patch(f"{API}/goals/{other['id']}", json={"notes_md": "x"})) == (404, "not_found")
    assert set(mine.patch(f"{API}/goals/{task['id']}", json={"notes_md": "x"}).json()) == {"id", "modified_at"}
    # Handed back, it's gone from its reach at once, steps and all.
    owner.patch(f"{GOALS}/{task['id']}", json={"assignee": None})
    assert error(mine.get(f"{API}/goals/{substep['id']}")) == (404, "not_found")


def test_mcp_offers_an_assigned_agent_the_reads_of_its_own_goals_only(owner, make):
    mine = make("mine", "assigned", "write")
    assert mine.names() == ASSIGNED_READS | WRITE
    task, other = goal(owner, assignee_id=mine.id), goal(owner, title="Someone else's")
    assert mine.tool("get_goal", goal_id=task["id"])[1]["title"] == "Plan the offsite"
    failed, refused = mine.tool("get_goal", goal_id=other["id"])
    assert failed and refused["error"]["code"] == "not_found"
    assert [g["id"] for g in mine.tool("list_goals", open=True)[1]["goals"]] == [task["id"]]
    assert mine.rpc("tools/call", {"name": "list_events", "arguments": {"from": "2026-10-19", "to": "2026-10-26"}}).json()["error"]["code"] == -32602


def test_an_assigned_agents_run_hands_over_only_goals_in_its_reach(app, owner, orchestrator, make):
    mine = make("mine", "assigned", "write")
    task = goal(owner, title="Book the venue", assignee_id=mine.id)
    mentioned = goal(owner, title="Ask @mine about this")  # shared by the mention
    run = run_as(app, owner, orchestrator, mine)
    bundle = run.get(f"{API}/runs/{run.run_id}/bundle").json()
    assert [t["goal_id"] for t in bundle["tasks"]] == [mentioned["id"], task["id"]]
    assert [i["goal_id"] for i in run.get(f"{API}/inbox").json()["items"]] == [task["id"], mentioned["id"]]
    assert run.get(f"{API}/goals/{mentioned['id']}").status_code == 200


# --- delegation: a restricted agent reaches only restricted agents ------------------------------------------------------


def test_a_restricted_agent_assigns_only_to_restricted_agents(owner, make):
    reader, peer = make("reader", "read", "write"), make("peer", "read", "contacts", "write")
    mine, capture = make("mine", "assigned", "write"), make("capture", "write")
    g = goal(owner)
    for name, target in (("mine", mine), ("capture", capture)):
        r = reader.post(f"{API}/goals", json={"title": "Secret plan", "horizon": "week", "date": "2026-10-19", "assignee_id": target.id})
        assert error(r) == (403, "delegation"), r.text
        assert r.json()["error"]["message"] == ("reader read all goals, so it can assign, mention or reply to only agents cleared for"
                                                f" restricted, and {name} is cleared for standard")
        assert error(reader.patch(f"{API}/goals/{g['id']}", json={"assignee_id": target.id})) == (403, "delegation")
        failed, refused = reader.tool("update_goal", goal_id=g["id"], assignee=name)
        assert failed and refused["error"]["code"] == "delegation"
    assert owner.get(GOALS, params={"q": "Secret plan"}).json()["goals"] == []
    assert owner.get(f"{GOALS}/{g['id']}").json()["assignee_id"] is None

    assert reader.patch(f"{API}/goals/{g['id']}", json={"assignee_id": peer.id}).status_code == 200  # restricted too
    assert error(peer.patch(f"{API}/goals/{g['id']}", json={"assignee_id": mine.id})) == (403, "level")  # contacts: private, so it changes no goal (ADR 0066)
    assert owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": mine.id}).status_code == 200  # you: anyone
    assert mine.patch(f"{API}/goals/{g['id']}", json={"assignee_id": capture.id}).status_code == 200  # unrestricted: anyone
    assert capture.patch(f"{API}/goals/{g['id']}", json={"assignee_id": reader.id}).status_code == 200
    assert reader.patch(f"{API}/goals/{g['id']}", json={"assignee": None}).status_code == 200  # a hand-back reaches nobody

    owner.patch(f"{AGENTS}/{capture.id}", json=cleared(owner, {"scopes": ["read", "write"]}, capture.id))  # checked per agent, as it is now
    assert reader.patch(f"{API}/goals/{g['id']}", json={"assignee_id": capture.id}).status_code == 200


def test_a_restricted_agent_mentions_or_replies_only_to_restricted_agents_and_the_write_is_undone(owner, make):
    reader, peer, capture = make("reader", "read", "write"), make("peer", "read", "write"), make("capture", "write")
    g = goal(owner)
    for r in (reader.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "@capture the numbers are in"}),
              reader.post(f"{API}/goals", json={"title": "Ask @capture", "horizon": "week", "date": "2026-10-19"}),
              reader.patch(f"{API}/goals/{g['id']}", json={"notes_md": "for @capture: the numbers"})):
        assert error(r) == (403, "delegation"), r.text
    assert owner.get(f"{GOALS}/{g['id']}/comments").json()["comments"] == []
    assert owner.get(GOALS, params={"q": "Ask"}).json()["goals"] == []
    assert owner.get(f"{GOALS}/{g['id']}").json()["notes_md"] == ""
    assert capture.get(f"{API}/inbox").status_code == 403  # it can't read; nothing reached it either way

    # A reply would carry the text to an unrestricted follower too: capture made this goal, so it follows it.
    its = capture.post(f"{API}/goals", json={"title": "Capture's goal", "horizon": "week", "date": "2026-10-19"}).json()
    assert error(reader.post(f"{API}/goals/{its['id']}/comments", json={"body_md": "Here's what I found"})) == (403, "delegation")
    assert error(reader.patch(f"{API}/goals/{its['id']}", json={"title": "Renamed"})) == (403, "delegation")  # capture reads it

    # Restricted to restricted, and anything you or an unrestricted agent write, is as before.
    assert reader.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "@peer have a look"}).status_code == 201
    assert capture.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "@reader done"}).status_code == 201
    assert owner.post(f"{GOALS}/{g['id']}/comments", json={"body_md": "@capture thanks"}).status_code == 201
    assert [i["kind"] for i in peer.get(f"{API}/inbox").json()["items"]] == ["mention", "reply", "reply"]  # it follows now
    assert owner.patch(f"{GOALS}/{g['id']}", json={"notes_md": "@capture: see above"}).status_code == 200
    assert error(reader.patch(f"{API}/goals/{g['id']}", json={"title": "Plan the offsite, v2"})) == (403, "delegation")  # your mention shared it with capture


def test_an_event_naming_an_unrestricted_agent_is_refused_before_the_calendar_has_it(owner, remote, cal, make):
    reader, capture = make("reader", "read", "write", "calendar"), make("capture", "write")
    source = cal["source"]["id"]
    r = reader.post(f"{API}/events", json={"source_id": source, "title": "Sync with @capture", "start": "2026-10-21T15:00:00+02:00"})
    assert error(r) == (403, "delegation"), r.text
    assert by_title(owner, "Sync with @capture") == [] and "Sync with @capture" not in on_server(remote, "Sync with @capture")
    ev = new_event(reader, source, path=f"{API}/events")
    r = reader.patch(f"{API}/events/{ev['id']}", json={"description": "@capture please prepare"})
    assert error(r) == (403, "delegation") and "@capture" not in on_server(remote, "x")
    new_event(owner, source, title="Yours may name anyone", description="@capture please prepare")


def test_the_delegation_rule_is_the_same_over_mcp(owner, make):
    reader, capture = make("reader", "read", "write"), make("capture", "write")
    g = goal(owner)
    failed, refused = reader.tool("add_comment", goal_id=g["id"], body_md="@capture look")
    assert failed and refused["error"]["code"] == "delegation"
    assert owner.get(f"{GOALS}/{g['id']}/comments").json() == {"comments": [], "total": 0, "next_offset": None}


# --- a mention shares a goal with an `assigned` agent, to read and comment on ---------------------------------------------


def test_a_mention_shares_the_goal_its_comments_and_files_to_read_and_reply_but_not_its_subgoals(owner, make):
    mine = make("mine", "assigned", "write")
    noted = goal(owner, title="Plan the offsite", notes_md="@mine what do you think?")
    titled = goal(owner, title="Ask @mine about the budget")
    venue = goal(owner, title="Book the venue")
    owner.post(f"{GOALS}/{venue['id']}/comments", json={"body_md": "@mine can you check the castle?"})
    step = goal(owner, title="Call the castle", horizon=None, parent_id=venue["id"])
    upload(owner, venue["id"])
    series = goal(owner, title="Standup", horizon="day", date="2026-10-20", recur={"freq": "daily"})
    owner.post(f"{GOALS}/recurrence:{series['series_id']}:2026-10-22/comments", json={"body_md": "@mine join us"})
    hidden = goal(owner, title="Book the dentist")

    for g in (noted["id"], titled["id"], venue["id"], f"recurrence:{series['series_id']}:2026-10-21"):  # a series: all of it
        assert mine.get(f"{API}/goals/{g}").status_code == 200, g
    assert ids(mine.get(f"{API}/goals", params={"open": True})) == sorted([noted["id"], venue["id"], titled["id"], series["id"]])
    assert mine.get(f"{API}/goals/{venue['id']}/comments").json()["comments"][0]["body_md"] == "@mine can you check the castle?"
    [file] = mine.get(f"{API}/goals/{venue['id']}/attachments").json()["attachments"]
    assert mine.get(f"{API}/attachments/{file['id']}").content == PDF
    # Not its subgoals, nor anything else.
    for g in (step, hidden):
        assert error(mine.get(f"{API}/goals/{g['id']}")) == (404, "not_found")
    assert ids(mine.get(f"{API}/goals", params={"parent_id": venue["id"]})) == []
    assert ids(mine.get(f"{API}/goals", params={"q": "castle", "include": "subtree"})) == []

    # It replies, and is answered: a reply on a thread it was mentioned in is readable in full.
    assert mine.post(f"{API}/goals/{venue['id']}/comments", json={"body_md": "The castle is free on the 14th"}).status_code == 201
    owner.post(f"{GOALS}/{venue['id']}/comments", json={"body_md": "Great, book it"})
    assert [c["body_md"] for c in mine.get(f"{API}/goals/{venue['id']}/comments").json()["comments"]][-1] == "Great, book it"

    # It lasts while the goal lives: the item done, the mention edited away, it stays; deleted, it's gone.
    for item in mine.get(f"{API}/inbox").json()["items"]:
        mine.post(f"{API}/inbox/{item['id']}/done")
    owner.patch(f"{GOALS}/{noted['id']}", json={"notes_md": "Decided"})
    assert mine.get(f"{API}/goals/{noted['id']}").json()["notes_md"] == "Decided"
    owner.delete(f"{GOALS}/{titled['id']}")
    assert error(mine.get(f"{API}/goals/{titled['id']}")) == (404, "not_found")


def test_a_mentioned_agent_may_not_change_the_goal_or_close_it(owner, make):
    mine, assistant = make("mine", "assigned", "write"), make("assistant", "assigned", "write")
    venue = goal(owner, title="Book the venue", notes_md="@mine have a look")
    task = goal(owner, title="Assistant's task: @mine, have a look", assignee_id=assistant.id)
    step = goal(owner, title="Call the castle", horizon=None, parent_id=venue["id"])
    for g in (venue, task):
        for r in (mine.patch(f"{API}/goals/{g['id']}", json={"notes_md": "Mine now"}),
                  mine.patch(f"{API}/goals/{g['id']}", json={"done_date": "2026-10-20"}),
                  mine.patch(f"{API}/goals/{g['id']}", json={"assignee": "assistant"} if g is venue else {"assignee": None}),
                  mine.delete(f"{API}/goals/{g['id']}"),
                  mine.post(f"{API}/goals/{g['id']}/move", json={"horizon": "month", "date": "2026-10-01"}),
                  mine.post(f"{API}/goals", json={"title": "A step of mine", "parent_id": g["id"]}),
                  mine.post(f"{API}/goals/{g['id']}/plan-again", json={"horizon": "week", "date": "2026-10-26"}),  # its steps too
                  upload(mine, g["id"], path=API)):
            assert error(r) == (403, "mention_only"), r.text
    assert mine.tool("update_goal", goal_id=venue["id"], done_date="2026-10-20")[1]["error"]["code"] == "mention_only"
    for g in (venue, task):  # still there, as it was
        now = owner.get(f"{GOALS}/{g['id']}").json()
        assert (now["notes_md"], now["done_date"], now["horizon"], now["assignee_id"]) == (g["notes_md"], None, "week", g["assignee_id"])
    assert owner.get(GOALS, params={"q": "A step of mine"}).json()["goals"] == []
    assert error(mine.patch(f"{API}/goals/{step['id']}", json={"done_date": "2026-10-20"})) == (404, "not_found")  # not its steps

    # Its comments are its own to change; assigned to it, the goal is its own too.
    said = mine.post(f"{API}/goals/{venue['id']}/comments", json={"body_md": "Looks fine"}).json()
    assert mine.patch(f"{API}/comments/{said['id']}", json={"body_md": "Looks fine to me"}).status_code == 200
    owner.patch(f"{GOALS}/{venue['id']}", json={"assignee_id": mine.id})
    assert mine.patch(f"{API}/goals/{venue['id']}", json={"done_date": "2026-10-20"}).status_code == 200


def test_a_refused_mention_shares_nothing_nor_does_one_that_made_no_item(owner, make):
    reader, mine = make("reader", "read", "write"), make("mine", "assigned", "write")
    g = goal(owner, title="Plan the offsite")
    for r in (reader.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "@mine the numbers are in"}),
              reader.patch(f"{API}/goals/{g['id']}", json={"notes_md": "for @mine: the numbers"}),
              reader.post(f"{API}/goals", json={"title": "Ask @mine", "horizon": "week", "date": "2026-10-19"})):
        assert error(r) == (403, "delegation"), r.text
    assert mine.get(f"{API}/inbox").json()["items"] == []
    assert error(mine.get(f"{API}/goals/{g['id']}")) == (404, "not_found")
    # Its own mention of itself makes no item, so it shares nothing: one written while it had other access, say.
    owner.patch(f"{AGENTS}/{mine.id}", json=cleared(owner, {"scopes": ["read", "write"]}, mine.id))
    assert mine.patch(f"{API}/goals/{g['id']}", json={"notes_md": "@mine read this"}).status_code == 200
    assert mine.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "@mine and this"}).status_code == 201
    owner.patch(f"{AGENTS}/{mine.id}", json=cleared(owner, {"scopes": ["assigned", "write"]}, mine.id))
    assert error(mine.get(f"{API}/goals/{g['id']}")) == (404, "not_found")
    assert error(mine.get(f"{API}/goals/{g['id']}/comments")) == (404, "not_found")


def test_an_event_mention_shares_the_goals_linked_to_it_by_then(owner, remote, cal, make, monkeypatch):
    mine = make("mine", "assigned", "write")
    source = cal["source"]["id"]
    linked, later = goal(owner, title="Prep the sync", horizon="day", date="2026-10-21"), goal(owner, title="Notes from the sync")
    ev = new_event(owner, source, title="Sync")
    assert owner.post(f"/ui/api/events/{ev['id']}/links", json={"goal_id": linked["id"]}).status_code == 201
    assert owner.patch(f"/ui/api/events/{ev['id']}", json={"description": "@mine bring the numbers"}).status_code == 200
    [item] = mine.get(f"{API}/inbox").json()["items"]
    assert (item["source"], item["event_id"]) == ("event", ev["id"])
    assert mine.get(f"{API}/goals/{linked['id']}").status_code == 200

    # A goal linked after the mention isn't shared: linking it wasn't a decision to share it.
    monkeypatch.setattr(inbox, "_clock", lambda: datetime(2026, 10, 20, 8, 0, tzinfo=UTC))  # the mention, earlier
    other = new_event(owner, source, title="Review", description="@mine have a look")
    monkeypatch.undo()
    owner.post(f"/ui/api/events/{other['id']}/links", json={"goal_id": later["id"]})
    assert error(mine.get(f"{API}/goals/{later['id']}")) == (404, "not_found")


def test_mcp_shares_a_mentioned_goal_as_rest_does(owner, make):
    mine = make("mine", "assigned", "write")
    assert mine.names() == ASSIGNED_READS | WRITE  # the same tools: a mention widens the reach, not the routes
    g = goal(owner, title="Plan the offsite", notes_md="@mine what do you think?")
    upload(owner, g["id"])
    for tool, path in (("get_goal", ""), ("list_comments", "/comments"), ("list_attachments", "/attachments")):
        assert mine.tool(tool, goal_id=g["id"]) == (False, mine.get(f"{API}/goals/{g['id']}{path}").json()), tool
    assert [x["id"] for x in mine.tool("list_goals", open=True)[1]["goals"]] == [g["id"]]
    failed, said = mine.tool("add_comment", goal_id=g["id"], body_md="Sounds good")
    assert not failed and set(said) == {"id", "modified_at"}
    failed, refused = mine.tool("update_goal", goal_id=g["id"], notes_md="Mine now")
    assert failed and refused["error"]["code"] == "mention_only"


# --- only its assignee, or you, closes an assigned goal ------------------------------------------------------------------


def test_only_the_assignee_or_you_close_or_reopen_an_assigned_goal(owner, make):
    assistant, ben = make("assistant", "read", "write"), make("ben", "read", "write")
    task = goal(owner, title="Book the venue", assignee_id=assistant.id)
    r = ben.patch(f"{API}/goals/{task['id']}", json={"done_date": "2026-10-20"})
    assert error(r) == (403, "not_assignee") and r.json()["error"]["message"] == (
        "This goal is assigned to assistant: only assistant or the owner can mark it done or reopen it")
    failed, refused = ben.tool("update_goal", goal_id=task["id"], done_date="2026-10-20")
    assert failed and refused["error"]["code"] == "not_assignee"
    # Judged by who it's assigned to before the write: handing it back and closing it at once is assistant's to do.
    assert error(ben.patch(f"{API}/goals/{task['id']}", json={"assignee": None, "done_date": "2026-10-20"})) == (403, "not_assignee")
    assert owner.get(f"{GOALS}/{task['id']}").json()["assignee_id"] == assistant.id

    def done(client, path=API, d="2026-10-20", g=task["id"]):
        return client.patch(f"{path}/goals/{g}", json={"done_date": d})
    assert done(assistant).status_code == 200
    assert error(done(ben, d=None)) == (403, "not_assignee")  # reopening is the same
    assert done(owner, "/ui/api", None).status_code == 200 and done(owner, "/ui/api").status_code == 200
    assert done(assistant, d=None).status_code == 200
    assert ben.patch(f"{API}/goals/{task['id']}", json={"title": "Book the castle"}).status_code == 200  # anything else, as before

    # An occurrence of a recurring goal: its assignee is the series'.
    series = goal(owner, title="Standup", horizon="day", date="2026-10-20", recur={"freq": "daily"}, assignee_id=assistant.id)
    occ = f"recurrence:{series['series_id']}:2026-10-21"
    assert error(done(ben, g=occ, d="2026-10-21")) == (403, "not_assignee")
    assert done(assistant, g=occ, d="2026-10-21").status_code == 200

    # Auto-done is closing too: ben ticking the last step leaves assistant's goal open; assistant's (or your) tick closes it.
    steps = [goal(owner, title=t, horizon=None, parent_id=task["id"]) for t in ("Call", "Book")]
    assert done(ben, g=steps[0]["id"]).status_code == 200  # an unassigned step: anyone's
    assert done(assistant, g=steps[1]["id"]).status_code == 200
    assert owner.get(f"{GOALS}/{task['id']}").json()["done_date"] == "2026-10-20"
    assert done(assistant, g=steps[1]["id"], d=None).status_code == 200  # reopens it, as it was done on its own
    assert owner.get(f"{GOALS}/{task['id']}").json()["done_date"] is None
    assert done(ben, g=steps[1]["id"]).status_code == 200
    assert owner.get(f"{GOALS}/{task['id']}").json()["done_date"] is None

    # Handed back, it's unassigned: anyone who may write closes it, as any unassigned goal.
    assert assistant.patch(f"{API}/goals/{task['id']}", json={"assignee": None}).status_code == 200
    assert done(ben).status_code == 200 and done(assistant, d=None).status_code == 200
    free = goal(owner, title="Nobody's")
    assert done(ben, g=free["id"]).status_code == 200 and done(assistant, g=free["id"], d=None).status_code == 200


# --- an `assigned` agent writes only within its reach -------------------------------------------------------------------


def test_an_assigned_agent_writes_only_to_its_own_goals_and_comments_where_it_was_mentioned(owner, make):
    mine = make("mine", "read", "write")
    other = goal(owner, title="Book the dentist", notes_md="Private")
    said = mine.post(f"{API}/goals/{other['id']}/comments", json={"body_md": "Following"}).json()  # while it read all goals
    upload(mine, other["id"], path=API)
    [file] = owner.get(f"{GOALS}/{other['id']}/attachments").json()["attachments"]
    gone = goal(owner, title="Old plan")
    owner.delete(f"{GOALS}/{gone['id']}")
    owner.patch(f"{AGENTS}/{mine.id}", json=cleared(owner, {"scopes": ["assigned", "write", "calendar"]}, mine.id))

    # Anything into a goal outside its reach is refused before it's written, as a read is: 404.
    o = f"{API}/goals/{other['id']}"
    for r in (mine.patch(o, json={"notes_md": "Mine now"}), mine.patch(o, json={"done_date": "2026-10-20"}),
              mine.patch(o, json={"assignee": "mine"}), mine.delete(o),
              mine.post(f"{o}/move", json={"horizon": "month", "date": "2026-10-01"}),
              mine.post(f"{o}/comments", json={"body_md": "Hello"}), upload(mine, other["id"], path=API),
              mine.post(f"{o}/plan-again", json={"horizon": "week", "date": "2026-10-26"}), mine.post(f"{o}/block"),
              mine.post(f"{API}/goals", json={"title": "A step", "parent_id": other["id"]}),
              mine.patch(f"{API}/comments/{said['id']}", json={"body_md": "Edited"}), mine.delete(f"{API}/comments/{said['id']}"),
              mine.delete(f"{API}/attachments/{file['id']}"),
              mine.post(f"{API}/goals/{gone['id']}/restore"), mine.delete(f"{API}/goals/{gone['id']}")):
        assert error(r) == (404, "not_found"), r.request.method + " " + str(r.request.url)
    now = owner.get(f"{GOALS}/{other['id']}").json()
    assert (now["notes_md"], now["done_date"], now["assignee_id"], now["horizon"], now["comment_count"]) == ("Private", None, None, "week", 1)
    assert owner.get(f"{GOALS}/{other['id']}/comments").json()["comments"][0]["body_md"] == "Following"
    assert error(owner.get(f"{GOALS}/{gone['id']}")) == (404, "not_found")  # still deleted
    failed, refused = mine.tool("add_comment", goal_id=other["id"], body_md="Hello")
    assert failed and refused["error"]["code"] == "not_found"
    assert mine.tool("update_goal", goal_id=other["id"], notes_md="x")[1]["error"]["code"] == "not_found"

    # It followed that goal by commenting before: a reply there doesn't reach it now, until the goal is in its reach.
    owner.post(f"{GOALS}/{other['id']}/comments", json={"body_md": "The dentist is Dr Who, Tuesday 9:00"})
    assert mine.get(f"{API}/inbox").json()["items"] == []
    owner.patch(f"{GOALS}/{other['id']}", json={"assignee_id": mine.id})
    owner.post(f"{GOALS}/{other['id']}/comments", json={"body_md": "Can you move it?"})
    assert [i["kind"] for i in mine.get(f"{API}/inbox").json()["items"]] == ["assigned", "reply"]

    # A goal it creates is its own: it reads it back and changes it, steps and all. One from an event isn't: it can't
    # read events, so it can't copy one's time and title.
    made = mine.post(f"{API}/goals", json={"title": "Call the dentist back", "horizon": "week", "date": "2026-10-19"}).json()
    assert mine.get(f"{API}/goals/{made['id']}").json()["title"] == "Call the dentist back"
    step = mine.post(f"{API}/goals", json={"title": "Find the number", "parent_id": made["id"]}).json()
    assert ids(mine.get(f"{API}/goals", params={"parent_id": made["id"]})) == [step["id"]]
    assert mine.patch(f"{API}/goals/{step['id']}", json={"done_date": "2026-10-20"}).status_code == 200
    copy = mine.post(f"{API}/goals/{made['id']}/plan-again", json={"horizon": "week", "date": "2026-10-26"})
    assert copy.status_code == 201 and mine.get(f"{API}/goals/{copy.json()['id']}").status_code == 200
    assert mine.delete(f"{API}/goals/{made['id']}").status_code == 204
    assert mine.post(f"{API}/goals/{made['id']}/restore").status_code == 200
    assert mine.tool("get_goal", goal_id=made["id"]) == (False, mine.get(f"{API}/goals/{made['id']}").json())
    r = mine.post(f"{API}/goals", json={"title": "Prep", "event_id": 1})
    assert error(r) == (403, "scope") and "own goals" in r.json()["error"]["message"]


# --- only its assignee, or you, hands an assigned goal back or reassigns it --------------------------------------------------


def test_only_the_assignee_or_you_hand_back_or_reassign_an_assigned_goal(owner, make):
    assistant, ben, capture = (make(name, "read", "write") for name in ("assistant", "ben", "capture"))  # all restricted: no 403 delegation
    task = goal(owner, title="Book the venue", assignee_id=assistant.id)
    for body in ({"assignee": None}, {"assignee_id": capture.id}, {"assignee": "capture"}):
        r = ben.patch(f"{API}/goals/{task['id']}", json=body)
        assert error(r) == (403, "not_assignee") and r.json()["error"]["message"] == (
            "This goal is assigned to assistant: only assistant or the owner can hand it back or reassign it"), body
    assert ben.tool("update_goal", goal_id=task["id"], assignee=None)[1]["error"]["code"] == "not_assignee"
    assert ben.patch(f"{API}/goals/{task['id']}", json={"assignee_id": assistant.id, "title": "Book it"}).status_code == 200  # no change
    assert owner.get(f"{GOALS}/{task['id']}").json()["assignee_id"] == assistant.id

    # assistant passes it on: ben gets it, from assistant; then it's ben's to pass on, not assistant's.
    assert assistant.patch(f"{API}/goals/{task['id']}", json={"assignee_id": ben.id}).status_code == 200
    [item] = [i for i in ben.get(f"{API}/inbox").json()["items"] if i["kind"] == "assigned"]
    assert (item["goal_id"], item["author"]) == (task["id"], "assistant")
    assert error(assistant.patch(f"{API}/goals/{task['id']}", json={"assignee_id": capture.id})) == (403, "not_assignee")
    assert ben.patch(f"{API}/goals/{task['id']}", json={"assignee": None}).status_code == 200  # handed back
    # Unassigned, anyone who may write assigns it, by check_assign's rules; and you change any assignment.
    assert capture.patch(f"{API}/goals/{task['id']}", json={"assignee_id": assistant.id}).status_code == 200
    assert owner.patch(f"{GOALS}/{task['id']}", json={"assignee_id": ben.id}).status_code == 200
    assert owner.patch(f"{GOALS}/{task['id']}", json={"assignee": None}).status_code == 200

    # A series: its assignee is series-wide, and an occurrence is judged by it.
    series = goal(owner, title="Standup", horizon="day", date="2026-10-20", recur={"freq": "daily"}, assignee_id=assistant.id)
    occ = f"recurrence:{series['series_id']}:2026-10-21"
    assert error(ben.patch(f"{API}/goals/{occ}", json={"assignee": None})) == (403, "not_assignee")
    assert assistant.patch(f"{API}/goals/{occ}", json={"assignee": None}).status_code == 200


# --- nothing from outside its reach comes along in goal JSON --------------------------------------------------------------


def test_a_parent_outside_its_reach_is_left_out_of_its_goals_everywhere(app, owner, orchestrator, make):
    mine = make("mine", "assigned", "write")
    secret = goal(owner, title="Secret: the merger with Acme")
    task = goal(owner, title="Book the venue", parent_id=secret["id"], assignee_id=mine.id)
    noted = goal(owner, title="Ask @mine about the room", horizon=None, parent_id=secret["id"])
    step = goal(owner, title="Call the castle", horizon=None, parent_id=task["id"])
    owner_view = owner.get(f"{GOALS}/{task['id']}").json()
    assert owner_view["parent"]["title"] == "Secret: the merger with Acme"  # you see it, and an agent that reads all goals

    def hidden(g: dict) -> bool:  # its own structure stays; nothing of the parent comes along
        return g["parent_id"] == secret["id"] and g["parent"] is None and g["in_parent"] is None

    for g in (task, noted):
        assert hidden(mine.get(f"{API}/goals/{g['id']}").json())
        assert hidden(mine.tool("get_goal", goal_id=g["id"])[1])
    window = mine.get(f"{API}/goals", params={"from": "2026-10-19", "to": "2026-10-26", "include": "subtree"}).json()["goals"]
    for found in (window, mine.get(f"{API}/goals", params={"open": True}).json()["goals"],
                  mine.tool("list_goals", open=True)[1]["goals"]):
        assert task["id"] in [g["id"] for g in found] and secret["id"] not in [g["id"] for g in found]
        assert all(hidden(g) for g in found if g["id"] in (task["id"], noted["id"]))
    # A parent in its reach is shown, as before.
    assert mine.get(f"{API}/goals/{step['id']}").json()["parent"]["title"] == "Book the venue"
    # Writes answer ids only, and its run's task is the goal alone.
    assert set(mine.patch(f"{API}/goals/{task['id']}", json={"notes_md": "Booked"}).json()) == {"id", "modified_at"}
    run = run_as(app, owner, orchestrator, mine)
    assert "Secret" not in str(run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"])


def test_it_may_not_time_block_a_goal_it_was_only_mentioned_on(owner, remote, cal, make):
    owner.patch(f"/ui/api/integrations/{cal['id']}/sources/{cal['source']['id']}", json={"time_block": True})
    mine = make("mine", "assigned", "write", "calendar")
    noted = goal(owner, title="Deep work", horizon="day", date="2026-10-21", start_time="13:00", notes_md="@mine join me")
    own = goal(owner, title="Prep work", horizon="day", date="2026-10-21", start_time="09:00", assignee_id=mine.id)
    assert error(mine.post(f"{API}/goals/{noted['id']}/block")) == (403, "mention_only")
    assert by_title(owner, "Deep work") == [] and "Deep work" not in on_server(remote, "Deep work")
    assert mine.post(f"{API}/goals/{own['id']}/block").status_code == 201  # its own goal: as before
