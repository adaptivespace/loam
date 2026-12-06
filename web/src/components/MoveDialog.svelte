<script lang="ts">
  // Move to group (ADR 0020's amendment), from a row's menu or the selection bar: a native modal <dialog> (the page
  // behind inert, Esc cancels, the focus back where it was once it closes), the groups by name, Ungrouped, and "New
  // group…", a name field: the group is made, then the chats moved (ChatList). A name taken is said here, the field kept.
  // While that's being made it can't be cancelled (Esc, Cancel) nor another picked: the move follows it, so no group is
  // made for nothing. Chrome closes it all the same at a second Esc; then it's closed as cancelled, and the move still
  // goes, its chats taken when it was asked (ChatList). One chat's own section is marked "(current)" and does nothing: no move that changes nothing.
  import type { Group } from '../lib/chat';

  let { open, what, groups, current, onmove, oncreate, oncancel }: {
    open: boolean; what: string; groups: Group[];
    /** The one chat's group (null: Ungrouped); undefined for several, which may be in several. */
    current?: number | null;
    onmove: (group: Group | null) => void;
    /** A new group of this name, then the move: why not, said in the dialog, or null once it's done. */
    oncreate: (name: string) => Promise<string | null>;
    oncancel: () => void;
  } = $props();
  const uid = $props.id();
  let dialog = $state<HTMLDialogElement>();
  let naming = $state(false);
  let name = $state('');
  let problem = $state('');
  let busy = $state(false);
  let field = $state<HTMLInputElement>();
  const byName = $derived([...groups].sort((a, b) => a.name.localeCompare(b.name)));

  $effect(() => {
    if (!dialog) return;
    if (open && !dialog.open) {
      naming = false;
      name = '';
      problem = '';
      dialog.showModal();
      dialog.querySelector<HTMLElement>('button.to:not([aria-current])')?.focus(); // never the chat's own: it does nothing
    } else if (!open && dialog.open) dialog.close();
  });

  function startNaming() {
    naming = true;
    void Promise.resolve().then(() => field?.focus());
  }

  async function create(e: SubmitEvent) {
    e.preventDefault();
    const n = name.trim();
    if (!n || busy) return;
    busy = true;
    try {
      problem = (await oncreate(n)) ?? '';
    } finally {
      busy = false;
    }
  }
</script>

{#snippet to(g: Group | null, label: string, here: boolean)}
  <li><button class="to" type="button" disabled={busy} aria-current={here ? 'true' : undefined} onclick={() => { if (!here) onmove(g); }}>
    {label}{#if here}<span class="here">{' (current)'}</span>{/if}</button></li>
{/snippet}

<!-- As ConfirmDialog: Esc is heard as `cancel`, and `close` counts only while the dialog is still closed. -->
<dialog bind:this={dialog} aria-modal={open ? 'true' : undefined} aria-labelledby="{uid}-q"
  oncancel={(e) => { e.preventDefault(); if (open && !busy) oncancel(); }} onclose={() => { if (open && !dialog?.open) oncancel(); }}>
  <h2 id="{uid}-q">Move {what} to</h2>
  <ul class="to-list" aria-label="Groups">
    {#each byName as g (g.id)}
      {@render to(g, g.name, current === g.id)}
    {/each}
    {@render to(null, 'Ungrouped', current === null)}
    <li>
      {#if naming}
        <form class="new" onsubmit={create}>
          <input class="input" bind:this={field} bind:value={name} maxlength="80" aria-label="New group’s name" placeholder="New group’s name"
                 aria-invalid={problem ? 'true' : undefined} aria-describedby={problem ? `${uid}-p` : undefined} />
          <button class="btn" type="submit" disabled={busy || !name.trim()}>Make and move</button>
        </form>
        {#if problem}<p class="problem" id="{uid}-p" role="alert">{problem}</p>{/if}
      {:else}
        <button class="to" type="button" disabled={busy} onclick={startNaming}>New group…</button>
      {/if}
    </li>
  </ul>
  <div class="buttons"><button class="btn quiet" type="button" disabled={busy} onclick={oncancel}>Cancel</button></div>
</dialog>

<style>
  dialog { width: min(100% - 2 * var(--s4), 360px); border: 0; border-radius: 10px; padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  h2 { margin: 0 0 var(--s3); font-size: var(--fs-lg); font-weight: var(--title-weight); overflow-wrap: anywhere; }
  ul { list-style: none; margin: 0 0 var(--s4); padding: 0; max-height: 50vh; overflow-y: auto; }
  .to { width: 100%; min-height: 36px; padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: var(--ink); text-align: left;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .to:hover, .to:focus-visible { background: var(--hover); outline: none; }
  .to[aria-current='true'] { color: var(--ink-2); cursor: default; }
  .here { color: var(--ink-2); }
  .new { display: flex; gap: var(--s2); padding: var(--s1) 0; }
  .new .input { flex: 1; min-width: 0; }
  .problem { margin: var(--s1) 0 0; color: var(--danger); font-size: var(--fs-sm); }
  .buttons { display: flex; justify-content: flex-end; }
</style>
