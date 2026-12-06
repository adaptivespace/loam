-- Your main address on a channel: one of your own (`recipient` rows with agent_id 0), marked in Settings → Channels. What
-- loam sends you itself (the daily briefing) goes there only; with none marked, to all your addresses on the channel.
-- Your other addresses stay yours: an agent that reads private data may still send to any of them, and mail from them
-- is still from you. At most one a channel; an agent's allowlist entry is never main.
ALTER TABLE recipient ADD COLUMN main INTEGER NOT NULL DEFAULT 0 CHECK (main IN (0, 1) AND (main = 0 OR agent_id = 0));
CREATE UNIQUE INDEX recipient_main ON recipient (channel) WHERE agent_id = 0 AND main = 1;
