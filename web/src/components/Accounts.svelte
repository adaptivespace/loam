<script lang="ts">
  // Settings → Agents → Channels: the channel gateway's accounts, each opening its page. Accounts come with a
  // connector (email is the first, then Mattermost). Your own addresses on each channel were here; they're You →
  // Addresses (Addresses.svelte).
  import { onMount } from 'svelte';
  import { HttpError } from '../lib/api';
  import { gateway, TYPE_LABELS } from '../lib/gateway.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let loaded = $state(false);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  onMount(() => void gateway.loadAccounts().then(() => (loaded = true)).catch(fail));
</script>

<section aria-labelledby="channels-h">
  <SettingsHead id="channels-h" title="Channels" lead="The mailboxes and chat accounts your agents reach the outside world through, without ever seeing their credentials.">
    {#if gateway.connectors.length}<a class="btn" href="#/settings/channels/new"><Icon name="plus" size={15} />Add</a>{/if}
  </SettingsHead>
  <p class="yours">Your own address on each channel is in <a href="#/settings/addresses">You → Addresses</a>.</p>
  {#if !loaded}
    <p class="muted">Loading…</p>
  {:else if !gateway.accounts.length}
    <p class="empty">{gateway.connectors.length ? 'No accounts yet.' : 'No accounts yet: they come with a channel’s connector, email first.'}</p>
  {:else}
    <ul class="list" aria-label="Accounts">
      {#each gateway.accounts as a (a.id)}
        <li>
          <a class="row" href="#/settings/channels/{a.id}">
            <span class="name">{a.name}</span>
            <span class="kind">{a.connector} · {TYPE_LABELS[a.type]}{a.agent ? ` (${a.agent})` : ''} · {a.level} · up to {a.ceiling}</span>
            <span class="when">{a.enabled ? `${a.grants.length} grant${a.grants.length === 1 ? '' : 's'}` : 'Switched off'}</span>
            <Icon name="caret" size={16} />
          </a>
        </li>
      {/each}
    </ul>
  {/if}
  {#if loaded}
    <details class="how">
      <summary>How this works</summary>
      <p>loam sends for your agents, by the rules on each agent’s page (Access), and holds anything else for your approval.</p>
    </details>
  {/if}
</section>

<style>
  .list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .row { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; grid-template-areas: 'name when caret' 'kind kind caret'; column-gap: var(--s3); align-items: center; min-height: 56px; padding: var(--s2); border-bottom: 1px solid var(--line); color: var(--ink); text-decoration: none; }
  .row:hover { background: var(--hover); }
  .row > :global(:last-child) { grid-area: caret; color: var(--ink-3); }
  .name { grid-area: name; font-weight: 600; overflow-wrap: anywhere; }
  .kind { grid-area: kind; font-size: var(--fs-xs); color: var(--ink-3); }
  .when { grid-area: when; font-size: var(--fs-sm); color: var(--ink-2); }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  .how { margin-top: var(--s3); }
  .yours { margin: calc(-1 * var(--s4)) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .yours a { color: var(--accent); }
</style>
