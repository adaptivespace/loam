<script lang="ts">
  // Share (ADR 0015): a public link to this article and the passages you highlighted, never your notes, that works
  // without a login for 14 days, or until you revoke it, archived or not; from a highlight, the same page at that
  // passage. Made on click and shown this once (loam keeps only its hash), copied when the browser lets it. Settings →
  // Shared links lists and revokes them.
  // A note (ADR 0015 § Notes): `note` gives what to send, the note as it's saved, rendered for the page
  // (lib/knowledge shareHtml), or null when it can't be shared now (it says why). The link is a copy made now, and the
  // box says so: a later edit doesn't change it.
  // `button` false: no Share button of its own, the owner's menu calls `share()` (the note page's ⋯, #118); the link's
  // box shows here once it's made.
  import { api, HttpError } from '../lib/api';
  import { toast } from '../lib/toasts.svelte';

  type NoteShare = { vault: number; path: string; etag: string; html: string };
  let { doc, highlight, note, button = true }: { doc?: string; highlight?: string; note?: () => Promise<NoteShare | null>; button?: boolean } = $props();
  let url = $state('');
  let busy = $state(false);
  const what = $derived(note ? 'this copy of the note' : 'this');

  async function make(): Promise<{ path: string } | null> {
    if (!note) return api.post<{ path: string }>(`/reading/documents/${doc}/shares`, highlight ? { highlight_id: highlight } : {});
    const n = await note();
    return n && api.post<{ path: string }>(`/vaults/${n.vault}/shares`, { path: n.path, etag: n.etag, html: n.html });
  }

  export async function share() {
    if (busy) return; // a second press (⋯ → Share again) while the first is on its way: one link
    busy = true;
    try {
      const made = await make();
      if (!made) return;
      url = new URL(made.path, location.origin).href;
      try {
        await navigator.clipboard.writeText(url);
        toast(`Link copied. Anyone with it can read ${what} for 14 days, or until you revoke it`);
      } catch {
        toast(`Link made: copy it from the box. Anyone with it can read ${what} for 14 days, or until you revoke it`);
      }
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t make a link', { tone: 'error' });
    } finally {
      busy = false;
    }
  }
</script>

{#if url}
  <input class="url" readonly value={url} aria-label={note ? 'Link to this note' : highlight ? 'Link to this passage' : 'Link to this article'} onfocus={(e) => e.currentTarget.select()} />
  {#if note}<span class="copy">A copy of the note as it is now: a later edit doesn’t change it. To share the edit, share the note again.</span>{/if}
{:else if button}
  <button class="share text-button" onclick={share} disabled={busy}>{busy ? 'Sharing…' : 'Share'}</button>
{/if}

<style>
  .url { width: min(100%, 34em); padding: 2px 6px; border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); color: var(--ink); font: 400 var(--fs-sm) / 1.4 var(--mono); }
  .copy { flex-basis: 100%; color: var(--ink-3); font-size: var(--fs-sm); }
</style>
