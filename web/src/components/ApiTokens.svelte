<script lang="ts">
  // An agent's API tokens: credentials issued for the agent, with its name and scopes. Without an
  // agent, the orchestrator tokens, which may only list due runs, start them and end them. A new or rotated
  // token is shown once, here, and dropped from memory when you dismiss it or leave the page.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { toast } from '../lib/toasts.svelte';

  type Token = { id: number; agent_id?: number; prefix: string; created_at: string; last_used_at: string | null; last_used_ip: string | null };
  type Minted = Token & { token: string };

  let { agent }: { agent?: { id: number; name: string } } = $props();
  const who = $derived(agent?.name ?? 'the orchestrator');
  const list = $derived(agent ? `/agents/${agent.id}/tokens` : '/orchestrator/tokens');
  const one = (id: number) => (agent ? `/tokens/${id}` : `/orchestrator/tokens/${id}`);
  let tokens = $state<Token[] | null>(null);
  let busy = $state(false);
  let shown = $state<{ minted: Minted; rotated: boolean } | null>(null);
  let confirming = $state<{ id: number; action: 'rotate' | 'revoke' } | null>(null);

  const curl = $derived(shown && `curl -H "Authorization: Bearer ${shown.minted.token}" ${location.origin}/api/v1/${agent ? 'me' : 'runs/due'}`);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  const load = async () => (tokens = (await api.get<{ tokens: Token[] }>(list)).tokens);
  onMount(() => void load().catch(() => toast('Couldn’t load API tokens', { tone: 'error' })));

  async function issue() {
    if (busy) return;
    busy = true;
    try {
      shown = { minted: await api.post<Minted>(list), rotated: false };
      await load();
    } catch (err) {
      fail(err);
    } finally {
      busy = false;
    }
  }

  async function confirm(t: Token) {
    const action = confirming?.action;
    confirming = null;
    try {
      if (action === 'rotate') shown = { minted: await api.post<Minted>(`${one(t.id)}/rotate`), rotated: true };
      if (action === 'revoke') {
        await api.del(one(t.id));
        if (shown?.minted.id === t.id) shown = null;
        toast(`Revoked ${t.prefix}…`);
      }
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
</script>

<section aria-labelledby={agent ? 'tokens-h' : 'orchestrator-h'}>
  <div class="head">
    <h2 id={agent ? 'tokens-h' : 'orchestrator-h'}>{agent ? 'API tokens' : 'Orchestrator'}</h2>
    <button class="btn" onclick={issue} disabled={busy}>Issue token</button>
  </div>
  {#if agent}
    <p class="lead">How {agent.name} reaches loam. Every token can do what {agent.name} may, and stops when you pause {agent.name}.</p>
  {:else}
    <p class="lead">The orchestrator’s token for starting agents; it can’t read or change anything else.</p>
    <details class="how">
      <summary>How this works</summary>
      <p>It lists the agents that are due, starts their runs and reports how they ended. <code>scripts/orchestrator-token.sh</code> issues one and stores it for the orchestrator.</p>
    </details>
  {/if}

  {#if shown}
    {@const t = shown.minted}
    <div class="once" role="status">
      <div class="once-head">
        <strong>Copy {who}’s {shown.rotated ? 'new ' : ''}token now. It won’t be shown again.</strong>
        {#if shown.rotated}<span class="muted">The old token has stopped working.</span>{/if}
      </div>
      <div class="copyrow">
        <input class="input mono secret" readonly value={t.token} aria-label="New token for {who}" onfocus={(e) => e.currentTarget.select()} />
        <button class="btn primary" onclick={(e) => copy(t.token, 'Token', e.currentTarget.previousElementSibling as HTMLElement)}>Copy</button>
      </div>
      <span class="label">Try it</span>
      <div class="copyrow">
        <input class="input mono" readonly value={curl} aria-label="Test command" onfocus={(e) => e.currentTarget.select()} />
        <button class="btn" onclick={(e) => copy(curl!, 'Command', e.currentTarget.previousElementSibling as HTMLElement)}>Copy</button>
      </div>
      {#if agent}<p class="muted ref">Your agent’s API reference: <code>/api/v1/openapi.json</code>, sent with this token.</p>{/if}
      <button class="btn quiet done" onclick={() => (shown = null)}>Done, I’ve stored it</button>
    </div>
  {/if}

  {#if tokens === null}
    <p class="muted">Loading…</p>
  {:else if tokens.length === 0}
    <p class="empty muted">No tokens yet. {agent ? `${agent.name} can’t reach loam` : 'The orchestrator can’t start agents'} until you issue one.</p>
  {:else}
    <table>
      <thead><tr><th class="w-name">Token</th><th class="w-used">Last used</th><th class="created">Created</th><th class="w-end"><span class="sr">Actions</span></th></tr></thead>
      <tbody>
        {#each tokens as t (t.id)}
          <tr>
            <td><span class="mono name">{t.prefix}…</span></td>
            <td>
              {#if t.last_used_at}{ago(t.last_used_at)}<span class="mono ip">{t.last_used_ip}</span>{:else}<span class="muted">Never</span>{/if}
            </td>
            <td class="created">{ago(t.created_at)}</td>
            <td class="end">
              {#if confirming?.id === t.id}
                <span class="ask">{confirming.action === 'rotate' ? 'Replace? The old token stops working.' : `Revoke ${t.prefix}…?`}</span>
                <button class="btn quiet" onclick={() => (confirming = null)}>Cancel</button>
                <button class="btn quiet danger" onclick={() => confirm(t)}>{confirming.action === 'rotate' ? 'Rotate' : 'Revoke'}</button>
              {:else}
                <button class="btn quiet" onclick={() => (confirming = { id: t.id, action: 'rotate' })}>Rotate</button>
                <button class="btn quiet danger" onclick={() => (confirming = { id: t.id, action: 'revoke' })}>Revoke</button>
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
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .how { margin: calc(-1 * var(--s2)) 0 var(--s4); }
  code { font-family: var(--mono); font-size: var(--fs-xs); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }

  /* The one moment that matters: the token exists nowhere else. */
  .once { display: grid; gap: var(--s2); padding: var(--s4); margin-bottom: var(--s5); border: 1px solid var(--accent); border-radius: var(--radius); background: var(--accent-soft); }
  .once-head { display: grid; gap: 2px; margin-bottom: var(--s1); }
  .once-head strong { font-weight: 600; text-wrap: balance; }
  .once-head .muted { font-size: var(--fs-sm); }
  .once .label { margin-top: var(--s2); }
  .copyrow { display: flex; gap: var(--s2); }
  .copyrow .input { flex: 1; min-width: 0; font-size: var(--fs-sm); text-overflow: ellipsis; }
  .secret { color: var(--ink); font-weight: 500; }
  .ref { margin: var(--s1) 0 0; font-size: var(--fs-sm); }
  .once .done { justify-self: start; margin: var(--s1) 0 0 calc(-1 * var(--s3)); }

  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  .w-name { width: 36%; }
  .w-used { width: 22%; }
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
    .w-used { width: 22%; }
    .end .btn { padding: 0 var(--s2); }
  }
</style>
