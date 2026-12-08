"""Owner authentication: first-run setup, password + TOTP login, server-side sessions, CSRF, lockout, headers."""

import functools
import hashlib
import ipaddress
import logging
import math
import re
import secrets
import socket
import sqlite3
import time
from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

import pyotp
import segno
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from loam import agents, db, levels
from loam.config import Settings
from loam.secrets import KEY_INVALID, audit_destination
from loam.http import ApiError, get_db, install_gate

log = logging.getLogger("loam")

COOKIE = "__Host-loam_session"
IDLE_TTL = timedelta(days=7)
ABSOLUTE_TTL = timedelta(days=30)
TOUCH_EVERY = timedelta(minutes=1)  # last_seen_at write throttle
MIN_PASSWORD = 12
SETUP_MINUTES = 60  # a setup link's life: `loam setup-link` makes a fresh one
SETUP_TTL = timedelta(minutes=SETUP_MINUTES)
RECOVERY_CODES = 10  # a set (ADR 0052)
RECOVERY_LENGTH = 12  # characters, shown in groups of 4: about 59 bits each
RECOVERY_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"  # no 0, 1, i, l or o: none read as another
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})  # plain http to these stays on this machine (a secure context)
DEFAULT_URL = "http://localhost:8484"  # compose.yml's local port: a setup link's address without LOAM_PUBLIC_URL

IP_WINDOW = timedelta(minutes=15)
IP_DELAY_AFTER = 3
IP_DELAY_CAP = 60  # seconds
IP_LOCK_AFTER = 10
ACCOUNT_LOCK_AFTER = 20
LOCK_FOR = timedelta(minutes=15)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
OWNER_SCOPES = frozenset({"read", "write", "calendar", "contacts", "reading"})
# Everything else under /ui/api/ needs a session. A new public route must be added here.
PUBLIC = frozenset({
    ("GET", "/ui/api/auth/state"), ("POST", "/ui/api/auth/setup/start"), ("POST", "/ui/api/auth/setup/finish"),
    ("POST", "/ui/api/auth/login"),
    ("POST", "/ui/api/auth/reset/request"), ("POST", "/ui/api/auth/reset"),  # Forgot your password (loam.password_reset)
    ("GET", "/ui/api/granola/callback"),  # Granola's OAuth redirect: its server-side state is the credential (loam.granola)
})
# The SPA's page carries a nonce of its own for <style> elements (CodeMirror, the note editor, puts its themes in
# one, with this nonce): its route sends it in this header, which security_headers turns into the page's CSP and never
# sends on. Any other response, and any other way of styling, has no nonce.
STYLE_NONCE = "X-Loam-Style-Nonce"
NONCE = re.compile(r"[A-Za-z0-9_-]{22,64}")


def content_security_policy(style_nonce: str | None = None) -> str:
    """loam's CSP. No 'unsafe-inline' anywhere: Svelte's style: directives (and CodeMirror's decorations) go through
    the CSSOM, which CSP allows; a <style> element needs the page's nonce."""
    style = f"style-src 'self' 'nonce-{style_nonce}'" if style_nonce else "style-src 'self'"
    return (f"default-src 'self'; script-src 'self'; {style}; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'")


SECURITY_HEADERS = {
    "Content-Security-Policy": content_security_policy(),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}

BRIEFING_HTML = re.compile(r"/ui/api/briefings/[0-9]+/html|/ui/api/briefing/preview/html")  # a briefing's mail, or its preview, with headers of its own (loam.briefing)

hasher = PasswordHasher()  # argon2id, library defaults; tests swap in cheaper parameters
# staff-engineer: recovery codes (ADR 0052) are 59 random bits, not a person's password: argon2id at its lightest useful
# cost (about 2 ms, 8 MiB) keeps a stolen database's codes far out of reach, while a login with a code, which checks a
# whole set, costs about as much as one with the password. Raise these only together with that bound.
code_hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    # Fixed-width, so SQL string comparison on these columns orders correctly.
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _same(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode(), b.encode())  # bytes: compare_digest rejects non-ASCII str


# --- Domain: plain functions over a connection (also used by loam.cli) ------------------------------------


def fernet(settings: Settings) -> Fernet:
    try:
        return Fernet(settings.totp_key)
    except (TypeError, ValueError):
        raise RuntimeError(KEY_INVALID) from None


def get_owner(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM owner WHERE id = 1").fetchone()


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    return hasher.hash(password)


def _verify(h: PasswordHasher, stored: str, given: str) -> bool:
    """`given` against `stored`, an argon2 hash: False for a mismatch or a hash that isn't one, never an exception."""
    try:
        return h.verify(stored, given)
    except (VerificationError, InvalidHashError):
        return False


def _password_ok(password_hash: str, password: str) -> bool:
    return _verify(hasher, password_hash, password)


def match_totp(secret: str, code: str, after: int) -> int | None:
    """The time step (30 s, ±1) the code belongs to, or None. Steps <= `after` were already used: replay."""
    code = code.replace(" ", "")
    totp = pyotp.TOTP(secret)
    current = totp.timecode(_now())
    for step in (current - 1, current, current + 1):
        if step > after and _same(totp.generate_otp(step), code):
            return step
    return None


def totp_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="loam")


def new_setup_token(conn: sqlite3.Connection) -> str:
    """A fresh setup token, valid for SETUP_TTL, in place of any before it (ADR 0050). Only its hash is stored.
    Raises LookupError once the account exists: setup is over then, for good."""
    token = secrets.token_urlsafe(32)
    with db.write(conn):
        if get_owner(conn) is not None:
            raise LookupError("loam's account exists already, so there's no setup link: log in")
        conn.execute("INSERT OR REPLACE INTO setup_token (id, token_hash, expires_at) VALUES (1, ?, ?)",
                     (_sha256(token), _iso(_now() + SETUP_TTL)))
    return token


def secure_address(url: str) -> bool:
    """Whether a page at `url` may set loam up: https, or plain http to this machine itself (_secure_origin's rule)."""
    parts = urlsplit(url)
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL_HOSTS)


def setup_link(public_url: str | None, token: str) -> str:
    """Where the browser sets loam up. The token is the fragment, which a browser never sends: no server's or proxy's
    log sees it, and the page takes it out of the address bar at once (web/src/lib/setuplink.ts)."""
    return f"{(public_url or DEFAULT_URL).rstrip('/')}/setup#{token}"


def revoke_all_sessions(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE session SET revoked = 1 WHERE revoked = 0")


def _lockout(conn: sqlite3.Connection, ip: str | None, username: str) -> timedelta | None:
    """How long this login attempt must wait, or None.

    staff-engineer: the per-IP "delay" is a 429 with a retry time, not a sleeping worker, so an attacker
    can't tie up the thread pool. Attempts refused by a lockout are logged with locked=1 and never count
    as failures; otherwise hammering during a lock would extend it forever. Only `loam unlock` (cleared=1)
    or time ends a lock. Ceiling: login_attempt grows without bound (one row per refused request too);
    upgrade path is pruning rows older than ~90 days here, plus rate limiting at a reverse proxy in front of it.
    """
    now = _now()
    until = now
    # A lock outlives the window that triggered it, so look back window + lock length.
    fails = [_parse(row[0]) for row in conn.execute(
        "SELECT at FROM login_attempt"
        " WHERE ip IS ? AND success = 0 AND locked = 0 AND cleared = 0 AND at > ?"
        " AND id > coalesce((SELECT max(id) FROM login_attempt WHERE ip IS ? AND success = 1), 0) ORDER BY id",
        (ip, _iso(now - IP_WINDOW - LOCK_FOR), ip),
    )]
    for i in range(IP_LOCK_AFTER - 1, len(fails)):
        if fails[i] - fails[i - IP_LOCK_AFTER + 1] <= IP_WINDOW:
            until = max(until, fails[i] + LOCK_FOR)
    recent = sum(1 for at in fails if at > now - IP_WINDOW)
    if recent >= IP_DELAY_AFTER:
        until = max(until, fails[-1] + timedelta(seconds=min(2**recent, IP_DELAY_CAP)))

    count, last = conn.execute(
        "SELECT count(*), max(at) FROM login_attempt"
        " WHERE username = ? AND success = 0 AND locked = 0 AND cleared = 0"
        " AND id > coalesce((SELECT max(id) FROM login_attempt WHERE username = ? AND success = 1), 0)",
        (username, username),
    ).fetchone()
    if count >= ACCOUNT_LOCK_AFTER:
        until = max(until, _parse(last) + LOCK_FOR)
    return until - now if until > now else None


def _record_attempt(conn: sqlite3.Connection, ip: str | None, username: str, success: bool, locked: bool = False,
                    recovery: bool = False) -> None:
    """One attempt, for the lockouts and the audit. `recovery`: made with a recovery code (ADR 0052)."""
    with conn:
        conn.execute(
            "INSERT INTO login_attempt (at, ip, username, success, locked, recovery) VALUES (?, ?, ?, ?, ?, ?)",
            (_iso(_now()), ip, username, int(success), int(locked), int(recovery)),
        )


# --- Recovery codes (ADR 0052) ---------------------------------------------------------------------


def recovery_set() -> tuple[list[str], list[str]]:
    """A new set: the codes as shown once (xxxx-xxxx-xxxx), and their argon2id hashes (code_hasher). Made before any
    transaction, which only stores them (store_recovery)."""
    codes = ["".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LENGTH)) for _ in range(RECOVERY_CODES)]
    return [f"{c[:4]}-{c[4:8]}-{c[8:]}" for c in codes], [code_hasher.hash(c) for c in codes]


def store_recovery(conn: sqlite3.Connection, hashes: list[str]) -> None:
    """The set in place of any before it, whose codes stop working. Inside the caller's transaction."""
    conn.execute("DELETE FROM recovery_code")
    conn.executemany("INSERT INTO recovery_code (code_hash, created_at) VALUES (?, ?)", [(h, _iso(_now())) for h in hashes])


def _normal(code: str) -> str:
    """A code as typed or pasted, as it was hashed: no spaces or dashes, lower case."""
    return re.sub(r"[\s-]", "", code).lower()


@functools.cache
def _dummy(h: PasswordHasher) -> str:
    """A hash of nothing anyone has, at `h`'s parameters: what a missing code of the set is checked against."""
    return h.hash(secrets.token_hex(8))


def _code_ok(code_hash: str, code: str) -> bool:
    return _verify(code_hasher, code_hash, code)


def _match_recovery(conn: sqlite3.Connection, code: str) -> int | None:
    """The id of the unused code `code` is, or None. Checks every unused one, and dummies up to a full set, whatever
    matched: the time taken says neither which code it was nor how many are left. argon2's verify compares in constant
    time."""
    code = _normal(code)
    rows = [(r["id"], r["code_hash"]) for r in conn.execute("SELECT id, code_hash FROM recovery_code WHERE used_at IS NULL")]
    found = None
    for row_id, code_hash in rows + [(None, _dummy(code_hasher))] * max(0, RECOVERY_CODES - len(rows)):
        if _code_ok(code_hash, code) and row_id is not None and found is None:
            found = row_id
    return found


def _use_recovery(conn: sqlite3.Connection, code_id: int) -> bool:
    """The code used, in the caller's transaction; False if a concurrent request used it first (as _advance)."""
    return conn.execute("UPDATE recovery_code SET used_at = ? WHERE id = ? AND used_at IS NULL",
                        (_iso(_now()), code_id)).rowcount == 1


def _claim_recovery(conn: sqlite3.Connection, code_id: int) -> bool:
    """Use the code, once, committed at once (a login): False if a concurrent login used it first (the replay guard, as
    _claim_totp_step's)."""
    with conn:
        return _use_recovery(conn, code_id)


def recovery_status(conn: sqlite3.Connection) -> dict:
    """How many codes are left of the set, when it was made and last used: never a code or a hash."""
    row = conn.execute("SELECT count(*) AS total, count(*) - count(used_at) AS left, min(created_at) AS made_at,"
                       " max(used_at) AS last_used_at FROM recovery_code").fetchone()
    return dict(row)


def _advance(conn: sqlite3.Connection, step: int) -> bool:
    """The replay guard moved on to `step`, in the caller's transaction; False if a concurrent request used it first."""
    return conn.execute("UPDATE owner SET totp_last_counter = ? WHERE id = 1 AND totp_last_counter < ?", (step, step)).rowcount == 1


def _claim_totp_step(conn: sqlite3.Connection, step: int) -> bool:
    """Atomically advance the replay guard, committed at once (a login); False if a concurrent login already used this step."""
    with conn:
        return _advance(conn, step)


# --- A fresh 6-digit code (ADR 0052, ADR 0061): what a change that a session alone mustn't make asks for -------------

WRONG_CODE = "That code doesn’t match. Enter the 6-digit code your authenticator shows now."


def refuse_if_locked(conn: sqlite3.Connection, request: Request) -> None:
    """429 while the login's lockouts hold for this address or the account: checked first, as it's one query."""
    owner, ip = get_owner(conn), client_ip(request)
    wait = _lockout(conn, ip, owner["username"])
    if wait:
        _record_attempt(conn, ip, owner["username"], success=False, locked=True)
        raise ApiError(429, "locked", f"Too many attempts, try again in {math.ceil(wait.total_seconds() / 60)} min")


def count_failure(conn: sqlite3.Connection, request: Request) -> None:
    """A failed attempt against the login's lockouts, as a wrong code is, in its own commit: a connection check that
    failed after the code was accepted (ADR 0062), so one code can't buy unlimited tries at a password elsewhere."""
    _record_attempt(conn, client_ip(request), get_owner(conn)["username"], success=False)


def fresh_code(conn: sqlite3.Connection, request: Request, code: str, what: str) -> int:
    """The step of a fresh 6-digit code, which the caller claims with `claim_step` inside the write it allows, so a
    write that fails leaves the code usable. Locked: 429. Wrong (or already used): 400, counted against the login's
    lockouts, as a login's would be. `what`: the change, for the log."""
    refuse_if_locked(conn, request)
    owner, ip = get_owner(conn), client_ip(request)
    secret = _totp_secret(request, owner)
    step = match_totp(secret, code, owner["totp_last_counter"]) if secret else None
    if step is None:
        _record_attempt(conn, ip, owner["username"], success=False)
        log.info("%s refused: wrong 6-digit code (ip=%s)", what, ip)
        raise ApiError(400, "invalid_code", WRONG_CODE)
    return step


def claim_step(conn: sqlite3.Connection, step: int) -> None:
    """Use the code's step, inside the caller's db.write (no commit of its own): it rolls back with the write. 400 if a
    concurrent request used it first."""
    if not _advance(conn, step):
        raise ApiError(400, "invalid_code", WRONG_CODE)


# A change that needs a fresh code only sometimes: where an integration sends its secrets (ADR 0061's gate), or a
# source's level (ADR 0066), each in its own words (`said`). The page sends it without a code first, and
# asks for one when the answer is code_required.
CODE_NEEDED = "Changing where loam sends a password or key needs the 6-digit code your authenticator app shows now."


def code_if_needed(conn: sqlite3.Connection, request: Request, code: str, needed: bool, what: str, said: str = CODE_NEEDED) -> int | None:
    """None when the change doesn't need a code. Else the lockout (429), then 400 code_required in `said`'s words when no
    code came (not counted against the lockouts: nothing was guessed), then `fresh_code`'s step for the caller to claim
    in its write with `claim_if_needed`."""
    if not needed:
        return None
    if code:
        return fresh_code(conn, request, code, what)  # the lockout first, then the code
    refuse_if_locked(conn, request)
    raise ApiError(400, "code_required", said)


def claim_if_needed(conn: sqlite3.Connection, step: int | None, needed: bool, said: str = CODE_NEEDED) -> None:
    """Inside the caller's db.write, `needed` worked out again there: the code's step claimed when one was asked for, and
    400 code_required in `said`'s words when the change needs one now but none was asked for (another request, or a
    sync, changed the row since)."""
    if step is not None:
        claim_step(conn, step)
    elif needed:
        raise ApiError(400, "code_required", said)


# --- HTTP ---------------------------------------------------------------------------------------------------

Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def client_ip(request: Request) -> str | None:
    """The client's IP. Forwarded headers count only when the socket peer is the trusted proxy (LOAM_TRUSTED_PROXY).

    X-Forwarded-For's last entry: the address the proxy itself saw. With Cloudflare in front of the proxy
    (`,cloudflare`), CF-Connecting-IP comes first: that address is Cloudflare's (or cloudflared's), not the visitor's.
    Without it the header is never read: another proxy passes on one a client sent itself. Junk header values fall
    through to the next source.
    """
    settings = request.app.state.settings
    peer = request.client.host if request.client else None
    if peer is None or peer not in _proxy_addresses(settings.trusted_proxy):
        return peer
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1]
    if not settings.cloudflare and "cf-connecting-ip" in request.headers:
        _cloudflare_ignored()
    cloudflare = request.headers.get("cf-connecting-ip", "") if settings.cloudflare else ""
    for candidate in (cloudflare, forwarded):
        try:
            return str(ipaddress.ip_address(candidate.strip()))
        except ValueError:
            continue
    return peer


@functools.cache  # once per process: an install behind Cloudflare that hasn't added ,cloudflare since #36
def _cloudflare_ignored() -> None:
    log.warning("A request through LOAM_TRUSTED_PROXY carries CF-Connecting-IP, which loam ignores; with Cloudflare in "
                "front of your proxy, add ,cloudflare to it (docs/INSTALL.md, Behind your own reverse proxy); "
                "without Cloudflare in front, ignore this: a client sent it, and adding ,cloudflare would let it pick its address")


def base_url(request: Request) -> str:
    """Where the caller reached loam, e.g. https://loam.example.com or http://loam:8484. uvicorn trusts no
    proxy headers, so the scheme comes from X-Forwarded-Proto only when the trusted proxy (Traefik) sent it."""
    url = str(request.base_url).rstrip("/")
    proto = request.headers.get("x-forwarded-proto", "")
    peer = request.client.host if request.client else None
    if proto in ("http", "https") and peer in _proxy_addresses(request.app.state.settings.trusted_proxy):
        url = f"{proto}://{url.split('://', 1)[1]}"
    return url


PROXY_DNS_TTL = 60  # seconds; a recreated Traefik is picked up within a minute


def _proxy_addresses(host: str | None) -> set[str]:
    # Cached briefly: API requests ask too (last-used and rejection logs), and DNS must not run on each one.
    if not host:
        return set()
    cached = _proxy_cache.get(host)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)}
    except OSError:  # unresolvable: trust nobody
        addresses = set()
    _proxy_cache[host] = (time.monotonic() + PROXY_DNS_TTL, addresses)
    return addresses


_proxy_cache: dict[str, tuple[float, set[str]]] = {}


def _secure_origin(request: Request) -> None:
    """Setup only from a page on https, or on plain http to this machine itself: no account is made, and no
    authenticator secret answered, over a page on plain http to another computer. The SPA shows such a page no form,
    which is what keeps the password from being sent (Setup.svelte's isSecureContext). The browser sets Origin from the
    page's own address, so a page on http://192.168.1.20 can't pass for https; behind a proxy that ends TLS the page,
    and so its Origin, is https while uvicorn sees http."""
    try:
        ok = secure_address(request.headers.get("origin", ""))
    except ValueError:
        ok = False
    if not ok:
        raise ApiError(403, "insecure_origin", "loam sets up over https only, or at http://localhost on the computer it "
                       "runs on, so your password never crosses the network unencrypted. Open the setup link the "
                       "installer printed: it has the right address")


def _same_origin(request: Request) -> None:
    """Origin host:port must equal Host. Scheme is ignored: behind Traefik, uvicorn sees plain http."""
    origin, host = request.headers.get("origin"), request.headers.get("host")
    try:
        ok = bool(origin and host) and urlsplit(origin).netloc.lower() == host.lower()
    except ValueError:
        ok = False
    if not ok:
        raise ApiError(403, "origin", "Cross-origin request refused")


def _authorize(request: Request) -> None:
    """Session, then Origin and CSRF on anything but a read. Sets the session, the principal and its scopes.

    Runs as middleware (install_gate), so nothing under /ui/api/ but PUBLIC answers without a session, not
    even a malformed body; a logged-in caller's body is still validated by the route (422).
    """
    if (request.method, request.url.path) in PUBLIC:
        return
    token = request.cookies.get(COOKIE)
    with closing(db.connect(request.app.state.settings.db_path)) if token else nullcontext() as conn:
        row = conn and conn.execute("SELECT * FROM session WHERE id_hash = ?", (_sha256(token),)).fetchone()
        # Ended on purpose (a logout, Settings → Sign-in and devices, `loam reset-password`), not just expired: the browser that
        # still holds it deletes what it keeps of yours (ADR 0058). Revoked first, so an expired one says it too.
        if row and row["revoked"]:
            raise ApiError(401, "session_revoked", "This session was ended. Log in again")
        now = _now()
        if not row or now >= _parse(row["expires_at"]) or now - _parse(row["last_seen_at"]) >= IDLE_TTL:
            raise ApiError(401, "unauthenticated", "Not logged in")
        if request.method not in SAFE_METHODS:
            _same_origin(request)
            if not _same(request.headers.get("x-csrf-token", ""), row["csrf_token"]):
                raise ApiError(403, "csrf", "Missing or invalid CSRF token")
        if now - _parse(row["last_seen_at"]) >= TOUCH_EVERY:
            try:  # best effort, as a token's last use (loam.tokens._touch): a busy database must not fail the request
                conn.execute("PRAGMA busy_timeout=0")  # nor make it wait: the gate's own connection, closed after this
                with conn:
                    conn.execute("UPDATE session SET last_seen_at = ? WHERE id_hash = ?", (_iso(now), row["id_hash"]))
            except sqlite3.OperationalError as exc:
                log.warning("Session last-seen not recorded: %s", exc)
    request.state.session = row
    request.state.principal = agents.OWNER_ID
    request.state.scopes = OWNER_SCOPES


def _session(request: Request) -> sqlite3.Row:
    """The session the gate found. On every /ui/api route but PUBLIC: if a request ever reached a route without
    passing the gate (a path the two read differently, e.g. under a root_path), refuse it."""
    row = getattr(request.state, "session", None)
    if row is None:
        raise ApiError(401, "unauthenticated", "Not logged in")
    return row


Session = Annotated[sqlite3.Row, Depends(_session)]


def require_session(session: Session) -> str:
    return "me"


def _new_session(conn: sqlite3.Connection, request: Request) -> tuple[str, str]:
    """A session's row, in the caller's transaction (no commit of its own): its token and its CSRF token."""
    token, csrf, now = secrets.token_urlsafe(32), secrets.token_urlsafe(32), _now()
    conn.execute(
        "INSERT INTO session (id_hash, csrf_token, created_at, last_seen_at, expires_at, user_agent, ip)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_sha256(token), csrf, _iso(now), _iso(now), _iso(now + ABSOLUTE_TTL),
         request.headers.get("user-agent", "")[:256], client_ip(request)),
    )
    return token, csrf


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE, token, max_age=int(ABSOLUTE_TTL.total_seconds()), path="/", secure=True, httponly=True, samesite="strict"
    )


def _start_session(conn: sqlite3.Connection, request: Request, response: Response) -> str:
    """Create a session, set its cookie, return its CSRF token."""
    with conn:
        token, csrf = _new_session(conn, request)
    _set_cookie(response, token)
    return csrf


def _clear_cookie(response: Response) -> None:
    # Browsers ignore a __Host- Set-Cookie without Secure and Path=/, deletions included.
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def _totp_secret(request: Request, owner: sqlite3.Row) -> str | None:
    try:
        return request.app.state.fernet.decrypt(owner["totp_secret_enc"].encode()).decode()
    except InvalidToken:
        log.error("Stored TOTP secret does not decrypt with LOAM_TOTP_KEY; run `loam reset-totp` (docs/OPERATIONS.md §F)")
        return None


Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)]
Token = Annotated[str, Field(max_length=256)]


class SetupStart(BaseModel):
    token: Token
    username: Username
    password: Annotated[str, Field(min_length=MIN_PASSWORD, max_length=1024)]


class SetupFinish(BaseModel):
    token: Token
    code: Code


class Login(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)]
    password: Annotated[str, Field(max_length=1024)]  # no min_length: the policy is not disclosed at login
    code: Code = ""  # the authenticator's 6-digit code; or, in its place,
    recovery_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] = ""  # one of the set (ADR 0052)


class FreshCode(BaseModel):
    code: Code


class PasswordChange(BaseModel):
    current_password: Annotated[str, Field(max_length=1024)]  # no min_length: the policy is not disclosed for it
    new_password: Annotated[str, Field(max_length=1024)]  # hash_password's rule, in the route's own words
    code: Code = ""  # the authenticator's 6-digit code; or, in its place, as at the login,
    recovery_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] = ""  # one of the set (ADR 0052)


router = APIRouter()


@router.get("/auth/state")
def auth_state(conn: Conn) -> dict:
    return {"setup_required": get_owner(conn) is None}


FRESH_LINK = "Run install.sh again for a fresh one (scripts/setup-link.sh in a copy of the repository)"


def _check_setup_token(conn: sqlite3.Connection, token: str) -> None:
    """The setup link's token, while no account exists and until it expires. Expired and wrong are told apart: only
    whoever holds the token whose hash is stored learns that it expired."""
    if get_owner(conn) is not None:
        raise ApiError(409, "setup_done", "Setup is already complete")
    row = conn.execute("SELECT token_hash, expires_at FROM setup_token WHERE id = 1").fetchone()
    if row is None or not _same(_sha256(token), row["token_hash"]):
        raise ApiError(403, "invalid_token", f"This setup link doesn't work: it's mistyped, or a newer one replaced it. {FRESH_LINK}.")
    if _now() >= _parse(row["expires_at"]):
        raise ApiError(403, "expired_token", f"This setup link has expired: each works for {SETUP_MINUTES} minutes. {FRESH_LINK}.")


SETUP = [Depends(_same_origin), Depends(_secure_origin)]


@router.post("/auth/setup/start", dependencies=SETUP)
def setup_start(body: SetupStart, request: Request, conn: Conn) -> dict:
    _check_setup_token(conn, body.token)
    secret = pyotp.random_base32()
    request.app.state.pending_setup = {
        "username": body.username, "password_hash": hash_password(body.password), "secret": secret,
    }
    uri = totp_uri(secret, body.username)
    return {"totp_uri": uri, "qr": segno.make(uri, error="m").svg_data_uri(scale=5)}


@router.post("/auth/setup/finish", dependencies=SETUP)
def setup_finish(body: SetupFinish, request: Request, response: Response, conn: Conn) -> dict:
    _check_setup_token(conn, body.token)
    pending = request.app.state.pending_setup
    if pending is None:
        raise ApiError(409, "setup_not_started", "Start setup first")
    step = match_totp(pending["secret"], body.code, after=-1)
    if step is None:
        raise ApiError(400, "invalid_code", "Invalid code")
    codes, hashes = recovery_set()  # shown once, in this answer (ADR 0052)
    try:
        with conn:
            conn.execute(
                "INSERT INTO owner (id, username, password_hash, totp_secret_enc, totp_last_counter, created_at)"
                " VALUES (1, ?, ?, ?, ?, ?)",
                (pending["username"], pending["password_hash"],
                 request.app.state.fernet.encrypt(pending["secret"].encode()).decode(), step, _iso(_now())),
            )
            conn.executemany(
                "INSERT OR IGNORE INTO tag (key, display, pinned, sort, badge) VALUES (?, ?, 1, ?, ?)",
                [("work", "work", 1, "indigo"), ("personal", "personal", 2, "teal")],
            )
            conn.execute("DELETE FROM setup_token")  # used: no link sets loam up again
            store_recovery(conn, hashes)
    except sqlite3.IntegrityError:  # another setup won the race; the CHECK (id = 1) allows one owner
        raise ApiError(409, "setup_done", "Setup is already complete") from None
    request.app.state.pending_setup = None
    log.info("Owner account created")
    return {"csrf_token": _start_session(conn, request, response), "recovery_codes": codes}


@router.post("/auth/login", dependencies=[Depends(_same_origin)])
def login(body: Login, request: Request, response: Response, conn: Conn) -> dict:
    ip = client_ip(request)
    recovery = bool(body.recovery_code)  # the client says which: a code of the set, or the authenticator's
    wait = _lockout(conn, ip, body.username)
    if wait:
        _record_attempt(conn, ip, body.username, success=False, locked=True, recovery=recovery)
        log.warning("Login refused during lockout (ip=%s%s)", ip, ", with a recovery code" if recovery else "")
        minutes = math.ceil(wait.total_seconds() / 60)
        raise ApiError(429, "locked", f"Too many attempts, try again in {minutes} min")

    ok = False
    owner = get_owner(conn)
    if owner is not None:
        # Every check runs regardless of the others so timing doesn't reveal which part was wrong.
        password_ok = _password_ok(owner["password_hash"], body.password)
        username_ok = _same(body.username, owner["username"])
        if recovery:
            used = _match_recovery(conn, body.recovery_code)
            ok = password_ok and username_ok and used is not None and _claim_recovery(conn, used)
        else:
            secret = _totp_secret(request, owner)
            step = match_totp(secret, body.code, owner["totp_last_counter"]) if secret else None
            ok = password_ok and username_ok and step is not None and _claim_totp_step(conn, step)
    _record_attempt(conn, ip, body.username, success=ok, recovery=recovery)
    if not ok:
        log.info("Login failed (ip=%s%s)", ip, ", with a recovery code" if recovery else "")
        raise ApiError(401, "invalid_credentials", "Invalid credentials")
    if not recovery:
        log.info("Login succeeded (ip=%s)", ip)
        return {"csrf_token": _start_session(conn, request, response)}
    left = recovery_status(conn)["left"]
    log.warning("Login succeeded with a recovery code (ip=%s); %d left", ip, left)
    return {"csrf_token": _start_session(conn, request, response), "recovery_codes_left": left}


@router.post("/auth/logout", status_code=204)
def logout(session: Session, conn: Conn) -> Response:
    with conn:
        conn.execute("UPDATE session SET revoked = 1 WHERE id_hash = ?", (session["id_hash"],))
    response = Response(status_code=204)
    _clear_cookie(response)
    return response


@router.get("/me")
def me(session: Session, request: Request, conn: Conn) -> dict:
    return {
        "principal": "me",
        "username": get_owner(conn)["username"],
        "csrf_token": session["csrf_token"],
        "timezone": request.app.state.settings.timezone,  # the SPA's "today" must match the server's
        # Settings → About's link to the source of the version running (AGPL-3.0 §13): for whoever is logged in
        "source": request.app.state.settings.source,
        "revision": request.app.state.settings.revision,
    }


@router.get("/recovery-codes")
def recovery_codes(session: Session, conn: Conn) -> dict:
    """Settings → Sign-in and devices: how many are left. No code is ever shown again (ADR 0052)."""
    return recovery_status(conn)


@router.post("/recovery-codes", status_code=201)
def new_recovery_codes(body: FreshCode, session: Session, request: Request, conn: Conn) -> dict:
    """A new set, in place of the old, for a fresh 6-digit code: a session alone (a browser left open) can't make one.
    Wrong codes count against the login's lockouts, as a login's would."""
    step = fresh_code(conn, request, body.code, "New recovery codes")
    codes, hashes = recovery_set()
    with db.write(conn):
        claim_step(conn, step)
        store_recovery(conn, hashes)
    log.warning("Recovery codes made anew; the set before no longer works (ip=%s)", client_ip(request))
    return {"codes": codes}


PASSWORD_CODE = "Enter the 6-digit code your authenticator app shows now, so loam knows it’s really you."
PASSWORD_WRONG = "Your current password or the code doesn’t match. Check both, and enter the code your authenticator shows now."


PASSWORD_RACED = "Your password was just changed elsewhere, so this change wasn’t made. Log in again with the new one."


@router.post("/auth/password")
def change_password(body: PasswordChange, session: Session, request: Request, response: Response, conn: Conn) -> dict:
    """Settings → Password: a new password, for the current one and a fresh 6-digit code (or a recovery code, as
    at the login), so a session alone (a browser left open) can't take the account. Wrong answers count against the
    login's lockouts, with one error for both, so a session can't guess the password or the code apart. Every other
    session ends; this one goes on under a fresh token and CSRF token, so a copy of its old cookie is worth nothing.
    The new hash replaces only the one checked: a change that landed meanwhile
    (`reset-password.sh`, another device) refuses this one (409). Audited in destination_log under loam's own id, as `owner.password`; no password is
    ever logged or stored but as its hash."""
    refuse_if_locked(conn, request)
    recovery = bool(body.recovery_code)  # the page says which, as the login's does
    if not recovery and not body.code:
        raise ApiError(400, "code_required", PASSWORD_CODE)  # nothing guessed: not counted
    if len(body.new_password) < MIN_PASSWORD:  # before the answers are checked, so this refusal says nothing of them
        raise ApiError(400, "weak_password", f"Use at least {MIN_PASSWORD} characters for your new password.")
    owner, ip = get_owner(conn), client_ip(request)
    # Both checks run whatever the other's outcome, as at the login, so the time taken doesn't say which was wrong.
    password_ok = _password_ok(owner["password_hash"], body.current_password)
    if recovery:
        found = _match_recovery(conn, body.recovery_code)
    else:
        secret = _totp_secret(request, owner)
        found = match_totp(secret, body.code, owner["totp_last_counter"]) if secret else None
    if not password_ok or found is None:
        _record_attempt(conn, ip, owner["username"], success=False, recovery=recovery)
        log.info("Password change refused: wrong password or code (ip=%s%s)", ip, ", with a recovery code" if recovery else "")
        raise ApiError(400, "invalid_credentials", PASSWORD_WRONG)
    new_hash = hash_password(body.new_password)  # only once the answers are right, so a guess costs no hash
    with db.write(conn):
        if not (_use_recovery(conn, found) if recovery else _advance(conn, found)):  # a concurrent request used it first
            raise ApiError(400, "invalid_credentials", PASSWORD_WRONG)
        if conn.execute("UPDATE owner SET password_hash = ? WHERE id = 1 AND password_hash = ?",
                        (new_hash, owner["password_hash"])).rowcount != 1:
            raise ApiError(409, "password_changed", PASSWORD_RACED)
        ended = conn.execute("UPDATE session SET revoked = 1 WHERE revoked = 0 AND id_hash != ?", (session["id_hash"],)).rowcount
        # This one's old token ends too; if another request ended this session since the gate let it in, no fresh one
        if conn.execute("UPDATE session SET revoked = 1 WHERE revoked = 0 AND id_hash = ?", (session["id_hash"],)).rowcount != 1:
            raise ApiError(401, "session_revoked", "This session was ended. Log in again")
        token, csrf = _new_session(conn, request)
        audit_destination(conn, levels.OWN_ID, levels.OWN_NAME, "changed", ["owner.password"], ip, _sha256(token)[:16])
    _set_cookie(response, token)  # only once the write committed
    log.warning("Password changed in Settings%s; %d other session%s ended (ip=%s)", " with a recovery code" if recovery else "",
                ended, "" if ended == 1 else "s", ip)
    answer = {"sessions_ended": ended, "csrf_token": csrf}
    if recovery:
        answer["recovery_codes_left"] = recovery_status(conn)["left"]
    return answer


@router.get("/sessions")
def list_sessions(session: Session, conn: Conn) -> list[dict]:
    now = _now()
    rows = conn.execute(
        "SELECT * FROM session WHERE revoked = 0 AND expires_at > ? ORDER BY last_seen_at DESC", (_iso(now),)
    )
    out = []
    for row in rows:
        idle_end = _parse(row["last_seen_at"]) + IDLE_TTL
        if idle_end > now:
            out.append({
                "id": row["id_hash"][:16],
                "created_at": row["created_at"],
                "last_seen_at": row["last_seen_at"],
                "expires_at": _iso(min(idle_end, _parse(row["expires_at"]))),  # whichever limit comes first
                "user_agent": row["user_agent"],
                "ip": row["ip"],
                "current": row["id_hash"] == session["id_hash"],
            })
    return out


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: str, session: Session, conn: Conn) -> Response:
    if not re.fullmatch(r"[0-9a-f]{16}", session_id):
        raise ApiError(404, "not_found", "No such session")
    with conn:
        revoked = conn.execute(
            "UPDATE session SET revoked = 1 WHERE substr(id_hash, 1, 16) = ? AND revoked = 0", (session_id,)
        ).rowcount
    if not revoked:
        raise ApiError(404, "not_found", "No such session")
    response = Response(status_code=204)
    if session["id_hash"].startswith(session_id):
        _clear_cookie(response)
    return response


# --- Startup ------------------------------------------------------------------------------------------------


def init(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    app.state.fernet = fernet(settings)  # fail fast, before serving anything
    install_gate(app, "/ui/api/", _authorize)  # before security_headers, so they wrap its 401s and 403s

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        nonce = response.headers.get(STYLE_NONCE)
        if nonce is not None:
            del response.headers[STYLE_NONCE]
        # loam's headers, forced, but under /s/ and on a briefing's HTML: there a header the route set itself stays, its CSP
        # being stricter than this one (loam.share, loam.briefing: no script at all; the briefing's inline styles, in a
        # sandbox). Only those paths, so no other route can loosen them.
        if request.url.path == "/s" or request.url.path.startswith("/s/") or BRIEFING_HTML.fullmatch(request.url.path):
            for name, value in SECURITY_HEADERS.items():
                response.headers.setdefault(name, value)
        else:
            response.headers.update(SECURITY_HEADERS)
            api = request.url.path.startswith(("/ui/api/", "/api/", "/mcp"))
            if nonce and NONCE.fullmatch(nonce) and not api and response.headers.get("content-type", "").startswith("text/html"):
                response.headers["Content-Security-Policy"] = content_security_policy(nonce)  # the SPA's page (loam.app)
        # The Reader's image copies say themselves how long your browser keeps them: private, never shared. Only an
        # image itself: anything else there (404, 405) is no-store like the rest of the API.
        image = request.url.path.startswith("/ui/api/reading/images/") and response.status_code == 200
        if request.url.path.startswith(("/ui/api/", "/api/", "/mcp")) and not image:
            response.headers["Cache-Control"] = "no-store"
        return response

    # staff-engineer: the account being set up (pending_setup) lives in this process only; loam runs a single uvicorn
    # worker by design (docs/DESIGN.md). The setup link's token is in the database, so `loam setup-link` replaces it.
    app.state.pending_setup = None
    with closing(db.connect(settings.db_path)) as conn:
        if get_owner(conn) is None:  # every start makes a fresh link; the log keeps it, a fallback to install.sh's
            link = setup_link(settings.public_url, new_setup_token(conn))
            log.warning("Setup link: %s (works once, for %d minutes)", link, SETUP_MINUTES)
        else:
            with conn:
                conn.execute("DELETE FROM setup_token")
