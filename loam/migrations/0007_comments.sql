-- Comments: Markdown notes on a goal by you or, from P4, by an agent's token. The goal id may be
-- an occurrence id (recurrence:{rootId}:{date}), so there is no foreign key; purge removes orphans.

CREATE TABLE comment (
    id          TEXT PRIMARY KEY,   -- ULID
    goal_id     TEXT NOT NULL,
    author      TEXT NOT NULL,      -- the principal: 'me', or a token's name
    body_md     TEXT NOT NULL,      -- untrusted when an agent wrote it: the SPA sanitises before rendering
    created_at  TEXT NOT NULL,
    edited_at   TEXT
);

CREATE INDEX comment_goal ON comment (goal_id, created_at);
