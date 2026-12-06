import re
import socketserver
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime

import pyotp
import pytest
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from loam import auth, db
from loam.app import create_app
from loam.config import Settings

BASE = "https://testserver"  # __Host- cookies are Secure, so the client must speak https
PASSWORD = "correct horse battery"
PUBLIC_URL = "https://loam.example.com"  # LOAM_PUBLIC_URL: the briefing's links and Granola's redirect; the UIDs' domain
TIMEZONE = "Europe/Berlin"  # LOAM_TIMEZONE: the tests' loam's, and (as FAKE_TIMEZONE) tests/fake_bin's container's


def pytest_addoption(parser):
    parser.addoption("--shard", metavar="I/N", help="run only the I-th of N about equal parts of the tests, as "
                     "Playwright's --shard does its specs: CI runs them as N jobs side by side (gate.yml)")


def pytest_collection_modifyitems(config, items):
    """--shard=I/N keeps every N-th test from the I-th: the parts are about the same size, and together every test once.
    Each process collects the same tests in the same order, so each of xdist's workers keeps the same part."""
    if not (shard := config.getoption("shard")):
        return
    parts = re.fullmatch(r"([1-9][0-9]*)/([1-9][0-9]*)", shard)
    if not parts or int(parts[1]) > int(parts[2]):
        raise pytest.UsageError(f"--shard={shard}: I/N, from 1/N to N/N, e.g. --shard=2/3")
    i, n = int(parts[1]), int(parts[2])
    config.hook.pytest_deselected(items=[item for k, item in enumerate(items) if k % n != i - 1])
    items[:] = items[i - 1::n]


def rewind(conn: sqlite3.Connection, number: int) -> None:
    """The migrations numbered above `number` forgotten, as on a database from before them: the test undoes their schema
    itself, then `db.migrate(conn, upto=…)` applies them again. user_version follows, as the highest left."""
    with db.write(conn):
        conn.execute("DELETE FROM schema_migration WHERE CAST(substr(name, 1, 4) AS INTEGER) > ?", (number,))
        conn.execute(f"PRAGMA user_version = {number}")


@pytest.fixture(autouse=True)
def cheap_argon2(monkeypatch):
    # Production keeps argon2-cffi defaults; tests hash often, so use minimal cost here.
    monkeypatch.setattr(auth, "hasher", PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1))


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=str(tmp_path / "loam.db"), totp_key=Fernet.generate_key().decode(), scheduler=False,
                    env_timezone=TIMEZONE, public_url=PUBLIC_URL)


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    """Anonymous client. Sends a same-origin Origin header like a browser would."""
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as c:
        yield c


@pytest.fixture
def owner(client, app, monkeypatch):
    """Run first-time setup; returns the client logged in, with the CSRF header set, the TOTP secret, and `code()`."""
    owner = set_up(client, app)
    owner.code = authenticator(app, owner.totp_secret, monkeypatch)
    return owner


def authenticator(app, secret: str, monkeypatch):
    """code() → a fresh 6-digit code, for a change that asks for one (ADR 0052, ADR 0061): auth's clock moved on to the
    step after the last one used, as each step is taken once, so a test makes one such change after another without
    waiting 30 s. Until the first, auth's clock is left as it is; from then on it's never behind the code's step."""
    floor = None

    def code() -> str:
        nonlocal floor
        if floor is None:
            clock, floor = auth._now, auth._now()
            monkeypatch.setattr(auth, "_now", lambda: max(clock(), floor))
        with closing(db.connect(app.state.settings.db_path)) as conn:
            last = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
        floor = max(auth._now(), datetime.fromtimestamp((last + 1) * 30, UTC))
        return pyotp.TOTP(secret).at(floor)
    return code


def setup_token(app) -> str:
    """A fresh setup link's token, as `loam setup-link` makes one: it replaces the one the start logged."""
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return auth.new_setup_token(conn)


def set_up(client, app):
    """`owner`'s first-time setup, for a fixture of a wider scope (tests/test_budget.py)."""
    token = setup_token(app)
    start = client.post("/ui/api/auth/setup/start", json={"token": token, "username": "owner", "password": PASSWORD})
    assert start.status_code == 200, start.text
    secret = pyotp.parse_uri(start.json()["totp_uri"]).secret
    finish = client.post("/ui/api/auth/setup/finish", json={"token": token, "code": pyotp.TOTP(secret).now()})
    assert finish.status_code == 200, finish.text
    client.headers["X-CSRF-Token"] = finish.json()["csrf_token"]
    client.totp_secret = secret
    client.recovery_codes = finish.json()["recovery_codes"]  # shown once (ADR 0052)
    return client


def cleared(owner, body: dict, agent_id: int | None = None) -> dict:
    """An agent's body (a new one's, or with `agent_id` a change to that one) at the clearance what it reads needs (ADR
    0066), with a fresh code: `private` with contacts, `restricted` with all goals or your reading library, and `standard`
    with none of them, as an agent that read nothing private was before levels: unrestricted, handed no profile; raised
    to what the accounts and vaults its grants reach are, and kept where its GitHub grants reach anything. A body that
    says its clearance keeps it."""
    order = ("standard", "restricted", "private")
    now = owner.get(f"/ui/api/agents/{agent_id}").json() if agent_id is not None else {}
    held = set(body.get("scopes", now.get("scopes", [])))
    need = ["private" if "contacts" in held else "restricted" if held & {"read", "reading"} else "standard"]
    for g in body.get("grants", now.get("grants", [])):
        if (r := owner.get(f"/ui/api/accounts/{g['account_id']}")).status_code == 200:
            need.append(r.json()["level"])
    vaults = {v["id"]: v["source_level"] for v in owner.get("/ui/api/vaults").json().get("vaults", [])}
    need += [vaults[g["vault_id"]] for g in body.get("vault_grants", now.get("vault_grants", [])) if g["vault_id"] in vaults]
    if body.get("github_grants", now.get("github_grants")):
        need.append(now.get("clearance", "restricted"))
    return body | {"clearance": body.get("clearance") or max(need, key=order.index), "code": owner.code()}


@pytest.fixture
def mint(owner):
    """mint(name, *scopes) → a new agent with those scopes (default read and write) and a token issued for it,
    as the owner gets it once: {"id", "agent_id", "prefix", "token", …}."""
    def make(name: str = "assistant", *scopes: str) -> dict:
        agent = owner.post("/ui/api/agents", json=cleared(owner, {"name": name, "scopes": list(scopes or ("read", "write"))}))
        assert agent.status_code == 201, agent.text
        issued = owner.post(f"/ui/api/agents/{agent.json()['id']}/tokens")
        assert issued.status_code == 201, issued.text
        return issued.json()
    return make


@pytest.fixture
def refusing_proxy():
    """An HTTPS proxy's URL that answers every CONNECT with 403, as the runner's egress proxy (Squid) does a host it
    doesn't let through."""
    class Refuse(socketserver.StreamRequestHandler):
        def handle(self):
            while self.rfile.readline().strip():
                pass
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Refuse) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_address[1]}"
        server.shutdown()
