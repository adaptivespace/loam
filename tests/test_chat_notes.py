"""Notes in a chat message (ADR 0046): a note you add with @ is stored on the message, as a copy of the note
as you read it then, and its run's bundle hands that copy over as one of the chat's files; the agent the message is for
must have a grant on the note's vault, or the message is refused; a private vault's note restricts the conversation at
once; a run of an agent that can't read the note now (a hand-off, a grant taken away, a folder hidden since) is handed
nothing of it, and one whose note moved since is told so."""

import hashlib
import json

import pytest

from fake_vault import NOTES, VaultRemote
from test_chat import CHAT, hand_off, take, with_files
from test_notes import DIARY, RESULTING, connect
from test_runs import AGENTS, API, agent, bearer, clock, conn, finish, orchestrator, subscription  # noqa: F401  (fixtures)
from test_integrations import sync

TEXT = NOTES[RESULTING].encode()


@pytest.fixture
def remote(monkeypatch):
    return VaultRemote(monkeypatch)


@pytest.fixture
def vault(owner, remote):
    """Personal, private as every vault is by default."""
    return connect(owner, remote)


def send(owner, path: str, notes: list[tuple[int, str]], **fields):
    return owner.post(f"{CHAT}/{path}", json={**fields, "notes": [{"vault_id": v, "path": p} for v, p in notes]})


def bundle_of(app, run: dict) -> dict:
    r = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert r.status_code == 200, r.text
    return r.json()


def rows(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_a_note_you_add_is_stored_on_the_message_and_its_copy_is_in_the_runs_bundle(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = send(owner, "conversations", [(vault, RESULTING), (vault, RESULTING)], agent_id=reader["id"], text="Compare it with Resulting")
    assert r.status_code == 201, r.text
    mine = r.json()["messages"][0]
    assert mine["files"] == []  # a note is no file of yours to download: its own list, once however often it was added
    assert [(n["vault_id"], n["path"], n["title"]) for n in mine["notes"]] == [(vault, RESULTING, "Resulting")]
    copy_id = mine["notes"][0]["id"]
    # Stored on the turn: which note, at which version, and the copy itself in the attachment store.
    etag = conn.execute("SELECT etag FROM item WHERE remote_key = ?", (RESULTING,)).fetchone()[0]
    assert dict(conn.execute("SELECT vault_id, ref AS path, title, etag FROM chat_context WHERE attachment_id = ? AND kind = 'note'", (copy_id,)).fetchone()) == {
        "vault_id": vault, "path": RESULTING, "title": "Resulting", "etag": etag}
    assert conn.execute("SELECT message_id, size, sha256 FROM attachment WHERE id = ?", (copy_id,)).fetchone()[:] == (
        mine["id"], len(TEXT), hashlib.sha256(TEXT).hexdigest())
    # Personal is private: the chat is restricted from the message on, before any run read it.
    assert r.json()["restricted"] is True
    assert conn.execute("SELECT level FROM conversation WHERE id = ?", (r.json()["id"],)).fetchone()[0] == 1

    run = take(orchestrator, reader["id"])
    b = bundle_of(app, run)
    assert b["chat_files"]["files"] == [{"id": copy_id, "path": f"{mine['id']}/Resulting.md", "size": len(TEXT), "sha256": hashlib.sha256(TEXT).hexdigest()}]
    assert f"a copy of the note `{RESULTING}` in the vault Personal (id {vault}), as it was when your owner added it" in b["chat_files"]["files_md"]
    assert "changed since" not in b["chat_files"]["files_md"]
    assert f", with 1 file in chat/{mine['id']}\n" in b["prompt"] and "Resulting.md" not in b["prompt"]  # by id only, as a file
    got = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{copy_id}")
    assert (got.status_code, got.content) == (200, TEXT)
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == 1
    # Yours to export; deleting the chat deletes the copy and its row.
    assert owner.delete(f"{CHAT}/conversations/{r.json()['id']}").status_code == 204
    assert (rows(conn, "chat_context"), rows(conn, "attachment")) == (0, 0)


def test_a_note_the_agent_may_not_read_is_refused_and_nothing_is_sent(owner, agent, conn, vault, monkeypatch):
    nobody = agent("nobody", scopes=["write"])
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = send(owner, "conversations", [(vault, RESULTING)], agent_id=nobody["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert "nobody has no grant on Personal" in r.json()["error"]["message"]
    # A note in a folder hidden from agents: you read it, no agent may, whatever its grant.
    r = send(owner, "conversations", [(vault, DIARY)], agent_id=reader["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert "a folder no agent may read" in r.json()["error"]["message"]
    # A grant on a vault that's switched off reaches nothing.
    assert owner.patch(f"/ui/api/integrations/{vault}", json={"enabled": False}).status_code == 200
    r = send(owner, "conversations", [(vault, RESULTING)], agent_id=reader["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert owner.patch(f"/ui/api/integrations/{vault}", json={"enabled": True}).status_code == 200
    assert send(owner, "conversations", [(vault, "No such.md")], agent_id=reader["id"], text="Read this").status_code == 422
    assert (rows(conn, "conversation"), rows(conn, "chat_message"), rows(conn, "attachment"), rows(conn, "chat_context")) == (0, 0, 0, 0)
    # In an open chat too: refused, the conversation as it was.
    c = send(owner, "conversations", [], agent_id=nobody["id"], text="Hello").json()
    r = send(owner, f"conversations/{c['id']}/messages", [(vault, RESULTING)], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert len(owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"]) == 2 and rows(conn, "attachment") == 0


def test_a_private_vaults_note_restricts_the_chat_in_its_own_write_whatever_becomes_of_the_turn(owner, agent, conn, vault):
    """Not only once a restricted run has read it, as for the rest of the chat: the copy is private data in the
    chat from the message on. Stopped before any run started, the turn leaves no restricted run to say so; the mark does."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    plain = agent("plain", scopes=["write"])
    c = send(owner, "conversations", [], agent_id=plain["id"], text="Hello").json()
    r = send(owner, f"conversations/{c['id']}/messages", [(vault, RESULTING)], agent_id=reader["id"], text="Reader, this note?")
    assert r.status_code == 201, r.text
    assert conn.execute("SELECT level FROM conversation WHERE id = ?", (c["id"],)).fetchone()[0] == 1
    waiting = [m for m in r.json()["messages"] if m["state"] == "waiting"]
    for m in waiting:
        assert owner.post(f"{CHAT}/messages/{m['id']}/stop").status_code == 200
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Your view?"})  # the chat's own agent, which reads no private data
    assert (r.status_code, r.json()["error"]["code"]) == (409, "conversation_restricted")


def test_a_private_note_goes_only_to_an_agent_cleared_for_private_and_makes_the_chat_private(owner, agent, conn, app, remote, vault):
    """A #private note is `private` whatever its vault's level: refused for an agent that reads below it, naming
    why; added for one cleared for it, it raises the chat to `private` in the message's own write."""
    remote.write("Zebra.md", "Zebra clinic: the third floor. #private\n")
    sync(app, vault)
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])  # restricted
    r = send(owner, "conversations", [(vault, "Zebra.md")], agent_id=reader["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert "“Zebra” is #private, and reader reads nothing above restricted" in r.json()["error"]["message"]
    keeper = agent("keeper", scopes=["read", "write", "contacts"], vault_grants=[{"vault_id": vault, "level": "read"}])  # private
    r = send(owner, "conversations", [(vault, "Zebra.md")], agent_id=keeper["id"], text="Read this")
    assert r.status_code == 201, r.text
    assert conn.execute("SELECT level FROM conversation WHERE id = ?", (r.json()["id"],)).fetchone()[0] == 2
    assert r.json()["level_why"] == "you added “Zebra”"  # what the page shows with its level, and a later turn's run says


def test_a_run_is_handed_a_copy_only_while_its_agent_may_read_the_note(owner, orchestrator, agent, app, conn, monkeypatch, remote):
    """A normal vault's note: the chat isn't restricted, so a hand-off to an agent without a grant runs, and gets nothing
    of the note; nor does the note's own agent once its grant is gone."""
    work = connect(owner, remote, name="Work", tags=("work",), level="standard")
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": work, "level": "read"}])
    ben = agent("ben", scopes=["write"])
    r = send(owner, "conversations", [(work, RESULTING)], agent_id=reader["id"], text="Read this")
    assert r.status_code == 201 and r.json()["restricted"] is False
    mine, copy_id = r.json()["messages"][0], r.json()["messages"][0]["notes"][0]["id"]
    finish(orchestrator, take(orchestrator, reader["id"])["run_id"], reply="Read.")
    hand_off(owner, r.json()["id"], ben["id"], "Ben, your view?")
    run = take(orchestrator, ben["id"])
    b = bundle_of(app, run)
    assert b["chat_files"]["files"] == [] and "Work" not in b["chat_files"]["files_md"]
    assert f"with 1 file in chat/{mine['id']}" not in b["prompt"]
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{copy_id}").status_code == 404
    finish(orchestrator, run["run_id"], reply="No idea.")
    # The note changed since: its copy is the version you added, and files.md says so.
    (remote.mac / RESULTING).write_text("Rewritten.\n")
    remote.commit()
    sync(app, work)
    say = owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "And now?"})
    assert say.status_code == 201, say.text
    run = take(orchestrator, reader["id"])
    b = bundle_of(app, run)
    assert [f["id"] for f in b["chat_files"]["files"]] == [copy_id] and b["chat_files"]["files"][0]["sha256"] == hashlib.sha256(TEXT).hexdigest()
    assert "it has changed since" in b["chat_files"]["files_md"]
    finish(orchestrator, run["run_id"], reply="Changed.")
    # Its grant taken away: the next run of the same agent is handed nothing of it.
    assert owner.patch(f"{AGENTS}/{reader['id']}", json={"vault_grants": []}).status_code == 200
    owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Once more"})
    assert bundle_of(app, take(orchestrator, reader["id"]))["chat_files"]["files"] == []


def test_a_form_takes_notes_beside_files_and_your_export_says_which_note_each_copy_is(owner, agent, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = with_files(owner, f"{CHAT}/conversations", [("report.txt", b"Revenue grew.", "text/plain")], agent_id=reader["id"],
                   text="Both, please", notes=json.dumps([{"vault_id": vault, "path": RESULTING}]))
    assert r.status_code == 201, r.text
    mine = r.json()["messages"][0]
    assert ([f["name"] for f in mine["files"]], [n["title"] for n in mine["notes"]]) == (["report.txt"], ["Resulting"])
    bad = with_files(owner, f"{CHAT}/conversations", [("report.txt", b"x", "text/plain")], agent_id=reader["id"], text="x", notes="[not json")
    assert bad.status_code == 422
    too_many = send(owner, "conversations", [(vault, f"{n}.md") for n in range(11)], agent_id=reader["id"], text="x")
    assert too_many.status_code == 422
    from loam import cli
    exported = json.loads(json.dumps(cli.export(conn)))["chat_context"]
    assert [(n["attachment_id"], n["vault_id"], n["ref"]) for n in exported] == [(mine["notes"][0]["id"], vault, RESULTING)]


def test_a_copy_whose_folder_is_hidden_since_goes_to_no_run_and_isnt_named(owner, orchestrator, agent, app, conn, remote, vault):
    """Hidden after it was added: the vault's config changes and it's switched on again without a sync (as
    test_notes' hidden-paths test does), so the note's item is still there and only the rule as it is now keeps it out."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = send(owner, "conversations", [(vault, RESULTING)], agent_id=reader["id"], text="Read this")
    assert r.status_code == 201, r.text
    finish(orchestrator, take(orchestrator, reader["id"])["run_id"], reply="Read.")
    config = {**remote.body["config"], "hidden_paths": [*remote.body["config"]["hidden_paths"], "📘 Knowledge/"]}
    assert owner.patch(f"/ui/api/integrations/{vault}", json={"code": owner.code(), "config": config, "enabled": False}).status_code == 200
    conn.execute("UPDATE integration SET enabled = 1 WHERE id = ?", (vault,))
    conn.commit()
    assert conn.execute("SELECT count(*) FROM item WHERE remote_key = ?", (RESULTING,)).fetchone()[0] == 1  # not synced since
    said = owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Again?"})
    assert said.status_code == 201
    chip = said.json()["messages"][0]["notes"][0]
    assert (chip["moved"], chip["hidden"]) == (False, True)  # muted on your message, as a moved one's: no agent gets it
    b = bundle_of(app, take(orchestrator, reader["id"]))
    assert b["chat_files"]["files"] == [] and "Knowledge" not in b["chat_files"]["files_md"]
    assert "with 1 file" not in b["prompt"]


def test_a_copy_whose_note_moved_since_is_named_but_not_handed_and_its_chip_says_so(owner, orchestrator, agent, app, conn, remote, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = send(owner, "conversations", [(vault, RESULTING)], agent_id=reader["id"], text="Read this")
    copy_id = r.json()["messages"][0]["notes"][0]["id"]
    assert (r.json()["messages"][0]["notes"][0]["moved"], r.json()["messages"][0]["notes"][0]["hidden"]) == (False, False)
    finish(orchestrator, take(orchestrator, reader["id"])["run_id"], reply="Read.")
    remote.pull()
    (remote.mac / RESULTING).rename(remote.mac / "📘 Knowledge/Concepts/Resulting, renamed.md")
    remote.commit("renamed")
    sync(app, vault)
    said = owner.post(f"{CHAT}/conversations/{r.json()['id']}/messages", json={"text": "Again?"})
    assert said.json()["messages"][0]["notes"][0]["moved"] is True
    run = take(orchestrator, reader["id"])
    b = bundle_of(app, run)
    assert b["chat_files"]["files"] == []
    assert f"Not handed over: the note `{RESULTING}` in the vault Personal (id {vault}) your owner added has moved" in b["chat_files"]["files_md"]
    assert "with 1 file" not in b["prompt"]
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/files/{copy_id}").status_code == 404


def test_a_note_too_large_to_read_whole_is_refused_and_nothing_is_stored(owner, agent, conn, app, remote, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    big = "Big.md"
    remote.write(big, "x" * (2 * 1024 * 1024 + 1) + "\n")
    sync(app, vault)
    r = send(owner, "conversations", [(vault, big)], agent_id=reader["id"], text="Read this")
    assert (r.status_code, r.json()["error"]["code"]) == (422, "note_too_large")
    assert (rows(conn, "conversation"), rows(conn, "attachment"), rows(conn, "chat_context")) == (0, 0, 0)
