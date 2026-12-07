"""A run's level is what it actually read (ADR 0066 section 4): it starts at what its
bundle hands it and is raised at every read, before the answer leaves, never lowered until it ends.

- The route table (loam.tokens.READS): every route a run's token reaches, and every MCP tool, is in it, and nothing in
  it is stale; one the table misses raises the run to its agent's clearance (fail closed).
- One test per route family: after the answer, the run's level, read from another connection (committed), is the level
  of what it read. GitHub (`repository`) is tests/test_github_read.py's, memory tests/test_memory.py's.
- What isn't a read: a contact moment loam places or leaves to you, a status change.
- A #private goal: every goals route raises a run to `private` where its answer holds one, and only there; what another
  agent led in leaves #private and deleted goals out (the owner, 2026-12-07).
- End to end: the write and send rule on what was read, and the curator's run.
Every name, address and note here is made up."""

import re
from typing import get_args

import pytest

from conftest import cleared
from fake_vault import VaultRemote
from test_caldav import cal, remote  # noqa: F401  (fixtures: a CalDAV calendar, restricted as every new one starts)
from test_ceilings import LEAKS, secret  # noqa: F401  (fixture: a #private goal with a subgoal, a comment, a file and a tag)
from test_event_mentions import new_event
from test_gateway import ME, account, allow, fake, grant, send  # noqa: F401  (fake: the in-memory channel, a fixture)
from test_mcp import API, bearer, goal, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from test_notes import RESULTING, connect
from test_runs import conn  # noqa: F401  (fixture)
from loam import db, inbox, levels, mcp, tokens

UI, INT, AGENTS = "/ui/api", "/ui/api/integrations", "/ui/api/agents"


def agent(app, owner, name: str, *scopes: str, clearance: str | None = None, **more):
    """An agent with a token, at the clearance what it reads needs (conftest.cleared), or at `clearance`."""
    made = owner.post(AGENTS, json=cleared(owner, {"name": name, "scopes": list(scopes), **more} | ({"clearance": clearance} if clearance else {})))
    assert made.status_code == 201, made.text
    a = bearer(app, owner.post(f"{AGENTS}/{made.json()['id']}/tokens").json()["token"])
    a.id = made.json()["id"]
    return a


def level(conn, run) -> tuple[int, str | None]:
    """The run's level and why, as committed: read from the test's own connection, after the answer."""
    return tuple(conn.execute("SELECT level, level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone())


def vault(owner, monkeypatch, name: str, level_: str, **remote_) -> int:
    return connect(owner, VaultRemote(monkeypatch, **remote_), name=name, level=level_)


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


# --- the table ---------------------------------------------------------------------------------------------------------------


def test_every_route_a_run_reaches_and_every_tool_is_in_the_read_table_and_nothing_in_it_is_stale(app):
    """A new agent route that isn't classified fails here (and raises its runs to their clearance until it is)."""
    every = {(m, r.path.removeprefix(tokens.PREFIX)) for r in tokens.api_routes(app) for m in r.methods - {"HEAD"}}
    reachable = {(m, p) for m, p in every if not any(f"{tokens.PREFIX}{p}" == o or f"{tokens.PREFIX}{p}".startswith(f"{o}/") for o in tokens.OWNER_ONLY)}
    assert tokens.NOT_A_RUNS <= every  # the orchestrator's and a push token's: never a run's, and still there
    assert reachable - tokens.NOT_A_RUNS - set(tokens.READS) == set(), "a route a run reaches isn't in loam.tokens.READS"
    assert set(tokens.READS) - reachable == set(), "loam.tokens.READS names a route the app doesn't have"
    for tool in mcp.TOOLS:  # each calls its route (ADR 0007): found by the gate's own match, its path filled in as a call's is
        path = re.sub(r"\{\w+\}", "1", tool.path)
        assert tokens.read_of(tool.method, f"{tokens.PREFIX}{path}") is not None, tool.name
    assert tokens.read_of("POST", tokens.MCP) == "nothing"  # MCP's own endpoint: its tools' routes are levelled
    assert set(get_args(tokens.Read)) == tokens.OWN_READS | set(tokens.ITEM_READS) | {"nothing", "clearance"}
    assert set(tokens.READS.values()) <= set(get_args(tokens.Read))


def test_a_route_the_table_doesnt_classify_raises_the_run_to_its_agents_clearance(app, owner, orchestrator, conn, monkeypatch, caplog):
    keeper = agent(app, owner, "keeper", "read", "contacts", "write")  # private: your contacts
    monkeypatch.setattr(tokens, "_PATTERNS", [p for p in tokens._PATTERNS if not p[1].fullmatch(f"{tokens.PREFIX}/tags")])
    run = run_as(app, owner, orchestrator, keeper)
    assert level(conn, run) == (0, None)
    assert run.get(f"{API}/tags").status_code == 200  # all goals would be restricted: unclassified, it's its clearance
    assert level(conn, run) == (2, "a route loam doesn't classify")
    assert "A run read a route loam doesn't classify: GET /api/v1/tags" in caplog.text


# --- one family each: the run at the level of what it read, committed before the answer -------------------------------------


def test_goals_all_goals_at_your_goals_level_and_your_share_at_standard(app, owner, orchestrator, conn):
    reader, mine = agent(app, owner, "reader", "read", "write"), agent(app, owner, "mine", "assigned", "write")
    g = goal(owner, title="Plan the offsite", assignee_id=mine.id)
    run = run_as(app, owner, orchestrator, reader)
    assert run.get(f"{API}/goals/{g['id']}").status_code == 200 and level(conn, run) == (1, "all goals")
    run = run_as(app, owner, orchestrator, mine)
    assert run.get(f"{API}/goals/{g['id']}").status_code == 200 and level(conn, run) == (0, None)  # your share


@pytest.mark.parametrize("scope, path, own, why", [
    ("contacts", "/contacts", "contacts", "your contacts"),
    ("reading", "/reading/documents", "reading", "your reading library"),
    (None, "/user-md/suggestions", "profile_read", "your profile"),
])
def test_loams_own_sources_at_their_own_levels(app, owner, orchestrator, conn, scope, path, own, why):
    reader = agent(app, owner, "reader", "write", *(["read"] if scope == "contacts" else []), *([scope] if scope else []), clearance="private")
    run = run_as(app, owner, orchestrator, reader)
    assert run.get(f"{API}{path}").status_code == 200, path
    assert level(conn, run) == (levels.rank(levels.own(conn)[own]), why)


def test_a_vault_at_its_level(app, owner, orchestrator, conn, monkeypatch):
    personal = vault(owner, monkeypatch, "Personal", "private")
    reader = agent(app, owner, "reader", "write", vault_grants=[{"vault_id": personal, "level": "read"}])
    run = run_as(app, owner, orchestrator, reader)
    assert run.get(f"{API}/vaults/{personal}/notes/{RESULTING}").status_code == 200
    assert level(conn, run) == (2, "Personal, a private vault")


def test_the_vaults_list_raises_a_run_only_to_a_vault_whose_conflicted_notes_it_names(app, owner, orchestrator, conn, monkeypatch):
    from loam.integrations import vault as vault_kind
    personal = vault(owner, monkeypatch, "Personal", "private")
    reader = agent(app, owner, "reader", "write", vault_grants=[{"vault_id": personal, "level": "read"}])
    run = run_as(app, owner, orchestrator, reader)
    assert run.get(f"{API}/vaults").json()["vaults"][0]["conflicts"] == [] and level(conn, run) == (0, None)  # names and settings
    status = vault_kind.Vault.status
    monkeypatch.setattr(vault_kind.Vault, "status", staticmethod(lambda cursor: status(cursor) | {"conflicts": ["Inbox/Clash.md"]}))
    assert run.get(f"{API}/vaults").json()["vaults"][0]["conflicts"] == ["Inbox/Clash.md"]
    assert level(conn, run) == (2, "Personal, a private vault")


def test_messages_at_their_accounts_level(app, owner, orchestrator, conn):
    reader = agent(app, owner, "reader", "write")
    acct = account(owner, "Work mail", "shared", level="restricted")["id"]
    assert grant(owner, reader, {"account_id": acct, "level": "read"}).status_code == 200
    run = run_as(app, owner, orchestrator, reader)
    assert run.get(f"{API}/messages").status_code == 200
    assert level(conn, run) == (1, "Work mail, a restricted account")


def test_an_event_at_its_calendars_level(app, owner, orchestrator, conn, cal):
    calendar = cal["source"]
    assert owner.patch(f"{INT}/{cal['id']}/sources/{calendar['id']}", json={"level": "private", "code": owner.code()}).status_code == 200
    event = new_event(owner, calendar["id"], path=f"{UI}/events")
    keeper = agent(app, owner, "keeper", "read", "contacts", "write")  # private: it may read a private calendar
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/events/{event['id']}").status_code == 200
    assert level(conn, run) == (2, f"the calendar {calendar['name']}, private")


def test_a_calendar_above_the_clearance_is_never_handed_back_by_a_write_a_goal_or_the_legend(app, owner, orchestrator, conn, cal):
    """A write's answer is a read: an event of a calendar above what the run is handed is 404 to a change (an empty one
    too, which writes nothing) and a delete, a new goal linked to it (`event_id`) is 404, the events' legend leaves the
    calendar out, and an event written up into it answers its id alone. The run isn't raised by any of it. Below the
    clearance, a goal made from an event raises the run to the calendar's level."""
    calendar = cal["source"]
    event = new_event(owner, calendar["id"], path=f"{UI}/events", description="The board's offsite", location="Lisbon")
    assert owner.patch(f"{UI}/levels", json={"goals": "standard", "code": owner.code()}).status_code == 200  # goals raise nothing here
    planner = agent(app, owner, "planner", "read", "calendar", "write", clearance="restricted")
    assert owner.patch(f"{INT}/{cal['id']}/sources/{calendar['id']}", json={"level": "private", "code": owner.code()}).status_code == 200
    run = run_as(app, owner, orchestrator, planner)
    for r in (run.patch(f"{API}/events/{event['id']}", json={}), run.delete(f"{API}/events/{event['id']}"),
              run.post(f"{API}/goals", json={"title": "Prepare", "event_id": event["id"]})):
        assert error(r) == (404, "not_found") and "Lisbon" not in r.text, r.text
    listed = run.get(f"{API}/events", params={"from": "2026-10-19", "to": "2026-10-26"}).json()
    assert listed["events"] == [] and calendar["id"] not in [c["source_id"] for c in listed["calendars"]]
    up = run.post(f"{API}/events", json={"source_id": calendar["id"], "title": "Hold the date", "start": "2026-10-22T15:00:00+02:00"})
    assert up.status_code == 201 and set(up.json()) == {"id", "modified_at"}, up.text  # written up: its id alone
    assert level(conn, run) == (0, None)
    assert owner.patch(f"{INT}/{cal['id']}/sources/{calendar['id']}", json={"level": "restricted", "code": owner.code()}).status_code == 200
    made = run.post(f"{API}/goals", json={"title": "Prepare", "event_id": event["id"]})
    assert made.status_code == 201, made.text
    assert level(conn, run) == (1, f"the calendar {calendar['name']}, restricted")


def test_a_chat_refuses_a_conversation_above_the_agents_clearance_whatever_its_definition_names(app, owner, orchestrator, conn, cal):
    """A source above an agent's clearance is dormant and counts nowhere (agents.reach): here a calendar raised to
    `private` under `read`. A `private` conversation can't be addressed to that agent."""
    from loam import agents
    reader = agent(app, owner, "reader", "read", "write")  # restricted
    calendar = cal["source"]
    assert owner.patch(f"{INT}/{cal['id']}/sources/{calendar['id']}", json={"level": "private", "code": owner.code()}).status_code == 200
    assert agents.level_of(conn, reader.id) == (1, "all goals")
    made = owner.post(f"{UI}/chat/conversations", json={"agent_id": reader.id, "text": "Hello"})
    assert made.status_code == 201, made.text
    conversation = made.json()["id"]
    with db.write(conn):
        conn.execute("UPDATE conversation SET level = 2 WHERE id = ?", (conversation,))  # a private note was added to it
    refused = owner.post(f"{UI}/chat/conversations/{conversation}/messages", json={"text": "And this?"})
    assert error(refused) == (409, "conversation_restricted"), refused.text


def test_an_inbox_item_at_its_mark(app, owner, orchestrator, conn):
    target = agent(app, owner, "target", "assigned", "write", clearance="restricted")
    persona = agent(app, owner, "persona", "read", "write")  # reads all goals: what it writes is marked restricted
    g = goal(owner, title="Plan the offsite", assignee_id=target.id)
    run = run_as(app, owner, orchestrator, target)
    assert run.post(f"{API}/inbox/{run.get(f'{API}/inbox').json()['items'][0]['id']}/done").status_code == 200
    assert level(conn, run) == (0, None)  # your assignment: your share
    assert persona.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "@target the venue is booked"}).status_code == 201
    items = run.get(f"{API}/inbox").json()["items"]
    assert [i["level"] for i in items] == ["restricted"] and level(conn, run) == (1, "an inbox item it read")


def test_search_at_the_highest_level_among_its_hits(app, owner, orchestrator, conn):
    assert owner.post(f"{UI}/contacts", json={"name": "Ana Novak"}).status_code == 201
    keeper = agent(app, owner, "keeper", "read", "contacts", "write")
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/search", params={"q": "zebra"}).status_code == 200 and level(conn, run) == (0, None)  # no hit: nothing read
    assert run.get(f"{API}/search", params={"q": "Novak"}).status_code == 200
    assert level(conn, run) == (2, "your contacts")


def test_a_route_that_reads_across_your_sources_raises_the_run_to_its_clearance(app, owner, orchestrator, conn):
    writer = agent(app, owner, "writer", "read", "reading", "write")  # restricted
    run = run_as(app, owner, orchestrator, writer)
    assert run.get(f"{API}/briefing/inputs").status_code == 200
    assert level(conn, run) == (1, "a route that reads across your sources")


def test_a_run_starts_at_what_its_bundle_hands_it(app, owner, orchestrator, conn):
    """No profile and a task you assigned (your share): `standard`. Tasks from all goals: your goals' level."""
    mine, reader = agent(app, owner, "mine", "assigned", "write", clearance="restricted"), agent(app, owner, "reader", "read", "write")
    goal(owner, title="Book the venue", assignee_id=mine.id)
    goal(owner, title="Plan the agenda", assignee_id=reader.id)
    for who, task, want in ((mine, "Book the venue", (0, None)), (reader, "Plan the agenda", (1, "all goals"))):
        run = run_as(app, owner, orchestrator, who)
        assert level(conn, run) == (0, None)  # USER.md is empty: nothing handed yet
        bundle = run.get(f"{API}/runs/{run.run_id}/bundle")
        assert bundle.status_code == 200 and task in bundle.text
        assert level(conn, run) == want, task


# --- what isn't a read -------------------------------------------------------------------------------------------------------


def test_a_contact_moment_reads_no_contact_unless_the_agent_picks_one(app, owner, orchestrator, conn):
    """Placed by loam (a match, a new contact) or left to you (202): what happened, or the decision's id, and the run
    isn't raised. Only the 409 that hands the agent the candidates raises it to your contacts' level. You see every
    candidate in Needs you."""
    for name in ("Ana Novak", "Ana Petrović"):
        assert owner.post(f"{UI}/contacts", json={"name": name, "email": f"{name.split()[1].lower()}@example.org"}).status_code == 201
    curator = agent(app, owner, "curator", "read", "contacts", "write")
    run = run_as(app, owner, orchestrator, curator)
    moment = {"text": "Met at the fair", "tag": "work", "source": {"kind": "goal", "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}}
    placed = run.post(f"{API}/contacts/moments", json=moment | {"name": "Ana Novak", "email": "novak@example.org"})
    assert placed.status_code == 201 and placed.json() == {"matched": "email", "added": True, "tags_added": ["work"]}
    made = run.post(f"{API}/contacts/moments", json=moment | {"name": "Ben Example"})
    assert made.status_code == 201 and made.json() == {"matched": "created", "added": True, "tags_added": ["work"]}
    asked = run.post(f"{API}/contacts/moments", json=moment | {"name": "Ana"})
    assert asked.status_code == 202 and set(asked.json()) == {"review_id", "message"}
    assert level(conn, run) == (0, None)
    [review] = owner.get(f"{UI}/contact-reviews").json()["reviews"]
    assert review["id"] == asked.json()["review_id"] and sorted(c["name"] for c in review["candidates"]) == ["Ana Novak", "Ana Petrović"]
    assert {"email", "company", "last_contact"} <= set(review["candidates"][0])  # in full, for you
    picked = run.post(f"{API}/contacts/moments", json=moment | {"name": "Ana", "text": "Called", "ask_owner": False})
    assert error(picked) == (409, "ambiguous") and len(picked.json()["candidates"]) == 2
    assert level(conn, run) == (2, "your contacts")


def test_a_private_run_marks_its_own_task_done_but_changes_no_title(app, owner, orchestrator, conn):
    """A status change (done_date alone, goals.STATUS) carries no content; a title is content, at your goals' level."""
    keeper = agent(app, owner, "keeper", "read", "contacts", "write")
    g = goal(owner, title="Call the venue", assignee_id=keeper.id)
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/contacts").status_code == 200 and level(conn, run)[0] == 2  # private
    done = run.patch(f"{API}/goals/{g['id']}", json={"done_date": "2026-10-20"})
    assert done.status_code == 200 and done.json()["done_date"] == "2026-10-20"
    assert run.patch(f"{API}/goals/{g['id']}", json={"done_date": None}).json()["done_date"] is None  # and not done again
    for change in ({"title": "Call the venue about Ana"}, {"done_date": "2026-10-20", "notes_md": "Ana Novak confirmed"}):
        refused = run.patch(f"{API}/goals/{g['id']}", json=change)
        assert error(refused) == (403, "level") and "your goals is restricted" in refused.json()["error"]["message"], change
    assert owner.get(f"{UI}/goals/{g['id']}").json()["title"] == "Call the venue"


# --- end to end --------------------------------------------------------------------------------------------------------------


@pytest.fixture
def vaults(owner, monkeypatch) -> dict[str, int]:
    """Personal (private: only you read it) and Work (restricted: colleagues read it)."""
    personal = vault(owner, monkeypatch, "Personal", "private")
    work = vault(owner, monkeypatch, "Work", "restricted", url="https://github.test/work-account/notes.git", token="github_pat_11WORK0000",
                 env="TEST_WORK_TOKEN")
    return {"personal": personal, "work": work}


def test_a_run_writes_where_what_it_read_may_go_and_a_source_lowered_mid_run_lowers_nothing(app, owner, orchestrator, conn, vaults):
    writer = agent(app, owner, "writer", "write", vault_grants=[{"vault_id": vaults["personal"], "level": "read"},
                                                                 {"vault_id": vaults["work"], "level": "write"}])
    run = run_as(app, owner, orchestrator, writer)
    assert run.get(f"{API}/vaults/{vaults['personal']}/notes/{RESULTING}").status_code == 200  # private
    refused = run.put(f"{API}/vaults/{vaults['work']}/notes/Copied.md", json={"body": "Judging a decision by its outcome."})
    assert error(refused) == (403, "level") and "writer read Personal, a private vault" in refused.json()["error"]["message"]
    config = owner.get(f"{INT}/{vaults['personal']}").json()["config"]
    lowered = owner.patch(f"{INT}/{vaults['personal']}", json={"config": config | {"level": "restricted"}, "code": owner.code()})
    assert lowered.status_code == 200, lowered.text
    assert level(conn, run) == (2, "Personal, a private vault")  # what it read stays read
    assert error(run.put(f"{API}/vaults/{vaults['work']}/notes/Copied.md", json={"body": "x"})) == (403, "level")
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})

    run = run_as(app, owner, orchestrator, writer)  # reads only restricted data: writes there
    assert run.get(f"{API}/vaults/{vaults['work']}/notes/{RESULTING}").status_code == 200
    assert run.put(f"{API}/vaults/{vaults['work']}/notes/Copied.md", json={"body": "Judging a decision by its outcome."}).status_code == 201
    assert level(conn, run) == (1, "Work, a restricted vault")


def test_a_run_that_read_only_standard_data_sends_to_a_stranger(app, owner, orchestrator, conn):
    sender = agent(app, owner, "sender", "write")
    allow(owner, sender.id, "ana@example.net")
    mailbox = account(owner, "sender@", "agent", agent_id=sender.id)["id"]  # standard
    assert grant(owner, sender, {"account_id": mailbox, "level": "send"}).status_code == 200
    run = run_as(app, owner, orchestrator, sender)
    assert run.get(f"{API}/messages").status_code == 200 and level(conn, run) == (0, None)
    assert send(run, mailbox, "ana@example.net").status_code == 200


def test_the_curator_reads_restricted_notes_logs_moments_writes_marks_done_and_stays_restricted(app, owner, orchestrator, conn, vaults):
    """The owner's case (2026-12-01): a curator reads restricted notes, logs a moment loam places and one it leaves to
    you, writes a restricted vault, marks its task done and clears its inbox item. Every step succeeds; the run is
    `restricted` from its first read to its end."""
    for name in ("Ana Novak", "Ana Petrović"):
        assert owner.post(f"{UI}/contacts", json={"name": name}).status_code == 201
    curator = agent(app, owner, "curator", "read", "contacts", "write", vault_grants=[{"vault_id": vaults["work"], "level": "write"}])
    task = goal(owner, title="File the week's meeting notes", assignee_id=curator.id)
    run = run_as(app, owner, orchestrator, curator)
    assert run.get(f"{API}/vaults/{vaults['work']}/notes/{RESULTING}").status_code == 200
    assert level(conn, run) == (1, "Work, a restricted vault")
    source = {"kind": "note", "vault_id": vaults["work"], "path": RESULTING, "sha": "a" * 40}
    moment = {"text": "Presented the Q4 numbers", "tag": "work", "source": source}
    assert run.post(f"{API}/contacts/moments", json=moment | {"name": "Ben Example"}).status_code == 201  # placed: a new contact
    assert run.post(f"{API}/contacts/moments", json=moment | {"name": "Ana"}).status_code == 202  # yours to decide
    wrote = run.put(f"{API}/vaults/{vaults['work']}/notes/Meetings/Q4.md", json={"body": "Ben Example presented the Q4 numbers."})
    assert wrote.status_code == 201, wrote.text
    assert run.patch(f"{API}/goals/{task['id']}", json={"done_date": "2026-10-20"}).status_code == 200
    [item] = run.get(f"{API}/inbox").json()["items"]
    assert run.post(f"{API}/inbox/{item['id']}/done").status_code == 200
    assert level(conn, run) == (1, "Work, a restricted vault")


# --- a #private goal: the run raised where an answer holds one, and only there (the owner, 2026-12-07) ----------------------


GOAL_READS = {k for k, read in tokens.READS.items() if read in ("goals", "search", "bundle")}


def test_every_goals_route_raises_a_private_run_where_its_answer_holds_a_private_goal_and_only_there(app, owner, orchestrator, conn, cal,
                                                                                                     secret):
    """Every route the table classifies `goals`, `search` or `bundle`, called for a run of an agent cleared `private`,
    once on the #private goal (its ids, its comment's and file's, a search that finds it) and once on an ordinary goal,
    the run put back at `standard` before each call: an answer that names any of the #private goal raises it to
    `private`, and one that names none of it doesn't, though the #private goal is there. An empty answer, or a refusal
    other than the `404` an unknown id gets, says the goal is there: it answers the goal too (a #private leaf's
    children, a #private series' history, `403 not_assignee` naming its assignee, `422` naming the day it would move to,
    `403 owner_only`); an ordinary goal's refusal and an unknown id's `404` don't. A goals route that hands one out
    without raising its run fails here, and so does one this walk doesn't call. The time-block calendar is `private`,
    so a block of the #private goal is written and answered."""
    s = cal["source"]
    assert owner.patch(f"{INT}/{cal['id']}/sources/{s['id']}", json={"time_block": True, "level": "private", "code": owner.code()}).status_code == 200
    keeper = agent(app, owner, "keeper", "read", "write", "calendar", clearance="private")
    helper = agent(app, owner, "helper", "assigned", "write", clearance="private")
    low = agent(app, owner, "low", "assigned", "write", clearance="restricted")
    plain = goal(owner, title="Book the venue", tags=["offsite"])
    plain |= {"comment": owner.post(f"{UI}/goals/{plain['id']}/comments", json={"body_md": "The venue holds the date"}).json()["id"],
              "attachment": owner.post(f"{UI}/goals/{plain['id']}/attachments", files={"file": ("venue.txt", b"Venue", "text/plain")}).json()["id"]}
    run = run_as(app, owner, orchestrator, keeper)
    named_ids = (secret["id"], secret["sub"], secret["comment"], secret["attachment"])
    called, wrong, on_secret = set(), [], False

    def call(method: str, template: str, ids: dict, held: bool = False, **kw):
        with db.write(conn):
            conn.execute("UPDATE agent_run SET level = 0, level_why = NULL WHERE id = ?", (run.run_id,))
        r = run.request(method, API + re.sub(r"\{(\w+)\}", lambda m: ids[m[1]], template), **kw)
        text = r.text + r.headers.get("content-disposition", "")
        named = held or any(leak in text for leak in LEAKS) or (r.status_code < 300 and any(i in text for i in named_ids)) \
            or (on_secret and r.status_code >= 400 and r.status_code != 404)  # a refusal an unknown id wouldn't get
        if named != (level(conn, run)[0] == 2):
            wrong.append(f"{method} {template} {ids['goal_id'][-4:]}: {r.status_code}, named {named}, at {level(conn, run)} {r.text[:120]}")
        called.add((method, template))
        return r

    for g, q in ((plain, "venue"), (secret, "Zebra")):
        on_secret = g is secret
        ids = {"goal_id": g["id"], "attachment_id": g["attachment"], "comment_id": g["comment"], "run_id": str(run.run_id)}
        for method, template in sorted(GOAL_READS):
            if method == "GET":
                call(method, template, ids, params={"q": q})
        call("POST", "/goals", ids, json={"title": f"{q}: call ahead", "parent_id": g["id"]})
        call("PATCH", "/goals/{goal_id}", ids, json={"notes_md": f"{q}: confirmed"})
        call("POST", "/goals/{goal_id}/move", ids, json={"horizon": "day", "date": "2026-10-21"})
        call("POST", "/goals/{goal_id}/plan-again", ids, json={"horizon": "day", "date": "2026-10-22"})
        call("POST", "/goals/{goal_id}/block", ids)
        file = call("POST", "/goals/{goal_id}/attachments", ids, files={"file": (f"{q}.txt", b"x", "text/plain")}).json()
        comment = call("POST", "/goals/{goal_id}/comments", ids, json={"body_md": f"{q}: noted"}).json()
        ids |= {"comment_id": comment["id"], "attachment_id": file["id"]}
        call("PATCH", "/comments/{comment_id}", ids, json={"body_md": f"{q}: noted again"})
        call("DELETE", "/comments/{comment_id}", ids)
        call("DELETE", "/attachments/{attachment_id}", ids)
        call("DELETE", "/goals/{goal_id}", ids)
        call("POST", "/goals/{goal_id}/restore", ids)
    leaf = goal(owner, title="Zebra: the follow-up", private=True)
    call("GET", "/goals", {"goal_id": leaf["id"]}, held=True, params={"parent_id": leaf["id"]})  # no children: still there
    series = goal(owner, title="Zebra: the weekly check", private=True, recur={"freq": "weekly"})
    call("GET", "/goals/{goal_id}/history", {"goal_id": series["id"]}, held=True)
    theirs = {"goal_id": goal(owner, title="Zebra: the helper's call", private=True, assignee_id=helper.id)["id"]}
    for change in ({"done_date": "2026-10-20"}, {"assignee_id": None}):
        assert error(call("PATCH", "/goals/{goal_id}", theirs, json=change)) == (403, "not_assignee"), change
    assert error(call("PATCH", "/goals/{goal_id}", theirs, json={"private": False})) == (403, "level")  # "This goal is #private"
    weekly = {"recur": {"freq": "weekly", "days": ["fri"]}}  # it would move a goal done on a Wednesday: the refusal names the day
    for title, ordinary in (("Zebra: the first visit", False), ("The first rehearsal", True)):
        on_secret = not ordinary  # an ordinary goal's refusals raise nothing
        done = {"goal_id": goal(owner, title=title, date="2026-10-21", done_date="2026-10-21", private=not ordinary)["id"]}
        assert error(call("PATCH", "/goals/{goal_id}", done, json=weekly))[0] == 422
        assert error(call("PATCH", "/goals/{goal_id}", done, json={"ceiling": "restricted"})) == (403, "owner_only")
    on_secret = True  # a comment's and a file's refusals on it too: yours to edit, an id another file has
    ids = {"goal_id": secret["id"], "comment_id": secret["comment"]}
    assert call("PATCH", "/comments/{comment_id}", ids, json={"body_md": "x"}).status_code == 403
    taken = call("POST", "/goals/{goal_id}/attachments", ids, files={"file": ("x.txt", b"x", "text/plain")}, data={"id": plain["attachment"]})
    assert error(taken) == (409, "id_taken"), taken.text
    deepest = secret["id"]  # a #private parent named in a body: a refusal past its 404 says what it can't take
    for depth in range(3):
        deepest = owner.post(f"{UI}/goals", json={"title": f"Zebra: step {depth + 1}", "parent_id": deepest}).json()["id"]
    plain_ids, root = {"goal_id": plain["id"]}, inbox.thread_of(series["id"])  # the series by its first row's id
    for method, template, ids, body in (
            ("POST", "/goals", {"goal_id": root}, {"title": "x", "parent_id": root}),  # a repeating goal's subgoal
            ("POST", "/goals", {"goal_id": deepest}, {"title": "x", "parent_id": deepest}),  # too deep
            ("POST", "/goals", {"goal_id": secret["id"]}, {"title": "x", "parent_id": secret["id"], "assignee_id": low.id}),  # low's clearance
            ("PATCH", "/goals/{goal_id}", plain_ids, {"parent_id": root}),
            ("POST", "/goals/{goal_id}/move", plain_ids, {"parent_id": root})):
        assert call(method, template, ids, json=body).status_code == 422, (method, body)
    # an unknown id's 404 raises nothing
    assert error(call("PATCH", "/goals/{goal_id}", {"goal_id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}, json={"title": "x"})) == (404, "not_found")
    assert wrong == []
    assert GOAL_READS - called == set(), "a goals route this walk doesn't call"


def test_a_private_task_in_the_bundle_raises_the_run_and_its_answers_alone_do(app, owner, orchestrator, conn):
    """The bundle hands a #private task: `private` ("a #private goal"). The agent's next run reads an ordinary goal at
    your goals' level, though the #private task is still its own."""
    keeper = agent(app, owner, "keeper", "read", "write", clearance="private")
    goal(owner, title="Zebra clinic appointment", assignee_id=keeper.id, private=True)
    plain = goal(owner, title="Book the venue")
    run = run_as(app, owner, orchestrator, keeper)
    assert "Zebra clinic" in run.get(f"{API}/runs/{run.run_id}/bundle").text and level(conn, run) == (2, "a #private goal")
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    owner.post(f"{AGENTS}/{keeper.id}/run-now")
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/goals/{plain['id']}").status_code == 200 and level(conn, run) == (1, "all goals")


def test_what_another_agent_led_in_leaves_out_private_and_deleted_goals(app, owner, orchestrator, conn):
    """The owner's case (2026-12-07): a worker at `private` files #private goals for its persona, which is cleared
    `private` and reads all goals; the assignments, marked `private`, stay its own when done. They lead nothing in, nor
    does a marked assignment on a goal deleted since, for `read` (every goal) or a reach: the persona's next run reads an
    ordinary goal at your goals' level. A marked one on a live, unmarked goal still does."""
    from loam import goals
    persona = agent(app, owner, "persona", "read", "write", clearance="private")
    asked = goal(owner, title="Needs the owner: the budget", assignee_id=persona.id, private=True)
    gone = goal(owner, title="An old plan", assignee_id=persona.id)
    plain = goal(owner, title="Book the venue", assignee_id=persona.id)
    assert owner.post(f"{UI}/goals/{asked['id']}/comments", json={"body_md": "@persona see the figures"}).status_code == 201
    assert owner.delete(f"{UI}/goals/{gone['id']}").status_code == 204
    with db.write(conn):  # as the worker's `private` run would have marked them
        n = conn.execute("UPDATE inbox_item SET level = 2 WHERE agent_id = ? AND goal_id IN (?, ?)",
                         (persona.id, asked["id"], gone["id"])).rowcount
        conn.execute("UPDATE inbox_item SET done_at = created_at WHERE agent_id = ?", (persona.id,))
    assert n == 3  # the assignment and the mention on the #private goal, the deleted goal's assignment
    for scope in (None, goals.reach(conn, persona.id)):
        assert goals.led_level(conn, persona.id, scope) == 0
    run = run_as(app, owner, orchestrator, persona)
    assert run.get(f"{API}/goals/{plain['id']}").status_code == 200 and level(conn, run) == (1, "all goals")
    with db.write(conn):
        conn.execute("UPDATE inbox_item SET level = 2 WHERE agent_id = ? AND goal_id = ?", (persona.id, plain["id"]))
    for scope in (None, goals.reach(conn, persona.id)):
        assert goals.led_level(conn, persona.id, scope) == 2
