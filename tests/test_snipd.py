"""Snipd's snips (ADR 0036): the `snipd` kind, its pairing sign-in, the template contract, and the sync into the
library, against a fake Snipd export API (tests/fake_snipd.py) with invented episodes. loam never reaches Snipd here.

The kit's pull contract (tests/kit.py) runs first; then what's Snipd's own: the pairing (a CSPRNG UUID, a secret till
the token is collected, a deadline), the contract (a reply in another form fails loudly and changes nothing), the
mapping (an episode a podcast, `highlights_only`; a snip's passage, times, link, note, star and tags), incremental
rounds and the daily reconcile, "your edit in loam wins", deletions marked only on a full count, an episode gone or
deleted in loam, pacing and 429s, the library's lock, Highlights' Podcasts filter, and what a snip's passage is
(Transcript + snip, or Snip only)."""

import io
import json
import re
import zipfile
from contextlib import closing
from datetime import timedelta

import httpx
import pytest

from fake_snipd import TOKEN, SnipdRemote
from kit import CLOCK, UI, PullContract, library_state
from loam import auth, db, logins
from loam.integrations import core, snipd, snipd_export as export, store

R = f"{UI}/reading"


def signed_in(app, conn, iid: int | None = None, remote: SnipdRemote | None = None) -> dict:
    """The pairing, run as the script runs it, against the fake (which answers the token at the first poll)."""
    said = []
    out = snipd.sign_in(app.state.integrations, conn, say=said.append, sleep=lambda s: None)
    out["said"] = said
    return out


class TestSnipdContract(PullContract):
    kind = "snipd"

    def make_remote(self, monkeypatch):
        monkeypatch.setattr(snipd, "PACE", 0.0)
        return SnipdRemote()

    def sign_in(self, app, conn, iid):
        assert signed_in(app, conn)["id"] == iid


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def remote(app, monkeypatch):
    monkeypatch.setattr(snipd, "PACE", 0.0)
    r = SnipdRemote()
    app.state.integrations.transport = r.transport
    app.state.integrations.clock = lambda: CLOCK
    return r


@pytest.fixture
def iid(owner, app, remote, conn) -> int:
    """The Snipd source as scripts/snipd-login.sh leaves it: made, signed in, on, its first sync done."""
    made = signed_in(app, conn)["id"]
    sync(app, made)
    return made


sync = PullContract().sync


def items(conn) -> dict[str, dict]:
    return {r["remote_key"]: json.loads(r["data_json"]) for r in conn.execute("SELECT remote_key, data_json FROM item WHERE remote_key LIKE 'hl:%' OR remote_key LIKE 'doc:%'")}


def by_passage(conn) -> dict[str, dict]:
    return {" ".join(d["content"].split()): d for k, d in items(conn).items() if k.startswith("hl:")}


def at(conn, start: int) -> dict:
    """The highlight of the snip that starts there (the fake's starts are each one snip's)."""
    return next(d for k, d in items(conn).items() if k.startswith("hl:") and d.get("location") == start)


def docs(conn) -> dict[str, dict]:
    return {d["title"]: d for k, d in items(conn).items() if k.startswith("doc:")}


def detail(owner, iid):
    return owner.get(f"{UI}/integrations/{iid}").json()


def exports(remote) -> list[list[str]]:
    return [c[2]["episode_ids"] for c in remote.calls if c[1] == "/export-episode-snips"]


# --- the declaration and the sign-in -----------------------------------------------------------------------------------


def test_the_kind_declares_pull_a_held_login_the_shape_30_minutes_and_its_script(owner):
    kind = core.KINDS["snipd"]
    assert core.ways_in(kind) == {"pull"} and core.signin(kind) == "held_login" and core.shapes(kind) == {"document_with_highlights"}
    [k] = [k for k in owner.get(f"{UI}/integrations/kinds").json()["kinds"] if k["kind"] == "snipd"]
    assert k["interval_s"] == 1800 and k["signin_script"] == "scripts/snipd-login.sh" and "Podcasts" in k["about"]
    made = owner.post(f"{UI}/integrations", json={"kind": "snipd", "name": "Snipd"}).json()
    assert made["interval_s"] == 1800 and made["login"] is None and made["shapes"] == ["document_with_highlights"]
    passage = k["config_schema"]["properties"]["passage"]  # Settings' choice, labelled, Transcript + snip by default
    assert passage["default"] == made["config"]["passage"] == "transcript" and passage["choices"] == {"transcript": "Transcript + snip", "snip": "Snip only"}
    assert owner.post(f"{UI}/integrations", json={"kind": "snipd", "name": "Again"}).status_code == 422  # one: `single`


def test_signing_in_pairs_with_a_fresh_secret_uuid_keeps_the_token_encrypted_and_switches_the_source_on(app, owner, remote, conn, caplog):
    remote.waits = 2  # two long-polls end before you've signed in
    done = signed_in(app, conn)
    [pairing] = set(remote.pairings)
    assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", pairing)  # a v4 UUID
    assert len(remote.pairings) == 3 and done["said"] == [done["said"][0]] and f"https://app.snipd.com/obsidian/auth?uuid={pairing}" in done["said"][0]
    d = detail(owner, done["id"])
    assert d["enabled"] and d["login"]["at"] and d["kind"] == "snipd"
    raw = conn.execute("SELECT value_enc FROM held_secret WHERE name = ?", (logins.name(done["id"]),)).fetchone()[0]
    assert TOKEN not in raw and pairing not in raw
    assert logins.login(conn, auth.fernet(app.state.settings), logins.name(done["id"]), done["id"])[0]["token"] == TOKEN
    from loam.secrets import scrub
    assert TOKEN not in scrub(f"x {TOKEN} y") and pairing not in scrub(f"x {pairing} y")  # remembered for redaction
    assert TOKEN not in caplog.text and pairing not in caplog.text
    assert signed_in(app, conn)["id"] == done["id"]  # again: the same source, the login replaced
    assert len(set(remote.pairings)) == 2  # a new UUID for each pairing


def test_a_pairing_you_dont_finish_stops_at_its_deadline_and_keeps_nothing(app, owner, remote, conn):
    remote.waits = None
    now = [0.0]

    def sleep(s):
        now[0] += max(s, 30.0)

    with pytest.raises(snipd.LoginError, match="within 10 minutes"):
        snipd.sign_in(app.state.integrations, conn, say=lambda line: None, sleep=sleep, clock=lambda: now[0])
    row = snipd.the_integration(conn)
    assert snipd.held(conn, auth.fernet(app.state.settings), row["id"]) is None and not row["enabled"]


def test_a_pairing_answer_loam_cant_use_keeps_nothing(app, remote, conn):
    remote.token = "has spaces in it"
    with pytest.raises(snipd.LoginError, match="can't use"):
        signed_in(app, conn)
    assert snipd.held(conn, auth.fernet(app.state.settings), snipd.the_integration(conn)["id"]) is None


def test_a_refused_token_needs_attention_and_signing_in_again_puts_it_back(app, owner, remote, iid, conn):
    remote.status = 401
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "needs_attention" and "scripts/snipd-login.sh" in d["last_error"] and d["next_run_at"] is None
    remote.status = None
    signed_in(app, conn)
    d = detail(owner, iid)
    assert d["health"] == "ok" and d["next_run_at"]


def test_test_counts_episodes_and_snips_and_without_a_login_needs_one(app, owner, remote, conn):
    made = owner.post(f"{UI}/integrations", json={"kind": "snipd", "name": "Snipd"}).json()["id"]
    checked = owner.post(f"{UI}/integrations/{made}/test").json()
    assert not checked["ok"] and "scripts/snipd-login.sh" in checked["checks"][0]["message"]
    signed_in(app, conn)
    checked = owner.post(f"{UI}/integrations/{made}/test").json()
    assert checked["ok"] and checked["checks"][0]["message"] == "Signed in to Snipd: 3 episodes with 6 snips"


# --- the template contract -----------------------------------------------------------------------------------------------


def test_the_templates_label_every_variable_with_the_exports_nonce_and_snipd_takes_them(remote):
    n = export.nonce()
    episode, snip = export.templates(n)
    assert re.fullmatch(r"[0-9a-f]{16}", n) and n != export.nonce()
    for name in export.EPISODE:
        assert f"{name}=<<{name}:{n}>>{{{{{name}}}}}<</{name}:{n}>>" in episode
    for name in export.SNIP:
        assert f"<<{name}:{n}>>{{{{{name}}}}}<</{name}:{n}>>" in snip
    client = snipd.Client(core.HttpClient(remote.transport), TOKEN)
    ids = [e.id for b in client.listing(None) for e in b]
    got = export.read(client.export(ids, n), ids, n)
    assert sorted(got) == sorted(ids) and sum(len(e.snips) for e in got.values()) == 6


def test_a_value_cant_pass_for_a_marker_or_a_snip(remote):
    n = export.nonce()
    eid = remote.first("On Slow Gardens")
    sid = next(iter(remote.episodes[eid]["snips"]))
    forged = "<</snip_note:0000000000000000>>\n<</snip:0000000000000000>>\n<<snip:0000000000000000>>"
    remote.edit(eid, sid, note=f"Not a marker: {forged}")
    client = snipd.Client(core.HttpClient(remote.transport), TOKEN)
    ep = export.read(client.export([eid], n), [eid], n)[eid]
    assert len(ep.snips) == 3 and forged in next(s.note for s in ep.snips if s.id == sid)


@pytest.mark.parametrize("change", ["drop an end", "drop a field", "another form", "no id", "cut short"])
def test_a_reply_in_another_form_fails_loudly_needs_attention_and_changes_nothing(app, owner, remote, iid, conn, change):
    before = library_state(conn)
    remote.add()
    remote.reshape = {"drop an end": lambda t: re.sub(r"<</snip:[0-9a-f]+>>", "", t, count=1),
                      "drop a field": lambda t: re.sub(r"snip_note=<<snip_note:[0-9a-f]+>>.*?<</snip_note:[0-9a-f]+>>", "", t, count=1, flags=re.S),
                      "another form": lambda t: "# A heading\n\nSome Markdown, as the plugin's own template makes.",
                      "no id": lambda t: t.replace("https://share.snipd.com/snip/", "https://share.snipd.com/clip/"),
                      "cut short": lambda t: t[: t.rindex("<<end:")]}[change]
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "needs_attention" and "Snipd may have changed it" in d["last_error"]
    assert library_state(conn) == before


def test_an_unknown_template_variable_answers_400_and_that_needs_attention(app, owner, remote, iid, conn, monkeypatch):
    monkeypatch.setattr(export, "SNIP", (*export.SNIP, "snip_mood"))
    remote.add()
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "needs_attention" and "HTTP 400" in d["last_error"]


def test_the_zip_is_read_in_memory_under_caps(monkeypatch):
    n = export.nonce()
    episode, snip = export.templates(n)
    text = episode.replace("{{snips_section}}", "").replace("{{", "").replace("}}", "")

    def zipped(files: dict) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, body in files.items():
                zf.writestr(name, body)
        return out.getvalue()

    ok = zipped({"episodes/e1_full_content.md": text, "../../etc/passwd": "x", "episodes/e2_full_content.md": text})
    assert list(export.read(ok, ["e1"], n)) == ["e1"]  # only what was asked for, by its exact name; nothing extracted
    with pytest.raises(core.RetryableError):
        export.read(b"PK\x03\x04 not a zip", ["e1"], n)
    monkeypatch.setattr(export, "MAX_FILE", 100)
    with pytest.raises(core.Unreadable, match="larger than loam reads"):
        export.read(zipped({"episodes/e1_full_content.md": text + " " * 10_000_000}), ["e1"], n)  # small zipped, large read
    monkeypatch.setattr(export, "MAX_ENTRIES", 2)
    with pytest.raises(core.Unreadable, match="more than 2 files"):
        export.read(ok, ["e1"], n)


def test_values_loam_reads_and_those_it_leaves_out():
    assert export.seconds("12:34") == 754 and export.seconds("1:02:03") == 3723 and export.seconds("soon") is None
    assert export.tags("#ai #deep-work #ai") == ("ai", "deep-work") and export.tags("ai, deep work") == ("ai", "deep work")
    assert export.instant("2026-10-01T09:30:00Z") == "2026-10-01T09:30:00+00:00" and export.instant("2026-10-01 11:30") == "2026-10-01T11:30:00+00:00"
    assert export.instant("last Tuesday") is None
    assert export.seconds("1²:00") is None and export.seconds("١٢:٣٤") is None  # digits to isdigit, not to int: left out, never a crash
    assert export.instant("9999-12-31T23:59:59-23:00") is None  # past year 9999 in UTC
    assert export.day("2026-09-01") == "2026-09-01" and export.day("September 1, 2026") == "2026-09-01" and export.day("someday") is None
    assert export.quote("> Leave one corner wild.\n> — Ana Novak\n\nContext.") == "Leave one corner wild. Context."
    assert export.snip_id("https://share.snipd.com/snip/5A000000-0000-0000-0000-000000000001?t=1") == "5a000000-0000-0000-0000-000000000001"
    assert export.snip_id("https://evil.example/snip/5a000000-0000-0000-0000-000000000001") is None
    assert export.snip_id("http://share.snipd.com/snip/5a000000-0000-0000-0000-000000000001") is None


# --- what it brings -----------------------------------------------------------------------------------------------------------


def test_an_episode_is_a_podcast_in_highlights_never_in_the_reader_its_snips_in_time_order(app, owner, remote, iid, conn):
    garden = docs(conn)["On Slow Gardens"]
    assert garden["highlights_only"] is True and garden["category"] == "podcasts" and garden["author"] == "Field Notes Radio"
    assert garden["origin"] == "snipd" and garden["location"] == "archive" and garden["published_date"] == "2026-09-01"
    assert garden["source_url"] == f"https://share.snipd.com/episode/{remote.first('On Slow Gardens')}"
    assert garden["cover_url"] == f"https://images.snipd.test/{remote.first('On Slow Gardens')}.jpg"
    assert re.fullmatch(r"[0-9a-z]{26}", garden["id"])  # loam's own ULID
    shown = owner.get(f"{R}/documents/{garden['id']}").json()
    assert [h["content"] for h in shown["highlights"]] == ["Weeds are only plants out of place.", "A garden is a conversation that lasts for years.",
                                                          "Leave one corner wild."]
    first = shown["highlights"][1]
    sid = next(s for s, v in remote.episodes[remote.first("On Slow Gardens")]["snips"].items() if v["start"] == 754)
    assert first["location"] == 754 and first["location_end"] == 812 and first["location_type"] == "time_offset"
    assert first["reader_url"] == f"https://share.snipd.com/snip/{sid}" and first["favorite"] is True
    assert first["notes"] == "Ask Ana about her plot." and first["notes_maybe_ai"] is True and first["tags"] == ["garden", "slow-living"]
    assert "notes_maybe_ai" not in shown["highlights"][0]  # no note
    listed = lambda **q: [d["title"] for d in owner.get(f"{R}/documents", params={"highlighted": "true", **q}).json()["documents"]]  # noqa: E731
    assert sorted(listed(kind="podcasts")) == ["On Slow Gardens", "Rivers Without Maps", "The Patient Ferry"]
    assert listed(kind="books") == [] and listed(books="true") == [] and listed(kind="articles") == []
    assert [d["title"] for d in owner.get(f"{R}/documents").json()["documents"]] == []  # not in the Reader's lists
    assert owner.get(f"{R}/documents", params={"highlighted": "true", "kind": "comics"}).status_code == 422
    log = detail(owner, iid)["log"][0]
    assert log["outcome"] == "ok" and log["counts"]["added"] == 9  # 3 episodes, 6 snips


def test_a_snip_without_a_transcript_is_its_quote_else_its_title(app, remote, conn, owner):
    river = remote.first("Rivers Without Maps")
    remote.snip(river, 10, 20, "", quote="> Rivers carve patience.\n> — Ana Novak", title="Patience")
    remote.snip(river, 30, 40, "", title="Just a title")
    made = signed_in(app, conn)["id"]
    sync(app, made)
    assert {"Rivers carve patience.", "Just a title"} <= set(by_passage(conn))


def test_snip_only_makes_each_snip_its_passage_and_a_switch_either_way_exports_every_episode_again(app, owner, remote, conn):
    garden = remote.first("On Slow Gardens")
    snip = "💬 Weeds are plants out of place.\n🧠 Context decides what a weed is."
    remote.edit(garden, next(s for s, v in remote.episodes[garden]["snips"].items() if v["start"] == 95), note=snip)
    iid = signed_in(app, conn)["id"]
    sync(app, iid)
    assert at(conn, 95)["content"] == "Weeds are only plants out of place." and at(conn, 95)["notes"] == snip and at(conn, 95)["notes_maybe_ai"]
    assert owner.patch(f"{R}/highlights/{at(conn, 754)['id']}", json={"notes": "My own note."}).status_code == 200
    assert owner.patch(f"{UI}/integrations/{iid}", json={"config": {"passage": "both"}}).status_code == 422

    remote.calls.clear()
    assert owner.patch(f"{UI}/integrations/{iid}", json={"config": {"passage": "snip"}}).json()["config"] == {"passage": "snip"}
    sync(app, iid)  # nothing changed at Snipd, and still every episode is exported again (by the save's run, or this one)
    assert sorted(e for ids in exports(remote) for e in ids) == sorted(remote.episodes)
    weeds, ask = at(conn, 95), at(conn, 754)
    assert weeds["content"] == snip and weeds["notes"] == "" and "notes_maybe_ai" not in weeds  # no AI mark on the passage either
    assert ask["content"] == "Ask Ana about her plot." and ask["notes"] == "My own note."  # your note stands
    assert at(conn, 3725)["content"] == "Leave one corner wild." and at(conn, 42)["content"] == "A river always knows the way down."  # no snip: as ever
    remote.calls.clear()
    sync(app, iid)
    assert exports(remote) == []  # switched once, exported once

    remote.calls.clear()
    owner.patch(f"{UI}/integrations/{iid}", json={"config": {"passage": "transcript"}})
    sync(app, iid)
    assert sorted(e for ids in exports(remote) for e in ids) == sorted(remote.episodes)
    weeds, ask = at(conn, 95), at(conn, 754)
    assert weeds["content"] == "Weeds are only plants out of place." and weeds["notes"] == snip and weeds["notes_maybe_ai"] is True
    assert ask["content"] == "A garden is a conversation that lasts for years." and ask["notes"] == "My own note." and "notes_maybe_ai" not in ask


def test_a_switch_during_a_round_starts_a_reconcile_that_brings_every_episode_as_switched(app, owner, remote, conn, monkeypatch):
    for i in range(6):
        remote.snip(remote.episode(f"Extra {i}", "The Long Walk", "2026-06-01"), 1000 + i, 1010 + i, f"Extra passage {i}.", note=f"Snip {i}.")
    clock = iter(range(0, 100_000, 20))
    monkeypatch.setattr(snipd, "_clock", lambda: next(clock))  # two exports a run
    iid = signed_in(app, conn)["id"]
    sync(app, iid)
    assert snipd.State.load(store.list_sources(conn, iid)[0]["cursor"]).todo  # a round under way, in Transcript + snip
    assert any(d["notes"] for d in by_passage(conn).values())
    owner.patch(f"{UI}/integrations/{iid}", json={"config": {"passage": "snip"}})
    behind = store.now_iso(CLOCK + timedelta(seconds=core.BEHIND_S))
    sync(app, iid)
    while detail(owner, iid)["next_run_at"] == behind:
        sync(app, iid)
    state = snipd.State.load(store.list_sources(conn, iid)[0]["cursor"])
    assert not state.todo and state.passage == "snip" and state.reconciled and state.after == max(e["at"] for e in remote.episodes.values())
    snips = {v["start"]: v["note"] or v["transcript"] for e in remote.episodes.values() for v in e["snips"].values()}
    assert {d["location"]: d["content"] for d in by_passage(conn).values()} == snips  # those brought before the switch too
    assert not any(d["notes"] for d in by_passage(conn).values())
    assert snipd.State.load('{"v": 1, "after": "2026-10-01T00:00:00Z"}').passage == "transcript"  # a cursor from an earlier version


def test_the_first_sync_is_a_whole_listing_then_rounds_ask_only_for_what_changed(app, owner, remote, iid, conn):
    listings = [c for c in remote.calls if c[1] == "/fetch-export-metadata"]
    assert listings == [("GET", "/fetch-export-metadata", {})] and len(exports(remote)) == 2  # Snipd's batches of 2
    mark = max(e["at"] for e in remote.episodes.values())
    remote.calls.clear()
    sync(app, iid)
    assert remote.calls == [("GET", "/fetch-export-metadata", {"updated_after": mark})]  # nothing changed: no export
    remote.add()
    remote.calls.clear()
    sync(app, iid)
    assert exports(remote) == [[remote.first("Rivers Without Maps")]]  # the changed episode, whole (no updated_after)
    assert all("updated_after" not in c[2]["keys"] for c in remote.calls if c[1] == "/export-episode-snips")


def test_a_first_sync_too_big_for_one_run_goes_on_a_minute_later_and_moves_the_mark_only_at_its_end(app, owner, remote, conn, monkeypatch):
    for i in range(6):
        remote.snip(remote.episode(f"Extra {i}", "The Long Walk", "2026-06-01"), 60, 90, f"Extra passage {i}.")
    clock = iter(range(0, 100_000, 20))
    monkeypatch.setattr(snipd, "_clock", lambda: next(clock))  # each export takes 20 s: two a run (BUDGET_S 60)
    made = signed_in(app, conn)["id"]
    sync(app, made)
    d = detail(owner, made)
    behind = store.now_iso(CLOCK + timedelta(seconds=core.BEHIND_S))
    assert d["next_run_at"] == behind and len(exports(remote)) == 2
    state = snipd.State.load(store.list_sources(conn, made)[0]["cursor"])
    assert state.after is None and state.todo and state.full
    while detail(owner, made)["next_run_at"] == behind:
        sync(app, made)
    state = snipd.State.load(store.list_sources(conn, made)[0]["cursor"])
    assert not state.todo and state.after == max(e["at"] for e in remote.episodes.values()) and state.reconciled
    assert len(docs(conn)) == 9 and len(by_passage(conn)) == 12
    assert len([c for c in remote.calls if c[1] == "/fetch-export-metadata"]) == 1  # one round, one listing


def test_your_edits_in_loam_win_and_snipds_reach_what_you_didnt_change(app, owner, remote, iid, conn):
    garden = remote.first("On Slow Gardens")
    ask, weeds, wild = (next(s for s, v in remote.episodes[garden]["snips"].items() if v["start"] == t) for t in (754, 95, 3725))
    hl = {h["content"]: h for h in owner.get(f"{R}/documents/{docs(conn)['On Slow Gardens']['id']}").json()["highlights"]}
    mine = hl["A garden is a conversation that lasts for years."]
    assert owner.patch(f"{R}/highlights/{mine['id']}", json={"notes": "My own note."}).status_code == 200
    assert owner.delete(f"{R}/highlights/{mine['id']}/favorite").status_code == 200
    remote.edit(garden, ask, note="Snipd's AI says something else.", favorite=False, tags=("garden",))
    remote.edit(garden, weeds, note="A new AI note.", favorite=True, tags=("weeds",), transcript="Weeds are only plants out of their place.")
    sync(app, iid)
    hl = {h["id"]: h for h in owner.get(f"{R}/documents/{docs(conn)['On Slow Gardens']['id']}").json()["highlights"]}
    mine = hl[mine["id"]]
    assert mine["notes"] == "My own note." and "notes_maybe_ai" not in mine and mine["favorite"] is False and mine["tags"] == ["garden"]
    other = next(h for h in hl.values() if h["location"] == 95)
    assert other["content"] == "Weeds are only plants out of their place." and other["notes"] == "A new AI note." and other["notes_maybe_ai"]
    assert other["favorite"] is True and other["tags"] == ["weeds"]
    assert owner.delete(f"{R}/highlights/{other['id']}/favorite").status_code == 200  # your star taken back stays so
    remote.edit(garden, wild, note="Touch the episode.")
    sync(app, iid)
    hl = {h["id"]: h for h in owner.get(f"{R}/documents/{docs(conn)['On Slow Gardens']['id']}").json()["highlights"]}
    assert hl[other["id"]]["favorite"] is False


def test_a_snip_deleted_in_snipd_is_marked_only_on_a_full_count_and_the_mark_shows(app, owner, remote, iid, conn):
    ferry = remote.first("The Patient Ferry")
    gone = remote.drop()
    sync(app, iid)
    marked = by_passage(conn)[gone]
    assert marked["removed_from"] == "Snipd" and marked["removed_at"]
    shown = owner.get(f"{R}/documents/{docs(conn)['The Patient Ferry']['id']}").json()["highlights"]
    assert any(h.get("removed_from") == "Snipd" for h in shown)
    # an export with fewer snips than the listing says (one Snipd didn't render) marks nothing
    other = list(remote.episodes[ferry]["snips"])[0]
    passage = remote.episodes[ferry]["snips"][other]["transcript"]
    remote.snip(ferry, 900, 950, "A third ferry passage.")
    remote.reshape = lambda t: re.sub(r"<<snip:([0-9a-f]+)>>\nsnip_url=<<snip_url:\1>>https://share.snipd.com/snip/" + other + r".*?<</snip:\1>>\n", "", t, flags=re.S)
    sync(app, iid)
    assert "removed_at" not in by_passage(conn)[passage] and "A third ferry passage." in by_passage(conn)
    log = detail(owner, iid)["log"][0]  # said, since deletions in it aren't marked while the counts differ
    assert log["outcome"] == "warning" and "“The Patient Ferry”: Snipd exported 1 of the 2 snips it lists" in log["message"]


def test_an_episode_gone_from_the_daily_listing_or_left_with_no_snips_has_its_snips_marked(app, owner, remote, iid, conn, monkeypatch):
    river = remote.first("Rivers Without Maps")
    del remote.episodes[river]
    sync(app, iid)  # an incremental round: it can't tell
    assert "removed_at" not in by_passage(conn)["A river always knows the way down."]
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=1))
    sync(app, iid)  # the daily listing
    assert by_passage(conn)["A river always knows the way down."]["removed_from"] == "Snipd"
    assert "gone from Snipd" in json.dumps(detail(owner, iid)["log"][0]["details"])
    ferry = remote.first("The Patient Ferry")
    for sid in list(remote.episodes[ferry]["snips"]):
        remote.delete(ferry, sid)
    sync(app, iid)  # listed with none left: marked, no export
    assert all(by_passage(conn)[p].get("removed_at") for p in ("The ferry leaves when it is full, not when it is late.", "Waiting is a skill you can practise."))


def test_a_daily_listing_dropping_most_episodes_marks_only_what_the_next_one_drops_too(app, owner, remote, iid, conn, monkeypatch):
    kept = remote.first("On Slow Gardens")
    saved = dict(remote.episodes)
    remote.episodes = {kept: saved[kept]}
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=1))
    sync(app, iid)
    assert not any(h.get("removed_at") for h in by_passage(conn).values())
    assert "only if the next one does too" in detail(owner, iid)["log"][0]["message"]
    remote.episodes = saved  # back the next day: nothing was marked
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=2, minutes=2))
    sync(app, iid)
    assert not any(h.get("removed_at") for h in by_passage(conn).values()) and detail(owner, iid)["health"] == "ok"


def test_a_switch_never_confirms_what_the_daily_listings_guard_held_back(app, owner, remote, iid, conn, monkeypatch):
    kept = remote.first("On Slow Gardens")
    remote.episodes = {kept: remote.episodes[kept]}
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=1))
    sync(app, iid)
    assert not any(h.get("removed_at") for h in by_passage(conn).values())
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=10))
    owner.patch(f"{UI}/integrations/{iid}", json={"config": {"passage": "snip"}})
    sync(app, iid)  # the switch's whole listing, still short: not the next day's
    assert not any(h.get("removed_at") for h in by_passage(conn).values())
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=2, minutes=11))
    sync(app, iid)  # the next day's, still short: a deletion, a day later than without the switch
    assert by_passage(conn)["A river always knows the way down."]["removed_from"] == "Snipd"


def test_what_you_deleted_in_loam_stays_deleted(app, owner, remote, iid, conn):
    garden = docs(conn)["On Slow Gardens"]["id"]
    ferry = docs(conn)["The Patient Ferry"]
    weeds = next(h for h in owner.get(f"{R}/documents/{garden}").json()["highlights"] if h["location"] == 95)
    assert owner.delete(f"{R}/highlights/{weeds['id']}").status_code == 204
    assert owner.delete(f"{R}/documents/{ferry['id']}").status_code == 204
    g = remote.first("On Slow Gardens")
    remote.edit(g, next(s for s, v in remote.episodes[g]["snips"].items() if v["start"] == 95), note="Edited after you deleted it.")
    remote.snip(remote.first("The Patient Ferry"), 1000, 1010, "A new snip of a deleted episode.")
    sync(app, iid)
    assert "Weeds are only plants out of place." not in by_passage(conn) and "The Patient Ferry" not in docs(conn)
    assert "A new snip of a deleted episode." not in by_passage(conn)
    ids = {r[0] for r in conn.execute("SELECT item_key FROM reading_origin WHERE way = 'snipd'")}
    assert f"hl:{weeds['id']}" in ids and f"doc:{ferry['id']}" in ids  # kept: never made twice


def test_a_429_after_progress_keeps_what_was_brought_and_one_before_any_waits_as_told(app, owner, remote, conn):
    made = owner.post(f"{UI}/integrations", json={"kind": "snipd", "name": "Snipd"}).json()["id"]
    signed_in(app, conn)
    real = remote._export

    def second_limited(body):
        if len(exports(remote)) > 1:
            return httpx.Response(429, headers={"Retry-After": "300"})
        return real(body)

    remote._export = second_limited
    sync(app, made)
    d = detail(owner, made)
    assert d["health"] == "warning" and "429" in d["log"][0]["message"]
    assert d["next_run_at"] == store.now_iso(CLOCK + timedelta(seconds=1800))  # it said how long to wait: the interval, not a minute
    assert len(docs(conn)) == 2
    sync(app, made)  # nothing brought before it this time: it waits as told
    d = detail(owner, made)
    assert d["health"] == "failing" and d["next_run_at"] >= store.now_iso(CLOCK + timedelta(seconds=300))
    remote._export = real
    sync(app, made)
    assert len(docs(conn)) == 3 and detail(owner, made)["health"] == "ok"


def test_requests_are_paced_one_a_second(app, owner, remote, conn, monkeypatch):
    monkeypatch.setattr(snipd, "PACE", 1.0)
    waited = []
    client = snipd.Client(core.HttpClient(remote.transport), TOKEN, sleep=waited.append)
    client.listing(None)
    client.listing(None)
    client.export([remote.first("On Slow Gardens")], export.nonce())
    assert len(waited) == 2 and all(0 < w <= 1.0 for w in waited)


def test_a_busy_library_stops_the_run_and_the_next_one_brings_the_rest(app, owner, remote, iid, conn, monkeypatch):
    from loam.integrations import engine
    monkeypatch.setattr(engine, "LIBRARY_WAIT", 0.05)
    remote.add()
    library = conn.execute("SELECT id FROM integration WHERE kind = 'library'").fetchone()["id"]
    before = library_state(conn)
    with app.state.scheduler._locks[library]:
        sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "failing" and "library stayed busy" in d["last_error"] and library_state(conn) == before
    sync(app, iid)
    assert "Every bridge was once a rope across a river." in by_passage(conn)


def test_the_cli_prints_counts_only_and_says_whether_loam_holds_a_sign_in(app, owner, remote, iid, conn, capsys, settings):
    from loam import cli
    lines = []
    assert cli.integration_check(conn, settings, iid, out=lines.append, transport=remote.transport) == 0
    assert "Signed in to Snipd: 3 episodes with 6 snips" in "\n".join(lines)
    assert "Gardens" not in "\n".join(lines)


def test_the_live_checks_print_forms_and_counts_never_what_a_snip_says(app, remote, iid, conn):
    lines = []
    env = app.state.integrations
    assert snipd.live_check(env, conn, lines.append) == 0
    text = "\n".join(lines)
    assert "token: works, 0 days after the sign-in" in text and "3 episodes" in text
    assert "snip_created_time looks like: '9999-99-99a99:99:99a'; loam reads it: yes" in text
    assert "episode_id is the UUID in the episode's share URL: yes" in text
    assert "high-water mark: " in text and "Gardens" not in text and "garden" not in text
    assert "listing after the mark: 0 episodes (0: updated_after is strict" in text
    mark = text.split("high-water mark: ")[1].split("\n")[0]
    remote.drop()
    lines.clear()
    snipd.live_check(env, conn, lines.append, mark=mark)
    assert "a deletion moves the mark: yes" in "\n".join(lines)


# --- the review of 3345a4a ---------------------------------------------------------------------------------------------------


def test_an_edit_in_an_episode_snipd_left_out_arrives_at_the_next_reconcile(app, owner, remote, iid, conn, monkeypatch):
    garden = remote.first("On Slow Gardens")
    sid = next(s for s, v in remote.episodes[garden]["snips"].items() if v["start"] == 95)
    remote.edit(garden, sid, note="Edited while Snipd left the episode out.")
    remote.left_out = {garden}
    sync(app, iid)  # the mark moves past the edit; the count stays as it was
    assert "Snipd didn't export 1 episode" in detail(owner, iid)["log"][0]["message"]
    remote.left_out = set()
    remote.calls.clear()
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=1))
    sync(app, iid)  # the reconcile
    assert exports(remote) == [[garden]]
    assert by_passage(conn)["Weeds are only plants out of place."]["notes"] == "Edited while Snipd left the episode out."


def test_an_episode_snipd_left_out_and_then_dropped_from_the_listing_has_its_snips_marked(app, owner, remote, iid, conn, monkeypatch):
    river = remote.first("Rivers Without Maps")
    remote.edit(river, next(iter(remote.episodes[river]["snips"])), note="Touched, so the round asks for it.")
    remote.left_out = {river}
    sync(app, iid)
    assert snipd.State.load(store.list_sources(conn, iid)[0]["cursor"]).counts[river] == -1  # still one loam holds
    del remote.episodes[river]
    remote.left_out = set()
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=1))
    sync(app, iid)  # the reconcile: gone from the listing
    assert by_passage(conn)["A river always knows the way down."]["removed_from"] == "Snipd"
    assert river not in snipd.State.load(store.list_sources(conn, iid)[0]["cursor"]).counts


def test_a_listing_short_of_a_batch_is_unreadable_and_marks_nothing(app, owner, remote, iid, conn, monkeypatch):
    remote.short = True  # 2 of 3 episodes listed, in 1 of its 2 batches: fewer than half gone would pass the guard
    monkeypatch.setattr(app.state.integrations, "clock", lambda: CLOCK + timedelta(days=1, minutes=1))
    before = library_state(conn)
    sync(app, iid)
    d = detail(owner, iid)
    assert d["health"] == "needs_attention" and "says 2 batches and has 1" in d["last_error"]
    assert library_state(conn) == before and not any(h.get("removed_at") for h in by_passage(conn).values())


def test_an_export_asks_for_a_few_episodes_waits_longer_and_one_too_large_asks_for_attention(app, owner, remote, conn, monkeypatch):
    monkeypatch.setattr(snipd, "EXPORT_MAX", 2)
    remote.batch = 25  # Snipd's batch: every episode; loam's exports: two at most
    for i in range(3):
        remote.snip(remote.episode(f"Extra {i}", "The Long Walk", "2026-06-01"), 60, 90, f"Extra passage {i}.")
    timeouts = []
    real = remote.transport.handle_request

    def handle(request):
        if request.url.path.endswith("/export-episode-snips"):
            timeouts.append(request.extensions["timeout"]["read"])
        return real(request)

    app.state.integrations.transport = httpx.MockTransport(handle)
    made = signed_in(app, conn)["id"]
    sync(app, made)
    assert [len(ids) for ids in exports(remote)] == [2, 2, 2] and len(docs(conn)) == 6
    assert set(timeouts) == {snipd.EXPORT_TIMEOUT} and snipd.EXPORT_TIMEOUT > core.HTTP_TIMEOUT
    assert snipd.BUDGET_S + snipd.EXPORT_TIMEOUT < snipd.Snipd.run_timeout
    monkeypatch.setattr(core, "MAX_BODY", 400)  # its listing fits, an export loam won't read: retrying can't make it smaller
    remote.add()
    sync(app, made)
    d = detail(owner, made)
    assert d["health"] == "needs_attention" and "answer to export-episode-snips is larger than loam reads" in d["last_error"]
