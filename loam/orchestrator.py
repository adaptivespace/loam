"""The orchestrator (ADR 0004): it starts the runs loam says are due, each in its runner container. A second
service from loam's image, `python -m loam.orchestrator`, holding only the orchestrator token, on two internal networks:
one shared with loam, one with the Docker socket proxy. loam itself never gets Docker access, and nothing listens here.

1. GET /runs/due?wait=WAIT: a long poll loam answers as soon as something is due (loam.wake), or empty after WAIT s.
2. POST /agents/{id}/runs for each due agent. A refused start (409: another check started it, or it isn't due any more)
   is normal: logged, never a failed run, no wait.
3. POST /containers/create?name=loam-run-<id>, then /containers/<Id>/start, on the socket proxy, with `spec`.
4. When either fails: POST /runs/{id}/end, `failed` with FAILED; a runner created but not started is removed.

loam or the socket proxy unreachable (or loam failing, or refusing the token): it waits, doubling from BACKOFF_MIN to
BACKOFF_MAX with jitter, and tries again. A round that started nothing lasts at least ROUND_MIN, so a loam that answers
at once without starting anything (an older one, which ignores `wait`) isn't asked in a loop. SIGTERM ends it at once
while it waits, otherwise once the run it's starting has its runner. It logs each start; the token is scrubbed from every
log line (loam.secrets), and no request body is logged, so no run token is either.

`--check` (scripts/orchestrator-switch.sh, install/'s orchestrator_up): loam takes the token, and the socket proxy answers
but refuses images. It prints what each answered and exits 0 when all is so, REFUSED (3) when loam refuses the token
(401: revoked in Settings → Agents), 1 otherwise; the scripts tell a revoked token by the code, never the line.
"""

import logging
import os
import random
import re
import signal
import sys
import time
from contextlib import contextmanager
from time import monotonic

import httpx

from loam import secrets

log = logging.getLogger("loam")

WAIT = 25  # seconds of each long poll: loam.runs.WAIT_MAX
TIMEOUT = 30.0  # seconds for any other call
BACKOFF_MIN, BACKOFF_MAX = 1.0, 60.0  # seconds
ROUND_MIN = 5.0  # seconds
LOAM_URL, DOCKER_URL = "http://loam:8484", "http://loam-docker-proxy:2375"
REFUSED = 3  # --check's exit code when loam refuses the token (401); 2 is a usage error or no orchestrator token
TOKEN = re.compile(r"(?:loam|titan)orch_[A-Za-z0-9]{32}")  # loam.tokens.SHAPES["orchestrator"]: one issued before the rename too

# The runner's container (ADR 0004; tests/test_orchestrator.py pins it). scripts/runner-check.sh starts its runner with spec too.
RUNNER_IMAGE = "loam-agent-runner:local"
RUNNER_LOAM_URL = "http://loam:8484"  # loam as a runner reaches it, on its runner network
RUNNER_CPUS = 2  # at most: Docker refuses a limit above the host's CPUs, so a smaller host gets all of its own
# Each run's network by its `egress`, the one host its provider's runs reach (loam.providers, ADR 0071): the network whose
# proxy lets that host through (compose.yml, runner/egress-*.hosts; tests/test_runner.py holds them equal). Keyed by the
# provider, not the runtime: OpenCode runs on ChatGPT or OpenRouter, each on its own network. Codex shares ChatGPT's (ADR 0051).
NETWORKS = {"api.anthropic.com": "loam-runners", "chatgpt.com": "loam-runners-openai", "openrouter.ai": "loam-runners-openrouter"}
NO_NETWORK = "no-network-for-this-egress"  # anything else, or none (an older loam's answer): the create fails, and the run ends failed
LABEL = "loam.run"  # the run id, on its runner container
FAILED = "loam's orchestrator couldn't create or start the runner container; scripts/runner-check.sh shows why"


def runner_nano_cpus() -> int:
    """The runner's CPU limit: RUNNER_CPUS, or fewer when this process may use fewer CPUs. Docker refuses a limit above
    the CPUs its daemon may use (its affinity, not the CPUs online: an LXC or Proxmox container limited to 1 core shows
    the whole machine online), and the orchestrator runs beside that daemon, in its cpuset."""
    return min(RUNNER_CPUS, os.process_cpu_count() or 1) * 10**9


def spec(run_id: int, run_token: str, egress: str | None) -> dict:
    return {
        "Image": RUNNER_IMAGE,
        "Env": [f"LOAM_URL={RUNNER_LOAM_URL}", f"LOAM_RUN_ID={run_id}", f"LOAM_RUN_TOKEN={run_token}"],
        "Labels": {LABEL: str(run_id)},
        "HostConfig": {
            "NetworkMode": NETWORKS.get(egress, NO_NETWORK),
            "AutoRemove": True,
            "Init": True,
            "ReadonlyRootfs": True,
            "Tmpfs": {"/tmp": "rw,exec,nosuid,nodev,size=768m", "/home/runner": "rw,exec,nosuid,nodev,size=256m,uid=10002,gid=10002,mode=0700"},
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "Privileged": False,
            "Binds": [],
            "Memory": 2147483648,
            "MemorySwap": 2147483648,
            "NanoCpus": runner_nano_cpus(),
            "PidsLimit": 512,
        },
    }


def backoff(failures: int) -> float:
    """After the nth failure in a row: BACKOFF_MIN doubled n-1 times, at most BACKOFF_MAX, of which a random half, so
    restarted orchestrators don't come back in step."""
    delay = min(BACKOFF_MAX, BACKOFF_MIN * 2 ** (failures - 1))
    return delay / 2 + random.uniform(0, delay / 2)


class Unavailable(Exception):
    """loam or the socket proxy can't be reached, or loam fails or refuses the token: wait, then try again."""


class Stop(BaseException):
    """SIGTERM or SIGINT while it waits. Not an Exception, so nothing in between catches it."""


class Signals:
    """SIGTERM and SIGINT stop it: at once while it waits (the poll, a backoff), otherwise at the next wait."""

    def __init__(self) -> None:
        self.stopping = False
        self._waiting = False

    def install(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self._handle)

    def _handle(self, signum, frame) -> None:
        self.stopping = True
        if self._waiting:
            raise Stop

    @contextmanager
    def waiting(self):
        self._waiting = True
        try:
            if self.stopping:
                raise Stop
            yield
        finally:
            self._waiting = False

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            with self.waiting():
                time.sleep(seconds)


def _said(r: httpx.Response) -> str:
    """What an error answer says: loam's error code and message, or Docker's message; 200 characters at most."""
    try:
        body = r.json()
    except ValueError:
        return r.text[:200]
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return f"{body['error'].get('code')}: {body['error'].get('message')}"[:200]
    return str(body.get("message") if isinstance(body, dict) else body)[:200]


class Orchestrator:
    def __init__(self, loam: httpx.Client, docker: httpx.Client, wait: int = WAIT):
        self.loam, self.docker, self.wait = loam, docker, wait

    def _loam(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            r = self.loam.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise Unavailable(f"loam can't be reached: {exc!r}") from None
        if r.status_code >= 500 or r.status_code in (401, 403):
            raise Unavailable(f"loam answered {method} {path} with {r.status_code}: {_said(r)}"
                              + ("; scripts/orchestrator-token.sh issues a new token and restarts the orchestrator with it, as"
                                 " scripts/orchestrator-switch.sh does with the stored one" if r.status_code == 401 else ""))
        return r

    def due(self) -> list[dict]:
        r = self._loam("GET", "/api/v1/runs/due", params={"wait": self.wait})
        try:
            return r.json()["due"]
        except (ValueError, KeyError, TypeError):
            raise Unavailable(f"loam answered GET /runs/due with {r.status_code}, but no due list") from None

    def start(self, agent: dict) -> bool:
        """Start one due agent's run, then its runner; whether a run started. A runner that can't be created or started
        ends its run failed; an unreachable socket proxy is Unavailable, after that."""
        r = self._loam("POST", f"/api/v1/agents/{agent['agent_id']}/runs")
        if r.status_code != 201:  # 409 is normal: another check started it, or it isn't due any more
            (log.info if r.status_code == 409 else log.warning)("Not starting %s (agent %s): %s", agent["name"], agent["agent_id"], _said(r))
            return False
        run = r.json()
        try:
            self.runner(run)
        except Exception as exc:  # whatever stopped it, the run must end
            log.error("Run %s of %s: its runner couldn't be created or started (%s); ending it failed", run["run_id"], agent["name"],
                      str(exc).replace(run["run_token"], secrets.REDACTED))
            self.end_failed(run["run_id"])
            if isinstance(exc, httpx.TransportError):
                raise Unavailable(f"the socket proxy can't be reached: {exc!r}") from None
            return True
        log.info("Started run %s of %s (%s) in loam-run-%s on %s", run["run_id"], agent["name"], agent.get("trigger"), run["run_id"],
                 NETWORKS.get(run.get("egress"), NO_NETWORK))
        return True

    def runner(self, run: dict) -> None:
        r = self.docker.post("/containers/create", params={"name": f"loam-run-{run['run_id']}"},
                             json=spec(run["run_id"], run["run_token"], run.get("egress")))
        if not r.is_success:
            raise RuntimeError(f"creating it answered {r.status_code}: {_said(r)}")
        cid = r.json()["Id"]
        r = self.docker.post(f"/containers/{cid}/start")
        if not r.is_success:
            self._remove(cid)
            raise RuntimeError(f"starting it answered {r.status_code}: {_said(r)}")

    def _remove(self, cid: str) -> None:
        """Best effort: a runner created but never started isn't left behind (AutoRemove applies only once it ran)."""
        try:
            self.docker.delete(f"/containers/{cid}", params={"force": "true"})
        except httpx.HTTPError:
            pass

    def end_failed(self, run_id: int) -> None:
        try:
            r = self.loam.post(f"/api/v1/runs/{run_id}/end", json={"status": "failed", "summary": FAILED})
        except httpx.TransportError as exc:
            log.warning("Couldn't end run %s: %r; it expires on its own", run_id, exc)
            return
        if not r.is_success:
            log.warning("Ending run %s answered %s: %s", run_id, r.status_code, _said(r))

    def run(self, signals: Signals) -> None:
        log.info("Waiting for due runs at %s", self.loam.base_url)
        failures = 0
        try:
            while not signals.stopping:
                began, started = monotonic(), 0
                try:
                    with signals.waiting():
                        found = self.due()
                    for agent in found:
                        if signals.stopping:
                            break
                        started += self.start(agent)
                except Unavailable as exc:
                    failures += 1
                    delay = backoff(failures)
                    log.warning("%s; trying again in %.0f s", exc, delay)
                    signals.sleep(delay)
                    continue
                if failures:
                    log.info("loam and the socket proxy answer again")
                failures = 0
                if not started:
                    signals.sleep(ROUND_MIN - (monotonic() - began))
        except Stop:
            pass
        log.info("Stopped")


def check(loam: httpx.Client, docker: httpx.Client) -> int:
    seen = []
    for client, path in ((loam, "/api/v1/runs/due"), (docker, "/_ping"), (docker, "/images/json")):
        try:
            seen.append(str(client.get(path).status_code))
        except httpx.TransportError as exc:
            seen.append(f"unreachable ({type(exc).__name__})")
    print(f"loam /api/v1/runs/due → {seen[0]}; socket proxy /_ping → {seen[1]}, /images/json → {seen[2]}")
    if seen == ["200", "200", "403"]:
        return 0
    return REFUSED if seen[0] == "401" else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--check"]):
        print("Usage: python -m loam.orchestrator [--check]", file=sys.stderr)
        return 2
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    secrets.install_redaction()
    token = os.environ.get("LOAM_ORCHESTRATOR_TOKEN", "")
    if not TOKEN.fullmatch(token):
        log.error("LOAM_ORCHESTRATOR_TOKEN isn't an orchestrator token; scripts/orchestrator-switch.sh starts the orchestrator with it")
        return 2
    secrets.remember(token)
    with (httpx.Client(base_url=os.environ.get("LOAM_URL") or LOAM_URL, headers={"Authorization": f"Bearer {token}"},
                       timeout=httpx.Timeout(TIMEOUT, read=WAIT + TIMEOUT)) as loam,
          httpx.Client(base_url=os.environ.get("LOAM_DOCKER_URL") or DOCKER_URL, timeout=TIMEOUT) as docker):
        if args:
            return check(loam, docker)
        signals = Signals()
        signals.install()
        Orchestrator(loam, docker).run(signals)
    return 0


if __name__ == "__main__":
    sys.exit(main())
