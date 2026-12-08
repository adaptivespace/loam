"""OpenCode agents: loam's hold on your ChatGPT login (loam.chatgpt: the device sign-in, a refresh under a
lock stored, encrypted, before anything is handed out, a run getting only an access token, the models the account
offers), the OpenCode bundle (config, permissions, command), the runtime in what the orchestrator sees, and the model check. The runner's side is in tests/test_runner.py,
the scripts' in tests/test_scripts.py."""

import base64
import json
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from conftest import BASE
from loam import auth, bundle, chatgpt, cli, db, secrets
from loam.http import ApiError

AGENTS, API = "/ui/api/agents", "/api/v1"
NOW = datetime(2026, 10, 22, 8, 0, tzinfo=UTC)
HOUR = 3600 * 1000


def jwt(claims: dict) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"e30.{part}.sig"


class Held:
    """loam's database as loam.chatgpt keeps the login in it, with the key it encrypts it with."""

    def __init__(self, path: str):
        self.conn = db.connect(path)
        db.migrate(self.conn)
        self.fernet = Fernet(Fernet.generate_key())

    def put(self, value: dict) -> None:
        chatgpt._save(self.conn, self.fernet, value)

    @property
    def login(self) -> dict:
        return chatgpt._stored(self.conn, self.fernet)

    def access(self, until: datetime, transport, now: datetime = NOW) -> dict:
        return json.loads(chatgpt.access(self.conn, self.fernet, until, transport, clock=lambda: now)[chatgpt.VARIABLE])["openai"]


class OpenAI:
    """auth.openai.com: device codes, the code exchange and refreshes. Each refresh token works once, as OpenAI's do."""

    def __init__(self):
        self.valid = {"refresh-1"}
        self.calls: list[tuple[str, dict]] = []
        self.pending = 1  # the device token answers 403 this many times before the code is entered
        self.n = 1
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.headers.get("content-type") == "application/json" else \
            {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append((request.url.path, body))
        if request.url.path == "/api/accounts/deviceauth/usercode":
            return httpx.Response(200, json={"device_auth_id": "dev-1", "user_code": "ABCD-1234", "interval": "1"})
        if request.url.path == "/api/accounts/deviceauth/token":
            if self.pending:
                self.pending -= 1
                return httpx.Response(403, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"authorization_code": "code-1", "code_verifier": "verifier-1"})
        if request.url.path == "/oauth/token" and body["grant_type"] == "authorization_code":
            return self.tokens()
        if request.url.path == "/oauth/token" and body["grant_type"] == "refresh_token":
            if body["refresh_token"] not in self.valid:
                return httpx.Response(401, json={"error": "invalid_grant"})
            self.valid.discard(body["refresh_token"])
            return self.tokens()
        return httpx.Response(404)

    def tokens(self) -> httpx.Response:
        self.n += 1
        self.valid.add(f"refresh-{self.n}")
        return httpx.Response(200, json={"access_token": f"access-{self.n}", "refresh_token": f"refresh-{self.n}", "expires_in": 864000,
                                         "id_token": jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acct-9"}})})


def a_login(expires_in: timedelta = timedelta(days=5), **changes) -> dict:
    return {"access": "access-1", "refresh": "refresh-1", "expires": int((NOW + expires_in).timestamp() * 1000), "account_id": "acct-9",
            "refreshed_at": (NOW - timedelta(days=1)).isoformat()} | changes


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())


@pytest.fixture
def openai():
    return OpenAI()


@pytest.fixture
def held(tmp_path):
    h = Held(str(tmp_path / "t.db"))
    yield h
    h.conn.close()


def handed(result: dict) -> dict:
    return json.loads(result[chatgpt.VARIABLE])["openai"]


# --- the login ------------------------------------------------------------------------------------------------


def test_the_device_sign_in_keeps_loams_own_login_encrypted_and_shows_only_the_code(openai, held):
    said = []
    chatgpt.login(held.conn, held.fernet, said.append, openai.transport, sleep=lambda s: None, clock=lambda: NOW)
    assert said == ["Open https://auth.openai.com/codex/device in a browser, sign in to ChatGPT and enter the code ABCD-1234"]
    assert held.login == {"access": "access-2", "refresh": "refresh-2", "expires": int((NOW + timedelta(days=10)).timestamp() * 1000),
                          "account_id": "acct-9", "refreshed_at": NOW.isoformat()}
    stored = held.conn.execute("SELECT * FROM held_secret").fetchone()
    assert (stored["name"], stored["modified_at"]) == ("chatgpt_login", NOW.isoformat()) and "refresh-2" not in stored["value_enc"]
    assert chatgpt.held(held.conn) == NOW.isoformat()
    exchange = openai.calls[-1][1]
    assert exchange == {"grant_type": "authorization_code", "code": "code-1", "redirect_uri": "https://auth.openai.com/deviceauth/callback",
                        "client_id": chatgpt.CLIENT_ID, "code_verifier": "verifier-1"}
    assert secrets.scrub("access-2 refresh-2") == "[redacted] [redacted]"
    openai.pending = 0
    chatgpt.login(held.conn, held.fernet, said.append, openai.transport, sleep=lambda s: None, clock=lambda: NOW)
    assert held.login["refresh"] == "refresh-3"  # signing in again replaces it


def test_a_refused_device_sign_in_says_how_to_allow_it(held):
    refusing = httpx.MockTransport(lambda r: httpx.Response(400))
    with pytest.raises(chatgpt.LoginError, match="device code sign-in"):
        chatgpt.login(held.conn, held.fernet, lambda line: None, refusing)
    assert chatgpt.held(held.conn) is None


# --- access tokens for runs -----------------------------------------------------------------------------------


def test_a_run_gets_only_the_access_token_while_it_lasts_past_the_run(openai, held):
    held.put(a_login())
    auth = held.access(NOW + timedelta(minutes=30), openai.transport)
    assert auth == {"type": "oauth", "refresh": "", "access": "access-1", "expires": a_login()["expires"], "accountId": "acct-9"}
    assert openai.calls == []  # nothing to refresh


def test_a_login_about_to_expire_is_refreshed_once_and_stored_before_the_run_gets_it(openai, held):
    held.put(a_login(expires_in=timedelta(minutes=20)))  # the run would outlive it
    auth = held.access(NOW + timedelta(minutes=30), openai.transport)
    assert auth["access"] == "access-2" and auth["refresh"] == ""
    assert held.login["refresh"] == "refresh-2"  # the old refresh token is spent: the new one is kept
    assert held.access(NOW + timedelta(minutes=30), openai.transport)["access"] == "access-2"
    assert [path for path, _ in openai.calls] == ["/oauth/token"]


def test_runs_starting_together_refresh_once(openai, tmp_path):
    first = Held(str(tmp_path / "t.db"))
    first.put(a_login(expires_in=timedelta(minutes=1)))
    got = []

    def run():
        h = Held.__new__(Held)  # each request has its own connection, as in the app
        h.conn, h.fernet = db.connect(str(tmp_path / "t.db")), first.fernet
        with closing(h.conn):
            got.append(h.access(NOW + timedelta(minutes=30), openai.transport)["access"])

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == ["access-2"] * 4 and len(openai.calls) == 1
    first.conn.close()


def test_a_login_used_elsewhere_missing_or_unreadable_answers_409(openai, held):
    with pytest.raises(ApiError) as missing:
        held.access(NOW, openai.transport)
    assert (missing.value.status, missing.value.code) == (409, "subscription_missing")
    openai.valid = set()  # someone else refreshed it first: the token we hold is spent
    held.put(a_login(expires_in=timedelta(0)))
    with pytest.raises(ApiError) as gone:
        held.access(NOW, openai.transport)
    assert (gone.value.status, gone.value.code) == (409, "subscription_expired")
    assert gone.value.message.endswith("; install.sh --agents, from a release, or scripts/openai-login.sh, in a checkout, signs in again")
    held.fernet = Fernet(Fernet.generate_key())  # LOAM_TOTP_KEY replaced since
    with pytest.raises(ApiError, match="can't read the ChatGPT login"):
        held.access(NOW, openai.transport)


def test_a_refresh_without_a_new_refresh_token_keeps_the_old_one_and_short_tokens_are_refused(held):
    answers = iter([{"access_token": "access-2", "expires_in": 864000}, {"access_token": "access-3", "refresh_token": "refresh-3", "expires_in": 60}])
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=next(answers)))
    held.put(a_login(expires_in=timedelta(0)))
    assert held.access(NOW, transport)["access"] == "access-2"
    assert held.login["refresh"] == "refresh-1"
    held.put(a_login(expires_in=timedelta(0), refresh="refresh-1"))
    with pytest.raises(ApiError) as short:  # a token that dies before the run ends would fail OpenCode half-way
        held.access(NOW + timedelta(minutes=30), transport)
    assert (short.value.status, short.value.code) == (503, "subscription_unavailable")
    assert held.login["refresh"] == "refresh-3"  # but the new login is kept
    with pytest.raises(ApiError, match="expire before a run"):  # and the next bundle doesn't spend another refresh
        held.access(NOW + timedelta(minutes=30), transport, now=NOW + timedelta(minutes=5))


# --- the models the account offers -----------------------------------------------------------------------------


def codex_model(slug: str, priority: int, visibility: str = "list") -> dict:  # the fields loam reads, among Codex's many
    return {"slug": slug, "display_name": slug.upper(), "visibility": visibility, "supported_in_api": True, "priority": priority}


class Codex(OpenAI):
    """auth.openai.com as above, and chatgpt.com/backend-api/codex/models as Codex CLI's model picker reads it."""

    def __init__(self, answer: httpx.Response | None = None):
        super().__init__()
        self.answer = answer or httpx.Response(200, json={"models": [
            codex_model("gpt-6-luna", 4), codex_model("codex-auto-review", 43, "hide"), codex_model("gpt-6.1-sol", 1),
            codex_model("gpt 6; rm -rf /", 2), codex_model("gpt-6-sol", 3)]})
        self.asked: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "chatgpt.com":
            return super().handle(request)
        self.asked.append(request)
        return self.answer


def test_the_models_are_the_ones_codex_lists_for_the_account_its_default_first(held):
    held.put(a_login())
    codex = Codex()
    assert chatgpt.models(held.conn, held.fernet, codex.transport, clock=lambda: NOW) == ["gpt-6.1-sol", "gpt-6-sol", "gpt-6-luna"]
    asked = codex.asked[0]  # hidden ones, and an id that isn't one, are left out
    assert (str(asked.url), asked.method) == ("https://chatgpt.com/backend-api/codex/models?client_version=0.163.0", "GET")
    assert (asked.headers["authorization"], asked.headers["chatgpt-account-id"], asked.headers["originator"]) == \
        ("Bearer access-1", "acct-9", "opencode")
    assert codex.calls == []  # the access token was still good: nothing refreshed


def test_listing_the_models_refreshes_a_login_about_to_expire_first(held):
    held.put(a_login(expires_in=timedelta(minutes=5)))
    codex = Codex()
    assert chatgpt.models(held.conn, held.fernet, codex.transport, clock=lambda: NOW)[0] == "gpt-6.1-sol"
    assert [path for path, _ in codex.calls] == ["/oauth/token"] and codex.asked[0].headers["authorization"] == "Bearer access-2"
    assert held.login["refresh"] == "refresh-2"


@pytest.mark.parametrize("answer, status, code", [
    (httpx.Response(401, json={"detail": "Could not parse your authentication token."}), 409, "subscription_expired"),
    (httpx.Response(403, text="<html>Just a moment...</html>"), 503, "subscription_unavailable"),  # Cloudflare's, not the login's
    (httpx.Response(200, json={"data": []}), 503, "subscription_unavailable"),
    (httpx.Response(200, json={"models": [codex_model("gpt-6-sol", 1, "hide")]}), 409, "subscription_no_models"),
])
def test_a_model_list_codex_wont_give_says_why(held, answer, status, code):
    held.put(a_login())
    with pytest.raises(ApiError) as refused:
        chatgpt.models(held.conn, held.fernet, Codex(answer).transport, clock=lambda: NOW)
    assert (refused.value.status, refused.value.code) == (status, code)


def test_loam_openai_models_prints_one_per_line(monkeypatch, settings, capsys):
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_TOTP_KEY", settings.totp_key)
    assert cli.main(["openai-models"]) == 1
    assert ("loam holds no ChatGPT login; install.sh --agents, from a release, or scripts/openai-login.sh, in a checkout, signs"
            " in") in capsys.readouterr().err
    with closing(db.connect(settings.db_path)) as conn:
        chatgpt._save(conn, auth.fernet(settings), a_login(expires_in=timedelta(days=365 * 20)))
    listing, codex = chatgpt.models, Codex()
    monkeypatch.setattr(chatgpt, "models", lambda conn, fernet: listing(conn, fernet, codex.transport))
    assert cli.main(["openai-models"]) == 0
    out = capsys.readouterr().out
    assert out == "gpt-6.1-sol\ngpt-6-sol\ngpt-6-luna\n" and "access-1" not in out


# --- the bundle -----------------------------------------------------------------------------------------------


def definition(**changes) -> dict:
    return {"name": "assistant", "description": "Plans my week", "soul_md": "---\nname: assistant\n---\nYou are Assistant.", "model": "gpt-6-luna",
            "builtin_tools_json": "[]"} | changes


@pytest.mark.parametrize("tools, allowed", [
    ([], {}),
    (["read", "bash"], {"bash": "allow", "read": "allow", "list": "allow"}),
    (["edit"], {}),  # Edit and Write are one permission in OpenCode: one alone isn't enough
    (["edit", "write", "webfetch"], {"webfetch": "allow", "edit": "allow"}),
])
def test_the_opencode_config_allows_exactly_the_agents_tools(tools, allowed):
    rendered = bundle.opencode(definition(builtin_tools_json=json.dumps(tools)), "Do your work")
    config = json.loads(rendered["files"]["opencode.json"])
    agent = config["agent"]["loam"]
    assert agent["permission"] == {"*": "deny"} | allowed | {"loam_*": "allow"} and list(agent["permission"])[0] == "*"  # the last match wins
    assert config["permission"] == {"*": "deny"} and config["enabled_providers"] == ["openai"] and list(config["mcp"]) == ["loam"]
    assert (config["share"], config["autoupdate"], config["default_agent"]) == ("disabled", False, "loam")
    assert agent["prompt"] == "{file:./system-prompt.md}" and rendered["files"]["system-prompt.md"].startswith("You are Assistant.\n\n# loam API")


@pytest.mark.parametrize("model, used", [("gpt-6-luna", "openai/gpt-6-luna"), ("openai/gpt-6-luna", "openai/gpt-6-luna")])
def test_the_opencode_command(model, used):
    rendered = bundle.opencode(definition(model=model), "Do your work")
    assert rendered["command"] == ["opencode", "run", "Do your work", "--agent", "loam", "--model", used, "--title", "loam run", "--format", "json",
                                   "--print-logs", "--log-level", "ERROR"]  # its errors on stderr: the runner reports the one that failed it
    assert json.loads(rendered["files"]["opencode.json"])["agent"]["loam"]["model"] == used


def test_opencode_skills_are_allowed_by_name_and_their_instruction_files_are_renamed():
    """`skill` after "*": deny, with only the run's skills allowed (customize-opencode stays denied); none: no
    `skill` key. A file OpenCode would read as instructions, anywhere in a skill, gets `.txt`, and a name taken by then
    another `.txt` (bundle.INSTRUCTION_FILES); Claude Code gets the files as they are (it excludes them by setting)."""
    rendered = bundle.opencode(definition(builtin_tools_json='["read"]'), "Do your work", ["plain-words", "loam-check"])
    permission = json.loads(rendered["files"]["opencode.json"])["agent"]["loam"]["permission"]
    assert permission == {"*": "deny", "read": "allow", "list": "allow", "loam_*": "allow",
                          "skill": {"*": "deny", "plain-words": "allow", "loam-check": "allow"}}
    assert rendered["skills_dir"] == ".opencode/skills"
    assert "skill" not in json.loads(bundle.opencode(definition(), "Do your work")["files"]["opencode.json"])["agent"]["loam"]["permission"]
    files = [{"path": p, "size": 1, "sha256": "0" * 64} for p in
             ("SKILL.md", "AGENTS.md", "AGENTS.md.txt", "node_modules/x/CLAUDE.md", "docs/CONTEXT.md", "docs/agents.md", "README.md")]
    assert [f["path"] for f in bundle.delivered("opencode", files)] == [
        "SKILL.md", "AGENTS.md.txt.txt", "AGENTS.md.txt", "node_modules/x/CLAUDE.md.txt", "docs/CONTEXT.md.txt", "docs/agents.md", "README.md"]
    assert bundle.delivered("claude-code", files) == files
    folder = [{"path": p, "size": 1, "sha256": "0" * 64} for p in ("AGENTS.md", "AGENTS.md.txt/x.md")]  # a folder takes the name too
    assert [f["path"] for f in bundle.delivered("opencode", folder)] == ["AGENTS.md.txt.txt", "AGENTS.md.txt/x.md"]


def test_an_opencode_agent_without_a_model_gets_no_guessed_one():
    with pytest.raises(ApiError) as missing:  # one saved before a model was required: its run fails, saying why
        bundle.opencode(definition(model=""), "Do your work")
    assert (missing.value.status, missing.value.code) == (409, "model_missing") and "scripts/openai-models.sh" in missing.value.message


def bearer(app, token: str) -> TestClient:
    return TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {token}"})


def test_an_opencode_agent_runs_with_its_bundle_and_the_orchestrator_learns_its_runtime(app, owner, monkeypatch):
    login = a_login(expires_in=timedelta(days=365 * 20))
    with closing(db.connect(app.state.settings.db_path)) as conn:
        chatgpt._save(conn, auth.fernet(app.state.settings), login)
    made = owner.post(AGENTS, json={"name": "gpt", "scopes": ["read"], "runtime": "opencode", "model": "gpt-5.5", "builtin_tools": ["read"]})
    assert made.status_code == 201, made.text
    agent = made.json()
    orchestrator = bearer(app, owner.post("/ui/api/orchestrator/tokens").json()["token"])
    assert owner.post(f"{AGENTS}/{agent['id']}/run-now").status_code == 200
    assert orchestrator.get(f"{API}/runs/due").json()["due"] == [{"agent_id": agent["id"], "name": "gpt", "trigger": "manual", "runtime": "opencode"}]
    run = orchestrator.post(f"{API}/agents/{agent['id']}/runs").json()
    assert run["runtime"] == "opencode"
    got = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert got.status_code == 200, got.text
    b = got.json()
    assert b["runtime"] == "opencode" and b["command"][:2] == ["opencode", "run"] and sorted(b["files"]) == ["opencode.json", "system-prompt.md"]
    assert handed(b["secrets"]) == {"type": "oauth", "refresh": "", "access": "access-1", "expires": login["expires"], "accountId": "acct-9"}
    assert "refresh-1" not in got.text  # the refresh token never leaves loam
    end = orchestrator.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok", "summary": "token access-1 leaked"})
    assert end.json()["summary"] == "token [redacted] leaked"




@pytest.mark.parametrize("runtime, model, ok", [
    ("opencode", "", False), ("opencode", "gpt-6-luna", True), ("opencode", "openai/gpt-6.1-sol", True), ("opencode", "o3", False),
    ("opencode", "gpt-6.1-terra", False), ("opencode", "openai/gpt-6.1-terra", False),  # offered to Codex, unknown to OpenCode 1.19.3
    ("opencode", "claude-opus-5-5", False), ("opencode", "anthropic/claude-opus-5-5", False),
    ("claude-code", "haiku", True), ("claude-code", "claude-opus-5-5", True), ("claude-code", "gpt-5.5", False),
    ("claude-code", "openai/gpt-5.5", False),
])
def test_each_runtime_takes_only_its_own_models(owner, runtime, model, ok):
    made = owner.post(AGENTS, json={"name": "a", "scopes": ["read"], "runtime": runtime, "model": model})
    assert (made.status_code == 201) is ok, made.text


def test_the_agent_page_lists_the_accounts_models_its_runtime_can_run_for_your_session_only(app, owner, mint, monkeypatch):
    """The account's models in its order; for OpenCode only those it knows, so the first is the one runner-check.sh picks."""
    asked = []
    monkeypatch.setattr(chatgpt, "models", lambda conn, fernet: asked.append(1) or ["gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-luna"])
    r = owner.get("/ui/api/openai/models?runtime=codex")
    assert (r.status_code, r.json(), asked) == (200, {"models": ["gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-luna"]}, [1])
    assert owner.get("/ui/api/openai/models?runtime=opencode").json() == {"models": ["gpt-6.1-sol", "gpt-6-luna"]}
    assert owner.get("/ui/api/openai/models").status_code == 422  # every caller says which runtime
    assert owner.get("/ui/api/openai/models?runtime=claude-code").status_code == 422
    agent = bearer(app, mint("assistant")["token"])
    assert agent.get(f"{API}/openai/models?runtime=opencode").status_code == 404  # no token reaches it
    monkeypatch.setattr(chatgpt, "models", lambda conn, fernet: ["gpt-6.1-terra", "gpt-9"])
    none = owner.get("/ui/api/openai/models?runtime=opencode")
    assert none.status_code == 409 and none.json()["error"]["code"] == "subscription_no_models"
    assert "newer OpenCode" in none.json()["error"]["message"]
    monkeypatch.setattr(chatgpt, "models", lambda conn, fernet: (_ for _ in ()).throw(chatgpt._expired()))
    gone = owner.get("/ui/api/openai/models?runtime=opencode")
    assert gone.status_code == 409 and gone.json()["error"]["code"] == "subscription_expired"


def test_an_opencode_agent_on_a_model_it_cant_run_is_refused_naming_the_ones_it_can(owner):
    made = owner.post(AGENTS, json={"name": "a", "scopes": ["read"], "runtime": "opencode", "model": "gpt-6.1-terra"})
    assert made.status_code == 422
    said = made.json()["error"]["message"]
    assert said.startswith("OpenCode in loam's agent runner can't run gpt-6.1-terra: pick a model from the list.")
    assert all(m in said for m in chatgpt.OPENCODE_MODELS)
    assert owner.post(AGENTS, json={"name": "b", "scopes": ["read"], "runtime": "codex", "model": "gpt-6.1-terra"}).status_code == 201


def test_the_reach_check_asks_with_a_runs_token_and_looks_only_at_statuses(held):
    held.put(a_login())
    seen = []

    def chatgpt_com(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.headers["authorization"], request.headers.get("chatgpt-account-id")))
        if request.url.path.endswith("/codex/models"):
            return httpx.Response(200, json={"models": []})
        return httpx.Response(401 if request.url.path == "/backend-api/conversations" else 403, text="private: Q4 numbers")

    found = chatgpt.reach(held.conn, held.fernet, httpx.MockTransport(chatgpt_com), clock=lambda: NOW)
    assert found == [("Codex's model list (it must work)", 200), ("your conversation history", 401), ("your shared links", 403),
                     ("your account profile", 403)]
    assert {(m, a, acct) for m, _, a, acct in seen} == {("GET", "Bearer access-1", "acct-9")}  # GET only, as a run presents itself
    assert [p for _, p, _, _ in seen] == ["/backend-api/codex/models", "/backend-api/conversations", "/backend-api/shared_conversations", "/backend-api/me"]
    down = chatgpt.reach(held.conn, held.fernet, httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x"))), clock=lambda: NOW)
    assert [s for _, s in down] == [None] * 4
