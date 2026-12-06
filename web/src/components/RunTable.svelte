<script lang="ts">
  // Runs as the agent page's Runs tab shows them: when, version, trigger, status, API-equivalent cost and the agent's
  // summary, newest first, with what each run did: the tools it called and what the gateway did with its
  // messages. A run whose agent keeps transcripts has a Transcript button that opens it below the row.
  import { api, HttpError } from '../lib/api';
  import { gatewayLine, memoryLine, notesLine, skillsLine, toolsLine, transcriptLines, TRIGGERS, type Run, type TranscriptLine } from '../lib/agents';
  import { ago, duration } from '../lib/format';
  import { toast } from '../lib/toasts.svelte';

  let { runs }: { runs: Run[] } = $props();
  const API_EQUIVALENT = 'What this run would cost at API prices. On a subscription you aren’t charged; it counts against your plan’s usage limits.';
  const STATUS: Record<Run['status'], string> = { running: 'Running', ok: 'OK', failed: 'Failed', expired: 'Expired' };
  const took = (r: Run) => (r.ended_at ? duration(Math.max(1, Math.round((Date.parse(r.ended_at) - Date.parse(r.started_at)) / 60000))) : '');

  // The run last asked for (not state): a reply that comes back after another run's was asked for, or after Hide, is
  // dropped, so a slow answer never opens under the wrong row.
  let askedTranscript: number | null = null;
  let open = $state<number | null>(null); // the run whose transcript shows
  let lines = $state<TranscriptLine[]>([]);
  async function toggle(r: Run) {
    if (open === r.id) {
      open = askedTranscript = null;
      return;
    }
    askedTranscript = r.id;
    try {
      const content = (await api.get<{ content: string }>(`/runs/${r.id}/transcript`)).content;
      if (askedTranscript !== r.id) return;
      lines = transcriptLines(content);
      open = r.id;
    } catch (err) {
      if (askedTranscript === r.id) toast(err instanceof HttpError ? err.message : 'Couldn’t load the transcript', { tone: 'error' });
    }
  }
</script>

<div class="scroll"><table>
  <thead><tr><th>Started</th><th>Version</th><th>Trigger</th><th>Status</th><th title={API_EQUIVALENT}>API-equivalent</th><th>Summary</th></tr></thead>
  <tbody>
    {#each runs as r (r.id)}
      {@const tools = toolsLine(r.tools)}
      {@const sent = gatewayLine(r.gateway)}
      {@const kept = memoryLine(r.memory)}
      {@const wrote = notesLine(r.notes)}
      {@const had = skillsLine(r)}
      <tr>
        <td class="nowrap" title={r.started_at}>{ago(r.started_at)}{#if took(r)}<span class="muted">{` · ${took(r)}`}</span>{/if}</td>
        <td>v{r.version}</td>
        <td>{TRIGGERS[r.trigger]}</td>
        <td class:failed={r.status === 'failed' || r.status === 'expired'}>{STATUS[r.status]}{#if r.exit_code !== null && r.exit_code !== 0}{` (${r.exit_code})`}{/if}</td>
        <td class="nowrap" title={API_EQUIVALENT}>{r.cost_usd === null ? '' : `$${r.cost_usd.toFixed(2)}`}</td>
        <td class="run-summary">
          {r.summary ?? ''}
          {#if tools || sent || kept || wrote || r.tools}
            <span class="did">{r.tools && !tools ? 'No tools' : tools}{#if sent}{tools || r.tools ? ' · ' : ''}Messages: {sent}{/if}{#if kept}{tools || r.tools || sent ? ' · ' : ''}Memory: {kept}{/if}{#if wrote}<span title={r.notes!.map((x) => `${x.action} ${x.path} (${x.commit.slice(0, 7)})`).join('\n')}>{tools || r.tools || sent || kept ? ' · ' : ''}Notes: {wrote}</span>{/if}</span>
          {/if}
          {#if had}<span class="did">Skills: {had}</span>{/if}
          {#if r.transcript}
            <button type="button" class="link" aria-expanded={open === r.id} aria-controls="transcript-{r.id}" onclick={() => toggle(r)}>
              {open === r.id ? 'Hide transcript' : 'Transcript'}</button>
          {/if}
        </td>
      </tr>
      <!-- staff-engineer: the transcript opens as a scrolling box with a name, focusable so the keyboard can scroll it;
           svelte's a11y check doesn't know such a box may take focus. It stays a list, so its lines keep their semantics. -->
      {#if open === r.id}
        <tr class="transcript-row"><td colspan="6">
          <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
          <ol class="transcript" id="transcript-{r.id}" tabindex="0" aria-label="Transcript of the run {ago(r.started_at)}">
            {#each lines as l, i (i)}<li class={l.kind}>{l.text}</li>{:else}<li class="note">Nothing in it.</li>{/each}
          </ol>
        </td></tr>
      {/if}
    {/each}
  </tbody>
</table></div>

<style>
  /* On a phone the table scrolls on its own; the page doesn't. */
  .scroll { overflow-x: auto; container-type: inline-size; }
  table { width: 100%; min-width: 560px; border-collapse: collapse; }
  th { text-align: left; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); height: 44px; font-size: var(--fs-sm); }
  .nowrap { white-space: nowrap; }
  .failed { color: var(--danger); }
  .run-summary { overflow-wrap: anywhere; color: var(--ink-2); }
  .did { display: block; margin-top: 2px; font-size: var(--fs-xs); color: var(--ink-3); }
  .link { border: 0; background: none; padding: 0; margin-top: 2px; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font-size: var(--fs-xs); }
  .transcript-row td { height: auto; padding: 0 0 var(--s3); }
  .transcript { list-style: none; margin: 0; padding: var(--s2) var(--s3); max-height: 420px; overflow: auto; border: 1px solid var(--line); border-radius: var(--radius);
    background: var(--surface); display: grid; gap: var(--s1); font-size: var(--fs-xs); }
  .transcript li { white-space: pre-wrap; overflow-wrap: anywhere; color: var(--ink-2); }
  .transcript .agent { color: var(--ink); }
  .transcript .call { font-family: var(--mono); color: var(--accent); }
  .transcript .call::before { content: '→ '; }
  .transcript .answer { font-family: var(--mono); color: var(--ink-3); }
  .transcript .answer::before { content: '← '; }
  .transcript .error { font-family: var(--mono); color: var(--danger); }
  .transcript .error::before { content: '← '; }
  .transcript .note { font-style: italic; color: var(--ink-3); }
  /* In the table's sideways scroll on a phone: pinned to its left edge, as wide as what shows of it, so it reads whole. */
  .transcript { position: sticky; left: 0; max-width: 100cqi; box-sizing: border-box; }
</style>
