-- A weekly rule on chosen days of the week (ADR 0002's addendum): "mon,wed,fri", Monday first, each once; NULL for
-- every other rule, and for weekly on its anchor's day as before. A column of its own, so recur_freq's CHECK stays as
-- it is and no table is rebuilt; loam.recurrence checks it (only `weekly`, only a day goal) before anything is written.
ALTER TABLE goal ADD COLUMN recur_days TEXT;
