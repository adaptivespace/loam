-- Skills assigned to agents (ADR 0022): `skills_json` is the sorted list of skill ids, versioned with the rest of
-- the agent's definition, so restoring a version restores its skills. A run records the version of each it got, resolved
-- once at its start (the latest then: [{"id", "name", "version", "version_id"}]); its bundle and the route that hands out
-- the files read only that. A definition or run from before this has none. Columns added, no table rebuilt.
ALTER TABLE agent ADD COLUMN skills_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE agent_run ADD COLUMN skills_json TEXT NOT NULL DEFAULT '[]';
