# 0073 — A note's Reader sources outside the ingest

- **Context:** a note's colophon leads back to the article it was filed from only when loam has a record of the link (#118). Add to knowledge leaves one: the run reports the queued article to `finish_ingest`, and the ledger keeps it. An agent that reads the Reader by other means (`get_document`, `list_highlights`, `briefing_inputs`, the desk, a Reader item added to a chat) and files from it leaves none: its write takes no source, and `finish_ingest` refuses a document the run didn't take from the queue (#119).
- **Facing:** every note filed from a Reader document leads back to it, without the page guessing from the note's text.
- **We decided for:**
  - **The write names the document.** `write_note`, `edit_note` and `append_note` (`PUT` and `PATCH` on a note, not a rename) take `from_reading`: at most 10 `{document_id, highlights}`, the id the agent was given with its input. It's checked before anything is written (`reading` scope, `403 scope`; the document in the library and each highlight its own, `422`), and recorded in a table of its own, `note_reading`, in the database write that stores the commit, only when the write committed. Any agent that reads the Reader and writes the vault may use it. Books are documents too: this is only a link.
  - **Agents are told to.** The three tools' descriptions and `get_document`'s say to name it whenever what they write comes from a Reader document; the shipped `curate-knowledge` skill says the same for new installs.
  - **`sources()` merges both,** one entry per document, by its latest record; the answer's shape doesn't change.
  - **A one-time backfill, reviewed by you:** `scripts/link-reading-sources.sh` lists the notes whose citation (frontmatter `sources`, the items of `### Source`) is a document's title, or starts with it at a boundary, the longest title winning, the ambiguous apart and never recorded; it asks once and records only what you approve, refusing if anything changed since the list (a fingerprint of the list as numbered).
- **And neglected:**
  - **Ledger rows** (`ingest`): a row needs a job, a run and a version, and is the job's cursor and its report. Every reader of it (Add to knowledge's `done`, the Reader's "Added to knowledge", the briefing's count, the changelog, Needs you) would need fake values, and a backfill dated today would inflate that day's briefing.
  - **Inferring the link from what a run read:** a run reads many documents and files few; reading isn't filing.
  - **Reader ids in the Markdown:** the vault is the owner's and Obsidian's, and an id there is noise that agents and people would edit.
  - **Matching titles at display time:** a guess on every page view, wrong once a title changes, and never reviewed.
- **To achieve:** one record per (note, article), made server-side where the note is written, that no reader of the ledger sees.
- **Accepting that:** a write that names no document makes no record (the server can't tell an article's words from the agent's own); a renamed or moved note loses its records, as it does with the ledger; and the backfill finds only what a note cites by the document's exact title.
