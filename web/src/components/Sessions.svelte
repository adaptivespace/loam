<script lang="ts">
  // Settings → Sign-in and devices: the browsers logged in as you, each revocable; revoking this one logs you out.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { ago } from '../lib/format';
  import { toast } from '../lib/toasts.svelte';
  import SettingsHead from './SettingsHead.svelte';

  type Session = { id: string; created_at: string; last_seen_at: string; expires_at: string; user_agent: string; ip: string; current: boolean };
  let { onLogout }: { onLogout: () => void } = $props();
  let sessions = $state<Session[] | null>(null);

  const load = async () => (sessions = await api.get<Session[]>('/sessions'));
  onMount(() => void load().catch(() => toast('Couldn’t load sessions', { tone: 'error' })));

  function device(ua: string) {
    const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
    const os = /iPhone|iPad/.test(ua) ? 'iOS' : /Android/.test(ua) ? 'Android' : /Mac OS X/.test(ua) ? 'macOS' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : '';
    return os ? `${browser} on ${os}` : browser;
  }

  async function revoke(s: Session) {
    if (s.current) return onLogout(); // a logout as any other: the warning, then the wipe
    await api.del(`/sessions/${s.id}`);
    await load();
    toast('Session revoked');
  }
</script>

<section aria-labelledby="sessions-h">
  <SettingsHead id="sessions-h" title="Sign-in and devices" lead="The browsers signed in as you, and your recovery codes. A sign-in ends after 7 days unused, and after 30 days regardless." />
  {#if sessions === null}
    <p class="muted">Loading…</p>
  {:else}
    <table>
      <thead><tr><th>Device</th><th>IP</th><th>Last active</th><th>Signed in</th><th><span class="sr-only">Actions</span></th></tr></thead>
      <tbody>
        {#each sessions as s (s.id)}
          <tr>
            <td>{device(s.user_agent)} {#if s.current}<span class="tag">This browser</span>{/if}</td>
            <td class="mono">{s.ip}</td>
            <td>{ago(s.last_seen_at)}</td>
            <td>{ago(s.created_at)}</td>
            <td class="end"><button class="btn quiet danger" onclick={() => revoke(s)}>{s.current ? 'Log out' : 'Revoke'}</button></td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}
</section>

<style>
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); height: 48px; }
  .mono { font-family: var(--mono); font-size: var(--fs-sm); color: var(--ink-2); }
  .end { text-align: right; padding-right: 0; }
  .tag { font-size: var(--fs-xs); color: var(--accent); margin-left: var(--s2); font-weight: 600; }
  @media (max-width: 600px) { th:nth-child(4), td:nth-child(4), th:nth-child(2), td:nth-child(2) { display: none; } }
</style>
