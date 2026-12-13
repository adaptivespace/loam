"""api.anthropic.com's model list, as loam reaches it to check an API key (loam.providers): GET /v1/models answers the
models for a key in `valid`, 401 for any other, and `status` instead while one is set (529: overloaded). Every request
is recorded in `asked` as (host, path, key, anthropic-version). Its refusals carry the key they refused, as a careless
API might: loam must never pass a provider's body on. Shared by the pytest suite and e2e's server."""

import httpx

KEY = "sk-ant-api03-FAKE-test-only-not-a-real-key-Q7"  # no real key is this
MODELS = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5"]


class Anthropic:
    def __init__(self):
        self.valid = {KEY}
        self.models = list(MODELS)
        self.status: int | None = None
        self.asked: list[tuple] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        key = request.headers.get("x-api-key")
        self.asked.append((request.url.host, request.url.path, key, request.headers.get("anthropic-version")))
        if self.status:
            return httpx.Response(self.status, json={"type": "error", "error": {"type": "overloaded_error", "message": f"busy for {key}"}})
        if key not in self.valid:
            return httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": f"invalid x-api-key {key}"}})
        if request.url.path != "/v1/models":
            return httpx.Response(404, json={"type": "error", "error": {"type": "not_found_error", "message": "Not found"}})
        data = [{"type": "model", "id": m, "display_name": m, "created_at": "2026-12-01T00:00:00Z"} for m in [*self.models, "not-a-claude-model"]]
        return httpx.Response(200, json={"data": data, "has_more": False, "first_id": data[0]["id"], "last_id": data[-1]["id"]})
