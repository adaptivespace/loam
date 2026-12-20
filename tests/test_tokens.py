import dataclasses
import hashlib
import logging
import re
from contextlib import closing
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from loam import db, tokens

TOKENS, AGENTS, API = "/ui/api/tokens", "/ui/api/agents", "/api/v1"
DAY = {"horizon": "day", "date": "2026-10-20"}
TOKEN = re.compile(r"^loam_[a-z0-9-]+_[A-Za-z0-9]{32}$")


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def agent(app, mint):
    """make(name, *scopes) → a cookie-less client sending a token for that new agent, like curl would."""
    def make(name: str = "assistant", *scopes: str, ip: str = "testclient") -> TestClient:
        made = mint(name, *scopes)
        c = bearer_client(app, made["token"], ip)
        c.made = made
        return c
    return make


def bearer_client(app, token: str, ip: str = "testclient") -> TestClient:
    return TestClient(app, base_url=BASE, client=(ip, 50000), headers={"Authorization": f"Bearer {token}"})


def error(r) -> dict:
    return r.json()["error"]


# --- Issue, list, rotate, revoke (owner only) ----------------------------------------------------------------

def tokens_of(owner, agent_id: int) -> list[dict]:
    return owner.get(f"{AGENTS}/{agent_id}/tokens").json()["tokens"]


def test_a_token_is_shown_once_and_stored_only_as_a_hash(owner, conn):
    executive = owner.post(AGENTS, json={"name": "Executive Assistant", "scopes": ["read"]}).json()
    made = owner.post(f"{AGENTS}/{executive['id']}/tokens")
    assert made.status_code == 201
    body = made.json()
    token = body["token"]
    assert TOKEN.match(token) and token.startswith("loam_executive-assistant_")
    assert body["prefix"] == token[: len("loam_executive-assistant_") + 4]
    assert (body["agent_id"], body["last_used_at"]) == (executive["id"], None)

    listed = tokens_of(owner, executive["id"])
    assert [t["id"] for t in listed] == [body["id"]] and "token" not in listed[0]
    row = conn.execute("SELECT * FROM api_token").fetchone()
    assert row["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in [str(v) for v in dict(row).values()]


def test_a_token_issued_before_the_rename_keeps_working(owner, agent, app, conn):
    """loam was called titan, and so were its tokens' heads. One issued then, of each kind, still answers as its
    own; a new one is loam's, and a third name is no token."""
    made = agent("assistant", "read")
    old = "titan" + made.made["token"].removeprefix("loam")
    with db.write(conn):
        conn.execute("UPDATE api_token SET token_hash = ? WHERE id = ?", (tokens.sha256(old), made.made["id"]))
    assert bearer_client(app, old).get(f"{API}/me").json()["principal"] == "assistant"
    assert bearer_client(app, made.made["token"]).get(f"{API}/me").status_code == 401  # it's the old one that's stored now
    assert bearer_client(app, "terra" + made.made["token"].removeprefix("loam")).get(f"{API}/me").status_code == 401
    iid = _kindle(owner)
    push = owner.post(f"/ui/api/integrations/{iid}/push-tokens", json={"code": owner.code()}).json()
    old_push = "titan" + push["token"].removeprefix("loam")
    with db.write(conn):
        conn.execute("UPDATE push_token SET token_hash = ? WHERE id = ?", (tokens.sha256(old_push), push["id"]))
    assert bearer_client(app, old_push).post(f"{API}/integrations/{iid}/push", json=LIBRARY_PAGE).json() == {"fetch": []}
    for kind, head in (("orchestrator", "titanorch_"), ("run", "titanrun_"), ("push", "titanpush_"), ("agent", "titan_assistant_")):
        assert tokens._kind(head + "a" * tokens.SECRET_LEN) == kind


@pytest.mark.parametrize("name, expected", [
    ("Assistant", "assistant"), ("Zap capture!", "zap-capture"), ("Ünïcode", "n-code"), ("🤖", "agent"),
    ("a" * 40, "a" * 20), ("x-" * 15, "x-x-x-x-x-x-x-x-x-x"),
])
def test_the_slug_keeps_the_token_readable(name, expected):
    assert tokens.slug(name) == expected
    assert TOKEN.match(tokens._mint(name)[0])


def test_an_agent_can_have_several_tokens_and_revoking_one_keeps_the_agent(agent, owner, app):
    assistant = agent("assistant", "read")
    second = owner.post(f"{AGENTS}/{assistant.made['agent_id']}/tokens").json()
    assert len(tokens_of(owner, assistant.made["agent_id"])) == 2
    assert owner.delete(f"{TOKENS}/{assistant.made['id']}").status_code == 204
    assert assistant.get(f"{API}/me").status_code == 401
    assert bearer_client(app, second["token"]).get(f"{API}/me").json() == {"id": assistant.made["agent_id"], "principal": "assistant", "scopes": ["read"], "accounts": [], "vaults": [], "owner_addresses": {}}
    assert owner.get(f"{AGENTS}/{assistant.made['agent_id']}").status_code == 200
    assert owner.post(f"{AGENTS}/999/tokens").status_code == 404 and owner.get(f"{AGENTS}/999/tokens").status_code == 404


def test_rotate_replaces_the_secret_and_kills_the_old_one(app, agent, owner):
    assistant = agent("assistant", "read")
    assert assistant.get(f"{API}/me").status_code == 200
    rotated = owner.post(f"{TOKENS}/{assistant.made['id']}/rotate").json()
    assert rotated["token"] != assistant.made["token"] and rotated["prefix"] != assistant.made["prefix"]
    assert (rotated["agent_id"], rotated["created_at"]) == (assistant.made["agent_id"], assistant.made["created_at"])
    assert rotated["last_used_at"] is None
    assert assistant.get(f"{API}/me").status_code == 401
    assert bearer_client(app, rotated["token"]).get(f"{API}/me").json() == {"id": assistant.made["agent_id"], "principal": "assistant", "scopes": ["read"], "accounts": [], "vaults": [], "owner_addresses": {}}


def test_revoke_kills_the_token(agent, owner):
    assistant = agent()
    assert owner.delete(f"{TOKENS}/{assistant.made['id']}").status_code == 204
    r = assistant.get(f"{API}/goals", params={"q": "x"})
    assert r.status_code == 401 and error(r)["code"] == "unauthenticated"
    assert tokens_of(owner, assistant.made["agent_id"]) == []
    assert owner.delete(f"{TOKENS}/{assistant.made['id']}").status_code == 404
    assert owner.post(f"{TOKENS}/{assistant.made['id']}/rotate").status_code == 404


@pytest.mark.parametrize("method, path, under_api", [
    ("GET", f"{AGENTS}/1/tokens", 403), ("POST", f"{AGENTS}/1/tokens", 403),  # /api/v1/agents is owner_only
    ("GET", "/ui/api/skills", 403), ("POST", "/ui/api/skills", 403), ("DELETE", "/ui/api/skills/1", 403),  # and skills
    ("POST", f"{TOKENS}/1/rotate", 404), ("DELETE", f"{TOKENS}/1", 404),      # no such API route
])
def test_managing_tokens_needs_the_owner_session(owner, agent, app, method, path, under_api):
    assistant = agent()
    for c in (TestClient(app, base_url=BASE, headers={"Origin": BASE}), assistant):  # anonymous, and a token
        assert c.request(method, path).status_code == 401
    assert assistant.request(method, f"{API}{path.removeprefix('/ui/api')}").status_code == under_api


def test_managing_tokens_needs_csrf(owner):
    del owner.headers["X-CSRF-Token"]
    assert owner.post(f"{AGENTS}/1/tokens").status_code == 403


# --- The bearer gate ----------------------------------------------------------------------------------------

def test_me_says_who_the_token_is_whatever_it_may_do(agent):
    """`id` is the agent's stable id, `principal` its name today."""
    for name, scopes in (("reader", ["read"]), ("writer", ["write"]), ("both", ["read", "write"])):
        c = agent(name, *scopes)
        assert c.get(f"{API}/me").json() == {"id": c.made["agent_id"], "principal": name, "scopes": scopes, "accounts": [], "vaults": [], "owner_addresses": {}}


@pytest.mark.parametrize("header", [
    None, "", "Bearer", "Bearer ", "Basic dGl0YW46eA==", "Bearer loam_assistant_" + "x" * 32,
    "Bearer loam_assistant_short", "bearer " + "loam_assistant_" + "A" * 33,
])
def test_no_valid_token_is_401_everywhere(owner, agent, app, header):
    agent()
    c = TestClient(app, base_url=BASE)
    if header is not None:
        c.headers["Authorization"] = header
    for method, path, kwargs in [
        ("GET", f"{API}/me", {}), ("GET", f"{API}/goals", {}), ("GET", f"{API}/openapi.json", {}),
        ("POST", f"{API}/goals", {"content": b"{not json", "headers": {"Content-Type": "application/json"}}),
        ("PATCH", f"{API}/goals/x", {"json": []}), ("GET", f"{API}/no/such/route", {}), ("GET", f"{API}", {}),
        ("GET", "/api/v2/goals", {}), ("DELETE", f"{API}/comments/x", {}),
    ]:
        r = c.request(method, path, **kwargs)
        assert r.status_code == 401, (method, path, r.status_code)
        assert error(r)["code"] == "unauthenticated" and r.headers["WWW-Authenticate"] == "Bearer"
        assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Frame-Options"] == "DENY"


def test_the_scheme_is_case_insensitive(agent, app):
    token = agent().made["token"]
    assert TestClient(app, base_url=BASE, headers={"Authorization": f"bearer {token}"}).get(f"{API}/me").status_code == 200


def test_a_session_cannot_use_the_api_and_a_token_cannot_use_the_ui(owner, agent):
    # The owner client carries a live session cookie and a valid CSRF header.
    assert owner.get(f"{API}/me").status_code == 401
    assert owner.post(f"{API}/goals", json={"title": "x", **DAY}).status_code == 401
    assistant = agent()
    for method, path in [("GET", "/ui/api/me"), ("GET", "/ui/api/goals?q=x"), ("POST", "/ui/api/goals"), ("GET", "/ui/api/sessions")]:
        assert assistant.request(method, path, json={"title": "x", **DAY}).status_code == 401


def test_unknown_api_paths_are_404_with_a_token(agent):
    assistant = agent()
    assert assistant.get(f"{API}/no/such/route").status_code == 404
    assert assistant.get(f"{API}").status_code == 404
    assert assistant.patch(f"{API}/tags/1", json={"pinned": True}).status_code == 404  # owner-only: never under /api/v1
    assert assistant.post(f"{API}/tags", json={"name": "x"}).status_code == 404


# --- Scopes -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scopes, can_read, can_write", [
    (("read",), True, False), (("write",), False, True), (("read", "write"), True, True),
])
def test_scope_matrix(agent, owner, scopes, can_read, can_write):
    g = owner.post("/ui/api/goals", json={"title": "Owner's", **DAY}).json()
    c = agent("bot", *scopes)
    calls = [
        ("GET", f"{API}/goals/{g['id']}", None, can_read),
        ("GET", f"{API}/tags", None, can_read),
        ("GET", f"{API}/goals/{g['id']}/comments", None, can_read),
        ("POST", f"{API}/goals", {"title": "Agent's", **DAY}, can_write),
        ("PATCH", f"{API}/goals/{g['id']}", {"title": "Renamed"}, can_write),
        ("POST", f"{API}/goals/{g['id']}/move", {"date": "2026-10-21"}, can_write),
        ("DELETE", f"{API}/goals/{g['id']}", None, can_write),
    ]
    for method, path, body, allowed in calls:
        r = c.request(method, path, json=body)
        if allowed:
            assert r.status_code < 300, (method, path, r.status_code, r.text)
        else:
            assert r.status_code == 403, (method, path, r.status_code)
            assert error(r)["code"] == "scope"
    assert (c.head(f"{API}/goals?q=x").status_code == 403) is not can_read  # HEAD is a read too


# Every route under /api/v1 that changes something, with a request that succeeds. The test below fails when a
# route is added without being listed here, so a new write can't forget the write-only projection.
def _writes(goal_id: str, occ: str, comment_id: str, deleted: str, item_id: int) -> dict[tuple[str, str], tuple[str, dict | None]]:
    return {
        ("POST", "/goals"): ("/goals", {"title": "Captured", **DAY}),
        ("PATCH", "/goals/{goal_id}"): (f"/goals/{goal_id}", {"title": "Renamed"}),
        ("DELETE", "/goals/{goal_id}"): (f"/goals/{occ}", None),
        ("POST", "/goals/{goal_id}/restore"): (f"/goals/{deleted}/restore", None),
        ("POST", "/goals/{goal_id}/move"): (f"/goals/{goal_id}/move", {"date": "2026-10-22"}),
        ("POST", "/goals/{goal_id}/plan-again"): (f"/goals/{goal_id}/plan-again", {"horizon": "week", "date": "2026-10-27"}),
        ("POST", "/goals/{goal_id}/comments"): (f"/goals/{goal_id}/comments", {"body_md": "Noted"}),
        ("PATCH", "/comments/{comment_id}"): (f"/comments/{comment_id}", {"body_md": "Edited"}),
        ("DELETE", "/comments/{comment_id}"): (f"/comments/{comment_id}", None),
        ("POST", "/inbox/{item_id}/done"): (f"/inbox/{item_id}/done", None),
    }


def test_a_write_only_token_never_reads_through_its_writes(app, agent, owner):
    writer = agent("capture", "write")
    g = writer.post(f"{API}/goals", json={"title": "Secret plan #work", "notes_md": "private", **DAY})
    assert g.status_code == 201 and set(g.json()) == {"id", "modified_at"}
    gid = g.json()["id"]
    occ = owner.post("/ui/api/goals", json={"title": "Standup", **DAY, "recur": {"freq": "daily"}}).json()["id"]
    gone = writer.post(f"{API}/goals", json={"title": "Bin me", **DAY}).json()["id"]
    assert writer.delete(f"{API}/goals/{gone}").status_code == 204
    cid = writer.post(f"{API}/goals/{gid}/comments", json={"body_md": "first"}).json()["id"]
    owner.post(f"/ui/api/goals/{gid}/comments", json={"body_md": "@capture a note for you"})  # its inbox item 1

    writes = _writes(gid, occ, cid, gone, 1)
    routes = {(m, r.path.removeprefix(API)) for r in tokens.api_routes(app) for m in r.methods if m not in {"GET", "HEAD"}}
    # Calendar writes need a writable calendar and the calendar scope: tests/test_caldav.py checks them the same way.
    calendar = {("POST", "/events"), ("PATCH", "/events/{item_id}"), ("DELETE", "/events/{item_id}"), ("POST", "/goals/{goal_id}/block")}
    # Runs answer only the orchestrator and a run's own token, never an agent token: tests/test_runs.py, and for a chat
    # run's progress tests/test_chat_stream.py.
    runs = {("POST", "/agents/{agent_id}/runs"), ("POST", "/runs/{run_id}/end"), ("POST", "/runs/{run_id}/progress")}
    # Uploads are multipart, not JSON: tests/test_attachments.py checks them for a write-only token the same way.
    files = {("POST", "/goals/{goal_id}/attachments"), ("DELETE", "/attachments/{attachment_id}")}
    # Contacts need the contacts scope, which needs read: a write-only agent never reaches them (tests/test_contacts.py).
    contacts = {("POST", "/contacts"), ("PATCH", "/contacts/{contact_id}"), ("POST", "/contacts/{contact_id}/history"),
                ("PATCH", "/history/{entry_id}"), ("DELETE", "/history/{entry_id}"), ("POST", "/contacts/moments"),
                ("POST", "/contacts/{contact_id}/merge-suggestions")}
    # Sending needs a draft or send grant (the send scope), not write, and answers a status: tests/test_gateway.py. So does a
    # briefing, which needs read on top: tests/test_briefing.py.
    sends = {("POST", "/send"), ("POST", "/briefing")}
    # A trial's answer needs read and reading on top too, and is only its own agent's: tests/test_briefing_trial.py.
    sends |= {("POST", "/briefing/trials/{trial_id}")}
    # A GitHub action needs an act grant (the github scope), not write, and answers a status: tests/test_github_act.py,
    # tests/test_github_issues_labels.py, tests/test_github_reviews.py. The general write answers GitHub's JSON once
    # posted: a read of a repository the act grant reaches (it includes read), levelled as one (tests/test_github_writes.py).
    sends |= {("POST", "/github/repos/{repo_id}/issues/{number}/comments"), ("POST", "/github/repos/{repo_id}/issues"),
              ("POST", "/github/repos/{repo_id}/issues/{number}/labels"), ("DELETE", "/github/repos/{repo_id}/issues/{number}/labels/{name:path}"),
              ("POST", "/github/repos/{repo_id}/pulls/{number}/reviews"), ("POST", "/github/repos/{repo_id}/api")}
    # A memory is the agent's own, kept in Honcho, never yours: any agent remembers and reads it back (tests/test_memory.py).
    memory = {("POST", "/memory")}
    # A run's episode is its own account of the run, answered back as it was sent, never anything of yours.
    memory |= {("PUT", "/memory/episode")}
    # A question to memory is answered from the agent's own memories, or the shared view while it's restricted.
    memory |= {("POST", "/memory/ask")}
    # USER.md answers only a restricted agent, which has it in its system prompt already (tests/test_user_md.py).
    memory |= {("POST", "/user-md")}
    # So does a suggestion for it: a restricted agent's only, which reads the suggestions anyway.
    memory |= {("POST", "/user-md/suggestions")}
    # A vault's notes need a grant on that vault (the notes scope), and write there includes read: the note comes back
    # because the grant reads it, not through loam's write (tests/test_notes.py).
    vaults = {("PUT", "/vaults/{vault_id}/notes/{path:path}"), ("PATCH", "/vaults/{vault_id}/notes/{path:path}")}
    # So do lint (a check that writes nothing) and the ingest's and the vault lint's reports, which are a run's
    # (tests/test_ingest.py, tests/test_vault_lint.py).
    # And the curator's places for your notes, which answer counts, never a note (tests/test_notes_organise.py).
    vaults |= {("POST", "/vaults/{vault_id}/lint"), ("POST", "/ingest/{job_id}"), ("POST", "/lint/{job_id}"),
               ("POST", "/vaults/{vault_id}/organise/places")}
    # A push is a push token's, never an agent's (owner_only): test_a_push_token_pushes_to_its_own_integration_and_nothing_else.
    pushes = {("POST", "/integrations/{integration_id}/push")}
    # A Desk page is published with the reading scope, not write (tests/test_desk.py): a write-only token never reaches it.
    desk = {("POST", "/desk/editions"), ("PUT", "/desk/draft"), ("POST", "/desk/fetch")}
    # A passage's proposed change is only an anchored chat's own run's, for its own turn, and answers what it kept
    # of the run's own text, never anything of yours (tests/test_passage.py).
    runs |= {("POST", "/chat/proposal")}
    # A reply's file is only a chat run's own, onto its own working turn, and answers the file it kept (tests/test_chat_reply_files.py).
    runs |= {("POST", "/chat/files")}
    assert routes - calendar - runs - files - contacts - sends - memory - vaults - pushes - desk == set(writes), "a write route under /api/v1 isn't covered here"
    for (method, _), (path, body) in sorted(writes.items(), key=lambda kv: kv[0][0] == "DELETE"):
        r = writer.request(method, f"{API}{path}", json=body)
        assert r.status_code < 300, (method, path, r.text)
        assert r.status_code == 204 or set(r.json()) == {"id", "modified_at"}, (method, path, r.json())


def test_idempotent_retries_dont_leak_to_a_write_only_token(agent, owner):
    mine = owner.post("/ui/api/goals", json={"title": "Owner only", "notes_md": "private", **DAY}).json()
    other = owner.post("/ui/api/goals", json={"title": "Other", **DAY}).json()
    note = owner.post(f"/ui/api/goals/{mine['id']}/comments", json={"body_md": "secret"}).json()
    writer = agent("capture", "write")
    retry = writer.post(f"{API}/goals", json={"id": mine["id"], "title": "guess", **DAY})
    assert retry.status_code == 200 and retry.json() == {"id": mine["id"], "modified_at": mine["modified_at"]}
    # A comment's id on another goal is taken, not a retry (as attachments): 409, naming nothing of it
    again = writer.post(f"{API}/goals/{other['id']}/comments", json={"id": note["id"], "body_md": "guess"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "id_taken" and "secret" not in again.text
    same = writer.post(f"{API}/goals/{mine['id']}/comments", json={"id": note["id"], "body_md": "guess"})
    assert same.status_code == 200 and same.json() == {"id": note["id"], "modified_at": note["created_at"]}


def test_a_read_write_token_gets_the_full_object(agent):
    g = agent().post(f"{API}/goals", json={"title": "[Q014] Call mum #weekly", "color": "#df496d", **DAY})
    assert g.status_code == 201
    assert (g.json()["title"], g.json()["color"], g.json()["tags"]) == ("[Q014] Call mum #weekly", "#df496d", ["weekly"])


# --- Attribution --------------------------------------------------------------------------------------------

def test_the_token_name_is_the_author(agent, owner):
    assistant = agent("assistant")
    g = assistant.post(f"{API}/goals", json={"title": "Draft the review", **DAY}).json()
    assert (g["created_by"], g["modified_by"]) == ("assistant", "assistant")
    owner.patch(f"/ui/api/goals/{g['id']}", json={"title": "Draft the Q4 review"})
    assert owner.get(f"/ui/api/goals/{g['id']}").json()["modified_by"] == "me"
    assert assistant.post(f"{API}/goals/{g['id']}/move", json={"date": "2026-10-23"}).json()["modified_by"] == "assistant"

    c = assistant.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "Outline in the doc"}).json()
    assert c["author"] == "assistant"
    thread = owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"]
    assert [x["author"] for x in thread] == ["assistant"]


def test_an_agent_changes_only_its_own_comments(agent, owner):
    g = owner.post("/ui/api/goals", json={"title": "Plan", **DAY}).json()
    mine = owner.post(f"/ui/api/goals/{g['id']}/comments", json={"body_md": "mine"}).json()
    assistant, other = agent("assistant"), agent("zap")
    theirs = assistant.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "assistant's"}).json()
    assert assistant.patch(f"{API}/comments/{mine['id']}", json={"body_md": "hijack"}).status_code == 403
    assert assistant.delete(f"{API}/comments/{mine['id']}").status_code == 403
    assert other.patch(f"{API}/comments/{theirs['id']}", json={"body_md": "hijack"}).status_code == 403
    assert owner.patch(f"/ui/api/comments/{theirs['id']}", json={"body_md": "tidied"}).status_code == 200
    assert assistant.delete(f"{API}/comments/{theirs['id']}").status_code == 204


# --- Last used ----------------------------------------------------------------------------------------------

@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = tokens._now()

        def advance(self, **delta):
            self.now += timedelta(**delta)
    c = Clock()
    monkeypatch.setattr(tokens, "_now", lambda: c.now)
    return c


def last_used(owner) -> tuple[str | None, str | None]:
    t = tokens_of(owner, owner.get(AGENTS).json()["agents"][0]["id"])[0]
    return t["last_used_at"], t["last_used_ip"]


def test_last_used_is_recorded_at_most_once_a_minute(agent, owner, clock, app):
    assistant = agent(ip="198.51.100.7")
    assert last_used(owner) == (None, None)
    assistant.get(f"{API}/me")
    first = last_used(owner)
    assert first[1] == "198.51.100.7"
    clock.advance(seconds=30)
    bearer_client(app, assistant.made["token"], "203.0.113.5").get(f"{API}/me")
    assert last_used(owner) == first  # throttled
    clock.advance(seconds=31)
    bearer_client(app, assistant.made["token"], "203.0.113.5").get(f"{API}/me")
    assert last_used(owner)[1] == "203.0.113.5" and last_used(owner)[0] > first[0]


PROXY = "10.0.0.1"


@pytest.mark.parametrize("peer, expected", [(PROXY, "198.51.100.7"), ("10.0.0.2", "10.0.0.2")])
def test_last_used_ip_trusts_forwarded_headers_only_from_the_proxy(agent, owner, app, peer, expected):
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy=PROXY)
    assistant = agent(ip=peer)
    assistant.headers.update({"CF-Connecting-IP": "198.51.100.7", "X-Forwarded-For": "198.51.100.7"})
    assistant.get(f"{API}/me")
    assert last_used(owner)[1] == expected


# --- Logs, schema -------------------------------------------------------------------------------------------

def test_tokens_never_reach_the_logs(agent, owner, app, caplog):
    caplog.set_level(logging.DEBUG)
    assistant = agent("assistant")
    assistant.get(f"{API}/me")
    rotated = owner.post(f"{TOKENS}/{assistant.made['id']}/rotate").json()
    assistant.get(f"{API}/me")  # the old token: rejected
    bearer_client(app, rotated["token"]).get(f"{API}/me")
    TestClient(app, base_url=BASE, headers={"Authorization": "Bearer not\na-token"}).get(f"{API}/me")

    text = caplog.text
    for line in ("API token created", "API token rotated", "API token rejected (prefix=" + assistant.made["prefix"], "prefix=malformed"):
        assert line in text  # the logging paths really ran
    for leaked in (assistant.made["token"], rotated["token"], assistant.made["token"][-28:], rotated["token"][-28:], "a-token"):
        assert leaked not in text


def test_openapi_needs_a_token_and_lists_only_the_agents_api(agent):
    schema = agent("writer", "write").get(f"{API}/openapi.json")  # any scope may read the schema
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    assert {f"{API}/goals", f"{API}/goals/{{goal_id}}", f"{API}/goals/{{goal_id}}/comments", f"{API}/me", f"{API}/tags"} <= set(paths)
    assert all(p.startswith(f"{API}/") for p in paths)
    assert schema.json()["components"]["securitySchemes"]["token"] == {"type": "http", "scheme": "bearer"}


# --- Fail-closed backstops ----------------------------------------------------------------------------------

def test_a_request_that_slips_past_the_gate_is_still_refused(owner, app):
    # Behind a root_path, uvicorn's scope path is /loam/api/v1/…: the gate passes it, the router matches /api/v1/…
    async def under_root_path(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "root_path": "/loam", "path": "/loam" + scope["path"]}
        await app(scope, receive, send)
    anon = TestClient(under_root_path, base_url=BASE)
    for path in (f"{API}/tags", f"{API}/goals?q=x", f"{API}/me", f"{API}/openapi.json"):
        r = anon.get(path)
        assert r.status_code == 401, (path, r.status_code)


def test_a_busy_database_does_not_fail_the_request(agent, monkeypatch, caplog):
    assistant = agent()

    def locked(_):
        raise db.sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(db, "write", locked)
    assert assistant.get(f"{API}/me").status_code == 200
    assert "last-used not recorded" in caplog.text


# --- Push tokens (loam.integrations.push) ----------------------------------------------------------------

PUSH = re.compile(r"^loampush_[A-Za-z0-9]{32}$")
LIBRARY_PAGE = {"url": "https://read.amazon.com/notebook", "html": '<div id="kp-notebook-library"></div>'}


def _kindle(owner, enabled: bool = True) -> int:
    made = owner.post("/ui/api/integrations", json={"kind": "kindle", "name": "Kindle"})
    assert made.status_code == 201, made.text
    if enabled:
        assert owner.patch(f"/ui/api/integrations/{made.json()['id']}", json={"enabled": True}).status_code == 200
    return made.json()["id"]


def test_a_push_token_is_shown_once_stored_as_a_hash_and_revocable(owner, conn):
    iid = _kindle(owner)
    made = owner.post(f"/ui/api/integrations/{iid}/push-tokens", json={"code": owner.code()})
    assert made.status_code == 201 and PUSH.match(made.json()["token"]) and made.json()["prefix"] == made.json()["token"][:13]
    other = owner.post(f"/ui/api/integrations/{iid}/push-tokens", json={"code": owner.code()}).json()  # several: a browser each
    listed = owner.get(f"/ui/api/integrations/{iid}/push-tokens").json()["tokens"]
    assert [t["id"] for t in listed] == [made.json()["id"], other["id"]] and all("token" not in t for t in listed)
    stored = conn.execute("SELECT token_hash FROM push_token WHERE id = ?", (made.json()["id"],)).fetchone()[0]
    assert stored == hashlib.sha256(made.json()["token"].encode()).hexdigest()
    assert owner.delete(f"/ui/api/integrations/{iid}/push-tokens/{made.json()['id']}").status_code == 204
    assert [t["id"] for t in owner.get(f"/ui/api/integrations/{iid}/push-tokens").json()["tokens"]] == [other["id"]]
    assert owner.delete(f"/ui/api/integrations/{iid}/push-tokens/{made.json()['id']}").status_code == 404
    assert owner.delete(f"/ui/api/integrations/{iid}").status_code == 204  # they go with it
    assert conn.execute("SELECT COUNT(*) FROM push_token").fetchone()[0] == 0


def test_a_push_token_pushes_to_its_own_integration_and_nothing_else(owner, agent, app, conn):
    iid = _kindle(owner)
    token = owner.post(f"/ui/api/integrations/{iid}/push-tokens", json={"code": owner.code()}).json()["token"]
    pusher = bearer_client(app, token)
    assert pusher.post(f"{API}/integrations/{iid}/push", json=LIBRARY_PAGE).json() == {"fetch": []}
    used = conn.execute("SELECT last_used_at, last_used_ip FROM push_token").fetchone()
    assert used[0] and used[1] == "testclient"
    for method, path in [("GET", f"{API}/integrations/{iid}/push"), ("POST", f"{API}/integrations/{iid + 1}/push"),
                         ("POST", f"{API}/integrations/{iid}"), ("GET", f"{API}/me"), ("GET", f"{API}/goals"), ("POST", f"{API}/goals"),
                         ("GET", f"{API}/reading/documents"), ("GET", f"{API}/openapi.json"), ("POST", "/mcp"), ("GET", f"{API}/no/such/route")]:
        r = pusher.request(method, path, json=LIBRARY_PAGE)
        assert r.status_code == 403 and error(r)["code"] == "push_only", (method, path, r.status_code)
    assert pusher.get("/ui/api/me").status_code == 401  # never the owner's session

    assert owner.patch(f"/ui/api/integrations/{iid}", json={"enabled": False}).status_code == 200
    r = pusher.post(f"{API}/integrations/{iid}/push", json=LIBRARY_PAGE)
    assert r.status_code == 403 and error(r)["code"] == "push_only"  # only while it's enabled

    assistant = agent("assistant", "read", "write")
    for method, path in (("POST", f"{API}/integrations/{iid}/push"), ("GET", f"{API}/integrations")):
        r = assistant.request(method, path, json=LIBRARY_PAGE)
        assert r.status_code == 403 and error(r)["code"] == "owner_only"  # an agent never reaches a push
        assert error(r)["message"].startswith("Sources and their pushes: only from the owner's browser session")  # named as what it is
    assert error(assistant.get(f"{API}/skills"))["message"].startswith("Skills:")


def test_a_push_token_is_the_owners_to_make(owner, agent, app):
    iid = _kindle(owner)
    assistant = agent()
    assert assistant.post(f"/ui/api/integrations/{iid}/push-tokens").status_code == 401
    assert assistant.post(f"{API}/integrations/{iid}/push-tokens").status_code == 403
    anonymous = TestClient(app, base_url=BASE, headers={"Origin": BASE})
    assert anonymous.post(f"/ui/api/integrations/{iid}/push-tokens").status_code == 401


def test_push_tokens_never_reach_the_logs(owner, app, caplog):
    caplog.set_level(logging.DEBUG)
    iid = _kindle(owner)
    token = owner.post(f"/ui/api/integrations/{iid}/push-tokens", json={"code": owner.code()}).json()["token"]
    bearer_client(app, token).post(f"{API}/integrations/{iid}/push", json=LIBRARY_PAGE)
    bearer_client(app, token[:-1] + ("x" if token[-1] != "x" else "y")).post(f"{API}/integrations/{iid}/push", json={})
    assert "Push token created" in caplog.text and token not in caplog.text and token[-28:] not in caplog.text
