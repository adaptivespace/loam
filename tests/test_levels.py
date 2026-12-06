"""Information levels, part 1's first step (ADR 0066, loam.levels): every source has a level, the migration gives
each the one an earlier issue decided, and every change of one takes a fresh code. Gated changes of a vault's, an account's, a
calendar's and a repository's level are in tests/test_destination_gate.py and tests/test_github.py; loam's own here."""

import json
import logging
import sqlite3
from contextlib import closing

import pytest

from loam import auth, db, levels

LEVELS = "/ui/api/levels"
AT = "2026-11-30T12:00:00.000Z"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def test_the_migration_gives_every_source_the_level_822_decided_and_widens_nothing(tmp_path):
    """0128: a vault's or an account's `private` → `restricted`, `normal` → `standard`, a vault with none (private by
    default) → `restricted`; every repository `restricted`, its Only me cleared, a calendar's Only me kept; loam's
    own: goals and the reading library `restricted`, contacts `private`, your profile read `restricted` and kept
    `private`."""
    with closing(db.connect(tmp_path / "loam.db")) as c:
        db.migrate(c, upto=127)
        c.execute("INSERT INTO owner (id, username, password_hash, totp_secret_enc, created_at) VALUES (1, 'owner', 'x', 'x', ?)", (AT,))

        def integration(iid: int, kind: str, config: dict | None = None) -> None:
            c.execute("INSERT INTO integration (id, kind, name, permission, config_json, created_at, modified_at) VALUES (?, ?, ?, 'read', ?, ?, ?)",
                      (iid, kind, f"{kind} {iid}", json.dumps(config or {}), AT, AT))

        integration(1, "vault", {"url": "https://example.test/a.git", "sensitivity": "private", "hidden_paths": ["Private/"]})
        integration(2, "vault", {"url": "https://example.test/b.git", "sensitivity": "normal"})
        integration(3, "vault", {"url": "https://example.test/c.git"})  # saved before sensitivity: private by default
        integration(4, "imap-smtp")
        integration(5, "mattermost")
        c.execute("INSERT INTO account (integration_id, type, sensitivity, agent_id, ceiling) VALUES (4, 'yours', 'private', NULL, 'read')")
        c.execute("INSERT INTO account (integration_id, type, sensitivity, agent_id, ceiling) VALUES (5, 'shared', 'normal', NULL, 'send')")
        integration(6, "github", {"login": "octo-owner"})
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name, owner_only) VALUES (61, 6, '101', 'octo-owner/notes', 1)")
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name, owner_only) VALUES (62, 6, '102', 'example-org/infra', 0)")
        integration(7, "ics")
        c.execute("INSERT INTO integration_source (id, integration_id, remote_id, name, owner_only) VALUES (71, 7, 'feed', 'Feed', 1)")
        c.commit()

        db.migrate(c)

        configs = {r["id"]: json.loads(r["config_json"]) for r in c.execute("SELECT id, config_json FROM integration WHERE kind = 'vault'")}
        assert configs == {1: {"url": "https://example.test/a.git", "level": "restricted", "hidden_paths": ["Private/"]},
                           2: {"url": "https://example.test/b.git", "level": "standard"},
                           3: {"url": "https://example.test/c.git", "level": "restricted"}}
        assert {r["integration_id"]: (r["type"], r["level"], r["ceiling"]) for r in c.execute("SELECT * FROM account")} == {
            4: ("yours", "restricted", "read"), 5: ("shared", "standard", "send")}
        assert {r["id"]: (r["level"], r["owner_only"]) for r in c.execute("SELECT * FROM integration_source")} == {
            61: ("restricted", 0), 62: ("restricted", 0), 71: ("restricted", 1)}
        assert levels.own(c) == {"goals": "restricted", "contacts": "private", "reading": "restricted",
                                 "profile_read": "restricted", "profile_write": "private"}
        with pytest.raises(sqlite3.IntegrityError):  # only the three levels
            c.execute("UPDATE account SET level = 'normal' WHERE integration_id = 4")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE owner SET contacts_level = 'secret'")


def test_the_levels_are_ordered_and_only_standard_restricts_no_one():
    assert [levels.rank(v) for v in levels.LEVELS] == [0, 1, 2] and levels.DEFAULT == "restricted"
    assert [levels.sensitive(v) for v in levels.LEVELS] == [False, True, True]
    with pytest.raises(ValueError):
        levels.rank("normal")


def test_loams_own_levels_before_there_is_an_owner_are_what_each_starts_at(tmp_path):
    with closing(db.connect(tmp_path / "loam.db")) as c:
        db.migrate(c)
        assert levels.own(c) == {key: start for key, (_, start) in levels.OWN.items()}


def audits(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT integration_id, name, action, fields, ip FROM destination_log ORDER BY id")]


def test_loams_own_levels_change_only_with_a_fresh_code_either_way_and_are_audited(owner, conn, caplog):
    assert owner.get(LEVELS).json() == {"goals": "restricted", "contacts": "private", "reading": "restricted",
                                        "profile_read": "restricted", "profile_write": "private"}
    missing = owner.patch(LEVELS, json={"contacts": "restricted"})
    assert (missing.status_code, missing.json()["error"]["code"]) == (400, "code_required")
    assert missing.json()["error"]["message"] == levels.CODE_NEEDED != auth.CODE_NEEDED
    code = owner.code()
    wrong = owner.patch(LEVELS, json={"contacts": "restricted", "code": f"{(int(code) + 1) % 1_000_000:06d}"})
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (400, "invalid_code")
    assert levels.own(conn)["contacts"] == "private" and audits(conn) == []  # nothing written
    with caplog.at_level(logging.WARNING, logger="loam"):
        down = owner.patch(LEVELS, json={"contacts": "restricted", "goals": "restricted", "code": code})
    assert down.status_code == 200 and down.json()["contacts"] == "restricted", down.text
    assert audits(conn) == [(0, "loam", "changed", "levels.contacts", "testclient")]  # goals didn't change: not audited
    assert "Integration 0 ('loam') changed with a 6-digit code: levels.contacts (ip=testclient)" in caplog.text
    assert owner.patch(LEVELS, json={"contacts": "restricted", "reading": None}).status_code == 200  # nothing changes: no code
    up = owner.patch(LEVELS, json={"profile_write": "restricted", "profile_read": "private"})  # either way, each on its own
    assert (up.status_code, up.json()["error"]["code"]) == (400, "code_required")
    up = owner.patch(LEVELS, json={"profile_write": "restricted", "profile_read": "private", "code": owner.code()})
    assert up.status_code == 200 and (up.json()["profile_read"], up.json()["profile_write"]) == ("private", "restricted"), up.text
    assert audits(conn)[-1][3] == "levels.profile_read, levels.profile_write"
    assert owner.patch(LEVELS, json={"goals": "normal", "code": owner.code()}).status_code == 422  # only the three levels
    assert owner.patch(LEVELS, json={"anything": "private"}).status_code == 422


def test_a_token_never_reaches_loams_own_levels(owner, app):
    from fastapi.testclient import TestClient
    made = owner.post("/ui/api/agents", json={"name": "probe", "scopes": ["read", "write"]}).json()
    token = owner.post(f"/ui/api/agents/{made['id']}/tokens").json()["token"]
    with TestClient(app) as bot:
        headers = {"Authorization": f"Bearer {token}"}
        assert bot.get("/api/v1/levels", headers=headers).status_code == 404
        assert bot.patch("/ui/api/levels", headers=headers, json={"contacts": "standard"}).status_code in (401, 403)
