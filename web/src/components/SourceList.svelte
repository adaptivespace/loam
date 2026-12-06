<script lang="ts" module>
  import type { Health } from '../lib/integrations.svelte';
  /** A source in a Sources list (and Highlights'): its pane's address, its name and one meta line. `off`:
   *  paused or unsubscribed, dimmed; `dot`: something new from it; `bad`: it isn't working; `status`: an integration's
   *  health, its dot as Settings → Sources shows it. */
  export type SourceRow = {
    key: string; href: string; name: string; meta: string; on?: boolean; off?: boolean; dot?: boolean; bad?: boolean;
    status?: { health: Health; synced: boolean; syncing: boolean };
  };
  export type SourceSection = { id: string; title: string; rows: SourceRow[]; empty?: string };
</script>

<script lang="ts">
  // A Sources tab's list: sections of sources, each a heading with an optional aside (an address to copy, a
  // count, Import OPML) and its rows, each a link that opens the source in the pane beside the list.
  import type { Snippet } from 'svelte';
  import { healthChip } from '../lib/status';
  import StatusChip from './StatusChip.svelte';

  let { sections, aside }: { sections: SourceSection[]; aside?: Snippet<[SourceSection]> } = $props();
</script>

{#each sections as s (s.id)}
  <section class="sec" aria-labelledby="sources-{s.id}">
    <div class="head">
      <h2 id="sources-{s.id}">{s.title}</h2>
      {#if aside}<span class="aside">{@render aside(s)}</span>{/if}
    </div>
    {#if s.rows.length}
      <ul>
        {#each s.rows as r (r.key)}
          <li>
            <a class="list-row row" class:on={r.on} class:off={r.off} href={r.href} aria-current={r.on ? 'page' : undefined}>
              <span class="t">{#if r.dot}<span class="dot" aria-hidden="true"></span><span class="sr">{'New: '}</span>{/if}{#if r.status}<span class="health"><StatusChip
                {...healthChip(r.status)} size={8} /></span>{/if}{r.name}</span>
              <span class="m" class:bad={r.bad}>{r.meta}</span>
            </a>
          </li>
        {/each}
      </ul>
    {:else if s.empty}
      <p class="muted empty">{s.empty}</p>
    {/if}
  </section>
{/each}

<style>
  .sec { margin-top: var(--s5); }
  .head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s2); flex-wrap: wrap; margin-bottom: var(--s1); }
  h2 { margin: 0; font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink-3); }
  .aside { font-size: var(--fs-xs); color: var(--ink-3); min-width: 0; overflow-wrap: anywhere; }
  ul { list-style: none; margin: 0 calc(-1 * var(--s2)); padding: 0; display: grid; gap: 2px; }
  .row { position: relative; }
  .row.off .t, .row.off .m { color: var(--ink-3); }
  .t { overflow-wrap: anywhere; }
  .m.bad { color: var(--danger); }
  .health { display: inline-flex; vertical-align: middle; margin-right: 6px; }
  .dot { position: absolute; left: -9px; top: calc(var(--s3) + 7px); width: 5px; height: 5px; border-radius: 50%; background: var(--ink-3); }
  .empty { margin: var(--s1) 0 0; font-size: var(--fs-sm); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
