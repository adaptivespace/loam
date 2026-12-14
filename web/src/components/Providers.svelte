<script lang="ts">
  // Settings → Agents → Providers' cards (loam.providers, ADR 0071), and Setup's Agents step's (AgentsStep.svelte): a card
  // per provider with its one state, the one next action a state that needs you has, and, unfolded, where it's kept and
  // since when, the agents on it, Check now and, for ChatGPT and an API key, Remove. ChatGPT signs in in a dialog
  // (ChatGPTSignIn.svelte), an API key is pasted in one (ApiKeyConnect.svelte). Claude's dialog guides the command on the
  // computer loam runs on, and checks again: no field takes the token, ever (Anthropic's terms, ADR 0062). Remove names
  // the agents that stop and asks for the 6-digit code once the server says it needs it (lib/freshcode). `choose()`, for
  // Settings' Add a provider, offers each one not added yet. Nothing shown here is a value: loam answers none.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { creditText, installCommand, KEYS, meta, nextAction, notice, removeText, runtimeNames, STATE_LABEL, TONE, type Provider, type Providers } from '../lib/providers';
  import { toast } from '../lib/toasts.svelte';
  import ApiKeyConnect from './ApiKeyConnect.svelte';
  import ChatGPTSignIn from './ChatGPTSignIn.svelte';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';

  /** level: the cards' headings' (3 under a page's h2). onchange: the cards were read (again), for a page that shows what
   *  follows from them. onLogin: the session ended meanwhile (a 401), for a page that handles it (the walkthrough's). */
  let { level = 2, onchange, onLogin }: { level?: 2 | 3; onchange?: (p: Providers) => void; onLogin?: () => void } = $props();

  const uid = $props.id();
  let data = $state<Providers | null>(null);
  let loadError = $state('');
  let open = $state<Record<string, boolean>>({});
  let flow = $state<{ kind: Provider['kind']; replacing: boolean } | null>(null);
  let checked = $state<Record<string, { text: string; ok: boolean }>>({});
  let checking = $state('');
  let removing = $state(''); // the kind whose Remove asks to be sure
  let removeError = $state('');
  let busy = $state(false);
  const gate = new FreshCode();
  let claudeDialog = $state<HTMLDialogElement>();
  let chooser = $state<HTMLDialogElement>();
  let choosing = $state(false);
  let keep = $state<HTMLButtonElement>(); // Remove's Cancel, which the focus goes to: Enter never removes by accident

  const SETUP = 'claude setup-token';
  const HOW = {
    chatgpt: 'loam keeps the login in its own database, encrypted with a key that never goes into a backup, and renews it itself. Each run gets a short-lived access token, never the login that renews it, and its runner reaches chatgpt.com only.',
    claude: 'Each Claude Code run gets the token for that run only. An agent with Shell can read it while it runs, but its runner reaches api.anthropic.com only, so it can’t send it anywhere else. loam never sends it to Anthropic itself.',
    anthropic: 'Kept by loam, encrypted, with a key that never goes into a backup. Each run gets the key for that run only: an agent with Shell can read it while it runs, and its runner reaches api.anthropic.com only. loam checks it with Anthropic from its own server, never from your browser.',
    openrouter: 'Kept by loam, encrypted, with a key that never goes into a backup. Each run gets the key for that run only: an agent with Shell can read it while it runs, and its runner reaches openrouter.ai only, on a network of its own, apart from ChatGPT’s. loam checks it with OpenRouter from its own server, never from your browser.',
  };
  const CHOICE: Record<Provider['kind'], string> = {
    chatgpt: 'Pay for ChatGPT Plus or Pro? Use it: agents run in Codex or OpenCode, within your plan’s limits.',
    claude: 'Pay for Claude Pro or Max? Use it: agents run in Claude Code, within your plan’s limits. Set up on the computer loam runs on.',
    anthropic: 'Claude models without a subscription, billed per use at Anthropic. Added here, in the browser.',
    openrouter: 'Models from many companies with one key, billed per use at OpenRouter. Agents run in OpenCode.',
  };

  function failed(err: unknown): string {
    if (err instanceof HttpError && err.status === 401) onLogin?.();
    return err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
  }

  async function load() {
    try {
      data = await api.get<Providers>('/providers');
      loadError = '';
      onchange?.(data);
    } catch (err) {
      loadError = failed(err);
    }
  }
  // A sign-in this session started and a reload interrupted: once the cards are read, its dialog opens again and goes on
  // by itself (ChatGPTSignIn resumes it), so a code typed at OpenAI meanwhile is saved without another click.
  onMount(() => void load().then(async () => {
    // OpenRouter's credit is as loam's last check said, which a restart forgets: asked once, so the card can say it
    const openrouter = data?.providers.find((x) => x.kind === 'openrouter');
    if (openrouter && !openrouter.credit && (openrouter.state === 'connected' || openrouter.state === 'elsewhere')) void check(openrouter);
    const chatgpt = data?.providers.find((x) => x.kind === 'chatgpt');
    if (!chatgpt || flow) return;
    const r = await api.get<{ pending: unknown }>('/providers/chatgpt/sign-in').catch(() => ({ pending: null }));
    if (r.pending && !flow) flow = { kind: 'chatgpt', replacing: chatgpt.state !== 'not_connected' };
  }));

  function act(p: Provider) {
    if (p.kind === 'claude') return void openClaude();
    if (p.state === 'failing' && p.where === 'elsewhere') { // a key set on the computer loam runs on: Check now, its result under Details
      open[p.kind] = true;
      return void check(p);
    }
    flow = { kind: p.kind, replacing: p.state !== 'not_connected' };
  }

  /** Add a provider: each one, those added already said so. */
  export async function choose() {
    if (!data) return void toast(loadError || 'Still loading the providers: try again in a moment.', { tone: 'error' });
    choosing = true;
    await tick();
    chooser?.showModal();
  }

  function chosen(p?: Provider) {
    chooser?.close();
    choosing = false;
    if (p) act(p);
  }

  async function openClaude() {
    flow = { kind: 'claude', replacing: false };
    await tick();
    claudeDialog?.showModal();
  }

  function closeClaude() {
    claudeDialog?.close();
    flow = null;
  }

  async function copy(text: string, what: string) {
    try {
      await navigator.clipboard.writeText(text); // no clipboard (plain http): a TypeError, caught here
      toast(`${what} copied`);
    } catch {
      toast('Couldn’t copy: select it and copy it yourself', { tone: 'error' });
    }
  }

  /** Check now (ChatGPT: loam asks the account for its models), Check again (Claude: where loam finds the token now). */
  async function check(p: Provider) {
    checking = p.kind;
    try {
      if (p.kind === 'claude') {
        await load();
        const state = data?.providers.find((x) => x.kind === 'claude')?.state;
        const found = state === 'elsewhere' ? 'Found on the computer loam runs on' : state === 'connected' || state === 'expiring' ? 'Kept by loam' : null;
        checked[p.kind] = found
          ? { text: `${found} · checked just now. loam doesn’t ask Anthropic: an agent’s next run shows it works.`, ok: true }
          : state === 'unreadable'
            ? { text: 'loam can’t read the token it keeps: make a new one.', ok: false }
            : { text: 'loam doesn’t find a Claude token yet. It looked on the computer it runs on, then in its own store.', ok: false };
      } else {
        checked[p.kind] = { text: `${(await api.post<{ detail: string }>(`/providers/${p.kind}/test`)).detail} Checked just now.`, ok: true };
        await load();
      }
    } catch (err) {
      checked[p.kind] = { text: failed(err), ok: false };
      await load(); // a refused login now reads as needing a sign-in
    } finally {
      checking = '';
    }
  }

  async function remove(e: SubmitEvent, p: Provider) {
    e.preventDefault();
    [busy, removeError] = [true, ''];
    try {
      await api.del(`/providers/${p.kind}`, gate.with({}));
      gate.done();
      [removing, open[p.kind]] = ['', false];
      delete checked[p.kind];
      toast(`Removed ${p.label}`);
      await load();
    } catch (err) {
      if (!gate.caught(err)) removeError = failed(err);
    } finally {
      busy = false;
    }
  }

  async function askRemove(p: Provider) {
    removing = p.kind;
    await tick();
    keep?.focus();
  }

  function cancelRemove() {
    gate.done();
    [removing, removeError] = ['', ''];
  }

  const shell = (p: Provider) => p.used_by.filter((a) => a.shell);
  const detailed = (p: Provider) => p.state !== 'not_connected' && p.state !== 'unavailable'; // something to unfold
  const claude = $derived(data?.providers.find((p) => p.kind === 'claude'));
</script>

{#if loadError}
  <p class="error" role="alert">{loadError}</p>
{:else if !data}
  <p class="hint" role="status">Loading…</p>
{:else}
  <div class="cards">
    {#each data.providers as p (p.kind)}
      {@const action = nextAction(p)}
      {@const said = notice(p, p.expires_around ? ago(p.expires_around) : '')}
      <section class="card" aria-labelledby="{uid}-{p.kind}">
        <div class="top">
          <div class="id">
            <svelte:element this={`h${level}`} class="name" id="{uid}-{p.kind}"><span class="dot {TONE[p.state]}" aria-hidden="true"></span>{p.label}<span class="state {TONE[p.state]}">{STATE_LABEL[p.state]}</span></svelte:element>
            <p class="meta">{meta(p)}</p>
          </div>
          <div class="acts">
            {#if action}<button type="button" class="btn primary" aria-label="{action}: {p.label}" disabled={checking === p.kind} onclick={() => act(p)}>{action}</button>{/if}
            {#if detailed(p)}
              <button type="button" class="btn quiet" aria-expanded={!!open[p.kind]} aria-controls="{uid}-{p.kind}-more" aria-label="{open[p.kind] ? 'Less' : 'Details'}: {p.label}" onclick={() => (open[p.kind] = !open[p.kind])}>
                {open[p.kind] ? 'Less' : 'Details'}
              </button>
            {/if}
          </div>
        </div>
        {#if said}<p class="notice {TONE[p.state] === 'failed' ? 'danger' : 'warn'}">{said}</p>{/if}
        {#if p.not_built}<p class="notice warn">{p.not_built}</p>{/if}
        {#if p.kind === 'anthropic' && detailed(p)}
          <p class="notice">The monthly spend limit of the key’s workspace, in the Claude Console under Spend limits, is the cap on what your agents spend on it. Anthropic has no limit per key.</p>
        {:else if p.kind === 'openrouter' && detailed(p) && p.credit?.limit !== null}
          <p class="notice">The key’s credit limit, set at openrouter.ai, is the cap on what your agents spend on it{p.credit ? `: ${creditText(p.credit)}` : ''}.</p>
        {/if}
        {#if p.kind === 'chatgpt'}
          <p class="notice">Agents with Shell on ChatGPT can read your ChatGPT conversation history: give Shell only to agents you’d trust with it.
            {#if shell(p).length}Shell is on for
              {#each shell(p) as a, i (a.id)}{i ? (i === shell(p).length - 1 ? ' and ' : ', ') : ''}<a href="#/settings/agents/{a.id}/access">{a.name}</a>{/each}.{/if}</p>
        {/if}

        {#if open[p.kind] && detailed(p)}
          <div class="detail" id="{uid}-{p.kind}-more">
            <dl class="kv">
              {#if p.kind === 'chatgpt'}
                <dt>Kept</dt><dd>By loam, encrypted; renewed on its own</dd>
                {#if p.saved_at}<dt>Signed in or renewed</dt><dd>{ago(p.saved_at)}</dd>{/if}
              {:else if p.where === 'elsewhere'}
                <dt>Kept</dt><dd>On the computer loam runs on, in Infisical or .env.{p.kind === 'claude' ? ' loam can’t tell when it expires there.' : ''}</dd>
              {:else}
                <dt>Kept</dt><dd>By loam, encrypted</dd>
                {#if p.saved_at}<dt>Saved</dt><dd>{ago(p.saved_at)}</dd>{/if}
                {#if p.expires_around}<dt>Expires around</dt><dd>{ago(p.expires_around)}</dd>{/if}
              {/if}
              {#if p.add === 'api_key'}
                <dt>Billed</dt><dd>Per use, at {KEYS[p.kind].brand}</dd>
              {/if}
              {#if p.kind === 'anthropic'}
                <dt>Spend cap</dt><dd>Its workspace’s monthly spend limit, in the Claude Console</dd>
              {:else if p.kind === 'openrouter'}
                <dt>Credit</dt><dd>{p.credit ? `${creditText(p.credit)}, as of ${ago(p.credit.checked_at)}` : 'Check now says it'}</dd>
              {/if}
              <dt>Its runs reach</dt><dd>{p.egress} only</dd>
              <dt>Runs in</dt><dd>{runtimeNames(p)}</dd>
            </dl>
            <div>
              <p class="sub">Used by</p>
              {#if p.used_by.length}
                <ul class="used">{#each p.used_by as a (a.id)}<li><a href="#/settings/agents/{a.id}">{a.name}</a></li>{/each}</ul>
              {:else}
                <p class="hint">{p.add === 'api_key' ? 'No agent runs on it yet. Pick it on an agent’s Profile, under Runs on.'
                  : `No agent runs on it yet: an agent on ${runtimeNames(p, 'or')} does, unless it runs on an API key.`}</p>
              {/if}
            </div>
            <div class="row">
              <button type="button" class="btn" disabled={checking === p.kind} onclick={() => check(p)}><Icon name="sync" size={15} />{checking === p.kind ? 'Checking…' : p.kind === 'claude' ? 'Check again' : 'Check now'}</button>
              {#if !action && p.state !== 'elsewhere'}<button type="button" class="btn" onclick={() => act(p)}>{{ chatgpt: 'Sign in again', claude: 'Make a new token', anthropic: 'Replace the key', openrouter: 'Replace the key' }[p.kind]}</button>{/if}
              {#if p.kind !== 'claude' && p.where === 'loam' && removing !== p.kind}<button type="button" class="btn quiet danger" aria-label="Remove {p.label}" onclick={() => askRemove(p)}><Icon name="trash" size={15} />Remove</button>{/if}
            </div>
            {#if checked[p.kind]}<p class="checked" class:ok={checked[p.kind].ok} role="status">{checked[p.kind].text}</p>{/if}
            {#if p.where === 'elsewhere' && p.kind !== 'claude'}
              <p class="hint">Set on the computer loam runs on: change or remove it there.</p>
            {:else if p.where === 'elsewhere'}
              <p class="hint">Set on the computer loam runs on: change or remove it there, with <code>scripts/claude-token.sh</code>.</p>
            {:else if p.kind === 'claude'}
              <p class="hint">Settings → Secrets removes it from loam’s store.</p>
            {/if}
            {#if removing === p.kind}
              <form class="danger-zone" onsubmit={(e) => remove(e, p)}>
                <p>{removeText(p)}</p>
                {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
                {#if removeError}<p class="error" role="alert">{removeError}</p>{/if}
                <div class="row split">
                  <button type="button" class="btn quiet" bind:this={keep} onclick={cancelRemove}>Cancel</button>
                  <button class="btn danger" disabled={busy}>{busy ? 'Removing…' : `Remove ${p.label}`}</button>
                </div>
              </form>
            {/if}
            <details class="how"><summary>How loam keeps it</summary><p>{HOW[p.kind]}</p></details>
          </div>
        {/if}
      </section>
    {/each}
  </div>
  <p class="moved">Logins, tokens and keys are kept encrypted and never shown again, not even in part.</p>
{/if}

{#if flow?.kind === 'chatgpt'}
  <ChatGPTSignIn replacing={flow.replacing} onclose={() => (flow = null)} onconnected={load} />
{/if}

{#if flow && data}
  {@const p = data.providers.find((x) => x.kind === flow?.kind && x.add === 'api_key')}
  {#if p}<ApiKeyConnect {p} replacing={flow.replacing} onclose={() => (flow = null)} onconnected={load} />{/if}
{/if}

{#if choosing && data}
  <dialog bind:this={chooser} class="flow" aria-modal="true" aria-labelledby="{uid}-choose-h" oncancel={(e) => { e.preventDefault(); chosen(); }}>
    <header>
      <h2 id="{uid}-choose-h">Add a provider</h2>
      <button type="button" class="iconbtn" aria-label="Close" onclick={() => chosen()}><Icon name="close" size={18} /></button>
    </header>
    <p>Pick what you pay for. Each agent then picks one on its Profile.</p>
    <ul class="choices">
      {#each data.providers as p (p.kind)}
        <li>
          {#if p.state === 'not_connected'}
            <button type="button" class="choice" onclick={() => chosen(p)}><strong>{p.add === 'api_key' ? p.label : `${p.label} subscription`}</strong><span>{CHOICE[p.kind]}</span></button>
          {:else}
            <div class="choice taken"><strong>{p.add === 'api_key' ? p.label : `${p.label} subscription`}</strong><span>{p.state === 'unavailable' ? 'Can’t be checked now: see its card.' : 'Added already: see its card.'}</span></div>
          {/if}
        </li>
      {/each}
    </ul>
    <details class="how"><summary>Which should I pick?</summary>
      <p>Already pay for Claude or ChatGPT? Use that: runs count against your plan’s limits and cost nothing extra. No subscription, or want a model neither offers? Use an API key, and cap its spending at the service.</p></details>
    <div class="row"><button type="button" class="btn quiet" onclick={() => chosen()}>Cancel</button></div>
  </dialog>
{/if}

{#if flow?.kind === 'claude'}
  <dialog bind:this={claudeDialog} class="flow" aria-modal="true" aria-labelledby="{uid}-claude-h" oncancel={(e) => { e.preventDefault(); closeClaude(); }}>
    <header>
      <h2 id="{uid}-claude-h">{claude?.state === 'not_connected' ? 'Set up your Claude subscription' : 'Make a new Claude token'}</h2>
      <button type="button" class="iconbtn" aria-label="Close" onclick={closeClaude}><Icon name="close" size={18} /></button>
    </header>
    <p>Your Claude token goes in on the computer loam runs on, not here. It takes about two minutes.</p>
    <div class="stepblock">
      <h3>1. Make a token</h3>
      <p>On a computer with a browser and Claude Code, run:</p>
      <div class="cmd"><code>{SETUP}</code><button type="button" class="btn" aria-label="Copy the command that makes a token" onclick={() => copy(SETUP, 'Command')}>Copy</button></div>
      <p class="hint">It signs you in on Anthropic’s own page and prints a token that lasts a year. Copy it.</p>
    </div>
    <div class="stepblock">
      <h3>2. Give it to loam</h3>
      <p>On the computer loam runs on, where you downloaded <code>install.sh</code>, run this, answer <code>claude</code>, and paste the token:</p>
      <div class="cmd"><code>{installCommand(data?.runtimes ?? null)}</code><button type="button" class="btn" aria-label="Copy the command that gives loam the token" onclick={() => copy(installCommand(data?.runtimes ?? null), 'Command')}>Copy</button></div>
      <p class="hint">Installed loam in another folder? Add <code>--dir FOLDER</code>. In a checkout, <code>scripts/claude-token.sh</code> asks for it instead.</p>
    </div>
    <div class="stepblock">
      <h3>3. Check here</h3>
      <div><button type="button" class="btn" disabled={checking === 'claude'} onclick={() => claude && check(claude)}><Icon name="sync" size={15} />{checking === 'claude' ? 'Checking…' : 'Check again'}</button></div>
      {#if checked.claude}<p class="checked" class:ok={checked.claude.ok} role="status">{checked.claude.text}</p>{/if}
    </div>
    <p class="notice"><strong>Why not paste it here?</strong> Anthropic’s terms don’t let apps like loam take your Claude sign-in. The way to run Claude from the browser alone is an Anthropic API key, billed per use rather than your plan.</p>
    <div class="row end"><button type="button" class="btn primary" onclick={closeClaude}>Done</button></div>
  </dialog>
{/if}

<style>
  .cards { display: grid; gap: var(--s3); }
  .card { display: grid; gap: var(--s3); padding: var(--s4); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); min-width: 0; }
  .top { display: flex; align-items: flex-start; gap: var(--s2) var(--s4); flex-wrap: wrap; }
  .id { flex: 1 1 260px; min-width: 0; display: grid; gap: var(--s1); }
  .name { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  .state { font-size: var(--fs-sm); font-weight: 500; }
  .state.ok { color: var(--ok); } .state.attention { color: var(--warn); } .state.failed { color: var(--danger); } .state.off { color: var(--ink-3); }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .dot.ok { background: var(--ok); } .dot.attention { background: var(--warn); } .dot.failed { background: var(--danger); }
  .dot.off { box-shadow: inset 0 0 0 2px var(--line-strong); }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  .meta, .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  .acts { display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; }
  .notice a { color: inherit; font-weight: 600; text-underline-offset: 2px; }
  .detail { display: grid; gap: var(--s4); padding-top: var(--s3); border-top: 1px solid var(--line); }
  .kv { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--s1) var(--s4); margin: 0; font-size: var(--fs-sm); }
  .kv dt { color: var(--ink-3); }
  .kv dd { margin: 0; overflow-wrap: anywhere; }
  .sub { margin-bottom: var(--s1); font-size: var(--fs-sm); font-weight: 600; color: var(--ink-2); }
  .used { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); font-size: var(--fs-sm); }
  .used a { display: inline-flex; align-items: center; min-height: 24px; }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  .row.split { justify-content: space-between; }
  .row.end { justify-content: flex-end; }
  .checked { font-size: var(--fs-sm); color: var(--danger); }
  .checked.ok { color: var(--ok); }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .danger-zone { display: grid; gap: var(--s3); padding: var(--s3); border-radius: var(--radius); background: color-mix(in srgb, var(--danger) 6%, transparent); }
  .moved { margin-top: var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  code { font: var(--fs-sm) var(--mono); overflow-wrap: anywhere; }
  dialog.flow { width: min(100% - 2 * var(--s4), 560px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  dialog > * + * { margin-top: var(--s4); }
  dialog header { display: flex; align-items: flex-start; gap: var(--s3); }
  dialog h2 { flex: 1; margin: 6px 0 0; font-size: var(--fs-lg); font-weight: var(--title-weight); }
  h3 { margin: 0; font-size: var(--fs-md); font-weight: 600; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  .stepblock { display: grid; gap: var(--s2); }
  .cmd { display: flex; align-items: center; gap: var(--s2); max-width: 480px; }
  .cmd code { flex: 1; min-width: 0; padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface);
    user-select: all; }
  .choices { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .choices li { border-bottom: 1px solid var(--line); }
  .choice { display: grid; gap: 2px; width: 100%; min-height: 56px; padding: var(--s2); border: 0; background: none; color: var(--ink); text-align: left; font: inherit; }
  button.choice { cursor: pointer; border-radius: var(--radius); }
  button.choice:hover { background: var(--hover); }
  .choice span { font-size: var(--fs-sm); color: var(--ink-3); }
  .choice.taken strong { color: var(--ink-2); }
  @media (max-width: 600px) {
    dialog.flow { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
