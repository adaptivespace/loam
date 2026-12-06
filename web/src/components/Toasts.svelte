<script lang="ts">
  import { dismiss, focus, hover, toasts } from '../lib/toasts.svelte';
</script>

<div class="toasts" role="status" aria-live="polite">
  {#each toasts as t (t.id)}
    <!-- Holding it isn't an interaction of its own: the pointer pauses it as the focus on its buttons does. -->
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="toast" class:error={t.tone === 'error'} onpointerenter={(e) => hover(t.id, e.pointerType, true)}
      onpointerleave={(e) => hover(t.id, e.pointerType, false)} onfocusin={() => focus(t.id, true)}
      onfocusout={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) focus(t.id, false); }}>
      <span>{t.message}</span>
      {#if t.action}
        <button class="act" onclick={() => { t.action!.run(); dismiss(t.id); }}>{t.action.label}</button>
      {/if}
      <button class="x" aria-label="Dismiss" onclick={() => dismiss(t.id)}>×</button>
    </div>
  {/each}
</div>

<style>
  .toasts { position: fixed; left: 50%; bottom: var(--s5); translate: -50% 0; display: grid; gap: var(--s2); z-index: 60; width: max-content; max-width: calc(100vw - 32px); }
  .toast {
    display: flex; align-items: center; gap: var(--s3);
    padding: var(--s2) var(--s2) var(--s2) var(--s4); min-height: 40px;
    background: var(--ink); color: var(--bg); border-radius: 8px; box-shadow: var(--shadow);
    animation: rise 180ms var(--ease);
  }
  .toast.error span::before { content: ''; display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--danger); margin-right: var(--s2); vertical-align: 2px; }
  button { border: 0; background: transparent; color: inherit; border-radius: 4px; height: 28px; }
  .act { font-weight: 600; padding: 0 var(--s2); text-decoration: underline; text-underline-offset: 3px; }
  .x { width: 28px; opacity: 0.6; font-size: 16px; }
  button:hover { background: rgb(127 127 127 / 0.2); }
  @keyframes rise { from { opacity: 0; translate: 0 6px; } }
  @media (max-width: 760px) { .toasts { bottom: calc(var(--tabbar-h) + var(--s3)); } }
</style>
