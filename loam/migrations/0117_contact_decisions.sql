-- Contact decisions in your Inbox (ADR 0065): `contact_review` holds every kind of contact decision, not only the
-- moments an agent left to you. `match` is the moment that could be more than one contact (every row so far); `change`,
-- an agent's field change held for you; `merge`, two contacts suggested as one person. Each kind keeps its own columns
-- and leaves the others null (the CHECK). SQLite can't change a CHECK, so the table is rebuilt, keeping its ids and
-- its sequence (docs/DESIGN.md), as migration 68 rebuilt memory_log. `contact_id` keeps its meaning: where a match's
-- moment landed (for a merge, the contact kept); a change's and a merge's contact is `subject_id`.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'contact_review'), 0) AS seq;
CREATE TABLE contact_review_new (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    kind             TEXT NOT NULL DEFAULT 'match' CHECK (kind IN ('match', 'change', 'merge')),
    author_id        INTEGER,                    -- the agent that asked; NULL: loam's own duplicate check (a merge only)
    run_id           INTEGER,                    -- the run it asked in, when it was one (audit)
    created_at       TEXT NOT NULL,
    moment_json      TEXT,                       -- match: the call as the agent made it: name, email, company, text, day, tag, source
    candidates_json  TEXT,                       -- match: the contact ids it could be
    subject_id       TEXT,                       -- change: the contact; merge: the first of the pair, in id order
    other_id         TEXT,                       -- merge: the second of the pair
    changes_json     TEXT,                       -- change: {field: [before, after]}
    rule             TEXT CHECK (rule IN ('email', 'name')),  -- merge by loam's check: why
    reason           TEXT,                       -- merge by an agent: why, in its words
    outcome          TEXT CHECK (outcome IN ('added', 'created', 'ignored', 'applied', 'dismissed', 'merged', 'stale')),  -- NULL while it waits
    contact_id       TEXT,                       -- match: the contact its moment landed on; merge: the contact kept (no reference: it may go later)
    note             TEXT,                       -- yours, when you ignored or dismissed it with one
    settled_at       TEXT,
    CHECK ((outcome IS NULL) = (settled_at IS NULL)),
    CHECK (note IS NULL OR outcome IN ('ignored', 'dismissed')),
    CHECK (CASE kind
        WHEN 'match' THEN author_id IS NOT NULL AND moment_json IS NOT NULL AND candidates_json IS NOT NULL AND subject_id IS NULL
            AND other_id IS NULL AND changes_json IS NULL AND rule IS NULL AND reason IS NULL
            AND coalesce(outcome, 'added') IN ('added', 'created', 'ignored')
        WHEN 'change' THEN author_id IS NOT NULL AND subject_id IS NOT NULL AND changes_json IS NOT NULL AND moment_json IS NULL
            AND candidates_json IS NULL AND other_id IS NULL AND rule IS NULL AND reason IS NULL AND contact_id IS NULL
            AND coalesce(outcome, 'applied') IN ('applied', 'dismissed', 'stale')
        ELSE subject_id IS NOT NULL AND other_id IS NOT NULL AND subject_id < other_id AND moment_json IS NULL AND candidates_json IS NULL
            AND changes_json IS NULL AND ((author_id IS NULL AND rule IS NOT NULL AND reason IS NULL) OR (author_id IS NOT NULL AND rule IS NULL AND reason IS NOT NULL))
            AND coalesce(outcome, 'merged') IN ('merged', 'dismissed', 'stale')
    END)
);
INSERT INTO contact_review_new (id, kind, author_id, created_at, moment_json, candidates_json, outcome, contact_id, settled_at)
    SELECT id, 'match', author_id, created_at, moment_json, candidates_json, outcome, contact_id, settled_at FROM contact_review;
DROP TABLE contact_review;
ALTER TABLE contact_review_new RENAME TO contact_review;
CREATE INDEX contact_review_open ON contact_review (author_id) WHERE outcome IS NULL;
-- One open suggestion per pair, whoever made it.
CREATE UNIQUE INDEX contact_review_pair ON contact_review (subject_id, other_id) WHERE kind = 'merge' AND outcome IS NULL;
DELETE FROM sqlite_sequence WHERE name IN ('contact_review', 'contact_review_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'contact_review', max(seq, coalesce((SELECT max(id) FROM contact_review), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM contact_review), 0)) > 0;
DROP TABLE seed;
