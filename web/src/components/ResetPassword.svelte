<script lang="ts">
  // A password reset link's page (loam.password_reset): a new password, under setup's rule, and the 6-digit code
  // your authenticator shows now, or a recovery code in its place, as at the login: the link alone can't set one. Every
  // device is signed out, this one too, so the login comes next, with the new password.
  import { tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { tooShort } from '../lib/password';
  import NewPassword from './NewPassword.svelte';

  let { token, onDone, onBack }: { token: string; onDone: (notice: string) => void; onBack: () => void } = $props();
  let next = $state('');
  let code = $state('');
  let recovery = $state(false); // a recovery code in place of the 6-digit one (ADR 0052)
  let codeInput = $state<HTMLInputElement>();
  let error = $state('');
  let busy = $state(false);
  const BROKEN = 'This link doesn’t work: it was cut short. Open it from the email again, or ask for a new one on the login page.';

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    error = tooShort(next);
    if (error) return;
    busy = true;
    try {
      const res = await api.post<{ sessions_ended: number; recovery_codes_left?: number }>('/auth/reset', {
        token, new_password: next, ...(recovery ? { recovery_code: code } : { code }),
      });
      const left = res.recovery_codes_left;
      const codes = left === undefined ? '' : left === 0 ? ' That was your last recovery code.' : ` ${left} recovery code${left === 1 ? ' is' : 's are'} left.`;
      onDone(`Password changed. Log in with your new one.${codes}`);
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

{#if token}
  <form onsubmit={submit}>
    <div class="group">
      <NewPassword bind:value={next} label="New password" />
      <p class="hint">At least 12 characters. A few words work well; keep it in your password manager.</p>
    </div>
    <div class="group">
      {#if recovery}
        <label class="field"><span>Recovery code</span>
          <input class="input code" bind:this={codeInput} bind:value={code} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="32" placeholder="xxxx-xxxx-xxxx" required />
        </label>
      {:else}
        <label class="field"><span>6-digit code from your authenticator</span>
          <input class="input code" bind:this={codeInput} bind:value={code} inputmode="numeric" autocomplete="one-time-code" pattern={'[0-9]{6}'} maxlength="6" placeholder="000000" required />
        </label>
      {/if}
      <p class="hint">So an email alone can’t change your password.</p>
      <button type="button" class="link" onclick={switchCode}>{recovery ? 'Use the authenticator code instead' : 'Lost your phone? Use a recovery code'}</button>
    </div>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <button class="btn primary" disabled={busy}>{busy ? 'Changing…' : 'Set new password'}</button>
    <button type="button" class="link" onclick={onBack}>Back to log in</button>
  </form>
{:else}
  <p class="error" role="alert">{BROKEN}</p>
  <button type="button" class="link" onclick={onBack}>Back to log in</button>
{/if}

<style>
  form { display: grid; gap: var(--s4); }
  .group { display: grid; gap: var(--s1); }
  .code { font-family: var(--mono); letter-spacing: 0.3em; }
  .error { margin: 0 0 var(--s4); color: var(--danger); font-size: var(--fs-sm); text-wrap: pretty; }
  form .error { margin: 0; }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  .btn { justify-content: center; height: 36px; margin-top: var(--s1); }
  .link { justify-self: start; min-height: 24px; padding: 0; border: 0; background: none; font: inherit; font-size: var(--fs-sm); color: var(--accent); cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
</style>
