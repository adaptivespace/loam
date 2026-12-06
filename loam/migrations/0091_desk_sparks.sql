-- Beats are called sparks (the owner's naming: sparks turn into a fire); the Desk is unchanged (ADR 0040). Renames
-- only, every row and id kept: SQLite (3.26 on) rewrites the foreign keys that name a renamed table or column, the
-- indexes' columns and AUTOINCREMENT's sqlite_sequence row with it, so the next id stays above every one handed out.
-- An index can't be renamed: the three named for beats are made again under their new names, on the same columns.
ALTER TABLE desk_beat RENAME TO desk_spark;
ALTER TABLE desk_code RENAME COLUMN beat_id TO spark_id;
ALTER TABLE desk_edition RENAME COLUMN beat_id TO spark_id;
ALTER TABLE desk_event RENAME COLUMN beat_id TO spark_id;
ALTER TABLE desk_draft RENAME COLUMN beat_id TO spark_id;
ALTER TABLE desk_fetch RENAME COLUMN beat_id TO spark_id;
ALTER TABLE conversation RENAME COLUMN desk_beat_id TO desk_spark_id;

DROP INDEX desk_event_beat;
CREATE INDEX desk_event_spark ON desk_event (spark_id, kind, id);
DROP INDEX desk_fetch_beat_day;
CREATE INDEX desk_fetch_spark_day ON desk_fetch (spark_id, day);
DROP INDEX conversation_desk_beat;
CREATE INDEX conversation_desk_spark ON conversation (desk_spark_id) WHERE desk_spark_id IS NOT NULL;
