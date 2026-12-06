<script lang="ts">
  // An agent's Runs tab (#/settings/agents/<id>/runs): its messages waiting for your approval and the gateway's latest
  // decisions on its messages (sent, held, refused), then its whole run log, both newest first, 20 at a time with
  // Show older (lib/logpage), under "N of M runs today" (the daily cap, versioned like the rest; every trigger counts).
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { runsToday, type Agent, type Run } from '../lib/agents';
  import { ago } from '../lib/format';
  import { gateway, type LogEntry } from '../lib/gateway.svelte';
  import { LogPage } from '../lib/logpage.svelte';
  import { toast } from '../lib/toasts.svelte';
  import RunTable from './RunTable.svelte';
  import ShowOlder from './ShowOlder.svelte';

  let { agent }: { agent: Agent } = $props();
  let total = $state(0);
  let today = $state(0);
  const runs = new LogPage<Run>(async (query) => {
    const page = await api.get<{ runs: Run[]; total: number; today: number }>(`/agents/${agent.id}/runs?${query}`);
    ({ total, today } = page);
    return page.runs;
  });
  const messages = new LogPage<LogEntry>(async (query) => (await api.get<{ log: LogEntry[] }>(`/gateway/log?agent_id=${agent.id}&${query}`)).log);
  const cap = $derived(runsToday(today, agent.max_runs_per_day));
  const waiting = $derived(gateway.drafts.filter((d) => d.agent_id === agent.id && d.status === 'held').length);
  const fail = (err: unknown, what: string) => toast(err instanceof HttpError ? err.message : `Couldn’t load ${what}`, { tone: 'error' });

  onMount(() => {
    void runs.load().catch((err) => fail(err, 'the run log'));
    void gateway.loadOutbox().catch((err) => fail(err, 'its held messages'));
    void messages.load().catch((err) => fail(err, 'its messages'));
  });
</script>

{#if waiting || messages.rows.length}
  <section class="messages" aria-labelledby="messages-h">
    <h2 id="messages-h">Messages</h2>
    {#if waiting}<p class="notice warn" role="status">{waiting} of {agent.name}’s message{waiting === 1 ? '' : 's'} {waiting === 1 ? 'waits' : 'wait'} for your approval. <a href="#/settings/approvals">Approvals</a></p>{/if}
    <ul>
      {#each messages.rows as m (m.id)}
        <li><span class="when" title={m.at}>{ago(m.at)}</span>
          <span class="action {m.action}">{m.action}</span>
          <span class="to">to <span class="mono">{m.to.join(', ')}</span> on {m.channel}{#if m.run_id} · run {m.run_id}{/if}</span>
          {#if m.reason}<span class="why">{m.reason}</span>{/if}</li>
      {/each}
    </ul>
    <ShowOlder list={messages} />
  </section>
{/if}

<section class="runs" aria-labelledby="runs-h">
  <h2 id="runs-h" class="sr-only">Runs</h2>
  <p class="cap">{cap.label}{#if cap.capped} <span class="capped">· the cap: it runs again tomorrow</span>{/if} · {total} run{total === 1 ? '' : 's'} in all</p>
  {#if runs.rows.length}
    <RunTable runs={runs.rows} />
  {:else if runs.loaded}
    <p class="muted">No runs yet.</p>
  {/if}
  <ShowOlder list={runs} />
  <details class="how">
    <summary>How this works</summary>
    <p>Newest first, with what the agent answered. A run uses the version it started with. Under each: the tools its runtime called, as the runner read them from the runtime’s output (refused or failed calls counted), and what the gateway did with its messages, which loam records itself.</p>
    <p>Transcripts are kept only for an agent with “Keep transcripts” on (Access), from its next run: they hold whatever it read, your mail included. Each is kept 30 days, and goes at once when you delete the agent.</p>
    <p>API-equivalent is what a run would cost at API prices: on a subscription you aren’t charged, it counts against your plan’s usage limits.</p>
  </details>
</section>

<style>
  .messages { display: grid; gap: var(--s2); margin-bottom: var(--s6); }
  .messages h2 { margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  .messages ul { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); font-size: var(--fs-sm); }
  .messages li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 var(--s2); padding: var(--s2) 0; border-bottom: 1px solid var(--line); color: var(--ink-2); }
  .messages .notice a { color: inherit; font-weight: 600; text-underline-offset: 2px; }
  .when { color: var(--ink-3); white-space: nowrap; }
  .action { font-weight: 600; color: var(--ink); }
  .action.refused, .action.failed { color: var(--danger); }
  .action.held { color: var(--warn); }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .why { flex-basis: 100%; font-size: var(--fs-xs); color: var(--ink-3); overflow-wrap: anywhere; }
  .runs { display: grid; gap: var(--s3); }
  .cap { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .capped { color: var(--warn); font-weight: 600; }
  .muted { margin: 0; }
  .how > p + p { margin-top: var(--s2); }
</style>
