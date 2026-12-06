-- A refusal of an agent's GitHub action decided on GitHub's answer, after loam asked it (ADR 0063, loam.github_act):
-- 1. It cost GitHub requests (the token's login, the repository, a label each, a pull request and up to 30 pages of its
-- files), so it counts toward the account's hourly limit (github_act.ACCOUNT_PER_HOUR), as a failed write does, and a
-- loop on one stops there. 0 for everything else: a refusal decided before GitHub is asked stays free, and so does every
-- row before this one, a message's included.
ALTER TABLE gateway_log ADD COLUMN asked_github INTEGER NOT NULL DEFAULT 0 CHECK (asked_github IN (0, 1));
