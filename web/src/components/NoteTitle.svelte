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
  const SPACES = /\s+/g;

  $effect.pre(() => {
    if (title === shown) return;
    shown = title;
    typed = title;
    error = '';
  });

  function restore() {
    typed = title;
    error = '';
  }

  async function commit() {
    const t = typed.replace(SPACES, ' ').trim();
    if (busy) return;
    if (!fileTitle(t) || t === title) return restore();
    busy = true;
    error = (await onrename(t)) ?? '';
    busy = false;
    if (!error) typed = title;
  }

  function onkeydown(e: KeyboardEvent) {
    if (e.isComposing) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      void commit();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      restore();
    }
  }
</script>

<h1 class="note-title" aria-label={title}>
  <textarea rows="1" aria-label="Title" spellcheck="true" bind:value={typed} {onkeydown} onblur={commit}
    aria-invalid={error ? 'true' : undefined} aria-describedby={error ? 'note-title-error' : undefined}></textarea>
</h1>
{#if error}<p class="error" id="note-title-error" role="alert">{error}</p>{/if}

<style>
  textarea { display: block; width: 100%; margin: 0; padding: 0; border: 0; outline: none; background: none; resize: none; overflow: hidden;
    field-sizing: content; font: inherit; letter-spacing: inherit; line-height: inherit; color: inherit; text-wrap: inherit; overflow-wrap: inherit; }
  .error { margin: -0.1em 0 var(--s3); font: 400 var(--fs-sm) / 1.4 var(--font); color: var(--danger); }
</style>
