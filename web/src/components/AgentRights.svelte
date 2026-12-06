<script lang="ts">
  // An agent's What it can do tab: its rights at a glance (RightsSummary, of what's saved), with anything switched off or
  // refused said, then Change what it can do, a guided flow in three steps, and Show every setting (its Access tab). The
  // flow edits the page's one draft (AgentPage owns it), so its Save sends any change made on Profile or Access too,
  // which its last step names: 1 the jobs it helps with, each suggesting what it needs at the
  // narrowest; 2 those as plain choices, anything wider than suggested marked; 3 the preview, After saving it can, with
  // What changes, and the 6-digit code with why it's asked, before Save, when the server will ask for one (lib/rights
  // codeNeeded). The flow raises its clearance to what it reads, never lowers it (that's on Access). A new agent opens
  // in the flow, its name first, and starts with only the goals you give it.
  import { onMount, tick } from 'svelte';
  import { definitionOf, LEVEL_NAMES, SOURCE_LEVELS as LEVEL_ORDER, type Agent, type AgentForm } from '../lib/agents';
  import type { FreshCode } from '../lib/freshcode.svelte';
  import { codeNeeded, flowClearance, intoForm, JOBS, jobsOf, keptReach, listed, NO_RIGHTS, otherChanges, rightsDiff, rightsOf, rightsSummary, shownRows, suggested, floor, valueOf,
    widens, withJob, withValue, type Rights, type RightsData } from '../lib/rights';
  import CodeField from './CodeField.svelte';
  import RightsSummary from './RightsSummary.svelte';

  let { form = $bindable(), item, data, gate, busy, problem, flowing = $bindable(false), onsave, accessHref }: {
    form: AgentForm; item: Agent | null; data: RightsData; gate: FreshCode; busy: boolean; problem: string; flowing?: boolean;
    onsave: (code: boolean) => Promise<boolean>; accessHref: string;
  } = $props();

  const id = $derived(item?.id ?? null);
  const who = $derived(form.name.trim() || 'this agent');
  const saved = $derived<Rights>(item ? rightsOf(item) : NO_RIGHTS);
  const draft = $derived(rightsOf(definitionOf(form)));

  let step = $state(1);
  let jobs = $state<string[]>([]);
  // To put back on Cancel; the clearance the flow raises from; and the rights it started from, whose grants keep what
  // they were narrowed to (lib/rights keptReach).
  let start: { form: AgentForm; clearance: Agent['clearance']; rights: Rights } | null = null;
  let heading = $state<HTMLHeadingElement>();

  // Each change: the rights as chosen, each grant on what it reached, at the clearance they need (never below where the
  // flow started).
  const put = (chosen: Rights) => {
    const r = start ? keptReach(chosen, start.rights) : chosen;
    form = intoForm(form, { ...r, clearance: flowClearance(start?.clearance ?? form.clearance, r, data, id) });
  };

  function open(focus = true) {
    const was = $state.snapshot(form) as AgentForm;
    start = { form: was, clearance: was.clearance, rights: rightsOf(definitionOf(was)) };
    jobs = jobsOf(draft, data, id);
    [step, nameError] = [1, ''];
    flowing = true;
    if (focus) void focusHeading();
  }
  onMount(() => {
    if (item) flowing = false;
    else open(false); // a new agent starts in the flow
  });
  async function focusHeading() {
    await tick();
    heading?.focus();
  }
  const goTo = (n: number) => { step = n; void focusHeading(); };
  let nameError = $state('');
  let nameEl = $state<HTMLInputElement>();
  function next() {
    if (step === 1 && !item && !form.name.trim()) {
      nameError = 'It needs a name first.';
      return nameEl?.focus();
    }
    nameError = '';
    goTo(step + 1);
  }
  function cancel() {
    if (!item) return void (location.hash = '#/settings/agents');
    if (start) form = start.form;
    gate.done();
    [flowing, start] = [false, null];
  }
  function toggle(job: string, on: boolean) {
    put(withJob(draft, jobs, job, on, data, id, start?.rights));
    jobs = on ? [...jobs, job] : jobs.filter((j) => j !== job);
  }

  const want = $derived(suggested(jobs, data, id));
  const shown = $derived(shownRows(draft, jobs, data, id));
  const wider = (key: string, v: string) => widens(key, want[key] ?? floor(key), v);
  const preview = $derived(rightsSummary(draft, data, id, who));
  const changes = $derived(rightsDiff(saved, draft, data, id));
  // What else Save sends: changes made on Profile or Access before the flow opened, which it saves too.
  const others = $derived(item ? otherChanges(item, definitionOf(form)) : []);
  const needCode = $derived(codeNeeded(item ? item.clearance : null, form.clearance));
  const glance = $derived(item ? rightsSummary(saved, data, item.id, item.name) : null);
  const TITLES = ['What should it help with?', 'Here’s what that needs', 'Check before you save'];
  // Why the code is asked, in a sentence, before Save (the server's own words show at the field if it asks again).
  const why = $derived(!needCode ? ''
    : item && form.clearance !== item.clearance && LEVEL_ORDER.indexOf(form.clearance) < LEVEL_ORDER.indexOf(item.clearance)
      ? `This changes the most private things ${who} may read, from ${item.clearance} to ${form.clearance}. A level decides where what agents read may go, so loam checks it’s really you.`
      : `This lets ${who} read ${form.clearance} things${item ? `, where it read up to ${item.clearance} before` : ''}, so loam checks it’s really you, not someone at an unlocked computer.`);

  async function save() {
    if (await onsave(needCode)) [flowing, start] = [false, null];
  }
</script>

{#if !flowing && item && glance}
  <RightsSummary summary={glance} head="What {item.name} can do" id="glance" />
  <div class="actions">
    <button type="button" class="btn primary" onclick={() => open()}>Change what it can do</button>
    <a class="btn quiet" href={accessHref}>Show every setting</a>
  </div>
  <p class="hint">Every setting: its tools, run limits, the people it may write to, and the most private things it may read.</p>
{:else}
  <div class="flow" role="group" aria-labelledby="flow-h">
    <p class="steps" aria-hidden="true">{#each TITLES as _, i (i)}<span class:on={step === i + 1}></span>{/each}</p>
    <p class="label">Step {step} of 3</p>
    <h2 id="flow-h" tabindex="-1" bind:this={heading}>{step === 1 ? (item ? `What should ${item.name} help with?` : TITLES[0]) : TITLES[step - 1]}</h2>

    {#if step === 1}
      {#if !item}
        <label class="field"><span>Name</span>
          <input class="input name" bind:this={nameEl} bind:value={form.name} maxlength="40" autocomplete="off" placeholder="Assistant" aria-describedby="name-hint"
            aria-invalid={nameError ? 'true' : undefined} onkeydown={(e) => e.key === 'Enter' && (e.preventDefault(), next())} /></label>
        <p class="hint" id="name-hint" class:error={!!nameError}>{nameError || 'What you call it in loam: you @mention it by this name, and it signs what it writes with it.'}</p>
      {/if}
      <p class="lead">Pick its jobs. loam suggests the least each job needs; with none ticked, it sees only the goals you give it.</p>
      <ul class="jobs">
        {#each JOBS as j (j.id)}
          {@const missing = j.missing?.(data) ?? ''}
          <li><label class:off={!!missing}>
            <input type="checkbox" checked={jobs.includes(j.id)} disabled={!!missing && !jobs.includes(j.id)} onchange={(e) => toggle(j.id, e.currentTarget.checked)} />
            <span><b>{j.name}</b><small>{missing || j.say}</small></span></label></li>
        {/each}
      </ul>
    {:else if step === 2}
      <p class="lead">Each starts at the narrowest that does the job. Choose a wider one only if it needs it.</p>
      <ul class="grants">
        {#each shown as row (row.key)}
          {@const v = valueOf(draft, row.key)}
          {@const c = row.choices.find((x) => x.v === v) ?? row.choices[0]}
          <li>
            <label for="grant-{row.key}" class="what">{row.what}{#if wider(row.key, v)} <span class="tag">Wider</span>{/if}</label>
            <select class="input" id="grant-{row.key}" value={v} onchange={(e) => put(withValue(draft, row.key, e.currentTarget.value, data))}>
              {#each row.choices as o (o.v)}<option value={o.v}>{o.say}{wider(row.key, o.v) ? ' (wider)' : ''}</option>{/each}
            </select>
            <p class="means">{c.means}{#if c.level !== 'standard' && v !== 'none'} <span class="level" title={LEVEL_NAMES[c.level]}>{LEVEL_NAMES[c.level]}</span>{/if}</p>
          </li>
        {/each}
      </ul>
    {:else}
      <RightsSummary summary={preview} head="After saving, {who} can" {changes} id="preview" />
      {#if others.length}<p class="notice" role="note">Saving also saves what you changed on Profile and Access: {listed(others)}.</p>{/if}
      {#if problem}<p class="notice warn" role="status">{problem}</p>{/if}
      {#if needCode || gate.asked}
        <div class="code" role="group" aria-labelledby="code-why">
          <p id="code-why"><b>Saving asks for your 6-digit code.</b> {why}</p>
          <CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={save} />
        </div>
      {:else}
        <p class="hint">Saving needs no code: the most private things {who} may read stay {LEVEL_NAMES[form.clearance].toLowerCase()}.</p>
      {/if}
    {/if}

    <div class="actions">
      {#if step > 1}<button type="button" class="btn" onclick={() => goTo(step - 1)}>Back</button>{/if}
      {#if step < 3}
        <button type="button" class="btn primary" onclick={next}>Next</button>
      {:else}
        <button type="button" class="btn primary" onclick={save} disabled={busy || !!problem}>{item ? 'Save' : 'Create'}</button>
      {/if}
      <button type="button" class="btn quiet" onclick={cancel}>Cancel</button>
    </div>
  </div>
{/if}

<style>
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); margin-top: var(--s4); }
  .actions a.btn { text-decoration: none; }
  .hint { margin: var(--s2) 0 0; font-size: var(--fs-xs); color: var(--ink-3); }
  .hint.error { color: var(--danger); }
  .flow { display: grid; gap: var(--s3); min-width: 0; }
  .steps { display: grid; grid-template-columns: repeat(3, 1fr); gap: var(--s1); margin: 0; }
  .steps span { height: 4px; border-radius: 2px; background: var(--line-strong); }
  .steps span.on, .steps span:has(~ .on) { background: var(--accent); }
  .label { margin: 0; }
  h2 { margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  h2:focus { outline: none; }
  h2:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .lead { margin: 0; color: var(--ink-2); font-size: var(--fs-sm); }
  .field > span { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .name { max-width: 320px; }
  .jobs, .grants { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .jobs li, .grants li { border-bottom: 1px solid var(--line); }
  .jobs label { display: flex; align-items: flex-start; gap: var(--s3); padding: var(--s3) var(--s1); cursor: pointer; color: var(--ink); }
  .jobs input { margin-top: 3px; accent-color: var(--accent); flex: none; }
  .jobs span { display: grid; gap: 2px; min-width: 0; }
  .jobs small { font-size: var(--fs-sm); color: var(--ink-2); }
  .jobs .off { cursor: default; color: var(--ink-3); }
  .grants li { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 320px); gap: var(--s1) var(--s4); align-items: center; padding: var(--s3) 0; }
  .grants .what { font-weight: 600; color: var(--ink); overflow-wrap: anywhere; }
  .grants select { width: 100%; }
  .grants .means { grid-column: 1 / -1; margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  @media (max-width: 560px) { .grants li { grid-template-columns: minmax(0, 1fr); } }
  .tag, .level { height: 18px; padding: 0 6px; display: inline-flex; align-items: center; border-radius: 9px; font-size: var(--fs-xs); font-weight: 700; vertical-align: 1px; }
  .tag { background: var(--warn-soft); color: var(--warn); letter-spacing: 0.04em; text-transform: uppercase; }
  .level { margin-left: var(--s1); border: 1px solid var(--line-strong); color: var(--ink-2); font-weight: 500; }
  .code { display: grid; gap: var(--s2); padding: var(--s3) var(--s4); border: 1px solid var(--line-strong); border-radius: 10px; }
  .code p { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
</style>
