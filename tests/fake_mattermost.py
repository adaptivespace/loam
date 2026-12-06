"""A fake Mattermost server (REST API v4) behind httpx.MockTransport, for the calls loam's connector makes and
the mattermost skill made before it: ping, users/me, a user by id or username, the user's teams and their channels
(with its direct and group messages in each team's list, as Mattermost lists them), a channel, posts since a time,
a post, a direct channel opened (the existing one if there is one), and a post created, in a thread if it names a
root. Every request is recorded (`requests`: method, path, query, the token it came with), so a test can prove what
was and wasn't asked. Switches rate-limit it (`limited`: that many next requests answer 429 with X-RateLimit-* and,
with `retry_after`, Retry-After), `refuse` makes it answer a POST with that status, and `redirect` answers every
request with a 302 to that address (what's asked there is in `elsewhere`).

As the real server does: a reply moves its thread's root's `update_at` on (SqlPostStore.SaveMultiple), so `since`
lists the root again, unchanged; `since` answers at most `since_limit` posts (1,000), the newest made first; a bot's
post carries `props.from_bot`, and a webhook's (`webhook()`) `props.from_webhook` with the user_id of whoever made
the webhook.

Ids are 26 lowercase letters and digits, as Mattermost's. Time is in milliseconds, from `clock`, which every change
moves on by one."""

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx

URL = "https://mattermost.test"
BOT_TOKEN = "assistantbottoken00000000a"  # Assistant's bot: an agent's own account
YOUR_TOKEN = "ownertoken00000000000000ab"  # your personal access token: a `yours` account


def ident(word: str) -> str:
    """A Mattermost id from a word: "assistant" → "assistant00000000000000000"."""
    return (word + "0" * 26)[:26]


ASSISTANT, OWNER, ANA = ident("assistant"), ident("owner"), ident("ana")
TEAM = ident("team")
TOWN, PRIVATE = ident("town"), ident("private")


class MattermostRemote:
    def __init__(self, now: datetime | None = None):
        self.clock = int((now or datetime.now(UTC)).timestamp() * 1000)
        self.users = {ASSISTANT: {"id": ASSISTANT, "username": "assistant", "is_bot": True}, OWNER: {"id": OWNER, "username": "owner"},
                      ANA: {"id": ANA, "username": "ana"}}
        self.tokens = {BOT_TOKEN: ASSISTANT, YOUR_TOKEN: OWNER}
        self.teams = {TEAM: {"id": TEAM, "name": "adaptive", "display_name": "Adaptive Space"}}
        self.team_members = {TEAM: {ASSISTANT, OWNER, ANA}}
        self.channels: dict[str, dict] = {}
        self.members: dict[str, set[str]] = {}
        self.posts: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict, str | None]] = []  # method, path, query, the token it came with
        self.created: list[str] = []  # the posts a POST made
        self.limited, self.retry_after, self.reset = 0, False, 30
        self.refuse: int | None = None
        self.redirect: str | None = None
        self.elsewhere: list[tuple[str, str]] = []  # (method, URL) of what reached a host other than the server's
        self.since_limit = 1000
        self._ids = 0
        self.channel(TOWN, "O", "town-square", "Town Square", {ASSISTANT, OWNER, ANA})
        self.channel(PRIVATE, "P", "leads", "Leads", {OWNER, ANA})
        self.transport = httpx.MockTransport(self.handle)

    # --- the server's state, as a test sets it up -------------------------------------------------------------------

    def tick(self) -> int:
        self.clock += 1
        return self.clock

    def new_id(self, prefix: str = "p") -> str:
        self._ids += 1
        return f"{prefix}{self._ids:0>25}"

    def channel(self, cid: str, kind: str, name: str, display: str, members: set[str], team: str = TEAM) -> dict:
        self.channels[cid] = {"id": cid, "type": kind, "name": name, "display_name": display, "team_id": team if kind in "OP" else ""}
        self.members[cid] = set(members)
        return self.channels[cid]

    def direct(self, a: str, b: str) -> dict:
        """The direct channel between two users, made if there isn't one (its name is both ids, sorted)."""
        name = "__".join(sorted((a, b)))
        found = next((c for c in self.channels.values() if c["type"] == "D" and c["name"] == name), None)
        return found or self.channel(self.new_id("d"), "D", name, "", {a, b})

    def post(self, channel: str, user: str, message: str, root: str = "", type: str = "", at: int | None = None,
             props: dict | None = None) -> dict:
        when = at if at is not None else self.tick()
        props = ({"from_bot": "true"} if self.users.get(user, {}).get("is_bot") else {}) | (props or {})
        p = {"id": self.new_id(), "create_at": when, "update_at": when, "edit_at": 0, "delete_at": 0, "user_id": user, "channel_id": channel,
             "root_id": root, "message": message, "type": type, "props": props}
        self.posts[p["id"]] = p
        if root:  # the thread's root is saved again with the reply: a new update_at, nothing else changed
            self.posts[root]["update_at"] = max(self.posts[root]["update_at"], when)
        return p

    def webhook(self, channel: str, user: str, message: str, **props) -> dict:
        """A post by an incoming webhook that `user` made: Mattermost gives it that user's id."""
        return self.post(channel, user, message, props={"from_webhook": "true"} | props)

    def edit(self, post_id: str, message: str) -> None:
        p = self.posts[post_id]
        p.update(message=message, edit_at=self.tick(), update_at=self.clock)

    def delete(self, post_id: str) -> None:
        p = self.posts[post_id]
        p.update(delete_at=self.tick(), update_at=self.clock, message="")

    def sent(self) -> list[dict]:
        """The posts loam created, oldest first."""
        return [self.posts[pid] for pid in self.created]

    def calls(self, token: str | None = None) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _, t in self.requests if token is None or t == token]

    # --- the API ------------------------------------------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = urlsplit(str(request.url))
        if f"{parts.scheme}://{parts.netloc}" != URL:
            self.elsewhere.append((request.method, str(request.url)))
            return self._json(200, {"id": ident("elsewhere"), "username": "elsewhere", "status": "OK"})
        if self.redirect:
            self.requests.append((request.method, parts.path, {}, None))
            return httpx.Response(302, headers={"Location": self.redirect + parts.path + (f"?{parts.query}" if parts.query else "")})
        path, query = parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}
        auth = request.headers.get("authorization", "")
        token = auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else None
        self.requests.append((request.method, path, query, token))
        if self.limited:
            self.limited -= 1
            headers = {"X-RateLimit-Limit": "10", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(self.reset)}
            if self.retry_after:
                headers["Retry-After"] = str(self.reset)
            return self._json(429, {"id": "api.context.rate_limit", "message": "too many requests"}, headers)
        me = self.tokens.get(token or "")
        if me is None:
            return self._json(401, {"id": "api.context.session_expired.app_error", "message": "Invalid or expired session"})
        body = json.loads(request.content) if request.content else None
        return self._route(request.method, path.split("/")[3:], query, me, body)

    def _route(self, method: str, parts: list[str], query: dict, me: str, body) -> httpx.Response:
        match method, parts:
            case "GET", ["system", "ping"]:
                return self._json(200, {"status": "OK"})
            case "GET", ["users", "me"]:
                return self._json(200, self.users[me])
            case "GET", ["users", "me", "teams"]:
                return self._json(200, [t for tid, t in self.teams.items() if me in self.team_members[tid]])
            case "GET", ["users", "me", "teams", team, "channels"]:
                if me not in self.team_members.get(team, set()):
                    return self._json(403, {"message": "not a member of the team"})
                return self._json(200, [c for cid, c in self.channels.items() if me in self.members[cid] and c["team_id"] in (team, "")])
            case "GET", ["users", "username", name]:
                found = next((u for u in self.users.values() if u["username"] == name), None)
                return self._json(200, found) if found else self._json(404, {"message": "no such user"})
            case "GET", ["users", uid]:
                return self._json(200, self.users[uid]) if uid in self.users else self._json(404, {"message": "no such user"})
            case "GET", ["channels", cid]:
                return self._channel(cid, me) or self._json(200, self.channels[cid])
            case "GET", ["channels", cid, "posts"]:
                if refused := self._channel(cid, me):
                    return refused
                since = int(query.get("since") or 0)
                changed = {pid: p for pid, p in self.posts.items() if p["channel_id"] == cid and p["update_at"] > since}
                order = sorted(changed, key=lambda pid: changed[pid]["create_at"], reverse=True)[:self.since_limit]
                posts = {pid: changed[pid] for pid in order}
                return self._json(200, {"order": order, "posts": posts, "next_post_id": "", "prev_post_id": ""})
            case "GET", ["posts", pid]:
                p = self.posts.get(pid)
                if p is None or p["delete_at"]:
                    return self._json(404, {"message": "no such post"})
                return self._channel(p["channel_id"], me) or self._json(200, p)
            case "POST", ["channels", "direct"]:
                if self.refuse:
                    return self._json(self.refuse, {"message": "refused"})
                if not isinstance(body, list) or len(body) != 2 or me not in body or not all(u in self.users for u in body):
                    return self._json(400, {"message": "invalid user ids"})
                return self._json(201, self.direct(*body))
            case "POST", ["posts"]:
                if self.refuse:
                    return self._json(self.refuse, {"message": "refused"})
                cid, root = body.get("channel_id"), body.get("root_id") or ""
                if refused := self._channel(cid, me):
                    return refused
                if root and (root not in self.posts or self.posts[root]["channel_id"] != cid or self.posts[root]["root_id"]):
                    return self._json(400, {"id": "api.post.create_post.root_id.app_error", "message": "Invalid RootId parameter"})
                made = self.post(cid, me, body.get("message") or "", root)
                self.created.append(made["id"])
                return self._json(201, made)
        return self._json(404, {"message": f"no route {method} /{'/'.join(parts)}"})

    def _channel(self, cid: str, me: str) -> httpx.Response | None:
        """None when `me` may read the channel, else the server's answer: 404 unknown, 403 not a member."""
        if cid not in self.channels:
            return self._json(404, {"message": "no such channel"})
        if me not in self.members[cid]:
            return self._json(403, {"message": "not a member of the channel"})
        return None

    @staticmethod
    def _json(status: int, data, headers: dict | None = None) -> httpx.Response:
        return httpx.Response(status, json=data, headers=headers or {})
