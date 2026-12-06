<script lang="ts">
  import { tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { usedCode, usedCodeNotice } from '../lib/recovery';
  import { adoptNewSession } from '../lib/session.svelte';
  import { toast } from '../lib/toasts.svelte';

  // onForgot: the login page's "Forgot your password?"; the session modal (compact) has none
  let { onSuccess, onForgot, compact = false }: { onSuccess: () => void; onForgot?: () => void; compact?: boolean } = $props();
  let username = $state('');
  let password = $state('');
  let code = $state('');
  let recovery = $state(false); // a recovery code in place of the 6-digit one (ADR 0052)
  let codeInput = $state<HTMLInputElement>();
  let error = $state('');
  let busy = $state(false);

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = '';
    try {
      const res = await api.post<{ recovery_codes_left?: number }>('/auth/login', { username, password, ...(recovery ? { recovery_code: code } : { code }) });
      await adoptNewSession();
      if (res.recovery_codes_left !== undefined) usedCode.toast = toast(usedCodeNotice(res.recovery_codes_left), { ms: 12_000 });
      onSuccess();
    } catch (err) {
      error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
      code = '';
    } finally {
      busy = false;
    }
  }

  async function switchCode() {
    recovery = !recovery;
    code = '';
    error = '';
    await tick();
    codeInput?.focus(); // the field that replaced the one you were about to fill
  }
</script>

<form class:compact onsubmit={submit}>
  <label class="field"><span>Username</span>
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" bind:value={username} autocomplete="username" autofocus={!compact} required />
  </label>
  <label class="field"><span>Password</span>
    <input class="input" type="password" bind:value={password} autocomplete="current-password" required />
  </label>
  {#if recovery}
    <label class="field"><span>Recovery code</span>
      <input class="input code" bind:this={codeInput} bind:value={code} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="32" placeholder="xxxx-xxxx-xxxx" required />
    </label>
  {:else}
    <label class="field"><span>Authenticator code</span>
      <input class="input code" bind:this={codeInput} bind:value={code} inputmode="numeric" autocomplete="one-time-code" pattern={'[0-9]{6}'} maxlength="6" placeholder="000000" required />
    </label>
  {/if}
  <button type="button" class="link" onclick={switchCode}>{recovery ? 'Use the authenticator code instead' : 'Lost your phone? Use a recovery code'}</button>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  <button class="btn primary" disabled={busy}>{busy ? 'Checking…' : 'Log in'}</button>
  {#if onForgot}<button type="button" class="link forgot" onclick={onForgot}>Forgot your password?</button>{/if}
</form>

<style>
  form { display: grid; gap: var(--s4); }
  .code { font-family: var(--mono); letter-spacing: 0.3em; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .btn { justify-content: center; height: 36px; margin-top: var(--s1); }
  .link { justify-self: start; margin-top: calc(-1 * var(--s2)); padding: 0; border: 0; background: none; font: inherit; font-size: var(--fs-sm); color: var(--accent); cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
  .forgot { justify-self: center; margin-top: 0; min-height: 24px; }
</style>
