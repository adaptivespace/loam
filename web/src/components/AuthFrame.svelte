<script lang="ts">
  import type { Snippet } from 'svelte';
  import Wordmark from './Wordmark.svelte';

  let { title, sub, children }: { title: string; sub?: string; children: Snippet } = $props();
</script>

<main>
  <div class="panel">
    <Wordmark />
    <h1>{title}</h1>
    {#if sub}<p class="sub">{sub}</p>{/if}
    {@render children()}
  </div>
</main>

<style>
  /* The page itself never scrolls (html, body: overflow hidden): this does, so a step taller than the screen (the
     authenticator's on a phone) is reachable. margin: auto centres the panel only while it fits; place-items: center
     would push its top out of reach. */
  main { height: 100%; box-sizing: border-box; display: grid; padding: var(--s5) var(--s4); overflow: auto; }
  .panel { width: min(100%, 360px); margin: auto; }
  h1 { font-size: var(--fs-xl); letter-spacing: -0.015em; margin: var(--s6) 0 var(--s1); font-weight: 650; }
  .sub { margin: 0 0 var(--s5); color: var(--ink-2); text-wrap: pretty; }
  h1:last-of-type + :not(.sub) { margin-top: var(--s5); }
</style>
