"""The IMAP contract (tests/imap_contract.py) against a real Dovecot, the image scripts/imap-contract-check.sh pins.
Skipped where Docker isn't available; on the Docker host, that script runs the same check in loam's image."""

import re
import secrets
import shutil
import socket
import ssl
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

import imap_contract
from fake_imap import certs
from fake_mail import world
from loam.integrations import imap_smtp

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "imap-contract-check.sh"
IMAGE = re.search(r"^DOVECOT_IMAGE=(\S+)", SCRIPT.read_text(), re.M)[1]  # one pin, the script's


def docker() -> bool:
    return bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker(), reason="Docker isn't available here; scripts/imap-contract-check.sh runs this on the Docker host")


@pytest.fixture(scope="module")
def dovecot(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dovecot-ssl")
    folder.chmod(0o755)
    ca, crt, key = certs()
    for src, name in ((crt, "tls.crt"), (key, "tls.key")):
        shutil.copyfile(src, folder / name)
        (folder / name).chmod(0o644)
    password = secrets.token_urlsafe(18)
    env = folder / "dovecot.env"
    env.write_text(f"USER_PASSWORD={{PLAIN}}{password}\n")
    name = f"loam-imap-test-{secrets.token_hex(4)}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--env-file", str(env), "-v", f"{folder}:/etc/dovecot/ssl:ro",
                    "-p", "127.0.0.1::31993", "-p", "127.0.0.1::31143", IMAGE], check=True, capture_output=True)
    try:
        ports = {p: int(subprocess.run(["docker", "port", name, str(p)], check=True, capture_output=True, text=True).stdout.split(":")[-1])
                 for p in (31993, 31143)}
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", ports[31993]), 1).close()
                break
            except OSError:
                time.sleep(0.5)
        yield {"tls": ports[31993], "starttls": ports[31143], "password": password, "ca": ca}
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.mark.parametrize("tls", ["tls", "starttls"])
def test_the_imap_contract_holds_against_dovecot(dovecot, tls, monkeypatch):
    monkeypatch.setattr(imap_smtp, "tls_context", lambda: ssl.create_default_context(cafile=dovecot["ca"]))
    monkeypatch.setattr(imap_smtp, "dns", world())
    ctx = imap_contract.make_ctx("localhost", dovecot[tls], tls, "loam", dovecot["password"], datetime.now(UTC))
    box = imap_contract.ImapMailbox("localhost", dovecot[tls], tls, "loam", dovecot["password"], imap_smtp.tls_context())
    sent = imap_contract.run(box, ctx, step=lambda s: None)
    assert "EXAMINE" in sent and "SELECT" not in sent
