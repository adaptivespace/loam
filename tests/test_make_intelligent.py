"""Make it intelligent (#93, ADR 0019's amendment): once agents run here and something they run on is connected, one
press sets up the notes base kept in loam: the assistant (when you have no chief of staff), the curator, its job filing
every note you write there into the base itself, its folder, the index loam keeps, its weekly lint, its two recurring
tasks, then AGENTS.md. The database part is all or nothing; pressed again, it finishes what's left and duplicates
nothing. The notes there before are left as they are. Every note and name is made up."""

import json

import pytest

from fake_vault import VaultRemote
from test_ingest import article, add as queue
from test_notes import connect
from test_setup_agents import FAKE, NAME, clean, conn, notes as start, orchestrator, settings  # noqa: F401 (fixtures)
from test_vault_local import put
from loam import agent_setup, agents, goals, inbox, ingest, knowledge_setup as ks, notes
from loam.integrations import store

UI = "/ui/api"
SETUP = f"{UI}/reading/knowledge/setup"
MINE = "Daily/2026-12-01.md"  # a note of yours, there before


def press(owner, base: int, **more):
    """The summary's one button, as Make it intelligent sends it."""
    body = {"base_id": base, "assistant": {"vault_id": base}, "agent": {"name": "Curator", "soul_md": ks.soul()}, "skills": [ks.SKILL]}
    return owner.post(SETUP, json=body | more)


def status(owner, base: int) -> dict:
    r = owner.get(SETUP, params={"base_id": base})
    assert r.status_code == 200, r.text
    return r.json()


def items(answer: dict) -> list[str]:
    return [i["item"] for i in answer["missing"]]


def counts(conn) -> tuple:
    return tuple(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                 for t in ("agent", "agent_version", "ingest_job", "ingest", "lint_job", "goal", "pickup", "skill"))


def config(owner, base: int) -> dict:
    return owner.get(f"{UI}/integrations/{base}").json()["config"]


def paths(owner, base: int) -> set[str]:
    return {n["path"] for n in owner.get(f"{UI}/vaults/{base}/notes").json()["notes"]}


def write(owner, base: int, path: str, body: str) -> str:
    r = put(owner, base, path, body)
    assert r.status_code == 201, r.text
    return r.json()["etag"]


@pytest.fixture
def ready(owner, orchestrator, monkeypatch) -> int:
    """Agents here, Claude's subscription connected, and a notes base with a note of yours in it."""
    monkeypatch.setenv(NAME, FAKE)
    base = start(owner)
    write(owner, base, MINE, "Met a friend about the garden plan.\n")
    return base


def test_without_agents_or_a_provider_the_status_says_so_and_nothing_is_made(owner, conn, request):
    """Criterion 7: the flow stops at the step that's missing, and the button makes nothing."""
    base = start(owner)
    assert items(status(owner, base))[0] == "runner"
    before = counts(conn)
    r = press(owner, base)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "no_runner")
    request.getfixturevalue("orchestrator")  # agents here now, with nothing to run on
    got = status(owner, base)
    assert items(got)[0] == "provider" and not got["complete"]
    r = press(owner, base)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "no_provider")
    assert counts(conn) == before and config(owner, base).get("lint_paths", []) == []
    assert "AGENTS.md" not in paths(owner, base)


def test_one_press_sets_up_the_whole_base_and_a_second_changes_nothing(owner, conn, ready):
    """The issue's criteria 1, 2 and 5: one press, with no agents yet, and no code."""
    got = status(owner, ready)
    assert not got["complete"] and "runner" not in items(got) and "provider" not in items(got)
    done = press(owner, ready)
    assert done.status_code == 200, done.text
    out = done.json()
    assert out["complete"] and out["missing"] == [], out["missing"]
    names = {a["name"]: a for a in owner.get(f"{UI}/agents").json()["agents"]}
    assistant, curator = names[agent_setup.ASSISTANT], names["Curator"]
    assert owner.get(f"{UI}/agents").json()["chief_of_staff_id"] == assistant["id"]
    # the curator runs on what the assistant runs on; the narrowest that works; a new agent's clearance, so no code
    assert (curator["runtime"], curator["provider"], curator["model"]) == (assistant["runtime"], assistant["provider"], assistant["model"])
    assert set(curator["scopes"]) == set(ks.CURATOR_SCOPES) and curator["vault_grants"] == [{"vault_id": ready, "level": "write"}]
    assert curator["clearance"] == "restricted" and curator["skills"] and curator["max_cost_usd"] == agent_setup.ASSISTANT_COST
    job = out["job"]
    assert (job["name"], job["agent_id"], job["reader_vault_id"]) == (ks.JOB_NAME, curator["id"], ready)
    assert job["sources"] == [{"vault_id": ready, "patterns": [ks.WHOLE], "target_vault_id": ready}]
    c = config(owner, ready)
    assert (c["lint_paths"], c["index_paths"], c["generated_index_paths"], c["summary_paths"]) == (
        [ks.FOLDER], ["knowledge/index.md"], ["knowledge/index.md"], [ks.FOLDER])
    assert [(j["vault_id"], j["agent_id"]) for j in owner.get(f"{UI}/lint/jobs").json()["jobs"]] == [(ready, curator["id"])]
    assert out["base"] == {"id": ready, "name": out["base"]["name"], "folder": ks.FOLDER, "index": "knowledge/index.md", "agents_md": True}
    agents_md = owner.get(f"{UI}/vaults/{ready}/notes/AGENTS.md").json()
    assert "`knowledge/Concepts/`" in agents_md["body"] and "`knowledge/index.md`" in agents_md["body"] and "{{" not in agents_md["body"]
    # what the curator may do to your notes anywhere, no more: properties and links, never your words (#92's rule)
    assert "links below your text" in agents_md["body"] and "changes nothing" not in agents_md["body"]
    # every evening at 21:00, every Sunday at 20:00, in loam's timezone: due then, there
    tasks = {r["title"]: r for r in conn.execute("SELECT * FROM goal WHERE deleted_at IS NULL AND assignee_id = ?", (curator["id"],))}
    assert (tasks[ks.FILING_TITLE]["recur_freq"], tasks[ks.FILING_TITLE]["start_time"]) == ("daily", "21:00")
    assert (tasks[ks.LINT_TITLE]["recur_freq"], tasks[ks.LINT_TITLE]["recur_days"], tasks[ks.LINT_TITLE]["start_time"]) == ("weekly", "sun", "20:00")
    tz = owner.app.state.settings.timezone
    from datetime import datetime
    from zoneinfo import ZoneInfo
    due = datetime.fromisoformat(inbox.due_at(conn, tasks[ks.FILING_TITLE], ZoneInfo(tz)).replace("Z", "+00:00")).astimezone(ZoneInfo(tz))
    assert due.strftime("%H:%M") == "21:00"
    assert out["runs"]["last_at"] is None and out["runs"]["next_at"] is not None
    nxt = datetime.fromisoformat(out["runs"]["next_at"].replace("Z", "+00:00")).astimezone(ZoneInfo(tz))
    assert nxt.strftime("%H:%M") in ("20:00", "21:00")
    # and again: nothing more, AGENTS.md as it was
    before, text = counts(conn), agents_md
    again = press(owner, ready, agent_id=curator["id"], agent=None)
    assert again.status_code == 200, again.text
    assert counts(conn) == before and owner.get(f"{UI}/vaults/{ready}/notes/AGENTS.md").json()["etag"] == text["etag"]
    assert press(owner, ready).status_code == 200 and counts(conn) == before  # the first body again, its answer lost


def test_your_notes_from_before_are_dealt_with_unchanged_and_only_what_you_write_after_is_filed(owner, conn, ready):
    """Criteria 3 and 6: the notes there before stay as they are and are never sources; a new note is; and never
    AGENTS.md, the index, an agent's note or a meeting loam filed."""
    etag = owner.get(f"{UI}/vaults/{ready}/notes/{MINE}").json()["etag"]
    assert press(owner, ready).status_code == 200
    assert owner.get(f"{UI}/vaults/{ready}/notes/{MINE}").json()["etag"] == etag  # unchanged, where it was
    job = ingest._reader_job(conn, there=False)
    curator = conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    assert [tuple(r) for r in conn.execute("SELECT run_id, outcome FROM ingest WHERE path = ?", (MINE,))] == [(ingest.BEFORE, "skipped")]
    write(owner, ready, "Ideas/Compost.md", "---\ntags: [work]\n---\nA new thought on compost.\n")
    write(owner, ready, "Ideas/By an agent.md", "---\nwritten_by: agent\n---\nAn agent's note.\n")
    write(owner, ready, "Meetings/Standup.md", "A meeting loam filed.\n")
    item = conn.execute("SELECT id FROM item ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO meeting_file (item_id, vault_id, path, content_hash, region_sha, state, at) VALUES (?, ?, ?, 'x', 'x', 'written', 'x')",
                 (item, ready, "Meetings/Standup.md"))
    conn.commit()
    write(owner, ready, "Top level.md", "A note at the top of the base.\n")  # `**` takes these too
    found = ingest.pending(conn, curator, job)[0]
    assert sorted(e["path"] for _, _, e in found) == ["Ideas/Compost.md", "Top level.md"]
    # a note from before, renamed: still dealt with, by its blob
    moved = owner.patch(f"{UI}/vaults/{ready}/notes/{MINE}", json={"rename": "Archive/Garden.md"})
    assert moved.status_code == 200, moved.text
    assert "Archive/Garden.md" not in [e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]]
    # edited, a note from before is a source again: dealt with by its version, not its date
    r = put(owner, ready, "Archive/Garden.md", "Met a friend about the garden plan.\nAnd the shed.\n", moved.json()["etag"])
    assert r.status_code == 200, r.text
    assert sorted(e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]) == ["Archive/Garden.md", "Ideas/Compost.md", "Top level.md"]
    # the changelog doesn't show the setup's ledger rows
    log = owner.get(f"{UI}/ingest/changelog").json()
    assert not [e for e in log["entries"] if e["kind"] == "source"]


def test_a_note_tagged_like_another_vault_is_filed_in_the_base(owner, conn, ready, monkeypatch):
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/work.git", notes={"Daily/x.md": "x\n"})
    connect(owner, remote, name="Work", tags=("work",))
    assert press(owner, ready).status_code == 200
    job = ingest._reader_job(conn, there=False)
    acc = notes.access_for(conn, agents.OWNER_ID, ready)
    source = json.loads(job["sources_json"])[0]
    assert ingest._target(conn, acc, source, ["work"]) == ready


def test_an_existing_reader_destination_is_kept_unless_you_move_it(owner, conn, ready, monkeypatch):
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/wiki.git", notes={"Daily/x.md": "x\n"})
    wiki = connect(owner, remote, name="Wiki", tags=("wiki",), lint_paths=["Knowledge/"])
    made = owner.post(f"{UI}/agents", json={"name": "Filer", "scopes": ["write", "reading"], "vault_grants": [{"vault_id": wiki, "level": "write"}]})
    filer = made.json()["id"]
    r = owner.post(f"{UI}/ingest/jobs", json={"name": "reading", "agent_id": filer, "reader_vault_id": wiki,
                                             "sources": [{"vault_id": wiki, "patterns": ["Daily/**"], "target_vault_id": wiki}]})
    assert r.status_code == 201, r.text
    doc = article(conn, owner)
    queue(owner, doc, "For the garden")
    got = status(owner, ready)
    assert got["reading_to"] == {"id": wiki, "name": "Wiki"} and got["agent"]["id"] == filer
    # your filer is changed only when named; then it files the base too, and your articles still go to the wiki
    assert press(owner, ready, agent=None).json()["error"]["code"] == "setup_changed"
    done = press(owner, ready, agent=None, agent_id=filer)
    assert done.status_code == 200, done.text
    job = done.json()["job"]
    assert job["reader_vault_id"] == wiki and job["agent_id"] == filer
    assert job["sources"][-1] == {"vault_id": ready, "patterns": [ks.WHOLE], "target_vault_id": ready}
    assert done.json()["complete"], done.json()["missing"]
    moved = press(owner, ready, agent=None, agent_id=filer, move_reading=True)
    assert moved.status_code == 200, moved.text
    assert moved.json()["job"]["reader_vault_id"] == ready and moved.json()["reading_to"]["id"] == ready
    assert conn.execute("SELECT count(*) FROM reader_queue WHERE document_id = ?", (doc,)).fetchone()[0] == 1  # still queued


def test_your_agents_md_and_a_note_where_the_index_would_go_are_never_replaced(owner, conn, ready):
    write(owner, ready, "agents.md", "My own instructions.\n")
    write(owner, ready, "knowledge/index.md", "My own index.\n")
    got = status(owner, ready)
    assert "agents_md" not in items(got)
    index = next(i for i in got["missing"] if i["item"] == "index")
    assert not index["fixable"] and "knowledge/index.md" in index["text"]
    before = counts(conn)
    r = press(owner, ready)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "setup_incomplete")
    assert counts(conn) == before and config(owner, ready).get("lint_paths", []) == []
    assert owner.get(f"{UI}/vaults/{ready}/notes/knowledge/index.md").json()["body"] == "My own index.\n"
    assert "AGENTS.md" not in paths(owner, ready)


STEPS = [(agents, "create"), (agents, "put_chief_of_staff"), (store, "update_integration"), (ingest, "_save"), (ingest, "dealt_before"),
         (ks.vault_lint, "_save"), (goals, "create")]


@pytest.mark.parametrize(("module", "name"), STEPS, ids=[n for _, n in STEPS])
def test_a_failure_at_any_step_leaves_nothing_made_and_a_retry_completes(owner, conn, ready, monkeypatch, module, name):
    before, kept = counts(conn), config(owner, ready)

    def fail(*_, **__):
        raise RuntimeError(f"{name} failed")

    with monkeypatch.context() as m:
        m.setattr(module, name, fail)
        with pytest.raises(RuntimeError):
            press(owner, ready)
    assert counts(conn) == before and config(owner, ready) == kept and "AGENTS.md" not in paths(owner, ready)
    assert owner.get(f"{UI}/agents").json()["chief_of_staff_id"] is None
    done = press(owner, ready)
    assert done.status_code == 200 and done.json()["complete"], done.text


def test_agents_md_failing_after_the_write_is_said_missing_and_pressing_again_finishes(owner, conn, ready, monkeypatch):
    def fail(*_, **__):
        raise RuntimeError("the note failed")

    with monkeypatch.context() as m:
        m.setattr(notes, "_land", fail)
        with pytest.raises(RuntimeError):
            press(owner, ready)
    got = status(owner, ready)
    assert items(got) == ["agents_md"] and not got["complete"]
    before = counts(conn)
    done = press(owner, ready)
    assert done.status_code == 200 and done.json()["complete"], done.text
    assert counts(conn) == before and "AGENTS.md" in paths(owner, ready)


def test_only_the_notes_kept_in_loam_and_a_raised_clearance_asks_the_code(owner, conn, ready, monkeypatch):
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/wiki.git", notes={"Daily/x.md": "x\n"})
    wiki = connect(owner, remote, name="Wiki", tags=("wiki",))
    assert press(owner, wiki).status_code == 422
    r = press(owner, ready, clearance="private")
    assert (r.status_code, r.json()["error"]["code"]) == (400, "code_required"), r.text
    assert press(owner, ready, clearance="private", code=owner.code()).status_code == 200


def test_loam_keeps_the_index_of_the_wiki(owner, conn, ready):
    """Criterion 3's second half: a note filed in the wiki is listed in the index loam writes, at the scheduler's tick."""
    from test_vault_index import tick

    assert press(owner, ready).status_code == 200
    write(owner, ready, "knowledge/Concepts/Compost.md", "---\ntitle: Compost\ntype: concept\nsummary: Turning scraps into soil\nwritten_by: agent\n---\nScraps become soil.\n")
    tick(owner.app)  # the sync the settings' change asked for
    tick(owner.app)  # then the index
    got = owner.get(f"{UI}/vaults/{ready}/notes/knowledge/index.md")
    assert got.status_code == 200, got.text
    index = got.json()["body"]
    assert "[[Compost]]" in index and "Turning scraps into soil" in index
    job, curator = ingest._reader_job(conn, there=False), conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    assert [e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]] == []  # neither the index, AGENTS.md nor its note


@pytest.mark.parametrize("settings", [frozenset({"opencode"})], indirect=True)
def test_on_an_openrouter_key_the_curator_runs_where_the_assistant_does(owner, app, conn, orchestrator, monkeypatch):
    """Not Claude Code's defaults: the new curator takes the assistant's runtime, provider and model."""
    from fake_openrouter import KEY, OpenRouter
    from loam import secrets

    monkeypatch.setenv(secrets.OPENROUTER_KEY, KEY)
    app.state.integrations.transport = OpenRouter().transport
    done = press(owner, start(owner))
    assert done.status_code == 200, done.text
    names = {a["name"]: a for a in owner.get(f"{UI}/agents").json()["agents"]}
    picked = ("opencode", "openrouter", names[agent_setup.ASSISTANT]["model"])
    assert (names[agent_setup.ASSISTANT]["runtime"], names[agent_setup.ASSISTANT]["provider"]) == picked[:2] and picked[2]
    assert (names["Curator"]["runtime"], names["Curator"]["provider"], names["Curator"]["model"]) == picked
    assert names["Curator"]["max_cost_usd"] == agent_setup.ASSISTANT_COST  # the assistant's cap, said on the summary


def test_a_rename_that_rewrites_links_in_notes_from_before_files_none_of_them(owner, conn, ready):
    """Review of #93: loam rewrites the links to a renamed note in the notes that have them; that's not new material."""
    write(owner, ready, "Ideas/A.md", "An idea.\n")
    write(owner, ready, "Ideas/B.md", "See [[Ideas/A]] and [[A]].\n")
    assert press(owner, ready).status_code == 200
    moved = owner.patch(f"{UI}/vaults/{ready}/notes/Ideas/A.md", json={"rename": "Archive/A2.md"})
    assert moved.status_code == 200, moved.text
    b = owner.get(f"{UI}/vaults/{ready}/notes/Ideas/B.md").json()["body"]
    assert "A2" in b  # loam rewrote it
    job, curator = ingest._reader_job(conn, there=False), conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    assert [e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]] == []
    # the rename's commit is still yours, not an agent's
    changes = owner.get(f"{UI}/vaults/{ready}/changes").json()["changes"]
    assert changes[0]["agent"] is None


def test_a_note_written_after_stays_a_source_through_a_rename_and_back(owner, conn, ready):
    """The relinks' chain may go round (A renamed and back): a note you wrote after the press is still filed once."""
    assert press(owner, ready).status_code == 200
    write(owner, ready, "Ideas/A.md", "An idea.\n")
    write(owner, ready, "Ideas/B.md", "See [[Ideas/A]].\n")
    for there, back in (("Ideas/A.md", "Archive/A2.md"), ("Archive/A2.md", "Ideas/A.md")):
        assert owner.patch(f"{UI}/vaults/{ready}/notes/{there}", json={"rename": back}).status_code == 200
    job, curator = ingest._reader_job(conn, there=False), conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    assert sorted(e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]) == ["Ideas/A.md", "Ideas/B.md"]


def test_a_note_from_before_the_curator_added_to_stays_dealt_with_when_renamed(owner, app, conn, ready):
    """Review of #93: the curator's addition is by path, the note from before by its blob: renamed, both still hold."""
    from test_mcp import bearer, run_as

    assert press(owner, ready).status_code == 200
    curator = conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    orch = bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])
    agent = bearer(app, owner.post(f"{UI}/agents/{curator['id']}/tokens").json()["token"])
    agent.id = curator["id"]
    run = run_as(app, owner, orch, agent)
    added = run.patch(f"/api/v1/vaults/{ready}/notes/{MINE}", json={"append": "\n\n### Related to\n- [[Garden]]\n"})
    assert added.status_code == 200, added.text
    job = ingest._reader_job(conn, there=False)
    assert [e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]] == []
    assert owner.patch(f"{UI}/vaults/{ready}/notes/{MINE}", json={"rename": "Archive/Garden.md"}).status_code == 200
    assert [e["path"] for _, _, e in ingest.pending(conn, curator, job)[0]] == []


def test_your_agents_md_in_any_case_is_kept_and_none_is_added(owner, conn, ready):
    write(owner, ready, "agents.md", "My own instructions.\n")
    done = press(owner, ready)
    assert done.status_code == 200 and done.json()["complete"], done.text
    assert "AGENTS.md" not in paths(owner, ready) and owner.get(f"{UI}/vaults/{ready}/notes/agents.md").json()["body"] == "My own instructions.\n"


def test_a_filing_task_whose_ceiling_is_below_the_base_is_said_and_never_passed_over(owner, conn, ready, monkeypatch):
    """Review of #93: your articles go elsewhere, and the filing task's ceiling lets it read them but not the base."""
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/wiki.git", notes={"Daily/x.md": "x\n"})
    wiki = connect(owner, remote, name="Wiki", tags=("wiki",), lint_paths=["Knowledge/"])
    filer = owner.post(f"{UI}/agents", json={"name": "Filer", "scopes": ["write", "reading"], "vault_grants": [{"vault_id": wiki, "level": "write"}],
                                            "clearance": "private", "code": owner.code()}).json()["id"]
    assert owner.post(f"{UI}/ingest/jobs", json={"name": "reading", "agent_id": filer, "reader_vault_id": wiki,
                                                 "sources": [{"vault_id": wiki, "patterns": ["Daily/**"], "target_vault_id": wiki}]}).status_code == 201
    assert press(owner, ready, agent=None, agent_id=filer).json()["complete"]
    conn.execute("UPDATE goal SET ceiling = 1 WHERE title = ? AND created_by_id = 0", (ks.FILING_TITLE,))  # restricted
    conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'private') WHERE id = ?", (ready,))
    conn.commit()
    got = status(owner, ready)
    ceiling = next(i for i in got["missing"] if i["item"] == "ceiling")
    assert not ceiling["fixable"] and "ceiling below private" in ceiling["text"]
    before = counts(conn)
    r = press(owner, ready, agent=None, agent_id=filer, assistant=None)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "setup_incomplete") and "ceiling below private" in r.text
    assert counts(conn) == before
