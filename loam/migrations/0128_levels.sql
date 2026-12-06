-- Information levels (ADR 0066 part 1, loam.levels): every source has one of `standard`, `restricted` and
-- `private`, in place of `private` and `normal`. What was `private` only said "reading this restricts an agent", not who
-- else reads it, so it becomes `restricted`; you raise what only you read to `private`, with a fresh code. Nothing
-- widens: `private` and `restricted` both restrict an agent under today's rule, as `private` did.

-- A vault: config.sensitivity → config.level. One with no sensitivity was private by default.
UPDATE integration
SET config_json = json_set(json_remove(coalesce(config_json, '{}'), '$.sensitivity'), '$.level',
                           CASE json_extract(config_json, '$.sensitivity') WHEN 'normal' THEN 'standard' ELSE 'restricted' END)
WHERE kind = 'vault';

-- A gateway account: sensitivity → level, rebuilt for its CHECK, in the same column order.
CREATE TABLE account_new (
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    type            TEXT NOT NULL CHECK (type IN ('yours', 'agent', 'shared')),
    level           TEXT NOT NULL CHECK (level IN ('standard', 'restricted', 'private')),  -- above standard: reading it restricts the agent
    agent_id        INTEGER REFERENCES agent (id),                                -- type agent: the one agent it belongs to
    ceiling         TEXT NOT NULL CHECK (ceiling IN ('read', 'draft', 'send')),   -- the most any grant on it can do
    CHECK ((type = 'agent') = (agent_id IS NOT NULL)),
    CHECK (type <> 'yours' OR ceiling = 'read'),        -- nothing is ever sent from your own accounts
    CHECK (type <> 'agent' OR ceiling = 'send'),
    PRIMARY KEY (integration_id)
) WITHOUT ROWID;
INSERT INTO account_new (integration_id, type, level, agent_id, ceiling)
    SELECT integration_id, type, CASE sensitivity WHEN 'normal' THEN 'standard' ELSE 'restricted' END, agent_id, ceiling FROM account;
DROP TABLE account;
ALTER TABLE account_new RENAME TO account;

-- A source's own level: a calendar's, and a private GitHub repository's (`restricted` or `private`; a public one is
-- `standard` by GitHub's word, whatever is stored). Other kinds' sources keep the default and never read it.
ALTER TABLE integration_source ADD COLUMN level TEXT NOT NULL DEFAULT 'restricted' CHECK (level IN ('standard', 'restricted', 'private'));
-- A repository's Only me (`owner_only`) was its `own` class: existing private repositories start `restricted`,
-- so it's cleared. A calendar's `owner_only` ("only you write to it") is another thing, and stays.
UPDATE integration_source SET owner_only = 0
WHERE owner_only = 1 AND integration_id IN (SELECT id FROM integration WHERE kind = 'github');

-- Loam's own sources, on the owner's row: goals and the reading library `restricted`, contacts `private`, and your
-- profile read at `restricted` but kept at `private` (the owner, 2026-12-01).
ALTER TABLE owner ADD COLUMN goals_level TEXT NOT NULL DEFAULT 'restricted' CHECK (goals_level IN ('standard', 'restricted', 'private'));
ALTER TABLE owner ADD COLUMN contacts_level TEXT NOT NULL DEFAULT 'private' CHECK (contacts_level IN ('standard', 'restricted', 'private'));
ALTER TABLE owner ADD COLUMN reading_level TEXT NOT NULL DEFAULT 'restricted' CHECK (reading_level IN ('standard', 'restricted', 'private'));
ALTER TABLE owner ADD COLUMN profile_read_level TEXT NOT NULL DEFAULT 'restricted'
    CHECK (profile_read_level IN ('standard', 'restricted', 'private'));
ALTER TABLE owner ADD COLUMN profile_write_level TEXT NOT NULL DEFAULT 'private'
    CHECK (profile_write_level IN ('standard', 'restricted', 'private'));
