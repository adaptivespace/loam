"""A change in place (#87, ADR 0046's and 0066's amendments): you select text in a note and ask your chief of staff to
change it; the page puts the proposal into the editor, kept unless you undo it. With no Apply of yours, the level rule
is the gate: the run reads up to the note's vault's level (its ceiling), a proposal from a run above it is refused, and a
#private note in a lower vault is asked about only. The request stays out of Chat, search and memory, and goes after
30 days. Every name and note here is made up."""

from datetime import timedelta

import pytest

from fake_vault import VaultRemote
from test_chat import CHAT
from test_integrations import sync
from test_notes import connect
from test_passage import PASSAGE, anchor_of, ask, propose, rows, tools, working
from test_runs import AGENTS, API, agent, bearer, conn, finish, orchestrator, subscription  # noqa: F401  (fixtures)
from test_vault_local import base, offline, remote  # noqa: F401  (a notes base kept in loam)
from loam import agents, chat, db, levels, memory, user_md

UI = "/ui/api"
NOTE = "Concepts/Decision log.md"
TEXT = f"---\ntitle: Decision log\n---\nTeams forget why. {PASSAGE} It costs five minutes.\n"
SECRET = "The offsite moves to the lake house"  # a restricted note's: never in a standard vault's change
PROFILE = "The owner swims at the lido on Fridays."  # your profile: restricted by default, above a standard vault


@pytest.fixture
def team(owner, monkeypatch, app) -> int:
    """A vault at `standard`, with the note to change."""
    remote = VaultRemote(monkeypatch)
    v = connect(owner, remote, name="Team", tags=("team",), level="standard")
    remote.write(NOTE, TEXT)
    sync(app, v)
    v_remote[v] = remote
    return v


@pytest.fixture
def work(owner, monkeypatch, app) -> int:
    """A vault at `restricted`, with a note a standard change must never read."""
    remote = VaultRemote(monkeypatch)
    v = connect(owner, remote, name="Work", tags=("work",), level="restricted")
    remote.write("Plans/Offsite.md", f"---\ntitle: Offsite\n---\n{SECRET}.\n")
    sync(app, v)
    v_remote[v] = remote
    return v


v_remote: dict[int, VaultRemote] = {}


def chief(owner, agent, *vaults: int, name: str = "chief", **more) -> dict:
    """Your chief of staff, with a read grant on each vault."""
    a = agent(name, scopes=["write"], vault_grants=[{"vault_id": v, "level": "read"} for v in vaults], **more)
    assert owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": a["id"]}).status_code == 200
    return a


def change(owner, anchor: dict, text: str = "Make shorter"):
    return owner.post(f"{CHAT}/changes", json={"text": text, "anchor": anchor})


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def test_a_change_runs_under_its_vaults_level_a_restricted_source_and_your_profile_never_reach_it(owner, orchestrator, agent, app, conn, team, work):
    """The owner's case: in a `standard` vault, nothing `restricted` can reach the note. Its run's ceiling is the vault's
    level, so the Work note and your profile are hidden from it; the same agent asked in the panel gets both."""
    assert owner.put(f"{UI}/user-md", json={"body": PROFILE, "etag": user_md.etag("")}).status_code == 200
    cos = chief(owner, agent, team, work)  # cleared `restricted`: it reads Work
    made = change(owner, anchor_of(owner, team, NOTE))
    assert made.status_code == 201, made.text
    c = made.json()
    assert (c["agent_id"], c["anchor"]["passage"]) == (cos["id"], PASSAGE)
    assert tuple(conn.execute("SELECT level, edit FROM conversation WHERE id = ?", (c["id"],)).fetchone()) == (0, 1)
    run = working(app, orchestrator, cos["id"])
    assert tuple(conn.execute("SELECT ceiling, user_md_id FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()) == (0, None)
    prompt = run["bundle"]["prompt"]
    assert PROFILE not in str(run["bundle"]) and f"\n> {PASSAGE}\n" in prompt
    assert "change to the passage in place" in prompt and "cite the chat" not in prompt  # its own words; no source to cite
    assert "propose_change" in tools(app, run["run_token"])
    by_run = bearer(app, run["run_token"])
    for path in (f"{API}/vaults/{work}/notes/Plans/Offsite.md", f"{API}/vaults/{work}/notes", f"{API}/search?q=offsite"):
        assert SECRET not in by_run.get(path).text
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == 0  # never raised
    assert propose(app, run["run_token"], "A decision log keeps the reasons.").status_code == 200
    finish(orchestrator, run["run_id"], reply="Shortened it.")
    reply = owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]
    assert (reply["text"], reply["proposal"]["text"]) == ("Shortened it.", "A decision log keeps the reasons.")
    # The same agent asked in the panel: no ceiling, your profile and Work within its reach (the control).
    ask(owner, cos["id"], anchor_of(owner, team, NOTE))
    run = working(app, orchestrator, cos["id"])
    assert conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] is None
    assert PROFILE in str(run["bundle"]) and SECRET in bearer(app, run["run_token"]).get(f"{API}/vaults/{work}/notes/Plans/Offsite.md").text


def test_a_proposal_from_a_run_above_the_vaults_level_is_refused_and_only_the_first_counts(owner, orchestrator, agent, app, conn, team, work):
    """The vault was `restricted` when the run started, read Work, and was lowered to `standard` meanwhile."""
    cos = chief(owner, agent, team, work)
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'restricted') WHERE id = ?", (team,))
    c = change(owner, anchor_of(owner, team, NOTE)).json()
    run = working(app, orchestrator, cos["id"])
    assert SECRET in bearer(app, run["run_token"]).get(f"{API}/vaults/{work}/notes/Plans/Offsite.md").text  # within its ceiling then
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'standard') WHERE id = ?", (team,))
    r = propose(app, run["run_token"], SECRET)
    assert error(r) == (403, "level")
    assert conn.execute("SELECT proposal FROM chat_message WHERE run_id = ?", (run["run_id"],)).fetchone()[0] is None
    finish(orchestrator, run["run_id"], reply="I can't change it in place.")
    # Only a run's first proposal counts: the page places that one.
    second = change(owner, anchor_of(owner, team, NOTE)).json()
    run = working(app, orchestrator, cos["id"])
    assert propose(app, run["run_token"], "First.").status_code == 200
    assert error(propose(app, run["run_token"], "Second.")) == (409, "proposed")
    assert conn.execute("SELECT proposal FROM chat_message WHERE run_id = ?", (run["run_id"],)).fetchone()[0] == "First."
    assert c["id"] != second["id"]


def test_a_vault_lowered_before_its_run_starts_hands_the_run_nothing(owner, orchestrator, agent, app, conn, team, work):
    """The request was made while the vault was `restricted` (so was the conversation); lowered since, the run's ceiling
    is `standard`, below the conversation: it starts, and its bundle fetch fails the turn, never handing the text."""
    cos = chief(owner, agent, team, work)
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'restricted') WHERE id = ?", (team,))
    c = change(owner, anchor_of(owner, team, NOTE)).json()
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'standard') WHERE id = ?", (team,))
    started = orchestrator.post(f"{API}/agents/{cos['id']}/runs")
    assert started.status_code == 201, started.text
    got = bearer(app, started.json()["run_token"]).get(f"{API}/runs/{started.json()['run_id']}/bundle")
    assert error(got) == (409, "conversation_restricted") and PASSAGE not in got.text
    assert owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]["state"] == "failed"
    assert not chat.waiting(conn, cos["id"])  # not due again and again


def test_a_private_note_in_a_lower_vault_is_asked_about_but_never_changed_in_place(owner, orchestrator, agent, app, conn, team):
    remote = v_remote[team]
    remote.write(NOTE, TEXT.replace("title: Decision log\n", "title: Decision log\ntags: [private]\n"))
    sync(app, team)
    cos = chief(owner, agent, team, clearance="private")
    asked = ask(owner, cos["id"], anchor_of(owner, team, NOTE))
    assert asked.status_code == 201, asked.text  # asking about it still works, the chat private
    before = rows(conn, "conversation")
    r = change(owner, anchor_of(owner, team, NOTE))
    assert error(r) == (409, "above_vault") and "#private" in r.json()["error"]["message"]
    assert rows(conn, "conversation") == before  # nothing stored


def test_a_note_tagged_private_after_the_request_is_never_handed_to_its_run(owner, orchestrator, agent, app, conn, team):
    cos = chief(owner, agent, team, clearance="private")
    assert change(owner, anchor_of(owner, team, NOTE)).status_code == 201
    remote = v_remote[team]
    remote.write(NOTE, TEXT.replace("title: Decision log\n", "title: Decision log\ntags: [private]\n"))
    sync(app, team)
    run = working(app, orchestrator, cos["id"])
    assert PASSAGE not in run["bundle"]["prompt"] and "Decision log" not in run["bundle"]["prompt"]
    assert "propose_change" not in tools(app, run["run_token"])
    assert error(propose(app, run["run_token"], "Changed.")) == (404, "no_passage")


def test_what_refuses_a_change(owner, agent, conn, team):
    anchor = anchor_of(owner, team, NOTE)
    assert error(change(owner, anchor)) == (409, "no_chief_of_staff")
    chief(owner, agent, name="nobody")  # no grant on Team
    assert error(change(owner, anchor)) == (409, "note_not_readable")
    chief(owner, agent, team)
    whole = {k: anchor[k] for k in ("vault_id", "path", "etag")}
    assert error(change(owner, whole)) == (422, "no_passage")  # the whole note: select all of it
    assert rows(conn, "conversation") == 0


def test_a_new_change_stops_an_older_one_still_on_its_way_even_with_its_chief_of_staff_replaced(owner, orchestrator, agent, app, conn, team):
    """One at a time per note, the newest: a reload or another tab never leaves the note locked with nothing to stop."""
    last = lambda c: owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"][-1]  # noqa: E731
    first = chief(owner, agent, team)
    a = change(owner, anchor_of(owner, team, NOTE)).json()
    run = working(app, orchestrator, first["id"])  # its run under way
    second = chief(owner, agent, team, name="second")  # the chief of staff replaced meanwhile
    b = change(owner, anchor_of(owner, team, NOTE))
    assert b.status_code == 201, b.text
    assert (last(a)["state"], last(a)["error"]) == ("failed", chat.STOPPED)
    assert conn.execute("SELECT status FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == "failed"
    assert propose(app, run["run_token"], "Late.").status_code == 401  # its token stopped: nothing of it is placed
    c = change(owner, anchor_of(owner, team, NOTE)).json()  # b still waits for its run: stopped too
    assert (last(b.json())["state"], last(c)["state"]) == ("failed", "waiting")
    assert chat.next_turn(conn, second["id"])["conversation_id"] == c["id"]


def test_a_change_takes_no_follow_up_its_one_turn_is_the_request(owner, orchestrator, agent, app, conn, team):
    """Only the request's own turn is placed: a later turn's proposal would be one the page never shows (#87)."""
    cos = chief(owner, agent, team)
    c = change(owner, anchor_of(owner, team, NOTE)).json()
    finish(orchestrator, working(app, orchestrator, cos["id"])["run_id"], reply="Shortened it.")
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Shorter still"})
    assert error(r) == (409, "change_request")
    assert rows(conn, "chat_message") == 2 and chat.next_turn(conn, cos["id"]) is None


def test_a_change_takes_no_hand_off(owner, orchestrator, agent, app, conn, team):
    cos = chief(owner, agent, team)
    other = agent("other", scopes=["write"], vault_grants=[{"vault_id": team, "level": "read"}])
    c = change(owner, anchor_of(owner, team, NOTE)).json()
    finish(orchestrator, working(app, orchestrator, cos["id"])["run_id"], reply="Shortened it.")
    r = owner.post(f"{CHAT}/conversations/{c['id']}/messages", json={"text": "Your view?", "agent_id": other["id"]})
    assert error(r) == (409, "change_request")
    assert chat.next_turn(conn, other["id"]) is None


def test_a_stopped_change_is_never_retried_so_one_change_at_a_time_holds(owner, orchestrator, agent, app, conn, team):
    cos = chief(owner, agent, team)
    a = change(owner, anchor_of(owner, team, NOTE)).json()
    b = change(owner, anchor_of(owner, team, NOTE)).json()  # stops a
    stopped = owner.get(f"{CHAT}/conversations/{a['id']}").json()["messages"][-1]
    assert stopped["state"] == "failed"
    r = owner.post(f"{CHAT}/messages/{stopped['id']}/retry")
    assert error(r) == (409, "change_request")
    assert chat.next_turn(conn, cos["id"])["conversation_id"] == b["id"]
    assert owner.get(f"{CHAT}/conversations/{a['id']}").json()["messages"][-1]["state"] == "failed"


def test_a_change_run_keeps_no_memory(owner, orchestrator, agent, app, team):
    cos = chief(owner, agent, team)
    change(owner, anchor_of(owner, team, NOTE))
    run = working(app, orchestrator, cos["id"])
    assert error(bearer(app, run["run_token"]).post(f"{API}/memory", json={"text": "The owner keeps a decision log."})) == (409, "change_run")
    finish(orchestrator, run["run_id"], reply="Done.")
    ask(owner, cos["id"], anchor_of(owner, team, NOTE))  # the panel's run: memory as ever (none set up here)
    run = working(app, orchestrator, cos["id"])
    assert error(bearer(app, run["run_token"]).post(f"{API}/memory", json={"text": "The owner keeps a decision log."}))[1] != "change_run"


def test_a_note_that_takes_no_change_is_refused(owner, agent, monkeypatch, app):
    remote = VaultRemote(monkeypatch)
    v = connect(owner, remote, name="Team", tags=("team",), level="standard", append_only_paths=[NOTE])
    remote.write(NOTE, TEXT)
    sync(app, v)
    chief(owner, agent, v)
    assert error(change(owner, anchor_of(owner, v, NOTE))) == (403, "append_only")


def test_requests_stay_out_of_chat_search_and_memory_and_go_after_30_days(owner, orchestrator, agent, app, conn, team, monkeypatch):
    kept = []
    monkeypatch.setattr(memory, "keep", lambda *a, **k: kept.append(a))
    cos = chief(owner, agent, team)
    c = change(owner, anchor_of(owner, team, NOTE), "Rewrite it as a haiku about zeppelins").json()
    run = working(app, orchestrator, cos["id"])
    finish(orchestrator, run["run_id"], reply="Zeppelins drift by.", cost_usd=0.02)
    assert kept == []  # no memory of the agent's
    assert c["id"] not in [x["id"] for x in owner.get(f"{CHAT}/conversations").json()["conversations"]]
    assert owner.get(f"{UI}/search", params={"q": "zeppelins"}).json()["groups"] == []
    asked = ask(owner, cos["id"], anchor_of(owner, team, NOTE), "Zeppelins: how is this different?").json()  # a chat: listed, found, kept
    assert [x["id"] for x in owner.get(f"{CHAT}/conversations").json()["conversations"]] == [asked["id"]]
    assert owner.get(f"{UI}/search", params={"q": "zeppelins"}).json()["groups"] != [] and len(kept) == 1
    # After 30 days it's deleted; its run stays in the run log, with its cost.
    assert chat.purge(conn) == 0
    assert chat.purge(conn, chat._now() + timedelta(days=31)) == 1
    assert conn.execute("SELECT count(*) FROM conversation WHERE id = ?", (c["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT cost_usd FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == 0.02
    assert conn.execute("SELECT count(*) FROM conversation WHERE id = ?", (asked["id"],)).fetchone()[0] == 1


def test_the_vault_says_whether_your_chief_of_staff_reads_it(owner, agent, team, work):
    said = lambda: {v["id"]: v["chief_reads"] for v in owner.get(f"{UI}/vaults").json()["vaults"]}  # noqa: E731
    assert said() == {team: None, work: None}  # no chief of staff
    chief(owner, agent, team)
    assert said() == {team: True, work: False}


def test_a_change_on_a_notes_base_kept_in_loam_runs_under_its_level(owner, orchestrator, agent, app, conn, base):
    """The default for a new install (ADR 0072): a notes base with no git host. Its level is the ceiling, as a repository's."""
    path, passage = "📘 Knowledge/Mental Models/Decision log.md", "Write decisions down."
    cos = chief(owner, agent, base)
    made = change(owner, anchor_of(owner, base, path, passage))
    assert made.status_code == 201, made.text
    run = working(app, orchestrator, cos["id"])
    vault_rank = levels.rank(agents.vault_level_of(agents.vault(conn, base)))
    assert conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == vault_rank
    assert propose(app, run["run_token"], "Write each decision down.").status_code == 200
    # A change you accept is yours (#92): your editor saves it, though agents only add to a note of yours here.
    finish(orchestrator, run["run_id"], reply="Done.")
    now = owner.get(f"{UI}/vaults/{base}/notes/{path}").json()
    saved = owner.put(f"{UI}/vaults/{base}/notes/{path}", json={"body": now["body"].replace(passage, "Write each decision down."), "etag": now["etag"]})
    assert saved.status_code == 200 and "Write each decision down." in saved.json()["body"] and "written_by" not in saved.json()["frontmatter"]


def test_the_assistant_make_it_intelligent_makes_answers_and_changes_on_the_notes_base(owner, orchestrator, app, conn, base, monkeypatch):
    """#91: the assistant the Notes page makes, with Read on the base and its own goals only, is offered Change… and Ask
    an agent there: a change in place's run proposes, and a panel's run is handed the passage."""
    from loam import agent_setup

    monkeypatch.setattr(agent_setup, "runs_on", lambda cards, built: ("claude", ["claude-code"]))  # the runner and a provider: test_setup_agents
    made = owner.post(f"{UI}/agent-setup/assistant", json={"vault_id": base})
    assert made.status_code == 201, made.text
    cos = made.json()["agent"]
    assert next(v for v in owner.get(f"{UI}/vaults").json()["vaults"] if v["id"] == base)["chief_reads"] is True
    path, passage = "📘 Knowledge/Mental Models/Decision log.md", "Write decisions down."
    assert change(owner, anchor_of(owner, base, path, passage)).status_code == 201
    run = working(app, orchestrator, cos["id"])
    assert propose(app, run["run_token"], "Write each decision down.").status_code == 200
    finish(orchestrator, run["run_id"])
    asked = ask(owner, cos["id"], anchor_of(owner, base, path, passage))
    assert asked.status_code == 201, asked.text
    assert passage in working(app, orchestrator, cos["id"])["bundle"]["prompt"]
