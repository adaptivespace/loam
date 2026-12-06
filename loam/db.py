"""SQLite access: one connection per request or job, and the schema's numbered .sql migrations (loam/migrations).

Each migration is recorded by its file name once applied (schema_migration, ADR 0037), and every one not yet
recorded runs at the start, in name order. So a branch takes the next free number and keeps it, whatever order the
branches merge in, and one merged late still runs on a deployed database: by count (PRAGMA user_version) it was skipped
for good once a higher number had run. Numbers stay unique and are never reused, as every loam id; gaps are fine.

The hazard this allows: on a deployed database a migration can run after a higher-numbered one that merged first,
where a new database runs it before. Both must end in one schema. So a migration must not depend on a table or
column that a higher-numbered migration creates (a new database hasn't it yet), nor change what one from a parallel
branch could have changed too, as rebuilding a table another branch adds a column to (the column is lost in one of
the two orders). The first fails every test that starts from a new database. tests/test_backup.py catches the second
for migrations within 5 numbers of each other: it deploys the higher first and compares the schema with a new
database's, skipping the sequential pairs named in its SEQUENTIAL (the higher written knowing the lower). Two branches
adding a column each to one table add them in merge order, so nothing may rely on column order: name the columns.

A migration doesn't control its transaction or connection (BEGIN, COMMIT, PRAGMA, ATTACH, ...): migrate runs each in
one transaction with its record, and db.migrations refuses one that does.

PRAGMA user_version is the highest number applied, for backups and `loam export`; `loam restore` goes by name."""

import logging
import re
import sqlite3
import sysconfig
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

log = logging.getLogger("loam")

# How long a connection waits for another's write lock before SQLite gives up (SQLITE_BUSY): a request then answers
# 503 busy (loam.http.busy_answer).
BUSY_TIMEOUT_MS = 5000
# A write transaction that held the lock this long is logged with who held it, as it lets go: a write that waited
# for it past BUSY_TIMEOUT_MS answered 503 busy, and the line beside that one names the holder. Well below the timeout,
# so a holder that slows the others down shows before one makes them fail.
# staff-engineer: logged when the lock is let go, so a holder that never lets go (a hung thread) logs nothing.
SLOW_WRITE_S = 1.0
# Python's own files and the installed packages' (their commands too), and code from no file (`<string>`, `<frozen ...>`):
# what _holder skips, to show loam's code
_LIBRARY = ("<", *{sysconfig.get_paths()[k] for k in ("stdlib", "platstdlib", "purelib", "platlib", "scripts")})
# loam's own package, kept even when it is installed under site-packages (a non-editable install)
_LOAM = str(Path(__file__).parent)


def search_text(markup: str | None) -> str:
    """SQL's search_text(html): an article's text for the search index (migration 35's view). Never raises: a sync's
    write must not fail over one article's markup."""
    # staff-engineer: imported here, not at the top: loam.db is imported by loam.secrets, which loam.integrations' core
    # imports, so a top-level import of the integrations package made a cycle that broke `import loam.secrets` first
    # (the orchestrator's). Python caches the module after the first call.
    from loam.integrations.html import article_text
    return article_text(markup) if isinstance(markup, str) else ""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # staff-engineer: the search index's triggers call this, so every connection that writes items needs it; loam's
    # all come from here. The sqlite3 command line doesn't have it: there, writing a Reader item fails (ADR 0017).
    conn.create_function("search_text", 1, search_text, deterministic=True)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def write(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A write transaction that takes the write lock up front, so reads inside it (e.g. sort keys)
    can't be invalidated by a concurrent writer before the insert/update lands. Nested inside another
    write it joins that transaction, which commits or rolls back as a whole."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    taken = time.monotonic()
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()
    finally:
        if (held := time.monotonic() - taken) >= SLOW_WRITE_S:
            log.warning("SQLite write lock held %.2f s by %s", held, _holder())


def _holder() -> str:
    """Who is writing, from inside db.write: loam's frames on the stack, innermost first (the call site, then what
    called it, up to the route or the job), as `loam/highlights.py:292 _set_favorite < loam/highlights.py:279 put_favorite`.

    staff-engineer: from the stack, only when a write was slow, so a fast one pays nothing for it; no context variable
    for the route or job to set and keep right. The route's function names the route; the busy warning has its path."""
    frames = [f for f in traceback.extract_stack() if f.filename != __file__ and (f.filename.startswith(_LOAM) or not f.filename.startswith(_LIBRARY))]
    return " < ".join(f"{Path(f.filename).parent.name}/{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames[::-1][:5]) or "?"


@contextmanager
def snapshot(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Reads that must agree, in one read transaction: each statement on its own sees what was committed when it ran,
    so another connection's commit between two of them shows half of a change (WAL lets writers commit meanwhile).
    For reads only: writes take db.write. The snapshot is taken at the first SELECT, not at BEGIN (a deferred BEGIN takes
    no lock). Inside a transaction already, it's that one's. It ends as write does: an error rolls it back, else it
    commits, so a write made in it anyway lands, or fails loudly (SQLITE_BUSY) if another connection wrote since."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


NAME = re.compile(r"\d{4}_[a-z0-9]+(?:_[a-z0-9]+)*\.sql")  # NNNN_snake_case.sql: name order is number order
# Statements that would end, nest or step outside the transaction a migration shares with its record (END is COMMIT;
# PRAGMA user_version is migrate's, and the others fail in a transaction or reach another database).
CONTROL = {"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE", "PRAGMA", "VACUUM", "ATTACH", "DETACH"}
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"  # as goals.now_iso writes it


def migrations() -> list:
    """The migration scripts as (number, file), in name order. A name not NNNN_snake_case.sql raises, since the order
    goes by name, and so do two that share a number: a number names one migration for good (user_version, the restore
    check and migrate's renamed-migration check go by it). scripts/deploy.sh calls this before it restarts anything,
    and migrate before it applies anything."""
    scripts = sorted((f for f in files("loam.migrations").iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    if bad := [f.name for f in scripts if not NAME.fullmatch(f.name)]:
        raise RuntimeError(f"Migrations not named NNNN_snake_case.sql {bad}: rename them")
    numbers = [int(f.name[:4]) for f in scripts]
    if twice := sorted({n for n in numbers if numbers.count(n) > 1}):
        raise RuntimeError(f"Migrations share a number {twice}: renumber the newer above the rest")
    if control := sorted(f"{f.name}: {word}" for f in scripts for word in {_keyword(s) for s in _statements(f.read_text())} & CONTROL):
        raise RuntimeError(f"Migrations control their own transaction or connection {control}: migrate runs each in one "
                           "transaction with its record, so take those statements out")
    return list(zip(numbers, scripts))


def _statements(sql: str) -> Iterator[str]:
    """A script's statements, each whole: a ; in a string, a comment or a trigger's body stays inside its statement.
    What follows the last ; comes as one more (comments, or a statement without its ;)."""
    statement = ""
    for part in sql.split(";"):
        statement += part + ";"
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""


def _keyword(statement: str) -> str:
    """A statement's first word, upper case, past its leading comments."""
    while True:
        statement = statement.lstrip()
        if statement.startswith("--"):
            statement = statement.partition("\n")[2]
        elif statement.startswith("/*"):
            statement = statement.partition("*/")[2]
        else:
            return re.match(r"[A-Za-z]*", statement)[0].upper()


def _has_record(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migration'").fetchone() is not None


def _recorded(conn: sqlite3.Connection, scripts: list) -> set[str]:
    """The names of the migrations applied. A database from an earlier version has no record, only its user_version, and its
    migrations ran in order then, without gaps: its first start records every one numbered up to it, running none
    again (their applied_at is when they were recorded). Table and rows are one transaction, so a crash halfway leaves
    the database as it was, and the next start records it all again."""
    with write(conn):  # the write lock before the look: two processes starting at once record it once
        if not _has_record(conn):
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            conn.execute("CREATE TABLE schema_migration (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
            conn.executemany(f"INSERT INTO schema_migration (name, applied_at) VALUES (?, {_NOW})",
                             [(script.name,) for number, script in scripts if number <= version])
        return {name for (name,) in conn.execute("SELECT name FROM schema_migration")}


def unknown(conn: sqlite3.Connection) -> list[str]:
    """The migrations applied to this database that this code doesn't have, by name: a newer loam's, which `loam
    restore` refuses, and a start too (app.start_database). A database from an earlier version has only its user_version
    to say, its migrations numbered without gaps then: every number above this code's highest. Reads only, so it takes
    a backup opened read-only."""
    scripts = migrations()
    if _has_record(conn):
        known = {script.name for _, script in scripts}
        return [name for (name,) in conn.execute("SELECT name FROM schema_migration ORDER BY name") if name not in known]
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    return [f"{n:04d}" for n in range(max((n for n, _ in scripts), default=0) + 1, version + 1)]


def _dropping_schedules(conn: sqlite3.Connection) -> None:
    """Before migration 57 drops the agents' Schedule: each agent that still has one, in the log, so none goes
    without a trace. The migration itself can't say it, being SQL."""
    for name, schedule in conn.execute("SELECT name, schedule FROM agent WHERE schedule != ''"):
        log.warning("Migration 57 drops %s's schedule (%s): assign it a recurring task instead", name, schedule)


def _dangling(conn: sqlite3.Connection) -> set[tuple]:
    """Rows pointing at nothing: (table, rowid, parent, the columns that point). By the columns, not by the foreign
    key's number (PRAGMA foreign_key_check's fkid), which a migration adding a foreign key column to the table
    renumbers: a row that already pointed at nothing would look new. Still each key on its own, so a row already
    pointing at nothing through one column that a migration breaks through another to the same parent is caught."""
    rows = conn.execute("PRAGMA foreign_key_check").fetchall()
    columns: dict[tuple[str, int], list[str]] = {}
    for table in {r[0] for r in rows}:
        for fkid, column in conn.execute('SELECT id, "from" FROM pragma_foreign_key_list(?) ORDER BY id, seq', (table,)):
            columns.setdefault((table, fkid), []).append(column)
    # staff-engineer: a WITHOUT ROWID table's rows have no rowid (NULL here), so its rows pointing at nothing through one
    # key share one entry, and a migration breaking another row of it through that key isn't told apart. As before.
    return {(table, rowid, parent, tuple(columns[table, fkid])) for table, rowid, parent, fkid in rows}


def migrate(conn: sqlite3.Connection, upto: int | None = None) -> int:
    """Apply every migration not recorded as applied, in name order, each atomically with its record; with `upto`,
    only those numbered up to it (a test seeds a database below a migration, then applies the rest). Returns PRAGMA
    user_version: the highest number applied.

    A pending migration with the number of one applied under another name raises before anything runs: its file was
    renamed, or its number given to another, after it shipped, and under the new name it would run a second time.

    Foreign keys are off while a migration runs and checked before it commits, as SQLite documents for
    rebuilding a table: with them on, dropping the old table would cascade-delete the rows that point at it.
    A migration that leaves a row pointing at nothing, which wasn't already, is rolled back."""
    scripts = migrations()
    done = _recorded(conn, scripts)
    taken = {int(name[:4]): name for name in done}
    pending = [(number, script) for number, script in scripts if script.name not in done and (upto is None or number <= upto)]
    if clash := [f"{script.name} ({taken[number]} applied)" for number, script in pending if number in taken]:
        raise RuntimeError(f"Migrations numbered as one already applied {clash}: a migration keeps its name once it has shipped")
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if not pending:
        return current
    conn.execute("PRAGMA foreign_keys=OFF")  # a no-op inside a transaction, so outside each one
    try:
        for number, script in pending:
            if number == 57:  # staff-engineer: the one migration that says something first; a hook table when there's a second
                _dropping_schedules(conn)
            before = _dangling(conn)  # not this migration's doing
            version = max(current, number)  # one numbered below another already applied leaves it as it is
            conn.executescript(f"BEGIN;\n{script.read_text()}\n"  # the name is NAME's: nothing in it to quote
                               f"INSERT INTO schema_migration (name, applied_at) VALUES ('{script.name}', {_NOW});\n"
                               f"PRAGMA user_version={version};")
            broken = _dangling(conn) - before
            if broken:
                raise RuntimeError(f"Migration {number} left rows pointing at nothing: {sorted(broken)[:5]}")
            conn.commit()
            current = version
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    return current
