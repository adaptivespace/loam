# 0002 — Recurrence ids

- **Context:** recurring goals read by agents that may store goal ids.
- **Facing:** ids must never change.
- **We decided for:** occurrence id = `recurrence:{rootId}:{originalDate}`, with exceptions keyed by root and "this and following" creating segments that share the root.
- **And neglected:** pre-generated rows; new series ids on split; versioned rule rows.
- **To achieve:** stable ids with no data migration on split.
- **Accepting that:** occurrence lookup goes through root resolution, and moving an occurrence across horizons detaches it. A rule change (frequency, or re-anchoring by moving an occurrence "this and following") regenerates dates from that occurrence onward, so ids of the old rule's later dates cease to exist; non-rule edits (title, notes, time, end date) never remove an id.
- **Implementation notes (P2):** each segment stores `recur_anchor`, the date its rule counts from, so a split after a clamped date keeps the rule's day (monthly on the 31st → Feb 28 → Mar 31). Segments own disjoint, consecutive date ranges: a "following" edit ends earlier segments before the new one and supersedes later ones.
- **Addendum (weekdays):** the one rule whose first date can come after the day it's set on. A segment always starts on its first occurrence, so a weekdays series or segment begun on a Saturday or Sunday starts the next Monday, and the id you get back is Monday's. A weekend date never has an id; ids stay `recurrence:{rootId}:{date}`.
- **Addendum (weekly on chosen days):** a day goal's `weekly` rule may name its days of the week (`recur_days`, "mon,wed,fri", a column of its own, so `recur_freq`'s CHECK and the table stay as they are). Weekdays is the same rule on Monday to Friday, and one code path counts both (`recurrence.week`, `step`). Like weekdays, its first date can come after the day it's set on: from another day the series or segment starts on the next of its days. A change of days is a rule change: from that occurrence on, as a change of frequency is. Ids stay `recurrence:{rootId}:{date}`. We neglected a new frequency (a CHECK widened, the table rebuilt, as an earlier issue did), skipping occurrences by exception (a series without end can't have them all) and a series per day (one task would be seven). The planner shows the days and keeps them when only the end changes; it sets none (YAGNI: Settings → Daily briefing does).

Status: accepted; implemented in P2.
