"""auth.openai.com as loam.chatgpt reads it (`OpenAI`): device codes, the code exchange and refreshes, each refresh
token working once; and with `Codex`, chatgpt.com/backend-api/codex/models as Codex CLI's model picker reads it. Read
from OpenCode 1.19.3's and Codex CLI's sources (loam.chatgpt); nothing here was seen live. The tokens are invented.

Switches: `prefix` starts every id, code and token it makes (a test's own, to look for later); `pending` is how many
times the device token answers 403 (not entered yet) before the code is; `refuse_start` refuses to start a device
sign-in, as OpenAI does for an account without device code sign-in; `valid` holds the refresh tokens that still work;
`calls` lists what was asked."""

import base64
import json
from urllib.parse import parse_qs

import httpx


def jwt(claims: dict) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"e30.{part}.sig"


class OpenAI:
    """auth.openai.com: device codes, the code exchange and refreshes. Each refresh token works once, as OpenAI's do."""

    def __init__(self):
        self.prefix = ""
        self.refuse_start = False  # device code sign-in turned off for the account: the start is refused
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
            if self.refuse_start:
                return httpx.Response(403, json={"error": "device_code_disabled"})
            return httpx.Response(200, json={"device_auth_id": f"{self.prefix}dev-1", "user_code": "ABCD-1234", "interval": "1"})
        if request.url.path == "/api/accounts/deviceauth/token":
            if self.pending:
                self.pending -= 1
                return httpx.Response(403, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"authorization_code": f"{self.prefix}code-1", "code_verifier": f"{self.prefix}verifier-1"})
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
        self.valid.add(f"{self.prefix}refresh-{self.n}")
        return httpx.Response(200, json={"access_token": f"{self.prefix}access-{self.n}", "refresh_token": f"{self.prefix}refresh-{self.n}", "expires_in": 864000,
                                         "id_token": jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acct-9"}})})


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
