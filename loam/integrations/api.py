"""HTTP: the owner's integration routes (/ui/api only) and the shared /events route (both mounts).

Secret values never appear in any response: integrations carry references. Errors from a remote are
redacted to the host before they leave the server.

Making an integration that names a secret, and changing where one sends its secrets, each need a fresh 6-digit code
(ADR 0061's gate: loam.secrets_api.gated_create, gated_update). Settings → Setup connects one with its secrets typed
in, checked first and saved with it for one code (`POST /integrations/connect`, ADR 0062).
"""

import json
import logging
import re
import shutil
import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, ValidationError

from loam import agents, auth, db, goals, inbox, instance, levels, memory, private_rules, recurrence, run_changes, secrets, secrets_api, tags
from loam.errors import Invalid, NotFound
from loam.http import LOG_PAGE, ApiError, budget, fill, get_db, get_principal, get_today, written
from loam.integrations import caldav, core, engine, store, vault
from loam.secrets import log_changes, scrub

log = logging.getLogger("loam")
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]
Today = Annotated[date, Depends(get_today)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Permission = Literal["read", "read_write"]
MAX_WINDOW_DAYS = 500


def _env(request: Request) -> engine.Env:
    return request.app.state.integrations


def _scheduler(request: Request):
    return request.app.state.scheduler


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IntegrationCreate(_Body):
    kind: str
    name: Name
    permission: Permission = "read"
    default_tags: list[str] = []
    config: dict = {}
    secret_refs: dict[str, str] = {}
    interval_s: Annotated[int, Field(ge=60, le=86_400)] | None = None  # None: the kind's default (its `interval_s`, else 15 min)
    code: auth.Code = ""  # a fresh 6-digit code, when it names a secret (ADR 0061)


class IntegrationPatch(_Body):
    name: Name | None = None
    permission: Permission | None = None
    default_tags: list[str] | None = None
    config: dict | None = None
    secret_refs: dict[str, str] | None = None
    interval_s: Annotated[int, Field(ge=60, le=86_400)] | None = None
    enabled: bool | None = None
    code: auth.Code = ""  # a fresh 6-digit code, when it changes where the integration sends its secrets (ADR 0061)


class IntegrationRemove(_Body):
    name: str = ""  # the notes base kept in loam: its name, typed, as deleting it deletes the only copy of its notes


class SourcePatch(_Body):
    visible: bool | None = None
    tags_override: list[str] | None = None  # null: back to the integration's default tags
    permission_override: Literal["read"] | None = None
    time_block: bool | None = None  # where `b` puts a goal; one calendar at most, and it must be writable
    owner_only: bool | None = None  # only you write to it (a calendar: agent mentions in its events count)
    level: levels.Level | None = None  # a calendar's or a repository's (ADR 0066): any change takes a fresh code
    code: auth.Code = ""  # a fresh 6-digit code, when it changes the source's level (ADR 0066)


class LinkIn(_Body):
    goal_id: Annotated[str, StringConstraints(min_length=1, max_length=80)]


class GoalFromEvent(_Body):
    id: str | None = None  # a client-supplied ULID, like POST /goals


# --- owner routes -------------------------------------------------------------------------------------------------

owner_router = APIRouter()


@owner_router.get("/integrations/kinds")
def get_kinds() -> dict:
    """What can be added: each kind's capabilities, secret fields and config schema (for the Add form), and what it
    declares (ADR 0034 §1, §2): its ways in, sign-in and shapes, its default interval, what it is (`about`) and the script
    that signs it in (`signin_script`), which Settings shows as they are."""
    return {"kinds": [
        {"kind": name, "capabilities": sorted(k.capabilities), "secret_fields": list(k.secret_fields),
         "sync_mode": k.sync_mode, "item_type": k.item_type, "config_schema": k.Config.model_json_schema(),
         "ways_in": sorted(core.ways_in(k)), "signin": core.signin(k), "shapes": sorted(core.shapes(k)),  # the declared kind (ADR 0034 §1)
         "interval_s": getattr(k, "interval_s", store.DEFAULT_INTERVAL), "about": getattr(k, "about", None), "signin_script": getattr(k, "signin_script", None)}
        for name, k in sorted(core.KINDS.items())
        if core.in_sources(k)  # channels are added as accounts (loam.gateway); the library by loam; the Reader's mailbox in the Reader's settings
    ]}


@owner_router.get("/integrations")
def get_integrations(conn: Conn, request: Request) -> dict:
    """Calendars and other sources. A channel's integrations are accounts, listed under /accounts (loam.gateway); the
    Reader's library is the Reader's (loam.integrations.library), and its inbox the Reader's settings' (loam.reader_inbox)."""
    rows = [r for r in store.list_integrations(conn) if core.in_sources(core.KINDS.get(r["kind"]))]
    items = [store.integration_json(conn, r, syncing=_scheduler(request).is_running(r["id"])) for r in rows]
    return {"integrations": items, "attention": sum(1 for i in items if i["attention"])}


def _kept_in_loam(row: sqlite3.Row) -> bool:
    """The notes base kept in loam (ADR 0072): a vault with no git host, its folder the only copy of its notes."""
    return row["kind"] == vault.Vault.name and bool(store._loads(row["config_json"], {}).get("local"))


@owner_router.post("/integrations", status_code=201)
def post_integration(conn: Conn, request: Request, session: auth.Session, body: IntegrationCreate) -> dict:
    if core.is_channel(core.KINDS.get(body.kind)):
        raise Invalid(f"{body.kind} is a channel: add it under Settings → Channels, with its type and level")
    if core.is_local(core.KINDS.get(body.kind)):
        raise Invalid(f"loam makes the {body.kind} itself, when a document first comes in")
    if getattr(core.KINDS.get(body.kind), "page", None):
        raise Invalid(f"Set the {body.kind} in {core.KINDS[body.kind].page}")
    interval = body.interval_s or getattr(core.KINDS.get(body.kind), "interval_s", store.DEFAULT_INTERVAL)

    def create() -> sqlite3.Row:
        row = store.create_integration(conn, kind=body.kind, name=body.name, permission=body.permission, default_tags=body.default_tags,
                                       config=body.config, secret_refs=body.secret_refs, interval_s=interval)
        return _switched_on(conn, request, row) if _kept_in_loam(row) else row

    row = secrets_api.gated_create(conn, request, session, body.code, body.kind, body.config, body.secret_refs, create)
    return _first_sync(conn, request, row) if row["enabled"] else store.integration_json(conn, row, sources=True)


def _switched_on(conn: sqlite3.Connection, request: Request, row: sqlite3.Row) -> sqlite3.Row:
    """Notes kept in loam, just made (ADR 0072): no login to test and nothing to discover, so it's switched on at once."""
    store.upsert_sources(conn, row["id"], vault.Vault().discover(engine.make_ctx(_env(request), row, [])))
    return store.update_integration(conn, row["id"], {"enabled": True})


@owner_router.post("/vaults/start", status_code=201)
def start_writing(conn: Conn, request: Request, session: auth.Session, response: Response) -> dict:
    """The Notes page's and Setup's Start writing (#90): the notes base kept in loam (ADR 0072), made as Settings → Sources
    makes one, called Notes, `restricted`, switched on, its first sync started (`201`); or the one there is (`200`).
    Looked for and made in one write, so two presses at once, from two tabs say, answer the same base. Either way a sync
    is started unless one runs: a write waits for it (the run lock), so a note written at once never comes before the
    first sync, whichever press answers first."""
    config, made = {"local": True}, []

    def create() -> sqlite3.Row:
        if (row := conn.execute("SELECT * FROM integration WHERE kind = 'vault' AND json_extract(config_json, '$.local')").fetchone()) is not None:
            return row
        made.append(True)
        return _switched_on(conn, request, store.create_integration(conn, kind=vault.Vault.name, name="Notes", permission="read_write",
                                                                    default_tags=[], config=config, secret_refs={}, interval_s=vault.Vault.interval_s))

    row = secrets_api.gated_create(conn, request, session, "", vault.Vault.name, config, {}, create)
    if not made:
        response.status_code = 200
    return _first_sync(conn, request, row)


class Connect(_Body):
    kind: str
    config: dict = {}
    values: dict[str, SecretStr]  # the kind's secret fields as typed: saved in loam's store, under names loam picks
    permission: Permission = "read"  # read_write: "Let loam add events too", for a kind that can write
    code: auth.Code = ""  # a fresh 6-digit code: always, as it saves secrets


def _calendar_link(values: dict[str, str]) -> dict[str, str]:
    """A link to a calendar as a calendar app gives it: webcal:// is https:// ("a link to your calendar"). The link
    is the secret, so plain http only to this machine or your own network, as for a CalDAV server's password."""
    url = values["url"].strip()
    scheme, _, rest = url.partition("://")
    url = f"https://{rest}" if scheme.lower() in ("webcal", "webcals") else url
    if not re.match(r"^https?://[^\s/]+\S*$", url, re.IGNORECASE):
        raise Invalid("The link: that isn't a link. A calendar's starts with https:// or webcal://")
    try:
        return {"url": caldav.https_or_local(url)}
    except ValueError:
        raise Invalid("The link: it has to start with https:// (plain http only for a calendar on this machine or your own network)") from None


@dataclass(frozen=True)
class Connectable:
    """A kind Settings → Setup connects (ADR 0062), in plain words: its name when the remote gives none, the secret fields
    Setup takes (`secrets`; anything else is config), each field's name for a message, what's wrong with a config field
    it can't take (`bad_config`, by field), and what to say when the check fails, as the remote refused the login
    (`refused`) or answered, but not as one of these does (`not_found`). `tidy`: the values as typed, as the kind takes
    them. A kind not here isn't connected from Setup."""
    name: str
    secrets: tuple[str, ...]
    labels: dict[str, str]
    refused: str
    not_found: str
    bad_config: dict[str, str] = field(default_factory=dict)
    tidy: Callable[[dict[str, str]], dict[str, str]] = lambda values: values
    read_only: str = ""  # what to say when the login may read but not write (core.ReadOnly); empty: as `refused`


CONNECTABLE = {
    "ics": Connectable(
        name="Your calendar", secrets=("url",), labels={"url": "The link"}, tidy=_calendar_link,
        refused="That calendar refused the link: it may be an old one. Make a new link in your calendar and paste it here.",
        not_found="loam reached that address, but didn't get a calendar from it. Check you copied the whole link, or try again later."),
    "caldav": Connectable(  # the username in the config: it isn't a secret (the owner, 2026-11-27)
        name="Your calendar", secrets=("password",), labels={"username": "The username", "password": "The password"},
        refused="The username or password was refused. If your provider has app passwords, make one for loam and use it here.",
        not_found="loam reached that server, but didn't find your calendars there. Check the server's address, or try again later.",
        bad_config={"url": "The server's address starts with https://, like https://caldav.example.org (plain http only for a "
                           "server on this machine or your own network)",
                    "username": "The username: loam needs it, at most 256 characters"}),
}
UNREACHABLE = "loam couldn't reach that address. Check it, and that the server is online."


def tried(conn: sqlite3.Connection, request: Request, kind: type, spec: Connectable, config: dict, values: dict[str, str]) -> list:
    """What the kind finds with these values typed in (gated_connect's check, ADR 0062), or 422 check_failed in `spec`'s
    plain words, never a status or a value, the failure counted against the login's lockouts. For the route of each
    item Setup connects: this one, the gateway's for your mail, the Reader's mailbox's and the vault's (connect_vault)."""
    try:
        return engine.try_connection(_env(request), kind, config, values)
    except core.IntegrationError as exc:  # its message names a host, never a value; scrubbed all the same
        log.info("Connecting a %s: the check failed: %s (ip=%s)", kind.name, scrub(str(exc)), auth.client_ip(request))
        auth.count_failure(conn, request)  # as a wrong code: one code can't buy unlimited tries at a password elsewhere
        said = UNREACHABLE if isinstance(exc, core.Unreachable) else (spec.read_only or spec.refused) if isinstance(exc, core.ReadOnly) \
            else spec.refused if isinstance(exc, core.AuthError) else spec.not_found
        raise ApiError(422, "check_failed", said) from None


@owner_router.post("/integrations/connect", status_code=201)
def connect_integration(conn: Conn, request: Request, session: auth.Session, body: Connect) -> dict:
    """Settings → Setup's connect (ADR 0062): an integration and the secrets typed in with it, for one fresh
    code. The connection is tried with them first, and what went wrong is said in plain words, never a status or a value;
    then the secrets, the integration (read only, its sources found, enabled) and both audits are one write, and its
    first sync starts. A refused request writes nothing and starts no sync (secrets_api.gated_connect has the order)."""
    spec, kind = CONNECTABLE.get(body.kind), core.KINDS.get(body.kind)
    if spec is None or kind is None:
        raise Invalid(f"loam connects only {' or '.join(sorted(CONNECTABLE))} here")
    try:
        config = kind.Config.model_validate(body.config).model_dump()
    except ValidationError as exc:
        where = exc.errors()[0].get("loc") or ("",)
        raise Invalid(spec.bad_config.get(str(where[0]), "loam can't take those settings")) from None
    if missing := [f for f in store.secret_fields_for(kind, config)[0] if f not in spec.secrets]:  # one Setup takes in the config
        raise Invalid(spec.bad_config.get(missing[0], f"{spec.labels.get(missing[0], missing[0])}: loam needs it"))
    if set(body.values) != set(spec.secrets):
        raise Invalid(f"The {body.kind} kind takes {' and '.join(spec.secrets)} here")
    store.check_permission(kind, body.permission)
    values = spec.tidy({field: value.get_secret_value() for field, value in body.values.items()})

    def check() -> list:
        return tried(conn, request, kind, spec, config, values)

    def create(refs: dict[str, str], found: list) -> sqlite3.Row:
        name = (found[0].name if len(found) == 1 else "")[:60].strip() or spec.name
        return _made(conn, kind, name, body.permission, config, refs, found)

    row = secrets_api.gated_connect(conn, request, session, body.code, body.kind, config, values, spec.labels, check, create)
    return _first_sync(conn, request, row)


def _made(conn: sqlite3.Connection, kind: type, name: str, permission: str, config: dict, refs: dict[str, str], found: list) -> sqlite3.Row:
    """In gated_connect's write: the integration, its sources as the check found them, switched on."""
    row = store.create_integration(conn, kind=kind.name, name=name, permission=permission, default_tags=[], config=config,
                                   secret_refs=refs, interval_s=getattr(kind, "interval_s", store.DEFAULT_INTERVAL))
    store.upsert_sources(conn, row["id"], found)
    return store.update_integration(conn, row["id"], {"enabled": True})


def _first_sync(conn: sqlite3.Connection, request: Request, row: sqlite3.Row) -> dict:
    """Connected: its first sync starts now, and it answers as GET /integrations/{id} does."""
    _scheduler(request).spawn_from_thread(request.app.state.loop, row["id"], "manual")
    return store.integration_json(conn, row, syncing=_scheduler(request).is_running(row["id"]), sources=True)


# Settings → Setup's "Your notes" (part d; ADR 0062): a vault, a git repository of Markdown notes that loam
# reads and writes. Its own route, not an entry in CONNECTABLE: a vault takes the screen's three fields and nothing else
# (its level, hidden paths and the rest stay Settings → Sources'), one repository is one vault, and loam writes to it.
NOTES = Connectable(
    name="Notes", secrets=("token",), labels={"token": "The access token"},
    refused="The token was refused, or there's no repository at that address it can open. Check the address, and that the "
            "token may read and write this repository.",
    not_found="loam reached that repository, but couldn't find a branch to read. Check the branch's name, or leave it empty. "
              "An empty repository needs one commit first, a README will do. Or try again later.",
    bad_config={"url": "The address: loam takes the repository's https:// address, like https://git.example.org/owner/notes.git, "
                       "with no token or password in it",
                "branch": "The branch: letters, digits and . _ / - only. Leave it empty for the repository's own"},
    read_only="That token can read the repository but not write to it: give it write access, then connect again.")


class _Writable(vault.Vault):
    """A vault as Setup tries it (the owner, 2026-11-28): its branch found, then whether the token may write, as loam
    writes to it (vault.Vault.may_push)."""

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        found = super().discover(ctx)
        self.may_push(ctx)
        return found


def _connected(conn: sqlite3.Connection, url: str) -> None:
    """409 while a vault has this repository, however its address is spelled (vault.repository_key): a second one would
    clone and push to it twice."""
    key = vault.repository_key(url)
    for row in conn.execute("SELECT name, config_json FROM integration WHERE kind = 'vault'"):
        if vault.repository_key(json.loads(row["config_json"] or "{}").get("url") or "") == key:
            raise ApiError(409, "exists", f"That repository is connected already, as {row['name']}. Change it in Settings → Sources")


class VaultConnect(_Body):
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
    branch: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""  # empty: the repository's own
    token: SecretStr  # saved in loam's store under a name loam picks; it reaches only git's environment
    code: auth.Code = ""  # a fresh 6-digit code: always, as it saves a secret


@owner_router.post("/vaults/connect", status_code=201)
def connect_vault(conn: Conn, request: Request, session: auth.Session, body: VaultConnect) -> dict:
    """Settings → Setup's "Your notes" (ADR 0062): a vault and its access token, for one fresh code, the
    repository tried with the token first (the kind's discover, an authenticated ls-remote, then a dry-run push that
    sends nothing: the token must be able to write; secrets_api.gated_connect has the order). Made as
    scripts/vault-add.sh makes one: read and write, synced every 5 minutes, `restricted` (vault.DEFAULT: reading it raises a run to restricted), no
    tag, switched on, cloned by its first sync into loam's own folder for it (/data/vaults/<id>).
    No agent reads it until you grant one. Only https: git runs with every other protocol refused. One repository, one
    vault: 409 while one has it, before the lockout and the code, and again in the write for one made meanwhile."""
    try:
        config = vault.VaultConfig.model_validate({"url": body.url, "branch": body.branch}).model_dump()
    except ValidationError as exc:
        where = str((exc.errors()[0].get("loc") or ("",))[0])
        raise Invalid(NOTES.bad_config.get(where, NOTES.bad_config["url"])) from None
    token = body.token.get_secret_value().strip()
    # staff-engineer: the credential helper prints it as a line of git's credential protocol, so a line end in it could
    # add another; a token is one word
    if any(c.isspace() or unicodedata.category(c)[0] == "C" for c in token):
        raise Invalid("The access token: that isn't one. A token is one word, with no spaces")
    _connected(conn, config["url"])
    values = {"token": token}
    name = PurePosixPath(urlsplit(config["url"]).path).name.removesuffix(".git")[:60].strip() or NOTES.name  # the repository's

    def create(refs: dict[str, str], found: list) -> sqlite3.Row:
        _connected(conn, config["url"])  # made meanwhile: refused in the write, which rolls back with the code's claim
        return _made(conn, vault.Vault, name, "read_write", config, refs, found)

    row = secrets_api.gated_connect(conn, request, session, body.code, vault.Vault.name, config, values, NOTES.labels,
                                    lambda: tried(conn, request, _Writable, NOTES, config, values), create)
    return _first_sync(conn, request, row)


@owner_router.get("/integrations/{integration_id}")
def get_integration(conn: Conn, request: Request, integration_id: int) -> dict:
    row = store.get_integration(conn, integration_id)
    out = store.integration_json(conn, row, syncing=_scheduler(request).is_running(integration_id), sources=True)
    out["log"] = store.list_log(conn, integration_id)
    # a base kept in loam that only you get out of (vault.Keepable): its page offers `keep`
    out["keep"] = _kept_in_loam(row) and row["health"] == "needs_attention" and vault.KEEP in (row["last_error"] or "")
    if row["kind"] == "honcho":  # your past words, sent by scripts/memory-backfill.sh: null before it ran
        out["backfill"] = memory.backfilled(conn)
    return out


@owner_router.patch("/integrations/{integration_id}")
def patch_integration(conn: Conn, request: Request, session: auth.Session, integration_id: int, body: IntegrationPatch) -> dict:
    changes = body.model_dump(exclude_unset=True, exclude={"code"})
    for required in ("name", "permission", "default_tags", "config", "secret_refs", "interval_s", "enabled"):
        if required in changes and changes[required] is None:
            raise Invalid(f"{required} cannot be null")
    was = store.get_integration(conn, integration_id)
    if page := getattr(store.kind_of(was), "page", None):  # its own page knows what a change means (the inbox asks again)
        raise Invalid(f"Change the {was['kind']} in {page}")
    if changes.get("enabled") is False and core.is_local(store.kind_of(was)):
        raise Invalid(f"The {was['kind']} can't be switched off: the Reader would be empty")
    row = secrets_api.gated_update(conn, request, session, body.code, integration_id, changes, lambda: store.update_integration(conn, integration_id, changes))
    reconfigured = "config" in changes or "secret_refs" in changes
    if row["enabled"] and core.pulls(store.kind_of(row)) and (reconfigured or (changes.get("enabled") and not was["enabled"])):
        _scheduler(request).spawn_from_thread(request.app.state.loop, integration_id, "manual")  # don't wait for the next tick
    return store.integration_json(conn, row, syncing=_scheduler(request).is_running(integration_id), sources=True)


@owner_router.delete("/integrations/{integration_id}", status_code=204)
def delete_integration(conn: Conn, request: Request, session: auth.Session, integration_id: int,
                       body: IntegrationRemove | None = None) -> Response:
    """Under the run lock, so a sync can't put back a clone it was making. A kind's files (a vault's clone, and any
    clone a run cut short left beside it) go with it. A login loam holds for it (Granola's) is signed out, best effort,
    and forgotten. The secrets loam named for it when Settings → Setup connected it go too, in the same write, audited
    (ADR 0062). Never the Reader's library: it holds the only copy of its documents and highlights. The notes base kept in
    loam (ADR 0072) is the only copy of its notes, so deleting it takes its `name` too, as typed; and its folder stays when
    another vault has it since a restore (vault.Repo.spare)."""
    integration = store.get_integration(conn, integration_id)
    kind = store.kind_of(integration)
    if core.is_local(kind):
        raise Invalid(f"The {integration['kind']} can't be deleted: it holds the only copy of your documents and highlights")
    local = _kept_in_loam(integration)
    if local and (body is None or body.name.strip() != integration["name"]):
        raise Invalid("These notes are kept only in loam: type the base's name to delete them")
    folder = core.workdir(_env(request).settings.db_path, kind, integration_id)
    with _scheduler(request).holding(integration_id, place="source"):
        if getattr(kind, "held_login", False):
            try:
                kind().sign_out(engine.make_ctx(_env(request), integration, []))
            except Exception as exc:  # signed out or not, loam forgets the login
                log.info("Integration %s: the sign-out didn't answer (%s); the login is forgotten all the same", integration_id, type(exc).__name__)
            kind.forget(conn)
        ip = auth.client_ip(request)
        with db.write(conn):
            store.delete_integration(conn, integration_id)
            forgotten = secrets_api.forget_connected(conn, integration, ip, session["id_hash"][:16])
        log_changes(forgotten, ip)
        if folder and (local or not vault.only_copy(folder)):
            shutil.rmtree(folder, ignore_errors=True)
            for leftover in folder.parent.glob(f".{folder.name}.*"):
                shutil.rmtree(leftover, ignore_errors=True)
    return Response(status_code=204)


@owner_router.post("/integrations/{integration_id}/keep")
def keep_integration(conn: Conn, request: Request, integration_id: int) -> dict:
    """Keep the notes as they are now (ADR 0072): for the notes base kept in loam that needs attention because its branch
    went back over saved notes, or a note's copy in git and its file are both damaged (vault.Vault.keep). The folder is
    committed as it is, under the run lock, the cursor set so the next sync lists every note, and that sync starts.
    Yours alone (/ui/api); `422` for any other source, or a base that needs nothing kept."""
    row = store.get_integration(conn, integration_id)
    if not _kept_in_loam(row):
        raise Invalid("Only notes kept in loam are kept as they are")
    refused = None
    with _scheduler(request).holding(integration_id, place="source"):
        source = next(s for s in store.list_sources(conn, integration_id) if s["remote_id"] == vault.SOURCE_ID)  # under the lock: a Keep before this one moved it
        try:
            cursor = vault.Vault().keep(engine.make_ctx(_env(request), row, []), source["cursor"])
        except core.Refused as exc:
            refused = str(exc)
        except core.IntegrationError as exc:
            raise ApiError(409, "not_kept", scrub(engine._classify(exc)[0])) from None
        else:
            with db.write(conn):
                conn.execute("UPDATE integration_source SET cursor = ? WHERE id = ?", (cursor, source["id"]))
    if refused is None:
        store.add_log(conn, integration_id, trigger="manual", action="write", outcome="ok",
                      message=f"{source['name']}: kept the notes as they were in the folder", by=get_principal(request))
    # the sync that clears its attention, started once the lock is free: also after a Keep refused, which may have held
    # it while the one that kept them started theirs (a sync that finds the lock taken doesn't run)
    _scheduler(request).spawn_from_thread(request.app.state.loop, integration_id, "manual")
    if refused:
        raise Invalid(refused)
    return store.integration_json(conn, store.get_integration(conn, integration_id), syncing=True, sources=True)


@owner_router.post("/integrations/{integration_id}/test")
def test_integration(conn: Conn, request: Request, integration_id: int) -> dict:
    """Which secret references resolve ("✓ secret found" / "✗ not found"). Values stay on the server."""
    return engine.test_secrets(_env(request), conn, integration_id)


@owner_router.post("/integrations/{integration_id}/discover")
def discover_integration(conn: Conn, request: Request, integration_id: int) -> dict:
    sources = engine.discover(_env(request), conn, integration_id)
    integration = store.get_integration(conn, integration_id)
    return {"sources": [store.source_json(s, integration) for s in sources]}


@owner_router.patch("/integrations/{integration_id}/sources/{source_id}")
def patch_source(conn: Conn, request: Request, session: auth.Session, integration_id: int, source_id: int, body: SourcePatch) -> dict:
    """A source's settings. A change of a calendar's or a repository's level takes a fresh code, either way (ADR 0066),
    asked once that level can apply there (store.level_moves); a calendar's Only me stays free."""
    changes = body.model_dump(exclude_unset=True, exclude={"code"})
    for required in ("visible", "time_block", "owner_only", "level"):
        if required in changes and changes[required] is None:
            raise Invalid(f"{required} cannot be null")
    needed = store.level_moves(conn, integration_id, source_id, changes)
    step = auth.code_if_needed(conn, request, body.code, needed, f"The level of source {source_id} of integration {integration_id}",
                               levels.CODE_NEEDED)
    row = store.update_source(conn, integration_id, source_id, changes, step, auth.client_ip(request), session["id_hash"][:16])
    return store.source_json(row, store.get_integration(conn, integration_id))


class LevelsPatch(_Body):
    goals: levels.Level | None = None
    contacts: levels.Level | None = None
    reading: levels.Level | None = None
    profile_read: levels.Level | None = None  # what reading your profile counts as
    profile_write: levels.Level | None = None  # what your profile is as a destination
    code: auth.Code = ""  # a fresh 6-digit code: every change of a level takes one (ADR 0066)


@owner_router.get("/levels")
def get_levels(conn: Conn) -> dict:
    """Loam's own levels (loam.levels.OWN): goals, contacts, the reading library, and your profile's two."""
    return levels.own(conn)


@owner_router.get("/levels/reach")
def get_level_reach(conn: Conn) -> dict:
    """What else decides an agent's level, for the Access tab to say before you save (loam.agents.reach, needs): each
    visible calendar with its level (all goals reads their events), and whether there's a profile to hand an agent cleared
    for its read level (`profile_held`: a USER.md with text, or memory on)."""
    return {"calendars": [{"name": n, "level": lv} for n, lv in agents.calendars(conn)], "profile_held": agents.profile_held(conn)}


@owner_router.patch("/levels")
def patch_levels(conn: Conn, request: Request, session: auth.Session, body: LevelsPatch) -> dict:
    """Change loam's own levels (ADR 0066): a fresh code when any changes, worked out again in the write, which claims it,
    makes the change and audits it in destination_log (`levels.<key>`, loam.levels.OWN_ID). The same values again change
    nothing and need none."""
    asked = {k: v for k, v in body.model_dump(exclude_unset=True, exclude={"code"}).items() if v is not None}

    def moved() -> list[str]:
        now = levels.own(conn)
        return [k for k, v in asked.items() if v != now[k]]

    step = auth.code_if_needed(conn, request, body.code, bool(moved()), "A change of loam's own levels", levels.CODE_NEEDED)
    ip, by = auth.client_ip(request), session["id_hash"][:16]
    with db.write(conn):
        fields = moved()
        auth.claim_if_needed(conn, step, bool(fields), levels.CODE_NEEDED)
        if fields:
            conn.execute(f"UPDATE owner SET {', '.join(f'{levels.OWN[k][0]} = ?' for k in fields)}", [asked[k] for k in fields])
            secrets.audit_destination(conn, levels.OWN_ID, levels.OWN_NAME, "changed", [f"levels.{k}" for k in fields], ip, by)
    if fields:
        secrets.log_destination(levels.OWN_ID, levels.OWN_NAME, "changed", [f"levels.{k}" for k in fields], ip)
    return levels.own(conn)


@owner_router.post("/integrations/{integration_id}/sync", status_code=202)
def sync_integration(conn: Conn, request: Request, integration_id: int) -> dict:
    """Sync now: bypasses backoff and needs_attention. 409 while a run (or a timed-out run's thread) is busy; 422 for a
    kind loam doesn't pull (its items come pushed)."""
    row = store.get_integration(conn, integration_id)
    if not core.pulls(store.kind_of(row)):
        raise Invalid(f"loam doesn't sync a {row['kind']} integration: what it has comes pushed to loam")
    if not _scheduler(request).spawn_from_thread(request.app.state.loop, integration_id, "manual"):
        raise ApiError(409, "busy", "A sync is already running")
    return {"status": "started"}


@owner_router.get("/integrations/{integration_id}/log")
def get_log(conn: Conn, integration_id: int, limit: Annotated[int, Query(ge=1, le=store.LOG_KEEP)] = LOG_PAGE,
            before: Annotated[int | None, Query(ge=1)] = None) -> dict:
    """The sync log, newest first: `limit` rows, older than row `before` for the next page."""
    store.get_integration(conn, integration_id)
    return {"log": store.list_log(conn, integration_id, limit, before)}


@owner_router.post("/integrations/{integration_id}/acknowledge", status_code=204)
def acknowledge_integration(conn: Conn, integration_id: int) -> Response:
    store.acknowledge(conn, integration_id)
    return Response(status_code=204)


# --- events: shared (both mounts) ------------------------------------------------------------------------------------

router = APIRouter()


@router.get("/events")
def get_events(
    conn: Conn,
    request: Request,
    from_: Annotated[date, Query(alias="from")],
    to: date,
    tag: Annotated[list[str], Query()] = [],
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """Events of visible calendars overlapping [from, to), with their effective tags and linked goal ids. To an agent, as
    many as fit the answer budget from `offset`, `next_offset` reading on: one day can hold more than fit."""
    if to <= from_:
        raise Invalid("to must be after from")
    if (to - from_).days > MAX_WINDOW_DAYS:
        raise Invalid(f"the window must be at most {MAX_WINDOW_DAYS} days")
    env = _env(request)
    rows = _within(conn, request, store.list_events(conn, from_, to, env.settings.timezone, tag), listing=True)
    links = _links(conn, request, rows)
    win = engine.window(env.now())
    tz = ZoneInfo(env.settings.timezone)
    events = [store.event_json(r, links.get((r["source_id"], r["remote_key"]), [])) for r in rows]
    cap, level = _cap(conn, request), {r["id"]: levels.rank(r["level"]) for r in conn.execute("SELECT id, level FROM integration_source")}
    calendars = [c for c in store.calendars_json(conn) if level.get(c["source_id"], len(levels.LEVELS) - 1) <= cap]  # its legend: the same
    rest = {"calendars": calendars, "total": len(events),
            "window": {"from": win.start.astimezone(tz).date().isoformat(), "to": win.end.astimezone(tz).date().isoformat()}}
    return fill(events, offset, len(events), lambda page, after: {"events": list(page), **rest, "next_offset": after}, budget(request))


def _within(conn: sqlite3.Connection, request: Request, rows: list[sqlite3.Row], *, listing: bool = False) -> list[sqlite3.Row]:
    """The events the caller is handed (ADR 0066 section 4, loam.tokens.READS: `calendar`), each at its level: its
    calendar's, or `private` when it's #private (by rule: loam.private_rules). None above what it's handed
    (agents.handable: an agent's clearance, under a run's ceiling; outside a run, its level), and a run raised to the
    highest among them, before it answers. `listing`: a list, which leaves #private events out for a run not yet at
    `private` (loam.private_rules.leaves_out), so reading a calendar doesn't raise it; one asked for by its id is handed.
    You get all."""
    principal = getattr(request.state, "principal", agents.OWNER_ID)
    if principal == agents.OWNER_ID or not rows:
        return rows
    run_id, cap = getattr(request.state, "in_run", None), _cap(conn, request)
    calendars = {r["id"]: r for r in conn.execute(f"SELECT id, name, level FROM integration_source WHERE id IN ({','.join('?' * len(rows))})",
                                                    [r["source_id"] for r in rows])}
    ruled = private_rules.events(conn, rows)
    if ruled and listing and private_rules.leaves_out(conn, principal, run_id):
        rows = [r for r in rows if r["id"] not in ruled]

    def level(r: sqlite3.Row) -> tuple[int, str]:
        c = calendars[r["source_id"]]
        if r["id"] in ruled:
            return private_rules.PRIVATE, f"a #private event in the calendar {c['name']}"
        return levels.rank(c["level"]), f"the calendar {c['name']}, {c['level']}"

    rows = [r for r in rows if level(r)[0] <= cap]
    if (top := max((level(r) for r in rows), key=lambda lv: lv[0], default=None)) is not None:
        agents.taint(conn, run_id, *top)
    return rows


def _cap(conn: sqlite3.Connection, request: Request) -> int:
    """The highest calendar level (a rank) the caller is handed (agents.handable): you, every one."""
    principal = getattr(request.state, "principal", agents.OWNER_ID)
    return agents.handable(conn, principal, getattr(request.state, "in_run", None))


@router.get("/events/{item_id}")
def get_event(conn: Conn, request: Request, item_id: int) -> dict:
    """One event of a visible calendar, with its description and the goals linked to it (`goal_ids`)."""
    row = store.get_item(conn, item_id)
    if not (row["visible"] and row["enabled"]) or not _within(conn, request, [row]):
        raise NotFound("No such event")
    return store.event_json(row, _links(conn, request, [row])[(row["source_id"], row["remote_key"])])


def _links(conn: sqlite3.Connection, request: Request, rows: list[sqlite3.Row]) -> dict:
    """The goals linked to each event (store.links_for), less those hidden from the caller: a `#private` one, from an
    agent that reads below `private` (goals.hidden)."""
    links, gone = store.links_for(conn, rows), goals.hidden(conn, getattr(request.state, "principal", agents.OWNER_ID))
    return {k: [g for g in ids if inbox.thread_of(g) not in gone] for k, ids in links.items()} if gone else links


def goal_for_event(request: Request, conn: sqlite3.Connection, event_id: int, goal_id: str | None) -> tuple[dict, Callable[[str, int], None]]:
    """`event_id` on POST /goals, before anything is written: the new goal's slot and tags from the event, as
    "Make a goal" in the UI gives it, and how to link it, inside the goal's write. One goal per event: when a live
    goal is linked to it already, 409 event_linked names it, so an agent adds to that goal instead (one hidden from the
    caller, a `#private` goal below what it reads, isn't named); a retry with that goal's own `id` goes through
    (the create answers the goal it made, if the caller reads it: goals._check_retry)."""
    row = store.get_item(conn, event_id)
    if not (row["visible"] and row["enabled"]) or not _within(conn, request, [row]):  # the goal takes its slot and tags: a read
        raise NotFound("No such event")
    key = (row["source_id"], row["remote_key"])
    if (linked := store.links_for(conn, [row])[key]) and goal_id not in linked:
        named = _links(conn, request, [row])[key]
        raise ApiError(409, "event_linked", f"Event {event_id} already has {f'goal {named[0]}' if named else 'a goal'}: add to that goal instead")
    d, start_time, end_time = store.local_slot(row, _env(request).settings.timezone)
    slot = {"horizon": "day", "date": d, "start_time": start_time, "end_time": end_time, "tags": store._event_tags(row)}

    def link(new_id: str, principal: int) -> None:  # inside the goal's write: two creates at once can't both link
        if [g for g in store.links_for(conn, [row])[(row["source_id"], row["remote_key"])] if g != new_id]:
            raise ApiError(409, "event_linked", f"Event {event_id} already has a goal: add to that goal instead")
        store.link(conn, row["source_id"], row["remote_key"], new_id, principal)

    return slot, link


# --- events: owner-only writes (links and "make a goal") -------------------------------------------------------------

events_owner_router = APIRouter()


@events_owner_router.post("/events/{item_id}/goal", status_code=201)
def goal_from_event(conn: Conn, request: Request, principal: Principal, today: Today, item_id: int, body: GoalFromEvent | None = None) -> dict:
    """"Make a goal from this event": a day goal with the event's time and tags, linked back."""
    row = store.get_item(conn, item_id)
    d, start_time, end_time = store.local_slot(row, _env(request).settings.timezone)
    data = {"id": body.id if body else None, "title": row["title"], "horizon": "day", "date": d, "parent_id": None, "notes_md": "",
            "color": None, "start_time": start_time, "end_time": end_time, "done_date": None, "tags": store._event_tags(row), "recur": None,
            "private": bool(private_rules.events(conn, [row]))}  # it takes a #private event's title
    goal, _ = goals.create(conn, data, principal)
    store.link(conn, row["source_id"], row["remote_key"], goal["id"], principal)
    return goals.to_json(conn, goal, today)


@events_owner_router.post("/events/{item_id}/links", status_code=201)
def link_event(conn: Conn, principal: Principal, today: Today, item_id: int, body: LinkIn) -> dict:
    row = store.get_item(conn, item_id)
    goal = goals.find(conn, body.goal_id)  # 404 if there's no such goal or occurrence
    store.link(conn, row["source_id"], row["remote_key"], goal["id"], principal)
    return {"goal_ids": store.links_for(conn, [row])[(row["source_id"], row["remote_key"])]}


@events_owner_router.delete("/events/{item_id}/links/{goal_id}", status_code=204)
def unlink_event(conn: Conn, item_id: int, goal_id: str) -> Response:
    row = store.get_item(conn, item_id)
    if not store.unlink(conn, row["source_id"], row["remote_key"], goal_id):
        raise NotFound("No such link")
    return Response(status_code=204)


# --- events: writes, for the owner and for tokens with the `calendar` scope --------------------------------------------


def require_calendar(request: Request) -> None:
    """Writing calendar events is its own permission: the owner has it, a token only if it was given it."""
    if "calendar" not in getattr(request.state, "scopes", frozenset()):
        raise ApiError(403, "scope", "This token can't write calendar events")


events_write_router = APIRouter(dependencies=[Depends(require_calendar)])
Text = Annotated[str, StringConstraints(max_length=5000)]
Day = date  # the field below named `date` would shadow the type inside the class


class EventIn(_Body):
    """An event's fields. Timed: start and end with an offset (any zone). All day: date and end_date, the last day."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] | None = None
    all_day: bool | None = None
    start: datetime | None = None
    end: datetime | None = None
    date: Day | None = None
    end_date: Day | None = None
    location: Annotated[str, StringConstraints(max_length=500)] | None = None
    description: Text | None = None


class EventCreate(EventIn):
    source_id: int | None = None  # left out: the time-block calendar
    id: Annotated[str, StringConstraints(pattern=r"^[0-9A-HJKMNP-TV-Z]{26}$")] | None = None  # a ULID: retrying the same create is safe


def _length(row: sqlite3.Row | None) -> timedelta | None:
    """How long a stored event lasts: a move that gives only a new start keeps it."""
    if row is None:
        return None
    if row["all_day"]:
        return date.fromisoformat(row["end_date"]) - date.fromisoformat(row["start_date"])
    return datetime.fromisoformat(row["ends_at"]) - datetime.fromisoformat(row["starts_at"]) if row["ends_at"] else None


def _fields(body: EventIn, stored: sqlite3.Row | None = None) -> dict:
    """The adapter's fields from the request: UTC datetimes, or dates with an exclusive end. On an update
    (`stored` given) a new start or date without an end keeps the event's length."""
    sent = body.model_dump(exclude_unset=True)
    if "title" in sent and not sent["title"]:
        raise Invalid("title cannot be empty")
    out: dict = {k: sent[k] for k in ("title", "location", "description") if k in sent}
    length = _length(stored)
    if body.all_day or (body.all_day is None and body.date is not None):
        if body.date is None:
            raise Invalid("an all-day event needs a date")
        days = length if stored is not None and stored["all_day"] and length else timedelta(days=1)
        end = body.end_date + timedelta(days=1) if body.end_date else body.date + days
        if end <= body.date:
            raise Invalid("end_date must not be before date")
        out |= {"all_day": True, "start_date": body.date, "end_date": end}
    elif body.start is not None:
        if body.start.tzinfo is None or (body.end is not None and body.end.tzinfo is None):
            raise Invalid("start and end need a timezone offset, e.g. 2026-10-24T09:00:00+02:00")
        keep = length if stored is not None and not stored["all_day"] and length else timedelta(minutes=30)
        end = body.end or body.start + keep
        if end <= body.start:
            raise Invalid("end must be after start")
        out |= {"all_day": False, "starts_at": body.start.astimezone(UTC), "ends_at": end.astimezone(UTC)}
    elif stored is None or body.end is not None or body.end_date is not None or body.all_day is not None:
        raise Invalid("give start (and end), or date for an all-day event")
    if stored is None and not out.get("title"):
        raise Invalid("title is required")
    return out


def _unchanged(fields: dict, row: sqlite3.Row) -> dict:
    """Leave out what equals the stored event, so an edit touches only what changed in the calendar: a title
    fix must not rewrite a 5 KB invite's notes (stored cut at 2,000 characters) or drop its timezone."""
    data = store._loads(row["data_json"], {})
    same = {"title": row["title"], "location": row["location"], "description": data.get("description")}
    out = {k: v for k, v in fields.items() if k not in same or (v or None) != (same[k] or None)}
    if "all_day" in fields:
        if fields["all_day"] and row["all_day"] and (fields["start_date"].isoformat(), fields["end_date"].isoformat()) == (row["start_date"], row["end_date"]):
            out = {k: v for k, v in out.items() if k not in ("all_day", "start_date", "end_date")}
        elif not fields["all_day"] and not row["all_day"] and (store.now_iso(fields["starts_at"]), store.now_iso(fields["ends_at"])) == (row["starts_at"], row["ends_at"]):
            out = {k: v for k, v in out.items() if k not in ("all_day", "starts_at", "ends_at")}
    return out


def _check_agent(conn: sqlite3.Connection, principal: int, row: sqlite3.Row) -> None:
    """An agent may change or delete only events loam created: a delete in someone's iCloud has no undo."""
    uid = store._loads(row["data_json"], {}).get("uid") or row["remote_key"]
    if principal != agents.OWNER_ID and not str(uid).endswith(f"@{instance.uid_domain(conn)}"):
        raise ApiError(403, "not_loams", "Agents can change only events loam created")


def _write(request: Request, conn: sqlite3.Connection, integration_id: int, source_id: int, op: core.WriteOp, principal: int,
           *, mirror: bool = True, notify: bool = False) -> dict:
    """Under the integration's run lock, so a sync can't apply an older copy over the write. The lock isn't
    reentrant: nothing that holds it may call _write again. `notify`: the event's own text was written, so its
    agent mentions count, at the run's depth; a time-block's or a linked goal's text only mirrors the goal. Every
    calendar write by an agent (create, change, delete, a time-block, a linked goal's change) goes only to a calendar at
    its level or above (ADR 0066, agents.check_level: `403 level`), asked before the lock."""
    calendar = conn.execute("SELECT name, level FROM integration_source WHERE id = ?", (source_id,)).fetchone()
    if calendar is None:  # removed while the write was asked for: nothing to write to
        raise NotFound("No such calendar")
    agents.check_level(conn, principal, f"the calendar {calendar['name']}", calendar["level"])
    with request.app.state.scheduler.holding(integration_id):
        return engine.perform_write(_env(request), conn, integration_id, source_id, op, principal, mirror=mirror,
                                    depth=inbox.depth(request) if notify else None)


def _event_out(request: Request, conn: sqlite3.Connection, source_id: int, remote_key: str | None) -> dict:
    """The event as stored after a write; to a token that can't read, only its id. A run is raised to its calendar's
    level (`_within`), as a read of it is."""
    row = conn.execute("SELECT id FROM item WHERE source_id = ? AND remote_key = ?", (source_id, remote_key)).fetchone() if remote_key else None
    if row is None:  # written, but outside the sync window
        return {"id": None, "modified_at": store.now_iso()}
    item = store.get_item(conn, row["id"])
    if not _within(conn, request, [item]):  # written up, to a calendar above what it's handed: only its id
        return {"id": item["id"], "modified_at": item["fetched_at"]}
    return written(request, store.event_json(item, _links(conn, request, [item])[(item["source_id"], item["remote_key"])]), item["fetched_at"])


def _target(conn: sqlite3.Connection, source_id: int | None) -> sqlite3.Row:
    if source_id is None:
        source = store.time_block_source(conn)
        if source is None:
            raise ApiError(422, "no_time_block", "Pick a time-block calendar in Settings → Sources first")
        return source
    source = conn.execute("SELECT s.*, g.kind FROM integration_source s JOIN integration g ON g.id = s.integration_id WHERE s.id = ?",
                          (source_id,)).fetchone()
    kind = core.KINDS.get(source["kind"]) if source else None
    if kind is None or kind.item_type != "event":  # a reading library or a mailbox is no calendar
        raise NotFound("No such calendar")
    return source


@events_write_router.post("/events", status_code=201)
def create_event(conn: Conn, request: Request, principal: Principal, body: EventCreate) -> dict:
    source = _target(conn, body.source_id)
    domain = instance.uid_domain(conn)
    uid = f"{body.id}@{domain}" if body.id else caldav.new_uid(domain)
    fields = _fields(body) | {"uid": uid}
    if body.id:  # the UID it gets: nobody may take over an event someone else wrote (ids are never reused, docs/DESIGN.md)
        store.claim(conn, source["id"], uid, principal)
    inbox.check_mentions(conn, principal, [fields.get("title"), fields.get("description")])  # before the calendar has it
    done = _write(request, conn, source["integration_id"], source["id"], core.WriteOp("create", fields=fields), principal, notify=True)
    out = _event_out(request, conn, source["id"], done["remote_key"])
    run_changes.record(conn, request, "event", out["id"], "created")
    return out


@events_write_router.patch("/events/{item_id}")
def update_event(conn: Conn, request: Request, principal: Principal, item_id: int, body: EventIn) -> dict:
    """Change an event. On a conflict (409) the remote's version is stored; sending the same change again
    re-applies it against that version (the UI's Re-apply). Its answer is the event: one of a calendar above what the
    caller is handed is 404, as a read of it is, and the run is raised to its calendar's level (`_within`)."""
    row = store.get_item(conn, item_id)
    if not _within(conn, request, [row]):
        raise NotFound("No such event")
    _check_agent(conn, principal, row)
    if not store.writable(row):
        raise ApiError(403, "read_only", "This event can only be changed in your calendar app")
    fields = _unchanged(_fields(body, row), row)
    if fields:  # nothing differs from the calendar's version: nothing to write
        inbox.check_mentions(conn, principal, [fields.get("title"), fields.get("description")])  # before the calendar has it
        for goal_id in store.links_for(conn, [row])[(row["source_id"], row["remote_key"])]:  # it retimes them (mirror_links)
            agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))  # before the calendar has it too
        op = core.WriteOp("update", row["remote_key"], row["etag"], fields, stored=store._loads(row["data_json"], {}))
        _write(request, conn, row["integration_id"], row["source_id"], op, principal, notify=True)
        run_changes.record(conn, request, "event", item_id)
    return _event_out(request, conn, row["source_id"], row["remote_key"])


@events_write_router.delete("/events/{item_id}", status_code=204)
def delete_event(conn: Conn, request: Request, principal: Principal, item_id: int) -> Response:
    row = store.get_item(conn, item_id)
    if not _within(conn, request, [row]):  # one it may not know of: as a read of it
        raise NotFound("No such event")
    _check_agent(conn, principal, row)
    if not store.writable(row):
        raise ApiError(403, "read_only", "This event can only be deleted in your calendar app")
    op = core.WriteOp("delete", row["remote_key"], row["etag"], stored=store._loads(row["data_json"], {}))
    _write(request, conn, row["integration_id"], row["source_id"], op, principal)
    return Response(status_code=204)


# A #private goal's time-block, and one whose title a #private rule matches there (loam.private_rules.titled): a
# calendar may be read by others, so its title never goes there.
BUSY = "Busy"


@events_write_router.post("/goals/{goal_id}/block", status_code=201)
def block_goal(conn: Conn, request: Request, principal: Principal, today: Today, goal_id: str) -> dict:
    """Time-block a timed day goal (`b`): an event in the time-block calendar at the goal's time, linked to it."""
    goal = goals.find(conn, goal_id)
    goals.check_write(request, conn, goal_id)
    agents.check_goal_write(conn, principal, goal_id, getattr(request.state, "in_run", None))
    goals.answered(request, conn, [goal_id])  # its time goes into the event, and the event into the answer: read first
    if recurrence.parse_id(goal_id) or goal["recur_freq"]:
        raise ApiError(422, "recurring", "A repeating goal can't be blocked in your calendar")
    if goal["horizon"] != "day" or not goal["start_time"]:
        raise ApiError(422, "no_time", "Give the goal a time first, then block it")
    if store.items_of_goal(conn, goal["id"]):
        raise ApiError(409, "linked", "This goal is already linked to an event")
    tz = ZoneInfo(_env(request).settings.timezone)
    day = date.fromisoformat(goal["period_start"])
    start = datetime.combine(day, time.fromisoformat(goal["start_time"]), tz).astimezone(UTC)
    end = datetime.combine(day, time.fromisoformat(goal["end_time"]), tz).astimezone(UTC) if goal["end_time"] else None
    if end is None or end <= start:
        end = start + timedelta(minutes=30)
    source = _target(conn, None)
    title = tags.pull(goal["title"])[0]
    fields = {"title": BUSY if goal.get("private", 1) or private_rules.titled(conn, source["id"], title) else title, "all_day": False,
              "starts_at": start, "ends_at": end, "uid": caldav.new_uid(instance.uid_domain(conn))}
    done = _write(request, conn, source["integration_id"], source["id"], core.WriteOp("create", fields=fields), principal)
    store.link(conn, source["id"], done["remote_key"], goal["id"], principal)
    out = _event_out(request, conn, source["id"], done["remote_key"])
    run_changes.record(conn, request, "event", out["id"], "created")
    return out


# --- a linked goal's changes go to its event first ------------------------------------------------------------------


def _named(conn: sqlite3.Connection, request: Request, row: sqlite3.Row) -> tuple[str, str]:
    """A linked event's title (quoted) and calendar, as a refusal names them: to a caller handed the event, which is then
    read (`_within`: the run raised); to any other, "its event" and "your calendar", so a #private event or one
    of a calendar above it is never named."""
    if _within(conn, request, [row]):
        return f"“{row['title']}”", row["source_name"]
    return "its event", "your calendar"


def goal_changing(request: Request, conn: sqlite3.Connection, principal: int, goal_id: str, changes: dict) -> None:
    """Called by the goal routes before a PATCH or move. A goal linked to one event, staying on or coming to the
    day horizon, that's retimed, moved to another day or renamed writes its event first; if that write fails the
    goal is left as it was. The change is validated before anything leaves loam, the event keeps its length,
    and the slot the event got is written back into `changes`, so the goal lands the same. An event loam can't
    write, one an agent isn't handed (`_within`), or a goal with several events, locks the goal's date and time (409).
    A #private event keeps its own name: a rename that reached it could make it match no rule. Occurrences
    aren't written back."""
    if recurrence.parse_id(goal_id):
        return
    rows = store.items_of_goal(conn, goal_id)
    if not rows:
        return
    goal = goals.find(conn, goal_id)
    if changes.get("horizon", goal["horizon"]) != "day":
        return  # leaving the day (or staying off it): the event stays where it is
    moves = any(k in changes for k in ("date", "horizon", "start_time", "end_time"))
    # a #private goal's title never goes to a calendar, which others may read: its time-block stays "Busy"
    title = tags.pull(changes["title"])[0] if changes.get("title") and not goal.get("private", 1) else None
    if len(rows) > 1:
        if moves:
            raise ApiError(409, "time_locked", "This goal is linked to several events; change them in your calendar, or unlink all but one")
        return
    row = rows[0]
    if private_rules.events(conn, [row]):  # a #private event keeps its own name, so a rename never un-marks it
        title = None
    elif title is not None and private_rules.titled(conn, row["source_id"], title):  # a title a #private rule matches there
        title = BUSY
    tz = ZoneInfo(_env(request).settings.timezone)
    d = changes.get("date") or date.fromisoformat(goal["period_start"])
    start = changes["start_time"] if "start_time" in changes else goal["start_time"]
    end = (changes["end_time"] if "end_time" in changes else goal["end_time"]) if start else None
    goals._check_times("day", start, end)  # a change the goal itself would refuse never reaches the calendar
    ev_day, ev_start, _ = store.local_slot(row, tz.key)
    fields: dict = {}
    if moves:
        if not row["all_day"] and (("start_time" in changes and changes["start_time"] is None) or ("end_time" in changes and changes["end_time"] is None)):
            title, calendar = _named(conn, request, row)
            raise ApiError(409, "linked", f"This goal's time comes from {title}; unlink it first, or change the event in {calendar}")
        if row["all_day"] and start and ("start_time" in changes or "end_time" in changes):
            title, calendar = _named(conn, request, row)
            raise ApiError(409, "linked", f"{title} is an all-day event; change it in {calendar}, or unlink the goal first")
        length = _length(row)
        if row["all_day"]:
            if d != ev_day:
                fields = {"all_day": True, "start_date": d, "end_date": d + (length or timedelta(days=1))}
        else:
            s_local = start or ev_start
            s_at = datetime.combine(d, time.fromisoformat(s_local), tz).astimezone(UTC)
            if "end_time" in changes and end:
                e_at = datetime.combine(d, time.fromisoformat(end), tz).astimezone(UTC)
            else:
                e_at = s_at + (length or timedelta(minutes=30))
            if (store.now_iso(s_at), store.now_iso(e_at)) != (row["starts_at"], row["ends_at"]):
                fields = {"all_day": False, "starts_at": s_at, "ends_at": e_at}
            # The goal takes exactly the slot the event gets (an end the goal didn't name follows the event's length).
            local_end = e_at.astimezone(tz)
            if "start_time" in changes or "end_time" in changes or "date" in changes:
                changes["start_time"] = s_local
                changes["end_time"] = local_end.strftime("%H:%M") if local_end.date() == d and e_at > s_at else None
    if title is not None and title != row["title"]:
        fields["title"] = title
    if not fields:
        return
    if not store.writable(row):
        if "title" in fields and len(fields) == 1:
            return  # renaming the goal is fine; the event keeps its own name
        title, calendar = _named(conn, request, row)
        raise ApiError(409, "time_locked", f"This goal's time comes from {title} in {calendar}; change it there")
    if fields.keys() - {"title"} and not _within(conn, request, [row]):  # an event it isn't handed: never written to, never named
        raise ApiError(409, "time_locked", "This goal's time comes from its event in your calendar; change it there")
    if "calendar" not in getattr(request.state, "scopes", frozenset()):
        raise ApiError(403, "scope", "This goal is linked to a calendar event, and this token can't write calendar events")
    _check_agent(conn, principal, row)
    if fields.keys() - {"title"}:  # the event's new time retimes the other goals linked to it at the next mirror
        for other in store.links_for(conn, [row])[(row["source_id"], row["remote_key"])]:
            if other != goal_id:
                agents.check_goal_write(conn, principal, other, getattr(request.state, "in_run", None))
    op = core.WriteOp("update", row["remote_key"], row["etag"], fields, stored=json.loads(row["data_json"] or "{}"))
    _write(request, conn, row["integration_id"], row["source_id"], op, principal, mirror=False)
