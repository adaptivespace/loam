"""A channel connector held in memory: the gateway core's tests run against it, so every real connector (email,
Mattermost) inherits them. It does what an adapter may do, translate, and nothing else: no policy, and no label.

`inbox` is what each resource holds, in arrival order; a pull returns what came after its cursor (the count it had
seen), as a delta kind does. `bodies` holds each message's full text by remote key (missing: gone at the provider)."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from loam.integrations import core

SECRET = "fake-token-0123456789"  # FAKE_TOKEN in the environment: the account's credential, by reference


class FakeChannel:
    name = "fake"
    capabilities = frozenset({"read"})
    item_type = "message"
    sync_mode = "delta"
    secret_fields = ("token",)
    channel = "fake"
    read_only_by = "loam"
    sent: ClassVar[list[core.Message]] = []  # what went out, in order
    fail: ClassVar[str | None] = None  # set: send and fetch_body raise with this, and the credential, in the message
    inbox: ClassVar[dict[str, list[core.Item]]] = {}  # resource remote id → its messages (Inbound.item()), oldest first
    bodies: ClassVar[dict[str, str]] = {}  # remote key → the full text
    fetched: ClassVar[list[tuple[str, str]]] = []  # (remote key, the credential it was fetched with)

    class Config(BaseModel):
        model_config = ConfigDict(extra="forbid")
        server: str = "fake.example"

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        return [core.SourceInfo("inbox", "Inbox"), core.SourceInfo("follow-up", "Follow-up")]

    def pull(self, ctx: core.Ctx, source: core.SourceState, window: core.Window) -> core.PullResult:
        ctx.secrets.get("token")
        held = FakeChannel.inbox.get(source.remote_id, [])
        seen = int(source.cursor or 0)
        return core.PullResult(items=held[seen:], cursor=str(len(held)))

    def fetch_body(self, ctx: core.Ctx, source: core.SourceState, remote_key: str) -> str | None:
        token = ctx.secrets.get("token")
        if FakeChannel.fail:
            raise core.RetryableError(f"{FakeChannel.fail} (token {token})")
        FakeChannel.fetched.append((remote_key, token))
        return FakeChannel.bodies.get(remote_key)

    def send(self, ctx: core.Ctx, message: core.Message) -> core.Sent:
        token = ctx.secrets.get("token")  # the account's own credential reaches the adapter, and nothing else does
        if FakeChannel.fail:
            raise core.RetryableError(f"{FakeChannel.fail} (token {token})")
        FakeChannel.sent.append(message)
        return core.Sent(f"fake-{len(FakeChannel.sent)}")
