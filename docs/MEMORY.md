# Who sees which memory

One page for the rules that ADR 0018, ADR 0032 and their amendments set out piece by piece. Read it before changing what an agent gets from memory, a pre-loaded context included. The code is `loam/memory.py` and `loam/user_md.py`; where this page and they differ, they win, and this page is wrong.

**Cleared for your profile** means the agent's clearance is at least your profile's read level (`restricted` unless you change it in Settings → Safety → Who can see what; `agents.reads_profile`, ADR 0066). **Raises its run** means the run's level rises to the level of what it was handed, from then until it ends, whatever the agent's access (`agent_run.level`): above `standard` it sends only to you. Nothing above an agent's clearance is ever handed to it. Outside a run nothing could hold a raise, so an agent's own token is handed nothing above the level its definition puts it at (`agents.handable`). With goals `assigned`, marked material led into its reach (`agents.led`) counts toward that level until the goal leaves its reach. USER.md, the shared view and the peer card follow the clearance alone (`agents.reads_profile`).

| What | Agent cleared for your profile | Any other agent, in a run | Any other agent, its own token |
|---|---|---|---|
| **USER.md**: who you are, at most 1,375 characters by default (`LOAM_USER_MD_CHARS`) | In its system prompt, as the run's start found it; `user_profile` changes it, `suggest_user_profile` asks you to | Never: not in its prompt, and its calls are `403 restricted_only` | Never |
| **Its own memories** (`recall`): what it kept with `remember`, your chat messages to it, and your messages and comments that reached it, unless they go to the shared view instead (below) | Those up to its clearance; each raises its run to its level | Those up to its clearance; each raises its run to its level | Those up to the level its definition puts it at |
| **Another agent's memories** | Never | Never | Never |
| **The shared view** (`recall`'s `shared`, and `briefing_inputs`' `people`): what Honcho concluded from your own words | Yes, as a short text; raises its run to your profile's read level | Never | Never |
| **`ask_memory`**: an answer put together from memory, with its evidence | Asks the shared view; raises its run to your profile's read level | Asks its own view: its own memories, in its monthly sessions since it was made, never your words' sessions. The evidence decides the answer's level, failing closed: an unknown conclusion or a peer card of its own counts as `restricted`, a message, another view's conclusion or no evidence at all as your profile; above its clearance the answer is withheld, else it raises its run | As in a run, but an answer above the level its definition puts it at is withheld (`answer` null, `withheld` true) |
| **The peer card** (`owner_card`): the stable facts the nightly dream keeps | Yes; raises its run to your profile's read level | Never: `403 restricted_only` | Never |
| **Episodes** (`search_episodes`): what agents' runs did | Every agent's, up to its clearance; each raises its run to its level | Every agent's episodes kept at `standard`; never one above it | As in a run |
| **Your own words, verbatim** (`search_episodes`) | Only from sources it could open itself (search's rule); raises its run | Never | Never |

## What goes into memory, and from where

- **What loam makes into memory itself: your words only**: your message that reaches an agent, your comment on a goal it follows, and your chat message to it. Nobody else's words, no newsletter, calendar invite or vault note.
  - A message or comment, while *Send my words to memory* is on, becomes your message in a session for Honcho's deriver (ADR 0032), which concludes the shared view from it. An agent cleared for your profile that it reached gets it through the shared view; any other keeps it as a memory of its own. With the switch off, or while Honcho isn't concluding from your words, every agent it reached keeps its own copy.
  - A chat message is the addressed agent's alone (ADR 0020): a memory of that agent, never in a session, so never in the shared view or `search_episodes`.
- **Episodes**: a run's short account of what it did, handed over with `keep_episode`, posted as the agent's own message. Agents' peers are never observed, so an episode is context for Honcho, never a fact about you. A run without one keeps nothing, and a chat run keeps none: the conversation is its record.
- **A session is marked** for good once any message in it came from a source above `standard`. **A conclusion of the shared view is marked** unless every message it cites is one of loam's, posted, in a session that isn't marked (`clear_words`): one citing a message loam doesn't know, or citing none (a dream's), is marked. The mark labels it on User & Memory only: recall counts the whole shared view at your profile's read level.

## What's always loaded

Only USER.md, and only for an agent cleared for your profile. Everything else in memory reaches an agent through a tool it called: `recall`, `ask_memory`, `search_episodes`, `owner_card`, or `briefing_inputs`, whose `people` says what the shared view knows about each event's people. `loam memory usage` (OPERATIONS.md L15) shows how often each agent asks. A pre-loaded memory pack was piloted and dropped after its use eval (ADR 0064): the agent already recalled most of what it would have held.
