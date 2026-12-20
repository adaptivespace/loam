<script lang="ts">
  // Settings → Agents → Lint jobs: which vault the curator lints weekly, and which agent does. One job per vault;
  // its problems are the notes in the vault's lint paths (Settings → Sources), as that agent may read them. A recurring
  // task names the vault; only you change a job.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { toast } from '../lib/toasts.svelte';

  type Job = { id: number; vault_id: number; agent_id: number; cap: number };
  type Draft = { id: number | null; vault_id: number; agent_id: number; cap: number };

  let vaults = $state<{ id: number; name: string }[]>([]);
  let agents = $state<{ id: number; name: string }[]>([]);
  let drafts = $state<Draft[] | null>(null);
  let deleting = $state<number | null>(null);

  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const vaultName = (id: number) => vaults.find((v) => v.id === id)?.name ?? `vault ${id}`;
  const load = async () => (drafts = (await api.get<{ jobs: Job[] }>('/lint/jobs')).jobs.map((j) => ({ ...j })));

  onMount(() => void Promise.all([api.get<{ vaults: { id: number; name: string }[] }>('/vaults').then((r) => (vaults = r.vaults)),
    api.get<{ agents: { id: number; name: string }[] }>('/agents').then((r) => (agents = r.agents)), load()])
    .catch(() => toast('Couldn’t load the lint jobs', { tone: 'error' })));

  async function save(d: Draft) {
    const body = { vault_id: d.vault_id, agent_id: d.agent_id, cap: d.cap };
    try {
      const saved = d.id === null ? await api.post<Job>('/lint/jobs', body) : await api.put<Job>(`/lint/jobs/${d.id}`, body);
      Object.assign(d, saved);
      toast(`Saved the lint of ${vaultName(saved.vault_id)}`);
    } catch (err) {
      fail(err);
    }
  }

  async function remove(d: Draft) {
    deleting = null;
    try {
      if (d.id !== null) await api.del(`/lint/jobs/${d.id}`);
      drafts = drafts!.filter((x) => x !== d);
    } catch (err) {
      fail(err);
    }
  }
</script>

<section aria-labelledby="lint-h">
  <div class="head">
    <h2 id="lint-h">Lint jobs</h2>
    <button class="btn" disabled={!vaults.length || !agents.length || drafts === null}
      onclick={() => drafts!.push({ id: null, vault_id: (vaults.find((v) => !drafts!.some((d) => d.vault_id === v.id)) ?? vaults[0]).id, agent_id: agents[0].id, cap: 20 })}>New lint job</button>
  </div>
  <p class="lead">Which vault the curator looks over as a whole: broken links, notes nothing links to or the index misses, notes out of shape, and candidates for links its text could have, duplicates and stale notes. A task names the vault; only you change a job.</p>
  {#if drafts === null}
    <p class="muted">Loading…</p>
  {:else if !drafts.length}
    <p class="empty muted">{!vaults.length ? 'Connect a vault first (Sources).' : !agents.length ? 'Create the agent that runs it first.' : 'No lint jobs yet.'}</p>
  {:else}
    {#each drafts as d, i (d.id ?? `new-${i}`)}
      <form class="job" aria-label={d.id === null ? 'New lint job' : `Lint job ${vaultName(d.vault_id)}`} onsubmit={(e) => { e.preventDefault(); void save(d); }}>
        <div class="line">
          <label class="field"><span>Vault</span><select class="input" bind:value={d.vault_id} aria-label="Vault">
            {#each vaults as v (v.id)}<option value={v.id}>{v.name}</option>{/each}</select></label>
          <label class="field"><span>Run by</span><select class="input" bind:value={d.agent_id} aria-label="Run by">
            {#if !agents.some((a) => a.id === d.agent_id)}<option value={d.agent_id} disabled>(deleted agent)</option>{/if}
            {#each agents as a (a.id)}<option value={a.id}>{a.name}</option>{/each}</select></label>
          <label class="field"><span>Problems a run</span><input class="input" type="number" min="1" max="100" bind:value={d.cap} aria-label="Problems a run" /></label>
        </div>
        <div class="actions">
          <span class="grow"></span>
          {#if deleting === i}
            <span class="muted">Delete this lint job and its ledger?</span>
            <button type="button" class="btn quiet" onclick={() => (deleting = null)}>Cancel</button>
            <button type="button" class="btn quiet danger" onclick={() => remove(d)}>Delete</button>
          {:else}
            <button type="button" class="btn quiet danger" onclick={() => (deleting = i)}>Delete</button>
            <button class="btn primary">Save</button>
          {/if}
        </div>
      </form>
    {/each}
  {/if}
  <p class="hint muted">Only the notes in the vault’s lint paths are looked at (Settings → Sources), never its hidden ones. Its agent needs a grant on the vault. A stale note is one not updated in 180 days that a source of an ingest job filing into the vault, from the last 90 days, names.</p>
</section>

<style>
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .empty { padding: var(--s3) 0; border-top: 1px solid var(--line); }
  .job { display: grid; gap: var(--s3); padding: var(--s4) 0; border-top: 1px solid var(--line); }
  .line { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1.4fr) minmax(0, 1fr); gap: var(--s3); }
  .field { display: grid; gap: 4px; font-size: var(--fs-sm); color: var(--ink-2); min-width: 0; }
  .actions { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .grow { flex: 1; }
  .hint { font-size: var(--fs-xs); margin: var(--s2) 0 0; }
  @media (max-width: 600px) {
    .line { grid-template-columns: 1fr 1fr; }
    .line > :first-child { grid-column: 1 / -1; }
  }
</style>
