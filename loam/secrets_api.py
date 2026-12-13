"""Settings → Secrets (ADR 0061): loam's own secret store, write-only, owner-only under /ui/api.

`GET /secrets` answers each saved name, when it was saved, whether it can be read with the key loam has, whether the
environment overrides it, and which integrations name it: never a value, its length or a hash. `POST /secrets` saves,
replaces and removes, several names in one change, for one fresh 6-digit code (loam.auth.fresh_code). Its checks run
cheapest first, and the code last, so a mistake in the request doesn't use it up: the body, the lockout, then each name
(one to remove must be saved; one to save mustn't be set in the environment or Infisical, which would win over it, ADR
0059's rule; this may call Infisical, never inside the write), then the code. The write claims the code's step, adds
the values to the scrub set (never for a refused request: it would grow what every log line and agent reply is
scrubbed through), and stores and audits each change in one transaction: a write that fails leaves the code usable.

The same gate guards where integrations send those secrets (`gated_create`, `gated_update`, for loam.integrations.api,
loam.gateway's accounts and loam.reader_inbox): a session alone could otherwise point one at a host of its own, and
loam would send the secret there on Test, Discover or a sync. Making an integration that names a secret, and changing an
integration's references or config but its kind's everyday fields (store.destination_changes), each need a fresh code.
So does a source's level, either way, and one made at any level but the one a new source starts at (ADR 0066,
store.level_changed). In this order: the body (422), the lockout (429), the code (400: code_required without one, so the page asks for it;
invalid_code for a wrong one, counted), its step claimed in the write that makes and audits the change
(`destination_log`, by integration and field names), so a refused request changes nothing and starts no sync.
"""

import json
import sqlite3
import threading
from collections.abc import Callable, Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, SecretStr

from loam import auth, bundle, db, secrets
from loam.http import ApiError, get_db
from loam.integrations import store as integration_store

MAX_NAMES = 20  # one integration's fields at once, with room
MAX_VALUE = 8192  # characters: a link with a token, a password, an API key
CHECKING_S = 600  # seconds a connect's values are scrubbed for while its check runs, before the write makes it for good
# staff-engineer: at most two connection checks at once (each may wait out several 30 s timeouts), so they can't take
# every worker thread; a third is 429 busy. Per process, which is all loam runs.
_CHECKS = threading.BoundedSemaphore(2)

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


class Change(BaseModel):
    code: auth.Code
    save: dict[str, SecretStr] = {}  # SecretStr: no repr, traceback or log of the model shows a value
    remove: list[str] = []


def _store(request: Request) -> secrets.SecretStore:
    store = request.app.state.integrations.secrets
    if not isinstance(store.stored, secrets.Stored):
        raise ApiError(503, "secrets_unavailable", "loam's store isn't available without LOAM_TOTP_KEY")
    return store


@owner_router.get("/secrets")
def list_secrets(request: Request, conn: Conn) -> dict:
    return {"secrets": secrets.listing(conn, _store(request).stored)}


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid", message)


def _checked(body: Change) -> dict[str, str]:
    """The values to save, once every name and value is one loam takes. A name that isn't one is never echoed: it may be
    a value pasted into the name's field."""
    save = {name: value.get_secret_value() for name, value in body.save.items()}
    names = [*save, *body.remove]
    if not names:
        raise _invalid("Nothing to save or remove")
    if len(names) > MAX_NAMES:
        raise _invalid(f"At most {MAX_NAMES} secrets in one change")
    if len(set(names)) < len(names):
        raise _invalid("A secret can't be saved and removed in one change, or named twice")
    for name in names:
        if not secrets.STORED_NAME.match(name):
            raise _invalid("A secret's name is capital letters, digits and _, starting with a letter, at most 64 characters")
        if why := secrets.reserved(name):
            raise _invalid(why)
    # #71: no field in loam takes the Claude subscription's token (Anthropic's terms); it goes in on the host. Refused here,
    # in a save only, never in secrets.reserved(): SecretStore.resolve asks that too, so a run couldn't read the token from
    # anywhere. One saved before this still runs, and can be removed.
    if bundle.CLAUDE_TOKEN in save:  # bundle's attribute, read here: bundle imports this module, through tokens
        raise _invalid(f"{bundle.CLAUDE_TOKEN}, your Claude subscription's token, isn't saved in the browser. Settings → Agents → "
                       "Providers → Claude shows the step on the computer loam runs on: install.sh --agents, from a release, "
                       "or scripts/claude-token.sh, in a checkout")
    for name, value in save.items():
        if why := _unkept(value):
            raise _invalid(f"{name}: {why}")
    return save


def _unkept(value: str) -> str | None:
    """Why loam's store won't keep this value, in words (never the value), or None."""
    try:
        value.encode()  # a lone surrogate (\ud800) is JSON but no text: never stored, scrubbed or answered
    except UnicodeEncodeError:
        return "that isn't text loam can keep"
    if len(value) < secrets.MIN_SCRUB_LEN:
        return f"that's too short to be a secret. loam takes {secrets.MIN_SCRUB_LEN} characters or more"
    if len(value) > MAX_VALUE:
        return f"that's longer than loam takes ({MAX_VALUE:,} characters)"
    return None


def _refuse_elsewhere(store: secrets.SecretStore, names) -> None:
    """409 for a name set in the environment or Infisical, which would win over loam's store (ADR 0059's rule); 503 while
    Infisical can't say. Before any write: this may call Infisical."""
    for name in names:
        try:
            where = store.elsewhere(name)
        except secrets.Unavailable:
            raise ApiError(503, "secrets_unavailable", f"loam can't reach Infisical to check whether it has {name}; nothing was "
                           "saved. Try again later") from None
        if where:
            raise ApiError(409, "secret_elsewhere", f"{name} is set on the computer loam runs on ({where}), and loam uses that "
                           "one. Remove it there first")


@owner_router.post("/secrets")
def change_secrets(body: Change, session: auth.Session, request: Request, conn: Conn) -> dict:
    store = _store(request)
    save = _checked(body)
    auth.refuse_if_locked(conn, request)
    for name in body.remove:
        if not conn.execute("SELECT 1 FROM stored_secret WHERE name = ?", (name,)).fetchone():
            raise ApiError(404, "not_found", f"{name} isn't saved in loam")
    _refuse_elsewhere(store, save)
    step = auth.fresh_code(conn, request, body.code, "A change to loam's secrets")
    ip = auth.client_ip(request)
    try:
        with db.write(conn):
            auth.claim_step(conn, step)
            for value in save.values():  # only now: a refused request never grows the scrub set
                secrets.remember(value)
            done = secrets.write(conn, store.stored, save, body.remove, ip, session["id_hash"][:16])
    except LookupError as exc:  # removed meanwhile: rolled back, the code with it
        raise ApiError(404, "not_found", f"{exc.args[0]} isn't saved in loam") from None
    secrets.log_changes(done, ip)  # committed: only now does the log say it happened
    return {"secrets": secrets.listing(conn, store.stored)}


# --- the gate on where integrations send their secrets ------------------------------------------------------------


def gated_create(conn: sqlite3.Connection, request: Request, session: sqlite3.Row, code: str, kind: str, config: dict,
                 refs: dict, create: Callable[[], sqlite3.Row], levelled: Sequence[str] = ()) -> sqlite3.Row:
    """An integration or account `create` makes, behind the gate: a fresh code when it names a secret, starts at
    another level than a new source does (store.level_changed, ADR 0066; an account's own `level` comes as `levelled`),
    or hands what comes in to an agent (store.wakes), its step claimed in the write that makes it and audits it.
    The rest of `create`'s checks (permission, one only, a hook's agent) are in that write: one that refuses rolls the
    claim back, so the code still works."""
    k = integration_store.kind_named(kind)
    fields = (integration_store.destination_changes(k, config, refs) + integration_store.level_changed(k, config) + list(levelled)
              + integration_store.wakes(k, config))
    said = integration_store.said(fields)
    step = auth.code_if_needed(conn, request, code, bool(fields), "A new integration that names a secret or a level", said)
    with db.write(conn):
        auth.claim_if_needed(conn, step, bool(fields), said)
        row = create()
        if fields:
            secrets.audit_destination(conn, row["id"], row["name"], "created", fields, auth.client_ip(request), session["id_hash"][:16])
    if fields:
        secrets.log_destination(row["id"], row["name"], "created", fields, auth.client_ip(request))
    return row


def gated_update(conn: sqlite3.Connection, request: Request, session: sqlite3.Row, code: str, integration_id: int,
                 changes: dict, update: Callable[[], sqlite3.Row], levelled: Callable[[], list[str]] = list) -> sqlite3.Row:
    """An integration or account `update` changes as `changes` say, behind the gate: a fresh code when they change where
    it sends its secrets, or its level (store.moves; an account's own `level` by `levelled`, ADR 0066), worked out again
    in the write (another request may have changed it since), which claims the code's step, makes the change and audits
    it."""

    def gated() -> list[str]:
        return integration_store.moves(integration_store.get_integration(conn, integration_id), changes) + levelled()

    fields = gated()
    step = auth.code_if_needed(conn, request, code, bool(fields), f"A gated change of integration {integration_id}", integration_store.said(fields))
    with db.write(conn):
        fields = gated()
        auth.claim_if_needed(conn, step, bool(fields), integration_store.said(fields))
        row = update()
        if fields:
            secrets.audit_destination(conn, integration_id, row["name"], "changed", fields, auth.client_ip(request), session["id_hash"][:16])
    if fields:
        secrets.log_destination(integration_id, row["name"], "changed", fields, auth.client_ip(request))
    return row


# --- connecting an integration with its secrets typed in, for one code (Settings → Setup, ADR 0062) ---------------


def secret_name(kind: str, integration_id: int, field: str) -> str:
    """The name loam saves a connected integration's secret under: ICS_12_URL, CALDAV_12_PASSWORD. Its integration's id is
    never reused, so neither is the name, and Settings → Secrets shows whose it is."""
    return f"{kind.upper().replace('-', '_')}_{integration_id}_{field.upper()}"


def gated_connect(conn: sqlite3.Connection, request: Request, session: sqlite3.Row, code: str, kind: str, config: dict,
                  values: dict[str, str], labels: dict[str, str], check: Callable[[], list],
                  create: Callable[[dict[str, str], list], sqlite3.Row]) -> sqlite3.Row:
    """A new integration and the secrets typed in with it, for one fresh code: each value saved in loam's store under a
    name loam picks (`secret_name`), the integration made naming them, both audited, in one write. `values`: the kind's
    secret fields, already checked as its config is; `labels`: each field in words, for a message. `check()` tries the
    connection with the values typed in (raising an ApiError in plain words), `create(refs, found)` makes the integration
    from what it found; both are the route's.

    In this order, cheapest first, so a mistake doesn't use up the code: the values (422), the lockout (429), the names
    (409 when one is set in the environment or Infisical or saved in loam already, 503 while Infisical can't say: never
    inside the write), the code (400). Only then are the values scrubbed, for CHECKING_S, as the check sends them and
    what it logs must be scrubbed; then the check, two at most at once (429 busy), outside any transaction (422 in plain
    words, counted against the lockouts by the route, nothing written, the code still unused); then the write, which
    claims the code's step and only then scrubs the values for good. Another integration made meanwhile would take the
    id the names were picked for: 409, rolled back with the claim, so the code still works."""
    store = _store(request)
    if not values:
        raise _invalid("Nothing to save")
    for field, value in values.items():
        if why := _unkept(value):
            raise _invalid(f"{labels[field]}: {why}")
    auth.refuse_if_locked(conn, request)
    integration_id = integration_store.next_id(conn)
    names = {field: secret_name(kind, integration_id, field) for field in values}
    _refuse_elsewhere(store, names.values())
    if taken := conn.execute(f"SELECT name FROM stored_secret WHERE name IN ({','.join('?' * len(names))})", [*names.values()]).fetchone():
        raise ApiError(409, "secret_taken", f"{taken[0]} is saved in loam already. Remove it in Settings → Secrets, then connect again")
    step = auth.code_if_needed(conn, request, code, True, f"Connecting a {kind}")
    for value in values.values():  # only now, the code accepted, and for a while: a refused request leaves no lasting trace
        secrets.remember_for(value, CHECKING_S)
    if not _CHECKS.acquire(blocking=False):
        raise ApiError(429, "busy", "loam is checking other connections right now. Try again in a minute")
    try:
        found = check()
    finally:
        _CHECKS.release()
    k = integration_store.kind_named(kind)
    fields = integration_store.destination_changes(k, config, names) + integration_store.level_changed(k, config)
    ip, by = auth.client_ip(request), session["id_hash"][:16]
    with db.write(conn):
        auth.claim_step(conn, step)
        for value in values.values():  # the change accepted: scrubbed for good, as POST /secrets does
            secrets.remember(value)
        done = secrets.write(conn, store.stored, {names[f]: v for f, v in values.items()}, [], ip, by)
        row = create(names, found)
        if row["id"] != integration_id or any(action != "saved" for _, action in done):
            raise ApiError(409, "conflict", "Something else was added to loam at that moment. Connect again")
        secrets.audit_destination(conn, row["id"], row["name"], "created", fields, ip, by)
    secrets.log_changes(done, ip)  # committed: only now does the log say it happened
    secrets.log_destination(row["id"], row["name"], "created", fields, ip)
    return row


def forget_connected(conn: sqlite3.Connection, row: sqlite3.Row, ip: str | None, session: str | None) -> list[tuple[str, str]]:
    """In the caller's write, after `row`, an integration, was deleted: the secrets loam named for it when Setup connected
    it (`secret_name`), that no integration left names, removed from loam's store and audited (`removed`). A name the
    owner chose is left as it is. Answers what was done, for `secrets.log_changes` once the write committed."""
    named = {name for field, name in json.loads(row["secret_refs_json"] or "{}").items() if name == secret_name(row["kind"], row["id"], field)}
    still = {name for (refs,) in conn.execute("SELECT secret_refs_json FROM integration") for name in json.loads(refs or "{}").values()}
    gone = [name for name in sorted(named - still) if conn.execute("SELECT 1 FROM stored_secret WHERE name = ?", (name,)).fetchone()]
    return secrets.write(conn, None, {}, gone, ip, session) if gone else []
