-- What is fixed once per instance: one row, written at the first start after this (loam.instance.settle), never
-- changed after. `uid_domain`: the UIDs of the events loam creates end in @uid_domain, and agents may change only those.
-- An existing database keeps the domain its events already use, so none is orphaned; a new one takes LOAM_PUBLIC_URL's
-- host, or loam.local.
CREATE TABLE instance (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    uid_domain  TEXT NOT NULL CHECK (uid_domain <> '')
);
