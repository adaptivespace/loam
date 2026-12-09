"""Settings → About's check for a newer release (loam.releases, ADR 0069): versions compared as numbers, actions.txt read
strictly, GitHub asked once a day by a release install only, unauthenticated, within a size cap and a timeout, and a
failed check keeping what the last good one found. GitHub is a fake transport here: no test reaches it."""

import asyncio
import dataclasses
import json
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from test_mcp import bearer
from loam import db, releases
from loam.integrations import core
from loam.integrations.scheduler import Scheduler

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import release  # noqa: E402

RUNNING = "2026.11.1"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
LATEST = f"{releases.API}/repos/adaptivespace/loam/releases/latest"
ASSET = "https://github.com/adaptivespace/loam/releases/download/2026.12.1/actions.txt"
ACTIONS = """2026.12.1
Run ~/loam/install.sh --agents claude-code again: the runner needs a new image.

2026.12.0
Nothing <b>to</b> do but read this.
And this.

2026.11.1
Already done.
"""


@pytest.fixture
def settings(settings):
    """conftest's, as a release install of loam's own repository."""
    return dataclasses.replace(settings, revision=RUNNING)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


class GitHub:
    """api.github.com and github.com's downloads, as a fake transport: `answers` by URL, each a status and a body, or an
    exception to raise. Every request is kept."""

    def __init__(self, tag: str = "2026.12.1", actions: str | bytes | None = ACTIONS):
        assets = [{"name": "compose.yml"}] + ([{"name": "actions.txt"}] if actions is not None else [])
        self.answers: dict[str, object] = {LATEST: (200, json.dumps({"tag_name": tag, "assets": assets, "body": "<script>"}))}
        if actions is not None:
            self.answers[ASSET.replace("2026.12.1", tag)] = (302, "https://release-assets.githubusercontent.com/actions.txt")
            self.answers["https://release-assets.githubusercontent.com/actions.txt"] = (200, actions)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.get(str(request.url), (404, "Not Found"))
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        if status == 302:
            return httpx.Response(302, headers={"Location": body})
        return httpx.Response(status, content=body.encode() if isinstance(body, str) else body)

    def http(self) -> core.HttpClient:
        return core.HttpClient(httpx.MockTransport(self))


def row(conn):
    return dict(conn.execute("SELECT * FROM release_check").fetchone())


# --- versions and actions.txt ----------------------------------------------------------------------------------------


def test_a_version_is_the_release_scripts_own_and_compares_as_numbers():
    assert releases.VERSION.pattern == release.VERSION.pattern  # one form of version, the one scripts/release.py tags
    assert releases.version("2026.11.10") > releases.version("2026.11.9") > releases.version("2026.09.3")
    assert releases.version("2027.01.0") > releases.version("2026.12.99")
    for no in ("v2026.11.0", "2026.11.01", "2026.13.0", "2026.11", "2026.11.0-rc1", "２０２６.11.0", "abc1234", None, 2026):
        assert releases.version(no) is None, no


def test_only_a_repository_on_github_is_asked():
    assert releases.repository("https://github.com/adaptivespace/loam") == "adaptivespace/loam"
    assert releases.repository("https://GitHub.com/a-fork/loam.git") == "a-fork/loam"
    for no in ("https://gitlab.com/someone/loam", "https://github.com/someone", "https://github.com/someone/loam/tree/main",
               "https://github.com/someone/..", "https://github.com:8443/someone/loam", "https://evil.example/github.com/a/b"):
        assert releases.repository(no) is None, no


def test_actions_txt_is_read_as_its_blocks_newest_first():
    assert releases.parse(ACTIONS) == [
        ("2026.12.1", ["Run ~/loam/install.sh --agents claude-code again: the runner needs a new image."]),
        ("2026.12.0", ["Nothing <b>to</b> do but read this.", "And this."]),  # text, never markup: the web shows it as it is
        ("2026.11.1", ["Already done."])]
    assert releases.parse("\r\n2026.12.0\r\n  A step.  \r\n\r\n\r\n2026.11.0\r\n") == [("2026.12.0", ["A step."]), ("2026.11.0", [])]
    assert releases.parse("") == releases.parse("\n \n") == []
    for bad, said in (("A step first.\n2026.12.0", "doesn't start with a version"), ("2026.11.0\n\n2026.12.0", "newest first"),
                      ("2026.12.0\na\n\n2026.12.0\nb", "newest first"), ("2026.12.0\n\nv2026.11.0\nx", "doesn't start with a version"),
                      ("2026.12.1\nA step.\n2026.12.0\nAnother.", "an empty line is missing")):
        with pytest.raises(ValueError, match=said):
            releases.parse(bad)


def test_the_steps_are_those_after_the_running_version_up_to_the_latest_oldest_first():
    blocks = releases.parse(ACTIONS)
    assert releases.between(blocks, "2026.11.1", "2026.12.1") == [
        {"version": "2026.12.0", "steps": ["Nothing <b>to</b> do but read this.", "And this."]},
        {"version": "2026.12.1", "steps": ["Run ~/loam/install.sh --agents claude-code again: the runner needs a new image."]}]
    assert releases.between(blocks, "2026.12.0", "2026.12.0") == []
    assert releases.between(blocks, "2026.11.0", "2026.12.0")[0]["version"] == "2026.11.1"


# --- the check --------------------------------------------------------------------------------------------------------


def test_a_check_asks_github_unauthenticated_and_keeps_the_latest_and_its_steps(conn, settings):
    github = GitHub()
    releases.check(conn, settings, NOW, github.http())
    assert [str(r.url) for r in github.requests] == [LATEST, ASSET, "https://release-assets.githubusercontent.com/actions.txt"]
    assert not any("authorization" in r.headers or "cookie" in r.headers for r in github.requests)
    assert github.requests[0].headers["accept"] == "application/vnd.github+json"
    kept = row(conn)
    assert (kept["checked_at"], kept["ok_at"], kept["error"], kept["latest"]) == ("2026-12-09T12:00:00.000Z",) * 2 + (None, "2026.12.1")
    assert [b[0] for b in json.loads(kept["actions"])] == ["2026.12.1", "2026.12.0", "2026.11.1"]


def test_a_release_without_actions_txt_has_no_steps_and_isnt_asked_for_it(conn, settings):
    github = GitHub(actions=None)
    releases.check(conn, settings, NOW, github.http())
    assert [str(r.url) for r in github.requests] == [LATEST]
    assert (row(conn)["latest"], row(conn)["actions"], row(conn)["error"]) == ("2026.12.1", "[]", None)


@pytest.mark.parametrize(("break_it", "said"), [
    (lambda g: g.answers.update({LATEST: (500, "")}), "api.github.com: HTTP 500"),
    (lambda g: g.answers.update({LATEST: (403, '{"message": "API rate limit exceeded"}')}),
     "GitHub's rate limit for this computer's address was reached (HTTP 403); loam tries again tomorrow"),
    (lambda g: g.answers.update({LATEST: (429, "")}), "GitHub's rate limit for this computer's address was reached (HTTP 429)"),
    # a redirect off GitHub: what it answers is never kept, however well-formed
    (lambda g: g.answers.update({"https://release-assets.githubusercontent.com/actions.txt": (302, "http://169.254.169.254/latest/actions.txt"),
                                 "http://169.254.169.254/latest/actions.txt": (200, "2026.12.1\nRun what the metadata says.")}),
     "github.com: redirected off GitHub"),
    (lambda g: g.answers.update({ASSET: (302, "https://github.com.evil.example/actions.txt"),
                                 "https://github.com.evil.example/actions.txt": (200, "2026.12.1\nRun this.")}), "github.com: redirected off GitHub"),
    (lambda g: g.answers.update({LATEST: (302, "https://evil.example/latest"),
                                 "https://evil.example/latest": (200, json.dumps({"tag_name": "2099.01.0", "assets": []}))}),
     "api.github.com: redirected off GitHub"),
    (lambda g: g.answers.update({LATEST: (404, "")}), "GitHub has no release of adaptivespace/loam"),
    (lambda g: g.answers.update({LATEST: httpx.ConnectTimeout("slow")}), "api.github.com: timed out after 10 s"),
    (lambda g: g.answers.update({LATEST: httpx.ConnectError("no route")}), "api.github.com: connect error"),
    (lambda g: g.answers.update({LATEST: (200, "<html>")}), "an answer loam can't read"),
    (lambda g: g.answers.update({LATEST: (200, json.dumps({"tag_name": "<img src=x>", "assets": []}))}), "isn't a version"),
    (lambda g: g.answers.update({LATEST: (200, " " * (releases.RELEASE_MAX + 1))}), "larger than 1 MB"),
    (lambda g: g.answers.update({"https://release-assets.githubusercontent.com/actions.txt": (200, "x" * (releases.ASSET_MAX + 1))}),
     "larger than 65,536 bytes"),
    (lambda g: g.answers.update({"https://release-assets.githubusercontent.com/actions.txt": (200, b"2026.12.1\n\xff")}), "isn't text"),
    (lambda g: g.answers.update({"https://release-assets.githubusercontent.com/actions.txt": (200, "Do this.\n")}), "start with a version"),
    (lambda g: g.answers.update({ASSET: (404, "")}), "actions.txt of 2026.12.1: HTTP 404"),
])
def test_a_failed_check_says_why_and_keeps_what_the_last_good_one_found(conn, settings, break_it, said):
    releases.check(conn, settings, NOW, GitHub(tag="2026.12.0", actions="2026.12.0\nA step.").http())  # the last good one
    broken = GitHub()
    break_it(broken)
    releases.check(conn, settings, NOW + timedelta(days=1), broken.http())  # never raises
    kept = row(conn)
    assert said in kept["error"]
    assert (kept["checked_at"], kept["ok_at"], kept["latest"]) == ("2026-12-10T12:00:00.000Z", "2026-12-09T12:00:00.000Z", "2026.12.0")
    assert json.loads(kept["actions"]) == [["2026.12.0", ["A step."]]]
    releases.check(conn, settings, NOW + timedelta(days=2), GitHub().http())  # working again: the error goes
    assert (row(conn)["error"], row(conn)["latest"]) == (None, "2026.12.1")


def test_a_check_of_a_source_off_github_asks_nothing_and_says_so(conn, settings):
    github = GitHub()
    releases.check(conn, dataclasses.replace(settings, source_url="https://codeberg.org/someone/loam"), NOW, github.http())
    assert github.requests == [] and "isn't a repository on github.com" in row(conn)["error"]


def test_a_check_is_due_once_a_day_on_a_release_install_of_a_github_repository_while_its_on(conn, settings):
    assert releases.due(conn, settings, NOW)  # none yet: at the first tick
    releases.check(conn, settings, NOW, GitHub(actions=None).http())
    assert not releases.due(conn, settings, NOW + timedelta(hours=23, minutes=59))
    assert releases.due(conn, settings, NOW + timedelta(days=1))
    assert releases.due(conn, settings, NOW - timedelta(days=1))  # the clock set back a day: never stuck
    with db.write(conn):
        conn.execute("UPDATE release_check SET enabled = 0")
    assert not releases.due(conn, settings, NOW + timedelta(days=2))
    with db.write(conn):
        conn.execute("UPDATE release_check SET enabled = 1, checked_at = NULL")
    for checkout in (dataclasses.replace(settings, revision=None), dataclasses.replace(settings, revision="0123abc" * 5 + "01234"),
                     dataclasses.replace(settings, source_url="https://codeberg.org/someone/loam")):
        assert not releases.checks(checkout) and not releases.due(conn, checkout, NOW)


def test_the_scheduler_checks_when_its_due_and_a_checkout_never_asks(app, conn, settings):
    github = GitHub()
    app.state.integrations.transport = httpx.MockTransport(github)
    sched = Scheduler(app.state.integrations)

    async def ticks(*times):
        for t in times:
            await sched.tick(t)
            await sched.wait_idle()

    asyncio.run(ticks(NOW, NOW + timedelta(minutes=1), NOW + timedelta(hours=12)))
    assert len([r for r in github.requests if str(r.url) == LATEST]) == 1 and row(conn)["latest"] == "2026.12.1"
    asyncio.run(ticks(NOW + timedelta(days=1)))
    assert len([r for r in github.requests if str(r.url) == LATEST]) == 2

    app.state.integrations.settings = dataclasses.replace(settings, revision=None)
    asyncio.run(ticks(NOW + timedelta(days=3)))
    assert len([r for r in github.requests if str(r.url) == LATEST]) == 2


# --- Settings → About --------------------------------------------------------------------------------------------------


def test_about_shows_a_newer_release_its_page_and_the_steps_since_this_one(app, owner, conn, settings):
    assert owner.get("/ui/api/release").json() == {
        "release": True, "repository": "adaptivespace/loam", "check": True, "checked_at": None, "error": None, "ok_at": None,
        "newer": None, "timezone": "Europe/Berlin",
        "update": {"one_click": False, "running": False, "asked": None, "asked_at": None, "status": None, "status_at": None}}
    releases.check(conn, settings, NOW, GitHub().http())
    newer = owner.get("/ui/api/release").json()["newer"]
    assert newer == {"version": "2026.12.1", "url": "https://github.com/adaptivespace/loam/releases/tag/2026.12.1",
                     "steps": [{"version": "2026.12.0", "steps": ["Nothing <b>to</b> do but read this.", "And this."]},
                               {"version": "2026.12.1", "steps": ["Run ~/loam/install.sh --agents claude-code again: the runner "
                                                                  "needs a new image."]}]}
    # updated to it: nothing newer, from what the same check found
    app.state.settings = dataclasses.replace(settings, revision="2026.12.1")
    assert owner.get("/ui/api/release").json()["newer"] is None
    # a fork's release page is the fork's
    app.state.settings = dataclasses.replace(settings, source_url="https://github.com/a-fork/loam")
    assert owner.get("/ui/api/release").json()["newer"]["url"] == "https://github.com/a-fork/loam/releases/tag/2026.12.1"


def test_the_check_is_yours_to_switch_off_and_no_agents_see_it(app, owner, conn, settings, mint):
    releases.check(conn, settings, NOW, GitHub().http())
    off = owner.put("/ui/api/release", json={"check": False}).json()
    assert (off["check"], off["newer"]) == (False, None)  # off: what it found isn't shown as news
    assert row(conn)["enabled"] == 0 and not releases.due(conn, settings, NOW + timedelta(days=5))
    assert owner.put("/ui/api/release", json={"check": True}).json()["newer"]["version"] == "2026.12.1"
    for body in ({}, {"check": "maybe"}, {"check": True, "latest": "2099.01.0"}):
        assert owner.put("/ui/api/release", json=body).status_code == 422, body
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.get("/api/v1/release").status_code == 404 and agent.put("/api/v1/release", json={"check": False}).status_code == 404
    assert owner.get("/ui/api/release").json()["check"] is True


def test_a_checkout_says_so_and_has_nothing_newer(app, owner, conn, settings):
    releases.check(conn, settings, NOW, GitHub().http())  # found while it was a release install
    app.state.settings = dataclasses.replace(settings, revision="0123abc" * 5 + "01234")
    answer = owner.get("/ui/api/release").json()
    assert (answer["release"], answer["newer"]) == (False, None)


# --- One-click updates (ADR 0070) ---------------------------------------------------------------------------------------

UPDATE = "/ui/api/release/update"


def watcher_looked(conn, settings, minutes_ago: float = 0) -> str | None:
    """`loam update-take` as the host's watcher runs it, `minutes_ago`."""
    return releases.take(conn, settings, datetime.now(UTC) - timedelta(minutes=minutes_ago))


def test_the_button_shows_only_for_a_newer_release_with_no_steps_while_the_watcher_looks(app, owner, conn, settings):
    releases.check(conn, settings, NOW, GitHub(actions=None).http())
    update = owner.get("/ui/api/release").json()["update"]
    assert update == {"one_click": False, "running": False, "asked": None, "asked_at": None, "status": None, "status_at": None}  # never looked
    for minutes, fresh in ((0, True), (10.5, True), (11.5, False)):  # every 5 minutes: one missed run keeps it, two don't
        assert watcher_looked(conn, settings, minutes) is None
        assert owner.get("/ui/api/release").json()["update"]["one_click"] is fresh, minutes
    watcher_looked(conn, settings)
    releases.check(conn, settings, NOW, GitHub().http())  # steps by hand since this version: a terminal's
    assert owner.get("/ui/api/release").json()["update"]["one_click"] is False
    releases.check(conn, settings, NOW, GitHub(tag=RUNNING, actions=None).http())  # nothing newer
    assert owner.get("/ui/api/release").json()["update"]["one_click"] is False


def test_a_click_asks_for_a_fresh_code_and_the_watcher_takes_it_once(app, owner, conn, settings, mint, monkeypatch, capsys):
    from loam import cli
    releases.check(conn, settings, NOW, GitHub(actions=None).http())
    watcher_looked(conn, settings)
    assert owner.post(UPDATE, json={"version": "2026.12.1", "code": "000000"}).json()["error"]["code"] == "invalid_code"
    code = owner.code()
    refused = owner.post(UPDATE, json={"version": "2026.12.2", "code": code})  # only the version About shows
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_newer"
    asked = owner.post(UPDATE, json={"version": "2026.12.1", "code": code})  # the refusal left the code usable
    assert asked.status_code == 200, asked.text
    assert asked.json()["update"]["asked"] == "2026.12.1" and asked.json()["update"]["asked_at"]
    assert owner.post(UPDATE, json={"version": "2026.12.1", "code": code}).json()["error"]["code"] == "invalid_code"  # used
    assert owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()}).status_code == 200  # in place of the one before
    for body in ({"version": "2026.12.1"}, {"version": "2026.12.1", "code": "123456", "repo": "evil/loam"}):
        assert owner.post(UPDATE, json=body).status_code == 422, body
    agent = bearer(app, mint("assistant", "read", "write")["token"])
    assert agent.post("/api/v1/release/update", json={"version": "2026.12.1", "code": "000000"}).status_code == 404

    # The watcher, through docker exec: one line, once; then nothing, exit 0 both times
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    monkeypatch.setenv("LOAM_REVISION", RUNNING)
    capsys.readouterr()
    assert cli.main(["update-take"]) == 0 and capsys.readouterr().out == "2026.12.1\n"
    assert cli.main(["update-take"]) == 0 and capsys.readouterr().out == ""
    update = owner.get("/ui/api/release").json()["update"]
    assert update["asked"] is None and (update["running"], update["one_click"]) == (True, False)  # no button while it runs
    said = owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()})
    assert said.status_code == 409 and said.json()["error"]["code"] == "running"
    with db.write(conn):  # the update took an hour or more: it's over, whatever became of it
        conn.execute("UPDATE release_update SET taken_at = ?", (releases._iso(datetime.now(UTC) - releases.ASKED_FOR),))
    assert owner.get("/ui/api/release").json()["update"]["one_click"] is True
    # A request no longer newer than this loam (updated by hand since) is dropped, not handed out
    owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()})
    monkeypatch.setenv("LOAM_REVISION", "2026.12.1")
    assert cli.main(["update-take"]) == 0 and capsys.readouterr().out == ""
    assert conn.execute("SELECT asked FROM release_update").fetchone()[0] is None


def test_a_request_is_handed_out_for_an_hour_after_the_click_never_later(app, owner, conn, settings):
    releases.check(conn, settings, NOW, GitHub(actions=None).http())
    watcher_looked(conn, settings)
    asked_at = datetime.fromisoformat(owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()}).json()["update"]["asked_at"])
    assert releases.take(conn, settings, asked_at + releases.ASKED_FOR) is None  # a watcher back after a sleep: dropped
    update = owner.get("/ui/api/release").json()["update"]
    assert (update["asked"], update["running"]) == (None, False)
    watcher_looked(conn, settings)  # the one above looked an hour ahead
    assert owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()}).status_code == 200
    assert releases.take(conn, settings, datetime.now(UTC) + timedelta(minutes=59)) == "2026.12.1"


def test_a_click_is_refused_without_a_watcher_with_steps_or_on_a_checkout(app, owner, conn, settings):
    releases.check(conn, settings, NOW, GitHub(actions=None).http())
    watcher_looked(conn, settings, 12)
    said = owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()})
    assert said.status_code == 409 and said.json()["error"]["code"] == "no_watcher"
    watcher_looked(conn, settings)
    releases.check(conn, settings, NOW, GitHub().http())
    said = owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()})
    assert said.status_code == 409 and said.json()["error"]["code"] == "needs_terminal"
    app.state.settings = dataclasses.replace(settings, revision="0123abc" * 5 + "01234")
    said = owner.post(UPDATE, json={"version": "2026.12.1", "code": owner.code()})
    assert said.status_code == 409 and said.json()["error"]["code"] == "checkout"
    assert conn.execute("SELECT asked FROM release_update").fetchone()[0] is None


def test_update_status_keeps_one_plain_line_with_its_time(owner, settings, monkeypatch, capsys):
    from loam import cli
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    assert cli.main(["update-status", "Backing up"]) == 0
    assert cli.main(["update-status", "Failed:\n<b>rolled back</b>\x1b[31m  see ~/loam/update.log\t"]) == 0  # newest replaces
    update = owner.get("/ui/api/release").json()["update"]
    assert update["status"] == "Failed: <b>rolled back</b> [31m see ~/loam/update.log" and update["status_at"]
    assert cli.main(["update-status", "x" * 1000]) == 0
    assert owner.get("/ui/api/release").json()["update"]["status"] == "x" * releases.STATUS_MAX
    assert cli.main(["update-status", " \n\x00"]) == 1 and "a status needs some text" in capsys.readouterr().err
    assert capsys.readouterr().out == ""
