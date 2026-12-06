"""Clearance, part 1's second step (ADR 0066, loam.levels, loam.agents): each agent reads nothing above its
clearance. A scope or a grant above it is refused at save and at restore; one a source was raised above later is
dormant; changing a clearance takes a fresh code, either way; the migration gives an existing agent what it needs;
export needs standard; your profile goes to an agent cleared for its read level, and restricts it once there is one."""

import json
import logging
from contextlib import closing
from types import SimpleNamespace

import pytest

from test_mcp import bearer
from loam import agents, db, levels, user_md

UI = "/ui/api"
AGENTS = f"{UI}/agents"
API = "/api/v1"
AT = "2026-11-30T12:00:00.000Z"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def audits(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT integration_id, name, action, fields FROM destination_log ORDER BY id")]


def vault(conn, name: str, level: str) -> int:
    """A vault, as Settings makes one: its level in its config (no clone: a read of it stops before)."""
    with db.write(conn):
        return conn.execute("INSERT INTO integration (kind, name, permission, enabled, config_json, created_at, modified_at)"
                            " VALUES ('vault', ?, 'read_write', 1, ?, ?, ?)",
                            (name, json.dumps({"url": f"https://example.test/{name}.git", "level": level}), AT, AT)).lastrowid


def made(owner, body: dict, code: str | None = None):
    return owner.post(AGENTS, json={"scopes": ["write"]} | body | ({"code": code} if code else {}))


# --- the migration -----------------------------------------------------------------------------------------------------


def test_the_migration_gives_each_existing_agent_the_clearance_its_access_needs(tmp_path):
    """0129: the highest level among its scopes (all goals and your library restricted, contacts private, at loam's own
    levels) and each account, vault and repository its grants reach; `standard` when it reads none of them."""
    with closing(db.connect(tmp_path / "t.db")) as c:
        db.migrate(c, upto=128)

        def integration(iid: int, kind: str, config: dict | None = None) -> None:
            c.execute("INSERT INTO integration (id, kind, name, permission, config_json, created_at, modified_at) VALUES (?, ?, ?, 'read', ?, ?, ?)",
                      (iid, kind, f"{kind} {iid}", json.dumps(config or {}), AT, AT))

        integration(1, "vault", {"url": "https://example.test/a.git", "level": "restricted"})
        integration(2, "vault", {"url": "https://example.test/b.git", "level": "standard"})
        integration(3, "imap-smtp")
        c.execute("INSERT INTO account (integration_id, type, level, agent_id, ceiling) VALUES (3, 'shared', 'standard', NULL, 'send')")
        integration(4, "imap-smtp")
        c.execute("INSERT INTO account (integration_id, type, level, agent_id, ceiling) VALUES (4, 'yours', 'restricted', NULL, 'read')")
        integration(5, "github", {"login": "octo-owner"})
        said = {"visibility": "private", "owner": "octo-owner", "mine": True, "fork": False, "archived": False}
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name, cursor, level) VALUES (51, 5, '101', 'octo-owner/notes', ?, 'private')",
                  (json.dumps(said),))
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name, cursor, level) VALUES (52, 5, '102', 'octo-owner/site', ?, 'restricted')",
                  (json.dumps(said | {"visibility": "public"}),))
        agent = ("INSERT INTO agent (id, name, can_read, can_assigned, can_write, can_contacts, can_reading, grants_json, vault_grants_json,"
                 " github_grants_json, created_at, modified_at) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)")
        rows = {  # id: (name, read, assigned, contacts, reading, grants, vault grants, GitHub grants)
            1: ("writer", 0, 0, 0, 0, [], [], []),
            2: ("assigned", 0, 1, 0, 0, [], [], []),
            3: ("reader", 1, 0, 0, 0, [], [], []),
            4: ("crm", 1, 0, 1, 0, [], [], []),
            5: ("curator", 0, 0, 0, 1, [], [], []),
            6: ("mailer", 0, 1, 0, 0, [{"account_id": 3, "level": "send", "resources": None}], [], []),
            7: ("inbox", 0, 1, 0, 0, [{"account_id": 4, "level": "read", "resources": None}], [], []),
            8: ("wiki", 0, 0, 0, 0, [], [{"vault_id": 2, "level": "write"}], []),
            9: ("notes", 0, 0, 0, 0, [], [{"vault_id": 1, "level": "read"}], []),
            10: ("site", 0, 0, 0, 0, [], [], [{"account_id": 5, "level": "act", "repos": [52], "direct": []}]),
            11: ("reviewer", 0, 0, 0, 0, [], [], [{"account_id": 5, "level": "read", "repos": None, "direct": []}]),
        }
        for i, (name, read, assigned, contacts, reading, grants, vaults, hub) in rows.items():
            c.execute(agent, (i, name, read, assigned, contacts, reading, json.dumps(grants), json.dumps(vaults), json.dumps(hub), AT, AT))
        c.execute("UPDATE integration_source SET visible = 1")
        c.commit()

        db.migrate(c)

        assert {r["name"]: r["clearance"] for r in c.execute("SELECT name, clearance FROM agent")} == {
            "writer": "standard", "assigned": "standard",  # your share, at standard
            "reader": "restricted", "crm": "private", "curator": "restricted",
            "mailer": "standard", "inbox": "restricted", "wiki": "standard", "notes": "restricted",
            "site": "standard",  # public, by GitHub's word
            "reviewer": "private"}  # every repository switched on: notes is private
        with pytest.raises(Exception):
            c.execute("UPDATE agent SET clearance = 'secret' WHERE id = 1")


# --- a new agent, and changing a clearance ------------------------------------------------------------------------------


def test_a_new_agent_starts_restricted_and_any_other_clearance_takes_the_code_either_way(owner, conn, caplog):
    r = made(owner, {"name": "plain"})
    assert r.status_code == 201 and r.json()["clearance"] == levels.NEW_AGENT == "restricted", r.text
    assert audits(conn) == []
    r = made(owner, {"name": "cheap", "clearance": "standard"})
    assert (r.status_code, r.json()["error"]["code"], r.json()["error"]["message"]) == (400, "code_required", levels.CODE_NEEDED)
    r = made(owner, {"name": "cheap", "clearance": "standard"}, owner.code())
    assert r.status_code == 201 and r.json()["clearance"] == "standard", r.text
    cheap = r.json()["id"]
    assert audits(conn) == [(0, "cheap", "created", f"agents.{cheap}.clearance")]
    url = f"{AGENTS}/{cheap}"
    up = owner.patch(url, json={"clearance": "private"})
    assert (up.status_code, up.json()["error"]["code"]) == (400, "code_required")
    code = owner.code()
    wrong = owner.patch(url, json={"clearance": "private", "code": f"{(int(code) + 1) % 1_000_000:06d}"})
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (400, "invalid_code")
    assert agents.get(conn, cheap)["clearance"] == "standard" and len(audits(conn)) == 1  # nothing written
    with caplog.at_level(logging.WARNING, logger="loam"):
        up = owner.patch(url, json={"clearance": "private", "code": code})
    assert up.status_code == 200 and up.json()["clearance"] == "private" and up.json()["version"] == 2, up.text
    assert audits(conn)[-1] == (0, "cheap", "changed", f"agents.{cheap}.clearance")
    assert f"Integration 0 ('cheap') changed with a 6-digit code: agents.{cheap}.clearance" in caplog.text
    assert owner.patch(url, json={"clearance": "private", "description": "same clearance"}).status_code == 200  # no change: no code
    down = owner.patch(url, json={"clearance": "standard"})
    assert (down.status_code, down.json()["error"]["code"]) == (400, "code_required")  # down takes one too
    assert owner.patch(url, json={"clearance": "standard", "code": owner.code()}).status_code == 200
    assert [v.get("clearance") for v in owner.get(f"{url}/versions").json()["versions"]] == ["standard", "private", "private", "standard"]


# --- refused at save and at restore ---------------------------------------------------------------------------------------


def test_a_scope_or_a_grant_above_the_clearance_is_refused_when_saved(owner, conn):
    notes = vault(conn, "Notes", "private")
    r = made(owner, {"name": "crm", "scopes": ["read", "contacts", "write"]})
    assert r.status_code == 422 and r.json()["error"]["message"] == (
        "Contacts is private, above crm's clearance (restricted): raise its clearance first (it takes the 6-digit code), or leave it out")
    a = made(owner, {"name": "curator", "scopes": ["write"]}).json()
    r = owner.patch(f"{AGENTS}/{a['id']}", json={"vault_grants": [{"vault_id": notes, "level": "read"}]})
    assert r.status_code == 422 and "Notes, a vault is private, above curator's clearance (restricted)" in r.json()["error"]["message"]
    both = owner.patch(f"{AGENTS}/{a['id']}", json={"vault_grants": [{"vault_id": notes, "level": "read"}], "clearance": "private", "code": owner.code()})
    assert both.status_code == 200, both.text  # raised in the same save: it may read it
    lower = owner.patch(f"{AGENTS}/{a['id']}", json={"clearance": "restricted", "code": owner.code()})
    assert lower.status_code == 422 and "above curator's clearance (restricted)" in lower.json()["error"]["message"]  # the grant first


def test_loams_own_levels_decide_what_a_scope_needs(owner, conn):
    assert made(owner, {"name": "planner", "scopes": ["read", "write"], "clearance": "standard"}, owner.code()).status_code == 422
    assert owner.patch(f"{UI}/levels", json={"goals": "standard", "code": owner.code()}).status_code == 200
    r = made(owner, {"name": "planner", "scopes": ["read", "write"], "clearance": "standard"}, owner.code())
    assert r.status_code == 201, r.text  # goals are standard now: all goals needs no more
    assert agents.restricted(conn, r.json()["id"]) == []  # and reading them restricts nothing
    assert made(owner, {"name": "mine", "scopes": ["assigned", "write"], "clearance": "standard"}, owner.code()).status_code == 201  # your share


def test_a_restore_is_refused_above_the_clearance_and_a_restore_that_changes_it_takes_the_code(owner, conn):
    notes = vault(conn, "Notes", "restricted")
    a = made(owner, {"name": "curator", "vault_grants": [{"vault_id": notes, "level": "read"}]}).json()  # version 1: restricted, reads Notes
    assert owner.patch(f"{AGENTS}/{a['id']}", json={"vault_grants": [], "clearance": "standard", "code": owner.code()}).status_code == 200
    r = owner.post(f"{AGENTS}/{a['id']}/versions/1/restore")
    assert (r.status_code, r.json()["error"]["code"]) == (400, "code_required")  # its clearance with it
    with db.write(conn):  # Notes raised to private since (Settings, with a code)
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'private') WHERE id = ?", (notes,))
    r = owner.post(f"{AGENTS}/{a['id']}/versions/1/restore", json={"code": owner.code()})
    assert r.status_code == 422 and "Notes, a vault is private, above curator's clearance (restricted)" in r.json()["error"]["message"]
    assert agents.get(conn, a["id"])["version"] == 2  # nothing restored


# --- dormant: a source raised above a grant ---------------------------------------------------------------------------


def test_a_grant_on_a_source_raised_above_the_clearance_reads_nothing(app, owner, conn):
    notes = vault(conn, "Notes", "restricted")
    a = made(owner, {"name": "curator", "vault_grants": [{"vault_id": notes, "level": "read"}]}).json()
    curator = bearer(app, owner.post(f"{AGENTS}/{a['id']}/tokens").json()["token"])
    assert [v["id"] for v in curator.get(f"{API}/vaults").json()["vaults"]] == [notes]
    assert curator.get(f"{API}/vaults/{notes}/notes").json()["error"]["code"] == "not_synced"  # reached: it stops only for the clone
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.level', 'private') WHERE id = ?", (notes,))
    assert curator.get(f"{API}/vaults").json()["vaults"] == []  # left out of lists
    r = curator.get(f"{API}/vaults/{notes}/notes")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "clearance") and "above your clearance" in r.json()["error"]["message"]
    assert agents.vault_level(conn, a["id"], notes) is None and agents.vault_dormant(conn, a["id"], notes)
    assert json.loads(agents.get(conn, a["id"])["vault_grants_json"]) == [{"vault_id": notes, "level": "read"}]  # kept, dormant
    assert owner.get(f"{UI}/vaults").json()["vaults"][0]["id"] == notes  # yours, as ever


def test_a_scope_whose_source_was_raised_above_the_clearance_reads_nothing_anywhere(app, owner, conn):
    """Dormant scopes are taken out of what the gate hands every route (request.state.scopes, agents.live_scopes): not only
    the route's own read is refused, but search, a write's answer, memory's judgment of your words, the briefing, and
    what a chat hands it, which judge the agent by its scopes."""
    from types import SimpleNamespace

    from loam import chat_items, memory, search
    a = made(owner, {"name": "planner", "scopes": ["read", "reading", "write"]}).json()
    planner = bearer(app, owner.post(f"{AGENTS}/{a['id']}/tokens").json()["token"])
    g = owner.post(f"{UI}/goals", json={"title": "Plan the merger", "horizon": "day", "date": "2026-10-20", "notes_md": "Acme, Friday"}).json()
    c = owner.post(f"{UI}/goals/{g['id']}/comments", json={"body_md": "Keep it quiet"}).json()
    assert planner.get(f"{API}/goals/{g['id']}").status_code == 200
    hits = lambda: {grp["kind"] for grp in planner.get(f"{API}/search", params={"q": "merger"}).json()["groups"]}  # noqa: E731
    assert "goal" in hits()
    word = {"source": "comment", "comment_id": c["id"], "goal_id": g["id"], "honcho_id": "h1", "source_id": None}
    asked = SimpleNamespace(state=SimpleNamespace(scopes=frozenset({"read", "reading", "write"})))  # what a token held before levels
    assert memory._openable(asked, conn, a["id"], [word]) == {"h1"}

    assert owner.patch(f"{UI}/levels", json={"goals": "private", "reading": "private", "code": owner.code()}).status_code == 200
    r = planner.get(f"{API}/goals/{g['id']}")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "clearance") and "goals are private" in r.json()["error"]["message"]
    r = planner.get(f"{API}/reading/documents")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "clearance")
    assert "goal" not in hits() and "comment" not in hits()  # search judges by the scopes the gate hands it
    assert not {"goal", "comment", "article", "highlight"} & set(search.kinds_for(agents.live_scopes(conn, agents.get(conn, a["id"]))))
    changed = planner.patch(f"{API}/goals/{g['id']}", json={"title": "Plan the merger, quietly"})
    assert changed.status_code == 200 and set(changed.json()) == {"id", "modified_at"}  # a write answers only ids, as to a write-only token
    made_ = planner.post(f"{API}/goals", json={"title": "x", "horizon": "day", "date": "2026-10-20"})
    assert made_.status_code == 201 and set(made_.json()) == {"id", "modified_at"}
    assert memory._openable(asked, conn, a["id"], [word]) == set()  # your comment on it: not handed over
    assert not chat_items.reaches(conn, a["id"], "goal", g["id"])  # nor a goal added to a chat with it
    r = planner.post(f"{API}/briefing", json={})
    assert r.status_code == 403  # needs send first; with it, the briefing's own `read` check refuses (below)
    assert planner.get(f"{API}/me").status_code == 200  # asking who it is reads nothing of yours


def test_the_briefing_refuses_an_agent_whose_read_is_dormant(app, owner, conn):
    from loam import briefing
    a = made(owner, {"name": "briefer", "scopes": ["read", "reading", "write"]}).json()
    assert owner.patch(f"{UI}/levels", json={"goals": "private", "code": owner.code()}).status_code == 200
    assert "read" in agents.dormant_scopes(agents.get(conn, a["id"]), levels.own(conn))
    gate = SimpleNamespace(state=SimpleNamespace(scopes=agents.live_scopes(conn, agents.get(conn, a["id"]))))  # as loam.tokens hands it
    with pytest.raises(Exception) as refused:
        briefing.require_read(gate)
    assert refused.value.status == 403
    assert "briefer can't read what the briefing is written from: briefing_inputs needs Read (all goals) and Reading" in [n["why"] for n in briefing.lacks_for(conn, a["id"])]  # Settings says so too


def test_a_grant_on_an_account_raised_above_the_clearance_neither_reads_nor_sends(app, owner, conn):
    mail = {"config": {"imap_host": "imap.example.org", "smtp_host": "smtp.example.org", "addresses": ["team@example.org"]},
            "secret_refs": {"imap_username": "U", "imap_password": "P", "smtp_username": "U", "smtp_password": "P"}}
    acct = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "imap-smtp", "name": "team@", "type": "shared",
                                              "ceiling": "send", "level": "standard"} | mail)
    assert acct.status_code == 201, acct.text
    assert owner.patch(f"{UI}/accounts/{acct.json()['id']}", json={"enabled": True}).status_code == 200
    a = made(owner, {"name": "mailer", "scopes": ["assigned", "write"], "clearance": "standard",
                     "grants": [{"account_id": acct.json()["id"], "level": "send"}]}, owner.code()).json()
    assert [x["integration_id"] for x, _, _ in agents.granted(conn, a["id"])] == [acct.json()["id"]]
    assert owner.patch(f"{UI}/accounts/{acct.json()['id']}", json={"level": "restricted", "code": owner.code()}).status_code == 200
    assert agents.granted(conn, a["id"]) == []  # out of reach for reading
    mailer = bearer(app, owner.post(f"{AGENTS}/{a['id']}/tokens").json()["token"])
    r = mailer.post(f"{API}/send", json={"account_id": acct.json()["id"], "to": ["ana@example.org"], "body": "Hi"})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "clearance"), r.text
    assert "above mailer's clearance" in r.json()["error"]["message"]


# --- export and your profile ------------------------------------------------------------------------------------------


def test_export_needs_standard_clearance(owner):
    a = made(owner, {"name": "helper", "scopes": ["assigned", "write"]}).json()
    r = owner.get(f"{AGENTS}/{a['id']}/export")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "export_refused") and "helper's clearance is restricted" in r.json()["error"]["message"]
    assert owner.patch(f"{AGENTS}/{a['id']}", json={"clearance": "standard", "code": owner.code()}).status_code == 200
    assert owner.get(f"{AGENTS}/{a['id']}/export").status_code == 200


def test_your_profile_goes_to_an_agent_cleared_for_its_read_level_and_restricts_it_once_there_is_one(app, owner, conn):
    plain = made(owner, {"name": "plain"}).json()  # restricted: cleared for your profile, read at restricted
    cheap = made(owner, {"name": "cheap", "clearance": "standard"}, owner.code()).json()
    assert agents.reads_profile(conn, plain["id"]) and not agents.reads_profile(conn, cheap["id"])
    assert agents.restricted(conn, plain["id"]) == []  # nothing to hand yet: no USER.md, no memory
    assert owner.put(f"{UI}/user-md", json={"body": "- Prefers mornings", "etag": user_md.etag("")}).status_code == 200
    assert agents.profile_held(conn)
    assert agents.restricted(conn, plain["id"]) == ["your profile"]  # it may hold your profile: it sends only to you
    assert agents.restricted(conn, cheap["id"]) == []
    client = bearer(app, owner.post(f"{AGENTS}/{cheap['id']}/tokens").json()["token"])
    r = client.post(f"{API}/user-md", json={"operations": [{"action": "add", "text": "- Tea"}]})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "restricted_only")
    assert owner.patch(f"{UI}/levels", json={"profile_read": "private", "code": owner.code()}).status_code == 200
    assert not agents.reads_profile(conn, plain["id"]) and agents.restricted(conn, plain["id"]) == []  # read at private now: above it
