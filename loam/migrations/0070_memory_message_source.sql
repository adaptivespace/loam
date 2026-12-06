-- Memory, Phase 3 (decided 2026-11-06): a restricted agent finds your words only from sources it could open
-- itself, by search's rule: a goal's comment while the goal is in its reach, a channel message while a grant lets it
-- read the resource the message arrived in. A comment's goal is on its row already; a message's resource is kept here,
-- since the item it arrived as goes after 30 days (the gateway's purge) and the session's name is a hash. Rows kept
-- before this get theirs from the item while it's still there; without one, those words are never handed over.
ALTER TABLE memory_message ADD COLUMN source_id INTEGER;  -- message: the channel resource (integration_source) it arrived in
UPDATE memory_message SET source_id = (SELECT source_id FROM item WHERE item.id = memory_message.message_id)
    WHERE source = 'message' AND message_id IS NOT NULL;
