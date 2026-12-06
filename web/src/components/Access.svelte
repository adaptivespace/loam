<script lang="ts">
  // Settings → Safety → Who can see what, its last part, What agents may do with your mailboxes and chat accounts
  // (Settings → Access before an earlier change): every agent's grant on
  // every gateway account at once. From 700px a grid, accounts as rows grouped by connector and agents as columns; on a
  // phone each account lists its agents. The grants are the agents' own (grants_json, what each agent's Access tab edits): a cell opens an editor under its row, with the level
  // (only what loam allows), the resources and the consequence, and Save stores that agent's grants as its next version
  // through the agent page's PATCH, where loam checks them again and refuses with the reason.
  // staff-engineer: one cell is edited at a time, so a save is one agent's version, whole or not at all; a global Save
  // over several agents would need a batch route to be all-or-nothing, and a second write path is what an earlier issue rules out.
  import { onMount, tick } from 'svelte';
  import { MediaQuery } from 'svelte/reactivity';
  import { api, HttpError } from '../lib/api';
  import { consequence, grantText, NO_REACH, OWN_START, readingNote, readsAbove, readsAt, withGrant,
    type Agent, type Grant, type LevelReach, type OwnLevels } from '../lib/agents';
  import { github } from '../lib/github.svelte';
  import { vaults } from '../lib/vaults.svelte';
  import { gateway, levelsFor, TYPE_LABELS, type Account } from '../lib/gateway.svelte';
  import { toast } from '../lib/toasts.svelte';
  import GrantControl from './GrantControl.svelte';
  import Icon from './Icon.svelte';

  const wide = new MediaQuery('(min-width: 700px)', true);
  let agents = $state<Agent[] | null>(null);
  let loaded = $state(false);
  let open = $state<{ account: number; agent: number } | null>(null);
  let draft = $state<Grant | null>(null);
  let error = $state('');
  let busy = $state(false);
  let saveEl = $state<HTMLButtonElement>();
  let own = $state<OwnLevels>(OWN_START); // loam's own levels (GET /levels), for what each agent reads
  let reach = $state<LevelReach>(NO_REACH); // the calendars all goals reads (GET /levels/reach)

  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  onMount(() => void Promise.all([api.get<{ agents: Agent[] }>('/agents').then((r) => (agents = r.agents)), gateway.loadAccounts(), vaults.load(), github.load(),
    api.get<OwnLevels>('/levels').then((l) => (own = l)), api.get<LevelReach>('/levels/reach').then((r) => (reach = r))])
    .then(() => (loaded = true)).catch(fail));

  /** The accounts by connector, in the order loam lists them. */
  const groups = $derived.by(() => {
    const by = new Map<string, Account[]>();
    for (const a of gateway.accounts) by.set(a.connector, [...(by.get(a.connector) ?? []), a]);
    return [...by];
  });
  const grantOf = (a: Account, agent: Agent) => agent.grants.find((g) => g.account_id === a.id) ?? null;
  const editing = $derived(open && agents ? { a: gateway.accounts.find((x) => x.id === open!.account), agent: agents.find((x) => x.id === open!.agent) } : null);
  const saved = $derived(editing?.a && editing.agent ? grantOf(editing.a, editing.agent) : null);
  const dirty = $derived(!!editing && JSON.stringify(draft) !== JSON.stringify(saved));
  const warning = $derived(editing?.a && editing.agent ? consequence(editing.agent, withGrant(editing.agent.grants, editing.a.id, draft), gateway.accounts) : '');
  const isOpen = (a: Account, agent: Agent) => open?.account === a.id && open.agent === agent.id;
  const shown = (a: Account, agent: Agent) => (isOpen(a, agent) ? draft : grantOf(a, agent));
  const kind = (a: Account) => `${a.type === 'agent' ? `${a.agent}’s own` : TYPE_LABELS[a.type]} · ${a.level}${a.enabled ? '' : ' · switched off'}`;

  /** Open a cell's editor. An unsaved change elsewhere is never dropped: Save or Discard it first. */
  async function edit(a: Account, agent: Agent) {
    if (dirty && !isOpen(a, agent)) return saveEl?.focus();
    if (isOpen(a, agent)) return close();
    open = { account: a.id, agent: agent.id };
    draft = grantOf(a, agent);
    error = '';
    await tick();
    document.getElementById('grant-editor')?.querySelector<HTMLElement>('select')?.focus();
  }
  async function close() {
    const cell = open && `cell-${open.account}-${open.agent}`;
    open = null;
    error = '';
    await tick();
    if (cell) document.getElementById(cell)?.focus();
  }

  async function save() {
    if (!editing?.a || !editing.agent || busy) return;
    const { a, agent } = editing;
    busy = true;
    error = '';
    try {
      // The PATCH sends all its grants: if it changed elsewhere since this page loaded (its own page, another tab), saving
      // would undo that, a revoked grant included. So it's reloaded and saving waits for you to look again.
      // staff-engineer: a check, then the write; a version precondition on the PATCH would close the gap between them.
      const now = await api.get<Agent>(`/agents/${agent.id}`);
      agents = agents!.map((x) => (x.id === now.id ? now : x));
      if (now.version !== agent.version) {
        error = `${now.name} changed since this page loaded (now version ${now.version}): check this grant and save again`;
        return;
      }
      const next = await api.patch<Agent>(`/agents/${agent.id}`, { grants: withGrant(now.grants, a.id, draft) });
      agents = agents!.map((x) => (x.id === next.id ? next : x));
      toast(`Saved ${next.name} as version ${next.version}`);
      await close();
    } catch (err) {
      error = err instanceof HttpError ? err.message : 'Something went wrong';
      void gateway.loadAccounts().catch(() => {}); // a ceiling changed meanwhile: offer what the account allows now
    } finally {
      busy = false;
    }
  }
</script>

{#snippet cell(a: Account, agent: Agent)}
  {@const g = shown(a, agent)}
  {@const text = grantText(g, a)}
  {#if !levelsFor(a, agent.id).length}
    <span class="own" title="{a.name} belongs to {a.agent}: no other agent can be granted it">{a.agent}’s own</span>
  {:else}
    <button type="button" class="cell" id="cell-{a.id}-{agent.id}" class:on={isOpen(a, agent)} aria-expanded={isOpen(a, agent)} aria-controls={isOpen(a, agent) ? 'grant-editor' : undefined}
      aria-label="{agent.name} on {a.name}: {text || 'no access'}{isOpen(a, agent) && dirty ? ', unsaved' : ''}"
      title={dirty && !isOpen(a, agent) ? 'Save or discard the change you’re making first' : undefined} onclick={() => edit(a, agent)}>
      <span class="text" class:none={!text}>{text || '–'}</span>
      {#if isOpen(a, agent) && dirty}<span class="dot" aria-hidden="true"></span>{/if}
      {#if !wide.current}<Icon name="caret" size={16} />{/if}
    </button>
  {/if}
{/snippet}

{#snippet editor(a: Account, agent: Agent)}
  <div class="editor" id="grant-editor" role="group" aria-label="{agent.name} on {a.name}">
    <p class="what"><b>{agent.name}</b> on <b>{a.name}</b> <span class="kind">{kind(a)} · up to {a.ceiling}</span></p>
    <GrantControl account={a} agentId={agent.id} grant={draft} onchange={(g) => (draft = g)} />
    {#if warning}<p class="notice warn" role="status">{warning}</p>{/if}
    {#if error}<p class="notice danger" role="alert">{error}</p>{/if}
    <div class="acts">
      <span class="state">{dirty ? `Unsaved · saving stores ${agent.name}’s version ${agent.version + 1}` : 'No change'}</span>
      <span class="buttons">
        <button type="button" class="btn quiet" onclick={close} disabled={busy}>{dirty ? 'Discard' : 'Close'}</button>
        <button type="button" class="btn primary" bind:this={saveEl} onclick={save} disabled={busy || !dirty}>Save</button>
      </span>
    </div>
  </div>
{/snippet}

{#snippet head(agent: Agent, levelPill = true)}
  {@const data = { accounts: gateway.accounts, vaults: vaults.list, repos: github.repos, own }}
  {@const at = readsAt(agent, data, reach)}
  <a href="#/settings/agents/{agent.id}/access">{agent.name}</a>
  {#if agent.state === 'paused'}<span class="pill">Paused</span>{/if}
  <!-- What it reads, by level: above standard, a run that has read it sends only to you. Not the level itself.
       The tooltip names what the mark counts, your profile too, never a source above its clearance. -->
  {#if levelPill && at !== 'standard'}<span class="pill warn" title={readingNote(agent.name, readsAbove(agent, data, reach))}>Reads {at} data</span>{/if}
{/snippet}

<section aria-labelledby="access-h">
  <h2 id="access-h">What agents may do with your mailboxes and chat accounts</h2>
  <p class="sub">Each agent’s grant on each mailbox and chat account: read, draft or send. An agent marked “Reads restricted data” or “Reads private data” sends only to you from a run that has read it. A change is a new version of that agent, as on its own page.</p>
  {#if !loaded || !agents}
    <p class="muted">Loading…</p>
  {:else if !gateway.accounts.length || !agents.length}
    <p class="empty">{!agents.length ? 'No agents yet: create one in' : 'No accounts yet: add one in'}
      <a href={!agents.length ? '#/settings/agents' : '#/settings/channels'}>Settings → {!agents.length ? 'Agents' : 'Channels'}</a>.</p>
  {:else if wide.current}
    <div class="scroll"><table style:--agents={agents.length}>
      <colgroup><col class="acct-col" /><col span={agents.length} /></colgroup>
      <thead><tr><th scope="col" class="acct">Account</th>{#each agents as agent (agent.id)}<th scope="col" class="agent">{@render head(agent)}</th>{/each}</tr></thead>
      {#each groups as [connector, accounts] (connector)}
        <tbody>
          <tr class="group"><th scope="colgroup" colspan={agents.length + 1}><span class="label">{connector}</span></th></tr>
          {#each accounts as a (a.id)}
            <tr class:off={!a.enabled}>
              <th scope="row" class="acct"><span class="name">{a.name}</span><span class="kind">{kind(a)}</span></th>
              {#each agents as agent (agent.id)}<td>{@render cell(a, agent)}</td>{/each}
            </tr>
            {#if open?.account === a.id && editing?.agent}
              <tr class="editing"><td colspan={agents.length + 1}>{@render editor(a, editing.agent)}</td></tr>
            {/if}
          {/each}
        </tbody>
      {/each}
    </table></div>
  {:else}
    {#each groups as [connector, accounts] (connector)}
      <h3 class="label">{connector}</h3>
      <ul class="cards">
        {#each accounts as a (a.id)}
          <li class:off={!a.enabled}>
            <p class="acct"><span class="name">{a.name}</span><span class="kind">{kind(a)}</span></p>
            <ul class="agents" aria-label="Agents on {a.name}">
              {#each agents as agent (agent.id)}
                <li><span class="who">{@render head(agent, false)}</span>{@render cell(a, agent)}</li>
                {#if isOpen(a, agent)}<li class="editing">{@render editor(a, agent)}</li>{/if}
              {/each}
            </ul>
          </li>
        {/each}
      </ul>
    {/each}
  {/if}
  {#if loaded}
    <details class="how">
      <summary>How this works</summary>
      <p>Each cell is one agent’s grant on one account: Read, Draft (every message waits for you) or Send (to its allowlist, the rest waits for you), optionally only on some of the account’s folders or channels. It can do the lower of its grant and the account’s ceiling, and nothing on another agent’s own account.</p>
      <p>Saving a cell stores a new version of that agent, the same as saving its Access tab; loam checks it again and refuses anything the account doesn’t allow, with the reason. A run that has read a private or restricted account sends only to you: the cell says so before you save.</p>
    </details>
  {/if}
</section>

<style>
  section { margin-top: var(--s7); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .sub { margin: var(--s1) 0 var(--s3); max-width: 64ch; font-size: var(--fs-sm); color: var(--ink-2); }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  .empty a { color: var(--accent); }
  .how { margin-top: var(--s4); }
  .how > p + p { margin-top: var(--s2); }
  .name { display: block; color: var(--ink); font-weight: 600; overflow-wrap: anywhere; }
  .kind { display: block; font-size: var(--fs-xs); font-weight: 400; color: var(--ink-3); }
  .pill { display: inline-block; font-size: var(--fs-xs); font-weight: 500; line-height: 16px; color: var(--ink-2); padding: 0 6px; border: 1px solid var(--line-strong); border-radius: 9px; white-space: nowrap; }
  .pill.warn { color: var(--warn); border-color: color-mix(in srgb, var(--warn) 40%, transparent); }
  .off .name { color: var(--ink-2); }
  .own { padding-left: var(--s2); font-size: var(--fs-xs); color: var(--ink-3); white-space: nowrap; }

  /* The grid: the Versions table's look; the account column stays in view while many agents scroll sideways. */
  .scroll { overflow-x: auto; border-top: 1px solid var(--line-strong); }
  table { width: 100%; min-width: calc(200px + var(--agents) * 128px); table-layout: fixed; border-collapse: collapse; }
  .acct-col { width: 200px; }
  th, td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); text-align: left; vertical-align: middle; }
  thead th { font-size: var(--fs-sm); font-weight: 600; }
  thead th.acct { font-size: var(--fs-xs); color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; }
  th.agent { padding-left: var(--s2); }
  th.agent a { color: var(--ink); font-weight: 600; text-decoration: none; margin-right: var(--s1); overflow-wrap: anywhere; }
  th.agent a:hover { text-decoration: underline; text-underline-offset: 2px; }
  th.agent .pill { margin: 2px var(--s1) 0 0; }
  th.acct { position: sticky; left: 0; z-index: 1; background: var(--bg); font-weight: 400; }
  .group th { padding-top: var(--s4); border-bottom-color: var(--line-strong); }
  .group .label { position: sticky; left: 0; }
  .cell { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; min-height: 32px; padding: 0 var(--s2);
    border: 1px solid transparent; border-radius: var(--radius); background: none; color: var(--ink); text-align: left; }
  .cell:hover { background: var(--hover); }
  .cell.on { border-color: var(--accent); background: var(--accent-soft); }
  .text { overflow-wrap: anywhere; }
  .text.none { color: var(--ink-3); }
  .dot { flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--accent); }
  tr.editing > td { padding: 0 0 var(--s3); }

  .editor { display: grid; gap: var(--s3); padding: var(--s3) var(--s4); border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); }
  .what { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .what b { color: var(--ink); font-weight: 600; }
  .what .kind { display: inline; margin-left: var(--s1); }
  .acts { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .state { flex: 1 1 auto; font-size: var(--fs-sm); color: var(--ink-2); }
  .buttons { display: flex; gap: var(--s2); margin-left: auto; }

  /* A phone: per account, its agents, each a 44px row that opens the editor under it. */
  h3.label { margin: var(--s5) 0 var(--s2); }
  h3.label:first-of-type { margin-top: 0; }
  .cards, .agents { list-style: none; margin: 0; padding: 0; }
  .cards { display: grid; gap: var(--s3); }
  .cards > li { border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); overflow: hidden; }
  .cards .acct { margin: 0; padding: var(--s2) var(--s3); border-bottom: 1px solid var(--line); }
  .agents > li { display: flex; align-items: center; gap: var(--s2); min-height: 44px; padding: 0 var(--s3); border-bottom: 1px solid var(--line); }
  .agents > li:last-child { border-bottom: 0; }
  .agents .who { flex: 1; min-width: 0; display: flex; align-items: center; flex-wrap: wrap; gap: var(--s1) var(--s2); }
  .agents .who a { color: var(--ink); font-weight: 500; text-decoration: none; }
  .agents .cell { min-height: 44px; margin: 0 calc(-1 * var(--s2)) 0 0; color: var(--ink-2); }
  .agents .cell :global(svg) { color: var(--ink-3); transition: transform 120ms var(--ease); }
  .agents .cell[aria-expanded='true'] :global(svg) { transform: rotate(90deg); }
  .agents > li.editing { display: block; padding: var(--s2); background: var(--bg); }
  .agents .editor { padding: var(--s3); }
</style>
