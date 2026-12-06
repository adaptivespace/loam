"""The `github` kind (ADR 0063): one integration per account, its token checked to be that account's,
repositories as sources with who can read each, and a sync that is a health check with ETags; Only me's fresh code and
forks (part 4, 4a). Against tests/fake_github_api.py, never the real GitHub."""

import logging
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from fake_github_api import CLASSIC_TOKEN, OTHER_TOKEN, OWNER_TOKEN, FakeGitHub
from test_integrations import drive, sync
from loam import auth, db, levels
from loam.integrations import core, github, store

INT = "/ui/api/integrations"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
OWNER = {"kind": "github", "name": "Personal on GitHub", "permission": "read", "default_tags": ["personal"],
         "config": {"login": "octo-owner"}, "secret_refs": {"token": "GITHUB_OCTO_OWNER_TOKEN"}}


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def hub(app, monkeypatch) -> FakeGitHub:
    fake = FakeGitHub()
    app.state.integrations.transport = fake.transport
    app.state.integrations.clock = lambda: NOW
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OWNER_TOKEN)
    monkeypatch.setenv("GITHUB_OCTO_OTHER_TOKEN", OTHER_TOKEN)
    return fake


def made(owner, body: dict = OWNER) -> int:
    r = owner.post(INT, json={**body, "code": owner.code()})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def switched_on(owner, app, iid: int, *names: str) -> dict:
    """Discovered, the named repositories switched on, enabled and its first sync done: the integration's detail."""
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    for s in owner.get(f"{INT}/{iid}").json()["sources"]:
        if s["name"] in names:
            assert owner.patch(f"{INT}/{iid}/sources/{s['id']}", json={"visible": True}).status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    return owner.get(f"{INT}/{iid}").json()


def by_name(detail: dict) -> dict:
    return {s["name"]: s for s in detail["sources"]}


def test_one_account_is_its_login_its_token_by_reference_and_api_github_com_only(owner, hub):
    kind = core.KINDS["github"]
    assert kind.secret_fields == ("token",) and kind.interval_s == 300 and kind.capabilities == {"read"}
    assert set(kind.Config.model_json_schema()["properties"]) == {"login"}  # no address (api.github.com, fixed), no reads: the token's
    for config, said in (({"login": "octo-owner", "url": "https://github.example.org/api/v3"}, "config.url"),
                         ({"login": "-octo"}, "config.login"), ({"login": "octo--owner"}, "config.login"), ({}, "config.login")):
        r = owner.post(INT, json={**OWNER, "config": config, "code": owner.code()})
        assert r.status_code == 422 and said in r.json()["error"]["message"], r.text
    iid = made(owner, {**OWNER, "config": {"login": " @octo-owner "}})
    assert owner.get(f"{INT}/{iid}").json()["config"] == {"login": "octo-owner"}
    assert owner.get(f"{INT}/{iid}").json()["interval_s"] == 300  # every 5 minutes unless you say otherwise


def test_making_one_or_changing_its_login_or_token_needs_a_code_and_its_tag_interval_and_switching_repositories_on_dont(owner, app, hub, conn):
    r = owner.post(INT, json=OWNER)
    assert (r.status_code, r.json()["error"]["code"]) == (400, "code_required")
    iid = made(owner)
    for change in ({"config": {"login": "octo-other"}}, {"secret_refs": {"token": "GITHUB_OCTO_OTHER_TOKEN"}}):
        r = owner.patch(f"{INT}/{iid}", json=change)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "code_required"), change
    audited = conn.execute("SELECT count(*) FROM destination_log").fetchone()[0]
    for change in ({"default_tags": ["work"]}, {"interval_s": 900}, {"name": "Mine"}, {"config": {"login": "octo-owner"}}):
        assert owner.patch(f"{INT}/{iid}", json=change).status_code == 200, change
    switched_on(owner, app, iid, "octo-owner/notes")
    assert conn.execute("SELECT count(*) FROM destination_log").fetchone()[0] == audited
    assert store.destination_changes(core.KINDS["github"], {"login": "octo-other"}, OWNER["secret_refs"],
                                     conn.execute("SELECT * FROM integration WHERE id = ?", (iid,)).fetchone()) == ["config.login"]


def test_test_says_whose_token_it_is_and_refuses_another_accounts_or_a_classic_one_in_plain_words(owner, hub, monkeypatch):
    iid = made(owner)
    checks = owner.post(f"{INT}/{iid}/test").json()
    assert checks["ok"] and [c["message"] for c in checks["checks"]] == ["The token is octo-owner's; it sees 5 repositories",
                                                                         "It expires on 2027-06-30"]
    hub.expires = "2026-12-01 00:00:00 UTC"
    soon = owner.post(f"{INT}/{iid}/test").json()
    assert not soon["ok"] and soon["checks"][1] == {"ok": False, "message": "It expires on 2026-12-01: make a new one before then"}
    hub.expires = None
    assert owner.post(f"{INT}/{iid}/test").json()["checks"][1]["message"] == "It doesn't expire"
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OTHER_TOKEN)  # the other account's token under this one's name
    wrong = owner.post(f"{INT}/{iid}/test").json()
    assert not wrong["ok"] and wrong["checks"] == [{"ok": False, "message": "the token is octo-other's, not octo-owner's: store"
                                                    " octo-owner's token under this secret's name, or add octo-other as an account of its own"}]
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", CLASSIC_TOKEN)
    classic = owner.post(f"{INT}/{iid}/test").json()
    assert not classic["ok"] and "isn't a fine-grained personal access token" in classic["checks"][0]["message"]
    assert not any(r.headers.get("authorization", "").endswith(CLASSIC_TOKEN) for r in hub.requests)  # never sent
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OWNER_TOKEN.replace("o", "x"))  # revoked, or not the whole token
    revoked = owner.post(f"{INT}/{iid}/test").json()
    assert revoked["checks"][0]["message"].startswith("api.github.com: GitHub refused the token (HTTP 401)")


def test_discover_lists_every_repository_the_token_sees_each_off_by_its_github_id(owner, hub, monkeypatch):
    from fake_github_api import repo
    hub.repos["octo-owner"] += [repo(1000 + n, f"octo-owner/r{n:03}", "public") for n in range(150)]  # two pages
    iid = made(owner)
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    sources = owner.get(f"{INT}/{iid}").json()["sources"]
    assert len(sources) == 155 and not any(s["visible"] for s in sources)
    assert by_name({"sources": sources})["octo-owner/notes"]["remote_id"] == "101"
    hub.find(101)["full_name"] = "octo-owner/journal"  # renamed on GitHub: the same source, its new name
    owner.post(f"{INT}/{iid}/discover")
    assert by_name(owner.get(f"{INT}/{iid}").json())["octo-owner/journal"]["remote_id"] == "101"
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OTHER_TOKEN)
    r = owner.post(f"{INT}/{iid}/discover")
    assert r.status_code == 502 and "the token is octo-other's, not octo-owner's" in r.json()["error"]["message"]


def test_a_sync_asks_with_the_etag_and_only_for_switched_on_repositories_and_records_who_can_read_each(owner, app, hub):
    iid = made(owner)
    detail = switched_on(owner, app, iid, "octo-owner/notes", "octo-owner/site", "example-org/platform")
    assert detail["health"] == "ok" and detail["log"][0]["outcome"] == "ok" and detail["item_count"] == 0
    shown = by_name(detail)
    assert shown["octo-owner/notes"]["status"] == {"visibility": "private", "owner": "octo-owner", "mine": True, "fork": False, "archived": False}
    assert shown["octo-owner/site"]["status"]["visibility"] == "public"
    assert shown["example-org/platform"]["status"]["visibility"] == "internal"
    asked = len(hub.requests)
    sync(app, iid)
    since = hub.requests[asked:]
    assert since[0].url.path == "/user" and sorted(r.url.path for r in since[1:]) == ["/repositories/101", "/repositories/102", "/repositories/103"]
    assert all(r.headers.get("if-none-match") for r in since[1:])  # each repository with its ETag: 304, no rate limit spent
    assert all(s["not_modified"] for s in owner.get(f"{INT}/{iid}").json()["log"][0]["details"]["sources"])
    hub.find(101)["archived"] = True  # changed on GitHub: a new ETag, its answer read
    sync(app, iid)
    assert by_name(owner.get(f"{INT}/{iid}").json())["octo-owner/notes"]["status"]["archived"] is True
    hub.etags = False  # a 200 without an ETag: the old one isn't sent again
    hub.find(101)["archived"] = False
    sync(app, iid)
    hub.etags = True
    asked = len(hub.requests)
    sync(app, iid)
    assert not any(r.headers.get("if-none-match") for r in hub.requests[asked:])
    assert {(r.method, r.url.host, r.url.scheme) for r in hub.requests} == {("GET", "api.github.com", "https")}


def test_a_repositorys_level_is_standard_when_public_private_when_yours_alone_and_you_say_so_and_restricted_otherwise(owner, app, hub, conn):
    iid = made(owner)
    names = ("octo-owner/notes", "octo-owner/site", "example-org/platform", "example-org/infra", "octo-friend/garden")
    detail = switched_on(owner, app, iid, *names)
    shown = by_name(detail)
    assert {n: shown[n]["level"] for n in names} == {"octo-owner/notes": "restricted", "octo-owner/site": "standard",
                                                     "example-org/platform": "restricted", "example-org/infra": "restricted",
                                                     "octo-friend/garden": "restricted"}  # a new one: restricted (ADR 0066)
    assert owner.patch(f"{INT}/{iid}/sources/{shown['octo-owner/notes']['id']}", json={"level": "private", "code": owner.code()}).status_code == 200
    for name, why in (("octo-owner/site", "this one is public on GitHub"), ("example-org/platform", "this one is internal on GitHub"),
                      ("example-org/infra", "this one is example-org's on GitHub"), ("octo-friend/garden", "this one is octo-friend's on GitHub")):
        r = owner.patch(f"{INT}/{iid}/sources/{shown[name]['id']}", json={"level": "private"})
        assert r.status_code == 422 and why in r.json()["error"]["message"], (name, r.text)
    for name in names:  # GitHub decides public; a private repository is never standard (ADR 0063)
        r = owner.patch(f"{INT}/{iid}/sources/{shown[name]['id']}", json={"level": "standard", "code": owner.code()})
        assert r.status_code == 422 and "standard only when it's public on GitHub" in r.json()["error"]["message"], (name, r.text)
    rows = {r["name"]: r for r in conn.execute("SELECT * FROM integration_source WHERE integration_id = ?", (iid,))}
    assert {n: github.level(rows[n]) for n in names} == {"octo-owner/notes": "private", "octo-owner/site": "standard",
                                                         "example-org/platform": "restricted", "example-org/infra": "restricted",
                                                         "octo-friend/garden": "restricted"}
    with conn:  # private on an organization's repository, however it got there: still restricted
        conn.execute("UPDATE integration_source SET level = 'private' WHERE id = ?", (rows["example-org/infra"]["id"],))
    assert github.level(store.get_source(conn, iid, rows["example-org/infra"]["id"])) == "restricted"
    assert github.level({"cursor": None, "level": "private"}) == "restricted"  # not checked yet: restricted, whatever is set
    with conn:  # standard stored on a private one, however it got there: still restricted; on a public one, standard whatever is stored
        conn.execute("UPDATE integration_source SET level = 'standard' WHERE id = ?", (rows["example-org/platform"]["id"],))
        conn.execute("UPDATE integration_source SET level = 'private' WHERE id = ?", (rows["octo-owner/site"]["id"],))
    assert github.level(store.get_source(conn, iid, rows["example-org/platform"]["id"])) == "restricted"
    assert github.level(store.get_source(conn, iid, rows["octo-owner/site"]["id"])) == "standard"


def test_private_goes_back_to_restricted_when_github_says_the_repository_isnt_yours_alone_and_doesnt_come_back(owner, app, hub, conn):
    iid = made(owner)
    notes = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]
    assert owner.patch(f"{INT}/{iid}/sources/{notes['id']}", json={"level": "private", "code": owner.code()}).status_code == 200
    hub.find(101)["private"], hub.find(101)["visibility"] = False, "public"  # made public on GitHub
    sync(app, iid)
    row = store.get_source(conn, iid, notes["id"])
    assert row["level"] == "restricted" and github.level(row) == "standard"
    hub.find(101)["private"], hub.find(101)["visibility"] = True, "private"  # and private again: restricted until you say otherwise
    sync(app, iid)
    assert github.level(store.get_source(conn, iid, notes["id"])) == "restricted"
    hub.find(101)["owner"] = {"login": "example-org", "type": "Organization"}  # transferred to an organization
    assert owner.patch(f"{INT}/{iid}/sources/{notes['id']}", json={"level": "private", "code": owner.code()}).status_code == 200
    sync(app, iid)
    row = store.get_source(conn, iid, notes["id"])
    assert row["level"] == "restricted" and github.level(row) == "restricted"
    other = made(owner, {**OWNER, "name": "Unchecked"})
    assert owner.post(f"{INT}/{other}/discover").status_code == 200
    fresh = by_name(owner.get(f"{INT}/{other}").json())["octo-owner/site"]
    r = owner.patch(f"{INT}/{other}/sources/{fresh['id']}", json={"level": "private"})
    assert r.status_code == 422 and "loam hasn't checked this repository on GitHub yet" in r.json()["error"]["message"]


# --- a repository's level takes a fresh code, either way, and forks (ADR 0066, ADR 0063 part 4) --------------------------


def counter(conn) -> int:
    return conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]


def audits(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT integration_id, name, action, fields, ip, session FROM destination_log ORDER BY id")]


def test_a_repositorys_level_takes_a_fresh_code_in_its_own_words_either_way_and_the_same_level_again_doesnt(owner, app, hub, conn, caplog):
    iid = made(owner)
    sid = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]["id"]
    url, before, last = f"{INT}/{iid}/sources/{sid}", audits(conn), counter(conn)
    missing = owner.patch(url, json={"level": "private"})
    assert (missing.status_code, missing.json()["error"]["code"]) == (400, "code_required")
    assert missing.json()["error"]["message"] == levels.CODE_NEEDED != auth.CODE_NEEDED  # its own words, not the secrets'
    code = owner.code()
    wrong = owner.patch(url, json={"level": "private", "code": f"{(int(code) + 1) % 1_000_000:06d}"})
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (400, "invalid_code")
    assert conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0] == 1  # the wrong code counted, not the missing one
    assert store.get_source(conn, iid, sid)["level"] == "restricted" and audits(conn) == before and counter(conn) == last  # nothing written
    with caplog.at_level(logging.WARNING, logger="loam"):
        r = owner.patch(url, json={"level": "private", "code": code})
    assert r.status_code == 200 and r.json()["level"] == "private", r.text
    assert github.level(store.get_source(conn, iid, sid)) == "private" and counter(conn) > last  # the code's step claimed
    session = owner.get("/ui/api/sessions").json()[0]["id"]
    assert audits(conn) == before + [(iid, "Personal on GitHub", "changed", f"sources.{sid}.level", "testclient", session)]
    assert f"Integration {iid} ('Personal on GitHub') changed with a 6-digit code: sources.{sid}.level (ip=testclient)" in caplog.text
    assert owner.patch(url, json={"level": "private"}).status_code == 200  # private already: nothing changes, no code
    down = owner.patch(url, json={"level": "restricted"})  # down takes one too (every change)
    assert (down.status_code, down.json()["error"]["code"], down.json()["error"]["message"]) == (400, "code_required", levels.CODE_NEEDED)
    down = owner.patch(url, json={"level": "restricted", "code": owner.code()})
    assert down.status_code == 200 and down.json()["level"] == "restricted", down.text
    assert github.level(store.get_source(conn, iid, sid)) == "restricted" and len(audits(conn)) == len(before) + 2


def test_a_change_refused_with_a_level_leaves_the_code_unused(owner, app, hub, conn):
    iid = made(owner)
    sid = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]["id"]
    url, before, last, code = f"{INT}/{iid}/sources/{sid}", audits(conn), counter(conn), owner.code()
    r = owner.patch(url, json={"level": "private", "tags_override": ["9 bad"], "code": code})
    assert r.status_code == 422, r.text
    assert counter(conn) == last and audits(conn) == before and store.get_source(conn, iid, sid)["level"] == "restricted"  # rolled back, the claim with it
    r = owner.patch(url, json={"level": "private", "code": code})
    assert r.status_code == 200 and r.json()["level"] == "private", r.text


def test_a_calendars_level_takes_a_code_its_only_me_stays_free_and_a_repositorys_only_me_is_its_level(owner, app, hub, conn, monkeypatch):
    monkeypatch.setenv("FEED_URL", "https://calendar.example.com/feed.ics")
    cal = made(owner, {"kind": "ics", "name": "Feed", "secret_refs": {"url": "FEED_URL"}})
    with conn:
        sid = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'feed', 'Feed')", (cal,)).lastrowid
    before = audits(conn)
    r = owner.patch(f"{INT}/{cal}/sources/{sid}", json={"owner_only": True})  # "only you write to it": no level
    assert r.status_code == 200 and r.json()["owner_only"] is True and r.json()["level"] == "restricted", r.text
    assert audits(conn) == before
    r = owner.patch(f"{INT}/{cal}/sources/{sid}", json={"level": "standard"})
    assert (r.status_code, r.json()["error"]["code"]) == (400, "code_required")
    r = owner.patch(f"{INT}/{cal}/sources/{sid}", json={"level": "standard", "code": owner.code()})
    assert r.status_code == 200 and r.json()["level"] == "standard", r.text
    assert [a[3] for a in audits(conn)[len(before):]] == [f"sources.{sid}.level"]
    iid = made(owner)
    repo = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]["id"]
    r = owner.patch(f"{INT}/{iid}/sources/{repo}", json={"owner_only": True, "code": owner.code()})
    assert r.status_code == 422 and "A repository has no owner_only switch: its level says who reads it" in r.json()["error"]["message"], r.text


def test_only_a_calendar_and_a_repository_have_a_level_of_their_own(owner, conn):
    vault = made(owner, {"kind": "vault", "name": "Notes", "config": {"url": "https://github.com/octo-owner/notes.git"},
                         "secret_refs": {"token": "VAULT_TOKEN"}})
    with conn:  # its one source, as Discover would make it; its level is the vault's (config.level)
        sid = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'notes', 'Notes')", (vault,)).lastrowid
    assert "level" not in owner.get(f"{INT}/{vault}").json()["sources"][0]
    r = owner.patch(f"{INT}/{vault}/sources/{sid}", json={"level": "private", "code": owner.code()})
    assert r.status_code == 422 and "no level of its own" in r.json()["error"]["message"], r.text


@pytest.mark.parametrize("meanwhile, already, said", [
    # a sync finds it's a fork after the code was asked for: refused in the write, the code unused
    ("UPDATE integration_source SET cursor = json_set(cursor, '$.fork', json('true')) WHERE id = ?", False, (422, None)),
    # private when asked, so no code; back to restricted meanwhile: the same request would now change it, so it needs one
    ("UPDATE integration_source SET level = 'restricted' WHERE id = ?", True, (400, levels.CODE_NEEDED)),
])
def test_a_change_between_the_check_and_the_write_is_caught_in_the_write(owner, app, hub, conn, settings, monkeypatch, meanwhile, already, said):
    iid = made(owner)
    sid = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]["id"]
    url = f"{INT}/{iid}/sources/{sid}"
    if already:
        assert owner.patch(url, json={"level": "private", "code": owner.code()}).status_code == 200
    check, before, last = auth.code_if_needed, audits(conn), counter(conn)

    def racing(*args, **kw):
        step = check(*args, **kw)
        with closing(db.connect(settings.db_path)) as other, other:
            other.execute(meanwhile, (sid,))
        return step
    monkeypatch.setattr(auth, "code_if_needed", racing)
    r = owner.patch(url, json={"level": "private"} | ({} if already else {"code": owner.code()}))
    assert r.status_code == said[0], r.text
    if said[1]:
        assert (r.json()["error"]["code"], r.json()["error"]["message"]) == ("code_required", said[1])
    else:
        assert r.json()["error"]["message"] == "Private is never for a fork: whoever can read the repository it came from can read it"
    assert store.get_source(conn, iid, sid)["level"] == "restricted" and audits(conn) == before and counter(conn) == last


def test_private_is_never_for_a_fork_a_sync_puts_it_back_and_a_fork_set_private_is_restricted(owner, app, hub, conn):
    iid = made(owner)
    sid = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]["id"]
    url = f"{INT}/{iid}/sources/{sid}"
    assert owner.patch(url, json={"level": "private", "code": owner.code()}).status_code == 200
    hub.find(101)["fork"] = True  # GitHub says it's a fork: whoever reads the repository it came from reads it too
    sync(app, iid)
    row = store.get_source(conn, iid, sid)
    assert row["level"] == "restricted" and github.level(row) == "restricted" and github.GitHub.status(row["cursor"])["fork"] is True
    last = counter(conn)
    for body in ({"level": "private"}, {"level": "private", "code": owner.code()}):  # refused before the code: none asked, none used
        r = owner.patch(url, json=body)
        assert r.status_code == 422, r.text
        assert r.json()["error"]["message"] == "Private is never for a fork: whoever can read the repository it came from can read it"
    assert counter(conn) == last and by_name(owner.get(f"{INT}/{iid}").json())["octo-owner/notes"]["status"]["fork"] is True
    with conn:  # private however it got there: still restricted
        conn.execute("UPDATE integration_source SET level = 'private' WHERE id = ?", (sid,))
    assert github.level(store.get_source(conn, iid, sid)) == "restricted"
    assert github.classify({"visibility": "private", "mine": True, "fork": True}, "private") == "restricted"
    assert github.classify({"visibility": "private", "mine": True}, "private") == "restricted"  # whether it's a fork not said: never private
    unsaid = {"id": 1, "full_name": "octo-owner/x", "private": True, "visibility": "private", "owner": {"login": "octo-owner", "type": "User"}}
    assert github.said(unsaid, "octo-owner")["fork"] is True  # GitHub always says; when it doesn't, a fork


def test_a_cursor_from_before_loam_kept_the_fork_is_not_checked_until_the_next_sync_asks_for_it_whole(owner, app, hub, conn):
    iid = made(owner)
    sid = by_name(switched_on(owner, app, iid, "octo-owner/notes"))["octo-owner/notes"]["id"]
    assert owner.patch(f"{INT}/{iid}/sources/{sid}", json={"level": "private", "code": owner.code()}).status_code == 200
    with conn:
        conn.execute("UPDATE integration_source SET cursor = json_remove(cursor, '$.fork') WHERE id = ?", (sid,))
    row = store.get_source(conn, iid, sid)
    assert github.GitHub.status(row["cursor"]) == {} and github.level(row) == "restricted"  # not checked: restricted
    asked = len(hub.requests)
    sync(app, iid)
    repo = [r for r in hub.requests[asked:] if r.url.path == "/repositories/101"]
    assert repo and not any(r.headers.get("if-none-match") for r in repo)  # whole: a 304 would keep the old cursor
    row = store.get_source(conn, iid, sid)
    assert row["level"] == "private" and github.level(row) == "private"  # not a fork: it stays private


@pytest.mark.parametrize("said, seen", [
    ({"private": False, "visibility": "public"}, "public"), ({"private": False}, "public"),
    ({"private": False, "visibility": "internal"}, "internal"), ({"private": True, "visibility": "public"}, "private"),
    ({"visibility": "public"}, "private"), ({}, "private"), ({"private": True, "visibility": "internal"}, "internal"),
    ({"private": "no", "visibility": "public"}, "private")])
def test_github_says_public_only_when_it_says_so_plainly(said, seen):
    assert github._visibility(said) == seen


def test_a_revoked_token_needs_attention_on_that_account_alone(owner, app, hub, monkeypatch):
    mine = made(owner)
    theirs = made(owner, {**OWNER, "name": "Work on GitHub", "default_tags": ["work"], "config": {"login": "octo-other"},
                          "secret_refs": {"token": "GITHUB_OCTO_OTHER_TOKEN"}})
    switched_on(owner, app, mine, "octo-owner/notes")
    switched_on(owner, app, theirs, "example-org/handbook")
    del hub.tokens[OWNER_TOKEN]  # revoked on GitHub
    sync(app, mine)
    sync(app, theirs)
    a, b = owner.get(f"{INT}/{mine}").json(), owner.get(f"{INT}/{theirs}").json()
    assert a["health"] == "needs_attention" and a["next_run_at"] is None
    assert a["last_error"].startswith("api.github.com: GitHub refused the token (HTTP 401)")
    assert b["health"] == "ok"


def test_another_accounts_token_at_a_sync_reads_none_of_its_repositories(owner, app, hub, monkeypatch):
    iid = made(owner)
    switched_on(owner, app, iid, "octo-owner/notes", "octo-owner/site")
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OTHER_TOKEN)  # stored under this account's name by mistake
    asked = len(hub.requests)
    sync(app, iid)
    assert [r.url.path for r in hub.requests[asked:]] == ["/user"]  # asked once, and no repository with it
    d = owner.get(f"{INT}/{iid}").json()
    assert d["health"] == "needs_attention" and "the token is octo-other's, not octo-owner's" in d["last_error"]


def test_a_repository_gone_is_a_warning_and_shared_and_a_used_up_rate_limit_waits_until_it_resets(owner, app, hub, conn):
    iid = made(owner)
    switched_on(owner, app, iid, "octo-owner/notes", "octo-owner/site")
    hub.limited = int(NOW.timestamp()) + 1800
    sync(app, iid)
    d = owner.get(f"{INT}/{iid}").json()
    assert d["health"] == "failing" and "rate limit for this token is used up" in d["last_error"]
    assert datetime.fromisoformat(d["next_run_at"].replace("Z", "+00:00")) >= datetime.fromtimestamp(hub.limited, UTC)
    hub.limited = None
    hub.repos["octo-owner"] = [r for r in hub.repos["octo-owner"] if r["id"] != 101]  # deleted, or taken from the token
    hub.find(102)["archived"] = True
    sync(app, iid)
    d = owner.get(f"{INT}/{iid}").json()
    assert d["health"] == "warning" and d["next_run_at"] is not None  # the account's other repositories go on
    assert d["log"][0]["details"]["warnings"] == ["GitHub doesn't show repository 101 to the token any more: it was deleted, or the"
                                                  " token no longer has it. Give the token the repository again, or switch it off here"]
    shown = by_name(d)
    assert shown["octo-owner/notes"]["status"] == {"gone": True} and shown["octo-owner/site"]["status"]["archived"] is True
    assert github.level(conn.execute("SELECT * FROM integration_source WHERE remote_id = '101'").fetchone()) == "restricted"


def test_a_secondary_rate_limit_waits_a_minute_and_needs_nobody(owner, app, hub):
    iid = made(owner)
    switched_on(owner, app, iid, "octo-owner/notes")
    hub.secondary = True
    sync(app, iid)
    d = owner.get(f"{INT}/{iid}").json()
    assert d["health"] == "failing" and "rate limit for this token is used up (HTTP 403); loam tries again in 60 s" in d["last_error"]
    assert datetime.fromisoformat(d["next_run_at"].replace("Z", "+00:00")) >= NOW + timedelta(seconds=60)


def test_a_redirect_is_never_followed_with_the_token(owner, app, hub):
    iid = made(owner)
    switched_on(owner, app, iid, "octo-owner/notes")
    hub.status = 301
    sync(app, iid)
    d = owner.get(f"{INT}/{iid}").json()
    assert d["health"] == "needs_attention" and "redirected elsewhere (HTTP 301)" in d["last_error"]
    assert {r.url.host for r in hub.requests} == {"api.github.com"}


def test_a_token_that_expires_within_a_week_makes_the_sync_a_warning(owner, app, hub):
    iid = made(owner)
    switched_on(owner, app, iid, "octo-owner/notes", "octo-owner/site")
    hub.expires = "2026-12-01 00:00:00 UTC"
    hub.find(101)["archived"] = hub.find(102)["archived"] = True
    sync(app, iid)
    row = owner.get(f"{INT}/{iid}").json()["log"][0]
    assert row["outcome"] == "warning" and row["details"]["warnings"] == [
        "the token expires on 2026-12-01: make a new one and store it with scripts/github-token.sh --yes octo-owner"]  # once a run


def test_only_the_reads_it_makes_ever_reach_the_api():
    for path in ("/user", "/user/repos", "/repositories/101"):
        github.allowed("GET", path)
    for path in ("/repos/octo-owner/notes/issues", "/user/repos/../../graphql", "/repositories/101/../x", "/repositories/abc", "/graphql"):
        with pytest.raises(github.Unlisted):
            github.allowed("GET", path)


def test_a_call_outside_the_allowlist_is_never_sent(hub):
    sent = []
    transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200, json={}))
    ctx = core.Ctx(config=github.GitHubConfig(login="octo-owner"), secrets=Token(OWNER_TOKEN), http=core.HttpClient(transport),
                   now=NOW, timezone="UTC", warn=lambda message: None)
    api = github.Api(ctx)
    for path in ("/graphql", "/repos/octo-owner/notes/issues/1/comments"):
        with pytest.raises(github.Unlisted):
            api.get(path)
    assert sent == []
    api.get("/user")
    assert [r.url.path for r in sent] == ["/user"]


class Token:
    """A secret accessor with the one token: what ctx.secrets answers."""

    def __init__(self, value: str):
        self.value = value

    def get(self, field: str) -> str:
        return self.value


def test_the_token_is_never_in_the_database_an_answer_or_a_log(owner, app, hub, conn, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    iid = made(owner)
    switched_on(owner, app, iid, "octo-owner/notes")
    owner.post(f"{INT}/{iid}/test")
    del hub.tokens[OWNER_TOKEN]
    sync(app, iid)
    texts = [caplog.text, owner.get(INT).text, owner.get(f"{INT}/{iid}").text, owner.post(f"{INT}/{iid}/test").text]
    for table in ("integration", "integration_source", "integration_log", "destination_log"):
        texts += [" ".join(str(v) for v in dict(r).values()) for r in conn.execute(f"SELECT * FROM {table}")]
    assert not any(OWNER_TOKEN in t for t in texts)
