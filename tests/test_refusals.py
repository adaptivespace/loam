"""Writes refused because of a level, for your Inbox's Problems (loam.refusals): read from where loam logs them,
the gateway's audit (a message, a GitHub write) and a vault's log (a note), newest first, in the last 7 days unless
asked for up to 30, with what was tried, where, and loam's reason, but those you dismissed (for every session). Other
refusals aren't in it, and no agent reads or dismisses it."""

from datetime import UTC, datetime, timedelta

from test_gateway import account as channel, allow, error, fake, grant, send  # noqa: F401  (fixture)
from test_notes import API, conn, make, remote, setup  # noqa: F401  (fixtures)
from test_notes_restricted import NEW, SECRET, personal, work, work_remote  # noqa: F401  (fixtures)
from loam import agents, github_act, notes, refusals as loam_refusals

UI = "/ui/api"


def refusals(owner, **params) -> list[dict]:
    r = owner.get(f"{UI}/refusals", params=params)
    assert r.status_code == 200, r.text
    return r.json()["refusals"]


def test_a_message_and_a_github_write_refused_for_a_level_are_listed_and_nothing_else(owner, make, conn):
    reader = make("reader", None, "read", "write")  # all goals: it acts at restricted
    mail = channel(owner, "MM community", "shared", ceiling="send")
    grant(owner, reader, {"account_id": mail["id"], "level": "send"})
    allow(owner, agents.OWNER_ID, "owner@example.org")
    allow(owner, reader.id, "ana@x.org")
    assert error(send(reader, mail["id"], "ana@x.org")) == (403, "level")
    assert send(reader, mail["id"], "owner@example.org").status_code == 200  # to you: sent, not a problem
    owner.patch(f"{UI}/accounts/{mail['id']}", json={"enabled": False})
    assert error(send(reader, mail["id"], "ana@x.org")) == (403, "channel_disabled")  # refused, but not for a level
    with conn:  # a GitHub write, logged as loam.github_act logs one
        github_act.log(conn, reader.id, {"integration_id": mail["id"], "remote_id": "42"}, "refused", "octo-owner/site#7", "0" * 64,
                       "POST /issues/{number}/comments", reason="level: reader read all goals, so it writes only to restricted repositories"
                       " or above, and octo-owner/site is standard (as of loam's last sync). Nothing was written")

    comment, message = refusals(owner)
    assert {k: comment[k] for k in ("kind", "code", "agent", "agent_id", "what", "where", "repeats")} == {
        "kind": "github", "code": "level", "agent": "reader", "agent_id": reader.id, "what": "comment on an issue or a pull request",
        "where": "octo-owner/site#7", "repeats": 0}
    assert comment["reason"].startswith("reader read all goals, so it writes only to restricted repositories") and comment["key"].startswith("g")
    assert {k: message[k] for k in ("kind", "code", "agent", "what", "where")} == {
        "kind": "message", "code": "level", "agent": "reader", "what": "send a message", "where": "ana@x.org"}
    assert message["reason"].startswith("reader read all goals, so it can only send to you")

    # The last 7 days unless asked for more, up to 30.
    conn.execute("UPDATE gateway_log SET at = '2000-01-01T00:00:00.000Z' WHERE id = ?", (int(message["key"][1:]),))
    conn.commit()
    assert [r["key"] for r in refusals(owner)] == [comment["key"]]
    assert owner.get(f"{UI}/refusals", params={"days": 31}).status_code == 422
    assert owner.get(f"{UI}/refusals", params={"days": 0}).status_code == 422
    # Dismissed by its key (`g`, the gateway's audit): gone for every session. A gateway row that's no refusal (the send
    # to you) is passed over; a refusal logged after it is a row of its own, listed.
    sent = conn.execute("SELECT max(id) FROM gateway_log WHERE action != 'refused'").fetchone()[0]
    assert owner.post(f"{UI}/refusals/dismiss", json={"keys": [comment["key"], f"g{sent}"]}).status_code == 204
    assert refusals(owner) == [] and loam_refusals.refusals(conn, 30) == []
    assert [tuple(r) for r in conn.execute("SELECT log, log_id FROM refusal_dismissal")] == [("gateway", int(comment["key"][1:]))]
    with conn:
        github_act.log(conn, reader.id, {"integration_id": mail["id"], "remote_id": "42"}, "refused", "octo-owner/site#8", "1" * 64,
                       "POST /issues/{number}/comments", reason="level: reader read all goals. Nothing was written")
    [later] = refusals(owner)
    assert later["where"] == "octo-owner/site#8" and later["key"] != comment["key"]
    # Yours alone: an agent's token never reads it.
    assert reader.get(f"{UI}/refusals").status_code in (401, 403)
    assert reader.get(f"{API}/refusals").status_code == 404
    # A deleted agent's are left out: nothing about it is left to change.
    assert owner.delete(f"{UI}/agents/{reader.id}").status_code == 204
    assert refusals(owner) == []


def test_a_note_refused_for_its_vaults_level_is_listed_once_per_run_with_its_repeats(owner, make, personal, work, conn):
    curator = make("curator", {personal: "write", work: "write"})  # Personal is restricted: it writes only there
    for _ in range(3):
        assert curator.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": SECRET}).status_code == 403
    assert curator.put(f"{API}/vaults/{personal}/notes/{NEW}", json={"body": SECRET}).status_code == 201  # landed: no problem
    [note] = refusals(owner)
    assert {k: note[k] for k in ("kind", "code", "agent", "agent_id", "what", "where", "path", "repeats", "run_id")} == {
        "kind": "note", "code": "level", "agent": "curator", "agent_id": curator.id, "what": "change a note", "where": "Work", "path": NEW,
        "repeats": 2, "run_id": None}
    assert note["reason"] == "curator had read something more private than Work, so loam kept it from writing there. Nothing was written"
    assert note["key"].startswith("v")

    # A row older than a day (notes.FOLD) takes no more tries: the next is a row of its own, so a week's list shows it,
    # not counted on a row from before the week.
    conn.execute("UPDATE integration_log SET at = '2000-01-01T00:00:00.000Z' WHERE id = ?", (int(note["key"][1:]),))
    conn.commit()
    assert curator.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": SECRET}).status_code == 403
    [later] = refusals(owner)
    assert later["key"] != note["key"] and later["repeats"] == 0 and notes.FOLD == timedelta(days=1)


def test_a_dismissed_refusal_is_gone_for_every_session_and_only_you_dismiss_one(owner, make, conn, personal, work):
    """Dismissed is stored (refusal_dismissal), not a browser's: the list itself leaves it out, whoever asks. Only your
    session dismisses, with its CSRF token; an agent's token never does. A key naming no refusal hides nothing, now or
    later; a note's refusal after a dismissal is a row of its own, listed again."""
    curator = make("curator", {personal: "write", work: "write"})
    assert curator.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": SECRET}).status_code == 403
    [note] = refusals(owner)
    key = note["key"]

    assert curator.post(f"{UI}/refusals/dismiss", json={"keys": [key]}).status_code in (401, 403)
    assert curator.post(f"{API}/refusals/dismiss", json={"keys": [key]}).status_code == 404
    no_csrf = owner.post(f"{UI}/refusals/dismiss", json={"keys": [key]}, headers={"X-CSRF-Token": "wrong"})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "csrf"
    for bad in ([], ["x1"], ["g0"], ["g1; DROP"], [1]):
        assert owner.post(f"{UI}/refusals/dismiss", json={"keys": bad}).status_code == 422, bad
    assert [r["key"] for r in refusals(owner)] == [key]  # none of that dismissed it

    unknown = f"v{int(key[1:]) + 1000}"  # no refusal yet: passed over, so it never hides one written later
    assert owner.post(f"{UI}/refusals/dismiss", json={"keys": [key, unknown]}).status_code == 204
    assert owner.post(f"{UI}/refusals/dismiss", json={"keys": [key]}).status_code == 204  # again: as it was
    assert refusals(owner) == [] and refusals(owner, days=30) == []
    assert loam_refusals.refusals(conn, 30) == []  # the list itself, no session's: gone everywhere
    assert [tuple(r) for r in conn.execute("SELECT log, log_id FROM refusal_dismissal")] == [("vault", int(key[1:]))]

    # The same run tries again: not counted on the dismissed row, but a row of its own, listed.
    assert curator.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": SECRET}).status_code == 403
    [again] = refusals(owner)
    assert again["key"] != key and again["repeats"] == 0

    # The daily purge drops a dismissal once nothing it hides is listed: after the 30 days.
    loam_refusals.purge(conn, datetime.now(UTC) + timedelta(days=29))
    assert conn.execute("SELECT count(*) FROM refusal_dismissal").fetchone()[0] == 1
    loam_refusals.purge(conn, datetime.now(UTC) + timedelta(days=31))
    assert conn.execute("SELECT count(*) FROM refusal_dismissal").fetchone()[0] == 0
