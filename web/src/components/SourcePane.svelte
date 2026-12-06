<script lang="ts">
  // A source in the pane beside a Sources list (and Highlights'): what kind it is, its name, a few lines about
  // it (its address, when it was last checked), its actions, and below them what it brought in. No way back: below the
  // fold the list's strip opens the list (docs/UI.md rule 9).
  import type { Snippet } from 'svelte';

  let { kind, title, lines = [], actions, children }: {
    kind: string; title: string; lines?: { text: string; mono?: boolean; bad?: boolean }[];
    actions?: Snippet; children?: Snippet;
  } = $props();
</script>

<div class="source">
  <p class="kind">{kind}</p>
  <h1 tabindex="-1">{title}</h1>
  {#each lines as l, i (i)}<p class="line" class:mono={l.mono} class:bad={l.bad}>{l.text}</p>{/each}
  {#if actions}<div class="actions">{@render actions()}</div>{/if}
  {#if children}<div class="more">{@render children()}</div>{/if}
</div>

<style>
  .source { max-width: 680px; margin: 0 auto; padding: var(--s7) var(--s6) var(--s7); display: flex; flex-direction: column; gap: var(--s2); }
  .kind { margin: 0; font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink-3); }
  h1:focus { outline: none; }
  h1 { margin: 0 0 var(--s1); font-family: var(--serif); font-weight: 500; font-size: 34px; line-height: 1.15; overflow-wrap: anywhere; }
  .line { margin: 0; font-size: var(--fs-md); color: var(--ink-2); overflow-wrap: anywhere; }
  .line.mono { font-family: var(--mono); font-size: var(--fs-sm); }
  .line.bad { color: var(--danger); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); align-items: center; margin-top: var(--s4); }
  .more { margin-top: var(--s5); }
  @container (max-width: 760px) {
    .source { padding: var(--s5) var(--s4) var(--s6); }
    h1 { font-size: 28px; }
  }
</style>
