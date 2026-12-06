-- Attachments: files on goals, handed to agents with their tasks (ADR 0005). The file is
-- <data>/attachments/<id> (/data in the container), never changed after upload: only added or removed. This row is
-- what loam knows about it. goal_id is the goal as the API addresses it, a goal or an occurrence id, like
-- comment.goal_id, so there is no foreign key: purge removes the rows of purged goals, and their files.
CREATE TABLE attachment (
    id           TEXT PRIMARY KEY,                    -- ULID, also the file's name on disk; never reused (docs/DESIGN.md)
    goal_id      TEXT NOT NULL,
    name         TEXT NOT NULL,                       -- as uploaded, without path separators or control characters
    media_type   TEXT NOT NULL,                       -- as uploaded; downloads are always application/octet-stream
    size         INTEGER NOT NULL CHECK (size >= 0),  -- bytes
    sha256       TEXT NOT NULL,                       -- hex, of the file's bytes
    uploader_id  INTEGER NOT NULL,                    -- a principal id (docs/DESIGN.md): 0 you, > 0 an agent
    created_at   TEXT NOT NULL
);
CREATE INDEX attachment_goal ON attachment (goal_id, created_at);
