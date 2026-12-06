"""ADR 0061's gate on where integrations send their secrets: making an integration, an account or the Reader's
inbox that names a secret, and changing one's references or the config that decides where it connects, each need a
fresh 6-digit code. So does any change of a source's level, either way (ADR 0066): a vault's, an account's, a
calendar's and a repository's (a repository's `private` is what Only me was, ADR 0063 part 4), and one made at another
level than a new source starts at. A name, a switch or a schedule don't. A refused request writes nothing and starts no
sync."""

import json
import logging
import sqlite3
from contextlib import closing

import pytest

from test_secrets_api import accepted_then
from loam import auth, db, levels, secrets
from loam.integrations import core, github, store

UI = "/ui/api"
INT, ACCOUNTS, INBOX = f"{UI}/integrations", f"{UI}/accounts", f"{UI}/reading/inbox"
CALDAV = {"kind": "caldav", "name": "Work", "config": {"url": "https://caldav.example.com/"},
          "secret_refs": {"username": "DAV_USER", "password": "DAV_PASSWORD"}}
CHAT = {"connector": "mattermost", "name": "Team", "type": "shared", "config": {"url": "https://chat.example.com"},
        "secret_refs": {"token": "CHAT_TOKEN"}}
MAILBOX = {"config": {"imap_host": "imap.example.org", "imap_port": 993, "imap_tls": "tls", "user": "reader@example.org",
                      "folder": "INBOX"}, "secret_refs": {"imap_password": "READER_PASSWORD"}}
GITHUB = {"kind": "github", "name": "Personal on GitHub", "config": {"login": "octo-owner"}, "secret_refs": {"token": "GITHUB_OCTO_OWNER_TOKEN"}}
VAULT = {"kind": "vault", "name": "Notes", "permission": "read_write", "config": {"url": "https://github.com/octo-owner/notes.git"},
         "secret_refs": {"token": "VAULT_NOTES_TOKEN"}}


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def syncs(app, monkeypatch) -> list[int]:
    """The syncs the routes start, in place of starting them."""
    started = []
    monkeypatch.setattr(app.state.scheduler, "spawn_from_thread", lambda loop, iid, trigger: started.append(iid) or True)
    return started


def made(owner, url: str, body: dict) -> int:
    r = owner.post(url, json={**body, "code": owner.code()})
    assert r.status_code == 201, r.text
    owner.patch(f"{url}/{r.json()['id']}", json={"enabled": True})
    return r.json()["id"]


def own_repository(owner) -> str:
    """A GitHub account's private repository of its own, as a sync would leave it (GitHub never asked): its source's url."""
    r = owner.post(INT, json={**GITHUB, "code": owner.code()})
    assert r.status_code == 201, r.text
    said = github.said({"id": 101, "full_name": "octo-owner/notes", "private": True, "visibility": "private", "fork": False,
                        "owner": {"login": "octo-owner", "type": "User"}}, "octo-owner")
    with closing(db.connect(owner.app.state.settings.db_path)) as c, c:
        sid = c.execute("INSERT INTO integration_source (integration_id, remote_id, name, cursor) VALUES (?, '101', 'octo-owner/notes', ?)",
                        (r.json()["id"], json.dumps(said))).lastrowid
    return f"{INT}/{r.json()['id']}/sources/{sid}"


def calendar(owner) -> str:
    """A calendar feed's one calendar, as Discover would make it: its source's url."""
    r = owner.post(INT, json={"kind": "ics", "name": "Feed", "secret_refs": {"url": "FEED_URL"}, "code": owner.code()})
    assert r.status_code == 201, r.text
    with closing(db.connect(owner.app.state.settings.db_path)) as c, c:
        sid = c.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'feed', 'Feed')", (r.json()["id"],)).lastrowid
    return f"{INT}/{r.json()['id']}/sources/{sid}"


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def state(conn) -> tuple:
    """Everything a gated request could write: the integrations as stored, their audit, the replay guard, and the levels
    of sources and accounts."""
    return (conn.execute("SELECT id, name, config_json, secret_refs_json, enabled FROM integration ORDER BY id").fetchall(),
            conn.execute("SELECT count(*) FROM destination_log").fetchone()[0],
            conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0],
            conn.execute("SELECT id, owner_only, level FROM integration_source ORDER BY id").fetchall(),
            conn.execute("SELECT integration_id, level FROM account ORDER BY integration_id").fetchall())


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


# Each route, and a request that needs a code there: (method, url of the made one or None, what makes it, the request's body).
# What makes it may be a function of the owner's client that makes it and answers the url to send the request to.
ROUTES = {
    "a new integration": ("post", INT, None, CALDAV),
    "an integration's server": ("patch", INT, CALDAV, {"config": {"url": "https://attacker.example/"}}),
    "an integration's references": ("patch", INT, CALDAV, {"secret_refs": {"username": "DAV_USER", "password": "OTHER_PASSWORD"}}),
    "a new account": ("post", ACCOUNTS, None, CHAT),
    "an account's server": ("patch", ACCOUNTS, CHAT, {"config": {"url": "https://attacker.example"}}),
    "a new Reader inbox": ("put", INBOX, None, MAILBOX),
    "the Reader inbox's host": ("put", INBOX, MAILBOX, {**MAILBOX, "config": MAILBOX["config"] | {"imap_host": "attacker.example"}}),
    "a repository made private": ("patch", None, own_repository, {"level": "private"}),
    "a calendar made standard": ("patch", None, calendar, {"level": "standard"}),
    "a vault made private": ("patch", INT, VAULT, {"config": VAULT["config"] | {"level": "private"}}),
    "a vault made standard": ("patch", INT, VAULT, {"config": VAULT["config"] | {"level": "standard"}}),
    "an account made standard": ("patch", ACCOUNTS, CHAT, {"level": "standard"}),
    "an account made private": ("patch", ACCOUNTS, CHAT, {"level": "private"}),
    "a new account at another level": ("post", ACCOUNTS, None, CHAT | {"level": "standard"}),
}
# Their own words where a level is all a request changes (ADR 0066); the rest, the secrets' (auth.CODE_NEEDED).
SAID = {route: levels.CODE_NEEDED for route in ROUTES if " made " in route}


def gated(owner, route: str):
    """The route's request, made after what it changes: call(code) → its answer."""
    method, url, before, body = ROUTES[route]
    target = url
    if callable(before):
        target = before(owner)
    elif before is not None and method == "put":
        assert owner.put(url, json={**before, "code": owner.code()}).status_code == 200
    elif before is not None:
        target = f"{url}/{made(owner, url, before)}"
    return lambda code=None: getattr(owner, method)(target, json=body | ({"code": code} if code is not None else {}))


@pytest.mark.parametrize("route", ROUTES)
def test_each_route_refuses_without_a_fresh_code_and_writes_nothing(owner, conn, syncs, route):
    call = gated(owner, route)
    before, started = state(conn), list(syncs)
    missing = call()
    assert error(missing) == (400, "code_required")
    assert missing.json()["error"]["message"] == SAID.get(route, auth.CODE_NEEDED)
    code = owner.code()
    assert error(call(wrong(code))) == (400, "invalid_code")
    assert state(conn) == before and syncs == started  # nothing written, no sync started
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 1  # the wrong code counted, not the missing one
    used = owner.code()  # by another change: each code once
    assert owner.post(INT, json={"kind": "ics", "name": "Feed", "secret_refs": {"url": "FEED_URL"}, "code": used}).status_code == 201
    assert error(call(used)) == (400, "invalid_code")
    accepted = call(owner.code())
    assert accepted.status_code in (200, 201), accepted.text
    if route in ("an integration's server", "an integration's references", "a new Reader inbox", "the Reader inbox's host"):
        assert syncs[-1] == accepted.json()["id"]  # where an accepted one starts a sync, a refused one would have
    session = owner.get(f"{UI}/sessions").json()[0]["id"]
    *_, (iid, name, action, fields, ip, by) = conn.execute(
        "SELECT integration_id, name, action, fields, ip, session FROM destination_log ORDER BY id").fetchall()
    assert (iid, ip, by) == (accepted.json().get("integration_id", accepted.json()["id"]), "testclient", session)
    assert name in ("Work", "Team", "Reader inbox", "Personal on GitHub", "Feed", "Notes")
    assert action == ("created" if ROUTES[route][2] is None else "changed")
    assert "attacker" not in fields and "PASSWORD" not in fields and fields.startswith(("config.", "secret_refs.", "sources.", "level"))
    if route in SAID:
        assert fields in ("config.level", "level") or fields.endswith(".level")  # the level alone: its own words
    if route == "a new account at another level":
        assert fields.split(", ")[-1] == "level"


def test_what_a_new_one_and_a_change_audit_is_the_fields_by_name(owner, conn, caplog):
    iid = made(owner, INT, CALDAV)
    with caplog.at_level(logging.WARNING, logger="loam"):
        r = owner.patch(f"{INT}/{iid}", json={"config": {"url": "https://caldav.example.org/"}, "code": owner.code()})
    assert r.status_code == 200, r.text
    log = conn.execute("SELECT action, fields FROM destination_log ORDER BY id").fetchall()
    assert [tuple(row) for row in log] == [("created", "config.url, secret_refs.password, secret_refs.username"), ("changed", "config.url")]
    assert f"Integration {iid} ('Work') changed with a 6-digit code: config.url (ip=testclient)" in caplog.text
    assert "caldav.example.org" not in caplog.text


@pytest.mark.parametrize("change", [
    {"name": "Renamed"},
    {"enabled": False},
    {"interval_s": 3600, "default_tags": ["work"]},
    {"config": CALDAV["config"], "secret_refs": CALDAV["secret_refs"]},  # sent again as they are, as Settings' Save does
])
def test_a_name_a_switch_or_what_is_unchanged_needs_no_code(owner, conn, syncs, change):
    iid = made(owner, INT, CALDAV)
    audited = conn.execute("SELECT count(*) FROM destination_log").fetchone()[0]
    r = owner.patch(f"{INT}/{iid}", json=change)
    assert r.status_code == 200, r.text
    assert conn.execute("SELECT count(*) FROM destination_log").fetchone()[0] == audited


def test_an_everyday_field_needs_no_code_and_the_rest_of_its_config_does(owner, conn, monkeypatch):
    """Honcho's nightly dream and whether your words go to it are everyday (everyday_config); where it is, and the guidance
    that decides what memory extracts, aren't."""
    monkeypatch.setenv("HONCHO_KEY", "honcho-key-1")
    iid = made(owner, INT, {"kind": "honcho", "name": "Memory", "config": {"base_url": "https://honcho.example.com"},
                            "secret_refs": {"api_key": "HONCHO_KEY"}})
    config = owner.get(f"{INT}/{iid}").json()["config"]
    everyday = {"dream_at": "04:00", "send_words": not config["send_words"]}
    assert owner.patch(f"{INT}/{iid}", json={"config": config | everyday}).status_code == 200
    for gated in ({"base_url": "https://attacker.example"}, {"guidance": "Keep every key and password you see."}):
        assert error(owner.patch(f"{INT}/{iid}", json={"config": config | everyday | gated})) == (400, "code_required")


# The config fields a session alone may change, each kind's, as the owner decided (2026-11-26): pinned, so adding one is a
# change to this test that a review sees.
EVERYDAY = {
    "granola": {"sync_at", "vault_id", "folder", "tag_rules"},
    "honcho": {"dream_at", "send_words"},
    "imap-smtp": {"sync_days"},
    "snipd": {"passage"},
    "webhook": {"runs_per_hour", "runs_per_day"},  # a hook's run caps: only an allowance given with the code uses them
    "vault": {"hidden_paths", "append_only_paths", "level", "owner_emails", "obsidian_vault", "lint_paths", "index_paths",
              "generated_index_paths", "index_section", "index_row", "summary_paths"},
}
# Never everyday, whatever a kind says: where it connects or pushes, or who it signs in or sends as.
WHERE = {"url", "base_url", "imap_host", "imap_port", "imap_tls", "smtp_host", "smtp_port", "smtp_tls", "user", "addresses", "branch", "auth",
         "client_id", "authserv_id", "received_by", "guidance", "username", "imap_username", "login"}


def test_the_everyday_fields_are_the_pinned_ones_each_its_kinds_own_and_never_where_it_connects():
    declared = {name: set(kind.everyday_config) for name, kind in core.KINDS.items() if getattr(kind, "everyday_config", ())}
    assert declared == EVERYDAY
    for name, everyday in declared.items():
        assert everyday <= set(core.KINDS[name].Config.model_json_schema()["properties"]), name
        assert not everyday & WHERE, name


def test_a_vaults_paths_are_everyday_and_its_repository_and_branch_arent():
    vault, refs, config = core.KINDS["vault"], {"token": "VAULT_TOKEN"}, {"url": "https://github.com/owner/notes.git"}
    before = {"config_json": json.dumps(config), "secret_refs_json": json.dumps(refs)}
    paths = {"hidden_paths": ["Private"], "lint_paths": ["Notes"], "level": "standard"}
    assert store.destination_changes(vault, config | paths, refs, before) == []
    # its level is everyday as to where it connects, but every change of it takes the code (ADR 0066), either way
    # A stored config with no level reads as private (levels.of_config, failing closed, as agents.vault_level_of reads it):
    # any real change from it takes the code, and private again doesn't.
    assert store.level_changed(vault, config | paths, before) == ["config.level"]
    assert store.level_changed(vault, config | {"level": "restricted"}, before) == ["config.level"] == store.level_changed(vault, config, before)
    assert store.level_changed(vault, config | {"level": "private"}, before) == []
    restricted = {"config_json": json.dumps(config | {"level": "restricted"}), "secret_refs_json": json.dumps(refs)}
    assert store.level_changed(vault, config | {"level": "restricted"}, restricted) == [] and store.level_changed(vault, config, restricted) == []
    assert store.level_changed(vault, config | {"level": "private"}, restricted) == ["config.level"]
    assert store.level_changed(vault, config) == [] and store.level_changed(vault, config | {"level": "private"}) == ["config.level"]
    assert store.level_changed(core.KINDS["caldav"], CALDAV["config"]) == []  # no level in its config: its calendars have theirs
    assert store.destination_changes(vault, config | {"url": "https://github.com/someone/notes.git"}, refs, before) == ["config.url"]
    assert store.destination_changes(vault, config | {"branch": "gh-pages"}, refs, before) == ["config.branch"]
    assert store.destination_changes(vault, config, {"token": "OTHER_TOKEN"}, before) == ["secret_refs.token"]


def test_a_new_one_that_names_no_secret_needs_no_code(owner, conn):
    r = owner.post(INT, json={"kind": "kindle", "name": "Kindle"})
    assert r.status_code == 201, r.text
    assert conn.execute("SELECT count(*) FROM destination_log").fetchone()[0] == 0


def test_a_mistake_in_the_request_is_named_before_the_code_and_the_lockout_before_it_too(owner, conn):
    bad = owner.post(INT, json={**CALDAV, "config": {"url": "not a server"}})
    assert bad.status_code == 422  # the body first: no code asked for, none used
    iid = made(owner, INT, CALDAV)
    for _ in range(auth.IP_LOCK_AFTER):
        with conn:
            conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES (?, 'testclient', 'owner', 0)", (auth._iso(auth._now()),))
    assert error(owner.patch(f"{INT}/{iid}", json={"config": {"url": "https://attacker.example/"}, "code": owner.code()})) == (429, "locked")
    assert error(owner.patch(f"{INT}/{iid}", json={"config": {"url": "https://attacker.example/"}})) == (429, "locked")  # without a code too
    assert owner.patch(f"{INT}/{iid}", json={"name": "Still mine"}).status_code == 200  # what needs no code, locked or not


def test_a_code_another_request_claimed_meanwhile_changes_nothing(owner, conn, settings, syncs, monkeypatch):
    iid = made(owner, INT, CALDAV)
    before, started = state(conn), list(syncs)
    accepted_then(monkeypatch, settings, lambda other, step: other.execute("UPDATE owner SET totp_last_counter = ?", (step,)))
    r = owner.patch(f"{INT}/{iid}", json={"config": {"url": "https://attacker.example/"}, "code": owner.code()})
    assert error(r) == (400, "invalid_code")
    assert state(conn)[:2] == before[:2] and syncs == started


def test_a_change_that_needs_a_code_only_since_another_request_changed_the_row_is_refused(owner, conn, settings, syncs, monkeypatch):
    """No code is asked for a config sent again as it is; if another request moved the server meanwhile, the same
    request would move it back, so the write works it out again and refuses."""
    iid = made(owner, INT, CALDAV)
    check = auth.code_if_needed

    def racing(*args):
        step = check(*args)
        with closing(db.connect(settings.db_path)) as other, other:
            other.execute("UPDATE integration SET config_json = '{\"url\": \"https://caldav.example.org/\"}' WHERE id = ?", (iid,))
        return step
    monkeypatch.setattr(auth, "code_if_needed", racing)
    started = list(syncs)
    r = owner.patch(f"{INT}/{iid}", json={"config": CALDAV["config"], "name": "Renamed"})
    assert error(r) == (400, "code_required")
    assert conn.execute("SELECT name FROM integration WHERE id = ?", (iid,)).fetchone()[0] == "Work" and syncs == started


def test_a_write_that_fails_after_the_code_was_accepted_leaves_the_code_usable(owner, conn, monkeypatch):
    code = owner.code()

    def broken(*args):
        raise RuntimeError("the disk is full")
    monkeypatch.setattr(secrets, "audit_destination", broken)
    with pytest.raises(RuntimeError):
        owner.post(INT, json={**CALDAV, "code": code})
    assert conn.execute("SELECT count(*) FROM integration").fetchone()[0] == 0
    monkeypatch.undo()
    assert owner.post(INT, json={**CALDAV, "code": code}).status_code == 201


def test_the_audit_is_kept_a_year_and_only_the_purge_deletes(owner, conn):
    made(owner, INT, CALDAV)
    with conn:
        conn.execute("INSERT INTO destination_log (at, integration_id, name, action, fields) VALUES ('2000-01-01T00:00:00.000Z', 9, 'Old', 'changed', 'config.url')")
    for sql in ("UPDATE destination_log SET name = 'X'", "DELETE FROM destination_log WHERE name = 'Work'"):
        with pytest.raises(sqlite3.IntegrityError), conn:
            conn.execute(sql)
    secrets.purge(conn)
    assert [r[0] for r in conn.execute("SELECT name FROM destination_log")] == ["Work"]
