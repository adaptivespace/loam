<script lang="ts">
  // Settings → Agents: the list. Each row opens the agent's page, with its profile, access, tokens, runs
  // and versions. Under the list, your chief of staff (ADR 0039): the agent a soul's {{chief_of_staff}} names, and a
  // warning while a soul names it and none is picked. An agent whose runtime loam's agent runner wasn't built with
  // is marked, and a warning under the list says why its runs are refused and the command that adds it, as loam words
  // it (GET /agents' not_built). Below it, the ingest jobs the curator files notes by, the
  // lint jobs it looks a vault over by, and the orchestrator tokens: the orchestrator's credential for starting runs.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { access, CHIEF_OF_STAFF, RUNTIMES, type Agent } from '../lib/agents';
  import { agentStore } from '../lib/agentstore.svelte';
  import { toast } from '../lib/toasts.svelte';
  import ApiTokens from './ApiTokens.svelte';
  import Icon from './Icon.svelte';
  import IngestJobs from './IngestJobs.svelte';
  import LintJobs from './LintJobs.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let agents = $state<Agent[] | null>(null);
  let chief = $state<number | null>(null);
  let notBuilt = $state<Record<string, string>>({});
  // The board's @name list follows too, so a new or renamed agent can be assigned without a reload.
  onMount(() => void api.get<{ agents: Agent[]; chief_of_staff_id: number | null; not_built: Record<string, string> }>('/agents')
    .then((r) => { agents = agentStore.list = r.agents; chief = r.chief_of_staff_id; notBuilt = r.not_built; })
    .catch(() => toast('Couldn’t load agents', { tone: 'error' })));
  const unnamed = $derived(chief === null ? (agents ?? []).filter((a) => a.soul_md.includes(CHIEF_OF_STAFF)).map((a) => a.name) : []);
  async function pick(value: string) {
    const was = chief;
    chief = value === '' ? null : Number(value);
    try {
      chief = (await api.put<{ chief_of_staff_id: number | null }>('/agents/chief-of-staff', { agent_id: chief })).chief_of_staff_id;
    } catch {
      chief = was;
      toast('Couldn’t save your chief of staff', { tone: 'error' });
    }
  }
  const runtime = (a: Agent) => `${RUNTIMES.find(([r]) => r === a.runtime)?.[1] ?? a.runtime}${a.model ? ` · ${a.model}` : ''}`;
</script>

<section aria-labelledby="agents-h">
  <SettingsHead id="agents-h" title="Agents" lead="Who may act in loam, and what each may do; each agent’s tokens are issued on its page.">
    <a class="btn" href="#/settings/agents/new"><Icon name="plus" size={15} />New agent</a>
  </SettingsHead>
  {#if agents === null}
    <p class="muted">Loading…</p>
  {:else if !agents.length}
    <p class="empty">No agents yet. Your agents can’t reach loam until you create one and issue it a token.</p>
  {:else}
    <ul class="list">
      {#each agents as a (a.id)}
        <li>
          <a class="row" href="#/settings/agents/{a.id}">
            <span class="name">{a.name}{#if a.state === 'paused'}<span class="pill">Paused</span>{/if}{#if notBuilt[a.id]}<span class="pill warn">Not in the runner</span>{/if}</span>
            <span class="desc">{a.description || runtime(a)}</span>
            <span class="access">{access(a.scopes)}</span>
            <Icon name="caret" size={16} />
          </a>
        </li>
      {/each}
    </ul>
    {#each agents.filter((a) => notBuilt[a.id]) as a (a.id)}<p class="notice warn runner" role="status">{a.name}: {notBuilt[a.id]}</p>{/each}
    <div class="chief">
      <label for="chief-of-staff">Chief of staff</label>
      <select id="chief-of-staff" class="input" value={chief === null ? '' : String(chief)} onchange={(e) => pick(e.currentTarget.value)}>
        <option value="">None</option>
        {#each agents as a (a.id)}<option value={String(a.id)}>{a.name}</option>{/each}
      </select>
      <span class="hint">The agent your workers report to: a soul’s {CHIEF_OF_STAFF} becomes its name when a run starts.</span>
      {#if unnamed.length}<p class="notice warn" role="status">{unnamed.join(', ')} report{unnamed.length === 1 ? 's' : ''} to your chief of staff, and none is picked: {unnamed.length === 1 ? 'its reports are' : 'their reports are'} refused until you pick one.</p>{/if}
    </div>
  {/if}

  <div class="below"><IngestJobs /></div>
  <div class="below"><LintJobs /></div>
  <div class="below"><ApiTokens /></div>
</section>

<style>
  .list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .row { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; grid-template-areas: 'name access caret' 'desc desc caret'; column-gap: var(--s3); align-items: center; min-height: 56px; padding: var(--s2) var(--s2); border-bottom: 1px solid var(--line); color: var(--ink); text-decoration: none; }
  .row:hover { background: var(--hover); }
  .row > :global(:last-child) { grid-area: caret; color: var(--ink-3); }
  .name { grid-area: name; font-weight: 600; display: flex; align-items: center; gap: var(--s2); overflow-wrap: anywhere; }
  .pill { font-size: var(--fs-xs); font-weight: 500; color: var(--ink-2); padding: 0 6px; border: 1px solid var(--line-strong); border-radius: 9px; }
  .pill.warn { color: var(--warn); border-color: var(--warn); }
  .runner { margin-top: var(--s3); overflow-wrap: anywhere; }
  .desc { grid-area: desc; font-size: var(--fs-xs); color: var(--ink-3); }
  .access { grid-area: access; font-size: var(--fs-sm); color: var(--ink-2); text-align: right; }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  .below { margin-top: var(--s7); }
  .chief { display: grid; gap: 6px; margin-top: var(--s4); max-width: 420px; }
  .chief > label { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .hint { font-size: var(--fs-xs); color: var(--ink-3); }
  @media (max-width: 480px) {
    .row { grid-template-areas: 'name name caret' 'desc desc caret' 'access access caret'; }
    .access { text-align: left; font-size: var(--fs-xs); }
  }
</style>
