<script lang="ts">
  // The form of each item Settings → Setup connects (ADR 0062): your calendar, your mail, the Reader's
  // inbox, your notes. The step's own fields go in `children`, its closing lines in `after`; this has the rest, alike for all: the
  // code's field, the answer in words, Skip for now and Connect. What was typed leaves the page with the request: after
  // each answer `forget` empties the secret fields, but after a code that was wrong (it's the code to type again), and
  // the code is emptied always, so a stale one isn't sent again and counted. Then the focus goes where to type next:
  // the field named `again`, or the code.
  import { tick, type Snippet } from 'svelte';
  import { HttpError } from '../lib/api';
  import { codeAsked } from '../lib/freshcode.svelte';
  import CodeField from './CodeField.svelte';

  /** send: the request, with the code. again: the name of the field to fill in again after an answer that isn't the
   *  code's. forget: empty the secret fields. onConnected: connected, so the step is done. onSkip: Skip for now.
   *  onLogin: the session ended meanwhile (a 401). */
  let { send, again, forget, onConnected, onSkip, onLogin, children, after }: {
    send: (code: string) => Promise<unknown>; again: string; forget: () => void; onConnected: () => Promise<void>;
    onSkip: () => void; onLogin: () => void; children: Snippet; after: Snippet;
  } = $props();

  let code = $state('');
  let error = $state('');
  let busy = $state(false);
  let form = $state<HTMLFormElement>();

  async function connect(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = '';
    let focus = `[name="${again}"]`; // as the form was when it was sent
    try {
      await send(code);
      // staff-engineer: only the secret fields are emptied once connected; the step closes, and the rest isn't secret
      forget();
      await onConnected();
    } catch (err) {
      if (err instanceof HttpError && err.status === 401) return onLogin();
      error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
      if (codeAsked(err) === null) forget();
      else focus = 'input[autocomplete="one-time-code"]';
      await tick();
      form?.querySelector<HTMLInputElement>(focus)?.focus();
    } finally {
      code = '';
      busy = false;
    }
  }
</script>

<form bind:this={form} onsubmit={connect}>
  {@render children()}
  <CodeField bind:code />
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  <div class="row">
    <button type="button" class="btn quiet" disabled={busy} onclick={onSkip}>Skip for now</button>
    <button class="btn primary" disabled={busy}>{busy ? 'Checking…' : 'Connect'}</button>
  </div>
  {@render after()}
</form>

<style>
  form { display: grid; gap: var(--s4); }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
</style>
