"""What is fixed once per instance: the domain of the UIDs of the events loam creates, in the database, from its
first start; the settings that keep loam from being one instance's (the public URL, the timezone); and the timezone
Settings stores (ADR 0059), with LOAM_TIMEZONE over it."""

import dataclasses
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, PUBLIC_URL, TIMEZONE, set_up
from test_mcp import bearer
from loam import cli, db, instance
from loam.app import create_app
from loam.config import Settings, StoredZone
from loam.integrations import core, store

ULID = "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        yield c


def test_a_new_database_takes_the_public_urls_host_once_and_for_good(conn):
    db.migrate(conn)
    with pytest.raises(RuntimeError, match="isn't settled"):
        instance.uid_domain(conn)
    assert instance.settle(conn, "https://loam.example.com") == "loam.example.com" == instance.uid_domain(conn)
    assert instance.settle(conn, "https://elsewhere.example") == "loam.example.com"  # loam reached elsewhere later: no event orphaned


def test_a_new_database_without_a_public_url_gets_loam_local(conn):
    db.migrate(conn)
    assert instance.settle(conn, None) == "loam.local"


def written_before_287(conn, uids: list[str], upgrade: bool = True) -> None:
    """A database at migration 48 whose calendar has these UIDs, as loam wrote them before an earlier change; then migrated, unless
    `upgrade` is False (a backup as it was taken)."""
    assert db.migrate(conn, upto=48) == 48
    cal = store.create_integration(conn, kind="caldav", name="Personal", permission="read_write", default_tags=[],
                                   config={"url": "https://caldav.example.com/"}, secret_refs={"username": "U", "password": "P"})
    [source] = store.upsert_sources(conn, cal["id"], [core.SourceInfo("/cal/", "Personal")])
    conn.executemany("INSERT INTO event_writer (source_id, uid, writer_id, written_at) VALUES (?, ?, 0, 'x')",
                     [(source["id"], uid) for uid in uids[1:]])
    conn.executemany("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, ?, 'event', 'Prep', 'h', 'x')",
                     [(source["id"], uid) for uid in uids[:1]])
    conn.commit()
    if upgrade:
        db.migrate(conn)


def test_an_existing_database_keeps_the_domain_its_events_use(conn):
    """Written before an earlier change, when the domain was in the code: read from the events, never from the URL."""
    written_before_287(conn, [f"{ULID}@loam.old.example", f"{ULID[:-1]}T@loam.old.example",
                             "invite-1@calendar.example", "8f4c9d@other.example"])
    assert instance.settle(conn, "https://loam.example.com") == "loam.old.example" == instance.uid_domain(conn)


def test_of_the_domains_its_events_use_the_public_urls_host_wins(conn):
    """A forged invite with a loam-shaped UID can't outvote the instance's own domain."""
    written_before_287(conn, [f"{ULID}@loam.example.com", f"{ULID[:-1]}T@forged.example",
                             f"{ULID[:-1]}V@forged.example"])
    assert instance.settle(conn, "https://loam.example.com") == "loam.example.com"


@pytest.mark.parametrize("public_url", ["https://loam.example.com", None])
def test_a_restored_backup_from_before_the_domain_gets_one_now_or_at_the_next_start(conn, tmp_path, public_url):
    """Without LOAM_PUBLIC_URL (scripts/restore.sh's throwaway container) the restore leaves it to the next start: a new
    database would otherwise be fixed at loam.local."""
    written_before_287(conn, [], upgrade=False)  # no events: only the URL can say
    with closing(db.connect(str(tmp_path / "live.db"))) as live:
        db.migrate(live)
        instance.settle(live, "https://loam.example.com")
        cli.restore(live, str(tmp_path / "t.db"), public_url)
        if public_url is None:
            with pytest.raises(RuntimeError, match="isn't settled"):
                instance.uid_domain(live)
        assert instance.settle(live, "https://loam.example.com") == "loam.example.com"  # the start that follows


def test_the_public_url_and_the_timezone_come_from_the_environment(monkeypatch):
    for name in ("LOAM_PUBLIC_URL", "LOAM_TIMEZONE", "TZ"):
        monkeypatch.delenv(name, raising=False)
    assert (Settings.from_env().public_url, Settings.from_env().timezone) == (None, "UTC")  # nothing of one instance's
    monkeypatch.setenv("TZ", "America/New_York")  # never the clock (compose hands the container .env's)
    assert Settings.from_env().timezone == "UTC"
    monkeypatch.setenv("LOAM_TIMEZONE", "")  # compose's when nothing sets it: not set, so Settings decides
    assert Settings.from_env().env_timezone is None and Settings.from_env().timezone == "UTC"
    for wrong in ("localtime", "europe/berlin"):  # zoneinfo might open them; Settings refuses them, and so does this
        monkeypatch.setenv("LOAM_TIMEZONE", wrong)
        with pytest.raises(ValueError, match=f"LOAM_TIMEZONE='{wrong}' isn't a timezone"):
            Settings.from_env()
    monkeypatch.setenv("LOAM_TIMEZONE", "Europe/Berlin")
    monkeypatch.setenv("LOAM_PUBLIC_URL", "https://loam.example.com/")
    assert (Settings.from_env().public_url, Settings.from_env().timezone) == ("https://loam.example.com", "Europe/Berlin")
    monkeypatch.setenv("LOAM_TIMEZONE", "Mars/Olympus")
    with pytest.raises(ValueError, match="isn't a timezone"):
        Settings.from_env()
    monkeypatch.setenv("LOAM_TIMEZONE", "Europe/Berlin")
    for wrong in ("loam.example.com", "https://owner:secret@loam.example.com", "https://loam.example.com/loam", "https://loam.example.com/?a=1",
                  'https://a"><img src=x>.com', "https://a b.com", "https://loam.example.com:99999", "https://[not:v6]"):
        monkeypatch.setenv("LOAM_PUBLIC_URL", wrong)
        with pytest.raises(ValueError, match="isn't an address"):
            Settings.from_env()
    monkeypatch.setenv("LOAM_PUBLIC_URL", "http://127.0.0.1:8484/")
    assert Settings.from_env().public_url == "http://127.0.0.1:8484"
    for right in ("https://Titan.Example.com:8443", "http://loam-box.local", "http://[::1]:8484", "https://bücher.example", "http://loam_web:8000"):
        monkeypatch.setenv("LOAM_PUBLIC_URL", right)
        assert Settings.from_env().public_url == right


def test_settings_shows_where_loam_is_reached_and_how_it_serves_https(app, owner, mint, settings, monkeypatch):
    """Settings → Setup: the address and the https mode the environment gives, the owner's alone. Neither
    can be changed there: Caddy and the scripts on the host read them from the environment (loam.serve, scripts/lib.sh)."""
    assert owner.get("/ui/api/address").json() == {"public_url": PUBLIC_URL, "https": "off"}
    app.state.settings = dataclasses.replace(settings, public_url=None, https="internal")  # as another start's environment
    assert owner.get("/ui/api/address").json() == {"public_url": None, "https": "internal"}
    assert owner.put("/ui/api/address", json={"public_url": "https://elsewhere.example"}).status_code in (404, 405)  # no write
    assert bearer(app, mint("assistant", "read", "write")["token"]).get("/api/v1/address").status_code == 404
    assert owner.post("/ui/api/auth/logout").status_code == 204
    assert owner.get("/ui/api/address").status_code == 401

    monkeypatch.delenv("LOAM_HTTPS", raising=False)
    assert Settings.from_env().https == "off"
    for mode in ("", "off", "internal", "auto"):  # "": compose's when .env sets none
        monkeypatch.setenv("LOAM_HTTPS", mode)
        assert Settings.from_env().https == (mode or "off")
    monkeypatch.setenv("LOAM_HTTPS", "on")
    with pytest.raises(ValueError, match="LOAM_HTTPS='on' isn't one of off, internal, auto"):
        Settings.from_env()


def stored(settings: Settings) -> str | None:
    with closing(db.connect(settings.db_path)) as conn:
        return conn.execute("SELECT timezone FROM instance").fetchone()[0]


@pytest.fixture
def unset(settings):
    """A loam whose environment sets no zone, and its owner's client: the zone is Settings'."""
    app = create_app(dataclasses.replace(settings, env_timezone=None, stored_timezone=StoredZone()))
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        yield app, set_up(client, app)


def test_loam_timezone_wins_and_settings_shows_it_locked(owner, settings):
    """An instance that sets LOAM_TIMEZONE (the owner's, the tests') keeps its zone: Settings shows it, set by the
    environment, and refuses to change it, storing nothing."""
    assert owner.get("/ui/api/timezone").json() == {"timezone": TIMEZONE, "from_environment": True}
    refused = owner.put("/ui/api/timezone", json={"timezone": "UTC"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "set_by_environment"
    assert "set by LOAM_TIMEZONE" in refused.json()["error"]["message"]
    assert stored(settings) is None and owner.get("/ui/api/me").json()["timezone"] == TIMEZONE


def test_a_zone_saved_in_settings_is_the_clock_at_once_and_after_a_restart(unset, settings):
    """No LOAM_TIMEZONE: UTC until a zone is saved, then that zone, for the session's "today" and the scheduler's
    alike, with no restart; a restart reads it back, and a LOAM_TIMEZONE set later is the clock over it."""
    app, owner = unset
    assert owner.get("/ui/api/timezone").json() == {"timezone": "UTC", "from_environment": False}
    saved = owner.put("/ui/api/timezone", json={"timezone": " Pacific/Auckland "})
    assert saved.status_code == 200 and saved.json() == {"timezone": "Pacific/Auckland", "from_environment": False}
    assert owner.get("/ui/api/me").json()["timezone"] == "Pacific/Auckland"  # the web's "today"
    assert app.state.integrations.settings.timezone == "Pacific/Auckland"  # the scheduler's: the same process, no restart
    assert stored(settings) == "Pacific/Auckland"

    restarted = create_app(dataclasses.replace(app.state.settings, stored_timezone=StoredZone()))
    assert restarted.state.settings.timezone == "Pacific/Auckland"
    pinned = create_app(dataclasses.replace(app.state.settings, env_timezone="Europe/Berlin", stored_timezone=StoredZone()))
    assert pinned.state.settings.timezone == "Europe/Berlin"  # the environment's over the stored one


def test_a_zone_loam_doesnt_know_is_refused_in_plain_words(unset, settings):
    app, owner = unset
    for wrong in ("Mars/Olympus_Mons", "localtime", "europe/berlin", "../../etc/passwd"):
        refused = owner.put("/ui/api/timezone", json={"timezone": wrong})
        assert refused.status_code == 422, wrong
        assert refused.json()["error"]["message"] == (f"“{wrong}” isn't a timezone loam knows: use a name like Europe/Berlin, "
                                                      "America/New_York or UTC")
    assert owner.put("/ui/api/timezone", json={"timezone": ""}).status_code == 422
    assert stored(settings) is None and app.state.settings.timezone == "UTC"


def test_a_stored_zone_this_loam_doesnt_know_stops_the_start_unless_loam_timezone_is_set(settings):
    """A zone saved by a loam with newer zone data, then rolled back: the start says so, as for such a LOAM_TIMEZONE;
    with LOAM_TIMEZONE set, loam starts on it."""
    create_app(settings)
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.execute("UPDATE instance SET timezone = 'Mars/Olympus_Mons'")
    with pytest.raises(ValueError, match="The timezone saved in Settings, 'Mars/Olympus_Mons', isn't one this loam knows"):
        create_app(dataclasses.replace(settings, env_timezone=None, stored_timezone=StoredZone()))
    assert create_app(dataclasses.replace(settings, stored_timezone=StoredZone())).state.settings.timezone == TIMEZONE


def test_the_cli_runs_on_the_zone_settings_stored(monkeypatch, tmp_path):
    """`loam run-now` and the tasks' setups count "today" as the server does: the CLI reads the stored zone as it starts."""
    monkeypatch.delenv("LOAM_TIMEZONE", raising=False)
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setenv("LOAM_DB", str(tmp_path / "t.db"))
    seen = []
    monkeypatch.setitem(cli.COMMANDS, "unlock", (lambda conn, settings, args: seen.append(settings.timezone) or 0, "clear login lockouts"))
    assert cli.main(["unlock"]) == 0
    with closing(db.connect(str(tmp_path / "t.db"))) as conn, db.write(conn):
        conn.execute("UPDATE instance SET timezone = 'Asia/Tokyo'")
    assert cli.main(["unlock"]) == 0
    assert seen == ["UTC", "Asia/Tokyo"]


def test_the_cli_says_what_is_wrong_with_the_settings(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("LOAM_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("LOAM_PUBLIC_URL", "https://loam.example.com/loam")
    assert cli.main(["unlock"]) == 1
    assert capsys.readouterr().err.startswith("loam: LOAM_PUBLIC_URL='https://loam.example.com/loam' isn't an address")


# --- The walkthrough after the account -----------------------------------------------------------------

def steps(client) -> dict:
    return {s["step"]: s["state"] for s in client.get("/ui/api/walkthrough").json()["steps"]}


def test_the_walkthroughs_progress_is_kept_on_the_server_step_by_step(owner):
    """A new account has every step to do, in order, the walkthrough's and then the checklist's own (tests/
    test_setup_calendar.py, test_setup_mail.py, test_setup_reader_inbox.py, test_setup_notes.py,
    test_setup_agents.py, test_backup.py); each step left is kept
    as done or skipped, so a reload or another device goes on at the first still to do, and a step left again later takes
    its new state."""
    assert owner.get("/ui/api/walkthrough").json() == {"steps": [
        {"step": "about_you", "state": None, "walkthrough": True}, {"step": "first_goal", "state": None, "walkthrough": True},
        {"step": "calendar", "state": None, "walkthrough": False}, {"step": "mail", "state": None, "walkthrough": False},
        {"step": "reader_inbox", "state": None, "walkthrough": False}, {"step": "notes", "state": None, "walkthrough": False},
        {"step": "agents", "state": "unavailable", "walkthrough": False},
        {"step": "backups", "state": "unavailable", "walkthrough": False}]}  # no backup folder here (tests/test_backup.py)
    assert owner.put("/ui/api/walkthrough/about_you", json={"state": "skipped"}).json()["steps"][0]["state"] == "skipped"
    assert steps(owner) == {"about_you": "skipped", "first_goal": None, "calendar": None, "mail": None, "reader_inbox": None,
                            "notes": None, "agents": "unavailable", "backups": "unavailable"}
    owner.put("/ui/api/walkthrough/first_goal", json={"state": "done"})
    owner.put("/ui/api/walkthrough/about_you", json={"state": "done"})
    assert steps(owner) == {"about_you": "done", "first_goal": "done", "calendar": None, "mail": None, "reader_inbox": None,
                            "notes": None, "agents": "unavailable", "backups": "unavailable"}

    for path, body in (("about_you", {"state": "later"}), ("never-a-step", {"state": "done"}), ("about_you", {}),
                       ("about_you", {"state": "done", "name": "owner"})):
        assert owner.put(f"/ui/api/walkthrough/{path}", json=body).status_code == 422, (path, body)
    assert steps(owner) == {"about_you": "done", "first_goal": "done", "calendar": None, "mail": None, "reader_inbox": None,
                            "notes": None, "agents": "unavailable", "backups": "unavailable"}


def test_a_first_goal_skipped_is_done_while_any_goal_exists(owner):
    """The owner's decision (2026-11-26): an owner who planned goals on the board isn't asked for a first one. Read from
    the goals at each answer, never stored, so the checklist, its count and the walkthrough agree; a step still to do
    stays so, as Done is the walkthrough's last screen."""
    goal = owner.post("/ui/api/goals", json={"title": "Water the plants", "horizon": "week", "date": "2026-11-23"})
    assert goal.status_code == 201, goal.text
    assert steps(owner) == {"about_you": None, "first_goal": None, "calendar": None, "mail": None, "reader_inbox": None,
                            "notes": None, "agents": "unavailable", "backups": "unavailable"}  # still to do: Done shows as before
    assert owner.put("/ui/api/walkthrough/first_goal", json={"state": "skipped"}).json()["steps"][1]["state"] == "done"
    assert steps(owner)["first_goal"] == "done"
    assert owner.delete(f"/ui/api/goals/{goal.json()['id']}").status_code == 204
    assert steps(owner)["first_goal"] == "skipped"  # no goal left (a deleted one doesn't count): left again


def test_the_walkthrough_is_the_owners_alone(app, owner, mint):
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.get("/api/v1/walkthrough").status_code == 404  # no such route for an agent
    assert agent.put("/api/v1/walkthrough/about_you", json={"state": "done"}).status_code == 404
    assert owner.post("/ui/api/auth/logout").status_code == 204
    assert owner.get("/ui/api/walkthrough").status_code == 401
    assert owner.put("/ui/api/walkthrough/about_you", json={"state": "done"}).status_code == 401


def test_an_instance_set_up_before_the_walkthrough_never_sees_it(conn, tmp_path):
    """Migration 0108: an owner from before it has every step done, so neither the walkthrough nor the checklist shows
    them; a loam with no account yet has every step to do."""
    db.migrate(conn, upto=107)
    conn.execute("INSERT INTO owner (id, username, password_hash, totp_secret_enc, created_at) VALUES (1, 'owner', 'x', 'x', 'x')")
    conn.commit()
    db.migrate(conn)
    assert dict(conn.execute("SELECT step, state FROM walkthrough_step").fetchall()) == {"about_you": "done", "first_goal": "done"}
    with closing(db.connect(str(tmp_path / "new.db"))) as new:
        db.migrate(new)
        assert [s["state"] for s in instance.walkthrough_json(new)["steps"]] == [None] * 6 + ["unavailable"] * 2
