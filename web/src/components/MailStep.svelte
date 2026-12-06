<script lang="ts">
  // Settings → Setup's "Your mail" (ADR 0062), opened in the walkthrough's frame (Walkthrough.svelte): one
  // of your own mailboxes, connected for one 6-digit code through the gateway's own route (POST /accounts/connect). loam
  // signs in before it saves anything and says what went wrong in plain words. It's one of yours: agents only read it,
  // and only those you allow; nothing is ever sent from it. Sending is Settings → Channels' choice, on another account.
  // The password leaves the page with the request: it's emptied after each answer, but a code that was wrong (it's the
  // code to type again), and the code always (ConnectForm.svelte). The address, server and username aren't secrets, and stay.
  import { api } from '../lib/api';
  import ConnectForm from './ConnectForm.svelte';

  /** onConnected: connected, so the step is done. onSkip: Skip for now. onLogin: the session ended meanwhile (a 401). */
  let { onConnected, onSkip, onLogin }: { onConnected: () => Promise<void>; onSkip: () => void; onLogin: () => void } = $props();

  let fields = $state({ address: '', server: '', username: '', password: '' });
</script>

<!-- the username, left empty, is the address: the server decides that, so it's said in one place -->
<ConnectForm send={(code) => api.post('/accounts/connect', { ...fields, code })} again="password"
             forget={() => (fields = { ...fields, password: '' })} {onConnected} {onSkip} {onLogin}>
  <label class="field"><span>Your email address</span>
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" type="email" name="address" bind:value={fields.address} autocomplete="email" autocapitalize="off" spellcheck="false"
           maxlength="320" placeholder="sam@example.org" required autofocus />
  </label>
  <label class="field"><span>The address of your mail server</span>
    <input class="input" name="server" bind:value={fields.server} inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false"
           maxlength="260" placeholder="imap.example.org" required aria-describedby="server-hint" />
  </label>
  <p class="hint" id="server-hint">Your provider’s help pages name it, under setting up mail in another app. It often starts with “imap.”.</p>
  <label class="field"><span>Username</span>
    <input class="input" name="username" bind:value={fields.username} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="320"
           aria-describedby="username-hint" />
  </label>
  <p class="hint" id="username-hint">Leave it empty if it’s your email address, as it usually is.</p>
  <label class="field"><span>Password</span>
    <input class="input" type="password" name="password" bind:value={fields.password} autocomplete="new-password" autocapitalize="off" spellcheck="false"
           maxlength="8192" required aria-describedby="password-hint" />
  </label>
  <p class="hint" id="password-hint">If your provider has app passwords, make one for loam in your account’s security settings and use it here.</p>

  {#snippet after()}
    <p class="hint">Agents can only read it, and only those you allow in Settings → Who can see what. It’s Restricted: sensitive, but others may read it, so a run that has read it sends messages only to you. loam never sends from it.</p>
    <p class="hint">loam checks it can sign in before it saves anything. Remove it any time in Settings → Channels: what loam saved for it goes with it.</p>
  {/snippet}
</ConnectForm>

<style>
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .field + .hint { margin-top: calc(-1 * var(--s2)); }
</style>
