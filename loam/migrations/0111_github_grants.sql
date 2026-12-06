-- An agent's GitHub grants (ADR 0063): a list in its versioned definition, as vault grants are:
-- [{account_id, level, repos}], `account_id` a github integration's id, `level` read (act is part 4's), `repos` some of
-- its repositories' source ids, or null for every one switched on.
ALTER TABLE agent ADD COLUMN github_grants_json TEXT NOT NULL DEFAULT '[]';
