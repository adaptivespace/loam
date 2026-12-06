-- Archive a chat (ADR 0020's amendment): when you put it away, null while it's in the list. Archived, it's kept
-- whole and found by search; your message in it (or Retry) brings it back. Nothing an agent reads looks at it.
ALTER TABLE conversation ADD COLUMN archived_at TEXT;
