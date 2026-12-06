-- GitHub writes follow the token, and each is held in Approvals (ADR 0063, loam.github_act): you allow a
-- held write once, or always, or refuse it. An Allow always is one row here: writes of its kind (its method and GitHub's
-- path template under the repository, `github_act.kind`: 'PUT /contents/{path}') on one repository (its source) by one
-- agent go through without being held, until you remove it in Settings. Making one takes your 6-digit code (ADR 0061,
-- destination_log); removing one doesn't. Never versioned with the agent: restoring a version widens nothing.
CREATE TABLE github_allowance (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id   INTEGER NOT NULL REFERENCES agent (id) ON DELETE CASCADE,
    source_id  INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (agent_id, source_id, kind)
);

-- "Posts without asking" (an `act` grant's `direct`, ADR 0063 part 4) let plain comments through on the repositories you
-- ticked: an Allow always for "comment on an issue or a pull request" there, which you gave already, so no code: on each
-- repository it was ticked on (its grant reached it when you saved it), for every agent not deleted.
INSERT OR IGNORE INTO github_allowance (agent_id, source_id, kind, created_at)
SELECT a.id, d.value, 'POST /issues/{number}/comments', strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
FROM agent a, json_each(a.github_grants_json) g, json_each(g.value, '$.direct') d
WHERE a.deleted_at IS NULL AND json_extract(g.value, '$.level') = 'act'
  AND d.value IN (SELECT id FROM integration_source);

-- The grants keep no `direct` now (agents.github_grants leaves it out of an older version too).
UPDATE agent SET github_grants_json = (SELECT json_group_array(json(json_remove(g.value, '$.direct'))) FROM json_each(agent.github_grants_json) g)
WHERE EXISTS (SELECT 1 FROM json_each(agent.github_grants_json) g WHERE json_type(g.value, '$.direct') IS NOT NULL);

-- "What loam reads" goes: the token is the one control of what loam reads on GitHub, as of what it writes.
UPDATE integration SET config_json = json_remove(config_json, '$.reads') WHERE kind = 'github' AND json_type(config_json, '$.reads') IS NOT NULL;
