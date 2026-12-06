<script lang="ts">
  // Settings → You → Addresses (on Channels before): your own addresses, one or more per channel. An agent
  // that reads restricted or private data sends only to these; one per channel may be its main one, where what loam
  // sends you itself (the daily briefing) goes, or with none to all of them. The channels are the installed connectors'
  // (Channels). An address whose id says nothing (a Mattermost user id) shows the name its channel gives it, once loam
  // has asked. Your main email address is where a password reset goes, so changing which one is main, or
  // removing one, takes the 6-digit code (lib/freshcode: the server asks); adding one is free.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { gateway, MATTERMOST, type Recipient } from '../lib/gateway.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let loaded = $state(false);
  let yours = $state<Recipient[]>([]);
  let channel = $state('');
  let address = $state('');
  let names = $state<Record<string, string>>({});
  let busy = $state(false);
  let asking = $state<{ id: number; what: 'main' | 'remove'; again: () => void } | null>(null); // the change that asked for the code
  const gate = new FreshCode();
  // Where focus goes once a change is made, as the code field it was in goes: the address's Main button, or for one
  // removed (its row gone) the field to add one.
  const mainEls: Record<number, HTMLButtonElement> = {};
  let addInput = $state<HTMLInputElement>();
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const loadYours = async () => {
    yours = (await api.get<{ recipients: Recipient[] }>('/recipients?agent_id=0')).recipients;
    if (yours.some((r) => r.channel === MATTERMOST)) api.get<{ names: Record<string, string> }>('/recipients/names').then((n) => (names = n.names)).catch(() => {});
  };

  onMount(() => void Promise.all([gateway.loadAccounts(), loadYours()]).then(() => {
    loaded = true;
    channel = gateway.channels[0] ?? '';
  }).catch(fail));

  async function add(e: SubmitEvent) {
    e.preventDefault();
    try {
      await api.post('/recipients', { agent_id: 0, channel, address });
      address = '';
      await loadYours();
    } catch (err) {
      fail(err);
    }
  }

  /** A change to one of your addresses: sent without the code first; when the server asks for it, its field shows under
   *  that address, and the next send (Enter, or the same button again) carries it. */
  async function gated(r: Recipient, what: 'main' | 'remove', send: (body: { code?: string }) => Promise<unknown>) {
    if (busy) return;
    if (asking?.id !== r.id || asking.what !== what) { // another change's code field was up: this one asks its own
      asking = null;
      gate.done();
    }
    busy = true;
    try {
      await send(gate.with({}));
      asking = null;
      gate.done();
      await loadYours();
      await tick();
      (what === 'main' ? mainEls[r.id] : addInput)?.focus();
    } catch (err) {
      if (gate.caught(err)) asking = { id: r.id, what, again: () => void gated(r, what, send) };
      else fail(err);
    } finally {
      busy = false;
    }
  }
  const remove = (r: Recipient) => gated(r, 'remove', (body) => api.del(`/recipients/${r.id}`, body));
  const setMain = (r: Recipient, main: boolean) => gated(r, 'main', (body) => api.patch(`/recipients/${r.id}`, { main, ...body }));
</script>

<section aria-labelledby="addresses-h">
  <SettingsHead id="addresses-h" title="Addresses" lead="You, on each channel. A run that has read restricted or private data (all goals, contacts, a restricted or private account) sends only to these. What loam sends you itself, the daily briefing, goes to your main one, or with none to all of them. A password reset goes to your main email address, so changing your main one or removing one takes the 6-digit code from your authenticator app." />
  {#if !loaded}
    <p class="muted">Loading…</p>
  {:else if !gateway.channels.length}
    <p class="empty">No channels yet. They come with a mailbox or chat account: connect one in <a href="#/settings/channels">Agents → Channels</a>.</p>
  {:else}
    <ul class="addresses" aria-label="Your addresses">
      {#each yours as r (r.id)}
        <li><span class="mono">{r.address}</span>{#if names[r.address]}<span class="who">{names[r.address]}</span>{/if} <span class="muted">{r.channel}</span>
          <span class="actions">
            <button class="btn quiet small main" bind:this={mainEls[r.id]} class:on={r.main} aria-pressed={r.main} aria-label="Main: {r.address}"
              title={r.main ? `Your main ${r.channel} address: press again for none` : `Make it your main ${r.channel} address`}
              onclick={() => setMain(r, !r.main)}>Main</button>
            <button class="btn quiet small" aria-label="Remove {r.address}" onclick={() => remove(r)}>Remove</button>
          </span>
          {#if asking?.id === r.id && gate.asked}<div class="code"><CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={asking.again} /></div>{/if}</li>
      {:else}
        <li class="muted">None yet.</li>
      {/each}
    </ul>
    <form class="add" onsubmit={add}>
      <select class="input narrow" bind:value={channel} aria-label="Channel">{#each gateway.channels as c (c)}<option value={c}>{c}</option>{/each}</select>
      <input class="input" bind:this={addInput} bind:value={address} placeholder={channel === MATTERMOST ? 'your user id (26 letters and digits)' : 'you@example.org'} aria-label="Your address" required />
      <button class="btn">Add</button>
    </form>
  {/if}
</section>

<style>
  .addresses { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .addresses li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); min-height: 40px; border-bottom: 1px solid var(--line); font-size: var(--fs-sm); }
  .addresses .actions { display: flex; gap: var(--s1); margin-left: auto; flex: none; }
  .addresses .code { flex-basis: 100%; display: flex; flex-direction: column; gap: var(--s2); padding-bottom: var(--s2); }
  .main.on { color: var(--accent); background: var(--accent-soft); font-weight: 600; }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .who { font-weight: 600; color: var(--ink); }
  .small { height: 28px; font-size: var(--fs-xs); }
  .add { display: flex; gap: var(--s2); flex-wrap: wrap; margin-top: var(--s3); }
  .add .input { flex: 1; min-width: 0; max-width: 280px; }
  .add .narrow { flex: none; width: 140px; }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  .empty a { color: var(--accent); }
</style>
