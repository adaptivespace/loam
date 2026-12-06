# 0040 — The Desk: a front page per beat, judged by an agent you pick, checked and kept by Titan

Since 2026-11-13, beats are called sparks (the owner's naming); the decision is unchanged.

- **Context:** the Desk, a new section under Read: standing **beats** (a code like `BRD`, a name, a brief in plain sentences), each with a front page on its own cadence (a lead, a second story, a rail, optional undercurrents, and what was left out and why), set up by talking to your chief of staff (ADR 0039) and kept up by a check-in, so you never maintain one.
- **Facing:**
  - **No model calls in Titan** (ADR 0016): every judgement comes in through an agent's tool.
  - **Untrusted text:** articles are other people's words; the agent that read them may have been talked into anything.
  - **Nothing personal ships**: no persona's name, no feed, sender or beat of the owner's in the product.
  - **Ids never reused** (docs/DESIGN.md), codes included.
  - **Low upkeep:** no queries, source lists or thresholds to look after; "Talk it over", "I'd have wanted this" and the check-in are the controls.
- **We decided for:**
  - **One module, `loam/desk.py`,** that owns beats, a code ledger (`desk_code`: every code ever used, once), editions, their stories and the feedback beside them.
  - **The judgement left to agents the owner picks.** The interview is a chat conversation of kind `desk` with the chief of staff. Editions come from a recurring task "Desk" assigned to the **Desk editor**, an agent picked in Settings → Desk (the chief of staff itself, or an agent of its own), kept on the owner's row as ADR 0039's pick is.
  - **Titan's tools do the deterministic work:** `desk_inputs` gathers a beat's candidates from the library (feeds, newsletter senders, full-text queries; the same day and brief give the same candidates), and `publish_edition` validates and stores, failing closed (`422` naming the cause, nothing kept).
  - **Every item on a page is a library document Titan holds** (or, for the rail's From your notes, a vault note the agent may read). Its source name and link are Titan's, copied from the library when it's published, and so is its title; no URL comes from the agent (but on a beat that looks on the web, ADR 0041). Its headline may be the editor's own wording (at most 120 characters, no links), the library's title otherwise, which the page keeps in view beside it. An excerpt is a verbatim passage of the document's stored text (whitespace aside), and a quote is a passage of the owner's note. No link in the agent's own words (a headline, `why`, New to your notes, a reason or label). At most 5 rail items; labels at most 40 characters.
  - **A published edition never changes:** one per beat and date (`409` after), feedback stored beside it.
  - **A beat's `sources` are the editor's, never the owner's page's:** no owner route returns them.
  - **A code is unique among every code ever used:** renamed away or deleted, it's retired for good.
- **And neglected:**
  - **A fixed builder** (always the chief of staff, or a Desk agent shipped with Titan): the owner's own editor is configuration.
  - **An LLM call inside Titan:** untestable without a model, and a second place prompts live.
  - **Free-form URLs from the agent:** an injected article could put a phishing link on the page (ADR 0016's rule). Reversed for beats that look on the web only, by ADR 0041.
  - **Paraphrased excerpts:** the source leads; the agent's words are one quiet line.
  - **Reader tags as sources:** only Readwise's imports carried them, and Readwise is gone.
- **To achieve:** the Daily briefing's shape (ADR 0016): testable without a model, injected links impossible, the job visible on the board.
- **Accepting that:**
  - **Each interview answer costs a run and its wait.**
  - **All due beats go into one run's context.**
  - **A retired code can never be used again,** not even by the beat that had it.
  - **A page shows the document as it was when published:** a title changed or a document deleted since doesn't change it.
  - **A tapped suggested reply is the agent's text, sent as the owner's message with the owner's consent:** at most 80 characters and checked for links, but an injected article could steer what gets suggested.

Status: accepted by the owner, 2026-11-13; implemented.
