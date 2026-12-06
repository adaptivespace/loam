-- Where the interview's chat shows what loam adds to the agent's messages, by the agent message (chat_message.id)
-- whose turn wrote it with desk_draft: `examples_message_id`, the turn that last set the examples, which show under it,
-- not at the end of the conversation; `step_message_id`, the turn that last set the step, which at `confirm` shows
-- loam's own "Add to the Desk" (or "Save changes") under it. NULL on a draft from before this, or with no such turn
-- yet: the chat then uses its last finished agent message. No foreign key: a message is the chat's, and a draft that
-- names one that's gone falls back the same way.
ALTER TABLE desk_draft ADD COLUMN examples_message_id TEXT;
ALTER TABLE desk_draft ADD COLUMN step_message_id TEXT;
