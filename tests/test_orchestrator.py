"""The orchestrator: the long poll of GET /runs/due and its bell, and loam.orchestrator against loam and a fake
Docker API. The runner's container itself is locked down in tests/test_runner.py."""

import asyncio
import json
import logging
import os
import re
import signal
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from test_runs import AGENTS, API, agent, conn, orchestrator, subscription  # noqa: F401  (fixtures)
from loam import orchestrator as orch, runs, tokens, wake

ROOT = Path(__file__).resolve().parent.parent
ORCH_TOKEN, RUN_TOKEN = "loamorch_" + "O" * 32, "loamrun_" + "R" * 32


def polled(orchestrator, wait: int | None = None) -> tuple[float, list]:
    began = time.monotonic()
    r = orchestrator.get(f"{API}/runs/due", params={} if wait is None else {"wait": wait})
    assert r.status_code == 200, r.text
    return time.monotonic() - began, [(d["name"], d["trigger"]) for d in r.json()["due"]]


# --- The long poll -------------------------------------------------------------------------------------------------

def test_without_wait_due_runs_answer_at_once_as_before(owner, orchestrator, agent):
    ada = agent("ada")
    # A throwaway poll first: a client's first request also sets it up (about 60 ms here, 3 ms after), and under a busy
    # CPU (pytest-xdist on CI's 4 cores) that first request took over a second. The orchestrator keeps one client, so its
    # polls are the later kind: those are timed.
    polled(orchestrator)
    took, found = polled(orchestrator)
    assert found == [] and took < 1
    owner.post(f"{AGENTS}/{ada['id']}/run-now")
    assert polled(orchestrator)[1] == [("ada", "manual")]


def test_a_long_poll_answers_at_once_when_something_is_due_and_after_wait_otherwise(owner, orchestrator, agent):
    ada = agent("ada")
    took, found = polled(orchestrator, 1)
    assert found == [] and 1 <= took < 3
    owner.post(f"{AGENTS}/{ada['id']}/run-now")
    took, found = polled(orchestrator, 20)
    assert found == [("ada", "manual")] and took < 1


def test_a_long_poll_answers_early_when_a_chat_turn_or_run_now_rings(owner, orchestrator, agent):
    ada = agent("ada")
    for press in (lambda: owner.post("/ui/api/chat/conversations", json={"agent_id": ada["id"], "text": "Hello"}),
                  lambda: owner.post(f"{AGENTS}/{ada['id']}/run-now")):
        answer = {}
        poll = threading.Thread(target=lambda: answer.update(seen=polled(orchestrator, 20)))
        began = time.monotonic()  # before the thread starts: under load, polled's own clock started late
        poll.start()
        time.sleep(0.5)  # it waits: nothing is due
        assert poll.is_alive()
        assert press().status_code in (200, 201)
        poll.join(5)
        found = answer["seen"][1]
        assert found and 0.5 <= time.monotonic() - began < 3
        run = orchestrator.post(f"{API}/agents/{ada['id']}/runs").json()  # its run, so the next one waits again
        orchestrator.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok", "reply": "Hi"})


def test_wait_is_capped_and_never_negative(orchestrator, monkeypatch):
    assert orch.WAIT == runs.WAIT_MAX == 25  # the orchestrator asks for as long as loam waits
    monkeypatch.setattr(runs, "WAIT_MAX", 1)
    took, found = polled(orchestrator, 3600)
    assert found == [] and 1 <= took < 3
    assert orchestrator.get(f"{API}/runs/due", params={"wait": -1}).status_code == 422


def test_a_ring_during_the_check_isnt_lost():
    bell = wake.Bell()

    async def waited(since: int) -> float:
        began = time.monotonic()
        await bell.wait(since, 5)
        return time.monotonic() - began
    rings = bell.rings
    bell.ring()  # after the poll read the count, before it waits: it checks again at once
    assert asyncio.run(waited(rings)) < 0.1
    # From another thread, as a request's background task does. The count is read and the clock started before the
    # timer: under load (pytest-xdist) the timer can fire before the loop is up, which measured less than 0.2 s.
    rings, began = bell.rings, time.monotonic()
    threading.Timer(0.2, bell.ring).start()
    asyncio.run(bell.wait(rings, 5))
    assert 0.2 <= time.monotonic() - began < 1


# --- The orchestrator against loam and a fake Docker API ----------------------------------------------------------

class FakeDocker:
    """The socket proxy's two calls the orchestrator makes, as Docker answers them. `fail["create"]` or `fail["start"]`:
    an answer (status, message) or an exception for that call."""

    def __init__(self):
        self.calls, self.created, self.started, self.removed, self.fail = [], {}, [], [], {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, str(request.url)))
        if request.method == "DELETE":
            self.removed.append(request.url.path.removeprefix("/containers/"))
            return httpx.Response(204)
        step = "create" if request.url.path == "/containers/create" else "start"
        if isinstance(self.fail.get(step), Exception):
            raise self.fail[step]
        if step in self.fail:
            return httpx.Response(self.fail[step][0], json={"message": self.fail[step][1]})
        if step == "create":
            cid = f"{len(self.created) + 1:064x}"
            self.created[cid] = (request.url.params["name"], json.loads(request.content))
            return httpx.Response(201, json={"Id": cid, "Warnings": []})
        self.started.append(re.fullmatch(r"/containers/(\w+)/start", request.url.path)[1])
        return httpx.Response(204)


@pytest.fixture
def docker():
    fake = FakeDocker()
    fake.client = httpx.Client(base_url=orch.DOCKER_URL, transport=httpx.MockTransport(fake))
    return fake


@pytest.mark.parametrize(("egress", "network"), [("api.anthropic.com", "loam-runners"), ("chatgpt.com", "loam-runners-openai"),
                                                 ("openrouter.ai", "loam-runners-openrouter"),
                                                 ("opencode", "no-network-for-this-egress"),  # a runtime isn't a host: its create fails
                                                 (None, "no-network-for-this-egress")])  # nor does an older loam's answer, without one
def test_each_runner_is_on_its_providers_network_with_its_run(egress, network):
    spec = orch.spec(7, RUN_TOKEN, egress)
    assert spec["HostConfig"]["NetworkMode"] == network and spec["Labels"] == {"loam.run": "7"}
    assert spec["Env"] == ["LOAM_URL=http://loam:8484", "LOAM_RUN_ID=7", f"LOAM_RUN_TOKEN={RUN_TOKEN}"]


def run_of(conn, agent_id: int):
    return conn.execute("SELECT * FROM agent_run WHERE agent_id = ? ORDER BY id DESC LIMIT 1", (agent_id,)).fetchone()


def test_it_starts_each_due_agents_run_in_its_runner(owner, orchestrator, agent, docker, conn):
    """Each on its provider's network: OpenCode on ChatGPT and OpenCode on OpenRouter on two (#75)."""
    ada, ben = agent("ada"), agent("ben", runtime="opencode", model="gpt-5.4")
    cy = agent("cy", runtime="opencode", provider="openrouter", model="anthropic/claude-haiku-4.5")
    for a in (ada, ben, cy):
        owner.post(f"{AGENTS}/{a['id']}/run-now")
    o = orch.Orchestrator(orchestrator, docker.client, wait=0)
    found = o.due()
    assert [(a["name"], a["runtime"], a["egress"]) for a in found] == [
        ("ada", "claude-code", "api.anthropic.com"), ("ben", "opencode", "chatgpt.com"), ("cy", "opencode", "openrouter.ai")]
    assert [o.start(a) for a in found] == [True, True, True]
    assert [(m, u.split("?")[0]) for m, u in docker.calls] == [
        call for n in (1, 2, 3) for call in (("POST", f"{orch.DOCKER_URL}/containers/create"), ("POST", f"{orch.DOCKER_URL}/containers/{n:064x}/start"))]
    by_name = {name: spec for name, spec in docker.created.values()}
    for a, egress, network in ((ada, "api.anthropic.com", "loam-runners"), (ben, "chatgpt.com", "loam-runners-openai"),
                               (cy, "openrouter.ai", "loam-runners-openrouter")):
        run = run_of(conn, a["id"])
        name = f"loam-run-{run['id']}"
        spec = by_name[name]
        assert run["status"] == "running" and run["trigger"] == "manual"
        token = spec["Env"][2].removeprefix("LOAM_RUN_TOKEN=")
        assert spec == orch.spec(run["id"], token, egress) and spec["HostConfig"]["NetworkMode"] == network
    assert docker.started == list(docker.created)
    assert o.due() == []  # both run: nothing is due


@pytest.mark.parametrize("fail", [{"create": (404, "No such image: loam-agent-runner:local")}, {"start": (500, "network loam-runners not found")}])
def test_a_runner_that_cant_be_created_or_started_ends_its_run_failed_with_its_summary(owner, orchestrator, agent, docker, conn, fail, caplog):
    ada = agent("ada")
    owner.post(f"{AGENTS}/{ada['id']}/run-now")
    docker.fail = fail
    o = orch.Orchestrator(orchestrator, docker.client, wait=0)
    assert o.start(o.due()[0]) is True
    run = run_of(conn, ada["id"])
    assert (run["status"], run["summary"]) == ("failed", orch.FAILED)
    assert list(fail.values())[0][1] in caplog.text and "ending it failed" in caplog.text
    assert docker.removed == list(docker.created)  # created but not started: removed, as AutoRemove never applies
    assert o.due() == []  # the failed run used up its Run now: nothing loops


def test_docker_down_fails_the_run_once_then_backs_off(owner, orchestrator, agent, docker, conn):
    ada = agent("ada")
    owner.post(f"{AGENTS}/{ada['id']}/run-now")
    docker.fail = {"create": httpx.ConnectError("Connection refused")}
    o = orch.Orchestrator(orchestrator, docker.client, wait=0)
    with pytest.raises(orch.Unavailable, match="socket proxy can't be reached"):
        o.start(o.due()[0])
    assert (run_of(conn, ada["id"])["status"], run_of(conn, ada["id"])["summary"]) == ("failed", orch.FAILED)
    assert o.due() == []


def test_a_refused_start_is_normal_not_a_failure(owner, orchestrator, agent, docker, conn, caplog):
    caplog.set_level(logging.INFO, "loam")
    ada = agent("ada")
    owner.post(f"{AGENTS}/{ada['id']}/run-now")
    o = orch.Orchestrator(orchestrator, docker.client, wait=0)
    [due] = o.due()
    assert o.start(due) is True
    assert o.start(due) is False  # a second check at once: loam starts one run
    assert "run_active" in caplog.text and len(docker.created) == 1
    assert conn.execute("SELECT count(*) FROM agent_run WHERE agent_id = ?", (ada["id"],)).fetchone()[0] == 1
    assert run_of(conn, ada["id"])["status"] == "running"


class Rounds(orch.Signals):
    """Records each wait instead of sleeping, and stops after `rounds` of them."""

    def __init__(self, rounds: int):
        super().__init__()
        self.rounds, self.slept = rounds, []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.stopping = len(self.slept) >= self.rounds


def test_loam_down_backs_off_with_jitter_and_resumes(caplog):
    caplog.set_level(logging.INFO, "loam")
    answers = iter([httpx.ConnectError("Connection refused")] * 4 + [httpx.Response(503, json={"error": {"code": "x", "message": "y"}}),
                                                                   httpx.Response(401, json={"error": {"code": "unauthenticated", "message": "Not logged in"}}),
                                                                   httpx.Response(200, json={"due": []})])

    def loam(request: httpx.Request) -> httpx.Response:
        assert request.url.params["wait"] == "25"
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    signals = Rounds(7)
    orch.Orchestrator(httpx.Client(base_url=orch.LOAM_URL, transport=httpx.MockTransport(loam)), httpx.Client()).run(signals)
    *backed_off, idle = signals.slept
    assert [d <= s <= 2 * d for s, d in zip(backed_off, (0.5, 1, 2, 4, 8, 16))] == [True] * 6
    assert 4 < idle <= orch.ROUND_MIN  # loam answered at once with nothing: the round lasts ROUND_MIN
    assert "loam can't be reached" in caplog.text and "orchestrator-token.sh" in caplog.text and "answer again" in caplog.text


@pytest.mark.parametrize(("loam", "ping", "images", "code"), [
    (200, 200, 403, 0),
    (401, 200, 403, orch.REFUSED), (401, None, None, orch.REFUSED),  # revoked: the scripts tell it by the code
    (503, 200, 403, 1), (None, 200, 403, 1), (200, None, None, 1), (200, 200, 200, 1),
])
def test_check_exits_0_when_both_answer_as_they_must_3_when_loam_refuses_the_token_and_1_otherwise(loam, ping, images, code, capsys):
    def answer(status):
        def handler(request: httpx.Request) -> httpx.Response:
            if status is None:
                raise httpx.ConnectError("Connection refused")
            return httpx.Response(status)
        return handler
    docker = {"/_ping": answer(ping), "/images/json": answer(images)}
    result = orch.check(httpx.Client(base_url=orch.LOAM_URL, transport=httpx.MockTransport(answer(loam))),
                        httpx.Client(base_url=orch.DOCKER_URL, transport=httpx.MockTransport(lambda r: docker[r.url.path](r))))
    shown = [str(s) if s else "unreachable (ConnectError)" for s in (loam, ping, images)]
    assert result == code and orch.REFUSED == 3  # install/'s scripts and scripts/orchestrator-switch.sh switch on 3
    assert capsys.readouterr().out == f"loam /api/v1/runs/due → {shown[0]}; socket proxy /_ping → {shown[1]}, /images/json → {shown[2]}\n"


def test_it_takes_only_an_orchestrator_token():
    assert f"^{orch.TOKEN.pattern}$" == tokens.SHAPES["orchestrator"].pattern


def test_backoff_doubles_to_its_cap_and_is_never_zero():
    for failures in range(1, 12):
        delay = min(orch.BACKOFF_MAX, orch.BACKOFF_MIN * 2 ** (failures - 1))
        assert all(delay / 2 <= orch.backoff(failures) <= delay for _ in range(50))
    assert orch.backoff(30) <= orch.BACKOFF_MAX


# --- The process: its log and SIGTERM -------------------------------------------------------------------------------

@pytest.fixture
def fake_loam():
    """loam as the orchestrator sees it: one agent due at the first poll, then polls that wait. Records each call."""
    calls, done = [], threading.Event()

    class loam(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            calls.append(("GET", self.path, self.headers["Authorization"]))
            if sum(c[0] == "GET" for c in calls) == 1:
                return self.answer(200, {"due": [{"agent_id": 3, "name": "ada", "trigger": "manual", "runtime": "claude-code",
                                                  "egress": "api.anthropic.com"}]})
            done.wait(30)
            self.answer(200, {"due": []})

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            calls.append(("POST", self.path, json.loads(body) if body else None))
            if self.path == "/api/v1/agents/3/runs":
                return self.answer(201, {"run_id": 7, "run_token": RUN_TOKEN, "expires_at": "2026-10-30T12:00:00.000Z", "runtime": "claude-code",
                                         "egress": "api.anthropic.com"})
            self.answer(200, {})

    server = ThreadingHTTPServer(("127.0.0.1", 0), loam)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", calls
    done.set()
    server.shutdown()


def test_the_process_logs_each_run_never_a_token_and_stops_at_once_on_sigterm(fake_loam):
    url, calls = fake_loam
    # Docker is down: its socket proxy hangs up on every connection at once. A server, not a port bound and never
    # listened on: Linux refuses a connection to one, but macOS drops it silently, so the call waited out its timeout. It
    # serves until the orchestrator has stopped, so no other pytest-xdist worker's server can take its port.
    with socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler) as docker:
        threading.Thread(target=docker.serve_forever, daemon=True).start()
        env = {k: v for k, v in os.environ.items() if not k.startswith("LOAM_")} | {
            "LOAM_ORCHESTRATOR_TOKEN": ORCH_TOKEN, "LOAM_URL": url, "LOAM_DOCKER_URL": f"http://127.0.0.1:{docker.server_address[1]}"}
        with subprocess.Popen([sys.executable, "-m", "loam.orchestrator"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            for _ in range(100):  # the first poll, the run, its failure, a backoff, then a poll that waits
                if sum(c[0] == "GET" for c in calls) == 2:
                    break
                time.sleep(0.1)
            time.sleep(0.2)
            stopped = time.monotonic()
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=10)
        docker.shutdown()
    assert proc.returncode == 0 and time.monotonic() - stopped < 2, err
    assert calls[0] == ("GET", "/api/v1/runs/due?wait=25", f"Bearer {ORCH_TOKEN}")
    assert ("POST", "/api/v1/runs/7/end", {"status": "failed", "summary": orch.FAILED}) in calls
    assert "Run 7 of ada: its runner couldn't be created or started" in err and "Stopped" in err
    assert ORCH_TOKEN not in out + err and RUN_TOKEN not in out + err


def test_it_refuses_to_start_without_an_orchestrator_token():
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOAM_")} | {"LOAM_ORCHESTRATOR_TOKEN": "loam_ada_" + "x" * 32}
    result = subprocess.run([sys.executable, "-m", "loam.orchestrator"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 2 and "isn't an orchestrator token" in result.stderr and "x" * 32 not in result.stderr
