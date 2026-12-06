# 0008 — Contacts in Titan, starting empty, with the planner's tags

- **Context:** a simple CRM: a person with contact details, the context of the relationship and a history. A Markdown CRM exists in the knowledge base (the `personal-crm` skill), written by a CLI, n8n and an agent.
- **Facing:** contacts linked to the rest of Titan (tags now, goals later), editable in the UI, reachable by agents through one API with one permission model, without two stores drifting apart.
- **We decided for:** Titan as the store, starting empty: no import and no sync with the Markdown CRM, which keeps working as it is. Contacts carry the planner's own tags, from the same table, so `#work` means the same on a goal and a contact. A `contacts` scope of their own for agents, off until ticked, needing read.
- **And neglected:** importing the Markdown CRM (a one-off cutover that touches the skill, n8n and network-health at once, and Titan starts empty, importing nothing); syncing both ways (two writers, conflict rules, git credentials in the container); Titan only displaying the vault (no editing, no links); a separate tag list for contacts (the proposal; you asked for the same tags as tasks).
- **To achieve:** one place to keep people, with the planner's vocabulary, that agents may use only when you say so.
- **Accepting that:** the Markdown CRM and Titan hold different contacts until someone moves them; a tag's display spelling follows goals; the second step (review intervals, follow-up goals, logging email) is still to build.

Status: accepted; implemented.

**Amendment (2026-11-29): merging, and decisions in your Inbox.** Two contacts can be merged, by you only, with a field-by-field choice and a 30-day undo; the merged-away id stays an alias of the kept one, so old links and memories resolve, and a deleted contact's id stays as a tombstone, so neither is ever a contact's id again. An agent's ambiguous moment asks you by default, every overwrite or removal of a contact's fields by an agent waits for you while its additions apply, and an agent may suggest a merge; all of these wait in your Inbox, not on the Contacts page. ADR 0065 holds the decision.
