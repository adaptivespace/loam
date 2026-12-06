<script lang="ts">
  // A small menu in the ink of the app's bars (app.css `.ink`): the Reader's on a link, a note's on a selection.
  // Placed at (x, y) in its positioned parent, which its owner keeps on screen; in a container narrower than
  // 600 px (a phone, a small window) a sheet at the container's foot, the full width, its items a finger's size. Its
  // items are the owner's, each `role="menuitem" tabindex="-1"`: the arrow keys move between them, round; Escape and
  // Tab close it with `onclose(true)`, the focus back where it came from, from where Tab moves on (WAI-ARIA's menu); the
  // focus leaving it for anything else closes it with `onclose(false)`. Reduced motion: it's there at once (app.css).
  import type { Snippet } from 'svelte';

  let { label, x, y, el = $bindable(), onclose, children }: {
    label: string; x: number; y: number;
    /** The menu's element, for its owner to measure and to tell a press inside it from one elsewhere. */
    el?: HTMLElement;
    onclose: (back: boolean) => void;
    children: Snippet;
  } = $props();

  /** The focus on its first item, without scrolling: you stay where you are. */
  export function focus() {
    el?.querySelector<HTMLElement>('[role=menuitem]')?.focus({ preventScroll: true });
  }

  function onkeydown(e: KeyboardEvent) {
    if (e.key === 'Tab') return onclose(true); // the browser's Tab then moves on from where the focus went back to
    const items = [...(el?.querySelectorAll<HTMLElement>('[role=menuitem]') ?? [])];
    const by = ({ ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 } as Record<string, number>)[e.key];
    if (e.key === 'Escape') onclose(true);
    else if (by) items[(items.indexOf(document.activeElement as HTMLElement) + by + items.length) % items.length]?.focus();
    else return;
    e.preventDefault();
    e.stopPropagation(); // the page's own keys (Escape leaves a mode) aren't asked
  }
</script>

<div class="ink ink-menu" role="menu" tabindex="-1" aria-label={label} bind:this={el} style:--x="{x}px" style:--y="{y}px" {onkeydown}
  onfocusout={(e) => { if (e.relatedTarget instanceof Node && !el?.contains(e.relatedTarget)) onclose(false); }}>
  {@render children()}
</div>

<style>
  .ink-menu { position: absolute; z-index: 3; left: var(--x); top: var(--y); display: grid; min-width: 200px; max-width: min(360px, calc(100% - 16px));
    padding: var(--s1); }
  .ink-menu :global([role=menuitem]) { display: flex; align-items: center; gap: var(--s2); height: 32px; padding: 0 var(--s2); border: 0; border-radius: 6px;
    background: none; color: inherit; font: 500 var(--fs-sm) / 1 var(--font); text-align: left; text-decoration: none; }
  .ink-menu :global([role=menuitem]:is(:hover, :focus-visible)) { background: rgb(127 127 127 / 0.25); }
  @container (max-width: 600px) {
    .ink-menu { left: var(--s2); right: var(--s2); top: auto; bottom: var(--s2); max-width: none; padding: var(--s2); }
    .ink-menu :global([role=menuitem]) { height: 44px; }
  }
</style>
