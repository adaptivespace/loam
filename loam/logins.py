"""Logins loam holds itself and refreshes on its own (ADR 0021, ADR 0023): Granola's, and each Outlook.com account's
Microsoft login; and Snipd's token (ADR 0036), which it only holds: `put` and `login`, no expiry, no refresh. Kept in `held_secret` (migration 21), encrypted with LOAM_TOTP_KEY, not Infisical (each refresh
rewrites it). ChatGPT's (ADR 0006) predates this and keeps its own lock.

Refresh tokens are taken as single use: read, refresh and store run under a lock per login that holds across processes
too (a thread lock, then `flock` on a file beside the database: the run lock doesn't cover Test, a send, or the CLI's
`loam integration check` in a process of its own), the new login is stored before its access token is used, and only
if the row is still the one read (compare and swap on the encrypted value, unique per write). Should a writer outside
the lock land a newer login all the same, loam drops its own and takes that one, and a refused refresh with a newer
login there takes it too. A caller whose token the remote refused says which (`refused`): when the stored one is
another already, no refresh is spent.
"""

import fcntl
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from cryptography.fernet import Fernet, InvalidToken

from loam import auth, db
from loam.integrations import core, store
from loam import secrets as redaction
from loam.secrets import remember

MARGIN = timedelta(minutes=2)  # an access token this close to its expiry is refreshed first
HTTP_TIMEOUT = 20.0
SECRET_KEYS = ("access", "refresh", "state", "verifier", "token")  # token: one that neither expires nor refreshes (Snipd's)

_locks: dict[str, threading.Lock] = {}


def name(integration_id: int) -> str:
    """The row of the login loam holds for one integration (an Outlook.com account's); it's deleted with the integration."""
    return f"login:{integration_id}"


def lock(integration_id: int) -> str:
    """That login's lock (`holding`). Granola's predates it: `granola-<id>`."""
    return f"login-{integration_id}"


@contextmanager
def holding(db_path: str, lock: str) -> Iterator[None]:
    """The login's lock: this process's threads, then every process on this database (released when the file closes)."""
    with _locks.setdefault(lock, threading.Lock()), open(Path(db_path).resolve().parent / f"{lock}.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read(conn: sqlite3.Connection, fernet: Fernet, row: str) -> tuple[dict, str] | None:
    """(its value, its encrypted form: what a compare and swap compares) or None."""
    found = conn.execute("SELECT value_enc FROM held_secret WHERE name = ?", (row,)).fetchone()
    if found is None:
        return None
    try:
        return json.loads(fernet.decrypt(found["value_enc"].encode())), found["value_enc"]
    except (InvalidToken, ValueError):  # LOAM_TOTP_KEY was replaced since, or the row was damaged: as good as none
        return None


def put(conn: sqlite3.Connection, fernet: Fernet, row: str, value: dict, now: datetime, replacing: str | None = None) -> bool:
    """Store it; with `replacing`, only over that very row (compare and swap). Whether it was stored."""
    enc = fernet.encrypt(json.dumps(value).encode()).decode()
    with db.write(conn):
        if replacing is not None:
            return conn.execute("UPDATE held_secret SET value_enc = ?, modified_at = ? WHERE name = ? AND value_enc = ?",
                                (enc, store.now_iso(now), row, replacing)).rowcount == 1
        conn.execute("INSERT INTO held_secret (name, value_enc, modified_at) VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE"
                     " SET value_enc = excluded.value_enc, modified_at = excluded.modified_at", (row, enc, store.now_iso(now)))
    return True


def login(conn: sqlite3.Connection, fernet: Fernet, row: str, integration_id: int) -> tuple[dict, str] | None:
    """The login in that row if it's for this integration: one for another (a deleted one's, from a backup) counts as none."""
    found = read(conn, fernet, row)
    return found if found and found[0].get("integration_id") == integration_id else None


def remember_all(value: dict) -> None:
    """A login's secrets, scrubbed from anything logged or reported for as long as they can work: the access
    token until its expiry, the rest a day after they were last seen; each use of the login remembers them again."""
    now = redaction._now()
    try:
        expires = datetime.fromisoformat(value["expires_at"]).timestamp() if value.get("expires_at") else now
    except (TypeError, ValueError):
        expires = now
    for key in SECRET_KEYS:
        if value.get(key):
            remember(value[key], max(expires, now) + redaction.TRANSIENT_S if key == "access" else now + redaction.TRANSIENT_S)


def post(url: str, transport: httpx.BaseTransport | None, **kw) -> tuple[int, dict]:
    """(HTTP status, the JSON answer or {}). Unreachable, 429 and 5xx: retryable. Nothing of the bodies is logged."""
    host = httpx.URL(url).host
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT, transport=transport, headers={"User-Agent": "loam/1 (+integrations)"}) as client:
            res = client.post(url, **kw)
    except httpx.HTTPError as exc:
        raise core.RetryableError(f"{host}: unreachable ({type(exc).__name__})") from None
    if res.status_code == 429 or res.status_code >= 500:
        raise core.RetryableError(f"{host}: HTTP {res.status_code}", core.retry_after(res.headers.get("retry-after")))
    try:
        body = res.json()
    except ValueError:
        body = {}
    return res.status_code, body if isinstance(body, dict) else {}


class Refused(Exception):
    """The remote refused the refresh token: the login stopped working. `forget`: drop it too (Granola's invalid_client)."""

    def __init__(self, forget: bool = False):
        self.forget = forget


def access(env, row: str, integration_id: int, refused: str | None, refresh: Callable[[dict, datetime], dict], *, lock: str,
           label: str, missing: str, expired: str, forget: Callable[[sqlite3.Connection], None] | None = None) -> str:
    """An access token, refreshed and stored first when it's due or when it's `refused` (the one the remote just refused;
    when the stored one is another already, someone refreshed meanwhile and it's that one). `refresh(current, now)`
    answers the new login, raises Refused, or RetryableError when the remote can't refresh it now. AuthError `missing`
    or `expired` when there's no login or it stopped working (needs_attention). `env`: loam.integrations.engine.Env."""
    fernet = auth.fernet(env.settings)
    with holding(env.settings.db_path, lock), closing(env.connect()) as conn:
        for _ in range(3):
            found = login(conn, fernet, row, integration_id)
            if found is None:
                raise core.AuthError(missing)
            current, enc = found
            remember_all(current)
            now = env.now()
            if current["access"] != refused and datetime.fromisoformat(current["expires_at"]) - MARGIN > now:
                return current["access"]
            try:
                new = refresh(current, now)
            except Refused as exc:
                again = login(conn, fernet, row, integration_id)
                if again and again[1] != enc:  # another holder (a process) refreshed it first: its login is the one
                    continue
                if exc.forget and forget:
                    forget(conn)
                raise core.AuthError(expired) from None
            if put(conn, fernet, row, new, now, replacing=enc):  # before it's used: the old refresh token is spent
                return new["access"]
            # A newer login landed while we refreshed (a sign-in): ours is dropped, and that one read again.
    raise core.RetryableError(f"{label}: the login kept changing while loam refreshed it; the next run tries again")
