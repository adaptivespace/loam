<script lang="ts">
  // Settings → Connections → Sources: the integrations, with health dots. Each row opens its detail page. loam's own
  // sources' levels and the #private rules were below them; they're Safety → Who can see what (Levels.svelte).
  import { onMount } from 'svelte';
  import { ago } from '../lib/format';
  import { integrations, KIND_LABELS } from '../lib/integrations.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { healthChip } from '../lib/status';
  import StatusChip from './StatusChip.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let loaded = $state(false);
  onMount(() => void integrations.load().then(() => (loaded = true)).catch(() => toast('Couldn’t load sources', { tone: 'error' })));
</script>

<section aria-labelledby="sources-h">
  <SettingsHead id="sources-h" title="Sources" lead="The services loam syncs with, like your calendars and your notes; their secrets stay in Infisical or .env, and loam stores only their names.">
    <a class="btn" href="#/settings/sources/new"><Icon name="plus" size={15} />Add</a>
  </SettingsHead>
  {#if !loaded && !integrations.list.length}
    <p class="muted">Loading…</p>
  {:else if !integrations.list.length}
    <p class="empty">No sources yet. Add a calendar (docs/OPERATIONS.md D and E).</p>
  {:else}
    <ul class="list">
      {#each integrations.list as i (i.id)}
        <li>
          <a class="row" href="#/settings/sources/{i.id}" aria-label="{i.name}: {i.health.replace('_', ' ')}">
            <StatusChip {...healthChip({ health: i.health, synced: !!i.last_success_at, syncing: i.syncing })} />
            <span class="name">{i.name}{#if i.attention}<span class="attn" title="Needs your attention">!</span>{/if}</span>
            <span class="kind">{KIND_LABELS[i.kind] ?? i.kind} · {i.permission === 'read_write' ? 'read & write' : 'read'}{#if i.default_tags.length}{` · ${i.default_tags.map((t) => `#${t}`).join(' ')}`}{/if}</span>
            <span class="when">
              {#if !i.enabled}Disabled{:else if i.syncing}Syncing…{:else if i.last_success_at}Synced {ago(i.last_success_at)}{:else}Not synced yet{/if}
              {#if i.last_error}<span class="err">· {i.last_error}</span>{/if}
            </span>
            <Icon name="caret" size={16} />
          </a>
        </li>
      {/each}
    </ul>
  {/if}
  <p class="moved">How private loam’s own data is, and the rules that make mail and events #private, are in <a href="#/settings/levels">Safety → Who can see what</a>.</p>
</section>

<style>
  .list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .row { display: grid; grid-template-columns: 12px minmax(0, 1fr) auto 16px; grid-template-areas: 'dot name when caret' 'dot kind kind caret'; column-gap: var(--s3); align-items: center; min-height: 56px; padding: var(--s2); border-bottom: 1px solid var(--line); color: var(--ink); text-decoration: none; }
  .row:hover { background: var(--hover); }
  .moved { margin: var(--s4) 0 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .moved a { color: var(--accent); }
  .row > :global(:first-child) { grid-area: dot; }
  .row > :global(:last-child) { grid-area: caret; color: var(--ink-3); }
  .name { grid-area: name; font-weight: 600; display: flex; align-items: center; gap: 6px; }
  .attn { width: 16px; height: 16px; display: grid; place-items: center; border-radius: 50%; background: var(--warn); color: var(--bg); font-size: 10px; font-weight: 700; }
  .kind { grid-area: kind; font-size: var(--fs-xs); color: var(--ink-3); }
  .when { grid-area: when; font-size: var(--fs-sm); color: var(--ink-2); text-align: right; }
  .err { color: var(--danger); }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  @media (max-width: 600px) { .row { grid-template-areas: 'dot name name caret' 'dot kind kind caret' 'dot when when caret'; } .when { text-align: left; font-size: var(--fs-xs); } }
</style>
