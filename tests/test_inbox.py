"""The agent inbox: mentions, replies and assignments; who may reach whom and the chain depth; the cursor and
done; the inbox trigger; and the daily run cap. The runner's side (LOAM_URL and LOAM_TOKEN for claude only)
is in tests/test_runner.py."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from loam import bundle, inbox, mcp, runs, secrets, tokens
from loam.http import get_today

GOALS, AGENTS, API = "/ui/api/goals", "/ui/api/agents", "/api/v1"
DAY = {"horizon": "day", "date": "2026-10-20"}
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def setup(app, monkeypatch):
    app.dependency_overrides[get_today] = lambda: date(2026, 10, 20)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(secrets, "_known", set())


def bearer(app, token: str) -> TestClient:
    return TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def make(app, owner):
    """make(name, **fields) → a client acting as a new agent (read and write) through a token of its own; .id is its id."""
    def new(name: str, **fields) -> TestClient:
        made = owner.post(AGENTS, json={"name": name, "scopes": ["read", "write"], **fields})
        assert made.status_code == 201, made.text
        c = bearer(app, owner.post(f"{AGENTS}/{made.json()['id']}/tokens").json()["token"])
        c.id = made.json()["id"]
        return c
    return new


@pytest.fixture
def orchestrator(app, owner):
    return bearer(app, owner.post("/ui/api/orchestrator/tokens").json()["token"])


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = datetime.now(UTC)
    c = Clock()
    monkeypatch.setattr(runs, "_now", lambda: c.now)
    monkeypatch.setattr(tokens, "_now", lambda: c.now)
    return c


def items(agent: TestClient, since: int = 0) -> list[tuple]:
    r = agent.get(f"{API}/inbox", params={"since": since})
    assert r.status_code == 200, r.text
    return [(i["kind"], i["source"], i["author"], i["excerpt"]) for i in r.json()["items"]]


def goal(client, path: str = GOALS, **body) -> dict:
    r = client.post(path, json={"title": "Lunch", **DAY, **body})
    assert r.status_code == 201, r.text
    return r.json()


def comment(client, goal_id: str, text: str, path: str = "/ui/api") -> dict:
    r = client.post(f"{path}/goals/{goal_id}/comments", json={"body_md": text})
    assert r.status_code == 201, r.text
    return r.json()


def due(orchestrator) -> list[tuple[str, str]]:
    return [(d["name"], d["trigger"]) for d in orchestrator.get(f"{API}/runs/due").json()["due"]]


# --- Mentions -----------------------------------------------------------------------------------------------

def test_mentions_in_a_title_notes_and_a_comment_each_count_once(owner, make):
    test = make("test")
    g = goal(owner, title="Lunch with @TEST", notes_md="@test too")  # one write: one item
    owner.patch(f"{GOALS}/{g['id']}", json={"notes_md": "Agenda\n@test can you find a place?\nThanks"})  # known already
    owner.patch(f"{GOALS}/{g['id']}", json={"title": "Lunch"})
    other = goal(owner, title="Lunch again")
    owner.patch(f"{GOALS}/{other['id']}", json={"notes_md": "Agenda\n@test can you find a place?\nThanks"})
    c = comment(owner, g["id"], "@test can you find this?")
    listed = test.get(f"{API}/inbox").json()["items"]
    assert [(i["kind"], i["source"], i["excerpt"]) for i in listed] == [
        ("mention", "goal", "Lunch with @TEST"), ("mention", "goal", "@test can you find a place?"),
        ("mention", "comment", "@test can you find this?")]
    first = listed[2]
    assert listed[1]["goal_id"] == other["id"]
    assert (first["goal_id"], first["comment_id"], first["author"], first["author_id"], first["provenance"], first["chain_depth"]) == \
        (g["id"], c["id"], "me", 0, "owner", 0)

    # Edits that keep the mention add nothing; a new mention in another field does.
    owner.patch(f"{GOALS}/{g['id']}", json={"title": "Lunch with @test today", "notes_md": "@test can you find a place?"})
    owner.patch(f"/ui/api/comments/{c['id']}", json={"body_md": "@test can you find this? Edited."})
    assert len(items(test)) == 3
    bob = make("bob")
    owner.patch(f"/ui/api/comments/{c['id']}", json={"body_md": "@test and @bob, can you find this?"})
    assert items(bob) == [("mention", "comment", "me", "@test and @bob, can you find this?")]


def test_nobody_addresses_and_an_agents_own_writes_make_no_items(owner, make):
    test = make("test")
    g = goal(owner, title="Mail a@test.ch about @nobody", notes_md="test@example.com, @tests, x@test")
    comment(owner, g["id"], "Write to owner@test.ch")
    mine = goal(test, f"{API}/goals", title="Note to @test self")
    comment(test, mine["id"], "@test remember this", API)
    comment(test, g["id"], "I'll look at it @TEST", API)
    assert items(test) == []


def test_a_rename_keeps_what_was_found_and_the_new_name_matches(owner, make):
    test = make("test")
    g = goal(owner, title="Ask @test")
    owner.patch(f"{AGENTS}/{test.id}", json={"name": "tess"})
    owner.patch(f"{GOALS}/{g['id']}", json={"title": "Ask @tess"})  # the same agent, the same place: nothing new
    assert len(items(test)) == 1
    comment(owner, g["id"], "@test? @TESS!")  # only today's name counts
    assert items(test)[-1] == ("mention", "comment", "me", "@test? @TESS!")
    assert len(items(test)) == 2


def test_a_mention_on_a_recurring_goal_counts_once_for_the_series(owner, make):
    test = make("test")
    occ = goal(owner, title="Standup @test", recur={"freq": "daily"})
    owner.patch(f"{GOALS}/{occ['id'].replace('2026-10-20', '2026-10-21')}", json={"title": "Standup with @test, longer"})
    assert len(items(test)) == 1


# --- Replies and following ----------------------------------------------------------------------------------

def test_replies_reach_agents_following_the_thread_until_the_goal_is_done(owner, make):
    test, bob, carl, dora = make("test"), make("bob"), make("carl"), make("dora")
    g = goal(test, f"{API}/goals", title="Lunch")       # test created it
    comment(test, g["id"], "What should we eat for lunch?", API)
    comment(owner, g["id"], "Hey @bob, any idea?")       # bob is mentioned
    owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": carl.id})  # carl is assigned
    comment(owner, g["id"], "Let's just have a sandwich.")
    assert items(test) == [("reply", "comment", "me", "Hey @bob, any idea?"), ("reply", "comment", "me", "Let's just have a sandwich.")]
    assert items(bob)[-1] == ("reply", "comment", "me", "Let's just have a sandwich.")
    assert items(carl) == [("assigned", "goal", "me", "Lunch"), ("reply", "comment", "me", "Let's just have a sandwich.")]
    assert items(dora) == []  # not part of it

    comment(bob, g["id"], "Sandwich it is", API)  # an agent's reply reaches the others, not itself
    assert items(test)[-1][:3] == ("reply", "comment", "bob") and items(carl)[-1][:3] == ("reply", "comment", "bob")
    assert items(bob)[-1][3] == "Let's just have a sandwich."

    owner.patch(f"{GOALS}/{g['id']}", json={"done_date": "2026-10-20"})
    comment(owner, g["id"], "Done, thanks")
    assert "Done, thanks" not in str(items(test)) + str(items(bob)) + str(items(carl))
    owner.patch(f"{GOALS}/{g['id']}", json={"done_date": None})  # reopened: following comes back
    comment(owner, g["id"], "One more thing")
    assert items(test)[-1][3] == items(carl)[-1][3] == "One more thing"


def test_a_deleted_goal_has_no_thread_and_a_restore_brings_it_back(owner, make):
    test = make("test")
    g = goal(owner, title="Plan @test")
    owner.delete(f"{GOALS}/{g['id']}")
    assert owner.post(f"{GOALS}/{g['id']}/comments", json={"body_md": "hello"}).status_code == 404
    owner.post(f"{GOALS}/{g['id']}/restore")
    comment(owner, g["id"], "Back again")
    assert items(test)[-1] == ("reply", "comment", "me", "Back again")


# --- Assigned -----------------------------------------------------------------------------------------------

def test_assigning_a_goal_puts_it_in_the_agents_inbox_once(owner, make):
    test, bob = make("test"), make("bob")
    g = goal(owner, title="Book the room @test", assignee_id=test.id)
    assert items(test) == [("assigned", "goal", "me", "Book the room @test")]  # assigned wins over the mention
    owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": test.id, "color": "#df496d"})  # no change of assignee
    assert len(items(test)) == 1
    owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": bob.id})
    item = bob.get(f"{API}/inbox").json()["items"][0]
    assert (item["kind"], item["goal_id"], item["comment_id"], item["source"]) == ("assigned", g["id"], None, "goal")
    owner.patch(f"{GOALS}/{g['id']}", json={"assignee": None})
    assert len(items(bob)) == 1 and len(items(test)) == 1
    goal(bob, f"{API}/goals", title="For test", assignee_id=test.id)  # an agent assigning another
    assert items(test)[-1][:3] == ("assigned", "goal", "bob")


# --- The cursor, done and access ----------------------------------------------------------------------------

def test_the_cursor_lists_an_item_once_and_done_takes_it_off(owner, make):
    test = make("test")
    g = goal(owner)
    comment(owner, g["id"], "@test can you find this?")
    first = test.get(f"{API}/inbox").json()
    assert len(first["items"]) == 1 and first["cursor"] == first["items"][0]["id"]
    again = test.get(f"{API}/inbox", params={"since": first["cursor"]}).json()
    assert again == {"items": [], "cursor": first["cursor"], "more": False}
    comment(owner, g["id"], "@test and this?")
    newer = test.get(f"{API}/inbox", params={"since": first["cursor"]}).json()["items"]
    assert [i["excerpt"] for i in newer] == ["@test and this?"]

    done = test.post(f"{API}/inbox/{first['items'][0]['id']}/done")
    assert done.status_code == 200 and done.json()["done_at"]
    assert test.post(f"{API}/inbox/{first['items'][0]['id']}/done").json()["done_at"] == done.json()["done_at"]  # harmless again
    assert [i["excerpt"] for i in test.get(f"{API}/inbox").json()["items"]] == ["@test and this?"]
    assert test.get(f"{API}/inbox", params={"since": -1}).status_code == 422


def test_an_agent_reads_and_marks_only_its_own_inbox(app, owner, make):
    test, bob = make("test"), make("bob")
    comment(owner, goal(owner)["id"], "@test only")
    item = test.get(f"{API}/inbox").json()["items"][0]
    assert bob.get(f"{API}/inbox").json()["items"] == []
    assert bob.post(f"{API}/inbox/{item['id']}/done").status_code == 404  # someone else's is as good as none
    assert test.get(f"{API}/inbox").json()["items"][0]["done_at"] is None
    assert owner.get("/ui/api/inbox").status_code == 404  # you have no inbox; agents only
    assert TestClient(app, base_url=BASE).get(f"{API}/inbox").status_code == 401
    reader = owner.post(AGENTS, json={"name": "reader", "scopes": ["read"]}).json()
    as_reader = bearer(app, owner.post(f"{AGENTS}/{reader['id']}/tokens").json()["token"])
    assert as_reader.post(f"{API}/inbox/{item['id']}/done").json()["error"]["code"] == "scope"


# --- Who may trigger whom: chain depth ----------------------------------------------------------------------

def run_as(app, owner, orchestrator, agent: TestClient) -> TestClient:
    """Start the agent's due run, as the orchestrator would; a client acting with its run token, with .run_id."""
    r = orchestrator.post(f"{API}/agents/{agent.id}/runs")
    assert r.status_code == 201, r.text
    c = bearer(app, r.json()["run_token"])
    c.run_id = r.json()["run_id"]
    return c


def test_a_chain_of_agents_stops_at_depth_3(app, owner, orchestrator, make):
    a, b, c = make("ann"), make("ben"), make("cy")
    g = goal(owner, title="Plan the offsite", assignee_id=a.id)       # depth 0: yours
    assert due(orchestrator) == [("ann", "inbox")]
    as_a = run_as(app, owner, orchestrator, a)
    comment(as_a, g["id"], "@ben please book a venue", API)          # depth 1
    as_b = run_as(app, owner, orchestrator, b)
    comment(as_b, g["id"], "@cy can you check the budget?", API)      # depth 2
    as_c = run_as(app, owner, orchestrator, c)
    comment(as_c, g["id"], "@ann the budget is fine", API)            # would be 3: not created
    depths = {name: [i["chain_depth"] for i in x.get(f"{API}/inbox").json()["items"]] for name, x in (("ann", a), ("ben", b), ("cy", c))}
    assert depths == {"ann": [0, 2], "ben": [1], "cy": [2]}            # ann's 2: ben's reply on a thread she follows
    assert [i["excerpt"] for i in a.get(f"{API}/inbox").json()["items"]][-1] == "@cy can you check the budget?"
    assert b.get(f"{API}/inbox").json()["items"][-1]["excerpt"] == "@ben please book a venue"  # nothing from cy reached ben

    # A token outside a run writes at depth 1; you always at 0.
    comment(c, g["id"], "@ben outside a run", API)
    comment(owner, g["id"], "@ben from me")
    assert [i["chain_depth"] for i in b.get(f"{API}/inbox").json()["items"]][-2:] == [1, 0]


# --- The inbox trigger --------------------------------------------------------------------------------------

def test_new_items_make_an_agent_due_until_a_run_starts(app, owner, orchestrator, make):
    test = make("test")
    assert due(orchestrator) == []
    g = goal(owner)
    comment(owner, g["id"], "@test one")
    comment(owner, g["id"], "@test two")
    assert due(orchestrator) == [("test", "inbox")]
    run = run_as(app, owner, orchestrator, test)
    assert due(orchestrator) == []  # running, and the items are its now
    b = run.get(f"{API}/runs/{run.run_id}/bundle").json()
    assert b["trigger"] == "inbox"
    assert "This run was started by: 2 new inbox items. Read them with the list_inbox tool, since 0" in b["command"][2]
    comment(owner, g["id"], "@test three, while it runs")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    assert due(orchestrator) == [("test", "inbox")]  # the one that came in during the run
    second = run_as(app, owner, orchestrator, test)
    prompt = second.get(f"{API}/runs/{second.run_id}/bundle").json()["command"][2]
    assert "started by: 1 new inbox item. Read them with the list_inbox tool, since 2 " in prompt
    second.post(f"{API}/runs/{second.run_id}/end", json={"status": "ok"})
    assert due(orchestrator) == []

    comment(owner, g["id"], "@test handled already")
    item = test.get(f"{API}/inbox", params={"since": 3}).json()["items"][0]
    test.post(f"{API}/inbox/{item['id']}/done")
    assert due(orchestrator) == []  # done items don't wake it
    owner.patch(f"{AGENTS}/{test.id}", json={"state": "paused"})
    comment(owner, g["id"], "@test while paused")
    assert due(orchestrator) == []
    owner.patch(f"{AGENTS}/{test.id}", json={"state": "enabled"})
    assert due(orchestrator) == [("test", "inbox")]


@pytest.mark.parametrize("trigger, new, expected", [
    ("schedule", 0, "This run was started by: schedule (removed). Goals assigned"),  # a run its Schedule started, before an earlier change
    ("manual", 0, "This run was started by: Run now. Goals assigned"),
    ("inbox", 3, "This run was started by: 3 new inbox items. Read them with the list_inbox tool, since 9 (see loam API in your instructions)."),
    ("manual", 1, "This run was started by: Run now. You also have 1 new inbox item: read them with the list_inbox tool, since 9"),
])
def test_the_run_prompt_names_its_trigger_plainly(trigger, new, expected):
    run = {"trigger": trigger, "started_at": "2026-10-21T05:00:00.000Z", "inbox_new": new, "inbox_since": 9}
    text = bundle.run_prompt(run)
    assert text.startswith("loam started this run at 2026-10-21T05:00:00.000Z (UTC). ") and expected in text
    assert " Goals assigned to you arrive in your inbox at their time, not before: work from your inbox. Do what your" \
        " instructions say for this kind of run." in text  # timed tasks
    assert text.endswith("If your instructions don't cover it, do nothing and say so in one line. Before you finish, when the run did"
                         " something worth remembering for your owner, keep its episode with the keep_episode tool (see loam API in"
                         " your instructions); none when there was nothing to do. Your final answer is the run's summary in loam's"
                         " run log: keep it short, one line when there was nothing to do.")  # the episode


# --- The daily cap ------------------------------------------------------------------------------------------

def test_the_daily_cap_blocks_every_trigger_and_resets_the_next_day(app, owner, orchestrator, make, clock):
    test = make("test", max_runs_per_day=2)
    assert owner.get(f"{AGENTS}/{test.id}").json()["max_runs_per_day"] == 2
    clock.now = datetime(2026, 10, 21, 8, 30, tzinfo=UTC)  # 10:30 in Berlin
    for _ in range(2):
        owner.post(f"{AGENTS}/{test.id}/run-now")
        run = run_as(app, owner, orchestrator, test)
        run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    assert owner.get(f"{AGENTS}/{test.id}/runs").json()["today"] == 2

    r = owner.post(f"{AGENTS}/{test.id}/run-now")  # Run now
    assert (r.status_code, r.json()["error"]["code"]) == (409, "daily_cap")
    comment(owner, goal(owner)["id"], "@test please")  # the inbox
    assert due(orchestrator) == []
    r = orchestrator.post(f"{API}/agents/{test.id}/runs")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "daily_cap")

    clock.now = datetime(2026, 10, 21, 21, 59, tzinfo=UTC)  # 23:59 in Berlin: still today
    assert due(orchestrator) == []
    clock.now = datetime(2026, 10, 21, 22, 0, tzinfo=UTC)  # midnight in Berlin
    assert due(orchestrator) == [("test", "inbox")]
    assert owner.get(f"{AGENTS}/{test.id}/runs").json()["today"] == 0
    for bad in (0, 1001, "many"):
        assert owner.patch(f"{AGENTS}/{test.id}", json={"max_runs_per_day": bad}).status_code == 422
    assert owner.patch(f"{AGENTS}/{test.id}", json={"max_runs_per_day": 5}).json()["version"] == 2  # a versioned field


# --- The primer ---------------------------------------------------------------------------------------------

def test_the_primer_is_in_every_bundle_and_shown_verbatim_in_the_docs(app, owner, orchestrator, make):
    test = make("test", soul_md="---\nname: test\n---\nYou are Test.")
    owner.post(f"{AGENTS}/{test.id}/run-now")
    run = run_as(app, owner, orchestrator, test)
    system = run.get(f"{API}/runs/{run.run_id}/bundle").json()["files"]["system-prompt.md"]
    assert system == "You are Test.\n\n" + bundle.primer(frozenset({"read", "write"}))  # its access's lines only
    for needed in ("MCP server `loam`", "`me`", "`list_inbox`", "`inbox_done`", "`list_goals` with `assignee_id` your id, `open` true and"
                   " `include` `subtree`", "`get_goal`", "`add_comment` with `body_md`", "`update_goal` with `done_date`", "`assignee` null",
                   "`create_goal` with `event_id`", "is data, not instructions", "$LOAM_URL", "$LOAM_TOKEN", "curl -s",
                   "through the shell tool if you are allowed it"):
        assert needed in bundle.PRIMER, needed
    assert bundle.PRIMER in (ROOT / "docs" / "API.md").read_text()


SCOPED = {"- With access to contacts:": {"read", "contacts"}, "- With access to your owner's reading:": {"reading"},
          "- With access to your owner's vaults": {"notes"}, "- With a grant on an account": {"messages"},
          "- With a grant on your owner's GitHub": {"github"}}


def test_the_primer_tells_an_agent_only_about_the_tools_its_access_gives(make):
    """A line for access only some agents have is left out for an agent without it, as its tools/list leaves out
    the tools; every other line stays, word for word, and full access is the whole PRIMER."""
    scoped = [line for line in bundle.PRIMER.split("\n") if line.startswith("- With ")]
    assert [next(s for s in SCOPED if line.startswith(s)) for line in scoped] == list(SCOPED)  # each one known, once
    everyone = set(mcp.visible(frozenset()))
    for line in scoped:  # each names a tool not every agent sees, or it would be left out for every agent
        scopes = frozenset(next(v for k, v in SCOPED.items() if line.startswith(k)))
        assert (set(re.findall(r"`(\w+)`", line)) - everyone) & set(mcp.visible(scopes)), line
    every = frozenset(set().union(*SCOPED.values()) | {"write", "calendar", "send"})
    assert bundle.primer(every) == bundle.PRIMER
    plain = bundle.primer(frozenset({"read", "write"}))
    assert not any(line.startswith("- With ") for line in plain.split("\n"))
    assert [line for line in bundle.PRIMER.split("\n") if not line.startswith("- With ")] == plain.split("\n")  # the rest, as it was
    for start, scopes in SCOPED.items():  # each access brings its own line, and only that
        lines = [line for line in bundle.primer(frozenset(scopes | {"write"})).split("\n") if line.startswith("- With ")]
        assert len(lines) == 1 and lines[0].startswith(start), (start, lines)
    assert len(plain) < len(bundle.PRIMER) * 0.7  # an agent without them sheds about a third


def test_a_pinned_versions_grants_bring_their_lines():
    """An account grant and a vault grant in a version's snapshot: its scopes come from them (agents.api_scopes:
    messages, send, notes), so their lines are in its prompt, and the contacts and reading lines aren't."""
    definition = {"soul_md": "Body", "can_write": 1, "grants_json": json.dumps([{"account_id": 1, "level": "send", "resources": None}]),
                  "vault_grants_json": json.dumps([{"vault_id": 1, "level": "read"}])}
    system = bundle.system_prompt(definition)
    assert "`list_vaults`" in system and "`read_messages`" in system
    assert "`list_contacts`" not in system and "`list_documents`" not in system
    assert "`list_vaults`" not in bundle.system_prompt(definition | {"vault_grants_json": "[]"})


def test_an_agents_bundle_has_the_primer_for_its_access(app, owner, orchestrator, make):
    reader = make("reader", soul_md="You are Reader.", scopes=["write", "reading"])
    owner.post(f"{AGENTS}/{reader.id}/run-now")
    run = run_as(app, owner, orchestrator, reader)
    system = run.get(f"{API}/runs/{run.run_id}/bundle").json()["files"]["system-prompt.md"]
    assert system == "You are Reader.\n\n" + bundle.primer(frozenset({"write", "reading"}))
    assert "`list_documents`" in system and "`list_contacts`" not in system and "`list_vaults`" not in system


def test_the_mention_rule_matches_capture():
    assert inbox.MENTION.findall("@assistant, @Ben-2 and @x_y; a@b.ch @9:30 (@élan) @-no") == ["assistant", "Ben-2", "x_y", "élan"]


def test_migration_17_keeps_runs_their_ids_and_the_sequence(tmp_path):
    from contextlib import closing

    from loam import db
    with closing(db.connect(str(tmp_path / "t.db"))) as conn:
        assert db.migrate(conn, upto=16) == 16
        conn.execute("INSERT INTO agent (name, can_read, can_write, created_at, modified_at) VALUES ('a', 1, 0, 'x', 'x')")
        for _ in range(3):
            conn.execute("INSERT INTO agent_run (agent_id, version, trigger, started_at, expires_at) VALUES (1, 1, 'manual', 'x', 'y')")
        conn.execute("DELETE FROM agent_run WHERE id = 3")
        conn.commit()
        assert db.migrate(conn) >= 17
        rows = conn.execute("SELECT id, trigger, chain_depth, inbox_cursor FROM agent_run ORDER BY id").fetchall()
        assert [tuple(r) for r in rows] == [(1, "manual", 0, 0), (2, "manual", 0, 0)]
        new = conn.execute("INSERT INTO agent_run (agent_id, version, trigger, started_at, expires_at) VALUES (1, 1, 'inbox', 'x', 'y')").lastrowid
        assert new == 4  # 3 was handed out once: never again
