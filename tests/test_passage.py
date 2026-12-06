"""A chat about a passage of a note (ADR 0046): asked from a selection in the note editor, judged when it's made as
an added note is (the agent must reach the note; a private vault restricts it), the passage in a run's prompt only while
that run's agent reaches the note, a change proposed only by the anchored chat's own run (propose_change), and applied
by you, under the vault's lock, at the version it was made for, or where the passage still is exactly once."""

import sqlite3
from datetime import date

import pytest

from fake_vault import VaultRemote
from test_chat import CHAT, hand_off, take
from test_notes import DIARY, LOG, RESULTING, connect
from test_runs import AGENTS, API, agent, bearer, clock, conn, finish, orchestrator, subscription  # noqa: F401  (fixtures)
from test_integrations import INT, sync
from loam import chat, db, notes, secrets

UI = "/ui/api"
EMOJI = "📘 Knowledge/Concepts/Emoji.md"
# Two emoji (two UTF-16 code units each, one code point each) before the passage: Python's indices and the page's differ.
EMOJI_TEXT = "---\ntitle: Emoji\n---\n🧩🧩 Teams forget why. A decision log keeps the reasons next to the outcome. It costs five minutes.\n"
PASSAGE = "A decision log keeps the reasons next to the outcome."


@pytest.fixture
def remote(monkeypatch):
    return VaultRemote(monkeypatch)


@pytest.fixture
def vault(owner, remote, app):
    """Personal, private as every vault is by default, with a note that has emoji before its passage."""
    v = connect(owner, remote)
    remote.write(EMOJI, EMOJI_TEXT)
    sync(app, v)
    return v


def u16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def anchor_of(owner, vault_id: int, path: str, passage: str = PASSAGE) -> dict:
    """The anchor the page sends: the passage's range in the whole file, in UTF-16 code units, at the note's version."""
    n = owner.get(f"{UI}/vaults/{vault_id}/notes/{path}").json()
    at = n["body"].index(passage)
    return {"vault_id": vault_id, "path": path, "from": u16(n["body"][:at]), "to": u16(n["body"][:at]) + u16(passage), "passage": passage, "etag": n["etag"]}


def ask(owner, agent_id: int, anchor: dict, text: str = "How is this different from an ADR?", **more):
    return owner.post(f"{CHAT}/conversations", json={"agent_id": agent_id, "text": text, "anchor": anchor, **more})


def working(app, orchestrator, agent_id: int) -> dict:
    """The waiting turn's run, its bundle fetched (its turn working, as when its agent runs), with its bundle."""
    run = take(orchestrator, agent_id)
    b = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle")
    assert b.status_code == 200, b.text
    return run | {"bundle": b.json()}


def tools(app, token: str) -> set[str]:
    r = bearer(app, token).post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return {t["name"] for t in r.json()["result"]["tools"]}


def propose(app, token: str, text: str):
    return bearer(app, token).post(f"{API}/chat/proposal", json={"text": text})


def rows(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_ranges_are_utf16_code_units_never_pythons_indices():
    text = "🧩🧩 ab"  # 🧩 is one code point and two code units
    assert notes.len16(text) == 7 and len(text) == 5
    assert notes.slice16(text, 5, 7) == "ab" and text[5:7] == ""  # Python's indices would miss it
    assert notes.slice16(text, 1, 3) is None  # half of an emoji: never a passage
    assert notes.slice16(text, 6, 9) is None  # past the end
    assert notes.splice16(text, 5, 6, "X") == "🧩🧩 Xb"
    with pytest.raises(ValueError):
        notes.splice16(text, 1, 3, "X")  # never half an emoji
    with pytest.raises(ValueError):
        notes.splice16(text, 6, 9, "X")  # nor past the end


def test_an_anchored_chat_is_restricted_from_its_start_and_its_passage_is_in_the_runs_prompt_with_the_tool(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    anchor = anchor_of(owner, vault, EMOJI)
    assert anchor["from"] == EMOJI_TEXT.index(PASSAGE) + 2  # two emoji before it: two code units more than Python counts
    r = ask(owner, reader["id"], anchor)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["restricted"] is True  # Personal is private: from the chat's own write, before any run read it
    assert conn.execute("SELECT level FROM conversation WHERE id = ?", (c["id"],)).fetchone()[0] == 1  # marked, not only in flight
    assert c["anchor"] == {"vault_id": vault, "path": EMOJI, "from": anchor["from"], "to": anchor["to"], "passage": PASSAGE, "etag": anchor["etag"],
                           "blocked": None}
    assert owner.get(f"{CHAT}/conversations").json()["conversations"][0]["anchor"]["path"] == EMOJI  # in Chat, as any chat
    run = working(app, orchestrator, reader["id"])
    prompt = run["bundle"]["prompt"]
    assert f"a passage of your owner's note `{EMOJI}` in the vault Personal (id {vault})" in prompt
    assert f"\n> {PASSAGE}\n" in prompt and "call the propose_change tool" in prompt
    assert prompt.index(PASSAGE) < prompt.index("How is this different")  # before the conversation, as data
    assert "\n\nChat with @reader on [[Emoji]], " in prompt  # the chat as a note's source names its note
    assert "reaches the note in the vault Personal only: in a note of another vault, leave out \"on [[…]]\"" in prompt  # [[Emoji]] elsewhere is another note
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == 1
    assert "propose_change" in tools(app, run["run_token"])
    # Never to an agent's own token, nor to a run of a chat about no passage.
    token = owner.post(f"{AGENTS}/{reader['id']}/tokens").json()["token"]
    assert "propose_change" not in tools(app, token)
    assert propose(app, token, "x").json()["error"]["code"] == "no_passage"


def test_the_chat_as_a_source_links_its_note_by_path_when_another_note_has_its_name(owner, orchestrator, agent, app, remote, vault):
    """A link by name alone would reach neither note in Obsidian, and the vault lint flags it."""
    remote.write("Archive/Emoji.md", "---\ntitle: Old emoji\n---\nOlder.\n")
    sync(app, vault)
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    assert ask(owner, reader["id"], anchor_of(owner, vault, EMOJI)).status_code == 201
    assert "\n\nChat with @reader on [[📘 Knowledge/Concepts/Emoji]], " in working(app, orchestrator, reader["id"])["bundle"]["prompt"]


def test_the_chat_as_a_source_is_one_line_whatever_the_agents_name_or_the_notes_path_holds(owner, agent, conn, remote, vault, app):
    """A git path may hold a newline, though no route serves one (`{path:path}` stops at it): the anchor is moved to it
    in the database, as a sync or rename could leave a note."""
    odd = "Odd\nname.md"
    remote.write(odd, "---\ntitle: Odd\n---\nText.\n")
    sync(app, vault)
    ada = agent("Ada\u2028Lovelace", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])  # a line separator is printable
    c = ask(owner, ada["id"], whole(owner, vault, EMOJI))
    assert c.status_code == 201, c.text
    with db.write(conn):
        conn.execute("UPDATE chat_anchor SET path = ? WHERE conversation_id = ?", (odd, c.json()["id"]))
    turn = conn.execute("SELECT * FROM chat_message WHERE conversation_id = ? AND author_id = ?", (c.json()["id"], ada["id"])).fetchone()
    line, where = chat.source(conn, turn, date(2026, 11, 23))
    assert (line, where) == ("Chat with @Ada Lovelace on [[Odd name]], 23 November 2026", "Personal")
    assert len(line.splitlines()) == 1


def test_an_anchor_the_agent_cant_read_is_refused_when_you_ask_and_nothing_is_stored(owner, agent, conn, vault, remote, app):
    nobody = agent("nobody", scopes=["write"])
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = ask(owner, nobody["id"], anchor_of(owner, vault, EMOJI))
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert "nobody has no grant on Personal" in r.json()["error"]["message"]
    r = ask(owner, reader["id"], anchor_of(owner, vault, DIARY, "Private."))  # a folder hidden from agents: you read it, no agent does
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    assert (rows(conn, "conversation"), rows(conn, "chat_message"), rows(conn, "chat_anchor"), rows(conn, "memory")) == (0, 0, 0, 0)
    # A range that isn't the passage, or a version that isn't the note's now: refused before any judgement.
    bad = anchor_of(owner, vault, EMOJI) | {"from": EMOJI_TEXT.index(PASSAGE)}  # Python's index: two code units short
    assert ask(owner, reader["id"], bad).json()["error"]["code"] == "not_the_passage"
    stale = anchor_of(owner, vault, EMOJI)
    remote.write(EMOJI, EMOJI_TEXT + "More.\n")
    sync(app, vault)
    assert (ask(owner, reader["id"], stale).status_code, rows(conn, "chat_anchor")) == (412, 0)


def test_the_passage_reaches_a_run_only_while_its_agent_may_read_the_note(owner, orchestrator, agent, app, conn, remote):
    """A normal vault: the chat isn't restricted, so a hand-off to an agent without a grant runs, and gets nothing of the
    passage, not even its note's name; nor does the chat's own agent once its grant is gone. Neither may propose."""
    work = connect(owner, remote, name="Work", tags=("work",), level="standard")
    remote.write(EMOJI, EMOJI_TEXT)
    sync(app, work)
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": work, "level": "read"}])
    ben = agent("ben", scopes=["write"])
    c = ask(owner, reader["id"], anchor_of(owner, work, EMOJI)).json()
    assert c["restricted"] is False
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    hand_off(owner, c["id"], ben["id"], "Ben, your view?")
    run = working(app, orchestrator, ben["id"])
    assert PASSAGE not in run["bundle"]["prompt"] and "Emoji" not in run["bundle"]["prompt"] and "Work" not in run["bundle"]["prompt"]
    assert "\n\nChat with @ben, " in run["bundle"]["prompt"]  # the source names the agent whose turn it is, and no note it can't read
    assert "propose_change" not in tools(app, run["run_token"])
    assert propose(app, run["run_token"], "Rewritten.").status_code == 404
    finish(orchestrator, run["run_id"], reply="No idea.")
    assert owner.patch(f"{AGENTS}/{reader['id']}", json={"vault_grants": []}).status_code == 200
    owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Once more"})
    run = working(app, orchestrator, reader["id"])
    assert PASSAGE not in run["bundle"]["prompt"] and "propose_change" not in tools(app, run["run_token"])


def test_a_proposal_is_its_own_runs_for_its_own_turn_scrubbed_and_capped(owner, orchestrator, agent, app, conn, vault, monkeypatch):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], anchor_of(owner, vault, EMOJI)).json()
    other = owner.post(f"{CHAT}/conversations", json={"agent_id": reader["id"], "text": "About nothing in particular"}).json()
    run = working(app, orchestrator, reader["id"])  # the oldest waiting turn: the anchored chat's
    monkeypatch.setattr(secrets, "_known", {"sk-live-0123456789abcdef"})
    said = bearer(app, run["run_token"]).post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "propose_change", "arguments": {"text": "A decision log keeps the reasons (sk-live-0123456789abcdef) beside the outcome."}}})
    assert said.json()["result"]["isError"] is False, said.text
    turn = conn.execute("SELECT * FROM chat_message WHERE run_id = ?", (run["run_id"],)).fetchone()
    assert turn["conversation_id"] == c["id"] and "sk-live" not in turn["proposal"] and turn["proposal_etag"] == c["anchor"]["etag"]
    # Applied, a change is the passage every later run is given: a passage's limit, not a note's.
    too_long = propose(app, run["run_token"], "x" * (chat.PASSAGE_MAX + 1))
    assert (too_long.status_code, too_long.json()["error"]["code"]) == (422, "invalid")
    finish(orchestrator, run["run_id"], reply="Here's a tighter version.")
    shown = owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]
    assert shown["proposal"] == {"text": turn["proposal"], "etag": c["anchor"]["etag"], "applied": False}
    assert propose(app, run["run_token"], "Late.").status_code == 401  # its run has ended: its token with it
    # The next run, of a chat about no passage, can't reach the anchored chat's turn: none of its own to propose for.
    run = working(app, orchestrator, reader["id"])
    assert conn.execute("SELECT conversation_id FROM chat_message WHERE run_id = ?", (run["run_id"],)).fetchone()[0] == other["id"]
    assert propose(app, run["run_token"], "Sneaky.").json()["error"]["code"] == "no_passage"
    assert "propose_change" not in tools(app, run["run_token"])


def test_a_run_proposes_for_its_own_turn_only_never_another_chat_of_its_agent(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    first = ask(owner, reader["id"], anchor_of(owner, vault, EMOJI), "Expand on this").json()
    run = working(app, orchestrator, reader["id"])  # the first chat's turn
    second = ask(owner, reader["id"], anchor_of(owner, vault, EMOJI, "It costs five minutes."), "And this?").json()  # the agent's newest turn
    assert propose(app, run["run_token"], NEW).status_code == 200
    proposals = dict(conn.execute("SELECT conversation_id, proposal FROM chat_message WHERE proposal IS NOT NULL").fetchall())
    assert proposals == {first["id"]: NEW} and second["id"] not in proposals


def test_a_note_no_change_may_be_applied_to_offers_no_tool_and_apply_says_why(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], anchor_of(owner, vault, LOG, "Log")).json()  # Personal's log.md: append-only
    assert c["anchor"]["blocked"]["code"] == "append_only"
    run = working(app, orchestrator, reader["id"])
    assert "propose_change" not in tools(app, run["run_token"]) and "propose none" in run["bundle"]["prompt"]
    assert propose(app, run["run_token"], "Diary").status_code == 404
    # Were one stored all the same (it never is), Apply refuses it.
    conn.execute("UPDATE chat_message SET proposal = 'Diary', proposal_etag = ? WHERE run_id = ?", (c["anchor"]["etag"], run["run_id"]))
    conn.commit()
    r = owner.post(f"{CHAT}/messages/{conn.execute('SELECT id FROM chat_message WHERE run_id = ?', (run['run_id'],)).fetchone()[0]}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "append_only")


def test_a_change_that_would_break_the_frontmatter_is_refused_as_a_proposal(owner, orchestrator, agent, app, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    ask(owner, reader["id"], anchor_of(owner, vault, EMOJI, "---\ntitle: Emoji"))
    run = working(app, orchestrator, reader["id"])
    r = propose(app, run["run_token"], "Title: Emoji")
    assert (r.status_code, r.json()["error"]["code"]) == (422, "lint")
    assert propose(app, run["run_token"], "---\ntitle: Emoji, revised").status_code == 200


def proposed(owner, orchestrator, agent, app, vault, text: str, path: str = EMOJI, passage: str = PASSAGE) -> tuple[dict, str]:
    """An anchored chat whose reply proposed `text`: (the conversation, the reply's id)."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], anchor_of(owner, vault, path, passage), "Expand on this").json()
    run = working(app, orchestrator, reader["id"])
    assert propose(app, run["run_token"], text).status_code == 200
    finish(orchestrator, run["run_id"], reply="Expanded.")
    return c, owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["id"]


NEW = "A decision log 📒 keeps the reasons next to the outcome: the options weighed, and who was consulted."


def test_apply_writes_the_passage_at_its_version_and_moves_the_anchor_and_a_second_apply_is_412(owner, orchestrator, agent, app, conn, remote, vault):
    c, reply = proposed(owner, orchestrator, agent, app, vault, NEW)
    before = len(remote.log("--format=%H").split())
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text
    expected = EMOJI_TEXT.replace(PASSAGE, NEW)
    assert remote.read(EMOJI) == expected and len(remote.log("--format=%H").split()) == before + 1
    assert remote.log("-1", "--format=%an") == "loam (me)\n"  # your write, not the agent's
    assert r.json()["note"]["body"] == expected
    anchor = r.json()["conversation"]["anchor"]
    assert (anchor["passage"], anchor["etag"], anchor["from"], anchor["to"]) == (NEW, r.json()["note"]["etag"], c["anchor"]["from"], c["anchor"]["from"] + u16(NEW))
    assert notes.slice16(expected, anchor["from"], anchor["to"]) == NEW
    assert r.json()["conversation"]["messages"][-1]["proposal"]["applied"] is True
    again = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert (again.status_code, again.json()["error"]["code"]) == (412, "applied")
    assert len(remote.log("--format=%H").split()) == before + 1


def test_an_unrelated_edit_since_doesnt_force_a_conflict_the_passage_is_found_again(owner, orchestrator, agent, app, remote, vault):
    c, reply = proposed(owner, orchestrator, agent, app, vault, NEW)
    edited = EMOJI_TEXT.replace("Teams forget why.", "🗂️ Teams forget why, often.")  # before the passage, emoji and all: it moves
    remote.write(EMOJI, edited)
    sync(app, vault)
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text
    assert remote.read(EMOJI) == edited.replace(PASSAGE, NEW)
    anchor = r.json()["conversation"]["anchor"]
    assert anchor["from"] == u16(edited[:edited.index(PASSAGE)]) != c["anchor"]["from"]
    assert notes.slice16(remote.read(EMOJI), anchor["from"], anchor["to"]) == NEW


def test_a_range_is_never_trusted_alone_apply_checks_the_passage_is_there(owner, orchestrator, agent, app, conn, remote, vault):
    """A stored range that isn't the passage in its version (Python's indices, here: two code units short) never splices
    the note there: the passage is found where it is, or it's a conflict."""
    c, reply = proposed(owner, orchestrator, agent, app, vault, NEW)
    with conn:
        conn.execute("UPDATE chat_anchor SET range_from = ?, range_to = ?", (EMOJI_TEXT.index(PASSAGE), EMOJI_TEXT.index(PASSAGE) + len(PASSAGE)))
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text
    assert remote.read(EMOJI) == EMOJI_TEXT.replace(PASSAGE, NEW)


def test_a_range_that_cuts_an_emoji_is_found_again_never_a_500(owner, orchestrator, agent, app, conn, remote, vault):
    c, reply = proposed(owner, orchestrator, agent, app, vault, NEW)
    remote.write(EMOJI, EMOJI_TEXT.replace("Teams forget why.", "Teams forget why, often."))  # changed since: the conflict's side is made too
    sync(app, vault)
    start = EMOJI_TEXT.index("🧩") + 1  # inside the emoji's two code units
    with conn:
        conn.execute("UPDATE chat_anchor SET range_from = ?, range_to = ?", (start, start + u16(PASSAGE)))
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text
    assert remote.read(EMOJI) == EMOJI_TEXT.replace("Teams forget why.", "Teams forget why, often.").replace(PASSAGE, NEW)


EXPANDED = PASSAGE + " Written later, it records what we wish we had thought."  # an expansion: the passage's words kept


def test_an_expansion_already_in_the_note_by_hand_is_a_conflict_not_applied_twice(owner, orchestrator, agent, app, remote, vault):
    c, reply = proposed(owner, orchestrator, agent, app, vault, EXPANDED)
    pasted = EMOJI_TEXT.replace(PASSAGE, EXPANDED)  # you pasted the change yourself, in Obsidian
    remote.write(EMOJI, pasted)
    sync(app, vault)
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "conflict")
    assert remote.read(EMOJI) == pasted


def test_an_expansion_whose_record_failed_after_its_commit_is_a_conflict_not_applied_twice(owner, orchestrator, agent, app, remote, vault, monkeypatch):
    """The vault commit landed, the database write after it didn't (the anchor not moved, the proposal not marked); a sync
    then brings the committed version. Applying again finds the passage's words inside the expansion: never again."""
    import sqlite3
    c, reply = proposed(owner, orchestrator, agent, app, vault, EXPANDED)
    real = notes.land_locked

    def failing(*args, then=None, **kwargs):
        def lost(written):
            raise sqlite3.OperationalError("disk I/O error")
        return real(*args, then=lost, **kwargs)
    monkeypatch.setattr(notes, "land_locked", failing)
    with pytest.raises(sqlite3.OperationalError):
        owner.post(f"{CHAT}/messages/{reply}/apply")
    monkeypatch.setattr(notes, "land_locked", real)
    assert remote.read(EMOJI) == EMOJI_TEXT.replace(PASSAGE, EXPANDED)
    sync(app, vault)
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "conflict")
    assert remote.read(EMOJI) == EMOJI_TEXT.replace(PASSAGE, EXPANDED)


def test_a_change_to_a_crlf_note_keeps_its_line_endings(owner, orchestrator, agent, app, remote, vault):
    path = "📘 Knowledge/Concepts/Windows.md"
    body = "---\r\ntitle: Windows\r\n---\r\nFirst line.\r\nA decision log keeps the reasons.\r\nLast line.\r\n"
    remote.write(path, body)
    sync(app, vault)
    assert "\r\n" in owner.get(f"{UI}/vaults/{vault}/notes/{path}").json()["body"]
    passage = "A decision log keeps the reasons.\r\nLast line."
    c, reply = proposed(owner, orchestrator, agent, app, vault, "A decision log keeps the reasons,\nand who weighed them.\nLast line.", path, passage)
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text
    assert r.json()["note"]["body"] == body.replace(passage, "A decision log keeps the reasons,\r\nand who weighed them.\r\nLast line.")
    assert "\n" not in r.json()["note"]["body"].replace("\r\n", "")
    assert r.json()["conversation"]["anchor"]["passage"] == "A decision log keeps the reasons,\r\nand who weighed them.\r\nLast line."


def test_a_proposal_for_a_range_that_isnt_the_passage_is_refused(owner, orchestrator, agent, app, conn, vault):
    """The propose path checks the stored range before it splices, as Apply does: never a 500, never a
    change spliced in where the passage isn't."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    ask(owner, reader["id"], anchor_of(owner, vault, EMOJI))
    run = working(app, orchestrator, reader["id"])
    with conn:
        conn.execute("UPDATE chat_anchor SET range_from = range_from - 2, range_to = range_to - 2")  # Python's indices
    r = propose(app, run["run_token"], NEW)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "passage_changed")
    assert conn.execute("SELECT count(*) FROM chat_message WHERE proposal IS NOT NULL").fetchone()[0] == 0


def test_a_run_whose_turn_isnt_working_yet_may_not_propose(owner, orchestrator, agent, app, vault):
    """Taken, its bundle not fetched: the run hasn't been judged against the chat yet, so it has nothing to propose for."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    ask(owner, reader["id"], anchor_of(owner, vault, EMOJI))
    run = take(orchestrator, reader["id"])
    r = propose(app, run["run_token"], NEW)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "no_passage")
    assert "propose_change" not in tools(app, run["run_token"])


def test_mcp_asks_the_database_whether_a_run_may_propose_only_where_it_matters(owner, orchestrator, agent, app, vault, monkeypatch):
    from loam import passage
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    ask(owner, reader["id"], anchor_of(owner, vault, EMOJI))
    run = working(app, orchestrator, reader["id"])
    asked = []
    real = passage.offered
    monkeypatch.setattr(passage, "offered", lambda *a, **kw: asked.append(a) or real(*a, **kw))
    mcp = bearer(app, run["run_token"])
    call = lambda method, **params: mcp.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).json()  # noqa: E731
    call("ping")
    assert "result" in call("tools/call", name="me", arguments={})
    assert asked == []  # any other tool, or method: not asked
    assert "propose_change" in {t["name"] for t in call("tools/list")["result"]["tools"]}
    assert call("tools/call", name="propose_change", arguments={"text": NEW})["result"]["isError"] is False
    assert len(asked) == 2


@pytest.mark.parametrize("edit", [lambda t: t.replace(PASSAGE, "A decision log keeps reasons."),  # the passage changed
                                  lambda t: t + PASSAGE + "\n"])  # there twice: which one?
def test_a_passage_changed_or_ambiguous_since_is_a_conflict_and_nothing_is_written(owner, orchestrator, agent, app, conn, remote, vault, edit):
    c, reply = proposed(owner, orchestrator, agent, app, vault, NEW)
    remote.write(EMOJI, edit(EMOJI_TEXT))
    sync(app, vault)
    before = remote.log("--format=%H")
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "conflict")
    assert r.json()["note"]["body"] == edit(EMOJI_TEXT) and r.json()["proposed"] == EMOJI_TEXT.replace(PASSAGE, NEW)
    assert remote.log("--format=%H") == before
    assert conn.execute("SELECT etag FROM chat_anchor").fetchone()[0] == c["anchor"]["etag"]
    assert owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["proposal"]["applied"] is False


def test_a_proposal_for_a_version_the_anchor_moved_past_is_412(owner, orchestrator, agent, app, remote, vault):
    c, first = proposed(owner, orchestrator, agent, app, vault, NEW)
    owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Shorter, please"})
    run = working(app, orchestrator, c["agent_id"])
    assert propose(app, run["run_token"], "A decision log keeps the reasons.").status_code == 200
    finish(orchestrator, run["run_id"], reply="Shorter.")
    second = owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["id"]
    assert owner.post(f"{CHAT}/messages/{second}/apply").status_code == 200
    r = owner.post(f"{CHAT}/messages/{first}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (412, "superseded")
    assert remote.read(EMOJI) == EMOJI_TEXT.replace(PASSAGE, "A decision log keeps the reasons.")


# --- the whole note: Ctrl/Cmd+J with nothing selected ---------------------------------------------------------------

def whole(owner, vault_id: int, path: str) -> dict:
    """The anchor the page sends for the whole note: no range, no passage, the note's version."""
    return {"vault_id": vault_id, "path": path, "etag": owner.get(f"{UI}/vaults/{vault_id}/notes/{path}").json()["etag"]}


def test_a_whole_note_chat_has_no_range_goes_as_a_copy_and_a_short_one_is_quoted_with_the_tool(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    anchor = whole(owner, vault, EMOJI)
    r = ask(owner, reader["id"], anchor, "What's this note about?", notes=[{"vault_id": vault, "path": EMOJI}])  # @-added too: one copy
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["anchor"] == {"vault_id": vault, "path": EMOJI, "from": None, "to": None, "passage": EMOJI_TEXT, "etag": anchor["etag"], "blocked": None}
    assert c["restricted"] is True  # Personal is private: the taint, from the chat's own write
    assert conn.execute("SELECT level FROM conversation WHERE id = ?", (c["id"],)).fetchone()[0] == 1
    assert [n["path"] for n in c["messages"][0]["notes"]] == [EMOJI]  # the note goes with your message, as an @-added one does
    run = working(app, orchestrator, reader["id"])
    b = run["bundle"]
    assert [f["path"].split("/")[1] for f in b["chat_files"]["files"]] == ["Emoji.md"]
    assert f"a copy of the note `{EMOJI}` in the vault Personal (id {vault})" in b["chat_files"]["files_md"]
    assert f"your owner's whole note `{EMOJI}` in the vault Personal (id {vault})" in b["prompt"]
    assert "\n> 🧩🧩 Teams forget why." in b["prompt"] and "with the whole new text of the note" in b["prompt"]
    assert "propose_change" in tools(app, run["run_token"])


def test_a_partial_anchor_is_refused(owner, agent, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    for missing in ("from", "to", "passage"):
        partial = {k: v for k, v in anchor_of(owner, vault, EMOJI).items() if k != missing}
        assert ask(owner, reader["id"], partial).status_code == 422
    assert rows(conn, "chat_anchor") == 0
    # Nor does the table take one (migration 0102): a range without its passage, or half a range.
    assert ask(owner, reader["id"], whole(owner, vault, EMOJI)).status_code == 201
    for half in ("range_from = 0", "range_to = 3", "range_from = 0, range_to = 3, passage = NULL"):
        with pytest.raises(sqlite3.IntegrityError), conn:
            conn.execute(f"UPDATE chat_anchor SET {half}")


def test_a_whole_note_the_agent_cant_read_is_refused_and_one_too_large_to_read_whole_too(owner, agent, conn, app, remote, vault):
    nobody = agent("nobody", scopes=["write"])
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    r = ask(owner, nobody["id"], whole(owner, vault, EMOJI))
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    r = ask(owner, reader["id"], whole(owner, vault, DIARY))  # hidden from agents
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_not_readable")
    big = "Big.md"
    remote.write(big, "x" * (2 * 1024 * 1024 + 1) + "\n")  # the size cap: past vault.NOTE_MAX, not read whole
    sync(app, vault)
    r = ask(owner, reader["id"], whole(owner, vault, big))
    assert (r.status_code, r.json()["error"]["code"]) == (422, "note_too_large")
    stale = whole(owner, vault, EMOJI)
    remote.write(EMOJI, EMOJI_TEXT + "More.\n")
    sync(app, vault)
    assert ask(owner, reader["id"], stale).status_code == 412
    assert (rows(conn, "conversation"), rows(conn, "chat_anchor"), rows(conn, "attachment"), rows(conn, "chat_context")) == (0, 0, 0, 0)


def test_a_whole_note_reaches_a_run_only_while_its_agent_may_read_it(owner, orchestrator, agent, app, conn, remote):
    """The per-run check (notes.reach): a hand-off to an agent without a grant gets neither the note's copy nor its text
    nor its name, and may not propose."""
    work = connect(owner, remote, name="Work", tags=("work",), level="standard")
    remote.write(EMOJI, EMOJI_TEXT)
    sync(app, work)
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": work, "level": "read"}])
    ben = agent("ben", scopes=["write"])
    c = ask(owner, reader["id"], whole(owner, work, EMOJI)).json()
    assert c["restricted"] is False  # a normal vault: no taint
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    hand_off(owner, c["id"], ben["id"], "Ben, your view?")
    run = working(app, orchestrator, ben["id"])
    b = run["bundle"]
    assert "Teams forget" not in b["prompt"] and "Emoji" not in b["prompt"] and "Work" not in b["prompt"]
    assert b["chat_files"]["files"] == [] and "Emoji" not in b["chat_files"]["files_md"]
    assert "propose_change" not in tools(app, run["run_token"]) and propose(app, run["run_token"], "x").status_code == 404


def test_a_long_whole_note_is_asked_about_only_edits_need_a_selection(owner, orchestrator, agent, app, conn, remote, vault):
    path = "📘 Knowledge/Concepts/Long.md"
    body = "---\ntitle: Long\n---\n" + "A sentence of a long note.\n" * 200
    assert len(body) > chat.PASSAGE_MAX
    remote.write(path, body)
    sync(app, vault)
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, path)).json()
    assert (c["anchor"]["from"], c["anchor"]["passage"]) == (None, None)
    run = working(app, orchestrator, reader["id"])
    b = run["bundle"]
    assert [f["path"].split("/")[1] for f in b["chat_files"]["files"]] == ["Long.md"]  # questions work: it's a copy among its files
    assert "too long to change whole" in b["prompt"] and "A sentence of a long note." not in b["prompt"]
    assert "propose_change" not in tools(app, run["run_token"])
    assert propose(app, run["run_token"], "Short now.").json()["error"]["code"] == "no_passage"


def whole_proposed(owner, orchestrator, agent, app, vault, text: str, path: str = EMOJI) -> tuple[dict, str]:
    """A whole-note chat whose reply proposed `text`: (the conversation, the reply's id)."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, path), "Tighten it").json()
    run = working(app, orchestrator, reader["id"])
    r = propose(app, run["run_token"], text)
    assert r.status_code == 200, r.text
    finish(orchestrator, run["run_id"], reply="Tightened.")
    return c, owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["id"]


WHOLE_NEW = "---\ntitle: Emoji\n---\n🧩🧩 Teams forget why; a decision log keeps the reasons.\n"


def test_a_whole_note_change_is_applied_at_its_version_the_anchor_stays_whole(owner, orchestrator, agent, app, conn, remote, vault):
    c, reply = whole_proposed(owner, orchestrator, agent, app, vault, WHOLE_NEW)
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text
    assert remote.read(EMOJI) == WHOLE_NEW and r.json()["note"]["body"] == WHOLE_NEW
    anchor = r.json()["conversation"]["anchor"]
    assert (anchor["from"], anchor["to"], anchor["passage"], anchor["etag"]) == (None, None, WHOLE_NEW, r.json()["note"]["etag"])
    again = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert (again.status_code, again.json()["error"]["code"]) == (412, "applied")
    # The next run is given the note as it is now, not only its copy from before the change.
    owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "And now?"})
    assert "\n> 🧩🧩 Teams forget why; a decision log keeps the reasons.\n" in working(app, orchestrator, c["agent_id"])["bundle"]["prompt"]


@pytest.mark.parametrize("edit", [lambda t: t + "Added in Obsidian.\n",  # even an edit elsewhere in it: nothing to find the whole note by
                                  lambda t: t.replace("Teams forget why.", "Teams forget.")])
def test_a_whole_note_changed_since_is_a_conflict_and_nothing_is_written(owner, orchestrator, agent, app, conn, remote, vault, edit):
    c, reply = whole_proposed(owner, orchestrator, agent, app, vault, WHOLE_NEW)
    remote.write(EMOJI, edit(EMOJI_TEXT))
    sync(app, vault)
    before = remote.log("--format=%H")
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "conflict")
    assert r.json()["note"]["body"] == edit(EMOJI_TEXT) and r.json()["proposed"] == WHOLE_NEW
    assert remote.log("--format=%H") == before
    assert tuple(conn.execute("SELECT etag, range_from FROM chat_anchor").fetchone()) == (c["anchor"]["etag"], None)


def test_a_whole_note_no_change_may_be_applied_to_offers_no_tool_and_apply_says_why(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, LOG)).json()  # append-only
    assert c["anchor"]["blocked"]["code"] == "append_only"
    run = working(app, orchestrator, reader["id"])
    assert "propose_change" not in tools(app, run["run_token"]) and "propose none" in run["bundle"]["prompt"]
    assert propose(app, run["run_token"], "Diary").status_code == 404
    conn.execute("UPDATE chat_message SET proposal = 'Diary', proposal_etag = ? WHERE run_id = ?", (c["anchor"]["etag"], run["run_id"]))
    conn.commit()
    r = owner.post(f"{CHAT}/messages/{conn.execute('SELECT id FROM chat_message WHERE run_id = ?', (run['run_id'],)).fetchone()[0]}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "append_only")



@pytest.mark.parametrize("selected", [True, False], ids=["passage", "whole note"])
def test_a_note_in_a_vault_loam_only_reads_is_asked_about_and_offers_no_change(owner, orchestrator, agent, app, conn, vault, selected):
    """A note that opens without its editor (here a vault loam only reads; an append-only one above) is asked
    about from its reading view, or whole: the chat is made as any, and its run is told to propose none, without the
    tool. Apply refuses a proposal all the same (none is ever stored)."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    assert owner.patch(f"{INT}/{vault}", json={"permission": "read"}).status_code == 200
    r = ask(owner, reader["id"], anchor_of(owner, vault, EMOJI) if selected else whole(owner, vault, EMOJI))
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["restricted"] is True and c["anchor"]["blocked"]["code"] == "read_only"  # the reach check and the taint, as any
    run = working(app, orchestrator, reader["id"])
    prompt = run["bundle"]["prompt"]
    assert "propose_change" not in tools(app, run["run_token"])
    assert "propose none" in prompt and "call the propose_change tool" not in prompt
    assert (f"\n> {PASSAGE}\n" in prompt) is selected  # a passage is quoted; the whole note is its copy
    assert [f["path"].split("/")[1] for f in run["bundle"]["chat_files"]["files"]] == ([] if selected else [EMOJI.split("/")[-1]])
    assert propose(app, run["run_token"], "Changed.").status_code == 404
    conn.execute("UPDATE chat_message SET proposal = 'Changed.', proposal_etag = ? WHERE run_id = ?", (c["anchor"]["etag"], run["run_id"]))
    conn.commit()
    r = owner.post(f"{CHAT}/messages/{conn.execute('SELECT id FROM chat_message WHERE run_id = ?', (run['run_id'],)).fetchone()[0]}/apply")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "read_only")

# Each new message of yours in a whole-note chat reads the note again: the anchor follows your own edits.

def edit(owner, vault_id: int, path: str, body: str) -> str:
    """Your save in the editor (autosave included): the note's new version."""
    now = owner.get(f"{UI}/vaults/{vault_id}/notes/{path}").json()
    r = owner.put(f"{UI}/vaults/{vault_id}/notes/{path}", json={"body": body, "etag": now["etag"]})
    assert r.status_code == 200, r.text
    return r.json()["etag"]


EDITED = EMOJI_TEXT.replace("It costs five minutes.", "It costs five minutes, and saves an hour.")


def test_your_next_message_moves_a_whole_note_anchor_to_your_edit_and_its_change_applies(owner, orchestrator, agent, app, conn, remote, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI), "What's this about?").json()
    first = working(app, orchestrator, reader["id"])
    assert propose(app, first["run_token"], WHOLE_NEW).status_code == 200  # for the version you asked about
    finish(orchestrator, first["run_id"], reply="Decisions.")
    old = owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["id"]
    etag = edit(owner, vault, EMOJI, EDITED)  # you edit the note after asking
    sent = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Now tighten it"}).json()
    stale = owner.post(f"{CHAT}/messages/{old}/apply")
    assert (stale.status_code, stale.json()["error"]["code"]) == (412, "superseded")  # made for the version before your edit
    assert (sent["anchor"]["etag"], sent["anchor"]["passage"], sent["anchor"]["from"]) == (etag, EDITED, None)
    assert [n["path"] for n in sent["messages"][-2]["notes"]] == [EMOJI]  # a fresh copy, with your message
    run = working(app, orchestrator, reader["id"])
    assert "\n> 🧩🧩 Teams forget why. A decision log keeps the reasons next to the outcome. It costs five minutes, and saves an hour.\n" in run["bundle"]["prompt"]
    assert "the newest copy as it was when your owner last wrote" in run["bundle"]["prompt"]
    assert propose(app, run["run_token"], WHOLE_NEW).status_code == 200
    finish(orchestrator, run["run_id"], reply="Tightened.")
    reply = owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["id"]
    r = owner.post(f"{CHAT}/messages/{reply}/apply")
    assert r.status_code == 200, r.text  # no conflict: it was made for the version you wrote about
    assert remote.read(EMOJI) == WHOLE_NEW
    # Unchanged since, nothing is read again: no second copy.
    again = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Thanks"}).json()
    assert again["messages"][-2]["notes"] == [] and again["anchor"]["etag"] == r.json()["note"]["etag"]


def test_a_whole_note_refresh_keeps_the_reach_check_and_the_taint(owner, orchestrator, agent, app, conn, remote):
    """A hand-off to an agent without a grant reads nothing again (the note doesn't exist to it): no copy, the anchor
    where it was. Read again for one that may read it, a vault private since restricts the chat in that message's write."""
    work = connect(owner, remote, name="Work", tags=("work",), level="standard")
    remote.write(EMOJI, EMOJI_TEXT)
    sync(app, work)
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": work, "level": "read"}], clearance="restricted")  # cleared for it once it is raised (ADR 0066)
    ben = agent("ben", scopes=["write"])
    c = ask(owner, reader["id"], whole(owner, work, EMOJI)).json()
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    edit(owner, work, EMOJI, EDITED)
    shown = hand_off(owner, c["id"], ben["id"], "Ben, your view?")  # 201: not refused for a note it can't read
    assert shown["anchor"]["etag"] == c["anchor"]["etag"] and shown["messages"][-2]["notes"] == []
    run = working(app, orchestrator, ben["id"])
    assert "saves an hour" not in run["bundle"]["prompt"] and run["bundle"]["chat_files"]["files"] == []
    finish(orchestrator, run["run_id"], reply="No idea.")
    with conn:
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'restricted') WHERE id = ?", (work,))
    assert owner.get(f"{CHAT}/conversations/{c['id']}").json()["restricted"] is False  # no turn on its way, nothing marked (a waiting one counts at its agent's clearance)
    sent = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "And now?"})
    assert sent.status_code == 201, sent.text
    assert sent.json()["anchor"]["passage"] == EDITED and sent.json()["restricted"] is True
    assert conn.execute("SELECT level FROM conversation WHERE id = ?", (c["id"],)).fetchone()[0] == 1


def test_a_whole_note_grown_past_the_passage_limit_becomes_ask_only_and_past_note_max_isnt_read_again(owner, orchestrator, agent, app, conn, remote, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI)).json()
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    grown = edit(owner, vault, EMOJI, EMOJI_TEXT + "A longer note now.\n" * 400)
    sent = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Shorten it"}).json()
    assert (sent["anchor"]["from"], sent["anchor"]["passage"], sent["anchor"]["etag"]) == (None, None, grown)
    run = working(app, orchestrator, reader["id"])
    assert "too long to change whole" in run["bundle"]["prompt"] and "propose_change" not in tools(app, run["run_token"])
    finish(orchestrator, run["run_id"], reply="Select a part.")
    # Past what loam reads whole, a refresh never fails your message: it's sent, the anchor stays, no copy goes.
    remote.write(EMOJI, "x" * (2 * 1024 * 1024 + 1) + "\n")
    sync(app, vault)
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "And now?"})
    assert r.status_code == 201, r.text
    assert r.json()["anchor"]["etag"] == grown and r.json()["messages"][-2]["notes"] == []


def test_a_vault_syncing_never_fails_a_message_the_next_one_reads_the_note_again(owner, orchestrator, agent, app, conn, vault, monkeypatch):
    from loam.http import ApiError
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI)).json()
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    etag = edit(owner, vault, EMOJI, EDITED)
    real = notes.read_note

    def busy(*a, **kw):
        raise ApiError(503, "vault_busy", "The vault is syncing; try again in a moment")
    monkeypatch.setattr(notes, "read_note", busy)
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Still there?"})
    assert r.status_code == 201, r.text
    assert r.json()["anchor"]["etag"] == c["anchor"]["etag"] and r.json()["messages"][-2]["notes"] == []
    monkeypatch.setattr(notes, "read_note", real)
    # The run is told its anchor is behind the note, not that it's the note as you last wrote it; the tool stays.
    run = working(app, orchestrator, reader["id"])
    said = run["bundle"]["prompt"]
    assert "a change proposed now won't apply: tell your owner, and ask them to send their message again" in said
    # Ours, before the quote: never on a `> ` line of the note, which the run is told is data.
    from loam.passage import BEHIND
    warning = BEHIND.strip()
    assert said.index(warning) < said.index("\n> ") and f"> {warning[:30]}" not in said
    assert "propose_change" in tools(app, run["run_token"])
    finish(orchestrator, run["run_id"], reply="Please send it again.")
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "And now?"})
    assert r.json()["anchor"]["etag"] == etag and [n["path"] for n in r.json()["messages"][-2]["notes"]] == [EMOJI]
    assert "won't apply" not in working(app, orchestrator, reader["id"])["bundle"]["prompt"]  # up to date again


def test_the_anchor_moves_only_from_the_version_it_was_read_at(owner, agent, conn, vault):
    """Another write moved it meanwhile (an Apply): a refresh read before that never moves it back."""
    from zoneinfo import ZoneInfo
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI)).json()
    stale = chat.Anchor(vault, EMOJI, "Emoji", None, None, EDITED, "f" * 40)
    copy = chat.NoteCopy(vault, EMOJI, "Emoji", "f" * 40, EDITED.encode())
    chat.post(conn, c["id"], "Again", ZoneInfo("Europe/Berlin"), notes=[copy], built=None, rewhole=("0" * 40, stale, copy))
    assert tuple(conn.execute("SELECT etag, passage FROM chat_anchor").fetchone()) == (c["anchor"]["etag"], EMOJI_TEXT)
    chat.post(conn, c["id"], "Again", ZoneInfo("Europe/Berlin"), notes=[copy], built=None, rewhole=(c["anchor"]["etag"], stale, copy))
    assert tuple(conn.execute("SELECT etag, passage FROM chat_anchor").fetchone()) == ("f" * 40, EDITED)  # from the version read: moved


def test_a_run_is_handed_only_the_newest_copy_of_a_note(owner, orchestrator, agent, app, conn, vault):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI)).json()
    first_copy = c["messages"][0]["notes"][0]["id"]
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    edit(owner, vault, EMOJI, EDITED)
    sent = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Again"}).json()
    newest = sent["messages"][-2]["notes"][0]["id"]
    run = working(app, orchestrator, reader["id"])
    files = run["bundle"]["chat_files"]
    assert [f["id"] for f in files["files"]] == [newest] and files["files_md"].count(EMOJI) == 1
    fetch = bearer(app, run["run_token"]).get
    assert fetch(f"{API}/runs/{run['run_id']}/files/{newest}").status_code == 200
    assert fetch(f"{API}/runs/{run['run_id']}/files/{first_copy}").status_code == 404  # an older copy: never handed


def test_a_refresh_copy_with_no_room_is_left_out_the_anchor_moves_and_a_413_says_to_start_a_new_chat(owner, orchestrator, agent, app, conn, vault, monkeypatch):
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI)).json()
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    monkeypatch.setattr(chat, "FILES_TOTAL", conn.execute("SELECT sum(size) FROM attachment").fetchone()[0] + 10)  # full, near enough
    etag = edit(owner, vault, EMOJI, EDITED)
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Again"})
    assert r.status_code == 201, r.text
    assert (r.json()["anchor"]["etag"], r.json()["anchor"]["passage"], r.json()["messages"][-2]["notes"]) == (etag, EDITED, [])
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", files={"file": ("big.txt", b"x" * 100, "text/plain")}, data={"text": "And this"})
    assert (r.status_code, r.json()["error"]["code"]) == (413, "too_large")
    assert "start a new chat" in r.json()["error"]["message"]


def test_a_note_you_add_with_at_is_never_left_out_for_room_the_413_says_to_start_a_new_chat(owner, orchestrator, agent, app, conn, vault, monkeypatch):
    """The refresh's own copy is left out when there's no room; one you @-added in the same message (the same note: one
    copy) is yours, so the message is refused instead, nothing stored, the anchor where it was."""
    reader = agent("reader", scopes=["write"], vault_grants=[{"vault_id": vault, "level": "read"}])
    c = ask(owner, reader["id"], whole(owner, vault, EMOJI)).json()
    finish(orchestrator, working(app, orchestrator, reader["id"])["run_id"], reply="Read.")
    monkeypatch.setattr(chat, "FILES_TOTAL", conn.execute("SELECT sum(size) FROM attachment").fetchone()[0] + 10)
    edit(owner, vault, EMOJI, EDITED)
    before = rows(conn, "chat_message")
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Compare with @Emoji", "notes": [{"vault_id": vault, "path": EMOJI}]})
    assert (r.status_code, r.json()["error"]["code"]) == (413, "too_large") and "start a new chat" in r.json()["error"]["message"]
    assert rows(conn, "chat_message") == before
    assert conn.execute("SELECT etag FROM chat_anchor").fetchone()[0] == c["anchor"]["etag"]
