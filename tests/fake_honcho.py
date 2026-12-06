"""A fake Honcho v3 behind httpx.MockTransport, as the source at tag v3.5.0 answers (src/routers, src/security.py):
every route under /v3; a workspace and a peer are got or created by `id` (POST: 201 made, 200 there; a peer's makes
its workspace too); a conclusion is
made by an observer peer about an observed peer (201, the conclusions made), and both must exist (404 otherwise); a
conclusion query is a semantic search within one observer and observed pair, which its filters must name (422
otherwise), answering the closest top_k as a plain array, however far. Conclusions are listed newest first (`reverse`:
oldest), a page at a time (fastapi-pagination's Page: `page` from 1, `size` 1 to 100, 50 by default, 422 otherwise),
as {items, total, page, size, pages}, filtered by the fields loam sends (`id`, `observer_id`, `observed_id`, `level`,
`session_id`, `created_at`), each by equality (`*` matches any) or by the operators loam uses (`in` a list, `gte` and `lt` a time,
`contains` a substring of a text, as v3.5.0's ILIKE '%…%' on a text column, case aside, `ne` not equal, as its IS DISTINCT FROM: a
null kept);
other filters and operators aren't modelled (422). Deleting one checks only the workspace:
204, or 404 when there's no such conclusion (any more): deleted ones are gone from lists and queries, and their ids
are never handed out again. Auth is a JWT scoped to one workspace: another workspace, or another key, answers 401.
What loam's own memory uses (ADR 0032), as v3.5.0 answers it: the workspace's configuration (PUT, kept
whole: `configurations`; a `custom_instructions` anywhere in it refused, 422, while `instructions` is off), a peer's
configuration (`peer_configs`: given on get or create, it replaces the peer's), peers listed with theirs, a conclusion
made into a session (`session_id`: 404 unless the session is there), a query's `distance` (here by characters: texts a
letter or a date apart are near, as real embeddings put them), a session deleted, and messages that make the deriver conclude only about a peer whose `observe_me` isn't false.
Switches make it slow, down, fail or refuse the key, run without its embedding model (`unembedded`: making or
querying a conclusion answers 422, as crud.create_observations' ValidationException does, while workspaces, peers,
lists and deletes still work), or `leak`: answer a query or a list with every pair's conclusions, as a broken server
might, so loam's own check is proven too.

What `loam memory check` asks beside that, as v3.5.0 answers it: `/openapi.json` (no key: its
version, and whether a configuration has `custom_instructions`); sessions (get or create with their peers, a
configuration update merged in, delete: 202, gone at once here, its messages with it); messages (posted, 201, and
listed oldest first); peers and sessions listed; a peer's card (get, set); a peer's representation (its
conclusions about `target`, `search_query` ranking them, at most `max_conclusions`); peer chat (its view of `target`,
confined to `filters.session_id`'s `in`, unless `leak`) and workspace chat (`include_evidence`); `schedule_dream` (204, 400 with dreams off);
`queue/status` by session or observer. The deriver takes a peer's messages in a session once they reach
BATCH_TOKENS (v3.5.0's DERIVER_REPRESENTATION_BATCH_WORK_UNIT_TARGET_TOKENS; tokens counted as characters / 4.5, about
o200k's on English; its 30-minute age flush isn't modelled), at once, making one explicit conclusion per message
citing it (`source_message_ids`); a dream is done at once and makes nothing.
Switches: `llm` (False: chat answers 500, and the deriver and dreamer take their work and make nothing, as with no
model configured), `deriver_running` (False: messages and dreams wait in the queue), `dreams` (False: DREAM_ENABLED
off), `instructions` (False: DERIVER_MAX_CUSTOM_INSTRUCTIONS_TOKENS is 0) and `legacy`, v3.0.11's shapes: conclusions
without `level`, `source_ids`, `times_derived` and `source_message_ids`, chat without evidence, no workspace chat, and
`custom_instructions` kept but unknown to its schema."""

import json
import math
import re
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ3IjoibG9hbSJ9.SECRET-signature-0123456789"
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
FIELDS = {"id", "observer_id", "observed_id", "created_at", "level", "session_id", "source_ids"}  # the list filters loam sends
OPERATORS = {"in", "gte", "lt", "contains", "ne"}  # and the operators it uses (src/utils/filter.py has more)
LEVELS = {"explicit", "deductive", "inductive", "contradiction"}  # v3.5.0's DocumentLevel: another is a 422 (filter.py ENUM_COLUMN_VALUES)
BATCH_TOKENS = 512  # a peer's unprocessed tokens in a session before the deriver takes them
WORKSPACE = "loam"  # loam.integrations.honcho.workspace() by default, the name the key's `w` claim (KEY) has
WORKSPACE_ROUTE = re.compile(r"/v3/workspaces/([\w-]+)")
ROUTE = re.compile(r"/v3/workspaces/([\w-]+)/(peers|peers/list|sessions/list|conclusions|conclusions/query|conclusions/list|conclusions/([^/]+)|sessions"
                   r"|sessions/([\w-]+)|sessions/([\w-]+)/messages(/list)?|peers/([\w-]+)/(card|representation|chat|sessions)"
                   r"|queue/status|schedule_dream|chat|search)")


class HonchoRemote:
    body = {"kind": "honcho", "config": {"base_url": "http://honcho-api:8000"}, "secret_refs": {"api_key": "TEST_HONCHO_KEY"}}

    def __init__(self, monkeypatch=None, workspace: str = WORKSPACE):
        if monkeypatch is not None:
            monkeypatch.setenv("TEST_HONCHO_KEY", KEY)
        self.scope = workspace  # the key's `w` claim
        self.workspaces: set[str] = set()
        self.peers: set[tuple[str, str]] = set()
        self.peer_configs: dict[tuple[str, str], dict] = {}  # (workspace, peer): its configuration, when one was given
        self.configurations: dict[str, dict] = {}  # workspace: its configuration, as the last PUT sent it
        self.conclusions: list[dict] = []  # those not deleted, oldest first
        self.made = 0  # conclusions ever made: ids aren't reused
        self.now = NOW  # when the first was made; each after it a second later
        self.sessions: dict[tuple[str, str], dict] = {}  # (workspace, id): {peers, configuration}
        self.inactive: set[tuple[str, str]] = set()  # sessions deleted: v3.5.0 keeps each, inactive, until its deriver deletes it,
        # and meanwhile its name finds nothing and can't be made again (404); here they stay so, the deriver's delete aside
        self.messages: list[dict] = []  # those not deleted, oldest first
        self.cards: dict[tuple[str, str, str], list[str]] = {}  # (workspace, observer, observed): the card
        self.queue: list[dict] = []  # {session, observer, done}: the deriver's and the dreamer's work
        self.waiting: dict[tuple[str, str, str], list[tuple[dict, dict]]] = {}  # (ws, session, peer): (message, its work)
        self.fail: Exception | None = None
        self.status = 200
        self.leak = False
        self.embeddings = True
        self.llm = True
        self.deriver_running = True
        self.dreams = True
        self.instructions = True
        self.legacy = False
        self.requests: list[tuple[str, str, dict | None]] = []
        self.transport = httpx.MockTransport(self._handle)

    # --- switches ------------------------------------------------------------------------------------------------------

    def timeout(self):
        self.fail = httpx.ReadTimeout("slow")

    def down(self):
        self.fail = httpx.ConnectError("connection refused")

    def server_error(self):
        self.status = 500

    def unembedded(self):
        self.embeddings = False

    def unauthorized(self):
        self.status = 401

    def up(self):
        self.fail, self.status = None, 200

    @property
    def secret_values(self):
        return [KEY]

    def conclude(self, observer: str, content: str, observed: str = "owner", at: datetime | None = None, *, level: str = "explicit",
                 times_derived: int = 1, session: str | None = None, cites: list[str] | None = None, sources: list[str] | None = None) -> dict:
        """A conclusion made behind loam's back (before an earlier change, by another client, or the deriver's or dreamer's as a
        test has it), its peers with it; `at`: made then; its `level`, `times_derived`, session and the messages
        it cites (`source_message_ids`)."""
        self.peers |= {(WORKSPACE, observer), (WORKSPACE, observed)}
        self._made(WORKSPACE, {"content": content, "observer_id": observer, "observed_id": observed, "session_id": session}, at, cites)
        self.conclusions[-1] |= {"level": level, "times_derived": times_derived, "source_ids": sources or []}  # a dream's: what it came from
        return self._public(self.conclusions[-1])

    def _made(self, ws: str, c: dict, at: datetime | None = None, cites: list[str] | None = None) -> dict:
        self.made += 1
        made = {"id": f"c{self.made:05d}", "content": c["content"], "observer_id": c["observer_id"], "observed_id": c["observed_id"],
                "session_id": c.get("session_id"), "created_at": _iso(at or self.now + timedelta(seconds=self.made - 1)),
                "level": "explicit", "source_ids": [], "source_message_ids": cites, "times_derived": 1}
        self.conclusions.append(made | {"workspace": ws})
        return self._public(made)

    def _public(self, c: dict) -> dict:
        legacy = ("level", "source_ids", "source_message_ids", "times_derived") if self.legacy else ()
        return {k: v for k, v in c.items() if k != "workspace" and k not in legacy}

    # --- the API -------------------------------------------------------------------------------------------------------

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        path, query = url.path, {k: v[-1] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        if self.fail:
            raise self.fail
        if self.status != 200:
            return httpx.Response(self.status)
        if path == "/openapi.json":  # FastAPI's, outside require_auth
            return httpx.Response(200, json=self._openapi())
        if request.headers.get("authorization") != f"Bearer {KEY}":
            return httpx.Response(401, json={"detail": "Invalid JWT"})
        if path == "/v3/workspaces" and request.method == "POST":
            if body["id"] != self.scope:
                return httpx.Response(401, json={"detail": "Unauthorized access to resource"})
            made = body["id"] not in self.workspaces
            self.workspaces.add(body["id"])
            return httpx.Response(201 if made else 200, json={"id": body["id"], "metadata": {}, "configuration": {}, "created_at": _iso(NOW)})
        if (w := WORKSPACE_ROUTE.fullmatch(path)) and request.method == "PUT":  # routers/workspaces.update_workspace
            if w[1] != self.scope:
                return httpx.Response(401, json={"detail": "Unauthorized access to resource"})
            configuration = body.get("configuration")
            if configuration is not None:
                if not self.instructions and _instructed(configuration):
                    return httpx.Response(422, json={"detail": "custom_instructions are not enabled for this deployment"})
                self.configurations[w[1]] = configuration  # replaced whole, since v3.2
            self.workspaces.add(w[1])
            return httpx.Response(200, json={"id": w[1], "metadata": {}, "configuration": self.configurations.get(w[1], {}), "created_at": _iso(NOW)})
        m = ROUTE.fullmatch(path)
        if not m:
            return httpx.Response(404, json={"detail": "Not Found"})
        ws, what = m[1], m[2]
        if ws != self.scope:
            return httpx.Response(401, json={"detail": "Unauthorized access to resource"})
        if what.startswith("sessions") or what in ("peers/list", "queue/status", "schedule_dream", "chat", "search") or m[7]:
            return self._more(request.method, ws, what, m, query, body or {})
        if request.method != ("DELETE" if m[3] else "POST"):
            return httpx.Response(405, json={"detail": "Method Not Allowed"})
        if m[3]:  # DELETE …/conclusions/{id}: crud.delete_document_by_id, by id and workspace alone
            gone = next((c for c in self.conclusions if c["workspace"] == ws and c["id"] == unquote(m[3])), None)
            if gone is None:
                return httpx.Response(404, json={"detail": f"Document {unquote(m[3])} not found or does not belong to workspace {ws}"})
            self.conclusions.remove(gone)
            return httpx.Response(204)
        if what == "peers":  # crud.get_or_create_peers gets or creates the workspace first
            made = self._peer(ws, body["id"])
            if body.get("configuration") is not None:  # replaces an existing peer's
                self.peer_configs[(ws, body["id"])] = body["configuration"]
            return httpx.Response(201 if made else 200, json={"id": body["id"], "workspace_id": ws, "metadata": {},
                                                              "configuration": self.peer_configs.get((ws, body["id"]), {}), "created_at": _iso(NOW)})
        if what == "conclusions/list":
            return self._list(ws, query, (body or {}).get("filters") or {})
        if not self.embeddings:
            return httpx.Response(422, json={"detail": "Embedding client is not configured"})
        if what == "conclusions":  # crud.create_observations: its sessions first, then its peers
            for c in body["conclusions"]:
                if c.get("session_id") is not None and (ws, c["session_id"]) not in self.sessions:
                    return httpx.Response(404, json={"detail": f"Session {c['session_id']} not found in workspace {ws}"})
                for p in (c["observer_id"], c["observed_id"]):
                    if (ws, p) not in self.peers:
                        return httpx.Response(404, json={"detail": f"Peer {p} not found in workspace {ws}"})
            return httpx.Response(201, json=[self._made(ws, c) for c in body["conclusions"]])
        filters = body.get("filters") or {}
        observer, observed = filters.get("observer") or filters.get("observer_id"), filters.get("observed") or filters.get("observed_id")
        if not observer or not observed:
            return httpx.Response(422, json={"detail": "observer and observed must be specified for semantic search"})
        pool = [c for c in self.conclusions if c["workspace"] == ws and (self.leak or (c["observer_id"], c["observed_id"]) == (observer, observed))
                and (body.get("distance") is None or _distance(body["query"], c["content"]) <= body["distance"])]
        return httpx.Response(200, json=[self._public(c) for c in _ranked(pool, body["query"])[: body.get("top_k", 10)]])

    def _peer(self, ws: str, name: str) -> bool:
        self.workspaces.add(ws)
        made = (ws, name) not in self.peers
        self.peers.add((ws, name))
        return made

    def _list(self, ws: str, query: dict, filters: dict) -> httpx.Response:
        """POST …/conclusions/list: routers/conclusions.list_conclusions, crud.get_documents_with_filters, apaginate."""
        try:
            page, size = int(query.get("page", 1)), int(query.get("size", 50))
        except ValueError:
            return httpx.Response(422, json={"detail": "page and size must be integers"})
        if page < 1 or not 1 <= size <= 100:
            return httpx.Response(422, json={"detail": "page must be at least 1, size from 1 to 100"})
        if unknown := set(filters) - FIELDS:
            return httpx.Response(422, json={"detail": f"Filter '{sorted(unknown)[0]}' isn't modelled by the fake"})
        if any(isinstance(v, dict) and (not v or set(v) - OPERATORS) for v in filters.values()):
            return httpx.Response(422, json={"detail": "An operator the fake doesn't model"})
        if "level" in filters and filters["level"] not in LEVELS:
            return httpx.Response(422, json={"detail": f"Invalid value for column 'level': {filters['level']!r}"})
        pool = [c for c in self.conclusions if c["workspace"] == ws and (self.leak or all(_match(c[k], v) for k, v in filters.items()))]
        pool.sort(key=lambda c: c["created_at"], reverse=query.get("reverse", "false").lower() != "true")
        return httpx.Response(200, json=_page([self._public(c) for c in pool], page, size))

    # --- what `loam memory check` asks beside --------------------------------------------------------------------

    def _more(self, method: str, ws: str, what: str, m: re.Match, query: dict, body: dict) -> httpx.Response:
        session = m[4] or m[5]
        if what in ("peers/list", "sessions/list") and method == "POST":  # a page of them, by id; filters aren't modelled
            names = sorted(n for w, n in (self.peers if what == "peers/list" else self.sessions) if w == ws)
            return httpx.Response(200, json=_page([{"id": n, "workspace_id": ws} | ({"configuration": self.peer_configs.get((ws, n), {})}
                                                                                    if what == "peers/list" else {}) for n in names],
                                                  int(query.get("page", 1)), int(query.get("size", 50))))
        if what == "sessions" and method == "POST":  # routers/sessions.get_or_create_session
            if (ws, body["id"]) in self.inactive:
                return httpx.Response(404, json={"detail": f"Session {body['id']} not found in workspace {ws}"})
            made = (ws, body["id"]) not in self.sessions
            s = self.sessions.setdefault((ws, body["id"]), {"peers": set(), "configuration": {}})
            for p in body.get("peers") or {}:
                self._peer(ws, p)
                s["peers"].add(p)
            return self._session(ws, body["id"], body.get("configuration") or {}, 201 if made else 200)
        if what == "chat" and method == "POST":  # routers/workspaces.chat, since v3.1
            if self.legacy:
                return httpx.Response(404, json={"detail": "Not Found"})
            return self._chat(ws, None, body)
        if what == "queue/status" and method == "GET":
            work = [q for q in self.queue if q["workspace"] == ws and query.get("session_id") in (None, q["session"])
                    and query.get("observer_id") in (None, q["observer"])]
            done = sum(q["done"] for q in work)
            return httpx.Response(200, json={"total_work_units": len(work), "completed_work_units": done, "in_progress_work_units": 0,
                                             "pending_work_units": len(work) - done})
        if what == "search" and method == "POST":  # routers/workspaces.search_workspace, utils/search.search
            return self._search(ws, body)
        if what == "schedule_dream" and method == "POST":
            if not self.dreams:
                return httpx.Response(400, json={"detail": "Dreams are not enabled in the system configuration"})
            self.queue.append({"workspace": ws, "session": None, "observer": body["observer"], "done": self.deriver_running})
            return httpx.Response(204)
        if m[7]:  # peers/{p}/card | representation | chat
            peer, part = m[7], m[8]
            if (ws, peer) not in self.peers:
                return httpx.Response(404, json={"detail": f"Peer {peer} not found in workspace {ws}"})
            if part == "card" and method in ("GET", "PUT"):
                key = (ws, peer, query.get("target") or peer)
                if method == "PUT":
                    self.cards[key] = list(body["peer_card"])
                return httpx.Response(200, json={"peer_card": self.cards.get(key)})
            if part == "representation" and method == "POST":
                mine = [c for c in self.conclusions if c["workspace"] == ws and c["observer_id"] == peer
                        and c["observed_id"] == (body.get("target") or peer)]
                ranked = (_ranked(mine, body["search_query"]) if body.get("search_query") else mine)[: body.get("max_conclusions") or 25]
                return httpx.Response(200, json={"representation": "\n".join(f"[{c['created_at']}] {c['content']}" for c in ranked)})
            if part == "chat" and method == "POST":
                return self._chat(ws, peer, body)
            if part == "sessions" and method == "POST":  # routers/peers.get_sessions_for_peer: the active ones it's in
                names = sorted(n for (w, n), x in self.sessions.items() if w == ws and peer in x["peers"])
                return httpx.Response(200, json=_page([{"id": n, "workspace_id": ws, "is_active": True} for n in names],
                                                      int(query.get("page", 1)), int(query.get("size", 50))))
            return httpx.Response(405, json={"detail": "Method Not Allowed"})
        if (ws, session) in self.inactive:
            return httpx.Response(404, json={"detail": f"Session {session} not found in workspace {ws}"})
        if m[5] is not None and method == "POST" and not m[6]:  # crud.create_messages gets or creates the session
            self.sessions.setdefault((ws, session), {"peers": set(), "configuration": {}})
        if (ws, session) not in self.sessions:
            return httpx.Response(404, json={"detail": f"Session {session} not found in workspace {ws}"})
        if m[5] is not None and method == "POST":  # sessions/{s}/messages(/list)
            if m[6]:
                shown = [{k: v for k, v in x.items() if k != "workspace"} for x in self.messages if (x["workspace"], x["session_id"]) == (ws, session)]
                return httpx.Response(200, json=_page(shown, int(query.get("page", 1)), int(query.get("size", 50))))
            return self._posted(ws, session, body["messages"])
        if method == "PUT":  # routers/sessions.update_session: configuration keys merged in
            return self._session(ws, session, body.get("configuration") or {}, 200)
        if method == "DELETE":  # 202; the deriver deletes it, its messages and the conclusions made in it, soon after: here at
            # once, but its name stays taken (inactive)
            del self.sessions[(ws, session)]
            self.inactive.add((ws, session))
            self.messages = [x for x in self.messages if (x["workspace"], x["session_id"]) != (ws, session)]
            self.conclusions = [c for c in self.conclusions if (c["workspace"], c.get("session_id")) != (ws, session)]
            return httpx.Response(202, json={"message": "Session deleted successfully"})
        return httpx.Response(405, json={"detail": "Method Not Allowed"})

    def _session(self, ws: str, name: str, configuration: dict, status: int) -> httpx.Response:
        if configuration.get("custom_instructions") and not self.instructions and not self.legacy:
            return httpx.Response(422, json={"detail": "custom_instructions are not enabled for this deployment"})
        s = self.sessions[(ws, name)]
        s["configuration"] |= configuration
        return httpx.Response(status, json={"id": name, "workspace_id": ws, "is_active": True, "metadata": {},
                                            "configuration": s["configuration"], "created_at": _iso(NOW)})

    def _posted(self, ws: str, session: str, messages: list[dict]) -> httpx.Response:
        """routers/messages.create_messages_for_session; the deriver, when it runs, once a peer's waiting messages reach
        BATCH_TOKENS: one conclusion each (with an LLM), each citing its message."""
        made = []
        for x in messages:
            self._peer(ws, x["peer_id"])
            self.sessions[(ws, session)]["peers"].add(x["peer_id"])
            made.append({"id": f"m{len(self.messages) + 1:05d}", "content": x["content"], "peer_id": x["peer_id"], "session_id": session,
                         "workspace_id": ws, "metadata": x.get("metadata") or {}, "created_at": x.get("created_at") or _iso(self.now),
                         "token_count": len(x["content"]) // 4, "workspace": ws})
            self.messages.append(made[-1])
            self.queue.append({"workspace": ws, "session": session, "observer": x["peer_id"], "done": False})
            self.waiting.setdefault((ws, session, x["peer_id"]), []).append((made[-1], self.queue[-1]))
        for (w, s, p), batch in list(self.waiting.items()):
            if not self.deriver_running or (w, s) != (ws, session) or sum(len(m["content"]) for m, _ in batch) / 4.5 < BATCH_TOKENS:
                continue
            del self.waiting[(w, s, p)]
            for m, work in batch:
                work["done"] = True
                if self.llm and self.peer_configs.get((ws, p), {}).get("observe_me") is not False:  # enqueue.get_effective_observe_me
                    first = m["content"].split(". ")[0].rstrip(".")
                    self._made(ws, {"content": f"{p}: {first}.", "observer_id": p, "observed_id": p, "session_id": s}, cites=[m["id"]])
        return httpx.Response(201, json=[{k: v for k, v in x.items() if k != "workspace"} for x in made])

    def _search(self, ws: str, body: dict) -> httpx.Response:
        """Workspace message search: the messages sharing a word with the query, most words first, newest first among
        equals, within the filters loam sends (`session_id`, `peer_id`: a value or `in`; `created_at`: `gte`; `metadata`:
        containment), at most `limit` (1 to 100); `leak`: whatever the filters, as a broken server might."""
        limit, filters = body.get("limit", 10), body.get("filters") or {}
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            return httpx.Response(422, json={"detail": "limit must be from 1 to 100"})
        if unknown := set(filters) - {"session_id", "peer_id", "created_at", "metadata"}:
            return httpx.Response(422, json={"detail": f"Filter '{sorted(unknown)[0]}' isn't modelled by the fake"})

        def keeps(x: dict) -> bool:
            for key, field in (("session_id", "session_id"), ("peer_id", "peer_id")):
                want = filters.get(key)
                if want is not None and not (x[field] in want["in"] if isinstance(want, dict) else x[field] == want):
                    return False
            if (since := (filters.get("created_at") or {}).get("gte")) and _at(x["created_at"]) < _at(since):
                return False
            return all(x["metadata"].get(k) == v for k, v in (filters.get("metadata") or {}).items())

        words = _words(body["query"])
        pool = [x for x in self.messages if x["workspace"] == ws and words & _words(x["content"]) and (self.leak or keeps(x))]
        pool.sort(key=lambda x: (len(words & _words(x["content"])), x["created_at"]), reverse=True)
        return httpx.Response(200, json=[{k: v for k, v in x.items() if k != "workspace"} for x in pool[:limit]])

    def _chat(self, ws: str, peer: str | None, body: dict) -> httpx.Response:
        """Peer chat (routers/peers.chat) or, without a peer, workspace chat: the closest conclusions, as an LLM's answer.
        A peer's is of its view of `target` (itself when none), within the sessions `filters.session_id` allows (`in`);
        `leak`: of every view and session, as a broken server might. Its cards of itself and of `target` go into the
        answer whatever the sessions, and never into the evidence, as v3.5.0's agentic_chat puts them in its prompt."""
        if not self.llm:
            return httpx.Response(500, json={"detail": "An unexpected error occurred"})
        scope = (body.get("filters") or {}).get("session_id")
        allowed = scope.get("in") if isinstance(scope, dict) else None
        pool = [c for c in self.conclusions if c["workspace"] == ws and (self.leak or peer is None or (
            c["observer_id"] == peer and c["observed_id"] == (body.get("target") or peer) and (allowed is None or c.get("session_id") in allowed)))]
        found = [c for c in _ranked(pool, body["query"])[:3] if _words(body["query"]) & _words(c["content"])]
        keys = [] if peer is None else list(dict.fromkeys([(ws, peer, peer), (ws, peer, body.get("target") or peer)]))
        cards = [line for k in keys for line in self.cards.get(k) or []]
        answer = {"content": " ".join([*cards, *(c["content"] for c in found)]) or "I don't have that in memory."}
        if body.get("include_evidence") and not self.legacy:  # the messages it read: those its conclusions cite
            read = [{"id": m, "session_id": c.get("session_id"), "peer_id": c["observed_id"], "created_at": c["created_at"]}
                    for c in found for m in c.get("source_message_ids") or []]
            answer["evidence"] = {"conclusions": [self._public(c) for c in found], "messages": read, "tool_calls": []}
        return httpx.Response(200, json=answer)

    def _openapi(self) -> dict:
        config = {"reasoning": {}, "peer_card": {}, "summary": {}, "dream": {}} | ({} if self.legacy else {"custom_instructions": {}, "dialectic": {}})
        return {"openapi": "3.1.0", "info": {"title": "Honcho API", "version": "3.0.11" if self.legacy else "3.5.0"},
                "components": {"schemas": {"WorkspaceConfiguration": {"properties": config}, "SessionConfiguration": {"properties": config}}}}


def _page(items: list, page: int, size: int) -> dict:
    return {"items": items[(page - 1) * size: page * size], "total": len(items), "page": page, "size": size,
            "pages": math.ceil(len(items) / size)}


def _ranked(pool: list[dict], query: str) -> list[dict]:
    words = _words(query)
    return sorted(pool, key=lambda c: (len(words & _words(c["content"])), c["id"]), reverse=True)


def _match(have: str, want) -> bool:
    """A filter's value: `*` any, a dict its operators (all of them), else equal."""
    if want == "*":
        return True
    if not isinstance(want, dict):
        return want in have if isinstance(have, list) else have == want  # `source_ids`: one of them (filter.py's _member)
    at = lambda v: datetime.fromisoformat(v.replace("Z", "+00:00"))  # noqa: E731
    return all(("*" in arg or have in arg) if op == "in" else arg.casefold() in (have or "").casefold() if op == "contains"
               else have != arg if op == "ne" else at(have) >= at(arg) if op == "gte" else at(have) < at(arg) for op, arg in want.items())


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def _distance(a: str, b: str) -> float:
    """The fake's cosine distance, by characters as embeddings nearly are: texts a letter or a date apart are within
    0.05, as text-embedding-3-small puts them, where a share of words would put them a good way off."""
    return 1 - SequenceMatcher(None, a.casefold(), b.casefold()).ratio()


def _instructed(configuration: dict) -> bool:
    """Whether a configuration sets custom instructions anywhere (an empty one is none, as Honcho has it)."""
    return any((k == "custom_instructions" and isinstance(v, str) and v.strip()) or (isinstance(v, dict) and _instructed(v))
               for k, v in configuration.items())


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")
