# 0001 — Stack

- **Context:** a daily-use planner UI plus an API for agents, in one container.
- **Facing:** a snappy, keyboard-first, drag-heavy UX, and maintainability by one person.
- **We decided for:** a Python/FastAPI/SQLite backend serving a Svelte 5 SPA built at image-build time.
- **And neglected:** HTMX/server-rendered pages; React + TanStack Query; a Node backend.
- **To achieve:** optimistic client state and rich drag/keyboard handling, with backend libraries that are strong for iCalendar/CalDAV.
- **Accepting that:** there are two languages, with a node build stage and a small duplicated period module (guarded by shared test vectors in `tests/periods_vectors.json`).
