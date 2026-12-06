<script lang="ts">
  // One agent's grant on one gateway account: the level, offered only up to what loam allows (the
  // account's ceiling; nothing on another agent's own account), and, once there is a grant, the account's resources to
  // narrow it to. The agent's Access tab shows one per account; Settings → Who can see what shows one for the cell it edits.
  // It holds no state: `onchange` gets the grant as it would be (null: none) and the page keeps its draft. A draft
  // above what the account allows now (its ceiling was lowered meanwhile) still shows, as a choice that can't be made.
  import type { Snippet } from 'svelte';
  import { atLevel, withResource, type Grant, type Level } from '../lib/agents';
  import { LEVEL_LABELS, levelsFor, type Account } from '../lib/gateway.svelte';

  let { account: a, agentId, grant: g, onchange, who }: {
    account: Account; agentId: number | null; grant: Grant | null | undefined; onchange: (g: Grant | null) => void; who?: Snippet;
  } = $props();
  const levels = $derived(levelsFor(a, agentId));
</script>

<label class="grant">
  {@render who?.()}
  <select class="input level" value={g?.level ?? ''} disabled={!levels.length} aria-label="Grant on {a.name}"
    onchange={(e) => onchange(atLevel(a.id, e.currentTarget.value as Level | '', g))}>
    <option value="">{levels.length ? 'No access' : `${a.agent}’s own`}</option>
    {#each levels as l (l)}<option value={l}>{LEVEL_LABELS[l]}</option>{/each}
    {#if g && !levels.includes(g.level)}<option value={g.level} disabled>{g.level}, more than it allows now</option>{/if}
  </select>
</label>
{#if g && a.resources.length}
  <div class="resources" role="group" aria-label="Resources on {a.name}">
    {#each a.resources as r (r.id)}
      <label><input type="checkbox" checked={g.resources?.includes(r.id) ?? false} onchange={(e) => onchange(withResource(g, r.id, e.currentTarget.checked))} /> {r.name}</label>
    {/each}
    <span class="hint">{g.resources ? 'Only these.' : 'None ticked: all of it.'}</span>
  </div>
{/if}

<style>
  .grant { display: flex; align-items: center; justify-content: space-between; gap: var(--s2) var(--s4); min-height: 40px; flex-wrap: wrap; color: var(--ink-2); }
  .level { width: 300px; max-width: 100%; height: 32px; }
  .resources { display: flex; flex-wrap: wrap; align-items: center; gap: 0 var(--s4); padding: var(--s1) 0 0 var(--s4); }
  .resources label { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; color: var(--ink-2); cursor: pointer; }
  input[type='checkbox'] { accent-color: var(--accent); margin: 0; }
  .hint { font-size: var(--fs-xs); color: var(--ink-3); }
  @media (max-width: 480px) { .level { width: 100%; } }
</style>
