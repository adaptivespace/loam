"""Agent memory (ADR 0018): the `honcho` kind on the integration contract, `remember` and `recall` on /api/v1
and MCP for every agent, each in the run audit, the memories loam makes for it, and the restricted rule. A fake Honcho
(tests/fake_honcho.py) answers as v3.5.0's source does; `loam memory check | export | eval` against it too."""

import csv
import io
import json
import re
import sqlite3
import sys
import tarfile
import threading
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import BASE, cleared
import fake_honcho
from fake_honcho import KEY, WORKSPACE, HonchoRemote
from test_gateway import ME, account, allow, grant, send
from test_inbound import fake, message, ready, resources, sync as pull  # noqa: F401  (fake: the in-memory channel, a fixture)
from test_integrations import INT, drive, sync
from test_mcp import API, goal, make, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from loam import agents, briefing, bundle, cli, comments, db, goals, mcp, memory, runs
from loam.errors import NotFound
from loam.integrations import core, honcho, store


@pytest.fixture
def remote(monkeypatch, app):
    r = HonchoRemote(monkeypatch)
    app.state.integrations.transport = r.transport
    return r


def connect(owner, remote) -> int:
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Memory"})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(owner.app, owner.app.state.scheduler.wait_idle())
    return iid


@pytest.fixture
def mem(owner, remote):
    return connect(owner, remote)


def log(owner, iid) -> list[dict]:
    return owner.get(f"{INT}/{iid}").json()["log"]


# --- the kind ----------------------------------------------------------------------------------------------------------


def test_the_kind_tests_discovers_and_syncs_its_workspace_and_stores_nothing(owner, remote, app, conn):
    iid = connect(owner, remote)
    detail = owner.get(f"{INT}/{iid}").json()
    assert detail["health"] == "ok" and detail["item_count"] == 0 and [s["name"] for s in detail["sources"]] == [f"Workspace {WORKSPACE}"]
    assert detail["log"][0]["action"] == "sync" and detail["log"][0]["outcome"] == "ok"
    checks = owner.post(f"{INT}/{iid}/test").json()
    assert checks["ok"] and [c["message"] for c in checks["checks"]] == [f"Honcho accepted the key; workspace {WORKSPACE} is there"]
    assert remote.workspaces == {WORKSPACE} and all(path.startswith("/v3/") for _, path, _ in remote.requests)
    again = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Second"})
    assert again.status_code == 422 and "only one" in again.json()["error"]["message"]


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.mark.parametrize("url, ok", [("https://honcho.example.org", True), ("http://honcho:8000", True), ("http://10.0.0.5:8000", True),
                                     ("http://127.0.0.1:8000", True), ("http://honcho.example.org", False), ("https://h.example/api", False),
                                     ("ftp://honcho", False)])
def test_the_key_goes_over_https_or_inside_this_machine_or_its_network(owner, remote, url, ok):
    made = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Memory", "config": {"base_url": url}})
    assert (made.status_code == 201) == ok, made.text


def test_the_workspace_and_your_peer_are_loams_own_not_configuration(owner, remote, mem, app, make):
    assert owner.get(f"{INT}/{mem}").json()["config"] == {"base_url": "http://honcho-api:8000", "send_words": True, "guidance": honcho.GUIDANCE,
                                                       "dream_at": honcho.DREAM_AT}
    bad = owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": {"base_url": "http://honcho-api:8000", "workspace": "hermes"}})
    assert bad.status_code == 422
    assistant = make("assistant", "write")
    other = HonchoRemote(workspace="hermes")  # the key is for loam only: Honcho refuses it anywhere else
    app.state.integrations.transport = other.transport
    assert assistant.post(f"{API}/memory", json={"text": "x"}).status_code == 503 and other.workspaces == set()


def test_loam_honcho_workspace_names_another_workspace_as_an_instance_from_before_295_has(owner, monkeypatch, app):
    """ADR 0068: an instance from before the rename keeps its memories in `titan`; scripts/rename-to-loam.sh sets
    LOAM_HONCHO_WORKSPACE to it, and loam and its key go there. One that isn't a name fails as a configuration error."""
    monkeypatch.setenv("LOAM_HONCHO_WORKSPACE", "titan")
    old = HonchoRemote(monkeypatch, workspace="titan")
    app.state.integrations.transport = old.transport
    iid = connect(owner, old)
    assert owner.get(f"{INT}/{iid}").json()["sources"][0]["name"] == "Workspace titan" and old.workspaces == {"titan"}
    monkeypatch.setenv("LOAM_HONCHO_WORKSPACE", "../other")
    with pytest.raises(core.ConfigError):
        honcho.workspace()


def test_a_failing_honcho_makes_the_integration_fail_and_a_refused_key_needs_attention(owner, remote, mem, app):
    remote.timeout()
    sync(app, mem)
    assert owner.get(f"{INT}/{mem}").json()["health"] == "failing"
    remote.up()
    remote.unauthorized()
    sync(app, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "needs_attention" and "access refused" in detail["last_error"]
    for text in (owner.get(f"{INT}/{mem}").text, owner.get(INT).text):
        assert KEY not in text


# --- remember and recall ------------------------------------------------------------------------------------------------


def test_an_agent_remembers_and_recalls_its_own_memories_as_its_peers_conclusions_about_you(owner, remote, mem, app, make):
    assistant = make("assistant", "write")
    remote.workspaces.clear()  # gone since the sync made it: the first remember's peers make it again
    made = assistant.post(f"{API}/memory", json={"text": "  Owner prefers meetings after 10:00  "})
    assert made.status_code == 201, made.text
    assert made.json() == {"id": "c00001", "text": "Owner prefers meetings after 10:00", "created_at": "2026-10-20T12:00:00Z"}
    assistant.post(f"{API}/memory", json={"text": "The quarterly review is in Lausanne"})
    found = assistant.get(f"{API}/memory", params={"query": "when does Owner like meetings"}).json()["memories"]
    assert [m["text"] for m in found] == ["Owner prefers meetings after 10:00", "The quarterly review is in Lausanne"]  # closest first
    assert len(assistant.get(f"{API}/memory", params={"query": "meetings", "limit": 1}).json()["memories"]) == 1
    # One peer per agent by its id, the observer, and one for you, the observed; created by the first remember.
    peer = honcho.peer(assistant.id)
    assert remote.workspaces == {WORKSPACE} and {(WORKSPACE, peer), (WORKSPACE, "owner")} <= remote.peers
    assert {(c["observer_id"], c["observed_id"]) for c in remote.conclusions} == {(peer, "owner")}
    owner.patch(f"/ui/api/agents/{assistant.id}", json={"name": "assistant-renamed"})
    assert assistant.get(f"{API}/memory", params={"query": "Lausanne"}).json()["memories"][0]["text"] == "The quarterly review is in Lausanne"
    query = [b for _, p, b in remote.requests if p.endswith("/conclusions/query")][-1]
    assert query == {"query": "Lausanne", "top_k": 10, "filters": {"observer_id": peer, "observed_id": "owner"}}  # by id, not by name


def test_agent_a_never_recalls_agent_bs_memories(owner, remote, mem, app, make):
    a, b = make("ana", "write"), make("ben", "write")
    a.post(f"{API}/memory", json={"text": "The door code is 4711"})
    assert b.get(f"{API}/memory", params={"query": "door code"}).json() == {"memories": [], "next_offset": None}  # B has no peer yet
    b.post(f"{API}/memory", json={"text": "Ben's own note"})
    assert [m["text"] for m in b.get(f"{API}/memory", params={"query": "door code"}).json()["memories"]] == ["Ben's own note"]
    remote.leak = True  # a Honcho answering with every agent's conclusions: loam still keeps to the agent's own
    assert [m["text"] for m in b.get(f"{API}/memory", params={"query": "door code note"}).json()["memories"]] == ["Ben's own note"]
    assert [m["text"] for m in a.get(f"{API}/memory", params={"query": "door code note"}).json()["memories"]] == ["The door code is 4711"]


@pytest.mark.parametrize("scopes", [("write",), ("assigned", "write"), ("write", "calendar")])
def test_every_unrestricted_agent_has_memory_whatever_its_scopes(owner, remote, mem, app, make, scopes):
    agent = make("solo", *scopes)
    assert agent.post(f"{API}/memory", json={"text": "a note"}).status_code == 201
    assert agent.get(f"{API}/memory", params={"query": "note"}).json()["memories"][0]["text"] == "a note"
    assert {"remember", "recall"} <= agent.names()


def recalled(agent, query: str) -> list[str]:
    r = agent.get(f"{API}/memory", params={"query": query})
    assert r.status_code == 200, r.text
    return [m["text"] for m in r.json()["memories"]]


def records(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT agent_id, source, run_id, message_id, comment_id, level, conclusion_id IS NOT NULL,"
                                           " text FROM memory ORDER BY id")]


def episodes(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT run_id, agent_id, session, level, honcho_id IS NOT NULL, text FROM memory_episode ORDER BY id")]


def tell(run, text: str):
    """The run keeps its episode."""
    r = run.put(f"{API}/memory/episode", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def below_profile(owner, agent, clearance: str = "restricted") -> None:
    """The agent cleared for `clearance`, with your profile raised above it (ADR 0066): what's marked up to its clearance
    is handed to its runs, which start at `standard` when nothing else it reads is above it, as an unrestricted agent's
    did before levels; and it gets no profile."""
    assert owner.patch("/ui/api/levels", json={"profile_read": "private", "code": owner.code()}).status_code == 200
    assert owner.patch(f"/ui/api/agents/{agent.id}", json={"clearance": clearance, "code": owner.code()}).status_code == 200


def scopes(owner, agent, *scopes: str) -> None:
    assert owner.patch(f"/ui/api/agents/{agent.id}", json=cleared(owner, {"scopes": list(scopes)}, agent.id)).status_code == 200


def mention(agent, name: str):
    return agent.post(f"{API}/goals", json={"title": f"@{name} have a look", "horizon": "day", "date": "2026-10-20"})


def test_a_restricted_agent_remembers_and_its_memory_is_marked_restricted(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assert assistant.post(f"{API}/memory", json={"text": "Owner likes tea"}).status_code == 201
    scopes(owner, assistant, "read", "write")  # all goals: private data
    made = assistant.tool("remember", text="the tea plan in a private goal")
    assert not made[0] and [c["content"] for c in remote.conclusions] == ["Owner likes tea", "the tea plan in a private goal"]
    assert records(conn) == [(assistant.id, "agent", None, None, None, 0, True, None), (assistant.id, "agent", None, None, None, 1, True, None)]
    assert recalled(assistant, "tea plan") == ["the tea plan in a private goal", "Owner likes tea"]  # restricted itself: all of them
    scopes(owner, assistant, "write")
    # Narrowed, its own token belongs to no run that could stay restricted: it isn't given the restricted one.
    assert recalled(assistant, "tea plan") == ["Owner likes tea"]


def test_a_memory_from_a_restricted_run_is_restricted_and_recalling_it_restricts_that_run(owner, remote, mem, app, make, orchestrator, conn):
    """A memory from a restricted run is marked restricted, and so is its episode. Recalled in a later run
    of the agent, unrestricted by then, the memory makes that run restricted: mentioning an unrestricted agent is 403
    delegation, until the run ends."""
    assistant, ben = make("assistant", "read", "write"), make("ben", "write")
    run = run_as(app, owner, orchestrator, assistant)
    assert run.get(f"{API}/tags").status_code == 200  # it reads your goals: restricted from then (ADR 0066 section 4)
    assert run.post(f"{API}/memory", json={"text": "The merger closes on Friday"}).status_code == 201
    tell(run, "Read the merger goal for the owner")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Read the merger goal"}).status_code == 200
    memory.work(app.state.integrations, mem)
    assert [(r[1], r[2], r[5]) for r in records(conn)] == [("agent", run.run_id, 1)]  # the summary is no memory
    assert [e[:5] for e in episodes(conn)] == [(run.run_id, assistant.id, honcho.episodes(assistant.id, run.run_id), 1, True)]

    scopes(owner, assistant, "write")  # narrowed: it reads nothing private any more
    below_profile(owner, assistant)  # still cleared for restricted, so its runs are handed what it kept
    run = run_as(app, owner, orchestrator, assistant)
    assert mention(run, "ben").status_code == 201
    assert recalled(run, "merger") == ["The merger closes on Friday"]
    refused = mention(run, "ben")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "delegation"
    assert "assistant read memory it recalled, so it can assign" in refused.json()["error"]["message"]
    failed, answer = run.tool("add_comment", goal_id=goal(owner, title="Plans")["id"], body_md="@ben see this")
    assert failed and answer["error"]["code"] == "delegation"
    assert mention(assistant, "ben").status_code == 403  # its own token too, while that run lasts
    carl = make("carl", "read", "write")  # restricted: assistant is cleared for that, so it may mention her (ADR 0066)
    assert mention(carl, "assistant").status_code == 201
    tell(run, "Told nobody about the merger")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Told nobody"}).status_code == 200
    memory.work(app.state.integrations, mem)
    assert episodes(conn)[-1][:4] == (run.run_id, assistant.id, honcho.episodes(assistant.id, run.run_id), 1)  # the run's own episode is restricted

    run = run_as(app, owner, orchestrator, assistant)  # the next run starts unrestricted
    assert mention(run, "ben").status_code == 201


def test_narrowed_mid_run_the_run_stays_restricted_and_so_do_its_memories(owner, remote, mem, app, make, orchestrator, conn):
    """The review's probe: a run starts while assistant reads all goals and reads a private one; narrowed mid-run, what
    she remembers next and her run's episode are still restricted, and so is her next run once it recalls the memory."""
    assistant, ben = make("assistant", "read", "write"), make("ben", "write")
    secret = goal(owner, title="Merger with Acme closes Friday")
    run = run_as(app, owner, orchestrator, assistant)
    assert secret["title"] in str(run.get(f"{API}/goals", params={"q": "Merger"}).json())  # it read the private goal
    scopes(owner, assistant, "write")  # narrowed while the run is in progress
    below_profile(owner, assistant)  # still cleared for restricted
    assert mention(run, "ben").status_code == 403  # from its next run
    assert run.post(f"{API}/memory", json={"text": "Acme merger closes Friday"}).status_code == 201
    tell(run, "Read about the Acme merger")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Read about the Acme merger"}).status_code == 200
    memory.work(app.state.integrations, mem)
    assert [r[5] for r in records(conn)] == [1] and [e[3] for e in episodes(conn)] == [1]
    run2 = run_as(app, owner, orchestrator, assistant)
    assert mention(run2, "ben").status_code == 201  # the next run starts from her access now
    assert len(recalled(run2, "Acme merger")) == 1
    assert mention(run2, "ben").status_code == 403


def test_a_private_account_made_normal_mid_run_leaves_the_run_restricted(owner, remote, mem, app, make, orchestrator, conn):
    assistant, ben = make("assistant", "assigned", "write"), make("ben", "write")
    mine = account(owner, "owner@", "yours", level="restricted")["id"]
    assert grant(owner, assistant, {"account_id": mine, "level": "read"}).status_code == 200
    run = run_as(app, owner, orchestrator, assistant)
    assert run.get(f"{API}/messages").status_code == 200  # it read the account while it was restricted
    assert owner.patch(f"/ui/api/accounts/{mine}", json={"level": "standard", "code": owner.code()}).status_code == 200
    assert mention(run, "ben").status_code == 403
    assert mention(assistant, "ben").status_code == 403  # its own token too, while that run lasts


def test_a_private_account_deleted_mid_run_leaves_the_run_restricted(owner, remote, mem, app, make, orchestrator, conn):
    assistant, ben = make("assistant", "assigned", "write"), make("ben", "write")
    mine = account(owner, "owner@", "yours", level="restricted")["id"]
    assert grant(owner, assistant, {"account_id": mine, "level": "read"}).status_code == 200
    run = run_as(app, owner, orchestrator, assistant)
    assert run.get(f"{API}/messages").status_code == 200  # it read the account
    assert owner.delete(f"/ui/api/accounts/{mine}").status_code == 204
    assert mention(run, "ben").status_code == 403
    assert run.post(f"{API}/memory", json={"text": "from the private mailbox"}).status_code == 201
    assert records(conn)[-1][5] == 1


def test_restoring_an_unrestricted_version_mid_run_leaves_the_run_restricted(owner, remote, mem, app, make, orchestrator, conn):
    assistant, ben = make("assistant", "write"), make("ben", "write")  # version 1: unrestricted
    scopes(owner, assistant, "read", "write")  # version 2: all goals
    run = run_as(app, owner, orchestrator, assistant)
    assert run.get(f"{API}/tags").status_code == 200  # it reads your goals
    assert owner.post(f"/ui/api/agents/{assistant.id}/versions/1/restore", json={"code": owner.code()}).status_code == 200  # its clearance too
    assert mention(run, "ben").status_code == 403
    tell(run, "Read the goals")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Read the goals"}).status_code == 200
    assert episodes(conn)[-1][3] == 1


def test_migration_39_counts_a_run_in_progress_as_restricted(tmp_path):
    """Fail closed: a run in progress when 39 is applied may have read private data; one that ended keeps 0."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=38) == 38
        c.execute("PRAGMA foreign_keys=OFF")  # runs without their agents: migrate checks only what it breaks itself
        for status in ("running", "ok"):
            c.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at) VALUES (1, 1, 'manual', ?, 'x', 'x')",
                      (status,))
        c.commit()
        assert db.migrate(c) >= 39
        assert [tuple(r) for r in c.execute("SELECT status, level FROM agent_run ORDER BY id")] == [("running", 1), ("ok", 0)]


def test_a_conclusion_without_a_record_counts_as_restricted(owner, remote, mem, app, make, orchestrator, conn):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    below_profile(owner, assistant)
    assistant.post(f"{API}/memory", json={"text": "Kept earlier"})
    with db.write(conn):
        conn.execute("DELETE FROM memory")  # as every memory made earlier
    assert recalled(assistant, "kept") == []  # unrestricted, outside a run: not given
    run = run_as(app, owner, orchestrator, assistant)
    assert recalled(run, "kept") == ["Kept earlier"]
    assert [r[0] for r in conn.execute("SELECT found FROM memory_log WHERE action = 'recall' ORDER BY id")] == [0, 1]  # what it got
    assert mention(run, "ben").status_code == 403


def test_a_run_that_recalled_a_restricted_memory_sends_only_to_you(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "write")
    allow(owner, agents.OWNER_ID, ME)
    allow(owner, assistant.id, "ana@x.org")
    assistant_at = account(owner, "assistant@", "agent", agent_id=assistant.id)["id"]
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    below_profile(owner, assistant)
    assert assistant.post(f"{API}/memory", json={"text": "Kept earlier"}).status_code == 201
    with db.write(conn):
        conn.execute("DELETE FROM memory")  # no record: restricted
    run = run_as(app, owner, orchestrator, assistant)
    assert send(run, assistant_at, "ana@x.org").status_code == 200
    failed, found = run.tool("recall", query="kept")
    assert not failed and [m["text"] for m in found["memories"]] == ["Kept earlier"]
    refused = send(run, assistant_at, "ana@x.org")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "level"
    assert send(run, assistant_at, ME).status_code == 200


def test_a_recalled_private_memory_blocks_a_send_to_a_stranger(owner, remote, mem, app, make, orchestrator, conn):
    """ADR 0066 end to end: what a run at `private` kept is marked private; a later run that recalls it is at `private`
    from then, so it sends only to you, where before the recall it sent to anyone the gateway allows."""
    assistant = make("assistant", "write")
    allow(owner, agents.OWNER_ID, ME)
    allow(owner, assistant.id, "ana@x.org")
    assistant_at = account(owner, "assistant@", "agent", agent_id=assistant.id)["id"]
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    assert owner.patch(f"/ui/api/agents/{assistant.id}", json={"clearance": "private", "code": owner.code()}).status_code == 200
    run = run_as(app, owner, orchestrator, assistant)
    agents.taint(conn, run.run_id, 2, "Personal, a private vault")  # it read a private note
    assert run.post(f"{API}/memory", json={"text": "The merger closes on Friday"}).status_code == 201
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    assert [r[5] for r in records(conn)] == [2]

    run = run_as(app, owner, orchestrator, assistant)
    assert send(run, assistant_at, "ana@x.org").status_code == 200  # it read nothing yet
    assert recalled(run, "merger") == ["The merger closes on Friday"]
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == 2
    refused = send(run, assistant_at, "ana@x.org")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "level"
    assert send(run, assistant_at, ME).status_code == 200


def test_the_tools_answer_as_the_routes_do(owner, remote, mem, app, make):
    assistant = make("assistant", "write")
    failed, made = assistant.tool("remember", text="Owner's sister is called Eva")
    assert not failed and made["text"] == "Owner's sister is called Eva"
    assert assistant.tool("recall", query="sister", limit=5) == (False, assistant.get(f"{API}/memory", params={"query": "sister", "limit": 5}).json())
    failed, refused = assistant.tool("remember", text="")
    assert failed and refused["error"]["code"] == "invalid"


def test_with_honcho_down_the_tools_answer_503_the_run_goes_on_and_the_sync_log_says_why(owner, remote, mem, app, make, orchestrator):
    assistant = make("assistant", "write")
    run = run_as(app, owner, orchestrator, assistant)
    assert run.post(f"{API}/memory", json={"text": "kept"}).status_code == 201
    remote.down()
    for res in (run.post(f"{API}/memory", json={"text": "lost"}), run.get(f"{API}/memory", params={"query": "kept"})):
        assert res.status_code == 503 and res.json()["error"] == {"code": "memory_unavailable", "message": memory.DOWN}
    failed, answer = run.tool("recall", query="kept")
    assert failed and answer["error"]["code"] == "memory_unavailable"
    assert run.post(f"{API}/goals", json={"title": "Carry on", "horizon": "day", "date": "2026-10-20"}).status_code == 201
    errors = [r for r in log(owner, mem) if r["action"] == "memory"]
    assert [(r["trigger"], r["outcome"]) for r in errors] == [("agent", "error")] * 3
    assert errors[0]["message"] == "recall: honcho-api: connect error by assistant" and errors[-1]["message"].startswith("remember: ")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).json()["memory"] == {"remember": 1, "failed": 3}
    remote.up()
    assert assistant.get(f"{API}/memory", params={"query": "kept"}).json()["memories"][0]["text"] == "kept"


def test_without_a_working_integration_the_tools_say_memory_isnt_set_up(owner, remote, app, make):
    assistant = make("assistant", "write")
    res = assistant.post(f"{API}/memory", json={"text": "x"})
    assert res.status_code == 503 and res.json()["error"]["message"] == memory.NOT_SET_UP
    iid = connect(owner, remote)
    owner.patch(f"{INT}/{iid}", json={"enabled": False})
    assert assistant.get(f"{API}/memory", params={"query": "x"}).status_code == 503
    assert remote.conclusions == []


def test_each_call_is_in_its_runs_audit_and_an_agents_own_token_belongs_to_no_run(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "write")
    run = run_as(app, owner, orchestrator, assistant)
    run.post(f"{API}/memory", json={"text": "zebracorn"})
    run.get(f"{API}/memory", params={"query": "zebracorn"})
    run.tool("recall", query="two")
    assistant.get(f"{API}/memory", params={"query": "zebracorn"})
    shown = owner.get(f"/ui/api/agents/{assistant.id}/runs").json()["runs"][0]
    assert shown["memory"] == {"remember": 1, "recall": 2} and shown["gateway"] == {}
    rows = conn.execute("SELECT run_id, action, outcome, found FROM memory_log ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(run.run_id, "remember", "ok", None), (run.run_id, "recall", "ok", 1), (run.run_id, "recall", "ok", 1),
                                        (None, "recall", "ok", 1)]
    assert "zebracorn" not in str([dict(r) for r in conn.execute("SELECT * FROM memory_log")])  # what it asked or kept: Honcho's alone


# --- what loam remembers for an agent ----------------------------------------------------------------------------


def comment(client, goal_id: str, body: str, prefix: str = "/ui/api"):
    r = client.post(f"{prefix}/goals/{goal_id}/comments", json={"body_md": body})
    assert r.status_code == 201, r.text
    return r.json()


def test_your_message_and_your_comment_each_add_one_memory_to_the_right_agents_peer_and_a_runs_summary_none(owner, remote, mem, app, make,
                                                                                                orchestrator, conn):
    assistant, ben = make("assistant", "assigned", "write"), make("ben", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    assistant_at = ready(app, owner, "assistant@", "agent", agent_id=assistant.id)
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    message("1", ME, "Q3", "Here are the Q3 numbers, file them please", verified=True)
    message("2", "eve@x.org", "Q3", "Eve's numbers, not yours", verified=True)  # someone else's words: never a memory
    message("3", ME, "Fwd: Q3", "---------- Forwarded message ---------\nFrom: Ana\nAna's words", verified=True)  # nothing of yours
    pull(app, assistant_at)

    mine = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()  # assistant follows it
    said = comment(owner, mine["id"], "Use the new folder")
    theirs = ben.post(f"{API}/goals", json={"title": "Ben's", "horizon": "day", "date": "2026-10-20"}).json()
    comment(ben, theirs["id"], "@assistant noted", prefix=API)  # another agent's words reach assistant: no memory

    run = run_as(app, owner, orchestrator, assistant)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Filed the Q3 numbers"}).status_code == 200
    assert remote.conclusions == []  # none of that waited for Honcho
    for _ in range(2):  # the scheduler writes them at its next tick; a fresh loam's first goes to the night's dream
        drive(app, app.state.scheduler.tick())
        drive(app, app.state.scheduler.wait_idle())

    item = conn.execute("SELECT id FROM item WHERE remote_key = '1'").fetchone()[0]
    assert records(conn) == [(assistant.id, "message", None, item, None, 0, True, None), (assistant.id, "comment", None, None, said["id"], 0, True, None)]
    assert [(c["observer_id"], c["observed_id"], c["content"]) for c in remote.conclusions] == [
        (honcho.peer(assistant.id), "owner", "Your owner wrote to you: Here are the Q3 numbers, file them please"),
        (honcho.peer(assistant.id), "owner", f"Your owner commented on goal {mine['id']}: Use the new folder")]  # the summary: the run log's
    assert len(recalled(assistant, "Q3 numbers")) == 2 and recalled(ben, "Q3 numbers") == [] and episodes(conn) == []


def test_with_honcho_down_your_comment_and_a_runs_episode_still_succeed_at_once_and_go_once_it_is_back(owner, remote, mem, app, make,
                                                                                                        orchestrator, conn):
    assistant = make("assistant", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    run = run_as(app, owner, orchestrator, assistant)
    remote.down()
    asked = len(remote.requests)
    started = time.monotonic()
    comment(owner, mine["id"], "Keep it short")
    tell(run, "Planned the owner's day")
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Planned"}).status_code == 200
    assert time.monotonic() - started < 2 and len(remote.requests) == asked  # Honcho is never on their path

    memory.work(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "failing" and detail["log"][0]["action"] == "memory"
    assert detail["log"][0]["message"] == ("honcho-api: connect error; 1 memory waits to be tried again; 1 episode waits to be posted;"
                                           " 1 of your messages waits to be posted")
    assert memory.due(conn) == [] and len(remote.requests) == asked + 1  # it waits for the sync's backoff
    remote.up()
    sync(app, mem)
    assert memory.due(conn) == [mem]
    memory.work(app.state.integrations, mem)
    assert [c["content"] for c in remote.conclusions] == [f"Your owner commented on goal {mine['id']}: Keep it short"]
    assert [(m["peer_id"], m["content"]) for m in remote.messages] == [(honcho.peer(assistant.id), "Planned the owner's day"), ("owner", "Keep it short")]


def test_a_honcho_without_embeddings_fails_the_integration_and_what_waits_a_week_is_dropped(owner, remote, mem, app, make, orchestrator,
                                                                                              conn):
    assistant = make("assistant", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "First")
    remote.unembedded()  # 422 for every conclusion: not this memory's fault, so nothing is dropped
    memory.work(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "failing"
    assert detail["log"][0]["message"] == "honcho-api: the memory answered HTTP 422; 1 memory waits to be tried again; 1 of your messages waits to be posted"
    assert [r[7] for r in records(conn)] == ["Your owner commented on goal " + mine["id"] + ": First"]
    assert memory.purge(conn) == 0
    assert memory.purge(conn, datetime.now(UTC) + memory.KEEP + timedelta(minutes=1)) == 1 and records(conn) == []
    assert log(owner, mem)[0]["message"] == "1 memory and 1 of your messages not sent to Honcho within 7 days dropped"
    comment(owner, mine["id"], "Second")
    owner.delete(f"/ui/api/agents/{assistant.id}")
    assert records(conn) == [] and remote.conclusions == []  # an agent deleted: what waits for it never goes


def test_with_memory_off_loam_keeps_nothing(owner, remote, app, make, orchestrator, conn):
    assistant = make("assistant", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "No Honcho here")
    run = run_as(app, owner, orchestrator, assistant)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Done"}).status_code == 200
    assert records(conn) == []


def test_migration_38_keeps_the_sync_logs_ids_and_its_sequence(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=37) == 37
        c.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'x', 'read', 'x', 'x')")
        for _ in range(3):
            c.execute("INSERT INTO integration_log (integration_id, at, trigger, action, outcome) VALUES (1, 'x', 'manual', 'sync', 'ok')")
        c.execute("DELETE FROM integration_log WHERE id = 3")
        c.commit()
        assert db.migrate(c) >= 38
        assert [r[0] for r in c.execute("SELECT id FROM integration_log ORDER BY id")] == [1, 2]
        new = c.execute("INSERT INTO integration_log (integration_id, at, trigger, action, outcome) VALUES (1, 'x', 'agent', 'memory', 'error')").lastrowid
        assert new == 4  # 3 was handed out once: never again


def test_migration_79_keeps_every_memory_and_its_sequence_and_takes_the_source_chat(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=78) == 78
        for i, source in enumerate(("comment", "message", "run", "agent", "run")):
            c.execute("INSERT INTO memory (agent_id, conclusion_id, source, run_id, message_id, comment_id, restricted, created_at, text, backfill)"
                      " VALUES (?, ?, ?, 7, 8, 'c', 1, 'at', 'kept', 1)", (i, f"con-{i}", source))
        c.execute("DELETE FROM memory WHERE id = 5")
        c.commit()
        before = [{"level" if k == "restricted" else k: r[k] for k in r.keys()} for r in c.execute("SELECT * FROM memory ORDER BY id")]
        assert db.migrate(c) >= 79
        after = [{k: r[k] for k in r.keys() if k != "conversation_id"} for r in c.execute("SELECT * FROM memory ORDER BY id")]
        assert after == before  # beside the new conversation_id; its mark a level since 130
        assert c.execute("SELECT count(*) FROM pragma_index_list('memory') WHERE origin = 'c'").fetchone()[0] == 2  # its indexes are back
        assert c.execute("INSERT INTO memory (agent_id, source, level, created_at, conversation_id) VALUES (1, 'chat', 0, 'x', 'C')").lastrowid == 6  # 5 was handed out once


# --- what the agents remember about you, on User & Memory ------------------------------------------------------


def listed(owner, **params) -> dict:
    r = owner.get("/ui/api/memories", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def tab(owner, agent_id: int, page: int = 1) -> dict:
    """User & Memory filtered to one agent: what its Memory tab was."""
    return listed(owner, agent=agent_id, page=page)


def summary(owner) -> dict:
    r = owner.get("/ui/api/memories/summary")
    assert r.status_code == 200, r.text
    return r.json()


def in_honcho(remote, agent) -> list[str]:
    return [c["content"] for c in remote.conclusions if c["observer_id"] == honcho.peer(agent.id)]


def test_the_memory_tab_lists_an_agents_memories_newest_first_with_their_source_and_mark(owner, remote, mem, app, make, conn,
                                                                                          monkeypatch):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    remote.conclude(honcho.peer(assistant.id), "Kept earlier")  # no record: restricted, source unknown
    made = assistant.post(f"{API}/memory", json={"text": "Owner likes tea"}).json()
    ben.post(f"{API}/memory", json={"text": "Ben's own"})
    said = comment(owner, mine["id"], "Use the new folder")  # waits for the job
    shown = tab(owner, assistant.id)
    assert shown["total"] == 3 and shown["next"] is None
    assert [(m["text"], m["source"], m["restricted"], m["waiting"]) for m in shown["memories"]] == [
        (f"Your owner commented on goal {mine['id']}: Use the new folder", "comment", False, True),
        ("Owner likes tea", "agent", False, False), ("Kept earlier", None, True, False)]
    waiting, kept, before = shown["memories"]
    assert waiting["id"] is None and waiting["comment_id"] == said["id"] and isinstance(waiting["record_id"], int)
    assert kept["id"] == made["id"] and kept["created_at"] == made["created_at"] and before["record_id"] is None
    assert [m["text"] for m in tab(owner, ben.id)["memories"]] == ["Ben's own"]
    memory.work(app.state.integrations, mem)
    assert tab(owner, assistant.id)["memories"][0]["waiting"] is False
    assert len(remote.conclusions) == 4

    monkeypatch.setattr(memory, "PAGE", 2)  # a page at a time
    first, second = tab(owner, assistant.id), tab(owner, assistant.id, 2)
    assert (first["total"], first["next"]) == (3, 2) and len(first["memories"]) == 2 and second["next"] is None
    assert [m["text"] for m in second["memories"]] == ["Kept earlier"]
    remote.leak = True  # a Honcho listing every agent's: loam still shows only assistant's
    assert "Ben's own" not in str(tab(owner, assistant.id)) + str(tab(owner, assistant.id, 2))


def test_a_page_of_memories_holds_20_and_a_search_up_to_50(owner, remote, mem, make):
    """memory.PAGE is a log list's page, 20; the paging stays Honcho's page number. A search isn't paged: it
    answers up to memory.SEARCH, 50, which loam memory-eval reads too."""
    assistant = make("assistant", "write")
    for i in range(25):
        remote.conclude(honcho.peer(assistant.id), f"Fact {i}")
    first, second = tab(owner, assistant.id), tab(owner, assistant.id, 2)
    assert (len(first["memories"]), first["next"], first["total"]) == (20, 2, 25)
    assert (len(second["memories"]), second["next"]) == (5, None)
    assert len(listed(owner, agent=assistant.id, q="Fact")["memories"]) == 25


def test_about_you_lists_every_agents_memories_and_leaves_out_foreign_observers(owner, remote, mem, app, make, conn):
    assistant, ben, gone = make("assistant", "write"), make("ben", "write"), make("gone", "write")
    assistant.post(f"{API}/memory", json={"text": "Owner likes tea"})
    gone.post(f"{API}/memory", json={"text": "A deleted agent's"})
    ben.post(f"{API}/memory", json={"text": "Ben's own"})
    owner.delete(f"/ui/api/agents/{gone.id}")  # its peer stays until the job empties it
    remote.conclude("hermes-peer", "Another client's")  # in loam's workspace, about you, by a peer that isn't an agent's
    remote.conclude("agent-999", "No agent of this loam")
    remote.conclude(honcho.peer(assistant.id), "About someone else", observed="someone")
    shown = listed(owner)
    assert [(m["text"], m["agent_id"]) for m in shown["memories"]] == [("Ben's own", ben.id), ("Owner likes tea", assistant.id)]  # newest first
    assert shown["total"] == 2 and shown["next"] is None
    remote.leak = True  # a Honcho answering with every pair: loam still leaves them out
    assert [m["text"] for m in listed(owner)["memories"]] == ["Ben's own", "Owner likes tea"]
    assert owner.get("/ui/api/memories", params={"agent": 999}).status_code == 404


def test_about_you_filters_by_agent_and_source(owner, remote, mem, app, make, conn, monkeypatch):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    remote.conclude(honcho.peer(assistant.id), "Kept earlier")  # no record: source unknown
    assistant.post(f"{API}/memory", json={"text": "Owner likes tea"})
    said = comment(owner, mine["id"], "Use the new folder")
    memory.work(app.state.integrations, mem)
    ben.post(f"{API}/memory", json={"text": "Ben's own"})
    texts = lambda **p: [m["text"] for m in listed(owner, **p)["memories"]]  # noqa: E731
    assert texts(agent=ben.id) == ["Ben's own"]
    assert texts(source="agent") == ["Ben's own", "Owner likes tea"]
    assert texts(source="agent", agent=assistant.id) == ["Owner likes tea"]
    assert texts(source="unknown") == ["Kept earlier"]
    on_comment = listed(owner, source="comment")
    assert [(m["text"], m["comment_id"], m["goal_id"]) for m in on_comment["memories"]] == [
        (f"Your owner commented on goal {mine['id']}: Use the new folder", said["id"], mine["id"])]  # with its goal, to link to
    assert on_comment["total"] is None  # Honcho can't count by loam's record
    assert texts(source="message") == [] and texts(source="run") == []
    assert owner.get("/ui/api/memories", params={"source": "elsewhere"}).status_code == 422

    monkeypatch.setattr(memory, "PAGE", 1)  # a source filter reads on through Honcho's pages to fill one of its own
    first = listed(owner, source="unknown")
    assert [m["text"] for m in first["memories"]] == ["Kept earlier"] and first["next"] is None
    monkeypatch.setattr(memory, "SCAN", 2)  # but no further than SCAN of them: the rest is the next page's
    first = listed(owner, source="unknown")
    assert first["memories"] == [] and first["next"] == 3
    assert [m["text"] for m in listed(owner, source="unknown", page=3)["memories"]] == ["Kept earlier"]


def test_about_you_searches_each_agent_asked_for_and_merges_them_by_rank(owner, remote, mem, app, make):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    for text in ("Owner drinks tea at nine", "Owner walks the dog", "Owner likes green tea and tea cakes"):
        assistant.post(f"{API}/memory", json={"text": text})
    ben.post(f"{API}/memory", json={"text": "Owner buys tea on Fridays"})
    remote.conclude("hermes-peer", "Owner tea tea tea")  # never asked for
    found = listed(owner, q="tea")["memories"]
    assert [(m["text"], m["agent_id"]) for m in found] == [  # each one's best (agents by name), then each one's next…
        ("Owner likes green tea and tea cakes", assistant.id), ("Owner buys tea on Fridays", ben.id), ("Owner drinks tea at nine", assistant.id),
        ("Owner walks the dog", assistant.id)]  # Honcho's closest, however far
    assert [m["text"] for m in listed(owner, q="tea", agent=ben.id)["memories"]] == ["Owner buys tea on Fridays"]
    queried = [b for m, p, b in remote.requests if p.endswith("/conclusions/query") and b["query"] == "tea"]
    assert {q["filters"]["observer_id"] for q in queried} == {honcho.peer(assistant.id), honcho.peer(ben.id), "owner"}  # and yours
    assert owner.get("/ui/api/memories", params={"q": ""}).status_code == 422


def test_about_you_counts_each_agents_memories_and_those_made_each_week(owner, remote, mem, app, make, conn):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    now = datetime.now(UTC)
    for days in (1, 2, 9, 100):  # this week twice, last week, and before the strip
        remote.conclude(honcho.peer(assistant.id), f"{days} days ago", at=now - timedelta(days=days))
    remote.conclude(honcho.peer(ben.id), "Ben's", at=now - timedelta(days=80))  # 11 weeks ago and a bit: the strip's first
    remote.conclude("hermes-peer", "Another client's", at=now - timedelta(days=1))
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Waits")  # made now, still waiting: counted too
    got = summary(owner)
    assert got["agents"] == [{"id": assistant.id, "name": "assistant", "memories": 5, "deleting": False},
                             {"id": ben.id, "name": "ben", "memories": 1, "deleting": False}]
    assert len(got["weeks"]) == 12 and [w["memories"] for w in got["weeks"]] == [1] + [0] * 9 + [1, 3]
    assert got["weeks"][0]["since"] < got["weeks"][-1]["since"]  # oldest first
    remote.down()
    assert owner.get("/ui/api/memories/summary").json()["error"]["code"] == "memory_unavailable"


def test_delete_one_memory_in_honcho_and_in_loam(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    before = remote.conclude(honcho.peer(assistant.id), "Kept earlier")
    made = assistant.post(f"{API}/memory", json={"text": "Owner likes tea"}).json()
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Waits")
    assert owner.delete(f"/ui/api/agents/{assistant.id}/memories/{made['id']}").status_code == 204
    assert in_honcho(remote, assistant) == ["Kept earlier"]
    assert conn.execute("SELECT count(*) FROM memory WHERE conclusion_id IS NOT NULL").fetchone()[0] == 0
    assert owner.delete(f"/ui/api/agents/{assistant.id}/memories/{before['id']}").status_code == 204  # no record: Honcho says it's assistant's
    assert in_honcho(remote, assistant) == []
    waiting = tab(owner, assistant.id)["memories"][0]
    asked = len(remote.requests)
    assert owner.delete(f"/ui/api/agents/{assistant.id}/memories/waiting/{waiting['record_id']}").status_code == 204
    assert len(remote.requests) == asked and records(conn) == []  # loam's alone
    assert owner.delete(f"/ui/api/agents/{assistant.id}/memories/waiting/{waiting['record_id']}").status_code == 404
    assert owner.delete(f"/ui/api/agents/{assistant.id}/memories/{made['id']}").status_code == 404  # gone: nothing of assistant's by that id
    assert tab(owner, assistant.id) == {"memories": [], "sessions": [], "next": None, "total": 0}


def test_the_ownership_check_refuses_deleting_another_agents_memory(owner, remote, mem, app, make, conn):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant's"})
    recorded = ben.post(f"{API}/memory", json={"text": "Ben's"}).json()
    bare = remote.conclude(honcho.peer(ben.id), "Ben's, earlier")
    other = remote.conclude("hermes-peer", "Someone else's", observed="someone")  # another client's, in the workspace
    remote.leak = True  # even a Honcho answering with any pair
    for cid in (recorded["id"], bare["id"], other["id"]):
        refused = owner.delete(f"/ui/api/agents/{assistant.id}/memories/{cid}")
        assert refused.status_code == 404 and refused.json()["error"]["message"] == "No such memory of this agent"
    assert not [p for m, p, _ in remote.requests if m == "DELETE"] and len(remote.conclusions) == 4
    assert [r[0] for r in conn.execute("SELECT agent_id FROM memory ORDER BY id")] == [assistant.id, ben.id]
    reader = make("reader", "read", "write")  # no token reaches User & Memory's lists, whatever its scopes
    for path in (f"{API}/memories", f"{API}/memories/summary"):
        refused = reader.get(path)
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "owner_only"), path
    assert TestClient(app, base_url=BASE).get("/ui/api/memories").status_code == 401  # nor anyone without your session
    assert assistant.delete(f"{API}/agents/{ben.id}/memories/{recorded['id']}").status_code == 403


def test_delete_all_deletes_every_memory_of_the_agent_with_and_without_a_record(owner, remote, mem, app, make, conn, monkeypatch):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    for i in range(3):
        assistant.post(f"{API}/memory", json={"text": f"Assistant's {i}"})
        remote.conclude(honcho.peer(assistant.id), f"Assistant's earlier, {i}")
    ben.post(f"{API}/memory", json={"text": "Ben's"})
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Waits")
    monkeypatch.setattr(honcho, "PAGE_MAX", 2)  # every page of them
    remote.down()  # the memory job does it, so Honcho needn't be up
    asked = len(remote.requests)
    r = owner.delete(f"/ui/api/agents/{assistant.id}/memories")
    assert r.status_code == 202 and r.json() == {"status": "deleting"} and len(remote.requests) == asked
    assert conn.execute("SELECT count(*) FROM memory WHERE conclusion_id IS NULL").fetchone()[0] == 0  # what waited: at once
    memory.work(app.state.integrations, mem)
    assert len(in_honcho(remote, assistant)) == 6
    remote.up()
    sync(app, mem)
    shown = tab(owner, assistant.id)
    assert shown["total"] == 6 and [(a["id"], a["deleting"]) for a in summary(owner)["agents"]] == [(assistant.id, True), (ben.id, False)]
    # still there, and User & Memory says they're going
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and in_honcho(remote, ben) == ["Ben's"]
    assert [r[0] for r in conn.execute("SELECT agent_id FROM memory")] == [ben.id]
    assert tab(owner, assistant.id) == {"memories": [], "sessions": [], "next": None, "total": 0}
    assistant.post(f"{API}/memory", json={"text": "After"})  # its memory goes on
    assert [m["text"] for m in tab(owner, assistant.id)["memories"]] == ["After"]


def test_the_job_keeps_to_its_time_and_gives_up_on_a_honcho_that_wont_delete(owner, remote, mem, app, make, conn, monkeypatch):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant's"})
    owner.delete(f"/ui/api/agents/{assistant.id}")
    stop = threading.Event()
    stop.set()
    asked = len(remote.requests)
    memory.work(app.state.integrations, mem, stop)  # out of time before the first agent: no list
    assert len(remote.requests) == asked and memory.due(conn) == [mem] and log(owner, mem)[0]["outcome"] != "warning"
    forget = honcho.Honcho.forget
    monkeypatch.setattr(honcho.Honcho, "forget", lambda self, ctx, cid: None)  # it answers, and keeps it
    memory.work(app.state.integrations, mem)
    assert len([p for _, p, _ in remote.requests[asked:] if p.endswith("/list")]) == memory.SWEEP_PAGES
    assert memory.due(conn) == [mem]  # not done: tried again next time, and the sync log says so
    said = log(owner, mem)[0]
    assert (said["outcome"], said["message"]) == ("warning", f"Honcho still lists memories of agent {assistant.id} after {memory.SWEEP_PAGES} pages deleted: tried again next time")
    memory.work(app.state.integrations, mem)  # capped again: once between two syncs, so it doesn't fill the log
    assert [e["message"] for e in log(owner, mem)].count(said["message"]) == 1
    monkeypatch.setattr(honcho.Honcho, "forget", forget)
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and memory.due(conn) == []


def test_a_delete_all_failing_midway_still_drops_loams_record_of_each_memory_it_deleted(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    made = [assistant.post(f"{API}/memory", json={"text": f"Assistant's {i}"}).json()["id"] for i in range(3)]
    owner.delete(f"/ui/api/agents/{assistant.id}/memories")
    deletes = []

    def second_delete(r: httpx.Request) -> bool:
        deletes.extend([r] if r.method == "DELETE" else [])
        return r.method == "DELETE" and len(deletes) == 2
    fail_honcho(app, remote, second_delete)
    memory.work(app.state.integrations, mem)  # newest first: the first DELETE goes, the second answers 500
    assert owner.get(f"{INT}/{mem}").json()["health"] == "failing"
    assert in_honcho(remote, assistant) == ["Assistant's 0", "Assistant's 1"]
    assert [r[0] for r in conn.execute("SELECT conclusion_id FROM memory ORDER BY id")] == made[:2]


def test_deleting_an_agent_empties_its_peer_without_waiting_for_honcho(owner, remote, mem, app, make, conn):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant's"})
    remote.conclude(honcho.peer(assistant.id), "Assistant's earlier")
    ben.post(f"{API}/memory", json={"text": "Ben's"})
    asked = len(remote.requests)
    assert owner.delete(f"/ui/api/agents/{assistant.id}").status_code == 204
    assert len(remote.requests) == asked and [r[0] for r in conn.execute("SELECT agent_id FROM memory")] == [ben.id]
    assert memory.due(conn) == [mem]
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and in_honcho(remote, ben) == ["Ben's"] and memory.due(conn) == []
    assert conn.execute("SELECT forget_memory FROM agent WHERE id = ?", (assistant.id,)).fetchone()[0] == 0
    assert owner.get("/ui/api/memories", params={"agent": assistant.id}).status_code == 404  # a deleted agent has none to list
    new = make("assistant", "write")  # the name again: a new id, a new peer, none of the old memories
    assert new.id != assistant.id and tab(owner, new.id)["total"] == 0


def test_an_agent_deleted_while_honcho_is_down_has_its_memories_deleted_once_honcho_is_back(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant's"})
    remote.conclude(honcho.peer(assistant.id), "Assistant's earlier")
    remote.down()
    started = time.monotonic()
    assert owner.delete(f"/ui/api/agents/{assistant.id}").status_code == 204
    assert time.monotonic() - started < 2
    memory.work(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "failing"
    assert detail["log"][0]["message"] == "honcho-api: connect error; the memories of 1 agent wait to be deleted"
    assert memory.due(conn) == [] and len(in_honcho(remote, assistant)) == 2  # it waits for the sync's backoff
    remote.up()
    sync(app, mem)
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and memory.due(conn) == []


def deleting(remote, conn, agent_id: int, then=lambda: None, lost: bool = False) -> httpx.MockTransport:
    """The fake, but the agent is deleted while Honcho makes its next conclusion, as it might be mid-request, and
    `then` runs before Honcho makes it; `lost`: Honcho makes it, and its answer never comes."""
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/conclusions") and conn.execute("SELECT deleted_at IS NULL FROM agent WHERE id = ?", (agent_id,)).fetchone()[0]:
            agents.delete(conn, agent_id)
            then()
            answer = remote._handle(request)
            if lost:
                raise httpx.ReadTimeout("lost")
            return answer
        return remote._handle(request)
    return httpx.MockTransport(handle)


def test_an_agent_deleted_while_the_job_writes_its_memory_leaves_nothing_in_honcho(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Written as assistant goes")
    remote.workspaces.clear()
    remote.peers.clear()  # so the job's remember makes assistant's peer again, as `ensure` does
    app.state.integrations.transport = deleting(remote, conn, assistant.id)
    memory.work(app.state.integrations, mem)
    assert (WORKSPACE, honcho.peer(assistant.id)) in remote.peers and in_honcho(remote, assistant) == []  # its peer stays, empty
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and records(conn) == [] and memory.due(conn) == []


def test_an_agent_deleted_while_honcho_answers_its_remember_leaves_nothing_in_honcho(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Before"})
    # The job deletes assistant's memories before Honcho has made the new one: the remember asks again.
    app.state.integrations.transport = deleting(remote, conn, assistant.id, lambda: memory.work(app.state.integrations, mem))
    assert assistant.post(f"{API}/memory", json={"text": "Said as it went"}).status_code == 201
    assert in_honcho(remote, assistant) == ["Said as it went"] and memory.due(conn) == [mem]
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and records(conn) == [] and memory.due(conn) == []


def test_a_remember_whose_answer_is_lost_for_an_agent_deleted_meanwhile_leaves_nothing_in_honcho(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Before"})
    app.state.integrations.transport = deleting(remote, conn, assistant.id, lambda: memory.work(app.state.integrations, mem), lost=True)
    assert assistant.post(f"{API}/memory", json={"text": "Made, its answer lost"}).status_code == 503
    assert in_honcho(remote, assistant) == ["Made, its answer lost"] and memory.due(conn) == [mem]
    memory.work(app.state.integrations, mem)
    assert in_honcho(remote, assistant) == [] and memory.due(conn) == []


def test_a_memory_deleted_on_the_tab_while_the_job_writes_it_is_deleted_in_honcho_too(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Deleted as it goes")
    waiting = tab(owner, assistant.id)["memories"][0]

    deleted = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/conclusions") and not deleted:
            deleted.append(owner.delete(f"/ui/api/agents/{assistant.id}/memories/waiting/{waiting['record_id']}").status_code)
        return remote._handle(request)
    app.state.integrations.transport = httpx.MockTransport(handle)
    memory.work(app.state.integrations, mem)
    assert deleted == [204] and remote.made == 1 and in_honcho(remote, assistant) == [] and records(conn) == []
    assert owner.get(f"{INT}/{mem}").json()["health"] == "ok"


def test_with_honcho_down_or_not_set_up_the_tab_says_so_and_nothing_else_breaks(owner, remote, app, make, conn):
    assistant = make("assistant", "write")
    listing = f"/ui/api/memories?agent={assistant.id}"
    for r in (owner.get(listing), owner.get("/ui/api/memories"), owner.get("/ui/api/memories/summary"),
              owner.delete(f"/ui/api/agents/{assistant.id}/memories"), owner.delete(f"/ui/api/agents/{assistant.id}/memories/c00001")):
        assert r.status_code == 503 and r.json()["error"] == {"code": "memory_unavailable", "message": memory.OFF}
    mem = connect(owner, remote)
    remote.down()
    for r in (owner.get(listing), owner.get("/ui/api/memories/summary"), owner.delete(f"/ui/api/agents/{assistant.id}/memories/c00001")):
        assert r.status_code == 503
        assert r.json()["error"]["message"] == "Honcho is unavailable: honcho-api: connect error. Settings → Sources says more."
    remote.up()
    remote.unauthorized()
    assert "access refused" in owner.get(listing).json()["error"]["message"]
    assert KEY not in owner.get(listing).text
    for path in ("", "/versions", "/runs", "/tokens"):
        assert owner.get(f"/ui/api/agents/{assistant.id}{path}").status_code == 200
    assert owner.get(f"{INT}/{mem}").json()["health"] == "ok"  # your look at the tab doesn't fail the integration


def test_migration_40_has_agents_deleted_before_it_forget_their_memories(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=39) == 39
        for name, deleted in (("gone", "2026-10-01T00:00:00.000Z"), ("here", None)):
            c.execute("INSERT INTO agent (name, can_read, can_write, created_at, modified_at, deleted_at) VALUES (?, 0, 1, 'x', 'x', ?)",
                      (name, deleted))
        c.commit()
        assert db.migrate(c) >= 40
        assert [tuple(r) for r in c.execute("SELECT name, forget_memory FROM agent ORDER BY id")] == [("gone", 1), ("here", 0)]


# --- your words, as messages in sessions, and the shared view (ADR 0032) -------------------------------------------

LONG = " ".join(["Mira plays volleyball on Tuesdays."] * 70)  # some 560 tokens: past the fake deriver's 512-token batch
DERIVED = "owner: Mira plays volleyball on Tuesdays."  # what the fake deriver concludes from LONG


def words(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT ref, session, source, message_id, comment_id, goal_id, level, honcho_id IS NOT NULL,"
                                           " text FROM memory_message ORDER BY id")]


def settings_of(owner, iid, **changes) -> None:
    """Settings → Sources → Memory, changed and saved: a change syncs at once."""
    config = owner.get(f"{INT}/{iid}").json()["config"] | changes
    assert owner.patch(f"{INT}/{iid}", json={"code": owner.code(), "config": config}).status_code == 200
    drive(owner.app, owner.app.state.scheduler.wait_idle())


def concluded(app, mem, conn) -> None:
    """Honcho has concluded something from your words, as loam has seen: words long enough for the fake deriver,
    posted by the job, which then sees the conclusion citing them."""
    with db.write(conn):
        conn.execute("INSERT INTO memory_message (ref, session, source, level, created_at, kept_at, text) VALUES ('comment:seed',"
                     " 'goal-seed', 'comment', 0, ?, ?, ?)", (memory._iso(), memory._iso(), LONG))
    memory.work(app.state.integrations, mem)
    assert memory.derived(conn)


def test_your_words_go_to_honcho_once_each_as_your_messages_in_the_goals_and_the_conversations_session(owner, remote, mem, app, make,
                                                                                                         conn):
    assistant, ben = make("assistant", "assigned", "write"), make("ben", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    assistant_at = ready(app, owner, "assistant@", "agent", agent_id=assistant.id)
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    message("1", ME, "Q3 for Ana", "Here are the Q3 numbers, file them please", verified=True, conversation="thread-q3")
    message("2", "eve@x.org", "Q3", "Eve's numbers, not yours", verified=True)  # someone else's words: never
    pull(app, assistant_at)
    mine = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()
    said = comment(owner, mine["id"], "@ben Use the new folder")  # reaches assistant (she follows it) and ben (mentioned): posted once
    theirs = ben.post(f"{API}/goals", json={"title": "Ben's", "horizon": "day", "date": "2026-10-20"}).json()
    comment(ben, theirs["id"], "@assistant noted", prefix=API)  # another agent's words reach assistant: never yours
    assert remote.messages == []  # none of that waited for Honcho
    memory.work(app.state.integrations, mem)

    item = conn.execute("SELECT id, starts_at FROM item WHERE remote_key = '1'").fetchone()
    conversation = memory.session("conversation", f"{assistant_at}:thread-q3")
    assert conversation.startswith("conversation-") and len(conversation) == len("conversation-") + 32  # hashed: a thread id isn't a name
    assert [(m["session_id"], m["peer_id"], m["content"], m["metadata"]) for m in remote.messages] == [
        (conversation, "owner", "Here are the Q3 numbers, file them please", {"source": "message", "item": item["id"], "restricted": False}),
        (f"goal-{mine['id']}", "owner", "@ben Use the new folder", {"source": "comment", "goal": mine["id"], "comment": said["id"], "restricted": False})]
    # Dated when you wrote them, which the deriver writes relative dates out from: the message's date, the comment's.
    assert [m["created_at"] for m in remote.messages] == [item["starts_at"], said["created_at"]]
    assert words(conn) == [("message:fake:<1@fake>", conversation, "message", item["id"], None, None, 0, 1, None),
                           (f"comment:{said['id']}", f"goal-{mine['id']}", "comment", None, said["id"], mine["id"], 0, 1, None)]
    # A message keeps the resource it arrived in, by which search_episodes judges who may find it
    assert [tuple(r) for r in conn.execute("SELECT source, source_id FROM memory_message ORDER BY id")] == [
        ("message", conn.execute("SELECT source_id FROM item WHERE id = ?", (item["id"],)).fetchone()[0]), ("comment", None)]
    # Unrestricted, both keep their own memories of your words, as before.
    assert sorted((r[0], r[1]) for r in records(conn)) == sorted([(assistant.id, "message"), (assistant.id, "comment"), (ben.id, "comment")])
    # No session or peer of loam's own is named as the memory check's are: it sweeps those.
    assert not [p for _, p, b in remote.requests if "memory-check-" in p + json.dumps(b)]
    assert not [s for _, s in remote.sessions if s.startswith("memory-check-")] and not [p for _, p in remote.peers if p.startswith("memory-check-")]


def test_the_same_message_on_two_accounts_is_posted_once_and_a_private_one_marks_it(owner, remote, mem, app, make, conn):
    assistant, ben = make("assistant", "assigned", "write"), make("ben", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    assistant_at = ready(app, owner, "assistant@", "agent", agent_id=assistant.id)
    ben_at = ready(app, owner, "ben@", "agent", agent_id=ben.id, level="restricted")
    for agent, acct in ((assistant, assistant_at), (ben, ben_at)):
        assert grant(owner, agent, {"account_id": acct, "level": "send"}).status_code == 200
    message("1", ME, "Plans", "The offer for the flat goes in on Friday", verified=True)  # to both mailboxes: one Message-ID
    pull(app, assistant_at)
    pull(app, ben_at)
    assert [(w[0], w[6]) for w in words(conn)] == [("message:fake:<1@fake>", 1)]  # once, and private as one of its accounts is


def test_your_comment_posts_your_own_words_never_what_it_quotes(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "assigned", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "> Assistant wrote: the venue is booked\nfor Friday, she says\n\nGood, then keep Friday.\n> and this")
    comment(owner, mine["id"], "> Only a quote of Assistant's\n>\n> nothing of mine")  # nothing left: nothing kept
    assert [w[8] for w in words(conn)] == ["Good, then keep Friday."]
    assert [r[7] for r in records(conn)] == [f"Your owner commented on goal {mine['id']}: Good, then keep Friday."]
    assert comments.own_words("> a\nlazy\n\n mine \n  > b") == "mine"


F = "`" * 3


@pytest.mark.parametrize("body, mine", [
    ("> quote\n- my point", "- my point"),  # a list item ends a quote's lazy continuation
    ("> quote\n# heading", "# heading"),  # so does a heading
    (f"> quote\n{F}\ncode\n{F}", f"{F}\ncode\n{F}"),  # and a fence
    ("> quote\n<div>mine</div>", "<div>mine</div>"),  # and HTML
    (f"Run this:\n{F}sh\n> echo hi\nmore code\n{F}\nthanks", f"Run this:\n{F}sh\n> echo hi\nmore code\n{F}\nthanks"),  # a fence is yours, `>` or not
    (f"~~~~\n> in a fence\n~~~\nstill in it\n~~~~\n> quoted", "~~~~\n> in a fence\n~~~\nstill in it\n~~~~"),  # closed by its own kind and length
    ("- > quoted in list\n- mine", "- mine"),  # a list item that opens with a quote is one
    ("1. > quoted\n2) mine", "2) mine"),
    ("> only\n>\n> quotes", ""),
])
def test_own_words_keeps_what_you_wrote_and_drops_what_you_quote(body, mine):
    assert comments.own_words(body) == mine


def test_your_comment_on_a_goal_restricted_material_is_on_is_restricted_and_so_is_its_session(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "read", "write")  # assistant reads every goal: what she writes is marked
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Before anything restricted")
    memory.work(app.state.integrations, mem)
    first = remote.messages[0]["id"]
    assert memory.clear_words(conn, [first]) == {first}
    comment(assistant, mine["id"], "From the private goal: the budget is 410k", prefix=API)  # restricted
    comment(owner, mine["id"], "Then keep it under 400k")  # may answer it
    assert [(w[8], w[6]) for w in words(conn)] == [(None, 0), ("Then keep it under 400k", 1)]
    assert memory.clear_words(conn, [first]) == set()  # its session is restricted now: the earlier message's conclusions too


def test_until_honcho_concludes_from_your_words_a_restricted_agent_keeps_its_own_copy(owner, remote, mem, app, make, conn, orchestrator):
    assistant, ben = make("assistant", "read", "write"), make("ben", "write")  # assistant reads every goal: restricted by her access
    theirs = ben.post(f"{API}/goals", json={"title": "Volleyball", "horizon": "day", "date": "2026-10-20"}).json()  # ben follows it
    comment(owner, theirs["id"], f"{LONG} @assistant")  # reaches both
    assert sorted(r[0] for r in records(conn)) == sorted([assistant.id, ben.id])  # nothing concluded from your words yet: assistant keeps hers
    memory.work(app.state.integrations, mem)  # posts it; the fake deriver concludes at once; the job sees it
    derived = [c for c in remote.conclusions if c["observer_id"] == "owner"]
    assert [(c["observed_id"], c["content"], c["source_message_ids"]) for c in derived] == [("owner", DERIVED, [remote.messages[0]["id"]])]
    assert memory.derived(conn) and [w[0] for w in words(conn) if w[7]] == [f"comment:{conn.execute('SELECT id FROM comment').fetchone()[0]}"]
    comment(owner, theirs["id"], "Training moves to Wednesdays @assistant")
    assert [r[0] for r in records(conn)][2:] == [ben.id]  # from now on assistant reads the shared view instead


def test_honcho_concluding_nothing_from_your_words_for_a_day_is_said_in_the_sync_log(owner, remote, mem, app, make, conn):
    remote.llm = False  # the deriver takes your messages and concludes nothing, as with no LLM configured in Honcho
    assistant = make("assistant", "read", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], LONG)
    memory.work(app.state.integrations, mem)
    assert not memory.derived(conn) and not [r for r in log(owner, mem) if r["outcome"] == "warning"]  # posted just now: not yet
    with db.write(conn):
        conn.execute("UPDATE memory_message SET kept_at = ?", (memory._iso(datetime.now(UTC) - memory.SILENT - timedelta(minutes=1)),))
    for text in ("Second", "Third"):  # each makes a memory of assistant's own (still), so the job runs
        comment(owner, mine["id"], text)
        memory.work(app.state.integrations, mem)
    warned = [r["message"] for r in log(owner, mem) if r["outcome"] == "warning"]
    assert warned == ["Honcho has concluded nothing from your words of the last 7 days: 1 of your messages posted over a day ago. Does"
                      " its deriver run, with an LLM configured? Until it does, agents cleared for your profile keep their own memory"
                      " of your words"]  # once
    assert len([r for r in records(conn) if r[0] == assistant.id]) == 3  # and she did


def test_an_old_date_on_your_words_neither_purges_them_nor_says_honcho_is_silent(owner, remote, mem, app, make, conn):
    """A mailbox catching up after a week: its messages' dates are a week old, but loam kept them just now."""
    remote.llm = False
    assistant = make("assistant", "read", "write")
    with db.write(conn):
        memory.yours(conn, [assistant.id], "message", LONG, False, ref="message:fake:<old@fake>", session="conversation-old", said="",
                     at="2026-10-01T09:00:00.000Z")
    assert memory.purge(conn) == 0 and [w[8] is not None for w in words(conn)] == [True]  # kept just now: nothing is dropped
    memory.work(app.state.integrations, mem)
    assert remote.messages[0]["created_at"] == "2026-10-01T09:00:00.000Z"  # Honcho still gets the sender's date
    assert not [r for r in log(owner, mem) if r["outcome"] == "warning"]


def test_honcho_concluding_once_is_no_proof_for_good_and_a_failing_look_is_only_a_warning(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "read", "write")
    concluded(app, mem, conn)
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "First")
    assert records(conn) == []  # concluded lately: assistant reads the shared view
    with db.write(conn):  # a week later Honcho's LLM key has expired: nothing it concluded cites what you wrote lately
        conn.execute("UPDATE memory_message SET kept_at = ?", (memory._iso(datetime.now(UTC) - memory.RECENT - timedelta(minutes=1)),))
    assert not memory.derived(conn)
    comment(owner, mine["id"], "Second")
    assert [r[7] for r in records(conn)] == [f"Your owner commented on goal {mine['id']}: Second"]  # her own copy again
    fail_honcho(app, remote, lambda r: r.url.path.endswith("/conclusions/list"))  # the look fails: said, nothing more
    memory.work(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "ok" and [r["message"] for r in detail["log"] if r["outcome"] == "warning"] == [
        "Couldn't ask Honcho whether it concludes from your words: honcho-api: HTTP 500"]
    assert [w[7] for w in words(conn)] == [1, 1, 1]  # all posted all the same


def test_your_comment_on_one_occurrence_is_restricted_by_restricted_material_on_another(owner, remote, mem, app, make, conn, monkeypatch):
    root = "01JC0000000000000000000000"
    with db.write(conn):
        conn.execute("INSERT INTO comment (id, goal_id, author_id, body_md, created_at, level) VALUES ('c1', ?, 1, 'x', ?, 1)",
                     (f"recurrence:{root}:2026-11-01", "2026-11-01T09:00:00.000Z"))
        conn.execute("INSERT INTO goal (id, title, horizon, period_start, created_at, modified_at) VALUES (?, 'x', 'day', '2026-11-01', 'x', 'x')",
                     ("01JC0000000000000000000001",))
    assert comments.restricted_thread(conn, f"recurrence:{root}:2026-11-08") and comments.restricted_thread(conn, root)
    assert not comments.restricted_thread(conn, "01JC0000000000000000000001")
    assert comments.restricted_thread(conn, "01JC0000000000000000000002") == 2  # a goal loam can't find: #private, failing closed
    # Asked only when your comment reached an agent and memory is on: never a scan for every comment.
    assistant = make("assistant", "assigned", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    asked = []
    monkeypatch.setattr(comments, "restricted_thread", lambda *a: asked.append(a) or False)
    comment(owner, owner.post("/ui/api/goals", json={"title": "Nobody's", "horizon": "day", "date": "2026-10-20"}).json()["id"], "Alone")
    assert asked == []
    owner.patch(f"{INT}/{mem}", json={"enabled": False})
    comment(owner, mine["id"], "Memory off")
    assert asked == []
    owner.patch(f"{INT}/{mem}", json={"enabled": True})
    comment(owner, mine["id"], "Reaches assistant")
    assert len(asked) == 1


def test_only_a_restricted_agent_recalls_the_shared_view(owner, remote, mem, app, make, conn, orchestrator):
    assistant, ben = make("assistant", "read", "write"), make("ben", "write")
    concluded(app, mem, conn)
    theirs = ben.post(f"{API}/goals", json={"title": "Practice", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, theirs["id"], "Practice moves to Wednesdays @assistant")
    memory.work(app.state.integrations, mem)
    assert [(r[0], r[1]) for r in records(conn)] == [(ben.id, "comment")]  # assistant keeps none of her own: she reads the shared view
    found = assistant.get(f"{API}/memory", params={"query": "volleyball"}).json()
    assert found["memories"] == [] and DERIVED in found["shared"]  # the shared view, as Honcho's representation
    asked = [b["filters"]["observer_id"] for _, p, b in remote.requests if p.endswith("/conclusions/query") and b["query"] == "volleyball"]
    assert asked == [honcho.peer(assistant.id)]
    assert [b for _, p, b in remote.requests if p.endswith("/peers/owner/representation")] == [
        {"target": "owner", "search_query": "volleyball", "search_top_k": 10, "include_most_frequent": True, "max_conclusions": 20}]
    assert "shared" not in ben.get(f"{API}/memory", params={"query": "volleyball"}).json()
    before = len(remote.requests)
    assert recalled(ben, "volleyball") == [f"Your owner commented on goal {theirs['id']}: Practice moves to Wednesdays @assistant"]  # his own
    assert [b["filters"]["observer_id"] for _, p, b in remote.requests[before:] if p.endswith("/conclusions/query")] == [honcho.peer(ben.id)]
    run = run_as(app, owner, orchestrator, ben)
    assert recalled(run, "volleyball")[0].startswith("Your owner commented") and not conn.execute(
        "SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]  # nothing restricted reached ben's run


def test_a_private_source_restricts_its_session_and_every_conclusion_citing_it_and_one_citing_nothing(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    assistant_at = ready(app, owner, "assistant@", "agent", agent_id=assistant.id, level="restricted")  # her grant on it restricts her
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    message("1", ME, "Plans", "The offer for the flat goes in on Friday", verified=True, conversation="t-1")
    pull(app, assistant_at)
    memory.work(app.state.integrations, mem)
    assert [(w[2], w[6]) for w in words(conn)] == [("message", 1)] and remote.messages[0]["metadata"]["restricted"] is True
    assert [(r[1], r[5]) for r in records(conn)] == [("message", 1)]  # her own copy, until Honcho concludes from your words
    remote._made(WORKSPACE, {"content": "from the private message", "observer_id": "owner", "observed_id": "owner"},
                 cites=[remote.messages[0]["id"]])

    # By hand, the rule itself: session A has nothing restricted; session B has, which restricts all of B.
    with db.write(conn):
        for ref, session, restricted, honcho_id in (("a1", "goal-A", 0, "ma1"), ("a2", "goal-A", 0, "ma2"), ("b1", "goal-B", 1, "mb1"),
                                                    ("b2", "goal-B", 0, "mb2")):
            conn.execute("INSERT INTO memory_message (ref, session, honcho_id, source, level, created_at, kept_at) VALUES (?, ?, ?, 'comment',"
                         " ?, ?, ?)", (ref, session, honcho_id, restricted, "2026-11-03T10:00:00.000Z", memory._iso()))
    for text, cites in (("from A", ["ma1"]), ("from A twice", ["ma1", "ma2"]), ("from B's clear one", ["mb2"]), ("from A and B", ["ma1", "mb2"]),
                        ("from a message loam never posted", ["m-unknown"]), ("cites nothing", []), ("a dream's", None)):
        remote._made(WORKSPACE, {"content": text, "observer_id": "owner", "observed_id": "owner"}, cites=cites)
    marks = {m["text"]: m["restricted"] for m in listed(owner, agent=honcho.SHARED)["memories"]}
    assert marks == {"from the private message": True, "from A": False, "from A twice": False, "from B's clear one": True,
                     "from A and B": True, "from a message loam never posted": True, "cites nothing": True, "a dream's": True}
    assert memory.clear_words(conn, ["ma1", "ma2", "mb1", "mb2", "m-unknown"]) == {"ma1", "ma2"}
    with db.write(conn):  # the same words kept again from a private source: their session is restricted from then on
        memory.yours(conn, [assistant.id], "comment", "again", True, ref="a1", session="goal-A", said="")
    assert memory.clear_words(conn, ["ma1", "ma2"]) == set()


def test_agent_peers_are_never_observed_and_your_peer_observes_itself(owner, remote, mem, app, make):
    assistant = make("assistant", "write")
    remote.peers.add((WORKSPACE, "agent-77"))  # made earlier: observed, Honcho's default
    assert assistant.post(f"{API}/memory", json={"text": "Likes tea"}).status_code == 201  # makes assistant's peer
    assert remote.peer_configs[(WORKSPACE, honcho.peer(assistant.id))] == {"observe_me": False}
    sync(app, mem)
    assert remote.peer_configs[(WORKSPACE, "agent-77")] == {"observe_me": False}
    assert (WORKSPACE, "owner") not in remote.peer_configs  # yours is Honcho's default: you observe yourself
    asked = len(remote.requests)
    sync(app, mem)
    assert not [p for _, p, _ in remote.requests[asked:] if p.endswith("/peers")]  # set once, then only listed


def test_no_memory_is_written_as_agent_0_the_shared_views_id(owner, remote, mem, app):
    with pytest.raises(ValueError):
        honcho.peer(honcho.SHARED)
    with pytest.raises(memory.ApiError) as err:  # an owner's API token: refused before anything is asked
        memory.remember(None, None, None, agents.OWNER_ID, memory.Remember(text="Likes tea"))
    assert err.value.status == 403 and err.value.code == "agents_only" and remote.conclusions == []


def test_remember_keeps_nothing_new_for_a_near_duplicate_and_says_so(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "write")
    made = assistant.post(f"{API}/memory", json={"text": "Likes green tea"})
    assert made.status_code == 201
    assert re.fullmatch(rf"agent-{assistant.id}-\d{{4}}-\d{{2}}", remote.conclusions[0]["session_id"])  # its session of the month
    again = assistant.post(f"{API}/memory", json={"text": "likes GREEN tea."})
    assert again.status_code == 200 and again.json() == made.json() | {"duplicate": True} and len(remote.conclusions) == 1
    failed, said = assistant.tool("remember", text="Likes green tea")
    assert not failed and said["duplicate"] is True
    other = assistant.post(f"{API}/memory", json={"text": "Likes green tea in the morning"})  # close, but another fact
    assert other.status_code == 201 and len(remote.conclusions) == 2
    asked = [b for _, p, b in remote.requests if p.endswith("/conclusions/query")][-1]
    assert asked == {"query": "Likes green tea in the morning", "top_k": memory.NEAREST,
                     "filters": {"observer_id": honcho.peer(assistant.id), "observed_id": "owner"}, "distance": memory.NEAR}
    # An updated fact is as near as a repeated one, by its embedding, but adds a word: it's written, the old one stays too.
    due = assistant.post(f"{API}/memory", json={"text": "The cost report is due on 5 November 2026"})
    moved = assistant.post(f"{API}/memory", json={"text": "The cost report is due on 12 November 2026"})
    assert moved.status_code == 201 and moved.json()["id"] != due.json()["id"] and len(remote.conclusions) == 4
    # A restricted near-duplicate: recall's rule. In a run it's the answer, and the run is restricted from then on...
    with db.write(conn):
        conn.execute("UPDATE memory SET level = 1 WHERE conclusion_id IN (?, ?)", (made.json()["id"], other.json()["id"]))
    below_profile(owner, assistant)  # cleared for it: below, not even a run is handed it (ADR 0066)
    run = run_as(app, owner, orchestrator, assistant)
    dup = run.post(f"{API}/memory", json={"text": "Likes green tea"})
    assert dup.status_code == 200 and dup.json()["id"] == made.json()["id"]
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == 1
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    # ...and outside a run an unrestricted agent isn't handed it, nor told it's there: a new one is kept.
    kept = assistant.post(f"{API}/memory", json={"text": "Likes green tea"})
    assert kept.status_code == 201 and kept.json()["id"] not in (made.json()["id"], other.json()["id"])


def test_every_sync_sends_the_whole_workspace_configuration_with_your_guidance(owner, remote, mem, app):
    puts = [b for m, p, b in remote.requests if m == "PUT" and p == f"/v3/workspaces/{WORKSPACE}"]
    assert puts[-1] == {"configuration": {"reasoning": {"custom_instructions": honcho.GUIDANCE}}}
    remote.configurations[WORKSPACE] = {"dream": {"enabled": False}, "reasoning": {"custom_instructions": "set elsewhere"}}
    settings_of(owner, mem, guidance="Keep what I decide, and who I decide it with.")
    assert remote.configurations[WORKSPACE] == {"reasoning": {"custom_instructions": "Keep what I decide, and who I decide it with."}}
    remote.instructions = False  # custom instructions off in that Honcho: 422
    sync(app, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "needs_attention" and "Honcho refused the deriver's guidance (HTTP 422)" in detail["last_error"]
    settings_of(owner, mem, guidance="")  # none: Honcho's own
    assert owner.get(f"{INT}/{mem}").json()["health"] == "ok" and remote.configurations[WORKSPACE] == {"reasoning": {"custom_instructions": ""}}
    config = owner.get(f"{INT}/{mem}").json()["config"] | {"guidance": "x" * (honcho.GUIDANCE_MAX + 1)}
    assert owner.patch(f"{INT}/{mem}", json={"config": config}).status_code == 422


def test_with_your_words_off_nothing_is_posted_and_every_agent_keeps_its_own(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "read", "write")  # restricted: with your words on, and concluded from, she'd keep none of her own
    concluded(app, mem, conn)
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Waits as your words")
    settings_of(owner, mem, send_words=False)
    assert memory.due(conn) == []  # what waits isn't posted while it's off
    posted = len(remote.messages)
    comment(owner, mine["id"], "Use the new folder")
    memory.work(app.state.integrations, mem)
    assert len(remote.messages) == posted and [w[8] for w in words(conn)][-1] == "Waits as your words"
    assert in_honcho(remote, assistant) == [f"Your owner commented on goal {mine['id']}: Use the new folder"]


def test_about_you_lists_the_shared_view_deletes_one_of_it_and_counts_conclusions_per_message(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "read", "write")
    concluded(app, mem, conn)  # one message of yours, one conclusion from it
    dreamt = remote.conclude("owner", "The niece plays volleyball", observed="owner")  # cites nothing: restricted
    own = assistant.post(f"{API}/memory", json={"text": "Assistant's own"}).json()
    shown = [(m["text"], m["agent_id"], m["source"], m["restricted"], m["record_id"]) for m in listed(owner, agent=honcho.SHARED)["memories"]]
    assert shown == [("The niece plays volleyball", 0, "words", True, None), (DERIVED, 0, "words", False, None)]
    assert [(m["text"], m["agent_id"]) for m in listed(owner)["memories"]] == [
        ("Assistant's own", assistant.id), ("The niece plays volleyball", 0), (DERIVED, 0)]
    assert [m["text"] for m in listed(owner, source="words")["memories"]] == ["The niece plays volleyball", DERIVED]
    found = {m["text"]: m["restricted"] for m in listed(owner, q="volleyball")["memories"] if m["agent_id"] == 0}
    assert found == {"The niece plays volleyball": True, DERIVED: False}  # search marks them alike
    got = summary(owner)
    assert got["words"] == {"messages": 1, "conclusions": 2} and [a["id"] for a in got["agents"]] == [assistant.id]
    assert owner.delete(f"/ui/api/agents/0/memories/{own['id']}").status_code == 404  # assistant's, not the shared view's
    assert owner.delete(f"/ui/api/agents/0/memories/{dreamt['id']}").status_code == 204
    assert [m["text"] for m in listed(owner, agent=0)["memories"]] == [DERIVED]
    assert owner.delete("/ui/api/agents/0/memories").status_code == 404  # no Delete all of what Honcho concluded from your words


# --- About you by session: each fact's level, count and evidence, and the card ---------------------------------------


def posted(conn, ref: str) -> str:
    """Honcho's id of the message of yours loam posted as `ref` (a LIKE pattern)."""
    return conn.execute("SELECT honcho_id FROM memory_message WHERE ref LIKE ?", (ref,)).fetchone()[0]


def test_about_you_groups_by_session_newest_first_each_fact_with_its_level_count_and_evidence(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    assistant_at = ready(app, owner, "assistant@", "agent", agent_id=assistant.id)
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    assert owner.post("/ui/api/contacts", json={"name": "Ana Novak", "email": "ana@example.org"}).status_code == 201
    message("1", ME, "Q3", "Here are the Q3 numbers", verified=True, conversation="t-q3", to=("assistant@agents.example", "Ana@example.org"))
    pull(app, assistant_at)
    with db.write(conn):  # the addresses assistant's account sends as, as a mail account's are (the fake has none): never the contact
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.addresses', json_array('Assistant@agents.example')) WHERE id = ?",
                     (assistant_at,))
    plan = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()
    kept, deleted = comment(owner, plan["id"], "> Where do the files go?\n\nUse the new folder"), comment(owner, plan["id"], "Ask Ana first")
    memory.work(app.state.integrations, mem)  # your words posted, and assistant's own copies of them (Honcho isn't seen concluding yet)
    said, unsaid, wrote = (posted(conn, r) for r in (f"comment:{kept['id']}", f"comment:{deleted['id']}", "message:%"))
    episode = honcho.episodes(assistant.id, 7)
    with db.write(conn):
        conn.execute("INSERT INTO memory_episode (run_id, agent_id, session, honcho_id, level, created_at, kept_at) VALUES (7, ?, ?, 'm-ep', 0, ?, ?)",
                     (assistant.id, episode, memory._iso(), memory._iso()))
    goal, conversation = f"goal-{plan['id']}", memory.session("conversation", f"{assistant_at}:t-q3")
    at = lambda hours: fake_honcho.NOW + timedelta(days=1, hours=hours)  # noqa: E731  after assistant's own, made at NOW
    remote.conclude("owner", "The Q3 numbers go to Ana", at=at(0), session=conversation, cites=[wrote])
    remote.conclude("owner", "Keeps files in the new folder", at=at(1), session=goal, cites=[said, unsaid], times_derived=4)
    remote.conclude("owner", "Hands work over in writing", at=at(2), session=episode)
    remote.conclude("owner", "Tidies up on Fridays", at=at(3), level="inductive")  # a dream's: no session, no messages
    remote.conclude("owner", "Plans ahead", at=at(4), session=goal, level="deductive", cites=[said, "m-unknown"])
    assert owner.delete(f"/ui/api/comments/{deleted['id']}").status_code == 204

    shown = listed(owner)
    assert [(m["text"], m["session"], m["level"], m["times_derived"]) for m in shown["memories"]] == [
        ("Plans ahead", goal, "deductive", 1), ("Tidies up on Fridays", "other", "inductive", 1), ("Hands work over in writing", episode, "explicit", 1),
        ("Keeps files in the new folder", goal, "explicit", 4), ("The Q3 numbers go to Ana", conversation, "explicit", 1),
        *[(m["text"], f"agent-{assistant.id}", "explicit", 1) for m in shown["memories"][5:]]]
    assert len(shown["memories"]) == 8  # assistant's own: your message and your two comments
    assert shown["sessions"] == [  # the groups, each where its newest memory is
        {"id": goal, "kind": "goal", "goal_id": plan["id"], "title": "File the numbers"}, {"id": "other", "kind": "other"},
        {"id": episode, "kind": "episode", "agent_id": assistant.id, "run_id": 7},
        {"id": conversation, "kind": "conversation", "channel": "fake", "account": "assistant@", "contact": "Ana Novak"},  # whom it went to, by name
        {"id": f"agent-{assistant.id}", "kind": "agent", "agent_id": assistant.id}]
    evidence = {m["text"]: m["evidence"] for m in shown["memories"]}
    comment_said = {"id": said, "source": "comment", "at": kept["created_at"], "goal_id": plan["id"], "comment_id": kept["id"], "message_id": None,
                    "text": "Use the new folder", "gone": False, "restricted": False}  # your own words, as Honcho had them: never what you quoted
    assert evidence["Plans ahead"] == [comment_said, {"id": "m-unknown", "source": None, "at": None, "goal_id": None, "comment_id": None,
                                                      "message_id": None, "text": None, "gone": True, "restricted": True}]  # never loam's
    assert evidence["Keeps files in the new folder"] == [comment_said, {  # a deleted comment's words don't come back from Honcho
        "id": unsaid, "source": "comment", "at": deleted["created_at"], "goal_id": plan["id"], "comment_id": deleted["id"], "message_id": None,
        "text": None, "gone": True, "restricted": False}]
    item = conn.execute("SELECT id, starts_at FROM item WHERE remote_key = '1'").fetchone()
    assert evidence["The Q3 numbers go to Ana"] == [{"id": wrote, "source": "message", "at": item["starts_at"], "goal_id": None, "comment_id": None,
                                                     "message_id": item["id"], "text": "Here are the Q3 numbers", "gone": False, "restricted": False}]
    assert evidence["Tidies up on Fridays"] == evidence["Hands work over in writing"] == []

    with db.write(conn):  # the message purged after its 30 days, and its words kept again from a private source meanwhile
        conn.execute("DELETE FROM item WHERE id = ?", (item["id"],))
        conn.execute("UPDATE memory_message SET level = 1 WHERE source = 'message'")
    q3 = next(m for m in listed(owner)["memories"] if m["text"] == "The Q3 numbers go to Ana")
    assert q3["restricted"] is True and [(e["text"], e["gone"], e["restricted"]) for e in q3["evidence"]] == [(None, True, True)]
    assert next(s for s in listed(owner)["sessions"] if s["kind"] == "conversation")["contact"] is None  # whom it went to: gone with it
    # The search shows the same, and an agent's own memories keep their group whatever their session.
    found = listed(owner, q="folder")
    assert {m["session"] for m in found["memories"]} <= {goal, "other", episode, conversation, f"agent-{assistant.id}"}
    assert next(m for m in found["memories"] if m["text"] == "Keeps files in the new folder")["evidence"][0] == comment_said


def test_a_conversations_contact_is_of_its_newest_message_written_not_the_last_kept(owner, remote, mem, conn):
    """The backfill keeps your past words today, so an old message can come after a newer one by id: the contact is
    read from the newest by when you wrote it."""
    assert owner.post("/ui/api/contacts", json={"name": "Ana Novak", "email": "ana@example.org"}).status_code == 201
    with db.write(conn):
        for ref, item, at, to, backfill in (("live", 901, "2026-11-05T09:00:00.000Z", "ana@example.org", 0),
                                            ("old", 902, "2025-03-01T09:00:00.000Z", "bob@example.org", 1)):  # kept after, written long before
            conn.execute("INSERT INTO memory_message (ref, session, honcho_id, source, message_id, level, created_at, kept_at, backfill)"
                         " VALUES (?, 'conversation-x', ?, 'message', ?, 0, ?, ?, ?)", (ref, f"m-{ref}", item, at, memory._iso(), backfill))
            conn.execute("INSERT INTO kept_message (item_id, envelope_json, stored_at, kept_at) VALUES (?, ?, ?, ?)",
                         (item, json.dumps({"to": [to], "content": {"snippet": ref}}), at, memory._iso()))
    remote.conclude("owner", "Writes to Ana about the flat", session="conversation-x", cites=["m-live", "m-old"])
    assert listed(owner)["sessions"] == [{"id": "conversation-x", "kind": "conversation", "channel": None, "account": None, "contact": "Ana Novak"}]


def test_about_you_filters_the_shared_view_by_level_with_the_agent_filter_kept(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant said it"})  # Honcho marks an agent's own explicit: never listed by level
    remote.conclude("owner", "You said it")
    remote.conclude("owner", "Worked it out", level="deductive")
    remote.conclude("owner", "A pattern", level="inductive", times_derived=3)
    texts = lambda **p: [m["text"] for m in listed(owner, **p)["memories"]]  # noqa: E731
    assert texts() == ["A pattern", "Worked it out", "You said it", "Assistant said it"]
    assert texts(level="explicit") == ["You said it"] and texts(level="deductive") == ["Worked it out"]
    assert texts(level="inductive", agent=0) == ["A pattern"] and texts(level="inductive", agent=assistant.id) == []
    assert listed(owner, level="deductive")["total"] == 1  # Honcho's own count, by its filter
    assert [b["filters"]["level"] for _, p, b in remote.requests if p.endswith("/conclusions/list") and "level" in b["filters"]][-1] == "deductive"
    assert texts(level="explicit", q="said") == ["You said it"]
    assert owner.get("/ui/api/memories", params={"level": "contradiction"}).status_code == 422


def test_about_you_counts_by_session_kind_and_by_level(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant's own"})
    plan = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, plan["id"], "Waits")  # assistant's own copy, still waiting: counted with hers
    remote.conclude("owner", "From a goal", session="goal-A")
    remote.conclude("owner", "Worked out from another goal", session="goal-B", level="deductive")
    remote.conclude("owner", "From a conversation", session="conversation-C", level="inductive")
    remote.conclude("owner", "A dream's", level="deductive")
    remote.conclude("owner", "From an episode's session", session=honcho.episodes(assistant.id, 3))  # never, in Honcho: counted as other
    got = summary(owner)
    assert got["sessions"] == {"goal": 2, "conversation": 1, "decision": 0, "agent": 2, "other": 2}  # no count of episodes: they hold no facts about you
    assert got["levels"] == {"explicit": 2, "deductive": 2, "inductive": 1}
    assert sum(got["sessions"].values()) == got["words"]["conclusions"] + next(a["memories"] for a in got["agents"])  # every memory, once
    asked = [b["filters"]["session_id"] for _, p, b in remote.requests if p.endswith("/conclusions/list") and "session_id" in b["filters"]]
    assert asked == [{"contains": "goal-"}, {"contains": "conversation-"}, {"contains": "contact-decisions"}]  # one call a kind, by the session's name, however many


def test_about_you_shows_honchos_card_of_you_or_why_there_is_none(owner, remote, app, conn):
    assert owner.get("/ui/api/memories/card").json() == {"facts": [], "reason": memory.OFF}  # no Honcho
    iid = connect(owner, remote)
    assert owner.get("/ui/api/memories/card").json() == {"facts": [], "reason": memory.YOUR_NO_CARD}  # no peer of yours yet
    remote.peers.add((WORKSPACE, "owner"))
    assert owner.get("/ui/api/memories/card").json() == {"facts": [], "reason": memory.YOUR_NO_CARD}  # no card yet
    remote.cards[(WORKSPACE, "owner", "owner")] = ["Works as a teacher", "Has two children"]
    assert owner.get("/ui/api/memories/card").json() == {"facts": ["Works as a teacher", "Has two children"], "reason": None}
    assert remote.requests[-1][:2] == ("GET", f"/v3/workspaces/{WORKSPACE}/peers/owner/card")
    assert memory.YOUR_NO_CARD == "Nothing yet: Honcho writes this after a few nights of dreaming."
    remote.down()
    failed = owner.get("/ui/api/memories/card")
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "memory_unavailable"
    remote.up()
    assert owner.patch(f"{INT}/{iid}", json={"enabled": False}).status_code == 200
    assert owner.get("/ui/api/memories/card").json() == {"facts": [], "reason": memory.OFF}


# --- your instance: `loam memory check`, for scripts/memory-check.sh ---------------------------------------------


def check(app, conn, remote, mem, **kw) -> int:
    """The check as it runs in the container: the test run's calls through loam's app, and the memory job at each pause,
    as the server's scheduler runs it. Honcho's clock is the real one, as a live Honcho's: the summary counts this week's."""
    remote.now = datetime.now(UTC) - timedelta(hours=1)
    return cli.memory_check(conn, app.state.settings, client=TestClient(app, base_url=BASE), transport=remote.transport,
                            **({"pause": lambda: memory.work(app.state.integrations, mem)} | kw))


def checked(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, deleted_at, forget_memory FROM agent WHERE name LIKE 'memory-check %' ORDER BY id").fetchall()


def recalling(r: httpx.Request) -> bool:
    """A recall's query, not a remember's look for a near-duplicate first, which asks within a `distance`."""
    return r.url.path.endswith("/conclusions/query") and b'"distance"' not in r.content


def check_sessions(remote) -> list[str]:
    """The feature check's own test sessions in Honcho (not the test agents' sessions of the month, which step 9 deletes)."""
    return [s for _, s in remote.sessions if s.startswith("memory-check-")]


def fail_honcho(app, remote, when) -> None:
    """Honcho answers 500 to the requests `when` picks, the rest as before."""
    real = remote.transport
    remote.transport = app.state.integrations.transport = httpx.MockTransport(
        lambda r: httpx.Response(500) if when(r) else real.handle_request(r))


def test_the_memory_check_proves_memory_end_to_end_and_leaves_nothing_behind(owner, remote, mem, app, make, conn, capsys):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Assistant's own memory"})
    before = list(remote.conclusions)
    assert check(app, conn, remote, mem) == 0
    out, err = capsys.readouterr()
    lines = out.splitlines()[:10]  # then what Honcho offers besides, below
    assert [line.split(" ")[1] for line in lines] == [f"{n}." for n in range(1, 10)] + ["agent"] and err == "", out + err
    assert all(line.startswith("OK: ") for line in lines) and lines[-1] == "OK: agent memory works end to end against http://honcho-api:8000"
    assert out.splitlines()[-1] == "OK: Honcho's features: works 9"
    # Its own test memories only, never another's, never the key; loam's workspace only; nothing left behind.
    assert out.count("made up by scripts/memory-check.sh") == 2 and "Assistant" not in out and KEY not in out
    assert "; the first again is a duplicate, kept once" in out  # NEAR, against Honcho's own embeddings
    assert remote.conclusions == before and remote.workspaces == {WORKSPACE}
    assert all(p.startswith("/v3/workspaces") or p == "/openapi.json" for _, p, _ in remote.requests)
    made = checked(conn)
    assert len(made) == 2 and all(r["deleted_at"] and not r["forget_memory"] for r in made)
    assert conn.execute("SELECT count(*) FROM memory WHERE agent_id IN (?, ?)", [r["id"] for r in made]).fetchone()[0] == 0
    assert [s for _, s in remote.sessions if s.startswith("agent-")] == [honcho.month(assistant.id, datetime.now(UTC))]  # theirs deleted
    assert [m["text"] for m in assistant.get(f"{API}/memory", params={"query": "own"}).json()["memories"]] == ["Assistant's own memory"]
    assert check(app, conn, remote, mem) == 0  # again: new agents, by new ids
    assert len(checked(conn)) == 4 and remote.conclusions == before


def test_the_memory_check_fails_at_step_3_when_honchos_embeddings_dont_find_the_same_text_near(owner, remote, mem, app, conn, capsys,
                                                                                                 monkeypatch):
    monkeypatch.setattr(fake_honcho, "_distance", lambda a, b: memory.NEAR + 0.01)  # embeddings that never put anything that near
    assert check(app, conn, remote, mem) == 1
    err = capsys.readouterr().err
    assert "FAILED: step 3: remembering " in err and f"Honcho's embeddings don't put the same text within {memory.NEAR}" in err
    assert remote.conclusions == [] and all(r["deleted_at"] for r in checked(conn))
    assert not [s for _, s in remote.sessions if s.startswith("agent-")]  # the cleanup deleted the test agents' sessions too


def test_a_memory_check_failing_midway_says_where_and_why_and_still_cleans_up(owner, remote, mem, app, conn, capsys):
    fail_honcho(app, remote, recalling)  # recall fails
    assert check(app, conn, remote, mem) == 1
    out, err = capsys.readouterr()
    assert [line[:6] for line in out.splitlines()] == ["OK: 1.", "OK: 2.", "OK: 3."]
    assert "FAILED: step 4: GET /api/v1/memory answered HTTP 503 memory_unavailable: Memory is unavailable now" in err
    assert "Settings → Sources logged: agent · memory: recall: honcho-api: HTTP 500" in err
    assert err.rstrip().endswith("Nothing of the check is left behind.") and remote.conclusions == []  # the job deleted both
    assert all(r["deleted_at"] for r in checked(conn))


def test_a_memory_check_says_what_it_leaves_behind_when_honcho_wont_delete_it(owner, remote, mem, app, conn, capsys):
    fail_honcho(app, remote, lambda r: r.method == "DELETE")
    assert check(app, conn, remote, mem, pause=lambda: None, wait=0) == 1
    err = capsys.readouterr().err
    assert "FAILED: step 7: HTTP 503 memory_unavailable: Honcho is unavailable: honcho-api: HTTP 500" in err
    agent, other = checked(conn)
    assert f"Left behind: 2 memories of agent {agent['id']} in Honcho; the memory job deletes them when it can" in err
    assert agent["deleted_at"] and other["deleted_at"] and agent["forget_memory"] == 1 and len(remote.conclusions) == 2


def test_the_memory_check_needs_memory_set_up(owner, remote, settings, conn, monkeypatch, capsys):
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    assert cli.main(["memory", "check"]) == 1
    assert "Memory isn't set up" in capsys.readouterr().err and checked(conn) == []


def test_ctrl_c_mid_check_still_deletes_the_test_agents_and_ends_the_run(owner, remote, mem, app, conn, capsys, monkeypatch):
    def interrupted(*_, **__):
        raise KeyboardInterrupt
    monkeypatch.setattr(memory, "list_memories", interrupted)  # step 5
    assert check(app, conn, remote, mem) == 130
    err = capsys.readouterr().err
    agent, other = checked(conn)
    assert "FAILED: step 5: interrupted" in err and f"Left behind: 2 memories of agent {agent['id']} in Honcho" in err  # no waiting
    assert agent["deleted_at"] and other["deleted_at"] and agent["forget_memory"] == 1
    assert [r[0] for r in conn.execute("SELECT status FROM agent_run WHERE agent_id = ?", (agent["id"],))] == ["failed"]
    memory.work(app.state.integrations, mem)
    assert remote.conclusions == []


def test_a_broken_output_pipe_doesnt_stop_the_cleanup(owner, remote, mem, app, conn, monkeypatch):
    class Closed:
        def write(self, _):
            raise BrokenPipeError
        flush = write
    monkeypatch.setattr(sys, "stdout", Closed())
    monkeypatch.setattr(sys, "stderr", Closed())
    fail_honcho(app, remote, recalling)
    assert check(app, conn, remote, mem) == 1
    assert all(r["deleted_at"] for r in checked(conn)) and remote.conclusions == []


def test_the_memory_check_changes_nothing_when_honcho_holds_memories_of_the_ids_it_would_use(owner, remote, mem, app, conn, capsys):
    remote.conclude(honcho.peer(1), "From before a restore")  # agent 1 is the next id
    assert check(app, conn, remote, mem) == 1
    assert "Honcho already holds memories of agent 1, the id(s) the test agents would get" in capsys.readouterr().err
    assert checked(conn) == [] and [c["content"] for c in remote.conclusions] == ["From before a restore"]


def test_the_memory_check_names_test_agents_an_earlier_check_left_and_leaves_them(owner, remote, mem, app, conn, capsys):
    earlier = agents.create(conn, cli.MEMORY_CHECK_AGENT | {"name": "memory-check 2026-10-24 10:00:00"})["id"]
    assert check(app, conn, remote, mem) == 0
    assert f"Test agents of an earlier check are still here: {earlier}. Delete them in Settings → Agents." in capsys.readouterr().err
    assert agents.get(conn, earlier)["deleted_at"] is None


def test_an_agent_created_while_the_check_starts_is_untouched_and_the_unchecked_test_agent_is_left(owner, remote, mem, app, conn, capsys):
    real, assistant = remote.transport, []

    def meanwhile(r):  # you create an agent as the check asks Honcho about the ids it would use (1 and 2)
        if not assistant:
            assistant.append(agents.create(conn, cli.MEMORY_CHECK_AGENT | {"name": "assistant", "description": ""})["id"])
        return real.handle_request(r)
    remote.transport = app.state.integrations.transport = httpx.MockTransport(meanwhile)
    assert check(app, conn, remote, mem) == 1
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "FAILED: step 1: another agent was created meanwhile, so the test agents are 2 and 3, not [1, 2]"
    assert lines[1] == "Cleaning up: deleted test agent 2; the memory job deletes its memories in Honcho."
    name = agents.get(conn, 3)["name"]
    assert lines[-1] == f'Still here: test agent 3 "{name}" (check its memories on User & Memory first). Delete it in Settings → Agents.'
    assert agents.get(conn, assistant[0])["forget_memory"] == 0 and agents.get(conn, 3)["forget_memory"] == 0
    assert conn.execute("SELECT deleted_at FROM agent WHERE id = 2").fetchone()[0]


def locked(monkeypatch, stuck: int) -> None:
    """Deleting agent `stuck` fails, the rest as before."""
    real = agents.delete

    def delete(c, agent_id):
        if agent_id == stuck:
            raise sqlite3.OperationalError("database is locked")
        real(c, agent_id)
    monkeypatch.setattr(agents, "delete", delete)


def test_a_test_agent_that_cant_be_deleted_is_named_last_and_nothing_claims_all_is_clean(owner, remote, mem, app, conn, capsys, monkeypatch):
    fail_honcho(app, remote, recalling)  # step 4 fails
    locked(monkeypatch, 2)

    def impatient():
        raise KeyboardInterrupt
    assert check(app, conn, remote, mem, pause=impatient) == 130
    err = capsys.readouterr().err
    lines = err.splitlines()
    assert 'Couldn\'t delete test agent 2 "' in err and "(database is locked): delete it in Settings → Agents" in err
    assert "Cleaning up: deleted test agent 1, which ended run 1; the memory job deletes its memories in Honcho." in lines
    assert lines[-2] == "Stopped waiting; the memory job deletes its memories in Honcho." and "Nothing" not in err
    assert lines[-1].startswith('Still here: test agent 2 "memory-check ')
    memory.work(app.state.integrations, mem)
    assert remote.conclusions == []  # agent 1's, by the job


def test_when_the_runs_agent_cant_be_deleted_nothing_says_its_run_ended(owner, remote, mem, app, conn, capsys, monkeypatch):
    fail_honcho(app, remote, recalling)  # step 4 fails
    locked(monkeypatch, 1)
    assert check(app, conn, remote, mem) == 1
    err = capsys.readouterr().err
    assert "Cleaning up: deleted test agent 2; the memory job deletes its memories in Honcho." in err and "ended run" not in err
    assert err.splitlines()[-1].startswith('Still here: test agent 1 "memory-check ')
    assert tuple(conn.execute("SELECT agent_id, status FROM agent_run WHERE id = 1").fetchone()) == (1, "running")  # until it expires


def test_ctrl_c_while_saying_why_or_while_waiting_is_still_ctrl_c(owner, remote, mem, app, conn, capsys, monkeypatch):
    fail_honcho(app, remote, recalling)  # step 4 fails
    scrub = cli.secrets.scrub

    def interrupted(text):
        if text.startswith("GET /api/v1/memory answered"):
            raise KeyboardInterrupt
        return scrub(text)
    monkeypatch.setattr(cli.secrets, "scrub", interrupted)
    assert check(app, conn, remote, mem) == 130  # and no waiting: the job never ran
    assert "Left behind: 2 memories of agent 1" in capsys.readouterr().err and all(r["deleted_at"] for r in checked(conn))
    monkeypatch.setattr(cli.secrets, "scrub", scrub)

    def impatient():
        raise KeyboardInterrupt
    assert check(app, conn, remote, mem, pause=impatient) == 130
    err = capsys.readouterr().err
    assert err.splitlines()[-1] == "Stopped waiting; the memory job deletes their memories in Honcho."
    assert all(r["deleted_at"] for r in checked(conn))


# --- what your Honcho offers that loam doesn't use yet, after the nine steps ------------------------------


FEATURES = ("messages and sessions", "message search", "custom_instructions", "peer card get/set", "representation with search_query",
            "chat with include_evidence", "the deriver", "conclusion level, times_derived, source_message_ids", "schedule_dream")


def features_of(out: str) -> dict[str, str]:
    """The check's line per feature: its state."""
    return {line.strip().split(": ")[0]: line.strip().split(": ")[1] for line in out.splitlines() if line.startswith("  ")}


def test_the_check_says_what_honcho_offers_through_a_test_peer_and_never_touches_yours(owner, remote, mem, app, conn, capsys):
    remote.conclude("owner", "Your own fact about you", observed="owner")
    remote.cards[(WORKSPACE, "owner", "owner")] = ["Your own card"]
    before = list(remote.conclusions)
    assert check(app, conn, remote, mem) == 0
    out, err = capsys.readouterr()
    assert features_of(out) == dict.fromkeys(FEATURES, "works") and err == "", out + err
    assert out.splitlines()[-1] == "OK: Honcho's features: works 9"
    assert "Honcho 3.5.0 at http://honcho-api:8000" in out and KEY not in out
    scoped = [b["filters"] for _, p, b in remote.requests if p.endswith("/search")]  # as loam scopes its own: peer, metadata
    assert [sorted(f) for f in scoped] == [["peer_id", "session_id"], ["metadata", "peer_id", "session_id"]]
    assert all(f["peer_id"]["in"][0].startswith("memory-check-") and f["session_id"].startswith("memory-check-") for f in scoped)
    asked = remote.requests[next(i for i, (_, p, _) in enumerate(remote.requests) if p == "/openapi.json"):]
    assert not [(p, b) for _, p, b in asked if "owner" in p + json.dumps(b) or "agent-" in p + json.dumps(b)]
    test_peer = next(b["id"] for m, p, b in asked if p.endswith("/peers"))  # made after the sweep, then everything is of it
    assert test_peer.startswith("memory-check-") and remote.sessions == {} and remote.messages == []
    assert remote.cards[(WORKSPACE, test_peer, test_peer)] == [] and remote.cards[(WORKSPACE, "owner", "owner")] == ["Your own card"]
    assert remote.conclusions == before  # its own and the deriver's deleted; yours untouched
    assert f"Cleaned up in Honcho: deleted 11 conclusions of test peer {test_peer}" in out  # the deriver's 10 and its own


def test_without_an_llm_in_honcho_the_deriver_chat_and_dreams_are_not_configured(owner, remote, mem, app, conn, capsys):
    remote.llm = False  # the deriver runs, takes the messages, and concludes nothing; chat fails
    assert check(app, conn, remote, mem) == 0
    out = capsys.readouterr().out
    states = features_of(out)
    llm_free = {"messages and sessions", "message search", "custom_instructions", "peer card get/set", "representation with search_query"}
    assert {f for f, s in states.items() if s == "works"} == llm_free  # message search needs no LLM
    assert all(states[f] == "not configured" for f in FEATURES if f not in llm_free)
    assert "it took the check's messages and concluded nothing: is an LLM configured for it?" in out
    assert "chat needs an LLM configured in Honcho; it failed: honcho-api: HTTP 500" in out
    assert out.splitlines()[-1] == "OK: Honcho's features: works 5, not configured 4" and remote.sessions == {}


def test_with_no_deriver_running_its_work_stays_queued_and_the_check_says_so(owner, remote, mem, app, conn, capsys):
    remote.deriver_running = False
    assert check(app, conn, remote, mem, features_wait=0) == 0
    out = capsys.readouterr().out
    states = features_of(out)
    assert states["the deriver"] == "not configured" and states["schedule_dream"] == "not configured"
    assert states["chat with include_evidence"] == "works"  # chat runs on the API, not the deriver
    assert "it hasn't taken the check's messages within 0 s, though they're past its batch (512 tokens of a peer's messages, or the" \
           " oldest of them 30 minutes old): is Honcho's deriver running, with an LLM configured" in out
    assert "Still queued in Honcho: the deriver's work on the test session and a dream of the test peer; whatever it makes is about" \
           " test peer memory-check-" in out


def test_on_v3_0_11_the_new_features_are_missing(owner, remote, mem, app, conn, capsys):
    remote.legacy = True
    assert check(app, conn, remote, mem) == 0
    out = capsys.readouterr().out
    states = features_of(out)
    assert {f for f, s in states.items() if s == "missing"} == {"custom_instructions", "chat with include_evidence",
                                                                 "conclusion level, times_derived, source_message_ids"}
    assert "Honcho's conclusions have no level, times_derived, source_message_ids; v3.5 has all three" in out
    assert "it answered without evidence; v3.2 or later gives it" in out and "Honcho 3.0.11 at" in out


def test_settings_that_switch_instructions_or_dreams_off_are_not_configured(owner, remote, mem, app, conn, capsys):
    remote.instructions, remote.dreams = False, False
    assert check(app, conn, remote, mem) == 0
    out = capsys.readouterr().out
    assert features_of(out)["custom_instructions"] == "not configured" and "DERIVER_MAX_CUSTOM_INSTRUCTIONS_TOKENS is 0" in out
    assert features_of(out)["schedule_dream"] == "not configured" and "dreams are off in Honcho (DREAM_ENABLED)" in out


def test_the_check_messages_are_well_past_the_derivers_512_token_batch():
    assert sum(len(m) for m in cli.CHECK_MESSAGES) / 4.5 >= 700  # o200k counts about 4.5 characters a token in English


def test_messages_short_of_the_derivers_batch_wait_in_its_queue(owner, remote, mem, app, conn, capsys, monkeypatch):
    monkeypatch.setattr(cli, "CHECK_MESSAGES", cli.CHECK_MESSAGES[:4])  # about 1,500 characters, some 330 tokens
    assert check(app, conn, remote, mem, features_wait=0) == 0
    out = capsys.readouterr().out
    assert features_of(out)["the deriver"] == "not configured" and "Still queued in Honcho: the deriver's work" in out


def test_the_check_sweeps_what_an_earlier_one_left_and_nothing_else(owner, remote, mem, app, conn, capsys):
    remote.conclude("memory-check-0ld0ld01", "Left by a check that was stopped", observed="memory-check-0ld0ld01")
    remote.cards[(WORKSPACE, "memory-check-0ld0ld01", "memory-check-0ld0ld01")] = ["Left too"]
    remote.sessions[(WORKSPACE, "memory-check-0ld0ld01")] = {"peers": {"memory-check-0ld0ld01"}, "configuration": {}}
    yours = remote.conclude("owner", "Your own fact about you", observed="owner")
    assert check(app, conn, remote, mem) == 0
    out = capsys.readouterr().out
    assert "  Swept what earlier checks left: 1 conclusions of 1 test peers, 1 sessions." in out
    assert [c["id"] for c in remote.conclusions] == [yours["id"]] and remote.sessions == {}
    assert remote.cards[(WORKSPACE, "memory-check-0ld0ld01", "memory-check-0ld0ld01")] == []


def test_ctrl_c_in_the_middle_of_the_features_still_cleans_up(owner, remote, mem, app, conn, capsys):
    real = remote.transport

    def interrupted(r):
        if r.url.path.endswith("/chat"):
            raise KeyboardInterrupt
        return real.handle_request(r)
    remote.transport = app.state.integrations.transport = httpx.MockTransport(interrupted)
    assert check(app, conn, remote, mem) == 130
    out, err = capsys.readouterr()
    assert "FAILED: Honcho's features: interrupted" in err and "Cleaned up in Honcho: deleted " in out
    assert remote.sessions == {} and not [c for c in remote.conclusions if c["observer_id"].startswith("memory-check-")]
    assert all(card == [] for (_, p, _), card in remote.cards.items() if p.startswith("memory-check-"))


def test_what_the_feature_check_cant_delete_is_said_and_fails_it(owner, remote, mem, app, conn, capsys):
    fail_honcho(app, remote, lambda r: r.method == "DELETE" and bool(check_sessions(remote)))  # only while its test session is there
    assert check(app, conn, remote, mem) == 1
    out, err = capsys.readouterr()
    assert "Left behind in Honcho: conclusions or the card of test peer memory-check-" in err and "; session memory-check-" in err
    assert "Nothing of yours is in it" in err and "OK: Honcho's features" not in out
    assert any(c["observer_id"].startswith("memory-check-") for c in remote.conclusions)  # left, and said


# --- how often agents use memory ---------------------------------------------------------------------------------

USAGE_NOW = datetime(2026, 11, 15, 12, tzinfo=UTC)


def ended_run(conn, agent_id: int, trigger: str, days_ago: float, calls=(), episode: bool = False, ended: bool = True) -> int:
    """A run of the agent, started `days_ago` before USAGE_NOW, with its memory calls ((action, outcome), …) and episode."""
    at = runs._iso(USAGE_NOW - timedelta(days=days_ago))
    run_id = conn.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at, ended_at)"
                          " VALUES (?, 1, ?, ?, ?, ?, ?)", (agent_id, trigger, "ok" if ended else "running", at, at,
                                                            at if ended else None)).lastrowid
    for action, outcome in calls:
        conn.execute("INSERT INTO memory_log (at, agent_id, run_id, action, outcome) VALUES (?, ?, ?, ?, ?)",
                     (at, agent_id, run_id, action, outcome))
    if episode:
        conn.execute("INSERT INTO memory_episode (run_id, agent_id, session, created_at, kept_at, text) VALUES (?, ?, ?, ?, ?, 'x')",
                     (run_id, agent_id, f"agent-{agent_id}-run-{run_id}", at, at))
    conn.commit()
    return run_id


def usage(app, conn, days: int = 14, fmt: str = "json"):
    out = io.StringIO()
    assert cli.memory_usage(conn, app.state.settings, days, fmt, out=out, now=USAGE_NOW) == 0
    return json.loads(out.getvalue()) if fmt == "json" else out.getvalue()


def test_memory_usage_counts_the_runs_that_called_memory_per_agent_and_trigger(app, make, conn):
    """Of each agent's ended runs in the window, by trigger, how many called memory at all, each tool apart, and
    remember; how many kept an episode (a chat run keeps none: null); how many had an ask refused at its cap. Every
    call counts, whatever its outcome; a run counts once however often it called."""
    chief, curator = make("chief"), make("curator", "write")
    ended_run(conn, chief.id, "inbox", 1, [("recall", "ok"), ("recall", "ok"), ("ask", "ok")], episode=True)
    ended_run(conn, chief.id, "inbox", 2, [("search", "unavailable")])
    ended_run(conn, chief.id, "inbox", 3, [("remember", "ok")], episode=True)  # remembered, recalled nothing
    ended_run(conn, chief.id, "inbox", 4, [("ask", "ok")] * 10 + [("ask", "refused")])
    ended_run(conn, chief.id, "chat", 1, [("recall", "failed")])
    ended_run(conn, curator.id, "schedule", 1)
    ended_run(conn, curator.id, "schedule", 20, [("recall", "ok")])  # before the window
    ended_run(conn, curator.id, "manual", 1, [("recall", "ok")], ended=False)  # still running: not counted
    got = usage(app, conn)
    assert got["days"] == 14 and got["since"] == "2026-11-01T12:00:00.000Z"
    assert got["rows"] == [
        {"agent": "chief", "trigger": "chat", "runs": 1, "pulled": 1, "recalled": 1, "asked": 0, "searched": 0,
         "remembered": 0, "episode": None, "ask_capped": 0},
        {"agent": "chief", "trigger": "inbox", "runs": 4, "pulled": 3, "recalled": 1, "asked": 2, "searched": 1,
         "remembered": 1, "episode": 2, "ask_capped": 1},
        {"agent": "curator", "trigger": "schedule", "runs": 1, "pulled": 0, "recalled": 0, "asked": 0, "searched": 0,
         "remembered": 0, "episode": 0, "ask_capped": 0}]
    assert [r["runs"] for r in usage(app, conn, days=30)["rows"]] == [1, 4, 2]  # a wider window takes the older run in
    text = usage(app, conn, fmt="text")
    assert re.search(r"^chief +inbox +4 +3 \(75%\) +1 \(25%\) +2 \(50%\) +1 \(25%\) +1 \(25%\) +2 \(50%\) +1 \(25%\)$", text, re.M), text
    assert re.search(r"^chief +chat +1 +1 \(100%\) .* +- +0 \(0%\)$", text, re.M), text  # a chat run keeps no episode
    assert text.splitlines()[-1] == "OK: 6 runs of 2 agents in the last 14 days, since 2026-11-01T12:00:00.000Z"


def test_memory_usage_with_no_runs_says_so_and_needs_no_honcho(app, conn):
    assert usage(app, conn) == {"days": 14, "since": "2026-11-01T12:00:00.000Z", "rows": []}
    assert usage(app, conn, fmt="text") == "OK: no runs ended in the last 14 days; nothing to count\n"


def test_memory_usage_takes_a_number_of_days():
    assert cli.days("30") == 30 and cli.days("366") == 366
    for bad in ("0", "367", "-1", "two", "07", ""):
        with pytest.raises(ValueError):
            cli.days(bad)


# --- the export, before Honcho changes --------------------------------------------------------------------


def exported(app, conn, remote, fmt: str = "json") -> str:
    out = io.StringIO()
    assert cli.memory_export(conn, app.state.settings, fmt, out=out, transport=remote.transport) == 0
    return out.getvalue()


def test_the_export_has_every_memory_by_agent_source_and_text_restricted_ones_marked(owner, remote, mem, app, make, conn, capsys):
    assistant = make("assistant", "write")
    assert assistant.post(f"{API}/memory", json={"text": "Prefers mornings for deep work"}).status_code == 201
    remote.conclude(honcho.peer(assistant.id), "Made earlier, without a record")
    remote.conclude("other-client", "Another client's conclusion")
    with db.write(conn):
        memory.keep(conn, assistant.id, "comment", "Still waiting for Honcho", False)
    asked = len(remote.requests)
    data = json.loads(exported(app, conn, remote))
    assert data["workspace"] == WORKSPACE and data["honcho"] == "http://honcho-api:8000"
    rows = {r["text"]: r for r in data["memories"]}
    assert list(rows) == ["Prefers mornings for deep work", "Made earlier, without a record", "Another client's conclusion",
                          "Still waiting for Honcho"]  # Honcho's oldest first, then those waiting
    assert {k: rows["Prefers mornings for deep work"][k] for k in ("agent_id", "agent", "source", "restricted", "waiting", "level", "times_derived")} \
        == {"agent_id": assistant.id, "agent": "assistant", "source": "agent", "restricted": False, "waiting": False, "level": "explicit", "times_derived": 1}
    assert rows["Made earlier, without a record"]["restricted"] is True and rows["Made earlier, without a record"]["source"] is None
    assert rows["Another client's conclusion"]["agent_id"] is None and rows["Another client's conclusion"]["restricted"] is True
    assert rows["Still waiting for Honcho"]["waiting"] is True and rows["Still waiting for Honcho"]["id"] is None
    assert all(m == "POST" and p.endswith("/conclusions/list") for m, p, _ in remote.requests[asked:])  # read-only
    assert "exported 4 memories (2 above standard, 1 waiting)" in capsys.readouterr().err
    table = list(csv.DictReader(io.StringIO(exported(app, conn, remote, "csv"))))
    assert tuple(table[0]) == cli.EXPORT_FIELDS and [r["text"] for r in table] == list(rows)
    remote.conclude(honcho.peer(assistant.id), "=HYPERLINK(\"https://example.org\")")  # planted, say, through a run's summary
    assert [r["text"] for r in csv.DictReader(io.StringIO(exported(app, conn, remote, "csv")))][-2] == "'=HYPERLINK(\"https://example.org\")"


def test_the_export_says_when_memory_isnt_set_up_or_honcho_cant_be_asked(owner, remote, mem, app, conn, capsys):
    remote.down()
    assert cli.memory_export(conn, app.state.settings, "json", out=io.StringIO(), transport=remote.transport) == 1
    assert "Honcho can't be asked" in capsys.readouterr().err


# --- the eval's runner: the format, and the answers side by side -----------------------------------------


EXAMPLE = (Path(__file__).resolve().parent.parent / "docs" / "memory-eval-example.json").read_text()


def evaluated(app, conn, remote, text: str) -> dict[str, bytes]:
    out = io.BytesIO()
    assert cli.memory_eval(conn, app.state.settings, text, out=out, transport=remote.transport) == 0
    with tarfile.open(fileobj=io.BytesIO(out.getvalue())) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}


def test_the_example_questions_are_valid_and_cover_every_category():
    questions = cli.eval_questions(EXAMPLE)
    assert {q["category"] for q in questions} == set(cli.EVAL_CATEGORIES) and len(questions) >= len(cli.EVAL_CATEGORIES)


@pytest.mark.parametrize("text, why", [("[", "isn't JSON"), ("{}", "a JSON list"), ("[]", "a JSON list"),
                                       ('[{"category": "gossip", "question": "Who?"}]', "question 1: category must be one of"),
                                       ('[{"category": "roles", "question": " "}]', "question 1: a question of 1 to 500"),
                                       ('[{"category": "roles", "question": "Who?", "answer": "x"}]', "nothing else"),
                                       ('[{"category": "roles", "question": "Who?", "expected": 3}]', "expected must be text")])
def test_a_questions_file_that_isnt_right_says_which_question(text, why):
    with pytest.raises(ValueError, match=why):
        cli.eval_questions(text)


def test_the_eval_asks_recall_and_honchos_chat_and_writes_them_side_by_side(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    assistant.post(f"{API}/memory", json={"text": "Ruben Aalders chairs the green spaces committee that runs the orchard"})
    other = make("analyst", "write")
    for n in range(4):  # four of another agent's, closer: each agent's own 3 still show
        other.post(f"{API}/memory", json={"text": f"Ruben Aalders orchard committee role note {n}"})
    asked = len(remote.requests)
    got = evaluated(app, conn, remote, EXAMPLE)
    assert set(got) == {"answers.csv", "summary.csv", "run.json"}
    answers = list(csv.DictReader(io.StringIO(got["answers.csv"].decode())))
    assert tuple(answers[0]) == cli.EVAL_FIELDS and len(answers) == len(json.loads(EXAMPLE))
    roles = next(a for a in answers if "Ruben Aalders" in a["question"])
    lines = roles["recall"].splitlines()
    assert lines[0] == f"agent {assistant.id} #1: Ruben Aalders chairs the green spaces committee that runs the orchard (agent)"
    assert [line.split(":")[0] for line in lines[1:]] == [f"agent {other.id} #{k}" for k in (1, 2, 3)]  # its closest 3, not 4
    assert "Ruben Aalders" in roles["chat"] and roles["chat_evidence"] and roles["recall_score"] == roles["chat_score"] == ""
    summary = {r["category"]: r for r in csv.DictReader(io.StringIO(got["summary.csv"].decode()))}
    assert list(summary) == [*cli.EVAL_CATEGORIES, "all"] and summary["all"]["questions"] == str(len(answers))
    assert summary["roles"]["highest score"] == "4" and summary["all"]["recall score"] == ""
    run = json.loads(got["run.json"])
    assert run["honcho_version"] == "3.5.0" and run["questions"] == len(answers) and "workspace chat" in run["chat"]
    assert not any(m in ("PUT", "DELETE") or p.endswith("/conclusions") for m, p, _ in remote.requests[asked:])  # read-only


def test_on_a_honcho_without_workspace_chat_the_eval_asks_recall_only(owner, remote, mem, app, conn):
    remote.legacy = True
    got = evaluated(app, conn, remote, EXAMPLE)
    answers = list(csv.DictReader(io.StringIO(got["answers.csv"].decode())))
    assert all(a["chat"] == "not asked: Honcho has no workspace chat (HTTP 404); v3.1 or later has it" for a in answers)
    assert sum(p.endswith("/chat") for _, p, _ in remote.requests) == 1  # asked once, not 9 times
    assert json.loads(got["run.json"])["chat"].startswith("Honcho has no workspace chat")


def test_the_eval_writes_nothing_when_recall_fails(owner, remote, mem, app, make, conn, capsys):
    make("assistant", "write")
    fail_honcho(app, remote, recalling)
    out = io.BytesIO()
    assert cli.memory_eval(conn, app.state.settings, EXAMPLE, out=out, transport=remote.transport) == 1
    assert out.getvalue() == b"" and "question 1: recall answered 503 memory_unavailable" in capsys.readouterr().err


# --- episodes -------------------------------------------------------------------------------------


def ended(app, owner, orchestrator, agent, episode: str | None = None, summary: str = "Done"):
    """One run of the agent, its episode kept when given, ended: the run client. It reads your goals when it may, so
    an agent that reads all goals runs at your goals' level (ADR 0066 section 4: a run is at what it read)."""
    run = run_as(app, owner, orchestrator, agent)
    run.get(f"{API}/tags")
    if episode is not None:
        tell(run, episode)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": summary}).status_code == 200
    return run


def test_a_runs_episode_goes_to_honcho_as_its_agents_message_and_never_becomes_a_fact_about_you(owner, remote, mem, app, make,
                                                                                               orchestrator, conn):
    assistant = make("assistant", "write")  # unrestricted; its peer isn't in Honcho yet
    told = [(f"{n} November 2026: prepared the owner's day for the board meeting. " + "Decided to move the review. " * 18).strip()
            for n in range(3, 7)]
    runs = [ended(app, owner, orchestrator, assistant, t, summary=f"Run {n}: 3 goals, 2 comments") for n, t in enumerate(told)]
    assert all(len(t) <= memory.EPISODE_MAX for t in told) and remote.messages == []  # ending a run never waits for Honcho
    memory.work(app.state.integrations, mem)

    ends = [conn.execute("SELECT ended_at FROM agent_run WHERE id = ?", (r.run_id,)).fetchone()[0] for r in runs]
    assert [(m["peer_id"], m["session_id"], m["content"], m["metadata"], m["created_at"]) for m in remote.messages] == [
        (honcho.peer(assistant.id), f"agent-{assistant.id}-run-{r.run_id}", t, {"source": "episode", "agent": assistant.id, "run": r.run_id, "restricted": False}, at)
        for t, r, at in zip(told, runs, ends)]  # each in a session of its own
    assert remote.peer_configs[(WORKSPACE, honcho.peer(assistant.id))] == {"observe_me": False}  # made unobserved before its first message
    assert len([q for q in remote.requests if q[1].endswith("/peers") and q[2]["id"] == honcho.peer(assistant.id)]) == 1  # once a job
    # The deriver concludes nothing from an unobserved peer's words, about you or it.
    assert remote.conclusions == [] and records(conn) == []  # and no summary became a memory
    assert episodes(conn) == [(r.run_id, assistant.id, honcho.episodes(assistant.id, r.run_id), 0, True, None) for r in runs]  # posted: Honcho's now
    shown = owner.get(f"/ui/api/agents/{assistant.id}/runs").json()["runs"]
    assert [r["memory"] for r in shown] == [{"episode": 1}] * 4  # the run log says so: "1 episode kept"


def test_keep_episode_keeps_the_last_one_within_600_characters_scrubbed_and_only_in_a_run(owner, remote, mem, app, make, orchestrator,
                                                                                         conn):
    from loam import secrets

    assistant = make("assistant", "write")
    run = run_as(app, owner, orchestrator, assistant)
    assert tell(run, "First draft")["run_id"] == run.run_id
    for text in ("", "   ", "x" * (memory.EPISODE_MAX + 1)):
        assert run.put(f"{API}/memory/episode", json={"text": text}).status_code == 422
    secret = "sk-ant-oat01-" + "s" * 40
    secrets.remember_for(secret, 60)
    assert tell(run, f"Planned the week; my env had {secret}")["text"] == "Planned the week; my env had [redacted]"
    failed, answer = run.tool("keep_episode", text="5 November 2026: planned the owner's week.")  # the tool is the route
    assert not failed and answer["text"] == "5 November 2026: planned the owner's week."
    refused = assistant.put(f"{API}/memory/episode", json={"text": "Not a run"})  # its own token tells of no run
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "run_only"
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Planned"}).status_code == 200
    assert run.put(f"{API}/memory/episode", json={"text": "Too late"}).status_code == 401  # the run token stopped
    assert [e[5] for e in episodes(conn)] == ["5 November 2026: planned the owner's week."]  # one per run: the last one


def test_an_episode_settled_by_the_runs_end_is_never_written_over(owner, remote, mem, app, make, orchestrator, conn):
    """The review's race: a PUT that lands as the run ends. The end settles it in its write; a PUT after that,
    its token still taken, answers 409 and changes nothing, posted or not."""
    assistant = make("assistant", "write")
    run = run_as(app, owner, orchestrator, assistant)
    tell(run, "Planned the owner's week")
    row = conn.execute("SELECT * FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()
    with db.write(conn):  # the end's write, its token not yet stopped
        memory.end_episode(conn, row, "2026-11-03T22:00:00.000Z", False)
    late = run.put(f"{API}/memory/episode", json={"text": "Rewritten"})
    assert late.status_code == 409 and late.json()["error"]["code"] == "run_ended"
    memory.work(app.state.integrations, mem)
    assert run.put(f"{API}/memory/episode", json={"text": "Rewritten again"}).status_code == 409
    assert episodes(conn) == [(run.run_id, assistant.id, honcho.episodes(assistant.id, run.run_id), 0, True, None)]  # its text stays Honcho's
    assert [m["content"] for m in remote.messages] == ["Planned the owner's week"]


def test_a_chat_turn_keeps_no_episode(owner, remote, mem, app, make, orchestrator, conn):
    from test_chat import new_chat

    assistant = make("assistant", "write")
    new_chat(owner, assistant.id)
    run = run_as(app, owner, orchestrator, assistant)
    refused = run.put(f"{API}/memory/episode", json={"text": "Chatted"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "chat_run" and episodes(conn) == []


def test_a_run_paused_mid_way_drops_its_episode(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "write")
    run = run_as(app, owner, orchestrator, assistant)
    tell(run, "Started on the owner's month")
    assert owner.patch(f"/ui/api/agents/{assistant.id}", json={"state": "paused"}).status_code == 200
    assert episodes(conn) == [] and owner.get(f"/ui/api/agents/{assistant.id}/runs").json()["runs"][0]["memory"] == {}


def test_without_memory_there_is_no_episode_and_memory_switched_off_before_the_end_keeps_none(owner, remote, app, make, orchestrator,
                                                                                               conn):
    assistant = make("assistant", "write")
    run = run_as(app, owner, orchestrator, assistant)
    refused = run.put(f"{API}/memory/episode", json={"text": "Planned"})
    assert refused.status_code == 503 and refused.json()["error"]["code"] == "memory_unavailable"
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    iid = connect(owner, remote)
    run = run_as(app, owner, orchestrator, assistant)
    tell(run, "Planned")
    assert owner.patch(f"{INT}/{iid}", json={"enabled": False}).status_code == 200
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    assert episodes(conn) == []


def test_a_restricted_runs_episode_is_marked_restricted_in_loam_and_in_its_metadata(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "write")
    clear = ended(app, owner, orchestrator, assistant, "Planned the owner's week")
    scopes(owner, assistant, "read", "write")  # reads every goal: restricted
    marked = ended(app, owner, orchestrator, assistant, "Read the owner's goals")
    memory.work(app.state.integrations, mem)
    assert [(m["session_id"], m["metadata"]["restricted"]) for m in remote.messages] == [
        (honcho.episodes(assistant.id, clear.run_id), False), (honcho.episodes(assistant.id, marked.run_id), True)]
    assert [e[3] for e in episodes(conn)] == [0, 1]


def test_deleting_an_agents_memories_deletes_its_episodes_and_nothing_of_yours_and_its_memory_goes_on(owner, remote, mem, app, make,
                                                                                                       orchestrator, conn):
    """The review's blocker: a deleted session's name can't be used again (fake_honcho's `inactive`), so an
    episode never shares a session with anything: deleting the agent's episodes leaves its direct memories' session
    of the month, and the integration, as they were."""
    assistant, ben = make("assistant", "write"), make("ben", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Keep it short")  # your words: in the goal's session
    first = ended(app, owner, orchestrator, assistant, "Planned the owner's week")
    ended(app, owner, orchestrator, ben, "Filed the owner's receipts")
    memory.work(app.state.integrations, mem)
    waiting = ended(app, owner, orchestrator, assistant, "Planned the owner's month")  # not posted yet

    assert owner.delete(f"/ui/api/agents/{assistant.id}/memories").status_code == 202
    assert waiting.run_id not in [e[0] for e in episodes(conn)]  # what waited: at once
    memory.work(app.state.integrations, mem)
    assert (WORKSPACE, honcho.episodes(assistant.id, first.run_id)) not in remote.sessions and [e[1] for e in episodes(conn)] == [ben.id]
    assert [(m["peer_id"], m["content"]) for m in remote.messages] == [(honcho.peer(ben.id), "Filed the owner's receipts"), ("owner", "Keep it short")]

    assert assistant.post(f"{API}/memory", json={"text": "The owner moved the review"}).status_code == 201  # its memory goes on, this month
    ended(app, owner, orchestrator, assistant, "Planned again")
    comment(owner, mine["id"], "Thanks")
    memory.work(app.state.integrations, mem)
    assert owner.get(f"{INT}/{mem}").json()["health"] == "ok"
    assert "The owner moved the review" in in_honcho(remote, assistant) and remote.messages[-2]["content"] == "Planned again"

    owner.delete(f"/ui/api/agents/{ben.id}")  # deleting an agent: the same, by the job
    memory.work(app.state.integrations, mem)
    assert [e[1] for e in episodes(conn)] == [assistant.id] and (WORKSPACE, f"goal-{mine['id']}") in remote.sessions
    assert honcho.peer(ben.id) not in [m["peer_id"] for m in remote.messages]


def test_delete_all_finds_an_episode_honcho_took_while_its_answer_was_lost(owner, remote, mem, app, make, orchestrator, conn, monkeypatch):
    assistant = make("assistant", "write")
    run = ended(app, owner, orchestrator, assistant, "Planned the owner's week")
    post = honcho.Honcho.post

    def lost(self, *args, **kwargs):
        post(self, *args, **kwargs)  # Honcho keeps it
        raise core.IntegrationError("honcho-api: read timeout")  # and loam never hears so

    monkeypatch.setattr(honcho.Honcho, "post", lost)
    memory.work(app.state.integrations, mem)
    assert [m["content"] for m in remote.messages] == ["Planned the owner's week"] and not episodes(conn)[0][4]
    monkeypatch.setattr(honcho.Honcho, "post", post)
    owner.delete(f"/ui/api/agents/{assistant.id}/memories")  # its row goes at once, unposted as far as loam knows
    remote.up()
    sync(app, mem)
    memory.work(app.state.integrations, mem)
    assert remote.messages == [] and (WORKSPACE, honcho.episodes(assistant.id, run.run_id)) not in remote.sessions and episodes(conn) == []


def test_an_episode_deleted_while_honcho_takes_it_takes_its_session_alone_with_it(owner, remote, mem, app, make, orchestrator, conn,
                                                                                  monkeypatch):
    assistant = make("assistant", "write")
    kept = ended(app, owner, orchestrator, assistant, "Week one")
    memory.work(app.state.integrations, mem)
    gone = ended(app, owner, orchestrator, assistant, "Week two")
    post = honcho.Honcho.post

    def racing(self, ctx, session, text, metadata, created_at, agent_id=None, peer_made=False):
        made = post(self, ctx, session, text, metadata, created_at, agent_id, peer_made)
        memory.purge(conn, datetime.now(UTC) + memory.KEEP + timedelta(minutes=1))  # the daily purge, as Honcho answers
        return made

    monkeypatch.setattr(honcho.Honcho, "post", racing)
    memory.work(app.state.integrations, mem)
    assert (WORKSPACE, honcho.episodes(assistant.id, gone.run_id)) not in remote.sessions  # loam dropped it: so does Honcho
    assert [m["content"] for m in remote.messages] == ["Week one"] and [e[0] for e in episodes(conn)] == [kept.run_id]


def test_an_episode_honcho_never_took_or_of_a_run_that_never_ended_is_dropped_after_a_week(owner, remote, mem, app, make, orchestrator,
                                                                                           conn):
    assistant = make("assistant", "write")
    ended(app, owner, orchestrator, assistant, "Planned the owner's week")
    run = run_as(app, owner, orchestrator, assistant)
    tell(run, "Started on the owner's month")  # its run never ends here
    assert memory.purge(conn) == 0 and len(episodes(conn)) == 2
    assert memory.purge(conn, datetime.now(UTC) + memory.KEEP + timedelta(minutes=1)) == 0 and episodes(conn) == []
    assert log(owner, mem)[0]["message"] == "2 episodes not sent to Honcho within 7 days dropped"


def test_the_run_prompt_asks_for_an_episode_and_the_primer_says_what_one_is():
    from loam import bundle

    said = bundle.run_prompt({"trigger": "manual", "started_at": "2026-11-03T08:00:00Z"})
    assert "keep its episode with the keep_episode tool" in said and said.endswith("one line when there was nothing to do.")
    assert "episode" not in bundle.run_prompt({"trigger": "chat", "started_at": "2026-11-03T08:00:00Z", "chat": "Hi"})
    assert "`keep_episode` with `text`" in bundle.PRIMER and "No ids, tool names, counts" in bundle.PRIMER


# --- the nightly dream -------------------------------------------------------------------------------


def dreams(remote) -> list[dict]:
    return [body for method, path, body in remote.requests if method == "POST" and path.endswith("/schedule_dream")]


def nights(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT outcome FROM memory_dream ORDER BY id")]


def at(app, when: datetime) -> datetime:
    app.state.integrations.clock = lambda: when
    return when


def yours_concluded(remote, text: str, when: datetime, level: str = "explicit") -> None:
    """A conclusion of the shared view, made `when`: the deriver's (explicit) or a dream's own (deductive)."""
    remote.conclude("owner", text, observed="owner", at=when)
    remote.conclusions[-1]["level"] = level


def test_the_nightly_dream_is_asked_for_once_a_night_at_dream_at_and_not_on_a_night_with_nothing_new(owner, remote, mem, app, conn):
    berlin = app.state.settings.timezone
    now = at(app, datetime(2026, 10, 20, 0, 30, tzinfo=UTC))  # 02:30 in Berlin: no night's outcome kept yet, so last night's is due
    assert memory.dream_due(conn, now, berlin) == [mem]
    drive(app, app.state.scheduler.tick(now))  # the scheduler starts it
    drive(app, app.state.scheduler.wait_idle())
    assert dreams(remote) == [] and nights(conn) == ["nothing_new"]  # nothing in the shared view: no dream, no LLM call
    assert log(owner, mem)[0]["message"] == "No dream tonight: Honcho has concluded nothing new from your words since the last one"
    assert memory.dream_due(conn, now, berlin) == []

    yours_concluded(remote, "owner: plays the cello.", datetime(2026, 10, 19, 20, 0, tzinfo=UTC))
    assert memory.dream_due(conn, at(app, datetime(2026, 10, 20, 0, 59, tzinfo=UTC)), berlin) == []  # 02:59: not yet
    now = at(app, datetime(2026, 10, 20, 1, 0, tzinfo=UTC))  # 03:00 CEST
    assert memory.dream_due(conn, now, berlin) == [mem]
    memory.dream(app.state.integrations, mem)
    assert dreams(remote) == [{"observer": "owner", "observed": "owner", "dream_type": "omni"}] and nights(conn)[-1] == "scheduled"
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["log"][0]["action"] == "memory" and detail["log"][0]["outcome"] == "ok" and detail["health"] == "ok"
    assert detail["log"][0]["message"] == "Dream asked for: Honcho consolidates what it concluded from your words, 1 new conclusion since the last one"
    memory.dream(app.state.integrations, mem)  # once a night
    assert len(dreams(remote)) == 1 and memory.dream_due(conn, at(app, datetime(2026, 10, 20, 23, 0, tzinfo=UTC)), berlin) == []

    yours_concluded(remote, "owner: plays the cello in an orchestra.", datetime(2026, 10, 20, 1, 5, tzinfo=UTC), level="deductive")
    now = at(app, datetime(2026, 10, 21, 1, 0, tzinfo=UTC))  # the next night: only the dream's own conclusion since
    memory.dream(app.state.integrations, mem)
    assert len(dreams(remote)) == 1 and nights(conn)[-1] == "nothing_new"

    yours_concluded(remote, "owner: rehearses on Thursdays.", datetime(2026, 10, 21, 18, 0, tzinfo=UTC))
    now = at(app, datetime(2026, 10, 23, 13, 0, tzinfo=UTC))  # loam was down at 03:00 on the 22nd and the 23rd: one dream, now
    assert memory.dream_due(conn, now, berlin) == [mem]
    memory.dream(app.state.integrations, mem)
    assert len(dreams(remote)) == 2 and nights(conn) == ["nothing_new", "scheduled", "nothing_new", "scheduled"]
    assert remote.requests[-2][2]["filters"] == {"observer_id": {"in": ["owner"]}, "observed_id": "owner", "level": "explicit",
                                                 "created_at": {"gte": "2026-10-20T01:00:00.000Z"}}  # since the last dream asked for

    config = {"base_url": "http://honcho-api:8000", "dream_at": "20:00"}  # moved to the evening: tonight's, not again this afternoon
    assert owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": config}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    assert memory.dream_due(conn, at(app, datetime(2026, 10, 23, 17, 59, tzinfo=UTC)), berlin) == []
    assert memory.dream_due(conn, at(app, datetime(2026, 10, 23, 18, 0, tzinfo=UTC)), berlin) == [mem]
    for off in ("", None):  # off: never, Honcho's own dreams go on
        assert owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": config | {"dream_at": off}}).status_code == 200
        assert owner.get(f"{INT}/{mem}").json()["config"]["dream_at"] is None and memory.dream_due(conn, now, berlin) == []
    assert owner.patch(f"{INT}/{mem}", json={"config": config | {"dream_at": "25:00"}}).status_code == 422


def test_a_nightly_dream_honcho_refuses_is_a_warning_and_honcho_down_fails_the_integration_until_it_is_back(owner, remote, mem, app, conn):
    berlin = app.state.settings.timezone
    yours_concluded(remote, "owner: plays the cello.", datetime(2026, 10, 19, 20, 0, tzinfo=UTC))
    now = at(app, datetime(2026, 10, 20, 1, 0, tzinfo=UTC))
    remote.dreams = False  # DREAM_ENABLED off in Honcho
    memory.dream(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert nights(conn) == ["refused"] and detail["health"] == "ok" and detail["log"][0]["outcome"] == "warning"
    assert detail["log"][0]["message"].startswith("No dream tonight: dreams are off in Honcho (DREAM_ENABLED). Memory works on, and loam asks again tomorrow")
    assert memory.dream_due(conn, now, berlin) == []  # not asked again tonight

    remote.dreams = True
    remote.down()
    now = at(app, datetime(2026, 10, 21, 1, 0, tzinfo=UTC))
    memory.dream(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert detail["health"] == "failing" and detail["log"][0]["action"] == "memory" and detail["log"][0]["outcome"] == "error"
    assert detail["log"][0]["message"] == "honcho-api: connect error; tonight's dream is asked for once Honcho answers again"
    assert nights(conn) == ["refused"] and memory.dream_due(conn, now, berlin) == []  # it waits for the sync's backoff
    remote.up()
    sync(app, mem)
    assert memory.dream_due(conn, now, berlin) == [mem]
    memory.dream(app.state.integrations, mem)
    assert nights(conn) == ["refused", "scheduled"] and len(dreams(remote)) == 2  # the refused one, and tonight's

    assert owner.patch(f"{INT}/{mem}", json={"enabled": False}).status_code == 200
    assert memory.dream_due(conn, at(app, datetime(2026, 10, 22, 1, 0, tzinfo=UTC)), berlin) == []


@pytest.mark.parametrize("at_, now, expected", [
    ("03:00", datetime(2026, 10, 20, 1, 0, tzinfo=UTC), datetime(2026, 10, 20, 1, 0, tzinfo=UTC)),  # 03:00 CEST itself
    ("03:00", datetime(2026, 10, 20, 0, 59, tzinfo=UTC), datetime(2026, 10, 19, 1, 0, tzinfo=UTC)),  # 02:59: the night before
    ("03:00", datetime(2026, 10, 25, 12, 0, tzinfo=UTC), datetime(2026, 10, 25, 2, 0, tzinfo=UTC)),  # 03:00 CET, the day the clocks go back
    ("03:00", datetime(2027, 3, 28, 12, 0, tzinfo=UTC), datetime(2027, 3, 28, 1, 0, tzinfo=UTC)),  # 03:00 CEST, the day they go forward
    # 02:30 in the spring-forward gap is 03:30 CEST (fold 0): at 03:05 CEST it's still the night before's, at 03:35 tonight's
    ("02:30", datetime(2027, 3, 28, 1, 5, tzinfo=UTC), datetime(2027, 3, 27, 1, 30, tzinfo=UTC)),
    ("02:30", datetime(2027, 3, 28, 1, 35, tzinfo=UTC), datetime(2027, 3, 28, 1, 30, tzinfo=UTC)),
    # 02:30 the clocks go back through happens twice: its first instant (CEST, fold 0), once
    ("02:30", datetime(2026, 10, 25, 0, 15, tzinfo=UTC), datetime(2026, 10, 24, 0, 30, tzinfo=UTC)),
    ("02:30", datetime(2026, 10, 25, 0, 45, tzinfo=UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC)),
    ("02:30", datetime(2026, 10, 25, 1, 45, tzinfo=UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC)),  # 02:30 CET, the second time
])
def test_last_daily_is_the_latest_instant_of_that_wall_clock_time_across_dst(at_, now, expected):
    assert store.last_daily(now, "Europe/Berlin", at_) == expected


def test_last_daily_is_never_after_now_and_never_more_than_a_day_and_an_hour_before():
    for start in (datetime(2027, 3, 27, 0, 0, tzinfo=UTC), datetime(2026, 10, 24, 0, 0, tzinfo=UTC)):  # both DST weekends
        for step in range(3 * 24 * 12):  # every 5 minutes for 3 days
            now = start + timedelta(minutes=5 * step)
            for at_ in ("00:00", "01:30", "02:00", "02:30", "03:00", "23:59"):
                last = store.last_daily(now, "Europe/Berlin", at_)
                assert now - timedelta(hours=25) <= last <= now, (now, at_)


def test_a_dream_at_in_the_spring_forward_gap_is_asked_for_once_a_night(owner, remote, mem, app, conn):
    """The night 02:00 becomes 03:00, a dream at 02:30 is at 03:30 summer time: once, and not at every tick before it."""
    berlin = app.state.settings.timezone
    assert owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": {"base_url": "http://honcho-api:8000", "dream_at": "02:30"}}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    now = at(app, datetime(2027, 3, 28, 1, 5, tzinfo=UTC))  # 03:05 CEST: the night before's, never asked for
    memory.dream(app.state.integrations, mem)
    for minute in (6, 10, 29):
        assert memory.dream_due(conn, at(app, datetime(2027, 3, 28, 1, minute, tzinfo=UTC)), berlin) == []
    now = at(app, datetime(2027, 3, 28, 1, 30, tzinfo=UTC))  # 03:30 CEST: tonight's
    assert memory.dream_due(conn, now, berlin) == [mem]
    memory.dream(app.state.integrations, mem)
    assert memory.dream_due(conn, at(app, datetime(2027, 3, 28, 1, 31, tzinfo=UTC)), berlin) == [] and len(nights(conn)) == 2


def test_the_dream_goes_first_when_the_memory_job_is_due_at_every_tick(owner, remote, mem, app, make, conn):
    """A memory job due at every tick (a backlog, a sweep Honcho won't finish) never starves the night's dream."""
    assistant = make("assistant", "write")
    yours_concluded(remote, "owner: plays the cello.", datetime(2026, 10, 19, 20, 0, tzinfo=UTC))
    with db.write(conn):
        memory.keep(conn, assistant.id, "comment", "Waits for Honcho", False)
    now = at(app, datetime(2026, 10, 20, 1, 0, tzinfo=UTC))
    assert memory.due(conn) == [mem] and memory.dream_due(conn, now, app.state.settings.timezone) == [mem]
    drive(app, app.state.scheduler.tick(now))
    drive(app, app.state.scheduler.wait_idle())
    assert nights(conn) == ["scheduled"] and len(dreams(remote)) == 1
    drive(app, app.state.scheduler.tick(now))  # and the memory job at the next tick
    drive(app, app.state.scheduler.wait_idle())
    assert memory.due(conn) == [] and in_honcho(remote, assistant) == ["Waits for Honcho"]


def test_a_count_honcho_refuses_is_a_warning_too_and_memory_works_on(owner, remote, mem, app, conn, monkeypatch):
    """A 4xx is a refusal, the count's as the dream's: a warning, the integration healthy, not again tonight."""
    monkeypatch.setattr(remote, "_list", lambda *a: httpx.Response(422, json={"detail": "a filter this Honcho doesn't take"}))
    now = at(app, datetime(2026, 10, 20, 1, 0, tzinfo=UTC))
    memory.dream(app.state.integrations, mem)
    detail = owner.get(f"{INT}/{mem}").json()
    assert nights(conn) == ["refused"] and dreams(remote) == [] and detail["health"] == "ok" and detail["log"][0]["outcome"] == "warning"
    assert detail["log"][0]["message"].startswith("No dream tonight: honcho-api: the count answered HTTP 422. Memory works on")
    assert memory.dream_due(conn, now, app.state.settings.timezone) == []


# --- the latest dreams on Settings → Sources → Memory --------------------------------------------------------------


DREAMS_AT = "/ui/api/memories/dreams"


def dreamt(conn, *nights: tuple[str, str]) -> None:
    """`memory_dream` as the dream job leaves it: (at, outcome), oldest first, and nothing else."""
    with db.write(conn):
        conn.execute("DELETE FROM memory_dream")
        conn.executemany("INSERT INTO memory_dream (at, outcome) VALUES (?, ?)", nights)


def test_settings_shows_the_latest_dreams_with_their_counts_and_reasons_whatever_the_sync_log_trimmed(owner, remote, app, conn):
    assert owner.get(DREAMS_AT).json() is None  # no Honcho: memory isn't set up
    mem = connect(owner, remote)
    dreamt(conn)
    now = at(app, datetime(2026, 10, 20, 1, 0, tzinfo=UTC))  # 03:00 CEST
    assert owner.get(DREAMS_AT).json() == {"dream_at": "03:00", "timezone": "Europe/Berlin", "ran": False,
                                           "next": {"at": "2026-10-20T01:00:00.000Z", "day": "now"}, "dreams": []}

    yours_concluded(remote, "owner: plays the cello.", datetime(2026, 10, 19, 20, 0, tzinfo=UTC))
    yours_concluded(remote, "owner: rehearses on Thursdays.", datetime(2026, 10, 19, 21, 0, tzinfo=UTC))
    memory.dream(app.state.integrations, mem)  # scheduled, 2 new
    at(app, datetime(2026, 10, 21, 1, 0, tzinfo=UTC))
    memory.dream(app.state.integrations, mem)  # nothing new
    yours_concluded(remote, "owner: plays in an orchestra.", datetime(2026, 10, 21, 20, 0, tzinfo=UTC))
    remote.dreams = False  # DREAM_ENABLED off in Honcho
    at(app, datetime(2026, 10, 22, 1, 0, tzinfo=UTC))
    memory.dream(app.state.integrations, mem)  # refused
    for n in range(store.LOG_KEEP + 10):  # a day of syncs that changed nothing, enough to trim every dream's line from the log
        store.add_log(conn, mem, trigger="schedule", action="sync", outcome="ok", counts={"changes": 0}, message=f"no-op {n}")
    assert not [r for r in conn.execute("SELECT message FROM integration_log WHERE message LIKE '%dream%'")]
    at(app, datetime(2026, 10, 22, 20, 0, tzinfo=UTC))  # 22:00 CEST
    got = owner.get(DREAMS_AT).json()
    assert (got["ran"], got["next"]) == (True, {"at": "2026-10-23T01:00:00.000Z", "day": "tonight"})
    assert [{k: d[k] for k in ("at", "outcome", "conclusions", "reason")} for d in got["dreams"]] == [  # newest first
        {"at": "2026-10-22T01:00:00.000Z", "outcome": "refused", "conclusions": None, "reason": "dreams are off in Honcho (DREAM_ENABLED)"},
        {"at": "2026-10-21T01:00:00.000Z", "outcome": "nothing_new", "conclusions": None, "reason": None},
        {"at": "2026-10-20T01:00:00.000Z", "outcome": "scheduled", "conclusions": 2, "reason": None}]

    with db.write(conn):  # two weeks and more of nights: the latest DREAMS, newest first
        conn.executemany("INSERT INTO memory_dream (at, outcome) VALUES (?, 'nothing_new')",
                         [(f"2026-09-{d:02d}T01:00:00.000Z",) for d in range(1, 31)])
    got = owner.get(DREAMS_AT).json()["dreams"]
    assert len(got) == memory.DREAMS == 14 and got[0]["outcome"] == "refused" and got[-1]["at"] == "2026-09-20T01:00:00.000Z"

    config = {"base_url": "http://honcho-api:8000", "dream_at": ""}
    assert owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": config}).status_code == 200  # the dream off
    assert owner.get(DREAMS_AT).json() is None
    assert owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": config | {"dream_at": "03:00"}, "enabled": False}).status_code == 200
    assert owner.get(DREAMS_AT).json() is None  # memory off


@pytest.mark.parametrize("health, last, expected", [
    (store.HEALTH_OK, "2026-11-16T02:00:00.000Z", {"at": "2026-11-17T02:00:00.000Z", "day": "tonight"}),
    (store.HEALTH_WARNING, "2026-11-16T02:00:00.000Z", {"at": "2026-11-17T02:00:00.000Z", "day": "tonight"}),
    (store.HEALTH_WARNING, "2026-11-15T02:00:00.000Z", {"at": "2026-11-16T11:00:00.000Z", "day": "now"}),
    # no dream is asked for while Memory fails or needs your attention, whether this morning's ran or not
    (store.HEALTH_FAILING, "2026-11-16T02:00:00.000Z", {"at": None, "day": "waiting"}),
    (store.HEALTH_FAILING, "2026-11-15T02:00:00.000Z", {"at": None, "day": "waiting"}),
    (store.HEALTH_ATTENTION, "2026-11-16T02:00:00.000Z", {"at": None, "day": "waiting"}),
    (store.HEALTH_ATTENTION, "2026-11-15T02:00:00.000Z", {"at": None, "day": "waiting"}),
])
def test_the_next_dream_waits_while_memory_fails_or_needs_attention_as_the_scheduler_does(owner, remote, mem, app, conn, health, last, expected):
    dreamt(conn, (last, "nothing_new"))
    with db.write(conn):
        conn.execute("UPDATE integration SET health = ? WHERE id = ?", (health, mem))
    now = at(app, datetime(2026, 11, 16, 11, 0, tzinfo=UTC))  # noon in Berlin
    got = owner.get(DREAMS_AT).json()
    assert got["next"] == expected and got["ran"] == last.startswith("2026-11-16")
    assert memory.dream_due(conn, now, app.state.settings.timezone) == ([mem] if expected["day"] == "now" else [])  # one rule for both


def test_the_latest_dreams_are_yours_alone(owner, remote, mem, app, make):
    reader = make("reader", "read", "write")
    refused = reader.get(f"{API}/memories/dreams")
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "owner_only")
    assert TestClient(app, base_url=BASE).get(DREAMS_AT).status_code == 401


@pytest.mark.parametrize("dream_at, now, last, expected", [
    # Berlin, CET: 03:00 is 02:00 UTC. After this morning's: tonight's, in the evening and in the day.
    ("03:00", "2026-11-16T21:00:00Z", "2026-11-16T02:00:00Z", {"at": "2026-11-17T02:00:00.000Z", "day": "tonight"}),
    ("03:00", "2026-11-16T09:00:00Z", "2026-11-16T02:00:00Z", {"at": "2026-11-17T02:00:00.000Z", "day": "tonight"}),
    # past midnight, before 03:00: still tonight's; after it, tomorrow night's
    ("03:00", "2026-11-16T00:30:00Z", "2026-11-15T02:00:00Z", {"at": "2026-11-16T02:00:00.000Z", "day": "tonight"}),
    ("03:00", "2026-11-16T03:00:00Z", "2026-11-16T02:00:00Z", {"at": "2026-11-17T02:00:00.000Z", "day": "tomorrow"}),
    # 00:15 Berlin is 23:15 UTC the day before: at 00:30 Berlin (the 17th, still the 16th in UTC) it's tomorrow's
    ("00:15", "2026-11-16T23:30:00Z", "2026-11-16T23:15:00Z", {"at": "2026-11-17T23:15:00.000Z", "day": "tomorrow"}),
    ("23:30", "2026-11-16T22:15:00Z", "2026-11-15T22:30:00Z", {"at": "2026-11-16T22:30:00.000Z", "day": "tonight"}),
    ("23:30", "2026-11-16T22:45:00Z", "2026-11-16T22:30:00Z", {"at": "2026-11-17T22:30:00.000Z", "day": "tomorrow"}),
    ("14:00", "2026-11-16T09:00:00Z", "2026-11-15T13:00:00Z", {"at": "2026-11-16T13:00:00.000Z", "day": "today"}),
    # this morning's never ran (loam was down, or the dream was just switched on): due now
    ("03:00", "2026-11-16T09:00:00Z", "2026-11-15T02:00:00Z", {"at": "2026-11-16T09:00:00.000Z", "day": "now"}),
    # the clocks go back at 03:00 CEST on 25 October: tonight's 03:00 is CET, 02:00 UTC
    ("03:00", "2026-10-24T20:00:00Z", "2026-10-24T01:00:00Z", {"at": "2026-10-25T02:00:00.000Z", "day": "tonight"}),
])
def test_the_next_dream_is_said_in_loams_timezone_across_midnight(owner, remote, mem, app, conn, dream_at, now, last, expected):
    assert owner.patch(f"{INT}/{mem}", json={"code": owner.code(), "config": {"base_url": "http://honcho-api:8000", "dream_at": dream_at}}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    dreamt(conn, (last.replace("Z", ".000Z"), "nothing_new"))
    at(app, datetime.fromisoformat(now))
    got = owner.get(DREAMS_AT).json()
    assert got["next"] == expected and got["ran"] == (expected["day"] != "now") and got["dream_at"] == dream_at


@pytest.mark.parametrize("tz, now, then, day", [
    ("Asia/Tokyo", "2026-11-16T12:00:00Z", "2026-11-16T18:00:00Z", "tonight"),  # 21:00 → 03:00 Tokyo
    ("Asia/Tokyo", "2026-11-16T20:00:00Z", "2026-11-17T18:00:00Z", "tomorrow"),  # 05:00 → 03:00 the next night
    ("America/New_York", "2026-11-16T15:00:00Z", "2026-11-17T08:00:00Z", "tonight"),  # 10:00 → 03:00 New York
    ("America/New_York", "2026-11-16T15:00:00Z", "2026-11-16T20:00:00Z", "today"),  # 10:00 → 15:00
    ("UTC", "2026-11-16T15:00:00Z", "2026-11-17T12:00:00Z", "tomorrow"),  # 15:00 → noon tomorrow
])
def test_the_next_dreams_day_is_the_night_it_falls_in_wherever_loam_is(tz, now, then, day):
    assert memory._day(datetime.fromisoformat(now), datetime.fromisoformat(then), tz) == day


def test_the_fake_takes_v3_5_levels_only(remote):
    def listed(level: str) -> int:
        return httpx.Client(transport=remote.transport).post(f"http://honcho-api:8000/v3/workspaces/{WORKSPACE}/conclusions/list",
                                                             json={"filters": {"level": level}}, headers={"Authorization": f"Bearer {KEY}"}).status_code
    assert listed("explicit") == 200 and listed("abduction") == 422


# --- recall's shared view and ask_memory -------------------------------------------------------------


def yours(remote, text: str, **made) -> None:
    """A conclusion of the shared view, Honcho's from your words."""
    remote._made(WORKSPACE, {"content": text, "observer_id": "owner", "observed_id": "owner"} | made)
    remote.peers.add((WORKSPACE, "owner"))


def restricted_run(conn, run) -> bool:
    return bool(conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0])


def freed(conn, run) -> None:
    """A restricted agent's run starts restricted (loam.runs): cleared here, so a test sees what restricts it again."""
    with db.write(conn):
        conn.execute("UPDATE agent_run SET level = 0 WHERE id = ?", (run.run_id,))


def asked_and_ended(run) -> None:
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Asked"}).status_code == 200


def chats(remote) -> list[tuple[str, dict]]:
    return [(p.rsplit("/", 2)[-2], b) for m, p, b in remote.requests if m == "POST" and p.endswith("/chat")]


def test_a_restricted_agents_recall_has_the_shared_view_capped_and_it_restricts_its_run(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "read", "write")
    assert memory.shared(conn, assistant.id)
    run = run_as(app, owner, orchestrator, assistant)
    freed(conn, run)
    assert run.get(f"{API}/memory", params={"query": "cello"}).json() == {"memories": [], "shared": None, "next_offset": None}  # no shared view yet: 404
    assert not restricted_run(conn, run)  # nothing restricted reached it
    for n in range(30):
        yours(remote, f"owner: plays the cello in an orchestra, rehearsal note {n} " + "x" * 250)
    found = run.get(f"{API}/memory", params={"query": "cello", "limit": 5}).json()
    assert len(found["shared"]) == memory.SHARED_MAX and found["shared"].endswith("…") and "plays the cello" in found["shared"]
    assert restricted_run(conn, run)  # the shared view restricts it
    sent = [b for _, p, b in remote.requests if p.endswith("/representation")][-1]
    assert (sent["search_top_k"], sent["max_conclusions"]) == (5, 10)
    assert run.tool("recall", query="cello")[1]["shared"].startswith("[")  # the tool is the route


def run_level(conn, run) -> int:
    return conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]


def test_the_shared_view_counts_as_restricted_even_when_your_profile_is_read_at_standard(owner, remote, mem, app, make, orchestrator, conn,
                                                                                         settings):
    """ADR 0066 section 5: the shared view's conclusions come from your words in every session, marked ones too,
    and what it hands over names no evidence loam could level, so reading it counts as `restricted` at least
    (memory.shared_level), failing closed. Your profile read at `standard` leaves USER.md there; the shared view goes
    only to an agent cleared for `restricted`, and one cleared for `standard` keeps its own copy of your words instead."""
    assert owner.patch("/ui/api/levels", json={"profile_read": "standard", "code": owner.code()}).status_code == 200
    assistant, scribe = make("assistant", "read", "write"), make("scribe", "write")  # cleared for restricted, and for standard
    assert memory.shared_level(conn) == 1 and memory.shared(conn, assistant.id)
    assert agents.reads_profile(conn, scribe.id) and not memory.shared(conn, scribe.id)  # USER.md, never the shared view
    lacks = memory.setup_review(conn, "scribe", settings.timezone, "05:00", plan=True)[1]  # so not its card, which the review reads
    assert [why.split(" Raise")[0] for why in lacks] == ["scribe can't read memory's view of you: its clearance is below restricted."]
    yours(remote, "owner: plays the cello in an orchestra.")
    run = run_as(app, owner, orchestrator, assistant)
    freed(conn, run)
    assert "plays the cello" in run.get(f"{API}/memory", params={"query": "cello"}).json()["shared"]
    assert run_level(conn, run) == 1  # raised to restricted: not left at standard
    freed(conn, run)
    assert run.post(f"{API}/memory/ask", json={"question": "What does the owner play?"}).json()["answer"]
    assert run_level(conn, run) == 1  # asking it too
    remote.cards[(WORKSPACE, "owner", "owner")] = ["Owner plays the cello."]
    freed(conn, run)
    assert run.get(f"{API}/memory/card").json()["facts"] == ["Owner plays the cello."]
    assert run_level(conn, run) == 1  # and its card
    assert "shared" not in scribe.get(f"{API}/memory", params={"query": "cello"}).json()
    r = scribe.get(f"{API}/memory/card")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "restricted_only")
    assert owner.patch("/ui/api/levels", json={"profile_read": "private", "code": owner.code()}).status_code == 200
    assert memory.shared_level(conn) == 2  # a profile read above restricted raises it with it


def test_ask_memory_a_restricted_agent_asks_the_shared_view_and_its_run_is_restricted(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "read", "write")
    yours(remote, "owner: interviews Tomas Okafor for the design role and makes the hiring call.")
    run = run_as(app, owner, orchestrator, assistant)
    freed(conn, run)
    said = run.post(f"{API}/memory/ask", json={"question": "  What is the owner's role in the Tomas Okafor interviews?  "})
    assert said.status_code == 200, said.text
    assert said.json() == {"answer": "owner: interviews Tomas Okafor for the design role and makes the hiring call.",
                           "evidence": {"conclusions": 1, "messages": 0}}
    assert chats(remote) == [("owner", {"query": "What is the owner's role in the Tomas Okafor interviews?", "target": "owner",
                                        "reasoning_level": "low", "include_evidence": True})]
    assert restricted_run(conn, run)
    for n in range(3):  # three long ones the fake answers with together: cut to 600
        yours(remote, f"owner: Tomas Okafor interview round {n}: " + "detail " * 60)
    answer = run.tool("ask_memory", question="Tomas Okafor interview")[1]["answer"]  # the tool is the route
    assert len(answer) == memory.ANSWER_MAX and answer.endswith("…")
    assert [tuple(r) for r in conn.execute("SELECT action, outcome FROM memory_log WHERE run_id = ?", (run.run_id,))] == [("ask", "ok")] * 2
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"ask": 2}

    for bad in ("", "   ", "x" * (memory.ASK_MAX + 1)):
        assert run.post(f"{API}/memory/ask", json={"question": bad}).status_code == 422
    with pytest.raises(memory.ApiError) as err:  # an owner's API token: refused before anything is asked
        memory.ask_memory(None, conn, agents.OWNER_ID, memory.Ask(question="Who am I?"))
    assert err.value.status == 403 and err.value.code == "agents_only"
    remote.llm = False  # Honcho's LLM failing: 503, the agent carries on
    failed = run.post(f"{API}/memory/ask", json={"question": "Tomas"})
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "memory_unavailable"


def test_ask_memory_an_unrestricted_agent_asks_its_own_memories_in_its_own_sessions_failing_closed(owner, remote, mem, app, make,
                                                                                                    orchestrator, conn):
    ben = make("ben", "write")
    assert not memory.shared(conn, ben.id)
    assert ben.post(f"{API}/memory", json={"text": "The owner takes tea, never coffee"}).status_code == 201
    yours(remote, "owner: takes tea with honey.")  # the shared view's: never ben's
    remote.conclude(honcho.peer(ben.id), "The owner takes tea on the terrace (before sessions)")  # no session: not asked
    said = ben.post(f"{API}/memory/ask", json={"question": "How does the owner take tea?"}).json()
    assert said == {"answer": "The owner takes tea, never coffee", "evidence": {"conclusions": 1, "messages": 0}}
    sessions = honcho.months(ben.id, datetime.fromisoformat(agents.get(conn, ben.id)["created_at"].replace("Z", "+00:00")),
                             app.state.integrations.now())
    assert honcho.month(ben.id, app.state.integrations.now()) in sessions
    assert chats(remote)[-1] == (honcho.peer(ben.id), {"query": "How does the owner take tea?", "target": "owner", "reasoning_level": "low",
                                                       "include_evidence": True, "filters": {"session_id": {"in": sessions}}})
    assert remote.peer_configs[(WORKSPACE, honcho.peer(ben.id))] == {"observe_me": False}
    run = run_as(app, owner, orchestrator, ben)
    assert run.post(f"{API}/memory/ask", json={"question": "tea"}).json()["answer"] and not restricted_run(conn, run)  # all clear
    asked_and_ended(run)

    # Each of these counts as your profile, failing closed (ADR 0066): above ben's clearance, so he's told nothing, in a run
    # or outside one, and his run isn't raised.
    month = honcho.month(ben.id, app.state.integrations.now())
    cases = {
        "unknown": lambda: remote._made(WORKSPACE, {"content": "The owner takes tea at four", "observer_id": honcho.peer(ben.id),
                                                  "observed_id": "owner", "session_id": month}),  # loam has no record of it
        "a message": lambda: remote._made(WORKSPACE, {"content": "The owner takes tea cold", "observer_id": honcho.peer(ben.id),
                                                    "observed_id": "owner", "session_id": month}, cites=["m-elsewhere"]),
        "leak": lambda: setattr(remote, "leak", True),  # a Honcho answering from views it wasn't asked for
        "no evidence": lambda: setattr(remote, "legacy", True),  # a Honcho before v3.2
    }
    for why, make_it in cases.items():
        make_it()
        withheld = ben.post(f"{API}/memory/ask", json={"question": "tea"}).json()
        assert withheld["answer"] is None and withheld["withheld"] is True, why
        run = run_as(app, owner, orchestrator, ben)
        assert run.post(f"{API}/memory/ask", json={"question": "tea"}).json()["withheld"] is True and not restricted_run(conn, run), why
        asked_and_ended(run)
        remote.conclusions = [c for c in remote.conclusions if c["content"] not in ("The owner takes tea at four", "The owner takes tea cold")]
        remote.leak = remote.legacy = False
    with db.write(conn):  # one of ben's own, kept while he was restricted
        conn.execute("UPDATE memory SET level = 1 WHERE agent_id = ?", (ben.id,))
    assert ben.post(f"{API}/memory/ask", json={"question": "tea"}).json()["withheld"] is True


def test_ask_memory_counts_a_peer_card_of_the_agents_own_as_restricted_since_honchos_chat_reads_it_whatever_the_sessions(
        owner, remote, mem, app, make, orchestrator, conn, monkeypatch):
    """v3.5.0's chat puts the agent's card of itself and of you in its prompt whatever the session allowlist, and its
    evidence lists neither: a card there, or one loam can't read, restricts the answer."""
    cleo = make("cleo", "write")  # never remembered anything: asking makes her peer, unobserved
    below_profile(owner, cleo)  # a card counts as restricted: cleared for it, her runs are handed it
    clear = cleo.post(f"{API}/memory/ask", json={"question": "Where does the owner swim?"}).json()
    assert clear == {"answer": "I don't have that in memory.", "evidence": {"conclusions": 0, "messages": 0}}
    assert remote.peer_configs[(WORKSPACE, honcho.peer(cleo.id))] == {"observe_me": False}
    assert len([p for m, p, _ in remote.requests if m == "GET" and p.endswith(f"/peers/{honcho.peer(cleo.id)}/card")]) == 4  # its own, yours; before and after
    for target in (None, "owner"):
        remote.cards[(WORKSPACE, honcho.peer(cleo.id), target or honcho.peer(cleo.id))] = ["The owner swims at the lido on Fridays"]
        withheld = cleo.post(f"{API}/memory/ask", json={"question": "Where does the owner swim?"}).json()
        assert withheld["answer"] is None and withheld["withheld"] is True and withheld["evidence"] == {"conclusions": 0, "messages": 0}
        run = run_as(app, owner, orchestrator, cleo)
        assert "lido" in run.post(f"{API}/memory/ask", json={"question": "swim"}).json()["answer"] and restricted_run(conn, run)
        asked_and_ended(run)
        remote.cards.clear()
    real = remote._more
    monkeypatch.setattr(remote, "_more", lambda method, ws, what, m, query, body: httpx.Response(422) if m[8] == "card" else
                        real(method, ws, what, m, query, body))  # a card loam can't read: restricted too
    assert cleo.post(f"{API}/memory/ask", json={"question": "swim"}).json()["withheld"] is True


def test_ask_memory_counts_a_peer_card_made_while_the_chat_ran(owner, remote, mem, app, make, orchestrator, conn, monkeypatch):
    """Cards are read before the chat and after it: one made while Honcho's chat ran restricts the answer too."""
    cleo = make("cleo", "write")
    below_profile(owner, cleo)
    real = remote._chat

    def carding(ws, peer, body):
        said = real(ws, peer, body)  # answered from no card, as the chat had none when it began
        remote.cards[(WORKSPACE, peer, "owner")] = ["The owner swims at the lido on Fridays"]
        return said

    monkeypatch.setattr(remote, "_chat", carding)
    withheld = cleo.post(f"{API}/memory/ask", json={"question": "Where does the owner swim?"}).json()
    assert withheld["answer"] is None and withheld["withheld"] is True
    remote.cards.clear()
    run = run_as(app, owner, orchestrator, cleo)
    assert run.post(f"{API}/memory/ask", json={"question": "swim"}).json()["answer"] and restricted_run(conn, run)


def test_ask_memory_asks_at_most_10_a_run_and_outside_a_run_10_an_hour_refusing_past_it_without_asking_honcho(
        owner, remote, mem, app, make, orchestrator, conn, monkeypatch):
    ben = make("ben", "write")
    real, chatted = remote._chat, []

    def chatting(ws, peer, body):  # each ask logged before Honcho is asked, so asks made at once can't all slip under the cap
        chatted.append(peer)
        assert conn.execute("SELECT count(*) FROM memory_log WHERE action = 'ask' AND outcome != 'refused'").fetchone()[0] == len(chatted)
        assert conn.execute("SELECT outcome FROM memory_log ORDER BY id DESC LIMIT 1").fetchone()[0] == "failed"  # ok once it answers
        return real(ws, peer, body)

    monkeypatch.setattr(remote, "_chat", chatting)
    run = run_as(app, owner, orchestrator, ben)
    for _ in range(memory.ASK_CAP):
        assert run.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 200
    asked = len(chats(remote))
    refused = run.post(f"{API}/memory/ask", json={"question": "tea"})
    assert refused.status_code == 429 and refused.json()["error"] == {"code": "too_many_questions",
                                                                      "message": "ask_memory: at most 10 questions a run"}
    assert run.tool("ask_memory", question="tea")[0] is True  # the tool says so too, an error
    assert len(chats(remote)) == asked  # Honcho asked no more
    assert run.get(f"{API}/memory", params={"query": "tea"}).status_code == 200  # recall has no cap
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"ask": 10, "refused": 2, "recall": 1}
    shown = owner.get(f"/ui/api/agents/{ben.id}/runs").json()["runs"][0]
    assert shown["memory"] == {"ask": 10, "refused": 2, "recall": 1}
    asked_and_ended(run)
    run = run_as(app, owner, orchestrator, ben)  # a new run starts at 0
    assert run.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 200
    asked_and_ended(run)

    remote.llm = False  # outside a run, its own token: 10 an hour, failed ones counted (Honcho may have spent on them)
    assert ben.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 503
    remote.llm = True
    for _ in range(memory.ASK_CAP - 1):
        assert ben.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 200
    asked = len(chats(remote))
    refused = ben.post(f"{API}/memory/ask", json={"question": "tea"})
    assert refused.status_code == 429 and refused.json()["error"]["message"] == "ask_memory: at most 10 questions an hour"
    assert len(chats(remote)) == asked
    with db.write(conn):  # the oldest of them, over an hour ago: one ask frees up
        conn.execute("UPDATE memory_log SET at = ? WHERE id = (SELECT min(id) FROM memory_log WHERE run_id IS NULL AND outcome != 'refused')",
                     (memory._iso(datetime.now(UTC) - memory.ASK_HOUR - timedelta(seconds=1)),))
    assert ben.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 200
    assert ben.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 429
    assert make("cleo", "write").post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 200  # each agent its own
    ask_memory = next(t for t in mcp.TOOLS if t.name == "ask_memory")
    for said in (bundle.PRIMER, ask_memory.description):  # what the agent reads names the cap as it is
        assert f"at most {memory.ASK_CAP} a run" in said


def test_ask_memory_made_while_memory_is_unavailable_is_never_refused_nor_counted_by_the_cap(owner, remote, mem, app, make, orchestrator, conn):
    ben = make("ben", "write")
    run = run_as(app, owner, orchestrator, ben)
    owner.patch(f"{INT}/{mem}", json={"enabled": False})
    for _ in range(memory.ASK_CAP + 1):
        down = run.post(f"{API}/memory/ask", json={"question": "tea"})
        assert down.status_code == 503 and down.json()["error"]["code"] == "memory_unavailable"
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"failed": 11}
    owner.patch(f"{INT}/{mem}", json={"enabled": True})
    for _ in range(memory.ASK_CAP):
        assert run.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 200
    assert run.post(f"{API}/memory/ask", json={"question": "tea"}).status_code == 429
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"failed": 11, "ask": 10, "refused": 1}


def test_ask_memory_reads_a_malformed_evidence_as_none_which_restricts(owner, remote, mem, app, make, monkeypatch):
    ben = make("ben", "write")
    assert ben.post(f"{API}/memory", json={"text": "The owner takes tea, never coffee"}).status_code == 201
    real = remote._chat
    for shape in ({"conclusions": []}, {"messages": []}, {"conclusions": "none", "messages": []}, {"conclusions": [1], "messages": []},
                  {"conclusions": [], "messages": ["m1"]}, []):
        monkeypatch.setattr(remote, "_chat", lambda ws, peer, body: httpx.Response(200, json=real(ws, peer, body).json() | {"evidence": shape}))
        withheld = ben.post(f"{API}/memory/ask", json={"question": "tea"}).json()
        assert withheld["answer"] is None and withheld["withheld"] is True, shape


def test_level_by_fails_closed_on_a_message_and_on_another_views_conclusion_however_clear_its_record(conn):
    """Each rule on its own: what Honcho read puts the answer at your profile's level (at least restricted) for one reason
    only, the rest clear; else the highest of the agent's own records (ADR 0066)."""
    agent = 7
    with db.write(conn):
        for cid in ("c-own", "c-other"):
            conn.execute("INSERT INTO memory (agent_id, conclusion_id, source, level, created_at) VALUES (?, ?, 'agent', 0, 'x')", (agent, cid))
    own = {"id": "c-own", "observer_id": honcho.peer(agent), "observed_id": "owner"}
    assert memory._level_by(conn, agent, {"conclusions": [own], "messages": []}) == 0  # all clear
    assert memory._level_by(conn, agent, {"conclusions": [own], "messages": [{"id": "m1"}]}) == 1  # a message, however clear the rest
    for other in ({"id": "c-other", "observer_id": honcho.peer(agent + 1), "observed_id": "owner"},
                  {"id": "c-other", "observer_id": honcho.peer(agent), "observed_id": honcho.peer(agent + 1)},
                  {"id": "c-other", "observer_id": "owner", "observed_id": "owner"}):
        assert memory._level_by(conn, agent, {"conclusions": [own, other], "messages": []}) == 1, other  # its record is clear
    assert memory._level_by(conn, agent, None) == 1
    with db.write(conn):
        conn.execute("UPDATE memory SET level = 2 WHERE conclusion_id = 'c-own'")
    assert memory._level_by(conn, agent, {"conclusions": [own], "messages": []}) == 2  # its own record's


def test_access_narrowed_while_honcho_answers_keeps_the_answer_from_the_agents_own_token(owner, remote, mem, app, make, monkeypatch):
    """The judgment is made after Honcho answers: an agent narrowed meanwhile gets nothing outside a run."""
    assistant = make("assistant", "read", "write")
    yours(remote, "owner: plays the cello in an orchestra.")
    handable = agents.handable

    def narrowing(real):
        def call(self, *a, **k):
            out = real(self, *a, **k)
            monkeypatch.setattr(agents, "handable", lambda *x, **y: 0)  # you narrowed assistant as Honcho answered
            return out
        return call

    monkeypatch.setattr(honcho.Honcho, "ask", narrowing(honcho.Honcho.ask))
    monkeypatch.setattr(honcho.Honcho, "representation", narrowing(honcho.Honcho.representation))
    said = assistant.post(f"{API}/memory/ask", json={"question": "cello"}).json()
    assert said["answer"] is None and said["withheld"] is True
    monkeypatch.setattr(agents, "handable", handable)  # handed it again, until the representation answers
    assert "shared" not in assistant.get(f"{API}/memory", params={"query": "cello"}).json()


def test_the_months_an_agents_direct_conclusions_can_be_in_are_utc_months_from_its_making_to_now():
    at = lambda *a: datetime(*a, tzinfo=UTC)  # noqa: E731
    assert honcho.months(3, at(2025, 11, 30, 23, 59), at(2026, 2, 1)) == ["agent-3-2025-11", "agent-3-2025-12", "agent-3-2026-01", "agent-3-2026-02"]
    assert honcho.months(3, at(2026, 11, 5), at(2026, 11, 5, 1)) == ["agent-3-2026-11"]
    assert honcho.months(3, at(2026, 11, 5), at(2026, 10, 20)) == ["agent-3-2026-10", "agent-3-2026-11"]  # a clock set back
    berlin = datetime(2026, 12, 1, 0, 30, tzinfo=ZoneInfo("Europe/Berlin"))  # still November in UTC
    assert honcho.months(3, berlin, berlin) == ["agent-3-2026-11"] == [honcho.month(3, berlin.astimezone(UTC))]


# --- your chats (ADR 0020) ---------------------------------------------------------------------------------


CHAT = "/ui/api/chat/conversations"


def chat_with(owner, agent, text: str) -> dict:
    r = owner.post(CHAT, json={"agent_id": agent.id, "text": text})
    assert r.status_code == 201, r.text
    return r.json()


def chat_on(owner, conversation_id: str, text: str, to=None) -> dict:
    r = owner.post(f"{CHAT}/{conversation_id}/messages", json={"text": text} | ({"agent_id": to.id} if to else {}))
    assert r.status_code == 201, r.text
    return r.json()


def answered(app, owner, orchestrator, agent, **body) -> None:
    run = run_as(app, owner, orchestrator, agent)
    run.get(f"{API}/tags")  # it reads your goals when it may (`ended`)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Answered", "reply": "A long answer", **body}).status_code == 200


def test_your_chat_message_becomes_one_memory_of_the_agent_you_addressed_and_a_chat_turn_makes_no_other(owner, remote, mem, app, make, orchestrator, conn):
    assistant, ben = make("assistant", "write"), make("ben", "write")
    c = chat_with(owner, assistant, "Book the ferry for Friday")
    chat_on(owner, c["id"], "Find the timetable", to=ben)
    assert records(conn) == [(assistant.id, "chat", None, None, None, 0, False, "Your owner said to you in a chat: Book the ferry for Friday"),
                             (ben.id, "chat", None, None, None, 0, False, "Your owner said to you in a chat: Find the timetable")]
    # No memory of the reply or the run: the summary and the reply are the conversation's, and a chat run keeps no episode.
    answered(app, owner, orchestrator, assistant)
    answered(app, owner, orchestrator, ben)
    assert len(records(conn)) == 2 and episodes(conn) == []
    memory.work(app.state.integrations, mem)
    assert [(c_["observer_id"], c_["content"]) for c_ in remote.conclusions] == [
        (honcho.peer(assistant.id), "Your owner said to you in a chat: Book the ferry for Friday"),
        (honcho.peer(ben.id), "Your owner said to you in a chat: Find the timetable")]
    assert recalled(assistant, "ferry") == ["Your owner said to you in a chat: Book the ferry for Friday"]
    assert recalled(ben, "ferry") == ["Your owner said to you in a chat: Find the timetable"]  # its own only: however far, never assistant's
    assert [m["text"] for m in listed(owner, source="chat")["memories"]] == [
        "Your owner said to you in a chat: Find the timetable", "Your owner said to you in a chat: Book the ferry for Friday"]


@pytest.mark.parametrize("concluding", [False, True])
def test_a_chat_message_is_one_memory_of_a_restricted_addressee_and_never_your_words_in_a_session(owner, remote, mem, app, make, conn, concluding):
    """Unlike a comment (`memory.yours`), whether Honcho concludes from your words makes no difference: the shared view isn't
    fed from a chat, so a restricted agent would otherwise have nothing, and every restricted agent would read it."""
    if concluding:
        concluded(app, mem, conn)
    cleo = make("cleo", "read", "write")  # restricted
    posted = len(remote.messages)
    chat_with(owner, cleo, "Mira's volleyball moves to Thursdays")
    assert records(conn) == [(cleo.id, "chat", None, None, None, 1, False, "Your owner said to you in a chat: Mira's volleyball moves to Thursdays")]
    assert memory.derived(conn) is concluding
    assert conn.execute("SELECT count(*) FROM memory_message WHERE source != 'comment'").fetchone()[0] == 0
    memory.work(app.state.integrations, mem)
    assert len(remote.messages) == posted  # not a word of it goes to a session of the shared view


def test_a_chat_message_is_restricted_when_the_conversation_is(owner, remote, mem, app, make, orchestrator, conn):
    cleo = make("cleo", "read", "write")  # restricted
    c = chat_with(owner, cleo, "What is due?")
    assert records(conn)[0][5] == 1
    answered(app, owner, orchestrator, cleo)
    assert owner.get(f"{CHAT}/{c['id']}").json()["restricted"] is True
    chat_on(owner, c["id"], "And Friday?")
    assert records(conn)[1][5] == 1


def test_what_you_write_during_a_turn_on_its_way_is_kept_at_what_the_chat_holds_never_at_its_clearance(owner, remote, mem, app, make,
                                                                                                         orchestrator, conn, monkeypatch):
    """Your words can only answer what a run has read, so their memory is marked at the chat's level as it is
    (chat.level_of `so_far`): a turn on its way counts at what its run has read so far, never at its agent's clearance,
    which only decides whom the chat may be addressed to. `keep` floors the mark at the agent's own level, so the level
    passed to it is what's looked at."""
    persona = make("persona", "read", "write")
    assert owner.patch(f"/ui/api/agents/{persona.id}", json={"clearance": "private", "code": owner.code()}).status_code == 200
    flags, real = [], memory.keep
    monkeypatch.setattr(memory, "keep", lambda conn, agent_id, source, text, level, **more: (flags.append(level), real(conn, agent_id, source, text, level, **more))[1])
    c = chat_with(owner, persona, "What is due?")  # the chat has seen nothing yet
    chat_on(owner, c["id"], "And Friday?")  # its turn is on its way, cleared for private, and has read nothing
    assert (owner.get(f"{CHAT}/{c['id']}").json()["level"], owner.get(f"{CHAT}/{c['id']}").json()["level_settled"]) == ("private", "standard")
    run = run_as(app, owner, orchestrator, persona)
    with db.write(conn):
        conn.execute("UPDATE agent_run SET level = 2 WHERE id = ?", (run.run_id,))  # it read a #private goal: its partial may hold it
    chat_on(owner, c["id"], "And Monday?")
    assert flags == [0, 0, 2] and [r[5] for r in records(conn)] == [1, 1, 2]  # 1: the persona's own level (all goals, your profile)


def test_deleting_a_chat_drops_its_memories_still_waiting_and_keeps_those_written(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    written = chat_with(owner, assistant, "Written already")
    memory.work(app.state.integrations, mem)
    waiting = chat_with(owner, assistant, "Still waiting")
    other = chat_with(owner, assistant, "Another chat's")
    assert owner.delete(f"{CHAT}/{written['id']}").status_code == 204
    assert owner.delete(f"{CHAT}/{waiting['id']}").status_code == 204
    assert [(r[1], r[6], r[7]) for r in records(conn)] == [("chat", True, None), ("chat", False, "Your owner said to you in a chat: Another chat's")]
    assert recalled(assistant, "Written") == ["Your owner said to you in a chat: Written already"]  # yours to delete on User & Memory
    assert owner.get(f"{CHAT}/{other['id']}").status_code == 200


def test_a_chat_message_while_memory_is_off_keeps_nothing_and_what_waits_a_week_goes(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")
    chat_with(owner, assistant, "Remember this")
    assert memory.purge(conn, datetime.now(UTC) + memory.KEEP + timedelta(days=1)) == 1
    assert records(conn) == []
    assert owner.patch(f"{INT}/{mem}", json={"enabled": False}).status_code == 200
    chat_with(owner, assistant, "And this")
    assert records(conn) == []


# --- what happened: search_episodes ------------------------------------------------------------------


def said(app, mem, conn, text: str, *, source: str, goal_id: str | None = None, comment_id: str | None = None,
         source_id: int | None = None) -> None:
    """Your words, kept as memory.yours keeps them (a memory_message row and its source) and posted to Honcho; a comment
    that reached an agent was kept so already (loam.comments)."""
    with db.write(conn):
        if not (comment_id and conn.execute("SELECT 1 FROM memory_message WHERE comment_id = ?", (comment_id,)).fetchone()):
            conn.execute("INSERT INTO memory_message (ref, session, source, goal_id, comment_id, source_id, level, created_at, kept_at, text)"
                         " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)", (f"said:{text}", f"goal-{goal_id}" if goal_id else f"conversation-{source_id}",
                                                                   source, goal_id, comment_id, source_id, memory._iso(), memory._iso(), text))
    memory.work(app.state.integrations, mem)


def hits(agent, q: str, **params) -> list[tuple]:
    r = agent.get(f"{API}/memory/episodes", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return [(h["kind"], h["agent_id"], h["text"]) for h in r.json()["hits"]]


def searches(remote) -> list[dict]:
    return [b for m, p, b in remote.requests if m == "POST" and p.endswith("/search")]


CLEAR_A = "5 November 2026: prepared the owner's site visit with Tomas Okafor at the lighthouse."
CLEAR_B = "6 November 2026: booked the lighthouse ferry for the owner and Tomas Okafor."
MARKED = "6 November 2026: read the owner's private notes on the lighthouse budget."


@pytest.fixture
def happened(owner, remote, mem, app, make, orchestrator, conn):
    """Three agents' episodes, posted: assistant's clear, ben's clear and one kept while ben read private data; your words;
    and a message loam has no row for (a check's, another client's). Cleo reads private data; assistant and ben don't."""
    assistant, ben, cleo = make("assistant", "write"), make("ben", "write"), make("cleo", "read", "write")
    assert hits(assistant, "lighthouse") == [] and searches(remote) == []  # nothing posted: Honcho isn't asked
    ended(app, owner, orchestrator, assistant, CLEAR_A)
    ended(app, owner, orchestrator, ben, CLEAR_B)
    scopes(owner, ben, "read", "write")
    ended(app, owner, orchestrator, ben, MARKED)
    scopes(owner, ben, "write")
    concluded(app, mem, conn)  # your words, posted, from a source loam didn't record: never handed over
    goal = owner.post("/ui/api/goals", json={"title": "Practice", "horizon": "day", "date": "2026-11-06"}).json()
    said(app, mem, conn, "Mira's volleyball moves to Thursdays", source="comment", goal_id=goal["id"],
         comment_id=comment(owner, goal["id"], "Mira's volleyball moves to Thursdays")["id"])  # your comment on a goal
    memory.work(app.state.integrations, mem)
    remote.sessions[(WORKSPACE, "elsewhere")] = {"peers": set(), "configuration": {}}
    remote._posted(WORKSPACE, "elsewhere", [{"peer_id": "agent-99", "content": "the lighthouse keeper's log", "metadata": {"source": "episode",
                                                                                                                      "restricted": False}}])
    return assistant, ben, cleo


def test_search_episodes_finds_every_agents_clear_episodes_for_an_unrestricted_agent_judged_by_loams_rows(owner, remote, mem, app,
                                                                                                             happened, orchestrator, conn):
    assistant, ben, _ = happened
    assert hits(assistant, "lighthouse Tomas") == [("episode", ben.id, CLEAR_B), ("episode", assistant.id, CLEAR_A)]  # another agent's too, best first
    assert searches(remote)[-1] == {"query": "lighthouse Tomas", "limit": 100, "filters": {  # Honcho's most: judged, then cut
        "peer_id": {"in": [honcho.peer(assistant.id), honcho.peer(ben.id)]}, "metadata": {"source": "episode", "restricted": False}}}
    assert hits(assistant, "volleyball") == []  # never your words
    # Honcho's message update lets anyone with the workspace key change a message's metadata: then Honcho rightly answers
    # MARKED to an unrestricted search, and CLEAR_B as assistant's. loam's rows still decide, in and out of a run.
    next(m for m in remote.messages if m["content"] == MARKED)["metadata"].update(restricted=False, agent=assistant.id)
    next(m for m in remote.messages if m["content"] == CLEAR_B)["metadata"].update(agent=assistant.id)
    assert MARKED in [m["content"] for m in remote._search(WORKSPACE, searches(remote)[-1] | {"query": "lighthouse"}).json()]
    assert hits(assistant, "lighthouse") == [("episode", ben.id, CLEAR_B), ("episode", assistant.id, CLEAR_A)]  # not MARKED; CLEAR_B ben's
    run = run_as(app, owner, orchestrator, assistant)
    assert hits(run, "lighthouse") == [("episode", ben.id, CLEAR_B), ("episode", assistant.id, CLEAR_A)] and not restricted_run(conn, run)
    asked_and_ended(run)
    remote.leak = True  # a Honcho answering whatever it was asked: loam's rows still decide
    assert sorted(hits(assistant, "lighthouse")) == sorted([("episode", assistant.id, CLEAR_A), ("episode", ben.id, CLEAR_B)])  # not MARKED, not the log
    assert hits(assistant, "volleyball") == []
    run = run_as(app, owner, orchestrator, assistant)
    assert len(run.tool("search_episodes", q="lighthouse")[1]["hits"]) == 2 and not restricted_run(conn, run)  # the tool is the route
    assert hits(run, "volleyball") == [] and not restricted_run(conn, run)  # in a run too: your words never reach it
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"search": 2}


def test_search_episodes_from_since_compares_instants_and_drops_what_honcho_answers_from_before(owner, remote, mem, app, happened, conn):
    assistant, _, _ = happened
    berlin = ZoneInfo(app.state.settings.timezone)
    with db.write(conn):  # assistant's run ended at 23:30 on 4 November in Berlin, 22:30 UTC: the 4th there, whatever UTC's date
        conn.execute("UPDATE memory_episode SET created_at = '2026-11-04T22:30:00.000Z' WHERE agent_id = ?", (assistant.id,))
    assert [h[2] for h in hits(assistant, "lighthouse", since="2026-11-04")] == [CLEAR_B, CLEAR_A]
    assert searches(remote)[-1]["filters"]["created_at"] == {"gte": "2026-11-03T23:00:00.000Z"}  # midnight in Berlin, as an instant
    assert datetime(2026, 11, 4, tzinfo=berlin).astimezone(UTC) == datetime(2026, 11, 3, 23, 0, tzinfo=UTC)
    remote.leak = True  # Honcho answering from before: loam's own date drops it
    assert [h[2] for h in hits(assistant, "lighthouse", since="2026-11-05")] == [CLEAR_B]
    for bad in ({"q": ""}, {"q": "x" * 501}, {"q": "x", "limit": 21}, {"q": "x", "limit": 0}, {"q": "x", "since": "5 November"},
                {"q": "x", "since": "0001-01-01"}, {"q": "x", "since": "1969-12-31"}):  # before 1970: 422, never an overflow
        assert assistant.get(f"{API}/memory/episodes", params=bad).status_code == 422, bad


def test_search_episodes_a_restricted_agent_finds_everything_loam_posted_and_each_restricted_hit_restricts_its_run(
        owner, remote, mem, app, happened, orchestrator, conn):
    assistant, ben, cleo = happened
    run = run_as(app, owner, orchestrator, cleo)
    freed(conn, run)
    assert hits(run, "Tomas") == [("episode", ben.id, CLEAR_B), ("episode", assistant.id, CLEAR_A)] and not restricted_run(conn, run)
    assert searches(remote)[-1]["filters"] == {"peer_id": {"in": [honcho.peer(assistant.id), honcho.peer(ben.id), "owner"]}}
    assert ("episode", ben.id, MARKED) in hits(run, "lighthouse") and restricted_run(conn, run)  # a restricted episode
    freed(conn, run)
    assert hits(run, "volleyball")[0][:2] == ("words", None) and restricted_run(conn, run)  # your words, as the shared view
    remote.leak = True
    assert "the lighthouse keeper's log" not in [h[2] for h in hits(run, "lighthouse")]  # no row of loam's: never handed over
    with pytest.raises(memory.ApiError) as err:  # an owner's API token: refused before anything is asked
        memory.search_episodes(None, conn, agents.OWNER_ID, "x")
    assert err.value.status == 403 and err.value.code == "agents_only"


def test_search_episodes_narrowed_while_honcho_answers_keeps_the_restricted_hits_from_the_agents_own_token(
        owner, remote, mem, app, happened, monkeypatch):
    _, ben, cleo = happened
    real = honcho.Honcho.search

    def narrowing(self, *a, **k):
        out = real(self, *a, **k)
        monkeypatch.setattr(agents, "handable", lambda *x, **y: 0)  # you narrowed cleo as Honcho answered
        return out

    monkeypatch.setattr(honcho.Honcho, "search", narrowing)
    found = hits(cleo, "lighthouse")
    assert ("episode", ben.id, CLEAR_B) in found and ("episode", ben.id, MARKED) not in found


def test_search_episodes_leaves_out_what_honcho_answers_in_a_shape_it_does_not_read(owner, remote, mem, app, happened, monkeypatch):
    assistant, _, _ = happened
    real = remote._search
    known = next(m["id"] for m in remote.messages if m["content"] == CLEAR_A)  # an id loam has a row for, its content wrong
    monkeypatch.setattr(remote, "_search", lambda ws, body: httpx.Response(200, json=[*real(ws, body).json(), "junk", {"id": 5, "content": "x"},
                                                                                      {"id": "m-x"}, {"id": known}, {"id": known, "content": None},
                                                                                      {"id": known, "content": 5}]))
    assert [h[2] for h in hits(assistant, "lighthouse")] == [CLEAR_B, CLEAR_A]  # never "None" or "5" as CLEAR_A's text
    monkeypatch.setattr(remote, "_search", lambda ws, body: httpx.Response(200, json={"items": []}))
    assert assistant.get(f"{API}/memory/episodes", params={"q": "lighthouse"}).status_code == 503


def test_the_checks_message_search_fails_when_honcho_answers_outside_the_session_it_was_scoped_to(owner, remote, mem, app, conn, capsys,
                                                                                                   monkeypatch):
    """Search_episodes relies on Honcho's search keeping to its filters; the check says when it doesn't."""
    real = remote._search
    monkeypatch.setattr(remote, "_search", lambda ws, body: httpx.Response(200, json=[*real(ws, body).json(), {"id": "m-elsewhere", "content": "x"}]))
    assert check(app, conn, remote, mem) == 1
    out = capsys.readouterr().out
    assert features_of(out)["message search"] == "fails" and "it answered messages outside the session it was scoped to" in out


def test_search_episodes_never_gives_your_words_to_an_unrestricted_agents_run_restricted_by_what_it_read(owner, remote, mem, app,
                                                                                                          happened, orchestrator, conn):
    """What restricts a run lets it pass on less; it never opens your words or the shared view to it (ADR 0032)."""
    assistant, _, _ = happened
    run = run_as(app, owner, orchestrator, assistant)
    with db.write(conn):
        conn.execute("UPDATE agent_run SET level = 1 WHERE id = ?", (run.run_id,))
    assert hits(run, "volleyball") == []
    assert "owner" not in searches(remote)[-1]["filters"]["peer_id"]["in"] and "metadata" in searches(remote)[-1]["filters"]


def test_search_episodes_with_honcho_down_answers_503_and_the_run_carries_on(owner, remote, mem, app, happened, orchestrator, conn):
    assistant, _, _ = happened
    run = run_as(app, owner, orchestrator, assistant)
    remote.down()
    failed = run.get(f"{API}/memory/episodes", params={"q": "lighthouse"})
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "memory_unavailable"
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"failed": 1}


@pytest.mark.parametrize("answer, said", [
    (lambda found: [*found, "junk"], "it answered entries loam can't read"),
    (lambda found: found, "a metadata filter none of the check's messages matches answered HTTP 200 with"),
])
def test_the_checks_message_search_fails_on_entries_it_cant_read_and_on_a_metadata_filter_honcho_ignores(owner, remote, mem, app, conn,
                                                                                                          capsys, monkeypatch, answer, said):
    """loam narrows an unrestricted agent's search by peer and metadata too; the check proves Honcho keeps to them.
    Here Honcho ignores the metadata filter, and in the first case answers an entry loam can't read as well."""
    real = remote._search

    def search(ws, body):
        found = real(ws, body | {"filters": {k: v for k, v in body["filters"].items() if k != "metadata"}}).json()
        return httpx.Response(200, json=answer(found))

    monkeypatch.setattr(remote, "_search", search)
    assert check(app, conn, remote, mem) == 1
    out = capsys.readouterr().out
    assert features_of(out)["message search"] == "fails" and said in out


@pytest.fixture
def sources(owner, remote, mem, app, make, conn):
    """Dora reads your private data through grants on two private accounts, Alpha and Charlie, and the goals assigned to
    her (`assigned`). Your words from each kind of source: a comment on her goal and on another; a message on Alpha, and
    on Bravo, which she has no grant on; and words whose source loam never recorded."""
    dora = make("dora", "assigned", "write")
    alpha, bravo, charlie = (ready(app, owner, f"owner@{n}", "yours", level="restricted") for n in ("alpha", "bravo", "charlie"))
    assert grant(owner, dora, {"account_id": alpha, "level": "read"}, {"account_id": charlie, "level": "read"}).status_code == 200
    assert memory.shared(conn, dora.id)
    hers = owner.post("/ui/api/goals", json={"title": "Dora's", "horizon": "day", "date": "2026-11-06", "assignee_id": dora.id}).json()
    other = owner.post("/ui/api/goals", json={"title": "Not hers", "horizon": "day", "date": "2026-11-06"}).json()
    where = {}
    for text, row in (("Ana's volleyball on her goal", {"source": "comment", "goal_id": hers["id"]}),
                      ("Ben's volleyball on another goal", {"source": "comment", "goal_id": other["id"]}),
                      ("Cy's volleyball on Alpha", {"source": "message", "source_id": next(iter(resources(owner, alpha).values()))}),
                      ("Di's volleyball on Bravo", {"source": "message", "source_id": next(iter(resources(owner, bravo).values()))}),
                      ("Ed's volleyball from nowhere", {"source": "message"})):
        if row["source"] == "comment":
            row["comment_id"] = comment(owner, row["goal_id"], text)["id"]
        said(app, mem, conn, text, **row)
        where[text] = row
    return dora, {"hers": hers, "other": other, "alpha": alpha, "bravo": bravo, "charlie": charlie}, where


def found_words(agent, q: str = "volleyball") -> list[str]:
    return sorted(text for kind, _, text in hits(agent, q) if kind == "words")


def test_a_restricted_agent_finds_your_words_only_from_sources_it_could_open_itself(owner, remote, mem, app, sources, orchestrator, conn):
    """Decided 2026-11-06: search's rule. Left out silently: no count, no hint, and the run stays free."""
    dora, _, _ = sources
    run = run_as(app, owner, orchestrator, dora)
    freed(conn, run)
    for q in ("Ben", "Di", "Ed"):  # another goal, an account without a grant, a source loam never recorded
        assert run.get(f"{API}/memory/episodes", params={"q": q}).json() == {"hits": []} and not restricted_run(conn, run), q
    assert found_words(run) == ["Ana's volleyball on her goal", "Cy's volleyball on Alpha"] and restricted_run(conn, run)


def test_your_words_from_a_source_that_is_gone_or_narrowed_away_are_left_out(owner, remote, mem, app, sources, conn, monkeypatch):
    dora, made, _ = sources
    assert found_words(dora) == ["Ana's volleyball on her goal", "Cy's volleyball on Alpha"]
    real, reach = honcho.Honcho.search, goals.reach

    def narrowing(self, *a, **k):  # her goals taken from her reach as Honcho answered: judged after it did
        out = real(self, *a, **k)
        monkeypatch.setattr(goals, "reach", lambda *x, **y: set())
        return out

    monkeypatch.setattr(honcho.Honcho, "search", narrowing)
    assert found_words(dora) == ["Cy's volleyball on Alpha"]
    monkeypatch.setattr(honcho.Honcho, "search", real)
    monkeypatch.setattr(goals, "reach", reach)
    assert found_words(dora) == ["Ana's volleyball on her goal", "Cy's volleyball on Alpha"]
    ana = conn.execute("SELECT comment_id FROM memory_message WHERE goal_id = ?", (made["hers"]["id"],)).fetchone()[0]
    assert owner.delete(f"/ui/api/comments/{ana}").status_code == 204  # the comment deleted, its goal still hers
    assert found_words(dora) == ["Cy's volleyball on Alpha"]
    assert owner.delete(f"/ui/api/goals/{made['hers']['id']}").status_code in (200, 204)  # its goal deleted
    assert owner.delete(f"/ui/api/accounts/{made['alpha']}").status_code in (200, 204)  # its account removed: Charlie keeps her restricted
    assert memory.shared(conn, dora.id) and found_words(dora) == []
    second = owner.post("/ui/api/goals", json={"title": "Dora's second", "horizon": "day", "date": "2026-11-06", "assignee_id": dora.id}).json()
    said(app, mem, conn, "Fay's volleyball on her second goal", source="comment", goal_id=second["id"],
         comment_id=comment(owner, second["id"], "Fay's volleyball on her second goal")["id"])
    scopes(owner, dora, "read", "write")  # every goal in her reach now, the other one too: only its deletion takes hers out
    assert found_words(dora) == ["Ben's volleyball on another goal", "Fay's volleyball on her second goal"]
    assert owner.delete(f"/ui/api/goals/{second['id']}").status_code in (200, 204)  # its comment stays, with the deleted goal
    assert conn.execute("SELECT 1 FROM comment WHERE goal_id = ?", (second["id"],)).fetchone()
    assert found_words(dora) == ["Ben's volleyball on another goal"]


def test_your_words_are_judged_by_loams_record_of_their_source_never_honchos_metadata(owner, remote, mem, app, sources):
    dora, made, _ = sources
    for m in remote.messages:  # metadata changed behind loam's back: the other goal's comment now names hers
        if m["content"] == "Ben's volleyball on another goal":
            m["metadata"].update(goal=made["hers"]["id"])
    assert "Ben's volleyball on another goal" not in found_words(dora)


def test_an_unrestricted_agent_never_finds_your_words_even_from_a_source_it_could_open(owner, remote, mem, app, happened, make, conn,
                                                                                        orchestrator):
    """Your words are for agents restricted by their access (ADR 0032), and then only from what they could open: an
    unrestricted agent with your comment on its own goal still finds none, even from a Honcho answering everything."""
    fred = make("fred", "assigned", "write")
    goal = owner.post("/ui/api/goals", json={"title": "Fred's", "horizon": "day", "date": "2026-11-06", "assignee_id": fred.id}).json()
    said(app, mem, conn, "Gus's volleyball on Fred's goal", source="comment", goal_id=goal["id"],
         comment_id=comment(owner, goal["id"], "Gus's volleyball on Fred's goal")["id"])
    assert not memory.shared(conn, fred.id)
    remote.leak = True
    assert hits(fred, "Gus") == []
    run = run_as(app, owner, orchestrator, fred)  # in a run too, where nothing would withhold them once handed over
    assert hits(run, "Gus") == [] and not restricted_run(conn, run)


def test_what_dora_cant_open_makes_way_for_the_next_match_so_the_count_says_nothing(owner, remote, mem, app, sources):
    """The rule: a hidden match makes way for the next one. Ben's, Di's and Ed's outrank hers for this query; with
    `limit` 1 she still gets her best, not nothing."""
    dora, _, _ = sources
    q = "volleyball Ben Di Ed"
    assert [h[2] for h in hits(dora, q, limit=1)] == ["Cy's volleyball on Alpha"] and searches(remote)[-1]["limit"] == 100
    assert [h[2] for h in hits(dora, q)] == ["Cy's volleyball on Alpha", "Ana's volleyball on her goal"]


def test_your_words_on_a_switched_off_account_or_a_resource_its_grant_leaves_out_are_left_out(owner, remote, mem, app, sources, conn):
    dora, made, _ = sources
    first, second = list(resources(owner, made["alpha"]).values())[:2]
    said(app, mem, conn, "Ivy's volleyball in Alpha's other folder", source="message", source_id=second)
    said(app, mem, conn, "Hal's volleyball on Charlie", source="message", source_id=next(iter(resources(owner, made["charlie"]).values())))
    assert {"Ivy's volleyball in Alpha's other folder", "Hal's volleyball on Charlie"} <= set(found_words(dora))  # whole grants
    assert grant(owner, dora, {"account_id": made["alpha"], "level": "read", "resources": [first]},
                 {"account_id": made["charlie"], "level": "read"}).status_code == 200  # Alpha's grant narrowed to one folder
    words = found_words(dora)
    assert "Ivy's volleyball in Alpha's other folder" not in words and "Cy's volleyball on Alpha" in words
    assert owner.patch(f"/ui/api/accounts/{made['charlie']}", json={"enabled": False}).status_code == 200  # Charlie switched off
    assert memory.shared(conn, dora.id) and "Hal's volleyball on Charlie" not in found_words(dora)


def test_scopes_narrowed_while_honcho_answers_count_too(owner, remote, mem, app, sources, monkeypatch):
    """Her scopes as authentication derives them, asked again after Honcho answers: `assigned` taken away meanwhile, her
    goal's words are left out; never more than her token's."""
    dora, _, _ = sources
    real, api_scopes = honcho.Honcho.search, agents.api_scopes

    def narrowing(self, *a, **k):
        out = real(self, *a, **k)
        monkeypatch.setattr(agents, "api_scopes", lambda row: api_scopes(row) - {"assigned"})  # you took `assigned` away
        return out

    monkeypatch.setattr(honcho.Honcho, "search", narrowing)
    assert found_words(dora) == ["Cy's volleyball on Alpha"]


def test_a_restricted_hit_beyond_limit_never_shown_never_restricts_the_run(owner, remote, mem, app, happened, orchestrator, conn):
    """Only what's handed over restricts a run: a restricted episode ranked past `limit` isn't."""
    _, ben, cleo = happened
    run = run_as(app, owner, orchestrator, cleo)
    freed(conn, run)
    assert hits(run, "ferry lighthouse", limit=1) == [("episode", ben.id, CLEAR_B)]  # MARKED ranks second: never shown
    assert not restricted_run(conn, run)


def test_a_restricted_hit_kept_from_a_narrowed_agent_makes_way_for_the_next_clear_one(owner, remote, mem, app, happened, monkeypatch):
    """Outside a run, an agent narrowed while Honcho answers isn't given the restricted hit ranked first: the next clear
    one takes its place, so `limit` 1 still answers one."""
    _, ben, cleo = happened
    real = honcho.Honcho.search

    def narrowing(self, *a, **k):
        out = real(self, *a, **k)
        monkeypatch.setattr(agents, "handable", lambda *x, **y: 0)  # you narrowed cleo as Honcho answered
        return out

    monkeypatch.setattr(honcho.Honcho, "search", narrowing)
    assert hits(cleo, "budget lighthouse", limit=1) == [("episode", ben.id, CLEAR_B)]  # MARKED ranks first: kept from her


def test_an_agent_deleted_while_honcho_answers_opens_none_of_your_words(owner, remote, mem, app, sources, monkeypatch):
    dora, _, _ = sources
    real, get = honcho.Honcho.search, agents.get

    def deleting(self, *a, **k):
        out = real(self, *a, **k)

        def gone(conn, agent_id):
            if agent_id == dora.id:
                raise NotFound("No such agent")  # you deleted dora as Honcho answered
            return get(conn, agent_id)

        monkeypatch.setattr(agents, "get", gone)
        return out

    monkeypatch.setattr(honcho.Honcho, "search", deleting)
    assert found_words(dora) == []


# --- what memory says about the day's people: briefing_inputs -----------------------------------------

MEETINGS_DAY = "2026-10-21"
TOMAS = "owner: interviews Tomas Okafor for the design role and makes the hiring call."
INES = "owner: Ines Varga is the owner's sister-in-law and runs the harbour museum."


def day_people(agent, day: str = MEETINGS_DAY) -> dict[str, list | None]:
    """Each event's people with what memory says of each, from the day's `people`."""
    r = agent.get(f"{API}/briefing/inputs", params={"date": day})
    assert r.status_code == 200, r.text
    said = r.json().get("people", {})
    return {e["title"]: [{"person": n, "memory": said[n]} for n in e["people"]] if "people" in e else None for e in r.json()["events"]}


def represented(remote) -> list[str]:
    return [b["search_query"] for m, p, b in remote.requests if m == "POST" and p.endswith("/peers/owner/representation")]


@pytest.fixture
def meetings(owner, remote, mem, app, settings, make):
    """The day's meetings: an interview whose title names a contact and whose organizer is no contact (never asked), one you organised,
    a lunch naming another contact in other case, and the interview's contact again; what the shared view concludes about
    the two contacts, and something unrelated. Assistant writes the briefing: `read` and `reading`, so restricted."""
    from test_briefing import event, seed_calendar
    allow(owner, agents.OWNER_ID, ME, "Owner.Two@Example.net")  # yours, the second as you typed it
    for name in ("Tomas Okafor", "Ines Varga"):
        assert owner.post("/ui/api/contacts", json={"name": name}).status_code == 201
    seed_calendar(settings,
                  event("e1", "Interview with Tomas Okafor", "09:00", "10:00", day=MEETINGS_DAY,
                        data={"organizer": {"name": "Mira Lindqvist", "email": "mira@example.net"}}),
                  event("e2", "Planning", "11:00", "11:30", day=MEETINGS_DAY, data={"organizer": {"name": "Alex Example", "email": "owner.two@example.NET"}}),  # you, any case
                  event("e3", "Lunch with ines varga", "12:00", "13:00", day=MEETINGS_DAY),
                  event("e4", "Tomas Okafor: debrief", "16:00", "16:30", day=MEETINGS_DAY),
                  event("e5", "Talk by Ines Vargas", "17:00", "18:00", day=MEETINGS_DAY))  # another name: whole words only
    for text in (TOMAS, INES, "owner: plays the cello in an orchestra."):
        yours(remote, text)
    return make("assistant", "read", "reading")


def test_briefing_inputs_say_what_memory_knows_about_each_events_people_and_restrict_the_run(owner, remote, mem, app, meetings,
                                                                                             orchestrator, conn):
    assistant = meetings
    run = run_as(app, owner, orchestrator, assistant)
    freed(conn, run)
    got = day_people(run)
    tomas = [{"person": "Tomas Okafor", "memory": f"[{c['created_at']}] {TOMAS}"} for c in remote.conclusions if c["content"] == TOMAS]
    assert got == {"Interview with Tomas Okafor": tomas,  # its organizer isn't a contact: never asked; the cello line left out
                   "Planning": None,  # you organised it: nobody to ask about
                   "Lunch with ines varga": [{"person": "Ines Varga", "memory": next(f"[{c['created_at']}] {INES}" for c in remote.conclusions
                                                                                   if c["content"] == INES)}],
                   "Tomas Okafor: debrief": tomas,  # asked once, shown on each event naming him
                   "Talk by Ines Vargas": None}
    assert represented(remote) == ["Tomas Okafor", "Ines Varga"]  # each once, never you, never an organizer who isn't a contact
    sent = [b for m, p, b in remote.requests if p.endswith("/peers/owner/representation")][-1]
    assert (sent["search_top_k"], sent["include_most_frequent"], sent["max_conclusions"]) == (memory.PERSON_TOP, False, memory.PERSON_TOP)
    assert restricted_run(conn, run)  # the shared view restricts it
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"recall": 1}  # one recall an inputs call
    with closing(db.connect(app.state.settings.db_path)) as c:  # what POST /briefing checks against asks memory nothing
        asked = len(remote.requests)
        plain = briefing.inputs(c, date(2026, 10, 21), app.state.integrations.now(), app.state.settings.timezone)
        assert len(remote.requests) == asked and "people" not in plain and not any("people" in e for e in plain["events"])


def test_what_memory_says_about_someone_is_capped_and_at_most_ten_names_a_day_are_asked(owner, remote, mem, app, settings, make):
    from test_briefing import event, seed_calendar
    names = [f"Guest{n:02d} Example" for n in range(12)]
    for n, name in enumerate(names):
        assert owner.post("/ui/api/contacts", json={"name": name}).status_code == 201
        if n != 3:  # memory knows nothing of the fourth: still one of the ten asked, and the eleventh never is
            yours(remote, f"owner: {name} " + "visits the lighthouse " * 50)
    seed_calendar(settings, *(event(f"g{n}", f"Tea with {name}", f"{8 + n // 2:02d}:{30 * (n % 2):02d}", day=MEETINGS_DAY)
                              for n, name in enumerate(names)))
    assistant = make("assistant", "read", "reading")
    got = day_people(assistant)
    assert represented(remote) == names[:10]  # the first ten by start
    assert [t for t, p in got.items() if p] == [f"Tea with {n}" for k, n in enumerate(names[:10]) if k != 3]
    assert all(len(p[0]["memory"]) == memory.PERSON_MAX and p[0]["memory"].endswith("…") for p in got.values() if p)


def test_briefing_inputs_answer_without_people_when_memory_is_off_failing_slow_or_unreadable(owner, remote, mem, app, meetings, monkeypatch):
    assistant = meetings
    with_people = assistant.get(f"{API}/briefing/inputs", params={"date": MEETINGS_DAY}).json()
    assert [e["title"] for e in with_people["events"] if "people" in e] == ["Interview with Tomas Okafor", "Lunch with ines varga",
                                                                             "Tomas Okafor: debrief"]
    without = {k: v for k, v in with_people.items() if k != "people"} | {
        "events": [{k: v for k, v in e.items() if k != "people"} for e in with_people["events"]]}
    remote.down()
    assert assistant.get(f"{API}/briefing/inputs", params={"date": MEETINGS_DAY}).json() == without  # Honcho down: as before
    remote.up()
    real = remote._more
    monkeypatch.setattr(remote, "_more", lambda method, ws, what, m, query, body: httpx.Response(200, json={"representation": [TOMAS]})
                        if m[8] == "representation" else real(method, ws, what, m, query, body))
    assert assistant.get(f"{API}/briefing/inputs", params={"date": MEETINGS_DAY}).json() == without  # an answer loam can't read
    monkeypatch.setattr(remote, "_more", real)
    monkeypatch.setattr(memory, "PEOPLE_BUDGET", -1.0)  # out of time before the first name: nobody asked
    asked = len(represented(remote))
    assert assistant.get(f"{API}/briefing/inputs", params={"date": MEETINGS_DAY}).json() == without and len(represented(remote)) == asked
    monkeypatch.setattr(memory, "PEOPLE_BUDGET", 15.0)
    timeouts = []
    call = honcho.Api.call
    monkeypatch.setattr(honcho.Api, "call", lambda self, path, body, method="POST", timeout=None: (
        timeouts.append(timeout) if path.endswith("/representation") else None, call(self, path, body, method, timeout))[1])
    assistant.get(f"{API}/briefing/inputs", params={"date": MEETINGS_DAY})
    assert timeouts == [memory.PEOPLE_TIMEOUT] * 2  # each person's a short wait


def test_briefing_inputs_people_are_for_agents_the_shared_view_is_for_and_judged_after_honcho_answers(owner, remote, mem, app, meetings,
                                                                                                         make, conn, monkeypatch):
    assistant = meetings
    ben = make("ben", "write")  # unrestricted: no memory of the shared view, nothing asked
    asked, request = len(remote.requests), SimpleNamespace(app=app, state=SimpleNamespace())
    assert memory.about(request, conn, ben.id, ["Tomas Okafor"]) is None and len(remote.requests) == asked
    assert memory.about(request, conn, assistant.id, []) is None and len(remote.requests) == asked
    assert memory.about(request, conn, assistant.id, ["owner", "agent-7", "e"]) is None and len(remote.requests) == asked  # never asked about
    real = honcho.Honcho.representation

    def narrowing(self, *a, **k):
        out = real(self, *a, **k)
        monkeypatch.setattr(agents, "handable", lambda *x, **y: 0)  # you narrowed assistant as Honcho answered
        return out

    monkeypatch.setattr(honcho.Honcho, "representation", narrowing)
    assert all(p is None for p in day_people(assistant).values())  # her own token, no longer restricted: nothing of it



def test_names_are_matched_as_whole_words_and_never_a_peers(owner, remote, mem, app, settings, make):
    """What a line or a title names is a whole-word match (memory.mentions: a one-word name as written); memory is never
    asked about a peer's name, a one-letter one, or a shorter contact's name inside a longer one's."""
    from test_briefing import event, seed_calendar
    for name in ("Ines Varga", "Ines", "May", "Owner", "J"):
        assert owner.post("/ui/api/contacts", json={"name": name}).status_code == 201
    seed_calendar(settings,
                  event("w1", "Lunch with Ines Varga", "09:00", day=MEETINGS_DAY),  # not "Ines" too
                  event("w2", "May planning", "10:00", day=MEETINGS_DAY),
                  event("w3", "Sync with Owner", "11:00", day=MEETINGS_DAY),
                  event("w4", "Ines alone", "13:00", day=MEETINGS_DAY),
                  event("w5", "Call J", "15:00", day=MEETINGS_DAY))
    for text in ("owner: Ines Vargas is a rival curator in the next town.", "owner: Ines Varga runs the harbour museum.",
                 "owner: was dismayed by the ferry's delay.", "owner: the ferry may move to a later slot.",
                 "owner: May Lindgren chairs the board."):
        yours(remote, text)
    got = day_people(make("assistant", "read", "reading"))
    assert represented(remote) == ["Ines Varga", "May", "Ines"]  # never "Owner" or "J"
    memory_of = {p["person"]: sorted(line.split("] ", 1)[1] for line in p["memory"].splitlines()) for ps in got.values() if ps for p in ps}
    assert memory_of == {"Ines Varga": ["owner: Ines Varga runs the harbour museum."],  # not the rival, Ines Vargas
                         "May": ["owner: May Lindgren chairs the board."],  # not "dismayed", not "may move"
                         "Ines": ["owner: Ines Varga runs the harbour museum.", "owner: Ines Vargas is a rival curator in the next town."]}
    assert got["Sync with Owner"] is None and got["Call J"] is None


def test_an_organizer_is_asked_about_only_by_a_contacts_address_and_then_by_the_contacts_name(owner, remote, mem, app, settings, make):
    """Decided 2026-11-06: an invite's display name is whoever sent it's to write, so it never decides; its address
    does, when it's a contact's email, and then by the contact's own name; held by contacts of different names, nobody.
    Yours is never asked about, even as a contact's."""
    from test_briefing import event, seed_calendar
    allow(owner, agents.OWNER_ID, ME)
    for name, email in (("Tomas Okafor", "tomas@example.org"), ("Tomas Okafor", "t.okafor@work.example"),  # one person, two contacts
                        ("Ines Varga", "museum@example.org"), ("Harbour Museum", "museum@example.org"),  # two names, one address
                        ("Lea Brandt", "lea@example.org"), ("lea  brandt", "LEA@example.org"),  # one name twice: one person
                        ("Yourself", ME)):
        assert owner.post("/ui/api/contacts", json={"name": name, "email": email}).status_code == 201
    outside = "x@evil.example"
    seed_calendar(settings, *(event(f"o{n}", f"Meeting {n}", f"{8 + n:02d}:00", day=MEETINGS_DAY, data={"organizer": org})
                              for n, org in enumerate([
                                  {"name": "Tomas Okafor", "email": outside},  # a contact's name from outside
                                  {"name": "Dr. Tomas Okafor", "email": outside},
                                  {"name": "Ada Lindqvist", "email": "ada@outside.example"},  # no contact: never by name
                                  {"name": "Someone Else", "email": "Tomas@Example.org"},  # his address, any display name, any case
                                  {"email": "t.okafor@work.example"},  # his other address, no display name
                                  {"name": "Front desk", "email": "museum@example.org"},  # contacts of different names: nobody
                                  {"name": "Lea", "email": "lea@example.org"},  # contacts of the same name: one person
                                  {"name": "Alex Example", "email": ME.upper()}])))  # yours, though a contact's too
    for text in ("owner: Tomas Okafor makes the hiring call.", "owner: Ines Varga runs the harbour museum.", "owner: Harbour Museum opens at nine.",
                 "owner: Lea Brandt keeps the boat."):
        yours(remote, text)
    got = day_people(make("assistant", "read", "reading"))
    assert represented(remote) == ["Tomas Okafor", "Lea Brandt"]  # never Ada, never by a display name, never a shared address, never you
    assert [got[f"Meeting {n}"] and [p["person"] for p in got[f"Meeting {n}"]] for n in range(8)] == [
        None, None, None, ["Tomas Okafor"], ["Tomas Okafor"], None, ["Lea Brandt"], None]


def test_names_memory_may_not_be_asked_about_never_take_one_of_the_ten(owner, remote, mem, app, settings, make):
    """The cap counts names memory may be asked about: a peer's name or a one-letter one first leaves all ten for the rest."""
    from test_briefing import event, seed_calendar
    names = [f"Guest{n:02d} Example" for n in range(10)]
    for name in ["Owner", "agent-3", *names]:
        assert owner.post("/ui/api/contacts", json={"name": name}).status_code == 201
    seed_calendar(settings, event("u1", "Owner sync", "08:00", day=MEETINGS_DAY), event("u2", "agent-3 review", "08:30", day=MEETINGS_DAY),
                  *(event(f"g{n}", f"Tea with {name}", f"{9 + n:02d}:00", day=MEETINGS_DAY) for n, name in enumerate(names)))
    day_people(make("assistant", "read", "reading"))
    assert represented(remote) == names


def test_what_memory_says_is_cut_after_the_lines_that_name_the_person_are_picked(owner, remote, mem, app, meetings):
    """A long line that shares the name's words without naming them, ranked first, mustn't push the person's own line past
    the cut."""
    yours(remote, "owner: Tomas met Ada Okafor at the harbour, " + "and they talked about the lighthouse " * 25)
    got = day_people(meetings)
    assert got["Interview with Tomas Okafor"][0]["memory"].endswith(TOMAS)


def test_the_days_people_stay_within_the_time_budget(owner, remote, mem, app, settings, make, monkeypatch):
    """Each call gets what's left of PEOPLE_BUDGET, at most PEOPLE_TIMEOUT, and none is made with under PEOPLE_FLOOR left:
    with every call taking all it's given, the day's stay within the budget."""
    from test_briefing import event, seed_calendar
    names = [f"Guest{n:02d} Example" for n in range(6)]
    for name in names:
        assert owner.post("/ui/api/contacts", json={"name": name}).status_code == 201
    seed_calendar(settings, *(event(f"t{n}", f"Tea with {name}", f"{9 + n:02d}:00", day=MEETINGS_DAY) for n, name in enumerate(names)))
    clock = [1000.0]
    monkeypatch.setattr(memory.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(memory, "PEOPLE_BUDGET", 12.0)
    given = []

    def slow(self, ctx, query, limit, *, most_derived=True, timeout=None):
        given.append(timeout)
        clock[0] += timeout  # a Honcho that takes all the time it's given
        return ""

    monkeypatch.setattr(honcho.Honcho, "representation", slow)
    day_people(make("assistant", "read", "reading"))
    assert given == [5.0, 5.0, 2.0] and sum(given) <= memory.PEOPLE_BUDGET  # 12 s: two whole, what's left, then none
    monkeypatch.setattr(memory, "PEOPLE_BUDGET", 10.3)
    given.clear()
    day_people(make("ben", "read", "reading"))
    assert given == [5.0, 5.0]  # 0.3 s left: under the floor, nobody else asked


def test_the_check_shows_the_line_its_conclusion_is_on_in_a_representation(owner, remote, mem, app, conn, capsys):
    """An earlier change reads a representation a line at a time, one conclusion a line: the check shows the line its own conclusion is
    on, for you to see that on your Honcho (scripts/memory-check.sh)."""
    assert check(app, conn, remote, mem) == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("  representation with search_query:"))
    assert re.search(rf"; its line: \[[^\]]+\] {re.escape(cli.CHECK_CONCLUSION)}$", line), line  # the fake's: a date, then it


# --- USER.md's review: memory's card of you, and the nightly task ----------------------------------


def test_owner_card_gives_a_restricted_agent_the_card_and_restricts_its_run(owner, remote, mem, app, make, orchestrator, conn):
    assistant = make("assistant", "read", "write")
    run = run_as(app, owner, orchestrator, assistant)
    freed(conn, run)
    assert run.get(f"{API}/memory/card").json() == {"facts": [], "reason": memory.NO_CARD}  # no peer yet: 404
    remote.peers.add((WORKSPACE, "owner"))
    assert run.get(f"{API}/memory/card").json() == {"facts": [], "reason": memory.NO_CARD}  # a peer, no card yet: null
    assert not restricted_run(conn, run)  # nothing of the shared view reached it
    card = ["Owner works as a head teacher.", "Owner prefers coffee to tea."]
    remote.cards[(WORKSPACE, "owner", "owner")] = card
    failed, got = run.tool("owner_card")
    assert not failed and got == {"facts": card, "reason": None}
    assert restricted_run(conn, run)  # the shared view's: it restricts the run, as recall's `shared` does
    assert ("GET", f"/v3/workspaces/{WORKSPACE}/peers/owner/card") in [(m, p) for m, p, _ in remote.requests]
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"recall": 3}


def test_owner_card_is_403_for_an_unrestricted_agent_and_empty_with_honcho_off(owner, remote, app, make, conn):
    scribe, assistant = make("scribe", "write"), make("assistant", "read", "write")
    r = scribe.get(f"{API}/memory/card")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "restricted_only")
    with pytest.raises(memory.ApiError) as err:  # an owner's API token: never the shared view's card
        memory.owner_card(None, conn, agents.OWNER_ID)
    assert err.value.status == 403
    assert assistant.get(f"{API}/memory/card").json() == {"facts": [], "reason": memory.NOT_SET_UP}  # no Honcho at all
    iid = connect(owner, remote)
    remote.peers.add((WORKSPACE, "owner"))
    remote.cards[(WORKSPACE, "owner", "owner")] = ["A fact."]
    assert assistant.get(f"{API}/memory/card").json()["facts"] == ["A fact."]
    owner.patch(f"{INT}/{iid}", json={"enabled": False})
    assert assistant.get(f"{API}/memory/card").json() == {"facts": [], "reason": memory.NOT_SET_UP}  # switched off
    owner.patch(f"{INT}/{iid}", json={"enabled": True})
    remote.down()
    r = assistant.get(f"{API}/memory/card")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "memory_unavailable")  # failing: the agent carries on


def test_the_review_task_is_refreshed_at_start_like_the_briefings(owner, remote, mem, app, settings, conn, monkeypatch):
    """REVIEW_TASK is loam's text, as briefing.TASK is: a task whose notes are still an earlier text of loam's gets
    today's at start; notes you changed are yours and stay."""
    import hashlib
    owner.post("/ui/api/agents", json={"name": "Assistant", "scopes": ["read", "write"]})
    assert memory.setup_review(conn, "assistant", settings.timezone, plan=True) == (
        ["Assistant gets the task 'Review USER.md' every day at 04:00, from tomorrow"], [])  # an hour after 03:00; nothing made yet
    assert conn.execute("SELECT count(*) FROM goal WHERE title = ?", (memory.REVIEW_TITLE,)).fetchone()[0] == 0
    done, lacks = memory.setup_review(conn, "assistant", settings.timezone)
    assert done == ["Done: Assistant has the task 'Review USER.md' every day at 04:00, from tomorrow"] and lacks == []
    for name in ("owner_card", "user_profile", "suggest_user_profile", "user_profile_suggestions"):
        assert f"`{name}`" in memory.REVIEW_TASK
    old = "Review USER.md, as loam once said it."
    with db.write(conn):
        [series] = conn.execute("SELECT id FROM goal WHERE title = ?", (memory.REVIEW_TITLE,)).fetchall()
        mine = goals.create(conn, {"title": memory.REVIEW_TITLE, "horizon": "day", "date": date(2026, 10, 20), "notes_md": "My own notes."}, agents.OWNER_ID)[0]
        conn.execute("UPDATE goal SET notes_md = ? WHERE id = ?", (old, series["id"]))
    monkeypatch.setattr(memory, "OLD_REVIEW_TASKS", frozenset({hashlib.sha256(old.encode()).hexdigest()}))
    from loam.app import create_app
    create_app(settings)  # a start
    notes = dict(conn.execute("SELECT id, notes_md FROM goal WHERE title = ?", (memory.REVIEW_TITLE,)).fetchall())
    assert notes == {series["id"]: memory.REVIEW_TASK, mine["id"]: "My own notes."}
    # one it has already is left as it is, --at too, and its time said (yours to move in the planner)
    assert memory.setup_review(conn, "assistant", settings.timezone, "06:00") == (
        ["Assistant already has the task 'Review USER.md' at 04:00; move it in the planner"], [])
    with db.write(conn):  # you took its time away in the planner: it says so, never "at None"
        conn.execute("UPDATE goal SET start_time = NULL, end_time = NULL WHERE title = ?", (memory.REVIEW_TITLE,))
    assert memory.setup_review(conn, "assistant", settings.timezone)[0] == ["Assistant already has the task 'Review USER.md' with no time; move it in the planner"]


def test_the_review_says_what_it_lacks_and_takes_its_time(owner, remote, app, settings, conn):
    owner.post("/ui/api/agents", json={"name": "Scribe", "scopes": ["write"], "clearance": "standard", "code": owner.code()})
    done, lacks = memory.setup_review(conn, "scribe", settings.timezone)
    assert done == ["Scribe can't get the task yet: with memory or its nightly dream off, give it a time with --at"]
    assert [why.split(":")[0].split(",")[0] for why in lacks] == ["memory isn't on", "Scribe can't read memory's view of you"]
    iid = connect(owner, remote)
    owner.patch(f"{INT}/{iid}", json={"code": owner.code(), "config": {"base_url": "http://honcho-api:8000", "dream_at": ""}})
    done, lacks = memory.setup_review(conn, "scribe", settings.timezone, "05:30")
    assert done == ["Done: Scribe has the task 'Review USER.md' every day at 05:30, from tomorrow"]
    assert lacks[0].startswith("the nightly dream is off")
    owner.patch(f"{INT}/{iid}", json={"code": owner.code(), "config": {"base_url": "http://honcho-api:8000", "dream_at": "23:30"}})
    assert memory.review_at(conn) == "00:30"
    with pytest.raises(ValueError, match="no agent named 'nobody'"):
        memory.setup_review(conn, "nobody", settings.timezone)


# --- your past words, sent once (the migration) ---------------------------------------------------------------


def backfill(app, conn, since=None, dry_run=False) -> list[str]:
    out = io.StringIO()
    assert cli.memory_backfill(conn, app.state.settings, since, dry_run, out=out) == 0
    return out.getvalue().splitlines()


def test_the_backfill_sends_your_past_words_that_reached_an_agent_once_oldest_first_as_if_written_today(owner, remote, app, make, conn):
    """docs/OPERATIONS.md L14: written before your words went to memory (here: before memory was set up at all), they go now, each
    as it would today: its own date, session and restricted mark, and the agents' own memories where they'd keep one."""
    assistant, ben = make("assistant", "assigned", "write"), make("ben", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    ben_at = ready(app, owner, "ben@", "agent", agent_id=ben.id, level="restricted")
    assert grant(owner, ben, {"account_id": ben_at, "level": "send"}).status_code == 200
    message("1", ME, "Flat", "The offer for the flat goes in on Friday", verified=True, conversation="flat")  # to ben, private
    message("2", "eve@x.org", "Flat", "Eve's words, never yours", verified=True)
    pull(app, ben_at)
    followed = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()  # assistant follows it
    said = {"followed": comment(owner, followed["id"], "Use the new folder")}
    mine = owner.post("/ui/api/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    said["mention"] = comment(owner, mine["id"], "@ben have a look at the budget")
    said["alone"] = comment(owner, owner.post("/ui/api/goals", json={"title": "Mine", "horizon": "day", "date": "2026-10-20"}).json()["id"],
                            "No agent ever saw this")
    trashed = owner.post("/ui/api/goals", json={"title": "Gone", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, trashed["id"], "@assistant never mind")  # it reached her, but its goal is in the trash now
    assert owner.delete(f"/ui/api/goals/{trashed['id']}").status_code in (200, 204)
    quiet = owner.post("/ui/api/goals", json={"title": "Quiet", "horizon": "day", "date": "2026-10-20"}).json()
    edited = comment(owner, quiet["id"], "Nobody was told")  # an edit's mention reached her; an edit never sent your words
    assert owner.patch(f"/ui/api/comments/{edited['id']}", json={"body_md": "@assistant now you know"}).status_code == 200
    with db.write(conn):  # written back then: its inbox items too
        for key, at in (("followed", "2026-09-02T08:00:00.000Z"), ("mention", "2026-08-15T10:00:00.000Z"), ("alone", "2026-08-01T10:00:00.000Z")):
            conn.execute("UPDATE comment SET created_at = ? WHERE id = ?", (at, said[key]["id"]))
            conn.execute("UPDATE inbox_item SET created_at = ? WHERE comment_id = ?", (at, said[key]["id"]))
    mem = connect(owner, remote)
    assert words(conn) == [] and records(conn) == []  # memory came later: nothing of that is in it

    assert backfill(app, conn, dry_run=True) == [
        "3 of your words reached an agent and aren't in memory yet:", "  2 comments, 1 message",
        "  2026-08: 1 (1 comment, 0 messages)", "  2026-09: 1 (1 comment, 0 messages)", "  2026-10: 1 (0 comments, 1 message)",
        "  above standard: 1", "  Honcho's deriver: 3 messages, about 24 conclusions (about 8 a message), a call to your Honcho's LLM for each batch",
        "  the agents' own memories of them: 3"]
    assert words(conn) == [] and records(conn) == []  # the dry run wrote nothing
    assert backfill(app, conn, since="2026-09", dry_run=True)[:2] == ["2 of your words reached an agent and aren't in memory yet, from 2026-09 on:",
                                                                     "  1 comment, 1 message"]

    assert backfill(app, conn)[-1] == ("kept 3 of your words for memory, oldest first: the memory job sends today's first, then 50 of these"
                                       " every 30 s; Settings → Sources → Memory shows how many are sent")
    item = conn.execute("SELECT id, starts_at FROM item WHERE remote_key = '1'").fetchone()
    flat = memory.session("conversation", f"{ben_at}:flat")
    assert words(conn) == [  # oldest first, each in its session, restricted as its source is
        (f"comment:{said['mention']['id']}", f"goal-{mine['id']}", "comment", None, said["mention"]["id"], mine["id"], 0, 0, "@ben have a look at the budget"),
        (f"comment:{said['followed']['id']}", f"goal-{followed['id']}", "comment", None, said["followed"]["id"], followed["id"], 0, 0, "Use the new folder"),
        ("message:fake:<1@fake>", flat, "message", item["id"], None, None, 1, 0, "The offer for the flat goes in on Friday")]
    assert [tuple(r) for r in conn.execute("SELECT created_at, backfill FROM memory_message ORDER BY id")] == [
        ("2026-08-15T10:00:00.000Z", 1), ("2026-09-02T08:00:00.000Z", 1), (item["starts_at"], 1)]
    # ben reads a private account: restricted, so are his own memories
    assert sorted((r[0], r[1], r[5]) for r in records(conn)) == sorted([(ben.id, "comment", 1), (assistant.id, "comment", 0), (ben.id, "message", 1)])
    assert backfill(app, conn) == ["0 of your words reached an agent and aren't in memory yet"]  # a second run: nothing new
    assert len(words(conn)) == 3 and len(records(conn)) == 3

    memory.work(app.state.integrations, mem)
    assert [(m["session_id"], m["created_at"], m["metadata"]["restricted"]) for m in remote.messages] == [
        (f"goal-{mine['id']}", "2026-08-15T10:00:00.000Z", False), (f"goal-{followed['id']}", "2026-09-02T08:00:00.000Z", False),
        (flat, item["starts_at"], True)]
    assert owner.get(f"{INT}/{mem}").json()["backfill"] == {"sent": 3, "total": 3}


def test_the_backfill_needs_memory_and_your_words_on_and_a_month_for_since(owner, remote, mem, app, conn):
    assert owner.get(f"{INT}/{mem}").json()["backfill"] is None  # never ran
    settings_of(owner, mem, send_words=False)
    with pytest.raises(LookupError, match="Send my words to memory is off"):
        backfill(app, conn)
    assert owner.patch(f"{INT}/{mem}", json={"enabled": False}).status_code == 200
    with pytest.raises(LookupError, match="Memory isn't set up"):
        backfill(app, conn)
    for wrong in ("2026-13", "2026-9", "26-09", "2026-09-01"):
        with pytest.raises(ValueError, match="--since wants a month as YYYY-MM"):
            cli.month(wrong)


def test_the_memory_job_sends_todays_words_first_then_at_most_50_backfilled_ones_a_tick_oldest_first(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "write")  # unrestricted: she keeps her own memory of each too
    with db.write(conn):
        for n in reversed(range(60)):  # kept newest first: sent oldest first all the same
            memory.yours(conn, [assistant.id], "comment", f"Past word {n:02d}", False, ref=f"comment:past-{n}", session="goal-past", said="",
                         at=f"2026-09-{1 + n // 3:02d}T{n % 3:02d}:00:00.000Z", backfill=True)
        memory.yours(conn, [assistant.id], "comment", "Today's word", False, ref="comment:today", session="goal-today", said="")
    memory.work(app.state.integrations, mem)
    assert [m["content"] for m in remote.messages] == ["Today's word", *(f"Past word {n:02d}" for n in range(50))]
    assert remote.conclusions[0]["content"] == "Today's word"  # her own memory of it too, before the backfilled ones
    assert owner.get(f"{INT}/{mem}").json()["backfill"] == {"sent": 50, "total": 60}
    memory.work(app.state.integrations, mem)
    assert [m["content"] for m in remote.messages][51:] == [f"Past word {n:02d}" for n in range(50, 60)]
    assert memory.backfilled(conn) == {"sent": 60, "total": 60}


def test_the_backfill_keeps_no_second_memory_of_its_own_for_an_agent_that_has_one(owner, remote, mem, app, make, conn):
    """Your words reached assistant while they didn't go to memory: she kept her own memory of them then. The backfill sends
    the words, and keeps her none again."""
    assistant = make("assistant", "assigned", "write")
    followed = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()
    settings_of(owner, mem, send_words=False)
    said = comment(owner, followed["id"], "Use the new folder")
    assert [(r[0], r[4]) for r in records(conn)] == [(assistant.id, said["id"])] and words(conn) == []
    settings_of(owner, mem, send_words=True)
    assert backfill(app, conn, dry_run=True)[-1] == "  the agents' own memories of them: 0"
    backfill(app, conn)
    assert [(r[0], r[4]) for r in records(conn)] == [(assistant.id, said["id"])] and [w[0] for w in words(conn)] == [f"comment:{said['id']}"]


def test_the_backfills_own_memories_never_hold_up_todays_words_on_a_slow_honcho(owner, remote, mem, app, make, conn, monkeypatch):
    assistant = make("assistant", "write")  # unrestricted: each word makes a memory of her own too
    with db.write(conn):
        for n in range(25):
            memory.yours(conn, [assistant.id], "comment", f"Past {n}", False, ref=f"comment:p{n}", session="goal-p", said="",
                         at="2026-09-01T00:00:00.000Z", backfill=True)
        memory.yours(conn, [assistant.id], "comment", "Today's word", False, ref="comment:today", session="goal-today", said="")
    clock = [0.0]

    def slow():  # each look at the clock a second later: the budget runs out within the job
        clock[0] += 1.0
        return clock[0]

    monkeypatch.setattr(memory.time, "monotonic", slow)
    memory.work(app.state.integrations, mem)
    assert [m["content"] for m in remote.messages][:1] == ["Today's word"]
    assert [c["content"] for c in remote.conclusions][:1] == ["Today's word"]  # her own of today's first, then the backfill's
    assert memory.backfilled(conn)["sent"] < 25  # what's left goes next time


# --- an agent's memory switch (ADR 0063's 4a′) -------------------------------------------------------------------------


def switch(owner, agent, on: bool) -> None:
    assert owner.patch(f"/ui/api/agents/{agent.id}", json={"keep_memories": on}).json()["keep_memories"] is on


def memory_off(r) -> bool:
    return r.status_code == 403 and r.json()["error"]["code"] == "memory_off"


def test_switched_off_an_agent_keeps_nothing_new_of_any_source_and_still_recalls_what_it_kept(owner, remote, mem, app, make, orchestrator, conn):
    """remember and keep_episode answer 403 memory_off; a run's end, a chat turn, your comment and your message keep
    nothing of it; recall still answers its old memories, asking Honcho; your words still go to the shared view."""
    assistant = make("assistant", "assigned", "write")
    allow(owner, agents.OWNER_ID, ME)
    assistant_at = ready(app, owner, "assistant@", "agent", agent_id=assistant.id)
    assert grant(owner, assistant, {"account_id": assistant_at, "level": "send"}).status_code == 200
    assert assistant.post(f"{API}/memory", json={"text": "Owner likes tea"}).status_code == 201
    switch(owner, assistant, False)
    asked = len(remote.requests)

    assert memory_off(assistant.post(f"{API}/memory", json={"text": "Owner likes coffee"})) and len(remote.requests) == asked  # Honcho isn't asked
    failed, said = assistant.tool("remember", text="Owner likes coffee")
    assert failed and "switched memory off" in json.dumps(said)
    run = run_as(app, owner, orchestrator, assistant)
    assert memory_off(run.put(f"{API}/memory/episode", json={"text": "Planned the owner's day"}))
    assert memory_off(run.post(f"{API}/memory", json={"text": "Owner likes coffee"}))
    assert memory.audit(conn, [run.run_id])[run.run_id] == {"refused": 2}  # the run's audit says so; no ask, so no cap counts them
    assert memory._over_cap(conn, assistant.id, run.run_id) is None
    mine = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()  # she follows it
    comment(owner, mine["id"], "Use the new folder")
    message("1", ME, "Q3", "Here are the Q3 numbers, file them please", verified=True)
    pull(app, assistant_at)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Filed"}).status_code == 200
    chat_with(owner, assistant, "Book the ferry for Friday")

    assert [(r[1], r[7]) for r in records(conn)] == [("agent", None)] and episodes(conn) == []  # only the one from before
    assert [w[8] for w in words(conn)] == ["Use the new folder", "Here are the Q3 numbers, file them please"]  # yours, as yours
    assert recalled(assistant, "tea") == ["Owner likes tea"]  # switching off forgets nothing
    memory.work(app.state.integrations, mem)
    assert [c["content"] for c in remote.conclusions] == ["Owner likes tea"]


def test_switched_off_mid_run_it_takes_effect_at_once_and_what_waits_stays_in_loam_until_it_is_on_again(owner, remote, mem, app, make,
                                                                                                        orchestrator, conn):
    """The episode kept before the switch is dropped at the run's end; the memory job posts nothing waiting of an agent
    switched off, which stays in loam, and posts it once the switch is on again."""
    assistant, ben = make("assistant", "write"), make("ben", "write")
    mine = assistant.post(f"{API}/goals", json={"title": "Plan", "horizon": "day", "date": "2026-10-20"}).json()
    comment(owner, mine["id"], "Keep it short")  # waits for the job, as hers
    told = ended(app, owner, orchestrator, ben, "Planned the owner's week")  # ben's episode waits too
    run = run_as(app, owner, orchestrator, assistant)
    tell(run, "Started on the owner's month")
    switch(owner, assistant, False)
    switch(owner, ben, False)
    assert memory_off(run.put(f"{API}/memory/episode", json={"text": "Rewritten"}))  # at once, mid-run
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "Done"}).status_code == 200
    assert episodes(conn) == [(told.run_id, ben.id, honcho.episodes(ben.id, told.run_id), 0, False, "Planned the owner's week")]

    memory.work(app.state.integrations, mem)
    assert remote.conclusions == [] and [m["content"] for m in remote.messages] == ["Keep it short"]  # your words alone
    assert [r[6] for r in records(conn)] == [0] and episodes(conn)[0][4] == 0  # still in loam, waiting
    assert memory.due(conn) == []  # nothing the job may post: it isn't run for them
    switch(owner, assistant, True)
    switch(owner, ben, True)
    memory.work(app.state.integrations, mem)
    assert [c["content"] for c in remote.conclusions] == [f"Your owner commented on goal {mine['id']}: Keep it short"]
    assert [m["content"] for m in remote.messages] == ["Keep it short", "Planned the owner's week"]


def test_the_backfill_keeps_no_memory_of_words_you_wrote_while_the_agents_memory_was_off(owner, remote, mem, app, make, conn):
    """Off and your words off when you wrote it, both on since: the backfill sends your words, and keeps the agent no
    memory of its own of them, by its version when you posted it, compared as instants: 08:00+02:00 is before 07:00Z."""
    assistant = make("assistant", "assigned", "write")
    followed = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()
    switch(owner, assistant, False)
    settings_of(owner, mem, send_words=False)
    said = comment(owner, followed["id"], "Use the new folder")
    switch(owner, assistant, True)
    settings_of(owner, mem, send_words=True)
    with db.write(conn):  # saved and written in that order, apart in time: the switch then is the version before the word
        off = conn.execute("SELECT max(version) FROM agent_version WHERE agent_id = ? AND json_extract(snapshot_json, '$.keep_memories') = 0",
                           (assistant.id,)).fetchone()[0]
        conn.execute("UPDATE agent_version SET created_at = '2026-09-01T08:00:00.000Z' WHERE agent_id = ? AND version < ?", (assistant.id, off))
        conn.execute("UPDATE agent_version SET created_at = '2026-09-02T05:00:00.000Z' WHERE agent_id = ? AND version = ?", (assistant.id, off))
        conn.execute("UPDATE comment SET created_at = '2026-09-02T08:00:00+02:00' WHERE id = ?", (said["id"],))
        conn.execute("UPDATE inbox_item SET created_at = '2026-09-02T06:00:00.000Z' WHERE comment_id = ?", (said["id"],))
    assert records(conn) == [] and words(conn) == []
    assert backfill(app, conn, dry_run=True)[-1] == "  the agents' own memories of them: 0"
    backfill(app, conn)
    assert records(conn) == [] and [w[0] for w in words(conn)] == [f"comment:{said['id']}"]  # your words only
    with db.write(conn):  # switched off at 07:00Z, after you posted it at 06:00Z (later only as text): it keeps one
        conn.execute("DELETE FROM memory_message")
        conn.execute("UPDATE agent_version SET created_at = '2026-09-02T07:00:00.000Z' WHERE agent_id = ? AND version = ?", (assistant.id, off))
    backfill(app, conn)
    assert [(r[0], r[4]) for r in records(conn)] == [(assistant.id, said["id"])]


def test_the_backfill_judges_a_message_by_when_it_reached_the_agent_never_by_its_own_date(owner, remote, mem, app, make, conn):
    """A mail dated while assistant's memory was on that arrived after it was switched off, and a backdated mail to an
    agent made with memory off: neither keeps a memory of its own when backfilled, whatever the mail's date says."""
    assistant = make("assistant", "assigned", "write")
    made = owner.post("/ui/api/agents", json={"name": "ben", "scopes": ["assigned", "write"], "keep_memories": False})
    ben = SimpleNamespace(id=made.json()["id"])
    allow(owner, agents.OWNER_ID, ME)
    at = {a.id: ready(app, owner, f"{a.id}@", "agent", agent_id=a.id) for a in (assistant, ben)}
    for a in (assistant, ben):
        assert grant(owner, a, {"account_id": at[a.id], "level": "send"}).status_code == 200
    switch(owner, assistant, False)
    settings_of(owner, mem, send_words=False)
    message("1", ME, "Flat", "The offer goes in on Friday", verified=True, resource="inbox", date=datetime(2026, 9, 5, 9, 0, tzinfo=UTC))
    pull(app, at[assistant.id])
    message("2", ME, "Old", "Last year's plan", verified=True, resource="inbox", date=datetime(2025, 1, 1, 9, 0, tzinfo=UTC))
    pull(app, at[ben.id])
    switch(owner, assistant, True)
    settings_of(owner, mem, send_words=True)
    off = conn.execute("SELECT max(version) FROM agent_version WHERE agent_id = ? AND json_extract(snapshot_json, '$.keep_memories') = 0",
                       (assistant.id,)).fetchone()[0]
    with db.write(conn):  # assistant on from 1 September, off from the 10th: the mail dated the 5th arrived on the 12th
        conn.execute("UPDATE agent_version SET created_at = '2026-09-01T08:00:00.000Z' WHERE agent_id = ? AND version < ?", (assistant.id, off))
        conn.execute("UPDATE agent_version SET created_at = '2026-09-10T08:00:00.000Z' WHERE agent_id = ? AND version = ?", (assistant.id, off))
        conn.execute("UPDATE inbox_item SET created_at = '2026-09-12T08:00:00.000Z' WHERE agent_id = ? AND message_id IS NOT NULL", (assistant.id,))
    assert records(conn) == [] and words(conn) == []
    backfill(app, conn)
    assert records(conn) == [] and len(words(conn)) == 2  # your words only, both
    assert not cli._kept_then(conn, ben.id, "2000-01-01T00:00:00.000Z")  # before its first version: as its first, off


def test_the_backfill_keeps_no_memory_of_its_own_for_an_agent_switched_off(owner, remote, mem, app, make, conn):
    assistant = make("assistant", "assigned", "write")
    followed = assistant.post(f"{API}/goals", json={"title": "File the numbers", "horizon": "day", "date": "2026-10-20"}).json()
    switch(owner, assistant, False)
    settings_of(owner, mem, send_words=False)
    said = comment(owner, followed["id"], "Use the new folder")
    assert records(conn) == [] and words(conn) == []
    settings_of(owner, mem, send_words=True)
    assert backfill(app, conn, dry_run=True)[-1] == "  the agents' own memories of them: 0"
    backfill(app, conn)
    assert records(conn) == [] and [w[0] for w in words(conn)] == [f"comment:{said['id']}"]  # your words only
