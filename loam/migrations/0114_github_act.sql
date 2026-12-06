-- Agents act on GitHub through the gateway's policy (4c, ADR 0063, loam.github_act): one Approvals list, one
-- audit, for messages and GitHub actions alike.
--
-- A held GitHub action is an outbox row whose `account_id` is the github integration's, `recipients_json` its target as
-- named when it was held (["octo-owner/site#12"]), `body` its text and `content_hash` the sha256 of the canonical action
-- (loam.github_act.content_hash). `action_json` is the rest: its kind, the repository's source id and GitHub's id for it,
-- the number; null for a message. `restricted` and `isolated_on` are the run's as it wrote it (agent_run.restricted, and
-- the source id it was still isolated on, agent_run.isolated_on), which Post checks again: nothing read later can have
-- reached the text. 0 and null for a message, and for every row before this one.
ALTER TABLE outbox ADD COLUMN action_json TEXT;
ALTER TABLE outbox ADD COLUMN restricted INTEGER NOT NULL DEFAULT 0 CHECK (restricted IN (0, 1));
ALTER TABLE outbox ADD COLUMN isolated_on INTEGER;

-- The audit of a GitHub action: `result` the URL GitHub gave what was posted, `repo_id` GitHub's id of the repository
-- (it outlives the source, as the audit does), `kind` what it was (comment; 4d and 4e add the rest). Null for a message.
ALTER TABLE gateway_log ADD COLUMN result TEXT;
ALTER TABLE gateway_log ADD COLUMN repo_id TEXT;
ALTER TABLE gateway_log ADD COLUMN kind TEXT;

-- Approvals asks, per held GitHub action, whether any of its tries had no sure answer (loam.github_act.draft_json):
-- by its outbox row, never a year of the log.
CREATE INDEX gateway_log_outbox ON gateway_log (outbox_id) WHERE outbox_id IS NOT NULL;
