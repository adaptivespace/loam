<script lang="ts">
  // Notes' Make it intelligent (#91, ADR 0039's and 0062's amendments): a native modal <dialog> (Esc closes it, full
  // screen on a phone) with the short list that takes you as far as asking about your notes, in order: agents on this
  // computer, what they run on, your assistant. Each is done or not by what loam says now, never by what this browser
  // kept, so closing it anywhere and opening it again, after a reload too, goes on at the first step missing; the done ones
  // are ticked, and only the first missing one is open.
  // 1. Agents on this computer (GET /agent-setup `here`): loam can't start containers (ADR 0004), so it shows the one
  //    command, install.sh --agents (which also starts them when they're installed but stopped: `runtimes` set), with Copy, and asks again every few seconds while it's open, until they're here. A
  //    request that fails meanwhile (loam restarts as the command finishes) is asked again, unsaid.
  // 2. What they run on: Settings → Agents → Providers' own cards (Providers.svelte, ADR 0071), as Setup's Agents step
  //    shows them; done once one works with a runtime the runner has (lib/providers `works`), and its flow's dialog is
  //    closed, so its last screen is seen.
  // 3. Your knowledge base (#93, POST /reading/knowledge/setup with `base_id`, loam.knowledge_setup): one summary and one
  //    button that sets up everything, all or nothing: your assistant when you have no chief of staff (Assistant, saying
  //    what it may do, what it runs on, its model and its spending cap: GET /agent-setup/assistant), or your chief of staff
  //    let read your notes, said; the curator, or the one that files your reading now, named; the wiki's folder and the
  //    index loam keeps; AGENTS.md; filing each evening and a check each week. The times, the curator's clearance and its
  //    instructions are under Change; only a raised clearance asks for the 6-digit code. Where your articles go elsewhere
  //    already, that's said and kept unless you tick the move. Done once GET /reading/knowledge/setup says it's complete.
  //    "Only the assistant" stays the quieter choice (POST /agent-setup/assistant, #91): then ⌘J on a selection asks it.
  // 4. The notes you have (#95, NotesBacklog): once the base is set up, loam has counted them, without an agent, and asks
  //    how the curator works through them: only new and changed notes, a number each evening, or all of them now when
  //    there are few. Done once you chose, or when there's nothing to work through. The organise proposal (#94) comes
  //    later, on the Notes page: the curator adding to a note meanwhile doesn't keep it from being organised.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { LEVEL_MEANS, LEVEL_NAMES, NEW_AGENT, SOURCE_LEVELS, type Agent, type SourceLevel } from '../lib/agents';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { bind } from '../lib/keys';
  import type { Vault } from '../lib/knowledge';
  import { DAY_WORDS, intelligentBody, stoppers, type Intelligent } from '../lib/knowledgesetup';
  import { agentsCommand, runsOn, works, type Plan, type Providers as Cards } from '../lib/providers';
  import { DAYS } from '../lib/recur';
  import type { Day } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';
  import NotesBacklog from './NotesBacklog.svelte';
  import Providers from './Providers.svelte';

  /** vault: the notes made intelligent (the base kept in loam). onclose: closed. ondone: your assistant reads them, or
   *  the base is set up, for the page to read them again. */
  let { vault, onclose, ondone }: { vault: Vault; onclose: () => void; ondone: () => void } = $props();

  const uid = $props.id();
  const ASK_EVERY = 5000; // ms between two asks whether agents are here, while step 1 is open
  let dialog = $state<HTMLDialogElement>();
  let here = $state<boolean | null>(null);
  let runtimes = $state<string[] | null>(null);
  let connected = $state<boolean | null>(null);
  let chief = $state<Agent | null | undefined>(undefined); // undefined: not read yet; null: none picked
  let reads = $state(false);
  let error = $state('');
  let busy = $state(false);
  let made = $state<string | null>(null); // what the last press made or changed, said once it's done
  // What a new agent would run on (GET /agent-setup/assistant), said before you press; null: not known (yet)
  let plan = $state<Plan | null>(null);
  let st = $state<Intelligent | null>(null); // the knowledge setup, for this base
  let curators = $state<Agent[]>([]);
  let only = $state(false); // Only the assistant was pressed: the list ends there
  let zone = $state('');
  let soul = $state('');
  let when = $state({ filing: '21:00', lintDay: 'sun' as Day, lint: '20:00' });
  let chosen = $state<SourceLevel | null>(null); // the curator's clearance, as raised under Change
  let move = $state(false);
  let problem = $state<string[]>([]);
  // step 4: the notes you had, once the base is set up (GET /vaults/{id}/backlog); null: not read yet
  let backlog = $state<{ available: boolean; chosen: boolean; left: number } | null>(null);
  const gate = new FreshCode();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let closed = false;

  const STEPS = ['Agents on this computer', 'What your agents run on', 'Your knowledge base', 'The notes you have'] as const;
  const done = $derived([here === true, connected === true, st?.complete === true, !!backlog && (!backlog.available || backlog.chosen || backlog.left === 0)]);
  const loaded = $derived(here !== null && (!here || connected !== null) && (!here || !connected || (chief !== undefined && st !== null))
    && (!st?.complete || backlog !== null));
  const current = $derived(loaded && !only ? done.indexOf(false) : -1); // -1: loading, or every step done (or only the assistant)
  const curator = $derived(st?.agent ? curators.find((a) => a.id === st!.agent!.id) ?? null : null); // the one filing your reading now
  const start = $derived<SourceLevel>(curator?.clearance ?? NEW_AGENT);
  const clearance = $derived(chosen && SOURCE_LEVELS.indexOf(chosen) >= SOURCE_LEVELS.indexOf(start) ? chosen : start);
  const stuck = $derived(st ? stoppers(st) : []);
  const elsewhere = $derived(st?.reading_to && st.reading_to.id !== vault.id ? st.reading_to : null); // your articles go there now
  const curatorName = $derived(st?.agent?.name ?? 'Curator');
  let headings: HTMLElement[] = $state([]);

  const words = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');

  onMount(() => {
    dialog?.showModal();
    void load();
    const unbind = bind({}, { exclusive: true, priority: 4 }); // the Notes page's keys don't reach under the dialog
    return () => {
      closed = true;
      clearTimeout(timer);
      unbind();
    };
  });

  /** What's in place, from the first step on: each later one is read only once the one before is done. */
  async function load() {
    error = '';
    try {
      const s = await api.get<{ here: boolean; runtimes: string[] }>('/agent-setup');
      [here, runtimes] = [s.here, s.runtimes];
      if (!here) return ask();
      connected = works(await api.get<Cards>('/providers'));
      if (connected) await readBase();
    } catch (err) {
      error = words(err);
    }
  }

  /** Step 1, open: asked again until agents are here, then on to the next step. Quiet while loam restarts. */
  function ask() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (closed) return;
      const s = await api.get<{ here: boolean; runtimes: string[] }>('/agent-setup').catch(() => null);
      if (closed) return;
      if (s?.here) return void load();
      if (s) runtimes = s.runtimes;
      ask();
    }, ASK_EVERY);
  }

  /** Your chief of staff, whether it reads the base, and the knowledge setup for it. */
  async function readBase() {
    const [a, v, s, z] = await Promise.all([api.get<{ agents: Agent[]; chief_of_staff_id: number | null }>('/agents'),
      api.get<{ vaults: Vault[] }>('/vaults'), api.get<Intelligent>(`/reading/knowledge/setup?base_id=${vault.id}`),
      api.get<{ timezone: string }>('/timezone')]);
    chief = a.agents.find((x) => x.id === a.chief_of_staff_id) ?? null;
    curators = a.agents;
    reads = !!v.vaults.find((x) => x.id === vault.id)?.chief_reads;
    [st, zone] = [s, z.timezone];
    if (s.complete) backlog = await api.get<{ available: boolean; chosen: boolean; left: number }>(`/vaults/${vault.id}/backlog`);
    if (!soul) soul = s.soul ?? '';
    // It asks the provider for its models: not waited for, and the button works without it (the press says any refusal)
    if (chief === null || !s.agent) api.get<Plan>('/agent-setup/assistant').then((p) => (plan = p), () => (plan = null));
  }

  // The open step's heading takes the focus as it opens (the last line once all are done), so the keyboard and a screen
  // reader follow the list.
  let ending = $state<HTMLElement>();
  let shown: number | null = null;
  $effect(() => {
    if (!loaded || current === shown) return;
    shown = current;
    void tick().then(() => (current < 0 ? ending : headings[current])?.focus());
  });

  /** Step 2's cards, read (again): once one works, on to your assistant; while its flow's dialog is still open (ChatGPT's
   *  "Connected", a key's credit, Claude's Check again), once that's closed, so nothing it says is cut off. The listener
   *  is on that dialog itself: Providers takes it out of the page as it closes, so the event never reaches this one. */
  let waiting: HTMLDialogElement | null = null;
  function cards(c: Cards) {
    const open = works(c) ? dialog?.querySelector<HTMLDialogElement>('dialog[open]') ?? null : null;
    if (open && open !== waiting) open.addEventListener('close', () => advance(true), { once: true });
    waiting = open;
    if (!open) advance(works(c));
  }
  function advance(ok: boolean) {
    waiting = null;
    connected = ok;
    if (ok) readBase().catch((err) => (error = words(err)));
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text); // no clipboard (plain http): a TypeError, caught here
      toast('Command copied');
    } catch {
      toast('Couldn’t copy: select it and copy it yourself', { tone: 'error' });
    }
  }

  /** Only the assistant (#91): made, or your chief of staff let read your notes; the list ends there. */
  async function assistant() {
    busy = true;
    error = '';
    try {
      const r = await api.post<{ agent: Agent; made: boolean }>('/agent-setup/assistant', { vault_id: vault.id, agent_id: chief?.id ?? null });
      made = r.made ? `loam made ${r.agent.name}, your assistant.` : `${r.agent.name} reads your notes now.`;
      await readBase();
      only = reads;
      if (reads) ondone();
    } catch (err) {
      error = words(err);
      if (err instanceof HttpError && err.code === 'setup_changed') await readBase().catch(() => {});
    } finally {
      busy = false;
    }
  }

  /** The one button: everything at once, or nothing (loam.knowledge_setup). Pressed again, it finishes what's left. */
  async function intelligent() {
    if (busy || !st) return;
    busy = true;
    [error, problem] = ['', []];
    try {
      await api.post('/reading/knowledge/setup', gate.with(intelligentBody(st, { chief: chief ?? null, reads, soul, when, clearance, start, move })));
      gate.done();
      made = `${chief ? '' : 'loam made Assistant, your assistant.'}`;
      await readBase();
      ondone();
    } catch (err) {
      if (gate.caught(err)) return;
      if (err instanceof HttpError && err.code === 'setup_incomplete') {
        problem = ((err.body?.missing as { text: string }[] | undefined) ?? []).map((i) => i.text);
        if (!problem.length) problem = [err.message];
      } else {
        error = err instanceof HttpError && err.status !== 0 ? `${err.message}. Nothing was changed, unless it says otherwise: try again, it’s safe.`
          : 'Can’t reach loam. Check your connection, then try again: it’s safe.';
      }
      if (err instanceof HttpError && (err.code === 'setup_changed' || err.status >= 500)) await readBase().catch(() => {});
    } finally {
      busy = false;
    }
  }

  function close() {
    dialog?.close();
    onclose();
  }
</script>

<dialog bind:this={dialog} class="intelligent" aria-modal="true" aria-labelledby="{uid}-h" oncancel={(e) => { e.preventDefault(); close(); }}>
  <header>
    <h2 id="{uid}-h">Make it intelligent</h2>
    <button type="button" class="iconbtn" aria-label="Close" onclick={close}><Icon name="close" size={18} /></button>
  </header>
  <p class="lead">Ask an assistant about your notes, and let a curator file them into a wiki. You can close this at any time: your notes keep working, and you go on here where you left off.</p>

  {#if error}<p class="error" role="alert">{error} {#if !loaded}<button type="button" class="link" onclick={load}>Try again</button>{/if}</p>{/if}
  {#if !loaded && !error}<p class="hint" role="status">Loading…</p>{/if}

  <ol class="steps">
    {#each STEPS as title, i (title)}
      <li class:open={i === current} class:done={loaded && done[i]}>
        <h3 tabindex="-1" bind:this={headings[i]}>
          <span class="mark" aria-hidden="true">{loaded && done[i] ? '✓' : i + 1}</span>{title}{#if loaded && done[i]}<span class="sr-only"> (done)</span>{/if}
        </h3>
        {#if i === current && i === 0}
          {#if runtimes?.length}
            <p>Agents run on the computer loam runs on. They’re installed there, but not running. To start them, run this there, in the folder where you downloaded <code>install.sh</code>:</p>
          {:else}
            <p>Agents run on the computer loam runs on, and loam was installed without them. To add them, run this there, in the folder where you downloaded <code>install.sh</code>:</p>
          {/if}
          <div class="cmd"><code>{agentsCommand(runtimes)}</code><button type="button" class="btn" aria-label="Copy the command that adds agents" onclick={() => copy(agentsCommand(runtimes))}>Copy</button></div>
          <p class="hint">It takes a few minutes. If it asks which subscription your agents use, you can answer <code>none</code> and choose in the next step. Installed loam in another folder? Add <code>--dir FOLDER</code>.</p>
          <p class="hint" role="status">This list moves on by itself once it’s done.</p>
        {:else if i === current && i === 1}
          <p>Agents run on a subscription you have, or an API key. Connect one:</p>
          <Providers level={3} onchange={cards} />
        {:else if i === current && i === 2 && st}
          {#if stuck.length}
            <p>First, change these, which only you can:</p>
            <ul class="may">{#each stuck as m (m.text)}<li>{m.text}</li>{/each}</ul>
          {/if}
          <p>loam sets up, in one go:</p>
          <ul class="may">
            {#if chief === null}
              <li>your assistant, called Assistant: it answers when you ask about your notes, changes a passage when you ask it to (you keep the change or undo it), and tells you what needs you;</li>
            {:else if chief && !reads}
              <li>{chief.name}, your chief of staff, may read every note in {vault.name}, to answer you about them. Nothing else about {chief.name} changes;</li>
            {/if}
            {#if st.agent}
              <li>{st.agent.name}, your curator, files the notes you write in {vault.name} too, into its own folder there;</li>
            {:else}
              <li>a curator, called Curator: each evening it files what lasts in your new notes, and in the articles you add in the Reader, as linked notes in a wiki. It only adds to your notes, and never changes your words;</li>
            {/if}
            <li>the wiki’s folder, <code>{st.base.folder}</code>, with an index of it that loam keeps up to date;</li>
            {#if !st.base.agents_md}<li>a note, <code>AGENTS.md</code>, that explains how it’s laid out. You can edit it;</li>{/if}
            <li>filing every evening at {when.filing}, and a check of the whole wiki every {DAY_WORDS[when.lintDay]} at {when.lint}: broken links, notes nothing links to, missing properties{zone ? ` (${zone} time)` : ''}.</li>
          </ul>
          <p>The notes you have now stay where they are, as they are. The curator then proposes a place in the wiki for each, and nothing moves until you say so on the Notes page. It files what you write from now on. Next, you choose whether it works through the notes you have, and how fast.</p>
          {#if elsewhere}
            <p>Articles you add in the Reader are filed in {elsewhere.name}, and stay there.</p>
            <label class="tick"><input type="checkbox" bind:checked={move} /> File them in {vault.name} instead</label>
          {:else}
            <p>Articles you add in the Reader are filed here too.</p>
          {/if}
          {#if plan && chief === null}<p>{runsOn(plan, 'Your assistant')}</p>{/if}
          {#if plan && !st.agent}<p>{runsOn(plan, 'The curator')}</p>{/if}
          <details class="more">
            <summary>Change</summary>
            <div class="change">
              <label class="field"><span>Filing, every evening at</span><input class="input time" type="time" bind:value={when.filing} required /></label>
              <div class="pair">
                <label class="field"><span>The check, every week on</span>
                  <select class="input" bind:value={when.lintDay}>{#each DAYS as d (d)}<option value={d}>{DAY_WORDS[d]}</option>{/each}</select></label>
                <label class="field"><span>at</span><input class="input time" type="time" bind:value={when.lint} required /></label>
              </div>
              <label class="field"><span>What {curatorName} may read</span>
                <select class="input" value={clearance} onchange={(e) => (chosen = e.currentTarget.value as SourceLevel)} aria-describedby="{uid}-level">
                  {#each SOURCE_LEVELS.slice(SOURCE_LEVELS.indexOf(start)) as l (l)}<option value={l}>{LEVEL_NAMES[l]}</option>{/each}
                </select>
              </label>
              <p class="hint" id="{uid}-level">{LEVEL_NAMES[clearance]}: {LEVEL_MEANS[clearance]}{clearance !== start ? ' This asks for the 6-digit code your authenticator shows.' : ''}</p>
              {#if !st.agent}
                <label class="field"><span>{curatorName}’s instructions</span><textarea class="input soul" bind:value={soul} rows="8" spellcheck="false"></textarea></label>
              {/if}
            </div>
          </details>
          {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
          {#if problem.length}<div class="error" role="alert"><p>Nothing was changed:</p><ul class="may">{#each problem as p (p)}<li>{p}</li>{/each}</ul></div>{/if}
          <div class="row end">
            {#if chief === null || !reads}<button type="button" class="link" disabled={busy} onclick={assistant}>Only the assistant</button>{/if}
            <button type="button" class="btn primary" disabled={busy || stuck.length > 0} onclick={intelligent}>{busy ? 'Setting it up…' : 'Make it intelligent'}</button>
          </div>
        {:else if i === current && i === 3}
          <NotesBacklog {vault} mode="step" onchosen={(b) => (backlog = b)} />
        {/if}
      </li>
    {/each}
  </ol>

  {#if loaded && current < 0}
    <p tabindex="-1" class="said" role="status" bind:this={ending}>{made ?? ''}{only ? '' : ` Your notes are intelligent: ${curatorName} files what you write each evening, and checks the wiki every week.`} Select text in a note and press ⌘J (Ctrl+J on Windows and Linux) to ask {chief?.name ?? 'your assistant'} about it.</p>
    <div class="row end"><button type="button" class="btn primary" onclick={close}>Done</button></div>
  {/if}
</dialog>

<style>
  dialog.intelligent { width: min(100% - 2 * var(--s4), 640px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  header { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  h2 { margin: 0; font-size: var(--fs-lg); font-weight: var(--title-weight); }
  h3 { display: flex; align-items: center; gap: var(--s2); margin: 0; font-size: var(--fs-md); font-weight: 600; outline: none; color: var(--ink-3); }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  .lead { margin: var(--s2) 0 var(--s4); color: var(--ink-2); }
  .steps { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s4); }
  .steps > li { display: grid; gap: var(--s3); }
  .steps > li.open h3, .steps > li.done h3 { color: var(--ink); }
  .mark { display: inline-grid; place-items: center; width: 24px; height: 24px; border-radius: 50%; border: 1px solid var(--line); font-size: var(--fs-sm); flex: none; }
  .done .mark { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); }
  .may { margin: 0; padding-left: 1.2em; display: grid; gap: var(--s1); color: var(--ink-2); }
  .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  .error { color: var(--danger); font-size: var(--fs-sm); margin-bottom: var(--s3); }
  .said { margin-top: var(--s4); color: var(--ink-2); outline: none; }
  .cmd { display: flex; align-items: center; gap: var(--s2); }
  .cmd code { flex: 1; min-width: 0; padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface);
    font-family: var(--mono); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  code { font-family: var(--mono); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
  .row.end { justify-content: flex-end; align-items: center; margin-top: var(--s2); }
  .more > summary { cursor: pointer; color: var(--accent); font-size: var(--fs-sm); }
  .change { display: grid; gap: var(--s3); margin-top: var(--s3); }
  .field { display: grid; gap: var(--s1); font-size: var(--fs-sm); }
  .pair { display: flex; flex-wrap: wrap; gap: var(--s3); }
  .time { max-width: 10em; }
  .soul { font-family: var(--mono); font-size: var(--fs-sm); }
  .tick { display: inline-flex; align-items: center; gap: var(--s2); min-height: 32px; cursor: pointer; }
  .tick input { accent-color: var(--accent); margin: 0; }
  .link { min-height: 44px; border: 0; background: none; padding: 0; color: var(--ink-2); text-decoration: underline; font: inherit; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-3); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  @media (max-width: 600px) {
    dialog.intelligent { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
