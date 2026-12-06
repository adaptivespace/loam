<script lang="ts">
  // Settings → Shared links (ADR 0015): every live link to a Reader article or a note, how often it was
  // opened, and Revoke, one or all. A revoked link answers "doesn’t work" from the next request on. Links are made from
  // the Reader's Share and from Knowledge's.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { ago, dateIn, dayLabel } from '../lib/format';
  import { noteHref } from '../lib/knowledge';
  import { toast } from '../lib/toasts.svelte';
  import SettingsHead from './SettingsHead.svelte';

  type Link = ({ kind: 'article'; document_id: string } | { kind: 'note'; vault_id: number; note_path: string })
    & { id: number; title: string; created_at: string; expires_at: string; views: number; last_viewed_at: string | null };
  let links = $state<Link[] | null>(null);
  let confirming = $state(false);

  const load = async () => (links = (await api.get<{ shares: Link[] }>('/shares')).shares);
  onMount(() => void load().catch(() => toast('Couldn’t load shared links', { tone: 'error' })));

  const href = (l: Link) => (l.kind === 'note' ? noteHref(l.vault_id, l.note_path) : `#/reader/${l.document_id}`);
  const day = (iso: string) => dayLabel(dateIn(iso, board.tz), board.today());

  async function revoke(l: Link | null) {
    confirming = false;
    try {
      await api.del(l ? `/shares/${l.id}` : '/shares');
      toast(l ? `Revoked the link to “${l.title}”` : 'Revoked every link');
      await load();
    } catch {
      toast('Couldn’t revoke', { tone: 'error' });
    }
  }
</script>

<section aria-labelledby="links-h">
  <SettingsHead id="links-h" title="Shared links" lead="Public links to a Reader article and the passages you highlighted (never what you noted on them), or to a copy of one of your vaults’ notes. Anyone with one can read it, without logging in, for 14 days, or until you revoke it. Archiving the article doesn’t end it; deleting, renaming or moving the note does.">
    {#if links?.length}
      {#if confirming}
        <span class="confirm">Revoke all {links.length}? <button class="btn danger" onclick={() => revoke(null)}>Revoke all</button> <button class="btn quiet" onclick={() => (confirming = false)}>Keep</button></span>
      {:else}<button class="btn" onclick={() => (confirming = true)}>Revoke all</button>{/if}
    {/if}
  </SettingsHead>
  {#if links === null}
    <p class="muted">Loading…</p>
  {:else if !links.length}
    <p class="empty">Nothing shared. In the Reader, Share on an article or a highlight makes a link; in Notes, Share on a note.</p>
  {:else}
    <table>
      <thead><tr><th>Shared</th><th>Made</th><th>Expires</th><th>Views</th><th><span class="sr-only">Actions</span></th></tr></thead>
      <tbody>
        {#each links as l (l.id)}
          <tr>
            <td><a href={href(l)}>{l.title}</a>{#if l.kind === 'note'}<span class="kind"> · note</span>{/if}</td>
            <td>{ago(l.created_at)}</td>
            <td>{day(l.expires_at)}</td>
            <td title={l.last_viewed_at ? `Last opened ${ago(l.last_viewed_at)}` : 'Not opened yet'}>{l.views}</td>
            <td class="end"><button class="btn quiet danger" onclick={() => revoke(l)} aria-label="Revoke the link to {l.title}">Revoke</button></td>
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
  td a { color: var(--ink); overflow-wrap: anywhere; }
  .kind { color: var(--ink-3); }
  .end { text-align: right; padding-right: 0; }
  .confirm { display: inline-flex; align-items: center; gap: var(--s2); color: var(--ink-2); }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  @media (max-width: 600px) { th:nth-child(2), td:nth-child(2) { display: none; } }
</style>
