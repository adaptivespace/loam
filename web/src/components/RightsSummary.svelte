<script lang="ts">
  // An agent's rights read the same way wherever they're shown: See, Change, Send or post to, Asks you first for,
  // then anything switched off, refused or limited in a sentence, and loam's own terms folded away. The agent's What it can do
  // shows it for what's saved; the flow's last step for what will be, with What changes, each line marked wider or
  // narrower. lib/rights builds both.
  import type { Change, Summary } from '../lib/rights';

  let { summary: s, head, changes = null, id }: { summary: Summary; head: string; changes?: Change[] | null; id: string } = $props();
  const parts = $derived([['See', s.see, 'nothing of yours'], ['Change', s.change, 'nothing'], ['Send or post to', s.send, 'only you'],
    ['Asks you first for', s.ask, 'nothing']] as const);
</script>

<section class="rights" aria-labelledby="{id}-h">
  <h2 id="{id}-h">{head}</h2>
  <div class="can">
    {#each parts as [label, xs, none] (label)}
      <section aria-label={label}>
        <h3>{label}</h3>
        <ul>{#each xs.length ? xs : [none] as x (x)}<li>{x}</li>{/each}</ul>
      </section>
    {/each}
  </div>
  {#if changes}
    <section class="changes" aria-labelledby="{id}-changes">
      <h3 id="{id}-changes">What changes</h3>
      <ul>
        {#each changes as c (c.what)}
          <li class:widens={c.wider}><span>{c.what}: {c.from.toLowerCase()} → {c.to.toLowerCase()}</span>
            <span class="tag" class:wider={c.wider}>{c.wider ? 'Wider' : 'Narrower'}</span></li>
        {:else}
          <li>Nothing changes.</li>
        {/each}
      </ul>
    </section>
  {/if}
  {#each s.notes as n (n.text)}
    <p class="notice" class:warn={n.kind === 'refused' || (n.kind === 'level' && s.level === 'private')}>{n.text}</p>
  {/each}
  <details class="how">
    <summary>Show loam’s terms</summary>
    <ul class="terms">{#each s.terms as t (t)}<li>{t}</li>{/each}</ul>
  </details>
</section>

<style>
  .rights { display: grid; gap: var(--s3); padding: var(--s3) var(--s4); border: 1px solid var(--line-strong); border-radius: 10px; background: var(--surface); min-width: 0; }
  h2 { margin: 0; font-size: var(--fs-md); font-weight: 600; }
  h3 { margin: 0 0 var(--s1); font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--ink-3); }
  .can { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s3) var(--s5); }
  @media (max-width: 560px) { .can { grid-template-columns: minmax(0, 1fr); } }
  ul { margin: 0; padding-left: 1.1em; display: grid; gap: 2px; font-size: var(--fs-sm); color: var(--ink-2); overflow-wrap: anywhere; }
  .changes ul { padding-left: 0; list-style: none; gap: var(--s1); }
  .changes li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s2); }
  .widens { color: var(--warn); }
  .tag { height: 18px; padding: 0 6px; display: inline-flex; align-items: center; border-radius: 9px; background: var(--hover); color: var(--ink-2);
         font-size: var(--fs-xs); font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; }
  .tag.wider { background: var(--warn-soft); color: var(--warn); }
  .terms { padding-left: 0; list-style: none; font: var(--fs-xs) / 1.6 var(--mono); }
</style>
