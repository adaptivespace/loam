"""The e2e server's own routes (web/e2e/server.py), each in a process of its own: importing the server starts its fakes
and sets its environment and globals for good, which no other test may share."""

import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

E2E = Path(__file__).resolve().parents[1] / "web" / "e2e"

LIBRARY_GONE = f"""
import sys
sys.path.insert(0, {str(E2E)!r})
import server
from loam.integrations import store

real, held = store.delete_integration, []

def delete_integration(conn, integration_id):  # is the library's run lock held as it goes?
    held.append(server.app.state.scheduler.is_running(integration_id))
    real(conn, integration_id)

store.delete_integration = delete_integration
server.library_document({{"title": "Opened as the spec ended", "html": "<p>Its text.</p>"}})
assert server.library_gone().status_code == 204
assert held == [True], held
"""


def test_the_library_cleanup_deletes_it_under_its_run_lock(tmp_path):
    """DELETE /e2e/library takes the library's run lock, as the owner's delete of an integration does. An open
    (POST …/opened) looks its document up again under that lock before it writes, so it either finishes first or finds
    the document gone (404): never an item written for a source deleted meanwhile (500, FOREIGN KEY)."""
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "LOAM_DB": str(tmp_path / "loam.db"),
           "LOAM_TOTP_KEY": Fernet.generate_key().decode(), "LOAM_SCHEDULER": "0"}
    done = subprocess.run([sys.executable, "-c", LIBRARY_GONE], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
