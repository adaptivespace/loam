"""Add to knowledge's setup (loam.knowledge_setup): what's in place for an article to be filed, each missing thing in
plain words, and the one call that sets up only what's missing, all or nothing. Every note and name is made up."""

import hashlib
import json
import re

import pytest

from conftest import TIMEZONE
from fake_vault import VaultRemote
from test_ingest import API, R, UI, WORK, add, article, conn, home_vault, job, orchestrator, reader_curator, remote, setup, work  # noqa: F401 (fixtures)
from test_mcp import run_as
from test_notes import connect
from test_skills import imported
from loam import knowledge_setup as ks

SETUP = f"{UI}/reading/knowledge/setup"


@pytest.fixture
def bare(owner, monkeypatch):
    """A vault with no folder for the curator's notes (no lint paths)."""
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/notes.git", notes=WORK)
    return connect(owner, remote, name="Notes", tags=("notes",), hidden_paths=["Private/"])


@pytest.fixture
def chief(owner) -> int:
    made = owner.post(f"{UI}/agents", json={"name": "chief", "scopes": ["write"]})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def items(answer: dict) -> list[str]:
    return [i["item"] for i in answer["missing"]]


def full(vault_id: int, **more) -> dict:
    return {"vault_id": vault_id, "sources": [{"vault_id": vault_id, "patterns": ["Daily/**"]}],
            "agent": {"name": "curator", "soul_md": "You file notes. Report to {{chief_of_staff}}."}} | more


def tasks(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT title, notes_md, recur_freq, recur_days, start_time, assignee_id FROM goal WHERE deleted_at IS NULL ORDER BY title")]


def counts(conn) -> tuple:
    return tuple(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("agent", "agent_version", "ingest_job", "lint_job", "goal", "pickup"))


def test_with_no_agent_nothing_is_offered_and_the_status_says_what_is_missing(owner, conn, bare):
    doc = article(conn, owner)
    knowledge = owner.get(f"{R}/documents/{doc}/knowledge").json()
    assert (knowledge["available"], knowledge["agents_exist"], knowledge["setup_complete"]) == (False, False, False)
    got = owner.get(SETUP).json()
    assert items(got) == ["job", "chief_of_staff"] and got["available"] is False and got["job"] is None
    assert all(i["text"].endswith(".") and i["fixable"] for i in got["missing"])


def test_one_call_sets_it_all_up_queues_the_article_and_a_retry_changes_nothing(owner, conn, bare, chief):
    doc = article(conn, owner)
    body = full(bare, chief_of_staff_id=chief, document_id=doc, reason="For the pricing work")
    done = owner.post(SETUP, json=body)
    assert done.status_code == 200, done.text
    got = done.json()
    assert got["complete"] and got["available"] and got["missing"] == [] and got["knowledge"]["state"] == "waiting"
    curator = owner.get(f"{UI}/agents/{got['agent']['id']}").json()
    # The narrowest that works: its own tasks, its reports, your library; write on the one vault; a new agent's clearance.
    assert (set(curator["scopes"]), curator["vault_grants"], curator["clearance"]) == ({"assigned", "write", "reading"}, [{"vault_id": bare, "level": "write"}], "restricted")
    assert owner.get(f"{UI}/integrations/{bare}").json()["config"]["lint_paths"] == [ks.FOLDER]
    assert (got["job"]["name"], got["job"]["agent_id"], got["job"]["reader_vault_id"]) == (ks.JOB_NAME, curator["id"], bare)
    assert [(j["vault_id"], j["agent_id"], j["cap"]) for j in owner.get(f"{UI}/lint/jobs").json()["jobs"]] == [(bare, curator["id"], 20)]
    assert tasks(conn) == [(ks.FILING_TITLE, f"Job: {ks.JOB_NAME}", "daily", None, "21:00", curator["id"]),
                           (ks.LINT_TITLE, f"Lint: vault {bare}", "weekly", "sun", "20:00", curator["id"])]
    assert conn.execute("SELECT chief_of_staff_id FROM owner").fetchone()[0] == chief
    knowledge = owner.get(f"{R}/documents/{doc}/knowledge").json()
    assert (knowledge["available"], knowledge["setup_complete"], knowledge["reason"]) == (True, True, "For the pricing work")
    before = counts(conn)
    again = owner.post(SETUP, json=body)
    assert again.status_code == 200 and counts(conn) == before and again.json()["missing"] == []


def test_a_partial_setup_fixes_only_whats_missing_and_widens_nothing_else(owner, conn, work, reader_curator, chief):
    """An existing job whose agent lost Reading and has no tasks: the setup adds Reading, the tasks and the lint, and
    keeps the lint paths it has, once you name that agent; naming another, or changing it unnamed, changes nothing."""
    job(owner, work, reader_vault_id=work)
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"scopes": ["write"]}).status_code == 200
    got = owner.get(SETUP).json()
    assert items(got) == ["reading", "filing_task", "lint_job", "lint_task", "chief_of_staff"] and got["available"] is False
    assert got["lint_job"] is None and "curator can't read your Reader library." in [i["text"] for i in got["missing"]]
    before = counts(conn)
    for body in ({"agent": {"name": "another"}}, {"agent_id": chief}, {}):  # another agent, or the job's own changed unnamed
        changed = owner.post(SETUP, json=body | {"chief_of_staff_id": chief})
        assert changed.status_code == 409 and changed.json()["error"]["code"] == "setup_changed", changed.text
        assert changed.json()["status"]["agent"]["id"] == reader_curator.id
    assert counts(conn) == before and "reading" not in owner.get(f"{UI}/agents/{reader_curator.id}").json()["scopes"]
    done = owner.post(SETUP, json={"agent_id": reader_curator.id, "folder": "elsewhere/", "chief_of_staff_id": chief})
    assert done.status_code == 200, done.text
    assert done.json()["missing"] == [] and done.json()["agent"]["id"] == reader_curator.id
    assert (done.json()["lint_job"]["agent_id"], done.json()["lint_job"]["vault_id"]) == (reader_curator.id, work)
    agent = owner.get(f"{UI}/agents/{reader_curator.id}").json()
    assert set(agent["scopes"]) == {"write", "reading"} and agent["vault_grants"] == [{"vault_id": work, "level": "write"}]
    assert owner.get(f"{UI}/integrations/{work}").json()["config"]["lint_paths"] == ["Knowledge/"]  # kept
    assert "another" not in [a["name"] for a in owner.get(f"{UI}/agents").json()["agents"]]


def test_a_clearance_is_changed_only_on_the_agent_you_name(owner, conn, work, reader_curator, chief):
    """The job's agent raised by a body that named a new one (or none) would raise an agent you didn't pick: refused
    before the code is asked, and the clearance stays."""
    job(owner, work, reader_vault_id=work)
    for body in ({"agent": {"name": "fresh"}}, {}):
        r = owner.post(SETUP, json=body | {"clearance": "private", "code": owner.code(), "chief_of_staff_id": chief})
        assert r.status_code == 409 and r.json()["error"]["code"] == "setup_changed", r.text
    assert owner.get(f"{UI}/agents/{reader_curator.id}").json()["clearance"] == "restricted"
    done = owner.post(SETUP, json={"agent_id": reader_curator.id, "clearance": "private", "code": owner.code(), "chief_of_staff_id": chief})
    assert done.status_code == 200, done.text
    assert owner.get(f"{UI}/agents/{reader_curator.id}").json()["clearance"] == "private"


def test_an_agents_task_never_counts_nor_one_whose_ceiling_holds_the_articles(owner, conn, work, reader_curator, chief):
    """A task an agent made could pass for yours and keep the setup from making it: only yours count. A task whose
    ceiling is below what the filing reads holds every article: an item the setup can't fix (the ceiling takes the code)."""
    job(owner, work, reader_vault_id=work)
    assert owner.post(SETUP, json={"chief_of_staff_id": chief}).status_code == 200
    conn.execute("UPDATE goal SET created_by_id = ? WHERE title = ?", (chief, ks.FILING_TITLE))
    conn.commit()
    got = owner.get(SETUP).json()
    assert items(got) == ["filing_task"] and got["available"] is False
    assert owner.post(SETUP, json={}).status_code == 200  # yours, beside the agent's
    assert conn.execute("SELECT count(*) FROM goal WHERE title = ? AND created_by_id = 0", (ks.FILING_TITLE,)).fetchone()[0] == 1
    conn.execute("UPDATE goal SET ceiling = 0 WHERE title = ? AND created_by_id = 0", (ks.FILING_TITLE,))  # standard, below your reading
    conn.commit()
    got = owner.get(SETUP).json()
    assert items(got) == ["ceiling"] and got["available"] is False and got["missing"][0]["fixable"] is False
    assert "ceiling below restricted" in got["missing"][0]["text"]
    before = counts(conn)
    refused = owner.post(SETUP, json={})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "setup_incomplete" and counts(conn) == before


def test_a_vault_lint_another_agent_runs_is_left_as_it_is(owner, conn, work, reader_curator, chief):
    linter = owner.post(f"{UI}/agents", json={"name": "linter", "scopes": ["write"], "vault_grants": [{"vault_id": work, "level": "write"}]})
    assert linter.status_code == 201, linter.text
    assert owner.post(f"{UI}/lint/jobs", json={"vault_id": work, "agent_id": linter.json()["id"]}).status_code == 201
    job(owner, work, reader_vault_id=work)
    assert items(owner.get(SETUP).json()) == ["filing_task", "chief_of_staff"]  # no lint item: it's linter's
    done = owner.post(SETUP, json={"chief_of_staff_id": chief})
    assert done.status_code == 200 and done.json()["missing"] == [] and done.json()["lint_job"]["agent_id"] == linter.json()["id"]
    assert [t[0] for t in tasks(conn)] == [ks.FILING_TITLE]  # no lint task made, for anyone


def test_available_needs_an_open_task_that_names_the_job(owner, conn, work, reader_curator, chief):
    job(owner, work, reader_vault_id=work)  # named daily
    assert owner.post(SETUP, json={"chief_of_staff_id": chief}).status_code == 200
    assert conn.execute("SELECT notes_md FROM goal WHERE title = ?", (ks.FILING_TITLE,)).fetchone()[0] == "Job: daily"
    assert owner.get(SETUP).json()["available"] is True
    conn.execute("UPDATE goal SET notes_md = 'Job: another-job' WHERE title = ?", (ks.FILING_TITLE,))
    conn.commit()
    assert "filing_task" in items(owner.get(SETUP).json()) and owner.get(SETUP).json()["available"] is False
    conn.execute("UPDATE goal SET notes_md = ?, recur_until = '2020-01-01' WHERE title = ?", ("Job: daily", ks.FILING_TITLE))
    conn.commit()
    assert owner.get(SETUP).json()["available"] is False  # a series that ended
    conn.execute("UPDATE goal SET recur_until = NULL WHERE title = ?", (ks.FILING_TITLE,))
    conn.commit()
    assert owner.get(SETUP).json()["available"] is True
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"state": "paused"}).status_code == 200
    paused = owner.get(SETUP).json()
    assert paused["available"] is False and {"item": "paused", "text": "curator is paused, so it never runs: resume it in Settings → Agents.", "fixable": False} in paused["missing"]


def test_a_whole_setup_that_ends_held_is_rolled_back(owner, conn, monkeypatch, chief):
    """Everything made, then the check finds your reading (restricted) can't be filed in a standard vault: nothing kept,
    no agent, no folder, no job, no lint job, no task, the vault's settings as they were."""
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/open.git", notes=WORK)
    open_vault = connect(owner, remote, name="Open", tags=("open",), level="standard")
    config = owner.get(f"{UI}/integrations/{open_vault}").json()["config"]
    before = counts(conn)
    refused = owner.post(SETUP, json=full(open_vault, chief_of_staff_id=chief))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "setup_incomplete", refused.text
    assert [i["item"] for i in refused.json()["missing"]] == ["held"]
    assert counts(conn) == before and owner.get(f"{UI}/integrations/{open_vault}").json()["config"] == config
    assert conn.execute("SELECT chief_of_staff_id FROM owner").fetchone()[0] is None


def test_a_folder_that_would_change_a_guarded_setting_is_left_to_settings(owner, conn, bare, chief):
    """A vault saved before levels has none (read as private): writing its folder would save the default level with it,
    a change that takes the code. The setup leaves it to Settings → Sources, and changes nothing."""
    config = json.loads(conn.execute("SELECT config_json FROM integration WHERE id = ?", (bare,)).fetchone()[0])
    del config["level"]
    conn.execute("UPDATE integration SET config_json = ? WHERE id = ?", (json.dumps(config), bare))
    conn.commit()
    before = counts(conn)
    refused = owner.post(SETUP, json=full(bare, clearance="private", code=owner.code(), chief_of_staff_id=chief))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "setup_incomplete", refused.text
    assert refused.json()["error"]["message"].startswith("Set Notes's folder for the curator's notes in Settings → Sources") and counts(conn) == before
    assert json.loads(conn.execute("SELECT config_json FROM integration WHERE id = ?", (bare,)).fetchone()[0]) == config


def private(owner, vault_id: int) -> None:
    config = owner.get(f"{UI}/integrations/{vault_id}").json()["config"]
    assert owner.patch(f"{UI}/integrations/{vault_id}", json={"code": owner.code(), "config": config | {"level": "private"}}).status_code == 200


def test_a_source_vault_above_the_curators_clearance_is_named_and_raised_only_when_you_ask(owner, conn, monkeypatch, remote, work, reader_curator, chief):
    """Home's notes are a source; Home is made private later, above the curator's clearance (restricted): its notes
    would wait on every run, so the status names it and the level it needs. Articles still come (`available`). The setup
    never raises the clearance on its own: without the raise it refuses and writes nothing; with it (and the code), it's gone."""
    home, _ = home_vault(owner, monkeypatch, remote, {"Inputs/Soil.md": "# Soil\n"})
    grants = [{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "read"}]
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"vault_grants": grants}).status_code == 200
    job(owner, work, reader_vault_id=work, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": work},
                                                    {"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}])
    assert owner.post(SETUP, json={"chief_of_staff_id": chief}).status_code == 200
    private(owner, home)
    got = owner.get(SETUP).json()
    assert got["missing"] == [{"item": "source_clearance", "fixable": True, "vault_id": home, "level": "private",
                               "text": "Notes from Home are private and curator is cleared to restricted, so they'd wait: raise its clearance"
                                       " to private (your code is asked), or take Home out of the job's sources in Settings → Agents."}]
    assert got["available"] is True and got["complete"] is False
    before = counts(conn)
    refused = owner.post(SETUP, json={"agent_id": reader_curator.id})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "setup_incomplete" and counts(conn) == before
    assert [i["item"] for i in refused.json()["missing"]] == ["source_clearance"]
    assert owner.get(f"{UI}/agents/{reader_curator.id}").json()["clearance"] == "restricted"
    raised = owner.post(SETUP, json={"agent_id": reader_curator.id, "clearance": "private", "code": owner.code()})
    assert raised.status_code == 200 and raised.json()["complete"] is True, raised.text
    assert owner.get(f"{UI}/agents/{reader_curator.id}").json()["clearance"] == "private"


def test_a_new_setup_with_a_source_above_the_new_curators_clearance_refuses_unless_left_out(owner, conn, monkeypatch, bare, chief):
    remote = VaultRemote(monkeypatch, url="https://github.test/owner/diary.git", env="TEST_DIARY_TOKEN", notes={"Days/One.md": "# One\n"})
    diary = connect(owner, remote, name="Diary", tags=("diary",), level="private")
    body = full(bare, chief_of_staff_id=chief) | {"sources": [{"vault_id": bare, "patterns": ["Daily/**"]}, {"vault_id": diary, "patterns": ["Days/**"]}]}
    before = counts(conn)
    refused = owner.post(SETUP, json=body)
    assert refused.status_code == 409 and refused.json()["missing"] == [{
        "item": "source_clearance", "fixable": True, "vault_id": diary, "level": "private",
        "text": "Notes from Diary are private and curator is cleared to restricted, so they'd wait: raise its clearance to private"
                " (your code is asked), or leave Diary out."}]
    assert counts(conn) == before and owner.get(f"{UI}/integrations/{bare}").json()["config"]["lint_paths"] == []
    assert owner.post(SETUP, json=body | {"sources": body["sources"][:1]}).status_code == 200  # Diary left out


def test_no_agent_reaches_the_setup(owner, work, reader_curator):
    for path in (f"{API}/reading/knowledge/setup", SETUP):
        assert reader_curator.get(path).status_code in (401, 403, 404)
        assert reader_curator.post(path, json={}).status_code in (401, 403, 404)
    assert reader_curator.get(f"{API}/reading/knowledge/setup").status_code == 404  # no such route at /api/v1


def test_what_it_cant_fix_changes_nothing(owner, conn, work, reader_curator, chief):
    """All or nothing: a paused curator is yours to resume, so the setup refuses and nothing it made is kept."""
    job(owner, work, reader_vault_id=work)
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"state": "paused"}).status_code == 200
    before = counts(conn)
    refused = owner.post(SETUP, json={"chief_of_staff_id": chief})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "setup_incomplete"
    assert [i["item"] for i in refused.json()["missing"]] == ["paused"]
    assert counts(conn) == before and conn.execute("SELECT chief_of_staff_id FROM owner").fetchone()[0] is None


def test_refused_before_anything_is_written(owner, conn, bare, chief):
    before = counts(conn)
    for body, status in ((full(bare, skills=["no-such-skill"]), 422), ({"vault_id": bare, "agent": {"name": "curator"}}, 422),
                         (full(bare, agent_id=chief), 422), (full(bare) | {"agent": None}, 422), (full(bare, clearance="private"), 400)):
        r = owner.post(SETUP, json=body)
        assert r.status_code == status, (body, r.text)
    assert counts(conn) == before and owner.get(f"{UI}/integrations/{bare}").json()["config"]["lint_paths"] == []


def test_a_higher_clearance_takes_the_code_and_skills_are_given_by_name(owner, conn, bare, chief):
    skill = imported(owner, "curate-knowledge")
    done = owner.post(SETUP, json=full(bare, clearance="private", code=owner.code(), skills=["curate-knowledge"], chief_of_staff_id=chief))
    assert done.status_code == 200, done.text
    agent = owner.get(f"{UI}/agents/{done.json()['agent']['id']}").json()
    assert agent["clearance"] == "private" and agent["skills"] == [skill["id"]]
    assert owner.get(f"{UI}/skills/{skill['id']}").json()["version"] == 1  # yours is kept: never replaced by the one loam ships
    assert conn.execute("SELECT count(*) FROM destination_log WHERE fields LIKE ?", (f"%agents.{agent['id']}.clearance%",)).fetchone()[0] == 1


def test_the_tasks_start_when_their_time_next_comes(owner, conn, bare, chief, monkeypatch):
    """Set up on a Sunday at 20:30 in loam's timezone: the filing starts tonight, the lint (20:00, passed) next Sunday,
    so a task made now never starts a run the moment it's made."""
    from datetime import datetime as real
    from zoneinfo import ZoneInfo

    class Sunday(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 12, 13, 20, 30, tzinfo=ZoneInfo(TIMEZONE)).astimezone(tz)
    monkeypatch.setattr(ks, "datetime", Sunday)
    assert owner.post(SETUP, json=full(bare, chief_of_staff_id=chief)).status_code == 200
    assert dict(conn.execute("SELECT title, period_start FROM goal").fetchall()) == {ks.FILING_TITLE: "2026-12-13", ks.LINT_TITLE: "2026-12-20"}


def test_the_shipped_soul_says_the_setups_words_and_is_served(owner):
    """The tasks the setup makes are the ones the shipped soul looks for: its titles in quotes, each notes line as its
    example gives it, its skill by name, and its reports to your chief of staff."""
    text = ks.soul()
    for title, line in ((ks.FILING_TITLE, ks.FILING_NOTES), (ks.LINT_TITLE, ks.LINT_NOTES)):
        assert f'**"{title}"**' in text or f'"{title}"' in text, title
        example = re.escape(line).replace(r"\{job\}", r"[^\"]+").replace(r"\{vault_id\}", r"\d+")
        assert re.search(f'"{example}"', text), line
    assert f"**{ks.SKILL}**" in text and "{{chief_of_staff}}" in text
    assert (ks.DEFAULTS / ks.SKILL / "SKILL.md").read_text().startswith(f"---\nname: {ks.SKILL}\n")
    assert owner.get(SETUP).json()["soul"] == text


def test_the_shipped_skill_is_imported_through_the_checks_and_rolled_back_with_a_refused_setup(owner, conn, bare, chief):
    def stored() -> list:
        return conn.execute("SELECT s.name, v.version FROM skill s JOIN skill_version v ON v.skill_id = s.id").fetchall()

    refused = owner.post(SETUP, json=full(bare, skills=[ks.SKILL]) | {"agent": None})  # refused after the import, in the same write
    assert refused.status_code == 422 and stored() == []
    done = owner.post(SETUP, json=full(bare, skills=[ks.SKILL], chief_of_staff_id=chief))
    assert done.status_code == 200, done.text
    assert [tuple(r) for r in stored()] == [(ks.SKILL, 1)]
    skill = next(s for s in owner.get(f"{UI}/skills").json()["skills"] if s["name"] == ks.SKILL)
    assert skill["used_by"] == [{"id": done.json()["agent"]["id"], "name": "curator"}] and skill["file_count"] == 1
    shipped = hashlib.sha256((ks.DEFAULTS / ks.SKILL / "SKILL.md").read_bytes()).hexdigest()
    assert owner.get(f"{UI}/skills/{skill['id']}/versions/1/files/SKILL.md").json()["sha256"] == shipped
