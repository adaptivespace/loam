"""SecretStore: Infisical by machine identity, environment fallback, loam's own store (ADR 0061), and redaction."""

import io
import logging
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace

import httpx
import pytest
from cryptography.fernet import Fernet, InvalidToken

from loam import db, secrets
from loam.config import Settings

INFISICAL = Settings(db_path=":memory:", infisical_url="http://infisical:8080", infisical_client_id="cid", infisical_client_secret="csecret",
                     infisical_project_id="proj")


class FakeInfisical:
    def __init__(self, values: dict[str, str], *, down=False, refuse=False):
        self.values, self.down, self.refuse = values, down, refuse
        self.logins = 0
        self.reads: list[dict] = []
        self.transport = httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        if request.url.path == "/api/v1/auth/universal-auth/login":
            self.logins += 1
            body = request.read()
            if self.refuse or b'"clientSecret":"csecret"' not in body:
                return httpx.Response(401, json={"message": "nope"})
            return httpx.Response(200, json={"accessToken": "tok", "expiresIn": 3600})
        if request.url.path.startswith("/api/v3/secrets/raw/"):
            self.reads.append(dict(request.url.params))
            if request.headers.get("authorization") != "Bearer tok":
                return httpx.Response(401)
            name = request.url.path.rsplit("/", 1)[1]
            if name not in self.values:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json={"secret": {"secretKey": name, "secretValue": self.values[name]}})
        return httpx.Response(500)


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())


def test_infisical_is_read_through_universal_auth_scoped_to_the_folder():
    fake = FakeInfisical({"OUTLOOK_ICS_URL": "https://example/feed?x=1"})
    store = secrets.SecretStore(INFISICAL, fake.transport)
    assert store.resolve("OUTLOOK_ICS_URL") == "https://example/feed?x=1"
    assert store.resolve("OUTLOOK_ICS_URL") == "https://example/feed?x=1"
    assert fake.logins == 1  # the access token is reused
    assert fake.reads[0] == {"workspaceId": "proj", "environment": "prod", "secretPath": "/loam/integrations"}
    assert store.resolve("MISSING") is None


def test_env_fallback_when_infisical_is_down_or_not_configured(monkeypatch, caplog):
    monkeypatch.setenv("FROM_ENV", "env-value-123")
    assert secrets.SecretStore(Settings(db_path=":memory:")).resolve("FROM_ENV") == "env-value-123"
    assert secrets.SecretStore(Settings(db_path=":memory:")).resolve("NOT_SET") is None
    fake = FakeInfisical({}, down=True)
    store = secrets.SecretStore(INFISICAL, fake.transport)
    with caplog.at_level(logging.WARNING):
        assert store.resolve("FROM_ENV") == "env-value-123"
    assert "Infisical unavailable" in caplog.text and "env-value-123" not in caplog.text
    with pytest.raises(secrets.Unavailable):
        store.resolve("NOT_SET")  # down and no fallback: the caller must know it's the store, not the name


def test_a_refused_identity_is_unavailable_not_not_found():
    store = secrets.SecretStore(INFISICAL, FakeInfisical({}, refuse=True).transport)
    with pytest.raises(secrets.Unavailable, match="refused the identity"):
        store.resolve("X")


@pytest.mark.parametrize("name", ["has space", "", "1starts-with-digit", "a-b", "../x", "x" * 129])
def test_invalid_names_are_refused_before_any_request(name):
    with pytest.raises(secrets.SecretError):
        secrets.SecretStore(Settings(db_path=":memory:")).resolve(name)


@pytest.mark.parametrize("name", ["LOAM_TOTP_KEY", "loam_totp_key", "loam_Token_Assistant", "INFISICAL_CLIENT_SECRET", "TITAN_TOTP_KEY"])
def test_loams_own_settings_are_never_resolved_even_when_set(monkeypatch, name):
    monkeypatch.setenv(name, "own-setting-value")
    fake = FakeInfisical({name: "own-setting-value"})
    for store in (secrets.SecretStore(Settings(db_path=":memory:")), secrets.SecretStore(INFISICAL, fake.transport)):
        with pytest.raises(secrets.SecretError, match="loam's own setting"):
            store.resolve(name)
    assert fake.logins == 0 and "own-setting-value" not in secrets._known
    monkeypatch.setenv("MY_LOAM_TOKEN", "ordinary-value")  # the prefix only: any other name still resolves
    assert secrets.SecretStore(Settings(db_path=":memory:")).resolve("MY_LOAM_TOKEN") == "ordinary-value"


def test_accessor_hands_out_only_its_own_references(monkeypatch):
    monkeypatch.setenv("A_URL", "https://a.example/secret-path")
    monkeypatch.setenv("B_URL", "https://b.example/other")
    acc = secrets.SecretAccessor(secrets.SecretStore(Settings(db_path=":memory:")), {"url": "A_URL"})
    assert acc.get("url") == "https://a.example/secret-path"
    with pytest.raises(secrets.SecretError, match="no secret reference"):
        acc.get("password")
    assert acc.check() == {"url": {"ref": "A_URL", "found": True, "error": None}}
    missing = secrets.SecretAccessor(secrets.SecretStore(Settings(db_path=":memory:")), {"url": "NOPE_URL"})
    with pytest.raises(secrets.SecretError, match="NOPE_URL not found in the environment"):
        missing.get("url")
    assert missing.check()["url"] == {"ref": "NOPE_URL", "found": False, "error": "NOPE_URL not found"}


def test_values_handed_out_are_scrubbed_from_logs(monkeypatch, caplog):
    secrets.install_redaction()
    monkeypatch.setenv("TOKEN_URL", "https://cal.example/feed?token=abcdef123456")
    secrets.SecretAccessor(secrets.SecretStore(Settings(db_path=":memory:")), {"url": "TOKEN_URL"}).get("url")
    log = logging.getLogger("loam")
    with caplog.at_level(logging.INFO, logger="loam"):
        log.info("fetching %s failed", "https://cal.example/feed?token=abcdef123456")
        log.info("encoded %s", "https%3A%2F%2Fcal.example%2Ffeed%3Ftoken%3Dabcdef123456")
    assert "abcdef123456" not in caplog.text and caplog.text.count("[redacted]") == 2
    assert secrets.scrub("x https://cal.example/feed?token=abcdef123456 y") == "x [redacted] y"
    assert secrets.scrub("nothing here") == "nothing here"



def test_a_login_refreshed_10000_times_keeps_the_scrub_set_bounded_and_every_token_that_works_scrubbed(monkeypatch):
    """Every refreshed token joined the set for good. A held login's are transient now: the access token until
    its expiry (and a day), the rest a day after they were last seen; static secrets stay; bounded by time alone."""
    from datetime import UTC, datetime, timedelta

    from loam import logins
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})
    clock = {"t": datetime(2026, 11, 1, tzinfo=UTC).timestamp()}
    monkeypatch.setattr(secrets, "_now", lambda: clock["t"])
    secrets.remember("static-infisical-secret-0001")
    previous = None
    for n in range(10_000):  # every 5 minutes for about five weeks
        now = datetime.fromtimestamp(clock["t"], UTC)
        login = {"access": f"access-token-{n:06d}-xyz", "refresh": f"refresh-token-{n:06d}-xyz", "expires_at": (now + timedelta(hours=1)).isoformat()}
        logins.remember_all(login)
        if n % 1000 == 0:
            assert "[redacted]" == secrets.scrub(login["access"]) == secrets.scrub(login["refresh"])
        previous, clock["t"] = login, clock["t"] + 300
    assert len(secrets._transient) <= 600  # about a day of them (an access token: its hour and a day), by time alone
    text = f"{previous['access']} {previous['refresh']} static-infisical-secret-0001"
    assert secrets.scrub(text) == "[redacted] [redacted] [redacted]"  # the latest login, spent or not, and the static one
    assert secrets.scrub("access-token-000001-xyz") == "access-token-000001-xyz"  # weeks past its expiry: gone from the set
    before = secrets._order[1]
    secrets.scrub("nothing secret here")
    assert secrets._order[1] is before  # nothing changed: not sorted again


def test_a_value_made_static_never_leaves_and_a_moved_on_time_doesnt_sort_again(monkeypatch):
    monkeypatch.setattr(secrets, "_known", set())
    monkeypatch.setattr(secrets, "_transient", {})
    secrets.remember("value-long-enough-020", until=secrets._now() + 10)
    secrets.scrub("x")
    before = secrets._order[1]
    secrets.remember("value-long-enough-020", until=secrets._now() + 1000)  # its time moves on: the same values
    secrets.scrub("x")
    assert secrets._order[1] is before
    secrets.remember("value-long-enough-020")  # made static: never leaves, and no longer transient
    assert "value-long-enough-020" in secrets._known and "value-long-enough-020" not in secrets._transient


def test_scrub_partial_drops_a_tail_that_starts_a_secret(monkeypatch):
    """A chat reply being written can stop part-way through a secret, where the whole-value replace can't see it."""
    monkeypatch.setattr(secrets, "_known", {"sk-ant-oat01-" + "c" * 40, "short-12"})
    monkeypatch.setattr(secrets, "_transient", {})
    token = "sk-ant-oat01-" + "c" * 40
    assert secrets.scrub_partial(f"Here: {token[:20]}") == "Here: "
    assert secrets.scrub_partial(f"Here: {token} done") == "Here: [redacted] done"
    assert secrets.scrub_partial("ends in sk-ant-") == "ends in sk-ant-"  # 7 characters: too short to cut
    assert secrets.scrub_partial("ends in sk-ant-o") == "ends in "  # 8
    assert secrets.scrub_partial("ends in short-12") == "ends in [redacted]"  # the whole value is the scrub's
    assert secrets.scrub_partial("nothing secret here") == "nothing secret here"


# --- loam's own store (ADR 0061) -----------------------------------------------------------------


@pytest.fixture
def kept(tmp_path):
    """A migrated database and its store: Settings with a key, the Stored, and a connection."""
    with closing(db.connect(str(tmp_path / "loam.db"))) as conn:
        db.migrate(conn)
        settings = Settings(db_path=str(tmp_path / "loam.db"), totp_key=Fernet.generate_key().decode())
        yield settings, secrets.Stored.of(settings), conn


def put(conn, stored, **values):
    secrets.write(conn, stored, values, [], "127.0.0.1", "0123456789abcdef")


def test_a_saved_value_is_sealed_anew_each_time_and_bound_to_its_name(kept):
    settings, stored, conn = kept
    one, two = (stored.seal("CAL_URL", "https://cal.example/feed?token=abc123") for _ in range(2))
    assert one != two and one.startswith("v1.") and "abc123" not in one
    assert stored.open("CAL_URL", one) == "https://cal.example/feed?token=abc123"
    with pytest.raises(secrets.SecretError, match="^OTHER_URL is saved in loam but can't be read") as refused:
        stored.open("OTHER_URL", one)  # a value moved to another name's row
    assert "abc123" not in str(refused.value)
    with pytest.raises(InvalidToken):
        Fernet(settings.totp_key).decrypt(one.encode())  # a key of its own, not LOAM_TOTP_KEY's Fernet halves


def test_another_key_reads_nothing_and_says_so(kept):
    settings, stored, conn = kept
    put(conn, stored, CAL_URL="https://cal.example/feed?token=abc123")
    assert secrets.listing(conn, stored)[0]["readable"] is True
    other = secrets.Stored(settings.db_path, Fernet.generate_key().decode())
    assert secrets.listing(conn, other)[0]["readable"] is False
    with pytest.raises(secrets.SecretError, match="save it again"):
        secrets.SecretStore(settings, stored=other).resolve("CAL_URL")


def test_the_store_answers_after_infisical_and_the_environment_and_never_in_infisicals_place(kept, monkeypatch):
    settings, stored, conn = kept
    put(conn, stored, IN_ALL="from-loams-store", ONLY_HERE="only-in-loams-store")
    monkeypatch.setenv("IN_ALL", "from-the-environment")
    infisical = replace(INFISICAL, db_path=settings.db_path, totp_key=settings.totp_key)
    assert secrets.SecretStore(infisical, FakeInfisical({"IN_ALL": "from-infisical"}).transport).resolve("IN_ALL") == "from-infisical"
    assert secrets.SecretStore(settings).resolve("IN_ALL") == "from-the-environment"
    assert secrets.SecretStore(infisical, FakeInfisical({}).transport).resolve("ONLY_HERE") == "only-in-loams-store"  # Infisical: 404
    asked = []
    down = secrets.SecretStore(infisical, FakeInfisical({}, down=True).transport, stored=asked.append)
    with pytest.raises(secrets.Unavailable):
        down.resolve("ONLY_HERE")  # Infisical can't say: never a value it may have replaced since
    assert asked == []
    # The owner's instance has no rows: every answer as before, the store asked only for a name found nowhere.
    assert secrets.SecretStore(settings, stored=asked.append).resolve("NOT_ANYWHERE") is None
    assert asked == ["NOT_ANYWHERE"]
    assert secrets.SecretStore(Settings(db_path=":memory:")).stored is None  # no key (the orchestrator): no store


def test_elsewhere_never_reads_the_store_or_remembers(kept, monkeypatch):
    settings, stored, conn = kept
    put(conn, stored, MINE="value-in-loams-store")
    monkeypatch.setenv("IN_ENV", "value-in-the-environment")
    infisical = replace(INFISICAL, db_path=settings.db_path, totp_key=settings.totp_key)
    store = secrets.SecretStore(infisical, FakeInfisical({"IN_INF": "value-in-infisical"}).transport)
    assert (store.elsewhere("MINE"), store.elsewhere("IN_ENV"), store.elsewhere("IN_INF")) == (None, "the environment", "Infisical")
    assert secrets._known == set()
    with pytest.raises(secrets.Unavailable):
        secrets.SecretStore(infisical, FakeInfisical({}, down=True).transport).elsewhere("MINE")


def test_a_lookup_works_from_another_thread(kept):
    settings, stored, conn = kept
    put(conn, stored, CAL_URL="https://cal.example/feed?token=abc123")
    got = []
    thread = threading.Thread(target=lambda: got.append(secrets.SecretStore(settings).resolve("CAL_URL")))
    thread.start()
    thread.join()
    assert got == ["https://cal.example/feed?token=abc123"]


def test_the_audit_is_kept_a_year_and_only_the_purge_deletes(kept):
    settings, stored, conn = kept
    put(conn, stored, CAL_URL="https://cal.example/feed?token=abc123")
    with conn:
        conn.execute("INSERT INTO secret_log (at, secret_id, name, action) VALUES ('2000-01-01T00:00:00.000Z', 9, 'OLD', 'saved')")
    for sql in ("UPDATE secret_log SET name = 'X'", "DELETE FROM secret_log WHERE name = 'CAL_URL'"):
        with pytest.raises(sqlite3.IntegrityError), conn:
            conn.execute(sql)
    secrets.purge(conn)
    assert [r["name"] for r in conn.execute("SELECT name FROM secret_log")] == ["CAL_URL"]


def test_a_traceback_is_scrubbed_through_a_child_logger_and_uvicorns(monkeypatch):
    """ADR 0061: the filter sits on the handlers that write records out, and scrubs the traceback and the stack too."""
    monkeypatch.setattr(secrets, "_transient", {})
    out = io.StringIO()
    handler = logging.StreamHandler(out)  # installed before install_redaction, as basicConfig's and uvicorn's are
    for name in ("", "uvicorn"):
        monkeypatch.setattr(logging.getLogger(name), "handlers", [*logging.getLogger(name).handlers, handler])
    monkeypatch.setattr(logging.getLogger("uvicorn"), "propagate", False)
    secrets.install_redaction()
    secrets.remember("canary-value-in-a-traceback")
    for name in ("loam.somewhere", "uvicorn.error"):
        try:
            raise ValueError("it held canary-value-in-a-traceback")
        except ValueError:
            logging.getLogger(name).exception("failed with canary-value-in-a-traceback")
        logging.getLogger(name).warning("here: canary-value-in-a-traceback", stack_info=True)
    text = out.getvalue()
    assert "canary-value-in-a-traceback" not in text and "Traceback" in text and "Stack (most recent call last)" in text
    assert text.count("failed with [redacted]") == 2 and text.count("ValueError: it held [redacted]") == 2


@pytest.mark.parametrize("key", ["too-short", "not base64 at all!", "QUFB" * 10])  # the last: 30 bytes, not 32
def test_a_malformed_key_stops_the_start_in_plain_words(tmp_path, key):
    from loam.app import create_app
    with pytest.raises(RuntimeError, match="^LOAM_TOTP_KEY is missing or invalid"):
        create_app(Settings(db_path=str(tmp_path / "loam.db"), totp_key=key, scheduler=False))
