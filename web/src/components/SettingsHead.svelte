<script lang="ts">
  // The top of every Settings page: a detail page's breadcrumb ("Agents › assistant"), the title, its state next to it
  // (meta), its actions on the right, and one sentence about the page.
  import type { Snippet } from 'svelte';

  let { title, id, lead, parent, meta, children }: {
    title: string; id?: string; lead?: string; parent?: { href: string; label: string }; meta?: Snippet; children?: Snippet;
  } = $props();
</script>

<header class="head">
  {#if parent}
    <nav class="crumbs" aria-label="Breadcrumb"><a href={parent.href}>{parent.label}</a><span aria-hidden="true">›</span><span aria-current="page">{title}</span></nav>
  {/if}
  <div class="title">
    <h1 {id}>{title}</h1>
    {@render meta?.()}
    {#if children}<div class="actions">{@render children()}</div>{/if}
  </div>
  {#if lead}<p class="lead">{lead}</p>{/if}
</header>

<style>
  .head { display: grid; gap: var(--s1); margin-bottom: var(--s6); }
  .crumbs { display: flex; align-items: center; gap: var(--s2); min-width: 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .crumbs a { color: var(--ink-2); text-decoration: none; }
  .crumbs a:hover { color: var(--ink); text-decoration: underline; text-underline-offset: 2px; }
  .crumbs [aria-current] { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .title { display: flex; align-items: center; gap: var(--s2) var(--s3); flex-wrap: wrap; min-height: 32px; }
  h1 { font-size: var(--fs-xl); font-weight: 700; letter-spacing: -0.01em; margin: 0; overflow-wrap: anywhere; min-width: 0; }
  .actions { margin-left: auto; display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .actions :global(a.btn) { text-decoration: none; color: var(--ink); }
  .lead { margin: 0; max-width: 64ch; font-size: var(--fs-md); color: var(--ink-2); }
</style>
