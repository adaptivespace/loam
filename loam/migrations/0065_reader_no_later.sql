-- The Reader has no Later or Shortlist any more: a document is in the Inbox, in Archive, or deleted. Every
-- document in either moves to the Inbox. Only its location changes: its id, text, highlights, notes, share links and
-- opened mark stay. A Readwise sync keeps it there (loam.integrations.readwise._document). None to move: nothing.
UPDATE item SET data_json = json_set(data_json, '$.location', 'new')
WHERE item_type = 'reading' AND remote_key >= 'doc:' AND remote_key < 'doc;'
  AND json_extract(data_json, '$.location') IN ('later', 'shortlist');
