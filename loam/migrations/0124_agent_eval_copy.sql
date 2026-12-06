-- The memory use eval's copies (ADR 0064 section 6, loam.use_eval): 1 on an agent use_eval made for the eval, set
-- only there, as it makes one; never by the agent API or the UI (it's not one of agents.VERSIONED), nor in a version.
-- Such an agent reads USER.md and its suggestions but never changes it nor suggests a change (loam.user_md: 403
-- eval_copy), so the eval can't change the profile both of its copies read. The pilot's: a DROP deletes it with the eval.
ALTER TABLE agent ADD COLUMN eval_copy INTEGER NOT NULL DEFAULT 0 CHECK (eval_copy IN (0, 1));
