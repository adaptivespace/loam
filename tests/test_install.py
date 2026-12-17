"""install/install.sh, update.sh, uninstall.sh, and reset-totp.sh, reset-password.sh and unlock.sh:
loam installed from a release, with no checkout. Each test publishes releases as the release workflow will, with STAMP,
to a stand-in for github.com (tests/fake_github.py, as curl), and runs the scripts as a stranger would, the downloaded
ones, against the stand-in for docker (tests/fake_bin/docker) with a HOME of its own. No Docker, no network."""

import hashlib
import io
import os
import plistlib
import pty
import re
import select
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pyotp
import pytest
import uvicorn
import yaml
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from loam import agent_setup, attachments, auth, backups, db, goals, releases
from loam.agents import OWNER_ID as ME
from loam.app import create_app, start_database
from loam.config import Settings
from fake_vault import kept_in_loam

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))  # as running a script there does
import release  # noqa: E402

INSTALL = ROOT / "install"
SCRIPTS = ("install.sh", "update.sh", "uninstall.sh", "reset-totp.sh", "reset-password.sh", "unlock.sh")
FILES = ("compose.yml", *SCRIPTS[1:])  # what an install's folder holds from its release, beside runner/ and .env
OWNER_REPO = "example/loam"
IMAGE = "ghcr.io/example/loam"
FIRST, NEXT = "2026.11.0", "2026.11.1"
# What the release workflow runs in its Assets step, in the checkout, with GITHUB_REPOSITORY, TAG and dir set: the
# scripts stamped with the repository (and install.sh with the version it installs), and runner/ as runner.tar.gz
# (test_the_release_workflow_publishes_what_the_scripts_download keeps the two the same). The release's compose.yml
# comes from scripts/release.py, as release_compose does below.
STAMP = """for f in install.sh update.sh uninstall.sh reset-totp.sh reset-password.sh unlock.sh; do
  sed -e "s|^REPO=\\"\\"|REPO=\\"$GITHUB_REPOSITORY\\"|" -e "s|^RELEASE=\\"\\"|RELEASE=\\"$TAG\\"|" "install/$f" >"$dir/$f"
done
tar --owner=0 --group=0 --numeric-owner -czf "$dir/runner.tar.gz" runner"""
LINK = re.compile(r"^  (\S+)/setup#([A-Za-z0-9_-]{43})$", re.M)  # the setup link `loam setup-link` prints
ISSUER = "https://token.actions.githubusercontent.com"  # GitHub Actions' OIDC tokens: cosign's keyless certificates


def digest(version: str) -> str:
    """The digest of a version's image, as the image job pushed it: one of its own."""
    return "sha256:" + hashlib.sha256(version.encode()).hexdigest()


def pinned(version: str) -> str:
    """loam's image as a release's compose.yml names it with .env's LOAM_VERSION, and the scripts pull it."""
    return f"{IMAGE}:{version}@{digest(version)}"


def signer(version: str, repo: str = OWNER_REPO) -> str:
    """Who signs a release's SHA256SUMS: release.yml at its tag, as its Release step verifies it before it publishes."""
    steps = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]["release"]["steps"]
    run = next(s["run"] for s in steps if s.get("name") == "Release")
    identity = re.search(r'--certificate-identity "([^"]*)"', run)[1]
    return identity.replace("$GITHUB_REPOSITORY", repo).replace("$TAG", version)


def free_port() -> int:
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def in_use(port: int) -> bool:
    with closing(socket.socket()) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@dataclass
class Host:
    tmp: Path
    env: dict
    port: int

    @property
    def home(self) -> Path:
        return self.tmp / "home"

    @property
    def loam(self) -> Path:
        return self.home / "loam"

    @property
    def volume(self) -> Path:
        return self.tmp / "volume"

    def release(self, version: str) -> Path:
        return self.tmp / "github" / OWNER_REPO / version

    def publish(self, version: str, *, latest: bool = True, actions: str = "", marked: bool = False) -> Path:
        """A release as the workflow makes it, its compose.yml publishing loam on this test's port; its steps actions,
        none by default; marked, every file of FILES ends with a line of its own. Signed, as the Release step signs it."""
        folder = self.release(version)
        folder.mkdir(parents=True)
        subprocess.run(["bash", "-c", STAMP], cwd=ROOT, check=True,
                       env={**os.environ, "GITHUB_REPOSITORY": OWNER_REPO, "TAG": version, "dir": str(folder)})
        text = release_compose((ROOT / "compose.yml").read_text(), version)
        (folder / "compose.yml").write_text(text.replace('"127.0.0.1:8484:8484"', f'"127.0.0.1:{self.port}:8484"'))
        (folder / "actions.txt").write_text(actions)  # as scripts/release.py writes it; empty for a release without steps
        if marked:
            for name in FILES:
                (folder / name).write_text((folder / name).read_text() + f"# {version}\n")
        if latest:
            (folder.parent / "latest").write_text(version + "\n")
        self.sign(version)
        return folder

    def sign(self, version: str, identity: str | None = None) -> None:
        """SHA256SUMS of the release's assets as sha256sum writes it, and its bundle as tests/fake_bin/docker's cosign
        reads one: the certificate's identity (release.yml at the version's tag, unless another is given), its issuer,
        and the sha256 of SHA256SUMS."""
        folder = self.release(version)
        assets = sorted(p for p in folder.iterdir() if not p.name.startswith("SHA256SUMS"))
        sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in assets)
        (folder / "SHA256SUMS").write_text(sums)
        bundle = f"{identity or signer(version)}\n{ISSUER}\n{hashlib.sha256(sums.encode()).hexdigest()}\n"
        (folder / "SHA256SUMS.sigstore.json").write_text(bundle)

    def run(self, script: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(script), *args], env=self.env, cwd=self.tmp, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120)

    def install(self, *args: str, version: str = FIRST) -> subprocess.CompletedProcess:
        return self.run(self.release(version) / "install.sh", *args)

    def docker_calls(self) -> str:
        log = self.tmp / "docker.log"
        return log.read_text() if log.exists() else ""

    def downloads(self) -> list[str]:
        log = self.tmp / "curl.log"
        return log.read_text().splitlines() if log.exists() else []

    def volumes(self) -> list[str]:
        """The Docker volumes there are, as tests/fake_bin/docker keeps them."""
        listed = self.tmp / "volumes"
        return listed.read_text().split() if listed.exists() else []

    def state(self) -> str:
        return (self.tmp / "state").read_text().strip()

    def dotenv(self) -> dict[str, str]:
        lines = (self.loam / ".env").read_text().splitlines()
        return dict(re.fullmatch(r"([A-Z_]+)='([^']*)'", line).groups() for line in lines if not line.startswith("#"))


@cache
def caddy_root() -> x509.Certificate:
    """The root of loam's own certificate authority, as Caddy makes it in /data/caddy with LOAM_HTTPS=internal."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Caddy Local Authority - 2026 ECC Root")])
    return (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(datetime.now(UTC)).not_valid_after(datetime.now(UTC) + timedelta(days=3650))
            .sign(key, hashes.SHA256()))


CADDY_ROOT = Path("caddy/pki/authorities/local/root.crt")  # on loam's volume


def release_compose(text: str, version: str) -> str:
    """compose.yml with its image pinned to the release, by scripts/release.py, as the workflow makes the release's."""
    return release.release_compose(text, IMAGE, version, digest(version))


def test_the_release_workflow_publishes_what_the_scripts_download():
    """release.yml's Assets step runs STAMP, and its Release attaches install.sh and every asset the scripts fetch."""
    steps = {s.get("name"): s for s in yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]["release"]["steps"]}
    assert STAMP in steps["Assets"]["run"]
    assets = re.search(r'^assets=\("\$dir"/\{([^}]*)\} ', steps["Release"]["run"], re.M)[1].split(",")
    for script in SCRIPTS[:2]:  # install.sh and update.sh download a release
        fetched = re.search(r"^for asset in ([^;]*); do", (INSTALL / script).read_text(), re.M)[1].split()
        assert fetched == [*FILES, "runner.tar.gz"] and set(fetched) < set(assets)
    assert "install.sh" in assets and "actions.txt" in assets  # update.sh's steps (scripts/release.py writes it)
    assert '-o "$stage/actions.txt" "https://github.com/$REPO/releases/download/$target/actions.txt" ||' in (INSTALL / "update.sh").read_text()


def test_the_signature_every_installed_update_sh_checks_is_this_workflow_s_at_the_tag_of_the_stamped_repository():
    """A contract with every update.sh out there, which can't change once installed: it accepts a release's SHA256SUMS
    only as signed by .github/workflows/release.yml of the repository stamped into it (STAMP, $GITHUB_REPOSITORY), run
    for the tag refs/tags/<version>. Renaming the workflow, releasing from another ref or stamping another repository
    makes every install refuse every release after it: change this test only with a way for those installs to update."""
    workflow = ROOT / ".github" / "workflows" / "release.yml"
    jobs = yaml.safe_load(workflow.read_text())
    assert jobs[True] == {"push": {"tags": ["[0-9]*"]}}  # a version's tag starts it: the run's ref is refs/tags/<version>
    run = next(s["run"] for s in jobs["jobs"]["release"]["steps"] if s.get("name") == "Release")
    assert STAMP in next(s["run"] for s in jobs["jobs"]["release"]["steps"] if s.get("name") == "Assets")
    assert 'sed -e "s|^REPO=\\"\\"|REPO=\\"$GITHUB_REPOSITORY\\"|"' in STAMP
    # The Release step sums every asset it attaches, signs the sums, and verifies them as the scripts do before it publishes
    assert '(cd "$dir" && sha256sum -- "${assets[@]##*/}" >SHA256SUMS)\n' in run
    assert '"$RUNNER_TEMP/cosign" sign-blob --yes --bundle "$dir/SHA256SUMS.sigstore.json" "$dir/SHA256SUMS" >/dev/null\n' in run
    identity = "https://github.com/$GITHUB_REPOSITORY/.github/workflows/release.yml@refs/tags/$TAG"
    assert f'--certificate-identity "{identity}"' in run and f"--certificate-oidc-issuer {ISSUER} \"$dir/SHA256SUMS\"" in run
    assert run.index("verify-blob") < run.index("gh release create")
    assert 'gh release create "$TAG" "${assets[@]}" "$dir/SHA256SUMS" "$dir/SHA256SUMS.sigstore.json" ' in run
    assert signer("2026.12.1") == f"https://github.com/{OWNER_REPO}/.github/workflows/release.yml@refs/tags/2026.12.1"
    # install.sh and update.sh check that very identity, with the cosign the workflow signs with, as its image by digest
    block = shared((INSTALL / "update.sh").read_text())
    assert '--certificate-identity "https://github.com/$REPO/.github/workflows/release.yml@refs/tags/$1"' in block
    assert f"--certificate-oidc-issuer {ISSUER} " in block
    cosign = re.search(r"^COSIGN=ghcr\.io/sigstore/cosign/cosign:v([\d.]+)@sha256:[0-9a-f]{64}$", block, re.M)
    assert cosign and cosign[1] == jobs["env"]["COSIGN_VERSION"]


@pytest.fixture
def host(tmp_path) -> Host:
    for folder in ("home", "volume", "github", "bin"):
        (tmp_path / folder).mkdir()
    with closing(db.connect(str(tmp_path / "volume" / "loam.db"))) as conn:  # what loam makes at its first start
        db.migrate(conn)
        goals.create(conn, {"title": "Before", "horizon": "life"}, ME)
    (tmp_path / "state").write_text("missing\n")
    (tmp_path / "networks").write_text("")
    (tmp_path / "loam.log").write_text("INFO loam: started\n")
    (tmp_path / "volume" / CADDY_ROOT).parent.mkdir(parents=True)  # Caddy made it as loam started, as with internal
    (tmp_path / "volume" / CADDY_ROOT).write_bytes(caddy_root().public_bytes(serialization.Encoding.PEM))
    curl = tmp_path / "bin" / "curl"
    curl.write_text(f'#!/bin/sh\nexec "$FAKE_PYTHON" "{ROOT / "tests" / "fake_github.py"}" "$@"\n')
    curl.chmod(0o755)
    python = tmp_path / "bin" / "python"  # the image's python, for what the restore's container runs
    python.write_text('#!/bin/sh\nexec "$FAKE_PYTHON" "$@"\n')
    python.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LOAM_", "FAKE_", "DOCKER_", "BASH_FUNC_"))}
    env.update(PATH=os.pathsep.join([str(tmp_path / "bin"), str(ROOT / "tests" / "fake_cron"), str(ROOT / "tests" / "fake_bin"),
                                     os.environ["PATH"]]),
               HOME=str(tmp_path / "home"), FAKE_DATA=str(tmp_path / "volume"), FAKE_PYTHON=sys.executable,
               FAKE_GITHUB=str(tmp_path / "github"), FAKE_TIMEZONE="Europe/Berlin", FAKE_UNAME="Linux 6.1.0-28-amd64")
    h = Host(tmp_path, env, free_port())
    h.publish(FIRST)
    return h


class SocketProxy(BaseHTTPRequestHandler):
    """The socket proxy as the orchestrator's --check sees it: /_ping answers, anything else is refused."""
    def log_message(self, *args):
        pass

    def do_GET(self):
        code, body = (200, b"OK") if self.path == "/_ping" else (403, b"Forbidden")
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def orchestrated(host):
    """What the orchestrator reaches: loam on the host's volume, and the socket proxy. tests/fake_bin/docker runs
    `docker exec loam-orchestrator …` here, with the token compose gave it. Returns loam's settings, the runner's
    runtimes as the scripts tell it."""
    settings = Settings(db_path=str(host.volume / "loam.db"), totp_key=Fernet.generate_key().decode(), scheduler=False,
                        runner_runtimes=frozenset({"claude-code"}))
    proxy = ThreadingHTTPServer(("127.0.0.1", 0), SocketProxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    with socket.socket() as s:  # served on the socket bound here, never a port found free and released
        s.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(settings), log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [s]}, daemon=True)
        thread.start()
        for _ in range(500):
            if server.started:
                break
            time.sleep(0.01)
        assert server.started, "loam didn't start in 5 s"
        host.env.update(FAKE_LOAM_URL=f"http://127.0.0.1:{s.getsockname()[1]}", FAKE_SOCKET_PROXY=f"http://127.0.0.1:{proxy.server_port}")
        yield settings
        server.should_exit = True
        thread.join(5)
    proxy.shutdown()


def orchestrator_tokens(host: Host) -> int:
    with closing(sqlite3.connect(host.volume / "loam.db")) as c:
        return c.execute("SELECT count(*) FROM orchestrator_token").fetchone()[0]


def agents_here(host: Host, settings: Settings) -> bool:
    """What Settings → Setup → Agents reads (loam.agent_setup.here): the runner, and an orchestrator that answered."""
    with closing(db.connect(str(host.volume / "loam.db"))) as conn:
        return agent_setup.here(conn, settings)


def assert_ok(result, last: str | None = None) -> None:
    assert result.returncode == 0, result.stdout + result.stderr
    said = result.stdout.strip().splitlines()[-1]
    assert said.startswith("OK: "), result.stdout
    if last is not None:
        assert said == f"OK: {last}", said


def assert_failed(result, reason: str) -> None:
    assert result.returncode != 0, result.stdout
    assert f"FAILED: {reason}" in result.stderr, result.stdout + result.stderr


def user_version(path: Path) -> int:
    with closing(sqlite3.connect(path)) as c:
        return c.execute("PRAGMA user_version").fetchone()[0]


def titles(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as c:
        return {row[0] for row in c.execute("SELECT title FROM goal")}


# --- install.sh -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("args, mode, url", [
    (["--address", "localhost"], "off", "http://localhost:{port}"),
    (["--address", "loam.local"], "internal", "https://loam.local"),
    (["--address", "192.168.1.20"], "internal", "https://192.168.1.20"),
    (["--address", "Loam.Tail1234.ts.net"], "internal", "https://loam.tail1234.ts.net"),  # a tailnet's: public, not reachable
    (["--address", "Loam.Example.org"], "auto", "https://loam.example.org"),
    (["--address", "loam.example.org", "--https", "internal"], "internal", "https://loam.example.org"),
    (["--address", "loam.tail1234.ts.net", "--https", "auto"], "auto", "https://loam.tail1234.ts.net"),
])
def test_a_fresh_install_with_flags_writes_its_folder_and_env_before_loam_first_starts(host, args, mode, url):
    if mode != "off" and (in_use(80) or in_use(443)):
        pytest.skip("ports 80 or 443 are in use on this machine; install.sh would rightly refuse")
    url = url.format(port=host.port)
    host.env["FAKE_PUBLIC_URL"] = url  # the container's LOAM_PUBLIC_URL, as compose gives it .env's
    result = host.install(*args, "--backups", "~/somewhere/../backups")
    assert_ok(result, f"loam {FIRST} runs at {url}, installed in {host.loam}")

    env = host.dotenv()
    # No LOAM_TIMEZONE: the zone is a setting, which the first run in the browser suggests
    assert list(env) == ["LOAM_VERSION", "LOAM_TOTP_KEY", "LOAM_PUBLIC_URL", "LOAM_HTTPS", "LOAM_BACKUP_DIR", "COMPOSE_PROJECT_NAME"]
    assert env["LOAM_VERSION"] == FIRST  # the release's own: its install.sh is stamped with it
    Fernet(env["LOAM_TOTP_KEY"].encode())  # a key loam accepts
    assert env["LOAM_TOTP_KEY"] not in result.stdout + result.stderr
    assert (env["LOAM_PUBLIC_URL"], env["LOAM_HTTPS"]) == (url, mode)
    assert env["LOAM_BACKUP_DIR"] == f"{host.home}/somewhere/../backups"  # ~/, as typed at the question
    assert env["COMPOSE_PROJECT_NAME"] == "loam"
    assert stat.S_IMODE((host.loam / ".env").stat().st_mode) == 0o600

    release = host.release(FIRST)
    for name in FILES:
        assert (host.loam / name).read_bytes() == (release / name).read_bytes(), name
    assert all(os.access(host.loam / name, os.X_OK) for name in SCRIPTS[1:])
    assert (host.loam / "runner" / "Dockerfile").read_bytes() == (ROOT / "runner" / "Dockerfile").read_bytes()
    override = host.loam / "compose.override.yml"
    assert override.exists() == (mode != "off")
    if mode != "off":
        assert 'ports: ["80:80", "443:443"]' in override.read_text()
    assert sorted(p.name for p in host.loam.iterdir() if p.name.startswith(".")) == [".env"]  # no temporary file left

    calls = host.docker_calls()
    assert f"docker pull {pinned(FIRST)}\n" in calls  # by the digest its compose.yml pins, once cosign checked the sums
    assert calls.index(" pull -q ghcr.io/sigstore/cosign/cosign:") < calls.index(" create --rm --pull never ghcr.io/sigstore/cosign/cosign:")
    assert calls.index(" create --rm --pull never ghcr.io/sigstore/cosign/cosign:") < calls.index(f" pull {IMAGE}")
    assert not any((host.tmp / "cosign").iterdir())  # its container removed
    assert "docker compose --profile core up -d\n" in calls and "build" not in calls and "--profile runners" not in calls
    assert calls.index(f" pull {IMAGE}") < calls.index(" up -d")
    assert host.state() == "running" and host.volumes() == ["loam_loam_data"]
    assert "docker exec loam loam setup-link\n" in calls and calls.index(" up -d") < calls.index("setup-link")
    assert [m[0] for m in LINK.findall(result.stdout)] == [url]  # the link for the browser, from the container
    if mode != "off":
        assert "scan this with your phone" in result.stdout  # and a QR code, for an address a phone reaches
    assert (host.loam / "loam-root.crt").exists() == (mode == "internal")  # for your devices to trust
    assert host.downloads() == [f"https://github.com/{OWNER_REPO}/releases/download/{FIRST}/{a}"
                                for a in ("SHA256SUMS", "SHA256SUMS.sigstore.json", *FILES, "runner.tar.gz")]


def test_a_release_from_before_the_setup_link_says_where_its_token_is(host):
    """A --version older than `loam setup-link` (argparse: an invalid choice, exit 2). install.sh doesn't fail
    once loam is up: it says where that version's one-time token is, its log."""
    shim = host.tmp / "bin" / "loam"
    shim.write_text('#!/usr/bin/env bash\nif [ "${1:-}" = setup-link ]; then\n'
                    '  echo "loam: error: argument command: invalid choice: \'setup-link\'" >&2; exit 2\nfi\n'
                    f'exec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"\n')
    shim.chmod(0o755)
    result = host.install()
    assert_ok(result, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert not LINK.search(result.stdout)
    assert f"loam {FIRST} prints its one-time setup token to its log: in {host.loam}, run `docker compose logs loam`" in result.stdout
    assert "invalid choice" not in result.stdout + result.stderr


def test_without_flags_or_a_terminal_it_takes_the_defaults(host):
    result = host.install()
    assert_ok(result)
    env = host.dotenv()
    assert env["LOAM_PUBLIC_URL"] == f"http://localhost:{host.port}" and env["LOAM_HTTPS"] == "off"
    assert env["LOAM_BACKUP_DIR"] == str(host.home / "loam-backups")
    # loam backs itself up there: made before its first start, writable for its container's user, not yours on Linux
    assert stat.S_IMODE((host.home / "loam-backups").stat().st_mode) == 0o1777
    assert f"  {host.home / 'loam-backups'}: made, for loam's backups" in result.stdout
    assert "LOAM_TIMEZONE" not in env  # a setting, the first run's in the browser
    assert "agents: none" in result.stdout and "build" not in host.docker_calls()


def test_compose_settings_of_the_shell_dont_reach_loam_and_a_moved_folder_keeps_its_volume(host):
    host.env.update(COMPOSE_PROJECT_NAME="another", LOAM_VERSION="2020.01.0")  # what this shell has for another project
    assert_ok(host.install())
    assert host.volumes() == ["loam_loam_data"] and host.dotenv()["LOAM_VERSION"] == FIRST
    (host.tmp / "state").write_text("stopped\n")
    moved = host.home / "Elsewhere"
    host.loam.rename(moved)
    assert_ok(host.install("--dir", str(moved)), f"loam {FIRST} runs at http://localhost:{host.port}, installed in {moved}")
    assert host.volumes() == ["loam_loam_data"]  # the same data, not a new volume named for the folder


def test_running_it_again_changes_nothing_and_never_rewrites_env(host):
    before_run = host.install("--address", "localhost")
    assert_ok(before_run)
    with (host.loam / ".env").open("a") as env:  # as an install from an earlier version wrote it: kept as it is
        env.write("LOAM_TIMEZONE='Europe/Berlin'\n")
    files = [host.loam / n for n in (".env", *FILES, "runner/Dockerfile")]
    before = {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files}
    (host.tmp / "docker.log").unlink()
    downloads = len(host.downloads())

    again = host.install("--address", "localhost")
    assert_ok(again, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files} == before
    assert len(host.downloads()) == downloads  # nothing fetched
    calls = host.docker_calls()
    assert " pull " not in calls and " up " not in calls, calls
    # A fresh setup link each run, in place of the one before: the way back for someone whose link expired
    first, fresh = (LINK.search(r.stdout)[2] for r in (before_run, again))
    assert first != fresh

    # Backups elsewhere, or https for loam on localhost, are refused, never written. --address moves loam: below
    assert_failed(host.install("--backups", str(host.tmp / "elsewhere")),
                  f"{host.loam}/.env has LOAM_BACKUP_DIR '{host.home}/loam-backups', not '{host.tmp / 'elsewhere'}', and install.sh"
                  " doesn't move an install's backups. Nothing was changed")
    assert_failed(host.install("--https", "internal"), f"--https takes --address with it here: loam is reached at http://localhost:{host.port},"
                                                       " without https of its own. Nothing was changed")
    assert_failed(host.install("--version", NEXT),
                  f"loam {FIRST} is installed in {host.loam}; {host.loam}/update.sh --version {NEXT} moves it to {NEXT}")
    host.publish(NEXT)
    newer = host.install(version=NEXT)  # a newer release's install.sh keeps the version installed, and says how to move
    assert_ok(newer, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert f"This is install.sh of loam {NEXT}; {host.loam}/update.sh --version {NEXT} moves the install to it." in newer.stdout
    assert {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files} == before

    # Stopped, it's started again, and a file that's gone is put back; .env stays as it was
    (host.tmp / "state").write_text("stopped\n")
    (host.loam / "uninstall.sh").unlink()
    result = host.install()
    assert_ok(result, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert "  uninstall.sh: written\n" in result.stdout and "  compose.yml: kept\n" in result.stdout
    assert host.downloads()[-1].endswith(f"/{FIRST}/uninstall.sh") and host.state() == "running"
    assert (host.loam / ".env").read_bytes() == before[host.loam / ".env"][0]


# Moving to loam's own https while a proxy of yours serves it: the way that gets there, whole
REFUSED_BEHIND_A_PROXY = ("loam is behind a reverse proxy of yours (LOAM_TRUSTED_PROXY in {dir}/.env): that proxy serves https, and"
                          " loam's own stays off. Give its address with --proxy; or, for loam's own https: delete"
                          " {dir}/compose.override.yml (your proxy's wiring), run this with --address localhost, then with the"
                          " address you want. Nothing was changed")


def test_running_it_again_with_another_address_moves_loam_there_and_back(host):
    """On a quick install, with no checkout, --address and --https change where loam is reached and how it serves
    https: LOAM_PUBLIC_URL and LOAM_HTTPS in .env, ports 80 and 443 in compose.override.yml, and a restart there."""
    if in_use(80) or in_use(443):
        pytest.skip("ports 80 or 443 are in use on this machine; install.sh would rightly refuse")
    assert_ok(host.install())
    env = (host.loam / ".env").read_text()
    override = host.loam / "compose.override.yml"
    local = f"http://localhost:{host.port}"

    def moves(*args: str, url: str, mode: str) -> subprocess.CompletedProcess:
        calls = len(host.docker_calls())
        result = host.install(*args)
        assert_ok(result, f"loam {FIRST} runs at {url}, installed in {host.loam}")
        assert (host.dotenv()["LOAM_PUBLIC_URL"], host.dotenv()["LOAM_HTTPS"]) == (url, mode)
        assert "docker compose --profile core up -d\n" in host.docker_calls()[calls:]  # restarted on it
        assert stat.S_IMODE((host.loam / ".env").stat().st_mode) == 0o600 and not list(host.loam.glob(".loam-*"))
        return result

    result = moves("--address", "loam.local", url="https://loam.local", mode="internal")
    assert f"loam moves from {local} (https: off) to https://loam.local (https: internal)" in result.stdout
    ours = override.read_text()
    assert 'ports: ["80:80", "443:443"]' in ours and "written by install.sh" in ours
    moves("--address", "Loam.Example.org", url="https://loam.example.org", mode="auto")  # by the first install's rules
    assert override.read_text() == ours  # published already
    moves("--https", "internal", url="https://loam.example.org", mode="internal")  # the mode alone, for the name loam has
    assert_failed(host.install("--address", "loam.local", "--https", "auto"),
                  "loam.local is an address, or a name on your own network, which Let's Encrypt can't check")
    assert host.dotenv()["LOAM_PUBLIC_URL"] == "https://loam.example.org"
    result = moves("--address", "localhost", url=local, mode="off")
    assert "compose.override.yml: removed, as it only published ports 80 and 443" in result.stdout and not override.exists()
    assert (host.loam / ".env").read_text() == env  # back as it was, every other line where it was

    # An override of yours: one without Caddy's ports is refused before anything changes; one with them is kept
    for mine in ("services:\n  loam:\n    labels: [mine]\n", 'services:\n  loam:\n    ports: ["443:443"]\n'):  # 80 too
        override.write_text(mine)
        assert_failed(host.install("--address", "loam.local"), f"{host.loam}/compose.override.yml is yours: add Caddy's ports to it")
        assert (host.loam / ".env").read_text() == env
    override.write_text('services:\n  loam:\n    ports: ["192.168.1.20:80:80", "192.168.1.20:443:443"]\n')
    moves("--address", "loam.local", url="https://loam.local", mode="internal")
    result = moves("--address", "localhost", url=local, mode="off")
    assert "compose.override.yml: yours, kept as it is" in result.stdout and "192.168.1.20" in override.read_text()

    # Behind a reverse proxy of yours, its https is loam's, as scripts/https.sh has it
    with (host.loam / ".env").open("a") as dotenv:
        dotenv.write("LOAM_TRUSTED_PROXY='proxy.web'\n")
    assert_failed(host.install("--address", "loam.local"), REFUSED_BEHIND_A_PROXY.format(dir=host.loam))
    override.unlink()  # the way it names gets there
    moves("--address", "localhost", url=local, mode="off")
    moves("--address", "loam.local", url="https://loam.local", mode="internal")
    assert 'ports: ["80:80", "443:443"]' in override.read_text()


def test_a_move_whose_restart_fails_names_the_command_that_goes_back(host):
    """loam not healthy at its new address: install.sh fails saying the one command that moves it back, which works.
    From https, it names the mode too; and uninstall.sh --delete-data takes only the override install.sh wrote."""
    if in_use(80) or in_use(443):
        pytest.skip("ports 80 or 443 are in use on this machine; install.sh would rightly refuse")
    local = f"http://localhost:{host.port}"
    assert_ok(host.install())
    for move, back, url in ((("--address", "loam.local"), "bash install.sh --address localhost", local),
                            (("--address", "loam.example.org"), "bash install.sh --address loam.local --https internal", "https://loam.local")):
        (host.tmp / "unhealthy-version").write_text(FIRST)  # it starts, and never becomes healthy
        result = host.install(*move)
        assert_failed(result, "loam isn't healthy; its log is above. Run this again once that's fixed: what's written is kept;"
                              f" or go back to {url} with: {back}")
        (host.tmp / "unhealthy-version").unlink()
        assert_ok(host.run(host.release(FIRST) / "install.sh", *back.split()[2:]), f"loam {FIRST} runs at {url}, installed in {host.loam}")
        if url == local:
            assert_ok(host.install("--address", "loam.local"))  # on to the next move, from https

    # uninstall.sh --delete-data: the override install.sh wrote goes with loam's files; one of yours stays
    override = host.loam / "compose.override.yml"
    assert "written by install.sh" in override.read_text()
    assert_ok(host.run(host.loam / "uninstall.sh", "--delete-data", "--yes"))
    assert not host.loam.exists()
    assert_ok(host.install("--address", "loam.local"))
    override.write_text('services:\n  loam:\n    ports: ["80:80", "443:443"] # mine\n')
    assert_ok(host.run(host.loam / "uninstall.sh", "--delete-data", "--yes"), f"loam and its data are deleted; the backups in"
              f" {host.home}/loam-backups stay; {host.loam} stays, with what isn't loam's in it")
    assert [p.name for p in host.loam.iterdir()] == ["compose.override.yml"]



PROXIED = "https://loam.example.org"
TRAEFIK = """services:
  loam:
    labels: ["traefik.enable=true"]
networks:
  default:
    name: edge
    external: true
"""


def uid_domain(host: Host, domain: str) -> None:
    """What loam's first start fixed (loam.instance.settle), as it would have at that address: the fake's loam fixed
    its own (FAKE_PUBLIC_URL's host)."""
    with closing(sqlite3.connect(host.volume / "loam.db")) as c, c:
        c.execute("INSERT OR REPLACE INTO instance (id, uid_domain) VALUES (1, ?)", (domain,))


def test_behind_a_proxy_of_yours_it_writes_the_address_before_the_first_start_and_says_what_the_proxy_sends(host):
    """--proxy: LOAM_PUBLIC_URL, LOAM_HTTPS off and LOAM_TRUSTED_PROXY in .env before loam first starts, the proxy's
    wiring (written first) kept, loam's own port and no 80 and 443; and what the proxy must send loam."""
    host.loam.mkdir()
    override = host.loam / "compose.override.yml"
    override.write_text(TRAEFIK)  # the proxy's network, before the first start
    host.env["FAKE_PUBLIC_URL"] = PROXIED
    result = host.install("--address", PROXIED, "--proxy", "traefik.edge")
    assert_ok(result, f"loam {FIRST} runs at {PROXIED}, installed in {host.loam}")

    env = host.dotenv()
    assert list(env) == ["LOAM_VERSION", "LOAM_TOTP_KEY", "LOAM_PUBLIC_URL", "LOAM_HTTPS", "LOAM_TRUSTED_PROXY",
                         "LOAM_BACKUP_DIR", "COMPOSE_PROJECT_NAME"]
    assert (env["LOAM_PUBLIC_URL"], env["LOAM_HTTPS"], env["LOAM_TRUSTED_PROXY"]) == (PROXIED, "off", "traefik.edge")
    assert override.read_text() == TRAEFIK and not (host.loam / "loam-root.crt").exists()
    calls = host.docker_calls()
    assert calls.index(f" pull {IMAGE}") < calls.index(" up -d")  # .env written before it
    assert f"  Ports {host.port} are free.\n" in result.stdout  # loam's own port only: no 80 and 443
    assert "(https: off, through your proxy traefik.edge)" in result.stdout
    assert [m[0] for m in LINK.findall(result.stdout)] == [PROXIED]
    out = result.stdout[result.stdout.index("10. Your reverse proxy"):]
    assert "loam sees it connect from traefik.edge (LOAM_TRUSTED_PROXY in .env)" in out
    assert "the Host the browser asked for (loam.example.org), X-Forwarded-Proto: https" in out
    assert "Cloudflare in front of your proxy" in out  # and the one command for it
    assert "\n      bash install.sh --address loam.example.org --proxy traefik.edge,cloudflare\n" in out
    assert f"https://github.com/{OWNER_REPO}/blob/{FIRST}/docs/INSTALL.md#behind-your-own-reverse-proxy" in out

    # Again, as it was: nothing changes, and the domain its first start fixed is the address's, so no note
    uid_domain(host, "loam.example.org")
    before = (host.loam / ".env").read_bytes()
    again = host.install("--address", "loam.example.org", "--proxy", "traefik.edge")
    assert_ok(again, f"nothing changed: loam {FIRST} runs at {PROXIED}, installed in {host.loam}")
    assert (host.loam / ".env").read_bytes() == before and "Note:" not in again.stdout
    # The same address without the proxy would be loam's own https, which the proxy's is in the way of
    assert_failed(host.install("--address", "loam.example.org"), REFUSED_BEHIND_A_PROXY.format(dir=host.loam))


def test_moving_to_and_from_a_proxy_of_yours_and_the_uid_domain_a_move_leaves_behind(host):
    """A quick install at localhost moves behind a proxy and back; loam's first start fixed its events' UID domain,
    which install.sh names when it isn't the address's host. A failed move names the way back, the proxy with it."""
    local = f"http://localhost:{host.port}"
    assert_ok(host.install())
    uid_domain(host, "localhost")
    env = (host.loam / ".env").read_text()

    moved = host.install("--address", "loam.example.org", "--proxy", "traefik.edge")
    assert_ok(moved, f"loam {FIRST} runs at {PROXIED}, installed in {host.loam}")
    assert (host.dotenv()["LOAM_PUBLIC_URL"], host.dotenv()["LOAM_HTTPS"], host.dotenv()["LOAM_TRUSTED_PROXY"]) == (PROXIED, "off", "traefik.edge")
    assert ".env: LOAM_PUBLIC_URL is https://loam.example.org, LOAM_HTTPS off and LOAM_TRUSTED_PROXY traefik.edge now" in moved.stdout
    assert not (host.loam / "compose.override.yml").exists()
    assert "Note: the events loam makes in your calendars have UIDs that end in @localhost, fixed at loam's first start" in moved.stdout

    (host.tmp / "unhealthy-version").write_text(FIRST)
    failed = host.install("--address", "localhost")
    assert_failed(failed, f"loam isn't healthy; its log is above. Run this again once that's fixed: what's written is kept;"
                          f" or go back to {PROXIED} with: bash install.sh --address loam.example.org --proxy traefik.edge")
    assert host.dotenv()["LOAM_TRUSTED_PROXY"] == ""  # localhost: loam believes no proxy's headers
    (host.tmp / "unhealthy-version").unlink()
    assert_ok(host.install("--address", "loam.example.org", "--proxy", "traefik.edge"))
    assert host.dotenv()["LOAM_TRUSTED_PROXY"] == "traefik.edge"

    # Cloudflare in front of the proxy (#36): the same proxy with ,cloudflare, which step 9 says what it means
    cloudflare = host.install("--address", "loam.example.org", "--proxy", "traefik.edge,cloudflare")
    assert_ok(cloudflare, f"loam {FIRST} runs at {PROXIED}, installed in {host.loam}")
    assert host.dotenv()["LOAM_TRUSTED_PROXY"] == "traefik.edge,cloudflare"
    out = cloudflare.stdout[cloudflare.stdout.index("10. Your reverse proxy"):]
    assert "loam sees it connect from traefik.edge (LOAM_TRUSTED_PROXY in .env)" in out
    assert "Cloudflare sits in front of your proxy (,cloudflare): loam counts the visitor's address Cloudflare sends" in out

    back = host.install("--address", "localhost")
    assert_ok(back, f"loam {FIRST} runs at {local}, installed in {host.loam}")
    assert "Note:" not in back.stdout  # localhost again, as at its first start
    assert (host.loam / ".env").read_text() == env + "LOAM_TRUSTED_PROXY=''\n"  # every other line as it was


CLAUDE_TOKEN = "sk-ant-oat01-test-only-not-a-real-token-0123456789"  # as `claude setup-token` prints one


def unseen(reply: bytes) -> Callable[[re.Match], bytes]:
    """A reply typed at a hidden prompt (read -s) a moment after it shows, once the terminal stopped echoing: bash prints
    the prompt first, and a person pastes later than a test would."""
    return lambda m: (time.sleep(0.5), reply)[1]


def test_agents_without_a_terminal_say_how_to_connect_their_subscription_later(host, orchestrated):
    """A piped install (no terminal) never waits at the question: it says which command asks it, and goes on."""
    result = host.install("--agents", "claude-code", "--dir", str(host.home / "agents"))
    assert_ok(result, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.home / 'agents'}")
    assert ("  No terminal to ask in, so no subscription is connected now. In a terminal, bash install.sh --agents claude-code"
            f" --dir {host.home / 'agents'} asks for it.") in result.stdout
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in (host.home / "agents" / ".env").read_text() and "openai-login" not in host.docker_calls()
    assert "subscription" not in host.install("--dir", str(host.home / "agents")).stdout  # asked for with agents only


def test_agents_connect_a_claude_subscription_in_a_terminal_and_the_token_is_never_seen(host, orchestrated):
    """install.sh --agents asks Claude or ChatGPT; Claude: the token `claude setup-token` printed, typed unseen,
    goes into .env as CLAUDE_CODE_OAUTH_TOKEN, as scripts/claude-token.sh stores it in a checkout, and loam restarts
    with it. Never shown, never in docker's arguments. Again: it reconnects, with the token it's given."""
    install = str(host.release(FIRST) / "install.sh")
    args = ("--address", "localhost", "--backups", str(host.tmp / "backups"), "--agents", "claude-code")
    asked = rb"Which subscription do your agents run on: claude, chatgpt, or none for now\? \[none\]: "
    pasted = rb"Paste the token \(it isn't shown\): "
    code, out = in_terminal(host, install, "", (asked, lambda m: b"Claude\n"), (pasted, unseen(b"sk-ant-api03-an-api-key\n")), args=args)
    assert code == 1 and "FAILED: that isn't a token from claude setup-token (sk-ant-oat01-…); nothing was stored. loam runs:" \
        " bash install.sh --agents claude-code asks again" in out, out
    assert "On a computer with Claude Code, run: claude setup-token" in out and "an-api-key" not in out
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in (host.loam / ".env").read_text() and host.state() == "running"

    calls = len(host.docker_calls())
    code, out = in_terminal(host, install, "", (asked, lambda m: b"claude\n"), (pasted, unseen(CLAUDE_TOKEN.encode() + b"\n")), args=args)
    assert code == 0 and f"OK: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}" in out, out
    assert host.dotenv()["CLAUDE_CODE_OAUTH_TOKEN"] == CLAUDE_TOKEN and stat.S_IMODE((host.loam / ".env").stat().st_mode) == 0o600
    assert ".env holds it as CLAUDE_CODE_OAUTH_TOKEN; loam restarts to read it" in out and "Healthy after" in out
    after = host.docker_calls()[calls:]
    assert after.rindex("--profile orchestrator up -d\n") > after.index("loam.orchestrator --check")  # loam, with it
    assert CLAUDE_TOKEN not in out and CLAUDE_TOKEN not in host.docker_calls()  # never on the terminal, never an argument
    assert not list(host.loam.glob(".loam-*"))

    again = CLAUDE_TOKEN.replace("0123", "4567")
    code, out = in_terminal(host, install, "", (asked, lambda m: b"claude\n"), (pasted, unseen(again.encode() + b"\n")), args=args[-2:])
    assert code == 0 and host.dotenv()["CLAUDE_CODE_OAUTH_TOKEN"] == again and again not in out + host.docker_calls(), out
    assert f"OK: loam {FIRST} runs at" in out and "nothing changed" not in out  # reconnected

    code, out = in_terminal(host, install, "", (asked, lambda m: b"\n"), args=args[-2:])
    assert code == 0 and "None connected now: bash install.sh --agents claude-code asks again." in out, out
    assert host.dotenv()["CLAUDE_CODE_OAUTH_TOKEN"] == again and "Paste the token" not in out
    # An answer that's none of them fails, saying the command; never the answer itself, which may be the token pasted
    # one question early, at the one that shows what's typed: what the script prints (here apart from the terminal's
    # echo of what's typed) never holds it, nor does docker's log
    for typed in ("gemini", CLAUDE_TOKEN):
        out, err = typed_ahead(host, install, typed, *args[-2:])
        assert "FAILED: answer claude, chatgpt or none. loam runs: bash install.sh --agents claude-code asks again" in err, out + err
        assert typed not in out + err + host.docker_calls()


def typed_ahead(host: Host, script: str, typed: str, *args: str) -> tuple[str, str]:
    """`script` with a terminal for its input only, `typed` and Enter typed ahead: what it prints to stdout and stderr,
    pipes here, apart from the terminal's own echo of what's typed."""
    fd, terminal = pty.openpty()
    try:
        with subprocess.Popen(["bash", script, *args], env=host.env, cwd=host.tmp, stdin=terminal, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, start_new_session=True) as proc:
            os.close(terminal)
            os.write(fd, typed.encode() + b"\n")
            return proc.communicate(timeout=120)
    finally:
        os.close(fd)


def test_agents_connect_a_chatgpt_subscription_in_a_terminal_with_loams_own_sign_in(host, orchestrated):
    """ChatGPT: loam signs in itself, `loam openai-login` in its container, as scripts/openai-login.sh runs it in a
    checkout: an address and a code for any browser. Here a stand-in for that command (OpenAI is out of reach)."""
    held = host.tmp / "chatgpt-login"
    shim = host.tmp / "bin" / "loam"
    shim.write_text(f"""#!/usr/bin/env bash
if [ "${{1:-}} ${{2:-}}" = "openai-login --check" ]; then [ -e "{held}" ] && echo "loam holds a ChatGPT login."; exit; fi
if [ "${{1:-}}" = openai-login ]; then
  [ -t 0 ] || {{ echo "loam: no terminal" >&2; exit 1; }}
  echo "Open https://auth.openai.com/codex/device in a browser, sign in to ChatGPT and enter the code ABCD-1234"
  touch "{held}"; echo "Signed in. loam keeps the login, encrypted, and refreshes it itself."; exit
fi
exec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"
""")
    shim.chmod(0o755)
    install = str(host.release(FIRST) / "install.sh")
    asked = rb"Which subscription do your agents run on: claude, chatgpt, or none for now\? \[none\]: "
    code, out = in_terminal(host, install, "", (asked, lambda m: b"ChatGPT\n"),
                            args=("--address", "localhost", "--backups", str(host.tmp / "backups"), "--agents", "opencode"))
    assert code == 0 and f"OK: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}" in out, out
    assert "enter the code ABCD-1234" in out and "loam holds your ChatGPT login, renews it itself" in out and held.exists()
    calls = host.docker_calls()
    assert calls.index("docker exec -it loam loam openai-login\n") < calls.index("docker exec loam loam openai-login --check\n")
    assert "Paste the token" not in out and "CLAUDE_CODE_OAUTH_TOKEN" not in host.dotenv()

    held.unlink()  # the sign-in cut short: it fails, saying the command that asks again
    shim.write_text(shim.read_text().replace('touch "', 'exit 1; touch "'))
    code, out = in_terminal(host, install, "", (asked, lambda m: b"chatgpt\n"), args=("--agents", "opencode"))
    assert code == 1 and "FAILED: the ChatGPT sign-in didn't complete (the reason is above); nothing was replaced. loam runs:" \
        " bash install.sh --agents opencode asks again" in out, out


def test_with_internal_it_exports_loams_root_for_your_devices_on_every_run(host):
    """With no checkout, install.sh exports internal's root as scripts/https-trust.sh does in a checkout: to
    loam-root.crt in loam's folder, with its SHA-256 fingerprint, where the guide says how each device trusts it, and
    what trusting it means, after the setup link it's for. Again on each run in that mode, as a new volume has a new
    root; never with another mode. uninstall.sh --delete-data deletes it with loam's files."""
    if in_use(80) or in_use(443):
        pytest.skip("ports 80 or 443 are in use on this machine; install.sh would rightly refuse")
    pem = caddy_root().public_bytes(serialization.Encoding.PEM)
    exported = host.loam / "loam-root.crt"
    result = host.install("--address", "loam.local")
    assert_ok(result, f"loam {FIRST} runs at https://loam.local, installed in {host.loam}")
    assert exported.read_bytes() == pem
    out = result.stdout
    assert (f'  {exported}: "Caddy Local Authority - 2026 ECC Root"\n'
            f"  SHA-256 {caddy_root().fingerprint(hashes.SHA256()).hex(':').upper()}\n") in out
    guide = f"https://github.com/{OWNER_REPO}/blob/{FIRST}/docs/INSTALL.md#trust-loams-certificate-authority"
    assert f"for an iPhone or iPad, Android\n  or a Mac: {guide}\n" in out
    assert "\n### Trust loam's certificate authority\n" in (ROOT / "docs" / "INSTALL.md").read_text()  # the anchor's heading
    assert "What you trust: this root may sign a certificate for any site, not only loam's." in out  # beside it, as in the guide
    assert out.index("Your setup link") < out.index("10. loam's certificate authority, for your devices") < out.index(str(exported))
    assert "docker exec loam cat /data/caddy/pki/authorities/local/root.crt\n" in host.docker_calls()

    exported.write_text("an older volume's root\n")
    again = host.install()
    assert_ok(again, f"nothing changed: loam {FIRST} runs at https://loam.local, installed in {host.loam}")
    assert exported.read_bytes() == pem and "SHA-256 " in again.stdout

    calls = len(host.docker_calls())
    off = host.install("--address", "localhost")
    assert_ok(off)
    assert "certificate authority" not in off.stdout and "root.crt" not in host.docker_calls()[calls:]
    assert_ok(host.run(host.loam / "uninstall.sh", "--delete-data", "--yes"))
    assert not host.loam.exists()


@pytest.mark.parametrize("found", ["missing", "empty", "cut-short"])
def test_with_internal_it_waits_30_s_at_most_for_loams_root(host, orchestrated, found):
    """Caddy makes the root as loam starts. Until one is there whole (not missing, not empty, not cut short while
    Caddy writes it), install.sh asks again every 2 s, for 30 s, then says to run it again, and loam and the steps after
    it (the orchestrator's) run on; one that turns up meanwhile is exported. (sleep here only counts.)"""
    if in_use(80) or in_use(443):
        pytest.skip("ports 80 or 443 are in use on this machine; install.sh would rightly refuse")
    made = host.volume / CADDY_ROOT
    pem = made.read_bytes()
    if found == "missing":
        made.unlink()
    else:
        made.write_bytes(b"" if found == "empty" else pem[:len(pem) // 2])
    slept = host.tmp / "slept"
    sleep = host.tmp / "bin" / "sleep"
    sleep.write_text(f'#!/bin/sh\necho "$1" >>"{slept}"\n')
    sleep.chmod(0o755)
    result = host.install("--address", "loam.local", "--agents", "claude-code")
    assert_ok(result, f"loam {FIRST} runs at https://loam.local, installed in {host.loam}")
    waits = lambda: [s for s in slept.read_text().split() if s != "0.2"]  # bounded's, watching cosign, apart
    assert waits() == ["2"] * 15 + ["3"]  # and the orchestrator's 3 s, after it
    assert ("  loam's certificate authority has no root it can read yet, after 30s: Caddy makes it as it starts (docker"
            " logs loam says why it didn't). Run this again in a minute to export it.") in result.stdout
    assert not list(host.loam.glob("*.crt")) and not list(host.loam.glob(".loam-*")) and host.state() == "running"
    assert "11. The orchestrator" in result.stdout and (host.tmp / "orchestrator").read_text() == "running\n"  # on after it

    slept.unlink()
    sleep.write_text(f'#!/bin/sh\necho "$1" >>"{slept}"\nprintf "%s" "{pem.decode()}" >"{made}"\n')  # Caddy's, meanwhile
    result = host.install()
    assert_ok(result)
    assert waits() == ["2", "3"] and (host.loam / "loam-root.crt").read_bytes() == pem


def test_agents_build_the_runner_here_and_need_docker_engine_26(host, orchestrated):
    host.env["FAKE_DOCKER_VERSION"] = "25.0.5"
    assert_failed(host.install("--agents", "opencode,claude-code"),
                  "agents need Docker Engine 26 or later, and this is 25.0.5: an older one lets an agent's container resolve outside names")
    assert not host.loam.exists()  # nothing written

    host.env["FAKE_DOCKER_VERSION"] = "26.1.0"
    result = host.install("--agents", "opencode,claude-code")
    assert_ok(result)
    calls = host.docker_calls()
    assert "docker build --build-arg RUNTIMES=claude-code opencode -t loam-agent-runner:local runner\n" in calls
    assert "docker compose --profile core --profile runners up -d\n" in calls
    assert (host.tmp / "runner-runtimes-told").read_text() == "claude-code opencode"  # loam is told what the runner has
    assert "Agents: the runner has claude-code, opencode, and the orchestrator starts their runs." in result.stdout

    # Agents later: a run with --agents on an install without them builds the runner, and adds the orchestrator's token
    # to .env, and nothing else
    (host.tmp / "runner-runtimes").unlink()
    (host.tmp / "orchestrator").unlink()
    without = host.install("--address", "localhost")
    assert_ok(without)
    assert "Agents: none." in without.stdout and "orchestrator" not in without.stdout
    env = host.dotenv()
    env.pop("LOAM_ORCHESTRATOR_TOKEN")
    (host.loam / ".env").write_text("".join(f"{k}='{v}'\n" for k, v in env.items()))
    result = host.install("--agents", "claude-code")
    assert_ok(result, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert (host.tmp / "runner-runtimes").read_text() == "claude-code"
    assert list(host.dotenv()) == [*env, "LOAM_ORCHESTRATOR_TOKEN"] and host.dotenv().items() >= env.items()
    assert_failed(host.install("--agents", "none"), "agents are set up here (the runner has claude-code); install.sh doesn't remove them")


def test_agents_start_the_orchestrator_with_a_token_loam_issues_once(host, orchestrated):
    """A quick install with agents ends with the orchestrator running and answering, so Settings → Setup's Agents
    item reads set up there. Its token is loam's, in .env, which a run again keeps; loam never gets the Docker socket."""
    assert not agents_here(host, orchestrated)
    result = host.install("--agents", "claude-code")
    assert_ok(result, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    token = host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"]
    assert re.fullmatch(r"loamorch_[A-Za-z0-9]{32}", token) and orchestrator_tokens(host) == 1
    assert stat.S_IMODE((host.loam / ".env").stat().st_mode) == 0o600
    assert "loam issued the orchestrator's token, into .env." in result.stdout
    assert "loam /api/v1/runs/due → 200; socket proxy /_ping → 200, /images/json → 403" in result.stdout
    calls = host.docker_calls()
    # The setup link first: the orchestrator's step comes after it, so a failure there never hides it
    assert calls.index("docker compose --profile core --profile runners up -d\n") < calls.index("setup-link") \
        < calls.index("docker exec loam loam orchestrator-token\n") \
        < calls.index("docker compose --profile core --profile runners --profile orchestrator up -d orchestrator\n") \
        < calls.index("docker exec loam-orchestrator python -m loam.orchestrator --check\n")
    assert token not in calls + result.stdout + result.stderr  # compose reads it from .env: never an argument, never shown
    assert (host.tmp / "orchestrator").read_text() == "running\n" and agents_here(host, orchestrated)
    loam = yaml.safe_load((host.loam / "compose.yml").read_text())["services"]["loam"]
    assert "docker.sock" not in str(loam) and "docker" not in loam["networks"]  # loam never gets Docker access (ADR 0004)

    # Again: the token is kept, none is issued, and the orchestrator runs on; compose recreates it only if that changed
    again = host.install()
    assert_ok(again, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"] == token and orchestrator_tokens(host) == 1
    assert "issued" not in again.stdout and "loam /api/v1/runs/due → 200" in again.stdout

    # Down (a restart of this computer, say): started again, with the same token
    (host.tmp / "orchestrator").unlink()
    back = host.install()
    assert_ok(back, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"] == token and (host.tmp / "orchestrator").exists()

    # Revoked in Settings → Agents, which stops every run: a run again (for a setup link, say) leaves it so, and says
    # what switches them on again, which replaces it
    with closing(sqlite3.connect(host.volume / "loam.db")) as c, c:
        c.execute("DELETE FROM orchestrator_token")
    off = host.install()
    assert_ok(off, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert ("loam refuses the orchestrator's token in .env: it was revoked in Settings → Agents → Orchestrator, so no agent"
            " run starts. install.sh --agents claude-code issues a new one.") in off.stdout
    assert host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"] == token and orchestrator_tokens(host) == 0
    revoked = host.install("--agents", "claude-code")
    assert_ok(revoked, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert "loam refuses the orchestrator's token in .env (revoked in Settings → Agents → Orchestrator): a new one replaces it." in revoked.stdout
    new = host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"]
    assert new != token and orchestrator_tokens(host) == 1 and (host.tmp / "orchestrator-token").read_text() == new
    assert new not in host.docker_calls() + revoked.stdout + revoked.stderr

    # Not an orchestrator token at all (edited by hand, say): --agents replaces it too
    env = (host.loam / ".env").read_text()
    (host.loam / ".env").write_text(env.replace(new, "not-a-token"))
    assert_ok(host.install("--agents", "claude-code"))
    new = host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"]
    assert re.fullmatch(r"loamorch_[A-Za-z0-9]{32}", new) and orchestrator_tokens(host) == 2  # the one .env lost stays listed in Settings → Agents

    # The socket proxy down: it says so, and that loam runs, after the setup link, which a failure there never hides
    host.env["FAKE_SOCKET_PROXY"] = f"http://127.0.0.1:{free_port()}"
    down = host.install()
    assert_failed(down, "the orchestrator doesn't reach loam and the socket proxy as it must: loam /api/v1/runs/due → 200;"
                        " socket proxy /_ping → unreachable (ConnectError)")
    assert len(LINK.findall(down.stdout)) == 1 and down.stdout.index("Your setup link") < down.stdout.index("11. The orchestrator")
    assert host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"] == new  # a token loam takes is never replaced

    # uninstall.sh stops it with the rest
    assert_ok(host.run(host.loam / "uninstall.sh"))
    assert not (host.tmp / "orchestrator").exists()


@pytest.mark.parametrize("args, env, reason", [
    (["--timezone", "Europe/Berlin"], {}, "unknown argument: --timezone"),  # a setting now, never in .env
    (["--address", "http://loam.example.org:80/x"], {}, "'http://loam.example.org:80/x' isn't localhost, a name or an address"),
    (["--address", "loam.local", "--https", "auto"], {}, "loam.local is an address, or a name on your own network, which Let's Encrypt can't check"),
    (["--address", "loam.example.org", "--https", "off"], {}, "--https takes internal or auto, not 'off'"),
    (["--https", "internal"], {}, "--https is for a name or an address: loam on localhost is plain http"),
    (["--proxy", "traefik.edge"], {}, "--proxy goes with --address, the name your proxy serves loam at"),
    (["--address", "loam.example.org", "--proxy", "traefik.edge", "--https", "internal"], {}, "--proxy: your proxy serves https"),
    (["--address", "localhost", "--proxy", "traefik.edge"], {}, "--proxy is for the name your proxy serves loam at, not localhost"),
    (["--address", "loam.example.org", "--proxy", "traefik.edge'"], {}, "--proxy takes where your proxy connects to loam from"),
    (["--address", "loam.example.org", "--proxy", "traefik.edge,caddy"], {}, "--proxy takes where your proxy connects to loam from"),
    (["--address", "loam.example.org", "--proxy", "cloudflare"], {}, "--proxy takes where your proxy connects to loam from"),
    (["--agents", "gemini"], {}, "--agents: 'gemini' is no runtime; the runtimes are claude-code, codex, opencode"),
    (["--version", "2026.13.0"], {}, "'2026.13.0' isn't a release of loam"),
    (["--version", "2026.12.0"], {}, "couldn't download loam 2026.12.0's signed sums"),  # not published at all
    (["--dir", "/"], {}, "--dir: loam's files go into a folder of their own, not /. Nothing was changed"),
    (["--dir", "~"], {}, "--dir: loam's files go into a folder of their own, not {home}. Nothing was changed"),
    (["--dir", "{home}//"], {}, "--dir: loam's files go into a folder of their own, not {home}. Nothing was changed"),
    (["--dir", "{home}/my loam"], {}, "--dir: the folder's name, my loam, names loam's Docker project"),
    ([], {"FAKE_COMPOSE_VERSION": "2.23.3"}, "Docker Compose is 2.23.3; loam needs 2.24 or later"),
    ([], {"PULL_FAILS": "1"}, f"couldn't pull {pinned(FIRST)} (error above). Nothing was changed"),
])
def test_install_stops_before_writing_anything_at_an_answer_or_a_host_it_cant_use(host, args, env, reason):
    if env.pop("PULL_FAILS", None):
        (host.tmp / "pull-fails").touch()
    host.env.update(env)
    before = sorted(p.name for p in host.home.iterdir())
    assert_failed(host.install(*(a.format(home=host.home) for a in args)), reason.format(home=host.home))
    assert sorted(p.name for p in host.home.iterdir()) == before and host.state() == "missing"


def test_a_new_install_stops_at_a_container_or_a_data_volume_an_earlier_install_left(host):
    (host.tmp / "state").write_text("running\n")
    assert_failed(host.install(), "there's a container called loam already: another loam on this computer")
    assert not host.loam.exists() and " up " not in host.docker_calls()

    (host.tmp / "state").write_text("missing\n")
    assert_ok(host.install())
    assert_ok(host.run(host.loam / "uninstall.sh"))  # the containers go, the data stays
    shutil.rmtree(host.loam)  # and with this folder, the .env that data needs
    assert_failed(host.install(), "the Docker volume loam_loam_data holds loam's data from an earlier install here, which needs that"
                                  " install's .env (its LOAM_TOTP_KEY)")
    assert not host.loam.exists() and host.volumes() == ["loam_loam_data"]


def test_a_new_install_writes_only_into_a_folder_of_its_own(host):
    host.loam.mkdir()
    for name in ("notes.txt", ".env.bak"):  # a copy of an .env is no temporary file of loam's
        (host.loam / name).write_text("mine")
        assert_failed(host.install(), f"{host.loam} holds {name}, which isn't loam's: install into a folder of its own (--dir)")
        (host.loam / name).unlink()
    (host.loam / "compose.yml").write_text("services:\n  web:\n    image: nginx\n")
    assert_failed(host.install(), f"{host.loam}/compose.yml isn't loam's: install into a folder of its own (--dir)")
    assert [p.name for p in host.loam.iterdir()] == ["compose.yml"] and "nginx" in (host.loam / "compose.yml").read_text()
    for name in FILES:  # an earlier run's, cut short
        shutil.copy(host.release(FIRST) / name, host.loam / name)
    for name in (".loam-env.abc123", "update.log", ".loam-failed"):
        (host.loam / name).write_text("")
    (host.loam / ".loam-lock").mkdir()
    assert_ok(host.install())


def test_an_env_that_appears_while_install_runs_is_never_replaced(host):
    # Between the checks and the write: the pull's hook makes one, as another run of install.sh could
    (host.tmp / "on-pull").write_text('mkdir -p "$HOME/loam" && printf "theirs" >"$HOME/loam/.env"\n')
    assert_failed(host.install(), f"{host.loam}/.env appeared while this ran; it's kept as it is, and loam wasn't started")
    assert (host.loam / ".env").read_text() == "theirs" and " up " not in host.docker_calls()
    assert not list(host.loam.glob(".loam-env.*"))


def test_install_says_so_when_the_folder_s_file_system_has_no_hard_links(host):
    ln = host.tmp / "bin" / "ln"
    ln.write_text("#!/bin/sh\necho 'ln: Operation not permitted' >&2\nexit 1\n")
    ln.chmod(0o755)
    assert_failed(host.install(), f"{host.loam}'s file system has no hard links, which install.sh writes .env with")
    assert not (host.loam / ".env").exists() and " up " not in host.docker_calls()


def test_install_refuses_a_port_in_use(host):
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", host.port))
        s.listen()
        assert_failed(host.install(), f"port {host.port} on this computer is in use by another program")
    assert not host.loam.exists()


@pytest.mark.parametrize("break_it, reason", [
    ("sigstore-down", "loam {v}'s SHA256SUMS isn't signed by github.com/example/loam's release workflow at {v}, or the"
                      " signature couldn't be checked (error above; Sigstore out of reach?)"),
    ("cosign-pull-fails", "couldn't pull cosign (ghcr.io/sigstore/cosign/cosign:"),
    ("another-tag", "loam {v}'s SHA256SUMS isn't signed by github.com/example/loam's release workflow at {v}"),
    ("another-repository", "loam {v}'s SHA256SUMS isn't signed by github.com/example/loam's release workflow at {v}"),
    ("changed", "compose.yml isn't the one loam's signed SHA256SUMS lists: a download cut short, or a file changed since the release"),
    ("unsigned", "couldn't download loam {v}'s signed sums (SHA256SUMS and SHA256SUMS.sigstore.json)"),
    ("unpinned", "loam {v}'s compose.yml doesn't pin loam's image by its digest"),
])
def test_install_uses_nothing_of_a_release_it_cant_verify(host, break_it, reason):
    """Fail closed: a signature that's wrong, or one that can't be checked at all, stops install.sh before it writes
    anything or pulls an image; never a warning and on."""
    v = FIRST
    folder = host.release(v)
    match break_it:
        case "sigstore-down" | "cosign-pull-fails":
            (host.tmp / break_it).touch()
        case "another-tag":  # a real signature of this workflow, of another release's sums
            host.sign(v, identity=signer(NEXT))
        case "another-repository":  # a fork's release workflow, signing these very sums
            host.sign(v, identity=signer(v, repo="someone/loam"))
        case "changed":  # after it was signed
            (folder / "compose.yml").write_text((folder / "compose.yml").read_text() + "# changed\n")
        case "unsigned":  # as 2026.12.0, the first release
            (folder / "SHA256SUMS.sigstore.json").unlink()
        case "unpinned":  # signed, but naming its image by tag only, as 2026.12.0's compose.yml does
            text = (folder / "compose.yml").read_text().replace(f"@{digest(v)}", "")
            (folder / "compose.yml").write_text(text)
            host.sign(v)
    result = host.install()
    assert_failed(result, reason.format(v=v))
    assert not host.loam.exists() and f" pull {IMAGE}" not in host.docker_calls() and host.state() == "missing"
    assert not any((host.tmp / "cosign").glob("*")) and "Nothing was changed" in result.stderr


def test_from_a_checkout_it_needs_the_repository_and_installs_its_newest_release(host):
    assert_failed(host.run(INSTALL / "install.sh"), "which GitHub repository does loam come from? Name it with --repo OWNER/NAME")
    host.publish(NEXT)
    assert_ok(host.run(INSTALL / "install.sh", "--repo", OWNER_REPO), f"loam {NEXT} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert host.downloads()[0] == f"https://github.com/{OWNER_REPO}/releases/latest"
    assert host.dotenv()["LOAM_VERSION"] == NEXT


# --- install.sh and uninstall.sh: the watcher for one-click updates (ADR 0070) ------------------------------------------

MARK = "# loam: one-click updates, from install.sh"
SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"  # after docker's folder, on the watcher's PATH
YOURS = "MAILTO=me@example.org\n# the nightly report, 10% of it\n0 3 * * * /usr/local/bin/report --share 10\\%\n"


def crontab(host: Host) -> str | None:
    """The user's crontab as tests/fake_cron/crontab keeps it; None while there's none."""
    file = host.tmp / "crontab"
    return file.read_text() if file.exists() else None


def cron_runs(host: Host, line: str) -> subprocess.CompletedProcess:
    """What cron does with a line of the crontab: its command after the five times, a \\% in it a %, run by sh with
    cron's own bare environment, but for the stand-ins' (FAKE_…), which the real programs don't need."""
    command = line.split(" ", 5)[5].replace("\\%", "%")
    env = {k: v for k, v in host.env.items() if k.startswith("FAKE_")} | {"PATH": "/usr/bin:/bin", "SHELL": "/bin/sh"}
    return subprocess.run(["/bin/sh", "-c", command], env=env, cwd="/", capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("before", [None, "", YOURS], ids=["no-crontab", "empty", "with-your-lines"])
def test_on_linux_one_line_in_your_crontab_runs_update_request_every_5_minutes(host, before):
    """Your crontab's lines stay as they are; the watcher's is added once, replaced when what it runs with changes,
    never doubled. Run as cron runs it, it reaches loam through docker's folder on its PATH, and says nothing."""
    if before is not None:
        (host.tmp / "crontab").write_text(before)
    folder = host.tmp / "a b%c" / "loam"  # a space for sh, a % for cron
    host.env["FAKE_DOCKER_CONTEXT"] = "orbstack"
    result = host.install("--dir", str(folder))
    assert_ok(result)
    assert (f"One-click updates: on. A line in your crontab runs {folder}/update.sh --request every 5 minutes, which updates\n"
            f"  loam only after a click on Update in Settings → About, and writes {folder}/update.log.") in result.stdout
    quoted = str(folder).replace(" ", "\\ ").replace("%", "\\%")
    line = (f"*/5 * * * * PATH={ROOT / 'tests' / 'fake_bin'}:{SYSTEM_PATH} DOCKER_CONTEXT=orbstack HOME={host.home}"
            f" /bin/bash {quoted}/update.sh --request >/dev/null 2>&1 {MARK}")
    assert crontab(host) == (before or "") + line + "\n"

    calls = host.docker_calls()
    ran = cron_runs(host, line)
    assert ran.returncode == 0 and ran.stdout == ran.stderr == "", ran
    assert host.docker_calls()[len(calls):].count("docker exec loam loam update-take\n") == 1  # no click waits: no more

    again = host.install("--dir", str(folder))  # the same: nothing changed, the crontab not written again
    assert_ok(again, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {folder}")
    assert crontab(host) == (before or "") + line + "\n" and (host.tmp / "crontab.log").read_text().count("crontab -\n") == 1

    host.env["DOCKER_HOST"] = "ssh://me@nas.local"  # a Docker host wins over the context, as it does for docker
    assert_ok(host.install("--dir", str(folder)), f"loam {FIRST} runs at http://localhost:{host.port}, installed in {folder}")
    assert crontab(host) == (before or "") + line.replace("DOCKER_CONTEXT=orbstack", "DOCKER_HOST=ssh://me@nas.local") + "\n"


def test_install_leaves_one_click_updates_off_without_cron_or_a_crontab_it_can_read(host):
    """No crontab command (a minimal Debian): the install goes on, says why and what to do. A crontab -l that fails for
    another reason than none being there: the crontab is never written, as it could be lost."""
    path = host.tmp / "path"  # the test's PATH without crontab: its programs, linked into one folder
    path.mkdir()
    for folder in os.environ["PATH"].split(os.pathsep):
        for program in Path(folder).glob("*") if Path(folder).is_dir() else []:
            if program.name != "crontab" and not (path / program.name).exists() and os.access(program, os.X_OK):
                (path / program.name).symlink_to(program)
    cron = host.env["PATH"]
    host.env["PATH"] = os.pathsep.join([str(host.tmp / "bin"), str(ROOT / "tests" / "fake_bin"), str(path)])
    result = host.install()
    assert_ok(result, f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert ("  One-click updates stay off, and Settings → About shows the command to update with instead: this computer has"
            " no cron, which would run update.sh every 5 minutes. Install it (on Debian or Ubuntu: sudo apt install cron),"
            " then run this again.\n") in result.stdout
    assert LINK.search(result.stdout)

    host.env["PATH"] = cron
    (host.tmp / "crontab").write_text(YOURS)
    (host.tmp / "crontab-denied").touch()
    result = host.install()
    assert_ok(result, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert ("instead: crontab -l failed, so your crontab is left as it is: You (" in result.stdout
            and crontab(host) == YOURS and "crontab -\n" not in (host.tmp / "crontab.log").read_text())


def test_on_wsl_there_is_no_watcher_and_about_keeps_the_command(host):
    host.env["FAKE_UNAME"] = "Linux 5.15.153.1-microsoft-standard-WSL2"
    result = host.install()
    assert_ok(result)
    assert "  One-click updates: not on WSL; Settings → About shows the command to update with.\n" in result.stdout
    assert not (host.tmp / "crontab.log").exists() and not (host.tmp / "launchctl.log").exists()


def test_on_macos_a_launchagent_runs_update_request_every_5_minutes(host):
    """A plist in ~/Library/LaunchAgents (mode 644 whatever the umask: launchd refuses one others can write), loaded in
    your login's domain; the same one, loaded, is left as it is. Over ssh with nobody logged in at the Mac's screen, it
    can't be loaded: the install goes on and says so."""
    host.env.update(FAKE_UNAME="Darwin 24.1.0", FAKE_DOCKER_CONTEXT="orbstack")
    folder = host.tmp / "R&D <x>" / "loam"  # XML's & and <
    result = subprocess.run(["bash", "-c", 'umask 002 && exec bash "$0" "$@"', str(host.release(FIRST) / "install.sh"),
                             "--dir", str(folder)], env=host.env, cwd=host.tmp, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=120)
    assert_ok(result)
    agent = host.home / "Library" / "LaunchAgents" / "loam.update.plist"
    assert (f"  One-click updates: on. A LaunchAgent ({agent}) runs {folder}/update.sh --request every 5 minutes, which\n"
            f"  updates loam only after a click on Update in Settings → About, and writes {folder}/update.log.\n") in result.stdout
    assert plistlib.loads(agent.read_bytes()) == {
        "Label": "loam.update", "ProgramArguments": ["/bin/bash", f"{folder}/update.sh", "--request"],
        "EnvironmentVariables": {"PATH": f"{ROOT / 'tests' / 'fake_bin'}:{SYSTEM_PATH}", "DOCKER_CONTEXT": "orbstack",
                                 "HOME": str(host.home)},
        "StartInterval": 300, "RunAtLoad": False, "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"}
    assert stat.S_IMODE(agent.stat().st_mode) == 0o644 and [p.name for p in agent.parent.iterdir()] == [agent.name]
    service = f"gui/{os.getuid()}/loam.update"
    assert (host.tmp / "launchctl.log").read_text() == (f"launchctl print {service}\nlaunchctl bootout {service}\n"
                                                        f"launchctl bootstrap gui/{os.getuid()} {agent}\n")
    assert (host.tmp / "launchd").read_text() == service + "\n" and not (host.tmp / "crontab.log").exists()

    plist = agent.read_bytes()
    again = host.install("--dir", str(folder))
    assert_ok(again, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {folder}")
    assert agent.read_bytes() == plist and (host.tmp / "launchctl.log").read_text().count("bootstrap") == 1

    (host.tmp / "launchd").write_text("")  # logged out
    (host.tmp / "no-gui").touch()
    result = host.install("--dir", str(folder))
    assert_ok(result, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {folder}")
    assert (f"instead: launchctl couldn't load {agent} (error above). Over ssh, with nobody logged in at the Mac's screen,"
            " it can't: it loads at your next login there, or run this again in a terminal on the Mac. Or bash is switched"
            " off under System Settings → General → Login Items, Allow in the Background: switch it on, then run this"
            " again.\n") in result.stdout
    assert "Bootstrap failed: 125" in result.stderr and agent.read_bytes() == plist


def test_on_macos_the_launchagent_loaded_stays_while_an_update_runs_or_its_new_plist_cant_be_written(host):
    """A bootout ends the agent's run, which may be an update, half-way through its rollback even: while update.sh's
    lock is held by a process that's there, the agent stays as it is. A new plist that can't be written leaves the one
    there, loaded."""
    host.env.update(FAKE_UNAME="Darwin 24.1.0")
    assert_ok(host.install())
    agent = host.home / "Library" / "LaunchAgents" / "loam.update.plist"
    plist, calls = agent.read_bytes(), (host.tmp / "launchctl.log").read_text()
    loaded = (host.tmp / "launchd").read_text()

    host.env["FAKE_DOCKER_CONTEXT"] = "orbstack"  # a new plist, which a reload would take
    (host.loam / ".loam-lock").mkdir()
    (host.loam / ".loam-lock" / "pid").write_text(f"{os.getpid()}\n")  # a process that's there: this test's
    result = host.install()
    assert_ok(result, f"nothing changed: loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")
    assert (f"  One-click updates: an update runs now (process {os.getpid()}; its log is {host.loam}/update.log), so its"
            " LaunchAgent stays\n  as it is. Run this again once it's done.\n") in result.stdout
    assert agent.read_bytes() == plist and (host.tmp / "launchd").read_text() == loaded
    assert "bootout" not in (host.tmp / "launchctl.log").read_text()[len(calls):]

    shutil.rmtree(host.loam / ".loam-lock")
    agent.parent.chmod(0o555)  # no new file there
    try:
        result = host.install()
    finally:
        agent.parent.chmod(0o755)
    assert_ok(result)
    assert f"instead: {agent} couldn't be written (error above).\n" in result.stdout
    assert agent.read_bytes() == plist and (host.tmp / "launchd").read_text() == loaded
    assert "bootout" not in (host.tmp / "launchctl.log").read_text()[len(calls):]
    assert [p.name for p in agent.parent.iterdir()] == [agent.name]

    assert_ok(host.install())  # once it can: the new one, loaded
    assert b"<key>DOCKER_CONTEXT</key><string>orbstack</string>" in agent.read_bytes()
    assert (host.tmp / "launchd").read_text() == loaded and stat.S_IMODE(agent.stat().st_mode) == 0o644


def test_a_crontab_line_that_isnt_utf_8_keeps_its_bytes_and_a_folder_cron_s_sh_cant_take_writes_nothing(host):
    """In a UTF-8 locale grep takes a line that isn't UTF-8 for a binary file's, and drops it: install.sh and
    uninstall.sh read the crontab byte for byte. With LC_ALL=C (a bare server), printf %q writes a byte beyond ASCII as
    bash's $'…', which cron's sh reads as it is: refused, nothing written."""
    yours = b"# caf\xe9 nightly\n0 4 * * * /usr/local/bin/backup --to caf\xe9\n"
    (host.tmp / "crontab").write_bytes(yours)
    host.env["LC_ALL"] = "C.UTF-8"
    assert_ok(host.install())
    lines = (host.tmp / "crontab").read_bytes().split(b"\n")
    assert b"\n".join(lines[:2]) + b"\n" == yours and lines[2].endswith(MARK.encode()) and lines[3:] == [b""]
    assert_ok(host.run(host.loam / "uninstall.sh"))
    assert (host.tmp / "crontab").read_bytes() == yours

    host.env["LC_ALL"] = "C"
    (host.tmp / "crontab.log").unlink()
    folder = host.tmp / "café" / "loam2"  # another project: the first one's data volume stays
    result = host.install("--dir", str(folder))
    assert_ok(result)
    assert ("  One-click updates stay off, and Settings → About shows the command to update with instead: the folder,"
            " docker's, your home or DOCKER_CONTEXT has characters cron's sh can't take.\n") in result.stdout
    assert (host.tmp / "crontab").read_bytes() == yours and "crontab -\n" not in (host.tmp / "crontab.log").read_text()


@pytest.mark.parametrize("args", [[], ["--delete-data", "--yes"]], ids=["keep-data", "delete-data"])
@pytest.mark.parametrize("yours", ["", YOURS], ids=["only-its-line", "with-your-lines"])
def test_uninstall_removes_the_crontab_line_and_keeps_yours(host, args, yours):
    (host.tmp / "crontab").write_text(yours)
    assert_ok(host.install())
    assert crontab(host).count(MARK) == 1
    result = host.run(host.loam / "uninstall.sh", *args)
    assert_ok(result)
    assert "  One-click updates are off: their line in your crontab is removed.\n" in result.stdout
    assert crontab(host) == yours  # an empty crontab is fine


def test_uninstall_removes_the_launchagent(host):
    host.env["FAKE_UNAME"] = "Darwin 24.1.0"
    assert_ok(host.install())
    agent = host.home / "Library" / "LaunchAgents" / "loam.update.plist"
    assert agent.exists()
    result = host.run(host.loam / "uninstall.sh")
    assert_ok(result)
    assert f"  One-click updates are off: {agent} is removed.\n" in result.stdout
    assert not agent.exists() and (host.tmp / "launchd").read_text() == ""
    assert (host.tmp / "launchctl.log").read_text().endswith(f"launchctl bootout gui/{os.getuid()}/loam.update\n")

    assert_ok(host.install())  # loaded, its file gone: booted out all the same
    agent.unlink()
    result = host.run(host.loam / "uninstall.sh")
    assert_ok(result)
    assert (host.tmp / "launchd").read_text() == "" and "One-click updates are off" not in result.stdout


def test_uninstall_says_so_when_it_cant_read_the_crontab(host):
    assert_ok(host.install())
    (host.tmp / "crontab-denied").touch()
    result = host.run(host.loam / "uninstall.sh")
    assert_ok(result)
    assert ("  Your crontab couldn't be read (crontab -l failed), so the line of one-click updates may still be in it:"
            f" crontab -e, and delete the line that ends in {MARK}.\n") in result.stdout
    assert crontab(host).count(MARK) == 1


# --- update.sh --------------------------------------------------------------------------------------------------------

def publish_next(host: Host, actions: str = "") -> Path:
    """NEXT, with files of its own: a rollback that kept any of them would show."""
    return host.publish(NEXT, marked=True, actions=actions)


def restores(host: Host) -> list[str]:
    """The LOAM_VERSION each compose run (the rollback's restore) ran at, each one `loam restore --offline`."""
    runs = host.tmp / "compose-runs"
    found = re.findall(r"^LOAM_VERSION=(\S*) compose-run (.*)$", runs.read_text(), re.M) if runs.exists() else []
    assert all(ran.endswith(" --entrypoint loam loam restore --offline -") for _, ran in found), found
    return [version for version, _ in found]


def test_update_backs_up_moves_to_the_newest_release_and_rebuilds_the_runner(host, orchestrated):
    assert_ok(host.install("--agents", "claude-code", "--backups", str(host.tmp / "backups")))
    before = host.dotenv()
    token = before.pop("LOAM_ORCHESTRATOR_TOKEN")
    # As an install from before the first-run agents wrote it: kept as it is. And from an older one still, with no orchestrator token yet
    (host.loam / ".env").write_text("".join(f"{k}='{v}'\n" for k, v in before.items()) + "LOAM_TIMEZONE='Europe/Berlin'\n")
    before = host.dotenv()
    nothing = host.run(host.loam / "update.sh")
    assert_ok(nothing, f"loam {FIRST} is installed already; nothing changed")
    release = publish_next(host)

    result = host.run(host.loam / "update.sh")
    assert "steps from you" not in result.stdout  # its actions.txt is empty
    backups = list((host.tmp / "backups").glob(f"loam-*-before-{NEXT}.db"))
    assert len(backups) == 1 and titles(backups[0]) == {"Before"}
    assert_ok(result, f"loam runs {NEXT}, updated from {FIRST}; the database from before is {backups[0]}")
    assert "Until it's healthy, anything written to loam is lost if the update rolls back to the backup." in result.stdout
    new = host.dotenv().pop("LOAM_ORCHESTRATOR_TOKEN")  # agents here: the orchestrator's token, issued once
    assert host.dotenv() == {**before, "LOAM_VERSION": NEXT, "LOAM_ORCHESTRATOR_TOKEN": new} and new != token
    assert "loam /api/v1/runs/due → 200; socket proxy /_ping → 200, /images/json → 403" in result.stdout
    assert agents_here(host, orchestrated) and new not in host.docker_calls() + result.stdout + result.stderr
    assert stat.S_IMODE((host.loam / ".env").stat().st_mode) == 0o600
    for name in FILES:
        assert (host.loam / name).read_bytes() == (release / name).read_bytes(), name
    calls = host.docker_calls().split(f"docker pull {pinned(NEXT)}\n", 1)[1]  # the update's, after its pull
    assert calls.index("exec loam loam backup") < calls.index("build --build-arg RUNTIMES=claude-code -t loam-agent-runner:local") < calls.index(" up -d")
    assert "restart loam-egress loam-egress-openai loam-egress-openrouter" in calls  # they read runner/'s lists anew
    assert sorted(p.name for p in host.loam.iterdir() if p.name.startswith(".")) == [".env"] and restores(host) == []

    # With the token there, the next update restarts the orchestrator on the new version along with loam
    later = "2026.11.2"
    host.publish(later)
    assert_ok(host.run(host.loam / "update.sh"), f"loam runs {later}, updated from {NEXT}; the database from before is"
                                                 f" {next(iter((host.tmp / 'backups').glob(f'loam-*-before-{later}.db')))}")
    calls = host.docker_calls().split(f"docker pull {pinned(later)}\n", 1)[1]
    assert "docker compose --profile core --profile runners --profile orchestrator up -d\n" in calls and "orchestrator-token" not in calls
    assert host.dotenv()["LOAM_ORCHESTRATOR_TOKEN"] == new and orchestrator_tokens(host) == 2  # the first install's, and the update's


def test_update_shows_the_steps_of_every_release_since_the_installed_one_and_asks_before_it_changes_anything(host):
    """The actions.txt of the release it moves to holds the steps of every release up to it (scripts/release.py):
    update.sh shows those after the one installed, a skipped release's too, the oldest first, and asks. Without a
    terminal, it stops unless --steps-done says they're done."""
    assert_ok(host.install())
    later = "2026.12.0"
    publish_next(host, f"{NEXT}\nSet A.\n\n{FIRST}\nAt its install already.\n")
    host.publish(later, actions=f"{later}\nSet B.\nSet C.\n\n{NEXT}\nSet A.\n\n{FIRST}\nAt its install already.\n")
    env = (host.loam / ".env").read_bytes()

    result = host.run(host.loam / "update.sh")
    assert f"\n  From loam {NEXT}:\n  - Set A.\n  From loam {later}:\n  - Set B.\n  - Set C.\n" in result.stdout
    assert "At its install" not in result.stdout
    assert_failed(result, f"the update to loam {later} needs the steps above from you: do them, then run update.sh again"
                          " with --steps-done. Nothing was changed")
    code, out = in_terminal(host, "update.sh", "n\n")
    assert code == 1 and "Done, or not needed for you? [y/N]" in out and "FAILED: not updated: do the steps above" in out, out
    assert host.downloads()[-1] == f"https://github.com/{OWNER_REPO}/releases/download/{later}/actions.txt"  # nothing after it
    assert (host.loam / ".env").read_bytes() == env and not list(host.loam.glob(".loam-*")) and f" pull {IMAGE}:{later}" not in host.docker_calls()

    code, out = in_terminal(host, "update.sh", "y\n", args=("--version", NEXT))  # up to the one it moves to
    assert code == 0 and f"OK: loam runs {NEXT}, updated from {FIRST}" in out and "Set B." not in out, out
    result = host.run(host.loam / "update.sh", "--steps-done")  # from the one installed now
    assert_ok(result)
    assert f"\n  From loam {later}:\n  - Set B.\n  - Set C.\n" in result.stdout and "Set A." not in result.stdout
    assert host.dotenv()["LOAM_VERSION"] == later

    host.publish("2026.12.1", actions="Set D.\n")
    assert_failed(host.run(host.loam / "update.sh", "--steps-done"),
                  "loam 2026.12.1's actions.txt has 'Set D.' where a version should be. Nothing was changed")
    host.publish("2026.12.2", actions="2026.12.2\nSet E.\n2026.12.1\nSet D.\n")
    assert_failed(host.run(host.loam / "update.sh", "--steps-done"), "loam 2026.12.2's actions.txt has a version where a"
                                                                      " step should be (a blank line missing?). Nothing was changed")
    host.publish("2026.12.3", actions="2026.12.3\nSet \033[2Jit.\n")
    escaped = host.run(host.loam / "update.sh", "--steps-done")
    assert_failed(escaped, "loam 2026.12.3's actions.txt isn't plain text. Nothing was changed")
    assert "\033" not in escaped.stdout + escaped.stderr
    (host.release("2026.12.3") / "actions.txt").unlink()  # every release from 2026.12.1 on has one: a download like any
    assert_failed(host.run(host.loam / "update.sh", "--steps-done"), "couldn't download actions.txt of loam 2026.12.3")
    assert host.dotenv()["LOAM_VERSION"] == later


def test_update_stops_at_a_backup_that_didnt_arrive_whole(host):
    assert_ok(host.install())
    publish_next(host)
    env = (host.loam / ".env").read_bytes()
    (host.tmp / "cp-short").touch()
    result = host.run(host.loam / "update.sh")
    assert_failed(result, f"the backup copied here, {host.home}/loam-backups/loam-")
    assert "has 10 bytes, and the one in loam" in result.stderr and "Nothing was updated" in result.stderr
    assert (host.loam / ".env").read_bytes() == env and f" pull {pinned(NEXT)}" in host.docker_calls()
    assert host.docker_calls().count(" up -d") == 1  # the install's only


@pytest.mark.parametrize("agents", [False, True], ids=["core", "agents"])
def test_an_update_that_isnt_healthy_rolls_back_to_the_version_the_runner_and_the_database_before(host, agents, orchestrated):
    assert_ok(host.install(*(["--agents", "claude-code"] if agents else [])))
    first = {n: (host.loam / n).read_bytes() for n in (".env", *FILES)}
    publish_next(host)
    (host.tmp / "unhealthy-version").write_text(NEXT)  # it migrates the database, then never becomes healthy

    result = host.run(host.loam / "update.sh", "--version", NEXT)
    assert_failed(result, f"loam {NEXT} didn't become healthy (its log is above): loam runs {FIRST} again, on the database from"
                          " before the update")
    assert "anything written since is lost" in result.stderr
    assert {n: (host.loam / n).read_bytes() for n in first} == first  # its version, its files, these scripts
    # The backup went in with the old version's code, which migrates it no further, and has `loam restore --offline`:
    # this update.sh is that version's own. The new version's code would migrate it past what the old one starts on.
    assert restores(host) == [FIRST]
    failed = list(host.volume.glob("loam-before-restore-*.db"))
    assert len(failed) == 1 and user_version(failed[0]) == 9999  # what the new version left, kept
    assert f"What {NEXT} left is kept in loam's volume as {failed[0].name}" in result.stderr
    live = host.volume / "loam.db"
    assert user_version(live) != 9999 and "Before" in titles(live)  # the backup, put back
    assert host.state() == "running" and not (host.tmp / "health").exists()
    assert not list(host.volume.glob("restore.db*")) and not list(host.volume.glob("loam-restoring*"))  # nothing of the restore's left
    calls = host.docker_calls()
    failed_up = calls.index(" up -d", calls.index(f"pull {IMAGE}:{NEXT}"))
    assert failed_up < calls.index("docker stop loam", failed_up) < calls.index(" run --rm -T --no-deps", failed_up) < calls.rindex(" up -d")
    retag = "docker tag loam-agent-runner:previous loam-agent-runner:local\n"
    assert (retag in calls[failed_up:]) == agents  # the runner it had, back with it
    assert not list(host.loam.glob(".loam-*"))


def test_a_rollback_whose_restore_fails_says_not_to_start_loam_and_how_to_put_the_backup_back(host):
    assert_ok(host.install("--backups", str(host.tmp / "backups")))
    publish_next(host)
    (host.tmp / "unhealthy-version").write_text(NEXT)
    (host.tmp / "restore-fails").touch()

    result = host.run(host.loam / "update.sh")
    [backup] = (host.tmp / "backups").glob("loam-*.db")
    command = f"{host.loam}/update.sh --restore {backup}"
    assert_failed(result, f"loam {NEXT} didn't become healthy (its log is above), and putting back the database from before failed")
    assert f"Don't start loam (install.sh and the emergency scripts would): {FIRST} may misread a database {NEXT} migrated. Once the cause above is fixed: {command}" in result.stderr
    assert host.state() == "stopped" and host.dotenv()["LOAM_VERSION"] == FIRST
    assert user_version(host.volume / "loam.db") == 9999 and not list(host.volume.glob("loam-before-restore-*"))  # as it was
    assert "No space left on device" in result.stderr and "loam restore refused" not in result.stderr  # a full disk is no refusal

    failed = host.run(host.loam / "update.sh", "--restore", str(backup), "--yes")  # --restore, while the disk is still full
    assert_failed(failed, f"the database couldn't be put back from {backup} (error above); loam is stopped")
    assert "Don't start it" in failed.stderr and "loam restore refused" not in failed.stderr and "start loam with install.sh" not in failed.stderr
    assert host.state() == "stopped" and user_version(host.volume / "loam.db") == 9999

    (host.tmp / "restore-fails").unlink()
    asked = subprocess.run(command.split(), env=host.env, cwd=host.tmp, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    assert_failed(asked, "putting back a backup needs an answer: run it in a terminal, or pass --yes. Nothing was changed")
    assert f"This puts back the database from {backup}, made 20" in asked.stdout
    recovered = subprocess.run([*command.split(), "--yes"], env=host.env, cwd=host.tmp, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    [kept] = host.volume.glob("loam-before-restore-*.db")
    assert_ok(recovered, f"loam {FIRST} runs on the database from {backup}; what it replaced is kept in loam's volume as {kept.name}")
    assert user_version(host.volume / "loam.db") != 9999 and host.state() == "running" and restores(host)[-1] == FIRST


def test_an_update_stopped_while_loam_starts_rolls_back(host):
    assert_ok(host.install())
    publish_next(host)
    (host.tmp / "starting-version").write_text(NEXT)  # it never gets past starting
    with subprocess.Popen(["bash", str(host.loam / "update.sh")], env=host.env, cwd=host.tmp, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
        for line in proc.stdout:
            if line.startswith(f"==> 5. Start loam {NEXT}") or f"==> 5. Start loam {NEXT}" in line:
                proc.send_signal(signal.SIGTERM)
                break
        out, err = proc.communicate(timeout=120)
    assert proc.returncode != 0
    assert f"FAILED: the update to loam {NEXT} was stopped before loam was healthy: loam runs {FIRST} again" in err, out + err
    assert host.dotenv()["LOAM_VERSION"] == FIRST and restores(host) == [FIRST] and host.state() == "running"


def slow_restore(host: Host) -> Path:
    """loam restore, in the throwaway container, takes 3 s, and says when it has begun: a stand-in earlier on PATH."""
    began = host.tmp / "in-restore"
    shim = host.tmp / "bin" / "loam"
    shim.write_text(f'#!/usr/bin/env bash\nif [ "${{1:-}}" = restore ]; then touch "{began}"; sleep 3; fi\n'
                    f'exec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"\n')
    shim.chmod(0o755)
    return began


def ctrl_c_once(host: Host, began: Path, *args: str) -> subprocess.CompletedProcess:
    """update.sh with args, and Ctrl-C as a terminal sends it, to the whole foreground process group, once the restore
    has begun: the restore in its container gets it too."""
    with subprocess.Popen(["bash", str(host.loam / "update.sh"), *args], env=host.env, cwd=host.tmp, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True) as proc:
        deadline = time.monotonic() + 60
        while not began.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert began.exists(), "the restore never began"
        os.killpg(proc.pid, signal.SIGINT)
        out, err = proc.communicate(timeout=120)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


def test_ctrl_c_during_the_rollbacks_restore_is_ignored_until_it_is_done(host):
    assert_ok(host.install())
    publish_next(host)
    (host.tmp / "unhealthy-version").write_text(NEXT)
    began = slow_restore(host)
    result = ctrl_c_once(host, began)
    assert_failed(result, f"loam {NEXT} didn't become healthy (its log is above): loam runs {FIRST} again, on the database from before")
    assert f"Rolling back to loam {FIRST}: Ctrl-C is ignored until it's done." in result.stdout
    live = host.volume / "loam.db"
    assert "Before" in titles(live) and user_version(live) != 9999 and host.state() == "running"
    assert not list(host.volume.glob("restore.db*")) and not list(host.volume.glob("loam-restoring*"))


def test_ctrl_c_during_a_restore_is_ignored_until_it_is_done_and_a_refused_backup_changes_nothing(host):
    assert_ok(host.install("--backups", str(host.tmp / "backups")))
    backup = host.tmp / "backups" / "loam-2026-11-18.db"
    with closing(sqlite3.connect(host.volume / "loam.db")) as live, closing(sqlite3.connect(backup)) as copy:
        live.backup(copy)
    with closing(db.connect(str(host.volume / "loam.db"))) as conn:  # written after the backup
        goals.create(conn, {"title": "After", "horizon": "life"}, ME)

    junk = host.tmp / "backups" / "junk.db"
    junk.write_text("not a database")
    refused = host.run(host.loam / "update.sh", "--restore", str(junk), "--yes")
    assert_failed(refused, f"loam restore refused {junk} (error above), so your database is as it was; start loam with install.sh")
    assert titles(host.volume / "loam.db") == {"Before", "After"} and not list(host.volume.glob("loam-before-restore-*"))
    assert not list(host.volume.glob("restore.db*")) and not list(host.volume.glob("loam-restoring*"))

    began = slow_restore(host)
    result = ctrl_c_once(host, began, "--restore", str(backup), "--yes")
    [kept] = host.volume.glob("loam-before-restore-*.db")
    assert_ok(result, f"loam {FIRST} runs on the database from {backup}; what it replaced is kept in loam's volume as {kept.name}")
    assert "Ctrl-C is ignored until it's done." in result.stdout
    assert titles(host.volume / "loam.db") == {"Before"} and host.state() == "running"
    assert titles(kept) == {"Before", "After"}


def test_restore_puts_back_a_backup_loam_took_with_the_attachments_beside_it(host):
    """Loam's own backup (loam.backups) is the database and attachments/ beside it, in LOAM_BACKUP_DIR. On a lost
    volume or a new computer, update.sh --restore puts back both: the attachments missing or damaged in loam, each checked
    against its sha256. A folder of yours is kept as it is."""
    folder = host.tmp / "backups"
    folder.mkdir(mode=0o750)
    assert_ok(host.install("--backups", str(folder)))
    assert stat.S_IMODE(folder.stat().st_mode) == 0o750  # yours: install.sh makes only a folder that isn't there
    with closing(db.connect(str(host.volume / "loam.db"))) as conn:
        goal, _ = goals.create(conn, {"title": "Read the contract", "horizon": "life"}, ME)
        kept, lost, damaged = (attachments.save(conn, goal["id"], io.BytesIO(body), "a.txt", "text/plain", ME)[0]["id"]
                               for body in (b"kept", b"lost", b"damaged"))
        backups.run(conn, Settings(db_path=str(host.volume / "loam.db"), backup_dir=folder), datetime.now(UTC))
    [backup] = folder.glob("loam-*-scheduled.db")
    files = host.volume / "attachments"
    (files / lost).unlink()
    (files / damaged).write_bytes(b"bitrot")

    result = host.run(host.loam / "update.sh", "--restore", str(backup), "--yes")
    [saved] = host.volume.glob("loam-before-restore-*.db")
    assert_ok(result, f"loam {FIRST} runs on the database from {backup}; what it replaced is kept in loam's volume as {saved.name}")
    assert f"Every attachment it refers to is in place, matching its sha256 (2 put back from {folder / 'attachments'})." in result.stdout
    assert [(files / i).read_bytes() for i in (kept, lost, damaged)] == [b"kept", b"lost", b"damaged"]

    # One the folder has no good copy of: named, and loam runs on the database put back
    (files / lost).unlink()
    (folder / "attachments" / lost).write_bytes(b"not the file")
    failed = host.run(host.loam / "update.sh", "--restore", str(backup), "--yes")
    assert_failed(failed, f"loam runs on the database from {backup}, but these attachments of it are missing or damaged in loam,"
                          f" and {folder / 'attachments'} has no good copy of them: {lost}")
    assert host.state() == "running" and not (files / lost).exists()

    # A docker exec that failed (exit 1, nothing listed) isn't read as "every attachment is in place"
    shim = host.tmp / "bin" / "loam"
    shim.write_text('#!/usr/bin/env bash\nif [ "${1:-}" = attachments-check ]; then exit 1; fi\n'
                    f'exec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"\n')
    shim.chmod(0o755)
    unchecked = host.run(host.loam / "update.sh", "--restore", str(backup), "--yes")
    assert_failed(unchecked, f"loam runs on the database from {backup}, but its attachments couldn't be checked (loam"
                             " attachments-check in loam, exit 1)")


def test_restore_on_a_spare_install_brings_the_notes_kept_in_loam(host):
    """The backup of another loam, put back on a new one by its update.sh: loam's next start has the notes."""
    (host.tmp / "other").mkdir()
    with closing(db.connect(str(host.tmp / "other" / "loam.db"))) as conn:
        db.migrate(conn)
    kept_in_loam(str(host.tmp / "other" / "loam.db"), {"Today.md": "One.\n"})
    backup = host.tmp / "loam-2026-12-01-020000Z-scheduled.db"
    with closing(db.connect(str(host.tmp / "other" / "loam.db"))) as conn:
        backups.backup(conn, str(backup))
    assert_ok(host.install())
    assert_ok(host.run(host.loam / "update.sh", "--restore", str(backup), "--yes"))
    with closing(db.connect(str(host.volume / "loam.db"))) as conn:
        start_database(conn, None)
    [folder] = (host.volume / "vaults").iterdir()
    assert (folder / "Today.md").read_text() == "One.\n"


def test_restore_reads_no_file_of_yours_into_loam_whatever_ids_loam_lists(host):
    """The ids attachments-check lists come from inside loam, and loam writes the backup folder too (/backups): one
    broken into mustn't have the restore read a file of yours into it. An id that isn't a ULID, as loam's are
    (../../home/secret), a copy that's a symlink, and any copy in an attachments/ that's a symlink are counted as lost,
    never read; and an escape sequence in an id is printed as ?, so it can't erase the line that says so."""
    folder = host.tmp / "backups"
    assert_ok(host.install("--backups", str(folder)))
    with closing(db.connect(str(host.volume / "loam.db"))) as conn:
        backups.run(conn, Settings(db_path=str(host.volume / "loam.db"), backup_dir=folder), datetime.now(UTC))
    [backup] = folder.glob("loam-*-scheduled.db")
    secret = host.tmp / "home" / "secret"  # backups/attachments/../../home/secret
    secret.write_text("a private key")
    traversal, link, escape = "../../home/secret", goals.new_ulid(), "\x1b[2K\x1b[1Afake"
    (folder / "attachments").mkdir(exist_ok=True)
    (folder / "attachments" / link).symlink_to(secret)
    taken = host.tmp / "taken"
    shim = host.tmp / "bin" / "loam"

    def loam(*listed: str) -> None:  # a loam that lists what it likes, and takes whatever it's given
        shim.write_text('#!/usr/bin/env bash\n'
                        'if [ "${1:-}" = attachments-check ]; then printf "%s\\tmissing\\n"'
                        + "".join(f' "{i}"' for i in listed) + '; exit 1; fi\n'
                        f'if [ "${{1:-}}" = attachment-put ]; then cat >>"{taken}"; exit 0; fi\n'
                        f'exec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"\n')
        shim.chmod(0o755)

    loam(traversal, link, escape)
    failed = host.run(host.loam / "update.sh", "--restore", str(backup), "--yes")
    assert_failed(failed, f"loam runs on the database from {backup}, but these attachments of it are missing or damaged in loam,"
                          f" and {folder / 'attachments'} has no good copy of them: {traversal} {link} ?[2K?[1Afake")
    assert "\x1b" not in failed.stdout + failed.stderr

    # attachments/ a symlink to a folder of yours: a file in it with an id's name is read neither
    outside = host.tmp / "home" / "outside"
    outside.mkdir()
    held = goals.new_ulid()
    (outside / held).write_text("a file of yours")
    shutil.rmtree(folder / "attachments")
    (folder / "attachments").symlink_to(outside)
    loam(held)
    failed = host.run(host.loam / "update.sh", "--restore", str(backup), "--yes")
    assert_failed(failed, f"loam runs on the database from {backup}, but these attachments of it are missing or damaged in loam,"
                          f" and {folder / 'attachments'} has no good copy of them: {held}")
    assert not taken.exists()


def test_a_backup_folder_with_a_colon_is_refused_as_compose_couldnt_mount_it(host):
    assert_failed(host.install("--backups", str(host.tmp / "a:b")),
                  "the backup folder's name can't hold a ', a : (compose mounts it into loam by it) or a line break")
    assert not host.loam.exists()


NOT_SIGNED = f"loam {NEXT}'s SHA256SUMS isn't signed by github.com/{OWNER_REPO}'s release workflow at {NEXT}"


@pytest.mark.parametrize("break_it, reason", [
    ("sigstore-down", NOT_SIGNED),
    ("another-tag", NOT_SIGNED),
    ("another-repository", NOT_SIGNED),
    ("cosign-pull-fails", "couldn't pull cosign (ghcr.io/sigstore/cosign/cosign:"),
    ("actions.txt", "actions.txt isn't the one loam's signed SHA256SUMS lists"),
    ("runner.tar.gz", "runner.tar.gz isn't the one loam's signed SHA256SUMS lists"),
    ("unpinned", f"loam {NEXT}'s compose.yml names no image of loam's by its digest"),
])
def test_update_uses_nothing_of_a_release_it_cant_verify(host, break_it, reason):
    """update.sh checks the signature before it reads anything of the release, its steps included, and each download
    against the signed sums: what fails leaves the install as it was, without a pull of loam."""
    assert_ok(host.install())
    folder = publish_next(host, f"{NEXT}\nSet A.\n")
    env = (host.loam / ".env").read_bytes()
    match break_it:
        case "sigstore-down":
            (host.tmp / "sigstore-down").touch()
        case "cosign-pull-fails":  # gone since the install, and out of reach now
            (host.tmp / "cosign-pulled").unlink()
            (host.tmp / "cosign-pull-fails").touch()
        case "another-tag":  # this workflow's real signature of the sums, made for another release
            host.sign(NEXT, identity=signer(FIRST))
        case "another-repository":  # a fork's release workflow, signing these very sums
            host.sign(NEXT, identity=signer(NEXT, repo="someone/loam"))
        case "unpinned":  # signed, but naming its image by tag only, as 2026.12.0's compose.yml does
            (folder / "compose.yml").write_text((folder / "compose.yml").read_text().replace(f"@{digest(NEXT)}", ""))
            host.sign(NEXT)
        case _:
            (folder / break_it).write_bytes((folder / break_it).read_bytes() + b"\n")
    result = host.run(host.loam / "update.sh", "--steps-done")
    assert_failed(result, reason)
    # steps only from an actions.txt that's verified
    assert ("Set A." in result.stdout) == (break_it in ("runner.tar.gz", "unpinned")), result.stdout
    assert not any((host.tmp / "cosign").glob("*"))  # no cosign container left
    assert (host.loam / ".env").read_bytes() == env and not list(host.loam.glob(".loam-*"))
    assert f" pull {IMAGE}:{NEXT}" not in host.docker_calls() and host.dotenv()["LOAM_VERSION"] == FIRST


def test_update_refuses_an_older_release_and_changes_nothing_when_a_download_fails(host):
    host.publish(NEXT)
    assert_ok(host.install(version=NEXT))
    env = (host.loam / ".env").read_bytes()
    assert_failed(host.run(host.loam / "update.sh", "--version", FIRST), f"loam {NEXT} is installed, and {FIRST} is older")
    assert_failed(host.run(host.loam / "update.sh", "--version", "2026.11.2"), "couldn't download loam 2026.11.2's signed sums")
    (host.tmp / "pull-fails").touch()
    host.publish("2026.12.0")
    assert_failed(host.run(host.loam / "update.sh"), f"couldn't pull {pinned('2026.12.0')} (error above). Nothing was changed")
    assert (host.loam / ".env").read_bytes() == env and not list(host.loam.glob(".loam-*"))


# --- update.sh --request: the update a click in Settings → About asked for (ADR 0070) ---------------------------------

def click(host: Host, version: str, running: str = FIRST) -> None:
    """About's button, as POST /ui/api/release/update stores the request, in a loam that runs `running` (its
    LOAM_REVISION, which `loam update-take` takes only a newer version than)."""
    (host.tmp / "env-loam").write_text(f"LOAM_REVISION={running}\n")
    with closing(sqlite3.connect(host.volume / "loam.db")) as c, c:
        c.execute("UPDATE release_update SET asked = ?, asked_at = ? WHERE id = 1", (version, releases._iso(datetime.now(UTC))))


def watcher(host: Host) -> subprocess.CompletedProcess:
    """The host's watcher, every 5 minutes: update.sh --request, whose output it discards."""
    return host.run(host.loam / "update.sh", "--request")


def update_row(host: Host) -> dict:
    """loam's release_update row: the request, the heartbeat, the status line."""
    with closing(sqlite3.connect(host.volume / "loam.db")) as c:
        c.row_factory = sqlite3.Row
        return dict(c.execute("SELECT * FROM release_update").fetchone())


def update_log(host: Host) -> str:
    log = host.loam / "update.log"
    return log.read_text() if log.exists() else ""


def answers(host: Host, command: str, script: str) -> None:
    """`loam <command>` in loam's container runs the shell lines `script` instead; loam's other commands are its own."""
    shim = host.tmp / "bin" / "loam"
    shim.write_text(f'#!/bin/bash\nif [ "$1" = {command} ]; then\n{script}\nfi\nexec "{ROOT / "tests" / "fake_bin" / "loam"}" "$@"\n')
    shim.chmod(0o755)


def dotfiles(host: Host) -> list[str]:
    return sorted(p.name for p in host.loam.iterdir() if p.name.startswith("."))


def test_request_mode_installs_exactly_the_version_a_click_asked_for_saying_how_it_goes(host):
    assert_ok(host.install())
    publish_next(host)
    later = "2026.11.2"
    host.publish(later)  # the newest: a click's version is the one installed, never the newest
    assert_failed(host.run(host.loam / "update.sh", "--request", "--steps-done"), "--request goes alone. Nothing was changed")
    assert_failed(host.run(host.loam / "update.sh", "--request", "--repo", "someone/loam"), "--request goes alone")
    (host.tmp / "state").write_text("stopped\n")
    stopped = watcher(host)  # a loam that doesn't run asks nothing: not even a look
    assert stopped.returncode == 0 and "update-take" not in host.docker_calls() and update_row(host)["heartbeat_at"] is None
    (host.tmp / "state").write_text("running\n")
    downloads = len(host.downloads())

    nothing = watcher(host)  # no click: a look, the heartbeat, and nothing else, not even a line in update.log
    assert nothing.returncode == 0 and nothing.stdout == nothing.stderr == "", nothing.stdout + nothing.stderr
    assert update_row(host)["heartbeat_at"] and not (host.loam / "update.log").exists() and dotfiles(host) == [".env"]
    assert host.downloads()[downloads:] == [] and host.docker_calls().endswith("docker exec loam loam update-take\n")

    click(host, NEXT)
    calls = len(host.docker_calls())
    result = watcher(host)
    assert result.returncode == 0 and result.stdout == result.stderr == "", result.stdout + result.stderr  # all in update.log
    log = update_log(host)
    assert f"A click in loam asked for loam {NEXT}." in log and f"OK: loam runs {NEXT}, updated from {FIRST}" in log, log
    assert host.dotenv()["LOAM_VERSION"] == NEXT and update_row(host)["asked"] is None
    assert host.downloads()[downloads:] and all(f"/releases/download/{NEXT}/" in url for url in host.downloads()[downloads:])
    assert stat.S_IMODE((host.loam / "update.log").stat().st_mode) == 0o600 and dotfiles(host) == [".env"]  # no lock left
    # A status line before each step, its text after --, and the last once it runs
    said = f"Update to loam {NEXT} (log: {host.loam}/update.log): "
    calls = host.docker_calls()[calls:]
    pushed = re.findall(r"^docker exec loam loam update-status -- (.*)$", calls, re.M)
    assert pushed == [said + s for s in ("1. The release", f"2. Download loam {NEXT}", "3. Back up the database", "4. The agent runner",
                                         f"5. Start loam {NEXT}", f"done, updated from loam {FIRST}")]
    assert calls.index("3. Back up the database") < calls.index("exec loam loam backup") < calls.index(f"5. Start loam {NEXT}") < calls.index(" up -d")
    assert update_row(host)["status"] == said + f"done, updated from loam {FIRST}"

    # Pushes that fail never stop it
    answers(host, "update-status", "exit 1")
    click(host, later, running=NEXT)
    assert watcher(host).returncode == 0 and host.dotenv()["LOAM_VERSION"] == later
    assert "loam didn't take that as the update's status line." in update_log(host)


@pytest.mark.parametrize("answer", [
    "printf '2026.11.1; touch /tmp/x\\n'",
    "printf '2026.11.1\\n2026.11.1\\n'",
    "exec yes 2026.11.1",
    "printf '2026.11.1\\n'; exec sleep 600",
    "echo 'loam: database is locked' >&2; exit 1",
], ids=["not-a-version", "two-lines", "endless", "hangs", "fails"])
def test_request_mode_does_nothing_with_an_answer_that_isnt_one_version(host, answer):
    """loam owns what update-take says: only one line that's a version, within 20 s and 64 bytes, is acted on. One that
    hangs is ended there (the exec, not only the read)."""
    assert_ok(host.install())
    publish_next(host)
    env = (host.loam / ".env").read_bytes()
    downloads = len(host.downloads())
    answers(host, "update-take", answer)
    started = time.monotonic()
    result = watcher(host)
    assert result.returncode == 1 and time.monotonic() - started < 45
    log = update_log(host)
    assert re.search(r"^FAILED: loam (update-take failed, or took more than 20 s \(exit \d+\)|answered update-take with something"
                     r" that isn't a version like 2026.11.0)\. Nothing was done$", log, re.M), log
    assert "touch" not in log and "2026.11.1" not in log  # nothing of loam's answer
    assert (host.loam / ".env").read_bytes() == env and host.downloads()[downloads:] == []
    assert "update-status" not in host.docker_calls() and dotfiles(host) == [".env"]  # no lock left, no version recorded


def test_request_mode_takes_no_click_while_another_update_runs_or_a_killed_one_left_its_files(host):
    assert_ok(host.install())
    publish_next(host)
    click(host, NEXT)
    lock = host.loam / ".loam-lock"
    lock.mkdir()
    (lock / "pid").write_text(f"{os.getpid()}\n")  # this test's process, which runs
    held = watcher(host)
    assert held.returncode == 0 and held.stdout == held.stderr == "" and lock.exists()
    assert update_row(host)["asked"] == NEXT and update_row(host)["heartbeat_at"] is None and not update_log(host)

    gone = subprocess.Popen(["true"])
    gone.wait()
    (lock / "pid").write_text(f"{gone.pid}\n")  # a run that was killed: its lock is taken over
    stage = host.loam / ".loam-update.AbC123"
    stage.mkdir()
    # A killed run's stage, while no click waits: a look, nothing in the log
    (host.tmp / "env-loam").write_text(f"LOAM_REVISION={FIRST}\n")
    with closing(sqlite3.connect(host.volume / "loam.db")) as c, c:
        c.execute("UPDATE release_update SET asked = NULL, asked_at = NULL WHERE id = 1")
    quiet = watcher(host)
    assert quiet.returncode == 0 and not lock.exists() and update_row(host)["heartbeat_at"] and not update_log(host)
    # With a click: refused once, said in About, and the version isn't one that failed
    click(host, NEXT)
    left = watcher(host)
    refused = (f"{stage} is left by an update that was killed: it may hold the only copy of loam {FIRST}'s compose.yml"
               " and runner/. Until a person sorts it out and removes it, no click updates loam. Nothing was changed")
    assert left.returncode == 1 and update_log(host).count(f"FAILED: {refused}") == 1
    assert update_row(host)["status"] == f"Update to loam {NEXT} (log: {host.loam}/update.log): it stopped: {refused}"[:300]
    assert update_row(host)["asked"] is None and not (host.loam / ".loam-failed").exists() and not lock.exists()
    # A terminal's run says so
    terminal = host.run(host.loam / "update.sh", "--version", FIRST)
    assert f"Note: {stage} is left by an update that was killed" in terminal.stdout and "one-click updates stay off" in terminal.stdout
    stage.rmdir()
    click(host, NEXT)  # a second click goes on
    assert watcher(host).returncode == 0 and host.dotenv()["LOAM_VERSION"] == NEXT

    # A terminal's update.sh waits for the lock
    lock.mkdir()
    (lock / "pid").write_text(f"{os.getpid()}\n")
    with subprocess.Popen(["bash", str(host.loam / "update.sh")], env=host.env, cwd=host.tmp, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
        assert proc.stdout.readline().startswith(f"Another update.sh runs here (process {os.getpid()}; the log of one a click"
                                                 f" started is {host.loam}/update.log): this one waits until it's done.")
        shutil.rmtree(lock)
        out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0 and f"OK: loam {NEXT} is installed already; nothing changed" in out, out + err
    assert dotfiles(host) == [".env"]


def test_a_terminal_run_that_waited_for_a_click_s_reads_the_version_that_one_left(host):
    """The lock comes before .env is read: a terminal's --version 2026.11.1 that waited out a click's update to
    2026.11.2 refuses an older version, never installs it over a database 2026.11.2 migrated."""
    assert_ok(host.install())
    publish_next(host)
    later = "2026.11.2"
    host.publish(later)
    click(host, later)
    pulling, go = host.tmp / "pulling", host.tmp / "go"
    # The click's run, at its pull, waits (for 30 s at most) until the terminal's run waits at the lock
    (host.tmp / "on-pull").write_text(f'touch "{pulling}"\nfor i in $(seq 300); do [ -e "{go}" ] && break; sleep 0.1; done\n')
    with subprocess.Popen(["bash", str(host.loam / "update.sh"), "--request"], env=host.env, cwd=host.tmp,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as clicked:
        deadline = time.monotonic() + 60
        while not pulling.exists():
            assert time.monotonic() < deadline and clicked.poll() is None, update_log(host)
            time.sleep(0.1)
        with subprocess.Popen(["bash", str(host.loam / "update.sh"), "--version", NEXT], env=host.env, cwd=host.tmp,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as terminal:
            assert terminal.stdout.readline().startswith("Another update.sh runs here")
            go.touch()
            assert clicked.wait(timeout=90) == 0, update_log(host)
            out, err = terminal.communicate(timeout=90)
    assert terminal.returncode != 0 and f"FAILED: loam {later} is installed, and {NEXT} is older" in err, out + err
    assert host.dotenv()["LOAM_VERSION"] == later and restores(host) == []


def test_request_mode_refuses_steps_by_hand_saying_which_and_a_second_click_shows_them_again(host):
    assert_ok(host.install())
    publish_next(host, f"{NEXT}\nSet A.\n")
    for _ in range(2):  # nothing changed, nothing recorded: a click again shows them again
        click(host, NEXT)
        assert watcher(host).returncode == 1
        # As loam keeps it: one line, its first 300 characters
        assert update_row(host)["status"].startswith(f"Update to loam {NEXT} (log: {host.loam}/update.log): it stopped: loam"
                                                     f" {NEXT} needs a terminal, for steps by hand no click can say are done:"
                                                     f" From loam {NEXT}: - Set A.")
    log = update_log(host)
    assert log.count(f"\n  From loam {NEXT}:\n  - Set A.\n") == 2  # from the release's verified actions.txt
    assert (f"FAILED: loam {NEXT} needs a terminal, for steps by hand no click can say are done:  From loam {NEXT}:   - Set A. "
            f" Do them, then run {host.loam}/update.sh --version {NEXT} --steps-done there. Nothing was changed") in log, log
    assert dotfiles(host) == [".env"] and host.dotenv()["LOAM_VERSION"] == FIRST
    assert f" pull {IMAGE}" not in host.docker_calls().split("exec loam loam update-take", 1)[1]
    assert_ok(host.run(host.loam / "update.sh", "--version", NEXT, "--steps-done"))
    assert host.dotenv()["LOAM_VERSION"] == NEXT


def test_a_request_whose_update_isnt_healthy_rolls_back_then_says_so_and_no_click_tries_it_again(host):
    assert_ok(host.install())
    publish_next(host)
    (host.tmp / "unhealthy-version").write_text(NEXT)
    click(host, NEXT)
    assert watcher(host).returncode == 1
    assert host.dotenv()["LOAM_VERSION"] == FIRST and restores(host) == [FIRST]
    log = update_log(host)
    assert f"==> 6. Roll back to loam {FIRST}" in log and f"FAILED: loam {NEXT} didn't become healthy" in log
    # In the database the rollback put back: pushed after its restore
    calls = host.docker_calls()
    assert calls.rindex(" run --rm -T --no-deps") < calls.rindex("update-status -- ")
    assert update_row(host)["status"].startswith(f"Update to loam {NEXT} (log: {host.loam}/update.log): it stopped: loam {NEXT}"
                                                 f" didn't become healthy (its log is above): loam runs {FIRST} again")
    assert (host.loam / ".loam-failed").read_text() == f"{NEXT}\n" and dotfiles(host) == [".env", ".loam-failed"]

    click(host, NEXT)  # again: refused before anything of the release is read, so no second try nor its rollback
    downloads = len(host.downloads())
    assert watcher(host).returncode == 1 and host.downloads()[downloads:] == [] and restores(host) == [FIRST]
    assert (f"FAILED: an update to loam {NEXT} failed here before, so a click doesn't try it again; {host.loam}/update.sh"
            f" --version {NEXT} in a terminal does. Nothing was changed") in update_log(host)
    assert (host.loam / ".loam-failed").read_text() == f"{NEXT}\n"
    (host.tmp / "unhealthy-version").unlink()  # fixed: a terminal's run tries it
    assert_ok(host.run(host.loam / "update.sh", "--version", NEXT))
    assert host.dotenv()["LOAM_VERSION"] == NEXT


def test_a_request_never_writes_the_backup_through_a_symlink_loam_made_in_the_backup_folder(host):
    """loam writes the backup folder (mounted at /backups), and the backup's name is known to the second: a link there,
    for each second of the next two minutes, to a file of the host's. docker cp would write through it; the copy goes
    into the stage instead, and is never moved onto anything that's there."""
    assert_ok(host.install("--backups", str(host.tmp / "backups")))
    publish_next(host)
    mine = host.tmp / "mine.txt"
    mine.write_text("the host's own\n")
    now = time.time()
    for s in range(120):
        name = time.strftime("%Y-%m-%d-%H%M%S", time.localtime(now + s))
        (host.tmp / "backups" / f"loam-{name}-before-{NEXT}.db").symlink_to(mine)
    click(host, NEXT)
    assert watcher(host).returncode == 1
    assert mine.read_text() == "the host's own\n"
    assert re.search(rf"^FAILED: {re.escape(str(host.tmp / 'backups'))}/loam-\S+-before-{NEXT}\.db is there already: not this"
                     r" update's backup, so it isn't replaced\. Nothing was updated$", update_log(host), re.M), update_log(host)
    assert host.dotenv()["LOAM_VERSION"] == FIRST and not list(host.loam.glob(".loam-update.*"))


def test_a_request_for_a_release_it_cant_verify_changes_nothing(host):
    assert_ok(host.install())
    publish_next(host)
    (host.tmp / "sigstore-down").touch()
    click(host, NEXT)
    env = (host.loam / ".env").read_bytes()
    assert watcher(host).returncode == 1
    assert f"FAILED: {NOT_SIGNED}" in update_log(host) and NOT_SIGNED in update_row(host)["status"]
    assert (host.loam / ".env").read_bytes() == env and f" pull {IMAGE}:{NEXT}" not in host.docker_calls()
    assert not any((host.tmp / "cosign").glob("*")) and dotfiles(host) == [".env"]  # not recorded: nothing changed
    (host.tmp / "sigstore-down").unlink()  # Sigstore back: a second click updates
    click(host, NEXT)
    assert watcher(host).returncode == 0 and host.dotenv()["LOAM_VERSION"] == NEXT


# --- uninstall.sh -----------------------------------------------------------------------------------------------------

def test_uninstall_removes_the_containers_and_keeps_the_data(host):
    assert_ok(host.install("--backups", str(host.tmp / "backups")))
    result = host.run(host.loam / "uninstall.sh")
    assert_ok(result, f"loam is stopped and removed; its data, {host.loam} and the backups in {host.tmp / 'backups'} stay."
                      " install.sh brings it back")
    assert "docker compose --profile core --profile runners --profile orchestrator down --remove-orphans\n" in host.docker_calls()
    assert host.state() == "missing" and "Before" in titles(host.volume / "loam.db") and host.volumes() == ["loam_loam_data"]
    assert (host.loam / ".env").exists() and (host.loam / "compose.yml").exists()
    assert_ok(host.install(), f"loam {FIRST} runs at http://localhost:{host.port}, installed in {host.loam}")  # back as it was


@pytest.mark.parametrize("inside", [False, True], ids=["backups-elsewhere", "backups-in-the-folder"])
def test_uninstall_with_delete_data_asks_then_deletes_the_volume_and_loams_files_but_never_the_backups(host, inside):
    backups = host.loam / "backups" if inside else host.tmp / "backups"
    assert_ok(host.install("--backups", str(backups)))
    (backups / "loam-2026-11-18.db").write_text("a backup")
    for name in ("update.log", ".loam-failed"):  # request mode's (ADR 0070)
        (host.loam / name).write_text(NEXT)
    (host.loam / ".loam-lock").mkdir()
    assert_failed(host.run(host.loam / "uninstall.sh", "--delete-data"),
                  "deleting loam's data needs an answer: run it in a terminal, or pass --yes. Nothing was removed")
    assert host.state() == "running" and (host.loam / ".env").exists() and (host.volume / "loam.db").exists()

    result = host.run(host.loam / "uninstall.sh", "--delete-data", "--yes")
    kept = f"; {host.loam} stays, with what isn't loam's in it" if inside else ""
    assert_ok(result, f"loam and its data are deleted; the backups in {backups} stay{kept}")
    assert "Restoring one needs that LOAM_TOTP_KEY" in result.stdout
    assert " down --remove-orphans --volumes\n" in host.docker_calls()
    assert not list(host.volume.iterdir()) and host.state() == "missing" and host.volumes() == []
    assert (backups / "loam-2026-11-18.db").read_text() == "a backup"
    if inside:
        assert [p.name for p in host.loam.iterdir()] == ["backups"]
    else:
        assert not host.loam.exists()


def test_uninstall_keeps_a_copy_of_env_that_holds_the_only_key(host):
    assert_ok(host.install())
    shutil.copy(host.loam / ".env", host.loam / ".env.bak")
    key = (host.loam / ".env").read_text()
    assert_ok(host.run(host.loam / "uninstall.sh", "--delete-data", "--yes"))
    assert [p.name for p in host.loam.iterdir()] == [".env.bak"] and (host.loam / ".env.bak").read_text() == key


@pytest.mark.parametrize("script, args", [("uninstall.sh", ["--delete-data", "--yes"]), ("update.sh", ["--version", NEXT]),
                                          ("reset-totp.sh", ["--yes"]), ("reset-password.sh", ["--yes"]), ("unlock.sh", [])])
def test_the_scripts_in_an_install_touch_only_a_folder_install_sh_made(host, script, args):
    """Piped into bash, $0 is bash and the folder is wherever it runs: another project's, with a compose.yml and an .env
    of its own. Copied there, it finds a compose.yml that isn't loam's. Either way: nothing is done."""
    assert_ok(host.install())
    publish_next(host)
    other = host.tmp / "other"
    other.mkdir()
    for name, text in (("compose.yml", "services:\n  db:\n    image: postgres\n"), (".env", "POSTGRES_PASSWORD='theirs'\n"),
                       (".env.production", "theirs\n")):
        (other / name).write_text(text)
    files = {p.name: p.read_bytes() for p in other.iterdir()}
    calls = host.docker_calls()
    piped = subprocess.run(["bash", "-s", "--", *args], input=(host.loam / script).read_text(), env=host.env, cwd=other,
                           capture_output=True, text=True, timeout=60)
    assert_failed(piped, "run it as the file in the folder install.sh made (e.g. bash ~/loam/<script>), not piped into bash."
                         " Nothing was changed")
    shutil.copy(host.loam / script, other / script)
    copied = host.run(other / script, *args)
    assert_failed(copied, f"{other} isn't a folder install.sh made (loam's compose.yml, and a .env with LOAM_TOTP_KEY)")
    (other / "compose.yml").write_text((host.loam / "compose.yml").read_text())  # loam's compose.yml, but not loam's .env
    assert_failed(host.run(other / script, *args), f"{other} isn't a folder install.sh made")
    (other / "compose.yml").write_text(files["compose.yml"].decode())
    (other / script).unlink()
    assert {p.name: p.read_bytes() for p in other.iterdir()} == files and host.docker_calls() == calls


def test_uninstall_refuses_to_delete_from_your_home(host):
    """An install's files copied into your home: uninstall.sh would delete them from there, and try the folder itself."""
    assert_ok(host.install())
    for name in ("compose.yml", ".env", "uninstall.sh"):
        shutil.copy(host.loam / name, host.home / name)
    assert_failed(host.run(host.home / "uninstall.sh", "--delete-data", "--yes"),
                  f"uninstall.sh is in {host.home}, which is no folder of loam's own: nothing was removed")
    assert (host.home / ".env").exists() and host.volumes() == ["loam_loam_data"]


# --- reset-totp.sh, reset-password.sh and unlock.sh: loam's emergencies (docs/OPERATIONS.md §F) ------------------------

Reply = tuple[bytes, Callable[[re.Match], bytes]]  # a pattern of the output, and what to type once it's there


def in_terminal(host: Host, script: str, typed: str, *replies: Reply, args: tuple[str, ...] = ()) -> tuple[int, str]:
    """The install's `script`, with `args`, on a pseudo-terminal, as you'd run it (Popen, as tests/test_scripts.py's in_terminal says
    why), with `typed` at its question. Each reply waits for its pattern in the output, after the one before's, then
    types what it makes of the match: loam's own questions come once the terminal is set for them (a password's flushes
    what was typed ahead). A prompt nobody answers fails it after a minute, not never."""
    fd, terminal = pty.openpty()
    with subprocess.Popen(["bash", str(host.loam / script), *args], env=host.env, cwd=host.tmp, stdin=terminal,
                          stdout=terminal, stderr=terminal, start_new_session=True) as proc:
        os.close(terminal)
        os.write(fd, typed.encode())
        out, at, waiting, deadline = b"", 0, list(replies), time.monotonic() + 60
        while True:
            if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
                proc.kill()
                pytest.fail(f"{script} waited for more than a minute:\n{out.decode(errors='replace')}")
            try:
                chunk = os.read(fd, 4096)
            except OSError:  # it exited and closed the terminal
                break
            if not chunk:
                break
            out += chunk
            while waiting and (match := re.compile(waiting[0][0]).search(out, at)):
                os.write(fd, waiting.pop(0)[1](match))
                at = match.end()
    os.close(fd)
    return proc.returncode, out.decode(errors="replace")


def with_owner(host: Host) -> str:
    """An install whose owner exists, with loam's key as compose gives it .env's; returns the key."""
    assert_ok(host.install())
    key = host.dotenv()["LOAM_TOTP_KEY"]
    host.env["FAKE_TOTP_KEY"] = key
    with closing(db.connect(str(host.volume / "loam.db"))) as conn, conn:
        conn.execute("INSERT INTO owner (id, username, password_hash, totp_secret_enc, created_at)"
                     " VALUES (1, 'owner', 'x', ?, '2026-11-24T00:00:00+00:00')", (Fernet(key).encrypt(b"OLDSECRET").decode(),))
    return key


# Once loam shows the new authenticator, a code from it, then two wrong ones, which a wrong first code would use up
# rather than leave it waiting. The whole secret: the URI's next parameter follows it.
NEW_CODE = (rb"otpauth://\S+?secret=([A-Z2-7]+)&", lambda m: f"{pyotp.TOTP(m[1].decode()).now()}\n000000\n000000\n".encode())


def test_reset_totp_sets_up_a_new_authenticator_in_a_terminal_starting_loam_if_it_s_down(host):
    """A lost phone, in a release install: loam's own `loam reset-totp`, as scripts/reset-totp.sh runs it in a
    checkout, which shows a QR code and takes a code from the new authenticator."""
    key = with_owner(host)

    assert_failed(host.run(host.loam / "reset-totp.sh", "--yes"),
                  "run it in a terminal: it shows a QR code and asks for a code. Nothing was changed")
    code, out = in_terminal(host, "reset-totp.sh", "n\n", NEW_CODE)
    assert code == 1 and "FAILED: cancelled; nothing was changed" in out, out
    assert "reset-totp" not in host.docker_calls()

    (host.tmp / "state").write_text("stopped\n")
    code, out = in_terminal(host, "reset-totp.sh", "y\n", NEW_CODE)
    assert code == 0 and "Authenticator replaced; all sessions revoked." in out, out
    assert "OK: authenticator replaced; log in with a code from it" in out and "Healthy after" in out, out
    calls = host.docker_calls()
    assert calls.index(" up -d") < calls.index("docker exec -it loam loam reset-totp\n")
    with closing(sqlite3.connect(host.volume / "loam.db")) as conn:
        stored = Fernet(key).decrypt(conn.execute("SELECT totp_secret_enc FROM owner").fetchone()[0].encode()).decode()
    assert f"secret={stored}" in out  # the one loam showed


def test_reset_password_sets_a_new_one_in_a_terminal_starting_loam_if_it_s_down(host):
    """A forgotten password, in a release install: loam's own `loam reset-password`, as
    scripts/reset-password.sh runs it in a checkout, which asks for the new one twice."""
    with_owner(host)
    new = b"a brand new passphrase\n"
    typed = ((rb"New password: ", lambda m: new), (rb"Repeat: ", lambda m: new))

    assert_failed(host.run(host.loam / "reset-password.sh", "--yes"),
                  "run it in a terminal: it asks for the new password. Nothing was changed")
    code, out = in_terminal(host, "reset-password.sh", "n\n", *typed)
    assert code == 1 and "FAILED: cancelled; nothing was changed" in out, out
    assert "reset-password" not in host.docker_calls()

    (host.tmp / "state").write_text("stopped\n")
    code, out = in_terminal(host, "reset-password.sh", "y\n", *typed)
    assert code == 0 and "Password changed; all sessions revoked." in out, out
    assert "OK: password changed; log in with it" in out and "a brand new passphrase" not in out, out  # never echoed
    assert "Healthy after" in out, out
    calls = host.docker_calls()
    assert calls.index(" up -d") < calls.index("docker exec -it loam loam reset-password\n")
    with closing(sqlite3.connect(host.volume / "loam.db")) as conn:
        assert auth.hasher.verify(conn.execute("SELECT password_hash FROM owner").fetchone()[0], new.decode().strip())

    other = b"another new passphrase\n"  # --yes: nothing typed before loam's own questions
    code, out = in_terminal(host, "reset-password.sh", "", (rb"New password: ", lambda m: other),
                            (rb"Repeat: ", lambda m: other), args=("--yes",))
    assert code == 0 and "Reset the password?" not in out and "OK: password changed; log in with it" in out, out
    with closing(sqlite3.connect(host.volume / "loam.db")) as conn:
        assert auth.hasher.verify(conn.execute("SELECT password_hash FROM owner").fetchone()[0], other.decode().strip())


def test_unlock_clears_the_lockouts_without_a_terminal_starting_loam_if_it_s_down(host):
    """Locked out, in a release install: loam's own `loam unlock`, as scripts/unlock.sh runs it in a checkout,
    asks nothing, so it needs no terminal (host.run gives it none)."""
    with_owner(host)
    with closing(db.connect(str(host.volume / "loam.db"))) as conn, conn:
        conn.execute("INSERT INTO login_attempt (at, ip, username, success) VALUES ('2026-11-24T00:00:00+00:00', '192.0.2.1', 'owner', 0)")
    (host.tmp / "state").write_text("stopped\n")

    result = host.run(host.loam / "unlock.sh")
    assert_ok(result, "lockouts cleared; log in again")
    assert "Healthy after" in result.stdout, result.stdout
    calls = host.docker_calls()
    assert calls.index(" up -d") < calls.index("docker exec loam loam unlock\n")
    with closing(sqlite3.connect(host.volume / "loam.db")) as conn:
        assert conn.execute("SELECT cleared FROM login_attempt").fetchall() == [(1,)]


# --- The scripts themselves -------------------------------------------------------------------------------------------

def shared(text: str) -> str:
    return re.search(r"^# --- The same lines in .*?^# --- The end of the lines they share ---$", text, re.S | re.M)[0]


@pytest.mark.parametrize("name", ["LOAM_ORCHESTRATOR_TOKEN", "LOAM_HTTPS"], ids=["replaced-last-line", "added"])
def test_env_set_leaves_env_as_it_was_when_it_cant_write_the_new_one(tmp_path, name):
    """A full disk while env_set writes .env anew (here a file size limit of 0): it fails, and .env is as it was, byte for
    byte, LOAM_TOTP_KEY in it. The line it replaces is the last one, where a failed write once went unseen and an empty
    .env took the key's one copy's place."""
    before = "LOAM_VERSION='2026.11.0'\nLOAM_TOTP_KEY='the-only-copy'\nLOAM_ORCHESTRATOR_TOKEN='loamorch_old'\n"
    (tmp_path / ".env").write_text(before)
    block = shared((INSTALL / "install.sh").read_text())
    # SIGXFSZ ignored, as a shell may inherit it: the write then fails with an error, as on a full disk, not a kill
    run = ["bash", "-c", 'trap "" XFSZ; set -euo pipefail; eval "$1"; cd "$2"; ulimit -f "$3"; env_set "$4" new', "env_set", block,
           str(tmp_path)]
    full = subprocess.run([*run, "0", name], capture_output=True, text=True, timeout=30)
    assert full.returncode != 0 and "couldn't write .env anew; it's unchanged" in full.stderr
    assert (tmp_path / ".env").read_text() == before
    ok = subprocess.run([*run, "unlimited", name], capture_output=True, text=True, timeout=30)
    assert ok.returncode == 0, ok.stderr
    expected = before.replace("LOAM_ORCHESTRATOR_TOKEN='loamorch_old'", "LOAM_ORCHESTRATOR_TOKEN='new'") \
        if name == "LOAM_ORCHESTRATOR_TOKEN" else before + "LOAM_HTTPS='new'\n"
    assert (tmp_path / ".env").read_text() == expected and stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600
    quoted = subprocess.run(["bash", "-c", 'set -euo pipefail; eval "$1"; cd "$2"; env_set LOAM_X "it\'s"', "env_set", block, str(tmp_path)],
                            capture_output=True, text=True, timeout=30)
    assert quoted.returncode != 0 and "LOAM_X can't hold a ' or a line break; .env is unchanged" in quoted.stderr


def test_sums_are_checked_with_sha256sum_where_there_is_no_shasum(tmp_path):
    """A Linux without perl's shasum: the shared block takes coreutils' sha256sum, which reads SHA256SUMS the same."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for tool in ("sha256sum", "awk", "basename"):  # what the block and summed need, and no shasum
        (tools / tool).symlink_to(shutil.which(tool))
    (tmp_path / "compose.yml").write_text("services: {}\n")
    sums = hashlib.sha256((tmp_path / 'compose.yml').read_bytes()).hexdigest() + '  compose.yml\n'
    (tmp_path / "SHA256SUMS").write_text(sums)
    block = shared((INSTALL / "install.sh").read_text())
    run = lambda: subprocess.run([shutil.which("bash"), "-c", 'set -euo pipefail; eval "$1"; echo "${SUMS[*]}"; summed "$2" compose.yml',
                                  "summed", block, str(tmp_path)], env={"PATH": str(tools)}, capture_output=True, text=True, timeout=30)
    ok = run()
    assert ok.returncode == 0 and ok.stdout == "sha256sum\n", ok.stderr
    (tmp_path / "compose.yml").write_text("services: {changed: true}\n")
    changed = run()
    assert changed.returncode != 0 and "compose.yml isn't the one loam's signed SHA256SUMS lists" in changed.stderr


def test_bounded_stops_a_command_that_runs_too_long(tmp_path):
    """No timeout on macOS: bounded watches the command in the background, and ends it (TERM) once its time is up, as
    signed does with cosign's pull and its check."""
    block = shared((INSTALL / "update.sh").read_text())
    run = lambda *args: subprocess.run(["bash", "-c", 'set -euo pipefail; eval "$1"; shift; bounded "$@" && echo done', "bounded", block, *args],
                                       capture_output=True, text=True, timeout=30)
    started = time.monotonic()
    slow = run("1", "sleep", "20")
    assert slow.returncode != 0 and "sleep 20 took more than 1 s; stopped." in slow.stderr and time.monotonic() - started < 10
    started = time.monotonic()  # one that ignores the TERM (docker on a stuck daemon) gets a KILL 5 s later
    deaf = run("1", "bash", "-c", 'trap "" TERM; while :; do sleep 0.1; done')
    assert deaf.returncode == 128 + signal.SIGKILL and "took more than 1 s; stopped." in deaf.stderr
    assert 5 < time.monotonic() - started < 15
    quick = run("5", "true")
    assert quick.returncode == 0 and quick.stdout == "done\n"
    failing = run("5", "false")
    assert failing.returncode != 0 and failing.stdout == ""


def test_the_scripts_share_their_helpers_word_for_word_and_follow_the_rules(host):
    """Each runs alone, from a release: no scripts/lib.sh beside it, so each carries the same helpers, kept equal here.
    Every flag has a --help line; each takes the stamp STAMP writes."""
    texts = {name: (INSTALL / name).read_text() for name in SCRIPTS}
    assert len({shared(text) for text in texts.values()}) == 1
    for name, text in texts.items():
        assert os.access(INSTALL / name, os.X_OK) and "\nset -euo pipefail\n" in text and "lib.sh\"" not in text, name
        assert text.count('\nREPO=""') == 1, name  # the repository's stamp
        result = host.run(INSTALL / name, "--help")
        assert result.returncode == 0 and "Usage:" in result.stdout, result.stderr
        for flag in set(re.findall(r"^\s+(--[a-z-]+)\)", text, re.M)) | set(re.findall(r"^\s+(?:--[a-z-]+ \| )*(--[a-z-]+)\)", text, re.M)):
            assert flag in result.stdout, (name, flag)
    assert texts["install.sh"].count('\nRELEASE=""') == 1
    # The watcher's own lines, the same in the two scripts that set it up and remove it (ADR 0070)
    watcher = re.search(r"^# One-click updates' watcher .*?\.plist$", texts["install.sh"], re.S | re.M)[0]
    assert watcher.count("\n") == 3 and watcher in texts["uninstall.sh"]
    stamped = (host.release(FIRST) / "install.sh").read_text()
    assert f'\nREPO="{OWNER_REPO}"' in stamped and f'\nRELEASE="{FIRST}"' in stamped
    assert "--connect-timeout" in shared(texts["install.sh"]) and "--max-time" in shared(texts["install.sh"])
