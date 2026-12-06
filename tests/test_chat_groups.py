"""Chat groups (ADR 0020's amendment): yours alone, ordered by their newest chat in the list, a name unique by its
casefold, at most 100; moving a chat writes its group alone; deleting a group moves its chats to Ungrouped. No agent,
run, bundle, MCP tool or search sees a group or its name."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from test_chat import CHAT, new_chat, say, take, with_files
from test_chat_archive import archive, ticking  # noqa: F401  (fixture)
from test_mcp import bearer as agent_client
from test_runs import AGENTS, API, agent, bearer, clock, conn, orchestrator, subscription  # noqa: F401  (fixtures)
from loam import chat, db

GROUPS = f"{CHAT}/groups"
WORD = "wombat"  # in a group's name, and in nothing an agent may read


def group(owner, name: str) -> dict:
    r = owner.post(GROUPS, json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def move(owner, *changes: tuple[str, int | None]):
    return owner.patch(f"{CHAT}/conversations", json={"changes": [{"id": i, "group_id": g} for i, g in changes]})


def listed(owner, **params) -> dict:
    r = owner.get(f"{CHAT}/conversations", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def order(owner) -> list[str]:
    return [g["name"] for g in listed(owner)["groups"]]


def in_group(owner, agent_id: int, group_id: int, text: str = "What's on this week?") -> dict:
    r = owner.post(f"{CHAT}/conversations", json={"agent_id": agent_id, "text": text, "group_id": group_id})
    assert r.status_code == 201, r.text
    return r.json()


def test_groups_are_ordered_by_their_newest_chat_or_their_making_and_archived_chats_dont_count(owner, agent, ticking):
    assistant = agent("assistant")
    work = group(owner, "Work")
    ticking.now += timedelta(minutes=1)
    home = group(owner, "Home")
    assert order(owner) == ["Home", "Work"]  # newest made first
    ticking.now += timedelta(minutes=1)
    plan = in_group(owner, assistant["id"], work["id"], "Plan the offsite")
    assert plan["group_id"] == work["id"] and order(owner) == ["Work", "Home"]  # a new chat brings its group up
    ticking.now += timedelta(minutes=1)
    garden = in_group(owner, assistant["id"], home["id"], "The garden")
    assert order(owner) == ["Home", "Work"]
    ticking.now += timedelta(minutes=1)
    assert archive(owner, (garden["id"], True)).status_code == 204
    assert order(owner) == ["Work", "Home"]  # Home has only archived chats: its making counts, which is older
    assert [(g["name"], g["archived"]) for g in listed(owner)["groups"]] == [("Work", 0), ("Home", 1)]
    ticking.now += timedelta(minutes=1)
    say(owner, plan["id"], "And the venue?")  # activity in a group moves it, as a chat moves in the list
    ticking.now += timedelta(minutes=1)
    group(owner, "Later")
    assert order(owner) == ["Later", "Work", "Home"]  # an empty group, made after Work's newest chat, comes first
    # Ungrouped isn't a group: a new chat starts there, and doesn't move a group.
    loose = new_chat(owner, assistant["id"], "Loose")
    assert loose["group_id"] is None and order(owner) == ["Later", "Work", "Home"]
    got = listed(owner)
    assert set(got) == {"groups", "archived_ungrouped", "conversations"}
    assert [(c["id"], c["group_id"]) for c in got["conversations"]] == [(loose["id"], None), (plan["id"], work["id"])]
    assert got["groups"][0] == {"id": got["groups"][0]["id"], "name": "Later", "created_at": got["groups"][0]["created_at"], "archived": 0}


def test_a_move_or_an_archive_leaves_a_chats_activity_and_the_groups_order_as_they_were(owner, agent, ticking):
    assistant = agent("assistant")
    work = group(owner, "Work")
    ticking.now += timedelta(minutes=1)
    old = new_chat(owner, assistant["id"], "Old")
    ticking.now += timedelta(minutes=1)
    group(owner, "Home")
    assert order(owner) == ["Home", "Work"]
    ticking.now += timedelta(minutes=5)
    assert move(owner, (old["id"], work["id"])).status_code == 204
    moved = owner.get(f"{CHAT}/conversations/{old['id']}").json()
    assert moved["group_id"] == work["id"] and moved["updated_at"] == old["updated_at"]
    assert order(owner) == ["Home", "Work"]  # Work's time is the chat's last activity, older than Home's making
    assert archive(owner, (old["id"], True)).status_code == 204
    assert owner.get(f"{CHAT}/conversations/{old['id']}").json()["updated_at"] == old["updated_at"]
    assert order(owner) == ["Home", "Work"]
    # Archived, it keeps its group; your message brings it back to the list, in its group.
    assert listed(owner, archived="true", group=work["id"])["conversations"][0]["id"] == old["id"]
    assert listed(owner, archived="true", group="ungrouped")["conversations"] == []
    back = say(owner, old["id"], "Back")
    assert back["archived_at"] is None and back["group_id"] == work["id"] and order(owner) == ["Work", "Home"]


def test_archived_chats_are_listed_a_section_at_a_time(owner, agent):
    assistant = agent("assistant")
    work = group(owner, "Work")
    grouped, loose, live = in_group(owner, assistant["id"], work["id"], "G"), new_chat(owner, assistant["id"], "L"), new_chat(owner, assistant["id"], "Live")
    assert archive(owner, (grouped["id"], True), (loose["id"], True)).status_code == 204
    got = listed(owner)
    assert [c["id"] for c in got["conversations"]] == [live["id"]] and got["archived_ungrouped"] == 1
    assert [g["archived"] for g in got["groups"]] == [1]
    in_work = listed(owner, archived="true", group=work["id"])
    assert [c["id"] for c in in_work["conversations"]] == [grouped["id"]] and set(in_work) == set(got)
    assert [c["id"] for c in listed(owner, archived="true", group="ungrouped")["conversations"]] == [loose["id"]]
    for params in ({"archived": "true"}, {"archived": "true", "group": "work"}):
        assert owner.get(f"{CHAT}/conversations", params=params).status_code == 422, params
    assert owner.get(f"{CHAT}/conversations", params={"archived": "true", "group": work["id"] + 1}).status_code == 404


def test_deleting_a_group_moves_its_chats_archived_too_to_ungrouped_and_deletes_none(owner, agent, conn):
    assistant = agent("assistant")
    work = group(owner, "Work")
    live, put_away = in_group(owner, assistant["id"], work["id"], "Live"), in_group(owner, assistant["id"], work["id"], "Put away")
    assert archive(owner, (put_away["id"], True)).status_code == 204
    assert owner.delete(f"{GROUPS}/{work['id']}").status_code == 204
    got = listed(owner)
    assert got["groups"] == [] and got["archived_ungrouped"] == 1
    assert [(c["id"], c["group_id"], c["updated_at"]) for c in got["conversations"]] == [(live["id"], None, live["updated_at"])]
    assert [c["id"] for c in listed(owner, archived="true", group="ungrouped")["conversations"]] == [put_away["id"]]
    assert conn.execute("SELECT count(*) FROM chat_message").fetchone()[0] == 4  # every message kept
    assert owner.delete(f"{GROUPS}/{work['id']}").status_code == 404
    assert owner.patch(f"{GROUPS}/{work['id']}", json={"name": "Again"}).status_code == 404
    assert owner.get(f"{CHAT}/conversations", params={"archived": "true", "group": work["id"]}).status_code == 404
    # Its id is never handed out again (tests/test_ids.py has chat_group too).
    assert group(owner, "Work")["id"] > work["id"]


def test_a_name_is_unique_by_its_casefold_checked_and_at_most_100_groups(owner, conn):
    work = group(owner, "Work")
    group(owner, "Straße")
    group(owner, "Café")
    group(owner, "\u0390")  # Greek ΐ, precomposed: its casefold decomposes it
    for name in (" work ", "WORK", "STRASSE", "Cafe\u0301", "CAFÉ", "\u03aa\u0301"):  # trimmed; beyond ASCII; combining accents
        r = owner.post(GROUPS, json={"name": name})
        assert (r.status_code, r.json()["error"]["code"]) == (409, "group_exists"), name
    renamed = owner.patch(f"{GROUPS}/{work['id']}", json={"name": "WORK"})  # its own name in another case
    assert renamed.status_code == 200 and renamed.json() == work | {"name": "WORK"}
    assert owner.patch(f"{GROUPS}/{work['id']}", json={"name": "strasse"}).status_code == 409
    for body in ({"name": ""}, {"name": "   "}, {"name": "x" * (chat.TITLE_MAX + 1)}, {}, {"name": "x", "id": 1}):
        assert owner.post(GROUPS, json=body).status_code == 422, body
        assert owner.patch(f"{GROUPS}/{work['id']}", json=body).status_code == 422, body
    assert group(owner, "x" * chat.TITLE_MAX)["name"] == "x" * chat.TITLE_MAX
    with db.write(conn):
        conn.executemany("INSERT INTO chat_group (name, created_at) VALUES (?, 'x')", [(f"g{i}",) for i in range(chat.GROUPS_MAX - 5)])
    r = owner.post(GROUPS, json={"name": "One too many"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "too_many_groups")
    assert len(listed(owner)["groups"]) == chat.GROUPS_MAX
    assert owner.delete(f"{GROUPS}/{work['id']}").status_code == 204
    assert group(owner, "One too many")["archived"] == 0


def test_a_move_or_a_new_chat_into_a_group_gone_is_404_and_changes_nothing(owner, agent, conn):
    assistant = agent("assistant")
    work, gone = group(owner, "Work"), group(owner, "Gone")
    assert owner.delete(f"{GROUPS}/{gone['id']}").status_code == 204
    a, b = new_chat(owner, assistant["id"], "A"), new_chat(owner, assistant["id"], "B")
    messages = conn.execute("SELECT count(*) FROM chat_message").fetchone()[0]
    r = owner.patch(f"{CHAT}/conversations", json={"changes": [{"id": a["id"], "group_id": work["id"], "archived": True},
                                                               {"id": b["id"], "group_id": gone["id"]}]})
    assert r.status_code == 404
    assert [(c["id"], c["group_id"], c["archived_at"]) for c in listed(owner)["conversations"]] == [(b["id"], None, None), (a["id"], None, None)]
    assert owner.post(f"{CHAT}/conversations", json={"agent_id": assistant["id"], "text": "Hi", "group_id": gone["id"]}).status_code == 404
    assert with_files(owner, f"{CHAT}/conversations", [("a.txt", b"a", "text/plain")], agent_id=assistant["id"], text="Hi",
                      group_id=gone["id"]).status_code == 404
    assert len(listed(owner)["conversations"]) == 2 and conn.execute("SELECT count(*) FROM chat_message").fetchone()[0] == messages
    assert conn.execute("SELECT count(*) FROM attachment").fetchone()[0] == 0
    # A form's group_id is a field as any other.
    r = with_files(owner, f"{CHAT}/conversations", [("a.txt", b"a", "text/plain")], agent_id=assistant["id"], text="Filed", group_id=work["id"])
    assert r.status_code == 201 and r.json()["group_id"] == work["id"]


def test_a_mixed_move_is_undone_in_one_call(owner, agent):
    assistant = agent("assistant")
    work, home, new = group(owner, "Work"), group(owner, "Home"), group(owner, "New")
    x, y, z = in_group(owner, assistant["id"], work["id"], "X"), in_group(owner, assistant["id"], home["id"], "Y"), new_chat(owner, assistant["id"], "Z")
    assert archive(owner, (y["id"], True)).status_code == 204
    before = {c["id"]: c for c in [*listed(owner)["conversations"], *listed(owner, archived="true", group=home["id"])["conversations"]]}
    assert move(owner, (x["id"], new["id"]), (y["id"], new["id"]), (z["id"], new["id"])).status_code == 204
    assert {g["name"]: g["archived"] for g in listed(owner)["groups"]} == {"Work": 0, "Home": 0, "New": 1}
    undo = [{"id": x["id"], "group_id": work["id"]}, {"id": y["id"], "group_id": home["id"]}, {"id": z["id"], "group_id": None}]
    assert owner.patch(f"{CHAT}/conversations", json={"changes": undo}).status_code == 204
    after = {c["id"]: c for c in [*listed(owner)["conversations"], *listed(owner, archived="true", group=home["id"])["conversations"]]}
    assert after == before
    for body in ({"changes": [{"id": x["id"], "group_id": "work"}]}, {"changes": [{"id": x["id"], "archived": None, "group_id": None}]}):
        assert owner.patch(f"{CHAT}/conversations", json=body).status_code == 422, body


def test_no_agent_or_run_token_reaches_a_group_and_no_api_v1_route_has_one(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    work = group(owner, "Work")
    c = in_group(owner, assistant["id"], work["id"])
    run = take(orchestrator, assistant["id"])
    issued = owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]
    for token in (issued, run["run_token"], orchestrator.made["token"]):
        client = bearer(app, token)
        for method, path, body in (("POST", GROUPS, {"name": "Theirs"}), ("PATCH", f"{GROUPS}/{work['id']}", {"name": "Theirs"}),
                                   ("DELETE", f"{GROUPS}/{work['id']}", None),
                                   ("PATCH", f"{CHAT}/conversations", {"changes": [{"id": c["id"], "group_id": None}]})):
            assert client.request(method, path, json=body).status_code == 401, (method, path)
    assert order(owner) == ["Work"] and listed(owner)["conversations"][0]["group_id"] == work["id"]
    # No /api/v1 twin, so no MCP tool either (ADR 0007): every route of chat's that names a group is your session's.
    routes = [r for r in iter_route_contexts(app.routes) if isinstance(r.original_route, APIRoute)]
    grouped = [r.path for r in routes if r.original_route.endpoint.__module__ == "loam.chat" and "group" in r.path]
    assert sorted(grouped) == [GROUPS, f"{GROUPS}/{{group_id}}", f"{GROUPS}/{{group_id}}"]
    assert [r.path for r in routes if r.path.startswith(f"{API}/chat/") and "group" in r.path] == []


def test_no_agent_reads_a_groups_name_through_any_route_tool_search_or_its_chats_bundle(owner, orchestrator, agent, app):
    omni = agent("omni", scopes=["read", "write", "calendar", "contacts", "reading"])
    work = group(owner, f"The {WORD} project")
    in_group(owner, omni["id"], work["id"], "What's next?")
    client = agent_client(app, owner.post(f"{AGENTS}/{omni['id']}/tokens").json()["token"])
    paths = sorted({re.sub(r"{[^}]+}", str(work["id"]), r.path) for r in iter_route_contexts(app.routes)
                    if isinstance(r.original_route, APIRoute) and r.path.startswith(f"{API}/") and "GET" in r.original_route.methods})
    assert len(paths) > 20, paths
    for path in paths:
        assert WORD not in client.get(path).text, path
    assert client.get(f"{API}/search", params={"q": WORD}).json()["groups"] == []
    tools = client.rpc("tools/list").json()["result"]["tools"]
    for tool in tools:
        if not tool["inputSchema"].get("required"):
            assert WORD not in client.rpc("tools/call", {"name": tool["name"], "arguments": {}}).text, tool["name"]
    assert client.tool("search", q=WORD) == (False, {"q": WORD, "groups": [], "next_offset": None})
    # The grouped chat's own run: its bundle (prompt, files, everything) holds no group's name.
    run = take(orchestrator, omni["id"])
    bundle = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert bundle.status_code == 200 and "What's next?" in bundle.text and WORD not in bundle.text
    # Group names aren't indexed, for your search either: nothing asked to find a chat by its group.
    assert owner.get("/ui/api/search", params={"q": WORD}).json()["groups"] == []


def test_only_the_chat_module_and_export_read_a_group():
    """Nothing an agent reads can hold a group: no module but loam.chat (the routes) and loam.cli (export) names the
    table, so no bundle, prompt, run, memory, index, search or MCP tool reads it."""
    loam = Path(__file__).resolve().parents[1] / "loam"
    assert sorted(str(p.relative_to(loam)) for p in loam.rglob("*.py") if "chat_group" in p.read_text()) == ["chat.py", "cli.py"]


def test_groups_are_in_loam_export(owner, agent, conn):
    from loam import cli
    work = group(owner, "Work")
    c = in_group(owner, agent("assistant")["id"], work["id"])
    out = cli.export(conn)
    assert out["chat_groups"] == [{"id": work["id"], "name": "Work", "created_at": work["created_at"]}]
    assert [(r["id"], r["group_id"]) for r in out["conversations"]] == [(c["id"], work["id"])]
