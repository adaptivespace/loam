<script lang="ts">
  // loam's first run (ADR 0050): the setup link proves you installed loam, then two things to know, the account,
  // the authenticator and its recovery codes (ADR 0052). One task per screen; each says what it's for, how long it
  // takes and whether it can be changed later. Then App opens the walkthrough (Walkthrough.svelte): About you, and Done
  // with a first goal, each of which can be skipped.
  import { api, HttpError, setCsrf } from '../lib/api';
  import { tooShort } from '../lib/password';
  import { adoptNewSession } from '../lib/session.svelte';
  import { tokenOf } from '../lib/setuplink';
  import AuthFrame from './AuthFrame.svelte';
  import CodeSheet from './CodeSheet.svelte';
  import NewPassword from './NewPassword.svelte';

  /** token: the setup link's (lib/setuplink.ts), '' without one. onDone: logged in and ready. onLogin: the account
   *  exists but needs a normal login (with a reason). */
  let { token: linked = '', onDone, onLogin }: { token?: string; onDone: () => void; onLogin: (notice: string) => void } = $props();

  type Step = 'link' | 'know' | 'account' | 'authenticator' | 'codes';
  const STEPS: Step[] = ['know', 'account', 'authenticator', 'codes'];
  // A page on plain http to another computer: setup would send the password across the network in the clear, which
  // the server refuses too (loam.auth._secure_origin). https and http://localhost are secure contexts.
  const secure = typeof window === 'undefined' || window.isSecureContext;

  // svelte-ignore state_referenced_locally
  let token = $state(linked);
  // svelte-ignore state_referenced_locally
  let step = $state<Step>(linked ? 'know' : 'link');
  let resume = $state<Step>('know'); // where a fresh link goes on to, after one that expired mid-way
  let pasted = $state('');
  let username = $state('');
  let password = $state('');
  let code = $state('');
  let qr = $state('');
  let uri = $state(''); // otpauth://: on a phone, which can't scan its own screen, the authenticator opens it
  let secret = $state('');
  let codes = $state<string[]>([]); // the recovery codes, shown once: the finish's answer, kept in this page only
  let error = $state('');
  let busy = $state(false);

  const COPY: Record<Step, { title: string; sub: string; meta: string }> = {
    link: {
      title: secure ? 'Open your setup link' : 'Open loam at its secure address',
      sub: secure
        ? 'When loam was installed, the installer printed a setup link and a QR code. Open that link here, or scan the code with your phone’s camera. It proves you’re the one who installed loam, so nobody else on your network can make the account first.'
        : 'This page came over a connection that isn’t encrypted, so setting up here would send your password across the network for anyone to read. Open the setup link the installer printed instead: it has the right address.',
      meta: '',
    },
    know: {
      title: 'Two things to know first',
      sub: 'loam has one account, yours, and nobody can reset it for you. Read these two before you make it.',
      meta: 'Takes a minute · required · changes nothing',
    },
    account: {
      title: 'Create your account',
      sub: 'You log in with a username and a password. You’re the only user. Choose a password of at least 12 characters (a few words work well) and keep it in your password manager.',
      meta: 'Takes a minute · required · the username can’t be changed later, the password can',
    },
    authenticator: {
      title: 'Add your authenticator',
      sub: 'Each login also asks for a 6-digit code from an app on your phone, so a stolen password alone can’t open loam. Any app that shows 6-digit sign-in codes works, such as the one in your password manager.',
      meta: 'Takes 2 minutes · required · a new phone can be set up later, from the computer loam runs on',
    },
    codes: {
      title: 'Save your recovery codes',
      sub: 'If you lose your phone, one of these gets you in, with your password, in place of the 6-digit code. Each works once. This is the only time loam shows them: download them, or copy them into your password manager.',
      meta: 'Takes a minute · required · a new set can be made later in Settings → Sign-in and devices, which ends this one',
    },
  };
  const at = $derived(STEPS.indexOf(step));

  function fail(err: unknown) {
    error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
  }

  /** The link expired, or a newer one replaced it: ask for a fresh one, then go on where this one stopped. Any other
   *  refusal (an insecure or a foreign page: insecure_origin, origin) stays on the step, with its message. */
  function relink(err: unknown, from: Step): boolean {
    if (!(err instanceof HttpError) || !['invalid_token', 'expired_token'].includes(err.code)) return false;
    resume = from;
    token = '';
    step = 'link';
    return true;
  }

  function useLink(e: SubmitEvent) {
    e.preventDefault();
    token = tokenOf(pasted);
    if (!token) return void (error = 'That isn’t a setup link. Copy the whole link the installer printed, from https:// or http:// to its end.');
    error = '';
    pasted = '';
    step = resume;
  }

  function know(e: SubmitEvent) {
    e.preventDefault();
    error = '';
    step = 'account';
  }

  async function start(e: SubmitEvent) {
    e.preventDefault();
    if (tooShort(password)) return void (error = tooShort(password));
    busy = true;
    error = '';
    try {
      const res = await api.post<{ totp_uri: string; qr: string }>('/auth/setup/start', { token, username, password });
      qr = res.qr;
      uri = res.totp_uri;
      secret = new URL(uri).searchParams.get('secret') ?? '';
      step = 'authenticator';
    } catch (err) {
      fail(err);
      relink(err, 'account');
    } finally {
      busy = false;
    }
  }

  async function finish(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = '';
    try {
      const res = await api.post<{ csrf_token: string; recovery_codes: string[] }>('/auth/setup/finish', { token, code });
      setCsrf(res.csrf_token);
      await adoptNewSession();
      codes = res.recovery_codes;
      step = 'codes';
    } catch (err) {
      // The account exists either way: send the owner to the login screen with the reason.
      if (err instanceof HttpError && err.code === 'cookie_refused') return onLogin(err.message);
      if (err instanceof HttpError && err.code === 'setup_done') return onLogin('Your account is ready. Log in with your password and a fresh code.');
      fail(err);
      code = '';
      if (err instanceof HttpError && err.code === 'setup_not_started') step = 'account'; // loam restarted meanwhile
      else relink(err, 'authenticator');
    } finally {
      busy = false;
    }
  }

</script>

<AuthFrame title={COPY[step].title} sub={COPY[step].sub}>
  {#if at >= 0}
    <ol class="steps" aria-label="Setup progress">
      {#each STEPS as s, n}<li class:on={n <= at} aria-current={n === at ? 'step' : undefined}><span class="sr-only">{COPY[s].title}</span></li>{/each}
    </ol>
    <p class="meta">Step {at + 1} of {STEPS.length} · {COPY[step].meta}</p>
  {/if}

  {#if step === 'link'}
    {#if secure}
      <p class="hint">Each link works once, for 60 minutes. Lost it, or did it expire? On the computer loam runs on, run the installer again, <code>bash install.sh</code>: it prints a fresh link. (From a copy of loam’s repository: <code>scripts/setup-link.sh</code>.)</p>
      <form onsubmit={useLink}>
        <label class="field"><span>Or paste the link here</span>
          <!-- svelte-ignore a11y_autofocus -->
          <input class="input mono" bind:value={pasted} autocomplete="off" spellcheck="false" autofocus required />
        </label>
        {#if error}<p class="error" role="alert">{error}</p>{/if}
        <button class="btn primary">Continue</button>
      </form>
    {/if}
  {:else if step === 'know'}
    <form onsubmit={know}>
      <label class="check">
        <!-- svelte-ignore a11y_autofocus -->
        <input type="checkbox" required autofocus />
        <span><strong>There’s no email reset yet.</strong> If you lose your phone, a recovery code gets you in: you’ll get ten. If you forget your password, the way back in is a command on the computer loam runs on, or, once loam can send you mail, a link by email with your authenticator’s code (Settings → Password says when).</span>
      </label>
      <label class="check">
        <input type="checkbox" required />
        <span><strong>Back up the file <code>.env</code></strong> in loam’s folder (<code>~/loam</code> unless you chose another). It holds the key that protects your sign-in codes, and no backup of loam’s data has it.</span>
      </label>
      <button class="btn primary">I understand, continue</button>
    </form>
  {:else if step === 'account'}
    <form onsubmit={start}>
      <label class="field"><span>Username</span>
        <!-- svelte-ignore a11y_autofocus -->
        <input class="input" bind:value={username} autocomplete="username" maxlength="64" autofocus required />
      </label>
      <NewPassword bind:value={password} />
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <div class="row">
        <button type="button" class="btn quiet" onclick={() => { error = ''; step = 'know'; }}>Back</button>
        <button class="btn primary" disabled={busy}>{busy ? 'Creating…' : 'Continue'}</button>
      </div>
    </form>
  {:else if step === 'authenticator'}
    <form onsubmit={finish}>
      <figure>
        <img src={qr} alt="QR code for your authenticator app" width="176" height="176" />
        <figcaption>Open your authenticator app, add an account, and scan this. Can’t scan? Enter this key: <code class="secret">{secret.match(/.{1,4}/g)?.join(' ')}</code></figcaption>
      </figure>
      <a class="btn app" href={uri}>Open in your authenticator app</a>
      <p class="hint">On the phone your authenticator is on, this adds loam to it, with no scanning.</p>
      <label class="field"><span>6-digit code</span>
        <!-- svelte-ignore a11y_autofocus -->
        <input class="input mono code" bind:value={code} inputmode="numeric" autocomplete="one-time-code" pattern={'[0-9]{6}'} maxlength="6" placeholder="000000" autofocus required />
      </label>
      <p class="hint">The code the app shows for loam now, to check it’s set up right.</p>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <button class="btn primary" disabled={busy}>{busy ? 'Verifying…' : 'Finish setup'}</button>
    </form>
  {:else}
    <form onsubmit={(e) => { e.preventDefault(); codes = []; onDone(); }}>
      <CodeSheet {codes} />
      <label class="check">
        <!-- svelte-ignore a11y_autofocus -->
        <input type="checkbox" required autofocus />
        <span><strong>I’ve saved my recovery codes</strong> somewhere other than this phone or computer.</span>
      </label>
      <button class="btn primary">Continue</button>
    </form>
  {/if}
</AuthFrame>

<style>
  .steps { display: flex; gap: 6px; list-style: none; padding: 0; margin: 0 0 var(--s2); }
  .steps li { height: 3px; flex: 1; border-radius: 2px; background: var(--line-strong); }
  .steps li.on { background: var(--accent); }
  .meta { margin: 0 0 var(--s5); font-size: var(--fs-sm); color: var(--ink-3); }
  form { display: grid; gap: var(--s4); }
  .mono { font-family: var(--mono); }
  .code { letter-spacing: 0.3em; }
  .hint { margin: 0 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  form .hint { margin: calc(-1 * var(--s2)) 0 0; }
  code { font: var(--fs-xs) var(--mono); color: var(--ink-2); overflow-wrap: anywhere; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .app { justify-content: center; height: 36px; text-decoration: none; }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
  .check { display: grid; grid-template-columns: auto 1fr; gap: var(--s3); align-items: start; font-size: var(--fs-sm); color: var(--ink-2); cursor: pointer; }
  .check input { margin: 3px 0 0; width: 16px; height: 16px; accent-color: var(--accent); }
  .check strong { color: var(--ink); font-weight: 600; }
  form > .btn.primary:last-child { justify-content: center; height: 36px; }
  figure { margin: 0; display: grid; gap: var(--s3); justify-items: start; }
  img { background: #fff; padding: 10px; border-radius: var(--radius); border: 1px solid var(--line); }
  figcaption { font-size: var(--fs-sm); color: var(--ink-2); }
  .secret { display: block; margin-top: 4px; font-size: var(--fs-sm); color: var(--ink); user-select: all; word-spacing: 0.2em; }
</style>
