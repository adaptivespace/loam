<script lang="ts">
  // A source's push tokens (ADR 0034 §5): for any kind that signs in with one (`signin: push_token`), so no kind
  // has a panel of its own. A push token lets what holds it (a browser extension, an app calling a hook) push to this
  // source while it's enabled, and nothing else. Several are allowed, a browser or an app each. Making one takes the
  // 6-digit code (a token outlives this session), asked for when the server says so (lib/freshcode); revoking
  // takes none. A new one is shown once, here, with loam's address to paste beside it, and dropped from memory when you
  // dismiss it or leave the page; Revoke stops it at once. A hook (its shape `inbox_entry`) shows its own address,
  // who can reach it given how loam serves https, and, with a new token, the steps for Shortcuts, Home Assistant
  // and curl, the token in them, for what its action takes: a title for your Inbox or a task, a page's url for the
  // Reader.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { hooked, hookReach, hookUrl, type Address } from '../lib/integrations.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';

  type Token = { id: number; integration_id: number; prefix: string; created_at: string; last_used_at: string | null; last_used_ip: string | null };
  type Minted = Token & { token: string };

  let { source }: { source: { id: number; name: string; enabled: boolean; shapes?: string[]; config?: Record<string, unknown> } } = $props();
  const list = $derived(`/integrations/${source.id}/push-tokens`);
  const hook = $derived(hooked(source));
  // What a call does, by the hook's action (none stored: your Inbox), in the words and steps: what an app does with
  // a token (`does`) and what a token can do (`can`), the one field a call needs, an example of it, what it's for in
  // Shortcuts, and Home Assistant's command.
  const ACTIONS: Record<string, { does: string; can: string; field: string; example: string; asks: string; command: string }> = {
    inbox: { does: 'adds to your Inbox', can: 'add to your Inbox', field: 'title', example: 'Call the plumber', asks: 'what to add to your Inbox', command: 'loam_inbox' },
    reader: { does: 'saves pages to your Reader', can: 'save pages to your Reader', field: 'url', example: 'https://example.org/an-article', asks: 'the address of the page to save', command: 'loam_reader' },
    task: { does: 'makes tasks', can: 'make tasks', field: 'title', example: 'Call the plumber', asks: 'the task to make', command: 'loam_task' },
    // any JSON object, up to 16 KB; `text` is only an example, the agent gets it all as data
    agent: { does: 'hands calls to an agent', can: 'ask you to hand a call to an agent', field: 'text', example: 'A new article on my topics', asks: 'what the agent reads, any field you like', command: 'loam_agent' },
  };
  const chosen = $derived.by(() => { const a = String(source.config?.action ?? 'inbox'); return Object.hasOwn(ACTIONS, a) ? a : 'inbox'; });
  const action = $derived(ACTIONS[chosen]);
  const field = $derived(action.field);
  let tokens = $state<Token[] | null>(null);
  let busy = $state(false);
  let shown = $state<Minted | null>(null);
  let confirming = $state<number | null>(null);
  let address = $state<Address | null>(null); // where loam is reached: a hook's address and who can call it
  const url = $derived(hookUrl(source.id, address, location.origin));
  const reach = $derived(address && hookReach(address, location.protocol));
  const gate = new FreshCode();
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  const load = async () => (tokens = (await api.get<{ tokens: Token[] }>(list)).tokens);
  onMount(() => {
    void load().catch(() => toast('Couldn’t load the tokens', { tone: 'error' }));
    if (hook) void api.get<Address>('/address').then((a) => (address = a), () => {}); // without it: this page's address, no words on reach
  });

  async function issue() {
    if (busy) return;
    busy = true;
    try {
      shown = await api.post<Minted>(list, gate.with({}));
      gate.done();
      await load();
    } catch (err) {
      if (!gate.caught(err)) fail(err);
    } finally {
      busy = false;
    }
  }

  async function revoke(t: Token) {
    confirming = null;
    try {
      await api.del(`${list}/${t.id}`);
      if (shown?.id === t.id) shown = null;
      toast(`Revoked ${t.prefix}…`);
      await load();
    } catch (err) {
      fail(err);
    }
  }

  async function copy(text: string, what: string, field: HTMLElement | null) {
    try {
      await navigator.clipboard.writeText(text);
      toast(`${what} copied`);
    } catch {
      if (field instanceof HTMLInputElement) field.select();
      toast('Couldn’t copy; it’s selected, press Ctrl+C', { tone: 'error' });
    }
  }

  // The steps' snippets, the new token in them (shown this once, as the token is).
  const assistant = (token: string) => `rest_command:\n  ${action.command}:\n    url: "${url}"\n    method: post\n    headers:\n      authorization: "Bearer ${token}"\n    content_type: "application/json"\n    payload: '{"${field}": {{ ${field} | to_json }}}'`;
  const curl = (token: string) => `curl -X POST '${url}' \\\n  -H 'Authorization: Bearer ${token}' \\\n  -H 'Content-Type: application/json' \\\n  -d '{"${field}": "${action.example}"}'`;
</script>

<section aria-labelledby="push-h">
  <div class="head">
    <h2 id="push-h">{hook ? 'Address and tokens' : 'Push tokens'}</h2>
    <button class="btn" onclick={issue} disabled={busy}>New token</button>
  </div>
  {#if hook}
    <p class="lead">Another app {action.does} by calling this address with one of these tokens. A token can only {action.can}, only through {source.name}, and only while {source.name} is on.{#if !source.enabled} Enable {source.name} first.{/if}</p>
    <label class="label" for="hook-url">Address</label>
    <div class="copyrow">
      <input id="hook-url" class="input mono" readonly value={url} onfocus={(e) => e.currentTarget.select()} />
      <button class="btn" onclick={(e) => copy(url, 'Address', e.currentTarget.previousElementSibling as HTMLElement)}>Copy</button>
    </div>
    {#if reach}<p class="muted reach">{reach}</p>{/if}
  {:else}
    <p class="lead">{source.name} isn’t synced by loam: what it has is pushed to loam, by a browser extension that holds one of these tokens. A token can push to {source.name} while it’s enabled, and do nothing else.{#if !source.enabled} Enable {source.name} first.{/if}</p>
  {/if}

  {#if gate.asked}
    <div class="code">
      <CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={issue} />
      <button class="btn primary" onclick={issue} disabled={busy}>Make the token</button>
    </div>
  {/if}

  {#if shown}
    {@const t = shown}
    <div class="once" role="status">
      <strong>Copy the token now. It won’t be shown again.</strong>
      {#if !hook}
        <span class="label">loam’s address</span>
        <div class="copyrow">
          <input class="input mono" readonly value={location.origin} aria-label="loam’s address" onfocus={(e) => e.currentTarget.select()} />
          <button class="btn" onclick={(e) => copy(location.origin, 'Address', e.currentTarget.previousElementSibling as HTMLElement)}>Copy</button>
        </div>
      {/if}
      <span class="label">Token</span>
      <div class="copyrow">
        <input class="input mono secret" readonly value={t.token} aria-label="New push token" onfocus={(e) => e.currentTarget.select()} />
        <button class="btn primary" onclick={(e) => copy(t.token, 'Token', e.currentTarget.previousElementSibling as HTMLElement)}>Copy</button>
      </div>
      {#if hook}
        <p class="muted ref">Send the token as a header, <code>Authorization: Bearer</code> and the token, never in the address.
          {#if chosen === 'reader'}Only a <code>url</code> is needed: the page there is saved once, and the same address again answers with that document.
          {:else if chosen === 'task'}Only a title is needed. A <code>date</code> (YYYY-MM-DD) or a <code>horizon</code> (<code>day</code>, <code>week</code>, <code>month</code> or <code>year</code>) says when, else it’s today; <code>notes</code> and <code>tags</code> are optional. A <code>key</code> makes a second call with the same key change that task instead of making another. The task is assigned to no one, and an <code>@name</code> in it stays text.
          {:else}Only a title is needed; a <code>key</code> makes a second call with the same key change that entry instead of adding another.{/if}</p>
        <details class="how">
          <summary>Apple Shortcuts</summary>
          <ol>
            <li>Add the action <strong>Get Contents of URL</strong>, with the address above.</li>
            <li>Under it, set <strong>Method</strong> to POST.</li>
            <li>Under <strong>Headers</strong>, add <code>Authorization</code> with the value <code>Bearer</code>, a space, and the token.</li>
            <li>Under <strong>Request Body</strong>, choose JSON and add a text field <code>{field}</code>: {action.asks}.</li>
          </ol>
        </details>
        <details class="how">
          <summary>Home Assistant</summary>
          <p>Add this to <code>configuration.yaml</code> and restart Home Assistant. Then call the action <code>rest_command.{action.command}</code> with a <code>{field}</code>, from an automation or a script.</p>
          <pre>{assistant(t.token)}</pre>
          <button class="btn quiet" onclick={() => copy(assistant(t.token), 'Home Assistant’s lines', null)}>Copy</button>
        </details>
        <details class="how">
          <summary>curl, or a script</summary>
          <pre>{curl(t.token)}</pre>
          <button class="btn quiet" onclick={() => copy(curl(t.token), 'The command', null)}>Copy</button>
        </details>
      {:else}
        <p class="muted ref">Paste both into the extension’s settings.</p>
      {/if}
      <button class="btn quiet done" onclick={() => (shown = null)}>Done, I’ve stored it</button>
    </div>
  {/if}

  {#if tokens === null}
    <p class="muted">Loading…</p>
  {:else if tokens.length === 0}
    <p class="empty muted">No tokens yet: nothing can {hook ? 'call' : 'push to'} {source.name} until you make one.</p>
  {:else}
    <table>
      <thead><tr><th class="w-name">Token</th><th class="w-used">Last used</th><th class="created">Created</th><th class="w-end"><span class="sr">Actions</span></th></tr></thead>
      <tbody>
        {#each tokens as t (t.id)}
          <tr>
            <td><span class="mono name">{t.prefix}…</span></td>
            <td>{#if t.last_used_at}{ago(t.last_used_at)}<span class="mono ip">{t.last_used_ip}</span>{:else}<span class="muted">Never</span>{/if}</td>
            <td class="created">{ago(t.created_at)}</td>
            <td class="end">
              {#if confirming === t.id}
                <span class="ask">Revoke {t.prefix}…? It stops {hook ? 'working' : 'pushing'} at once.</span>
                <button class="btn quiet" onclick={() => (confirming = null)}>Cancel</button>
                <button class="btn quiet danger" onclick={() => revoke(t)}>Revoke</button>
              {:else}
                <button class="btn quiet danger" onclick={() => (confirming = t.id)}>Revoke</button>
              {/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}
</section>

<style>
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .reach { margin: var(--s2) 0 var(--s4); font-size: var(--fs-sm); text-wrap: pretty; }
  .code { display: grid; gap: var(--s2); justify-items: start; margin-bottom: var(--s4); }
  /* The one moment that matters: the token exists nowhere else. */
  .once { display: grid; gap: var(--s2); padding: var(--s4); margin-bottom: var(--s5); border: 1px solid var(--accent); border-radius: var(--radius); background: var(--accent-soft); min-width: 0; }
  .once strong { font-weight: 600; text-wrap: balance; }
  .label { display: block; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; margin-top: var(--s1); }
  .copyrow { display: flex; gap: var(--s2); }
  .copyrow .input { flex: 1; min-width: 0; font-size: var(--fs-sm); text-overflow: ellipsis; }
  .secret { color: var(--ink); font-weight: 500; }
  .ref { margin: var(--s1) 0 0; font-size: var(--fs-sm); }
  .ref code, .how code { font-family: var(--mono); overflow-wrap: anywhere; }
  .how ol { padding-left: var(--s5); }
  .how pre { font: var(--fs-xs) var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; padding: var(--s3); border-radius: var(--radius); background: var(--bg); border: 1px solid var(--line); }
  .once .done { justify-self: start; margin: var(--s1) 0 0 calc(-1 * var(--s3)); }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  .w-name { width: 36%; }
  .w-used { width: 24%; }
  th.created { width: 16%; }
  th { text-align: left; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); height: 52px; vertical-align: middle; }
  .name { display: block; font-weight: 600; overflow-wrap: anywhere; }
  .mono { font-family: var(--mono); }
  .ip { display: block; font-size: var(--fs-xs); color: var(--ink-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .end { text-align: right; padding-right: 0; white-space: nowrap; }
  .ask { display: block; font-size: var(--fs-sm); color: var(--ink-2); padding-right: var(--s3); white-space: normal; }
  .empty { margin-bottom: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); }
  @media (max-width: 600px) {
    .created { display: none; }
    .w-name { width: 40%; }
    .end .btn { padding: 0 var(--s2); }
  }
</style>
