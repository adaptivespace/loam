"""Archive a chat (ADR 0020's amendment): out of the list, kept whole, back with your message or Retry; only the
list reads the mark, and it never moves a chat's place. Deleting one chat or several in one write (`chat.delete`)."""

from datetime import timedelta

import pytest

from test_chat import CHAT, new_chat, on_disk, say, take, with_files
from test_runs import AGENTS, API, agent, clock, conn, finish, orchestrator, subscription  # noqa: F401  (fixtures)
from loam import chat, db


@pytest.fixture
def ticking(clock, monkeypatch):
    """chat's clock is the runs' frozen one: a test moves it to tell activity from archiving."""
    monkeypatch.setattr(chat, "_now", lambda: clock.now)
    return clock


def archive(owner, *changes: tuple[str, bool]):
    return owner.patch(f"{CHAT}/conversations", json={"changes": [{"id": i, "archived": a} for i, a in changes]})


def listed(owner) -> tuple[list[str], int]:
    r = owner.get(f"{CHAT}/conversations")
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["conversations"]], r.json()["archived_ungrouped"]


def archived_ids(owner) -> list[str]:
    r = owner.get(f"{CHAT}/conversations", params={"archived": "true", "group": "ungrouped"})
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["conversations"]]


def one(owner, conversation_id: str) -> dict:
    r = owner.get(f"{CHAT}/conversations/{conversation_id}")
    assert r.status_code == 200, r.text
    return r.json()


def test_archiving_takes_a_chat_out_of_the_list_whole_and_never_moves_its_place(owner, agent, ticking):
    assistant = agent("assistant")
    older = new_chat(owner, assistant["id"], "Plan the offsite")
    ticking.now += timedelta(minutes=1)
    newer = new_chat(owner, assistant["id"], "Book the venue")
    assert listed(owner) == ([newer["id"], older["id"]], 0)
    ticking.now += timedelta(minutes=1)
    assert archive(owner, (older["id"], True)).status_code == 204
    assert listed(owner) == ([newer["id"]], 1) and archived_ids(owner) == [older["id"]]
    kept = one(owner, older["id"])
    assert kept["archived_at"] and kept["updated_at"] == older["updated_at"]  # archived, its last activity as it was
    assert [m["text"] for m in kept["messages"]] == ["Plan the offsite", ""]  # whole: your message, its turn waiting
    ticking.now += timedelta(minutes=1)
    assert archive(owner, (older["id"], True)).status_code == 204
    assert one(owner, older["id"])["archived_at"] == kept["archived_at"]  # archived again: its first time kept
    assert archive(owner, (older["id"], False)).status_code == 204
    back = one(owner, older["id"])
    assert back["archived_at"] is None and back["updated_at"] == older["updated_at"]
    assert listed(owner) == ([newer["id"], older["id"]], 0)  # back in its own place, not at the top
    # Archived chats are listed a section at a time.
    for params in ({"archived": "true"}, {"archived": "true", "group": "work"}):
        assert owner.get(f"{CHAT}/conversations", params=params).status_code == 422


def test_your_message_and_retry_unarchive_a_chat_and_nothing_else_does(owner, orchestrator, agent, ticking):
    assistant = agent("assistant")
    c = new_chat(owner, assistant["id"])
    run = take(orchestrator, assistant["id"])
    assert archive(owner, (c["id"], True)).status_code == 204
    # A turn on its way answers into the archive: the reply is the chat's activity, and it stays archived.
    ticking.now += timedelta(minutes=1)
    finish(orchestrator, run["run_id"], reply="Monday: the review.")
    answered = one(owner, c["id"])
    assert answered["archived_at"] and answered["messages"][1]["state"] == "done" and answered["updated_at"] > c["updated_at"]
    assert owner.patch(f"{CHAT}/conversations/{c['id']}", json={"title": "Week"}).status_code == 200  # a rename doesn't
    assert one(owner, c["id"])["archived_at"]
    # Stop doesn't: you stop a turn you left on its way.
    say(owner, c["id"], "And Tuesday?")
    assert archive(owner, (c["id"], True)).status_code == 204
    waiting = one(owner, c["id"])["messages"][-1]
    assert owner.post(f"{CHAT}/messages/{waiting['id']}/stop").status_code == 200
    stopped = one(owner, c["id"])
    assert stopped["archived_at"] and stopped["messages"][-1]["state"] == "failed"
    # Retry does, and it's the chat's activity (it didn't move it before an earlier change).
    ticking.now += timedelta(minutes=1)
    retried = owner.post(f"{CHAT}/messages/{waiting['id']}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["archived_at"] is None and retried.json()["updated_at"] > stopped["updated_at"]
    assert listed(owner) == ([c["id"]], 0)
    # And so does your message.
    assert archive(owner, (c["id"], True)).status_code == 204
    assert say(owner, c["id"], "Never mind")["archived_at"] is None and listed(owner) == ([c["id"]], 0)


def test_archiving_is_all_or_nothing_and_checked(owner, agent):
    assistant = agent("assistant")
    a, b = new_chat(owner, assistant["id"], "A"), new_chat(owner, assistant["id"], "B")
    r = archive(owner, (a["id"], True), ("01JNOTACHAT0000000000000000", True))
    assert r.status_code == 404 and listed(owner) == ([b["id"], a["id"]], 0)  # nothing changed
    for body in ({"changes": []},
                 {"changes": [{"id": a["id"], "archived": True}, {"id": a["id"], "archived": False}]},
                 {"changes": [{"id": f"c{i}", "archived": True} for i in range(chat.CHANGE_MAX + 1)]},
                 {"changes": [{"id": a["id"], "archived": None}]},
                 {"changes": [{"id": a["id"]}]}):
        assert owner.patch(f"{CHAT}/conversations", json=body).status_code == 422, body
    assert archive(owner, (a["id"], True), (b["id"], True)).status_code == 204
    assert listed(owner) == ([], 2) and archived_ids(owner) == [b["id"], a["id"]]


def test_deleting_several_chats_ends_their_runs_drops_waiting_memories_and_skips_ids_gone(owner, orchestrator, agent, conn):
    first, second = agent("first"), agent("second")
    a, b, kept = new_chat(owner, first["id"]), new_chat(owner, second["id"]), new_chat(owner, first["id"], "Keep me")
    runs = [take(orchestrator, first["id"]), take(orchestrator, second["id"])]
    with db.write(conn):
        for c in (a, b, kept):
            conn.execute("INSERT INTO memory (agent_id, source, level, created_at, text, conversation_id) VALUES (?, 'chat', 0, 'x', 't', ?)",
                         (first["id"], c["id"]))
    assert chat.delete(conn, [a["id"], "01JGONE00000000000000000000", b["id"], a["id"]]) == []  # no files
    assert listed(owner) == ([kept["id"]], 0)
    for run in runs:
        assert conn.execute("SELECT status, summary FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[:] == ("failed", chat.DELETED)
    assert [r[0] for r in conn.execute("SELECT conversation_id FROM memory")] == [kept["id"]]
    # One by its own route is still 404 when it isn't there.
    assert owner.delete(f"{CHAT}/conversations/{a['id']}").status_code == 404


def test_deleting_several_through_the_route_is_one_write_of_at_most_100_skipping_ids_gone(owner, orchestrator, agent, app):
    from test_runs import bearer, due
    assistant = agent("assistant")
    a, b, kept = (new_chat(owner, assistant["id"], t) for t in ("A", "B", "Keep me"))
    run = take(orchestrator, assistant["id"])  # a's turn, the oldest: running
    for body in ({"ids": []}, {"ids": [a["id"], a["id"]]}, {"ids": [f"c{i}" for i in range(chat.DELETE_MAX + 1)]}, {"ids": [a["id"]], "x": 1}):
        assert owner.post(f"{CHAT}/conversations/delete", json=body).status_code == 422, body
    assert listed(owner) == ([kept["id"], b["id"], a["id"]], 0)  # nothing deleted by a refused one
    r = owner.post(f"{CHAT}/conversations/delete", json={"ids": [a["id"], "01JGONE00000000000000000000", b["id"]]})
    assert r.status_code == 204, r.text
    assert listed(owner) == ([kept["id"]], 0)
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").status_code == 401  # its run ended with it
    assert due(orchestrator) == [("assistant", "chat")]  # free at once: the kept chat's turn is next
    # The most at once is fine; an archived chat goes as any.
    assert archive(owner, (kept["id"], True)).status_code == 204
    many = [kept["id"], *(f"01JGONE{i:020d}" for i in range(chat.DELETE_MAX - 1))]
    assert owner.post(f"{CHAT}/conversations/delete", json={"ids": many}).status_code == 204 and listed(owner) == ([], 0)
    # Yours alone: no agent's token reaches it.
    issued = owner.post(f"{AGENTS}/{assistant['id']}/tokens").json()["token"]
    for token in (issued, orchestrator.made["token"]):
        assert bearer(app, token).post(f"{CHAT}/conversations/delete", json={"ids": ["x"]}).status_code in (401, 403)


def test_a_delete_inside_another_write_leaves_the_files_to_its_caller_until_that_commits(owner, agent, conn):
    assistant = agent("assistant")
    r = with_files(owner, f"{CHAT}/conversations", [("a.txt", b"a", "text/plain")], agent_id=assistant["id"], text="A file")
    [file_id] = [f["id"] for f in r.json()["messages"][0]["files"]]
    # The outer write rolls back: the chat is still there, and so must its file be.
    with pytest.raises(RuntimeError), db.write(conn):
        assert chat.delete(conn, [r.json()["id"]]) == [file_id]
        raise RuntimeError("the caller's own write fails")
    assert on_disk(conn, file_id).is_file() and owner.get(f"{CHAT}/files/{file_id}").status_code == 200
    with db.write(conn):
        gone = chat.delete(conn, [r.json()["id"]])
        assert on_disk(conn, file_id).is_file()  # not before the commit
    chat.unlink(conn, gone)
    assert not on_disk(conn, file_id).exists() and owner.get(f"{CHAT}/conversations/{r.json()['id']}").status_code == 404


def test_an_archived_chat_is_exported_with_its_mark(owner, agent, conn):
    from loam import cli
    c = new_chat(owner, agent("assistant")["id"])
    assert archive(owner, (c["id"], True)).status_code == 204
    [row] = cli.export(conn)["conversations"]
    assert row["id"] == c["id"] and row["archived_at"] == one(owner, c["id"])["archived_at"]
