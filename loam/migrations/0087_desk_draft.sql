-- A beat in the making (ADR 0040): the interview with your chief of staff is a chat conversation, and its brief
-- fills in here as the agent learns it (the MCP tool desk_draft), beside the chat on the Desk. `beat_id`: the beat it
-- made once you added it to the Desk (or, talking a beat over, the beat it changes). Its sources are the agent's:
-- no owner route returns them. Done (`done_at`) when the beat is made or the draft discarded.
CREATE TABLE desk_draft (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL UNIQUE,
    beat_id INTEGER REFERENCES desk_beat (id),
    step TEXT NOT NULL DEFAULT 'intent',
    code TEXT,
    name TEXT,
    brief_json TEXT NOT NULL DEFAULT '{}',
    sources_json TEXT NOT NULL DEFAULT '{}',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    examples_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    done_at TEXT
);

-- Up to 4 replies the agent suggests for its question (desk_draft), on its message: tapping one sends it as yours.
ALTER TABLE chat_message ADD COLUMN replies_json TEXT;
