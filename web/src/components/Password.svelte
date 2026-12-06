<script lang="ts">
  // Settings → Password: a new password, for your current one and the 6-digit code your authenticator shows now,
  // or a recovery code in its place, as at the login. Every other device is signed out; this one stays. A forgotten
  // password can't be changed here: the login page's "Forgot your password?" emails a link, and the host's
  // reset-password.sh is the way back without mail (OPERATIONS.md §F).
  import { tick } from 'svelte';
  import { api, HttpError, setCsrf } from '../lib/api';
  import { tooShort } from '../lib/password';
  import { session } from '../lib/session.svelte';
  import { toast } from '../lib/toasts.svelte';
  import NewPassword from './NewPassword.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let current = $state('');
  let next = $state('');
  let code = $state('');
  let recovery = $state(false); // a recovery code in place of the 6-digit one (ADR 0052)
  let codeInput = $state<HTMLInputElement>();
  let error = $state('');
  let busy = $state(false);

  /** The toast: changed, how many other devices were signed out, and how many recovery codes are left when one was used. */
  function done(ended: number, left?: number): string {
    const others = ended === 0 ? '' : ` ${ended === 1 ? 'One other device was' : `${ended} other devices were`} signed out.`;
    const codes = left === undefined ? '' : left === 0 ? ' That was your last recovery code.' : ` ${left} recovery code${left === 1 ? ' is' : 's are'} left.`;
    return `Password changed.${others}${codes}`;
  }

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    error = tooShort(next);
    if (error) return;
    busy = true;
    try {
      const res = await api.post<{ sessions_ended: number; csrf_token: string; recovery_codes_left?: number }>('/auth/password', {
        current_password: current, new_password: next, ...(recovery ? { recovery_code: code } : { code }),
      });
      setCsrf(res.csrf_token); // this session goes on under a fresh token, its cookie set by the same answer
      current = next = code = '';
      recovery = false;
      toast(done(res.sessions_ended, res.recovery_codes_left));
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

<section aria-labelledby="password-h">
  <SettingsHead id="password-h" title="Password" lead="Change the password you log in with. Your other phones and computers are signed out, so you log in there again with the new one. This one stays logged in." />
  <form onsubmit={submit}>
    <input type="text" autocomplete="username" value={session.username} hidden readonly /> <!-- for your password manager -->
    <label class="field"><span>Current password</span>
      <input class="input" type="password" bind:value={current} autocomplete="current-password" required />
    </label>
    <div class="group">
      <NewPassword bind:value={next} label="New password" />
      <p class="hint">At least 12 characters. A few words work well; keep it in your password manager.</p>
    </div>
    <div class="group">
      {#if recovery}
        <label class="field"><span>Recovery code</span>
          <input class="input code" bind:this={codeInput} bind:value={code} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="32" placeholder="xxxx-xxxx-xxxx" required />
        </label>
        <p class="hint">One of the codes you saved: it works once.</p>
      {:else}
        <label class="field"><span>6-digit code from your authenticator</span>
          <input class="input code six" bind:this={codeInput} bind:value={code} inputmode="numeric" autocomplete="one-time-code" pattern={'[0-9]{6}'} maxlength="6" placeholder="000000" required />
        </label>
        <p class="hint">So loam knows it’s really you, and not someone at a computer you left logged in.</p>
      {/if}
      <button type="button" class="link" onclick={switchCode}>{recovery ? 'Use the authenticator code instead' : 'Lost your phone? Use a recovery code'}</button>
    </div>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <button class="btn primary" disabled={busy}>{busy ? 'Changing…' : 'Change password'}</button>
  </form>
</section>

<style>
  section { max-width: 480px; }
  form { display: grid; gap: var(--s4); justify-items: start; }
  form .field, .group { justify-self: stretch; }
  .group { display: grid; gap: var(--s1); }
  .code { font-family: var(--mono); letter-spacing: 0.3em; }
  .six { max-width: 12em; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  .link { justify-self: start; min-height: 24px; padding: 0; border: 0; background: none; font: inherit; font-size: var(--fs-sm); color: var(--accent); cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
</style>
