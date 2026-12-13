"""Codex CLI agents (ADR 0051): the ChatGPT login loam holds handed to Codex as its auth.json (an access token, no
refresh token, nothing else), the Codex bundle (its config.toml in a home of its own: tools fail closed, telemetry and
update checks off, loam's /mcp with the run token from the environment), the runtime as the orchestrator and the agent
page see it, the agent table's migration, and the export to your Mac. The runner's side is in tests/test_runner.py, the
scripts' in tests/test_scripts.py, and the real Codex binary against a fake ChatGPT backend in tests/test_runtimes.py."""

import dataclasses
import json
import tomllib
from contextlib import closing
from datetime import timedelta

import pytest

from conftest import BASE
from test_opencode import NOW, AGENTS, API, Held, OpenAI, a_login, bearer, jwt
from loam import agents, auth, bundle, chatgpt, db, secrets
from loam.http import ApiError


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())


@pytest.fixture
def held(tmp_path):
    h = Held(str(tmp_path / "t.db"))
    yield h
    h.conn.close()


ACCESS = jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acct-9", "chatgpt_plan_type": "plus"}, "exp": 4_102_444_800})


# --- the login ------------------------------------------------------------------------------------------------


def test_a_codex_run_gets_the_access_token_as_codexs_auth_file_and_nothing_more(held):
    """Codex's own sign-in (`chatgpt`), with `last_refresh`, without which Codex sends no token and every run failed with
    a 401 (#29); the access token stands in for the id token; the refresh token never leaves loam."""
    held.put(a_login(access=ACCESS))
    handed = chatgpt.codex_auth(held.conn, held.fernet, NOW + timedelta(minutes=30), clock=lambda: NOW)
    assert list(handed) == ["auth.json"]
    assert json.loads(handed["auth.json"]) == {"auth_mode": "chatgpt", "OPENAI_API_KEY": None,
                                               "tokens": {"id_token": ACCESS, "access_token": ACCESS, "refresh_token": "", "account_id": "acct-9"},
                                               "last_refresh": (NOW - timedelta(days=1)).isoformat()}
    assert "refresh-1" not in handed["auth.json"]
    assert secrets.scrub(f"leaked {ACCESS}") == "leaked [redacted]"


def test_a_token_refreshed_for_a_codex_run_is_handed_out_as_refreshed_then(held):
    """last_refresh must be present and truthful: the refresh's time, not the sign-in's."""
    openai = OpenAI()
    held.put(a_login(expires_in=timedelta(minutes=5)))
    handed = json.loads(chatgpt.codex_auth(held.conn, held.fernet, NOW + timedelta(minutes=30), openai.transport, clock=lambda: NOW)["auth.json"])
    assert handed["tokens"]["access_token"] == "access-2" and handed["last_refresh"] == NOW.isoformat()


def test_a_login_without_an_account_is_refused_for_codex(held):
    held.put(a_login(account_id=None))
    with pytest.raises(ApiError) as refused:
        chatgpt.codex_auth(held.conn, held.fernet, NOW + timedelta(minutes=30), clock=lambda: NOW)
    assert (refused.value.status, refused.value.code) == (409, "subscription_missing") and refused.value.message.endswith(
        "; sign in again on Settings → Agents → Providers, or with install.sh --agents, from a release, or scripts/openai-login.sh,"
        " in a checkout")


# --- the bundle -----------------------------------------------------------------------------------------------


def definition(tools: list[str] = (), **changes) -> dict:
    return {"name": "assistant", "description": "Plans my week", "soul_md": "---\nname: assistant\n---\nYou are Assistant.",
            "runtime": "codex", "model": "gpt-6-luna", "builtin_tools_json": json.dumps(list(tools)), "can_read": 1} | changes


def config(tools: list[str] = (), skills: list[str] = (), **changes) -> dict:
    rendered = bundle.codex(definition(tools, **changes), "Do your work", skills, mcp_url="http://loam:8484/mcp")
    assert rendered["files"] == {} and rendered["home"]["env"] == "CODEX_HOME" and list(rendered["home"]["files"]) == ["config.toml"]
    return tomllib.loads(rendered["home"]["files"]["config.toml"])


@pytest.mark.parametrize("tools, shell, sandbox, search", [
    ([], False, "read-only", "disabled"),  # loam's tools alone: apply_patch is offered, and refused by the sandbox
    (["bash", "read"], True, "danger-full-access", "disabled"),  # the runner is the sandbox, as for Claude Code's Bash
    (["edit", "write", "websearch"], False, "danger-full-access", "cached"),
])
def test_the_codex_config_gives_exactly_the_agents_tools(tools, shell, sandbox, search):
    c = config(tools)
    assert (c["features"]["shell_tool"], c["features"]["unified_exec"], c["sandbox_mode"], c["web_search"]) == (shell, shell, sandbox, search)
    assert c["approval_policy"] == "never"  # nothing could answer
    assert set(bundle.CODEX_OFF) == {"apps", "browser_use", "computer_use", "goals", "hooks", "image_generation", "in_app_browser",
                                     "memories", "multi_agent_v2", "plugins", "remote_plugin", "skill_mcp_dependency_install", "sleep_tool",
                                     "tool_suggest", "view_image"}  # checked against Codex 0.170.0's features (ADR 0051)
    assert all(c["features"][f] is False for f in bundle.CODEX_OFF) and c["agents"] == {"enabled": False}
    assert c["tools"] == {"experimental_request_user_input": {"enabled": False}} and c["skills"] == {"bundled": {"enabled": False}}


def test_the_codex_config_turns_off_telemetry_and_updates_and_reads_no_agents_md():
    c = config()
    assert (c["check_for_update_on_startup"], c["analytics"], c["feedback"]) == (False, {"enabled": False}, {"enabled": False})
    assert c["otel"] == {"exporter": "none", "metrics_exporter": "none", "trace_exporter": "none"}
    assert (c["history"], c["project_doc_max_bytes"], c["cli_auth_credentials_store"]) == ({"persistence": "none"}, 0, "file")
    assert c["tool_output_token_limit"] * 1.2 * 4 >= 1.25 * 48_000  # mcp.FALLBACK_MAX whole, with a fifth to spare (ADR 0007)


def test_the_codex_config_connects_to_loams_mcp_with_the_run_token_from_the_environment():
    c = config()
    assert c["mcp_servers"] == {"loam": {"url": "http://loam:8484/mcp", "bearer_token_env_var": "LOAM_TOKEN", "required": True,
                                          "tool_timeout_sec": 60.0, "default_tools_approval_mode": "approve", "omit_tools_from": ["deferred"]}}
    assert "loamrun_" not in json.dumps(c)


def test_the_soul_and_primer_are_codexs_developer_instructions_whatever_they_hold():
    soul = 'You are Assistant. "Quoted", a back\\slash, a tab\tand a bell \x07, \x7f, émigré 😀\n"""\nend'
    c = config(soul_md=soul)
    assert c["developer_instructions"] == bundle.system_prompt(definition(soul_md=soul))
    assert c["developer_instructions"].startswith(soul + "\n\n# loam API")
    assert c["model"] == "gpt-6-luna" and config(model="openai/gpt-6-luna")["model"] == "gpt-6-luna"


def test_toml_writes_only_bare_keys():
    with pytest.raises(ValueError, match="not a bare TOML key"):
        bundle.toml({"a b": 1})
    assert tomllib.loads(bundle.toml({"x": 1, "t": {"u": {"v": [True, "w"]}}})) == {"x": 1, "t": {"u": {"v": [True, "w"]}}}


def test_the_codex_command():
    rendered = bundle.codex(definition(), "Do your work", mcp_url="http://loam:8484/mcp")
    assert rendered["command"] == ["codex", "exec", "--json", "--strict-config", "--ephemeral", "--ignore-rules", "--skip-git-repo-check",
                                   "--", "Do your work"]
    assert rendered["skills_dir"] == ".agents/skills"


@pytest.mark.parametrize("tools, skills, says", [
    (["read"], [], "Codex reads, finds and searches files only with its shell"),
    (["glob", "grep"], [], "Codex reads, finds and searches files only with its shell"),
    (["bash", "webfetch"], [], "Codex has no web fetch tool"),
    (["edit"], [], "Codex edits and writes files with one tool"),
    (["write", "read", "bash"], [], "Codex edits and writes files with one tool"),
    ([], ["plain-words"], "Codex opens a skill's SKILL.md with its shell"),
])
def test_a_grant_codex_could_only_give_by_widening_it_is_refused_never_widened(tools, skills, says):
    with pytest.raises(ApiError) as refused:  # a version saved before the check: its run fails, saying why
        bundle.codex(definition(tools), "Do your work", skills, mcp_url="http://loam:8484/mcp")
    assert (refused.value.status, refused.value.code) == (409, "runtime_tools") and refused.value.message.startswith(says)
    assert agents.codex_refused(set(tools), bool(skills)).startswith(says)


def test_codex_skills_need_shell_and_go_where_codex_finds_them():
    c = config(["bash", "read"], ["plain-words"])
    assert c["features"]["shell_tool"] is True
    files = [{"path": p, "size": 1, "sha256": "0" * 64} for p in ("SKILL.md", "AGENTS.md")]
    assert bundle.delivered("codex", files) == files  # Codex reads no AGENTS.md at all (project_doc_max_bytes = 0)


def test_a_codex_agent_without_a_model_gets_no_guessed_one():
    with pytest.raises(ApiError) as missing:
        bundle.codex(definition(model=""), "Do your work", mcp_url="http://loam:8484/mcp")
    assert (missing.value.status, missing.value.code) == (409, "model_missing") and "scripts/openai-models.sh" in missing.value.message


# --- the runtime in loam --------------------------------------------------------------------------------------


def test_a_codex_agent_runs_with_its_bundle_on_openais_network(app, owner):
    login = a_login(access=ACCESS, expires_in=timedelta(days=365 * 20))
    with closing(db.connect(app.state.settings.db_path)) as conn:
        chatgpt._save(conn, auth.fernet(app.state.settings), login)
    made = owner.post(AGENTS, json={"name": "codex", "scopes": ["read"], "runtime": "codex", "model": "gpt-6-luna", "builtin_tools": ["bash", "read"]})
    assert made.status_code == 201, made.text
    agent = made.json()
    orchestrator = bearer(app, owner.post("/ui/api/orchestrator/tokens").json()["token"])
    assert owner.post(f"{AGENTS}/{agent['id']}/run-now").status_code == 200
    assert orchestrator.get(f"{API}/runs/due").json()["due"] == [{"agent_id": agent["id"], "name": "codex", "trigger": "manual", "runtime": "codex",
                                                                  "egress": "chatgpt.com"}]
    run = orchestrator.post(f"{API}/agents/{agent['id']}/runs").json()
    from loam import orchestrator as orch
    assert orch.spec(run["run_id"], run["run_token"], run["egress"])["HostConfig"]["NetworkMode"] == "loam-runners-openai"
    got = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert got.status_code == 200, got.text
    b = got.json()
    assert b["runtime"] == "codex" and b["command"][:2] == ["codex", "exec"] and b["files"] == {}
    assert tomllib.loads(b["home"]["files"]["config.toml"])["mcp_servers"]["loam"]["url"] == f"{BASE}/mcp"  # where the runner reached loam
    assert list(b["secrets"]) == ["auth.json"] and json.loads(b["secrets"]["auth.json"])["tokens"]["access_token"] == ACCESS
    assert "refresh-1" not in got.text


@pytest.mark.parametrize("model, tools, ok", [
    ("gpt-6-luna", ["bash", "read"], True), ("openai/gpt-6.1-sol", [], True), ("", [], False), ("claude-opus-5-5", [], False),
    ("gpt-6-luna", ["read"], False), ("gpt-6-luna", ["bash", "webfetch"], False), ("gpt-6-luna", ["edit", "write", "websearch"], True),
    ("gpt-6-luna", ["edit"], False), ("gpt-6-luna", ["bash", "write"], False),
])
def test_a_codex_agent_takes_openai_models_and_only_tools_codex_can_give(owner, model, tools, ok):
    made = owner.post(AGENTS, json={"name": "a", "scopes": ["read"], "runtime": "codex", "model": model, "builtin_tools": tools})
    assert (made.status_code == 201) is ok, made.text
    if not ok and model:
        assert "Codex" in made.json()["error"]["message"]


def test_the_agents_list_says_which_runtimes_the_runner_has(app, owner):
    assert owner.get(AGENTS).json()["runtimes"] is None  # loam doesn't know
    app.state.settings = dataclasses.replace(app.state.settings, runner_runtimes=frozenset({"opencode", "claude-code"}))
    assert owner.get(AGENTS).json()["runtimes"] == ["claude-code", "opencode"]
    made = owner.post(AGENTS, json={"name": "c", "scopes": ["read"], "runtime": "codex", "model": "gpt-6-luna"}).json()
    listed = owner.get(AGENTS).json()
    assert "scripts/runner-setup.sh --runtimes claude-code,codex,opencode" in listed["not_built"][str(made["id"])]


def test_a_codex_agent_exports_as_a_codex_profile(owner):
    made = owner.post(AGENTS, json={"name": "Week Planner", "scopes": ["write"], "runtime": "codex", "model": "gpt-6-luna",
                                    "builtin_tools": ["bash", "read"], "clearance": "standard", "code": owner.code()}).json()  # export needs standard (ADR 0066)
    exported = owner.get(f"{AGENTS}/{made['id']}/export").json()
    [profile] = exported["files"]
    assert profile["path"] == "~/.codex/week-planner.config.toml" and exported["command"] == "LOAM_TOKEN=… codex --profile week-planner"
    c = tomllib.loads(profile["content"])
    assert c["mcp_servers"]["loam"]["url"] == f"{BASE}/mcp" and c["mcp_servers"]["loam"]["bearer_token_env_var"] == "LOAM_TOKEN"
    assert c["features"] == {"shell_tool": True, "unified_exec": True} and "sandbox_mode" not in c  # your Mac's own sandbox applies
    assert exported["enforced"] is False


# --- the migration ------------------------------------------------------------------------------------------


def test_migration_104_rebuilds_the_agent_table_keeping_every_row_id_reference_and_its_sequence(tmp_path):
    """SQLite can't change a CHECK: 104 rebuilds agent so 'codex' is a runtime, keeping every column of every agent (a
    tombstone too), what points at them, and the sequence above an id handed out and rolled back, so none is reused."""
    with closing(db.connect(str(tmp_path / "t.db"))) as conn:
        db.migrate(conn, upto=103)
        now = "2026-11-19T08:00:00.000Z"
        for name, runtime, deleted in (("assistant", "claude-code", None), ("gpt", "opencode", None), ("gone", "claude-code", now)):
            conn.execute("INSERT INTO agent (name, runtime, model, can_read, can_write, created_at, modified_at, deleted_at, builtin_tools_json,"
                         " skills_json, max_cost_usd) VALUES (?, ?, 'm', 1, 0, ?, ?, ?, '[\"read\"]', '[3]', 0.5)", (name, runtime, now, now, deleted))
            conn.execute("INSERT INTO agent_version (agent_id, version, snapshot_json, created_at) VALUES (last_insert_rowid(), 1, '{}', ?)", (now,))
        conn.execute("UPDATE sqlite_sequence SET seq = 9 WHERE name = 'agent'")  # id 4 to 9 handed out, never kept
        conn.commit()
        with pytest.raises(Exception, match="CHECK"):
            conn.execute("INSERT INTO agent (name, runtime, can_read, can_write, created_at, modified_at) VALUES ('x', 'codex', 1, 0, ?, ?)", (now, now))
        conn.rollback()  # the refused insert opened a transaction, in which migrate couldn't turn foreign keys off
        before = [dict(r) for r in conn.execute("SELECT * FROM agent ORDER BY id")]
        db.migrate(conn, upto=104)  # 104 itself: a later migration may add a column of its own (111: github_grants_json)
        assert [dict(r) for r in conn.execute("SELECT * FROM agent ORDER BY id")] == before
        assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'agent'").fetchone()[0] == 9
        assert [tuple(r) for r in conn.execute("PRAGMA foreign_key_check")] == []
        assert conn.execute("SELECT count(*) FROM agent_version").fetchone()[0] == 3
        conn.execute("INSERT INTO agent (name, runtime, can_read, can_write, created_at, modified_at) VALUES ('x', 'codex', 1, 0, ?, ?)", (now, now))
        assert conn.execute("SELECT max(id) FROM agent").fetchone()[0] == 10
        with pytest.raises(Exception, match="CHECK"):
            conn.execute("INSERT INTO agent (name, runtime, can_read, can_write, created_at, modified_at) VALUES ('y', 'gemini', 1, 0, ?, ?)", (now, now))
        with pytest.raises(Exception, match="UNIQUE"):  # the index on a live agent's name is back
            conn.execute("INSERT INTO agent (name, runtime, can_read, can_write, created_at, modified_at) VALUES ('Assistant', 'codex', 1, 0, ?, ?)", (now, now))
