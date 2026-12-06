<script lang="ts">
  // A calendar's health, only when it needs attention: a dot per unhealthy calendar, ringed in the status chip's colour
  // (docs/UI.md rule 23: needs attention amber, a failure red), and when it last synced. Healthy calendars show nothing. Clicking opens the integration's page with its sync log.
  import { events } from '../lib/events.svelte';
  import { ago } from '../lib/format';
  import { healthStatus } from '../lib/status';

  const unhealthy = $derived(events.calendars.filter((c) => c.health !== 'ok'));
  const tone = (health: (typeof events.calendars)[number]['health']) => (healthStatus(health) === 'attention' ? 'warn' : 'bad');
  const title = (c: (typeof events.calendars)[number]) =>
    `${c.name} (${c.integration}) · ${c.health === 'ok' ? 'synced' : c.health.replace('_', ' ')}` +
    `${c.last_success_at ? ` · last synced ${ago(c.last_success_at)}` : ' · not synced yet'}${c.last_error ? ` · ${c.last_error}` : ''}`;
</script>

{#if unhealthy.length}
  <span class="legend" aria-label="Calendars needing attention">
    {#each unhealthy as c (c.source_id)}
      <a class="dot {tone(c.health)}" style:--c={c.color ?? 'var(--ink-3)'} href="#/settings/sources/{c.integration_id}" title={title(c)} aria-label={title(c)}></a>
    {/each}
    <a class="since {tone(unhealthy[0].health)}" href="#/settings/sources/{unhealthy[0].integration_id}">{unhealthy[0].last_success_at ? `last synced ${ago(unhealthy[0].last_success_at)}` : 'not synced yet'}</a>
  </span>
{/if}

<style>
  .legend { margin-left: auto; display: inline-flex; align-items: center; gap: 5px; padding-right: var(--s1); }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c); box-shadow: 0 0 0 1px var(--bg); }
  .dot.warn { box-shadow: 0 0 0 2px var(--warn); }
  .dot.bad { box-shadow: 0 0 0 2px var(--danger); }
  .since { font-size: var(--fs-xs); text-decoration: none; }
  .since.warn { color: var(--warn); }
  .since.bad { color: var(--danger); }
</style>
