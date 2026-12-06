-- The walkthrough after the account: About you, then Done with a first goal. One row per step the
-- owner finished or skipped, by its name (loam.instance.STEPS); a step without one is still to do. The web opens the
-- walkthrough at the first such step after any login, on any device, and no more once every step has a row. The
-- Settings checklist ("Finish setting up loam") reads the same rows: a skipped step is one that's left.
CREATE TABLE walkthrough_step (
    step        TEXT PRIMARY KEY,                                  -- its name, e.g. about_you
    state       TEXT NOT NULL CHECK (state IN ('done', 'skipped')),
    updated_at  TEXT NOT NULL                                      -- ISO-8601 UTC, ms
);

-- An instance set up before this never saw the walkthrough, and doesn't now: its steps count as done, so the
-- checklist doesn't list them either (the owner's decision, 2026-11-26).
INSERT INTO walkthrough_step (step, state, updated_at)
SELECT step, 'done', strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
FROM (SELECT 'about_you' AS step UNION ALL SELECT 'first_goal')
WHERE EXISTS (SELECT 1 FROM owner);
