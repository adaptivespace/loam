<script lang="ts">
  // A full-width page's title row (docs/UI.md rules 7, 11, 13): the page's name, its meta line beside it, short status
  // text on the right, a divider below. Part of the page's content, never a bar fixed above it. The meta and the right
  // side are the page's own (snippets); on a phone the right side wraps under the title.
  import type { Snippet } from 'svelte';

  let { title, meta, right }: { title: string; meta?: Snippet; right?: Snippet } = $props();
</script>

<header class="title-row">
  <h1>{title}</h1>
  {#if meta}<p class="meta">{@render meta()}</p>{/if}
  {#if right}<div class="right">{@render right()}</div>{/if}
</header>

<style>
  .title-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) var(--s4); padding: 26px var(--s6) 14px;
               border-bottom: 1px solid var(--line); }
  h1 { margin: 0; font-family: var(--font); font-size: var(--fs-3xl); font-weight: var(--title-weight); letter-spacing: -0.02em; line-height: 1.1; }
  .meta { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .right { margin-left: auto; display: flex; align-items: center; gap: var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  @media (max-width: 760px) {
    .title-row { padding: var(--s4) var(--s4) var(--s3); }
    h1 { font-size: var(--fs-2xl); }
  }
</style>
