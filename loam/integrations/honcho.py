"""The `honcho` kind (ADR 0018, ADR 0032): your Honcho instance, where agents keep their memories. loam is
the only client: an agent calls `remember` and `recall` on loam (loam.memory), never Honcho, and its runner can't
reach it (ADR 0004 unchanged).

Honcho's API v3 (every route under /v3), as the source at tag v3.5.0 has it (these unchanged since v3.0.11) and
loam uses it:
- POST /v3/workspaces {id}: get or create the workspace (200, or 201 made). Also the health check.
- POST /v3/workspaces/{w}/peers {id}: get or create a peer (200 or 201), and the workspace with it.
- POST /v3/workspaces/{w}/conclusions {conclusions: [{content, observer_id, observed_id}]}: 201, the conclusions made,
  each {id, content, observer_id, observed_id, session_id, created_at}. 404 while a peer isn't there.
- POST /v3/workspaces/{w}/conclusions/query {query, top_k, filters: {observer_id, observed_id}}: 200, the closest
  conclusions of that pair, a plain array (semantic search; Honcho refuses one without both peers).
- POST …/conclusions/list?page=&size=[&reverse=true] {filters}: 200, a page of the conclusions that match, newest first
  (oldest with `reverse`), as {items, total, page, size, pages} (size 1 to 100, 50 if not given). Filters name the
  fields: `id`, `observer_id`…, each a value, or operators (`{"in": [...]}`; `{"gte": …, "lt": …}` on `created_at`, an
  ISO time): src/utils/filter.py. An unknown field was a 422 already; since v3.1 a malformed shape is too (it was a
  500). `in: []` matches nothing (on a datetime column v3.0.11 dropped it, matching everything, until v3.0.12; loam
  never sends one). A conclusion also has `level`, `source_ids` and
  `times_derived` since v3.2, `source_message_ids` since v3.5 (the messages the deriver concluded it from).
- DELETE …/conclusions/{id}: 204, or 404 when there's none (or it's gone already). It checks the workspace only.
As ADR 0032 has it, also as v3.5.0 has them:
- PUT /v3/workspaces/{w} {configuration}: 200; gets or creates the workspace and replaces its whole configuration
  (v3.0.11 merged it), so loam always sends all of its own (`workspace_configuration`). The deriver's guidance is
  `reasoning.custom_instructions`; 422 when it's too long (DERIVER_MAX_CUSTOM_INSTRUCTIONS_TOKENS, 2,000 by default)
  or that's 0, custom instructions off.
- POST …/peers {id, configuration}: as above, and an existing peer's configuration replaced when it differs.
  `observe_me` false: Honcho forms no view of that peer from its messages. POST …/peers/list?page=&size= {}: a page
  of them, each with its `configuration`.
- POST …/sessions {id}: get or create a session. A conclusion's `session_id` must name one (404 otherwise).
  DELETE …/sessions/{s}: 202; Honcho deletes it, its messages and what's in it, in the background.
- POST …/sessions/{s}/messages {messages: [{peer_id, content, metadata, created_at}]}: 201, the messages made, each
  with its `id`; it gets or creates the session, and the peer, itself. The deriver concludes from them later.
- …/conclusions/query also takes `distance`, the farthest cosine distance it answers.
Auth: `Authorization: Bearer <JWT>`, signed with the instance's AUTH_JWT_SECRET; one scoped to the workspace (`w`) is
enough (scripts/honcho-token.sh makes it inside the Honcho container). 401 when it's refused.

A memory is a conclusion, Honcho's own unit of memory, in loam's own workspace, `workspace()`: the key works for it alone.
The mapping, by id, never by name: a peer per agent, `agent-<id>`, the observer, and one for you, OWNER_PEER, the
observed: what the agent knows from its interactions with you. Recall asks for that pair only, and loam drops anything
else, so it never reaches another agent's memories. Neither changes once memories are in it: the key is made for that
workspace only (scripts/honcho-token.sh), and another workspace or OWNER_PEER would leave every memory behind. Honcho can't delete a peer (v3.5.0
neither): a deleted agent's stays, emptied of its conclusions (loam.memory).

Your words also go in, as OWNER_PEER's messages in sessions (`post`), and Honcho's deriver concludes from
them what it keeps about you: OWNER_PEER observing itself, one shared view, SHARED in place of an agent's id. An
agent's peer never has a view formed of it (`observe_me` false), and a direct conclusion goes into its agent's session
of the month (`month`).

A run's episode goes in too, as its agent's message (`post` with `agent_id`), in a session of its own
(`episodes`): context, never a fact about you. Honcho deletes a session, never one message, and a deleted session's
name can't be used again (v3.5.0 keeps it, inactive, until its deriver has deleted it): a session per run is never
shared with anything else, so deleting the agent's memories deletes its episodes by their sessions (`sessions_of`,
`forget_session`) and nothing else, and nothing ever needs that name again.
- POST …/peers/{p}/sessions?page=&size= {}: a page of the sessions that peer is in, `{items, pages}` (a deleted one
  too, until its deriver has deleted it).

loam asks for a dream of your shared view once a night (loam.memory.dream), as v3.5.0 has it:
- POST /v3/workspaces/{w}/schedule_dream {observer, observed, dream_type: "omni"}: 204; Honcho's dreamer consolidates
  that pair's conclusions soon after (merges, retires the outdated, deduces, keeps the peer card), and skips one while
  another of the pair is pending or running. 400 while dreams are off in Honcho (DREAM_ENABLED). Its new conclusions
  cite no messages (`source_message_ids` empty).
- …/conclusions/list's filters also take `level` (explicit, deductive, inductive, contradiction): `count` asks for the
  explicit ones, the deriver's and direct ones, as Honcho's own dream threshold counts them.

User & Memory shows each conclusion's `level`, `times_derived`, `session_id` and the messages it
cites, lists by `level`, and counts by `level` and by `session_id` (`{"contains": "goal-"}`: on the session's name, a
text column, an escaped ILIKE '%…%', src/utils/filter.py).

Recall reads the shared view's representation, and an agent can ask memory a question (loam.memory):
- POST …/peers/{p}/representation {target, search_query, search_top_k, include_most_frequent, max_conclusions}: 200
  {representation}, a Markdown text of `p`'s conclusions about `target`, those closest to the query and the most derived,
  at most `max_conclusions` (1 to 100), with no ids: loam can't judge it one conclusion at a time. 404 while there's no
  such peer.
- POST …/peers/{p}/chat {query, target, reasoning_level, include_evidence, filters: {session_id: {in: [...]}}}: 200
  {content, evidence: {conclusions, messages, tool_calls}}: Honcho's LLM answering from `p`'s view of `target`, what
  it read with it (conclusions with their observer and observed, messages by id and session: over-reported, Honcho says,
  "accessed is not the same as used"). The session allowlist confines the conclusions and messages its tools recall,
  but not the peer cards: with `peer_card.use` on, `p`'s card of itself and of `target` go into its system prompt
  whatever the allowlist (src/dialectic/chat.py, agentic_chat), and evidence never lists them. Its LLM failing is a
  5xx; it may take a while (CHAT_TIMEOUT).
- GET …/peers/{p}/card[?target=]: 200 {peer_card: [...] | null}, `p`'s card of `target` (itself when none).

An agent searches what happened, the episodes and your words loam posted (loam.memory):
- POST /v3/workspaces/{w}/search {query, filters, limit}: 200, a plain array of the messages that match best (1 to 100),
  each {id, content, peer_id, session_id, metadata, created_at, …}: full-text and, with message embeddings on, semantic,
  fused by rank (src/utils/search.py). Its filters take `session_id`, `peer_id`, `created_at` and `metadata` (JSON
  containment), and the workspace is always added; every path applies them all, the external vector store's too (it
  narrows by session and peer, then fetch_messages_by_ids applies the rest), so it answers nothing outside them.

The integration syncs no items: a run gets or creates the workspace with loam's configuration of it, so the health and
the sync log say whether memory works. The key is the secret. Errors name the host only.
"""

import ipaddress
import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from loam.integrations.core import ConfigError, Ctx, IntegrationError, PullResult, SourceInfo, SourceState, Window, host_of

WORKSPACE = "loam"  # loam's own workspace, unless LOAM_HONCHO_WORKSPACE names another (`workspace`)
WORKSPACE_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}")  # what goes into Honcho's paths, as its own ids
OWNER_PEER = "owner"
SHARED = 0  # loam.agents.OWNER_ID: in place of an agent's id, your own view of yourself, the deriver's
PAGE_MAX = 100  # conclusions in a page of a list, at most
CHAT_TIMEOUT = 60.0  # seconds Honcho's chat may take at reasoning `low`: it runs Honcho's LLM, an agent waits for it
REASONING = "low"  # ask_memory's reasoning level (as Hermes asks its dialectic)
DREAM_AT = "03:00"  # the nightly dream by default, loam's timezone: after any evening's imports, before anyone's morning
DREAM_TYPE = "omni"  # v3.5.0's one dream type (DREAM_ENABLED_TYPES)
GUIDANCE_MAX = 4000  # characters: well inside Honcho's 2,000-token default for custom instructions
# The deriver's guidance by default (decided 2026-11-03): generic, since nothing personal ships; yours is set in
# Settings → Sources → Memory.
GUIDANCE = ("Conclude facts about the owner: people in their life and work and how they relate to them, roles, projects,"
            " commitments, decisions and preferences, with dates written out in full. Not run mechanics, ids, tool output"
            " or newsletter content.")
_AGENT_PEER = re.compile(r"agent-\d+")


def peer(agent_id: int) -> str:
    """An agent's peer. Agents count from 1: 0 is SHARED, yours, so no agent's memory can be written as `agent-0`."""
    if agent_id < 1:
        raise ValueError(f"no agent has the id {agent_id}")
    return f"agent-{agent_id}"


def observer(agent_id: int) -> str:
    """Whose view a memory is in: the agent's own peer, or for SHARED yours, of yourself."""
    return OWNER_PEER if agent_id == SHARED else peer(agent_id)


def month(agent_id: int, now: datetime) -> str:
    """The session an agent's direct conclusions go into: one per agent per month (UTC), so each stays small."""
    return f"{peer(agent_id)}-{now:%Y-%m}"


def episodes(agent_id: int, run_id: int) -> str:
    """The session a run's episode goes into: its own, `agent-<id>-run-<run id>`, holding that one message and
    nothing else, so deleting it deletes that episode alone, and its name, a run's id, is never used again."""
    return f"{peer(agent_id)}-run-{run_id}"


def is_episodes(agent_id: int, session: str) -> bool:
    """Whether a session is one of the agent's episodes' (`episodes`)."""
    return re.fullmatch(rf"{re.escape(peer(agent_id))}-run-\d+", session) is not None


def months(agent_id: int, since: datetime, now: datetime) -> list[str]:
    """Every session of the month the agent's direct conclusions can be in: `month`'s, from the month it was
    made (`since`) to now's, both instants, by UTC months as `month` names them. Its peer has no older ones: ids are never
    reused. Computed, since Honcho lists a session under a peer only once that peer posted a message in it, and a
    conclusion makes it no member."""
    first, last = sorted((since.astimezone(UTC), now.astimezone(UTC)))  # a clock set back still finds both
    return [month(agent_id, datetime(first.year + (first.month - 1 + k) // 12, (first.month - 1 + k) % 12 + 1, 1, tzinfo=UTC))
            for k in range((last.year - first.year) * 12 + last.month - first.month + 1)]


def workspace_configuration(guidance: str) -> dict:
    """All of loam's configuration of its workspace, since a PUT replaces it whole: the deriver's guidance, as
    `reasoning`'s own, so the dialectic, the summaries and the dreamer don't take it as theirs."""
    return {"reasoning": {"custom_instructions": guidance}}


class HonchoConfig(BaseModel):
    """Where your Honcho is. The key goes there, so it's https, or http inside this machine or its private network (a
    Docker service name like `http://honcho-api:8000`, a private address). `send_words`: your words go to
    Honcho's deriver, an LLM call per batch on your Honcho's model; `guidance` is what it concludes from them ("": none).
    `dream_at`: when the nightly dream of your shared view is asked for, HH:MM in loam's timezone (None or "":
    never; Honcho's own dreams go on)."""

    model_config = ConfigDict(extra="forbid")

    base_url: str
    send_words: bool = True
    guidance: Annotated[str, Field(max_length=GUIDANCE_MAX)] = GUIDANCE
    dream_at: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None = DREAM_AT

    @field_validator("dream_at", mode="before")
    @classmethod
    def _never(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("base_url")
    @classmethod
    def _where(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        host = parts.hostname or ""
        try:
            private = ipaddress.ip_address(host).is_private
        except ValueError:
            private = host == "localhost" or (host != "" and "." not in host)  # a Docker service name
        if parts.path or parts.query or not host or not (parts.scheme == "https" or (parts.scheme == "http" and private)):
            raise ValueError("use https://host, or http:// inside this machine or its private network: the key is sent there")
        return value


def workspace() -> str:
    """loam's own workspace in Honcho: LOAM_HONCHO_WORKSPACE (.env or Infisical, compose.yml), else WORKSPACE.
    scripts/honcho-token.sh makes the key for the same one. An instance from before the rename keeps its memories in `titan`:
    Honcho renames no workspace, so scripts/rename-to-loam.sh sets it to that (ADR 0068). One that isn't a name raises."""
    name = os.environ.get("LOAM_HONCHO_WORKSPACE") or WORKSPACE
    if not WORKSPACE_NAME.fullmatch(name):
        raise ConfigError("LOAM_HONCHO_WORKSPACE must be letters, digits, - or _ (at most 100)")
    return name


class Api:
    def __init__(self, ctx: Ctx):
        self.ctx, self.config = ctx, ctx.config
        self.base = f"{self.config.base_url}/v3/workspaces"
        self.ws = f"/{workspace()}"

    def call(self, path: str, body: dict | None, method: str = "POST", timeout: float | None = None) -> httpx.Response:
        """`timeout`: longer than the integration's, for a call that waits on Honcho's LLM (`loam memory check`). A 5xx,
        a timeout or a refused key raise, as the contract's client has them (core.HttpClient); other statuses come back."""
        headers = {"Authorization": f"Bearer {self.ctx.secrets.get('api_key')}", "Content-Type": "application/json",
                   "Accept": "application/json"}
        return self.ctx.http.request(method, f"{self.base}{path}", headers=headers, content=None if body is None else json.dumps(body),
                                     **({"timeout": timeout} if timeout else {}))

    def ok(self, res: httpx.Response, what: str) -> list | dict:
        if res.status_code not in (200, 201):
            raise IntegrationError(f"{host_of(self.base)}: {what} answered HTTP {res.status_code}")
        try:
            return res.json()
        except ValueError:
            raise IntegrationError(f"{host_of(self.base)}: an answer loam can't read") from None

    def workspace(self) -> None:
        self.ok(self.call("", {"id": workspace()}), "the workspace")

    def agent_peer(self, name: str) -> None:
        """An agent's peer, got or created, never observed: its words are context, never facts about you."""
        self.ok(self.call(f"{self.ws}/peers", {"id": name, "configuration": {"observe_me": False}}), "a peer")

    def ensure(self, agent_id: int, session: str) -> None:
        """Both peers, each got or created, the workspace with them, then the session: safe to repeat."""
        self.agent_peer(peer(agent_id))
        self.ok(self.call(f"{self.ws}/peers", {"id": OWNER_PEER}), "a peer")
        self.ok(self.call(f"{self.ws}/sessions", {"id": session}), "a session")

    def configure(self, guidance: str) -> None:
        """The workspace, got or created, with all of loam's configuration, and every agent's peer unobserved, those
        made earlier too (a page of peers per sync once they are)."""
        res = self.call(self.ws, {"configuration": workspace_configuration(guidance)}, "PUT")
        if res.status_code == 422:
            raise ConfigError(f"{host_of(self.base)}: Honcho refused the deriver's guidance (HTTP 422): shorten it in Settings,"
                              " or allow custom instructions in Honcho (DERIVER_MAX_CUSTOM_INSTRUCTIONS_TOKENS)")
        self.ok(res, "the workspace")
        page = 1
        while True:
            found = self.ok(self.call(f"{self.ws}/peers/list?page={page}&size={PAGE_MAX}", {}), "the peers")
            items = found.get("items") if isinstance(found, dict) else None
            if not isinstance(items, list):
                raise IntegrationError(f"{host_of(self.base)}: an answer loam can't read")
            for p in items:
                if isinstance(p, dict) and _AGENT_PEER.fullmatch(str(p.get("id"))) and (p.get("configuration") or {}).get("observe_me") is not False:
                    self.agent_peer(p["id"])
            if page >= int(found.get("pages") or 0):
                return
            page += 1


class Refused(IntegrationError):
    """Honcho answered a 4xx that's no failure of its own (the nightly dream's count or request): said, not retried
    until the next night, and memory works on."""


def _memory(c: dict) -> dict:
    return {"id": str(c.get("id")), "text": str(c.get("content") or ""), "created_at": c.get("created_at")}


def _cites(c: dict) -> list[str]:
    """The messages a conclusion was concluded from (`source_message_ids`): none for a direct or a dreamt one."""
    found = c.get("source_message_ids")
    return [str(m) for m in found] if isinstance(found, list) else []


def _detail(c: dict) -> dict:
    """What User & Memory shows of a conclusion beside its text: its messages (`cites`), its `level`, how often
    it was derived (`times_derived`) and its session (`session_id`); None for one Honcho doesn't give (before v3.2)."""
    level, times, session = c.get("level"), c.get("times_derived"), c.get("session_id")
    return {"cites": _cites(c), "level": level if isinstance(level, str) else None,
            "times_derived": times if isinstance(times, int) and not isinstance(times, bool) else None,
            "session_id": session if isinstance(session, str) else None}


def _pair(agent_id: int) -> dict:
    return {"observer_id": observer(agent_id), "observed_id": OWNER_PEER}


def _pairs(agent_id: int | list[int]) -> dict:
    """The filter for one agent's pair (SHARED: yours), or several (`in`: Honcho's filter takes a list) about you."""
    if isinstance(agent_id, int):
        return _pair(agent_id)
    return {"observer_id": {"in": [observer(i) for i in agent_id]}, "observed_id": OWNER_PEER}


class Honcho:
    name = "honcho"
    capabilities = frozenset({"read"})  # memories aren't items: loam.memory writes them, not write()
    item_type = "memory"
    sync_mode = "snapshot"
    Config = HonchoConfig
    secret_fields = ("api_key",)
    single = "every agent's memories are in one workspace"
    # A schedule, and whether your words go to it; where it is (base_url) needs a code, and so does `guidance`: it decides
    # what memory extracts from your words, which could be told to keep keys and passwords (ADR 0061)
    everyday_config = ("dream_at", "send_words")

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        """One source, the workspace, once Honcho accepts the key."""
        Api(ctx).workspace()
        return [SourceInfo("workspace", f"Workspace {workspace()}")]

    def check(self, ctx: Ctx) -> list[tuple[bool, str]]:
        try:
            Api(ctx).workspace()
        except IntegrationError as exc:
            return [(False, str(exc))]
        return [(True, f"Honcho accepted the key; workspace {workspace()} is there")]

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        """A health check: the workspace is there, configured as loam has it. Nothing is stored in loam."""
        Api(ctx).configure(ctx.config.guidance)
        return PullResult(not_modified=True)

    # --- memories (loam.memory) -------------------------------------------------------------------------------------

    @staticmethod
    def _made(api: Api, observer_id: str, session: str, text: str, what: str, ensure: Callable[[], None]) -> dict:
        """One conclusion about you, in `session`, written as it is; a 404 (a peer or the session not there yet): `ensure`,
        then once more."""
        body = {"conclusions": [{"content": text, "observer_id": observer_id, "observed_id": OWNER_PEER, "session_id": session}]}
        res = api.call(f"{api.ws}/conclusions", body)
        if res.status_code == 404:
            ensure()
            res = api.call(f"{api.ws}/conclusions", body)
        made = api.ok(res, what)
        if not (isinstance(made, list) and made and isinstance(made[0], dict)):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return _memory(made[0])

    def remember(self, ctx: Ctx, agent_id: int, text: str) -> dict:
        """A conclusion the agent's peer draws about you, in its session of the month. The first one makes the peers, and
        a month's first its session (a 404 says one isn't there)."""
        api = Api(ctx)
        session = month(agent_id, ctx.now)
        return self._made(api, peer(agent_id), session, text, "the memory", lambda: api.ensure(agent_id, session))

    def conclude(self, ctx: Ctx, session: str, text: str) -> dict:
        """A conclusion of the shared view, yours of yourself (SHARED), in `session`, written as it is: no deriver, so it
        has one id, which loam deletes when it must (ADR 0065 §5: your contact decisions). The first one makes your
        peer and the session (a 404 says one isn't there)."""
        api = Api(ctx)

        def ensure() -> None:
            api.ok(api.call(f"{api.ws}/peers", {"id": OWNER_PEER}), "a peer")
            api.ok(api.call(f"{api.ws}/sessions", {"id": session}), "a session")
        return self._made(api, OWNER_PEER, session, text, "your decision", ensure)

    def forget_derived(self, ctx: Ctx, conclusion_id: str, most: int) -> tuple[list[str], bool]:
        """Delete a conclusion of the shared view and every one Honcho's dream derived from it (its `source_ids`: v3.5.0
        keeps them, and deleting a source doesn't cascade), and those derived from them: one derived from several
        sources, this among them, too. First the whole tree, breadth-first, listing only; then deleted the last found
        first, the conclusion itself last, so a failure (or `most` reached) part-way leaves everything still there
        reachable from it, for the next try. Only the shared view's (yours, of yourself): a server that ignored the
        filter never makes loam delete an agent's own. A 404 counts as gone. Returns the ids deleted, and whether all
        were. The peer card the dream keeps is beyond reach (ADR 0065 §6)."""
        order, seen = [conclusion_id], {conclusion_id}
        for source in order:  # grows as it goes: breadth-first
            page = 1
            while True:
                found = self.conclusions(ctx, page, _pair(SHARED) | {"source_ids": source})
                for c in found["items"]:
                    if c.get("id") not in seen and c.get("observer_id") == c.get("observed_id") == OWNER_PEER:
                        seen.add(c["id"])
                        order.append(c["id"])
                if page >= found["pages"] or not found["items"]:
                    break
                page += 1
        deleted: list[str] = []
        for c in reversed(order):
            if len(deleted) >= most:
                return deleted, False
            self.forget(ctx, c)
            deleted.append(c)
        return deleted, True

    def recall(self, ctx: Ctx, agent_id: int, query: str, limit: int, distance: float | None = None, detail: bool = False) -> list[dict]:
        """The agent's memories closest to the query, best first: its own peer's about you (SHARED: yours), and nothing
        else. `distance`: none farther (cosine). `detail`: each with what User & Memory shows of it (`_detail`)."""
        api = Api(ctx)
        pair = _pair(agent_id)
        asked = {"query": query, "top_k": limit, "filters": pair} | ({"distance": distance} if distance is not None else {})
        found = api.ok(api.call(f"{api.ws}/conclusions/query", asked), "the search")
        if not isinstance(found, list):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return [_memory(c) | (_detail(c) if detail else {}) for c in found
                if isinstance(c, dict) and all(c.get(k) == v for k, v in pair.items())][:limit]

    def post(self, ctx: Ctx, session: str, text: str, metadata: dict, created_at: str, agent_id: int | None = None,
             peer_made: bool = False) -> str:
        """One message in `session` (Honcho makes the session): your words, or with `agent_id` that agent's (an
        episode), its peer made unobserved first, since Honcho would make a missing one observed (`peer_made`: done already,
        in this job). Its id."""
        api = Api(ctx)
        if agent_id is not None and not peer_made:
            api.agent_peer(peer(agent_id))
        message = {"peer_id": OWNER_PEER if agent_id is None else peer(agent_id), "content": text, "metadata": metadata, "created_at": created_at}
        made = api.ok(api.call(f"{api.ws}/sessions/{quote(session, safe='')}/messages", {"messages": [message]}),
                      "your words" if agent_id is None else "the episode")
        if not (isinstance(made, list) and made and isinstance(made[0], dict) and made[0].get("id")):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return str(made[0]["id"])

    def conclusions(self, ctx: Ctx, page: int, filters: dict, size: int | None = None, oldest_first: bool = False) -> dict:
        """A page of the conclusions in loam's workspace that match `filters`, newest first (or oldest), as Honcho
        answers them, `{items, total, pages}`, PAGE_MAX of them unless `size`, whoever they're of: callers keep theirs."""
        api = Api(ctx)
        found = api.ok(api.call(f"{api.ws}/conclusions/list?page={page}&size={size or PAGE_MAX}" + ("&reverse=true" if oldest_first else ""),
                                {"filters": filters}), "the list")
        try:
            items, total, pages = found["items"], int(found.get("total") or 0), int(found.get("pages") or 0)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read") from None
        if not isinstance(items, list):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return {"items": [c for c in items if isinstance(c, dict)], "total": total, "pages": pages}

    def memories(self, ctx: Ctx, agent_id: int | list[int], page: int, size: int | None = None, only: str | None = None,
                 level: str | None = None, not_session: str | None = None) -> dict:
        """A page of the agent's memories (SHARED: yours), or (a list) those agents' together, newest first, `{memories,
        total, pages}`, each with its `agent_id` and `_detail`, PAGE_MAX of them unless `size`; `only`: that one
        conclusion, if it's theirs; `level`: of that level only; `not_session`: none of that session (Honcho's
        `ne`, IS DISTINCT FROM: one in no session stays). As recall: their own peers' about you, and loam drops anything
        else Honcho answers."""
        found = self.conclusions(ctx, page, _pairs(agent_id) | ({"id": only} if only else {}) | ({"level": level} if level else {})
                                 | ({"session_id": {"ne": not_session}} if not_session else {}), size)
        peers = {observer(i): i for i in ([agent_id] if isinstance(agent_id, int) else agent_id)}
        return {"memories": [_memory(c) | {"agent_id": peers[c["observer_id"]]} | _detail(c) for c in found["items"]
                             if c.get("observer_id") in peers and c.get("observed_id") == OWNER_PEER and only in (None, c.get("id"))],
                "total": found["total"], "pages": found["pages"]}

    def count(self, ctx: Ctx, agent_ids: list[int], since: str | None = None, until: str | None = None, level: str | None = None,
              session: str | None = None) -> int:
        """How many memories these agents have of you (SHARED: you, of yourself), made from `since` and before `until`
        (ISO) when given, of that `level` only when given, in a session whose name `contains` `session` when given:
        Honcho's total for that filter, with no page of them. Honcho alone filters these."""
        api = Api(ctx)
        made = {k: v for k, v in (("gte", since), ("lt", until)) if v}
        res = api.call(f"{api.ws}/conclusions/list?page=1&size=1",
                       {"filters": _pairs(agent_ids) | ({"created_at": made} if made else {}) | ({"level": level} if level else {})
                        | ({"session_id": {"contains": session}} if session else {})})
        if 400 <= res.status_code < 500:  # a 5xx, a timeout or a refused key raised already
            raise Refused(f"{host_of(api.base)}: the count answered HTTP {res.status_code}")
        found = api.ok(res, "the count")
        try:
            return int(found["total"])
        except (KeyError, TypeError, ValueError):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read") from None

    def dream(self, ctx: Ctx) -> None:
        """Ask Honcho's dreamer to consolidate your shared view, OWNER_PEER observing itself: 204 (one already
        pending is skipped by Honcho). Refused, saying why: dreams off in Honcho (400), or another 4xx. Down, a 5xx or a
        refused key raise, as every call does."""
        api = Api(ctx)
        res = api.call(f"{api.ws}/schedule_dream", {"observer": OWNER_PEER, "observed": OWNER_PEER, "dream_type": DREAM_TYPE})
        if res.status_code == 400:
            raise Refused("dreams are off in Honcho (DREAM_ENABLED)")
        if res.status_code not in (200, 202, 204):
            raise Refused(f"Honcho refused it (HTTP {res.status_code}): the memory check says whether your Honcho has dreams")

    def representation(self, ctx: Ctx, query: str, limit: int, *, most_derived: bool = True, timeout: float | None = None) -> str:
        """Your shared view's representation for `query`: OWNER_PEER's conclusions about itself closest to it, at
        most `limit` of those, and the most derived beside them (twice `limit` in all), as Honcho writes them out; with
        `most_derived` off (what's about one person), those `limit` alone, since v3.5.0 fills what's left of
        `max_conclusions` with the most recent. "" while there's no such peer yet. `timeout`: shorter than the integration's."""
        api = Api(ctx)
        res = api.call(f"{api.ws}/peers/{OWNER_PEER}/representation",
                       {"target": OWNER_PEER, "search_query": query, "search_top_k": limit, "include_most_frequent": most_derived,
                        "max_conclusions": min(PAGE_MAX, 2 * limit if most_derived else limit)}, timeout=timeout)
        if res.status_code == 404:
            return ""
        found = api.ok(res, "the representation")
        if not (isinstance(found, dict) and isinstance(found.get("representation"), str)):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return found["representation"]

    def card(self, ctx: Ctx) -> list[str] | None:
        """Your shared view's peer card: OWNER_PEER's card of itself, the stable facts the dream keeps, at most 40.
        None while there's none yet, or no such peer."""
        api = Api(ctx)
        res = api.call(f"{api.ws}/peers/{OWNER_PEER}/card", None, "GET")
        if res.status_code == 404:
            return None
        found = api.ok(res, "the card")
        card = found.get("peer_card", ...) if isinstance(found, dict) else ...
        if not (card is None or isinstance(card, list) and all(isinstance(f, str) for f in card)):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return card

    def ask(self, ctx: Ctx, agent_id: int, question: str, sessions: list[str] | None = None) -> dict:
        """Honcho's chat about you, at reasoning REASONING, with its evidence: from the agent's own view (SHARED:
        yours), confined to `sessions` when given. `{answer, evidence, carded}`: the answer (None: Honcho gave none); the
        evidence, `{conclusions, messages}`, each a list of dicts, or None when Honcho gave none or one of another shape
        (a Honcho before v3.2); and for an agent's view whether a peer card may have reached the answer: Honcho puts the
        agent's card of itself and of you into its chat's prompt whatever the allowlist, and lists neither in its
        evidence, so one there, or one loam can't read, counts: read before the chat and after it, so one made
        or deleted while the chat ran (up to CHAT_TIMEOUT) counts too."""
        api = Api(ctx)
        mine = agent_id != SHARED

        def carded() -> bool:
            return mine and any(self._carded(api, peer(agent_id), target) for target in (None, OWNER_PEER))

        if mine:
            api.agent_peer(peer(agent_id))  # Honcho would make a missing peer observed
        before = carded()
        body = ({"query": question, "target": OWNER_PEER, "reasoning_level": REASONING, "include_evidence": True}
                | ({"filters": {"session_id": {"in": sessions}}} if sessions is not None else {}))
        found = api.ok(api.call(f"{api.ws}/peers/{quote(observer(agent_id), safe='')}/chat", body, timeout=CHAT_TIMEOUT), "the question")
        if not isinstance(found, dict):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        said, evidence = found.get("content"), found.get("evidence")
        whole = isinstance(evidence, dict) and all(isinstance(evidence.get(k), list) and all(isinstance(x, dict) for x in evidence[k])
                                                   for k in ("conclusions", "messages"))
        return {"answer": said if isinstance(said, str) else None,
                "evidence": {k: evidence[k] for k in ("conclusions", "messages")} if whole else None, "carded": before or carded()}

    @staticmethod
    def _carded(api: Api, name: str, target: str | None) -> bool:
        """Whether `name` has a card of `target` (None: itself) that Honcho's chat would read, or one loam can't tell."""
        res = api.call(f"{api.ws}/peers/{quote(name, safe='')}/card" + (f"?target={quote(target, safe='')}" if target else ""), None, "GET")
        try:
            card = res.json()["peer_card"] if res.status_code == 200 else True
        except (ValueError, KeyError, TypeError):
            return True
        return card is not None and card != []

    def search(self, ctx: Ctx, query: str, limit: int, filters: dict) -> list[dict]:
        """The messages of loam's workspace that match `query` best, within `filters`, at most `limit`, as Honcho
        answers them: only those loam can read, an `id` and a `content` each; any other is left out."""
        api = Api(ctx)
        found = api.ok(api.call(f"{api.ws}/search", {"query": query, "filters": filters, "limit": limit}), "the search")
        if not isinstance(found, list):
            raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
        return [m for m in found if isinstance(m, dict) and isinstance(m.get("id"), str) and isinstance(m.get("content"), str)]

    def sessions_of(self, ctx: Ctx, agent_id: int) -> list[str]:
        """The names of the sessions the agent's peer is in, every page; none when Honcho has no such peer. v3.5.0 lists
        a deleted one too until its deriver has deleted it: deleting it again answers 404, which `forget_session` takes."""
        api = Api(ctx)
        names, page = [], 1
        while True:
            res = api.call(f"{api.ws}/peers/{quote(peer(agent_id), safe='')}/sessions?page={page}&size={PAGE_MAX}", {})
            if res.status_code == 404:
                return names
            found = api.ok(res, "the agent's sessions")
            items = found.get("items") if isinstance(found, dict) else None
            if not isinstance(items, list):
                raise IntegrationError(f"{host_of(api.base)}: an answer loam can't read")
            names += [str(s["id"]) for s in items if isinstance(s, dict) and s.get("id")]
            if page >= int(found.get("pages") or 0):
                return names
            page += 1

    def forget_session(self, ctx: Ctx, session: str) -> None:
        """Delete a session, fine if it isn't there (Honcho deletes it, and what's in it, in the background)."""
        api = Api(ctx)
        res = api.call(f"{api.ws}/sessions/{quote(session, safe='')}", None, "DELETE")
        if res.status_code not in (200, 202, 204, 404):
            raise IntegrationError(f"{host_of(api.base)}: deleting a session answered HTTP {res.status_code}")

    def forget(self, ctx: Ctx, conclusion_id: str) -> None:
        """Delete one conclusion, fine if it's gone already. Honcho checks only the workspace: loam.memory checks first
        that it's the agent's."""
        api = Api(ctx)
        res = api.call(f"{api.ws}/conclusions/{quote(conclusion_id, safe='')}", None, "DELETE")
        if res.status_code not in (204, 404):
            raise IntegrationError(f"{host_of(api.base)}: deleting the memory answered HTTP {res.status_code}")
