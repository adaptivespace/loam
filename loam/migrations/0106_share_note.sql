-- Sharing a note (ADR 0015 § Notes): a share link may name a vault's note, by its item (`item_type = 'note'`), as
-- it names a Reader article by its `doc:` item; `html` is then the note as the app rendered it, sanitised by the server.
-- The page shows the note as it was when the link was made, its title too: `title` keeps it. `image_paths_json` keeps
-- the vault's path of each image the link copied ({key: path}), so an image whose attachment is hidden from agents
-- since answers 404, as the note does. Both null for an article's link (its page reads the document's title), which is
-- how a note's link is told from one. The note's item going (deleted, renamed or moved, its vault removed) takes its
-- links with it, as `item_id`'s ON DELETE CASCADE already does for an article.
ALTER TABLE share_link ADD COLUMN title TEXT;
ALTER TABLE share_link ADD COLUMN image_paths_json TEXT;
