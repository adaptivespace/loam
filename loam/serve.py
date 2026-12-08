"""loam's container command (ADR 0042): `python -m loam.serve`. LOAM_HTTPS picks how loam serves its site.

- `off` (the default): uvicorn alone, as before. This process becomes uvicorn (exec), on port 8484, which compose
  publishes on the host's 127.0.0.1:8484: for localhost, or behind a reverse proxy of yours (docs/INSTALL.md).
- `internal`: Caddy in front, on ports 80 and 443, with a certificate from its own CA for LOAM_PUBLIC_URL's name or
  address on your LAN or tailnet. scripts/https-trust.sh exports the CA's root for your devices to trust.
- `auto`: the same, with a certificate from Let's Encrypt for LOAM_PUBLIC_URL's domain, and HSTS.

With Caddy, this process starts both and stays their parent (PID 1): SIGTERM or SIGINT goes on to both, and when either
one stops, it stops the other and exits, so Docker's restart policy restarts the container. uvicorn still listens on
8484 as with `off`: the healthcheck, the runners and the orchestrator reach it there. It trusts forwarded headers from
127.0.0.1 only, which is Caddy. Caddy keeps its CA, its certificates and its instance id in /data/caddy, on loam's
volume, so a recreated container keeps the root your devices trust.
"""

import ipaddress
import os
import signal
import sys
import time
from urllib.parse import urlsplit

from loam.config import address, https_mode

# --no-proxy-headers: request.client stays the socket peer; loam.auth decides which forwarded headers to believe.
# --timeout-graceful-shutdown 5: the orchestrator's long poll is always open; a stop ends it after 5 s, so the
# app still shuts down before Docker's 10 s are up.
UVICORN = ["uvicorn", "--factory", "loam.app:create_app", "--host", "0.0.0.0", "--port", "8484", "--no-server-header",
           "--no-proxy-headers", "--no-access-log", "--timeout-graceful-shutdown", "5"]
CADDY_ADDRESS = "127.0.0.1"  # where Caddy connects to uvicorn from: the one proxy uvicorn trusts
STOP_WAIT = 8  # seconds the others get to stop once one has, before they're killed: within Docker's 10 s
CADDYFILE = "/tmp/Caddyfile"  # one file, written anew at each start
# Caddy adds "caddy" to these: /data/caddy, beside its storage, for its instance id (and its config, unused here)
CADDY_HOME = {"XDG_DATA_HOME": "/data", "XDG_CONFIG_HOME": "/data"}
PRIVATE_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa")  # names no public CA issues for


def _public_name(host: str) -> bool:
    """A name Let's Encrypt can issue for: not an IP address, not one label, not a name of a private network."""
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False
    except ValueError:
        pass
    host = host.lower().rstrip(".")
    return "." in host and not host.endswith(PRIVATE_SUFFIXES)


def site(mode: str, public_url: str | None) -> str:
    """The site Caddy serves: LOAM_PUBLIC_URL's host. Raises ValueError unless it's https and has no port, and, in
    `auto`, a public name."""
    parts = urlsplit(address(public_url) or "")
    # staff-engineer: no port, since Caddy listens on 443 and redirects http to https on it. A host port other than
    # 443 would need Caddy's https_port to match the published one; add it when someone needs it.
    if parts.scheme != "https" or parts.port is not None:
        raise ValueError(f"LOAM_HTTPS={mode} needs LOAM_PUBLIC_URL to be https:// and a name or address, with no "
                         f"port, e.g. https://loam.example.com; it is {public_url or 'not set'!r}")
    if mode == "auto" and not _public_name(parts.netloc):
        raise ValueError(f"LOAM_HTTPS=auto needs a public domain, which Let's Encrypt can check; {parts.netloc!r} is "
                         "an address, or a name on your own network: use LOAM_HTTPS=internal for it")
    return parts.netloc  # an IPv6 literal keeps its brackets, as Caddy wants it


def caddyfile(mode: str, host: str) -> str:
    """Caddy's configuration. It adds no response header to loam's but HSTS in `auto` (a name a public CA vouches
    for, so a browser may hold it to https), and drops the Server and Via it would add. No admin API and no HTTP/3 (and
    so no Alt-Svc): it listens on 80 and 443 over TCP only. default_sni: a browser sends no name for an address
    (https://192.168.1.20), and Caddy would otherwise look for a certificate for the container's own address.
    CF-Connecting-IP is dropped from requests: a client's own, which nothing behind Caddy should believe (loam.auth
    reads it only with `,cloudflare`, which Caddy mode refuses). X-Forwarded-For is Caddy's own, as it trusts no proxy
    in front of it."""
    tls = "\ttls internal\n" if mode == "internal" else ""
    hsts = '\theader Strict-Transport-Security "max-age=31536000"\n' if mode == "auto" else ""
    return f"""{{
	admin off
	persist_config off
	storage file_system /data/caddy
	skip_install_trust
	default_sni {host}
	grace_period 5s
	servers {{
		protocols h1 h2
	}}
}}

{host} {{
{tls}{hsts}	header {{
		-Server
		-Via
	}}
	reverse_proxy {CADDY_ADDRESS}:8484 {{
		header_up -CF-Connecting-IP
	}}
}}
"""


def supervise(commands: list[tuple[list[str], dict[str, str]]]) -> int:
    """Start the commands, each with its environment, and wait. When one exits, stop the rest (SIGTERM, then SIGKILL
    after STOP_WAIT s) and return its exit code, or 1 if that was 0: it wasn't asked to stop. SIGTERM or SIGINT goes on
    to every command, and then it returns 0 once all have exited. As PID 1 it also reaps whatever orphans the
    container's processes leave."""
    live: dict[int, str] = {}
    stopping: list[int] = []

    def send(signum: int) -> None:
        for pid in list(live):
            try:
                os.kill(pid, signum)
            except ProcessLookupError:
                pass

    def forward(signum, _frame) -> None:
        stopping.append(signum)
        send(signum)

    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, forward)
    for command, env in commands:
        live[os.posix_spawnp(command[0], command, env)] = command[0]
        if stopping:  # a stop that came before this one started
            send(stopping[0])
    while True:
        pid, status = os.wait()
        if pid in live:
            break
    name, code = live.pop(pid), os.waitstatus_to_exitcode(status)
    if not stopping:
        print(f"loam.serve: {name} stopped (exit {code}); stopping the rest, so that Docker restarts loam",
              file=sys.stderr, flush=True)
    send(signal.SIGTERM)
    deadline = time.monotonic() + STOP_WAIT
    while live:
        pid, _ = os.waitpid(-1, os.WNOHANG)
        if pid:
            live.pop(pid, None)
            continue
        if time.monotonic() > deadline:
            send(signal.SIGKILL)
        time.sleep(0.05)
    return 0 if stopping else (code if code > 0 else 1)


def main() -> int:
    try:
        mode = https_mode(os.environ.get("LOAM_HTTPS"))
    except ValueError as error:
        sys.exit(str(error))
    if mode == "off":
        os.execvp(UVICORN[0], UVICORN)
    proxy = os.environ.get("LOAM_TRUSTED_PROXY")
    if proxy and proxy != CADDY_ADDRESS:
        sys.exit(f"LOAM_HTTPS={mode} puts Caddy in front of loam, the only proxy it trusts; "
                 f"LOAM_TRUSTED_PROXY={proxy!r} is for a proxy of yours, with LOAM_HTTPS=off")
    try:
        host = site(mode, os.environ.get("LOAM_PUBLIC_URL"))
    except ValueError as error:
        sys.exit(str(error))
    with open(CADDYFILE, "w") as file:
        file.write(caddyfile(mode, host))
    print(f"loam.serve: Caddy serves https://{host} ({mode}) in front of uvicorn", file=sys.stderr, flush=True)
    caddy = ["caddy", "run", "--config", CADDYFILE, "--adapter", "caddyfile"]
    uvicorn_env = {**os.environ, "LOAM_TRUSTED_PROXY": CADDY_ADDRESS}
    return supervise([(caddy, {**os.environ, **CADDY_HOME}), (UVICORN, uvicorn_env)])


if __name__ == "__main__":
    sys.exit(main())
