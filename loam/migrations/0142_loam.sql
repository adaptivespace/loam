-- loam was called titan (ADR 0068). What the database keeps under the old name takes the new one,
-- and the memory pack pilot's leftovers go, as migration 125 planned (ADR 0064).
--
-- loam's own mark of an article you opened while the library couldn't be written (loam.reading.post_opened).
UPDATE item SET data_json = json_remove(json_set(data_json, '$.opened_in_loam', json_extract(data_json, '$.opened_in_titan')),
                                        '$.opened_in_titan')
 WHERE json_type(data_json, '$.opened_in_titan') IS NOT NULL;

-- The runner's two marks in a transcript it keeps (30 days, loam.runs.TRANSCRIPT_KEEP): a line left out, and where it
-- cut. Each is a line of JSON.stringify's, so the key with its unescaped quotes is never inside a string of the agent's.
UPDATE run_transcript SET content = replace(replace(content, '"titan_omitted":', '"loam_omitted":'), '{"type":"titan_cut",', '{"type":"loam_cut",')
 WHERE instr(content, '"titan_omitted":') > 0 OR instr(content, '{"type":"titan_cut",') > 0;

-- The runner check's skill (loam.cli.CHECK_SKILL), reserved by its name (loam.skills.RESERVED): the one an earlier check
-- imported takes the new name, its versions and the agents that have it as they were; the next check adds a version.
UPDATE skill SET name = 'loam-check'
 WHERE name = 'titan-check' AND NOT EXISTS (SELECT 1 FROM skill WHERE name = 'loam-check');

-- The pilot's record (migration 118), its switch (118) and the use eval's mark (124): unused since 125, which kept them
-- for one release so a rollback to the pilot's release stayed a one-command undo. Each column's only constraint is its
-- own CHECK, so they drop without a rebuild. The agent versions saved while the pilot ran lose its switch too.
DROP TABLE run_context;
ALTER TABLE agent DROP COLUMN preload_memory;
ALTER TABLE agent DROP COLUMN eval_copy;
UPDATE agent_version SET snapshot_json = json_remove(snapshot_json, '$.preload_memory')
 WHERE json_type(snapshot_json, '$.preload_memory') IS NOT NULL;
