"""Tasks, contacts, Reader documents and highlights in a chat message (ADR 0046's amendment): what the @ finder adds
beside notes is stored on the message as a copy of the item as you read it then, its `chat_context` row saying which
item, and its run's bundle hands that copy over as one of the chat's files, files.md naming it and saying when it has
changed since. The agent the message is for must read that kind by its scopes (search.kinds_for, a goal within an
`assigned` agent's reach), or the message is refused; a private item restricts the conversation in its own write; a run
whose agent can't read the item now (a hand-off, a scope or an assignment taken away) is handed nothing of it."""

import hashlib
import json
from contextlib import closing

import pytest

from detached import HL, SLOW, lib  # noqa: F401  (fixtures)
from test_chat import CHAT, hand_off, take, with_files
from test_runs import AGENTS, API, agent, bearer, clock, conn, finish, orchestrator, subscription  # noqa: F401  (fixtures)
from loam import chat, chat_items, db

GOALS = "/ui/api/goals"


def send(owner, path: str, items: list[tuple[str, str]], **fields):
    return owner.post(f"{CHAT}/{path}", json={**fields, "items": [{"kind": k, "id": i} for k, i in items]})


def bundle_of(app, run: dict) -> dict:
    r = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert r.status_code == 200, r.text
    return r.json()


def copy_of(app, run: dict, attachment_id: str) -> str:
    got = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{attachment_id}")
    assert got.status_code == 200, got.text
    return got.text


def rows(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def restricted(conn, conversation_id: str) -> int:
    return conn.execute("SELECT level FROM conversation WHERE id = ?", (conversation_id,)).fetchone()[0]


def task(owner, **fields) -> dict:
    r = owner.post(GOALS, json={"title": "Draft the quarterly review", "horizon": "week", "date": "2026-10-19",
                                "notes_md": "Three sections: wins, misses, next.", **fields})
    assert r.status_code == 201, r.text
    return r.json()


def contact(owner, **fields) -> dict:
    r = owner.post("/ui/api/contacts", json={"name": "Ana Example", "company": "Example Ltd", "role": "Editor",
                                             "context_md": "Met at the reading group; prefers short notes.", **fields})
    assert r.status_code == 201, r.text
    return r.json()


# --- tasks ------------------------------------------------------------------------------------------------------------


def test_a_task_assigned_to_the_agent_is_a_copy_on_the_message_handed_to_its_run_and_said_changed_since(owner, orchestrator, agent, app, conn):
    """Assigned to it: shared with it by that decision, so the chat isn't restricted. A hand-off to an agent that reads no
    goals is handed nothing of it, nor is its own agent once the task is no longer assigned to it."""
    worker = agent("worker", scopes=["assigned", "write"])
    plain = agent("plain", scopes=["write"])
    g = task(owner, assignee_id=worker["id"])
    r = send(owner, "conversations", [("goal", g["id"]), ("goal", g["id"])], agent_id=worker["id"], text="Start on this")
    assert r.status_code == 201, r.text
    assert r.json()["restricted"] is False
    mine = r.json()["messages"][0]
    assert (mine["files"], mine["notes"]) == ([], [])  # its own list, once however often it was added
    [chip] = mine["items"]
    assert (chip["kind"], chip["ref"], chip["title"], chip["gone"], chip["link"]) == ("goal", g["id"], "Draft the quarterly review", False, None)
    assert dict(conn.execute("SELECT kind, vault_id, ref, title, etag FROM chat_context WHERE attachment_id = ?", (chip["id"],)).fetchone()) == {
        "kind": "goal", "vault_id": None, "ref": g["id"], "title": "Draft the quarterly review", "etag": None}

    run = take(orchestrator, worker["id"])
    b = bundle_of(app, run)
    [handed] = b["chat_files"]["files"]
    assert (handed["id"], handed["path"]) == (chip["id"], f"{mine['id']}/Draft the quarterly review.md")
    assert f"a copy of the task “Draft the quarterly review” (id {g['id']}), as it was when your owner added it" in b["chat_files"]["files_md"]
    assert "changed since" not in b["chat_files"]["files_md"]
    assert f", with 1 file in chat/{mine['id']}\n" in b["prompt"]
    text = copy_of(app, run, chip["id"])
    assert text.startswith("# Draft the quarterly review\n") and "- Horizon: week" in text and "- Starts: 2026-10-19" in text
    assert "- State: open" in text and "- Assigned to: @worker" in text and "Three sections: wins, misses, next." in text
    assert handed["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    finish(orchestrator, run["run_id"], reply="Started.")

    # Changed since: the copy is what you saw, and files.md says so.
    assert owner.patch(f"{GOALS}/{g['id']}", json={"notes_md": "Two sections now."}).status_code == 200
    owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "And now?"})
    run = take(orchestrator, worker["id"])
    b = bundle_of(app, run)
    assert "it has changed since, and your tools read it as it is now" in b["chat_files"]["files_md"]
    assert "Three sections" in copy_of(app, run, chip["id"])
    finish(orchestrator, run["run_id"], reply="Noted.")

    # Re-checked at hand-off: an agent that reads no goals gets nothing of it, not even its name.
    hand_off(owner, r.json()["id"], plain["id"], "Plain, your view?")
    run = take(orchestrator, plain["id"])
    b = bundle_of(app, run)
    assert b["chat_files"]["files"] == [] and "quarterly" not in b["chat_files"]["files_md"]
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{chip['id']}").status_code == 404
    finish(orchestrator, run["run_id"], reply="No idea.")

    # And at each run: no longer assigned to it, it's outside its reach.
    assert owner.patch(f"{GOALS}/{g['id']}", json={"assignee_id": None}).status_code == 200
    owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Once more"})
    b = bundle_of(app, take(orchestrator, worker["id"]))
    assert b["chat_files"]["files"] == [] and "quarterly" not in b["chat_files"]["files_md"]


def test_a_task_the_agent_may_not_read_is_refused_and_nothing_is_stored(owner, agent, conn):
    plain = agent("plain", scopes=["write"])
    worker = agent("worker", scopes=["assigned", "write"])
    g = task(owner)  # assigned to nobody
    r = send(owner, "conversations", [("goal", g["id"])], agent_id=plain["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "item_not_readable")
    assert "plain reads no tasks" in r.json()["error"]["message"]
    r = send(owner, "conversations", [("goal", g["id"])], agent_id=worker["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "item_not_readable")
    assert "isn't assigned to worker" in r.json()["error"]["message"]
    assert send(owner, "conversations", [("goal", "01JNOSUCHGOAL0000000000000")], agent_id=worker["id"], text="x").status_code == 422
    assert (rows(conn, "conversation"), rows(conn, "chat_message"), rows(conn, "attachment"), rows(conn, "chat_context")) == (0, 0, 0, 0)
    # In an open chat too: refused, the conversation as it was.
    c = owner.post(f"{CHAT}/conversations", json={"agent_id": plain["id"], "text": "Hello"}).json()
    r = send(owner, f"conversations/{c['id']}/messages", [("goal", g["id"])], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "item_not_readable")
    assert len(owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"]) == 2 and rows(conn, "attachment") == 0


def test_a_task_restricts_the_chat_for_an_agent_that_reads_all_goals_or_with_restricted_material_leading_in(owner, agent, conn):
    """All goals are a private source: a task added for an agent that reads them restricts the chat at once. One shared
    with an `assigned` agent doesn't, unless restricted material another agent wrote leads into it (goals.led_level)."""
    reader = agent("reader", scopes=["read", "write"])
    r = send(owner, "conversations", [("goal", task(owner)["id"])], agent_id=reader["id"], text="Read this")
    assert r.status_code == 201, r.text
    assert r.json()["restricted"] is True and restricted(conn, r.json()["id"]) == 1

    worker = agent("worker", scopes=["assigned", "write"])
    g = task(owner, title="Plan the offsite", assignee_id=worker["id"])
    with db.write(conn):  # as a restricted agent's assignment marks it (loam.inbox)
        conn.execute("UPDATE inbox_item SET level = 1 WHERE agent_id = ? AND goal_id = ?", (worker["id"], g["id"]))
    r = send(owner, "conversations", [("goal", g["id"])], agent_id=worker["id"], text="Read this")
    assert r.status_code == 201, r.text
    assert restricted(conn, r.json()["id"]) == 1


# --- contacts -----------------------------------------------------------------------------------------------------------


def test_a_contact_is_handed_to_an_agent_that_reads_contacts_and_restricts_the_chat(owner, orchestrator, agent, app, conn):
    keeper = agent("keeper", scopes=["read", "contacts", "write"])
    reader = agent("reader", scopes=["read", "write"], clearance="private")  # no contacts
    raised = owner.patch("/ui/api/levels", json={"goals": "private", "code": owner.code()})  # all goals private: a private chat's
    assert raised.status_code == 200, raised.text
    ana = contact(owner)
    assert owner.post(f"/ui/api/contacts/{ana['id']}/history", json={"text": "Coffee about the essay", "day": "2026-10-12"}).status_code == 201
    r = send(owner, "conversations", [("contact", ana["id"])], agent_id=keeper["id"], text="Remind me who this is")
    assert r.status_code == 201, r.text
    assert r.json()["restricted"] is True and restricted(conn, r.json()["id"]) == 2  # contacts are private
    [chip] = r.json()["messages"][0]["items"]
    assert (chip["kind"], chip["title"], chip["link"]) == ("contact", "Ana Example", f"#/contacts/{ana['id']}")

    run = take(orchestrator, keeper["id"])
    b = bundle_of(app, run)
    assert [f["id"] for f in b["chat_files"]["files"]] == [chip["id"]]
    assert f"a copy of the contact “Ana Example” (id {ana['id']})" in b["chat_files"]["files_md"]
    text = copy_of(app, run, chip["id"])
    assert "- Company: Example Ltd" in text and "- Role: Editor" in text and "Met at the reading group" in text
    assert "- 2026-10-12, by me: Coffee about the essay" in text
    finish(orchestrator, run["run_id"], reply="Ana, the editor.")

    # Changed since: its context edited.
    assert owner.patch(f"/ui/api/contacts/{ana['id']}", json={"context_md": "Now at another magazine."}).status_code == 200
    owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Still?"})
    run = take(orchestrator, keeper["id"])
    assert "it has changed since" in bundle_of(app, run)["chat_files"]["files_md"]
    finish(orchestrator, run["run_id"], reply="Moved on.")

    # Re-checked at hand-off: an agent at private without contacts runs here and is handed nothing of it.
    hand_off(owner, r.json()["id"], reader["id"], "Reader, anything?")
    b = bundle_of(app, take(orchestrator, reader["id"]))
    assert b["chat_files"]["files"] == [] and "Ana" not in b["chat_files"]["files_md"]

    # Refused when added for an agent without contacts.
    r2 = send(owner, "conversations", [("contact", ana["id"])], agent_id=reader["id"], text="Who?")
    assert (r2.status_code, r2.json()["error"]["code"]) == (409, "item_not_readable")
    assert "reader doesn't read your contacts" in r2.json()["error"]["message"]


def test_a_deleted_contact_is_named_to_an_agent_that_reads_contacts_and_handed_to_none(owner, orchestrator, agent, app, conn):
    """Named, "not handed over", only to an agent that reads contacts: to any other, as to one that may read it, a contact
    it can't read was never there."""
    keeper = agent("keeper", scopes=["read", "contacts", "write"])
    reader = agent("reader", scopes=["read", "write"], clearance="private")  # no contacts
    raised = owner.patch("/ui/api/levels", json={"goals": "private", "code": owner.code()})  # all goals private: so it may be handed this chat
    assert raised.status_code == 200, raised.text
    ana = contact(owner)
    r = send(owner, "conversations", [("contact", ana["id"])], agent_id=keeper["id"], text="Who?")
    copy_id = r.json()["messages"][0]["items"][0]["id"]
    finish(orchestrator, take(orchestrator, keeper["id"])["run_id"], reply="Ana.")
    assert owner.delete(f"/ui/api/contacts/{ana['id']}").status_code == 204
    said = owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Again?"})
    assert said.json()["messages"][0]["items"][0]["gone"] is True  # its chip muted
    run = take(orchestrator, keeper["id"])
    b = bundle_of(app, run)
    assert b["chat_files"]["files"] == []
    assert f"Not handed over: the contact “Ana Example” (id {ana['id']}) your owner added has been deleted since" in b["chat_files"]["files_md"]
    assert "with 1 file" not in b["prompt"]
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{copy_id}").status_code == 404
    finish(orchestrator, run["run_id"], reply="Gone.")
    # A hand-off to an agent that doesn't read contacts: not even named.
    hand_off(owner, r.json()["id"], reader["id"], "Reader, who was it?")
    run = take(orchestrator, reader["id"])
    b = bundle_of(app, run)
    assert b["chat_files"]["files"] == [] and "Ana" not in b["chat_files"]["files_md"] and ana["id"] not in b["chat_files"]["files_md"]
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{copy_id}").status_code == 404


# --- Reader documents and highlights ------------------------------------------------------------------------------------------


def test_an_article_and_a_highlight_go_to_an_agent_that_reads_your_library_and_restrict_the_chat(owner, orchestrator, agent, app, conn, lib):
    librarian = agent("librarian", scopes=["reading", "write"])
    reader = agent("reader", scopes=["read", "write"])  # restricted (all goals), but not your library
    r = send(owner, "conversations", [("article", SLOW), ("highlight", HL)], agent_id=librarian["id"], text="Compare these")
    assert r.status_code == 201, r.text
    assert r.json()["restricted"] is True and restricted(conn, r.json()["id"]) == 1  # your reading library is a private source
    article, highlight = r.json()["messages"][0]["items"]
    assert (article["kind"], article["title"], article["link"]) == ("article", "Slow reading is a skill", f"#/reader/{SLOW}")
    assert (highlight["kind"], highlight["title"], highlight["link"]) == ("highlight", "Highlight in Slow reading is a skill", f"#/reader/{SLOW}?h={HL}")

    run = take(orchestrator, librarian["id"])
    b = bundle_of(app, run)
    assert [f["id"] for f in b["chat_files"]["files"]] == [article["id"], highlight["id"]]
    assert f"a copy of the Reader document “Slow reading is a skill” (id {SLOW})" in b["chat_files"]["files_md"]
    assert f"a copy of the highlight “Highlight in Slow reading is a skill” (id {HL})" in b["chat_files"]["files_md"]
    text = copy_of(app, run, article["id"])
    assert "- By: Ana Example" in text and "- Highlights: 1" in text and "deserves a glance" in text and "steal()" not in text
    passage = copy_of(app, run, highlight["id"])
    assert "> The first rule is to choose." in passage and f"- Document id: {SLOW}" in passage
    finish(orchestrator, run["run_id"], reply="Both about choosing.")

    # Changed since: the highlight's note, which the article's copy carries too.
    assert owner.patch(f"/ui/api/reading/highlights/{HL}", json={"notes": "central thought"}).status_code == 200
    owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "And now?"})
    run = take(orchestrator, librarian["id"])
    assert bundle_of(app, run)["chat_files"]["files_md"].count("it has changed since") == 2
    finish(orchestrator, run["run_id"], reply="A note now.")

    # Re-checked at hand-off: a restricted agent that doesn't read your library gets nothing of them.
    hand_off(owner, r.json()["id"], reader["id"], "Reader?")
    b = bundle_of(app, take(orchestrator, reader["id"]))
    assert b["chat_files"]["files"] == [] and "Slow" not in b["chat_files"]["files_md"]

    # Refused when added for it.
    r2 = send(owner, "conversations", [("highlight", HL)], agent_id=reader["id"], text="This?")
    assert (r2.status_code, r2.json()["error"]["code"]) == (409, "item_not_readable")
    assert "reader doesn't read your reading library" in r2.json()["error"]["message"]

    # A document deleted since: named, not handed, its highlight with it.
    assert owner.delete(f"/ui/api/reading/documents/{SLOW}").status_code == 204
    said = owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Still there?", "agent_id": librarian["id"]})
    assert [i["gone"] for i in said.json()["messages"][0]["items"]] == [True, True]
    b = bundle_of(app, take(orchestrator, librarian["id"]))
    assert b["chat_files"]["files"] == [] and b["chat_files"]["files_md"].count("Not handed over") == 2


# --- caps, forms, the migration ---------------------------------------------------------------------------------------------


def test_an_item_too_large_unknown_or_too_many_is_refused_and_a_form_takes_items_beside_files(owner, agent, conn, monkeypatch):
    keeper = agent("keeper", scopes=["read", "contacts", "write"])
    ana = contact(owner)
    monkeypatch.setattr(chat_items, "TEXT_MAX", 50)
    r = send(owner, "conversations", [("contact", ana["id"])], agent_id=keeper["id"], text="Who?")
    assert (r.status_code, r.json()["error"]["code"]) == (422, "item_too_large")
    monkeypatch.undo()
    # A slash or a backslash in a title makes no folder of its copy's name, nor cuts it.
    assert chat.ItemCopy("contact", "x", "Ana / Ben \\ Co", b"").upload()[1] == "Ana - Ben - Co.md"
    assert send(owner, "conversations", [("contact", "nobody")], agent_id=keeper["id"], text="Who?").json()["error"]["code"] == "not_found"
    assert send(owner, "conversations", [("event", "1")], agent_id=keeper["id"], text="Who?").status_code == 422  # not a kind @ adds
    assert send(owner, "conversations", [("contact", str(n)) for n in range(11)], agent_id=keeper["id"], text="x").status_code == 422
    assert (rows(conn, "conversation"), rows(conn, "attachment"), rows(conn, "chat_context")) == (0, 0, 0)
    r = with_files(owner, f"{CHAT}/conversations", [("report.txt", b"Revenue grew.", "text/plain")], agent_id=keeper["id"],
                   text="Both, please", items=json.dumps([{"kind": "contact", "id": ana["id"]}]))
    assert r.status_code == 201, r.text
    mine = r.json()["messages"][0]
    assert ([f["name"] for f in mine["files"]], [i["title"] for i in mine["items"]]) == (["report.txt"], ["Ana Example"])
    from loam import cli
    exported = json.loads(json.dumps(cli.export(conn)))["chat_context"]
    assert [(n["kind"], n["ref"]) for n in exported] == [("contact", ana["id"])]


def test_migration_101_keeps_every_note_copy_as_a_note_in_chat_context(tmp_path):
    """Built by migrations 1–100, the schema as it was, and migrated on from there: never today's schema with the later
    migrations undone by hand, which every new migration would have to join."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=100) == 100
        c.execute("PRAGMA foreign_keys=OFF")  # a conversation without its agent: only the rows this migration moves matter
        with db.write(c):
            c.execute("INSERT INTO conversation (id, agent_id, title, restricted, created_at, updated_at) VALUES ('c', 0, 't', 0, 'x', 'x')")
            c.execute("INSERT INTO chat_message (id, conversation_id, author_id, text, created_at) VALUES ('m', 'c', 0, 'hi', 'x')")
            c.execute("INSERT INTO attachment (id, message_id, name, media_type, size, sha256, uploader_id, created_at)"
                      " VALUES ('a', 'm', 'N.md', 'text/markdown', 1, 'h', 0, 'x')")
            c.execute("INSERT INTO chat_note VALUES ('a', 7, 'Concepts/N.md', 'N', 'e')")
        db.migrate(c)
        assert [tuple(r) for r in c.execute("SELECT * FROM chat_context")] == [("a", "note", 7, "Concepts/N.md", "N", "e")]
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name = 'chat_note'").fetchone() is None
        with pytest.raises(Exception, match="CHECK"):  # a note has its vault and version; nothing else has either
            c.execute("INSERT INTO chat_context VALUES ('a2', 'contact', 7, 'x', 'X', NULL)")
