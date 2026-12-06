-- Calendar writes: a token may write calendar events only with its own `calendar` scope, and one
-- writable calendar is where time-blocks go.

ALTER TABLE api_client ADD COLUMN can_calendar INTEGER NOT NULL DEFAULT 0 CHECK (can_calendar IN (0, 1) AND (can_calendar = 0 OR can_write = 1));
ALTER TABLE integration_source ADD COLUMN time_block INTEGER NOT NULL DEFAULT 0 CHECK (time_block IN (0, 1));
CREATE UNIQUE INDEX integration_source_one_time_block ON integration_source (time_block) WHERE time_block = 1;
