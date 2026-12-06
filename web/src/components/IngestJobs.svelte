<script lang="ts">
  // Settings → Agents → Ingest jobs: which notes the curator files. Each job names the one agent that runs it, its
  // vaults, the path patterns that are sources there and the vault each one is filed in; a recurring task names a job,
  // and only you change one. A job may also take the Reader's articles (Add to knowledge), naming the one vault
  // they're filed in; one job at most does.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { toast } from '../lib/toasts.svelte';

  type Source = { vault_id: number; patterns: string[]; target_vault_id: number };
  type Job = { id: number; name: string; agent_id: number; sources: Source[]; cap: number; since: string | null; reader_vault_id: number | null };
  type Row = { vault_id: number; patterns: string; target_vault_id: number };
  type Draft = { id: number | null; name: string; agent_id: number; cap: number; since: string; sources: Row[]; reader_vault_id: number | null };

  let vaults = $state<{ id: number; name: string }[]>([]);
  let agents = $state<{ id: number; name: string }[]>([]);
  let drafts = $state<Draft[] | null>(null);
  let deleting = $state<number | null>(null);

  const draft = (j: Job): Draft => ({ id: j.id, name: j.name, agent_id: j.agent_id, cap: j.cap, since: j.since ?? '', reader_vault_id: j.reader_vault_id,
    sources: j.sources.map((s) => ({ ...s, patterns: s.patterns.join(' ') })) });
  const row = (): Row => ({ vault_id: vaults[0]?.id ?? 0, patterns: 'Daily/**', target_vault_id: vaults[0]?.id ?? 0 });
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const load = async () => (drafts = (await api.get<{ jobs: Job[] }>('/ingest/jobs')).jobs.map(draft));

  onMount(() => void Promise.all([api.get<{ vaults: { id: number; name: string }[] }>('/vaults').then((r) => (vaults = r.vaults)),
    api.get<{ agents: { id: number; name: string }[] }>('/agents').then((r) => (agents = r.agents)), load()])
    .catch(() => toast('Couldn’t load the ingest jobs', { tone: 'error' })));

  async function save(d: Draft) {
    const body = { name: d.name.trim(), agent_id: d.agent_id, cap: d.cap, since: d.since || null, reader_vault_id: d.reader_vault_id,
      sources: d.sources.map((s) => ({ ...s, patterns: s.patterns.split(/\s+/).filter(Boolean) })) };
    try {
      const saved = d.id === null ? await api.post<Job>('/ingest/jobs', body) : await api.put<Job>(`/ingest/jobs/${d.id}`, body);
      Object.assign(d, draft(saved));
      toast(`Saved ${saved.name}`);
    } catch (err) {
      fail(err);
    }
  }

  async function remove(d: Draft) {
    deleting = null;
    try {
      if (d.id !== null) await api.del(`/ingest/jobs/${d.id}`);
      drafts = drafts!.filter((x) => x !== d);
    } catch (err) {
      fail(err);
    }
  }
</script>

<section aria-labelledby="ingest-h">
  <div class="head">
    <h2 id="ingest-h">Ingest jobs</h2>
    <button class="btn" disabled={!vaults.length || !agents.length || drafts === null}
      onclick={() => drafts!.push({ id: null, name: '', agent_id: agents[0].id, cap: 10, since: new Date().toISOString().slice(0, 10), reader_vault_id: null, sources: [row()] })}>New job</button>
  </div>
  <p class="lead">Which notes the curator files: a job’s sources are the notes its patterns match, filed into the vault beside them. A task names the job; only you change one.</p>
  {#if drafts === null}
    <p class="muted">Loading…</p>
  {:else if !drafts.length}
    <p class="empty muted">{!vaults.length ? 'Connect a vault first (Sources).' : !agents.length ? 'Create the agent that runs it first.' : 'No jobs yet.'}</p>
  {:else}
    {#each drafts as d, i (d.id ?? `new-${i}`)}
      <form class="job" aria-label={d.id === null ? 'New job' : `Job ${d.name}`} onsubmit={(e) => { e.preventDefault(); void save(d); }}>
        <div class="line">
          <label class="field"><span>Name</span><input class="input mono" bind:value={d.name} placeholder="daily" required pattern="[a-z0-9][a-z0-9\-]*" maxlength="40" aria-label="Job name" /></label>
          <label class="field"><span>Run by</span><select class="input" bind:value={d.agent_id} aria-label="Run by">
            {#if !agents.some((a) => a.id === d.agent_id)}<option value={d.agent_id} disabled>(deleted agent)</option>{/if}
            {#each agents as a (a.id)}<option value={a.id}>{a.name}</option>{/each}</select></label>
          <label class="field"><span>Sources a run</span><input class="input" type="number" min="1" max="50" bind:value={d.cap} aria-label="Sources a run" /></label>
          <label class="field"><span>Changed since</span><input class="input" type="date" bind:value={d.since} aria-label="Changed since" /></label>
        </div>
        {#each d.sources as s, k (k)}
          <div class="source">
            <select class="input" bind:value={s.vault_id} aria-label="Source vault">{#each vaults as v (v.id)}<option value={v.id}>{v.name}</option>{/each}</select>
            <input class="input mono" bind:value={s.patterns} placeholder="Daily/** Inputs/**" required aria-label="Patterns" spellcheck="false" />
            <span class="muted">into</span>
            <select class="input" bind:value={s.target_vault_id} aria-label="Filed into">{#each vaults as v (v.id)}<option value={v.id}>{v.name}</option>{/each}</select>
            <button type="button" class="btn quiet" disabled={d.sources.length === 1} onclick={() => d.sources.splice(k, 1)}>Remove</button>
          </div>
        {/each}
        <label class="field"><span>Articles from the Reader</span><select class="input" bind:value={d.reader_vault_id} aria-label="Articles from the Reader">
          <option value={null}>Not this job</option>
          {#each vaults as v (v.id)}<option value={v.id}>Filed into {v.name}</option>{/each}</select></label>
        <div class="actions">
          <button type="button" class="btn quiet" onclick={() => d.sources.push(row())}>Add a vault</button>
          <span class="grow"></span>
          {#if deleting === i}
            <span class="muted">Delete {d.name || 'it'} and its ledger?</span>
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
  <p class="hint muted">Patterns are separated by spaces; <code>**</code> is any folders. Notes changed before the day aren’t sources. Only the agent that runs a job reads its sources.
    A vault without a tag (Meetings) files each meeting into the vault its own tags name; tagged with both or neither, into the vault you choose here: make that your private personal vault, so such a meeting never lands in your work repository.
    One job at most can take the Reader’s articles (Add to knowledge); its agent needs your Reading permission. What it files from them is a note in that vault, readable by every agent with a grant on it: choose a vault where that’s fine, never one a less trusted agent reads.
    To move them to another job, turn them off on this one first: that empties the queue, so add what was waiting again.</p>
</section>

<style>
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .empty { padding: var(--s3) 0; border-top: 1px solid var(--line); }
  .job { display: grid; gap: var(--s3); padding: var(--s4) 0; border-top: 1px solid var(--line); }
  .line { display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 1.4fr); gap: var(--s3); }
  .field { display: grid; gap: 4px; font-size: var(--fs-sm); color: var(--ink-2); min-width: 0; }
  .source { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr) auto minmax(0, 1fr) auto; gap: var(--s2); align-items: center; }
  .actions { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .grow { flex: 1; }
  .hint { font-size: var(--fs-xs); margin: var(--s2) 0 0; }
  code { font-family: var(--mono); }
  @media (max-width: 600px) {
    .line { grid-template-columns: 1fr 1fr; }
    .line > :first-child, .line > :nth-child(2) { grid-column: 1 / -1; }
    .source { grid-template-columns: 1fr auto 1fr; }
    .source > :global(:nth-child(2)) { grid-column: 1 / -1; grid-row: 1; }
  }
</style>
