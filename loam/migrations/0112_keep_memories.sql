-- An agent's memory switch (4a′, ADR 0063): `keep_memories` is part of the definition (versioned, as
-- keep_transcripts is), on for every agent. Off, loam keeps no new memory or episode of it, and the memory job leaves
-- what of it waits in loam (loam.memory); it still recalls what it kept before.
ALTER TABLE agent ADD COLUMN keep_memories INTEGER NOT NULL DEFAULT 1 CHECK (keep_memories IN (0, 1));
