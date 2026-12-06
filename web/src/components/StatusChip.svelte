<script lang="ts">
  // The one status chip (docs/UI.md rule 23): a dot in its state's token (lib/status), its label the dot's accessible
  // name and tooltip, for a row or a line that says the rest. Hollow before a first sync, pulsing while one runs.
  import type { Status } from '../lib/status';

  let { status, label, hollow = false, pulsing = false, size = 10 }:
    { status: Status; label: string; hollow?: boolean; pulsing?: boolean; size?: number } = $props();
</script>

<span class="dot {status}" class:hollow class:pulsing style:--d="{size}px" title={label} aria-label={label} role="img"></span>

<style>
  .dot { display: inline-block; width: var(--d); height: var(--d); border-radius: 50%; flex: none; }
  .dot.ok { background: var(--ok); }
  .dot.attention { background: var(--warn); }
  .dot.off { background: var(--line-strong); }
  .dot.failed { background: var(--danger); }
  .dot.hollow { background: none; box-shadow: inset 0 0 0 2px var(--line-strong); }
  .dot.pulsing { animation: pulse 1s ease-in-out infinite alternate; }
  @keyframes pulse { to { opacity: 0.35; } }
  @media (prefers-reduced-motion: reduce) { .dot.pulsing { animation: none; opacity: 0.6; } }
</style>
