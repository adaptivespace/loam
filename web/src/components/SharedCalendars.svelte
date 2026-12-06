<script lang="ts">
  // Settings → Shared calendars: the list, each row opening its page (SharedCalendar.svelte), where
  // what it shares is set, its link copied, rotated or downloaded, and sharing stopped.
  import { onMount } from 'svelte';
  import { ago } from '../lib/format';
  import { holds, loadFeeds, type Feed } from '../lib/feeds';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let feeds = $state<Feed[] | null>(null);
  onMount(() => void loadFeeds().then((f) => (feeds = f)).catch(() => toast('Couldn’t load shared calendars', { tone: 'error' })));
</script>

<section aria-labelledby="shared-h">
  <SettingsHead id="shared-h" title="Shared calendars" lead="Your goals as calendars other people subscribe to, each sharing only what you pick.">
    <a class="btn" href="#/settings/shared/new"><Icon name="plus" size={15} />New shared calendar</a>
  </SettingsHead>
  {#if feeds === null}
    <p class="muted">Loading…</p>
  {:else if !feeds.length}
    <p class="empty">Nothing shared yet.</p>
  {:else}
    <ul class="list">
      {#each feeds as f (f.id)}
        <li>
          <a class="row" href="#/settings/shared/{f.id}">
            <span class="name">{f.name}</span>
            <span class="holds">{holds(f)}</span>
            <span class="when">{f.last_fetched_at ? `Fetched ${ago(f.last_fetched_at)}` : 'Not fetched yet'}</span>
            <Icon name="caret" size={16} />
          </a>
        </li>
      {/each}
    </ul>
  {/if}
  <details class="how">
    <summary>How this works</summary>
    <p>Anyone with a link can read what it shares: make one per person you may want to stop sharing with. Their calendar app decides how often it refreshes (Google about once a day).</p>
  </details>
</section>

<style>
  .list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .row { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; grid-template-areas: 'name when caret' 'holds holds caret'; column-gap: var(--s3); align-items: center; min-height: 56px; padding: var(--s2); border-bottom: 1px solid var(--line); color: var(--ink); text-decoration: none; }
  .row:hover { background: var(--hover); }
  .row > :global(:last-child) { grid-area: caret; color: var(--ink-3); }
  .name { grid-area: name; font-weight: 600; overflow-wrap: anywhere; }
  .holds { grid-area: holds; font-size: var(--fs-xs); color: var(--ink-3); }
  .when { grid-area: when; font-size: var(--fs-sm); color: var(--ink-2); }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  .how { margin-top: var(--s3); }
</style>
