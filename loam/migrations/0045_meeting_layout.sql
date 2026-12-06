-- Meetings' files without marker lines (ADR 0021; your request, 2026-10-27): loam's region now runs from the end
-- of the frontmatter to the first line that is exactly `## Transcript`. `layout` 1: a file still between the lines
-- `%% granola:start %%` and `%% granola:end %%`, converted once by the next job (loam.meetings); 2: without them. A
-- row with no file loam may touch is 2 at once (a refused one is filed in the new layout).
ALTER TABLE meeting_file ADD COLUMN layout INTEGER NOT NULL DEFAULT 2 CHECK (layout IN (1, 2));
UPDATE meeting_file SET layout = 1 WHERE state IN ('written', 'edited');
