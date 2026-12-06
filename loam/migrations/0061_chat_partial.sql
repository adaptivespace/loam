-- Streaming and Stop (ADR 0020's amendment): what a turn's agent has written so far, while its run goes on.
-- The runner sends it with POST /runs/{id}/progress (loam.chat.progress) about once a second, the whole text each time.
-- A reply that's done clears it, since the reply replaces it. A failed turn keeps it, so a stopped or broken one still
-- shows what it had written. It's a column of its own, not `text`, so the search index (migration 59, which follows
-- `text`) never sees a half-written reply, and a partial is never read as a reply in a later run's prompt.
ALTER TABLE chat_message ADD COLUMN partial TEXT;
