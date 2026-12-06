"""A run writes only to vaults at its level or above (loam.notes.check_level, ADR 0066): an agent or run that has
read data above `standard` (such a vault or account, a GitHub repository that isn't public, all goals, or a run raised
since) is refused `403 level` on every write to a `standard` vault, through the API and MCP, before anything is written,
and the refusal is in the vault's log with its run. Its writes to a vault at its level or above, an agent's at
`standard` and yours are unchanged. A vault's remote is a bare repository on disk (tests/fake_vault.py); GitHub's API is
tests/fake_github_api.py."""

import json

import pytest

from fake_vault import VaultRemote
from test_gateway import account as channel, fake  # noqa: F401  (fixture)
from test_github_read import account, hub, read  # noqa: F401  (fixtures)
from test_integrations import INT
from test_mcp import orchestrator, run_as  # noqa: F401  (fixture)
from test_notes import API, LOG, RESULTING, UI, commits, conn, connect, make, note, remote, setup  # noqa: F401  (fixtures)
from loam import agents

NEW = "📘 Knowledge/Concepts/Copied.md"
SECRET = "The Acme merger closes on Friday.\n"
OLD = "Judging a decision by its outcome."  # in Resulting.md once


@pytest.fixture
def personal(owner, remote):
    """Personal, `private` (the default): reading it restricts an agent."""
    return connect(owner, remote)


@pytest.fixture
def work_remote(monkeypatch, remote):
    return VaultRemote(monkeypatch, url="https://github.test/work-account/notes.git", token="github_pat_11WORK0000",
                       env="TEST_WORK_TOKEN", alongside=remote)


@pytest.fixture
def work(owner, work_remote, personal):
    """A work vault made `standard`: reading it restricts nobody."""
    return connect(owner, work_remote, name="Work", tags=("work",), level="standard")


def writes(client, vault_id: int, prefix: str = API) -> dict[str, object]:
    """Every way an agent writes a note, each answered: a create, a replace, an append and an edit, by REST."""
    etag = lambda: note(client, vault_id, RESULTING, prefix).json()["etag"]  # noqa: E731  (read again: an edit that landed moves it)
    return {"create": client.put(f"{prefix}/vaults/{vault_id}/notes/{NEW}", json={"body": SECRET}),
            "append": client.patch(f"{prefix}/vaults/{vault_id}/notes/{LOG}", json={"append": SECRET}),
            "edit": client.patch(f"{prefix}/vaults/{vault_id}/notes/{RESULTING}", json={"edits": [{"old": OLD, "new": SECRET}], "etag": etag()}),
            "replace": client.put(f"{prefix}/vaults/{vault_id}/notes/{RESULTING}", json={"body": SECRET, "etag": etag()})}


def tools(client, vault_id: int) -> dict[str, tuple[bool, dict]]:
    """The same through MCP: write_note (a create and a replace), append_note and edit_note."""
    etag = client.tool("get_note", vault_id=vault_id, path=RESULTING)[1]["etag"]
    return {"write_note": client.tool("write_note", vault_id=vault_id, path=NEW, body=SECRET),
            "append_note": client.tool("append_note", vault_id=vault_id, path=LOG, append=SECRET),
            "edit_note": client.tool("edit_note", vault_id=vault_id, path=RESULTING, etag=etag, edits=[{"old": OLD, "new": SECRET}]),
            "replace": client.tool("write_note", vault_id=vault_id, path=RESULTING, body=SECRET, etag=etag)}


def refused_everywhere(client, vault_id: int, remote, conn, why: str) -> None:
    """Every write, REST and MCP, is `403 level` naming why, and nothing of it landed: no commit, the notes as they
    were, no audit row; the refusals are one row of the vault's log (its own token: no run), the first, counting the rest."""
    before, text = commits(remote), remote.read(RESULTING)
    for how, r in writes(client, vault_id).items():
        assert r.status_code == 403 and r.json()["error"]["code"] == "level", (how, r.text)
        message = r.json()["error"]["message"]
        assert why in message and "so it writes only to restricted destinations or above" in message and "Nothing was written" in message, (how, message)
    for how, (failed, err) in tools(client, vault_id).items():
        assert failed and err["error"]["code"] == "level", (how, err)
    assert commits(remote) == before and remote.read(RESULTING) == text and SECRET not in remote.read(LOG)
    assert NEW not in remote.log("--name-only", "--format=")
    assert conn.execute("SELECT count(*) FROM note_log WHERE vault_id = ?", (vault_id,)).fetchone()[0] == 0
    logged = conn.execute("SELECT details_json FROM integration_log WHERE integration_id = ? AND outcome = 'warning'"
                          " AND json_extract(details_json, '$.code') = 'level'", (vault_id,)).fetchall()
    assert [json.loads(r[0]) for r in logged] == [{"remote_key": NEW, "run_id": None, "code": "level", "repeats": 7}]


def lands(client, vault_id: int, remote) -> None:
    before = commits(remote)
    for how, r in writes(client, vault_id).items():
        assert r.status_code in (200, 201), (how, r.text)
    assert commits(remote) == before + 4 and SECRET in remote.read(LOG)


# --- the rule ----------------------------------------------------------------------------------------------------------


def test_reading_a_restricted_vault_keeps_its_writes_to_vaults_above_standard(owner, conn, remote, work_remote, personal, work, make):
    curator = make("curator", {personal: "write", work: "write"})
    assert agents.restricted(conn, curator.id) == ["Personal, a restricted vault"]
    refused_everywhere(curator, work, work_remote, conn, "curator read Personal, a restricted vault")
    lands(curator, personal, remote)  # a restricted vault: allowed, by REST
    failed, _ = curator.tool("write_note", vault_id=personal, path="📘 Knowledge/Concepts/Via MCP.md", body=SECRET)
    assert not failed  # and by MCP
    entry = next(e for e in owner.get(f"{INT}/{work}/log").json()["log"] if e["outcome"] == "warning")  # the first refusal, counting 7 more
    assert entry["message"] == f"work-account/notes (main): refused a write to {NEW} (the vault is below the run's level) by curator"
    assert entry["details"] == {"remote_key": NEW, "run_id": None, "code": "level", "repeats": 7}


def test_the_rule_is_said_first_before_anything_of_the_note_is_read(conn, work_remote, personal, work, make):
    """Fail fast: a write above the vault answers `403 level` before the checks that read the note (a stale etag, an edit
    whose text isn't there, a note that isn't there), so the agent learns the rule, not a fix that would only lead to it."""
    curator = make("curator", {personal: "read", work: "write"})
    stale = "0" * 40
    for r in (curator.put(f"{API}/vaults/{work}/notes/{RESULTING}", json={"body": SECRET, "etag": stale}),
              curator.patch(f"{API}/vaults/{work}/notes/{RESULTING}", json={"edits": [{"old": "Not in it", "new": SECRET}], "etag": stale}),
              curator.patch(f"{API}/vaults/{work}/notes/Nowhere.md", json={"append": SECRET})):
        assert r.status_code == 403 and r.json()["error"]["code"] == "level", r.text


def test_an_agent_that_reads_nothing_private_writes_as_before_and_so_do_you(owner, conn, remote, work_remote, personal, work, make):
    writer = make("writer", {work: "write"})
    assert agents.restricted(conn, writer.id) == []
    lands(writer, work, work_remote)
    assert not writer.tool("append_note", vault_id=work, path=LOG, append="by MCP\n")[0]
    before = commits(work_remote)
    assert owner.put(f"{UI}/vaults/{work}/notes/Yours.md", json={"body": SECRET}).status_code == 201
    assert owner.patch(f"{UI}/vaults/{work}/notes/{LOG}", json={"append": SECRET}).status_code == 200
    assert commits(work_remote) == before + 2  # you're never restricted


def test_all_goals_restrict_its_writes_too(conn, work_remote, work, make):
    persona = make("persona", {work: "write"}, "read", "write")
    refused_everywhere(persona, work, work_remote, conn, "persona read all goals")


def test_a_private_account_restricts_its_writes(owner, conn, work_remote, work, make, fake):  # noqa: F811
    mail = channel(owner, "owner@private", "yours")
    assistant = make("assistant", {work: "write"})
    assert owner.patch(f"/ui/api/agents/{assistant.id}", json={"grants": [{"account_id": mail["id"], "level": "read"}]}).status_code == 200
    refused_everywhere(assistant, work, work_remote, conn, "assistant read owner@private, a restricted account")


def test_a_github_repository_that_isnt_public_restricts_its_writes(owner, conn, work_remote, work, make, account, hub):  # noqa: F811
    reviewer = make("reviewer", {work: "write"})
    assert owner.patch(f"/ui/api/agents/{reviewer.id}", json={"github_grants": read(account, "infra")}).status_code == 200
    refused_everywhere(reviewer, work, work_remote, conn, "reviewer read example-org/infra, a restricted repository")
    assert owner.patch(f"/ui/api/agents/{reviewer.id}", json={"github_grants": read(account, "site")}).status_code == 200  # public
    lands(reviewer, work, work_remote)


# --- a run, and what changes while it's under way ----------------------------------------------------------------------


def test_a_run_that_read_private_data_is_refused_and_the_log_names_the_run(app, owner, orchestrator, conn, work_remote, work, make):  # noqa: F811
    writer = make("writer", {work: "write"})
    run = run_as(app, owner, orchestrator, writer)
    assert run.put(f"{API}/vaults/{work}/notes/Before.md", json={"body": "Nothing private yet.\n"}).status_code == 201
    agents.taint(conn, run.run_id, 1, "a restricted comment")  # a restricted memory, comment or inbox item handed to it
    r = run.patch(f"{API}/vaults/{work}/notes/{LOG}", json={"append": SECRET})
    assert r.status_code == 403 and "writer read a restricted comment, so it writes only to restricted" in r.json()["error"]["message"]
    assert SECRET not in work_remote.read(LOG)
    logged = lambda: [json.loads(r[0]) for r in conn.execute(  # noqa: E731
        "SELECT details_json FROM integration_log WHERE integration_id = ? AND outcome = 'warning' ORDER BY id", (work,))]
    assert logged() == [{"remote_key": LOG, "run_id": run.run_id, "code": "level"}]
    for _ in range(300):  # a run retrying: one row for it, counting, never the vault's 200 rows of history pushed out
        assert run.put(f"{API}/vaults/{work}/notes/Again.md", json={"body": SECRET}).status_code == 403
    assert logged() == [{"remote_key": LOG, "run_id": run.run_id, "code": "level", "repeats": 300}]
    assert conn.execute("SELECT count(*) FROM integration_log WHERE integration_id = ? AND outcome = 'ok'", (work,)).fetchone()[0] > 0
    assert writer.put(f"{API}/vaults/{work}/notes/Own.md", json={"body": SECRET}).status_code == 403  # its own token, while that run runs
    assert logged()[1] == {"remote_key": "Own.md", "run_id": None, "code": "level"}  # a row of its own: no run


def test_a_restricted_run_writes_its_restricted_vault_and_a_private_one_doesnt(app, owner, orchestrator, conn, remote, personal, make):  # noqa: F811
    """ADR 0066: the vault's level against the run's, not yes/no: at `restricted` it writes Personal (restricted), and once
    it read something private, nothing below private, Personal included."""
    curator = make("curator", {personal: "write"})
    run = run_as(app, owner, orchestrator, curator)
    assert run.put(f"{API}/vaults/{personal}/notes/Same.md", json={"body": "At its level.\n"}).status_code == 201
    agents.taint(conn, run.run_id, 2, "a private note")
    r = run.put(f"{API}/vaults/{personal}/notes/Below.md", json={"body": SECRET})
    assert r.status_code == 403 and r.json()["error"]["code"] == "level"
    assert r.json()["error"]["message"] == ("curator read a private note, so it writes only to private destinations, and Personal is restricted."
                                            " Nothing was written")


def test_a_vault_made_standard_during_a_run_takes_none_of_what_the_run_read(app, owner, orchestrator, conn, remote, personal, make):  # noqa: F811
    curator = make("curator", {personal: "write"})
    run = run_as(app, owner, orchestrator, curator)
    assert run.get(f"{API}/vaults/{personal}/notes").status_code == 200  # it read Personal while it was restricted
    config = owner.get(f"{INT}/{personal}").json()["config"]
    assert owner.patch(f"{INT}/{personal}", json={"code": owner.code(), "config": config | {"level": "standard"}}).status_code == 200
    assert agents.restricted(conn, curator.id) == []  # its definition reads nothing private now
    before = commits(remote)
    r = run.patch(f"{API}/vaults/{personal}/notes/{LOG}", json={"append": SECRET})
    assert r.status_code == 403 and r.json()["error"]["code"] == "level"  # the run's level is what it read: never lowered
    assert commits(remote) == before


def test_the_vault_is_asked_again_at_the_commit(app, owner, conn, remote, personal, make, monkeypatch):
    """A vault made `standard` after the route's check, while the write waits for the vault's lock: refused at the commit,
    and nothing lands."""
    from loam import notes
    curator = make("curator", {personal: "write"}, "read", "write")  # all goals: restricted whatever Personal's level
    lint = notes._lint

    def flip(*args):
        row = conn.execute("SELECT config_json FROM integration WHERE id = ?", (personal,)).fetchone()
        with conn:
            conn.execute("UPDATE integration SET config_json = ? WHERE id = ?", (json.dumps(json.loads(row[0]) | {"level": "standard"}), personal))
        return lint(*args)

    monkeypatch.setattr(notes, "_lint", flip)
    before = commits(remote)
    r = curator.put(f"{API}/vaults/{personal}/notes/{NEW}", json={"body": SECRET})
    assert r.status_code == 403 and r.json()["error"]["code"] == "level"
    assert commits(remote) == before and NEW not in remote.log("--name-only", "--format=")


def test_a_vault_deleted_while_the_write_waits_is_404_and_nothing_lands(app, owner, conn, remote, personal, make, monkeypatch):
    """Deleted after the route's check, before the commit: `404`, never a crash, and no commit."""
    from loam import notes
    from loam.integrations import store
    curator = make("curator", {personal: "write"}, "read", "write")  # restricted: the check reaches the vault's row
    lint = notes._lint

    def gone(*args):
        found = lint(*args)
        store.delete_integration(conn, personal)
        return found

    monkeypatch.setattr(notes, "_lint", gone)
    before = commits(remote)
    r = curator.put(f"{API}/vaults/{personal}/notes/{NEW}", json={"body": SECRET})
    assert r.status_code == 404 and r.json()["error"]["message"] == "No such vault", r.text  # the check's own, not the writer's after it
    assert commits(remote) == before
