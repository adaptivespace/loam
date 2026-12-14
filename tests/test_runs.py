"""Runs (part 2): due runs, the orchestrator token, run tokens, bundles and the run log."""

import dataclasses
import hashlib
import json
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, cleared
from test_skills import imported
from loam import bundle, db, runs, secrets, tokens
from loam.config import Settings

AGENTS, API = "/ui/api/agents", "/api/v1"
SOUL = "---\nname: assistant\ndescription: Plans my week\nmodel: haiku\ntools: Bash\n---\n\nYou are Assistant. Keep the week realistic.\n"
CLAUDE_TOKEN = "sk-ant-oat01-" + "x" * 40  # the subscription token, from the environment: Infisical isn't configured here


@pytest.fixture(autouse=True)
def subscription(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", CLAUDE_TOKEN)
    monkeypatch.setattr(secrets, "_known", set())


def bearer(app, token: str, base: str = BASE, ip: str = "testclient") -> TestClient:
    return TestClient(app, base_url=base, client=(ip, 50000), headers={"Authorization": f"Bearer {token}"})


def error(r) -> str:
    return r.json()["error"]["code"]


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def clock(monkeypatch):
    """Frozen at the real time; tests move it. Run expiry and due times read it, the bearer gate too."""
    class Clock:
        now = datetime.now(UTC)
    c = Clock()
    monkeypatch.setattr(runs, "_now", lambda: c.now)
    monkeypatch.setattr(tokens, "_now", lambda: c.now)
    return c


@pytest.fixture
def orchestrator(owner, app):
    made = owner.post("/ui/api/orchestrator/tokens")
    assert made.status_code == 201, made.text
    c = bearer(app, made.json()["token"])
    c.made, c.owner = made.json(), owner
    return c


@pytest.fixture
def agent(owner, conn):
    """make(name, created=None, **fields) → the new agent's JSON. `created` backdates it (UTC ISO)."""
    def make(name: str = "assistant", created: str | None = None, **fields) -> dict:
        made = owner.post(AGENTS, json=cleared(owner, {"name": name, "scopes": ["read", "write"], **fields}))
        assert made.status_code == 201, made.text
        if created:
            with db.write(conn):
                conn.execute("UPDATE agent SET created_at = ? WHERE id = ?", (created, made.json()["id"]))
        return made.json()
    return make


def due(orchestrator) -> list[tuple[str, str]]:
    r = orchestrator.get(f"{API}/runs/due")
    assert r.status_code == 200, r.text
    return [(d["name"], d["trigger"]) for d in r.json()["due"]]


def start(orchestrator, agent_id: int, run_now: bool = True) -> dict:
    """Start a run as the orchestrator does; unless told otherwise, after pressing Run now, since only a due agent starts."""
    if run_now:
        assert orchestrator.owner.post(f"{AGENTS}/{agent_id}/run-now").status_code == 200
    r = orchestrator.post(f"{API}/agents/{agent_id}/runs")
    assert r.status_code == 201, r.text
    return r.json()


def finish(orchestrator, run_id: int, **result) -> dict:
    r = orchestrator.post(f"{API}/runs/{run_id}/end", json={"status": "ok", **result})
    assert r.status_code == 200, r.text
    return r.json()


# --- The tools on the agent (versioned); Run now (not a version) ---------------------------------------------

def test_builtin_tools_are_part_of_the_versioned_definition(owner, agent):
    assistant = agent(builtin_tools=["read", "bash", "read"])
    assert (assistant["builtin_tools"], assistant["version"]) == (["bash", "read"], 1)
    same = owner.patch(f"{AGENTS}/{assistant['id']}", json={"builtin_tools": ["read", "bash"]}).json()
    assert same["version"] == 1  # the same set in another order is no change
    changed = owner.patch(f"{AGENTS}/{assistant['id']}", json={"builtin_tools": []}).json()
    assert (changed["builtin_tools"], changed["version"]) == ([], 2)
    restored = owner.post(f"{AGENTS}/{assistant['id']}/versions/1/restore").json()
    assert (restored["builtin_tools"], restored["version"]) == (["bash", "read"], 3)
    for bad in ({"builtin_tools": ["Bash"]}, {"builtin_tools": ["mcp"]}):
        r = owner.patch(f"{AGENTS}/{assistant['id']}", json=bad)
        assert r.status_code == 422, bad


def test_a_schedule_is_refused_as_an_unknown_field(owner, agent):
    """The agents' Schedule went in an earlier issue: a recurring task assigned to the agent does its job."""
    refused = {"code": "invalid", "message": "schedule: Extra inputs are not permitted"}
    r = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read", "write"], "schedule": "0 7 * * 1-5"})
    assert (r.status_code, r.json()["error"]) == (422, refused)
    assistant = agent()
    assert "schedule" not in assistant
    r = owner.patch(f"{AGENTS}/{assistant['id']}", json={"schedule": ""})
    assert (r.status_code, r.json()["error"]) == (422, refused)


def test_run_now_is_an_action_not_a_version(owner, agent):
    assistant = agent()
    pressed = owner.post(f"{AGENTS}/{assistant['id']}/run-now").json()
    assert pressed["run_requested_at"] and pressed["version"] == 1
    assert owner.post(f"{AGENTS}/{assistant['id']}/run-now").json()["run_requested_at"] == pressed["run_requested_at"]
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"state": "paused"})
    assert owner.get(f"{AGENTS}/{assistant['id']}").json()["run_requested_at"] is None  # pause drops it
    assert error(owner.post(f"{AGENTS}/{assistant['id']}/run-now")) == "agent_paused"
    assert owner.post(f"{AGENTS}/999/run-now").status_code == 404


# --- Due runs -----------------------------------------------------------------------------------------------

def test_the_orchestrator_starts_only_a_due_agent(owner, orchestrator, agent):
    assistant = agent()
    r = orchestrator.post(f"{API}/agents/{assistant['id']}/runs")
    assert (r.status_code, error(r)) == (409, "not_due")
    owner.post(f"{AGENTS}/{assistant['id']}/run-now")
    first = start(orchestrator, assistant["id"], run_now=False)
    finish(orchestrator, first["run_id"])
    assert error(orchestrator.post(f"{API}/agents/{assistant['id']}/runs")) == "not_due"  # Run now was used up


def test_run_now_makes_an_agent_due_until_a_run_starts(owner, orchestrator, agent):
    assistant = agent()
    assert due(orchestrator) == []
    owner.post(f"{AGENTS}/{assistant['id']}/run-now")
    assert due(orchestrator) == [("assistant", "manual")]
    run = start(orchestrator, assistant["id"])
    assert owner.get(f"{AGENTS}/{assistant['id']}").json()["run_requested_at"] is None
    finish(orchestrator, run["run_id"])
    assert due(orchestrator) == []
    assert owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"][0]["trigger"] == "manual"


def test_paused_and_deleted_agents_are_never_due(owner, orchestrator, agent):
    paused, gone = agent("paused"), agent("gone")
    for a in (paused, gone):
        owner.post(f"{AGENTS}/{a['id']}/run-now")
    assert sorted(due(orchestrator)) == [("gone", "manual"), ("paused", "manual")]
    owner.patch(f"{AGENTS}/{paused['id']}", json={"state": "paused"})
    owner.delete(f"{AGENTS}/{gone['id']}")
    assert due(orchestrator) == []
    assert error(orchestrator.post(f"{API}/agents/{paused['id']}/runs")) == "agent_paused"
    assert orchestrator.post(f"{API}/agents/{gone['id']}/runs").status_code == 404
    owner.patch(f"{AGENTS}/{paused['id']}", json={"state": "enabled"})
    assert due(orchestrator) == []  # Run now was dropped


def test_an_agent_has_at_most_one_active_run(owner, orchestrator, agent, clock):
    assistant = agent()
    run = start(orchestrator, assistant["id"])
    owner.post(f"{AGENTS}/{assistant['id']}/run-now")
    assert due(orchestrator) == []
    assert error(orchestrator.post(f"{API}/agents/{assistant['id']}/runs")) == "run_active"
    clock.now += runs.RUN_TTL  # the runner died without reporting: the run expires
    assert due(orchestrator) == [("assistant", "manual")]
    assert start(orchestrator, assistant["id"])["run_id"] > run["run_id"]


def test_agents_whose_runtime_has_no_template_are_not_due(owner, orchestrator, agent, monkeypatch):
    gpt = agent("gpt", runtime="opencode", model="gpt-6-luna")
    owner.post(f"{AGENTS}/{gpt['id']}/run-now")
    monkeypatch.setattr(bundle, "TEMPLATES", {"claude-code": bundle.claude_code})  # a runtime loam can't run (yet)
    assert due(orchestrator) == []
    assert error(orchestrator.post(f"{API}/agents/{gpt['id']}/runs")) == "runtime_unsupported"
    assert error(owner.post(f"{AGENTS}/{gpt['id']}/run-now")) == "runtime_unsupported"


def runner_has(app, *runtimes: str) -> None:
    """loam as the scripts start it with a runner built with these runtimes (LOAM_RUNNER_RUNTIMES); none: unknown."""
    app.state.settings = dataclasses.replace(app.state.settings, runner_runtimes=frozenset(runtimes) or None)


def test_an_agent_whose_runtime_the_runner_lacks_is_refused_naming_the_command_that_adds_it(owner, orchestrator, agent, app):
    """The runner has only the runtimes its host picked. An agent on another is never due, so the orchestrator isn't
    refused it every round; Run now, a chat message to it, a hand-off to it, Retry and starting its run answer 409 with the
    runtime and the exact command that adds it, keeping what the runner has; Settings → Agents gets the same words, and a
    turn of its sent before says why it waits. No run is recorded, so nothing it was due for is used up, and adding the
    runtime makes it due as it was."""
    claude, gpt = agent(), agent("gpt", runtime="opencode", model="gpt-6-luna")
    assert owner.post(f"{AGENTS}/{gpt['id']}/run-now").status_code == 200  # pressed before the runner lost OpenCode
    waiting = owner.post("/ui/api/chat/conversations", json={"agent_id": gpt["id"], "text": "Still there?"}).json()
    failed = owner.post("/ui/api/chat/conversations", json={"agent_id": gpt["id"], "text": "Try this"}).json()
    turn = failed["messages"][-1]["id"]
    assert owner.post(f"/ui/api/chat/messages/{turn}/stop").status_code == 200  # a waiting turn stopped: failed, for Retry
    runner_has(app, "claude-code")
    assert owner.get(f"/ui/api/chat/conversations/{waiting['id']}").json()["messages"][-1]["waiting"] == "not_built"
    why = ("loam's agent runner has no opencode: it was built with claude-code. To add it, run"
           " scripts/runner-setup.sh --runtimes claude-code,opencode on loam's host")
    assert owner.post(f"{AGENTS}/{claude['id']}/run-now").status_code == 200
    assert due(orchestrator) == [("assistant", "manual")]
    chat = owner.post("/ui/api/chat/conversations", json={"agent_id": claude["id"], "text": "Hi"})
    assert chat.status_code == 201, chat.text
    for r in (owner.post(f"{AGENTS}/{gpt['id']}/run-now"), orchestrator.post(f"{API}/agents/{gpt['id']}/runs"),
              owner.post("/ui/api/chat/conversations", json={"agent_id": gpt["id"], "text": "Hi"}),
              owner.post(f"/ui/api/chat/conversations/{chat.json()['id']}/messages", json={"text": "Gpt, a look?", "agent_id": gpt["id"]}),
              owner.post(f"/ui/api/chat/messages/{turn}/retry")):
        assert (r.status_code, r.json()["error"]) == (409, {"code": "runtime_not_built", "message": why})
    listed = owner.get(AGENTS).json()
    assert listed["not_built"] == {str(gpt["id"]): why} and [a["name"] for a in listed["agents"]] == ["assistant", "gpt"]
    assert owner.get(f"{AGENTS}/{gpt['id']}/runs").json()["total"] == 0

    runner_has(app, "opencode")  # the other way round: the command keeps what the runner has, in one order
    assert owner.get(AGENTS).json()["not_built"] == {str(claude["id"]): why.replace("no opencode", "no claude-code").replace(
        "built with claude-code", "built with opencode")}
    runner_has(app, "claude-code", "opencode")
    assert owner.get(AGENTS).json()["not_built"] == {}
    assert ("gpt", "chat") in due(orchestrator)  # its chat turn and its Run now waited
    assert owner.get(f"/ui/api/chat/conversations/{waiting['id']}").json()["messages"][-1]["waiting"] == "queued"
    runner_has(app)  # loam started without the scripts doesn't know, and refuses none
    assert owner.get(AGENTS).json()["not_built"] == {} and ("gpt", "chat") in due(orchestrator)


def test_loam_run_now_refuses_an_agent_whose_runtime_the_runner_lacks(owner, agent, settings, monkeypatch, capsys):
    """The CLI's Run now (scripts/runner-check.sh presses it) reads LOAM_RUNNER_RUNTIMES as loam does."""
    from loam import cli
    gpt = agent("gpt", runtime="opencode", model="gpt-6-luna")
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_RUNNER_RUNTIMES", "claude-code")
    assert cli.main(["run-now", str(gpt["id"])]) == 1
    assert capsys.readouterr().err == ("loam: loam's agent runner has no opencode: it was built with claude-code. To add it, run"
                                       " scripts/runner-setup.sh --runtimes claude-code,opencode on loam's host\n")


def test_the_runners_runtimes_come_from_the_environment_and_a_malformed_list_stops_the_start(monkeypatch):
    """LOAM_RUNNER_RUNTIMES, as the scripts pass the runner image's label (scripts/lib.sh built_runtimes)."""
    for value, runtimes in (("claude-code opencode", {"claude-code", "opencode"}), (" opencode  claude-code ", {"claude-code", "opencode"}),
                            ("opencode", {"opencode"}), ("", None), ("  ", None)):
        monkeypatch.setenv("LOAM_RUNNER_RUNTIMES", value)
        assert Settings.from_env().runner_runtimes == (frozenset(runtimes) if runtimes else None), value
    monkeypatch.delenv("LOAM_RUNNER_RUNTIMES")
    assert Settings.from_env().runner_runtimes is None
    for bad in ("Claude Code", "opencode;rm", "<b>", "claude-code,opencode"):  # spaces only, as the label has them
        monkeypatch.setenv("LOAM_RUNNER_RUNTIMES", bad)
        with pytest.raises(ValueError, match="LOAM_RUNNER_RUNTIMES"):
            Settings.from_env()


def test_the_run_log_shows_a_page_at_a_time(owner, orchestrator, agent, clock):
    assistant = agent()
    for _ in range(5):
        run = start(orchestrator, assistant["id"])
        finish(orchestrator, run["run_id"], summary=f"run {run['run_id']}")
    page = owner.get(f"{AGENTS}/{assistant['id']}/runs?limit=3").json()
    assert ([r["summary"] for r in page["runs"]], page["total"]) == (["run 5", "run 4", "run 3"], 5)
    rest = owner.get(f"{AGENTS}/{assistant['id']}/runs?limit=3&before={page['runs'][-1]['id']}").json()
    assert [r["summary"] for r in rest["runs"]] == ["run 2", "run 1"]
    assert owner.get(f"{AGENTS}/{assistant['id']}/runs?limit=201").status_code == 422
    assert len(owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"]) == 5  # 20 by default


def test_loam_runs_prints_a_summary_as_it_is_not_as_escapes(owner, orchestrator, agent, settings, monkeypatch, capsys):
    """scripts/runner-check.sh shows a run's summary from `loam runs`: "→", not "\\u2192"."""
    from loam import cli
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    assistant = agent()
    run = start(orchestrator, assistant["id"])
    finish(orchestrator, run["run_id"], status="failed", summary="connect it in Settings → Agents → Providers")
    assert cli.main(["runs", str(assistant["id"])]) == 0
    line = capsys.readouterr().out.splitlines()[0]
    assert '"summary": "connect it in Settings → Agents → Providers"' in line and json.loads(line)["id"] == run["run_id"]


# --- The orchestrator token ---------------------------------------------------------------------------------

def test_the_orchestrator_token_is_shown_once_stored_as_a_hash_and_can_be_rotated_and_revoked(owner, orchestrator, conn, app):
    made = orchestrator.made
    assert re.fullmatch(r"loamorch_[A-Za-z0-9]{32}", made["token"]) and made["prefix"] == made["token"][:13]
    listed = owner.get("/ui/api/orchestrator/tokens").json()["tokens"]
    assert [t["id"] for t in listed] == [made["id"]] and "token" not in listed[0] and "agent_id" not in listed[0]
    assert conn.execute("SELECT token_hash FROM orchestrator_token").fetchone()[0] == tokens.sha256(made["token"])
    assert orchestrator.get(f"{API}/runs/due").status_code == 200
    assert owner.get("/ui/api/orchestrator/tokens").json()["tokens"][0]["last_used_at"]

    rotated = owner.post(f"/ui/api/orchestrator/tokens/{made['id']}/rotate").json()
    assert orchestrator.get(f"{API}/runs/due").status_code == 401
    fresh = bearer(app, rotated["token"])
    assert fresh.get(f"{API}/runs/due").status_code == 200
    assert owner.delete(f"/ui/api/orchestrator/tokens/{made['id']}").status_code == 204
    assert fresh.get(f"{API}/runs/due").status_code == 401
    assert owner.delete(f"/ui/api/orchestrator/tokens/{made['id']}").status_code == 404
    assert bearer(app, rotated["token"]).get("/ui/api/orchestrator/tokens").status_code == 401  # a token never opens /ui/api


@pytest.mark.parametrize("method, path", [
    ("GET", "/me"), ("GET", "/openapi.json"), ("GET", "/goals?q=x"), ("POST", "/goals"), ("GET", "/tags"), ("GET", "/events"),
    ("GET", "/agents"), ("GET", "/agents/1"), ("PATCH", "/agents/1"), ("GET", "/agents/1/runs"), ("GET", "/runs/1/bundle"),
    ("GET", "/runs/1"), ("POST", "/runs/due"), ("GET", "/nothing"),
])
def test_the_orchestrator_token_can_do_nothing_else(orchestrator, agent, method, path):
    agent()
    r = orchestrator.request(method, f"{API}{path}", json={"title": "x"} if method != "GET" else None)
    assert (r.status_code, error(r)) == (403, "orchestrator_only")


def test_other_tokens_cant_do_the_orchestrators_work(owner, orchestrator, agent, app):
    assistant = agent()
    token = owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]
    as_assistant = bearer(app, token)
    assert error(as_assistant.get(f"{API}/runs/due")) == "run_access"
    assert error(as_assistant.post(f"{API}/agents/{assistant['id']}/runs")) == "owner_only"
    run = start(orchestrator, assistant["id"])
    assert error(as_assistant.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok"})) == "run_access"
    assert error(as_assistant.get(f"{API}/runs/{run['run_id']}/bundle")) == "run_access"
    assert owner.get("/api/v1/runs/due").status_code == 401  # the owner's session isn't a token


# --- Run tokens ---------------------------------------------------------------------------------------------

def test_a_run_token_acts_as_its_agent_only_during_the_run(owner, orchestrator, agent, app, conn):
    assistant = agent()
    run = start(orchestrator, assistant["id"])
    assert re.fullmatch(r"loamrun_[A-Za-z0-9]{32}", run["run_token"])
    assert conn.execute("SELECT token_hash FROM agent_run").fetchone()[0] == tokens.sha256(run["run_token"])
    as_run = bearer(app, run["run_token"])
    assert as_run.get(f"{API}/me").json() == {"id": assistant["id"], "principal": "assistant", "scopes": ["read", "write"], "accounts": [], "vaults": [], "owner_addresses": {}}
    made = as_run.post(f"{API}/goals", json={"title": "From a run", "horizon": "day", "date": "2026-10-21"})
    assert made.status_code == 201 and made.json()["created_by"] == "assistant"
    assert error(as_run.get(f"{API}/agents/{assistant['id']}")) == "owner_only"
    assert error(as_run.post(f"{API}/agents/{assistant['id']}/runs")) == "owner_only"
    assert error(as_run.get(f"{API}/runs/due")) == "run_access"

    other = start(orchestrator, agent("other")["id"])
    assert error(as_run.get(f"{API}/runs/{other['run_id']}/bundle")) == "run_access"
    assert error(as_run.post(f"{API}/runs/{other['run_id']}/end", json={"status": "ok"})) == "run_access"

    ended = as_run.post(f"{API}/runs/{run['run_id']}/end", json={"status": "failed", "exit_code": 1})
    assert ended.status_code == 200 and ended.json()["status"] == "failed"
    assert as_run.get(f"{API}/me").status_code == 401
    assert conn.execute("SELECT token_hash FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] is None
    assert error(orchestrator.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok"})) == "run_ended"


def test_a_run_token_stops_when_it_expires(orchestrator, agent, app, clock):
    run = start(orchestrator, agent()["id"])
    assert run["expires_at"] == runs._iso(clock.now + timedelta(minutes=30))
    as_run = bearer(app, run["run_token"])
    clock.now += timedelta(minutes=29, seconds=59)
    assert as_run.get(f"{API}/me").status_code == 200
    clock.now += timedelta(seconds=1)
    assert as_run.get(f"{API}/me").status_code == 401
    assert as_run.get(f"{API}/runs/{run['run_id']}/bundle").status_code == 401
    assert finish(orchestrator, run["run_id"], summary="timed out")["status"] == "ok"  # the orchestrator can still close it


def test_pausing_stops_a_run_token_for_good_and_deleting_the_agent_too(owner, orchestrator, agent, app, conn):
    assistant, gone = agent(), agent("gone")
    run, other = start(orchestrator, assistant["id"]), start(orchestrator, gone["id"])
    as_run = bearer(app, run["run_token"])
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"state": "paused"})
    assert as_run.get(f"{API}/me").status_code == 401  # the run ended: its token is gone
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"state": "enabled"})
    assert as_run.get(f"{API}/me").status_code == 401  # resuming doesn't bring the run back
    log = owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"]
    assert (log[0]["status"], log[0]["summary"]) == ("failed", "Paused while running")

    owner.delete(f"{AGENTS}/{gone['id']}")
    assert bearer(app, other["run_token"]).get(f"{API}/me").status_code == 401
    assert error(orchestrator.post(f"{API}/runs/{other['run_id']}/end", json={"status": "ok"})) == "run_ended"


def test_a_deleted_agents_runs_stay_under_its_tombstone(owner, orchestrator, agent, conn):
    gone = agent("gone")
    done = start(orchestrator, gone["id"])
    finish(orchestrator, done["run_id"], cost_usd=0.1, summary="Fine")
    running = start(orchestrator, gone["id"])
    assert owner.delete(f"{AGENTS}/{gone['id']}").status_code == 204
    assert owner.get(f"{AGENTS}/{gone['id']}").status_code == 404

    log = owner.get(f"{AGENTS}/{gone['id']}/runs").json()["runs"]  # API only: a deleted agent has no page
    assert [(r["id"], r["agent"], r["status"], r["summary"]) for r in log] == [
        (running["run_id"], "gone (deleted)", "failed", "Deleted while running"), (done["run_id"], "gone (deleted)", "ok", "Fine")]
    assert conn.execute("SELECT count(*) FROM agent_run WHERE token_hash IS NOT NULL").fetchone()[0] == 0
    again = agent("gone")  # the name is free; the new agent starts with no runs, and run ids are never reused
    assert owner.get(f"{AGENTS}/{again['id']}/runs").json()["runs"] == []
    assert start(orchestrator, again["id"])["run_id"] > running["run_id"]


def test_a_write_only_agents_run_still_fetches_its_bundle_and_ends(orchestrator, owner, app):
    capture = owner.post(AGENTS, json={"name": "capture", "scopes": ["write"]}).json()
    run = start(orchestrator, capture["id"])
    as_run = bearer(app, run["run_token"])
    assert error(as_run.get(f"{API}/goals?q=x")) == "scope"
    assert as_run.get(f"{API}/runs/{run['run_id']}/bundle").status_code == 200
    assert as_run.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok"}).status_code == 200


# --- Bundles ------------------------------------------------------------------------------------------------

def test_the_bundle_holds_the_soul_model_permissions_and_only_the_subscription_token(owner, orchestrator, agent, app, settings):
    assistant = agent(soul_md=SOUL, model="claude-opus-5-5", builtin_tools=["webfetch", "read"])
    agent_token = owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]
    run = start(orchestrator, assistant["id"])
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"soul_md": "Changed mid-run", "model": "claude-haiku-5"})  # the run keeps v1

    r = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["run_id"], b["agent"], b["version"], b["trigger"], b["runtime"], b["model"]) == \
        (run["run_id"], "assistant", 1, "manual", "claude-code", "claude-opus-5-5")
    assert b["api_base_url"] == "https://testserver/api/v1" and b["env"] == {"LOAM_API_URL": b["api_base_url"]}
    assert b["files"]["system-prompt.md"] == "You are Assistant. Keep the week realistic.\n\n" + bundle.primer(frozenset({"read", "write", "calendar"}))  # frontmatter left out
    settings_json = json.loads(b["files"]["settings.json"])
    assert settings_json == {"permissions": {"allow": ["Read", "WebFetch", "mcp__loam__*"], "defaultMode": "dontAsk",
                                             "deny": ["Bash", "Edit", "Glob", "Grep", "WebSearch", "Write", "Skill"]}} | bundle.CLAUDE_SKILL_SETTINGS
    assert (b["skills"], b["skills_dir"]) == ([], ".claude/skills")  # none assigned: the Skill tool is denied
    assert "LOAM_TOKEN" in b["files"]["mcp.json"]  # named, not written: the runtime expands it (tests/test_mcp.py)
    command = b["command"]
    assert command[:3] == ["claude", "-p", command[2]] and "This run was started by: Run now." in command[2]
    switches = {"--strict-mcp-config", "--no-session-persistence", "--verbose"}  # the flags that take no value
    rest = [a for a in command[3:] if a not in switches]
    flags = dict(zip(rest[::2], rest[1::2], strict=True))
    assert flags["--system-prompt-file"] == "system-prompt.md" and flags["--settings"] == "settings.json"
    assert (flags["--tools"], flags["--permission-mode"], flags["--output-format"], flags["--model"]) == \
        ("Read,WebFetch", "dontAsk", "stream-json", "claude-opus-5-5")
    assert switches <= set(command) and flags["--mcp-config"] == "mcp.json"
    assert b["keep_transcript"] is False  # off unless the agent keeps them
    assert b["secrets"] == {"CLAUDE_CODE_OAUTH_TOKEN": CLAUDE_TOKEN}  # the one secret, for this run only
    assert r.text.count(CLAUDE_TOKEN) == 1
    for secret in (run["run_token"], orchestrator.made["token"], agent_token, settings.totp_key):
        assert secret not in r.text
    assert not re.search(r"loam(run|orch)?_[A-Za-z0-9-]*_?[A-Za-z0-9]{32}", r.text)


def test_a_soul_names_your_chief_of_staff_as_it_is_when_the_run_fetches_its_bundle_and_in_an_export(owner, orchestrator, agent, app):
    """ADR 0039: the stored soul keeps {{chief_of_staff}}; a run reads the name of the agent picked when it fetches its
    bundle (a rename or another pick needs no new version), and with none picked, the placeholder as written."""
    soul = "You are dispatch. Report to {{chief_of_staff}}: `assignee` `{{chief_of_staff}}`."
    worker = agent("dispatch", soul_md=soul, scopes=["assigned", "write"], clearance="standard", code=owner.code())  # exported below (ADR 0066)
    chief = agent("assistant")

    def prompt() -> str:
        run = start(orchestrator, worker["id"])
        b = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").json()
        finish(orchestrator, run["run_id"])
        return b["files"]["system-prompt.md"].split("\n\n")[0]

    assert prompt() == soul  # none picked: the goal it files for its chief of staff is refused, never misplaced
    owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": chief["id"]})
    assert prompt() == "You are dispatch. Report to assistant: `assignee` `assistant`."
    owner.patch(f"{AGENTS}/{chief['id']}", json={"name": "Executive Assistant"})
    assert prompt() == "You are dispatch. Report to Executive Assistant: `assignee` `Executive Assistant`."
    assert owner.get(f"{AGENTS}/{worker['id']}").json()["soul_md"] == soul and owner.get(f"{AGENTS}/{worker['id']}").json()["version"] == 1
    exported = owner.get(f"{AGENTS}/{worker['id']}/export").json()["files"][0]["content"]
    assert "Report to Executive Assistant: `assignee` `Executive Assistant`." in exported and "{{" not in exported


def test_only_the_runs_own_live_token_gets_the_subscription_token(owner, orchestrator, agent, app, clock):
    assistant = agent()
    run = start(orchestrator, assistant["id"])
    other = start(orchestrator, agent("other")["id"])
    agent_token = owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]
    path = f"{API}/runs/{run['run_id']}/bundle"
    refused = [orchestrator.get(path), bearer(app, agent_token).get(path), bearer(app, other["run_token"]).get(path),
               owner.get(path), TestClient(app, base_url=BASE).get(path)]
    assert [r.status_code for r in refused] == [403, 403, 403, 401, 401]
    assert all(CLAUDE_TOKEN not in r.text for r in refused)
    as_run = bearer(app, run["run_token"])
    assert as_run.get(path).json()["secrets"] == {"CLAUDE_CODE_OAUTH_TOKEN": CLAUDE_TOKEN}
    clock.now += runs.RUN_TTL  # expired
    assert as_run.get(path).status_code == 401


def test_a_bundle_without_a_subscription_token_says_how_to_fix_it(orchestrator, agent, app, monkeypatch):
    run = start(orchestrator, agent()["id"])
    as_run = bearer(app, run["run_token"])
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    r = as_run.get(f"{API}/runs/{run['run_id']}/bundle")
    assert (r.status_code, error(r)) == (409, "subscription_missing")
    assert r.json()["error"]["message"].endswith("; install.sh --agents, from a release, or scripts/claude-token.sh, in a checkout, stores it")

    def down(name):
        raise secrets.Unavailable("Infisical unreachable: ConnectError")
    monkeypatch.setattr(app.state.integrations.secrets, "resolve", down)
    r = as_run.get(f"{API}/runs/{run['run_id']}/bundle")
    assert (r.status_code, error(r)) == (503, "secrets_unavailable")
    assert as_run.post(f"{API}/runs/{run['run_id']}/end", json={"status": "failed", "summary": "no bundle"}).status_code == 200


def test_an_agent_on_an_anthropic_api_key_gets_the_key_and_never_claudes_token(owner, orchestrator, agent, app, monkeypatch):
    """`provider or runtime` (ADR 0071): a Claude Code agent on the Anthropic API key gets ANTHROPIC_API_KEY alone, whatever
    Claude's token is there too; without one, the run fails saying where it's connected. A run keeps the provider of the
    version it's pinned to."""
    key = "sk-ant-api03-FAKE-test-only-" + "k" * 30
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # whatever the shell running the tests has
    assistant = agent(provider="anthropic")
    run = start(orchestrator, assistant["id"])
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"provider": ""})  # the run keeps v1's
    as_run = bearer(app, run["run_token"])
    r = as_run.get(f"{API}/runs/{run['run_id']}/bundle")
    assert (r.status_code, error(r)) == (409, "subscription_missing") and CLAUDE_TOKEN not in r.text
    assert r.json()["error"]["message"].endswith("connect the Anthropic API key in Settings → Agents → Providers")
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    r = as_run.get(f"{API}/runs/{run['run_id']}/bundle")
    assert r.status_code == 200 and r.json()["secrets"] == {"ANTHROPIC_API_KEY": key}
    assert CLAUDE_TOKEN not in r.text and r.json()["runtime"] == "claude-code"
    finish(orchestrator, run["run_id"])
    run = start(orchestrator, assistant["id"])  # v2: the subscription again
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").json()["secrets"] == {"CLAUDE_CODE_OAUTH_TOKEN": CLAUDE_TOKEN}


def test_an_agent_on_openrouter_gets_opencode_on_the_key_alone_on_openrouters_network(owner, orchestrator, agent, app, monkeypatch):
    """#75: an OpenCode agent on OpenRouter gets OPENROUTER_API_KEY alone, never a ChatGPT token (none is held here, and
    none is asked for), an OpenCode config with only the openrouter provider and its model declared, and the run its
    network by its host; without a key it fails saying where it's connected."""
    key = "sk-or-v1-FAKE-test-only-" + "k" * 40
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    scout = agent("scout", runtime="opencode", provider="openrouter", model="acme/brand-new-model")
    run = start(orchestrator, scout["id"])
    assert (run["runtime"], run["egress"]) == ("opencode", "openrouter.ai")
    as_run = bearer(app, run["run_token"])
    r = as_run.get(f"{API}/runs/{run['run_id']}/bundle")
    assert (r.status_code, error(r)) == (409, "subscription_missing")
    assert r.json()["error"]["message"].endswith("connect OpenRouter in Settings → Agents → Providers")
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    b = as_run.get(f"{API}/runs/{run['run_id']}/bundle").json()
    assert b["secrets"] == {"OPENROUTER_API_KEY": key} and CLAUDE_TOKEN not in json.dumps(b)
    config = json.loads(b["files"]["opencode.json"])
    assert config["enabled_providers"] == ["openrouter"] and config["provider"] == {"openrouter": {"models": {"acme/brand-new-model": {}}}}
    assert config["agent"]["loam"]["model"] == "openrouter/acme/brand-new-model" and b["command"][b["command"].index("--model") + 1] == "openrouter/acme/brand-new-model"
    assert "baseURL" not in json.dumps(config)  # OpenRouter's address is OpenCode's own: no URL in loam's config
    on_mac = bundle.export({"name": "scout", "description": "", "soul_md": "", "runtime": "opencode", "provider": "openrouter",
                            "model": "acme/brand-new-model", "builtin_tools_json": "[]", "can_read": 1}, "https://loam.example.org")
    assert 'model: "openrouter/acme/brand-new-model"' in on_mac["files"][0]["content"]


def test_the_subscription_token_never_reaches_the_run_log(owner, orchestrator, agent, app):
    assistant = agent()
    run = start(orchestrator, assistant["id"])
    as_run = bearer(app, run["run_token"])
    assert as_run.get(f"{API}/runs/{run['run_id']}/bundle").status_code == 200  # loam handed it out: it's remembered
    ended = as_run.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok", "summary": f"my env had {CLAUDE_TOKEN} in it"})
    assert ended.json()["summary"] == "my env had [redacted] in it"
    for page in (owner.get(f"{AGENTS}/{assistant['id']}/runs"), owner.get(f"{AGENTS}/{assistant['id']}"), owner.get(AGENTS)):
        assert page.status_code == 200 and CLAUDE_TOKEN not in page.text


def test_a_run_gets_the_latest_version_of_each_skill_and_only_its_own_token_gets_their_files(owner, orchestrator, agent, app):
    """The latest version at its start, recorded on the run, whatever is imported while it runs; its bundle names the
    files and allows those skills by name; GET /runs/{id}/skills/{sha256} answers only its own token, only those hashes."""
    words = imported(owner, "plain-words", {"rules.md": b"v1\n"})
    imported(owner, "plain-words", {"rules.md": b"v2\n", "scripts/x.sh": b"#!/bin/sh\necho\n"})
    assistant = agent(skills=[words["id"]])
    run = start(orchestrator, assistant["id"])
    later = imported(owner, "plain-words", {"rules.md": b"v3\n"})  # the run keeps v2
    other = start(orchestrator, agent("other")["id"])
    as_run = bearer(app, run["run_token"])

    b = as_run.get(f"{API}/runs/{run['run_id']}/bundle").json()
    [given] = b["skills"]
    assert (given["name"], given["version"], [f["path"] for f in given["files"]]) == ("plain-words", 2, ["SKILL.md", "rules.md", "scripts/x.sh"])
    assert b["skills_dir"] == ".claude/skills"
    permissions = json.loads(b["files"]["settings.json"])["permissions"]
    assert "Skill(plain-words)" in permissions["allow"] and "Skill" not in permissions["deny"]
    assert b["command"][b["command"].index("--tools") + 1] == "Skill"
    rules = next(f for f in given["files"] if f["path"] == "rules.md")
    assert rules["sha256"] == hashlib.sha256(b"v2\n").hexdigest() and rules["size"] == 3

    path = f"{API}/runs/{run['run_id']}/skills/{rules['sha256']}"
    got = as_run.get(path)
    assert (got.status_code, got.content, got.headers["content-type"]) == (200, b"v2\n", "application/octet-stream")
    v3 = hashlib.sha256(b"v3\n").hexdigest()
    assert as_run.get(f"{API}/runs/{run['run_id']}/skills/{v3}").status_code == 404  # not its version
    assert as_run.get(f"{API}/runs/{run['run_id']}/skills/{'0' * 64}").status_code == 404
    assert as_run.get(f"{API}/runs/{run['run_id']}/skills/not-a-hash").status_code == 403  # not a route the gate opens
    agent_token = owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]
    refused = [bearer(app, other["run_token"]).get(path), bearer(app, agent_token).get(path), orchestrator.get(path), owner.get(path)]
    assert [r.status_code for r in refused] == [403, 403, 403, 401]
    assert bearer(app, other["run_token"]).get(f"{API}/runs/{other['run_id']}/skills/{rules['sha256']}").status_code == 404  # none of its own

    log = owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"][0]
    assert log["skills"] == [{"id": words["id"], "name": "plain-words", "version": 2, "version_id": log["skills"][0]["version_id"]}]
    finish(orchestrator, run["run_id"], tools=[{"name": "Skill(plain-words)", "calls": 1}])
    assert as_run.get(path).status_code == 401  # ended: the run token stops
    assert later["version"] == 3


def test_a_skill_deleted_after_the_run_started_is_left_out_of_its_bundle(owner, orchestrator, agent, app):
    """The run recorded it, but its files are gone: the bundle names it nowhere, not in its allow rules either."""
    words, other = imported(owner, "plain-words"), imported(owner, "other")
    assistant = agent(skills=[words["id"], other["id"]])
    run = start(orchestrator, assistant["id"])
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"skills": [words["id"]]})
    assert owner.delete(f"/ui/api/skills/{other['id']}").status_code == 204
    b = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").json()
    assert [s["name"] for s in b["skills"]] == ["plain-words"]
    assert [a for a in json.loads(b["files"]["settings.json"])["permissions"]["allow"] if a.startswith("Skill")] == ["Skill(plain-words)"]


def test_no_tools_allowed_means_every_tool_denied():
    definition = {"name": "x", "runtime": "claude-code", "model": "", "soul_md": "Just a body", "builtin_tools_json": "[]"}
    rendered = bundle.claude_code(definition, "go")
    assert json.loads(rendered["files"]["settings.json"])["permissions"]["allow"] == ["mcp__loam__*"]  # loam's tools, whatever else
    assert rendered["command"][rendered["command"].index("--tools") + 1] == ""
    assert "--model" not in rendered["command"]  # Claude Code's default
    assert rendered["files"]["system-prompt.md"] == "Just a body\n\n" + bundle.primer(frozenset())  # no access: no "With access to" lines
    assert bundle.system_prompt(definition | {"soul_md": ""}) == bundle.primer(frozenset())  # no soul: only the primer
    assert bundle.soul_body("---\r\nname: x\r\n---\r\nBody\r\n") == "Body\r\n"
    assert bundle.soul_body("--- not frontmatter\nBody") == "--- not frontmatter\nBody"


def test_a_cost_limit_is_versioned_and_claude_code_gets_it_as_its_budget(owner, agent):
    assistant = agent()
    assert assistant["max_cost_usd"] == 0  # no limit
    changed = owner.patch(f"{AGENTS}/{assistant['id']}", json={"max_cost_usd": 0.5}).json()
    assert (changed["max_cost_usd"], changed["version"]) == (0.5, 2)
    for wrong in (-1, 1000.01, "lots"):
        assert owner.patch(f"{AGENTS}/{assistant['id']}", json={"max_cost_usd": wrong}).status_code == 422
    definition = {"name": "x", "runtime": "claude-code", "model": "", "soul_md": "", "builtin_tools_json": "[]", "max_cost_usd": 0.5}
    command = bundle.claude_code(definition, "go")["command"]
    assert command[command.index("--max-budget-usd") + 1] == "0.5"
    assert "--max-budget-usd" not in bundle.claude_code(definition | {"max_cost_usd": 0}, "go")["command"]
    del definition["max_cost_usd"]  # a version saved before cost limits
    assert "--max-budget-usd" not in bundle.claude_code(definition, "go")["command"]
    opencode = bundle.opencode(definition | {"runtime": "opencode", "model": "gpt-6-luna", "description": "", "max_cost_usd": 0.5}, "go")
    assert "budget" not in json.dumps(opencode)  # OpenCode has no cost limit: not enforced there, and the agent page says so


@pytest.mark.parametrize("peer, proto, expected", [
    ("10.0.0.1", "https", "https://loam:8484/api/v1"), ("10.0.0.2", "https", "http://loam:8484/api/v1"),
    ("10.0.0.1", None, "http://loam:8484/api/v1"),
])
def test_the_api_base_url_is_where_the_runner_reached_loam(orchestrator, agent, app, peer, proto, expected):
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy="10.0.0.1")
    run = start(orchestrator, agent()["id"])
    runner = bearer(app, run["run_token"], base="http://loam:8484", ip=peer)
    if proto:
        runner.headers["X-Forwarded-Proto"] = proto
    assert runner.get(f"{API}/runs/{run['run_id']}/bundle").json()["api_base_url"] == expected


# --- The run log --------------------------------------------------------------------------------------------

def test_the_agent_page_lists_recent_runs(owner, orchestrator, agent, clock, conn):
    assistant = agent()
    clock.now = utc("2026-10-20T05:00")
    first = start(orchestrator, assistant["id"])
    with db.write(conn):  # as a run its Schedule started, before an earlier change removed it: the log still lists it
        conn.execute("UPDATE agent_run SET trigger = 'schedule' WHERE id = ?", (first["run_id"],))
    clock.now += timedelta(minutes=3)
    finish(orchestrator, first["run_id"], exit_code=0, cost_usd=0.42, summary="Planned the week")
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"description": "v2"})
    second = start(orchestrator, assistant["id"])
    clock.now += runs.RUN_TTL

    log = owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"]
    assert [(r["id"], r["agent"], r["version"], r["trigger"], r["status"]) for r in log] == \
        [(second["run_id"], "assistant", 2, "manual", "expired"), (first["run_id"], "assistant", 1, "schedule", "ok")]
    assert (log[1]["started_at"], log[1]["ended_at"], log[1]["exit_code"], log[1]["cost_usd"], log[1]["summary"]) == \
        ("2026-10-20T05:00:00.000Z", "2026-10-20T05:03:00.000Z", 0, 0.42, "Planned the week")
    assert log[0]["ended_at"] is None
    assert "token_hash" not in log[0] and "run_token" not in log[0]
    assert owner.get(f"{AGENTS}/999/runs").status_code == 404


def test_a_run_reports_its_tools_and_keeps_a_transcript_only_when_its_version_does(owner, orchestrator, agent, app, conn, clock):
    assistant = agent()
    tools = [{"name": "Read", "calls": 2, "errors": 0}, {"name": "Bash", "calls": 1, "errors": 1}]
    run = start(orchestrator, assistant["id"])
    as_run = bearer(app, run["run_token"])
    assert as_run.get(f"{API}/runs/{run['run_id']}/bundle").json()["keep_transcript"] is False
    ended = as_run.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok", "tools": tools, "transcript": '{"type": "result"}'}).json()
    assert (ended["tools"], ended["transcript"]) == (tools, False)  # off: not stored, whatever the runner sent
    assert owner.get(f"/ui/api/runs/{run['run_id']}/transcript").status_code == 404

    owner.patch(f"{AGENTS}/{assistant['id']}", json={"keep_transcripts": True})
    kept = start(orchestrator, assistant["id"])  # pinned to the version that keeps them
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"keep_transcripts": False})  # too late for that run
    as_run = bearer(app, kept["run_token"])
    assert as_run.get(f"{API}/runs/{kept['run_id']}/bundle").json()["keep_transcript"] is True
    line = json.dumps({"type": "assistant", "text": f"my env had {CLAUDE_TOKEN}"})
    assert as_run.post(f"{API}/runs/{kept['run_id']}/end", json={"status": "ok", "tools": [], "transcript": line}).json()["transcript"] is True
    shown = owner.get(f"/ui/api/runs/{kept['run_id']}/transcript")
    assert shown.status_code == 200 and shown.json()["content"] == line.replace(CLAUDE_TOKEN, "[redacted]")  # scrubbed again
    assert bearer(app, owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]).get(f"/ui/api/runs/{kept['run_id']}/transcript").status_code == 401
    log = owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"]
    assert [(r["tools"], r["transcript"]) for r in log] == [([], True), (tools, False)]

    runs.purge(conn, clock.now + runs.TRANSCRIPT_KEEP - timedelta(minutes=1))
    assert owner.get(f"/ui/api/runs/{kept['run_id']}/transcript").status_code == 200
    runs.purge(conn, clock.now + runs.TRANSCRIPT_KEEP + timedelta(minutes=1))  # 30 days after the run ended
    assert owner.get(f"/ui/api/runs/{kept['run_id']}/transcript").status_code == 404



def test_the_bundle_of_an_agent_whose_memory_is_off_says_nothing_of_keeping_memories_but_it_still_recalls(owner, orchestrator, agent, app):
    """ADR 0063's 4a′: no `remember`, no `keep_episode` and no episode asked for at the run's end; recall and ask stay."""
    for name, keeps in (("assistant", False), ("ben", True)):
        made = agent(name, soul_md=SOUL, keep_memories=keeps)
        run = start(orchestrator, made["id"])
        b = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").json()
        system, prompt = b["files"]["system-prompt.md"], b["prompt"]
        assert system == "You are Assistant. Keep the week realistic.\n\n" + bundle.primer(frozenset({"read", "write"}), keeps)
        assert ("remember" in system, "keep_episode" in system, "keep_episode" in prompt) == (keeps, keeps, keeps)
        assert "`recall` with `query`" in system and "`ask_memory` with `question`" in system and "`search_episodes`" in system
        assert prompt.endswith("Your final answer is the run's summary in loam's run log: keep it short, one line when there was nothing to do.")
    plain, kept = bundle.primer(frozenset({"read", "write"})).split("\n"), bundle.primer(frozenset({"read", "write"}), False).split("\n")
    assert len(set(plain) - set(kept)) == 3 and len(set(kept) - set(plain)) == 2  # the episode line goes; two lines are cut, the rest stays

def test_deleting_an_agent_deletes_its_transcripts_and_a_restore_never_starts_keeping_them(owner, orchestrator, agent, app, conn):
    assistant = agent()
    owner.patch(f"{AGENTS}/{assistant['id']}", json={"description": "v2"})
    assert owner.patch(f"{AGENTS}/{assistant['id']}", json={"keep_transcripts": True}).json()["keep_transcripts"] is True
    with db.write(conn):  # a version saved before transcripts existed: it has no keep_transcripts
        snapshot = json.loads(conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = 2", (assistant["id"],)).fetchone()[0])
        del snapshot["keep_transcripts"]
        conn.execute("UPDATE agent_version SET snapshot_json = ? WHERE agent_id = ? AND version = 2", (json.dumps(snapshot), assistant["id"]))
    run = start(orchestrator, assistant["id"])
    finish(bearer(app, run["run_token"]), run["run_id"], transcript='{"type": "result"}')
    assert owner.post(f"{AGENTS}/{assistant['id']}/versions/2/restore").json()["keep_transcripts"] is False
    owner.delete(f"{AGENTS}/{assistant['id']}")
    assert conn.execute("SELECT count(*) FROM run_transcript").fetchone()[0] == 0
    assert owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["total"] == 1  # the run log itself stays


@pytest.mark.parametrize("body", [{}, {"status": "maybe"}, {"status": "ok", "cost_usd": -1}, {"status": "ok", "summary": "x" * 2001},
                                  {"status": "ok", "tools": [{"name": "", "calls": 1}]}, {"status": "ok", "tools": [{"name": "Read", "calls": -1}]},
                                  {"status": "ok", "transcript": "x" * (runs.TRANSCRIPT_MAX + 201)}])
def test_an_end_report_is_checked(orchestrator, agent, body):
    run = start(orchestrator, agent()["id"])
    assert orchestrator.post(f"{API}/runs/{run['run_id']}/end", json=body).status_code == 422
    assert orchestrator.post(f"{API}/runs/999/end", json={"status": "ok"}).status_code == 404
