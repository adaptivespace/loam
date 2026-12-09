.PHONY: test test-py test-web test-gate test-ext lint-sh licences e2e build dev deploy runtime-check

test: test-py test-web

# pytest-xdist: a worker per core, as the suite takes about 25 minutes in one process. N=0 runs it in one process,
# as before: for a debugger, or to tell whether a failure needs other tests in the same process.
# SHARD=i/n runs the i-th of n about equal parts of the tests (tests/conftest.py), as `make e2e` its specs: CI's shards.
N ?= auto
test-py:
	uv run pytest -q -n $(N) $(if $(SHARD),--shard=$(SHARD))

SVELTE_CHECK := npx svelte-check --tsconfig ./tsconfig.json --fail-on-warnings

test-web: web/node_modules
	cd web && $(SVELTE_CHECK) && npx vitest run

# The fast gate: the checks that read every table, migration, tool, route or script at once. A change anywhere
# can break them, so no targeted set includes them, and they used to fail only in the 40-minute full run, after review.
# Run it always, with your targeted tests; CI runs it on pull requests and main (.github/workflows/gate.yml). It must
# stay under 2 minutes: a test belongs here only when it checks a whole registry, not one feature.
# In order: every table's ids; the migrations' names, numbers and statements, their record by name and every two within
# 5 numbers in either order; every search trigger; every test that replays migrations over an older database
# (the replay from 17 drops every table added since, so a new table goes into its list); the MCP tool table against its
# routes, docs/API.md and the primer; the routes under /api/v1, /ui/api and /s; every integration kind; every script
# and the docs' commands. svelte-check reads every page; lint-sh every script; licences every dependency.
GATE := \
	tests/test_ids.py \
	tests/test_backup.py::test_the_migrations_shipped_are_named_in_order_with_one_number_each \
	tests/test_backup.py::test_two_migrations_with_one_number_stop_loam_before_it_migrates \
	tests/test_backup.py::test_a_migration_named_out_of_form_stops_loam_before_it_migrates \
	tests/test_backup.py::test_a_migration_renamed_after_it_shipped_stops_loam_before_it_runs_again \
	tests/test_backup.py::test_an_existing_database_is_recorded_on_its_first_start_without_a_migration_run_again \
	tests/test_backup.py::test_two_branches_migrations_apply_in_either_merge_order \
	tests/test_backup.py::test_a_migration_that_controls_its_transaction_stops_loam_before_it_migrates \
	tests/test_backup.py::test_a_trigger_a_string_or_a_comment_saying_begin_or_commit_is_no_control \
	tests/test_backup.py::test_migrations_in_flight_together_give_one_schema_in_either_order \
	tests/test_backup.py::test_the_order_check_fails_parallel_migrations_that_dont_commute_and_passes_sequential_ones \
	tests/test_search_index.py::test_every_source_table_has_its_triggers \
	tests/test_backup.py::test_restore_migrates_an_older_backup \
	tests/test_goals.py::test_decade_goals_become_life_goals_and_decade_is_gone \
	tests/test_agents.py::test_existing_tokens_become_agents_with_the_same_names_and_scopes \
	tests/test_agents.py::test_the_migration_maps_every_stored_name_to_an_id \
	tests/test_agents.py::test_migration_57_drops_the_schedule_keeping_every_agent_version_and_run_and_logs_one_still_set \
	tests/test_timed_tasks.py::test_series_assigned_before_the_migration_get_their_pick_up \
	tests/test_inbox.py::test_migration_17_keeps_runs_their_ids_and_the_sequence \
	tests/test_contacts.py::test_the_migration_adds_source_and_leaves_every_entry_as_it_was \
	tests/test_favorites.py::test_migration_66_is_safe_on_a_database_with_no_highlights_and_stars_nothing \
	tests/test_instance.py::test_an_existing_database_keeps_the_domain_its_events_use \
	tests/test_instance.py::test_of_the_domains_its_events_use_the_public_urls_host_wins \
	tests/test_instance.py::test_a_restored_backup_from_before_the_domain_gets_one_now_or_at_the_next_start \
	tests/test_meetings.py::test_the_migration_converts_only_the_files_loam_may_write \
	tests/test_memory.py::test_migration_38_keeps_the_sync_logs_ids_and_its_sequence \
	tests/test_memory.py::test_migration_39_counts_a_run_in_progress_as_restricted \
	tests/test_memory.py::test_migration_40_has_agents_deleted_before_it_forget_their_memories \
	tests/test_memory.py::test_migration_79_keeps_every_memory_and_its_sequence_and_takes_the_source_chat \
	tests/test_library.py::test_migration_52_rebuilds_the_outbox_keeping_its_rows_its_ids_and_its_sequence \
	tests/test_library.py::test_migration_65_moves_later_and_shortlist_to_the_inbox_keeping_everything_else \
	tests/test_library.py::test_migration_82_keeps_the_owners_data_and_the_reader_favorites_review_and_share_link_read_as_before \
	tests/test_library.py::test_migration_82_refuses_while_a_readwise_library_or_its_outbox_holds_anything_and_changes_nothing \
	tests/test_library.py::test_migration_92_drops_the_outbox_82_kept_for_a_rollback_and_nothing_else \
	tests/test_library.py::test_migration_92_refuses_while_the_outbox_holds_a_row_and_changes_nothing \
	tests/test_agents.py::test_migration_142_drops_the_pilots_leftovers_and_a_restored_backup_from_the_pilot_works \
	tests/test_agents.py::test_migration_125_stops_while_a_use_eval_copy_is_live_and_changes_nothing \
	tests/test_recurrence.py::test_migration_56_keeps_every_goal_its_indexes_and_its_search \
	tests/test_desk.py::test_migration_91_makes_beats_sparks_keeping_every_row_link_and_id \
	tests/test_briefing_template.py::test_migration_95_makes_the_one_configuration_the_first_template_with_its_versions_briefings_trial_and_task \
	tests/test_restricted_items.py::test_migration_41_marks_what_agents_restricted_now_or_then_wrote \
	tests/test_search_index.py::test_the_migration_indexes_an_existing_database \
	tests/test_search_reading.py::test_the_migration_indexes_the_articles_already_synced \
	tests/test_search_events.py::test_the_migration_indexes_the_events_already_synced \
	tests/test_search_messages.py::test_the_migration_indexes_the_messages_already_kept \
	tests/test_search_chat.py::test_the_migration_indexes_the_chats_you_already_have \
	tests/test_chat_items.py::test_migration_101_keeps_every_note_copy_as_a_note_in_chat_context \
	tests/test_mcp.py::test_an_agent_sees_only_the_tools_its_scopes_allow \
	tests/test_mcp.py::test_every_tool_is_a_route_that_takes_its_arguments_and_asks_for_its_scope \
	tests/test_mcp.py::test_the_docs_list_exactly_the_tools \
	tests/test_mcp.py::test_the_primer_names_the_tools_and_every_tool_it_names_exists \
	tests/test_inbox.py::test_the_primer_is_in_every_bundle_and_shown_verbatim_in_the_docs \
	tests/test_tokens.py::test_a_write_only_token_never_reads_through_its_writes \
	tests/test_tokens.py::test_openapi_needs_a_token_and_lists_only_the_agents_api \
	tests/test_auth.py::test_a_malformed_body_is_401_without_a_session_on_every_route \
	tests/test_unplanned.py::test_no_agent_reads_an_entry_through_any_route_tool_search_or_bundle \
	tests/test_review.py::test_no_agent_reaches_your_review_through_any_route_tool_or_search \
	tests/test_share.py::test_loams_headers_are_forced_everywhere_but_on_the_share_page \
	tests/test_integrations.py::test_declarations_are_valid \
	tests/test_scripts.py::test_every_script_follows_the_rules \
	tests/test_scripts.py::test_the_guides_leave_nothing_to_type_by_hand \
	tests/test_scripts.py::test_every_citation_of_an_operations_step_names_one_it_has

# In parallel too, as N says: its pytest takes about 60 s in one process and 15 to 20 s with 4 or more workers.
test-gate: web/node_modules lint-sh licences
	uv run pytest -q -n $(N) $(GATE)
	cd web && $(SVELTE_CHECK)

# Every dependency in uv.lock and web/package-lock.json, dev ones too, under a licence AGPL-3.0 allows, or an exception
# that says why: scripts/licence_check.py has both lists. In the gate, so CI runs it on every pull request.
# Then every Python package installed here and every npm package the SPA's build bundles has the licence text the
# image's notices need (scripts/notices.py): the build lists what it bundled (web/bundled-packages.json).
licences: build
	uv run python scripts/licence_check.py
	uv run python scripts/notices.py check

# The Kindle extension's courier (extension/kindle): Node's own test runner, nothing to install or build. The
# Python suite runs them too (tests/test_kindle.py), as it runs shellcheck.
test-ext:
	cd extension/kindle && node --test test/*.test.js

# No install scripts: one runs a dependency's code as you. None is needed; only fsevents (macOS only) has one, and its
# prebuilt binary works without it. CI installs the same way (.github/workflows/gate.yml).
web/node_modules: web/package-lock.json
	cd web && npm ci --ignore-scripts --no-audit --no-fund
	@touch $@

build: web/node_modules
	cd web && npm run build

# Playwright flows (needs `npx playwright install chromium` once), each worker against a loam of its own on a throwaway
# database (web/e2e/loam.ts): four workers (web/playwright.config.ts), or as many as N says (CI: one per CPU);
# N=1 runs one, as before, and so does N=0 (pytest's one process; Playwright would wait forever for zero workers).
# N=auto, pytest's default here, keeps the config's four. SHARD=i/n runs the i-th of n parts (Playwright's --shard), as
# CI does. `uv sync` first, in this shell (CI's UV_LOCKED holds it to uv.lock; --inexact, as `uv run` syncs):
# each worker's servers start with `uv run`, and in a fresh worktree several of them at once raced to create .venv, and
# one failed.
e2e: build
	uv sync --inexact
	cd web && npx playwright test $(if $(filter-out auto,$(N)),--workers=$(if $(filter 0,$(N)),1,$(N))) $(if $(SHARD),--shard=$(SHARD))

# The runtimes refuse what loam's generated settings deny and read an answer within loam's budget whole
# (tests/test_runtimes.py): every runtime runner/Dockerfile can install, at the version it pins, into .cache/runtimes,
# against a fake model API and a fake MCP server. Needs npm and network once.
RUNTIMES := .cache/runtimes
runtime-check:
	mkdir -p $(RUNTIMES) && npm install --prefix $(RUNTIMES) --no-save --no-audit --no-fund \
		$$(sed -n 's/.*npm install -g \([^ ;]*@[0-9][^ ;]*\).*/\1/p' $(CURDIR)/runner/Dockerfile)
	LOAM_RUNTIMES=$(CURDIR)/$(RUNTIMES)/node_modules/.bin uv run pytest -q tests/test_runtimes.py

# API on :8484 with a local database; run `cd web && npm run dev` alongside for the SPA on :5173.
dev:
	mkdir -p .data
	LOAM_DB=.data/loam.db LOAM_TOTP_KEY=$${LOAM_TOTP_KEY:?export a Fernet key, see CONTRIBUTING.md} \
		uv run uvicorn --factory loam.app:create_app --port 8484 --reload --no-access-log

# Production, after merging a PR: pull main, back up the database, rebuild, check health (docs/OPERATIONS.md §Deploy).
deploy:
	scripts/deploy.sh

# The scripts in scripts/ and install/ (also run by make test when shellcheck is installed; brew install shellcheck).
lint-sh:
	cd scripts && shellcheck -x *.sh ../install/*.sh ../tests/fake_bin/* ../tests/fake_cron/*
