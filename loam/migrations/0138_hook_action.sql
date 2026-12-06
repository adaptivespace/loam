-- A hook's action (ADR 0034's amendment): what a call to it does, in its config as `action`. Every hook made
-- before it adds to your Inbox, the only action there was, so each is set to that: a hook's stored config says what it
-- does, as one made from now on does (store._check_config stores the whole config). Nothing else changes.
UPDATE integration SET config_json = json_set(config_json, '$.action', 'inbox')
WHERE kind = 'webhook' AND json_extract(config_json, '$.action') IS NULL;
