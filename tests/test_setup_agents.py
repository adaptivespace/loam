"""Settings → Setup's "Agents (optional)" (decision 5): the last item of the checklist. Agents are here
when the agent runner is built on this computer (LOAM_RUNNER_RUNTIMES) and the orchestrator answers (its token used in
the last five minutes, as its long poll of GET /runs/due does): otherwise the item is `unavailable`, shown and never
left. Here, it says whether a subscription is there, where a Claude Code run's bundle would find it; it takes no token
(the owner, 2026-11-28: claude-token.sh does, ADR 0062). It's done once a subscription of a runtime the runner has is
there and a chief of staff is picked (ADR 0039), read at each answer and never stored."""

import re
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from conftest import PUBLIC_URL, TIMEZONE
from test_destination_gate import error
from test_mcp import bearer
from test_secrets import FakeInfisical
from test_secrets_api import infisical
from loam import agent_setup, agents, auth, bundle, chatgpt, db, orchestrator as orchestrator_service, secrets, tokens
from loam.config import Settings

UI = "/ui/api"
STATUS = f"{UI}/agent-setup"
NAME = bundle.CLAUDE_TOKEN
FAKE = "sk-ant-oat01-FAKE-test-only-not-a-real-token-Q7"  # the shape claude setup-token prints; no real token is this
OTHER = "sk-ant-oat01-FAKE-test-only-another-fake-token-Z3"


@pytest.fixture
def settings(tmp_path, request):
    """As conftest's, with the agent runner's runtimes (`indirect` parametrize: another set, or None for no runner)."""
    built = getattr(request, "param", frozenset({"claude-code"}))
    return Settings(db_path=str(tmp_path / "loam.db"), totp_key=Fernet.generate_key().decode(), scheduler=False,
                    env_timezone=TIMEZONE, public_url=PUBLIC_URL, runner_runtimes=built)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(NAME, raising=False)  # whatever the shell running the tests has
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})


@pytest.fixture
def orchestrator(app, owner):
    """An orchestrator token, used as the orchestrator uses it: GET /runs/due. `ask()` asks again."""
    token = owner.post(f"{UI}/orchestrator/tokens").json()["token"]
    client = bearer(app, token)
    client.ask = lambda: client.get("/api/v1/runs/due")
    assert client.ask().status_code == 200
    return client


def item(owner) -> dict:
    return next(s for s in owner.get(f"{UI}/walkthrough").json()["steps"] if s["step"] == "agents")


def chief(owner, name: str = "Chief") -> int:
    made = owner.post(f"{UI}/agents", json={"name": name, "scopes": ["read", "write"]})
    assert made.status_code == 201, made.text
    assert owner.put(f"{UI}/agents/chief-of-staff", json={"agent_id": made.json()["id"]}).status_code == 200
    return made.json()["id"]


def saved(app, conn, value: str = FAKE) -> None:
    """Claude's token in loam's store, as Settings → Secrets saved it before #71 (it refuses it now)."""
    secrets.write(conn, app.state.integrations.secrets.stored, {NAME: value}, [], None, None)


def resolved(app) -> dict:
    """What a Claude Code run's bundle gets (bundle.subscription), as it resolves it."""
    keys = bundle.Keys(app.state.integrations.secrets, None, app.state.settings)
    return bundle.subscription("claude-code", keys, datetime.now(UTC))


# --- whether agents are here ----------------------------------------------------------------------------------------


def test_agents_are_here_once_the_runner_is_built_and_the_orchestrator_answers(owner, app, conn):
    assert item(owner) == {"step": "agents", "state": "unavailable", "walkthrough": False}  # the runner, but no orchestrator
    assert owner.get(STATUS).json() == {"here": False, "runtimes": ["claude-code"], "claude": None, "chatgpt": None}
    token = owner.post(f"{UI}/orchestrator/tokens").json()["token"]
    assert item(owner)["state"] == "unavailable"  # issued, never used: nothing starts runs
    assert bearer(app, token).get("/api/v1/runs/due").status_code == 200  # the orchestrator's long poll
    assert item(owner) == {"step": "agents", "state": None, "walkthrough": False}  # here, still to do
    assert owner.get(STATUS).json()["here"] is True
    assert owner.put(f"{UI}/walkthrough/agents", json={"state": "skipped"}).json()["steps"][6]["state"] == "skipped"
    with conn:  # its last poll six minutes ago: stopped, so not here, and not left
        conn.execute("UPDATE orchestrator_token SET last_used_at = ?", (auth._iso(auth._now() - timedelta(minutes=6)),))
    assert item(owner)["state"] == "unavailable"


@pytest.mark.parametrize("settings", [None, frozenset()], indirect=True)
def test_without_the_runner_agents_are_unavailable_however_the_orchestrator_answers(owner, orchestrator):
    """An install without agents (no runner: loam started without LOAM_RUNNER_RUNTIMES) isn't asked about them."""
    assert item(owner)["state"] == "unavailable"
    assert owner.put(f"{UI}/walkthrough/agents", json={"state": "skipped"}).json()["steps"][6]["state"] == "unavailable"
    assert owner.get(STATUS).json() == {"here": False, "runtimes": [], "claude": None, "chatgpt": None}


# --- done -------------------------------------------------------------------------------------------------------------


def test_done_once_a_subscription_is_there_and_a_chief_of_staff_is_picked(owner, app, conn, orchestrator):
    assert item(owner)["state"] is None
    saved(app, conn)
    assert item(owner)["state"] is None  # a subscription, no chief of staff yet
    agent = chief(owner)
    assert item(owner)["state"] == "done"
    assert owner.put(f"{UI}/agents/chief-of-staff", json={"agent_id": None}).status_code == 200
    assert item(owner)["state"] is None  # none picked: left again
    assert owner.put(f"{UI}/agents/chief-of-staff", json={"agent_id": agent}).status_code == 200
    assert owner.delete(f"{UI}/agents/{agent}").status_code == 204
    assert item(owner)["state"] is None  # a deleted agent is no chief of staff (ADR 0039)
    chief(owner, "Second")
    assert item(owner)["state"] == "done"
    assert owner.post(f"{UI}/secrets", json={"code": owner.code(), "remove": [NAME]}).status_code == 200
    assert item(owner)["state"] is None  # the token gone: left again


@pytest.mark.parametrize("where", ["loam", "environment"])
def test_an_anthropic_api_key_counts_for_claude_code_too(owner, app, conn, orchestrator, monkeypatch, where):
    """#74: Claude Code runs on an Anthropic API key as well as on Claude's token, so Setup counts either."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    chief(owner)
    assert item(owner)["state"] is None
    if where == "loam":
        secrets.write(conn, app.state.integrations.secrets.stored, {"ANTHROPIC_API_KEY": "sk-ant-api03-FAKE-test-only-setup"}, [], None, None)
    else:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-FAKE-test-only-setup")
    assert item(owner)["state"] == "done"


@pytest.mark.parametrize(("settings", "counts"), [(frozenset({"opencode"}), True), (frozenset({"claude-code"}), False)], indirect=["settings"])
def test_an_openrouter_key_counts_for_opencode_alone(owner, app, conn, orchestrator, monkeypatch, counts):
    """#75: OpenCode runs on an OpenRouter key too; a runner without OpenCode can't use one."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    chief(owner)
    secrets.write(conn, app.state.integrations.secrets.stored, {"OPENROUTER_API_KEY": "sk-or-v1-FAKE-test-only-setup"}, [], None, None)
    assert item(owner)["state"] == ("done" if counts else None)


def test_claudes_token_in_the_environment_counts_and_wins(owner, app, orchestrator, monkeypatch):
    chief(owner)
    monkeypatch.setenv(NAME, OTHER)
    assert item(owner)["state"] == "done"
    assert owner.get(STATUS).json()["claude"] == "elsewhere"
    assert resolved(app) == {NAME: OTHER}


@pytest.mark.parametrize("settings", [frozenset({"opencode"}), frozenset({"codex", "claude-code"})], indirect=True)
def test_a_chatgpt_login_loam_holds_counts_for_opencode_and_codex(owner, conn, orchestrator):
    chief(owner)
    assert item(owner)["state"] is None and owner.get(STATUS).json()["chatgpt"] is False
    with conn:  # as `loam openai-login` keeps one (loam.chatgpt)
        conn.execute("INSERT INTO held_secret (name, value_enc, modified_at) VALUES ('chatgpt_login', 'sealed', ?)", (auth._iso(auth._now()),))
    assert item(owner)["state"] == "done" and owner.get(STATUS).json()["chatgpt"] is True


@pytest.mark.parametrize("settings", [frozenset({"opencode"})], indirect=True)
def test_claudes_token_doesnt_count_for_a_runner_without_claude_code(owner, orchestrator, monkeypatch):
    chief(owner)
    monkeypatch.setenv(NAME, OTHER)
    assert item(owner)["state"] is None
    assert owner.get(STATUS).json() == {"here": True, "runtimes": ["opencode"], "claude": None, "chatgpt": False}


def test_with_infisical_the_checklist_asks_it_nothing_and_the_screen_does(owner, app, settings, orchestrator):
    """GET /walkthrough is read at every login: an Infisical outage mustn't hold it up. The screen asks."""
    chief(owner)
    fake = FakeInfisical({NAME: OTHER}, down=True)
    infisical(app, settings, fake)
    assert item(owner)["state"] == "done" and fake.logins == 0 and fake.reads == []
    r = owner.get(STATUS)
    assert error(r) == (503, "secrets_unavailable") and "Infisical" in r.json()["error"]["message"]
    infisical(app, settings, FakeInfisical({NAME: OTHER}))
    assert owner.get(STATUS).json()["claude"] == "elsewhere"
    assert resolved(app) == {NAME: OTHER}  # Infisical first, as ever


# --- the screen's status ------------------------------------------------------------------------------------------


def test_the_screen_says_where_claudes_token_is_in_a_runs_order_and_never_its_value(owner, app, conn, settings, orchestrator, monkeypatch):
    assert owner.get(STATUS).json() == {"here": True, "runtimes": ["claude-code"], "claude": None, "chatgpt": None}
    saved(app, conn)
    r = owner.get(STATUS)
    assert r.json()["claude"] == "loam" and FAKE not in r.text and resolved(app) == {NAME: FAKE}
    monkeypatch.setenv(NAME, OTHER)  # .env wins over loam's store
    assert owner.get(STATUS).json()["claude"] == "elsewhere" and resolved(app) == {NAME: OTHER}
    monkeypatch.delenv(NAME)
    infisical(app, settings, FakeInfisical({NAME: OTHER}))  # and Infisical over both
    r = owner.get(STATUS)
    assert r.json()["claude"] == "elsewhere" and OTHER not in r.text and resolved(app) == {NAME: OTHER}


def test_agents_not_here_never_ask_infisical(owner, app, settings):
    """No orchestrator answering: the screen has nothing to show of the token, so it doesn't ask (an outage is no 503)."""
    fake = FakeInfisical({NAME: OTHER}, down=True)
    infisical(app, settings, fake)
    assert owner.get(STATUS).json() == {"here": False, "runtimes": ["claude-code"], "claude": None, "chatgpt": None}
    assert fake.logins == 0 and fake.reads == []


def test_no_route_takes_a_token_here(owner, orchestrator):
    """The owner, 2026-11-28 (ADR 0062): Claude's token goes in with scripts/claude-token.sh, not on this screen."""
    assert owner.post(f"{STATUS}/claude", json={"token": FAKE, "code": owner.code()}).status_code in (404, 405)
    assert owner.post(STATUS, json={"token": FAKE}).status_code in (404, 405)


def test_only_the_owners_session_reaches_it(app, owner, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.get("/api/v1/agent-setup").status_code == 404
    assert owner.post(f"{UI}/auth/logout").status_code == 204
    assert owner.get(STATUS).status_code == 401


def test_a_working_orchestrator_never_reads_as_gone():
    """The window outlasts the longest gap between two recorded uses of a working orchestrator's token: the touch's
    throttle, then a long poll, a call's timeout and its longest backoff. A change to any of them that would make the
    item flicker between here and not here fails this."""
    gap = tokens.TOUCH_EVERY + timedelta(seconds=orchestrator_service.WAIT + orchestrator_service.TIMEOUT + orchestrator_service.BACKOFF_MAX)
    assert agent_setup.ORCHESTRATOR_SEEN > gap


# --- Your assistant (#91): the Notes page's Make it intelligent ------------------------------------------------------

ASSISTANT = f"{STATUS}/assistant"


def notes(owner) -> int:
    """The notes base kept in loam (ADR 0072), as Start writing makes it."""
    r = owner.post(f"{UI}/vaults/start")
    assert r.status_code == 201, r.text
    return r.json()["id"]


def live(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM agent WHERE deleted_at IS NULL ORDER BY id")]


def reads(owner, base: int):
    return next(v["chief_reads"] for v in owner.get(f"{UI}/vaults").json()["vaults"] if v["id"] == base)


def card(kind: str, state: str = "connected") -> dict:
    return {"kind": kind, "state": state}


@pytest.mark.parametrize(("cards", "built", "picked"), [
    ([card("chatgpt"), card("claude"), card("anthropic"), card("openrouter")], frozenset({"claude-code", "opencode", "codex"}), ("chatgpt", ["opencode", "codex"])),
    ([card("chatgpt"), card("claude", "not_connected")], frozenset({"claude-code", "codex"}), ("chatgpt", ["codex"])),  # ChatGPT alone: never Claude Code
    ([card("chatgpt"), card("claude", "elsewhere")], frozenset({"claude-code"}), ("claude", ["claude-code"])),  # the runner can't run ChatGPT's
    ([card("chatgpt", "needs_sign_in"), card("claude", "unavailable"), card("anthropic", "expiring")], frozenset({"claude-code", "opencode"}),
     ("anthropic", ["claude-code"])),
    ([card("chatgpt", "not_connected"), card("openrouter")], frozenset({"opencode"}), ("openrouter", ["opencode"])),
    ([card("chatgpt", "failing"), card("anthropic", "failing")], frozenset({"claude-code", "opencode"}), None),
    ([card("chatgpt")], None, None),  # loam doesn't know the runner's
])
def test_the_assistant_runs_on_the_first_provider_that_works_with_a_runtime_the_runner_has(cards, built, picked):
    assert agent_setup.runs_on(cards, built) == picked


def test_the_assistant_is_made_picked_and_given_read_on_the_notes_in_one_write_and_twice_is_once(owner, app, conn, orchestrator, monkeypatch):
    """No chief of staff: one press makes Assistant from the soul loam ships, the narrowest agent (its own goals, and
    Read on the notes alone), on Claude's subscription here, picks it, and Change… is on. Again, or three at once: one."""
    monkeypatch.setenv(NAME, FAKE)
    base = notes(owner)
    assert reads(owner, base) is None
    made = owner.post(ASSISTANT, json={"vault_id": base})
    assert made.status_code == 201, made.text
    a = made.json()["agent"]
    assert made.json()["made"] is True and a["name"] == "Assistant" and owner.get(f"{UI}/agents").json()["chief_of_staff_id"] == a["id"]
    assert sorted(a["scopes"]) == ["assigned", "write"] and a["vault_grants"] == [{"vault_id": base, "level": "read"}]
    assert a["grants"] == [] and a["github_grants"] == [] and a["builtin_tools"] == [] and a["skills"] == [] and a["clearance"] == "restricted"
    assert (a["runtime"], a["provider"], a["model"], a["max_cost_usd"]) == ("claude-code", "", "", agent_setup.ASSISTANT_COST)
    assert a["soul_md"] == (agent_setup.SOUL).read_text() and "{{" not in a["soul_md"]
    assert reads(owner, base) is True
    again = owner.post(ASSISTANT, json={"vault_id": base})
    assert again.status_code == 200 and again.json() == {"agent": a, "made": False}
    assert live(conn) == ["Assistant"]


def test_three_presses_at_once_make_one_assistant(owner, app, conn, orchestrator, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv(NAME, FAKE)
    base = notes(owner)
    with ThreadPoolExecutor(3) as pool:
        answers = list(pool.map(lambda _: owner.post(ASSISTANT, json={"vault_id": base}), range(3)))
    assert sorted(r.status_code for r in answers) == [200, 200, 201], [r.text for r in answers]
    assert live(conn) == ["Assistant"] and len({r.json()["agent"]["id"] for r in answers}) == 1


@pytest.mark.parametrize("settings", [frozenset({"claude-code", "opencode"})], indirect=True)
def test_connected_to_chatgpt_alone_the_assistant_runs_on_it_with_its_default_model(owner, app, settings, conn, orchestrator):
    """The issue's criterion 3: ChatGPT connected, the runner with Claude Code too: OpenCode, on a model the account offers."""
    from fake_openai import Codex
    from test_opencode import a_login

    fake = Codex()
    app.state.integrations.transport = fake.transport
    chatgpt._save(conn, auth.fernet(settings), a_login())
    made = owner.post(ASSISTANT, json={"vault_id": notes(owner)})
    assert made.status_code == 201, made.text
    a = made.json()["agent"]
    offered = owner.get(f"{UI}/providers/chatgpt/models?runtime=opencode").json()["models"]
    assert (a["runtime"], a["provider"], a["model"]) == ("opencode", "", offered[0])


@pytest.mark.parametrize(("settings", "key", "picked"), [
    (frozenset({"claude-code", "opencode"}), secrets.ANTHROPIC_KEY, ("claude-code", "anthropic", "")),  # Claude Code's own model
    (frozenset({"opencode"}), secrets.OPENROUTER_KEY, ("opencode", "openrouter", "anthropic/claude-haiku-4.5")),  # its list's first
    (frozenset({"codex"}), None, ("codex", "", "gpt-6.1-sol")),  # ChatGPT on a runner with Codex alone: Codex's default
    (frozenset({"opencode", "codex"}), "no-opencode-model", ("codex", "", "gpt-6.1-sol")),  # OpenCode can run none of the account's
], indirect=["settings"])
def test_on_a_key_or_on_codex_the_assistant_runs_on_that_providers_default(owner, app, settings, conn, orchestrator, monkeypatch, key, picked):
    from fake_openai import Codex
    from fake_openrouter import KEY as OR_KEY, OpenRouter
    from test_opencode import a_login

    for name in (secrets.ANTHROPIC_KEY, secrets.OPENROUTER_KEY):
        monkeypatch.delenv(name, raising=False)
    if key in (secrets.ANTHROPIC_KEY, secrets.OPENROUTER_KEY):
        monkeypatch.setenv(key, OR_KEY if key == secrets.OPENROUTER_KEY else "sk-ant-api03-FAKE-test-only-not-a-real-key-Q7")
        app.state.integrations.transport = OpenRouter().transport
    else:
        app.state.integrations.transport = Codex().transport
        chatgpt._save(conn, auth.fernet(settings), a_login())
        if key == "no-opencode-model":
            monkeypatch.setattr(chatgpt, "OPENCODE_MODELS", frozenset())
    said = owner.get(ASSISTANT)  # what the page says before you press
    assert said.status_code == 200, said.text
    assert (said.json()["runtime"], said.json()["provider"], said.json()["model"], said.json()["max_cost_usd"]) == (*picked, 2.0)
    made = owner.post(ASSISTANT, json={"vault_id": notes(owner)})
    assert made.status_code == 201, made.text
    a = made.json()["agent"]
    assert (a["runtime"], a["provider"], a["model"], a["max_cost_usd"]) == (*picked, 2.0)


def test_nothing_is_made_without_a_provider_that_works(owner, app, conn, orchestrator):
    r = owner.post(ASSISTANT, json={"vault_id": notes(owner)})
    assert error(r) == (409, "no_provider") and live(conn) == []
    assert owner.get(f"{UI}/agents").json()["chief_of_staff_id"] is None


def test_your_chief_of_staff_is_given_read_on_the_notes_only_when_named_and_nothing_else_changes(owner, app, conn, orchestrator):
    """An agent you have is never changed unless the page said so: unnamed, it's 409 with who's picked now; named, it
    gets Read on the notes as a new version, and nothing else of it changes. No agent is made."""
    you = chief(owner)
    base = notes(owner)
    before = owner.get(f"{UI}/agents/{you}").json()
    r = owner.post(ASSISTANT, json={"vault_id": base})
    assert error(r) == (409, "setup_changed") and r.json()["chief_of_staff_id"] == you
    assert owner.post(ASSISTANT, json={"vault_id": base, "agent_id": you + 1}).status_code == 409
    done = owner.post(ASSISTANT, json={"vault_id": base, "agent_id": you})
    assert done.status_code == 200 and done.json()["made"] is False
    after = done.json()["agent"]
    assert after["vault_grants"] == [{"vault_id": base, "level": "read"}] and after["version"] == before["version"] + 1
    assert {k: v for k, v in after.items() if k not in ("vault_grants", "version", "modified_at")} == \
        {k: v for k, v in before.items() if k not in ("vault_grants", "version", "modified_at")}
    assert live(conn) == ["Chief"] and reads(owner, base) is True
    assert owner.post(ASSISTANT, json={"vault_id": base, "agent_id": you}).json()["agent"]["version"] == after["version"]  # again: nothing


def test_a_clearance_below_the_notes_is_said_and_never_raised(owner, app, conn, orchestrator, monkeypatch):
    monkeypatch.setenv(NAME, FAKE)
    base = notes(owner)
    low = owner.post(f"{UI}/agents", json={"name": "Low", "clearance": "standard", "code": owner.code()}).json()["id"]
    assert owner.put(f"{UI}/agents/chief-of-staff", json={"agent_id": low}).status_code == 200
    r = owner.post(ASSISTANT, json={"vault_id": base, "agent_id": low})
    assert error(r) == (409, "clearance") and "Access tab" in r.json()["error"]["message"]
    assert owner.get(f"{UI}/agents/{low}").json()["vault_grants"] == [] and reads(owner, base) is False
    # No chief of staff, and notes above a new agent's clearance: said too, and nothing made
    assert owner.put(f"{UI}/agents/chief-of-staff", json={"agent_id": None}).status_code == 200
    assert owner.patch(f"{UI}/integrations/{base}", json={"config": {"local": True, "level": "private"}, "code": owner.code()}).status_code == 200
    r = owner.post(ASSISTANT, json={"vault_id": base})
    assert error(r) == (409, "clearance") and live(conn) == ["Low"]
    assert r.json()["error"]["message"].startswith("Your notes are Private, and a new agent may read only up to Restricted: make the assistant")


def test_an_agent_called_assistant_already_is_never_taken_over(owner, app, conn, orchestrator, monkeypatch):
    monkeypatch.setenv(NAME, FAKE)
    other = owner.post(f"{UI}/agents", json={"name": "assistant"}).json()
    r = owner.post(ASSISTANT, json={"vault_id": notes(owner)})
    assert error(r) == (409, "name_taken") and live(conn) == ["assistant"]
    assert owner.get(f"{UI}/agents/{other['id']}").json() == other


def test_the_assistants_scopes_are_the_narrowest_that_pass_a_curators_report_on(owner, app, conn, orchestrator, monkeypatch):
    """To verify on #91: the curator reports to your chief of staff with one goal assigned to it (its soul's "Reporting
    to your chief of staff"). With a new agent's scopes, `assigned` and `write`, the assistant reads that goal and its
    inbox item, makes one goal for you, comments, marks the report done and takes the item off its inbox, as its soul
    says. Write alone can't read the report; `assigned` alone isn't an agent loam makes (it can't report back); `read`
    (every goal) isn't needed. Every tool its soul names is one these scopes show it."""
    from loam import mcp

    monkeypatch.setenv(NAME, FAKE)
    base = notes(owner)
    a = owner.post(ASSISTANT, json={"vault_id": base}).json()["agent"]
    curator = owner.post(f"{UI}/agents", json={"name": "curator", "scopes": ["assigned", "write", "reading"],
                                              "vault_grants": [{"vault_id": base, "level": "write"}]}).json()
    token = lambda agent: bearer(app, owner.post(f"{UI}/agents/{agent['id']}/tokens").json()["token"])  # noqa: E731
    report = token(curator).post("/api/v1/goals", json={"title": "Curator: 1 items need the owner", "horizon": "day",
                                                        "date": datetime.now(UTC).date().isoformat(), "assignee": "Assistant",
                                                        "notes_md": "- Notes/Plans.md: two notes say opposite things. Pick one."})
    assert report.status_code == 201, report.text
    goal = report.json()["id"]
    you = token(a)
    item = next(i for i in you.get("/api/v1/inbox").json()["items"] if i["goal_id"] == goal)
    assert you.get(f"/api/v1/goals/{goal}").json()["notes_md"].startswith("- Notes/Plans.md")
    told = you.post("/api/v1/goals", json={"title": "1 things need you", "horizon": "day", "date": datetime.now(UTC).date().isoformat(),
                                           "notes_md": "- Two notes about your plans say opposite things: pick one."})
    assert told.status_code == 201, told.text
    assert conn.execute("SELECT assignee_id FROM goal WHERE id = ?", (told.json()["id"],)).fetchone()[0] is None  # yours
    assert you.post(f"/api/v1/goals/{goal}/comments", json={"body_md": "Passed on."}).status_code == 201
    assert you.patch(f"/api/v1/goals/{goal}", json={"done_date": datetime.now(UTC).date().isoformat()}).status_code == 200
    assert you.post(f"/api/v1/inbox/{item['id']}/done").status_code in (200, 204)
    writer = owner.post(f"{UI}/agents", json={"name": "writer", "scopes": ["write"]}).json()
    assert token(writer).get(f"/api/v1/goals/{goal}").status_code == 403
    assert owner.post(f"{UI}/agents", json={"name": "reader", "scopes": ["assigned"]}).status_code == 422
    shown = mcp.visible(agents.api_scopes(agents.get(conn, a["id"])))
    named = set(re.findall(r"`([a-z_]+)`", a["soul_md"])) & {t.name for t in mcp.TOOLS}
    assert named and named <= set(shown), named - set(shown)


def test_notes_switched_off_are_refused_and_nothing_is_made(owner, app, conn, orchestrator, monkeypatch):
    """A vault switched off reads nothing, so an assistant made for it would never tick the step: said, nothing made."""
    monkeypatch.setenv(NAME, FAKE)
    base = notes(owner)
    assert owner.patch(f"{UI}/integrations/{base}", json={"enabled": False}).status_code == 200
    r = owner.post(ASSISTANT, json={"vault_id": base})
    assert error(r) == (409, "notes_off") and "switch it on in Settings → Sources" in r.json()["error"]["message"]
    assert live(conn) == [] and owner.get(f"{UI}/agents").json()["chief_of_staff_id"] is None
    you = chief(owner)
    assert error(owner.post(ASSISTANT, json={"vault_id": base, "agent_id": you})) == (409, "notes_off")
    assert owner.get(f"{UI}/agents/{you}").json()["vault_grants"] == []


def test_a_write_that_fails_halfway_leaves_no_agent_and_no_pick(owner, app, conn, orchestrator, monkeypatch):
    """One write: the agent made, then the pick failing, rolls the agent back too."""
    monkeypatch.setenv(NAME, FAKE)
    base = notes(owner)

    def fail(*_):
        raise RuntimeError("the pick failed")

    with monkeypatch.context() as m:
        m.setattr(agents, "put_chief_of_staff", fail)
        with pytest.raises(RuntimeError):
            owner.post(ASSISTANT, json={"vault_id": base})
    assert live(conn) == [] and conn.execute("SELECT count(*) FROM agent_version").fetchone()[0] == 0
    assert owner.get(f"{UI}/agents").json()["chief_of_staff_id"] is None
    assert owner.post(ASSISTANT, json={"vault_id": base}).status_code == 201  # and pressed again, it's made
