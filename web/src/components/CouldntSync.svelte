<script lang="ts">
  // "Couldn't sync" (ADR 0057): the writes the server refused when the outbox sent them, each with its goal's title,
  // what you did and what the server said. Nothing is undone silently: each stays here until you discard it, and a
  // capture whose parent is gone can go in as a top-level goal where the parent was.
  import { onMount } from 'svelte';
  import { bind } from '../lib/keys';
  import { outbox } from '../lib/outbox.svelte';
  import { store } from '../lib/store.svelte';

  let { onClose }: { onClose: () => void } = $props();

  async function discard(seq: number) {
    await outbox.discard(seq);
    void store.refresh();
  }

  async function topLevel(seq: number) {
    await outbox.asTopLevel(seq);
    void store.refresh();
  }

  // A modal, as HelpOverlay: it takes the focus, and gives it back to what had it when it closes, the last Discard too.
  let dialog = $state<HTMLElement>();
  /** Modal: Tab goes round inside it (as PassagePanel's sheet). */
  function keep(e: KeyboardEvent) {
    if (e.key !== 'Tab' || !dialog) return;
    const all = [...dialog.querySelectorAll<HTMLElement>('button:not(:disabled)')];
    const [first, last] = [all[0], all.at(-1)];
    const at = document.activeElement;
    if (e.shiftKey && (at === first || at === dialog)) (e.preventDefault(), last?.focus());
    else if (!e.shiftKey && at === last) (e.preventDefault(), first?.focus());
  }

  onMount(() => {
    const before = document.activeElement as HTMLElement | null;
    dialog?.focus();
    const unbind = bind({ escape: onClose }, { exclusive: true });
    return () => {
      unbind();
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  });
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && onClose()}>
  <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="unsynced-title" tabindex="-1" bind:this={dialog} onkeydown={keep}>
    <h2 id="unsynced-title">Couldn’t sync</h2>
    <p>The server refused these changes. Each stays here until you discard it.</p>
    <ul>
      {#each outbox.failed as e (e.seq)}
        <li>
          <span class="what">{e.label} “{e.title}”</span>
          <span class="why">{e.failed?.message}</span>
          <span class="actions">
            {#if e.slot}<button class="btn" onclick={() => topLevel(e.seq)}>Add as a top-level goal</button>{/if}
            <button class="btn quiet" onclick={() => discard(e.seq)}>Discard</button>
          </span>
        </li>
      {/each}
    </ul>
    <button class="btn quiet close" onclick={onClose}>Close</button>
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; background: var(--scrim); display: grid; place-items: center; z-index: 80; padding: var(--s4); }
  .dialog { outline: none; width: min(100%, 480px); max-height: 80vh; overflow-y: auto; background: var(--raised); border-radius: 10px; box-shadow: var(--shadow); padding: var(--s5); }
  h2 { margin: 0 0 var(--s1); font-size: var(--fs-lg); }
  p { margin: 0 0 var(--s4); color: var(--ink-2); font-size: var(--fs-sm); }
  ul { margin: 0 0 var(--s4); padding: 0; list-style: none; display: flex; flex-direction: column; gap: var(--s3); }
  li { display: flex; flex-direction: column; gap: 2px; }
  .what { font-weight: 600; overflow-wrap: anywhere; }
  .why { color: var(--ink-3); font-size: var(--fs-sm); }
  .actions { display: flex; gap: var(--s2); margin-top: var(--s1); }
  .close { float: right; }
</style>
