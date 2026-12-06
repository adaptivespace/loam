"""The `mattermost` connector: a Mattermost account's channels and direct messages, as a channel on the gateway
(ADR 0009). It only translates: who may read or send, and a message's label, are the core's.

**Reading never changes anything**. A token can post, so read-only is enforced here in code, as IMAP's guard
does: every request goes through `allowed`, which refuses anything outside an allowlist of calls before it's sent
(`WriteRefused`). Reading (discover, pull, fetch_body, check, names) may only GET; only `send`, which the gateway alone
calls after its policy, may POST, and only to open a direct channel and to create a post. Never an edit, a delete, a
reaction or a read mark. So read-only is loam's alone (`read_only_by = "loam"`; the account page says so), and a
`yours` account, your own token, never reaches send at all (its ceiling).

**Sources** are the channels the token's user is in, in every team, and its direct and group messages. Only direct
messages are synced until you tick more (`SourceInfo.visible`), as a mailbox's inbox is.

**Sync is a delta**: `GET /channels/{id}/posts?since=<ms>` lists the posts created, edited or deleted after
the cursor, the newest `update_at` seen. A post is a message (core.Inbound): its id is the key, `conversation` its
thread's root, `to` where it was posted (the channel; in a direct message the person on the other end), the server's
`user_id` the sender, proven (core.Sender.verified: the server says who wrote it). An edit stores it again, a deleted
one (`delete_at`) is gone. The first sync reads FIRST_DAYS back, and is history (the core's rule). System posts (joins,
header changes) aren't messages.

**Sending** (core.Channel.send, called by loam.gateway after its policy) posts `body` (no subject, no HTML) to one
recipient: a channel id, or a user id, whose direct channel with the account's user is opened first. `in_reply_to`, a
post in that same channel, puts it in that post's thread. So a reply stays in its conversation.

**Rate limits**: a 429 waits as long as Mattermost says (Retry-After, else X-RateLimit-Reset): RetryableError with
`retry_after`, which the engine's backoff honours. **The token** (`token`: a bot's or a personal access token) is a
SecretStore reference, resolved per request into the Authorization header; errors name only the host.
"""

import ipaddress
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, field_validator

from loam.integrations import core
from loam.integrations.core import ConfigError, RetryableError, host_of
from loam.secrets import SecretError, scrub

FIRST_DAYS = 30  # a channel's first sync reads this far back: what loam keeps of messages anyway (gateway.MESSAGES_KEEP)
TITLE = 200  # characters of a post's first line kept as its title
SINCE_LIMIT = 1000  # posts Mattermost answers `since` with at most (SqlPostStore.GetPostsSince); more are lost
ID = re.compile(r"[a-z0-9]{26}")  # Mattermost's ids: users, channels, teams and posts alike (always fullmatch)
USERNAME = re.compile(r"[a-z][a-z0-9._-]{0,63}")  # as Mattermost allows them (always fullmatch)
# A post whose props say someone other than its user_id chose its text: an incoming webhook, a bot or plugin acting for
# that user, or a name shown instead of theirs. The user_id isn't proof then: the post is never `owner`.
PROXIED = (("from_webhook", "a webhook"), ("from_bot", "a bot"), ("from_plugin", "a plugin"), ("from_oauth_app", "an app"),
           ("ai_generated_by", "an AI"), ("override_username", "another name"))  # model/post.go's; AI-written: fail safe


class MattermostConfig(BaseModel):
    """Where the server is. The token goes there, so it's https, or http to this machine only (tests)."""

    model_config = ConfigDict(extra="forbid")
    url: str

    @field_validator("url")
    @classmethod
    def _where(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        local = False
        try:
            local = parts.hostname == "localhost" or ipaddress.ip_address(parts.hostname or "").is_loopback
        except ValueError:
            pass
        if parts.path or "?" in value or "#" in value or parts.username or not parts.hostname or \
                not (parts.scheme == "https" or (parts.scheme == "http" and local)):
            raise ValueError("use https://host, e.g. https://most.example.org: the token is sent there")
        return value


# --- read-only by construction ----------------------------------------------------------------------------------------


class WriteRefused(RuntimeError):
    """A call outside the allowlist reached the guard: a bug in loam, never sent. Not an IntegrationError, so the
    engine logs it loudly with its traceback."""


def _calls(*patterns: str) -> tuple[tuple[str, re.Pattern], ...]:
    return tuple((p.split()[0], re.compile(p.split()[1].replace("{id}", ID.pattern).replace("{name}", USERNAME.pattern))) for p in patterns)


READS = _calls("GET /api/v4/system/ping", "GET /api/v4/users/me", "GET /api/v4/users/me/teams", "GET /api/v4/users/me/teams/{id}/channels",
               "GET /api/v4/users/{id}", "GET /api/v4/users/username/{name}", "GET /api/v4/channels/{id}", "GET /api/v4/channels/{id}/posts",
               "GET /api/v4/posts/{id}")
SENDS = _calls("POST /api/v4/channels/direct", "POST /api/v4/posts")


def allowed(method: str, path: str, sending: bool = False) -> None:
    """Raise WriteRefused unless the call is on the allowlist: reads always, the two a send needs only while sending.
    The one place that decides it."""
    for m, pattern in READS + (SENDS if sending else ()):
        if method == m and pattern.fullmatch(path):
            return
    raise WriteRefused(f"Mattermost {method} {path} isn't {'a call a send makes' if sending else 'a read'}: refused")


class Api:
    """The server's REST API v4, through the contract's HttpClient and the guard. `sending`: send's own instance, the
    only one that may POST."""

    def __init__(self, ctx: core.Ctx, sending: bool = False):
        self.ctx, self.sending = ctx, sending
        self.base = ctx.config.url
        self.host = host_of(self.base)
        self._me: dict | None = None

    def call(self, method: str, path: str, params: dict | None = None, body=None) -> httpx.Response:
        allowed(method, path, self.sending)
        headers = {"Authorization": f"Bearer {self.ctx.secrets.get('token')}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        res = self.ctx.http.request(method, f"{self.base}{path}" + (f"?{urlencode(params)}" if params else ""), headers=headers,
                                    content=json.dumps(body) if body is not None else None, own=(429,), redirects=False)
        if res.status_code == 429:
            wait = core.wait_s(core.retry_after(res.headers.get("retry-after")) or _seconds(res.headers.get("x-ratelimit-reset")))
            raise RetryableError(f"{self.host}: rate limited (HTTP 429)" + (f"; try again in {wait:.0f} s" if wait else ""), wait)
        return res

    def json(self, method: str, path: str, params: dict | None = None, body=None, *, missing: bool = False):
        """The answer's JSON; with `missing`, None for a 404 (a post or channel that's gone)."""
        res = self.call(method, path, params, body)
        if missing and res.status_code == 404:
            return None
        if res.status_code >= 400:
            what = f"{method} {path.split('/')[3]}"  # the kind of call, never an id: "POST posts"
            raise (ConfigError if self.sending else RetryableError)(f"{self.host}: {what} refused (HTTP {res.status_code})")
        try:
            return res.json()
        except ValueError:
            raise RetryableError(f"{self.host}: an answer loam can't read (HTTP {res.status_code})") from None

    def me(self) -> dict:
        if self._me is None:
            self._me = _dict(self.json("GET", "/api/v4/users/me"), self.host)
        return self._me

    def user(self, user_id: str) -> dict | None:
        return self.json("GET", f"/api/v4/users/{user_id}", missing=True) if ID.fullmatch(user_id) else None

    def channels(self) -> list[dict]:
        """Every channel the user is in, each once: per team, with the direct and group messages each team lists too."""
        found: dict[str, dict] = {}
        for team in self.json("GET", "/api/v4/users/me/teams") or []:
            if not isinstance(team, dict) or not ID.fullmatch(str(team.get("id"))):
                continue
            for c in self.json("GET", f"/api/v4/users/me/teams/{team['id']}/channels") or []:
                if isinstance(c, dict) and ID.fullmatch(str(c.get("id"))) and c["id"] not in found:
                    found[c["id"]] = c | {"team": team.get("display_name") or team.get("name") or ""}
        return list(found.values())


def _dict(value, host: str) -> dict:
    if not isinstance(value, dict) or not ID.fullmatch(str(value.get("id"))):
        raise RetryableError(f"{host}: an answer loam can't read")
    return value


def _seconds(value: str | None) -> float | None:
    """X-RateLimit-Reset: the seconds until the limit resets, as Mattermost sends it (core.wait_s caps it)."""
    try:
        return max(float(value), 0.0) if value else None
    except ValueError:
        return None


def _other(channel: dict, me: str) -> str:
    """The person on the other end of a direct channel, whose name is both users' ids: "<a>__<b>"."""
    a, _, b = str(channel.get("name") or "").partition("__")
    return b if a == me else a


def _when(ms) -> datetime:
    return datetime.fromtimestamp(int(ms) / 1000, UTC)


def sender(post: dict) -> core.Sender:
    """The server says who a post's user is; that's proof of its author unless its props say someone else wrote it."""
    props = post.get("props") if isinstance(post.get("props"), dict) else {}
    by = next((who for key, who in PROXIED if props.get(key) not in (None, "", False, "false")), None)
    return core.Sender(str(post.get("user_id") or ""), by is None, f"posted by {by}, not its user" if by else "user_id from the server")


def inbound(post: dict, to: str, url: str, direct: bool) -> core.Item:
    """What loam keeps of one post (core.Inbound, cut to size there), with its permalink."""
    text = str(post.get("message") or "")
    first = next((line.strip() for line in (core.own_text(text) or text).splitlines() if line.strip()), "")
    root = post.get("root_id") or None
    item = core.Inbound(post["id"], sender(post), _when(post.get("create_at") or 0),
                        to=(to,), subject=first[:TITLE], message_id=post["id"], in_reply_to=root, conversation=root or post["id"],
                        text=text, direct=direct).item()
    return core.Item(item.remote_key, item.title, starts_at=item.starts_at, url=f"{url}/_redirect/pl/{post['id']}", data=item.data)


# --- the connector ----------------------------------------------------------------------------------------------------


class Mattermost:
    name = "mattermost"
    capabilities = frozenset({"read"})  # sends go through the gateway (core.Channel.send), never write()
    item_type = "message"
    sync_mode = "delta"
    Config = MattermostConfig
    secret_fields = ("token",)
    channel = "mattermost"
    read_only_by = "loam"  # a token can post: only loam keeps it read-only
    interval_s = 60  # a chat is answered within minutes, not a quarter of an hour (gateway.create_account)
    unique_ids = True  # a post id is the server's, the same through every account: a wake is once per post (inbound._wake)

    @staticmethod
    def check_address(text: str) -> str | None:
        """Why this isn't an address on Mattermost (a user or channel id), or None (gateway.add_recipient)."""
        return None if ID.fullmatch(text) else "On Mattermost an address is a user id (yours: only that) or a channel id: 26 letters and digits"

    def check_yours(self, ctx: core.Ctx, address: str, theirs: bool) -> str | None:
        """Why `address` can't be one of your own, asked of this account (gateway.add_recipient): it must be a user's id,
        never a channel's (a restricted agent may send to yours), and, on an account that isn't yours (`theirs`), not
        the account's own user, and never a bot's (its bot is never you, nor is any other)."""
        api = Api(ctx)
        if theirs and address == api.me()["id"]:
            return f"That's the account's own user, @{api.me().get('username')}, not you: your address is your own user id"
        user = api.user(address)
        if user is None:
            return "On Mattermost your address is your own user id, and Mattermost has no user with that id (a channel's id isn't you)"
        if isinstance(user, dict) and user.get("is_bot"):
            return f"That's a bot, @{user.get('username')}, not you: your address is your own user id"
        return None

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        api = Api(ctx)
        me = api.me()["id"]
        out = []
        for c in api.channels():
            kind = c.get("type")
            if kind == "D":
                user = api.user(_other(c, me)) or {}
                name = f"Direct: @{user.get('username') or 'someone'}"
            elif kind == "G":
                name = f"Group: {c.get('display_name') or c.get('name')}"
            else:
                name = f"{c['team']} › {c.get('display_name') or c.get('name')}" if c["team"] else str(c.get("display_name") or c.get("name"))
            # Only direct messages are synced until you pick channels: they're what's written to the account itself.
            out.append(core.SourceInfo(c["id"], name, visible=kind == "D"))
        return sorted(out, key=lambda s: (not s.visible, s.name.casefold()))

    def check(self, ctx: core.Ctx) -> list[tuple[bool, str]]:
        """For Test and `loam integration check`: structural results only, never a message."""
        try:
            api = Api(ctx)
            api.json("GET", "/api/v4/system/ping")
            count = len(api.channels())
            return [(True, f"ping ok, user @{api.me().get('username')}, {count} channel{'s' if count != 1 else ''}")]
        except Exception as exc:
            return [(False, f"Mattermost: {_safe(exc)}")]

    def pull(self, ctx: core.Ctx, source: core.SourceState, window: core.Window) -> core.PullResult:
        api = Api(ctx)
        since = int(source.cursor) if (source.cursor or "").isdigit() else int((ctx.now - timedelta(days=FIRST_DAYS)).timestamp() * 1000)
        found = api.json("GET", f"/api/v4/channels/{source.remote_id}/posts", {"since": since}) or {}
        listed = [p for p in (found.get("posts") or {}).values() if isinstance(p, dict) and ID.fullmatch(str(p.get("id")))] if isinstance(found, dict) else []
        if len(listed) >= SINCE_LIMIT:
            ctx.warn(f"{source.remote_id}: Mattermost answered {len(listed)} changed posts, its most at once: older changes may be missed")
        # `since` also lists a thread's root whose update_at a new reply (or a reaction, a pin) moved on: only a post
        # made, edited or deleted after the cursor is new, or a months-old root would arrive as new.
        posts = [p for p in listed if max(int(p.get(k) or 0) for k in ("create_at", "edit_at", "delete_at")) > since]
        newest = str(max([since] + [int(p.get("update_at") or 0) for p in listed])) if listed else source.cursor
        if not posts:
            return core.PullResult(cursor=newest)
        channel = _dict(api.json("GET", f"/api/v4/channels/{source.remote_id}"), api.host)
        direct = channel.get("type") == "D"
        to = _other(channel, api.me()["id"]) if direct else source.remote_id
        items, deleted = [], []
        for p in sorted(posts, key=lambda p: (p.get("create_at") or 0, p["id"])):
            if p.get("delete_at"):
                deleted.append(p["id"])
            elif not str(p.get("type") or "").startswith("system_"):
                items.append(inbound(p, to, api.base, direct))
        return core.PullResult(items=items, deleted_keys=deleted, cursor=newest)

    def fetch_body(self, ctx: core.Ctx, source: core.SourceState, remote_key: str) -> str | None:
        if not ID.fullmatch(remote_key):
            return None
        post = Api(ctx).json("GET", f"/api/v4/posts/{remote_key}", missing=True)
        if not isinstance(post, dict) or post.get("delete_at") or post.get("channel_id") != source.remote_id:
            return None
        return str(post.get("message") or "")

    def names(self, ctx: core.Ctx, addresses: list[str]) -> dict[str, str]:
        """Who these user ids are, "@username", for your page: those Mattermost knows."""
        api, out = Api(ctx), {}
        for a in addresses:
            user = api.user(a)
            if isinstance(user, dict) and user.get("username"):
                out[a] = f"@{user['username']}"
        return out

    def user_id(self, ctx: core.Ctx, username: str) -> str | None:
        """The id of the user with this username (scripts/mattermost-account.sh: you), or None."""
        name = username.strip().lstrip("@").lower()
        if not USERNAME.fullmatch(name):
            return None
        user = Api(ctx).json("GET", f"/api/v4/users/username/{name}", missing=True)
        return user["id"] if isinstance(user, dict) and ID.fullmatch(str(user.get("id"))) else None

    def send(self, ctx: core.Ctx, message: core.Message) -> core.Sent:
        """One post, as the gateway decided it may go: `body` only, to one channel or person, in a thread when it answers."""
        if len(message.to) != 1:
            raise ConfigError("on Mattermost a message goes to one channel or one person: send one each")
        target = message.to[0]
        if not ID.fullmatch(target):
            raise ConfigError(f"{target!r} isn't a Mattermost user or channel id (26 letters and digits)")
        api = Api(ctx, sending=True)
        if api.user(target) is not None:  # a person: your direct channel with them, opened if it's new
            channel = _dict(api.json("POST", "/api/v4/channels/direct", body=[api.me()["id"], target]), api.host)["id"]
        else:
            channel = target
        post = {"channel_id": channel, "message": message.body}
        if message.in_reply_to:
            parent = api.json("GET", f"/api/v4/posts/{message.in_reply_to}", missing=True) if ID.fullmatch(message.in_reply_to) else None
            if not isinstance(parent, dict) or parent.get("channel_id") != channel:
                raise ConfigError("in_reply_to takes the message_id of a post in the conversation it goes to")
            post["root_id"] = parent.get("root_id") or parent["id"]
        return core.Sent(_dict(api.json("POST", "/api/v4/posts", body=post), api.host)["id"])


def _safe(exc: BaseException) -> str:
    """Our own messages carry no secret, and scrub removes any anyway; anything else shows only its kind."""
    return scrub(str(exc)) if isinstance(exc, (core.IntegrationError, SecretError)) else type(exc).__name__
