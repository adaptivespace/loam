<script lang="ts">
  import { fileTitle } from '../lib/noteedit';

  let { title, onrename }: {
    title: string;
    onrename: (title: string) => Promise<string | null>;
  } = $props();

  // svelte-ignore state_referenced_locally
  let typed = $state(title);
  // svelte-ignore state_referenced_locally
  let shown = title;
  let error = $state('');
  let busy = false;
  let edited = false; // typed into while a rename was on its way: what you typed stays
  let refused = ''; // the title last refused: leaving the field doesn't ask again, Enter does
  const SPACES = /\s+/g;
  const tidy = (s: string) => s.replace(SPACES, ' ').trim();

  // The note's title changed (renamed, or changed elsewhere): the field shows it, unless a rename is on its way, whose
  // end decides (commit).
  $effect.pre(() => {
    if (title === shown) return;
    shown = title;
    if (busy) return;
    typed = title;
    error = refused = '';
  });

  function restore() {
    typed = title;
    error = refused = '';
  }

  async function commit(again: boolean) {
    if (busy) return;
    const t = tidy(typed);
    if (!fileTitle(t) || t === title) return restore();
    if (t === refused && !again) return;
    busy = true;
    edited = false;
    try {
      error = (await onrename(t)) ?? '';
    } finally {
      busy = false;
    }
    refused = error ? t : '';
    if (!error && !edited) typed = title;
  }

  function onkeydown(e: KeyboardEvent) {
    if (e.isComposing || e.keyCode === 229) return; // an IME's Enter (Safari says so by keyCode only)
    if (e.key === 'Enter') {
      e.preventDefault();
      void commit(true);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      restore();
    }
  }

  // Leaving the field renames; the window or the tab losing focus doesn't (you're coming back to it).
  const onblur = () => document.hasFocus() && void commit(false);
</script>

<h1 class="note-title" aria-label={title}>
  <textarea rows="1" aria-label="Title" title="Type to rename" spellcheck="true" bind:value={typed} oninput={() => (edited = true)} {onkeydown} {onblur}
    aria-invalid={error ? 'true' : undefined} aria-describedby={error ? 'note-title-error' : undefined}></textarea>
</h1>
{#if error}<p class="error" id="note-title-error" role="alert">{error}</p>{/if}

<style>
  /* staff-engineer: field-sizing is Chromium's (Chrome on the Mac and Android, what loam is used in); where it's missing
     the field shows its first line, as GoalDetails.svelte's title does. */
  textarea { display: block; width: 100%; margin: 0 -0.15em; padding: 0 0.15em; border: 0; border-radius: 4px; background: none; resize: none; overflow: hidden;
    box-sizing: content-box; field-sizing: content; font: inherit; letter-spacing: inherit; line-height: inherit; color: inherit; text-wrap: inherit; overflow-wrap: inherit; cursor: text; }
  /* The heading is a field: a hint of it under the pointer, and a visible ring while you type in it. */
  textarea:hover { background: var(--hover); }
  textarea:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; background: none; }
  .error { margin: -0.1em 0 var(--s3); font: 400 var(--fs-sm) / 1.4 var(--font); color: var(--danger); }
</style>
