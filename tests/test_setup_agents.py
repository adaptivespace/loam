"""Settings → Setup's "Agents (optional)" (decision 5): the last item of the checklist. Agents are here
when the agent runner is built on this computer (LOAM_RUNNER_RUNTIMES) and the orchestrator answers (its token used in
the last five minutes, as its long poll of GET /runs/due does): otherwise the item is `unavailable`, shown and never
left. Here, it says whether a subscription is there, where a Claude Code run's bundle would find it; it takes no token
(the owner, 2026-11-28: claude-token.sh does, ADR 0062). It's done once a subscription of a runtime the runner has is
there and a chief of staff is picked (ADR 0039), read at each answer and never stored."""

from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from conftest import PUBLIC_URL, TIMEZONE
from test_destination_gate import error
from test_mcp import bearer
from test_secrets import FakeInfisical
from test_secrets_api import infisical
from loam import agent_setup, auth, bundle, db, orchestrator as orchestrator_service, secrets, tokens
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
