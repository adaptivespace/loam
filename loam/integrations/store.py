"""The generic tables (ADR 0003): integrations, sources, items, links and the sync log; health and backoff.

Plain functions over a connection, like the other services. Secret values never pass through here: the
integration row holds references, and every message is scrubbed before it is stored.
"""

import hashlib
import json
import random
import re
import sqlite3
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from loam import agents, auth, db, inbox, instance, levels, secrets, tags
from loam.errors import Invalid, NotFound
from loam.http import LOG_PAGE, ApiError
from loam.integrations import core
from loam.secrets import NAME as SECRET_NAME, reserved, scrub

DEFAULT_INTERVAL = 900
MAX_BACKOFF = timedelta(seconds=core.MAX_WAIT_S)  # 6 h
LOG_KEEP = 200  # rows per integration
HEALTH_OK, HEALTH_WARNING, HEALTH_FAILING, HEALTH_ATTENTION, HEALTH_DISABLED = "ok", "warning", "failing", "needs_attention", "disabled"


def now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _loads(text: str | None, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def kind_named(kind: str) -> type:
    if kind not in core.KINDS:
        raise Invalid(f"unknown kind {kind!r}; available: {', '.join(sorted(core.KINDS))}")
    return core.KINDS[kind]


def kind_of(row: sqlite3.Row) -> type:
    try:
        return core.KINDS[row["kind"]]
    except KeyError:
        raise Invalid(f"unknown integration kind {row['kind']!r}") from None


# --- validation ------------------------------------------------------------------------------------------------


def _clean_tags(conn: sqlite3.Connection, names: list[str]) -> list[str]:
    keys = []
    for name in names:
        spelling = tags.clean(name)
        tags.ensure(conn, spelling)
        if tags.key(spelling) not in keys:
            keys.append(tags.key(spelling))
    return keys


def check_permission(kind: type, permission: str) -> None:
    if permission not in core.PERMISSIONS:
        raise Invalid("permission must be read or read_write")
    if permission == "read_write" and "write" not in kind.capabilities:
        raise Invalid(f"the {kind.name} kind can only read")


def _check_config(kind: type, config: dict) -> dict:
    try:
        return kind.Config.model_validate(config).model_dump()
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        raise Invalid(f"config{'.' + where if where else ''}: {first.get('msg', 'invalid')}") from None


def secret_fields_for(kind: type, config: dict) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(required, optional): the secret fields an integration of this kind with this config names."""
    return kind.secrets_for(config) if hasattr(kind, "secrets_for") else (kind.secret_fields, getattr(kind, "optional_secret_fields", ()))


def _check_refs(kind: type, refs: dict, config: dict) -> dict:
    """A reference for each of the kind's secret fields, and for its optional ones only where given (e.g. an email
    account's SMTP login: without SMTP it only reads). A kind may say which its config needs (`secrets_for`: an
    Outlook.com account none, loam holds its login)."""
    out = {}
    required, optional = secret_fields_for(kind, config)
    for field in (*required, *optional):
        name = (refs.get(field) or "").strip()
        if not name and field in optional:
            continue
        if not name:
            raise Invalid(f"a secret reference for {field} is required")
        if not SECRET_NAME.match(name):
            raise Invalid(f"secret reference {name!r} for {field}: use the secret's name (letters, digits and _)")
        if why := reserved(name):
            raise Invalid(why)
        if name.upper() == secrets.CLAUDE_TOKEN:  # #71: for agent runs only; not in reserved(), so runs still read it
            raise Invalid(f"{name} is your Claude subscription's token, for agent runs only: not a secret an integration can use")
        out[field] = name
    extra = sorted(set(refs) - set(required) - set(optional))
    if extra and extra[0] in (*kind.secret_fields, *getattr(kind, "optional_secret_fields", ())):
        raise Invalid(f"this {kind.name} account takes no secret reference for {extra[0]}: loam holds its login")
    if extra:
        raise Invalid(f"the {kind.name} kind has no secret field {extra[0]!r}")
    return out


def _destination(kind: type, config: dict, refs: dict) -> dict:
    """What decides where an integration sends its secrets and what it sends with them, as `config.<field>` and
    `secret_refs.<field>`: its references and all of its checked config but the fields its kind calls everyday
    (`everyday_config`: a schedule, where it files what it fetched). Invalid as create and update would be."""
    checked = _check_config(kind, config)
    everyday = getattr(kind, "everyday_config", ())
    return ({f"config.{k}": v for k, v in checked.items() if k not in everyday and v is not None}  # unset: no destination
            | {f"secret_refs.{k}": v for k, v in _check_refs(kind, refs, checked).items()})


def destination_changes(kind: type, config: dict, refs: dict, before: sqlite3.Row | None = None) -> list[str]:
    """The fields of where an integration sends its secrets that this config and these references change, by name, never
    a value (ADR 0061's gate: each needs a fresh 6-digit code, or a session alone could point an integration at a host of
    its own and have loam send a secret there on Test, Discover or a sync). A new one (`before` None) changes none
    unless it names a secret; then all of them. One saved with a config its kind no longer takes: all of them."""
    after = _destination(kind, config, refs)
    if before is None:
        return sorted(after) if any(k.startswith("secret_refs.") for k in after) else []
    try:
        was = _destination(kind, _loads(before["config_json"], {}), _loads(before["secret_refs_json"], {}))
    except Invalid:
        return sorted(after)
    return sorted(k for k in after.keys() | was.keys() if after.get(k) != was.get(k))


def level_changed(kind: type, config: dict, before: sqlite3.Row | None = None) -> list[str]:
    """`config.level` when this config gives a kind that has one (a vault, ADR 0066) another level than `before` had, or
    than a new one starts at (`levels.DEFAULT`) when `before` is None: every change of a level takes a fresh code, both
    ways, audited with ADR 0061's fields. Invalid as create and update would be. `before` is read as the rule reads it
    (levels.of_config: none is `private`), so whatever it's read as, any change from it takes the code."""
    if "level" not in kind.Config.model_fields:
        return []
    after = _check_config(kind, config)["level"]
    was = levels.of_config(_loads(before["config_json"], {})) if before is not None else levels.DEFAULT  # as it's read: none is private
    return ["config.level"] if after != was else []


LEVEL_FIELDS = re.compile(r"(config\.level|level|sources\.\d+\.level)")
# A hook's action, and for Hand to an agent its agent, instruction and level: what decides what a call does.
ACTION_CODE_NEEDED = "Changing what a hook does, or whom it hands calls to, needs the 6-digit code your authenticator app shows now."
HOOK_FIELDS = frozenset({"config.action", "config.agent_id", "config.instruction", "config.level"})


def wakes(kind: type, config: dict) -> list[str]:
    """`config.action` when a new integration of this kind with this config would hand what comes in to an agent (a
    hook set to Hand to an agent, `wakes`): choosing that takes a fresh code, as changing to it does."""
    return ["config.action"] if callable(getattr(kind, "wakes", None)) and kind.wakes(_check_config(kind, config)) else []


def said(fields: list[str]) -> str:
    """What `400 code_required` says for a gated change of these fields: a level's own words when levels are all it
    changes (`levels.CODE_NEEDED`), a #private rule's when that's all (`levels.RULE_CODE_NEEDED`), a hook's when its
    action, agent, instruction or level are all (ACTION_CODE_NEEDED), else the secrets' (auth.CODE_NEEDED)."""
    if fields and all(f == "config.tag_rules" for f in fields):
        return levels.RULE_CODE_NEEDED
    if fields and set(fields) <= HOOK_FIELDS and fields != ["config.level"]:
        return ACTION_CODE_NEEDED
    return levels.CODE_NEEDED if fields and all(LEVEL_FIELDS.fullmatch(f) for f in fields) else auth.CODE_NEEDED


def narrowed(kind: type, row: sqlite3.Row, changes: dict) -> list[str]:
    """`config.tag_rules` when an update would leave items its kind marks #private by rule unmarked (Granola's
    meetings, its `narrows`), which takes a fresh code, as removing a #private rule for mail or events does."""
    if not callable(getattr(kind, "narrows", None)) or not {"config", "default_tags"} & changes.keys():
        return []
    before = (_loads(row["config_json"], {}), _loads(row["default_tags_json"], []))
    return ["config.tag_rules"] if kind.narrows(before, (changes.get("config", before[0]), changes.get("default_tags", before[1]))) else []


def moves(row: sqlite3.Row, changes: dict) -> list[str]:
    """`destination_changes` of an update (update_integration's `changes`) to `row`, then its `level_changed`: none unless
    it has config or secret_refs, each in place of the stored one as update_integration takes it; and `narrowed`."""
    kind = kind_of(row)
    if "config" not in changes and "secret_refs" not in changes:
        return narrowed(kind, row, changes)
    config = changes.get("config", _loads(row["config_json"], {}))
    return (destination_changes(kind, config, changes.get("secret_refs", _loads(row["secret_refs_json"], {})), row)
            + level_changed(kind, config, row) + narrowed(kind, row, changes))


# --- integrations ----------------------------------------------------------------------------------------------


def get_integration(conn: sqlite3.Connection, integration_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM integration WHERE id = ?", (integration_id,)).fetchone()
    if row is None:
        raise NotFound("No such integration")
    return row


def next_id(conn: sqlite3.Connection) -> int:
    """The id the next integration made gets: AUTOINCREMENT's, above every id ever used, as ids are never reused."""
    return conn.execute("SELECT max(coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'integration'), 0),"
                        " coalesce((SELECT max(id) FROM integration), 0)) + 1").fetchone()[0]


def list_integrations(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM integration ORDER BY created_at, id").fetchall()


def create_integration(conn: sqlite3.Connection, *, kind: str, name: str, permission: str, default_tags: list[str],
                       config: dict, secret_refs: dict, interval_s: int = DEFAULT_INTERVAL) -> sqlite3.Row:
    k = kind_named(kind)
    check_permission(k, permission)
    if getattr(k, "single", None) and conn.execute("SELECT 1 FROM integration WHERE kind = ?", (kind,)).fetchone():
        raise Invalid(f"There's a {k.name} integration already: {k.single}, so there's only one")
    now, checked = now_iso(), _check_config(k, config)
    with db.write(conn):
        if callable(check := getattr(k, "check_config", None)):  # what only the database can tell (a hook's agent)
            check(conn, checked)
        if callable(check := getattr(k, "check_new", None)):  # and of a new one only (one notes base kept in loam)
            check(conn, checked)
        row_id = conn.execute(
            "INSERT INTO integration (kind, name, permission, default_tags_json, config_json, secret_refs_json, interval_s,"
            " created_at, modified_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, name, permission, json.dumps(_clean_tags(conn, default_tags)), json.dumps(checked),
             json.dumps(_check_refs(k, secret_refs, checked)), interval_s, now, now),
        ).lastrowid
    return get_integration(conn, row_id)


def update_integration(conn: sqlite3.Connection, integration_id: int, changes: dict) -> sqlite3.Row:
    """Config, secret references, permission, tags, interval, name, enabled. A config or secret change
    clears needs_attention and schedules a run; enabling schedules one at once."""
    row = get_integration(conn, integration_id)
    k = kind_of(row)
    sets: dict = {"modified_at": now_iso()}
    if "name" in changes:
        sets["name"] = changes["name"]
    if "permission" in changes:
        check_permission(k, changes["permission"])
        sets["permission"] = changes["permission"]
    if "interval_s" in changes:
        sets["interval_s"] = changes["interval_s"]
    with db.write(conn):
        if "default_tags" in changes:
            sets["default_tags_json"] = json.dumps(_clean_tags(conn, changes["default_tags"]))
        if "config" in changes:
            sets["config_json"] = json.dumps(_check_config(k, changes["config"]))
            if callable(check := getattr(k, "check_config", None)):  # what only the database can tell (a hook's agent)
                check(conn, json.loads(sets["config_json"]))
            if callable(changed := getattr(k, "reconfigured", None)):  # a hook's standing allowance ends with what it was for
                changed(conn, integration_id, _loads(row["config_json"], {}), json.loads(sets["config_json"]))
            bound = getattr(k, "signs_in_as", None)
            if bound and bound(json.loads(sets["config_json"])) != bound(_loads(row["config_json"], {})):  # another app or mailbox
                conn.execute("DELETE FROM held_secret WHERE name = ?", (_login_row(integration_id),))
        if "config" in changes or "secret_refs" in changes:  # each checked against the other: which secrets depend on the config
            refs = changes["secret_refs"] if "secret_refs" in changes else _loads(row["secret_refs_json"], {})
            sets["secret_refs_json"] = json.dumps(_check_refs(k, refs, _loads(sets.get("config_json", row["config_json"]), {})))
        reconfigured = "config" in changes or "secret_refs" in changes
        if "enabled" in changes:
            sets["enabled"] = int(changes["enabled"])
            if changes["enabled"] and not row["enabled"]:
                sets.update(health=HEALTH_OK, consecutive_failures=0, next_run_at=now_iso(), last_error=None)
            elif not changes["enabled"]:
                sets.update(health=HEALTH_DISABLED, next_run_at=None)
        if reconfigured and sets.get("enabled", row["enabled"]):
            sets.update(health=HEALTH_OK, consecutive_failures=0, next_run_at=now_iso(), last_error=None)
        if not core.pulls(k) and "next_run_at" in sets:  # never run: nothing to schedule
            sets["next_run_at"] = None
        conn.execute(f"UPDATE integration SET {', '.join(f'{c} = ?' for c in sets)} WHERE id = ?", (*sets.values(), integration_id))
        if any(sets.get(c, row[c]) != row[c] for c in ("config_json", "secret_refs_json")):
            # Another address, login or secret: what a source's last answer said (its ETag) no longer holds, so a 304 can't
            # keep a cursor made for the one before (a GitHub repository's `mine`, by the account's login: ADR 0063).
            conn.execute("UPDATE integration_source SET http_validator = NULL WHERE integration_id = ?", (integration_id,))
        if changes.get("permission") == "read":  # its calendars can't take time-blocks any more
            conn.execute("UPDATE integration_source SET time_block = 0 WHERE integration_id = ?", (integration_id,))
    return get_integration(conn, integration_id)


def _login_row(integration_id: int) -> str:
    from loam import logins  # here, not at the top: loam.logins imports this module
    return logins.name(integration_id)


def delete_integration(conn: sqlite3.Connection, integration_id: int) -> None:
    """With everything of it: sources, items, links and log cascade, and the login loam holds for it as logins.name
    (an Outlook.com account's) is forgotten. Granola's is its kind's to forget (integrations.api)."""
    get_integration(conn, integration_id)
    with db.write(conn):
        conn.execute("DELETE FROM integration WHERE id = ?", (integration_id,))
        conn.execute("DELETE FROM held_secret WHERE name = ?", (_login_row(integration_id),))


def acknowledge(conn: sqlite3.Connection, integration_id: int) -> None:
    get_integration(conn, integration_id)
    with db.write(conn):
        conn.execute("UPDATE integration SET attention_ack_at = ? WHERE id = ?", (now_iso(), integration_id))
        conn.execute("UPDATE integration_log SET acknowledged = 1 WHERE integration_id = ? AND acknowledged = 0", (integration_id,))


def needs_attention(row: sqlite3.Row) -> bool:
    """The badge: needs_attention since the last acknowledgement."""
    return row["health"] == HEALTH_ATTENTION and (row["attention_ack_at"] or "") < (row["last_run_at"] or "")


def unacknowledged_conflicts(conn: sqlite3.Connection, integration_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM integration_log WHERE integration_id = ? AND outcome = 'conflict' AND acknowledged = 0", (integration_id,)
    ).fetchone()[0]


def integration_json(conn: sqlite3.Connection, row: sqlite3.Row, *, syncing: bool = False, sources: bool = False) -> dict:
    k = core.KINDS.get(row["kind"])
    out = {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "permission": row["permission"],
        "capabilities": sorted(k.capabilities) if k else [],
        "ways_in": sorted(core.ways_in(k)) if k else [],  # the declared kind (ADR 0034 §1): how its items come in, how it signs in
        "signin": core.signin(k) if k else None,
        "shapes": sorted(core.shapes(k)) if k else [],
        "default_tags": _loads(row["default_tags_json"], []),
        "config": _loads(row["config_json"], {}),
        "secret_refs": _loads(row["secret_refs_json"], {}),  # names, never values
        "interval_s": row["interval_s"],
        "enabled": bool(row["enabled"]),
        "health": row["health"],
        "syncing": syncing,
        "last_run_at": row["last_run_at"],
        "last_success_at": row["last_success_at"],
        "last_error": row["last_error"],
        "consecutive_failures": row["consecutive_failures"],
        "next_run_at": row["next_run_at"],
        "attention": needs_attention(row) or unacknowledged_conflicts(conn, row["id"]) > 0,
        "conflicts": unacknowledged_conflicts(conn, row["id"]),  # writes the remote refused; shown until acknowledged
        "item_count": conn.execute(
            "SELECT COUNT(*) FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ?", (row["id"],)
        ).fetchone()[0],
        "created_at": row["created_at"],
        "modified_at": row["modified_at"],
    }
    if k is not None and getattr(k, "signin_script", None):  # a login its script signs in (ADR 0036): when, never what
        held = conn.execute("SELECT modified_at FROM held_secret WHERE name = ?", (_login_row(row["id"]),)).fetchone()
        out["login"] = {"at": held["modified_at"]} if held else None
    if sources:
        out["sources"] = [source_json(s, row) for s in list_sources(conn, row["id"])]
    return out


# --- sources ---------------------------------------------------------------------------------------------------


def list_sources(conn: sqlite3.Connection, integration_id: int, visible_only: bool = False) -> list[sqlite3.Row]:
    return conn.execute(
        f"SELECT * FROM integration_source WHERE integration_id = ? {'AND visible = 1' if visible_only else ''} ORDER BY name, id",
        (integration_id,),
    ).fetchall()


def get_source(conn: sqlite3.Connection, integration_id: int, source_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM integration_source WHERE id = ? AND integration_id = ?", (source_id, integration_id)).fetchone()
    if row is None:
        raise NotFound("No such source")
    return row


def effective_tags(source: sqlite3.Row, integration: sqlite3.Row) -> list[str]:
    override = _loads(source["tags_override_json"], None) if source["tags_override_json"] else None
    return override if override is not None else _loads(integration["default_tags_json"], [])


def source_json(source: sqlite3.Row, integration: sqlite3.Row) -> dict:
    k = core.KINDS.get(integration["kind"])
    return {
        "id": source["id"],
        "integration_id": source["integration_id"],
        "remote_id": source["remote_id"],
        "name": source["name"],
        "color": source["color"],
        "visible": bool(source["visible"]),
        "permission_override": source["permission_override"],
        "tags_override": _loads(source["tags_override_json"], None) if source["tags_override_json"] else None,
        "tags": effective_tags(source, integration),
        "writable": bool(k) and core.effective_permission(k, integration["permission"], source["permission_override"]) == "read_write",
        "time_block": bool(source["time_block"]),
        "owner_only": bool(source["owner_only"]),  # only you write to it: agent mentions in its events count
        **({"level": level} if k and (level := source_level(k, source)) else {}),  # a calendar's, a repository's (ADR 0066)
        "last_synced_at": source["last_synced_at"],
        **({"status": k.status(source["cursor"])} if k and callable(getattr(k, "status", None)) else {}),  # a vault's branch, commit, conflicts
    }


def upsert_sources(conn: sqlite3.Connection, integration_id: int, found: list[core.SourceInfo]) -> list[sqlite3.Row]:
    """Discovered sources: new ones are added (visible unless the kind says otherwise), known ones keep their settings
    and get the fresh name and color. Sources that disappeared stay (their items and links too) until the integration
    is deleted."""
    with db.write(conn):
        for info in found:
            existing = conn.execute("SELECT id FROM integration_source WHERE integration_id = ? AND remote_id = ?",
                                    (integration_id, info.remote_id)).fetchone()
            if existing:
                conn.execute("UPDATE integration_source SET name = ?, color = COALESCE(?, color) WHERE id = ?",
                             (info.name, info.color, existing["id"]))
            else:
                conn.execute("INSERT INTO integration_source (integration_id, remote_id, name, color, visible) VALUES (?, ?, ?, ?, ?)",
                             (integration_id, info.remote_id, info.name, info.color, int(info.visible)))
    return list_sources(conn, integration_id)


def source_level(kind: type, source: sqlite3.Row) -> str | None:
    """A source's own level (loam.levels, ADR 0066), for a kind that has one per source: a repository's, from what GitHub
    last said (its kind's `level_of`: public is `standard`); a calendar's, as you set it. None for any other kind: its
    level is its integration's (a vault), its account's (a channel), or loam's own."""
    if callable(getattr(kind, "level_of", None)):
        return kind.level_of(source)
    return source["level"] if kind.item_type == "event" else None


def level_moves(conn: sqlite3.Connection, integration_id: int, source_id: int, changes: dict) -> bool:
    """Whether `changes` move a source's level, which takes a fresh code either way (ADR 0066): only on a kind with a
    level per source (`source_level`), else 422; 422 in plain words where the kind refuses that level now
    (`level_refused`: a repository made standard, or private when it isn't the account's own). patch_source asks before
    the code, so a refusal uses none; update_source asks again in its write. A repository's Only me is its level now:
    `owner_only` on one is 422."""
    kind, source = kind_of(get_integration(conn, integration_id)), get_source(conn, integration_id, source_id)
    if "owner_only" in changes and callable(getattr(kind, "level_of", None)):
        raise Invalid("A repository has no owner_only switch: its level says who reads it. Set its level to private instead")
    if changes.get("level") is None:
        return False
    if source_level(kind, source) is None:
        raise Invalid(f"A {kind.name} source has no level of its own: its integration's level is its level")
    refused = getattr(kind, "level_refused", None)
    if refused and (why := refused(source["cursor"], changes["level"])):
        raise Invalid(why)
    return changes["level"] != source["level"]


def update_source(conn: sqlite3.Connection, integration_id: int, source_id: int, changes: dict, step: int | None = None,
                  ip: str | None = None, session: str | None = None) -> sqlite3.Row:
    """A source's settings, as `changes` say. Its level is worked out again in the write (`level_moves`: a sync may have
    changed what GitHub says since the route asked), which claims `step`, the route's fresh code, where it takes one, and
    audits it in destination_log as `sources.<id>.level` by `ip` and `session` (ADR 0066)."""
    get_source(conn, integration_id, source_id)
    sets = {}
    if "visible" in changes:
        sets["visible"] = int(changes["visible"])
    if "owner_only" in changes:
        sets["owner_only"] = int(bool(changes["owner_only"]))
    if changes.get("level") is not None:
        sets["level"] = changes["level"]
    if "permission_override" in changes:
        if changes["permission_override"] not in (None, "read"):
            raise Invalid("permission_override can only narrow to read")
        sets["permission_override"] = changes["permission_override"]
    if changes.get("time_block"):
        integration = get_integration(conn, integration_id)
        source = get_source(conn, integration_id, source_id)
        if kind_of(integration).item_type != "event" or source_json(source, integration)["writable"] is False \
                or changes.get("permission_override") == "read":
            raise Invalid("Time-blocks need a calendar loam can write to")
    with db.write(conn):
        moved = level_moves(conn, integration_id, source_id, changes)
        auth.claim_if_needed(conn, step, moved, levels.CODE_NEEDED)
        if moved:
            name = get_integration(conn, integration_id)["name"]
            secrets.audit_destination(conn, integration_id, name, "changed", [f"sources.{source_id}.level"], ip, session)
        if "tags_override" in changes:
            sets["tags_override_json"] = None if changes["tags_override"] is None else json.dumps(_clean_tags(conn, changes["tags_override"]))
        if changes.get("permission_override") == "read":  # no longer writable: no longer where time-blocks go
            sets["time_block"] = 0
        if "time_block" in changes:  # one time-block calendar at most
            if changes["time_block"]:
                conn.execute("UPDATE integration_source SET time_block = 0 WHERE time_block = 1")
            sets["time_block"] = int(bool(changes["time_block"]))
        if sets:
            conn.execute(f"UPDATE integration_source SET {', '.join(f'{c} = ?' for c in sets)} WHERE id = ?", (*sets.values(), source_id))
    if moved:  # committed: only now does the log say it happened
        secrets.log_destination(integration_id, name, "changed", [f"sources.{source_id}.level"], ip)
    return get_source(conn, integration_id, source_id)


# --- items ------------------------------------------------------------------------------------------------------


def _serial(item: core.Item) -> dict:
    d = asdict(item)
    for k in ("starts_at", "ends_at", "start_date", "end_date"):
        if d[k] is not None:
            d[k] = now_iso(d[k]) if isinstance(d[k], datetime) else d[k].isoformat()
    return d


def content_hash(item: core.Item) -> str:
    return hashlib.sha256(json.dumps(_serial(item), sort_keys=True, default=str).encode()).hexdigest()


def _upsert(conn: sqlite3.Connection, source: sqlite3.Row, kind: type, items: list[core.Item], stored: dict[str, str], now: str,
            changed: list[str] | None = None) -> dict:
    """Upsert by (source, key); an unchanged content hash is left alone. `stored` maps existing keys to hashes;
    the keys added or updated are appended to `changed`."""
    counts = {"added": 0, "updated": 0, "unchanged": 0}
    for item in items:
        h = content_hash(item)
        s = _serial(item)
        if item.remote_key in stored and stored[item.remote_key] == h:
            counts["unchanged"] += 1
            continue
        conn.execute(
            "INSERT INTO item (source_id, remote_key, item_type, title, starts_at, ends_at, start_date, end_date, all_day, location, url,"
            " etag, content_hash, data_json, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (source_id, remote_key) DO UPDATE SET title = excluded.title, starts_at = excluded.starts_at,"
            " ends_at = excluded.ends_at, start_date = excluded.start_date, end_date = excluded.end_date, all_day = excluded.all_day,"
            " location = excluded.location, url = excluded.url, etag = excluded.etag, content_hash = excluded.content_hash,"
            " data_json = excluded.data_json, fetched_at = excluded.fetched_at",
            (source["id"], item.remote_key, kind.item_type, item.title, s["starts_at"], s["ends_at"], s["start_date"], s["end_date"],
             int(item.all_day), item.location, item.url, item.etag, h, json.dumps(item.data, default=str), now),
        )
        counts["added" if item.remote_key not in stored else "updated"] += 1
        if changed is not None:
            changed.append(item.remote_key)
    return counts


def apply_pull(conn: sqlite3.Connection, source: sqlite3.Row, kind: type, result: core.PullResult, now: str | None = None) -> dict:
    """Store a pull in one transaction: upsert by (source, key) and content hash, then the deletes. Snapshot
    kinds delete what wasn't returned, behind the empty-snapshot guard. Returns counts
    and, when the guard held the deletes back, `guarded` with why."""
    now = now or now_iso()
    counts = {"added": 0, "updated": 0, "deleted": 0, "unchanged": 0}
    guarded: str | None = None
    with db.write(conn):
        stored = {r["remote_key"]: r["content_hash"] for r in conn.execute("SELECT remote_key, content_hash FROM item WHERE source_id = ?", (source["id"],))}
        if result.not_modified:
            counts["unchanged"] = len(stored)
            conn.execute("UPDATE integration_source SET last_synced_at = ?, http_validator = COALESCE(?, http_validator) WHERE id = ?",
                         (now, result.http_validator, source["id"]))
            return counts
        changed: list[str] = []
        counts.update(_upsert(conn, source, kind, result.items, stored, now, changed))
        if changed and source["owner_only"] and kind.item_type == "event":  # agent mentions in the events that are yours
            inbox.events_synced(conn, source["id"], yours(conn, source["id"], changed), datetime.fromisoformat(now))
        if changed and core.is_channel(kind):  # a message's provenance and whom it wakes: the gateway core's, never the adapter's
            from loam import inbound  # the gateway knows integrations; only this direction imports at load
            inbound.synced(conn, source, kind, changed, first=source["last_synced_at"] is None or result.history, now=now)
        if kind.sync_mode == "snapshot":
            returned = {i.remote_key for i in result.items}
            missing = sorted(k for k in stored if k not in returned)
            pending = set(_loads(source["pending_deletes_json"], []))
            confirmed = [k for k in missing if k in pending]
            suspicious = stored and (not returned or len(missing) > len(stored) / 2)
            if suspicious and set(missing) != set(confirmed):
                guarded = ("the feed returned no events" if not returned else f"the feed dropped {len(missing)} of {len(stored)} events") \
                    + "; keeping the last good copy until the next run confirms it"
                to_delete = confirmed  # only what the previous run already saw missing
                remember = missing
            else:
                to_delete, remember = missing, []
            for key in to_delete:
                conn.execute("DELETE FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], key))
                conn.execute("DELETE FROM item_goal_link WHERE source_id = ? AND remote_key = ?", (source["id"], key))
            counts["deleted"] = len(to_delete)
            conn.execute("UPDATE integration_source SET pending_deletes_json = ? WHERE id = ?",
                         (json.dumps(remember) if remember else None, source["id"]))
        else:
            for key in result.deleted_keys:
                deleted = conn.execute("DELETE FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], key)).rowcount
                conn.execute("DELETE FROM item_goal_link WHERE source_id = ? AND remote_key = ?", (source["id"], key))
                counts["deleted"] += deleted
            if result.keep_only:
                swept, guarded = _keep_only(conn, source, result.keep_only, {i.remote_key for i in result.items})
                counts["deleted"] += swept
        conn.execute(
            "UPDATE integration_source SET last_synced_at = ?, cursor = COALESCE(?, cursor), http_validator = COALESCE(?, http_validator) WHERE id = ?",
            (now, result.cursor, result.http_validator, source["id"]),
        )
        refused = getattr(kind, "private_refused", None)  # a repository no longer yours alone: back to restricted (ADR 0066)
        if refused and result.cursor is not None and refused(result.cursor):
            conn.execute("UPDATE integration_source SET level = 'restricted' WHERE id = ? AND level = 'private'", (source["id"],))
        if guarded:  # the next run must really fetch to confirm the deletes: a 304 or unchanged ctag would hold them forever
            conn.execute("UPDATE integration_source SET http_validator = NULL WHERE id = ?", (source["id"],))
    if guarded:
        counts["guarded"] = guarded
    return counts


def _keep_only(conn: sqlite3.Connection, source: sqlite3.Row, listings: tuple[tuple[str, tuple[str, ...]], ...],
               returned: set[str]) -> tuple[int, str | None]:
    """A delta kind's full listing by key prefix (PullResult.keep_only): stored keys with the prefix that it doesn't
    list, and that this pull didn't just store, are deleted, behind the empty-snapshot guard, as a snapshot's are: a
    listing that comes back empty, or drops more than half of what's stored, only deletes what the previous sweep
    already saw missing. Returns (deleted, why the guard held some back)."""
    pending = set(_loads(source["pending_deletes_json"], []))
    deleted, remember, guarded = 0, [], None
    for prefix, keys in listings:
        listed = set(keys) | returned
        stored = [r["remote_key"] for r in conn.execute("SELECT remote_key FROM item WHERE source_id = ? AND substr(remote_key, 1, ?) = ?",
                                                         (source["id"], len(prefix), prefix))]
        missing = sorted(k for k in stored if k not in listed)
        if stored and (not keys or len(missing) > len(stored) / 2) and not set(missing) <= pending:
            guarded = (f"the listing returned none of {len(stored)}" if not keys else f"the listing dropped {len(missing)} of {len(stored)}") \
                + "; keeping them until the next listing confirms it"
            to_delete, remember = [k for k in missing if k in pending], remember + missing
        else:
            to_delete = missing
        for key in to_delete:
            conn.execute("DELETE FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], key))
            conn.execute("DELETE FROM item_goal_link WHERE source_id = ? AND remote_key = ?", (source["id"], key))
        deleted += len(to_delete)
    conn.execute("UPDATE integration_source SET pending_deletes_json = ? WHERE id = ?", (json.dumps(remember) if remember else None, source["id"]))
    return deleted, guarded


def store_item(conn: sqlite3.Connection, source: sqlite3.Row, kind: type, item: core.Item | None, remote_key: str) -> None:
    """After a write: the remote's version of one item, or its removal."""
    with db.write(conn):
        if item is None:
            conn.execute("DELETE FROM item WHERE source_id = ? AND remote_key = ?", (source["id"], remote_key))
            conn.execute("DELETE FROM item_goal_link WHERE source_id = ? AND remote_key = ?", (source["id"], remote_key))
        else:
            _upsert(conn, source, kind, [item], {}, now_iso())


def store_cursor(conn: sqlite3.Connection, source_id: int, written: core.Written) -> None:
    """After a write that moved its source's cursor (core.Written.cursor): called in the database write that stores its items,
    so a crash leaves both or neither."""
    if written.cursor is not None:
        with db.write(conn):
            conn.execute("UPDATE integration_source SET cursor = ? WHERE id = ?", (written.cursor, source_id))


def yours(conn: sqlite3.Connection, source_id: int, keys: list[str]) -> list[dict]:
    """Of these items of a calendar only you write to, the events whose text is yours, as inbox.events_synced
    takes them. Not yours: an invite or a meeting with others (it has an organizer or attendees, and invites land in
    your own calendar), an event an agent last wrote through loam, and one with a loam UID whose writer loam has no
    record of (written before loam recorded writers, or by a write that never finished)."""
    rows = conn.execute(f"SELECT * FROM item WHERE source_id = ? AND remote_key IN ({','.join('?' * len(keys))})", (source_id, *keys))
    writers = {r["uid"]: r["writer_id"] for r in conn.execute("SELECT uid, writer_id FROM event_writer WHERE source_id = ?", (source_id,))}
    loams = f"@{instance.uid_domain(conn)}"
    out = []
    for row in rows:
        data = _loads(row["data_json"], {})
        uid = data.get("uid") or row["remote_key"]
        writer = writers.get(uid, agents.OWNER_ID if not uid.endswith(loams) else None)
        if not data.get("scheduled") and writer == agents.OWNER_ID:
            out.append({"uid": uid, "event_id": row["id"], "start": row["starts_at"] or row["start_date"] or "",
                        "end": row["ends_at"] or row["end_date"] or "", "texts": {"title": row["title"], "description": data.get("description") or ""}})
    return out


def wrote(conn: sqlite3.Connection, source_id: int, uid: str, principal: int) -> None:
    """`principal` just wrote this event through loam: its last writer now."""
    with db.write(conn):
        conn.execute("INSERT INTO event_writer (source_id, uid, writer_id, written_at) VALUES (?, ?, ?, ?)"
                     " ON CONFLICT (source_id, uid) DO UPDATE SET writer_id = excluded.writer_id, written_at = excluded.written_at",
                     (source_id, uid, principal, now_iso()))


def writer(conn: sqlite3.Connection, source_id: int, uid: str) -> int | None:
    """Who last wrote this event through loam, if anyone did."""
    row = conn.execute("SELECT writer_id FROM event_writer WHERE source_id = ? AND uid = ?", (source_id, uid)).fetchone()
    return row["writer_id"] if row else None


def claim(conn: sqlite3.Connection, source_id: int, uid: str, principal: int) -> None:
    """Before a create that names its own id: 409 id_taken when someone else last wrote an event with that UID, even
    one deleted since, so nobody takes over another's event or its authorship (docs/DESIGN.md). The same writer's retry
    passes. Nothing is recorded here: perform_write records the writer once the create landed."""
    found = writer(conn, source_id, uid)
    if found is not None and found != principal:
        raise ApiError(409, "id_taken", "An event with this id exists or existed in this calendar; leave out id, or use a new one")


def get_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row:
    """An event. A channel's message is an item too, and never one: loam.inbound reads those, by its own rules."""
    row = conn.execute(f"{_ITEM_SQL} WHERE i.id = ? AND i.item_type = 'event'", (item_id,)).fetchone()
    if row is None:
        raise NotFound("No such event")
    return row


def _day_bounds(d: date, tz: str) -> datetime:
    return datetime.combine(d, datetime.min.time(), ZoneInfo(tz)).astimezone(UTC)


def list_events(conn: sqlite3.Connection, start: date, end: date, tz: str, tag_keys: list[str] | None = None) -> list[sqlite3.Row]:
    """Events of visible sources of enabled integrations overlapping [start, end) in loam's timezone (not messages)."""
    lo, hi = now_iso(_day_bounds(start, tz)), now_iso(_day_bounds(end, tz))
    rows = conn.execute(
        "SELECT i.*, s.integration_id, s.name AS source_name, s.color AS source_color, s.tags_override_json,"
        " s.permission_override, g.name AS integration_name, g.default_tags_json, g.health, g.last_success_at, g.kind, g.permission"
        " FROM item i JOIN integration_source s ON s.id = i.source_id JOIN integration g ON g.id = s.integration_id"
        " WHERE i.item_type = 'event' AND s.visible = 1 AND g.enabled = 1 AND ("
        "   (i.starts_at IS NOT NULL AND i.starts_at < ? AND (i.ends_at > ? OR i.starts_at >= ?))"
        "   OR (i.start_date IS NOT NULL AND i.start_date < ? AND i.end_date > ?))"
        " ORDER BY COALESCE(i.start_date, i.starts_at), i.ends_at, i.id",
        (hi, lo, lo, end.isoformat(), start.isoformat()),
    ).fetchall()
    if tag_keys:
        wanted = {tags.key(tags.clean(k)) for k in tag_keys}
        rows = [r for r in rows if wanted & set(_event_tags(r))]
    return rows


def _event_tags(row: sqlite3.Row) -> list[str]:
    override = _loads(row["tags_override_json"], None) if row["tags_override_json"] else None
    return override if override is not None else _loads(row["default_tags_json"], [])


def links_for(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> dict[tuple[int, str], list[str]]:
    out: dict[tuple[int, str], list[str]] = {(r["source_id"], r["remote_key"]): [] for r in rows}
    if not out:
        return out
    source_ids = {r["source_id"] for r in rows}
    for link in conn.execute(
        f"SELECT l.source_id, l.remote_key, l.goal_id FROM item_goal_link l WHERE l.source_id IN ({','.join('?' * len(source_ids))})"
        " AND (l.goal_id LIKE 'recurrence:%' OR EXISTS (SELECT 1 FROM goal g WHERE g.id = l.goal_id AND g.deleted_at IS NULL))"
        " ORDER BY l.created_at",
        list(source_ids),
    ):
        key = (link["source_id"], link["remote_key"])
        if key in out:
            out[key].append(link["goal_id"])
    return out


def event_json(row: sqlite3.Row, goal_ids: list[str]) -> dict:
    data = _loads(row["data_json"], {})
    return {
        "id": row["id"],
        "source_id": row["source_id"],
        "integration_id": row["integration_id"],
        "key": row["remote_key"],
        "title": row["title"],
        "all_day": bool(row["all_day"]),
        "start": row["start_date"] if row["all_day"] else row["starts_at"],
        "end": row["end_date"] if row["all_day"] else row["ends_at"],
        "location": row["location"],
        "url": row["url"],
        "busy": data.get("busy", "busy"),
        "status": data.get("status"),
        "series": bool(data.get("series")),
        "description": data.get("description"),
        "organizer": data.get("organizer"),  # {name, email} from the calendar, or null
        "tags": _event_tags(row),
        "color": row["source_color"],
        "calendar": row["source_name"],
        "integration": row["integration_name"],
        "goal_ids": goal_ids,
        "writable": writable(row),  # loam may change or delete it (a writable calendar, not a recurring event)
        "fetched_at": row["fetched_at"],
    }


def writable(row: sqlite3.Row) -> bool:
    """An item row (from get_item or list_events) that loam may change: its calendar is writable through the
    gate's rule, and it isn't an instance of a recurring event (read-only in loam)."""
    k = core.KINDS.get(row["kind"])
    return bool(k) and core.effective_permission(k, row["permission"], row["permission_override"]) == "read_write" \
        and not _loads(row["data_json"], {}).get("series")


def local_slot(row: sqlite3.Row, tz: str) -> tuple[date, str | None, str | None]:
    """A goal's slot for an event: its local date and HH:MM times (times only within one day)."""
    if row["all_day"]:
        return date.fromisoformat(row["start_date"]), None, None
    zone = ZoneInfo(tz)
    start = datetime.fromisoformat(row["starts_at"]).astimezone(zone)
    end = datetime.fromisoformat(row["ends_at"]).astimezone(zone) if row["ends_at"] else None
    end_time = end.strftime("%H:%M") if end and end.date() == start.date() and end > start else None
    return start.date(), start.strftime("%H:%M"), end_time


_ITEM_SQL = (
    "SELECT i.*, s.integration_id, s.name AS source_name, s.color AS source_color, s.tags_override_json, s.visible,"
    " s.permission_override, g.name AS integration_name, g.default_tags_json, g.enabled, g.health, g.last_success_at, g.kind, g.permission"
    " FROM item i JOIN integration_source s ON s.id = i.source_id JOIN integration g ON g.id = s.integration_id"
)


def events_shown(conn: sqlite3.Connection, item_ids: list[int]) -> list[sqlite3.Row]:
    """Of these items, the events GET /events/{id} shows: of a visible calendar of an enabled integration (search hits)."""
    return conn.execute(f"{_ITEM_SQL} WHERE i.id IN ({','.join('?' * len(item_ids))}) AND i.item_type = 'event'"
                        " AND s.visible = 1 AND g.enabled = 1", item_ids).fetchall()


def series_instance(conn: sqlite3.Connection, source_id: int, uid: str, day: date) -> int:
    """The instance standing for a recurring event (its UID): the first that starts on or after `day`, else the last."""
    start = "coalesce(start_date, starts_at)"
    return conn.execute(f"SELECT id FROM item WHERE source_id = ? AND item_type = 'event' AND json_extract(data_json, '$.uid') = ?"
                        f" ORDER BY {start} < ?, CASE WHEN {start} >= ? THEN {start} END, {start} DESC, id LIMIT 1",
                        (source_id, uid, day.isoformat(), day.isoformat())).fetchone()[0]


def items_of_goal(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    """The events a goal is linked to."""
    return conn.execute(f"{_ITEM_SQL} JOIN item_goal_link l ON l.source_id = i.source_id AND l.remote_key = i.remote_key"
                        " WHERE l.goal_id = ? AND i.item_type = 'event'", (goal_id,)).fetchall()


def time_block_source(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT s.*, g.kind, g.permission FROM integration_source s JOIN integration g ON g.id = s.integration_id"
                        " WHERE s.time_block = 1 AND g.enabled = 1").fetchone()


def mirror_links(conn: sqlite3.Connection, source_id: int, tz: str, principal: int) -> int:
    """A linked day goal takes its event's date and time (the event is the source of truth for a
    linked goal's time). Only a goal with exactly one linked event (two events can't both set it), not done
    (a done goal is history), and a plain goal: an occurrence keeps its series' slot. Returns how many changed."""
    from loam import goals  # goals doesn't know about integrations; only this direction imports
    changed = 0
    rows = conn.execute(
        "SELECT i.*, x.id AS goal_id, x.period_start AS g_day, x.start_time AS g_start, x.end_time AS g_end"
        " FROM item i JOIN item_goal_link l ON l.source_id = i.source_id AND l.remote_key = i.remote_key"
        " JOIN goal x ON x.id = l.goal_id AND x.deleted_at IS NULL AND x.horizon = 'day' AND x.recur_freq IS NULL AND x.done_date IS NULL"
        " WHERE i.source_id = ? AND i.item_type = 'event' AND (SELECT COUNT(*) FROM item_goal_link o WHERE o.goal_id = l.goal_id) = 1",
        (source_id,),
    ).fetchall()
    for row in rows:
        d, start, end = local_slot(row, tz)
        if (row["g_day"], row["g_start"], row["g_end"]) == (d.isoformat(), start, end):
            continue
        goals.update(conn, row["goal_id"], {"date": d, "start_time": start, "end_time": end}, principal)
        changed += 1
    return changed


def calendars_json(conn: sqlite3.Connection) -> list[dict]:
    """The legend: every visible calendar of an enabled integration with its health and last sync (a channel's
    resources are folders and chats, a reading library is no calendar: only sources of event kinds)."""
    rows = conn.execute(
        "SELECT s.*, g.name AS integration_name, g.health, g.last_success_at, g.last_error, g.permission, g.kind, g.default_tags_json"
        " FROM integration_source s JOIN integration g ON g.id = s.integration_id WHERE s.visible = 1 AND g.enabled = 1 ORDER BY g.name, s.name"
    ).fetchall()
    out = []
    for r in rows:
        k = core.KINDS.get(r["kind"])
        if k is None or k.item_type != "event":
            continue
        out.append({
            "source_id": r["id"], "integration_id": r["integration_id"], "name": r["name"], "color": r["color"],
            "integration": r["integration_name"], "health": r["health"], "last_success_at": r["last_success_at"],
            "last_error": r["last_error"], "tags": _event_tags(r),
            "writable": bool(k) and core.effective_permission(k, r["permission"], r["permission_override"]) == "read_write",
            "time_block": bool(r["time_block"]),
        })
    return out


# --- links ------------------------------------------------------------------------------------------------------


def link(conn: sqlite3.Connection, source_id: int, remote_key: str, goal_id: str, principal: int) -> None:
    with db.write(conn):
        conn.execute("INSERT OR IGNORE INTO item_goal_link (source_id, remote_key, goal_id, created_at, created_by_id) VALUES (?, ?, ?, ?, ?)",
                     (source_id, remote_key, goal_id, now_iso(), principal))


def unlink(conn: sqlite3.Connection, source_id: int, remote_key: str, goal_id: str) -> bool:
    with db.write(conn):
        return conn.execute("DELETE FROM item_goal_link WHERE source_id = ? AND remote_key = ? AND goal_id = ?",
                            (source_id, remote_key, goal_id)).rowcount > 0


def purge_links(conn: sqlite3.Connection) -> int:
    """Links to goals that were purged (soft deletes older than 30 days are removed for good)."""
    with db.write(conn):
        return conn.execute(
            "DELETE FROM item_goal_link WHERE goal_id NOT LIKE 'recurrence:%' AND NOT EXISTS (SELECT 1 FROM goal g WHERE g.id = item_goal_link.goal_id)"
        ).rowcount


# --- the sync log and health ---------------------------------------------------------------------------------------


def add_log(conn: sqlite3.Connection, integration_id: int, *, trigger: str, action: str, outcome: str, counts: dict | None = None,
            message: str | None = None, details: dict | list | None = None, at: str | None = None, by: int | None = None) -> int:
    """`by`: the principal id that caused a write; shown as " by <name>" after the message (log_json)."""
    with db.write(conn):
        log_id = conn.execute(
            "INSERT INTO integration_log (integration_id, at, trigger, action, outcome, counts_json, message, details_json, principal_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (integration_id, at or now_iso(), trigger, action, outcome, json.dumps(counts) if counts else None,
             scrub(message) if message else None, scrub(json.dumps(details, default=str)) if details else None, by),
        ).lastrowid
        conn.execute(
            "DELETE FROM integration_log WHERE integration_id = ? AND id NOT IN"
            " (SELECT id FROM integration_log WHERE integration_id = ? ORDER BY id DESC LIMIT ?)",
            (integration_id, integration_id, LOG_KEEP),
        )
    return log_id


def list_log(conn: sqlite3.Connection, integration_id: int, limit: int = LOG_PAGE, before: int | None = None) -> list[dict]:
    """The sync log, newest first: the latest `limit` rows, or those older than row `before`. A line of a hook's call
    handed to an agent (loam.hook_calls: its details name the agent's inbox item) names the run that took it,
    once one has (`run_id`): the agent's first run whose inbox cursor reached it."""
    older = "AND id < ?" if before is not None else ""
    rows = conn.execute(f"SELECT * FROM integration_log WHERE integration_id = ? {older} ORDER BY id DESC LIMIT ?",
                        (integration_id, *(() if before is None else (before,)), limit))
    names = agents.names(conn)
    out = [log_json(r, names) for r in rows]
    for d in (r["details"] for r in out):
        if isinstance(d, dict) and d.get("inbox_item_id") is not None:
            run = conn.execute("SELECT id FROM agent_run WHERE agent_id = ? AND trigger != 'chat' AND inbox_cursor >= ? ORDER BY id LIMIT 1",
                               (d.get("agent_id"), d["inbox_item_id"])).fetchone()
            d["run_id"] = run and run[0]
    return out


def log_json(r: sqlite3.Row, names: dict[int, str]) -> dict:
    message = r["message"] if r["principal_id"] is None else f"{r['message']} by {names[r['principal_id']]}"
    return {"id": r["id"], "at": r["at"], "trigger": r["trigger"], "action": r["action"], "outcome": r["outcome"],
            "counts": _loads(r["counts_json"], None), "message": message, "details": _loads(r["details_json"], None),
            "acknowledged": bool(r["acknowledged"])}


def backoff(interval_s: int, failures: int, rng: random.Random | None = None) -> timedelta:
    """After the n-th consecutive failure: min(interval × 2^(n−1), 6 h), ± 10 %."""
    base = min(timedelta(seconds=interval_s * 2 ** max(failures - 1, 0)), MAX_BACKOFF)
    return base * (rng or random).uniform(0.9, 1.1)


def next_daily(now: datetime, tz: str, at: str) -> datetime:
    """The first `at` (HH:MM, wall-clock time in `tz`) after `now`, in UTC: the same local time every day, across DST.
    Compared as instants, never wall-clock times, as `last_daily`: an `at` in the spring-forward gap (02:30 the night
    02:00 becomes 03:00) is the instant zoneinfo gives it (fold 0: 03:30 summer time), once that night; one the clocks
    go back through (fold 0) is its first instant, once, so a run in the repeated hour waits for tomorrow's. Always
    after `now`."""
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    hour, minute = (int(p) for p in at.split(":"))
    for day in (local.date(), local.date() + timedelta(days=1)):
        when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).astimezone(UTC)
        if when > now:
            break
    return when


def last_daily(now: datetime, tz: str, at: str) -> datetime:
    """The latest `at` (HH:MM, wall-clock time in `tz`) at or before `now`, in UTC: `next_daily`'s mirror, across DST.
    Compared as instants, never wall-clock times: an `at` in the spring-forward gap (02:30 the night 02:00 becomes 03:00)
    is the instant zoneinfo gives it (fold 0: 03:30 summer time), and until then the night before's is the latest; one
    the clocks go back through (fold 0) is its first instant. Never after `now`."""
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    hour, minute = (int(p) for p in at.split(":"))
    for day in (local.date(), local.date() - timedelta(days=1)):
        when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).astimezone(UTC)
        if when <= now:
            break
    return when


def record_run(conn: sqlite3.Connection, integration_id: int, *, outcome: str, error: str | None, attention: bool,
               timezone: str, now: datetime | None = None, soon: bool = False, wait: float | None = None) -> sqlite3.Row:
    """Health and the next run after a sync: ok/warning reset the failure count, and the next run is at the interval,
    or in core.BEHIND_S when a pull was `behind` (`soon`); a retryable error backs off, at least the `wait` seconds the
    remote asked for (a 429's, core.RetryableError.retry_after), at most MAX_BACKOFF (core.wait_s); an auth or config error stops
    the schedule until something changes (needs_attention). A kind synced at a time of day (config `sync_at`: Granola,
    19:30 in `timezone`) runs next at that time, not after the interval, so a Sync now at 10:00 leaves the nightly run
    where it was; its interval is only the base of its backoff."""
    row = get_integration(conn, integration_id)
    now = now or datetime.now(UTC)
    at = now_iso(now)
    sets: dict = {"last_run_at": at}
    if outcome in ("ok", "warning"):
        wait = min(row["interval_s"], core.BEHIND_S) if soon else row["interval_s"]
        daily = _loads(row["config_json"], {}).get("sync_at")
        sets.update(health=HEALTH_OK if outcome == "ok" else HEALTH_WARNING, last_success_at=at, last_error=None, consecutive_failures=0,
                    next_run_at=now_iso(next_daily(now, timezone, daily) if daily and not soon else now + timedelta(seconds=wait)))
    elif attention:
        sets.update(health=HEALTH_ATTENTION, last_error=scrub(error or "needs attention"), next_run_at=None,
                    consecutive_failures=row["consecutive_failures"] + 1)
    else:
        failures = row["consecutive_failures"] + 1
        sets.update(health=HEALTH_FAILING, last_error=scrub(error or "failed"), consecutive_failures=failures,
                    next_run_at=now_iso(now + max(backoff(row["interval_s"], failures), timedelta(seconds=core.wait_s(wait) or 0))))
    if not row["enabled"]:
        sets["health"] = HEALTH_DISABLED
        sets["next_run_at"] = None
    if row["kind"] in core.KINDS and not core.pulls(core.KINDS[row["kind"]]):  # a push's: health and the log, never a next run
        sets["next_run_at"] = None
    with db.write(conn):
        conn.execute(f"UPDATE integration SET {', '.join(f'{c} = ?' for c in sets)} WHERE id = ?", (*sets.values(), integration_id))
    return get_integration(conn, integration_id)


def due_integrations(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    """Those whose run is due; never one of a local kind, which has nothing to sync (core.is_local), nor one loam
    doesn't pull (core.pulls: Kindle's comes pushed)."""
    at = now_iso(now)
    rows = conn.execute(
        "SELECT id, kind FROM integration WHERE enabled = 1 AND health != ? AND (next_run_at IS NULL OR next_run_at <= ?) ORDER BY next_run_at, id",
        (HEALTH_ATTENTION, at),
    )
    return [r["id"] for r in rows if not core.is_local(core.KINDS.get(r["kind"])) and core.pulls(core.KINDS.get(r["kind"]))]
