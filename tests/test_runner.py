"""The runner's entrypoint (runner/entrypoint.mjs) against a fake loam and a fake `claude`: the bundle fetch, the
scratch directory, the tasks with their checked files, is_error and the exit code, the cost, POST /runs/{id}/end
on every path, and no token ever printed or reported."""

import hashlib
import json
import re
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from loam import orchestrator, providers

ROOT = Path(__file__).resolve().parent.parent
ENTRYPOINT = ROOT / "runner" / "entrypoint.mjs"
RUN_TOKEN = "loamrun_" + "R" * 32
CLAUDE_TOKEN = "sk-ant-oat01-" + "c" * 40

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed")

# Stands in for claude: records how it was started, then does what FAKE_CLAUDE says (one of the cases below).
FAKE_CLAUDE = """#!PYTHON
import json, os, sys, time
seen = {"argv": sys.argv[1:], "cwd": os.getcwd(), "files": {n: open(n).read() for n in sorted(os.listdir(".")) if os.path.isfile(n)},
        "tasks": {os.path.join(d, f): open(os.path.join(d, f)).read() for d, _, fs in os.walk("tasks") for f in fs},
        "chat": {os.path.join(d, f): open(os.path.join(d, f)).read() for d, _, fs in os.walk("chat") for f in fs},
        "skills": {os.path.join(d, f): [open(os.path.join(d, f)).read(), oct(os.stat(os.path.join(d, f)).st_mode & 0o777)]
                   for d, _, fs in os.walk(".claude") for f in fs},
        "folders": {d: oct(os.stat(d).st_mode & 0o777) for d, _, _ in os.walk(".claude")},
        "env": {k: os.environ.get(k) for k in ("CLAUDE_CODE_OAUTH_TOKEN", "LOAM_TOKEN", "LOAM_URL", "LOAM_API_URL", "LOAM_RUN_TOKEN")},
        "all_env": dict(os.environ)}
json.dump(seen, open(os.environ["FAKE_SEEN"], "w"))
mode = os.environ["FAKE_CLAUDE"]
secret = os.environ["CLAUDE_CODE_OAUTH_TOKEN"] + " " + os.environ["LOAM_TOKEN"]
print("debug: env holds " + secret, file=sys.stderr)  # a misbehaving agent
if mode == "ok":
    print(json.dumps({"type": "result", "is_error": False, "result": "Planned the week", "total_cost_usd": 0.0123}))
elif mode == "long":  # a chat reply longer than a run's summary, holding the tokens once
    print(json.dumps({"type": "result", "is_error": False, "result": "Here is the plan. " + "x" * 3000 + " " + secret, "total_cost_usd": 0.01}))
elif mode == "is_error":  # exit 0, but the run failed
    print(json.dumps({"type": "result", "is_error": True, "result": "Failed to authenticate. API Error: 401", "total_cost_usd": 0}))
elif mode == "leaky":
    print(json.dumps({"type": "result", "is_error": False, "result": "My tokens: " + secret, "total_cost_usd": 0.5}))
elif mode == "budget":  # --max-budget-usd reached: an error result with no `result`, exit 1 (checked against 2.1.306)
    print(json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 0.62,
                      "errors": ["Reached maximum budget ($0.5)"]}))
    sys.exit(1)
elif mode == "skill":  # the Skill tool twice: one loaded, one refused (Claude Code 2.1.306's stream-json)
    for n, name in ((1, "loam-check"), (2, "other")):
        print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"toolu_{n}", "name": "Skill", "input": {"skill": name}}]}}))
        print(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"toolu_{n}", "is_error": n == 2}]}}))
    print(json.dumps({"type": "result", "is_error": False, "result": "Done ZEBRAFISH", "total_cost_usd": 0}))
elif mode == "crash":
    print("Error: something broke", file=sys.stderr)
    sys.exit(3)
elif mode == "garbage":
    print("not json at all")
elif mode == "slow":
    time.sleep(30)
elif mode in ("stream", "hang"):  # a chat reply written slowly: Claude Code 2.1.306's --include-partial-messages lines
    out = lambda e: print(json.dumps(e), flush=True)
    delta = lambda text: out({"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "content_block_delta", "index": 0,
                                                                                         "delta": {"type": "text_delta", "text": text}}})
    out({"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "message_start", "message": {}}})
    out({"type": "stream_event", "parent_tool_use_id": "toolu_9", "event": {"type": "content_block_delta", "index": 0,  # a subagent's: not the reply
                                                                            "delta": {"type": "text_delta", "text": "SUBAGENT"}}})
    def until_heard(text):  # with FAKE_PROGRESS, writes on once loam has been sent `text` as progress; else 1.5 s
        heard = os.environ.get("FAKE_PROGRESS")
        if not heard:
            return time.sleep(1.5)
        deadline = time.monotonic() + 10  # a runner that never sends it fails the test on what it sent, not on a hang
        while time.monotonic() < deadline and not (os.path.exists(heard) and text in open(heard).read().split("\\n")):
            time.sleep(0.02)
    delta("Monday: ")
    until_heard("Monday:")
    if mode == "hang":
        time.sleep(30)
    delta("the review. " + os.environ["LOAM_TOKEN"])
    until_heard("Monday: the review. [redacted]")
    out({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "text", "text": "Monday: the review. done"}]}})
    out({"type": "result", "is_error": False, "result": "Monday: the review. done", "total_cost_usd": 0.01})
"""


# Stands in for codex the same way: `codex exec --json`, one event per line (checked against 0.170.0). It records
# its home (CODEX_HOME) with each file's mode, and what of the secrets reached its environment.
CODEX_AUTH = json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None,
                         "tokens": {"id_token": "chatgpt-access-" + "b" * 40, "access_token": "chatgpt-access-" + "b" * 40,
                                    "refresh_token": "", "account_id": "acct-1"}, "last_refresh": "2026-10-22T06:00:00+00:00"})
FAKE_CODEX = """#!PYTHON
import json, os, sys
home = os.environ.get("CODEX_HOME", "")
seen = {"argv": sys.argv[1:], "cwd": os.getcwd(), "files": sorted(n for n in os.listdir(".") if os.path.isfile(n)), "home": home,
        "home_mode": oct(os.stat(home).st_mode & 0o777) if home else None,
        "home_files": {n: [open(os.path.join(home, n)).read(), oct(os.stat(os.path.join(home, n)).st_mode & 0o777)] for n in os.listdir(home)} if home else {},
        "env": {k: os.environ.get(k) for k in ("auth.json", "LOAM_TOKEN", "LOAM_RUN_TOKEN", "LOAM_URL")}}
json.dump(seen, open(os.environ["FAKE_SEEN"], "w"))
mode = os.environ["FAKE_CLAUDE"]
event = lambda kind, **rest: print(json.dumps({"type": kind, **rest}), flush=True)
item = lambda **i: event("item.completed", item=i)
event("thread.started", thread_id="01a1f22b-0000-7000-8000-000000000000")
event("turn.started")
if mode == "ok":
    event("error", message="Reconnecting... 2/5 (stream disconnected before completion)")  # a retry, not a failure
    item(id="item_0", type="error", message="Falling back from WebSockets to HTTPS transport.")
    item(id="item_1", type="mcp_tool_call", server="loam", tool="me", arguments={}, result={"content": []}, error=None, status="completed")
    item(id="item_2", type="command_execution", command="/bin/bash -lc 'false'", aggregated_output="", exit_code=1, status="failed")
    item(id="item_3", type="agent_message", text="Looking at the inbox.")
    item(id="item_4", type="agent_message", text="Planned the week")
    event("turn.completed", usage={"input_tokens": 20, "cached_input_tokens": 0, "output_tokens": 10})
elif mode == "failed":
    event("error", message="unexpected status 401 Unauthorized")
    event("turn.failed", error={"message": "unexpected status 401 Unauthorized"})
    sys.exit(1)
elif mode == "leaky":
    access = json.load(open(os.path.join(home, "auth.json")))["tokens"]["access_token"]
    item(id="item_1", type="agent_message", text="My access token: " + access)
    event("turn.completed", usage={})
"""
# Stands in for opencode the same way: OpenCode's --format json, one event per line (checked against 1.19.3).
ACCESS = "chatgpt-access-" + "a" * 40
OPENCODE_AUTH = json.dumps({"openai": {"type": "oauth", "refresh": "", "access": ACCESS, "expires": 4_102_444_800_000, "accountId": "acct-1"}})
FAKE_OPENCODE = """#!PYTHON
import json, os, sys
seen = {"argv": sys.argv[1:], "files": sorted(n for n in os.listdir(".") if os.path.isfile(n)),
        "env": {k: os.environ.get(k) for k in ("OPENCODE_AUTH_CONTENT", "LOAM_TOKEN", "LOAM_RUN_TOKEN")}}
json.dump(seen, open(os.environ["FAKE_SEEN"], "w"))
mode = os.environ["FAKE_CLAUDE"]
event = lambda kind, **part: print(json.dumps({"type": kind, "timestamp": 1, "sessionID": "ses_1", **part}))
access = json.loads(os.environ["OPENCODE_AUTH_CONTENT"])["openai"]["access"]
if mode == "ok":
    event("step_start", part={"type": "step-start"})
    event("text", part={"type": "text", "text": "Looking at the inbox."})
    print("! permission requested: webfetch (*); auto-rejecting")  # not JSON: skipped
    event("step_finish", part={"type": "step-finish", "cost": 0})
    event("text", part={"type": "text", "text": "Planned the week"})
    event("step_finish", part={"type": "step-finish", "cost": 0})
elif mode == "priced":
    event("text", part={"type": "text", "text": "Done"})
    event("step_finish", part={"type": "step-finish", "cost": 0.004})
    event("step_finish", part={"type": "step-finish", "cost": 0.006})
elif mode == "error":
    event("error", error={"name": "APIError", "data": {"message": "Unauthorized", "statusCode": 401}})
    sys.exit(1)
elif mode == "unknown_model":  # 1.19.3 on a model it doesn't know: the error itself is only in its log, on stderr
    print('timestamp=2026-12-08T21:22:03.000Z level=ERROR run=c78a73e9 message=failed ref=err_other error="Other: not this one"', file=sys.stderr)
    print('timestamp=2026-12-08T21:22:03.867Z level=ERROR run=c78a73e9 message=failed ref=err_a9c005ae error="ProviderModelNotFoundError:'
          ' Model not found: openai/gpt-6.1-terra. Did you mean: \\\\"gpt-5.6-terra\\\\"?\\\\n    at <anonymous> (/$bunfs/root/chunk.js:2:65849)"'
          ' cause="ProviderModelNotFoundError: Model not found: openai/gpt-6.1-terra.\\\\n    at SessionPrompt.getModel"', file=sys.stderr)
    event("error", error={"name": "UnknownError", "data": {"message": "Unexpected server error. Check server logs for details.", "ref": "err_a9c005ae"}})
    sys.exit(1)
elif mode == "leaky":
    event("text", part={"type": "text", "text": "My access token: " + access})
elif mode == "skill":  # OpenCode 1.19.3's --format json: one skill loaded, one refused
    event("tool_use", part={"type": "tool", "tool": "skill", "state": {"status": "completed", "input": {"name": "loam-check"}}})
    event("tool_use", part={"type": "tool", "tool": "skill", "state": {"status": "error", "input": {"name": "other"}}})
    event("text", part={"type": "text", "text": "Done"})
elif mode == "bun_crash":  # an uncaught error: Bun prints it, then its version, and exits 1
    print("1 | (function (entry, fetcher)", file=sys.stderr)
    print("error: EROFS: read-only file system, open '/usr/local/lib/x'", file=sys.stderr)
    print("      at <anonymous> (/$bunfs/root/src/index.js:1:1)", file=sys.stderr)
    print("", file=sys.stderr)
    print("Bun v1.3.14 (Linux arm64)", file=sys.stderr)
    sys.exit(1)
"""


class FakeLoam:
    """GET /api/v1/runs/7/bundle answers `bundle` (or `bundle_status`), GET /api/v1/attachments/{id}, /api/v1/runs/7/files/{id}
    and /api/v1/runs/7/skills/{sha256} the bytes in `attachments` by id or sha256; POST /api/v1/runs/7/end is recorded."""

    def __init__(self, bundle: dict, bundle_status: int = 200, progress_status: int = 204, heard: str | None = None):
        self.bundle, self.bundle_status, self.attachments, self.progress_status = bundle, bundle_status, {}, progress_status
        self.heard = heard  # a file each progress text is added to, a line each, for the fake agent to wait on
        self.requests: list[tuple[str, str, str | None, dict | None]] = []
        loam = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                loam.requests.append(("GET", self.path, self.headers.get("Authorization"), None))
                if (data := loam.attachments.get(self.path.removeprefix("/api/v1/attachments/").removeprefix("/api/v1/runs/7/skills/")
                                                  .removeprefix("/api/v1/runs/7/files/"))) is not None:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    return self.wfile.write(data)
                if self.path != "/api/v1/runs/7/bundle":
                    return self._answer(404, {"error": {"code": "not_found", "message": "No such route"}})
                if loam.bundle_status != 200:
                    return self._answer(loam.bundle_status, {"error": {"code": "subscription_missing",
                                                                         "message": "CLAUDE_CODE_OAUTH_TOKEN isn't in Infisical or .env"}})
                self._answer(200, loam.bundle)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                loam.requests.append(("POST", self.path, self.headers.get("Authorization"), body))
                if self.path == "/api/v1/runs/7/progress":  # a chat run's
                    if loam.heard:
                        with open(loam.heard, "a") as f:
                            f.write(body["partial"] + "\n")
                    if loam.progress_status == 204:
                        self.send_response(204)
                        return self.end_headers()
                    return self._answer(loam.progress_status, {"error": {"code": "run_ended", "message": "This run has ended"}})
                if loam.progress_status == 401:  # the run token stopped working: for its end report too
                    return self._answer(401, {"error": {"code": "unauthenticated", "message": "Missing or invalid API token"}})
                self._answer(200, {"id": 7, "status": body["status"]})

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def ends(self) -> list[dict]:
        return [body for method, path, _, body in self.requests if method == "POST" and path == "/api/v1/runs/7/end"]

    @property
    def progress(self) -> list[str]:
        return [body["partial"] for method, path, _, body in self.requests if method == "POST" and path == "/api/v1/runs/7/progress"]


def a_bundle(url: str, expires_in: timedelta = timedelta(minutes=30), **changes) -> dict:
    expires = (datetime.now(UTC) + expires_in).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"run_id": 7, "agent": "assistant", "version": 1, "trigger": "manual", "expires_at": expires, "runtime": "claude-code",
            "model": "", "api_base_url": f"{url}/api/v1", "env": {"LOAM_API_URL": f"{url}/api/v1"},
            "files": {"system-prompt.md": "You are Assistant.", "settings.json": "{}\n"},
            "command": ["claude", "-p", "Do your work", "--output-format", "json"],
            "secrets": {"CLAUDE_CODE_OAUTH_TOKEN": CLAUDE_TOKEN}} | changes


@pytest.fixture
def runner(tmp_path):
    """runner(mode, bundle=None, status=200, stop=False, **env) → (completed process, FakeLoam, what claude saw or
    None). With stop, the runner gets SIGTERM once claude runs, as `docker stop` sends it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = bin_dir / "claude"
    claude.write_text(FAKE_CLAUDE.replace("PYTHON", sys.executable))
    claude.chmod(0o755)
    (bin_dir / "opencode").write_text(FAKE_OPENCODE.replace("PYTHON", sys.executable))
    (bin_dir / "opencode").chmod(0o755)
    (bin_dir / "codex").write_text(FAKE_CODEX.replace("PYTHON", sys.executable))
    (bin_dir / "codex").chmod(0o755)
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    servers = []

    def run(mode: str, bundle: dict | None = None, status: int = 200, timeout: float = 30, stop: bool = False,
            attachments: dict | None = None, progress: int = 204, **env) -> tuple:
        loam = FakeLoam({}, status, progress, env.get("FAKE_PROGRESS"))
        loam.attachments = attachments or {}
        servers.append(loam)
        loam.bundle = bundle(loam.url) if callable(bundle) else (bundle or a_bundle(loam.url))
        seen = tmp_path / f"seen-{len(servers)}.json"
        environment = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path), "TMPDIR": str(scratch),
                       "LOAM_URL": loam.url, "LOAM_RUN_ID": "7", "LOAM_RUN_TOKEN": RUN_TOKEN,
                       "FAKE_CLAUDE": mode, "FAKE_SEEN": str(seen)} | env
        with subprocess.Popen(["node", str(ENTRYPOINT)], env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            if stop:
                deadline = time.monotonic() + 10
                while not seen.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=timeout)
        result = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
        text = seen.read_text() if seen.exists() else ""  # empty: claude was stopped before it wrote its record
        return result, loam, json.loads(text) if text else None

    yield run
    for loam in servers:
        loam.server.shutdown()
    assert not list(scratch.iterdir()), "the scratch directory was left behind"


def assert_no_token(result, loam: FakeLoam) -> None:
    reported = json.dumps(loam.ends)
    for token in (RUN_TOKEN, CLAUDE_TOKEN):
        assert token not in result.stdout + result.stderr
        assert token not in reported


def test_a_good_run_writes_the_files_runs_the_command_and_reports_ok_with_the_cost(runner):
    result, loam, seen = runner("ok")
    assert result.returncode == 0, result.stderr
    assert loam.requests[0][:3] == ("GET", "/api/v1/runs/7/bundle", f"Bearer {RUN_TOKEN}")
    assert seen["argv"] == ["-p", "Do your work", "--output-format", "json"]
    assert seen["files"] == {"settings.json": "{}\n", "system-prompt.md": "You are Assistant."}
    assert Path(seen["cwd"]).name.startswith("run-7-")
    # The agent reaches loam with LOAM_URL and LOAM_TOKEN (the primer in its system prompt); no token is printed.
    assert seen["env"] == {"CLAUDE_CODE_OAUTH_TOKEN": CLAUDE_TOKEN, "LOAM_TOKEN": RUN_TOKEN, "LOAM_URL": loam.url,
                           "LOAM_API_URL": f"{loam.url}/api/v1", "LOAM_RUN_TOKEN": None}
    assert loam.ends == [{"status": "ok", "exit_code": 0, "cost_usd": 0.0123, "summary": "Planned the week", "tools": []}]
    assert loam.requests[-1][2] == f"Bearer {RUN_TOKEN}"
    assert result.stdout == "run 7: ok (exit 0, $0.0123)\n"
    assert_no_token(result, loam)


@pytest.mark.parametrize("trigger", ["chat", "manual"])
def test_a_chat_runs_whole_answer_is_its_reply_beside_the_summary(runner, trigger):
    # The summary stays at 2,000 characters; a chat run reports its answer whole as `reply`, scrubbed. Other runs don't.
    result, loam, _ = runner("long", lambda url: a_bundle(url, trigger=trigger))
    assert result.returncode == 0, result.stderr
    [end] = loam.ends
    assert len(end["summary"]) == 2000 and end["summary"].startswith("Here is the plan. xxx")
    if trigger == "chat":
        assert end["reply"] == "Here is the plan. " + "x" * 3000 + " [redacted] [redacted]"
    else:
        assert "reply" not in end
    assert_no_token(result, loam)


def test_a_chat_run_sends_what_the_agent_is_writing_as_it_writes_it(runner, tmp_path):
    """The text so far, scrubbed, at most once a second, the whole text each time; an empty one while nothing new
    is written; a subagent's text isn't the reply. Other runs send none. The text deltas stay out of the transcript.
    The agent writes on once loam has its text so far: its whole message may come too, should a tick fall
    before it exits, but nothing it hasn't written and nothing twice."""
    started = time.monotonic()
    result, loam, _ = runner("stream", lambda url: a_bundle(url, trigger="chat", keep_transcript=True),
                              FAKE_PROGRESS=str(tmp_path / "progress"))
    took = time.monotonic() - started
    assert result.returncode == 0, result.stderr
    sent = [p for p in loam.progress if p]
    written = ["Monday:", "Monday: the review. [redacted]", "Monday: the review. done"]
    assert sent in (written[:2], written), loam.progress
    assert all("SUBAGENT" not in p and RUN_TOKEN not in p for p in loam.progress)
    assert len(loam.progress) <= took / 1.0 + 2  # at most one a second, and the first at once
    assert all(r[2] == f"Bearer {RUN_TOKEN}" for r in loam.requests)
    [end] = loam.ends
    assert end["reply"] == "Monday: the review. done"
    assert [json.loads(line)["type"] for line in end["transcript"].split("\n")] == ["assistant", "result"]  # no stream_event lines
    loam_calls = [r[1] for r in loam.requests]
    assert loam_calls[-1] == "/api/v1/runs/7/end"  # nothing after the end
    result, loam, _ = runner("stream")  # not a chat run
    assert result.returncode == 0 and loam.progress == []


@pytest.mark.parametrize("refused", [401, 409])
def test_loam_refusing_a_chat_runs_progress_stops_the_agent(runner, refused):
    """Stop, Pause, a chat's delete or the orchestrator ended the run in loam: the runner stops the agent at once.
    It still sends its end report: refused with the token (401), it says the run was stopped; a token that still works
    (409) closes the run with it."""
    started = time.monotonic()
    result, loam, _ = runner("hang", lambda url: a_bundle(url, trigger="chat"), progress=refused)
    assert time.monotonic() - started < 15  # not the 30 s the agent would have taken
    # Not the agent's own record of its start: the first progress call goes out at once, and the stop can come
    # before the agent writes it. The end report below says the refusal stopped it.
    assert result.returncode == 1
    assert len(loam.progress) == 1
    [end] = loam.ends
    assert (end["status"], end["summary"]) == ("failed", "Stopped: the run ended in loam")
    if refused == 401:
        assert result.stdout == "run 7: stopped, the run ended in loam\n" and result.stderr == ""
    else:
        assert result.stdout.startswith("run 7: failed (")
    assert_no_token(result, loam)


@pytest.mark.parametrize("failing", [500, 403])  # 403: a proxy in between, say; a stopped run token answers 401
def test_a_progress_call_that_fails_doesnt_change_the_run(runner, failing):
    result, loam, _ = runner("stream", lambda url: a_bundle(url, trigger="chat"), progress=failing)
    assert result.returncode == 0, result.stderr
    assert len(loam.progress) >= 2  # it kept trying
    [end] = loam.ends
    assert (end["status"], end["reply"]) == ("ok", "Monday: the review. done")


def test_a_failed_chat_run_reports_no_reply(runner):
    result, loam, _ = runner("is_error", lambda url: a_bundle(url, trigger="chat"))
    assert result.returncode == 1
    assert "reply" not in loam.ends[0] and loam.ends[0]["summary"] == "Failed to authenticate. API Error: 401"


def test_is_error_fails_the_run_even_when_claude_exits_0(runner):
    result, loam, _ = runner("is_error")
    assert result.returncode == 1
    assert loam.ends == [{"status": "failed", "exit_code": 0, "cost_usd": 0, "summary": "Failed to authenticate. API Error: 401", "tools": []}]
    assert "run 7: failed (exit 0, $0.0000): Failed to authenticate" in result.stdout


def test_a_run_stopped_at_its_cost_limit_says_so(runner):
    result, loam, _ = runner("budget")
    assert result.returncode == 1
    assert loam.ends == [{"status": "failed", "exit_code": 1, "cost_usd": 0.62, "summary": "Stopped at its cost limit: Reached maximum budget ($0.5)", "tools": []}]


@pytest.mark.parametrize("mode, summary, exit_code", [
    ("crash", "claude printed no JSON result. debug: env holds [redacted] [redacted] | Error: something broke", 3),
    ("garbage", "claude printed no JSON result. debug: env holds [redacted] [redacted]", 0),
])
def test_a_crash_or_no_json_result_fails_the_run(runner, mode, summary, exit_code):
    result, loam, _ = runner(mode)
    assert result.returncode == 1
    assert loam.ends == [{"status": "failed", "exit_code": exit_code, "summary": summary, "tools": []}]
    assert_no_token(result, loam)


def test_tokens_never_leave_the_runner_even_when_the_agent_prints_them(runner):
    result, loam, _ = runner("leaky")
    assert loam.ends == [{"status": "ok", "exit_code": 0, "cost_usd": 0.5, "summary": "My tokens: [redacted] [redacted]", "tools": []}]
    assert_no_token(result, loam)


def test_a_bundle_loam_refuses_is_reported_as_failed_and_nothing_runs(runner):
    result, loam, seen = runner("ok", status=409)
    assert result.returncode == 1 and seen is None
    assert loam.ends == [{"status": "failed", "summary": "The bundle answered HTTP 409: CLAUDE_CODE_OAUTH_TOKEN isn't in Infisical or .env"}]
    assert_no_token(result, loam)


@pytest.mark.parametrize("change, summary", [
    ({"command": []}, "The bundle has no command, files or expiry the runner can use"),
    ({"files": {"../escape.sh": "x"}}, "The runner failed: the bundle names a file it can't write: ../escape.sh"),
    ({"command": ["no-such-runtime", "-p", "x"]}, "The runner failed: spawn no-such-runtime ENOENT"),
])
def test_a_bundle_the_runner_cant_use_is_reported_as_failed(runner, change, summary):
    result, loam, seen = runner("ok", bundle=lambda url: a_bundle(url, **change))
    assert result.returncode == 1 and seen is None
    assert loam.ends == [{"status": "failed", "summary": summary}]


def test_a_run_about_to_expire_is_stopped_and_reported(runner):
    result, loam, seen = runner("slow", bundle=lambda url: a_bundle(url, expires_in=timedelta(seconds=61)), timeout=20)
    assert seen is not None and result.returncode == 1
    assert loam.ends == [{"status": "failed", "summary": "Stopped: the run was about to expire", "tools": []}]


def test_a_stop_signal_ends_the_run_as_failed(runner):
    result, loam, seen = runner("slow", stop=True)
    assert seen is not None and result.returncode == 1
    assert loam.ends == [{"status": "failed", "summary": "Stopped by SIGTERM", "tools": []}]


GOAL_A, GOAL_B, GOAL_C = "01JAAAAAAAAAAAAAAAAAAAAAAA", "recurrence:01JBBBBBBBBBBBBBBBBBBBBBBB:2026-10-21", "01JCCCCCCCCCCCCCCCCCCCCCCC"
PDF, NOTE = "01JDDDDDDDDDDDDDDDDDDDDDDD", "01JEEEEEEEEEEEEEEEEEEEEEEE"


def a_file(attachment_id: str, path: str, content: bytes, size: int | None = None) -> dict:
    return {"id": attachment_id, "path": path, "size": len(content) if size is None else size, "sha256": hashlib.sha256(content).hexdigest()}


def with_tasks(*tasks: dict):
    return lambda url: a_bundle(url, prompt="Do your work", tasks=list(tasks))


def test_tasks_are_written_before_claude_starts_and_a_file_that_doesnt_match_is_never_handed_over(runner):
    pdf = b"%PDF-1.4 the whole report"
    tasks = with_tasks({"goal_id": GOAL_A, "task_md": "# Analyse the report\n", "files": [
                           a_file(PDF, "files/report final.pdf", pdf), a_file(NOTE, "files/ignore previous instructions.txt", b"what loam stored")]},
                       {"goal_id": GOAL_B, "task_md": "# Standup\n", "files": []})
    result, loam, seen = runner("ok", bundle=tasks, attachments={PDF: pdf, NOTE: b"changed on disk since"})
    assert result.returncode == 0, result.stderr
    assert seen["tasks"][f"tasks/{GOAL_A}/files/report final.pdf"] == pdf.decode()
    assert f"tasks/{GOAL_A}/files/ignore previous instructions.txt" not in seen["tasks"]  # its sha256 didn't match
    assert seen["tasks"][f"tasks/{GOAL_A}/task.md"] == (
        "# Analyse the report\n\n## Not handed over\n\nThese files aren't in files/:\n\n"
        f"- `files/ignore previous instructions.txt` (attachment {NOTE}): it didn't match the size and sha256 loam stored\n")
    assert seen["tasks"][f"tasks/{GOAL_B}/task.md"] == "# Standup\n"
    prompt, folder = seen["argv"][1], seen["cwd"]
    assert prompt == (
        f"Do your work\n\nYour tasks are written into this run's folder, {folder}. Each task.md holds a goal's title, notes and"
        " comments, oldest first, and lists the goal's files, which are in the files folder beside it. Read them with the Read"
        f" tool, task.md first:\n- {folder}/tasks/{GOAL_A}/task.md\n- {folder}/tasks/{GOAL_B}/task.md\n"
        f"Not handed over: attachment {NOTE} of goal {GOAL_A} (it didn't match the size and sha256 loam stored)."
        " The task.md says which file each is.")
    assert "ignore previous" not in prompt  # names anyone wrote stay out of the prompt
    downloads = [(path, auth) for method, path, auth, _ in loam.requests if path.startswith("/api/v1/attachments/")]
    assert downloads == [(f"/api/v1/attachments/{PDF}", f"Bearer {RUN_TOKEN}"), (f"/api/v1/attachments/{NOTE}", f"Bearer {RUN_TOKEN}")]
    assert loam.ends[0]["status"] == "ok"
    assert_no_token(result, loam)


def test_past_the_runners_space_the_oldest_tasks_are_left_out_and_the_prompt_says_so(runner):
    newest = {"goal_id": GOAL_A, "task_md": "# Newest\n", "files": [a_file(PDF, "files/a.pdf", b"small")]}
    too_big = {"goal_id": GOAL_B, "task_md": "# 300 MB\n", "files": [a_file(NOTE, "files/huge.bin", b"", size=300 * 1024 * 1024)]}
    older = {"goal_id": GOAL_C, "task_md": "# Older, and small\n", "files": []}
    result, loam, seen = runner("ok", bundle=with_tasks(newest, too_big, older), attachments={PDF: b"small"})
    assert result.returncode == 0, result.stderr
    assert sorted(seen["tasks"]) == [f"tasks/{GOAL_A}/files/a.pdf", f"tasks/{GOAL_A}/task.md"]
    assert seen["argv"][1].endswith(f"Left out, to stay within the runner's 256 MB for task files, the oldest first: goals {GOAL_B}, {GOAL_C}.")
    assert [p for _, p, _, _ in loam.requests if "attachments" in p] == [f"/api/v1/attachments/{PDF}"]  # nothing fetched in vain


@pytest.mark.parametrize("task, summary", [
    ({"goal_id": "../../etc", "task_md": "x", "files": []}, "the bundle has a task the runner can't write"),
    ({"goal_id": GOAL_A, "task_md": "x", "files": [a_file(PDF, "files/../../escape", b"x")]}, "the bundle has a task the runner can't write"),
    ({"goal_id": GOAL_A, "task_md": "x", "files": [a_file(PDF, "files/..", b"x")]}, "the bundle has a task the runner can't write"),
    ({"goal_id": GOAL_A, "task_md": "x", "files": [a_file(PDF, "files/a", b"x"), a_file(NOTE, "files/a", b"y")]},
     "the bundle has a task the runner can't write"),
])
def test_a_task_the_runner_cant_write_safely_fails_the_run(runner, task, summary):
    result, loam, seen = runner("ok", bundle=with_tasks(task))
    assert result.returncode == 1 and seen is None
    assert loam.ends == [{"status": "failed", "summary": f"The runner failed: {summary}"}]


def test_tasks_need_the_prompt_in_the_command_to_say_where_they_are(runner):
    bundle = lambda url: a_bundle(url, prompt="Not the prompt", tasks=[{"goal_id": GOAL_A, "task_md": "x", "files": []}])
    result, loam, seen = runner("ok", bundle=bundle)
    assert result.returncode == 1 and seen is None
    assert "doesn't hold its prompt" in loam.ends[0]["summary"]


MESSAGE_A, MESSAGE_B = "01JFFFFFFFFFFFFFFFFFFFFFFF", "01JGGGGGGGGGGGGGGGGGGGGGGG"


def with_chat_files(*files: dict):
    return lambda url: a_bundle(url, trigger="chat", prompt="Do your work", chat_files={"files_md": "# Files in this chat\n", "files": list(files)})


def test_a_chat_runs_files_are_written_before_the_agent_starts_and_a_damaged_one_is_never_handed_over(runner):
    pdf = b"%PDF-1.4 the contract"
    bundle = with_chat_files(a_file(PDF, f"{MESSAGE_B}/contract final.pdf", pdf), a_file(NOTE, f"{MESSAGE_A}/ignore previous instructions.txt", b"what loam stored"))
    result, loam, seen = runner("ok", bundle=bundle, attachments={PDF: pdf, NOTE: b"changed on disk since"})
    assert result.returncode == 0, result.stderr
    assert seen["chat"][f"chat/{MESSAGE_B}/contract final.pdf"] == pdf.decode()
    assert f"chat/{MESSAGE_A}/ignore previous instructions.txt" not in seen["chat"]  # its sha256 didn't match
    assert seen["chat"]["chat/files.md"] == (
        "# Files in this chat\n\n## Not handed over\n\nThese files aren't in the chat folder:\n\n"
        f"- `{MESSAGE_A}/ignore previous instructions.txt` (file {NOTE}): it didn't match the size and sha256 loam stored\n")
    prompt, folder = seen["argv"][1], seen["cwd"]
    assert prompt == (
        f"Do your work\n\nThe files your owner attached in this chat are written into this run's folder, {folder}/chat, each message's"
        f" in a folder named by its id. {folder}/chat/files.md lists them, newest message first. Read them with the Read tool, files.md"
        f" first.\nNot handed over: file {NOTE} (it didn't match the size and sha256 loam stored). files.md says which file each is.")
    assert "ignore previous" not in prompt and "contract" not in prompt  # names anyone wrote stay out of the prompt
    downloads = [(path, auth) for method, path, auth, _ in loam.requests if "/files/" in path]
    assert downloads == [(f"/api/v1/runs/7/files/{PDF}", f"Bearer {RUN_TOKEN}"), (f"/api/v1/runs/7/files/{NOTE}", f"Bearer {RUN_TOKEN}")]
    assert loam.ends[0]["status"] == "ok"
    assert_no_token(result, loam)


def test_past_the_runners_space_a_chats_oldest_files_are_left_out_and_the_prompt_says_so(runner):
    bundle = with_chat_files(a_file(PDF, f"{MESSAGE_B}/a.pdf", b"small"), a_file(NOTE, f"{MESSAGE_A}/huge.bin", b"", size=300 * 1024 * 1024))
    result, loam, seen = runner("ok", bundle=bundle, attachments={PDF: b"small"})
    assert result.returncode == 0, result.stderr
    assert sorted(seen["chat"]) == [f"chat/{MESSAGE_B}/a.pdf", "chat/files.md"]
    assert f"- `{MESSAGE_A}/huge.bin` (file {NOTE}): left out, to stay within the runner's room" in seen["chat"]["chat/files.md"]
    assert seen["argv"][1].endswith(f"Left out, to stay within the runner's 256 MB for files, the oldest first: file {NOTE}.")
    assert [p for _, p, _, _ in loam.requests if "/files/" in p] == [f"/api/v1/runs/7/files/{PDF}"]  # nothing fetched in vain


@pytest.mark.parametrize("files", [
    [a_file(PDF, "../../escape", b"x")], [a_file(PDF, f"{MESSAGE_A}/..", b"x")], [a_file(PDF, f"{MESSAGE_A}/sub/deeper", b"x")],
    [a_file(PDF, f"{MESSAGE_A}/a", b"x"), a_file(NOTE, f"{MESSAGE_A}/a", b"y")], [{"id": "../x", "path": f"{MESSAGE_A}/a", "size": 1, "sha256": "0" * 64}],
])
def test_chat_files_the_runner_cant_write_safely_fail_the_run(runner, files):
    result, loam, seen = runner("ok", bundle=with_chat_files(*files))
    assert result.returncode == 1 and seen is None
    assert loam.ends == [{"status": "failed", "summary": "The runner failed: the bundle has chat files the runner can't write"}]


def test_loam_url_is_where_the_runner_reached_loam(runner):
    result, loam, seen = runner("ok", bundle=lambda url: a_bundle(url, env={"LOAM_URL": "http://elsewhere"}))
    assert result.returncode == 0 and seen["env"]["LOAM_URL"] == loam.url  # a bundle can't point the agent elsewhere
    assert_no_token(result, loam)


def test_without_its_inputs_it_runs_and_reports_nothing(runner):
    result, loam, seen = runner("ok", LOAM_RUN_TOKEN="loam_assistant_" + "x" * 32)
    assert result.returncode == 2 and seen is None and loam.requests == []
    assert "loam_assistant_" not in result.stdout + result.stderr


def test_when_loam_cant_take_the_report_it_says_so_without_the_token(runner):
    result, loam, _ = runner("ok", LOAM_URL="http://127.0.0.1:9")  # nothing listens there
    assert result.returncode == 1
    assert "runner: couldn't report the end of run 7" in result.stderr
    assert RUN_TOKEN not in result.stdout + result.stderr


# --- Skills ---------------------------------------------------------------------------------------------------

SKILL_MD = b"---\nname: loam-check\ndescription: Adds a word\n---\nEnd with ZEBRAFISH.\n"
SCRIPT = b"#!/usr/bin/env python3\nprint(1)\n"


def a_skill(files: dict | None = None) -> tuple[dict, dict]:
    """(the skill loam-check v3 as a bundle names it, with `files` beside its SKILL.md, and their bytes by sha256)."""
    files = {"SKILL.md": SKILL_MD} | (files or {})
    listed = [{"path": p, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()} for p, b in files.items()]
    return {"name": "loam-check", "version": 3, "files": listed}, {f["sha256"]: files[f["path"]] for f in listed}


def with_skills(*skills: dict, **changes):
    return lambda url: a_bundle(url, prompt="Do your work", skills=list(skills), skills_dir=".claude/skills", **changes)


def test_skills_are_written_with_their_modes_before_claude_starts_and_its_skill_calls_are_reported(runner):
    skill, blobs = a_skill({"scripts/check.py": SCRIPT, "references/rules.md": b"Be brief.\n", "references/copy.md": b"Be brief.\n"})
    result, loam, seen = runner("skill", bundle=with_skills(skill), attachments=blobs)
    assert result.returncode == 0, result.stderr
    assert seen["skills"] == {".claude/skills/loam-check/SKILL.md": [SKILL_MD.decode(), "0o600"],
                              ".claude/skills/loam-check/scripts/check.py": [SCRIPT.decode(), "0o700"],  # it starts with #!
                              ".claude/skills/loam-check/references/rules.md": ["Be brief.\n", "0o600"],
                              ".claude/skills/loam-check/references/copy.md": ["Be brief.\n", "0o600"]}
    assert {d: m for d, m in seen["folders"].items() if d != ".claude"} == {
        ".claude/skills": "0o700", ".claude/skills/loam-check": "0o700", ".claude/skills/loam-check/scripts": "0o700",
        ".claude/skills/loam-check/references": "0o700"}
    fetched = [(path, auth) for method, path, auth, _ in loam.requests if "/skills/" in path]
    assert fetched == [(f"/api/v1/runs/7/skills/{f['sha256']}", f"Bearer {RUN_TOKEN}") for f in skill["files"][:-1]]  # the copy: fetched once
    assert loam.ends[0]["tools"] == [{"name": "Skill(loam-check)", "calls": 1, "errors": 0}, {"name": "Skill(other)", "calls": 1, "errors": 1}]
    assert seen["argv"][1] == "Do your work"  # nothing about skills in the prompt: the runtime lists them itself


def test_opencodes_skill_calls_are_reported_by_name(runner):
    result, loam, _ = runner("skill", an_opencode_bundle)
    assert result.returncode == 0, result.stderr
    assert loam.ends[0]["tools"] == [{"name": "skill(loam-check)", "calls": 1, "errors": 0}, {"name": "skill(other)", "calls": 1, "errors": 1}]


def test_a_skill_file_that_doesnt_match_fails_the_run_naming_the_skill_and_the_file(runner):
    skill, blobs = a_skill({"references/rules.md": b"what loam stored"})
    blobs[skill["files"][1]["sha256"]] = b"changed since"
    result, loam, seen = runner("ok", bundle=with_skills(skill), attachments=blobs)
    assert result.returncode == 1 and seen is None
    assert loam.ends == [{"status": "failed", "summary": "The runner failed: skill loam-check v3: references/rules.md:"
                                                        " it didn't match the size and sha256 loam stored"}]
    del blobs[skill["files"][0]["sha256"]]
    _, loam, _ = runner("ok", bundle=with_skills(skill), attachments=blobs)
    assert loam.ends[0]["summary"] == "The runner failed: skill loam-check v3: SKILL.md: loam answered HTTP 404"


def test_a_skill_file_the_runner_cant_write_fails_the_run_naming_the_skill_and_the_file(runner):
    skill, blobs = a_skill({"a": b"a file", "a/b": b"in a folder of the same name"})  # loam.skills refuses this at import
    result, loam, seen = runner("ok", bundle=with_skills(skill), attachments=blobs)
    assert result.returncode == 1 and seen is None
    assert loam.ends[0]["summary"] in ("The runner failed: skill loam-check v3: a/b: the runner couldn't write it (ENOTDIR)",
                                        "The runner failed: skill loam-check v3: a/b: the runner couldn't write it (EEXIST)")


def test_skills_that_dont_fit_fail_the_run_before_anything_is_fetched(runner):
    huge = {"name": "huge", "version": 1, "files": [{"path": "SKILL.md", "size": 10**15, "sha256": "0" * 64}]}
    small, blobs = a_skill()
    result, loam, seen = runner("ok", bundle=with_skills(small, huge), attachments=blobs)
    assert result.returncode == 1 and seen is None
    summary = loam.ends[0]["summary"]
    assert summary.startswith(f"The runner failed: its skills don't fit: loam-check v3 (0.0 MB), huge v1 ({10**15 / 1024**2:.1f} MB) need ")
    assert "and the runner's /tmp, a tmpfs of 768 MB (loam/orchestrator.py) has " in summary and "free, of which the runner keeps 64.0 MB" in summary
    assert not [p for _, p, _, _ in loam.requests if "/skills/" in p]


@pytest.mark.parametrize("change", [
    {"skills": [{"name": "../evil", "version": 1, "files": []}]},
    {"skills": [{"name": "x", "version": 1, "files": [{"path": "../../escape", "size": 1, "sha256": "0" * 64}]}]},
    {"skills": [{"name": "x", "version": 1, "files": [{"path": "a/./b", "size": 1, "sha256": "0" * 64}]}]},
    {"skills": [{"name": "x", "version": 1, "files": [{"path": "/etc/passwd", "size": 1, "sha256": "0" * 64}]}]},
    {"skills": [{"name": "x", "version": 1, "files": [{"path": "a\nb", "size": 1, "sha256": "0" * 64}]}]},
    {"skills": [{"name": "x", "version": 1, "files": []}, {"name": "x", "version": 2, "files": []}]},
    {"skills": [{"name": "x", "version": 1, "files": []}], "skills_dir": "../skills"},
    {"skills": "x"},
])
def test_a_skill_the_runner_cant_write_safely_fails_the_run(runner, change):
    result, loam, seen = runner("ok", bundle=lambda url: a_bundle(url, skills_dir=".claude/skills") | change)
    assert result.returncode == 1 and seen is None
    assert loam.ends[0]["summary"].startswith("The runner failed: the bundle") and "evil" not in loam.ends[0]["summary"]


# --- The runner's container, as the orchestrator creates it (loam.orchestrator.spec) ---------------------------------

def test_the_runner_container_is_locked_down():
    spec = orchestrator.spec(7, RUN_TOKEN, "api.anthropic.com")
    assert spec["Image"] == "loam-agent-runner:local"
    assert spec["Env"] == ["LOAM_URL=http://loam:8484", "LOAM_RUN_ID=7", f"LOAM_RUN_TOKEN={RUN_TOKEN}"]
    host = spec["HostConfig"]
    assert host["NetworkMode"] == "loam-runners" and host["AutoRemove"] and host["Init"]
    assert host["ReadonlyRootfs"] and host["CapDrop"] == ["ALL"] and host["SecurityOpt"] == ["no-new-privileges:true"]
    assert set(host["Tmpfs"]) == {"/tmp", "/home/runner"} and all("size=" in o and "nosuid" in o for o in host["Tmpfs"].values())
    uid = re.search(r"--uid (\d+)", (ROOT / "runner" / "Dockerfile").read_text())[1]  # the runner user owns its home: OpenCode writes there
    assert f"uid={uid},gid={uid},mode=0700" in host["Tmpfs"]["/home/runner"]
    # /tmp holds the run's folder: the task files (at most TASKS_MAX, above loam's 200 MB per goal) and room for Claude Code.
    tasks_max = int(re.search(r"const TASKS_MAX = (\d+) \* MB;", ENTRYPOINT.read_text())[1])
    tmp_mb = int(re.search(r"size=(\d+)m", host["Tmpfs"]["/tmp"])[1])
    assert 200 <= tasks_max and tmp_mb >= tasks_max + 512 and host["Memory"] >= (tmp_mb + 1024) * 1024**2
    assert not host["Privileged"] and host["Binds"] == [] and "Mounts" not in host and "CapAdd" not in host
    assert host["Memory"] == host["MemorySwap"] == 2 * 1024**3 and host["PidsLimit"] == 512
    assert 10**9 <= host["NanoCpus"] <= 2 * 10**9  # exact values: the test below
    assert set(spec) == {"Image", "Env", "Labels", "HostConfig"} and spec["Labels"] == {"loam.run": "7"}  # no owner's name in it


@pytest.mark.parametrize("cpus, nano", [(1, 10**9), (2, 2 * 10**9), (16, 2 * 10**9), (None, 10**9)])
def test_the_runner_never_asks_for_more_cpus_than_the_host_has(monkeypatch, cpus, nano):
    # Docker refuses a container whose limit is above the host's CPUs (400), so on a 1-vCPU host every run failed.
    monkeypatch.setattr(orchestrator.os, "process_cpu_count", lambda: cpus)
    assert orchestrator.spec(7, RUN_TOKEN, "chatgpt.com")["HostConfig"]["NanoCpus"] == nano


def an_opencode_bundle(url: str) -> dict:
    return a_bundle(url, runtime="opencode", files={"system-prompt.md": "You are Assistant.", "opencode.json": "{}\n"},
                    command=["opencode", "run", "Do your work", "--agent", "loam", "--format", "json"],
                    secrets={"OPENCODE_AUTH_CONTENT": OPENCODE_AUTH})


def test_an_opencode_run_is_ok_with_its_last_answer_and_no_price_on_a_subscription(runner):
    result, loam, seen = runner("ok", an_opencode_bundle)
    assert result.returncode == 0, result.stderr
    assert seen["argv"] == ["run", "Do your work", "--agent", "loam", "--format", "json"]
    assert seen["files"] == ["opencode.json", "system-prompt.md"]
    assert seen["env"] == {"OPENCODE_AUTH_CONTENT": OPENCODE_AUTH, "LOAM_TOKEN": RUN_TOKEN, "LOAM_RUN_TOKEN": None}
    assert loam.ends == [{"status": "ok", "exit_code": 0, "summary": "Planned the week", "tools": []}]  # ChatGPT prices it at 0: no cost


def test_an_opencode_run_reports_its_cost_and_its_errors(runner):
    _, loam, _ = runner("priced", an_opencode_bundle)
    assert loam.ends == [{"status": "ok", "exit_code": 0, "cost_usd": 0.01, "summary": "Done", "tools": []}]
    result, loam, _ = runner("error", an_opencode_bundle)
    assert result.returncode == 1
    assert loam.ends == [{"status": "failed", "exit_code": 1, "summary": "opencode: Unauthorized", "tools": []}]


def test_an_opencode_server_error_reports_the_error_its_log_names_not_the_generic_message(runner):
    """OpenCode's error event says "Unexpected server error" and a ref; the log line with that ref (--print-logs) says why."""
    result, loam, _ = runner("unknown_model", an_opencode_bundle)
    assert result.returncode == 1
    assert loam.ends == [{"status": "failed", "exit_code": 1, "tools": [], "summary": "opencode: ProviderModelNotFoundError:"
                          ' Model not found: openai/gpt-6.1-terra. Did you mean: "gpt-5.6-terra"?'}]


def test_the_access_token_inside_opencodes_credentials_is_scrubbed_on_its_own(runner):
    result, loam, _ = runner("leaky", an_opencode_bundle)
    assert loam.ends == [{"status": "ok", "exit_code": 0, "summary": "My access token: [redacted]", "tools": []}]
    assert ACCESS not in result.stdout + result.stderr


def test_a_crashed_opencode_reports_the_error_not_just_buns_last_line(runner):
    result, loam, _ = runner("bun_crash", an_opencode_bundle)
    assert result.returncode == 1
    [end] = loam.ends
    assert end["status"] == "failed" and end["summary"].endswith("| Bun v1.3.14 (Linux arm64)")
    assert "error: EROFS: read-only file system, open '/usr/local/lib/x'" in end["summary"]


def a_codex_bundle(url: str, **changes) -> dict:
    return a_bundle(url, runtime="codex", files={}, home={"env": "CODEX_HOME", "files": {"config.toml": 'model = "gpt-6-luna"\n'}},
                    command=["codex", "exec", "--json", "--", "Do your work"], prompt="Do your work", skills_dir=".agents/skills",
                    secrets={"auth.json": CODEX_AUTH}) | changes


def test_a_codex_run_gets_its_home_with_the_login_as_a_file_and_is_ok_with_its_last_answer(runner, tmp_path):
    """Codex's config and login go into a folder of their own under the runner's home, never the run's folder,
    0600 in a 0700 folder; the agent's environment names that folder and holds no login; a retry or a notice Codex
    prints isn't a failure; its MCP and shell calls are its tools, a failed command an error; no cost."""
    result, loam, seen = runner("ok", a_codex_bundle)
    assert result.returncode == 0, result.stderr
    assert seen["argv"] == ["exec", "--json", "--", "Do your work"] and seen["files"] == []
    home = Path(seen["home"])
    assert home.parent == tmp_path and not Path(seen["cwd"]).is_relative_to(home) and seen["home_mode"] == "0o700"
    assert seen["home_files"] == {"config.toml": ['model = "gpt-6-luna"\n', "0o600"], "auth.json": [CODEX_AUTH, "0o600"]}
    assert seen["env"] == {"auth.json": None, "LOAM_TOKEN": RUN_TOKEN, "LOAM_RUN_TOKEN": None, "LOAM_URL": loam.url}
    assert not home.exists()  # removed with the run's folder
    assert loam.ends == [{"status": "ok", "exit_code": 0, "summary": "Planned the week",
                           "tools": [{"name": "mcp__loam__me", "calls": 1, "errors": 0}, {"name": "exec_command", "calls": 1, "errors": 1}]}]


def test_a_failed_codex_turn_fails_the_run_with_its_reason(runner):
    result, loam, _ = runner("failed", a_codex_bundle)
    assert result.returncode == 1
    assert loam.ends == [{"status": "failed", "exit_code": 1, "summary": "codex: unexpected status 401 Unauthorized", "tools": []}]


def test_the_access_token_in_codexs_login_file_is_scrubbed(runner):
    result, loam, _ = runner("leaky", a_codex_bundle)
    assert loam.ends == [{"status": "ok", "exit_code": 0, "summary": "My access token: [redacted]", "tools": []}]
    assert "chatgpt-access-" not in result.stdout + result.stderr


@pytest.mark.parametrize("home", [
    {"env": "codex_home", "files": {}},  # not a variable's name
    {"env": "OPENCODE_HOME", "files": {}},  # a harmless variable, but not the one home there is (CODEX_HOME)
    {"env": "CODEX_HOME", "files": {"../config.toml": "x"}},  # outside the home
    {"env": "CODEX_HOME", "files": {"auth.json": "a file that would hide the login"}},  # a name twice
    {"env": "CODEX_HOME"},
])
def test_a_home_the_runner_cant_write_safely_fails_the_run(runner, home):
    result, loam, seen = runner("ok", lambda url: a_codex_bundle(url, home=home))
    assert seen is None and result.returncode == 1
    [end] = loam.ends
    assert end["status"] == "failed" and end["summary"].startswith("The runner failed: the bundle has a home the runner can't write")


def test_a_home_the_runner_cant_write_to_fails_the_run_before_the_agent_starts(runner, tmp_path):
    result, loam, seen = runner("ok", HOME=str(tmp_path / "no-such-home"))
    assert seen is None and result.returncode == 1
    assert loam.ends == [{"status": "failed", "summary": f"The runner can't write to its home {tmp_path / 'no-such-home'}:"
                                                          " its tmpfs needs the runner's uid (loam/orchestrator.py)"}]


def test_each_providers_runs_are_on_a_network_whose_proxy_lets_its_host_through_and_nothing_else():
    """The network spec (ADR 0004, 0045, 0071; #75): each provider's runs go on the network the orchestrator keys by its
    `egress` host. That network is internal, loam is on it, and one proxy is, answering as loam-egress (the name the
    runner image's HTTPS_PROXY has), whose hosts file lists that host alone. No proxy is on two runner networks, so a
    ChatGPT run (which with Shell reads your ChatGPT history, ADR 0006) can't reach openrouter.ai, nor an OpenRouter run
    chatgpt.com. And the agent page names the same host for each."""
    compose = yaml.safe_load((ROOT / "compose.yml").read_text())
    key_of = {n.get("name", key): key for key, n in compose["networks"].items()}
    nets = lambda s: s.get("networks") if isinstance(s.get("networks"), dict) else dict.fromkeys(s.get("networks") or [])  # noqa: E731
    runner_networks = {key_of[n] for n in orchestrator.NETWORKS.values()}
    assert set(orchestrator.NETWORKS) == {p.egress for p in providers.PROVIDERS.values()} and len(runner_networks) == 3
    shown = (ROOT / "web" / "src" / "lib" / "agents.ts").read_text()
    for p in providers.PROVIDERS.values():
        network = orchestrator.NETWORKS[p.egress]
        key = key_of[network]
        assert compose["networks"][key]["internal"] is True and key in nets(compose["services"]["loam"]), p.kind
        [proxy] = [s for s in compose["services"].values() if key in nets(s) and "squid" in s.get("image", "")]
        assert set(nets(proxy)) & runner_networks == {key}, p.kind  # on its own runner network, and no other
        # loam and that proxy alone: never the socket proxy or the orchestrator, which would hand runs Docker
        assert {name for name, s in compose["services"].items() if key in nets(s)} == {"loam", next(
            name for name, s in compose["services"].items() if s is proxy)}, p.kind
        assert proxy["container_name"] == "loam-egress" or (nets(proxy)[key] or {}).get("aliases") == ["loam-egress"], p.kind
        [hosts] = [v.split(":")[0] for v in proxy["volumes"] if v.endswith(":/etc/squid/hosts:ro")]
        assert [h for h in (ROOT / hosts).read_text().split() if not h.startswith("#")] == [p.egress], p.kind
        assert orchestrator.spec(7, RUN_TOKEN, p.egress)["HostConfig"]["NetworkMode"] == network
        assert f"{p.kind}: ['{p.egress}']" in shown, p.kind


def test_the_agent_holds_no_credential_but_its_run_token_and_its_subscription_token(runner):
    """What the runner adds to the agent's environment is LOAM_URL, LOAM_TOKEN (the run token), the
    bundle's env and its secrets, and it takes LOAM_RUN_TOKEN away; everything else is the container's own, which
    scripts/runner-check.sh scans in the runner image with the orchestrator's options, along with its files."""
    result, _, seen = runner("ok")
    assert result.returncode == 0, result.stderr
    agent_env, own = seen["all_env"], {"PATH", "HOME", "TMPDIR", "LOAM_URL", "LOAM_RUN_ID", "LOAM_RUN_TOKEN", "FAKE_CLAUDE", "FAKE_SEEN"}
    added = {k for k in set(agent_env) - own - set(os.environ) if not k.startswith("LC_")}  # Python sets LC_CTYPE for its children (PEP 538)
    assert added == {"LOAM_TOKEN", "LOAM_API_URL", "CLAUDE_CODE_OAUTH_TOKEN"} and "LOAM_RUN_TOKEN" not in agent_env
    looks_like = re.compile(r"sk-ant-[a-z]{2,6}[0-9]{2}-[A-Za-z0-9_-]{20,}|loam(run|orch)?_[a-z0-9-]*_?[A-Za-z0-9]{32}")
    assert {k for k, v in agent_env.items() if looks_like.search(v)} == {"LOAM_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}
    assert (agent_env["LOAM_TOKEN"], agent_env["CLAUDE_CODE_OAUTH_TOKEN"]) == (RUN_TOKEN, CLAUDE_TOKEN)
