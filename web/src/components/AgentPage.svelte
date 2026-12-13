<script lang="ts">
  // One agent: a header (name, state and version, Run now, Pause/Resume) over five tabs, each deep-linkable as
  // #/settings/agents/<id>/<tab>. Profile and Access edit one draft, owned here and saved together: each
  // save is a new version, a rename too, and a sticky bar says so while there are unsaved changes. Tokens, Runs
  // and Versions act at once; its memories are on User & Memory, filtered to it. Authorship is stored by id, so a
  // rename shows on everything the agent wrote. Pause is the kill switch: every token of the agent stops at its next
  // request, and so does a run in progress. Run now is an action, not a version; loam wakes its orchestrator, which
  // starts the run within seconds. A new agent has only the draft's two tabs.
  import { onDestroy, onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { clearanceNeeds, clearanceProblem, definitionOf, dirtyTabs, exportBlock, formOf, formProblem, modelFor, modelsPath, NO_REACH, OWN_START, privateAccounts, privateRepos,
    privateSources, privateVaults, restrictedBy, restriction, runsToday, type Agent, type LevelReach, type OwnLevels, type SkillTarget, type Version } from '../lib/agents';
  import { FreshCode } from '../lib/freshcode.svelte';
  import CodeField from './CodeField.svelte';
  import { ago } from '../lib/format';
  import { gateway } from '../lib/gateway.svelte';
  import { github } from '../lib/github.svelte';
  import { vaults } from '../lib/vaults.svelte';
  import { AGENT_TABS, DRAFT_TABS, type AgentTab } from '../lib/settings';
  import { toast } from '../lib/toasts.svelte';
  import AgentAccess from './AgentAccess.svelte';
  import AgentProfile from './AgentProfile.svelte';
  import AgentRights from './AgentRights.svelte';
  import type { RightsData } from '../lib/rights';
  import AgentVersions from './AgentVersions.svelte';
  import ApiTokens from './ApiTokens.svelte';
  import RunLog from './RunLog.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let { id, tab }: { id: number | 'new'; tab: AgentTab } = $props();
  const LABELS: Record<AgentTab, string> = { rights: 'What it can do', profile: 'Profile', access: 'Access', tokens: 'Tokens', runs: 'Runs', versions: 'Versions' };

  let item = $state<Agent | null>(null);
  let form = $state(formOf());
  let versions = $state<Version[]>([]);
  let skills = $state<SkillTarget[]>([]); // your skill library, for the Access tab's Skills and the Versions tab's names
  let today = $state(0);
  let busy = $state('');
  let formEl = $state<HTMLFormElement>();
  // The models the agent's provider offers that it can run (GET /providers/{kind}/models: lib/agents modelsPath), asked
  // once it runs on one that lists them, and again when that changes, or its ChatGPT runtime does.
  let offered = $state<string[] | null>(null);
  let offeredFor = $state<string | null>(null); // the list asked for: offered and offeredError answer for it
  let own = $state<OwnLevels>(OWN_START); // loam's own levels (GET /levels): what its scopes need (ADR 0066)
  let reach = $state<LevelReach>(NO_REACH); // calendars all goals reads, and whether a profile is held (GET /levels/reach)
  const gate = new FreshCode(); // a change of its clearance takes the 6-digit code, either way (ADR 0066)
  const restoreGate = new FreshCode(); // and so does restoring a version at another clearance
  let restoring = $state<Version | null>(null);
  let offeredError = $state('');
  let flowing = $state(false); // What it can do's flow is open: it has its own Save, so the bar below steps aside

  const isNew = $derived(id === 'new');
  const tabs = $derived(isNew ? DRAFT_TABS : AGENT_TABS);
  const current = $derived(tabs.includes(tab) ? tab : 'profile');
  const draft = $derived(definitionOf(form));
  const changed = $derived(item ? dirtyTabs(form, item) : []);
  // What the draft reads, each with its level, against its clearance (ADR 0066): one above it can't be saved.
  const needs = $derived(clearanceNeeds(draft, { accounts: gateway.accounts, vaults: vaults.list, repos: github.repos, own, calendars: reach.calendars },
    item?.id ?? null));
  const problem = $derived(formProblem(form) || clearanceProblem(form.name, form.clearance, needs));
  const privates = $derived(privateAccounts(form.grants, gateway.accounts, item?.id ?? null));
  const privateNotes = $derived(privateVaults(form.vaultGrants, vaults.list));
  const privateCode = $derived(privateRepos(form.githubGrants, github.repos));
  const reads = $derived([...privateSources(draft.scopes, own), ...[...privates, ...privateNotes, ...privateCode].map((x) => x.name)]); // what it reads above standard, briefly
  const restricted = $derived(restriction(form.name, draft.scopes, privates, privateNotes, privateCode, own));
  const cap = $derived(item ? runsToday(today, item.max_runs_per_day) : null);
  // What What it can do judges rights against (lib/rights): the same data the Access tab uses.
  const rightsData = $derived<RightsData>({ accounts: gateway.accounts, vaults: vaults.list, github: { accounts: github.accounts, repos: github.repos }, own,
    calendars: reach.calendars, profileHeld: reach.profile_held });
  // The export follows the saved grants, not the draft's (loam exports what's saved).
  const exportBlocked = $derived(item ? exportBlock(item.name, restrictedBy(item.scopes, privateAccounts(item.grants, gateway.accounts, item.id),
    privateVaults(item.vault_grants ?? [], vaults.list), privateRepos(item.github_grants ?? [], github.repos), own), item.clearance) : '');

  async function loadModels() {
    const path = modelsPath(form);
    if (!path) return;
    [offeredFor, offered, offeredError] = [path, null, ''];
    try {
      const models = (await api.get<{ models: string[] }>(path)).models;
      if (offeredFor === path) offered = models; // else what it runs on changed meanwhile: its own answer counts
    } catch (err) {
      if (offeredFor === path) offeredError = err instanceof HttpError ? err.message : 'Couldn’t ask which models it offers';
    }
  }
  $effect(() => {
    const path = modelsPath(form);
    if (!path) return;
    if (offeredFor !== path) void loadModels();
    else if (offered) form.model = modelFor(offered, form.model, form.runtime, item?.provider === form.provider ? item : null);
  });
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  function adopt(a: Agent) {
    item = a;
    form = formOf(a);
  }

  // A load still on its way when you leave is for a page no longer shown. It reads the id once, as `id` follows the
  // route even after the page is gone. Neither its failure nor a delete then takes you to the Agents list from where
  // you went.
  let gone = false;
  onDestroy(() => (gone = true));
  async function load() {
    if (isNew) return;
    const at = item?.id ?? id; // the agent shown (a save's or a restore's load ends after an await)
    try {
      adopt(await api.get<Agent>(`/agents/${at}`));
      versions = (await api.get<{ versions: Version[] }>(`/agents/${at}/versions`)).versions;
      today = (await api.get<{ today: number }>(`/agents/${at}/runs?limit=1`)).today;
    } catch (err) {
      if (gone) return;
      fail(err);
      location.hash = '#/settings/agents';
    }
  }
  onMount(() => {
    void load();
    void gateway.loadAccounts().catch(fail);
    void vaults.load().catch(fail);
    void github.load().catch(fail);
    void api.get<{ skills: SkillTarget[] }>('/skills').then((r) => (skills = r.skills)).catch(fail);
    void api.get<OwnLevels>('/levels').then((l) => (own = l)).catch(fail);
    void api.get<LevelReach>('/levels/reach').then((r) => (reach = r)).catch(fail);
  });

  async function run(what: string, fn: () => Promise<void>) {
    if (busy) return;
    busy = what;
    try {
      await fn();
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  // A new agent opens on its Tokens tab, even once you've left (`gone`): it can't reach loam until it has a token,
  // and a token is shown only once, there. `code`: What it can do's flow knew the server would ask for the code
  // (lib/rights codeNeeded), so the code's field was there before Save. True once saved.
  async function save(code = false): Promise<boolean> {
    let ok = false;
    await run('save', async () => {
      const body = code && !gate.asked ? { ...draft, code: gate.code } : gate.with(draft);
      try {
        if (isNew) {
          const made = await api.post<Agent>('/agents', body);
          gate.done();
          ok = true;
          location.hash = `#/settings/agents/${made.id}/tokens`;
          return;
        }
        await api.patch(`/agents/${item!.id}`, body);
        gate.done();
      } catch (err) {
        if (gate.caught(err)) return; // its clearance changed: the code's field shows in the bar below, or in the flow
        throw err;
      }
      ok = true;
      await load();
      toast(`Saved as version ${item!.version}`);
    });
    return ok;
  }
  // The visible fields get the browser's checks first; a tab without the form saves straight away.
  const submit = () => (formEl ? formEl.requestSubmit() : void save());

  // Pause, Resume and Run now aren't versions: the draft stays as it is.
  const setState = (state: Agent['state']) => run('state', async () => {
    item = await api.patch<Agent>(`/agents/${item!.id}`, { state });
    toast(state === 'paused' ? `${item.name} is paused; its tokens stop working now` : `${item.name} is enabled again`);
  });
  const runNow = () => run('run-now', async () => {
    item = await api.post<Agent>(`/agents/${item!.id}/run-now`);
    toast(`${item.name} starts once the orchestrator picks it up`);
  });
  const restore = (v: Version) => run('restore', async () => {
    try {
      await api.post(`/agents/${item!.id}/versions/${v.version}/restore`, restoreGate.with({}));
      [restoring] = [null];
      restoreGate.done();
    } catch (err) {
      if (restoreGate.caught(err)) return void (restoring = v); // at another clearance: the code's field shows above the versions
      throw err;
    }
    await load();
    toast(`Version ${v.version} restored as version ${item!.version}`);
  });
  const remove = () => run('delete', async () => {
    await api.del(`/agents/${item!.id}`);
    toast(`Deleted ${item!.name}`);
    if (!gone) location.hash = '#/settings/agents';
  });

  // Tabs: a click or the arrow keys open one; the hash is replaced, so Back leaves the agent rather than its tabs.
  const go = (t: AgentTab) => location.replace(`#/settings/agents/${id}/${t}`);
  async function onTabKey(e: KeyboardEvent) {
    const i = tabs.indexOf(current);
    const next = { ArrowRight: tabs[(i + 1) % tabs.length], ArrowLeft: tabs[(i - 1 + tabs.length) % tabs.length], Home: tabs[0], End: tabs.at(-1)! }[e.key];
    if (!next) return;
    e.preventDefault();
    go(next);
    await tick();
    document.getElementById(`tab-${next}`)?.focus();
  }

</script>

<SettingsHead title={item?.name ?? 'New agent'} parent={{ href: '#/settings/agents', label: 'Agents' }}>
  {#snippet meta()}
    {#if item}<span class="status" class:paused={item.state === 'paused'}>{item.state === 'paused' ? 'Paused' : 'Enabled'} · v{item.version}</span>{/if}
  {/snippet}
  {#if item}
    {#if item.state !== 'paused'}
      <button class="btn" onclick={runNow} disabled={!!busy || !!item.run_requested_at || !!cap?.capped}
        title={cap?.capped ? `${cap.label}: it runs again tomorrow` : item.run_requested_at ? `Requested ${ago(item.run_requested_at)}; the orchestrator starts it` : `Run ${item.name} once, as soon as the orchestrator picks it up`}>
        {item.run_requested_at ? 'Run requested' : 'Run now'}
      </button>
      <button class="btn" onclick={() => setState('paused')} disabled={!!busy} title="Every token of {item.name} stops working at its next request">Pause</button>
    {:else}
      <button class="btn" onclick={() => setState('enabled')} disabled={!!busy}>Resume</button>
    {/if}
  {/if}
</SettingsHead>

{#if !isNew && !item}
  <p class="muted">Loading…</p>
{:else}
  {#if item?.state === 'paused' || (reads.length && current !== 'access' && current !== 'rights')}
    <div class="notices">
      {#if item?.state === 'paused'}<p class="notice" role="status">{item.name} is paused: its tokens get “403 agent_paused” until you resume it.</p>{/if}
      {#if reads.length && current !== 'access' && current !== 'rights'}<p class="notice warn" role="status">It reads data above standard ({reads.join(', ')}): a run that has read any of it sends only to you. <a href="#/settings/agents/{id}/access">See Access</a></p>{/if}
    </div>
  {/if}

  <div class="tabs" role="tablist" aria-label="{item?.name ?? 'New agent'}" tabindex="-1" onkeydown={onTabKey}>
    {#each tabs as t (t)}
      {@const edited = (changed as AgentTab[]).includes(t)}
      <button role="tab" id="tab-{t}" aria-selected={current === t} aria-controls="agent-panel" tabindex={current === t ? 0 : -1} onclick={() => go(t)}
        aria-label={edited ? `${LABELS[t]}, unsaved changes` : undefined}>{LABELS[t]}{#if edited}<span class="dot"></span>{/if}</button>
    {/each}
  </div>

  <div class="panel" role="tabpanel" id="agent-panel" aria-labelledby="tab-{current}">
    {#if current === 'rights'}
      <AgentRights bind:form bind:flowing {item} data={rightsData} {gate} busy={!!busy} {problem} onsave={save} accessHref="#/settings/agents/{id}/access" />
    {:else if DRAFT_TABS.includes(current)}
      <form bind:this={formEl} onsubmit={(e) => { e.preventDefault(); void save(); }}>
        {#if current === 'profile'}
          <AgentProfile bind:form {item} {offered} {offeredError} {busy} {exportBlocked} dirty={changed.length > 0} onRetry={loadModels} onDelete={remove} />
        {:else}
          <AgentAccess bind:form {item} {restricted} {skills} {needs} {own} profileHeld={reach.profile_held} />
        {/if}
      </form>
    {:else if item && current === 'tokens'}
      {#key item.id}<ApiTokens agent={item} />{/key}
    {:else if item && current === 'runs'}
      <RunLog agent={item} />
    {:else if item}
      {#if restoring && restoreGate.asked}<div class="field" role="group" aria-label="Restore version {restoring.version}">
        <CodeField bind:code={restoreGate.code} said={restoreGate.asked} tries={restoreGate.tries} onenter={() => restore(restoring!)} />
        <div class="actions"><button class="btn primary" onclick={() => restore(restoring!)} disabled={!!busy}>Restore version {restoring.version}</button>
          <button class="btn" onclick={() => { restoring = null; restoreGate.done(); }}>Cancel</button></div>
      </div>{/if}
      <AgentVersions {versions} {skills} busy={!!busy} onRestore={restore} />
    {/if}
  </div>

  {#if (isNew || changed.length) && !(current === 'rights' && (flowing || isNew))}
    <div class="savebar" role="region" aria-label="Unsaved changes">
      {#if gate.asked}<div class="code"><CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={submit} /></div>{/if}
      <span class="what">
        {#if isNew}New agent · {problem || 'nothing is saved until you create it'}
        {:else}Unsaved changes · {problem || `saving stores version ${item!.version + 1}`}{/if}
      </span>
      <span class="acts">
        {#if isNew}
          <a class="btn quiet" href="#/settings/agents">Cancel</a>
          <button class="btn primary" onclick={submit} disabled={!!busy || !!problem}>Create</button>
        {:else}
          <button class="btn quiet" onclick={() => (form = formOf(item!))} disabled={!!busy}>Discard</button>
          <button class="btn primary" onclick={submit} disabled={!!busy || !!problem}>Save</button>
        {/if}
      </span>
    </div>
  {/if}
{/if}

<style>
  .status { display: inline-flex; align-items: center; gap: 6px; height: 22px; padding: 0 var(--s2); border: 1px solid var(--line-strong); border-radius: 11px; font-size: var(--fs-xs); font-weight: 500; color: var(--ink-2); white-space: nowrap; }
  .status::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--accent); }
  .status.paused::before { background: none; box-shadow: inset 0 0 0 1.5px var(--ink-3); }
  .notices { display: grid; gap: var(--s2); margin: calc(-1 * var(--s4)) 0 var(--s5); }
  .notice a { color: inherit; font-weight: 600; text-underline-offset: 2px; }

  /* Underline tabs that stay in view while the page scrolls under them. */
  .tabs { position: sticky; top: 0; z-index: 2; display: flex; gap: var(--s5); margin-bottom: var(--s6); border-bottom: 1px solid var(--line); background: var(--bg); overflow-x: auto; scrollbar-width: none; }
  .tabs button { position: relative; flex: none; display: inline-flex; align-items: center; gap: 6px; height: 44px; padding: 0; border: 0; background: none; color: var(--ink-2); font-weight: 500; }
  .tabs button:hover { color: var(--ink); }
  .tabs button[aria-selected='true'] { color: var(--ink); font-weight: 600; box-shadow: inset 0 -2px 0 var(--accent); }
  .tabs button:focus-visible { outline-offset: -2px; }
  @media (max-width: 480px) { .tabs { gap: var(--s4); } }
  .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); }


  /* In the flow at the page's end, so it never covers the last field; sticky, so it's in view while there's something to save. */
  .savebar { position: sticky; bottom: 0; z-index: 2; display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; margin-top: var(--s6); padding: var(--s3) 0; border-top: 1px solid var(--line-strong); background: var(--bg); }
  .savebar .what { flex: 1 1 auto; font-size: var(--fs-sm); color: var(--ink-2); }
  .acts { display: flex; gap: var(--s2); margin-left: auto; }
  .acts a.btn { text-decoration: none; }
  .savebar .code { flex-basis: 100%; }
</style>
