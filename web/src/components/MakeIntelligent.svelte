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
  // 3. Your assistant (POST /agent-setup/assistant): with no chief of staff, loam makes one, Assistant, saying what it
  //    may do, and what it runs on, its model and its spending cap (GET /agent-setup/assistant); with one, it offers to let it read your notes, saying what changes. Done once it reads them (GET /vaults
  //    `chief_reads`). Then ⌘J on a selection asks it.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import type { Agent } from '../lib/agents';
  import { bind } from '../lib/keys';
import type { Vault } from '../lib/knowledge';
  import { agentsCommand, works, type Providers as Cards } from '../lib/providers';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import Providers from './Providers.svelte';

  /** vault: the notes your assistant reads (the base kept in loam). onclose: closed. ondone: your assistant reads them
   *  now, for the page to offer Ask an agent and Change…. */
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
  let made = $state<string | null>(null); // what Make my assistant made or changed, said once it's done
  // What a new assistant would run on (GET /agent-setup/assistant), said before you press; null: not known (yet)
  let plan = $state<{ kind: string; model: string; max_cost_usd: number } | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let closed = false;

  const STEPS = ['Agents on this computer', 'What your agents run on', 'Your assistant'] as const;
  const done = $derived([here === true, connected === true, chief !== undefined && chief !== null && reads]);
  const loaded = $derived(here !== null && (!here || connected !== null) && (!here || !connected || chief !== undefined));
  const current = $derived(loaded ? done.indexOf(false) : -1); // -1: loading, or every step done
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
      if (connected) await readChief();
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

  async function readChief() {
    const [a, v] = await Promise.all([api.get<{ agents: Agent[]; chief_of_staff_id: number | null }>('/agents'),
      api.get<{ vaults: Vault[] }>('/vaults')]);
    chief = a.agents.find((x) => x.id === a.chief_of_staff_id) ?? null;
    reads = !!v.vaults.find((x) => x.id === vault.id)?.chief_reads;
    // It asks the provider for its models: not waited for, and the button works without it (the press says any refusal)
    if (chief === null) api.get<NonNullable<typeof plan>>('/agent-setup/assistant').then((p) => (plan = p), () => (plan = null));
  }

  /** Where a new assistant runs, its model and what caps its spending, in words. */
  function runsOn(p: NonNullable<typeof plan>) {
    const cap = `$${p.max_cost_usd}`;
    if (p.kind === 'openrouter') return `It runs on your OpenRouter key, with the model ${p.model}: the newest there that can use loam’s tools. Your key’s credit limit is what caps its spending.`;
    if (p.kind === 'chatgpt') return `It runs on your ChatGPT plan, with the model ${p.model}.`;
    if (p.kind === 'anthropic') return `It runs on your Anthropic API key, with Claude Code’s own model, and stops a run once it costs ${cap}.`;
    return `It runs on your Claude plan, with Claude Code’s own model, and stops a run once it uses ${cap} of your plan.`;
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
    if (ok) readChief().catch((err) => (error = words(err)));
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text); // no clipboard (plain http): a TypeError, caught here
      toast('Command copied');
    } catch {
      toast('Couldn’t copy: select it and copy it yourself', { tone: 'error' });
    }
  }

  async function assistant() {
    busy = true;
    error = '';
    try {
      const r = await api.post<{ agent: Agent; made: boolean }>('/agent-setup/assistant', { vault_id: vault.id, agent_id: chief?.id ?? null });
      made = r.made ? `loam made ${r.agent.name}, your assistant.` : `${r.agent.name} reads your notes now.`;
      await readChief();
      if (reads) ondone();
    } catch (err) {
      error = words(err);
      if (err instanceof HttpError && err.code === 'setup_changed') await readChief().catch(() => {});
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
  <p class="lead">Ask an assistant about your notes. You can close this at any time: your notes keep working, and you go on here where you left off.</p>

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
        {:else if i === current && i === 2 && chief === null}
          <p>loam makes your assistant, called Assistant. It may:</p>
          <ul class="may">
            <li>read your notes in {vault.name}, and answer when you ask about them;</li>
            <li>change a passage when you ask it to: you see the change in the note, and keep it or undo it;</li>
            <li>read the tasks you and your other agents give it, and tell you what needs you.</li>
          </ul>
          {#if plan}<p>{runsOn(plan)}</p>{/if}
          <p class="hint">Nothing else: not your mail, calendar, contacts or reading. Change what it may do, or its model, in Settings → Agents.</p>
          <div class="row end"><button type="button" class="btn primary" disabled={busy} onclick={assistant}>{busy ? 'Making it…' : 'Make my assistant'}</button></div>
        {:else if i === current && i === 2 && chief}
          <p>{chief.name} is your chief of staff: the agent that answers you. It can’t read your notes yet.</p>
          <p>Let {chief.name} read them? It may then read every note in {vault.name}, and changes none itself. Nothing else about {chief.name} changes.</p>
          <div class="row end"><button type="button" class="btn primary" disabled={busy} onclick={assistant}>{busy ? 'Saving…' : `Let ${chief.name} read your notes`}</button></div>
        {/if}
      </li>
    {/each}
  </ol>

  {#if loaded && current < 0}
    <p tabindex="-1" class="said" role="status" bind:this={ending}>{made ?? ''} Select text in a note and press ⌘J (Ctrl+J on Windows and Linux) to ask {chief?.name ?? 'your assistant'} about it.</p>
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
  .row.end { justify-content: flex-end; margin-top: var(--s2); }
  .link { min-height: 24px; border: 0; background: none; padding: 0; color: var(--ink-2); text-decoration: underline; font: inherit; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-3); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  @media (max-width: 600px) {
    dialog.intelligent { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
