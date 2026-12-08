"""loam.serve: the container's command. LOAM_HTTPS off runs uvicorn as before; internal and auto put Caddy in
front of it, in one container that stops when either one stops."""

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from loam import serve

ROOT = Path(__file__).resolve().parent.parent


def test_off_is_uvicorn_as_the_image_ran_it_before(monkeypatch):
    for name in ("LOAM_HTTPS", "LOAM_PUBLIC_URL", "LOAM_TRUSTED_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOAM_TRUSTED_PROXY", "traefik.edge")  # a proxy of yours, as with off it's yours to set
    ran = []
    monkeypatch.setattr(os, "execvp", lambda file, args: ran.append((file, args)) or sys.exit(0))
    for mode in ("", "off"):
        monkeypatch.setenv("LOAM_HTTPS", mode)
        with pytest.raises(SystemExit):
            serve.main()
    before = ["uvicorn", "--factory", "loam.app:create_app", "--host", "0.0.0.0", "--port", "8484", "--no-server-header",
              "--no-proxy-headers", "--no-access-log", "--timeout-graceful-shutdown", "5"]  # the Dockerfile's CMD until a later change
    assert ran == [("uvicorn", before)] * 2
    assert os.environ["LOAM_TRUSTED_PROXY"] == "traefik.edge"
    assert 'CMD ["python", "-m", "loam.serve"]' in (ROOT / "Dockerfile").read_text()


@pytest.mark.parametrize(("env", "error"), [
    ({"LOAM_HTTPS": "on"}, "LOAM_HTTPS='on' isn't one of off, internal, auto"),
    ({"LOAM_HTTPS": "internal"}, "needs LOAM_PUBLIC_URL to be https:// and a name or address, with no port, e.g. https://loam.example.com; it is 'not set'"),
    ({"LOAM_HTTPS": "auto", "LOAM_PUBLIC_URL": "http://loam.example.com"}, "it is 'http://loam.example.com'"),
    ({"LOAM_HTTPS": "internal", "LOAM_PUBLIC_URL": "https://192.168.1.20:8443"}, "it is 'https://192.168.1.20:8443'"),
    ({"LOAM_HTTPS": "auto", "LOAM_PUBLIC_URL": "https://loam.example.com/loam"}, "isn't an address like https://loam.example.com"),
    ({"LOAM_HTTPS": "auto", "LOAM_PUBLIC_URL": "https://loam.example.com", "LOAM_TRUSTED_PROXY": "traefik.edge"},
     "LOAM_TRUSTED_PROXY='traefik.edge' is for a proxy of yours, with LOAM_HTTPS=off"),
    ({"LOAM_HTTPS": "internal", "LOAM_PUBLIC_URL": "https://loam.local", "LOAM_TRUSTED_PROXY": "127.0.0.1,cloudflare"},
     "LOAM_TRUSTED_PROXY='127.0.0.1,cloudflare' is for a proxy of yours"),  # Caddy's address, but Cloudflare's header
    *[({"LOAM_HTTPS": "auto", "LOAM_PUBLIC_URL": f"https://{host}"},
       f"LOAM_HTTPS=auto needs a public domain, which Let's Encrypt can check; '{host}' is an address, or a name on your"
       " own network: use LOAM_HTTPS=internal for it")
      for host in ("192.168.1.20", "[fd7a::1]", "loam", "loam.local", "loam.LAN", "nas.internal", "loam.home.arpa", "loam.localhost")],
])
def test_a_mode_it_cant_serve_stops_the_start_saying_why(monkeypatch, env, error):
    for name in ("LOAM_HTTPS", "LOAM_PUBLIC_URL", "LOAM_TRUSTED_PROXY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(os, "execvp", lambda *_: pytest.fail("started uvicorn"))
    monkeypatch.setattr(serve, "supervise", lambda *_: pytest.fail("started Caddy"))
    with pytest.raises(SystemExit) as stopped:
        serve.main()
    assert error in str(stopped.value.code)


def test_with_caddy_uvicorn_trusts_only_caddy_and_caddy_gets_the_site(monkeypatch, tmp_path):
    monkeypatch.setenv("LOAM_HTTPS", "internal")
    monkeypatch.setenv("LOAM_PUBLIC_URL", "https://192.168.1.20/")
    monkeypatch.delenv("LOAM_TRUSTED_PROXY", raising=False)
    monkeypatch.setattr(serve, "CADDYFILE", str(tmp_path / "Caddyfile"))
    (tmp_path / "Caddyfile").write_text("an older start's")
    started = []
    monkeypatch.setattr(serve, "supervise", lambda commands: started.append(commands) or 0)
    assert serve.main() == 0
    [[(caddy, caddy_env), (uvicorn, uvicorn_env)]] = started
    assert caddy == ["caddy", "run", "--config", str(tmp_path / "Caddyfile"), "--adapter", "caddyfile"]
    assert uvicorn == serve.UVICORN
    assert uvicorn_env["LOAM_TRUSTED_PROXY"] == "127.0.0.1" and "LOAM_TRUSTED_PROXY" not in caddy_env
    assert caddy_env["XDG_DATA_HOME"] == caddy_env["XDG_CONFIG_HOME"] == "/data"  # Caddy's own folder: /data/caddy
    assert (tmp_path / "Caddyfile").read_text() == serve.caddyfile("internal", "192.168.1.20")
    assert list(tmp_path.iterdir()) == [tmp_path / "Caddyfile"]  # the one file, written anew
    assert serve.site("auto", "https://loam.example.com") == "loam.example.com"


def test_caddy_adds_hsts_in_auto_only_drops_its_own_headers_and_cf_connecting_ip():
    internal, auto = serve.caddyfile("internal", "loam.local"), serve.caddyfile("auto", "loam.example.com")
    assert "\ttls internal\n" in internal and "tls" not in auto.replace("default_sni", "")
    assert "Strict-Transport-Security" not in internal and '\theader Strict-Transport-Security "max-age=31536000"\n' in auto
    for config, host in ((internal, "loam.local"), (auto, "loam.example.com")):
        assert f"\ndefault_sni {host}\n" in config.replace("\t", "") and f"\n{host} {{\n" in config
        assert "\theader {\n\t\t-Server\n\t\t-Via\n\t}\n" in config and "header_up -CF-Connecting-IP" in config
        assert "reverse_proxy 127.0.0.1:8484 {" in config and "storage file_system /data/caddy" in config
        assert "admin off" in config and "protocols h1 h2\n" in config
    assert "\n[fd7a::1] {\n" in serve.caddyfile("internal", serve.site("internal", "https://[fd7a::1]"))


@pytest.mark.skipif(not shutil.which("caddy"), reason="Caddy isn't installed; the image has it")
@pytest.mark.parametrize("mode", ["internal", "auto"])
def test_caddy_reads_the_configuration_as_written(tmp_path, mode):
    config = tmp_path / "Caddyfile"
    config.write_text(serve.caddyfile(mode, "loam.example.com"))
    result = subprocess.run(["caddy", "adapt", "--config", str(config), "--adapter", "caddyfile"], capture_output=True, text=True)
    assert result.returncode == 0 and "not formatted" not in result.stderr, result.stderr


STAND_IN = """
import os, pathlib, signal, sys, time
name, kind = sys.argv[1:3]
def stop(*_):
    pathlib.Path(name + ".stopped").write_text("TERM")
    sys.exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if kind == "stubborn" else stop)
if kind == "orphaning":  # a grandchild that outlives its parent, so it becomes the reaper's, and then ends
    middle = os.fork()
    if middle == 0:
        orphan = os.fork()
        if orphan == 0:
            time.sleep(0.3)
            os._exit(0)
        pathlib.Path("orphan.pid").write_text(str(orphan))  # before the stand-in notes its own pid, which the test waits for
        os._exit(0)
    os.waitpid(middle, 0)
pathlib.Path(name + ".pid").write_text(str(os.getpid()))
time.sleep(60)
"""

SUPERVISED = """
import ctypes, sys
from loam import serve
serve.STOP_WAIT = float(sys.argv[2])
if sys.argv[3] == "reaper" and ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
    sys.exit(99)
child = [sys.executable, "-c", sys.argv[1]]
sys.exit(serve.supervise([(child + ["caddy", sys.argv[4]], {}), (child + ["uvicorn", "plain"], {})]))
"""


def supervised(tmp_path, caddy="plain", stop_wait=8.0, reaper=False) -> subprocess.Popen:
    """serve.supervise in a process of its own (a subreaper, as PID 1 is, with reaper), with two stand-ins that note
    their pid and a SIGTERM they got. caddy: "stubborn" ignores SIGTERM; "orphaning" leaves an orphan first."""
    proc = subprocess.Popen([sys.executable, "-c", SUPERVISED, STAND_IN, str(stop_wait), "reaper" if reaper else "-", caddy],
                            cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT)}, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 20
    while not all((tmp_path / f"{n}.pid").exists() for n in ("caddy", "uvicorn")):
        if proc.poll() == 99:
            pytest.skip("prctl(PR_SET_CHILD_SUBREAPER) isn't allowed here")
        assert time.monotonic() < deadline and proc.poll() is None, "the stand-ins didn't start"
        time.sleep(0.05)
    return proc


def gone(pid: int) -> bool:
    """No such process, not even a zombie waiting for its parent to reap it (a zombie still takes a signal)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.mark.parametrize("killed", ["caddy", "uvicorn"])
def test_when_either_one_dies_the_other_is_stopped_and_it_exits_non_zero(tmp_path, killed):
    proc = supervised(tmp_path)
    other = "uvicorn" if killed == "caddy" else "caddy"
    os.kill(int((tmp_path / f"{killed}.pid").read_text()), signal.SIGKILL)
    assert proc.wait(timeout=15) == 1
    assert (tmp_path / f"{other}.stopped").read_text() == "TERM" and gone(int((tmp_path / f"{other}.pid").read_text()))
    assert re.search(r"loam.serve: \S*python\S* stopped \(exit -9\); stopping the rest", proc.stderr.read())


def test_a_stop_reaches_both_and_it_exits_zero(tmp_path):
    proc = supervised(tmp_path)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=15) == 0
    for name in ("caddy", "uvicorn"):
        assert (tmp_path / f"{name}.stopped").read_text() == "TERM"
    assert "stopped (exit" not in proc.stderr.read()


def test_one_that_ignores_sigterm_is_killed_after_stop_wait(tmp_path):
    proc = supervised(tmp_path, caddy="stubborn", stop_wait=1)
    os.kill(int((tmp_path / "uvicorn.pid").read_text()), signal.SIGKILL)
    started = time.monotonic()
    assert proc.wait(timeout=15) == 1
    assert 1 <= time.monotonic() - started < 1 + 2  # STOP_WAIT, then SIGKILL
    assert not (tmp_path / "caddy.stopped").exists() and gone(int((tmp_path / "caddy.pid").read_text()))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="a subreaper is Linux's (prctl), as PID 1 is a container's")
def test_as_pid_1_it_reaps_the_orphans_the_container_leaves(tmp_path):
    """PID 1 inherits every orphan in the container; a subreaper does in its own tree. One that ends must not stay a
    zombie, and the two commands keep running meanwhile."""
    proc = supervised(tmp_path, caddy="orphaning", reaper=True)
    orphan = int((tmp_path / "orphan.pid").read_text())
    deadline = time.monotonic() + 10
    while not gone(orphan):
        assert time.monotonic() < deadline, "the orphan stayed a zombie"
        time.sleep(0.05)
    assert proc.poll() is None
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=15) == 0
