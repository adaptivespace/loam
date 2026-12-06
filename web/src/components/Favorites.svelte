<script lang="ts">
  // The Highlights page's Favorites tab, the paper beside its list: the favorite picked there, or the newest
  // while the list is beside it (Highlights.svelte), on the Reader's paper. A HighlightItem, as in a document's highlights
  // view: its drawer, note, Make a task, Share and Delete, and its star; under the passage, its document, which opens
  // that document's highlights view in the Reader, and Show in article opens the article at the passage, both still in
  // Highlights, their way back this favorite (`from=favorites/<key>`). Edit passage, which needs the article (ADR
  // 0035), opens it with the edit started, and Save or Cancel come back here; a book's has none. Taking its star
  // back takes it off the list at once, and a delete too, and shows the next, else the one before (`onopen`), the focus
  // on its star.
  // A note loads the list again, in place (lib/highlights.svelte.ts). The list's states (loading, none) are the list's
  // (HighlightsList.svelte); while the one picked isn't there (`wait`) the paper says why: on its way, couldn't be
  // loaded (Try again), or not a favorite (a link to one unstarred since). Its keys: f its star, n its note,
  // Esc closes its drawer (the list's are Highlights.svelte's).
  import { onMount, tick } from 'svelte';
  import { editHref, fromFavorite, keyOf, passageHref, readerHref, stateKey, type Favorite, type Highlight } from '../lib/highlights';
  import { byDocument, favorites } from '../lib/highlights.svelte';
  import { bind } from '../lib/keys';
  import HighlightItem, { PASSAGE } from './HighlightItem.svelte';

  type Props = {
    h: Favorite | null;
    wait?: 'loading' | 'failed' | 'missing' | null; // the one picked, not there (yet): Highlights.svelte
    onretry?: () => void;
    onopen: (key: string | null) => void;
    resting?: boolean; // the paper under the list, widened from its strip (ListPane): its keys rest
  };
  let { h, wait = null, onretry, onopen, resting = false }: Props = $props();

  const library = $derived(byDocument.listing?.library ?? null); // HighlightsList loads it beside this
  let opened = $state<string | null>(null);
  let moving = $state(false); // on to the next page's first, its star taken back from the last one loaded
  let paper: HTMLElement | undefined = $state();
  let list: HTMLElement | undefined = $state();
  let heading: HTMLElement | undefined = $state();
  const keyed = (x: Highlight) => `${x.document_id}:${stateKey(x)}`;
  // Another favorite shown (the keys, a click in the list, a star taken back): its drawer closed, not the last one's
  // opened on it. The same one drawn anew (a note loads the list again) keeps it.
  const shownKey = $derived(h && keyed(h));
  $effect(() => {
    void shownKey;
    opened = null;
  });

  /** The drawer closed, the focus back on the passage. */
  async function close() {
    opened = null;
    await tick();
    list?.querySelector<HTMLElement>(PASSAGE)?.focus();
  }
  /** Enter or o with the focus on the paper: its drawer opened, or closed; elsewhere they're the list's (its row). */
  function toggle() {
    if (!h || !library?.writable || !paper?.contains(document.activeElement)) return false;
    if (opened === keyed(h)) void close();
    else opened = keyed(h);
  }
  onMount(() => void favorites.reload());
  $effect(() => {
    if (resting) return;
    // Above the page's keys, so Esc closes the drawer before a phone's goes back to the list, and Enter or o on the
    // paper open it rather than the list's row.
    return bind({
      focus: () => void list?.querySelector<HTMLButtonElement>('.star')?.click(), // f: as a tap, through `changed`
      new: () => (h && library?.writable ? void (opened = keyed(h)) : false),
      open: toggle,
      rename: (e) => (e.key === 'Enter' ? toggle() : false),
      escape: () => (h && opened === keyed(h) ? void close() : false),
    }, { priority: 1 });
  });

  /** A star taken back, or a delete: the next is shown, else the one before, the focus on its star. Any other change
   *  (a note) loads the list again, in place. */
  async function changed(was: Favorite, now?: Highlight) {
    if (now?.favorite) return;
    const [key, address] = [keyOf(was), location.hash];
    const at = favorites.list?.findIndex((x) => keyOf(x) === key) ?? -1;
    const showing = !!h && keyOf(h) === key;
    if (now) favorites.drop(was);
    else await favorites.reload();
    // Not the one shown, still listed (a note), or another picked meanwhile: nothing moves.
    const moved = () => location.hash !== address;
    if (!showing || favorites.list?.some((x) => keyOf(x) === key) || moved()) return;
    // The last one loaded, with more to come: the next is on the next page (asked once it's gone, so none is skipped).
    // Meanwhile the address still names the one gone: the paper says Loading, not why it can't be found (`moving`).
    if (at >= (favorites.list?.length ?? 0) && favorites.more) {
      moving = true;
      await favorites.loadMore().catch(() => {});
      moving = false;
    }
    if (moved()) return;
    const rest = favorites.list ?? [];
    const next = rest[at] ?? rest[at - 1] ?? null;
    onopen(next && keyOf(next));
    await tick();
    (list?.querySelector<HTMLElement>('.star') ?? heading)?.focus();
  }
</script>

<section class="favorites" aria-labelledby="favorites-h" bind:this={paper}>
  <div class="leaf">
    <p class="label">Highlights</p>
    <h2 id="favorites-h" tabindex="-1" bind:this={heading}>Favorites</h2>
    {#if h}
      <ul class="hls" aria-label="The favorite shown" bind:this={list}>
        {#key keyOf(h)}
          <HighlightItem {h} doc={h.document} open={opened === keyed(h)} writable={!!library?.writable}
            ontoggle={(on) => (opened = on ? keyed(h!) : null)} onshow={h.document.highlights_only ? undefined : () => (location.hash = passageHref(h!))}
            onedit={h.document.highlights_only ? undefined : () => (location.hash = editHref(h!))}
            source={{ title: h.document.title, href: readerHref(h.document_id, true, fromFavorite(keyOf(h))) }} onchange={(now) => changed(h!, now)} />
        {/key}
      </ul>
    {:else if moving}
      <p class="quiet">Loading…</p>
    {:else if wait === 'missing'}
      <p class="quiet">This highlight isn’t among your favorites.</p>
    {:else if wait === 'failed'}
      <p class="quiet">Couldn’t load your favorites. <button class="link" onclick={onretry}>Try again</button></p>
    {:else if wait === 'loading'}
      <p class="quiet">Loading…</p>
    {/if}
  </div>
</section>

<style>
  /* The Reader's paper and its highlights view's column (Reader.svelte's .leaf and .hls), over the pane as Review is. */
  .favorites { position: absolute; inset: 0; overflow-y: auto; background: var(--paper); }
  .leaf { max-width: 700px; margin: 0 auto; padding: var(--read-pad); padding-top: 72px; font: 400 var(--read-fs) / 1.8 var(--serif); letter-spacing: -0.01em; }
  .label { margin: 0 0 var(--s3); font: 600 var(--fs-xs) / 1 var(--font); letter-spacing: 0.12em; text-transform: uppercase; color: var(--paper-muted); }
  h2 { margin: 0 0 1.6em; font-size: var(--read-h2); font-weight: 500; line-height: 1.25; letter-spacing: -0.015em; }
  h2:focus { outline: none; } /* focused in code (a phone's open, the last star gone): where you are, not a control */
  .hls { margin: 0; padding: 0; list-style: none; }
  .quiet { margin: 0; color: var(--paper-muted); font: italic 400 var(--read-fs) / 1.6 var(--serif); }
  .link { border: 0; background: none; padding: 0; color: inherit; text-decoration: underline; font: inherit; }

  @media (max-width: 760px) {
    .leaf { padding-top: 56px; }
  }
</style>
