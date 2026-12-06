-- Reading (ADR 0012): an agent may read your Readwise library, never write to it. A scope of its own, off for
-- every agent until you tick it, on top of Read or Write as every agent has one; unlike contacts it doesn't need Read:
-- your library isn't loam's goals. An agent that has it is restricted all the same (agents.private_sources): newsletters
-- are mail.

ALTER TABLE agent ADD COLUMN can_reading INTEGER NOT NULL DEFAULT 0 CHECK (can_reading IN (0, 1));
