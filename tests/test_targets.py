"""Targets (out; loam.targets, ADR 0067): loam calls an address of yours, signed, when a goal is done or a run
ended: one event a target, only what its filters match, and only the fields you ticked. Each delivery is written
with the change it reports, trimmed then, sent in the background at least once, retried on the schedule, and only to an
address a target may have. Adding, redirecting, refiltering or reshaping one takes a fresh code, and its address and
secret are write-only."""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from test_chat import CHAT, new_chat, take
from test_runs import AGENTS, API, agent, bearer, finish, orchestrator, start, subscription  # noqa: F401  (fixtures)
from loam import cli, db, goals, runs, secrets, share, targets
from loam.integrations.scheduler import Scheduler

UI = "/ui/api"
T, GOALS = f"{UI}/targets", f"{UI}/goals"
URL = "https://hooks.example/api/webhook/e2e-only-hook-id-Qx7"
TODAY = date.today().isoformat()
OWN = ipaddress.ip_network("172.18.0.0/16")  # loam's own Docker network, as the kernel's routes would say
NAMES = {"hooks.example": ["93.184.216.34"], "metadata.example": ["169.254.169.254"], "infisical": ["172.18.0.5"],
         "home.example": ["192.168.1.20"], "mixed.example": ["93.184.216.34", "127.0.0.1"]}


async def resolve(host: str, port: int) -> list[str]:
    """As getaddrinfo answers: a literal is itself, a name the table's."""
    try:
        return [str(ipaddress.ip_address(host.strip("[]")))]
    except ValueError:
        if host in NAMES:
            return NAMES[host]
        raise OSError("no such name") from None


class Receiver:
    """The other end: answers each request with the next of `answers` (the last one again once they run out); an
    exception is raised, as a network error would be."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.answers: list = [httpx.Response(204)]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer.status_code, headers=answer.headers, content=answer.content)  # a response streams once


@pytest.fixture
def web(app, monkeypatch) -> Receiver:
    """The receiver, the names, loam's own network, and the engine's clock, which `later` moves on."""
    got, env, shift = Receiver(), app.state.integrations, [timedelta()]
    env.web_transport, env.web_resolve = httpx.MockTransport(got), resolve
    env.clock = lambda: datetime.now(UTC) + shift[0]
    got.later = lambda **kw: shift.__setitem__(0, shift[0] + timedelta(**kw))
    monkeypatch.setattr(targets, "own_networks", lambda: [OWN])
    monkeypatch.setattr(targets, "TESTS", share.Limiter(1000))  # a test of its own counts Send a test's limit
    return got


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def made(owner, url: str = URL, event: str = "goal.done", own_network: bool = False, name: str = "Home Assistant", fields: list | None = None,
         **filters) -> dict:
    shape = {} if fields is None else {"fields": fields}
    r = owner.post(T, json={"name": name, "url": url, "own_network": own_network, "event": event, "filters": filters, **shape, "code": owner.code()})
    assert r.status_code == 201, r.text
    return r.json()


def deliver(app) -> int:
    return asyncio.run(targets.deliver(app.state.integrations))


def deliveries(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM webhook_delivery ORDER BY id")]


def done(owner, title: str = "Book the room", **more) -> dict:
    g = owner.post(GOALS, json={"title": title, "horizon": "day", "date": TODAY, **more}).json()
    r = owner.patch(f"{GOALS}/{g['id']}", json={"done_date": date.today().isoformat()})
    assert r.status_code == 200, r.text
    return g


def verify(secret: str, headers: httpx.Headers, body: bytes, tolerance: int = 300) -> bool:
    """Standard Webhooks' reference check (standardwebhooks.com, the `verify` of its libraries), written here on its own:
    the key is the base64 after `whsec_`, the signed content `id.timestamp.body`, and any of the space-separated `v1,`
    signatures may match; the timestamp within `tolerance` seconds of now."""
    msg_id, stamp = headers["webhook-id"], headers["webhook-timestamp"]
    if abs(time.time() - int(stamp)) > tolerance:
        return False
    key = base64.b64decode(secret.split("_", 1)[1])
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{stamp}.{body.decode()}".encode(), hashlib.sha256).digest()).decode()
    return any(version == "v1" and hmac.compare_digest(sig, expected)
               for version, _, sig in (s.partition(",") for s in headers["webhook-signature"].split(" ")))


# --- what's written, with what -----------------------------------------------------------------------------------


def test_a_goal_done_writes_one_delivery_with_its_id_title_horizon_and_date_only(owner, web, conn):
    made(owner)
    paused = made(owner, url="https://hooks.example/paused")
    assert owner.patch(f"{T}/{paused['id']}", json={"enabled": False}).status_code == 200
    made(owner, url="https://hooks.example/runs", event="run.finished")
    g = done(owner, notes_md="The castle, not the barn")
    [d] = deliveries(conn)
    sent = json.loads(d["body"])
    assert (d["event"], d["status"], d["tries"]) == ("goal.done", "pending", 0)
    assert sent["type"] == "goal.done" and sent["data"] == {"goal_id": g["id"], "title": "Book the room", "horizon": "day",
                                                             "done_date": date.today().isoformat()}
    assert "castle" not in d["body"]
    assert owner.patch(f"{GOALS}/{g['id']}", json={"done_date": (date.today() - timedelta(days=1)).isoformat()}).status_code == 200
    assert len(deliveries(conn)) == 1  # its date changed: it was done already


def test_an_occurrence_a_goal_done_by_its_last_step_and_a_private_one_each_write_theirs(owner, web, conn):
    made(owner)
    series = owner.post(GOALS, json={"title": "Water the plants", "horizon": "day", "date": TODAY, "recur": {"freq": "daily"}}).json()
    assert owner.patch(f"{GOALS}/{series['id']}", json={"done_date": date.today().isoformat()}).status_code == 200
    parent = owner.post(GOALS, json={"title": "Move house", "horizon": "week", "date": TODAY}).json()
    step = owner.post(GOALS, json={"title": "Pack", "parent_id": parent["id"]}).json()
    assert owner.patch(f"{GOALS}/{step['id']}", json={"done_date": date.today().isoformat()}).status_code == 200
    hidden = owner.post(GOALS, json={"title": "See the doctor", "horizon": "day", "date": TODAY}).json()
    assert owner.patch(f"{GOALS}/{hidden['id']}", json={"private": True}).status_code == 200
    assert owner.patch(f"{GOALS}/{hidden['id']}", json={"done_date": date.today().isoformat()}).status_code == 200
    data = [json.loads(d["body"])["data"] for d in deliveries(conn)]
    assert [(x["goal_id"], x["title"]) for x in data] == [(series["id"], "Water the plants"), (step["id"], "Pack"),
                                                          (parent["id"], "Move house"), (hidden["id"], "private")]


def test_a_run_that_ended_writes_its_outcome_and_agents_name_never_its_summary(owner, web, conn, orchestrator):  # noqa: F811
    made(owner, event="run.finished")
    made_agent = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    run = start(orchestrator, made_agent["id"])
    finish(orchestrator, run["run_id"], status="failed", summary="Read the e2e-only-summary and gave up")
    [d] = deliveries(conn)
    assert json.loads(d["body"])["data"] == {"run_id": run["run_id"], "agent_id": made_agent["id"], "agent": "assistant", "outcome": "failed"}


@pytest.mark.parametrize("how", ["pause", "delete the agent", "stop the chat", "delete the chat"])
def test_a_run_loam_stops_writes_run_finished_stopped(owner, web, conn, orchestrator, agent, how):  # noqa: F811
    """Pausing or deleting its agent, or stopping or deleting its chat, ends a run outside runs.end: in that write too."""
    made(owner, event="run.finished")
    assistant = agent("assistant")
    if how.endswith("chat"):
        c = new_chat(owner, assistant["id"])
        run = take(orchestrator, assistant["id"])
        if how == "stop the chat":
            turn = c["messages"][-1]
            assert owner.post(f"{CHAT}/messages/{turn['id']}/stop").status_code == 200
        else:
            assert owner.delete(f"{CHAT}/conversations/{c['id']}").status_code == 204
    else:
        run = start(orchestrator, assistant["id"])
        if how == "pause":
            assert owner.patch(f"{AGENTS}/{assistant['id']}", json={"state": "paused"}).status_code == 200
        else:
            assert owner.delete(f"{AGENTS}/{assistant['id']}").status_code == 204
    [d] = deliveries(conn)
    assert json.loads(d["body"])["data"] == {"run_id": run["run_id"], "agent_id": assistant["id"], "agent": "assistant", "outcome": "stopped"}


@pytest.mark.parametrize("change", ["goal", "occurrence", "run"])
def test_a_change_rolled_back_sends_nothing(owner, web, conn, orchestrator, monkeypatch, change):  # noqa: F811
    """The delivery is in the change's own write: when that write fails after it, neither stays."""
    made(owner)
    made(owner, url="https://hooks.example/runs", event="run.finished")
    made_agent = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read"]}).json()
    run = start(orchestrator, made_agent["id"])
    g = owner.post(GOALS, json={"title": "Book the room", "horizon": "day", "date": TODAY, **({"recur": {"freq": "daily"}} if change == "occurrence" else {})}).json()
    real = targets.record

    def then_fail(c, event, data, facts):
        real(c, event, data, facts)
        assert c.execute("SELECT count(*) FROM webhook_delivery").fetchone()[0] == 1  # written, in the change's transaction
        raise RuntimeError("the disk is full")
    monkeypatch.setattr(targets, "record", then_fail)
    with pytest.raises(RuntimeError):
        if change == "run":
            runs.end(conn, run["run_id"], {"status": "ok"})
        else:
            goals.update(conn, g["id"], {"done_date": date.today()}, 0)
    assert deliveries(conn) == []
    assert conn.execute("SELECT status FROM agent_run WHERE id = ?", (run["run_id"],)).fetchone()[0] == "running"
    assert goals.find(conn, g["id"])["done_date"] is None


# --- one event, and filters ------------------------------------------------------------------------------------


def took(conn, key: str, value) -> set[int]:
    """The targets a delivery was written for, of the event whose data has `key` = `value`."""
    return {d["target_id"] for d in deliveries(conn) if json.loads(d["body"])["data"][key] == value}


def test_a_goal_done_goes_only_to_the_targets_whose_tags_or_assignee_match(owner, web, conn):
    clipper = owner.post(AGENTS, json={"name": "clipper", "scopes": ["read"]}).json()
    home = made(owner, url="https://hooks.example/home", tags=["home", "#Garden"])["id"]
    mine = made(owner, url="https://hooks.example/clipper", assignees=[clipper["id"]])["id"]
    both = made(owner, url="https://hooks.example/both", tags=["home"], assignees=[clipper["id"]])["id"]
    every = made(owner, url="https://hooks.example/all")["id"]
    runs = made(owner, url="https://hooks.example/runs", event="run.finished")["id"]

    def of(g: dict) -> set[int]:
        return took(conn, "goal_id", g["id"])
    assert of(done(owner, "Mow the lawn #garden")) == {home, every}
    assert of(done(owner, "File the taxes", assignee_id=clipper["id"])) == {mine, every}
    assert of(done(owner, "Fix the gate #home", assignee_id=clipper["id"])) == {home, mine, both, every}
    assert of(done(owner, "Read #work")) == {every}  # no match writes nothing, and the goal is done all the same
    series = owner.post(GOALS, json={"title": "Water the plants #home", "horizon": "day", "date": TODAY, "recur": {"freq": "daily"}}).json()
    assert owner.patch(f"{GOALS}/{series['id']}", json={"done_date": TODAY}).status_code == 200
    assert of(series) == {home, every}  # an occurrence: its series' tags
    hidden = owner.post(GOALS, json={"title": "See the doctor #home", "horizon": "day", "date": TODAY}).json()
    assert owner.patch(f"{GOALS}/{hidden['id']}", json={"private": True}).status_code == 200
    assert owner.patch(f"{GOALS}/{hidden['id']}", json={"done_date": TODAY}).status_code == 200
    assert of(hidden) == {every}  # a #private goal's tags match no tag filter: they're never sent
    assert runs not in {d["target_id"] for d in deliveries(conn)}


def test_a_run_finished_goes_only_to_the_targets_whose_agent_or_outcome_match(owner, web, conn, orchestrator, agent):  # noqa: F811
    assistant, clipper = agent("assistant"), agent("clipper")
    failed = made(owner, url="https://hooks.example/failed", event="run.finished", outcomes=["failed", "stopped"])["id"]
    theirs = made(owner, url="https://hooks.example/assistant", event="run.finished", agents=[assistant["id"]])["id"]
    went_well = made(owner, url="https://hooks.example/ok", event="run.finished", agents=[assistant["id"]], outcomes=["ok"])["id"]
    every = made(owner, url="https://hooks.example/all", event="run.finished")["id"]
    made(owner, url="https://hooks.example/goals")

    def ran(who: dict, status: str) -> set[int]:
        run = start(orchestrator, who["id"])
        finish(orchestrator, run["run_id"], status=status)
        return took(conn, "run_id", run["run_id"])
    assert ran(assistant, "ok") == {theirs, went_well, every}
    assert ran(assistant, "failed") == {failed, theirs, every}
    assert ran(clipper, "ok") == {every}
    assert ran(clipper, "failed") == {failed, every}


def test_filters_are_checked_in_the_changes_own_write(owner, web, conn):
    """`record` in the caller's write: a match is written there (and goes if it rolls back), a non-match never."""
    made(owner, tags=["home"])
    with pytest.raises(AssertionError):
        targets.record(conn, "goal.done", {"goal_id": "x"}, {"tags": ["home"], "assignees": []})
    with pytest.raises(AssertionError), db.write(conn):
        targets.record(conn, "goal.done", {"goal_id": "x"}, {"tags": ["home"]})  # every fact its filters look at, or none
    with db.write(conn):
        targets.record(conn, "goal.done", {"goal_id": "x"}, {"tags": ["work"], "assignees": [3]})
        assert conn.execute("SELECT count(*) FROM webhook_delivery").fetchone()[0] == 0
        targets.record(conn, "goal.done", {"goal_id": "y"}, {"tags": ["work", "home"], "assignees": []})
        assert conn.execute("SELECT count(*) FROM webhook_delivery").fetchone()[0] == 1


def test_a_target_takes_one_event_and_only_its_own_filters(owner, web, conn):
    def add(**more) -> httpx.Response:
        return owner.post(T, json={"name": "Hass", "url": URL, "event": "goal.done", "code": owner.code()} | more)
    for wrong_ in ({"event": "briefing.sent"}, {"events": ["goal.done"]}, {"event": None}, {"filters": {"agents": [1]}},
                   {"event": "run.finished", "filters": {"tags": ["home"]}}, {"filters": {"tags": ["1x"]}},
                   {"event": "run.finished", "filters": {"outcomes": ["done"]}}, {"filters": {"colour": ["red"]}},
                   {"fields": ["comments"]}, {"fields": ["notes_truncated"]}, {"event": "run.finished", "fields": ["notes"]}):
        r = add(**wrong_)
        assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid"), wrong_
    assert conn.execute("SELECT count(*) FROM webhook_target").fetchone()[0] == 0
    t = add(filters={"tags": ["Home"], "assignees": [3, 3]}).json()
    assert (t["event"], t["filters"]) == ("goal.done", {"tags": ["home"], "assignees": [3]})
    # Another event: its own filters, or none; the other's never carried over
    r = owner.patch(f"{T}/{t['id']}", json={"event": "run.finished", "code": owner.code()})
    assert (r.json()["event"], r.json()["filters"], r.json()["fields"]) == ("run.finished", {}, ["run_id", "agent_id", "agent", "outcome"])
    r = owner.patch(f"{T}/{t['id']}", json={"event": "goal.done", "filters": {"tags": ["work"]}, "code": owner.code()})
    assert (r.json()["event"], r.json()["filters"]) == ("goal.done", {"tags": ["work"]})
    assert owner.patch(f"{T}/{t['id']}", json={"filters": {"outcomes": ["ok"]}, "code": owner.code()}).status_code == 422
    r = owner.patch(f"{T}/{t['id']}", json={"filters": {}, "code": owner.code()})
    assert r.json()["filters"] == {}
    fields = [r[0] for r in conn.execute("SELECT fields FROM destination_log WHERE action = 'changed' ORDER BY id")]
    assert fields == [f"targets.{t['id']}.event, targets.{t['id']}.filters, targets.{t['id']}.fields"] * 2 + [f"targets.{t['id']}.filters"]


def test_targets_made_before_keep_one_event_and_one_that_took_only_briefing_sent_is_paused_until_you_choose(tmp_path):
    """The migrations (0137, 0139): goal.done if it had it, else run.finished, with no filters and the four fields it sent
    before; briefing.sent alone: none, paused and needing attention, and no fields."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c, upto=136)
        with db.write(c):
            for name, events in (("all", ["goal.done", "briefing.sent", "run.finished"]), ("runs", ["briefing.sent", "run.finished"]),
                                 ("briefing", ["briefing.sent"]), ("goals", ["goal.done"])):
                c.execute("INSERT INTO webhook_target (name, host, url_enc, secret_enc, events_json, created_at, modified_at)"
                          " VALUES (?, 'h', 'u', 's', ?, 'x', 'x')", (name, json.dumps(events)))
        db.migrate(c)
        assert [tuple(r) for r in c.execute("SELECT name, event, filters_json, enabled, health, last_error FROM webhook_target ORDER BY id")] == [
            ("all", "goal.done", "{}", 1, "ok", None), ("runs", "run.finished", "{}", 1, "ok", None),
            ("briefing", None, "{}", 0, "needs_attention", "briefing.sent is gone: choose an event"), ("goals", "goal.done", "{}", 1, "ok", None)]
        assert [json.loads(r[0]) for r in c.execute("SELECT fields_json FROM webhook_target ORDER BY id")] == [
            list(targets.TICKED["goal.done"]), list(targets.TICKED["run.finished"]), [], list(targets.TICKED["goal.done"])]


def test_a_target_with_no_event_gets_nothing_until_one_is_chosen_with_the_code(owner, web, conn):
    t = made(owner)
    with db.write(conn):  # as the migration leaves one that took only briefing.sent
        conn.execute("UPDATE webhook_target SET event = NULL, fields_json = '[]', enabled = 0, health = 'needs_attention', last_error = 'briefing.sent is gone:"
                     " choose an event' WHERE id = ?", (t["id"],))
    assert owner.patch(f"{T}/{t['id']}", json={"enabled": True}).status_code == 200
    done(owner)
    assert deliveries(conn) == []
    [shown] = owner.get(T).json()["targets"]
    assert (shown["event"], shown["health"], shown["last_error"]) == (None, "needs_attention", "briefing.sent is gone: choose an event")
    assert owner.patch(f"{T}/{t['id']}", json={"filters": {"tags": ["home"]}, "code": owner.code()}).status_code == 422
    assert owner.patch(f"{T}/{t['id']}", json={"event": "goal.done"}).json()["error"]["code"] == "code_required"
    assert owner.patch(f"{T}/{t['id']}", json={"fields": ["title"], "code": owner.code()}).status_code == 422
    r = owner.patch(f"{T}/{t['id']}", json={"event": "goal.done", "code": owner.code()}).json()
    assert (r["event"], r["health"], r["last_error"], r["fields"]) == ("goal.done", "ok", None, list(targets.TICKED["goal.done"]))
    done(owner)
    assert len(deliveries(conn)) == 1


# --- the fields you tick ---------------------------------------------------------------------------------------


GOAL, RUN = targets.FIELDS["goal.done"], targets.FIELDS["run.finished"]


def bodies(conn) -> dict[int, dict]:
    """Each target's last delivery, as it will be sent."""
    return {d["target_id"]: json.loads(d["body"]) for d in deliveries(conn)}


def rich_goal(owner, agent) -> tuple[dict, dict]:
    """A goal with every field set, and its parent, then done: a comment, an attachment and a colour it has aren't sent."""
    clipper = agent("clipper")
    parent = owner.post(GOALS, json={"title": "Move house", "horizon": "month", "date": TODAY}).json()
    owner.post(GOALS, json={"title": "Pack", "parent_id": parent["id"]})  # open: the parent isn't done by its last step
    g = owner.post(GOALS, json={"title": "Book the room", "horizon": "day", "date": TODAY, "start_time": "09:00", "end_time": "09:30",
                                "parent_id": parent["id"], "tags": ["home", "admin"], "assignee_id": clipper["id"], "color": "#df496d",
                                "notes_md": "Ask for the **corner** room"})
    assert g.status_code == 201, g.text
    g = g.json()
    kid, _ = (owner.post(GOALS, json={"title": title, "parent_id": g["id"]}).json() for title in ("Call them", "Pay"))
    assert owner.patch(f"{GOALS}/{kid['id']}", json={"done_date": TODAY}).status_code == 200
    assert owner.post(f"{GOALS}/{g['id']}/comments", json={"body_md": "e2e-only-canary-comment"}).status_code == 201
    r = owner.post(f"{GOALS}/{g['id']}/attachments", files={"file": ("e2e-only-canary-file.txt", b"e2e-only-canary-content", "text/plain")})
    assert r.status_code == 201, r.text
    assert owner.patch(f"{GOALS}/{g['id']}", json={"done_date": TODAY}).status_code == 200
    return g, clipper | {"parent": parent}


def test_a_goal_done_sends_every_field_on_offer_from_loams_own_data_when_all_are_ticked(owner, web, conn, agent):  # noqa: F811
    every = made(owner, fields=list(GOAL))["id"]
    g, clipper = rich_goal(owner, agent)
    sent = bodies(conn)[every]
    assert list(sent) == ["type", "timestamp", "data"] and sent["type"] == "goal.done"
    assert sent["data"] == {"goal_id": g["id"], "title": "Book the room", "horizon": "day", "done_date": TODAY, "period_start": TODAY,
                            "period_end": TODAY, "start_time": "09:00", "end_time": "09:30", "tags": ["admin", "home"], "assignee": "clipper",
                            "assignee_id": clipper["id"], "parent": {"goal_id": clipper["parent"]["id"], "title": "Move house", "horizon": "month"},
                            "progress": {"done": 1, "total": 2}, "recurring": False, "occurrence_date": None, "comment_count": 1,
                            "attachment_count": 1, "notes": "Ask for the **corner** room", "notes_truncated": False}
    assert list(sent["data"]) == list(targets.SAMPLES["goal.done"])  # the sample's order, and nothing else


def test_an_occurrence_says_it_recurs_and_which_date_it_is(owner, web, conn):
    every = made(owner, fields=list(GOAL))["id"]
    series = owner.post(GOALS, json={"title": "Water the plants", "horizon": "day", "date": TODAY, "recur": {"freq": "daily"}}).json()
    assert owner.patch(f"{GOALS}/{series['id']}", json={"done_date": TODAY}).status_code == 200
    data = bodies(conn)[every]["data"]
    assert (data["goal_id"], data["recurring"], data["occurrence_date"], data["parent"]) == (series["id"], True, TODAY, None)


@pytest.mark.parametrize("field", GOAL)
def test_a_goal_done_sends_exactly_the_one_field_ticked_and_the_frame(owner, web, conn, agent, field):  # noqa: F811
    every = made(owner, fields=list(GOAL))["id"]
    one = made(owner, url="https://hooks.example/one", fields=[field])["id"]
    rich_goal(owner, agent)
    full, sent = bodies(conn)[every], bodies(conn)[one]
    alone = {field: full["data"][field]} | ({f"{field}_truncated": False} if field == "notes" else {})
    assert sent == {"type": "goal.done", "timestamp": full["timestamp"], "data": alone}


def ran(orchestrator, owner, conn, who: dict, **result) -> int:  # noqa: F811
    """A run of `who` with its tools, skills and level set, ended with `result`."""
    run = start(orchestrator, who["id"])
    with db.write(conn):
        conn.execute("UPDATE agent_run SET skills_json = ?, level = 1, level_why = 'e2e-only-canary-why' WHERE id = ?",
                     (json.dumps([{"id": 1, "name": "triage", "version": 2, "version_id": 9}]), run["run_id"]))
    finish(orchestrator, run["run_id"], **{"exit_code": 0, "cost_usd": 0.42, "summary": "Filed 3 articles",
                                           "tools": [{"name": "create_goal", "calls": 2}, {"name": "Read", "calls": 1, "errors": 1}],
                                           "transcript": "e2e-only-canary-transcript"} | result)
    return run["run_id"]


def test_a_run_finished_sends_every_field_on_offer_when_all_are_ticked(owner, web, conn, orchestrator, agent):  # noqa: F811
    every = made(owner, event="run.finished", fields=list(RUN))["id"]
    assistant = agent("assistant", keep_transcripts=True)
    run_id = ran(orchestrator, owner, conn, assistant)
    row = conn.execute("SELECT started_at, ended_at FROM agent_run WHERE id = ?", (run_id,)).fetchone()
    data = bodies(conn)[every]["data"]
    assert data == {"run_id": run_id, "agent_id": assistant["id"], "agent": "assistant", "outcome": "ok", "trigger": "manual",
                    "started_at": row["started_at"], "ended_at": row["ended_at"], "duration_s": data["duration_s"], "exit_code": 0,
                    "cost_usd": 0.42, "level": "restricted", "agent_version": 1, "skills": ["triage"], "tools": ["create_goal", "Read"],
                    "summary": "Filed 3 articles", "summary_truncated": False}
    assert isinstance(data["duration_s"], int) and 0 <= data["duration_s"] < 60
    assert list(data) == list(targets.SAMPLES["run.finished"])


@pytest.mark.parametrize("field", RUN)
def test_a_run_finished_sends_exactly_the_one_field_ticked_and_the_frame(owner, web, conn, orchestrator, agent, field):  # noqa: F811
    every = made(owner, event="run.finished", fields=list(RUN))["id"]
    one = made(owner, url="https://hooks.example/one", event="run.finished", fields=[field])["id"]
    ran(orchestrator, owner, conn, agent("assistant"))
    full, sent = bodies(conn)[every], bodies(conn)[one]
    alone = {field: full["data"][field]} | ({f"{field}_truncated": False} if field == "summary" else {})
    assert sent == {"type": "run.finished", "timestamp": full["timestamp"], "data": alone}


def test_notes_and_a_summary_go_only_when_ticked_and_are_cut_at_4000_characters(owner, web, conn, orchestrator, agent):  # noqa: F811
    today = made(owner)["id"]
    notes = made(owner, url="https://hooks.example/notes", fields=["goal_id", "notes"])["id"]
    long, exact = "n" * 4000 + "e2e-only-cut", "m" * 4000
    for text, cut in ((long, True), (exact, False), ("", False)):
        done(owner, notes_md=text)
        sent = bodies(conn)
        assert "notes" not in sent[today]["data"] and "notes_truncated" not in sent[today]["data"]
        assert (sent[notes]["data"]["notes"], sent[notes]["data"]["notes_truncated"]) == (text[:4000], cut)
    runs_ = made(owner, url="https://hooks.example/runs", event="run.finished")["id"]
    summary = made(owner, url="https://hooks.example/summary", event="run.finished", fields=["summary"])["id"]
    run = start(orchestrator, agent("assistant")["id"])
    with db.write(conn):  # longer than a runner may send (runs.SUMMARY_MAX), as one may be one day
        conn.execute("UPDATE agent_run SET summary = ? WHERE id = ?", ("s" * 4001, run["run_id"]))
        targets.run_finished(conn, run["run_id"], "ok")
    sent = bodies(conn)
    assert "summary" not in sent[runs_]["data"]
    assert sent[summary]["data"] == {"summary": "s" * 4000, "summary_truncated": True}


def test_a_private_goal_sends_private_and_nothing_of_its_notes_tags_or_parents_title(owner, web, conn):
    every = made(owner, fields=list(GOAL))["id"]
    parent = owner.post(GOALS, json={"title": "Move house", "horizon": "month", "date": TODAY}).json()
    owner.post(GOALS, json={"title": "Pack", "parent_id": parent["id"]})
    g = owner.post(GOALS, json={"title": "See the doctor #health", "horizon": "day", "date": TODAY, "parent_id": parent["id"],
                                "notes_md": "e2e-only-canary-private-notes", "private": True}).json()
    assert owner.patch(f"{GOALS}/{g['id']}", json={"done_date": TODAY}).status_code == 200
    data = bodies(conn)[every]["data"]
    assert (data["title"], data["notes"], data["notes_truncated"], data["tags"]) == ("private", None, False, [])
    assert data["parent"] == {"goal_id": parent["id"], "title": None, "horizon": "month"}
    assert "doctor" not in deliveries(conn)[-1]["body"] and "canary" not in deliveries(conn)[-1]["body"]


def test_a_private_occurrence_sends_private_and_nothing_of_its_series_notes_tags_or_parents_title(owner, web, conn):
    every = made(owner, fields=list(GOAL))["id"]
    parent = owner.post(GOALS, json={"title": "e2e-only-canary-parent", "horizon": "month", "date": TODAY}).json()
    owner.post(GOALS, json={"title": "Pack", "parent_id": parent["id"]})
    series = owner.post(GOALS, json={"title": "e2e-only-canary-title #e2e-only-canary-tag", "horizon": "day", "date": TODAY, "recur": {"freq": "daily"},
                                     "parent_id": parent["id"], "notes_md": "e2e-only-canary-notes", "private": True})
    assert series.status_code == 201, series.text
    assert owner.patch(f"{GOALS}/{series.json()['id']}", json={"done_date": TODAY}).status_code == 200
    [d] = [d for d in deliveries(conn) if json.loads(d["body"])["data"]["goal_id"] == series.json()["id"]]
    data = json.loads(d["body"])["data"]
    assert (data["title"], data["notes"], data["notes_truncated"], data["tags"]) == ("private", None, False, [])
    assert (data["recurring"], data["occurrence_date"], data["parent"]) == (True, TODAY, {"goal_id": parent["id"], "title": None, "horizon": "month"})
    assert "canary" not in d["body"]


def test_nothing_is_built_when_no_target_takes_the_event(owner, web, conn, orchestrator, agent, monkeypatch):  # noqa: F811
    """No target on for the event: its body isn't built, so nothing in building it can fail the change it reports."""
    goals_ = made(owner)["id"]
    runs_ = made(owner, url="https://hooks.example/runs", event="run.finished")["id"]  # another event's

    def built(*_a, **_k):
        raise AssertionError("built a body no target takes")
    monkeypatch.setattr(targets, "capped", built)  # every body is built with it
    monkeypatch.setattr(targets, "record", built)
    for off, on in ((goals_, runs_), (runs_, goals_)):
        assert owner.patch(f"{T}/{off}", json={"enabled": False}).status_code == 200
        assert owner.patch(f"{T}/{on}", json={"enabled": True}).status_code == 200
        if off == goals_:
            done(owner)  # done all the same
        else:
            finish(orchestrator, start(orchestrator, agent("assistant")["id"])["run_id"])
    assert deliveries(conn) == []


def test_a_private_run_sends_its_summary_as_private_and_a_chat_run_none(owner, web, conn, orchestrator, agent):  # noqa: F811
    every = made(owner, event="run.finished", fields=list(RUN))["id"]
    assistant = agent("assistant")
    run = start(orchestrator, assistant["id"])
    with db.write(conn):
        conn.execute("UPDATE agent_run SET level = 2 WHERE id = ?", (run["run_id"],))
    finish(orchestrator, run["run_id"], summary="e2e-only-canary-private-summary")
    data = bodies(conn)[every]["data"]
    assert (data["level"], data["summary"], data["summary_truncated"]) == ("private", "private", False)
    new_chat(owner, assistant["id"], "e2e-only-canary-question")
    chat_run = take(orchestrator, assistant["id"])
    finish(orchestrator, chat_run["run_id"], reply="e2e-only-canary-reply")
    data = bodies(conn)[every]["data"]
    assert (data["run_id"], data["trigger"], data["summary"], data["summary_truncated"]) == (chat_run["run_id"], "chat", None, False)
    assert "canary" not in "".join(d["body"] for d in deliveries(conn))


def test_comments_attachments_transcripts_tool_data_and_why_a_run_was_raised_are_never_sent_whatever_is_ticked(owner, web, conn, orchestrator, agent):  # noqa: F811
    """The canary: every field ticked, and none of what's never on offer in any delivery, by value or by name."""
    goals_, runs_ = made(owner, fields=list(GOAL))["id"], made(owner, url="https://hooks.example/runs", event="run.finished", fields=list(RUN))["id"]
    rich_goal(owner, agent)
    assistant = agent("assistant", keep_transcripts=True)
    ran(orchestrator, owner, conn, assistant)
    new_chat(owner, assistant["id"], "e2e-only-canary-question")
    finish(orchestrator, take(orchestrator, assistant["id"])["run_id"], reply="e2e-only-canary-reply")
    assert conn.execute("SELECT count(*) FROM run_transcript WHERE content LIKE '%e2e-only-canary%'").fetchone()[0] == 1  # kept, not sent
    sent = [json.loads(d["body"]) for d in deliveries(conn)]
    assert {d["target_id"] for d in deliveries(conn)} == {goals_, runs_} and len(sent) >= 3
    for b in sent:
        assert set(b) == {"type", "timestamp", "data"} and set(b["data"]) == set(targets.SAMPLES[b["type"]])
        assert "canary" not in json.dumps(b) and "df496d" not in json.dumps(b)
    names = {k for b in sent for k in b["data"]}
    assert not names & {"comments", "attachments", "color", "ceiling", "copied_from", "done_auto", "series_id", "transcript", "level_why",
                        "reply", "messages", "notes_md"}


def test_a_delivery_is_trimmed_when_its_recorded_so_a_later_change_of_fields_doesnt_reshape_it(owner, web, conn):
    t = made(owner, fields=["goal_id", "title"])
    g = done(owner)
    assert owner.patch(f"{T}/{t['id']}", json={"fields": ["goal_id", "notes"], "code": owner.code()}).status_code == 200
    web.answers = [httpx.Response(503), httpx.Response(200)]
    deliver(owner.app)
    web.later(minutes=2)
    deliver(owner.app)
    first, second = web.requests
    assert first.content == second.content and json.loads(first.content)["data"] == {"goal_id": g["id"], "title": "Book the room"}


def test_a_field_loam_adds_later_isnt_sent_until_its_ticked(owner, web, conn, monkeypatch):
    t = made(owner)
    monkeypatch.setitem(targets.SAMPLES, "goal.done", targets.SAMPLES["goal.done"] | {"mood": "calm"})
    monkeypatch.setitem(targets.FIELDS, "goal.done", (*GOAL, "mood"))
    real = targets.record
    monkeypatch.setattr(targets, "record", lambda c, event, data, facts: real(c, event, data | {"mood": "calm"}, facts))
    done(owner)
    assert list(bodies(conn)[t["id"]]["data"]) == ["goal_id", "title", "horizon", "done_date"]
    assert owner.patch(f"{T}/{t['id']}", json={"fields": ["goal_id", "mood"], "code": owner.code()}).status_code == 200
    done(owner)
    assert bodies(conn)[t["id"]]["data"]["mood"] == "calm"


def test_a_stored_filter_the_event_has_no_facts_for_matches_nothing():
    assert targets.matches({"colour": ["red"]}, {"tags": ["home"], "assignees": []}) is False
    assert targets.matches({"colour": []}, {"tags": ["home"], "assignees": []}) is True  # empty: as left out


# --- sending: signed, retried, dropped -------------------------------------------------------------------------------


def test_the_reference_check_verifies_every_try_and_the_id_stays_the_same(owner, web, conn):
    secret = made(owner)["secret"]
    assert secret.startswith("whsec_") and len(base64.b64decode(secret[6:])) == 32
    web.answers = [httpx.Response(503), httpx.Response(200, content=b"thanks")]
    done(owner)
    assert deliver(app := owner.app) == 1
    web.later(minutes=2)
    assert deliver(app) == 1
    first, second = web.requests
    for r in (first, second):
        assert verify(secret, r.headers, r.content) and r.headers["content-type"] == "application/json"
        assert r.url.host == "93.184.216.34" and r.headers["host"] == "hooks.example" and r.extensions["sni_hostname"] == "hooks.example"
    assert first.headers["webhook-id"] == second.headers["webhook-id"] == deliveries(conn)[0]["msg_id"]
    assert first.content == second.content
    assert not verify(targets.new_secret(), second.headers, second.content)
    assert not verify(secret, second.headers, second.content.replace(b"Book", b"Look"))
    [d] = deliveries(conn)
    assert (d["status"], d["tries"], d["answer"], d["body"]) == ("delivered", 2, 200, None)


def test_the_signature_matches_standard_webhooks_published_example():
    """The example the spec's libraries test against (svix), so `sign` and `verify` can't agree on a mistake."""
    assert targets.sign("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "msg_p5jXN8AQM9LWM0D4loKWxJek", "1614265330",
                        b'{"test": 2432232314}') == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_the_scheduler_sends_whats_due_at_its_tick(owner, web, conn):
    made(owner)
    done(owner)
    sched = Scheduler(owner.app.state.integrations)

    async def tick():
        await sched.tick()
        [task] = [t for t in sched._tasks if t.get_name() == "loam-targets"]
        await task
    asyncio.run(tick())
    [r] = web.requests
    assert json.loads(r.content)["type"] == "goal.done" and deliveries(conn)[0]["status"] == "delivered"


def test_a_delivery_loam_cant_send_is_dropped_and_the_others_still_go(owner, web, conn, monkeypatch):
    made(owner, name="Broken")
    made(owner, name="Lights")
    real = targets.attempt

    async def broken(url, own_network, secret, msg_id, body, name, **kw):
        if name == "Broken":
            raise KeyError("a bug")
        return await real(url, own_network, secret, msg_id, body, name, **kw)
    monkeypatch.setattr(targets, "attempt", broken)
    done(owner)
    assert deliver(owner.app) == 2
    assert [d["status"] for d in deliveries(conn)] == ["dropped", "delivered"] and len(web.requests) == 1
    assert [t["health"] for t in owner.get(T).json()["targets"]] == ["needs_attention", "ok"]


def test_the_schedule_is_one_five_thirty_minutes_two_six_twelve_hours_with_jitter_then_the_delivery_is_dropped():
    assert [targets.next_wait(n, jitter=lambda a, b: 1) for n in range(1, 8)] == [60, 300, 1800, 7200, 21_600, 43_200, None]
    assert targets.next_wait(1, jitter=lambda a, b: a) == 54 and targets.next_wait(1, jitter=lambda a, b: b) == pytest.approx(66)
    assert targets.next_wait(1, 600, jitter=lambda a, b: 1) == 600  # a 429's Retry-After, when it's longer
    assert targets.next_wait(1, 10 ** 9, jitter=lambda a, b: 1) == 43_200  # up to the last step


@pytest.mark.parametrize("answer", [httpx.Response(500), httpx.Response(408), httpx.Response(429, headers={"Retry-After": "120"}),
                                    httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
def test_a_network_error_a_timeout_408_429_and_5xx_are_tried_on_the_schedule_then_dropped(owner, web, conn, answer):
    made(owner)
    web.answers = [answer]
    done(owner)
    asked = 120 if isinstance(answer, httpx.Response) and answer.status_code == 429 else 0
    for n, step in enumerate(targets.RETRIES, start=1):
        assert deliver(owner.app) == 1
        [d] = deliveries(conn)
        wait = (datetime.fromisoformat(d["next_at"]) - owner.app.state.integrations.now()).total_seconds()
        assert (d["status"], d["tries"]) == ("pending", n)
        assert step * 0.9 - 2 <= wait <= max(step, asked) * 1.1 + 1
        assert deliver(owner.app) == 0  # not due yet
        web.later(seconds=max(step, asked) * 1.1 + 1)
    assert deliver(owner.app) == 1
    [d] = deliveries(conn)
    assert (d["status"], d["tries"], d["body"], d["next_at"]) == ("dropped", 7, None, None)
    [t] = owner.get(T).json()["targets"]
    assert t["health"] == "needs_attention" and t["last_error"].endswith("loam dropped a goal.done event after 7 tries.")
    assert URL not in t["last_error"] and "e2e-only" not in t["last_error"]


@pytest.mark.parametrize("status", [400, 401, 404, 410, 301, 302, 307])
def test_another_4xx_or_a_redirect_is_dropped_at_once_and_no_redirect_is_followed(owner, web, conn, status):
    made(owner)
    web.answers = [httpx.Response(status, headers={"Location": "https://elsewhere.example/"})]
    done(owner)
    assert deliver(owner.app) == 1
    [d] = deliveries(conn)
    assert (d["status"], d["tries"], d["answer"]) == ("dropped", 1, status) and len(web.requests) == 1
    [t] = owner.get(T).json()["targets"]
    assert t["health"] == "needs_attention"
    web.answers = [httpx.Response(200)]
    done(owner)
    deliver(owner.app)
    assert owner.get(T).json()["targets"][0]["health"] == "ok"  # one went through


def test_a_paused_target_waits_and_a_deleted_one_takes_its_deliveries_with_it(owner, web, conn):
    t = made(owner)
    done(owner)
    owner.patch(f"{T}/{t['id']}", json={"enabled": False})
    assert deliver(owner.app) == 0 and web.requests == []
    owner.patch(f"{T}/{t['id']}", json={"enabled": True})
    assert deliver(owner.app) == 1
    done(owner)
    assert owner.delete(f"{T}/{t['id']}").status_code == 204
    assert deliveries(conn) == [] and deliver(owner.app) == 0


def test_deliveries_go_after_thirty_days(owner, web, conn):
    made(owner)
    done(owner)
    targets.purge(conn, datetime.now(UTC) + timedelta(days=29))
    assert len(deliveries(conn)) == 1
    targets.purge(conn, datetime.now(UTC) + timedelta(days=31))
    assert deliveries(conn) == []


# --- which addresses ---------------------------------------------------------------------------------------------


def attempt(url: str, own_network: bool = False, receiver: Receiver | None = None) -> targets.Answer:
    receiver = receiver or Receiver()
    return asyncio.run(targets.attempt(url, own_network, targets.new_secret(), "01TEST", b"{}", "It", transport=httpx.MockTransport(receiver),
                                       resolve=resolve))


@pytest.mark.parametrize("own_network", [False, True])
@pytest.mark.parametrize("url", ["https://127.0.0.1/", "https://[::1]/", "http://localhost.example/", "https://169.254.169.254/latest/meta-data",
                                 "https://[fe80::1]/", "https://0.0.0.0/", "https://[::]/", "https://224.0.0.1/", "https://[ff02::1]/",
                                 "https://172.18.0.5/", "https://[::ffff:127.0.0.1]/", "https://metadata.example/", "https://infisical:8200/",
                                 "https://mixed.example/", "https://[fd00:ec2::254]/", "https://100.100.100.200/"])
def test_loopback_link_local_metadata_unspecified_multicast_and_loams_own_network_are_refused_whatever_the_switch(web, url, own_network):
    NAMES["localhost.example"] = ["127.0.0.1"]
    got = Receiver()
    answer = attempt(url, own_network, got)
    assert got.requests == [] and not answer.ok and not answer.again
    if "localhost" not in url and "0.0.0.0" not in url and "[::]" not in url and "224" not in url and "ff02" not in url:
        assert "never calls" in answer.said


@pytest.mark.parametrize("url", ["https://192.168.1.20:8123/api/webhook/x", "https://10.1.2.3/", "https://100.100.1.1/", "https://[fd00::7]/",
                                 "https://home.example/"])
def test_a_private_address_is_called_only_with_own_network_on(web, url):
    got = Receiver()
    off = attempt(url, False, got)
    assert got.requests == [] and "If it's on your own network, switch that on" in off.said
    assert attempt(url, True, got).ok and len(got.requests) == 1


def test_plain_http_only_to_a_private_address_with_own_network_on(owner, web):
    assert attempt("http://192.168.1.20:8123/api/webhook/x", True).ok
    public = attempt("http://hooks.example/", True)
    assert not public.ok and "https:// only" in public.said
    r = owner.post(T, json={"name": "Hass", "url": "http://192.168.1.20:8123/x", "event": "goal.done", "code": owner.code()})
    assert r.status_code == 422 and "own network" in r.json()["error"]["message"]


def test_switching_own_network_off_on_a_plain_http_target_is_refused_as_saving_one_would_be(owner, web, conn):
    t = made(owner, url="http://192.168.1.20:8123/api/webhook/x", own_network=True)
    before = state(conn)
    r = owner.patch(f"{T}/{t['id']}", json={"own_network": False, "code": owner.code()})
    assert r.status_code == 422 and "own network" in r.json()["error"]["message"] and state(conn) == before


def test_the_networks_loam_is_attached_to_come_from_the_kernels_routes():
    routes = ("Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
              "eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
              "eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
              "eth1\t0014A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n")
    if __import__("sys").byteorder != "little":
        pytest.skip("the sample is a little-endian machine's")
    routes6 = ("fd000000000000000000000000000000 40 00000000000000000000000000000000 00 00000000000000000000000000000000 00000100 00000001 00000000 00000001 eth0\n"
               "00000000000000000000000000000000 00 00000000000000000000000000000000 00 fd000000000000000000000000000001 00000400 00000001 00000000 00000003 eth0\n")
    assert targets.attached(routes, routes6) == [ipaddress.ip_network("172.18.0.0/16"), ipaddress.ip_network("192.168.20.0/24"),
                                                 ipaddress.ip_network("fd00::/64")]
    assert isinstance(targets.own_networks(), list)


# --- the fresh code ------------------------------------------------------------------------------------------------


def state(conn) -> tuple:
    return ([tuple(r) for r in conn.execute("SELECT * FROM webhook_target")], [tuple(r) for r in conn.execute("SELECT * FROM destination_log")],
            conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0])


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def test_adding_needs_a_fresh_code_and_a_missing_wrong_or_reused_one_changes_nothing(owner, web, conn):
    body = {"name": "Home Assistant", "url": URL, "event": "goal.done"}
    before = state(conn)
    r = owner.post(T, json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (400, "code_required") and state(conn) == before
    code = owner.code()
    r = owner.post(T, json=body | {"code": wrong(code)})
    assert (r.status_code, r.json()["error"]["code"]) == (400, "invalid_code") and state(conn) == before
    assert owner.post(T, json=body | {"code": code}).status_code == 201
    before = state(conn)
    r = owner.post(T, json=body | {"code": code})
    assert (r.status_code, r.json()["error"]["code"]) == (400, "invalid_code") and state(conn) == before
    [(at, who, name, action, fields)] = [tuple(r)[1:6] for r in conn.execute("SELECT * FROM destination_log")]
    assert (who, name, action) == (0, "hooks.example", "created") and URL not in fields


@pytest.mark.parametrize("change", [{"url": "https://hooks.example/other"}, {"own_network": True}, {"event": "run.finished"},
                                    {"filters": {"tags": ["home"]}}, {"filters": {"assignees": [7]}}, {"fields": ["goal_id", "notes"]},
                                    {"fields": ["goal_id", "title", "horizon"]}])
def test_a_new_address_switch_event_filter_or_field_need_a_fresh_code_and_a_wrong_or_reused_one_changes_nothing(owner, web, conn, change):
    t = made(owner)
    before = state(conn)
    r = owner.patch(f"{T}/{t['id']}", json=change)
    assert r.json()["error"]["code"] == "code_required" and state(conn) == before
    code = owner.code()
    assert owner.patch(f"{T}/{t['id']}", json=change | {"code": wrong(code)}).json()["error"]["code"] == "invalid_code" and state(conn) == before
    r = owner.patch(f"{T}/{t['id']}", json=change | {"code": code})
    assert r.status_code == 200, r.text
    after = state(conn)
    assert owner.patch(f"{T}/{t['id']}", json={"url": "https://hooks.example/third", "code": code}).json()["error"]["code"] == "invalid_code"
    assert state(conn) == after


def test_a_name_pausing_the_same_event_filters_and_fields_and_deleting_need_no_code(owner, web, conn):
    t = made(owner, tags=["Home", "admin"])
    for change in ({"name": "Lights"}, {"enabled": False}, {"event": "goal.done"}, {"own_network": False},
                   {"filters": {"tags": ["#admin", "home"]}}, {"event": "goal.done", "filters": {"tags": ["home", "admin", "home"]}},
                   {"fields": ["done_date", "title", "horizon", "goal_id", "title"]}):
        assert owner.patch(f"{T}/{t['id']}", json=change).status_code == 200, change
    assert owner.get(T).json()["targets"][0] | {"modified_at": None, "created_at": None} == {
        "id": t["id"], "name": "Lights", "host": "hooks.example", "own_network": False, "event": "goal.done",
        "filters": {"tags": ["admin", "home"]}, "fields": ["goal_id", "title", "horizon", "done_date"], "enabled": False,
        "health": "ok", "last_error": None, "created_at": None, "modified_at": None}
    assert owner.delete(f"{T}/{t['id']}").status_code == 204 and owner.get(T).json()["targets"] == []


def test_a_new_secret_needs_a_fresh_code_and_replaces_the_old_one_at_once(owner, web, conn):
    t = made(owner)
    assert owner.post(f"{T}/{t['id']}/secret", json={}).json()["error"]["code"] == "code_required"
    code = owner.code()
    assert owner.post(f"{T}/{t['id']}/secret", json={"code": wrong(code)}).json()["error"]["code"] == "invalid_code"
    done(owner)
    new = owner.post(f"{T}/{t['id']}/secret", json={"code": code}).json()["secret"]
    assert new != t["secret"]
    assert owner.post(f"{T}/{t['id']}/secret", json={"code": code}).json()["error"]["code"] == "invalid_code"
    deliver(owner.app)
    [r] = web.requests
    assert verify(new, r.headers, r.content) and not verify(t["secret"], r.headers, r.content)  # what was pending too


def test_no_agent_reaches_targets(app, owner, web):
    made(owner)
    made_agent = owner.post(AGENTS, json={"name": "assistant", "scopes": ["read", "write"]}).json()
    token = owner.post(f"{AGENTS}/{made_agent['id']}/tokens").json()["token"]
    as_agent = bearer(app, token)
    assert as_agent.get(f"{API}/targets").status_code == 404
    assert as_agent.get(f"{UI}/targets").status_code == 401
    assert as_agent.post(f"{UI}/targets", json={"name": "x", "url": URL, "event": "goal.done"}).status_code in (401, 403)
    assert "targets" not in json.dumps(as_agent.get(f"{API}/openapi.json").json()["paths"])


# --- Send a test -------------------------------------------------------------------------------------------------------


def test_send_a_test_says_what_happened_in_plain_words(owner, web):
    def said(url: str, answer=None, **more) -> dict:
        web.answers = [answer or httpx.Response(204)]
        r = owner.post(f"{T}/test", json={"url": url, "name": "Home Assistant", "event": "goal.done", **more})
        assert r.status_code == 200, r.text
        return r.json()
    assert said(URL) == {"ok": True, "said": "Home Assistant answered 204: it works.", "status": 204}
    assert said(URL, httpx.Response(404))["said"] == "Home Assistant answered 404: check the address."
    assert said(URL, httpx.Response(503))["said"] == "Home Assistant answered 503: a problem on its side. Try again later."
    assert said(URL, httpx.ReadTimeout("slow"))["said"] == "hooks.example didn't answer within 10 seconds."
    assert said(URL, httpx.RemoteProtocolError("gone"))["said"] == "The connection to hooks.example broke off."
    assert "a redirect, which loam doesn't follow" in said(URL, httpx.Response(302, headers={"Location": "https://x.example/"}))["said"]
    assert said(URL, httpx.ConnectError("no"))["said"] == "loam couldn't reach hooks.example. Check the address, and that it's on."
    assert said("https://nowhere.example/")["said"] == "loam couldn't reach nowhere.example. Check the address, and that it's on."
    assert said("https://192.168.1.20:8123/api/webhook/x")["said"] == ("192.168.1.20 is on a private network. If it's on your own network,"
                                                                         " switch that on.")
    assert said("https://infisical/")["said"] == "infisical is an address loam never calls (loam itself, its own network or the cloud's metadata)."
    calls = len(web.requests)
    assert said("https://169.254.169.254/")["ok"] is False and len(web.requests) == calls


def test_send_a_test_never_takes_the_switch_from_its_body_so_it_reaches_no_private_address_without_the_code(owner, web, conn):
    """The switch takes the code: a test of an address not saved yet is as without it, and a saved target's as it was saved."""
    relay = "http://192.168.1.20:22/relay/0?turn=on"
    r = owner.post(f"{T}/test", json={"url": relay, "own_network": True})
    assert r.status_code == 422  # no such field
    r = owner.post(f"{T}/test", json={"url": relay, "event": "goal.done"})
    assert r.status_code == 422 and "own network" in r.json()["error"]["message"]
    r = owner.post(f"{T}/test", json={"url": "https://192.168.1.20:8123/api/webhook/x", "event": "goal.done"})
    assert r.json()["said"] == "192.168.1.20 is on a private network. If it's on your own network, switch that on."
    t = made(owner, url="https://home.example/api/webhook/x")  # saved with the switch off
    assert owner.post(f"{T}/test", json={"target_id": t["id"], "own_network": True}).status_code == 422
    r = owner.post(f"{T}/test", json={"target_id": t["id"]})
    assert r.json()["ok"] is False and "switch that on" in r.json()["said"]
    assert owner.post(f"{T}/test", json={"url": URL, "target_id": t["id"]}).status_code == 422
    assert web.requests == []
    on = made(owner, url="https://home.example/api/webhook/y", own_network=True, name="Lights")  # with the code: it may
    assert owner.post(f"{T}/test", json={"target_id": on["id"]}).json()["ok"] and len(web.requests) == 1


def test_send_a_test_posts_the_event_as_shaped_with_sample_values_and_test_true(owner, web, conn):
    r = owner.post(f"{T}/test", json={"url": URL, "event": "run.finished", "fields": ["summary", "run_id"]})
    assert r.json()["ok"], r.text
    sent = json.loads(web.requests[-1].content)
    assert list(sent) == ["type", "test", "timestamp", "data"] and (sent["type"], sent["test"]) == ("run.finished", True)
    assert sent["data"] == {"run_id": 4812, "summary": "Filed 3 articles under Reading.", "summary_truncated": False}
    assert owner.post(f"{T}/test", json={"url": URL}).status_code == 422  # which event, for an address not saved yet
    assert owner.post(f"{T}/test", json={"url": URL, "event": "goal.done", "fields": ["summary"]}).status_code == 422
    # A saved target: its own shape, or the form's before it's saved, and its own event's TICKED for another event
    t = made(owner, event="run.finished", fields=["agent", "outcome"])
    for shape, data in (({}, {"agent": "Clipper", "outcome": "ok"}), ({"fields": ["tags"], "event": "goal.done"}, {"tags": ["home", "admin"]}),
                        ({"event": "goal.done"}, {k: targets.SAMPLES["goal.done"][k] for k in targets.TICKED["goal.done"]})):
        assert owner.post(f"{T}/test", json={"target_id": t["id"], **shape}).json()["ok"]
        assert json.loads(web.requests[-1].content)["data"] == data, shape
    assert deliveries(conn) == []  # a test is no delivery


def test_send_a_test_is_limited_per_session(owner, web, monkeypatch):
    monkeypatch.setattr(targets, "TESTS", share.Limiter(2))
    assert [owner.post(f"{T}/test", json={"url": URL, "event": "goal.done"}).status_code for _ in range(3)] == [200, 200, 429]
    assert len(web.requests) == 2


def test_send_a_test_of_a_saved_target_signs_with_its_secret(owner, web):
    t = made(owner)
    r = owner.post(f"{T}/test", json={"target_id": t["id"]})
    assert r.json()["ok"] and r.json()["said"] == "Home Assistant answered 204: it works."
    assert verify(t["secret"], web.requests[-1].headers, web.requests[-1].content)


# --- write-only ------------------------------------------------------------------------------------------------------


def test_the_address_and_secret_are_in_no_answer_log_line_audit_or_backup_and_no_answer_body_is_kept(app, owner, web, conn, settings, monkeypatch, tmp_path):
    """The canary sweep (ADR 0061's): an address that is itself a secret, and the signing secret, are nowhere once
    they're saved: not in an answer, a log line, the audit, the database's files, a backup or an export. What the target
    answered isn't either."""
    canary = "e2e-only-canary-hook-Zq81vLw"
    url = f"https://hooks.example/api/webhook/{canary}"
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(handler.format(record))
    handler.setFormatter(logging.Formatter("%(name)s %(message)s"))
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [*root.handlers, handler])
    monkeypatch.setattr(root, "level", logging.DEBUG)
    secrets.install_redaction()
    answers = []

    def call(r):
        answers.append(r.text + json.dumps(dict(r.headers)))
        return r
    web.answers = [httpx.Response(200, content=b"e2e-only-answer-body " * 20)]
    call(owner.post(f"{T}/test", json={"url": url, "name": "Hass", "event": "goal.done"}))
    created = owner.post(T, json={"name": "Hass", "url": url, "event": "goal.done", "code": owner.code()})
    secret = created.json()["secret"]
    tid = created.json()["id"]
    call(owner.get(T))
    call(owner.patch(f"{T}/{tid}", json={"name": "Home"}))
    call(owner.post(f"{T}/test", json={"target_id": tid}))
    done(owner)
    deliver(app)
    web.answers = [httpx.Response(404)]
    done(owner)
    deliver(app)
    call(owner.get(T))
    call(owner.get(f"{T}/{tid}/deliveries"))
    rotated = owner.post(f"{T}/{tid}/secret", json={"code": owner.code()}).json()["secret"]
    call(owner.patch(f"{T}/{tid}", json={"url": url + "-2", "code": owner.code()}))
    call(owner.get(T))
    assert len(web.requests) == 4

    backup = cli.backup(conn, str(tmp_path / "backup.db"))
    files = {path: Path(path).read_bytes() for path in (settings.db_path, settings.db_path + "-wal", str(backup)) if Path(path).exists()}
    places = {"answers": "\n".join(answers), "log": "\n".join(lines), "export": json.dumps(cli.export(conn)),
              "audit": str([tuple(r) for r in conn.execute("SELECT * FROM destination_log")]),
              "deliveries": str([tuple(r) for r in conn.execute("SELECT * FROM webhook_delivery")])}
    assert "hooks.example" in places["log"] and "hooks.example" in places["audit"]
    for value in (canary, secret, secret[6:], rotated, rotated[6:], "e2e-only-answer-body"):
        for where, text in places.items():
            assert value not in text, where
        for path, data in files.items():
            assert value.encode() not in data, path
