# 0003 — Integration contract

- **Context:** calendars now, email and Mattermost later.
- **Facing:** reliability, isolation and least privilege.
- **We decided for:** a generic core (registry, single permission gate, scheduler with timeouts and backoff, generic `item` store, sync log) plus thin adapters (snapshot or delta) with synchronous ETag-checked writes where the remote wins.
- **And neglected:** per-kind tables and engines; an outbox/queue; a plugin loader; out-of-process workers.
- **To achieve:** new kinds need no core changes, and one failing integration can't affect others.
- **Accepting that:** isolation is in-process (timeouts and catch-alls, not sandboxing), and writes need the remote to be reachable.

Status: accepted; the core, the permission gate, the scheduler and the read side (ICS) are implemented in P5; CalDAV and writes follow in P6. ADR 0014 reverses "no outbox" for Readwise highlights only. ADR 0034 amends it: a declared kind, push and import beside pull, shared shapes; the plugin loader stays neglected.

**Amendment (2026-11-11):** ADR 0014's outbox is gone with Readwise; no kind has an outbox now.
