<script lang="ts">
  // Settings → Setup's "The Reader's mailbox" (ADR 0062), opened in the walkthrough's frame (Walkthrough.svelte):
  // the mailbox of its own that newsletters are sent to, connected for one 6-digit code through the Reader's own
  // route (POST /reading/inbox/connect). loam signs in before it saves anything and says what went wrong in plain words.
  // Then it only counts the mails there: nothing is imported or deleted until you confirm in the Reader’s settings. The
  // password leaves the page with the request: it's emptied after each answer, but a code that was wrong (it's the code
  // to type again), and the code always (ConnectForm.svelte). The address, server and username aren't secrets, and stay.
  import { api } from '../lib/api';
  import ConnectForm from './ConnectForm.svelte';

  /** onConnected: connected, so the step is done. onSkip: Skip for now. onLogin: the session ended meanwhile (a 401). */
  let { onConnected, onSkip, onLogin }: { onConnected: () => Promise<void>; onSkip: () => void; onLogin: () => void } = $props();

  let fields = $state({ address: '', server: '', username: '', password: '' });
</script>

<!-- the username, left empty, is the address: the server decides that, so it's said in one place -->
<ConnectForm send={(code) => api.post('/reading/inbox/connect', { ...fields, code })} again="password"
             forget={() => (fields = { ...fields, password: '' })} {onConnected} {onSkip} {onLogin}>
  <label class="field"><span>The Reader’s email address</span>
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" type="email" name="address" bind:value={fields.address} autocomplete="off" autocapitalize="off" spellcheck="false"
           maxlength="320" placeholder="reader@example.org" required autofocus aria-describedby="address-hint" />
  </label>
  <p class="hint" id="address-hint">loam deletes each mail there once it’s in your Reader, so keep your own mail elsewhere.</p>
  <label class="field"><span>The address of its mail server</span>
    <input class="input" name="server" bind:value={fields.server} inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false"
           maxlength="260" placeholder="imap.example.org" required aria-describedby="server-hint" />
  </label>
  <p class="hint" id="server-hint">Your provider’s help pages name it, under setting up mail in another app. It often starts with “imap.”.</p>
  <label class="field"><span>Username</span>
    <input class="input" name="username" bind:value={fields.username} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="320"
           aria-describedby="username-hint" />
  </label>
  <p class="hint" id="username-hint">Leave it empty if it’s the email address, as it usually is.</p>
  <label class="field"><span>Password</span>
    <input class="input" type="password" name="password" bind:value={fields.password} autocomplete="new-password" autocapitalize="off" spellcheck="false"
           maxlength="8192" required aria-describedby="password-hint" />
  </label>
  <p class="hint" id="password-hint">If your provider has app passwords, make one for loam in your account’s security settings and use it here.</p>

  {#snippet after()}
    <p class="hint">loam checks it can sign in before it saves anything. Then it counts the mails there: none is imported or deleted until you say so in the Reader’s settings.</p>
    <p class="hint">Remove it any time in the Reader’s settings: what loam saved for it goes with it, and what’s in your Reader stays.</p>
  {/snippet}
</ConnectForm>

<style>
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .field + .hint { margin-top: calc(-1 * var(--s2)); }
</style>
