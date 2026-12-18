-- Agents only add to your notes in a base kept in loam (#92, ADR 0019's amendment): each note an agent writes, the blob
-- it was written over and the blob it made, so the ingest knows a note it dealt with stays dealt with after an agent's
-- addition (loam.ingest `_dealt`). `blob_before` is NULL for a create and for a git vault's write, both NULL for rows
-- from before this. Columns added, no table rebuilt: every id and sequence stays as it is.
ALTER TABLE note_log ADD COLUMN blob_before TEXT;
ALTER TABLE note_log ADD COLUMN blob TEXT;
