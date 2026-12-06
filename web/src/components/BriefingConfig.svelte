<script lang="ts">
  // The Daily briefing's settings (Settings → Daily briefing before an earlier change), at #/daily/settings: what the briefing
  // reads and how it's laid out, yours alone. Each save is a new version, used from the next run on; each briefing says
  // which it was written with. Three steps, with tabs and Back/Next:
  // - Sources: a card per source, full width, each with its switch, the name a section reads it by
  //   (`@calendars`), what it holds now, how many sections name it, and a warning when it isn't syncing. Calendars and
  //   vaults are ticked one by one, the tasks by horizon and `#tag` chips (none: every tag), the Reader at most N, the
  //   highlights' favorites weighted or alike.
  // - Sections: in order, each with its heading, kind, switch, ↑ ↓ (the only place order is set), Remove and its
  //   character limit. A section reads only the sources its prompt names with `@`: the chips under the prompt put a name
  //   in, and a name that's off or no source's says so. A Listed one is loam's own list, ticked, with no prompt. Starters
  //   under the list: blank prose, the default's podcast takeaways and note updates, a list of loam's. Try it has
  //   the agent that writes the briefing write one section, as it stands here (saved or not), from yesterday's inputs:
  //   one run, one trial at a time. While it waits the page asks loam every 2 s; what it wrote shows under the section,
  //   as the mail's text part says it, with what was tried, and says so when the section has changed since.
  // - Delivery: who writes it (the agent the recurring Daily briefing task is assigned to), with what it lacks for
  //   the sources the briefing reads and to email you, as loam works it out (a warning: it saves all the same); the
  //   subject, the voice (the guidance, for every section), and the time and days it's sent, set on the task, never in
  //   a version; the rules always applied, read-only; and the public address the mail's links go to in loam:
  //   with none saved, LOAM_PUBLIC_URL's, else this page's own; saving keeps it. Save saves the configuration (a new
  //   version) and the task's agent, time and days together.
  // Templates, in the top bar: named ones, each with its own versions and its own task, so its own days, time and
  // agent. The picker opens one; "+ New template" makes a copy of this one's saved version under a name (with no task: it
  // sends on no day until saved with days no other template has); Rename and Delete (archived, its task ended; the last
  // one stays). Two templates never send on the same day: the Delivery step says which days another one has, and Save
  // refuses them, as loam does. Leaving a template with changes not saved asks first.
  // From Sections on, the mail sits beside the editor, as tall as it: the saved layout with the latest briefing's inputs and
  // placeholders. staff-engineer: as saved, not as you type: the frame is the mail's own document, sandboxed with its own
  // CSP, so it's fetched, not drawn here; the way up is a preview route that takes the unsaved configuration.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { type BriefingConfig, type ConfigAnswer, type ConfigSection, type Horizon, type Lists, type SectionKind, type SourceKey, HORIZONS, KINDS, LIMITED,
    type DeliveryDraft, ONCE, SOURCES, STARTERS, type Trial, addStarter, addTag, changedSince, dayShort, daysProblem, freeDays, horizonCount, insertName,
    isFirst, lacking, move, problems, reads, removeName, sectionName, sourceCount, strong, taskChange, trialBody, unsynced, usedBy, withAddress } from '../lib/briefings';
  import { board } from '../lib/board.svelte';
  import { timeIn } from '../lib/format';
  import { DAYS, DAY_NAMES, daysText } from '../lib/recur';
  import type { Day } from '../lib/store.svelte';
  import { tagKey } from '../lib/tags';
  import { tagStore } from '../lib/tagstore.svelte';
  import { theme } from '../lib/theme.svelte';
  import { toast } from '../lib/toasts.svelte';
  import SettingsHead from './SettingsHead.svelte';

  type Step = 'sources' | 'sections' | 'delivery';
  const STEPS: { key: Step; label: string }[] = [{ key: 'sources', label: 'Sources' }, { key: 'sections', label: 'Sections' }, { key: 'delivery', label: 'Delivery' }];
  const HORIZON_LABELS: Record<Horizon, string> = { day: 'Day', week: 'Week', month: 'Month', quarter: 'Quarter', year: 'Year' };
  const LISTED: Lists[] = ['calendars', 'tasks'];
  const GROUPS = [...new Set(SOURCES.map((s) => s.group))];

  let answer = $state<ConfigAnswer | null>(null);
  let config = $state<BriefingConfig | null>(null);
  // The Delivery step's agent, time and days, as the task had them when the page loaded; a save sends only what you
  // changed (taskChange), so one from any step never writes back what the planner changed since. No agent: none has
  // the task, or its agent is gone. No time: an untimed task. No day ticked: the days it has (a rule by the month or year).
  let delivery = $state<DeliveryDraft>({ agent_id: null, time: '07:00', days: [...DAYS] });
  let busy = $state('');
  let shown = $state(0); // the preview's cache key: a new one after each save
  let step = $state<Step>('sources');
  let tagDraft = $state('');
  let tagInput = $state<HTMLInputElement>();
  const at = $derived(STEPS.findIndex((s) => s.key === step));
  const writer = $derived(answer?.agents.find((a) => a.id === delivery.agent_id) ?? null);
  const lacks = $derived(writer && config ? lacking(writer, config) : []);
  const suggestions = $derived(tagStore.list.filter((t) => !config?.sources.tasks.tags.some((x) => tagKey(x) === t.key)));
  let trial = $state<Trial | null>(null); // the newest Try it, whichever section and template it was
  const trying = $derived(trial?.status === 'waiting');
  const here = $derived(answer?.template.id ?? 1); // the template open
  // What the Delivery step's days would save, and what's wrong with them, as loam says it: a save that sets the
  // task is refused for it; without one, a clash the task has standing (the planner's) shows all the same.
  const change = $derived(answer ? taskChange(delivery, answer.task) : null);
  const daysClash = $derived(answer ? daysProblem(answer.templates, here, change, answer.task) : '');
  let naming = $state<{ mode: 'new' | 'rename'; name: string } | null>(null); // + New template's or Rename's name, while typed
  let deleting = $state(false); // Delete asked, to be confirmed
  let loaded = ''; // the page as it came, to tell changes not saved

  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const snapshot = () => JSON.stringify([config, delivery]);
  const adopt = (a: ConfigAnswer) => {
    answer = a;
    config = withAddress(structuredClone(a.config), a, location.origin);
    const t = a.task;
    delivery = { agent_id: t && a.agents.some((x) => x.id === t.agent_id) ? t.agent_id : null, time: t ? (t.time ?? '') : '07:00', // briefing.AT
      days: t ? [...(t.days ?? [])] : freeDays(a.templates, a.template.id) }; // no task yet: the days no other template has
    naming = null;
    deleting = false;
    loaded = snapshot();
    shown++;
  };
  // staff-engineer: the browser's own confirm, as leaving with changes not saved is rare; the page's own dialog is the way up.
  const leave = () => snapshot() === loaded || confirm(`Your changes to ${answer!.template.name} aren’t saved. Leave them?`);
  const openTemplate = (e: Event & { currentTarget: HTMLSelectElement }) => {
    const id = Number(e.currentTarget.value);
    if (!leave()) {
      e.currentTarget.value = String(here);
      return;
    }
    void act('open', async () => adopt(await api.get<ConfigAnswer>(`/briefing/config?template=${id}`)));
  };
  const named = () => {
    if (naming!.mode === 'new' && !leave()) return; // the copy is of the saved one, and opens in place of this
    let back = ''; // once it's done and the buttons aren't busy: back to what opened the row
    void act('template', async () => {
      const name = naming!.name.trim();
      if (naming!.mode === 'new') {
        adopt(await api.post<ConfigAnswer>('/briefing/templates', { name, copy_of: here }));
        toast(`${name} is a copy of the saved one: give it its own days in Delivery`);
        back = 'template-new';
      } else { // its name only: what you're editing stays as it is
        const a = await api.patch<ConfigAnswer>(`/briefing/templates/${here}`, { name });
        answer = { ...answer!, template: a.template, templates: a.templates };
        naming = null;
        back = 'template-rename';
      }
    }).then(() => { if (back) void focusOn(back); });
  };
  // The naming and delete rows: each takes the focus when it opens, and gives it back to what opened it when it closes
  // (the picker, should that be disabled now).
  async function focusOn(id: string) {
    await tick();
    const el = document.getElementById(id) as HTMLButtonElement | null;
    (el && !el.disabled ? el : document.getElementById('template-pick'))?.focus();
  }
  async function closeRows(back: string) {
    naming = null;
    deleting = false;
    await focusOn(back);
  }
  async function askName(mode: 'new' | 'rename', was: string) { // the name field has the focus, to type it
    naming = { mode, name: was };
    deleting = false;
    await focusOn('template-name');
  }
  async function askDelete() {
    deleting = true;
    naming = null;
    await focusOn('template-deleting');
  }
  const onNameKey = (e: KeyboardEvent) => {
    if (e.key === 'Enter') { // the page is a form: Enter here names, it doesn't save
      e.preventDefault();
      if (naming?.name.trim()) named();
    } else if (e.key === 'Escape') {
      void closeRows(naming?.mode === 'new' ? 'template-new' : 'template-rename');
    }
  };
  const remove = () => {
    let done = false;
    void act('template', async () => {
      const name = answer!.template.name;
      adopt(await api.del<ConfigAnswer>(`/briefing/templates/${here}`));
      toast(`${name} is deleted: it sends no more`);
      done = true;
    }).then(() => { if (done) void focusOn('template-pick'); });
  };
  const loadTrial = () => api.get<{ trial: Trial | null }>('/briefing/trial').then((a) => (trial = a.trial));
  onMount(() => {
    void api.get<ConfigAnswer>('/briefing/config').then(adopt).catch(fail);
    void tagStore.load().catch(() => {}); // the planner's tags, for the #tag field's suggestions
    void loadTrial().catch(() => {}); // one still waiting, or the last one's result
  });
  // While a trial waits, ask again every 2 s: an agent's run takes a moment, and no request is held open meanwhile.
  $effect(() => {
    if (!trying) return;
    const timer = setInterval(() => void loadTrial().catch(() => {}), 2_000);
    return () => clearInterval(timer);
  });

  async function act(what: string, fn: () => Promise<void>) {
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
  const save = (e: SubmitEvent) => {
    e.preventDefault();
    if (change && daysClash) { // loam refuses it too (409, 422): say so where the days are
      void go('delivery');
      toast(daysClash, { tone: 'error' });
      return;
    }
    void act('save', async () => {
      adopt(await api.put<ConfigAnswer>(`/briefing/config?template=${here}`, { ...config, task: taskChange(delivery, answer!.task) }));
      toast(`Saved as version ${answer!.version}: the next briefing uses it`);
    });
  };
  const tryIt = (s: ConfigSection) => act(`try-${s.key}`, async () => {
    try {
      trial = await api.post<Trial>('/briefing/trial', { ...config, key: s.key, template: here });
    } catch (err) {
      if (err instanceof HttpError && err.code === 'trial_waiting') void loadTrial().catch(() => {}); // another tab's: show it, and poll it
      throw err;
    }
  });
  // The template a trial is of, when it isn't gone: " in Weekend".
  const triedIn = (t: Trial) => {
    const name = answer?.templates.find((x) => x.id === t.template_id)?.name;
    return name ? ` in ${name}` : '';
  };
  // Why Try it can't be pressed now, said on the page (not only in a tooltip); '' when it can.
  const tryBlocked = $derived(!answer?.task ? 'Try it needs the agent that writes the briefing: pick one in Delivery and save.'
    : trying ? `${trial!.agent} is still trying ${sectionName(trial!.section)}${triedIn(trial!)}: one trial at a time.` : '');
  const tryTitle = () => tryBlocked
    || `${answer!.task!.agent} writes this section now, as it stands here, from yesterday’s inputs: one run. Nothing is saved or sent.`;
  const resetAll = () => { if (answer) config = withAddress(structuredClone(answer.default), answer, location.origin); };
  const sourceName = (key: SourceKey) => SOURCES.find((x) => x.key === key)!.name;
  const setList = (s: ConfigSection, n: Lists, on: boolean) => { s.lists = LISTED.filter((x) => (x === n ? on : s.lists.includes(x))); };
  const setDay = (d: Day, on: boolean) => { delivery.days = DAYS.filter((x) => (x === d ? on : delivery.days.includes(x))); };
  // A chip puts `@name` in where the caret was when the prompt was left (else at the end), then the caret after it;
  // pressed (the prompt names it), it takes the name out. The caret is kept on leaving, as a value set by script moves it.
  const carets: Record<string, number> = {};
  async function toggle(s: ConfigSection, name: SourceKey) {
    const box = document.getElementById(`prompt-${s.key}`) as HTMLTextAreaElement | null;
    if (reads(s).includes(name)) {
      const done = removeName(s.prompt, name, Math.min(carets[s.key] ?? s.prompt.length, s.prompt.length));
      s.prompt = done.prompt;
      carets[s.key] = done.caret;
      return;
    }
    const done = insertName(s.prompt, Math.min(carets[s.key] ?? s.prompt.length, s.prompt.length), name);
    s.prompt = done.prompt;
    await tick();
    box?.focus();
    box?.setSelectionRange(done.caret, done.caret);
  }
  // ↑ ↓ keep the focus on the moved card's button (the other one at an end), so a card moves on by key presses.
  async function moveBy(i: number, by: number) {
    const key = config!.sections[i].key;
    config!.sections = move(config!.sections, i, by);
    await tick();
    const [same, other] = (by < 0 ? ['up', 'down'] : ['down', 'up']).map((d) => document.getElementById(`${d}-${key}`) as HTMLButtonElement | null);
    (same && !same.disabled ? same : other)?.focus();
  }
  async function add(starter: (typeof STARTERS)[number]['key']) { // the new one's heading has the focus, to name it
    const had = new Set(config!.sections.map((s) => s.key));
    config!.sections = addStarter(config!.sections, starter, answer!.default.sections);
    const made = config!.sections.find((s) => !had.has(s.key));
    await tick();
    if (made) document.getElementById(`heading-${made.key}`)?.focus();
  }

  // Steps: a tab, the arrow keys or Back/Next open one; Back/Next take the focus to its tab, at the top.
  async function go(to: Step, focus = false) {
    step = to;
    if (!focus) return;
    await tick();
    const tab = document.getElementById(`step-${to}`);
    tab?.focus();
    tab?.scrollIntoView({ block: 'nearest' });
  }
  function onStepKey(e: KeyboardEvent) {
    const n = STEPS.length;
    const next = { ArrowRight: STEPS[(at + 1) % n], ArrowLeft: STEPS[(at - 1 + n) % n], Home: STEPS[0], End: STEPS[n - 1] }[e.key];
    if (!next) return;
    e.preventDefault();
    void go(next.key, true);
  }

  // Ticking: a calendar is read unless unticked (`off`); a vault only once ticked; horizons in the planner's order.
  const toggled = (ids: number[], id: number, on: boolean) => (on ? [...ids.filter((x) => x !== id), id] : ids.filter((x) => x !== id));
  const setHorizon = (h: Horizon, on: boolean) => {
    const picked = config!.sources.tasks.horizons;
    config!.sources.tasks.horizons = HORIZONS.filter((x) => (x === h ? on : picked.includes(x)));
  };
  const takeTag = () => {
    config!.sources.tasks.tags = addTag(config!.sources.tasks.tags, tagDraft);
    tagDraft = '';
  };
  // Leaving the field takes a tag the planner has, whole; a half-typed one stays in the field, not in the configuration.
  const leaveTag = () => { if (tagStore.byKey(tagDraft.trim().replace(/^#+/, ''))) takeTag(); };
  async function dropTag(t: string) {
    config!.sources.tasks.tags = config!.sources.tasks.tags.filter((x) => x !== t);
    await tick();
    tagInput?.focus(); // the chip and its button are gone: the field is where you were
  }
  function onTagKey(e: KeyboardEvent) {
    if (e.key === 'Enter' || e.key === ',' || (e.key === ' ' && tagDraft.trim())) {
      e.preventDefault(); // Enter would submit the form
      takeTag();
    } else if (e.key === 'Backspace' && !tagDraft && config!.sources.tasks.tags.length) {
      config!.sources.tasks.tags = config!.sources.tasks.tags.slice(0, -1);
    }
  }
  const onTagInput = (e: Event) => { // a suggestion picked from the list arrives whole: take it at once
    const kind = (e as InputEvent).inputType;
    if ((!kind || kind === 'insertReplacementText') && /^#\S/.test(tagDraft)) takeTag();
  };
</script>

<SettingsHead title="Daily briefing settings" lead="What your daily briefing reads and how it’s laid out, in a template for each day you choose; your agent writes it to this, and only you can change it." />

{#if !config || !answer}
  <p class="muted">Loading…</p>
{:else}
  <form class="config" onsubmit={save} aria-label="Daily briefing configuration">
    <header class="head">
      <div class="tpl">
        <label for="template-pick">Template</label>
        <select class="input" id="template-pick" value={here} onchange={openTemplate} disabled={!!busy}>
          {#each answer.templates as t (t.id)}<option value={t.id}>{t.name}</option>{/each}
        </select>
        <button type="button" class="btn quiet" id="template-new" onclick={() => askName('new', '')} disabled={!!busy}>+ New template</button>
        <button type="button" class="btn quiet" id="template-rename" onclick={() => askName('rename', answer!.template.name)} disabled={!!busy}>Rename</button>
        <button type="button" class="btn quiet danger" id="template-delete" onclick={askDelete} disabled={!!busy || answer.templates.length < 2}
          aria-describedby={answer.templates.length < 2 ? 'delete-why' : undefined}>Delete</button>
        {#if answer.templates.length < 2}<span class="note" id="delete-why">One template always stays: make another to delete this one.</span>{/if}
      </div>
      {#if naming}
        <div class="tpl">
          <label for="template-name">{naming.mode === 'new' ? `New template, a copy of ${answer.template.name}:` : 'Name'}</label>
          <input class="input" id="template-name" bind:value={naming.name} onkeydown={onNameKey} maxlength="60" placeholder="Weekend" />
          <button type="button" class="btn" onclick={named} disabled={!!busy || !naming.name.trim()}>{naming.mode === 'new' ? 'Make it' : 'Save name'}</button>
          <button type="button" class="btn quiet" onclick={() => closeRows(naming?.mode === 'new' ? 'template-new' : 'template-rename')}>Cancel</button>
        </div>
      {/if}
      {#if deleting}
        <div class="tpl" role="group" aria-label="Delete {answer.template.name}" id="template-deleting" tabindex="-1">
          <span>Delete {answer.template.name}? Its task ends and it sends no more; the briefings it sent stay.</span>
          <button type="button" class="btn quiet" onclick={() => closeRows('template-delete')}>Cancel</button>
          <button type="button" class="btn quiet danger" onclick={remove} disabled={!!busy}>Delete {answer.template.name}</button>
        </div>
      {/if}
      <p class="muted">
        Version {answer.version ?? '—'} ·
        {#if answer.task}
          sent {answer.task.time ?? 'at its time'} {answer.task.days ? daysText(answer.task.days) : answer.task.repeat} by {answer.task.agent}
        {:else}
          no agent writes it yet: pick one in Delivery
        {/if}
      </p>
    </header>

    <div class="steps" role="tablist" aria-label="Steps" tabindex="-1" onkeydown={onStepKey}>
      {#each STEPS as s, i (s.key)}
        <button type="button" role="tab" id="step-{s.key}" aria-selected={step === s.key} aria-controls="step-panel" tabindex={step === s.key ? 0 : -1}
          onclick={() => go(s.key)}><span class="n">{i + 1}</span>{s.label}</button>
      {/each}
    </div>

    <div class="layout" class:solo={step === 'sources'}>
    <div class="editor">
    <div id="step-panel" class="panel" role="tabpanel" aria-labelledby="step-{step}">
      {#if step === 'sources'}
        <p class="intro">Everything loam holds that a briefing can read. A source that’s on has a name, like <code class="alias">@reader</code>, that a section reads it by.</p>
        {#each GROUPS as g (g)}
          <h2 class="group">{g}</h2>
          <div class="cards">
            {#each SOURCES.filter((s) => s.group === g) as s (s.key)}
              {@const on = config.sources[s.key].on}
              {@const used = usedBy(config, s.key)}
              <div class="card" class:off={!on} role="group" aria-labelledby="source-{s.key}">
                <div class="top">
                  <div>
                    <h3 class="name" id="source-{s.key}">{s.name}</h3>
                    <p class="via">{s.via}</p>
                  </div>
                  <label class="switch"><input type="checkbox" bind:checked={config.sources[s.key].on} aria-label="Read {s.name}" /><span></span></label>
                </div>
                <p class="meta">
                  <code class="alias">@{s.key}</code>
                  <span class="count">{sourceCount(answer, config, s.key)}</span>
                  {#if on}<span class="pill" class:warn={!used}>{used ? `in ${used} section${used > 1 ? 's' : ''}` : 'no section reads it'}</span>{/if}
                </p>
                {#if s.key === 'calendars'}
                  <div class="picks" role="group" aria-label="Calendars the briefing reads">
                    {#each answer.calendars as c (c.id)}
                      <label class="pick"><input type="checkbox" checked={!config.sources.calendars.off.includes(c.id)} disabled={!on}
                        onchange={(e) => (config!.sources.calendars.off = toggled(config!.sources.calendars.off, c.id, !e.currentTarget.checked))} />
                        {c.name}{#if c.account !== c.name}<span class="muted">· {c.account}</span>{/if} <span class="n">{c.events}</span>
                        {#if unsynced(c.health)}<span class="pill warn">Not syncing</span>{/if}</label>
                    {:else}
                      <span class="muted">No calendars yet: add one in Settings → Sources.</span>
                    {/each}
                  </div>
                {:else if s.key === 'tasks'}
                  <div class="picks" role="group" aria-label="Horizons">
                    <span class="lead">Horizons</span>
                    {#each HORIZONS as h (h)}
                      <label class="pick"><input type="checkbox" checked={config.sources.tasks.horizons.includes(h)} disabled={!on}
                        onchange={(e) => setHorizon(h, e.currentTarget.checked)} />{HORIZON_LABELS[h]}
                        <span class="n">{horizonCount(answer.now, h, config.sources.tasks.tags)}</span></label>
                    {/each}
                  </div>
                  <div class="picks" role="group" aria-label="Tags">
                    <span class="lead">Tags</span>
                    {#each config.sources.tasks.tags as t (t)}
                      {@const known = !!tagStore.byKey(t)}
                      <span class="chip" class:unknown={!known} title={known ? undefined : 'No task has this tag'}>#{t}{#if !known}<span class="sr-only">
                        (no task has this tag)</span>{/if}<button type="button" disabled={!on} aria-label="Remove #{t}" onclick={() => dropTag(t)}>×</button></span>
                    {/each}
                    <input class="input tagin" list="briefing-tags" bind:this={tagInput} bind:value={tagDraft} onkeydown={onTagKey} oninput={onTagInput} onblur={leaveTag} disabled={!on}
                      placeholder={config.sources.tasks.tags.length ? 'Type #tag to add one' : 'All tags. Type #tag to read only some'} aria-label="Add a tag" />
                    <datalist id="briefing-tags">
                      {#each suggestions as t (t.key)}<option value="#{t.display}"></option>{/each}
                    </datalist>
                  </div>
                {:else if s.key === 'reader'}
                  <label class="opt">At most <input class="input num" type="number" min="1" max="20" bind:value={config.sources.reader.count} disabled={!on}
                    aria-label="How many from the Reader at most" /></label>
                {:else if s.key === 'highlights'}
                  <select class="input opt" bind:value={config.sources.highlights.favorites} disabled={!on} aria-label="How favorites weigh">
                    <option value={3}>Favorites weigh 3×</option><option value={1}>All alike</option>
                  </select>
                {:else if s.key === 'notes'}
                  <div class="picks" role="group" aria-label="Vaults the briefing reads">
                    {#each answer.now.vaults as v (v.id)}
                      <label class="pick"><input type="checkbox" checked={config.sources.notes.vaults.includes(v.id)} disabled={!on}
                        onchange={(e) => (config!.sources.notes.vaults = toggled(config!.sources.notes.vaults, v.id, e.currentTarget.checked))} />
                        {v.name} <span class="n">{v.notes}</span>{#if unsynced(v.health)}<span class="pill warn">Not syncing</span>{/if}</label>
                    {:else}
                      <span class="muted">No vaults yet: add one in Settings → Sources.</span>
                    {/each}
                  </div>
                {/if}
              </div>
            {/each}
          </div>
        {/each}
      {:else if step === 'sections'}
        <p class="intro">A section reads only the sources its prompt names. Type <code class="alias">@</code> and a source’s name, or tap one under the
          prompt. <strong>Listed by loam</strong> sections are loam’s own lists, written without the AI. ↑ and ↓ set the order.
          <strong>Try it</strong> has {answer.task ? answer.task.agent : 'the agent that writes the briefing'} write one section as it stands here, saved or
          not, from yesterday’s inputs: it costs one run of the agent, one trial at a time, and nothing is saved or sent.</p>
        {#if tryBlocked}<p class="note" id="try-why">{tryBlocked}</p>{/if}
        <ol class="sections" aria-label="Sections">
          {#each config.sections as s, i (s.key)}
            {@const name = sectionName(s)}
            {@const read = reads(s)}
            <li class="sec" class:off={!s.on}>
              <div class="line">
                <span class="n">{i + 1}</span>
                <input class="input heading" id="heading-{s.key}" bind:value={s.heading} aria-label="Heading of {name}" placeholder={s.kind === 'closing' ? '(no heading)' : 'Heading'} />
                <select class="input" bind:value={s.kind} aria-label="Kind of {name}">
                  {#each Object.entries(KINDS) as [k, label] (k)}
                    <option value={k} disabled={k !== s.kind && ONCE.includes(k as SectionKind) && config.sections.some((x) => x.kind === k)}>{label}</option>
                  {/each}
                </select>
                <label class="switch"><input type="checkbox" bind:checked={s.on} aria-label="Show {name}" /><span></span></label>
              </div>
              {#if s.kind === 'listed'}
                <div class="picks" role="group" aria-label="What {name} lists">
                  <span class="lead">Lists</span>
                  {#each LISTED as n (n)}
                    <label class="pick"><input type="checkbox" checked={s.lists.includes(n)} onchange={(e) => setList(s, n, e.currentTarget.checked)} />{sourceName(n)}</label>
                  {/each}
                </div>
                <p class="note">loam writes this itself from the items, in the planner’s order. No prompt, no AI.</p>
              {:else}
                <textarea class="input prompt" id="prompt-{s.key}" rows="4" bind:value={s.prompt} aria-label="Prompt for {name}"
                  aria-describedby={problems(config, s).length ? `problems-${s.key}` : undefined}
                  onblur={(e) => (carets[s.key] = e.currentTarget.selectionStart)}
                  placeholder="What the agent writes here. Name the sources it reads with @."></textarea>
                <div class="picks" role="group" aria-label="Sources {name} reads">
                  <span class="lead">Reads</span>
                  {#each SOURCES.filter((x) => config!.sources[x.key].on) as x (x.key)}
                    <button type="button" class="chip" class:on={read.includes(x.key)} aria-pressed={read.includes(x.key)}
                      title={read.includes(x.key) ? 'This section reads it: take it out of the prompt' : 'Put it in the prompt'}
                      onclick={() => toggle(s, x.key)}>@{x.key}</button>
                  {/each}
                </div>
                {#if read.includes('desk') && config.sources.desk.on && s.kind !== 'closing'}
                  <p class="note">loam adds a link to each new Desk page under this section.</p>
                {/if}
              {/if}
              {#if problems(config, s).length}
                <div id="problems-{s.key}">{#each problems(config, s) as why (why)}<p class="problem">{why}</p>{/each}</div>
              {/if}
              <div class="line">
                {#if LIMITED.includes(s.kind)}
                  <label class="note">At most <input class="input num" type="number" min="100" max="4000" step="100" bind:value={s.max}
                    aria-label="Most characters in {name}" /> characters</label>
                {/if}
                <span class="grow"></span>
                {#if s.kind !== 'listed'}
                  <button type="button" class="btn quiet" onclick={() => tryIt(s)} disabled={!!busy || trying || !answer.task} title={tryTitle()}
                    aria-busy={busy === `try-${s.key}`} aria-describedby={tryBlocked ? 'try-why' : undefined}
                    aria-label="Try it: {name}{busy === `try-${s.key}` ? ', asking…' : ''}">{busy === `try-${s.key}` ? 'Asking…' : 'Try it'}</button>
                {/if}
                <button type="button" class="btn quiet" id="up-{s.key}" onclick={() => moveBy(i, -1)} disabled={i === 0} aria-label="Move {name} up">↑</button>
                <button type="button" class="btn quiet" id="down-{s.key}" onclick={() => moveBy(i, 1)} disabled={i === config.sections.length - 1}
                  aria-label="Move {name} down">↓</button>
                <button type="button" class="btn quiet danger" onclick={() => (config!.sections = config!.sections.filter((_, j) => j !== i))}
                  aria-label="Remove {name}">Remove</button>
              </div>
              {#if trial?.key === s.key && trial.template_id === here}
                <div class="trial" role="status" aria-label="Trial of {name}">
                  {#if trial.status === 'waiting'}
                    <p class="t">{trial.agent} is writing it from {dayShort(trial)}’s inputs: one run. loam stops waiting at {timeIn(trial.expires_at, board.tz)}.</p>
                  {:else if trial.status === 'expired'}
                    <p class="t">{trial.agent} didn’t answer in time, so nothing was written. Try it again once it can run.</p>
                  {:else}
                    <p class="t">A trial run by {trial.agent} with {dayShort(trial)}’s inputs · not saved, not sent</p>
                    {#if trialBody(trial)}
                      <p class="text">{#each strong(trialBody(trial)) as part, j (j)}{#if part.strong}<strong>{part.text}</strong>{:else}{part.text}{/if}{/each}</p>
                    {:else}
                      <p class="text">Its sources held nothing that day, so the briefing would leave it out.</p>
                    {/if}
                  {/if}
                  {#if trial.status === 'done'}<p class="note">Tried on yesterday’s inputs; a real briefing reads today’s.</p>{/if}
                  {#if changedSince(trial, s, config.guidance)}<p class="note">You’ve changed this section or the voice since it was tried: this is the text before.</p>{/if}
                  {#each trial.lacks as why (why)}<p class="note warn">{why}</p>{/each}
                </div>
              {/if}
            </li>
          {/each}
        </ol>
        <div class="starters">
          <span class="muted">Add a section:</span>
          {#each STARTERS as st (st.key)}
            <button type="button" class="btn" onclick={() => add(st.key)}>{st.label}</button>
          {/each}
        </div>
      {:else}
        <p class="intro">Who writes it, the subject, the voice for every section, and when it’s sent. The order of the sections is set in Sections.</p>
        <div class="fields">
          <div class="writer">
            <label class="field stack">Written by
              <select class="input" bind:value={delivery.agent_id}>
                {#if delivery.agent_id === null}<option value={null} disabled>Pick an agent</option>{/if}
                {#each answer.agents as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
              </select>
            </label>
            <div class="status" aria-live="polite"><!-- what the agent picked lacks, said as you pick -->
            {#if writer}
              <p class="note">{writer.name} gets the Daily briefing as a task at its time, and signs the mail.</p>
              {#if lacks.length}
                <ul class="lacks" aria-label="What {writer.name} lacks">{#each lacks as why (why)}<li>{why}</li>{/each}</ul>
                <p class="note">It saves all the same: change what it may do on <a href="#/settings/agents/{writer.id}/access">its Access</a>.</p>
              {:else}
                <p class="ok">✓ It can read every source the briefing reads, and email you.</p>
              {/if}
            {:else if answer.task}
              <p class="problem">The task is {answer.task.agent}’s, so nobody writes it: pick who does.</p>
            {:else if !answer.agents.length}
              <p class="note">No agents yet: add one in Settings → Agents.</p>
            {/if}
            </div>
          </div>
          <label class="field stack">Subject <input class="input" bind:value={config.subject} aria-label="Subject" /></label>
          <label class="field stack">Voice, for every section
            <textarea class="input" rows="3" bind:value={config.guidance}></textarea></label>
          <div class="field">
            <label class="field">Send at <input class="input when" type="time" bind:value={delivery.time} /></label>
            <div class="picks" role="group" aria-label="Days" aria-describedby={daysClash ? 'days-clash' : undefined}>
              {#each DAYS as d (d)}
                <label class="pick"><input type="checkbox" checked={delivery.days.includes(d)} onchange={(e) => setDay(d, e.currentTarget.checked)} />{DAY_NAMES[d]}</label>
              {/each}
            </div>
          </div>
          {#if daysClash}<p class="problem" id="days-clash">{daysClash}</p>{/if}
          {#if answer.task && !delivery.time}
            <p class="note">No time: it arrives when its day starts, and saving keeps it so.</p>
          {/if}
          <!-- With no task, only the first goes out every day; another's no day is daysProblem's to say -->
          {#if !delivery.days.length && (answer.task || isFirst(answer.templates, here))}
            <p class="note">{!answer.task ? 'No day ticked: it goes out every day.' : answer.task.days ? 'No day ticked: saving keeps the days it has.'
              : `It repeats ${answer.task.repeat}, as set in the planner: tick days to send it on those instead.`}</p>
          {/if}
          <label class="field stack">Public address <input class="input" type="url" bind:value={config.public_url} aria-label="Public address"
            placeholder="https://loam.example.com" /></label>
          {#if !answer.config.public_url}
            <p class="hint">Not saved yet.</p>
          {/if}
          <p class="kind">Where you reach loam: each theme’s newsletters link to loam’s Reader at this address.</p>
        </div>
        <h2 class="group">Always applied</h2>
        <div class="fields">
          <p class="note">Fixed in loam, for every briefing. Not editable here.</p>
          <ul class="fixed" aria-label="Always applied">{#each answer.always as rule (rule)}<li>{rule}</li>{/each}</ul>
        </div>
      {/if}
    </div>

    {#if step === 'delivery'}<!-- the mockup's: Back, what a save does and Save, in one row (Send one now is the Daily briefing page's, docs/UI.md) -->
      <div class="save">
        <button type="button" class="btn" onclick={() => go('sections', true)}>← Back: Sections</button>
        <p class="note">Saving makes a new version. Briefings already sent keep the version they were written with.</p>
        <button type="button" class="btn quiet" onclick={resetAll}>Reset all to the default</button>
        <button class="btn primary" disabled={!!busy}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
      </div>
    {:else}
      <div class="nav">
        {#if at > 0}<button type="button" class="btn" onclick={() => go(STEPS[at - 1].key, true)}>← Back: {STEPS[at - 1].label}</button>{/if}
        <button type="button" class="btn" onclick={() => go(STEPS[at + 1].key, true)}>Next: {STEPS[at + 1].label} →</button>
      </div>

      <div class="actions">
        <button class="btn primary" disabled={!!busy}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
        <button type="button" class="btn quiet" onclick={resetAll}>Reset all to the default</button>
      </div>
    {/if}
    </div>

    {#if step !== 'sources'}<!-- the mail shows from Sections on: Sources is only what loam reads -->
      <section class="preview" aria-labelledby="preview-h">
        <h2 id="preview-h">The mail as saved, with the latest briefing’s inputs</h2>
        {#key shown}
          <iframe title="Preview of the briefing" src="/ui/api/briefing/preview/html?template={here}&v={shown}&theme={theme.applied}" sandbox="allow-popups allow-popups-to-escape-sandbox"
                  referrerpolicy="no-referrer"></iframe>
        {/key}
      </section>
    {/if}
    </div>
  </form>
{/if}

<style>
  .config { display: grid; gap: var(--s4); min-width: 0; container-type: inline-size; }
  /* From Sections on, the mail beside the editor, as tall as it; stacked below it on a narrow page. */
  .layout { display: grid; gap: var(--s5); min-width: 0; align-items: stretch; }
  @container (min-width: 860px) { .layout:not(.solo) { grid-template-columns: minmax(0, 1fr) minmax(0, 420px); } }
  .editor { display: grid; gap: var(--s4); align-content: start; min-width: 0; }
  .head p { margin: var(--s1) 0 0; display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; }
  .tpl { display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; font-size: var(--fs-md); color: var(--ink-2); }
  .tpl + .tpl { margin-top: var(--s2); }
  .tpl select { max-width: 260px; font-weight: 600; color: var(--ink); }
  .tpl input { flex: 0 1 260px; }
  .tpl .btn { white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; } /* one line in the button's height; its name stays whole for a reader */
  .tpl > span { min-width: 0; overflow-wrap: anywhere; }
  .steps { display: flex; gap: var(--s5); border-bottom: 1px solid var(--line); overflow-x: auto; scrollbar-width: none; }
  .steps button { flex: none; display: inline-flex; align-items: center; gap: 6px; height: 40px; padding: 0; border: 0; background: none; color: var(--ink-2); font-weight: 500; }
  .steps button:hover { color: var(--ink); }
  .steps button[aria-selected='true'] { color: var(--ink); font-weight: 600; box-shadow: inset 0 -2px 0 var(--accent); }
  .steps button:focus-visible { outline-offset: -2px; }
  .steps .n { font-size: var(--fs-xs); color: var(--ink-3); font-variant-numeric: tabular-nums; }
  .panel { display: grid; gap: var(--s3); min-width: 0; }
  .intro { margin: 0; color: var(--ink-2); max-width: 68ch; }
  .group { margin: var(--s2) 0 0; font-size: var(--fs-sm); text-transform: uppercase; letter-spacing: 0.06em; color: var(--ink-3); font-weight: 600; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr)); gap: var(--s2); }
  .card { border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius); padding: var(--s3); display: grid; gap: 6px; align-content: start; min-width: 0; }
  .card.off { background: transparent; }
  .card.off .meta, .card.off .picks, .card.off .opt { opacity: 0.55; }
  .top { display: flex; gap: var(--s2); align-items: flex-start; justify-content: space-between; }
  .name { margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  .via { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .meta { margin: 0; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: var(--fs-sm); color: var(--ink-2); }
  .alias { font-family: var(--mono); font-size: var(--fs-sm); color: var(--accent); background: var(--accent-soft); padding: 0 6px; border-radius: 4px; }
  .count, .n { font-variant-numeric: tabular-nums; }
  .pill { font-size: var(--fs-xs); padding: 1px 7px; border-radius: 999px; color: var(--ink-2); background: var(--hover); }
  .pill.warn { color: var(--warn); background: var(--warn-soft); }
  .picks { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; font-size: var(--fs-md); min-width: 0; }
  .picks .lead { font-size: var(--fs-sm); color: var(--ink-3); }
  .pick { display: inline-flex; gap: 5px; align-items: center; border: 1px solid var(--line); border-radius: 4px; padding: 2px 7px; background: var(--raised); max-width: 100%; }
  .pick .n { font-size: var(--fs-xs); color: var(--ink-3); }
  .chip { display: inline-flex; align-items: center; gap: 2px; font-family: var(--mono); font-size: var(--fs-sm); color: var(--accent); background: var(--accent-soft);
    border-radius: 4px; padding: 1px 2px 1px 6px; }
  .chip button { border: 0; background: none; color: inherit; font: inherit; padding: 0 4px; border-radius: 3px; }
  .chip button:hover { background: var(--hover); }
  .chip.unknown { color: var(--warn); background: var(--warn-soft); }
  .tagin { flex: 1 1 180px; font-size: var(--fs-sm); }
  .opt { font-size: var(--fs-sm); color: var(--ink-2); justify-self: start; }
  .switch { position: relative; display: inline-flex; flex: none; }
  .switch input { position: absolute; inset: 0; z-index: 1; opacity: 0; margin: 0; cursor: pointer; }
  .switch span { width: 30px; height: 18px; border-radius: 999px; background: var(--line-strong); position: relative; transition: background 0.15s var(--ease); }
  .switch span::after { content: ""; position: absolute; top: 2px; left: 2px; width: 14px; height: 14px; border-radius: 50%; background: var(--raised);
    box-shadow: 0 1px 2px rgb(0 0 0 / 0.25); transition: transform 0.15s var(--ease); }
  .switch input:checked + span { background: var(--accent); }
  .switch input:checked + span::after { transform: translateX(12px); }
  .switch input:focus-visible + span { outline: 2px solid var(--accent); outline-offset: 2px; }
  @media (prefers-reduced-motion: reduce) { .switch span, .switch span::after { transition: none; } }
  /* Delivery, as the mockup: its fields in one box, the rules always applied in another, then the save row */
  .fields { border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius); padding: var(--s3); display: grid; gap: var(--s3); min-width: 0; }
  .field.stack { display: grid; gap: 4px; font-size: var(--fs-md); color: var(--ink-2); }
  .writer, .status { display: grid; gap: 6px; min-width: 0; }
  .writer select { max-width: 340px; }
  .ok { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .lacks { margin: 0; padding-left: 1.2em; display: grid; gap: 2px; font-size: var(--fs-sm); color: var(--warn); }
  .fixed { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; font-size: var(--fs-md); color: var(--ink-2); }
  .fixed li::before { content: "🔒 "; font-size: var(--fs-xs); }
  .save { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  .save .note { flex: 1 1 200px; }
  .line { display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; }
  .field { display: inline-flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .input { min-width: 0; max-width: 100%; }
  textarea.input, .field .input:not(.num) { width: 100%; }
  .field .input.when { width: auto; }
  .num { width: 5em; }
  .sections { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s3); }
  .sec { border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius); padding: var(--s3); display: grid; gap: var(--s2); min-width: 0; }
  .sec.off { opacity: 0.6; }
  .sec > .line > .n { width: 1.5em; font-size: var(--fs-sm); color: var(--ink-3); font-variant-numeric: tabular-nums; }
  .heading { flex: 1 1 12ch; min-width: 0; font-weight: 600; }
  .prompt { font-family: var(--mono); font-size: var(--fs-sm); line-height: 1.5; resize: vertical; min-height: 7.5em; }
  .sec .num { width: 6.5em; }
  button.chip { padding: 1px 6px; border: 1px solid var(--line-strong); background: var(--raised); color: var(--ink-2); cursor: pointer; }
  button.chip:hover { border-color: var(--accent); color: var(--accent); }
  button.chip.on { border-color: transparent; background: var(--accent-soft); color: var(--accent); }
  .note { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .problem { margin: 0; font-size: var(--fs-sm); color: var(--danger); }
  .grow { flex: 1; }
  /* A trial's result, as the mockup: the paper's gold beside it, in the serif the mail is written in */
  .trial { border-left: 2px solid var(--paper-accent); background: var(--paper-note); padding: var(--s2) var(--s3); border-radius: 0 var(--radius) var(--radius) 0;
    display: grid; gap: 6px; min-width: 0; }
  .trial .t { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); text-transform: uppercase; letter-spacing: 0.05em; }
  .trial .text { margin: 0; font-family: var(--serif); font-size: 15px; line-height: 1.55; color: var(--paper-ink); white-space: pre-wrap; overflow-wrap: anywhere; }
  .note.warn { color: var(--warn); }
  .starters { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  .kind { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); }
  .hint { margin: 0; font-size: var(--fs-xs); color: var(--warn); }
  .nav, .actions { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .muted { color: var(--ink-3); }
  .preview { display: grid; grid-template-rows: auto minmax(640px, 1fr); gap: var(--s2); min-width: 0; }
  .preview h2 { margin: 0; font-size: var(--fs-sm); font-weight: 500; color: var(--ink-3); }
  iframe { width: 100%; height: 100%; border: 1px solid var(--line); border-radius: var(--radius); background: var(--paper); }
</style>
