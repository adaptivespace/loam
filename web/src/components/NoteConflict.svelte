<script lang="ts">
  // Two versions of a note side by side, lines only one has marked, and what you can do about it: a save that met
  // another change (412: yours and theirs), or a sync's conflict markers (GitHub's and loam's). Nothing is lost
  // whichever you pick: the other stays in the vault's history, and "merge by hand" keeps both in the text.
  import { compare } from '../lib/noteedit';

  type Action = { label: string; run: () => void; primary?: boolean };
  let { title, explain, left, right, actions, busy = false }: {
    title: string; explain: string; left: { label: string; text: string }; right: { label: string; text: string }; actions: Action[]; busy?: boolean;
  } = $props();
  const rows = $derived(compare(left.text, right.text));
</script>

<section class="conflict" aria-label={title}>
  <h2>{title}</h2>
  <p class="explain">{explain}</p>
  <div class="actions">
    {#each actions as a (a.label)}<button class="btn" class:primary={a.primary} disabled={busy} onclick={a.run}>{a.label}</button>{/each}
  </div>
  <div class="sides">
    {#each [[left, rows.left], [right, rows.right]] as const as [side, lines], i (i)}
      <figure>
        <figcaption>{side.label}</figcaption>
        <pre>{#each lines as l, j (j)}<span class:changed={l.changed}>{#if l.changed}<span class="sr-only">Only here: </span>{/if}{l.text || ' '}</span>{'\n'}{/each}</pre>
      </figure>
    {/each}
  </div>
</section>

<style>
  .conflict { font: 400 var(--fs-md) / 1.5 var(--font); }
  h2 { margin: 0 0 var(--s1); font-size: var(--fs-lg); font-weight: 600; }
  .explain { margin: 0 0 var(--s3); color: var(--paper-muted); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); margin-bottom: var(--s4); }
  .sides { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s3); }
  figure { margin: 0; min-width: 0; }
  figcaption { margin-bottom: var(--s1); font-size: var(--fs-sm); font-weight: 600; color: var(--paper-muted); overflow-wrap: anywhere; }
  /* Each line holds the box's left padding, so a changed line's edge (the gold, 3:1) runs in it, clear of the text. */
  pre { margin: 0; padding: var(--s2) var(--s2) var(--s2) 0; border: 1px solid var(--paper-line); border-radius: var(--radius); overflow-x: auto;
    font: var(--fs-sm) / 1.5 var(--mono); }
  pre > span { display: inline-block; min-width: 100%; padding-left: var(--s2); white-space: pre-wrap; overflow-wrap: anywhere; }
  pre .changed { background: var(--paper-mark); box-shadow: inset 3px 0 var(--paper-mark-edge); } /* the edge: not by colour alone */
  @media (max-width: 760px) { .sides { grid-template-columns: 1fr; } }
</style>
