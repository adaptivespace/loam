-- loam's duplicate check over every contact, once (ADR 0065 §4): when it ran (contact_merge.backfill, at
-- start), NULL until then. After it, each write that changes a contact's name, email or company checks that contact.
ALTER TABLE instance ADD COLUMN contacts_checked_at TEXT;
