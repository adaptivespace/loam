// Your Inbox's lists, as loam last answered them: what the gateway held, a hook's calls for an agent, the contact decisions, the knowledge
// jobs' questions and holds, USER.md's suggestions, the sources that need a look, the writes refused for a level, and
// the work to plan. Each list is its own store, loaded as loam starts and again every minute (App.svelte) and as the
// Inbox opens; `waiting` is the sidebar's count of all of it.

import { decisions } from './decisions.svelte';
import { gateway } from './gateway.svelte';
import { hookCalls } from './hookcalls.svelte';
import { counted, type Lists } from './inbox';
import { integrations } from './integrations.svelte';
import { needs } from './needs.svelte';
import { refusals } from './refusals.svelte';
import { suggestions } from './suggestions.svelte';
import { unplanned } from './unplanned.svelte';

export const lists = (): Lists => ({
  drafts: gateway.drafts, calls: hookCalls.list, contacts: decisions.reviews, questions: needs.review, holds: needs.held,
  suggestions: suggestions.list.filter((s) => s.state === 'waiting'), sources: integrations.list.filter((i) => i.attention),
  refusals: refusals.list, entries: unplanned.entries,
});

/** Everything that waits for you: the Inbox's count, wherever it shows. */
export const waiting = () => counted(lists()).all;

/** The lists besides the planning ones (lib/unplanned, lib/decisions), read again as the Inbox opens. */
export const loadOthers = () =>
  Promise.all([gateway.loadOutbox(), hookCalls.load(), needs.load(), refusals.load(), integrations.load(), suggestions.load()]);
