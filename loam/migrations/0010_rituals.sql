-- Rituals and auto-done. A goal planned again is a fresh row pointing at the one it was copied
-- from; following copied_from gives the chain and the history. done_auto says a goal was marked done because
-- its last open child was ticked, so it can reopen on its own when a child reopens (one done by hand never does).

ALTER TABLE goal ADD COLUMN copied_from TEXT;
ALTER TABLE goal ADD COLUMN done_auto INTEGER NOT NULL DEFAULT 0 CHECK (done_auto IN (0, 1));

CREATE INDEX goal_copied_from ON goal (copied_from) WHERE copied_from IS NOT NULL;
