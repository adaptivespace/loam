-- Clearance (ADR 0066 part 1, loam.levels, loam.agents): each agent reads nothing above its clearance, part of
-- its versioned definition. A new agent starts `restricted` (the owner, 2026-12-01). An existing one gets the clearance
-- its access needs, so nothing it reads today is refused: the highest level among the scopes that read loam's own
-- sources (read: goals; contacts; reading: the library) and each account, vault and repository its grants reach,
-- `standard` when it reads none of them. Versions saved before carry no clearance: restoring one keeps the agent's.
ALTER TABLE agent ADD COLUMN clearance TEXT NOT NULL DEFAULT 'restricted' CHECK (clearance IN ('standard', 'restricted', 'private'));

CREATE TEMP TABLE needed (agent_id INTEGER NOT NULL, level TEXT NOT NULL);

-- Its scopes, at loam's own levels (the owner's row; what each started at without one).
INSERT INTO needed SELECT id, coalesce((SELECT goals_level FROM owner), 'restricted') FROM agent WHERE can_read = 1;
INSERT INTO needed SELECT id, coalesce((SELECT contacts_level FROM owner), 'private') FROM agent WHERE can_contacts = 1;
INSERT INTO needed SELECT id, coalesce((SELECT reading_level FROM owner), 'restricted') FROM agent WHERE can_reading = 1;

-- Its channel accounts: any grant reads; another agent's own account grants nothing (agents.grant_level).
INSERT INTO needed
    SELECT a.id, acct.level FROM agent a, json_each(a.grants_json) g
    JOIN account acct ON acct.integration_id = json_extract(g.value, '$.account_id')
    WHERE NOT (acct.type = 'agent' AND acct.agent_id IS NOT a.id);

-- Its vaults, as agents.vault_level_of reads one: none stored is private.
INSERT INTO needed
    SELECT a.id, coalesce(json_extract(v.config_json, '$.level'), 'private') FROM agent a, json_each(a.vault_grants_json) g
    JOIN integration v ON v.id = json_extract(g.value, '$.vault_id') AND v.kind = 'vault';

-- Its repositories, as github.level reads one: standard only when the last sync said public (a whole status, its fork
-- said), else the source's level; switched on, and named by the grant or every one when it names none.
INSERT INTO needed
    SELECT a.id, CASE WHEN json_extract(s.cursor, '$.visibility') = 'public' AND json_type(s.cursor, '$.fork') IN ('true', 'false')
                           AND json_extract(s.cursor, '$.gone') IS NOT 1
                      THEN 'standard' ELSE s.level END
    FROM agent a, json_each(a.github_grants_json) g
    JOIN integration i ON i.id = json_extract(g.value, '$.account_id') AND i.kind = 'github'
    JOIN integration_source s ON s.integration_id = i.id AND s.visible = 1
    WHERE json_extract(g.value, '$.repos') IS NULL OR s.id IN (SELECT value FROM json_each(json_extract(g.value, '$.repos')));

UPDATE agent SET clearance = coalesce(
    (SELECT CASE max(CASE level WHEN 'private' THEN 2 WHEN 'restricted' THEN 1 ELSE 0 END) WHEN 2 THEN 'private' WHEN 1 THEN 'restricted' ELSE 'standard' END
     FROM needed WHERE needed.agent_id = agent.id),
    'standard');

DROP TABLE needed;
