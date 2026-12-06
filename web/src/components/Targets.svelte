<script lang="ts">
  // Settings → Sources → Outgoing webhooks (ADR 0067): targets, addresses of yours that loam calls when a
  // goal is done or a run ended: one event each, and only what its filters let through: a goal by its tags and
  // assignee, a run by its agent and outcome; none ticked lets all through. What it sends is the fields ticked on the
  // event's sample body (the server's, GET /targets), one box a line, a nested field whole, a `*_truncated` with its
  // own; below it, the body as it will be sent, as you tick. The address is write-only: once saved, only its host
  // shows. A new target, a new address, the switch, the event, a filter or a field, and a new secret each take the
  // 6-digit code (lib/freshcode: the server asks); a name, pausing and deleting don't. The signing secret shows once,
  // here, and is gone when dismissed. A target made when it took only the briefing has no event until you choose one.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';
  import StatusChip from './StatusChip.svelte';

  type Event = 'goal.done' | 'run.finished';
  type Filters = { tags: string[]; assignees: number[]; agents: number[]; outcomes: string[] };
  type Target = { id: number; name: string; host: string; own_network: boolean; event: Event | null; filters: Partial<Filters>;
    fields: string[]; enabled: boolean; health: 'ok' | 'needs_attention'; last_error: string | null };
  // Each event's sample body, every field on offer, and the fields a new target starts with
  type Shapes = Record<Event, { sample: { type: Event; timestamp: string; data: Record<string, unknown> }; ticked: string[] }>;
  type Delivery = { id: number; event: string; status: 'pending' | 'delivered' | 'dropped'; tries: number; answer: number | null; created_at: string };
  type Tested = { ok: boolean; said: string; first?: boolean }; // first: nothing was sent, it needs saving first

  const EVENTS: [Event, string][] = [['goal.done', 'A goal is done'], ['run.finished', 'An agent’s run ended']];
  // briefing.sent: deliveries written before it went, kept 30 days
  const WORDS: Record<string, string> = Object.fromEntries([...EVENTS, ['briefing.sent', 'The daily briefing went out']]);
  // The two fields that carry what someone wrote, in the words an earlier change gave them: each starts unticked
  const SAYS: Record<string, string> = {
    notes: 'Notes: everything you or an agent wrote in the goal. Whoever runs this address gets it.',
    summary: 'Summary: what the agent reported at the end of its run. Whoever runs this address gets it.',
  };
  const OUTCOMES: [string, string][] = [['ok', 'went well'], ['failed', 'failed'], ['stopped', 'were stopped']];
  const none = (): Filters => ({ tags: [], assignees: [], agents: [], outcomes: [] });

  let list = $state<Target[] | null>(null);
  // id null: a new one; `was`, `wasOwn`: its name and switch as saved (the name names the form while it's changed)
  let form = $state<{ id: number | null; was: string; wasOwn: boolean; name: string; url: string; own: boolean; event: Event | null;
    filters: Filters; fields: string[] } | null>(null);
  let shapes = $state<Shapes | null>(null);
  let agents = $state<{ id: number; name: string }[]>([]);
  let tested = $state<{ id: number | null; result: Tested } | null>(null);
  let error = $state('');
  let busy = $state(false); // saving, or a new secret on its way
  let testing = $state(false);
  let shown = $state<{ name: string; secret: string } | null>(null);
  let confirming = $state<number | null>(null);
  let renewing = $state<number | null>(null); // the target whose New secret asked for the code
  let open = $state<{ id: number; deliveries: Delivery[] } | null>(null);
  const gate = new FreshCode();
  let addButton = $state<HTMLButtonElement>();
  let copyButton = $state<HTMLButtonElement>();
  let nameInput = $state<HTMLInputElement>();

  const said = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');
  async function load() {
    const got = await api.get<{ targets: Target[]; events: Shapes }>('/targets');
    [list, shapes] = [got.targets, got.events];
  }
  onMount(() => {
    void load().catch(() => toast('Couldn’t load where loam sends events', { tone: 'error' }));
    void api.get<{ agents: { id: number; name: string }[] }>('/agents').then((r) => (agents = r.agents), () => {});
    void tagStore.load().catch(() => {});
  });

  const agentName = (id: number) => agents.find((a) => a.id === id)?.name ?? `Agent ${id} (gone)`;
  // What can be ticked: every tag and agent there is, and what a filter names that's gone, so it can be unticked
  const tagKeys = $derived([...new Set([...tagStore.list.map((t) => t.key), ...(form?.filters.tags ?? [])])]);
  const agentIds = (picked: number[]) => [...new Set([...agents.map((a) => a.id), ...picked])];
  const or = (words: string[]) => (words.length > 1 ? `${words.slice(0, -1).join(', ')} or ${words.at(-1)}` : words[0]);
  function describe(t: Target): string {
    const f = { ...none(), ...t.filters };
    const parts = t.event === 'goal.done'
      ? [f.tags.length && `tagged ${or(f.tags.map((k) => `#${tagStore.display(k)}`))}`, f.assignees.length && `assigned to ${or(f.assignees.map(agentName))}`]
      : [f.agents.length && `by ${or(f.agents.map(agentName))}`, f.outcomes.length && `that ${or(OUTCOMES.filter(([o]) => f.outcomes.includes(o)).map(([, w]) => w))}`];
    return [WORDS[t.event!], ...parts.filter(Boolean)].join(' · ');
  }
  const sends = (t: Target) => (t.fields.length ? `Sends ${t.fields.join(', ')}` : 'Sends the event and its time only');

  // The sample's lines: a field and its `*_truncated`, which goes with it. A value on one line, as JSON.
  const ticked = (event: Event | null) => (event && shapes ? [...shapes[event].ticked] : []);
  const inline = (v: unknown) => JSON.stringify(v, null, 1).replace(/\s*\n\s*/g, ' ');
  const sample = $derived(form?.event && shapes ? shapes[form.event].sample : null);
  const lines = $derived(sample ? Object.entries(sample.data).filter(([k]) => !k.endsWith('_truncated')).map(([k, v]) => (
    { key: k, text: [`"${k}": ${inline(v)}`, ...(`${k}_truncated` in sample.data ? [`"${k}_truncated": false`] : [])] })) : []);
  // What a delivery would hold, as the server trims it (loam.targets.trim)
  const preview = $derived(sample && form ? { ...sample, data: Object.fromEntries(
    Object.entries(sample.data).filter(([k]) => form!.fields.includes(k.replace(/_truncated$/, '')))) } : null);

  function reset() {
    gate.done();
    [error, tested, renewing, confirming] = ['', null, null, null];
  }

  async function edit(t: Target | null) {
    reset();
    form = t ? { id: t.id, was: t.name, wasOwn: t.own_network, name: t.name, url: '', own: t.own_network, event: t.event,
      filters: { ...none(), ...$state.snapshot(t.filters) }, fields: [...t.fields] }
      : { id: null, was: '', wasOwn: false, name: '', url: '', own: false, event: 'goal.done', filters: none(), fields: ticked('goal.done') };
    await tick();
    nameInput?.focus();
  }

  async function close() {
    form = null;
    reset();
    await tick();
    addButton?.focus();
  }

  // A test takes no code, so loam tests a new address as without the switch, and a saved one as it was saved: one that
  // needs the switch is tested once it's saved with the code.
  async function test() {
    if (!form || testing) return;
    if (form.url ? form.own : form.own !== form.wasOwn) {
      tested = { id: form.id, result: { ok: false, said: 'Save it first, then send a test.', first: true } };
      return;
    }
    testing = true;
    error = '';
    try {
      if (!form.event) return void (tested = { id: form.id, result: { ok: false, said: 'Choose when to tell it first.' } });
      // fields only once the sample loaded (it shows them): else the server's own four, never none
      const shape = { event: form.event, ...(shapes ? { fields: form.fields } : {}) };
      const body = form.url ? { url: form.url, name: form.name || undefined, ...shape } : { target_id: form.id, ...shape };
      tested = { id: form.id, result: await api.post<Tested>('/targets/test', body) };
    } catch (err) {
      tested = { id: form.id, result: { ok: false, said: said(err) } };
    } finally {
      testing = false;
    }
  }

  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (!form || busy) return;
    if (!form.event) return void (error = 'Choose when to tell it.');
    busy = true;
    error = '';
    try {
      const body = { name: form.name, own_network: form.own, event: form.event, filters: form.filters,
        ...(shapes ? { fields: form.fields } : {}), ...(form.url ? { url: form.url } : {}) };
      if (form.id === null) {
        const made = await api.post<Target & { secret: string }>('/targets', gate.with(body));
        shown = { name: made.name, secret: made.secret };
      } else {
        await api.patch(`/targets/${form.id}`, gate.with(body));
        toast(`${form.name} saved`);
      }
      form = null;
      reset();
      await load();
      await tick();
      (shown ? copyButton : addButton)?.focus();
    } catch (err) {
      if (!gate.caught(err)) error = said(err);
    } finally {
      busy = false;
    }
  }

  async function pause(t: Target) {
    try {
      await api.patch(`/targets/${t.id}`, { enabled: !t.enabled });
      await load();
    } catch (err) {
      toast(said(err), { tone: 'error' });
    }
  }

  async function renew(t: Target) {
    if (busy) return;
    if (renewing !== t.id) {
      reset();
      renewing = t.id;
    }
    busy = true;
    try {
      const { secret } = await api.post<{ secret: string }>(`/targets/${t.id}/secret`, gate.with({}));
      shown = { name: t.name, secret };
      reset();
      await tick();
      copyButton?.focus();
    } catch (err) {
      if (!gate.caught(err)) {
        renewing = null;
        toast(said(err), { tone: 'error' });
      }
    } finally {
      busy = false;
    }
  }

  async function remove(t: Target) {
    try {
      await api.del(`/targets/${t.id}`);
      toast(`${t.name} deleted`);
      reset();
      await load();
      await tick();
      addButton?.focus();
    } catch (err) {
      toast(said(err), { tone: 'error' });
    }
  }

  async function deliveries(t: Target) {
    if (open?.id === t.id) return void (open = null);
    try {
      open = { id: t.id, deliveries: (await api.get<{ deliveries: Delivery[] }>(`/targets/${t.id}/deliveries`)).deliveries };
    } catch (err) {
      toast(said(err), { tone: 'error' });
    }
  }

  async function copy(text: string, field: HTMLElement | null) {
    try {
      await navigator.clipboard.writeText(text);
      toast('Secret copied');
    } catch {
      if (field instanceof HTMLInputElement) field.select();
      toast('Couldn’t copy; it’s selected, press Ctrl+C', { tone: 'error' });
    }
  }

  const status = (t: Target) => (!t.event ? { status: 'attention' as const, label: 'Needs attention' } : !t.enabled ? { status: 'off' as const, label: 'Paused' }
    : t.health === 'needs_attention' ? { status: 'attention' as const, label: 'Needs attention' } : { status: 'ok' as const, label: 'OK' });
  const outcome = (d: Delivery) => (d.status === 'delivered' ? 'Delivered' : d.status === 'dropped' ? 'Dropped' : d.tries ? `Will try again (${d.tries} tried)` : 'Waiting');
</script>

{#snippet editor()}
  {#if form}
    <form class="form" onsubmit={save} aria-label={form.id === null ? 'Add a target' : `Change ${form.was}`}>
      <label class="field"><span>Name</span>
        <input class="input" bind:this={nameInput} bind:value={form.name} maxlength="100" placeholder="Home Assistant" required />
      </label>
      <label class="field"><span>{form.id === null ? 'Address' : 'New address (leave empty to keep it)'}</span>
        <input class="input mono" type="url" bind:value={form.url} maxlength="2000" required={form.id === null} autocomplete="off" spellcheck="false"
          placeholder="https://…" oninput={() => (tested = null)} aria-describedby="target-url-hint" />
      </label>
      <p class="hint" id="target-url-hint">The tool’s webhook address. loam keeps it secret: once saved, only its host shows.</p>
      <label class="check"><input type="checkbox" bind:checked={form.own} onchange={() => (tested = null)} />
        <span>This is on my own network<small>Your home network or tailnet, like Home Assistant at homeassistant.local. loam then also calls private addresses there, and plain http://. Never loam itself.</small></span>
      </label>
      <fieldset>
        <legend>Tell it when</legend>
        {#each EVENTS as [value, label] (value)}
          <label class="check"><input type="radio" name="target-event" {value} bind:group={form.event}
            onchange={() => ((form!.filters = none()), (form!.fields = ticked(form!.event)))} /><span>{label}</span></label>
        {/each}
      </fieldset>
      {#if form.event === 'goal.done'}
        <fieldset>
          <legend>Only goals tagged</legend>
          <div class="picks">
            {#each tagKeys as key (key)}<label class="check"><input type="checkbox" value={key} bind:group={form.filters.tags} /><span>#{tagStore.display(key)}</span></label>{/each}
          </div>
          <p class="hint">None ticked: any goal, tagged or not.</p>
        </fieldset>
        <fieldset>
          <legend>Only goals assigned to</legend>
          <div class="picks">
            {#each agentIds(form.filters.assignees) as id (id)}<label class="check"><input type="checkbox" value={id} bind:group={form.filters.assignees} /><span>{agentName(id)}</span></label>{/each}
          </div>
          <p class="hint">None ticked: any goal, assigned or not.</p>
        </fieldset>
      {:else if form.event === 'run.finished'}
        <fieldset>
          <legend>Only runs by</legend>
          <div class="picks">
            {#each agentIds(form.filters.agents) as id (id)}<label class="check"><input type="checkbox" value={id} bind:group={form.filters.agents} /><span>{agentName(id)}</span></label>{/each}
          </div>
          <p class="hint">None ticked: every agent’s.</p>
        </fieldset>
        <fieldset>
          <legend>Only runs that</legend>
          <div class="picks">
            {#each OUTCOMES as [value, label] (value)}<label class="check"><input type="checkbox" {value} bind:group={form.filters.outcomes} /><span>{label}</span></label>{/each}
          </div>
          <p class="hint">None ticked: however they went.</p>
        </fieldset>
      {/if}
      {#if sample && preview}
        <fieldset>
          <legend>What it sends</legend>
          <p class="hint">Tick the fields it gets. The event and its time always go; nothing else ever does.</p>
          <div class="json">
            <code class="line">{'{'}</code>
            <code class="line in">"type": "{sample.type}",</code>
            <code class="line in">"timestamp": "{sample.timestamp}",</code>
            <code class="line in">"data": {'{'}</code>
            {#each lines as line, i (line.key)}
              <label class="line pick"><input type="checkbox" value={line.key} bind:group={form.fields} />
                <span><code>{line.text.join(',\n')}{i < lines.length - 1 ? ',' : ''}</code>{#if SAYS[line.key]}<small>{SAYS[line.key]}</small>{/if}</span>
              </label>
            {/each}
            <code class="line in">{'}'}</code>
            <code class="line">{'}'}</code>
          </div>
        </fieldset>
        <figure class="preview">
          <figcaption>As it will be sent</figcaption>
          <pre>{JSON.stringify(preview, null, 2)}</pre>
        </figure>
      {/if}
      {#if tested && tested.id === form.id}<p class="tested" class:ok={tested.result.ok} class:first={tested.result.first} role="status">{tested.result.said}</p>{/if}
      {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <div class="buttons">
        <button class="btn" type="button" onclick={test} disabled={testing || (form.id === null && !form.url)}>{testing ? 'Sending…' : 'Send a test'}</button>
        <button class="btn primary" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
        <button class="btn quiet" type="button" onclick={close}>Cancel</button>
      </div>
    </form>
  {/if}
{/snippet}

<section aria-labelledby="targets-h">
  <div class="head">
    <h2 id="targets-h">Outgoing webhooks</h2>
    <button class="btn" bind:this={addButton} onclick={() => edit(null)}>Add</button>
  </div>
  <p class="lead">loam can tell another tool, such as Home Assistant, n8n or Zapier, when a goal is done or an agent’s run ended, all of them or only those you pick. It sends only the fields you tick: a goal’s notes or a run’s summary only if you tick them, and never comments, attachments, transcripts or what an agent’s tools sent or got.</p>

  {#if shown}
    <div class="once" role="status">
      <strong>Copy {shown.name}’s signing secret now. It won’t be shown again.</strong>
      <div class="copyrow">
        <input class="input mono" readonly value={shown.secret} aria-label="Signing secret" onfocus={(e) => e.currentTarget.select()} />
        <button class="btn primary" bind:this={copyButton} onclick={(e) => copy(shown!.secret, e.currentTarget.previousElementSibling as HTMLElement)}>Copy</button>
      </div>
      <p class="hint">A tool that checks signatures needs it. Home Assistant and Zapier don’t: there, the address is the secret.</p>
      <button class="btn quiet" onclick={() => (shown = null)}>Done, I’ve stored it</button>
    </div>
  {/if}

  {#if form?.id === null}{@render editor()}{/if}

  {#if list === null}
    <p class="muted">Loading…</p>
  {:else if !list.length}
    <p class="empty">None yet. Add one with the webhook address another tool gives you.</p>
  {:else}
    <ul class="list" aria-label="Targets">
      {#each list as t (t.id)}
        <li>
          <div class="row">
            <StatusChip {...status(t)} />
            <div class="what">
              <span class="name">{t.name}</span>
              <span class="meta"><span class="mono">{t.host}</span>{#if t.own_network} · on your own network{/if}</span>
              {#if t.event}<span class="meta">{describe(t)}</span><span class="meta">{sends(t)}</span>{/if}
              {#if !t.enabled}<span class="meta">Paused: loam sends nothing until you resume it.</span>{/if}
              {#if t.last_error && (t.enabled || !t.event)}<span class="warn">{t.last_error}</span>{/if}
            </div>
          </div>
          <div class="buttons">
            <button class="btn small" onclick={() => edit(t)} aria-label="Change {t.name}">Change</button>
            <button class="btn small" onclick={() => pause(t)} aria-label="{t.enabled ? 'Pause' : 'Resume'} {t.name}">{t.enabled ? 'Pause' : 'Resume'}</button>
            <button class="btn small" onclick={() => renew(t)} aria-label="New secret for {t.name}">New secret</button>
            <button class="btn small" onclick={() => deliveries(t)} aria-expanded={open?.id === t.id} aria-label="Deliveries to {t.name}">Deliveries</button>
            <button class="btn small quiet danger" onclick={() => ((confirming = t.id), gate.done(), (renewing = null))} aria-label="Delete {t.name}">Delete</button>
          </div>
          {#if renewing === t.id && gate.asked}
            <div class="code">
              <CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={() => renew(t)} />
              <p class="hint">The old secret stops working at once.</p>
              <div class="buttons"><button class="btn primary small" onclick={() => renew(t)} disabled={busy}>New secret</button>
                <button class="btn quiet small" onclick={() => (renewing = null)}>Cancel</button></div>
            </div>
          {/if}
          {#if confirming === t.id}
            <div class="confirm">
              <span>Delete {t.name}? loam stops sending to it at once.</span>
              <div class="buttons"><button class="btn danger small" onclick={() => remove(t)}>Delete</button>
                <button class="btn quiet small" onclick={() => (confirming = null)}>Cancel</button></div>
            </div>
          {/if}
          {#if form?.id === t.id}{@render editor()}{/if}
          {#if open?.id === t.id}
            {#if open.deliveries.length}
              <ul class="deliveries" aria-label="Deliveries to {t.name}">
                {#each open.deliveries as d (d.id)}
                  <li><span>{WORDS[d.event] ?? d.event}</span><span class:bad={d.status === 'dropped'}>{outcome(d)}{#if d.answer} · {d.answer}{/if}</span><span class="meta">{ago(d.created_at)}</span></li>
                {/each}
              </ul>
            {:else}
              <p class="meta">Nothing sent in the last 30 days.</p>
            {/if}
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</section>

<style>
  section { margin-top: var(--s6); max-width: 640px; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); text-wrap: pretty; }
  .list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .list > li { display: grid; gap: var(--s2); padding: var(--s3) 0; border-bottom: 1px solid var(--line); }
  .row { display: flex; gap: var(--s3); align-items: baseline; }
  .what { display: grid; gap: 2px; min-width: 0; }
  .name { font-weight: 600; overflow-wrap: anywhere; }
  .meta { font-size: var(--fs-sm); color: var(--ink-3); overflow-wrap: anywhere; text-wrap: pretty; }
  .mono { font-family: var(--mono); }
  .warn, .error, .bad { color: var(--danger); font-size: var(--fs-sm); margin: 0; text-wrap: pretty; }
  .buttons { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .small { height: 32px; font-size: var(--fs-sm); }
  .form { display: grid; gap: var(--s3); padding: var(--s3); border: 1px solid var(--line); border-radius: var(--radius); margin-bottom: var(--s3); }
  .form .field .input { width: 100%; }
  .check { display: flex; gap: var(--s2); align-items: flex-start; font-size: var(--fs-sm); }
  .check input { margin-top: 3px; flex: none; }
  .check small { display: block; color: var(--ink-3); font-size: var(--fs-xs); text-wrap: pretty; }
  fieldset { border: 0; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  legend { font-size: var(--fs-sm); font-weight: 600; margin-bottom: var(--s2); padding: 0; }
  /* staff-engineer: a long list of tags scrolls; each box in it is focusable, so the keyboard reaches all */
  .picks { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s4); max-height: 12rem; overflow-y: auto; }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  /* The sample: one line a field, its tick box in the margin; long values wrap, so 360px never scrolls sideways */
  .json { display: grid; font-family: var(--mono); font-size: var(--fs-sm); }
  .json code, .preview pre { font-family: var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }
  .line { padding-left: 1.75rem; }
  .line.in { padding-left: 2.75rem; }
  /* staff-engineer: each box 28px from the next, so it's a 24px target (WCAG 2.5.8) */
  .pick { display: grid; grid-template-columns: 1.75rem 1fr; align-items: start; min-height: 28px; padding: 2px 0 2px 1rem; cursor: pointer; }
  .pick input { margin: 3px 0 0; }
  .pick small { display: block; font-family: var(--font); color: var(--ink-2); font-size: var(--fs-xs); text-wrap: pretty; }
  .preview { margin: 0; display: grid; gap: var(--s1); }
  .preview figcaption { font-size: var(--fs-sm); font-weight: 600; }
  .preview pre { margin: 0; padding: var(--s2) var(--s3); font-size: var(--fs-sm); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); }
  .tested { margin: 0; font-size: var(--fs-sm); color: var(--danger); text-wrap: pretty; }
  .tested.ok { color: var(--ok); }
  .tested.first { color: var(--ink-2); }
  .code, .confirm { display: grid; gap: var(--s2); font-size: var(--fs-sm); }
  .once { display: grid; gap: var(--s2); padding: var(--s4); margin-bottom: var(--s4); border: 1px solid var(--accent); border-radius: var(--radius); background: var(--accent-soft); }
  .copyrow { display: flex; gap: var(--s2); }
  .copyrow .input { flex: 1; min-width: 0; font-size: var(--fs-sm); }
  .once .quiet { justify-self: start; }
  .deliveries { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s1); font-size: var(--fs-sm); }
  .deliveries li { display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
</style>
