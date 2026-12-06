-- The pre-loaded memory pack, a pilot, goes (ADR 0064, rejected 2026-11-30 after its use eval). Nothing in loam
-- reads or writes migration 118's switch (`agent.preload_memory`) and record (`run_context`), or migration 124's mark on
-- the eval's copies (`agent.eval_copy`), any more: they stay for one release, unused, so `scripts/rollback.sh` to the
-- pilot's release (which reads them at every run's start) stays a one-command undo. A later migration drops them, with
-- the agent versions' `preload_memory`, planned for the cut-over's identifier rename.
--
-- Every pack's text (`body`, with its `sha256`) is cleared now: it's a copy of memory, and nothing clears it when a
-- memory is deleted any more. The pilot's release reads a cleared body as one that's gone. The remaining gap: a body
-- written while the database is rolled back to the pilot's release stays until the later DROP TABLE.
-- The switch is off for every agent, so a rollback for another reason doesn't start the dropped pilot again.
--
-- The eval deleted its copies as it ended. One still live would stop being the read-only copy USER.md trusted it to be,
-- as nothing checks its mark now, so the migration stops here (a named CHECK): delete it on Settings → Agents, then
-- deploy again.
CREATE TEMP TABLE eval_copy_left (n INTEGER NOT NULL
    CONSTRAINT "a copy the memory use eval made is still there (an agent named eval-…): delete it on Settings → Agents first" CHECK (n = 0));
INSERT INTO eval_copy_left (n) SELECT count(*) FROM agent WHERE eval_copy = 1 AND deleted_at IS NULL;
DROP TABLE eval_copy_left;

UPDATE run_context SET body = NULL, sha256 = NULL WHERE body IS NOT NULL;
UPDATE agent SET preload_memory = 0 WHERE preload_memory != 0;
