"""The test kit for kinds (ADR 0034 §6): a contract template a kind's test starts from, so every kind is held to
the same things the same way. A kind's test module subclasses the template for its way in, gives it the kind's name
and its pages, made from neutral fixtures (tests/fixtures/<kind>/), and gets these tests:

- **`PushContract`** (a kind whose way in is push, Kindle's first): its declarations; a first sync brings what it
  pushes, and pushing it all again changes nothing; an edit at the source (a note) reaches loam; a highlight gone at
  the source is marked, never deleted; a push without its token, with a revoked one, or to a disabled integration is
  refused and stores nothing; and while the library is busy a push answers 409, and pushed again it's brought.

- **`PullContract`** (a kind loam pulls into the document-with-highlights shape, Snipd's first): its declarations;
  discovering twice gives the same sources; a first pull brings the source's highlights, and pulling again changes
  nothing; a delta brings what was added and nothing else; an edit at the source (a note) reaches loam; a highlight
  gone at the source is marked, never deleted; an auth failure needs attention and changes nothing; a retryable
  failure (a 5xx) backs off, and a 429 waits at least as long as it says. The other pull kinds' tests cover that much
  in their own way (tests/test_integrations.py's contract suite) and move onto it as each is next changed.

A push kind's subclass gives:
- `kind`: its name in core.KINDS;
- `sync(variant)`: the payloads of one whole sync, in the order the pusher sends them, for `variant` "first",
  "edited" (one highlight's note changed at the source) or "dropped" (one highlight gone at the source);
- `edited_note` and `dropped_passage`: what that variant changed, to look for.

A pull kind's subclass gives:
- `kind`, and `body`: what else its integration is made with (a config, secret references);
- `make_remote(monkeypatch)`: its fake server (httpx.MockTransport), with `transport`, `status` (every
  answer that status: 401, 503), `limited` and `retry_after` (that many 429s, saying that), `add()`, `edit_note()` and
  `drop()` (each changes the source and returns the passage, the note or the passage it changed);
- `sign_in(app, conn, iid)`: its sign-in, for a kind whose login loam holds (nothing for a secret reference).
"""

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from loam import db
from loam.integrations import core, store

UI, API = "/ui/api", "/api/v1"
LIBRARY_TABLES = ("item", "reading_origin", "reading_listing", "highlight_favorite", "highlight_review", "search_doc")


def library_state(conn: sqlite3.Connection) -> dict:
    """Everything a push may change in the library. A listing's progress is compared without its time: a sync walks a
    book's pages, and ends where it began."""
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in LIBRARY_TABLES if t != "reading_listing"} \
        | {"reading_listing": [tuple(r) for r in conn.execute("SELECT way, natural_key, expect, broken, listed_json, missed_json"
                                                               " FROM reading_listing ORDER BY 1, 2")]}


def pusher(app, token: str | None) -> TestClient:
    """A client as the extension's worker is: no session, no Origin, its push token as the bearer."""
    return TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {token}"} if token else {})


def make_pushing(owner, kind: str, name: str = "Pushed") -> tuple[int, str]:
    """An enabled integration of a push kind with a push token: (its id, the token, as shown once)."""
    made = owner.post(f"{UI}/integrations", json={"kind": kind, "name": name, "permission": "read"})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    assert owner.patch(f"{UI}/integrations/{iid}", json={"enabled": True}).status_code == 200
    issued = owner.post(f"{UI}/integrations/{iid}/push-tokens", json={"code": owner.code()})  # a fresh code: always
    assert issued.status_code == 201, issued.text
    return iid, issued.json()["token"]


def push_all(client: TestClient, iid: int, payloads: list[dict]) -> list[dict]:
    answers = []
    for p in payloads:
        r = client.post(f"{API}/integrations/{iid}/push", json=p)
        assert r.status_code == 200, r.text
        answers.append(r.json())
    return answers


class PushContract:
    kind: str
    edited_note: str
    dropped_passage: str

    def sync(self, variant: str) -> list[dict]:
        raise NotImplementedError

    @pytest.fixture
    def conn(self, settings, app):
        with closing(db.connect(settings.db_path)) as c:
            yield c

    @pytest.fixture
    def pushing(self, owner, app):
        iid, token = make_pushing(owner, self.kind)
        with pusher(app, token) as client:
            yield iid, token, client

    def highlights(self, conn: sqlite3.Connection) -> dict[str, dict]:
        """The library's highlights by passage."""
        import json
        return {" ".join(d["content"].split()): d for d in (json.loads(r[0]) for r in conn.execute(
            "SELECT data_json FROM item WHERE remote_key LIKE 'hl:%'"))}

    def test_contract_declarations(self):
        kind = core.KINDS[self.kind]
        core.check_kind(kind)
        assert "push" in core.ways_in(kind) and core.signin(kind) == "push_token" and not core.pulls(kind)

    def test_contract_a_first_sync_brings_it_and_again_changes_nothing(self, pushing, conn):
        iid, _, client = pushing
        push_all(client, iid, self.sync("first"))
        assert self.highlights(conn)
        before = library_state(conn)
        push_all(client, iid, self.sync("first"))
        assert library_state(conn) == before

    def test_contract_an_edit_at_the_source_reaches_loam(self, pushing, conn):
        iid, _, client = pushing
        push_all(client, iid, self.sync("first"))
        push_all(client, iid, self.sync("edited"))
        assert self.edited_note in {h["notes"] for h in self.highlights(conn).values()}

    def test_contract_a_highlight_gone_at_the_source_is_marked_never_deleted(self, pushing, conn):
        iid, _, client = pushing
        push_all(client, iid, self.sync("first"))
        push_all(client, iid, self.sync("dropped"))
        gone = self.highlights(conn)[self.dropped_passage]
        assert gone["removed_at"] and gone["removed_from"]
        push_all(client, iid, self.sync("first"))  # it comes back: unmarked
        assert "removed_at" not in self.highlights(conn)[self.dropped_passage]

    def test_contract_a_push_without_its_token_stores_nothing(self, pushing, conn, app, owner):
        iid, token, client = pushing
        before = library_state(conn)
        first = self.sync("first")[0]
        with pusher(app, None) as anonymous:
            assert anonymous.post(f"{API}/integrations/{iid}/push", json=first).status_code == 401
        with pusher(app, token[:-1] + ("A" if token[-1] != "A" else "B")) as wrong:
            assert wrong.post(f"{API}/integrations/{iid}/push", json=first).status_code == 401
        assert owner.patch(f"{UI}/integrations/{iid}", json={"enabled": False}).status_code == 200
        assert client.post(f"{API}/integrations/{iid}/push", json=first).status_code == 403
        assert owner.patch(f"{UI}/integrations/{iid}", json={"enabled": True}).status_code == 200
        [made] = owner.get(f"{UI}/integrations/{iid}/push-tokens").json()["tokens"]
        assert owner.delete(f"{UI}/integrations/{iid}/push-tokens/{made['id']}").status_code == 204
        assert client.post(f"{API}/integrations/{iid}/push", json=first).status_code == 401
        assert library_state(conn) == before

    def test_contract_a_busy_library_answers_409_and_a_retry_brings_it(self, pushing, conn, app, monkeypatch):
        iid, _, client = pushing
        from loam.integrations import push
        monkeypatch.setattr(push, "WAIT", 0.05)
        payloads = self.sync("first")
        push_all(client, iid, payloads[:-1])
        library = conn.execute("SELECT id FROM integration WHERE kind = 'library'").fetchone()
        lock = app.state.scheduler._locks[library["id"] if library else iid]
        before = library_state(conn)
        with lock:
            busy = client.post(f"{API}/integrations/{iid}/push", json=payloads[-1])
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "busy"
        assert library_state(conn) == before
        push_all(client, iid, payloads[-1:])
        assert library_state(conn) != before


CLOCK = datetime.fromisoformat("2026-10-20T12:00:00+00:00")  # the pull contract's: the engine's now, fixed


class PullContract:
    kind: str
    body: dict = {}

    def make_remote(self, monkeypatch):
        raise NotImplementedError

    def sign_in(self, app, conn: sqlite3.Connection, iid: int) -> None:
        """Nothing for a kind that signs in with a secret reference (`body` names it)."""

    @pytest.fixture
    def conn(self, settings, app):
        with closing(db.connect(settings.db_path)) as c:
            yield c

    @pytest.fixture
    def remote(self, app, monkeypatch):
        r = self.make_remote(monkeypatch)
        app.state.integrations.transport = r.transport
        app.state.integrations.clock = lambda: CLOCK
        return r

    @pytest.fixture
    def pulled(self, owner, app, remote, conn) -> int:
        """An integration of the kind, signed in, discovered, enabled and its first sync done (over runs, if `behind`)."""
        made = owner.post(f"{UI}/integrations", json={**self.body, "kind": self.kind, "name": "Pulled", "permission": "read"})
        assert made.status_code == 201, made.text
        iid = made.json()["id"]
        self.sign_in(app, conn, iid)
        assert owner.post(f"{UI}/integrations/{iid}/discover").status_code == 200
        assert owner.patch(f"{UI}/integrations/{iid}", json={"enabled": True}).status_code == 200
        self.sync(app, iid)  # the first sync: enabling started it, unless the sign-in had switched it on already
        for _ in range(10):  # a first sync too big for one run goes on
            if store.get_integration(conn, iid)["next_run_at"] != store.now_iso(CLOCK + timedelta(seconds=core.BEHIND_S)):
                break
            self.sync(app, iid)
        return iid

    @staticmethod
    def settle(app) -> None:
        asyncio.run_coroutine_threadsafe(app.state.scheduler.wait_idle(), app.state.loop).result(timeout=30)

    def sync(self, app, iid: int) -> None:
        self.settle(app)
        assert asyncio.run_coroutine_threadsafe(app.state.scheduler.run_now(iid), app.state.loop).result(timeout=30)

    def highlights(self, conn: sqlite3.Connection) -> dict[str, dict]:
        """The library's highlights by passage."""
        import json
        return {" ".join(d["content"].split()): d for d in (json.loads(r[0]) for r in conn.execute(
            "SELECT data_json FROM item WHERE remote_key LIKE 'hl:%'"))}

    def test_pull_contract_declarations(self):
        kind = core.KINDS[self.kind]
        core.check_kind(kind)
        assert core.pulls(kind) and "document_with_highlights" in core.shapes(kind) and "push" not in core.ways_in(kind)

    def test_pull_contract_discovering_twice_gives_the_same_sources(self, owner, pulled):
        first = owner.post(f"{UI}/integrations/{pulled}/discover").json()["sources"]
        again = owner.post(f"{UI}/integrations/{pulled}/discover").json()["sources"]
        assert first and [(s["id"], s["remote_id"]) for s in first] == [(s["id"], s["remote_id"]) for s in again]

    def test_pull_contract_a_first_pull_brings_it_and_again_changes_nothing(self, app, owner, pulled, conn):
        assert self.highlights(conn)
        assert owner.get(f"{UI}/integrations/{pulled}").json()["health"] == "ok"
        before = library_state(conn)
        self.sync(app, pulled)
        assert library_state(conn) == before

    def test_pull_contract_a_delta_brings_what_was_added_and_nothing_else(self, app, pulled, remote, conn):
        before = self.highlights(conn)
        passage = remote.add()
        self.sync(app, pulled)
        after = self.highlights(conn)
        assert set(after) == set(before) | {passage}
        assert {k: v for k, v in after.items() if k != passage} == before

    def test_pull_contract_an_edit_at_the_source_reaches_loam(self, app, pulled, remote, conn):
        note = remote.edit_note()
        self.sync(app, pulled)
        assert note in {h["notes"] for h in self.highlights(conn).values()}

    def test_pull_contract_a_highlight_gone_at_the_source_is_marked_never_deleted(self, app, pulled, remote, conn):
        passage = remote.drop()
        self.sync(app, pulled)
        gone = self.highlights(conn)[passage]
        assert gone["removed_at"] and gone["removed_from"]

    def test_pull_contract_an_auth_failure_needs_attention_and_changes_nothing(self, app, owner, pulled, remote, conn):
        before = library_state(conn)
        remote.add()
        remote.status = 401
        self.sync(app, pulled)
        d = owner.get(f"{UI}/integrations/{pulled}").json()
        assert d["health"] == "needs_attention" and d["next_run_at"] is None and d["attention"]
        assert library_state(conn) == before

    def test_pull_contract_a_retryable_failure_backs_off_and_a_429_waits_as_told(self, app, owner, pulled, remote, conn):
        before = library_state(conn)
        passage = remote.add()
        remote.status = 503
        self.sync(app, pulled)
        d = owner.get(f"{UI}/integrations/{pulled}").json()
        assert d["health"] == "failing" and d["consecutive_failures"] == 1 and d["next_run_at"] > store.now_iso(CLOCK)
        assert library_state(conn) == before
        remote.status, remote.limited, remote.retry_after = None, 1, "7200"
        self.sync(app, pulled)
        d = owner.get(f"{UI}/integrations/{pulled}").json()
        assert d["health"] == "failing" and d["next_run_at"] >= store.now_iso(CLOCK + timedelta(seconds=7200))
        self.sync(app, pulled)  # Sync now doesn't wait
        assert owner.get(f"{UI}/integrations/{pulled}").json()["health"] == "ok" and passage in self.highlights(conn)
