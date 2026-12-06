<script lang="ts">
  // The one confirmation for what can't be undone (ADR 0020's amendment): a native <dialog>, modal (showModal:
  // the page behind is inert and Esc cancels), an alertdialog labelled by its question and described by what it means,
  // the focus on Cancel so Enter never deletes by accident. Closed, the browser gives the focus back where it was.
  // `aria-modal` only while open: it's how App.svelte tells that a dialog holds the page (no Ctrl/Cmd+K or ? over it),
  // and this one stays mounted while closed, so a fixed one would block them on every open chat.
  let { open, question, detail, action, onconfirm, oncancel }: {
    open: boolean; question: string; detail: string; action: string; onconfirm: () => void; oncancel: () => void;
  } = $props();
  const uid = $props.id();
  let dialog = $state<HTMLDialogElement>();
  let cancel = $state<HTMLButtonElement>();

  $effect(() => {
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
      cancel?.focus();
    } else if (!open && dialog.open) dialog.close();
  });
</script>

<!-- Esc is heard as the `cancel` it fires, at once, and the dialog closes through `open`, as Cancel closes it. The
     `close` event comes later, a task of its own: by then the next question may have opened the dialog again (Delete
     on a row right after Esc), and a `close` acted on then closed that one (the first CI run). So `close` counts
     only while the dialog is still closed: some other way it closed, which `open` hasn't heard of. -->
<dialog bind:this={dialog} role="alertdialog" aria-modal={open ? 'true' : undefined} aria-labelledby="{uid}-q" aria-describedby="{uid}-d"
  oncancel={(e) => { e.preventDefault(); if (open) oncancel(); }} onclose={() => { if (open && !dialog?.open) oncancel(); }}>
  <h2 id="{uid}-q">{question}</h2>
  <p id="{uid}-d">{detail}</p>
  <div class="buttons">
    <button class="btn quiet" type="button" bind:this={cancel} onclick={oncancel}>Cancel</button>
    <button class="btn danger" type="button" onclick={onconfirm}>{action}</button>
  </div>
</dialog>

<style>
  dialog { width: min(100% - 2 * var(--s4), 400px); border: 0; border-radius: 10px; padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  h2 { margin: 0 0 var(--s2); font-size: var(--fs-lg); font-weight: var(--title-weight); overflow-wrap: anywhere; }
  p { margin: 0 0 var(--s5); color: var(--ink-2); font-size: var(--fs-sm); }
  .buttons { display: flex; justify-content: flex-end; gap: var(--s2); }
</style>
