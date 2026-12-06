<script lang="ts">
  import { remove, toggleDone } from '../lib/actions';
  import { board } from '../lib/board.svelte';
  import { store } from '../lib/store.svelte';

  // Bulk actions for a multi-selection (Shift+↑/↓, Ctrl/Cmd+click): the same keys as for one goal. Offline, Done only,
  // unless every goal selected was captured offline.
  const ids = $derived(board.targets());
  const frozen = $derived(ids.some((id) => !store.editable(id)));
  const why = $derived(frozen ? 'Needs a connection' : undefined);
</script>

<div class="bar" role="toolbar" aria-label="{ids.length} goals selected">
  <strong>{ids.length} selected</strong>
  <button onclick={() => toggleDone(ids, board.today())}><kbd>x</kbd> Done</button>
  <button disabled={frozen} title={why} onclick={() => (board.tagging = ids)}><kbd>#</kbd> Tags</button>
  <button disabled={frozen} title={why} onclick={() => board.selected && (board.moving = board.selected)}><kbd>m</kbd> Move</button>
  <button class="danger" disabled={frozen} title={why} onclick={() => remove(ids)}><kbd>Del</kbd> Delete</button>
  <button class="quiet" onclick={() => (board.multi = [])}><kbd>Esc</kbd> Clear</button>
</div>

<style>
  .bar {
    position: fixed; left: 50%; bottom: var(--s5); translate: -50% 0; z-index: 58;
    display: flex; align-items: center; gap: var(--s1); padding: var(--s1) var(--s1) var(--s1) var(--s4);
    background: var(--ink); color: var(--bg); border-radius: 10px; box-shadow: var(--shadow); font-size: var(--fs-sm);
    animation: rise 160ms var(--ease);
  }
  @keyframes rise { from { opacity: 0; translate: -50% 6px; } }
  strong { margin-right: var(--s2); }
  button { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: inherit; }
  button:hover { background: rgb(127 127 127 / 0.25); }
  button:disabled { opacity: 0.45; cursor: not-allowed; background: none; }
  .danger { color: color-mix(in srgb, var(--danger) 70%, var(--bg)); }
  .quiet { opacity: 0.75; }
  kbd { background: transparent; color: inherit; border-color: rgb(127 127 127 / 0.5); padding: 1px 4px; min-width: 0; border-bottom-width: 1px; }
  @media (max-width: 760px) { .bar { bottom: calc(var(--tabbar-h) + var(--s3)); } }
</style>
