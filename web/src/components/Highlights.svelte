<script lang="ts">
  // Highlights (ADR 0035): what works across your documents, apart from the Reader, where you read one and make
  // highlights in it. Three tabs over the list, as the Reader's: Documents at #/highlights, the documents that have
  // highlights, Archive's too, newest saved first, or a search among them; each opens its highlights view in the Reader
  // (#/reader/<id>/highlights?from=highlights), with this list beside it. Review at #/highlights/review, the
  // daily review (ADR 0031): the list shows today's set, the pane its card (Review.svelte). And Favorites at
  // #/highlights/favorites: the list has every highlight you starred, the paper the one picked, at
  // #/highlights/favorites/<key>, else the newest while the list is beside it (Favorites.svelte). The Reader's old
  // addresses for Review and Documents redirect here (lib/highlights.ts, App.svelte). The page is the Reader's layout:
  // ListPane's list beside the paper (docs/UI.md rules 6–10); below 860 px Review, a favorite and a source show the pane,
  // the list folded into its strip, and Esc goes back to the list, a favorite's to Favorites, at the row it was. The keys
  // go through the list; `?` lists them. Back from the Reader, they go on from the row of what it showed, which has
  // the focus.
  import { onMount, tick, untrack } from 'svelte';
  import { FAVORITES, favoriteHref, favoriteOf, keyOf, SOURCES_TAB, stepTo, tabOf } from '../lib/highlights';
  import { sourceHref, sourceOf, type SourceKey } from '../lib/highlightsources';
  import { byDocument, favorites, highlightsTitle, returnTo, takeRow } from '../lib/highlights.svelte';
  import { bind } from '../lib/keys';
  import { toast } from '../lib/toasts.svelte';
  import '../mockups/fonts';
  import Favorites from './Favorites.svelte';
  import { PASSAGE } from './HighlightItem.svelte';
  import HighlightSource from './HighlightSource.svelte';
  import HighlightsList from './HighlightsList.svelte';
  import ListPane from './ListPane.svelte';
  import Review from './Review.svelte';

  let hash = $state(location.hash);
  const tab = $derived(tabOf(hash));
  const picked = $derived(favoriteOf(hash));
  const source = $derived(sourceOf(hash)); // Sources: the one in the pane
  let narrow = $state<boolean | undefined>(); // ListPane's: below its fold; undefined until it's measured
  const measured = $derived(narrow !== undefined);
  const wide = $derived(narrow === false); // the list beside the paper
  let listOpen = $state(false); // below the fold, the strip widened: the list over the paper
  const covered = $derived(!!narrow && listOpen); // the paper hidden under the list: its keys rest (Review's, Favorites')
  /** What the paper shows, for ListPane: a new one folds the list; none, and below the fold the list has the screen. */
  const current = $derived(tab === 'review' ? 'review' : tab === 'favorites' ? picked : tab === 'sources' && source !== null ? String(source) : null);
  const found = $derived(picked ? favorites.list?.find((h) => keyOf(h) === picked) ?? null : null);
  /** The favorite on the paper: the one picked, else the newest while the list is beside it. */
  const shown = $derived(tab !== 'favorites' ? null : picked ? found : wide ? favorites.list?.[0] ?? null : null);
  let list: HTMLElement | undefined = $state();
  let pane: HTMLElement | undefined = $state();

  onMount(() => {
    const onHash = () => (hash = location.hash);
    window.addEventListener('hashchange', onHash);
    return () => {
      window.removeEventListener('hashchange', onHash);
      returnTo.row = null; // a hand-off is for one arrival
    };
  });

  /** Another favorite on the paper, in place of the one in the address (its star taken back): Back skips the one gone. */
  function open(key: string | null) {
    history.replaceState(history.state, '', key ? favoriteHref(key) : FAVORITES);
    hash = location.hash;
  }

  // A link to a favorite past the list's first page: the list reads on till it has it. Once for each arrival at an
  // address (`sought`), as the list first comes: one deleted or unstarred while it's shown is never looked for.
  let sought: string | null = null;
  let seeking = $state(false);
  let seekFailed = $state(false);
  function seek(key: string) {
    [seeking, seekFailed] = [true, false];
    void favorites.seek(key).catch(() => (seekFailed = true)).finally(() => (seeking = false));
  }
  $effect(() => {
    const key = picked;
    if (key !== sought) seekFailed = false; // another address: its own look
    if (!key) return void (sought = null);
    if (!favorites.list || sought === key) return;
    sought = key;
    if (!found) untrack(() => seek(key));
  });
  /** What the paper says while the favorite picked isn't there: on its way, not to be had, or not a favorite. Never
   *  nothing: one not found with more left, and not being looked for, couldn't be had, with Try again. */
  const wait = $derived(!picked || found ? null
    : seeking || (!favorites.list && !favorites.failed) ? 'loading'
    : seekFailed || !favorites.list || favorites.more ? 'failed'
    : 'missing');
  const retry = () => (favorites.list ? seek(picked!) : void favorites.load());

  // On a phone, one at a time: a favorite opened, the focus on the paper; back to the list, on the row it was (the list
  // keeps where it was scrolled to; a browser that forgets brings the row into view as it takes the focus), or on the
  // empty list's words.
  let was: string | null = null;
  $effect(() => {
    const now = picked;
    untrack(() => {
      const before = was;
      was = now;
      if (!measured || wide || !list) return; // not measured yet, as the page opens
      void tick().then(() => {
        if (now && !before) pane?.querySelector<HTMLElement>('h2')?.focus();
        else if (!now && before) (list?.querySelector<HTMLElement>(`a[href="${favoriteHref(before)}"]`) ?? list?.querySelector<HTMLElement>('.none'))?.focus();
      });
    });
  });

  // Sources on a phone, as a favorite: a source opened, the focus on its pane's heading; back to the list, on its
  // row. Back there from the Reader, the pane's row of what it showed takes it from the heading (`takeRow`).
  let wasSource: SourceKey | null = null;
  $effect(() => {
    const now = source;
    untrack(() => {
      const before = wasSource;
      wasSource = now;
      if (!measured || wide || !list) return;
      void tick().then(() => {
        if (now !== null && before === null) pane?.querySelector<HTMLElement>('h1')?.focus();
        else if (now === null && before !== null) list?.querySelector<HTMLElement>(`a[href="${sourceHref(before)}"]`)?.focus();
      });
    });
  });

  // Back from the Reader: the row of what it showed (`returnTo`) takes the focus, in view, so the keys go on from
  // it. Once, as the list has it (a favorite, once found or known not to be), and only if the focus is still nowhere (a
  // slow seek doesn't take it from where you put it); one gone meanwhile, none. A favorite open on a phone has its
  // paper, the list hidden: the focus is the paper's, as opening one has it (above). A source's pane puts it on its own
  // row (HighlightSource).
  $effect(() => {
    const ready = tab === 'favorites' ? !!found || wait === 'failed' || wait === 'missing' : !!byDocument.listing;
    takeRow(measured && ready && tab !== 'sources', () => (wide || !picked ? list : null));
  });

  // The keys (lib/keys.ts's Highlights rows), but in Review, which has its own (Review.svelte): ↓ or j and ↑ or k
  // go through the list's rows, stopping at either end; at the last one loaded, with more to come, the next page comes
  // first (the list's own loadMore, as Show more). Enter (a row's own, a link's) and o open the row; Esc, below the fold with a
  // favorite or a source open, goes back to the list. In Favorites while the paper shows one (beside the list, or open
  // below the fold, its list folded), the next is shown at once, in place of the one in the address (`open`), so Back
  // doesn't step through them; else (the strip widened too) the focus moves alone. The focus goes with it, its row in view (open on a phone: its passage on the paper). f, n and the
  // drawer's Esc are the paper's (Favorites.svelte).
  const rows = () => [...(list?.querySelectorAll<HTMLAnchorElement>('li > a') ?? [])];
  /** The row you're at: the one with the focus, else the one marked. */
  function at(all: HTMLAnchorElement[]) {
    const i = all.indexOf(document.activeElement as HTMLAnchorElement);
    return i >= 0 ? i : all.findIndex((a) => a.hasAttribute('aria-current'));
  }
  async function move(by: 1 | -1) {
    const all = rows();
    const i = at(all);
    const listed = tab === 'favorites' ? favorites : tab === 'document' ? byDocument : null; // Sources' list has no more to load
    if (by > 0 && i >= 0 && i === all.length - 1 && listed?.more) {
      try {
        await listed.loadMore(); // asked once, a second ↓ or Show more meanwhile waiting on the same
      } catch {
        return void toast('Couldn’t load more', { tone: 'error' });
      }
      await tick();
      const now = rows();
      if (now.length > all.length && now[at(now)]?.href === all[i].href) void move(1); // still at the last: on (once)
      return;
    }
    const to = all[stepTo(i, all.length, by)];
    if (!to) return;
    const key = favoriteOf(to.hash);
    const showing = wide || listOpen || current === null; // the list shows: the focus moves in it, a widened strip opening nothing
    if (key && (wide || !showing)) open(key);
    if (showing) {
      to.focus({ preventScroll: true });
      to.scrollIntoView({ block: 'nearest' });
    } else {
      await tick();
      pane?.querySelector<HTMLElement>(PASSAGE)?.focus();
    }
  }
  function openRow() {
    const all = rows();
    all[at(all)]?.click();
  }
  $effect(() => {
    if (tab === 'review') return;
    return bind({
      selNext: () => void move(1),
      selPrev: () => void move(-1),
      rename: (e) => (e.key === 'Enter' ? openRow() : false), // not F2, the row's other key
      open: openRow,
      escape: () => (picked && !wide ? void (location.hash = FAVORITES) : source !== null && !wide ? void (location.hash = SOURCES_TAB) : false),
    });
  });
</script>

<!-- A list-and-detail page (docs/UI.md rules 6–10): ListPane's list beside the paper, folded below 860 px; its title and
     meta line Highlights' own (highlightsTitle), as beside a document opened from here in the Reader. -->
<div class="highlights">
  <ListPane title="Highlights" {current} count={highlightsTitle.documents} countLabel={highlightsTitle.said} bind:narrow bind:open={listOpen}>
    {#snippet meta()}{highlightsTitle.meta}{/snippet}
    {#snippet column(fold)}<div bind:this={list}><HighlightsList {tab} current={shown && keyOf(shown)} {source} onpicked={fold} /></div>{/snippet}
    {#snippet detail()}
      <section class="pane" bind:this={pane} aria-label={tab === 'review' ? 'Review' : tab === 'favorites' ? 'Favorites' : tab === 'sources' ? 'Source' : 'Highlights'}>
        {#if tab === 'sources'}
          {#if source !== null}<div class="scroll">{#key source}<HighlightSource key={source} />{/key}</div>
          {:else}<p class="pick">Pick a source to see its highlights and how it’s doing.</p>{/if}
        {:else if tab === 'review'}<Review resting={covered} />
        {:else if tab === 'favorites'}<Favorites h={shown} {wait} onretry={retry} onopen={open} resting={covered} />
        {:else if byDocument.docs.length}<p class="pick">Pick a document to see its highlights.</p>{/if}
      </section>
    {/snippet}
  </ListPane>
</div>

<style>
  .highlights { height: 100%; min-height: 0; }

  /* The Reader's paper (docs/UI.md rule 22), its labels in DM Sans (--font), under the review's card (Review.svelte). */
  .pane { --font: var(--sans); position: relative; flex: 1; min-width: 0; display: flex; background: var(--paper); color: var(--paper-ink);
    font-family: var(--sans); }
  .scroll { flex: 1; min-width: 0; overflow: auto; }
  .pick { margin: 30vh auto 0; text-align: center; font: italic 400 var(--read-fs) / 1.6 var(--serif); color: var(--paper-muted); }
</style>
