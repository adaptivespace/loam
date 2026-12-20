"""loam's MCP endpoint (loam.mcp): who may connect, the transport, the tool list per agent, a hidden tool
refused by name, and parity with REST (the write-only rule, inbox items and chain depth, `event_id`, a linked event's
calendar write). The bundles' MCP configs are at the end; tests/test_runner.py runs them."""

import json
from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, cleared
from test_caldav import cal, fixed_clock, remote  # noqa: F401  (fixtures)
from test_event_mentions import new_event
from loam import briefing_config, bundle, db, mcp, recurrence, secrets, tokens
from loam.http import BUSY_MESSAGE, get_today

AGENTS, API, MCP = "/ui/api/agents", "/api/v1", "/mcp"
MEMORY = {"remember", "recall", "ask_memory", "search_episodes", "keep_episode", "user_profile",  # every agent's
          "owner_card", "suggest_user_profile", "user_profile_suggestions"}  # user_profile and USER.md's review: a restricted one only
READ = {"me", "search", *MEMORY, "list_inbox", "list_goals", "get_goal", "list_comments", "list_attachments", "get_event", "list_events"}
WRITE = {"me", "search", *MEMORY, "inbox_done", "create_goal", "update_goal", "add_comment"}
CALENDAR = {"create_event", "update_event"}
CONTACTS_READ = {"list_contacts", "get_contact", "list_contact_history"}
CONTACTS_WRITE = {"create_contact", "update_contact", "add_contact_entry", "update_contact_entry", "contact_moment", "suggest_contact_merge"}


@pytest.fixture(autouse=True)
def setup(app, monkeypatch):
    app.dependency_overrides[get_today] = lambda: date(2026, 10, 20)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(secrets, "_known", set())


class Agent(TestClient):
    """A client acting as an agent through one token: `rpc` posts one JSON-RPC message to /mcp, `tool` calls a tool."""
    n = 0

    def rpc(self, method: str, params: dict | None = None, **headers):
        Agent.n += 1
        return self.post(MCP, json={"jsonrpc": "2.0", "id": Agent.n, "method": method, **({"params": params} if params is not None else {})},
                         headers={"MCP-Protocol-Version": "2025-11-25", **headers})

    def tool(self, name: str, /, **arguments) -> tuple[bool, dict]:  # /: a tool may take a `name` argument itself
        """(isError, the answer's JSON)."""
        r = self.rpc("tools/call", {"name": name, "arguments": arguments})
        assert r.status_code == 200 and "result" in r.json(), r.text
        result = r.json()["result"]
        return result["isError"], json.loads(result["content"][0]["text"])

    def names(self) -> set[str]:
        r = self.rpc("tools/list")
        assert r.status_code == 200, r.text
        return {t["name"] for t in r.json()["result"]["tools"]}


def bearer(app, token: str) -> Agent:
    return Agent(app, base_url=BASE, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def make(app, owner):
    """make(name, *scopes) → an Agent with a token of its own (default read and write); .id is its id."""
    def new(name: str = "assistant", *scopes: str) -> Agent:
        made = owner.post(AGENTS, json=cleared(owner, {"name": name, "scopes": list(scopes or ("read", "write"))}))
        assert made.status_code == 201, made.text
        c = bearer(app, owner.post(f"{AGENTS}/{made.json()['id']}/tokens").json()["token"])
        c.id = made.json()["id"]
        return c
    return new


@pytest.fixture
def orchestrator(app, owner):
    return bearer(app, owner.post("/ui/api/orchestrator/tokens").json()["token"])


def run_as(app, owner, orchestrator, agent: Agent) -> Agent:
    """Its due run (Run now unless it's due already), as the orchestrator starts it: an Agent with the run token."""
    if agent.id not in [d["agent_id"] for d in orchestrator.get(f"{API}/runs/due").json()["due"]]:
        owner.post(f"{AGENTS}/{agent.id}/run-now")
    r = orchestrator.post(f"{API}/agents/{agent.id}/runs")
    assert r.status_code == 201, r.text
    c = bearer(app, r.json()["run_token"])
    c.run_id = r.json()["run_id"]
    return c


def goal(owner, **body) -> dict:
    r = owner.post("/ui/api/goals", json={"title": "Lunch", "horizon": "day", "date": "2026-10-20", **body})
    assert r.status_code == 201, r.text
    return r.json()


# --- who may connect --------------------------------------------------------------------------------------------


def test_mcp_takes_an_agents_token_or_its_run_token_and_nothing_else(app, owner, orchestrator, make):
    assistant = make("assistant", "read")
    assert assistant.rpc("ping").json()["result"] == {}  # read-only, yet it POSTs: /mcp needs no scope, each tool does
    assert TestClient(app, base_url=BASE).post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert TestClient(app, base_url=BASE).get(MCP).status_code == 401  # nothing is discoverable without a token
    r = orchestrator.rpc("tools/list")
    assert r.status_code == 403 and r.json()["error"]["code"] == "orchestrator_only"
    owner_session = owner.post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert owner_session.status_code == 401  # a session cookie never stands in for a token

    run = run_as(app, owner, orchestrator, assistant)
    assert run.tool("me")[1]["principal"] == "assistant"
    owner.patch(f"{AGENTS}/{assistant.id}", json={"state": "paused"})
    r = assistant.rpc("tools/list")
    assert r.status_code == 403 and r.json()["error"]["code"] == "agent_paused"
    assert run.rpc("tools/list").status_code == 401  # pausing ended the run: its token is dead for good
    owner.patch(f"{AGENTS}/{assistant.id}", json={"state": "enabled"})
    assert assistant.rpc("ping").status_code == 200
    owner.delete(f"{AGENTS}/{assistant.id}")
    assert assistant.rpc("ping").status_code == 401


def test_a_run_tokens_mcp_stops_when_its_run_ends(app, owner, orchestrator, make):
    run = run_as(app, owner, orchestrator, make())
    assert run.rpc("ping").status_code == 200
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    assert run.rpc("ping").status_code == 401


def test_a_paused_agent_mid_call_is_refused_by_the_routes_gate_too(app, owner, make, monkeypatch):
    assistant = make()
    real = mcp.call

    async def pause_first(request, tool, arguments):  # paused between the /mcp request and its tool's route
        owner.patch(f"{AGENTS}/{assistant.id}", json={"state": "paused"})
        return await real(request, tool, arguments)
    monkeypatch.setattr(mcp, "call", pause_first)
    failed, answer = assistant.tool("me")
    assert failed and answer["error"]["code"] == "agent_paused"


# --- the transport ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("asked, answered", [("2025-11-25", "2025-11-25"), ("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-11-25"),
                                             ("2026-07-28", "2025-11-25")])
def test_initialize_negotiates_a_version_and_opens_no_session(make, asked, answered):
    r = make().rpc("initialize", {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
                   **{"MCP-Protocol-Version": "2026-07-28"})  # initialize names its version in the body; a header is ignored
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    assert r.json()["result"] == {"protocolVersion": answered, "capabilities": {"tools": {"listChanged": False}},
                                  "serverInfo": {"name": "loam", "version": "1"}}
    assert "mcp-session-id" not in r.headers and r.headers["cache-control"] == "no-store"


def test_the_transport_answers_by_the_streamable_http_rules(make):
    assistant = make()
    note = assistant.post(MCP, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert (note.status_code, note.content) == (202, b"")
    assert assistant.post(MCP, json={"jsonrpc": "2.0", "id": 9, "result": {}}).status_code == 202  # a response: nothing to do
    for verb in (assistant.get, assistant.delete):
        r = verb(MCP)
        assert r.status_code == 405 and r.headers["allow"] == "POST"  # no SSE stream, no session to end
    probe = assistant.rpc("server/discover", {}, **{"MCP-Protocol-Version": "2026-07-28"})  # a dual-era client's probe
    assert probe.status_code == 400 and probe.json()["error"]["code"] == -32000  # not a modern error: it falls back to initialize
    assert assistant.rpc("server/discover", {}).json()["error"]["code"] == -32601
    assert assistant.rpc("resources/list").json()["error"] == {"code": -32601, "message": "Method not found: resources/list"}
    assert assistant.post(MCP, content=b"{nope", headers={"Content-Type": "application/json"}).json()["error"]["code"] == -32700
    batch = assistant.post(MCP, json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
    assert batch.status_code == 400 and batch.json()["error"]["code"] == -32600
    assert assistant.rpc("ping", **{"MCP-Protocol-Version": "2025-06-18"}).status_code == 200
    assert assistant.post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 200  # no header: assumed fine
    foreign = assistant.rpc("ping", Origin="https://evil.example")
    assert foreign.status_code == 403  # DNS rebinding
    assert assistant.rpc("ping", Origin=BASE).status_code == 200


# --- the tool list ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("scopes, tools", [(("read",), READ), (("write",), WRITE), (("read", "write"), READ | WRITE),
                                           (("read", "write", "calendar"), READ | WRITE | CALENDAR),
                                           (("write", "calendar"), WRITE | CALENDAR),
                                           (("read", "contacts"), READ | CONTACTS_READ),
                                           (("read", "write", "contacts"), READ | WRITE | CONTACTS_READ | CONTACTS_WRITE)])
def test_an_agent_sees_only_the_tools_its_scopes_allow(make, scopes, tools):
    assert make("assistant", *scopes).names() == tools


def test_scopes_are_read_on_every_request(owner, make):
    assistant = make("assistant", "read")
    assert "create_goal" not in assistant.names()
    owner.patch(f"{AGENTS}/{assistant.id}", json=cleared(owner, {"scopes": ["read", "write"]}, assistant.id))
    assert "create_goal" in assistant.names()


def test_a_hidden_tool_cant_be_called_by_name(owner, make):
    reader = make("reader", "read")
    g = goal(owner)
    for name, arguments in (("create_goal", {"title": "Sneaky"}), ("add_comment", {"goal_id": g["id"], "body_md": "hi"}),
                            ("create_event", {"title": "x", "date": "2026-10-21"}), ("no_such_tool", {})):
        r = reader.rpc("tools/call", {"name": name, "arguments": arguments})
        assert r.json()["error"] == {"code": -32602, "message": f"Unknown tool: {name}"}, name
    assert owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"] == []
    assert owner.get("/ui/api/goals", params={"q": "Sneaky"}).json()["goals"] == []


def test_every_tool_is_a_route_that_takes_its_arguments_and_asks_for_its_scope(app, make):
    """The registry can't drift from the routes: each tool's route exists in /api/v1's OpenAPI, takes each of its
    arguments (a path or query parameter, or a field of the JSON body), and needs what the tool's scope says."""
    schema = make().get(f"{API}/openapi.json").json()
    shape = {mcp._PARAM.sub("{}", path): path for path in schema["paths"]}  # a tool names its path arguments its own way
    for tool in mcp.TOOLS:
        operation = schema["paths"][shape[mcp._PARAM.sub("{}", f"{API}{tool.path}")]][tool.method.lower()]
        params = {p["name"] for p in operation.get("parameters", [])}
        body = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
        fields = set(schema["components"]["schemas"][body["$ref"].rsplit("/", 1)[1]]["properties"]) if "$ref" in body \
            else set(body.get("properties", {}))  # a route that parses its own body (attach_file's) says it inline
        path_args = set(mcp._PARAM.findall(tool.path))
        assert set(tool.properties) - path_args <= params | fields, tool.name
        assert set(tool.required) <= set(tool.properties) and path_args <= set(tool.required), tool.name
        expected = None if f"{API}{tool.path}" in tokens.ANY_SCOPE else "calendar" if tool.path.startswith("/events") and tool.method != "GET" \
            else "send" if f"{API}{tool.path}" in (tokens.SEND, tokens.BRIEFING) else "messages" if f"{API}{tool.path}".startswith(tokens.MESSAGES) \
            else "reading" if f"{API}{tool.path}".startswith((tokens.READING, tokens.DESK)) \
            else "notes" if f"{API}{tool.path}".startswith((tokens.VAULTS, tokens.INGEST, tokens.LINT)) \
            else "github" if f"{API}{tool.path}".startswith(tokens.GITHUB) \
            else "read" if tool.method == "GET" else "write"
        assert tool.scope == expected, tool.name
        briefing = tool.path in ("/briefing", "/briefing/inputs", "/briefing/trials/{trial_id}")  # a trial's as the briefing's
        assert tool.also == (("contacts",) if tool.path.startswith(("/contacts", "/history")) else ("reading",) if briefing and tool.method == "GET"
                             else ("read", "reading") if briefing else ()), tool.name
        listed = tool.listed()
        assert listed["inputSchema"]["type"] == "object" and listed["inputSchema"]["additionalProperties"] is False
        assert listed["annotations"] == {"readOnlyHint": tool.method == "GET"}
    assert len({t.name for t in mcp.TOOLS}) == len(mcp.TOOLS)
    for tool in mcp.TOOLS:  # other people's text: the tools that return it say it's data
        assert (mcp.UNTRUSTED in tool.description) == (tool.method == "GET" and tool.name not in ("me", "recall", "search_episodes", "owner_card", "user_profile_suggestions")
                                                       and tool.scope not in ("messages", "reading", "notes", "github")), tool.name
        assert (mcp.UNTRUSTED_GITHUB in tool.description) == (tool.scope == "github" and tool.method == "GET" and tool.name != "list_github_repos"), tool.name
        assert (mcp.UNTRUSTED_NOTES in tool.description) == (tool.method == "GET" and tool.scope == "notes"), tool.name
        assert (mcp.UNTRUSTED_MEMORY in tool.description) == (tool.name in ("recall", "ask_memory", "briefing_inputs", "briefing_trial", "search_episodes", "owner_card")), tool.name
        assert (mcp.UNTRUSTED_READING in tool.description) == (tool.method == "GET" and "reading" in (tool.scope, *tool.also) or tool.name in ("search", "ingest_inputs")), tool.name
        assert (mcp.UNTRUSTED_MESSAGES in tool.description) == (tool.scope == "messages" or tool.name == "search"), tool.name
        assert (mcp.UNTRUSTED_CONTACTS in tool.description) == (tool.method == "GET" and "contacts" in tool.also or tool.name == "search"), tool.name
    # Your side of a meeting is never a guess: the rule is in briefing_inputs' description, fixed in code.
    assert [t.name for t in mcp.TOOLS if briefing_config.ROLE in t.description] == ["briefing_inputs"]


# --- calls, with REST's rules -----------------------------------------------------------------------------------------


def test_tools_answer_what_the_routes_answer(owner, make):
    assistant = make()
    failed, made = assistant.tool("create_goal", title="Book the room", horizon="day", date="2026-10-21", notes_md="For Thursday")
    assert not failed and made["created_by"] == "assistant" and made["period_start"] == "2026-10-21"
    assert assistant.tool("get_goal", goal_id=made["id"]) == (False, assistant.get(f"{API}/goals/{made['id']}").json())
    assert assistant.tool("add_comment", goal_id=made["id"], body_md="Booked.")[1]["author"] == "assistant"
    assert [c["body_md"] for c in assistant.tool("list_comments", goal_id=made["id"])[1]["comments"]] == ["Booked."]
    failed, done = assistant.tool("update_goal", goal_id=made["id"], done_date="2026-10-21")
    assert not failed and done["done_date"] == "2026-10-21"
    assert assistant.tool("update_goal", goal_id=made["id"], done_date=None)[1]["done_date"] is None  # null reopens: JSON null passes
    found = assistant.tool("list_goals", q="Book", open=True, include="subtree")[1]["goals"]
    assert [g["id"] for g in found] == [made["id"]]
    assert assistant.tool("list_goals", tag=["nope"], open=False)[1]["goals"] == []  # a list argument is a repeated query parameter
    assert assistant.tool("list_attachments", goal_id=made["id"]) == (False, {"attachments": [], "total": 0, "next_offset": None})
    assert assistant.tool("me") == (False, {"id": assistant.id, "principal": "assistant", "scopes": ["read", "write"], "accounts": [], "vaults": [], "owner_addresses": {}})


def test_create_goal_offers_every_repeat_rule_weekdays_too(make):
    create = next(t for t in mcp.TOOLS if t.name == "create_goal")
    assert tuple(create.properties["recur"]["properties"]["freq"]["enum"]) == recurrence.FREQS
    failed, made = make().tool("create_goal", title="Standup", horizon="day", date="2026-10-24", recur={"freq": "weekdays"})
    assert not failed and (made["occurrence_date"], made["recur"]["freq"]) == ("2026-10-26", "weekdays")  # from a Saturday: Monday


def test_a_refusal_or_a_bad_argument_is_a_tool_error_the_model_can_read(owner, make):
    assistant = make()
    failed, answer = assistant.tool("create_goal", title=" ")
    assert failed and answer == {"error": {"code": "invalid", "message": "title must not be blank"}}
    failed, answer = assistant.tool("create_goal", title="x", horizon="decade")
    assert failed and answer["error"]["code"] == "invalid" and "horizon" in answer["error"]["message"]
    assert assistant.tool("get_goal", goal_id="01JQZ0V3K6Y8J2M4N5P6Q7R8S9")[1]["error"]["code"] == "not_found"
    failed, answer = assistant.tool("update_goal", goal_id=goal(owner)["id"], assignee="assistant")
    assert failed and answer["error"]["code"] == "delegation"  # agents.check_assign, as over REST
    g = goal(owner)
    for bad in (f"{g['id']}/comments", "..", "", None, True, ["x"]):  # an id is one path segment, nothing else
        failed, answer = assistant.tool("get_goal", goal_id=bad)
        assert failed and answer == {"error": {"code": "invalid", "message": "goal_id: required"}}, bad
    r = assistant.rpc("tools/call", {"name": "get_goal", "arguments": ["x"]})
    assert r.json()["error"]["code"] == -32602
    assert assistant.rpc("tools/call", {"name": ["get_goal"]}).json()["error"]["code"] == -32602
    failed, answer = assistant.tool("list_goals", q={"nested": True})  # whatever a model sends, the route judges it
    assert not failed and answer == {"goals": [], "total": 0, "next_offset": None}


def test_a_busy_database_is_a_tool_error_the_model_can_read_and_retry(make, settings, monkeypatch):
    """A write that meets another connection's write lock past the timeout is 503 `busy` over REST, and so a tool
    error saying to try again, and that the call may have landed in part, not a failed call. create_goal writes once,
    so here nothing was made."""
    assistant = make()
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", 50)
    with closing(db.connect(settings.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        failed, answer = assistant.tool("create_goal", title="Lunch", horizon="day", date="2026-10-20")
        other.rollback()
    assert failed and answer == {"error": {"code": "busy", "message": BUSY_MESSAGE}} and "the same id" in answer["error"]["message"]
    assert assistant.tool("list_goals", q="Lunch")[1]["goals"] == []
    assert not assistant.tool("create_goal", title="Lunch", horizon="day", date="2026-10-20")[0]


def test_a_schedule_is_no_tool_argument_and_refused_as_an_unknown_one(make):
    """The agents' Schedule went in an earlier issue: a recurring task assigned to an agent does its job, and no tool takes one."""
    assert not any("schedule" in t.properties for t in mcp.TOOLS)
    failed, answer = make().tool("create_goal", title="Standup notes", horizon="day", date="2026-10-21", schedule="0 7 * * 1-5")
    assert failed and answer == {"error": {"code": "invalid", "message": "schedule: Extra inputs are not permitted"}}


def test_a_write_only_agent_gets_only_ids_back_as_over_rest(owner, make):
    capture = make("capture", "write")
    failed, made = capture.tool("create_goal", title="Idea", horizon="week", date="2026-10-20")
    assert not failed and set(made) == {"id", "modified_at"}
    assert set(capture.tool("add_comment", goal_id=made["id"], body_md="more")[1]) == {"id", "modified_at"}
    assert set(capture.tool("update_goal", goal_id=made["id"], title="Idea!")[1]) == {"id", "modified_at"}
    assert capture.tool("me")[1]["scopes"] == ["write"]
    assert owner.get(f"/ui/api/goals/{made['id']}").json()["title"] == "Idea!"


def test_inbox_items_and_their_chain_depth_are_the_same_as_over_rest(app, owner, orchestrator, make):
    """Through MCP: each run's writes pass on its depth, and the chain stops at 3, as in
    tests/test_inbox.py's test_a_chain_of_agents_stops_at_depth_3 over REST."""
    ann, ben, cy = make("ann"), make("ben"), make("cy")
    g = goal(owner, title="Plan the offsite", assignee_id=ann.id)                              # depth 0: yours
    as_ann = run_as(app, owner, orchestrator, ann)
    [item] = as_ann.tool("list_inbox")[1]["items"]
    assert (item["kind"], item["goal_id"], item["chain_depth"]) == ("assigned", g["id"], 0)
    assert as_ann.tool("add_comment", goal_id=g["id"], body_md="@ben please book a venue")[0] is False  # depth 1
    as_ann.post(f"{API}/runs/{as_ann.run_id}/end", json={"status": "ok"})
    as_ben = run_as(app, owner, orchestrator, ben)
    as_ben.tool("add_comment", goal_id=g["id"], body_md="@cy can you check the budget?")          # depth 2
    as_ben.post(f"{API}/runs/{as_ben.run_id}/end", json={"status": "ok"})
    as_cy = run_as(app, owner, orchestrator, cy)
    as_cy.tool("add_comment", goal_id=g["id"], body_md="@ann the budget is fine")                 # would be 3: not created
    depths = {name: [i["chain_depth"] for i in x.get(f"{API}/inbox").json()["items"]] for name, x in (("ann", ann), ("ben", ben), ("cy", cy))}
    assert depths == {"ann": [0, 2], "ben": [1], "cy": [2]}

    failed, done = cy.tool("inbox_done", item_id=cy.get(f"{API}/inbox").json()["items"][0]["id"])
    assert not failed and done["done_at"]
    assert cy.tool("list_inbox")[1]["items"] == []
    assert cy.tool("inbox_done", item_id=ann.get(f"{API}/inbox").json()["items"][0]["id"])[1]["error"]["code"] == "not_found"
    assert ann.tool("list_inbox", since=ann.get(f"{API}/inbox").json()["cursor"]) == (False, {"items": [], "cursor": ann.get(f"{API}/inbox").json()["cursor"],
                                                                                         "more": False})


def test_event_id_and_a_linked_events_write_go_through_the_same_hooks(app, owner, cal, make):
    assistant, planner = make("assistant"), make("planner", "read", "write", "calendar")
    ev = new_event(owner, cal["source"]["id"], description="@assistant prepare meeting notes")
    [item] = assistant.tool("list_inbox")[1]["items"]
    assert (item["source"], item["event_id"]) == ("event", ev["id"])
    failed, seen = assistant.tool("get_event", event_id=ev["id"])
    assert not failed and (seen["description"], seen["goal_ids"]) == ("@assistant prepare meeting notes", [])
    week = assistant.tool("list_events", **{"from": "2026-10-19", "to": "2026-10-26"})[1]["events"]
    assert ev["id"] in [e["id"] for e in week] and week == assistant.get(f"{API}/events?from=2026-10-19&to=2026-10-26").json()["events"]

    failed, notes = assistant.tool("create_goal", event_id=ev["id"], title="Notes: Q4 planning", notes_md="## Agenda")
    assert not failed and (notes["horizon"], notes["period_start"], notes["start_time"]) == ("day", "2026-10-21", "15:00")
    assert owner.get(f"/ui/api/events/{ev['id']}").json()["goal_ids"] == [notes["id"]]
    failed, again = assistant.tool("create_goal", event_id=ev["id"], title="Notes again")
    assert failed and again["error"]["code"] == "event_linked" and notes["id"] in again["error"]["message"]

    failed, refused = assistant.tool("update_goal", goal_id=notes["id"], start_time="16:00", end_time="17:00")  # BEFORE_CHANGE: the event first
    assert failed and refused["error"]["code"] == "scope" and "calendar" in refused["error"]["message"], refused
    failed, moved = planner.tool("update_goal", goal_id=notes["id"], start_time="16:00", end_time="17:00")
    assert not failed and moved["start_time"] == "16:00"
    assert owner.get(f"/ui/api/events/{ev['id']}").json()["start"].startswith("2026-10-21T14:00:00")  # 16:00 in Berlin


def test_calendar_tools_write_events_as_rest_does(owner, cal, make):
    planner = make("planner", "read", "write", "calendar")
    failed, ev = planner.tool("create_event", source_id=cal["source"]["id"], title="Focus time", start="2026-10-22T09:00:00+02:00")
    assert not failed and ev["title"] == "Focus time"
    failed, changed = planner.tool("update_event", event_id=ev["id"], title="Deep work")
    assert not failed and changed["title"] == "Deep work"
    assert owner.get(f"/ui/api/events/{ev['id']}").json()["title"] == "Deep work"


# --- the bundles connect to /mcp and nothing else ---------------------------------------------------------------


def definition(**changes) -> dict:
    return {"name": "assistant", "description": "", "soul_md": "You are Assistant.", "model": "", "builtin_tools_json": "[]"} | changes


def test_claude_code_connects_to_loams_mcp_only_with_the_token_from_its_environment():
    rendered = bundle.claude_code(definition(builtin_tools_json='["read"]'), "Do your work")
    assert json.loads(rendered["files"]["mcp.json"]) == {"mcpServers": {"loam": {
        "type": "http", "url": "${LOAM_URL}/mcp", "headers": {"Authorization": "Bearer ${LOAM_TOKEN}"}}}}
    permissions = json.loads(rendered["files"]["settings.json"])["permissions"]
    assert permissions["allow"] == ["Read", "mcp__loam__*"] and not any(r.startswith("mcp__") for r in permissions["deny"])
    command = rendered["command"]
    at = command.index("--mcp-config")
    assert command[at:at + 3] == ["--mcp-config", "mcp.json", "--strict-mcp-config"]  # only the servers in mcp.json


def test_opencode_connects_to_loams_mcp_only_with_the_token_from_its_environment():
    rendered = bundle.opencode(definition(model="gpt-6-luna", builtin_tools_json='["read"]'), "Do your work")
    config = json.loads(rendered["files"]["opencode.json"])
    assert config["mcp"] == {"loam": {"type": "remote", "url": "{env:LOAM_URL}/mcp", "headers": {"Authorization": "Bearer {env:LOAM_TOKEN}"},
                                       "oauth": False, "timeout": bundle.MCP_TIMEOUT_MS}}
    assert config["agent"]["loam"]["permission"] == {"*": "deny", "read": "allow", "list": "allow", "loam_*": "allow"}
    assert config["permission"] == {"*": "deny"}


def test_the_primer_names_the_tools_and_every_tool_it_names_exists():
    named = {t.name for t in mcp.TOOLS if f"`{t.name}`" in bundle.PRIMER}
    assert {"me", "search", "list_inbox", "inbox_done", "list_goals", "get_goal", "add_comment", "update_goal", "get_event", "create_goal",
            "list_attachments", "list_conversations", "read_messages", "get_message", "send"} <= named
    assert "$LOAM_TOKEN" in bundle.PRIMER and "shell" in bundle.PRIMER  # REST, with Shell only


def test_contact_tools_work_as_rest_does_and_need_the_contacts_scope(owner, make):
    plain = make("plain", "read", "write")
    assert not CONTACTS_READ & plain.names()
    r = plain.rpc("tools/call", {"name": "list_contacts", "arguments": {}})
    assert r.json()["error"] == {"code": -32602, "message": "Unknown tool: list_contacts"}  # hidden: as if it didn't exist

    assistant = make("assistant", "read", "write", "contacts")
    failed, ana = assistant.tool("create_contact", name="Ana Novak", email="ana@example.org", tags=["work"], context_md="Met at the offsite.")
    assert not failed and (ana["created_by"], ana["tags"]) == ("assistant", ["work"])
    failed, e = assistant.tool("add_contact_entry", contact_id=ana["id"], text="Sent the deck", day="2026-10-20")
    assert not failed and (e["author"], e["day"]) == ("assistant", "2026-10-20")
    assert assistant.tool("update_contact_entry", entry_id=e["id"], text="Sent the Q4 deck")[1]["text"] == "Sent the Q4 deck"
    assert assistant.tool("update_contact", contact_id=ana["id"], role="CFO", phone=None)[1]["role"] == "CFO"
    assert assistant.tool("get_contact", contact_id=ana["id"]) == (False, assistant.get(f"{API}/contacts/{ana['id']}").json())
    assert [c["name"] for c in assistant.tool("list_contacts", q="novak", tag=["work"])[1]["contacts"]] == ["Ana Novak"]
    assert [h["text"] for h in assistant.tool("list_contact_history", contact_id=ana["id"])[1]["history"]] == ["Sent the Q4 deck"]
    yours = owner.post(f"/ui/api/contacts/{ana['id']}/history", json={"text": "Phoned her"}).json()
    [newest] = assistant.tool("list_contact_history", contact_id=ana["id"], limit=1)[1]["history"]  # limit and before reach the route
    assert newest["id"] == yours["id"]
    assert [h["text"] for h in assistant.tool("list_contact_history", contact_id=ana["id"], before=newest["id"])[1]["history"]] == ["Sent the Q4 deck"]
    failed, refused = assistant.tool("update_contact_entry", entry_id=yours["id"], text="x")
    assert failed and refused["error"]["code"] == "forbidden"  # only its own entries, as over REST
    source = {"kind": "note", "vault_id": 3, "path": "Daily/2026-10-20.md", "sha": "a" * 40}
    failed, logged = assistant.tool("contact_moment", name="ana novák", text="Presented the Q4 numbers", tag="personal", source=source)
    assert not failed and logged == {"matched": "name", "added": True, "tags_added": ["personal"]}  # no contact's details (ADR 0066)
    assert assistant.tool("list_contact_history", contact_id=ana["id"])[1]["history"][0]["source"] == source
    owner.post("/ui/api/contacts", json={"name": "Ana Petrović"})
    failed, asked = assistant.tool("contact_moment", name="Ana", text="x", tag="work", source=source)  # your owner decides, by default
    assert not failed and asked["review_id"] and "candidates" not in asked  # the candidates are your owner's to see
    failed, ambiguous = assistant.tool("contact_moment", name="Ana", text="y", tag="work", source=source, ask_owner=False)
    assert failed and ambiguous["error"]["code"] == "ambiguous" and len(ambiguous["candidates"]) == 2
    reader = make("reader", "read", "contacts")
    assert not CONTACTS_WRITE & reader.names() and CONTACTS_READ <= reader.names()


def test_the_note_tools_take_from_reading_and_tell_agents_to_name_the_document():
    """loam.note_reading (#119): the route-reaching test, which needs a vault and the Reader, is tests/test_note_reading.py's."""
    from loam.knowledge_setup import DEFAULTS, SKILL
    tools = {t.name: t for t in mcp.TOOLS}
    for name in ("write_note", "edit_note", "append_note"):
        assert tools[name].properties["from_reading"] == mcp.FROM_READING and mcp.FILED_FROM in tools[name].description
    assert "from_reading" in tools["get_document"].description
    assert "`from_reading`" in (DEFAULTS / SKILL / "SKILL.md").read_text()


def test_the_docs_list_exactly_the_tools():
    import re
    from pathlib import Path
    api = (Path(__file__).resolve().parents[1] / "docs" / "API.md").read_text()
    section = api[api.index("## MCP"):api.index("\n## ", api.index("## MCP") + 1)]
    listed = set(re.findall(r"^\| `([a-z_]+)` \|", section, re.MULTILINE))
    assert listed == {t.name for t in mcp.TOOLS}
