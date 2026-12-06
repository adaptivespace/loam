<script lang="ts">
  // A skill's files that changed: each one added, changed or removed, its diff folded until you open it. The
  // import preview shows the changes from the latest version; a version shows its changes from the one before.
  import { fileSize } from '../lib/format';
  import { cappedNote, hiddenNote, showAllLabel, unified, type Change } from '../lib/skills';
  import VisibleText from './VisibleText.svelte';

  let { diff, label }: { diff: Change[]; label: string } = $props();
  let open = $state<Record<string, boolean>>({}); // a diff is worked out once its file is opened
  let all = $state<Record<string, boolean>>({}); // Show all: every row, however long it takes to draw
  const SHOWN = 2000; // the rows a diff draws at first: an added 100,000-line file takes seconds
</script>

<ul class="changes" aria-label={label}>
  {#each diff as c (c.path)}
    <li>
      <details ontoggle={(e) => (open[c.path] = e.currentTarget.open)}>
        <summary><span class="status {c.status}">{c.status}</span><span class="path">{c.path}</span><span class="size">{fileSize(c.size)}</span></summary>
        {#if open[c.path]}
          {#if c.binary}<p class="note">binary, {c.size} bytes</p>
          {:else if c.before === undefined && c.after === undefined}<p class="note">Its text isn’t shown: it’s over 1 MB, or it has a refusal.</p>
          {:else if c.status !== 'changed' && !(c.before ?? c.after)}<p class="note">An empty file.</p>
          {:else}
            {@const d = unified(c.before, c.after)}
            {#if d.endings}<p class="note">Line endings changed: {d.endings}.</p>{/if}
            {#if d.capped.length}<p class="note">{cappedNote(d.capped)}</p>{/if}
            {#if d.lines.length}
              {@const hidden = all[c.path] ? null : hiddenNote(d.lines, SHOWN)}
              <pre class="diff">{#each hidden ? d.lines.slice(0, SHOWN) : d.lines as l, k (k)}{#if l.op === '…'}<span class="l skip">… {l.skipped} unchanged {l.skipped === 1 ? 'line' : 'lines'}</span>{:else}<span class="l {l.op === '+' ? 'add' : l.op === '-' ? 'del' : ''}">{l.op} <VisibleText text={l.text} /></span>{/if}{/each}</pre>
              {#if hidden}<p class="note">{hidden}. <button class="link" onclick={() => (all[c.path] = true)}>{showAllLabel(d.lines.length)}</button></p>{/if}
            {:else if !d.endings}<p class="note">No line changed: only the newline at its end.</p>{/if}
          {/if}
        {/if}
      </details>
    </li>
  {/each}
</ul>

<style>
  .changes { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  li { border-bottom: 1px solid var(--line); }
  summary { display: flex; align-items: center; gap: var(--s2); min-height: 36px; padding: 0 var(--s2); cursor: pointer; font-size: var(--fs-sm); }
  summary:hover { background: var(--hover); }
  .status { flex: none; width: 64px; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); }
  .status.added { color: var(--accent); }
  .status.removed { color: var(--danger); }
  .path { flex: 1; min-width: 0; font-family: var(--mono); overflow-wrap: anywhere; }
  .size { flex: none; font-size: var(--fs-xs); color: var(--ink-3); }
  .note { margin: 0; padding: 0 var(--s2) var(--s3); font-size: var(--fs-sm); color: var(--ink-3); }
  .diff { margin: 0 0 var(--s3); padding: var(--s2) 0; max-height: 480px; overflow: auto; font: var(--fs-xs) / 1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; background: var(--surface); }
  .diff .l { display: block; padding: 0 var(--s2); color: var(--ink-3); }
  .diff .add { color: var(--ink); background: var(--accent-soft); }
  .diff .skip { color: var(--ink-3); font-style: italic; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font-size: inherit; }
  .diff .del { color: var(--danger); background: color-mix(in srgb, var(--danger) 8%, transparent); }
  /* An invisible character's marker (VisibleText) on an added or removed line: its tint on the diff's --surface, not on the
     line's tint, where its --warn falls under 4.5:1 in light (contrast.test.ts). */
  .diff .l :global(.esc) { background: linear-gradient(var(--warn-soft), var(--warn-soft)), var(--surface); }
</style>
