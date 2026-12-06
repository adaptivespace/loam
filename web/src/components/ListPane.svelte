<script lang="ts" module>
  /** The frame's width below which its list folds: 860 px of viewport less the 84 px left bar (docs/UI.md rule 9). The
   *  container query below says the same, `(width < 776px)`: keep the two together. */
  export const FOLD_PX = 776;
</script>

<script lang="ts">
  // A list-and-detail page's frame (docs/UI.md rules 6–10, 13, 22): a 320 px list on the ground beside the detail.
  // Below 860 px (rule 9) the page opens on the detail and the list folds into a titled strip at its left edge, as wide as
  // the left bar: the page's name in vertical capitals, its count below. The strip widens the list over the detail, which
  // stays laid out underneath (hidden and inert), so its scroll position and measures survive; a link followed in the
  // list (`current` changing, or the open item's own link) folds it back. No back button. "Below 860 px" is the viewport
  // beside the 84 px left bar, so the frame itself under FOLD_PX (a container query): beside a wider bar it folds sooner,
  // and the detail keeps its room. `narrow` and `open` tell the page whether the list is folded or over the detail, for
  // keys that act on the detail (the Reader's); `narrow` is undefined until the frame is measured. Esc, and `column`'s
  // `fold` (a list's control that changes nothing, as a click on the tab already on), fold the widened list back.
  // `scroller` is the list's own scroller (where a page restores its place); `side` sits beside it at the list's right
  // edge, outside it, so it stays put as the rows scroll (the Contacts index).
  // `peek` (the Calendar's exception to rule 9): there's no item to pick, the detail always shows; below the fold the
  // strip opens the list as a 320 px panel over the detail's left edge, the strip staying beside it, so the detail stays
  // in view and usable (a goal dragged from the list drops on the grid); the strip, Esc, or the page (on a drop) folds it
  // back onto the strip. On a phone the panel covers the detail, as the full list does elsewhere, the strip beside it.
  // staff-engineer: with nothing picked (`current` null) the list shows in full, below the fold too: rule 9's "the
  // detail of the picked item, or the first one", read for the Reader, where opening the first would mark it read.
  import { tick, untrack, type Snippet } from 'svelte';
  import { bind } from '../lib/keys';

  let { title, count, countLabel, current = null, open = $bindable(false), narrow = $bindable(), scroller = $bindable(), peek = false, meta, column, side, detail }: {
    title: string; count?: number | string; countLabel?: string; current?: string | null; open?: boolean; narrow?: boolean;
    scroller?: HTMLElement; peek?: boolean; meta?: Snippet; column: Snippet<[fold: () => void]>; side?: Snippet; detail: Snippet;
  } = $props();

  let aside = $state<HTMLElement>();
  let strip = $state<HTMLButtonElement>();
  const bodyId = $props.id();
  let pane = $state<HTMLElement>();
  let width = $state(0);
  $effect(() => {
    narrow = width > 0 ? width < FOLD_PX : undefined;
    if (narrow === false) open = false; // wide again: no strip to have widened (not before it's measured: a page may open it)
  });
  // Above the page's own keys (priority 1), whose detail is covered meanwhile.
  $effect(() => (open ? bind({ escape: () => (peek ? foldToStrip() : fold()) }, { priority: 1 }) : undefined));
  // The pick last seen: a new one folds the list (not state: read only here). Not on mounting: a list a page keeps open
  // across a remount (the Calendar's, from Day to Week) stays open. Below the fold, unpicked with the focus in the
  // detail (the Reader's last article archived or deleted), the detail hides: the focus, lost with it, goes to the
  // list it shows, not to the page's body; not when the page put it somewhere already (Contacts' Back, on its row).
  let picked: string | null | undefined = untrack(() => current);
  $effect.pre(() => {
    if (current === picked) return;
    const unpicked = current === null && !peek && !!narrow && !!pane?.contains(document.activeElement);
    picked = current;
    fold();
    if (unpicked) void tick().then(() => {
      const at = document.activeElement;
      if (!at || at === document.body || pane?.contains(at)) aside?.focus({ preventScroll: true });
    });
  });

  // The list's scroll while it shows, put back when it shows again: a browser may lose a scroller's place while it's out
  // of the layout (display: none), as Chromium sometimes does. Below the fold it's hidden while an item shows, folded.
  let kept = 0;
  const hidden = $derived(!!narrow && !open && (current !== null || peek));
  let wasHidden = false;
  $effect(() => {
    const h = hidden;
    untrack(() => {
      if (wasHidden && !h && scroller && kept && scroller.scrollTop !== kept) scroller.scrollTop = kept;
    });
    wasHidden = h;
  });

  async function widen() {
    open = true;
    await tick();
    aside?.focus({ preventScroll: true }); // the strip it was on is gone: the list takes the focus
  }

  /** Back into the strip; the focus, if it was in the list, to the detail it uncovers, once that's shown (no longer
   *  inert or hidden): on every pick, from the widened list or the full one with nothing picked before. */
  function fold() {
    const inList = aside?.contains(document.activeElement);
    open = false;
    // To the page's own scroller when it names one (tabindex -1, as the Reader's article does), so End and Space page it.
    if (inList && narrow) void tick().then(() => (pane?.querySelector<HTMLElement>('[tabindex="-1"]') ?? pane)?.focus({ preventScroll: true }));
  }

  /** A peeking list folded back, the focus on the strip that opened it (the detail was never covered). */
  async function foldToStrip() {
    open = false;
    await tick();
    strip?.focus({ preventScroll: true });
  }

  /** A link followed in the list folds it, the open item's own too (no hashchange, so `current` stays). */
  function followed(e: MouseEvent) {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return; // a new tab or window: this page stays as it is
    if (open && (e.target as Element | null)?.closest('a[href]')) fold();
  }
</script>

<!-- A new address folds a widened list (a link followed in it); not a peeking one, which a drop, Esc or its strip folds
     (docs/UI.md, Calendar): its Day | Week switch is an address. -->
<svelte:window onhashchange={() => { if (open && !peek) fold(); }} />

<!-- peek: nothing to pick, so never "unpicked": the detail always shows. -->
<div class="frame" class:open class:peek class:unpicked={!current && !peek} bind:clientWidth={width}>
  <aside class="list" aria-label={title} bind:this={aside} tabindex="-1">
    <button class="strip" type="button" bind:this={strip} onclick={peek && open ? foldToStrip : widen} aria-expanded={open} aria-controls={bodyId}
      tabindex={open && !peek ? -1 : undefined} aria-label="{title}{open ? '' : ': show the list'}{countLabel ? `, ${countLabel}` : ''}">
      <span class="v" aria-hidden="true">{title}</span>
      {#if count != null && count !== ''}<span class="n" aria-hidden="true">{count}</span>{/if}
    </button>
    <div class="body" id={bodyId}>
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions: the links in it are the controls; this only hears them -->
      <div class="content" onclick={followed} bind:this={scroller} onscroll={() => { if (scroller && scroller.clientHeight > 0) kept = scroller.scrollTop; }}>
        <header class="head">
          <h1>{title}</h1>
          {#if meta}<p class="meta">{@render meta()}</p>{/if}
        </header>
        {@render column(fold)}
      </div>
      {#if side}<div class="side">{@render side()}</div>{/if}
    </div>
  </aside>
  <div class="detail" bind:this={pane} tabindex="-1" inert={narrow && open && !peek}>{@render detail()}</div>
</div>

<style>
  .frame { position: relative; height: 100%; min-height: 0; display: flex; container: listpane / inline-size; }
  .list { flex: none; width: var(--list-w); min-height: 0; display: flex; flex-direction: column; background: var(--bg);
          border-right: 1px solid var(--line); overflow: hidden; }
  .list:focus, .detail:focus { outline: none; }
  .body { flex: 1; min-height: 0; display: flex; background: var(--bg); }
  .side { flex: none; display: flex; min-height: 0; }
  /* overscroll-behavior-x: a two-finger swipe on a row (the Reader's archive) never takes the browser back. */
  .content { flex: 1; min-width: 0; min-height: 0; overflow: auto; overscroll-behavior-x: contain; padding: 22px var(--s4) var(--s6); background: var(--bg); }
  .head { margin-bottom: var(--s4); }
  h1 { margin: 0; font-size: var(--fs-2xl); font-weight: var(--title-weight); letter-spacing: -0.02em; line-height: 1.15; }
  .meta { margin: 3px 0 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .detail { flex: 1; min-width: 0; min-height: 0; display: flex; }
  .detail > :global(*) { flex: 1; min-width: 0; }

  /* The strip: Horizons' collapsed column's look (Column.svelte), the whole height a button. */
  .strip { display: none; flex: 1; flex-direction: column; align-items: center; gap: var(--s2); width: 100%; padding: 22px 0;
           border: 0; background: var(--bg); color: var(--ink-2); }
  .strip:hover { background: var(--surface); color: var(--ink); }
  .strip:focus-visible { outline-offset: -2px; } /* inside the list, whose overflow would clip it */
  .v { writing-mode: vertical-rl; text-transform: uppercase; font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.08em; }
  .n { font-size: var(--fs-xs); color: var(--ink-3); }

  /* Below 860 px beside the 84 px left bar (rule 9): the frame under FOLD_PX. The strip keeps its place while the list is
     open, the list laid over the frame from it, so the detail underneath keeps its width and its scroll. */
  @container listpane (width < 776px) {
    /* Room below the last row for the action overlay in the corner (ActionOverlay: a 34 px button, var(--s4) in). */
    .content { padding-bottom: calc(34px + var(--s4) + var(--s3)); }
    .list { width: var(--strip-w); }
    .frame:not(.unpicked) .strip { display: flex; }
    .frame:not(.open):not(.unpicked) .body { display: none; }
    .frame.open:not(.unpicked) .body { position: absolute; inset: 0 auto 0 0; z-index: 3; width: 100%; transition: clip-path 200ms var(--ease); }
    .frame.unpicked .list { width: 100%; border-right: 0; }
    .frame.unpicked .detail { display: none; }
    .frame.open .detail { visibility: hidden; }
  }
  /* The widening is a clip, not a width: the list is laid out at its own width from the start, so its rows don't reflow
     on the way and the browser's scroll anchoring can't lose your place in it. */
  @starting-style {
    .frame.open:not(.unpicked) .body { clip-path: inset(0 calc(100% - var(--strip-w)) 0 0); }
  }
  /* Peek (the Calendar): the list opens beside its strip, 320 px over the detail's left edge, the detail still there. */
  @container listpane (width < 776px) {
    .frame.peek.open .body { left: var(--strip-w); width: min(var(--list-w), calc(100% - var(--strip-w)));
                             border-right: 1px solid var(--line); box-shadow: var(--shadow); }
    .frame.peek.open .detail { visibility: visible; }
  }
  @starting-style {
    .frame.peek.open .body { clip-path: inset(0 100% 0 0); }
  }
  /* On a phone it covers the detail, the strip still beside it to fold it. */
  @media (max-width: 760px) {
    .frame.peek.open .body { width: calc(100% - var(--strip-w)); }
    .frame.peek.open .detail { visibility: hidden; }
  }
</style>
