"""SecretStore: integration secrets by reference, from Infisical, then the environment, then loam's own store.

loam stores only references such as OUTLOOK_ICS_URL. Values are resolved when a sync runs, handed to one
integration at a time through a SecretAccessor, and never written to the API or the logs: every value handed out is
remembered, and `scrub` removes it from any text that is logged or stored.

loam's own store (`Stored`, ADR 0061) holds the values the owner saved in the browser, in `stored_secret`, encrypted with
AES-256-GCM under a key derived from LOAM_TOTP_KEY (HKDF, "loam stored_secret v1"), the secret's name its associated
data. The key is never in the database, so neither is a usable value. It's write-only: loam.secrets_api saves, replaces
and removes, each with a fresh 6-digit code, and answers names only; `secret_log` is the audit, by name.
`destination_log` audits the same gate on where integrations send their secrets (loam.integrations.api, loam.gateway,
loam.reader_inbox), by integration and field names.
"""

import base64
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from urllib.parse import quote

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from loam import db
from loam.config import Settings

log = logging.getLogger("loam")

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
# loam's own settings (.env, Infisical's identity), and TITAN_, their names before the rename: never an integration's secret
OWN = ("LOAM_", "INFISICAL_", "TITAN_")
CLAUDE_TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"  # the variable Claude Code reads, and the secret's name wherever it's stored
ANTHROPIC_KEY = "ANTHROPIC_API_KEY"  # an Anthropic API key: what Claude Code reads, and the name it's stored under
OPENROUTER_KEY = "OPENROUTER_API_KEY"  # an OpenRouter key: what OpenCode reads for its openrouter provider, and its name here
REDACTED = "[redacted]"
MIN_SCRUB_LEN = 6  # shorter values would redact ordinary words; no real secret is that short
HTTP_TIMEOUT = 10.0
TOKEN_SLACK = 30  # seconds before expiry at which the access token is renewed


class SecretError(Exception):
    """A reference that can't be resolved: the name is invalid or the secret store is unreachable."""


def reserved(name: str) -> str | None:
    """Why `name` can't be a secret reference, when it's one of loam's own settings; else None."""
    return f"{name} is loam's own setting, not a secret an integration can use" if name.upper().startswith(OWN) else None


class Unavailable(SecretError):
    """Infisical could not be reached or refused the identity."""


# --- redaction -------------------------------------------------------------------------------------------------

# Two kinds of value. Static ones (Infisical's, the environment's) are scrubbed for as long as the process runs.
# A held login's (an access or refresh token, a sign-in's state or code) is transient: kept until `until` (epoch
# seconds), which every use of the login moves on again (loam.logins.remember_all), so a current token is always
# scrubbed, and a spent access token until it can no longer work (its expiry, and a day). A spent refresh token leaves a
# day after it was last seen, whether or not its provider would still take it: loam no longer holds it, so nothing loam
# logs or answers can contain it. That bounds the set by time: a login refreshed every few minutes for months keeps about
# a day of tokens, never more.
_known: set[str] = set()
_transient: dict[str, float] = {}
_known_lock = threading.Lock()
_order: tuple[tuple, list[str]] = ((), [])  # (what it was sorted from, the values longest first): scrub sorts on change only
_version = 0  # changes whenever a value comes or goes (not when one's time moves on): what the sorted order follows
TRANSIENT_S = 86_400  # a transient value with no expiry of its own (a refresh token, a state): a day after it was last seen
_now = time.time  # the tests' clock


def remember(value: str, until: float | None = None) -> None:
    """Register a secret value so `scrub` removes it wherever it shows up (defence in depth). `until`: a
    held login's, scrubbed until then (epoch seconds); without it, for good."""
    if len(value) < MIN_SCRUB_LEN:
        return
    global _version
    encoded = quote(value, safe="")
    with _known_lock:
        for v in {value, encoded}:
            if until is None:
                if v not in _known:
                    _version += 1
                _known.add(v)
                _transient.pop(v, None)
            elif v not in _known:
                if v not in _transient:
                    _version += 1
                _transient[v] = max(_transient.get(v, 0.0), until)
        if until is not None:
            _prune()


def remember_for(value: str, seconds: float = TRANSIENT_S) -> None:
    """A transient value (a sign-in's code, a refresh token) scrubbed for `seconds` from now."""
    remember(value, _now() + seconds)


def _prune() -> None:
    """Under the lock: the transient values past their time go."""
    global _version
    now = _now()
    gone = [v for v, t in _transient.items() if t <= now]
    for v in gone:
        del _transient[v]
    _version += bool(gone)


def _values() -> list[str]:
    """The remembered values, longest first."""
    global _order
    with _known_lock:
        key = (id(_known), len(_known), id(_transient), _version)  # the tests replace _known with a set of their own
        if _order[0] != key:
            _order = (key, sorted(_known | _transient.keys(), key=len, reverse=True))
        return _order[1]


def scrub(text: str) -> str:
    """The text with every remembered secret value replaced. Longest first, so a value that contains another
    (an URL holding a token) is removed whole."""
    for value in _values():
        if value in text:
            text = text.replace(value, REDACTED)
    return text


def held_in(path) -> bool:
    """Whether the file at `path` holds a remembered secret value (as UTF-8), for a file that can't be scrubbed without
    changing it: a chat reply's (loam.chat.attach). Read a chunk at a time, each with the tail of the one before, so a
    value across two chunks is found too.
    staff-engineer: the bytes as they are. An encoded or compressed value (base64, a zip, a PDF's deflated streams)
    isn't found, as `scrub` doesn't find one in a reply; the upgrade would be decoding formats, which isn't worth it."""
    values = [v.encode() for v in _values()]
    if not values:
        return False
    keep, tail = max(map(len, values)) - 1, b""
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            window = tail + chunk
            if any(v in window for v in values):
                return True
            tail = window[len(window) - keep:]
    return False


# staff-engineer: characters. A shorter tail that starts a secret is too common to cut, and too short to matter. A
# secret with a common start (a URL holding a token) trims a matching tail from a partial for a moment, until the next
# partial or the reply replaces it: harmless, and the price of never storing a token's first half.
PREFIX_MIN = 8


def scrub_partial(text: str) -> str:
    """`scrub`, for text cut off mid-way (a chat reply being written): it also drops a tail of PREFIX_MIN
    characters or more that is how a remembered value starts, since the rest of the value hasn't been written yet and
    the whole-value replace can't see it."""
    text = scrub(text)
    cut = 0
    for value in _values():
        for k in range(min(len(value) - 1, len(text)), max(PREFIX_MIN, cut + 1) - 1, -1):
            if text.endswith(value[:k]):
                cut = k
                break
    return text[: len(text) - cut] if cut else text


class RedactingFilter(logging.Filter):
    """Scrubs a record's message, its traceback and its stack, on the logger or the handler it's installed on."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not (_known or _transient):
            return True
        try:
            record.msg, record.args = scrub(record.getMessage()), ()
        except Exception:  # a broken format string is logging's problem, not ours
            pass
        # A formatter uses exc_text as it finds it once it's set, so the traceback it writes is this scrubbed one (ADR 0061).
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        if record.stack_info:
            record.stack_info = scrub(record.stack_info)
        return True


def install_redaction() -> None:
    """Scrub what's logged and silence httpx's request lines, which would otherwise print whole URLs. On the handlers
    that write records out (the root's, uvicorn's and its access log's: a logger's own filter never sees its children's
    records, nor uvicorn's tracebacks, ADR 0061), and on our loggers as before, for a handler added to one of them."""
    for name in ("loam", "httpx", "httpcore"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactingFilter) for f in logger.filters):
            logger.addFilter(RedactingFilter())
    for name in ("", "uvicorn", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, RedactingFilter) for f in handler.filters):
                handler.addFilter(RedactingFilter())
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


# --- loam's own store (ADR 0061) -------------------------------------------------------------------------------

KEY_INVALID = "LOAM_TOTP_KEY is missing or invalid: scripts/first-start.sh creates it, in Infisical or .env (docs/INSTALL.md)"
STORED_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")  # stricter than a reference's NAME: catches a value pasted as a name
VERSION = "v1"
_LABEL = b"loam stored_secret v1"  # HKDF's info: this purpose's key, apart from the Fernet uses of LOAM_TOTP_KEY
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"  # SQLite's clock, which the audits' delete triggers read
_YEAR_AGO = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-365 days')"  # the triggers' own expression (migrations 109, 110)


class Stored:
    """The store's lookup (`name` → value or None) and its cipher. Each lookup opens a connection of its own, so the
    scheduler's threads, the CLI and the bundle can all call it, outside any caller's transaction."""

    def __init__(self, db_path: str, totp_key: str):
        self.db_path = db_path
        try:  # checked here too: the SecretStore is built before loam.auth.init checks the key, and must say it as plainly
            raw = base64.urlsafe_b64decode(totp_key)
        except ValueError:
            raw = b""
        if len(raw) != 32:
            raise RuntimeError(KEY_INVALID) from None
        self._aead = AESGCM(HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_LABEL).derive(raw))

    @classmethod
    def of(cls, settings: Settings) -> "Stored | None":
        """None without LOAM_TOTP_KEY (the orchestrator): no store to look in."""
        return cls(settings.db_path, settings.totp_key) if settings.totp_key else None

    @staticmethod
    def _aad(name: str) -> bytes:
        return f"loam stored_secret {VERSION}\0{name}".encode()

    def seal(self, name: str, value: str) -> str:
        """`v1.` + base64url(nonce ‖ ciphertext and tag): a random nonce each time, the name bound in."""
        nonce = os.urandom(12)
        return f"{VERSION}." + base64.urlsafe_b64encode(nonce + self._aead.encrypt(nonce, value.encode(), self._aad(name))).decode()

    def open(self, name: str, sealed: str) -> str:
        """The value; SecretError, naming the name only, when it can't be read (another key, another name's, damaged)."""
        version, _, body = sealed.partition(".")
        try:
            raw = base64.urlsafe_b64decode(body)
            if version != VERSION or len(raw) < 12 + 16:
                raise ValueError(version)
            return self._aead.decrypt(raw[:12], raw[12:], self._aad(name)).decode()
        except (InvalidTag, ValueError):
            raise SecretError(f"{name} is saved in loam but can't be read with this key: save it again") from None

    def readable(self, name: str, sealed: str) -> bool:
        try:
            self.open(name, sealed)  # staff-engineer: a trial decryption, its value dropped at once; the tag is the check
        except SecretError:
            return False
        return True

    def __call__(self, name: str) -> str | None:
        with closing(db.connect(self.db_path)) as conn:
            row = conn.execute("SELECT value_enc FROM stored_secret WHERE name = ?", (name,)).fetchone()
        return None if row is None else self.open(name, row["value_enc"])


def listing(conn: sqlite3.Connection, stored: Stored | None) -> list[dict]:
    """Settings → Secrets: each saved name, never a value, its length or a hash. `overridden`: the environment has it,
    and wins; `used_by`: the integrations that name it (accounts are integrations)."""
    used: dict[str, list[dict]] = {}
    for row in conn.execute("SELECT id, name, secret_refs_json FROM integration ORDER BY id"):
        for ref in sorted(set(json.loads(row["secret_refs_json"] or "{}").values())):
            used.setdefault(ref, []).append({"id": row["id"], "name": row["name"]})
    return [{"name": r["name"], "saved_at": r["saved_at"], "readable": stored is not None and stored.readable(r["name"], r["value_enc"]),
             "overridden": bool(os.environ.get(r["name"])), "used_by": used.get(r["name"], [])}
            for r in conn.execute("SELECT name, value_enc, saved_at FROM stored_secret ORDER BY name")]


def write(conn: sqlite3.Connection, stored: Stored | None, save: dict[str, str], remove: list[str], ip: str | None,
          session: str | None) -> list[tuple[str, str]]:
    """Save, replace and remove, each audited by name, in the caller's write (db.write joins it). LookupError naming a
    name to remove that isn't stored (any more): raised inside the write, it rolls the whole change back. Answers what it
    did, (name, action), for the caller to log once its write has committed (`log_changes`)."""
    done = []
    with db.write(conn):
        for name, value in save.items():
            sealed = stored.seal(name, value)
            row = conn.execute(f"UPDATE stored_secret SET value_enc = ?, saved_at = {_NOW} WHERE name = ? RETURNING id",
                               (sealed, name)).fetchone()
            action = "replaced" if row else "saved"
            row = row or conn.execute(f"INSERT INTO stored_secret (name, value_enc, saved_at) VALUES (?, ?, {_NOW}) RETURNING id",
                                      (name, sealed)).fetchone()
            _audit(conn, row["id"], name, action, ip, session)
            done.append((name, action))
        for name in remove:
            row = conn.execute("DELETE FROM stored_secret WHERE name = ? RETURNING id", (name,)).fetchone()
            if row is None:
                raise LookupError(name)
            _audit(conn, row["id"], name, "removed", ip, session)
            done.append((name, "removed"))
    return done


def log_changes(done: list[tuple[str, str]], ip: str | None) -> None:
    """A WARNING per change, by name: called once the write committed, never inside it."""
    for name, action in done:
        log.warning("Secret %s %s in loam's store (ip=%s)", name, action, ip)


def _audit(conn: sqlite3.Connection, secret_id: int, name: str, action: str, ip: str | None, session: str | None) -> None:
    conn.execute(f"INSERT INTO secret_log (at, secret_id, name, action, ip, session) VALUES ({_NOW}, ?, ?, ?, ?, ?)",
                 (secret_id, name, action, ip, session))


def audit_destination(conn: sqlite3.Connection, integration_id: int, name: str, action: str, fields: list[str], ip: str | None,
                      session: str | None) -> None:
    """An integration made with a secret, or a change of where one sends its secrets (ADR 0061's gate), in the caller's
    write: by id, name and the fields that changed, never a value. `log_destination` logs it once that write committed."""
    conn.execute(f"INSERT INTO destination_log (at, integration_id, name, action, fields, ip, session) VALUES ({_NOW}, ?, ?, ?, ?, ?, ?)",
                 (integration_id, name, action, ", ".join(fields), ip, session))


def log_destination(integration_id: int, name: str, action: str, fields: list[str], ip: str | None) -> None:
    log.warning("Integration %s (%r) %s with a 6-digit code: %s (ip=%s)", integration_id, name, action, ", ".join(fields), ip)


def purge(conn: sqlite3.Connection) -> None:
    """The audits' year (secret_log's and destination_log's), like gateway_log's, with no `now` of its own: the delete
    triggers' very expression on the same clock, so a trigger never refuses it (which would roll back the start's or the
    scheduler's purges with it)."""
    with db.write(conn):
        conn.execute(f"DELETE FROM secret_log WHERE at < {_YEAR_AGO}")
        conn.execute(f"DELETE FROM destination_log WHERE at < {_YEAR_AGO}")


# --- the store -------------------------------------------------------------------------------------------------


class SecretStore:
    """Resolves references: Infisical first (when configured), then the process environment, then loam's own store.
    `stored`: that store's lookup, `Stored.of(settings)` by default (a test may pass its own)."""

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None,
                 stored: Callable[[str], str | None] | None = None):
        self.settings = settings
        self._transport = transport
        self.stored = stored if stored is not None else Stored.of(settings)
        self._token: str | None = None
        self._token_expires = 0.0
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return self.settings.infisical_configured

    def resolve(self, name: str) -> str | None:
        """The value for a reference, or None when it exists nowhere. Raises Unavailable only when Infisical
        is configured, can't be reached, and the environment has no fallback for this name: loam's own store answers
        only after Infisical said it hasn't the name (or isn't configured), never in its place (ADR 0061)."""
        if not NAME.match(name):
            raise SecretError(f"{name!r} is not a valid secret name (letters, digits and _)")
        if why := reserved(name):
            raise SecretError(why)
        value, failure = None, None
        if self.configured:
            try:
                value = self._from_infisical(name)
            except Unavailable as exc:
                failure = exc
        if value is None:
            value = os.environ.get(name) or None
        if value is None and failure is not None:
            raise failure
        if failure is not None:
            log.warning("Infisical unavailable; %s came from the environment: %s", name, failure)
        if value is None and self.stored is not None:
            value = self.stored(name)
        if value is not None:
            remember(value)
        return value

    def elsewhere(self, name: str) -> str | None:
        """Where `name` is set other than loam's store, which then wins over it: "the environment", "Infisical" or None.
        Never through `resolve`: that would find the store's own value, and remember every value it checked. Raises
        Unavailable when Infisical is configured and can't say."""
        if os.environ.get(name):
            return "the environment"
        if self.configured and self._from_infisical(name) is not None:
            return "Infisical"
        return None

    def where(self) -> str:
        """Where `resolve` looks, for a message."""
        places = [self.settings.infisical_path] * self.configured + ["the environment"] + ["loam's store"] * (self.stored is not None)
        return ", ".join(places[:-1]) + " or " + places[-1] if len(places) > 1 else places[0]

    # Infisical's REST API: Universal Auth login, then one GET per secret, scoped to one folder (docs/OPERATIONS.md D1).

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.settings.infisical_url or "", timeout=HTTP_TIMEOUT, transport=self._transport)

    def _access_token(self, client: httpx.Client) -> str:
        with self._lock:
            if self._token and time.monotonic() < self._token_expires - TOKEN_SLACK:
                return self._token
            try:
                res = client.post("/api/v1/auth/universal-auth/login", json={
                    "clientId": self.settings.infisical_client_id, "clientSecret": self.settings.infisical_client_secret,
                })
            except httpx.HTTPError as exc:
                raise Unavailable(f"Infisical login failed: {type(exc).__name__}") from None
            if res.status_code != 200:
                raise Unavailable(f"Infisical login refused the identity (HTTP {res.status_code})")
            body = res.json()
            self._token = body["accessToken"]
            self._token_expires = time.monotonic() + float(body.get("expiresIn") or 300)
            return self._token

    def _from_infisical(self, name: str) -> str | None:
        s = self.settings
        with self._client() as client:
            token = self._access_token(client)
            try:
                res = client.get(f"/api/v3/secrets/raw/{name}", headers={"Authorization": f"Bearer {token}"}, params={
                    "workspaceId": s.infisical_project_id, "environment": s.infisical_env, "secretPath": s.infisical_path,
                })
            except httpx.HTTPError as exc:
                raise Unavailable(f"Infisical unreachable: {type(exc).__name__}") from None
        if res.status_code == 404:
            return None
        if res.status_code in (401, 403):
            self._token = None  # expired or revoked: log in again next time
            raise Unavailable(f"Infisical refused the read (HTTP {res.status_code}); check the identity's role")
        if res.status_code != 200:
            raise Unavailable(f"Infisical answered HTTP {res.status_code}")
        value = (res.json().get("secret") or {}).get("secretValue")
        return value or None


class SecretAccessor:
    """What an integration gets: its own references only (Ctx.secrets)."""

    def __init__(self, store: SecretStore, refs: dict[str, str]):
        self._store = store
        self._refs = dict(refs)

    def ref(self, field: str) -> str | None:
        return self._refs.get(field)

    def get(self, field: str) -> str:
        """The value for a field. Raises SecretError (no reference, or not found) or Unavailable."""
        name = self._refs.get(field)
        if not name:
            raise SecretError(f"no secret reference for {field!r}")
        value = self._store.resolve(name)
        if value is None:
            raise SecretError(f"{name} not found in {self._store.where()}")
        return value

    def check(self) -> dict[str, dict]:
        """For the Test button: which references resolve. Values are not returned."""
        out = {}
        for field, name in self._refs.items():
            try:
                found = self._store.resolve(name) is not None
                out[field] = {"ref": name, "found": found, "error": None if found else f"{name} not found"}
            except SecretError as exc:
                out[field] = {"ref": name, "found": False, "error": scrub(str(exc))}
        return out
