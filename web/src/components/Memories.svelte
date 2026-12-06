<script lang="ts">
  // What the agents in loam remember about you (ADR 0018), on User & Memory: every agent's memories of you in
  // Honcho, newest first, a page at a time, each with where it came from (its run and your comment linked) and whether
  // it's restricted. Grouped by session (each group where its newest memory is): a goal's (its title, linked),
  // a conversation's (its account and contact), an agent's episode (its run, linked), an agent's own memories, or Other.
  // What Honcho concludes from your words (agent 0, the shared view) shows its level ("you said", "worked out",
  // "pattern"), how often it was derived, and Why: the messages of yours it came from, as loam's own records have them
  // (linked, or "no longer in loam"). Filters for agent (the hash's: #/settings/memory?agent=<id>, where an agent's Memory
  // tab went; Delete all beside it, the agents the store's, so neither waits for Honcho's counts), level (the shared view's:
  // off while another agent is picked) and source, and a search: Honcho's, of each agent filtered on, merged by rank.
  // Above them, how many there are by kind of group and by level, and how many were made each week of the last 12, and
  // how many conclusions Honcho made per message of yours. Delete removes one in Honcho and in loam; Delete all hands an
  // agent's to loam's memory job, which deletes them in the background, Honcho down or not. With Honcho down or not set
  // up the section says why; USER.md above works on.
  import { onMount, untrack } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { bySession, memoryKey as key, withPage, type Memory, type MemorySession } from '../lib/agents';
  import { agentStore } from '../lib/agentstore.svelte';
  import { board } from '../lib/board.svelte';
  import { ago, dateIn, dayLabel } from '../lib/format';
  import { revealGoal } from '../lib/reveal';
  import type { Goal } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';

  type Source = NonNullable<Memory['source']> | 'unknown';
  type Level = 'explicit' | 'deductive' | 'inductive';
  type Kind = MemorySession['kind'];
  type Page = { memories: Memory[]; sessions: MemorySession[]; next: number | null; total: number | null };
  type Summary = { agents: { id: number; name: string; memories: number; deleting: boolean }[]; weeks: { since: string; memories: number }[];
    words: { messages: number; conclusions: number }; sessions: Partial<Record<Kind, number>>; levels: Record<Level, number> };
  const SOURCES: Record<Source, string> = { message: 'Your message', comment: 'Your comment', chat: 'Your chat message', run: 'Its run', agent: 'It remembered this',
    words: 'From your words', unknown: 'Source unknown' };
  const LEVELS: Record<Level, string> = { explicit: 'you said', deductive: 'worked out', inductive: 'pattern' };
  const KINDS: Record<Exclude<Kind, 'episode'>, string> = { goal: 'Goals', conversation: 'Conversations', decision: 'Your decisions', agent: 'Agents’ own',
    other: 'Other' }; // the summary counts no episodes
  const SHARED = 0; // the shared view: what Honcho concludes about you from your words, recalled by agents cleared for your profile
  const YOURS = 'From your words';

  let { agent = null }: { agent?: number | null } = $props();
  let summary = $state<Summary | null>(null);
  let memories = $state<Memory[]>([]);
  let sessions = $state<Record<string, MemorySession>>({}); // the groups the pages loaded have, by id
  let next = $state<number | null>(null);
  let total = $state<number | null>(null);
  let source = $state<Source | ''>('');
  let level = $state<Level | ''>('');
  let typed = $state('');
  let query = $state(''); // the search asked for: Honcho's, on Enter
  let busy = $state(true);
  let problem = $state(''); // why they can't be listed: Honcho is down or isn't set up
  let confirming = $state<Memory | number | null>(null); // a memory, or an agent's id for Delete all
  let why = $state<string | null>(null); // the memory whose evidence shows

  // The agents to pick from and name: the store's (GET /agents), so the filter and Delete all work while the summary
  // (Honcho's counts) is slow or fails; the summary only adds each one's count and whether its Delete all is under way.
  const pickable = $derived(agentStore.list.length ? agentStore.list : summary?.agents ?? []);
  const counted = (id: number) => summary?.agents.find((a) => a.id === id) ?? null;
  const names = $derived(new Map([[SHARED, YOURS], ...[...(summary?.agents ?? []), ...agentStore.list].map((a) => [a.id, a.name] as [number, string])]));
  const perMessage = $derived(summary?.words.messages ? (summary.words.conclusions / summary.words.messages).toFixed(1) : null);
  const nameOf = (id: number) => names.get(id) ?? `Agent ${id}`;
  const most = $derived(Math.max(1, ...(summary?.weeks.map((w) => w.memories) ?? [])));
  const made = $derived(summary?.weeks.reduce((n, w) => n + w.memories, 0) ?? 0);
  const levelled = $derived(agent === null || agent === SHARED); // levels are the shared view's: none of an agent's own says anything
  const picked = $derived(levelled ? null : { id: agent!, name: nameOf(agent!), memories: counted(agent!)?.memories ?? null,
    deleting: counted(agent!)?.deleting ?? false }); // the agent filtered on, for Delete all
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const week = (since: string) => dayLabel(dateIn(since, board.tz), board.today());
  const levelOf = (m: Memory) => (m.agent_id === SHARED && m.level && m.level in LEVELS ? LEVELS[m.level as Level] : null);

  /** A group's name, as its heading says it. */
  function groupName(s: MemorySession): string {
    if (s.kind === 'goal') return s.title ?? 'A deleted goal';
    if (s.kind === 'conversation') return [s.account ?? 'A conversation', s.contact && `with ${s.contact}`].filter(Boolean).join(' ');
    if (s.kind === 'episode') return `${nameOf(s.agent_id!)}’s run ${s.run_id}`;
    if (s.kind === 'agent') return nameOf(s.agent_id!);
    if (s.kind === 'decision') return 'your contact decisions';
    return 'Other';
  }
  const groupLabel = (s: MemorySession) => (s.kind === 'agent' ? `${groupName(s)}’s memories` : `Memories from ${groupName(s)}`);
  const kindOf = (s: MemorySession) => ({ goal: 'Goal', conversation: s.channel ? `Conversation, ${s.channel}` : 'Conversation', episode: 'Episode',
    agent: 'Its own memories', decision: 'Your decisions, in loam’s words', other: 'A session loam doesn’t know' })[s.kind];

  function params(page: number) {
    const p = new URLSearchParams({ page: String(page) });
    if (agent !== null) p.set('agent', String(agent));
    if (level && levelled) p.set('level', level);
    if (source) p.set('source', source);
    if (query) p.set('q', query);
    return p;
  }

  // `from` 1: the first page again, in place of what's shown (after a delete the pages after it have moved up). Only the
  // latest load counts: one a newer load (other filters, a delete) overtook shows nothing, and leaves `busy` to it.
  let latest = 0;
  async function load(from: number | null = next) {
    if (from === null) return;
    const mine = ++latest;
    busy = true;
    try {
      const got = await api.get<Page>(`/memories?${params(from)}`);
      if (mine !== latest) return;
      memories = from === 1 ? got.memories : withPage(memories, got.memories);
      sessions = { ...(from === 1 ? {} : sessions), ...Object.fromEntries(got.sessions.map((s) => [s.id, s])) };
      ({ next, total } = got);
      problem = '';
    } catch (err) {
      if (mine !== latest) return;
      if (err instanceof HttpError && err.status === 503) problem = err.message;
      else fail(err);
    } finally {
      if (mine === latest) busy = false;
    }
  }

  /** One memory gone: the summary counts one fewer, here, without asking Honcho its counts again. */
  function uncount(m: Memory) {
    if (!summary) return;
    const at = Date.parse(m.created_at);
    const week = summary.weeks.findLastIndex((w) => Date.parse(w.since) <= at);
    const kind: Kind = m.agent_id !== SHARED ? 'agent' : sessions[m.session]?.kind ?? 'other';
    const less = <C extends Partial<Record<string, number>>>(counts: C, k: string | null): C =>
      (k && counts[k] !== undefined ? { ...counts, [k]: Math.max(0, counts[k]! - 1) } : counts);
    summary = {
      ...summary,
      agents: summary.agents.map((a) => (a.id === m.agent_id ? { ...a, memories: Math.max(0, a.memories - 1) } : a)),
      weeks: summary.weeks.map((w, i) => (i === week ? { ...w, memories: Math.max(0, w.memories - 1) } : w)),
      words: m.agent_id === SHARED ? { ...summary.words, conclusions: Math.max(0, summary.words.conclusions - 1) } : summary.words,
      sessions: less(summary.sessions, kind),
      levels: m.agent_id === SHARED ? less(summary.levels, m.level as Level | null) : summary.levels,
    };
  }
  const loadSummary = () => api.get<Summary>('/memories/summary').then((s) => (summary = s)).catch((err) => {
    if (!(err instanceof HttpError && err.status === 503)) fail(err);
  });
  $effect(() => {
    void [agent, level, levelled, source, query];
    untrack(() => void load(1));
  });
  onMount(() => {
    void loadSummary();
    void agentStore.load().catch(() => {}); // agents made since loam opened; the summary's names meanwhile
  });

  /** The agent filter is the hash's, so a link (an agent's old Memory tab) opens on it; replaced, so Back leaves the page. */
  const pick = (id: string) => location.replace(id !== '' ? `#/settings/memory?agent=${id}` : '#/settings/memory');

  async function openGoal(id: string) {
    try {
      await revealGoal(await api.get<Goal>(`/goals/${encodeURIComponent(id)}`));
    } catch (err) {
      if (err instanceof HttpError && err.status === 404) toast('That goal is gone', { tone: 'error' });
      else fail(err);
    }
  }

  async function confirm() {
    const what = confirming;
    confirming = null;
    if (what === null) return;
    busy = true;
    try {
      if (typeof what === 'number') await api.del(`/agents/${what}/memories`);
      else if (what.id) await api.del(`/agents/${what.agent_id}/memories/${encodeURIComponent(what.id)}`);
      else await api.del(`/agents/${what.agent_id}/memories/waiting/${what.record_id}`);
      toast(typeof what === 'number' ? `Deleting all of ${nameOf(what)}’s memories` : 'Memory deleted');
      if (typeof what === 'number') void loadSummary(); // it says the agent's are being deleted
      else uncount(what);
    } catch (err) {
      fail(err);
    }
    await load(1);
  }
</script>

{#snippet item(m: Memory, withAgent: boolean)}
  {@const said = levelOf(m)}
  <li>
    <p class="text">{m.text}</p>
    <div class="meta">
      {#if withAgent}<span class="who">{nameOf(m.agent_id)}</span>{/if}
      <span class="when" title={m.created_at}>{ago(m.created_at)}</span>
      {#if m.source === 'run' && m.run_id}<a href="#/settings/agents/{m.agent_id}/runs">Its run {m.run_id}</a>
      {:else if m.source === 'comment' && m.goal_id}<button class="link" onclick={() => openGoal(m.goal_id!)}>Your comment</button>
      {:else if sessions[m.session]?.kind === 'decision'}{#if m.link}<a href={m.link}>Your decision</a>{:else}<span>Your decision</span>{/if}
      {:else}<span>{SOURCES[m.source ?? 'unknown']}</span>{/if}
      {#if said}<span class="level">{said}</span>{/if}
      {#if (m.times_derived ?? 1) > 1}<span>seen {m.times_derived} times</span>{/if}
      {#if m.restricted}<span class="mark restricted">{m.mark === 'private' ? 'Private' : 'Restricted'}</span>{/if}
      {#if m.waiting}<span class="mark" title="loam writes it to Honcho at its next check">Waiting</span>{/if}
      {#if m.evidence.length}
        <button class="link" aria-expanded={why === key(m)} onclick={() => (why = why === key(m) ? null : key(m))}>Why</button>
      {/if}
      <span class="end">
        {#if confirming !== null && typeof confirming !== 'number' && key(confirming) === key(m)}
          <span class="ask">Delete this memory?</span>
          <button class="btn quiet" onclick={() => (confirming = null)}>Cancel</button>
          <button class="btn quiet danger" onclick={confirm}>Delete</button>
        {:else}
          <button class="btn quiet danger" onclick={() => (confirming = m)} disabled={busy}>Delete</button>
        {/if}
      </span>
    </div>
    {#if why === key(m)}
      <ul class="why" aria-label="Why: the messages it came from">
        {#each m.evidence as e (e.id)}
          <li>
            <div class="meta">
              {#if e.at}<span class="when" title={e.at}>{ago(e.at)}</span>{/if}
              {#if e.gone}<span>{e.source === 'comment' ? 'Your comment' : e.source === 'message' ? 'Your message' : 'A message'}: no longer in loam</span>
              {:else if e.source === 'comment' && e.goal_id}<button class="link" onclick={() => openGoal(e.goal_id!)}>Your comment</button>
              {:else if e.source === 'message' && e.message_id !== null}<a href="#/messages/{e.message_id}">Your message</a>{/if}
              {#if e.restricted && !e.gone}<span class="mark restricted">Restricted</span>{/if}
            </div>
            {#if e.text}<p class="quote">{e.text}</p>{/if}
          </li>
        {/each}
      </ul>
    {/if}
  </li>
{/snippet}

{#snippet heading(s: MemorySession)}
  {#if s.kind === 'goal' && s.title != null && s.goal_id}<button class="link" onclick={() => openGoal(s.goal_id!)}>{groupName(s)}</button>
  {:else if s.kind === 'episode' && s.agent_id !== undefined}<a href="#/settings/agents/{s.agent_id}/runs">{groupName(s)}</a>
  {:else}{groupName(s)}{/if}
{/snippet}

<section class="memories" aria-labelledby="memories-h">
  <h2 id="memories-h">What the agents in loam remember about you</h2>
  <p class="lead">What Honcho concluded from your words, by the goal or conversation it came from, and each agent’s own memories of you. One marked Restricted or Private came from data at that level: a run that recalls it is at that level until it ends.</p>

  {#if problem}
    <p class="notice warn" role="status">{problem}</p>
  {:else}
    {#if summary}
      <div class="summary">
        <div class="counts">
          <ul class="per" aria-label="Memories by where they came from">
            {#each Object.entries(KINDS) as [k, label] (k)}
              {#if summary.sessions[k as Kind]}<li>{label}<span class="n">{summary.sessions[k as Kind]}</span></li>{/if}
            {/each}
          </ul>
          {#if summary.words.conclusions}
            <ul class="per" aria-label="What Honcho concluded from your words, by level">
              {#each Object.entries(LEVELS) as [l, label] (l)}<li>{label}<span class="n">{summary.levels[l as Level]}</span></li>{/each}
            </ul>
          {/if}
        </div>
        <figure class="strip">
          <ol aria-label="Memories made each week">
            {#each summary.weeks as w (w.since)}
              <li aria-label="Week from {week(w.since)}: {w.memories}" title="Week from {week(w.since)}: {w.memories}"><span style:--h={w.memories / most}></span></li>
            {/each}
          </ol>
          <figcaption>{made} made in the last 12 weeks</figcaption>
        </figure>
      </div>
    {/if}
    {#if summary?.words.messages}
      <p class="words">{YOURS}: Honcho keeps {summary.words.conclusions} conclusion{summary.words.conclusions === 1 ? '' : 's'} from {summary.words.messages} of your message{summary.words.messages === 1 ? '' : 's'}, {perMessage} per message.
        <a href="#/settings/memory?agent={SHARED}" aria-current={agent === SHARED ? 'true' : undefined}>See them</a></p>
    {/if}

    <div class="filters">
      <span class="pick">
        <!-- each option says whether it's picked: the agents come after the select is made -->
        <select class="input" aria-label="Agent" onchange={(e) => pick(e.currentTarget.value)}>
          <option value="" selected={agent === null}>All agents</option>
          <option value={String(SHARED)} selected={agent === SHARED}>{YOURS}</option>
          {#each pickable as a (a.id)}
            {@const n = counted(a.id)?.memories}
            <option value={String(a.id)} selected={a.id === agent}>{a.name}{n !== undefined ? ` (${n})` : ''}</option>
          {/each}
        </select>
        {#if picked}
          {#if confirming === picked.id}
            <span class="ask">Delete all{picked.memories !== null ? ` ${picked.memories}` : ''} of {picked.name}’s memories?</span>
            <button class="btn quiet" onclick={() => (confirming = null)}>Cancel</button>
            <button class="btn quiet danger" onclick={confirm}><Icon name="trash" size={15} />Delete all</button>
          {:else}
            <button class="btn quiet danger" onclick={() => (confirming = picked.id)} disabled={busy || picked.deleting} aria-label="Delete all of {picked.name}’s memories"><Icon name="trash" size={15} />Delete all</button>
          {/if}
        {/if}
      </span>
      <select class="input" aria-label="Level" bind:value={level} disabled={!levelled} title={levelled ? undefined : 'Levels are of what Honcho concluded from your words'}>
        <option value="">All levels</option>
        {#each Object.entries(LEVELS) as [l, label] (l)}<option value={l}>{label[0].toUpperCase() + label.slice(1)}</option>{/each}
      </select>
      <select class="input" aria-label="Source" bind:value={source}>
        <option value="">All sources</option>
        {#each Object.entries(SOURCES) as [s, label] (s)}<option value={s}>{label}</option>{/each}
      </select>
      <form class="search" role="search" onsubmit={(e) => { e.preventDefault(); query = typed.trim(); }}>
        <input class="input" type="search" aria-label="Search memories" placeholder="Search, then Enter" bind:value={typed}
          oninput={() => !typed.trim() && (query = '')} />
      </form>
    </div>

    {#each summary?.agents.filter((a) => a.deleting && (agent === null || a.id === agent)) ?? [] as a (a.id)}
      <p class="notice" role="status">Deleting all of {a.name}’s memories in Honcho, in the background: they go at loam’s next check, or once Honcho is back. Reload to see.</p>
    {/each}

    {#if busy && !memories.length}
      <p class="muted">Loading…</p>
    {:else if !memories.length}
      <p class="empty muted">{query ? 'Nothing found.' : source || level || agent !== null ? 'No memories like that.' : 'No memories yet. Agents keep them with remember; loam adds your messages, comments and chat messages that reach them.'}</p>
    {:else if query}
      <ul class="list" aria-label="Closest to “{query}”">{#each memories as m (key(m))}{@render item(m, true)}{/each}</ul>
    {:else}
      {#if total !== null}<p class="count">{total} memor{total === 1 ? 'y' : 'ies'}</p>{/if}
      {#each bySession(memories) as [id, ms] (id)}
        {@const s = sessions[id] ?? { id, kind: 'other' }}
        <section class="group" aria-labelledby="group-{id}">
          <div class="head">
            <h3 id="group-{id}">{@render heading(s)}</h3>
            <span class="kind">{kindOf(s)}</span>
          </div>
          <ul class="list" aria-label={groupLabel(s)}>{#each ms as m (key(m))}{@render item(m, false)}{/each}</ul>
        </section>
      {/each}
      {#if next !== null}
        <button class="btn" onclick={() => load()} disabled={busy}>{busy ? 'Loading…' : 'Older memories'}</button>
      {/if}
    {/if}
  {/if}
  <details class="how">
    <summary>How this works</summary>
    <p>Each memory is a conclusion in Honcho, in loam’s own workspace, that only its agent recalls. loam keeps where it came from and its level; one loam has no record of (from before that, or kept twice when an answer was lost) counts as Restricted, its source unknown. Waiting: loam made it and writes it to Honcho at its next check. The search is Honcho’s, by meaning: each agent’s closest first, however far.</p>
    <p>{YOURS}: your messages to agents and your comments that reach them go to Honcho as your words, while that’s on in Settings → Sources → Memory, and Honcho’s deriver concludes facts about you from them, each in the session of its goal or conversation. Agents cleared for your profile recall those, beside their own; the others keep their own memory of your words. Your chat messages stay out of this: each is a memory of the agent you addressed, and of no other. One is Restricted, or Private, when a message it came from was, and Restricted when Honcho doesn’t say which messages it came from.</p>
    <p>Each of those has a level: “you said” is what you wrote, “worked out” what Honcho deduced from it, “pattern” what it sees across many; “seen 4 times” is how often Honcho concluded it again. Why lists the messages it came from, as loam has them: one loam no longer has (a deleted comment, a message past its 30 days) is no longer in loam, and its words don’t come back from Honcho. Other: what Honcho concluded outside the sessions loam knows, as its nightly dream does.</p>
    <p>Delete removes a memory in Honcho for good. Delete all, beside the agent you filter on, and deleting an agent, leave it to loam’s memory job, which deletes them at its next check, or once Honcho can be reached; a memory made before then goes too.</p>
  </details>
</section>

<style>
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  h3 { font-size: var(--fs-md); font-weight: 600; margin: 0; overflow-wrap: anywhere; }
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .summary { display: flex; flex-wrap: wrap; align-items: flex-end; gap: var(--s3) var(--s6); margin-bottom: var(--s4); }
  .counts { display: grid; gap: var(--s1); }
  .per { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: var(--s1) var(--s4); font-size: var(--fs-sm); }
  .per li { display: inline-flex; gap: var(--s1); }
  .per .n { color: var(--ink-3); font-variant-numeric: tabular-nums; }
  .strip { margin: 0; }
  .strip ol { list-style: none; margin: 0; padding: 0; display: flex; align-items: flex-end; gap: 3px; height: 32px; }
  .strip li { width: 10px; height: 100%; display: flex; align-items: flex-end; border-bottom: 1px solid var(--line-strong); }
  .strip li span { width: 100%; height: calc(var(--h) * 100%); background: var(--ink-3); border-radius: 2px 2px 0 0; }
  .strip figcaption { margin-top: var(--s1); font-size: var(--fs-xs); color: var(--ink-3); }
  .filters { display: flex; flex-wrap: wrap; gap: var(--s2); margin-bottom: var(--s4); }
  .filters select { width: auto; min-width: 0; max-width: 100%; }
  .pick { display: inline-flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s2); max-width: 100%; }
  .search { flex: 1 1 12em; min-width: 0; }
  .search input { width: 100%; }
  .count { margin: 0 0 var(--s2); font-size: var(--fs-sm); color: var(--ink-2); }
  .words { margin: 0 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .words a { color: var(--ink); text-underline-offset: 2px; }
  .words a[aria-current] { font-weight: 600; }
  .empty { margin: 0 0 var(--s4); padding: var(--s3) 0; border-top: 1px solid var(--line); }
  .notice { margin-bottom: var(--s4); }
  .group + .group { margin-top: var(--s5); }
  .head { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) var(--s3); margin-bottom: var(--s2); }
  .head a { color: inherit; text-underline-offset: 2px; }
  .kind { font-size: var(--fs-xs); color: var(--ink-3); }
  .list { list-style: none; margin: 0 0 var(--s4); padding: 0; border-top: 1px solid var(--line); }
  .list > li { display: grid; gap: var(--s1); padding: var(--s3) 0; border-bottom: 1px solid var(--line); min-width: 0; }
  .text { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
  .meta { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s2); font-size: var(--fs-xs); color: var(--ink-3); }
  .meta a { color: inherit; text-underline-offset: 2px; }
  .who { font-weight: 600; color: var(--ink-2); }
  .level { font-style: italic; color: var(--ink-2); }
  .link { border: 0; background: none; padding: 0; color: inherit; text-decoration: underline; text-underline-offset: 2px; font: inherit; cursor: pointer; text-align: left; }
  .mark { padding: 0 6px; border: 1px solid var(--line-strong); border-radius: 9px; font-weight: 600; color: var(--ink-2); }
  .mark.restricted { border-color: var(--warn); color: var(--warn); }
  .end { display: inline-flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--s1); margin-left: auto; }
  .ask { font-size: var(--fs-sm); color: var(--ink-2); }
  .why { list-style: none; margin: var(--s1) 0 0; padding: 0 0 0 var(--s3); border-left: 2px solid var(--line); display: grid; gap: var(--s2); }
  .quote { margin: var(--s1) 0 0; font-size: var(--fs-sm); color: var(--ink-2); white-space: pre-wrap; overflow-wrap: anywhere; }
  .btn { width: fit-content; }
  .how { margin-top: var(--s4); }
  .how > p + p { margin-top: var(--s2); }
</style>
