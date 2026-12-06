<script lang="ts">
  // Settings → Safety → Who can see what: the key of the three levels in the owner's words (lib/agents LEVEL_MEANS,
  // the only names a level has), then the levels of loam's own data (OwnLevels, on Sources before), the rules that make
  // mail and events #private (PrivateRules, on Sources before) and what each agent may do with each mailbox and chat
  // account (Access, its own page before).
  import { LEVEL_MEANS, LEVEL_NAMES, type SourceLevel } from '../lib/agents';
  import Access from './Access.svelte';
  import OwnLevels from './OwnLevels.svelte';
  import PrivateRules from './PrivateRules.svelte';
  import SettingsHead from './SettingsHead.svelte';

  const KEY: SourceLevel[] = ['private', 'restricted', 'standard'];
</script>

<SettingsHead title="Who can see what" lead="Every source, and each kind of loam’s own data, has one of three levels. An agent reads only up to its clearance." />
<dl class="key" aria-label="The three levels">
  {#each KEY as l (l)}<dt><span class="pill {l}">{LEVEL_NAMES[l]}</span></dt><dd>{LEVEL_MEANS[l]}</dd>{/each}
</dl>
<OwnLevels />
<PrivateRules />
<Access />

<style>
  .key { display: grid; grid-template-columns: max-content 1fr; gap: var(--s2) var(--s3); align-items: baseline; margin: calc(-1 * var(--s3)) 0 var(--s6); max-width: 64ch; }
  .key dd { margin: 0; color: var(--ink-2); text-wrap: pretty; }
  .pill { display: inline-block; font-size: var(--fs-xs); font-weight: 600; line-height: 18px; padding: 0 8px; border: 1px solid var(--line-strong); border-radius: 9px; color: var(--ink-2); }
  .pill.private { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 40%, transparent); }
  .pill.restricted { color: var(--warn); border-color: color-mix(in srgb, var(--warn) 40%, transparent); }
  @media (max-width: 480px) {
    .key { grid-template-columns: 1fr; gap: var(--s1); }
    .key dd { margin-bottom: var(--s2); }
  }
</style>
