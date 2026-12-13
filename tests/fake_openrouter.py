"""openrouter.ai as loam reaches it (loam.providers): GET /api/v1/key answers a key in `keys` with its credit (its limit,
None for none, what's left and what it used, and whether it's a management key), and 401 for any other; GET
/api/v1/models is public, OpenRouter's list (MODELS), whatever the key; `status` answers instead of either while it's
set. Every request is recorded in `asked` as (host, path, its Authorization). Its key answer's label is the whole key,
and its refusals carry the key, as a careless API might: loam must pass neither on. Shared by the pytest suite and e2e's
server."""

import httpx

KEY = "sk-or-v1-FAKE-test-only-not-a-real-key-" + "0" * 25  # no real key is this
# OpenRouter's list, newest first: what can call tools, its aliases and variants among them, and what loam leaves out
MODELS = [{"id": "anthropic/claude-haiku-4.5", "supported_parameters": ["max_tokens", "tool_choice", "tools"]},
          {"id": "acme/text-only", "supported_parameters": ["max_tokens"]},  # can't call tools: an agent couldn't reach loam
          {"id": "~anthropic/claude-haiku-latest", "supported_parameters": ["tools"]},
          {"id": "acme/model --and-more", "supported_parameters": ["tools"]},  # not an id an agent's Model takes
          {"id": "google/gemini-3.5-flash:free", "supported_parameters": ["temperature", "tools"]}]
LISTED = ["anthropic/claude-haiku-4.5", "~anthropic/claude-haiku-latest", "google/gemini-3.5-flash:free"]


class OpenRouter:
    def __init__(self):
        self.keys = {KEY: {"limit": 10.0, "left": 6.9, "used": 3.1}}
        self.status: int | None = None
        self.asked: list[tuple] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        given = request.headers.get("authorization")
        self.asked.append((request.url.host, request.url.path, given))
        if self.status:
            return httpx.Response(self.status, json={"error": {"code": self.status, "message": f"busy for {given}"}})
        if request.url.path == "/api/v1/models":
            return httpx.Response(200, json={"data": MODELS})
        if request.url.path != "/api/v1/key":
            return httpx.Response(404, json={"error": {"code": 404, "message": "Not found"}})
        key = (given or "").removeprefix("Bearer ")
        if key not in self.keys:
            return httpx.Response(401, json={"error": {"code": 401, "message": f"No cookie auth credentials found for {key}"}})
        k = self.keys[key]
        return httpx.Response(200, json={"data": {
            "label": key, "limit": k["limit"], "limit_remaining": k["left"], "limit_reset": None, "usage": k["used"], "usage_daily": 0,
            "is_free_tier": False, "is_management_key": k.get("management", False)}})
