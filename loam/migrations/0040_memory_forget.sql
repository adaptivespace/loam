-- Agent memory, part 3 (ADR 0018): an agent's memories wait here to be deleted in Honcho. Deleting an agent
-- (dropping loam's records of them at once) or Delete all on its Memory tab adds 1; the memory job (loam.memory.work)
-- deletes its conclusions, retrying while Honcho is down, and sets 0 again only if nothing added 1 meanwhile: a remember
-- Honcho answered while the agent was being deleted adds 1 too, so its conclusion is found next time. Agents deleted
-- before this migration left their memories behind: theirs go now.
ALTER TABLE agent ADD COLUMN forget_memory INTEGER NOT NULL DEFAULT 0;
UPDATE agent SET forget_memory = 1 WHERE deleted_at IS NOT NULL;
