<script lang="ts">
  // The login page's "Forgot your password?" (loam.password_reset): your email address, and the same answer
  // whatever it is and whether loam can send mail, so the page learns nothing either. The link goes to your main address
  // only when the address is one of yours; the host's reset-password.sh is always there, and the page says so.
  import { api, HttpError } from '../lib/api';

  let { onBack }: { onBack: () => void } = $props();
  let email = $state('');
  let answer = $state('');
  let error = $state('');
  let busy = $state(false);

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = answer = '';
    try {
      answer = (await api.post<{ message: string }>('/auth/reset/request', { email })).message;
    } catch (err) {
      error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
    } finally {
      busy = false;
    }
  }
</script>

<form onsubmit={submit}>
  <label class="field"><span>Your email address</span>
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" type="email" bind:value={email} autocomplete="email" autocapitalize="off" spellcheck="false" maxlength="320"
           placeholder="you@example.org" required autofocus />
  </label>
  <p class="answer" class:none={!answer} aria-live="polite">{answer}</p> <!-- not role=status: the toasts are the page's one -->
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  <button class="btn primary" disabled={busy}>{busy ? 'Sending…' : 'Email me a link'}</button>
  <p class="hint">No email? Reset it on the computer loam runs on: <code>reset-password.sh</code>.</p>
  <button type="button" class="link" onclick={onBack}>Back to log in</button>
</form>

<style>
  form { display: grid; gap: var(--s4); }
  .answer { margin: 0; color: var(--ink); font-size: var(--fs-sm); text-wrap: pretty; }
  .none { display: none; }
  code { font: 0.95em var(--mono); }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .btn { justify-content: center; height: 36px; }
  .link { justify-self: start; min-height: 24px; padding: 0; border: 0; background: none; font: inherit; font-size: var(--fs-sm); color: var(--accent); cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
</style>
