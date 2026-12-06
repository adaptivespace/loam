-- The maximum cost per run, in US dollars at API prices: what the runtime estimates a run would cost,
-- which on a subscription is a measure, not a charge. 0 is no limit. Claude Code stops a run once its estimate reaches
-- it (--max-budget-usd); OpenCode has no such limit and prices a ChatGPT-subscription run at 0, so it isn't enforced
-- there. Versioned with the rest of the definition; versions saved before keep today's limit when restored.
ALTER TABLE agent ADD COLUMN max_cost_usd REAL NOT NULL DEFAULT 0 CHECK (max_cost_usd >= 0 AND max_cost_usd <= 1000);
