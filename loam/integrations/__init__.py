"""The integration module (ADR 0003): a generic core and thin adapters.

core      the contract every kind implements, the HTTP client, the one permission gate, the KINDS registry
store     the generic tables: integrations, sources, items, links, the sync log, health and backoff
engine    one run: resolve secrets, pull each source in its own transaction, log, update health; writes
scheduler the background task: due runs under a semaphore with timeouts and per-integration locks
api       the owner routes (/ui/api/integrations) and the shared /events route
ics       the first kind: an ICS subscription (Outlook's published calendar)
push      a kind's way in when loam can't pull it (ADR 0034 §4): push tokens and POST /api/v1/integrations/{id}/push
highlighted the document-with-highlights shape (ADR 0034 §3): books and their highlights, into the library
"""

from loam.integrations import core as core  # first, so the registry at the bottom of core loads every kind
