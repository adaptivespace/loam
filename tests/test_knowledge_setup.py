"""Add to knowledge's setup (loam.knowledge_setup): what's in place for an article to be filed, each missing thing in
plain words, and the one call that sets up only what's missing, all or nothing. Every note and name is made up."""

import pytest

from conftest import TIMEZONE
from fake_vault import VaultRemote
from test_ingest import API, R, UI, WORK, add, article, conn, job, orchestrator, reader_curator, remote, setup, work  # noqa: F401 (fixtures)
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
    made = owner.post(f"{UI}/agents", json={"name": "lena", "scopes": ["write"]})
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
    """An existing job whose agent lost Reading and has no tasks: the setup adds Reading, the tasks and the lint, keeps
    the lint paths it has, and the body's agent is not used, as the job has a live one."""
    job(owner, work, reader_vault_id=work)
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"scopes": ["write"]}).status_code == 200
    got = owner.get(SETUP).json()
    assert items(got) == ["reading", "filing_task", "lint_job", "lint_task", "chief_of_staff"] and got["available"] is False
    assert "curator can't read your Reader library." in [i["text"] for i in got["missing"]]
    done = owner.post(SETUP, json={"agent": {"name": "another"}, "folder": "elsewhere/", "chief_of_staff_id": chief})
    assert done.status_code == 200, done.text
    assert done.json()["missing"] == [] and done.json()["agent"]["id"] == reader_curator.id
    agent = owner.get(f"{UI}/agents/{reader_curator.id}").json()
    assert set(agent["scopes"]) == {"write", "reading"} and agent["vault_grants"] == [{"vault_id": work, "level": "write"}]
    assert owner.get(f"{UI}/integrations/{work}").json()["config"]["lint_paths"] == ["Knowledge/"]  # kept
    assert "another" not in [a["name"] for a in owner.get(f"{UI}/agents").json()["agents"]]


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
