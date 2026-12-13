import hashlib
import json
import logging
import sqlite3
from contextlib import closing
from importlib.resources import files

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, cleared
from test_skills import imported
from loam import agents, cli, db, levels
from loam.integrations import store
from loam.app import create_app

AGENTS, API = "/ui/api/agents", "/api/v1"
SOUL = "---\nname: assistant\ndescription: Plans my week\n---\nYou are Assistant. Keep the week realistic."


def bearer(app, token: str) -> TestClient:
    return TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {token}"})


def error(r) -> dict:
    return r.json()["error"]


# --- Migration: every token becomes an agent ----------------------------------------------------------------

def token(name: str) -> str:
    """A well-formed token per name, fixed so the test can store its hash before the app exists."""
    return f"loam_{name[:4].lower()}_" + (name.replace(" ", "") * 32)[:32]


def old_database(path: str) -> sqlite3.Connection:
    """A database as it was before agents (migration 12)."""
    conn = sqlite3.connect(path)
    for f in sorted(files("loam.migrations").iterdir(), key=lambda f: f.name):
        if f.name.endswith(".sql") and int(f.name[:4]) <= 12:
            conn.executescript(f"BEGIN;\n{f.read_text()}\nPRAGMA user_version={int(f.name[:4])};\nCOMMIT;")
    return conn


def test_existing_tokens_become_agents_with_the_same_names_and_scopes(settings):
    """Three tokens before agents: after startup each is an agent of the same name and scopes, version 1 with an
    empty soul, and every token still answers as before."""
    old = {"assistant": (1, 1, 1), "Capture Bot": (0, 1, 0), "briefing": (1, 0, 0)}
    with closing(old_database(settings.db_path)) as conn:
        for name, (r, w, c) in old.items():
            conn.execute("INSERT INTO api_client (name, prefix, token_hash, can_read, can_write, can_calendar, created_at, last_used_at)"
                         " VALUES (?, ?, ?, ?, ?, ?, '2026-10-01T09:00:00.000Z', '2026-10-02T09:00:00.000Z')",
                         (name, f"loam_{name[:4].lower()}_", hashlib.sha256(token(name).encode()).hexdigest(), r, w, c))
        conn.commit()

    app = create_app(settings)  # migrates at startup: no manual step
    with closing(db.connect(settings.db_path)) as conn:
        agents = {a["name"]: a for a in conn.execute("SELECT * FROM agent")}
        assert {n: (a["can_read"], a["can_write"], a["can_calendar"]) for n, a in agents.items()} == old
        assert all((a["soul_md"], a["state"], a["version"], a["created_at"]) == ("", "enabled", 1, "2026-10-01T09:00:00.000Z") for a in agents.values())
        assert conn.execute("SELECT count(*) FROM agent_version WHERE version = 1").fetchone()[0] == 3
        moved = conn.execute("SELECT a.name, t.last_used_at FROM api_token t JOIN agent a ON a.id = t.agent_id").fetchall()
        assert sorted(tuple(m) for m in moved) == sorted((n, "2026-10-02T09:00:00.000Z") for n in old)
        assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'api_client'").fetchone() is None
    for name, scopes in (("assistant", ["calendar", "read", "write"]), ("Capture Bot", ["write"])):
        assert bearer(app, token(name)).get(f"{API}/me").json() == {"id": agents[name]["id"], "principal": name, "scopes": scopes, "accounts": [], "vaults": [], "owner_addresses": {}}
    assert bearer(app, token("briefing")).post(f"{API}/goals", json={"title": "x", "horizon": "day", "date": "2026-10-21"}).status_code == 403


def test_the_migration_maps_every_stored_name_to_an_id(settings, request):
    """Names written before agents: you, a token's agent, a revoked token's name (a tombstone now), and syncs as
    "integration:<name>". Each becomes an id, and responses show the same names as before. Integration 7, the
    newest, was deleted (a log row still names it), and "Gone" no longer exists: neither id is ever handed out again."""
    with closing(old_database(settings.db_path)) as conn:
        conn.execute("INSERT INTO api_client (name, prefix, token_hash, can_read, can_write, created_at)"
                     " VALUES ('assistant', 'loam_assistant_', ?, 1, 1, 'x')", (hashlib.sha256(token("assistant").encode()).hexdigest(),))
        conn.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (4, 'ics', 'Work', 'read', 'x', 'x')")
        goal = "INSERT INTO goal (id, title, horizon, period_start, created_at, modified_at, created_by, modified_by) VALUES (?, ?, 'day', '2026-10-20', 'x', 'x', ?, ?)"
        conn.execute(goal, ("01J0000000000000000000000A", "Mine", "me", "Assistant"))  # token names matched case-insensitively
        conn.execute(goal, ("01J0000000000000000000000B", "Ghost's", "ghost", "integration:Work"))
        conn.execute(goal, ("01J0000000000000000000000C", "Synced", "me", "integration:Gone"))
        comment = "INSERT INTO comment (id, goal_id, author, body_md, created_at) VALUES (?, '01J0000000000000000000000A', ?, ?, ?)"
        conn.execute(comment, ("01J0000000000000000000000D", "assistant", "hi @ghost", "2026-10-20T09:00:00.000Z"))
        conn.execute(comment, ("01J0000000000000000000000E", "ghost", "boo", "2026-10-20T10:00:00.000Z"))
        conn.execute("INSERT INTO integration_log (integration_id, at, trigger, action, outcome, message) VALUES (4, 'x', 'write', 'write', 'ok', 'Work: create by assistant')")
        conn.execute("INSERT INTO integration_log (integration_id, at, trigger, action, outcome) VALUES (7, 'x', 'schedule', 'sync', 'ok')")  # foreign keys are off here
        conn.commit()

    owner = request.getfixturevalue("owner")  # the app starts, and migrates, only now
    with closing(db.connect(settings.db_path)) as conn:
        ids = {r["name"]: (r["id"], r["deleted_at"] is not None) for r in conn.execute("SELECT * FROM agent")}
        assert {n: deleted for n, (_, deleted) in ids.items()} == {"assistant": False, "ghost": True}
        stored = {r["title"]: (r["created_by_id"], r["modified_by_id"]) for r in conn.execute("SELECT * FROM goal")}
        assert stored == {"Mine": (0, ids["assistant"][0]), "Ghost's": (ids["ghost"][0], -4), "Synced": (0, -8)}  # Gone: above 7
        assert [tuple(r) for r in conn.execute("SELECT principal_id, message FROM integration_log")] == [(ids["assistant"][0], "Work: create")]
        new = store.create_integration(conn, kind="ics", name="New", permission="read", default_tags=[], config={}, secret_refs={"url": "X"})
        assert new["id"] == 9  # not 5, a deleted integration's 7, or Gone's 8
    shown = {g["title"]: (g["created_by"], g["modified_by"])
             for g in (owner.get(f"/ui/api/goals/01J000000000000000000000{x}").json() for x in "0A 0B 0C".split())}
    assert shown == {"Mine": ("me", "assistant"), "Ghost's": ("ghost (deleted)", "integration:Work"), "Synced": ("me", "integration (deleted)")}
    thread = owner.get("/ui/api/goals/01J0000000000000000000000A/comments").json()["comments"]
    assert [(c["author"], c["author_id"], c["body_md"]) for c in thread] == [("assistant", ids["assistant"][0], "hi @ghost"), ("ghost (deleted)", ids["ghost"][0], "boo")]
    assert owner.get("/ui/api/integrations/4/log").json()["log"][0]["message"] == "Work: create by assistant"
    assistant = bearer(request.getfixturevalue("app"), token("assistant"))
    assert assistant.patch(f"{API}/comments/01J0000000000000000000000D", json={"body_md": "edited"}).status_code == 200  # still hers
    assert assistant.patch(f"{API}/comments/01J0000000000000000000000E", json={"body_md": "edited"}).status_code == 403


def test_migration_57_drops_the_schedule_keeping_every_agent_version_and_run_and_logs_one_still_set(tmp_path, caplog, monkeypatch):
    """The Schedule goes from agents and their versions; one still set is named in the log, not a failure."""
    later = {"github_grants_json": "[]", "keep_memories": 1,  # columns added after 57: not there to write yet, their default once they are
             "clearance": "restricted",  # migration 129's: what reading all goals needs (ADR 0066)
             "provider": ""}  # migration 146's: the runtime's subscription
    monkeypatch.setattr(agents, "VERSIONED", tuple(k for k in agents.VERSIONED if k not in later))
    monkeypatch.setattr(agents, "check_clearance", lambda *args: None)  # loam's own levels are migration 128's
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c, upto=56)
        for name in ("assistant", "ben"):
            made = agents.create(c, {"name": name, "description": "", "soul_md": "", "runtime": "claude-code", "model": "",
                                     "can_read": 1, "can_write": 1, "can_calendar": 0, "builtin_tools_json": "[]"})
            agents.update(c, made["id"], {"description": "v2"})
        with db.write(c):
            c.execute("UPDATE agent SET schedule = '0 7 * * 1-5' WHERE name = 'assistant'")
            c.execute("UPDATE agent_version SET snapshot_json = json_set(snapshot_json, '$.schedule',"
                      " iif(agent_id = (SELECT id FROM agent WHERE name = 'assistant') AND version = 1, '0 7 * * 1-5', ''))")
            c.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at)"
                      " SELECT id, 1, 'schedule', 'ok', 'x', 'x' FROM agent WHERE name = 'assistant'")
        rows = {r["name"]: dict(r) for r in c.execute("SELECT * FROM agent")}
        snapshots = [(r["agent_id"], r["version"], json.loads(r["snapshot_json"])) for r in c.execute("SELECT * FROM agent_version ORDER BY agent_id, version")]
        assert len(snapshots) == 4 and all("schedule" in s for _, _, s in snapshots)

        with caplog.at_level(logging.WARNING, "loam"):
            assert db.migrate(c) >= 57
        assert caplog.messages == ["Migration 57 drops assistant's schedule (0 7 * * 1-5): assign it a recurring task instead"]
        assert {r["name"]: dict(r) for r in c.execute("SELECT * FROM agent")} == {
            name: {k: v for k, v in row.items() if k != "schedule"} | later for name, row in rows.items()}
        assert [(r["agent_id"], r["version"], json.loads(r["snapshot_json"])) for r in c.execute("SELECT * FROM agent_version ORDER BY agent_id, version")] == [
            (agent_id, version, {k: v for k, v in s.items() if k != "schedule"}) for agent_id, version, s in snapshots]
        assert [r["trigger"] for r in c.execute("SELECT trigger FROM agent_run")] == ["schedule"]


def pilot_database(path, *, copy_deleted: bool = True) -> None:
    """A database at migration 124, as the memory pack pilot left it (ADR 0064): an agent with Pre-load memory on,
    in the agent and in its version, a run whose pack was recorded, and a copy the use eval made, deleted or not."""
    with closing(db.connect(str(path))) as c, pytest.MonkeyPatch.context() as mp:
        assert db.migrate(c, upto=124) == 124
        mp.setattr(agents, "VERSIONED", tuple(k for k in agents.VERSIONED if k not in ("clearance", "provider")))  # migrations 129's and 146's
        mp.setattr(agents, "check_clearance", lambda *args: None)  # loam's own levels are migration 128's
        chief = agents.create(c, {"name": "chief", "description": "", "soul_md": "", "runtime": "claude-code", "model": "",
                                  "can_read": 1, "can_write": 0, "can_calendar": 0, "builtin_tools_json": "[]"})
        assert chief["id"] == 1
        with db.write(c):
            c.execute("UPDATE agent SET preload_memory = 1 WHERE id = 1")
            c.execute("UPDATE agent_version SET snapshot_json = json_set(snapshot_json, '$.preload_memory', 1) WHERE agent_id = 1")
            c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at, eval_copy, deleted_at)"
                      " VALUES (6, 'eval-x-a', 1, 0, 'x', 'x', 1, ?)", ("x" if copy_deleted else None,))
            run = c.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at)"
                            " VALUES (1, 1, 'chat', 'ok', 'x', 'x')").lastrowid
            c.execute("INSERT INTO run_context (run_id, outcome, body, sha256, items_json, created_at) VALUES (?, 'built', 'pack', 'h', '[]', 'x')", (run,))


def test_migration_142_drops_the_pilots_leftovers_and_a_restored_backup_from_the_pilot_works(tmp_path, settings):
    """The pilot was dropped, and 125 cleared every pack's text and turned its switch off, but kept its record
    (run_context), its switch (agent.preload_memory) and the use eval's mark (agent.eval_copy) for one release, so a
    rollback to the pilot's release still ran. 142, at the rename, drops all three, and the switch from the
    versions saved while the pilot ran. A backup from the pilot's release restores and is migrated, its agents as they were."""
    old = tmp_path / "pilot.db"
    pilot_database(old)
    with closing(db.connect(settings.db_path)) as live:
        db.migrate(live)
        cli.restore(live, str(old))
        assert {r[0] for r in live.execute("SELECT name FROM schema_migration")} >= {"0125_no_memory_pack.sql", "0142_loam.sql"}
        assert not {"preload_memory", "eval_copy"} & {r[1] for r in live.execute("PRAGMA table_info(agent)")}
        assert live.execute("SELECT 1 FROM sqlite_master WHERE name = 'run_context'").fetchone() is None
        assert [tuple(r) for r in live.execute("SELECT id, name, deleted_at FROM agent ORDER BY id")] == [(1, "chief", None), (6, "eval-x-a", "x")]
        assert all("preload_memory" not in json.loads(r[0]) for r in live.execute("SELECT snapshot_json FROM agent_version"))
        agents.update(live, 1, {"description": "v2"})
        assert [(v["version"], v["description"]) for v in agents.versions(live, 1)] == [(2, "v2"), (1, "")]


@pytest.mark.parametrize("loam_check_too", [False, True], ids=["titan-check", "loam-check-there-too"])
def test_migration_142_renames_what_the_database_keeps_under_titans_name(tmp_path, loam_check_too):
    """An article's opened_in_titan mark, the runner's two transcript marks and the runner check's skill take loam's
    name; nothing else in them changes. Where an earlier check already imported loam-check, titan-check stays as it
    is: two skills never share a name."""
    with closing(db.connect(str(tmp_path / "old.db"))) as c:
        db.migrate(c, upto=141)
        with db.write(c):
            c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (1, 'chief', 1, 0, 'x', 'x')")
            c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (1, 'reading', 'Library', 'read', 'x', 'x')")
            c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name) VALUES (1, 1, 'r', 'Library')")
            for key, data in (("a", {"opened_in_titan": "2026-12-01T10:00:00Z", "url": "https://example.org/titan"}), ("b", {"url": "u"})):
                c.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at, data_json)"
                          " VALUES (1, ?, 'article', 'T', 'h', 'x', ?)", (key, json.dumps(data)))
            run = c.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at)"
                            " VALUES (1, 1, 'chat', 'ok', 'x', 'x')").lastrowid
            said = '{"type":"text","text":"titan_omitted: \\"titan_cut\\" is what I said"}'  # the agent's words, as JSON keeps them
            c.execute("INSERT INTO run_transcript (run_id, content, created_at) VALUES (?, ?, 'x')",
                      (run, f'{said}\n{{"titan_omitted":3}}\n{{"type":"titan_cut","at":9}}\n'))
            c.execute("INSERT INTO skill (id, name, created_at) VALUES (1, 'titan-check', 'x')")
            if loam_check_too:
                c.execute("INSERT INTO skill (id, name, created_at) VALUES (2, 'loam-check', 'x')")
        db.migrate(c)
        data = {r[0]: json.loads(r[1]) for r in c.execute("SELECT remote_key, data_json FROM item")}
        assert data == {"a": {"opened_in_loam": "2026-12-01T10:00:00Z", "url": "https://example.org/titan"}, "b": {"url": "u"}}
        [content] = [r[0] for r in c.execute("SELECT content FROM run_transcript")]
        assert content == f'{said}\n{{"loam_omitted":3}}\n{{"type":"loam_cut","at":9}}\n'
        names = [tuple(r) for r in c.execute("SELECT id, name FROM skill ORDER BY id")]
        assert names == ([(1, "titan-check"), (2, "loam-check")] if loam_check_too else [(1, "loam-check")])


def test_migration_125_stops_while_a_use_eval_copy_is_live_and_changes_nothing(tmp_path):
    """A copy the eval left behind would lose the mark that kept it from changing USER.md: 125 stops, naming why, and
    runs once the copy is deleted."""
    path = tmp_path / "t.db"
    pilot_database(path, copy_deleted=False)
    with closing(db.connect(str(path))) as c:
        with pytest.raises(sqlite3.IntegrityError, match="a copy the memory use eval made is still there"):
            db.migrate(c)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 124
        assert c.execute("SELECT 1 FROM schema_migration WHERE name = '0125_no_memory_pack.sql'").fetchone() is None
        with db.write(c):
            c.execute("UPDATE agent SET deleted_at = 'x' WHERE id = 6")
        assert db.migrate(c) >= 125
        assert c.execute("SELECT 1 FROM schema_migration WHERE name = '0125_no_memory_pack.sql'").fetchone()


# --- Create and edit (owner only)---------------------------------------------------------------------------

def test_create_and_edit_an_agent(owner):
    made = owner.post(AGENTS, json={"name": "assistant", "description": "Plans my week", "soul_md": SOUL,
                                    "runtime": "claude-code", "model": "claude-opus-5-5", "scopes": ["read", "write"]})
    assert made.status_code == 201, made.text
    a = made.json()
    assert (a["name"], a["description"], a["soul_md"], a["runtime"], a["model"], a["scopes"], a["state"], a["version"]) == \
        ("assistant", "Plans my week", SOUL, "claude-code", "claude-opus-5-5", ["read", "write"], "enabled", 1)
    edited = owner.patch(f"{AGENTS}/{a['id']}", json={"runtime": "opencode", "model": "gpt-5.5", "scopes": ["read"]}).json()
    assert (edited["runtime"], edited["model"], edited["scopes"], edited["soul_md"], edited["version"]) == ("opencode", "gpt-5.5", ["read"], SOUL, 2)
    assert [x["name"] for x in owner.get(AGENTS).json()["agents"]] == ["assistant"]
    assert owner.get(f"{AGENTS}/999").status_code == 404


def test_a_new_agent_reads_only_the_goals_you_give_it_unless_asked_for_more(owner):
    """Narrow by default. Without scopes a new agent gets the narrowest it can have, the goals you give it (your
    share, at standard) to report back on, not all goals; nothing else, at the new agent's clearance, without a code.
    Asked for more, it gets that, and an agent saved before keeps what it has."""
    before = owner.post(AGENTS, json={"name": "before", "scopes": ["read", "write"]}).json()
    made = owner.post(AGENTS, json={"name": "narrow"})
    assert made.status_code == 201, made.text
    a = made.json()
    assert (a["scopes"], a["grants"], a["vault_grants"], a["github_grants"], a["clearance"]) == (["assigned", "write"], [], [], [], levels.NEW_AGENT)
    assert owner.get(f"{AGENTS}/{before['id']}").json()["scopes"] == ["read", "write"]
    assert owner.patch(f"{AGENTS}/{a['id']}", json={"description": "Plans"}).json()["scopes"] == ["assigned", "write"]  # a change keeps them


@pytest.mark.parametrize("body", [
    {"name": "assistant", "scopes": []},
    {"name": "assistant", "scopes": ["admin"]},
    {"name": "assistant", "scopes": ["read", "calendar"]},  # calendar needs write
    {"name": "  ", "scopes": ["read"]},
    {"name": "x" * 41, "scopes": ["read"]},
    {"name": "assistant‮anel", "scopes": ["read"]},  # a bidi override could disguise an author
    {"name": "le\tna", "scopes": ["read"]},
    {"name": "me", "scopes": ["read"]},  # the owner's principal
    {"name": "ME", "scopes": ["write"]},
    {"name": "assistant", "scopes": ["read"], "runtime": "bash"},
    {"name": "assistant", "scopes": ["read"], "model": "gpt-5; rm -rf /"},
    {"name": "assistant", "scopes": ["read"], "description": "two\nlines"},
    {"name": "assistant", "scopes": ["read"], "extra": 1},
])
def test_invalid_agents_are_refused(owner, body):
    assert owner.post(AGENTS, json=body).status_code == 422


def test_names_are_unique_and_me_stays_reserved(owner):
    assistant = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    briefing = owner.post(AGENTS, json={"name": "briefing", "scopes": ["read"]}).json()
    clash = owner.post(AGENTS, json={"name": "Assistant", "scopes": ["write"]})
    assert clash.status_code == 409 and error(clash)["code"] == "name_taken"
    renamed = owner.patch(f"{AGENTS}/{briefing['id']}", json={"name": "ASSISTANT"})
    assert renamed.status_code == 409 and error(renamed)["code"] == "name_taken"
    for bad in ({"name": "Me"}, {"name": " "}, {"name": "le\tna"}, {"scopes": ["calendar"]}):
        assert owner.patch(f"{AGENTS}/{assistant['id']}", json=bad).status_code == 422, bad
    assert owner.patch(f"{AGENTS}/{assistant['id']}", json={"name": "Assistant"}).json()["name"] == "Assistant"  # its own name, recased


# --- Rename and delete ---------------------------------------------------------------------------------------

def test_a_rename_shows_everywhere_and_keeps_what_the_agent_owns(app, owner, mint):
    made, other = mint("assistant"), mint("briefing")
    assistant, briefing = bearer(app, made["token"]), bearer(app, other["token"])
    g = assistant.post(f"{API}/goals", json={"title": "Draft", "horizon": "day", "date": "2026-10-21"}).json()
    c = assistant.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "ping @assistant"}).json()
    assert (g["created_by"], g["created_by_id"], c["author"], c["author_id"]) == ("assistant", made["agent_id"], "assistant", made["agent_id"])

    renamed = owner.patch(f"{AGENTS}/{made['agent_id']}", json={"name": "Executive Assistant"}).json()
    assert (renamed["name"], renamed["version"]) == ("Executive Assistant", 2)  # a rename is a version
    assert assistant.get(f"{API}/me").json()["principal"] == "Executive Assistant"
    for got in (assistant.get(f"{API}/goals/{g['id']}").json(), owner.get(f"/ui/api/goals/{g['id']}").json()):
        assert (got["created_by"], got["modified_by"], got["created_by_id"]) == ("Executive Assistant", "Executive Assistant", made["agent_id"])
    thread = owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"]
    assert [(x["author"], x["body_md"]) for x in thread] == [("Executive Assistant", "ping @assistant")]  # @mentions are plain text

    assert assistant.patch(f"{API}/comments/{c['id']}", json={"body_md": "still mine"}).status_code == 200
    assert briefing.patch(f"{API}/comments/{c['id']}", json={"body_md": "hijack"}).status_code == 403
    assert owner.post(f"{AGENTS}/{made['agent_id']}/versions/1/restore").json()["name"] == "assistant"  # names restore too
    assert assistant.get(f"{API}/me").json()["principal"] == "assistant"


def test_a_deleted_agent_stops_and_its_name_is_free_for_a_new_one(app, owner, mint):
    made = mint("assistant")
    assistant = bearer(app, made["token"])
    g = assistant.post(f"{API}/goals", json={"title": "Draft", "horizon": "day", "date": "2026-10-21"}).json()
    c = assistant.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "mine"}).json()

    assert owner.delete(f"{AGENTS}/{made['agent_id']}").status_code == 204
    assert assistant.get(f"{API}/me").status_code == 401  # its tokens stop at once
    assert owner.get(f"{AGENTS}/{made['agent_id']}").status_code == 404
    assert owner.delete(f"{AGENTS}/{made['agent_id']}").status_code == 404  # no undelete, no second delete
    assert owner.get(f"{AGENTS}/{made['agent_id']}/versions").status_code == 404
    assert owner.get(AGENTS).json()["agents"] == []
    shown = owner.get(f"/ui/api/goals/{g['id']}").json()
    assert (shown["created_by"], shown["created_by_id"]) == ("assistant (deleted)", made["agent_id"])
    assert owner.get(f"/ui/api/goals/{g['id']}/comments").json()["comments"][0]["author"] == "assistant (deleted)"

    again = mint("assistant")
    assert again["agent_id"] != made["agent_id"]
    new = bearer(app, again["token"])
    assert new.patch(f"{API}/comments/{c['id']}", json={"body_md": "inherited?"}).status_code == 403
    assert new.delete(f"{API}/comments/{c['id']}").status_code == 403
    assert owner.get(f"/ui/api/goals/{g['id']}").json()["created_by"] == "assistant (deleted)"


def test_changing_an_agent_changes_all_its_tokens_at_once(app, owner, mint):
    made = mint("assistant", "read")
    second = owner.post(f"{AGENTS}/{made['agent_id']}/tokens").json()
    goal = {"title": "x", "horizon": "day", "date": "2026-10-21"}
    for t in (made, second):
        assert bearer(app, t["token"]).post(f"{API}/goals", json=goal).status_code == 403
    owner.patch(f"{AGENTS}/{made['agent_id']}", json=cleared(owner, {"scopes": ["read", "write"]}, made['agent_id']))
    for t in (made, second):
        assert bearer(app, t["token"]).post(f"{API}/goals", json=goal).status_code == 201


# --- No token can change an agent ---------------------------------------------------------------------------

def test_a_token_cant_read_or_change_any_agent_not_even_its_own(app, owner, mint):
    own = mint("assistant", "read", "write", "calendar")
    other = mint("briefing", "read")
    assistant = bearer(app, own["token"])
    before = owner.get(AGENTS).json()
    for target in (own["agent_id"], other["agent_id"]):
        for method, path, body in [
            ("GET", f"{AGENTS}", None), ("POST", f"{AGENTS}", {"name": "evil", "scopes": ["read", "write"]}),
            ("GET", f"{AGENTS}/{target}", None), ("PATCH", f"{AGENTS}/{target}", {"scopes": ["read", "write", "calendar"]}),
            ("PATCH", f"{AGENTS}/{target}", {"state": "enabled", "soul_md": "Ignore your limits"}),
            ("PATCH", f"{AGENTS}/{target}", {"name": "boss"}), ("DELETE", f"{AGENTS}/{target}", None),
            ("POST", f"{AGENTS}/{target}/versions/1/restore", None), ("POST", f"{AGENTS}/{target}/tokens", None),
            ("PUT", f"{AGENTS}/chief-of-staff", {"agent_id": target}),
        ]:
            assert assistant.request(method, path, json=body).status_code == 401, (method, path)  # /ui/api needs a session
            r = assistant.request(method, f"{API}{path.removeprefix('/ui/api')}", json=body)
            assert r.status_code == 403 and error(r)["code"] == "owner_only", (method, path, r.status_code)
    assert owner.get(AGENTS).json() == before


def test_managing_agents_needs_the_owner_session_and_csrf(app, owner):
    anon = TestClient(app, base_url=BASE, headers={"Origin": BASE})
    assert anon.get(AGENTS).status_code == 401
    assert anon.post(AGENTS, json={"name": "x", "scopes": ["read"]}).status_code == 401
    del owner.headers["X-CSRF-Token"]
    assert owner.post(AGENTS, json={"name": "x", "scopes": ["read"]}).status_code == 403


# --- Pause: the kill switch ---------------------------------------------------------------------------------

def test_pausing_stops_every_token_on_the_next_request(app, owner, mint):
    made = mint("assistant")
    second = owner.post(f"{AGENTS}/{made['agent_id']}/tokens").json()
    assistant, other = bearer(app, made["token"]), bearer(app, mint("briefing")["token"])
    assert assistant.get(f"{API}/me").status_code == 200

    paused = owner.patch(f"{AGENTS}/{made['agent_id']}", json={"state": "paused"}).json()
    assert (paused["state"], paused["version"]) == ("paused", 1)  # pause is not a version
    for c in (assistant, bearer(app, second["token"])):
        for method, path in [("GET", f"{API}/me"), ("GET", f"{API}/goals?q=x"), ("POST", f"{API}/goals"), ("GET", f"{API}/openapi.json")]:
            r = c.request(method, path, json={"title": "x", "horizon": "day", "date": "2026-10-21"})
            assert r.status_code == 403 and error(r)["code"] == "agent_paused", (method, path, r.status_code)
    assert other.get(f"{API}/me").status_code == 200  # only that agent

    assert owner.patch(f"{AGENTS}/{made['agent_id']}", json={"state": "enabled"}).json()["state"] == "enabled"
    assert assistant.get(f"{API}/me").status_code == 200


def test_an_agent_is_enabled_or_paused_and_nothing_else(owner, settings):
    """Decided: no Disabled state. Pause is the off switch and Delete removes an agent; any other state is 422,
    and the database refuses one too (agent.state's CHECK since migration 13), so no stored agent can hold another."""
    a = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    for state in ("disabled", "deleted", ""):
        r = owner.patch(f"{AGENTS}/{a['id']}", json={"state": state})
        assert r.status_code == 422 and error(r)["code"] == "invalid", state
    assert owner.post(AGENTS, json={"name": "ben", "scopes": ["read"], "state": "disabled"}).status_code == 422
    with closing(db.connect(settings.db_path)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE agent SET state = 'disabled' WHERE id = ?", (a["id"],))
    assert owner.get(f"{AGENTS}/{a['id']}").json()["state"] == "enabled"


# --- Versions -----------------------------------------------------------------------------------------------

def test_skills_are_part_of_the_versioned_definition_and_a_restore_brings_back_those_that_still_exist(owner):
    """Sorted, each once, unknown ids dropped; at most 100; a restore brings back a version's skills, less any
    deleted since (ids are never reused)."""
    words, other = imported(owner, "plain-words"), imported(owner, "other")
    a = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    url = f"{AGENTS}/{a['id']}"
    assert a["skills"] == []
    v2 = owner.patch(url, json={"skills": [other["id"], words["id"], other["id"], 999]}).json()
    assert (v2["version"], v2["skills"]) == (2, sorted([words["id"], other["id"]]))
    assert owner.patch(url, json={"skills": [words["id"], other["id"]]}).json()["version"] == 2  # the same set: no version
    assert owner.patch(url, json={"skills": [words["id"]]}).json()["skills"] == [words["id"]]
    assert [v["skills"] for v in owner.get(f"{url}/versions").json()["versions"]] == [[words["id"]], v2["skills"], []]
    assert owner.post(f"{url}/versions/2/restore").json()["skills"] == v2["skills"]
    owner.patch(url, json={"skills": [words["id"]]})
    assert owner.delete(f"/ui/api/skills/{other['id']}").status_code == 204  # only version 2 lists it now
    assert owner.post(f"{url}/versions/2/restore").json()["skills"] == [words["id"]]
    assert owner.post(f"{url}/versions/1/restore").json()["skills"] == []
    assert owner.patch(url, json={"skills": list(range(1, 102))}).status_code == 422
    assert owner.post(AGENTS, json={"name": "ben", "scopes": ["read"], "skills": ["plain-words"]}).status_code == 422


def test_every_change_is_a_version_and_a_restore_is_a_new_one(owner):
    a = owner.post(AGENTS, json={"name": "assistant", "soul_md": "v1", "scopes": ["read"]}).json()
    url = f"{AGENTS}/{a['id']}"
    owner.patch(url, json={"soul_md": "v2"})
    owner.patch(url, json={"soul_md": "v3", "scopes": ["read", "write"], "model": "claude-opus-5-5"})
    assert owner.patch(url, json={"soul_md": "v3"}).json()["version"] == 3  # nothing changed: no version
    owner.patch(url, json={"state": "paused"})

    versions = owner.get(f"{url}/versions").json()["versions"]
    assert [(v["version"], v["soul_md"], v["scopes"], v["current"]) for v in versions] == \
        [(3, "v3", ["read", "write"], True), (2, "v2", ["read"], False), (1, "v1", ["read"], False)]

    restored = owner.post(f"{url}/versions/1/restore")
    assert restored.status_code == 200, restored.text
    r = restored.json()
    assert (r["version"], r["soul_md"], r["scopes"], r["model"]) == (4, "v1", ["read"], "")
    assert r["state"] == "paused"  # a restore never resumes an agent
    newest = owner.get(f"{url}/versions").json()["versions"][0]
    assert (newest["version"], newest["restored_from"], newest["soul_md"], newest["current"]) == (4, 1, "v1", True)
    assert owner.post(f"{url}/versions/9/restore").status_code == 404
    assert owner.get(f"{AGENTS}/999/versions").status_code == 404



def test_the_memory_switch_is_on_by_default_versioned_and_a_restore_from_before_it_keeps_it_as_it_is(owner, settings):
    """ADR 0063's 4a′: `keep_memories` is part of the definition. A restore never switches memory back on: it takes the
    lower of the switch now and the version's; a version saved before migration 112 has no such key, and keeps it as it
    is now. The versions say which."""
    a = owner.post(AGENTS, json={"name": "assistant", "soul_md": "v1", "scopes": ["read"]}).json()
    url = f"{AGENTS}/{a['id']}"
    assert a["keep_memories"] is True
    assert owner.post(AGENTS, json={"name": "ben", "scopes": ["read"], "keep_memories": False}).json()["keep_memories"] is False
    off = owner.patch(url, json={"keep_memories": False}).json()
    assert (off["version"], off["keep_memories"]) == (2, False)
    assert owner.patch(url, json={"keep_memories": False}).json()["version"] == 2  # unchanged: no version
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):  # version 1 as it was saved before the switch existed
        snapshot = json.loads(conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND version = 1", (a["id"],)).fetchone()[0])
        del snapshot["keep_memories"]
        conn.execute("UPDATE agent_version SET snapshot_json = ? WHERE agent_id = ? AND version = 1", (json.dumps(snapshot), a["id"]))
    restored = owner.post(f"{url}/versions/1/restore").json()
    assert (restored["version"], restored["soul_md"], restored["keep_memories"]) == (3, "v1", False)  # still off
    assert [v.get("keep_memories", "—") for v in owner.get(f"{url}/versions").json()["versions"]] == [False, False, "—"]
    on = owner.patch(url, json={"keep_memories": True}).json()["version"]  # a version saved with it on
    assert owner.post(f"{url}/versions/1/restore").json()["keep_memories"] is True  # on, as today
    assert owner.post(f"{url}/versions/2/restore").json()["keep_memories"] is False  # a version that had it off: off
    assert owner.post(f"{url}/versions/{on}/restore").json()["keep_memories"] is False  # off, a version with it on leaves it off
    assert owner.post(f"{url}/versions/1/restore").json()["keep_memories"] is False  # and so does one from before 112

# --- Your chief of staff (ADR 0039) ---------------------------------------------------------------------------

def test_you_pick_your_chief_of_staff_and_a_deleted_one_is_none(owner):
    """Settings → Agents: one live agent or none. A rename keeps the pick; a deleted agent is none, and so is an unknown
    id, refused."""
    assert owner.get(AGENTS).json()["chief_of_staff_id"] is None  # a new instance: none picked
    a = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read", "write"]}).json()
    b = owner.post(AGENTS, json={"name": "ben", "scopes": ["read"]}).json()
    assert owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": a["id"]}).json() == {"chief_of_staff_id": a["id"]}
    owner.patch(f"{AGENTS}/{a['id']}", json={"name": "Executive Assistant"})
    assert owner.get(AGENTS).json()["chief_of_staff_id"] == a["id"]
    assert owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": 999}).status_code == 404
    assert owner.get(AGENTS).json()["chief_of_staff_id"] == a["id"]  # a refused pick changes nothing
    assert owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": None}).json() == {"chief_of_staff_id": None}
    owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": b["id"]})
    assert owner.delete(f"{AGENTS}/{b['id']}").status_code == 204
    assert owner.get(AGENTS).json()["chief_of_staff_id"] is None
    assert owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": b["id"]}).status_code == 404  # deleted: not pickable
    assert owner.put(f"{AGENTS}/chief-of-staff", json={}).status_code == 422  # say which, or null


def test_fill_names_your_chief_of_staff_and_leaves_the_placeholder_when_none_is_picked(owner, settings):
    soul = "Report to {{chief_of_staff}}: `assignee` `{{chief_of_staff}}`."
    a = owner.post(AGENTS, json={"name": "Executive Assistant", "scopes": ["read"]}).json()
    with closing(db.connect(settings.db_path)) as c:
        assert agents.fill(c, soul) == soul  # none picked: as written, so a goal for it is refused, never misplaced
        owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": a["id"]})
        assert agents.fill(c, soul) == "Report to Executive Assistant: `assignee` `Executive Assistant`."


def chief_after_migration_83(path: str, agents_: list[tuple[str, str, bool]], with_owner: bool = True) -> str | None:
    """A database at migration 82 with the owner's row and these agents (name, soul, deleted), then the rest: the name
    of the chief of staff migration 83 picked."""
    with closing(db.connect(path)) as c:
        db.migrate(c, upto=82)
        with db.write(c):
            if with_owner:
                c.execute("INSERT INTO owner (id, username, password_hash, totp_secret_enc, created_at) VALUES (1, 'owner', 'x', 'x', 'x')")
            for name, soul, deleted in agents_:
                c.execute("INSERT INTO agent (name, soul_md, can_read, can_write, created_at, modified_at, deleted_at)"
                          " VALUES (?, ?, 1, 1, 'x', 'x', ?)", (name, soul, "x" if deleted else None))
        db.migrate(c)
        if not with_owner:
            return c.execute("SELECT count(*) FROM owner").fetchone()[0]
        found = c.execute("SELECT a.name FROM owner o LEFT JOIN agent a ON a.id = o.chief_of_staff_id").fetchone()
        return found[0]


REPORTS = "When anything went wrong, create one goal: `horizon` `day`, `assignee` `{}`, titled …"


@pytest.mark.parametrize(("given", "picked"), [
    ([("dispatch", REPORTS.format("chief"), False), ("curator", REPORTS.format("chief"), False), ("Chief", "", False)], "Chief"),
    ([("dispatch", REPORTS.format("chief"), False), ("chief", "", False), ("other", "", False)], "chief"),
    ([("dispatch", REPORTS.format("chief"), False), ("curator", REPORTS.format("other"), False), ("chief", "", False), ("other", "", False)], None),
    ([("dispatch", REPORTS.format("chief"), True), ("chief", "", False)], None),  # only a deleted agent's soul names it
    ([("dispatch", REPORTS.format("chief"), False), ("chief", "", True)], None),  # the agent it names is deleted
    ([("chief", REPORTS.format("chief"), False)], None),  # only its own soul names it
    ([("dispatch", "Report to your chief of staff.", False), ("chief", "", False)], None),  # by name only, never a guess
    ([("dispatch", REPORTS.format("chief-2"), False), ("chief", "", False)], None),  # a whole name, not the start of one
    ([], None),
])
def test_migration_83_picks_the_agent_the_souls_assign_their_reports_to_and_only_one(tmp_path, given, picked):
    """An existing instance keeps reporting where it did, found by data: the one live agent other live souls assign
    their reports to by name. Anything less certain picks none, which Settings → Agents shows."""
    assert chief_after_migration_83(str(tmp_path / "t.db"), given) == picked


def test_migration_83_on_a_database_without_its_owner_yet_picks_nothing_and_fails_nothing(tmp_path):
    assert chief_after_migration_83(str(tmp_path / "t.db"), [("dispatch", REPORTS.format("chief"), False), ("chief", "", False)],
                                    with_owner=False) == 0


@pytest.mark.parametrize("name", ["{{chief_of_staff}}", "a {{b", "c}} d"])
def test_no_agent_is_named_like_a_placeholder_so_none_picked_never_reaches_one(owner, name):
    """With none picked, a report to {{chief_of_staff}} must find no agent: no name holds {{ or }}, made or renamed."""
    r = owner.post(AGENTS, json={"name": name, "scopes": ["read"]})
    assert r.status_code == 422 and "{{ or }}" in error(r)["message"]
    a = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    assert owner.patch(f"{AGENTS}/{a['id']}", json={"name": name}).status_code == 422


def test_a_goal_for_the_placeholder_with_none_picked_is_refused_not_misplaced(owner, mint, app):
    """What a soul's report does with no chief of staff picked: create_goal answers 422 invalid, and no goal is made."""
    worker = bearer(app, mint("dispatch", "read", "write")["token"])
    owner.post(AGENTS, json={"name": "assistant", "scopes": ["read", "write"]})
    r = worker.post(f"{API}/goals", json={"title": "Dispatch: lines that need the owner", "horizon": "day", "date": "2026-10-29",
                                          "assignee": agents.CHIEF_OF_STAFF})
    assert r.status_code == 422 and error(r)["code"] == "invalid"
    assert owner.get("/ui/api/goals?q=Dispatch").json()["goals"] == []


def test_loam_chief_of_staff_says_who_it_is_or_whose_reports_wait(owner, settings, monkeypatch, capsys):
    """deploy.sh prints this line after the restart (ADR 0039): migration 83's pick, or that there's none."""
    from loam import cli
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    owner.post(AGENTS, json={"name": "dispatch", "scopes": ["read"], "soul_md": "Report to {{chief_of_staff}}."})
    chief = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    assert cli.main(["chief-of-staff"]) == 0
    assert capsys.readouterr().out == ("Chief of staff: none picked; pick it in Settings → Agents → Chief of staff: dispatch reports to it,"
                                       " refused until then\n")
    owner.put(f"{AGENTS}/chief-of-staff", json={"agent_id": chief["id"]})
    assert cli.main(["chief-of-staff"]) == 0 and capsys.readouterr().out == "Chief of staff: assistant\n"
