"""Granola (ADR 0021): the `granola` kind's sync against a fake Granola (tests/fake_granola.py: its MCP server and
its authorization server), the login loam holds (sign-in through the public callback, rotation under a lock with a
compare and swap), the nightly schedule, and that no token, code or state shows up anywhere. The parser is checked
against the answers as recorded (tests/fixtures/granola, invented content)."""

import json
import logging
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import fcntl

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import BASE
from fake_granola import ME, NOW, GranolaRemote, meeting_id
from test_integrations import INT, drive, sync
from test_mcp import bearer
from loam import cli, db, granola, logins
from loam.integrations import core, store
from loam.integrations.granola import Granola, meeting, parse_list, parse_meetings

FIXTURES = Path(__file__).parent / "fixtures" / "granola"
CALLBACK = "/ui/api/granola/callback"
EXPIRED = "Granola: the sign-in stopped working; scripts/granola-login.sh signs in again"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def remote(app):
    r = GranolaRemote()
    app.state.integrations.transport = r.transport
    app.state.integrations.clock = lambda: r.now
    return r


@pytest.fixture
def anon(app):
    """A browser without loam's session: Granola's redirect is cross-site, so the SameSite=Strict cookie stays home."""
    return TestClient(app, base_url=BASE)


def at(app, remote, when):
    remote.now = when
    app.state.integrations.clock = lambda: when


def sign_in(app, anon, remote, conn) -> int:
    iid = granola.add(conn)[0]["id"]
    state, code = remote.authorize(granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, app.state.settings.public_url))
    res = anon.get(CALLBACK, params={"state": state, "code": code})
    assert res.status_code == 200 and "signed in to Granola" in res.text, res.text
    return iid


@pytest.fixture
def iid(owner, app, anon, remote, conn):
    """Signed in, discovered, switched on, its first sync done."""
    iid = sign_in(app, anon, remote, conn)
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    return iid


def items(conn) -> dict[str, dict]:
    return {r["remote_key"]: dict(r) | {"data": json.loads(r["data_json"])} for r in conn.execute("SELECT * FROM item")}


def detail(owner, iid):
    return owner.get(f"{INT}/{iid}").json()


# --- reading Granola's answers --------------------------------------------------------------------------------------


def test_the_listing_as_recorded_gives_every_meeting_its_participants_and_the_next_page():
    found, cursor, me, count = parse_list((FIXTURES / "list_meetings.txt").read_text())
    assert [m.id for m in found] == ["11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"]
    assert cursor == "eyJ2ZXJzaW9uIjoxfQ" and me == ME and count == 2
    assert found[1].title == 'Vendor & partner "sync"'  # attribute values are unescaped
    assert found[1].meeting_at == datetime(2026, 10, 26, 15, 0, 55, 866000, tzinfo=UTC)
    assert [p["email"] for p in found[1].people] == [ME, "sam@vendor.example", "robin@partner.example", None]


def test_a_meeting_as_recorded_keeps_every_participant_you_marked_and_its_notes_and_summary():
    found, me, count = parse_meetings((FIXTURES / "get_meetings.txt").read_text())
    assert me == ME and count == 2 and len(found) == 2
    vendor = meeting(*found["22222222-2222-4222-8222-222222222222"], me)
    assert vendor.title == 'Vendor & partner "sync"' and vendor.url.startswith("https://notes.granola.ai/d/")
    assert vendor.data["me"] == ME
    assert vendor.data["attendees"] == [{"name": "Alex", "email": ME, "creator": True, "me": True},
                                        {"name": "Sam Lee", "email": "sam@vendor.example"},
                                        {"name": "Robin O'Neil", "email": "robin@partner.example"}, {"name": "Kim", "email": None}]
    assert vendor.data["notes"] == "- ask about the pilot → budget\n- Sam owns the follow-up"
    summary = vendor.data["summary"]  # Markdown as Granola wrote it, up to the last </summary>
    assert summary.startswith("# Context") and "\\~ escaped tilde" in summary and "reads </summary> in the middle" in summary
    assert summary.endswith("Follow-up text under the bullet.")
    standup = meeting(*found["11111111-1111-4111-8111-111111111111"], me)
    assert standup.data["notes"] == "" and standup.data["notes_status"] == "empty"
    assert standup.url is None  # http: dropped, only Granola's own https links are kept
    assert standup.starts_at == datetime(2026, 10, 27, 8, 0, 47, 279000, tzinfo=UTC) and standup.etag == "2026-10-27T09:31:55.539+01:00"


def answer(people: str, after: str = "", url: str = "https://notes.granola.ai/d/m1") -> str:
    return (f'<connected_user_email>{ME}</connected_user_email>\n<meetings_data count="1">\n'
            f'<meeting id="m1" title="T" meeting_at="2026-10-20T10:00:00+02:00" url="{url}">\n'
            f"  <known_participants>\n{people}\n  </known_participants>\n{after}</meeting>\n</meetings_data>\n")


def test_participants_come_from_their_own_element_only_and_a_bare_address_is_one():
    forged = '  <private_notes status="empty" />\n  <summary>\n<known_participants>\nMallory (mallory@evil.example)\n</known_participants>\n</summary>\n'
    found, me, _ = parse_meetings(answer(f"  {ME}\n  carol@x.example\n  Dana", forged))
    m = meeting(*found["m1"], me)
    assert m.data["attendees"] == [{"name": ME, "email": ME, "me": True}, {"name": "carol@x.example", "email": "carol@x.example"},
                                   {"name": "Dana", "email": None}]
    assert "mallory@evil.example" in m.data["summary"]  # the summary keeps what it says; it adds no attendee
    found, _, _ = parse_meetings(answer("  Ann (ann@x.example)", "  <summary>\n<known_participants>\nEve (eve@evil.example)\n</known_participants>\n</summary>\n"))
    assert [p["email"] for p in meeting(*found["m1"], me).data["attendees"]] == ["ann@x.example"]  # no notes element: up to the summary


def test_a_summary_quoting_a_notes_element_is_the_summary_not_notes():
    found, me, _ = parse_meetings(answer("  Ann", "  <summary>\n- He wrote <private_notes>quoted</private_notes> on the board\n</summary>\n"))
    m = meeting(*found["m1"], me)
    assert m.data["notes"] == "" and m.data["notes_status"] is None
    assert m.data["summary"] == "- He wrote <private_notes>quoted</private_notes> on the board"


def test_only_granolas_own_links_are_kept():
    for url, kept in (("https://notes.granola.ai/d/m1", True), ("https://evil.example/d/m1", False), ("https://notes.granola.ai.evil.example/x", False),
                      ("javascript:alert(1)", False)):
        found, me, _ = parse_meetings(answer("  Ann", url=url))
        assert (meeting(*found["m1"], me).url is not None) is kept, url


def test_an_answer_of_another_shape_is_an_error_of_its_own():
    for text in ("{}", '<meetings_data count="1">\n<meeting id="../x y" title="t">\n</meeting>\n</meetings_data>'):
        with pytest.raises(core.IntegrationError, match="changed shape") as exc:
            parse_list(text)
        assert not isinstance(exc.value, (core.AuthError, core.ConfigError))


def test_a_listing_that_shows_another_number_than_it_says_is_taken_with_a_warning(app, owner, remote, iid, conn):
    real = remote._list
    remote._list = lambda args: real(args).replace(f'count="{len(remote.meetings)}"', 'count="99"')
    remote.add(9, NOW - timedelta(days=5), title="Still taken")
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "warning" and "said 99 meetings and showed 6" in d["log"][0]["message"] and meeting_id(9) in items(conn)


# --- the sync -------------------------------------------------------------------------------------------------------


def test_signing_in_discovering_and_syncing_keeps_every_meeting_with_its_people(owner, remote, iid, conn):
    assert [s["remote_id"] for s in detail(owner, iid)["sources"]] == ["meetings"]
    kept = items(conn)
    assert sorted(kept) == sorted(remote.meetings) and {r["item_type"] for r in kept.values()} == {"meeting"}
    one = kept[meeting_id(1)]
    assert one["title"] == "Meeting 1" and one["url"] == f"https://notes.granola.ai/d/{meeting_id(1)}"
    assert one["data"]["attendees"] == [{"name": "Alex", "email": ME, "creator": True, "me": True}] and one["data"]["me"] == ME
    assert [c[0] for c in remote.calls].count("get_meetings") == 1  # 5 meetings in one batch
    assert all("max_participants" not in a for _, a in remote.calls)


def test_a_sync_fetches_only_new_changed_and_recent_meetings_and_never_deletes_one(app, owner, remote, iid, conn):
    old = remote.add(9, NOW - timedelta(days=10), title="Older")  # new: fetched
    remote.calls.clear()
    sync(app, iid)
    fetched = [i for name, a in remote.calls if name == "get_meetings" for i in a["meeting_ids"]]
    recent = [m.id for m in remote.meetings.values() if m.at >= NOW - timedelta(days=3)]
    assert sorted(fetched) == sorted(recent + [old.id])  # the last 3 days again (notes still being written), and the new one
    remote.calls.clear()
    sync(app, iid)
    assert sorted(i for name, a in remote.calls if name == "get_meetings" for i in a["meeting_ids"]) == sorted(recent)
    old.title, old.updated = "Older (renamed)", old.updated + timedelta(hours=1)  # edited in Granola
    sync(app, iid)
    assert items(conn)[old.id]["title"] == "Older (renamed)" and detail(owner, iid)["log"][0]["counts"]["updated"] >= 1
    del remote.meetings[old.id]  # gone from Granola (deleted there, or past its 30 days): loam keeps it
    at(app, remote, NOW + timedelta(days=1))
    sync(app, iid)
    assert old.id in items(conn) and detail(owner, iid)["log"][0]["counts"]["deleted"] == 0


def test_meetings_older_than_the_window_stay_and_a_listing_with_nothing_recent_warns(app, owner, remote, iid, conn):
    before = set(items(conn))
    at(app, remote, NOW + timedelta(days=45))  # Granola now lists none of them
    sync(app, iid)
    d = detail(owner, iid)
    assert set(items(conn)) == before and d["health"] == "warning" and "no meeting in the last 20 days" in d["log"][0]["message"]


def test_a_first_sync_too_big_for_one_run_goes_on_a_minute_later_newest_first(owner, app, anon, conn):
    remote = GranolaRemote(count=0)
    for n in range(1, 46):  # 45 meetings over the last 30 days: two pages of the listing, 40 fetched a run
        remote.add(n, NOW - timedelta(hours=15 * n))
    app.state.integrations.transport, app.state.integrations.clock = remote.transport, lambda: NOW
    iid = sign_in(app, anon, remote, conn)
    owner.post(f"{INT}/{iid}/discover")
    owner.patch(f"{INT}/{iid}", json={"enabled": True})
    drive(app, app.state.scheduler.wait_idle())
    first = detail(owner, iid)
    assert first["log"][0]["counts"]["added"] == 40 and first["next_run_at"] == store.now_iso(NOW + timedelta(seconds=core.BEHIND_S))
    assert sorted(items(conn)) == sorted(meeting_id(n) for n in range(1, 41))
    sync(app, iid)
    assert len(items(conn)) == 45
    assert detail(owner, iid)["next_run_at"] == store.now_iso(store.next_daily(NOW, "Europe/Berlin", "19:30"))


def test_sse_answers_and_a_forgotten_session_work_as_json_does(app, owner, remote, iid, conn):
    remote.sse = True
    remote.add(9, NOW - timedelta(days=5), title="Over SSE")
    sync(app, iid)
    assert items(conn)[meeting_id(9)]["title"] == "Over SSE" and detail(owner, iid)["health"] == "ok"
    real = remote._mcp
    forgot = []

    def once(request):  # the session is forgotten after the first tool call: loam opens a new one, once
        if remote.calls and not forgot and json.loads(request.content).get("method") == "tools/call":
            forgot.append(request.headers["mcp-session-id"])
            remote.sessions.discard(forgot[0])
        return real(request)
    remote._mcp = once
    remote.calls.clear()
    sync(app, iid)
    assert forgot and detail(owner, iid)["health"] == "ok"
    remote.forget_sessions = True  # forgotten again and again: an error that retries, not one that needs you
    sync(app, iid)
    assert detail(owner, iid)["health"] == "failing"


def test_a_429_backs_off_and_one_after_progress_keeps_what_was_read(app, owner, remote, iid, conn):
    remote.too_many = 1
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and "HTTP 429" in d["last_error"]
    for n in range(10, 35):  # 25 new, and the last 3 days' again: three batches
        remote.add(n, NOW - timedelta(days=4, hours=n))
    real = remote._mcp

    def second_batch_limited(request):
        if json.loads(request.content).get("params", {}).get("name") == "get_meetings" and any(c[0] == "get_meetings" for c in remote.calls):
            remote.limited.add("get_meetings")
        return real(request)
    remote.calls.clear()
    remote._mcp = second_batch_limited
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "warning" and "too many requests" in d["log"][0]["message"]
    assert d["next_run_at"] == store.now_iso(NOW + timedelta(seconds=core.BEHIND_S))  # the rest in a minute
    assert len(items(conn)) == 5 + 7  # the first batch: the 3 recent meetings and the 7 newest new ones
    remote._mcp, remote.limited = real, set()
    sync(app, iid)
    assert sorted(items(conn)) == sorted(remote.meetings)


def test_an_unknown_protocol_version_fails_and_is_retried_so_an_update_picks_up_on_its_own(app, owner, remote, iid):
    remote.version = "2099-01-01"
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and "protocol version" in d["last_error"] and d["next_run_at"] is not None


def test_discovering_twice_gives_the_same_source_and_an_unchanged_sync_writes_nothing(app, owner, remote, iid, conn):
    first = [(s["id"], s["remote_id"]) for s in detail(owner, iid)["sources"]]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert [(s["id"], s["remote_id"]) for s in detail(owner, iid)["sources"]] == first == [(first[0][0], "meetings")]
    fetched = {r["remote_key"]: r["fetched_at"] for r in conn.execute("SELECT remote_key, fetched_at FROM item")}
    at(app, remote, NOW + timedelta(minutes=5))
    sync(app, iid)
    counts = detail(owner, iid)["log"][0]["counts"]
    assert counts["added"] == counts["updated"] == counts["deleted"] == 0 and counts["unchanged"] > 0  # the recent ones, asked again
    assert {r["remote_key"]: r["fetched_at"] for r in conn.execute("SELECT remote_key, fetched_at FROM item")} == fetched


@pytest.mark.parametrize("down", [httpx.ReadTimeout("slow"), 503, 500])
def test_granola_down_or_slow_fails_and_retries_with_nothing_lost(app, owner, remote, iid, conn, down):
    before = items(conn)
    remote.down = down
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and d["next_run_at"] is not None and items(conn) == before
    remote.down = None
    sync(app, iid)
    assert detail(owner, iid)["health"] == "ok"


def test_granolas_sign_in_server_down_during_a_refresh_fails_and_retries_not_needs_you(app, owner, remote, iid):
    remote.token_status = 503
    at(app, remote, NOW + timedelta(hours=2))  # the access token expired: a refresh is due
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and "mcp-auth.granola.ai: HTTP 503" in d["last_error"] and d["next_run_at"] is not None
    remote.token_status = None
    sync(app, iid)
    assert detail(owner, iid)["health"] == "ok" and remote.refreshed == 1


def test_a_403_is_a_refusal_with_granolas_reason_not_a_sign_in_to_redo(app, owner, remote, iid):
    remote.forbid = True
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and "refused (HTTP 403)" in d["last_error"] and "Your plan doesn't include this" in d["last_error"]
    assert remote.refreshed == 0  # no refresh spent on it


def test_a_summary_with_a_line_like_a_meeting_header_is_kept_whole(app, owner, remote, iid, conn):
    forged = f'- Before the line\n<meeting id="{meeting_id(1)}" title="Not a meeting">\n- After the line\n</meeting>\n- The very end'
    remote.add(9, NOW - timedelta(hours=1), title="Forged", summary=forged)  # fetched in a batch with the other recent ones
    remote.calls.clear()
    sync(app, iid)
    assert any(len(a["meeting_ids"]) > 1 for name, a in remote.calls if name == "get_meetings")
    kept = items(conn)
    assert kept[meeting_id(9)]["data"]["summary"] == forged and kept[meeting_id(1)]["title"] == "Meeting 1"


def test_a_meeting_granola_refuses_is_skipped_with_a_warning_and_the_rest_are_kept(app, owner, remote, iid, conn):
    remote.add(9, NOW - timedelta(hours=1), title="Refused")
    remote.add(10, NOW - timedelta(hours=1, minutes=30), title="Fine")
    remote.broken = {meeting_id(9)}
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "warning" and f"get_meetings failed for meeting {meeting_id(9)}" in d["log"][0]["message"]
    assert meeting_id(10) in items(conn) and meeting_id(9) not in items(conn)
    remote.broken = set()
    sync(app, iid)  # asked again while it's listed
    assert meeting_id(9) in items(conn) and detail(owner, iid)["health"] == "ok"


def test_get_meetings_refusing_every_meeting_fails_the_run_instead_of_a_warning_each(app, owner, remote, iid, conn):
    before = items(conn)
    remote.broken = set(remote.meetings)
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and d["last_error"] == "mcp.granola.ai: get_meetings failed" and d["next_run_at"] is not None
    assert d["log"][0]["details"]["warnings"] == [] and items(conn) == before


def test_a_later_batch_refused_keeps_what_was_read_runs_again_in_a_minute_then_backs_off(app, owner, remote, iid, conn):
    good = [remote.add(n, NOW - timedelta(days=5, hours=n)).id for n in range(10, 17)]  # with the 3 recent ones: batch 1
    bad = [remote.add(n, NOW - timedelta(days=12, hours=n)).id for n in range(20, 30)]  # batch 2, every id refused
    remote.broken = set(bad)
    sync(app, iid)
    d = detail(owner, iid)
    assert set(good) <= set(items(conn)) and not set(bad) & set(items(conn))
    assert d["health"] == "warning" and "get_meetings failed" in d["log"][0]["message"]
    assert d["next_run_at"] == store.now_iso(NOW + timedelta(seconds=core.BEHIND_S))  # behind: once more in a minute
    remote.broken = set(remote.meetings)  # now the first batch is refused too: the run fails and backs off
    sync(app, iid)
    d = detail(owner, iid)
    wait = datetime.fromisoformat(d["next_run_at"].replace("Z", "+00:00")) - NOW
    assert d["health"] == "failing" and timedelta(minutes=50) <= wait <= timedelta(minutes=70)  # the 1 h base, ± 10 %


def test_an_answer_that_doesnt_say_whom_its_for_takes_you_from_the_listing(app, remote, iid, conn):
    remote.anonymous = True
    remote.add(9, NOW - timedelta(hours=1))
    sync(app, iid)
    m = items(conn)[meeting_id(9)]["data"]
    assert m["me"] == ME and m["attendees"][0]["me"] is True


# --- the login -----------------------------------------------------------------------------------------------------


def test_an_access_token_refused_is_refreshed_once_and_a_spent_login_needs_you(app, owner, remote, iid, conn):
    remote.access.clear()  # Granola dropped the access token before its expiry: one refresh, the sync goes on
    remote.add(9, NOW - timedelta(days=5))
    sync(app, iid)
    assert remote.refreshed == 1 and detail(owner, iid)["health"] == "ok" and meeting_id(9) in items(conn)
    remote.refuse = True  # refused again after the refresh: you're needed
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "needs_attention" and d["last_error"] == EXPIRED and d["next_run_at"] is None
    remote.refuse = False
    remote.refresh.clear()  # the refresh token was spent elsewhere (or Granola ended the login)
    at(app, remote, NOW + timedelta(hours=2))  # the access token expired: a refresh is due, and refused
    owner.post(f"{INT}/{iid}/sync")
    drive(app, app.state.scheduler.wait_idle())
    assert detail(owner, iid)["last_error"] == EXPIRED


def test_signing_in_again_puts_a_stopped_integration_back_on_its_schedule(app, owner, anon, remote, iid, conn):
    remote.refresh.clear()
    at(app, remote, NOW + timedelta(hours=2))
    sync(app, iid)
    assert detail(owner, iid)["health"] == "needs_attention"
    registered = remote.registered
    state, code = remote.authorize(granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, app.state.settings.public_url))
    assert remote.registered == registered  # the client is registered once and kept with the login
    assert anon.get(CALLBACK, params={"state": state, "code": code}).status_code == 200
    d = detail(owner, iid)
    assert d["health"] == "ok" and d["last_error"] is None and d["next_run_at"] == store.now_iso(remote.now)
    sync(app, iid)
    assert detail(owner, iid)["health"] == "ok"


def test_a_client_granola_forgot_ends_the_login_and_the_next_sign_in_registers_anew(app, owner, anon, remote, iid, conn):
    remote.clients.clear()
    at(app, remote, NOW + timedelta(hours=2))
    sync(app, iid)
    assert detail(owner, iid)["last_error"] == EXPIRED and granola.held(conn, app.state.fernet) is None
    sign_in(app, anon, remote, conn)
    assert remote.registered == 2


def test_the_callback_takes_its_state_once_within_ten_minutes_and_shows_nothing_of_the_query(app, anon, remote, conn):
    iid = granola.add(conn)[0]["id"]
    state, code = remote.authorize(granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, app.state.settings.public_url))
    res = anon.get(CALLBACK, params={"state": state + "x", "code": code, "evil": "<script>alert(1)</script>"})
    assert res.status_code == 400 and "isn't the sign-in loam started" in unescape(res.text) and "<script>" not in res.text
    assert state not in res.text and code not in res.text
    assert res.headers["cache-control"] == "no-store" and res.headers["referrer-policy"] == "no-referrer"
    assert anon.get(CALLBACK, params={"error": "access_denied", "state": state}).status_code == 400  # still waiting after both
    ok = anon.get(CALLBACK, params={"state": state, "code": code})
    assert ok.status_code == 200 and state not in ok.text and code not in ok.text and ok.headers["cache-control"] == "no-store"
    replay = anon.get(CALLBACK, params={"state": state, "code": code})
    assert replay.status_code == 400 and "no sign-in is waiting" in replay.text
    state, code = remote.authorize(granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, app.state.settings.public_url))
    at(app, remote, remote.now + timedelta(minutes=10))
    late = anon.get(CALLBACK, params={"state": state, "code": code})
    assert late.status_code == 400 and "expired" in late.text
    assert "no sign-in is waiting" in anon.get(CALLBACK, params={"state": state, "code": code}).text  # and it's gone


def test_two_threads_due_a_refresh_refresh_once(app, remote, iid, conn):
    env = app.state.integrations
    at(app, remote, NOW + timedelta(hours=2))
    got, start = [], threading.Barrier(2)

    def take():
        start.wait()
        got.append(granola.access(env, iid))
    threads = [threading.Thread(target=take) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(got) == 2 and got[0] == got[1] and remote.refreshed == 1


def store_login(app, value: dict) -> None:
    """Another holder's write, on a connection of its own."""
    with closing(db.connect(app.state.settings.db_path)) as other:
        logins.put(other, app.state.fernet, granola.LOGIN, value, NOW)


def test_a_login_that_lands_during_a_refresh_wins_and_the_refreshed_one_is_dropped(app, remote, iid, conn):
    fernet = app.state.fernet
    landed = logins.read(conn, fernet, granola.LOGIN)[0] | {"access": "gat-landed-meanwhile", "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    remote.access["gat-landed-meanwhile"] = NOW + timedelta(hours=1)

    def sign_in_meanwhile():  # another thread stores a new login while this refresh is on its way: the compare and swap
        remote.on_token = None
        t = threading.Thread(target=store_login, args=(app, landed))
        t.start()
        t.join()
    remote.on_token = sign_in_meanwhile
    refused = logins.read(conn, fernet, granola.LOGIN)[0]["access"]
    assert granola.access(app.state.integrations, iid, refused) == "gat-landed-meanwhile"
    assert remote.refreshed == 1 and logins.read(conn, fernet, granola.LOGIN)[0]["access"] == "gat-landed-meanwhile"


def test_a_refused_token_already_replaced_spends_no_refresh(app, remote, iid, conn):
    env = app.state.integrations
    old = granola.access(env, iid)
    new = granola.access(env, iid, old)  # Granola refused it: a refresh
    assert new != old and remote.refreshed == 1
    assert granola.access(env, iid, old) == new and remote.refreshed == 1  # another caller refused the old one too: no second


def test_a_refresh_waits_for_another_process_holding_the_login(app, remote, iid, conn, settings):
    at(app, remote, NOW + timedelta(hours=2))  # a refresh is due
    got: list[str] = []
    with open(Path(settings.db_path).resolve().parent / f"granola-{iid}.lock", "a") as held:  # as another process holds it
        fcntl.flock(held, fcntl.LOCK_EX)
        t = threading.Thread(target=lambda: got.append(granola.access(app.state.integrations, iid)))
        t.start()
        t.join(0.5)
        assert t.is_alive() and remote.refreshed == 0  # waiting: nothing read, nothing spent
    t.join(10)
    assert got and remote.refreshed == 1


def test_a_refresh_refused_because_another_holder_refreshed_first_takes_that_login(app, remote, iid, conn):
    at(app, remote, NOW + timedelta(hours=2))
    mine = logins.read(conn, app.state.fernet, granola.LOGIN)[0]

    def other_process_refreshed():  # its refresh spent the token we hold, and its login is stored
        remote.on_token = None
        remote.refresh.pop(mine["refresh"])
        store_login(app, mine | {"access": "gat-other", "refresh": "grt-other", "expires_at": (remote.now + timedelta(hours=1)).isoformat()})
    remote.on_token = other_process_refreshed
    assert granola.access(app.state.integrations, iid) == "gat-other"


def test_a_login_for_another_integration_counts_as_none(app, owner, anon, remote, iid, conn):
    owner.delete(f"{INT}/{iid}")
    assert remote.signed_out and conn.execute("SELECT COUNT(*) FROM held_secret").fetchone()[0] == 0  # signed out, forgotten
    new = sign_in(app, anon, remote, conn)
    login = logins.read(conn, app.state.fernet, granola.LOGIN)[0]
    logins.put(conn, app.state.fernet, granola.LOGIN, login | {"integration_id": iid}, NOW)  # an old row, say from a backup
    with pytest.raises(core.AuthError, match="holds no login"):
        granola.access(app.state.integrations, new)


def test_no_token_code_or_state_shows_up_in_logs_the_sync_log_answers_or_export(app, owner, anon, remote, iid, conn, caplog):
    caplog.set_level(logging.DEBUG)
    remote.access.clear()
    sync(app, iid)  # a refresh
    remote.refuse = True
    sync(app, iid)  # needs attention
    owner.post(f"{INT}/{iid}/test")
    anon.get(CALLBACK, params={"state": "nope", "code": "code-nope-0123456789"})
    everything = [caplog.text, owner.get(INT).text, owner.get(f"{INT}/{iid}").text, owner.get(f"{INT}/{iid}/log").text,
                  json.dumps(cli.export(conn), default=str)]
    for table in ("integration", "integration_source", "integration_log", "item", "held_secret"):
        everything += [" ".join(str(v) for v in dict(r).values()) for r in conn.execute(f"SELECT * FROM {table}")]
    assert remote.issued
    for text in everything:
        for value in remote.issued:
            assert value not in text


def test_an_agent_gets_404_for_a_meeting_as_for_any_event_that_isnt(app, owner, mint, remote, iid, conn):
    agent = bearer(app, mint("assistant", "read", "write", "calendar")["token"])
    some = next(iter(items(conn).values()))
    assert agent.get(f"/api/v1/events/{some['id']}").status_code == 404
    assert owner.get(f"/ui/api/events/{some['id']}").status_code == 404
    assert all(e["id"] != some["id"] for e in agent.get("/api/v1/events?from=2026-09-01&to=2026-11-01").json()["events"])


def test_the_config_has_no_address_and_takes_only_a_time_of_day(owner, conn):
    iid = granola.add(conn)[0]["id"]
    assert owner.patch(f"{INT}/{iid}", json={"config": {"base_url": "https://evil.example"}}).status_code == 422
    assert owner.patch(f"{INT}/{iid}", json={"config": {"sync_at": "25:00"}}).status_code == 422
    assert owner.post(INT, json={"kind": "granola", "name": "Second", "permission": "read"}).status_code == 422  # one only
    assert owner.patch(f"{INT}/{iid}", json={"permission": "read_write"}).status_code == 422  # it can only read


def test_check_says_who_loam_is_signed_in_as_and_the_tools(app, owner, remote, iid):
    checks = owner.post(f"{INT}/{iid}/test").json()["checks"]
    assert [c["message"] for c in checks] == [f"signed in as {ME}, workspace Someone, plan free",
                                              "tools: get_account_info, get_meeting_transcript, get_meetings, list_meetings, sign_out",
                                              "answers as text"]


def test_rate_limited_tool_answers_are_retryable(app, owner, remote, iid):
    remote.limited.add("list_meetings")
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and "too many requests" in d["last_error"]


# --- the nightly schedule ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("now, expected", [
    (datetime(2026, 10, 24, 17, 30, 5, tzinfo=UTC), datetime(2026, 10, 25, 18, 30, tzinfo=UTC)),  # 19:30 CEST, then 19:30 CET
    (datetime(2027, 3, 27, 18, 31, tzinfo=UTC), datetime(2027, 3, 28, 17, 30, tzinfo=UTC)),  # 19:31 CET, then 19:30 CEST
    (datetime(2026, 10, 25, 1, 30, tzinfo=UTC), datetime(2026, 10, 25, 18, 30, tzinfo=UTC)),  # in the repeated hour
    (datetime(2026, 10, 20, 8, 0, tzinfo=UTC), datetime(2026, 10, 20, 17, 30, tzinfo=UTC)),  # 10:00: the same evening
])
def test_next_daily_is_the_same_wall_clock_time_across_dst(now, expected):
    assert store.next_daily(now, "Europe/Berlin", "19:30") == expected


@pytest.mark.parametrize("at_, now, expected", [
    # 2026-03-29, 02:00 CET becomes 03:00 CEST (01:00Z): a time in the gap is the instant zoneinfo gives it (fold 0),
    # 02:30 at 03:30 CEST, 02:00 at 03:00 CEST, once that night, and moved, not skipped, by a sync in between
    ("02:30", datetime(2026, 3, 29, 0, 0, tzinfo=UTC), datetime(2026, 3, 29, 1, 30, tzinfo=UTC)),  # 01:00 CET
    ("02:30", datetime(2026, 3, 29, 1, 10, tzinfo=UTC), datetime(2026, 3, 29, 1, 30, tzinfo=UTC)),  # 03:10 CEST: tonight's still
    ("02:30", datetime(2026, 3, 29, 1, 30, tzinfo=UTC), datetime(2026, 3, 30, 0, 30, tzinfo=UTC)),  # run: 02:30 CEST tomorrow
    ("02:00", datetime(2026, 3, 29, 0, 59, tzinfo=UTC), datetime(2026, 3, 29, 1, 0, tzinfo=UTC)),  # 01:59 CET: 03:00 CEST
    ("02:59", datetime(2026, 3, 29, 1, 30, tzinfo=UTC), datetime(2026, 3, 29, 1, 59, tzinfo=UTC)),  # 03:30 CEST: 03:59 CEST
    ("03:00", datetime(2026, 3, 29, 0, 30, tzinfo=UTC), datetime(2026, 3, 29, 1, 0, tzinfo=UTC)),
    # 2026-10-25, 03:00 CEST becomes 02:00 CET (01:00Z): a time the clocks go back through is its first instant, once
    ("02:30", datetime(2026, 10, 25, 0, 15, tzinfo=UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC)),  # 02:15 CEST
    ("02:30", datetime(2026, 10, 25, 0, 45, tzinfo=UTC), datetime(2026, 10, 26, 1, 30, tzinfo=UTC)),  # 02:45 CEST
    ("02:30", datetime(2026, 10, 25, 1, 15, tzinfo=UTC), datetime(2026, 10, 26, 1, 30, tzinfo=UTC)),  # 02:15 CET, the second time
    ("02:30", datetime(2026, 10, 25, 1, 45, tzinfo=UTC), datetime(2026, 10, 26, 1, 30, tzinfo=UTC)),  # 02:45 CET
    ("02:00", datetime(2026, 10, 25, 0, 0, tzinfo=UTC), datetime(2026, 10, 26, 1, 0, tzinfo=UTC)),  # 02:00 CEST itself
    ("02:00", datetime(2026, 10, 25, 1, 0, tzinfo=UTC), datetime(2026, 10, 26, 1, 0, tzinfo=UTC)),  # 02:00 CET, the second time
    ("03:00", datetime(2026, 10, 25, 1, 30, tzinfo=UTC), datetime(2026, 10, 25, 2, 0, tzinfo=UTC)),  # 02:30 CET: 03:00 CET
])
def test_next_daily_is_the_first_instant_of_that_wall_clock_time_after_now_across_dst(at_, now, expected):
    assert store.next_daily(now, "Europe/Berlin", at_) == expected


DST_WEEKENDS = {  # each zone's own, the Saturday before: north, south, and Santiago's change at midnight
    "Europe/Berlin": (datetime(2026, 3, 28, tzinfo=UTC), datetime(2026, 10, 24, tzinfo=UTC)),
    "America/New_York": (datetime(2026, 3, 7, tzinfo=UTC), datetime(2026, 10, 31, tzinfo=UTC)),
    "Australia/Sydney": (datetime(2026, 4, 4, tzinfo=UTC), datetime(2026, 10, 3, tzinfo=UTC)),
    "America/Santiago": (datetime(2026, 4, 4, tzinfo=UTC), datetime(2026, 9, 5, tzinfo=UTC)),
}


@pytest.mark.parametrize("tz", DST_WEEKENDS)
def test_next_daily_is_always_after_now_within_a_day_and_an_hour_and_a_run_then_waits_a_night(tz):
    for start in DST_WEEKENDS[tz]:
        for step in range(3 * 24 * 12):  # every 5 minutes for 3 days
            now = start + timedelta(minutes=5 * step)
            for at_ in ("00:00", "00:30", "01:30", "02:00", "02:30", "02:59", "03:00", "19:30", "23:59"):
                run = store.next_daily(now, tz, at_)
                assert now < run <= now + timedelta(hours=25), (now, at_)
                assert store.next_daily(run, tz, at_) >= run + timedelta(hours=23), (now, at_)
                # no night between the last run and the next one is skipped, and the two agree (the dream's last_daily)
                assert store.next_daily(store.last_daily(now, tz, at_), tz, at_) == run, (now, at_)


def test_sync_now_at_ten_leaves_the_nightly_run_at_half_past_seven(app, owner, remote, iid):
    at(app, remote, datetime(2026, 10, 20, 8, 0, tzinfo=UTC))  # 10:00 in Berlin
    owner.post(f"{INT}/{iid}/sync")
    drive(app, app.state.scheduler.wait_idle())
    assert detail(owner, iid)["next_run_at"] == store.now_iso(datetime(2026, 10, 20, 17, 30, tzinfo=UTC))
    at(app, remote, datetime(2026, 10, 20, 17, 30, 20, tzinfo=UTC))  # the nightly run itself
    assert drive(app, app.state.scheduler.tick()) == [iid]
    drive(app, app.state.scheduler.wait_idle())
    assert detail(owner, iid)["next_run_at"] == store.now_iso(datetime(2026, 10, 21, 17, 30, tzinfo=UTC))


# --- the CLI ---------------------------------------------------------------------------------------------------------------


def test_add_granola_is_safe_to_run_again(conn):
    row, what = granola.add(conn)
    assert what == "added" and row["interval_s"] == 3600 and json.loads(row["config_json"]) == {"sync_at": "19:30", "vault_id": None, "folder": "Transcripts", "tag_rules": []} and not row["enabled"]
    assert granola.add(conn)[1] == "unchanged" and granola.add(conn, "19:45")[1] == "changed"
    row, what = granola.add(conn)  # the script again, without a time: yours stays
    assert what == "unchanged" and json.loads(row["config_json"])["sync_at"] == "19:45"
    assert conn.execute("SELECT COUNT(*) FROM integration WHERE kind = 'granola'").fetchone()[0] == 1


def test_add_granola_files_meetings_in_the_vault_named_by_its_id(conn):
    """No repository address in the code; scripts/vault-add.sh --meetings names the vault it just connected."""
    vault = store.create_integration(conn, kind="vault", name="Meetings", permission="read_write", default_tags=[],
                                     config={"url": "https://github.com/you/Meetings.git"}, secret_refs={"token": "VAULT_PERSONAL_TOKEN"})
    row, what = granola.add(conn, vault_id=vault["id"])
    assert what == "added" and json.loads(row["config_json"])["vault_id"] == vault["id"]
    assert granola.add(conn)[1] == "unchanged"  # without --vault it stays where it was
    with pytest.raises(granola.Invalid, match="isn't a vault"):
        granola.add(conn, vault_id=row["id"])


def test_signing_in_needs_loams_public_address_for_granolas_redirect(app, conn, remote):
    iid = granola.add(conn)[0]["id"]
    with pytest.raises(granola.LoginError, match="LOAM_PUBLIC_URL isn't set"):
        granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, None)


def test_granola_login_prints_the_address_waits_for_the_callback_then_switches_the_source_on(app, anon, remote, conn):
    env = app.state.integrations
    with pytest.raises(granola.LoginError, match="add-granola"):
        granola.sign_in(env, conn, say=lambda line: None)
    iid = granola.add(conn)[0]["id"]
    said: list[str] = []

    def browser(_seconds):  # while the CLI waits, you sign in
        if not said[-1].startswith("done"):
            state, code = remote.authorize(said[0].splitlines()[1])
            anon.get(CALLBACK, params={"state": state, "code": code})
            said.append("done")
    login = granola.sign_in(env, conn, say=said.append, sleep=browser)
    assert login == {"email": ME} and said[0].startswith("Open this address in a browser")
    row = store.get_integration(conn, iid)
    assert row["enabled"] and [s["remote_id"] for s in store.list_sources(conn, iid)] == ["meetings"]
    assert granola.held(conn, app.state.fernet)["email"] == ME
    waited: list[float] = []

    def nobody(seconds):  # nobody signs in; meanwhile a sync refreshes the login loam holds, which isn't a sign-in
        if not waited:
            granola.access(env, iid, granola.access(env, iid))
        waited.append(seconds)
    with pytest.raises(granola.LoginError, match="within 10 minutes"):
        granola.sign_in(env, conn, say=lambda line: None, sleep=nobody)
    assert sum(waited) >= 600 and logins.read(conn, app.state.fernet, granola.SIGNIN) is None
    assert granola.held(conn, app.state.fernet)["email"] == ME  # the login before it stays


def test_the_kind_is_read_only_and_keeps_every_meeting():
    core.check_kind(Granola)
    assert Granola.capabilities == {"read"} and Granola.sync_mode == "delta" and Granola.secret_fields == () and Granola.held_login


def test_a_moved_public_address_registers_anew_before_the_sign_in_and_the_old_client_isnt_used(app, owner, anon, remote, iid, conn):
    """The client keeps the redirect it registered, and Granola takes no other; once LOAM_PUBLIC_URL moves, a
    sign-in registers again with the new redirect first, rather than failing at Granola's page."""
    old = granola._login(conn, app.state.fernet, iid)[0]["client_id"]
    registered = remote.registered
    moved = remote.public_url = "https://planner.example.org"  # LOAM_PUBLIC_URL, as the next start reads it
    url = granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, moved)
    assert remote.registered == registered + 1 and remote.redirects[parse_qs(urlsplit(url).query)["client_id"][0]] == \
        ["https://planner.example.org/ui/api/granola/callback"]
    state, code = remote.authorize(url)  # Granola's page takes it: the new client registered this redirect
    assert anon.get(CALLBACK, params={"state": state, "code": code}).status_code == 200
    login = granola._login(conn, app.state.fernet, iid)[0]
    assert login["client_id"] != old and login["redirect"] == "https://planner.example.org/ui/api/granola/callback"
    url = granola.start(conn, app.state.fernet, iid, remote.transport, remote.now, moved)
    assert remote.registered == registered + 1  # the same address again: kept
