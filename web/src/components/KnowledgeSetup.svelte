<script lang="ts">
  // Add to knowledge's guided setup (#59), over the Reader when Add to knowledge wouldn't be filed: a native modal
  // <dialog> (the page behind inert, Esc closes it and nothing is made), full screen on a phone. Its steps are only those
  // GET /reading/knowledge/setup still finds missing (lib/knowledgesetup), each in plain words and confirmed with
  // Continue before the next: where your reading goes, which notes the curator files too, your curator (a new one from
  // the soul loam ships, in the agent page's own Profile editor, or an agent you have), what it may do (the agent page's
  // RightsSummary, what widens marked), your chief of staff, when it runs, then Check and set up: one POST that makes it
  // all or nothing and queues the article. Something only Settings can fix (a paused agent, a read-only vault) is said
  // first, and then there's nothing to set up here. The server's answers, each in words: the code asked (CodeField, as
  // every clearance change), `setup_changed` (what changed, and the steps again from the setup as it is now),
  // `setup_incomplete` (what's left, to change in Settings), a 404 (the setup read again: in place, and the article
  // deleted meanwhile, it says so), and any other (Try again is safe, the setup is kept).
  // Never replaces anything: a curator, soul, skill or task you have is kept, as the server keeps it.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { formOf, LEVEL_MEANS, LEVEL_NAMES, modelFor, NEW_AGENT, onChatGPT, OWN_START, SOURCE_LEVELS, NO_REACH,
    type Agent, type LevelReach, type OwnLevels, type Runtime, type SourceLevel, type VaultTarget } from '../lib/agents';
  import { agentStore } from '../lib/agentstore.svelte';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { gateway } from '../lib/gateway.svelte';
  import { github } from '../lib/github.svelte';
  import { bind } from '../lib/keys';
  import { blockers, bodyOf, changes, clockIn, DAY_WORDS, linterOf, madeAfter, needed, patternsOf, raiseTo, scheduled, stepsFor, tasksMade,
    leavable, waiting, widened, type LintJob, type Read, type Status, type StepName } from '../lib/knowledgesetup';
  import type { KnowledgeState } from '../lib/reading';
  import { DAYS } from '../lib/recur';
  import { listed, rightsDiff, rightsOf, rightsSummary, type Rights, type RightsData } from '../lib/rights';
  import { vaults } from '../lib/vaults.svelte';
  import type { Day } from '../lib/store.svelte';
  import AgentProfile from './AgentProfile.svelte';
  import CodeField from './CodeField.svelte';
  import RightsSummary from './RightsSummary.svelte';

  /** docId and reason: the article Add to knowledge was clicked on, queued once it's set up. onclose: closed, nothing
   *  more made; ondone: set up, back to the article with where it stands now. */
  let { docId, reason, onclose, ondone }: { docId: string; reason: string; onclose: () => void; ondone: (k: KnowledgeState | null) => void } = $props();

  type Vault = VaultTarget & { lint_paths: string[] }; // GET /vaults says where agents' notes go too
  const uid = $props.id();
  let dialog = $state<HTMLDialogElement>();
  let heading = $state<HTMLElement>();
  let st = $state<Status | null>(null); // the setup the steps are built from
  let lintJobs = $state<LintJob[]>([]); // before there's a job, who runs the vault's lint (GET /lint/jobs)
  let at = $state(0);
  let incomplete = $state(false); // Set it up said what only Settings can fix: nothing to try again here
  let loadError = $state('');
  let busy = $state(false);
  let problem = $state<string[]>([]); // what the last Set it up said, in words
  let changed = $state<string[]>([]); // what changed meanwhile (409 setup_changed)
  let done = $state<string | null>(null); // set up: what the last screen says
  let zone = $state('');
  let own = $state<OwnLevels>(OWN_START);
  let reach = $state<LevelReach>(NO_REACH);
  const gate = new FreshCode();
  let result: KnowledgeState | null = null; // set up: the article as the setup queued it
  // A new curator on ChatGPT: the models your plan offers, as the agent page asks for them (AgentPage.svelte).
  let offered = $state<string[] | null>(null);
  let offeredError = $state('');
  let askedFor: Runtime | null = null;

  // The draft: what each step chose.
  let vaultId = $state<number | null>(null);
  let folder = $state('knowledge/');
  let picked = $state<Record<number, { on: boolean; patterns: string }>>({});
  let mode = $state<'new' | 'have'>('new');
  let form = $state({ ...formOf(), name: 'Curator', description: 'Files your reading and notes into your knowledge vault' });
  let haveId = $state<number | null>(null);
  let clearanceChoice = $state<SourceLevel | null>(null);
  let chiefId = $state<number | null>(null);
  let when = $state({ filing: '21:00', lintDay: 'sun' as Day, lint: '20:00' });

  const list = $derived(vaults.list as Vault[]);
  const stuck = $derived(st ? blockers(st) : []);
  const target = $derived(st?.job && st.vault ? st.vault.id : vaultId); // the vault your reading goes to
  const targetVault = $derived(list.find((v) => v.id === target) ?? null);
  const kept = $derived(st?.vault && st.vault.id === target ? st.vault.lint_paths : targetVault?.lint_paths ?? []);
  const sources = $derived(st?.job ? st.job.sources : Object.entries(picked).filter(([, p]) => p.on && patternsOf(p.patterns).length)
    .map(([id, p]) => ({ vault_id: Number(id), patterns: patternsOf(p.patterns), target_vault_id: target ?? 0 })));
  // The curator: the job's live agent, else the one you pick, else a new one (null).
  const existing = $derived<Agent | null>(st?.agent ? agentStore.list.find((a) => a.id === st!.agent!.id) ?? null
    : mode === 'have' ? agentStore.list.find((a) => a.id === haveId) ?? null : null);
  const made = $derived(st ? tasksMade(st, linterOf(lintJobs, targetVault, agentStore.list), existing?.id ?? null) : { filing: false, lint: false });
  const steps = $derived(st ? stepsFor(st, made.lint) : []);
  const step = $derived(steps[at]);
  const name = $derived(st?.agent?.name ?? existing?.name ?? (form.name.trim() || 'Your curator'));
  const taken = $derived(!st?.agent && mode === 'new' && agentStore.list.some((a) => a.name.toLowerCase() === form.name.trim().toLowerCase()));
  const need = $derived(needed(sources, target));
  const start = $derived<SourceLevel>(existing?.clearance ?? NEW_AGENT);
  const vaultName = (id: number | null) => list.find((v) => v.id === id)?.name ?? 'the vault';
  // Its clearance: its own (a new one's, restricted) unless you raise it; never raised for you, nor lowered here.
  const clearance = $derived(clearanceChoice && SOURCE_LEVELS.indexOf(clearanceChoice) >= SOURCE_LEVELS.indexOf(start) ? clearanceChoice : start);
  const levelOf = (id: number): SourceLevel => list.find((v) => v.id === id)?.source_level ?? 'standard';
  // What it reads, each at its level, and what of it would wait at this clearance (the server's `held` and `source_clearance`).
  const reads = $derived<Read[]>([{ what: 'the articles you add', level: own.reading, vaultId: null, source: false },
    ...(target === null ? [] : [{ what: `the notes in ${vaultName(target)}`, level: levelOf(target), vaultId: target, source: false }]),
    ...[...new Set(sources.map((x) => x.vault_id))].filter((v) => v !== target).map((v) => ({ what: `the notes from ${vaultName(v)}`, level: levelOf(v), vaultId: v, source: true }))]);
  const waits = $derived(waiting(reads, clearance));
  const before = $derived<Rights | null>(existing ? rightsOf(existing) : null);
  const after = $derived<Rights>(before
    ? { ...before, scopes: before.scopes.includes('reading') ? before.scopes : [...before.scopes, 'reading'], vault_grants: widened(before.vault_grants, need), clearance }
    : { scopes: ['assigned', 'write', 'reading'], grants: [], vault_grants: widened([], need), github_grants: [], clearance });
  const data = $derived<RightsData>({ accounts: gateway.accounts, vaults: list, github: { accounts: github.accounts, repos: github.repos }, own,
    calendars: reach.calendars, profileHeld: reach.profile_held });
  const summary = $derived(rightsSummary(after, data, existing?.id ?? null, name));
  const diff = $derived(before && existing ? rightsDiff(before, after, data, existing.id) : null);
  const writes = $derived([...need].filter(([, l]) => l === 'write').map(([v]) => vaultName(v)));
  const chiefs = $derived(agentStore.list.filter((a) => a.id !== existing?.id));

  async function loadModels() {
    const runtime = form.runtime;
    [askedFor, offered, offeredError] = [runtime, null, ''];
    try {
      const models = (await api.get<{ models: string[] }>(`/providers/chatgpt/models?runtime=${runtime}`)).models;
      if (askedFor === runtime) [offered, form.model] = [models, modelFor(models, form.model, runtime, null)];
    } catch (err) {
      if (askedFor === runtime) offeredError = err instanceof HttpError ? err.message : 'Couldn’t ask ChatGPT which models it offers';
    }
  }
  $effect(() => {
    if (onChatGPT(form.runtime) && askedFor !== form.runtime) void loadModels();
  });

  const TITLES: Record<StepName, string> = {
    where: 'Where your reading goes', notes: 'Which notes the curator files too', curator: 'Your curator', access: 'What it may do',
    chief: 'Your chief of staff', when: 'When it runs', check: 'Check and set up',
  };

  onMount(() => {
    dialog?.showModal();
    void load();
    // The Reader's keys don't reach under the dialog; Esc is the dialog's own (`cancel`).
    return bind({}, { exclusive: true, priority: 4 });
  });

  async function load() {
    try {
      const [got, z] = await Promise.all([api.get<Status>('/reading/knowledge/setup'), api.get<{ timezone: string }>('/timezone'),
        vaults.load(), agentStore.load(), api.get<OwnLevels>('/levels').then((l) => (own = l)),
        api.get<{ jobs: LintJob[] }>('/lint/jobs').then((r) => (lintJobs = r.jobs))]);
      zone = z.timezone;
      void api.get<LevelReach>('/levels/reach').then((r) => (reach = r), () => {}); // only the summary's finer words need these
      void gateway.loadAccounts().catch(() => {});
      void github.load().catch(() => {});
      form.soul = got.soul ?? '';
      const writable = list.filter((v) => v.level === 'write');
      if (writable.length === 1) vaultId = writable[0].id;
      picked = Object.fromEntries(list.map((v) => [v.id, { on: false, patterns: 'Daily/**' }]));
      begin(got);
    } catch (err) {
      loadError = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
    }
  }

  /** The steps from this status, from the first: a choice made for another curator is dropped. */
  function begin(s: Status) {
    st = s;
    at = 0;
    clearanceChoice = null;
    incomplete = false;
    if (s.agent) [mode, haveId] = ['new', null];
    void focusHeading();
  }

  async function focusHeading() {
    await tick();
    heading?.focus();
  }

  function go(by: number) {
    incomplete = false;
    changed = []; // said on the step it started again at
    // Your reading's own vault, ticked for its notes unless you ticked another
    if (step === 'where' && vaultId !== null && picked[vaultId] && !Object.values(picked).some((p) => p.on)) picked[vaultId].on = true;
    at = Math.min(Math.max(at + by, 0), steps.length - 1);
    problem = [];
    void focusHeading();
  }

  function close() {
    if (busy) return;
    dialog?.close();
    onclose();
  }

  /** Whether this step's choices let it go on. */
  const ready = $derived.by(() => {
    if (step === 'where') return target !== null && (kept.length > 0 || folder.trim() !== '');
    if (step === 'notes') return sources.length > 0;
    if (step === 'curator') return mode === 'have' ? existing !== null : !!form.name.trim() && !taken;
    if (step === 'access') return !waits.length; // raised, or left out: else the setup refuses it
    return true;
  });

  const body = () => gate.with(bodyOf(st!, steps, { vaultId, folder, sources, mode, haveId, clearance, start, chiefId, when,
    agent: { name: form.name, description: form.description, soul_md: form.soul, runtime: form.runtime, model: form.model } }, docId, reason));

  /** The done screen: what this setup scheduled, as the setup stands after it, and where the article is. */
  function finish(after: Status, article: string) {
    done = `${scheduled(madeAfter(made, after), when, clockIn(zone))} ${article}`;
    void focusHeading();
  }

  async function setUp() {
    if (busy) return;
    busy = true;
    problem = [];
    changed = [];
    try {
      const out = await api.post<Status & { knowledge?: KnowledgeState }>('/reading/knowledge/setup', body());
      gate.done();
      result = out.knowledge ?? null;
      busy = false;
      finish(out, result?.state === 'done' ? 'The curator already filed this article as it is.' : 'This article is queued for the curator.');
    } catch (err) {
      busy = false;
      if (gate.caught(err)) return;
      if (err instanceof HttpError && err.status === 404) {
        // The article was deleted, before the setup or after it committed: the setup as it is now says which.
        const now = await api.get<Status>('/reading/knowledge/setup').catch(() => null);
        if (now?.available) return finish(now, 'This article was deleted meanwhile, so it isn’t queued.');
      }
      if (err instanceof HttpError && err.code === 'setup_changed' && err.body?.status) {
        const now = err.body.status as Status;
        changed = changes(st!, now);
        begin({ ...now, soul: st!.soul });
      } else if (err instanceof HttpError && err.code === 'setup_incomplete') {
        problem = ((err.body?.missing as { text: string }[] | undefined) ?? []).map((i) => i.text);
        if (!problem.length) problem = [err.message];
        incomplete = true;
      } else problem = [err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection, then try again: it’s safe.'];
    }
  }
  function back() {
    dialog?.close();
    ondone(result);
  }
</script>

<dialog bind:this={dialog} class="setup" aria-modal="true" aria-labelledby="{uid}-h"
  oncancel={(e) => { e.preventDefault(); if (done) back(); else close(); }}>
  <header>
    <h2 id="{uid}-h">Set up Add to knowledge</h2>
    {#if st && !done && !stuck.length && steps.length > 1}<p class="meta">Step {at + 1} of {steps.length}</p>{/if}
  </header>

  {#if loadError}
    <p class="error" role="alert">{loadError}</p>
    <div class="row"><button type="button" class="btn quiet" onclick={close}>Close</button></div>
  {:else if !st}
    <p class="hint" role="status">Loading…</p>
  {:else if done}
    <h3 tabindex="-1" bind:this={heading}>It’s set up</h3>
    <p class="said" role="status">{done}</p>
    <div class="row end"><button type="button" class="btn primary" onclick={back}>Back to the article</button></div>
  {:else if stuck.length}
    <h3 tabindex="-1" bind:this={heading}>First, in Settings</h3>
    <p>Your knowledge setup needs these, which only you can change in Settings. Then add the article again.</p>
    <ul class="list">{#each stuck as i (i.text)}<li>{i.text}</li>{/each}</ul>
    <div class="row end"><button type="button" class="btn primary" onclick={close}>Close</button></div>
  {:else}
    <form onsubmit={(e) => { e.preventDefault(); if (step === 'check') void setUp(); else if (ready) go(1); }}>
      <h3 tabindex="-1" bind:this={heading}>{TITLES[step]}</h3>
      {#if changed.length}
        <div class="notice" role="alert"><p>Your knowledge setup changed meanwhile, so these steps are from it as it is now:</p>
          <ul class="list">{#each changed as c (c)}<li>{c}</li>{/each}</ul></div>
      {/if}

      {#if step === 'where'}
        {#if st.job && st.vault}
          <p>Your articles are filed as notes in <strong>{st.vault.name}</strong>.</p>
        {:else}
          <p>The curator files what matters in your articles as notes in one of your vaults. Every agent with access to that vault can read what’s filed there, so choose one where that’s fine.</p>
          {#if list.some((v) => v.level === 'write')}
            <label class="field"><span>Vault</span>
              <select class="input" bind:value={vaultId} required>
                {#if vaultId === null}<option value={null} disabled>Choose a vault</option>{/if}
                {#each list.filter((v) => v.level === 'write') as v (v.id)}<option value={v.id}>{v.name}</option>{/each}
              </select>
            </label>
          {:else}
            <p class="notice">loam can’t write to any of your vaults yet. Connect one, or let loam write to it, in Settings → Sources.</p>
          {/if}
        {/if}
        {#if target !== null}
          {#if kept.length}
            <p>The curator’s notes go in <code>{kept.join(', ')}</code>, as set for {vaultName(target)}.</p>
          {:else}
            <label class="field"><span>Folder for the curator’s notes</span>
              <input class="input mono" bind:value={folder} maxlength="200" required spellcheck="false" aria-describedby="{uid}-folder" />
            </label>
            <p class="hint" id="{uid}-folder">The curator writes only in this folder of {vaultName(target)}, and never deletes a note.</p>
          {/if}
        {/if}
      {:else if step === 'notes'}
        <p>Besides your articles, the curator files your own notes, such as daily or meeting notes, into {vaultName(target)}. Tick at least one vault, and say which of its folders.</p>
        <fieldset class="sources"><legend class="sr-only">Vaults whose notes it files</legend>
          {#each list.filter((v) => picked[v.id]) as v (v.id)}
            {@const p = picked[v.id]}
            <label class="tick"><input type="checkbox" bind:checked={p.on} /> Notes in {v.name}</label>
            {#if p.on}
              <label class="field indent"><span>Folders in {v.name}</span>
                <input class="input mono" bind:value={p.patterns} required spellcheck="false" aria-describedby="{uid}-pat" /></label>
            {/if}
          {/each}
        </fieldset>
        <p class="hint" id="{uid}-pat">Separated by spaces; <code>**</code> means everything below, so <code>Daily/**</code> is every note in Daily.</p>
      {:else if step === 'curator'}
        <div class="choice" role="radiogroup" aria-label="Your curator">
          <label class="tick"><input type="radio" bind:group={mode} value="new" /> A new curator</label>
          <label class="tick"><input type="radio" bind:group={mode} value="have" disabled={!agentStore.list.length} /> An agent you have</label>
        </div>
        {#if mode === 'new'}
          <p>loam’s curator, named <strong>{form.name.trim() || 'Curator'}</strong>, files your reading and notes each evening, and looks over the vault each week. Its instructions are ready: you needn’t change anything.</p>
          {#if taken}<p class="error" role="alert">You have an agent named {form.name.trim()}: give the new one another name under Change its instructions, or pick yours as an agent you have.</p>{/if}
          <details class="more" open={taken}>
            <summary>Change its instructions</summary>
            <AgentProfile bind:form item={null} {offered} {offeredError} busy="" exportBlocked="" dirty={false} onRetry={loadModels} onDelete={() => {}} />
          </details>
        {:else}
          <label class="field"><span>Agent</span>
            <select class="input" bind:value={haveId} required>
              {#if haveId === null}<option value={null} disabled>Choose an agent</option>{/if}
              {#each agentStore.list as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
            </select>
          </label>
          <p class="hint">It gets the curator’s skill, curate-knowledge, and the tasks below. Its soul stays as it is, so it should already know how to file your reading.</p>
        {/if}
      {:else if step === 'access'}
        {#if existing}
          <p>{name} keeps what it may do now. What this setup adds, so it can file your reading, is marked under What changes: reading the articles you add, and writing notes in {listed(writes)}.</p>
        {:else}
          <p>The narrowest access that works: {name} reads the articles you add and the notes it files, and writes notes only in {listed(writes)}. It can’t send mail or messages.</p>
        {/if}
        <RightsSummary {summary} head="What {name} may do" changes={diff} id="{uid}-rights" />
        <label class="field"><span>Clearance</span>
          <select class="input" value={clearance} onchange={(e) => (clearanceChoice = e.currentTarget.value as SourceLevel)} aria-describedby="{uid}-level">
            {#each SOURCE_LEVELS.slice(SOURCE_LEVELS.indexOf(start)) as l (l)}<option value={l}>{LEVEL_NAMES[l]}</option>{/each}
          </select>
        </label>
        <p class="hint" id="{uid}-level">{LEVEL_NAMES[clearance]}: {LEVEL_MEANS[clearance]}</p>
        {#if waits.length}
          {@const to = raiseTo(waits)}
          <div class="notice warn" role="alert">
            <p>Cleared to {LEVEL_NAMES[clearance].toLowerCase()}, {name} can’t read {listed(waits.map((w) => `${w.what} (${LEVEL_NAMES[w.level].toLowerCase()})`))}, so {waits.some((w) => !w.source) ? 'nothing would be filed' : 'they’d wait and never be filed'}. Raise its clearance to {LEVEL_NAMES[to].toLowerCase()}, which widens what it reads{leavable(st, waits).length === waits.length ? (sources.length > 1 ? ', or leave them out' : ', or choose other notes for it to file') : ''}.</p>
            <div class="fixes">
              <button type="button" class="btn" onclick={() => (clearanceChoice = to)}>Raise to {LEVEL_NAMES[to]}</button>
              {#if leavable(st, waits).length && sources.length < 2}
                <!-- the only notes it files: leaving them out would leave none, so back to choosing them -->
                <button type="button" class="btn quiet" onclick={() => go(steps.indexOf('notes') - at)}>Choose other notes</button>
              {:else}
                {#each leavable(st, waits) as w (w.vaultId)}
                  <button type="button" class="btn quiet" onclick={() => (picked[w.vaultId!].on = false)}>Leave {vaultName(w.vaultId)} out</button>
                {/each}
              {/if}
              {#if st.job && waits.some((w) => w.source)}<span class="hint">Or take those notes out of the job’s sources in Settings → Agents.</span>{/if}
            </div>
          </div>
        {/if}
        {#if clearance !== start}
          <p class="notice warn">{LEVEL_NAMES[clearance]} lets {name} read more of yours than {existing ? 'it may now' : 'a new agent may'}, so Set it up asks for the 6-digit code your authenticator shows: only you can widen what an agent reads.</p>
        {/if}
      {:else if step === 'chief'}
        <p>{name} doesn’t talk to you: it reports to your chief of staff, the agent your other agents report to, which tells you what needs you.</p>
        <label class="field"><span>Chief of staff</span>
          <select class="input" bind:value={chiefId}>
            <option value={null}>None for now</option>
            {#each chiefs as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
          </select>
        </label>
        {#if chiefId === null}<p class="hint">Until you pick one, in Settings → Agents, the curator’s reports reach no one.</p>{/if}
      {:else if step === 'when'}
        <p>Each is a repeating task for {name}, in your timezone, {zone}.</p>
        {#if made.filing}
          <label class="field"><span>Filing, every evening at</span><input class="input time" type="time" bind:value={when.filing} required /></label>
        {/if}
        {#if made.lint}
          <div class="pair">
            <label class="field"><span>Vault lint, every week on</span>
              <select class="input" bind:value={when.lintDay}>{#each DAYS as d (d)}<option value={d}>{DAY_WORDS[d]}</option>{/each}</select></label>
            <label class="field"><span>at</span><input class="input time" type="time" bind:value={when.lint} required /></label>
          </div>
          <p class="hint">The lint looks over {vaultName(target)} as a whole: broken links, missing summaries, notes that may be out of date.</p>
        {/if}
      {:else if step === 'check'}
        <ul class="list summary" aria-label="What Set it up does">
          {#if steps.includes('where')}<li>Your reading goes to <strong>{vaultName(target)}</strong>; the curator’s notes in <code>{kept.length ? kept.join(', ') : folder.trim()}</code>.</li>{/if}
          {#if steps.includes('notes')}<li>It files your notes too: {listed(sources.map((x) => `${vaultName(x.vault_id)} (${x.patterns.join(' ')})`))}.</li>{/if}
          {#if steps.includes('curator')}<li>Your curator: {existing ? `${existing.name}, an agent you have` : `a new agent, ${form.name.trim()}`}, with the skill curate-knowledge.</li>{/if}
          {#if steps.includes('access')}<li>{name} may read your articles and write notes in {listed(writes)}, cleared {LEVEL_NAMES[clearance].toLowerCase()}.</li>{/if}
          {#if steps.includes('chief')}<li>{chiefId === null ? 'No chief of staff yet.' : `Its reports go to ${agentStore.list.find((a) => a.id === chiefId)?.name}.`}</li>{/if}
          {#if made.filing}<li>Filing every evening at {when.filing}.</li>{/if}
          {#if made.lint}<li>The vault lint every {DAY_WORDS[when.lintDay]} at {when.lint}.</li>{/if}
          <li>Then this article is queued for the curator.</li>
        </ul>
        {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      {/if}

      {#if problem.length}
        <div class="error" role="alert">{#if problem.length === 1}<p>{problem[0]}</p>{:else}<ul class="list">{#each problem as p (p)}<li>{p}</li>{/each}</ul>{/if}
          {#if incomplete}<p>Nothing was changed. Change {problem.length === 1 ? 'it' : 'these'} in Settings, then add the article again.</p>{/if}</div>
      {/if}
      <div class="row">
        {#if at > 0}<button type="button" class="btn quiet" disabled={busy} onclick={() => go(-1)}>Back</button>{:else}<button type="button" class="btn quiet" disabled={busy} onclick={close}>Cancel</button>{/if}
        {#if step === 'check' && incomplete}
          <button type="button" class="btn primary" onclick={close}>Close</button>
        {:else if step === 'check'}
          <button class="btn primary" disabled={busy}>{busy ? 'Setting it up…' : problem.length ? 'Try again' : 'Set it up'}</button>
        {:else}
          <button class="btn primary" disabled={!ready}>Continue</button>
        {/if}
      </div>
    </form>
  {/if}
</dialog>

<style>
  dialog.setup { width: min(100% - 2 * var(--s4), 640px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  header { margin-bottom: var(--s3); }
  h2 { margin: 0; font-size: var(--fs-lg); font-weight: var(--title-weight); }
  h3 { margin: 0; font-size: var(--fs-md); font-weight: 600; outline: none; }
  .meta { margin: var(--s1) 0 0; font-size: var(--fs-sm); color: var(--ink-3); }
  form { display: grid; gap: var(--s4); }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  form .field + .hint { margin-top: calc(-1 * var(--s2)); }
  .notice { font-size: var(--fs-sm); color: var(--ink-2); }
  .notice.warn { color: var(--warn); }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .said { color: var(--ink-2); }
  .list { margin: 0; padding-left: 1.2em; display: grid; gap: var(--s1); font-size: var(--fs-sm); color: var(--ink-2); overflow-wrap: anywhere; }
  .summary strong { color: var(--ink); font-weight: 600; }
  .sources { border: 0; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  .choice { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s5); }
  .tick { display: inline-flex; align-items: center; gap: var(--s2); min-height: 32px; cursor: pointer; }
  .tick input { accent-color: var(--accent); margin: 0; }
  .indent { padding-left: var(--s5); }
  .fixes { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); margin-top: var(--s2); }
  .more > summary { cursor: pointer; color: var(--accent); font-size: var(--fs-sm); margin-bottom: var(--s3); }
  .mono, code { font-family: var(--mono); }
  .time { max-width: 10em; }
  .pair { display: flex; flex-wrap: wrap; gap: var(--s3); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
  .row.end { justify-content: flex-end; margin-top: var(--s4); }
  @media (max-width: 600px) {
    dialog.setup { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
