"""Systemwide search: your chats, a conversation by its title and each message by its text, in your
Ctrl/Cmd+K search, and never in an agent's (GET /api/v1/search, the MCP tool `search`), whatever its scopes."""

from contextlib import closing
from datetime import date

from conftest import rewind
from test_chat import new_chat, say, take
from test_mcp import bearer
from test_runs import agent, conn, finish, orchestrator, subscription  # noqa: F401  (fixtures)
from loam import agents, db, search

TODAY = date(2026, 10, 20)
UI, API = "/ui/api", "/api/v1"
WORD = "kumquat"  # in the chat below, and nowhere else


def hits(conn, q: str = WORD) -> dict[str, list[dict]]:
    return {g["kind"]: g["hits"] for g in search.find(conn, q, TODAY, reader=search.YOU)}


def test_a_title_your_message_and_a_reply_once_it_arrives_are_found_by_your_search(owner, orchestrator, agent, conn):
    assistant = agent("assistant")
    c = new_chat(owner, assistant["id"], f"Plan the {WORD} harvest")
    mine, turn = c["messages"]
    assert {k: [(h["id"], h["title"], h["link"]) for h in v] for k, v in hits(conn).items()} == {
        "conversation": [(c["id"], f"Plan the {WORD} harvest", f"#/chat/{c['id']}")],
        "chat_message": [(mine["id"], f"Plan the {WORD} harvest", f"#/chat/{c['id']}?m={mine['id']}")]}
    assert hits(conn, "quokka") == {}  # the turn waits: no text yet
    finish(orchestrator, take(orchestrator, assistant["id"])["run_id"], reply="The quokka picks them in May.")
    [reply] = hits(conn, "quokka")["chat_message"]
    assert reply["id"] == turn["id"] and reply["snippet"] == ["The ", "quokka", " picks them in May."]
    # Renamed, it's found by its new title only; through your route as here.
    assert owner.patch(f"{UI}/chat/conversations/{c['id']}", json={"title": "Orchard"}).status_code == 200
    groups = owner.get(f"{UI}/search", params={"q": "orchard"}).json()["groups"]
    assert [(g["kind"], [h["id"] for h in g["hits"]]) for g in groups] == [("conversation", [c["id"]])]
    assert "conversation" not in hits(conn) and hits(conn)["chat_message"][0]["title"] == "Orchard"
    assert search.rebuild(conn) == 0


def test_an_archived_chat_is_found_and_marked(owner, agent, conn):
    """Archived, a chat leaves the list, not your search: its title and its messages are found, each hit saying so."""
    c = new_chat(owner, agent("assistant")["id"], f"Plan the {WORD} harvest")
    assert {k: [h["archived"] for h in v] for k, v in hits(conn).items()} == {"conversation": [False], "chat_message": [False]}
    assert owner.patch(f"{UI}/chat/conversations", json={"changes": [{"id": c["id"], "archived": True}]}).status_code == 204
    assert {k: [h["archived"] for h in v] for k, v in hits(conn).items()} == {"conversation": [True], "chat_message": [True]}


def test_an_agents_search_never_returns_your_chats_whatever_its_scopes(app, owner, orchestrator, agent, conn):
    """Neither its own token nor the run answering the chat, over HTTP or MCP: not a hit, an excerpt or an id. What it
    may read it still finds, so the search did run."""
    assistant = agent("assistant", scopes=[s for s in agents.SCOPES if s != "assigned"])  # every scope it may hold at once (read, not assigned)
    owner.post(f"{UI}/goals", json={"title": f"{WORD} jam", "horizon": "day", "date": "2026-10-20"})
    c = new_chat(owner, assistant["id"], f"The {WORD} secret recipe")
    run = take(orchestrator, assistant["id"])
    tokens = {"its token": owner.post(f"/ui/api/agents/{assistant['id']}/tokens").json()["token"], "its chat run": run["run_token"]}
    for who, token in tokens.items():
        client = bearer(app, token)
        r = client.get(f"{API}/search", params={"q": WORD})
        assert r.status_code == 200, (who, r.text)
        assert [g["kind"] for g in r.json()["groups"]] == ["goal"], who
        error, answer = client.tool("search", q=WORD)
        assert not error and answer == r.json(), who
        assert "secret" not in r.text and c["id"] not in r.text and not any(m["id"] in r.text for m in c["messages"]), who
    finish(orchestrator, run["run_id"], reply=f"Here is the {WORD} secret.")
    assert [g["kind"] for g in bearer(app, tokens["its token"]).get(f"{API}/search", params={"q": "secret"}).json()["groups"]] == []
    assert set(hits(conn, "secret")) == {"conversation", "chat_message"}  # yours has them


def test_no_reader_but_you_gets_a_chat_whichever_kinds_it_asks_for(owner, agent, conn):
    """The rule is in `find`, which every search goes through, not only in the route's choice of kinds."""
    new_chat(owner, agent("assistant")["id"], f"The {WORD} secret recipe")
    every_scope = frozenset(agents.SCOPES) | {"messages", "send", "notes"}
    assert not set(search.kinds_for(every_scope)) & set(search.OWNER_KINDS)
    assert search.find(conn, WORD, TODAY, search.KINDS, reader=search.Reader(agent=1)) == []
    assert search.find(conn, WORD, TODAY, search.OWNER_KINDS, reader=search.Reader(agent=1, withheld=True)) == []


def test_deleting_a_conversation_takes_it_and_its_messages_out(owner, orchestrator, agent, conn):
    assistant = agent("assistant")
    c = new_chat(owner, assistant["id"], f"The {WORD} harvest")
    finish(orchestrator, take(orchestrator, assistant["id"])["run_id"], reply=f"Pick the {WORD}s in May.")
    say(owner, c["id"], f"More {WORD}s?")
    assert [len(v) for v in hits(conn).values()] == [1, 3]
    assert owner.delete(f"{UI}/chat/conversations/{c['id']}").status_code == 204
    assert hits(conn) == {} and owner.get(f"{UI}/search", params={"q": WORD}).json()["groups"] == []
    assert conn.execute("SELECT count(*) FROM search_doc WHERE kind IN ('conversation', 'chat_message')").fetchone()[0] == 0
    assert search.rebuild(conn) == 0
    conn.execute("INSERT INTO search_fts (search_fts, rank) VALUES ('integrity-check', 1)")


def test_the_migration_indexes_the_chats_you_already_have(owner, agent, settings):
    c = new_chat(owner, agent("assistant")["id"], f"The {WORD} harvest")
    with closing(db.connect(settings.db_path)) as conn:
        with db.write(conn):
            for kind, name in conn.execute("SELECT type, name FROM sqlite_master WHERE name LIKE 'search_conversation%'"
                                           " OR name LIKE 'search_chat_message%' ORDER BY type = 'view'").fetchall():  # triggers first
                conn.execute(f"DROP {kind} {name}")
            conn.execute("DELETE FROM search_doc WHERE kind IN ('conversation', 'chat_message')")
        rewind(conn, 58)
        assert db.migrate(conn, upto=59) == 59
        assert {k: [h["id"] for h in v] for k, v in hits(conn).items()} == {"conversation": [c["id"]], "chat_message": [c["messages"][0]["id"]]}
