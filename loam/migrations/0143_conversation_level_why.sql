-- Why a conversation is at its level, in words (ADR 0066, loam.chat): the first thing that put it at its level, as
-- agent_run.level_why is a run's. A run handed the chat says it (the chat it answers, private since a reply read your
-- contacts), and so does a 403 level refusal of that run's write. Conversations from before it have none (NULL): their
-- runs say "the chat it answers", as before.
ALTER TABLE conversation ADD COLUMN level_why TEXT;
