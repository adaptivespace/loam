"""Stand-in for `docker run … curlimages/curl ARGS` in tests/test_scripts.py (see tests/fake_bin/docker): curl as seen
from the runner and socket-proxy networks. Each runner network's egress proxy lets only its provider through
(api.anthropic.com on loam-runners, chatgpt.com on loam-runners-openai, openrouter.ai on loam-runners-openrouter),
nothing else is reachable, outside names
don't resolve; the socket proxy answers /_ping, refuses /images, and records the containers it creates. Starting one
runs the real runner entrypoint against FAKE_LOAM_URL, with FAKE_CLAUDE_BIN's claude, opencode and codex."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ["FAKE_DATA"]).parent
PROVIDERS = {"loam-runners": "api.anthropic.com", "loam-runners-openai": "chatgpt.com", "loam-runners-openrouter": "openrouter.ai"}


def main(args: list[str]) -> int:
    proxy, method, write_out, stdin_body, discard = None, "GET", "", False, False
    url = None
    it = iter(args)
    for a in it:
        if a == "-x":
            proxy = next(it)
        elif a == "-X":
            method = next(it)
        elif a == "-w":
            write_out = next(it)
        elif a == "-o":
            discard = next(it) == "/dev/null"
        elif a in ("-H", "--max-time", "--noproxy"):
            next(it)
        elif a == "--data-binary":
            stdin_body = next(it) == "@-"
        elif not a.startswith("-"):
            url = a
    host = urlsplit(url).hostname

    def answer(code: int, body: str = "") -> int:
        sys.stdout.write(("" if discard else body) + write_out.replace("\\n", "\n").replace("%{http_code}", str(code)))
        return 0

    if host == "loam-docker-proxy":
        path = urlsplit(url).path
        if path == "/_ping":
            return answer(200, "OK")
        if method == "POST" and path == "/containers/create":
            name = re.fullmatch(r"name=(loam-run-\d+)", urlsplit(url).query).group(1)
            spec = json.loads(sys.stdin.read() if stdin_body else "{}")
            (STATE / "containers").mkdir(exist_ok=True)
            (STATE / "containers" / f"{name}.json").write_text(json.dumps(spec))
            return answer(201, json.dumps({"Id": name}))
        if method == "POST" and (m := re.fullmatch(r"/containers/(loam-run-\d+)/start", path)):
            spec = json.loads((STATE / "containers" / f"{m.group(1)}.json").read_text())
            env = dict(e.split("=", 1) for e in spec["Env"]) | {"LOAM_URL": os.environ["FAKE_LOAM_URL"]}
            env |= {"PATH": f"{os.environ['FAKE_CLAUDE_BIN']}{os.pathsep}{os.environ['PATH']}", "HOME": str(STATE / "home")}
            with open(STATE / f"{m.group(1)}.log", "w") as log:
                subprocess.Popen(["node", str(ROOT / "runner" / "entrypoint.mjs")], env=env, stdout=log, stderr=log,
                                 start_new_session=True)
            return answer(204)
        return answer(403, "Forbidden")
    if proxy:  # the egress proxy of the network the probe runs on
        if host == PROVIDERS.get(os.environ.get("FAKE_NETWORK", "")):
            return answer(404 if host == "api.anthropic.com" else 403)
        sys.stdout.write(write_out.replace("%{http_code}", "000"))
        return 56  # CONNECT refused
    if re.fullmatch(r"[\d.]+", host or ""):
        return 28  # no route out of an internal network: times out
    return 6  # couldn't resolve the host


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
