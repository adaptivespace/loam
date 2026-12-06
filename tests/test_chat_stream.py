"""Streaming and Stop: a chat run's progress, the turn's partial, Stop, and the events stream the Chat page follows."""

import threading
import time

import pytest

from test_chat import CHAT, new_chat, say, shown, take
from test_runs import AGENTS, API, agent, bearer, clock, conn, due, error, finish, orchestrator, start, subscription  # noqa: F401  (fixtures)
from loam import chat, db


def progress(app, run: dict, partial: str = ""):
    return bearer(app, run["run_token"]).post(f"{API}/runs/{run['run_id']}/progress", json={"partial": partial})


def turn(owner, conversation_id: str) -> dict:
    return owner.get(f"{CHAT}/conversations/{conversation_id}").json()["messages"][-1]


def working(owner, orchestrator, app, agent_id: int, text: str = "What's on this week?") -> tuple[dict, dict]:
    """A conversation whose turn's run has fetched its bundle: (conversation, run)."""
    c = new_chat(owner, agent_id, text)
    run = take(orchestrator, agent_id)
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").status_code == 200
    return c, run


# --- Progress ---------------------------------------------------------------------------------------------------


def test_what_the_agent_has_written_so_far_is_the_turns_partial_until_the_reply_replaces_it(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    assert turn(owner, c["id"])["partial"] is None
    assert progress(app, run, "Monday: the").status_code == 204
    assert (turn(owner, c["id"])["state"], turn(owner, c["id"])["partial"]) == ("working", "Monday: the")
    assert progress(app, run, "Monday: the review.").status_code == 204  # the whole text each time
    assert turn(owner, c["id"])["partial"] == "Monday: the review."
    assert progress(app, run, "").status_code == 204  # only asks whether the run goes on: what's there stays
    assert turn(owner, c["id"])["partial"] == "Monday: the review."
    finish(orchestrator, run["run_id"], reply="Monday: the review. That's all.")
    t = turn(owner, c["id"])
    assert (t["state"], t["text"], t["partial"]) == ("done", "Monday: the review. That's all.", None)
    assert conn_partial(app, t["id"]) is None  # cleared, not only hidden


def conn_partial(app, message_id: str):
    with db.connect(app.state.settings.db_path) as c:
        return c.execute("SELECT partial FROM chat_message WHERE id = ?", (message_id,)).fetchone()[0]


def test_a_partial_is_scrubbed_of_the_secrets_loam_handed_out_and_cut_at_the_reply_limit(owner, orchestrator, agent, app, monkeypatch):
    from test_runs import CLAUDE_TOKEN
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    assert progress(app, run, f"My token is {CLAUDE_TOKEN}").status_code == 204
    assert CLAUDE_TOKEN not in turn(owner, c["id"])["partial"] and "[redacted]" in turn(owner, c["id"])["partial"]
    too_long = progress(app, run, "x" * (chat.REPLY_MAX + 1))
    assert too_long.status_code == 422
    # A token being written, cut off part-way: the whole-value replace can't see it, so its start is dropped.
    assert progress(app, run, f"Here it is: {CLAUDE_TOKEN[:20]}").status_code == 204
    assert turn(owner, c["id"])["partial"] == "Here it is:"
    assert progress(app, run, "Its prefix sk-ant-oat01 is public, and so is this.").status_code == 204  # not at the end: kept
    assert turn(owner, c["id"])["partial"] == "Its prefix sk-ant-oat01 is public, and so is this."
    # loam cuts again after its scrub, which can make a text longer than the runner sent it.
    monkeypatch.setattr(chat, "REPLY_MAX", 12)
    assert progress(app, run, f"{CLAUDE_TOKEN} and more").status_code == 204
    assert turn(owner, c["id"])["partial"] == "[redacted] a"


def test_a_partial_is_not_indexed_for_search_nor_in_a_later_runs_prompt(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    progress(app, run, "PAPAYAWORD half written")
    assert owner.get("/ui/api/search", params={"q": "PAPAYAWORD"}).json()["groups"] == []
    stopped = owner.post(f"{CHAT}/messages/{turn(owner, c['id'])['id']}/stop")
    assert stopped.status_code == 200, stopped.text
    say(owner, c["id"], "Go on")
    run = take(orchestrator, assistant["id"])
    prompt = bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").json()["prompt"]
    assert "PAPAYAWORD" not in prompt  # a failed turn is left out of the conversation, its partial with it


def test_only_the_runs_own_token_reports_its_progress(owner, orchestrator, agent, app):
    assistant, kim = agent("assistant"), agent("kim")
    _, run = working(owner, orchestrator, app, assistant["id"])
    _, other = working(owner, orchestrator, app, kim["id"])
    r = bearer(app, other["run_token"]).post(f"{API}/runs/{run['run_id']}/progress", json={"partial": "hi"})
    assert (r.status_code, error(r)) == (403, "run_access")
    r = orchestrator.post(f"{API}/runs/{run['run_id']}/progress", json={"partial": "hi"})
    assert (r.status_code, error(r)) == (403, "orchestrator_only")
    token = owner.post(f"{AGENTS}/{assistant['id']}/tokens")  # its agent token, not its run's
    assert token.status_code == 201, token.text
    r = bearer(app, token.json()["token"]).post(f"{API}/runs/{run['run_id']}/progress", json={"partial": "hi"})
    assert (r.status_code, error(r)) == (403, "run_access")
    assert owner.post(f"{API}/runs/{run['run_id']}/progress", json={"partial": "hi"}).status_code == 401  # no session reaches /api


def test_progress_is_refused_once_the_run_has_ended_so_the_runner_stops_the_agent(owner, orchestrator, agent, app, clock, conn):
    assistant = agent("assistant")
    # Ended by the orchestrator: the token stops working (401), which the runner takes as the end.
    _, run = working(owner, orchestrator, app, assistant["id"])
    finish(orchestrator, run["run_id"], status="failed", summary="Stopped")
    assert progress(app, run, "late").status_code == 401
    # Its conversation deleted while it runs: the run ends with it, so the agent stops and is free at once.
    c, run = working(owner, orchestrator, app, assistant["id"])
    assert owner.delete(f"{CHAT}/conversations/{c['id']}").status_code == 204
    assert progress(app, run, "late").status_code == 401
    new_chat(owner, assistant["id"])
    assert due(orchestrator) == [("assistant", "chat")]
    # A turn gone while its run still runs (should one ever outlive the delete): refused, though the token still works.
    c, run = working(owner, orchestrator, app, assistant["id"])
    with db.write(conn):
        conn.execute("DELETE FROM chat_message WHERE run_id = ?", (run["run_id"],))
    r = progress(app, run, "late")
    assert (r.status_code, error(r)) == (409, "run_ended")
    finish(orchestrator, run["run_id"], status="failed")


def test_a_run_that_isnt_a_chat_run_reports_no_progress(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    run = start(orchestrator, assistant["id"])  # Run now
    r = progress(app, run, "hi")
    assert (r.status_code, error(r)) == (409, "not_chat")


# --- Stop -------------------------------------------------------------------------------------------------------


def test_stop_ends_the_turns_run_keeps_what_was_written_and_retry_tries_again(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    progress(app, run, "Monday: the")
    message = turn(owner, c["id"])
    r = owner.post(f"{CHAT}/messages/{message['id']}/stop")
    assert r.status_code == 200, r.text
    t = r.json()["messages"][-1]
    assert (t["state"], t["error"], t["partial"]) == ("failed", chat.STOPPED, "Monday: the")
    assert r.json()["turn"] == "failed"
    # The run ended as Pause ends one: failed, its token stopped, so the runner's next call is refused and it stops the agent.
    logged = owner.get(f"{AGENTS}/{assistant['id']}/runs").json()["runs"][0]
    assert (logged["status"], logged["summary"]) == ("failed", chat.STOPPED) and logged["ended_at"]
    assert progress(app, run, "more").status_code == 401
    assert bearer(app, run["run_token"]).post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok", "reply": "late"}).status_code == 401
    assert turn(owner, c["id"])["state"] == "failed"
    # Stopping it again: it isn't on its way any more.
    again = owner.post(f"{CHAT}/messages/{message['id']}/stop")
    assert (again.status_code, error(again)) == (409, "not_stoppable")
    # Retry: a new turn in its place, and the agent is due again.
    assert owner.post(f"{CHAT}/messages/{message['id']}/retry").status_code == 200
    assert [s for _, s, _ in shown(owner, c["id"])] == [None, "waiting"]
    assert due(orchestrator) == [("assistant", "chat")]


def test_stop_a_turn_that_still_waits_or_is_starting(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c = new_chat(owner, assistant["id"])
    r = owner.post(f"{CHAT}/messages/{turn(owner, c['id'])['id']}/stop")
    assert r.status_code == 200, r.text
    assert (r.json()["messages"][-1]["state"], r.json()["messages"][-1]["error"]) == ("failed", chat.STOPPED)
    assert due(orchestrator) == []  # no run starts for it
    assert owner.post(f"{CHAT}/messages/{turn(owner, c['id'])['id']}/retry").status_code == 200
    run = take(orchestrator, assistant["id"])  # starting: the runner hasn't fetched the bundle yet
    assert owner.post(f"{CHAT}/messages/{turn(owner, c['id'])['id']}/stop").status_code == 200
    assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").status_code == 401  # the agent never starts


def test_only_a_reply_on_its_way_can_be_stopped(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    finish(orchestrator, run["run_id"], reply="Done")
    mine, reply = owner.get(f"{CHAT}/conversations/{c['id']}").json()["messages"]
    for m in (mine, reply):
        r = owner.post(f"{CHAT}/messages/{m['id']}/stop")
        assert (r.status_code, error(r)) == (409, "not_stoppable")
    assert owner.post(f"{CHAT}/messages/01JF0000000000000000000000/stop").status_code == 404


def test_stop_is_yours_alone(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    m = turn(owner, c["id"])
    assert bearer(app, run["run_token"]).post(f"/ui/api/chat/messages/{m['id']}/stop").status_code == 401
    assert turn(owner, c["id"])["state"] == "working"


def test_a_stopped_turn_of_a_restricted_run_restricts_its_conversation(owner, orchestrator, agent, app, conn):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    with db.write(conn):
        conn.execute("UPDATE agent_run SET level = 1 WHERE id = ?", (run["run_id"],))
    owner.post(f"{CHAT}/messages/{turn(owner, c['id'])['id']}/stop")
    assert owner.get(f"{CHAT}/conversations/{c['id']}").json()["restricted"] is True


# --- The events stream ------------------------------------------------------------------------------------------


def events(body: str) -> list[tuple[str, str]]:
    """(event, data) for each event in an SSE body; comments and the retry line left out."""
    out = []
    for block in body.split("\n\n"):
        lines = [l for l in block.split("\n") if l and not l.startswith(":") and not l.startswith("retry:")]
        if lines:
            fields = dict(l.split(": ", 1) for l in lines)
            out.append((fields.get("event", "message"), fields["data"]))
    return out


def wait_until(check, timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_the_events_stream_sends_the_conversation_as_it_changes_and_ends_once_no_turn_is_on_its_way(owner, orchestrator, agent, app, monkeypatch):
    import json
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    bell, looks, got = app.state.chat_bell, [], {}
    real = chat._conversation
    monkeypatch.setattr(chat, "_conversation", lambda *a, **kw: looks.append(1) or real(*a, **kw))

    def follow():
        r = owner.get(f"{CHAT}/conversations/{c['id']}/events")  # the test client answers once the stream has ended
        got["status"], got["type"], got["body"] = r.status_code, r.headers["content-type"], r.text
    reader = threading.Thread(target=follow)
    reader.start()
    waiting = lambda: bool(bell._waiting)  # noqa: E731
    wait_until(lambda: len(looks) == 1 and waiting())
    progress(app, run, "Monday: the")
    wait_until(lambda: len(looks) == 2 and waiting())  # it looked again at the ring, and waits for the next
    progress(app, run, "Monday: the")  # no change: no ring, no look
    time.sleep(0.1)
    assert len(looks) == 2
    finish(orchestrator, run["run_id"], reply="Monday: the review.")
    reader.join(10)
    assert not reader.is_alive()
    assert got["status"] == 200 and got["type"].startswith("text/event-stream")
    sent = events(got["body"])
    assert [e for e, _ in sent] == ["message", "message", "message", "end"]
    turns = [json.loads(d)["messages"][-1] for e, d in sent if e == "message"]
    assert [(t["state"], t["partial"], t["text"]) for t in turns] == [
        ("working", None, ""), ("working", "Monday: the", ""), ("done", None, "Monday: the review.")]


def test_the_events_stream_sends_nothing_for_another_conversations_change(owner, orchestrator, agent, app, monkeypatch):
    monkeypatch.setattr(chat, "EVENTS_MAX", 1.5)
    assistant, kim = agent("assistant"), agent("kim")
    mine = new_chat(owner, assistant["id"])  # waiting: on its way, and nothing of it changes
    _, theirs = working(owner, orchestrator, app, kim["id"])
    got = {}
    reader = threading.Thread(target=lambda: got.update(body=owner.get(f"{CHAT}/conversations/{mine['id']}/events").text))
    reader.start()
    wait_until(lambda: bool(app.state.chat_bell._waiting))
    rings = app.state.chat_bell.rings
    for text in ("one", "one two", "one two three"):
        progress(app, theirs, text)
    assert app.state.chat_bell.rings == rings + 3  # it looked each time, and found nothing new of its own
    reader.join(10)
    sent = [e for e, _ in events(got["body"])]
    assert sent[0] == "message" and sent[1:] and set(sent[1:]) == {"ping"}


def test_the_events_stream_ends_at_once_without_a_turn_on_its_way_and_404s_for_no_conversation(owner, orchestrator, agent, app):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    finish(orchestrator, run["run_id"], reply="Done")
    r = owner.get(f"{CHAT}/conversations/{c['id']}/events")
    assert r.status_code == 200
    assert [e for e, _ in events(r.text)] == ["message", "end"]
    assert r.text.startswith("retry: 2000\n\n")
    assert owner.get(f"{CHAT}/conversations/01JF0000000000000000000000/events").status_code == 404


def test_the_events_stream_lasts_events_max_then_the_browser_connects_again(owner, orchestrator, agent, app, monkeypatch):
    monkeypatch.setattr(chat, "EVENTS_MAX", 0.3)
    monkeypatch.setattr(chat, "EVENTS_IDLE", 0.1)
    assistant = agent("assistant")
    c = new_chat(owner, assistant["id"])  # waiting: on its way, nothing changes
    r = owner.get(f"{CHAT}/conversations/{c['id']}/events")
    sent = [e for e, _ in events(r.text)]
    assert sent[0] == "message" and set(sent[1:]) == {"ping"}  # one look, then pings while nothing changes, and no `end`: EventSource reconnects


def test_the_events_stream_is_yours_alone(owner, orchestrator, agent, app, client):
    assistant = agent("assistant")
    c, run = working(owner, orchestrator, app, assistant["id"])
    assert bearer(app, run["run_token"]).get(f"{CHAT}/conversations/{c['id']}/events").status_code == 401
    finish(orchestrator, run["run_id"], reply="Done")


@pytest.mark.parametrize("what", ["stop", "delete"])
def test_stop_or_deleting_the_chat_wakes_the_orchestrator_so_a_turn_waiting_behind_starts_at_once(owner, orchestrator, agent, app, what):
    assistant = agent("assistant")
    c, _ = working(owner, orchestrator, app, assistant["id"])
    other = new_chat(owner, assistant["id"])  # waits behind the working turn: busy
    assert other["messages"][-1]["waiting"] == "busy"
    rings = app.state.bell.rings
    r = owner.post(f"{CHAT}/messages/{turn(owner, c['id'])['id']}/stop") if what == "stop" else owner.delete(f"{CHAT}/conversations/{c['id']}")
    assert r.status_code in (200, 204), r.text
    assert app.state.bell.rings > rings  # the orchestrator's long poll checks again now (tests/test_orchestrator.py)
    assert due(orchestrator) == [("assistant", "chat")]


@pytest.mark.parametrize("what", ["pause", "delete"])
def test_pausing_or_deleting_the_agent_rings_the_chat_bell(owner, orchestrator, agent, app, what):
    assistant = agent("assistant")
    working(owner, orchestrator, app, assistant["id"])
    rings = app.state.chat_bell.rings
    r = owner.patch(f"{AGENTS}/{assistant['id']}", json={"state": "paused"}) if what == "pause" else owner.delete(f"{AGENTS}/{assistant['id']}")
    assert r.status_code in (200, 204), r.text
    assert app.state.chat_bell.rings > rings
