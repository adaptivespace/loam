-- What an agent runs on (ADR 0071, #74): `provider`, a kind from loam.providers' registry that holds an API key
-- (`anthropic`), or '' for its runtime's subscription (Claude's token, the ChatGPT login), which is what every agent
-- ran on before, so none changes. Versioned with the rest of the definition; a version saved before it ran on the
-- subscription. No CHECK: widening one cost 0104 a rebuild of the whole table, so loam.agents checks it against the
-- registry instead.
ALTER TABLE agent ADD COLUMN provider TEXT NOT NULL DEFAULT '';
