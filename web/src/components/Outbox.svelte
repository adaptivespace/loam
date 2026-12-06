<script lang="ts">
  // Settings → Safety → Approval rules (Approvals before an earlier change): the global stop, what you allowed always, and
  // the gateway's log. What the gateway held, a message or a GitHub write, waits in your Inbox, where it's sent,
  // allowed or dropped. Allowed always: every Allow always, each a kind of GitHub write an agent may make on a
  // repository without asking you, also on its GitHub source's page; removing one takes no code, as it narrows what runs
  // may do. The log: every send, refusal, hold, approval and discard, by content hash, never the text, newest first, 20
  // at a time with Show older (lib/logpage). The global stop is the header's action, with its notice under the header:
  // while it's on, agents' sends and GitHub actions are refused, not held, and nothing held can be sent; Discard and
  // Refuse still work.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { board } from '../lib/board.svelte';
  import { gateway, stoppedSince, type Allowance, type LogEntry } from '../lib/gateway.svelte';
  import { LogPage } from '../lib/logpage.svelte';
  import { toast } from '../lib/toasts.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import ShowOlder from './ShowOlder.svelte';

  const log = new LogPage<LogEntry>(async (query) => (await api.get<{ log: LogEntry[] }>(`/gateway/log?${query}`)).log);
  let busy = $state(false);
  let allowances = $state<Allowance[] | null>(null);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const loadAllowances = async () => void (allowances = (await api.get<{ allowances: Allowance[] }>('/github/allowances')).allowances);
  const load = () => Promise.all([gateway.loadStop(), log.load(), loadAllowances()]);
  onMount(() => void load().catch(fail));

  async function removeAllowance(a: Allowance) {
    try {
      await api.del(`/github/allowances/${a.id}`);
      toast(`${a.agent}’s writes to ${a.words} on ${a.repo} wait for you again`);
    } catch (err) {
      fail(err);
    } finally {
      await loadAllowances().catch(fail);
    }
  }

  async function toggleStop() {
    if (busy || !gateway.stop) return;
    busy = true;
    const on = !gateway.stop.stopped;
    try {
      await gateway.setStopped(on);
      toast(on ? 'All outgoing agent messages and GitHub actions are stopped' : 'Agents’ messages and GitHub actions can go out again');
    } catch (err) {
      fail(err);
    } finally {
      busy = false;
      await load().catch(fail);
    }
  }
</script>

<section aria-labelledby="approvals-h">
  <SettingsHead id="approvals-h" title="Approval rules" lead="What may go out without asking you, the switch that stops everything agents send, and the log of what they sent, and what loam held or refused.">
    {#if gateway.stop?.stopped}
      <button class="btn" onclick={toggleStop} disabled={busy}>Turn outgoing messages and GitHub actions back on</button>
    {:else if gateway.stop}
      <button class="btn danger" onclick={toggleStop} disabled={busy} title="Every agent’s message on every channel, and every GitHub action, is refused until you turn them back on">Stop all outgoing messages and GitHub actions</button>
    {/if}
  </SettingsHead>

  {#if gateway.stop?.stopped}
    {@const flip = gateway.stop.history[0]}
    <div class="stopped">
      <p class="notice danger" role="alert">All outgoing agent messages and GitHub actions are stopped{flip ? ` since ${stoppedSince(flip.at, board.tz, board.now)}` : ''}. Agents’ sends and GitHub actions are refused and nothing held can be sent or allowed; Discard and Refuse still work.</p>
      <details class="how">
        <summary>How this works</summary>
        <p>Every agent’s message on every channel, and every GitHub action, is refused (403 gateway_stopped) and logged as a refusal; none is held for you, so a refused one has to be asked for again once you turn them back on. Send or Allow on a held one is refused too, and it stays held. Goals, the inbox and runs carry on.{flip ? ` Stopped by ${flip.by}, ${ago(flip.at)}.` : ''}</p>
      </details>
    </div>
  {/if}

  {#if allowances}
    <section class="allowed" aria-labelledby="allowed-h">
      <h2 id="allowed-h">Allowed always</h2>
      <p class="sub">Kinds of GitHub writes an agent may make on a repository without asking you. You allow one from a held write in your Inbox, with your 6-digit code. Removing one needs no code: its next write of that kind waits for you again.</p>
      <ul class="rules">
        {#each allowances as a (a.id)}
          <li><span class="what">{a.agent} may {a.words} on <span class="mono">{a.repo}</span> <span class="muted">since {ago(a.created_at)}</span></span>
            <button class="btn quiet small" onclick={() => removeAllowance(a)} aria-label="Remove: {a.agent} may {a.words} on {a.repo}">Remove</button></li>
        {:else}
          <li class="muted">Nothing: every GitHub write an agent asks for waits for you in your Inbox.</li>
        {/each}
      </ul>
    </section>
  {/if}

  {#if log.rows.length}
    <section class="log" aria-labelledby="log-h">
      <h2 id="log-h">Gateway log</h2>
      <p class="sub">Every send, refusal, hold, approval and discard, messages and GitHub actions, newest first, by content hash, never the text. What was posted on GitHub links there.</p>
      <table>
        <thead><tr><th>When</th><th>Agent</th><th>What</th><th>To</th><th>Why</th></tr></thead>
        <tbody>
          {#each log.rows as e (e.id)}
            <tr class="a-{e.action}">
              <td class="nowrap">{ago(e.at)}</td><td>{e.agent}</td><td class="action">{e.by === e.agent ? e.action : `${e.action} by ${e.by}`}</td>
              <td class="mono">{e.to.join(', ')}{#if e.result} · <a href={e.result} target="_blank" rel="noopener noreferrer">on GitHub</a>{/if}</td><td class="reason">{e.reason ?? ''}</td>
            </tr>
          {/each}
        </tbody>
      </table>
      <ShowOlder list={log} />
    </section>
  {/if}
</section>

<style>
  .stopped { display: grid; gap: var(--s2); margin: calc(-1 * var(--s3)) 0 var(--s5); }
  .allowed, .log { margin-top: var(--s7); }
  .rules { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .rules li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); min-height: 44px; padding: var(--s1) 0; border-bottom: 1px solid var(--line); font-size: var(--fs-sm); }
  .rules .what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .small { height: 28px; font-size: var(--fs-xs); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .sub { margin: var(--s1) 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); vertical-align: top; font-size: var(--fs-sm); }
  .nowrap { white-space: nowrap; }
  .action { text-transform: capitalize; font-weight: 600; }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .reason { overflow-wrap: anywhere; color: var(--ink-2); }
  .a-refused .action, .a-failed .action { color: var(--danger); }
  .a-held .action { color: var(--warn); }
</style>
