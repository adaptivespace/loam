"""Application factory: one process serving the SPA, the session API, the agents' API and its MCP endpoint, /health
and the integration scheduler."""

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from secrets import token_urlsafe

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from loam import agent_setup, agents, attachments, auth, backups, briefing, briefing_config, briefing_trial, bundle, chat, comments, contact_merge, contacts, db, desk, feeds, gateway, github_act, github_read, goals, granola, highlights, hook_calls, inbound, inbox, ingest, instance, knowledge_setup, mcp, password_reset, memory, notes, notes_backlog, notes_backup, notes_organise, notes_transfer, passage, private_rules, providers, reader_feeds, reader_inbox, reader_newsletters, reader_save, reading, reading_images, refusals, releases, review, runs, search, secrets, secrets_api, share, skills, tags, targets, tokens, unplanned, user_md, vault_lint, wake
from loam.config import Settings
from loam.http import ApiError, install_error_handlers
from loam.integrations import api as integrations_api, engine, push, scheduler, store as integration_store


def rollback_marker(db_path: str) -> Path:
    """Where scripts/rollback.sh's opt-in lies, beside the database: the names of the migrations it accepts."""
    return Path(db_path).with_name(f"{Path(db_path).stem}-rollback.txt")


def accept_rollback(db_path: str) -> list[str]:
    """scripts/rollback.sh's opt-in (ADR 0037), run in the older code it goes back to: the migrations the database
    has that this code doesn't, by name, written to rollback_marker, so this code starts on the database anyway, while
    it has those and no others. A loam that knows them all deletes the marker as it starts. Returns them."""
    with closing(db.connect(db_path)) as conn:
        names = db.unknown(conn)
    marker = rollback_marker(db_path)
    if names:
        marker.write_text("".join(f"{name}\n" for name in names))
    else:
        marker.unlink(missing_ok=True)
    return names


def start_database(conn: sqlite3.Connection, public_url: str | None) -> int:
    """What loam does to its database at every start, before it serves: the migrations, then what settles, purges and
    refreshes. Only the database and what's beside it: an attachment it purges, the notes a restore brought.
    scripts/deploy.sh runs it on a copy of the database before a restart, so whatever a start adds here is checked there
    too. Returns the latest migration.

    A database a newer loam migrated stops it first, untouched: its code would misread a schema it doesn't know.
    Unless scripts/rollback.sh accepted exactly those migrations (accept_rollback): a deliberate rollback keeps its data.
    One whose number this code ships under another name, not applied, is left to db.migrate, which says it was renamed.
    The CLI doesn't check (`loam restore` is how such a database is replaced, and `loam backup` how it's kept)."""
    marker = rollback_marker(conn.execute("PRAGMA database_list").fetchone()[2])
    accepted = set(marker.read_text().split()) if marker.is_file() else set()
    shipped = {number: script.name for number, script in db.migrations()}

    def renamed(name: str) -> bool:  # db.migrate's clash: its number ships under a name not applied
        other = shipped.get(int(name[:4]))  # a database from an earlier version has no record, and only numbers not shipped here
        return other is not None and not conn.execute("SELECT 1 FROM schema_migration WHERE name = ?", (other,)).fetchone()

    newer = [name for name in db.unknown(conn) if not renamed(name)]
    if refused := [name for name in newer if name not in accepted]:
        raise RuntimeError(f"This database was migrated by a newer loam (migrations this one doesn't have: {', '.join(refused)}); "
                           "start that version, or restore a backup made before the update (docs/OPERATIONS.md §F)")
    if newer:
        logging.getLogger("loam").warning("This database was migrated by a newer loam (%s); starting anyway, as "
                                           "scripts/rollback.sh accepted them (docs/OPERATIONS.md §F)", ", ".join(newer))
    else:
        marker.unlink(missing_ok=True)  # a loam that knows them all: the opt-in is spent
    latest = db.migrate(conn)
    notes_backup.finish(conn)  # a restore's notes, unpacked beside this database, before anything reads or syncs them
    instance.settle(conn, public_url)
    goals.purge_deleted(conn)  # the scheduler repeats this once a day while the process runs
    attachments.purge(conn)
    integration_store.purge_links(conn)
    gateway.purge(conn)
    secrets.purge(conn)  # the secret store's audit after a year (ADR 0061), on SQLite's clock as its trigger
    share.purge(conn)
    memory.purge(conn)
    contact_merge.purge(conn)  # merges' snapshots past their 30 days (ADR 0065)
    chat.purge(conn)  # changes in place's requests past their 30 days (#87)
    contact_merge.backfill(conn)  # loam's duplicate check over every contact, once (ADR 0065 §4)
    tags.backfill(conn)  # goals written before tags existed
    briefing_config.ensure(conn)  # the briefing's configuration: version 1, once; a current version in schema 1 or 2 upgraded to schema 3's sections, never failing; loam's replaced texts and task notes still an earlier text of loam's, today's
    memory.refresh_review(conn)  # the review of USER.md's task: notes still an earlier text of loam's, today's
    return latest


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    secrets.install_redaction()
    with closing(db.connect(settings.db_path)) as conn:
        start_database(conn, settings.public_url)
        instance.load_timezone(conn, settings)

    env = engine.Env(settings, secrets.SecretStore(settings))
    sched = scheduler.Scheduler(env)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.loop = asyncio.get_running_loop()
        if settings.scheduler:
            sched.start()
        yield
        await sched.stop()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.integrations = env
    app.state.reading_images = reading_images.Images(reading_images.folder(settings.db_path), settings.reading_images_mb * 1024 * 1024)
    app.state.share_limits = share.Limits()
    app.state.bell = wake.Bell()  # rung when a run may be due at once; the orchestrator's long poll waits on it
    app.state.chat_bell = wake.Bell()  # rung when a chat turn may have changed; the Chat page's event streams wait on it
    app.state.scheduler = sched
    install_error_handlers(app)
    tokens.install(app)  # before auth.init: its security headers must wrap the bearer gate's 401s too
    push.install(app)  # around the bearer gate on the push route: its limit per address, before any token is looked up
    auth.init(app)

    # The version running: the image's LOAM_REVISION, a release's tag (YYYY.MM.N) or the commit a checkout's
    # image was built from; null when its build didn't say. Public, as /health is: the source of every version is too.
    @app.get("/health", include_in_schema=False)
    def health(request: Request) -> dict:
        return {"version": request.app.state.settings.revision}

    # auth.init's middleware authenticates /ui/api/ and sets the principal; require_session is the fail-closed backstop.
    app.include_router(auth.router, prefix="/ui/api")
    app.include_router(password_reset.router, prefix="/ui/api")  # Forgot your password: its request and reset public (auth.PUBLIC)
    app.include_router(granola.router, prefix="/ui/api")  # Granola's OAuth callback: public, bound by its state (auth.PUBLIC)
    owner_only = [Depends(auth.require_session)]
    for shared in (goals.router, comments.router, attachments.router, tags.router, contacts.router, integrations_api.router, notes.router,
                   github_read.router):  # GitHub's repositories: yours for the agent page's Grants
        app.include_router(shared, prefix="/ui/api", dependencies=owner_only)
    app.include_router(tags.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(contacts.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(contact_merge.router, prefix="/ui/api", dependencies=owner_only)  # merging and undoing (ADR 0065): never on /api/v1
    app.include_router(notes.owner_router, prefix="/ui/api", dependencies=owner_only)  # deleting a note
    app.include_router(notes_transfer.owner_router, prefix="/ui/api", dependencies=owner_only)  # export and import: yours alone
    app.include_router(notes_organise.owner_router, prefix="/ui/api", dependencies=owner_only)  # Organise my notes: yours alone
    app.include_router(notes_backlog.owner_router, prefix="/ui/api", dependencies=owner_only)  # the notes you had, at your pace: yours alone
    app.include_router(search.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(reading.router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(reading.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(highlights.router, prefix="/ui/api", dependencies=owner_only)  # highlights: the library's other half
    app.include_router(highlights.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(reader_inbox.owner_router, prefix="/ui/api", dependencies=owner_only)  # the Reader's mailbox: never on /api/v1
    app.include_router(reader_save.owner_router, prefix="/ui/api", dependencies=owner_only)  # Save a web page: yours alone
    app.include_router(reader_feeds.owner_router, prefix="/ui/api", dependencies=owner_only)  # feeds: yours alone, never on /api/v1
    app.include_router(reader_newsletters.owner_router, prefix="/ui/api", dependencies=owner_only)  # newsletters: yours alone
    app.include_router(review.owner_router, prefix="/ui/api", dependencies=owner_only)  # the daily review: yours alone, never on /api/v1
    app.include_router(share.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(agents.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(runs.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(chat.owner_router, prefix="/ui/api", dependencies=owner_only)  # chat with agents: yours alone
    app.include_router(passage.owner_router, prefix="/ui/api", dependencies=owner_only)  # a change in place of a passage: yours alone
    app.include_router(memory.owner_router, prefix="/ui/api", dependencies=owner_only)  # what agents remember, on User & Memory
    app.include_router(user_md.owner_router, prefix="/ui/api", dependencies=owner_only)  # USER.md, on User & Memory: yours alone
    app.include_router(bundle.owner_router, prefix="/ui/api", dependencies=owner_only)  # export to your Mac
    app.include_router(skills.owner_router, prefix="/ui/api", dependencies=owner_only)  # your skill library
    app.include_router(tokens.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(feeds.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(integrations_api.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(push.owner_router, prefix="/ui/api", dependencies=owner_only)  # a source's push tokens
    app.include_router(integrations_api.events_owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(integrations_api.events_write_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(gateway.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(github_act.owner_router, prefix="/ui/api", dependencies=owner_only)  # Allow always on GitHub: listed, removed
    app.include_router(inbound.owner_router, prefix="/ui/api", dependencies=owner_only)
    app.include_router(private_rules.owner_router, prefix="/ui/api", dependencies=owner_only)  # #private rules for mail and events: yours alone
    app.include_router(briefing.owner_router, prefix="/ui/api", dependencies=owner_only)  # your Briefings page
    app.include_router(briefing_config.owner_router, prefix="/ui/api", dependencies=owner_only)  # the Daily briefing's settings: yours alone
    app.include_router(briefing_trial.owner_router, prefix="/ui/api", dependencies=owner_only)  # its Try it: yours alone
    app.include_router(desk.owner_router, prefix="/ui/api", dependencies=owner_only)  # the Desk: your sparks and their pages
    app.include_router(instance.owner_router, prefix="/ui/api", dependencies=owner_only)  # Settings → Appearance → Timezone and the walkthrough: yours alone
    app.include_router(secrets_api.owner_router, prefix="/ui/api", dependencies=owner_only)  # Settings → Secrets (ADR 0061): yours alone, write-only
    app.include_router(agent_setup.owner_router, prefix="/ui/api", dependencies=owner_only)  # Setup's Agents: whether a subscription is there, never a value
    app.include_router(providers.owner_router, prefix="/ui/api", dependencies=owner_only)  # Settings → Agents → Providers (ADR 0071): yours alone, never a value
    app.include_router(backups.owner_router, prefix="/ui/api", dependencies=owner_only)  # Settings → Backups: yours alone
    app.include_router(releases.owner_router, prefix="/ui/api", dependencies=owner_only)  # Settings → About's updates: yours alone (ADR 0069)
    app.include_router(targets.owner_router, prefix="/ui/api", dependencies=owner_only)  # Settings → Sources' targets: yours alone, never on /api/v1
    app.include_router(unplanned.owner_router, prefix="/ui/api", dependencies=owner_only)  # your Inbox: yours alone, never on /api/v1
    app.include_router(hook_calls.owner_router, prefix="/ui/api", dependencies=owner_only)  # a hook's calls for an agent: yours alone
    app.include_router(refusals.owner_router, prefix="/ui/api", dependencies=owner_only)  # its Problems' refused writes: yours alone
    app.include_router(ingest.owner_router, prefix="/ui/api", dependencies=owner_only)  # ingest jobs and Needs you: yours alone
    app.include_router(vault_lint.owner_router, prefix="/ui/api", dependencies=owner_only)  # lint jobs: yours alone
    app.include_router(knowledge_setup.owner_router, prefix="/ui/api", dependencies=owner_only)  # Add to knowledge's setup: yours alone
    if integrations_api.goal_changing not in goals.BEFORE_CHANGE:
        goals.BEFORE_CHANGE.append(integrations_api.goal_changing)
    goals.FROM_EVENT = integrations_api.goal_for_event
    # tokens.install's middleware authenticates all of /api/; require_token is the fail-closed backstop.
    for router in (goals.router, comments.router, attachments.router, tags.router, contacts.router, contact_merge.agent_router, reading.router, highlights.router, integrations_api.router,
                   integrations_api.events_write_router, tokens.api_router,
                   inbox.router, gateway.api_router, inbound.api_router,  # an agent's own inbox, sends and messages: not under /ui/api
                   briefing.router,  # the daily briefing's inputs: what an agent writes it from
                   briefing_trial.router,  # a trial of one of its sections: only the trial's own agent
                   search.api_router,  # search: any token, each hit as its read route allows
                   memory.router,  # remember and recall: any token, its own memories only
                   user_md.router,  # USER.md: any token reaches it, only an agent cleared for your profile changes it
                   notes.router,  # vaults' notes: the notes scope, then each vault's own grant
                   ingest.router,  # the ingest: the notes scope, then each of the job's vaults' grants
                   vault_lint.router,  # the vault lint: the notes scope, then the vault's own grant
                   notes_organise.router,  # a proposal of places for your notes: the notes scope, then the vault's own grant
                   github_read.router, github_read.api_router,  # GitHub: the github scope, then the repository's own grant
                   github_act.api_router,  # acting on GitHub: the github scope, then the policy (an act grant first)
                   desk.router,  # the Desk: an agent publishes a spark's page, with the reading scope
                   passage.api_router,  # propose_change: a change in place's run, for its own turn
                   chat.api_router):  # attach_file: a chat run's files, onto its own reply
        app.include_router(router, prefix=tokens.PREFIX, dependencies=[Depends(tokens.bind_run), Depends(tokens.require_token)])
    app.include_router(runs.api_router, prefix=tokens.PREFIX, dependencies=[Depends(tokens.bind_run), Depends(tokens.require_run_access)])
    app.include_router(push.api_router, prefix=tokens.PREFIX)  # a push token's one route: its own require_push
    app.include_router(mcp.router, dependencies=[Depends(tokens.bind_run), Depends(tokens.require_token)])  # the same gate; its tools call the routes above

    # Unknown /ui/api paths answer 401 before 404, so nothing is discoverable without a session.
    fallback = APIRouter(dependencies=[Depends(auth.require_session)])

    @fallback.api_route("/ui/api/{path:path}", methods=["GET", "HEAD", "OPTIONS", "POST", "PATCH", "PUT", "DELETE"], include_in_schema=False)
    def not_found(path: str):
        raise ApiError(404, "not_found", "No such route")

    app.include_router(fallback)

    @app.api_route("/api/{path:path}", methods=["GET", "HEAD", "OPTIONS", "POST", "PATCH", "PUT", "DELETE"], include_in_schema=False)
    def api_not_found(path: str):  # reached only with a valid token; keeps unknown API paths out of the SPA
        raise ApiError(404, "not_found", "No such route")

    # Shared calendars: the token in the path is the credential. Before the SPA, which would
    # otherwise answer an unknown feed path with index.html.
    app.include_router(feeds.public_router)
    # Share links (ADR 0015): the same, for one Reader article and its highlighted passages.
    app.include_router(share.public_router)

    if settings.static_dir:
        _mount_spa(app, settings.static_dir)
    return app


def _mount_spa(app: FastAPI, static_dir: Path) -> None:
    """Serve the built SPA; any non-file path falls back to index.html (client-side routing)."""
    app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")
    index = static_dir / "index.html"

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa(path: str) -> Response:
        candidate = (static_dir / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static_dir.resolve()):
            # The service worker (ADR 0053): asked again each time, so a deploy's new build reaches the browser.
            return FileResponse(candidate, headers={"Cache-Control": "no-cache"} if path == "sw.js" else None)
        # A nonce of its own each time, for the <style> CodeMirror puts its themes in: its CSP says it
        # (loam.auth.STYLE_NONCE), and the page reads it from this meta.
        nonce = token_urlsafe(24)
        page = index.read_text(encoding="utf-8").replace("<head>", f'<head>\n    <meta name="csp-nonce" content="{nonce}">', 1)
        return HTMLResponse(page, headers={"Cache-Control": "no-cache", auth.STYLE_NONCE: nonce})
